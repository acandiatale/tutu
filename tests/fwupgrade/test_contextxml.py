"""Root context XML: core beans (6.1), placeholder configurers (6.2), file deletion, span edits and the XML layer.

The integration test at the end hands the edited U1 file to Spring's own ``XmlBeanDefinitionReader`` (Spring 7
jars from ~/.m2/repository, nothing downloaded)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from lxml import etree

from sbmig.fwupgrade.contextxml import apply_spans, parse_xml, plan_context, read_context
from sbmig.fwupgrade.model import SpanEdit
from sbmig.fwupgrade.rules import load_rules

RULES = load_rules("Example")
CTX = "src/main/resources/applicationContext.xml"

HEAD = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<beans xmlns="http://www.springframework.org/schema/beans"\n'
        b'       xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
        b'       xmlns:p="http://www.springframework.org/schema/p"\n'
        b'       xmlns:context="http://www.springframework.org/schema/context"\n'
        b'       xsi:schemaLocation="http://www.springframework.org/schema/beans '
        b'http://www.springframework.org/schema/beans/spring-beans.xsd '
        b'http://www.springframework.org/schema/context '
        b'http://www.springframework.org/schema/context/spring-context.xsd">\n')
TAIL = b"</beans>\n"

PLACEHOLDER = (b'    <bean class="org.springframework.context.support.PropertySourcesPlaceholderConfigurer">\n'
               b'        <property name="location" value="file:${CONFIG_PATH}/example.properties"/>\n'
               b'    </bean>\n')
CORE = (b'    <bean id="cacheManager" class="com.example.fw.cache.ExampleEhCacheManager"/>\n'
        b'    <bean id="serviceLoader" class="com.example.fw.service.ExampleServiceLoader"/>\n'
        b'    <bean id="serviceManager" class="com.example.fw.service.ExampleServiceManagerImpl">\n'
        b'        <property name="cacheManager" ref="cacheManager"/>\n'
        b'        <property name="serviceLoader"><ref local="serviceLoader"/></property>\n'
        b'        <property name="preloading" value="true"/>\n'
        b'    </bean>\n'
        b'    <bean id="queryLoader" class="com.example.fw.query.ExampleQueryLoader"/>\n'
        b'    <bean id="queryManager" class="com.example.fw.query.ExampleQueryManagerImpl">\n'
        b'        <property name="cacheManager" ref="cacheManager"/>\n'
        b'        <property name="queryLoader" ref="queryLoader"/>\n'
        b'    </bean>\n')
DATASOURCE = (b'    <bean id="mainDataSource" class="org.apache.commons.dbcp.BasicDataSource" destroy-method="close">\n'
              b'        <property name="driverClassName" value="${db.driver}"/>\n'
              b'        <property name="url" value="${db.url}"/>\n'
              b'        <property name="username" value="${db.username}"/>\n'
              b'        <property name="password" value="${db.password}"/>\n'
              b'        <property name="maxActive" value="20"/>\n'
              b'    </bean>\n')
DAO = (b'    <!-- the DAO -->\n'
       b'    <bean id="exampleDao" class="com.example.fw.dao.ExampleJdbcDao">\n'
       b'        <property name="dataSource" ref="mainDataSource"/>\n'
       b'        <property name="queryManager" ref="queryManager"/>\n'
       b'    </bean>\n'
       b'    <bean id="txManager" class="org.springframework.jdbc.datasource.DataSourceTransactionManager">\n'
       b'        <property name="dataSource"><ref local="mainDataSource"/></property>\n'
       b'    </bean>\n')


def ctx(*parts: bytes, head: bytes = HEAD, tail: bytes = TAIL) -> bytes:
    return head + b"".join(parts) + tail


def plan_of(*files: tuple[str, bytes]):
    return plan_context([read_context(data, path, RULES) for path, data in files], RULES)


def codes(plan) -> list[str]:
    return [i.code for i in plan.items]


def u1_plan():
    return plan_of((CTX, ctx(PLACEHOLDER, CORE, DATASOURCE, DAO)))


# ---- U1 (context part) --------------------------------------------------------------------------------------------


def test_u1_keeps_dao_tx_and_an_alias():
    plan = u1_plan()
    out = plan.files[CTX]
    etree.fromstring(out)                                   # still well-formed
    assert b"exampleDao" in out and b"txManager" in out
    assert b'<alias name="dataSource" alias="mainDataSource"/>' in out
    for gone in (b"cacheManager\" class", b"ServiceManagerImpl", b"QueryManagerImpl", b"QueryLoader",
                 b"ServiceLoader", b"PlaceholderConfigurer", b"BasicDataSource"):
        assert gone not in out
    assert b'<ref bean="mainDataSource"/>' in out           # section 7 applied to what stays
    assert plan.datasource == "moved"
    keys = [p.key for p in plan.props]
    assert keys[:5] == ["spring.datasource.driver-class-name", "spring.datasource.url",
                        "spring.datasource.username", "spring.datasource.password",
                        "spring.datasource.hikari.maximum-pool-size"]
    assert "example.service.preloading" in keys
    assert plan.bean_ids == {"exampleDao", "txManager", "mainDataSource"}
    assert plan.counts["beans_removed"] == 7 and plan.counts["beans_kept"] == 2
    assert plan.counts["xml_fixes"] == 1 and plan.counts["context_files"] == 1
    kept = [i for i in plan.items if i.code == "XML_BEANS_KEPT"]
    assert kept and kept[0].what == "exampleDao, txManager"
    assert "CORE_BEAN_KEPT" not in codes(plan)


def test_u1_removal_leaves_no_blank_hole_and_keeps_the_comment():
    out = u1_plan().files[CTX]
    assert b"\n\n" not in out
    assert b"    <!-- the DAO -->\n    <bean id=\"exampleDao\"" in out


def test_same_input_same_bytes():
    a, b = u1_plan(), u1_plan()
    assert a.files == b.files and [p.key for p in a.props] == [p.key for p in b.props] and a.items == b.items


# ---- 6.1 core beans -----------------------------------------------------------------------------------------------


def test_u4_core_bean_with_extra_property_is_kept():
    extra = CORE.replace(b'<property name="preloading" value="true"/>',
                         b'<property name="preloading" value="true"/>\n        <property name="timeout" value="5"/>')
    plan = plan_of((CTX, ctx(PLACEHOLDER, extra, DATASOURCE, DAO)))
    out = plan.files[CTX]
    assert b'id="serviceManager"' in out
    assert [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"] == ["property: serviceManager, timeout"]
    assert b'id="cacheManager"' not in out                  # the plain ones still go
    assert "example.service.preloading" not in [p.key for p in plan.props]   # no effect for a kept bean
    assert "serviceManager" in plan.bean_ids


@pytest.mark.parametrize("change,why", [
    (b'<bean id="cacheManager" class="com.example.fw.cache.ExampleEhCacheManager" init-method="start"/>',
     "attribute: cacheManager, init-method"),
    (b'<bean id="cacheManager" class="org.springframework.cache.concurrent.ConcurrentMapCacheManager"/>',
     "other-class: cacheManager, ConcurrentMapCacheManager"),
    (b'<bean id="cacheManager" class="com.example.fw.cache.ExampleEhCacheManager">'
     b'<constructor-arg value="x"/></bean>', "constructor-arg: cacheManager"),
    (b'<bean id="cacheManager" class="com.example.fw.cache.ExampleEhCacheManager" parent="base"/>',
     "attribute: cacheManager, parent"),
])
def test_core_bean_kept_for_anything_else(change, why):
    core = CORE.replace(b'<bean id="cacheManager" class="com.example.fw.cache.ExampleEhCacheManager"/>', change)
    plan = plan_of((CTX, ctx(PLACEHOLDER, core, DATASOURCE, DAO)))
    assert why in [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"]


def test_lazy_init_is_ignored():
    core = CORE.replace(b'ExampleEhCacheManager"/>', b'ExampleEhCacheManager" lazy-init="true"/>')
    plan = plan_of((CTX, ctx(PLACEHOLDER, core, DATASOURCE, DAO)))
    assert b"ExampleEhCacheManager" not in plan.files[CTX]


def test_settings_left_behind_by_jcs_and_db_loader():
    core = (CORE.replace(b"ExampleEhCacheManager", b"ExampleJCSCacheManager")
            .replace(b"ExampleServiceLoader", b"ExampleServiceDBLoader")
            .replace(b'<property name="preloading" value="true"/>', b'<property name="preloading" value="false"/>'))
    plan = plan_of((CTX, ctx(PLACEHOLDER, core, DATASOURCE, DAO)))
    props = {p.key: p.value for p in plan.props}
    assert props["example.cache.type"] == "jcs" and props["example.service.loader"] == "db"
    assert "example.service.preloading" not in props


def test_query_manager_kept_without_a_datasource():
    plan = plan_of((CTX, ctx(PLACEHOLDER, CORE)))
    assert plan.datasource == "none"
    assert [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"] == ["datasource-not-moved: queryLoader",
                                                                         "datasource-not-moved: queryManager"]
    assert b'id="queryManager"' in plan.files[CTX]


def test_query_beans_stay_when_the_datasource_stays_in_the_xml():
    # the framework's query beans need a DataSource bean the Boot condition can see: only a moved one is certain
    jndi = b'    <bean id="ds" class="org.springframework.jndi.JndiObjectFactoryBean"/>\n'
    plan = plan_of((CTX, ctx(PLACEHOLDER, CORE, jndi)))
    assert plan.datasource == "kept"
    assert b"QueryManagerImpl" in plan.files[CTX] and b"ExampleQueryLoader" in plan.files[CTX]
    assert b"ExampleEhCacheManager" not in plan.files[CTX]
    assert [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"] == ["datasource-not-moved: queryLoader",
                                                                         "datasource-not-moved: queryManager"]


def test_refs_and_alias_to_a_removed_bean_stay():
    user = (b'    <alias name="cacheManager" alias="fwCache"/>\n'
            b'    <bean id="shopCache" class="com.example.shop.Cache" p:delegate-ref="cacheManager"/>\n')
    plan = plan_of((CTX, ctx(PLACEHOLDER, CORE, DATASOURCE, user, DAO)))
    out = plan.files[CTX]
    assert b'<alias name="cacheManager" alias="fwCache"/>' in out
    assert b'p:delegate-ref="cacheManager"' in out
    assert b"ExampleEhCacheManager" not in out
    assert {"fwCache", "shopCache"} <= plan.bean_ids


def test_extra_names_of_a_removed_bean_become_aliases():
    core = CORE.replace(b'<bean id="cacheManager" class',
                        b'<bean id="cacheManager" name="fwCache,legacyCache" class')
    plan = plan_of((CTX, ctx(PLACEHOLDER, core, DATASOURCE, DAO)))
    out = plan.files[CTX]
    assert (b'    <alias name="cacheManager" alias="fwCache"/>\n'
            b'    <alias name="cacheManager" alias="legacyCache"/>\n') in out
    assert {"fwCache", "legacyCache"} <= plan.bean_ids


def test_inner_core_bean_is_left_alone():
    inner = (b'    <bean id="holder" class="com.example.shop.Holder">\n'
             b'        <property name="cache"><bean class="com.example.fw.cache.ExampleEhCacheManager"/></property>\n'
             b'    </bean>\n')
    plan = plan_of((CTX, ctx(PLACEHOLDER, CORE, DATASOURCE, inner, DAO)))
    assert b'<bean class="com.example.fw.cache.ExampleEhCacheManager"/>' in plan.files[CTX]


def test_core_class_under_another_id_is_reported():
    other = b'    <bean id="myLoader" class="com.example.fw.service.ExampleServiceLoader"/>\n'
    plan = plan_of((CTX, ctx(PLACEHOLDER, CORE, DATASOURCE, other, DAO)))
    assert "other-id: myLoader, serviceLoader" in [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"]
    assert b'id="myLoader"' in plan.files[CTX]


def test_prefixed_beans_namespace():
    head = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
            b'<b:beans xmlns:b="http://www.springframework.org/schema/beans">\n')
    body = (b'    <b:bean id="cacheManager" name="fwCache" class="com.example.fw.cache.ExampleEhCacheManager"/>\n'
            b'    <b:bean id="dao" class="com.example.shop.Dao"><b:property name="c" ref="fwCache"/></b:bean>\n')
    plan = plan_of((CTX, head + body + b"</b:beans>\n"))
    out = plan.files[CTX]
    etree.fromstring(out)
    assert b'<b:alias name="cacheManager" alias="fwCache"/>' in out
    assert b"ExampleEhCacheManager" not in out


def test_dtd_style_file_without_namespace():
    head = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
            b'<!DOCTYPE beans PUBLIC "-//SPRING//DTD BEAN 2.0//EN" '
            b'"http://www.springframework.org/dtd/spring-beans-2.0.dtd">\n<beans>\n')
    plan = plan_of((CTX, head + CORE + b'    <bean id="dao" class="com.example.shop.Dao"/>\n' + TAIL))
    out = plan.files[CTX]
    assert out.startswith(head)
    assert b"ExampleEhCacheManager" not in out and b'id="dao"' in out


def test_core_bean_inside_a_profile_is_kept():
    prof = (b'    <beans profile="dev">\n'
            b'        <bean id="cacheManager" class="com.example.fw.cache.ExampleEhCacheManager"/>\n'
            b'    </beans>\n')
    core = CORE.replace(b'    <bean id="cacheManager" class="com.example.fw.cache.ExampleEhCacheManager"/>\n', b"")
    plan = plan_of((CTX, ctx(PLACEHOLDER, core, DATASOURCE, DAO, prof)))
    assert b'<beans profile="dev">' in plan.files[CTX] and b"ExampleEhCacheManager" in plan.files[CTX]
    assert "inside-profile: cacheManager" in [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"]


# ---- 6.2 placeholder configurer -----------------------------------------------------------------------------------


def test_namespace_placeholder_is_removed():
    ns = b'    <context:property-placeholder location="${CONFIG_PATH}/example.properties"/>\n'
    plan = plan_of((CTX, ctx(ns, CORE, DATASOURCE, DAO)))
    assert b"property-placeholder" not in plan.files[CTX] and plan.datasource == "moved"


@pytest.mark.parametrize("placeholder", [
    b'    <context:property-placeholder location="classpath:db.properties"/>\n',
    b'    <context:property-placeholder location="${CONFIG_PATH}/example.properties" properties-ref="p"/>\n',
    PLACEHOLDER.replace(b'value="file:${CONFIG_PATH}/example.properties"',
                        b'value="file:${CONFIG_PATH}/example.properties,classpath:x.properties"'),
])
def test_other_placeholder_is_kept_and_blocks_the_datasource(placeholder):
    plan = plan_of((CTX, ctx(placeholder, CORE, DATASOURCE, DAO)))
    assert "PLACEHOLDER_KEPT" in codes(plan)
    assert plan.datasource == "kept" and b"BasicDataSource" in plan.files[CTX]
    assert "placeholder-configurer-kept: mainDataSource" in [i.what for i in plan.items
                                                             if i.code == "DATASOURCE_KEPT"]


def test_placeholder_with_a_location_list():
    ph = (b'    <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer">\n'
          b'        <property name="locations"><list><value>file:${CONFIG_PATH}/example.properties</value></list>'
          b'</property>\n        <property name="ignoreUnresolvablePlaceholders" value="false"/>\n    </bean>\n')
    plan = plan_of((CTX, ctx(ph, CORE, DATASOURCE, DAO)))
    assert b"PlaceholderConfigurer" not in plan.files[CTX] and "PLACEHOLDER_KEPT" not in codes(plan)


# ---- several files ------------------------------------------------------------------------------------------------


def test_datasource_and_dao_in_different_files_and_empty_file_deleted():
    root = ctx(b'    <import resource="context-fw.xml"/>\n    <import resource="classpath:context-dao.xml"/>\n')
    fw = ctx(PLACEHOLDER, CORE)
    dao = ctx(DATASOURCE, DAO)
    base = "src/main/resources/"
    plan = plan_of((base + "applicationContext.xml", root), (base + "context-fw.xml", fw),
                   (base + "context-dao.xml", dao))
    assert plan.datasource == "moved"
    assert plan.deleted == [base + "context-fw.xml"]
    assert base + "context-fw.xml" not in plan.files
    new_root = plan.files[base + "applicationContext.xml"]
    assert b"context-fw.xml" not in new_root and b"classpath:context-dao.xml" in new_root
    new_dao = plan.files[base + "context-dao.xml"]
    assert b'<alias name="dataSource" alias="mainDataSource"/>' in new_dao and new_dao.count(b"<ref bean=") == 1
    assert b"QueryManagerImpl" not in plan.files.get(base + "context-fw.xml", b"")


def test_file_left_with_only_the_datasource_alias_is_kept():
    base = "src/main/resources/"
    plan = plan_of((base + "applicationContext.xml", ctx(b'    <import resource="context-ds.xml"/>\n', DAO)),
                   (base + "context-ds.xml", ctx(DATASOURCE)))
    assert plan.deleted == []
    assert b'<alias name="dataSource" alias="mainDataSource"/>' in plan.files[base + "context-ds.xml"]


def test_file_imported_in_an_unknown_way_is_not_deleted():
    root = ctx(b'    <import resource="classpath*:context-*.xml"/>\n')
    fw = ctx(CORE)
    base = "src/main/resources/"
    plan = plan_of((base + "applicationContext.xml", root), (base + "context-fw.xml", fw))
    assert plan.deleted == []
    assert base + "context-fw.xml" in plan.files
    etree.fromstring(plan.files[base + "context-fw.xml"])


def test_unreadable_file_is_left_alone_and_blocks_the_datasource():
    bad = b"<beans><bean id='x'></beans>"
    plan = plan_of((CTX, ctx(PLACEHOLDER, CORE, DATASOURCE, DAO)), ("src/main/resources/broken.xml", bad))
    assert plan.files["src/main/resources/broken.xml"] == bad
    assert "UNREADABLE" in codes(plan)
    assert plan.datasource == "kept"
    assert b'id="queryManager"' in plan.files[CTX]


def test_read_context_refuses_a_root_that_is_not_beans():
    cf = read_context(b"<service/>", "x.xml", RULES)
    assert not cf.ok and cf.problem == "not-beans-root" and cf.beans == []


def test_read_context_lists_imports_and_beans():
    cf = read_context(ctx(b'    <import resource="a.xml"/>\n', CORE), CTX, RULES)
    assert cf.ok and cf.imports == ["a.xml"]
    assert [b.id for b in cf.beans if b.element == "bean"] == ["cacheManager", "serviceLoader", "serviceManager",
                                                                "queryLoader", "queryManager"]
    sm = next(b for b in cf.beans if b.id == "serviceManager")
    assert [(p.name, p.kind, p.value) for p in sm.props] == [("cacheManager", "ref", "cacheManager"),
                                                             ("serviceLoader", "ref", "serviceLoader"),
                                                             ("preloading", "value", "true")]
    assert cf.data[sm.start:sm.end].startswith(b'<bean id="serviceManager"')
    assert cf.data[sm.start:sm.end].endswith(b"</bean>")


# ---- span edits leave every other byte identical ------------------------------------------------------------------


def test_span_edits_leave_every_other_byte_identical():
    # CRLF line ends, EUC-KR text, entity references, CDATA, odd attribute order and spacing, a processing
    # instruction: every line that holds no removed element must come back byte for byte, in order.
    head = ('<?xml version="1.0" encoding="EUC-KR"?>\r\n'
            '<?custom keep me?>\r\n'
            '<beans   xsi:schemaLocation="http://www.springframework.org/schema/beans '
            'http://www.springframework.org/schema/beans/spring-beans.xsd"\r\n'
            '  xmlns="http://www.springframework.org/schema/beans"   '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" >\r\n').encode("euc-kr")
    lines = [
        "  <!-- 프레임워크 설정 &amp; 기본값 -->\r\n",
        '  <bean class="com.example.fw.cache.ExampleEhCacheManager"   id="cacheManager" />\r\n',
        '  <bean id="shopBean"    class="com.example.shop.Shop" >\r\n',
        '    <property name="title"><value><![CDATA[a <b> & c]]></value></property>\r\n',
        '    <property name="note" value="&#54620;&lt;&quot;"/>\r\n',
        "  </bean>\r\n",
        '\t<bean id="serviceLoader" class="com.example.fw.service.ExampleServiceLoader"/>\t\r\n',
        "  <!-- 한글 주석 -->\r\n",
    ]
    body = [x.encode("euc-kr") for x in lines]
    data = head + b"".join(body) + b"</beans>\r\n"
    plan = plan_of((CTX, data))
    expected = head + b"".join(b for i, b in enumerate(body) if i not in (1, 6)) + b"</beans>\r\n"
    assert plan.files[CTX] == expected
    etree.fromstring(plan.files[CTX])


def test_apply_spans_rejects_overlap():
    with pytest.raises(ValueError):
        apply_spans(b"abcdef", [SpanEdit(1, 3, b""), SpanEdit(2, 4, b"")])
    assert apply_spans(b"abcdef", [SpanEdit(4, 5, b"X"), SpanEdit(0, 1, b"")]) == b"bcdXf"


def test_parse_reports_offsets_of_attribute_values():
    data = ctx(b'    <bean id="a&amp;b" class="x.Y"/>\n')
    doc, problem = parse_xml(data, RULES)
    assert problem == "" and doc is not None
    bean = doc.root.children[0]
    a = bean.attr("id")
    assert a.value == "a&b" and data[a.vstart:a.vend] == b"a&amp;b"


# ---- Spring's own XML reader --------------------------------------------------------------------------------------

M2 = Path.home() / ".m2" / "repository"
SPRING = ["spring-beans", "spring-core", "spring-context", "spring-aop", "spring-expression", "spring-tx"]
JAVA = r"""
import org.springframework.beans.factory.support.DefaultListableBeanFactory;
import org.springframework.beans.factory.xml.XmlBeanDefinitionReader;
import org.springframework.core.io.FileSystemResource;
public class LoadXml {
    public static void main(String[] args) {
        DefaultListableBeanFactory f = new DefaultListableBeanFactory();
        XmlBeanDefinitionReader r = new XmlBeanDefinitionReader(f);
        for (String a : args) r.loadBeanDefinitions(new FileSystemResource(a));
        StringBuilder sb = new StringBuilder("{\"beans\":[");
        String[] names = f.getBeanDefinitionNames();
        java.util.Arrays.sort(names);
        for (int i = 0; i < names.length; i++) sb.append(i > 0 ? "," : "").append('"').append(names[i]).append('"');
        sb.append("],\"aliases\":{");
        boolean first = true;
        for (String t : new String[] {"dataSource", "cacheManager"}) {
            for (String al : f.getAliases(t)) {
                sb.append(first ? "" : ",").append('"').append(al).append("\":\"").append(t).append('"');
                first = false;
            }
        }
        System.out.println(sb.append("}}"));
    }
}
"""


def _spring_classpath() -> tuple[str, str]:
    """Return (classpath, skip reason)."""
    def versions(a: str) -> set[str]:
        base = M2 / "org/springframework" / a
        if not base.is_dir():
            return set()
        return {d.name for d in base.iterdir() if re.fullmatch(r"7\.\d+\.\d+", d.name)
                and (d / f"{a}-{d.name}.jar").is_file()}
    common = set.intersection(*[versions(a) for a in SPRING])
    logging = sorted((M2 / "commons-logging/commons-logging").glob("*/commons-logging-*.jar"))
    if not common or not logging:
        return "", "Spring 7 jars or commons-logging missing from ~/.m2/repository"
    v = max(common, key=lambda s: tuple(int(x) for x in s.split(".")))
    jars = [M2 / "org/springframework" / a / v / f"{a}-{v}.jar" for a in SPRING] + [logging[-1]]
    return os.pathsep.join(str(j) for j in jars), ""


def _java() -> str | None:
    home = os.environ.get("JAVA21_HOME", "").strip()
    if home and (Path(home) / "bin" / "java").is_file():
        return str(Path(home) / "bin" / "java")
    return shutil.which("java")


def _load_with_spring(tmp_path: Path, files: dict[str, bytes]) -> subprocess.CompletedProcess:
    cp, why = _spring_classpath()
    java = _java()
    if why or not java:
        pytest.skip(why or "no java")
    src = tmp_path / "LoadXml.java"
    src.write_text(JAVA, encoding="utf-8")
    paths = []
    for name, data in files.items():
        p = tmp_path / name
        p.write_bytes(data)
        paths.append(str(p))
    return subprocess.run([java, "-cp", cp, str(src), *paths], capture_output=True, text=True, timeout=120)


@pytest.mark.integration
def test_u1_result_is_accepted_by_springs_xml_reader(tmp_path):
    original = ctx(PLACEHOLDER, CORE, DATASOURCE, DAO)
    # the classic file itself is refused by Spring 7 (<ref local> left the schema): the fix is what makes it load
    before = _load_with_spring(tmp_path, {"before.xml": original})
    assert before.returncode != 0 and "local" in (before.stderr + before.stdout)
    plan = plan_of((CTX, original))
    after = _load_with_spring(tmp_path, {"after.xml": plan.files[CTX]})
    assert after.returncode == 0, after.stderr[-2000:]
    result = json.loads(after.stdout.strip().splitlines()[-1])
    assert result == {"beans": ["exampleDao", "txManager"], "aliases": {"mainDataSource": "dataSource"}}


@pytest.mark.integration
def test_u4_kept_core_bean_and_aliases_are_accepted_by_springs_xml_reader(tmp_path):
    core = (CORE.replace(b'<bean id="cacheManager" class', b'<bean id="cacheManager" name="fwCache" class')
            .replace(b'<property name="preloading" value="true"/>',
                     b'<property name="preloading" value="true"/><property name="timeout" value="5"/>'))
    plan = plan_of((CTX, ctx(PLACEHOLDER, core, DATASOURCE, DAO)))
    run = _load_with_spring(tmp_path, {"u4.xml": plan.files[CTX]})
    assert run.returncode == 0, run.stderr[-2000:]
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result["beans"] == ["exampleDao", "serviceManager", "txManager"]
    assert result["aliases"] == {"mainDataSource": "dataSource", "fwCache": "cacheManager"}


def test_read_context_marks_nested_profile_declarations():
    prof = (b'    <beans profile="dev">\n'
            b'        <bean id="devBean" class="com.example.shop.Dev"/>\n'
            b'    </beans>\n')
    cf = read_context(ctx(b'    <bean id="top" class="com.example.shop.Top"/>\n', prof), CTX, RULES)
    assert [(b.id, b.nested) for b in cf.beans] == [("top", False), ("devBean", True)]


# ---- parents, lenient configurers, pool rename, codes (docs/FW-UPGRADE.md sections 6.1, 6.2, 7) -------------------

from sbmig.fwupgrade.contextxml import CORE_KEPT_REASONS, PLACEHOLDER_REASONS, UNREADABLE_REASONS, XML_BEANS_KEPT_REASONS


def test_core_bean_named_as_parent_is_kept():
    child = (b'    <bean id="batchServiceManager" parent="serviceManager">\n'
             b'        <property name="preloading" value="true"/>\n    </bean>\n')
    plan = plan_of((CTX, ctx(PLACEHOLDER, CORE, child, DATASOURCE, DAO)))
    out = plan.files[CTX]
    assert b'id="serviceManager"' in out and b'parent="serviceManager"' in out
    assert "parent-of-bean: serviceManager" in [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"]
    assert b'id="cacheManager"' not in out                  # the others still go
    assert "example.service.preloading" not in [p.key for p in plan.props]


def test_parent_of_an_inner_bean_counts_too():
    holder = (b'    <bean id="h" class="com.example.shop.H"><property name="c">'
              b'<bean parent="cacheManager"/></property></bean>\n')
    plan = plan_of((CTX, ctx(PLACEHOLDER, CORE, holder, DATASOURCE, DAO)))
    assert b'<bean id="cacheManager"' in plan.files[CTX]


@pytest.mark.parametrize("lenient", [
    PLACEHOLDER.replace(b"    </bean>", b'        <property name="ignoreUnresolvablePlaceholders" value="true"/>\n'
                                       b"    </bean>"),
    PLACEHOLDER.replace(b"    </bean>", b'        <property name="ignoreUnresolvablePlaceholders" value="${x}"/>\n'
                                       b"    </bean>"),
    b'    <context:property-placeholder location="${CONFIG_PATH}/example.properties" ignore-unresolvable="true"/>\n',
])
def test_lenient_standard_configurer_is_kept_and_does_not_block_the_datasource(lenient):
    plan = plan_of((CTX, ctx(lenient, CORE, DATASOURCE, DAO)))
    out = plan.files[CTX]
    assert lenient.strip() in out
    whats = [i.what for i in plan.items if i.code == "PLACEHOLDER_KEPT"]
    assert len(whats) == 1 and whats[0].startswith("lenient")
    assert plan.datasource == "moved"


def test_lenient_false_is_removed():
    ph = PLACEHOLDER.replace(b"    </bean>", b'        <property name="ignoreUnresolvablePlaceholders" '
                                          b'value="false"/>\n    </bean>')
    plan = plan_of((CTX, ctx(ph, CORE, DATASOURCE, DAO)))
    assert b"PlaceholderConfigurer" not in plan.files[CTX]


def test_item_codes_come_from_the_exported_tuples():
    variants = [
        ctx(PLACEHOLDER, CORE.replace(b'ExampleEhCacheManager"/>', b'ExampleEhCacheManager" init-method="x"/>'),
            DATASOURCE, DAO),
        ctx(b'    <context:property-placeholder location="classpath:a.properties"/>\n', CORE, DATASOURCE, DAO),
        ctx(PLACEHOLDER, CORE, b'    <bean id="other" class="com.example.fw.cache.ExampleEhCacheManager"/>\n'),
        ctx(PLACEHOLDER, CORE, b'    <bean id="b" parent="cacheManager"/>\n', DATASOURCE, DAO),
    ]
    plan = plan_of(*[(f"src/main/resources/c{i}.xml", v) for i, v in enumerate(variants)],
                   ("src/main/resources/bad.xml", b"<beans>"))
    seen = set()
    for i in plan.items:
        code = i.what.split(":", 1)[0]
        table = {"CORE_BEAN_KEPT": CORE_KEPT_REASONS, "PLACEHOLDER_KEPT": PLACEHOLDER_REASONS,
                 "UNREADABLE": UNREADABLE_REASONS}.get(i.code)
        if table is not None:
            assert code in table, i
            seen.add(i.code)
    assert seen == {"CORE_BEAN_KEPT", "PLACEHOLDER_KEPT", "UNREADABLE"}


def test_kept_legacy_configurer_gets_the_class_spring_boot_recognises():
    legacy = (b'    <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer">\n'
              b'        <property name="location" value="classpath:db.properties"/>\n    </bean>\n')
    plan = plan_of((CTX, ctx(legacy, CORE, DATASOURCE, DAO)))
    out = plan.files[CTX]
    renamed = legacy.replace(b"org.springframework.beans.factory.config.PropertyPlaceholderConfigurer",
                             b"org.springframework.context.support.PropertySourcesPlaceholderConfigurer").replace(
        b'<property name="location"', b'<property name="localOverride" value="true"/>\n        <property name="location"')
    assert out.startswith(HEAD + renamed)                   # the class and localOverride, nothing else
    assert [i.what for i in plan.items if i.code == "PLACEHOLDER_KEPT"] == [
        "other-location: PropertySourcesPlaceholderConfigurer; local-override-set: PropertySourcesPlaceholderConfigurer"]
    odd = legacy.replace(b"    </bean>", b'        <property name="systemPropertiesModeName" value="X"/>\n    </bean>')
    plan = plan_of((CTX, ctx(odd, CORE, DATASOURCE, DAO)))
    assert b"beans.factory.config.PropertyPlaceholderConfigurer" in plan.files[CTX]
    assert [i.what for i in plan.items if i.code == "PLACEHOLDER_KEPT"] == ["legacy-class: PropertyPlaceholderConfigurer"]


def test_a_bean_without_id_is_named_by_its_class_after_the_edits_in_every_item():
    legacy = (b'    <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer">\n'
              b'        <property name="location" value="classpath:db.properties"/>\n    </bean>\n')
    trigger = b'    <bean class="org.springframework.scheduling.quartz.CronTriggerBean"/>\n'
    plan = plan_of((CTX, ctx(legacy, trigger, CORE, DATASOURCE, DAO)))
    assert [i.what for i in plan.items if i.code == "PLACEHOLDER_KEPT"] == [
        "other-location: PropertySourcesPlaceholderConfigurer; local-override-set: PropertySourcesPlaceholderConfigurer"]
    kept = next(i.what for i in plan.items if i.code == "XML_BEANS_KEPT")
    assert kept.startswith("PropertySourcesPlaceholderConfigurer, CronTriggerFactoryBean, ")



# ---- core bean attributes at their default value (section 6.1) ----------------------------------------------------


@pytest.mark.parametrize("attrs", ['scope="singleton"', 'singleton="true"', 'autowire="default"', 'autowire="no"',
                                   'abstract="false"', 'primary="false"', 'autowire-candidate="true"',
                                   'dependency-check="none"', 'scope="singleton" autowire="default" lazy-init="true"'])
def test_core_bean_attribute_at_its_default_value_counts_as_absent(attrs):
    # scope="singleton", autowire="default" and the like mean the bean is unchanged
    core = CORE.replace(b'ExampleEhCacheManager"/>', f'ExampleEhCacheManager" {attrs}/>'.encode())
    plan = plan_of((CTX, ctx(PLACEHOLDER, core, DATASOURCE, DAO)))
    assert b"ExampleEhCacheManager" not in plan.files[CTX]
    assert not [i for i in plan.items if i.code == "CORE_BEAN_KEPT"]


@pytest.mark.parametrize("attrs,what", [('scope="prototype"', "attribute: cacheManager, scope"),
                                        ('autowire="byName"', "attribute: cacheManager, autowire"),
                                        ('primary="true"', "attribute: cacheManager, primary")])
def test_core_bean_attribute_at_another_value_keeps_it(attrs, what):
    core = CORE.replace(b'ExampleEhCacheManager"/>', f'ExampleEhCacheManager" {attrs}/>'.encode())
    plan = plan_of((CTX, ctx(PLACEHOLDER, core, DATASOURCE, DAO)))
    assert [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"] == [what]


def test_every_name_in_an_item_is_a_safe_name():
    # rule 7: names from aliases, name lists and profiles pass the pattern or are left out
    weird = (b'    <alias name="cacheManager" alias="a b&lt;c"/>\n'
             b'    <bean id="x:y" name="ok1,bad name;ok2" class="com.example.shop.X"/>\n'
             b'    <beans profile="dev"><bean id="dev bean" class="com.example.fw.cache.ExampleEhCacheManager"/>'
             b"</beans>\n")
    plan = plan_of((CTX, ctx(PLACEHOLDER, CORE, DATASOURCE, DAO, weird)))
    from sbmig.fwupgrade.contextxml import safe_names
    for i in plan.items:
        for part in i.what.split("; "):
            names = part.split(": ", 1)[-1] if ": " in part else part
            for n in [x.strip() for x in names.split(",") if x.strip()]:
                assert n.startswith("+") or safe_names([n]) == [n], (i, n)


def test_an_incomplete_context_keeps_the_datasource_and_the_query_beans_without_an_unreadable_item():
    from sbmig.fwupgrade.datasource import DATASOURCE_KEPT_REASONS
    files = [read_context(ctx(PLACEHOLDER, CORE, DATASOURCE, DAO), CTX, RULES)]
    plan = plan_context(files, RULES, complete=False)
    assert plan.datasource == "kept" and "UNREADABLE" not in codes(plan)
    assert [i.what for i in plan.items if i.code == "DATASOURCE_KEPT"] == ["context-not-complete: mainDataSource"]
    assert [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"] == ["context-not-complete: queryLoader",
                                                                         "context-not-complete: queryManager"]
    assert b"QueryManagerImpl" in plan.files[CTX] and b"ExampleEhCacheManager" not in plan.files[CTX]
    assert "context-not-complete" in DATASOURCE_KEPT_REASONS and "context-not-complete" in CORE_KEPT_REASONS
    # no datasource seen at all: the state is not "none" (the unseen files may hold one)
    none_seen = plan_context([read_context(ctx(PLACEHOLDER, CORE), CTX, RULES)], RULES, complete=False)
    assert none_seen.datasource == "kept"
    assert [i.what for i in none_seen.items if i.code == "DATASOURCE_KEPT"] == ["context-not-complete"]
    # complete stays the default and unreadable-file keeps its meaning
    assert plan_of((CTX, ctx(PLACEHOLDER, CORE, DATASOURCE, DAO))).datasource == "moved"


def test_a_removed_bean_between_blank_lines_leaves_one_blank_line():
    body = CORE.replace(b'    <bean id="serviceLoader"', b'\n    <bean id="serviceLoader"').replace(
        b'    <bean id="serviceManager"', b'\n    <bean id="serviceManager"')
    out = plan_of((CTX, ctx(PLACEHOLDER, body, DATASOURCE, DAO))).files[CTX]
    assert b"\n\n\n" not in out


def test_bean_classes_and_proxying_elements_helpers():
    from sbmig.fwupgrade.contextxml import all_bean_classes, bean_classes, proxying_elements
    xml = (HEAD.replace(b'xmlns:xsi=', b'xmlns:tx="http://www.springframework.org/schema/tx"\n'
                        b'       xmlns:x="http://www.springframework.org/schema/aop"\n       xmlns:xsi=')
           + b'    <bean id="a" class="com.example.shop.A"><property name="b"><bean class="com.example.shop.B"/>'
           b"</property></bean>\n"
           b'    <beans profile="dev"><bean id="c" class=" com.example.shop.C "/></beans>\n'
           b"    <tx:annotation-driven/>\n    <x:aspectj-autoproxy/>\n    <x:config/>\n" + TAIL)
    cf = read_context(xml, CTX, RULES)
    # top-level and profile beans only: an inner bean is no injection candidate
    assert bean_classes(cf) == frozenset({"com.example.shop.A", "com.example.shop.C"})
    assert all_bean_classes(cf) == frozenset({"com.example.shop.A", "com.example.shop.B", "com.example.shop.C"})
    assert proxying_elements(cf, RULES) == ("annotation-driven", "aspectj-autoproxy", "config")
    bad = read_context(b"<beans>", CTX, RULES)
    assert bean_classes(bad) == frozenset() and proxying_elements(bad, RULES) == ()



def test_scan_elements_helper_matches_the_context_namespace():
    from sbmig.fwupgrade.contextxml import scan_elements
    xml = (HEAD.replace(b'xmlns:context="http://www.springframework.org/schema/context"',
                        b'xmlns:c2="http://www.springframework.org/schema/context" xmlns:context="urn:other"')
           + b'    <c2:component-scan base-package="a"/>\n    <beans profile="p"><c2:component-scan base-package="b"/>'
           b'</beans>\n    <context:component-scan base-package="c"/>\n' + TAIL)
    assert scan_elements(read_context(xml, CTX, RULES), RULES) == ("component-scan",)
    assert scan_elements(read_context(ctx(CORE), CTX, RULES), RULES) == ()
    assert scan_elements(read_context(b"<beans>", CTX, RULES), RULES) == ()



# ---- section 7 follows bean inheritance; a renamed configurer keeps its own file winning ---------------------

DBCP_FAMILY = (b'    <bean id="basePool" abstract="true" class="org.apache.commons.dbcp.BasicDataSource" '
               b'destroy-method="close">\n        <property name="driverClassName" value="${db.driver}"/>\n    </bean>\n'
               b'    <bean id="shopDataSource" parent="basePool" p:maxWait="5000">\n'
               b'        <property name="url" value="${db.url}"/>\n        <property name="password" value="lit"/>\n'
               b'        <property name="maxActive" value="7"/>\n    </bean>\n')
PHEAD = HEAD                                            # it declares the p: namespace already


def test_parent_refs_counts_parents_of_inner_beans_and_alias_targets():
    from sbmig.fwupgrade.contextxml import parent_refs
    xml = ctx(b'    <bean id="a" class="x.A"><property name="p"><bean parent="inner"/></property></bean>\n'
              b'    <bean id="b" parent="top"/>\n    <alias name="real" alias="other"/>\n')
    assert parent_refs(read_context(xml, CTX, RULES)) == frozenset({"inner", "top", "real"})
    assert parent_refs(read_context(b"<beans>", CTX, RULES)) == frozenset()


def test_a_renamed_configurer_gets_local_override_and_an_own_mode_is_kept():
    legacy = (b'    <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer">\n'
              b'        <property name="location" value="classpath:app.properties"/>\n    </bean>\n')
    plan = plan_of((CTX, ctx(legacy, CORE, DATASOURCE, DAO)))
    assert b'<property name="localOverride" value="true"/>' in plan.files[CTX]
    assert "local-override-set" in PLACEHOLDER_REASONS
    mode = legacy.replace(b"    </bean>", b'        <property name="systemPropertiesModeName" '
                                          b'value="SYSTEM_PROPERTIES_MODE_OVERRIDE"/>\n    </bean>')
    plan = plan_of((CTX, ctx(mode, CORE, DATASOURCE, DAO)))
    assert b"beans.factory.config.PropertyPlaceholderConfigurer" in plan.files[CTX]
    assert b"localOverride" not in plan.files[CTX]
    self_closing = (b'    <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer" '
                    b'p:location="classpath:app.properties"/>\n')
    out = plan_of((CTX, PHEAD + self_closing + TAIL)).files[CTX]
    assert (b'p:location="classpath:app.properties">\n        <property name="localOverride" value="true"/>\n'
            b"    </bean>") in out
    etree.fromstring(out)



# ---- the pool class is never renamed; removals are decided with the whole tree in view ------------------------

from sbmig.fwupgrade.contextxml import TreeFacts, kept_classes, override_configurers  # noqa: E402


def test_a_kept_pool_and_its_family_are_never_rewritten():
    data = PHEAD + DBCP_FAMILY + DAO.replace(b"mainDataSource", b"shopDataSource") + TAIL
    plan = plan_of((CTX, data))
    assert plan.files[CTX] == data.replace(b"<ref local=", b"<ref bean=")
    assert "json-view" not in next(i.what for i in plan.items if i.code == "XML_BEANS_KEPT")


@pytest.mark.parametrize("facts,reason", [
    (TreeFacts(parents_named=frozenset({"serviceManager"})), "parent-of-bean"),
    (TreeFacts(overrides=True), "property-override"),
    (TreeFacts(complete=False), "context-not-complete"),
])
def test_the_tree_keeps_a_core_bean(facts, reason):
    plan = plan_context([read_context(ctx(PLACEHOLDER, CORE, DATASOURCE, DAO), CTX, RULES)], RULES, tree=facts)
    kept = [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"]
    assert f"{reason}: serviceManager" in kept and b'id="serviceManager"' in plan.files[CTX]
    assert reason in CORE_KEPT_REASONS


def test_a_core_bean_named_as_parent_in_another_file_is_kept():
    other = read_context(ctx(b'    <bean id="svcChild" parent="serviceManager"/>\n'), "src/main/resources/o.xml", RULES)
    from sbmig.fwupgrade.contextxml import parent_refs
    facts = TreeFacts(parents_named=parent_refs(other))
    plan = plan_context([read_context(ctx(PLACEHOLDER, CORE, DATASOURCE, DAO), CTX, RULES)], RULES,
                        other_files=[other], tree=facts)
    assert "parent-of-bean: serviceManager" in [i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"]


def test_a_project_class_named_like_a_spring_configurer_is_neither_removed_nor_renamed():
    # a project subclass that decodes ENC(...) values would be replaced by Spring's own class
    pph = (b'    <bean id="config" class="com.example.shop.cfg.PropertyPlaceholderConfigurer">\n'
           b'        <property name="location" value="file:${CONFIG_PATH}/example.properties"/>\n    </bean>\n')
    plan = plan_of((CTX, ctx(pph, CORE, DATASOURCE, DAO)))
    assert pph in plan.files[CTX] and b"localOverride" not in plan.files[CTX]
    assert [i.what for i in plan.items if i.code == "PLACEHOLDER_KEPT"] == ["project-configurer: config"]
    assert plan.datasource == "kept"                         # a kept non-standard configurer blocks the move
    assert "project-configurer" in PLACEHOLDER_REASONS


def test_jackson1_view_parts_go_into_the_kept_beans_item():
    old = b"org.springframework.web.servlet.view.json.MappingJacksonJsonView"
    views = (b'    <bean id="bare" class="' + old + b'"/>\n'
             b'    <bean id="set" class="' + old + b'"><property name="prettyPrint" value="true"/></bean>\n')
    plan = plan_of((CTX, ctx(PLACEHOLDER, CORE, DATASOURCE, DAO, views)))
    kept = next(i.what for i in plan.items if i.code == "XML_BEANS_KEPT")
    assert kept.endswith("; json-view-replaced: bare; json-view-kept: set")
    assert XML_BEANS_KEPT_REASONS == ("json-view-replaced", "json-view-kept")


def test_override_configurers_and_kept_classes():
    over = read_context(ctx(b'    <bean class="org.springframework.beans.factory.config.PropertyOverrideConfigurer"/>\n'),
                        CTX, RULES)
    elem = read_context(ctx(b'    <context:property-override location="classpath:o.properties"/>\n'), CTX, RULES)
    plain = read_context(ctx(CORE), CTX, RULES)
    project = read_context(ctx(b'    <bean class="com.example.shop.PropertyOverrideConfigurer"/>\n'), CTX, RULES)
    assert override_configurers(over, RULES) and override_configurers(elem, RULES)
    assert not override_configurers(plain, RULES) and not override_configurers(project, RULES)
    inner = read_context(ctx(b'    <bean id="a" class="com.example.shop.A"><property name="p">'
                             b'<bean class="com.example.shop.B"/></property></bean>\n'
                             b'    <beans profile="p"><bean class="com.example.shop.C"/></beans>\n'), CTX, RULES)
    assert kept_classes(inner) == frozenset({"com.example.shop.A", "com.example.shop.B", "com.example.shop.C"})


# ---- a class the tree builds is never a framework class, whatever its name ---------------------------------------


def test_an_own_class_named_like_a_core_bean_class_is_kept():
    own = frozenset({"com.example.fw.cache.ExampleEhCacheManager"})
    plan = plan_context([read_context(ctx(PLACEHOLDER, CORE, DATASOURCE, DAO), CTX, RULES)], RULES,
                        tree=TreeFacts(own_classes=own))
    assert "other-class: cacheManager, ExampleEhCacheManager" in [
        i.what for i in plan.items if i.code == "CORE_BEAN_KEPT"]
    assert b"ExampleEhCacheManager" in plan.files[CTX]
    # without the tree's fact the same class is the framework's and the bean goes
    assert b"ExampleEhCacheManager" not in plan_of((CTX, ctx(PLACEHOLDER, CORE, DATASOURCE, DAO))).files[CTX]


def test_an_own_class_named_like_the_frameworks_configurer_is_a_project_configurer():
    conf = (b'    <bean id="cfg" class="com.example.shop.cfg.ExamplePropertySourcesPlaceholderConfigurer">\n'
            b'        <property name="location" value="file:${CONFIG_PATH}/example.properties"/>\n    </bean>\n')
    own = frozenset({"com.example.shop.cfg.ExamplePropertySourcesPlaceholderConfigurer"})
    plan = plan_context([read_context(ctx(conf, CORE, DATASOURCE, DAO), CTX, RULES)], RULES,
                        tree=TreeFacts(own_classes=own))
    assert conf in plan.files[CTX]
    assert [i.what for i in plan.items if i.code == "PLACEHOLDER_KEPT"] == ["project-configurer: cfg"]
    # the framework's own class (not in the tree) on the standard location is removed as before
    plan = plan_of((CTX, ctx(conf, CORE, DATASOURCE, DAO)))
    assert b"ExamplePropertySourcesPlaceholderConfigurer" not in plan.files[CTX]
