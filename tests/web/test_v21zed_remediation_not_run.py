"""v2.1z-ed rule 4, the server side: the page's `node` event of a remediation that did not start carries
`not_started: true` in the in-process mode (the engine's stream update), in the Job mode and for a past run read from
the journal (the `graph_node_end` line). A journal written before the field existed is read the same way: a remediation
node end without the remediation's start line (`graph_node node=remediation`) or its own `remediation_skipped` line
did not start. A remediation that ran, that skipped itself, and the remediation-only flow are unchanged."""
from __future__ import annotations

import json
import shutil
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sbmig.core.config import PACKAGE_ROOT
from sbmig.web import RunManager, create_app

from .test_app import _sse, _start
from .test_job_mode import TEMPLATE, FakeJobClient
from .test_runs_flow import _zip_bytes

REFUSAL = "example refusal: the project cannot be taken"


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def _j(event: str, **kw) -> dict:
    return {"ts": _ts(), "event": event, **kw}


def _end(node: str, **kw) -> dict:
    return _j("graph_node_end", node=node, phase=kw.pop("phase", None), phases=None, aborted=kw.pop("aborted", None),
              stopped=False, **kw)


REFUSED_NEW = [_j("graph_node", node="intake", phase="intake"), _end("intake", phase="intake", aborted=REFUSAL),
               _j("graph_node", node="finalize"), _end("finalize"), _end("remediation", not_started=True)]
REFUSED_OLD = [ln if ln.get("node") != "remediation" else {k: v for k, v in ln.items() if k != "not_started"}
               for ln in REFUSED_NEW]
RAN = [_j("graph_node", node="finalize"), _end("finalize"), _j("graph_node", node="remediation"),
       _j("remediation_end", status="SUCCEEDED", scope="remediation"), _end("remediation")]
SELF_SKIP = [_j("graph_node", node="finalize"), _end("finalize"),
             _j("remediation_skipped", reason="stop_requested", scope="remediation"), _end("remediation")]
REM_ONLY = [_j("graph_node", node="intake", phase="intake"), _end("intake", phase="intake"),
            _j("graph_node", node="remediation"), _end("remediation"), _j("graph_node", node="finalize"), _end("finalize")]


def _past_run(tmp_path: Path, lines: list[dict]) -> list[dict]:
    out = tmp_path / "out"
    rd = out / "past-1"
    rd.mkdir(parents=True)
    (rd / "journal.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    (rd / "report.json").write_text("{}", encoding="utf-8")       # finished on disk: one drain, then end
    mgr = RunManager(out, tmp_path)
    return [d for k, d in mgr.events("past-1") if k == "node"]


@pytest.mark.parametrize("lines", [REFUSED_NEW, REFUSED_OLD], ids=["field", "journal-before-the-field"])
def test_past_run_of_a_refused_run(tmp_path, lines):
    nodes = _past_run(tmp_path, lines)
    assert [d["node"] for d in nodes] == ["intake", "finalize", "remediation"]
    assert nodes[-1]["update"] == {"stopped": False, "not_started": True}
    assert "not_started" not in nodes[1]["update"] and nodes[0]["update"]["aborted"] == REFUSAL


@pytest.mark.parametrize("lines", [RAN, SELF_SKIP, REM_ONLY], ids=["ran", "skipped-itself", "remediation-flow"])
def test_past_run_whose_remediation_started_is_unchanged(tmp_path, lines):
    nodes = _past_run(tmp_path, lines)
    rem = next(d for d in nodes if d["node"] == "remediation")
    assert "not_started" not in rem["update"]


# ------------------------------------------------------------------------------------------------ Job mode
class RefusedPod:
    def run(self, run_dir: Path) -> None:
        with open(run_dir / "journal.jsonl", "a", encoding="utf-8") as jf:
            for ln in REFUSED_NEW:
                jf.write(json.dumps({**ln, "ts": _ts()}) + "\n")
        (run_dir / "report.json").write_text(json.dumps({"success": False, "blocked": [], "unresolved": [],
                                                         "flags": ["aborted"]}), encoding="utf-8")
        (run_dir / "job-status.json").write_text(json.dumps({"exit_code": 3, "finished_at": _ts()}), encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    shutil.copy(PACKAGE_ROOT / "config" / "artifacts.local-e2e.yml", repo / "config" / "artifacts.local-e2e.yml")
    (repo / "config" / "default.yml").write_text("x: 1\n")
    return repo


def test_job_mode_node_event_of_a_refused_run(tmp_path, repo, monkeypatch):
    monkeypatch.setenv("SBMIG_JOB_POLL_S", "0.05")
    monkeypatch.setenv("SBMIG_JOB_TEMPLATE", str(TEMPLATE))
    jc = FakeJobClient(pod=RefusedPod(), out_dir=tmp_path / "out")
    client = TestClient(create_app(tmp_path / "out", repo, mode="k8s-job", job_client=jc))
    rid = _start(client)
    nodes = [d for k, d in _sse(client, rid) if k == "node" and d["node"] != "job"]
    assert [d["node"] for d in nodes] == ["intake", "finalize", "remediation"]
    assert nodes[-1]["update"].get("not_started") is True and "not_started" not in nodes[1]["update"]


# ------------------------------------------------------------------------------------------- in-process mode
def test_in_process_node_event_of_a_refused_run(tmp_path, repo, monkeypatch):
    """The real engine under the in-process RunManager: remediation on, the intake refuses."""
    import sbmig.graph as real_graph

    def stream_graph(orch, **kw):
        orch.cfg.remediation.after_migration = True

        def step_intake(report, stop_after=None):
            orch._abort(report, REFUSAL)
            return False
        orch.step_intake = step_intake
        yield from real_graph.stream_graph(orch, **kw)
    monkeypatch.setitem(sys.modules, "sbmig.graph", types.SimpleNamespace(stream_graph=stream_graph))
    mgr = RunManager(tmp_path / "out", repo)
    rid = mgr.start(_zip_bytes(), "p.zip", ["artifacts.local-e2e.yml"])
    nodes = [d for k, d in mgr.events(rid) if k == "node"]
    assert [d["node"] for d in nodes] == ["intake", "finalize", "remediation"]
    assert nodes[-1]["update"].get("not_started") is True and "remediation" not in nodes[-1]["update"]
    assert "not_started" not in nodes[1]["update"]
