"""A converted run tells what the source web.xml declared and the generated project does not have (docs/INTERFACES.md
"v2.1z-dm"): the rows are read from the as-is tree before the swap, both reports, a hand-over line, a flag and a journal
event tell the reader, no value of an init-param or a context-param reaches any file the run writes, and a run whose
web.xml declares nothing is exactly the run it was before (no flag, no line, no section, two empty fields).

The real conversion pipeline and the real analyzer / planner run; Maven, the recipes and the restructure are fakes."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from sbmig.analyze import analyze_project
from sbmig.core.workspace import Workspace
from sbmig.loop.convert import FLAG_CONVERTED, FLAG_WEBXML, WEBXML_LINE_HEAD
from sbmig.plan import build_plan
from sbmig.report.guide_ko import WEBXML_LEFT_TITLE
from sbmig.report.markdown import WEB_XML_LEFT_TITLE
from tests.fwconvert.test_webxml_left import MARKER, WEB_XML

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_intake_convert_real import TREE, _cfg
from .test_orchestrator import make_orch

FILTER_SRC = "src/main/java/com/example/shop/web/LoginCheckFilter.java"


def _ws(tmp_path: Path, web_xml: str | None, name: str = "shop-app") -> Workspace:
    src = tmp_path / name / "shop-app"
    tree = {k: v for k, v in TREE.items() if k != "WebContent/WEB-INF/web.xml"}
    if web_xml is not None:
        tree["WebContent/WEB-INF/web.xml"] = web_xml
    tree[FILTER_SRC] = "package com.example.shop.web;\npublic class LoginCheckFilter {}\n"
    for rel, text in tree.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return Workspace.from_input(src, tmp_path / name / "out", run_id="t-conv-webxml")


def _run(cfg, ws):
    orch = make_orch(_cfg(cfg), ws, analyzer=analyze_project, planner=build_plan,
                     build=FakeBuildRunner(ws, fn=lambda w, call: ok_build(call.get("goal") or "compile")))
    return orch.run()


def _written(run_dir: Path) -> dict[str, str]:
    """Every file the run wrote, the project's git objects aside (zlib-compressed: the as-is snapshot)."""
    out = {}
    for p in run_dir.rglob("*"):
        if p.is_file() and ".git" not in p.relative_to(run_dir).parts:
            out[p.relative_to(run_dir).as_posix()] = p.read_bytes().decode("utf-8", errors="replace")
    return out


def test_declarations_are_told_everywhere_and_no_value_is_written(cfg, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    ws = _ws(tmp_path, WEB_XML)
    report = _run(cfg, ws)
    assert FLAG_CONVERTED in report.flags and FLAG_WEBXML in report.flags
    conv = report.conversion
    assert conv.web_xml_total == len(conv.web_xml) == 17
    assert {r["file"] for r in conv.web_xml} == {"WebContent/WEB-INF/web.xml"}
    first = conv.web_xml[0]
    assert (first["kind"], first["name"], first["source"]) == ("filter", "loginCheck", FILTER_SRC)
    # the generated project has no web.xml: what the rows name is really not in the result
    assert not list(ws.root.rglob("web.xml"))
    lines = [x for x in report.manual_followups if x.startswith(WEBXML_LINE_HEAD)]
    assert len(lines) == 1 and "17 declarations" in lines[0] and "filter 3, servlet 3, listener 2" in lines[0]
    [ev] = [e for e in journal_events(ws) if e.get("event") == "convert_web_xml"]
    assert ev["files"] == 1 and ev["rows"] == 17 and ev["counts"]["filter"] == 3 and ev["counts"]["context-param"] == 2
    files = _written(ws.run_dir)
    for name in ("report.json", "report.md", "journal.jsonl", "convert/queue.json", "convert/summary.json"):
        assert name in files, sorted(files)
    leaked = [name for name, text in files.items() if MARKER in text]
    assert not leaked, leaked
    assert MARKER not in caplog.text                              # what sbmig.log would hold
    md = files["report.md"]
    assert WEBXML_LEFT_TITLE in md or WEB_XML_LEFT_TITLE in md
    data = json.loads(files["report.json"])
    assert data["conversion"]["web_xml_total"] == 17


def test_a_descriptor_that_declares_nothing_changes_nothing(cfg, tmp_path):
    # the context carry reads web.xml for the declared root contexts on purpose: this test is about the record alone
    cfg = cfg.model_copy(deep=True)
    cfg.convert.carry_own = False
    plain = _run(cfg, _ws(tmp_path, '<web-app version="3.1"><display-name>shop-app</display-name></web-app>\n', "a"))
    none = _run(cfg, ws_none := _ws(tmp_path, None, "b"))
    full = _run(cfg, ws_full := _ws(tmp_path, WEB_XML, "c"))
    for r in (plain, none):
        assert r.conversion.web_xml == [] and r.conversion.web_xml_total == 0
        assert FLAG_WEBXML not in r.flags
        assert not [x for x in r.manual_followups if x.startswith(WEBXML_LINE_HEAD)]
    md = (ws_none.run_dir / "report.md").read_text(encoding="utf-8")
    assert WEBXML_LEFT_TITLE not in md and WEB_XML_LEFT_TITLE not in md and FLAG_WEBXML not in md
    [ev] = [e for e in journal_events(ws_none) if e.get("event") == "convert_web_xml"]
    assert ev == {**ev, "files": 0, "rows": 0, "counts": {}}
    # never a verdict: the run with declarations ends exactly like the run without
    assert (full.success, full.final_build.ok, full.exit_code if hasattr(full, "exit_code") else None) == \
        (none.success, none.final_build.ok, none.exit_code if hasattr(none, "exit_code") else None)
    assert [f for f in full.flags if f != FLAG_WEBXML] == none.flags
    assert [x for x in full.manual_followups if not x.startswith(WEBXML_LINE_HEAD)] == none.manual_followups
    assert len(full.error_entries or []) == len(none.error_entries or [])
    tracked = ["ls-files"]
    assert ws_full._git(*tracked).stdout == ws_none._git(*tracked).stdout


def test_queue_json_holds_the_password_item_of_what_was_carried(cfg, tmp_path):
    """The real converter on the beans fixture: convert/queue.json holds the item text the conversion decided; with
    carried settings files it never says the password was not carried over."""
    import shutil
    src = tmp_path / "src" / "shop-app"
    shutil.copytree(Path(__file__).resolve().parents[2] / "fixtures/projects/fw-convert-beans", src)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-conv-pw")
    report = _run(cfg, ws)
    assert report.conversion is not None and report.conversion.converted
    queue = json.loads((ws.run_dir / "convert" / "queue.json").read_text(encoding="utf-8"))
    [item] = [q["reason"] for q in queue if q["reason"].startswith("[DATASOURCE_PASSWORD]")]
    assert "keep their values as written" in item and "not carried over" not in item and "example-only" not in item
