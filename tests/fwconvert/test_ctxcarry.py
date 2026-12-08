"""carry_context: section 3 of docs/INTERFACES.md "v2.1z-do" (declared contexts, web contexts, placement, element
and bean rules, the cascade, text-preserving edits). Every test reads the copy back: it differs from the original only
by the allowed spans, it parses, and every reference in it resolves."""
from __future__ import annotations

from pathlib import Path

from sbmig.fwconvert.carry import FrameworkTypes
from sbmig.fwconvert.datasource import DatasourceScan
from tests.fwconvert.ctxcarry_helpers import (
    RES,
    assert_only,
    assert_parses,
    assert_refs_resolve,
    beans,
    out,
    own_carry,
    paths,
    row_of,
    rows,
    run,
    web_xml,
    write,
)

CTX = "src/main/resources/applicationContext.xml"
WEB = "src/main/webapp/WEB-INF/web.xml"
OWN = "com.example.shop."


def _project(tmp_path: Path, body: str, extra: dict | None = None, web: str | None = None) -> dict[str, bytes]:
    files = {WEB: web if web is not None else web_xml(), CTX: beans(body)}
    files.update(extra or {})
    write(tmp_path, files)
    return {k: (v.encode() if isinstance(v, str) else v) for k, v in files.items() if k.endswith(".xml")
            and not k.endswith("web.xml")}


def _check(result, originals: dict[str, bytes]) -> None:
    assert_parses(result)
    assert_refs_resolve(result, originals)


# ---- declared locations -----------------------------------------------------------------------


def test_the_measured_shape_keeps_what_works_and_names_the_rest(tmp_path):
    origs = _project(tmp_path, """
  <context:property-placeholder location="classpath:shop.properties"/>
  <context:component-scan base-package="com.example.shop.service"/>
  <bean id="dataSource" class="org.apache.commons.dbcp2.BasicDataSource">
    <property name="url" value="jdbc:h2:mem:shop"/>
  </bean>
  <bean id="okResult" class="com.example.fw.core.FwResult" factory-method="ok"/>
  <bean id="shopSettings" class="com.example.shop.support.ShopSettings" p:currency="KRW" p:maxItems="${shop.max}"/>
  <bean id="taxPolicy" class="com.example.shop.support.TaxPolicy">
    <constructor-arg index="0" value="0.1"/>
    <constructor-arg type="java.lang.String" value="KR"/>
  </bean>
  <alias name="taxPolicy" alias="defaultTax"/>
  <bean id="reporter" class="com.example.shop.support.Reporter">
    <property name="result" ref="okResult"/>
  </bean>
  <bean id="masking" class="com.example.shop.support.MaskingService"/>
  <import resource="classpath:context-shop.xml"/>
""", {"src/main/resources/context-shop.xml": beans('  <bean id="calc" class="com.example.shop.support.Calc" '
                                                     'p:tax-ref="defaultTax"/>\n'),
      "src/main/resources/shop.properties": "shop.max=25\n",
      "src/main/webapp/WEB-INF/dispatcher-servlet.xml": beans("  <mvc:annotation-driven/>\n")},
        web=web_xml(dispatcher=""))
    own = own_carry(carried=[OWN + "support.ShopSettings", OWN + "support.TaxPolicy", OWN + "support.Reporter",
                             OWN + "support.Calc"], left=[OWN + "support.MaskingService"])
    r = run(tmp_path, own=own)
    assert paths(r) == [f"{RES}/applicationContext.xml", f"{RES}/context-shop.xml", f"{RES}/shop.properties"]
    assert r.imports == ["classpath:applicationContext.xml"]
    assert rows(r) == [
        ("context", "web-layer", "src/main/webapp/WEB-INF/dispatcher-servlet.xml"),
        ("bean", "replaced", "dataSource"),
        ("bean", "framework-class", "okResult"),
        ("bean", "refers-to-left", "reporter"),
        ("bean", "class-left", "masking"),
    ]
    assert row_of(r, "dataSource").ref == "application.yml"
    assert row_of(r, "reporter").ref == "okResult"
    assert r.counts == {"context_files": 2, "beans": 3, "properties": 1, "aliases": 0}
    assert_only(origs[CTX], out(r, f"{RES}/applicationContext.xml"),
                removed=['id="dataSource"', 'id="okResult"', 'id="reporter"', 'id="masking"'])
    assert out(r, f"{RES}/context-shop.xml") == origs["src/main/resources/context-shop.xml"]
    _check(r, origs)


def test_the_listener_default_and_an_unresolved_location(tmp_path):
    write(tmp_path, {WEB: web_xml(None),
                     "src/main/webapp/WEB-INF/applicationContext.xml": beans('  <bean id="a" class="x.A"/>\n')})
    r = run(tmp_path)
    assert paths(r) == [f"{RES}/applicationContext.xml"]
    assert r.imports == ["classpath:applicationContext.xml"]
    write(tmp_path, {WEB: web_xml("/WEB-INF/missing.xml classpath:also-missing.xml")})
    r = run(tmp_path)
    assert ("context", "unresolved", "/WEB-INF/missing.xml") in rows(r)
    assert ("context", "unresolved", "classpath:also-missing.xml") in rows(r)
    assert ("context", "not-declared", "src/main/webapp/WEB-INF/applicationContext.xml") in rows(r)
    assert r.imports == [] and r.files == []


def test_another_param_value_that_names_a_spring_file_is_a_root(tmp_path):
    extra = ("  <servlet><servlet-name>fw</servlet-name><servlet-class>com.example.fw.FwServlet</servlet-class>"
             "<init-param><param-name>config</param-name><param-value>/WEB-INF/conf/fw-beans.xml</param-value>"
             "</init-param></servlet>\n")
    write(tmp_path, {WEB: web_xml(None, listener=False, extra=extra),
                     "src/main/webapp/WEB-INF/conf/fw-beans.xml": beans('  <bean id="a" class="x.A"/>\n'),
                     "src/main/resources/applicationContext.xml": beans('  <bean id="b" class="x.B"/>\n')})
    r = run(tmp_path)
    # web.xml declared a root, so nothing is found by name
    assert r.imports == ["classpath:conf/fw-beans.xml"]
    assert ("context", "not-declared", "src/main/resources/applicationContext.xml") in rows(r)


def test_without_declarations_the_datasource_file_then_application_context(tmp_path):
    write(tmp_path, {WEB: web_xml(None, listener=False),
                     "src/main/resources/spring/context-ds.xml": beans(
                         '  <bean id="ds" class="org.apache.commons.dbcp2.BasicDataSource">\n'
                         '    <property name="url" value="jdbc:h2:mem:x"/>\n  </bean>\n'
                         '  <bean id="dao" class="x.Dao" p:dataSource-ref="ds"/>\n'),
                     CTX: beans('  <bean id="other" class="x.Other"/>\n')})
    r = run(tmp_path)
    assert r.imports == ["classpath:spring/context-ds.xml"]
    assert ("context", "not-declared", CTX) in rows(r)
    assert out(r, f"{RES}/spring/context-ds.xml").count(b'<alias name="dataSource" alias="ds"/>') == 1
    empty = DatasourceScan()
    r = run(tmp_path, datasource=empty)
    assert r.imports == ["classpath:applicationContext.xml"]


# ---- web contexts ------------------------------------------------------------------------


def test_web_contexts_are_named_and_their_classes_are_not_beans_here(tmp_path):
    origs = _project(tmp_path, """
  <bean id="multipartResolver" class="org.springframework.web.multipart.commons.CommonsMultipartResolver"/>
  <bean id="svc" class="x.Svc"/>
  <import resource="classpath:views.xml"/>
""", {"src/main/resources/views.xml": beans(
        '  <bean id="viewResolver" class="org.springframework.web.servlet.view.InternalResourceViewResolver"/>\n'),
      "src/main/webapp/WEB-INF/dispatcher-servlet.xml": beans('  <bean id="h" class="x.Handler"/>\n'),
      "src/main/webapp/WEB-INF/dispatcher-extra.xml": beans('  <bean id="e" class="x.E"/>\n')},
        web=web_xml(dispatcher=""))
    write(tmp_path, {"src/main/webapp/WEB-INF/dispatcher-servlet.xml": beans(
        '  <bean id="h" class="x.Handler"/>\n  <import resource="dispatcher-extra.xml"/>\n')})
    r = run(tmp_path)
    assert ("context", "web-layer", "src/main/resources/views.xml") in rows(r)
    # the default dispatcher file and what it imports are web contexts
    assert ("context", "web-layer", "src/main/webapp/WEB-INF/dispatcher-servlet.xml") in rows(r)
    assert ("context", "web-layer", "src/main/webapp/WEB-INF/dispatcher-extra.xml") in rows(r)
    # a root file whose only web bean is a multipart resolver is carried without that bean
    assert row_of(r, "multipartResolver").why == "web-layer"
    assert paths(r) == [f"{RES}/applicationContext.xml"]
    assert_only(origs[CTX], out(r, f"{RES}/applicationContext.xml"),
                removed=['id="multipartResolver"', "views.xml"])
    _check(r, origs)


# ---- placement and imports --------------------------------------------------------------------


def test_webinf_files_move_to_the_classpath_and_imports_follow(tmp_path):
    write(tmp_path, {
        WEB: web_xml("/WEB-INF/spring/root.xml"),
        "src/main/webapp/WEB-INF/spring/root.xml": beans(
            '  <import resource="child.xml"/>\n  <import resource="/sub/abs.xml"/>\n'
            '  <import resource="/WEB-INF/config/other.xml"/>\n'
            '  <import resource="classpath:cp.xml"/>\n  <bean id="r" class="x.R"/>\n'),
        "src/main/webapp/WEB-INF/spring/child.xml": beans('  <bean id="c" class="x.C"/>\n'),
        "src/main/webapp/WEB-INF/spring/sub/abs.xml": beans('  <bean id="a" class="x.A"/>\n'),
        "src/main/webapp/WEB-INF/config/other.xml": beans('  <bean id="o" class="x.O"/>\n'),
        "src/main/resources/cp.xml": beans('  <bean id="p" class="x.P"/>\n'),
    })
    taken = {f"{RES}/spring/child.xml"}
    r = run(tmp_path, taken=taken)
    root = out(r, f"{RES}/spring/root.xml")
    # a taken name gets webinf- and the import becomes a classpath: location
    assert f"{RES}/spring/webinf-child.xml" in paths(r)
    assert b'<import resource="classpath:spring/webinf-child.xml"/>' in root
    # a leading / is ignored and the path is relative to the importer (as in Spring); unchanged after the move
    assert b'<import resource="/sub/abs.xml"/>' in root
    # so /WEB-INF/... names WEB-INF/spring/WEB-INF/... and is not found
    assert ("context", "unresolved", "/WEB-INF/config/other.xml") in rows(r)
    assert b"other.xml" not in root
    assert b'<import resource="classpath:cp.xml"/>' in root
    assert r.imports == ["classpath:spring/root.xml"]
    assert r.counts["context_files"] == 4


def test_a_taken_classpath_path_is_a_collision(tmp_path):
    _project(tmp_path, '  <bean id="a" class="x.A"/>\n')
    r = run(tmp_path, taken={f"{RES}/applicationContext.xml"})
    assert rows(r) == [("context", "collision", CTX)]
    assert r.files == [] and r.imports == []


def test_imports_that_cannot_be_carried_are_removed_and_named(tmp_path):
    origs = _project(tmp_path, """
  <import resource="classpath:spring/${env}.xml"/>
  <import resource="classpath:nowhere.xml"/>
  <import resource="file:/opt/app/beans.xml"/>
  <import resource="classpath*:spring/context-*.xml"/>
  <import resource="../../../../../outside.xml"/>
  <bean id="a" class="x.A"/>
""", {"src/main/resources/spring/context-one.xml": beans('  <bean id="one" class="x.One"/>\n')})
    r = run(tmp_path)
    assert [n for k, w, n in rows(r) if w == "unresolved"] == [
        "classpath:spring/${env}.xml", "classpath:nowhere.xml", "file:/opt/app/beans.xml",
        "../../../../../outside.xml"]
    assert_only(origs[CTX], out(r, f"{RES}/applicationContext.xml"),
                removed=["${env}", "nowhere.xml", "file:/opt", "outside.xml"])
    # a classpath pattern stays as written and its matches are carried
    assert f"{RES}/spring/context-one.xml" in paths(r)
    assert r.imports == ["classpath:applicationContext.xml"]


def test_an_import_cycle_is_read_once_and_imported_once(tmp_path):
    _project(tmp_path, '  <import resource="b.xml"/>\n  <bean id="a" class="x.A"/>\n',
             {"src/main/resources/b.xml": beans('  <import resource="applicationContext.xml"/>\n'
                                                '  <bean id="b" class="x.B" p:a-ref="a"/>\n')})
    r = run(tmp_path)
    assert r.imports == ["classpath:applicationContext.xml"]
    assert r.counts["context_files"] == 2


# ---- elements ------------------------------------------------------------------------------


def test_elements_outside_the_kept_list_are_removed_with_a_row(tmp_path):
    origs = _project(tmp_path, """
  <description>shop</description>
  <context:annotation-config/>
  <context:mbean-export/>
  <util:list id="names"><value>a</value></util:list>
  <tx:annotation-driven transaction-manager="transactionManager"/>
  <aop:config><aop:pointcut id="pc" expression="execution(* x.*(..))"/></aop:config>
  <task:annotation-driven/>
  <bean id="transactionManager" class="org.springframework.jdbc.datasource.DataSourceTransactionManager"
        p:dataSource-ref="dataSource"/>
  <bean id="user" class="x.User" p:names-ref="names"/>
""")
    r = run(tmp_path)
    assert rows(r, "element") == [("element", "not-carried", "context:mbean-export"),
                                  ("element", "not-carried", "tx:annotation-driven"),
                                  ("element", "not-carried", "aop:config"),
                                  ("element", "not-carried", "task:annotation-driven")]
    tm = row_of(r, "transactionManager")
    assert (tm.why, tm.ref) == ("replaced", "spring-boot transactionManager")
    # an id equal to the stand-in's name needs no alias
    assert r.counts["aliases"] == 0
    assert_only(origs[CTX], out(r, f"{RES}/applicationContext.xml"),
                removed=["mbean-export", "tx:annotation-driven", "aop:config", "task:", 'id="transactionManager"'])
    _check(r, origs)


# ---- bean rules ---------------------------------------------------------------------------


def test_bean_classes_carried_left_framework_unknown_and_none(tmp_path):
    origs = _project(tmp_path, """
  <bean id="carried" class="com.example.shop.Carried"/>
  <bean id="left" class="com.example.shop.Left"/>
  <bean id="fw" class="com.example.fw.FwThing"/>
  <bean id="nested" class="com.example.shop.Left$Inner"/>
  <bean id="unknown" class="org.thirdparty.Lib"/>
  <bean id="classless" factory-bean="carried" factory-method="make"/>
  <bean id="fwFactory" factory-bean="fw" factory-method="make"/>
""")
    own = own_carry(carried=["com.example.shop.Carried"], left=["com.example.shop.Left"])
    r = run(tmp_path, own=own)
    assert rows(r, "bean") == [("bean", "class-left", "left"), ("bean", "framework-class", "fw"),
                               ("bean", "class-left", "nested"), ("bean", "refers-to-left", "fwFactory")]
    assert row_of(r, "nested").ref == "com.example.shop.Left"
    assert r.counts["beans"] == 3
    _check(r, origs)


def test_a_project_class_is_never_a_framework_class(tmp_path):
    # by name everything under com.example looks like the framework; own classes are asked first
    _project(tmp_path, '  <bean id="own" class="com.example.shop.Own"/>\n'
                       '  <bean id="fw" class="com.example.lib.Thing"/>\n')
    r = run(tmp_path, own=own_carry(carried=["com.example.shop.Own"]), fw=FrameworkTypes(name="Example"))
    assert rows(r, "bean") == [("bean", "framework-class", "fw")]


def test_inner_beans_lists_maps_props_and_idref_cascade(tmp_path):
    origs = _project(tmp_path, """
  <bean id="gone" class="com.example.shop.Left"/>
  <bean id="inner" class="x.Holder">
    <property name="x"><bean class="com.example.shop.Left"/></property>
  </bean>
  <bean id="viaList" class="x.Holder"><property name="xs"><list><ref bean="gone"/></list></property></bean>
  <bean id="viaMap" class="x.Holder"><property name="m"><map><entry key="k" value-ref="gone"/></map></property></bean>
  <bean id="viaKey" class="x.Holder"><property name="m"><map><entry key-ref="gone" value="v"/></map></property></bean>
  <bean id="viaIdref" class="x.Holder"><property name="n"><idref bean="gone"/></property></bean>
  <bean id="viaC" class="x.Holder" c:_0-ref="gone"/>
  <bean id="props" class="x.Holder"><property name="p"><props><prop key="a">b</prop></props></property></bean>
""")
    r = run(tmp_path, own=own_carry(left=["com.example.shop.Left"]))
    assert rows(r, "bean") == [("bean", "class-left", "gone"), ("bean", "class-left", "inner"),
                               ("bean", "refers-to-left", "viaList"), ("bean", "refers-to-left", "viaMap"),
                               ("bean", "refers-to-left", "viaKey"), ("bean", "refers-to-left", "viaIdref"),
                               ("bean", "refers-to-left", "viaC")]
    assert b'id="props"' in out(r, f"{RES}/applicationContext.xml")
    _check(r, origs)


def test_abstract_parent_child_factory_and_depends_on(tmp_path):
    origs = _project(tmp_path, """
  <bean id="base" abstract="true"><property name="sender" value="x"/></bean>
  <bean id="child" class="com.example.shop.Mail" parent="base"/>
  <bean id="leftBase" class="com.example.shop.Left" abstract="true"/>
  <bean id="leftChild" parent="leftBase"/>
  <bean id="seq" class="com.example.shop.Seq" factory-method="create" init-method="start"/>
  <bean id="factory" class="com.example.shop.Left"/>
  <bean id="made" factory-bean="factory" factory-method="make"/>
  <bean id="waits" class="com.example.shop.Mail" depends-on="seq, child;factory"/>
  <bean id="waitsOk" class="com.example.shop.Mail" depends-on="seq child"/>
""")
    own = own_carry(carried=["com.example.shop.Mail", "com.example.shop.Seq"], left=["com.example.shop.Left"])
    r = run(tmp_path, own=own)
    assert rows(r, "bean") == [("bean", "class-left", "leftBase"), ("bean", "class-left", "leftChild"),
                               ("bean", "class-left", "factory"), ("bean", "refers-to-left", "made"),
                               ("bean", "refers-to-left", "waits")]
    assert row_of(r, "leftChild").cls == "com.example.shop.Left"
    copy = out(r, f"{RES}/applicationContext.xml")
    for kept in (b'id="base"', b'id="child"', b'id="seq"', b'id="waitsOk"'):
        assert kept in copy
    _check(r, origs)


def test_names_with_several_aliases_get_aliases_to_the_stand_in(tmp_path):
    origs = _project(tmp_path, """
  <bean id="txMgr" name="tm1, tm2;tm3" class="org.springframework.jdbc.datasource.DataSourceTransactionManager"/>
  <bean id="txMgr2" class="org.springframework.orm.jpa.JpaTransactionManager"/>
  <bean id="svc" class="x.Svc" p:tx-ref="tm2"/>
  <bean id="svc2" class="x.Svc" p:tx-ref="txMgr2"/>
""")
    r = run(tmp_path)
    copy = out(r, f"{RES}/applicationContext.xml")
    for name in (b"txMgr", b"tm1", b"tm2", b"tm3"):
        assert b'<alias name="transactionManager" alias="' + name + b'"/>' in copy
    # the second bean of a family gets no alias; a bean that refers to it goes too
    assert rows(r, "bean") == [("bean", "replaced", "txMgr"), ("bean", "replaced", "txMgr2"),
                               ("bean", "refers-to-left", "svc2")]
    assert r.counts["aliases"] == 4
    assert_only(origs[CTX], copy, removed=['id="txMgr"', 'id="txMgr2"', 'id="svc2"'],
                added=['alias name="transactionManager"'])
    _check(r, origs)


def test_nested_profile_beans_and_the_same_id_in_two_files(tmp_path):
    origs = _project(tmp_path, """
  <bean id="dup" class="com.example.shop.Left"/>
  <bean id="user" class="x.User" p:d-ref="dup"/>
  <beans profile="dev">
    <bean id="devOnly" class="com.example.shop.Left"/>
    <bean id="devUser" class="x.User" p:d-ref="devOnly"/>
    <bean id="devKept" class="x.Kept"/>
  </beans>
  <import resource="classpath:second.xml"/>
""", {"src/main/resources/second.xml": beans('  <bean id="dup" class="x.Replacement"/>\n')})
    r = run(tmp_path, own=own_carry(left=["com.example.shop.Left"]))
    # another definition of dup stays, so user stays
    assert rows(r, "bean") == [("bean", "class-left", "dup"), ("bean", "class-left", "devOnly"),
                               ("bean", "refers-to-left", "devUser")]
    copy = out(r, f"{RES}/applicationContext.xml")
    assert b'<beans profile="dev">' in copy and b'id="devKept"' in copy and b'id="user"' in copy
    assert_only(origs[CTX], copy, removed=['id="dup"', 'id="devOnly"', 'id="devUser"'])
    _check(r, origs)


def test_alias_chain_cascade_three_deep_and_a_cycle(tmp_path):
    origs = _project(tmp_path, """
  <bean id="x" class="com.example.shop.Left"/>
  <alias name="x" alias="a1"/>
  <alias name="a1" alias="a2"/>
  <bean id="byAlias" class="x.U" p:t-ref="a2"/>
  <bean id="l1" class="x.U" p:t-ref="x"/>
  <bean id="l2" class="x.U" p:t-ref="l1"/>
  <bean id="l3" class="x.U" p:t-ref="l2"/>
  <bean id="cycA" class="x.U" p:t-ref="cycB"/>
  <bean id="cycB" class="com.example.shop.Left" p:t-ref="cycA"/>
  <bean id="cycC" class="x.U" p:t-ref="cycA"/>
  <bean id="free" class="x.U" p:t-ref="fromBoot"/>
""")
    r = run(tmp_path, own=own_carry(left=["com.example.shop.Left"]))
    got = rows(r, "bean")
    assert ("bean", "refers-to-left", "a1") in got and ("bean", "refers-to-left", "a2") in got
    for name in ("byAlias", "l1", "l2", "l3", "cycA", "cycC"):
        assert ("bean", "refers-to-left", name) in got
    assert ("bean", "class-left", "cycB") in got
    # a name no carried file defines is left alone
    assert b'id="free"' in out(r, f"{RES}/applicationContext.xml")
    _check(r, origs)


# ---- datasource and stand-ins ------------------------------------------------------------


def _ds(file: str, bean_id: str, ordinal: int = -1) -> DatasourceScan:
    scan = DatasourceScan(bean_file=file, bean_id=bean_id, bean_ordinal=ordinal)
    scan.info.configured = True
    scan.info.source = file
    return scan


def test_a_moved_datasource_with_another_id_leaves_an_alias(tmp_path):
    origs = _project(tmp_path, """
  <bean id="mainDs" class="org.apache.commons.dbcp2.BasicDataSource" destroy-method="close">
    <property name="url" value="jdbc:h2:mem:x"/>
  </bean>
  <bean id="jdbc" class="org.springframework.jdbc.core.JdbcTemplate" p:dataSource-ref="mainDs"/>
""")
    r = run(tmp_path)
    copy = out(r, f"{RES}/applicationContext.xml")
    assert b'  <alias name="dataSource" alias="mainDs"/>\n' in copy
    assert b'id="jdbc"' in copy
    assert rows(r, "bean") == [("bean", "replaced", "mainDs")]
    assert r.counts["aliases"] == 1
    assert_only(origs[CTX], copy, removed=['id="mainDs"'], added=['alias name="dataSource" alias="mainDs"'])
    _check(r, origs)


def test_two_datasources_and_a_jndi_lookup(tmp_path):
    origs = _project(tmp_path, """
  <bean id="first" class="org.apache.commons.dbcp2.BasicDataSource"><property name="url" value="jdbc:h2:mem:a"/></bean>
  <bean id="second" class="com.zaxxer.hikari.HikariDataSource"><property name="jdbcUrl" value="jdbc:h2:mem:b"/></bean>
  <jee:jndi-lookup id="third" jndi-name="jdbc/x"/>
  <bean id="useFirst" class="x.U" p:dataSource-ref="first"/>
  <bean id="useSecond" class="x.U" p:dataSource-ref="second"/>
  <bean id="useThird" class="x.U" p:dataSource-ref="third"/>
""")
    r = run(tmp_path, datasource=_ds(CTX, "first"))
    assert rows(r, "bean") == [("bean", "replaced", "first"), ("bean", "other-datasource", "second"),
                               ("bean", "other-datasource", "third"), ("bean", "refers-to-left", "useSecond"),
                               ("bean", "refers-to-left", "useThird")]
    # nothing stands in for a second datasource
    assert row_of(r, "second").ref == "" and row_of(r, "third").ref == ""
    assert r.datasource_kept == {}
    _check(r, origs)


def test_a_jndi_datasource_the_step_could_not_move_is_replaced_by_spring_datasource(tmp_path):
    origs = _project(tmp_path, '  <jee:jndi-lookup id="appDs" jndi-name="jdbc/app"/>\n'
                               '  <bean id="dao" class="x.Dao" p:dataSource-ref="appDs"/>\n')
    r = run(tmp_path)
    copy = out(r, f"{RES}/applicationContext.xml")
    assert b'<alias name="dataSource" alias="appDs"/>' in copy and b'id="dao"' in copy
    assert rows(r) == [("bean", "replaced", "appDs")] and row_of(r, "appDs").ref == "spring.datasource"
    assert r.datasource_kept == {}
    _check(r, origs)


def test_mybatis_factory_template_and_scanner(tmp_path):
    origs = _project(tmp_path, """
  <bean id="sqlSession" class="org.mybatis.spring.SqlSessionFactoryBean" p:dataSource-ref="dataSource"/>
  <bean id="template" class="org.mybatis.spring.SqlSessionTemplate"><constructor-arg ref="sqlSession"/></bean>
  <bean class="org.mybatis.spring.mapper.MapperScannerConfigurer" p:basePackage="com.example.shop.dao"/>
  <mybatis:scan base-package="com.example.shop.dao"/>
  <bean id="dao" class="org.mybatis.spring.mapper.MapperFactoryBean" p:sqlSessionFactory-ref="sqlSession"/>
""")
    r = run(tmp_path)
    copy = out(r, f"{RES}/applicationContext.xml")
    assert b'<alias name="sqlSessionFactory" alias="sqlSession"/>' in copy
    assert b'<alias name="sqlSessionTemplate" alias="template"/>' in copy
    assert b'id="dao"' in copy
    assert rows(r) == [("bean", "replaced", "sqlSession"), ("bean", "replaced", "template"),
                       ("bean", "replaced", "org.mybatis.spring.mapper.MapperScannerConfigurer"),
                       ("element", "not-carried", "mybatis:scan")]
    _check(r, origs)


# ---- scans -------------------------------------------------------------------------------


def test_stereotyped_classes_without_a_carried_scan_are_named(tmp_path):
    _project(tmp_path, """
  <context:component-scan base-package="com.example.shop.service, com.example.**.repo">
    <context:exclude-filter type="annotation" expression="org.springframework.stereotype.Controller"/>
  </context:component-scan>
""")
    own = own_carry(carried=["com.example.shop.web.Page"], stereotyped={"com.example.shop.service.Greeting": "Service",
                                 "com.example.shop.a.repo.UserRepo": "Repository",
                                 "com.example.shop.service.Web": "RestController",
                                 "com.example.shop.web.Page": "Controller"})
    r = run(tmp_path, own=own)
    assert rows(r, "class") == [("class", "not-scanned", "com.example.shop.service.Web"),
                                ("class", "not-scanned", "com.example.shop.web.Page")]
    page = row_of(r, "com.example.shop.web.Page")
    # the file is the class's path in the result, where the owners look for it
    assert (page.ref, page.file) == ("Controller", "app-boot/src/main/java/com/example/shop/web/Page.java")


def test_nothing_reached_still_names_the_stereotyped_classes(tmp_path):
    write(tmp_path, {WEB: web_xml(None, listener=False)})
    r = run(tmp_path, own=own_carry(stereotyped={"a.B": "Component"}))
    assert rows(r) == [("class", "not-scanned", "a.B")]
    assert r.counts == {"context_files": 0, "beans": 0, "properties": 0, "aliases": 0}


def test_the_datasource_scan_points_at_the_element_the_carry_reads(tmp_path):
    origs = _project(tmp_path, """
  <!-- a comment -->
  <?keep this?>
  <bean id="note" class="x.N"><property name="t" value="a &amp; b"/></bean>
  <beans profile="dev">
    <bean id="ds" class="org.h2.jdbcx.JdbcDataSource"><property name="url" value="jdbc:h2:mem:dev"/></bean>
  </beans>
  <beans profile="prod">
    <bean id="ds" class="org.apache.commons.dbcp2.BasicDataSource"><property name="url" value="jdbc:h2:mem:p"/></bean>
  </beans>
  <bean id="dao" class="x.Dao" p:dataSource-ref="ds"/>
""")
    r = run(tmp_path)
    from sbmig.fwconvert.datasource import scan_datasource
    from sbmig.fwupgrade.contextxml import parse_xml
    from tests.fwconvert.ctxcarry_helpers import RULES
    scan = scan_datasource(tmp_path, [CTX], RULES)
    doc, _ = parse_xml(origs[CTX])
    el = doc.elements[scan.bean_ordinal]
    assert (scan.bean_file, scan.bean_id, el.get("class")) == (CTX, "ds", "org.h2.jdbcx.JdbcDataSource")
    copy = out(r, f"{RES}/applicationContext.xml")
    # only the moved datasource gets the alias; the other one of its family goes without
    assert copy.count(b'<alias name="dataSource" alias="ds"/>') == 1
    assert copy.index(b'<alias name="dataSource"') < copy.index(b'<beans profile="prod">')
    assert rows(r) == [("bean", "replaced", "ds"), ("bean", "other-datasource", "ds")]
    assert b'id="dao"' in copy
    _check(r, origs)


def test_a_child_of_a_replaced_bean_goes_although_an_alias_keeps_the_name(tmp_path):
    origs = _project(tmp_path, """
  <bean id="mainDs" class="org.apache.commons.dbcp2.BasicDataSource"><property name="url" value="jdbc:h2:mem:x"/></bean>
  <bean id="childDs" parent="mainDs"><property name="maxTotal" value="5"/></bean>
  <bean id="wrapped" class="x.Wrapper" parent="mainDs"/>
  <bean id="user" class="x.U" p:dataSource-ref="mainDs"/>
""")
    r = run(tmp_path)
    # a child without a class is judged by its parent's class
    assert rows(r) == [("bean", "replaced", "mainDs"), ("bean", "other-datasource", "childDs"),
                       ("bean", "refers-to-left", "wrapped")]
    assert b'id="user"' in out(r, f"{RES}/applicationContext.xml")
    _check(r, origs)


# ---- JNDI lookups need evidence ---


def test_a_jndi_datasource_by_each_kind_of_evidence(tmp_path):
    origs = _project(tmp_path, """
  <jee:jndi-lookup id="byType" jndi-name="app/main" expected-type="javax.sql.DataSource"/>
  <bean id="byProxy" class="org.springframework.jndi.JndiObjectFactoryBean">
    <property name="jndiName" value="java:comp/env/app/proxy"/>
    <property name="proxyInterface" value="javax.sql.DataSource"/>
  </bean>
  <jee:jndi-lookup id="byName" jndi-name="java:comp/env/JDBC/orders"/>
  <bean id="byProperty" class="org.springframework.jndi.JndiObjectFactoryBean" p:jndiName="app/a"/>
  <bean id="byCtor" class="org.springframework.jndi.JndiObjectFactoryBean" p:jndiName="app/b"/>
  <jee:jndi-lookup id="byPName" jndi-name="app/c"/>
  <jee:jndi-lookup id="byFamily" jndi-name="app/d"/>
  <bean id="dao1" class="x.Dao"><property name="dataSource" ref="byProperty"/></bean>
  <bean id="dao2" class="x.Dao"><constructor-arg name="dataSource"><ref bean="byCtor"/></constructor-arg></bean>
  <bean id="dao3" class="x.Dao" p:dataSource-ref="byPName"/>
  <bean id="tm" class="org.springframework.jdbc.datasource.DataSourceTransactionManager">
    <constructor-arg ref="byFamily"/>
  </bean>
  <bean id="user" class="x.U" p:a-ref="byType" p:b-ref="byName"/>
""")
    r = run(tmp_path, datasource=DatasourceScan())
    # nothing is configured: the first datasource is a JNDI lookup, so spring.datasource stands in for it; every
    # other lookup with evidence is another datasource
    assert r.datasource_kept == {}
    others = [n for k, w, n in rows(r, "bean") if w == "other-datasource"]
    assert others == ["byProxy", "byName", "byProperty", "byCtor", "byPName", "byFamily"]
    assert [n for k, w, n in rows(r, "bean") if w == "replaced"] == ["byType", "tm"]
    assert row_of(r, "byType").ref == "spring.datasource"
    copy = out(r, f"{RES}/applicationContext.xml")
    assert b'<alias name="dataSource" alias="byType"/>' in copy
    for gone in (b'id="dao1"', b'id="dao2"', b'id="dao3"'):
        assert gone not in copy
    assert ("bean", "refers-to-left", "user") in rows(r)
    _check(r, origs)


def test_a_jndi_lookup_without_evidence_stays_as_written(tmp_path):
    origs = _project(tmp_path, """
  <jee:jndi-lookup id="jmsFactory" jndi-name="java:comp/env/jms/orders"/>
  <bean id="mailSession" class="org.springframework.jndi.JndiObjectFactoryBean" p:jndiName="mail/Session"/>
  <bean id="sender" class="x.JmsSender" p:connectionFactory-ref="jmsFactory" p:session-ref="mailSession"/>
""")
    r = run(tmp_path, datasource=DatasourceScan())
    assert rows(r) == [] and r.counts["aliases"] == 0
    assert out(r, f"{RES}/applicationContext.xml") == origs[CTX]
    _check(r, origs)


# ---- emptied files and the table ---


def test_a_file_left_without_declarations_is_not_carried_nor_imported(tmp_path):
    origs = _project(tmp_path, """
  <description>only the datasource</description>
  <bean id="dataSource" class="org.apache.commons.dbcp2.BasicDataSource"><property name="url" value="jdbc:h2:mem:x"/></bean>
  <import resource="classpath:empty-too.xml"/>
""", {"src/main/resources/empty-too.xml": beans('  <bean id="gone" class="com.example.shop.Left"/>\n'),
      "src/main/resources/second-root.xml": beans('  <import resource="empty-too.xml"/>\n'
                                                  '  <bean id="kept" class="x.K"/>\n')},
        web=web_xml("classpath:applicationContext.xml classpath:second-root.xml"))
    r = run(tmp_path, own=own_carry(left=["com.example.shop.Left"]))
    assert paths(r) == [f"{RES}/second-root.xml"]
    assert r.imports == ["classpath:second-root.xml"]
    assert rows(r) == [("bean", "replaced", "dataSource"), ("bean", "class-left", "gone")]
    assert r.counts["context_files"] == 1
    assert_only(origs["src/main/resources/second-root.xml"], out(r, f"{RES}/second-root.xml"),
                removed=["empty-too.xml"])
    _check(r, origs)


def test_an_incomplete_table_is_filled_from_the_shipped_one(tmp_path):
    from sbmig.fwconvert.ctxcarry import carry_context
    _project(tmp_path, '  <context:property-placeholder location="classpath:a.properties"/>\n'
                       '  <bean id="a" class="x.A" p:v="${a}"/>\n', {"src/main/resources/a.properties": "a=1\n"})
    for table in ({}, {"limits": {"max_files": 10}}, object()):
        r = carry_context(tmp_path, own_carry(), FrameworkTypes(), DatasourceScan(), boot_module="app-boot",
                          rules=table)
        # a missing key never means "keep nothing": the placeholder and its file are carried
        assert rows(r) == [], table
        assert f"{RES}/a.properties" in paths(r)


def test_the_basic_shape_carries_nothing(tmp_path):
    _project(tmp_path, '  <bean id="dataSource" class="org.apache.commons.dbcp2.BasicDataSource">\n'
                       '    <property name="url" value="jdbc:h2:mem:x"/>\n  </bean>\n')
    r = run(tmp_path)
    assert r.files == [] and r.imports == []
    assert rows(r) == [("bean", "replaced", "dataSource")]
    assert r.counts == {"context_files": 0, "beans": 0, "properties": 0, "aliases": 0}


def test_a_chain_of_three_whose_innermost_empties(tmp_path):
    origs = _project(tmp_path, '  <import resource="middle.xml"/>\n  <bean id="top" class="x.Top"/>\n',
                     {"src/main/resources/middle.xml": beans('  <import resource="inner.xml"/>\n'),
                      "src/main/resources/inner.xml": beans('  <bean id="gone" class="com.example.shop.Left"/>\n')})
    r = run(tmp_path, own=own_carry(left=["com.example.shop.Left"]))
    # the middle file only imported the emptied one, so it is empty too
    assert paths(r) == [f"{RES}/applicationContext.xml"]
    assert r.imports == ["classpath:applicationContext.xml"]
    assert rows(r) == [("bean", "class-left", "gone")]
    assert_only(origs[CTX], out(r, f"{RES}/applicationContext.xml"), removed=["middle.xml"])
    _check(r, origs)


def test_files_with_only_an_alias_a_placeholder_or_a_scan_are_not_empty(tmp_path):
    origs = _project(tmp_path, """
  <import resource="classpath:only-alias.xml"/>
  <import resource="classpath:only-placeholder.xml"/>
  <import resource="classpath:only-scan.xml"/>
""", {"src/main/resources/only-alias.xml": beans(
        '  <bean id="mainDs" class="org.apache.commons.dbcp2.BasicDataSource">\n'
        '    <property name="url" value="jdbc:h2:mem:x"/>\n  </bean>\n'),
      "src/main/resources/only-placeholder.xml": beans(
          '  <context:property-placeholder location="classpath:a.properties"/>\n'),
      "src/main/resources/only-scan.xml": beans('  <context:component-scan base-package="com.example.shop"/>\n'),
      "src/main/resources/a.properties": "a=1\n"},
        web=web_xml("classpath:applicationContext.xml"))
    from sbmig.fwconvert.datasource import scan_datasource
    from tests.fwconvert.ctxcarry_helpers import RULES
    r = run(tmp_path, datasource=scan_datasource(tmp_path, ["src/main/resources/only-alias.xml"], RULES))
    assert paths(r) == sorted(f"{RES}/{x}" for x in ("applicationContext.xml", "only-alias.xml",
                                                      "only-placeholder.xml", "only-scan.xml", "a.properties"))
    assert out(r, f"{RES}/only-alias.xml").count(b'<alias name="dataSource" alias="mainDs"/>') == 1
    assert out(r, f"{RES}/applicationContext.xml") == origs[CTX]
    assert r.imports == ["classpath:applicationContext.xml"]
    _check(r, origs)
