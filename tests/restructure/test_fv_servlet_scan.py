"""v2.1z-fv part C: the generated Application registers every `@WebServlet` / `@WebFilter` / `@WebListener` class the
servlet container registered, also those outside its own package."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from sbmig.analyze.analyzer import analyze_project
from sbmig.core.config import Config
from sbmig.report.i18n import tr_line
from sbmig.restructure import Restructurer
from sbmig.restructure.servlet_scan import (
    WebClass,
    annotated_classes,
    metadata_complete,
    not_scanned_followups,
    plan_scan,
)

from .helpers import HEAD, dep, make_ws
from .test_company_layout import ccfg  # noqa: F401

POM = (HEAD + "    <groupId>com.example</groupId>\n    <artifactId>shop</artifactId>\n    <version>1.0.0</version>\n"
       "    <packaging>war</packaging>\n    <dependencies>\n"
       + dep("javax.servlet", "javax.servlet-api", "3.1.0", "provided") + "    </dependencies>\n</project>\n")


def _servlet(pkg: str, name: str, args: str) -> str:
    head = f"package {pkg};\n" if pkg else ""
    return (f"{head}@javax.servlet.annotation.WebServlet{args}\npublic class {name} extends "
            "javax.servlet.http.HttpServlet {\n}\n")


def _web_xml(cls: str, attrs: str = "") -> str:
    return (f'<web-app xmlns="http://xmlns.jcp.org/xml/ns/javaee" version="3.1"{attrs}><servlet><servlet-name>d'
            f"</servlet-name><servlet-class>{cls}</servlet-class></servlet><servlet-mapping><servlet-name>d"
            "</servlet-name><url-pattern>/d</url-pattern></servlet-mapping></web-app>")


def _run(tmp_path: Path, cfg: Config, classes: dict[str, str], web_xml: str = ""):
    files = {"pom.xml": POM}
    for fqcn, args in classes.items():
        pkg, _, name = fqcn.rpartition(".")
        files[f"src/main/java/{fqcn.replace('.', '/')}.java"] = _servlet(pkg, name, args)
    if web_xml:
        files["src/main/webapp/WEB-INF/web.xml"] = web_xml
    ws = make_ws(tmp_path, files, "scan")
    prof = analyze_project(ws, cfg)
    prof.source.base_package = "com.alpha"
    res = Restructurer().apply(ws, prof, cfg)
    assert res.ok, res.error
    return ws, res, ws.read("shop-boot/src/main/java/com/alpha/Application.java")


IN = {"com.alpha.web.A": '("/a")', "com.alpha.web.B": '("/b")'}


def test_every_class_below_the_application_keeps_the_bare_annotation(tmp_path: Path, ccfg: Config) -> None:  # noqa: F811
    _, res, app = _run(tmp_path, ccfg, IN, _web_xml("com.alpha.web.A"))
    assert "\n@SpringBootApplication\n@ServletComponentScan\npublic class Application" in app
    assert any("servlet d (com.alpha.web.A) is annotated and registered by @ServletComponentScan" in n for n in res.notes)
    assert not any("names the packages" in n for n in res.notes)


def test_packages_outside_are_named(tmp_path: Path, ccfg: Config) -> None:  # noqa: F811
    _, res, app = _run(tmp_path, ccfg, {**IN, "org.beta.C": '("/c")', "org.beta.web.D": '(urlPatterns = "/d2")'},
                       _web_xml("org.beta.web.D"))
    assert ('@ServletComponentScan(basePackages = {\n        "com.alpha",\n        "org.beta"\n})\npublic class'
            in app)
    assert any("servlet d (org.beta.web.D) is annotated and registered by @ServletComponentScan" in n for n in res.notes)
    assert not any("not registered:" in x for x in res.manual_followups)


def test_a_servlet_mapped_only_in_web_xml_becomes_a_bean(tmp_path: Path, ccfg: Config) -> None:  # noqa: F811
    """Its annotation has no URL pattern: a scan would map it to `/*`, so its package is not scanned."""
    ws, res, app = _run(tmp_path, ccfg, {**IN, "org.beta.C": '("/c")', "org.beta.web.D": '(name = "d")',
                                         "org.gamma.E": '("/e")'}, _web_xml("org.beta.web.D"))
    assert re.findall(r'^        "([\w.]+)"', app, re.M) == ["com.alpha", "org.gamma"]
    reg = ws.read("shop-boot/src/main/java/com/alpha/WebXmlRegistrations.java")
    assert "new org.beta.web.D()" in reg and '"/d"' in reg
    assert not any("org.beta.web.D) is annotated" in n for n in res.notes)
    assert [x for x in res.manual_followups if "class(es) not registered: org.beta.C —" in x]


def test_metadata_complete_registers_nothing_more(tmp_path: Path, ccfg: Config) -> None:  # noqa: F811
    ws, res, app = _run(tmp_path, ccfg, {**IN, "org.beta.D": '("/x")'},
                        _web_xml("org.beta.D", ' metadata-complete="true"'))
    assert "@ServletComponentScan\npublic class" in app
    assert "new org.beta.D()" in ws.read("shop-boot/src/main/java/com/alpha/WebXmlRegistrations.java")
    assert not any("not registered:" in x for x in res.manual_followups)


def test_a_class_in_the_default_package_is_handed_over(tmp_path: Path, ccfg: Config) -> None:  # noqa: F811
    ws, res, app = _run(tmp_path, ccfg, {**IN, "Plain": '("/p")'}, _web_xml("Plain"))
    assert "@ServletComponentScan\npublic class" in app
    assert not ws.exists("shop-boot/src/main/java/com/alpha/WebXmlRegistrations.java")
    lines = [x for x in res.manual_followups if "not registered: Plain — the default package" in x]
    assert len(lines) == 1
    assert not any("Plain) is annotated and registered" in n for n in res.notes)


@pytest.mark.parametrize("pkgs, want", [
    (["com.a.b", "com.a.b.c"], []), (["org.x"], ["com.a.b", "org.x"]), (["com.a.bc"], ["com.a.b", "com.a.bc"]),
    (["org.x", "org.x.y", "org.z"], ["com.a.b", "org.x", "org.z"]), (["com.a"], ["com.a"])])
def test_packages_never_overlap(pkgs: list[str], want: list[str]) -> None:
    plan = plan_scan("com.a.b", [WebClass(f"{p}.K", p) for p in pkgs])
    assert plan.packages == want and all(plan.covers(f"{p}.K") for p in pkgs)


def test_annotations_are_read_from_code_only(tmp_path: Path) -> None:
    src = {
        "A": 'package p;\n// @WebServlet("/x")\nclass A { String s = "@WebFilter"; }',
        "B": 'package p;\n@WebFilter(filterName = "b", initParams = @WebInitParam(name = "n", value = "v)"))\nclass B {}',
        "C": 'package p;\n@WebFilter(servletNames = {"d"})\nclass C {}', "D": "package p;\n@WebListener\nclass D {}",
        "E": "package p;\n@WebServlet(Paths.E)\nclass E {}", "F": "package p;\n@WebServlet\nclass F {}"}
    files = []
    for n, text in src.items():
        files.append(tmp_path / f"{n}.java")
        files[-1].write_text(text, encoding="utf-8")
    assert {k.fqcn: k.mapped for k in annotated_classes(files)} == {
        "p.B": False, "p.C": True, "p.D": True, "p.E": True, "p.F": False}
    assert metadata_complete('<web-app version="3.0" metadata-complete="true">')
    assert not metadata_complete('<!-- <web-app metadata-complete="true"> --><web-app>')


def test_handover_lines_read_in_korean() -> None:
    plan = plan_scan("com.a", [WebClass("K", ""), WebClass("org.x.S", "org.x"), WebClass("org.x.T", "org.x", False)])
    lines = not_scanned_followups(plan, set())
    assert len(lines) == 2 and not_scanned_followups(plan, {"K", "org.x.S"}) == []
    for line in lines:
        ko = tr_line("ko", line)
        assert ko != line and re.search("[가-힣]", ko) and "not registered" not in ko and "com.a" in ko
