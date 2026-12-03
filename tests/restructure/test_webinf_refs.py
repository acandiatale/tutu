"""When anything sbmig does not rewrite points under WEB-INF, NO JSP under WEB-INF is relocated (one decision per front
module: splitting folders that used to move together breaks view prefixes and relative includes). Reasons: a string
literal of a compiled Java source, an absolute path in a JSP / tag file, a web.xml param-value, a copied library
configuration file, and a compiled literal that ends at /WEB-INF/ (a path built at run time)."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from sbmig.analyze.struts1 import java_string_literals
from sbmig.core.config import Config
from sbmig.report.i18n import tr_line
from sbmig.restructure import Restructurer
from sbmig.restructure.restructurer import KEEP_ALL, kept_top
from sbmig.restructure.webinf_refs import KeepReasons, keep_line, listed, scan, webinf_tops

from .helpers import make_ws
from .test_nonstandard_web_root import _files, _pom, _profile, ccfg  # noqa: F401  (ccfg: a pytest fixture)

FRONT = "ndirs-front/src/main/resources/META-INF/resources/WEB-INF"
SERVLET = "APP/src/com/example/ndirs/web/PageServlet.java"
VR = ('<?xml version="1.0"?>\n<beans xmlns="http://www.springframework.org/schema/beans">\n'
      '  <bean class="org.springframework.web.servlet.view.InternalResourceViewResolver">\n'
      '    <property name="prefix" value="/WEB-INF/"/>\n    <property name="suffix" value=".jsp"/>\n'
      '  </bean>\n</beans>\n')


def _servlet(body: str) -> str:
    return ("package com.example.ndirs.web;\n\npublic class PageServlet extends javax.servlet.http.HttpServlet {\n"
            + body + "\n}\n")


METHOD = _servlet('    protected void doGet(javax.servlet.http.HttpServletRequest req, '
                  'javax.servlet.http.HttpServletResponse res) throws java.io.IOException {\n'
                  '        String path = req.getServletPath();\n'
                  '        String resourcePath = "/WEB-INF/pages" + path;\n'
                  '        if (getServletContext().getResource(resourcePath) == null) { res.sendError(404); }\n'
                  '    }')
CONSTANT = _servlet('    private static final String BASE = "/WEB-INF/pages";')


def _tree(extra: dict[str, str]) -> dict[str, str]:
    files = _files()
    files["STATIC/WEB-INF/pages/home.jsp"] = "<p>home</p>\n"
    files["STATIC/WEB-INF/pages/order/list.jsp"] = "<p>list</p>\n"
    files["STATIC/WEB-INF/other/about.jsp"] = "<p>about</p>\n"
    files.update(extra)
    return files


def _run(tmp_path: Path, cfg: Config, files: dict[str, str], name: str):
    ws = make_ws(tmp_path / name, files, "ndirs")
    res = Restructurer().apply(ws, _profile(ws), cfg, mode="layout")
    assert res.ok, res.error
    return ws, res


def _keep_lines(res) -> list[str]:
    return [f for f in res.manual_followups if "keep the web paths they had" in f]


def _assert_all_kept(ws, res, n: int = 3) -> str:
    """Every JSP under WEB-INF stays at its web path; WEB-INF/jsp stays WEB-INF/jsp; one line names the reasons."""
    front = ws.root / FRONT
    for jsp in ("pages/home.jsp", "pages/order/list.jsp", "other/about.jsp", "jsp/report.jsp"):
        assert (front / jsp).is_file(), jsp
    assert not (front / "jsp/pages").exists() and not (front / "jsp/other").exists()
    assert not any("now live under /WEB-INF/jsp/" in f for f in res.manual_followups)
    lines = _keep_lines(res)
    assert len(lines) == 1 and lines[0] in res.notes, res.manual_followups
    assert lines[0].startswith(f"{n} JSP(s) under /WEB-INF/ keep the web paths they had in ndirs-front and were not "
                               "moved to /WEB-INF/jsp/: "), lines[0]
    assert any(x.startswith("front module ndirs-front:") and f", {n} kept at their web path" in x for x in res.notes)
    return lines[0]


@pytest.mark.parametrize("source", [METHOD, CONSTANT], ids=["method-body", "constant"])
def test_a_java_literal_that_ends_after_the_folder_keeps_every_jsp(tmp_path: Path, ccfg: Config, source: str) -> None:
    """`"/WEB-INF/pages" + path` in a method body and `BASE = "/WEB-INF/pages"`: nothing under WEB-INF moves, also
    the folder nothing names."""
    ws, res = _run(tmp_path, ccfg, _tree({SERVLET: source}), "lit")
    line = _assert_all_kept(ws, res)
    assert line.endswith(f": the project's own code points into `/WEB-INF/pages` (`{SERVLET}`)")


def test_a_prefix_over_several_folders_stays_with_its_views(tmp_path: Path, ccfg: Config) -> None:
    """A view prefix `/WEB-INF/` over `pages` and `views`, a literal into `pages`: the prefix written for Spring Boot
    stays `/WEB-INF/` and the views stay where it resolves them (no split between a kept and a moved folder)."""
    extra = {SERVLET: METHOD, "STATIC/WEB-INF/spring/servlet-context.xml": VR,
             "STATIC/WEB-INF/views/home.jsp": '<%@ include file="../pages/home.jsp" %>\n'}
    ws, res = _run(tmp_path, ccfg, _tree(extra), "mix")
    _assert_all_kept(ws, res, 4)
    assert (ws.root / FRONT / "views/home.jsp").is_file()
    props = "".join(p.read_text() for p in ws.root.rglob("application.properties"))
    assert "spring.mvc.view.prefix=/WEB-INF/\n" in props
    assert not any("maps to" in f for f in res.manual_followups)


def test_a_jsp_file_directly_under_web_inf_is_a_reason(tmp_path: Path, ccfg: Config) -> None:
    src = _servlet('    String main() { return "/WEB-INF/main.jsp"; }')
    ws, res = _run(tmp_path, ccfg, _tree({SERVLET: src, "STATIC/WEB-INF/main.jsp": "<p>main</p>\n"}), "main")
    line = _assert_all_kept(ws, res, 4)
    assert (ws.root / FRONT / "main.jsp").is_file()
    assert "points into `/WEB-INF/main.jsp`" in line


@pytest.mark.parametrize("root", ['"/WEB-INF/"', '"/WEB-INF"'])
def test_a_path_built_at_run_time_is_a_reason(tmp_path: Path, ccfg: Config, root: str) -> None:
    """`ROOT = "/WEB-INF/"` in one class, `+ "pages/…"` in another: the folder is chosen while the application runs,
    so nothing moves."""
    paths = "APP/src/com/example/ndirs/web/Paths.java"
    extra = {paths: f"package com.example.ndirs.web;\n\npublic final class Paths {{ static final String ROOT = {root}; }}\n",
             SERVLET: _servlet('    String p(String n) { return Paths.ROOT + "/pages/" + n + ".jsp"; }')}
    ws, res = _run(tmp_path, ccfg, _tree(extra), "rt")
    line = _assert_all_kept(ws, res)
    assert line.endswith(f": the project's code builds a path under /WEB-INF/ at run time (`{paths}`)")


def test_a_library_configuration_file_keeps_every_jsp(tmp_path: Path, ccfg: Config) -> None:
    """The v2.1z-dd SiteMesh layout: decorators.xml names /WEB-INF/decorators; now every JSP under WEB-INF stays."""
    extra = {"STATIC/WEB-INF/decorators.xml": '<decorators defaultdir="/WEB-INF/decorators"/>\n',
             "STATIC/WEB-INF/decorators/main.jsp": "<html/>\n"}
    ws, res = _run(tmp_path, ccfg, _tree(extra), "lib")
    line = _assert_all_kept(ws, res, 4)
    assert (ws.root / FRONT / "decorators/main.jsp").is_file()
    assert line.endswith(": the library configuration file `STATIC/WEB-INF/decorators.xml` names a path there")


def test_nothing_that_points_nothing_changes(tmp_path: Path, ccfg: Config) -> None:
    """A comment, a test source, /WEB-INF/jsp/…, /WEB-INF/classes/…, a folder without a JSP and a library file that
    names no JSP path: the JSPs move exactly as before."""
    src = _servlet('    // forwards to "/WEB-INF/pages/home.jsp"\n    /* "/WEB-INF/pages" */\n'
                   '    String a = "/WEB-INF/jsp/x.jsp", b = "/WEB-INF/classes/a.properties", c = "/WEB-INF/spring/x.xml";')
    extra = {SERVLET: src,
             "src/test/java/com/example/PageServletTest.java": 'class T { String p = "/WEB-INF/pages/home.jsp"; }\n',
             "STATIC/WEB-INF/decorators.xml": '<decorators defaultdir="/WEB-INF/decorators"/>\n'}
    ws, res = _run(tmp_path, ccfg, _tree(extra), "none")
    base = {**extra, SERVLET: _servlet("")}
    del base["src/test/java/com/example/PageServletTest.java"]
    _ws0, res0 = _run(tmp_path, ccfg, _tree(base), "plain")
    front = ws.root / FRONT
    assert (front / "jsp/pages/home.jsp").is_file() and not (front / "pages").exists()
    assert res.manual_followups == res0.manual_followups and res.notes == res0.notes
    assert not _keep_lines(res)


def test_a_java_file_the_build_does_not_compile_still_keeps_every_jsp(tmp_path: Path, ccfg: Config) -> None:
    """Every `.java` file outside Maven's test sources is read: a file in no source folder costs only the layout
    (the JSPs keep their place), while skipping one the build does compile would break its pages."""
    gen = "tools/old/Gen.java"
    extra = {gen: 'class Gen { String p = "/WEB-INF/pages/home.jsp"; }\n'}
    ws, res = _run(tmp_path, ccfg, _tree(extra), "gen")
    assert _assert_all_kept(ws, res).endswith(f"points into `/WEB-INF/pages` (`{gen}`)")


def test_a_source_folder_set_in_the_parent_pom_is_read(tmp_path: Path, ccfg: Config) -> None:
    """A parent pom sets `<sourceDirectory>src/java</sourceDirectory>`; the WAR module's servlet under
    `web/src/java` holds the literal: it is a reason (a reader of the module's own pom would have missed it)."""
    head = ('<?xml version="1.0" encoding="UTF-8"?>\n<project xmlns="http://maven.apache.org/POM/4.0.0">\n'
            "  <modelVersion>4.0.0</modelVersion>\n")
    parent = (head + "  <groupId>com.example</groupId><artifactId>inh</artifactId><version>1.0.0</version>\n"
              "  <packaging>pom</packaging>\n  <modules><module>web</module></modules>\n"
              "  <build><sourceDirectory>src/java</sourceDirectory></build>\n</project>\n")
    web = (head + "  <parent><groupId>com.example</groupId><artifactId>inh</artifactId><version>1.0.0</version></parent>\n"
           "  <artifactId>inh-web</artifactId><packaging>war</packaging>\n  <dependencies><dependency>"
           "<groupId>javax.servlet</groupId><artifactId>javax.servlet-api</artifactId><version>3.1.0</version>"
           "<scope>provided</scope></dependency></dependencies>\n</project>\n")
    servlet = "web/src/java/com/example/inh/PageServlet.java"
    files = {"pom.xml": parent, "web/pom.xml": web,
             servlet: ("package com.example.inh;\n\npublic class PageServlet extends javax.servlet.http.HttpServlet {\n"
                       '    static final String BASE = "/WEB-INF/pages";\n}\n'),
             "web/src/main/webapp/WEB-INF/web.xml": "<web-app/>\n",
             "web/src/main/webapp/WEB-INF/pages/home.jsp": '<%@ include file="part.jspf" %>\n',
             "web/src/main/webapp/WEB-INF/pages/part.jspf": "<p>part</p>\n",
             "web/src/main/webapp/WEB-INF/other/about.jsp": "<p>about</p>\n"}
    ws = make_ws(tmp_path / "inh", files, "inh")
    from sbmig.analyze.analyzer import analyze_project
    res = Restructurer().apply(ws, analyze_project(ws, ccfg), ccfg, mode="layout")
    assert res.ok, res.error
    front = next(p for p in ws.root.glob("*-front") if p.is_dir()) / "src/main/resources/META-INF/resources/WEB-INF"
    assert (front / "pages/home.jsp").is_file() and (front / "other/about.jsp").is_file()
    assert not (front / "jsp").exists()
    [line] = _keep_lines(res)
    assert line.endswith(f"points into `/WEB-INF/pages` (`{servlet}`)"), line


def test_an_absolute_include_in_a_jsp_keeps_every_jsp(tmp_path: Path, ccfg: Config) -> None:
    extra = {"STATIC/WEB-INF/pages/home.jsp": '<%@ include file="/WEB-INF/pages/common/header.jspf" %>\n<p>home</p>\n',
             "STATIC/WEB-INF/pages/common/header.jspf": "<h1>Header</h1>\n"}
    ws, res = _run(tmp_path, ccfg, _tree(extra), "inc")
    line = _assert_all_kept(ws, res, 4)
    assert (ws.root / FRONT / "pages/common/header.jspf").is_file()
    assert line.endswith("points into `/WEB-INF/pages` (`STATIC/WEB-INF/pages/home.jsp`)")


def test_a_web_xml_param_value_keeps_every_jsp(tmp_path: Path, ccfg: Config) -> None:
    web = ("<web-app><context-param><param-name>pageRoot</param-name><param-value>/WEB-INF/pages/</param-value>"
           "</context-param></web-app>\n")
    ws, res = _run(tmp_path, ccfg, _tree({"STATIC/WEB-INF/web.xml": web}), "wx")
    assert _assert_all_kept(ws, res).endswith("(`STATIC/WEB-INF/web.xml`)")


def test_a_web_resources_target_path_counts_as_the_folder(tmp_path: Path, ccfg: Config) -> None:
    """The JSPs come from another folder, copied to WEB-INF/pages by `<targetPath>`: the folder is judged by the
    JSPs' web paths, and the kept JSPs land at /WEB-INF/pages/… in the front jar."""
    conf = ("                <warSourceDirectory>${basedir}/STATIC</warSourceDirectory>\n"
            "                <webResources>\n                    <resource>\n"
            "                        <directory>VIEWS</directory>\n"
            "                        <targetPath>WEB-INF/pages</targetPath>\n"
            "                        <includes><include>**/*.jsp</include></includes>\n"
            "                    </resource>\n                </webResources>\n")
    files = _files()
    files["pom.xml"] = _pom(conf)
    files["VIEWS/home.jsp"] = "<p>home</p>\n"
    files["VIEWS/order/list.jsp"] = "<p>list</p>\n"
    files["STATIC/WEB-INF/other/about.jsp"] = "<p>about</p>\n"
    files[SERVLET] = METHOD
    ws, res = _run(tmp_path, ccfg, files, "wr")
    _assert_all_kept(ws, res)


def test_a_view_prefix_written_in_java_keeps_its_views(tmp_path: Path, ccfg: Config) -> None:
    """A Java view resolver is not rewritten by sbmig: its views stay instead of asking the owners to change the
    class."""
    cfgsrc = ("package com.example.ndirs.web;\n\npublic class MvcConfig {\n"
              "    public Object r() { org.springframework.web.servlet.view.InternalResourceViewResolver v = "
              "new org.springframework.web.servlet.view.InternalResourceViewResolver();\n"
              '        v.setPrefix("/WEB-INF/pages/"); v.setSuffix(".jsp"); return v; }\n}\n')
    ws, res = _run(tmp_path, ccfg, _tree({"APP/src/com/example/ndirs/web/MvcConfig.java": cfgsrc}), "vr")
    _assert_all_kept(ws, res)
    assert not any("maps to" in f and "/WEB-INF/pages/" in f for f in res.manual_followups)


# ---------------------------------------------------------------- the decision function and the line
def test_keep_all_answers_every_web_inf_path_but_jsp() -> None:
    tops = {KEEP_ALL: ""}
    assert kept_top(tops, "/WEB-INF/") == "" and kept_top(tops, "/WEB-INF") == ""
    assert kept_top(tops, "WEB-INF/views/a.jsp") == "" and kept_top(tops, "/WEB-INF/main.jsp") == ""
    assert kept_top(tops, "/WEB-INF/jsp/") is None and kept_top(tops, "/WEB-INF/jsp/a.jsp") is None
    assert kept_top(tops, "/index.jsp") is None and kept_top({}, "/WEB-INF/views/") is None


def test_the_line_reads_in_both_languages_and_counts_right() -> None:
    one = keep_line(2, "f", KeepReasons(runtime=["a/P.java"]))
    assert one.endswith("the project's code builds a path under /WEB-INF/ at run time (`a/P.java`)")
    libs = keep_line(2, "f", KeepReasons(libs=["x.xml", "y.xml"]))
    assert "the library configuration files `x.xml`, `y.xml` name a path there" in libs
    lib = keep_line(2, "f", KeepReasons(libs=["x.xml"]))
    assert "the library configuration file `x.xml` names a path there" in lib
    full = keep_line(5, "shop-front", KeepReasons(libs=["x.xml"], targets=["/WEB-INF/pages"],
                                                  files=["a", "b", "c", "d"], runtime=["r"]))
    ko = tr_line("ko", full)
    assert ko.startswith("WEB-INF 아래 JSP 5개는 shop-front 모듈에서도 원래 웹 경로에 그대로 두었고")
    assert "(`a`, `b`, `c` 외 1개)" in ko and "라이브러리 설정 파일(`x.xml`)이" in ko and "실행 중에" in ko


# ---------------------------------------------------------------- the readers
def test_webinf_tops_reads_names_and_the_run_time_shape() -> None:
    assert webinf_tops("/WEB-INF/pages", literal=True) == ({"pages"}, False)
    assert webinf_tops("/WEB-INF/pages/a.jsp", literal=True) == ({"pages"}, False)
    assert webinf_tops("WEB-INF/pages/", literal=True) == ({"pages"}, False)
    assert webinf_tops("/WEB-INF/", literal=True) == (set(), True)
    assert webinf_tops("WEB-INF/", literal=True) == (set(), True)
    assert webinf_tops("/WEB-INF", literal=True) == (set(), True)
    assert webinf_tops("xWEB-INF", literal=True) == (set(), False)
    assert webinf_tops("/WEB-INF/", literal=False) == (set(), False)
    assert webinf_tops("src/WEB-INF/pages", literal=True) == ({"pages"}, False)
    assert webinf_tops("xWEB-INF/pages", literal=True) == (set(), False)
    assert webinf_tops('<%@ include file="/WEB-INF/pages/h.jspf" %> WEB-INF/other/x', literal=False) == ({"pages"}, False)
    assert webinf_tops("/WEB-INF/../etc /WEB-INF/./x", literal=False) == (set(), False)


def test_java_string_literals_skip_comments_and_characters() -> None:
    src = ('// "a"\n/* "b" */ char c = \'"\'; String s = "x\\"y"; String t = """\n  z\n  """; String u = "end\\\\";'
           ' String v = "open')
    assert list(java_string_literals(src)) == ['x\\"y', "\n  z\n  ", "end\\\\", "open"]


def test_the_readers_are_linear_on_hostile_input(tmp_path: Path) -> None:
    hostile = [("/*" + '"' * 200_000), ('"""' + "WEB-INF/" * 100_000), ('"' + "\\" * 300_000),
               ("/WEB-INF/" + "a" * 500_000), ("WEB-INF/" * 200_000)]
    started = time.monotonic()
    for text in hostile:
        for lit in java_string_literals(text):
            webinf_tops(lit, literal=True)
        webinf_tops(text, literal=False)
    assert time.monotonic() - started < 5.0
    f = tmp_path / "Big.java"
    f.write_text('class B { String s = "/WEB-INF/pages"; }\n' + "// x\n" * 800_000, encoding="utf-8")
    refs = scan([("Big.java", f)], [], [])
    assert refs.tops == {"pages": ["Big.java"]}


def test_listed_shows_three_then_a_count() -> None:
    assert listed(["a", "b"]) == "`a`, `b`"
    assert listed(["a", "b", "c", "d", "e"]) == "`a`, `b`, `c` and 2 more"
