"""The framework upgrade at intake (docs/FW-UPGRADE.md section 11): a run in flow `full` with
the framework mode `upgrade` raises the in-house framework to its Spring Boot line and turns the classic project into a
Spring Boot project in place, right after the as-is snapshot and before the build-tool check, commits it as the second
commit, and the run goes on as a framework run in the reduced scope.

The real pipeline (`sbmig.fwupgrade.pipeline`) runs on hand-made projects (tests/fwupgrade/test_pipeline.py); the
repository lookup and the Boot BOM facts are fakes, so no Maven and no network. Scenarios U9 to U12 of
docs/FW-UPGRADE.md section 13 are here; the build and the start of an upgraded project are in
tests/fwupgrade/test_pipeline_boot.py."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from sbmig.cli import run_exit_code
from sbmig.core.models import FrameworkEvidence, FrameworkUse, Phase
from sbmig.core.workspace import Workspace
from sbmig.fwupgrade.model import EDIT_DELETE, EDIT_MOVE, EDIT_WRITE, Edit
from sbmig.loop import upgrade as up
from sbmig.loop.upgrade import (
    FLAG_FAILED,
    FLAG_UNAVAILABLE,
    FLAG_UPGRADED,
    SKIPPED_LINE,
    UPGRADE_COMMIT,
    ApplyRefused,
    EditApplier,
)
from sbmig.report.result_line import report_attention
from tests.fwupgrade.test_pipeline import CORE, FW, PASSWORD, classic, datasource, pom, write

from .fakes import FakeBuildRunner, journal_events, make_profile, ok_build
from .test_orchestrator import make_orch

TARGET = "2.0.0"
APP = "src/main/java/com/example/shop/boot/ShopWebApplication.java"


class Lookup:
    """A repository lookup that knows `versions` per g:a."""

    def __init__(self, versions: dict[str, list[str]] | None = None):
        self.table = {f"{FW}:{CORE}": ["1.0.0", TARGET]} if versions is None else versions
        self.asked: list[tuple[str, str]] = []

    def versions(self, g, a):
        self.asked.append((g, a))
        return list(self.table.get(f"{g}:{a}", []))


@pytest.fixture(autouse=True)
def bom(monkeypatch):
    """The Boot BOM facts without reading a pom."""
    from sbmig.build import boot_bom
    facts = boot_bom.BootBomFacts(version="4.1.0", managed={"org.springframework:spring-webmvc": "7.0.1"},
                                  properties={"spring-framework.version": "7.0.1"}, sources=["fake"])
    monkeypatch.setattr(boot_bom, "load_boot_bom_facts", lambda cfg, version=None: facts)
    return facts


@pytest.fixture()
def cfg(cfg, tmp_path):
    """The shared config with a configured framework, mode `upgrade` and an empty local repository."""
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = [CORE]
    c.framework.mode = "upgrade"
    c.build.local_repo = str(tmp_path / "m2")
    c.upgrade.versions = {"org.jboss:jboss-vfs": "3.3.2.Final"}
    c.upgrade.min_version = TARGET                # the stand-in's Boot line starts at 2.0.0 (docs/FW-UPGRADE.md section 1)
    return c


def _project(tmp_path: Path, name: str = "shop-app", **kw) -> Path:
    src = tmp_path / "src" / name
    classic(src, **kw)
    # an ignored existing file the upgrade would change stops the step, so the default project's
    # application.properties is tracked; its ignore rules still hide other files
    write(src, ".gitignore", "*.local.properties\nlocal/\n")
    write(src, "src/main/resources/application.properties", "own.key=own value\n")
    write(src, "src/main/resources/dev.local.properties", "dev.key=dev value\n")      # ignored by git
    write(src, "local/notes.txt", "hand notes of the owners\n")
    return src


def _ws(tmp_path: Path, src: Path | None = None, **kw) -> Workspace:
    return Workspace.from_input(src or _project(tmp_path, **kw), tmp_path / "out", run_id="t-up")


def _orch(cfg, ws, lookup: Lookup | None = None, **kw):
    kw.setdefault("build", FakeBuildRunner(ws, fn=lambda w, c: ok_build(c.get("goal") or "compile")))
    orch = make_orch(cfg, ws, **kw)
    lk = Lookup() if lookup is None else lookup
    orch._upgrade_lookup = lambda: lk
    return orch


def _events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


def _subjects(ws: Workspace) -> list[str]:
    return ws._git("log", "--reverse", "--format=%s").stdout.splitlines()


def _bytes_tree(root: Path) -> dict[str, tuple[bytes, int]]:
    out: dict[str, tuple[bytes, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        if rel == Path("."):
            dirnames[:] = [d for d in dirnames if d != ".git"]
        for d in dirnames:
            out[(rel / d).as_posix() + "/"] = (b"", stat.S_IMODE(os.lstat(Path(dirpath) / d).st_mode))
        for f in filenames:
            p = Path(dirpath) / f
            out[(rel / f).as_posix()] = (p.read_bytes(), stat.S_IMODE(os.lstat(p).st_mode))
    return out


def _snapshot(ws: Workspace) -> dict[str, tuple[bytes, int]]:
    ws.git_init()
    return _bytes_tree(ws.root)


def _untouched(ws: Workspace, before) -> None:
    assert _bytes_tree(ws.root) == before
    assert set(_subjects(ws)) == {"sbmig: as-is snapshot"} and not ws.is_dirty()
    assert not (ws.run_dir / "upgrade" / "asis").exists() and not (ws.run_dir / "upgrade" / "apply.json").exists()


def _reason(ws) -> str:
    return _events(ws, "abort")[0]["reason"]


# ---------------------------------------------------------------- an upgraded run: helpers


def _fw_profile(case=None, *, evidence: bool = True, scope: str = "jdk-jakarta", version: str = "1.0.0"):
    """The analysis of the uploaded tree (the framework still on 1.0.0)."""
    from sbmig.core.models import CaseType
    p = make_profile(case=case or CaseType.SPRING_LEGACY)
    ev = [FrameworkEvidence(artifact=f"{FW}:{CORE}", version=version, source="direct", where="pom.xml")]
    p.framework = FrameworkUse(patterns=[CORE], evidence=ev if evidence else [], scope=scope, name="Example",
                               fix_loop=False)
    p.source.java_files = 3
    return p


def _run_orch(cfg, ws, **kw):
    """An orchestrator with the real planner, the analysis above and the fake Maven / OpenRewrite."""
    from sbmig.plan import build_plan
    kw.setdefault("profile", _fw_profile())
    kw.setdefault("planner", lambda p, c, k: build_plan(p, c, k))
    return _orch(cfg, ws, **kw)


def _full_run(cfg, ws, **kw):
    orch = _run_orch(cfg, ws, **kw)
    report = orch.run()
    assert FLAG_UPGRADED in report.flags and "aborted" not in report.flags, report.manual_followups[:3]
    return report


def _refused(report, ws, before, *words: str) -> str:
    assert FLAG_UNAVAILABLE in report.flags and "aborted" in report.flags and run_exit_code(report) == 3
    reason = _reason(ws)
    assert reason.startswith(up.UNAVAILABLE_PREFIX)
    for w in words:
        assert w in reason, reason
    assert report.manual_followups[0] == f"run aborted: {reason}"
    assert not _events(ws, "framework_upgrade_planned") and not _events(ws, "analyze")
    _untouched(ws, before)
    return reason


# ---------------------------------------------------------------- mode plumbing


def test_other_modes_never_upgrade(cfg, tmp_path):
    for i, mode in enumerate(("reduced", "convert")):
        ws = Workspace.from_input(_project(tmp_path / str(i)), tmp_path / "out", run_id=f"t-m{i}")
        c = cfg.model_copy(deep=True)
        c.convert.enabled = False
        report = _run_orch(c, ws).run(framework_mode="reduced" if mode == "convert" else mode)
        assert report.upgrade is None and FLAG_UPGRADED not in report.flags
        assert UPGRADE_COMMIT not in _subjects(ws) and not _events(ws, "framework_upgrade_planned")


def test_remediation_flow_ignores_the_mode(cfg, tmp_path):
    ws = _ws(tmp_path)
    orch = _orch(cfg, ws)
    with orch._run_guard(False, flow="remediation", framework_mode="upgrade") as report:
        assert orch.framework_mode == "" and orch._intake_upgrade(report) is True
    assert report.upgrade is None and not orch.upgrade_planned


@pytest.mark.parametrize("change", ["disabled", "no_min_version", "no_name"])
def test_an_unavailable_server_default_runs_as_reduced(cfg, tmp_path, change):
    if change == "disabled":
        cfg.upgrade.enabled = False
    elif change == "no_min_version":
        cfg.upgrade.min_version = ""                 # availability needs the first version of the Boot line
    else:
        cfg.framework.artifacts = []
        cfg.framework.name = ""
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    assert report.framework_mode == "reduced" and "aborted" not in report.flags and report.upgrade is None
    ev = _events(ws, "framework_mode")[0]
    assert ev["framework_mode"] == "reduced" and ev["chosen"] is False
    if change != "no_name":
        assert "upgrade is not available" in ev["fallback"]


def test_the_shipped_default_way_is_the_upgrade(cfg, tmp_path):
    """Nothing chosen and nothing configured for `framework.mode`: a server set up for the upgrade upgrades."""
    import yaml

    from sbmig.core.config import DEFAULT_CONFIG_PATH, FrameworkConfig
    shipped = yaml.safe_load(Path(DEFAULT_CONFIG_PATH).read_text(encoding="utf-8"))
    assert FrameworkConfig().mode == "upgrade" and shipped["framework"]["mode"] == "upgrade"
    cfg.framework.mode = FrameworkConfig().mode
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    ev = _events(ws, "framework_mode")[0]
    assert report.framework_mode == "upgrade" and ev["chosen"] is False and "fallback" not in ev
    assert _events(ws, "framework_upgrade_planned")


def test_mode_upgrade_default_and_explicit(cfg, tmp_path):
    ws = _ws(tmp_path)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    assert report.framework_mode == "upgrade" and _events(ws, "framework_upgrade_planned")
    c = cfg.model_copy(deep=True)
    c.framework.mode = "reduced"
    ws2 = Workspace.from_input(_project(tmp_path / "b"), tmp_path / "out", run_id="t-up-2")
    report2 = _orch(c, ws2).run(stop_after=Phase.INTAKE, framework_mode="upgrade")
    assert report2.framework_mode == "upgrade" and _events(ws2, "framework_upgrade_planned")


def test_cli_and_api_take_the_third_value(tmp_path, monkeypatch, repo_root):
    import sbmig.loop
    from typer.testing import CliRunner

    from sbmig.cli import app
    from sbmig.core.models import CaseType, RunReport, utcnow
    seen: dict = {}

    class FakeOrch:
        def __init__(self, cfg, ws, **kw):
            pass

        def run(self, stop_after=None, dry_run=False, **kw):
            seen.update(kw)
            return RunReport(run_id="r", project_name="p", case_type=CaseType.UNKNOWN, started_at=utcnow(),
                             success=True)

    monkeypatch.setattr(sbmig.loop, "Orchestrator", FakeOrch)
    src = tmp_path / "proj"
    src.mkdir()
    (src / "pom.xml").write_text("<project/>")
    res = CliRunner().invoke(app, ["run", str(src), "--config", str(repo_root / "config" / "artifacts.local-e2e.yml"),
                                   "--out", str(tmp_path / "out"), "--run-id", "u1", "--framework-mode", "upgrade"])
    assert res.exit_code == 0, res.output
    assert seen == {"framework_mode": "upgrade"}
    assert "upgrade" in CliRunner().invoke(app, ["run", "--help"]).output


# ---------------------------------------------------------------- refusals at intake


def test_refused_when_upgrade_is_switched_off(cfg, tmp_path):
    cfg.upgrade.enabled = False
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    _refused(_run_orch(cfg, ws).run(framework_mode="upgrade"), ws, before, "upgrade.enabled")


def test_refused_without_a_min_version(cfg, tmp_path):
    cfg.upgrade.min_version = ""
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    _refused(_run_orch(cfg, ws).run(framework_mode="upgrade"), ws, before, "upgrade.min_version is empty")


def test_refused_without_a_framework_name(cfg, tmp_path):
    cfg.framework.artifacts = []
    cfg.framework.name = ""
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    _refused(_run_orch(cfg, ws).run(framework_mode="upgrade"), ws, before, "framework.name")


def test_refused_when_the_rules_do_not_load(cfg, tmp_path, monkeypatch):
    import sbmig.fwupgrade.rules as r

    def broken(*a, **k):
        raise r.RulesError("bad rules")
    monkeypatch.setattr(r, "load_rules", broken)
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    _refused(_run_orch(cfg, ws).run(), ws, before, "rules could not be loaded")


def test_no_release_of_the_core(cfg, tmp_path):
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    _refused(_run_orch(cfg, ws, lookup=Lookup({})).run(), ws, before, f"{FW}:{CORE}", "upgrade.version")


def test_below_the_minimum_version(cfg, tmp_path):
    cfg.upgrade.min_version = "3.0.0"
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    _refused(_run_orch(cfg, ws).run(), ws, before, f"{FW}:{CORE} {TARGET}", "upgrade.min_version 3.0.0")


def test_finding4_the_newest_release_equal_to_the_current_version_stops(cfg, tmp_path):
    """The repository has only the classic line; the run must not convert the
    project on it."""
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    _refused(_run_orch(cfg, ws, lookup=Lookup({f"{FW}:{CORE}": ["1.0.0"]})).run(), ws, before,
             f"{FW}:{CORE} 1.0.0", "upgrade.min_version 2.0.0")


def test_configured_version_not_published(cfg, tmp_path):
    cfg.upgrade.version = "9.9.9"
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    _refused(_run_orch(cfg, ws).run(), ws, before, "9.9.9")


def test_a_version_only_in_the_local_repository_counts_as_published(cfg, tmp_path):
    """The stand-in is installed locally only: the lookup does not list it, its pom is there."""
    cfg.upgrade.version = "2.0.0"
    d = tmp_path / "m2" / "com" / "example" / "fw" / CORE / "2.0.0"
    d.mkdir(parents=True)
    (d / f"{CORE}-2.0.0.pom").write_text("<project/>")
    ws = _ws(tmp_path)
    _run_orch(cfg, ws, lookup=Lookup({})).run(stop_after=Phase.INTAKE)
    assert _events(ws, "framework_upgrade_planned")[0]["to_version"] == "2.0.0"


def test_finding10_a_failed_download_marker_is_not_a_release(cfg, tmp_path):
    """A folder with only `*.lastUpdated` is what Maven leaves after a failed download."""
    cfg.upgrade.version = "2.5.0"
    d = tmp_path / "m2" / "com" / "example" / "fw" / CORE / "2.5.0"
    d.mkdir(parents=True)
    (d / f"{CORE}-2.5.0.pom.lastUpdated").write_text("#NOTE: failed\n")
    assert not up.local_has(tmp_path / "m2", FW, CORE, "2.5.0")
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    _refused(_run_orch(cfg, ws, lookup=Lookup({})).run(), ws, before, "has no release 2.5.0")


def test_min_version_uses_maven_ordering(cfg, tmp_path):
    cfg.upgrade.min_version = "2.0.0.RELEASE"         # equal to 2.0.0 in Maven's ordering
    ws = _ws(tmp_path)
    _run_orch(cfg, ws).run(stop_after=Phase.INTAKE)
    assert _events(ws, "framework_upgrade_planned")


# ---------------------------------------------------------------- nothing to do


def test_not_a_framework_project_is_an_ordinary_run(cfg, tmp_path):
    src = tmp_path / "src" / "plain"
    write(src, "pom.xml", pom(version=""))
    write(src, "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    ws = _ws(tmp_path, src)
    lookup = Lookup()
    report = _orch(cfg, ws, lookup=lookup).run(stop_after=Phase.INTAKE)
    assert not any(f.startswith("aborted") for f in report.flags) and report.upgrade is None
    assert not [e for e in journal_events(ws) if str(e.get("event", "")).startswith("framework_upgrade")]
    assert lookup.asked == []


def test_finding7_a_tree_without_root_pom_gets_its_aggregator_first(cfg, tmp_path):
    """Sibling poms only. The intake generates the root aggregator, then decides."""
    src = tmp_path / "src" / "siblings"
    classic(src / "web")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-sib")
    _run_orch(cfg, ws).run(stop_after=Phase.INTAKE, framework_mode="upgrade")
    assert (ws.root / "pom.xml").is_file()
    assert _events(ws, "framework_upgrade_planned")


def test_a_tree_still_without_root_pom_says_so(cfg, tmp_path, monkeypatch):
    from sbmig.fwupgrade import pipeline
    from sbmig.fwupgrade.model import Summary
    monkeypatch.setattr(pipeline, "upgradable_summary", lambda *a, **k: Summary(
        framework=False, reason="the project has no readable root pom"))
    src = tmp_path / "src" / "nopom"
    write(src, "web/src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    ws = _ws(tmp_path, src)
    orch = _orch(cfg, ws)
    with orch._run_guard(False, framework_mode="upgrade") as report:
        assert orch._intake_upgrade(report) is True
        # nothing is said before the analysis: a project without the framework is an ordinary run
        assert not _events(ws, "framework_upgrade_skipped")
        orch._upgrade_not_applied(report, _fw_profile().framework)
    assert up.NO_ROOT_POM_LINE in report.manual_followups
    assert _events(ws, "framework_upgrade_skipped")[0]["reason"] == up.SKIP_NO_ROOT_POM


def test_already_on_the_boot_line_continues_as_reduced(cfg, tmp_path):
    cfg.upgrade.version = TARGET
    src = tmp_path / "src" / "boot"
    write(src, "pom.xml", pom(version=TARGET))
    write(src, "src/main/java/com/example/shop/App.java",
          "package com.example.shop;\n@org.springframework.boot.autoconfigure.SpringBootApplication\nclass App {}\n")
    ws = _ws(tmp_path, src)
    before = _snapshot(ws)
    report = _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    assert "aborted" not in report.flags and SKIPPED_LINE in report.manual_followups
    assert "in Spring Boot style" in SKIPPED_LINE
    assert report.upgrade is not None and report.upgrade.upgraded is False and report.upgrade.framework == "Example"
    assert _events(ws, "framework_upgrade_skipped")[0]["reason"] == up.SKIP_BOOT_LINE
    _untouched(ws, before)


def test_edits_that_come_out_empty_are_skipped_with_their_own_line(cfg, tmp_path, monkeypatch):
    from sbmig.fwupgrade import pipeline
    from sbmig.fwupgrade.model import UpgradeResult
    monkeypatch.setattr(pipeline, "upgrade_project",
                        lambda *a, **k: UpgradeResult(upgraded=False, reason="nothing to change: x", framework="Example"))
    ws = _ws(tmp_path)
    orch = _run_orch(cfg, ws, rewrite=JakartaRewrite(ws))
    report = orch.run()
    assert SKIPPED_LINE not in report.manual_followups
    assert _events(ws, "framework_upgrade_skipped")[0]["reason"] == up.SKIP_NOTHING
    assert UPGRADE_COMMIT not in _subjects(ws) and "aborted" not in report.flags
    # the line names the recipes the run applied (the full case's sets), never the reduced label
    ran = [ev for ev in _events(ws, "rewrite") if ev["ok"]][0]["recipes"]
    line = up.skipped_line(up.SKIP_NOTHING, ran)
    assert line in report.manual_followups and up.skip_reason_of(line) == up.SKIP_NOTHING
    assert line.startswith(up.NOTHING_TO_CHANGE_LINE + up.RECIPES_APPLIED_TAIL)
    assert "JDK 21 and Jakarta only" not in line and "UpgradeToJava21" in line
    ko = [ln for ln in report.manual_followups if "프레임워크는 올리지 않았습니다" in ln]
    assert ko and "이번 실행에서 적용한 자동 변환 레시피: " in ko[0] and "JDK 21과 Jakarta만" not in " ".join(report.manual_followups)
    use = orch.profile.framework
    assert "framework upgrade planned" not in use.reason and use.way == ""
    notes = orch.plan.notes
    assert not any("(upgrade.fix_loop)" in n for n in notes)
    assert any(n.startswith("scope: jdk-jakarta") and "framework upgrade not applied (nothing to change)" in n
               and "UpgradeToJava21" in n and "(framework.fix_loop)" in n for n in notes)
    saved = json.loads((ws.run_dir / "plan.json").read_text())
    assert not any("(upgrade.fix_loop)" in n for n in saved["notes"])


def test_dry_run_never_writes(cfg, tmp_path):
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    lookup = Lookup()
    orch = _run_orch(cfg, ws, lookup=lookup)
    orch.run(dry_run=True)
    # a dry run gathers the facts and marks the profile, so its plan is the real run's
    assert _events(ws, "framework_upgrade_planned")[0]["dry_run"] is True and lookup.asked
    assert orch.profile.framework.way == "upgrade"
    assert "transform.framework_upgrade" in [s.id for s in orch.plan.steps]
    ev = _events(ws, "framework_upgrade_skipped")
    assert ev and ev[0]["reason"] == "dry_run"
    _untouched(ws, before)


def test_a_dry_run_reports_an_unavailable_upgrade(cfg, tmp_path):
    ws = _ws(tmp_path)
    report = _run_orch(cfg, ws, lookup=Lookup({})).run(dry_run=True)
    assert FLAG_UNAVAILABLE in report.flags


# ---------------------------------------------------------------- the step after the recipes


class JakartaRewrite:
    """A fake OpenRewrite run that moves the project's servlet types to jakarta (what the recipes do)."""

    def __init__(self, ws):
        self.ws = ws
        self.calls = 0

    def run(self, recipes, module=None, dry_run=False, label="", **kw):
        from sbmig.core.models import RewriteResult
        self.calls += 1
        rel = "src/main/java/com/example/shop/web/OrderService.java"
        self.ws.write(rel, "package com.example.shop.web;\n\nimport jakarta.servlet.Filter;\n\n"
                           "public class OrderService {}\n")
        return RewriteResult(ok=True, recipes=[r.id for r in recipes], changed_files=[rel])


def test_the_upgrade_runs_after_the_recipes(cfg, tmp_path):
    ws = _ws(tmp_path)
    rw = JakartaRewrite(ws)
    report = _full_run(cfg, ws, rewrite=rw)
    subjects = _subjects(ws)
    assert subjects[0] == "sbmig: as-is snapshot" and UPGRADE_COMMIT in subjects
    assert subjects.index("rewrite: transform.rewrite") < subjects.index(UPGRADE_COMMIT)
    steps = [e["step"] for e in journal_events(ws) if e.get("event") == "step_start"]
    assert steps.index("transform.rewrite") < steps.index("transform.framework_upgrade") < steps.index("verify.build")
    names = [e.get("event") for e in journal_events(ws)]
    assert names.index("framework_upgrade_planned") < names.index("analyze") < names.index("framework_upgraded")
    assert rw.calls == 1 and report.upgrade.upgraded
    # the recipes' change stays, the upgrade sits on top of it
    assert "jakarta.servlet" in (ws.root / "src/main/java/com/example/shop/web/OrderService.java").read_text()
    assert (ws.root / APP).is_file()


def test_the_intake_makes_no_edit(cfg, tmp_path):
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    report = _run_orch(cfg, ws).run(stop_after=Phase.PLAN)
    assert report.upgrade is None and FLAG_UPGRADED not in report.flags
    ev = _events(ws, "framework_upgrade_planned")[0]
    assert {k: ev[k] for k in ("framework", "from_version", "to_version", "boot_version", "source")} == {
        "framework": "Example", "from_version": "1.0.0", "to_version": TARGET,
        "boot_version": cfg.target.spring_boot_version, "source": "repository"}
    _untouched(ws, before)


def test_the_fix_loop_gets_the_upgrade_at_the_step(cfg, tmp_path):
    ws = _ws(tmp_path)
    orch = _run_orch(cfg, ws)
    seen = {}
    real = orch._upgrade_refresh

    def spy(report):
        seen["before"] = orch.loop.upgrade
        real(report)
        seen["after"] = orch.loop.upgrade
        seen["resolver"] = orch.loop._version_resolver
    orch._upgrade_refresh = spy
    report = orch.run()
    assert seen["before"] is None and seen["after"] is report.upgrade and seen["resolver"] is not None
    assert _events(ws, "framework_upgrade_facts")


def test_a_raising_pipeline_at_the_step_stops_the_run(cfg, tmp_path, monkeypatch):
    from sbmig.fwupgrade import pipeline

    def boom(*a, **k):
        raise RuntimeError("pipeline bug")
    monkeypatch.setattr(pipeline, "upgrade_project", boom)
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    report = _run_orch(cfg, ws).run()
    assert FLAG_FAILED in report.flags and run_exit_code(report) == 3
    assert _reason(ws) == f"{up.FAILED_PREFIX}RuntimeError: pipeline bug — the project was left as the recipes left it"
    assert not [e for e in journal_events(ws) if e.get("event") == "step_start" and e["step"] == "verify.build"]
    _untouched(ws, before)


def test_problems_in_the_result_abort_before_any_write(cfg, tmp_path):
    ws = _ws(tmp_path)
    write(ws.root, "src/main/webapp/WEB-INF/web.xml", "<web-app><broken></web-app>")
    before = _snapshot(ws)
    report = _run_orch(cfg, ws).run()
    assert FLAG_FAILED in report.flags and "web.xml could not be parsed" in _reason(ws)
    assert _reason(ws).endswith("the project was left as the recipes left it")
    _untouched(ws, before)


def test_a_check_problem_aborts(cfg, tmp_path, monkeypatch):
    from sbmig.fwupgrade import pipeline
    monkeypatch.setattr(pipeline, "check_result", lambda root, res, *a: ["x.xml: 2 edits for one path"])
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    report = _run_orch(cfg, ws).run()
    assert FLAG_FAILED in report.flags and "2 edits for one path" in _reason(ws)
    _untouched(ws, before)


# ---------------------------------------------------------------- upgraded


def test_upgraded_run_commits_records_and_goes_on(cfg, tmp_path):
    ws = _ws(tmp_path)
    report = _full_run(cfg, ws)
    assert UPGRADE_COMMIT in _subjects(ws)
    sha = report.upgrade.commit
    assert FLAG_UPGRADED not in report_attention(report, 0)
    assert ws.base_commit() == ws.first_commit() != sha          # the code-change base stays the as-is snapshot
    u = report.upgrade
    assert u.upgraded and u.from_version == "1.0.0" and u.to_version == TARGET
    assert u.boot_version == cfg.target.spring_boot_version and u.kept_xml == ["classpath:applicationContext.xml"]
    assert (ws.root / APP).is_file() and not (ws.root / "src/main/webapp/WEB-INF/web.xml").exists()
    props = (ws.root / "src/main/resources/application.properties").read_text()
    assert props.startswith("own.key=own value\n") and "spring.datasource.url=${db.url}" in props
    # the tracked application.properties is in the commit; the ignored file the upgrade did not touch is not
    names = ws._git("show", "--name-only", "--format=", sha).stdout
    assert "src/main/resources/application.properties" in names and "dev.local.properties" not in names
    ev = _events(ws, "framework_upgraded")[0]
    assert ev["to_version"] == TARGET and ev["commit"] == sha and ev["items_total"] == u.items_total
    assert ev["modules"] == [{"path": ".", "web": "true", "packaging": "war", "from_version": "1.0.0",
                              "boot_style": "false", "changed": "true", "edited": "true"}] and ev["moved"] == 0
    udir = ws.run_dir / "upgrade"
    summary = json.loads((udir / "summary.json").read_text())
    assert summary["commit"] == sha and summary["upgraded"] is True
    items = json.loads((udir / "items.json").read_text())
    assert len(items) == u.items_total and {"code", "file", "what"} == set(items[0])
    assert not (udir / "asis").exists() and not (udir / "apply.json").exists()
    assert report.success


def test_report_items_are_capped_by_the_rules(cfg, tmp_path):
    cfg.upgrade.rules = {"report": {"max_items": 1}}
    ws = _ws(tmp_path)
    u = _full_run(cfg, ws).upgrade
    assert len(u.items) == 1 and u.items_total > 1
    assert len(json.loads((ws.run_dir / "upgrade" / "items.json").read_text())) == u.items_total


def test_family_prefixes_reach_the_rules(cfg):
    cfg.framework.artifacts = [CORE, "com.example.fw:example-batch-*"]
    over = up.rules_overlay(cfg)
    assert over["upgrade"]["family_prefixes"] == ["example-fw-", "example-batch-"]
    assert over["upgrade"]["min_version"] == "2.0.0"


def test_the_literal_password_reaches_no_record(cfg, tmp_path):
    ws = _ws(tmp_path, ds=datasource(password=PASSWORD))
    report = _full_run(cfg, ws)
    assert any(i["code"] == "DATASOURCE_KEPT" for i in report.upgrade.items)
    for f in ("report.json", "journal.jsonl", "sbmig.log", "upgrade/summary.json", "upgrade/items.json"):
        p = ws.run_dir / f
        if p.exists():
            assert PASSWORD not in p.read_text(encoding="utf-8", errors="replace"), f
    assert PASSWORD not in (ws.root / "src/main/resources/application.properties").read_text()
    assert PASSWORD not in (ws.root / APP).read_text()


SECRET = "Zq9-Secr3t-77"


def test_web_xml_values_that_look_like_secrets_reach_no_record(cfg, tmp_path):
    """Credential-looking values in web.xml (context-param, init-params, env-entry)."""
    body = (f"  <context-param><param-name>jdbcPassword</param-name><param-value>{SECRET}</param-value>"
            "</context-param>\n"
            "  <filter><filter-name>auth</filter-name><filter-class>com.example.shop.web.AuthFilter</filter-class>"
            f"<init-param><param-name>apiKey</param-name><param-value>{SECRET}</param-value></init-param></filter>\n"
            "  <filter-mapping><filter-name>auth</filter-name><url-pattern>/*</url-pattern></filter-mapping>\n"
            "  <env-entry><env-entry-name>dbPass</env-entry-name><env-entry-type>java.lang.String</env-entry-type>"
            f"<env-entry-value>{SECRET}</env-entry-value></env-entry>\n")
    ws = _ws(tmp_path, web_body=body)
    _full_run(cfg, ws)
    root = ws.root.resolve()
    hits = [p.relative_to(ws.run_dir).as_posix() for p in ws.run_dir.rglob("*")
            if p.is_file() and root not in p.resolve().parents and p.name != "result.zip"
            and SECRET.encode() in p.read_bytes()]
    assert set(hits) <= {"changes.patch", "codediff/patch.bin"}, hits
    gen = [p for p in root.rglob("*") if p.is_file() and ("/boot/" in p.as_posix() or p.name == "application.properties")]
    assert not [p for p in gen if SECRET.encode() in p.read_bytes()]
    patch = (ws.run_dir / "changes.patch").read_text(errors="replace")
    assert not [ln for ln in patch.splitlines() if SECRET in ln and ln[:1] == "+"]


# ---------------------------------------------------------------- U12: nothing is lost


def _fail_after(n: int, exc: BaseException):
    real = EditApplier._one
    count = {"n": 0}

    def one(self, e):
        count["n"] += 1
        if count["n"] > n:
            raise exc
        return real(self, e)
    return one


@pytest.mark.parametrize("n", [0, 1, 3])
def test_a_write_failing_half_way_puts_the_tree_back(cfg, tmp_path, monkeypatch, n):
    monkeypatch.setattr(EditApplier, "_one", _fail_after(n, OSError(28, "No space left on device")))
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    assert ("src/main/resources/application.properties" in before) and ("local/notes.txt" in before)
    report = _run_orch(cfg, ws).run()
    assert FLAG_FAILED in report.flags and run_exit_code(report) == 3
    assert _reason(ws).endswith(" — the project was put back as the recipes left it"), _reason(ws)
    _untouched(ws, before)


def test_a_failing_commit_puts_the_tree_back(cfg, tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    real = ws.commit

    def commit(message, *a, **kw):
        if message == UPGRADE_COMMIT:
            real(message, *a, **kw)                  # the commit object exists, then the call fails
            raise RuntimeError("commit broke")
        return real(message, *a, **kw)

    monkeypatch.setattr(ws, "commit", commit)
    report = _run_orch(cfg, ws).run()
    assert FLAG_FAILED in report.flags and _reason(ws).endswith("put back as the recipes left it")
    _untouched(ws, before)
    assert ws._git("diff", "--cached", "--quiet", check=False).returncode == 0


def test_a_failed_upgrade_keeps_the_recipes_commit(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(EditApplier, "_one", _fail_after(2, OSError(28, "No space left on device")))
    ws = _ws(tmp_path)
    ws.git_init()
    rw = JakartaRewrite(ws)
    _run_orch(cfg, ws, rewrite=rw).run()
    after_recipes = (ws.root / "src/main/java/com/example/shop/web/OrderService.java").read_text()
    assert "jakarta.servlet" in after_recipes and _subjects(ws)[-1] == "rewrite: transform.rewrite"
    assert not ws.is_dirty() and (ws.root / "src/main/webapp/WEB-INF/web.xml").is_file()


def test_keyboard_interrupt_puts_back_and_reraises(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(EditApplier, "_one", _fail_after(2, KeyboardInterrupt()))
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    orch = _run_orch(cfg, ws)
    with pytest.raises(KeyboardInterrupt):
        orch.run()
    assert _bytes_tree(ws.root) == before


def test_a_failed_put_back_says_where_the_copies_are(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(EditApplier, "_one", _fail_after(2, OSError(5, "I/O error")))
    real_put, real_rollback = EditApplier._put, EditApplier.rollback

    def rollback(self):
        self._rolling = True
        return real_rollback(self)

    def put(self, rel, data, mode):
        if getattr(self, "_rolling", False):
            raise OSError(13, "Permission denied")
        return real_put(self, rel, data, mode)
    monkeypatch.setattr(EditApplier, "rollback", rollback)
    monkeypatch.setattr(EditApplier, "_put", put)
    ws = _ws(tmp_path)
    _snapshot(ws)
    report = _run_orch(cfg, ws).run()
    reason = _reason(ws)
    assert FLAG_FAILED in report.flags and "could not all be put back" in reason
    assert str(ws.run_dir / "upgrade" / "asis") in reason
    marker = json.loads((ws.run_dir / "upgrade" / "apply.json").read_text())
    assert marker["state"] == "incomplete" and marker["left"]
    assert (ws.run_dir / "upgrade" / "asis").is_dir()


# ---------------------------------------------------------------- the applier on its own


def test_applier_refuses_before_writing(tmp_path):
    root = tmp_path / "p"
    write(root, "a.xml", "<a/>")
    (root / "real").mkdir()
    os.symlink(root / "real", root / "link")
    os.symlink(root / "a.xml", root / "alink.xml")
    cases = [
        [Edit(EDIT_WRITE, "../out.xml", b"")],
        [Edit(EDIT_WRITE, "link/x.xml", b"")],
        [Edit(EDIT_WRITE, "alink.xml", b"")],
        [Edit(EDIT_DELETE, "missing.xml")],
        [Edit(EDIT_MOVE, "a.xml", b"", "a.xml")],
        [Edit(EDIT_WRITE, "a.xml", b"1"), Edit(EDIT_DELETE, "a.xml")],
        [Edit(EDIT_WRITE, ".git/config", b"")],
        [Edit(EDIT_WRITE, "real", b"")],
    ]
    for edits in cases:
        ap = EditApplier(root, edits, tmp_path / "aside", tmp_path / "apply.json")
        with pytest.raises(ApplyRefused):
            ap.check()
        assert not (tmp_path / "aside").exists() and not (tmp_path / "apply.json").exists()
    assert (root / "a.xml").read_text() == "<a/>" and not (tmp_path / "out.xml").exists()


def test_applier_writes_moves_removes_and_rolls_back(tmp_path):
    root = tmp_path / "p"
    write(root, "a.xml", "<a/>")
    write(root, "b.xml", "<b/>")
    write(root, "c.xml", "<c/>")
    os.chmod(root / "a.xml", 0o640)
    edits = [Edit(EDIT_WRITE, "a.xml", b"<a2/>"), Edit(EDIT_MOVE, "b.xml", b"<b2/>", "x/y/b.xml"),
             Edit(EDIT_DELETE, "c.xml"), Edit(EDIT_WRITE, "new/n.xml", b"<n/>")]
    before = _bytes_tree(root)
    ap = up.apply_edits(root, edits, tmp_path / "aside", tmp_path / "apply.json")
    assert (root / "a.xml").read_bytes() == b"<a2/>" and stat.S_IMODE(os.lstat(root / "a.xml").st_mode) == 0o640
    assert (root / "x/y/b.xml").read_bytes() == b"<b2/>" and not (root / "b.xml").exists()
    assert not (root / "c.xml").exists() and (root / "new/n.xml").is_file()
    assert json.loads((tmp_path / "apply.json").read_text())["state"] == "applying"
    assert sorted(ap.touched) == ["a.xml", "b.xml", "c.xml"] and sorted(ap.created) == ["new/n.xml", "x/y/b.xml"]
    problem, left = ap.rollback()
    assert problem == "" and left == [] and _bytes_tree(root) == before
    assert not (tmp_path / "aside").exists() and not (tmp_path / "apply.json").exists()


def test_applier_finish_removes_the_copies(tmp_path):
    root = tmp_path / "p"
    write(root, "a.xml", "<a/>")
    ap = up.apply_edits(root, [Edit(EDIT_WRITE, "a.xml", b"<b/>")], tmp_path / "aside", tmp_path / "apply.json")
    assert (tmp_path / "aside/a.xml").read_bytes() == b"<a/>"
    ap.finish()
    assert not (tmp_path / "aside").exists() and not (tmp_path / "apply.json").exists()


def test_applier_refuses_an_existing_aside_folder(tmp_path):
    root = tmp_path / "p"
    write(root, "a.xml", "<a/>")
    (tmp_path / "aside").mkdir()
    with pytest.raises(ApplyRefused):
        up.apply_edits(root, [Edit(EDIT_WRITE, "a.xml", b"<b/>")], tmp_path / "aside", tmp_path / "apply.json")
    assert (root / "a.xml").read_text() == "<a/>"


# ---------------------------------------------------------------- facts


def test_build_facts(cfg, tmp_path):
    from sbmig.fwupgrade.model import Summary
    from sbmig.fwupgrade.rules import load_rules
    s = Summary(framework=True, upgradable=True, group_id=FW, core=CORE, current_version="1.0.0")
    f = up.build_facts(cfg, Lookup({f"{FW}:{CORE}": ["1.0.0", "2.0.0", "2.1.0-RC1"]}), s, load_rules("Example"),
                       tmp_path / "m2")
    assert f.problem == "" and f.target == "2.0.0" and f.source == "repository"
    pf = f.pom
    assert pf.published(FW, CORE) and not pf.published(FW, "example-fw-batch")
    assert pf.managed("org.springframework", "spring-webmvc") and not pf.managed("x", "y")
    assert pf.bom_properties == {"spring-framework.version"}
    assert pf.managed_versions == {"org.springframework:spring-webmvc": "7.0.1"}
    assert pf.bom_property_values == {"spring-framework.version": "7.0.1"}
    # the libraries of kept classes the Boot BOM does not manage get a looked-up version too ("" = none found)
    assert pf.runtime_versions["org.jboss:jboss-vfs"] == "3.3.2.Final"
    assert pf.runtime_versions["commons-dbcp:commons-dbcp"] == ""
    assert pf.web_starter == ("org.springframework.boot", cfg.layout.starter_by_case["spring_legacy"])
    assert pf.boot_version == cfg.target.spring_boot_version


def test_upgrade_info_caps_items_and_carries_moved():
    from sbmig.fwupgrade.model import Item, UpgradeResult
    res = UpgradeResult(upgraded=True, framework="Example", items=[Item("NOT_WEB", "a", "b")] * 5,
                        counts={"poms": 2, "bad": True}, removed=["a.xml"], moved=["src/main/resources/b.xml"])
    info = up.upgrade_info(res, "abc", 2)
    assert info.items_total == 5 and len(info.items) == 2 and info.counts == {"poms": 2} and info.commit == "abc"
    assert info.removed == ["a.xml"] and info.moved == ["src/main/resources/b.xml"]


# ---------------------------------------------------------------- the profile and the plan


@pytest.mark.parametrize("fix_loop", [True, False])
def test_the_profile_of_an_upgraded_run_is_marked(cfg, tmp_path, fix_loop):
    cfg.upgrade.fix_loop = fix_loop
    cfg.framework.fix_loop = not fix_loop
    ws = _ws(tmp_path)
    orch = _run_orch(cfg, ws)
    orch.run(stop_after=Phase.ANALYZE)
    use = orch.profile.framework
    assert use.way == "upgrade" and use.fix_loop is fix_loop and use.scope == "jdk-jakarta"
    assert use.evidence[0].version == "1.0.0"                     # the analysis of the uploaded tree
    assert orch.no_fix_loop is (not fix_loop)
    assert json.loads((ws.run_dir / "profile.json").read_text())["framework"]["way"] == "upgrade"
    ev = _events(ws, "framework_project")[0]
    assert ev["way"] == "upgrade" and ev["fix_loop"] is fix_loop


@pytest.mark.parametrize("scope,evidence", [("full", True), ("jdk-jakarta", False), ("full", False)])
def test_findings_2_3_an_upgraded_run_never_gets_a_restructure(cfg, tmp_path, scope, evidence):
    """`framework.scope: full`, or no evidence of the analyzer's own."""
    cfg.framework.scope = scope
    ws = _ws(tmp_path)
    orch = _run_orch(cfg, ws, profile=_fw_profile(scope=scope, evidence=evidence))
    orch.run(stop_after=Phase.PLAN)
    use = orch.profile.framework
    assert use.way == "upgrade" and use.scope == "jdk-jakarta" and use.evidence
    assert orch.plan.scope == "jdk-jakarta"
    assert not any(s.id.startswith("restructure") for s in orch.plan.steps)
    assert "transform.framework_upgrade" in [s.id for s in orch.plan.steps]


def test_a_reduced_run_keeps_framework_fix_loop(cfg, tmp_path):
    cfg.framework.fix_loop = True
    cfg.upgrade.fix_loop = False
    ws = _ws(tmp_path)
    orch = _run_orch(cfg, ws)
    orch.run(stop_after=Phase.PLAN, framework_mode="reduced")
    assert orch.profile.framework.way == "" and orch.profile.framework.fix_loop is False   # the analyzer's value
    assert orch._fix_loop_key() == "framework.fix_loop"
    assert "transform.framework_upgrade" not in [s.id for s in orch.plan.steps]


def test_the_plan_of_an_upgraded_run(cfg, tmp_path):
    """The real planner on the marked profile: the full-run buckets of the uploaded case, then the step."""
    ws = _ws(tmp_path)
    orch = _run_orch(cfg, ws)
    orch.run(stop_after=Phase.PLAN)
    plan = orch.plan
    assert plan.scope == "jdk-jakarta"
    assert [s.id for s in plan.steps] == ["transform.rewrite", "transform.framework_upgrade", "verify.build"]
    ids = {r.id for r in plan.steps[0].recipes}
    assert set(cfg.openrewrite.recipes.jakarta) <= ids and set(cfg.openrewrite.recipes.spring_framework_7) <= ids
    assert f"framework upgrade planned to {TARGET} on Spring Boot {cfg.target.spring_boot_version}" in plan.notes[0]
    assert "upgraded at intake" not in " ".join(plan.notes) and "on the upgraded poms" not in plan.steps[0].reason


# ---------------------------------------------------------------- the code-change base


def test_the_code_change_base_stays_the_asis_snapshot(cfg, tmp_path):
    ws = _ws(tmp_path)
    report = _full_run(cfg, ws)
    assert ws.change_base_commit is None and ws.base_commit() == ws.first_commit()
    patch = Path(report.outputs["diff"]).read_text(encoding="utf-8")
    assert "deleted file mode" in patch and "a/src/main/webapp/WEB-INF/web.xml" in patch
    assert "diff --git a/pom.xml b/pom.xml" in patch and "2.0.0" in patch
    index = json.loads((ws.run_dir / "codediff" / "index.json").read_text(encoding="utf-8"))
    status = {f["path"]: f["status"] for f in index["files"]}
    assert status.get("pom.xml") == "modified" and status.get(APP) == "added"
    assert any("web.xml" in p and s == "deleted" for p, s in status.items()), status


def _password_hits(cfg, tmp_path):
    """Plant a literal password in a datasource bean the upgrade does not change at all (already dbcp2, so section
    7 renames nothing), run, and list the files under the run dir that hold it. The project tree (with its .git)
    and result.zip, which is that tree delivered back, are left out."""
    ds = datasource(password=PASSWORD, cls="org.apache.commons.dbcp2.BasicDataSource")
    ws = _ws(tmp_path, ds=ds)
    _full_run(cfg, ws)
    assert ds in (ws.root / "src/main/resources/applicationContext.xml").read_text()   # byte for byte as uploaded
    root = ws.root.resolve()
    hits = []
    for p in ws.run_dir.rglob("*"):
        rp = p.resolve()
        if not p.is_file() or rp == root or root in rp.parents or p.name == "result.zip":
            continue
        if PASSWORD.encode() in p.read_bytes():
            hits.append(p.relative_to(ws.run_dir).as_posix())
    return ws, sorted(hits)


def test_the_password_is_only_a_context_line_of_the_diffs(cfg, tmp_path):
    """The password may appear only in the project's own tree, in result.zip and on unchanged context lines of the
    two diff artifacts (changes.patch, codediff/patch.bin). It must never appear anywhere else under the run dir, nor
    on any added or removed diff line."""
    ws, hits = _password_hits(cfg, tmp_path)
    assert set(hits) <= {"changes.patch", "codediff/patch.bin"}, hits
    patch = (ws.run_dir / "changes.patch").read_text(encoding="utf-8", errors="replace")
    lines = [ln for ln in patch.splitlines() if PASSWORD in ln]
    assert all(ln.startswith(" ") for ln in lines), lines


# ---------------------------------------------------------------- the poms as uploaded (follow-up)


class SpringVersionRewrite:
    """A fake OpenRewrite run that raises `spring.version` in the pom (what the Spring Framework recipe does)."""

    def __init__(self, ws):
        self.ws = ws

    def run(self, recipes, module=None, dry_run=False, label="", **kw):
        from sbmig.core.models import RewriteResult
        text = self.ws.read("pom.xml").replace("<spring.version>5.3.39</spring.version>",
                                               "<spring.version>7.0.1</spring.version>")
        self.ws.write("pom.xml", text)
        return RewriteResult(ok=True, recipes=[r.id for r in recipes], changed_files=["pom.xml"])


def test_the_step_hands_the_poms_as_uploaded_to_the_pom_rules(cfg, tmp_path, monkeypatch):
    from sbmig.fwupgrade import pipeline
    src = _project(tmp_path)
    text = (src / "pom.xml").read_text().replace(
        "<packaging>war</packaging>", "<packaging>war</packaging>\n  <properties><spring.version>5.3.39"
                                      "</spring.version></properties>")
    (src / "pom.xml").write_text(text, encoding="utf-8")
    uploaded = (src / "pom.xml").read_bytes()
    ws = _ws(tmp_path, src)
    seen = {}
    real = pipeline.upgrade_project

    def spy(root, rules, options):
        seen["asis"] = options.facts.asis_poms
        seen["now"] = (Path(root) / "pom.xml").read_bytes()
        return real(root, rules, options)
    monkeypatch.setattr(pipeline, "upgrade_project", spy)
    _full_run(cfg, ws, rewrite=SpringVersionRewrite(ws))
    assert seen["asis"] == {"pom.xml": uploaded}
    assert b"<spring.version>5.3.39</spring.version>" in seen["asis"]["pom.xml"]
    assert b"<spring.version>7.0.1</spring.version>" in seen["now"]          # what the recipe wrote


def test_the_poms_as_uploaded_are_none_without_a_snapshot(cfg, tmp_path):
    ws = Workspace.from_input(_project(tmp_path), tmp_path / "out", run_id="t-nogit")   # git never initialised
    orch = _orch(cfg, ws)
    from sbmig.fwupgrade.rules import load_rules
    assert orch._asis_poms(load_rules("Example")) is None


def test_a_pom_added_after_the_snapshot_is_absent(cfg, tmp_path):
    ws = _ws(tmp_path)
    ws.git_init()
    write(ws.root, "extra/pom.xml", pom("extra"))
    from sbmig.fwupgrade.rules import load_rules
    got = _orch(cfg, ws)._asis_poms(load_rules("Example"))
    assert set(got) == {"pom.xml"}


# ---------------------------------------------------------------- fallbacks, ignored files, skips and interrupts


def test_the_fallback_names_the_real_cause(cfg, tmp_path, caplog):
    import logging
    cfg.upgrade.min_version = ""
    ws = _ws(tmp_path)
    with caplog.at_level(logging.INFO):
        _orch(cfg, ws).run(stop_after=Phase.INTAKE)
    ev = _events(ws, "framework_mode")[0]
    assert "upgrade.min_version is empty" in ev["fallback"] and "upgrade.enabled or" not in ev["fallback"]
    assert any("upgrade.min_version is empty" in r.getMessage() for r in caplog.records)


IGNORED_SECRET = "Pw-7731-zeta"


def test_an_ignored_existing_properties_file_stops_the_step_with_nothing_written(cfg, tmp_path):
    """The project's git-ignored application.properties (not in
    the snapshot) would be extended. A later roll back could not restore it, and force-adding it would make its
    secret added lines of changes.patch. The step stops before writing; the secret reaches no file of the run."""
    src = _project(tmp_path)
    write(src, ".gitignore", "*.properties\nlocal/\n")
    write(src, "src/main/resources/application.properties", f"own.key=own value\nmail.password={IGNORED_SECRET}\n")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-ign")
    report = _run_orch(cfg, ws).run()
    reason = _reason(ws)
    props = (ws.root / "src/main/resources/application.properties").read_text()
    assert props == f"own.key=own value\nmail.password={IGNORED_SECRET}\n"          # nothing written
    assert up.FLAG_FAILED in report.flags and not report.success and run_exit_code(report) == 3
    assert "src/main/resources/application.properties" in reason
    assert reason.split(" — ")[0].endswith(
        "take these paths out of the ignore rules (.gitignore or .git/info/exclude) and upload again")
    assert "leave the files out" not in reason
    assert UPGRADE_COMMIT not in _subjects(ws) and not ws.is_dirty()
    assert (ws.root / "src/main/webapp/WEB-INF/web.xml").is_file()                   # the tree as the recipes left it
    assert not (ws.run_dir / "upgrade" / "asis").exists() and not (ws.run_dir / "upgrade" / "apply.json").exists()
    root = ws.root.resolve()
    hits = [p.relative_to(ws.run_dir).as_posix() for p in ws.run_dir.rglob("*")
            if p.is_file() and root not in p.resolve().parents and p.name != "result.zip"
            and IGNORED_SECRET.encode() in p.read_bytes()]
    assert hits == []
    ev = _events(ws, "framework_upgrade_failed")
    assert ev and ev[0]["tree"] == "kept" and IGNORED_SECRET not in json.dumps(ev)


def test_info_exclude_counts_as_an_ignore_rule(cfg, tmp_path):
    src = _project(tmp_path)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-excl")
    ws.git_init()
    ws._git("rm", "-q", "--cached", "src/main/resources/application.properties")
    ws._git("commit", "-q", "-m", "untrack")
    exclude = ws.root / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("application.properties\n")
    assert up.hidden_existing(ws._git, ws.head(), ["src/main/resources/application.properties", "pom.xml"]) \
        == ["src/main/resources/application.properties"]


def test_the_reason_names_three_safe_paths_or_a_count():
    r = up.hidden_reason(["a/b.properties", "c.xml", "d.xml", "e.xml"])
    assert "a/b.properties, c.xml, d.xml and 1 more" in r
    assert "2 files" in up.hidden_reason(["we ird/\u00e9.xml", "x y.xml"])


def test_a_created_ignored_file_survives_a_rolled_back_attempt(cfg, tmp_path):
    """The upgrade CREATES application.properties under an ignored path; a fix
    attempt that edits it and is rolled back (`reset --hard` to the attempt's base) must not delete it."""
    src = _project(tmp_path)
    write(src, ".gitignore", "*.properties\nlocal/\n")
    (src / "src/main/resources/application.properties").unlink()
    (src / "src/main/resources/dev.local.properties").unlink()
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-ign2")
    report = _full_run(cfg, ws)
    sha = report.upgrade.commit
    props = ws.root / "src/main/resources/application.properties"
    ours = props.read_bytes()
    assert b"spring.datasource.url=${db.url}" in ours
    assert "src/main/resources/application.properties" in ws._git("show", "--name-only", "--format=", sha).stdout
    # an attempt edits the file, is committed and rolled back the way the fix loop does it
    base = ws.head()
    props.write_text("broken=1\n")
    ws.commit("fix: attempt", paths=["src/main/resources/application.properties"])
    ws._git("reset", "-q", "--hard", base)
    assert props.read_bytes() == ours
    patch = ws._git("diff", ws.base_commit(), "HEAD", "--", "src/main/resources/application.properties").stdout
    assert "+spring.datasource.url=${db.url}" in patch


def test_an_existing_ignored_file_is_never_force_added(cfg, tmp_path):
    """An existing ignored file the upgrade does not touch stays out of the commit."""
    ws = _ws(tmp_path)
    report = _full_run(cfg, ws)
    assert "dev.local.properties" not in ws._git("show", "--name-only", "--format=", report.upgrade.commit).stdout
    assert "dev.local.properties" not in ws._git("ls-files").stdout


def test_a_framework_found_another_way_says_the_upgrade_was_not_applied(cfg, tmp_path):
    import re as _re
    src = tmp_path / "src" / "shop"
    classic(src)
    text = _re.sub(r"<dependency><groupId>com\.example\.fw</groupId>.*?</dependency>", "",
                   (src / "pom.xml").read_text(), flags=_re.S)
    write(src, "pom.xml", text)
    prof = _fw_profile()
    prof.framework.evidence = [FrameworkEvidence(artifact=f"{FW}:{CORE}", version="1.0.0", source="bundled",
                                                 where="src/main/webapp/WEB-INF/lib/example-fw-core-1.0.0.jar")]
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-silent")
    orch = _run_orch(cfg, ws, profile=prof)
    report = orch.run()
    ev = _events(ws, "framework_upgrade_skipped")
    assert ev and ev[0]["reason"] == up.SKIP_NOT_DECLARED
    assert up.NOT_DECLARED_LINE in report.manual_followups
    assert report.upgrade is not None and report.upgrade.upgraded is False
    assert "transform.framework_upgrade" not in [s.id for s in orch.plan.steps]


def test_a_project_without_the_framework_says_nothing_after_analysis(cfg, tmp_path):
    src = tmp_path / "src" / "plain"
    write(src, "pom.xml", pom(version=""))
    ws = _ws(tmp_path, src)
    report = _run_orch(cfg, ws, profile=make_profile()).run()
    assert not [e for e in journal_events(ws) if str(e.get("event", "")).startswith("framework_upgrade")]
    assert not any("framework upgrade" in ln for ln in report.manual_followups)


class FailingRewrite:
    def __init__(self, ws):
        self.ws = ws

    def run(self, recipes, **kw):
        from sbmig.core.models import RewriteResult
        return RewriteResult(ok=False, recipes=[r.id for r in recipes], changed_files=[],
                             error="rewrite-maven-plugin: project failed to compile")


def test_a_failed_recipe_run_skips_the_step(cfg, tmp_path):
    ws = _ws(tmp_path)
    report = _run_orch(cfg, ws, rewrite=FailingRewrite(ws)).run()
    assert "rewrite-failed" in report.flags and UPGRADE_COMMIT not in _subjects(ws)
    assert FLAG_UPGRADED not in report.flags and report.upgrade.upgraded is False
    assert _events(ws, "framework_upgrade_skipped")[0]["reason"] == up.SKIP_NO_RECIPES
    line = up.skipped_line(up.SKIP_NO_RECIPES)
    assert line == up.NO_RECIPES_LINE + up.NO_RECIPES_TAIL and line in report.manual_followups
    assert "JDK 21 and Jakarta only" not in line
    ko = [ln for ln in report.manual_followups if "프레임워크는 올리지 않았습니다" in ln]
    assert ko and ko[0].endswith("이번 실행에서는 자동 변환(OpenRewrite)이 실행되지 않았거나 실패해 JDK 21, Jakarta 변환도 하지 않았습니다.")
    assert report.manual_followups[0].startswith("the automatic conversion")  # the first line stays true


@pytest.mark.parametrize("fw_loop", [False, True])
def test_a_skipped_upgrade_runs_the_way_reduced(cfg, tmp_path, fw_loop):
    """The recipes failed and the step was skipped: the fix loop follows `framework.fix_loop`, not
    `upgrade.fix_loop`. A run whose upgrade was not applied behaves as the way `reduced`."""
    cfg.upgrade.fix_loop = not fw_loop
    cfg.framework.fix_loop = fw_loop
    ws = _ws(tmp_path)
    orch = _run_orch(cfg, ws, rewrite=FailingRewrite(ws))
    report = orch.run()
    assert _events(ws, "framework_upgrade_skipped")[0]["reason"] == up.SKIP_NO_RECIPES
    use = orch.profile.framework
    assert use.way == "" and use.fix_loop is fw_loop and use.scope == "jdk-jakarta"
    assert orch.no_fix_loop is (not fw_loop) and orch._fix_loop_key() == "framework.fix_loop"
    ev = _events(ws, "framework_way")
    assert ev and ev[0]["way"] == "reduced" and ev[0]["fix_loop"] is fw_loop
    saved = json.loads((ws.run_dir / "profile.json").read_text())
    assert saved["framework"]["way"] == "" and saved["framework"]["fix_loop"] is fw_loop
    assert not any("upgrade.fix_loop" in ln for ln in report.manual_followups)
    assert not any("프레임워크 업그레이드 방식으로 진행하는" in ln for ln in report.manual_followups)


def test_a_budget_skip_of_the_recipes_skips_the_step(cfg, tmp_path):
    ws = _ws(tmp_path)
    orch = _run_orch(cfg, ws)
    real = orch._step_rewrite

    def rewrite(pr, step):
        orch.budget.time_exceeded = lambda: True
        return real(pr, step)
    orch._step_rewrite = rewrite
    report = orch.run()
    assert UPGRADE_COMMIT not in _subjects(ws) and FLAG_UPGRADED not in report.flags
    ev = _events(ws, "framework_upgrade_skipped")[0]
    assert ev["reason"] == up.SKIP_NO_RECIPES and "time budget" in ev["detail"]


def test_an_interrupt_rolls_back_once_and_is_journaled(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(EditApplier, "_one", _fail_after(2, KeyboardInterrupt()))
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    with pytest.raises(KeyboardInterrupt):
        _run_orch(cfg, ws).run()
    assert _bytes_tree(ws.root) == before
    assert not (ws.run_dir / "upgrade" / "apply.json").exists() and not (ws.run_dir / "upgrade" / "asis").exists()
    ev = _events(ws, "framework_upgrade_failed")
    assert ev and ev[0]["interrupted"] is True and ev[0]["tree"] == "restored"


# ---------------------------------------------------------------- SIGTERM during the apply


_TERM_DIR = "SBMIG_TEST_SIGTERM_DIR"


@pytest.mark.skipif(not os.environ.get(_TERM_DIR), reason="the child half of the SIGTERM test")
def test_sigterm_child(cfg, tmp_path, monkeypatch):
    """Runs in a child process: the apply sleeps after three edits; the parent sends SIGTERM there."""
    import signal
    import time
    out = Path(os.environ[_TERM_DIR])
    real = EditApplier._one
    n = {"k": 0}

    def slow(self, e):
        n["k"] += 1
        if n["k"] == 4:
            (out / "slow").write_text("3 edits written\n")
            time.sleep(60)
        return real(self, e)
    monkeypatch.setattr(EditApplier, "_one", slow)
    previous = signal.getsignal(signal.SIGTERM)
    ws = _ws(tmp_path)
    before = _snapshot(ws)
    orch = _run_orch(cfg, ws)
    try:
        orch.run()
        verdict = "no interrupt"
    except KeyboardInterrupt:
        problems = []
        if _bytes_tree(ws.root) != before:
            problems.append("tree differs")
        ev = _events(ws, "framework_upgrade_failed")
        if not ev or not ev[0].get("interrupted") or ev[0]["tree"] != "restored":
            problems.append(f"journal {ev}")
        if (ws.run_dir / "upgrade" / "asis").exists() or (ws.run_dir / "upgrade" / "apply.json").exists():
            problems.append("aside left")
        if signal.getsignal(signal.SIGTERM) is not previous:
            problems.append("handler not restored")
        if UPGRADE_COMMIT in _subjects(ws):
            problems.append("commit made")
        verdict = "OK" if not problems else "; ".join(problems)
    (out / "verdict").write_text(verdict)


def test_sigterm_during_the_apply_puts_the_copies_back(tmp_path):
    """A SIGTERM from outside between two edits takes the interrupt
    path: the copies go back, the journal says interrupted, the previous handler is restored."""
    import signal
    import subprocess
    import sys
    import time
    out = tmp_path / "term"
    out.mkdir()
    env = dict(os.environ, **{_TERM_DIR: str(out)})
    node = f"{Path(__file__).as_posix()}::test_sigterm_child"
    child = subprocess.Popen([sys.executable, "-m", "pytest", "-n0", "-q", "-p", "no:cacheprovider", node],
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             cwd=str(Path(__file__).resolve().parents[2]))
    try:
        deadline = time.monotonic() + 120
        while not (out / "slow").exists() and time.monotonic() < deadline and child.poll() is None:
            time.sleep(0.1)
        assert (out / "slow").exists(), child.communicate(timeout=30)[0].decode()[-3000:]
        child.send_signal(signal.SIGTERM)
        text = child.communicate(timeout=120)[0].decode()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    assert (out / "verdict").read_text() == "OK", text[-3000:]


def test_the_sigterm_window_restores_the_handler_and_does_nothing_off_the_main_thread():
    import signal
    import threading
    mine = lambda s, f: None  # noqa: E731
    previous = signal.signal(signal.SIGTERM, mine)
    try:
        with up.sigterm_as_interrupt() as w:
            assert w.installed and signal.getsignal(signal.SIGTERM) is not mine
        assert signal.getsignal(signal.SIGTERM) is mine
        seen = {}

        def other():
            with up.sigterm_as_interrupt() as w2:
                seen["installed"] = w2.installed
        t = threading.Thread(target=other)
        t.start()
        t.join()
        assert seen == {"installed": False} and signal.getsignal(signal.SIGTERM) is mine
    finally:
        signal.signal(signal.SIGTERM, previous)


@pytest.mark.parametrize("code", list(up.SKIP_REASONS))
def test_every_skip_line_and_its_stored_older_forms_give_their_reason_code(code):
    if code == "dry_run":
        assert up.skipped_line(code) == "" and up.skip_reason_of("") == ""
        return
    assert up.skip_reason_of(up.skipped_line(code, ["org.openrewrite.java.migrate.UpgradeToJava21"])) == code
    assert up.skip_reason_of(up.skipped_line(code)) == code
    for older in up.OLDER_SKIP_LINES.get(code, ()):
        assert up.skip_reason_of(older) == code, older


def test_the_two_earliest_stored_skip_lines_are_recognised():
    assert up.skip_reason_of(
        "framework upgrade found nothing to upgrade (the project is already on the framework's Spring Boot line): "
        "the project was left as uploaded and migrated as with the way 'reduced'") == up.SKIP_BOOT_LINE
    assert up.skip_reason_of(
        "framework upgrade could not look at the project: it has no root pom.xml, so sbmig cannot tell whether it "
        "uses the framework; the project was migrated as an ordinary project") == up.SKIP_NO_ROOT_POM
    assert up.skip_reason_of("framework upgrade found nothing to upgrade, maybe") == ""


def test_an_unreadable_list_of_the_boot_bom_imports_is_noted_in_the_journal(cfg, tmp_path, monkeypatch):
    from sbmig.fwupgrade import pomplan
    monkeypatch.setattr(pomplan, "boot_bom_imports", lambda c, v: {})
    ws = _ws(tmp_path)
    _run_orch(cfg, ws).run(stop_after=Phase.INTAKE)
    ev = _events(ws, "framework_upgrade_planned")[0]
    assert any("could not be read: an own BOM import is judged by its group id" in n for n in ev["notes"]), ev


def test_a_readable_list_of_the_boot_bom_imports_leaves_no_such_note(cfg, tmp_path, monkeypatch):
    from sbmig.fwupgrade import pomplan
    monkeypatch.setattr(pomplan, "boot_bom_imports",
                        lambda c, v: {"org.springframework:spring-framework-bom": "7.0.1"})
    ws = _ws(tmp_path)
    _run_orch(cfg, ws).run(stop_after=Phase.INTAKE)
    ev = _events(ws, "framework_upgrade_planned")[0]
    assert not any("own BOM import" in n for n in ev.get("notes", []))


def test_a_tree_over_the_walk_budget_says_the_xml_list_is_partial(cfg, tmp_path, monkeypatch):
    from sbmig.fwupgrade import pipeline
    monkeypatch.setattr(pipeline, "_MAX_ENTRIES", 3)
    ws = _ws(tmp_path)
    report = _full_run(cfg, ws)
    ev = _events(ws, "framework_upgraded")[0]
    assert any("xml_files holds only" in n for n in ev["notes"]) and ev["xml_files"] == len(report.upgrade.xml_files)
    assert json.loads((ws.run_dir / "upgrade" / "summary.json").read_text())["xml_files"] == report.upgrade.xml_files


def test_an_upgraded_run_records_its_kept_xml_files(cfg, tmp_path):
    ws = _ws(tmp_path)
    report = _full_run(cfg, ws)
    assert "src/main/resources/applicationContext.xml" in report.upgrade.xml_files
    assert "notes" not in _events(ws, "framework_upgraded")[0]


def test_a_kept_class_library_takes_the_pinned_or_the_newest_version(cfg, tmp_path):
    from sbmig.fwupgrade.model import Summary
    from sbmig.fwupgrade.rules import load_rules
    s = Summary(framework=True, upgradable=True, group_id=FW, core=CORE, current_version="1.0.0")
    cfg.upgrade.versions = {"org.jboss:jboss-vfs": "3.3.2.Final", "commons-dbcp:commons-dbcp": "1.4"}
    lk = Lookup({f"{FW}:{CORE}": ["1.0.0", "2.0.0"], "org.apache.commons:commons-dbcp2": ["2.11.0", "2.12.0"]})
    pf = up.build_facts(cfg, lk, s, load_rules("Example"), tmp_path / "m2").pom
    assert pf.runtime_versions["commons-dbcp:commons-dbcp"] == "1.4"
    assert pf.runtime_versions["org.apache.commons:commons-dbcp2"] == "2.12.0"
    assert "org.springframework:spring-webmvc" not in pf.runtime_versions            # managed by the Boot BOM
