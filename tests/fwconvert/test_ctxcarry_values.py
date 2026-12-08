"""carry_context: a class named by a value, and a bean that only a left class registered (docs/INTERFACES.md
"v2.1z-do", Part 3, the two bullets after "Cascade"). Also the bean names a left class registers
(``owncarry.bean_names`` and ``OwnCarry.left_beans``)."""
from __future__ import annotations

import time
from pathlib import Path

from sbmig.fwconvert.carry import FrameworkTypes
from sbmig.fwconvert.owncarry import PomTree, bean_names, carry_classes, decapitalize, read_poms, read_unit
from tests.fwconvert.ctxcarry_helpers import (
    RES,
    assert_only,
    assert_refs_resolve,
    beans,
    out,
    own_carry,
    row_of,
    rows,
    run,
    web_xml,
    write,
)

CTX = "src/main/resources/applicationContext.xml"
WEB = "src/main/webapp/WEB-INF/web.xml"
AABPP = "org.springframework.beans.factory.annotation.AutowiredAnnotationBeanPostProcessor"
INJECT = "com.example.fw.ext.annotation.ExampleInject"


def _project(tmp_path: Path, body: str) -> dict[str, bytes]:
    write(tmp_path, {WEB: web_xml(), CTX: beans(body)})
    return {CTX: beans(body).encode()}


# ---- a class named by a value ---


def test_a_framework_annotation_value_on_a_spring_bean_without_id(tmp_path):
    origs = _project(tmp_path, f"""
  <bean class="{AABPP}">
    <property name="autowiredAnnotationType" value="{INJECT}"/>
  </bean>
  <bean id="kept" class="x.Kept"/>
""")
    for fw in (FrameworkTypes(prefixes=("com.example.fw",)), FrameworkTypes(name="Example")):
        r = run(tmp_path, fw=fw)
        assert rows(r) == [("bean", "framework-class", AABPP)]
        assert row_of(r, AABPP).ref == INJECT
        assert_only(origs[CTX], out(r, f"{RES}/applicationContext.xml"), removed=[AABPP])


def test_lists_value_text_p_attributes_inner_beans_and_left_own_classes(tmp_path):
    origs = _project(tmp_path, f"""
  <bean id="listed" class="x.Holder"><property name="types" value="java.lang.String, {INJECT}"/></bean>
  <bean id="text" class="x.Holder"><property name="t"><value>{INJECT}</value></property></bean>
  <bean id="viaP" class="x.Holder" p:type="{INJECT}"/>
  <bean id="inner" class="x.Holder"><property name="h"><bean class="x.H" p:t="{INJECT}"/></property></bean>
  <bean id="props" class="x.Holder"><property name="p"><props><prop key="k">com.example.shop.Left</prop></props>
  </property></bean>
  <bean id="nested" class="x.Holder" p:t="com.example.shop.Left.Inner"/>
""")
    r = run(tmp_path, own=own_carry(left=["com.example.shop.Left"]))
    assert rows(r) == [("bean", "framework-class", "listed"), ("bean", "framework-class", "text"),
                       ("bean", "framework-class", "viaP"), ("bean", "framework-class", "inner"),
                       ("bean", "class-left", "props"), ("bean", "class-left", "nested")]
    assert row_of(r, "props").ref == "com.example.shop.Left" and row_of(r, "nested").ref == "com.example.shop.Left"
    assert_refs_resolve(r, origs)


def test_values_that_are_not_a_missing_class_stay(tmp_path):
    origs = _project(tmp_path, f"""
  <bean id="placeholder" class="x.Holder" p:t="${{fw.type:{INJECT}}}"/>
  <bean id="spel" class="x.Holder" p:t="#{{T({INJECT})}}"/>
  <bean id="longer" class="x.Holder" p:t="execution(* {INJECT}.*(..))"/>
  <bean id="carried" class="x.Holder" p:t="com.example.shop.Carried"/>
  <bean id="family" class="x.Holder" p:t="org.apache.commons.dbcp2.BasicDataSource"/>
  <bean id="web" class="x.Holder" p:t="org.springframework.web.servlet.view.InternalResourceViewResolver"/>
  <bean id="pkg" class="x.Holder" p:basePackage="com.example.fw.dao"/>
  <bean id="method" class="com.example.shop.Carried" factory-method="create" init-method="start"/>
  <context:component-scan base-package="com.example.shop">
    <context:include-filter type="annotation" expression="{INJECT}"/>
  </context:component-scan>
""")
    r = run(tmp_path, own=own_carry(carried=["com.example.shop.Carried"]), fw=FrameworkTypes(name="Example"))
    assert rows(r) == []
    assert out(r, f"{RES}/applicationContext.xml") == origs[CTX]


# ---- a bean that only a left class registered ---


def test_a_reference_to_a_name_only_a_left_class_registered(tmp_path):
    origs = _project(tmp_path, """
  <bean id="formatter" class="x.Formatter" p:orderQuery-ref="orderService"/>
  <bean id="usesFormatter" class="x.U" p:f-ref="formatter"/>
  <bean id="waits" class="x.W" depends-on="urlMapper"/>
  <bean id="byDefault" class="x.U"><property name="m" ref="URLMapper"/></bean>
  <bean id="free" class="x.U" p:x-ref="registeredByBoot"/>
""")
    own = own_carry(left=["com.example.shop.OrderServiceImpl", "com.example.shop.URLMapper"])
    own.left_beans = {"orderService": "com.example.shop.OrderServiceImpl",
                      "orderServiceImpl": "com.example.shop.OrderServiceImpl",
                      "URLMapper": "com.example.shop.URLMapper", "urlMapper": "com.example.shop.URLMapper"}
    r = run(tmp_path, own=own)
    assert rows(r) == [("bean", "refers-to-left", "formatter"), ("bean", "refers-to-left", "usesFormatter"),
                       ("bean", "refers-to-left", "waits"), ("bean", "refers-to-left", "byDefault")]
    assert row_of(r, "formatter").ref == "orderService" and row_of(r, "usesFormatter").ref == "formatter"
    assert b'id="free"' in out(r, f"{RES}/applicationContext.xml")
    assert_refs_resolve(r, origs)


def test_left_bean_names_that_something_else_provides_stay(tmp_path):
    _project(tmp_path, """
  <bean id="orderService" class="x.XmlOrderService"/>
  <bean id="a" class="x.U" p:s-ref="orderService"/>
  <bean id="mainDs" class="org.apache.commons.dbcp2.BasicDataSource"><property name="url" value="jdbc:h2:mem:x"/></bean>
  <bean id="b" class="x.U" p:dataSource-ref="dataSource"/>
  <bean id="c" class="x.U" p:other-ref="nobodyRegistersThis"/>
""")
    own = own_carry(left=["com.example.shop.Svc", "com.example.shop.Ds"])
    own.left_beans = {"orderService": "com.example.shop.Svc", "dataSource": "com.example.shop.Ds"}
    r = run(tmp_path, own=own)
    assert rows(r) == [("bean", "replaced", "mainDs")]


# ---- the names a left class registers ---


def test_bean_names_from_the_main_type_annotations(tmp_path):
    src = tmp_path / "A.java"
    src.write_text('package com.example.shop;\nimport com.example.fw.ExampleService;\n'
                   '/** @ExampleService("inComment") is a comment and not read */\n'
                   '@ExampleService("orderService")\n@Other(value = "second", name="third", flag = "nope")\n'
                   '@SuppressWarnings({"a", "b"})\n'
                   'public class OrderServiceImpl implements OrderQuery {\n'
                   '  @Inner("notTheMainType") void m() {}\n}\n', encoding="utf-8")
    assert bean_names(read_unit(src, "A.java")) == ["orderServiceImpl", "orderService", "second", "third"]
    assert decapitalize("URLMapper") == "URLMapper" and decapitalize("X") == "x" and decapitalize("") == ""
    long_name = "n" * 201
    src.write_text(f'package p;\n@A("{long_name}")\n@B("with\\\\escape")\nclass Two {{}}\n', encoding="utf-8")
    assert bean_names(read_unit(src, "A.java")) == ["two"]


def test_the_name_scan_is_linear_on_hostile_text(tmp_path):
    src = tmp_path / "H.java"
    src.write_text("package p;\n" + '@A("' * 200_000 + "\nclass H {}\n", encoding="utf-8")
    t0 = time.monotonic()
    names = bean_names(read_unit(src, "H.java"))
    assert time.monotonic() - t0 < 5 and names[0] == "h"


POM = ('<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
       "<groupId>com.example</groupId><artifactId>app</artifactId><version>1</version></project>")


def test_carry_classes_fills_left_beans_for_left_classes_only(tmp_path):
    write(tmp_path, {
        "pom.xml": POM,
        "src/main/java/com/example/shop/OrderServiceImpl.java":
            'package com.example.shop;\nimport com.example.fw.ExampleService;\n'
            '@ExampleService("orderService")\npublic class OrderServiceImpl {}\n',
        "src/main/java/com/example/shop/AOrder.java":
            'package com.example.shop;\nimport com.example.fw.ExampleService;\n'
            '@ExampleService("orderService")\npublic class AOrder {}\n',
        "src/main/java/com/example/shop/Carried.java":
            'package com.example.shop;\n@Named("carriedName")\npublic class Carried {}\n',
    })
    res = carry_classes(tmp_path, PomTree(read_poms(tmp_path)), boot_module="app-boot",
                        fw=FrameworkTypes(prefixes=("com.example.fw",)))
    assert "com.example.shop.Carried" in res.carried
    # the first class by name wins a shared name; a carried class registers nothing here
    # AOrder keeps its name: its first two letters are upper case
    assert res.left_beans == {"AOrder": "com.example.shop.AOrder", "orderService": "com.example.shop.AOrder",
                              "orderServiceImpl": "com.example.shop.OrderServiceImpl"}


# ---- comments never hide the annotation; a carried class's name is no left bean's name ---

SERVICE_HEAD = "package com.example.shop;\nimport com.example.fw.ExampleService;\n"


def _names(tmp_path: Path, body: str) -> list[str]:
    src = tmp_path / "OrderServiceImpl.java"
    src.write_text(SERVICE_HEAD + body, encoding="utf-8")
    return bean_names(read_unit(src, "OrderServiceImpl.java"))


def test_comments_do_not_hide_the_annotation(tmp_path):
    shapes = [
        # a comment that names the class above the annotation
        ('/** The class OrderServiceImpl answers order questions. */\n@ExampleService("orderService")\n'
        "public class OrderServiceImpl implements OrderQuery {}\n"),
        # a comment with a semicolon between the annotation and the declaration
        ('@ExampleService("orderService")\n// kept for the old screens; remove with ticket 12\n'
        "public class OrderServiceImpl implements OrderQuery {}\n"),
        # a block comment between two annotations
        ('@ExampleService("orderService") /* note; class OrderServiceImpl */ @Scope("prototype")\n'
        "public class OrderServiceImpl {}\n"),
        # a string with // before the stereotype
        '@RequestMapping("http://x")\n@ExampleService("orderService")\npublic class OrderServiceImpl {}\n',
    ]
    for body in shapes:
        names = _names(tmp_path, body)
        assert names[0] == "orderServiceImpl" and "orderService" in names, (body, names)
    assert _names(tmp_path, shapes[3]) == ["orderServiceImpl", "http://x", "orderService"]


def _context_with_ref(root: Path) -> None:
    write(root, {WEB: web_xml(), CTX: beans('  <bean id="report" class="x.Report" p:audit-ref="auditTrail"/>\n')})


def test_a_name_a_carried_scanned_class_registers_is_no_left_bean(tmp_path):
    left_src = ('package com.example.shop;\nimport com.example.fw.ExampleThing;\n'
                'import org.springframework.context.annotation.DependsOn;\n'
                '@DependsOn("auditTrail")\npublic class Legacy { ExampleThing t; }\n')
    audit_src = ('package com.example.shop;\nimport org.springframework.stereotype.Component;\n'
                 "@Component\npublic class AuditTrail {}\n")
    fw = FrameworkTypes(prefixes=("com.example.fw",))
    for with_audit, expected in ((True, []), (False, [("bean", "refers-to-left", "report")])):
        root = tmp_path / ("with" if with_audit else "without")
        files = {"pom.xml": POM, "src/main/java/com/example/shop/Legacy.java": left_src}
        if with_audit:
            files["src/main/java/com/example/shop/AuditTrail.java"] = audit_src
        write(root, files)
        _context_with_ref(root)
        own = carry_classes(root, PomTree(read_poms(root)), boot_module="app-boot", fw=fw)
        assert "com.example.shop.Legacy" in own.left
        assert ("auditTrail" in own.left_beans) is (not with_audit)
        r = run(root, own=own, fw=fw)
        assert rows(r, "bean") == expected


def test_a_name_the_result_provides_itself_is_never_a_left_bean_name(tmp_path):
    _project(tmp_path, """
  <bean id="txUser" class="x.U" p:tx-ref="transactionManager"/>
  <bean id="dsUser" class="x.U" p:ds-ref="dataSource"/>
  <bean id="cacheUser" class="x.U" p:c-ref="orderCache"/>
""")
    own = own_carry(left=["com.example.shop.Legacy"])
    own.left_beans = {"transactionManager": "com.example.shop.Legacy", "dataSource": "com.example.shop.Legacy",
                      "orderCache": "com.example.shop.Legacy"}
    r = run(tmp_path, own=own)
    # Spring Boot registers transactionManager and dataSource itself; an undeclared other name is still removed
    assert rows(r) == [("bean", "refers-to-left", "cacheUser")]
    assert row_of(r, "cacheUser").ref == "orderCache"


# ---- a sentence is no value; a class without annotation registers nothing ---


def test_only_a_value_made_of_type_names_is_judged(tmp_path):
    _project(tmp_path, """
  <bean id="sentence" class="x.H"><property name="note" value="Prices come from com.example.fw.core.FwResult objects"/></bean>
  <bean id="mixed" class="x.H" p:t="com.example.fw.core.FwResult, someWord"/>
  <bean id="twoTypes" class="x.H" p:t="java.lang.String, com.example.fw.core.FwResult"/>
  <bean id="spaced" class="x.H" p:t="java.lang.String com.example.fw.core.FwResult"/>
""")
    r = run(tmp_path)
    assert rows(r) == [("bean", "framework-class", "twoTypes"), ("bean", "framework-class", "spaced")]
    assert row_of(r, "twoTypes").ref == "com.example.fw.core.FwResult"


def test_a_class_without_annotation_registers_no_name(tmp_path):
    for body, expected in (
            ("public class CacheNames {}\n", []),
            ("/** @Deprecated in a comment */\npublic class CacheNames {}\n", []),
            ('@ExampleService("caches")\npublic class CacheNames {}\n', ["cacheNames", "caches"]),
            ("public @interface CacheNames {}\n", []),
            ("@Retention(RUNTIME)\npublic @interface CacheNames {}\n", ["cacheNames"])):
        src = tmp_path / "CacheNames.java"
        src.write_text("package com.example.shop.legacy;\nimport com.example.fw.X;\n" + body, encoding="utf-8")
        assert bean_names(read_unit(src, "CacheNames.java")) == expected, body


def test_a_left_class_without_annotation_does_not_remove_a_reference(tmp_path):
    fw = FrameworkTypes(prefixes=("com.example.fw",))
    for annotated, expected in ((False, []), (True, [("bean", "refers-to-left", "user")])):
        root = tmp_path / ("annotated" if annotated else "plain")
        mark = "@ExampleService\n" if annotated else ""
        write(root, {"pom.xml": POM,
                     "src/main/java/com/example/shop/legacy/CacheNames.java":
                         "package com.example.shop.legacy;\nimport com.example.fw.ExampleService;\n"
                         f"{mark}public class CacheNames {{ ExampleService s; }}\n",
                     WEB: web_xml(), CTX: beans('  <bean id="user" class="x.U" p:names-ref="cacheNames"/>\n')})
        own = carry_classes(root, PomTree(read_poms(root)), boot_module="app-boot", fw=fw)
        assert "com.example.shop.legacy.CacheNames" in own.left
        r = run(root, own=own, fw=fw)
        assert rows(r, "bean") == expected
