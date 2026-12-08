"""carry_context, datasource definitions: the result has exactly one datasource, and a definition is removed as
"replaced" only when application.yml holds the replacement (docs/INTERFACES.md "v2.1z-do", Part 3)."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.fwconvert.datasource import scan_datasource
from tests.fwconvert.ctxcarry_helpers import (
    RES,
    RULES,
    assert_only,
    assert_parses,
    assert_refs_resolve,
    beans,
    out,
    paths,
    row_of,
    rows,
    run,
    web_xml,
    write,
)

CTX = "src/main/resources/applicationContext.xml"
WEB = "src/main/webapp/WEB-INF/web.xml"
JDBC = '  <bean id="jdbc" class="org.springframework.jdbc.core.JdbcTemplate" p:dataSource-ref="{}"/>\n'


def _project(tmp_path: Path, body: str, extra: dict | None = None, root: str = "classpath:applicationContext.xml"):
    files = {WEB: web_xml(root), CTX: beans(body), **(extra or {})}
    write(tmp_path, files)
    return {k: v.encode() for k, v in files.items() if k.endswith(".xml") and not k.endswith("web.xml")}


def _reason(tmp_path: Path) -> str:
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.*")
                   if p.suffix in (".xml", ".properties") and p.name != "web.xml")
    return scan_datasource(tmp_path, files, RULES).info.reason


def test_configured_chosen_is_replaced_and_a_second_is_another_datasource(tmp_path):
    origs = _project(tmp_path, """
  <bean id="mainDs" class="org.apache.commons.dbcp2.BasicDataSource"><property name="url" value="jdbc:h2:mem:a"/></bean>
  <bean id="batchDs" class="org.apache.commons.dbcp2.BasicDataSource"><property name="url" value="jdbc:h2:mem:b"/></bean>
""" + JDBC.format("mainDs") + JDBC.format("batchDs").replace('id="jdbc"', 'id="batchJdbc"'))
    r = run(tmp_path)
    assert rows(r) == [("bean", "replaced", "mainDs"), ("bean", "other-datasource", "batchDs"),
                       ("bean", "refers-to-left", "batchJdbc")]
    assert row_of(r, "mainDs").ref == "application.yml" and row_of(r, "batchDs").ref == ""
    copy = out(r, f"{RES}/applicationContext.xml")
    assert copy.count(b'<alias name="dataSource" alias="mainDs"/>') == 1
    assert b"batchDs" not in copy.replace(b'id="batchDs"', b"")
    assert r.datasource_kept == {}
    assert_refs_resolve(r, origs)


NOT_CONFIGURED = {
    # the URL's properties file lies outside the tree
    "unresolved": (('  <context:property-placeholder location="file:/etc/shop/jdbc.properties"/>\n'
                    '  <bean id="dataSource" class="org.apache.commons.dbcp2.BasicDataSource">\n'
                    '    <property name="url" value="${jdbc.url}"/>\n  </bean>\n'), "dataSource"),
    # a pool the datasource step does not accept (no URL property)
    "not_found": (('  <bean id="pool" class="com.zaxxer.hikari.HikariDataSource">\n'
                   '    <property name="dataSourceClassName" value="org.h2.jdbcx.JdbcDataSource"/>\n  </bean>\n'),
                  "pool"),
    "unknown_vendor": (('  <bean id="db2" class="org.apache.commons.dbcp2.BasicDataSource">\n'
                        '    <property name="url" value="jdbc:db2://host:50000/shop"/>\n  </bean>\n'), "db2"),
}


@pytest.mark.parametrize("reason", sorted(NOT_CONFIGURED))
def test_not_configured_keeps_the_definition_as_written(tmp_path, reason):
    body, name = NOT_CONFIGURED[reason]
    origs = _project(tmp_path, body + JDBC.format(name)
                     + '  <bean id="tx" class="org.springframework.jdbc.datasource.DataSourceTransactionManager"'
                       f' p:dataSource-ref="{name}"/>\n')
    assert _reason(tmp_path) == reason
    r = run(tmp_path)
    copy = out(r, f"{RES}/applicationContext.xml")
    # the definition and its JdbcTemplate stay byte for byte; only the transaction manager family goes
    assert_only(origs[CTX], copy, removed=['id="tx"'], added=['alias name="transactionManager" alias="tx"'])
    assert r.datasource_kept == {"name": name, "file": CTX}
    assert rows(r, "bean") == [("bean", "replaced", "tx")]
    assert_parses(r)
    assert_refs_resolve(r, origs)


def test_not_configured_with_two_definitions_keeps_the_chosen_one(tmp_path):
    body = NOT_CONFIGURED["unresolved"][0] + (
        '  <bean id="batchDs" class="org.apache.commons.dbcp2.BasicDataSource">\n'
        '    <property name="url" value="${batch.url}"/>\n  </bean>\n')
    origs = _project(tmp_path, body + JDBC.format("dataSource")
                     + JDBC.format("batchDs").replace('id="jdbc"', 'id="batchJdbc"'))
    r = run(tmp_path)
    assert r.datasource_kept == {"name": "dataSource", "file": CTX}
    assert rows(r, "bean") == [("bean", "other-datasource", "batchDs"), ("bean", "refers-to-left", "batchJdbc")]
    assert row_of(r, "batchDs").ref == ""
    assert_only(origs[CTX], out(r, f"{RES}/applicationContext.xml"), removed=['id="batchDs"', 'id="batchJdbc"'])
    assert_refs_resolve(r, origs)


def test_a_jms_lookup_before_the_pool_is_not_the_datasource(tmp_path):
    body = ('  <jee:jndi-lookup id="jmsFactory" jndi-name="java:comp/env/jms/orders"/>\n'
            + NOT_CONFIGURED["unresolved"][0]
            + '  <bean id="sender" class="x.Sender" p:connectionFactory-ref="jmsFactory"/>\n')
    origs = _project(tmp_path, body + JDBC.format("dataSource"))
    # the datasource step itself picks the lookup (first in file order) and configures nothing
    assert _reason(tmp_path) == "jndi"
    r = run(tmp_path)
    assert r.datasource_kept == {"name": "dataSource", "file": CTX}
    # the placeholder's file is outside the tree, which is the only row
    assert rows(r) == [("property", "file-missing", "file:/etc/shop/jdbc.properties")]
    assert out(r, f"{RES}/applicationContext.xml") == origs[CTX]


def test_no_datasource_definition_at_all(tmp_path):
    _project(tmp_path, '  <bean id="a" class="x.A"/>\n')
    r = run(tmp_path)
    assert r.datasource_kept == {} and rows(r) == []


def test_a_file_whose_only_content_was_the_second_datasource_is_not_carried(tmp_path):
    origs = _project(tmp_path, """
  <bean id="mainDs" class="org.apache.commons.dbcp2.BasicDataSource"><property name="url" value="jdbc:h2:mem:a"/></bean>
  <import resource="classpath:batch.xml"/>
""", {"src/main/resources/batch.xml": beans(
        '  <bean id="batchDs" class="com.zaxxer.hikari.HikariDataSource" p:jdbcUrl="jdbc:h2:mem:b"/>\n')})
    r = run(tmp_path)
    assert paths(r) == [f"{RES}/applicationContext.xml"]
    assert r.imports == ["classpath:applicationContext.xml"]
    assert rows(r) == [("bean", "replaced", "mainDs"), ("bean", "other-datasource", "batchDs")]
    assert_only(origs[CTX], out(r, f"{RES}/applicationContext.xml"), removed=['id="mainDs"', "batch.xml"],
                added=['alias name="dataSource" alias="mainDs"'])


# ---- a JNDI datasource cannot work on the embedded Tomcat ---

MYBATIS = ('  <bean id="sqlSessionFactory" class="org.mybatis.spring.SqlSessionFactoryBean" p:dataSource-ref="{0}"/>\n'
           '  <bean id="txManager" class="org.springframework.jdbc.datasource.DataSourceTransactionManager"'
           ' p:dataSource-ref="{0}"/>\n')


def test_a_lone_jndi_datasource_is_replaced_by_spring_datasource(tmp_path):
    lookup = '  <jee:jndi-lookup id="dataSource" jndi-name="jdbc/appDs" expected-type="javax.sql.DataSource"/>\n'
    origs = _project(tmp_path, lookup + MYBATIS.format("dataSource"))
    assert _reason(tmp_path) == "jndi"
    r = run(tmp_path)
    assert rows(r) == [("bean", "replaced", "dataSource"), ("bean", "replaced", "sqlSessionFactory"),
                       ("bean", "replaced", "txManager")]
    assert row_of(r, "dataSource").ref == "spring.datasource"
    assert r.datasource_kept == {}
    copy = out(r, f"{RES}/applicationContext.xml")
    assert b"jndi-lookup" not in copy
    assert_refs_resolve(r, origs)


def test_a_jndi_datasource_with_another_id_leaves_an_alias(tmp_path):
    origs = _project(tmp_path, '  <jee:jndi-lookup id="appDs" jndi-name="java:comp/env/jdbc/app"/>\n'
                     + MYBATIS.format("appDs") + JDBC.format("appDs"))
    r = run(tmp_path)
    copy = out(r, f"{RES}/applicationContext.xml")
    assert copy.count(b'<alias name="dataSource" alias="appDs"/>') == 1
    assert b'id="jdbc"' in copy
    assert [n for k, w, n in rows(r)] == ["appDs", "sqlSessionFactory", "txManager"]
    assert r.datasource_kept == {}
    assert_refs_resolve(r, origs)


def test_the_bean_form_also_through_a_parent(tmp_path):
    origs = _project(tmp_path, """
  <bean id="jndiBase" class="org.springframework.jndi.JndiObjectFactoryBean" abstract="true"/>
  <bean id="appDs" parent="jndiBase"><property name="jndiName" value="java:comp/env/jdbc/app"/></bean>
""" + JDBC.format("appDs"))
    r = run(tmp_path)
    # the abstract base names no datasource; the child is the lookup and spring.datasource stands in for it
    assert rows(r) == [("bean", "replaced", "appDs")] and row_of(r, "appDs").ref == "spring.datasource"
    copy = out(r, f"{RES}/applicationContext.xml")
    assert b'id="jndiBase"' in copy and b'<alias name="dataSource" alias="appDs"/>' in copy
    assert r.datasource_kept == {}
    assert_refs_resolve(r, origs)
    write(tmp_path, {CTX: beans('  <bean id="ds" class="org.springframework.jndi.JndiObjectFactoryBean"'
                                ' p:jndiName="jdbc/x"/>\n' + JDBC.format("ds"))})
    r = run(tmp_path)
    assert rows(r) == [("bean", "replaced", "ds")] and row_of(r, "ds").ref == "spring.datasource"


def test_a_jndi_primary_and_a_second_pool(tmp_path):
    origs = _project(tmp_path, '  <jee:jndi-lookup id="appDs" jndi-name="jdbc/app"/>\n'
                     '  <bean id="batchDs" class="org.apache.commons.dbcp2.BasicDataSource">\n'
                     '    <property name="url" value="${batch.url}"/>\n  </bean>\n'
                     + JDBC.format("batchDs"))
    r = run(tmp_path)
    assert rows(r) == [("bean", "replaced", "appDs"), ("bean", "other-datasource", "batchDs"),
                       ("bean", "refers-to-left", "jdbc")]
    assert row_of(r, "batchDs").ref == ""
    assert r.datasource_kept == {}
    assert_refs_resolve(r, origs)


def test_a_pool_primary_and_a_second_jndi(tmp_path):
    origs = _project(tmp_path, NOT_CONFIGURED["unresolved"][0]
                     + '  <jee:jndi-lookup id="reportDs" jndi-name="jdbc/report"/>\n' + JDBC.format("dataSource"))
    r = run(tmp_path)
    assert r.datasource_kept == {"name": "dataSource", "file": CTX}
    assert rows(r, "bean") == [("bean", "other-datasource", "reportDs")]
    assert_only(origs[CTX], out(r, f"{RES}/applicationContext.xml"), removed=['id="reportDs"'])
    assert_refs_resolve(r, origs)
