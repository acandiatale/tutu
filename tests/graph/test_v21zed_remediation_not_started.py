"""v2.1z-ed rule 4: a remediation that did not start is not drawn as done.

A company run with `remediation.after_migration` on was refused at intake; the journal had `graph_node_end
node=remediation` and the page drew 「취약점 조치」 with a check mark although `_chain_remediation` returned at once.
The remediation node's end now says `not_started: true` (journal line and stream update) for every reason the chain
returns without starting; a remediation that ran, or that skipped itself with `remediation_skipped`, is unchanged."""
from __future__ import annotations

import pytest

from sbmig.core.models import Phase
from sbmig.graph import stream_graph
from sbmig.graph.engine import STOP_REQUEST_FILE

from ..loop.fakes import FakeBuildRunner, FakeFixer, FakeRewriteRunner, bad_build, journal_events, write_fix
from ..loop.test_orchestrator import files_build, make_orch
from .test_engine import ChainSpy, chain_cfg, new_ws

REFUSAL = "example refusal: the project cannot be taken"


def _orch(cfg, tmp_path, name, *, on=True, build=None, **kw):
    c = chain_cfg(cfg, on=on)
    ws = new_ws(tmp_path, name)
    orch = make_orch(c, ws, build=(build or FakeBuildRunner(ws, fn=files_build)), rewrite=FakeRewriteRunner(ws), **kw)
    return orch, ws


def _ends(ws, node="remediation"):
    return [e for e in journal_events(ws) if e["event"] == "graph_node_end" and e["node"] == node]


def _refuse_at_intake(orch):
    def step_intake(report, stop_after=None):
        orch._abort(report, REFUSAL)
        return False
    orch.step_intake = step_intake


@pytest.fixture()
def spy(monkeypatch):
    from sbmig.remediations import chain
    s = ChainSpy()
    monkeypatch.setattr(chain, "run_after_migration", s)
    return s


def test_refused_at_intake_the_remediation_node_says_not_started(cfg, tmp_path, spy):
    orch, ws = _orch(cfg, tmp_path, "refused")
    _refuse_at_intake(orch)
    seen = list(stream_graph(orch))
    assert [n for n, _ in seen] == ["intake", "finalize", "remediation"]
    assert seen[-1][1].get("not_started") is True and "remediation" not in seen[-1][1]
    assert seen[0][1]["aborted"] == REFUSAL and "not_started" not in seen[1][1]
    assert spy.calls == []
    end = _ends(ws)
    assert len(end) == 1 and end[0]["not_started"] is True and end[0]["aborted"] is None
    # the line itself is kept (the web reads the last node from it); only remediation lines carry the new field
    assert all("not_started" not in e for e in journal_events(ws) if e["event"] == "graph_node_end" and e["node"] != "remediation")
    # nothing started: no graph_node line for the remediation
    assert not any(e["event"] == "graph_node" and e["node"] == "remediation" for e in journal_events(ws))


def test_a_remediation_that_ran_has_no_new_field(cfg, tmp_path, spy):
    orch, ws = _orch(cfg, tmp_path, "ran")
    seen = list(stream_graph(orch))
    assert seen[-1][0] == "remediation" and seen[-1][1]["remediation"]["status"] == "SUCCEEDED"
    assert "not_started" not in seen[-1][1]
    end = _ends(ws)
    assert len(end) == 1 and "not_started" not in end[0]
    assert set(end[0]) - {"ts", "run_id"} == {"event", "node", "phase", "phases", "aborted", "stopped"}


def test_a_remediation_that_skipped_itself_is_unchanged(cfg, tmp_path, monkeypatch):
    """stop.request between the migration and the remediation: the chain writes `remediation_skipped` (drawn as today)."""
    from sbmig.graph import engine
    from sbmig.remediations import chain
    monkeypatch.setattr(chain, "run_after_migration", ChainSpy())
    orch, ws = _orch(cfg, tmp_path, "selfskip")
    real = engine.stop_requested
    calls = {"n": 0}

    def late(o):            # only the chain's own check sees the request
        import inspect
        if inspect.stack()[1].function == "_chain_remediation":
            calls["n"] += 1
            return True
        return real(o)
    monkeypatch.setattr(engine, "stop_requested", late)
    seen = list(stream_graph(orch))
    assert calls["n"] == 1
    assert seen[-1][1]["remediation"]["status"] == "skipped" and "not_started" not in seen[-1][1]
    assert "not_started" not in _ends(ws)[0]


@pytest.mark.parametrize("how", ["stop_after", "dry_run", "build_failed", "user_stop", "chain_switch"])
def test_every_way_of_not_starting_says_so(cfg, tmp_path, monkeypatch, how):
    from sbmig.remediations import chain
    from ..loop.fakes import compile_error
    spy = ChainSpy()
    if how == "chain_switch":                # the remediation's own switch: the chain returns None, no skip line
        def off(*a, **k):
            spy.calls.append(1)
            return None
        monkeypatch.setattr(chain, "run_after_migration", off)
    else:
        monkeypatch.setattr(chain, "run_after_migration", spy)
    c_ws = new_ws(tmp_path, how)
    c = chain_cfg(cfg)
    if how == "build_failed":
        c.loop.max_llm_calls = 1
        orch = make_orch(c, c_ws, build=FakeBuildRunner(c_ws, fn=lambda *_: bad_build(compile_error())),
                         rewrite=FakeRewriteRunner(c_ws),
                         fixer=FakeFixer(fn=lambda w, cc, ctx: write_fix(None, "class F { broken 2 }")))
    else:
        orch = make_orch(c, c_ws, build=FakeBuildRunner(c_ws, fn=files_build), rewrite=FakeRewriteRunner(c_ws))
    if how == "user_stop":
        orig_plan = orch.step_plan

        def plan_then_stop(*a, **k):
            out = orig_plan(*a, **k)
            (c_ws.run_dir / STOP_REQUEST_FILE).write_text("stop\n", encoding="utf-8")
            return out
        orch.step_plan = plan_then_stop
    args = {"stop_after": Phase.TRANSFORM} if how == "stop_after" else ({"dry_run": True} if how == "dry_run" else {})
    seen = list(stream_graph(orch, **args))
    assert seen[-1][0] == "remediation" and seen[-1][1].get("not_started") is True
    assert _ends(c_ws)[0]["not_started"] is True
    if how == "chain_switch":
        assert spy.calls == [1]
    else:
        assert spy.calls == []


def test_switch_off_and_a_failed_chain_are_drawn_as_today(cfg, tmp_path, monkeypatch, spy):
    orch, ws = _orch(cfg, tmp_path, "off", on=False)
    seen = list(stream_graph(orch))
    assert "remediation" not in [n for n, _ in seen] and _ends(ws) == []
    from sbmig.remediations import chain
    monkeypatch.setattr(chain, "run_after_migration", ChainSpy(raises=RuntimeError("chain exploded")))
    orch, ws = _orch(cfg, tmp_path, "boom")
    seen = list(stream_graph(orch))
    assert "remediation" not in [n for n, _ in seen]             # as before: started, nothing to show
    assert len(_ends(ws)) == 1 and "not_started" not in _ends(ws)[0]
