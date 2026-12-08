"""The generated application's own component scan in the carry (docs/INTERFACES.md "v2.1z-dp", part 3): a carried
stereotyped class under the generated application's package is registered (no not-scanned row); when only that scan
registers it and a kept carried bean definition defines the same class under another name, one row
class:registered-twice names it. With the package unknown the rows are those of v2.1z-do."""
from __future__ import annotations

import shutil
from pathlib import Path

from test_recarry import REPO, RULES, framework_repo, options

from sbmig.fwconvert import carry, ctxcarry, port
from sbmig.fwconvert import owncarry as oc
from sbmig.fwconvert.datasource import scan_datasource
from sbmig.fwconvert.inventory import scan_tree
from sbmig.fwconvert.pipeline import recarry

GEN = "com.example.shop.shopApp"                    # the generated application's package for this fixture
SENDER = f"{GEN}.notify.NoticeSender"
SENDER_FILE = "src/main/java/com/example/shop/shopApp/notify/NoticeSender.java"
SENDER_SRC = """package com.example.shop.shopApp.notify;

import org.springframework.stereotype.Component;

@Component
public class NoticeSender {
    private String channel;

    public void setChannel(String channel) {
        this.channel = channel;
    }
}
"""
CTX = "src/main/resources/applicationContext.xml"


def view_with(tmp_path: Path, *, source: str = SENDER_SRC, beans: str = "", scan: str = "") -> Path:
    view = tmp_path / "view"
    shutil.copytree(REPO / "fixtures/projects/fw-convert-beans", view)
    (view / SENDER_FILE).parent.mkdir(parents=True)
    (view / SENDER_FILE).write_text(source, encoding="utf-8")
    ctx = view / CTX
    text = ctx.read_text(encoding="utf-8")
    ctx.write_text(text.replace("</beans>", scan + beans + "</beans>"), encoding="utf-8")
    return view


def rows_of(rec, name: str = SENDER) -> list[tuple[str, str, str]]:
    return [(r.why, r.file, r.ref) for r in rec.result.context.rows if r.kind == "class" and r.name == name]


def carry_of(tmp_path: Path, view: Path, tag: str = "s"):
    rec = recarry(view, RULES, options(framework_repo(tmp_path / f"repo-{tag}")), scratch=tmp_path / tag)
    assert rec.errors == []
    return rec


DEST = f"shopApp-boot/{SENDER_FILE}"
MAIL = '  <bean id="mailNotice" class="com.example.shop.shopApp.notify.NoticeSender">\n' \
       '    <property name="channel" value="mail"/>\n  </bean>\n'


def test_a_class_scanned_by_the_generated_app_and_defined_in_xml_under_another_name_is_named(tmp_path):
    rec = carry_of(tmp_path, view_with(tmp_path, beans=MAIL))
    assert SENDER in rec.result.own.carried
    assert rows_of(rec) == [("registered-twice", DEST, "mailNotice")]
    # it is a notice about a class in the result: not counted as left
    counts = {carry.count_key(r): 1 for r in rec.result.context.rows if r.name == SENDER}
    assert carry.left_count(1, counts) == 0


def test_two_definitions_are_named_together_sorted(tmp_path):
    second = MAIL.replace("mailNotice", "smsNotice").replace('"mail"', '"sms"')
    rec = carry_of(tmp_path, view_with(tmp_path, beans=MAIL + second))
    assert rows_of(rec) == [("registered-twice", DEST, "mailNotice, smsNotice")]


def test_a_stereotyped_class_under_the_generated_package_without_xml_has_no_row(tmp_path):
    rec = carry_of(tmp_path, view_with(tmp_path))
    assert SENDER in rec.result.own.carried and rows_of(rec) == []


def test_a_class_outside_the_generated_package_without_a_carried_scan_is_still_not_scanned(tmp_path):
    rec = carry_of(tmp_path, view_with(tmp_path, beans=MAIL))
    audit = [(r.why, r.ref) for r in rec.result.context.rows if r.name == "com.example.shop.extra.AuditTrail"]
    assert audit == [("not-scanned", "@Component")]


def test_a_class_a_carried_component_scan_covers_has_no_row(tmp_path):
    scan = f'  <context:component-scan base-package="{GEN}.notify"/>\n'
    rec = carry_of(tmp_path, view_with(tmp_path, beans=MAIL, scan=scan))
    assert rows_of(rec) == []


def test_a_definition_under_the_scan_name_is_one_bean_and_no_row(tmp_path):
    same = MAIL.replace("mailNotice", "noticeSender")
    rec = carry_of(tmp_path, view_with(tmp_path, beans=same))
    assert rows_of(rec) == []
    named = SENDER_SRC.replace("@Component\n", '@Component("mailNotice")\n')
    rec = carry_of(tmp_path, view_with(tmp_path / "b", source=named, beans=MAIL), tag="s2")
    assert rows_of(rec) == []


def test_a_definition_the_carry_removes_is_no_row(tmp_path):
    removed = MAIL.replace('<property name="channel" value="mail"/>',
                           '<property name="channel" value="com.example.fw.core.FwResult"/>')
    rec = carry_of(tmp_path, view_with(tmp_path, beans=removed))
    assert [r.why for r in rec.result.context.rows if r.name == "mailNotice"] == ["framework-class"]
    assert rows_of(rec) == []


def test_with_the_package_unknown_the_rows_are_those_of_before(tmp_path):
    view = view_with(tmp_path, beans=MAIL)
    first = carry_of(tmp_path, view)
    own, fw = first.result.own, first.result.framework_types
    ds = scan_datasource(view, scan_tree(view, RULES).db_config, RULES)
    taken = frozenset(first.taken) | frozenset(own.carried.values())
    before = ctxcarry.carry_context(view, own, fw, ds, boot_module="shopApp-boot", taken=taken)
    known = ctxcarry.carry_context(view, own, fw, ds, boot_module="shopApp-boot", taken=taken, app_package=GEN)
    # the definition makes it a bean through the XML: no not-scanned row, also with the package unknown
    assert [(r.why, r.ref) for r in before.rows if r.name == SENDER] == []
    assert [(r.why, r.ref) for r in known.rows if r.name == SENDER] == [("registered-twice", "mailNotice")]
    # everything else is the same, byte for byte (the fixture's own class of that shape changes like the sender)
    flips = {SENDER, "com.example.shop.shopApp.support.ShopClock"}
    assert [r for r in before.rows if r.name not in flips] == [r for r in known.rows if r.name not in flips]
    assert [(f.path, f.data) for f in before.files] == [(f.path, f.data) for f in known.files]
    assert before.imports == known.imports and before.counts == known.counts


def test_the_row_appears_in_a_recarry_after_the_class_is_ported(tmp_path):
    uses_fw = SENDER_SRC.replace("import org.springframework.stereotype.Component;",
                                 "import org.springframework.stereotype.Component;\nimport com.example.fw.core.FwResult;")
    view = view_with(tmp_path, source=uses_fw, beans=MAIL)
    first = carry_of(tmp_path, view, "s1")
    assert first.result.own.left[SENDER].why == "uses-framework" and rows_of(first) == []
    v = port.View(view, first)
    cand = {c.name: c for c in port.candidates(view, first)}[SENDER]
    assert v.put(cand, {cand.path: SENDER_SRC}) == []
    now = carry_of(tmp_path, view, "s2")
    assert rows_of(now) == [("registered-twice", DEST, "mailNotice")]


def test_scan_name_reads_the_stereotype_value_only():
    def name(src: str) -> str:
        unit = oc.parse_unit("a/X.java", src)
        return oc.scan_name(unit, oc.stereotype_of(unit))
    head = "package a;\nimport org.springframework.stereotype.*;\nimport org.springframework.context.annotation.Scope;\n"
    assert name(head + "@Component\nclass X {}") == "x"
    assert name(head + '@Component("mail")\nclass X {}') == "mail"
    assert name(head + '@Service(value = "svc")\nclass X {}') == "svc"
    assert name(head + '@Scope("prototype")\n@Component\nclass X {}') == "x"
    assert name(head + "@Component\nclass URLMaker {}") == "URLMaker"


def test_registered_twice_is_a_notice_like_not_scanned():
    assert "registered-twice" in carry.WHY[carry.KIND_CLASS]
    assert carry.IN_RESULT == (carry.NOT_SCANNED, carry.REGISTERED_TWICE)
    assert carry.left_count(3, {"class:registered-twice": 1, "class:not-scanned": 1, "class:uses-framework": 1}) == 1
    assert "registered-twice" not in carry.left_line(2, {"class:registered-twice": 1, "class:uses-framework": 1})
    assert oc.withheld_why("registered-twice") == "port-failed"


# ---- a scan name that is not known, abstract definitions ---------------------------------------


def with_annotation(tmp_path: Path, annotation: str, beans: str, tag: str):
    src = SENDER_SRC.replace("import org.springframework.stereotype.Component;",
                             "import org.springframework.stereotype.Component;\n"
                             "import org.springframework.stereotype.Service;").replace("@Component\n", annotation + "\n")
    return carry_of(tmp_path, view_with(tmp_path / tag, source=src, beans=beans), tag=f"scratch-{tag}")


def test_a_constant_as_the_scan_name_gives_no_row(tmp_path):
    rec = with_annotation(tmp_path, "@Component(Names.SENDER)", MAIL, "a")
    assert rec.result.own.scan_names[SENDER] == "" and rows_of(rec) == []


def test_a_concatenated_scan_name_gives_no_row(tmp_path):
    rec = with_annotation(tmp_path, '@Component(value = "mail" + "Notice")', MAIL, "a")
    assert rows_of(rec) == []


def test_an_abstract_definition_only_gives_no_row(tmp_path):
    abstract = MAIL.replace('class="', 'abstract="true" class="')
    assert rows_of(with_annotation(tmp_path, "@Component", abstract, "a")) == []


def test_abstract_and_concrete_definitions_name_only_the_concrete_one(tmp_path):
    abstract = MAIL.replace('class="', 'abstract="true" class="')
    concrete = MAIL.replace("mailNotice", "smsNotice")
    assert rows_of(with_annotation(tmp_path, "@Component", abstract + concrete, "a")) == [
        ("registered-twice", DEST, "smsNotice")]


def test_two_registering_annotations_give_no_row(tmp_path):
    rec = with_annotation(tmp_path, '@Component("first")\n@Service("second")', MAIL, "a")
    assert rec.result.own.scan_names[SENDER] == "" and rows_of(rec) == []


def test_a_value_argument_equal_to_the_definition_gives_no_row(tmp_path):
    same = MAIL.replace("mailNotice", "x")
    assert rows_of(with_annotation(tmp_path, '@Service(value = "x")', same, "a")) == []


def test_an_explicit_name_other_than_the_definition_gives_a_row(tmp_path):
    other = MAIL.replace("mailNotice", "y")
    assert rows_of(with_annotation(tmp_path, '@Component("x")', other, "a")) == [("registered-twice", DEST, "y")]


def test_scan_name_cases():
    def name(annotation: str) -> str:
        src = f"package a;\nimport org.springframework.stereotype.*;\n{annotation}\nclass Sender {{}}"
        unit = oc.parse_unit("a/Sender.java", src)
        return oc.scan_name(unit, oc.stereotype_of(unit))
    assert name("@Component") == "sender"
    assert name("@Component()") == "sender"
    assert name('@Component("")') == "sender"
    assert name('@Component("mail")') == "mail"
    assert name('@Component(value = "mail")') == "mail"
    assert name('@Component(value = "mail", other = "x")') == "mail"
    assert name("@Component(Names.X)") == ""
    assert name('@Component("a" + "b")') == ""
    assert name('@Component("""\n  mail""")') == ""
    assert name('@Component("first") @Service("second")') == ""


# ---- a class outside every scan that a kept definition defines ---------------------------------

OUT = "com.example.shop.other.EpsOut"
OUT_FILE = "src/main/java/com/example/shop/other/EpsOut.java"
OUT_SRC = ("package com.example.shop.other;\n\nimport org.springframework.stereotype.Component;\n\n"
           "@Component\npublic class EpsOut {\n}\n")
OUT_BEAN = '  <bean id="epsOut" class="com.example.shop.other.EpsOut"/>\n'


def out_view(tmp_path: Path, beans: str = "", dispatcher: str = "") -> Path:
    view = view_with(tmp_path)
    (view / OUT_FILE).parent.mkdir(parents=True)
    (view / OUT_FILE).write_text(OUT_SRC, encoding="utf-8")
    ctx = view / CTX
    ctx.write_text(ctx.read_text(encoding="utf-8").replace("</beans>", beans + "</beans>"), encoding="utf-8")
    if dispatcher:
        web = view / "WebContent/WEB-INF/dispatcher-servlet.xml"
        web.write_text(web.read_text(encoding="utf-8").replace("</beans>", dispatcher + "</beans>"), encoding="utf-8")
    return view


def test_a_class_outside_every_scan_with_a_kept_definition_has_no_row(tmp_path):
    rec = carry_of(tmp_path, out_view(tmp_path, OUT_BEAN))
    assert OUT in rec.result.own.carried and rows_of(rec, OUT) == []


def test_a_definition_inside_a_profile_counts(tmp_path):
    profile = f'  <beans profile="dev">\n  {OUT_BEAN}  </beans>\n'
    assert rows_of(carry_of(tmp_path, out_view(tmp_path, profile)), OUT) == []


def test_only_an_abstract_definition_keeps_the_not_scanned_row(tmp_path):
    abstract = OUT_BEAN.replace('class="', 'abstract="true" class="')
    rec = carry_of(tmp_path, out_view(tmp_path, abstract))
    assert [(why, ref) for why, _f, ref in rows_of(rec, OUT)] == [("not-scanned", "@Component")]


def test_no_definition_keeps_the_not_scanned_row(tmp_path):
    rec = carry_of(tmp_path, out_view(tmp_path))
    assert [why for why, _f, _r in rows_of(rec, OUT)] == ["not-scanned"]


def test_a_definition_in_a_context_file_that_is_not_carried_keeps_the_row(tmp_path):
    rec = carry_of(tmp_path, out_view(tmp_path, dispatcher=OUT_BEAN))
    assert [why for why, _f, _r in rows_of(rec, OUT)] == ["not-scanned"]


def test_with_the_package_unknown_the_definition_rule_holds(tmp_path):
    view = out_view(tmp_path, OUT_BEAN)
    first = carry_of(tmp_path, view)
    own, fw = first.result.own, first.result.framework_types
    ds = scan_datasource(view, scan_tree(view, RULES).db_config, RULES)
    taken = frozenset(first.taken) | frozenset(own.carried.values())
    unknown = ctxcarry.carry_context(view, own, fw, ds, boot_module="shopApp-boot", taken=taken)
    assert [r for r in unknown.rows if r.name == OUT] == []
    assert [(r.why, r.ref) for r in unknown.rows if r.name == "com.example.shop.extra.AuditTrail"] == [
        ("not-scanned", "@Component")]


def test_the_fixture_keeps_its_two_class_notices(tmp_path):
    rec = recarry(REPO / "fixtures/projects/fw-convert-beans", RULES, options(framework_repo(tmp_path / "repo")),
                  scratch=tmp_path / "s")
    assert [(r.name, r.why) for r in rec.result.context.rows if r.kind == "class"] == [
        ("com.example.shop.extra.AuditTrail", "not-scanned"),
        ("com.example.shop.shopApp.support.ShopClock", "registered-twice")]


# ---- registering annotations as the stereotype rule sees them; factory-bean definitions ---------


def test_an_annotation_inside_another_annotations_argument_is_no_annotation(tmp_path):
    rec = with_annotation(tmp_path, '@Deprecated(since = "@Component")\n@Service("s4")', MAIL, "a")
    assert rec.result.own.scan_names[SENDER] == "s4"
    assert rows_of(rec) == [("registered-twice", DEST, "mailNotice")]


def test_an_own_annotation_with_a_stereotype_name_is_not_a_second_registering_one(tmp_path):
    rec = with_annotation(tmp_path, '@com.example.shop.ann.Controller\n@Service("s5")', MAIL, "a")
    assert rec.result.own.scan_names[SENDER] == "s5"
    assert rows_of(rec) == [("registered-twice", DEST, "mailNotice")]


def test_a_simple_stereotype_name_imported_from_elsewhere_is_not_registering():
    src = ("package a;\nimport org.springframework.stereotype.Service;\nimport com.example.ann.Controller;\n"
           '@Controller\n@Service("s6")\nclass Sender {}')
    unit = oc.parse_unit("a/Sender.java", src)
    assert oc.stereotype_of(unit) == "@Service" and oc.scan_name(unit, "@Service") == "s6"


def test_a_factory_bean_definition_does_not_make_a_bean_of_its_class(tmp_path):
    fb = '  <bean id="n3" factory-bean="cacheWarmer" factory-method="toString" class="com.example.shop.other.EpsOut"/>\n'
    rec = carry_of(tmp_path, out_view(tmp_path, fb))
    assert not [r for r in rec.result.context.rows if r.name == "n3"]       # the definition is kept
    assert [why for why, _f, _r in rows_of(rec, OUT)] == ["not-scanned"]


def test_a_static_factory_method_definition_still_counts(tmp_path):
    static = '  <bean id="n4" factory-method="create" class="com.example.shop.other.EpsOut"/>\n'
    assert rows_of(carry_of(tmp_path, out_view(tmp_path, static)), OUT) == []


def test_a_scanned_class_with_only_a_factory_bean_definition_has_no_registered_twice_row(tmp_path):
    fb = ('  <bean id="mailNotice" factory-bean="cacheWarmer" factory-method="toString" '
          'class="com.example.shop.shopApp.notify.NoticeSender"/>\n')
    rec = carry_of(tmp_path, view_with(tmp_path, beans=fb))
    assert not [r for r in rec.result.context.rows if r.name == "mailNotice"]   # the definition is kept
    assert rows_of(rec) == []
