"""What the normalisation must account for before it removes anything, and how a failed proof is worded: sources
the original build did not compile refuse the step, files the step did not touch that differ between the two builds
are named as such, an added entry is named by its project file, antrun attributes that read, build metadata that is
never compared, and the source of a class inside a nested reactor jar."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

from sbmig.analyze import packaged as pk
from sbmig.restructure import normalize as nz

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _write(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data, str) else data)


def _pom(aid: str = "w", packaging: str = "war", body: str = "", gid: str = "g") -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
            f"  <groupId>{gid}</groupId><artifactId>{aid}</artifactId><version>1</version>"
            f"<packaging>{packaging}</packaging>\n{body}</project>\n")


def _zip(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data.encode() if isinstance(data, str) else data)
    return buf.getvalue()


COMPILE = """  <properties><D>${basedir}/../../DEV</D></properties>
  <build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><executions>
    <execution><id>default-compile</id><phase>none</phase></execution>
    <execution><id>dev</id><phase>compile</phase><goals><goal>compile</goal></goals><configuration>
      <compileSourceRoots><compileSourceRoot>${D}/src</compileSourceRoot></compileSourceRoots></configuration></execution>
  </executions></plugin></plugins></build>
"""


def test_the_roots_a_removal_stops_compiling_must_be_accounted_for(tmp_path):
    _write(tmp_path, {"APP/WEB/pom.xml": _pom(body=COMPILE)})
    edit = nz.edit_pom(tmp_path, "APP/WEB")
    assert edit.stopped_roots == ["DEV/src"]
    java = ["DEV/src/a/A.java", "DEV/src/a/B.java", "DEV/src/a/package-info.java", "DEV/other/C.java"]
    listing = {"entries": [{"kind": "class", "path": "a/A.class", "module": "APP/WEB", "source": "DEV/src/a/A.java"}]}
    assert nz.uncompiled_sources(java, edit.stopped_roots, listing, "APP/WEB") == ["DEV/src/a/B.java"]
    assert nz.uncompiled_sources(java, edit.stopped_roots, {"entries": []}, "APP/WEB") == [
        "DEV/src/a/A.java", "DEV/src/a/B.java"]
    why = nz.uncompiled_why(["DEV/src/a/A.java"], "Source option 6 is no longer supported. Use 8 or later.")
    assert why == ("the original build did not compile 1 source file(s) on this JDK: `DEV/src/a/A.java`; first error: "
                   "`Source option 6 is no longer supported. Use 8 or later.`; sbmig cannot tell what the artifact "
                   "holds, so raise the compiler's source / target to a level this JDK compiles, then run again")
    other = nz.uncompiled_why(["DEV/src/a/A.java"], "DEV/src/a/A.java:[15,47] cannot find symbol")
    assert other.endswith(", so make these sources compile on this JDK, then run again")


def test_files_the_removed_execution_excludes_are_not_counted(tmp_path):
    body = COMPILE.replace("</compileSourceRoots>", "</compileSourceRoots><excludes><exclude>**/legacy/**</exclude>"
                                                    "</excludes>")
    _write(tmp_path, {"APP/WEB/pom.xml": _pom(body=body)})
    edit = nz.edit_pom(tmp_path, "APP/WEB")
    assert edit.stopped_filters == {"DEV/src": ([], ["**/legacy/**"])}
    java = ["DEV/src/a/A.java", "DEV/src/a/legacy/Old.java"]
    listing = {"entries": [{"kind": "class", "path": "a/A.class", "module": "APP/WEB", "source": "DEV/src/a/A.java"}]}
    assert nz.uncompiled_sources(java, edit.stopped_roots, listing, "APP/WEB", edit.stopped_filters) == []
    assert nz.compiled_by("a/B.java", ["**/A*.java"], []) is False


def test_the_file_filters_of_the_removed_execution_are_dropped_not_carried(tmp_path):
    body = COMPILE.replace("</compileSourceRoots>", "</compileSourceRoots><includes><include>**/*.java</include>"
                                                    "</includes><excludes><exclude>**/legacy/**</exclude></excludes>"
                                                    "<testExcludes><testExclude>**/T*.java</testExclude></testExcludes>"
                                                    "<debug>false</debug>")
    _write(tmp_path, {"APP/WEB/pom.xml": _pom(body=body)})
    edit = nz.edit_pom(tmp_path, "APP/WEB")
    text = edit.data.decode("utf-8")
    assert "legacy" not in text and "<includes>" not in text and "testExclude" not in text
    assert "<debug>false</debug>" in text
    comp = edit.removals[0]
    assert comp.carried == ["debug"] and comp.dropped == ["includes", "excludes", "testExcludes"]
    assert edit.stopped_filters == {"DEV/src": (["**/*.java"], ["**/legacy/**"])}
    first, second = nz.removal_lines("APP/WEB/pom.xml", [comp.as_dict()])
    assert first.endswith("; its settings `<debug>` now stand in the compiler plugin's own configuration")
    assert second == ("layout normalized: removed from the upload's `APP/WEB/pom.xml`: the file filters `<includes>`, "
                      "`<excludes>`, `<testExcludes>` of `maven-compiler-plugin` execution `dev` (phase compile) "
                      "were not kept: they only applied to the folders it compiled, and the files they left out stay "
                      "where they are")


def test_without_a_compile_error_the_refusal_says_only_what_is_true():
    listing = {"entries": [{"kind": "class", "path": "a/A.class", "module": "M", "source": "DEV/src/a/A.java"}]}
    one = nz.unaccounted_why(["DEV/src/a/Helpers.java"], ["DEV/src"], listing, "M")
    assert one == ("1 source file(s) produced no class of their own name in the original artifact "
                   "(`DEV/src/a/Helpers.java`): a file whose types have other names, or a file the build leaves out in "
                   "a way sbmig does not read; the module is left as it is")
    none = nz.unaccounted_why(["DEV/gen/a/B.java", "DEV/gen/a/C.java"], ["DEV/gen"], listing, "M")
    assert none == ("the original build produced no class from `DEV/gen` (2 source file(s)), so sbmig cannot tell "
                    "what the artifact needs from it; the module is left as it is")


def test_the_compile_error_is_read_from_the_whole_log_file(tmp_path):
    from sbmig.loop.normalize_step import compile_error_in_file
    tree = tmp_path / "packaging-asis" / "tree"
    log = tmp_path / "build.log"
    log.write_text("[INFO] x\n[ERROR] COMPILATION ERROR :\n"
                   f"[ERROR] {tree}/DEV/src/a/B.java:[15,47] cannot find symbol\n", encoding="utf-8")
    found, text = compile_error_in_file(log, str(tmp_path))
    assert found and text == "DEV/src/a/B.java:[15,47] cannot find symbol" and str(tmp_path) not in text
    log.write_text("[ERROR] Source option 6 is no longer supported. Use 8 or later.\n", encoding="utf-8")
    assert compile_error_in_file(log) == (True, "Source option 6 is no longer supported. Use 8 or later.")
    log.write_text("[INFO] BUILD SUCCESS\n", encoding="utf-8")
    assert compile_error_in_file(log) == (False, "")
    assert compile_error_in_file(tmp_path / "none.log") == (False, "")


def test_an_error_after_seven_megabytes_and_after_a_very_long_line_is_found(tmp_path):
    from sbmig.loop.normalize_step import compile_error_in_file
    log = tmp_path / "big.log"
    with open(log, "w", encoding="utf-8") as fh:
        for i in range(60_000):
            fh.write(f"[INFO] note {i:06d} " + "x" * 100 + "\n")
        fh.write("[INFO] " + "y" * 500_000 + "\n")                          # one line longer than the line bound
        fh.write("[ERROR] /w/packaging-asis/tree/b/src/main/java/p/N.java:[3,32] cannot access p.Lib\n")
        fh.write("[INFO] BUILD SUCCESS\n")
    assert log.stat().st_size > 7 * 1024 * 1024
    assert compile_error_in_file(log) == (True, "b/src/main/java/p/N.java:[3,32] cannot access p.Lib")


def test_werror_under_the_tolerant_flag_is_a_compile_error():
    from sbmig.loop.normalize_step import compile_error_in
    text = ("[WARNING] /w/p/A.java:[3,8] [deprecation] Date(int,int,int) has been deprecated\n"
            "[ERROR] warnings found and -Werror specified\n[INFO] 1 error\n[INFO] BUILD SUCCESS\n")
    assert compile_error_in(text) == (True, "warnings found and -Werror specified")
    assert compile_error_in("[WARNING] /w/p/A.java:[3,8] [deprecation] x\n[INFO] BUILD SUCCESS\n") == (False, "")


def test_whether_a_module_compiled_is_read_from_its_output_folder(tmp_path):
    from sbmig.loop.normalize_step import compile_verdict
    _write(tmp_path, {"a/pom.xml": _pom(), "a/src/main/java/p/A.java": "package p; class A {}",
                      "a/target/classes/p/A.class": b"A",
                      "b/pom.xml": _pom(), "b/src/main/java/q/B.java": "package q; class B {}",
                      "b/src/main/java/q/package-info.java": "package q;",
                      "b/src/test/java/q/BT.java": "package q; class BT {}",
                      "b/target/classes/app.properties": "a=1",                 # resources only: javac wrote nothing
                      "web/pom.xml": _pom(), "web/src/main/webapp/index.jsp": "<html/>",
                      "res/pom.xml": _pom(), "res/src/main/resources/app.properties": "a=1",
                      "agg/pom.xml": _pom(), "agg/src/main/java/r/R.java": "package r; class R {}"})
    modules = [("a", "jar"), ("b", "jar"), ("web", "war"), ("res", "jar"), ("agg", "pom")]
    listing = {"entries": [{"kind": "class", "path": "p/A.class", "module": "a", "source": "a/src/main/java/p/A.java"},
                           {"kind": "page", "path": "index.jsp", "module": "web"}],
               "artifacts": ["a/target/a.jar", "b/target/b.jar", "web/target/web.war", "res/target/res.jar"]}
    v = compile_verdict(listing, tmp_path, modules, text="[INFO] BUILD SUCCESS\n")
    assert (v.failed, v.error, v.no_class, v.elsewhere) == (True, "", (("b", 1),), ())
    assert v.reason == "module `b`: the original build produced no class file from its 1 Java source(s)"
    # once javac wrote a class file, b compiled: the listing holds none of its classes, so they are packaged elsewhere
    _write(tmp_path, {"b/target/classes/q/B.class": b"B"})
    v = compile_verdict(listing, tmp_path, modules, text="")
    assert (v.failed, v.no_class, v.elsewhere) == (False, (), (("b", 1),))
    # a JSP-only war and a resources-only jar are a true "compiled"
    assert not compile_verdict({"entries": []}, tmp_path, [("web", "war"), ("res", "jar")], text="").failed


def test_a_war_whose_classes_go_to_an_attached_jar_compiled(tmp_path):
    from sbmig.loop.normalize_step import compile_verdict
    _write(tmp_path, {"pom.xml": _pom("war-excl", "war"), "src/main/java/p/A.java": "package p; class A {}",
                      "target/classes/p/A.class": b"A"})
    listing = {"entries": [{"kind": "page", "path": "index.jsp", "module": ""},
                           {"kind": "deliverable", "path": "war-excl-classes.jar", "module": ""}],
               "artifacts": ["target/war-excl.war"]}
    v = compile_verdict(listing, tmp_path, [("", "war")], text="[INFO] Compiling 1 source file\n[INFO] BUILD SUCCESS\n")
    assert (v.failed, v.elsewhere) == (False, (("", 1),))
    # a custom compile output folder counts too
    _write(tmp_path / "x", {"pom.xml": _pom(body="<build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId>"
                                                  "<executions><execution><id>c</id><configuration><outputDirectory>"
                                                  "${project.build.directory}/dev</outputDirectory></configuration>"
                                                  "</execution></executions></plugin></plugins></build>"),
                            "src/main/java/p/A.java": "package p; class A {}", "target/dev/p/A.class": b"A"})
    assert not compile_verdict({"entries": [], "artifacts": []}, tmp_path / "x", [("", "jar")], text="").failed


def test_an_absolute_path_outside_the_copy_keeps_only_the_message():
    from sbmig.loop.normalize_step import compile_error_text
    assert compile_error_text("/opt/elsewhere/B.java:[3,1] boom", "/runs/r1") == "boom"
    assert compile_error_text("/runs/r1/x/B.java:[3,1] boom", "/runs/r1") == "x/B.java:[3,1] boom"


def test_a_file_the_step_did_not_touch_that_differs_is_named_as_such():
    diffs = [{"what": "changed", "kind": "resource", "path": "build-info.properties", "module": "W",
              "source": "W/src/main/resources/build-info.properties"},
             {"what": "changed", "kind": "page", "path": "i.jsp", "module": "W", "source": "DEV/html/i.jsp"}]
    why = nz.proof_why(diffs, {"DEV/html/i.jsp"})
    assert why == ("1 file(s) have other content than in the original artifacts (`i.jsp`); 1 file(s) sbmig did not "
                   "move have other content in the two builds (`W/src/main/resources/build-info.properties`): the "
                   "usual causes are a build-time value (a timestamp, a build number) or a property only the removed "
                   "settings defined, and the module is left as it is")


def test_an_added_entry_is_named_by_its_project_file():
    first = {"entries": [{"kind": "class", "path": "a/A.class", "module": "W", "sha256": "1"}]}
    second = {"entries": [{"kind": "class", "path": "a/A.class", "module": "W", "sha256": "1"},
                          {"kind": "class", "path": "a/Old.class", "module": "W", "sha256": "2",
                           "source": "W/src/main/java/a/Old.java"},
                          {"kind": "page", "path": "x.jsp", "module": "W", "sha256": "3", "source": ""}]}
    ok, _counts, diffs = nz.proof_compare(first, second)
    assert not ok
    assert nz.proof_why(diffs) == ("the module's own folders hold 2 file(s) the original build did not package "
                                   "(`W/src/main/java/a/Old.java`, `x.jsp`): remove them or wire them into the "
                                   "build and run again")


def test_antrun_attributes_that_read_from_outside(tmp_path):
    execs = """
      <execution><id>publish</id><phase>package</phase><configuration><target><copy file="${project.build.directory}/w.war" todir="${basedir}/../../DEPLOY"/></target></configuration></execution>
      <execution><id>unzip-lib</id><phase>package</phase><configuration><target><unzip src="${basedir}/../../DEV/lib/extra.zip" dest="${project.build.directory}/x"/></target></configuration></execution>
      <execution><id>javac-dev</id><phase>package</phase><configuration><target><javac srcdir="${basedir}/../../DEV/gen" destdir="${project.build.outputDirectory}"/></target></configuration></execution>
      <execution><id>sub-ant</id><phase>package</phase><configuration><target><ant antfile="${basedir}/../../DEV/build.xml" target="dist"/></target></configuration></execution>
      <execution><id>prop-file</id><phase>package</phase><configuration><target><property file="${basedir}/../../DEV/dev.properties"/><copy todir="${project.build.directory}/y"><fileset dir="${dev.dir}"/></copy></target></configuration></execution>
      <execution><id>nested</id><phase>package</phase><configuration><target><copy todir="${project.build.directory}/z"><fileset dir="${basedir}/../../DEV/extra"/></copy></target></configuration></execution>
      <execution><id>cp-ref</id><phase>package</phase><configuration><target><java classname="x.Gen" classpath="${project.build.directory}/a.jar:${basedir}/../../DEV/lib/gen.jar"/></target></configuration></execution>
      <execution><id>load</id><phase>package</phase><configuration><target><loadproperties srcFile="${basedir}/../../DEV/l.properties"/></target></configuration></execution>
      <execution><id>pe</id><phase>package</phase><configuration><target><javac srcdir="src"><classpath><pathelement location="${basedir}/../../DEV/lib/p.jar"/></classpath></javac></target></configuration></execution>
      <execution><id>inside</id><phase>package</phase><configuration><target><ant antfile="${basedir}/build.xml"/></target></configuration></execution>
"""
    body = f"""  <build><plugins><plugin><artifactId>maven-antrun-plugin</artifactId><executions>{execs}
  </executions></plugin></plugins></build>
"""
    _write(tmp_path, {"APP/WEB/pom.xml": _pom(body=body)})
    edit = nz.edit_pom(tmp_path, "APP/WEB")
    removed = [r.label.split("`")[3] for r in edit.removals if r.kind == "execution"]
    assert removed == ["unzip-lib", "javac-dev", "sub-ant", "prop-file", "nested", "cp-ref", "load", "pe"]
    text = edit.data.decode()
    assert "<id>publish</id>" in text and "<id>inside</id>" in text


def test_build_metadata_and_the_manifest_never_take_part_in_the_comparison(tmp_path):
    def tree(root: Path, stamp: str) -> dict:
        _write(root, {"W/pom.xml": _pom(),
                      "W/target/w-1.war": _zip({"META-INF/MANIFEST.MF": f"Built: {stamp}\n",
                                                "META-INF/maven/g/w/pom.properties": f"#{stamp}\nversion=1\n",
                                                "META-INF/maven/g/w/pom.xml": "<project/>",
                                                "index.jsp": "jsp"})})
        return pk.list_asis(root, pk.module_infos(root, ["W/pom.xml"]), pk.ProjectFiles.walk(root), pk.Caps())
    a = tree(tmp_path / "a", "Mon Dec 01 10:00:00 KST 2026")
    b = tree(tmp_path / "b", "Tue Dec 02 11:11:11 KST 2026")
    assert [e["path"] for e in a["entries"]] == ["index.jsp"] and a["ignored"]["metadata"] == 3
    assert nz.proof_compare(a, b)[0]


def test_a_class_in_a_nested_reactor_jar_uses_that_modules_roots(tmp_path):
    shared = "package s;\npublic class Shared {}\n"
    nested = _zip({"META-INF/maven/g/web/pom.properties": "version=1\n", "s/Shared.class": "W"})
    _write(tmp_path, {"core/pom.xml": _pom("core", "jar"), "web/pom.xml": _pom("web", "jar"),
                      "boot/pom.xml": _pom("boot", "jar"),
                      "core/src/main/java/s/Shared.java": shared, "web/src/main/java/s/Shared.java": shared,
                      "boot/target/boot-1.jar": _zip({"BOOT-INF/classes/b/App.class": "A",
                                                      "BOOT-INF/lib/web-1.jar": nested})})
    mods = pk.module_infos(tmp_path, ["boot/pom.xml", "core/pom.xml", "web/pom.xml"])
    roots = {"boot": ["boot/src/main/java"], "core": ["core/src/main/java"], "web": ["web/src/main/java"]}
    asis = pk.list_asis(tmp_path, mods, pk.ProjectFiles.walk(tmp_path), pk.Caps(), class_roots=roots)
    shared_entry = next(e for e in asis["entries"] if e["path"] == "s/Shared.class")
    assert shared_entry["artifact"] == "boot-1.jar!BOOT-INF/lib/web-1.jar"
    assert shared_entry["source"] == "web/src/main/java/s/Shared.java"


def test_with_a_second_jdk_the_refusal_names_the_jdk_that_ran_the_original_build():
    from sbmig.report.i18n import tr_line
    why = nz.uncompiled_why(["DEV/src/a/A.java"], "Source option 6 is no longer supported. Use 8 or later.", "JDK 21")
    assert why.startswith("the original build did not compile 1 source file(s) on JDK 21: ")
    assert why.endswith("raise the compiler's source / target to a level JDK 21 compiles, then run again")
    other = nz.uncompiled_why(["DEV/src/a/A.java"], "x.java:[1,1] cannot find symbol", "JDK 8")
    assert other.endswith(", so make these sources compile on JDK 8, then run again")
    ko = tr_line("ko", nz.refused_line("APP/WEB", why))
    assert "원래 빌드가 JDK(버전 21)에서 소스 파일 1개" in ko and "JDK(버전 21)에서 컴파일되는 수준으로 올린 뒤" in ko
    assert "this JDK" not in ko and "on JDK" not in ko
    ko_this = tr_line("ko", nz.refused_line("APP/WEB", nz.uncompiled_why(["DEV/src/a/A.java"], "x.java:[1,1] y")))
    assert "원래 빌드가 이 JDK에서 소스 파일 1개" in ko_this and "이 소스가 이 JDK에서 컴파일되게 고친 뒤" in ko_this


def test_a_very_long_plugin_id_is_cut_in_the_fixed_sentence():
    from sbmig.loop.normalize_step import rebuild_failed_why
    why = rebuild_failed_why("the as-is build failed: [ERROR] Failed to execute goal org.x:" + "p" * 400
                             + ":1.0:run (a) on project b: y")
    assert why.endswith("the build stopped in `" + "p" * 79 + "…:run`") and len(why) < 200


def test_a_module_outside_the_reactor_is_not_judged(tmp_path):
    from sbmig.loop.normalize_step import compile_verdict
    # the copy holds no uploaded target/: a module without one was not built by this reactor
    _write(tmp_path, {"web/pom.xml": _pom(), "web/src/main/java/p/A.java": "package p; class A {}",
                      "web/target/classes/p/A.class": b"A",
                      "batch/pom.xml": _pom("b", "jar"), "batch/src/main/java/q/B.java": "package q; class B {}"})
    listing = {"entries": [{"kind": "class", "path": "p/A.class", "module": "web", "source": "web/src/main/java/p/A.java"}],
               "artifacts": ["web/target/w.war"]}
    v = compile_verdict(listing, tmp_path, [("web", "war"), ("batch", "jar")], text="")
    assert (v.failed, v.no_class, v.elsewhere) == (False, (), ())
    # once the reactor built it (its target/ exists) and javac wrote nothing, it did not compile
    _write(tmp_path, {"batch/target/maven-status/x": "x"})
    assert compile_verdict(listing, tmp_path, [("web", "war"), ("batch", "jar")], text="").no_class == (("batch", 1),)
