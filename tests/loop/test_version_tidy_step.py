"""v2.1z-cq: after the migration's last build passed, the versions the parent chain manages are tidied once more and
the build decides (`Orchestrator._version_tidy`).

Every scenario drives the REAL orchestrator (both engines where the engine matters) with the fake Maven / OpenRewrite
of tests/loop/fakes.py. The pom rules (`sbmig.restructure.version_tidy`) are replaced by a small
stand-in with the agreed border (`plan_version_tidy` / `apply_version_tidy(relations=...)` / `TidyPlan.rows_of`), so
these tests pin the STEP: conditions, commits, rebuilds, putting back, the record, the journal, stop and budget."""
from __future__ import annotations

import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

from sbmig.cli import run_exit_code
from sbmig.core.models import Phase, TidiedVersion, UpgradeInfo
from sbmig.core.workspace import Workspace, logs_dir
from sbmig.loop import upgrade as up
from sbmig.loop.orchestrator import TIDY_COMMIT, TIDY_OLDER_COMMIT, TIDY_PARTIAL_COMMIT, TIDY_REVERT_COMMIT
from sbmig.report.result_line import report_result_line

from .fakes import FakeBuildRunner, FakeKB, bad_build, compile_error, journal_events, ok_build
from .test_orchestrator import make_orch
from .test_orchestrator_framework import direct_use, fw_profile, reduced_plan
from .test_remediation_flow import ivas_env, one_fix, run_flow  # noqa: F401 - ivas_env is a fixture

ENGINES = ["graph", "inline"]
MODULE = "sbmig.restructure.version_tidy"
TIDY_ERROR = "tidy broke the build"
REL_ORDER = ("same", "older", "newer", "unknown")


# ---------------------------------------------------------------------------------------------- stand-ins
def _dep(rel: str) -> str:
    return (f"    <dependency><groupId>com.example</groupId><artifactId>lib-{rel}</artifactId>"
            f"<version>{rel}-1</version></dependency><!--{rel}:com.example:lib-{rel}-->\n")


def project(tmp_path: Path, rels=REL_ORDER) -> Path:
    src = tmp_path / "src" / "demo"
    (src / "src/main/java/com/x").mkdir(parents=True)
    (src / "pom.xml").write_text("<project>\n  <artifactId>demo</artifactId>\n  <dependencies>\n"
                                 + "".join(_dep(r) for r in rels) + "  </dependencies>\n</project>\n")
    (src / "src/main/java/com/x/Foo.java").write_text("class Foo {}\n")
    return src


def row(rel: str) -> TidiedVersion:
    return TidiedVersion(pom="pom.xml", key=f"com.example:lib-{rel}", kind="dependency", version=f"{rel}-1",
                         managed="2.0", relation=rel)


class Plan:
    def __init__(self, rows, skipped="", notes=()):
        self.rows, self.skipped, self.notes, self.mode = list(rows), skipped, list(notes), "any"

    @property
    def empty(self):
        return not self.rows

    def rows_of(self, relations):
        return [r for r in self.rows if r.relation in tuple(relations)]


class Tidy:
    """`sbmig.restructure.version_tidy` with the agreed functions; edits drop the marked lines of pom.xml."""

    def __init__(self, rels=REL_ORDER, *, skipped="", fail_apply=False):
        self.rows = [row(r) for r in rels]
        self.skipped = skipped
        self.fail_apply = fail_apply
        self.calls: list[tuple] = []
        self.module = types.ModuleType(MODULE)
        self.module.plan_version_tidy = self.plan
        self.module.apply_version_tidy = self.apply

    def plan(self, ws, cfg, effective, *, mode):
        self.calls.append(("plan", mode, sorted((effective or {}).get("managed", {}))))
        return Plan(self.rows, self.skipped, notes=["one pom skipped: not parsable"])

    def apply(self, ws, plan, *, relations=REL_ORDER):
        self.calls.append(("apply", tuple(relations)))
        text = (ws.root / "pom.xml").read_text()
        marks = [f"<!--{r.relation}:{r.key}-->" for r in plan.rows_of(relations)]
        new = "".join(ln for ln in text.splitlines(True) if not any(m in ln for m in marks))
        if new == text:
            return []
        (ws.root / "pom.xml").write_text(new)
        if self.fail_apply:
            raise OSError("disk went away halfway")
        return ["pom.xml"]


def capture(ws, cfg, module=None, name="depmgmt.json"):
    """The effective-pom capture: writes what `load_effective` reads."""
    p = logs_dir(ws) / f"effective-{name}"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"managed": {"com.example:lib-same": "2.0"}, "by_module": {}}))
    return p


class Builds:
    """The fake Maven: a tidy build fails while a line of a needed relation is missing from pom.xml."""

    def __init__(self, ws, needs=(), on_tidy=None, on_verify=None):
        self.ws, self.needs, self.on_tidy, self.on_verify = ws, set(needs), on_tidy, on_verify
        self.verify_head = ""
        self.verify_pom = b""
        self.runner = FakeBuildRunner(ws, fn=self)

    def __call__(self, ws, call):
        label = call["label"]
        if label.startswith("verify"):
            self.verify_head = ws.head()
            self.verify_pom = (ws.root / "pom.xml").read_bytes()
            if self.on_verify:
                self.on_verify(ws)
            return ok_build()
        if label.startswith("tidy") and self.on_tidy:
            self.on_tidy(ws, int(label[4]))
        text = (ws.root / "pom.xml").read_text()
        missing = [r for r in self.needs if f"<!--{r}:" not in text]
        return bad_build(compile_error("pom.xml", msg=TIDY_ERROR)) if missing else ok_build()

    def tidy_calls(self):
        return [c for c in self.runner.calls if c["label"].startswith("tidy")]


def engine_cfg(cfg, engine="graph", **layout):
    c = cfg.model_copy(deep=True)
    c.loop.engine = engine
    for k, v in layout.items():
        setattr(c.layout, k, v)
    return c


def setup(cfg, tmp_path, monkeypatch, *, engine="graph", tidy=None, needs=(), rels=REL_ORDER, capture_fn=capture,
          on_tidy=None, on_verify=None, clock=None, **layout):
    tidy = tidy or Tidy(rels)
    monkeypatch.setitem(sys.modules, MODULE, tidy.module)
    ws = Workspace.from_input(project(tmp_path, rels), tmp_path / "out", run_id="t-tidy")
    builds = Builds(ws, needs, on_tidy, on_verify)
    kb = FakeKB()
    kw = {"clock": clock} if clock is not None else {}
    orch = make_orch(engine_cfg(cfg, engine, **layout), ws, build=builds.runner, effective_capture=capture_fn,
                     kb=kb, **kw)
    return orch, ws, tidy, builds, kb


def subjects(ws) -> list[str]:
    return ws._git("log", "--reverse", "--format=%s").stdout.splitlines()


def events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


def keys(rows) -> list[str]:
    return sorted(r.relation for r in rows)


def pom_lines(ws) -> list[str]:
    return sorted(r for r in REL_ORDER if f"<!--{r}:" in (ws.root / "pom.xml").read_text())


def assert_verdict_kept(report, ws, kb):
    """The tidy never makes the run worse and its failed builds leave no trace in the error list / loop / KB."""
    assert report.success is True and report.build_passed is True and run_exit_code(report) == 0
    assert " exit=0 build=ok" in report_result_line(report)
    assert report.final_build is not None and report.final_build.ok
    assert report.unresolved == []
    assert not any(TIDY_ERROR in (e.message or "") for e in report.error_entries)
    assert sum(len(pr.attempts) for pr in report.phases) == 0
    assert not any(TIDY_ERROR in json.dumps(getattr(e, "model_dump", lambda: e)(), default=str)
                   for batch in kb.recorded for e in batch)
    assert not events(ws, "verify_loop_start")
    errs = ws.run_dir / "errors.jsonl"
    assert not errs.exists() or TIDY_ERROR not in errs.read_text(encoding="utf-8")
    stored = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
    assert stored["success"] is True and stored["version_tidy"] is not None


def assert_back_to_verify(ws, builds):
    """The tree is byte for byte the tree of the last passed build (the verify build)."""
    assert (ws.root / "pom.xml").read_bytes() == builds.verify_pom
    assert ws._git("diff", "--stat", builds.verify_head, "HEAD").stdout.strip() == ""
    assert not ws.is_dirty()


# ---------------------------------------------------------------------------------------------- the states
@pytest.mark.parametrize("engine", ENGINES)
def test_applied(cfg, tmp_path, monkeypatch, engine):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, engine=engine)
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "applied" and vt.why == "" and vt.mode == "any" and vt.builds == 1
    assert keys(vt.removed) == sorted(REL_ORDER) and vt.kept == []
    assert vt.commit and subjects(ws)[-1] == TIDY_COMMIT and ws.head() == vt.commit
    assert pom_lines(ws) == []
    assert_verdict_kept(report, ws, kb)
    # the tidy build is the build that confirmed the delivered tree
    assert report.final_build.log_path == "/tmp/ok.log" and len(builds.tidy_calls()) == 1
    tc = builds.tidy_calls()[0]
    vc = [c for c in builds.runner.calls if c["label"].startswith("verify")][0]
    assert {k: tc[k] for k in ("goal", "module", "extra_args", "skip_test_compile", "skip_tests")} == \
        {k: vc[k] for k in ("goal", "module", "extra_args", "skip_test_compile", "skip_tests")}
    assert tc["label"] == "tidy1"
    # one capture of the final tree, given to the planner
    assert ("plan", "any", ["com.example:lib-same"]) in tidy.calls
    assert (ws.run_dir / "logs" / "effective-depmgmt-final.json").is_file()
    ev = events(ws, "version_tidy")
    assert len(ev) == 1 and ev[0]["state"] == "applied" and ev[0]["removed"] == 4 and ev[0]["builds"] == 1
    assert ev[0]["removed_by"] == {"same": 1, "older": 1, "newer": 1, "unknown": 1}
    assert [e["build"] for e in events(ws, "version_tidy_build")] == [1]
    assert events(ws, "version_tidy_notes")[0]["notes"] == ["one pom skipped: not parsable"]
    # the code-change summary and changes.patch show the pom lines like any other change
    assert any(c.path == "pom.xml" for c in report.code_changes)
    assert "lib-newer" in (ws.run_dir / "changes.patch").read_text(encoding="utf-8")
    log = (ws.run_dir / "sbmig.log")
    if log.exists():
        assert "version tidy: rebuild 1" in log.read_text(encoding="utf-8")


@pytest.mark.parametrize("engine", ENGINES)
def test_partial_after_the_newer_ones_went_back(cfg, tmp_path, monkeypatch, engine):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, engine=engine, needs=("newer",))
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "partial" and vt.why == "build-failed" and vt.builds == 2
    assert keys(vt.removed) == ["older", "same"] and keys(vt.kept) == ["newer", "unknown"]
    assert subjects(ws)[-2:] == [TIDY_COMMIT, TIDY_PARTIAL_COMMIT] and vt.commit == ws.head()   # the LAST commit
    assert pom_lines(ws) == ["newer", "unknown"]
    assert [c[1] for c in tidy.calls if c[0] == "apply"] == [REL_ORDER, ("same", "older")]
    assert_verdict_kept(report, ws, kb)
    assert [e["ok"] for e in events(ws, "version_tidy_build")] == [False, True]


@pytest.mark.parametrize("engine", ENGINES)
def test_partial_after_the_older_ones_went_back_too(cfg, tmp_path, monkeypatch, engine):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, engine=engine, needs=("older",))
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "partial" and vt.builds == 3
    assert keys(vt.removed) == ["same"] and keys(vt.kept) == ["newer", "older", "unknown"]
    assert subjects(ws)[-3:] == [TIDY_COMMIT, TIDY_PARTIAL_COMMIT, TIDY_OLDER_COMMIT] and vt.commit == ws.head()
    assert pom_lines(ws) == ["newer", "older", "unknown"]
    assert [c[1] for c in tidy.calls if c[0] == "apply"] == [REL_ORDER, ("same", "older"), ("same",)]
    assert_verdict_kept(report, ws, kb)


@pytest.mark.parametrize("engine", ENGINES)
def test_reverted_after_three_builds(cfg, tmp_path, monkeypatch, engine):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, engine=engine, needs=("same",))
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "reverted" and vt.why == "build-failed" and vt.builds == 3
    assert vt.removed == [] and keys(vt.kept) == sorted(REL_ORDER)
    assert subjects(ws)[-4:] == [TIDY_COMMIT, TIDY_PARTIAL_COMMIT, TIDY_OLDER_COMMIT, TIDY_REVERT_COMMIT]
    assert vt.commit == ws.head()                          # the put-back commit: its tree is the verify tree
    assert len(builds.tidy_calls()) == 3                  # no build after the put-back
    assert_back_to_verify(ws, builds)
    assert_verdict_kept(report, ws, kb)
    # the confirming build stays the verify build
    assert [r.ok for r in orch._verify_results] == [True]
    assert not any(c.path == "pom.xml" for c in report.code_changes)


def test_only_same_rows_still_get_a_build(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, rels=("same",))
    report = orch.run()
    assert report.version_tidy.state == "applied" and report.version_tidy.builds == 1


def test_only_same_rows_failing_go_back_after_one_build(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, rels=("same",), needs=("same",))
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "reverted" and vt.builds == 1 and keys(vt.kept) == ["same"]
    assert_back_to_verify(ws, builds)
    assert_verdict_kept(report, ws, kb)


def test_only_newer_rows_failing_are_not_built_twice(cfg, tmp_path, monkeypatch):
    # putting the newer rows back leaves nothing removed: that is the verify tree, no second build
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, rels=("newer", "unknown"), needs=("newer",))
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "reverted" and vt.builds == 1
    assert_back_to_verify(ws, builds)


def test_no_older_rows_skip_the_third_build(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, rels=("same", "newer"), needs=("same",))
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "reverted" and vt.builds == 2
    assert [c[1] for c in tidy.calls if c[0] == "apply"] == [REL_ORDER, ("same", "older")]
    assert_back_to_verify(ws, builds)


def test_nothing(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, tidy=Tidy(rels=()))
    head_after = None
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "nothing" and vt.builds == 0 and vt.commit == "" and head_after is None
    assert TIDY_COMMIT not in subjects(ws) and not builds.tidy_calls()
    assert events(ws, "version_tidy")[0]["state"] == "nothing"


def test_skipped_without_a_capture(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, capture_fn=lambda ws, cfg, **k: None)
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "skipped" and vt.why == "no-capture" and vt.builds == 0
    assert not [c for c in tidy.calls if c[0] == "plan"] and not builds.tidy_calls()
    assert_verdict_kept(report, ws, kb)


def test_skipped_when_the_planner_says_so(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, tidy=Tidy(skipped="no-capture"))
    report = orch.run()
    assert report.version_tidy.state == "skipped" and report.version_tidy.why == "no-capture"
    assert TIDY_COMMIT not in subjects(ws)


def test_skipped_on_a_stop_request_before_the_tidy(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch,
                                       on_verify=lambda ws: ws.stop_request_path.write_text("stop"))
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "skipped" and vt.why == "stopped" and not builds.tidy_calls()
    assert_back_to_verify(ws, builds)
    assert report.success is True and run_exit_code(report) == 0


def test_skipped_when_the_time_budget_is_used_up(cfg, tmp_path, monkeypatch):
    now = [0.0]

    def late(ws):
        now[0] = 10 ** 9

    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, on_verify=late, clock=lambda: now[0])
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "skipped" and vt.why == "time-budget" and not builds.tidy_calls()
    assert_back_to_verify(ws, builds)


@pytest.mark.parametrize("engine", ENGINES)
def test_stop_request_between_the_builds_leaves_the_confirmed_tree(cfg, tmp_path, monkeypatch, engine):
    def stop(ws, n):
        if n == 1:
            ws.stop_request_path.write_text("stop")

    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, engine=engine, needs=("newer",), on_tidy=stop)
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "reverted" and vt.why == "stopped" and vt.builds == 1
    assert vt.removed == [] and keys(vt.kept) == sorted(REL_ORDER)
    assert subjects(ws)[-2:] == [TIDY_COMMIT, TIDY_REVERT_COMMIT]
    assert_back_to_verify(ws, builds)
    assert_verdict_kept(report, ws, kb)


def test_time_budget_between_the_second_and_third_build(cfg, tmp_path, monkeypatch):
    now = [0.0]

    def late(ws, n):
        if n == 2:
            now[0] = 10 ** 9

    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, needs=("older",), on_tidy=late,
                                       clock=lambda: now[0])
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "reverted" and vt.why == "time-budget" and vt.builds == 2
    assert keys(vt.kept) == sorted(REL_ORDER)
    assert_back_to_verify(ws, builds)
    assert_verdict_kept(report, ws, kb)


def test_a_failure_inside_the_tidy_puts_everything_back(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, tidy=Tidy(fail_apply=True))
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "skipped" and vt.why.startswith("error: OSError") and vt.builds == 0
    assert_back_to_verify(ws, builds)
    assert_verdict_kept(report, ws, kb)


# ---------------------------------------------------------------------------------------------- no tidy, no record
def test_off_writes_no_record(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, final_version_tidy="off")
    report = orch.run()
    assert report.version_tidy is None and not tidy.calls and not events(ws, "version_tidy")
    assert json.loads((ws.run_dir / "report.json").read_text())["version_tidy"] is None


def test_gte_is_passed_to_the_planner(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, final_version_tidy="gte")
    report = orch.run()
    assert report.version_tidy.mode == "gte" and tidy.calls[0][:2] == ("plan", "gte")


def test_dry_run_writes_no_record(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch)
    report = orch.run(dry_run=True)
    assert report.version_tidy is None and not tidy.calls


def test_failed_build_writes_no_record(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch)
    orch.cfg.loop.phases["verify"].max_iterations = 0
    builds.runner.fn = lambda w, c: bad_build(compile_error())
    report = orch.run()
    assert report.build_passed is False and report.version_tidy is None and not tidy.calls


@pytest.mark.parametrize("engine", ENGINES)
def test_aborted_run_writes_no_record(cfg, tmp_path, monkeypatch, engine):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, engine=engine)

    def stop_in_transform(ws, recipes):
        ws.stop_request_path.write_text("stop")
        return []

    orch._rewrite_runner.effect = stop_in_transform
    report = orch.run()
    assert "aborted" in report.flags and report.version_tidy is None and not tidy.calls


def test_reduced_run_writes_no_record(cfg, tmp_path, monkeypatch):
    tidy = Tidy()
    monkeypatch.setitem(sys.modules, MODULE, tidy.module)
    ws = Workspace.from_input(project(tmp_path), tmp_path / "out", run_id="t-red")
    c = engine_cfg(cfg)
    c.framework.artifacts = ["example-fw-core"]
    orch = make_orch(c, ws, plan=reduced_plan(jsp=False), profile=fw_profile(direct_use()),
                     build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()), effective_capture=capture)
    report = orch.run(framework_mode="reduced")
    assert report.build_passed is True and report.version_tidy is None and not tidy.calls


@pytest.mark.parametrize("engine", ENGINES)
def test_stop_after_verify_runs_no_tidy(cfg, tmp_path, monkeypatch, engine):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, engine=engine)
    report = orch.run(stop_after=Phase.VERIFY)
    assert report.build_passed is True and report.version_tidy is None and not tidy.calls
    assert events(ws, "version_tidy") == [{**events(ws, "version_tidy")[0], "ran": False, "why": "stop_after=verify"}]


@pytest.mark.parametrize("phase", [Phase.TRANSFORM, Phase.RESTRUCTURE])
def test_stop_after_an_earlier_phase_runs_no_tidy(cfg, tmp_path, monkeypatch, phase):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch)
    report = orch.run(stop_after=phase)
    assert report.version_tidy is None and not tidy.calls and not events(ws, "version_tidy")


def test_remediation_flow_is_untouched(cfg, tmp_path, monkeypatch, ivas_env):
    tidy = Tidy()
    monkeypatch.setitem(sys.modules, MODULE, tidy.module)
    _orch, ws, report, _z, _build = run_flow(cfg, tmp_path, one_fix())
    assert report.version_tidy is None and not tidy.calls and not events(ws, "version_tidy")


# ---------------------------------------------------------------------------------------------- what comes after
def test_generated_root_removal_finalize_and_remediation_see_the_tidied_tree(cfg, tmp_path, monkeypatch):
    from sbmig.remediations import chain
    seen: dict[str, str] = {}
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch)
    orch.cfg.remediation.after_migration = True
    real_remove = orch._remove_generated_root

    def remove(report):
        seen.setdefault("root removal", (ws.root / "pom.xml").read_text())
        return real_remove(report)

    def remediate(*a, **k):
        seen["remediation"] = (ws.root / "pom.xml").read_text()
        return None

    orch._remove_generated_root = remove
    monkeypatch.setattr(chain, "run_after_migration", remediate)
    report = orch.run()
    assert report.version_tidy.state == "applied"
    assert set(seen) == {"root removal", "remediation"}
    assert all("<!--" not in text for text in seen.values())
    with __import__("zipfile").ZipFile(ws.run_dir / "result.zip") as zf:
        pom = next(n for n in zf.namelist() if n.endswith("/pom.xml") and n.count("/") == 1)
        assert b"lib-newer" not in zf.read(pom)


# ---------------------------------------------------------------------------------------------- the framework upgrade
def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


BOM_IMPORT = ("<dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-dependencies</artifactId>"
              "<version>9.9.0</version><type>pom</type><scope>import</scope></dependency>")


def _upgrade_ws(tmp_path) -> tuple[Workspace, UpgradeInfo]:
    src = tmp_path / "src" / "up"
    src.mkdir(parents=True)
    (src / "pom.xml").write_text("<project><properties><lib.version>5.0</lib.version></properties>"
                                 f"<dependencyManagement><dependencies>{BOM_IMPORT}</dependencies></dependencyManagement>"
                                 "<dependencies><dependency><groupId>com.example</groupId><artifactId>lib</artifactId>"
                                 "<version>${lib.version}</version></dependency></dependencies></project>\n")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-up-pin")
    sha = ws.git_init()
    items = [{"code": "BOM_PIN_KEPT", "file": "pom.xml", "what": "org.springframework.boot:spring-boot-dependencies"},
             {"code": "NOT_WEB", "file": "pom.xml", "what": "x"}, {"code": "NOT_WEB", "file": "a/pom.xml", "what": "y"}]
    info = UpgradeInfo(upgraded=True, commit=sha or ws.head(), counts={"newer_pins_kept": 2, "poms": 1},
                       items=items[:2], items_total=3)
    d = ws.run_dir / up.UPGRADE_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / up.ITEMS_FILE).write_text(json.dumps(items))
    return ws, info


def _pin_row(**kw) -> TidiedVersion:
    base = dict(pom="pom.xml", key="org.springframework.boot:spring-boot-dependencies", kind="management",
                version="9.9.0", managed="4.1.0", relation="newer")
    return TidiedVersion(**{**base, **kw})


def test_a_removed_bom_pin_leaves_the_upgrade_record(tmp_path):
    ws, info = _upgrade_ws(tmp_path)
    lib = TidiedVersion(pom="pom.xml", key="com.example:lib", kind="dependency", version="5.0", managed="4.0",
                        relation="newer")
    assert up.drop_tidied_pins(info, ws, [_pin_row(), lib]) == 1
    assert info.counts["newer_pins_kept"] == 0 and info.counts["poms"] == 1
    assert [i["code"] for i in info.items] == ["NOT_WEB", "NOT_WEB"] and info.items_total == 2   # cap of 2 kept
    stored = json.loads((ws.run_dir / up.UPGRADE_DIR / up.ITEMS_FILE).read_text())
    assert [i["code"] for i in stored] == ["NOT_WEB", "NOT_WEB"]
    summary = json.loads((ws.run_dir / up.UPGRADE_DIR / up.SUMMARY_FILE).read_text())
    assert summary["counts"]["newer_pins_kept"] == 0 and summary["items_total"] == 2


def test_a_pin_put_back_or_written_later_keeps_the_upgrade_record(tmp_path):
    ws, info = _upgrade_ws(tmp_path)
    # nothing removed (the tidy put it back): nothing changes
    assert up.drop_tidied_pins(info, ws, []) == 0 and info.items_total == 3
    # a newer version the upgrade never kept (written later by the fix loop) does not lower the count
    later = TidiedVersion(pom="pom.xml", key="com.example:other", kind="dependency", version="7.0", relation="newer")
    same = _pin_row(relation="same", key="com.example:lib", kind="dependency", version="5.0")
    assert up.drop_tidied_pins(info, ws, [later, same]) == 0
    assert info.counts["newer_pins_kept"] == 2 and info.items_total == 3
    assert not (ws.run_dir / up.UPGRADE_DIR / up.SUMMARY_FILE).exists()


def test_an_upgraded_run_is_tidied_and_its_record_matched(cfg, tmp_path, monkeypatch):
    from . import test_intake_upgrade as tu
    monkeypatch.setattr(__import__("sbmig.build.boot_bom", fromlist=["x"]), "load_boot_bom_facts",
                        lambda cfg, version=None: __import__("sbmig.build.boot_bom", fromlist=["x"]).BootBomFacts(
                            version="4.1.0", managed={"org.springframework:spring-webmvc": "7.0.1"},
                            properties={"spring-framework.version": "7.0.1"}, sources=["fake"]))
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = [tu.CORE]
    c.framework.mode = "upgrade"
    c.build.local_repo = str(tmp_path / "m2")
    c.upgrade.versions = {"org.jboss:jboss-vfs": "3.3.2.Final"}
    c.upgrade.min_version = tu.TARGET

    class PinTidy(Tidy):
        def apply(self, ws, plan, *, relations=REL_ORDER):
            self.calls.append(("apply", tuple(relations)))
            with (ws.root / "pom.xml").open("a") as fh:
                fh.write("<!-- tidied -->\n")
            return ["pom.xml"]

    tidy = PinTidy(rels=())
    tidy.rows = [_pin_row()]
    monkeypatch.setitem(sys.modules, MODULE, tidy.module)
    matched: list = []
    monkeypatch.setattr(up, "drop_tidied_pins", lambda info, ws, rows: matched.append([r.key for r in rows]) or 0)
    ws = tu._ws(tmp_path)
    report = tu._full_run(c, ws, effective_capture=capture)
    assert report.upgrade.upgraded and orch_scope(report) == "jdk-jakarta"
    assert report.version_tidy.state == "applied" and report.version_tidy.builds == 1
    assert matched == [["org.springframework.boot:spring-boot-dependencies"]]
    assert report.success is True and run_exit_code(report) == 0


def orch_scope(report) -> str:
    plan = json.loads(Path(report.outputs["plan"]).read_text())
    return plan.get("scope", "full")


# ---------------------------------------------------------------------------------------------- MSA: one target per service
SERVICES = ("svc-a", "svc-b")


def msa_project(tmp_path: Path) -> Path:
    src = tmp_path / "src" / "shop"
    for svc in SERVICES:
        (src / svc).mkdir(parents=True)
        (src / svc / "pom.xml").write_text(
            f"<project>\n  <groupId>com.example</groupId>\n  <artifactId>{svc}</artifactId>\n  <dependencies>\n"
            + "".join(_dep(r) for r in REL_ORDER) + "  </dependencies>\n</project>\n")
        (src / svc / "src/main/resources").mkdir(parents=True)
    # no Java sources: the fake profile knows only the root pom (sources would read as a hollow reactor)
    # a root pom that lists no module: every service is built from its own folder
    (src / "pom.xml").write_text("<project><groupId>com.example</groupId><artifactId>shop</artifactId>"
                                 "<packaging>pom</packaging></project>\n")
    return src


class MsaTidy(Tidy):
    """Plans rows only for the services whose module the merged capture holds (`by_module` "g:a")."""

    def plan(self, ws, cfg, effective, *, mode):
        self.calls.append(("plan", mode, sorted((effective or {}).get("by_module", {}))))
        assert (effective or {}).get("managed") == {}          # the merge never pretends one managed map
        rows = [TidiedVersion(pom=f"{svc}/pom.xml", key=f"com.example:lib-{r}", version=f"{r}-1", managed="2.0",
                              relation=r)
                for svc in SERVICES if f"com.example:{svc}" in (effective or {}).get("by_module", {})
                for r in REL_ORDER]
        return Plan(rows)

    def apply(self, ws, plan, *, relations=REL_ORDER):
        self.calls.append(("apply", tuple(relations)))
        changed = []
        for pom in sorted({r.pom for r in plan.rows}):
            text = (ws.root / pom).read_text()
            marks = [f"<!--{r.relation}:{r.key}-->" for r in plan.rows_of(relations) if r.pom == pom]
            new = "".join(ln for ln in text.splitlines(True) if not any(m in ln for m in marks))
            if new != text:
                (ws.root / pom).write_text(new)
                changed.append(pom)
        return changed


def msa_capture(failing=()):
    def fn(ws, cfg, module=None, name="depmgmt.json"):
        svc = module or ws.root.name
        if svc in failing:
            return None
        p = logs_dir(ws) / f"effective-{name}"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"managed": {"x:y": "1"},
                                 "by_module": {f"com.example:{svc}": {"managed": {"com.example:lib-same": "2.0"}}}}))
        return p
    return fn


class MsaBuilds:
    def __init__(self, ws, needs: dict[str, set[str]] | None = None):
        self.ws, self.needs = ws, needs or {}
        self.verify_poms: dict[str, bytes] = {}
        self.verify_head = ""
        self.runner = FakeBuildRunner(ws, fn=self)

    def __call__(self, ws, call):
        svc = call["module"]
        pom = ws.root / svc / "pom.xml"
        if call["label"].startswith("verify"):
            self.verify_poms[svc] = pom.read_bytes()
            self.verify_head = ws.head()
            return ok_build()
        text = pom.read_text()
        missing = [r for r in self.needs.get(svc, ()) if f"<!--{r}:" not in text]
        return bad_build(compile_error(f"{svc}/pom.xml", msg=TIDY_ERROR)) if missing else ok_build()

    def tidy_labels(self):
        return [c["label"] for c in self.runner.calls if c["label"].startswith("tidy")]


def msa_run(cfg, tmp_path, monkeypatch, *, engine="graph", needs=None, failing=()):
    from sbmig.core.models import CaseType

    from .fakes import make_profile, v2_msa_plan
    tidy = MsaTidy(rels=())
    monkeypatch.setitem(sys.modules, MODULE, tidy.module)
    ws = Workspace.from_input(msa_project(tmp_path), tmp_path / "out", run_id="t-msa")
    builds = MsaBuilds(ws, needs)
    kb = FakeKB()
    orch = make_orch(engine_cfg(cfg, engine), ws, plan=v2_msa_plan(), build=builds.runner,
                     effective_capture=msa_capture(failing), kb=kb, profile=make_profile(CaseType.MSA))
    return orch, ws, tidy, builds, kb, orch.run()


def svc_lines(ws, svc) -> list[str]:
    text = (ws.root / svc / "pom.xml").read_text()
    return sorted(r for r in REL_ORDER if f"<!--{r}:" in text)


@pytest.mark.parametrize("engine", ENGINES)
def test_msa_both_services_are_tidied(cfg, tmp_path, monkeypatch, engine):
    orch, ws, tidy, builds, kb, report = msa_run(cfg, tmp_path, monkeypatch, engine=engine)
    vt = report.version_tidy
    assert vt.state == "applied" and vt.builds == 1 and len(vt.removed) == 8
    assert {r.pom for r in vt.removed} == {"svc-a/pom.xml", "svc-b/pom.xml"}
    assert svc_lines(ws, "svc-a") == [] and svc_lines(ws, "svc-b") == []
    # one round = every planned final build, in the verify order; each service build is journalled
    assert builds.tidy_labels() == ["tidy1-svc-a", "tidy1-svc-b"]
    assert [(e["build"], e["target"]) for e in events(ws, "version_tidy_build")] == [(1, "svc-a"), (1, "svc-b")]
    # one capture per service before the tidy, and once more after the confirming round (the measuring)
    assert [(e["target"], e["ok"]) for e in events(ws, "version_tidy_capture")] == [("svc-a", True), ("svc-b", True)] * 2
    assert vt.measured == "measured"
    assert {r.managed for r in vt.removed if r.key.endswith("lib-same")} == {"2.0"}
    assert tidy.calls[0] == ("plan", "any", ["com.example:svc-a", "com.example:svc-b"])
    assert [r.ok for r in orch._verify_results] == [True, True]
    assert_verdict_kept(report, ws, kb)


def test_msa_a_failed_capture_leaves_that_service_alone(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb, report = msa_run(cfg, tmp_path, monkeypatch, failing=("svc-b",))
    vt = report.version_tidy
    assert vt.state == "applied" and {r.pom for r in vt.removed} == {"svc-a/pom.xml"}
    assert svc_lines(ws, "svc-a") == [] and svc_lines(ws, "svc-b") == sorted(REL_ORDER)
    assert (ws.root / "svc-b" / "pom.xml").read_bytes() == builds.verify_poms["svc-b"]
    assert [(e["target"], e["ok"]) for e in events(ws, "version_tidy_capture")] == [("svc-a", True), ("svc-b", False)] * 2
    # both services are still built in the round
    assert builds.tidy_labels() == ["tidy1-svc-a", "tidy1-svc-b"]
    assert_verdict_kept(report, ws, kb)


def test_msa_no_capture_at_all_is_skipped(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb, report = msa_run(cfg, tmp_path, monkeypatch, failing=SERVICES)
    assert report.version_tidy.state == "skipped" and report.version_tidy.why == "no-capture"
    assert not builds.tidy_labels()


@pytest.mark.parametrize("engine", ENGINES)
def test_msa_round_one_failing_in_the_second_service_puts_the_class_back_everywhere(cfg, tmp_path, monkeypatch,
                                                                                       engine):
    orch, ws, tidy, builds, kb, report = msa_run(cfg, tmp_path, monkeypatch, engine=engine,
                                                 needs={"svc-b": {"newer"}})
    vt = report.version_tidy
    assert vt.state == "partial" and vt.builds == 2
    assert keys(vt.kept) == ["newer", "newer", "unknown", "unknown"]
    assert {r.pom for r in vt.kept} == {"svc-a/pom.xml", "svc-b/pom.xml"}
    assert svc_lines(ws, "svc-a") == ["newer", "unknown"] and svc_lines(ws, "svc-b") == ["newer", "unknown"]
    assert builds.tidy_labels() == ["tidy1-svc-a", "tidy1-svc-b", "tidy2-svc-a", "tidy2-svc-b"]
    assert subjects(ws)[-2:] == [TIDY_COMMIT, TIDY_PARTIAL_COMMIT]
    assert_verdict_kept(report, ws, kb)


def test_msa_reverted_leaves_every_service_as_built(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb, report = msa_run(cfg, tmp_path, monkeypatch, needs={"svc-a": {"same"}})
    vt = report.version_tidy
    assert vt.state == "reverted" and vt.builds == 3 and vt.removed == []
    for svc in SERVICES:
        assert (ws.root / svc / "pom.xml").read_bytes() == builds.verify_poms[svc]
    assert ws._git("diff", "--stat", builds.verify_head, "HEAD").stdout.strip() == ""
    # round 1 stops at the first failing build (svc-a), so svc-b is not built in the failing rounds
    assert builds.tidy_labels() == ["tidy1-svc-a", "tidy2-svc-a", "tidy3-svc-a"]
    assert_verdict_kept(report, ws, kb)


# ---------------------------------------------------------------------------------------------- review T5 to T8
import os  # noqa: E402

from sbmig.loop.orchestrator import FLAG_TIDY_UNCONFIRMED, UNCONFIRMED_LINE  # noqa: E402


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("needs, rels", [(("newer",), REL_ORDER), (("same",), ("same", "newer"))])
def test_s1_a_read_only_pom_is_still_put_back(cfg, tmp_path, monkeypatch, engine, needs, rels):
    """Reviewer's S1: the pom turns read-only during the failed build; the atomic replace still puts it back."""
    def lock(ws, n):
        if n == 1:
            os.chmod(ws.root / "pom.xml", 0o444)

    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, engine=engine, needs=needs, on_tidy=lock,
                                       rels=rels)
    try:
        report = orch.run()
    finally:
        os.chmod(ws.root / "pom.xml", 0o644)
    vt = report.version_tidy
    # round 2 needs the stand-in to write the read-only pom: it cannot (OSError), so the tidy puts everything back
    assert vt.state == "reverted" and vt.removed == [] and vt.builds == 1
    assert vt.why.startswith("error: PermissionError") and subjects(ws)[-1] == TIDY_REVERT_COMMIT
    assert_back_to_verify(ws, builds)
    assert report.success is True and run_exit_code(report) == 0 and FLAG_TIDY_UNCONFIRMED not in report.flags


@pytest.mark.parametrize("engine", ENGINES)
def test_t5_a_pom_that_cannot_be_put_back_is_unconfirmed(cfg, tmp_path, monkeypatch, engine):
    """The folder of the pom turns read-only during the failed build: nothing can replace the pom."""
    def lock(ws, n):
        if n == 1:
            os.chmod(ws.root, 0o555)

    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, engine=engine, needs=("newer",), on_tidy=lock)
    try:
        report = orch.run()
    finally:
        os.chmod(ws.root, 0o755)
    vt = report.version_tidy
    assert vt.state == "unconfirmed" and vt.why == "build-failed" and vt.builds == 1
    assert keys(vt.removed) == sorted(REL_ORDER) and vt.kept == []        # the pom still lacks every row
    assert (ws.root / "pom.xml").read_bytes() != builds.verify_pom
    # the run is not a success: no build confirmed the delivered tree
    assert report.success is False and report.build_passed is False and run_exit_code(report) == 2
    assert FLAG_TIDY_UNCONFIRMED in report.flags
    line = UNCONFIRMED_LINE.format(poms="pom.xml", them="it", sha=builds.verify_head[:12])
    assert line in report.manual_followups
    assert " exit=2 build=FAIL" in report_result_line(report)
    # the history still says what the delivered pom holds, and the tidy's failed build left no error entry
    assert vt.commit == ws.head() and not ws.is_dirty()
    assert not any(TIDY_ERROR in (e.message or "") for e in report.error_entries)
    assert events(ws, "version_tidy")[0]["state"] == "unconfirmed"
    stored = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
    assert stored["success"] is False and stored["version_tidy"]["state"] == "unconfirmed"


def test_t5_partial_put_back_is_verified(cfg, tmp_path, monkeypatch):
    """A stand-in that also changes a pom it does not report: the check after re-applying catches it."""
    class Sloppy(Tidy):
        def apply(self, ws, plan, *, relations=REL_ORDER):
            out = super().apply(ws, plan, relations=relations)
            if relations != REL_ORDER:
                (ws.root / "other" / "pom.xml").write_text("<project>changed</project>\n")
            return out

    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, tidy=Sloppy(), needs=("newer",))
    (ws.root / "other").mkdir()
    (ws.root / "other" / "pom.xml").write_text("<project/>\n")
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "unconfirmed" and report.success is False and run_exit_code(report) == 2
    assert any("other/pom.xml" in f for f in report.manual_followups)


def test_t6_a_stop_request_during_the_capture(cfg, tmp_path, monkeypatch):
    """Reviewer's S2: the stop request arrives while the capture runs; nothing is applied or built."""
    def cap(ws, cfg, module=None, name="depmgmt.json"):
        if "final" in name:
            ws.stop_request_path.write_text("stop")
        return capture(ws, cfg, module=module, name=name)

    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, capture_fn=cap)
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "skipped" and vt.why == "stopped" and vt.builds == 0 and vt.commit == ""
    assert not builds.tidy_calls() and not [c for c in tidy.calls if c[0] == "plan"]
    assert_back_to_verify(ws, builds)
    assert report.success is True


def test_t7_no_candidate_means_no_capture(cfg, tmp_path, monkeypatch):
    captured: list[str] = []

    def cap(ws, cfg, module=None, name="depmgmt.json"):
        captured.append(name)
        return capture(ws, cfg, module=module, name=name)

    tidy = Tidy()
    asked: list[str] = []
    tidy.module.has_tidy_candidates = lambda ws, cfg, *, mode: asked.append(mode) or False
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, tidy=tidy, capture_fn=cap)
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "nothing" and vt.builds == 0 and vt.commit == "" and asked == ["any"]
    assert not any("final" in n for n in captured) and not tidy.calls


def test_t7_a_candidate_goes_on_to_the_capture(cfg, tmp_path, monkeypatch):
    tidy = Tidy()
    tidy.module.has_tidy_candidates = lambda ws, cfg, *, mode: True
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, tidy=tidy)
    assert orch.run().version_tidy.state == "applied"


def test_t8_commit_is_empty_when_the_tidy_committed_nothing(cfg, tmp_path, monkeypatch):
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, tidy=Tidy(rels=()))
    assert orch.run().version_tidy.commit == ""


# ---------------------------------------------------------------------------------------------- measuring the result
def measuring_capture(fail_second=False):
    """First final capture: what the planner sees; second: what Maven resolves in the delivered tree."""
    seen = {"final": 0}

    def fn(ws, cfg, module=None, name="depmgmt.json"):
        if "final" in name:
            seen["final"] += 1
            if fail_second and seen["final"] > 1:
                return None
        p = logs_dir(ws) / f"effective-{name}"
        p.parent.mkdir(parents=True, exist_ok=True)
        managed = {f"com.example:lib-{r}": f"{r}-1" for r in REL_ORDER}       # the written versions: all "same"
        p.write_text(json.dumps({"managed": managed, "by_module": {"com.example:demo": {"managed": managed}}}))
        return p
    return fn, seen


@pytest.mark.parametrize("engine", ENGINES)
def test_measured_values_replace_a_wrong_prediction(cfg, tmp_path, monkeypatch, engine):
    cap, seen = measuring_capture()
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, engine=engine, capture_fn=cap)
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "applied" and vt.measured == "measured" and seen["final"] == 2
    # the planner said managed 2.0 for every row; Maven uses the written versions: every row is corrected
    assert {(r.managed, r.relation) for r in vt.removed} == {(f"{r}-1", "same") for r in REL_ORDER}
    assert vt.corrected == 4
    ev = events(ws, "version_tidy")[0]
    assert ev["measured"] == "measured" and ev["corrected"] == 4


def test_partial_measures_removed_rows_only(cfg, tmp_path, monkeypatch):
    cap, seen = measuring_capture()
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, capture_fn=cap, needs=("newer",))
    vt = orch.run().version_tidy
    assert vt.state == "partial" and vt.measured == "measured" and vt.corrected == 2
    assert {r.managed for r in vt.removed} == {"same-1", "older-1"}
    assert {(r.managed, r.relation) for r in vt.kept} == {("2.0", "newer"), ("2.0", "unknown")}   # not adopted


def test_a_failed_second_capture_keeps_the_planned_values(cfg, tmp_path, monkeypatch):
    cap, seen = measuring_capture(fail_second=True)
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, capture_fn=cap)
    report = orch.run()
    vt = report.version_tidy
    assert vt.state == "applied" and vt.measured == "planned" and vt.corrected == 0 and seen["final"] == 2
    assert {(r.managed, r.relation) for r in vt.removed} == {("2.0", r) for r in REL_ORDER}
    assert report.success is True and events(ws, "version_tidy")[0]["measured"] == "planned"


def test_a_stop_request_skips_the_measuring(cfg, tmp_path, monkeypatch):
    cap, seen = measuring_capture()

    def stop(ws, n):
        ws.stop_request_path.write_text("stop")

    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, capture_fn=cap, on_tidy=stop)
    vt = orch.run().version_tidy
    assert vt.state == "applied" and vt.measured == "planned" and seen["final"] == 1


@pytest.mark.parametrize("needs", [("same",), ()])
def test_no_measuring_unless_a_build_confirmed_a_removal(cfg, tmp_path, monkeypatch, needs):
    cap, seen = measuring_capture()
    rels = REL_ORDER if needs else ()
    orch, ws, tidy, builds, kb = setup(cfg, tmp_path, monkeypatch, capture_fn=cap, needs=needs,
                                       tidy=Tidy(rels=rels))
    vt = orch.run().version_tidy
    assert vt.state in ("reverted", "nothing") and vt.measured == "" and seen["final"] <= 1
