"""skeleton: application class names and source, the registrations class, application.properties merging."""
from __future__ import annotations

import pytest

from sbmig.analyze.webxml import parse_web_xml
from sbmig.fwupgrade.model import Prop, WebPlan
from sbmig.fwupgrade.rules import load_rules
from sbmig.fwupgrade.skeleton import (
    application_names,
    application_source,
    conflicting_keys,
    defined_keys,
    legal_package,
    merge_properties,
    no_datasource_props,
    registrations_source,
    root_package,
)
from sbmig.fwupgrade.webplan import plan_web


@pytest.fixture(scope="module")
def rules():
    return load_rules("Example")


# ---- names ---------------------------------------------------------------------------------------------


def test_application_names_default(rules):
    assert application_names("com.example.shop", "shop-web", {"com.example.shop.web"}, rules) == \
        ("com.example.shop.boot", "ShopWebApplication")


def test_application_names_avoid_project_packages(rules):
    taken = {"com.example.shop.boot", "com.example.shop.boot2.util"}
    assert application_names("com.example.shop", "shop", taken, rules)[0] == "com.example.shop.boot3"


def test_application_names_illegal_group_and_artifact(rules):
    assert application_names("com.my-co.123app", "9lives", set(), rules) == ("com.my_co._123app.boot",
                                                                            "App9livesApplication")
    assert application_names("", "", set(), rules) == ("app.boot", "AppApplication")
    assert application_names("int.class", "x", set(), rules)[0] == "int_.class_.boot"


@pytest.mark.parametrize("packages,want", [
    ((), "com.example.shop"),                                                       # no packages
    (("",), "com.example.shop"),                                                    # default-package classes only
    (("com.example.shop",), "com.example.shop"),
    (("com.example.shop.web", "com.example.shop.dao", ""), "com.example.shop"),     # the group id covers them
    (("com.example.shop.web",), "com.example.shop"),
    (("com.example.shop.web", "com.example.shopping.dao"), "com.example"),          # a segment, not a text prefix
    (("org.sample.trade.web", "org.sample.trade.dao.impl"), "org.sample.trade"),
    (("org.sample.trade", "org.sample.trade.dao"), "org.sample.trade"),
    (("org.sample.trade.web",), "org.sample.trade.web"),
    (("com.example.shop.web", "com.other.util"), "com.example.shop"),               # one common segment
    (("com.example.shop.web", "legacy"), "com.example.shop"),                       # none
    (("org.my-folder.a", "org.my-folder.b"), "com.example.shop"),                   # a folder name, no Java name
])
def test_root_package(packages, want):
    assert root_package("com.example.shop", packages) == want


def test_root_package_of_a_group_id_that_is_no_package():
    assert root_package("com.my-co.shop", {"com.my_co.shop.web"}) == "com.my_co.shop"
    assert root_package("", set()) == "app"


@pytest.mark.parametrize("gid,pkg", [("..a..b..", "a.b"), ("-.-", "app"), ("a b.c", "a_b.c")])
def test_legal_package(gid, pkg):
    assert legal_package(gid) == pkg


# ---- application class -----------------------------------------------------------------------------------


def test_application_source_war_with_imports():
    text = application_source("com.example.shop", "ShopApplication",
                              ["classpath:applicationContext.xml", "classpath:action-servlet.xml",
                               "classpath:applicationContext.xml"], war=True, scan_package="com.example.shop.boot")
    assert text.startswith("package com.example.shop;\n")
    assert '\n@SpringBootApplication(scanBasePackages = "com.example.shop.boot")\n' in text
    assert "extends SpringBootServletInitializer" in text
    assert text.count('"classpath:applicationContext.xml"') == 1
    assert text.index("applicationContext.xml") < text.index("action-servlet.xml")
    imports = [line for line in text.splitlines() if line.startswith("import ")]
    assert all(line.startswith(("import org.springframework.", "import java.")) for line in imports)
    assert "\t" not in text and text.endswith("}\n")


def test_application_source_jar_without_imports():
    text = application_source("a", "AApplication", [], war=False, scan_package="a.boot")
    assert "ImportResource" not in text and "SpringBootServletInitializer" not in text
    assert "SpringApplication.run(AApplication.class, args);" in text


def test_application_source_escapes_locations():
    text = application_source("a", "AApplication", ['classpath:a"b\\c.xml'], war=False, scan_package="a.boot")
    assert '"classpath:a\\"b\\\\c.xml"' in text


def test_the_javadoc_of_the_application_class_says_where_it_sits_and_what_it_scans():
    with_imports = application_source("a.b", "AApplication", ["classpath:x.xml"], war=True, scan_package="a.b.boot")
    without = application_source("a.b", "AApplication", [], war=True, scan_package="a.b.boot")
    for text in (with_imports, without):
        assert "This package holds no class of the project" not in text
        assert " * This class sits in the root package of the project." in text
        assert "{@code scanBasePackages} keeps component scanning to the" in text
    line = (" * The beans of the project are the XML files the classic web application loaded, imported below in their "
            "order.\n")
    assert line in with_imports and line not in without


def test_application_source_refuses_a_bad_scanned_package():
    with pytest.raises(ValueError):
        application_source("a.b", "X", [], war=False, scan_package='a"b')


@pytest.mark.parametrize("pkg,cls", [("a.b", "1X"), ("a.class", "X"), ("", "X"), ("a;b", "X")])
def test_application_source_refuses_bad_names(pkg, cls):
    with pytest.raises(ValueError):
        application_source(pkg, cls, [], war=False, scan_package="a.boot")


def test_same_input_same_bytes():
    a = application_source("a", "AApplication", ["classpath:x.xml"], war=True, scan_package="a.boot")
    assert a == application_source("a", "AApplication", ["classpath:x.xml"], war=True, scan_package="a.boot")


# ---- registrations class --------------------------------------------------------------------------------


def _plan(rules, body: str) -> WebPlan:
    xml = f'<web-app xmlns="https://jakarta.ee/xml/ns/jakartaee" version="6.0">{body}</web-app>'
    return plan_web(parse_web_xml(xml, "src/main/webapp/WEB-INF/web.xml"), [], rules, lookup=lambda f: None,
                    taken_ids=set())


def test_registrations_source_none_and_empty(rules):
    assert registrations_source("a.boot", None) == ""
    assert registrations_source("a.boot", WebPlan()) == ""
    assert registrations_source("a.boot", _plan(rules, "<session-config><session-timeout>5</session-timeout>"
                                                       "</session-config>")) == ""


def test_registrations_source_renders_beans_without_a_date(rules):
    plan = _plan(rules, "<filter><filter-name>z</filter-name><filter-class>com.example.shop.Z</filter-class></filter>"
                        "<filter-mapping><filter-name>z</filter-name><url-pattern>/*</url-pattern></filter-mapping>"
                        "<listener><listener-class>com.example.shop.L</listener-class></listener>")
    text = registrations_source("com.example.shop.boot", plan)
    assert text.startswith("package com.example.shop.boot;")
    assert "public class WebXmlRegistrations" in text
    assert "new com.example.shop.Z()" in text and "new com.example.shop.L()" in text
    assert "Registrations generated by sbmig for the framework upgrade" in text
    assert "\x00" not in text
    assert "@ServletComponentScan} on the Application still registers" not in text
    assert text == registrations_source("com.example.shop.boot", plan.registrations)


# ---- application.properties ------------------------------------------------------------------------------


def test_merge_new_file_groups_comments():
    out = merge_properties(None, [Prop("a.b", "1", "첫 묶음"), Prop("a.c", "2", "첫 묶음"), Prop("d", "x", "둘째"),
                                  Prop("a.b", "9", "첫 묶음")])
    assert out.decode("utf-8") == "# 첫 묶음\na.b=1\na.c=2\n\n# 둘째\nd=x\n"


def test_merge_keeps_existing_bytes_and_skips_defined_keys():
    old = (b"# header\r\nserver.port = 8081\r\nspring.mvc.view.prefix:/x/\r\n  my\\ key=1\r\n"
           b"multi=a,\\\r\n    b\r\nesc\\u0041=1\r\n! bang comment\r\nk\\=v=2")
    props = [Prop("server.port", "0"), Prop("spring.mvc.view.prefix", "/y/"), Prop("my key", "2"),
             Prop("escA", "3"), Prop("k=v", "4"), Prop("multi", "5"), Prop("new.key", "ok", "새 값")]
    out = merge_properties(old, props)
    assert out.startswith(old)
    tail = out[len(old):].decode("utf-8")
    assert tail == "\r\n\r\n# 새 값\r\nnew.key=ok\r\n"


def test_merge_nothing_new_returns_input():
    old = b"a=1\n"
    assert merge_properties(old, [Prop("a", "2")]) is old


def test_merge_after_a_dangling_continuation():
    old = b"a=1\\"
    out = merge_properties(old, [Prop("b", "2")])
    assert defined_keys(out) == {"a", "b"}


def test_merge_escapes_keys_and_values():
    out = merge_properties(None, [Prop("a b:c", " leadé\n")])
    assert out == b"a\\ b\\:c=\\ lead\\u00e9\\n\n"
    assert defined_keys(out) == {"a b:c"}


@pytest.mark.parametrize("value", ["C:\\dir\\", " lead", "#hash", "!bang", "a=b:c", "\u00e9t\u00e9", "x\\u0041", ""])
def test_values_round_trip_through_the_reader(value):
    from sbmig.fwupgrade.skeleton import _entries
    out = merge_properties(None, [Prop("k", value), Prop("#k y=", value)])
    assert _entries(out) == {"k": value, "#k y=": value}


def test_conflicting_keys():
    old = b"a = 1\nb\\ c:two\nesc=C\\\\x\nsame=\\ x\n"
    props = [Prop("a", "1"), Prop("b c", "three"), Prop("esc", "C\\x"), Prop("same", " x"), Prop("new", "n"),
             Prop("b c", "four")]
    assert conflicting_keys(old, props) == ["b c"]
    assert conflicting_keys(None, props) == []
    assert conflicting_keys(b"spring.autoconfigure.exclude=x.Y\n",
                            [Prop("spring.autoconfigure.exclude", "a.B")]) == ["spring.autoconfigure.exclude"]
    # merge keeps the existing line
    assert merge_properties(old, props).startswith(old)


def test_defined_keys_handles_separators_and_comments():
    data = b"#x=1\n  !y=2\na\tb\nc:d\ne\n\\#f=1\n"
    assert defined_keys(data) == {"a", "c", "e", "#f"}


def test_no_datasource_props_uses_boot_41_names(rules):
    [p] = no_datasource_props(rules)
    assert p.key == "spring.autoconfigure.exclude"
    assert p.value == ("org.springframework.boot.jdbc.autoconfigure.DataSourceAutoConfiguration,"
                       "org.springframework.boot.jdbc.autoconfigure.DataSourceTransactionManagerAutoConfiguration")


def test_no_datasource_props_empty_rule():
    r = load_rules("Example", {"boot": {"no_datasource_excludes": []}})
    # an overlay list is merged into the base list, so the rule cannot be emptied that way; a fake does it
    class R:
        def strs(self, path):
            return []
    assert no_datasource_props(R()) == []
    assert no_datasource_props(r)
