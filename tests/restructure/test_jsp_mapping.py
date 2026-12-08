"""A project servlet that web.xml maps to *.jsp / *.jspx keeps that mapping under the embedded Tomcat: Spring Boot 4
registers its own JSP servlet for those patterns, not replaceable, and drops the conflict Tomcat returns; a generated
TomcatContextCustomizer marks that servlet replaceable, as a plain Tomcat's global web.xml does."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from sbmig.core.config import Config
from sbmig.report.i18n import tr_line
from sbmig.restructure import Restructurer

from .helpers import make_ws
from .test_web_xml_registrations import JETTY, _files, _profile, ccfg  # noqa: F401  (ccfg: a pytest fixture)

CLS = "legacy-boot/src/main/java/com/acme/JspServletMappingForProject.java"
PREVIEW = ("<servlet><servlet-name>preview</servlet-name><servlet-class>com.acme.web.FrontServlet</servlet-class>"
           "</servlet>\n<servlet-mapping><servlet-name>preview</servlet-name><url-pattern>*.jsp</url-pattern>"
           "</servlet-mapping>\n")


def _with_jsp_servlet(extra_pom: str = "", extra: dict[str, str] | None = None) -> dict[str, str]:
    files = _files()
    web = files["src/main/webapp/WEB-INF/web.xml"]
    # the *.do servlet of the base tree becomes the *.jsp one
    files["src/main/webapp/WEB-INF/web.xml"] = web.replace("<url-pattern>*.do</url-pattern>",
                                                          "<url-pattern>*.jsp</url-pattern>")
    if extra_pom:
        files["pom.xml"] = files["pom.xml"].replace("    </dependencies>", extra_pom + "    </dependencies>", 1)
    files.update(extra or {})
    return files


def _run(tmp_path: Path, ccfg: Config, files: dict[str, str], name: str):
    ws = make_ws(tmp_path, files, name)
    res = Restructurer(commit=False).apply(ws, _profile(ws), ccfg, mode="layout")
    assert res.ok, res.error
    return ws, res


def test_the_class_lets_the_project_servlet_take_the_pattern(tmp_path: Path, ccfg: Config) -> None:
    ws, res = _run(tmp_path, ccfg, _with_jsp_servlet(), "jspmap")
    text = (ws.root / CLS).read_text()
    assert "package com.acme;" in text
    assert '@ConditionalOnClass(name = "org.springframework.boot.tomcat.TomcatContextCustomizer")' in text
    assert "@Configuration(proxyBeanMethods = false)\n@ConditionalOnClass" in text
    assert 'Container jsp = context.findChild("jsp");' in text and "wrapper.setOverridable(true);" in text
    # the bean method's name must differ from the class's own bean name, or the context refuses to start
    bean = re.search(r"public TomcatContextCustomizer (\w+)\(\)", text).group(1)
    assert bean != "jspServletMappingForProject"
    reg = next(ws.root.rglob("WebXmlRegistrations.java")).read_text()
    assert '"*.jsp"' in reg and "setOverridable" not in reg
    line = ("web.xml maps the servlet `front` to `*.jsp`; Spring Boot's embedded Tomcat holds that pattern for its own "
            "JSP servlet and would silently ignore the project's mapping: sbmig added `com.acme.JspServletMappingForProject` "
            "so that the project's servlet answers `*.jsp` as on Tomcat (the embedded JSP engine then compiles no page "
            "reached through that pattern, forwards included, as on the as-is server)")
    assert line in res.manual_followups, res.manual_followups
    assert any(n.startswith(f"{CLS} lets the web.xml servlet(s) front take *.jsp") for n in res.notes)
    assert tr_line("ko", line).startswith("web.xml이 프로젝트 서블릿(`front`)을 `*.jsp` 패턴에 매핑합니다.")
    from sbmig.restructure.tomcat_safeguards import JSP_MAPPING_BEAN, digest
    assert [(r["kind"], r["path"], r["bean"]) for r in res.safeguards] == [("jsp-mapping", CLS, JSP_MAPPING_BEAN)]
    assert res.safeguards[0]["sha256"] == digest((ws.root / CLS).read_bytes())


def test_no_such_mapping_no_class(tmp_path: Path, ccfg: Config) -> None:
    """The base tree (a servlet on *.do): nothing is written, no line."""
    ws, res = _run(tmp_path, ccfg, _files(), "jspmap-none")
    assert not list(ws.root.rglob("*JspServletMappingForProject.java"))
    assert not any("to `*.jsp`" in f for f in res.manual_followups)


@pytest.mark.parametrize("pattern", ["*.jspx"])
def test_jspx_counts_too(tmp_path: Path, ccfg: Config, pattern: str) -> None:
    files = _with_jsp_servlet()
    files["src/main/webapp/WEB-INF/web.xml"] = files["src/main/webapp/WEB-INF/web.xml"].replace("*.jsp", pattern)
    ws, res = _run(tmp_path, ccfg, files, "jspmap-x")
    assert (ws.root / CLS).is_file()
    assert any(f.startswith(f"web.xml maps the servlet `front` to `{pattern}`;") for f in res.manual_followups)


def test_another_server_gets_a_line_and_no_class(tmp_path: Path, ccfg: Config) -> None:
    ws, res = _run(tmp_path, ccfg, _with_jsp_servlet(JETTY), "jspmap-jetty")
    assert not (ws.root / CLS).exists()
    [line] = [f for f in res.manual_followups if f.startswith("web.xml maps the servlet `front` to `*.jsp`")]
    assert "(the embedded server is not Tomcat): under java -jar the project's mapping is ignored" in line
    assert "내장 서버가 Tomcat이 아닙니다" in tr_line("ko", line)


def test_another_boot_major_gets_a_line_and_no_class(tmp_path: Path, ccfg: Config) -> None:
    ccfg.target.spring_boot_version = "3.5.0"
    ws, res = _run(tmp_path, ccfg, _with_jsp_servlet(), "jspmap-boot3")
    assert not (ws.root / CLS).exists()
    assert any("(the result is not on Spring Boot 4)" in f for f in res.manual_followups)


def test_a_project_class_is_never_written_over(tmp_path: Path, ccfg: Config) -> None:
    own = "package com.acme;\n\npublic class JspServletMappingForProject { int a; }\n"
    ws, _res = _run(tmp_path, ccfg, _with_jsp_servlet(extra={"src/main/java/com/acme/JspServletMappingForProject.java": own}),
                   "jspmap-taken")
    found = [p for p in ws.root.rglob("JspServletMappingForProject.java")]
    assert len(found) == 1 and found[0].read_text() == own
    assert (ws.root / "legacy-boot/src/main/java/com/acme/SbmigJspServletMappingForProject.java").is_file()


def test_two_servlets_and_two_patterns_read_in_the_plural() -> None:
    from sbmig.restructure.restructurer import jsp_mapping_followup
    two = jsp_mapping_followup(["preview", "raw"], ["*.jsp", "*.jspx"], "com.acme.JspServletMappingForProject")
    assert "holds those patterns for its own JSP servlet" in two
    assert "so that the project's servlets answer `*.jsp`, `*.jspx` as on Tomcat" in two
    assert "reached through those patterns, forwards included" in two and "that pattern" not in two
    one = jsp_mapping_followup(["preview"], ["*.jsp"], "com.acme.JspServletMappingForProject")
    assert "holds that pattern" in one and "the project's servlet answers `*.jsp`" in one
    none = jsp_mapping_followup(["preview", "raw"], ["*.jsp"], "", "the embedded server is not Tomcat")
    assert "to let the project's servlets take that pattern from" in none
    for line in (two, one, none):
        assert tr_line("ko", line).startswith("web.xml이 프로젝트 서블릿(")
