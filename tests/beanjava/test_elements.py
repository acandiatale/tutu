"""Namespace elements and aliases that move to Java by rule (contract v2.1z-fj): the set, each refusal, both class
shapes, the deleted file and its `@ImportResource` literal."""
from __future__ import annotations

import pytest

from sbmig.beanjava import Answer, check_answer, counts, plan_edits, survey
from sbmig.beanjava.elements import insert_lines, is_public_class
from sbmig.beanjava.prompt import build_messages
from tests.beanjava._project import APP, PKG, app_text, beans, cfg, project, xml_path
from tests.beanjava.test_plan import edits, java_for, ok

AOP = 'xmlns:aop="http://www.springframework.org/schema/aop"'
P = "org.springframework.context.annotation."
JAVA = "src/main/java/com/example/shop"
SOURCES = {
    f"{JAVA}/Marker.java": "package com.example.shop;\n@Target({A.B})\npublic @interface Marker {}\n",
    f"{JAVA}/Hidden.java": "package com.example.shop;\n/** public */ class Hidden {}\n",
    f"{JAVA}/Outer.java": "package com.example.shop;\npublic class Outer {\n    public static class In {}\n"
                          "    static class Closed {}\n}\n",
    f"{JAVA}/Moved.java": "package com.example.other;\npublic class Moved {}\n",
}


def one(tmp_path, element: str, more: str = "", root_attrs: str = AOP):
    root = project(tmp_path / "p", {"ctx.xml": beans(f"    {element}\n{more}", root_attrs)}, java=SOURCES)
    s = survey(root, [APP], cfg=cfg())
    return s, s.files[0]


def lines_of(tmp_path, element: str) -> list[str] | None:
    """The annotation lines of the class sbmig writes for a file with this one element; None when it stays."""
    s, f = one(tmp_path, element)
    plan = plan_edits(s, {})
    if not f.by_rule:
        assert plan.edits == [] and f.elements[0].stay_why and not f.target.java_path
        return None
    text = edits(plan)[f.target.java_path][1].decode()
    head, body = text.split("*/\n", 1)
    assert head.startswith(f"package {PKG};\n") and "{@code ctx.xml}" in head
    lines = body.split("\n")
    at = lines.index("@Configuration")
    assert lines[at + 1:] == ["public class CtxBeanConfig {", "}", ""]
    return lines[:at]


# ---- the set ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("attrs,want", [
    ('base-package="com.example.shop"', 'basePackages = "com.example.shop"'),
    ('base-package=" a.b, c.d;e.*&#10;f "', 'basePackages = {"a.b", "c.d", "e.*", "f"}'),
    ('base-package="a" use-default-filters="false"', 'basePackages = "a", useDefaultFilters = false'),
    ('base-package="a" use-default-filters="true" annotation-config="false" scoped-proxy="no"', 'basePackages = "a"'),
    ('base-package="a" resource-pattern="**/*Dao.class"', 'basePackages = "a", resourcePattern = "**/*Dao.class"'),
    ('base-package="a" scoped-proxy="interfaces"', f'basePackages = "a", scopedProxy = {P}ScopedProxyMode.INTERFACES'),
    ('base-package="a" scoped-proxy="targetClass"',
     f'basePackages = "a", scopedProxy = {P}ScopedProxyMode.TARGET_CLASS'),
    ('base-package="a" name-generator="com.example.shop.Outer$In" scope-resolver="com.example.shop.Outer"',
     'basePackages = "a", nameGenerator = com.example.shop.Outer.In.class, scopeResolver = com.example.shop.Outer.class'),
])
def test_component_scan_attributes(tmp_path, attrs, want):
    assert lines_of(tmp_path, f"<context:component-scan {attrs}/>") == [f"@{P}ComponentScan({want})"]


@pytest.mark.parametrize("kind,expr,want", [
    ("annotation", "org.springframework.stereotype.Controller",
     "ANNOTATION, classes = org.springframework.stereotype.Controller.class"),
    ("annotation", "org.springframework.web.bind.annotation.RestController",
     "ANNOTATION, classes = org.springframework.web.bind.annotation.RestController.class"),
    ("annotation", "com.example.shop.Marker", "ANNOTATION, classes = com.example.shop.Marker.class"),
    ("assignable", "com.example.shop.Outer$In", "ASSIGNABLE_TYPE, classes = com.example.shop.Outer.In.class"),
    ("custom", "com.example.shop.Outer", "CUSTOM, classes = com.example.shop.Outer.class"),
    ("regex", r"com\.example\..*&quot;Dao", r'REGEX, pattern = "com\\.example\\..*\"Dao"'),
    ("aspectj", "com.example..*Service+", 'ASPECTJ, pattern = "com.example..*Service+"'),
])
def test_component_scan_filters(tmp_path, kind, expr, want):
    f = f'<context:%s type="{kind}" expression="{expr}"/>'
    got = lines_of(tmp_path, '<context:component-scan base-package="a">' + f % "include-filter" + f % "exclude-filter"
                   + f % "exclude-filter" + "</context:component-scan>")
    w = f"@{P}ComponentScan.Filter(type = {P}FilterType.{want})"
    assert got == [f'@{P}ComponentScan(basePackages = "a", includeFilters = {w}, excludeFilters = {{{w}, {w}}})']


@pytest.mark.parametrize("element,line", [
    ("<aop:aspectj-autoproxy/>", ""),
    ('<aop:aspectj-autoproxy proxy-target-class="false"/>', ""),
    ('<aop:aspectj-autoproxy expose-proxy="true" proxy-target-class="true"/>',
     "(proxyTargetClass = true, exposeProxy = true)"),
])
def test_aspectj_autoproxy(tmp_path, element, line):
    assert lines_of(tmp_path, element) == [f"@{P}EnableAspectJAutoProxy{line}"]


def test_two_autoproxy_elements_become_the_one_annotation_java_allows(tmp_path):
    assert lines_of(tmp_path, '<aop:aspectj-autoproxy expose-proxy="true"/><aop:aspectj-autoproxy '
                              'proxy-target-class="true"/>') == \
        [f"@{P}EnableAspectJAutoProxy(proxyTargetClass = true, exposeProxy = true)"]


SCAN = '<context:component-scan base-package="a"{}>{}</context:component-scan>'
FILTER = '<context:include-filter type="{}" expression="{}"/>'


@pytest.mark.parametrize("element", [
    '<context:component-scan base-package="${pkg}"/>',
    '<context:component-scan base-package="#{pkg}"/>',
    '<context:component-scan base-package=" , "/>',
    "<context:component-scan/>",
    SCAN.format(' use-default-filters="${x}"', ""),
    SCAN.format(' resource-pattern="${x}"', ""),
    SCAN.format(' resource-pattern=""', ""),
    SCAN.format(' scoped-proxy="other"', ""),
    SCAN.format(' scoped-proxy="no" scope-resolver="com.example.shop.Outer"', ""),
    SCAN.format(' name-generator="com.example.shop.Missing"', ""),
    SCAN.format(' name-generator="com.example.shop.Hidden"', ""),
    SCAN.format(' brand-new="x"', ""),
    SCAN.format(' p:x="x"', ""),
    SCAN.format("", '<context:other/>'),
    SCAN.format("", '<bean class="x.A"/>'),
    SCAN.format("", FILTER.format("annotation", "org.other.lib.Marker")),
    SCAN.format("", FILTER.format("annotation", "com.example.shop.Outer$Closed")),
    SCAN.format("", FILTER.format("annotation", "com.example.shop.Moved")),
    SCAN.format("", FILTER.format("annotation", "org.springframework.stereotype.Controller ")),
    SCAN.format("", FILTER.format("regex", "${x}")),
    SCAN.format("", FILTER.format("regex", "")),
    SCAN.format("", FILTER.format("other", "x")),
    SCAN.format("", '<context:include-filter type="regex"/>'),
    SCAN.format("", '<context:include-filter type="regex" expression="x"><context:y/></context:include-filter>'),
    '<context:annotation-config x="1"/>',
    "<context:annotation-config><context:x/></context:annotation-config>",
    '<aop:aspectj-autoproxy proxy-target-class="${x}"/>',
    '<aop:aspectj-autoproxy order="1"/>',
    '<aop:aspectj-autoproxy><aop:include name="x"/></aop:aspectj-autoproxy>',
    "<tx:annotation-driven/>",
    '<context:property-placeholder location="classpath:a.properties"/>',
    '<beans><context:component-scan base-package="a"/></beans>',
    '<alias name="${ds}" alias="b"/>',
    '<alias name="ds" alias="#{b}"/>',
    '<alias name="ds " alias="b"/>',
    '<alias name="ds" alias="b" x="1"/>',
    '<alias name="ds" alias="b"><description/></alias>',
])
def test_anything_else_stays_in_the_xml(tmp_path, element):
    assert lines_of(tmp_path, element) is None


def test_the_class_test_reads_declarations_not_comments():
    text = SOURCES[f"{JAVA}/Outer.java"]
    assert is_public_class(text, "com.example.shop.Outer") and is_public_class(text, "com.example.shop.Outer$In")
    assert not is_public_class(text, "com.example.shop.Outer$Closed")
    assert not is_public_class(SOURCES[f"{JAVA}/Hidden.java"], "com.example.shop.Hidden")
    assert not is_public_class("package a; // public class B {}\nclass B {}", "a.B")


# ---- the alias ----------------------------------------------------------------------------------------------------

ALIASES = f"""package {PKG};

import org.springframework.beans.factory.support.BeanDefinitionRegistry;
import org.springframework.context.annotation.ImportBeanDefinitionRegistrar;
import org.springframework.core.type.AnnotationMetadata;

/** Registers the aliases the Spring XML file {{@code ctx.xml}} declared. */
class CtxBeanConfigAliases implements ImportBeanDefinitionRegistrar {{

    @Override
    public void registerBeanDefinitions(AnnotationMetadata metadata, BeanDefinitionRegistry registry) {{
        registry.registerAlias("dataSource", "shopDataSource");
        registry.registerAlias("dataSource", "\\ud55c\\"x");
    }}
}}
"""


def test_aliases_of_a_bean_elsewhere_go_to_a_registrar_and_the_file_goes(tmp_path):
    s, f = one(tmp_path, '<alias name="dataSource" alias="shopDataSource"/>',
               '    <alias name="dataSource" alias="\ud55c&quot;x"/>\n')
    assert [(e.offered, e.stay_why) for e in f.elements] == [(False, "alias-target-stays")] * 2
    plan = plan_edits(s, {})
    e = edits(plan)
    alias_path = f.target.folder + "/CtxBeanConfigAliases.java"
    assert e[alias_path][1].decode() == ALIASES
    main = e[f.target.java_path][1].decode()
    assert f"@{P}Import(CtxBeanConfigAliases.class)\n@Configuration\npublic class CtxBeanConfig {{" in main
    assert main.count("Import(") == 1
    assert e[f.path] == ("delete", b"") and e[APP][1].decode() == app_text([])
    assert plan.owner == {f.target.java_path: f.path, alias_path: f.path}
    row = plan.rows[0]
    assert (row["state"], row["why"], row["xml_state"]) == ("moved", "", "deleted")
    assert (row["beans_java"], row["beans_xml"], row["by_rule"]) == ([], [], ["alias", "alias"])
    assert row["java"] == [f.target.java_path, alias_path]
    c = counts(plan.rows)
    assert (c["elements_rule"], c["beans_java"], c["java_files"], c["xml_deleted"]) == (2, 0, 2, 1)


@pytest.mark.parametrize("target", [
    '<bean id="t" name="ds" class="x.A" parent="base"/>',                    # a staying bean, by its second name
    '<context:mbean-server id="ds"/>',                                       # a name only a namespace element gives
    '<beans><bean id="ds" class="x.A"/></beans>',
])
def test_an_alias_of_a_staying_element_of_the_same_file_stays(tmp_path, target):
    s, f = one(tmp_path, '<alias name="ds" alias="b"/>', f"    {target}\n")
    assert not f.by_rule and plan_edits(s, {}).edits == []


def test_a_pinned_alias_and_a_name_defined_twice_stay(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans('    <alias name="ds" alias="b"/>\n'),
                                    "b.xml": beans('    <alias name="x" alias="c"/>\n'),
                                    "c.xml": beans('    <bean id="c" class="x.C" parent="y"/>\n')})
    s = survey(root, [APP], cfg=cfg(), pinned={xml_path("a.xml"): {"b"}})
    assert [f.elements[0].stay_why for f in s.files][:2] == ["kept-by-run", "name-defined-twice"]
    assert not any(f.by_rule for f in s.files)


def test_an_alias_of_a_bean_in_another_file_moves(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans('    <alias name="c" alias="b"/>\n'),
                                    "c.xml": beans('    <bean id="c" class="x.C"/>\n')})
    s = survey(root, [APP], cfg=cfg())
    plan = plan_edits(s, {})
    assert [r["state"] for r in plan.rows] == ["moved", "unchanged"] and edits(plan)[xml_path("a.xml")][0] == "delete"


# ---- where the Java goes ------------------------------------------------------------------------------------------

BODY = ('    <bean id="a" class="x.A"/>\n    <!-- the scan -->\n    <context:component-scan base-package="com.example"/>\n'
        '    <context:annotation-config/>\n    <alias name="ds" alias="b"/>\n')


def test_the_lines_go_above_the_configuration_line_of_an_accepted_answer(tmp_path):
    s, f = one(tmp_path, "<!-- x -->", BODY)
    ans = ok(f)
    assert check_answer(s, f, Answer(status="ok", files={f.target.java_path: java_for(f).replace("Object", "A")})) == []
    plan = plan_edits(s, {f.path: ans})
    text = edits(plan)[f.target.java_path][1].decode()
    added = [f'@{P}ComponentScan(basePackages = "com.example")', f"@{P}Import(CtxBeanConfigAliases.class)"]
    lines = text.split("\n")
    at = lines.index("@Configuration")
    assert lines[at - 2:at] == added
    assert "\n".join(lines[:at - 2] + lines[at:]) == ans.files[f.target.java_path]
    assert plan.inserted == {f.target.java_path: (at - 2, 2)}
    assert plan.rule_only == {f.aliases_path}
    row = plan.rows[0]
    assert row["beans_java"] == ["a"] and row["by_rule"] == ["context:component-scan", "context:annotation-config", "alias"]
    assert edits(plan)[f.path][0] == "delete"


@pytest.mark.parametrize("change", [
    lambda t: t.replace("@Configuration\n", "  @Configuration\n"),
    lambda t: t.replace("@Configuration\n", "/*\n@Configuration\n*/ @Configuration\n"),
    lambda t: t.replace("import org.springframework.context.annotation.Bean;",
                        "/*\n@Configuration\n*/\nimport org.springframework.context.annotation.Bean;"),
])
def test_without_the_one_line_the_rule_elements_stay_and_the_answer_is_applied(tmp_path, change):
    s, f = one(tmp_path, "<!-- x -->", BODY)
    text = change(ok(f).files[f.target.java_path])
    plan = plan_edits(s, {f.path: Answer(status="ok", files={f.target.java_path: text})})
    e = edits(plan)
    assert set(e) == {f.target.java_path, f.path} and e[f.target.java_path][1].decode() == text
    assert plan.rows[0]["by_rule"] == [] and plan.rows[0]["beans_java"] == ["a"]
    assert [b["name"] for b in plan.rows[0]["beans_xml"]] == ["context:component-scan", "context:annotation-config", "b"]


def test_a_configuration_line_with_arguments_is_an_anchor():
    text = "package a;\n@Configuration(proxyBeanMethods = false)\npublic class X {\n}\n"
    assert insert_lines(text, "X", ["@Y"]) == (text.replace("@Conf", "@Y\n@Conf"), 1)


def test_a_file_whose_answer_keeps_everything_still_moves_its_rule_elements(tmp_path):
    s, f = one(tmp_path, "<!-- x -->", BODY)
    plan = plan_edits(s, {f.path: Answer(status="ok", kept=("a",))})
    row = plan.rows[0]
    assert (row["state"], row["xml_state"], row["beans_xml"]) == ("moved", "reduced",
                                                                  [{"name": "a", "why": "model-kept"}])
    left = edits(plan)[f.path][1].decode()
    assert '<bean id="a"' in left and "component-scan" not in left and "the scan" not in left and "<alias" not in left


def test_leave_keeps_a_file_byte_for_byte_and_the_others_move(tmp_path):
    scan = beans('    <context:component-scan base-package="a"/>\n')
    s = survey(project(tmp_path / "p", {"a.xml": scan, "b.xml": scan}), [APP], cfg=cfg())
    plan = plan_edits(s, {}, leave={xml_path("a.xml")})
    assert [r["state"] for r in plan.rows] == ["unchanged", "moved"] and xml_path("a.xml") not in edits(plan)
    assert plan_edits(s, {}, leave={f.path for f in s.files}).edits == []


def test_annotation_config_alone_needs_no_class(tmp_path):
    s, f = one(tmp_path, "<context:annotation-config/>")
    plan = plan_edits(s, {})
    assert set(edits(plan)) == {f.path, APP} and edits(plan)[f.path][0] == "delete"
    assert plan.rows[0]["java"] == [] and plan.rows[0]["by_rule"] == ["context:annotation-config"]


@pytest.mark.parametrize("attrs", ['default-lazy-init="true"', 'profile="dev"'])
def test_a_file_with_file_wide_defaults_is_untouched(tmp_path, attrs):
    s, f = one(tmp_path, '<context:component-scan base-package="a"/>', root_attrs=attrs)
    assert f.why == "root-defaults" and not f.by_rule and plan_edits(s, {}).edits == []


def test_files_over_the_limit_are_untouched(tmp_path):
    body = beans('    <bean id="{}" class="x.A"/>\n    <context:component-scan base-package="a"/>\n')
    root = project(tmp_path / "p", {"a.xml": body.format("a"), "b.xml": body.format("b")})
    s = survey(root, [APP], cfg=cfg(max_files=1))
    assert [f.why for f in s.files] == ["", "over-limit"] and [len(f.by_rule) for f in s.files] == [1, 0]


def test_a_taken_aliases_name_gets_a_number_and_a_helper_may_not_use_it(tmp_path):
    taken = "src/main/java/com/example/shop/boot/CtxBeanConfigAliases.java"
    root = project(tmp_path / "p", {"ctx.xml": beans('    <alias name="t" alias="a"/>\n    <bean id="b" class="x.B"/>\n')},
                   java={taken: "class X {}\n"})
    s = survey(root, [APP], cfg=cfg())
    f = s.files[0]
    assert f.aliases_class == "CtxBeanConfigAliases2"
    helper = f"package {PKG};\nclass CtxBeanConfigAliases2 {{}}\n"
    ans = Answer(status="ok", files={**ok(f).files, f.aliases_path: helper})
    assert "path-taken" in [n for x in check_answer(s, f, ans) for n in x.names]
    plan = plan_edits(s, {f.path: ans})                      # the backstop: the helper is never overwritten
    assert edits(plan)[f.aliases_path][1].decode() == helper and plan.rows[0]["by_rule"] == []


def test_the_model_sees_the_elements_as_before(tmp_path):
    _s, f = one(tmp_path, "<!-- x -->", BODY)
    text = "\n".join(m["content"] for m in build_messages(f, ""))
    assert "stays (namespace-element)" in text and "stays (alias-target-stays)" in text and "Aliases" not in text


def test_a_class_whose_folder_is_unknown_moves_nothing(tmp_path):
    root = project(tmp_path / "p", {"ctx.xml": beans('    <alias name="t" alias="a"/>\n')})
    app = root / APP
    app.write_text(app.read_text().replace("package com.example.shop;", "package com.example.elsewhere;"))
    s = survey(root, [APP], cfg=cfg())
    assert not s.apps[APP].placed and s.files[0].by_rule == [] and s.files[0].target.java_path == ""
