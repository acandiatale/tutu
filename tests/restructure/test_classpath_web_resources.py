"""A war plugin `<webResource>` whose targetPath is WEB-INF/classes COPIED a folder into the WAR's classes. When the
restructure drops the war plugin, the module that keeps the folder does the same with one `copy-resources`
execution per unfiltered webResource of the pom's own build (`process-resources` for a folder of the source tree,
`prepare-package` for a folder inside the build directory): `<build><resources>` is never written, nothing that
exists in the pom is moved, and web content is decided as if the classes-bound webResources were not there.
Filtered and profile webResources, and paths that cannot be resolved, are named in a hand-over line. A context
location that web.xml declares and the tree does not hold: copied from the project file the as-is artifact
listing names, imported as written when the result can have it (a pattern, a classpath file), flagged
(`legacy-context-not-found`) only when it is a web-root file nobody can provide."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sbmig.analyze.analyzer import analyze_project
from sbmig.analyze.packaged import declared_entry, load_asis_listing
from sbmig.core.config import Config
from sbmig.report.i18n import tr_line
from sbmig.restructure import Restructurer
from sbmig.restructure.pom_editor import PomEditor
from sbmig.restructure.web_resources import classes_sub, classpath_web_resources

from .helpers import HEAD, all_, dep, make_ws, t, xml

BACK = "shop-back"
FLAG = "legacy-context-not-found"
BEANS = ('<?xml version="1.0" encoding="UTF-8"?>\n<beans xmlns="http://www.springframework.org/schema/beans">\n'
         '{body}</beans>\n')
WEB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="http://java.sun.com/xml/ns/javaee" version="3.0">
    <context-param><param-name>contextConfigLocation</param-name>
        <param-value>/WEB-INF/classes/applicationContext.xml</param-value></context-param>
    <listener><listener-class>org.springframework.web.context.ContextLoaderListener</listener-class></listener>
    <servlet><servlet-name>action</servlet-name>
        <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class>
        <init-param><param-name>contextConfigLocation</param-name>
            <param-value>/WEB-INF/config/action-servlet.xml</param-value></init-param>
    </servlet>
    <servlet-mapping><servlet-name>action</servlet-name><url-pattern>*.do</url-pattern></servlet-mapping>
</web-app>
"""
WEB_RESOURCES = """                    <webResources>
                        <webResource>
                            <directory>src</directory>
                            <targetPath>WEB-INF/classes</targetPath>
                            <excludes><exclude>applicationContext.xml</exclude></excludes>
                        </webResource>
                        <webResource>
                            <directory>${project.build.directory}</directory>
                            <targetPath>WEB-INF/classes</targetPath>
                            <includes><include>applicationContext.xml</include></includes>
                        </webResource>
                    </webResources>
"""
ANTRUN = """            <plugin>
                <artifactId>maven-antrun-plugin</artifactId>
                <version>3.1.0</version>
                <executions>
                    <execution>
                        <id>pick-context</id><phase>prepare-package</phase><goals><goal>run</goal></goals>
                        <configuration><target>
                            <copy file="${project.basedir}/src/applicationContextWeb.xml"
                                  tofile="${project.build.directory}/applicationContext.xml"/>
                        </target></configuration>
                    </execution>
                </executions>
            </plugin>
"""


def pom(web_resources: str = WEB_RESOURCES, *, resources: str = "", props: str = "") -> str:
    return (HEAD + "    <groupId>com.acme</groupId>\n    <artifactId>shop</artifactId>\n    <version>1.0</version>\n"
            "    <packaging>war</packaging>\n    <properties>\n"
            "        <maven.compiler.source>1.8</maven.compiler.source>\n"
            "        <maven.compiler.target>1.8</maven.compiler.target>\n" + props + "    </properties>\n"
            "    <dependencies>\n" + dep("org.springframework", "spring-webmvc", "5.3.31")
            + dep("javax.servlet", "javax.servlet-api", "4.0.1", "provided") + "    </dependencies>\n"
            "    <build>\n        <sourceDirectory>src</sourceDirectory>\n" + resources
            + "        <plugins>\n            <plugin>\n                <artifactId>maven-war-plugin</artifactId>\n"
            "                <version>3.4.0</version>\n                <configuration>\n"
            "                    <warSourceDirectory>WebContent</warSourceDirectory>\n" + web_resources
            + "                </configuration>\n            </plugin>\n" + ANTRUN
            + "        </plugins>\n    </build>\n</project>\n")


def files(**over: str | None) -> dict[str, str]:
    out: dict[str, str | None] = {
        "pom.xml": pom(),
        "src/com/acme/shop/web/HomeController.java": (
            "package com.acme.shop.web;\n\nimport org.springframework.stereotype.Controller;\n\n"
            "@Controller\npublic class HomeController {\n}\n"),
        "src/applicationContextWeb.xml": BEANS.format(body='    <bean id="web" class="java.lang.Object"/>\n'),
        "src/applicationContextExt.xml": BEANS.format(body='    <bean id="ext" class="java.lang.Object"/>\n'),
        "src/config/shop.properties": "shop.name=Shop\n",
        "WebContent/WEB-INF/web.xml": WEB_XML,
        "WebContent/WEB-INF/config/action-servlet.xml": BEANS.format(
            body='    <bean id="views" class="java.lang.Object"/>\n'),
        "WebContent/index.jsp": "<p>home</p>\n",
    }
    out.update(over)
    return {k: v for k, v in out.items() if v is not None}


def listing(entries: list[dict]) -> dict:
    return {"artifacts": ["target/shop.war"], "entries": entries}


def ctx_entry(source: str = "src/applicationContextWeb.xml", **kw) -> dict:
    e = {"kind": "resource", "path": "applicationContext.xml", "artifact": "shop.war", "module": "",
         "size": 1, "sha256": "x", "source": source}
    e.update(kw)
    return e


@pytest.fixture()
def ccfg(cfg: Config) -> Config:
    L = cfg.layout
    L.module_dir, L.boot_module, L.comp_module, L.front_module = "", "{name}-boot", "{name}-back", "{name}-front"
    L.boot_as_is = "in-place"
    L.comp_artifact_suffix = "-back"
    return cfg


def run(tmp_path: Path, cfg: Config, name: str, tree: dict[str, str], asis: dict | None = None):
    ws = make_ws(tmp_path, tree, name)
    if asis is not None:
        (ws.run_dir / "logs").mkdir(parents=True, exist_ok=True)
        (ws.run_dir / "logs" / "asis-artifacts.json").write_text(json.dumps(asis), encoding="utf-8")
    prof = analyze_project(ws, cfg)
    res = Restructurer(commit=False).apply(ws, prof, cfg, mode="layout")
    assert res.ok, res.error
    return ws, res


def plugin_ids(x) -> list[str]:
    return [t(p, "artifactId") or "" for p in all_(x, "build/plugins/plugin")]


# ------------------------------------------------------------------------------------------------ pure helpers
def test_classes_sub_reads_only_targets_below_web_inf_classes() -> None:
    assert classes_sub("WEB-INF/classes") == "" and classes_sub("/WEB-INF/classes/") == ""
    assert classes_sub("WEB-INF/classes/conf") == "conf" and classes_sub("WEB-INF\\classes\\a") == "a"
    assert classes_sub("WEB-INF") is None and classes_sub("static") is None and classes_sub("") is None
    assert classes_sub("WEB-INF/classesX") is None


def test_classpath_web_resources_resolves_build_dir_properties_and_literal_target() -> None:
    conf = ("<webResources>"
            "<resource><directory>${cfg.dir}</directory><targetPath>WEB-INF/classes/conf</targetPath>"
            "<filtering>true</filtering></resource>"
            "<resource><directory>${project.build.directory}/gen</directory><targetPath>WEB-INF/classes</targetPath>"
            "</resource>"
            "<resource><directory>target/extra</directory><targetPath>WEB-INF/classes</targetPath></resource>"
            "<resource><directory>${missing}/x</directory><targetPath>WEB-INF/classes</targetPath></resource>"
            "<resource><directory>/abs/dir</directory><targetPath>WEB-INF/classes</targetPath></resource>"
            "<resource><directory>pages</directory><targetPath>static</targetPath></resource>"
            "</webResources>")
    text = (HEAD + "<artifactId>a</artifactId><properties><cfg.dir>${base.conf}</cfg.dir></properties><build>"
            "<plugins><plugin><artifactId>maven-war-plugin</artifactId><configuration>" + conf
            + "</configuration></plugin></plugins></build></project>")
    items = classpath_web_resources(PomEditor.from_string(text), {"base.conf": "conf"})
    got = [(i.raw, i.directory, i.in_build, i.target, bool(i.why)) for i in items]
    assert got == [("${cfg.dir}", "conf", False, "conf", False),
                   ("${project.build.directory}/gen", "gen", True, "", False),
                   ("target/extra", "extra", True, "", False),
                   ("${missing}/x", "", False, "", True),
                   ("/abs/dir", "", False, "", True)]
    assert items[0].filtering == "true"
    assert "not resolved" in items[3].why and "absolute" in items[4].why


# ------------------------------------------------------------------------------------------------- webResources
def executions(x) -> list[tuple[str, str, str, list[str], list[str], str]]:
    """(id, phase, directory, includes, excludes, outputDirectory) of the resources plugin's copy executions."""
    out = []
    for pl in all_(x, "build/plugins/plugin"):
        if t(pl, "artifactId") != "maven-resources-plugin":
            continue
        for ex in all_(pl, "executions/execution"):
            r = all_(ex, "configuration/resources/resource")[0]
            out.append((t(ex, "id"), t(ex, "phase"), t(r, "directory"), [e.text for e in all_(r, "includes/include")],
                        [e.text for e in all_(r, "excludes/exclude")], t(ex, "configuration/outputDirectory")))
    return out


def test_classes_web_resources_are_copied_by_the_back_module(tmp_path: Path, ccfg: Config) -> None:
    ws, res = run(tmp_path, ccfg, "cw", files())
    x = xml(ws.root / BACK / "pom.xml")
    assert all_(x, "build/resources") == []                       # never written by this change
    ids = plugin_ids(x)
    assert "maven-war-plugin" not in ids
    # the copy of the build-made file runs after the step that makes it: same phase, later in the pom
    assert ids[-1] == "maven-resources-plugin" and ids.index("maven-antrun-plugin") < len(ids) - 1
    assert t(all_(x, "build/plugins/plugin")[-1], "version") is None
    out = "${project.build.outputDirectory}"
    assert executions(x) == [
        ("web-resources-to-classes", "process-resources", "src", [], ["applicationContext.xml", "**/*.java"], out),
        ("web-resources-to-classes-2", "prepare-package", "${project.build.directory}", ["applicationContext.xml"],
         [], out)]
    for f in ("src/applicationContextWeb.xml", "src/config/shop.properties"):
        assert (ws.root / BACK / f).is_file(), f
    line = ("maven-war-plugin webResources of `pom.xml` that went to WEB-INF/classes are copied into the classes of "
            "`shop-back` by the build now: `src` (copy-resources at process-resources; excludes "
            "`applicationContext.xml`; Java sources excluded `**/*.java`); `${project.build.directory}` "
            "(copy-resources at prepare-package; includes `applicationContext.xml`)")
    assert line in res.manual_followups
    ko = tr_line("ko", line)
    assert ko.startswith("`pom.xml`의 maven-war-plugin webResources가 WEB-INF/classes에 복사하던 폴더는 이제 `shop-back`")
    assert "`src`(process-resources 단계에서 복사, 제외 `applicationContext.xml`, Java 소스 제외 `**/*.java`)" in ko


@pytest.mark.parametrize(("folder", "sources", "want"), [
    ("src", ["src"], True), ("src", ["src/main/java"], True), ("src/main/java", ["src/main/java"], True),
    ("conf", ["src", "src/main/java"], False), ("src/conf", ["src/main/java"], False), ("srcx", ["src"], False)])
def test_holds_sources(folder: str, sources: list[str], want: bool) -> None:
    from sbmig.restructure.web_resources import holds_sources
    assert holds_sources(folder, sources) is want


WR_ONE = ("                    <webResources>\n                        <webResource>\n"
          "                            <directory>{d}</directory>\n"
          "                            <targetPath>{tp}</targetPath>\n{extra}"
          "                        </webResource>\n                    </webResources>\n")


def wr_one(d: str, tp: str = "WEB-INF/classes", extra: str = "") -> str:
    return WR_ONE.format(d=d, tp=tp, extra=extra)


def test_a_folder_without_sources_keeps_its_includes_and_excludes(tmp_path: Path, ccfg: Config) -> None:
    w = wr_one("conf", "WEB-INF/classes/props", "                            <excludes><exclude>local.xml</exclude>"
               "</excludes>\n")
    ws, res = run(tmp_path, ccfg, "cw-nosrc", files(**{"pom.xml": pom(w), "conf/app.xml": "<a/>\n"}))
    x = xml(ws.root / BACK / "pom.xml")
    assert executions(x) == [("web-resources-to-classes", "process-resources", "conf", [], ["local.xml"],
                              "${project.build.outputDirectory}/props")]
    assert ("maven-war-plugin webResources of `pom.xml` that went to WEB-INF/classes are copied into the classes of "
            "`shop-back` by the build now: `conf` (copy-resources at process-resources; into `props`; excludes "
            "`local.xml`)") in res.manual_followups


def test_an_existing_resources_section_and_plugin_stay_as_they_are(tmp_path: Path, ccfg: Config) -> None:
    resources = ("        <resources>\n            <resource>\n                <directory>src</directory>\n"
                 "                <includes><include>**/*.xml</include></includes>\n            </resource>\n"
                 "        </resources>\n")
    rp = ("            <plugin>\n                <artifactId>maven-resources-plugin</artifactId>\n"
          "                <version>3.3.1</version>\n            </plugin>\n")
    p = pom(resources=resources).replace("        <plugins>\n", "        <plugins>\n" + rp, 1)
    ws, res = run(tmp_path, ccfg, "cw-keep", files(**{"pom.xml": p}))
    x = xml(ws.root / BACK / "pom.xml")
    [r] = all_(x, "build/resources/resource")
    assert t(r, "directory") == "src" and [e.text for e in all_(r, "includes/include")] == ["**/*.xml"]
    ids = plugin_ids(x)
    assert ids.index("maven-resources-plugin") < ids.index("maven-antrun-plugin")        # not moved
    assert t(all_(x, "build/plugins/plugin")[ids.index("maven-resources-plugin")], "version") == "3.3.1"
    # the source-tree folder is copied from the entry where it stands; the build-made file cannot be (it would
    # be copied before the antrun step makes it)
    assert [e[:3] for e in executions(x)] == [("web-resources-to-classes", "process-resources", "src")]
    line = next(f for f in res.manual_followups if f.startswith("maven-war-plugin webResource `${project"))
    assert "is not its last plugin, so a copy at prepare-package could run before the step that makes the file" in line
    assert "마지막 플러그인이 아니라서" in tr_line("ko", line)


def test_filtered_and_profile_web_resources_are_named_not_translated(tmp_path: Path, ccfg: Config) -> None:
    w = wr_one("conf", extra="                            <filtering>true</filtering>\n")
    prof = ("    <profiles><profile><id>prod</id><build><plugins><plugin><artifactId>maven-war-plugin</artifactId>"
            "<configuration><webResources><webResource><directory>conf-prod</directory>"
            "<targetPath>WEB-INF/classes</targetPath></webResource></webResources></configuration></plugin>"
            "</plugins></build></profile></profiles>\n")
    p = pom(w).replace("</project>", prof + "</project>")
    ws, res = run(tmp_path, ccfg, "cw-filt", files(**{"pom.xml": p, "conf/app.properties": "db.url=${db.url}\n",
                                                      "conf-prod/db.properties": "a=b\n"}))
    assert executions(xml(ws.root / BACK / "pom.xml")) == []
    lines = [f for f in res.manual_followups if f.startswith("maven-war-plugin webResource ")]
    assert any("`conf` of `pom.xml` (targetPath `WEB-INF/classes`) was not carried to `shop-back`: the war plugin "
               "filtered it" in f for f in lines)
    assert any("`conf-prod` of `pom.xml` (targetPath `WEB-INF/classes`) was not carried to `shop-back`: it is "
               "declared inside the profile `prod`" in f for f in lines)
    for f in lines:
        assert tr_line("ko", f) != f


def test_a_path_with_an_unresolved_property_is_named_not_translated(tmp_path: Path, ccfg: Config) -> None:
    wr = ("                    <webResources>\n                        <resource>\n"
          "                            <directory>${conf.root}/cp</directory>\n"
          "                            <targetPath>WEB-INF/classes</targetPath>\n                        </resource>\n"
          "                        <resource>\n                            <directory>${own.conf}</directory>\n"
          "                            <targetPath>WEB-INF/classes/conf</targetPath>\n"
          "                        </resource>\n                    </webResources>\n")
    tree = files(**{"pom.xml": pom(wr, props="        <own.conf>conf</own.conf>\n"), "conf/app.xml": "<a/>\n"})
    ws, res = run(tmp_path, ccfg, "cw-prop", tree)
    x = xml(ws.root / BACK / "pom.xml")
    assert [(e[2], e[5]) for e in executions(x)] == [("conf", "${project.build.outputDirectory}/conf")]
    assert (ws.root / BACK / "conf/app.xml").is_file()
    line = next(f for f in res.manual_followups if f.startswith("maven-war-plugin webResource `${conf.root}/cp`"))
    assert line == ("maven-war-plugin webResource `${conf.root}/cp` of `pom.xml` (targetPath `WEB-INF/classes`) was "
                    "not carried to `shop-back`: the directory holds a property that is not resolved — copy it into "
                    "the classes of `shop-back` by hand if the application reads those files from the classpath")
    assert "경로에 값을 알 수 없는 속성이 있습니다" in tr_line("ko", line)


def test_a_broad_classes_folder_does_not_change_the_web_content(tmp_path: Path, ccfg: Config) -> None:
    w = wr_one("src", extra="                            <includes><include>**/*.xml</include></includes>\n")
    p = pom(w).replace("        <sourceDirectory>src</sourceDirectory>\n", "").replace(
        "                    <warSourceDirectory>WebContent</warSourceDirectory>\n", "").replace(ANTRUN, "")
    tree = {"pom.xml": p,
            "src/main/java/com/acme/shop/web/HomeController.java": files()["src/com/acme/shop/web/HomeController.java"],
            "src/main/resources/applicationContext.xml": BEANS.format(body=""),
            "src/main/webapp/WEB-INF/web.xml": WEB_XML.replace("/WEB-INF/classes/applicationContext.xml",
                                                               "classpath:applicationContext.xml"),
            "src/main/webapp/WEB-INF/config/action-servlet.xml": BEANS.format(body=""),
            "src/main/webapp/WEB-INF/jsp/home.jsp": "<p>home</p>\n",
            "src/main/webapp/index.jsp": "<p>i</p>\n", "src/main/webapp/css/a.css": "a{}\n"}
    ws, _res = run(tmp_path, ccfg, "cw-broad", tree)
    front = ws.root / "shop-front/src/main/resources"
    assert (front / "META-INF/resources/index.jsp").is_file() and (front / "static/css/a.css").is_file()
    assert (front / "META-INF/resources/WEB-INF/jsp/home.jsp").is_file()
    assert "<packaging>war</packaging>" in (ws.root / "shop-boot/pom.xml").read_text()
    assert [e[2:4] for e in executions(xml(ws.root / BACK / "pom.xml"))] == [("src", ["**/*.xml"])]


# ------------------------------------------------------------------------------------- declared root context
def test_declared_entry_place_rules() -> None:
    lst = listing([ctx_entry(), ctx_entry(path="a.xml", artifact="shop.war!lib.jar", source="x/a.xml"),
                   {"kind": "page", "path": "WEB-INF/c/b.xml", "artifact": "shop.war", "source": "w/b.xml"},
                   ctx_entry(path="j.xml", artifact="tool.jar", source="j.xml")])
    assert declared_entry(lst, "/WEB-INF/classes/applicationContext.xml")["source"] == "src/applicationContextWeb.xml"
    assert declared_entry(lst, "classpath:applicationContext.xml")["path"] == "applicationContext.xml"
    assert declared_entry(lst, "classpath:a.xml")["source"] == "x/a.xml"          # a jar inside the WAR
    assert declared_entry(lst, "/WEB-INF/classes/a.xml") is None                  # not the WAR's own classes
    assert declared_entry(lst, "/WEB-INF/c/b.xml")["source"] == "w/b.xml"
    assert declared_entry(lst, "classpath:j.xml") is None                         # no WAR holds it
    for loc in ("classpath*:*.xml", "classpath:${env}.xml", "file:/etc/a.xml", "/WEB-INF/../x.xml"):
        assert declared_entry(lst, loc) is None, loc
    assert declared_entry(None, "classpath:applicationContext.xml") is None
    # two WARs hold the name: the one the web.xml's module built
    two = listing([ctx_entry(module="A", artifact="a.war", source="A/src/ctx.xml"),
                   ctx_entry(module="B", artifact="b.war", source="B/src/ctx.xml")])
    assert declared_entry(two, "classpath:applicationContext.xml", web_xml="B/web/WEB-INF/web.xml")["module"] == "B"
    assert declared_entry(two, "classpath:applicationContext.xml", web_xml="A/web/WEB-INF/web.xml")["module"] == "A"


def test_load_asis_listing_never_raises(tmp_path: Path) -> None:
    assert load_asis_listing(tmp_path) is None
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs/asis-artifacts.json").write_text("{not json", encoding="utf-8")
    assert load_asis_listing(tmp_path) is None
    (tmp_path / "logs/asis-artifacts.json").write_text('{"entries": 3}', encoding="utf-8")
    assert load_asis_listing(tmp_path) is None
    (tmp_path / "logs/asis-artifacts.json").write_text('{"entries": []}', encoding="utf-8")
    assert load_asis_listing(tmp_path) == {"entries": []}


def test_entry_locations_skip_what_spring_does_not_load() -> None:
    from sbmig.core.models import WebXmlModel, WebXmlServlet
    from sbmig.restructure import legacy_context as lc
    rules = lc.load_rules(Path(__file__).resolve().parents[2] / lc.RULES_FILE)
    disp = "org.springframework.web.servlet.DispatcherServlet"
    m = WebXmlModel(path="w", listeners=["org.springframework.web.context.ContextLoaderListener"],
                    context_params={"contextConfigLocation": " "},
                    servlets=[WebXmlServlet(name="a", servlet_class=disp, init_params={"contextAttribute": "x"}),
                              WebXmlServlet(name="b", servlet_class=disp, init_params={"contextConfigLocation": ""}),
                              WebXmlServlet(name="c", servlet_class=disp)])
    assert lc.entry_locations(m, rules) == [("servlet c", ["/WEB-INF/c-servlet.xml"])]


def test_a_build_made_root_context_is_imported_from_the_file_it_copies(tmp_path: Path, ccfg: Config) -> None:
    ws, res = run(tmp_path, ccfg, "ctx-built", files(), asis=listing([ctx_entry()]))
    assert res.xml_imports == ["classpath:legacy-config/applicationContext.xml",
                               "classpath:legacy-config/action-servlet.xml"]
    copied = ws.root / "shop-boot/src/main/resources/legacy-config/applicationContext.xml"
    assert copied.read_bytes() == (ws.root / BACK / "src/applicationContextWeb.xml").read_bytes()
    app = next((ws.root / "shop-boot/src/main/java").rglob("Application.java")).read_text()
    assert '"classpath:legacy-config/applicationContext.xml"' in app
    line = ("web.xml declares the root context `/WEB-INF/classes/applicationContext.xml`, a file the as-is build "
            "made: the as-is WAR packaged `src/applicationContextWeb.xml` there, so its copy is imported as "
            "`classpath:legacy-config/applicationContext.xml`")
    assert line in res.manual_followups
    assert "원래 빌드가 만들던 파일입니다" in tr_line("ko", line)
    assert FLAG not in res.flags
    assert not any("src/applicationContextWeb.xml (not in contextConfigLocation)" in s for s in res.xml_skipped)


@pytest.mark.parametrize("asis", [None, listing([]), listing([ctx_entry(source="")]),
                                  listing([ctx_entry(source="../outside.xml")])],
                         ids=["no-listing", "no-entry", "no-source", "outside"])
def test_a_classpath_context_this_runs_copy_step_provides_is_imported(tmp_path: Path, ccfg: Config, asis) -> None:
    _ws, res = run(tmp_path, ccfg, "ctx-copied", files(), asis=asis)
    assert res.xml_imports == ["classpath:applicationContext.xml", "classpath:legacy-config/action-servlet.xml"]
    assert FLAG not in res.flags
    line = ("web.xml declares the root context `/WEB-INF/classes/applicationContext.xml`, a file this run's copy step "
            "`web-resources-to-classes-2` puts into the classes: imported as written (`classpath:applicationContext.xml`)")
    assert line in res.manual_followups
    assert "복사 단계 `web-resources-to-classes-2`" in tr_line("ko", line)


def _not_imported(res, kind_text: str) -> str:
    assert res.xml_imports == ["classpath:legacy-config/action-servlet.xml"] and FLAG in res.flags
    line = next(f for f in res.manual_followups if f.startswith("web.xml declares the root context"))
    assert kind_text in line, line
    assert tr_line("ko", line) != line
    return line


def test_a_classpath_context_nobody_is_known_to_provide_is_not_imported(tmp_path: Path, ccfg: Config) -> None:
    # no copy step selects the name (no webResources at all): the committed behaviour stays
    _ws, res = run(tmp_path, ccfg, "ctx-cp", files(**{"pom.xml": pom(web_resources="")}))
    _not_imported(res, "which is not in the project and sbmig could not confirm that the result provides it")


def test_a_refused_copy_step_does_not_count(tmp_path: Path, ccfg: Config) -> None:
    rp = ("            <plugin>\n                <artifactId>maven-resources-plugin</artifactId>\n"
          "            </plugin>\n")
    p = pom().replace("        <plugins>\n", "        <plugins>\n" + rp, 1)
    _ws, res = run(tmp_path, ccfg, "ctx-refused", files(**{"pom.xml": p}))
    assert any("is not its last plugin" in f for f in res.manual_followups)
    _not_imported(res, "could not confirm that the result provides it")


def test_a_placeholder_web_xml_defines_is_substituted(tmp_path: Path, ccfg: Config) -> None:
    web = WEB_XML.replace("/WEB-INF/classes/applicationContext.xml", "classpath:conf/${app.env}/context.xml").replace(
        "    <listener>", "    <context-param><param-name>app.env</param-name><param-value>dev</param-value>"
        "</context-param>\n    <listener>")
    tree = files(**{"pom.xml": pom(web_resources=""), "WebContent/WEB-INF/web.xml": web,
                    "src/main/resources/conf/dev/context.xml": BEANS.format(body="")})
    _ws, res = run(tmp_path, ccfg, "ctx-ph", tree)
    assert res.xml_imports == ["classpath:legacy-config/context.xml", "classpath:legacy-config/action-servlet.xml"]
    assert FLAG not in res.flags
    undefined = web.replace("<param-name>app.env</param-name>", "<param-name>other</param-name>")
    _ws, res2 = run(tmp_path / "2", ccfg, "ctx-ph2", {**tree, "WebContent/WEB-INF/web.xml": undefined})
    _not_imported(res2, "which depends on the value `app.env`, which web.xml does not define: it is not imported")


def test_a_location_outside_the_application_is_not_imported(tmp_path: Path, ccfg: Config) -> None:
    web = WEB_XML.replace("/WEB-INF/classes/applicationContext.xml", "file:/etc/shop/context.xml")
    _ws, res = run(tmp_path, ccfg, "ctx-file", files(**{"WebContent/WEB-INF/web.xml": web}))
    _not_imported(res, "which names a location outside the application: it is not imported")


def test_a_pattern_is_imported_as_written(tmp_path: Path, ccfg: Config) -> None:
    web = WEB_XML.replace("/WEB-INF/classes/applicationContext.xml", "classpath*:META-INF/spring/*-context.xml")
    _ws, res = run(tmp_path, ccfg, "ctx-pattern", files(**{"WebContent/WEB-INF/web.xml": web}))
    assert res.xml_imports[0] == "classpath*:META-INF/spring/*-context.xml" and FLAG not in res.flags
    line = next(f for f in res.manual_followups if ", a pattern: " in f)
    assert "패턴이라 적힌 그대로" in tr_line("ko", line)


@pytest.mark.parametrize(("asis", "why"), [
    (None, "no listing of the as-is artifacts"),
    (listing([]), "the as-is artifacts do not hold it"),
    (listing([ctx_entry(kind="page", path="WEB-INF/root.xml", source="")]),
     "the as-is artifacts do not name the project file it came from"),
    (listing([ctx_entry(kind="page", path="WEB-INF/root.xml", source="src/gone.xml")]),
     "its source `src/gone.xml` is no file of the migrated build"),
], ids=["no-listing", "no-entry", "no-source", "gone"])
def test_a_web_root_context_nobody_provides_sets_the_flag(tmp_path: Path, ccfg: Config, asis, why) -> None:
    web = WEB_XML.replace("/WEB-INF/classes/applicationContext.xml", "/WEB-INF/root.xml")
    ws, res = run(tmp_path, ccfg, "ctx-missing", files(**{"WebContent/WEB-INF/web.xml": web}), asis=asis)
    assert res.xml_imports == ["classpath:legacy-config/action-servlet.xml"]
    assert FLAG in res.flags
    line = (f"web.xml declares the root context `/WEB-INF/root.xml`, which is no file of the migrated project "
            f"({why}): it is not imported, and the application starts without it until it is provided")
    assert line in res.manual_followups
    ko = tr_line("ko", line)
    assert ko != line and "이 설정 없이 시작합니다" in ko


def test_a_location_that_names_no_file_is_a_line_not_a_failure(tmp_path: Path, ccfg: Config) -> None:
    web = WEB_XML.replace("/WEB-INF/classes/applicationContext.xml", "/WEB-INF/classes/applicationContext.xml/.")
    ws, res = run(tmp_path, ccfg, "ctx-dot", files(**{"WebContent/WEB-INF/web.xml": web}), asis=listing([ctx_entry()]))
    line = _not_imported(res, "which cannot be imported (the location names no file): it is not imported")
    assert "가져올 수 없는 위치라" in tr_line("ko", line)


def test_a_relative_import_resolves_against_the_declared_place(tmp_path: Path, ccfg: Config) -> None:
    ant = ANTRUN.replace("${project.basedir}/src/applicationContextWeb.xml", "${project.basedir}/src/conf/web/ctxWeb.xml")
    tree = files(**{
        "pom.xml": pom().replace(ANTRUN, ant), "src/applicationContextWeb.xml": None,
        "src/conf/web/ctxWeb.xml": BEANS.format(body='    <import resource="db.xml"/>\n'),
        "src/db.xml": BEANS.format(body='    <bean id="realDb" class="java.lang.Object"/>\n'),
        "src/conf/web/db.xml": BEANS.format(body='    <bean id="wrongDb" class="java.lang.Object"/>\n'),
        "src/conf/web/only.xml": BEANS.format(body='    <import resource="nowhere.xml"/>\n')})
    ws, res = run(tmp_path, ccfg, "ctx-rel", tree, asis=listing([ctx_entry(source="src/conf/web/ctxWeb.xml")]))
    lcfg = ws.root / "shop-boot/src/main/resources/legacy-config"
    assert "realDb" in (lcfg / "db.xml").read_text()
    # one that cannot be resolved there: the whole context is not imported (never a same-named file from elsewhere)
    tree2 = dict(tree)
    tree2["src/conf/web/ctxWeb.xml"] = BEANS.format(body='    <import resource="other.xml"/>\n')
    tree2["src/conf/web/other.xml"] = BEANS.format(body="")
    ws2, res2 = run(tmp_path / "2", ccfg, "ctx-rel2", tree2, asis=listing([ctx_entry(source="src/conf/web/ctxWeb.xml")]))
    assert not (ws2.root / "shop-boot/src/main/resources/legacy-config/other.xml").exists()
    _not_imported(res2, "the as-is WAR packaged `src/conf/web/ctxWeb.xml` there, but sbmig could not confirm that "
                        "the file its <import resource=`other.xml`> names is in the result: it is not imported")


def test_a_relative_import_that_leaves_the_classes_continues_in_the_web_root(tmp_path: Path, ccfg: Config) -> None:
    tree = files(**{"src/applicationContextWeb.xml": BEANS.format(body='    <import resource="../config/extra.xml"/>\n'),
                    "WebContent/WEB-INF/config/extra.xml": BEANS.format(body='    <bean id="extra" class="java.lang.Object"/>\n')})
    ws, res = run(tmp_path, ccfg, "ctx-relup", tree, asis=listing([ctx_entry()]))
    lcfg = ws.root / "shop-boot/src/main/resources/legacy-config"
    assert res.xml_imports[0] == "classpath:legacy-config/applicationContext.xml" and FLAG not in res.flags
    assert "extra" in (lcfg / "extra.xml").read_text()
    assert '<import resource="extra.xml"/>' in (lcfg / "applicationContext.xml").read_text()


def test_a_plugin_level_resources_configuration_blocks_the_copy(tmp_path: Path, ccfg: Config) -> None:
    rp = ("            <plugin>\n                <artifactId>maven-resources-plugin</artifactId>\n"
          "                <configuration><outputDirectory>${project.build.directory}/x</outputDirectory>"
          "</configuration>\n            </plugin>\n")
    p = pom().replace(ANTRUN, ANTRUN + rp)
    ws, res = run(tmp_path, ccfg, "cw-conflict", files(**{"pom.xml": p}))
    assert executions(xml(ws.root / BACK / "pom.xml")) == []
    lines = [f for f in res.manual_followups if f.startswith("maven-war-plugin webResource `")]
    assert len(lines) == 2 and all("gives maven-resources-plugin a plugin-level configuration (`outputDirectory`)"
                                   in f for f in lines)
    assert "플러그인 수준 설정" in tr_line("ko", lines[0])


def test_an_identical_file_inside_the_build_is_preferred(tmp_path: Path, ccfg: Config) -> None:
    tree = files(**{"backup/applicationContextWeb.xml": files()["src/applicationContextWeb.xml"]})
    _ws, res = run(tmp_path, ccfg, "ctx-dup", tree, asis=listing([ctx_entry(source="backup/applicationContextWeb.xml")]))
    assert any("the as-is WAR packaged `src/applicationContextWeb.xml` there" in f for f in res.manual_followups)


def test_a_found_location_sets_no_flag(tmp_path: Path, ccfg: Config) -> None:
    web = WEB_XML.replace("/WEB-INF/classes/applicationContext.xml", "classpath:applicationContextWeb.xml")
    tree = files(**{"WebContent/WEB-INF/web.xml": web,
                    "src/main/resources/applicationContextWeb.xml": BEANS.format(body="")})
    _ws, res = run(tmp_path, ccfg, "ctx-found", tree)
    assert FLAG not in res.flags
    assert "classpath:legacy-config/applicationContextWeb.xml" in res.xml_imports
    assert not any(f.startswith("web.xml declares the") for f in res.manual_followups)


# ------------------------------------------------------------------------- lines for the Korean-pattern tests
def carry_lines(tmp_path: Path, cfg: Config) -> list[str]:
    """The real hand-over lines of these rules (the Korean-pattern tests of tests/report use them)."""
    c = cfg.model_copy(deep=True)
    L = c.layout
    L.module_dir, L.boot_module, L.comp_module, L.front_module = "", "{name}-boot", "{name}-back", "{name}-front"
    L.boot_as_is, L.comp_artifact_suffix = "in-place", "-back"
    out: list[str] = []
    wr = WEB_RESOURCES.replace("<directory>src</directory>", "<directory>${conf.root}/cp</directory>", 1)
    rp = ("            <plugin>\n                <artifactId>maven-resources-plugin</artifactId>\n"
          "            </plugin>\n")
    rpc = ("            <plugin>\n                <artifactId>maven-resources-plugin</artifactId>\n"
           "                <configuration><includes><include>*.txt</include></includes></configuration>\n"
           "            </plugin>\n")
    filt = wr_one("conf", extra="                            <filtering>true</filtering>\n").replace(
        "</webResources>", "    <webResource><directory>src</directory><targetPath>WEB-INF/classes</targetPath>"
        "</webResource>\n                    </webResources>")
    web3 = WEB_XML.replace("/WEB-INF/classes/applicationContext.xml",
                           "classpath*:spring/*.xml /WEB-INF/root.xml /WEB-INF/x/. file:/etc/a.xml classpath:${env}.xml "
                           "classpath:lib-context.xml")
    trees = [
        ("w1", files(**{"pom.xml": pom(wr).replace("        <plugins>\n", "        <plugins>\n" + rp, 1)}), None),
        ("w2", files(**{"pom.xml": pom(filt), "conf/a.properties": "a=b\n"}), listing([ctx_entry()])),
        ("w3", files(**{"WebContent/WEB-INF/web.xml": web3}), None),
        ("w5", files(**{"pom.xml": pom().replace(ANTRUN, ANTRUN + rpc)}), None),
        ("w6", files(), None),
    ]
    for name, tree, asis in trees:
        _ws, res = run(tmp_path / name, c, f"lines-{name}", tree, asis=asis)
        out += [f for f in res.manual_followups if f.startswith(("maven-war-plugin webResource", "web.xml declares the"))]
    ant = ANTRUN.replace("${project.basedir}/src/applicationContextWeb.xml", "${project.basedir}/src/c/ctx.xml")
    rel = files(**{"pom.xml": pom().replace(ANTRUN, ant), "src/applicationContextWeb.xml": None,
                   "src/c/ctx.xml": BEANS.format(body='    <import resource="other.xml"/>\n'),
                   "src/c/other.xml": BEANS.format(body="")})
    _ws, res = run(tmp_path / "w4", c, "lines-w4", rel, asis=listing([ctx_entry(source="src/c/ctx.xml")]))
    out += [f for f in res.manual_followups if f.startswith("web.xml declares the")]
    chain = {f"src/c{i}.xml": BEANS.format(body=f'    <import resource="c{i + 1}.xml"/>\n') for i in range(55)}
    many = files(**{"src/applicationContextWeb.xml": BEANS.format(body='    <import resource="c0.xml"/>\n'), **chain})
    _ws, res = run(tmp_path / "w7", c, "lines-w7", many, asis=listing([ctx_entry()]))
    out += [f for f in res.manual_followups if f.startswith("web.xml declares the")]
    unplaced = files(**{"pom.xml": pom(wr_one("src", extra="                            <filtering>true</filtering>\n")),
                        "WebContent/WEB-INF/web.xml": WEB_XML.replace("/WEB-INF/classes/applicationContext.xml",
                                                                      "classpath:spring/c.xml"),
                        "src/spring/c.xml": BEANS.format(body="")})
    _ws, res = run(tmp_path / "w8", c, "lines-w8", unplaced)
    out += [f for f in res.manual_followups if f.startswith("web.xml declares the")]
    rchain = {f"src/spring/c{i}.xml": BEANS.format(body=f'    <import resource="c{i + 1}.xml"/>\n') for i in range(55)}
    for name, tree in (("w9", _root_tree('    <import resource="gone.xml"/>\n')),
                       ("w10", _root_tree('    <import resource="c0.xml"/>\n', **rchain))):
        _ws, res = run(tmp_path / name, c, f"lines-{name}", tree)
        out += [f for f in res.manual_followups if f.startswith("web.xml declares the")]
    return out


def test_every_line_of_these_rules_is_produced(tmp_path: Path, ccfg: Config) -> None:
    lines = carry_lines(tmp_path, ccfg)
    for part in ("are copied into the classes of", "was not carried to", ", a file the as-is build made: ",
                 ", a pattern: ", "copy step `web-resources-to-classes-2` puts into the classes",
                 ", which cannot be imported (", ", which is no file of the migrated project (",
                 "could not confirm that the result provides it", "names a location outside the application",
                 "which web.xml does not define", "names is in the result: it is not imported",
                 "plugin-level configuration", "could not all be followed", "which matches the project file",
                 "is copied into the classes there, but sbmig", "is copied into the classes there, but its imports"):
        assert any(part in x for x in lines), (part, lines)


# ------------------------------------------------------------------------------- what "known" means, part 2
def test_a_classpath_import_inside_a_listed_context_must_be_known(tmp_path: Path, ccfg: Config) -> None:
    web_ctx = BEANS.format(body='    <import resource="classpath:conf/db.xml"/>\n')
    _ws, res = run(tmp_path, ccfg, "imp-cp", files(**{"src/applicationContextWeb.xml": web_ctx}),
                   asis=listing([ctx_entry()]))
    _not_imported(res, "could not confirm that the file its <import resource=`classpath:conf/db.xml`> names is in "
                       "the result")
    # the same import, the file in a folder this run copies into the classes (src): known
    tree = files(**{"src/applicationContextWeb.xml": web_ctx, "src/conf/db.xml": BEANS.format(body="")})
    _ws, res2 = run(tmp_path / "2", ccfg, "imp-cp2", tree, asis=listing([ctx_entry()]))
    assert res2.xml_imports[0] == "classpath:legacy-config/applicationContext.xml" and FLAG not in res2.flags


@pytest.mark.parametrize("imp", ["file:/etc/db.xml", "${conf.dir}/db.xml"])
def test_an_import_outside_or_with_a_placeholder_is_not_known(tmp_path: Path, ccfg: Config, imp: str) -> None:
    web_ctx = BEANS.format(body=f'    <import resource="{imp}"/>\n')
    _ws, res = run(tmp_path, ccfg, "imp-x", files(**{"src/applicationContextWeb.xml": web_ctx}),
                   asis=listing([ctx_entry()]))
    _not_imported(res, f"<import resource=`{imp}`>")


def test_reaching_the_import_limit_is_not_resolved(tmp_path: Path, ccfg: Config) -> None:
    chain = {f"src/c{i}.xml": BEANS.format(body=f'    <import resource="c{i + 1}.xml"/>\n') for i in range(60)}
    chain["src/c60.xml"] = BEANS.format(body="")
    tree = files(**{"src/applicationContextWeb.xml": BEANS.format(body='    <import resource="c0.xml"/>\n'), **chain})
    _ws, res = run(tmp_path, ccfg, "imp-limit", tree, asis=listing([ctx_entry()]))
    line = _not_imported(res, "but its imports could not all be followed (more than 50 files): it is not imported")
    assert "모두 따라가지 못해서" in tr_line("ko", line)


@pytest.mark.parametrize("loc", ["classpath:spring/context-main.xml", "/WEB-INF/classes/spring/context-main.xml"])
def test_a_folder_this_runs_copy_step_copies_is_a_classpath_root(tmp_path: Path, ccfg: Config, loc: str) -> None:
    web = WEB_XML.replace("/WEB-INF/classes/applicationContext.xml", loc)
    ctx = BEANS.format(body='    <import resource="include/db.xml"/>\n')
    tree = files(**{"WebContent/WEB-INF/web.xml": web, "src/spring/context-main.xml": ctx,
                    "src/spring/include/db.xml": BEANS.format(body='    <bean id="db" class="java.lang.Object"/>\n')})
    ws, res = run(tmp_path, ccfg, "ctx-root", tree)
    assert res.xml_imports == ["classpath:legacy-config/context-main.xml", "classpath:legacy-config/action-servlet.xml"]
    assert FLAG not in res.flags
    assert (ws.root / "shop-boot/src/main/resources/legacy-config/include/db.xml").is_file()   # its imports followed


def test_a_project_file_not_known_to_be_packaged_is_not_called_missing(tmp_path: Path, ccfg: Config) -> None:
    # the folder is filtered, so it is not carried: no classpath root, and the line says what is known
    w = wr_one("src", extra="                            <filtering>true</filtering>\n")
    web = WEB_XML.replace("/WEB-INF/classes/applicationContext.xml", "classpath:spring/context-main.xml")
    tree = files(**{"pom.xml": pom(w), "WebContent/WEB-INF/web.xml": web,
                    "src/spring/context-main.xml": BEANS.format(body="")})
    _ws, res = run(tmp_path, ccfg, "ctx-unplaced", tree)
    line = _not_imported(res, "which matches the project file `src/spring/context-main.xml`, but sbmig could not "
                              "confirm that the result puts it at that place: it is not imported")
    assert "not in the project" not in line
    assert "이름이 맞지만" in tr_line("ko", line)


def test_a_plugin_level_skip_blocks_the_copy(tmp_path: Path, ccfg: Config) -> None:
    from sbmig.restructure.web_resources import resources_plugin_conflict
    text = (HEAD + "<artifactId>a</artifactId><build><plugins><plugin><artifactId>maven-resources-plugin</artifactId>"
            "<configuration><skip>true</skip></configuration></plugin></plugins></build></project>")
    assert resources_plugin_conflict(PomEditor.from_string(text)) == ["skip"]


def test_nested_and_self_referring_placeholders_are_named_whole() -> None:
    from sbmig.core.models import WebXmlModel
    from sbmig.restructure.legacy_apply import LegacyContextMixin as M
    model = WebXmlModel(path="w", context_params={"tier": "web", "loop": "${loop}", "env": "${other}"})
    assert M._lc_substitute("classpath:conf/${app.${tier}}/c.xml", model) == \
        ("classpath:conf/${app.${tier}}/c.xml", "${app.${tier}}")
    assert M._lc_substitute("classpath:${loop}.xml", model) == ("classpath:${loop}.xml", "loop")
    assert M._lc_substitute("classpath:${env}.xml", model) == ("classpath:${env}.xml", "env")
    assert M._lc_substitute("classpath:${tier}/c.xml", model) == ("classpath:web/c.xml", "")
    assert M._lc_substitute("classpath:${none:dflt}/c.xml", model) == ("classpath:dflt/c.xml", "")


# ------------------------------------------------------------- a context found on a copy root: the same import check
def _root_tree(imports: str, **extra: str) -> dict[str, str]:
    web = WEB_XML.replace("/WEB-INF/classes/applicationContext.xml", "classpath:spring/context-main.xml")
    return files(**{"WebContent/WEB-INF/web.xml": web, "src/spring/context-main.xml": BEANS.format(body=imports),
                    **extra})


def _root_not_imported(res, cause: str) -> str:
    assert res.xml_imports == ["classpath:legacy-config/action-servlet.xml"] and FLAG in res.flags
    [line] = [f for f in res.manual_followups if f.startswith("web.xml declares the root context")]    # one line only
    assert line.startswith("web.xml declares the root context `classpath:spring/context-main.xml`: the project file "
                           "`shop-back/src/spring/context-main.xml` is copied into the classes there, but "), line
    assert cause in line, line
    assert tr_line("ko", line) != line
    return line


def test_a_copy_root_context_with_an_unconfirmed_classpath_import_is_not_imported(tmp_path: Path, ccfg: Config) -> None:
    # db/db.xml comes only from a filtered webResource, which is not carried
    w = WEB_RESOURCES.replace("</webResources>", "    <webResource><directory>conf</directory><targetPath>WEB-INF/"
                              "classes</targetPath><filtering>true</filtering></webResource>\n"
                              "                    </webResources>")
    tree = _root_tree('    <import resource="classpath:db/db.xml"/>\n',
                      **{"pom.xml": pom(w), "conf/db/db.xml": BEANS.format(body="")})
    _ws, res = run(tmp_path, ccfg, "root-cp", tree)
    _root_not_imported(res, "could not confirm that the file its <import resource=`classpath:db/db.xml`> names is in "
                            "the result")


def test_a_copy_root_context_with_relative_imports(tmp_path: Path, ccfg: Config) -> None:
    ok = _root_tree('    <import resource="include/db.xml"/>\n',
                    **{"src/spring/include/db.xml": BEANS.format(body="")})
    ws, res = run(tmp_path, ccfg, "root-rel", ok)
    assert res.xml_imports[0] == "classpath:legacy-config/context-main.xml" and FLAG not in res.flags
    assert (ws.root / "shop-boot/src/main/resources/legacy-config/include/db.xml").is_file()
    _ws, res2 = run(tmp_path / "2", ccfg, "root-rel2", _root_tree('    <import resource="include/gone.xml"/>\n'))
    _root_not_imported(res2, "<import resource=`include/gone.xml`>")


def test_a_copy_root_context_with_a_placeholder_import_is_not_imported(tmp_path: Path, ccfg: Config) -> None:
    _ws, res = run(tmp_path, ccfg, "root-ph", _root_tree('    <import resource="${env}/db.xml"/>\n'))
    _root_not_imported(res, "<import resource=`${env}/db.xml`>")


def test_a_copy_root_context_past_the_import_limit_is_not_imported(tmp_path: Path, ccfg: Config) -> None:
    chain = {f"src/spring/c{i}.xml": BEANS.format(body=f'    <import resource="c{i + 1}.xml"/>\n') for i in range(55)}
    _ws, res = run(tmp_path, ccfg, "root-limit", _root_tree('    <import resource="c0.xml"/>\n', **chain))
    _root_not_imported(res, "its imports could not all be followed (more than 50 files)")
