"""Struts 1 evidence: three families (code, wiring, build), a project = code plus wiring or build, everything else a
trace; Struts 2 is never evidence; the scan is bounded and never raises."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.analyze.struts1 import (FAMILIES, PROJECT_PREFIX, TRACES_PREFIX, detect_struts1, journal_counts,
                                   project_basis, project_followup, traces_followup)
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
                                          "`lib/struts.jar`. Struts 1 프로젝트로 보지 않아 이 검사에서는 멈추지 않았습니다.")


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


# ---------------------------------------------------------------- v2.1z-ee: a registered servlet with action mappings
DISPATCHER = ("<servlet><servlet-name>app</servlet-name><servlet-class>org.springframework.web.servlet.DispatcherServlet"
              "</servlet-class></servlet>")
WIRED_WEBXML = ("<web-app>" + DISPATCHER + "<servlet><servlet-name>action</servlet-name>"
                "<servlet-class>org.apache.struts.action.ActionServlet</servlet-class><init-param>"
                "<param-name>config</param-name><param-value>/WEB-INF/config/struts/struts-config-order.xml,"
                "/WEB-INF/config/struts/struts-config-item.xml</param-value></init-param></servlet></web-app>")


def _wired_config(n: int) -> str:
    actions = "".join(f'<action path="/a{i}" type="com.example.fw.web.ExampleAction" name="f{i}"/>' for i in range(n))
    return (f'<?xml version="1.0"?>\n<struts-config><form-beans><form-bean name="f" type="com.example.fw.web.'
            f'ExampleForm"/></form-beans><action-mappings>{actions}</action-mappings></struts-config>\n')


def _company_shape(servlet: bool = True, mappings: int = 2) -> dict[str, str | bytes]:
    """Two web.xml (one with DispatcherServlet and ActionServlet, the other only DispatcherServlet), several
    struts-config files mapping actions to a library class, no Struts class in the project."""
    return {
        "pom.xml": _pom(_dep("com.example.fw", "example-fw-web", "3.0")),
        "order-web/src/main/webapp/WEB-INF/web.xml": WIRED_WEBXML if servlet else f"<web-app>{DISPATCHER}</web-app>",
        "order-api/src/main/webapp/WEB-INF/web.xml": f"<web-app>{DISPATCHER}</web-app>",
        "order-web/src/main/webapp/WEB-INF/config/struts/struts-config-order.xml": _wired_config(mappings),
        "order-web/src/main/webapp/WEB-INF/config/struts/struts-config-item.xml": _wired_config(mappings),
        "order-web/src/main/java/com/example/order/OrderService.java":
            "package com.example.order;\npublic class OrderService {}\n",
        "order-web/src/main/webapp/order.jsp": '<%@ taglib uri="http://java.sun.com/jsp/jstl/core" prefix="c" %>',
    }


def test_a_registered_servlet_with_action_mappings_is_a_project_without_code(tmp_path):
    inv = detect_struts1(_tree(tmp_path, _company_shape()))
    s = inv.summary()
    assert inv.by_registration and s.is_project and not s.traces and s.families == ["wiring"]
    assert (s.action_classes, s.java_struts, s.jsp_struts, s.config_files, s.action_mappings) == (0, 0, 0, 2, 4)
    assert s.servlets == ["order-web/src/main/webapp/WEB-INF/web.xml: org.apache.struts.action.ActionServlet"]
    assert project_basis(s) == "registration"


def test_the_registration_line_does_not_say_the_project_code_uses_struts(tmp_path):
    s = detect_struts1(_tree(tmp_path, _company_shape())).summary()
    for policy, head in (("stop", "not converted"),
                         ("continue", "not stopped by this check (intake.struts1_policy: continue; not recommended)")):
        line = project_followup(s, policy)
        assert line == (f"Struts 1 project: {head} — web.xml registers the Struts 1 servlet and the struts-config files "
                        "it reads map 4 actions to it, though no code of the project uses Struts 1; Struts 1 is built on "
                        "javax.servlet only and has no Jakarta release, so those requests cannot work after the "
                        "migration; moving to Spring MVC is a rewrite (evidence: wiring; 0 action classes, 0 form classes, "
                        "0 of 1 JSPs with Struts tags, 4 action mappings and 2 form beans in 2 struts-config files, 0 "
                        "of 1 java files on Struts 1)")
        assert "code uses" not in line and "its own code" not in line


@pytest.mark.parametrize("servlet,mappings", [(False, 2), (True, 0)])
def test_a_registration_or_mappings_alone_stays_a_trace(tmp_path, servlet, mappings):
    s = detect_struts1(_tree(tmp_path, _company_shape(servlet, mappings))).summary()
    assert s.traces and not s.is_project and project_basis(s) == ""
    assert s.families == ["wiring"]
    assert (s.servlets != [], s.action_mappings) == (servlet, 2 * mappings)
    assert traces_followup(s).startswith(TRACES_PREFIX + " (Struts 1 evidence that does not make a Struts 1 project: "
                                                         "no code of the project uses it; evidence: wiring: ")


def test_a_registered_project_subclass_of_the_servlet_is_still_the_code_way(tmp_path):
    files = _company_shape()
    files["order-web/src/main/webapp/WEB-INF/web.xml"] = WIRED_WEBXML.replace(
        "org.apache.struts.action.ActionServlet", "com.example.order.OrderServlet")
    files["order-web/src/main/java/com/example/order/OrderServlet.java"] = (
        "package com.example.order;\nimport org.apache.struts.action.ActionServlet;\n"
        "public class OrderServlet extends ActionServlet {}\n")
    s = detect_struts1(_tree(tmp_path, files)).summary()
    assert s.is_project and s.families == ["code", "wiring"] and project_basis(s) == "code"
    assert project_followup(s).startswith(PROJECT_PREFIX + " not converted — the project's code uses Struts 1, ")


def test_a_registration_in_test_sources_only_stays_a_trace(tmp_path):
    root = _tree(tmp_path, {"pom.xml": _pom(),
                            "src/test/resources/WEB-INF/web.xml": WIRED_WEBXML,
                            "src/test/resources/struts-config.xml": _wired_config(3)})
    s = detect_struts1(root).summary()
    assert s.traces and not s.is_project and s.servlets == [] and s.action_mappings == 0 and s.test_files == 1


def test_the_struts1_webapp_fixture_keeps_its_verdict_and_line():
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "projects" / "struts1-webapp"
    s = detect_struts1(fixture).summary()
    assert s.is_project and s.families == list(FAMILIES) and project_basis(s) == "code"
    assert project_followup(s) == (
        "Struts 1 project: not converted — the project's code uses Struts 1, which is built on javax.servlet only and "
        "has no Jakarta release; moving to Spring MVC is a rewrite (evidence: code, wiring, build; 1 action classes, 1 "
        "form classes, 1 of 2 JSPs with Struts tags, 1 action mappings and 1 form beans in 1 struts-config files, 2 of "
        "2 java files on Struts 1)")


# ---------------------------------------------------------------- v2.1z-ee phase 2: the record and an oversize config
def test_the_summary_and_the_journal_name_the_basis(tmp_path):
    reg = detect_struts1(_tree(tmp_path / "r", _company_shape())).summary()
    code = detect_struts1(_tree(tmp_path / "c", {"pom.xml": _pom(_dep("struts", "struts", "1.2.9")),
                                                  "src/main/java/com/example/web/ListAction.java": ACTION})).summary()
    trace = detect_struts1(_tree(tmp_path / "t", {"lib/struts.jar": b"PK"})).summary()
    assert (reg.basis, code.basis, trace.basis) == ("registration", "code", "")
    assert [journal_counts(x)["basis"] for x in (reg, code, trace)] == ["registration", "code", ""]


BIG_CONFIG = "<struts-config>" + "<action/>" * 300_000 + "</struts-config>"     # over the 2 MB read limit


def test_a_registered_servlet_with_only_an_oversize_config_is_incomplete_not_a_trace(tmp_path):
    files = _company_shape()
    files["order-web/src/main/webapp/WEB-INF/config/struts/struts-config-order.xml"] = BIG_CONFIG
    files["order-web/src/main/webapp/WEB-INF/config/struts/struts-config-item.xml"] = _wired_config(0)
    s = detect_struts1(_tree(tmp_path, files)).summary()
    assert not s.is_project and not s.traces and s.incomplete == ["descriptors"]
    assert s.unread_files == ["order-web/src/main/webapp/WEB-INF/config/struts/struts-config-order.xml"]
    assert s.action_mappings == 0 and s.servlets


def test_an_oversize_config_without_a_registered_servlet_stays_a_trace(tmp_path):
    files = _company_shape(servlet=False)
    files["order-web/src/main/webapp/WEB-INF/config/struts/struts-config-order.xml"] = BIG_CONFIG
    s = detect_struts1(_tree(tmp_path, files)).summary()
    assert s.traces and s.incomplete == [] and s.error == ""


def test_an_oversize_config_beside_a_counted_mapping_is_still_a_project(tmp_path):
    files = _company_shape()
    files["order-web/src/main/webapp/WEB-INF/config/struts/struts-config-order.xml"] = BIG_CONFIG
    s = detect_struts1(_tree(tmp_path, files)).summary()
    assert s.is_project and s.basis == "registration" and s.incomplete == [] and s.action_mappings == 2


# ---------------------------------------------------------------- v2.1z-ee review: X1 to X5
def _reg_webxml(config: str | None = "/WEB-INF/struts-config.xml", cls: str = "org.apache.struts.action.ActionServlet",
                extra: str = "") -> str:
    param = (f"<init-param><param-name>config</param-name><param-value>{config}</param-value></init-param>"
             if config is not None else "")
    return (f"<web-app><servlet><servlet-name>action</servlet-name><servlet-class>{cls}</servlet-class>{param}{extra}"
            "</servlet></web-app>")


WI = "src/main/webapp/WEB-INF/"


def test_x1_mappings_only_in_a_file_the_servlet_does_not_read_stay_a_trace(tmp_path):
    s = detect_struts1(_tree(tmp_path, {"pom.xml": _pom(), WI + "web.xml": _reg_webxml("/WEB-INF/missing.xml"),
                                        "misc/old-struts.xml": _wired_config(2)})).summary()
    assert s.traces and not s.is_project and s.servlets
    assert (s.action_mappings, s.linked_mappings) == (2, 0)              # the sizing keeps the tree-wide count
    assert s.missing_configs == [WI + "missing.xml"]


def test_x1_a_backup_web_xml_does_not_link_the_live_config(tmp_path):
    s = detect_struts1(_tree(tmp_path, {"pom.xml": _pom(), "backup/WEB-INF/web.xml": _reg_webxml(),
                                        WI + "struts-config.xml": _wired_config(2)})).summary()
    assert s.traces and s.linked_mappings == 0 and s.missing_configs == ["backup/WEB-INF/struts-config.xml"]


def test_x1_the_linked_count_is_what_the_line_says(tmp_path):
    files = _company_shape()
    files["misc/old/struts-config-old.xml"] = _wired_config(3)            # read by no servlet: sizing only
    s = detect_struts1(_tree(tmp_path, files)).summary()
    assert s.is_project and (s.action_mappings, s.linked_mappings, s.config_files) == (7, 4, 3)
    line = project_followup(s)
    assert "the struts-config files it reads map 4 actions to it" in line
    assert "7 action mappings and 3 form beans in 3 struts-config files" in line


def test_x1_the_default_config_and_a_module_config_are_read_each_file_once(tmp_path):
    module = ("<init-param><param-name>config/admin</param-name><param-value>/WEB-INF/struts-admin.xml"
              "</param-value></init-param>")
    two = ("<web-app>" + _reg_webxml(None, extra=module)[9:-10]
           + "<servlet><servlet-class>org.apache.struts.action.ActionServlet</servlet-class><init-param><param-name>"
           "config</param-name><param-value>/WEB-INF/struts-config.xml,/WEB-INF/struts-config.xml</param-value>"
           "</init-param></servlet></web-app>")
    s = detect_struts1(_tree(tmp_path, {"pom.xml": _pom(), WI + "web.xml": two,
                                        WI + "struts-config.xml": _wired_config(2),
                                        WI + "struts-admin.xml": _wired_config(1)})).summary()
    assert s.is_project and s.linked_mappings == 3 and s.action_mappings == 3


def test_x1_a_path_that_leaves_the_project_is_not_asked(tmp_path):
    # the web root is src/main/webapp: three levels reach the project root, the fourth leaves it
    root = _tree(tmp_path, {"proj/pom.xml": _pom(), "proj/" + WI + "web.xml":
                            _reg_webxml("/../../../../out/struts-config.xml"), "out/struts-config.xml": _wired_config(3)})
    s = detect_struts1(root / "proj").summary()
    assert s.traces and s.linked_mappings == 0 and s.missing_configs == []


def test_x2_a_named_file_that_cannot_be_read_is_incomplete(tmp_path, monkeypatch):
    import builtins
    root = _tree(tmp_path, {"pom.xml": _pom(), WI + "web.xml": _reg_webxml(),
                            WI + "struts-config.xml": _wired_config(2)})
    real_open = builtins.open

    def no_config(file, *a, **k):
        if str(file).endswith("struts-config.xml"):
            raise PermissionError("denied")
        return real_open(file, *a, **k)
    monkeypatch.setattr(builtins, "open", no_config)
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("denied"))
                        if self.name == "struts-config.xml" else Path.read_bytes(self).decode("utf-8"))
    s = detect_struts1(root).summary()
    assert not s.is_project and not s.traces and s.incomplete == ["descriptors"]
    assert s.unread_files == [WI + "struts-config.xml"]


def test_x2_an_unread_file_no_registering_servlet_names_changes_nothing(tmp_path):
    files = {"pom.xml": _pom(), WI + "web.xml": _reg_webxml(), WI + "struts-config.xml": _wired_config(0),
             "old/struts-config-big.xml": BIG_CONFIG}
    s = detect_struts1(_tree(tmp_path, files)).summary()
    assert s.traces and s.incomplete == [] and s.error == ""


def test_x3_a_servlet_class_in_cdata_is_read(tmp_path):
    web = _reg_webxml(cls="<![CDATA[ org.apache.struts.action.ActionServlet ]]>")
    s = detect_struts1(_tree(tmp_path, {"pom.xml": _pom(), WI + "web.xml": web,
                                        WI + "struts-config.xml": _wired_config(2)})).summary()
    assert s.is_project and s.servlets == [WI + "web.xml: org.apache.struts.action.ActionServlet"]


@pytest.mark.parametrize("linked", ["config", "webxml", "folder"])
def test_x4_nothing_is_read_through_a_link(tmp_path, linked):
    import os
    outside = _tree(tmp_path / "o", {"WEB-INF/struts-config.xml": _wired_config(5), "WEB-INF/web.xml": _reg_webxml()})
    files = {"pom.xml": _pom()}
    if linked != "webxml":
        files[WI + "web.xml"] = _reg_webxml("/WEB-INF/conf/struts-config.xml" if linked == "folder" else
                                            "/WEB-INF/struts-config.xml")
    root = _tree(tmp_path / "p", files)
    if linked == "config":
        os.symlink(outside / "WEB-INF/struts-config.xml", root / WI / "struts-config.xml")
    elif linked == "webxml":
        (root / WI).mkdir(parents=True)
        os.symlink(outside / "WEB-INF/web.xml", root / WI / "web.xml")
        os.symlink(outside / "WEB-INF/struts-config.xml", root / WI / "struts-config.xml")
    else:
        os.symlink(outside / "WEB-INF", root / WI / "conf")
    s = detect_struts1(root).summary()
    assert not s.is_project and s.action_mappings == 0 and s.linked_mappings == 0
    assert s.servlets == ([] if linked == "webxml" else [WI + "web.xml: org.apache.struts.action.ActionServlet"])


def test_x5_an_oversize_config_with_no_servlet_and_no_mapping_stays_a_trace(tmp_path):
    s = detect_struts1(_tree(tmp_path, {"pom.xml": _pom(), WI + "struts-config.xml": BIG_CONFIG})).summary()
    assert s.traces and s.incomplete == [] and s.action_mappings == 0


def test_x5_a_code_way_project_with_an_unread_named_config_keeps_its_bytes(tmp_path):
    s = detect_struts1(_tree(tmp_path, {"pom.xml": _pom(), WI + "web.xml": _reg_webxml(),
                                        WI + "struts-config.xml": BIG_CONFIG,
                                        "src/main/java/com/example/web/ListAction.java": ACTION})).summary()
    assert s.is_project and s.basis == "code" and s.incomplete == [] and s.unread_files == []


# ---------------------------------------------------------------- v2.1z-ee review pass 2: X8 and X9
def _servlet(cls: str, config: str | None) -> str:
    param = (f"<init-param><param-name>config</param-name><param-value>{config}</param-value></init-param>"
             if config is not None else "")
    return f"<servlet><servlet-name>s</servlet-name><servlet-class>{cls}</servlet-class>{param}</servlet>"


OTHER = "com.example.web.OtherServlet"
STRUTS = "org.apache.struts.action.ActionServlet"


def test_x8_a_servlet_before_it_naming_the_same_file_does_not_unlink_it(tmp_path):
    web = "<web-app>" + _servlet(OTHER, "/WEB-INF/struts-config.xml") + _servlet(STRUTS, None) + "</web-app>"
    s = detect_struts1(_tree(tmp_path, {"pom.xml": _pom(), WI + "web.xml": web,
                                        WI + "struts-config.xml": _wired_config(2)})).summary()
    assert s.is_project and s.basis == "registration" and s.linked_mappings == 2 and s.action_mappings == 2


def test_x8_many_values_of_a_servlet_before_it_do_not_use_up_its_lookups(tmp_path):
    many = ",".join(f"/WEB-INF/other/o{i}.xml" for i in range(120))
    web = ("<web-app>" + _servlet(OTHER, many) + _servlet(OTHER, many.replace("o", "p")) + _servlet(STRUTS, None)
           + "</web-app>")
    s = detect_struts1(_tree(tmp_path, {"pom.xml": _pom(), WI + "web.xml": web,
                                        WI + "struts-config.xml": _wired_config(2)})).summary()
    assert s.is_project and s.linked_mappings == 2


def test_x9_a_servlet_without_config_reads_the_default_file(tmp_path):
    """Guard (passes before X8 too): kills the mutant that drops the default file (L2)."""
    web = "<web-app>" + _servlet(STRUTS, None) + "</web-app>"
    s = detect_struts1(_tree(tmp_path, {"pom.xml": _pom(), WI + "web.xml": web,
                                        WI + "struts-config.xml": _wired_config(2)})).summary()
    assert s.is_project and s.linked_mappings == 2 and s.missing_configs == []


def test_x9_the_files_of_a_non_registering_servlet_are_not_linked(tmp_path):
    """Guard (passes before X8 too): kills the mutant that links every servlet's files (L1)."""
    web = ("<web-app>" + _servlet(OTHER, "/WEB-INF/other.xml") + _servlet(STRUTS, "/WEB-INF/gone.xml")
           + "</web-app>")
    s = detect_struts1(_tree(tmp_path, {"pom.xml": _pom(), WI + "web.xml": web,
                                        WI + "other.xml": _wired_config(3)})).summary()
    assert s.traces and not s.is_project and s.linked_mappings == 0
    assert s.action_mappings == 3 and s.missing_configs == [WI + "gone.xml"]
