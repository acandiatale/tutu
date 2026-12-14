"""Carry of the project's own classes and libraries (sbmig.fwconvert.owncarry, docs/INTERFACES.md "v2.1z-do"):
framework types from the jars, the class rules with their hostile shapes, the library rules and the version rule."""
from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path, PureWindowsPath

import pytest

from sbmig.fwconvert import owncarry
from sbmig.fwconvert.carry import FrameworkTypes
from sbmig.fwconvert.owncarry import (
    PomTree,
    carry_classes,
    carry_libraries,
    carry_own,
    framework_skipped_line,
    framework_types,
    read_poms,
    stereotype_of,
    strip_java,
)

BOOT = "app-boot"
FW = FrameworkTypes(packages=frozenset({"com.example.fw.core", "com.example.fw.util"}))
POM = """<project><modelVersion>4.0.0</modelVersion><groupId>com.example.shop</groupId>
<artifactId>shop-app</artifactId><version>1.0.0</version>{body}</project>"""
FW_DEP = ("<dependency><groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId>"
          "<version>1.0.0</version></dependency>")


def match(g: str, a: str) -> bool:
    return a == "example-fw-core"


def _write(root: Path, files: dict[str, str | bytes]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8")
    return root


def _jar(entries: list[str], extra: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for name in entries:
            zf.writestr(name, b"\xca\xfe\xba\xbe")
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def _classes(root: Path, files: dict[str, str | bytes], fw: FrameworkTypes = FW, **kw):
    _write(root, {"pom.xml": POM.format(body=""), **files})
    return carry_classes(root, PomTree(read_poms(root)), boot_module=BOOT, fw=fw, **kw)


def _why(res) -> dict[str, tuple[str, str]]:
    return {r.name: (r.why, r.ref) for r in res.rows}


J = "src/main/java/com/example/shop/"


# ---- strip_java ----------------------------------------------------------------------


def test_strip_java_removes_comments_strings_text_blocks_and_chars():
    code = strip_java('a /* com.example.fw.core.X */ b // c.d.E\n"com.example.fw.core.Y" \'x\' """\nq.r.S\n""" z')
    assert "com.example" not in code and "q.r.S" not in code and code.split() == ["a", "b", "z"]


def test_strip_java_is_linear_on_unclosed_shapes():
    for text in ["/*" + "a" * 200_000, '"""' + "b\\" * 100_000, '"' + "c" * 200_000, "//" + "d" * 200_000]:
        assert strip_java(text).strip() == ""


# ---- classes ---------------------------------------------------------------------------


def test_plain_classes_are_carried_with_their_text(tmp_path):
    text = "package com.example.shop.util;\r\n\r\npublic class PriceUtil { }\r\n"
    res = _classes(tmp_path, {J + "util/PriceUtil.java": text})
    assert res.carried == {"com.example.shop.util.PriceUtil": f"{BOOT}/src/main/java/com/example/shop/util/PriceUtil.java"}
    assert res.files[0].text == text and res.rows == [] and res.module == BOOT


def test_default_package_class_is_unreadable(tmp_path):
    res = _classes(tmp_path, {"src/main/java/Loose.java": "public class Loose {}"})
    assert res.carried == {} and _why(res)["src/main/java/Loose.java"] == ("unreadable", "no package declaration")


def test_two_files_with_the_same_type_first_by_path_wins(tmp_path):
    res = _classes(tmp_path, {
        "a/pom.xml": POM.format(body="").replace("shop-app", "a"),
        "b/pom.xml": POM.format(body="").replace("shop-app", "b"),
        "a/src/main/java/com/example/shop/Same.java": "package com.example.shop; public class Same {}",
        "b/src/main/java/com/example/shop/Same.java": "package com.example.shop; public class Same { int x; }"})
    assert list(res.carried) == ["com.example.shop.Same"]
    assert res.files[0].text.endswith("{}")
    assert _why(res)["com.example.shop.Same"] == ("duplicate", "a/src/main/java/com/example/shop/Same.java")


def test_same_target_path_differing_in_case_is_a_duplicate(tmp_path):
    res = _classes(tmp_path, {J + "Foo.java": "package com.example.shop; class Foo {}",
                              "x/pom.xml": POM.format(body="").replace("shop-app", "x"),
                              "x/src/main/java/com/example/shop/FOO.java": "package com.example.shop; class FOO {}"})
    assert len(res.carried) == 1 and [r.why for r in res.rows] == ["duplicate"]


def test_legacy_encoded_file_is_carried_as_utf8(tmp_path):
    raw = "package com.example.shop;\n// 한글 주석\npublic class Ko {}\n".encode("cp949")
    res = _classes(tmp_path, {J + "Ko.java": raw})
    assert "한글" in res.files[0].text and res.reencoded == 1


def test_bom_is_dropped_and_counted(tmp_path):
    res = _classes(tmp_path, {J + "B.java": b"\xef\xbb\xbfpackage com.example.shop; class B {}"})
    assert res.files[0].text.startswith("package") and res.reencoded == 1


@pytest.mark.parametrize("line", [
    "import com.example.fw.core.FwResult;",
    "import com.example.fw.core.*;",
    "import static com.example.fw.util.FwStrings.mask;",
    "import static com.example.fw.util.FwStrings.*;",
])
def test_every_import_form_of_a_framework_package_leaves_the_class(tmp_path, line):
    res = _classes(tmp_path, {J + "M.java": f"package com.example.shop;\n{line}\npublic class M {{}}"})
    assert res.carried == {} and _why(res)["com.example.shop.M"][0] == "uses-framework"


def test_a_fully_qualified_framework_name_in_code_counts_and_in_a_comment_or_string_not(tmp_path):
    res = _classes(tmp_path, {
        J + "Q.java": "package com.example.shop;\npublic class Q { Object o = com.example.fw.core.FwResult.ok(1); }",
        J + "C.java": ('package com.example.shop;\n/* com.example.fw.core.FwResult */\n'
                       'public class C { String s = "com.example.fw.core.FwResult"; // com.example.fw.core.X\n}')})
    assert _why(res) == {"com.example.shop.Q": ("uses-framework", "com.example.fw.core.FwResult")}
    assert list(res.carried) == ["com.example.shop.C"]


def test_a_same_package_reference_without_import_follows_a_left_class(tmp_path):
    res = _classes(tmp_path, {
        J + "Masking.java": "package com.example.shop;\nimport com.example.fw.core.FwResult;\npublic class Masking {}",
        J + "Printer.java": "package com.example.shop;\npublic class Printer { Masking m = new Masking(); }",
        J + "Other.java": "package com.example.shop;\npublic class Other { String Maskingx; }"})
    assert _why(res)["com.example.shop.Printer"] == ("refers-to-left", "com.example.shop.Masking")
    assert list(res.carried) == ["com.example.shop.Other"]


def test_a_cycle_of_own_classes_with_one_on_the_framework_is_left_whole(tmp_path):
    res = _classes(tmp_path, {
        J + "a/A.java": "package com.example.shop.a;\nimport com.example.shop.b.B;\npublic class A { B b; }",
        J + "b/B.java": "package com.example.shop.b;\nimport com.example.shop.c.C;\npublic class B { C c; }",
        J + "c/C.java": ("package com.example.shop.c;\nimport com.example.shop.a.*;\nimport com.example.fw.core.X;\n"
                         "public class C { A a; }")})
    assert res.carried == {}
    assert {k: v[0] for k, v in _why(res).items()} == {
        "com.example.shop.c.C": "uses-framework", "com.example.shop.b.B": "refers-to-left",
        "com.example.shop.a.A": "refers-to-left"}


def test_a_huge_file_is_unreadable_not_cut(tmp_path):
    big = "package com.example.shop;\npublic class Big {\n" + "// x\n" * (owncarry.MAX_JAVA_BYTES // 4) + "}\n"
    res = _classes(tmp_path, {J + "Big.java": big})
    assert res.carried == {} and _why(res)[J + "Big.java"][0] == "unreadable"


def test_a_source_directory_leaving_the_root_and_a_linked_folder_are_not_followed(tmp_path):
    outside = tmp_path / "outside"
    _write(outside, {"com/example/Out.java": "package com.example; public class Out {}"})
    root = tmp_path / "root"
    _write(root, {"pom.xml": POM.format(body="<build><sourceDirectory>../outside</sourceDirectory></build>"),
                  "m/pom.xml": POM.format(body="").replace("shop-app", "m")})
    (root / "m/src/main").mkdir(parents=True)
    os.symlink(outside, root / "m/src/main/java")
    res = carry_classes(root, PomTree(read_poms(root)), boot_module=BOOT, fw=FW)
    assert res.carried == {} and res.files == []
    assert owncarry.source_roots(PomTree(read_poms(root))) == ["m/src/main/java"]


def test_test_sources_and_build_output_are_not_candidates(tmp_path):
    res = _classes(tmp_path, {"src/test/java/com/example/T.java": "package com.example; class T {}",
                              "target/classes/com/example/G.java": "package com.example; class G {}",
                              J + "K.java": "package com.example.shop; class K {}"})
    assert list(res.carried) == ["com.example.shop.K"]


def test_a_taken_path_is_a_collision_case_ignored_and_its_users_follow(tmp_path):
    res = _classes(tmp_path, {J + "Conf.java": "package com.example.shop; public class Conf {}",
                              J + "User.java": "package com.example.shop; public class User { Conf c; }"},
                   taken=[f"{BOOT}/src/main/java/com/example/shop/CONF.java"])
    assert _why(res)["com.example.shop.Conf"][0] == "collision"
    assert _why(res)["com.example.shop.User"] == ("refers-to-left", "com.example.shop.Conf")


def test_a_converted_activity_class_has_no_row_but_counts_as_left(tmp_path):
    res = _classes(tmp_path, {J + "act/Search.java": "package com.example.shop.act; public class Search {}",
                              J + "Uses.java": ("package com.example.shop;\nimport com.example.shop.act.Search;\n"
                                                "public class Uses {}")},
                   converted=[J + "act/Search.java"])
    assert res.left["com.example.shop.act.Search"].why == "converted"
    assert _why(res) == {"com.example.shop.Uses": ("refers-to-left", "com.example.shop.act.Search")}


def test_own_package_containing_the_framework_name_is_never_the_framework(tmp_path):
    fw = FrameworkTypes(name="Example")
    res = _classes(tmp_path, {
        "src/main/java/com/example/shop/Util.java": "package com.example.shop; public class Util {}",
        "src/main/java/com/example/shop/A.java": ("package com.example.shop;\nimport com.example.shop.*;\n"
                                                  "public class A { Object u = com.example.shop.Util.class; }"),
        "src/main/java/com/example/shop/F.java": ("package com.example.shop;\nimport com.example.fw.ExampleResult;\n"
                                                  "public class F {}")}, fw=fw)
    assert sorted(res.carried) == ["com.example.shop.A", "com.example.shop.Util"]
    assert _why(res)["com.example.shop.F"][0] == "uses-framework"


def test_without_any_evidence_no_class_is_set_aside(tmp_path):
    res = _classes(tmp_path, {J + "F.java": "package com.example.shop;\nimport com.example.fw.core.X;\nclass F {}"},
                   fw=FrameworkTypes())
    assert list(res.carried) == ["com.example.shop.F"]


def test_stereotypes_are_recognised_only_from_spring():
    def unit(code: str):
        u = owncarry.JavaUnit(path="X.java")
        u.code = strip_java(code)
        u.imports = [(False, m.group(2)) for m in owncarry._IMPORT.finditer(u.code)]
        return u
    assert stereotype_of(unit("import org.springframework.stereotype.Service;\n@Service class X {}")) == "@Service"
    assert stereotype_of(unit("import org.springframework.stereotype.*;\n@Component class X {}")) == "@Component"
    assert stereotype_of(unit("@org.springframework.context.annotation.Configuration class X {}")) == "@Configuration"
    assert stereotype_of(unit("import com.other.Service;\n@Service class X {}")) == ""
    assert stereotype_of(unit("/* @Service */ class X {}")) == ""


# ---- framework types --------------------------------------------------------------------


def _fw_tree(root: Path, extra: dict[str, str | bytes] | None = None, deps: str = FW_DEP) -> PomTree:
    _write(root, {"pom.xml": POM.format(body=f"<dependencies>{deps}</dependencies>"), **(extra or {})})
    return PomTree(read_poms(root))


def test_framework_packages_from_a_bundled_jar(tmp_path):
    jar = _jar(["com/example/fw/core/FwResult.class", "com/example/fw/core/impl/X.class", "META-INF/MANIFEST.MF",
                "META-INF/versions/11/com/example/fw/mr/Y.class"])
    tree = _fw_tree(tmp_path, {"WebContent/WEB-INF/lib/example-fw-core-1.0.0.jar": jar})
    fw = framework_types(tmp_path, tree, match=match)
    assert fw.packages == {"com.example.fw.core", "com.example.fw.core.impl", "com.example.fw.mr"}
    assert fw.sources == ["WebContent/WEB-INF/lib/example-fw-core-1.0.0.jar"] and framework_skipped_line(fw) == ""


def test_framework_jar_found_by_its_pom_properties_and_by_the_same_group(tmp_path):
    props = b"groupId=com.example.fw\nartifactId=example-fw-web\nversion=1.0.0\n"
    jar = _jar(["com/example/fw/web/W.class"], {"META-INF/maven/com.example.fw/example-fw-web/pom.properties": props})
    deps = FW_DEP + ("<dependency><groupId>com.example.fw</groupId><artifactId>example-fw-web</artifactId>"
                     "<version>1.0.0</version></dependency>")
    tree = _fw_tree(tmp_path, {"lib/renamed.jar": jar}, deps=deps)
    assert [a for _g, a, _v in owncarry.framework_artifacts(tree, match)] == ["example-fw-core", "example-fw-web"]
    fw = framework_types(tmp_path, tree, match=match)
    assert fw.packages == {"com.example.fw.web"}


def test_framework_jar_from_the_local_repository_then_the_lookup(tmp_path):
    repo = tmp_path / "repo"
    _write(repo, {"com/example/fw/example-fw-core/1.0.0/example-fw-core-1.0.0.jar": _jar(["com/example/fw/a/A.class"])})
    tree = _fw_tree(tmp_path / "p")
    assert framework_types(tmp_path / "p", tree, match=match, local_repo=repo).packages == {"com.example.fw.a"}
    asked = []

    def jar_bytes(g, a, v):
        asked.append((g, a, v))
        return _jar(["com/example/fw/b/B.class"])
    fw = framework_types(tmp_path / "p", tree, match=match, local_repo=tmp_path / "none", jar_bytes=jar_bytes)
    assert fw.packages == {"com.example.fw.b"} and asked == [("com.example.fw", "example-fw-core", "1.0.0")]


def test_a_jar_that_is_not_a_zip_falls_back_to_the_name_with_one_line(tmp_path):
    tree = _fw_tree(tmp_path, {"lib/example-fw-core-1.0.0.jar": b"this is not a zip"})
    fw = framework_types(tmp_path, tree, match=match, name="Example")
    assert fw.by_name and any("not a readable jar" in n for n in fw.notes)
    assert "recognised by the name 'Example'" in framework_skipped_line(fw)
    fw = framework_types(tmp_path, tree, match=match, name="")
    assert not fw.known and "no class was set aside" in framework_skipped_line(fw)


def test_configured_prefixes_are_package_evidence(tmp_path):
    fw = framework_types(tmp_path, _fw_tree(tmp_path), match=match, prefixes=["com.example.fw."], name="Example")
    assert fw.by_package and fw.owns("com.example.fw.anything.X") and not fw.owns("com.example.shop.X")


def test_a_jar_with_100000_entries_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(owncarry, "ENTRY_CAP", 1000)
    names = [f"com/example/fw/p{i // 10}/C{i}.class" for i in range(100_000)]
    tree = _fw_tree(tmp_path, {"lib/example-fw-core.jar": _jar(names)})
    fw = framework_types(tmp_path, tree, match=match)
    assert 0 < len(fw.packages) <= 100 and any("more than 1000 entries" in n for n in fw.notes)


# ---- classifier jars (v2.1z-dx part 1) ---------------------------------------------------

VDIR = "com/example/fw/example-fw-core/1.0.0/"


def _cls_dep(classifier: str) -> str:
    return FW_DEP.replace("</version>", f"</version><classifier>{classifier}</classifier>")


def _cls_case(root: Path, deps: str, repo_files: dict[str, bytes], props: str = "") -> tuple[FrameworkTypes, Path]:
    repo = root / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _write(repo, {VDIR + rel: data for rel, data in repo_files.items()})
    body = (f"<properties>{props}</properties>" if props else "") + f"<dependencies>{deps}</dependencies>"
    _write(root / "p", {"pom.xml": POM.format(body=body)})
    tree = PomTree(read_poms(root / "p"))
    return framework_types(root / "p", tree, match=match, name="Example", local_repo=repo), repo


NOTE_NONE = "com.example.fw:example-fw-core:1.0.0: no jar found under its artifact name or coordinates"


def test_a_classifier_only_local_repository_gives_the_path_and_nothing_else(tmp_path):
    jar = _jar(["com/example/fw/util/FwParamUtil.class"])
    fw, repo = _cls_case(tmp_path / "a", _cls_dep("RELEASE"), {"example-fw-core-1.0.0-RELEASE.jar": jar})
    before, _ = _cls_case(tmp_path / "b", _cls_dep("RELEASE"), {})
    path = repo / VDIR / "example-fw-core-1.0.0-RELEASE.jar"
    assert fw.classifier_jars == [str(path)]
    assert fw.packages == frozenset() and fw.sources == [] and fw.jar_files == []
    assert (fw.by_name, fw.by_package) == (before.by_name, before.by_package) == (True, False)
    assert framework_skipped_line(fw) == framework_skipped_line(before)
    assert fw.notes == [("com.example.fw:example-fw-core:1.0.0: no plain jar read; the local repository holds "
                         "example-fw-core-1.0.0-RELEASE.jar (declared classifier), given to the port's readers")]
    assert before.notes == [NOTE_NONE] and before.classifier_jars == []
    # the classifier jar never makes a class the framework's
    assert fw.owns("com.example.fw.util.FwParamUtil") == before.owns("com.example.fw.util.FwParamUtil")


def test_a_plain_jar_present_gives_the_same_result_as_before(tmp_path):
    plain = _jar(["com/example/fw/a/A.class"])
    variant = _jar(["com/example/fw/t/T.class"])
    files = {"example-fw-core-1.0.0.jar": plain, "example-fw-core-1.0.0-RELEASE.jar": variant}
    fw, repo = _cls_case(tmp_path, _cls_dep("RELEASE"), files)
    assert fw.packages == frozenset({"com.example.fw.a"})
    assert fw.sources == ["example-fw-core-1.0.0.jar (local repository)"]
    assert fw.jar_files == [str(repo / VDIR / "example-fw-core-1.0.0.jar")]
    assert fw.notes == [] and fw.by_package and not fw.by_name
    assert fw.classifier_jars == [] and framework_skipped_line(fw) == ""


def test_no_declared_classifier_takes_nothing(tmp_path):
    fw, _ = _cls_case(tmp_path, FW_DEP, {"example-fw-core-1.0.0-x.jar": _jar(["com/example/fw/x/X.class"])})
    assert fw.classifier_jars == [] and fw.notes == [NOTE_NONE]


@pytest.mark.parametrize("classifier, file", [
    ("sub/x", "example-fw-core-1.0.0-sub/x.jar"),
    ("a\\b", "example-fw-core-1.0.0-a\\b.jar"),
    ("a..b", "example-fw-core-1.0.0-a..b.jar"),
    ("..", "example-fw-core-1.0.0-...jar"),
    ("${missing}", "example-fw-core-1.0.0-${missing}.jar"),
    ("${missing}", "example-fw-core-1.0.0-.jar"),
    ("-lead", "example-fw-core-1.0.0--lead.jar"),
    ("x" * 65, "example-fw-core-1.0.0-" + "x" * 65 + ".jar"),
])
def test_a_classifier_that_could_leave_the_folder_or_does_not_resolve_takes_nothing(tmp_path, classifier, file):
    fw, _ = _cls_case(tmp_path, _cls_dep(classifier), {file: _jar(["com/example/fw/x/X.class"])})
    assert fw.classifier_jars == [] and fw.notes == [NOTE_NONE]


def test_a_classifier_property_that_resolves_is_taken(tmp_path):
    fw, repo = _cls_case(tmp_path, _cls_dep("${fw.classifier}"),
                         {"example-fw-core-1.0.0-RELEASE.jar": _jar(["com/example/fw/x/X.class"])},
                         props="<fw.classifier>RELEASE</fw.classifier>")
    assert fw.classifier_jars == [str(repo / VDIR / "example-fw-core-1.0.0-RELEASE.jar")]


def test_a_symlinked_or_oversized_classifier_jar_is_not_taken(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere.jar"
    elsewhere.write_bytes(_jar(["com/example/fw/x/X.class"]))
    vdir = tmp_path / "repo" / VDIR
    vdir.mkdir(parents=True)
    (vdir / "example-fw-core-1.0.0-RELEASE.jar").symlink_to(elsewhere)
    fw, _ = _cls_case(tmp_path, _cls_dep("RELEASE"), {})
    assert fw.classifier_jars == [] and fw.notes == [NOTE_NONE]
    monkeypatch.setattr(owncarry, "JAR_MAX_BYTES", 10)
    fw, _ = _cls_case(tmp_path / "big", _cls_dep("RELEASE"),
                      {"example-fw-core-1.0.0-RELEASE.jar": _jar(["com/example/fw/x/X.class"])})
    assert fw.classifier_jars == [] and fw.notes == [NOTE_NONE]


def test_two_declared_classifiers_are_both_taken_sorted(tmp_path):
    jar = _jar(["com/example/fw/x/X.class"])
    deps = _cls_dep("zeta")
    _write(tmp_path / "p", {"mod/pom.xml": POM.format(body=(
        "<dependencyManagement><dependencies>" + _cls_dep("alpha") + "</dependencies></dependencyManagement>"
    )).replace("shop-app", "shop-mod")})
    fw, repo = _cls_case(tmp_path, deps, {"example-fw-core-1.0.0-zeta.jar": jar,
                                          "example-fw-core-1.0.0-alpha.jar": jar,
                                          "example-fw-core-1.0.0-other.jar": jar})
    assert fw.classifier_jars == [str(repo / VDIR / f"example-fw-core-1.0.0-{c}.jar") for c in ("alpha", "zeta")]
    assert fw.notes == [("com.example.fw:example-fw-core:1.0.0: no plain jar read; the local repository holds "
                         "example-fw-core-1.0.0-alpha.jar, example-fw-core-1.0.0-zeta.jar (declared classifier), "
                         "given to the port's readers")]
    assert owncarry.declared_classifiers(PomTree(read_poms(tmp_path / "p"))) == \
        {"com.example.fw:example-fw-core": {"alpha", "zeta"}}


def _unguarded(repo: Path, g: str, a: str, v: str, classifier: str) -> Path:
    """The path the lookup would build without the coordinate guard."""
    tail = f"-{classifier}" if classifier else ""
    return repo / g.replace(".", "/") / a / v / f"{a}-{v}{tail}.jar"


def _coords_case(root: Path, g: str, a: str, v: str, classifier: str):
    repo = root / "repo"
    repo.mkdir(parents=True)
    target = Path(os.path.normpath(_unguarded(repo, g, a, v, classifier)))
    planted = target.is_relative_to(root)
    if planted:  # without the guard this file WOULD be found
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_jar(["com/example/fw/x/X.class"]))
    dep = (f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId><version>{v}</version>"
           + (f"<classifier>{classifier}</classifier>" if classifier else "") + "</dependency>")
    _write(root / "p", {"pom.xml": POM.format(body=f"<dependencies>{dep}</dependencies>")})
    tree = PomTree(read_poms(root / "p"))
    assert [(x[1], x[2]) for x in owncarry.framework_artifacts(tree, lambda _g, _a: True)] == [(a, v)]
    fw = framework_types(root / "p", tree, match=lambda _g, _a: True, local_repo=repo)
    return fw, planted


@pytest.mark.parametrize("classifier", ["", "RELEASE"])
def test_a_group_id_starting_with_a_dot_never_leaves_the_local_repository(tmp_path, classifier):
    outside = tmp_path / "outside" / "folder"
    if "." in str(outside):
        pytest.skip("the temporary folder's path holds a dot")
    g = str(outside).replace("/", ".")          # ".<tmp>.outside.folder" -> "/<tmp>/outside/folder"
    assert _unguarded(tmp_path / "repo", g, "example-fw-core", "1.0.0", classifier).is_relative_to(outside)
    fw, planted = _coords_case(tmp_path, g, "example-fw-core", "1.0.0", classifier)
    assert planted
    assert fw.jar_files == [] and fw.classifier_jars == [] and fw.packages == frozenset() and fw.sources == []


@pytest.mark.parametrize("classifier", ["", "RELEASE"])
@pytest.mark.parametrize("g, a, v", [
    ("..", "example-fw-core", "1.0.0"),
    ("com..example", "example-fw-core", "1.0.0"),
    ("com.example.", "example-fw-core", "1.0.0"),
    ("com.example.fw", ".", "1.0.0"),
    ("com.example.fw", "..", "1.0.0"),
    ("com.example.fw", "sub/core", "1.0.0"),
    ("com.example.fw", "example-fw-core", "."),
    ("com.example.fw", "example-fw-core", ".."),
    ("com.example.fw", "example-fw-core", "1/0"),
])
def test_coordinates_that_could_leave_the_version_folder_read_nothing(tmp_path, classifier, g, a, v):
    fw, _planted = _coords_case(tmp_path, g, a, v, classifier)
    assert fw.jar_files == [] and fw.classifier_jars == [] and fw.packages == frozenset() and fw.sources == []
    assert not owncarry._repo_coords(g, a, v)


@pytest.mark.parametrize("g, a, v", [
    ("C:.x", "example-fw-core", "1.0.0"),
    ("com.example.fw", "C:", "1.0.0"),
    ("com.example.fw", "example-fw-core", "C:"),
])
def test_a_windows_drive_in_the_coordinates_is_refused(g, a, v):
    # under Windows path rules a part that starts with a drive replaces the whole path on the left
    repo = PureWindowsPath("D:/m2/repository")
    unguarded = repo / g.replace(".", "/") / a / v / f"{a}-{v}-RELEASE.jar"
    assert not unguarded.is_relative_to(repo)
    assert not owncarry._repo_coords(g, a, v)


@pytest.mark.parametrize("bad", ["\x00", "\x1f", "\x7f", "\n"])
def test_a_control_character_in_the_coordinates_is_refused(bad):
    assert not owncarry._repo_coords("com.example.fw", "example-fw-core", "1.0" + bad)
    assert not owncarry._repo_coords("com.example" + bad + ".fw", "example-fw-core", "1.0.0")
    assert not owncarry._repo_coords("com.example.fw", "core" + bad, "1.0.0")


def test_the_lstat_callers_never_raise_on_a_nul(tmp_path, monkeypatch):
    assert owncarry._regular(tmp_path / "a\x00.jar") is False
    monkeypatch.setattr(owncarry, "_repo_coords", lambda *_: True)     # reach the lstat past the guard
    assert owncarry._classifier_jars(tmp_path, "com.example.fw", "core\x00", "1.0", ["RELEASE"]) == []


def test_a_nul_in_the_version_through_a_tree_reads_nothing(tmp_path, monkeypatch):
    # a pom cannot carry a NUL (XML refuses it), so the artifact list is faked
    monkeypatch.setattr(owncarry, "framework_artifacts",
                        lambda tree, match: [("com.example.fw", "example-fw-core", "1.0\x00")])
    monkeypatch.setattr(owncarry, "transitive_artifacts", lambda arts, match, repo: (arts, []))
    tree = _fw_tree(tmp_path / "p")
    fw = framework_types(tmp_path / "p", tree, match=match, local_repo=tmp_path / "repo")
    assert fw.jar_files == [] and fw.classifier_jars == [] and fw.packages == frozenset()


def test_ordinary_coordinates_pass_the_guard():
    assert owncarry._repo_coords("com.example.fw", "example-fw-core", "1.0.0")
    assert owncarry._repo_coords("fw", "core_x", "1.0.0-RELEASE")


def test_an_artifact_the_tree_builds_is_never_the_framework(tmp_path):
    _write(tmp_path, {"pom.xml": POM.format(body="<modules><module>example-fw-core</module></modules>"),
                      "example-fw-core/pom.xml": POM.format(body="").replace("shop-app", "example-fw-core"),
                      "web/pom.xml": POM.format(body=f"<dependencies>{FW_DEP.replace('com.example.fw', 'com.example.shop')}"
                                                     "</dependencies>").replace("shop-app", "web")})
    assert owncarry.framework_artifacts(PomTree(read_poms(tmp_path)), match) == []


# ---- libraries ----------------------------------------------------------------------------


def _libs(root: Path, files: dict[str, str], **kw):
    _write(root, files)
    return carry_libraries(PomTree(read_poms(root)), match=match, **kw)


def _d(g: str, a: str, extra: str = "") -> str:
    return f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>{extra}</dependency>"


def test_library_rows_and_silent_skips(tmp_path):
    deps = "".join([
        FW_DEP, _d("com.example.fw", "example-fw-util", "<version>1.0.0</version>"),
        _d("javax.servlet", "javax.servlet-api", "<version>3.1.0</version><scope>provided</scope>"),
        _d("junit", "junit", "<version>4.13.2</version><scope>test</scope>"),
        _d("com.vendor", "crypto", "<version>1</version><scope>system</scope><systemPath>/x.jar</systemPath>"),
        _d("com.example.shop", "shop-domain", "<version>${project.version}</version>"),
        _d("org.springframework", "spring-webmvc", "<version>5.3.39</version>"),
        _d("org.apache.commons", "commons-lang3", "<version>3.12.0</version><optional>true</optional>"
           "<exclusions><exclusion><groupId>x</groupId><artifactId>y</artifactId></exclusion></exclusions>"),
    ])
    deps_out, rows = _libs(tmp_path, {
        "pom.xml": POM.format(body=f"<dependencies>{deps}</dependencies>"),
        "shop-domain/pom.xml": POM.format(body="").replace("shop-app", "shop-domain")},
        generated=["org.springframework:spring-webmvc"])
    assert [(r.name, r.why) for r in rows] == [
        ("com.example.fw:example-fw-core", "framework"), ("com.example.fw:example-fw-util", "framework"),
        ("javax.servlet:javax.servlet-api", "container"), ("junit:junit", "test"), ("com.vendor:crypto", "system")]
    assert [(d.key, d.version, d.optional, d.exclusions) for d in deps_out] == [
        ("org.apache.commons:commons-lang3", "3.12.0", True, ("x:y",))]


def test_versions_from_properties_management_and_never_guessed(tmp_path):
    parent = POM.format(body=(
        "<packaging>pom</packaging><properties><lang.version>3.14.0</lang.version></properties>"
        "<dependencyManagement><dependencies>" + _d("com.google.guava", "guava", "<version>${guava.v}</version>")
        + _d("org.slf4j", "slf4j-api", "<version>2.0.9</version>") + "</dependencies></dependencyManagement>"
        "<properties><guava.v>33.0-jre</guava.v></properties>"))
    child = ("<project><modelVersion>4.0.0</modelVersion><parent><groupId>com.example.shop</groupId>"
             "<artifactId>shop-app</artifactId><version>1.0.0</version></parent><artifactId>web</artifactId>"
             "<dependencies>" + _d("org.apache.commons", "commons-lang3", "<version>${lang.version}</version>")
             + _d("org.slf4j", "slf4j-api") + _d("com.unknown", "lib", "<version>${missing}</version>")
             + _d("com.unknown", "bare") + _d("org.springframework", "spring-jdbc", "<version>4.3.30.RELEASE</version>")
             + "</dependencies><profiles><profile><id>p</id><dependencies>"
             + _d("com.profile", "only", "<version>1</version>") + "</dependencies></profile></profiles></project>")
    deps, rows = _libs(tmp_path, {"pom.xml": parent, "web/pom.xml": child},
                       carry_rules={"unversioned_groups": ["org.springframework"], "container_artifacts": []})
    got = {d.key: d.version for d in deps}
    assert got == {"org.apache.commons:commons-lang3": "3.14.0", "org.slf4j:slf4j-api": "2.0.9",
                   "com.unknown:lib": "", "com.unknown:bare": "", "org.springframework:spring-jdbc": ""}
    assert rows == []


def test_a_pom_that_cannot_be_read_is_a_row(tmp_path):
    _deps, rows = _libs(tmp_path, {"pom.xml": POM.format(body=""), "bad/pom.xml": "<project><unclosed>"})
    assert [(r.name, r.why) for r in rows] == [("bad/pom.xml", "unreadable")]


def test_the_knowledge_list_is_read():
    rules = owncarry.load_carry_rules()
    assert "javax.servlet:javax.servlet-api" in rules["container_artifacts"]
    assert isinstance(rules["unversioned_groups"], list)


# ---- the entry point -------------------------------------------------------------------------


def test_carry_own_puts_classes_libraries_and_the_skipped_line_together(tmp_path):
    _write(tmp_path, {
        "pom.xml": POM.format(body="<dependencies>" + FW_DEP + _d("org.apache.commons", "commons-lang3",
                                                                   "<version>3.12.0</version>") + "</dependencies>"),
        J + "P.java": "package com.example.shop; public class P {}",
        J + "F.java": "package com.example.shop;\nimport com.example.fw.core.FwResult;\npublic class F {}"})
    own, fw = carry_own(tmp_path, boot_module=BOOT, match=match, name="Example", local_repo=tmp_path / "none")
    assert fw.by_name and list(own.carried) == ["com.example.shop.P"]
    assert own.libraries == ["org.apache.commons:commons-lang3"] and own.deps[0].version == "3.12.0"
    assert [(r.kind, r.why) for r in own.rows] == [("class", "uses-framework"), ("library", "framework")]
    assert own.skipped[0].startswith("own classes: the framework's library could not be read")


# ---- jars of the upload that no pom declares ------------------------------------------------


def test_bundled_jars_are_copied_byte_for_byte_except_framework_and_container(tmp_path):
    seed = _jar(["com/acme/seed/Seed.class"])
    servlet = _jar(["javax/servlet/Servlet.class"],
                   {"META-INF/maven/javax.servlet/servlet-api/pom.properties":
                    b"groupId=javax.servlet\nartifactId=servlet-api\nversion=2.5\n"})
    files = {"pom.xml": POM.format(body="<dependencies>" + FW_DEP + _d(
                 "com.vendor", "sys", "<version>1</version><scope>system</scope>"
                 "<systemPath>${project.basedir}/lib/sys.jar</systemPath>") + "</dependencies>"),
             "WebContent/WEB-INF/lib/acme-seed-1.0.jar": seed,
             "WebContent/WEB-INF/lib/servlet-api-2.5.jar": servlet,
             "WebContent/WEB-INF/lib/example-fw-core-1.0.0.jar": _jar(["com/example/fw/core/X.class"]),
             "other/lib/acme-seed-1.0.jar": _jar(["com/acme/seed/Other.class"]),
             "lib/sys.jar": _jar(["com/vendor/S.class"]),
             "target/stray.jar": _jar(["x/Y.class"])}
    _write(tmp_path, files)
    tree = PomTree(read_poms(tmp_path))
    cands = owncarry.bundled_candidates(tmp_path, tree)
    assert "lib/sys.jar" not in cands and "target/stray.jar" not in cands
    out, moved, rows = owncarry.carry_jars(tmp_path, tree, boot_module=BOOT, candidates=cands, match=match)
    assert moved == {"WebContent/WEB-INF/lib/acme-seed-1.0.jar": f"{BOOT}/lib/acme-seed-1.0.jar"}
    assert out[0].data == seed and out[0].path == f"{BOOT}/lib/acme-seed-1.0.jar"
    assert {(r.name, r.why) for r in rows} == {
        ("WebContent/WEB-INF/lib/servlet-api-2.5.jar", "container"),
        ("WebContent/WEB-INF/lib/example-fw-core-1.0.0.jar", "framework"),
        ("other/lib/acme-seed-1.0.jar", "collision")}


def test_carry_own_lists_the_jars_and_takes_the_callers_candidates(tmp_path):
    _write(tmp_path, {"pom.xml": POM.format(body=""), "a/x.jar": _jar(["p/A.class"]), "b/y.jar": _jar(["p/B.class"])})
    own, _fw = carry_own(tmp_path, boot_module=BOOT, bundled=["b/y.jar"])
    assert own.jars == {"b/y.jar": f"{BOOT}/lib/y.jar"} and [f.path for f in own.files] == [f"{BOOT}/lib/y.jar"]


# ---- system jars, framework jars of the tree, package-info, encodings, nested types ---------------


def _sys_dep(path: str, a: str = "example-seal") -> str:
    return _d("com.example.vendor", a, f"<version>1.0</version><scope>system</scope><systemPath>{path}</systemPath>")


def test_a_resolved_system_jar_is_copied_like_an_undeclared_one(tmp_path):
    seal = _jar(["com/example/vendor/seal/Sealer.class"])
    _write(tmp_path, {"pom.xml": POM.format(body="<modules><module>web</module></modules>"),
                      "web/pom.xml": POM.format(body="<dependencies>" + _sys_dep("${project.basedir}/lib/seal-1.0.jar")
                                                     + "</dependencies>").replace("shop-app", "web"),
                      "web/lib/seal-1.0.jar": seal,
                      J.replace("src", "web/src") + "Holder.java":
                          "package com.example.shop;\nimport com.example.vendor.seal.Sealer;\npublic class Holder {}"})
    own, _fw = carry_own(tmp_path, boot_module=BOOT)
    assert own.jars == {"web/lib/seal-1.0.jar": f"{BOOT}/lib/seal-1.0.jar"}
    assert [f.data for f in own.files if f.path.endswith(".jar")] == [seal]
    assert "com.example.shop.Holder" in own.carried and not [r for r in own.rows if r.why == "system"]


@pytest.mark.parametrize("path", ["/opt/vendor/seal.jar", "${env.HOME}/seal.jar", "../outside/seal.jar",
                                  "${project.basedir}/lib/missing.jar", "${basedir}/linked/seal.jar"])
def test_an_unresolved_system_jar_stays_a_row(tmp_path, path):
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    _write(outside, {"seal.jar": _jar(["x/Y.class"])})
    _write(root, {"pom.xml": POM.format(body="<dependencies>" + _sys_dep(path) + "</dependencies>")})
    os.symlink(outside, root / "linked")
    own, _fw = carry_own(root, boot_module=BOOT)
    assert own.jars == {} and [(r.name, r.why) for r in own.rows] == [("com.example.vendor:example-seal", "system")]


def test_a_framework_jar_of_the_tree_gives_its_packages_before_the_classes_are_judged(tmp_path):
    web = _jar(["com/example/fw/web/FwPaging.class"],
               {"META-INF/maven/com.example.fw/example-fw-web/pom.properties":
                b"groupId=com.example.fw\nartifactId=example-fw-web\nversion=1.0.0\n"})
    _write(tmp_path, {"pom.xml": POM.format(body="<dependencies>" + FW_DEP + "</dependencies>"),
                      "WebContent/WEB-INF/lib/example-fw-web-1.0.0.jar": web,
                      J + "PagingUser.java": "package com.example.shop;\nimport com.example.fw.web.FwPaging;\nclass PagingUser {}"})
    own, fw = carry_own(tmp_path, boot_module=BOOT, match=match, local_repo=tmp_path / "none")
    assert "com.example.fw.web" in fw.packages
    assert {r.name: r.why for r in own.rows}["com.example.shop.PagingUser"] == "uses-framework"
    assert ("WebContent/WEB-INF/lib/example-fw-web-1.0.0.jar", "framework") in {(r.name, r.why) for r in own.rows}


def test_framework_artifacts_reached_through_the_frameworks_own_poms_count(tmp_path):
    repo = tmp_path / "repo"
    base = "com/example/fw/"
    _write(repo, {
        base + "example-fw-core/1.0.0/example-fw-core-1.0.0.jar": _jar(["com/example/fw/core/A.class"]),
        base + "example-fw-core/1.0.0/example-fw-core-1.0.0.pom": (
            "<project><modelVersion>4.0.0</modelVersion><groupId>com.example.fw</groupId>"
            "<artifactId>example-fw-core</artifactId><version>1.0.0</version><dependencies>"
            + _d("com.example.fw", "example-fw-web", "<version>${project.version}</version>")
            + _d("org.other", "lib", "<version>1</version>") + "</dependencies></project>"),
        base + "example-fw-web/1.0.0/example-fw-web-1.0.0.jar": _jar(["com/example/fw/web/FwPaging.class"]),
        base + "example-fw-web/1.0.0/example-fw-web-1.0.0.pom": "<project><unclosed>"})
    proj = tmp_path / "proj"
    _write(proj, {"pom.xml": POM.format(body="<dependencies>" + FW_DEP + "</dependencies>"),
                  J + "PagingUser.java": "package com.example.shop;\nimport com.example.fw.web.FwPaging;\nclass PagingUser {}"})
    own, fw = carry_own(proj, boot_module=BOOT, match=match, local_repo=repo)
    assert fw.packages == {"com.example.fw.core", "com.example.fw.web"}
    assert own.carried == {} and own.rows[0].why == "uses-framework"
    assert any("example-fw-web:1.0.0: its pom" in n for n in fw.notes)
    arts, _n = owncarry.transitive_artifacts([("com.example.fw", "example-fw-core", "1.0.0")], match, repo)
    assert [a for _g, a, _v in arts] == ["example-fw-core", "example-fw-web"]


def test_package_info_is_judged_like_a_class_of_its_package(tmp_path):
    res = _classes(tmp_path, {
        J + "a/package-info.java": "/** docs */\npackage com.example.shop.a;\n",
        J + "b/package-info.java": "@FwPackage\npackage com.example.shop.b;\nimport com.example.fw.core.FwPackage;\n"})
    assert res.carried == {"com.example.shop.a.package-info": f"{BOOT}/src/main/java/com/example/shop/a/package-info.java"}
    assert _why(res)["com.example.shop.b.package-info"][0] == "uses-framework"


def test_a_file_that_is_not_text_in_the_tried_encodings_says_so(tmp_path):
    raw = "package com.example.shop;\npublic class U16 {}\n".encode("utf-16")
    res = _classes(tmp_path, {J + "U16.java": raw})
    assert _why(res)[J + "U16.java"][0] == "unreadable" and _why(res)[J + "U16.java"][1].startswith("encoding")


def test_a_nested_type_shadows_a_left_class_of_the_package(tmp_path):
    res = _classes(tmp_path, {
        J + "MaskingService.java": "package com.example.shop;\nimport com.example.fw.core.X;\npublic class MaskingService {}",
        J + "Wrapper.java": ("package com.example.shop;\npublic class Wrapper {\n"
                             "  static class MaskingService { }\n  MaskingService m = new MaskingService();\n}")})
    assert "com.example.shop.Wrapper" in res.carried


def test_the_cap_keeps_named_rows_and_every_reason_group():
    from sbmig.fwconvert import carry
    from sbmig.fwconvert.carry import LeftRow
    rows = [LeftRow("class", f"com.example.G{i:03d}", "uses-framework") for i in range(250)]
    rows.append(LeftRow("class", "com.example.ZFwFilter", "uses-framework"))
    rows.append(LeftRow("class", "com.example.Uses", "refers-to-left"))
    rows.append(LeftRow("library", "g:a", "framework"))
    capped = carry.cap_rows(rows, 200, keep={"com.example.ZFwFilter"})
    names = [r.name for r in capped]
    assert len(capped) == 200 and "com.example.ZFwFilter" in names
    assert "com.example.Uses" in names and "g:a" in names
    assert names == [r.name for r in rows if r.name in set(names)]               # order unchanged
    assert len(carry.cap_rows(rows[:3], 1, keep={"com.example.G001"})) == 1


# ---- the framework's own poms: parents and versions they manage ----------------------------------------------
FWG = "com/example/fw/"


def _fw_pom(a: str, v: str, body: str = "", parent: tuple[str, str] | None = None) -> str:
    par = (f"<parent><groupId>com.example.fw</groupId><artifactId>{parent[0]}</artifactId>"
           f"<version>{parent[1]}</version></parent>") if parent else ""
    return (f"<project><modelVersion>4.0.0</modelVersion>{par}<groupId>com.example.fw</groupId>"
            f"<artifactId>{a}</artifactId><version>{v}</version>{body}</project>")


def _web_user_project(root: Path) -> Path:
    _write(root, {"pom.xml": POM.format(body="<dependencies>" + FW_DEP + "</dependencies>"),
                  J + "WebUser.java": "package com.example.shop;\nimport com.example.fw.web.FwPaging;\nclass WebUser {}"})
    return root


CORE_JAR = {FWG + "example-fw-core/1.0.0/example-fw-core-1.0.0.jar": _jar(["com/example/fw/core/A.class"])}
WEB_JAR = {FWG + "example-fw-web/1.0.0/example-fw-web-1.0.0.jar": _jar(["com/example/fw/web/FwPaging.class"])}


def _assert_web_user_left(tmp_path, repo: Path):
    own, fw = carry_own(_web_user_project(tmp_path / "proj"), boot_module=BOOT, match=match, local_repo=repo)
    assert "com.example.fw.web" in fw.packages
    assert {r.name: r.why for r in own.rows}["com.example.shop.WebUser"] == "uses-framework"
    return own, fw


def test_a_dependency_inherited_from_the_frameworks_parent_counts(tmp_path):
    repo = _write(tmp_path / "repo", {
        **CORE_JAR, **WEB_JAR,
        FWG + "example-fw-core/1.0.0/example-fw-core-1.0.0.pom": _fw_pom("example-fw-core", "1.0.0",
                                                                         parent=("example-fw-parent", "1.0")),
        FWG + "example-fw-parent/1.0/example-fw-parent-1.0.pom": _fw_pom(
            "example-fw-parent", "1.0", "<dependencies>" + _d("com.example.fw", "example-fw-web",
                                                                "<version>1.0.0</version>") + "</dependencies>")})
    _assert_web_user_left(tmp_path, repo)


def test_a_version_the_parent_manages_through_a_property_counts(tmp_path):
    repo = _write(tmp_path / "repo", {
        **CORE_JAR, **WEB_JAR,
        FWG + "example-fw-core/1.0.0/example-fw-core-1.0.0.pom": _fw_pom(
            "example-fw-core", "1.0.0", "<dependencies>" + _d("com.example.fw", "example-fw-web") + "</dependencies>",
            parent=("example-fw-parent", "1.0")),
        FWG + "example-fw-parent/1.0/example-fw-parent-1.0.pom": _fw_pom(
            "example-fw-parent", "1.0", "<properties><fw.web.version>1.0.0</fw.web.version></properties>"
            "<dependencyManagement><dependencies>" + _d("com.example.fw", "example-fw-web",
                                                        "<version>${fw.web.version}</version>")
            + "</dependencies></dependencyManagement>")})
    _assert_web_user_left(tmp_path, repo)


def test_an_unknown_version_reads_every_version_the_local_repository_holds(tmp_path):
    files = {**CORE_JAR,
             FWG + "example-fw-core/1.0.0/example-fw-core-1.0.0.pom": _fw_pom(
                 "example-fw-core", "1.0.0", "<dependencies>" + _d("com.example.fw", "example-fw-web",
                                                                     "<version>${unknown}</version>")
                 + "</dependencies>"),
             FWG + "example-fw-web/0.9/example-fw-web-0.9.jar": _jar(["com/example/fw/web/old/Old.class"]),
             FWG + "example-fw-web/1.0.0/example-fw-web-1.0.0.jar": b"not a zip"}
    repo = _write(tmp_path / "repo", {**files, f"{FWG}example-fw-web/1.0.1/example-fw-web-1.0.1.jar":
                                                  _jar(["com/example/fw/web/FwPaging.class"])})
    own, fw = _assert_web_user_left(tmp_path, repo)
    assert "com.example.fw.web.old" in fw.packages                      # the union of every version read
    assert any("example-fw-web: no version named; the 3 newest of 3" in n for n in fw.notes)
    assert any("not a readable jar" in n for n in fw.notes)
    again = carry_own(tmp_path / "proj", boot_module=BOOT, match=match, local_repo=repo)
    assert again[1].packages == fw.packages and [r.as_dict() for r in again[0].rows] == [r.as_dict() for r in own.rows]


def test_hostile_framework_repositories_stay_bounded(tmp_path):
    base = tmp_path / "repo" / FWG
    for i in range(5000):
        (base / "example-fw-web" / f"1.{i}").mkdir(parents=True)
    big = "<properties>" + "<p>x</p>" * 400_000 + "</properties>"
    repo = _write(tmp_path / "repo", {
        **CORE_JAR,
        FWG + "example-fw-core/1.0.0/example-fw-core-1.0.0.pom": _fw_pom(
            "example-fw-core", "1.0.0", "<dependencies>" + _d("com.example.fw", "example-fw-web") + "</dependencies>",
            parent=("example-fw-p1", "1")),
        FWG + "example-fw-p1/1/example-fw-p1-1.pom": _fw_pom("example-fw-p1", "1", parent=("example-fw-p2", "1")),
        FWG + "example-fw-p2/1/example-fw-p2-1.pom": _fw_pom("example-fw-p2", "1", parent=("example-fw-p1", "1")),
        FWG + "example-fw-big/1/example-fw-big-1.pom": _fw_pom("example-fw-big", "1", big)})
    arts, notes = owncarry.transitive_artifacts([("com.example.fw", "example-fw-core", "1.0.0")], match, repo)
    assert len([a for a in arts if a[1] == "example-fw-web"]) == owncarry.LOCAL_VERSIONS_CAP
    assert any("cycle" in n for n in notes) and any("20 newest of 5000" in n for n in notes)
    _arts2, notes2 = owncarry.transitive_artifacts([("com.example.fw", "example-fw-big", "1")], match, repo)
    assert any("not readable" in n for n in notes2)


def test_a_system_dependency_on_a_framework_jar_is_one_row(tmp_path):
    _write(tmp_path, {"pom.xml": POM.format(body="<dependencies>" + _d(
        "com.example.fw", "example-fw-core", "<version>1.0.0</version><scope>system</scope>"
        "<systemPath>${project.basedir}/lib/example-fw-core-1.0.0.jar</systemPath>") + "</dependencies>"),
        "lib/example-fw-core-1.0.0.jar": _jar(["com/example/fw/core/A.class"])})
    own, fw = carry_own(tmp_path, boot_module=BOOT, match=match)
    assert [(r.name, r.why) for r in own.rows] == [("com.example.fw:example-fw-core", "framework")]
    assert own.jars == {} and "com.example.fw.core" in fw.packages


# ---- fetched framework jars (v2.1z-dy part 1) ---------------------------------------------


class _Fetch:
    """A stand-in `jar_file`: writes a small jar under `store` for every question, or answers what a test sets."""

    def __init__(self, store: Path, answer=None):
        self.store = store
        self.asked: list[tuple[str, str, str, str]] = []
        self.answer = answer

    def __call__(self, g, a, v, classifier):
        self.asked.append((g, a, v, classifier))
        if self.answer is not None:
            return self.answer(g, a, v, classifier)
        self.store.mkdir(parents=True, exist_ok=True)
        f = self.store / (f"{a}-{v}" + (f"-{classifier}" if classifier else "") + ".jar")
        f.write_bytes(_jar(["com/example/fw/x/X.class"]))
        return f


def _fetch_case(root: Path, deps: str, repo_files: dict[str, bytes], jar_file, **kw) -> tuple[FrameworkTypes, Path]:
    repo = root / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _write(repo, {VDIR + rel: data for rel, data in repo_files.items()})
    _write(root / "p", {"pom.xml": POM.format(body=f"<dependencies>{deps}</dependencies>")})
    tree = PomTree(read_poms(root / "p"))
    return framework_types(root / "p", tree, match=match, name="Example", local_repo=repo, jar_file=jar_file,
                           **kw), repo


FETCH_NOTE = ("com.example.fw:example-fw-core:1.0.0: no plain jar read; example-fw-core-1.0.0-RELEASE.jar fetched "
              "from the repository (declared classifier), given to the port's readers")


def test_a_classifier_jar_no_file_holds_is_fetched(tmp_path):
    fetch = _Fetch(tmp_path / "run")
    fw, _ = _fetch_case(tmp_path, _cls_dep("RELEASE"), {}, fetch)
    got = tmp_path / "run" / "example-fw-core-1.0.0-RELEASE.jar"
    assert fetch.asked == [("com.example.fw", "example-fw-core", "1.0.0", "RELEASE")]
    assert fw.classifier_jars == [str(got)] and fw.notes == [FETCH_NOTE]
    # never package evidence: the by-name decision stays what it was without the file
    assert fw.packages == frozenset() and fw.sources == [] and fw.jar_files == [] and fw.by_name


def test_a_classifier_jar_is_fetched_without_a_local_repository(tmp_path):
    fetch = _Fetch(tmp_path / "run")
    _write(tmp_path / "p", {"pom.xml": POM.format(body=f"<dependencies>{_cls_dep('RELEASE')}</dependencies>")})
    fw = framework_types(tmp_path / "p", PomTree(read_poms(tmp_path / "p")), match=match, jar_file=fetch)
    assert fw.classifier_jars == [str(tmp_path / "run" / "example-fw-core-1.0.0-RELEASE.jar")]
    assert fw.notes == [FETCH_NOTE]


def test_a_local_classifier_file_wins_and_the_callable_is_not_asked(tmp_path):
    fetch = _Fetch(tmp_path / "run")
    fw, repo = _fetch_case(tmp_path, _cls_dep("RELEASE"),
                           {"example-fw-core-1.0.0-RELEASE.jar": _jar(["com/example/fw/x/X.class"])}, fetch)
    assert fetch.asked == []
    assert fw.classifier_jars == [str(repo / VDIR / "example-fw-core-1.0.0-RELEASE.jar")]
    # the local-only note is the note of the code before
    assert fw.notes == [("com.example.fw:example-fw-core:1.0.0: no plain jar read; the local repository holds "
                         "example-fw-core-1.0.0-RELEASE.jar (declared classifier), given to the port's readers")]


def test_two_classifiers_one_local_one_fetched(tmp_path):
    fetch = _Fetch(tmp_path / "run")
    _write(tmp_path / "p", {"mod/pom.xml": POM.format(body=(
        "<dependencyManagement><dependencies>" + _cls_dep("alpha") + "</dependencies></dependencyManagement>"
    )).replace("shop-app", "shop-mod")})
    fw, repo = _fetch_case(tmp_path, _cls_dep("zeta"),
                           {"example-fw-core-1.0.0-zeta.jar": _jar(["com/example/fw/x/X.class"])}, fetch)
    assert fetch.asked == [("com.example.fw", "example-fw-core", "1.0.0", "alpha")]
    assert fw.classifier_jars == [str(tmp_path / "run" / "example-fw-core-1.0.0-alpha.jar"),
                                  str(repo / VDIR / "example-fw-core-1.0.0-zeta.jar")]
    assert fw.notes == [("com.example.fw:example-fw-core:1.0.0: no plain jar read; the local repository holds "
                         "example-fw-core-1.0.0-zeta.jar (declared classifier); example-fw-core-1.0.0-alpha.jar "
                         "fetched from the repository (declared classifier), given to the port's readers")]


def test_the_plain_jar_read_as_bytes_becomes_a_jar_file(tmp_path):
    fetch = _Fetch(tmp_path / "run")
    fw, _ = _fetch_case(tmp_path, FW_DEP, {}, fetch, jar_bytes=lambda g, a, v: _jar(["com/example/fw/b/B.class"]))
    assert fetch.asked == [("com.example.fw", "example-fw-core", "1.0.0", "")]
    assert fw.packages == {"com.example.fw.b"} and fw.sources == ["example-fw-core-1.0.0.jar (repository)"]
    assert fw.jar_files == [str(tmp_path / "run" / "example-fw-core-1.0.0.jar")] and fw.classifier_jars == []
    assert fw.notes == []


def test_the_plain_jar_bytes_still_count_when_the_file_is_refused(tmp_path):
    fetch = _Fetch(tmp_path / "run", answer=lambda *_: tmp_path / "missing.jar")
    fw, _ = _fetch_case(tmp_path, FW_DEP, {}, fetch, jar_bytes=lambda g, a, v: _jar(["com/example/fw/b/B.class"]))
    assert fw.packages == {"com.example.fw.b"} and fw.jar_files == []
    assert fw.notes == ["com.example.fw:example-fw-core:1.0.0: the downloaded example-fw-core-1.0.0.jar was not used "
                        "(no such file)"]


def _answers(tmp_path: Path, monkeypatch):
    d = tmp_path / "answers"
    d.mkdir()
    (d / "dir.jar").mkdir()
    real = d / "real.jar"
    real.write_bytes(_jar(["com/example/fw/x/X.class"]))
    (d / "link.jar").symlink_to(real)
    big = d / "big.jar"
    big.write_bytes(b"x" * 64)
    return {
        "missing": (lambda *_: d / "missing.jar", "no such file"),
        "directory": (lambda *_: d / "dir.jar", "not a regular file"),
        "symlink": (lambda *_: d / "link.jar", "not a regular file"),
        "too large": (lambda *_: big, "larger than 0 MB"),
        "not a path": (lambda *_: 42, "not a path"),
        "nul": (lambda *_: str(d / "a\x00.jar"), "no such file"),
    }


@pytest.mark.parametrize("kind", ["missing", "directory", "symlink", "too large", "not a path", "nul"])
def test_a_refused_answer_is_ignored_with_a_note(tmp_path, monkeypatch, kind):
    answer, why = _answers(tmp_path, monkeypatch)[kind]
    if kind == "too large":
        monkeypatch.setattr(owncarry, "JAR_MAX_BYTES", 10)
    fw, _ = _fetch_case(tmp_path, _cls_dep("RELEASE"), {}, _Fetch(tmp_path / "run", answer=answer))
    assert fw.classifier_jars == [] and fw.jar_files == []
    assert fw.notes == [f"com.example.fw:example-fw-core:1.0.0: the downloaded example-fw-core-1.0.0-RELEASE.jar "
                        f"was not used ({why})", NOTE_NONE]


def test_a_callable_that_raises_is_a_note_and_never_an_exception(tmp_path):
    def boom(*_):
        raise RuntimeError("secret://user:pw@host")
    fw, _ = _fetch_case(tmp_path, _cls_dep("RELEASE"), {}, _Fetch(tmp_path / "run", answer=boom))
    assert fw.classifier_jars == []
    assert fw.notes == ["com.example.fw:example-fw-core:1.0.0: the repository download failed (RuntimeError)",
                        NOTE_NONE]
    fw, _ = _fetch_case(tmp_path / "plain", FW_DEP, {}, _Fetch(tmp_path / "run", answer=boom),
                        jar_bytes=lambda g, a, v: _jar(["com/example/fw/b/B.class"]))
    assert fw.packages == {"com.example.fw.b"} and fw.jar_files == []
    assert fw.notes == ["com.example.fw:example-fw-core:1.0.0: the repository download failed (RuntimeError)"]


def test_the_same_path_twice_is_held_once(tmp_path):
    one = tmp_path / "one.jar"
    one.write_bytes(_jar(["com/example/fw/x/X.class"]))
    _write(tmp_path / "p", {"mod/pom.xml": POM.format(body=(
        "<dependencies>" + _cls_dep("alpha") + "</dependencies>")).replace("shop-app", "shop-mod")})
    fw, _ = _fetch_case(tmp_path, _cls_dep("zeta"), {}, _Fetch(tmp_path / "run", answer=lambda *_: one))
    assert fw.classifier_jars == [str(one)]


@pytest.mark.parametrize("classifier", ["sub/x", "a\\b", "a..b", "..", "${missing}", "-lead", "x" * 65, "C:x"])
def test_a_hostile_classifier_never_reaches_the_callable(tmp_path, classifier):
    fetch = _Fetch(tmp_path / "run")
    fw, _ = _fetch_case(tmp_path, _cls_dep(classifier), {}, fetch)
    assert fetch.asked == [] and fw.classifier_jars == [] and fw.notes == [NOTE_NONE]


@pytest.mark.parametrize("classifier", ["", "RELEASE"])
@pytest.mark.parametrize("g, a, v", [
    ("..", "example-fw-core", "1.0.0"),
    ("com..example", "example-fw-core", "1.0.0"),
    (".com.example", "example-fw-core", "1.0.0"),
    ("com.example.fw", "..", "1.0.0"),
    ("com.example.fw", "sub/core", "1.0.0"),
    ("com.example.fw", "example-fw-core", "../1"),
    ("com.example.fw", "example-fw-core", "1\\0"),
    ("C:.x", "example-fw-core", "1.0.0"),
])
def test_hostile_coordinates_never_reach_the_callable(tmp_path, classifier, g, a, v):
    fetch = _Fetch(tmp_path / "run")
    dep = (f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId><version>{v}</version>"
           + (f"<classifier>{classifier}</classifier>" if classifier else "") + "</dependency>")
    _write(tmp_path / "p", {"pom.xml": POM.format(body=f"<dependencies>{dep}</dependencies>")})
    tree = PomTree(read_poms(tmp_path / "p"))
    fw = framework_types(tmp_path / "p", tree, match=lambda _g, _a: True, local_repo=tmp_path / "repo",
                         jar_bytes=lambda *_: _jar(["com/example/fw/b/B.class"]), jar_file=fetch)
    assert fetch.asked == [] and fw.classifier_jars == [] and fw.jar_files == []


def test_a_control_character_never_reaches_the_callable(tmp_path, monkeypatch):
    monkeypatch.setattr(owncarry, "framework_artifacts",
                        lambda tree, match: [("com.example.fw", "example-fw-core", "1.0\x00")])
    monkeypatch.setattr(owncarry, "transitive_artifacts", lambda arts, match, repo: (arts, []))
    monkeypatch.setattr(owncarry, "declared_classifiers",
                        lambda tree: {"com.example.fw:example-fw-core": {"RELEASE"}})
    fetch = _Fetch(tmp_path / "run")
    fw = framework_types(tmp_path / "p", _fw_tree(tmp_path / "p"), match=match, local_repo=tmp_path / "repo",
                         jar_bytes=lambda *_: _jar(["com/example/fw/b/B.class"]), jar_file=fetch)
    assert fetch.asked == [] and fw.classifier_jars == [] and fw.jar_files == []


def test_no_version_never_asks_the_callable(tmp_path):
    fetch = _Fetch(tmp_path / "run")
    dep = FW_DEP.replace("<version>1.0.0</version>", "").replace("</artifactId>",
                                                                  "</artifactId><classifier>RELEASE</classifier>")
    fw, _ = _fetch_case(tmp_path, dep, {}, fetch)
    assert fetch.asked == [] and fw.classifier_jars == []


def _comparable(fw: FrameworkTypes) -> tuple:
    return (fw.packages, fw.sources, fw.jar_files, fw.classifier_jars, fw.notes, fw.by_name, fw.by_package)


@pytest.mark.parametrize("deps, files, with_bytes", [
    ("TEN", {f"example-fw-core-1.0.0-c{i:02d}.jar": None for i in range(10)}, False),
    ("RELEASE", {}, False),
    ("RELEASE", {"example-fw-core-1.0.0-RELEASE.jar": None}, False),
    ("RELEASE", {"example-fw-core-1.0.0.jar": None}, False),
    ("", {}, True),
    ("", {}, False),
    ("RELEASE", {}, True),
])
def test_jar_file_none_is_the_code_before_value_for_value(tmp_path, deps, files, with_bytes):
    jar = _jar(["com/example/fw/x/X.class"])
    files = {k: jar for k in files}
    dep = ("".join(_cls_dep(f"c{i:02d}") for i in range(10)) if deps == "TEN"
           else _cls_dep(deps) if deps else FW_DEP)
    kw = {"jar_bytes": (lambda g, a, v: jar)} if with_bytes else {}
    without, _ = _fetch_case(tmp_path / "a", dep, files, None, **kw)
    _write(tmp_path / "b" / "repo", {VDIR + rel: data for rel, data in files.items()})
    _write(tmp_path / "b" / "p", {"pom.xml": POM.format(body=f"<dependencies>{dep}</dependencies>")})
    plain = framework_types(tmp_path / "b" / "p", PomTree(read_poms(tmp_path / "b" / "p")), match=match,
                            name="Example", local_repo=tmp_path / "b" / "repo", **kw)
    norm = lambda fw, base: tuple(str(x).replace(str(base), "<root>") for x in _comparable(fw))  # noqa: E731
    assert norm(without, tmp_path / "a") == norm(plain, tmp_path / "b")


def test_carry_own_passes_jar_file_through(tmp_path):
    fetch = _Fetch(tmp_path / "run")
    _write(tmp_path / "p", {"pom.xml": POM.format(body=f"<dependencies>{_cls_dep('RELEASE')}</dependencies>")})
    _own, fw = carry_own(tmp_path / "p", boot_module=BOOT, match=match, jar_file=fetch)
    assert fw.classifier_jars == [str(tmp_path / "run" / "example-fw-core-1.0.0-RELEASE.jar")]
    assert fetch.asked == [("com.example.fw", "example-fw-core", "1.0.0", "RELEASE")]


def _many_classifiers(root: Path, n: int, local: bool, jar_file=None):
    deps = "".join(_cls_dep(f"c{i:02d}") for i in range(n))
    files = {f"example-fw-core-1.0.0-c{i:02d}.jar": _jar(["com/example/fw/x/X.class"]) for i in range(n)} \
        if local else {}
    return _fetch_case(root, deps, files, jar_file)


def test_without_jar_file_every_declared_classifier_is_looked_at_as_before(tmp_path):
    # the notes go into convert/carry.json: a run with the port off must write what it wrote before
    fw, repo = _many_classifiers(tmp_path / "local", 10, local=True)
    names = [f"example-fw-core-1.0.0-c{i:02d}.jar" for i in range(10)]
    assert fw.classifier_jars == [str(repo / VDIR / n) for n in names]
    assert fw.notes == ["com.example.fw:example-fw-core:1.0.0: no plain jar read; the local repository holds "
                        + ", ".join(names) + " (declared classifier), given to the port's readers"]


def test_at_most_eight_declared_classifiers_are_looked_at_with_jar_file(tmp_path):
    fw, repo = _many_classifiers(tmp_path / "local", 10, local=True, jar_file=_Fetch(tmp_path / "unused"))
    assert fw.classifier_jars == [str(repo / VDIR / f"example-fw-core-1.0.0-c{i:02d}.jar") for i in range(8)]
    assert fw.notes[0] == "com.example.fw:example-fw-core: 2 more declared classifiers not looked at"
    fetch = _Fetch(tmp_path / "run")
    fw, _ = _many_classifiers(tmp_path / "fetch", 10, local=False, jar_file=fetch)
    assert [c for *_x, c in fetch.asked] == [f"c{i:02d}" for i in range(8)]
    assert len(fw.classifier_jars) == 8
    assert fw.notes[0] == "com.example.fw:example-fw-core: 2 more declared classifiers not looked at"


def test_eight_declared_classifiers_give_no_note(tmp_path):
    fw, _ = _many_classifiers(tmp_path, 8, local=True)
    assert len(fw.classifier_jars) == 8 and not any("not looked at" in n for n in fw.notes)
