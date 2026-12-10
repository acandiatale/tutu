"""Survey (contract v2.1z-dv part 2): which files are followed, why a file is not asked, why an element stays."""
from __future__ import annotations

import pytest

from sbmig.beanjava import STAY_REASONS, signatures_for, survey
from sbmig.beanjava.survey import decapitalize
from tests.beanjava._project import APP, PKG, beans, cfg, element, project, xml_path

PLAIN = '    <bean id="a" class="com.example.shop.A"/>\n'


def one(tmp_path, body: str, root_attrs: str = "", **kw):
    root = project(tmp_path / "p", {"ctx.xml": beans(body, root_attrs)}, **kw)
    s = survey(root, [APP], cfg=cfg())
    assert len(s.files) == 1
    return s, s.files[0]


# ---- files and locations ---------------------------------------------------------------------------------------

def test_locations_classpath_and_imports_are_followed_relative_to_the_importer(tmp_path):
    root = project(tmp_path / "p", {
        "ctx.xml": beans('    <import resource="sub/dao.xml"/>\n    <import resource="classpath:other.xml"/>\n'),
        "sub/dao.xml": beans('    <import resource="more.xml"/>\n' + PLAIN),
        "sub/more.xml": beans('    <bean id="m" class="com.example.shop.M"/>\n'),
        "other.xml": beans('    <bean id="o" class="com.example.shop.O"/>\n'),
    }, ["classpath:ctx.xml"])
    s = survey(root, [APP], cfg=cfg())
    assert [f.path for f in s.files] == [xml_path(p) for p in ("ctx.xml", "sub/dao.xml", "sub/more.xml", "other.xml")]
    assert s.unresolved == 0
    ctx = s.file(xml_path("ctx.xml"))
    assert ctx.why == "nothing-offered"
    assert [i.target for i in ctx.imports] == [xml_path("sub/dao.xml"), xml_path("other.xml")]
    more = s.file(xml_path("sub/more.xml"))
    assert more.importers[0].kind == "xml" and more.importers[0].path == xml_path("sub/dao.xml")
    assert s.file(xml_path("other.xml")).deletable


@pytest.mark.parametrize("loc", ["classpath*:ctx-*.xml", "classpath:${env}.xml", "classpath:a?.xml", "file:/x.xml",
                                 "/WEB-INF/ctx.xml", "classpath:missing.xml", "classpath:#{x}.xml"])
def test_unresolved_locations_are_counted_and_block_deletion(tmp_path, loc):
    root = project(tmp_path / "p", {"ctx.xml": beans(PLAIN)}, ["classpath:ctx.xml", loc])
    s = survey(root, [APP], cfg=cfg())
    assert s.unresolved == 1
    assert len(s.files) == 1 and s.files[0].why == ""
    assert not s.files[0].deletable


def test_an_import_with_a_leading_slash_or_another_prefix_is_unresolved(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": beans('    <import resource="/abs.xml"/>\n'
                                                     '    <import resource="file:x.xml"/>\n' + PLAIN),
                                    "abs.xml": beans(PLAIN)}, ["classpath:ctx.xml"])
    s = survey(root, [APP], cfg=cfg())
    assert s.unresolved == 2 and len(s.files) == 1


def test_resource_roots_of_the_caller_are_module_relative(tmp_path):
    root = project(tmp_path / "p", {}, ["classpath:legacy/ctx.xml"])
    (root / "conf/legacy").mkdir(parents=True)
    (root / "conf/legacy/ctx.xml").write_text(beans(PLAIN), encoding="utf-8")
    assert survey(root, [APP], cfg=cfg()).unresolved == 1
    s = survey(root, [APP], cfg=cfg(), resource_roots=lambda m: ["conf"])
    assert [f.path for f in s.files] == ["conf/legacy/ctx.xml"]


def test_only_the_application_class_own_module_is_searched(tmp_path):
    root = tmp_path / "p"
    project(root / "boot", {}, ["classpath:ctx.xml"])
    (root / "pom.xml").write_text("<project/>", encoding="utf-8")
    (root / "back/src/main/resources").mkdir(parents=True)
    (root / "back/src/main/resources/ctx.xml").write_text(beans(PLAIN), encoding="utf-8")
    s = survey(root, ["boot/" + APP], cfg=cfg())
    assert s.files == [] and s.unresolved == 1
    assert s.apps["boot/" + APP].module == "boot"


def test_a_file_reached_from_two_application_classes_is_shared(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": beans(PLAIN)}, ["classpath:ctx.xml"])
    other = "src/main/java/com/example/shop/boot/OtherApplication.java"
    project(root, {}, ["classpath:ctx.xml"], app=other)
    s = survey(root, [APP, other], cfg=cfg())
    assert [f.why for f in s.files] == ["shared"]


@pytest.mark.parametrize("shape", ["upgrade", "restructure", "convert"])
def test_the_three_generated_shapes_are_read_and_editable(tmp_path, shape):
    root = project(tmp_path / "p", {"a.xml": beans(PLAIN), "b.xml": beans('    <bean id="b" class="x.B"/>\n')},
                   shape=shape)
    s = survey(root, [APP], cfg=cfg())
    assert s.apps[APP].locations == ("classpath:a.xml", "classpath:b.xml")
    assert s.apps[APP].shape in ("template", "convert")
    assert all(f.deletable for f in s.files)


def test_a_hand_written_application_class_is_read_but_not_editable(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans(PLAIN)})
    (root / APP).write_text(f'package {PKG};\n@SpringBootApplication\n@ImportResource("classpath:a.xml")\n'
                            "public class ShopApplication {}\n", encoding="utf-8")
    s = survey(root, [APP], cfg=cfg())
    assert s.apps[APP].shape == "" and s.files[0].why == "" and not s.files[0].deletable


# ---- file reasons -------------------------------------------------------------------------------------------------

def test_file_reason_unreadable(tmp_path):
    root = project(tmp_path / "p", {"a.xml": "<beans><bean id='a'>", "b.xml": "<root/>"})
    s = survey(root, [APP], cfg=cfg())
    assert [f.why for f in s.files] == ["unreadable", "unreadable"]


def test_file_reason_too_large(tmp_path):
    big = beans(PLAIN + "    <!-- " + "x" * 3000 + " -->\n")
    root = project(tmp_path / "p", {"a.xml": big})
    assert survey(root, [APP], cfg=cfg(max_xml_kb=1)).files[0].why == "too-large"


def test_file_reason_over_limit(tmp_path):
    root = project(tmp_path / "p", {f"f{i}.xml": beans(f'    <bean id="b{i}" class="x.B"/>\n') for i in range(3)})
    s = survey(root, [APP], cfg=cfg(max_files=2))
    assert [f.why for f in s.files] == ["", "", "over-limit"]
    assert s.files[2].target.java_path == ""


@pytest.mark.parametrize("attrs", ['default-lazy-init="true"', 'default-autowire="byName"',
                                   'default-init-method="init"', 'default-destroy-method="close"',
                                   'default-merge="true"', 'default-autowire-candidates="*Dao"', 'profile="dev"'])
def test_file_reason_root_defaults(tmp_path, attrs):
    assert one(tmp_path, PLAIN, attrs)[1].why == "root-defaults"


def test_default_values_of_the_root_are_not_root_defaults(tmp_path):
    assert one(tmp_path, PLAIN, 'default-lazy-init="false" default-autowire="no"')[1].why == ""


def test_file_reason_not_checked_for_secrets(tmp_path, monkeypatch):
    import importlib
    sv = importlib.import_module("sbmig.beanjava.survey")
    monkeypatch.setattr(sv, "mask_file_text", lambda path, text: sv.WITHHELD)
    assert one(tmp_path, PLAIN)[1].why == "not-checked-for-secrets"


def test_file_reason_nothing_offered(tmp_path):
    assert one(tmp_path, "    <context:annotation-config/>\n")[1].why == "nothing-offered"


# ---- element reasons: one test per reason -------------------------------------------------------------------------

CASES = {
    "namespace-element": ('    <context:annotation-config/>\n', "context:annotation-config"),
    "no-name": ('    <bean class="com.example.shop.A"/>\n', "bean"),
    "nested-beans": ('    <beans profile="dev"><bean id="d" class="x.D"/></beans>\n', "beans"),
    "parent-child": ('    <bean id="k" parent="a"/>\n' + PLAIN, "k"),
    "factory-reference": ('    <bean id="f" class="x.F"><property name="factory" ref="&amp;seq"/></bean>\n', "f"),
    "namespace-inside": ('    <bean id="n" class="x.N"><property name="m"><context:x/></property></bean>\n', "n"),
    "method-injection": ('    <bean id="l" class="x.L"><lookup-method name="make" bean="a"/></bean>\n', "l"),
    "autowire": ('    <bean id="w" class="x.W" autowire="byType"/>\n', "w"),
    "masked-value": ('    <bean id="ds" class="x.Ds"><property name="password" value="s3cr3t-value"/></bean>\n',
                     "ds"),
    "alias-target-stays": ('    <alias name="elsewhere" alias="al"/>\n', "al"),
    "name-defined-twice": ('    <bean id="t" class="x.T"/>\n    <bean id="t2" name="t" class="x.T"/>\n', "t2"),
}


@pytest.mark.parametrize("reason", [r for r in STAY_REASONS if r != "kept-by-run"])
def test_every_stay_reason(tmp_path, reason):
    body, name = CASES[reason]
    _s, f = one(tmp_path, body)
    e = element(f, name)
    assert (e.offered, e.stay_why) == (False, reason)


def test_offered_kinds_bean_alias_util(tmp_path):
    _s, f = one(tmp_path, PLAIN + '    <alias name="a" alias="aa"/>\n'
                '    <util:list id="codes"><value>A</value></util:list>\n    <util:list><value>B</value></util:list>\n'
                '    <description>d</description>\n')
    assert [(e.tag, e.names, e.offered) for e in f.elements] == [
        ("bean", ("a",), True), ("alias", ("aa",), True), ("util:list", ("codes",), True),
        ("util:list", (), False)]
    assert element(f, "aa").target == "a"


def test_dtd_style_beans_without_namespace(tmp_path):
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<!DOCTYPE beans PUBLIC "-//SPRING//DTD BEAN//EN" "http://www.springframework.org/dtd/spring-beans.dtd">\n'
           '<beans>\n    <bean id="a" class="x.A"/>\n</beans>\n')
    root = project(tmp_path / "p", {"a.xml": xml})
    f = survey(root, [APP], cfg=cfg()).files[0]
    assert f.why == "" and f.elements[0].offered


def test_a_bean_used_as_parent_elsewhere_stays_as_parent_child(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans(PLAIN), "b.xml": beans('    <bean id="k" parent="a"/>\n')})
    s = survey(root, [APP], cfg=cfg())
    assert element(s.files[0], "a").stay_why == "parent-child"


def test_a_name_defined_in_another_file_and_the_alias_links(tmp_path):
    root = project(tmp_path / "p", {
        "a.xml": beans(PLAIN + '    <bean id="b" class="x.B"/>\n    <alias name="b" alias="bb"/>\n'),
        "b.xml": beans('    <bean id="a" class="x.A2"/>\n    <bean id="bb" class="x.B2"/>\n')})
    s = survey(root, [APP], cfg=cfg())
    fa = s.files[0]
    assert element(fa, "a").stay_why == "name-defined-twice"
    assert element(fa, "bb").stay_why == "name-defined-twice"
    # the alias collides, so its target goes with it
    assert element(fa, "b").stay_why == "name-defined-twice"


def test_factory_reference_in_every_spelling(tmp_path):
    spellings = ['<property name="x"><ref bean="&amp;s"/></property>',
                 '<property name="x"><idref bean="&amp;s"/></property>', 'p:x-ref="&amp;s"', 'c:x-ref="&amp;s"', 'depends-on="a,&amp;s"',
                 '<property name="x" value="&amp;s"/>', '<property name="x"><value>&amp;s</value></property>']
    body = ""
    for i, sp in enumerate(spellings):
        if sp.startswith("<"):
            body += f'    <bean id="f{i}" class="x.F">{sp}</bean>\n'
        else:
            body += f'    <bean id="f{i}" class="x.F" {sp}/>\n'
    _s, f = one(tmp_path, body)
    assert {e.stay_why for e in f.elements} == {"factory-reference"}


def test_placeholders_are_recorded_and_comments_ignored(tmp_path):
    _s, f = one(tmp_path, '    <bean id="a" class="x.A" p:url="${db.url:jdbc:h2:mem:${name}}">\n'
                '      <!-- ${not.this} -->\n      <property name="k" value="#{systemProperties[\'k\']}"/>\n'
                '    </bean>\n')
    assert element(f, "a").placeholders == ("${db.url:jdbc:h2:mem:${name}}", "#{systemProperties['k']}")


# ---- target class -------------------------------------------------------------------------------------------------

def test_target_names_and_collisions(tmp_path):
    root = project(tmp_path / "p", {
        "applicationContext-dao.xml": beans(PLAIN),
        "sub/applicationContext-dao.xml": beans('    <bean id="x" class="x.X"/>\n'),
        "web.xml": beans('    <bean id="webBeanConfig" class="x.W"/>\n'),
        "9lives.xml": beans('    <bean id="n" class="x.N"/>\n')},
        java={"src/main/java/com/example/shop/boot/applicationcontextdaobeanconfig2.java": "x"})
    s = survey(root, [APP], cfg=cfg())
    names = [f.target.class_name for f in s.files]
    assert names == ["ApplicationContextDaoBeanConfig", "ApplicationContextDaoBeanConfig3", "WebBeanConfig2",
                     "Xml9livesBeanConfig"]
    t = s.files[0].target
    assert t.package == PKG and t.java_path == "src/main/java/com/example/shop/boot/ApplicationContextDaoBeanConfig.java"


def test_decapitalize_follows_spring():
    assert decapitalize("WebBeanConfig") == "webBeanConfig"
    assert decapitalize("URLBeanConfig") == "URLBeanConfig"


# ---- signatures ---------------------------------------------------------------------------------------------------

def test_signatures_of_project_classes_only(tmp_path):
    src = ("package com.example.shop;\nimport java.util.List;\nimport static java.util.Objects.requireNonNull;\n"
           "public class A extends Base {\n  public A() {}\n  public A(String name, List<String> codes) {}\n"
           "  private A(int x) {}\n  public void setName(String name) {}\n  public static void setStatic(int x) {}\n"
           "  public String getName() { return null; }\n  public static class Inner {\n"
           "    public void setDepth(int depth) {}\n  }\n}\n")
    _s, f = one(tmp_path, '    <bean id="a" class="com.example.shop.A"><property name="i">'
                '<bean class="com.example.shop.A$Inner"/></property></bean>\n'
                '    <bean id="lib" class="org.example.lib.Lib"/>\n',
                java={"src/main/java/com/example/shop/A.java": src})
    sig = signatures_for(tmp_path / "p", f, source_dirs=["src/main/java"])
    assert sig.splitlines() == [
        "### src/main/java/com/example/shop/A.java", "package com.example.shop;", "import java.util.List;",
        "import static java.util.Objects.requireNonNull;", "extends: Base; implements: (none)", "public A()",
        "public A(String name, List<String> codes)", "public void setName(String name)", "",
        "### src/main/java/com/example/shop/A.java", "package com.example.shop;", "import java.util.List;",
        "import static java.util.Objects.requireNonNull;", "extends: (none); implements: (none)",
        "public Inner()  (no constructor declared)", "public void setDepth(int depth)"]


def test_signatures_never_raise(tmp_path):
    _s, f = one(tmp_path, PLAIN)
    assert signatures_for(tmp_path / "missing", f, source_dirs=["../x"]) == ""


def test_survey_never_raises(tmp_path):
    assert survey(tmp_path / "none", [APP, "../x.java", 5], cfg=None).files == []


# ---- pinned beans (kept-by-run) -------------------------------------------------------------------------------------

PINNED_XML = ('    <bean id="ds" name="dataSource,mainDs" class="x.Ds"/>\n'
              '    <bean id="other" class="x.O"/>\n'
              '    <alias name="other" alias="otherAlias"/>\n'
              '    <bean id="tm" class="x.Tm" autowire="byType"/>\n'
              '    <context:property-placeholder id="props" location="classpath:a.properties"/>\n')


def pinned_survey(tmp_path, pinned):
    root = project(tmp_path / "p", {"ctx.xml": beans(PINNED_XML)})
    return survey(root, [APP], cfg=cfg(), pinned=pinned).files[0]


@pytest.mark.parametrize("name,element_name", [("ds", "ds"), ("dataSource", "ds"), ("mainDs", "ds"),
                                               ("otherAlias", "other"), ("tm", "tm"), ("props", "context:property-placeholder")])
def test_a_pinned_name_in_every_form_keeps_the_element(tmp_path, name, element_name):
    f = pinned_survey(tmp_path, {xml_path("ctx.xml"): [name]})
    e = element(f, element_name)
    assert (e.offered, e.stay_why) == (False, "kept-by-run")


def test_an_alias_pinned_by_name_keeps_its_target_and_itself(tmp_path):
    f = pinned_survey(tmp_path, {xml_path("ctx.xml"): ["otherAlias"]})
    assert element(f, "other").stay_why == element(f, "otherAlias").stay_why == "kept-by-run"
    assert element(f, "ds").offered


def test_an_alias_of_a_pinned_bean_is_pinned_too(tmp_path):
    f = pinned_survey(tmp_path, {xml_path("ctx.xml"): ["other"]})
    assert element(f, "otherAlias").stay_why == "kept-by-run"


def test_pins_of_another_file_do_not_apply(tmp_path):
    f = pinned_survey(tmp_path, {xml_path("elsewhere.xml"): ["ds"], xml_path("ctx.xml"): "ds"})
    assert element(f, "ds").offered


def test_no_pinned_is_a_byte_identical_survey(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": beans(PINNED_XML)})
    base = survey(root, [APP], cfg=cfg())
    assert survey(root, [APP], cfg=cfg(), pinned=None) == base
    assert survey(root, [APP], cfg=cfg(), pinned={}) == base
    assert survey(root, [APP], cfg=cfg(), pinned={xml_path("ctx.xml"): []}) == base


# ---- review of 2026-12-10: aliases and comments -------------------------------------------------------------------

def test_an_alias_is_offered_only_with_its_target_offered_in_the_same_file(tmp_path):
    root = project(tmp_path / "p", {
        "ctx.xml": beans('    <bean id="proto" class="x.P" scope="prototype"/>\n    <alias name="proto" alias="p2"/>\n'
                         '    <bean id="ds" class="x.D"><property name="password" value="Zq7pw"/></bean>\n'
                         '    <alias name="ds" alias="dataSource2"/>\n'),
        "other.xml": beans('    <alias name="proto" alias="p3"/>\n')})
    s = survey(root, [APP], cfg=cfg())
    ctx, other = s.files
    assert element(ctx, "p2").offered
    assert (element(ctx, "ds").stay_why, element(ctx, "dataSource2").stay_why) == ("masked-value",
                                                                                   "alias-target-stays")
    assert element(other, "p3").stay_why == "alias-target-stays"


def test_no_comment_text_reaches_the_model_text(tmp_path):
    _s, f = one(tmp_path, '    <!-- old password=Zq7SECRET5xv -->\n    <bean id="a" class="x.A">\n'
                '      <!-- note: Zq7SECRET6xv -->\n    </bean>\n')
    assert "Zq7SECRET" not in f.masked and f.masked.count("<!---->") == 2
    assert element(f, "a").offered


def test_lifecycle_attributes_are_recorded(tmp_path):
    _s, f = one(tmp_path, '    <bean id="a" class="x.A" scope="prototype" lazy-init="true" depends-on="b,c" '
                'init-method="init" destroy-method="stop" primary="true"/>\n')
    assert dict(element(f, "a").attrs) == {"scope": "prototype", "lazy-init": "true", "primary": "true",
                                           "depends-on": "b,c", "init-method": "init", "destroy-method": "stop"}


# ---- shutdown facts and factory methods (real-model run of 2026-12-10) ------------------------------------------

CLOSE_SRC = {
    "src/main/java/com/example/shop/Cache.java": "package com.example.shop;\npublic class Cache extends Base "
    "implements java.io.Serializable, AutoCloseable {\n  public void close() {}\n}\n",
    "src/main/java/com/example/shop/Pool.java": "package com.example.shop;\npublic class Pool {\n"
    "  public void shutdown() {}\n  public static Pool of(int size, String name) { return null; }\n}\n",
    "src/main/java/com/example/shop/Clocks.java": "package com.example.shop;\npublic class Clocks {\n"
    "  public java.time.Clock create(String zone) throws Exception { return null; }\n}\n",
}


def test_shutdown_facts_and_factory_method_signatures(tmp_path):
    _s, f = one(tmp_path, '    <bean id="cache" class="com.example.shop.Cache"/>\n'
                '    <bean id="pool" class="com.example.shop.Pool" factory-method="of">\n'
                '      <constructor-arg value="5"/><constructor-arg value="p"/></bean>\n'
                '    <bean id="clocks" class="com.example.shop.Clocks"/>\n'
                '    <bean id="seoul" factory-bean="clocks" factory-method="create"><constructor-arg value="Asia/Seoul"/>'
                "</bean>\n", java=CLOSE_SRC)
    assert element(f, "cache").closeable and not element(f, "pool").closeable
    sig = signatures_for(tmp_path / "p", f, source_dirs=[])
    assert "extends: Base; implements: java.io.Serializable, AutoCloseable" in sig
    assert "declares public close()" in sig and "declares public shutdown()" in sig
    assert "public static Pool of(int size, String name)  (factory method)" in sig
    assert "public java.time.Clock create(String zone)  (factory method)" in sig


def test_produced_type_facts_and_factory_methods_of_inner_beans(tmp_path):
    java = {
        "src/main/java/com/example/shop/Clocks.java": "package com.example.shop;\nimport com.example.shop.time."
        "ZoneClock;\npublic class Clocks {\n  public ZoneClock create(String zone) { return null; }\n}\n",
        "src/main/java/com/example/shop/time/ZoneClock.java": "package com.example.shop.time;\npublic class ZoneClock "
        "implements AutoCloseable {\n  public void close() {}\n}\n",
        "src/main/java/com/example/shop/Limits.java": "package com.example.shop;\npublic final class Limits {\n"
        "  private Limits() {}\n  public static Limits of(int max, String key) { return null; }\n}\n",
        "src/main/java/com/example/shop/Greeter.java": "package com.example.shop;\npublic class Greeter {\n"
        "  public void setLimits(Limits limits) {}\n}\n",
    }
    _s, f = one(tmp_path, '    <bean id="clocks" class="com.example.shop.Clocks"/>\n'
                '    <bean id="seoul" factory-bean="clocks" factory-method="create"><constructor-arg value="Asia/Seoul"/>'
                "</bean>\n"
                '    <bean id="greeter" class="com.example.shop.Greeter"><property name="limits">'
                '<bean class="com.example.shop.Limits" factory-method="of"><constructor-arg value="5"/>'
                '<constructor-arg value="req"/></bean></property></bean>\n', java=java)
    sig = signatures_for(tmp_path / "p", f, source_dirs=[])
    assert "public ZoneClock create(String zone)  (factory method)" in sig
    assert "### src/main/java/com/example/shop/time/ZoneClock.java" in sig
    assert "extends: (none); implements: AutoCloseable" in sig
    assert "public static Limits of(int max, String key)  (factory method)" in sig
    assert "(no public constructor or setter)" not in sig


def test_the_shutdown_rule_never_keeps_a_bean_for_unknown_facts():
    from sbmig.beanjava.prompt import system_prompt
    text = system_prompt()
    assert "Never keep a bean in the XML for this reason alone." in text
    assert "keep the bean with\n   `<keep-xml>`" not in text
