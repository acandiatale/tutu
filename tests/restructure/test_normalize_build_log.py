"""What the as-is build did decides whether it compiled: Maven's own `Compiling N source files to <dir>` lines and the
class files in that folder, a javac error without a file inside a compile execution, the compiler's source folder
written as text, and `.java` files of the artifact whose compiler setting sbmig did not read."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.loop import normalize_step as ns
from sbmig.restructure import normalize as nz

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
OLD_HEAD = "[INFO] --- maven-compiler-plugin:3.3:compile (shop-compile) @ shop-web ---\n"
NEW_HEAD = "[INFO] --- compiler:3.13.0:compile (default-compile) @ shop-web ---\n"
TEST_HEAD = "[INFO] --- compiler:3.13.0:testCompile (default-testCompile) @ shop-web ---\n"
FACT = "module `APP/WEB`: Maven compiled 156 Java source(s) and left no class file"


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _pom(aid: str = "shop-web", packaging: str = "jar", body: str = "") -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
            f"  <groupId>com.example.shop</groupId><artifactId>{aid}</artifactId><version>1</version>"
            f"<packaging>{packaging}</packaging>\n{body}</project>\n")


def _compiler(roots: str, extra: str = "", props: str = "") -> str:
    return (f"  <properties><EX_SRC>${{basedir}}/../../DEV/src</EX_SRC>{props}</properties>\n"
            "  <build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><executions>\n"
            "    <execution><id>default-compile</id><phase>none</phase></execution>\n"
            "    <execution><id>shop-compile</id><phase>compile</phase><goals><goal>compile</goal></goals>"
            f"<configuration>{roots}{extra}</configuration></execution>\n"
            "  </executions></plugin></plugins></build>\n")


# ------------------------------------------------------------------ B1: the lines Maven printed
@pytest.mark.parametrize("head,line,row", [
    (OLD_HEAD, "[INFO] Compiling 156 source files to /w/tree/APP/WEB/target/x/WEB-INF/classes",
     ("shop-web", 156, "/w/tree/APP/WEB/target/x/WEB-INF/classes")),
    (NEW_HEAD, "[INFO] Compiling 1 source file to /w/a folder/classes", ("shop-web", 1, "/w/a folder/classes")),
    (NEW_HEAD, "[INFO] Compiling 3 source files with javac [debug target 1.8] to target/classes",
     ("shop-web", 3, "target/classes")),
    (NEW_HEAD, "[INFO] Compiling 3 source files with javac [forked debug release 21 module-path] to target/classes",
     ("shop-web", 3, "target/classes")),
    (OLD_HEAD, "[INFO] Compiling 2 source files to C:\\runs\\tree\\APP\\WEB\\target\\classes",
     ("shop-web", 2, "C:\\runs\\tree\\APP\\WEB\\target\\classes")),
])
def test_a_main_compile_line_is_read_in_every_form(head, line, row):
    text = f"{head}[INFO] Changes detected - recompiling the module!\n{line}\n[INFO] BUILD SUCCESS\n"
    assert ns.compiled_lines(text.splitlines()) == [row]
    assert ns.compiled_lines(text.replace("\n", "\r\n").split("\n")) == [row]


def test_lines_outside_a_main_compile_execution_are_not_read():
    line = "[INFO] Compiling 4 source files to /w/tree/target/classes\n"
    for text in (TEST_HEAD + line, line, OLD_HEAD + "[INFO] Nothing to compile - all classes are up to date\n",
                 OLD_HEAD + "[INFO] --- groovy:1.0:compile (g) @ shop-web ---\n" + line,
                 OLD_HEAD + "[INFO] -------------------< com.example.shop:shop-ear >--------------------\n" + line,
                 OLD_HEAD + "[INFO] BUILD SUCCESS\n" + line):
        assert ns.compiled_lines(text.splitlines()) == [], text


def test_a_logged_folder_becomes_a_path_of_the_copy():
    bases = ["/w/tree"]
    assert ns.copy_path("/w/tree/APP/WEB/../WEB/target/c", bases, None) == "APP/WEB/target/c"
    assert ns.copy_path("target/classes", bases, "APP/WEB") == "APP/WEB/target/classes"
    assert ns.copy_path("target\\classes", bases, "APP/WEB") == "APP/WEB/target/classes"
    assert ns.copy_path("target/classes", bases, "") == "target/classes"
    win = ["C:\\Runs\\r 1\\tree"]
    assert ns.copy_path("c:\\runs\\r 1\\tree\\APP\\WEB\\target\\Classes", win, None) == "APP/WEB/target/Classes"
    for raw, module in (("/w/tree-other/target", ""), ("/opt/classes", ""), ("target/classes", None),
                        ("../../../out", "APP/WEB"), ("D:\\x\\classes", ""), ("/w/tree/\ufffd/classes", "")):
        assert ns.copy_path(raw, bases, module) is None, raw


# ------------------------------------------------------------------ B2, B3: a folder without a class file
def _tree(tmp_path: Path, **more: str) -> Path:
    tree = tmp_path / "packaging-asis" / "tree"
    _write(tree, {"APP/pom.xml": _pom("shop-all", "pom"), "APP/WEB/pom.xml": _pom(),
                  "APP/EAR/pom.xml": _pom("shop-ear", "ear"),
                  "APP/WEB/target/x/WEB-INF/classes/app.properties": "a=1", **more})
    return tree


MODULES = [("APP", "pom"), ("APP/WEB", "jar"), ("APP/EAR", "ear")]


def _verdict(tree: Path, text: str, modules=MODULES, listing=None):
    return ns.compile_verdict(listing or {"entries": []}, tree, modules, text=text, run_dir=str(tree.parents[1]))


def test_a_silent_build_that_left_no_class_did_not_compile(tmp_path):
    # the module has no Java file where its pom is read: the pom-based check alone says nothing
    tree = _tree(tmp_path)
    log = OLD_HEAD + f"[INFO] Compiling 156 source files to {tree}/APP/WEB/target/x/WEB-INF/classes\n"
    v = _verdict(tree, log + "[INFO] BUILD SUCCESS\n")
    assert (v.failed, v.error, v.no_class, v.nothing) == (True, FACT, (("APP/WEB", 156),), (("APP/WEB", 156),))
    # the same facts from the log file
    path = tmp_path / "b.log"
    path.write_text(log, encoding="utf-8")
    assert ns.compile_verdict({"entries": []}, tree, MODULES, log_path=path).error == FACT
    # one class file anywhere below that folder: it compiled
    _write(tree, {"APP/WEB/target/x/WEB-INF/classes/a/B.class": "x"})
    assert not _verdict(tree, log).failed


def test_a_class_in_another_folder_does_not_hide_the_empty_one(tmp_path):
    tree = _tree(tmp_path, **{"APP/WEB/src/main/java/a/A.java": "package a; class A {}",
                              "APP/WEB/target/classes/a/A.class": "x"})
    log = OLD_HEAD + (f"[INFO] Compiling 5 source files to {tree}/APP/WEB/target/x/WEB-INF/classes\n"
                      f"[INFO] Compiling 9 source files to {tree}/APP/WEB/target/y\n")
    v = _verdict(tree, log)
    assert v.no_class == (("APP/WEB", 9),) and v.elsewhere == ()              # once per module
    assert v.error == FACT.replace("156", "9")


def _cls(path: str, module: str = "APP/WEB", source: str = "") -> dict[str, str]:
    return {"kind": "class", "path": path, "artifact": "shop.war", "module": module, "source": source}


def test_a_second_output_folder_the_build_deleted_is_no_failure(tmp_path):
    # a second compile execution writes target/client-classes; antrun jars that folder and deletes it
    java = {"APP/WEB/src/main/java/a/A.java": "package a; class A {}",
            "APP/WEB/src/main/java/a/client/P.java": "package a.client; class P {}"}
    tree = _tree(tmp_path, **java, **{"APP/WEB/target/classes/a/A.class": "x",
                                      "APP/WEB/target/classes/a/client/P.class": "x"})
    log = NEW_HEAD + (f"[INFO] Compiling 2 source files with javac [debug] to {tree}/APP/WEB/target/classes\n"
                      f"{OLD_HEAD}[INFO] Compiling 1 source file to {tree}/APP/WEB/target/client-classes\n")
    listing = {"entries": [_cls("a/A.class", source="APP/WEB/src/main/java/a/A.java")]}
    assert _verdict(tree, log, listing=listing) == ns.Verdict(False, "", "")
    # the listing's class alone is enough: this build cleaned its first folder too, and only the log names the second
    only = OLD_HEAD + f"[INFO] Compiling 1 source file to {tree}/APP/WEB/target/client-classes\n"
    assert _verdict(tree, only, listing=listing) == ns.Verdict(False, "", "")
    # the class of another module says nothing about this one
    other = {"entries": [_cls("b/B.class", "APP/EAR")]}
    assert _verdict(tree, only, listing=other).nothing == (("APP/WEB", 1),)


def test_an_annotation_processor_execution_is_no_failure(tmp_path):
    # -proc:only writes no class into its own folder; the classes of the module go to an attached jar the listing
    # does not show, so only the other logged folder tells that the module compiled
    tree = _tree(tmp_path, **{"APP/WEB/src/main/java/a/A.java": "package a; class A {}",
                              "APP/WEB/target/classes/a/A.class": "x", "APP/WEB/target/gen/a.txt": "x"})
    rows = [f"[INFO] Compiling 1 source file to {tree}/APP/WEB/target/gen\n",
            f"[INFO] Compiling 1 source file to {tree}/APP/WEB/target/classes\n"]
    page = {"entries": [{"kind": "page", "path": "i.jsp", "artifact": "shop.war", "module": "APP/WEB", "source": ""}]}
    for order in (rows, rows[::-1]):
        v = _verdict(tree, "".join(OLD_HEAD + x for x in order), listing=page)
        assert (v.failed, v.error, v.nothing, v.elsewhere) == (False, "", (), (("APP/WEB", 1),))


def test_a_relative_folder_is_the_logging_modules(tmp_path):
    tree = _tree(tmp_path)
    v = _verdict(tree, NEW_HEAD + "[INFO] Compiling 2 source files with javac [debug] to target/classes\n")
    assert v.no_class == (("APP/WEB", 2),)
    # a folder outside every built module belongs to the module that logged it
    v = _verdict(tree, OLD_HEAD + f"[INFO] Compiling 2 source files to {tree}/DEV/classes\n")
    assert v.no_class == (("APP/WEB", 2),)
    # two modules of one artifactId: the relative folder is nobody's
    _write(tree, {"APP/W2/pom.xml": _pom()})
    log = NEW_HEAD + "[INFO] Compiling 2 source files with javac [debug] to target/classes\n"
    assert not _verdict(tree, log, [*MODULES, ("APP/W2", "jar")]).failed


def test_what_gives_no_fact(tmp_path):
    tree = _tree(tmp_path)
    for text in (OLD_HEAD + "[INFO] Compiling 3 source files to /opt/elsewhere/classes\n",
                 OLD_HEAD + f"[INFO] Compiling 0 source files to {tree}/APP/WEB/target/c\n",
                 OLD_HEAD + "[INFO] Nothing to compile - all classes are up to date\n",
                 TEST_HEAD + f"[INFO] Compiling 3 source files to {tree}/APP/WEB/target/test-classes\n"):
        assert not _verdict(tree, text).failed, text
    # javac writes no class for a package-info.java
    _write(tree, {"APP/WEB/src/main/java/a/package-info.java": "package a;"})
    log = OLD_HEAD + f"[INFO] Compiling 1 source file to {tree}/APP/WEB/target/classes\n"
    assert not _verdict(tree, log).failed
    _write(tree, {"APP/WEB/src/main/java/a/A.java": "package a; class A {}"})
    assert _verdict(tree, log.replace("1 source file", "2 source files")).error == FACT.replace("156", "2")


def test_a_log_error_wins_over_the_fact_and_the_pom_based_fact_stays_without_an_error(tmp_path):
    tree = _tree(tmp_path)
    log = OLD_HEAD + (f"[INFO] Compiling 156 source files to {tree}/APP/WEB/target/x/WEB-INF/classes\n"
                      f"[ERROR] {tree}/APP/WEB/../../DEV/src/a/B.java:[3,8] error: package x does not exist\n")
    v = _verdict(tree, log)
    assert v.error == "DEV/src/a/B.java:[3,8] error: package x does not exist"      # a path of the upload, no `..`
    assert v.no_class == (("APP/WEB", 156),) and v.nothing == ()
    # no Compiling line in the log: only the pom-based check speaks, and the error stays empty
    _write(tree, {"APP/WEB/src/main/java/a/A.java": "package a; class A {}"})
    v = _verdict(tree, "[INFO] BUILD SUCCESS\n")
    assert (v.failed, v.error, v.no_class, v.nothing) == (True, "", (("APP/WEB", 1),), ())


def test_two_modules_are_told_with_a_count(tmp_path):
    tree = _tree(tmp_path, **{"APP/LIB/pom.xml": _pom("shop-lib")})
    log = (OLD_HEAD + f"[INFO] Compiling 156 source files to {tree}/APP/WEB/target/classes\n"
           + OLD_HEAD.replace("shop-web", "shop-lib") + f"[INFO] Compiling 3 source files to {tree}/APP/LIB/target/classes\n")
    v = _verdict(tree, log, [*MODULES, ("APP/LIB", "jar")])
    assert v.error == FACT + " (+1 more module(s))" and v.nothing == (("APP/WEB", 156), ("APP/LIB", 3))
    assert nz.compiled_nothing_of(v.error) == {"module": "APP/WEB", "sources": 156, "more": 1}


def test_the_fact_sentence_is_recognised_and_a_log_error_is_not():
    for module in ("APP/WEB", "", "a`b", "`x", "x`"):
        text = nz.compiled_nothing_sentence(module, 7)
        assert nz.compiled_nothing_of(text) == {"module": module, "sources": 7, "more": 0}, text
    for text in ("", "Source option 7 is no longer supported. Use 8 or later.", FACT + "!"):
        assert nz.compiled_nothing_of(text) is None


# ------------------------------------------------------------------ B4: a javac error without a file
def test_an_error_without_a_file_inside_a_compile_execution_is_a_compile_error():
    err = "[ERROR] error: invalid flag: -XDx\n"
    for head in (OLD_HEAD, NEW_HEAD):
        assert ns.compile_error_in(head + "[INFO] Compiling 3 source files to /w/c\n" + err) == (
            True, "invalid flag: -XDx")
        # the rulers around an error block do not end the execution
        assert ns.compile_error_in(head + "[INFO] -------------------------------------------------------------\n"
                                   "[ERROR] COMPILATION ERROR : \n[INFO] ---------------------------------\n" + err) == (
            True, "invalid flag: -XDx")
    for text in (err, TEST_HEAD + err, OLD_HEAD + "[INFO] --- jar:3.4.1:jar (default-jar) @ shop-web ---\n" + err,
                 OLD_HEAD + "[INFO] BUILD FAILURE\n" + err):
        assert ns.compile_error_in(text) == (False, ""), text
    # a source level sentence is an error anywhere, as before
    level = "[ERROR] error: Source option 7 is no longer supported. Use 8 or later.\n"
    assert ns.compile_error_in(level) == ns.compile_error_in(OLD_HEAD + level) == (
        True, "error: Source option 7 is no longer supported. Use 8 or later.")


# ------------------------------------------------------------------ C1: the source folder written as text
CHILD = "<compileSourceRoots><compileSourceRoot>${EX_SRC}</compileSourceRoot></compileSourceRoots>"
TEXT = "<compileSourceRoots>${EX_SRC}</compileSourceRoots>"
FILTERS = ("<includes><!-- <include>a/legacy/*.java</include> --><include>a/*.java</include></includes>"
           "<excludes><exclude>a/X.java</exclude></excludes>")


def test_the_text_form_reads_like_the_child_form(tmp_path):
    _write(tmp_path, {"c/APP/WEB/pom.xml": _pom(body=_compiler(CHILD, FILTERS)),
                      "t/APP/WEB/pom.xml": _pom(body=_compiler(TEXT, FILTERS))})
    assert nz.compiled_source_roots(tmp_path / "t", "APP/WEB") == ["DEV/src"]
    child, text = (nz.edit_pom(tmp_path / x, "APP/WEB") for x in "ct")
    assert text.stopped_roots == ["DEV/src"]
    assert text.stopped_filters == {"DEV/src": (["a/*.java"], ["a/X.java"])}
    assert text.data == child.data and [r.what for r in text.removals] == [r.what for r in child.removals]


def test_several_folders_are_split_after_the_properties_are_resolved(tmp_path):
    roots = "<compileSourceRoots>\n  ${ALL} , gen,${UNKNOWN}/x,\n</compileSourceRoots>"
    props = "<ALL>${EX_SRC}, ${basedir}/../../DEV/more</ALL>"
    _write(tmp_path, {"APP/WEB/pom.xml": _pom(body=_compiler(roots, props=props))})
    assert nz.compiled_source_roots(tmp_path, "APP/WEB") == ["DEV/src", "DEV/more", "APP/WEB/gen"]
    assert nz.edit_pom(tmp_path, "APP/WEB").stopped_roots == ["DEV/src", "DEV/more", "APP/WEB/gen"]


def test_an_empty_element_still_means_the_default_folder(tmp_path):
    _write(tmp_path, {"APP/WEB/pom.xml": _pom(body=_compiler("<compileSourceRoots/>"))})
    assert nz.compiled_source_roots(tmp_path, "APP/WEB") == ["APP/WEB/src/main/java"]


TEXT_FILTERS = ("<includes><!-- <include>a/legacy/*.java</include> --> a/*.java , ${MORE},</includes>"
                "<excludes>a/X.java</excludes>")
CHILD_FILTERS = ("<includes><include>a/*.java</include><include>b/**</include><include>c/*.java</include></includes>"
                 "<excludes><exclude>a/X.java</exclude></excludes>")


def test_text_filters_read_like_the_child_form(tmp_path):
    more = "<MORE>b/**, c/*.java</MORE>"
    _write(tmp_path, {"c/APP/WEB/pom.xml": _pom(body=_compiler(CHILD, CHILD_FILTERS, more)),
                      "t/APP/WEB/pom.xml": _pom(body=_compiler(TEXT, TEXT_FILTERS, more))})
    want = (["a/*.java", "b/**", "c/*.java"], ["a/X.java"])
    for x in "ct":
        assert nz.compile_filters(tmp_path / x, "APP/WEB") == want, x
        edit = nz.edit_pom(tmp_path / x, "APP/WEB")
        assert edit.stopped_filters == {"DEV/src": want}, x
        # a file the build leaves out is no uncompiled source
        files = ["DEV/src/a/A.java", "DEV/src/a/X.java", "DEV/src/legacy/Old.java", "DEV/src/b/d/B.java"]
        assert sorted(nz.uncompiled_sources(files, edit.stopped_roots, {"entries": []}, "APP/WEB",
                                            edit.stopped_filters)) == ["DEV/src/a/A.java", "DEV/src/b/d/B.java"], x


def test_text_filters_decide_what_a_module_should_have_compiled(tmp_path):
    body = ("<build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><configuration>"
            "<excludes>a/Old.java, b/**</excludes></configuration></plugin></plugins></build>")
    _write(tmp_path, {"pom.xml": _pom(body=body), "src/main/java/a/Old.java": "package a; class Old {}",
                      "src/main/java/b/B.java": "package b; class B {}", "target/x.jar": ""})
    assert nz.compile_facts(tmp_path, [("", "jar")], {"entries": []}).no_class == []


# ------------------------------------------------------------------ C2: a java file no read setting explains
def _java(path: str, source: str, module: str = "APP/WEB") -> dict[str, str]:
    return {"kind": "java", "path": path, "artifact": "shop.war", "module": module, "source": source}


def test_java_files_outside_the_read_source_folders_are_found():
    listing = {"entries": [{"kind": "class", "path": "a/C.class", "artifact": "shop.war", "module": "APP/WEB",
                            "source": "DEV/other/a/C.java"}],
               "java_sources": [_java("a/A.java", "DEV/src/a/A.java"), _java("a/B.java", "DEV/src/a/B.java"),
                                _java("T.java", "DEV/tpl/T.java"),
                                _java("a/C.java", "DEV/other/a/C.java"),            # its class is there: a copy
                                _java("a/M.java", "APP/WEB/src/a/M.java"),          # a file of the module
                                _java("a/E.java", "DEV/x/a/E.java", "APP/EAR")]}    # another module's
    assert nz.unread_compile(listing, "APP/WEB", []) == (["DEV/src", "DEV/tpl"], 3)
    assert nz.unread_compile(listing, "APP/WEB", ["DEV/src"], ["DEV/src/a/A.java"]) == (["DEV/tpl"], 1)
    assert nz.unread_compile(listing, "APP/WEB", ["DEV"]) == ([], 0)
    why = nz.unread_compile_why("APP/WEB/pom.xml", ["DEV/src"], 156)
    assert why == ("the original build did not compile here, and its artifact holds 156 `.java` file(s) from `DEV/src` "
                   "without their classes; sbmig does not read how `APP/WEB/pom.xml` compiles them, so it cannot tell "
                   "sources from plain files; the module is left as it is")
    long = nz.unread_compile_why("APP/WEB/pom.xml", [f"DEV/{'x' * 60}{i}" for i in range(4)], 9)
    assert len(nz.refused_line("APP/WEB", long)) <= nz.LINE_LIMIT + 60 and "(+" in long
