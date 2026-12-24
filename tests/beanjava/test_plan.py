"""Edit plan (contract v2.1z-dv part 4), blame and counts (parts 5 and 6)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from sbmig.beanjava import COUNT_KEYS, Answer, blame, compile_problems, counts, plan_edits, survey
from sbmig.beanjava.plan import cut_span
from tests.beanjava._project import APP, PKG, RES, app_text, beans, cfg, project, xml_path


def java_for(f, beans_=None) -> str:
    names = beans_ if beans_ is not None else [e.names[0] for e in f.offered]
    methods = "".join(f'    @Bean(name = "{n}")\n    public Object m{i}() {{ return new Object(); }}\n'
                      for i, n in enumerate(names))
    return (f"package {PKG};\n\nimport org.springframework.context.annotation.Bean;\n"
            "import org.springframework.context.annotation.Configuration;\n\n"
            f"@Configuration\npublic class {f.target.class_name} {{\n{methods}}}\n")


def ok(f, kept=()) -> Answer:
    moved = [e.names[0] for e in f.offered if e.names[0] not in kept]
    return Answer(status="ok", files={f.target.java_path: java_for(f, moved)} if moved else {}, kept=tuple(kept))


def edits(plan):
    return {e.path: (e.kind, e.data) for e in plan.edits}


# ---- original bytes minus spans -----------------------------------------------------------------------------------

def test_the_xml_is_the_original_bytes_minus_the_moved_spans(tmp_path):
    body = ("    <!-- the order dao -->\n"
            '    <bean id="a" class="x.A"><property name="q"><value><![CDATA[select <a> from t]]></value>'
            "</property></bean>\r\n"
            "\n"
            "    <!-- stays: a namespace element -->\n"
            "    <tx:annotation-driven/>\n"
            '    <bean id="b" class="x.B"/> <bean id="c" class="x.C"/>\n'
            "    <!-- not directly above: a blank line follows -->\n"
            "\n"
            '    <bean id="d" class="x.D"/>\n')
    root = project(tmp_path / "p", {"ctx.xml": beans(body)})
    s = survey(root, [APP], cfg=cfg())
    f = s.files[0]
    plan = plan_edits(s, {f.path: ok(f, kept=("b",))})
    out = edits(plan)[f.path][1].decode("utf-8")
    expected = beans("\n"
                     "    <!-- stays: a namespace element -->\n"
                     "    <tx:annotation-driven/>\n"
                     '    <bean id="b" class="x.B"/> \n'
                     "    <!-- not directly above: a blank line follows -->\n"
                     "\n")
    assert out == expected


def test_cut_span_rules():
    data = b'<beans>\n  <!-- c -->\n  <bean id="a"/>\n  x <bean id="b"/>\n</beans>'
    a = data.index(b"<bean id=\"a\"")
    s, e = cut_span(data, a, a + len(b'<bean id="a"/>'), with_comment=True)
    assert data[s:e] == b'  <!-- c -->\n  <bean id="a"/>\n'
    b = data.index(b"<bean id=\"b\"")
    s, e = cut_span(data, b, b + len(b'<bean id="b"/>'), with_comment=True)
    assert data[s:e] == b'<bean id="b"/>'


def test_euc_kr_bytes_stay_byte_for_byte(tmp_path):
    text = beans('    <!-- 주문 -->\n    <bean id="a" class="x.A" p:t="주문"/>\n    <tx:annotation-driven/>\n')
    data = text.replace('encoding="UTF-8"', 'encoding="EUC-KR"').encode("euc-kr")
    root = project(tmp_path / "p", {"kr.xml": data})
    s = survey(root, [APP], cfg=cfg())
    f = s.files[0]
    out = edits(plan_edits(s, {f.path: ok(f)}))[f.path][1]
    cut = '    <!-- 주문 -->\n    <bean id="a" class="x.A" p:t="주문"/>\n'.encode("euc-kr")
    assert out == data.replace(cut, b"")


# ---- deletion and the application class --------------------------------------------------------------------------

@pytest.mark.parametrize("shape", ["upgrade", "restructure", "convert"])
def test_an_emptied_file_is_deleted_and_its_literal_removed_keeping_the_generated_shape(tmp_path, shape):
    root = project(tmp_path / "p", {"a.xml": beans('    <bean id="a" class="x.A"/>\n'),
                                    "b.xml": beans('    <description>d</description>\n'
                                                   '    <bean id="b" class="x.B"/>\n')}, shape=shape)
    s = survey(root, [APP], cfg=cfg())
    fb = s.file(xml_path("b.xml"))
    plan = plan_edits(s, {fb.path: ok(fb)})
    e = edits(plan)
    assert e[fb.path] == ("delete", b"")
    assert e[APP][1].decode() == app_text(["classpath:a.xml"], shape)
    fa = s.file(xml_path("a.xml"))
    plan = plan_edits(s, {fa.path: ok(fa), fb.path: ok(fb)})
    e = edits(plan)
    assert e[fa.path][0] == e[fb.path][0] == "delete"
    assert e[APP][1].decode() == app_text([], shape)
    assert [r["xml_state"] for r in plan.rows] == ["deleted", "deleted"]


def test_an_import_chain_is_deleted_bottom_up(tmp_path):
    root = project(tmp_path / "p", {
        "ctx.xml": beans('    <import resource="dao.xml"/>\n    <bean id="c" class="x.C"/>\n'),
        "dao.xml": beans('    <bean id="d" class="x.D"/>\n')}, ["classpath:ctx.xml"])
    s = survey(root, [APP], cfg=cfg())
    ctx, dao = s.files
    # the importer stays as it is: the emptied file stays with its root element
    e = edits(plan_edits(s, {dao.path: ok(dao)}))
    assert e[dao.path][0] == "write" and b"<bean id" not in e[dao.path][1] and APP not in e
    # both accepted: dao goes, its <import> goes, ctx is then empty and goes too
    e = edits(plan_edits(s, {dao.path: ok(dao), ctx.path: ok(ctx)}))
    assert e[dao.path][0] == e[ctx.path][0] == "delete"
    assert e[APP][1].decode() == app_text([])


def test_an_unresolved_location_keeps_the_emptied_file(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans('    <bean id="a" class="x.A"/>\n')},
                   ["classpath:a.xml", "classpath*:more-*.xml"])
    s = survey(root, [APP], cfg=cfg())
    f = s.files[0]
    plan = plan_edits(s, {f.path: ok(f)})
    e = edits(plan)
    assert e[f.path][0] == "write" and APP not in e
    assert plan.rows[0]["xml_state"] == "reduced"


def test_a_hand_written_application_class_keeps_the_emptied_file(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans('    <bean id="a" class="x.A"/>\n')})
    (root / APP).write_text(f'package {PKG};\n@ImportResource("classpath:a.xml")\npublic class ShopApplication {{}}\n',
                            encoding="utf-8")
    s = survey(root, [APP], cfg=cfg())
    e = edits(plan_edits(s, {s.files[0].path: ok(s.files[0])}))
    assert e[s.files[0].path][0] == "write" and APP not in e


# ---- rows, owner, take-back ----------------------------------------------------------------------------------------

def test_rows_owner_and_model_kept(tmp_path):
    root = project(tmp_path / "p", {
        "a.xml": beans('    <bean id="a" class="x.A"/>\n    <bean id="k" class="x.K"/>\n    <tx:annotation-driven/>\n'),
        "b.xml": beans('    <bean id="b" class="x.B"/>\n'),
        "c.xml": beans("    <tx:annotation-driven/>\n")})
    s = survey(root, [APP], cfg=cfg())
    fa, fb, fc = s.files
    plan = plan_edits(s, {fa.path: ok(fa, kept=("k",)), fb.path: ok(fb, kept=("b",))})
    ra, rb, rc = plan.rows
    assert ra == {"xml": fa.path, "app": APP, "state": "moved", "why": "", "xml_state": "reduced",
                  "java": [fa.target.java_path], "beans_java": ["a"],
                  "beans_xml": [{"name": "k", "why": "model-kept"},
                                {"name": "tx:annotation-driven", "why": "namespace-element"}], "by_rule": [],
                  "asks": 0}
    assert (rb["state"], rb["why"], rb["xml_state"]) == ("unchanged", "model-kept", "kept")
    assert (rc["state"], rc["why"]) == ("unchanged", "nothing-offered")
    assert plan.owner == {fa.target.java_path: fa.path}
    assert counts(plan.rows) == {"files": 3, "files_moved": 1, "files_unchanged": 2, "xml_deleted": 0,
                                 "xml_reduced": 1, "java_files": 1, "beans_java": 1, "beans_xml": 2,
                                 "beans_model_kept": 1, "elements_rule": 0}
    assert tuple(counts([])) == COUNT_KEYS


def test_an_existing_target_is_never_overwritten(tmp_path):
    taken = "src/main/java/com/example/shop/boot/WebXmlRegistrations.java"
    root = project(tmp_path / "p", {"a.xml": beans('    <bean id="a" class="x.A"/>\n')}, java={taken: "class X {}\n"})
    s = survey(root, [APP], cfg=cfg())
    f = s.files[0]
    helper = f.target.folder + "/WebXmlRegistrations.java"
    a = Answer(status="ok", files={f.target.java_path: java_for(f), helper: "class X {}\n"})
    plan = plan_edits(s, {f.path: a})
    assert plan.edits == [] and plan.rows[0]["why"] == "answer-rejected"


def test_planning_a_smaller_set_equals_planning_it_once(tmp_path):
    root = project(tmp_path / "p", {f"f{i}.xml": beans(f'    <bean id="b{i}" class="x.B"/>\n'
                                                       f'    <bean id="k{i}" class="x.K"/>\n') for i in range(3)})
    s = survey(root, [APP], cfg=cfg())
    acc = {f.path: ok(f, kept=(f"k{i}",) if i == 1 else ()) for i, f in enumerate(s.files)}
    full = plan_edits(s, acc)
    smaller = {p: a for p, a in acc.items() if p != s.files[0].path}
    again = plan_edits(s, smaller)
    fresh = plan_edits(survey(root, [APP], cfg=cfg()), smaller)
    assert again.edits == fresh.edits and again.rows == fresh.rows
    assert edits(full)[s.files[0].path][0] == "delete"
    assert s.files[0].path not in edits(again)
    # the application class: only the taken-back file's literal stays
    assert edits(again)[APP][1].decode() == app_text(["classpath:f0.xml", "classpath:f1.xml"])


def test_the_tree_is_not_read_by_plan_edits(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans('    <bean id="a" class="x.A"/>\n    <tx:annotation-driven/>\n')})
    s = survey(root, [APP], cfg=cfg())
    (root / RES / "a.xml").write_text("changed", encoding="utf-8")
    out = edits(plan_edits(s, {s.files[0].path: ok(s.files[0])}))[s.files[0].path][1]
    assert out.startswith(b"<?xml") and b"tx:annotation-driven" in out


# ---- blame and compile problems -------------------------------------------------------------------------------------

def test_blame():
    plan = SimpleNamespace(owner={"m/src/main/java/a/ABeanConfig.java": "m/src/main/resources/a.xml",
                                  "m/src/main/java/a/BBeanConfig.java": "m/src/main/resources/b.xml"})
    b = blame(["m/src/main/java/a/ABeanConfig.java", "/abs/work/m/src/main/java/a/BBeanConfig.java"], plan)
    assert (b.unclear, b.xml) == (False, ("m/src/main/resources/a.xml", "m/src/main/resources/b.xml"))
    assert blame(["m/src/main/java/a/ABeanConfig.java", "m/src/main/java/a/Other.java"], plan).unclear
    assert blame(["m/src/main/java/a/ABeanConfig.java", ""], plan).unclear
    assert blame([], plan).unclear


def test_compile_problems_only_for_the_given_files_and_masked():
    errors = [SimpleNamespace(file="m/x/ABeanConfig.java", line=12, message="cannot find symbol  Foo"),
              SimpleNamespace(file="m/x/Other.java", line=3, message="elsewhere"),
              {"file": "m/x/ABeanConfig.java", "line": None, "message": "jdbc:oracle:thin:scott/tiger@h:1521:x"}]
    out = compile_problems(errors, ["m/x/ABeanConfig.java"])
    assert out[0] == "m/x/ABeanConfig.java:12: cannot find symbol Foo"
    assert len(out) == 2 and "tiger" not in out[1]


# ---- deletion through a file that only imports (nothing-offered) ---------------------------------------------------

def _two_below(tmp_path, root_body: str):
    root = project(tmp_path / "p", {"ctx.xml": beans(root_body),
                                    "a.xml": beans('    <bean id="a" class="x.A"/>\n'),
                                    "b.xml": beans('    <bean id="b" class="x.B"/>\n')}, ["classpath:ctx.xml"])
    s = survey(root, [APP], cfg=cfg())
    fa, fb = s.file(xml_path("a.xml")), s.file(xml_path("b.xml"))
    return s, plan_edits(s, {fa.path: ok(fa), fb.path: ok(fb)})


def test_an_import_only_root_over_two_emptied_files_goes_with_them(tmp_path):
    s, plan = _two_below(tmp_path, '    <import resource="a.xml"/>\n    <import resource="b.xml"/>\n')
    e = edits(plan)
    assert [e[xml_path(n)][0] for n in ("ctx.xml", "a.xml", "b.xml")] == ["delete"] * 3
    assert e[APP][1].decode() == app_text([])
    root_row = plan.rows[0]
    assert (root_row["state"], root_row["why"], root_row["xml_state"]) == ("unchanged", "nothing-offered", "deleted")


def test_a_root_with_imports_and_a_namespace_element_loses_the_imports_and_stays(tmp_path):
    body = ('    <tx:annotation-driven/>\n    <!-- the daos -->\n    <import resource="a.xml"/>\n'
            '    <import resource="b.xml"/>\n')
    s, plan = _two_below(tmp_path, body)
    e = edits(plan)
    ctx = xml_path("ctx.xml")
    assert e[ctx][0] == "write"
    assert e[ctx][1].decode() == beans("    <tx:annotation-driven/>\n    <!-- the daos -->\n")
    assert e[xml_path("a.xml")][0] == e[xml_path("b.xml")][0] == "delete" and APP not in e
    assert plan.rows[0]["xml_state"] == "reduced"


@pytest.mark.parametrize("extra", ['    <beans profile="dev"><import resource="dev.xml"/></beans>\n',
                                   '    <import resource="${env}.xml"/>\n'])
def test_an_import_inside_nested_beans_or_not_literal_deletes_nothing(tmp_path, extra):
    s, plan = _two_below(tmp_path, '    <import resource="a.xml"/>\n    <import resource="b.xml"/>\n' + extra)
    assert s.unresolved == 1
    e = edits(plan)
    assert xml_path("ctx.xml") not in e and APP not in e
    assert e[xml_path("a.xml")][0] == e[xml_path("b.xml")][0] == "write"


def test_an_import_cycle_ends_and_deletes_nothing(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans('    <import resource="b.xml"/>\n    <bean id="a" class="x.A"/>\n'),
                                    "b.xml": beans('    <import resource="a.xml"/>\n    <bean id="b" class="x.B"/>\n')},
                   ["classpath:a.xml"])
    s = survey(root, [APP], cfg=cfg())
    fa, fb = s.files
    e = edits(plan_edits(s, {fa.path: ok(fa), fb.path: ok(fb)}))
    assert e[fa.path][0] == e[fb.path][0] == "write" and APP not in e


def test_a_file_empty_before_the_step_is_never_deleted(tmp_path):
    root = project(tmp_path / "p", {"empty.xml": beans("    <description>nothing</description>\n"),
                                    "a.xml": beans('    <bean id="a" class="x.A"/>\n')})
    s = survey(root, [APP], cfg=cfg())
    fa = s.file(xml_path("a.xml"))
    e = edits(plan_edits(s, {fa.path: ok(fa)}))
    assert xml_path("empty.xml") not in e and e[fa.path][0] == "delete"
    assert e[APP][1].decode() == app_text(["classpath:empty.xml"])


# ---- review of 2026-12-10 ------------------------------------------------------------------------------------------

def test_aliases_of_a_kept_target_stay_without_asking_again(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans('    <bean id="a" class="x.A"/>\n    <alias name="a" alias="aa"/>\n'
                                                   '    <bean id="b" class="x.B"/>\n')})
    s = survey(root, [APP], cfg=cfg())
    f = s.files[0]
    a = Answer(status="ok", files={f.target.java_path: java_for(f, ["b"])}, kept=("a",))
    plan = plan_edits(s, {f.path: a})
    out = edits(plan)[f.path][1].decode()
    assert '<alias name="a" alias="aa"/>' in out and '<bean id="a"' in out and '<bean id="b"' not in out
    assert plan.rows[0]["beans_xml"] == [{"name": "a", "why": "model-kept"}, {"name": "aa", "why": "alias-target-stays"}]


def test_a_path_written_by_one_answer_is_never_written_by_another(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans('    <bean id="a" class="x.A"/>\n'),
                                    "b.xml": beans('    <bean id="b" class="x.B"/>\n')})
    s = survey(root, [APP], cfg=cfg())
    fa, fb = s.files
    helper = fa.target.folder + "/Names.java"
    acc = {f.path: Answer(status="ok", files={f.target.java_path: java_for(f), helper: f"class Names {{}} // {f.path}\n"})
           for f in (fa, fb)}
    plan = plan_edits(s, acc)
    assert [e.path for e in plan.edits].count(helper) == 1
    assert (plan.rows[0]["state"], plan.rows[1]["why"]) == ("moved", "answer-rejected")
    assert edits(plan)[helper][1].decode().endswith(f"// {fa.path}\n")


def test_a_trailing_same_line_comment_goes_with_its_element(tmp_path):
    root = project(tmp_path / "p", {"a.xml": beans('    <bean id="e" class="x.E"/>  <!-- trailing note for e -->\n'
                                                   "    <tx:annotation-driven/>\n")})
    s = survey(root, [APP], cfg=cfg())
    out = edits(plan_edits(s, {s.files[0].path: ok(s.files[0])}))[s.files[0].path][1].decode()
    assert out == beans("    <tx:annotation-driven/>\n")


def test_the_last_element_on_the_closing_line_takes_its_indentation():
    data = b'<beans>\n  <tx:x/>\n   <bean id="a"/></beans>'
    a = data.index(b"<bean ")
    s, e = cut_span(data, a, a + len(b'<bean id="a"/>'), with_comment=True)
    assert data[:s] + data[e:] == b"<beans>\n  <tx:x/>\n</beans>"


def test_compile_problems_mask_key_value_secrets():
    errors = [SimpleNamespace(file="m/x/ABeanConfig.java", line=7, message="cannot find symbol password=Zq7LEAK")]
    out = compile_problems(errors, ["m/x/ABeanConfig.java"])
    assert out[0].startswith("m/x/ABeanConfig.java:7: cannot find symbol password=") and "Zq7LEAK" not in out[0]


def test_three_answers_with_the_same_helper_all_move_after_one_re_ask_each(tmp_path):
    from sbmig.beanjava import check_answer, problems_text
    from sbmig.beanjava.ask import ask
    from sbmig.fix.client import FakeLLMClient
    root = project(tmp_path / "p", {f"{n}.xml": beans(f'    <bean id="{n}" class="java.lang.Object"/>\n')
                                    for n in ("a", "b", "c")})
    s = survey(root, [APP], cfg=cfg())

    def text(f, helper):
        return (f"{f.target.java_path}\n```java\n{java_for(f)}```\n{f.target.folder}/{helper}.java\n```java\n"
                f"package {PKG};\n\nfinal class {helper} {{}}\n```\n")

    written: set[str] = set()
    accepted = {}
    asks = {}
    for f in s.files:
        llm = FakeLLMClient([text(f, "BeanNames"), text(f, f"BeanNames{f.target.class_name}")])
        a = ask(llm, cfg(), f, "", metadata={}, written=sorted(written))
        findings = check_answer(s, f, a, written=written)
        if findings:
            assert [x.code for x in findings] == ["path-taken"]
            a = ask(llm, cfg(), f, "", metadata={}, previous=a, problems=problems_text(findings),
                    written=sorted(written))
            assert check_answer(s, f, a, written=written) == []
        asks[f.path] = len(llm.calls)
        accepted[f.path] = a
        written |= set(a.files)
    plan = plan_edits(s, accepted)
    assert [r["state"] for r in plan.rows] == ["moved"] * 3
    assert list(asks.values()) == [1, 2, 2]
