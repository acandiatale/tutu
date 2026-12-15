"""A Struts 1 project is refused at intake, before any Maven call (`intake.struts1_policy: stop`: flag `struts1-project`,
exit 3, `intake.struts1_message` as the abort reason, the hand-over's first line, journal `struts1_project`, the
"Struts 1 sizing" section); `continue` reports only and runs on; evidence that is not a project is a trace
(`struts1-traces`, a note, the run goes on); a Struts 2 project is untouched; the remediation-only flow never looks."""
from __future__ import annotations

import sys
import types
from pathlib import Path

from sbmig.analyze import analyze_project
from sbmig.core.models import Phase
from sbmig.core.workspace import Workspace
from sbmig.report.handover import build_handover
from sbmig.report.markdown import render_markdown
from sbmig.report.result_line import report_exit_code, report_result_line

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_orchestrator import make_orch

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _pom(deps: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
            "  <groupId>com.example</groupId>\n  <artifactId>notice</artifactId>\n  <version>1.0</version>\n"
            "  <packaging>war</packaging>\n  <properties><maven.compiler.source>1.8</maven.compiler.source>"
            "<maven.compiler.target>1.8</maven.compiler.target></properties>\n"
            f"  <dependencies>{deps}<dependency><groupId>javax.servlet</groupId><artifactId>servlet-api</artifactId>"
            "<version>2.5</version><scope>provided</scope></dependency></dependencies>\n</project>\n")


STRUTS_DEP = ("<dependency><groupId>org.apache.struts</groupId><artifactId>struts-core</artifactId>"
              "<version>1.3.10</version></dependency>")
STRUTS2_DEP = ("<dependency><groupId>org.apache.struts</groupId><artifactId>struts2-core</artifactId>"
               "<version>2.5.33</version></dependency>")
ACTION = ("package com.example.web;\nimport org.apache.struts.action.Action;\n"
          "public class NoticeAction extends Action {}\n")
FORM = ("package com.example.web;\nimport org.apache.struts.action.ActionForm;\n"
        "public class NoticeForm extends ActionForm {}\n")
WEBXML = ('<?xml version="1.0"?><web-app version="2.5"><servlet><servlet-name>action</servlet-name>'
          "<servlet-class>org.apache.struts.action.ActionServlet</servlet-class></servlet></web-app>")
CONFIG = ('<?xml version="1.0"?>\n<struts-config><form-beans><form-bean name="n" type="com.example.web.NoticeForm"/>'
          '</form-beans><action-mappings><action path="/n" type="com.example.web.NoticeAction"/></action-mappings>'
          "</struts-config>\n")
JSP = '<%@ taglib uri="http://struts.apache.org/tags-html" prefix="html" %>\n<html:form action="/n"/>\n'
STRUTS1 = {".gitignore": "target/\n", "pom.xml": _pom(STRUTS_DEP),
           "src/main/java/com/example/web/NoticeAction.java": ACTION,
           "src/main/java/com/example/web/NoticeForm.java": FORM,
           "src/main/webapp/WEB-INF/web.xml": WEBXML, "src/main/webapp/WEB-INF/struts-config.xml": CONFIG,
           "src/main/webapp/list.jsp": JSP}
FIRST = ("Struts 1 project: not converted — the project's code uses Struts 1, which is built on javax.servlet only and "
         "has no Jakarta release; moving to Spring MVC is a rewrite (evidence: code, wiring, build; 1 action classes, "
         "1 form classes, 1 of 1 JSPs with Struts tags, 1 action mappings and 1 form beans in 1 struts-config files, "
         "2 of 2 java files on Struts 1)")
MESSAGE = "Struts 1 프로젝트는 변환할 수 없습니다. Spring MVC로 전환한 뒤 신청 부탁드립니다."


def _ws(tmp_path: Path, files: dict[str, str]) -> Workspace:
    src = tmp_path / "src" / "proj"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return Workspace.from_input(src, tmp_path / "out", run_id="t-run")


def _run(cfg, ws, **run_kw):
    calls = {"builds": 0}

    def build(w, call):
        calls["builds"] += 1
        return ok_build()
    orch = make_orch(cfg, ws, analyzer=analyze_project, build=FakeBuildRunner(ws, fn=build))
    return orch, orch.run(**run_kw), calls


def test_a_struts1_project_stops_at_intake_with_the_policy_sentence(cfg, tmp_path):
    ws = _ws(tmp_path, STRUTS1)
    assert cfg.intake.struts1_policy == "stop" and cfg.intake.struts1_message == MESSAGE
    _orch, report, calls = _run(cfg, ws)
    assert "struts1-project" in report.flags and "aborted" in report.flags and "struts1-traces" not in report.flags
    assert calls["builds"] == 0 and report.llm_usage.calls == 0
    assert report.success is False and report_exit_code(report) == 3
    line = report_result_line(report, 3)
    assert "exit=3" in line and "struts1-project" in line.split("attn=")[1]
    assert report.manual_followups[0] == FIRST and f"run aborted: {MESSAGE}" in report.manual_followups
    events = [e["event"] for e in journal_events(ws)]
    # no Maven call on the project, no analysis, no plan
    assert not {"effective_pom", "effective_depmgmt", "analyze", "plan", "build", "packaging_check"} & set(events)
    ev = next(e for e in journal_events(ws) if e["event"] == "struts1_project")
    assert ev["policy"] == "stop" and ev["families"] == ["code", "wiring", "build"]
    assert ev["evidence_counts"] == {"code": 3, "wiring": 2, "build": 1} and len(ev["examples"]) == 6
    assert ev["action_classes"] == 1 and ev["action_mappings"] == 1
    assert next(e for e in journal_events(ws) if e["event"] == "abort")["reason"] == MESSAGE
    assert report.struts1 is not None and report.struts1.is_project
    assert report.project_name == "notice"
    h = report.handover                                   # built without a profile for a refused project
    assert h is not None and h.from_here == [FIRST, f"run aborted: {MESSAGE}"]
    assert build_handover(None, None, report, cfg=cfg).from_here == h.from_here
    md = render_markdown(report, "en", cfg)
    assert "## Struts 1 sizing" in md and "Verdict: **Struts 1 project — not converted** (evidence: code, wiring, build)." in md
    assert "| action classes (extending Action) | 1 |" in md and "- **code** (3):" in md
    ko = render_markdown(report, "ko", cfg)
    assert "## Struts 1 규모" in ko and "판정: **Struts 1 프로젝트라 변환하지 않았습니다** (근거: 코드, 설정 연결, 빌드 의존성)." in ko
    assert "| Action 상속 클래스 | 1 |" in ko and "Struts 1 프로젝트라 변환하지 않았습니다. Struts 1은 javax.servlet으로만" in ko
    assert MESSAGE in ko


def test_the_company_can_change_the_sentence(cfg, tmp_path):
    cfg.intake.struts1_message = "Struts 1은 받지 않습니다."
    _orch, report, _calls = _run(cfg, _ws(tmp_path, STRUTS1))
    assert "run aborted: Struts 1은 받지 않습니다." in report.manual_followups


def test_policy_continue_reports_only_and_runs_on(cfg, tmp_path):
    cfg.intake.struts1_policy = "continue"
    ws = _ws(tmp_path, STRUTS1)
    _orch, report, calls = _run(cfg, ws)
    assert "struts1-project" in report.flags and "aborted" not in report.flags
    assert calls["builds"] >= 1 and report.final_build is not None
    assert report.manual_followups[0].startswith("Struts 1 project: not stopped by this check (intake.struts1_policy: "
                                                 "continue; not recommended) — ")
    assert next(e for e in journal_events(ws) if e["event"] == "struts1_project")["policy"] == "continue"
    md = render_markdown(report, "en", cfg)
    assert ("Verdict: **Struts 1 project** (evidence: code, wiring, build) — intake.struts1_policy is continue, so "
            "this check did not stop the run.") in md and "not converted" not in md.split("## Struts 1 sizing")[1]
    assert "the project uses Struts 1: its own code uses it" in md and "By default (intake.struts1_policy: stop)" in md
    ko = render_markdown(report, "ko", cfg)
    assert ("판정: **Struts 1 프로젝트입니다** (근거: 코드, 설정 연결, 빌드 의존성). intake.struts1_policy: continue 설정이라 "
            "이 검사는 실행을 멈추지 않았습니다.") in ko
    assert "「확인해 주세요」의 Struts 1 항목을 봐 주세요" in ko and "첫 항목" not in ko.split("플래그 `struts1-project`")[1][:400]
    assert "기본 설정(intake.struts1_policy: stop)에서는" in ko


def test_one_kind_of_evidence_is_a_trace_and_the_run_goes_on(cfg, tmp_path):
    ws = _ws(tmp_path, {".gitignore": "target/\n", "pom.xml": _pom(STRUTS_DEP),
                        "src/main/java/com/example/web/Hello.java": "package com.example.web;\npublic class Hello {}\n"})
    _orch, report, calls = _run(cfg, ws)
    assert "struts1-traces" in report.flags and "struts1-project" not in report.flags and "aborted" not in report.flags
    assert calls["builds"] >= 1
    note = next(f for f in report.manual_followups if f.startswith("Struts 1 traces (Struts 1 evidence that does not "
                                                                   "make a Struts 1 project: no code of the project "
                                                                   "uses it; evidence: build: `pom.xml: "))
    assert "check whether Struts 1 is still used" in note
    ev = [e for e in journal_events(ws) if e["event"] == "struts1_traces"]
    assert len(ev) == 1 and ev[0]["families"] == ["build"] and "policy" not in ev[0]
    md = render_markdown(report, "en", cfg)
    section = md.split("## Struts 1 sizing")[1].split("\n## ")[0]
    assert "**Struts 1 traces only** (evidence: build)" in section and "rewrite" not in section
    ko = render_markdown(report, "ko", cfg).split("## Struts 1 규모")[1].split("\n## ")[0]
    assert "아래는 찾은 Struts 1 근거입니다." in ko and "새로 만들어야" not in ko and "작업량" not in ko


def test_a_struts2_project_is_not_touched(cfg, tmp_path):
    ws = _ws(tmp_path, {
        ".gitignore": "target/\n", "pom.xml": _pom(STRUTS2_DEP),
        "src/main/java/com/example/web/LoginAction.java":
            "package com.example.web;\nimport com.opensymphony.xwork2.ActionSupport;\n"
            "public class LoginAction extends ActionSupport {}\n",
        "src/main/resources/struts.xml": "<struts/>",
        "src/main/webapp/login.jsp": '<%@ taglib prefix="s" uri="/struts-tags" %>'})
    _orch, report, _calls = _run(cfg, ws)
    assert not {"struts1-project", "struts1-traces"} & set(report.flags) and report.struts1 is None
    assert not [e for e in journal_events(ws) if e["event"] in ("struts1_project", "struts1_traces")]
    assert "## Struts 1 sizing" not in render_markdown(report, "en", cfg)


def test_the_remediation_flow_does_not_look(cfg, tmp_path):
    ws = _ws(tmp_path, STRUTS1)
    orch = make_orch(cfg, ws, analyzer=analyze_project)
    with orch._run_guard(False, flow="remediation") as report:
        orch._step_intake(report, None, edits=False)
    assert "struts1-project" not in report.flags and report.struts1 is None


def test_mode_convert_is_refused_before_the_tree_is_replaced(cfg, tmp_path, monkeypatch):
    calls: list[str] = []
    mod = types.ModuleType("sbmig.fwconvert.pipeline")
    mod.has_convertible = lambda *a, **k: calls.append("has") or True          # type: ignore[attr-defined]
    mod.convert_project = lambda *a, **k: calls.append("convert")              # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sbmig.fwconvert.pipeline", mod)
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = ["example-fw-core"]
    c.framework.mode = "convert"
    ws = _ws(tmp_path, STRUTS1)
    _orch, report, run_calls = _run(c, ws, framework_mode="convert")
    assert "struts1-project" in report.flags and report_exit_code(report) == 3
    assert calls == [] and run_calls["builds"] == 0 and report.conversion is None
    assert ws.exists("src/main/java/com/example/web/NoticeAction.java")


def test_a_stray_ide_copy_is_not_the_project(cfg, tmp_path):
    ws = _ws(tmp_path, {".gitignore": "target/\n", "pom.xml": _pom(""),
                        "src/main/java/com/example/web/Hello.java": "package com.example.web;\npublic class Hello {}\n",
                        "bin/pom.xml": _pom(""), "bin/src/main/java/com/example/web/NoticeAction.java": ACTION,
                        "bin/src/main/webapp/WEB-INF/struts-config.xml": CONFIG})
    _orch, report, calls = _run(cfg, ws, stop_after=None)
    assert not {"struts1-project", "struts1-traces"} & set(report.flags) and report.struts1 is None
    assert "stray-pom-ignored" in report.flags and calls["builds"] >= 1          # the intake still reports the copy
    assert [e["poms"] for e in journal_events(ws) if e["event"] == "stray_pom_ignored"] == [["bin/pom.xml"]]


ADF_FILES = {"DEV/model/Emp.xml": '<Entity xmlns="http://xmlns.oracle.com/bc4j" Name="Emp" DBObjectName="EMP"/>',
             "DEV/model/EmpImpl.java": "package model;\nimport oracle.jbo.server.EntityImpl;\npublic class EmpImpl {}\n"}


def test_an_adf_project_that_also_uses_struts1_is_refused_as_adf_and_names_both(cfg, tmp_path):
    ws = _ws(tmp_path, {**STRUTS1, **ADF_FILES})
    _orch, report, calls = _run(cfg, ws)
    assert {"adf-project", "struts1-project", "aborted"} <= set(report.flags) and report_exit_code(report) == 3
    assert calls["builds"] == 0
    assert report.manual_followups[0].startswith("ADF project (Oracle JDeveloper / ADF): conversion is not possible")
    assert report.manual_followups[1].startswith("Struts 1 project: not converted")
    aborts = [e["reason"] for e in journal_events(ws) if e["event"] == "abort"]
    assert aborts == ["ADF project — conversion is not possible (ADF 프로젝트라 변환이 불가능합니다; intake.adf_policy: stop)"]
    events = [e["event"] for e in journal_events(ws)]
    assert events.index("struts1_project") < events.index("adf_project") and "effective_pom" not in events
    assert [f for f in report.handover.from_here][:2] == report.manual_followups[:2]
    ko = render_markdown(report, "ko", cfg)
    assert "## ADF 규모" in ko and "## Struts 1 규모" in ko
    assert ko.index("ADF 프로젝트라 변환이 불가능합니다(근거") < ko.index("Struts 1 프로젝트라 변환하지 않았습니다.")


def test_an_adf_project_with_adf_policy_continue_is_refused_as_struts1(cfg, tmp_path):
    cfg.intake.adf_policy = "continue"
    _orch, report, _calls = _run(cfg, _ws(tmp_path, {**STRUTS1, **ADF_FILES}))
    assert "adf-project" not in report.flags and f"run aborted: {MESSAGE}" in report.manual_followups


def test_a_refused_build_tool_keeps_its_sentence_and_struts1_is_named(cfg, tmp_path):
    files = {k: v for k, v in STRUTS1.items() if k != "pom.xml"}
    ws = _ws(tmp_path, {**files, "build.xml": '<project name="notice" default="war"><target name="war"/></project>'})
    _orch, report, _calls = _run(cfg, ws)
    assert {"struts1-project", "unsupported-build-tool:ant", "aborted"} <= set(report.flags)
    assert [e["reason"] for e in journal_events(ws) if e["event"] == "abort"] == ["Maven 변환 후 신청 부탁드립니다."]
    assert report.manual_followups[0].startswith("Struts 1 project: not converted")
    assert "## Struts 1 규모" in render_markdown(report, "ko", cfg)
    ws2 = _ws(tmp_path / "g", {**files, "build.gradle": "apply plugin: 'war'\n"})
    _o2, report2, _c2 = _run(cfg, ws2)
    assert {"struts1-project", "unsupported-build-tool:gradle"} <= set(report2.flags)
    assert MESSAGE not in " ".join(report2.manual_followups)


def test_ant_with_the_pom_synthesis_switched_on_is_refused_as_struts1_before_the_pom_is_written(cfg, tmp_path):
    cfg.intake.ant_to_maven = True
    files = {k: v for k, v in STRUTS1.items() if k != "pom.xml"}
    files["WebContent/WEB-INF/lib/struts-1.2.9.jar"] = "PK"
    ws = _ws(tmp_path, {**files, "build.xml": '<project name="notice" default="war"><target name="war"/></project>'})
    _orch, report, _calls = _run(cfg, ws)
    assert "struts1-project" in report.flags and f"run aborted: {MESSAGE}" in report.manual_followups
    assert not ws.exists("pom.xml") and "pom-synthesized" not in report.flags


def test_a_refused_tree_without_a_root_pom_is_named_as_the_intake_would(cfg, tmp_path):
    files = {f"DEV/{k}": v for k, v in STRUTS1.items() if k not in (".gitignore", "pom.xml")}
    files["DEV/pom.xml"] = _pom(STRUTS_DEP).replace("<artifactId>notice</artifactId>", "<artifactId>dev-web</artifactId>")
    files["APP/pom.xml"] = (f'<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>'
                            "<artifactId>app-agg</artifactId><version>1</version><packaging>pom</packaging>"
                            "<modules><module>../DEV</module></modules></project>")
    _orch, report, _calls = _run(cfg, _ws(tmp_path, files))
    assert "struts1-project" in report.flags and report.project_name == "dev-web-aggregator"
    assert render_markdown(report, "ko", cfg).startswith("# 마이그레이션 보고서 — dev-web-aggregator\n")


def test_adf_stop_with_struts1_continue_says_what_the_setting_did(cfg, tmp_path):
    cfg.intake.struts1_policy = "continue"
    _orch, report, _calls = _run(cfg, _ws(tmp_path, {**STRUTS1, **ADF_FILES}))
    assert {"adf-project", "struts1-project", "aborted"} <= set(report.flags)        # ADF stopped it at analysis
    ko = render_markdown(report, "ko", cfg)
    assert "이 검사는 실행을 멈추지 않았습니다" in ko and "변환을 계속했습니다" not in ko.split("## Struts 1 규모")[1].split("\n## ")[0]


def test_a_pipe_in_a_file_name_is_shown_as_it_is_in_the_korean_item(cfg, tmp_path):
    ws = _ws(tmp_path, {".gitignore": "target/\n", "pom.xml": _pom(""),
                        "src/main/java/com/example/web/Hello.java": "package com.example.web;\npublic class Hello {}\n",
                        "src/main/webapp/a`b|c.jsp": JSP})
    _orch, report, _calls = _run(cfg, ws, stop_after=Phase.INTAKE)
    ko = render_markdown(report, "ko", cfg)
    item = next(x for x in ko.splitlines() if "Struts 1 흔적이 있습니다" in x)
    assert "``src/main/webapp/a`b|c.jsp``" in item and "\\|" not in item


def test_an_unfinished_check_tells_the_requester_the_part_and_file_not_the_exception(cfg, tmp_path, monkeypatch):
    import re

    import sbmig.analyze.struts1 as mod
    orig = mod._java_fact

    def broken(path, rel):
        if path.name.startswith("Bad"):
            raise PermissionError(13, "Permission denied", str(path))
        return orig(path, rel)
    monkeypatch.setattr(mod, "_java_fact", broken)
    ws = _ws(tmp_path, {".gitignore": "target/\n", "pom.xml": _pom(STRUTS_DEP),
                        "src/main/java/com/example/web/BadAction.java": ACTION,
                        "src/main/java/com/example/web/Hello.java": "package com.example.web;\npublic class Hello {}\n"})
    _orch, report, _calls = _run(cfg, ws, stop_after=Phase.INTAKE)
    assert "struts1-check-incomplete" in report.flags and "struts1-traces" not in report.flags
    ev = next(e for e in journal_events(ws) if e["event"] == "struts1_check_incomplete")
    assert "PermissionError" in ev["error"] and ev["incomplete"] == ["java"]                 # the journal keeps it
    for text in (render_markdown(report, "ko", cfg), render_markdown(report, "en", cfg)):
        assert "Errno" not in text and "PermissionError" not in text
        # the English report names the run folder in its file list; what the Struts 1 check writes never does
        struts = [x for x in text.splitlines() if "Struts 1" in x or "BadAction" in x]
        assert struts and not any(str(tmp_path) in x or re.search(r"`/(?:Users|private|var|tmp)/", x) for x in struts)
        assert "src/main/java/com/example/web/BadAction.java" in text
        assert "no code of the project uses it" not in text and "프로젝트 코드가 쓰지 않거나" not in text
    ko = render_markdown(report, "ko", cfg)
    assert "**읽지 못한 부분**: java 소스. 파일: `src/main/java/com/example/web/BadAction.java`" in ko
    assert "이 검사는 Struts 1 여부를 판정하지 않았고" in ko


# ---------------------------------------------------------------- v2.1z-ee: a registered servlet with action mappings
WIRED_WEBXML = ('<?xml version="1.0"?><web-app version="2.5"><servlet><servlet-name>app</servlet-name><servlet-class>'
                "org.springframework.web.servlet.DispatcherServlet</servlet-class></servlet><servlet><servlet-name>action"
                "</servlet-name><servlet-class>org.apache.struts.action.ActionServlet</servlet-class><init-param>"
                "<param-name>config</param-name><param-value>/WEB-INF/conf/struts-config-a.xml,/WEB-INF/conf/"
                "struts-config-b.xml</param-value></init-param></servlet></web-app>")
LIB_CONFIG = ('<?xml version="1.0"?>\n<struts-config><action-mappings><action path="/{p}" '
              'type="com.example.fw.web.ExampleAction"/></action-mappings></struts-config>\n')
WIRED = {".gitignore": "target/\n", "pom.xml": _pom(""),
         "web/src/main/webapp/WEB-INF/web.xml": WIRED_WEBXML,
         "api/src/main/webapp/WEB-INF/web.xml": '<?xml version="1.0"?><web-app version="2.5"><servlet><servlet-name>'
                                                "api</servlet-name><servlet-class>org.springframework.web.servlet."
                                                "DispatcherServlet</servlet-class></servlet></web-app>",
         "web/src/main/webapp/WEB-INF/conf/struts-config-a.xml": LIB_CONFIG.format(p="a"),
         "web/src/main/webapp/WEB-INF/conf/struts-config-b.xml": LIB_CONFIG.format(p="b"),
         "web/src/main/java/com/example/web/Plain.java": "package com.example.web;\npublic class Plain {}\n"}
REG_HELP = ("the project runs Struts 1: web.xml registers the Struts 1 servlet and the struts-config files it reads map "
            "actions to it, though no code of the project uses Struts 1;")


def test_a_registered_servlet_project_is_refused_and_says_why_in_both_languages(cfg, tmp_path):
    ws = _ws(tmp_path, WIRED)
    _orch, report, calls = _run(cfg, ws)
    assert {"struts1-project", "aborted"} <= set(report.flags) and report_exit_code(report) == 3
    assert calls["builds"] == 0 and report.struts1.basis == "registration"
    assert next(e for e in journal_events(ws) if e["event"] == "struts1_project")["basis"] == "registration"
    assert report.manual_followups[0].startswith("Struts 1 project: not converted — web.xml registers the Struts 1 "
                                                 "servlet and the struts-config files it reads map 2 actions to it, though no "
                                                 "code of the project uses Struts 1;")
    md = render_markdown(report, "en", cfg)
    assert ("Verdict: **Struts 1 project — not converted** (web.xml registers "
            "`org.apache.struts.action.ActionServlet`, 2 action mappings; no code of the project uses Struts 1).") in md
    assert REG_HELP in md and "its own code uses it" not in md
    ko = render_markdown(report, "ko", cfg)
    assert ("판정: **Struts 1 프로젝트라 변환하지 않았습니다** (web.xml이 등록한 서블릿 "
            "`org.apache.struts.action.ActionServlet`, action 매핑 2개. 프로젝트 코드는 Struts 1을 쓰지 않습니다).") in ko
    assert "Struts 1로 동작하는 프로젝트입니다. 프로젝트 코드는 Struts 1을 쓰지 않지만" in ko
    assert "프로젝트 코드가 Struts 1을 쓰고" not in ko and "though no code" not in ko


def test_a_registered_servlet_project_under_continue_gets_the_continue_verdict(cfg, tmp_path):
    cfg.intake.struts1_policy = "continue"
    _orch, report, _calls = _run(cfg, _ws(tmp_path, WIRED))
    md = render_markdown(report, "en", cfg)
    assert ("Verdict: **Struts 1 project** (web.xml registers `org.apache.struts.action.ActionServlet`, 2 action "
            "mappings; no code of the project uses Struts 1) — intake.struts1_policy is continue, so this check did "
            "not stop the run.") in md
    assert "intake.struts1_policy: continue 설정이라 이 검사는 실행을 멈추지 않았습니다." in render_markdown(report, "ko", cfg)


def test_the_code_way_keeps_its_flag_text_and_records_its_basis(cfg, tmp_path):
    ws = _ws(tmp_path, STRUTS1)
    _orch, report, _calls = _run(cfg, ws)
    assert report.struts1.basis == "code"
    assert next(e for e in journal_events(ws) if e["event"] == "struts1_project")["basis"] == "code"
    md = render_markdown(report, "en", cfg)
    assert "the project uses Struts 1: its own code uses it" in md and REG_HELP not in md


def test_an_old_record_without_basis_still_loads():
    from sbmig.analyze.struts1 import project_basis
    from sbmig.core.models import Struts1Summary
    old = Struts1Summary.model_validate({"is_project": True, "families": ["code", "wiring"]})
    assert old.basis == "" and project_basis(old) == "code"


def test_x2_a_named_config_missing_from_the_tree_is_a_trace_that_names_it(cfg, tmp_path):
    files = dict(WIRED)
    files["web/src/main/webapp/WEB-INF/web.xml"] = WIRED_WEBXML.replace("/WEB-INF/conf/struts-config-a.xml,"
                                                                        "/WEB-INF/conf/struts-config-b.xml",
                                                                        "/WEB-INF/conf/struts-config-gone.xml")
    _orch, report, _calls = _run(cfg, _ws(tmp_path, files))
    assert "struts1-traces" in report.flags and "struts1-project" not in report.flags
    assert report.struts1.missing_configs == ["web/src/main/webapp/WEB-INF/conf/struts-config-gone.xml"]
    md = render_markdown(report, "en", cfg)
    assert ("Configuration files the registered Struts 1 servlet names that are not in the tree: "
            "`web/src/main/webapp/WEB-INF/conf/struts-config-gone.xml`") in md
    assert ("등록한 Struts 1 서블릿이 가리키지만 트리에 없는 설정 파일: "
            "`web/src/main/webapp/WEB-INF/conf/struts-config-gone.xml`") in render_markdown(report, "ko", cfg)
