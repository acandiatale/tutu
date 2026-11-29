"""Datasource (6.3): when a BasicDataSource moves to ``spring.datasource.*``, and that a password never travels."""
from __future__ import annotations

import pytest
from lxml import etree

from sbmig.fwupgrade.contextxml import plan_context, read_context
from sbmig.fwupgrade.rules import load_rules

RULES = load_rules("Example")
CTX = "src/main/resources/applicationContext.xml"
SECRET = "Zq7-secret-Pw!"
HEAD = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<beans xmlns="http://www.springframework.org/schema/beans"\n'
        b'       xmlns:p="http://www.springframework.org/schema/p">\n')
TAIL = b"</beans>\n"
# a framework DAO: its dataSource setter takes any DataSource, so the alias of a moved pool is enough
DAO = b'    <bean id="dao" class="com.example.fw.dao.ExampleJdbcDao"><property name="dataSource" ref="ds"/></bean>\n'


def ds(*props: str, cls: str = "org.apache.commons.dbcp2.BasicDataSource", attrs: str = "", bean_id: str = "ds") -> bytes:
    body = "".join(f"        {p}\n" for p in props)
    return (f'    <bean id="{bean_id}" class="{cls}" destroy-method="close"{attrs}>\n{body}    </bean>\n').encode()


BASE = ('<property name="driverClassName" value="${db.driver}"/>', '<property name="url" value="${db.url}"/>',
        '<property name="username" value="${db.user}"/>')


def run(*parts: bytes):
    data = HEAD + b"".join(parts) + TAIL
    cf = read_context(data, CTX, RULES)
    return data, cf, plan_context([cf], RULES)


def kept_reasons(plan) -> list[str]:
    return [i.what for i in plan.items if i.code == "DATASOURCE_KEPT"]


def everything_but_files(cf, plan) -> str:
    """Every text the reader and the plan return, except the file contents themselves."""
    parts = [cf.problem, plan.datasource, repr(plan.counts), repr(sorted(plan.bean_ids)), repr(plan.deleted)]
    parts += [f"{p.key}={p.value} #{p.comment}" for p in plan.props]
    parts += [f"{i.code} {i.file} {i.what}" for i in plan.items]
    for b in cf.beans:
        parts += [b.id, b.cls, repr(b.attrs), repr(b.names)] + [f"{p.name}={p.value}" for p in b.props]
    return "\n".join(parts)


# ---- U3: a literal password stays where it is and goes nowhere ----------------------------------------------------

PLANTS = {
    "attribute": f'<property name="password" value="{SECRET}"/>',
    "value element": f"<property name=\"password\"><value>{SECRET}</value></property>",
    "cdata": f"<property name=\"password\"><value><![CDATA[{SECRET}]]></value></property>",
    "entity escaped": '<property name="password" value="Zq7-secret&#45;Pw&#33;"/>',
    "placeholder default": f'<property name="password" value="${{db.pw:{SECRET}}}"/>',
}


@pytest.mark.parametrize("where", sorted(PLANTS))
def test_u3_literal_password_is_kept_and_never_copied(where):
    bean = ds(*BASE, PLANTS[where])
    data, cf, plan = run(bean, DAO)
    assert plan.datasource == "kept"
    assert not [p for p in plan.props if p.key.startswith("spring.datasource")]
    assert len(kept_reasons(plan)) == 1 and kept_reasons(plan)[0].startswith("password") and kept_reasons(plan)[0].endswith(": ds")
    assert SECRET not in everything_but_files(cf, plan)
    assert plan.files[CTX] == data                           # dbcp2: nothing of section 7 applies
    etree.fromstring(plan.files[CTX])


def test_u3_password_in_a_p_attribute():
    bean = (f'    <bean id="ds" class="org.apache.commons.dbcp2.BasicDataSource" p:url="${{db.url}}" '
            f'p:password="{SECRET}"/>\n').encode()
    data, cf, plan = run(bean, DAO)
    assert plan.datasource == "kept" and SECRET not in everything_but_files(cf, plan)
    assert plan.files[CTX] == data


def test_u3_dbcp_bean_is_left_byte_for_byte():
    # the old pool class still exists on the target line: nothing of the kept bean is rewritten
    bean = ds(*BASE, f'<property name="password" value="{SECRET}"/>', '<property name="maxActive" value="8"/>',
              cls="org.apache.commons.dbcp.BasicDataSource")
    data, cf, plan = run(bean, DAO)
    assert plan.files[CTX] == data
    assert SECRET not in everything_but_files(cf, plan)


def test_url_with_credentials_is_kept_and_not_named():
    url = f"jdbc:oracle:thin:scott/{SECRET}@dbhost:1521:ORCL"
    _data, cf, plan = run(ds(BASE[0], f'<property name="url" value="{url}"/>', BASE[2]), DAO)
    assert plan.datasource == "kept" and kept_reasons(plan) == ["url-credentials: ds"]
    assert SECRET not in everything_but_files(cf, plan) and "dbhost" not in everything_but_files(cf, plan)


def test_password_property_is_withheld_from_the_public_record():
    _, cf, _ = run(ds(*BASE, f'<property name="password" value="{SECRET}"/>'))
    pw = next(p for b in cf.beans for p in b.props if p.name == "password")
    assert pw.kind == "other" and pw.value == ""
    _, cf, _ = run(ds(*BASE, '<property name="password" value="${db.pw}"/>'))
    pw = next(p for b in cf.beans for p in b.props if p.name == "password")
    assert pw.value == "${db.pw}"


# ---- the move -----------------------------------------------------------------------------------------------------


def test_move_with_placeholders_and_options():
    bean = ds(*BASE, '<property name="password" value="${db.pw}"/>', '<property name="minIdle" value="2"/>',
              '<property name="maxActive" value="5"/>', '<property name="maxTotal" value="10"/>',
              '<property name="defaultAutoCommit" value="FALSE"/>', '<property name="validationQuery" value="x"/>',
              '<property name="testOnBorrow" value="true"/>')
    _data, _cf, plan = run(bean, DAO)
    assert plan.datasource == "moved"
    assert [(p.key, p.value) for p in plan.props] == [
        ("spring.datasource.driver-class-name", "${db.driver}"), ("spring.datasource.url", "${db.url}"),
        ("spring.datasource.username", "${db.user}"), ("spring.datasource.password", "${db.pw}"),
        ("spring.datasource.hikari.minimum-idle", "2"), ("spring.datasource.hikari.maximum-pool-size", "10"),
        ("spring.datasource.hikari.auto-commit", "false")]
    assert plan.props[0].comment
    assert [i.what for i in plan.items if i.code == "DATASOURCE_OPTIONS"] == ["not-carried: validationQuery, testOnBorrow"]
    out = plan.files[CTX]
    assert b'<alias name="dataSource" alias="ds"/>' in out and b"BasicDataSource" not in out


def test_move_of_literal_safe_values():
    bean = ds('<property name="driverClassName" value="oracle.jdbc.OracleDriver"/>',
              '<property name="url" value="jdbc:oracle:thin:@dbhost:1521:ORCL"/>',
              '<property name="username" value="shop_app"/>', '<property name="password" value=""/>',
              '<property name="maxTotal" value="0"/>')
    _, _, plan = run(bean, DAO)
    assert plan.datasource == "moved"
    assert {p.key: p.value for p in plan.props} == {
        "spring.datasource.driver-class-name": "oracle.jdbc.OracleDriver",
        "spring.datasource.url": "jdbc:oracle:thin:@dbhost:1521:ORCL",
        "spring.datasource.username": "shop_app"}        # empty password and a pool size below 1 are not written


def test_bean_named_datasource_is_removed_without_an_alias():
    _data, _, plan = run(ds(*BASE, bean_id="dataSource"),
                        b'    <bean id="dao" class="com.example.fw.dao.ExampleJdbcDao" p:dataSource-ref="dataSource"/>\n')
    out = plan.files[CTX]
    assert b"<alias" not in out and b"BasicDataSource" not in out
    assert out == HEAD + b'    <bean id="dao" class="com.example.fw.dao.ExampleJdbcDao" p:dataSource-ref="dataSource"/>\n' + TAIL


@pytest.mark.parametrize("prop,reason", [
    ('<property name="username" value="a b/c"/>', "value-form: ds, username"),
    ('<property name="minIdle" value="${a}${b}"/>', "value-form: ds, minIdle"),
    ('<property name="url" value="jdbc:oracle:thin:@${host}:1521:X"/>', "url-credentials: ds"),
    ('<property name="url" ref="urlBean"/>', "no-url: ds"),
    ('<property name="password" ref="pwBean"/>', "password-form: ds"),
    ('<property name="password" value="#{env.pw}"/>', "password-literal: ds"),
])
def test_bad_value_keeps_the_bean(prop, reason):
    base = [p for p in BASE if not (('"url"' in prop and '"url"' in p) or ('"username"' in prop and '"username"' in p))]
    _, _cf, plan = run(ds(*base, prop), DAO)
    assert plan.datasource == "kept" and kept_reasons(plan) == [reason]


def test_two_datasources_stay():
    _, _, plan = run(ds(*BASE), ds(*BASE, bean_id="ds2"), DAO)
    assert plan.datasource == "kept"
    assert kept_reasons(plan) == ["not-only-datasource: ds", "not-only-datasource: ds2"]


def test_other_datasource_classes_and_jndi_stay():
    hikari = b'    <bean id="ds" class="com.zaxxer.hikari.HikariDataSource"/>\n'
    _, _, plan = run(hikari)
    assert plan.datasource == "kept" and kept_reasons(plan) == ["not-dbcp: ds"]
    jee = (b'<beans xmlns="http://www.springframework.org/schema/beans" '
           b'xmlns:jee="http://www.springframework.org/schema/jee">\n'
           b'    <jee:jndi-lookup id="ds" jndi-name="jdbc/shop"/>\n</beans>\n')
    plan = plan_context([read_context(jee, CTX, RULES)], RULES)
    assert plan.datasource == "kept" and kept_reasons(plan) == ["jndi-lookup: ds"]


def test_transaction_manager_is_not_a_datasource():
    tx = b'    <bean id="tx" class="org.springframework.jdbc.datasource.DataSourceTransactionManager"/>\n'
    _, _, plan = run(ds(*BASE), tx)
    assert plan.datasource == "moved"


def test_no_datasource_at_all():
    _, _, plan = run(DAO)
    assert plan.datasource == "none" and not kept_reasons(plan)


def test_datasource_with_constructor_or_other_attribute_stays():
    _, _, plan = run(ds(*BASE, '<constructor-arg value="x"/>'))
    assert kept_reasons(plan) == ["constructor-arguments: ds"]
    _, _, plan = run(ds(*BASE, attrs=' depends-on="init"'))
    assert kept_reasons(plan) == ["bean-attributes: ds"]


# ---- U14 ----------------------------------------------------------------------------------------------------------


def test_u14_dbcp_datasource_that_stays_keeps_its_class_and_properties():
    bean = ds(*BASE, f'<property name="password" value="{SECRET}"/>', '<property name="maxActive" value="8"/>',
              '<property name="maxWait" value="1000"/>', cls="org.apache.commons.dbcp.BasicDataSource")
    data, _, plan = run(bean, DAO)
    assert plan.files[CTX] == data and plan.counts["xml_fixes"] == 0
    etree.fromstring(plan.files[CTX])


def test_embedded_database_from_the_rules_is_a_datasource():
    xml = (b'<beans xmlns="http://www.springframework.org/schema/beans" '
           b'xmlns:jdbc="http://www.springframework.org/schema/jdbc">\n'
           b'    <jdbc:embedded-database id="ds" type="H2"/>\n</beans>\n')
    plan = plan_context([read_context(xml, CTX, RULES)], RULES)
    assert plan.datasource == "kept" and kept_reasons(plan) == ["not-dbcp: ds"]
    off = load_rules("Example")
    off.data["datasource"]["namespace_elements"] = ["jndi-lookup"]
    assert plan_context([read_context(xml, CTX, off)], off).datasource == "none"


@pytest.mark.parametrize("where", sorted(PLANTS))
def test_a_bean_that_stays_is_unchanged_and_its_password_is_in_no_record(where):
    bean = ds(*BASE, PLANTS[where], '<property name="maxActive" value="8"/>',
              cls="org.apache.commons.dbcp.BasicDataSource")
    data, cf, plan = run(bean, DAO)
    assert plan.files[CTX] == data
    ds_bean = next(b for b in cf.beans if b.id == "ds")
    assert all(SECRET not in p.value and "Zq7" not in p.value for p in ds_bean.props)
    assert all(SECRET not in v for v in ds_bean.attrs.values())
    pw = next(p for p in ds_bean.props if p.name == "password")
    assert pw.kind == "other" and pw.value == ""
    assert SECRET not in everything_but_files(cf, plan)


# ---- proxies, references, pool differences, codes (docs/FW-UPGRADE.md section 6.3) --------------------------------

from sbmig.fwupgrade.datasource import DATASOURCE_KEPT_REASONS, DATASOURCE_OPTION_REASONS


@pytest.mark.parametrize("proxy", ["org.springframework.jdbc.datasource.TransactionAwareDataSourceProxy",
                                   "org.springframework.jdbc.datasource.LazyConnectionDataSourceProxy",
                                   "com.example.shop.db.AuditDataSourceProxy"])
def test_a_datasource_wrapped_by_a_proxy_stays(proxy):
    wrap = (f'    <bean id="ds" class="{proxy}">\n'
            '        <property name="targetDataSource" ref="pool"/>\n    </bean>\n').encode()
    data, _, plan = run(ds(*BASE, bean_id="pool"), wrap, DAO)
    assert plan.datasource == "kept"
    assert kept_reasons(plan) == ["not-only-datasource: pool", "not-dbcp: ds"]
    assert plan.files[CTX] == data                             # dbcp2: no fix, nothing removed
    assert "QueryManagerImpl" not in "".join(i.what for i in plan.items)


@pytest.mark.parametrize("user", [
    # a bean that is no datasource takes the pool under another property name
    b'    <bean id="holder" class="com.example.shop.Holder"><property name="targetDataSource" ref="ds"/></bean>\n',
    b'    <bean id="tpl" class="com.example.shop.db.ShopRepository"><constructor-arg ref="ds"/></bean>\n',
    b'    <alias name="ds" alias="mainDs"/>\n',
    b'    <bean id="m" class="com.example.shop.Registry"><property name="names"><props>'
    b'<prop key="main">ds</prop></props></property></bean>\n',
    b'    <bean id="h" class="com.example.shop.Holder" p:target-ref="ds"/>\n',
])
def test_any_reference_that_is_not_a_datasource_property_keeps_the_bean(user):
    data, _, plan = run(ds(*BASE), DAO, user)
    assert plan.datasource == "kept" and kept_reasons(plan) == ["referenced-otherwise: ds"]
    assert plan.files[CTX] == data


def test_reference_from_another_file_counts():
    other = HEAD + b'    <bean id="holder" class="com.example.shop.Holder" p:target-ref="ds"/>\n' + TAIL
    files = [read_context(HEAD + ds(*BASE) + DAO + TAIL, CTX, RULES),
             read_context(other, "src/main/resources/context-other.xml", RULES)]
    plan = plan_context(files, RULES)
    assert plan.datasource == "kept" and kept_reasons(plan) == ["referenced-otherwise: ds"]


def test_datasource_property_references_in_every_form_allow_the_move():
    users = (b'    <bean id="a" class="com.example.fw.dao.ExampleJdbcDao"><property name="dataSource" ref="ds"/></bean>\n'
             b'    <bean id="b" class="com.example.fw.dao.ExampleJdbcDao"><property name="dataSource"><ref bean="ds"/></property>'
             b'</bean>\n'
             b'    <bean id="c" class="org.springframework.jdbc.core.JdbcTemplate" p:dataSource-ref="ds"/>\n'
             b'    <bean id="d" class="com.example.fw.tx.ExampleDataSourceTransactionManager"><property name="dataSource">'
             b'<ref local="ds"/></property>'
             b'</bean>\n')
    _, _, plan = run(ds(*BASE), users)
    assert plan.datasource == "moved"


def test_moved_pool_differences_are_named():
    _, _, plan = run(ds(*BASE, '<property name="validationQuery" value="x"/>'), DAO)
    assert [i.what for i in plan.items if i.code == "DATASOURCE_OPTIONS"] == [
        "not-carried: validationQuery", "pool-size-default: ds", "min-idle-default: ds"]
    _, _, plan = run(ds(*BASE, '<property name="maxActive" value="-1"/>', '<property name="minIdle" value="0"/>'),
                     DAO)
    assert [i.what for i in plan.items if i.code == "DATASOURCE_OPTIONS"] == ["pool-unlimited: ds, maxActive"]
    assert "spring.datasource.hikari.maximum-pool-size" not in [p.key for p in plan.props]
    _, _, plan = run(ds(*BASE, '<property name="maxTotal" value="12"/>', '<property name="minIdle" value="2"/>'),
                     DAO)
    assert [i for i in plan.items if i.code == "DATASOURCE_OPTIONS"] == []


def test_every_datasource_item_uses_a_code_of_the_tuples():
    cases = [(ds(*BASE, f'<property name="password" value="{SECRET}"/>'), DAO), (ds(*BASE), ds(*BASE, bean_id="x")),
             (ds(*BASE),), (ds(*BASE, '<property name="minIdle" value="a b"/>'),),
             (b'    <bean id="j" class="org.springframework.jndi.JndiObjectFactoryBean"/>\n',),
             (ds(*BASE), b'    <alias name="ds" alias="z"/>\n')]
    for parts in cases:
        _, _, plan = run(*parts)
        for i in plan.items:
            code = i.what.split(":", 1)[0]
            if i.code == "DATASOURCE_KEPT":
                assert code in DATASOURCE_KEPT_REASONS, i
            if i.code == "DATASOURCE_OPTIONS":
                assert code in DATASOURCE_OPTION_REASONS, i


def test_an_id_that_is_not_a_plain_name_is_left_out_of_items():
    bean = ds(*BASE, f'<property name="password" value="{SECRET}"/>', bean_id="x&lt;y z")
    _, _, plan = run(bean, DAO)
    assert kept_reasons(plan) == ["password-literal"]
    assert all("<" not in i.what and " z" not in i.what for i in plan.items)


def test_every_failing_condition_is_named_in_a_fixed_order():
    from sbmig.fwupgrade.datasource import ITEM_SEPARATOR
    placeholder = (b'    <bean class="org.springframework.context.support.PropertySourcesPlaceholderConfigurer">\n'
                   b'        <property name="location" value="classpath:db.properties"/>\n    </bean>\n')
    bean = ds(*BASE[:2], '<property name="username" value="a b"/>', f'<property name="password" value="{SECRET}"/>',
              '<property name="minIdle" value="x"/>', '<constructor-arg value="1"/>')
    data, cf, plan = run(placeholder, bean, DAO)
    assert plan.datasource == "kept"
    assert kept_reasons(plan) == [ITEM_SEPARATOR.join([
        "placeholder-configurer-kept: ds", "constructor-arguments: ds", "password-literal: ds",
        "value-form: ds, username, minIdle"])]
    assert ITEM_SEPARATOR == "; " and SECRET not in everything_but_files(cf, plan)
    # the reactor fixture's case: fixing the configurer alone would not move the pool, and the item says so
    _, _, plan = run(placeholder, ds(*BASE, f'<property name="password" value="{SECRET}"/>'), DAO)
    assert kept_reasons(plan) == ["placeholder-configurer-kept: ds; password-literal: ds"]


def test_each_part_of_a_kept_item_starts_with_a_code_of_the_tuple():
    bean = ds('<property name="url" value="jdbc:oracle:thin:u/p@h:1:x"/>', bean_id="ds", attrs=' depends-on="x"')
    _, _, plan = run(bean, ds(*BASE, bean_id="other"))
    _, _, plan2 = run(bean)
    for what in kept_reasons(plan) + kept_reasons(plan2):
        for part in what.split("; "):
            assert part.split(":", 1)[0] in DATASOURCE_KEPT_REASONS, part
    assert kept_reasons(plan2) == ["bean-attributes: ds; url-credentials: ds"]



# ---- names outside the bean, plain users, placeholder defaults (section 6.3) --------------------------------------


@pytest.mark.parametrize("extra", [
    b"    <!-- ds: the H2 database of the shop -->\n",
    "    <!-- ds 설정 -->\n".encode(),
    b'    <bean id="cfg" class="java.util.HashMap"/>\n    <!-- see ${ds.url} -->\n',
    b'    <bean id="msg" class="java.lang.String"><constructor-arg value="${ds.url}"/></bean>\n',
    b'    <bean id="jdbcTemplate" class="org.springframework.jdbc.core.JdbcTemplate">\n'
    b'        <constructor-arg ref="ds"/>\n    </bean>\n',
    b'    <bean id="named" class="org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate">\n'
    b'        <constructor-arg><ref bean="ds"/></constructor-arg>\n    </bean>\n',
    b'    <bean id="tx" class="org.springframework.jdbc.support.JdbcTransactionManager" p:dataSource-ref="ds"/>\n',
])
def test_comments_longer_words_and_plain_users_do_not_keep_the_pool(extra):
    # a comment, ${ds.url} or a JdbcTemplate constructor argument does not keep the pool in the XML
    _, _, plan = run(ds(*BASE), extra, DAO)
    assert plan.datasource == "moved", kept_reasons(plan)


@pytest.mark.parametrize("prop,code", [
    ('<property name="username" value="${db.user:Hunter2Secret}"/>', "placeholder-default: ds, username"),
    ('<property name="url" value="${db.url:jdbc:h2:mem:x}"/>', "placeholder-default: ds, url"),
])
def test_a_placeholder_default_for_username_or_url_keeps_the_bean(prop, code):
    # the default would be written to application.properties
    base = [b for b in BASE if not (('"url"' in prop and '"url"' in b) or ('"username"' in prop and '"username"' in b))]
    data, cf, plan = run(ds(*base, prop), DAO)
    assert plan.datasource == "kept" and kept_reasons(plan) == [code]
    assert plan.props == [] and "Hunter2Secret" not in everything_but_files(cf, plan)
    assert plan.files[CTX] == data
    assert "placeholder-default" in DATASOURCE_KEPT_REASONS


def test_an_empty_default_is_still_a_placeholder():
    _, _, plan = run(ds(BASE[0], BASE[1], '<property name="username" value="${db.user:}"/>'), DAO)
    assert plan.datasource == "moved"
    assert ("spring.datasource.username", "${db.user:}") in [(p.key, p.value) for p in plan.props]


@pytest.mark.parametrize("other", [
    b'    <bean id="dbInfo" class="java.lang.StringBuilder"><constructor-arg value="#{ds.url}"/></bean>\n',
    b'    <bean id="poolMax" class="org.springframework.beans.factory.config.MethodInvokingFactoryBean">'
    b'<property name="targetObject" ref="ds"/><property name="targetMethod" value="getMaxTotal"/></bean>\n',
    b'    <bean id="dao" class="com.example.shop.Dao"><property name="dataSource" ref="ds"/></bean>\n',
])
def test_any_occurrence_in_another_kept_file_keeps_the_datasource(other):
    other_cf = read_context(HEAD + other + TAIL, "src/main/resources/rep-servlet.xml", RULES)
    data = HEAD + ds(*BASE) + DAO + TAIL
    plan = plan_context([read_context(data, CTX, RULES)], RULES, other_files=[other_cf])
    assert plan.datasource == "kept" and kept_reasons(plan) == ["referenced-otherwise: ds"]
    assert plan_context([read_context(data, CTX, RULES)], RULES, other_files=[]).datasource == "moved"


def test_other_files_without_the_name_or_with_it_in_a_comment_let_it_move():
    other = read_context(HEAD + b"    <!-- ds is the shop pool -->\n    <bean id=\"x\" class=\"java.lang.Object\"/>\n"
                         + TAIL, "src/main/resources/x.xml", RULES)
    plan = plan_context([read_context(HEAD + ds(*BASE) + DAO + TAIL, CTX, RULES)], RULES, other_files=[other])
    assert plan.datasource == "moved"


def test_an_unreadable_other_file_keeps_the_datasource():
    bad = read_context(b"<beans>", "src/main/resources/x.xml", RULES)
    plan = plan_context([read_context(HEAD + ds(*BASE) + DAO + TAIL, CTX, RULES)], RULES, other_files=[bad])
    assert plan.datasource == "kept"



@pytest.mark.parametrize("user", [
    # a project bean takes the pool through a dataSource property: its setter may be typed to the old pool class
    b'    <bean id="monitor" class="com.example.shop.db.PoolMonitor"><property name="dataSource" ref="ds"/></bean>\n',
    b'    <bean id="monitor" class="com.example.shop.db.PoolMonitor" p:dataSource-ref="ds"/>\n',
    # a project class named like a Spring JDBC user is not Spring's
    b'    <bean id="tpl" class="com.example.shop.db.JdbcTemplate"><constructor-arg ref="ds"/></bean>\n',
])
def test_a_project_bean_that_takes_the_pool_keeps_it(user):
    _, _, plan = run(ds(*BASE), DAO, user)
    assert plan.datasource == "kept" and kept_reasons(plan) == ["referenced-otherwise: ds"]


@pytest.mark.parametrize("tree,reason", [
    ("override", "property-override: ds"), ("incomplete", "context-not-complete: ds"),
    ("parent", "referenced-otherwise: ds"),
])
def test_the_tree_keeps_the_datasource(tree, reason):
    from sbmig.fwupgrade.contextxml import TreeFacts
    facts = {"override": TreeFacts(overrides=True), "incomplete": TreeFacts(complete=False),
             "parent": TreeFacts(parents_named=frozenset({"ds"}))}[tree]
    data = HEAD + ds(*BASE) + DAO + TAIL
    plan = plan_context([read_context(data, CTX, RULES)], RULES, tree=facts)
    assert plan.datasource == "kept" and kept_reasons(plan) == [reason]
    assert plan.files[CTX] == data
    assert "property-override" in DATASOURCE_KEPT_REASONS


def test_a_property_override_in_the_files_themselves_keeps_the_datasource():
    over = (b'<beans xmlns="http://www.springframework.org/schema/beans" '
            b'xmlns:context="http://www.springframework.org/schema/context">\n'
            b'    <context:property-override location="classpath:o.properties"/>\n' + ds(*BASE) + DAO + TAIL)
    plan = plan_context([read_context(over, CTX, RULES)], RULES)
    assert plan.datasource == "kept" and kept_reasons(plan)[0].startswith("property-override: ds")


def test_an_own_class_named_like_a_framework_class_keeps_the_pool():
    from sbmig.fwupgrade.contextxml import TreeFacts
    monitor = (b'    <bean id="poolMonitor" class="com.example.shop.db.ExamplePoolMonitor">'
               b'<property name="dataSource" ref="ds"/></bean>\n')
    data = HEAD + ds(*BASE) + DAO + monitor + TAIL
    own = TreeFacts(own_classes=frozenset({"com.example.shop.db.ExamplePoolMonitor"}))
    plan = plan_context([read_context(data, CTX, RULES)], RULES, tree=own)
    assert plan.datasource == "kept" and kept_reasons(plan) == ["referenced-otherwise: ds"]
    assert plan.files[CTX] == data
    # the same name not built by the tree (a framework class of the stand-in) still lets the pool move
    assert plan_context([read_context(data, CTX, RULES)], RULES, tree=TreeFacts()).datasource == "moved"
