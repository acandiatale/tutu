"""What the normalisation removes, carries and refuses, and how its two-way proof decides: antrun tasks split into
what reads from outside and what only writes, compiler settings carried to the plugin level, sources chosen by
the folders the module's original build compiles, edge refusals, and hand-over lines that fit the report."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.restructure import normalize as nz

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
BASE = {"DEV/src/a/b/C.java": "package a.b;\nclass C { class In {} }\n",
        "DEV/conf/x.properties": "x=1", "DEV/html/i.jsp": "jsp", "APP/WEB/pom.xml": "<project/>"}


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _pom(body: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
            f"  <groupId>g</groupId><artifactId>w</artifactId><version>1</version><packaging>war</packaging>\n"
            f"{body}</project>\n")


def _entry(kind: str, path: str, source: str, module: str = "APP/WEB"):
    return {"kind": kind, "path": path, "source": source, "module": module, "sha256": "s", "artifact": "w.war"}


def test_ant_properties_of_the_target_are_resolved_and_nothing_inside_is_removed(tmp_path):
    body = """  <build><plugins><plugin><artifactId>maven-antrun-plugin</artifactId>
    <executions><execution><id>a</id><phase>package</phase><configuration><target>
      <property name="d" value="dist"/><copy todir="${d}/x"><fileset dir="${d}"/></copy>
    </target></configuration></execution></executions></plugin></plugins></build>
"""
    _write(tmp_path, {"M/pom.xml": _pom(body)})
    with pytest.raises(nz.Refused, match="names no folder outside"):
        nz.edit_pom(tmp_path, "M")
    _write(tmp_path, {"N/pom.xml": _pom(body.replace('value="dist"', 'value="${basedir}/../DEV"'))})
    edit = nz.edit_pom(tmp_path, "N")
    assert "maven-antrun-plugin" not in edit.data.decode()
    assert edit.removals[0].taken == ["copy `DEV` to `DEV/x`"]


def test_antrun_execution_reading_outside_is_removed_whole_and_its_tasks_split(tmp_path):
    body = """  <build><plugins><plugin><artifactId>maven-antrun-plugin</artifactId>
    <executions>
      <execution><id>outside</id><phase>prepare-package</phase><configuration><target>
        <copy todir="${project.build.directory}/w"><fileset dir="${basedir}/../DEV/html"/></copy>
        <jar destfile="${project.build.directory}/w/WEB-INF/lib/x.jar" basedir="${project.build.directory}/c"/>
        <copy file="${project.build.directory}/w.war" todir="${basedir}/../DEPLOY"/>
      </target></configuration></execution>
      <execution><id>inside</id><phase>package</phase><configuration><target><echo message="hi"/></target></configuration></execution>
      <execution><id>publish</id><phase>package</phase><configuration><target>
        <copy file="${project.build.directory}/w.war" todir="${basedir}/../DEPLOY"/>
      </target></configuration></execution>
    </executions></plugin></plugins></build>
"""
    _write(tmp_path, {"M/pom.xml": _pom(body)})
    edit = nz.edit_pom(tmp_path, "M")
    text = edit.data.decode()
    assert "<id>outside</id>" not in text and "<id>inside</id>" in text
    assert "<id>publish</id>" in text                          # it only writes outside: not the step's to remove
    rm = edit.removals[0]
    assert rm.label == "`maven-antrun-plugin` execution `outside` (phase prepare-package)"
    assert rm.taken == ["copy `DEV/html` to `M/target/w`"]
    assert rm.gone == ["jar `M/target/c` to `M/target/w/WEB-INF/lib/x.jar`", "copy `M/target/w.war` to `DEPLOY`"]
    line, gone_line = nz.removal_lines("M/pom.xml", [rm.as_dict()])
    assert "what copy `DEV/html` to `M/target/w` took from outside the module now comes" in line
    assert gone_line.endswith("also ran these tasks, which no longer run: jar `M/target/c` to "
                              "`M/target/w/WEB-INF/lib/x.jar`, copy `M/target/w.war` to `DEPLOY`")


def _compiler_body(plugin_conf: str) -> str:
    return f"""  <properties><D>${{basedir}}/../DEV</D><dbg>false</dbg></properties>
  <build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><version>3.8.1</version>{plugin_conf}
    <executions>
      <execution><id>default-compile</id><phase>none</phase></execution>
      <execution><id>dev</id><phase>compile</phase><goals><goal>compile</goal></goals><configuration>
        <compileSourceRoots><compileSourceRoot>${{D}}/src</compileSourceRoot></compileSourceRoots>
        <parameters>true</parameters><debug>${{dbg}}</debug>
        <compilerArgs><arg>-Xlint:none</arg></compilerArgs>
      </configuration></execution>
    </executions></plugin></plugins></build>
"""


def test_compiler_settings_of_the_removed_execution_are_carried_to_the_plugin_level(tmp_path):
    _write(tmp_path, {"M/pom.xml": _pom(_compiler_body(""))})
    edit = nz.edit_pom(tmp_path, "M")
    text = edit.data.decode()
    assert "<execution>" not in text and "maven-compiler-plugin" in text
    conf = text.split("<configuration>", 1)[1].split("</configuration>", 1)[0]
    assert "<parameters>true</parameters>" in conf and "<debug>${dbg}</debug>" in conf and "-Xlint:none" in conf
    assert "<dbg>false</dbg>" in text                          # the carried setting still uses it
    assert edit.removals[0].carried == ["parameters", "debug", "compilerArgs"]
    line = nz.removal_lines("M/pom.xml", [edit.removals[0].as_dict()])[0]
    assert "its settings `<parameters>`, `<debug>`, `<compilerArgs>` now stand in the compiler plugin's own" in line


def test_a_setting_the_plugin_level_holds_is_kept_and_a_conflict_refuses(tmp_path):
    _write(tmp_path, {"S/pom.xml": _pom(_compiler_body("<configuration><debug>false</debug></configuration>"))})
    assert nz.edit_pom(tmp_path, "S").removals[0].carried == ["parameters", "compilerArgs"]   # same effective value
    # another compiler execution stays and compiles with the plugin-level value: a different value refuses
    kept = _compiler_body("<configuration><parameters>false</parameters></configuration>").replace(
        "<executions>", "<executions>\n      <execution><id>own</id><phase>compile</phase><goals><goal>compile</goal>"
        "</goals></execution>")
    _write(tmp_path, {"C/pom.xml": _pom(kept)})
    with pytest.raises(nz.Refused, match=r"sets the compiler setting `<parameters>` to `true`, the compiler plugin's "
                                         r"own configuration sets `false`"):
        nz.edit_pom(tmp_path, "C")


def test_a_different_plugin_level_value_takes_the_removed_executions_value_when_nothing_else_compiles(tmp_path):
    # v2.1z-es rule 2: the only compiling execution is removed and the defaults are switched off, so the plugin-level
    # value applied to no compile step; it now holds the removed execution's value (raw text, property kept)
    body = _compiler_body("<configuration><!-- old level --><parameters>false</parameters></configuration>")
    body = body.replace("<parameters>true</parameters>", "<parameters>${par}</parameters>").replace(
        "<dbg>false</dbg>", "<dbg>false</dbg><par>true</par>")
    _write(tmp_path, {"O/pom.xml": _pom(body)})
    edit = nz.edit_pom(tmp_path, "O")
    text = edit.data.decode()
    assert "<!-- old level --><parameters>${par}</parameters>" in text and "<par>true</par>" in text
    rm = edit.removals[0]
    assert rm.overridden == ["parameters"] and rm.carried == ["debug", "compilerArgs"]
    assert rm.as_dict()["overridden"] == ["parameters"]
    lines = nz.removal_lines("O/pom.xml", [rm.as_dict()])
    assert ("layout normalized: in the upload's `O/pom.xml` the compiler plugin's own `<parameters>` now hold the "
            "values of the removed `maven-compiler-plugin` execution `dev` (phase compile), which was the only "
            "execution that compiled; the values they replaced applied to no compile step") in lines
    # two removed executions that would put different values there refuse
    two = body.replace("</executions>", """<execution><id>dev2</id><phase>compile</phase><goals><goal>compile</goal></goals>
        <configuration><compileSourceRoots><compileSourceRoot>${D}/src2</compileSourceRoot></compileSourceRoots>
        <parameters>maybe</parameters></configuration></execution></executions>""")
    _write(tmp_path, {"T/pom.xml": _pom(two)})
    with pytest.raises(nz.Refused, match=r"two removed compiler executions set `<parameters>` differently"):
        nz.edit_pom(tmp_path, "T")


def test_basedir_of_the_removed_execution_is_dropped_not_carried(tmp_path):
    body = _compiler_body("").replace("<parameters>true</parameters>", "<basedir>${D}/src</basedir>")
    _write(tmp_path, {"B/pom.xml": _pom(body)})
    edit = nz.edit_pom(tmp_path, "B")
    assert "basedir" not in edit.data.decode() and "basedir" not in edit.removals[0].carried


def test_removal_lines_stay_within_the_limit(tmp_path):
    tasks = "\n".join(f'<copy todir="${{project.build.directory}}/w/d{i}"><fileset dir="${{basedir}}/../DEV/part{i}"/>'
                      "</copy>" for i in range(12))
    props = "".join(f"<P{i}>${{basedir}}/../DEV/p{i}</P{i}>" for i in range(8))
    uses = "".join(f'<mkdir dir="${{P{i}}}/x"/>' for i in range(8))
    body = f"""  <properties>{props}</properties>
  <build><plugins><plugin><artifactId>maven-antrun-plugin</artifactId>
    <executions><execution><id>big</id><phase>prepare-package</phase><configuration><target>
      {tasks}{uses}
    </target></configuration></execution></executions></plugin></plugins></build>
"""
    _write(tmp_path, {"M/pom.xml": _pom(body)})
    edit = nz.edit_pom(tmp_path, "M")
    rms = [r.as_dict() for r in edit.removals]
    assert len(rms[0]["taken"]) == 12 and len(rms[0]["gone"]) == 8
    assert rms[-1]["kind"] == "property" and len(rms[-1]["gone"]) == 8
    lines = nz.removal_lines("M/pom.xml", rms)
    assert all(len(x) <= nz.LINE_LIMIT for x in lines), [len(x) for x in lines]
    assert "what 12 tasks, the first" in lines[0] and "also ran these tasks, which no longer run" in lines[1]


def test_proof_compare_is_two_way_and_compares_class_bytes():
    first = {"entries": [
        {"kind": "class", "path": "a/C.class", "module": "W", "artifact": "w.war!WEB-INF/lib/d.jar", "sha256": "1"},
        {"kind": "page", "path": "i.jsp", "module": "W", "artifact": "w.war", "sha256": "p"},
        {"kind": "deliverable", "path": "extra.jar", "module": "W", "artifact": "extra.jar", "sha256": ""}]}
    same = {"entries": [
        {"kind": "class", "path": "a/C.class", "module": "W", "artifact": "w.war", "sha256": "1"},
        {"kind": "page", "path": "i.jsp", "module": "W", "artifact": "w.war", "sha256": "p"},
        {"kind": "deliverable", "path": "extra.jar", "module": "W", "artifact": "extra.jar", "sha256": ""},
        {"kind": "class", "path": "x/Other.class", "module": "OTHER", "artifact": "o.jar", "sha256": "o"}]}
    ok, counts, diffs = nz.proof_compare(first, same)
    assert ok and counts["class"] == {"asis": 1, "found": 1} and not diffs   # another module's entry is not ours
    worse = {"entries": [{**same["entries"][0], "sha256": "2"}, {**same["entries"][1], "sha256": "q"},
                         {"kind": "class", "path": "a/Old.class", "module": "W", "artifact": "w.war", "sha256": "z"}]}
    ok, counts, diffs = nz.proof_compare(first, worse)
    assert not ok
    assert [nz.diff_text(d) for d in diffs] == ["changed: class `a/C.class` of `W`", "changed: page `i.jsp` of `W`",
                                               "lost: deliverable `extra.jar` of `W`", "added: class `a/Old.class` of `W`"]
    why = nz.proof_why(diffs)
    assert why.startswith("the rebuilt artifacts lack 1 entry(ies) the original held (`extra.jar`)")
    assert "1 class(es) came out different from the original build (`a/C.class`)" in why
    assert why.endswith("the module's own folders hold 1 file(s) the original build did not package (`a/Old.class`): "
                        "remove them or wire them into the build and run again")


def test_read_package_skips_a_bom_and_crlf(tmp_path):
    p = tmp_path / "A.java"
    p.write_bytes(b"\xef\xbb\xbf// head\r\npackage a.b;\r\nclass A {}\r\n")
    assert nz.read_package(p) == "a.b"


def test_edge_refusals_symlink_letter_case_and_module_info(tmp_path):
    _write(tmp_path, {**BASE, "DEV/src/module-info.java": "module m {}", "DEV/html/I.jsp": "jsp2"})
    (tmp_path / "DEV/link.properties").symlink_to(tmp_path / "DEV/conf/x.properties")
    with pytest.raises(nz.Refused, match="symbolic link"):
        nz.plan_normalization(tmp_path, {"entries": [_entry("resource", "x.properties", "DEV/link.properties")]},
                              {"APP/WEB"})
    with pytest.raises(nz.Refused, match="differ only in letter case"):
        nz.plan_normalization(tmp_path, {"entries": [_entry("page", "i.jsp", "DEV/html/i.jsp"),
                                                     _entry("page", "I.jsp", "DEV/html/I.jsp")]}, {"APP/WEB"})
    with pytest.raises(nz.Refused, match="module descriptor"):
        nz.plan_normalization(tmp_path, {"entries": [_entry("class", "module-info.class", "DEV/src/module-info.java")]},
                              {"APP/WEB"})


def test_a_class_with_several_sources_is_decided_by_the_compiled_roots(tmp_path):
    files = {**BASE, "DEV/backup/src/a/b/C.java": "package a.b;\nclass C { old }\n"}
    _write(tmp_path, files)
    listing = {"entries": [_entry("class", "a/b/C.class", "DEV/src/a/b/C.java")]}
    java = [f for f in files if f.endswith(".java")]
    plan = nz.plan_normalization(tmp_path, listing, {"APP/WEB"}, java_files=java, class_roots=lambda m: ["DEV/src"])
    assert [m.source for m in plan.moves] == ["DEV/src/a/b/C.java"]
    with pytest.raises(nz.Refused, match=r"matches several source files .*`DEV/backup/src/a/b/C.java`, "
                                         r"`DEV/src/a/b/C.java`"):
        nz.plan_normalization(tmp_path, listing, {"APP/WEB"}, java_files=java, class_roots=lambda m: ["DEV"])


def test_compiled_source_roots_follow_the_effective_pom(tmp_path):
    body = """  <properties><D>${basedir}/../../DEV</D></properties>
  <build><sourceDirectory>src/own</sourceDirectory><plugins>
    <plugin><artifactId>maven-compiler-plugin</artifactId><executions>
      <execution><id>default-compile</id><phase>none</phase></execution>
      <execution><id>dev</id><phase>compile</phase><goals><goal>compile</goal></goals><configuration>
        <compileSourceRoots><compileSourceRoot>${D}/src</compileSourceRoot></compileSourceRoots></configuration></execution>
    </executions></plugin>
    <plugin><artifactId>build-helper-maven-plugin</artifactId><executions><execution><id>gen</id>
      <goals><goal>add-source</goal></goals><configuration><sources><source>gen</source></sources></configuration>
    </execution></executions></plugin>
  </plugins></build>
"""
    _write(tmp_path, {"APP/WEB/pom.xml": _pom(body)})
    assert nz.compiled_source_roots(tmp_path, "APP/WEB") == ["DEV/src", "APP/WEB/gen"]   # the switched-off default is out
    _write(tmp_path, {"APP/STD/pom.xml": _pom("")})
    assert nz.compiled_source_roots(tmp_path, "APP/STD") == ["APP/STD/src/main/java"]


def test_the_listing_names_the_source_under_the_compiled_roots(tmp_path):
    from sbmig.analyze.packaged import ProjectFiles
    _write(tmp_path, {"DEV/backup/src/a/b/C.java": "x", "DEV/src/a/b/C.java": "y"})
    pf = ProjectFiles.walk(tmp_path)
    assert pf.java_source("a/b/C$In.class") == "DEV/backup/src/a/b/C.java"        # no roots: the first by name
    assert pf.java_source("a/b/C.class", ["DEV/src"]) == "DEV/src/a/b/C.java"
    assert pf.java_source("a/b/C.class", ["DEV"]) == ""                            # not decided: none named
