"""v2.1z-eq: a pom the intake left out of the run (it does not parse and no pom lists it as a module or parent) is
off limits for an LLM answer. A fix-loop attempt that changes it is refused whole (`apply_failed`, the tree restored,
the reason in `apply_errors`), the next request shows the reason as a `run: rejected — …` line, and every request of
such a run names the left-out poms in the "Scope of this run" facts. A run without left-out poms sends the requests
of before. Real `sbmig.script.ScriptRunner` (child process, real helper `p`) and real `apply_edits`."""
from __future__ import annotations

from types import SimpleNamespace

from sbmig.core.models import FixAttempt, Phase, ScriptRunResult
from sbmig.fix import ContextPacker
from sbmig.fix.context import EDIT_GUARD_NOTE, SCOPE_FACTS_TITLE, summarize_script_attempt
from sbmig.loop import BuildFixLoop, LoopBudget
from sbmig.loop.fixloop import LEFT_OUT_POM_REFUSAL, left_out_pom_guard, left_out_poms_fact
from sbmig.loop.orchestrator import Orchestrator, outside_build_guard
from sbmig.script import ScriptRunner
from sbmig.triage import Triager

from .fakes import (
    FakeBuildRunner,
    FakeFixer,
    FakeKB,
    answer,
    bad_build,
    compile_error,
    ok_build,
    script,
    write_script,
)
from .test_v21l_versions import FOO, _pom, _profile, _ws

BATCH = "BATCH/pom.xml"
BATCH_TEXT = ("<!--\n<project><modelVersion>4.0.0</modelVersion><groupId>com.x</groupId>"
              "<artifactId>demo-batch</artifactId><version>1.0.0</version></project>\n-->\n")
APP = "APP/pom.xml"
REASON = LEFT_OUT_POM_REFUSAL.format(path=BATCH)
FACT = f"pom files left out of this run (the build does not read them; never edit them): {BATCH}"
# 모든 pom을 고치는 답: 주석 처리된 pom에도 같은 의존성 문구가 있어서 함께 바뀐다
EVERY_POM = ("for f in p.files('**/pom.xml'):\n"
             "    p.replace(f, '<version>1.0.0</version>', '<version>1.0.1</version>')\n"
             f"p.write({FOO!r}, 'class Foo {{ ok }}\\n')")


def _build(ws, call):
    return bad_build(compile_error(FOO)) if "broken" in ws.read(FOO) else ok_build()


def _tree(tmp_path):
    return _ws(tmp_path, {"pom.xml": _pom([]), APP: _pom([], aid="demo-app"), BATCH: BATCH_TEXT,
                          FOO: "class Foo { broken }\n"})


def _loop(cfg, ws, fixer, left_out: list[str]) -> BuildFixLoop:
    loop = BuildFixLoop(cfg, ws, FakeBuildRunner(ws, fn=_build), Triager(cfg), fixer, FakeKB(), _profile(),
                        budget=LoopBudget.from_config(cfg), script_runner=ScriptRunner(cfg),
                        edit_guard=outside_build_guard())
    # 오케스트레이터와 같은 함수로 묶는다. 접수가 남긴 목록만 흉내 낸다
    Orchestrator._wall_left_out_poms(SimpleNamespace(_unreadable_left_out=left_out), loop)
    return loop


def _prompt(cfg, ws, fixer, i: int) -> str:
    cluster, ctx = fixer.script_calls[i]
    return "\n".join(f"## {t}\n{b}" for t, b in ContextPacker(cfg).pack_script(ws, cluster, ctx).sections)


# ------------------------------------------------------------------ the guard and the line
def test_the_guard_refuses_a_left_out_pom_in_any_case_and_spelling():
    g = left_out_pom_guard([BATCH])
    assert g(None, "", ["pom.xml", BATCH]) == REASON
    assert g(None, "", ["batch/POM.xml"]) == LEFT_OUT_POM_REFUSAL.format(path="batch/POM.xml")
    assert g(None, "", ["./BATCH\\pom.xml"]) is not None
    assert g(None, "", ["pom.xml", "BATCH/pom.xml.bak", "APP/BATCH/pom.xml"]) is None
    assert left_out_pom_guard([])(None, "", [BATCH]) is None


def test_the_guard_composes_with_the_loops_guard_both_must_hold():
    calls: list[list[str]] = []

    def inner(ws, pre, touched):
        calls.append(list(touched))
        return "inner says no" if "pom.xml" in touched else None

    g = left_out_pom_guard([BATCH], inner)
    assert g(None, "", [BATCH, "pom.xml"]) == REASON          # ours refuses first
    assert g(None, "", ["pom.xml"]) == "inner says no"         # then the loop's own guard
    assert g(None, "", [FOO]) is None and calls == [["pom.xml"], [FOO]]


def test_many_left_out_poms_are_cut_in_the_reason_and_the_line():
    poms = [f"M{i}/pom.xml" for i in range(7)]
    why = left_out_pom_guard(poms)(None, "", poms)
    assert why.count("is not part of this run's build") == 5 and why.endswith(" (+2 more)")
    assert left_out_poms_fact(poms) == ("pom files left out of this run (the build does not read them; never edit "
                                        "them): M0/pom.xml, M1/pom.xml, M2/pom.xml, M3/pom.xml, M4/pom.xml and 2 more")
    assert left_out_poms_fact([BATCH]) == FACT and left_out_poms_fact([]) == ""


def test_the_next_request_shows_an_edit_guard_refusal_and_nothing_else_moves():
    base = {"id": "a1", "iteration": 1, "cluster_id": "c", "script_mode": "new", "outcome": "apply_failed",
            "script_result": ScriptRunResult(status="ok", changed_files=["x"])}
    plain = FixAttempt.model_construct(**base, apply_errors=["some guard sentence"])
    before = summarize_script_attempt(plain)
    assert "run: rejected" not in before
    refused = FixAttempt.model_construct(**base, apply_errors=["x" * 10, "y" * 400], notes=[EDIT_GUARD_NOTE])
    shown = summarize_script_attempt(refused)
    assert shown == before + "\n    run: rejected — " + "y" * 300


# ------------------------------------------------------------------ the fix loop, real runner
def test_a_script_rewriting_every_pom_is_refused_and_the_next_request_says_why(cfg, tmp_path):
    ws = _tree(tmp_path)
    batch, app, root = (ws.abs(x).read_bytes() for x in (BATCH, APP, "pom.xml"))
    good = write_script({FOO: "class Foo { ok }\n"})
    fixer = FakeFixer(scripts=[script(EVERY_POM), good])
    pr = _loop(cfg, ws, fixer, [BATCH]).run(Phase.VERIFY, "package", 4)
    assert pr.ok
    a1, a2 = pr.attempts
    assert a1.script_result is not None and a1.script_result.status == "ok" and BATCH in a1.script_result.changed_files
    assert a1.outcome == "apply_failed" and not a1.applied and a1.commit is None
    assert REASON in a1.apply_errors
    # nothing of the attempt was kept: the left-out pom, the other poms and the source are as before it
    assert ws.abs(BATCH).read_bytes() == batch and ws.abs(APP).read_bytes() == app
    assert ws.abs("pom.xml").read_bytes() == root
    [prev] = [a for a in fixer.contexts[1].previous_attempts if a.id == a1.id]
    assert f"    run: rejected — {REASON}" in summarize_script_attempt(prev)
    assert f"    run: rejected — {REASON}" in _prompt(cfg, ws, fixer, 1)
    for i in (0, 1):
        assert fixer.contexts[i].scope_facts[-1] == FACT
        assert f"## {SCOPE_FACTS_TITLE}\n- {FACT}" in _prompt(cfg, ws, fixer, i)
    assert a2.applied and a2.outcome == "build_ok" and ws.abs(BATCH).read_bytes() == batch


def test_edits_changing_the_left_out_pom_are_refused_whole(cfg, tmp_path):
    ws = _tree(tmp_path)
    batch, app = ws.abs(BATCH).read_bytes(), ws.abs(APP).read_bytes()
    a1 = answer(edits=[{"op": "write", "path": BATCH, "content": "<project/>\n"},
                       {"op": "write", "path": APP, "content": _pom([], aid="demo-app2")},
                       {"op": "write", "path": FOO, "content": "class Foo { ok }\n"}])
    a2 = answer(edits=[{"op": "write", "path": FOO, "content": "class Foo { ok }\n"}])
    fixer = FakeFixer(scripts=[a1, a2])
    pr = _loop(cfg, ws, fixer, [BATCH]).run(Phase.VERIFY, "package", 4)
    assert pr.ok
    first, second = pr.attempts
    assert first.outcome == "apply_failed" and not first.applied and REASON in first.apply_errors
    assert ws.abs(BATCH).read_bytes() == batch and ws.abs(APP).read_bytes() == app
    [prev] = [a for a in fixer.contexts[1].previous_attempts if a.id == first.id]
    assert f"    run: rejected — {REASON}" in summarize_script_attempt(prev)
    assert all(c.scope_facts[-1] == FACT for c in fixer.contexts[:2])
    assert second.applied and ws.abs(BATCH).read_bytes() == batch


def test_a_script_deleting_or_moving_the_left_out_pom_is_refused(cfg, tmp_path):
    ws = _tree(tmp_path)
    batch = ws.abs(BATCH).read_bytes()
    bad = script(f"p.move({BATCH!r}, 'BATCH/pom.xml.off')\np.write({FOO!r}, 'class Foo {{ ok }}\\n')")
    fixer = FakeFixer(scripts=[bad, write_script({FOO: "class Foo { ok }\n"})])
    pr = _loop(cfg, ws, fixer, [BATCH]).run(Phase.VERIFY, "package", 4)
    a1 = pr.attempts[0]
    assert a1.outcome == "apply_failed" and REASON in a1.apply_errors
    assert ws.abs(BATCH).read_bytes() == batch and not ws.abs("BATCH/pom.xml.off").exists()


def test_a_run_without_left_out_poms_sends_the_requests_of_before(cfg, tmp_path):
    ws = _tree(tmp_path)
    fixer = FakeFixer(scripts=[script(EVERY_POM)])
    loop = _loop(cfg, ws, fixer, [])
    guard = loop.edit_guard
    assert loop.left_out_poms == [] and loop._prompt_scope_facts() == loop._scope_facts() == []
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert loop.edit_guard is guard                             # no wrapper around the loop's own guard
    a1 = pr.attempts[0]
    assert a1.applied and EDIT_GUARD_NOTE not in a1.notes
    assert fixer.contexts[0].scope_facts == [] and SCOPE_FACTS_TITLE not in _prompt(cfg, ws, fixer, 0)


def test_the_loops_own_guard_refusal_is_shown_to_the_next_request_too(cfg, tmp_path):
    ws = _tree(tmp_path)
    fixer = FakeFixer(scripts=[write_script({APP: _pom([], aid="x"), FOO: "class Foo { ok }\n"}),
                               write_script({FOO: "class Foo { ok }\n"})])
    loop = BuildFixLoop(cfg, ws, FakeBuildRunner(ws, fn=_build), Triager(cfg), fixer, FakeKB(), _profile(),
                        budget=LoopBudget.from_config(cfg), script_runner=ScriptRunner(cfg),
                        edit_guard=lambda w, pre, touched: "no app pom edits" if APP in touched else None)
    pr = loop.run(Phase.VERIFY, "package", 4)
    a1 = pr.attempts[0]
    assert a1.outcome == "apply_failed" and "no app pom edits" in a1.apply_errors
    [prev] = [a for a in fixer.contexts[1].previous_attempts if a.id == a1.id]
    assert "    run: rejected — no app pom edits" in summarize_script_attempt(prev)


# ------------------------------------------------------------------ the structure review's edits
def _review_commit(ws, left_out: list[str], changed: list[str]):
    fake = SimpleNamespace(ws=ws, _dry_run=False, _unreadable_left_out=left_out, _review_commit_pre=None)
    fake._left_out_refusal = lambda ch: Orchestrator._left_out_refusal(fake, ch)
    pr = SimpleNamespace(notes=[])
    rv = SimpleNamespace(script_result=ScriptRunResult(status="ok", changed_files=changed), critical=[1], note="",
                         commit=None)
    sha = Orchestrator._commit_review(fake, pr, SimpleNamespace(id="restructure.review"), rv)
    return sha, pr.notes


def test_review_edits_that_change_a_left_out_pom_are_discarded_whole(tmp_path):
    ws = _tree(tmp_path)
    batch, app = ws.abs(BATCH).read_bytes(), ws.abs(APP).read_bytes()
    head = ws.head()
    ws.abs(BATCH).write_text("<project/>\n", encoding="utf-8")
    ws.abs(APP).write_text(_pom([], aid="other"), encoding="utf-8")
    sha, notes = _review_commit(ws, [BATCH], [BATCH, APP])
    assert sha is None and ws.head() == head and not ws.is_dirty()
    assert ws.abs(BATCH).read_bytes() == batch and ws.abs(APP).read_bytes() == app
    assert notes == [f"restructure.review: the structure review's edits were not kept: {REASON}"]


def test_review_edits_elsewhere_are_committed_as_before(tmp_path):
    ws = _tree(tmp_path)
    head = ws.head()
    ws.abs(APP).write_text(_pom([], aid="other"), encoding="utf-8")
    sha, notes = _review_commit(ws, [BATCH], [APP])
    assert sha and sha != head and notes == []
