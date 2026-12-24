"""Tests for sbmig.fwupgrade.pipeline: upgrade_project puts the wave-1 parts together, check_result is the wall.

The projects are written by hand into tmp_path (stand-in names: framework `Example`, group `com.example.fw`,
project classes `com.example.shop`). Nothing here runs Maven; tests/fwupgrade/test_pipeline_boot.py builds and starts
an upgraded project."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from lxml import etree

from sbmig.core.models import UpgradeInfo
from sbmig.fwupgrade.model import (
    EDIT_DELETE,
    EDIT_MOVE,
    EDIT_WRITE,
    Edit,
    Item,
    PomFacts,
    UpgradeOptions,
    UpgradeResult,
)
from sbmig.fwupgrade.pipeline import check_result, upgradable_summary, upgrade_project
from sbmig.fwupgrade.rules import load_rules
from sbmig.report import render_markdown
from tests.report.test_handover import make_report

FW = "com.example.fw"
CORE = "example-fw-core"
BOOT = "4.1.0"
TARGET = "2.0.0"
PASSWORD = "S3cr3t-Pa55w0rd!"
BEANS = ('<beans xmlns="http://www.springframework.org/schema/beans" '
         'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
         'xsi:schemaLocation="http://www.springframework.org/schema/beans '
         'https://www.springframework.org/schema/beans/spring-beans.xsd">\n')
DECL = '<?xml version="1.0" encoding="UTF-8"?>\n'


def core_match(g: str, a: str) -> bool:
    return a == CORE


def facts(**kw) -> PomFacts:
    base = dict(target_version=TARGET, boot_version=BOOT, java_version="21",
                managed=lambda g, a: (g, a) == ("org.springframework", "spring-webmvc"),
                web_starter=("org.springframework.boot", "spring-boot-starter-webmvc"))
    base.update(kw)
    return PomFacts(**base)


def options(**kw) -> UpgradeOptions:
    return UpgradeOptions(framework="Example", core_match=core_match, facts=kw.pop("facts", None) or facts(**kw))


@pytest.fixture
def rules():
    return load_rules("Example")


def write(root: Path, rel: str, text: str | bytes) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return p


def pom(artifact: str = "shop-web", *, packaging: str = "war", deps: str = "", modules: str = "",
        parent: str = "", version: str = "1.0.0") -> str:
    core = (f"<dependency><groupId>{FW}</groupId><artifactId>{CORE}</artifactId><version>{version}</version>"
            "</dependency>") if version else ""
    return (DECL + '<project xmlns="http://maven.apache.org/POM/4.0.0">\n  <modelVersion>4.0.0</modelVersion>\n'
            + (f"  {parent}\n" if parent else "")
            + f"  <groupId>com.example.shop</groupId>\n  <artifactId>{artifact}</artifactId>\n"
            + "  <version>1.0.0</version>\n"
            + f"  <packaging>{packaging}</packaging>\n"
            + (f"  <modules>{modules}</modules>\n" if modules else "")
            + f"  <dependencies>{core}{deps}</dependencies>\n</project>\n")


def servlet(name: str, pattern: str, params: str = "") -> str:
    return (f"  <servlet><servlet-name>{name}</servlet-name>"
            f"<servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class>{params}</servlet>\n"
            f"  <servlet-mapping><servlet-name>{name}</servlet-name><url-pattern>{pattern}</url-pattern>"
            "</servlet-mapping>\n")


def web_xml(body: str) -> str:
    return DECL + '<web-app xmlns="https://jakarta.ee/xml/ns/jakartaee" version="6.0">\n' + body + "</web-app>\n"


MVC = (DECL + BEANS
       + '  <bean id="urlMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
       + '    <property name="mappings"><props><prop key="/*.mvc">simpleController</prop></props></property>\n'
       + "  </bean>\n"
       + f'  <bean id="simpleController" class="{FW}.mvc.ExampleSimpleController"/>\n'
       + '  <bean id="viewResolver" class="org.springframework.web.servlet.view.InternalResourceViewResolver">\n'
       + '    <property name="prefix" value="/WEB-INF/jsp/"/>\n    <property name="suffix" value=".jsp"/>\n'
       + "  </bean>\n</beans>\n")
JSON = (DECL + BEANS
        + '  <bean id="jsonMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
        + '    <property name="mappings"><props><prop key="/*.json">jsonController</prop></props></property>\n'
        + "  </bean>\n"
        + f'  <bean id="jsonController" class="{FW}.mvc.ExampleJsonController"/>\n'
        + '  <bean id="beanNameViewResolver" class="org.springframework.web.servlet.view.BeanNameViewResolver"/>\n'
        + '  <bean id="jsonView" class="org.springframework.web.servlet.view.json.MappingJackson2JsonView"/>\n'
        + "</beans>\n")
CORE_BEANS = (f'  <bean id="cacheManager" class="{FW}.cache.ExampleEhCacheManager"/>\n'
              f'  <bean id="serviceLoader" class="{FW}.service.ExampleServiceLoader"/>\n'
              f'  <bean id="serviceManager" class="{FW}.service.ExampleServiceManagerImpl">\n'
              '    <property name="cacheManager" ref="cacheManager"/>\n'
              '    <property name="serviceLoader" ref="serviceLoader"/>\n  </bean>\n')
QUERY_BEANS = (f'  <bean id="queryLoader" class="{FW}.query.ExampleQueryLoader"/>\n'
               f'  <bean id="queryManager" class="{FW}.query.ExampleQueryManagerImpl">\n'
               '    <property name="cacheManager" ref="cacheManager"/>\n'
               '    <property name="queryLoader" ref="queryLoader"/>\n  </bean>\n')
DAO_BEANS = (f'  <bean id="shopDao" class="{FW}.dao.ExampleJdbcDao">\n'
             '    <property name="dataSource" ref="shopDataSource"/>\n'
             '    <property name="queryManager" ref="queryManager"/>\n  </bean>\n'
             f'  <bean id="transactionManager" class="{FW}.tx.ExampleDataSourceTransactionManager">\n'
             '    <property name="dataSource" ref="shopDataSource"/>\n  </bean>\n')


def datasource(password: str = "${db.password}", cls: str = "org.apache.commons.dbcp.BasicDataSource",
               extra: str = "") -> str:
    return (f'  <bean id="shopDataSource" class="{cls}" destroy-method="close">\n'
            '    <property name="driverClassName" value="${db.driver}"/>\n'
            '    <property name="url" value="${db.url}"/>\n'
            '    <property name="username" value="${db.user}"/>\n'
            f'    <property name="password" value="{password}"/>\n{extra}  </bean>\n')


def context(*parts: str) -> str:
    return DECL + BEANS + "".join(parts) + "</beans>\n"


def classic(root: Path, *, json: bool = True, ds: str | None = None, core: str = CORE_BEANS,
            web_body: str = "", pom_text: str | None = None) -> Path:
    """U1: a classic war with an mvc and a json dispatcher, default core beans, a dbcp datasource with
    placeholders, a DAO and a transaction bean."""
    write(root, "pom.xml", pom_text or pom())
    body = servlet("action", "*.mvc") + (servlet("json", "*.json") if json else "") + web_body
    write(root, "src/main/webapp/WEB-INF/web.xml", web_xml(body))
    write(root, "src/main/webapp/WEB-INF/action-servlet.xml", MVC)
    if json:
        write(root, "src/main/webapp/WEB-INF/json-servlet.xml", JSON)
    write(root, "src/main/resources/applicationContext.xml",
          context(core, ds if ds is not None else datasource(), QUERY_BEANS, DAO_BEANS))
    write(root, "src/main/java/com/example/shop/web/OrderService.java",
          "package com.example.shop.web;\n\npublic class OrderService {}\n")
    return root


def run(root: Path, rules, **kw) -> UpgradeResult:
    return upgrade_project(root, rules, options(**kw))


def by_path(res: UpgradeResult) -> dict[str, Edit]:
    out: dict[str, Edit] = {}
    for e in res.edits:
        out[e.path] = e
        if e.kind == EDIT_MOVE:
            out[e.dest] = e
    return out


def data_of(res: UpgradeResult, rel: str) -> bytes:
    e = by_path(res)[rel]
    assert e.kind in (EDIT_WRITE, EDIT_MOVE)
    return e.data


def props_of(res: UpgradeResult, rel: str = "src/main/resources/application.properties") -> dict[str, str]:
    out: dict[str, str] = {}
    for line in data_of(res, rel).decode("utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            out[k] = v
    return out


def codes(res: UpgradeResult) -> list[str]:
    return [i.code for i in res.items]


def apply(root: Path, res: UpgradeResult) -> None:
    """A plain writer for the tests (the run uses sbmig.loop.upgrade.apply_edits)."""
    for e in res.edits:
        if e.kind == EDIT_WRITE:
            write(root, e.path, e.data)
        elif e.kind == EDIT_MOVE:
            write(root, e.dest, e.data)
            (root / e.path).unlink()
        else:
            (root / e.path).unlink()


APP = "src/main/java/com/example/shop/ShopWebApplication.java"


# ---------------------------------------------------------------- section 3 decisions


def test_not_a_framework_project_is_left_alone(tmp_path, rules):
    write(tmp_path, "pom.xml", pom(version=""))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", web_xml(""))
    res = run(tmp_path, rules)
    assert not res.upgraded and res.edits == [] and "no pom" in res.reason
    assert not upgradable_summary(tmp_path, rules, core_match).framework


def test_already_boot_style_on_the_target_is_not_upgraded(tmp_path):
    """U11: Boot style, no web.xml, the target version already."""
    rules = load_rules("Example", {"upgrade": {"version": TARGET}})
    write(tmp_path, "pom.xml", pom(version=TARGET))
    write(tmp_path, "src/main/java/com/example/shop/App.java",
          "package com.example.shop;\n@org.springframework.boot.autoconfigure.SpringBootApplication\nclass App {}\n")
    res = run(tmp_path, rules)
    assert not res.upgraded and res.edits == [] and "Boot style" in res.reason


def test_no_facts_is_an_error(tmp_path, rules):
    classic(tmp_path)
    res = upgrade_project(tmp_path, rules, UpgradeOptions(framework="Example", core_match=core_match))
    assert not res.upgraded and res.errors and res.edits == []


def test_core_without_a_release_at_the_target_changes_nothing(tmp_path, rules):
    """U9 inside the pipeline: nothing is planned (the intake stops before calling it)."""
    classic(tmp_path)
    res = run(tmp_path, rules, published=lambda g, a: a != CORE)
    assert not res.upgraded and res.edits == [] and codes(res) == ["REMOVED_MODULE"]


def test_edits_that_come_out_empty_are_not_an_upgrade(tmp_path, rules, monkeypatch):
    from sbmig.fwupgrade import pipeline
    write(tmp_path, "pom.xml", pom())
    monkeypatch.setattr(pipeline.pomplan, "plan_poms", lambda *a, **k: pipeline.pomplan.PomPlan())
    res = run(tmp_path, rules)
    assert not res.upgraded and res.edits == [] and res.reason.startswith("nothing to change")


# ---------------------------------------------------------------- U1, U2


def test_a_classic_war_is_upgraded(tmp_path, rules):
    classic(tmp_path)
    res = run(tmp_path, rules)
    assert res.upgraded and res.errors == [] and check_result(tmp_path, res) == []
    edits = by_path(res)
    for gone in ("src/main/webapp/WEB-INF/web.xml", "src/main/webapp/WEB-INF/action-servlet.xml",
                 "src/main/webapp/WEB-INF/json-servlet.xml"):
        assert edits[gone].kind == EDIT_DELETE
    ctx = data_of(res, "src/main/resources/applicationContext.xml").decode()
    assert '<alias name="dataSource" alias="shopDataSource"/>' in ctx
    assert 'id="shopDao"' in ctx and 'id="transactionManager"' in ctx
    for core_id in ("cacheManager", "serviceLoader", "serviceManager", "queryLoader", "queryManager"):
        assert f'id="{core_id}"' not in ctx
    p = props_of(res)
    assert p["spring.datasource.url"] == "${db.url}" and p["spring.datasource.password"] == "${db.password}"
    assert p["example.web.mvc.url-pattern"] == "*.mvc" and p["example.web.json.url-pattern"] == "*.json"
    assert p["spring.mvc.view.prefix"] == "/WEB-INF/jsp/" and p["spring.mvc.view.suffix"] == ".jsp"
    assert "example.web.json.enabled" not in p and "spring.autoconfigure.exclude" not in p
    app = data_of(res, APP).decode()
    assert '"classpath:applicationContext.xml"' in app and "extends SpringBootServletInitializer" in app
    assert res.kept_xml == ["classpath:applicationContext.xml"]
    assert res.from_version == "1.0.0" and res.to_version == TARGET and res.boot_version == BOOT
    assert res.modules == [{"path": ".", "web": "true", "packaging": "war", "from_version": "1.0.0",
                            "boot_style": "false", "changed": "true", "edited": "true"}]
    assert {"XML_BEANS_KEPT", "CONFIG_PATH"} <= set(codes(res))
    assert b"spring-boot-starter-jdbc" in data_of(res, "pom.xml")     # the datasource moved (P5)
    assert res.counts["files_removed"] == 3 and res.counts["beans_removed"] == 6
    assert res.counts["dispatcher_files"] == 2 and res.counts["poms"] == 1
    assert set(res.removed) == {"src/main/webapp/WEB-INF/web.xml", "src/main/webapp/WEB-INF/action-servlet.xml",
                                "src/main/webapp/WEB-INF/json-servlet.xml"}


def test_the_module_row_holds_the_packaging_after_the_upgrade(tmp_path, rules):
    """A web module that was a jar becomes an executable WAR: the row, and both reports made from it, say `war`."""
    classic(tmp_path)
    write(tmp_path, "pom.xml", (tmp_path / "pom.xml").read_text(encoding="utf-8").replace(
        "<packaging>war</packaging>", "<packaging>jar</packaging>"))
    res = run(tmp_path, rules)
    assert res.upgraded and b"<packaging>war</packaging>" in data_of(res, "pom.xml")
    assert [m["packaging"] for m in res.modules] == ["war"]
    info = UpgradeInfo(upgraded=True, framework="Example", from_version=res.from_version, to_version=res.to_version,
                       boot_version=res.boot_version, modules=res.modules, removed=res.removed)
    report = make_report(upgrade=info)
    assert "`.` (made a Spring Boot application, war)" in render_markdown(report, "en")
    assert "| `.` | Spring Boot 애플리케이션으로 바꿈 | `war` |" in render_markdown(report, "ko")


def test_a_pom_without_packaging_reads_war_too_and_a_library_module_stays_jar(tmp_path, rules):
    lib = write(tmp_path, "batch/pom.xml", pom("shop-batch", packaging="jar"))
    write(tmp_path, "pom.xml", pom("shop-all", packaging="pom", version="",
                                   modules="<module>web</module><module>batch</module>"))
    classic(tmp_path / "web")
    web = tmp_path / "web/pom.xml"
    web.write_text(web.read_text(encoding="utf-8").replace("<packaging>war</packaging>", ""), encoding="utf-8")
    write(tmp_path, "batch/src/main/java/com/example/shop/batch/Job.java",
          "package com.example.shop.batch;\n\npublic class Job {}\n")
    res = run(tmp_path, rules)
    assert lib.is_file() and res.upgraded
    assert {m["path"]: m["packaging"] for m in res.modules} == {".": "pom", "batch": "jar", "web": "war"}


def test_items_the_pipeline_words_hold_names_only(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/resources/service/find-service.xml",
          '<service><activity class="com.example.fw.mongo.ExampleMongoFind"/></service>\n')
    res = run(tmp_path, rules)
    got = {i.code: (i.file, i.what) for i in res.items if i.code in ("CONFIG_PATH", "XML_BEANS_KEPT", "MONGO_OPTIONAL")}
    assert got == {"CONFIG_PATH": ("", "example.properties"),
                   "XML_BEANS_KEPT": ("src/main/resources/applicationContext.xml", "shopDao, transactionManager"),
                   "MONGO_OPTIONAL": ("src/main/resources/service/find-service.xml", "ExampleMongoFind")}
    assert check_result(tmp_path, res) == []


def test_many_kept_beans_end_with_a_count(tmp_path, rules):
    beans = "".join(f'  <bean id="b{i:02d}" class="com.example.shop.web.OrderService"/>\n' for i in range(25))
    classic(tmp_path)
    write(tmp_path, "src/main/resources/applicationContext.xml", context(CORE_BEANS, beans))
    it = next(i for i in run(tmp_path, rules).items if i.code == "XML_BEANS_KEPT")
    assert it.what.startswith("b00, b01, ") and it.what.endswith(", +5")


def test_only_mvc_switches_json_off(tmp_path, rules):
    classic(tmp_path, json=False)
    p = props_of(run(tmp_path, rules))
    assert p["example.web.json.enabled"] == "false" and p["example.web.mvc.url-pattern"] == "*.mvc"


def test_same_input_same_bytes(tmp_path, rules):
    classic(tmp_path / "a")
    classic(tmp_path / "b")
    ra, rb = run(tmp_path / "a", rules), run(tmp_path / "b", rules)
    assert [(e.kind, e.path, e.dest, e.data) for e in ra.edits] == [(e.kind, e.path, e.dest, e.data) for e in rb.edits]


def test_no_datasource_excludes_the_autoconfiguration(tmp_path, rules):
    classic(tmp_path, ds="")
    (tmp_path / "src/main/resources/applicationContext.xml").write_text(context(CORE_BEANS), encoding="utf-8")
    res = run(tmp_path, rules)
    assert "DataSourceAutoConfiguration" in props_of(res)["spring.autoconfigure.exclude"]
    assert b"spring-boot-starter-jdbc" not in data_of(res, "pom.xml")


# ---------------------------------------------------------------- U3, U4, U14


def test_literal_password_stays_in_its_bean_and_nowhere_else(tmp_path, rules):
    ds = datasource(password=PASSWORD)
    classic(tmp_path, ds=ds)
    before = (tmp_path / "src/main/resources/applicationContext.xml").read_bytes()
    res = run(tmp_path, rules)
    assert res.upgraded and check_result(tmp_path, res) == []
    assert any(i.code == "DATASOURCE_KEPT" for i in res.items)
    p = props_of(res)
    assert not any(k.startswith("spring.datasource.") for k in p)
    ctx = data_of(res, "src/main/resources/applicationContext.xml")
    # the bean is unchanged: the pool class is never renamed (docs/FW-UPGRADE.md section 7)
    assert ds.encode() in ctx and PASSWORD.encode() in before
    for e in res.edits:
        if e.path != "src/main/resources/applicationContext.xml":
            assert PASSWORD.encode() not in e.data, e.path
    text = repr([*res.items, res.counts, res.errors, res.reason, res.kept_xml])
    assert PASSWORD not in text


def test_core_bean_with_an_extra_property_is_kept(tmp_path, rules):
    core = CORE_BEANS.replace('<bean id="cacheManager" class="com.example.fw.cache.ExampleEhCacheManager"/>',
                              '<bean id="cacheManager" class="com.example.fw.cache.ExampleEhCacheManager">'
                              '<property name="configLocation" value="cache/shop.xml"/></bean>')
    classic(tmp_path, core=core)
    res = run(tmp_path, rules)
    assert any(i.code == "CORE_BEAN_KEPT" and "cacheManager" in i.what for i in res.items)
    assert b'id="cacheManager"' in data_of(res, "src/main/resources/applicationContext.xml")


def test_a_dbcp_pool_that_stays_keeps_its_class_and_properties(tmp_path, rules):
    classic(tmp_path, ds=datasource(password=PASSWORD,
                                    extra='    <property name="maxActive" value="20"/>\n'))
    ctx = data_of(run(tmp_path, rules), "src/main/resources/applicationContext.xml").decode()
    assert "org.apache.commons.dbcp.BasicDataSource" in ctx and 'name="maxActive"' in ctx
    assert "dbcp2" not in ctx and "maxTotal" not in ctx


# ---------------------------------------------------------------- U5, U6, U7


def test_dispatcher_with_an_interceptor_is_carried_and_imported(tmp_path, rules):
    classic(tmp_path)
    extra = MVC.replace("</beans>", '  <bean id="authInterceptor" class="com.example.shop.web.AuthInterceptor"/>\n'
                                    '  <bean id="adminController" class="com.example.shop.web.AdminController"/>\n'
                                    "</beans>")
    write(tmp_path, "src/main/webapp/WEB-INF/action-servlet.xml", extra)
    res = run(tmp_path, rules)
    carried = [i for i in res.items if i.code == "DISPATCHER_CARRIED"]
    assert len(carried) == 1 and "authInterceptor" in carried[0].what and "adminController" in carried[0].what
    dest = carried[0].file
    assert dest == "src/main/resources/action-servlet.xml"
    rest = data_of(res, dest).decode()
    assert "authInterceptor" in rest and "simpleController" not in rest
    assert f'"classpath:{dest.rsplit("/", 1)[-1]}"' in data_of(res, APP).decode()
    assert by_path(res)["src/main/webapp/WEB-INF/action-servlet.xml"].kind == EDIT_MOVE     # moved, not removed
    assert check_result(tmp_path, res) == []


def test_carried_dispatcher_does_not_overwrite_an_existing_file(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/webapp/WEB-INF/action-servlet.xml",
          MVC.replace("</beans>", '  <bean id="authInterceptor" class="com.example.shop.web.Auth"/>\n</beans>'))
    write(tmp_path, "src/main/resources/action-servlet.xml", "owner's own file\n")
    res = run(tmp_path, rules)
    carried = next(i for i in res.items if i.code == "DISPATCHER_CARRIED")
    assert carried.file == "src/main/resources/action-servlet-2.xml"
    assert "src/main/resources/action-servlet.xml" not in by_path(res)
    assert '"classpath:action-servlet-2.xml"' in data_of(res, APP).decode()


def test_filter_and_listener_are_registered_in_order(tmp_path, rules):
    body = ("  <listener><listener-class>com.example.shop.web.StartupListener</listener-class></listener>\n"
            "  <filter><filter-name>audit</filter-name><filter-class>com.example.shop.web.AuditFilter</filter-class>"
            "</filter>\n  <filter-mapping><filter-name>audit</filter-name><url-pattern>/*</url-pattern>"
            "</filter-mapping>\n"
            "  <filter><filter-name>trace</filter-name><filter-class>com.example.shop.web.TraceFilter</filter-class>"
            "</filter>\n  <filter-mapping><filter-name>trace</filter-name><url-pattern>/*</url-pattern>"
            "</filter-mapping>\n")
    classic(tmp_path, web_body=body)
    res = run(tmp_path, rules)
    reg = data_of(res, "src/main/java/com/example/shop/boot/WebXmlRegistrations.java").decode()
    assert reg.index("AuditFilter") < reg.index("TraceFilter") and "StartupListener" in reg
    assert res.counts["registrations"] >= 3


def test_module_without_web_xml_gets_fixes_only(tmp_path, rules):
    parent = "<parent><groupId>com.example.shop</groupId><artifactId>shop</artifactId><version>1.0.0</version></parent>"
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", version="",
                                   modules="<module>shop-web</module><module>shop-batch</module>"))
    classic(tmp_path / "shop-web", pom_text=pom("shop-web", parent=parent))
    write(tmp_path, "shop-batch/pom.xml", pom("shop-batch", packaging="jar", parent=parent))
    write(tmp_path, "shop-batch/src/main/resources/batch-context.xml",
          context('  <bean id="ds" class="org.apache.commons.dbcp.BasicDataSource">'
                  '<property name="maxActive" value="5"/></bean>\n'))
    res = run(tmp_path, rules)
    assert any(i.code == "NOT_WEB" and i.file == "shop-batch/pom.xml" for i in res.items)
    assert "shop-batch/src/main/resources/batch-context.xml" not in by_path(res)   # nothing to fix there
    assert not any(e.path.startswith("shop-batch/src/main/java") for e in res.edits)
    assert "shop-web/src/main/java/com/example/shop/ShopWebApplication.java" in by_path(res)
    assert {m["path"]: m["web"] for m in res.modules} == {".": "false", "shop-web": "true", "shop-batch": "false"}
    assert check_result(tmp_path, res) == []


# ---------------------------------------------------------------- root context files


LISTENER = ("  <context-param><param-name>contextConfigLocation</param-name>"
            "<param-value>{loc}</param-value></context-param>\n"
            "  <listener><listener-class>org.springframework.web.context.ContextLoaderListener</listener-class>"
            "</listener>\n")


def test_webinf_context_files_move_and_their_imports_follow(tmp_path, rules):
    classic(tmp_path, web_body=LISTENER.format(loc="/WEB-INF/config/root-context.xml"))
    write(tmp_path, "src/main/webapp/WEB-INF/config/root-context.xml",
          context('  <import resource="dao-context.xml"/>\n',
                  '  <bean id="orderService" class="com.example.shop.web.OrderService"/>\n'))
    write(tmp_path, "src/main/webapp/WEB-INF/config/dao-context.xml",
          context('  <bean id="orderDao" class="com.example.shop.web.OrderService"/>\n'))
    res = run(tmp_path, rules)
    edits = by_path(res)
    root_e = edits["src/main/webapp/WEB-INF/config/root-context.xml"]
    assert root_e.kind == EDIT_MOVE and root_e.dest == "src/main/resources/config/root-context.xml"
    assert edits["src/main/webapp/WEB-INF/config/dao-context.xml"].dest == "src/main/resources/config/dao-context.xml"
    assert b'<import resource="classpath:config/dao-context.xml"/>' in root_e.data
    app = data_of(res, APP).decode()
    # only the files no other file imports: Spring loads the imported one through its <import>
    assert '"classpath:config/root-context.xml"' in app and "dao-context" not in app
    assert '"classpath:applicationContext.xml"' in app
    assert check_result(tmp_path, res) == []


def test_a_taken_name_gets_the_webinf_prefix(tmp_path, rules):
    classic(tmp_path, web_body=LISTENER.format(loc="/WEB-INF/root.xml"))
    write(tmp_path, "src/main/webapp/WEB-INF/root.xml",
          context('  <bean id="orderService" class="com.example.shop.web.OrderService"/>\n'))
    write(tmp_path, "src/main/resources/root.xml", "<other/>\n")
    res = run(tmp_path, rules)
    assert by_path(res)["src/main/webapp/WEB-INF/root.xml"].dest == "src/main/resources/webinf-root.xml"
    assert '"classpath:webinf-root.xml"' in data_of(res, APP).decode()


@pytest.mark.parametrize("loc,want", [
    ("/WEB-INF/*-context.xml", "not-resolved: /WEB-INF/*-context.xml"),          # a pattern that matches nothing
    ("${ctx.location}", "placeholder-location: contextConfigLocation"),             # never the value
    ("/WEB-INF/missing.xml", "not-resolved: /WEB-INF/missing.xml"),
    ("file:/etc/app.xml", "context-location-refused"),                              # webplan refuses it itself
    ("../../outside.xml", "context-location-refused"),
])
def test_an_unresolvable_location_is_an_item_never_a_guess(tmp_path, rules, loc, want):
    classic(tmp_path, web_body=LISTENER.format(loc=loc))
    res = run(tmp_path, rules)
    assert any(i.code == "WEB_FOLLOWUP" and i.file.endswith("web.xml") and i.what == want for i in res.items)
    # a placeholder location is imported as written
    assert res.kept_xml == ["classpath:applicationContext.xml"] + ([loc] if "${" in loc else [])
    assert check_result(tmp_path, res) == []


def _ds_unknown_project(root, loc):
    """A root context whose datasource and query beans would be judged without the file a location names."""
    classic(root, web_body=LISTENER.format(loc=loc))
    write(root, "src/main/resources/applicationContext.xml", context(CORE_BEANS, QUERY_BEANS))


@pytest.mark.parametrize("loc", ["/WEB-INF/missing.xml", "classpath:elsewhere-context.xml"])
def test_an_unresolved_root_location_makes_the_datasource_unknown(tmp_path, rules, loc):
    """The datasource state is unknown, so no "no datasource" exclusion is written and the query beans
    stay."""
    _ds_unknown_project(tmp_path, loc)
    res = run(tmp_path, rules)
    props = data_of(res, "src/main/resources/application.properties").decode()
    assert "spring.autoconfigure.exclude" not in props
    ctx = data_of(res, "src/main/resources/applicationContext.xml").decode()
    assert 'id="queryManager"' in ctx
    assert check_result(tmp_path, res) == []


def test_a_classpath_location_outside_the_module_is_imported_as_written(tmp_path, rules):
    _ds_unknown_project(tmp_path, "classpath:elsewhere-context.xml")
    res = run(tmp_path, rules)
    assert any(i.code == "WEB_FOLLOWUP" and i.what == "outside-module: classpath:elsewhere-context.xml"
               for i in res.items)
    assert '"classpath:elsewhere-context.xml"' in data_of(res, APP).decode()
    assert "classpath:elsewhere-context.xml" in res.kept_xml and check_result(tmp_path, res) == []


def test_a_wildcard_root_location_reads_every_match(tmp_path, rules):
    """A classpath pattern goes into @ImportResource as written (it may match files of
    other modules and jars); the matches inside the module are read and edited in place, not imported by name; the
    datasource does not move and the query beans stay."""
    classic(tmp_path, web_body=LISTENER.format(loc="classpath*:spring/context-*.xml"))
    (tmp_path / "src/main/resources/applicationContext.xml").unlink()
    write(tmp_path, "src/main/resources/spring/context-main.xml",
          context(CORE_BEANS, datasource(), QUERY_BEANS, DAO_BEANS))
    write(tmp_path, "src/main/resources/spring/context-extra.xml",
          context('  <bean id="orderService" class="com.example.shop.web.OrderService"/>\n'))
    write(tmp_path, "src/main/resources/spring/other.xml", context())
    res = run(tmp_path, rules)
    app = data_of(res, APP).decode()
    assert '"classpath*:spring/context-*.xml"' in app
    assert "context-main.xml" not in app and "context-extra.xml" not in app and "other.xml" not in app
    main = data_of(res, "src/main/resources/spring/context-main.xml").decode()
    assert 'id="serviceManager"' not in main                       # edited in place
    assert 'id="shopDataSource"' in main and 'id="queryManager"' in main   # the datasource state is unknown
    assert not any(k.startswith("spring.datasource.") for k in props_of(res))
    assert any(i.code == "WEB_FOLLOWUP" and i.what == "pattern-as-written: classpath*:spring/context-*.xml"
               for i in res.items)
    assert check_result(tmp_path, res) == []


def test_a_webapp_pattern_resolves_to_the_files_which_move(tmp_path, rules):
    classic(tmp_path, web_body=LISTENER.format(loc="/WEB-INF/spring/*-context.xml"))
    write(tmp_path, "src/main/webapp/WEB-INF/spring/a-context.xml",
          context('  <bean id="aBean" class="com.example.shop.web.OrderService"/>\n'))
    res = run(tmp_path, rules)
    assert by_path(res)["src/main/webapp/WEB-INF/spring/a-context.xml"].dest == "src/main/resources/spring/a-context.xml"
    assert '"classpath:spring/a-context.xml"' in data_of(res, APP).decode()


def test_a_wildcard_dispatcher_location_reads_every_match(tmp_path, rules):
    classic(tmp_path, json=False)
    web = web_xml(servlet("action", "*.mvc", "<init-param><param-name>contextConfigLocation</param-name>"
                                              "<param-value>/WEB-INF/mvc/*.xml</param-value></init-param>"))
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", web)
    write(tmp_path, "src/main/webapp/WEB-INF/mvc/a.xml", MVC)
    write(tmp_path, "src/main/webapp/WEB-INF/mvc/b.xml",
          context('  <bean id="authInterceptor" class="com.example.shop.web.Auth"/>\n'))
    res = run(tmp_path, rules)
    assert props_of(res)["example.web.mvc.url-pattern"] == "*.mvc"
    assert any(i.code == "DISPATCHER_CARRIED" and "authInterceptor" in i.what for i in res.items)
    assert check_result(tmp_path, res) == []


def test_imports_that_cannot_be_resolved(tmp_path, rules):
    """A classpath import outside the module is left as written without an item; a relative one that
    names no file is an item."""
    classic(tmp_path)
    p = tmp_path / "src/main/resources/applicationContext.xml"
    p.write_text(p.read_text().replace(BEANS, BEANS + '  <import resource="classpath*:module/*.xml"/>\n'
                                       '  <import resource="classpath:core-context.xml"/>\n'
                                       '  <import resource="gone.xml"/>\n'), encoding="utf-8")
    res = run(tmp_path, rules)
    fol = [i.what for i in res.items if i.code == "WEB_FOLLOWUP" and i.file.endswith("applicationContext.xml")]
    assert fol == ["not-resolved: gone.xml"]
    ctx = data_of(res, "src/main/resources/applicationContext.xml").decode()
    assert '<import resource="classpath:core-context.xml"/>' in ctx
    assert '<import resource="classpath*:module/*.xml"/>' in ctx
    assert check_result(tmp_path, res) == []


def test_moved_files_are_not_in_removed(tmp_path, rules):
    """`removed` holds only files that are gone, `moved` the new paths."""
    classic(tmp_path, web_body=LISTENER.format(loc="/WEB-INF/root.xml"))
    write(tmp_path, "src/main/webapp/WEB-INF/root.xml",
          context('  <bean id="orderService" class="com.example.shop.web.OrderService"/>\n'))
    res = run(tmp_path, rules)
    assert "src/main/webapp/WEB-INF/root.xml" not in res.removed
    assert res.moved == ["src/main/resources/root.xml"]
    assert "src/main/webapp/WEB-INF/web.xml" in res.removed


def test_an_application_yml_beside_the_properties_is_an_item(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/resources/application.yml", "spring:\n  mvc:\n    view:\n      prefix: /x/\n")
    res = run(tmp_path, rules)
    assert [(i.file, i.what) for i in res.items if "yaml" in i.what] == [
        ("src/main/resources/application.yml", "yaml-overridden: application.yml")]


def _spy_pom_facts(monkeypatch) -> dict:
    from sbmig.fwupgrade import pipeline
    seen: dict = {}
    real = pipeline.pomplan.plan_poms

    def spy(root, summary, rules_, facts):
        seen["kept"] = {k: set(v) for k, v in (getattr(facts, "kept_libraries", None) or {}).items()}
        return real(root, summary, rules_, facts)
    monkeypatch.setattr(pipeline.pomplan, "plan_poms", spy)
    return seen


def test_the_libraries_of_kept_classes_reach_the_pom_facts(tmp_path, rules, monkeypatch):
    """docs/FW-UPGRADE.md section 7 / P7: a kept pool bean keeps its class, so its library must stay on the
    classpath; the module's kept XML names it through `boot.kept_class_libraries`."""
    seen = _spy_pom_facts(monkeypatch)
    classic(tmp_path, ds=datasource(password=PASSWORD))            # the datasource stays in the XML
    run(tmp_path, rules)
    assert seen["kept"] == {".": {"commons-dbcp:commons-dbcp"}}


def test_a_symlinked_context_file_is_unreadable_and_left_alone(tmp_path, rules):
    classic(tmp_path, web_body=LISTENER.format(loc="/WEB-INF/root.xml"))
    write(tmp_path, "elsewhere/root.xml", context('  <bean id="x" class="com.example.shop.web.OrderService"/>\n'))
    os.symlink(tmp_path / "elsewhere/root.xml", tmp_path / "src/main/webapp/WEB-INF/root.xml")
    res = run(tmp_path, rules)
    assert any(i.code == "UNREADABLE" and i.file.endswith("WEB-INF/root.xml") for i in res.items)
    assert "src/main/webapp/WEB-INF/root.xml" not in by_path(res)
    assert check_result(tmp_path, res) == []


def test_an_unreadable_web_xml_stops_the_upgrade(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", "<web-app><unclosed></web-app>")
    res = run(tmp_path, rules)
    assert res.errors and any(i.code == "UNREADABLE" for i in res.items)


# ---------------------------------------------------------------- properties


def test_an_existing_properties_file_keeps_its_lines(tmp_path, rules):
    classic(tmp_path)
    old = b"# owners\nspring.datasource.url = jdbc:h2:mem:own\nserver.port: 8081\n"
    write(tmp_path, "src/main/resources/application.properties", old)
    res = run(tmp_path, rules)
    new = data_of(res, "src/main/resources/application.properties")
    assert new.startswith(old) and new.count(b"spring.datasource.url") == 1
    assert any(i.code == "WEB_FOLLOWUP" and "spring.datasource.url" in i.what for i in res.items)


def test_a_key_from_two_parts_is_written_once(tmp_path, rules):
    classic(tmp_path)
    p = tmp_path / "src/main/resources/applicationContext.xml"
    p.write_text(p.read_text().replace(
        '<property name="serviceLoader" ref="serviceLoader"/>',
        '<property name="serviceLoader" ref="serviceLoader"/><property name="preloading" value="true"/>'),
        encoding="utf-8")
    res = run(tmp_path, rules)
    text = data_of(res, "src/main/resources/application.properties").decode()
    assert text.count("example.service.preloading=") == 1


# ---------------------------------------------------------------- whole tree


def test_xmlns_with_a_base(tmp_path):
    """U13: the root element gets the namespace, nothing else changes."""
    rules = load_rules("Example", {"xmlns": {"base": "http://www.example.invalid/examplefw"}})
    classic(tmp_path)
    svc = b'<?xml version="1.0" encoding="UTF-8"?>\n<!-- c -->\n<service id="order">\n  <x a="1"/>\n</service>\n'
    write(tmp_path, "src/main/resources/service/order-service.xml", svc)
    write(tmp_path, "src/main/resources/query/order.example_sql", b"<queryMap><q id='a'/></queryMap>\n")
    res = run(tmp_path, rules)
    new = data_of(res, "src/main/resources/service/order-service.xml")
    assert new == svc.replace(b'<service id', b'<service xmlns="http://www.example.invalid/examplefw/service" id')
    assert b'xmlns="http://www.example.invalid/examplefw/query"' in data_of(
        res, "src/main/resources/query/order.example_sql")
    assert res.counts["namespaces"] == 2 and "XMLNS" not in codes(res)


def test_xmlns_without_a_base_is_one_item(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/resources/service/order-service.xml", "<service/>\n")
    write(tmp_path, "src/main/resources/service/pay-service.xml", "<service/>\n")
    res = run(tmp_path, rules)
    xm = [i for i in res.items if i.code == "XMLNS"]
    assert len(xm) == 1 and xm[0].what == "service: 2"
    assert "src/main/resources/service/order-service.xml" not in by_path(res)


def test_logback_and_mongo(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/resources/logback.xml",
          '<configuration><logger name="a"><level value="DEBUG"/></logger></configuration>\n')
    write(tmp_path, "src/main/resources/service/find-service.xml",
          '<service><activity class="com.example.fw.mongo.ExampleMongoFind"/></service>\n')
    res = run(tmp_path, rules)
    assert b'<logger name="a" level="DEBUG"/>' in data_of(res, "src/main/resources/logback.xml")
    assert res.counts["logback_fixes"] == 1
    assert any(i.code == "MONGO_OPTIONAL" and i.file.endswith("find-service.xml") for i in res.items)


def test_hostile_files_are_skipped_in_time(tmp_path, rules):
    """U15 through the pipeline: an entity bomb, a huge file and a FIFO do not stop it."""
    classic(tmp_path)
    bomb = ('<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaaaaaaaa">'
            + "".join(f'<!ENTITY a{i} "{"&a;" * 10 if i == 0 else f"&a{i-1};" * 10}">' for i in range(8))
            + ']><service>&a7;</service>')
    write(tmp_path, "src/main/resources/service/bomb-service.xml", bomb)
    write(tmp_path, "src/main/resources/service/huge-service.xml", b"<service>" + b"x" * (5 * 1024 * 1024) + b"</service>")
    if hasattr(os, "mkfifo"):
        os.mkfifo(tmp_path / "src/main/resources/service/fifo-service.xml")
    t0 = time.monotonic()
    res = run(tmp_path, rules)
    assert time.monotonic() - t0 < 10
    assert res.upgraded and any(i.code == "UNREADABLE" and "huge" in i.file for i in res.items)
    assert check_result(tmp_path, res) == []


# ---------------------------------------------------------------- generated sources really are Java / XML


def test_written_xml_parses(tmp_path, rules):
    classic(tmp_path)
    res = run(tmp_path, rules)
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    for e in res.edits:
        if e.kind != EDIT_DELETE and e.path.endswith(".xml"):
            etree.fromstring(e.data, parser)


# ---------------------------------------------------------------- check_result


def _res(*edits: Edit, items: list[Item] | None = None) -> UpgradeResult:
    return UpgradeResult(upgraded=True, edits=list(edits), items=list(items or []))


def test_check_result_two_edits_on_one_path(tmp_path):
    write(tmp_path, "a.xml", "<a/>")
    probs = check_result(tmp_path, _res(Edit(EDIT_WRITE, "a.xml", b"1"), Edit(EDIT_DELETE, "a.xml")))
    assert any("the planned changes edit a.xml 2 times" in p for p in probs)


def test_check_result_paths_outside_and_through_links(tmp_path):
    (tmp_path / "real").mkdir()
    os.symlink(tmp_path / "real", tmp_path / "link")
    probs = check_result(tmp_path, _res(Edit(EDIT_WRITE, "../x", b""), Edit(EDIT_WRITE, "/etc/x", b""),
                                        Edit(EDIT_WRITE, "link/x.xml", b""), Edit(EDIT_WRITE, ".git/config", b"")))
    assert len(probs) == 4


def test_check_result_move_and_delete_need_a_file(tmp_path):
    write(tmp_path, "b.xml", "<b/>")
    probs = check_result(tmp_path, _res(Edit(EDIT_DELETE, "missing.xml"), Edit(EDIT_MOVE, "gone.xml", b"", "c.xml"),
                                        Edit(EDIT_MOVE, "b.xml", b"x", "")))
    assert len(probs) == 3


def test_check_result_written_file_another_removes(tmp_path):
    write(tmp_path, "a.xml", "<a/>")
    probs = check_result(tmp_path, _res(Edit(EDIT_MOVE, "a.xml", b"<a/>", "b.xml"), Edit(EDIT_WRITE, "b.xml", b"")))
    assert any("the planned changes edit b.xml 2 times" in p for p in probs)


def test_check_result_import_must_exist_after_the_edits(tmp_path):
    write(tmp_path, "src/main/resources/gone.xml", "<beans/>")
    app = b'@ImportResource({"classpath:gone.xml", "classpath:new.xml", "classpath:missing.xml"})'
    probs = check_result(tmp_path, _res(Edit(EDIT_WRITE, "src/main/java/a/App.java", app),
                                        Edit(EDIT_DELETE, "src/main/resources/gone.xml"),
                                        Edit(EDIT_WRITE, "src/main/resources/new.xml", b"<beans/>")))
    assert sorted(probs) == sorted([
        "the generated App.java would import classpath:gone.xml, which does not exist after the upgrade",
        "the generated App.java would import classpath:missing.xml, which does not exist after the upgrade"])
    sub = check_result(tmp_path, _res(Edit(EDIT_WRITE, "web/src/main/java/a/App.java",
                                           b'@ImportResource("classpath:x.xml")')))
    assert sub == ["the generated App.java would import classpath:x.xml, which does not exist after the upgrade"]


def test_check_result_an_unknown_item_code_is_a_problem(tmp_path):
    assert check_result(tmp_path, _res(items=[Item("NOPE", "", "x")]))


@pytest.mark.parametrize("item,file,what", [
    # a broken text is repaired (reason code kept, names dropped), never a reason to stop
    (Item("WEB_FOLLOWUP", "", "value ${db.url} copied"), "", ""),
    (Item("WEB_FOLLOWUP", "", "no-key: password=secret"), "", "no-key"),
    (Item("WEB_FOLLOWUP", "", "unsafe-value: two\nlines"), "", "unsafe-value"),
    (Item("WEB_FOLLOWUP", "a=b.xml", "not-resolved: x"), "", "not-resolved: x"),
    (Item("NOT_WEB", "pom.xml", "${extra.module}"), "pom.xml", ""),          # names first: never a reason code
    (Item("XML_BEANS_KEPT", "a.xml", "2 beans: a, b"), "a.xml", ""),
    (Item("CONFIG_PATH", "", "example.properties and the licence file are read from the config path"), "", ""),
    (Item("MONGO_OPTIONAL", "x-service.xml", "service XML uses the MongoDB find activity"), "x-service.xml", ""),
])
def test_check_result_repairs_items_and_goes_on(tmp_path, item, file, what, caplog):
    res = _res(items=[item])
    assert check_result(tmp_path, res) == []
    assert (res.items[0].file, res.items[0].what) == (file, what)
    assert any("shortened" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("item", [
    Item("WEB_FOLLOWUP", "web.xml", "servlet a: init-param b not carried"),
    Item("XML_BEANS_KEPT", "a.xml", "a, b, +3"),
    Item("CONFIG_PATH", "", "example.properties"),
    Item("XMLNS", "", "query: 1, service: 2"),
    Item("XMLNS", "", "doctype: 1"),
    Item("MONGO_OPTIONAL", "x-service.xml", "ExampleMongoFind"),
])
def test_check_result_leaves_good_items_alone(tmp_path, item):
    before = (item.file, item.what)
    res = _res(items=[item])
    assert check_result(tmp_path, res) == [] and (res.items[0].file, res.items[0].what) == before


def test_check_result_accepts_a_real_result_and_applying_it_keeps_it_honest(tmp_path, rules):
    classic(tmp_path)
    res = run(tmp_path, rules)
    assert check_result(tmp_path, res) == []
    apply(tmp_path, res)
    for loc in res.kept_xml:
        assert (tmp_path / "src/main/resources" / loc.split(":", 1)[1]).is_file()


# ---------------------------------------------------------------- web.xml declarations, carried files


def test_review_context_params_and_env_entries_do_not_disappear(tmp_path, rules):
    """Nothing web.xml declares may disappear without a property, a registration or an item."""
    body = ("  <context-param><param-name>spring.profiles.active</param-name><param-value>prod</param-value>"
            "</context-param>\n"
            "  <context-param><param-name>appMode</param-name><param-value>batch-off</param-value></context-param>\n"
            "  <env-entry><env-entry-name>shopName</env-entry-name><env-entry-type>java.lang.String</env-entry-type>"
            "<env-entry-value>main</env-entry-value></env-entry>\n")
    classic(tmp_path, web_body=body)
    res = run(tmp_path, rules)
    assert res.upgraded and not res.errors and not check_result(tmp_path, res)
    props = data_of(res, "src/main/resources/application.properties").decode()
    blob = props + " ".join(f"{i.code} {i.file} {i.what}" for i in res.items)
    assert "spring.profiles.active" in blob and "appMode" in blob and "shopName" in blob


@pytest.mark.parametrize("group,artifact", [("com.my-company.shop", "shop-web"), ("com.example.new", "class"),
                                            ("kr.co.123shop", "9web")])
def test_review_group_ids_that_are_no_package_still_get_an_application_class(tmp_path, rules, group, artifact):
    text = pom().replace("<groupId>com.example.shop</groupId>", f"<groupId>{group}</groupId>").replace(
        "<artifactId>shop-web</artifactId>", f"<artifactId>{artifact}</artifactId>")
    classic(tmp_path, pom_text=text)
    res = run(tmp_path, rules)
    apps = [e for e in res.edits if e.path.endswith("Application.java")]
    assert res.upgraded and not res.errors and len(apps) == 1
    head = apps[0].data.decode().splitlines()[0]
    assert head.startswith("package ") and "-" not in head and ".new." not in head + "."


def test_review_an_ms949_pom_under_a_utf8_header_is_upgraded(tmp_path, rules):
    classic(tmp_path)
    text = pom().replace("<modelVersion>", "<!-- 주문 웹 프로젝트 --><modelVersion>")
    (tmp_path / "pom.xml").write_bytes(text.encode("cp949"))
    s = upgradable_summary(tmp_path, rules, core_match)
    assert s.framework and s.upgradable
    res = run(tmp_path, rules)
    assert res.upgraded and not res.errors
    # the pom is written consistent with its header (UTF-8), the Korean comment kept
    assert "주문 웹 프로젝트" in data_of(res, "pom.xml").decode("utf-8")


def test_items_of_moved_files_name_the_new_path(tmp_path, rules):
    classic(tmp_path, web_body=LISTENER.format(loc="/WEB-INF/root.xml"))
    write(tmp_path, "src/main/webapp/WEB-INF/root.xml",
          context('  <bean id="orderService" class="com.example.shop.web.OrderService"/>\n'))
    res = run(tmp_path, rules)
    kept = [i.file for i in res.items if i.code == "XML_BEANS_KEPT"]
    assert "src/main/resources/root.xml" in kept and not any("WEB-INF" in f for f in kept)


def test_a_kept_datasource_reaches_the_pom_facts(tmp_path, rules, monkeypatch):
    from sbmig.fwupgrade import pipeline
    seen = {}
    real = pipeline.pomplan.plan_poms

    def spy(root, summary, rules_, facts):
        seen["kept"], seen["moved"] = set(facts.datasource_kept), set(facts.datasource_moved)
        return real(root, summary, rules_, facts)
    monkeypatch.setattr(pipeline.pomplan, "plan_poms", spy)
    classic(tmp_path, ds=datasource(password=PASSWORD))
    run(tmp_path, rules)
    assert seen == {"kept": {"."}, "moved": set()}


def test_a_file_that_must_not_get_a_namespace_is_counted_with_its_reason(tmp_path):
    rules = load_rules("Example", {"xmlns": {"base": "http://www.example.invalid/examplefw"}})
    classic(tmp_path)
    svc = b'<?xml version="1.0"?>\n<!DOCTYPE service SYSTEM "service.dtd">\n<service/>\n'
    write(tmp_path, "src/main/resources/service/order-service.xml", svc)
    res = run(tmp_path, rules)
    assert "src/main/resources/service/order-service.xml" not in by_path(res)
    assert [i.what for i in res.items if i.code == "XMLNS"] == ["doctype: 1"]
    assert check_result(tmp_path, res) == []


def test_carried_mappings_that_got_an_order_are_counted(tmp_path, rules, monkeypatch):
    """The count is the web plan's (the same notes as the item: `wplan.counts["mapping_orders"]`)."""
    from sbmig.fwupgrade import dispatcher
    real = dispatcher.carried_notes

    def notes(d, rules_, *, whole=False, patterns=None, merge=None):
        out = dict(real(d, rules_, whole=whole, patterns=patterns, merge=merge))
        out["order-set"] = ["extraMapping"] if d.path.endswith("action-servlet.xml") else []
        return out
    monkeypatch.setattr(dispatcher, "carried_notes", notes)
    classic(tmp_path)
    write(tmp_path, "src/main/webapp/WEB-INF/action-servlet.xml",
          MVC.replace("</beans>", '  <bean id="authInterceptor" class="com.example.shop.web.Auth"/>\n</beans>'))
    assert run(tmp_path, rules).counts["mapping_orders"] == 1


# ---------------------------------------------------------------- overriding, Boot-style modules, unreadable files, repaired items


def test_an_application_that_imports_xml_keeps_classic_overriding(tmp_path, rules):
    classic(tmp_path)
    assert props_of(run(tmp_path, rules))["spring.main.allow-bean-definition-overriding"] == "true"


BOOT_LOW_POM = (DECL + '<project xmlns="http://maven.apache.org/POM/4.0.0">\n  <modelVersion>4.0.0</modelVersion>\n'
                "  <parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>"
                "<version>2.7.18</version><relativePath/></parent>\n"
                "  <groupId>com.example.inv</groupId><artifactId>inventory-api</artifactId><version>1.0.0</version>\n"
                f"  <dependencies><dependency><groupId>{FW}</groupId><artifactId>{CORE}</artifactId>"
                "<version>1.0.0</version></dependency>"
                "<dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-web</artifactId>"
                "</dependency></dependencies>\n</project>\n")
BOOT_APP = ("package com.example.inv;\n\nimport org.springframework.boot.autoconfigure.SpringBootApplication;\n\n"
            "@SpringBootApplication\npublic class InventoryApplication {}\n")


def test_a_boot_style_web_module_below_the_minimum_is_named_and_its_properties_stay(tmp_path):
    """A Boot app below the minimum: its `application.properties` is not edited (byte-identical), the pom names
    the shapes the new version may open (docs/FW-UPGRADE.md section 5.1)."""
    rules = load_rules("Example", {"upgrade": {"min_version": TARGET}})
    write(tmp_path, "pom.xml", BOOT_LOW_POM)
    write(tmp_path, "src/main/java/com/example/inv/InventoryApplication.java", BOOT_APP)
    write(tmp_path, "src/main/resources/application.properties", "server.port=0\nexample.web.json.enabled=true\n")
    s = upgradable_summary(tmp_path, rules, core_match)
    assert s.upgradable, s.reason
    res = run(tmp_path, rules)
    assert "src/main/resources/application.properties" not in by_path(res)
    assert ("WEB_FOLLOWUP", "pom.xml", "shape-may-open: mvc, json") in [(i.code, i.file, i.what) for i in res.items]
    assert not [e for e in res.edits if e.path.endswith("Application.java")]
    assert check_result(tmp_path, res) == []


def test_a_boot_style_module_that_is_no_web_application_is_named_too(tmp_path):
    rules = load_rules("Example", {"upgrade": {"min_version": TARGET}})
    write(tmp_path, "pom.xml", BOOT_LOW_POM.replace("spring-boot-starter-web", "spring-boot-starter"))
    write(tmp_path, "src/main/java/com/example/inv/InventoryApplication.java", BOOT_APP)
    res = run(tmp_path, rules)
    assert "src/main/resources/application.properties" not in by_path(res)
    # its servlet stack may come from a sibling module: it is named all the same
    assert any(i.file == "pom.xml" and i.what == "shape-may-open: mvc, json" for i in res.items)


def test_a_module_with_a_boot_application_and_a_web_xml_gets_no_second_class(tmp_path):
    """No second application class in .../boot2/; below the Boot line nothing is switched off, the pom is named."""
    rules = load_rules("Example", {"upgrade": {"min_version": TARGET}})
    classic(tmp_path)
    write(tmp_path, "src/main/java/com/example/shop/ShopApp.java",
          BOOT_APP.replace("com.example.inv", "com.example.shop").replace("InventoryApplication", "ShopApp"))
    res = run(tmp_path, rules)
    assert not [e for e in res.edits if e.path.endswith("Application.java")]
    assert "src/main/webapp/WEB-INF/web.xml" not in by_path(res)              # left; Boot ignores it
    assert any(i.code == "WEB_FOLLOWUP" and i.what == "boot-app-present: web.xml" for i in res.items)
    assert "src/main/resources/application.properties" not in by_path(res)
    assert any(i.file == "pom.xml" and i.what == "shape-may-open: mvc, json" for i in res.items)
    assert check_result(tmp_path, res) == []


BOOT_LINE_PROPS = "server.port=0\nexample.web.mvc.url-pattern=*.mvc\n"


@pytest.mark.parametrize("with_web_xml", [False, True])
def test_a_boot_style_module_already_on_the_boot_line_keeps_its_shapes(tmp_path, with_web_xml):
    """An upgraded project uploaded again (2.0.0 to 2.0.1): both shapes are on by default on the Boot line, so the
    module served them; no switch-off and no item (docs/FW-UPGRADE.md section 5.1)."""
    rules = load_rules("Example", {"upgrade": {"min_version": TARGET, "version": "2.0.1"}})
    write(tmp_path, "pom.xml", BOOT_LOW_POM.replace("<version>1.0.0</version></dependency>",
                                                    "<version>2.0.0</version></dependency>"))
    write(tmp_path, "src/main/java/com/example/inv/InventoryApplication.java", BOOT_APP)
    write(tmp_path, "src/main/resources/application.properties", BOOT_LINE_PROPS)
    if with_web_xml:
        write(tmp_path, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc")))
    s = upgradable_summary(tmp_path, rules, core_match)
    assert s.upgradable, s.reason
    res = upgrade_project(tmp_path, rules, options(target_version="2.0.1", published=lambda g, a: True))
    e = by_path(res).get("src/main/resources/application.properties")
    after = e.data.decode() if e is not None else BOOT_LINE_PROPS
    assert after == BOOT_LINE_PROPS
    assert not any((i.what or "").startswith("shape-may-open") for i in res.items)


def test_a_boot_style_module_of_unknown_version_is_named(tmp_path):
    rules = load_rules("Example", {"upgrade": {"min_version": TARGET}})
    write(tmp_path, "pom.xml", BOOT_LOW_POM.replace("<version>1.0.0</version></dependency>",
                                                    "<version>${fw.version}</version></dependency>"))
    write(tmp_path, "src/main/java/com/example/inv/InventoryApplication.java", BOOT_APP)
    if not upgradable_summary(tmp_path, rules, core_match).upgradable:
        pytest.skip("an unresolved version is not upgradable here")
    res = run(tmp_path, rules)
    assert "src/main/resources/application.properties" not in by_path(res)
    assert any(i.what == "shape-may-open: mvc, json" for i in res.items)


def test_a_yml_does_not_change_the_rule(tmp_path):
    rules = load_rules("Example", {"upgrade": {"min_version": TARGET}})
    write(tmp_path, "pom.xml", BOOT_LOW_POM)
    write(tmp_path, "src/main/java/com/example/inv/InventoryApplication.java", BOOT_APP)
    write(tmp_path, "src/main/resources/application.yml", "server:\n  port: 0\n")
    res = run(tmp_path, rules)
    assert not any(e.path.startswith("src/main/resources/application.") for e in res.edits)
    assert any(i.file == "pom.xml" and i.what == "shape-may-open: mvc, json" for i in res.items)


def test_in_a_mixed_reactor_each_boot_module_is_judged_by_its_own_version(tmp_path):
    """A Boot-style module on 1.0.0 beside a module on 2.0.0: the tree's versions do not decide, the module's do."""
    rules = load_rules("Example", {"upgrade": {"min_version": TARGET, "version": "2.0.1"}})
    write(tmp_path, "pom.xml", pom("mix", packaging="pom", modules="<module>old</module><module>new</module>",
                                   version=""))
    old_pom = BOOT_LOW_POM.replace("inventory-api", "old-api")
    write(tmp_path, "old/pom.xml", old_pom)
    write(tmp_path, "old/src/main/java/com/example/inv/InventoryApplication.java", BOOT_APP)
    new_pom = BOOT_LOW_POM.replace("inventory-api", "new-api").replace("<version>1.0.0</version></dependency>",
                                                                        "<version>2.0.0</version></dependency>")
    write(tmp_path, "new/pom.xml", new_pom)
    write(tmp_path, "new/src/main/java/com/example/inv2/NewApplication.java",
          BOOT_APP.replace("com.example.inv", "com.example.inv2").replace("InventoryApplication", "NewApplication"))
    res = upgrade_project(tmp_path, rules, options(target_version="2.0.1", published=lambda g, a: True))
    named = [i.file for i in res.items if (i.what or "").startswith("shape-may-open")]
    assert named == ["old/pom.xml"], res.items
    assert not any(e.path.endswith("application.properties") for e in res.edits)
    rows = {r["path"]: r.get("from_version") for r in res.modules}
    assert rows["old"] == "1.0.0" and rows["new"] == "2.0.0"


def test_an_unreadable_root_context_file_is_imported_as_written(tmp_path, rules):
    """An unreadable root file is imported as written, so no project bean is lost."""
    classic(tmp_path, web_body=LISTENER.format(loc="/WEB-INF/root.xml"))
    broken = DECL + BEANS + '  <bean id="orderService" class="com.example.shop.web.OrderService">\n</beans>\n'
    write(tmp_path, "src/main/webapp/WEB-INF/root.xml", broken)
    res = run(tmp_path, rules)
    e = by_path(res)["src/main/webapp/WEB-INF/root.xml"]
    assert e.kind == EDIT_MOVE and e.dest == "src/main/resources/root.xml" and e.data == b""   # moved as bytes
    assert '"classpath:root.xml"' in data_of(res, APP).decode()
    assert any(i.code == "WEB_FOLLOWUP" and i.what == "imported-as-written" for i in res.items)
    ctx = _after(res, tmp_path, "src/main/resources/applicationContext.xml")
    assert 'id="shopDataSource"' in ctx and 'id="queryManager"' in ctx     # the datasource state is unknown
    assert check_result(tmp_path, res) == []


def test_an_unreadable_dispatcher_file_stops_the_upgrade(tmp_path, rules):
    """An unreadable dispatcher file stops the upgrade before anything is written."""
    classic(tmp_path)
    write(tmp_path, "src/main/webapp/WEB-INF/action-servlet.xml", DECL + BEANS + "  <bean id='x'>\n</beans>\n")
    res = run(tmp_path, rules)
    assert any("dispatcher file src/main/webapp/WEB-INF/action-servlet.xml could not be read" in e
               for e in res.errors)


def test_the_workspace_s_ignored_folders_are_not_edited(tmp_path):
    """Engine suspicion: a stray copy (an IDE output folder the workspace ignores) gets no XML fix."""
    rules = load_rules("Example", {"files": {"ignored_paths": ["boot/bin"]}})
    classic(tmp_path)
    write(tmp_path, "boot/bin/src/main/resources/logback.xml",
          '<configuration><logger name="a"><level value="DEBUG"/></logger></configuration>\n')
    write(tmp_path, "src/main/resources/logback.xml",
          '<configuration><logger name="a"><level value="DEBUG"/></logger></configuration>\n')
    res = run(tmp_path, rules)
    assert "src/main/resources/logback.xml" in by_path(res) and "boot/bin/src/main/resources/logback.xml" not in by_path(res)


def test_an_item_with_project_text_does_not_stop_the_upgrade(tmp_path, rules, monkeypatch):
    """An item carrying `${extra.module}` is repaired; it does not stop the upgrade."""
    from sbmig.fwupgrade import pipeline
    real = pipeline.pomplan.plan_poms

    def plan(*a, **k):
        p = real(*a, **k)
        p.items.append(Item("UNREADABLE", "pom.xml", "placeholder: ${extra.module}"))
        return p
    monkeypatch.setattr(pipeline.pomplan, "plan_poms", plan)
    classic(tmp_path)
    res = run(tmp_path, rules)
    assert check_result(tmp_path, res) == []
    assert any(i.code == "UNREADABLE" and i.what == "placeholder" for i in res.items)


def test_plan_context_is_told_when_the_context_is_not_complete(tmp_path, rules, monkeypatch):
    """`plan_context(..., complete=False)` for a classpath pattern; no stand-in file. A classpath import outside the
    module (the reactor's core-context.xml) does not make the context incomplete."""
    from sbmig.fwupgrade import pipeline
    seen = []
    real = pipeline.contextxml.plan_context

    def plan(files, rules_, *, complete=True):
        seen.append((complete, [f.path for f in files]))
        return real(files, rules_, complete=complete)
    monkeypatch.setattr(pipeline.contextxml, "plan_context", plan)
    classic(tmp_path, web_body=LISTENER.format(loc="classpath*:spring/context-*.xml"))
    run(tmp_path, rules)
    assert seen and seen[0][0] is False and not any("#location" in p for p in seen[0][1])
    classic(tmp_path / "b")
    p = tmp_path / "b/src/main/resources/applicationContext.xml"
    p.write_text(p.read_text().replace(BEANS, BEANS + '  <import resource="classpath:core-context.xml"/>\n'),
                 encoding="utf-8")
    seen.clear()
    res = run(tmp_path / "b", rules)
    assert seen[0][0] is True and props_of(res)["spring.datasource.url"] == "${db.url}"


def test_each_dispatcher_file_gets_its_servlet_s_patterns(tmp_path, rules, monkeypatch):
    from sbmig.fwupgrade import pipeline
    seen = {}
    real = pipeline.dispatcher.read_dispatcher

    def read(data, path, servlet, rules_, patterns=None):
        seen[path] = list(patterns or [])
        return real(data, path, servlet, rules_, patterns=patterns)
    monkeypatch.setattr(pipeline.dispatcher, "read_dispatcher", read)
    classic(tmp_path)
    run(tmp_path, rules)
    assert seen == {"src/main/webapp/WEB-INF/action-servlet.xml": ["*.mvc"],
                    "src/main/webapp/WEB-INF/json-servlet.xml": ["*.json"]}


MVC_NS_BEANS = ('<beans xmlns="http://www.springframework.org/schema/beans" '
                'xmlns:mvc="http://www.springframework.org/schema/mvc" '
                'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                'xsi:schemaLocation="http://www.springframework.org/schema/beans '
                'https://www.springframework.org/schema/beans/spring-beans.xsd '
                'http://www.springframework.org/schema/mvc https://www.springframework.org/schema/mvc/spring-mvc.xsd">\n')


def test_a_single_prefix_dispatcher_scopes_carried_interceptors_to_everything(tmp_path, rules):
    """`webplan.boot_patterns`: the one dispatcher mapped to `/app/*` gets `spring.mvc.servlet.path=/app` and its
    lookups are relative to it, so a carried interceptor is wrapped with `path="/**"`, never `/app/**`."""
    classic(tmp_path, json=False)
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "/app/*")))
    write(tmp_path, "src/main/webapp/WEB-INF/action-servlet.xml", DECL + MVC_NS_BEANS
          + '  <mvc:interceptors>\n    <bean class="com.example.shop.web.AuditInterceptor"/>\n  </mvc:interceptors>\n'
          + '  <bean id="helloController" class="com.example.shop.web.HelloController"/>\n</beans>\n')
    res = run(tmp_path, rules)
    carried = next(i for i in res.items if i.code == "DISPATCHER_CARRIED")
    text = data_of(res, carried.file).decode()
    assert 'path="/**"' in text and "/app/**" not in text
    assert props_of(res).get("spring.mvc.servlet.path") == "/app"
    assert check_result(tmp_path, res) == []


def test_a_carried_dispatcher_file_is_moved_not_removed(tmp_path, rules):
    """The reactor fixture's report listed WEB-INF/report-servlet.xml under the removed files although it was moved,
    edited and imported."""
    classic(tmp_path)
    write(tmp_path, "src/main/webapp/WEB-INF/action-servlet.xml",
          MVC.replace("</beans>", '  <bean id="authInterceptor" class="com.example.shop.web.Auth"/>\n</beans>'))
    res = run(tmp_path, rules)
    e = by_path(res)["src/main/webapp/WEB-INF/action-servlet.xml"]
    assert e.kind == EDIT_MOVE and e.dest == "src/main/resources/action-servlet.xml"
    assert "src/main/webapp/WEB-INF/action-servlet.xml" not in res.removed
    assert "src/main/resources/action-servlet.xml" in res.moved
    assert sorted(res.removed) == ["src/main/webapp/WEB-INF/json-servlet.xml", "src/main/webapp/WEB-INF/web.xml"]
    assert res.counts["files_removed"] == 2
    assert check_result(tmp_path, res) == []


# ---------------------------------------------------------------- placeholder locations, merge facts, the names cap


PH_LOC = "classpath:conf/${app.env}/extra-context.xml"


def test_a_placeholder_location_is_imported_as_written_and_named_by_its_parameter(tmp_path, rules):
    """Classic Spring resolves `${app.env}` in contextConfigLocation; the entry is imported as written (section 6)."""
    classic(tmp_path, web_body=LISTENER.format(loc=f"classpath:applicationContext.xml {PH_LOC}"))
    res = run(tmp_path, rules)
    app = data_of(res, APP).decode()
    assert '"classpath:applicationContext.xml"' in app and f'"{PH_LOC}"' in app
    ctx = data_of(res, "src/main/resources/applicationContext.xml").decode()
    assert 'id="shopDataSource"' in ctx and 'id="queryManager"' in ctx      # complete=False: they stay
    follow = [i.what for i in res.items if i.code == "WEB_FOLLOWUP"]
    assert "placeholder-location: contextConfigLocation" in follow
    assert not any("app.env" in (i.what or "") for i in res.items)          # never the location text
    assert check_result(tmp_path, res) == []


@pytest.mark.parametrize("loc", ["classpath:conf/${db.password}/x.xml", "classpath:u:p@${host}/x.xml",
                                 'classpath:a"${x}.xml'])
def test_a_placeholder_location_that_fails_the_check_is_not_written(tmp_path, rules, loc):
    classic(tmp_path, web_body=LISTENER.format(loc=f"classpath:applicationContext.xml {loc}"))
    res = run(tmp_path, rules)
    app = data_of(res, APP).decode()
    assert "${" not in app and "password" not in app
    follow = [i.what for i in res.items if i.code == "WEB_FOLLOWUP"]
    # the web plan refuses some of them itself; what reaches the pipeline is checked again before it is written
    assert "not-resolved: contextConfigLocation" in follow or "context-location-refused" in follow
    assert check_result(tmp_path, res) == []


def test_the_placeholder_check_itself():
    from sbmig.fwupgrade.pipeline import _placeholder_ok
    assert _placeholder_ok(PH_LOC) and _placeholder_ok("${ctx.location}")
    for bad in ("classpath:conf/${db.password}/x.xml", "classpath:u:p@${host}/x.xml", 'a"${x}', "a\\${x}",
                "a${x}\nb", "${x}" + "a" * 300, "classpath:${api.token}.xml"):
        assert not _placeholder_ok(bad), bad


def test_merge_facts_come_from_the_kept_root_files_only(tmp_path, rules, monkeypatch):
    """`MergeFacts(root_classes, root_proxying)` from every kept root context file of the module (planned content),
    the in-module matches of a pattern included; beans the plan removes do not count (section 5.1)."""
    from sbmig.fwupgrade import pipeline
    seen = []
    real = pipeline.webplan.plan_web

    def plan(*a, **kw):
        seen.append(kw.get("merge"))
        return real(*a, **kw)
    monkeypatch.setattr(pipeline.webplan, "plan_web", plan)
    aop = ' xmlns:aop="http://www.springframework.org/schema/aop"'
    ctx = (DECL + BEANS.replace("<beans ", "<beans" + aop + " ", 1)
           + '  <aop:aspectj-autoproxy/>\n'
           + '  <bean id="orderService" class="com.example.shop.web.OrderService"/>\n'
           + CORE_BEANS + datasource() + QUERY_BEANS + DAO_BEANS + "</beans>\n")
    classic(tmp_path, web_body=LISTENER.format(loc="classpath:applicationContext.xml classpath*:spring/p-*.xml"))
    write(tmp_path, "src/main/resources/applicationContext.xml", ctx)
    write(tmp_path, "src/main/resources/spring/p-one.xml",
          context('  <bean id="patternOnly" class="com.example.shop.web.PatternOnly"/>\n'))
    run(tmp_path, rules)
    merge = [m for m in seen if m is not None][-1]
    assert "com.example.shop.web.OrderService" in merge.root_classes
    assert "com.example.shop.web.PatternOnly" in merge.root_classes           # a pattern match counts
    assert f"{FW}.service.ExampleServiceManagerImpl" not in merge.root_classes   # removed by the plan
    assert merge.root_proxying == ("aspectj-autoproxy",)


def test_the_web_plan_gets_the_project_sources_and_the_order_count_is_its_own(tmp_path, rules, monkeypatch):
    from sbmig.fwupgrade import pipeline
    got = {}
    real = pipeline.webplan.plan_web

    def plan(*a, **kw):
        res = real(*a, **kw)
        if kw.get("merge") is not None:
            got["source"], got["counts"] = kw.get("source"), dict(res.counts)
        return res
    monkeypatch.setattr(pipeline.webplan, "plan_web", plan)
    classic(tmp_path)
    res = run(tmp_path, rules)
    src = got["source"]
    assert src("com.example.shop.web.OrderService").startswith(b"package com.example.shop.web;")
    assert src("com.example.shop.web.Nothing") is None and src("../../etc.passwd") is None
    assert res.counts.get("mapping_orders", 0) == got["counts"].get("mapping_orders", 0)


def test_a_part_names_at_most_max_names(tmp_path, rules):
    from sbmig.fwupgrade.pipeline import cap_item_names, max_names
    assert max_names(rules) == 20 and max_names(None) == 20
    names = [f"i{k}" for k in range(21)]
    assert cap_item_names("interceptors-scoped: " + ", ".join(names), 20) == \
        "interceptors-scoped: " + ", ".join(names[:20]) + ", +1"
    many = [f"interceptor{k}" for k in range(40000)]
    text = "urlMapping; interceptors-scoped: " + ", ".join(many)
    capped = cap_item_names(text, 20)
    assert capped == "urlMapping; interceptors-scoped: " + ", ".join(many[:20]) + ", +39980"
    assert cap_item_names(capped, 20) == capped                         # capping twice changes nothing
    assert cap_item_names(", ".join(many), 20) == ", ".join(many[:20]) + ", +39980"   # a names-only part
    assert cap_item_names(", ".join(names[:20]), 20) == ", ".join(names[:20])
    # check_result is the one place every item passes; the rule word wins over the default
    classic(tmp_path)
    res = run(tmp_path, rules)
    res.items.append(Item(code="DISPATCHER_CARRIED", file="x.xml", what=text))
    assert check_result(tmp_path, res) == []
    assert res.items[-1].what == capped
    res.items.append(Item(code="DISPATCHER_CARRIED", file="x.xml", what=text))

    class Few:
        def get(self, key, default=None):
            return 3 if key == "report.max_names" else rules.get(key, default)
    check_result(tmp_path, res, Few())
    assert res.items[-1].what == "urlMapping; interceptors-scoped: interceptor0, interceptor1, interceptor2, +39997"


# ---------------------------------------------------------------- item collection, root facts, root scans, welcome files


def test_many_items_are_collected_in_linear_time(tmp_path, rules):
    """One filter mapped by servlet name to 14,000
    dispatchers in a 3.8 MB web.xml; items are collected through a set of keys, not a list scan."""
    n = 14000
    ds = ("<servlet><servlet-name>{n}</servlet-name>"
          "<servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class></servlet>"
          "<servlet-mapping><servlet-name>{n}</servlet-name><url-pattern>{p}</url-pattern></servlet-mapping>\n")
    body = "".join(ds.format(n=f"d{i}", p=f"/d{i}/*") for i in range(n))
    body += ("<filter><filter-name>f</filter-name><filter-class>com.example.F</filter-class></filter>"
             "<filter-mapping><filter-name>f</filter-name>"
             + "".join(f"<servlet-name>d{i}</servlet-name>" for i in range(n)) + "</filter-mapping>\n")
    classic(tmp_path, web_body=body)
    assert (tmp_path / "src/main/webapp/WEB-INF/web.xml").stat().st_size > 3_000_000
    t0 = time.monotonic()
    res = run(tmp_path, rules)
    assert time.monotonic() - t0 < 20
    keys = [(i.code, i.file, i.what) for i in res.items]
    assert len(keys) == len(set(keys))                                     # still one item per key


CTX_NS = ' xmlns:context="http://www.springframework.org/schema/context"'


def _scan_ctx(extra: str = "") -> str:
    return (DECL + BEANS.replace("<beans ", "<beans" + CTX_NS + " ", 1)
            + '  <context:component-scan base-package="com.example.shop.web"/>\n' + extra
            + CORE_BEANS + datasource() + QUERY_BEANS + DAO_BEANS + "</beans>\n")


SECRET_CONTROLLER = ("package com.example.shop.web;\n@org.springframework.stereotype.Controller\n"
                     "public class SecretController {}\n")


def test_a_pattern_matched_root_file_gives_its_facts(tmp_path, rules, monkeypatch):
    """The root file is reached only by `classpath*:spring/context-*.xml`."""
    from sbmig.fwupgrade import pipeline
    seen = []
    real = pipeline.webplan.plan_web

    def plan(*a, **kw):
        seen.append(kw.get("merge"))
        return real(*a, **kw)
    monkeypatch.setattr(pipeline.webplan, "plan_web", plan)
    tx = ' xmlns:tx="http://www.springframework.org/schema/tx"'
    classic(tmp_path, web_body=LISTENER.format(loc="classpath*:spring/context-*.xml"))
    (tmp_path / "src/main/resources/applicationContext.xml").unlink()
    write(tmp_path, "src/main/resources/spring/context-common.xml",
          DECL + BEANS.replace("<beans ", "<beans" + tx + " ", 1) + CORE_BEANS
          + '  <bean id="svc" class="com.example.shop.Svc"/>\n  <tx:annotation-driven/>\n'
          + '  <bean id="holder" class="com.example.shop.Holder"><property name="x">'
          + '<bean class="com.example.shop.Inner"/></property></bean>\n</beans>\n')
    run(tmp_path, rules)
    merge = [m for m in seen if m is not None][-1]
    assert "com.example.shop.Svc" in merge.root_classes and merge.root_proxying == ("annotation-driven",)
    assert "com.example.shop.Inner" not in merge.root_classes                  # top-level beans only


PROPS_REL = "src/main/resources/application.properties"


def _web_items(res: UpgradeResult, file: str = PROPS_REL) -> list[str]:
    return [i.what for i in res.items if i.code == "WEB_FOLLOWUP" and i.file == file]


def test_every_converted_web_module_gets_the_single_dispatcher_item(tmp_path, rules):
    """One dispatcher on `/` now serves everything (docs/FW-UPGRADE.md section 5.1): a standing item, no names."""
    classic(tmp_path)
    res = run(tmp_path, rules)
    assert "single-dispatcher" in _web_items(res)
    assert not any("annotated-controllers" in w for w in _web_items(res))
    assert check_result(tmp_path, res) == []


@pytest.mark.parametrize("src", [
    "package com.example.shop.web;\n@org.springframework.web.bind.annotation.RestController\npublic class R {}\n",
    "package com.example.shop.web;\nimport org.springframework.stereotype.Controller;\n@Controller\npublic class R {}\n",
])
def test_an_annotated_controller_is_named_without_any_scan_element(tmp_path, rules, src):
    """A `@Configuration` + `@ComponentScan` class or a controller declared as a `<bean>` opens its addresses
    too: the annotation alone decides (simple and qualified names)."""
    classic(tmp_path)
    write(tmp_path, "src/main/java/com/example/shop/web/R.java", src)
    res = run(tmp_path, rules)
    assert "annotated-controllers" in _web_items(res)


def test_controller_advice_is_no_controller(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/java/com/example/shop/web/Advice.java",
          "package com.example.shop.web;\n@org.springframework.web.bind.annotation.ControllerAdvice\n"
          "public class Advice {}\n")
    assert "annotated-controllers" not in _web_items(run(tmp_path, rules))


@pytest.mark.parametrize("limit", ["_SCAN_FILES", "_SCAN_BYTES", "_SCAN_FILE_CAP"])
def test_a_controller_scan_over_the_budget_is_named_unchecked(tmp_path, rules, monkeypatch, limit):
    """A scan that stopped at a limit saw no controller, so it never claims one."""
    from sbmig.fwupgrade import pipeline
    monkeypatch.setattr(pipeline, limit, 1 if limit == "_SCAN_FILES" else 10)
    classic(tmp_path)
    write(tmp_path, "src/main/java/com/example/shop/web/Other.java", "package com.example.shop.web;\nclass Other {}\n")
    whats = _web_items(run(tmp_path, rules))
    assert "annotated-controllers-unchecked" in whats and "annotated-controllers" not in whats


def test_welcome_files_spring_boot_does_not_serve_are_named(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/webapp/index.jsp", "<html/>\n")
    write(tmp_path, "src/main/webapp/sub/index.html", "<html/>\n")
    write(tmp_path, "src/main/webapp/index.html", "<html/>\n")
    write(tmp_path, "src/main/webapp/WEB-INF/index.jsp", "<html/>\n")                 # never served: left out
    res = run(tmp_path, rules)
    got = [i.what for i in res.items if i.code == "WEB_FOLLOWUP" and i.what.startswith("welcome-file-not-served")]
    # per folder the container served the first listed name that exists: index.html in the root (Spring Boot
    # serves it too), sub/index.html below; index.jsp was never served
    assert got == ["welcome-file-not-served: sub/index.html"]
    assert check_result(tmp_path, res) == []


def test_a_root_index_html_alone_gives_no_item(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/webapp/index.html", "<html/>\n")
    res = run(tmp_path, rules)
    assert not [i for i in res.items if (i.what or "").startswith("welcome-file")]


def test_a_declared_sub_path_and_the_budget(tmp_path, rules, monkeypatch):
    from sbmig.fwupgrade import pipeline
    from sbmig.fwupgrade.model import Module
    classic(tmp_path)
    write(tmp_path, "src/main/webapp/pages/home.jsp", "<html/>\n")
    write(tmp_path, "src/main/webapp/other/pages/home.jsp", "<html/>\n")
    write(tmp_path, "src/main/webapp/home.jsp", "<html/>\n")                          # not pages/home.jsp
    st = pipeline._State(tmp_path, rules)
    m = Module(dir=".", pom="pom.xml", webapp="src/main/webapp")
    assert pipeline._welcome_files(st, m, ["pages/home.jsp"]) == (["other/pages/home.jsp", "pages/home.jsp"], False)
    found, cut = pipeline._welcome_files(st, m, ["pages/home.jsp"], budget=2)
    assert cut is True
    seen = {}
    real = pipeline.webplan.plan_web

    def plan(*a, **kw):
        if "welcome" in kw:
            seen.update(welcome=kw["welcome"], cut=kw["welcome_truncated"])
        return real(*a, **kw)
    monkeypatch.setattr(pipeline.webplan, "plan_web", plan)
    monkeypatch.setattr(pipeline._welcome_files, "__defaults__", (3,))
    res = run(tmp_path, rules)
    assert seen["cut"] is True
    assert any(i.what == "welcome-files-not-listed" for i in res.items)


def test_the_kept_xml_files_of_every_module_are_recorded(tmp_path):
    """`UpgradeResult.xml_files` (docs/FW-UPGRADE.md section 11, what the fix loop's guard protects): every Spring
    XML file the pipeline read and kept, in every module, at its path after the upgrade; deleted files are absent."""
    from tests.fwupgrade.test_fixture_upgrade import upgrade as fixture_upgrade
    root, res, _asis, _summary = fixture_upgrade("fw-upgrade-reactor", tmp_path)
    got = res.xml_files
    assert got == sorted(got) and len(got) == len(set(got))
    web, core = "stock-web/src/main/resources", "stock-core/src/main/resources"
    for rel in (f"{web}/context/stock-web-context.xml", f"{core}/context/stock-core-context.xml",
                f"{web}/stock-dao.xml", f"{web}/stock-common.xml", f"{web}/context/profile/stock-local.xml",
                f"{web}/report-servlet.xml"):
        assert rel in got, (rel, got)
        assert (root / rel).is_file(), rel
    for rel in res.removed:
        assert rel not in got
    assert not any(r.endswith("web.xml") or "/webapp/" in r for r in got)
    from sbmig.loop.upgrade import upgrade_info
    assert upgrade_info(res).xml_files == got


def test_a_root_index_jsp_alone_is_named(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/webapp/index.jsp", "<html/>\n")
    res = run(tmp_path, rules)
    assert "welcome-file-not-served: index.jsp" in [i.what for i in res.items if i.code == "WEB_FOLLOWUP"]


JAR_POM = pom("shop-core", packaging="jar")


def _reactor_with_a_jar_module(root: Path) -> Path:
    classic(root / "shop-web")
    write(root, "pom.xml", pom("shop-parent", packaging="pom", modules="<module>shop-core</module><module>shop-web</module>",
                               version=""))
    write(root, "shop-core/pom.xml", JAR_POM)
    write(root, "shop-core/src/main/resources/core-beans.xml",
          context('  <bean id="coreService" class="com.example.shop.web.OrderService"/>\n'))
    write(root, "shop-core/src/main/resources/lonely-beans.xml",
          context('  <bean id="lonely" class="com.example.shop.web.OrderService"/>\n'))
    write(root, "shop-core/src/main/resources/not-spring.xml", DECL + "<config/>\n")
    ctx = root / "shop-web/src/main/resources/applicationContext.xml"
    ctx.write_text(ctx.read_text().replace(BEANS, BEANS + '  <import resource="classpath:core-beans.xml"/>\n', 1))
    write(root, "shop-web/src/main/resources/spring/extra-beans.xml",
          context('  <bean id="extra" class="com.example.shop.web.OrderService"/>\n'))
    return root


def test_xml_files_hold_what_the_application_can_load(tmp_path, rules):
    """A jar module's `core-beans.xml` that the war's context imports by `classpath:` is listed; a stray Spring
    XML file nothing names is not (in either module), nor is a file that is not Spring XML (docs/FW-UPGRADE.md
    section 11)."""
    root = _reactor_with_a_jar_module(tmp_path)
    res = run(root, rules)
    assert res.upgraded and res.errors == [], res.errors
    got = res.xml_files
    assert "shop-core/src/main/resources/core-beans.xml" in got, got
    assert "shop-web/src/main/resources/applicationContext.xml" in got
    for stray in ("shop-core/src/main/resources/lonely-beans.xml", "shop-web/src/main/resources/spring/extra-beans.xml",
                  "shop-core/src/main/resources/not-spring.xml"):
        assert stray not in got, stray
    assert not any(r.endswith("web.xml") for r in got)


def test_a_placeholder_webapp_location_and_a_too_large_named_file_are_listed(tmp_path):
    rules = load_rules("Example", {"files": {"max_xml_kb": 4}})
    root = _reactor_with_a_jar_module(tmp_path)
    web = root / "shop-web"
    write(web, "src/main/webapp/WEB-INF/web.xml", web_xml(
        LISTENER.format(loc="classpath:applicationContext.xml /WEB-INF/spring/${app.env}-extra.xml")
        + servlet("action", "*.mvc") + servlet("json", "*.json")))
    write(web, "src/main/webapp/WEB-INF/spring/prod-extra.xml", context())
    big = context("".join(f'  <bean id="b{k}" class="java.lang.Object"/>\n' for k in range(200)))
    assert len(big) > 4096
    write(root, "shop-core/src/main/resources/big-beans.xml", big)
    ctx = web / "src/main/resources/applicationContext.xml"
    ctx.write_text(ctx.read_text().replace(BEANS, BEANS + '  <import resource="classpath:big-beans.xml"/>\n', 1))
    res = run(root, rules)
    got = res.xml_files
    assert "shop-core/src/main/resources/big-beans.xml" in got, got
    assert any(r.endswith("prod-extra.xml") for r in got), got


def test_a_tree_over_the_entry_budget_names_the_limit(tmp_path, rules, monkeypatch):
    from sbmig.fwupgrade import pipeline
    root = _reactor_with_a_jar_module(tmp_path)
    monkeypatch.setattr(pipeline, "_MAX_ENTRIES", 5)
    res = run(root, rules)
    assert any(i.code == "UNREADABLE" and i.what == "entry-limit" for i in res.items)


def test_a_names_only_item_keeps_its_reason_parts():
    from sbmig.fwupgrade.pipeline import _repair_item
    it = Item("XML_BEANS_KEPT", "a.xml", "shopDao, view; json-view-kept: view")
    _repair_item(it)
    assert it.what == "shopDao, view; json-view-kept: view"
    bare = Item("XML_BEANS_KEPT", "a.xml", "; json-view-kept")
    _repair_item(bare)
    assert bare.what == "; json-view-kept"
    bad = Item("XML_BEANS_KEPT", "a.xml", "shopDao; not a reason")
    _repair_item(bad)
    assert bad.what == ""


# ---------------------------------------------------------------- kept classes and the tree facts

OLD_POOL = "org.apache.commons.dbcp.BasicDataSource"
NEW_POOL = "org.apache.commons.dbcp2.BasicDataSource"
POOL_PARENT = (f'  <bean id="basePool" abstract="true" class="{OLD_POOL}" destroy-method="close">\n'
               '    <property name="driverClassName" value="${db.driver}"/>\n'
               '    <property name="url" value="${db.url}"/>\n    <property name="maxActive" value="5"/>\n  </bean>\n')
REP_SERVLET = (DECL + BEANS
               + '  <bean id="repMapping" class="org.springframework.web.servlet.handler.SimpleUrlHandlerMapping">\n'
               + '    <property name="mappings"><props><prop key="/hello.do">hello</prop></props></property>\n'
               + "  </bean>\n  <bean id=\"hello\" class=\"com.example.shop.web.HelloController\"/>\n</beans>\n")
REP_POOL = (f'  <bean id="reportDs" class="{OLD_POOL}" destroy-method="close">\n'
            '    <property name="driverClassName" value="org.h2.Driver"/>\n'
            '    <property name="url" value="jdbc:h2:mem:rep"/>\n  </bean>\n')


def _xmod(root: Path) -> Path:
    """A jar module holds the abstract pool parent; the war's context imports it and defines the child."""
    _reactor_with_a_jar_module(root)
    write(root, "shop-core/src/main/resources/common-ds.xml", context(POOL_PARENT))
    ctx = root / "shop-web/src/main/resources/applicationContext.xml"
    ctx.write_text(ctx.read_text().replace(BEANS, BEANS + '  <import resource="classpath:common-ds.xml"/>\n'
                                           '  <bean id="reportDs" parent="basePool">\n'
                                           '    <property name="maxActive" value="3"/>\n  </bean>\n', 1))
    return root


def _after(res: UpgradeResult, root: Path, rel: str) -> str:
    e = by_path(res).get(rel)
    return (e.data if e is not None and e.data else (root / rel).read_bytes()).decode()


def test_a_pool_family_across_modules_keeps_its_classes_and_both_modules_keep_the_library(tmp_path, rules,
                                                                                         monkeypatch):
    """The parent lives in a jar module's file, the child in the war's context: nothing is renamed, and each
    module whose kept XML uses the old pool class gets its library in the pom facts."""
    seen = _spy_pom_facts(monkeypatch)
    root = _xmod(tmp_path)
    res = run(root, rules)
    assert res.errors == [], res.errors
    assert OLD_POOL in _after(res, root, "shop-core/src/main/resources/common-ds.xml")
    war_ctx = _after(res, root, "shop-web/src/main/resources/applicationContext.xml")
    assert 'name="maxActive"' in war_ctx and "maxTotal" not in war_ctx
    assert NEW_POOL not in "".join(e.data.decode("utf-8", "replace") for e in res.edits if e.data)
    assert seen["kept"].get("shop-core") == {"commons-dbcp:commons-dbcp"}
    assert check_result(root, res) == []


def test_a_carried_file_with_the_old_pool_keeps_it_and_names_its_library(tmp_path, rules, monkeypatch):
    seen = _spy_pom_facts(monkeypatch)
    classic(tmp_path, ds="", json=False)
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc") + servlet("rep", "*.do")))
    write(tmp_path, "src/main/webapp/WEB-INF/rep-servlet.xml", REP_SERVLET.replace("</beans>", REP_POOL + "</beans>"))
    (tmp_path / "src/main/resources/applicationContext.xml").write_text(context(CORE_BEANS))
    res = run(tmp_path, rules)
    carried = _after(res, tmp_path, "src/main/resources/rep-servlet.xml")
    assert OLD_POOL in carried and NEW_POOL not in carried
    assert seen["kept"] == {".": {"commons-dbcp:commons-dbcp"}}


def test_a_datasource_named_in_a_carried_file_stays(tmp_path, rules):
    """docs/FW-UPGRADE.md section 6.3: `#{shopDataSource.url}` in a carried dispatcher file keeps the bean."""
    classic(tmp_path)
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", web_xml(servlet("action", "*.mvc") + servlet("rep", "*.do")))
    write(tmp_path, "src/main/webapp/WEB-INF/rep-servlet.xml", REP_SERVLET.replace(
        "</beans>", '  <bean id="dbInfo" class="java.lang.StringBuilder">'
                    '<constructor-arg value="#{shopDataSource.url}"/></bean>\n</beans>'))
    res = run(tmp_path, rules)
    assert 'id="shopDataSource"' in _after(res, tmp_path, "src/main/resources/applicationContext.xml")
    assert not any(k.startswith("spring.datasource.") for k in props_of(res))


def test_a_controller_in_a_jar_module_is_named_on_the_war(tmp_path, rules):
    """The @Controller lives in a jar module of the tree; the war module that became an application is named."""
    root = _reactor_with_a_jar_module(tmp_path)
    write(root, "shop-core/src/main/java/com/example/shop/web/SecretController.java", SECRET_CONTROLLER)
    res = run(root, rules)
    assert "annotated-controllers" in _web_items(res, "shop-web/src/main/resources/application.properties")
    assert "single-dispatcher" in _web_items(res, "shop-web/src/main/resources/application.properties")




# ---------------------------------------------------------------- the survey of the tree and the tree facts


def _survey(root: Path, rules):
    from sbmig.fwupgrade import pipeline
    summary = upgradable_summary(root, rules, core_match)
    st = pipeline._State(root, pipeline.contextxml.cached(rules))
    return pipeline._survey_xml(st, list(summary.modules))


def test_the_survey_sees_xml_in_a_folder_the_pom_adds_and_in_a_build_named_folder(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/config/child-ds.xml", context('  <bean id="c" parent="poolA"/>\n'))
    write(tmp_path, "src/main/resources/build/child2.xml", context('  <bean id="d" parent="poolB"/>\n'))
    write(tmp_path, "src/main/java/com/example/shop/beans.xml", context('  <bean id="e" parent="poolC"/>\n'))
    write(tmp_path, "target/classes/old.xml", context('  <bean id="f" parent="poolOut"/>\n'))
    sv = _survey(tmp_path, rules)
    assert {"poolA", "poolB", "poolC"} <= sv.parents and "poolOut" not in sv.parents
    assert sv.complete


def test_a_utf16_spring_xml_is_read_and_an_unparsable_xml_makes_the_survey_incomplete(tmp_path, rules):
    classic(tmp_path)
    text = context('  <bean id="u" parent="poolU"/>\n').replace('encoding="UTF-8"', 'encoding="UTF-16"')
    write(tmp_path, "src/main/resources/u16.xml", "﻿".encode("utf-16-le") + text.encode("utf-16-le"))
    sv = _survey(tmp_path, rules)
    assert "poolU" in sv.parents and sv.complete
    write(tmp_path, "src/main/resources/broken.xml", DECL + BEANS + '  <bean id="x" class="a.B">\n</beans>\n')
    assert not _survey(tmp_path, rules).complete


def test_the_plan_gets_the_tree_facts_and_every_other_spring_xml_of_the_tree(tmp_path, rules, monkeypatch):
    """docs/FW-UPGRADE.md sections 6.1 and 6.3: the two removals are judged with the whole tree in view."""
    from sbmig.fwupgrade import pipeline
    seen = {}
    real = pipeline.contextxml.plan_context

    def spy(files, rules_, **kw):
        seen.update(kw)
        return real(files, rules_, **kw)
    spy.__signature__ = __import__("inspect").signature(real)
    monkeypatch.setattr(pipeline.contextxml, "plan_context", spy)
    root = _xmod(tmp_path)
    write(root, "shop-core/src/main/resources/override.xml", context(
        '  <bean class="org.springframework.beans.factory.config.PropertyOverrideConfigurer"/>\n'))
    run(root, rules)
    others = {f.path for f in seen["other_files"]}
    assert "shop-core/src/main/resources/common-ds.xml" in others and "shop-core/src/main/resources/override.xml" in others
    assert "shop-web/src/main/resources/applicationContext.xml" not in others
    tree = seen["tree"]
    assert "basePool" in tree.parents_named and tree.overrides is True and tree.complete is True


BOOT_IMPORTING_APP = ("package com.example.inv;\n\nimport org.springframework.boot.autoconfigure.SpringBootApplication;\n"
                      "import org.springframework.context.annotation.ImportResource;\n\n@SpringBootApplication\n"
                      '@ImportResource({"classpath:legacy/beans.xml", "classpath*:extra/*-ctx.xml"})\n'
                      '// @ImportResource("classpath:commented.xml")\npublic class InventoryApplication {}\n')


def test_xml_a_boot_style_module_imports_through_its_application_class_is_listed(tmp_path):
    rules = load_rules("Example", {"upgrade": {"min_version": TARGET}})
    write(tmp_path, "pom.xml", BOOT_LOW_POM)
    write(tmp_path, "src/main/java/com/example/inv/InventoryApplication.java", BOOT_IMPORTING_APP)
    write(tmp_path, "src/main/resources/legacy/beans.xml", context())
    write(tmp_path, "src/main/resources/extra/a-ctx.xml", context())
    write(tmp_path, "src/main/resources/commented.xml", context())
    write(tmp_path, "src/main/resources/stray.xml", context())
    res = run(tmp_path, rules)
    assert res.xml_files == ["src/main/resources/extra/a-ctx.xml", "src/main/resources/legacy/beans.xml"]


def test_module_rows_say_boot_style_and_whether_the_plan_touched_the_module(tmp_path, rules):
    root = _reactor_with_a_jar_module(tmp_path)
    write(root, "shop-idle/pom.xml", pom("shop-idle", packaging="jar", version=""))
    p = root / "pom.xml"
    p.write_text(p.read_text().replace("<module>shop-web</module>", "<module>shop-web</module><module>shop-idle</module>"))
    res = run(root, rules)
    rows = {r["path"]: r for r in res.modules}
    assert rows["shop-web"]["changed"] == "true" and rows["shop-web"]["boot_style"] == "false"
    assert set(rows["shop-core"]) >= {"path", "web", "packaging", "from_version", "boot_style", "changed"}
    for path, row in rows.items():
        under = [e for e in res.edits if any(
            r and (path == "." and not any(r.startswith(d + "/") for d in rows if d != ".") or r.startswith(path + "/"))
            for r in (e.path, e.dest))]
        assert row["changed"] == ("true" if under else "false"), (path, [e.path for e in under])



def test_a_module_whose_pom_needs_no_change_is_unchanged_and_gets_no_edit(tmp_path, rules):
    """`changed` means the module's bytes change: a pom the pom plan would write back byte for byte is no edit,
    and its row says "false"; a module whose pom gets the family version raised says "true"."""
    root = _reactor_with_a_jar_module(tmp_path)
    write(root, "shop-idle/pom.xml", pom("shop-idle", packaging="jar", version=""))
    p = root / "pom.xml"
    p.write_text(p.read_text().replace("<module>shop-web</module>",
                                       "<module>shop-web</module><module>shop-idle</module>"))
    first = run(root, rules)
    planned = next(e.data for e in first.edits if e.path == "shop-idle/pom.xml")
    write(root, "shop-idle/pom.xml", planned)                       # already what the plan writes
    res = run(root, rules)
    assert "shop-idle/pom.xml" not in by_path(res)
    rows = {r["path"]: r for r in res.modules}
    assert rows["shop-idle"]["changed"] == "false"
    assert rows["shop-web"]["changed"] == "true"
    assert any(e.path == "shop-web/pom.xml" and b"2.0.0" in e.data for e in res.edits)   # its version is raised


# ---------------------------------------------------------------- the tree's own classes


def _own(tmp_path: Path, rules, beans_xml: str, files: dict[str, str]):
    classic(tmp_path)
    write(tmp_path, "src/main/resources/extra-beans.xml", context(beans_xml))
    for rel, text in files.items():
        write(tmp_path, rel, text)
    return _survey(tmp_path, rules)


def test_a_bean_class_the_tree_builds_is_an_own_class(tmp_path, rules):
    """docs/FW-UPGRADE.md section 6: a class for which the tree holds a source or class file is the project's."""
    beans = ('  <bean id="a" class="com.example.shop.db.ExamplePoolMonitor"/>\n'
             '  <bean id="b" class="com.example.shop.cfg.ExampleConfig"/>\n'
             '  <bean id="c" class="com.example.shop.web.Holder$Inner"/>\n'
             '  <bean id="d" class="com.example.shop.web.Holder.Nested"/>\n'
             '  <bean id="e" class="com.example.shop.old.ExampleLegacy"/>\n'
             f'  <bean id="f" class="{FW}.cache.ExampleEhCacheManager"/>\n'
             '  <bean id="g" class="com.example.shop.other.ExampleSame"/>\n')
    sv = _own(tmp_path, rules, beans, {
        "src/main/java/com/example/shop/db/ExamplePoolMonitor.java": "package com.example.shop.db; class X {}\n",
        "src/main/config-java/com/example/shop/cfg/ExampleConfig.kt": "package com.example.shop.cfg\n",
        "src/main/java/com/example/shop/web/Holder.java": "package com.example.shop.web; class Holder {}\n",
        "src/main/webapp/WEB-INF/classes/com/example/shop/old/ExampleLegacy.class": "\xca\xfe",
        "src/main/java/com/example/shop/elsewhere/ExampleSame.java": "package com.example.shop.elsewhere;\n",
    })
    own = sv.own_classes
    assert {"com.example.shop.db.ExamplePoolMonitor", "com.example.shop.cfg.ExampleConfig",
            "com.example.shop.web.Holder$Inner", "com.example.shop.web.Holder.Nested",
            "com.example.shop.old.ExampleLegacy"} <= own
    assert f"{FW}.cache.ExampleEhCacheManager" not in own                  # a class of a jar
    assert "com.example.shop.other.ExampleSame" not in own                 # same name, another package


def test_the_own_classes_reach_the_plan_and_the_dispatcher_reader(tmp_path, rules, monkeypatch):
    from sbmig.fwupgrade import pipeline
    seen = {}
    for mod, name in ((pipeline.contextxml, "plan_context"), (pipeline.dispatcher, "read_dispatcher")):
        real = getattr(mod, name)

        def spy(*a, _real=real, _name=name, **kw):
            seen.setdefault(_name, kw)
            return _real(*a, **kw)
        spy.__signature__ = __import__("inspect").signature(real)
        monkeypatch.setattr(mod, name, spy)
    classic(tmp_path)
    p = tmp_path / "src/main/resources/applicationContext.xml"
    p.write_text(p.read_text().replace(BEANS, BEANS + '  <bean id="mon" class="com.example.shop.web.OrderService"/>\n', 1))
    run(tmp_path, rules)
    tree = seen["plan_context"]["tree"]
    if "own_classes" not in {f.name for f in __import__("dataclasses").fields(tree)}:
        pytest.skip("TreeFacts has no own_classes yet")
    assert "com.example.shop.web.OrderService" in tree.own_classes
    if "own_classes" in seen.get("read_dispatcher", {}):
        assert seen["read_dispatcher"]["own_classes"] is tree.own_classes


def test_a_survey_over_its_budget_is_incomplete(tmp_path, rules, monkeypatch):
    from sbmig.fwupgrade import pipeline
    monkeypatch.setattr(pipeline, "_MAX_ENTRIES", 5)
    classic(tmp_path)
    assert not _survey(tmp_path, rules).complete


# ---------------------------------------------------------------- whether a module's framework version rises

_BOOT_PARENT = ("<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>"
                "<version>4.1.0</version><relativePath/></parent>")
_IN_ROOT = "<parent><groupId>com.example.shop</groupId><artifactId>shop</artifactId><version>1.0.0</version></parent>"
_WEBMVC = ("<dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-webmvc"
           "</artifactId></dependency>")
_BOOT_PLUGIN = ("<build><plugins><plugin><groupId>org.springframework.boot</groupId>"
                "<artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build>")


def _pom(artifact: str, *, packaging: str = "jar", deps: str = "", parent: str = "", props: str = "",
         extra: str = "", group: str = "com.example.shop", version: str = "1.0.0") -> str:
    return (DECL + '<project xmlns="http://maven.apache.org/POM/4.0.0">\n  <modelVersion>4.0.0</modelVersion>\n'
            f"  {parent}\n  <groupId>{group}</groupId><artifactId>{artifact}</artifactId><version>{version}</version>\n"
            f"  <packaging>{packaging}</packaging>\n" + (f"  <properties>{props}</properties>\n" if props else "")
            + f"  <dependencies>{deps}</dependencies>\n{extra}</project>\n")


def _core(version: str = "1.0.0", extra: str = "") -> str:
    v = f"<version>{version}</version>" if version else ""
    return f"<dependency><groupId>{FW}</groupId><artifactId>{CORE}</artifactId>{v}{extra}</dependency>"


def _root(mods: list[str], extra: str = "", props: str = "") -> str:
    m = "".join(f"<module>{x}</module>" for x in mods)
    return _pom("shop", packaging="pom", parent=_BOOT_PARENT, props=props, extra=f"  <modules>{m}</modules>\n{extra}")


def _boot_app(root: Path, mod: str, deps: str, *, parent: str = _IN_ROOT, group: str = "com.example.shop",
              version: str = "1.0.0", pkg: str = "com.example.shop.app") -> None:
    write(root, f"{mod}/pom.xml", _pom(mod, deps=deps + _WEBMVC, parent=parent, extra=_BOOT_PLUGIN, group=group,
                                       version=version))
    write(root, f"{mod}/src/main/java/{pkg.replace('.', '/')}/App.java",
          f"package {pkg};\n@org.springframework.boot.autoconfigure.SpringBootApplication\npublic class App {{}}\n")


def _variant_type_first(r: Path) -> None:
    dm = ("  <dependencyManagement><dependencies>" + _core("2.0.0", "<type>test-jar</type>") + _core("1.0.0")
          + "</dependencies></dependencyManagement>\n")
    write(r, "pom.xml", _root(["app"], extra=dm))
    _boot_app(r, "app", _core(""))


def _variant_inner_bom(r: Path) -> None:
    write(r, "bom/pom.xml", _pom("bom", packaging="pom", extra="  <dependencyManagement><dependencies>" + _core()
                                 + "</dependencies></dependencyManagement>\n"))
    imp = ("  <dependencyManagement><dependencies><dependency><groupId>com.example.shop</groupId><artifactId>bom"
           "</artifactId><version>1.0.0</version><type>pom</type><scope>import</scope></dependency></dependencies>"
           "</dependencyManagement>\n")
    write(r, "pom.xml", _root(["bom", "app"], extra=imp))
    _boot_app(r, "app", _core(""))


def _variant_no_own_version(r: Path) -> None:
    write(r, "pom.xml", _root(["lib", "app"]))
    write(r, "lib/pom.xml", _pom("lib", parent=_IN_ROOT, deps=_core()))
    write(r, "lib/src/main/java/com/example/shop/lib/L.java", "package com.example.shop.lib;\npublic class L {}\n")
    _boot_app(r, "app", "<dependency><groupId>com.example.shop</groupId><artifactId>lib</artifactId>"
                        "<version>1.0.0</version></dependency>")


def _variant_fw_group_sibling(r: Path) -> None:
    write(r, "pom.xml", _pom("example-fw-shop", packaging="pom", parent=_BOOT_PARENT, group=FW, version="3.0.0",
                             extra="  <modules><module>example-fw-ext</module><module>app</module></modules>\n"))
    par = (f"<parent><groupId>{FW}</groupId><artifactId>example-fw-shop</artifactId><version>3.0.0</version>"
           "</parent>")
    write(r, "example-fw-ext/pom.xml", _pom("example-fw-ext", parent=par, group=FW, version="3.0.0", deps=_core()))
    write(r, "example-fw-ext/src/main/java/com/example/fw/ext/E.java", "package com.example.fw.ext;\npublic class E {}\n")
    _boot_app(r, "app", f"<dependency><groupId>{FW}</groupId><artifactId>example-fw-ext</artifactId>"
                        "<version>${project.version}</version></dependency>", parent=par, group=FW, version="3.0.0",
              pkg="com.example.shopapp")


@pytest.mark.parametrize("variant", [_variant_type_first, _variant_inner_bom, _variant_no_own_version,
                                     _variant_fw_group_sibling])
def test_a_module_whose_framework_version_rises_through_its_chain_is_changed(tmp_path, variant):
    """docs/FW-UPGRADE.md section 11: `changed` is "true" when the module's family version, resolved on the
    planned poms, rises, also when the version text lives higher in its chain or comes through an in-tree module
    it depends on."""
    rules = load_rules("Example", {"upgrade": {"min_version": TARGET}})
    variant(tmp_path)
    s = upgradable_summary(tmp_path, rules, core_match)
    assert s.upgradable, s.reason
    res = run(tmp_path, rules)
    rows = {r["path"]: r for r in res.modules}
    assert rows["app"]["changed"] == "true", rows


def test_the_reactor_jar_raised_through_the_root_property_is_changed(tmp_path):
    from tests.fwupgrade.test_fixture_upgrade import upgrade as fixture_upgrade
    _root_dir, res, _asis, _summary = fixture_upgrade("fw-upgrade-reactor", tmp_path)
    rows = {r["path"]: r for r in res.modules}
    assert rows["stock-core"]["changed"] == "true"
    assert not any(e.path.startswith("stock-core/") for e in res.edits)         # no edit of its own


def test_a_jar_already_on_the_target_and_untouched_is_not_changed(tmp_path):
    rules = load_rules("Example", {"upgrade": {"min_version": TARGET}})
    # the root is already what the plan would make of it, so no pom of jarnew's chain is edited
    write(tmp_path, "pom.xml", _root(["jarnew", "app"], props="<java.version>21</java.version>").replace(
        "<dependencies></dependencies>", "<dependencies/>"))
    write(tmp_path, "jarnew/pom.xml", _pom("jarnew", parent=_IN_ROOT, deps=_core("2.0.0")))
    _boot_app(tmp_path, "app", _core("1.0.0"))
    res = run(tmp_path, rules)
    rows = {r["path"]: r for r in res.modules}
    assert rows["app"]["changed"] == "true"
    assert not any(e.path == "pom.xml" or e.path.startswith("jarnew/") for e in res.edits), [e.path for e in res.edits]
    assert rows["jarnew"]["changed"] == "false", rows


def test_the_classes_web_xml_names_are_own_classes_when_the_tree_builds_them(tmp_path, rules, monkeypatch):
    """docs/FW-UPGRADE.md section 5.2: a project filter, servlet or listener named like the framework's is the
    project's; the set that reaches `plan_web` holds them, and a class of a jar does not."""
    from sbmig.fwupgrade import pipeline
    body = ("  <filter><filter-name>own</filter-name><filter-class>com.example.shop.web.ExampleLazyFilter</filter-class>"
            "</filter><filter-mapping><filter-name>own</filter-name><url-pattern>/*</url-pattern></filter-mapping>\n"
            f"  <filter><filter-name>fw</filter-name><filter-class>{FW}.mvc.ExampleLazyTransactionReleaseFilter"
            "</filter-class></filter><filter-mapping><filter-name>fw</filter-name><url-pattern>/*</url-pattern>"
            "</filter-mapping>\n"
            "  <servlet><servlet-name>report</servlet-name><servlet-class>com.example.shop.web.ExampleReport"
            "</servlet-class></servlet><servlet-mapping><servlet-name>report</servlet-name>"
            "<url-pattern>/report</url-pattern></servlet-mapping>\n"
            "  <listener><listener-class>com.example.shop.web.ExampleStartup</listener-class></listener>\n")
    classic(tmp_path, web_body=body)
    for name in ("ExampleLazyFilter", "ExampleReport", "ExampleStartup"):
        write(tmp_path, f"src/main/java/com/example/shop/web/{name}.java", f"package com.example.shop.web;\n")
    sv = _survey(tmp_path, rules)
    assert {"com.example.shop.web.ExampleLazyFilter", "com.example.shop.web.ExampleReport",
            "com.example.shop.web.ExampleStartup"} <= sv.own_classes
    assert f"{FW}.mvc.ExampleLazyTransactionReleaseFilter" not in sv.own_classes
    seen = {}
    real = pipeline.webplan.plan_web

    def spy(*a, **kw):
        if "own_classes" in kw:
            seen["own"] = kw["own_classes"]
        return real(*a, **kw)
    spy.__signature__ = __import__("inspect").signature(real)
    monkeypatch.setattr(pipeline.webplan, "plan_web", spy)
    run(tmp_path, rules)
    assert "com.example.shop.web.ExampleLazyFilter" in seen["own"] and "com.example.shop.web.ExampleStartup" in seen["own"]


_LANG = "<dependency><groupId>org.apache.commons</groupId><artifactId>commons-lang3</artifactId>{v}</dependency>"


@pytest.mark.parametrize("managed", [False, True])
def test_a_module_whose_in_tree_parent_pom_is_edited_is_changed(tmp_path, rules, managed):
    """A module that declares no framework artifact inherits the root pom the plan edits (the Boot parent, a
    management entry handed to the Boot BOM): what it inherits changes, so its row says "true"."""
    dm = ("  <dependencyManagement><dependencies>" + _LANG.format(v="<version>3.12.0</version>")
          + "</dependencies></dependencyManagement>\n") if managed else ""
    write(tmp_path, "pom.xml", _pom("shop", packaging="pom",
                                    extra="  <modules><module>classic</module><module>util</module></modules>\n" + dm))
    classic(tmp_path / "classic", pom_text=_pom("classic", packaging="war", parent=_IN_ROOT, deps=_core()))
    write(tmp_path, "util/pom.xml", _pom("util", parent=_IN_ROOT, deps=_LANG.format(v="") if managed else ""))
    write(tmp_path, "util/src/main/java/com/example/shop/util/U.java", "package com.example.shop.util;\npublic class U {}\n")
    res = run(tmp_path, rules)
    assert any(e.path == "pom.xml" for e in res.edits)
    assert not any(e.path.startswith("util/") for e in res.edits)
    assert {r["path"]: r for r in res.modules}["util"]["changed"] == "true"


# ---------------------------------------------------------------- where the application class sits (section 9)

ROOT_DIR = "src/main/java/com/example/shop"


def _generated(res: UpgradeResult) -> list[str]:
    return sorted(e.path for e in res.edits if e.kind == EDIT_WRITE and e.path.endswith(".java"))


def test_the_application_class_sits_in_the_root_package_and_scans_the_generated_one(tmp_path, rules):
    classic(tmp_path)
    write(tmp_path, "src/main/java/Loose.java", "class Loose {}\n")          # a default-package class is ignored
    res = run(tmp_path, rules)
    assert res.upgraded and not res.errors and check_result(tmp_path, res) == []
    text = data_of(res, APP).decode()
    assert text.startswith("package com.example.shop;\n")
    assert '@SpringBootApplication(scanBasePackages = "com.example.shop.boot")' in text
    others = [p for p in _generated(res) if p != APP]
    assert all(p.startswith(f"{ROOT_DIR}/boot/") for p in others)


def test_packages_outside_the_group_id_give_their_common_prefix(tmp_path, rules):
    write(tmp_path, "pom.xml", pom())
    write(tmp_path, "src/main/webapp/WEB-INF/web.xml", web_xml(
        "<filter><filter-name>z</filter-name><filter-class>org.sample.trade.web.Z</filter-class></filter>"
        "<filter-mapping><filter-name>z</filter-name><url-pattern>/*</url-pattern></filter-mapping>"))
    write(tmp_path, "src/main/java/org/sample/trade/web/Z.java", "package org.sample.trade.web;\npublic class Z {}\n")
    write(tmp_path, "src/main/java/org/sample/trade/dao/D.java", "package org.sample.trade.dao;\npublic class D {}\n")
    res = run(tmp_path, rules)
    assert res.upgraded and not res.errors and check_result(tmp_path, res) == []
    text = data_of(res, "src/main/java/org/sample/trade/ShopWebApplication.java").decode()
    assert text.startswith("package org.sample.trade;\n")
    assert 'scanBasePackages = "com.example.shop.boot"' in text              # the generated package is the old rule's
    reg = data_of(res, f"{ROOT_DIR}/boot/WebXmlRegistrations.java").decode()
    assert reg.startswith("package com.example.shop.boot;")


def test_a_taken_class_name_gets_boot_in_front_and_two_taken_names_are_an_error(tmp_path, rules):
    own = "package com.example.shop;\npublic class ShopWebApplication {}\n"
    classic(tmp_path)
    write(tmp_path, APP, own)
    res = run(tmp_path, rules)
    assert res.upgraded and not res.errors and check_result(tmp_path, res) == []
    assert APP not in by_path(res)
    text = data_of(res, f"{ROOT_DIR}/BootShopWebApplication.java").decode()
    assert "public class BootShopWebApplication extends" in text
    assert "SpringApplication.run(BootShopWebApplication.class, args);" in text
    write(tmp_path, f"{ROOT_DIR}/BootShopWebApplication.java", own.replace("ShopWeb", "BootShopWeb"))
    res = run(tmp_path, rules)
    assert res.errors == [f"{ROOT_DIR}/BootShopWebApplication.java: the application class would overwrite an existing "
                          "file"]
