"""Source folders of the carry (docs/INTERFACES.md "v2.1z-dq", part 3): declared roots extended by compiler
compileSourceRoots and build-helper add-source, resolved with the poms' properties; inferred folders for Java files
outside them, each named once in ``skipped``; bounded and exception-free on hostile input."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from sbmig.fwconvert import owncarry
from sbmig.fwconvert.carry import FrameworkTypes
from sbmig.fwconvert.owncarry import (
    PACKAGE_MISMATCH,
    PomTree,
    carry_classes,
    carry_roots,
    has_java_sources,
    read_poms,
    source_plan,
    source_roots,
)

BOOT = "app-boot"
FW = FrameworkTypes(packages=frozenset({"com.example.fw.core"}))
LINE = "{folder}: {n} Java source(s) outside the Maven source folders were treated as the project's sources"


def _write(root: Path, files: dict[str, str | bytes]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8")
    return root


def _pom(body: str = "", parent: str = "", artifact: str = "web") -> str:
    return (f"<project><modelVersion>4.0.0</modelVersion>{parent}<groupId>com.example.shop</groupId>"
            f"<artifactId>{artifact}</artifactId><version>1</version>{body}</project>")


def _cls(pkg: str, name: str, body: str = "") -> str:
    return f"package {pkg};\npublic class {name} {{ {body} }}\n"


def _roots(root: Path) -> list[str]:
    return source_roots(PomTree(read_poms(root)))


def _carry(root: Path, **kw):
    return carry_classes(root, PomTree(read_poms(root)), boot_module=BOOT, fw=FW, **kw)


APP = _pom("<packaging>pom</packaging><modules><module>WEB</module></modules>"
           "<properties><DIR_DEV>${basedir}/../../DEV</DIR_DEV></properties>", artifact="app")
PARENT = "<parent><groupId>com.example.shop</groupId><artifactId>app</artifactId><version>1</version></parent>"
COMPILE_DEV = ("<build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><executions>"
               "<execution><id>default-compile</id><phase>none</phase></execution>"
               "<execution><id>compile-dev</id><phase>compile</phase><goals><goal>compile</goal></goals>"
               "<configuration><compileSourceRoots><compileSourceRoot>${DIR_DEV}/src</compileSourceRoot>"
               "</compileSourceRoots></configuration></execution></executions></plugin></plugins></build>")


# ---- 선언한 폴더 ---------------------------------------------------------------------------


def test_a_compiler_execution_resolved_through_the_parent_property(tmp_path):
    _write(tmp_path, {"APP/pom.xml": APP, "APP/WEB/pom.xml": _pom(COMPILE_DEV, PARENT)})
    assert _roots(tmp_path) == ["APP/src/main/java", "APP/WEB/src/main/java", "DEV/src"]


def test_plugin_configuration_helper_sources_and_project_basedir(tmp_path):
    body = ("<properties><gen>target/gen</gen></properties><build><plugins>"
            "<plugin><artifactId>maven-compiler-plugin</artifactId><configuration><compileSourceRoots>"
            "<!-- a comment --><r>${project.basedir}/extra</r></compileSourceRoots></configuration></plugin>"
            "<plugin><groupId>org.codehaus.mojo</groupId><artifactId>build-helper-maven-plugin</artifactId>"
            "<executions><execution><goals><goal>add-source</goal></goals><configuration><sources>"
            "<source>${basedir}/more</source><source>src/test/java</source></sources></configuration></execution>"
            "<execution><goals><goal>add-test-source</goal></goals><configuration><sources>"
            "<source>tests</source></sources></configuration></execution></executions></plugin>"
            "</plugins></build>")
    _write(tmp_path, {"m/pom.xml": _pom(body)})
    assert _roots(tmp_path) == ["m/src/main/java", "m/extra", "m/more"]


def test_test_compile_and_switched_off_executions_are_not_sources(tmp_path):
    body = ("<build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><executions>"
            "<execution><id>off</id><phase>none</phase><configuration><compileSourceRoots><r>off</r>"
            "</compileSourceRoots></configuration></execution>"
            "<execution><id>t</id><goals><goal>testCompile</goal></goals><configuration><compileSourceRoots>"
            "<r>tst</r></compileSourceRoots></configuration></execution>"
            "<execution><id>default-testCompile</id><configuration><compileSourceRoots><r>tst2</r>"
            "</compileSourceRoots></configuration></execution>"
            "</executions></plugin></plugins></build>")
    _write(tmp_path, {"pom.xml": _pom(body)})
    assert _roots(tmp_path) == ["src/main/java"]


@pytest.mark.parametrize("value", ["/opt/src", "C:/work/src", "${basedir}/../../outside", "${unknown}/src",
                                   "${a}"])
def test_a_value_outside_the_tree_or_unresolved_is_skipped(tmp_path, value):
    body = ("<properties><a>${b}</a><b>${a}</b></properties><build><plugins><plugin>"
            "<artifactId>maven-compiler-plugin</artifactId><configuration><compileSourceRoots>"
            f"<r>{value}</r></compileSourceRoots></configuration></plugin></plugins></build>")
    _write(tmp_path, {"pom.xml": _pom(body)})
    assert _roots(tmp_path) == ["src/main/java"]


def test_a_property_that_doubles_itself_stays_cheap(tmp_path):
    props = "".join(f"<p{i}>${{p{i + 1}}}${{p{i + 1}}}</p{i}>" for i in range(30)) + "<p30>x</p30>"
    body = (f"<properties>{props}</properties><build><plugins><plugin><artifactId>maven-compiler-plugin"
            "</artifactId><configuration><compileSourceRoots><r>${p0}</r></compileSourceRoots></configuration>"
            "</plugin></plugins></build>")
    _write(tmp_path, {"pom.xml": _pom(body)})
    started = time.monotonic()
    assert _roots(tmp_path) == ["src/main/java"]
    assert time.monotonic() - started < 2


def test_classes_of_a_compiled_folder_are_carried_without_a_line(tmp_path):
    _write(tmp_path, {"APP/pom.xml": APP, "APP/WEB/pom.xml": _pom(COMPILE_DEV, PARENT),
                      "DEV/src/com/example/shop/A.java": _cls("com.example.shop", "A")})
    res = _carry(tmp_path)
    assert res.carried == {"com.example.shop.A": f"{BOOT}/src/main/java/com/example/shop/A.java"}
    assert res.skipped == [] and res.rows == []


# ---- 찾은 폴더 -----------------------------------------------------------------------------


def _ant(tmp_path: Path) -> Path:
    return _write(tmp_path, {
        "APP/pom.xml": _pom("<packaging>pom</packaging>", artifact="app"),
        "DEV/src/com/example/shop/A.java": _cls("com.example.shop", "A"),
        "DEV/src/com/example/shop/util/B.java": _cls("com.example.shop.util", "B", "A a;"),
        "DEV/batch/com/example/job/J.java": _cls("com.example.job", "J"),
        "DEV/test/com/example/shop/T.java": "package com.example.wrong;\nclass T {}\n",
        "DEV/nopkg/Main.java": "public class Main {}\n",
        "APP/src/test/java/com/example/X.java": _cls("com.example", "X"),
        "DEV/target/com/example/G.java": _cls("com.example", "G"),
        "DEV/node_modules/com/example/N.java": _cls("com.example", "N"),
    })


def test_folders_are_inferred_from_the_package_line(tmp_path):
    root = _ant(tmp_path)
    plan = source_plan(root, PomTree(read_poms(root)))
    assert [f for f, _ in plan.inferred] == ["DEV/src", "DEV/batch"]
    assert [r for r, _ in plan.inferred[0][1]] == ["DEV/src/com/example/shop/A.java",
                                                   "DEV/src/com/example/shop/util/B.java"]
    assert sorted((r.name, r.why, r.ref) for r in plan.rows) == [
        ("DEV/nopkg/Main.java", "unreadable", "no package declaration"),
        ("DEV/test/com/example/shop/T.java", "unreadable", PACKAGE_MISMATCH)]
    assert carry_roots(root) == ["APP/src/main/java", "DEV/src", "DEV/batch"]


def test_inferred_classes_are_carried_and_each_folder_is_named_once(tmp_path):
    res = _carry(_ant(tmp_path))
    assert sorted(res.carried) == ["com.example.job.J", "com.example.shop.A", "com.example.shop.util.B"]
    assert res.skipped == [LINE.format(folder="DEV/src", n=2), LINE.format(folder="DEV/batch", n=1)]
    assert {r.file for r in res.rows if r.why == "unreadable"} == {"DEV/nopkg/Main.java",
                                                                  "DEV/test/com/example/shop/T.java"}


def _hollow_war(files: dict[str, str | bytes] | None = None) -> dict[str, str | bytes]:
    """A reactor whose WAR module compiles nothing and whose jar module has sources of its own."""
    base: dict[str, str | bytes] = {
        "pom.xml": _pom("<packaging>pom</packaging><modules><module>web</module><module>core</module></modules>",
                        artifact="app"),
        "web/pom.xml": _pom("<packaging>war</packaging>", PARENT, artifact="web"),
        "core/pom.xml": _pom("", PARENT, artifact="core"),
        "core/src/main/java/com/example/A.java": _cls("com.example", "A")}
    base.update(files or {})
    return base


def test_a_declared_folder_wins_over_an_inferred_copy(tmp_path):
    _write(tmp_path, _hollow_war({"old/com/example/A.java": _cls("com.example", "A", "int old;"),
                                  "old/com/example/B.java": _cls("com.example", "B")}))
    res = _carry(tmp_path)
    dup = [r for r in res.rows if r.why == "duplicate"]
    assert [(r.file, r.ref) for r in dup] == [("old/com/example/A.java", "core/src/main/java/com/example/A.java")]
    assert sorted(res.carried) == ["com.example.A", "com.example.B"]
    # the line counts only the files taken as the project's classes
    assert res.skipped == [LINE.format(folder="old", n=1)]


def test_the_more_populated_inferred_folder_wins(tmp_path):
    _write(tmp_path, {"a/com/example/A.java": _cls("com.example", "A", "int a;"),
                      "z/com/example/A.java": _cls("com.example", "A", "int z;"),
                      "z/com/example/B.java": _cls("com.example", "B")})
    res = _carry(tmp_path)
    assert [(r.file, r.ref) for r in res.rows if r.why == "duplicate"] == [
        ("a/com/example/A.java", "z/com/example/A.java")]
    # a folder whose files all lost gets no line: its rows say what happened
    assert res.skipped == [LINE.format(folder="z", n=2)]


def test_a_folder_of_duplicates_and_unreadable_files_gets_no_line(tmp_path):
    _write(tmp_path, _hollow_war({"core/src/main/java/com/shop/S.java": _cls("com.shop", "S"),
                                  "bak/com/shop/S.java": _cls("com.shop", "S", "int old;"),
                                  "bak/com/shop/E.java": b"package com.shop;\n" + b"x" * (5 * 1024 * 1024),
                                  "lib/org/lib/L.java": "package org.lib;\nimport com.example.fw.core.FwResult;\n"
                                                        "public class L { FwResult r; }\n"}))
    # com.example would be an own package and hide the framework package under it
    (tmp_path / "core/src/main/java/com/example/A.java").unlink()
    res = _carry(tmp_path)
    assert {r.why for r in res.rows} == {"duplicate", "unreadable", "uses-framework"}
    assert res.skipped == [LINE.format(folder="lib", n=1)]


def test_a_declared_test_folder_and_a_root_file_are_handled(tmp_path):
    _write(tmp_path, {"pom.xml": _pom("<build><testSourceDirectory>checks</testSourceDirectory></build>"),
                      "checks/com/example/C.java": _cls("com.example", "C"),
                      "com/example/R.java": _cls("com.example", "R")})
    res = _carry(tmp_path)
    assert sorted(res.carried) == ["com.example.R"]
    assert res.skipped == [LINE.format(folder=".", n=1)]


def test_a_standard_tree_has_no_inferred_folder(tmp_path):
    _write(tmp_path, {"pom.xml": _pom(), "src/main/java/com/example/A.java": _cls("com.example", "A"),
                      "src/test/java/com/example/AT.java": _cls("com.example", "AT")})
    plan = source_plan(tmp_path, PomTree(read_poms(tmp_path)))
    assert plan.inferred == [] and plan.rows == []
    assert _carry(tmp_path).skipped == []


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_links_are_never_followed(tmp_path):
    outside = _write(tmp_path / "outside", {"com/example/L.java": _cls("com.example", "L")})
    root = _write(tmp_path / "root", {"lib/com/example/A.java": _cls("com.example", "A")})
    os.symlink(outside / "com", root / "lib" / "linked")
    os.symlink(outside / "com/example/L.java", root / "lib/com/example/L.java")
    res = _carry(root)
    assert sorted(res.carried) == ["com.example.A"]


def test_has_java_sources(tmp_path):
    assert not has_java_sources(_write(tmp_path / "a", {"src/test/java/com/x/T.java": _cls("com.x", "T")}))
    assert has_java_sources(_write(tmp_path / "b", {"x/Y.java": "class Y {}"}))       # a row is still looked at
    assert has_java_sources(_write(tmp_path / "c", {"src/main/java/Y.java": "class Y {}"}))
    assert not has_java_sources(tmp_path / "missing")


# ---- 적대적인 입력 -------------------------------------------------------------------------


def test_a_hostile_package_line_stays_cheap(tmp_path):
    long_pkg = ".".join(["a"] * 200_000)
    _write(tmp_path, {"x/H1.java": f"package {long_pkg};\nclass H1 {{}}\n",
                      "x/H2.java": "package " + "a" * 3_000_000,
                      "x/H3.java": ("package a . " * 300_000),
                      "x/H4.java": "/*" + "x" * 3_000_000})
    started = time.monotonic()
    res = _carry(tmp_path)
    assert time.monotonic() - started < 5
    assert res.carried == {} and {r.file for r in res.rows} == {"x/H1.java", "x/H2.java", "x/H3.java", "x/H4.java"}


def test_a_deep_tree_and_long_names_stay_cheap(tmp_path):
    deep = "/".join(["d"] * 60)
    name = "n" * 200
    files = {f"{deep}/{name}{i}/com/example/C{i}.java": _cls("com.example", f"C{i}") for i in range(20)}
    _write(tmp_path, files)
    started = time.monotonic()
    res = _carry(tmp_path)
    assert time.monotonic() - started < 5
    assert len(res.carried) == 20 and len(res.skipped) == 20 and res.rows == []


def test_the_walk_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(owncarry, "JAVA_CAP", 3)
    _write(tmp_path, {f"s/com/example/C{i}.java": _cls("com.example", f"C{i}") for i in range(10)})
    res = _carry(tmp_path)
    assert len(res.carried) == 3
    monkeypatch.setattr(owncarry, "WALK_CAP", 2)
    assert len(_carry(tmp_path).carried) == 2


def test_an_unreadable_file_is_a_row_not_an_exception(tmp_path, monkeypatch):
    _write(tmp_path, {"s/com/example/A.java": _cls("com.example", "A"),
                      "s/com/example/U.java": b"\xff\xfepackage"})
    res = _carry(tmp_path)
    assert sorted(res.carried) == ["com.example.A"]
    assert [r.ref for r in res.rows] == ["encoding: not readable as text in UTF-8, MS949 or Latin-1"]

    tree = PomTree(read_poms(tmp_path))

    def boom(*a, **k):
        raise OSError("walk failed")
    monkeypatch.setattr(owncarry.os, "walk", boom)
    plan = source_plan(tmp_path, tree)
    assert plan.inferred == [] and plan.declared == ["src/main/java"]


# ---- 언제 찾는지 ---------------------------------------------------------------------------

STRAYS = {"docs/samples/com/example/s/SampleHelper.java": _cls("com.example.s", "SampleHelper"),
          "backup/old/com/example/o/OldController.java": _cls("com.example.o", "OldController")}


def _plan(root: Path):
    return source_plan(root, PomTree(read_poms(root)))


def _nothing_inferred(root: Path) -> None:
    plan = _plan(root)
    assert plan.inferred == [] and plan.rows == []
    res = _carry(root)
    assert res.skipped == [] and not any("Sample" in n or "Old" in n for n in res.carried)
    assert carry_roots(root) == source_roots(PomTree(read_poms(root)))


def test_a_war_with_sources_infers_nothing(tmp_path):
    _write(tmp_path, {"pom.xml": _pom("<packaging>war</packaging>"),
                      "src/main/java/com/example/A.java": _cls("com.example", "A"), **STRAYS})
    _nothing_inferred(tmp_path)


def test_a_hollow_war_beside_a_jar_with_sources_infers(tmp_path):
    _write(tmp_path, _hollow_war({"DEV/src/com/example/w/W.java": _cls("com.example.w", "W")}))
    assert [f for f, _ in _plan(tmp_path).inferred] == ["DEV/src"]
    assert sorted(_carry(tmp_path).carried) == ["com.example.A", "com.example.w.W"]


def test_no_war_and_a_jar_with_sources_infers_nothing(tmp_path):
    _write(tmp_path, {"pom.xml": _pom(), "src/main/java/com/example/A.java": _cls("com.example", "A"), **STRAYS})
    _nothing_inferred(tmp_path)


def test_no_war_and_poms_that_compile_nothing_infer(tmp_path):
    _write(tmp_path, {"APP/pom.xml": _pom("<packaging>pom</packaging>", artifact="app"),
                      "DEV/src/com/example/A.java": _cls("com.example", "A")})
    assert [f for f, _ in _plan(tmp_path).inferred] == ["DEV/src"]


def test_a_war_compiling_a_folder_outside_itself_infers_nothing(tmp_path):
    _write(tmp_path, {"APP/pom.xml": APP, "APP/WEB/pom.xml": _pom("<packaging>war</packaging>" + COMPILE_DEV, PARENT),
                      "DEV/src/com/example/A.java": _cls("com.example", "A"),
                      "DEV/backup/src/com/example/A.java": _cls("com.example", "A", "int old;"), **STRAYS})
    _nothing_inferred(tmp_path)
    res = _carry(tmp_path)
    assert sorted(res.carried) == ["com.example.A"] and res.rows == []


def test_a_war_whose_folder_holds_no_java_infers(tmp_path):
    _write(tmp_path, {"pom.xml": _pom("<packaging>war</packaging>"),
                      "src/main/java/README.txt": "no sources here\n",
                      "DEV/src/com/example/A.java": _cls("com.example", "A")})
    assert [f for f, _ in _plan(tmp_path).inferred] == ["DEV/src"]


def test_the_check_reads_no_file_outside_the_declared_folders(tmp_path, monkeypatch):
    _write(tmp_path, {"pom.xml": _pom("<packaging>war</packaging>"),
                      "src/main/java/com/example/A.java": _cls("com.example", "A"), **STRAYS})
    read: list[str] = []
    real = owncarry._read_head
    monkeypatch.setattr(owncarry, "_read_head", lambda path, limit: read.append(str(path)) or real(path, limit))
    _carry(tmp_path)
    assert read == []


# ---- 백업 이름의 폴더 ------------------------------------------------------------------------

from sbmig.fwconvert.naming import BACKUP_WORDS, backup_like  # noqa: E402


@pytest.mark.parametrize("folder", ["DEV/old_src", "src.bak", "src_20240101", "WebContent_old", "Copy of src",
                                    "backup/src", "DEV/백업/src", "a/SRC-ORIG", "tmp", "x/archived-2019"])
def test_backup_like_matches(folder):
    assert backup_like(folder)


@pytest.mark.parametrize("folder", ["oldsrc", "golden", "template", "DEV/src", "src_2024", "", "a/olden/src"])
def test_backup_like_does_not_match(folder):
    assert not backup_like(folder)


def test_backup_words_extend():
    assert not backup_like("legacy_src")
    assert backup_like("legacy_src", list(BACKUP_WORDS) + ["legacy"])


def _two_folders(tmp_path: Path, live: int, old: int, old_name: str = "DEV/old_src") -> Path:
    files: dict[str, str | bytes] = {"APP/pom.xml": _pom("<packaging>pom</packaging>", artifact="app")}
    for i in range(live):
        files[f"DEV/src/com/example/r/C{i}.java"] = _cls("com.example.r", f"C{i}", "int live;")
    for i in range(old):
        name = f"C{i}" if i < live else f"Extra{i}"
        files[f"{old_name}/com/example/r/{name}.java"] = _cls("com.example.r", name, "int old;")
    return _write(tmp_path, files)


def test_a_bigger_backup_folder_loses(tmp_path):
    root = _two_folders(tmp_path, 8, 13)
    res = _carry(root)
    assert [f for f, _ in source_plan(root, PomTree(read_poms(root))).inferred] == ["DEV/src", "DEV/old_src"]
    assert res.files and all("int live;" in f.text for f in res.files if "/C" in f.path)
    dup = sorted((r.file, r.ref) for r in res.rows if r.why == "duplicate")
    assert dup == sorted((f"DEV/old_src/com/example/r/C{i}.java", f"DEV/src/com/example/r/C{i}.java") for i in range(8))
    # the five extras exist only in the backup folder: carried, and the line names the folder they came from
    assert sorted(n for n in res.carried if "Extra" in n) == sorted(f"com.example.r.Extra{i}" for i in range(8, 13))
    assert res.skipped == [LINE.format(folder="DEV/src", n=8), LINE.format(folder="DEV/old_src", n=5)]


def test_a_smaller_backup_folder_loses_as_before(tmp_path):
    res = _carry(_two_folders(tmp_path, 8, 3))
    assert sorted(r.file for r in res.rows if r.why == "duplicate") == [
        f"DEV/old_src/com/example/r/C{i}.java" for i in range(3)]
    assert res.skipped == [LINE.format(folder="DEV/src", n=8)]


def test_two_live_folders_go_by_size(tmp_path):
    root = _two_folders(tmp_path, 3, 5, old_name="DEV/source")
    res = _carry(root)
    assert sorted(r.file for r in res.rows if r.why == "duplicate") == [
        f"DEV/src/com/example/r/C{i}.java" for i in range(3)]


def test_a_package_directory_named_old_is_not_a_backup_folder(tmp_path):
    _write(tmp_path, {"APP/pom.xml": _pom("<packaging>pom</packaging>", artifact="app"),
                      "DEV/src/com/example/old/X.java": _cls("com.example.old", "X", "int live;"),
                      "DEV/src/com/example/backup/Y.java": _cls("com.example.backup", "Y"),
                      "DEV/lib/com/example/old/X.java": _cls("com.example.old", "X", "int lib;"),
                      "DEV/lib/com/example/old/Z.java": _cls("com.example.old", "Z"),
                      "DEV/lib/com/example/old/W.java": _cls("com.example.old", "W")})
    plan = source_plan(tmp_path, PomTree(read_poms(tmp_path)))
    # both folders are live; the fuller one wins as before
    assert [f for f, _ in plan.inferred] == ["DEV/lib", "DEV/src"]


def test_the_word_list_is_passed_through(tmp_path):
    root = _two_folders(tmp_path, 3, 5, old_name="DEV/legacy_src")
    res = _carry(root, backup_words=list(BACKUP_WORDS) + ["legacy"])
    assert sorted(r.file for r in res.rows if r.why == "duplicate") == [
        f"DEV/legacy_src/com/example/r/C{i}.java" for i in range(3)]


# ---- 번호가 붙은 백업 이름 ---------------------------------------------------------------------

NUMBERED = ["DEV/aa_backup000", "src_bak2", "config_old1", "백업2", "bak01", "x/old7/y"]
NOT_NUMBERED = ["oldsrc", "backups2old", "golden", "template", "temporary", "2old", "v2", "src2", "a/2bak/b"]


@pytest.mark.parametrize("folder", NUMBERED)
def test_a_numbered_backup_name_is_backup_like(folder):
    assert backup_like(folder)


@pytest.mark.parametrize("folder", NOT_NUMBERED)
def test_other_names_with_digits_are_not(folder):
    assert not backup_like(folder)


def test_numbered_overlay_words():
    words = list(BACKUP_WORDS) + ["legacy"]
    assert backup_like("legacy3", words) and backup_like("src_legacy2024", words)
    assert not backup_like("legacy3", None) and not backup_like("3legacy", words) and not backup_like("legacyx2", words)


def test_a_long_token_returns_at_once():
    started = time.monotonic()
    for tok in ("a" * 100_000, "backup" + "1" * 100_000, "1" * 100_000 + "x", "old" * 33_333):
        backup_like(tok)
    assert time.monotonic() - started < 1
    assert backup_like("backup" + "1" * 100_000) and not backup_like("old" * 33_333)
