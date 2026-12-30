"""A file the normalisation moves may be the file a `<systemPath>` names: the module's own declarations follow the
file, and a file named from a place that is not edited (another pom, a parent, a profile) is copied, not moved. A tree
without such a declaration keeps its plan, its pom bytes and its lines."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from sbmig.core.models import LayoutNormalization
from sbmig.report.i18n import tr_line
from sbmig.restructure import normalize as nz

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
JAR = "APP/DEV/lib/fwlib/example-fw-core-5.2.2.jar"
LIB = "APP/DEV/lib/fwlib/example-lib-1.0.jar"
WEBLIB = "APP/EAR/src/main/webapp/WEB-INF/lib"
NEW = "${project.basedir}/src/main/webapp/WEB-INF/lib/"
PROPS = """  <properties>
    <DIR_DEV>${basedir}/../DEV</DIR_DEV>
    <DIR_LIB>${DIR_DEV}/lib</DIR_LIB>
  </properties>
"""
BUILD = """  <build><sourceDirectory>${DIR_DEV}/src</sourceDirectory>%s</build>
"""


def _dep(path: str, aid: str = "example-fw-core") -> str:
    return (f"<dependency><groupId>com.example.app</groupId><artifactId>{aid}</artifactId><version>5.2.2</version>"
            f"<scope>system</scope><systemPath>{path}</systemPath></dependency>")


def _pom(body: str, aid: str = "p1") -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
            f"  <groupId>com.example.app</groupId><artifactId>{aid}</artifactId><version>1.0.0</version>\n"
            f"{body}</project>\n")


def _tree(root: Path, pom: str, others: dict[str, str] | None = None) -> list[str]:
    files = {JAR: "fw", LIB: "lib", "APP/DEV/src/A.java": "class A {}", "APP/EAR/pom.xml": pom, **(others or {})}
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return sorted(f for f in files if f.endswith("pom.xml"))


def _plan(root: Path) -> nz.Plan:
    row = {"module": "APP/EAR", "artifact": "p1.war", "sha256": "s"}
    listing = {"entries": [{"kind": "class", "path": "A.class", "source": "APP/DEV/src/A.java", **row}],
               "lib_files": [{"kind": "lib", "path": f"WEB-INF/lib/{Path(p).name}", "source": p, **row}
                             for p in (JAR, LIB)]}
    plan = nz.plan_normalization(root, nz.proof_listing(listing), {"APP/EAR"})
    assert plan is not None
    return plan


def _follow(root: Path, poms: list[str]) -> tuple[nz.Plan, nz.PomEdit, dict[str, str]]:
    plan = _plan(root)
    named = nz.follow_system_paths(root, plan, poms)
    return plan, nz.edit_pom(root, "APP/EAR", system_paths=named), named


def _ops(plan: nz.Plan) -> dict[str, str]:
    return {m.source: m.op for m in plan.moves}


def test_every_declaration_of_the_main_body_follows_the_moved_file(tmp_path):
    fw = "${DIR_LIB}/fwlib/example-fw-core-5.2.2.jar"
    plugin = ("<plugins><plugin><artifactId>maven-antrun-plugin</artifactId><version>3.1.0</version><dependencies>"
              + _dep("${project.basedir}/../DEV/lib/fwlib/example-lib-1.0.jar", "example-lib")
              + "</dependencies></plugin></plugins>")
    pom = _pom(PROPS + f"  <dependencyManagement><dependencies>{_dep(fw)}</dependencies></dependencyManagement>\n"
               f"  <dependencies>{_dep(fw)}{_dep('${unknown.home}/fwlib/x.jar', 'x')}"
               f"{_dep('${DIR_LIB}/other/stays.jar', 'y')}</dependencies>\n" + BUILD % plugin)
    plan, edit, named = _follow(tmp_path, _tree(tmp_path, pom))
    assert named == {JAR: f"{WEBLIB}/example-fw-core-5.2.2.jar", LIB: f"{WEBLIB}/example-lib-1.0.jar"}
    assert set(_ops(plan).values()) == {"move"} and plan.kept == [] and edit.system_paths == 3
    text = edit.data.decode()
    assert text.count(f"<systemPath>{NEW}example-fw-core-5.2.2.jar</systemPath>") == 2
    assert text.count(f"<systemPath>{NEW}example-lib-1.0.jar</systemPath>") == 1
    # an unresolved value and a file that does not move stay as written, and so does the property they use
    assert "<systemPath>${unknown.home}/fwlib/x.jar</systemPath>" in text
    assert "<systemPath>${DIR_LIB}/other/stays.jar</systemPath>" in text and "<DIR_LIB>" in text


@pytest.mark.parametrize("where", ["other", "parent", "inherited", "profile"])
def test_a_file_named_from_a_place_that_is_not_edited_is_copied(tmp_path, where):
    others: dict[str, str] = {}
    extra = parent = ""
    if where == "other":                   # its own folder and its own property
        others["TOOL/pom.xml"] = _pom("  <properties><L>${basedir}/../APP/DEV/lib</L></properties>\n  <dependencies>"
                                      + _dep("${L}/fwlib/example-fw-core-5.2.2.jar") + "</dependencies>\n", "tool")
    elif where == "parent":                # read from the parent's own folder
        others["APP/pom.xml"] = _pom("  <dependencies>" + _dep("${basedir}/DEV/lib/fwlib/example-fw-core-5.2.2.jar")
                                     + "</dependencies>\n", "all")
    elif where == "inherited":             # Maven reads ${basedir} against the module that inherits it
        others["APP/pom.xml"] = _pom("  <dependencies>" + _dep("${basedir}/../DEV/lib/fwlib/example-fw-core-5.2.2.jar")
                                     + "</dependencies>\n", "all")
        parent = ("  <parent><groupId>com.example.app</groupId><artifactId>all</artifactId><version>1.0.0</version>"
                  "</parent>\n")
    else:
        extra = ("  <profiles><profile><id>dev</id><dependencies>"
                 + _dep("${DIR_LIB}/fwlib/example-fw-core-5.2.2.jar") + "</dependencies></profile></profiles>\n")
    pom = _pom(parent + PROPS + f"  <dependencies>{_dep('${DIR_LIB}/fwlib/example-fw-core-5.2.2.jar')}"
               f"{_dep('${DIR_LIB}/fwlib/example-lib-1.0.jar', 'example-lib')}</dependencies>\n" + BUILD % "" + extra)
    plan, edit, _named = _follow(tmp_path, _tree(tmp_path, pom, others))
    assert _ops(plan) == {JAR: "copy", LIB: "move", "APP/DEV/src/A.java": "move"} and plan.kept == [JAR]
    text = edit.data.decode()
    assert text.count(NEW) == 2 == edit.system_paths                             # the module still names its own copy
    assert text.count("${DIR_LIB}/fwlib/example-fw-core-5.2.2.jar") == (1 if where == "profile" else 0)


def test_a_path_that_differs_only_in_letter_case_follows_when_it_is_the_same_file(tmp_path):
    pom = _pom(PROPS + "  <dependencies>" + _dep("${DIR_LIB}/FwLib/Example-FW-core-5.2.2.jar") + "</dependencies>\n"
               + BUILD % "")
    poms = _tree(tmp_path, pom)
    same = os.path.exists(tmp_path / JAR.upper())                                # a file system that ignores case
    _p, edit, named = _follow(tmp_path, poms)
    assert (list(named) == [JAR]) is same and edit.system_paths == int(same)


def test_nothing_changes_without_a_declaration_of_a_planned_file(tmp_path):
    pom = _pom(PROPS + "  <dependencies>" + _dep("${DIR_LIB}/other/stays.jar") + "</dependencies>\n" + BUILD % "")
    poms = _tree(tmp_path, pom)
    before = _plan(tmp_path)
    plan, edit, named = _follow(tmp_path, poms)
    assert named == {} and plan == before
    assert edit == nz.edit_pom(tmp_path, "APP/EAR") and edit.system_paths == 0
    assert "<systemPath>${DIR_LIB}/other/stays.jar</systemPath>" in edit.data.decode()
    assert nz.system_path_record(plan, edit, named) is None                      # no record, so no key and no line


def _line(count: int, kept: int) -> str:
    rec = {"kind": nz.SYSTEM_PATHS, "count": count, "kept": [f"DEV/lib/{i}.jar" for i in range(kept)],
           "folders": [WEBLIB] if count else [], "kept_folders": [WEBLIB] if kept else []}
    done = LayoutNormalization(state="normalized", module="APP/EAR", artifact="p1.war", pom="APP/EAR/pom.xml",
                               removals=[rec])
    lines = [ln for ln in nz.record_lines(done, None) if "<systemPath>" in ln]
    assert len(lines) == 1 and len(lines[0]) <= nz.LINE_LIMIT
    return lines[0]


@pytest.mark.parametrize("count,kept", [(37, 0), (36, 2), (0, 2)])
def test_one_line_tells_the_pom_the_count_and_the_folder_also_in_korean(count, kept):
    line = _line(count, kept)
    ko = tr_line("ko", line)
    assert WEBLIB in line and "DEV/lib/0.jar" not in line
    assert ko != line and WEBLIB in ko and "names" not in ko and not ko.startswith(" ")
    assert ("`APP/EAR/pom.xml`" in ko and f"{count}개" in ko) is bool(count)
    assert (f"{kept}개는 옮기지 않고 복사했습니다" in ko) is bool(kept)
