"""v2.1z-eo at intake (Orchestrator).

Part 2: a pom.xml that cannot be read and that no parsed pom lists as a module or names as its in-tree parent is
named once (Handover line, flag `pom-unreadable-left-out`, journal `pom_unreadable_left_out`), is not repeated as a
parser warning, and the OpenRewrite parse-problem list drops it (no "convert it by hand"). Part 3: the intake hides a
folder only when every pom under it was named a copy, and the probe's APP / APP/WEB tree is no longer refused."""
from __future__ import annotations

import types
from pathlib import Path

import pytest

from sbmig.analyze import analyze_project
from sbmig.analyze.pom_only import UNREADABLE_EVENT, UNREADABLE_FLAG, UNREADABLE_LINE
from sbmig.core.models import RunReport
from sbmig.core.workspace import Workspace

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_orchestrator import make_orch
from .test_stray_pom_copy import TREE

BODY = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>"
        "<artifactId>example-batch</artifactId><version>1</version></project>")
SHAPES = {
    "ampersand": ('<?xml version="1.0" encoding="UTF-8"?>\n<project><modelVersion>4.0.0</modelVersion>'
                  "<artifactId>example-batch</artifactId><description>batch & jobs</description></project>\n"),
    "comment": f"<!--\n{BODY}\n-->\n",
    "comment-with-declaration": f'<?xml version="1.0" encoding="UTF-8"?>\n<!--\n{BODY}\n-->\n',
    "zero-byte": "",
}
BASE = {k: v for k, v in TREE.items() if not k.startswith("boot/bin/")}


def _ws(tmp_path: Path, files: dict[str, str]) -> Workspace:
    src = tmp_path / "src" / "proj"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    w = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    w.git_init()
    return w


def _orch(cfg, ws):
    return make_orch(cfg, ws, analyzer=analyze_project, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()))


def _report() -> RunReport:
    from datetime import datetime, timezone

    from sbmig.core.models import CaseType
    return RunReport(run_id="t", project_name="p", case_type=CaseType.UNKNOWN, started_at=datetime.now(timezone.utc))


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_a_run_names_the_unreadable_pom_once(cfg, tmp_path, shape):
    ws = _ws(tmp_path, {**BASE, "batch/pom.xml": SHAPES[shape]})
    report = _orch(cfg, ws).run()
    line = UNREADABLE_LINE.format(pom="batch/pom.xml")
    assert report.manual_followups.count(line) == 1 and UNREADABLE_FLAG in report.flags
    [ev] = [e for e in journal_events(ws) if e["event"] == UNREADABLE_EVENT]
    assert ev["poms"] == ["batch/pom.xml"]
    text = report.model_dump_json()
    assert "pom skipped" not in text                       # neither the plan nor the Handover repeats the warning
    assert (ws.root / "batch/pom.xml").read_text(encoding="utf-8") == SHAPES[shape]
    assert report.success and report.final_build is not None and report.final_build.ok


def test_a_tree_where_every_pom_parses_has_no_line(cfg, tmp_path):
    ws = _ws(tmp_path, BASE)
    report = _orch(cfg, ws).run()
    assert UNREADABLE_FLAG not in report.flags
    assert not [e for e in journal_events(ws) if e["event"] == UNREADABLE_EVENT]
    assert not any("could not be read as XML" in f for f in report.manual_followups)


def test_a_listed_unreadable_pom_is_not_named(cfg, tmp_path):
    root = BASE["pom.xml"].replace("<module>boot</module>", "<module>boot</module><module>batch</module>")
    ws = _ws(tmp_path, {**BASE, "pom.xml": root, "batch/pom.xml": SHAPES["comment"]})
    orch, report = _orch(cfg, ws), _report()
    orch._intake_unreadable_poms(report)
    assert UNREADABLE_FLAG not in report.flags and report.manual_followups == []
    assert orch._unreadable_left_out == []


# ---------------------------------------------------------------------------- P2-R2: the parse-problem list
def _parse_problems(orch, files: list[str]):
    pr = types.SimpleNamespace(notes=[])
    step = types.SimpleNamespace(id="transform.rewrite")
    orch._report_parse_problems(pr, step, types.SimpleNamespace(parse_problems=files, log_path=None))
    return pr


def test_the_rewrite_parse_problems_drop_the_left_out_pom(cfg, tmp_path):
    ws = _ws(tmp_path, {**BASE, "batch/pom.xml": SHAPES["ampersand"]})
    orch = _orch(cfg, ws)
    orch._intake_unreadable_poms(_report())
    pr = _parse_problems(orch, ["batch/pom.xml", "boot/src/main/java/com/example/app/Broken.java"])
    [ev] = [e for e in journal_events(ws) if e["event"] == "rewrite_parse_problems"]
    assert ev["files"] == ["boot/src/main/java/com/example/app/Broken.java"]
    assert len(pr.notes) == 1 and "batch/pom.xml" not in pr.notes[0]


def test_only_the_left_out_pom_leaves_no_parse_problem(cfg, tmp_path):
    ws = _ws(tmp_path, {**BASE, "batch/pom.xml": SHAPES["ampersand"]})
    orch = _orch(cfg, ws)
    orch._intake_unreadable_poms(_report())
    pr = _parse_problems(orch, ["batch/pom.xml"])
    assert pr.notes == [] and not [e for e in journal_events(ws) if e["event"] == "rewrite_parse_problems"]


def test_other_parse_problems_are_reported_as_today(cfg, tmp_path):
    ws = _ws(tmp_path, BASE)
    orch = _orch(cfg, ws)
    orch._intake_unreadable_poms(_report())
    pr = _parse_problems(orch, ["batch/pom.xml"])
    [ev] = [e for e in journal_events(ws) if e["event"] == "rewrite_parse_problems"]
    assert ev["files"] == ["batch/pom.xml"] and len(pr.notes) == 1


# ---------------------------------------------------------------------------- P3: the stray-copy rule at intake
NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _app(version: str, packaging: str, modules: str = "") -> str:
    return (f'<project {NS}><modelVersion>4.0.0</modelVersion><groupId>g</groupId><artifactId>app</artifactId>'
            f"<version>{version}</version><packaging>{packaging}</packaging>{modules}</project>")


@pytest.mark.parametrize("v_web", ["1", "2"])
def test_the_app_pom_is_no_copy_of_its_own_module(cfg, tmp_path, v_web):
    ws = _ws(tmp_path, {"APP/pom.xml": _app("1", "pom", "<modules><module>WEB</module></modules>"),
                        "APP/WEB/pom.xml": _app(v_web, "jar"), "DEV/a.txt": "x\n"})
    report = _orch(cfg, ws).run()
    assert "stray-pom-ignored" not in report.flags and ws.ignored_dirs == set()
    assert not any("build tool" in str(f) for f in report.manual_followups)
    assert "aggregator-generated" in report.flags


def test_the_intake_guard_keeps_a_folder_that_holds_a_pom_that_is_no_copy(cfg, tmp_path, monkeypatch):
    from sbmig.analyze import pom_parser
    ws = _ws(tmp_path, {**BASE, "backup/pom.xml": BASE["boot/pom.xml"], "backup/tools/pom.xml": SHAPES["comment"]})
    stray = pom_parser.StrayPom(path="backup/pom.xml", duplicate_of="boot/pom.xml", coordinates="com.example:app-boot",
                                nested=False)
    monkeypatch.setattr(pom_parser, "find_stray_pom_copies", lambda w: [stray])
    orch, report = _orch(cfg, ws), _report()
    orch._intake_stray_poms(report)
    assert ws.ignored_dirs == set() and not [e for e in journal_events(ws) if e["event"] == "stray_pom_ignored"]


def test_a_backup_aggregator_is_hidden_with_flag_and_line_as_today(cfg, tmp_path):
    def p(a: str, modules: str = "", packaging: str = "jar") -> str:
        return (f'<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>{a}'
                f"</artifactId><version>1</version><packaging>{packaging}</packaging>{modules}</project>")
    ws = _ws(tmp_path, {"pom.xml": p("root", "<modules><module>app</module></modules>", "pom"),
                        "app/pom.xml": p("app-agg", "<modules><module>core</module></modules>", "pom"),
                        "app/core/pom.xml": p("app-core"),
                        "backup/pom.xml": p("app-agg", "<modules><module>core</module><module>extra</module></modules>",
                                            "pom"),
                        "backup/core/pom.xml": p("app-core"), "backup/extra/pom.xml": p("app-extra")})
    orch, report = _orch(cfg, ws), _report()
    orch._intake_stray_poms(report)
    assert ws.ignored_dirs == {"backup"}
    [ev] = [e for e in journal_events(ws) if e["event"] == "stray_pom_ignored"]     # the flag goes to the run's report
    assert ev["poms"] == ["backup/pom.xml"] and ev["dirs"] == ["backup"]
    assert [f for f in report.manual_followups if f.startswith("pom copy ignored: `backup/pom.xml`")]


def test_a_copy_folder_with_a_pom_listed_from_outside_is_not_hidden_at_intake(cfg, tmp_path):
    ws = _ws(tmp_path, {**BASE, "pom.xml": BASE["pom.xml"].replace("<module>boot</module>",
                                                                   "<module>boot</module><module>backup/tools</module>"),
                        "backup/pom.xml": BASE["boot/pom.xml"],
                        "backup/tools/pom.xml": BASE["boot/pom.xml"].replace("app-boot", "app-tools")})
    orch, report = _orch(cfg, ws), _report()
    orch._intake_stray_poms(report)
    assert ws.ignored_dirs == set() and not [e for e in journal_events(ws) if e["event"] == "stray_pom_ignored"]
    assert not [f for f in report.manual_followups if f.startswith("pom copy ignored")]
