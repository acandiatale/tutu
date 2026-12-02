"""Struts 1 evidence: three families (code, wiring, build), a project = code plus wiring or build, everything else a
trace; Struts 2 is never evidence; the scan is bounded and never raises."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.analyze.struts1 import (FAMILIES, PROJECT_PREFIX, TRACES_PREFIX, detect_struts1, journal_counts,
                                   project_followup, traces_followup)
from sbmig.report.i18n import tr_line

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _pom(deps: str = "") -> str:
    return (f'<?xml version="1.0"?>\n<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>'
            f"<artifactId>app</artifactId><version>1.0</version><packaging>war</packaging>"
            f"<dependencies>{deps}</dependencies></project>\n")


def _dep(g: str, a: str, v: str) -> str:
    return f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId><version>{v}</version></dependency>"


ACTION = ("package com.example.web;\nimport org.apache.struts.action.Action;\n"
          "import org.apache.struts.action.ActionForward;\npublic class ListAction extends Action {}\n")
FORM = ("package com.example.web;\nimport org.apache.struts.action.ActionForm;\n"
        "public class ListForm extends ActionForm {}\n")
WEBXML = ("<web-app><servlet><servlet-name>action</servlet-name>"
          "<servlet-class>org.apache.struts.action.ActionServlet</servlet-class></servlet></web-app>")
CONFIG = ('<?xml version="1.0"?>\n<!DOCTYPE struts-config PUBLIC "-//Apache Software Foundation//DTD Struts '
          'Configuration 1.3//EN" "http://struts.apache.org/dtds/struts-config_1_3.dtd">\n<struts-config>'
          '<form-beans><form-bean name="f" type="a.F"/></form-beans><action-mappings>'
          '<action path="/a" type="a.A"/><action path="/b" type="a.B"><forward name="x" path="/x.jsp"/></action>'
          "<!-- <action path=\"/c\"/> --></action-mappings></struts-config>\n")
JSP = '<%@ taglib uri="http://struts.apache.org/tags-html" prefix="html" %>\n<html:form action="/a"/>\n'


def _tree(tmp_path: Path, files: dict[str, str | bytes]) -> Path:
    root = tmp_path / "p"
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8")
    return root


def test_a_struts1_war_is_a_project_with_its_size(tmp_path):
    root = _tree(tmp_path, {
        "pom.xml": _pom(_dep("org.apache.struts", "struts-core", "1.3.10")),
        "src/main/java/com/example/web/ListAction.java": ACTION,
        "src/main/java/com/example/web/ListForm.java": FORM,
        "src/main/java/com/example/web/Plain.java": "package com.example.web;\npublic class Plain {}\n",
        "src/main/webapp/WEB-INF/web.xml": WEBXML,
        "src/main/webapp/WEB-INF/struts-config.xml": CONFIG,
        "src/main/webapp/list.jsp": JSP,
        "src/main/webapp/index.jsp": "<html/>",
        "target/classes/Stale.java": ACTION,                 # build output is never evidence
    })
    inv = detect_struts1(root)
    s = inv.summary()
    assert s.is_project and not s.traces and s.families == list(FAMILIES)
    assert (s.action_classes, s.form_classes, s.java_struts, s.java_total) == (1, 1, 2, 3)
    assert (s.jsp_struts, s.jsp_total, s.config_files, s.action_mappings, s.form_beans) == (1, 2, 1, 2, 1)
    assert s.servlets == ["src/main/webapp/WEB-INF/web.xml: org.apache.struts.action.ActionServlet"]
    assert s.artifacts == ["pom.xml: org.apache.struts:struts-core:1.3.10"]
    assert s.evidence["code"] == ["src/main/java/com/example/web/ListAction.java",
                                  "src/main/java/com/example/web/ListForm.java", "src/main/webapp/list.jsp"]
    j = journal_counts(s)
    assert j["evidence_counts"] == {"code": 3, "wiring": 2, "build": 1} and len(j["examples"]) == 6


def test_code_and_build_without_wiring_is_a_project(tmp_path):
    root = _tree(tmp_path, {"pom.xml": _pom(_dep("struts", "struts", "1.2.9")),
                            "src/main/java/com/example/web/ListAction.java": ACTION})
    s = detect_struts1(root).summary()
    assert s.is_project and s.families == ["code", "build"]


def test_a_bundled_struts_jar_brings_it(tmp_path):
    root = _tree(tmp_path, {"pom.xml": _pom(), "src/main/java/com/example/web/ListAction.java": ACTION,
                            "WebContent/WEB-INF/lib/struts-1.2.9.jar": b"PK\x03\x04",
                            "WebContent/WEB-INF/lib/struts2-core-2.5.33.jar": b"PK\x03\x04"})
    s = detect_struts1(root).summary()
    assert s.is_project and s.evidence["build"] == ["WebContent/WEB-INF/lib/struts-1.2.9.jar"]


@pytest.mark.parametrize("files,families", [
    ({"pom.xml": _pom(_dep("org.apache.struts", "struts-core", "1.3.10"))}, ["build"]),          # an unused dependency
    ({"pom.xml": _pom(), "src/main/webapp/WEB-INF/struts-config.xml": CONFIG}, ["wiring"]),     # a leftover config
    ({"pom.xml": _pom(), "lib/struts.jar": b"PK"}, ["build"]),                                  # a stray jar
    ({"pom.xml": _pom(), "src/main/java/com/example/web/ListAction.java": ACTION}, ["code"]),   # nothing brings it
    ({"pom.xml": _pom(_dep("org.springframework", "spring-struts", "3.2.18.RELEASE")),
      "src/main/webapp/WEB-INF/web.xml": WEBXML}, ["wiring", "build"]),                        # no project code
])
def test_evidence_without_project_code_or_without_wiring_is_a_trace(tmp_path, files, families):
    s = detect_struts1(_tree(tmp_path, files)).summary()
    assert s.traces and not s.is_project and s.families == families


def test_struts2_is_no_evidence(tmp_path):
    root = _tree(tmp_path, {
        "pom.xml": _pom(_dep("org.apache.struts", "struts2-core", "2.5.33")),
        "src/main/java/com/example/web/LoginAction.java":
            "package com.example.web;\nimport com.opensymphony.xwork2.ActionSupport;\n"
            "import org.apache.struts2.interceptor.SessionAware;\npublic class LoginAction extends ActionSupport {}\n",
        "src/main/webapp/WEB-INF/web.xml": "<web-app><filter><filter-class>org.apache.struts2.dispatcher.filter."
                                           "StrutsPrepareAndExecuteFilter</filter-class></filter></web-app>",
        "src/main/resources/struts.xml": "<struts><package name=\"a\"><action name=\"x\"/></package></struts>",
        "src/main/webapp/login.jsp": '<%@ taglib prefix="s" uri="/struts-tags" %>\n<s:form/>',
        "src/main/webapp/old.jsp": '<%@ taglib prefix="s" uri="/WEB-INF/struts-tags.tld" %>',
    })
    s = detect_struts1(root).summary()
    assert s.families == [] and not s.is_project and not s.traces and s.action_classes == 0


def test_weblegacy_below_2_counts_and_a_major_2_does_not(tmp_path):
    a = detect_struts1(_tree(tmp_path / "a", {"pom.xml": _pom(_dep("io.github.weblegacy", "struts-core", "1.4.5"))}))
    b = detect_struts1(_tree(tmp_path / "b", {"pom.xml": _pom(_dep("io.github.weblegacy", "struts-core", "2.0.0"))}))
    assert a.summary().families == ["build"] and b.summary().families == []


def test_an_actionservlet_subclass_wires_it_and_action_bases_are_followed(tmp_path):
    root = _tree(tmp_path, {
        "pom.xml": _pom(),
        "src/main/java/com/example/web/AppServlet.java":
            "package com.example.web;\nimport org.apache.struts.action.ActionServlet;\n"
            "public class AppServlet extends ActionServlet {}\n",
        "src/main/java/com/example/web/BaseAction.java":
            "package com.example.web;\nimport org.apache.struts.actions.DispatchAction;\n"
            "public abstract class BaseAction extends DispatchAction {}\n",
        "src/main/java/com/example/web/OrderAction.java":       # no Struts import: found through its base class
            "package com.example.web;\npublic class OrderAction extends BaseAction {}\n",
        "src/main/webapp/WEB-INF/web.xml": "<web-app><servlet><servlet-class> com.example.web.AppServlet "
                                           "</servlet-class></servlet></web-app>",
    })
    s = detect_struts1(root).summary()
    assert s.is_project and s.families == ["code", "wiring"]
    assert s.servlets == ["src/main/webapp/WEB-INF/web.xml: com.example.web.AppServlet"] and s.action_classes == 2


def test_taglib_forms_of_the_struts1_era(tmp_path):
    root = _tree(tmp_path, {
        "a.jsp": '<%@ taglib uri="http://jakarta.apache.org/struts/tags-bean" prefix="bean" %>',
        "b.jsp": '<%@ taglib uri="/WEB-INF/tld/struts-logic.tld" prefix="logic" %>',
        "c.jsp": "<%@ taglib uri='/tags/struts-html' prefix='html' %>",
        "d.jspx": '<jsp:root xmlns:html="http://struts.apache.org/tags-html"/>',
        "e.jsp": '<%@ taglib uri="http://java.sun.com/jsp/jstl/core" prefix="c" %>',
    })
    s = detect_struts1(root).summary()
    assert (s.jsp_struts, s.jsp_total) == (4, 5) and s.families == ["code"]


def test_hostile_input_never_raises(tmp_path):
    bomb = ('<?xml version="1.0"?><!DOCTYPE struts-config [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;">]>'
            "<struts-config>&b;</struts-config>")
    root = _tree(tmp_path, {
        "pom.xml": "<project><not-closed>",
        "WEB-INF/struts-config.xml": bomb,
        "WEB-INF/struts-config-big.xml": "<struts-config>" + "<action/>" * 400_000 + "</struts-config>",
        "WEB-INF/web.xml": b"\xff\xfe\x00garbage<servlet-class>",
        "src/Bin.java": b"\x00\x01\x02import org.apache.struts.action.Action;\x00",
        "src/Cycle1.java": "package a;\nimport org.apache.struts.action.Action;\nclass B extends C {}\n",
        "src/Cycle2.java": "package a;\nclass C extends B {}\n",
    })
    inv = detect_struts1(root)
    s = inv.summary()
    assert s.error == "" and s.config_files == 2 and s.action_mappings == 0      # the 3 MB file is not read whole
    assert detect_struts1(tmp_path / "missing").summary().families == []


def test_the_lines_and_their_korean(tmp_path):
    root = _tree(tmp_path, {"pom.xml": _pom(_dep("org.apache.struts", "struts-core", "1.3.10")),
                            "src/main/java/com/example/web/ListAction.java": ACTION})
    s = detect_struts1(root).summary()
    line = project_followup(s)
    assert line.startswith(PROJECT_PREFIX + " not converted — ")
    ko = tr_line("ko", line)
    assert ko.startswith("Struts 1 프로젝트라 변환하지 않았습니다. Struts 1은 javax.servlet으로만 만들어져 있고")
    assert "(근거: 코드, 빌드 의존성; Action 클래스 1개, ActionForm 클래스 0개, JSP 0개 중 0개가 Struts 태그 사용" in ko
    cont = tr_line("ko", project_followup(s, "continue"))
    assert cont.startswith("Struts 1 프로젝트입니다. intake.struts1_policy: continue 설정이라 이 검사는 실행을 멈추지 않았습니다")
    t = detect_struts1(_tree(tmp_path / "t", {"lib/struts.jar": b"PK"})).summary()
    note = traces_followup(t)
    assert note.startswith(TRACES_PREFIX + " (Struts 1 evidence that does not make a Struts 1 project: no code of the "
                                           "project uses it; evidence: build: `lib/struts.jar`)")
    assert tr_line("ko", note).startswith("Struts 1 흔적이 있습니다. 프로젝트 코드는 쓰지 않습니다. 근거: 빌드 의존성: "
                                          "`lib/struts.jar`. Struts 1 프로젝트로 보지 않아 변환은 계속했습니다.")


# ---------------------------------------------------------------- a configuration by its content
def test_a_renamed_config_named_by_the_servlet_wires_it(tmp_path):
    """A framework servlet from a jar names `/WEB-INF/conf/actions.xml` (root element `struts-config`)."""
    root = _tree(tmp_path, {
        "pom.xml": _pom(_dep("com.example.fw", "fw-web", "3.0")),
        "src/main/java/x/ListAction.java": "package x;\nimport org.apache.struts.action.ActionForward;\n"
                                           "public class ListAction extends com.example.fw.FwAction {}\n",
        "src/main/webapp/WEB-INF/web.xml":
            "<web-app><servlet><servlet-name>a</servlet-name><servlet-class>com.example.fw.FwActionServlet"
            "</servlet-class><init-param><param-name>config</param-name><param-value>/WEB-INF/conf/actions.cfg, "
            "/WEB-INF/conf/more.cfg</param-value></init-param><init-param><param-name>config/admin</param-name>"
            "<param-value>/WEB-INF/conf/admin.cfg</param-value></init-param></servlet></web-app>",
        "src/main/webapp/WEB-INF/conf/actions.cfg": CONFIG,
        "src/main/webapp/WEB-INF/conf/admin.cfg": CONFIG.replace('<action path="/b"', '<action path="/c"'),
        "src/main/webapp/WEB-INF/conf/more.cfg": "<beans/>",              # named, but not a Struts configuration
    })
    s = detect_struts1(root).summary()
    assert s.is_project and s.families == ["code", "wiring"]
    assert s.evidence["wiring"] == ["src/main/webapp/WEB-INF/conf/actions.cfg", "src/main/webapp/WEB-INF/conf/admin.cfg"]
    assert (s.config_files, s.action_mappings, s.form_beans) == (2, 4, 2)


def test_any_xml_with_the_struts_config_root_counts_and_other_xml_does_not(tmp_path):
    root = _tree(tmp_path, {
        "src/main/java/x/A.java": ACTION.replace("com.example.web", "x"),
        "src/main/resources/conf/main.xml": CONFIG,
        "src/main/resources/mapper/A.xml": '<?xml version="1.0"?>\n<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper '
                                           '3.0//EN" "m.dtd">\n<mapper namespace="a"><select id="action"/></mapper>',
        "src/main/resources/beans.xml": '<beans xmlns="http://www.springframework.org/schema/beans">'
                                        '<bean id="struts-config"/></beans>',
        "src/main/webapp/WEB-INF/tiles-defs.xml": "<!-- struts-config -->\n<tiles-definitions/>",
    })
    s = detect_struts1(root).summary()
    assert s.evidence.get("wiring") == ["src/main/resources/conf/main.xml"] and s.config_files == 1


def test_a_config_outside_the_tree_is_not_read(tmp_path):
    (tmp_path / "outside.xml").write_text(CONFIG, encoding="utf-8")
    root = _tree(tmp_path, {"src/main/java/x/A.java": ACTION,
                            "src/main/webapp/WEB-INF/web.xml": "<web-app><servlet><servlet-class>a.B</servlet-class>"
                            "<init-param><param-name>config</param-name><param-value>/../../../../outside.xml"
                            "</param-value></init-param></servlet></web-app>"})
    assert detect_struts1(root).summary().families == ["code"]


# ---------------------------------------------------------------- only real code
@pytest.mark.parametrize("java", [
    "package x;\n/*\nimport org.apache.struts.action.Action;\n*/\npublic class C {}\n",
    "package x;\n// import org.apache.struts.action.Action;\npublic class C {}\n",
    'package x;\npublic class Gen {\n  String T = """\n    import org.apache.struts.action.Action;\n    """;\n}\n',
    'package x;\npublic class Gen {\n  String T = "\\nimport org.apache.struts.action.Action;";\n}\n',
    "package x;\npublic class C {}\nimport org.apache.struts.action.Action;\n",
])
def test_an_import_in_a_comment_a_literal_or_after_the_type_is_no_import(tmp_path, java):
    root = _tree(tmp_path, {"pom.xml": _pom(_dep("org.apache.struts", "struts-core", "1.3.10")),
                            "src/main/java/x/C.java": java})
    s = detect_struts1(root).summary()
    assert s.traces and s.families == ["build"] and s.java_struts == 0


def test_test_sources_are_not_code_evidence(tmp_path):
    root = _tree(tmp_path, {"pom.xml": _pom(_dep("org.apache.struts", "struts-core", "1.3.10")),
                            "src/test/java/x/LegacyActionTest.java": ACTION, "src/test/resources/a.jsp": JSP,
                            "src/test/resources/struts-config.xml": CONFIG})
    s = detect_struts1(root).summary()
    assert s.traces and s.families == ["build"] and s.test_files == 3 and s.java_total == 0 and s.config_files == 0
    note = traces_followup(s)
    assert "no code of the project uses it; only test sources do (3 files)" in note
    assert "test sources: `src/test/java/x/LegacyActionTest.java`, `src/test/resources/a.jsp` (+1)" in note
    assert "(테스트 소스 파일 3개만 씁니다)" in tr_line("ko", note)
    only = detect_struts1(_tree(tmp_path / "o", {"src/test/java/x/T.java": ACTION})).summary()
    assert only.traces and only.families == []


def test_globals_is_a_struts1_import_and_a_struts2_tld_is_not(tmp_path):
    root = _tree(tmp_path, {"src/main/java/x/A.java": "package x;\nimport org.apache.struts.Globals;\nclass A {}\n",
                            "src/main/webapp/a.jsp": '<%@ taglib prefix="sj" uri="/WEB-INF/tld/struts-jquery-tags.tld" %>'})
    s = detect_struts1(root).summary()
    assert s.families == ["code"] and s.java_struts == 1 and s.jsp_struts == 0


def test_stray_copies_handed_in_are_skipped(tmp_path):
    root = _tree(tmp_path, {"pom.xml": _pom(), "bin/pom.xml": _pom(), "bin/src/main/java/x/A.java": ACTION,
                            "bin/src/main/webapp/WEB-INF/struts-config.xml": CONFIG})
    assert detect_struts1(root).summary().is_project is True
    assert detect_struts1(root, skip_dirs=["bin"]).summary().families == []


# ---------------------------------------------------------------- linear work on crafted input
@pytest.mark.parametrize("name,text", [
    ("web.xml", "<!--" * (2 * 1024 * 1024 // 4)),
    ("web.xml", "<!-- -->" * (2 * 1024 * 1024 // 8)),
    ("web.xml", ("<servlet><param-name>config</param-name><param-value>" + "a," * 50) * 13_000),
    ("web.xml", ("<" + " " * 30) * 67_000),
    ("struts-config.xml", "<struts-config>" + "<action " * 262_000),
    ("A.java", "class A<" * 8_000),
    ("A.java", "/*" * 32_000),
    ("A.java", '"' * 64_000),
    ("A.java", ("\n" + " " * 7) * 8_000),
    ("a.jsp", "/WEB-INF/" + "a/WEB-INF/" * 6_500),
    ("a.jsp", 'uri="' * 13_000),
    ("x.xml", "<?" * 4096),
    ("x.xml", "<!DOCTYPE [" * 744),
])
def test_crafted_input_is_scanned_in_linear_time(tmp_path, name, text):
    import time
    root = _tree(tmp_path, {"src/main/webapp/WEB-INF/" + name: text})
    t0 = time.monotonic()
    detect_struts1(root)
    assert time.monotonic() - t0 < 5.0          # quadratic scans took 23 s to an hour on these inputs


# ---------------------------------------------------------------- what a path can do to the sentence
@pytest.mark.parametrize("name", ["b; wiring: c.jsp", "a`b|c.jsp", "``x``.jsp"])
def test_a_file_name_cannot_forge_structure_in_the_korean_line(tmp_path, name):
    s = detect_struts1(_tree(tmp_path, {f"src/main/webapp/{name}": JSP})).summary()
    ko = tr_line("ko", traces_followup(s))
    assert ko.startswith("Struts 1 흔적이 있습니다. 프로젝트 코드는 쓰지만 연결하거나 가져오는 것이 없습니다. 근거: 코드: ")
    assert "설정 연결" not in ko and name.split(";")[0] in ko


def test_an_eclipse_package_named_test_is_production_code(tmp_path):
    root = _tree(tmp_path, {"pom.xml": _pom(_dep("org.apache.struts", "struts-core", "1.3.10")),
                            "src/test/x/ListAction.java": ACTION, "src/test/webapp/a.jsp": JSP})
    s = detect_struts1(root).summary()
    assert s.is_project and s.test_files == 0 and s.java_struts == 1 and s.jsp_struts == 1


# ---------------------------------------------------------------- one bad path never ends the scan
LONG = "/WEB-INF/" + "a" * 300 + ".xml"


@pytest.mark.parametrize("value", [LONG + ",/WEB-INF/conf/actions.cfg",
                                   "/WEB-INF/a\x00b.xml,/WEB-INF/conf/actions.cfg",
                                   "/WEB-INF/a\nb.xml , /WEB-INF/conf/actions.cfg",
                                   "/WEB-INF/" + "b" * 5000 + "/c.xml,/WEB-INF/conf/actions.cfg"])
def test_a_bad_config_path_is_skipped_and_the_scan_goes_on(tmp_path, value):
    root = _tree(tmp_path, {
        "pom.xml": _pom(_dep("org.apache.struts", "struts-core", "1.3.10")),
        "src/main/java/x/ListAction.java": ACTION,
        "src/main/webapp/WEB-INF/web.xml": "<web-app><servlet><servlet-class>com.example.fw.FwServlet</servlet-class>"
                                           "<init-param><param-name>config</param-name><param-value>"
                                           + value
                                           + "</param-value></init-param></servlet></web-app>",
        "src/main/webapp/WEB-INF/conf/actions.cfg": CONFIG})
    s = detect_struts1(root).summary()
    assert s.is_project and s.families == ["code", "wiring", "build"] and s.incomplete == [] and s.error == ""
    assert s.action_classes == 1 and s.config_files == 1


def test_a_failing_part_marks_itself_and_keeps_the_others(tmp_path, monkeypatch):
    from sbmig.analyze import struts1 as mod

    def broken(*a, **k):
        raise RuntimeError("jsp scan broke")
    root = _tree(tmp_path, {"pom.xml": _pom(_dep("org.apache.struts", "struts-core", "1.3.10")),
                            "src/main/java/x/ListAction.java": ACTION, "src/main/webapp/a.jsp": JSP})
    monkeypatch.setattr(mod, "_TAGLIB_RE", type("R", (), {"search": staticmethod(broken)})())
    inv = detect_struts1(root)
    s = inv.summary()
    assert s.is_project and s.incomplete == ["jsp"] and "jsp scan broke" in s.error     # java and pom still decide
    assert s.java_struts == 1 and s.families == ["code", "build"]
    monkeypatch.setattr(mod, "_java_fact", broken)
    s2 = detect_struts1(_tree(tmp_path / "b", {"pom.xml": _pom(_dep("org.apache.struts", "struts-core", "1.3.10")),
                                               "src/main/java/x/A.java": ACTION})).summary()
    assert not s2.is_project and not s2.traces and s2.incomplete == ["java"] and s2.families == ["build"]
    assert s2.unread_files == ["src/main/java/x/A.java"] and "RuntimeError" in s2.error     # the journal keeps it
    note = mod.incomplete_followup(s2)
    assert note.startswith("Struts 1 check did not finish (not read: java sources (files not read: "
                           "`src/main/java/x/A.java`)): ")
    ko = tr_line("ko", note)
    assert ko.startswith("Struts 1 검사를 끝까지 하지 못했습니다(읽지 못한 부분: java 소스(읽지 못한 파일: "
                         "`src/main/java/x/A.java`)).")
    assert "RuntimeError" not in note + ko and "broke" not in note + ko


def test_no_configuration_text_is_kept(tmp_path, monkeypatch):
    """Mappings are counted when a file is read: the inventory never holds a configuration's text."""
    import tracemalloc
    files = {f"src/main/resources/c{i}.xml": "<struts-config>" + "<action path='/a'/>" * 50_000 + "</struts-config>"
             for i in range(20)}
    root = _tree(tmp_path, files)
    tracemalloc.start()
    s = detect_struts1(root).summary()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert s.config_files == 20 and s.action_mappings == 1_000_000
    assert peak < 12 * 1024 * 1024        # one file at a time (about 1 MB each); keeping all 20 needed over 20 MB
