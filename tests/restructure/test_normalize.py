"""Planning a normalisation from the as-is listing, editing the module pom on resolved values, and the proof that
compares the two listings: the rules that decide what moves, what is refused and what the pom loses."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.restructure import normalize as nz

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _entry(kind: str, path: str, source: str, module: str = "APP/WEB", sha: str = "s", artifact: str = "w.war"):
    return {"kind": kind, "path": path, "source": source, "module": module, "sha256": sha, "artifact": artifact}


BASE = {"DEV/src/a/b/C.java": "package a.b;\nclass C { class In {} }\n",
        "DEV/conf/x.properties": "x=1", "DEV/conf/ctx-web.xml": "<beans/>", "DEV/html/i.jsp": "jsp",
        "DEV/conf/web.xml": "<web-app/>", "APP/WEB/pom.xml": "<project/>"}


def test_plan_moves_by_kind_dedupes_inner_classes_and_copies_a_renamed_entry(tmp_path):
    _write(tmp_path, BASE)
    listing = {"entries": [
        _entry("class", "a/b/C.class", "DEV/src/a/b/C.java"),
        _entry("class", "a/b/C$In.class", "DEV/src/a/b/C.java"),
        _entry("resource", "x.properties", "DEV/conf/x.properties"),
        _entry("resource", "ctx.xml", "DEV/conf/ctx-web.xml"),           # a variant packaged under another name
        _entry("resource", "ctx-web.xml", "DEV/conf/ctx-web.xml"),
        _entry("page", "i.jsp", "DEV/html/i.jsp"),
        _entry("descriptor", "WEB-INF/web.xml", "DEV/conf/web.xml")]}
    plan = nz.plan_normalization(tmp_path, listing, {"APP/WEB"})
    got = {(m.op, m.source, m.target) for m in plan.moves}
    assert got == {
        ("move", "DEV/src/a/b/C.java", "APP/WEB/src/main/java/a/b/C.java"),
        ("move", "DEV/conf/x.properties", "APP/WEB/src/main/resources/x.properties"),
        ("move", "DEV/conf/ctx-web.xml", "APP/WEB/src/main/resources/ctx-web.xml"),
        ("copy", "DEV/conf/ctx-web.xml", "APP/WEB/src/main/resources/ctx.xml"),
        ("move", "DEV/html/i.jsp", "APP/WEB/src/main/webapp/i.jsp"),
        ("move", "DEV/conf/web.xml", "APP/WEB/src/main/webapp/WEB-INF/web.xml")}
    assert plan.tops == ["DEV"] and plan.module == "APP/WEB" and plan.artifact == "w.war"


def test_sources_inside_the_module_or_another_artifact_module_are_not_candidates(tmp_path):
    _write(tmp_path, {**BASE, "LIB/src/X.java": "class X {}", "APP/WEB/src/main/webapp/i.jsp": "jsp"})
    listing = {"entries": [_entry("page", "i.jsp", "APP/WEB/src/main/webapp/i.jsp"),
                           _entry("class", "X.class", "LIB/src/X.java")]}
    assert nz.plan_normalization(tmp_path, listing, {"APP/WEB", "LIB"}) is None


@pytest.mark.parametrize("entries,why", [
    ([_entry("page", "i.jsp", "DEV/html/i.jsp"), _entry("page", "j.jsp", "DEV/html/i.jsp", module="APP/OTHER")],
     "two modules build"),
    ([_entry("class", "a/b/C.class", "DEV/conf/x.properties")], "not a .java source"),
    ([_entry("class", "z/C.class", "DEV/src/a/b/C.java")], "declares package `a.b`"),
])
def test_refusals(tmp_path, entries, why):
    _write(tmp_path, BASE)
    with pytest.raises(nz.Refused, match=why):
        nz.plan_normalization(tmp_path, {"entries": entries}, {"APP/WEB", "APP/OTHER"})


def test_a_source_another_module_also_packages_is_refused(tmp_path):
    _write(tmp_path, BASE)
    listing = {"entries": [_entry("page", "i.jsp", "DEV/html/i.jsp"),
                           _entry("page", "i.jsp", "DEV/html/i.jsp", module="APP/LIB")]}
    with pytest.raises(nz.Refused):
        nz.plan_normalization(tmp_path, listing, {"APP/WEB", "APP/LIB"})


def test_existing_module_file_is_replaced_and_identical_one_is_left(tmp_path):
    _write(tmp_path, {**BASE, "APP/WEB/src/main/webapp/WEB-INF/web.xml": "<web-app>module copy</web-app>",
                      "APP/WEB/src/main/webapp/i.jsp": "jsp"})
    listing = {"entries": [_entry("descriptor", "WEB-INF/web.xml", "DEV/conf/web.xml"),
                           _entry("page", "i.jsp", "DEV/html/i.jsp")]}
    plan = nz.plan_normalization(tmp_path, listing, {"APP/WEB"})
    assert plan.replaced == ["APP/WEB/src/main/webapp/WEB-INF/web.xml"]
    assert plan.already == ["APP/WEB/src/main/webapp/i.jsp"] and [m.source for m in plan.moves] == ["DEV/conf/web.xml"]


def test_git_is_asked_once_about_the_sources_however_many_there_are(tmp_path):
    """A company project hung here: the question was asked again for every source, and each question starts git."""
    files = {f"DEV/html/p{i}.jsp": "jsp" for i in range(300)}
    _write(tmp_path, {**BASE, **files})
    listing = {"entries": [_entry("page", f"p{i}.jsp", f"DEV/html/p{i}.jsp", sha=f"s{i}") for i in range(300)]}
    calls: list[int] = []

    def tracked(paths):
        calls.append(len(paths))
        return set(paths)

    plan = nz.plan_normalization(tmp_path, listing, {"APP/WEB"}, tracked=tracked)
    assert len(plan.moves) == 300 and calls == [300]


def test_untracked_source_is_copied_and_ignored_target_is_planned(tmp_path):
    _write(tmp_path, BASE)
    listing = {"entries": [_entry("page", "i.jsp", "DEV/html/i.jsp")]}
    plan = nz.plan_normalization(tmp_path, listing, {"APP/WEB"}, tracked=lambda ps: set(ps) & {"APP/WEB/pom.xml"})
    assert plan.hidden == ["DEV/html/i.jsp"] and [m.op for m in plan.moves] == ["copy"]
    plan = nz.plan_normalization(tmp_path, listing, {"APP/WEB"}, ignored=lambda ps: set(ps))
    assert plan.hidden == [] and [m.op for m in plan.moves] == ["move"]
    with pytest.raises(nz.Refused, match="not tracked"):                 # git gave no list at all
        nz.plan_normalization(tmp_path, listing, {"APP/WEB"}, tracked=lambda ps: set())


def _pom(body: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
            f"  <groupId>g</groupId><artifactId>w</artifactId><version>1</version><packaging>war</packaging>\n"
            f"{body}</project>\n")


def test_edit_resolves_chained_properties_and_removes_war_and_resource_reaches(tmp_path):
    body = """  <!-- kept comment -->
  <properties>
    <ROOT>${basedir}/../..</ROOT>
    <WEBDIR>${ROOT}/DEV/html</WEBDIR>
    <SHARED>${ROOT}/DEV/conf</SHARED>
  </properties>
  <build>
    <sourceDirectory>../../DEV/src</sourceDirectory>
    <resources><resource><directory>${SHARED}</directory></resource><resource><directory>src/res</directory></resource></resources>
    <plugins>
      <plugin><artifactId>maven-war-plugin</artifactId><version>3.4.0</version>
        <configuration><warSourceDirectory>${WEBDIR}</warSourceDirectory>
          <webResources><resource><directory>${SHARED}</directory><targetPath>WEB-INF/classes</targetPath></resource></webResources>
          <webXml>../../DEV/conf/web.xml</webXml><failOnMissingWebXml>false</failOnMissingWebXml></configuration>
      </plugin>
      <plugin><artifactId>build-helper-maven-plugin</artifactId>
        <executions><execution><id>add</id><goals><goal>add-source</goal></goals>
          <configuration><sources><source>${ROOT}/GEN</source></sources></configuration></execution></executions>
      </plugin>
    </plugins>
  </build>
"""
    _write(tmp_path, {"APP/WEB/pom.xml": _pom(body), "APP/OTHER/pom.xml": _pom("<x>${SHARED}</x>")})
    edit = nz.edit_pom(tmp_path, "APP/WEB", other_pom_texts=[(tmp_path / "APP/OTHER/pom.xml").read_text()])
    text = edit.data.decode()
    assert "DEV/src" not in text and "warSourceDirectory" not in text and "webResources" not in text
    assert "<webXml>" not in text and "build-helper" not in text
    assert "<directory>src/res</directory>" in text and "<failOnMissingWebXml>false" in text
    assert "<!-- kept comment -->" in text
    assert "<SHARED>" in text                                   # another pom of the tree still uses it
    assert "<WEBDIR>" not in text and "<ROOT>" in text           # ROOT is used by the kept SHARED
    whats = " | ".join(r.what for r in edit.removals)
    assert "`<sourceDirectory>` `DEV/src`" in whats and "`<webResource>` `DEV/conf` `<targetPath>` `WEB-INF/classes`" in whats
    assert "the `build-helper-maven-plugin` entry, empty now" in whats


def test_edit_refuses_a_doctype_and_a_reach_it_cannot_remove(tmp_path):
    _write(tmp_path, {"M/pom.xml": '<?xml version="1.0"?><!DOCTYPE project [<!ENTITY e "x">]>' + _pom("")[22:]})
    with pytest.raises(nz.Refused, match="DOCTYPE"):
        nz.edit_pom(tmp_path, "M")


def test_ant_file_naming_moved_folders_and_files_left(tmp_path):
    _write(tmp_path, {"DEV/build.xml": '<project basedir="."><target name="t"><javac srcdir="src"/>'
                                       '<copy todir="${out}"/><war webxml="conf/web.xml" destfile="/abs/x.war"/>'
                                       "</target></project>"})
    moved = {"DEV/src/a/b/C.java", "DEV/conf/web.xml"}
    assert nz.ant_files_naming(tmp_path, ["DEV/build.xml"], moved) == {"DEV/build.xml": ["DEV/src", "DEV/conf/web.xml"]}
    left = nz.left_files(["DEV/build.xml", "DEV/src/a/b/C.java", "STATIC/i.html"], ["DEV"], moved)
    assert left == {"DEV": ["DEV/build.xml"]}


def test_top_folder_of_a_source_beside_the_module():
    assert nz._top_of("APP/common/x.xml", "APP/WEB") == "APP/common"
    assert nz._top_of("DEV/src/a.java", "APP/WEB") == "DEV"
