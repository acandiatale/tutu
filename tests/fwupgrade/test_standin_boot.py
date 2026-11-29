"""The framework stand-in's Boot line (example-fw-core 2.0.0) behaves like docs/FW-UPGRADE.md section 2.1 says.

Two tiny war projects are built offline against Spring Boot 4.1.0 and the installed stand-in, and their contexts are
started in a child JVM (``tests/fwupgrade/standin.py``). Skipped with a reason when Maven, a JDK 21, the stand-in
(``fixtures/libs/install.sh``) or a Boot 4.1.0 artifact is missing."""
from __future__ import annotations

import pytest

from tests.fwupgrade.standin import build, ensure_installed, start, write_war_project

pytestmark = pytest.mark.integration

FW = "com.example.fw"
CORE_NAMES = ("cacheManager", "serviceLoader", "serviceManager")
JDBC_NAMES = ("queryLoader", "queryManager", "columnManager")

# The classic context a project keeps after the upgrade: two core beans it defines itself (they must win over the
# auto-configuration), an alias that points the project's old datasource id at Boot's `dataSource`, a DAO and a
# transaction manager that refer to it.
CLASSIC_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans"
       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
       xsi:schemaLocation="http://www.springframework.org/schema/beans
                           https://www.springframework.org/schema/beans/spring-beans.xsd">

    <!-- kept core beans: an extra property each -->
    <bean id="cacheManager" class="{FW}.cache.ExampleJCSCacheManager">
        <property name="configLocation" value="cache/shop.ccf"/>
    </bean>
    <bean id="serviceManager" class="{FW}.service.ExampleServiceManagerImpl">
        <property name="cacheManager" ref="cacheManager"/>
        <property name="serviceLoader" ref="serviceLoader"/>
        <property name="preloading" value="true"/>
    </bean>

    <alias name="dataSource" alias="shopDataSource"/>

    <bean id="shopDao" class="{FW}.dao.ExampleJdbcDao">
        <property name="dataSource" ref="shopDataSource"/>
        <property name="queryManager" ref="queryManager"/>
    </bean>
    <bean id="transactionManager" class="{FW}.tx.ExampleDataSourceTransactionManager">
        <property name="dataSource" ref="shopDataSource"/>
    </bean>
</beans>
"""
H2 = {"spring.datasource.url": "jdbc:h2:mem:standin;DB_CLOSE_DELAY=-1", "spring.datasource.username": "sa"}


@pytest.fixture(scope="module")
def tools():
    return ensure_installed()


@pytest.fixture(scope="module")
def plain(tools, tmp_path_factory):
    """A war project with no XML and no datasource: everything comes from the auto-configuration."""
    return build(write_war_project(tmp_path_factory.mktemp("plain") / "p"), tools=tools)


@pytest.fixture(scope="module")
def classic(tools, tmp_path_factory):
    """A war project with the JDBC starter, H2 and the classic XML above."""
    root = write_war_project(tmp_path_factory.mktemp("classic") / "p", context_xml=CLASSIC_XML, jdbc=True,
                             resources={"service/shop/order-service.xml": "<service/>\n"})
    return build(root, tools=tools)


def _started(built, props=None, **kw):
    res = start(built, props or {}, **kw)
    assert res.ok, f"{res.error}\n{res.log[-4000:]}"
    return res


def test_default_beans_appear(plain):
    res = _started(plain, requests=["/orders/list.json", "/top.json"])
    assert res.app_class == "com.example.shop.boot.ShopApplication"
    assert res.cls("cacheManager") == f"{FW}.cache.ExampleEhCacheManager"
    assert res.cls("serviceLoader") == f"{FW}.service.ExampleServiceLoader"
    assert res.cls("serviceManager") == f"{FW}.service.ExampleServiceManagerImpl"
    assert res.ref("serviceManager", "cacheManager") == "cacheManager"
    assert res.ref("serviceManager", "serviceLoader") == "serviceLoader"
    assert res.value("serviceManager", "preloading") == "false"
    assert res.value("serviceLoader", "rootPath") == "service"
    # both controllers behind one handler mapping, on by default
    assert res.mappings["exampleHandlerMapping"] == {"/**/*.mvc": "exampleSimpleController",
                                                    "/**/*.json": "exampleJsonController"}
    assert res.cls("exampleSimpleController") == f"{FW}.mvc.ExampleSimpleController"
    assert res.ref("exampleJsonController", "serviceManager") == "serviceManager"
    # `*.json` answers at any depth, like the servlet extension mapping it replaces
    assert res.http["/orders/list.json"]["status"] == 200, res.http
    assert res.http["/top.json"] == {"status": 200, "body": '{"result":"OK"}'}, res.http
    # the filter is off by default; no datasource, so no query beans
    assert not res.names_of("ExampleLazyTransactionReleaseFilter")
    for name in JDBC_NAMES:
        assert name not in res.beans, name


def test_properties_choose_the_other_classes(plain):
    res = _started(plain, {"example.cache.type": "jcs", "example.service.loader": "db",
                           "example.service.root-path": "svc", "example.service.preloading": "true"})
    assert res.cls("cacheManager") == f"{FW}.cache.ExampleJCSCacheManager"
    assert res.cls("serviceLoader") == f"{FW}.service.ExampleServiceDBLoader"
    assert res.value("serviceLoader", "rootPath") == "svc"
    assert res.value("serviceManager", "preloading") == "true"
    assert not res.names_of("ExampleEhCacheManager") and not res.names_of("ExampleServiceLoader")
    assert res.env["example.cache.type"] == "jcs"


def test_extra_files_are_read_as_a_list(plain):
    res = _started(plain, {"example.service.extra-files": "a-service.xml,b-service.xml"})
    assert res.value("serviceLoader", "extraFilesText") == "a-service.xml,b-service.xml"


def test_json_switch_removes_the_json_mapping(plain):
    res = _started(plain, {"example.web.json.enabled": "false", "example.web.mvc.url-pattern": "*.do"},
                   requests=["/orders/list.json", "/top.json"])
    assert res.mappings["exampleHandlerMapping"] == {"/**/*.do": "exampleSimpleController"}
    assert "exampleJsonController" not in res.beans
    assert res.http["/orders/list.json"]["status"] == 404, res.http
    assert res.http["/top.json"]["status"] == 404, res.http


def test_both_switches_off_leave_no_mapping(plain):
    res = _started(plain, {"example.web.json.enabled": "false", "example.web.mvc.enabled": "false"})
    assert "exampleHandlerMapping" not in res.beans
    assert not res.names_of("ExampleSimpleController") and not res.names_of("ExampleJsonController")


def test_lazy_tx_filter_behind_its_switch(plain):
    res = _started(plain, {"example.web.filter.lazy-tx.enabled": "true"}, requests=["/a.json"])
    assert res.names_of("ExampleLazyTransactionReleaseFilter") == ["exampleLazyTransactionReleaseFilter"]
    assert res.http["/a.json"]["status"] == 200


def test_xml_beans_of_the_same_name_win_and_nothing_collides(classic):
    # Boot refuses to override a bean definition, so a start without error is the "no collision" proof.
    res = _started(classic)
    assert res.cls("cacheManager") == f"{FW}.cache.ExampleJCSCacheManager"      # XML class, not the default
    assert res.value("cacheManager", "configLocation") == "cache/shop.ccf"
    assert not res.names_of("ExampleEhCacheManager")
    assert res.value("serviceManager", "preloading") == "true"                  # the XML value, key not set
    assert res.env["example.service.preloading"] is None
    assert res.value("serviceManager", "loadedCount") == "1"                    # service/shop/order-service.xml
    assert res.ref("serviceManager", "cacheManager") == "cacheManager"
    for name in CORE_NAMES:
        assert len([n for n in res.beans if n == name]) == 1
    assert res.names_of("ExampleServiceManagerImpl") == ["serviceManager"]


def test_jdbc_beans_appear_only_with_a_datasource(plain, classic):
    without = _started(plain)
    with_ds = _started(classic, H2)
    for name in JDBC_NAMES:
        assert name not in without.beans
    assert with_ds.cls("queryLoader") == f"{FW}.query.ExampleQueryLoader"
    assert with_ds.cls("queryManager") == f"{FW}.query.ExampleQueryManagerImpl"
    assert with_ds.cls("columnManager") == f"{FW}.query.ExampleColumnManager"
    assert with_ds.value("queryLoader", "rootPath") == "query"
    assert with_ds.ref("queryManager", "cacheManager") == "cacheManager"
    assert with_ds.ref("queryManager", "queryLoader") == "queryLoader"
    assert with_ds.ref("queryManager", "dataSource") == "dataSource"


def test_xml_dao_gets_query_manager_and_aliased_datasource(classic):
    res = _started(classic, {**H2, "example.query.root-path": "sql"})
    assert "shopDataSource" in res.beans["dataSource"]["aliases"]
    assert res.cls("dataSource").endswith("HikariDataSource")                   # Boot's, from spring.datasource.*
    assert res.ref("shopDao", "queryManager") == "queryManager"
    assert res.ref("shopDao", "dataSource") == "dataSource"
    assert res.ref("transactionManager", "dataSource") == "dataSource"
    assert res.cls("transactionManager") == f"{FW}.tx.ExampleDataSourceTransactionManager"
    assert res.value("queryLoader", "rootPath") == "sql"
