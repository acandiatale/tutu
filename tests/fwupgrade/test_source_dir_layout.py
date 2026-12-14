"""The upgrade on a war module whose pom sets `build/sourceDirectory` (the Eclipse layout of the company shape).

The shape (a real run stopped on it): no root pom, `APP/pom.xml` aggregates `../DEV`; `DEV` is the war module with
`<sourceDirectory>src</sourceDirectory>`, `<testSourceDirectory>test</testSourceDirectory>`, `maven-war-plugin`
with `warSourceDirectory` `${project.basedir}/WebContent` and a `<webResources>` entry that copies `src` to
`WEB-INF/classes`; `web.xml`, the dispatcher's XML and root context files under `WebContent/WEB-INF`, one more
context file in `src`. The pipeline writes the application class under `DEV/src/...` and moves the context files to
`DEV/src/main/resources`; the wall (`check_result`) must look for the imported files where the pipeline put them
(`UpgradeResult.app_resource_roots`), still stop a really missing import and never take another module's file.
Unit speed: no Maven, no JVM.
"""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from sbmig.analyze.aggregator import plan_aggregator, write_aggregator
from sbmig.analyze.analyzer import PathView
from sbmig.build import boot_bom
from sbmig.fwupgrade.model import EDIT_MOVE, EDIT_WRITE, Edit, UpgradeOptions, UpgradeResult
from sbmig.fwupgrade.pipeline import _import_roots, check_result, upgradable_summary, upgrade_project
from sbmig.fwupgrade.rules import load_rules
from sbmig.loop.upgrade import apply_edits, build_facts
from tests.fwupgrade.standin import BOOT_VERSION, LOCAL_REPO, build, ensure_installed
from tests.fwupgrade.test_pipeline import (
    CORE,
    CORE_BEANS,
    DAO_BEANS,
    DECL,
    FW,
    MVC,
    QUERY_BEANS,
    context,
    core_match,
    datasource,
    facts,
    servlet,
    web_xml,
    write,
)

# imported at module import, before the root conftest replaces the BOM reader by a stub
from tests.fwupgrade.test_pipeline_boot import H2, REAL_BOM_FACTS, LocalLookup, _cfg

WAR_BUILD = ("  <build>\n    <sourceDirectory>src</sourceDirectory>\n    <testSourceDirectory>test</testSourceDirectory>\n"
             "    <plugins><plugin><artifactId>maven-war-plugin</artifactId><configuration>"
             "<warSourceDirectory>${project.basedir}/WebContent</warSourceDirectory>"
             "<webResources><resource><directory>src</directory><targetPath>WEB-INF/classes</targetPath>"
             "<excludes><exclude>**/*.java</exclude></excludes></resource></webResources>"
             "</configuration></plugin></plugins>\n  </build>\n")
DEPS = (f"<dependency><groupId>{FW}</groupId><artifactId>{CORE}</artifactId><version>1.0.0</version></dependency>"
        "<dependency><groupId>org.springframework</groupId><artifactId>spring-webmvc</artifactId>"
        "<version>6.1.21</version></dependency>"
        "<dependency><groupId>com.h2database</groupId><artifactId>h2</artifactId><version>1.4.200</version>"
        "<scope>runtime</scope></dependency>")
LISTENER = ("  <context-param><param-name>contextConfigLocation</param-name>"
            "<param-value>/WEB-INF/applicationContext.xml, /WEB-INF/common-context.xml, classpath:context-extra.xml"
            "</param-value></context-param>\n"
            "  <listener><listener-class>org.springframework.web.context.ContextLoaderListener</listener-class>"
            "</listener>\n")
DISPATCHER = MVC.replace("</beans>", '  <bean id="authInterceptor" class="com.example.ledger.web.AuthInterceptor"/>\n'
                                     "</beans>")
APP_CLASS = "DEV/src/com/example/ledger/boot/LedgerWebApplication.java"
MOVED = ("applicationContext.xml", "common-context.xml", "dispatcher-servlet.xml")


def dev_pom(deps: str = DEPS, build: str = WAR_BUILD) -> str:
    return (DECL + '<project xmlns="http://maven.apache.org/POM/4.0.0">\n  <modelVersion>4.0.0</modelVersion>\n'
            "  <groupId>com.example.ledger</groupId>\n  <artifactId>ledger-web</artifactId>\n"
            "  <version>1.0.0</version>\n  <packaging>war</packaging>\n"
            f"  <dependencies>{deps}</dependencies>\n{build}</project>\n")


def app_pom() -> str:
    return (DECL + '<project xmlns="http://maven.apache.org/POM/4.0.0">\n  <modelVersion>4.0.0</modelVersion>\n'
            "  <groupId>com.example.ledger</groupId>\n  <artifactId>ledger-app</artifactId>\n"
            "  <version>1.0.0</version>\n  <packaging>pom</packaging>\n"
            "  <modules><module>../DEV</module></modules>\n</project>\n")


def eclipse_shape(root: Path) -> Path:
    """The project as the owners have it, plus the root pom the intake's planner writes (the run passes it as
    `UpgradeOptions.generated_root` when it removes it again, else the pipeline reads it as the tree's root)."""
    write(root, "APP/pom.xml", app_pom())
    write(root, "DEV/pom.xml", dev_pom())
    write(root, "DEV/WebContent/WEB-INF/web.xml", web_xml(LISTENER + servlet("dispatcher", "*.mvc")))
    write(root, "DEV/WebContent/WEB-INF/dispatcher-servlet.xml", DISPATCHER)
    write(root, "DEV/WebContent/WEB-INF/applicationContext.xml",
          context(CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS))
    write(root, "DEV/WebContent/WEB-INF/common-context.xml",
          context('  <bean id="ledgerName" class="java.lang.String"><constructor-arg value="ledger"/></bean>\n'))
    write(root, "DEV/WebContent/WEB-INF/jsp/list.jsp", "<html><body>ledger list</body></html>\n")
    write(root, "DEV/src/context-extra.xml",
          context('  <bean id="extraName" class="java.lang.String"><constructor-arg value="extra"/></bean>\n'))
    write(root, "DEV/src/com/example/ledger/web/OrderService.java",
          "package com.example.ledger.web;\n\npublic class OrderService {}\n")
    write(root, "DEV/src/com/example/ledger/web/AuthInterceptor.java",
          "package com.example.ledger.web;\n\nimport org.springframework.web.servlet.HandlerInterceptor;\n\n"
          "public class AuthInterceptor implements HandlerInterceptor {}\n")
    plan = plan_aggregator(PathView(root))
    assert plan is not None and plan.modules == ["APP"]
    write_aggregator(PathView(root), plan, restructure_follows=False)
    return root


@pytest.fixture
def rules():
    return load_rules("Example")


def upgrade(root: Path, rules, generated: bool) -> UpgradeResult:
    res = upgrade_project(root, rules, UpgradeOptions(framework="Example", core_match=core_match, facts=facts(),
                                                      generated_root="pom.xml" if generated else ""))
    assert res.upgraded and res.errors == [], res.errors
    return res


def app_edit(res: UpgradeResult) -> Edit:
    hits = [e for e in res.edits if e.kind == EDIT_WRITE and e.path.endswith("Application.java")]
    assert len(hits) == 1, [e.path for e in res.edits]
    return hits[0]


# ------------------------------------------------------------------------------------------------- the real run
@pytest.mark.parametrize("generated", [True, False])
def test_the_wall_passes_the_plan_on_the_eclipse_layout(tmp_path, rules, generated):
    root = eclipse_shape(tmp_path / "p")
    res = upgrade(root, rules, generated)
    app = app_edit(res)
    assert app.path == APP_CLASS                                      # the pom's source folder
    text = app.data.decode()
    for name in (*MOVED, "context-extra.xml"):
        assert f'"classpath:{name}"' in text, name
    moves = {e.path: e.dest for e in res.edits if e.kind == EDIT_MOVE}
    for name in MOVED:
        assert moves[f"DEV/WebContent/WEB-INF/{name}"] == f"DEV/src/main/resources/{name}"
    assert res.app_resource_roots == {APP_CLASS: ["DEV/src/main/resources"]}
    assert check_result(root, res, rules) == []
    assert check_result(root, res) == []                              # without rules: the record answers


def test_a_really_missing_import_still_stops_the_plan(tmp_path, rules):
    root = eclipse_shape(tmp_path / "p")
    res = upgrade(root, rules, True)
    app = app_edit(res)
    app.data = app.data.replace(b'"classpath:common-context.xml"', b'"classpath:nowhere.xml"')
    assert check_result(root, res, rules) == [
        ("the generated LedgerWebApplication.java would import classpath:nowhere.xml, which does not exist after "
        "the upgrade")]


def test_a_moved_file_another_edit_removes_is_missing(tmp_path, rules):
    root = eclipse_shape(tmp_path / "p")
    res = upgrade(root, rules, True)
    res.edits = [e for e in res.edits if not (e.kind == EDIT_MOVE and e.dest.endswith("/common-context.xml"))]
    assert check_result(root, res, rules) == [
        ("the generated LedgerWebApplication.java would import classpath:common-context.xml, which does not exist "
        "after the upgrade")]


def test_a_file_only_another_module_has_is_not_taken(tmp_path, rules):
    """`common-context.xml` exists after the upgrade only in another module's resource folder (and at the tree
    root's): the class's own module does not have it, so the wall stops the plan."""
    root = eclipse_shape(tmp_path / "p")
    write(root, "APP/src/main/resources/common-context.xml", context())
    write(root, "src/main/resources/common-context.xml", context())
    write(root, "DEV/src/main/java/common-context.xml", context())
    res = upgrade(root, rules, True)
    res.edits = [e for e in res.edits if not (e.kind == EDIT_MOVE and e.dest.endswith("/common-context.xml"))]
    res.edits.append(Edit(EDIT_WRITE, "OTHER/src/main/resources/common-context.xml", b"<beans/>"))
    assert check_result(root, res, rules) == [
        ("the generated LedgerWebApplication.java would import classpath:common-context.xml, which does not exist "
        "after the upgrade")]


def test_a_result_without_the_record_takes_the_module_of_its_rows(tmp_path):
    """A result made by hand (no `app_resource_roots`) finds the class's module among its rows, innermost first,
    and that module's roots through the pipeline's own function; no row holds the file: the tree root."""
    write(tmp_path, "DEV/src/main/resources/a.xml", "<beans/>")
    write(tmp_path, "src/main/resources/b.xml", "<beans/>")
    app = Edit(EDIT_WRITE, "DEV/src/com/x/App.java", b'@ImportResource({"classpath:a.xml", "classpath:b.xml"})')
    rows = [{"path": "."}, {"path": "DEV"}]
    assert check_result(tmp_path, UpgradeResult(edits=[app], modules=rows)) == [
        "the generated App.java would import classpath:b.xml, which does not exist after the upgrade"]
    assert check_result(tmp_path, UpgradeResult(edits=[app])) == [
        "the generated App.java would import classpath:a.xml, which does not exist after the upgrade"]



def test_a_record_that_points_at_another_module_is_not_believed(tmp_path):
    """The record is believed only when every recorded root lies inside the class's own module; otherwise the
    class's own module's roots are asked, and a file only the other module has stops the plan."""
    write(tmp_path, "DEV/src/main/resources/x.xml", "<beans/>")
    app = Edit(EDIT_WRITE, "OTHER/src/main/java/x/App.java", b'@ImportResource("classpath:x.xml")')
    res = UpgradeResult(edits=[app], modules=[{"path": "."}, {"path": "DEV"}, {"path": "OTHER"}],
                        app_resource_roots={app.path: ["DEV/src/main/resources"]})
    assert check_result(tmp_path, res) == [
        "the generated App.java would import classpath:x.xml, which does not exist after the upgrade"]
    res.app_resource_roots = {app.path: ["OTHER/src/main/resources", "DEV/src/main/resources"]}
    assert check_result(tmp_path, res) != []                          # one foreign root is enough to ignore it
    write(tmp_path, "OTHER/src/main/resources/x.xml", "<beans/>")
    assert check_result(tmp_path, res) == []                          # the fallback finds the module's own file



@pytest.mark.parametrize("cls,rows,recorded", [
    # a class of the parent module, the record naming a nested child module's folder
    ("DEV/src/main/java/x/App.java", [{"path": "DEV"}, {"path": "DEV/sub"}], "DEV/sub/src/main/resources"),
    # a class of the tree-root module, the record naming a child module's folder
    ("src/main/java/x/App.java", [{"path": "."}, {"path": "DEV"}], "DEV/src/main/resources"),
])
def test_a_record_naming_a_child_module_s_folder_is_not_believed(tmp_path, cls, rows, recorded):
    write(tmp_path, f"{recorded}/x.xml", "<beans/>")
    app = Edit(EDIT_WRITE, cls, b'@ImportResource("classpath:x.xml")')
    res = UpgradeResult(edits=[app], modules=rows, app_resource_roots={cls: [recorded]})
    assert check_result(tmp_path, res) == [
        "the generated App.java would import classpath:x.xml, which does not exist after the upgrade"]

@pytest.mark.parametrize("path", ["./DEV2", "DEV2/", "./DEV2/"])
def test_a_row_path_is_normalised_before_it_is_compared(tmp_path, path):
    write(tmp_path, "DEV2/src/main/resources/x.xml", "<beans/>")
    app = Edit(EDIT_WRITE, "DEV2/src/com/x/App.java", b'@ImportResource("classpath:x.xml")')
    assert check_result(tmp_path, UpgradeResult(edits=[app], modules=[{"path": "DEV"}, {"path": path}])) == []


def _both_derivations(res: UpgradeResult, rules) -> dict[str, tuple[list[str], list[str]]]:
    bare = UpgradeResult(edits=res.edits, modules=res.modules)
    return {p: (roots, _import_roots(bare, p, rules)) for p, roots in res.app_resource_roots.items()}


def test_the_record_and_the_fallback_agree_on_the_pipeline_s_results(tmp_path, rules):
    """A result the pipeline made, under the default rules: what it records for a class equals what the wall
    derives from the module rows. Pins the two together on this shape and on the default layout."""
    from tests.fwupgrade.test_pipeline import classic
    from tests.fwupgrade.test_pipeline import run as run_default
    shape = upgrade(eclipse_shape(tmp_path / "p"), rules, True)
    default = run_default(classic(tmp_path / "d"), rules)
    for res in (shape, default):
        pairs = _both_derivations(res, rules)
        assert pairs and all(rec == derived for rec, derived in pairs.values()), pairs
    assert _both_derivations(default, rules) == {
        "src/main/java/com/example/shop/boot/ShopWebApplication.java": (["src/main/resources"], ["src/main/resources"])}

# ---------------------------------------------------------------------------------------------------- integration
def _serve_and_get(war: Path, java: str, properties: dict[str, str], paths: list[str],
                   timeout: float = 120.0) -> tuple[dict[str, tuple[int, bytes]], str]:
    """`java -jar <war>` on a free local port; GET each path once the port answers; stop the process group.
    Returns ({path: (status, first bytes)}, end of the log); an empty dict when the application never listened."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log = war.parent / "sbmig-java-jar.log"
    args = [java, "-jar", str(war), f"--server.port={port}", "--server.address=127.0.0.1",
            *[f"--{k}={v}" for k, v in properties.items()]]
    with open(log, "wb") as out:
        proc = subprocess.Popen(args, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True)
    got: dict[str, tuple[int, bytes]] = {}
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                socket.create_connection(("127.0.0.1", port), 0.5).close()
                break
            except OSError:
                time.sleep(0.5)
        else:
            return got, log.read_text(encoding="utf-8", errors="replace")[-4000:]
        for path in paths:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=20) as r:
                    got[path] = (r.status, r.read(200))
            except urllib.error.HTTPError as e:
                got[path] = (e.code, e.read(200))
    finally:
        try:
            if hasattr(os, "killpg"):
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass
        finally:
            proc.wait()
    return got, log.read_text(encoding="utf-8", errors="replace")[-4000:]


@pytest.mark.integration
def test_the_upgraded_eclipse_layout_builds_and_serves_with_java_jar(tmp_path, monkeypatch):
    """The owners' view: the generated root is gone, `APP/` is built as before, `java -jar` on the war starts the
    application from the pom's source folder, every imported XML is in the war, and the dispatcher answers."""
    tools = ensure_installed()
    monkeypatch.setattr(boot_bom, "load_boot_bom_facts", REAL_BOM_FACTS)
    root = eclipse_shape(tmp_path / "proj")
    cfg = _cfg(tmp_path)
    rules = load_rules("Example", cfg.upgrade.overlay())
    summary = upgradable_summary(root, rules, core_match, "pom.xml")
    assert summary.upgradable, summary.reason
    found = build_facts(cfg, LocalLookup(), summary, rules, LOCAL_REPO)
    if found.problem:
        pytest.skip(f"the upgrade facts are not available here: {found.problem}")
    if found.bom_managed == 0:
        pytest.skip(f"the Spring Boot {BOOT_VERSION} BOM could not be read from the local repository")
    res = upgrade_project(root, rules, UpgradeOptions(framework="Example", core_match=core_match, facts=found.pom,
                                                      generated_root="pom.xml"))
    assert res.upgraded and res.errors == [], res.errors
    assert check_result(root, res, rules) == []
    apply_edits(root, res.edits, tmp_path / "aside", tmp_path / "apply.json").finish()
    (root / "pom.xml").unlink()                                          # what the run removes before delivery

    build(root / "APP", module="../DEV", tools=tools)
    assert (root / "DEV/target/classes/com/example/ledger/boot/LedgerWebApplication.class").is_file()
    wars = list((root / "DEV/target").glob("*.war"))
    assert len(wars) == 1, wars
    with zipfile.ZipFile(wars[0]) as z:
        names = set(z.namelist())
    for name in (*MOVED, "context-extra.xml", "application.properties"):
        assert f"WEB-INF/classes/{name}" in names, name
    got, log = _serve_and_get(wars[0], tools.java, H2, ["/list.mvc"])
    assert got.get("/list.mvc", (0, b""))[0] == 200, log
    assert b"ledger list" in got["/list.mvc"][1]
