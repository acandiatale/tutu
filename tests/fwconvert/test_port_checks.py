"""The answer checks of sbmig/fwconvert/port.py (docs/INTERFACES.md "v2.1z-dp", part 3): waiting candidates are not
left classes, uses_split sorts a still_uses result, the bean check reads declarations with their shape and keeps the
as-is setters and constructor counts, a helper declares one top-level type, a framework class named in a string is a
use, and every path is resolved inside the view."""
from __future__ import annotations

import pytest
from test_port_view import CLEAN_MASK, HELPER, MASK, REPORTER, snapshot, tree

from sbmig.fwconvert import port
from sbmig.fwconvert.pipeline import recarry
from test_recarry import RULES, framework_repo, options

PRINTER = "com.example.shop.support.ReportPrinter"
HELPER_PATH = "com/example/shop/support/MaskResult.java"


# ---- waiting candidates ------------------------------------------------------------------------


def test_a_waiting_candidate_is_not_a_left_class(tmp_path):
    view, first, _ = tree(tmp_path)
    v = port.View(view, first)
    cands = {c.name: c for c in port.candidates(view, first)}
    mask = cands[MASK]
    text = CLEAN_MASK.replace("public class MaskingService {", "public class MaskingService {\n    FwAwareReporter r;")
    assert v.put(mask, {mask.path: text, HELPER_PATH: HELPER}) == []
    assert port.still_uses(v, mask, first) == [REPORTER]
    assert port.still_uses(v, mask, first, waiting=(REPORTER,)) == []


def test_a_class_left_only_through_a_waiting_candidate_is_not_left(tmp_path):
    view, first, _ = tree(tmp_path)
    v = port.View(view, first)
    reporter = {c.name: c for c in port.candidates(view, first)}[REPORTER]
    text = "package com.example.shop.support;\n\npublic class FwAwareReporter {\n    ReportPrinter p;\n}\n"
    assert v.put(reporter, {reporter.path: text}) == []
    assert port.still_uses(v, reporter, first) == [PRINTER]
    assert port.still_uses(v, reporter, first, waiting=[MASK]) == []


def test_uses_split_sorts_framework_types_left_classes_and_other_lines(tmp_path):
    view, first, _ = tree(tmp_path)
    names = ["com.example.fw.core.FwStrings", PRINTER, "src/x/Y.java: not a regular file inside the view",
             "the reference check could not run (ValueError)"]
    assert port.uses_split(names, first) == (["com.example.fw.core.FwStrings"], [PRINTER], names[2:])
    assert port.uses_split([], first) == ([], [], [])


# ---- framework names in strings ----------------------------------------------------------------


def test_a_framework_class_named_in_a_string_is_a_use_and_a_sentence_is_not(tmp_path):
    view, first, _ = tree(tmp_path)
    v = port.View(view, first)
    mask = {c.name: c for c in port.candidates(view, first)}[MASK]
    for_name = CLEAN_MASK.replace("return MaskResult.ok(s);", 'try { Class.forName("com.example.fw.core.FwStrings"); '
                                  "} catch (Exception e) { }\n        return MaskResult.ok(s);")
    assert v.put(mask, {mask.path: for_name, HELPER_PATH: HELPER}) == []
    assert port.still_uses(v, mask, first) == ["com.example.fw.core.FwStrings"]
    sentence = CLEAN_MASK.replace("return MaskResult.ok(s);",
                                  'String note = "replaces com.example.fw.core.FwStrings";\n        '
                                  "// com.example.fw.core.FwStrings\n        return MaskResult.ok(s);")
    assert v.put(mask, {mask.path: sentence, HELPER_PATH: HELPER}) == []
    assert port.still_uses(v, mask, first) == []


# ---- top-level types ---------------------------------------------------------------------------


def test_a_helper_declares_exactly_one_top_level_type(tmp_path):
    view, first, _ = tree(tmp_path)
    before = snapshot(view)
    v = port.View(view, first)
    mask = {c.name: c for c in port.candidates(view, first)}[MASK]
    two = HELPER + "\nclass ReportPrinter {}\n"
    problems = v.put(mask, {mask.path: CLEAN_MASK, HELPER_PATH: two})
    assert problems == [f"{HELPER_PATH}: a helper file declares exactly one top-level type, this one declares 2 "
                        "(MaskResult, ReportPrinter)"]
    assert snapshot(view) == before


def test_the_class_file_declares_exactly_the_as_is_top_level_types(tmp_path):
    view, first, _ = tree(tmp_path)
    before = snapshot(view)
    v = port.View(view, first)
    mask = {c.name: c for c in port.candidates(view, first)}[MASK]
    extra = CLEAN_MASK + "\nclass GreetingService {}\n"
    problems = v.put(mask, {mask.path: extra, HELPER_PATH: HELPER})
    assert problems and "exactly the top-level types its original declares (MaskingService)" in problems[0]
    assert snapshot(view) == before


# ---- the bean check ----------------------------------------------------------------------------

BEANY = """package a;
public class Beany {
    public Beany() {}
    public Beany(String a, String b) {}
    public Beany(String x) {}
    public static Beany create() { return new Beany(); }
    public void setAlpha(String a) {}
    public void setBeta(String b) {}
    public void setDelta(String d) {}
    public void start() {}
    protected Object makeX() { return null; }
    public static class Inner { public void setEps(String e) {} }
}
"""
FACTS = [
    port.BeanFact("ctx.xml", "props", properties=("alpha", "beta"), cls="a.Beany"),
    port.BeanFact("ctx.xml", "ctor", constructor_args=2, cls="a.Beany"),
    port.BeanFact("ctx.xml", "named", constructor_args=1, constructor_names=("x",), cls="a.Beany"),
    port.BeanFact("ctx.xml", "factory", factory_method="create", cls="a.Beany"),
    port.BeanFact("ctx.xml", "init", init_method="start", cls="a.Beany"),
    port.BeanFact("ctx.xml", "lookup", lookup_methods=("makeX",), cls="a.Beany"),
    port.BeanFact("ctx.xml", "inner", properties=("eps",), cls="a.Beany$Inner"),
]


def all_findings(text: str) -> list[tuple[str, str]]:
    decls = port._declarations(port.oc.strip_java(text))
    return [f for fact in FACTS for f in port._findings(decls, port._type_key("a.Beany", fact), fact)]


@pytest.mark.parametrize("old, new, finding", [
    ("public void setAlpha", "private void setAlpha", ("property", "alpha")),
    ("public void setBeta(String b) {}", "public void setBeta() {}", ("property", "beta")),
    ("public void setBeta(String b) {}", "public static void setBeta(String b) {}", ("property", "beta")),
    ("public void setBeta(String b) {}", "public void beta(String b) { setBeta(b); }", ("property", "beta")),
    ("public Beany(String a, String b) {}", "public Beany(String a, String b, String c) {}", ("constructor", "2")),
    ("public Beany(String a, String b) {}", "private Beany(String a, String b) {}", ("constructor", "2")),
    ("public Beany(String x) {}", "public Beany(String y) {}", ("constructor", "1")),
    ("public static Beany create()", "public Beany create()", ("factory-method", "create")),
    ("public void start() {}", "public void start(int n) {}", ("init-method", "start")),
    ("public void start() {}", "void begin() { start(); }", ("init-method", "start")),
    ("protected Object makeX() { return null; }", "", ("lookup-method", "makeX")),
    ("public void setEps(String e) {}", "", ("property", "eps")),
])
def test_the_facts_are_checked_against_declarations_with_their_shape(old, new, finding):
    assert all_findings(BEANY) == []
    assert finding in all_findings(BEANY.replace(old, new))


def test_a_parameter_type_may_change_and_varargs_pass():
    changed = BEANY.replace("public Beany(String a, String b) {}", "public Beany(Object a, int b) {}")
    assert all_findings(changed.replace("setAlpha(String a)", "setAlpha(CharSequence a)")) == []
    varargs = BEANY.replace("public Beany(String a, String b) {}", "public Beany(String... parts) {}")
    assert ("constructor", "2") not in all_findings(varargs)


def test_the_as_is_setters_and_constructor_counts_are_kept():
    old = port._declarations(port.oc.strip_java(BEANY))
    assert port._keeps(old, old) == []
    no_delta = port._declarations(port.oc.strip_java(BEANY.replace("public void setDelta(String d) {}", "")))
    assert port._keeps(old, no_delta) == [("Beany", "setter", "setDelta")]
    no_ctor = port._declarations(port.oc.strip_java(BEANY.replace("public Beany(String x) {}", "")))
    assert port._keeps(old, no_ctor) == [("Beany", "constructor", "1")]
    no_inner = port._declarations(port.oc.strip_java(BEANY.replace("public void setEps(String e) {}", "")))
    assert port._keeps(old, no_inner) == [("Beany$Inner", "setter", "setEps")]


def test_declarations_skip_calls_fields_and_local_blocks():
    code = port.oc.strip_java("""package a;
class Y extends Base {
    @Inject(name = "x") private Helper h = make(1);
    static { setUp(2); }
    Y() { super(1); this.setA(3); }
    @Override public void setA(int a) { if (a > 0) { run(a); } }
    <T> T get(java.util.Map<String, T> m) { return null; }
    void setB(String... b);
    Runnable r = () -> { setC(1); };
    enum E { ONE(1), TWO(2) { void x() {} }; E(int v) {} }
}
""")
    decls = port._declarations(code)
    assert [(m.kind, m.name, m.params) for m in decls["Y"]] == [
        ("ctor", "Y", 0), ("method", "setA", 1), ("method", "get", 1), ("method", "setB", 1)]
    assert decls["Y"][3].varargs
    assert [(m.kind, m.name, m.params) for m in decls["Y$E"]] == [("ctor", "E", 1)]


def test_bean_facts_hold_constructor_names_lookup_methods_and_nested_classes(tmp_path):
    def edit(view):
        ctx = view / "src/main/resources/applicationContext.xml"
        text = ctx.read_text(encoding="utf-8")
        text = text.replace('xmlns:p="http://www.springframework.org/schema/p"',
                            'xmlns:p="http://www.springframework.org/schema/p" '
                            'xmlns:c="http://www.springframework.org/schema/c"', 1)
        extra = ('  <bean id="maskByName" class="com.example.shop.support.MaskingService" c:keep="3" c:_1="x">\n'
                 '    <constructor-arg name="mode" value="SECRET-VALUE"/>\n'
                 '    <lookup-method name="makeX" bean="other"/>\n  </bean>\n'
                 '  <bean id="maskInner" class="com.example.shop.support.MaskingService$Inner">\n'
                 '    <property name="eps" value="e"/>\n  </bean>\n</beans>')
        ctx.write_text(text.replace("</beans>", extra), encoding="utf-8")
    import shutil
    from test_recarry import REPO
    view = tmp_path / "view"
    shutil.copytree(REPO / "fixtures/projects/fw-convert-beans", view)
    edit(view)
    first = recarry(view, RULES, options(framework_repo(tmp_path / "repo")), scratch=tmp_path / "s")
    mask = {c.name: c for c in port.candidates(view, first)}[MASK]
    facts = {b.name: b for b in mask.beans}
    named = facts["maskByName"]
    assert (named.constructor_args, named.constructor_names, named.lookup_methods) == (3, ("mode", "keep"), ("makeX",))
    assert facts["maskInner"].cls == MASK + "$Inner" and facts["maskInner"].properties == ("eps",)
    assert "SECRET-VALUE" not in repr(mask.beans)


# ---- paths -------------------------------------------------------------------------------------


def test_a_symlinked_folder_that_leads_out_of_the_view_is_refused(tmp_path):
    view, first, _ = tree(tmp_path)
    outside = tmp_path / "outside"
    (outside / "pkg").mkdir(parents=True)
    (outside / "pkg/Secret.java").write_text("package pkg; class Secret {}")
    (view / "linked").symlink_to(outside, target_is_directory=True)
    assert port._safe(view, "linked/pkg/Secret.java", exist=True) is None
    assert port._safe(view, "linked/pkg/New.java", exist=False) is None
    assert port._read(view, "linked/pkg/Secret.java") is None
    # a view reached through a link of its own is fine
    alias = tmp_path / "alias"
    alias.symlink_to(view, target_is_directory=True)
    assert port._safe(alias, "pom.xml", exist=True) is not None
