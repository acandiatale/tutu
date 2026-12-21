"""v2.1z-em: a tree without a root pom whose `APP/pom.xml` lists its modules only inside profiles.

`_intake_aggregator` journals the modules only profiles reach (`aggregator_generated.profile_modules`), sets the
profile `<modules>` of the poms involved aside in the intake commit (all or nothing: `PROFILE_NOT_SET_ASIDE_LINE`)
and the hand-over line names them. One top pom plus profile modules is a single-top root (`generated_root_will_go()`,
`generated_root_option`), removed at the end of a run that keeps the structure, and the lists are put back. A root
that stays keeps the lists out of the profiles and says so (`PROFILE_LISTS_MOVED_LINE`). A run that ends before it
changes the project removes the root and puts the lists back as they were. A put-back that fails is the
first hand-over line (`PROFILE_NOT_RESTORED_LINE`, flag `profile-modules-not-restored`)."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from sbmig.analyze.profile_modules import MOVED_NOTE
from sbmig.core.models import Phase
from sbmig.core.workspace import Workspace
from sbmig.loop import upgrade as up
from sbmig.loop.orchestrator import (
    FLAG_PROFILE_NOT_RESTORED,
    PROFILE_LISTS_MOVED_LINE,
    PROFILE_LISTS_MOVED_NOWHERE,
    PROFILE_LISTS_MOVED_SAME,
    PROFILE_NOT_RESTORED_LINE,
    PROFILE_NOT_SET_ASIDE_LINE,
    PROFILE_SKIPPED_LINE,
    PROFILE_TWICE_DEFAULT,
    PROFILE_TWICE_LINE,
    ROOT_POM_REMOVED_EARLY_BACK,
    ROOT_POM_REMOVED_EARLY_LINE,
    ROOT_POM_REMOVED_LINE,
    ROOT_POM_REMOVED_PROFILES_LINE,
)

from ..remediations.fakes import make_components
from .fakes import journal_events
from .test_generated_root import reduced_run
from .test_orchestrator_framework import reduced_plan
from .test_remediation_flow import orch_for, rem_cfg

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "fixtures" / "projects" / "rootless-profile-modules"
TAIL = ("; listed only inside profiles: APP/pom.xml (dev, prod): DEV, APP/COMMON, APP/BATCH — the root aggregator pom "
        "lists them too, and while sbmig runs those profile lists are set aside, so each module is built once whatever "
        "profile is active")
PROFILE_DIRS = ["DEV", "APP/COMMON", "APP/BATCH"]
EARLY_LINE = ("no pom.xml at the project root: sbmig generated a temporary root pom listing APP and set the module lists "
              "of profiles aside; the run ended before it changed the project, so the root pom was removed and those "
              "lists were put back as they were")


def _src(tmp_path: Path) -> Path:
    src = tmp_path / "src" / "profmods"
    shutil.copytree(FIXTURE, src)
    return src


def _two_tops(tmp_path: Path, default: bool = False) -> Path:
    """The fixture plus TOOLS (depends on profmods-batch): two tops, so the generated root stays."""
    src = _src(tmp_path)
    if default:
        app = src / "APP/pom.xml"
        app.write_text(app.read_text(encoding="utf-8").replace(
            "<id>dev</id>", "<id>dev</id>\n      <activation><activeByDefault>true</activeByDefault></activation>"),
            encoding="utf-8")
    (src / "TOOLS/src/main/java/t").mkdir(parents=True)
    (src / "TOOLS/src/main/java/t/T.java").write_text("package t; class T {}\n", encoding="utf-8")
    (src / "TOOLS/pom.xml").write_text(
        '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
        "<groupId>com.example.profmods</groupId><artifactId>profmods-tools</artifactId><version>1.0.0-SNAPSHOT</version>"
        "<dependencies><dependency><groupId>com.example.profmods</groupId><artifactId>profmods-batch</artifactId>"
        "<version>1.0.0-SNAPSHOT</version></dependency></dependencies></project>", encoding="utf-8")
    return src


def _no_profile_lists_a_root_folder(ws) -> None:
    """Text-level proof: no profile of a set-aside pom lists a folder the root pom lists."""
    from sbmig.analyze.aggregator import root_profile_listings
    assert root_profile_listings(ws) == []


def _events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


def _intake_root(ws) -> Path:
    """Writes the root pom of the intake commit back into the tree (the state of a run whose root stays)."""
    sha = ws._git("log", "--format=%H", "--grep", "^intake: generated root aggregator pom").stdout.split()[0]
    root = ws.root / "pom.xml"
    root.write_text(ws._git("show", f"{sha}:pom.xml").stdout, encoding="utf-8")
    return root


def _as_uploaded(ws) -> None:
    """The final tree is the tree of the run's first commit: no root pom, every pom byte-identical, no marker."""
    first = ws._git("rev-list", "--max-parents=0", "HEAD").stdout.split()[0]
    assert ws._git("rev-parse", f"{first}^{{tree}}").stdout == ws._git("rev-parse", "HEAD^{tree}").stdout
    assert ws._git("status", "--porcelain").stdout.strip() == ""
    assert not (ws.root / "pom.xml").exists()
    for rel, data in _poms(ws.root).items():
        assert data == ws._git("show", f"{first}:{rel}").stdout.encode("utf-8"), rel
        assert b"sbmig:profile-modules" not in data, rel


def test_13_intake_journals_the_profile_modules_and_the_root_is_a_single_top_root(cfg, tmp_path):
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-em")
    orch, report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    [event] = _events(ws, "aggregator_generated")
    assert event["modules"] == ["APP", *PROFILE_DIRS] and event["profile_modules"] == PROFILE_DIRS
    assert event["excluded"] == [] and "profile_skipped" not in event
    assert event["set_aside"] == [{"pom": "APP/pom.xml", "profiles": ["dev", "prod"]}]
    assert orch._generated_root["set_aside"] == event["set_aside"]
    # the intake commit holds the root and APP/pom.xml with its profile lists set aside; the run ended before its
    # first plan step, so the root is removed and the lists are put back exactly
    subjects = ws._git("log", "--reverse", "--format=%s").stdout.splitlines()
    assert subjects[-3:] == ["intake: generated root aggregator pom (APP, DEV, APP/COMMON, APP/BATCH)",
                             "finalize: generated root pom removed (APP)",
                             "finalize: profile module lists put back (APP/pom.xml)"]
    intake_app = ws._git("show", "HEAD~2:APP/pom.xml").stdout
    assert "<!--sbmig:profile-modules <modules>" in intake_app and intake_app.count("<!--sbmig:profile-modules") == 2
    assert (ws.root / "APP/pom.xml").read_bytes() == (FIXTURE / "APP/pom.xml").read_bytes()
    import json
    rec = json.loads((ws.logs_dir / "profile-modules.json").read_text(encoding="utf-8"))
    assert [r["pom"] for r in rec] == ["APP/pom.xml"] and rec[0]["profiles"] == ["dev", "prod"]
    [put] = _events(ws, "profile_modules_put_back")
    assert put == {**put, "poms": ["APP/pom.xml"], "why": "the run ended before its first plan step", "left": []}
    assert not _events(ws, "profile_modules_moved")
    assert not [x for x in report.manual_followups if x.startswith("sbmig took the <modules> lists")]
    # the intake line, as intake wrote it, has no closing clause; the early ending replaced it by one sentence
    line = orch._generated_root["line"]
    assert line.endswith(TAIL) and "modules APP, DEV, APP/COMMON, APP/BATCH)" in line
    assert line not in report.manual_followups and EARLY_LINE in report.manual_followups
    assert orch._generated_root["profile_modules"] == PROFILE_DIRS
    assert orch._generated_root["profile_ids"] == ["dev", "prod"]
    # no reactor note, follow-up or journal row: no profile lists a module while the dedupe runs
    assert not _events(ws, "reactor_dedupe")
    assert not [x for x in report.manual_followups if "not active by default" in x]
    assert "reactor-duplicate-removed" not in report.flags
    # one top pom plus profile modules: removed by a run that keeps the structure, the upgrade gets the option
    orch.plan = reduced_plan(jsp=False)
    assert orch.generated_root_will_go() is True
    assert up.generated_root_option(orch._generated_root, True) == "pom.xml"


def test_d1_generated_root_option_counts_top_poms():
    rec = {"path": "pom.xml", "modules": ["APP", "DEV", "APP/BATCH"], "profile_modules": ["DEV", "APP/BATCH"]}
    assert up.generated_root_option(rec, True) == "pom.xml"
    assert up.generated_root_option({**rec, "modules": ["APP", "OTHER", "DEV", "APP/BATCH"]}, True) == ""
    assert up.generated_root_option({**rec, "profile_modules": []}, True) == ""
    assert up.generated_root_option(rec, False) == ""


def test_d2_a_run_that_keeps_the_structure_removes_the_root_and_names_the_profiles(cfg, tmp_path):
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-em-rm")
    _orch, report = reduced_run(cfg, ws)
    assert not (ws.root / "pom.xml").exists() and "aggregator-removed" in report.flags
    want = ROOT_POM_REMOVED_PROFILES_LINE.format(module="APP", dirs="DEV, APP/COMMON, APP/BATCH", ids="dev, prod")
    assert want in report.manual_followups
    assert want == ("no pom.xml at the project root: sbmig used a temporary root pom listing APP and the modules listed "
                    "only inside profiles (DEV, APP/COMMON, APP/BATCH) for this run, then removed it and put those "
                    "profile lists back as they were; the result keeps the project's own structure, build it from APP "
                    "as before, with the profile or profiles that list those modules (dev, prod)")
    assert not [x for x in report.manual_followups if x.startswith("no aggregator pom:")]
    assert ROOT_POM_REMOVED_LINE.format(module="APP") not in report.manual_followups
    assert not [x for x in report.manual_followups if x.startswith("the root pom.xml lists ")]
    [ev] = _events(ws, "aggregator_removed")
    assert ev["modules"] == ["APP", *PROFILE_DIRS]
    # APP/pom.xml with its profiles is delivered as uploaded; the root is removed first, then the lists put back
    assert (ws.root / "APP/pom.xml").read_bytes() == (FIXTURE / "APP/pom.xml").read_bytes()
    subjects = ws._git("log", "--reverse", "--format=%s").stdout.splitlines()
    assert subjects.index("finalize: generated root pom removed (APP)") < \
        subjects.index("finalize: profile module lists put back (APP/pom.xml)")


def test_d8_after_the_removal_the_root_step_builds_every_folder_the_root_listed(cfg, tmp_path):
    """`APP` alone, without a profile, builds none of the profile modules; the chained remediation
    builds each folder of the removed root's list. The copies share the step id: nothing reads as missing."""
    from sbmig.graph.engine import migration_build_targets
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-em-d8")
    orch, report = reduced_run(cfg, ws)
    assert orch._root_removed == "APP" and report.build_passed
    steps = orch._verify_steps()
    assert [s.target for s in steps] == ["APP", *PROFILE_DIRS] and {s.id for s in steps} == {"verify.build"}
    assert migration_build_targets(orch) == ["APP", "DEV", "APP/COMMON", "APP/BATCH"]
    assert orch._verify_missing() == [] and orch.final_builds_passed()


def test_d8_a_removal_without_profile_modules_keeps_the_single_target(cfg, tmp_path):
    from sbmig.graph.engine import migration_build_targets
    src = _src(tmp_path)
    app = src / "APP/pom.xml"                     # the same modules in APP's main <modules>, no profile
    text = app.read_text(encoding="utf-8")
    app.write_text(text[:text.index("<profiles>")] + "<modules><module>../DEV</module><module>COMMON</module>"
                   "<module>BATCH</module></modules>\n</project>\n", encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-em-d8-plain")
    orch, _report = reduced_run(cfg, ws)
    assert orch._root_removed == "APP" and "profile_modules" not in orch._generated_root
    assert migration_build_targets(orch) == ["APP"]
    assert [s.id for s in orch._verify_steps()] == ["verify.build"] and orch._verify_missing() == []


def test_d14_a_root_that_stays_takes_the_lists_out_of_the_profiles_and_says_so(cfg, tmp_path):
    """Two tops: the root stays after the plan ran; the lists stay out; the moved line is read from the final root."""
    ws = Workspace.from_input(_two_tops(tmp_path), tmp_path / "out", run_id="t-em-stay")
    orch, report = reduced_run(cfg, ws)
    assert (ws.root / "pom.xml").is_file() and not orch._root_removed
    root_mods = orch._generated_root["modules"]
    assert set(root_mods) == {"APP", "TOOLS", *PROFILE_DIRS}
    want = PROFILE_LISTS_MOVED_LINE.format(dirs="DEV, APP/COMMON, APP/BATCH", pom="APP/pom.xml", ids="dev, prod",
                                           module="APP")
    assert want in report.manual_followups
    assert want == ("sbmig took the <modules> lists out of the profiles (dev, prod) of APP/pom.xml, because Maven stops "
                    "when a module is listed twice (duplicated in the reactor): the root pom.xml lists DEV, APP/COMMON, "
                    "APP/BATCH from now on; build from the project root; a build from APP with one of those profiles no "
                    "longer reaches them")
    [moved] = _events(ws, "profile_modules_moved")
    assert moved["modules"] == {"APP/pom.xml": PROFILE_DIRS} and moved["nowhere"] == {"APP/pom.xml": []}
    text = (ws.root / "APP/pom.xml").read_text(encoding="utf-8")
    assert text.count(MOVED_NOTE) == 2 and "sbmig:profile-modules" not in text
    _no_profile_lists_a_root_folder(ws)
    assert not [x for x in report.manual_followups if x.startswith("the root pom.xml lists ")]
    assert FLAG_PROFILE_NOT_RESTORED not in report.flags


def test_e2_the_moved_line_reads_the_final_root_file(cfg, tmp_path):
    """A module the run took off the root (here before the ending) is named as listed nowhere;
    the record of the root is never the source of the sentence."""
    from sbmig.analyze.profile_modules import set_aside
    ws = Workspace.from_input(_two_tops(tmp_path), tmp_path / "out", run_id="t-e2")
    orch, report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)          # root removed, lists put back
    records = orch._set_aside_records()
    app = ws.root / "APP/pom.xml"                                          # the state of a started run, by hand
    app.write_text(set_aside(app.read_text(encoding="utf-8"))[0], encoding="utf-8")
    root = _intake_root(ws)
    root.write_text(root.read_text(encoding="utf-8").replace("<module>APP/BATCH</module>", ""), encoding="utf-8")
    report.manual_followups = []
    orch._move_profile_modules(report, records)
    want = (PROFILE_LISTS_MOVED_LINE.format(dirs="DEV, APP/COMMON", pom="APP/pom.xml", ids="dev, prod", module="APP")
            + PROFILE_LISTS_MOVED_NOWHERE.format(nowhere="APP/BATCH"))
    assert report.manual_followups == [want]
    assert want.endswith("; no pom lists APP/BATCH now: add what must be built to the root pom.xml")


def test_e1_a_root_that_cannot_be_removed_keeps_the_lists_out(cfg, tmp_path, monkeypatch):
    """The root's delete fails after a real intake; the root stays, so the lists stay out."""
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-e1-del")

    real_delete = ws.delete

    def locked(rel, *a, **k):
        if rel == "pom.xml":
            raise PermissionError("locked")
        return real_delete(rel, *a, **k)
    monkeypatch.setattr(ws, "delete", locked)
    orch, report = reduced_run(cfg, ws)
    assert (ws.root / "pom.xml").is_file() and not orch._root_removed
    assert not _events(ws, "aggregator_removed") and _events(ws, "profile_modules_moved")
    assert PROFILE_LISTS_MOVED_LINE.format(dirs="DEV, APP/COMMON, APP/BATCH", pom="APP/pom.xml", ids="dev, prod",
                                           module="APP") in report.manual_followups
    _no_profile_lists_a_root_folder(ws)


ADF_FILES = {"DEV/src/model/Emp.xml": '<Entity xmlns="http://xmlns.oracle.com/bc4j" Name="Emp" DBObjectName="EMP"/>',
             "DEV/src/model/EmpImpl.java": "package model;\nimport oracle.jbo.server.EntityImpl;\npublic class EmpImpl {}\n",
             "DEV/adfmsrc/model/adfm.xml": '<MetadataDirectory xmlns="http://xmlns.oracle.com/adfm/metainf"/>'}


def _early_run(cfg, tmp_path, how, src, monkeypatch):
    """Ends a run on `src` before its first plan step (or as a dry run), in the way `how` names."""
    if how == "refusal":
        for rel, text in ADF_FILES.items():
            (src / rel).parent.mkdir(parents=True, exist_ok=True)
            (src / rel).write_text(text, encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id=f"t-e1-{how}")
    if how == "refusal":                              # ADF evidence: the run stops at analyze, exit 3
        from sbmig.analyze import analyze_project

        from .fakes import FakeBuildRunner, ok_build
        from .test_generated_root import _cfg
        from .test_orchestrator import make_orch
        ws.git_init()
        orch = make_orch(_cfg(cfg), ws, analyzer=analyze_project, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build()))
        report = orch.run()
        assert "adf-project" in report.flags
        return ws, orch, report
    if how == "graph-stop":                           # stop.request seen before the plan node
        import inspect

        from sbmig.graph import engine

        def before_plan(_orch):
            return inspect.currentframe().f_back.f_locals.get("node") == "plan"
        monkeypatch.setattr(engine, "stop_requested", before_plan)
        orch, report = reduced_run(cfg, ws)
        assert _events(ws, "stop_request")[0]["node"] == "plan"
        return ws, orch, report
    kw = {"dry_run": True} if how == "dry-run" else {
        "stop_after": {"stop-intake": Phase.INTAKE, "stop-analyze": Phase.ANALYZE}[how]}
    orch, report = reduced_run(cfg, ws, **kw)
    return ws, orch, report


@pytest.mark.parametrize("how", ["stop-intake", "stop-analyze", "refusal", "graph-stop", "dry-run"])
def test_g1_an_early_ending_delivers_the_upload(cfg, tmp_path, how, monkeypatch):
    """No plan step started (or a dry run): the generated root goes too, then the lists come back as they were;
    here the tree is the tree of the run's first commit, and one intake sentence says what the ending did."""
    ws, orch, report = _early_run(cfg, tmp_path, how, _src(tmp_path), monkeypatch)
    _as_uploaded(ws)
    why = "a dry run applies nothing" if how == "dry-run" else "the run ended before its first plan step"
    [rm] = _events(ws, "aggregator_removed")
    assert rm["why"] == why and rm["modules"] == ["APP", *PROFILE_DIRS]
    [put] = _events(ws, "profile_modules_put_back")
    assert put["why"] == why and put["poms"] == ["APP/pom.xml"] and put["left"] == []
    subjects = ws._git("log", "--reverse", "--format=%s").stdout.splitlines()
    assert subjects[-2:] == ["finalize: generated root pom removed (APP)",
                             "finalize: profile module lists put back (APP/pom.xml)"]
    want = EARLY_LINE if how != "dry-run" else EARLY_LINE.replace(
        "the run ended before it changed the project", "a dry run applies nothing")
    assert want in report.manual_followups and "aggregator-removed" in report.flags
    assert not [x for x in report.manual_followups if x.startswith(("no aggregator pom:", "the root pom.xml lists ",
                                                                     "sbmig took the <modules> lists"))]
    assert orch._root_removed == "APP"
    if report.profile is not None and how != "refusal":
        assert "pom.xml" not in [p.path for p in report.profile.poms]


def test_g1_stop_plan_is_the_normal_removal(cfg, tmp_path):
    """The reduced plan exists at `--stop-after plan`: the existing removal takes the root, the lists come back."""
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-e1-stop-plan")
    _orch, report = reduced_run(cfg, ws, stop_after=Phase.PLAN)
    _as_uploaded(ws)
    [rm] = _events(ws, "aggregator_removed")
    [put] = _events(ws, "profile_modules_put_back")
    assert "why" not in rm and "why" not in put
    assert ROOT_POM_REMOVED_PROFILES_LINE.format(module="APP", dirs="DEV, APP/COMMON, APP/BATCH", ids="dev, prod") \
        in report.manual_followups


def test_g1_two_top_poms_end_early_as_uploaded(cfg, tmp_path):
    ws = Workspace.from_input(_two_tops(tmp_path), tmp_path / "out", run_id="t-g1-two")
    _orch, report = reduced_run(cfg, ws, stop_after=Phase.ANALYZE)
    _as_uploaded(ws)
    subjects = ws._git("log", "--reverse", "--format=%s").stdout.splitlines()
    assert "finalize: generated root pom removed (APP, TOOLS)" in subjects
    assert ROOT_POM_REMOVED_EARLY_LINE.format(modules="APP, TOOLS", why="the run ended before it changed the project",
                                              end=ROOT_POM_REMOVED_EARLY_BACK) in report.manual_followups
    # several tops: the name stays the generated root's <name>, the report's profile has no root pom
    assert not _events(ws, "project_renamed")
    assert report.profile.root_pom is None and "pom.xml" not in [p.path for p in report.profile.poms]
    assert not [x for x in report.manual_followups if x.startswith("the root pom.xml lists ")]


def test_g1_a_delete_that_fails_keeps_todays_ending(cfg, tmp_path, monkeypatch):
    """The one residual: the root cannot be deleted; it stays, the lists come back, the twice-line speaks."""
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-g1-locked")
    real_delete = ws.delete

    def locked(rel, *a, **k):
        if rel == "pom.xml":
            raise PermissionError("locked")
        return real_delete(rel, *a, **k)
    monkeypatch.setattr(ws, "delete", locked)
    orch, report = reduced_run(cfg, ws, stop_after=Phase.ANALYZE)
    assert (ws.root / "pom.xml").is_file() and not orch._root_removed
    assert (ws.root / "APP/pom.xml").read_bytes() == (FIXTURE / "APP/pom.xml").read_bytes()
    assert not _events(ws, "aggregator_removed")
    [put] = _events(ws, "profile_modules_put_back")
    assert put["why"] == "the run ended before its first plan step"
    assert orch._generated_root["line"] in report.manual_followups and EARLY_LINE not in report.manual_followups
    assert PROFILE_TWICE_LINE.format(dirs="DEV, APP/COMMON, APP/BATCH", pom="APP/pom.xml", ids="dev, prod",
                                     module="APP") in report.manual_followups


def test_g1_a_root_the_journal_does_not_call_generated_is_never_removed(cfg, tmp_path):
    """A rebuilt orchestrator with nothing in memory: the journal decides; without `aggregator_generated` the root
    stays. The lists still go back."""
    from sbmig.core.models import CaseType, RunReport, utcnow

    from .test_generated_root import _cfg
    from .test_orchestrator import make_orch
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-g1-nojournal")
    ws.git_init()
    report = RunReport(run_id="t-g1-nojournal", project_name="p", case_type=CaseType.UNKNOWN, started_at=utcnow())
    make_orch(_cfg(cfg), ws)._intake_aggregator(report)
    lines = [x for x in ws.journal_path.read_text(encoding="utf-8").splitlines() if "aggregator_generated" not in x]
    ws.journal_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    again = make_orch(_cfg(cfg), ws)
    again._end_generated_root(report)
    assert (ws.root / "pom.xml").is_file() and not _events(ws, "aggregator_removed")
    assert (ws.root / "APP/pom.xml").read_bytes() == (FIXTURE / "APP/pom.xml").read_bytes()


def test_g1_a_rebuilt_orchestrator_reads_the_generated_root_from_the_journal(cfg, tmp_path):
    from sbmig.core.models import CaseType, RunReport, utcnow

    from .test_generated_root import _cfg
    from .test_orchestrator import make_orch
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-g1-rebuilt")
    ws.git_init()
    report = RunReport(run_id="t-g1-rebuilt", project_name="p", case_type=CaseType.UNKNOWN, started_at=utcnow())
    make_orch(_cfg(cfg), ws)._intake_aggregator(report)
    again = make_orch(_cfg(cfg), ws)                                        # nothing in memory
    again._end_generated_root(report)
    _as_uploaded(ws)
    assert [e["why"] for e in _events(ws, "aggregator_removed")] == ["the run ended before its first plan step"]
    assert EARLY_LINE in report.manual_followups


@pytest.mark.parametrize("second", ["stop-analyze", "full"])
def test_g1_a_second_run_on_the_folder_after_an_early_ending(cfg, tmp_path, second):
    """A new orchestrator on the same run folder after an early ending (root gone, lists back): intake generates
    the root again from the uploaded tree; no crash, no marker left."""
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id=f"t-g1-again-{second}")
    reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    _as_uploaded(ws)
    orch, report = reduced_run(cfg, ws, **({"stop_after": Phase.ANALYZE} if second == "stop-analyze" else {}))
    assert len(_events(ws, "aggregator_generated")) == 2
    assert not (ws.root / "pom.xml").exists() and orch._root_removed == "APP"
    assert (ws.root / "APP/pom.xml").read_bytes() == (FIXTURE / "APP/pom.xml").read_bytes()
    assert not [rel for rel, data in _poms(ws.root).items() if b"sbmig:profile-modules" in data]
    if second == "stop-analyze":
        _as_uploaded(ws)
        assert EARLY_LINE in report.manual_followups
    else:
        assert ROOT_POM_REMOVED_PROFILES_LINE.format(module="APP", dirs="DEV, APP/COMMON, APP/BATCH",
                                                     ids="dev, prod") in report.manual_followups


def test_g1_a_tree_without_set_aside_lists_keeps_its_root_at_an_early_ending(cfg, tmp_path):
    """Nothing set aside (no profile <modules>): an early ending keeps the generated root, as before."""
    src = tmp_path / "src" / "plain"
    shutil.copytree(REPO / "fixtures" / "projects" / "rootless-unlisted-module", src)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-g1-plain")
    _orch, report = reduced_run(cfg, ws, stop_after=Phase.ANALYZE)
    assert (ws.root / "pom.xml").is_file()
    assert not _events(ws, "aggregator_removed") and not _events(ws, "profile_modules_put_back")
    assert [x for x in report.manual_followups if x.startswith("no aggregator pom: sbmig generated pom.xml")]


def test_e1_m8_the_root_javax_inventory_runs_before_the_lists_change(cfg, tmp_path, monkeypatch):
    """The root javax inventory runs while the root is there and the lists are set aside."""
    from sbmig.loop.orchestrator import Orchestrator
    seen = []

    def javax(self, report):
        seen.append(((self.ws.root / "pom.xml").is_file(),
                     "sbmig:profile-modules" in (self.ws.root / "APP/pom.xml").read_text(encoding="utf-8")))
        return []
    monkeypatch.setattr(Orchestrator, "_javax_jars", javax)
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-e1-m8")
    orch, _report = reduced_run(cfg, ws)
    assert orch._root_removed == "APP" and seen and seen[0] == (True, True)


def test_d14_the_ending_reads_the_record_file_when_memory_has_none(cfg, tmp_path):
    """C: an orchestrator built again on the same run folder (no `_generated_root` in memory) still ends the
    set-aside, from `logs/profile-modules.json` (here: no plan step started, so the lists are put back)."""
    from sbmig.core.models import CaseType, RunReport, utcnow

    from .test_generated_root import _cfg
    from .test_orchestrator import make_orch
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-em-file")
    ws.git_init()
    report = RunReport(run_id="t-em-file", project_name="p", case_type=CaseType.UNKNOWN, started_at=utcnow())
    first = make_orch(_cfg(cfg), ws)
    first._intake_aggregator(report)
    assert "sbmig:profile-modules" in (ws.root / "APP/pom.xml").read_text(encoding="utf-8")
    again = make_orch(_cfg(cfg), ws)                                        # nothing in memory
    assert again._generated_root is None
    again._end_generated_root(report)
    assert (ws.root / "APP/pom.xml").read_bytes() == (FIXTURE / "APP/pom.xml").read_bytes()
    [put] = _events(ws, "profile_modules_put_back")
    assert put["poms"] == ["APP/pom.xml"]


def test_d2_the_twice_line_still_speaks_for_a_pom_outside_the_closure(cfg, tmp_path):
    """A pom sbmig never set aside (outside the closure) lists a root-listed folder in a default profile."""
    ws = Workspace.from_input(_two_tops(tmp_path), tmp_path / "out", run_id="t-em-outside")
    orch, report = reduced_run(cfg, ws)                                     # the root stays, lists out
    (ws.root / "OTHER").mkdir()
    (ws.root / "OTHER/pom.xml").write_text(
        '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion><groupId>g</groupId>'
        '<artifactId>other</artifactId><version>1</version><packaging>pom</packaging><profiles><profile><id>d</id>'
        '<activation><activeByDefault>true</activeByDefault></activation><modules><module>../DEV</module></modules>'
        '</profile></profiles></project>', encoding="utf-8")
    report.manual_followups = []
    orch._profile_twice_lines(report)
    want = (PROFILE_TWICE_LINE.format(dirs="DEV", pom="OTHER/pom.xml", ids="d", module="OTHER")
            + PROFILE_TWICE_DEFAULT.format(ids="d", module="OTHER"))
    assert report.manual_followups == [want]


def test_d2_a_final_tree_without_those_profiles_gets_no_line(cfg, tmp_path):
    """The full migration merged the modules: no pom of the final tree lists them inside a profile."""
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-em-merged")
    orch, report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    _intake_root(ws)
    (ws.root / "APP/pom.xml").unlink()
    (ws.root / "pom.xml").write_text((ws.root / "pom.xml").read_text(encoding="utf-8").replace(
        "<module>APP</module>", ""), encoding="utf-8")
    report.manual_followups = [x for x in report.manual_followups if not x.startswith("the root pom.xml lists ")]
    orch._profile_twice_lines(report)
    assert not [x for x in report.manual_followups if x.startswith("the root pom.xml lists ")]


def _variants(tmp_path: Path) -> Path:
    """The reviewer's `P-variants`: `dev` lists WEB-dev, `prod` WEB-prod, both `com.example:web`."""
    src = tmp_path / "src" / "variants"
    def pom(aid, packaging="jar", profiles=""):
        return ('<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
                f"<groupId>com.example</groupId><artifactId>{aid}</artifactId><version>1.0.0</version>"
                f"<packaging>{packaging}</packaging>{profiles}</project>")
    files = {"APP/pom.xml": pom("app", "pom", "<profiles><profile><id>dev</id><modules><module>WEB-dev</module>"
                                       "<module>BATCH</module></modules></profile><profile><id>prod</id><modules>"
                                       "<module>WEB-prod</module><module>BATCH</module></modules></profile></profiles>"),
             "APP/WEB-dev/pom.xml": pom("web", "war"), "APP/WEB-prod/pom.xml": pom("web", "war"),
             "APP/BATCH/pom.xml": pom("batch")}
    for rel, text in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text, encoding="utf-8")
        if "<packaging>pom" not in text:
            (src / rel).parent.joinpath("src/main/java").mkdir(parents=True)
            (src / rel).parent.joinpath("src/main/java/A.java").write_text("class A {}\n", encoding="utf-8")
    return src


def test_d2_d4_a_pom_with_equal_coordinates_is_named_as_not_built_and_stays_a_remediation_target(cfg, tmp_path):
    ws = Workspace.from_input(_variants(tmp_path), tmp_path / "out", run_id="t-em-var")
    _orch, report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    why = "same coordinates as APP/WEB-dev/pom.xml"
    assert PROFILE_SKIPPED_LINE.format(poms="APP/WEB-prod/pom.xml", why=why) in report.manual_followups
    assert PROFILE_SKIPPED_LINE.format(poms="APP/WEB-prod/pom.xml", why=why) == (
        "poms left out of the generated root (APP/WEB-prod/pom.xml): same coordinates as APP/WEB-dev/pom.xml; they "
        "were not built in this run")
    [event] = _events(ws, "aggregator_generated")
    assert event["profile_skipped"] == [["APP/WEB-prod/pom.xml", why]]
    # the remediation-only flow on the same tree builds the skipped variant in its own folder
    ws2 = Workspace.from_input(_variants(tmp_path / "again"), tmp_path / "out2", run_id="t-em-var-rem")
    orch2 = orch_for(rem_cfg(cfg), ws2, make_components())
    assert orch2._remediation_scope() == (["APP", "APP/WEB-dev", "APP/BATCH", "APP/WEB-prod"], [])


def test_d6_a_reuploaded_generated_root_gets_its_notes(cfg, tmp_path):
    """A second run on a delivered result: the root holds the mark, but this run generated nothing (nothing
    set aside, the notes as for any uploaded root)."""
    from sbmig.analyze.aggregator import aggregator_pom_text, plan_aggregator
    from sbmig.analyze.analyzer import PathView
    src = _src(tmp_path)
    (src / "pom.xml").write_text(aggregator_pom_text(plan_aggregator(PathView(src))), encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-em-reup")
    _orch, report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    assert not _events(ws, "aggregator_generated")
    notes = [x for x in report.manual_followups if "not active by default" in x]
    assert len(notes) == 6 and all("-Pdev" in x or "-Pprod" in x for x in notes)


def test_13_the_remediation_targets_follow_the_plan(cfg, tmp_path):
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-em-rem")
    orch = orch_for(rem_cfg(cfg), ws, make_components())
    assert not (ws.root / "pom.xml").exists()
    assert orch._remediation_scope() == (["APP", *PROFILE_DIRS], [])




# ------------------------------------------------------------------------------------------- set aside, all or nothing
def test_d13_one_entry_that_cannot_be_followed_sets_nothing_aside_and_says_why(cfg, tmp_path):
    src = _src(tmp_path)
    app = src / "APP/pom.xml"
    app.write_text(app.read_text(encoding="utf-8").replace("<module>BATCH</module>", "<module>${env}/BATCH</module>", 1),
                   encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-d13-not")
    _orch, report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    why = "APP/pom.xml: the module entry ${env}/BATCH of profile dev cannot be followed"
    assert PROFILE_NOT_SET_ASIDE_LINE.format(why=why) in report.manual_followups
    [ev] = _events(ws, "profile_modules_not_set_aside")
    assert (ev["pom"], ev["why"]) == ("APP/pom.xml", why)
    [gen] = _events(ws, "aggregator_generated")             # read as before: the linked pair BATCH -> COMMON
    assert gen["modules"] == ["APP/COMMON", "APP/BATCH"] and "set_aside" not in gen and "profile_modules" not in gen
    assert not _events(ws, "profile_modules_put_back")
    assert (ws.root / "pom.xml").is_file() and not _events(ws, "aggregator_removed")     # nothing set aside: root stays
    assert "<!--sbmig" not in ws._git("log", "-p", "--format=").stdout


def test_d13_a_lost_comment_is_inserted_back(cfg, tmp_path):
    """A step drops the comment (simulated by the recipe run): the recorded element goes back into its profile."""
    import re

    def drop(w, refs):
        f = w.root / "APP/pom.xml"
        f.write_text(re.sub(r"<!--sbmig:profile-modules .*?-->", "", f.read_text(encoding="utf-8"), flags=re.DOTALL),
                     encoding="utf-8")
        return ["APP/pom.xml"]
    from .fakes import FakeBuildRunner, FakeRewriteRunner, ok_build
    from .test_generated_root import _cfg
    from .test_orchestrator import make_orch
    from .test_orchestrator_framework import direct_use, fw_profile
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-d13-lost")
    orch = make_orch(_cfg(cfg), ws, plan=reduced_plan(jsp=False), profile=fw_profile(direct_use()),
                     build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()), rewrite=FakeRewriteRunner(ws, effect=drop))
    report = orch.run(framework_mode="reduced")
    [put] = _events(ws, "profile_modules_put_back")
    assert put["inserted"] == ["APP/pom.xml"] and put["left"] == []
    text = (ws.root / "APP/pom.xml").read_text(encoding="utf-8")
    assert text.count("<module>../DEV</module>") == 2 and "sbmig:profile-modules" not in text
    assert FLAG_PROFILE_NOT_RESTORED not in report.flags


def test_d13_a_put_back_that_fails_is_the_first_hand_over_line(cfg, tmp_path, monkeypatch):
    from sbmig.analyze import aggregator
    monkeypatch.setattr(aggregator, "put_back_profile_modules",
                        lambda ws, records: {"put": [], "inserted": [], "gone": [], "left": ["APP/pom.xml"]})
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-d13-left")
    _orch, report = reduced_run(cfg, ws)
    assert FLAG_PROFILE_NOT_RESTORED in report.flags
    assert report.manual_followups[0] == PROFILE_NOT_RESTORED_LINE.format(poms="APP/pom.xml")
    assert report.manual_followups[0] == ("sbmig set the <modules> of profiles aside for this run and could not put "
                                          "them back in APP/pom.xml: put the element recorded in "
                                          "logs/profile-modules.json back into each profile before you build")


def test_d14_jc_a_root_that_stays_says_the_lists_moved_and_no_twice_line(cfg, tmp_path):
    """Two tops, APP's `dev` (activeByDefault) and `prod` list the modules:
    the lists stay out of the profiles, the moved line speaks, the twice-line finds nothing."""
    ws = Workspace.from_input(_two_tops(tmp_path, default=True), tmp_path / "out", run_id="t-d13-jc")
    _orch, report = reduced_run(cfg, ws)
    assert PROFILE_LISTS_MOVED_LINE.format(dirs="DEV, APP/COMMON, APP/BATCH", pom="APP/pom.xml", ids="dev, prod",
                                           module="APP") in report.manual_followups
    assert not [x for x in report.manual_followups if x.startswith("the root pom.xml lists ")]
    _no_profile_lists_a_root_folder(ws)


def test_d13_a_tree_without_profile_modules_sets_nothing_aside(cfg, tmp_path):
    src = tmp_path / "src" / "plain"
    shutil.copytree(REPO / "fixtures" / "projects" / "rootless-unlisted-module", src)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-d13-plain")
    orch, _report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    [ev] = _events(ws, "aggregator_generated")
    assert "set_aside" not in ev and "set_aside" not in orch._generated_root
    assert not _events(ws, "profile_modules_put_back") and not _events(ws, "profile_modules_not_set_aside")
    assert not (ws.logs_dir / "profile-modules.json").exists()


# ------------------------------------------------------------------------------------- set aside: real Maven
ALWAYS = ("<profile>\n      <id>always</id>\n      <activation><file><exists>pom.xml</exists></file></activation>\n"
          "      <properties><settled.marker>on</settled.marker></properties>\n    </profile>\n  </profiles>")
PM = "com.example.pm"


def _simple(src: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text, encoding="utf-8")
        if "<packaging>pom" not in text and rel.endswith("pom.xml"):
            (src / rel).parent.joinpath("src/main/java/x").mkdir(parents=True, exist_ok=True)
            (src / rel).parent.joinpath("src/main/java/x/A.java").write_text("package x; class A {}\n",
                                                                            encoding="utf-8")
    return src


def _spom(aid, packaging="jar", main=(), profiles="", extra=""):
    mods = f"<modules>{''.join(f'<module>{m}</module>' for m in main)}</modules>" if main else ""
    return ('<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
            f"<groupId>{PM}</groupId><artifactId>{aid}</artifactId><version>1.0.0</version>"
            f"<packaging>{packaging}</packaging>{extra}{mods}{profiles}</project>")


def _sprof(pid, mods, act=""):
    return f"<profile><id>{pid}</id>{act}<modules>{''.join(f'<module>{m}</module>' for m in mods)}</modules></profile>"


def _fixture_shape(tmp_path: Path, act: str = "", always: bool = False, mvn: str = "") -> Path:
    src = _src(tmp_path)
    app = src / "APP/pom.xml"
    text = app.read_text(encoding="utf-8")
    if act:
        text = text.replace("<id>dev</id>", f"<id>dev</id>\n      {act}", 1)
    if always:
        text = text.replace("  </profiles>", "  " + ALWAYS, 1)
    app.write_text(text, encoding="utf-8")
    if mvn:
        (src / ".mvn").mkdir()
        (src / ".mvn/maven.config").write_text(mvn + "\n", encoding="utf-8")
    return src


def _shape(tmp_path: Path, name: str) -> Path:
    abd = "<activation><activeByDefault>true</activeByDefault></activation>"
    if name == "default":
        return _fixture_shape(tmp_path, abd)
    if name == "default+always":
        return _fixture_shape(tmp_path, abd, always=True)
    if name == "jdk-on":
        return _fixture_shape(tmp_path, "<activation><jdk>[1.8,)</jdk></activation>")
    if name == "jdk-off":
        return _fixture_shape(tmp_path, "<activation><jdk>[1.5,1.6)</jdk></activation>")
    if name == "property-defined":
        return _fixture_shape(tmp_path, "<activation><property><name>java.version</name></property></activation>")
    if name == "maven-config-Pdev":
        return _fixture_shape(tmp_path, mvn="-Pdev")
    src = tmp_path / "src" / name
    if name == "nested-o":                 # variant o: DEPLOY's profile q lists ../WEB, ../EAR; -Pq
        mods = ["BATCH", "DEPLOY", "WEB", "EAR"]
        _simple(src, {"APP/pom.xml": _spom("app", "pom", profiles=f"<profiles>{_sprof('dev', mods)}"
                                                                  f"{_sprof('prod', mods)}</profiles>"),
                      "APP/BATCH/pom.xml": _spom("batch"), "APP/WEB/pom.xml": _spom("web"),
                      "APP/EAR/pom.xml": _spom("ear"),
                      "APP/DEPLOY/pom.xml": _spom("deploy", "pom",
                                                  profiles=f"<profiles>{_sprof('q', ['../WEB', '../EAR'])}</profiles>")})
        (src / ".mvn").mkdir()
        (src / ".mvn/maven.config").write_text("-Pq\n", encoding="utf-8")
        return src
    if name == "artifact-id-property":
        return _simple(src, {"APP/pom.xml": _spom("app", "pom", profiles=f"<profiles>{_sprof('dev', ['X'])}</profiles>"),
                             "APP/X/pom.xml": _spom("${x.id}", extra="<properties><x.id>xmod</x.id></properties>")})
    if name == "aggregator-in-profile":
        return _simple(src, {"APP/pom.xml": _spom("app", "pom", profiles=f"<profiles>{_sprof('dev', ['SUB'])}</profiles>"),
                             "APP/SUB/pom.xml": _spom("sub", "pom", main=("a", "b")),
                             "APP/SUB/a/pom.xml": _spom("sub-a"), "APP/SUB/b/pom.xml": _spom("sub-b")})
    if name == "comment-inside":           # the element holds "--": the base64 form
        app = _spom("app", "pom", profiles="<profiles><profile><id>dev</id><modules><!-- the batch -->"
                                           "<module>BATCH</module></modules></profile></profiles>")
        return _simple(src, {"APP/pom.xml": app, "APP/BATCH/pom.xml": _spom("batch")})
    if name == "equal-coordinates":
        profs = f"<profiles>{_sprof('dev', ['WEB-dev', 'BATCH'])}{_sprof('prod', ['WEB-prod', 'BATCH'])}</profiles>"
        return _simple(src, {"APP/pom.xml": _spom("app", "pom", profiles=profs),
                             "APP/WEB-dev/pom.xml": _spom("web"), "APP/WEB-prod/pom.xml": _spom("web"),
                             "APP/BATCH/pom.xml": _spom("batch")})
    raise KeyError(name)


SHAPE_NAMES = ["default", "default+always", "jdk-on", "jdk-off", "property-defined", "maven-config-Pdev", "nested-o",
               "artifact-id-property", "aggregator-in-profile", "comment-inside", "equal-coordinates"]


def _mvn(cwd: Path, *args: str) -> tuple[list[str], str]:
    import re
    import subprocess
    out = subprocess.run(["mvn", "-o", "-B", *args, "validate"], cwd=cwd, capture_output=True, text=True, timeout=200,
                         check=False)
    text = out.stdout + out.stderr
    lines = text.splitlines()
    start = next((i for i, x in enumerate(lines) if "Reactor Build Order:" in x), None)
    order: list[str] = []
    if start is not None:
        for x in lines[start + 2:]:
            m = re.match(r"^\[INFO\] (\S+)\s+\[(\w+)\]$", x)
            if not m:
                break
            order.append(m.group(1))
    if not order:                          # a single project: Maven prints no reactor order
        m = re.search(r"Building (\S+) ", text)
        order = [m.group(1)] if m else []
    return order, text


def _poms(root: Path) -> dict[str, bytes]:
    return {f.relative_to(root).as_posix(): f.read_bytes() for f in sorted(root.rglob("pom.xml"))
            if ".git" not in f.parts}


@pytest.mark.integration
@pytest.mark.parametrize("name", SHAPE_NAMES)
def test_d13_real_maven_set_aside_then_put_back(tmp_path, name):
    """Set aside + generated root: `mvn -o -B validate` at the root holds every module exactly once; put back and
    root removed: every pom byte-identical, and the owner's `mvn -f APP/pom.xml -Pdev validate` gives the reactor
    the original gives."""
    if shutil.which("mvn") is None:
        pytest.skip("mvn is not on PATH")
    from sbmig.analyze.aggregator import (
        plan_aggregator,
        put_back_profile_modules,
        set_aside_profile_modules,
        write_aggregator,
    )
    from sbmig.analyze.analyzer import PathView
    from sbmig.analyze.pom_parser import parse_poms
    src = _shape(tmp_path / "a", name)
    pristine = tmp_path / "pristine"
    shutil.copytree(src, pristine)
    before = _poms(src)
    ws = PathView(src)
    plan = plan_aggregator(ws)
    assert plan is not None and plan.profile_not_set_aside == "", plan
    write_aggregator(ws, plan)
    records = set_aside_profile_modules(ws, plan)
    skipped = {p for p, _w in plan.profile_skipped}
    poms, _ = parse_poms(PathView(pristine))
    want = sorted({p.artifact_id for p in poms if p.path not in skipped} | {plan.artifact_id})
    order, text = _mvn(src)
    print(f"\n{name}: root lists {plan.modules}; set aside {[r['pom'] for r in records]}; Maven at the root: {order}")
    assert "duplicated in the reactor" not in text and "BUILD SUCCESS" in text, text[-2500:]
    assert len(order) == len(set(order))
    assert sorted(o for o in order if "${" not in o) == sorted(w for w in want if "${" not in w) or \
        len(order) == len(want), (order, want)
    res = put_back_profile_modules(ws, records)
    (src / "pom.xml").unlink()
    assert res["left"] == [] and _poms(src) == before, res
    owner, otext = _mvn(src, "-f", "APP/pom.xml", "-Pdev")
    original, ptext = _mvn(pristine, "-f", "APP/pom.xml", "-Pdev")
    print(f"{name}: byte-identical after the put-back: yes; owner's -Pdev reactor: {owner} (original: {original})")
    assert owner == original and ("BUILD SUCCESS" in otext) == ("BUILD SUCCESS" in ptext)


@pytest.mark.integration
def test_d14_real_maven_jc_root_that_stays_builds_every_module_once_with_any_profile(cfg, tmp_path):
    """Two tops (TOOLS depends on BATCH), APP's `dev` activeByDefault and `prod` both list BATCH, WEB, EAR,
    plus `always` (Maven switches it on, which switches `dev` off). After intake's edits and the root-stays ending
    (the lists stay out of the profiles), `mvn -o -B validate` at the root holds every module once with no profile,
    with -Pdev and with -Pprod."""
    if shutil.which("mvn") is None:
        pytest.skip("mvn is not on PATH")
    mods = ["BATCH", "WEB", "EAR"]
    abd = "<activation><activeByDefault>true</activeByDefault></activation>"
    always = ("<profile><id>always</id><activation><file><exists>pom.xml</exists></file></activation>"
              "<properties><x>1</x></properties></profile>")
    dep = f"<dependencies><dependency><groupId>{PM}</groupId><artifactId>batch</artifactId><version>1.0.0</version>" \
          "</dependency></dependencies>"
    src = _simple(tmp_path / "src" / "two-tops-default", {
        "APP/pom.xml": _spom("app", "pom", profiles=f"<profiles>{_sprof('dev', mods, abd)}{_sprof('prod', mods)}"
                                                    f"{always}</profiles>"),
        "APP/BATCH/pom.xml": _spom("batch"), "APP/WEB/pom.xml": _spom("web"), "APP/EAR/pom.xml": _spom("ear"),
        "TOOLS/pom.xml": _spom("tools", extra=dep)})
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-d14-jc")
    orch, report = reduced_run(cfg, ws)          # the plan runs (fake builds), the root stays: the lists stay out
    assert orch._generated_root["modules"] == ["APP", "TOOLS", "APP/BATCH", "APP/WEB", "APP/EAR"]
    assert PROFILE_LISTS_MOVED_LINE.format(ids="dev, prod", pom="APP/pom.xml", dirs="APP/BATCH, APP/WEB, APP/EAR",
                                           module="APP") in report.manual_followups
    want = sorted(["app", "tools", "batch", "web", "ear", "app-aggregator"])
    for args in ((), ("-Pdev",), ("-Pprod",)):
        order, text = _mvn(ws.root, *args)
        print(f"\ntwo tops {' '.join(args) or 'no profile'}: Maven at the root: {order}")
        assert "duplicated in the reactor" not in text and "BUILD SUCCESS" in text, text[-2500:]
        assert sorted(order) == want, order


def _nested(tmp_path: Path) -> Path:
    """APP's profile lists NEST (main X) and NEST2 (its own profile lists Z): two poms to set aside."""
    src = tmp_path / "src" / "nested"
    return _simple(src, {
        "APP/pom.xml": _spom("app", "pom", profiles=f"<profiles>{_sprof('dev', ['NEST', 'NEST2'])}</profiles>"),
        "APP/NEST/pom.xml": _spom("nest", "pom", main=("X",)), "APP/NEST/X/pom.xml": _spom("x"),
        "APP/NEST2/pom.xml": _spom("nest2", "pom", profiles=f"<profiles>{_sprof('q', ['Z'])}</profiles>"),
        "APP/NEST2/Z/pom.xml": _spom("z")})


def test_e9_m11_a_write_that_fails_during_the_set_aside_undoes_it_and_plans_as_before(cfg, tmp_path, monkeypatch):
    """The second pom cannot be written: the first gets its bytes back, nothing is set
    aside, the tree is planned as the committed code plans it, and the line says why."""
    import pathlib
    src = _nested(tmp_path)
    original = (src / "APP/pom.xml").read_bytes()
    real = pathlib.Path.write_bytes

    def failing(self, data):
        if self.as_posix().endswith("APP/NEST2/pom.xml") and b"sbmig:profile-modules" in data:
            raise PermissionError("locked")
        return real(self, data)
    monkeypatch.setattr(pathlib.Path, "write_bytes", failing)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-e9-m11")
    _orch, report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    assert (ws.root / "APP/pom.xml").read_bytes() == original
    assert "sbmig:profile-modules" not in ws._git("log", "-p", "--format=").stdout
    assert PROFILE_NOT_SET_ASIDE_LINE.format(why="APP/NEST2/pom.xml: the profile's <modules> element cannot be set "
                                                 "aside safely") in report.manual_followups
    [gen] = _events(ws, "aggregator_generated")
    assert "set_aside" not in gen and "profile_modules" not in gen


def test_e4_a_profile_modules_without_a_module_is_left_alone(cfg, tmp_path):
    """`<modules></modules>` or only a commented module in one profile: the other profiles are
    set aside and the run is the normal one."""
    for extra in ("<modules></modules>", "<modules><!-- <module>BATCH</module> --></modules>"):
        src = _src(tmp_path / extra[:12].replace("<", "").replace(">", ""))
        app = src / "APP/pom.xml"
        app.write_text(app.read_text(encoding="utf-8").replace(
            "  </profiles>", f"    <profile><id>local</id>{extra}</profile>\n  </profiles>"), encoding="utf-8")
        ws = Workspace.from_input(src, tmp_path / ("out" + str(len(extra))), run_id="t-e4")
        _orch, _report = reduced_run(cfg, ws)
        [gen] = _events(ws, "aggregator_generated")
        assert gen["set_aside"] == [{"pom": "APP/pom.xml", "profiles": ["dev", "prod"]}], gen
        assert not _events(ws, "profile_modules_not_set_aside")
        assert (ws.root / "APP/pom.xml").read_bytes() == app.read_bytes()        # put back exactly, `local` untouched


def test_e5_the_edited_files_list_compares_with_the_pom_as_uploaded(cfg, tmp_path):
    """A structure-keeping run does not list APP/pom.xml for the put-back; a run whose root
    stays shows the real change (the <modules> elements gone, the note in their place), never the marker."""
    ws = Workspace.from_input(_src(tmp_path / "a"), tmp_path / "out-a", run_id="t-e5-keep")
    _orch, report = reduced_run(cfg, ws)
    assert "APP/pom.xml" not in [c.path for c in report.code_changes]
    ws2 = Workspace.from_input(_two_tops(tmp_path / "b"), tmp_path / "out-b", run_id="t-e5-stay")
    _orch2, report2 = reduced_run(cfg, ws2)
    [app] = [c for c in report2.code_changes if c.path == "APP/pom.xml"]
    assert "sbmig:profile-modules" not in app.diff
    assert "-      <modules>" in app.diff and f"+      {MOVED_NOTE}" in app.diff, app.diff
    assert app.removed > 0 and app.added == 2


# ------------------------------------------------------------------- equal coordinates in the moved line
def _equal_copy(tmp_path: Path, artifact: str = "web") -> Path:
    """Two tops (the root stays): `dev` lists APP/WEB, `prod` lists APP/WEB-prod with the same coordinates."""
    profs = f"<profiles>{_sprof('dev', ['WEB', 'BATCH'])}{_sprof('prod', ['WEB-prod', 'BATCH'])}</profiles>"
    return _simple(tmp_path / "src" / "equal-copy", {
        "APP/pom.xml": _spom("app", "pom", profiles=profs), "APP/WEB/pom.xml": _spom(artifact),
        "APP/WEB-prod/pom.xml": _spom(artifact, extra="<properties><web>prod</web></properties>"),
        "APP/BATCH/pom.xml": _spom("batch"),
        "TOOLS/pom.xml": _spom("tools", extra=f"<dependencies><dependency><groupId>{PM}</groupId><artifactId>batch"
                                              "</artifactId><version>1.0.0</version></dependency></dependencies>")})


def test_g2_a_pom_left_out_for_equal_coordinates_gets_its_own_tail(cfg, tmp_path):
    ws = Workspace.from_input(_equal_copy(tmp_path), tmp_path / "out", run_id="t-g2-jv")
    _orch, report = reduced_run(cfg, ws)
    assert (ws.root / "pom.xml").is_file()
    want = (PROFILE_LISTS_MOVED_LINE.format(ids="dev, prod", pom="APP/pom.xml", dirs="APP/WEB, APP/BATCH",
                                            module="APP")
            + PROFILE_LISTS_MOVED_SAME.format(dir="APP/WEB-prod", other="APP/WEB", lister="the root pom.xml"))
    assert want in report.manual_followups, [x for x in report.manual_followups if x.startswith("sbmig took")]
    assert want.endswith("; APP/WEB-prod has the same coordinates as APP/WEB, and a build can hold only one of them: "
                         "this run built and checked APP/WEB only; APP/WEB-prod was not built, so nothing says that "
                         "it builds after the migration; no profile chooses APP/WEB-prod any more, and it can be "
                         "listed only in place of APP/WEB in the root pom.xml, never next to it")
    assert "no pom lists" not in want
    [moved] = _events(ws, "profile_modules_moved")
    assert moved["nowhere"] == {"APP/pom.xml": ["APP/WEB-prod"]}
    assert moved["same_coordinates"] == {"APP/pom.xml": {"APP/WEB-prod": ["APP/WEB", "pom.xml"]}}


def test_g2_coordinates_that_cannot_be_compared_keep_the_generic_tail(cfg, tmp_path):
    ws = Workspace.from_input(_equal_copy(tmp_path, artifact="${web.id}"), tmp_path / "out", run_id="t-g2-prop")
    _orch, report = reduced_run(cfg, ws)
    [line] = [x for x in report.manual_followups if x.startswith("sbmig took the <modules> lists")]
    assert "has the same coordinates" not in line
    assert line.endswith(PROFILE_LISTS_MOVED_NOWHERE.format(nowhere="APP/WEB-prod")), line


def _edit_root(cfg, tmp_path):
    """A module taken off the root during the run: the moved line names it as listed nowhere."""
    from sbmig.analyze.profile_modules import set_aside
    ws = Workspace.from_input(_two_tops(tmp_path), tmp_path / "out", run_id="t-g2-edit")
    orch, report = reduced_run(cfg, ws, stop_after=Phase.INTAKE)
    records = orch._set_aside_records()
    app = ws.root / "APP/pom.xml"
    app.write_text(set_aside(app.read_text(encoding="utf-8"))[0], encoding="utf-8")
    root = _intake_root(ws)
    root.write_text(root.read_text(encoding="utf-8").replace("<module>APP/BATCH</module>", ""), encoding="utf-8")
    report.manual_followups = []
    orch._move_profile_modules(report, records)
    return ws, report


def test_g2_the_generic_tail_reads_right_for_one_module(cfg, tmp_path):
    _ws, report = _edit_root(cfg, tmp_path)
    [line] = report.manual_followups
    assert line.endswith("; no pom lists APP/BATCH now: add what must be built to the root pom.xml")


@pytest.mark.integration
def test_g2_real_maven_the_advice_of_both_tails_builds(cfg, tmp_path):
    """Two tops, `prod` lists a copy of APP/WEB with the same coordinates: listing the copy next to APP/WEB stops
    with `duplicated in the reactor`; in place of APP/WEB there is no duplicate. A module taken off the root:
    adding it back to the root puts it in the reactor again."""
    if shutil.which("mvn") is None:
        pytest.skip("mvn is not on PATH")
    ws = Workspace.from_input(_equal_copy(tmp_path / "jv"), tmp_path / "out-jv", run_id="t-g2-mvn-jv")
    reduced_run(cfg, ws)
    root = ws.root / "pom.xml"
    text = root.read_text(encoding="utf-8")
    assert "<module>APP/WEB</module>" in text and "WEB-prod" not in text
    root.write_text(text.replace("<module>APP/WEB</module>", "<module>APP/WEB</module><module>APP/WEB-prod</module>"),
                    encoding="utf-8")
    _order, added = _mvn(ws.root)
    assert "duplicated in the reactor" in added                   # the generic advice would fail here
    root.write_text(text.replace("<module>APP/WEB</module>", "<module>APP/WEB-prod</module>"), encoding="utf-8")
    order, replaced = _mvn(ws.root)
    print(f"\nequal copy, APP/WEB replaced by APP/WEB-prod: {order}")
    assert "BUILD SUCCESS" in replaced and "web" in order and len(order) == len(set(order)), replaced[-2000:]
    ws2, _report = _edit_root(cfg, tmp_path / "edit")
    before, _t = _mvn(ws2.root)
    assert "profmods-batch" not in before
    root2 = ws2.root / "pom.xml"
    root2.write_text(root2.read_text(encoding="utf-8").replace("</modules>", "<module>APP/BATCH</module></modules>", 1),
                     encoding="utf-8")
    after, text2 = _mvn(ws2.root)
    print(f"module taken off the root, APP/BATCH added: {after}")
    assert "BUILD SUCCESS" in text2 and "profmods-batch" in after, text2[-2000:]


def test_g1_a_root_without_the_mark_is_never_removed_early(cfg, tmp_path, monkeypatch):
    """The journal calls the root generated, but the file no longer holds `AGGREGATOR_MARK` (edited and committed
    after intake): an early ending keeps it, puts the lists back and says they are listed twice."""
    from sbmig.analyze.aggregator import AGGREGATOR_MARK
    from sbmig.loop.orchestrator import Orchestrator
    real = Orchestrator._intake_aggregator

    def intake_then_edit(self, report):
        real(self, report)
        root = self.ws.root / "pom.xml"
        root.write_text(root.read_text(encoding="utf-8").replace(AGGREGATOR_MARK, "written by hand"), encoding="utf-8")
        self.ws.commit("the root pom edited by hand", paths=["pom.xml"])
    monkeypatch.setattr(Orchestrator, "_intake_aggregator", intake_then_edit)
    ws = Workspace.from_input(_src(tmp_path), tmp_path / "out", run_id="t-g1-nomark")
    _orch, report = reduced_run(cfg, ws, stop_after=Phase.ANALYZE)
    assert (ws.root / "pom.xml").is_file() and AGGREGATOR_MARK not in (ws.root / "pom.xml").read_text(encoding="utf-8")
    assert (ws.root / "APP/pom.xml").read_bytes() == (FIXTURE / "APP/pom.xml").read_bytes()
    assert not _events(ws, "aggregator_removed")
    assert EARLY_LINE not in report.manual_followups
    assert PROFILE_TWICE_LINE.format(dirs="DEV, APP/COMMON, APP/BATCH", pom="APP/pom.xml", ids="dev, prod",
                                     module="APP") in report.manual_followups
