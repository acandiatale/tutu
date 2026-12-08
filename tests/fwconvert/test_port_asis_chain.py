"""The as-is side of the bean check is read from the as-is files (docs/INTERFACES.md "v2.1z-dp", part 3): when a
superclass that is itself a candidate was rewritten earlier in the step, the as-is class still had what that
superclass declared before the rewrite."""
from __future__ import annotations

import shutil
from pathlib import Path

from test_recarry import REPO, RULES, framework_repo, options

from sbmig.fwconvert import port
from sbmig.fwconvert.pipeline import recarry

SUP = "src/main/java/com/example/shop/support"
P1 = "com.example.shop.support.P1"
Q1 = "com.example.shop.support.Q1"
P1_ASIS = ("package com.example.shop.support;\n\nimport com.example.fw.core.FwStrings;\n\npublic class P1 {\n"
           "    protected String x;\n\n    public void setX(String x) { this.x = FwStrings.mask(x, 1); }\n}\n")
Q1_ASIS = ("package com.example.shop.support;\n\nimport com.example.fw.core.FwStrings;\n\npublic class Q1 extends P1 {\n"
           "    public String show() { return FwStrings.mask(x, 0); }\n}\n")
P1_KEEPS = "package com.example.shop.support;\n\npublic class P1 {\n    protected String x;\n\n" \
           "    public void setX(String x) { this.x = x; }\n}\n"
P1_DROPS = "package com.example.shop.support;\n\npublic class P1 {\n    protected String x;\n}\n"
Q1_SAME = "package com.example.shop.support;\n\npublic class Q1 extends P1 {\n    public String show() { return x; }\n}\n"
Q1_LIBRARY = ("package com.example.shop.support;\n\npublic class Q1 extends java.util.Observable {\n"
              "    public String show() { return \"\"; }\n}\n")
BEAN = '  <bean id="q1" class="com.example.shop.support.Q1">\n    <property name="x" value="v"/>\n  </bean>\n'
PROPERTY = ("bean q1 in src/main/resources/applicationContext.xml: property x needs a public method setX with exactly one "
            "parameter, not static, declared in the class or in a superclass that is part of your answer or of the "
            "project")


def setup(tmp_path: Path):
    view = tmp_path / "view"
    shutil.copytree(REPO / "fixtures/projects/fw-convert-beans", view)
    (view / SUP / "P1.java").write_text(P1_ASIS, encoding="utf-8")
    (view / SUP / "Q1.java").write_text(Q1_ASIS, encoding="utf-8")
    ctx = view / "src/main/resources/applicationContext.xml"
    ctx.write_text(ctx.read_text(encoding="utf-8").replace("</beans>", BEAN + "</beans>"), encoding="utf-8")
    first = recarry(view, RULES, options(framework_repo(tmp_path / "repo")), scratch=tmp_path / "s")
    assert first.errors == []
    v = port.View(view, first)
    cands = {c.name: c for c in port.candidates(view, first)}
    assert not cands[P1].beans and [b.name for b in cands[Q1].beans] == ["q1"]
    return v, cands


def judge(tmp_path: Path, p1: str | None, q1: str) -> list[str]:
    v, cands = setup(tmp_path)
    if p1 is not None:
        assert v.put(cands[P1], {cands[P1].path: p1}) == []
    assert v.put(cands[Q1], {cands[Q1].path: q1}) == []
    return port.bean_mismatch(v, cands[Q1])


def test_a_rewritten_superclass_that_dropped_the_setter_under_an_unchanged_extends_is_refused(tmp_path):
    assert judge(tmp_path, P1_DROPS, Q1_SAME) == [PROPERTY]


def test_a_rewritten_superclass_that_dropped_the_setter_and_a_library_base_is_refused(tmp_path):
    assert judge(tmp_path, P1_DROPS, Q1_LIBRARY) == [PROPERTY]


def test_a_rewritten_superclass_that_keeps_the_setter_is_taken(tmp_path):
    assert judge(tmp_path, P1_KEEPS, Q1_SAME) == []


def test_an_as_is_superclass_under_an_unchanged_extends_is_taken(tmp_path):
    assert judge(tmp_path, None, Q1_SAME) == []


def test_an_as_is_superclass_left_for_a_library_base_without_the_setter_is_refused(tmp_path):
    assert judge(tmp_path, None, Q1_LIBRARY) == [PROPERTY]


def test_a_helper_the_step_added_does_not_exist_for_the_as_is_side(tmp_path):
    v, cands = setup(tmp_path)
    helper = "package com.example.shop.support;\n\npublic class XBase {\n    public void setX(String x) { }\n}\n"
    p1 = P1_DROPS.replace("public class P1 {", "public class P1 extends XBase {")
    assert v.put(cands[P1], {cands[P1].path: p1, "com/example/shop/support/XBase.java": helper}) == []
    supers = port._Supers(v.root, original=v.original, added=[r for rs in v.ported().values() for r in rs[1:]])
    assert supers._exact("com.example.shop.support", "XBase") is None
    assert port._Supers(v.root)._exact("com.example.shop.support", "XBase") is not None
    # the answer's side sees the helper: Q1 unchanged inherits setX through P1 and XBase
    assert v.put(cands[Q1], {cands[Q1].path: Q1_SAME}) == []
    assert port.bean_mismatch(v, cands[Q1]) == []
