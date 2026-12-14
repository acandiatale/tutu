"""v2.1z-eb: the orchestrator drops the advisories of libraries the framework runs on at analysis and writes the one
hand-over line at the end, from the final tree; a refused run and a run that is not a framework run get nothing."""
from types import SimpleNamespace

from sbmig.analyze.framework_libs import LIBRARIES, kept_line
from sbmig.core.config import FrameworkConfig
from sbmig.core.models import AdvisoryFinding, FrameworkEvidence, FrameworkUse, LibraryUsage
from sbmig.core.workspace import Workspace
from sbmig.loop.orchestrator import Orchestrator

USE = FrameworkUse(patterns=["example-fw-core"], name="Example", scope="jdk-jakarta",
                   evidence=[FrameworkEvidence(source="direct", artifact="com.example.fw:example-fw-core")])
BEAN = ('<beans xmlns="http://www.springframework.org/schema/beans">\n'
        '  <bean id="c" class="org.springframework.cache.ehcache.EhCacheCacheManager"/>\n</beans>\n')


def _orch(tmp_path, framework=USE, runs_on=("ehcache2",)):
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    events: list[dict] = []
    ws = Workspace(root, tmp_path / "run", "t-run")
    ws.journal = events.append
    prof = SimpleNamespace(framework=framework, libraries=[LibraryUsage(name="ehcache2")])
    return SimpleNamespace(ws=ws, cfg=SimpleNamespace(framework=FrameworkConfig(runs_on=list(runs_on))),
                           profile=prof), events


def _f(aid, lib):
    return AdvisoryFinding(advisory_id=aid, library=lib, status="eol", title=aid, policy="guide")


def test_analysis_drops_the_kept_advisory_and_journals_it(tmp_path):
    o, events = _orch(tmp_path)
    items = [_f("commons-dbcp1", "dbcp1"), _f("ehcache2", "ehcache2")]
    assert [f.advisory_id for f in Orchestrator._framework_kept_out(o, o.profile, items)] == ["commons-dbcp1"]
    assert events == [{"event": "framework_libraries_kept", "findings": ["ehcache2"]}]
    o2, events2 = _orch(tmp_path, framework=None)
    assert Orchestrator._framework_kept_out(o2, o2.profile, items) == items and events2 == []


def test_end_of_run_line_from_the_final_tree(tmp_path):
    o, events = _orch(tmp_path)
    p = o.ws.abs("DEV/src/main/resources/applicationContext.xml")
    p.parent.mkdir(parents=True)
    p.write_text(BEAN, encoding="utf-8")
    report = SimpleNamespace(flags=["framework-project"], manual_followups=["other line"])
    Orchestrator._framework_library_lines(o, report)
    Orchestrator._framework_library_lines(o, report)                    # twice: still one line
    assert len(report.manual_followups) == 2 and report.manual_followups[0] == "other line"
    assert "`DEV/src/main/resources/applicationContext.xml`" in report.manual_followups[1]
    assert events[0] == {"event": "framework_libraries",
                         "libraries": [{"library": "ehcache2", "java": 0, "xml": 1, "incomplete": ""}]}


def test_no_line_for_a_refused_or_ordinary_run(tmp_path):
    o, _ = _orch(tmp_path)
    refused = SimpleNamespace(flags=["aborted", "framework-version-unsupported"], manual_followups=[])
    Orchestrator._framework_library_lines(o, refused)
    assert refused.manual_followups == []
    for o2 in (_orch(tmp_path, framework=None)[0], _orch(tmp_path, runs_on=())[0]):
        r = SimpleNamespace(flags=[], manual_followups=[])
        Orchestrator._framework_library_lines(o2, r)
        assert r.manual_followups == []
    o.profile = None
    r = SimpleNamespace(flags=[], manual_followups=[])
    Orchestrator._framework_library_lines(o, r)
    assert r.manual_followups == []
    ok = SimpleNamespace(flags=[], manual_followups=[])
    o3, _ = _orch(tmp_path)
    Orchestrator._framework_library_lines(o3, ok)
    assert ok.manual_followups == [kept_line(LIBRARIES["ehcache2"], "Example")]


# ---------------------------------------------------------------- through the wiring of a whole (fake) run
def _fw_profile():
    from .fakes import make_profile
    p = make_profile()
    p.framework = FrameworkUse(patterns=["example-fw-core"], name="Example", scope="full",
                               evidence=[FrameworkEvidence(source="direct", artifact="com.example.fw:example-fw-core",
                                                           version="1.0.0", where="pom.xml")])
    p.libraries = [LibraryUsage(name="ehcache2", version="2.10.9.2", evidence=["pom:net.sf.ehcache:ehcache:2.10.9.2"])]
    return p


def _whole_run(cfg, ws, profile):
    from .fakes import FakeFixer
    from .test_orchestrator import FOO, fix_all, make_orch
    ws.write(FOO, ws.read(FOO) + "\n// broken\n" if "broken" not in ws.read(FOO) else ws.read(FOO))
    ws.write("src/main/resources/ctx.xml", BEAN)
    ws.write("src/main/resources/pom.xml", BEAN)                          # a pom is never evidence
    ws.write("legacy/old-ctx.xml", BEAN)
    fixer = FakeFixer(script_fn=fix_all)
    orch = make_orch(cfg, ws, profile=profile, fixer=fixer)
    orch.ws.set_outside_build(["legacy/old-ctx.xml"])                      # left outside the build: not evidence
    return orch.run(), fixer


def test_a_framework_run_through_analysis_finalize_and_the_fix_loop(cfg, ws):
    from .fakes import journal_events
    report, fixer = _whole_run(cfg, ws, _fw_profile())
    assert "ehcache2" not in [f.advisory_id for f in report.advisories]          # _evaluate_advisories cut it
    ev = journal_events(ws)
    assert {"event": "framework_libraries_kept", "findings": ["ehcache2"]} in [
        {k: e[k] for k in ("event", "findings")} for e in ev if e["event"] == "framework_libraries_kept"]
    kept = [m for m in report.manual_followups if "stays as it is" in m]          # _finalize_advisories wrote it
    assert len(kept) == 1 and "`src/main/resources/ctx.xml`" in kept[0]
    assert "pom.xml" not in kept[0] and "legacy/" not in kept[0]
    assert next(e for e in ev if e["event"] == "framework_libraries")["libraries"][0]["xml"] == 1
    # the hand-over puts it where the advisory items are
    assert report.handover is not None and kept[0] in report.handover.from_here
    # the fix loop's request carries the names (BuildFixLoop._ask_llm)
    assert fixer.contexts and all(c.framework_libraries == ["ehcache2"] for c in fixer.contexts)
    md = (ws.run_dir / "report.md").read_text()
    assert "Replace EhCacheCacheManager" not in md and kept[0] in md


def test_an_ordinary_run_through_the_same_wiring(cfg, ws):
    from .fakes import journal_events
    p = _fw_profile()
    p.framework = None
    report, fixer = _whole_run(cfg, ws, p)
    assert "ehcache2" in [f.advisory_id for f in report.advisories]
    assert not [m for m in report.manual_followups if "stays as it is" in m]
    assert not [e for e in journal_events(ws) if e["event"].startswith("framework_libraries")]
    assert fixer.contexts and all(c.framework_libraries == [] for c in fixer.contexts)


def test_an_upgrade_that_stopped_says_not_every_file_was_checked(tmp_path):
    o, _ = _orch(tmp_path)
    r = SimpleNamespace(flags=["aborted", "aborted:upgrade-failed"], manual_followups=[])
    Orchestrator._framework_library_lines(o, r)
    assert r.manual_followups == [kept_line(LIBRARIES["ehcache2"], "Example") + ". Spring 6 removed its adapter "
                                  "package `org.springframework.cache.ehcache`. The upgrade stopped midway, so the "
                                  "files were checked as it left them"]
