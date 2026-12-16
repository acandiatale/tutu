"""v2.1z-ei: `RunManager` takes the registry of registrants.

`start_file(..., on_claim=...)` calls `on_claim(run_id)` right after the run id is claimed and before anything starts;
an exception from it removes the claimed folder, starts nothing (no thread, no Job, nothing in `runs` or the queue),
leaves the upload file to the caller and propagates unchanged. `list_runs(only=...)` / `list_recent(..., only=...)`
look only at the ids in `only`: another person's run never has its status computed, `hidden` never counts it, `keep`
counts only when it is one of them. `only=None` is today's behaviour; `only=frozenset()` is an empty list.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.core.config import PACKAGE_ROOT
from sbmig.web.contract import CONTROL_DIR, REQUEST_FILE
from sbmig.web.runs import RunManager

from .test_job_mode import TEMPLATE, FakeJobClient

CFG = "artifacts.local-e2e.yml"
EMPTY_ZIP = b"PK\x05\x06" + b"\0" * 18
DAY = 86400.0


class Refused(Exception):
    pass


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    shutil.copy(PACKAGE_ROOT / "config" / CFG, repo / "config" / CFG)
    (repo / "config" / "default.yml").write_text("x: 1\n")
    return repo


def _incoming(mgr: RunManager) -> Path:
    p = mgr.incoming_path()
    p.write_bytes(EMPTY_ZIP)
    return p


def _run_dirs(mgr: RunManager) -> list[str]:
    out = Path(mgr.out_dir)
    return sorted(p.name for p in out.iterdir() if p.is_dir() and not p.name.startswith("_")) if out.is_dir() else []


def _refusing_claim(seen: list[str], mgr: RunManager):
    def claim(rid: str) -> None:
        seen.append(rid)
        # called after the folder was claimed and before the run is known anywhere
        assert (Path(mgr.out_dir) / rid).is_dir()
        assert rid not in mgr.runs
        raise Refused("registry down")
    return claim


def test_on_claim_raising_in_process_leaves_nothing(tmp_path: Path, repo: Path) -> None:
    mgr = RunManager(tmp_path / "out", repo)
    incoming = _incoming(mgr)
    seen: list[str] = []
    threads_before = {t.name for t in __import__("threading").enumerate()}
    with pytest.raises(Refused) as exc:
        mgr.start_file(incoming, "a.zip", [CFG], on_claim=_refusing_claim(seen, mgr))
    assert str(exc.value) == "registry down"                     # propagated unchanged
    assert len(seen) == 1
    assert _run_dirs(mgr) == []                                  # the claimed folder is gone
    assert incoming.is_file()                                    # still the caller's to remove
    assert mgr.runs == {} and mgr.parallel() == {"slots": mgr.max_parallel, "running": 0, "waiting": 0}
    assert not list((Path(mgr.out_dir) / "_uploads").glob(f"{seen[0]}-*"))
    new_threads = {t.name for t in __import__("threading").enumerate()} - threads_before
    assert not any(n.startswith("sbmig-run-") for n in new_threads)


def test_on_claim_raising_in_job_mode_creates_no_job(tmp_path: Path, repo: Path, monkeypatch) -> None:
    monkeypatch.setenv("SBMIG_JOB_POLL_S", "0.05")
    jc = FakeJobClient(phases=["Running"], pod=None)
    mgr = RunManager(tmp_path / "out", repo, mode="k8s-job", job_client=jc, job_template=TEMPLATE)
    incoming = _incoming(mgr)
    seen: list[str] = []
    with pytest.raises(Refused):
        mgr.start_file(incoming, "a.zip", [CFG], on_claim=_refusing_claim(seen, mgr))
    assert _run_dirs(mgr) == [] and incoming.is_file()
    assert mgr.runs == {} and mgr.parallel()["waiting"] == 0 and mgr.parallel()["running"] == 0
    time.sleep(0.2)
    assert jc.created == []
    mgr.shutdown()


def test_on_claim_is_called_once_with_the_run_id_before_the_job(tmp_path: Path, repo: Path, monkeypatch) -> None:
    monkeypatch.setenv("SBMIG_JOB_POLL_S", "0.05")
    jc = FakeJobClient(phases=["Running"], pod=None)
    mgr = RunManager(tmp_path / "out", repo, mode="k8s-job", job_client=jc, job_template=TEMPLATE)
    seen: list[tuple[str, bool, bool]] = []

    def claim(rid: str) -> None:
        rd = Path(mgr.out_dir) / rid
        seen.append((rid, rd.is_dir(), (rd / CONTROL_DIR / REQUEST_FILE).exists()))

    rid = mgr.start(EMPTY_ZIP, "a.zip", [CFG], on_claim=claim)
    assert seen == [(rid, True, False)]                          # before request.json, before the Job
    assert rid in mgr.runs
    mgr.shutdown()


def test_without_on_claim_nothing_changes(tmp_path: Path, repo: Path, monkeypatch) -> None:
    monkeypatch.setenv("SBMIG_JOB_POLL_S", "0.05")
    jc = FakeJobClient(phases=["Running"], pod=None)
    mgr = RunManager(tmp_path / "out", repo, mode="k8s-job", job_client=jc, job_template=TEMPLATE)
    rid = mgr.start(EMPTY_ZIP, "a.zip", [CFG])
    assert rid in mgr.runs and (Path(mgr.out_dir) / rid / CONTROL_DIR / REQUEST_FILE).is_file()
    mgr.shutdown()


# ---- lists

def _folder(mgr: RunManager, rid: str, age_days: float = 0.0) -> None:
    rd = Path(mgr.out_dir) / rid
    rd.mkdir(parents=True)
    (rd / "report.json").write_text(json.dumps({"success": True, "blocked": [], "unresolved": []}), encoding="utf-8")
    (rd / "web-status.json").write_text(json.dumps({"run_id": rid, "exit_code": 0, "flow": "full"}), encoding="utf-8")
    t = time.time() - age_days * DAY
    os.utime(rd, (t, t))


@pytest.fixture
def mgr(tmp_path: Path, repo: Path) -> RunManager:
    m = RunManager(tmp_path / "out", repo)
    for rid, age in (("a-new", 0.5), ("a-old", 10), ("b-new", 0.5), ("b-old", 10), ("nobody", 1)):
        _folder(m, rid, age)
    return m


def _spy(mgr: RunManager, monkeypatch) -> list[str]:
    asked: list[str] = []
    real = mgr.status

    def status(rid: str):
        asked.append(rid)
        return real(rid)
    monkeypatch.setattr(mgr, "status", status)
    return asked


def _ids(rows) -> list[str]:
    return sorted(r["run_id"] for r in rows)


def test_only_none_is_todays_list(mgr: RunManager) -> None:
    def strip(rows):
        return [{k: v for k, v in r.items() if k != "started"} for r in rows]
    assert strip(mgr.list_runs(only=None)) == strip(mgr.list_runs())
    assert _ids(mgr.list_runs()) == ["a-new", "a-old", "b-new", "b-old", "nobody"]
    a = mgr.list_recent(3, None)
    b = mgr.list_recent(3, None, only=None)
    assert _ids(a["runs"]) == _ids(b["runs"]) and a["hidden"] == b["hidden"] == 2


def test_only_never_looks_at_another_persons_run(mgr: RunManager, monkeypatch) -> None:
    asked = _spy(mgr, monkeypatch)
    rows = mgr.list_runs(only=frozenset({"a-new", "a-old"}))
    assert _ids(rows) == ["a-new", "a-old"]
    assert sorted(asked) == ["a-new", "a-old"]                   # no status computed for b-*, nobody


def test_only_empty_is_an_empty_list_not_everything(mgr: RunManager, monkeypatch) -> None:
    asked = _spy(mgr, monkeypatch)
    assert mgr.list_runs(only=frozenset()) == []
    assert mgr.list_recent(3, None, only=frozenset()) == {"runs": [], "days": 3, "hidden": 0}
    assert mgr.list_recent(0, None, only=frozenset()) == {"runs": [], "days": 0, "hidden": 0}
    assert asked == []


def test_only_skips_ids_without_a_folder_and_keys_that_are_not_run_ids(mgr: RunManager, monkeypatch) -> None:
    asked = _spy(mgr, monkeypatch)
    rows = mgr.list_runs(only=["a-new", "gone-run", "rem:r20261216-000000-abcdef", "../b-new", "_uploads", ""])
    assert _ids(rows) == ["a-new"] and asked == ["a-new"]


def test_hidden_counts_only_the_persons_runs(mgr: RunManager) -> None:
    d = mgr.list_recent(3, None, only=frozenset({"a-new", "a-old"}))
    assert _ids(d["runs"]) == ["a-new"] and d["hidden"] == 1 and d["days"] == 3
    d = mgr.list_recent(3, None, only=frozenset({"a-new"}))
    assert _ids(d["runs"]) == ["a-new"] and d["hidden"] == 0


def test_keep_counts_only_when_it_is_the_persons_run(mgr: RunManager, monkeypatch) -> None:
    mine = frozenset({"a-new", "a-old"})
    assert _ids(mgr.list_recent(3, "a-old", only=mine)["runs"]) == ["a-new", "a-old"]
    asked = _spy(mgr, monkeypatch)
    d = mgr.list_recent(3, "b-old", only=mine)
    assert _ids(d["runs"]) == ["a-new"] and d["hidden"] == 1
    assert "b-old" not in asked


def test_in_memory_runs_outside_only_are_left_out(mgr: RunManager, monkeypatch) -> None:
    mgr.runs["b-live"] = SimpleNamespace(started=time.time())     # a run of another person still in memory
    asked: list[str] = []
    monkeypatch.setattr(mgr, "status", lambda rid: asked.append(rid) or {"run_id": rid, "state": "running"})
    assert _ids(mgr.list_runs(only=frozenset({"a-new"}))) == ["a-new"] and asked == ["a-new"]
    mgr.runs["a-live"] = SimpleNamespace(started=time.time())     # an own run in memory without a folder
    assert _ids(mgr.list_runs(only=frozenset({"a-new", "a-live"}))) == ["a-live", "a-new"]
    assert "b-live" not in asked


def test_journal_scan_memory_of_other_runs_is_kept(mgr: RunManager) -> None:
    sentinel = object()
    mgr._fw_scans["b-new"] = sentinel
    mgr._fw_scans["a-gone"] = sentinel
    mgr.list_runs(only=frozenset({"a-new", "a-gone"}))
    assert mgr._fw_scans.get("b-new") is sentinel                # another person's: untouched
    assert "a-gone" not in mgr._fw_scans                         # the person's run that no longer exists: forgotten
