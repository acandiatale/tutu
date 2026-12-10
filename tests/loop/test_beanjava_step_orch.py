"""The bean-definitions step inside a run (docs/INTERFACES.md "v2.1z-dv" parts 1, 5 and 6): the gate in order, the
"no trace" run that ends exactly as the run without the step, the record (report.json, beanjava/record.json and
summary.json, flags, the one hand-over line, the journal), the one verdict change, the flows' own records after an
applied step, and a whole conversion run that applies the step with fakes for the package `sbmig.beanjava`."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.cli import run_exit_code
from sbmig.core.interfaces import RestructureResult
from sbmig.core.models import ConversionInfo, Phase, UpgradeInfo
from sbmig.fwupgrade.model import EDIT_DELETE, EDIT_WRITE, Edit
from sbmig.loop import beanjava_step as bjs
from sbmig.loop import convert as cv
from sbmig.loop import layout_facts as lf
from sbmig.loop import upgrade as up
from sbmig.loop.beanjava_step import BeanJavaDeps, BeanJavaOutcome
from sbmig.loop.orchestrator import FLAG_BEAN_JAVA_UNCONFIRMED, Orchestrator

from .fakes import journal_events, ok_build
from .test_intake_convert import GENERATED, _generated_profile, _orch, _ws, cfg, converted_result, pipeline  # noqa: F401

APP = "myShop-boot/src/main/java/com/acme/shop/myShop/MyShopApplication.java"
XML_REL = "legacy-config/a.xml"
XML = f"myShop-boot/src/main/resources/{XML_REL}"
JAVA = "myShop-boot/src/main/java/com/acme/shop/myShop/ABeanConfig.java"
APP_TEXT = ("package com.acme.shop.myShop;\n\nimport org.springframework.boot.SpringApplication;\n"
            "import org.springframework.boot.autoconfigure.SpringBootApplication;\n"
            "import org.springframework.context.annotation.ImportResource;\n\n@SpringBootApplication\n"
            f'@ImportResource({{"classpath:{XML_REL}"}})\npublic class MyShopApplication {{\n}}\n')
APP_AFTER = APP_TEXT.replace("import org.springframework.context.annotation.ImportResource;\n", "") \
    .replace(f'@ImportResource({{"classpath:{XML_REL}"}})\n', "")
BEANS = ('<?xml version="1.0" encoding="UTF-8"?>\n<beans xmlns="http://www.springframework.org/schema/beans">\n'
         '    <bean id="shopDao" class="com.acme.shop.myShop.ShopDao"/>\n</beans>\n')


def _events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


# ---------------------------------------------------------------- the gate


def _gate_self(cfg, **kw):
    budget = SimpleNamespace(llm_off=False, llm_allowed=lambda: True, time_exceeded=lambda: False)
    me = SimpleNamespace(cfg=cfg, _flow="full", _dry_run=False, abort_reason=None, budget=budget, loop=None,
                         ws=SimpleNamespace(stop_requested=lambda: False),
                         _bean_java_app_classes=lambda: [APP], build_succeeded=lambda r: True)
    for k, v in kw.items():
        setattr(me, k, v)
    return me


@pytest.mark.parametrize("case, expected", [
    ("off", "switch-off"), ("flow", "not-a-migration"), ("dry", "not-a-migration"),
    ("dry_flag", "not-a-migration"), ("stop_after", "not-a-migration"), ("aborted", "not-a-migration"),
    ("abort_reason", "not-a-migration"), ("stop_file", "not-a-migration"), ("stop_check_breaks", "not-a-migration"),
    ("no_app", "no-application"), ("build", "build-not-passed"), ("llm_off", "no-llm"), ("llm_budget", "no-llm"),
    ("llm_unavailable", "no-llm"), ("llm_config", "no-llm"), ("go", ""),
])
def test_the_gate_names_each_reason_in_order(cfg, case, expected):
    c = cfg.model_copy(deep=True)
    me = _gate_self(c)
    report = SimpleNamespace(flags=[])
    stop_after = None
    if case == "off":
        c.beanjava.enabled = False
        me.build_succeeded = lambda r: False              # the switch wins over everything after it
    elif case == "flow":
        me._flow = "remediation"
    elif case == "dry":
        me._dry_run = True
    elif case == "dry_flag":
        report.flags = ["dry-run"]
    elif case == "stop_after":
        stop_after = Phase.VERIFY
    elif case == "aborted":
        report.flags = ["aborted:upgrade-failed"]
    elif case == "abort_reason":
        me.abort_reason = "x"
    elif case == "stop_file":
        me.ws.stop_requested = lambda: True
    elif case == "stop_check_breaks":
        def broken():
            raise OSError("no")
        me.ws.stop_requested = broken
    elif case == "no_app":
        me._bean_java_app_classes = lambda: []
        me.build_succeeded = lambda r: False              # no application wins over the build
    elif case == "build":
        me.build_succeeded = lambda r: False
        me.budget.llm_off = True                          # the build wins over the LLM
    elif case == "llm_off":
        me.budget.llm_off = True
    elif case == "llm_budget":
        me.budget.llm_allowed = lambda: False
    elif case == "llm_unavailable":
        me.loop = SimpleNamespace(llm_unavailable=True, llm_config_error=False)
    elif case == "llm_config":
        me.loop = SimpleNamespace(llm_unavailable=False, llm_config_error=True)
    assert Orchestrator._bean_java_not_for(me, report, stop_after) == expected
    assert (expected in bjs.NO_TRACE) == (expected in ("switch-off", "not-a-migration", "no-application"))


def test_the_application_classes_are_the_recorded_ones_that_import_xml(cfg, tmp_path):
    root = tmp_path / "tree"
    (root / "a").mkdir(parents=True)
    (root / "a/App.java").write_text(APP_TEXT, encoding="utf-8")
    (root / "a/Plain.java").write_text("public class Plain {}\n", encoding="utf-8")
    (root / "a/Own.java").write_text(APP_TEXT, encoding="utf-8")           # a project's own class: not recorded
    (root / "a/Big.java").write_text(APP_TEXT + " " * bjs.APP_MAX_BYTES, encoding="utf-8")
    (root / "a/Link.java").symlink_to(root / "a/App.java")
    me = SimpleNamespace(ws=SimpleNamespace(root=root), _bean_java_apps=[])
    Orchestrator._bean_java_note_apps(me, lambda: ["a/App.java", "a\\Plain.java", "a/Big.java", "a/Link.java",
                                                   "a/Gone.java", "a/App.java", ""])
    assert me._bean_java_apps == ["a/App.java", "a/Plain.java", "a/Big.java", "a/Link.java", "a/Gone.java"]
    assert Orchestrator._bean_java_app_classes(me) == ["a/App.java"]

    def broken():
        raise RuntimeError("record broke")
    Orchestrator._bean_java_note_apps(me, broken)                          # never raises
    assert len(me._bean_java_apps) == 5


def test_each_flow_records_its_own_generated_application_class():
    edits = [Edit(EDIT_WRITE, "web/src/main/java/com/x/WebApplication.java", b"@ImportResource({\"classpath:a.xml\"})"),
             Edit(EDIT_WRITE, "web/src/main/java/com/x/WebXmlRegistrations.java", b"class R {}"),
             Edit(EDIT_WRITE, "web/src/main/resources/a.xml", b"@ImportResource"),
             Edit(EDIT_DELETE, "web/src/main/webapp/WEB-INF/web.xml")]
    assert up.generated_app_classes(SimpleNamespace(edits=edits)) == ["web/src/main/java/com/x/WebApplication.java"]
    assert cv.generated_app_class(converted_result()) == APP
    assert cv.generated_app_class(SimpleNamespace(converted=False, identity=None)) == ""


# ---------------------------------------------------------------- a whole conversion run


def _app_files(with_xml: bool = True) -> dict[str, str]:
    files = dict(GENERATED)
    if with_xml:
        files[APP] = APP_TEXT
        files[XML] = BEANS
    return files


class Fakes:
    """The package's fakes for one XML file that is moved whole: the Java class written, the XML deleted, its
    literal taken out of the application class."""

    def __init__(self, ok: bool = True):
        self.ok = ok
        self.asked = 0

    def deps(self) -> BeanJavaDeps:
        f = SimpleNamespace(path=XML, app=APP, module="myShop-boot", why="",
                            elements=[SimpleNamespace(index=1, tag="bean", names=("shopDao",), offered=True,
                                                      stay_why="")],
                            target=SimpleNamespace(java_path=JAVA))

        def ask(llm, cfg, file, sigs, *, metadata, previous=None, problems=()):
            self.asked += 1
            llm.complete([], role="beanjava", metadata=dict(metadata))
            return SimpleNamespace(status="ok", reason="", files={JAVA: "package com.acme.shop.myShop;\n"}, kept=())

        def plan(survey, accepted):
            if not accepted:
                return SimpleNamespace(edits=[], owner={}, rows=[
                    {"xml": XML, "app": APP, "state": "unchanged", "why": "", "xml_state": "kept", "java": [],
                     "beans_java": [], "beans_xml": [], "asks": 0}])
            return SimpleNamespace(
                edits=[SimpleNamespace(path=JAVA, kind="write", data=b"package com.acme.shop.myShop;\n"),
                       SimpleNamespace(path=XML, kind="delete", data=b""),
                       SimpleNamespace(path=APP, kind="write", data=APP_AFTER.encode("utf-8"))],
                owner={JAVA: XML},
                rows=[{"xml": XML, "app": APP, "state": "moved", "why": "", "xml_state": "deleted", "java": [JAVA],
                       "beans_java": ["shopDao"], "beans_xml": [], "asks": 0}])

        return BeanJavaDeps(
            survey=lambda root, apps, *, cfg, resource_roots=None: SimpleNamespace(files=[f], unresolved=0),
            signatures_for=lambda *a, **k: "", ask=ask,
            check_answer=lambda s, file, a: [] if self.ok else [SimpleNamespace(code="format", names=())],
            problems_text=lambda fs: ("format",), plan_edits=plan,
            blame=lambda files, p: SimpleNamespace(unclear=True, xml=()),
            compile_problems=lambda *a: (), counts=lambda rows: {"files": len(rows)})


def _llm():
    return SimpleNamespace(complete=lambda *a, **k: SimpleNamespace(model="m", input_tokens=10, output_tokens=5,
                                                                   served_models=[]))


def _run(cfg, base: Path, pipeline, *, files, llm: bool = False, step: bool = True, monkeypatch=None, fakes=None):
    c = cfg.model_copy(deep=True)
    c.convert.port = False
    if not llm:
        c.loop.max_llm_calls = -1
    pipeline(converted_result(), files=files)
    ws = _ws(base)
    orch = _orch(c, ws, analyzer=_generated_profile)
    if llm:
        orch.llm_client = _llm
    if not step:
        orch._bean_java = lambda report, stop_after: None                 # the run as it was before the step
    if fakes is not None:
        monkeypatch.setattr(bjs, "load_deps", fakes.deps)
    return ws, orch.run()


def _normal(obj, roots):
    text = json.dumps(obj, sort_keys=True, ensure_ascii=False)
    for r in roots:
        text = text.replace(str(r), "<root>")
    text = re.sub(r"\b[0-9a-f]{40}\b", "<sha>", text)
    text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?", "<time>", text)
    return json.loads(text)


def _run_files(ws) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(ws.run_dir):
        rel = Path(dirpath).relative_to(ws.run_dir)
        if rel.parts[:1] == ("project",):
            dirnames[:] = []
            continue
        out += [(rel / f).as_posix() for f in filenames]
    return sorted(out)


def _text(path: Path, roots) -> str:
    text = path.read_text(encoding="utf-8")
    for r in roots:
        text = text.replace(str(r), "<root>")
    text = re.sub(r"\b[0-9a-f]{7,40}\b", "<sha>", text)
    text = re.sub(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?", "<time>", text)
    return re.sub(r"\b\d+(?:\.\d+)?\s?(?:s|초|seconds?|분|min)\b", "<dur>", text)


@pytest.mark.parametrize("why", ["no-application", "switch-off"])
def test_a_no_trace_run_ends_exactly_as_the_run_without_the_step(cfg, tmp_path, pipeline, why):
    """An existing end-to-end unit run (the conversion of test_intake_convert, a passing fake build): with the step
    in the code and its gate saying "no trace", every output equals the run without the step except the one journal
    event `bean_java` (`status: none`)."""
    c = cfg.model_copy(deep=True)
    if why == "switch-off":
        c.beanjava.enabled = False
    files = _app_files(with_xml=why == "switch-off")
    ws_a, rep_a = _run(c, tmp_path / "a", pipeline, files=files, step=False)
    ws_b, rep_b = _run(c, tmp_path / "b", pipeline, files=files)
    assert rep_a.success and rep_b.success and run_exit_code(rep_a) == run_exit_code(rep_b) == 0
    assert rep_b.bean_java is None and rep_a.flags == rep_b.flags
    assert rep_a.manual_followups == rep_b.manual_followups
    [ev] = _events(ws_b, "bean_java")
    assert {k: v for k, v in ev.items() if k not in ("ts", "run_id")} == {"event": "bean_java", "status": "none",
                                                                          "reason": why}
    roots = [ws_a.run_dir, ws_b.run_dir, ws_a.root, ws_b.root]

    def report_dict(ws):
        d = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
        assert "bean_java" in d and d["bean_java"] is None
        for k in ("run_id", "started_at", "finished_at", "timings_s"):
            d.pop(k, None)
        for p in d.get("phases") or []:
            p.pop("started_at", None), p.pop("finished_at", None)
        return _normal(d, roots)

    assert json.dumps(report_dict(ws_a), sort_keys=True) == json.dumps(report_dict(ws_b), sort_keys=True)
    assert set(rep_b.timings_s) == set(rep_a.timings_s)
    names_a = [e["event"] for e in journal_events(ws_a)]
    names_b = [e["event"] for e in journal_events(ws_b) if e["event"] != "bean_java"]
    assert names_a == names_b
    assert _run_files(ws_a) == _run_files(ws_b)
    for name in [n for n in _run_files(ws_a) if n.endswith(".md")]:
        assert _text(ws_a.run_dir / name, roots) == _text(ws_b.run_dir / name, roots), name
    log = "--format=%s"
    assert ws_a._git("log", log).stdout == ws_b._git("log", log).stdout


def test_a_whole_run_applies_the_step_with_the_fakes(cfg, tmp_path, pipeline, monkeypatch):
    fakes = Fakes()
    ws, report = _run(cfg, tmp_path, pipeline, files=_app_files(), llm=True, monkeypatch=monkeypatch, fakes=fakes)
    info = report.bean_java
    assert report.success and run_exit_code(report) == 0
    assert info is not None and (info.status, info.reason, info.asks, info.builds) == ("applied", "", 1, 1)
    assert info.commit == ws.head() and bjs.FLAG_APPLIED in report.flags
    assert bjs.applied_line(info.files) in report.manual_followups
    assert bjs.applied_line(info.files) == (
        "Spring XML bean definitions were rewritten as Java configuration by the LLM (1 definition(s) in 1 "
        "class(es)); the build passed and the application was not started: start it and check these classes: "
        "ABeanConfig")
    assert not (ws.root / XML).exists() and (ws.root / JAVA).is_file()
    assert (ws.root / APP).read_text(encoding="utf-8") == APP_AFTER
    assert bjs.COMMIT_MESSAGE in ws._git("log", "--format=%s").stdout.splitlines()
    assert [e["label"] for e in _events(ws, "bean_java_build")] == ["beanjava1"]
    record = json.loads((ws.run_dir / "beanjava" / "record.json").read_text(encoding="utf-8"))
    assert record == json.loads(info.model_dump_json())
    summary = json.loads((ws.run_dir / "beanjava" / "summary.json").read_text(encoding="utf-8"))
    assert summary == {"bean_java": {"status": "applied", "reason": "", "counts": {"files": 1}}}
    [ev] = _events(ws, "bean_java")
    assert (ev["status"], ev["asks"], ev["builds"], ev["commit"]) == ("applied", 1, 1, info.commit)
    assert set(ev) <= {"event", "status", "reason", "counts", "asks", "builds", "unresolved", "seconds", "commit",
                       "ts", "run_id"}
    assert report.timings_s.get("bean_java") is not None
    assert report.llm_usage.calls >= 1 and "llm-budget-exhausted" not in report.flags
    assert report.final_build is not None and report.final_build.ok
    data = json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))
    assert data["bean_java"]["status"] == "applied"


def test_a_whole_run_whose_answer_is_rejected_imports_the_xml_as_before(cfg, tmp_path, pipeline, monkeypatch):
    fakes = Fakes(ok=False)
    ws, report = _run(cfg, tmp_path, pipeline, files=_app_files(), llm=True, monkeypatch=monkeypatch, fakes=fakes)
    info = report.bean_java
    assert (info.status, info.reason, info.asks, info.builds) == ("not-applied", "nothing-accepted", 2, 0)
    assert info.files[0]["why"] == "answer-rejected" and fakes.asked == 2
    assert report.success and bjs.FLAG_APPLIED not in report.flags
    assert not any(line.startswith("Spring XML bean definitions") for line in report.manual_followups)
    assert (ws.root / XML).is_file() and (ws.root / APP).read_text(encoding="utf-8") == APP_TEXT
    assert bjs.COMMIT_MESSAGE not in ws._git("log", "--format=%s").stdout


def test_a_run_without_an_llm_is_skipped_with_a_trace(cfg, tmp_path, pipeline):
    ws, report = _run(cfg, tmp_path, pipeline, files=_app_files())
    assert report.success and report.bean_java is not None
    assert (report.bean_java.status, report.bean_java.reason) == ("skipped", "no-llm")
    assert report.bean_java.files == [] and not any(f.startswith("bean-java") for f in report.flags)
    [ev] = _events(ws, "bean_java")
    assert (ev["status"], ev["reason"]) == ("skipped", "no-llm")


# ---------------------------------------------------------------- the record and the verdict


def _bare_orch(cfg, tmp_path, pipeline):
    c = cfg.model_copy(deep=True)
    c.convert.port = False
    pipeline(converted_result(), files=_app_files())
    ws = _ws(tmp_path)
    orch = _orch(c, ws, analyzer=_generated_profile)
    report = orch.run(stop_after=Phase.INTAKE)
    orch.report = report
    orch._verify_results = [ok_build("clean package")]
    report.flags = [f for f in report.flags if not f.startswith("stopped-after")]
    return orch, report, ws


def test_an_unconfirmed_step_is_the_one_verdict_change(cfg, tmp_path, pipeline):
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    assert orch.final_builds_passed() and orch.build_succeeded(report)
    orch._bean_java_record(report, BeanJavaOutcome(status="unconfirmed", reason="rollback-failed", head0="a" * 40,
                                                   files=[{"xml": XML, "state": "unchanged", "why": "rolled-back"}]))
    assert FLAG_BEAN_JAVA_UNCONFIRMED == bjs.FLAG_UNCONFIRMED and FLAG_BEAN_JAVA_UNCONFIRMED in report.flags
    assert not orch.final_builds_passed() and not orch.build_succeeded(report)
    assert report.manual_followups[0] == bjs.UNCONFIRMED_LINE.format(sha="a" * 12) == (
        "bean definitions as Java configuration: the tree could not be put back to commit aaaaaaaaaaaa when the step "
        "tried to take its changes back; no build confirmed the delivered tree: compare it with that commit")
    assert report.bean_java.status == "unconfirmed" and report.bean_java.commit == ""
    [ev] = _events(ws, "bean_java")
    assert (ev["status"], ev["reason"]) == ("unconfirmed", "rollback-failed")


@pytest.mark.parametrize("status, reason", [("not-applied", "build-failed"), ("skipped", "build-not-passed"),
                                            ("not-applied", "nothing-accepted")])
def test_a_step_that_did_not_apply_changes_no_verdict_flag_or_line(cfg, tmp_path, pipeline, status, reason):
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    flags, lines = list(report.flags), list(report.manual_followups)
    orch._bean_java_record(report, BeanJavaOutcome(status=status, reason=reason, commit="c" * 40))
    assert report.flags == flags and report.manual_followups == lines and orch.build_succeeded(report)
    assert report.bean_java.status == status and report.bean_java.commit == ""
    assert (ws.run_dir / "beanjava" / "record.json").is_file()


def test_the_verdict_can_never_abort_the_run(cfg, tmp_path, pipeline, monkeypatch):
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    monkeypatch.setattr(orch, "_bean_java_not_for", lambda r, s: "")
    monkeypatch.setattr(orch, "_bean_java_app_classes", lambda: [APP])
    monkeypatch.setattr(bjs, "run_bean_java", lambda o, r, a: BeanJavaOutcome(status="unconfirmed",
                                                                             reason="rollback-failed"))

    def broken(report, outcome):
        raise RuntimeError("record broke")
    monkeypatch.setattr(orch, "_bean_java_record", broken)
    orch._bean_java(report, None)
    assert orch._bean_java_unconfirmed and not orch.final_builds_passed()


def test_an_exception_in_the_gate_leaves_no_trace(cfg, tmp_path, pipeline, monkeypatch):
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)

    def broken(r, s):
        raise RuntimeError("gate broke")
    monkeypatch.setattr(orch, "_bean_java_not_for", broken)
    orch._bean_java(report, None)
    assert report.bean_java is None and not _events(ws, "bean_java")


def test_the_applied_record_sets_the_final_build_and_the_line_is_last(cfg, tmp_path, pipeline):
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    passing = ok_build("clean package")
    rows = [{"xml": XML, "app": APP, "state": "moved", "why": "", "xml_state": "deleted", "java": [JAVA],
             "beans_java": ["shopDao"], "beans_xml": [], "asks": 1}]
    line = bjs.applied_line(rows)
    report.manual_followups += [line, "a later line"]
    orch._bean_java_record(report, BeanJavaOutcome(status="applied", commit="b" * 40, asks=1, builds=1, files=rows,
                                                   results=[passing]))
    assert orch._verify_results == [passing] and report.final_build is passing
    assert report.manual_followups[-1] == line and report.manual_followups.count(line) == 1
    assert report.bean_java.commit == "b" * 40 and bjs.FLAG_APPLIED in report.flags


# ---------------------------------------------------------------- the flows' records after an applied step


def test_the_upgrade_record_drops_deleted_xml_and_moved_names_and_keeps_other_items(tmp_path):
    ws = SimpleNamespace(run_dir=tmp_path)
    items = [{"code": "XML_BEANS_KEPT", "file": "web/src/main/resources/a.xml", "what": "shopDao, view"},
             {"code": "XML_BEANS_KEPT", "file": "web/src/main/resources/b.xml",
              "what": "orderDao, view; json-view-kept: view"},
             {"code": "XML_BEANS_KEPT", "file": "web/src/main/resources/c.xml", "what": "cDao"},
             {"code": "WEB_FOLLOWUP", "file": "web/src/main/resources/a.xml", "what": "kept-as-context: a.xml"},
             {"code": "TX_MANAGERS", "file": "web/src/main/resources/b.xml", "what": "txA, txB"},
             {"code": "DATASOURCE_OPTIONS", "file": "web/src/main/resources/a.xml", "what": "maxIdle"}]
    (tmp_path / "upgrade").mkdir()
    (tmp_path / "upgrade" / "items.json").write_text(json.dumps(items), encoding="utf-8")
    info = UpgradeInfo(upgraded=True, kept_xml=["classpath:a.xml", "classpath:b.xml"],
                       xml_files=["web/src/main/resources/a.xml", "web/src/main/resources/b.xml"],
                       moved=["web/src/main/resources/a.xml"], items=items[:3], items_total=6,
                       counts={"beans_kept": 5, "context_files": 3})
    changed = up.after_bean_java(info, ws, ["web/src/main/resources/a.xml"], ["classpath:a.xml"],
                                 {"web/src/main/resources/a.xml": {"shopDao", "view"},
                                  "web/src/main/resources/b.xml": {"view"},
                                  "web/src/main/resources/c.xml": {"cDao"}})
    assert changed
    assert info.kept_xml == ["classpath:b.xml"] and info.xml_files == ["web/src/main/resources/b.xml"]
    assert info.moved == ["web/src/main/resources/a.xml"]                  # what the upgrade did stays
    full = json.loads((tmp_path / "upgrade" / "items.json").read_text(encoding="utf-8"))
    # only the beans-kept items of the deleted file and the moved names go; every other item stays, also the
    # options of the datasource whose file was deleted (the reports name the original file)
    assert full == [{"code": "XML_BEANS_KEPT", "file": "web/src/main/resources/b.xml",
                     "what": "orderDao; json-view-kept"},
                    items[3], items[4], items[5]]
    assert info.items == full[:3] and info.items_total == 4
    assert info.counts == {"beans_kept": 5, "context_files": 3}          # counts stay as recorded (11.11)
    summary = json.loads((tmp_path / "upgrade" / "summary.json").read_text(encoding="utf-8"))
    assert summary["kept_xml"] == ["classpath:b.xml"]
    assert not up.after_bean_java(UpgradeInfo(upgraded=False, kept_xml=["classpath:a.xml"]), ws, [], [], {})


def test_the_conversion_record_drops_the_removed_locations():
    info = ConversionInfo(converted=True, context_imports=["classpath:legacy-config/a.xml", "classpath:b.xml"],
                          carried={"context_files": 2})
    assert cv.after_bean_java(info, ["classpath:legacy-config/a.xml"])
    assert info.context_imports == ["classpath:b.xml"] and info.carried == {"context_files": 2}
    assert not cv.after_bean_java(info, ["classpath:legacy-config/a.xml"])


def test_the_restructure_record_and_its_line_follow_the_final_tree():
    a, b = "classpath:legacy-config/a.xml", "classpath:legacy-config/b.xml"
    res = RestructureResult(ok=True, mode="layout", xml_imports=[a, b],
                            generated_files=["boot/src/main/java/com/x/Application.java",
                                             "boot/src/main/resources/legacy-config/a.xml",
                                             "boot/src/main/resources/legacy-config/b.xml"])
    line = (f"{lf.IMPORTED_LINE_HEAD}{a}, {b}) — the contexts web.xml declared — verify bean overlaps with Spring "
            "Boot auto-configuration")
    lines = ["first", line, "last"]
    assert lf.after_bean_java([res], lines, ["boot/src/main/resources/legacy-config/a.xml"], [a])
    assert res.xml_imports == [b] and "boot/src/main/resources/legacy-config/a.xml" not in res.generated_files
    assert lines == ["first", line.replace(f"{a}, ", ""), "last"]
    assert lf.after_bean_java([res], lines, ["boot/src/main/resources/legacy-config/b.xml"], [b])
    assert res.xml_imports == [] and lines == ["first", "last"]
    assert not any("legacy-config" in x for x in lf.layout_fact_lines([res], SimpleNamespace(layout=None)))


def test_the_restructure_line_keeps_a_korean_reading_after_the_edit():
    from sbmig.report.i18n import tr_line
    a, b = "classpath:legacy-config/a.xml", "classpath:legacy-config/b.xml"
    line = f"{lf.IMPORTED_LINE_HEAD}{a}, {b}) — verify bean overlaps with Spring Boot auto-configuration"
    lines = [line]
    lf.after_bean_java([], lines, [], [a])
    before, after = tr_line("ko", line), tr_line("ko", lines[0])
    assert before != line and after != lines[0]                          # both are read by the same Korean pattern
    assert a in before and a not in after and b in after


def test_the_hand_over_line_has_its_korean_reading():
    from sbmig.report.i18n import tr_line
    line = bjs.applied_line([{"state": "moved", "java": [JAVA], "beans_java": ["shopDao"]}])
    assert tr_line("ko", line) != line and "ABeanConfig" in tr_line("ko", line)


def test_the_applied_record_corrects_every_flow(cfg, tmp_path, pipeline):
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    loc = f"classpath:{XML_REL}"
    report.conversion.context_imports = [loc]
    report.upgrade = UpgradeInfo(upgraded=True, kept_xml=[loc], xml_files=[XML])
    res = RestructureResult(ok=True, mode="layout", xml_imports=[loc], generated_files=[XML])
    orch._restructure_results = [res]
    report.manual_followups.append(f"{lf.IMPORTED_LINE_HEAD}{loc}) — verify bean overlaps")
    rows = [{"xml": XML, "app": APP, "state": "moved", "why": "", "xml_state": "deleted", "java": [JAVA],
             "beans_java": ["shopDao"], "beans_xml": [], "asks": 1}]
    orch._bean_java_record(report, BeanJavaOutcome(status="applied", commit="b" * 40, files=rows,
                                                   removed_locations=[loc], results=[ok_build("clean package")]))
    assert report.conversion.context_imports == [] and report.upgrade.kept_xml == [] and report.upgrade.xml_files == []
    assert res.xml_imports == [] and res.generated_files == []
    assert not any(x.startswith(lf.IMPORTED_LINE_HEAD) for x in report.manual_followups)
    summary = json.loads((ws.run_dir / "convert" / "summary.json").read_text(encoding="utf-8"))
    assert summary["context_imports"] == []


# ---------------------------------------------------------------- follow-ups: the packaging check, kept beans


def test_the_applied_record_hands_the_deleted_origins_to_the_packaging_check(cfg, tmp_path, pipeline, caplog):
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    rows = [{"xml": XML, "app": APP, "state": "moved", "why": "", "xml_state": "deleted", "java": [JAVA],
             "beans_java": ["shopDao"], "beans_xml": [], "asks": 1},
            {"xml": "x/root.xml", "app": APP, "state": "unchanged", "why": "nothing-offered", "xml_state": "deleted",
             "java": [], "beans_java": [], "beans_xml": [], "asks": 0}]
    with caplog.at_level("INFO"):
        orch._bean_java_record(report, BeanJavaOutcome(status="applied", commit="b" * 40, files=rows,
                                                       deleted_origins={XML: "src/a.xml", "x/root.xml": ""},
                                                       results=[ok_build("clean package")]))
    assert orch._bean_java_accounted == {"src/a.xml": [JAVA]}
    assert any("x/root.xml" in r.getMessage() for r in caplog.records)
    assert "x/root.xml" not in json.dumps(report.model_dump(mode="json")["manual_followups"])


def test_a_step_that_did_not_apply_hands_nothing_to_the_packaging_check(cfg, tmp_path, pipeline):
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    orch._bean_java_record(report, BeanJavaOutcome(status="not-applied", reason="build-failed",
                                                   deleted_origins={XML: "src/a.xml"}))
    assert orch._bean_java_accounted == {}


def test_the_pins_are_read_from_the_upgrade_items():
    items = [{"code": "DATASOURCE_KEPT", "file": "web/ctx.xml", "what": "bean-attributes: dataSource, destroy-method; "
              "placeholder-configurer-kept: dataSource"},
             {"code": "CORE_BEAN_KEPT", "file": "web/ctx.xml", "what": "other-id: myMessageSource, MessageSource"},
             {"code": "PLACEHOLDER_KEPT", "file": "web\\other.xml", "what": "legacy-class: props; local-override-set: props"},
             {"code": "TX_MANAGERS", "file": "web/tx.xml", "what": "declaration-kept: txA, txB; declarations-differ: txA"},
             {"code": "DATASOURCE_KEPT", "file": "", "what": "unreadable-file"},
             {"code": "DATASOURCE_OPTIONS", "file": "web/ctx.xml", "what": "maxIdle"},
             {"code": "XML_BEANS_KEPT", "file": "web/ctx.xml", "what": "view"},
             {"code": "CORE_BEAN_KEPT", "file": "web/ctx.xml", "what": "no-names-reason"}]
    assert up.bean_java_pinned(items) == {"web/ctx.xml": {"dataSource", "myMessageSource"}, "web/other.xml": {"props"},
                                          "web/tx.xml": {"txA", "txB"}}
    assert up.bean_java_pinned(UpgradeInfo(upgraded=True, items=items[:1])) == {"web/ctx.xml": {"dataSource"}}
    assert up.bean_java_pinned([]) == {}


def test_the_orchestrator_reads_the_full_item_list_for_the_pins(cfg, tmp_path, pipeline):
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    assert orch._bean_java_pinned() == {}                                  # not an upgraded run
    full = [{"code": "TX_MANAGERS", "file": "web/tx.xml", "what": "declaration-kept: txA, txB"}]
    report.upgrade = UpgradeInfo(upgraded=True, items=[], items_total=1)   # the record's items are capped
    (ws.run_dir / up.UPGRADE_DIR).mkdir(parents=True, exist_ok=True)
    (ws.run_dir / up.UPGRADE_DIR / up.ITEMS_FILE).write_text(json.dumps(full), encoding="utf-8")
    assert orch._bean_java_pinned() == {"web/tx.xml": {"txA", "txB"}}


def test_the_conversion_pins_its_kept_datasource_in_every_carried_context_file(cfg, tmp_path, pipeline):
    ctx = SimpleNamespace(datasource_kept={"name": "dataSource", "file": "DEV/config/ctx.xml"},
                          files=[SimpleNamespace(path="myShop-boot/src/main/resources/ctx/a.xml"),
                                 SimpleNamespace(path="myShop-boot/src/main/resources/app.properties")])
    assert cv.bean_java_pinned(SimpleNamespace(context=ctx)) == {"myShop-boot/src/main/resources/ctx/a.xml": {"dataSource"}}
    assert cv.bean_java_pinned(SimpleNamespace(context=SimpleNamespace(datasource_kept={}, files=ctx.files))) == {}
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    orch._bean_java_conv_pins = {"a.xml": {"dataSource"}}
    report.upgrade = UpgradeInfo(upgraded=True, items=[{"code": "TX_MANAGERS", "file": "a.xml", "what": "x: txA"}])
    assert orch._bean_java_pinned() == {"a.xml": {"dataSource", "txA"}}


def test_the_orchestrator_adds_the_restructure_pins(cfg, tmp_path, pipeline):
    orch, report, ws = _bare_orch(cfg, tmp_path, pipeline)
    orch._restructure_results = [RestructureResult(ok=True, mode="layout",
                                                   generated_files=["boot/src/main/resources/legacy-config/x.xml"],
                                                   conversion_facts={"jndi_beans": ["ds (legacy-config/x.xml)"]})]
    assert orch._bean_java_pinned() == {"boot/src/main/resources/legacy-config/x.xml": {"ds"}}


def test_a_copy_without_a_rename_origin_takes_the_origin_of_its_same_content_file(tmp_path):
    """The restructure copies the context XML into legacy-config/ while the as-is file moves into another module:
    the rename map pairs the moved file only, the copy takes the same origin by its bytes (bj-fixtures,
    spring-xml-beanjava: the deleted copies had no origin and the packaging check called the pages missing)."""
    from sbmig.core.workspace import Workspace
    src = tmp_path / "src" / "app"
    (src / "WebContent/WEB-INF").mkdir(parents=True)
    (src / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    (src / "WebContent/WEB-INF/ctx.xml").write_text(BEANS, encoding="utf-8")
    (src / "WebContent/WEB-INF/other.xml").write_text("<beans/>\n", encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-origins")
    ws.git_init()
    moved = ws.root / "comp/WebContent/WEB-INF"
    moved.mkdir(parents=True)
    (ws.root / "WebContent/WEB-INF/ctx.xml").rename(moved / "ctx.xml")
    (ws.root / "WebContent/WEB-INF/other.xml").rename(moved / "other.xml")
    copy = ws.root / "boot/src/main/resources/legacy-config"
    copy.mkdir(parents=True)
    (copy / "ctx.xml").write_text(BEANS, encoding="utf-8")
    (copy / "fresh.xml").write_text("<beans id='new'/>\n", encoding="utf-8")
    ws.commit("restructure")
    me = SimpleNamespace(ws=ws)
    me._final_origins = lambda: Orchestrator._final_origins(me)
    plain = me._final_origins()
    assert plain["comp/WebContent/WEB-INF/ctx.xml"] == "WebContent/WEB-INF/ctx.xml"
    assert "boot/src/main/resources/legacy-config/ctx.xml" not in plain
    got = Orchestrator._bean_java_origins(me)
    assert got["boot/src/main/resources/legacy-config/ctx.xml"] == "WebContent/WEB-INF/ctx.xml"
    assert "boot/src/main/resources/legacy-config/fresh.xml" not in got
    assert {k: v for k, v in got.items() if k in plain} == plain
    me._final_origins = lambda: None
    assert Orchestrator._bean_java_origins(me) is None


# ---------------------------------------------------------------- review "not covered": real pipeline records


@pytest.mark.parametrize("name, expected", [
    ("fw-upgrade-reactor", {"stock-web/src/main/resources/applicationContext.xml": {"queryLoader", "queryManager"},
                            "stock-web/src/main/resources/stock-dao.xml": {"stockDataSource"}}),
    ("fw-upgrade-txmanagers", {"src/main/resources/applicationContext.xml": {"transactionManager",
                                                                            "auditTransactionManager"}}),
])
def test_the_upgrade_pins_meet_the_survey_paths_on_a_real_upgrade(tmp_path, name, expected):
    """The real upgrade pipeline on an existing fixture, its record as the orchestrator keeps it (report.upgrade and
    upgrade/items.json), the orchestrator's own readers and the real survey: every pinned path is a surveyed file
    and every pinned bean of it is not offered (`kept-by-run`). A pin by a class's simple name pins nothing."""
    try:
        from sbmig.beanjava import survey
    except ImportError as e:                                   # pragma: no cover - the package is in the tree
        pytest.skip(str(e))
    from sbmig.core.config import Config
    from tests.fwupgrade.test_fixture_upgrade import upgrade
    root, res, _asis, _s = upgrade(name, tmp_path)
    run_dir = tmp_path / "run"
    (run_dir / up.UPGRADE_DIR).mkdir(parents=True)
    (run_dir / up.UPGRADE_DIR / up.ITEMS_FILE).write_text(json.dumps(up.item_dicts(res)), encoding="utf-8")
    info = up.upgrade_info(res, "c" * 40)
    me = SimpleNamespace(report=SimpleNamespace(upgrade=info), ws=SimpleNamespace(run_dir=run_dir, root=root),
                         _restructure_results=[], _bean_java_conv_pins={}, _bean_java_apps=[])
    Orchestrator._bean_java_note_apps(me, lambda: up.generated_app_classes(res))
    apps = Orchestrator._bean_java_app_classes(me)
    pins = Orchestrator._bean_java_pinned(me)
    cfg = Config.model_validate({"artifacts": {"parent": {"group_id": "com.example", "artifact_id": "base-parent",
                                                          "version": "1.0.0"}}})
    sv = survey(root, apps, cfg=cfg, pinned=pins)
    by_path = {f.path: f for f in sv.files}
    for path, names in expected.items():
        assert path in pins and path in by_path, (path, sorted(pins), sorted(by_path))
        kept = {n for e in by_path[path].elements if e.stay_why == "kept-by-run" for n in e.names}
        assert kept == names
        assert not any(e.offered for e in by_path[path].elements if set(e.names) & names)


def test_the_conversion_application_class_keeps_its_generated_shape_after_an_applied_step(tmp_path):
    """The conversion's own reader of its generated application class (`skeleton.import_resource_edit`, the line
    shape `_ANNOTATION_LINE`) still reads the class the step edited: the real package with a replay answer moves one
    of two imported files whole, the literal goes, the line keeps its shape. No reader of that class runs after
    the step in a run (the port, its only other reader, runs before); this proves the shape for any later one."""
    try:
        deps = bjs.load_deps()
    except (ImportError, AttributeError) as e:                 # pragma: no cover
        pytest.skip(str(e))
    import time

    from sbmig.core.config import Config
    from sbmig.core.workspace import Workspace
    from sbmig.fix.client import FakeLLMClient, ReplayResponder, load_replay_entries
    from sbmig.fwconvert import skeleton
    from sbmig.loop.budget import LoopBudget
    from sbmig.loop.beanjava_step import run_bean_java

    from .test_beanjava_step import REPLAY_ANSWER
    app = "shop-boot/src/main/java/com/acme/ShopApplication.java"
    dao, other = "legacy-config/applicationContext-dao.xml", "legacy-config/other.xml"
    text = skeleton._application_text("com.acme", "ShopApplication", [f"classpath:{dao}", f"classpath:{other}"])
    assert skeleton.import_resource_edit(text, [f"classpath:{dao}", f"classpath:{other}"]) == text
    src = tmp_path / "src" / "app"
    for rel, body in {"pom.xml": "<project/>\n", "shop-boot/pom.xml": "<project/>\n", app: text,
                      "shop-boot/src/main/java/com/acme/ShopDao.java":
                          "package com.acme;\n\npublic class ShopDao {\n    public ShopDao() {}\n}\n",
                      f"shop-boot/src/main/resources/{dao}": BEANS.replace("com.acme.shop.myShop.ShopDao",
                                                                           "com.acme.ShopDao"),
                      f"shop-boot/src/main/resources/{other}":
                          '<beans xmlns="http://www.springframework.org/schema/beans"/>\n'}.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-conv-shape")
    ws.git_init()
    replay = tmp_path / "replay"
    replay.mkdir()
    answer = REPLAY_ANSWER.replace("boot/src/main/java/com/acme/", "shop-boot/src/main/java/com/acme/")
    (replay / "llm-001.json").write_text(json.dumps({"replay_role": "beanjava",
                                                     "match": f"beanjava: shop-boot/src/main/resources/{dao}",
                                                     "response": answer}), encoding="utf-8")
    cfg = Config.model_validate({"artifacts": {"parent": {"group_id": "com.example", "artifact_id": "base-parent",
                                                          "version": "1.0.0"}}})
    orch = SimpleNamespace(ws=ws, cfg=cfg, budget=LoopBudget(max_llm_calls=0, max_minutes=0), clock=time.monotonic)
    orch._tidy_stop_reason = lambda: ""
    orch._bean_java_llm = lambda: FakeLLMClient(ReplayResponder(load_replay_entries(replay)))
    orch._bean_java_source_dirs = lambda: ["shop-boot/src/main/java"]
    orch._bean_java_build = lambda label: (True, [ok_build("clean package")])
    out = run_bean_java(orch, SimpleNamespace(project_name="shop"), [app], deps=deps)
    assert out.status == "applied", out.files
    assert out.removed_locations == [f"classpath:{dao}"]
    final = (ws.root / app).read_text(encoding="utf-8")
    assert f'@ImportResource({{"classpath:{other}"}})' in final
    assert skeleton.import_resource_edit(final, [f"classpath:{other}"]) == final       # the shape is read back
    assert bjs.import_literals(final) == [f"classpath:{other}"]


def test_beans_kept_stays_as_recorded_when_a_util_element_and_an_alias_move(tmp_path):
    """PM decision: a count the reader sees is exact or unchanged. The upgrade's `beans_kept` counts the `<bean>`
    declarations it did not act on, which cannot be recounted on the final files, so it stays as recorded even when
    a `util:` element, an alias and a bean moved and the file is reduced or deleted."""
    ws = SimpleNamespace(run_dir=tmp_path)
    info = UpgradeInfo(upgraded=True, kept_xml=["classpath:a.xml"], xml_files=["web/a.xml", "web/b.xml"],
                       counts={"beans_kept": 6, "context_files": 2, "beans_removed": 1}, items=[], items_total=0)
    moved = {"web/a.xml": {"shopDao", "shopDaoAlias", "codes"},          # a bean, its <alias>, a util:list
             "web/b.xml": {"orderDao"}}
    up.after_bean_java(info, ws, ["web/a.xml"], ["classpath:a.xml"], moved)
    assert info.counts == {"beans_kept": 6, "context_files": 2, "beans_removed": 1}
    summary = json.loads((tmp_path / "upgrade" / "summary.json").read_text(encoding="utf-8"))
    assert summary["counts"]["beans_kept"] == 6 and summary["xml_files"] == ["web/b.xml"]
