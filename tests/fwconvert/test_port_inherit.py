"""The bean check with public setters and inherited members (docs/INTERFACES.md "v2.1z-dp", part 3): a property
needs a public setter that the class or a superclass of the view declares; a superclass outside the view leaves the
member unjudged; the as-is setters and constructors stay unless a parameter's type is a framework type; every
sentence states the port's rule, never that a definition uses the member."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from test_recarry import REPO, RULES, framework_repo, options

from sbmig.fwconvert import port
from sbmig.fwconvert.pipeline import recarry

NAME = "com.example.shop.support.Greeter"
FILE = "src/main/java/com/example/shop/support/Greeter.java"
SUP = "src/main/java/com/example/shop/support"
ASIS = """package com.example.shop.support;

import com.example.fw.core.FwStrings;

public class Greeter {
    private String name;

    public Greeter() {}

    public Greeter(String name) { this.name = name; }

    public Greeter(FwStrings strings, String name) { this.name = name; }

    public void setName(String name) { this.name = FwStrings.mask(name, 1); }

    public void setFwCtx(FwStrings ctx) { }

    public String greet() { return "hi " + name; }
}
"""
CLEAN = """package com.example.shop.support;

public class Greeter {
    private String name;

    public Greeter() {}

    public Greeter(String name) { this.name = name; }

    public void setName(String name) { this.name = name; }

    public String greet() { return "hi " + name; }
}
"""
BEAN = ('  <bean id="greeter" class="com.example.shop.support.Greeter">\n'
        '    <property name="name" value="x"/>\n  </bean>\n')
LABEL = "bean greeter in src/main/resources/applicationContext.xml"
PROPERTY = (f"{LABEL}: property name needs a public method setName with exactly one parameter, not static, declared "
            "in the class or in a superclass that is part of your answer or of the project")
KEPT_SETTER = ("Greeter must keep a public method setName with one parameter: its original declares it and the port "
               "keeps the setters of a class that is defined as a bean; declare it in the class or in a superclass "
               "that is part of your answer or of the project; the parameter's type may change")


def setup(tmp_path: Path, asis: str = ASIS, extra: dict[str, str] | None = None):
    view = tmp_path / "view"
    shutil.copytree(REPO / "fixtures/projects/fw-convert-beans", view)
    (view / FILE).write_text(asis, encoding="utf-8")
    for rel, text in (extra or {}).items():
        (view / rel).parent.mkdir(parents=True, exist_ok=True)
        (view / rel).write_text(text, encoding="utf-8")
    ctx = view / "src/main/resources/applicationContext.xml"
    ctx.write_text(ctx.read_text(encoding="utf-8").replace("</beans>", BEAN + "</beans>"), encoding="utf-8")
    first = recarry(view, RULES, options(framework_repo(tmp_path / "repo")), scratch=tmp_path / "s")
    assert first.errors == []
    v = port.View(view, first)
    cand = {c.name: c for c in port.candidates(view, first)}[NAME]
    return view, v, cand


def check(v, cand, files: dict[str, str]) -> list[str]:
    assert v.put(cand, files) == [], files
    return port.bean_mismatch(v, cand)


def test_a_clean_rewrite_is_taken(tmp_path):
    _, v, cand = setup(tmp_path)
    assert cand.framework_types == ("com.example.fw.core.FwStrings",)
    assert check(v, cand, {cand.path: CLEAN}) == []


def test_an_unused_constructor_replaced_by_a_static_factory_is_refused_with_a_true_sentence(tmp_path):
    _, v, cand = setup(tmp_path)
    text = CLEAN.replace("public Greeter(String name) { this.name = name; }",
                         "public static Greeter of(String name) { Greeter g = new Greeter(); g.name = name; "
                         "return g; }")
    assert check(v, cand, {cand.path: text}) == [
        "Greeter must keep a constructor with 1 parameters: its original declares one and the port keeps the "
        "constructors of a class that is defined as a bean; the parameters' types may change"]


def test_a_setter_moved_to_a_helper_base_class_of_the_answer_is_taken(tmp_path):
    _, v, cand = setup(tmp_path)
    text = CLEAN.replace("public class Greeter {", "public class Greeter extends GreeterBase {").replace(
        "    public void setName(String name) { this.name = name; }\n", "")
    base = ("package com.example.shop.support;\n\npublic abstract class GreeterBase {\n"
            "    protected String name;\n\n    public void setName(String name) { this.name = name; }\n}\n")
    assert check(v, cand, {cand.path: text.replace("private String name;", ""),
                           "com/example/shop/support/GreeterBase.java": base}) == []


def test_extends_changed_from_the_framework_base_to_a_helper_base_that_declares_the_setter_is_taken(tmp_path):
    asis = ASIS.replace("public class Greeter {", "public class Greeter extends com.example.fw.core.FwBean {").replace(
        "    public void setName(String name) { this.name = FwStrings.mask(name, 1); }\n", "")
    _, v, cand = setup(tmp_path, asis)
    text = CLEAN.replace("public class Greeter {", "public class Greeter extends NameHolder {").replace(
        "    public void setName(String name) { this.name = name; }\n", "")
    holder = ("package com.example.shop.support;\n\npublic class NameHolder {\n"
              "    public void setName(String name) { }\n}\n")
    assert check(v, cand, {cand.path: text, "com/example/shop/support/NameHolder.java": holder}) == []


def test_extends_changed_to_a_carried_project_base_class_that_declares_it_is_taken(tmp_path):
    base = ("package com.example.shop.util;\n\npublic class NamedBase {\n"
            "    public void setName(String name) { }\n}\n")
    _, v, cand = setup(tmp_path, extra={"src/main/java/com/example/shop/util/NamedBase.java": base})
    text = ("package com.example.shop.support;\n\nimport com.example.shop.util.NamedBase;\n\n"
            + CLEAN.split("\n", 2)[2]).replace("public class Greeter {", "public class Greeter extends NamedBase {")
    text = text.replace("    public void setName(String name) { this.name = name; }\n", "")
    assert check(v, cand, {cand.path: text}) == []


FW_BASE_ASIS = ASIS.replace("public class Greeter {", "public class Greeter extends com.example.fw.core.FwBean {").replace(
    "    public void setName(String name) { this.name = FwStrings.mask(name, 1); }\n", "")


def test_a_library_superclass_does_not_stand_in_for_a_setter_the_as_is_class_declared(tmp_path):
    _, v, cand = setup(tmp_path)
    text = CLEAN.replace("public class Greeter {", "public class Greeter extends java.util.Observable {").replace(
        "    public void setName(String name) { this.name = name; }\n", "")
    assert check(v, cand, {cand.path: text}) == [PROPERTY, KEPT_SETTER]


def test_a_library_superclass_leaves_a_setter_the_as_is_class_inherited_from_outside_unjudged(tmp_path):
    _, v, cand = setup(tmp_path, FW_BASE_ASIS)
    text = CLEAN.replace("public class Greeter {", "public class Greeter extends java.util.Observable {").replace(
        "    public void setName(String name) { this.name = name; }\n", "")
    assert check(v, cand, {cand.path: text}) == []


def test_no_extends_and_a_missing_setter_is_a_finding(tmp_path):
    _, v, cand = setup(tmp_path)
    text = CLEAN.replace("    public void setName(String name) { this.name = name; }\n", "")
    assert check(v, cand, {cand.path: text}) == [PROPERTY, KEPT_SETTER]


def test_a_protected_setter_is_a_finding(tmp_path):
    _, v, cand = setup(tmp_path)
    text = CLEAN.replace("public void setName", "protected void setName")
    assert check(v, cand, {cand.path: text}) == [PROPERTY, KEPT_SETTER]


def test_an_interface_method_without_a_modifier_is_public():
    decls = port._declarations(port.oc.strip_java("interface Named { void setName(String n); }"))
    assert decls["Named"][0].public


def test_a_setter_of_a_framework_type_may_go_unless_a_definition_names_its_property(tmp_path):
    _, v, cand = setup(tmp_path)
    # CLEAN has no setFwCtx and no (FwStrings, String) constructor: both had a framework type parameter
    assert check(v, cand, {cand.path: CLEAN}) == []
    fact = port.BeanFact("src/main/resources/applicationContext.xml", "greeter", properties=("fwCtx",), cls=NAME)
    with_fact = port.Candidate(cand.name, cand.file, cand.source_root, cand.size,
                               framework_types=cand.framework_types, beans=(fact,))
    assert port.bean_mismatch(v, with_fact) == [
        f"{LABEL}: property fwCtx needs a public method setFwCtx with exactly one parameter, not static, declared "
        "in the class or in a superclass that is part of your answer or of the project"]


def chain(view: Path, levels: int, setter_at: int = 0) -> None:
    for i in range(1, levels + 1):
        ext = f" extends L{i + 1}" if i < levels else ""
        body = "    public void setName(String n) { }\n" if i == setter_at else ""
        (view / SUP / f"L{i}.java").write_text(f"package com.example.shop.support;\n\npublic class L{i}{ext} {{\n"
                                               f"{body}}}\n", encoding="utf-8")


def test_a_chain_longer_than_eight_levels_is_not_judged(tmp_path):
    # the as-is class got the setter from the framework: on an open chain only the as-is within the view counts
    view, v, cand = setup(tmp_path, FW_BASE_ASIS)
    text = CLEAN.replace("public class Greeter {", "public class Greeter extends L1 {").replace(
        "    public void setName(String name) { this.name = name; }\n", "")
    chain(view, 9)
    assert check(v, cand, {cand.path: text}) == []
    # eight levels end inside the view: judged
    (view / SUP / "L8.java").write_text("package com.example.shop.support;\n\npublic class L8 {\n}\n")
    assert port.bean_mismatch(v, cand) == [PROPERTY]
    # the setter on the eighth level counts
    (view / SUP / "L8.java").write_text("package com.example.shop.support;\n\npublic class L8 {\n"
                                        "    public void setName(String n) { }\n}\n")
    assert port.bean_mismatch(v, cand) == []


def test_a_cyclic_extends_ends_the_walk(tmp_path):
    view, v, cand = setup(tmp_path)
    (view / SUP / "CycA.java").write_text("package com.example.shop.support;\npublic class CycA extends CycB {}\n")
    (view / SUP / "CycB.java").write_text("package com.example.shop.support;\npublic class CycB extends CycA {}\n")
    text = CLEAN.replace("public class Greeter {", "public class Greeter extends CycA {").replace(
        "    public void setName(String name) { this.name = name; }\n", "")
    assert check(v, cand, {cand.path: text}) == [PROPERTY, KEPT_SETTER]


def test_a_200_kib_superclass_is_read_within_a_second(tmp_path):
    view, v, cand = setup(tmp_path)
    methods = "".join(f"    public void work{i}(String a, int b) {{ }}\n" for i in range(5000))
    big = ("package com.example.shop.support;\n\npublic class BigBase {\n" + methods
           + "    public void setName(String n) { }\n}\n")
    assert len(big) > 200 * 1024
    (view / SUP / "BigBase.java").write_text(big, encoding="utf-8")
    text = CLEAN.replace("public class Greeter {", "public class Greeter extends BigBase {").replace(
        "    public void setName(String name) { this.name = name; }\n", "")
    assert v.put(cand, {cand.path: text}) == []
    t = time.perf_counter()
    assert port.bean_mismatch(v, cand) == []
    assert time.perf_counter() - t < 1.0
