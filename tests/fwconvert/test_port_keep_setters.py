"""Every candidate keeps the public setters of its as-is file (docs/INTERFACES.md "v2.1z-dp", part 3), also one
without a bean definition: a definition of a subclass or of another XML file may set a property through it. The
constructors and the fact-driven findings stay for candidates with a bean fact."""
from __future__ import annotations

import shutil
from pathlib import Path

from test_port_inherit import ASIS, CLEAN
from test_recarry import REPO, RULES, framework_repo, options

from sbmig.fwconvert import port
from sbmig.fwconvert.pipeline import recarry

NAME = "com.example.shop.support.Greeter"
FILE = "src/main/java/com/example/shop/support/Greeter.java"
SUP = "src/main/java/com/example/shop/support"
NO_SETTER = "    public void setName(String name) { this.name = name; }\n"


def kept(type_name: str, setter: str) -> str:
    return (f"{type_name} must keep a public method {setter} with one parameter: its original declares it, and a bean "
            "definition of a subclass or another XML file may set the property through it; declare it in the class "
            "or in a superclass that is part of your answer or of the project; the parameter's type may change")


def setup(tmp_path: Path, asis: str = ASIS, extra: dict[str, str] | None = None, bean: str = ""):
    view = tmp_path / "view"
    shutil.copytree(REPO / "fixtures/projects/fw-convert-beans", view)
    (view / FILE).write_text(asis, encoding="utf-8")
    for rel, text in (extra or {}).items():
        (view / rel).parent.mkdir(parents=True, exist_ok=True)
        (view / rel).write_text(text, encoding="utf-8")
    if bean:
        ctx = view / "src/main/resources/applicationContext.xml"
        ctx.write_text(ctx.read_text(encoding="utf-8").replace("</beans>", bean + "</beans>"), encoding="utf-8")
    first = recarry(view, RULES, options(framework_repo(tmp_path / "repo")), scratch=tmp_path / "s")
    assert first.errors == []
    v = port.View(view, first)
    return view, v, {c.name: c for c in port.candidates(view, first)}


def judge(v, cand, files: dict[str, str]) -> list[str]:
    assert v.put(cand, files) == []
    return port.bean_mismatch(v, cand)


def test_a_candidate_without_bean_facts_that_drops_a_public_as_is_setter_is_refused(tmp_path):
    _, v, cands = setup(tmp_path)
    cand = cands[NAME]
    assert cand.beans == ()
    assert judge(v, cand, {cand.path: CLEAN.replace(NO_SETTER, "")}) == [kept("Greeter", "setName")]


def test_a_candidate_without_bean_facts_that_keeps_its_setters_is_taken(tmp_path):
    _, v, cands = setup(tmp_path)
    assert judge(v, cands[NAME], {cands[NAME].path: CLEAN}) == []


def test_a_setter_moved_into_a_helper_base_or_kept_through_a_project_base_is_taken(tmp_path):
    base = "package com.example.shop.util;\n\npublic class NamedBase {\n    public void setName(String n) { }\n}\n"
    view, v, cands = setup(tmp_path, extra={"src/main/java/com/example/shop/util/NamedBase.java": base})
    cand = cands[NAME]
    helper = "package com.example.shop.support;\n\npublic class GreeterBase {\n    public void setName(String n) { }\n}\n"
    text = CLEAN.replace(NO_SETTER, "").replace("public class Greeter {", "public class Greeter extends GreeterBase {")
    assert judge(v, cand, {cand.path: text, "com/example/shop/support/GreeterBase.java": helper}) == []
    project = ("package com.example.shop.support;\n\nimport com.example.shop.util.NamedBase;\n"
               + CLEAN.replace(NO_SETTER, "").replace("public class Greeter {",
                                                      "public class Greeter extends NamedBase {").split("\n", 1)[1])
    assert judge(v, cand, {cand.path: project}) == []


def test_a_dropped_setter_with_a_framework_type_parameter_is_taken(tmp_path):
    # the as-is declares setFwCtx(FwStrings); CLEAN drops it
    _, v, cands = setup(tmp_path)
    assert "setFwCtx" in ASIS and "setFwCtx" not in CLEAN
    assert judge(v, cands[NAME], {cands[NAME].path: CLEAN}) == []


def test_changed_constructors_are_not_judged_without_a_bean_fact(tmp_path):
    _, v, cands = setup(tmp_path)
    text = CLEAN.replace("    public Greeter(String name) { this.name = name; }\n", "")
    assert judge(v, cands[NAME], {cands[NAME].path: text}) == []


def test_a_nested_types_setter_is_kept_like_for_a_bean_candidate(tmp_path):
    nested = "    public static class Opt {\n        public void setFlag(boolean f) { }\n    }\n"
    asis = ASIS.replace("    public String greet()", nested + "\n    public String greet()")
    _, v, cands = setup(tmp_path, asis)
    assert judge(v, cands[NAME], {cands[NAME].path: CLEAN}) == [kept("Greeter.Opt", "setFlag")]
    with_nested = CLEAN.replace("    public String greet()", nested + "\n    public String greet()")
    assert judge(v, cands[NAME], {cands[NAME].path: with_nested}) == []


def test_a_superclass_candidate_without_a_bean_keeps_the_setter_a_subclass_bean_uses(tmp_path):
    p1 = ("package com.example.shop.support;\n\nimport com.example.fw.core.FwStrings;\n\npublic class P1 {\n"
          "    protected String x;\n\n    public void setX(String x) { this.x = FwStrings.mask(x, 1); }\n}\n")
    r1 = "package com.example.shop.support;\n\npublic class R1 extends P1 {\n}\n"
    bean = '  <bean id="r1" class="com.example.shop.support.R1">\n    <property name="x" value="v"/>\n  </bean>\n'
    _, v, cands = setup(tmp_path, extra={f"{SUP}/P1.java": p1, f"{SUP}/R1.java": r1}, bean=bean)
    cand = cands["com.example.shop.support.P1"]
    assert cand.beans == () and "com.example.shop.support.R1" not in cands
    answer = "package com.example.shop.support;\n\npublic class P1 {\n    protected String x;\n}\n"
    assert judge(v, cand, {cand.path: answer}) == [kept("P1", "setX")]
