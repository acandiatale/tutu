"""The page's remediation count chips read `counts` of `GET /api/remediations/<run id>`: the library fields written by
`fill_counts` reach that status unfiltered for a remediation chained after a migration and for a remediation-only run.
Fakes only (no IVAS, Nexus or Maven)."""
from __future__ import annotations

import pytest

from sbmig.core.config import PACKAGE_ROOT
from sbmig.remediations import chain
from sbmig.remediations.models import SUCCEEDED, RoundPlan
from sbmig.remediations.service import RemediationManager
from tests.remediations.fakes import (
    POM,
    FakeScanner,
    ScriptedPlanner,
    deterministic_zip,
    finding,
    make_cfg,
    make_components,
    proposal,
    scan_result,
)

ENV = {"IVAS_BASE_URL": "https://ivas.invalid", "IVAS_USER_ID": "tester", "IVAS_PASSWORD": "not-a-real-pw"}
FILES = {"pom.xml": POM, "src/main/java/App.java": "class App {}\n"}
LIBRARY_KEYS = ("baseline_libraries", "changed_libraries", "final_libraries", "fixed_libraries")


@pytest.fixture()
def ivas_env(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)


def _components():
    scan = FakeScanner({"baseline": [scan_result(finding())], "final-r1": [scan_result()]})
    plan = ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="", proposals=[proposal()])])
    return make_components(scan=scan, plan=plan)


def _status(out_dir, cfg):
    mgr = RemediationManager(out_dir, PACKAGE_ROOT, config_loader=lambda names: cfg)
    return mgr.status("run-1")


def test_a_chained_remediation_status_carries_the_library_counts(tmp_path, ivas_env):
    run_dir = tmp_path / "out" / "run-1"
    root = run_dir / "project"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    cfg = make_cfg(after_migration=True)
    out = chain.run_after_migration(run_dir, root, cfg, run_id="run-1", journal=lambda e: None, stop=lambda: False,
                                    components=_components())
    assert out is not None and out.status == SUCCEEDED, (out.reason, out.message)
    st = _status(tmp_path / "out", cfg)
    assert st["kind"] == "chained"
    c = st["counts"]
    assert {k: c[k] for k in LIBRARY_KEYS} == {"baseline_libraries": 1, "changed_libraries": 1,
                                               "final_libraries": 0, "fixed_libraries": 1}
    assert c["baseline_findings"] == 1                # the old fields stay for older pages


def test_a_remediation_only_run_status_carries_the_library_counts(tmp_path, ivas_env):
    z = tmp_path / "in" / "app.zip"
    z.parent.mkdir(parents=True)
    z.write_bytes(deterministic_zip({k: v.encode("utf-8") for k, v in FILES.items()}))
    run_dir = tmp_path / "out" / "run-1"
    cfg = make_cfg()
    out = chain.run_only(run_dir, z, cfg, run_id="run-1", journal=lambda e: None, stop=lambda: False,
                         components=_components())
    assert out.status == SUCCEEDED, (out.reason, out.message)
    c = _status(tmp_path / "out", cfg)["counts"]
    assert {k: c[k] for k in LIBRARY_KEYS} == {"baseline_libraries": 1, "changed_libraries": 1,
                                               "final_libraries": 0, "fixed_libraries": 1}
