"""The bean check against the as-is class when a superclass is outside the view, superclass names resolved the way
Java resolves them, and framework-typed parameters compared by their whole name (docs/INTERFACES.md "v2.1z-dp",
part 3)."""
from __future__ import annotations

from pathlib import Path

from test_port_inherit import ASIS, CLEAN, FW_BASE_ASIS, KEPT_SETTER, LABEL, NAME, PROPERTY, SUP, check, setup

from sbmig.fwconvert import port

NO_SETTER = "    public void setName(String name) { this.name = name; }\n"


def extends(text: str, base: str) -> str:
    return text.replace("public class Greeter {", f"public class Greeter extends {base} {{")


def with_facts(cand, *facts):
    return port.Candidate(cand.name, cand.file, cand.source_root, cand.size,
                          framework_types=cand.framework_types, beans=tuple(facts))


# ---- a superclass outside the view -------------------------------------------------------------


def test_a_generic_library_superclass_does_not_hide_a_setter_the_as_is_declared(tmp_path):
    _, v, cand = setup(tmp_path)
    text = extends(CLEAN, "java.util.HashMap<String, String>").replace(NO_SETTER, "")
    assert check(v, cand, {cand.path: text}) == [PROPERTY, KEPT_SETTER]


def test_extends_object_is_no_superclass(tmp_path):
    _, v, cand = setup(tmp_path)
    for base in ("Object", "java.lang.Object"):
        assert check(v, cand, {cand.path: extends(CLEAN, base).replace(NO_SETTER, "")}) == [PROPERTY, KEPT_SETTER]


def test_an_unchanged_library_extends_does_not_hide_a_setter_the_as_is_declared(tmp_path):
    _, v, cand = setup(tmp_path, extends(ASIS, "Thread"))
    assert check(v, cand, {cand.path: extends(CLEAN, "Thread").replace(NO_SETTER, "")}) == [PROPERTY, KEPT_SETTER]


def test_a_member_the_as_is_got_from_outside_the_view_is_not_judged_under_another_outside_superclass(tmp_path):
    _, v, cand = setup(tmp_path, FW_BASE_ASIS)
    fact = port.BeanFact("src/main/resources/applicationContext.xml", "greeter", properties=("dataSource",), cls=NAME)
    assert v.put(cand, {cand.path: extends(CLEAN, "java.util.Observable")}) == []
    assert port.bean_mismatch(v, with_facts(cand, fact)) == []


def test_without_any_extends_that_member_is_judged(tmp_path):
    _, v, cand = setup(tmp_path, FW_BASE_ASIS)
    assert check(v, cand, {cand.path: CLEAN.replace(NO_SETTER, "")}) == [PROPERTY]


def test_a_public_as_is_setter_no_fact_names_must_stay_under_a_library_superclass(tmp_path):
    asis = ASIS.replace("    public String greet()", "    public void setTitle(String t) { }\n\n    public String greet()")
    _, v, cand = setup(tmp_path, asis)
    assert check(v, cand, {cand.path: extends(CLEAN, "java.util.Observable")}) == [
        KEPT_SETTER.replace("setName", "setTitle")]
    # a framework-typed setter (setFwCtx) is not required: CLEAN lacks it and nothing is said about it


def test_a_setter_the_as_is_had_through_a_project_base_class(tmp_path):
    base = "package com.example.shop.util;\n\npublic class NamedBase {\n    public void setName(String n) { }\n}\n"
    asis = ("package com.example.shop.support;\n\nimport com.example.shop.util.NamedBase;\n"
            + extends(ASIS, "NamedBase").split("\n", 1)[1]).replace(
        "    public void setName(String name) { this.name = FwStrings.mask(name, 1); }\n", "")
    _, v, cand = setup(tmp_path, asis, {"src/main/java/com/example/shop/util/NamedBase.java": base})
    assert check(v, cand, {cand.path: extends(CLEAN, "java.util.Observable").replace(NO_SETTER, "")}) == [PROPERTY]
    keep = ("package com.example.shop.support;\n\nimport com.example.shop.util.NamedBase;\n"
            + extends(CLEAN, "NamedBase").replace(NO_SETTER, "").split("\n", 1)[1])
    assert check(v, cand, {cand.path: keep}) == []


def test_an_init_method_under_a_library_superclass(tmp_path):
    fact = port.BeanFact("src/main/resources/applicationContext.xml", "greeter", init_method="start", cls=NAME)
    asis = ASIS.replace("    public String greet()", "    public void start() { }\n\n    public String greet()")
    _, v, cand = setup(tmp_path, asis)
    assert v.put(cand, {cand.path: extends(CLEAN, "java.util.Observable")}) == []
    assert port.bean_mismatch(v, with_facts(cand, fact)) == [
        f"{LABEL}: init-method start needs a method start() without parameters"]
    _, v2, cand2 = setup(tmp_path / "b", FW_BASE_ASIS)
    assert v2.put(cand2, {cand2.path: extends(CLEAN, "java.util.Observable")}) == []
    assert port.bean_mismatch(v2, with_facts(cand2, fact)) == []


# ---- resolving the extends name ----------------------------------------------------------------


def test_extends_skips_the_type_parameter_list_comments_and_strings():
    code = port.oc.strip_java('class C1<T extends Object> /* extends Fake */ extends C1Base implements X {}')
    assert port._extends(code, "C1") == "C1Base"
    code = port.oc.strip_java('class C2 { String s = "extends Nope"; }')
    assert port._extends(code, "C2") == ""


def test_a_nested_type_of_the_class_itself_is_not_its_superclass(tmp_path):
    other = "src/main/java/com/example/shop/other/Base.java"
    view, v, cand = setup(tmp_path, extra={other: "package com.example.shop.other;\n\npublic class Base {\n}\n"})
    text = ("package com.example.shop.support;\n\nimport com.example.shop.other.Base;\n"
            + extends(CLEAN, "Base").replace(NO_SETTER, "").split("\n", 1)[1]).replace(
        "    public String greet()", "    public static class Base { public void setName(String a) { } }\n\n"
                                    "    public String greet()")
    assert check(v, cand, {cand.path: text}) == [PROPERTY, KEPT_SETTER]


def test_an_on_demand_import_finds_a_project_base(tmp_path):
    util = "src/main/java/com/example/shop/util/NamedBase.java"
    with_setter = "package com.example.shop.util;\n\npublic class NamedBase {\n    public void setName(String n) { }\n}\n"
    view, v, cand = setup(tmp_path, extra={util: with_setter})
    text = ("package com.example.shop.support;\n\nimport com.example.shop.util.*;\n"
            + extends(CLEAN, "NamedBase").replace(NO_SETTER, "").split("\n", 1)[1])
    assert check(v, cand, {cand.path: text}) == []
    (view / util).write_text("package com.example.shop.util;\n\npublic class NamedBase {\n}\n")
    assert port.bean_mismatch(v, cand) == [PROPERTY, KEPT_SETTER]


def test_the_own_package_beats_an_on_demand_import(tmp_path):
    util = "src/main/java/com/example/shop/util/NamedBase.java"
    own = f"{SUP}/NamedBase.java"
    files = {util: "package com.example.shop.util;\n\npublic class NamedBase {\n}\n",
             own: "package com.example.shop.support;\n\npublic class NamedBase {\n    public void setName(String n) { }\n}\n"}
    view, v, cand = setup(tmp_path, extra=files)
    text = ("package com.example.shop.support;\n\nimport com.example.shop.util.*;\n"
            + extends(CLEAN, "NamedBase").replace(NO_SETTER, "").split("\n", 1)[1])
    assert check(v, cand, {cand.path: text}) == []


def test_a_nested_type_extends_a_sibling_nested_type(tmp_path):
    code = ("package a;\npublic class Outer {\n    public static class Base { public void setX(String x) { } }\n"
            "    public static class Inner extends Base { }\n}\n")
    src = port._source(code)
    pool, closed = port._Supers(Path(tmp_path)).methods(src, "Outer$Inner", "a/Outer.java")
    assert closed and [m.name for m in pool] == ["setX"]


# ---- framework-typed parameters ----------------------------------------------------------------


def test_a_qualified_parameter_type_is_a_framework_type_only_by_its_whole_name():
    fw = ("com.example.fw.core.FwStrings",)
    project = port._Member("method", "setE", 1, False, ("e",), False, False, True, ("com.example.desk.other.FwStrings",))
    framework = port._Member("method", "setD", 1, False, ("d",), False, False, True, ("com.example.fw.core.FwStrings",))
    simple = port._Member("method", "setF", 1, False, ("f",), False, False, True, ("final FwStrings",))
    assert not port._framework_param(project, fw)
    assert port._framework_param(framework, fw) and port._framework_param(simple, fw)
    old = {"X": [project, framework]}
    assert port._keeps(old, {"X": []}, fw) == [("X", "setter", "setE")]
