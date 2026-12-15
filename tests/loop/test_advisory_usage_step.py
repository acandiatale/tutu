"""v2.1z-eg: the orchestrator reads the usage case at the end of the run, from the tree the run leaves, records it on
the finding and writes one journal line (counts only); a replaced finding, a stopped run and a kept framework run."""
from types import SimpleNamespace

from sbmig.core.config import FrameworkConfig
from sbmig.core.models import CaseType, FrameworkEvidence, FrameworkUse, LibraryUsage, RunReport
from sbmig.core.workspace import Workspace
from sbmig.loop.orchestrator import Orchestrator

from tests.advisory.eg_samples import T0, ehcache, hystrix

DIRECT = "package com.example;\nimport net.sf.ehcache.CacheManager;\npublic class C { CacheManager m; }\n"


def _orch(tmp_path, cfg, files=None, case=CaseType.SPRING_BOOT):
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    (root / "pom.xml").write_text("<project/>\n")
    for rel, text in (files or {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    events: list[dict] = []
    ws = Workspace(root, tmp_path / "run", "t-run")
    ws.journal = events.append
    return SimpleNamespace(ws=ws, cfg=cfg, profile=SimpleNamespace(case_type=case, services=[])), events


def _report(findings, flags=()):
    return RunReport(run_id="r", project_name="demo", case_type=CaseType.SPRING_BOOT, started_at=T0, finished_at=T0,
                     advisories=list(findings), flags=list(flags))


def test_direct_case_recorded_and_journaled(tmp_path, cfg):
    o, events = _orch(tmp_path, cfg, {"src/main/java/com/example/C.java": DIRECT,
                                      "src/main/resources/ehcache.xml": "<ehcache/>\n"})
    f, h = ehcache(), hystrix()
    Orchestrator._advisory_usage(o, _report([f, h]), [f, h])
    assert f.usage.case == "direct" and f.usage.auto_files == ["src/main/resources/ehcache.xml"]
    assert h.usage is None and not f.usage.as_left
    assert events == [{"event": "advisory_usage", "advisories": [
        {"library": "ehcache2", "advisory": "ehcache2", "case": "direct", "adapter_java": 0, "adapter_xml": 0,
         "library_java": 1, "library_xml": 0, "auto_files": 1, "mention_files": 0, "incomplete": "",
         "mention_incomplete": "", "capped": [], "as_left": False, "boot": True}]}]


def test_replaced_finding_is_not_read(tmp_path, cfg):
    o, events = _orch(tmp_path, cfg)
    f = ehcache(outcome="replaced")
    Orchestrator._advisory_usage(o, _report([f]), [f])
    assert f.usage is None and events == []


def test_stopped_run_says_as_left(tmp_path, cfg):
    o, _ = _orch(tmp_path, cfg, {"src/main/java/com/example/C.java": DIRECT})
    f = ehcache()
    Orchestrator._advisory_usage(o, _report([f], flags=["aborted"]), [f])
    assert f.usage.as_left and f.usage.text.endswith("checked as it left them.")


def test_conversion_gets_no_spring_boot_sentence(tmp_path, cfg):
    o, events = _orch(tmp_path, cfg, {"src/main/resources/ehcache.xml": "<ehcache/>\n"})
    f = ehcache()
    Orchestrator._advisory_usage(o, _report([f], flags=["framework-converted"]), [f])
    assert f.usage.case == "declared" and f.usage.auto_files == [] and events[0]["advisories"][0]["boot"] is False


def test_unreadable_tree_journals_why_and_records_nothing(tmp_path, cfg):
    o, events = _orch(tmp_path, cfg)
    o.ws = SimpleNamespace(root=tmp_path / "missing", journal=events.append)
    f = ehcache()
    Orchestrator._advisory_usage(o, _report([f]), [f])
    assert f.usage is None
    assert events == [{"event": "advisory_usage", "advisories": [
        {"library": "ehcache2", "advisory": "ehcache2", "case": None, "why": "unreadable-tree"}]}]


def test_kept_framework_run_has_no_finding_to_read(tmp_path, cfg):
    """Guard: v2.1z-eb takes the finding out at analysis, so the step sees nothing and writes nothing."""
    o, events = _orch(tmp_path, cfg, {"src/main/java/com/example/C.java": DIRECT})
    o.cfg = SimpleNamespace(framework=FrameworkConfig(runs_on=["ehcache2"]), advisories=cfg.advisories)
    o.profile = SimpleNamespace(framework=FrameworkUse(patterns=["example-fw-core"], name="Example",
                                                       evidence=[FrameworkEvidence(source="direct",
                                                                                   artifact="com.example.fw:x")]),
                                libraries=[LibraryUsage(name="ehcache2")], case_type=CaseType.SPRING_BOOT,
                                services=[])
    shown = Orchestrator._framework_kept_out(o, o.profile, [ehcache()])
    events.clear()
    Orchestrator._advisory_usage(o, _report(shown), shown)
    assert shown == [] and events == []
