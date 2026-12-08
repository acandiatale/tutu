"""port.candidates, port.View, port.still_uses and port.bean_mismatch on a copy of fw-convert-beans
(docs/INTERFACES.md "v2.1z-dp", part 3): the candidates in ask order with their bean facts (names and counts only),
the placement rules of View.put (all or nothing), View.drop putting the as-is bytes back, and the two answer checks."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from test_recarry import REPO, RULES, framework_repo, options

from sbmig.fwconvert import port
from sbmig.fwconvert.pipeline import recarry

MASK = "com.example.shop.support.MaskingService"
REPORTER = "com.example.shop.support.FwAwareReporter"

CLEAN_MASK = '''package com.example.shop.support;

public class MaskingService {
    private int keep = 2;

    public void setKeep(int keep) {
        this.keep = keep;
    }

    public MaskResult mask(String s) {
        return MaskResult.ok(s);
    }
}
'''
HELPER = '''package com.example.shop.support;

public record MaskResult(boolean ok, String value) {
    public static MaskResult ok(String value) {
        return new MaskResult(true, value);
    }
}
'''


def tree(tmp_path: Path) -> tuple[Path, object, object]:
    view = tmp_path / "view"
    shutil.copytree(REPO / "fixtures/projects/fw-convert-beans", view)
    opts = options(framework_repo(tmp_path / "repo"))
    first = recarry(view, RULES, opts, scratch=tmp_path / "s-first")
    assert first.errors == []
    return view, first, opts


def snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_candidates_in_ask_order_with_bean_facts(tmp_path):
    view, first, _ = tree(tmp_path)
    cands = port.candidates(view, first)
    assert [c.name for c in cands] == [REPORTER, MASK]
    mask = cands[1]
    assert mask.file == "src/main/java/com/example/shop/support/MaskingService.java"
    assert mask.source_root == "src/main/java" and mask.path == "com/example/shop/support/MaskingService.java"
    assert mask.size == (view / mask.file).stat().st_size
    assert mask.framework_types == ("com.example.fw.core.FwResult", "com.example.fw.core.FwStrings")
    assert [b.as_dict() for b in mask.beans] == [{
        "file": "src/main/resources/applicationContext.xml", "name": "maskingService", "properties": ["keep"],
        "constructor_args": 0, "init_method": "", "destroy_method": "", "factory_method": "",
        "constructor_names": [], "lookup_methods": [], "class": MASK, "factory_bean": ""}]


def test_bean_facts_hold_names_and_counts_never_a_value(tmp_path):
    view, first, _ = tree(tmp_path)
    ctx = view / "src/main/resources/applicationContext.xml"
    text = ctx.read_text(encoding="utf-8")
    secret = "S3CR3T-VALUE"
    text = text.replace('<bean id="maskingService" class="com.example.shop.support.MaskingService"',
                        '<bean id="maskingService" class="com.example.shop.support.MaskingService" '
                        f'init-method="start" p:mode="{secret}" c:size="{secret}"', 1)
    text = text.replace('xmlns:p="http://www.springframework.org/schema/p"',
                        'xmlns:p="http://www.springframework.org/schema/p" '
                        'xmlns:c="http://www.springframework.org/schema/c"', 1)
    ctx.write_text(text, encoding="utf-8")
    first = recarry(view, RULES, options(framework_repo(tmp_path / "repo2")), scratch=tmp_path / "s2")
    mask = next(c for c in port.candidates(view, first) if c.name == MASK)
    fact = mask.beans[0]
    assert fact.init_method == "start" and "mode" in fact.properties and fact.constructor_args == 1
    assert secret not in repr(mask)


def test_ask_order_puts_the_referred_candidate_first_and_breaks_cycles_by_name():
    refs = {"b.B": ("a.A",), "a.A": (), "c.C": ("d.D",), "d.D": ("c.C",), "e.E": ("b.B",)}
    # a ready candidate goes before a cycle is broken; the cycle is broken at the smallest name
    assert port._ask_order(sorted(refs), refs) == ["a.A", "b.B", "e.E", "c.C", "d.D"]
    assert port._ask_order(["x.Z", "x.Y"], {"x.Z": (), "x.Y": ("x.Z",)}) == ["x.Z", "x.Y"]


def test_put_writes_the_class_and_a_helper_and_drop_puts_the_as_is_bytes_back(tmp_path):
    view, first, _ = tree(tmp_path)
    before = snapshot(view)
    v = port.View(view, first)
    mask = next(c for c in port.candidates(view, first) if c.name == MASK)
    helper = "com/example/shop/support/MaskResult.java"
    assert v.put(mask, {mask.path: CLEAN_MASK, helper: HELPER}) == []
    assert (view / mask.file).read_text() == CLEAN_MASK
    assert (view / "src/main/java" / helper).read_text() == HELPER
    assert v.ported() == {MASK: [mask.file, f"src/main/java/{helper}"]}
    assert v.original(mask.file) == before[mask.file]
    assert port.still_uses(v, mask, first) == [] and port.bean_mismatch(v, mask) == []
    # a second answer replaces the first one, helpers included
    assert v.put(mask, {mask.path: CLEAN_MASK.replace("MaskResult", "String").replace("String.ok(s)", "s")}) == []
    assert not (view / "src/main/java" / helper).exists()
    assert v.original(mask.file) == before[mask.file]
    assert v.drop(MASK) == []
    assert snapshot(view) == before and v.ported() == {}


@pytest.mark.parametrize("files, problem", [
    ({}, "the answer holds no file"),
    ({"com/example/shop/support/Other.java": HELPER}, "the class file com/example/shop/support/MaskingService.java"),
    ({"com/example/shop/support/MaskingService.java": CLEAN_MASK.replace("package com.example.shop.support;",
                                                                         "package com.example.shop.other;")},
     "declares package com.example.shop.other"),
    ({"com/example/shop/support/MaskingService.java": CLEAN_MASK.replace("class MaskingService", "class Masker")},
     "declares no type named MaskingService"),
    ({"com/example/shop/support/MaskingService.java": CLEAN_MASK,
      "com/example/shop/util/PriceUtil.java": HELPER.replace("support", "util").replace("MaskResult", "PriceUtil")},
     "exists already"),
    ({"com/example/shop/support/MaskingService.java": CLEAN_MASK,
      "com/example/fw/core/Shim.java": "package com.example.fw.core;\npublic class Shim {}\n"},
     "a package the framework owns"),
    ({"com/example/shop/support/MaskingService.java": CLEAN_MASK,
      "com/example/shop/shopApp/Shim.java": "package com.example.shop.shopApp;\npublic class Shim {}\n"},
     "the generated package"),
    ({"com/example/shop/support/MaskingService.java": CLEAN_MASK,
      "../evil/Evil.java": "package evil;\npublic class Evil {}\n"}, "not a relative .java path"),
    ({"com/example/shop/support/MaskingService.java": CLEAN_MASK,
      "/abs/Evil.java": "package abs;\npublic class Evil {}\n"}, "not a relative .java path"),
    ({"com/example/shop/support/MaskingService.java": CLEAN_MASK + "\ud800"}, "cannot be written as UTF-8"),
])
def test_put_refuses_a_bad_answer_and_writes_nothing(tmp_path, files, problem):
    view, first, _ = tree(tmp_path)
    before = snapshot(view)
    v = port.View(view, first)
    mask = next(c for c in port.candidates(view, first) if c.name == MASK)
    problems = v.put(mask, files)
    assert problems and any(problem in p for p in problems), problems
    assert snapshot(view) == before and v.ported() == {}


def test_put_refuses_a_helper_whose_result_path_is_taken(tmp_path):
    view, first, _ = tree(tmp_path)
    v = port.View(view, first)
    mask = next(c for c in port.candidates(view, first) if c.name == MASK)
    # a page controller or a generated file holds this result path in the first carry
    taken = sorted(p for p in first.taken if p.endswith(".java") and "/src/main/java/com/example/shop/" in p)[0]
    rel = taken.split("/src/main/java/", 1)[1]
    pkg, name = rel.rsplit("/", 1)
    text = f"package {pkg.replace('/', '.')};\npublic class {name[:-5]} {{}}\n"
    problems = v.put(mask, {mask.path: CLEAN_MASK, rel: text})
    assert problems and ("is taken" in problems[0] or "generated package" in problems[0]), problems


def test_put_is_all_or_nothing_when_a_write_fails(tmp_path, monkeypatch):
    view, first, _ = tree(tmp_path)
    before = snapshot(view)
    v = port.View(view, first)
    mask = next(c for c in port.candidates(view, first) if c.name == MASK)
    real = port._Writes.create

    def fail(self, rel, data):
        raise OSError("disk full")
    monkeypatch.setattr(port._Writes, "create", fail)
    problems = v.put(mask, {mask.path: CLEAN_MASK, "com/example/shop/support/MaskResult.java": HELPER})
    assert problems == ["the view could not be written (OSError)"]
    assert snapshot(view) == before and v.ported() == {}
    monkeypatch.setattr(port._Writes, "create", real)


def test_still_uses_names_the_framework_types_and_the_left_classes(tmp_path):
    view, first, _ = tree(tmp_path)
    v = port.View(view, first)
    cands = {c.name: c for c in port.candidates(view, first)}
    mask = cands[MASK]
    dirty = CLEAN_MASK.replace("public class MaskingService {",
                               "public class MaskingService {\n    com.example.fw.core.FwStrings s;\n"
                               "    FwAwareReporter r;")
    assert v.put(mask, {mask.path: dirty, "com/example/shop/support/MaskResult.java": HELPER}) == []
    assert port.still_uses(v, mask, first) == ["com.example.fw.core.FwStrings", REPORTER]


def test_a_refers_to_left_class_counts_only_while_its_reference_is_left(tmp_path):
    view, first, _ = tree(tmp_path)
    v = port.View(view, first)
    cands = {c.name: c for c in port.candidates(view, first)}
    mask = cands[MASK]
    # ReportPrinter is left only because it refers to MaskingService
    printer = "com.example.shop.support.ReportPrinter"
    assert first.result.own.left[printer].why == "refers-to-left"
    uses_printer = CLEAN_MASK.replace("public class MaskingService {",
                                      "public class MaskingService {\n    ReportPrinter printer;")
    assert v.put(mask, {mask.path: uses_printer, "com/example/shop/support/MaskResult.java": HELPER}) == []
    assert port.still_uses(v, mask, first) == []
    # while MaskingService is not ported, a class that uses ReportPrinter still refers to a left class
    reporter = cands[REPORTER]
    text = (view / reporter.file).read_text().replace("import com.example.fw.core.FwResult;\n", "")
    text = "package com.example.shop.support;\n\npublic class FwAwareReporter {\n    ReportPrinter p;\n}\n"
    assert v.drop(MASK) == []
    assert v.put(reporter, {reporter.path: text}) == []
    assert port.still_uses(v, reporter, first) == [printer]


def test_bean_mismatch_names_what_the_definitions_need(tmp_path):
    view, first, _ = tree(tmp_path)
    v = port.View(view, first)
    mask = next(c for c in port.candidates(view, first) if c.name == MASK)
    no_setter = CLEAN_MASK.replace("setKeep", "useKeep")
    assert v.put(mask, {mask.path: no_setter, "com/example/shop/support/MaskResult.java": HELPER}) == []
    assert port.bean_mismatch(v, mask) == [
        "bean maskingService in src/main/resources/applicationContext.xml: property keep needs a public method "
        "setKeep with exactly one parameter, not static, declared in the class or in a superclass that is part of "
        "your answer or of the project",
        "MaskingService must keep a public method setKeep with one parameter: its original declares it and the port "
        "keeps the setters of a class that is defined as a bean; declare it in the class or in a superclass that is "
        "part of your answer or of the project; the parameter's type may change"]


def findings(code: str, fact: port.BeanFact, key: str = "X") -> list[tuple[str, str]]:
    return port._findings(port._declarations(code), key, fact)


def test_bean_mismatch_constructors_methods_and_inherited_members():
    fact = port.BeanFact(file="a.xml", name="x", properties=("name", "inner.size"), constructor_args=2,
                         init_method="start", destroy_method="stop")
    code = ("class X extends Base { X(int a) {} X(String a, java.util.Map<String, Integer> b) {} "
            "public void setName(String n) {} Inner getInner() { return null; } void start() {} void stop() {} }")
    assert findings(code, fact) == []
    bare = "class X extends Base { X(int a) {} }"
    assert findings(bare, fact) == [("property", "name"), ("getter", "inner.size"),
                                    ("init-method", "start"), ("destroy-method", "stop"), ("constructor", "2")]
    assert findings("class X { X(String... a) {} }", port.BeanFact("a", "x", constructor_args=3)) == []
    assert findings("record X(int a, int b) {}", port.BeanFact("a", "x", constructor_args=2)) == []
    assert findings("class X { X() {} }", port.BeanFact("a", "x", constructor_args=1, factory_method="of")) == [
        ("factory-method", "of")]
    assert port._extends("class X extends Base<T> implements Y {", "X") == "Base<T>"


def test_bean_mismatch_ignores_a_member_the_as_is_class_did_not_declare_either(tmp_path):
    view, first, _ = tree(tmp_path)
    v = port.View(view, first)
    mask = next(c for c in port.candidates(view, first) if c.name == MASK)
    inherited = port.BeanFact(file="src/main/resources/applicationContext.xml", name="maskingService",
                              properties=("keep", "fromBase"))
    cand = port.Candidate(mask.name, mask.file, mask.source_root, mask.size, beans=(inherited,))
    assert v.put(cand, {mask.path: CLEAN_MASK, "com/example/shop/support/MaskResult.java": HELPER}) == []
    assert port.bean_mismatch(v, cand) == []
    # a changed extends clause to a class of a library: the member may be inherited from it, not judged
    changed_base = CLEAN_MASK.replace("public class MaskingService {", "public class MaskingService extends Thread {")
    assert v.put(cand, {mask.path: changed_base, "com/example/shop/support/MaskResult.java": HELPER}) == []
    assert port.bean_mismatch(v, cand) == []


def test_class_target_gives_a_carried_or_left_class_for_an_adapt(tmp_path):
    view, first, _ = tree(tmp_path)
    t = port.class_target(view, first, "com.example.shop.support.ReportPrinter")
    assert t is not None and t.file == "src/main/java/com/example/shop/support/ReportPrinter.java"
    carried = port.class_target(view, first, "com.example.shop.util.PriceUtil")
    assert carried is not None and carried.path == "com/example/shop/util/PriceUtil.java"
    assert port.class_target(view, first, "com.example.Nope") is None
