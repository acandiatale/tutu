"""v2.1z-ef rules 1, 2 and 4: a top pom whose folder holds nothing but itself is left out of the top poms of a tree
without a root pom (the conversion's `read_names`, the generated aggregator), never touched, and named."""
from __future__ import annotations

import fnmatch
import os
import time
from pathlib import Path

import pytest

from sbmig.analyze import pom_only as po
from sbmig.analyze.aggregator import POM_ONLY_REASON, plan_aggregator, pom_only_left_out, top_poms
from sbmig.analyze.analyzer import PathView
from sbmig.loop.convert import read_names

TWO_TOPS = ("the project has no root pom and 2 separate top poms (DEV/pom.xml, APP/BATCH/pom.xml); the package "
            "cannot be taken from one of them")

DEV_POM = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId>
  <artifactId>example-web</artifactId>
  <version>1.0.0</version>
  <packaging>war</packaging>
  <build>
    <sourceDirectory>src</sourceDirectory>
  </build>
</project>
"""


def batch_pom(extra: str = "", aid: str = "example-batch") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId>
  <artifactId>{aid}</artifactId>
  <version>1.0.0</version>
{extra}</project>
"""


def _write(root: Path, files: dict[str, str]) -> PathView:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return PathView(root)


def tree_a(root: Path, batch: str | None = None, dev: str = DEV_POM, **more: str) -> PathView:
    files = {"DEV/pom.xml": dev, "DEV/src/com/example/web/ExampleController.java":
             "package com.example.web;\npublic class ExampleController {}\n",
             "APP/BATCH/pom.xml": batch if batch is not None else batch_pom()}
    files.update(more)
    return _write(root, files)


def _today(ws: PathView) -> None:
    """The results of the code before v2.1z-ef on a DEV + APP/BATCH tree."""
    assert [t.path for t in top_poms(ws)] == ["DEV/pom.xml", "APP/BATCH/pom.xml"]
    assert read_names(ws) == (None, TWO_TOPS, "")
    assert plan_aggregator(ws) is None
    assert pom_only_left_out(ws) == []


# --- (a): the pom alone in its folder ------------------------------------------------------------------------------
def test_tree_a_leaves_the_batch_pom_out_everywhere(tmp_path):
    ws = tree_a(tmp_path)
    before = (tmp_path / "APP/BATCH/pom.xml").read_bytes()
    tops = top_poms(ws)
    assert [t.path for t in tops] == ["DEV/pom.xml"]
    names, problem, source = read_names(ws)
    assert problem == "" and source == "top pom DEV/pom.xml"
    assert names is not None and names.artifact_id == "example-web" and names.group_id == "com.example"
    plan = plan_aggregator(ws)
    assert plan is not None and plan.modules == ["DEV"]
    assert plan.pom_only == ["APP/BATCH/pom.xml"] and plan.excluded == []
    assert pom_only_left_out(ws) == ["APP/BATCH/pom.xml"]
    assert POM_ONLY_REASON == "holds only its pom: nothing to build; not part of this run"
    assert (tmp_path / "APP/BATCH/pom.xml").read_bytes() == before                # the file is not touched
    assert not (tmp_path / "pom.xml").exists()


def test_ide_metadata_and_empty_folders_do_not_count(tmp_path):
    ws = tree_a(tmp_path, **{"APP/BATCH/.project": "<projectDescription/>\n",
                             "APP/BATCH/.classpath": "<classpath/>\n",
                             "APP/BATCH/.settings/org.eclipse.jdt.core.prefs": "x=1\n",
                             "APP/BATCH/.settings/org.eclipse.core.resources.prefs": "x=1\n",
                             "APP/BATCH/example.iml": "<module/>\n",
                             "APP/BATCH/target/classes/Example.class": "x"})
    (tmp_path / "APP/BATCH/src/main/java").mkdir(parents=True)
    (tmp_path / "APP/BATCH/src/test/resources").mkdir(parents=True)
    assert [t.path for t in top_poms(ws)] == ["DEV/pom.xml"]
    assert plan_aggregator(ws).pom_only == ["APP/BATCH/pom.xml"]


# --- (b) and other trees that behave as today ---------------------------------------------------------------------
def test_one_java_file_beside_the_pom_keeps_todays_results(tmp_path):
    _today(tree_a(tmp_path, **{"APP/BATCH/src/main/java/com/example/batch/ExampleJob.java":
                               "package com.example.batch;\npublic class ExampleJob {}\n"}))


def test_a_readme_beside_the_pom_keeps_todays_results(tmp_path):
    _today(tree_a(tmp_path, **{"APP/BATCH/README.txt": "batch\n"}))


@pytest.mark.parametrize("extra", [
    "  <build><sourceDirectory>../../DEV/src</sourceDirectory></build>\n",
    "  <properties><example.src>../../DEV/src</example.src></properties>\n",
    "  <properties><example.src>..\\\\..\\\\DEV\\\\src</example.src></properties>\n",
    "  <build><resources><resource><directory>conf</directory></resource></resources></build>\n",
    "  <profiles><profile><id>p</id><modules><module>jobs</module></modules></profile></profiles>\n",
], ids=["sourceDirectory-dotdot", "property-dotdot", "property-backslash-dotdot", "resources", "profile-module"])
def test_a_pom_that_builds_from_elsewhere_is_not_pom_only(tmp_path, extra):
    _today(tree_a(tmp_path, batch=batch_pom(extra)))


def test_a_commented_out_source_directory_does_not_count(tmp_path):
    ws = tree_a(tmp_path, batch=batch_pom("  <!-- <build><sourceDirectory>../../DEV/src</sourceDirectory></build> -->\n"))
    assert [t.path for t in top_poms(ws)] == ["DEV/pom.xml"]


def test_a_pom_another_pom_depends_on_is_not_pom_only(tmp_path):
    dev = DEV_POM.replace("  <build>", "  <dependencies><dependency><groupId>com.example</groupId>"
                                       "<artifactId>example-batch</artifactId><version>1.0.0</version></dependency>"
                                       "</dependencies>\n  <build>")
    ws = tree_a(tmp_path, dev=dev)
    assert [t.path for t in top_poms(ws)] == ["DEV/pom.xml", "APP/BATCH/pom.xml"]
    plan = plan_aggregator(ws)                       # today: the two linked poms are listed together
    assert plan is not None and sorted(plan.modules) == ["APP/BATCH", "DEV"] and plan.pom_only == []
    assert pom_only_left_out(ws) == []


def test_a_pom_another_pom_names_as_parent_is_not_pom_only(tmp_path):
    dev = DEV_POM.replace("  <groupId>com.example</groupId>\n  <artifactId>example-web",
                          "  <parent><groupId>com.example</groupId><artifactId>example-batch</artifactId>"
                          "<version>1.0.0</version></parent>\n  <artifactId>example-web")
    ws = tree_a(tmp_path, dev=dev)
    assert [t.path for t in top_poms(ws)] == ["DEV/pom.xml", "APP/BATCH/pom.xml"]
    assert pom_only_left_out(ws) == []


def test_every_top_pom_pom_only_leaves_nothing_out(tmp_path):
    ws = _write(tmp_path, {"A/pom.xml": batch_pom(aid="example-a"), "B/pom.xml": batch_pom(aid="example-b")})
    assert [t.path for t in top_poms(ws)] == ["A/pom.xml", "B/pom.xml"]
    assert plan_aggregator(ws) is None and pom_only_left_out(ws) == []


def test_a_tree_with_a_root_pom_is_unchanged(tmp_path):
    root = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>example-root"
            "</artifactId><version>1</version><packaging>pom</packaging><modules><module>DEV</module></modules>"
            "</project>\n")
    ws = tree_a(tmp_path, **{"pom.xml": root})
    assert [t.path for t in top_poms(ws)] == ["pom.xml", "APP/BATCH/pom.xml"]
    assert plan_aggregator(ws) is None and pom_only_left_out(ws) == []


def test_a_tree_with_one_top_pom_is_unchanged(tmp_path):
    ws = _write(tmp_path, {"APP/BATCH/pom.xml": batch_pom()})
    assert [t.path for t in top_poms(ws)] == ["APP/BATCH/pom.xml"]
    plan = plan_aggregator(ws)
    assert plan.modules == ["APP/BATCH"] and plan.pom_only == []
    assert read_names(ws)[2] == "top pom APP/BATCH/pom.xml"


def test_an_aggregating_app_pom_with_a_pom_only_batch_is_unchanged(tmp_path):
    """(d): APP/pom.xml lists BATCH: BATCH is not a top pom, so nothing changes."""
    app = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>example-app"
           "</artifactId><version>1</version><packaging>pom</packaging><modules><module>BATCH</module>"
           "<module>../DEV</module></modules></project>\n")
    ws = tree_a(tmp_path, **{"APP/pom.xml": app})
    assert [t.path for t in top_poms(ws)] == ["APP/pom.xml"]
    plan = plan_aggregator(ws)
    assert plan.modules == ["APP"] and plan.pom_only == []


# --- rule 4: hostile input ------------------------------------------------------------------------------------------
def test_a_folder_with_100000_files_stops_at_the_first_file(tmp_path):
    ws = tree_a(tmp_path)
    d = tmp_path / "APP/BATCH/data"
    d.mkdir()
    for i in range(100_000):
        (d / f"f{i}.dat").touch()
    t0 = time.monotonic()
    _today(ws)
    assert time.monotonic() - t0 < 20


def test_a_scan_that_hits_the_cap_is_not_pom_only(tmp_path, monkeypatch):
    ws = tree_a(tmp_path)
    for i in range(30):
        (tmp_path / f"APP/BATCH/e{i}").mkdir()
    monkeypatch.setattr(po, "SCAN_ENTRY_CAP", 10)
    _today(ws)


def test_a_link_loop_is_not_pom_only(tmp_path):
    ws = tree_a(tmp_path)
    os.symlink(tmp_path / "APP/BATCH", tmp_path / "APP/BATCH/loop")
    _today(ws)


def test_a_link_to_a_file_outside_the_project_is_not_pom_only(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_text("x\n", encoding="utf-8")
    proj = tmp_path / "proj"
    ws = tree_a(proj)
    os.symlink(outside, proj / "APP/BATCH/example.txt")
    _today(ws)


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads every folder")
def test_an_unreadable_folder_is_not_pom_only(tmp_path):
    ws = tree_a(tmp_path)
    locked = tmp_path / "APP/BATCH/locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        _today(ws)
    finally:
        locked.chmod(0o755)


def test_only_the_pom_never_raises_on_a_missing_folder(tmp_path):
    assert po.only_the_pom(tmp_path, "nowhere") is False


# --- rule 2 read narrowly: only a tree that is refused today and that leaving them out lets go on ------------------
def test_a_lone_aggregator_beside_a_pom_only_pom_keeps_todays_plan(tmp_path):
    app = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>example-app"
           "</artifactId><version>1</version><packaging>pom</packaging><modules><module>WEB</module></modules>"
           "</project>\n")
    web = DEV_POM.replace("example-web", "example-front")
    ws = _write(tmp_path, {"APP/pom.xml": app, "APP/WEB/pom.xml": web,
                           "APP/WEB/src/Example.java": "class Example {}\n", "OLD/pom.xml": batch_pom()})
    assert [t.path for t in top_poms(ws)] == ["APP/pom.xml", "OLD/pom.xml"]
    plan = plan_aggregator(ws)
    assert plan.modules == ["APP"] and plan.excluded == ["OLD/pom.xml"] and plan.pom_only == []
    assert pom_only_left_out(ws) == []


def test_a_tree_still_refused_without_the_pom_only_pom_keeps_todays_results(tmp_path):
    web = DEV_POM.replace("example-web", "example-front")
    ws = tree_a(tmp_path, **{"WEB/pom.xml": web, "WEB/src/Example.java": "class Example {}\n"})
    assert [t.path for t in top_poms(ws)] == ["DEV/pom.xml", "WEB/pom.xml", "APP/BATCH/pom.xml"]
    assert plan_aggregator(ws) is None and pom_only_left_out(ws) == []
    assert read_names(ws)[1].startswith("the project has no root pom and 3 separate top poms")


# --- PM decisions after phase 1: Q2 (parent relativePath), Q3 (markers, Maven's excludes), Q5 (the reason) ------
def test_dotdot_in_the_parent_relative_path_does_not_count(tmp_path):
    parent = ("  <parent><groupId>com.example</groupId><artifactId>example-outside</artifactId><version>1</version>"
              "<relativePath>../../pom.xml</relativePath></parent>\n")
    ws = tree_a(tmp_path, batch=batch_pom(parent))
    assert [t.path for t in top_poms(ws)] == ["DEV/pom.xml"]
    assert pom_only_left_out(ws) == ["APP/BATCH/pom.xml"]


def test_dotdot_elsewhere_beside_a_parent_still_counts(tmp_path):
    parent = ("  <parent><groupId>com.example</groupId><artifactId>example-outside</artifactId><version>1</version>"
              "<relativePath>../../pom.xml</relativePath></parent>\n"
              "  <properties><example.dir>../shared</example.dir></properties>\n")
    _today(tree_a(tmp_path, batch=batch_pom(parent)))


def test_an_in_tree_parent_with_a_relative_path_is_still_looked_at(tmp_path):
    base = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>example-base"
            "</artifactId><version>1</version><packaging>pom</packaging><parent><groupId>com.example</groupId>"
            "<artifactId>example-top</artifactId><version>1</version><relativePath>../x/pom.xml</relativePath>"
            "</parent><build><sourceDirectory>../DEV/src</sourceDirectory></build></project>\n")
    child = ("  <parent><groupId>com.example</groupId><artifactId>example-base</artifactId><version>1</version>"
             "<relativePath>../../BASE/pom.xml</relativePath></parent>\n")
    ws = tree_a(tmp_path, batch=batch_pom(child), **{"BASE/pom.xml": base})
    assert pom_only_left_out(ws) == []                       # the parent builds from elsewhere: not pom-only


@pytest.mark.parametrize("marker", sorted(po.empty_folder_markers()))
def test_an_empty_folder_marker_does_not_count(tmp_path, marker):
    ws = tree_a(tmp_path, **{f"APP/BATCH/src/main/java/{marker}": ""})
    assert pom_only_left_out(ws) == ["APP/BATCH/pom.xml"]


def test_the_markers_come_from_knowledge(tmp_path):
    assert {".gitkeep", ".keep"} <= po.empty_folder_markers()
    assert po.empty_folder_markers(tmp_path / "missing.yml") == frozenset()
    (tmp_path / "m.yml").write_text("empty_folder_markers: [.example-marker]\n", encoding="utf-8")
    assert po.empty_folder_markers(tmp_path / "m.yml") == frozenset({".example-marker"})


def test_without_the_marker_list_a_gitkeep_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(po, "empty_folder_markers", lambda path=None: frozenset())
    _today(tree_a(tmp_path, **{"APP/BATCH/src/main/java/.gitkeep": ""}))


def test_names_mavens_resource_copying_never_packages_do_not_count(tmp_path):
    names, folders = po._maven_excluded()                    # read through the conversion's loader, never copied
    plain = next(n for n in names if not any(c in n for c in "*?[") and n not in folders)
    folder = sorted(folders)[0]
    ws = tree_a(tmp_path, **{f"APP/BATCH/{plain}": "x\n", f"APP/BATCH/src/{folder}/Entries": "x\n",
                             "APP/BATCH/notes.txt~": "x\n"})
    if any(fnmatch.fnmatch("notes.txt~", n) for n in names):
        assert pom_only_left_out(ws) == ["APP/BATCH/pom.xml"]
    else:                                                     # the list no longer has "*~": the file counts
        _today(ws)


def test_without_mavens_list_those_names_count(tmp_path, monkeypatch):
    names, _folders = po._maven_excluded()
    plain = next(n for n in names if not any(c in n for c in "*?[") and n != ".DS_Store")
    monkeypatch.setattr(po, "_maven_excluded", lambda: ((), frozenset()))
    _today(tree_a(tmp_path, **{f"APP/BATCH/{plain}": "x\n"}))


def test_the_reason_does_not_call_dev_the_only_top_pom(tmp_path):
    plan = plan_aggregator(tree_a(tmp_path))
    assert plan.reason == ("no pom.xml at the project root; DEV/pom.xml is the only top-level pom with something to "
                           "build (APP/BATCH/pom.xml holds only its pom) — a root aggregator pom listing DEV lets "
                           "Maven run from the project root")


def test_two_pom_only_poms_are_named_together(tmp_path):
    ws = tree_a(tmp_path, **{"APP/TOOLS/pom.xml": batch_pom(aid="example-tools")})
    plan = plan_aggregator(ws)
    assert plan.pom_only == ["APP/BATCH/pom.xml", "APP/TOOLS/pom.xml"]
    assert "(APP/BATCH/pom.xml, APP/TOOLS/pom.xml hold only their pom)" in plan.reason


def test_a_single_top_tree_keeps_todays_reason(tmp_path):
    ws = _write(tmp_path, {"DEV/pom.xml": DEV_POM})
    assert plan_aggregator(ws).reason == ("no pom.xml at the project root; DEV/pom.xml is the only top-level pom — a "
                                          "root aggregator pom listing DEV lets Maven run from the project root")


# --- review fixes (PM decisions Y1–Y4) ------------------------------------------------------------------------------
DEP = ("<groupId>com.example</groupId><artifactId>example-batch</artifactId><version>1.0.0</version>")


@pytest.mark.parametrize("extra", [
    f"<profiles><profile><id>p</id><dependencies><dependency>{DEP}</dependency></dependencies></profile></profiles>",
    f"<build><extensions><extension>{DEP}</extension></extensions></build>",
    "<build><plugins><plugin><groupId>org.example</groupId><artifactId>example-maven-plugin</artifactId>"
    f"<version>1</version><dependencies><dependency>{DEP}</dependency></dependencies></plugin></plugins></build>",
    "<dependencies><dependency><groupId>org.example</groupId><artifactId>example-lib</artifactId><version>1</version>"
    "<exclusions><exclusion><groupId>com.example</groupId><artifactId>example-batch</artifactId></exclusion>"
    "</exclusions></dependency></dependencies>",
    "<profiles><profile><id>p</id><build><plugins><plugin><groupId>com.example</groupId>"
    "<artifactId>example-batch</artifactId></plugin></plugins></build></profile></profiles>",
], ids=["profile-dependency", "extension", "plugin-dependency", "exclusion", "profile-plugin"])
def test_y1_a_pom_another_pom_names_anywhere_is_not_left_out(tmp_path, extra):
    _today(tree_a(tmp_path, dev=DEV_POM.replace("  <build>", f"  {extra}\n  <build>", 1)))


def test_y1_the_own_artifact_id_and_the_parent_of_another_pom_do_not_count(tmp_path):
    """DEV's own artifactId and its parent's are not names of another pom (the parent is `_referenced`'s job)."""
    dev = DEV_POM.replace("<artifactId>example-web</artifactId>", "<artifactId>example-web</artifactId>\n"
                          "  <name>example-batch</name>")
    ws = tree_a(tmp_path, dev=dev)
    assert pom_only_left_out(ws) == ["APP/BATCH/pom.xml"]
    from xml.etree import ElementTree as ET
    p = ET.fromstring("<project><parent><artifactId>example-base</artifactId></parent><artifactId>example-web"
                      "</artifactId><dependencies><dependency><artifactId>example-batch</artifactId></dependency>"
                      "</dependencies></project>")
    assert po.named_artifacts(p) == {"example-batch"}


def test_y1_a_pom_that_cannot_be_read_again_leaves_nothing_out(tmp_path, monkeypatch):
    ws = tree_a(tmp_path)
    real = po._project
    monkeypatch.setattr(po, "_project", lambda w, rel: None if rel == "DEV/pom.xml" else real(w, rel))
    _today(ws)


def test_y1_each_pom_is_read_once_per_question(tmp_path, monkeypatch):
    files = {f"M{i}/pom.xml": batch_pom(aid=f"example-m{i}") for i in range(40)}
    for i in range(40):
        files[f"M{i}/src/A.java"] = "class A {}\n"
    ws = tree_a(tmp_path, **files)
    calls: list[str] = []
    real = po._project
    monkeypatch.setattr(po, "_project", lambda w, rel: calls.append(rel) or real(w, rel))
    poms, _ = __import__("sbmig.analyze.pom_parser", fromlist=["parse_poms"]).parse_poms(ws)
    po.pom_only_tops(ws, poms, poms)
    assert max(calls.count(rel) for rel in set(calls)) <= 2          # once for the names, once more for a candidate


def test_y3_a_file_in_settings_that_is_not_an_ide_file_counts(tmp_path):
    _today(tree_a(tmp_path, **{"APP/BATCH/.settings/batch.properties": "x=1\n"}))


def test_y3_ide_files_in_settings_do_not_count(tmp_path):
    ws = tree_a(tmp_path, **{"APP/BATCH/.settings/org.eclipse.jdt.core.prefs": "x=1\n",
                             "APP/BATCH/.settings/org.eclipse.wst.common.component": "<x/>\n"})
    assert pom_only_left_out(ws) == ["APP/BATCH/pom.xml"]


@pytest.mark.parametrize("prop", po.OTHER_FOLDER_PROPERTIES)
def test_y4_a_pom_naming_a_property_of_another_folder_is_not_left_out(tmp_path, prop):
    extra = ("  <build><plugins><plugin><artifactId>maven-antrun-plugin</artifactId><configuration><target>"
             f"<copy todir=\"x\"><fileset dir=\"${{{prop}}}/DEV/src\"/></copy></target></configuration></plugin>"
             "</plugins></build>\n")
    _today(tree_a(tmp_path, batch=batch_pom(extra)))


def test_y4_a_property_of_another_folder_in_element_text_counts(tmp_path):
    extra = ("  <build><plugins><plugin><artifactId>maven-assembly-plugin</artifactId><configuration><descriptors>"
             "<descriptor>${maven.multiModuleProjectDirectory}/DEV/assembly.xml</descriptor></descriptors>"
             "</configuration></plugin></plugins></build>\n")
    _today(tree_a(tmp_path, batch=batch_pom(extra)))


def test_y4_a_parent_naming_a_property_of_another_folder_counts(tmp_path):
    from sbmig.analyze.pom_parser import parse_poms
    base = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>example-base"
            "</artifactId><version>1</version><packaging>pom</packaging><properties><x>${user.dir}/DEV</x>"
            "</properties></project>\n")
    child = ("  <parent><groupId>com.example</groupId><artifactId>example-base</artifactId><version>1</version>"
             "<relativePath>../../BASE/pom.xml</relativePath></parent>\n")
    ws = tree_a(tmp_path, batch=batch_pom(child), **{"BASE/pom.xml": base})
    poms, _ = parse_poms(ws)
    batch = next(p for p in poms if p.path == "APP/BATCH/pom.xml")
    assert po.is_pom_only(ws, batch, poms) is False


# --- Y2: one test per mutant that survived the review (out/scratch/portbody/ef-review/mutate.py) ----------------------
def _pom_info(path, aid, *, parent=None, deps=(), managed=(), plugins=()):
    from sbmig.core.models import GAV, PluginInfo, PomInfo
    return PomInfo(path=path, group_id="com.example", artifact_id=aid, parent=parent,
                   dependencies=[GAV(group_id=g, artifact_id=a) for g, a in deps],
                   dependency_management=[GAV(group_id=g, artifact_id=a) for g, a in managed],
                   plugins=[PluginInfo(group_id="com.example", artifact_id=a) for a in plugins])


def test_y2_no_depmgmt_ref_a_managed_entry_is_a_reference():
    top = _pom_info("APP/BATCH/pom.xml", "example-batch")
    assert po._referenced(top, [top, _pom_info("DEV/pom.xml", "example-web",
                                               managed=[("com.example", "example-batch")])])


def test_y2_no_plugin_ref_a_plugin_is_a_reference():
    top = _pom_info("APP/BATCH/pom.xml", "example-batch")
    assert po._referenced(top, [top, _pom_info("DEV/pom.xml", "example-web", plugins=["example-batch"])])


@pytest.mark.parametrize("group", ["", "${project.groupId}", "com.example"])
def test_y2_group_exact_an_empty_or_unresolved_group_still_links(group):
    from sbmig.core.models import GAV
    top = _pom_info("APP/BATCH/pom.xml", "example-batch")
    assert po._links_to(GAV(group_id=group, artifact_id="example-batch"), top)
    assert not po._links_to(GAV(group_id="org.other", artifact_id="example-batch"), top)


def test_y2_no_attr_dotdot_a_dotdot_in_an_attribute_counts(tmp_path):
    extra = ("  <build><plugins><plugin><artifactId>maven-antrun-plugin</artifactId><configuration><target>"
             "<copy todir=\"x\"><fileset dir=\"../../DEV/src\"/></copy></target></configuration></plugin></plugins>"
             "</build>\n")
    _today(tree_a(tmp_path, batch=batch_pom(extra)))


def test_y2_no_parent_chain_an_in_tree_parent_with_a_build_folder_counts(tmp_path):
    from sbmig.analyze.pom_parser import parse_poms
    base = ("<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>example-base"
            "</artifactId><version>1</version><packaging>pom</packaging><build><sourceDirectory>src2"
            "</sourceDirectory></build></project>\n")
    child = ("  <parent><groupId>com.example</groupId><artifactId>example-base</artifactId><version>1</version>"
             "</parent>\n")
    ws = tree_a(tmp_path, batch=batch_pom(child), **{"BASE/pom.xml": base})
    poms, _ = parse_poms(ws)
    batch = next(p for p in poms if p.path == "APP/BATCH/pom.xml")
    assert po._parents_build_elsewhere(ws, batch, poms) is True
    assert po.is_pom_only(ws, batch, poms) is False


def test_y2_pom_xml_anywhere_a_nested_pom_counts(tmp_path):
    ws = tree_a(tmp_path, **{"APP/BATCH/sub/pom.xml": batch_pom(aid="example-sub")})
    assert po.only_the_pom(tmp_path, "APP/BATCH") is False
    assert po.only_the_pom(tmp_path, "APP/BATCH/sub") is True
    from sbmig.analyze.pom_parser import parse_poms
    poms, _ = parse_poms(ws)
    assert po.pom_only_tops(ws, poms, poms) == ["APP/BATCH/sub/pom.xml"]
    _today_three = [t.path for t in top_poms(ws)]               # leaving sub out still refuses: nothing left out
    assert _today_three == ["DEV/pom.xml", "APP/BATCH/pom.xml", "APP/BATCH/sub/pom.xml"]


def test_y2_target_anywhere_only_the_target_beside_the_pom_is_build_output(tmp_path):
    tree_a(tmp_path, **{"APP/BATCH/src/target/Example.txt": "x\n"})
    assert po.only_the_pom(tmp_path, "APP/BATCH") is False
    _write(tmp_path, {"APP/X/pom.xml": batch_pom(aid="example-x"), "APP/X/target/classes/A.class": "x"})
    assert po.only_the_pom(tmp_path, "APP/X") is True


# --- review pass 2 (PM decisions Z1–Z3) -----------------------------------------------------------------------------
REF = ("<profiles><profile><id>p</id><dependencies><dependency><groupId>com.example</groupId>"
       "<artifactId>example-batch</artifactId><version>1</version></dependency></dependencies></profile></profiles>")
BOMB = ("<?xml version=\"1.0\"?>\n<!DOCTYPE project [<!ENTITY a \"aaaaaaaaaa\"><!ENTITY b \"&a;&a;&a;&a;&a;&a;&a;&a;&a;"
        "&a;\"><!ENTITY c \"&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;\"><!ENTITY d \"&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;\"><!ENTITY e "
        "\"&d;&d;&d;&d;&d;&d;&d;&d;&d;&d;\"><!ENTITY f \"&e;&e;&e;&e;&e;&e;&e;&e;&e;&e;\"><!ENTITY g \"&f;&f;&f;&f;&f;"
        "&f;&f;&f;&f;&f;\"><!ENTITY h \"&g;&g;&g;&g;&g;&g;&g;&g;&g;&g;\">]>\n")


def _other(kind: str, root: Path) -> None:
    """A third pom OTHER/pom.xml that names example-batch but that `parse_poms` skips, one per skip kind."""
    named = f"<project><modelVersion>4.0.0</modelVersion><artifactId>example-other</artifactId>{REF}"
    target = root / "OTHER/pom.xml"
    target.parent.mkdir(parents=True, exist_ok=True)
    if kind == "not-well-formed":
        target.write_text(named + "<broken></project>\n", encoding="utf-8")
    elif kind == "entity-bomb":
        target.write_text(BOMB + named + "<description>&h;</description></project>\n", encoding="utf-8")
    elif kind == "not-a-project":
        target.write_text(f"<settings>{REF}</settings>\n", encoding="utf-8")
    elif kind == "no-artifact-id":
        target.write_text(f"<project><modelVersion>4.0.0</modelVersion>{REF}</project>\n", encoding="utf-8")
    elif kind == "broken-link":
        os.symlink(root / "OUTSIDE/missing.xml", target)
    elif kind == "unreadable":
        target.write_text(named + "</project>\n", encoding="utf-8")
        target.chmod(0)


@pytest.mark.parametrize("kind", ["not-well-formed", "entity-bomb", "not-a-project", "no-artifact-id", "broken-link",
                                  pytest.param("unreadable", marks=pytest.mark.skipif(
                                      hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads every file"))])
def test_z1_a_pom_the_parser_skipped_leaves_nothing_out(tmp_path, kind):
    """v2.1z-eo P2-R3: Z1 counts a skipped pom that is in the run; here DEV names OTHER as its in-tree parent."""
    from sbmig.analyze.pom_parser import parse_poms
    ws = tree_a(tmp_path, dev=DEV_POM.replace(
        "  <groupId>com.example</groupId>\n  <artifactId>example-web</artifactId>",
        "  <parent><groupId>com.example</groupId><artifactId>example-other</artifactId><version>1.0.0</version>"
        "<relativePath>../OTHER/pom.xml</relativePath></parent>\n"
        "  <groupId>com.example</groupId>\n  <artifactId>example-web</artifactId>", 1))
    _other(kind, tmp_path)
    try:
        poms, warnings = parse_poms(ws)
        assert "OTHER/pom.xml" not in [p.path for p in poms] and po.parser_skipped(warnings), warnings
        _today(ws)
    finally:
        if kind == "unreadable":
            (tmp_path / "OTHER/pom.xml").chmod(0o644)


def test_z1_a_stray_copy_is_not_a_skip(tmp_path):
    """`pom ignored (stray copy)` is not doubt: tree (a) with an IDE copy of DEV under DEV/bin is still left out."""
    from sbmig.analyze.pom_parser import parse_poms
    ws = tree_a(tmp_path, **{"DEV/bin/pom.xml": DEV_POM})
    _poms, warnings = parse_poms(ws)
    assert any(w.startswith("pom ignored (stray copy)") for w in warnings) and not po.parser_skipped(warnings)
    assert pom_only_left_out(ws) == ["APP/BATCH/pom.xml"]


@pytest.mark.parametrize("aid", ["${batch.name}", "example-${suffix}"])
def test_z2_an_artifact_id_that_is_an_expression_is_not_pom_only(tmp_path, aid):
    batch = batch_pom("  <properties><batch.name>example-batch</batch.name><suffix>batch</suffix></properties>\n",
                      aid=aid)
    dev = DEV_POM.replace("  <build>", f"  {REF}\n  <build>", 1)       # DEV depends on example-batch in a profile
    _today(tree_a(tmp_path, batch=batch, dev=dev))
    _today(tree_a(tmp_path / "alone", batch=batch))                 # also when nothing names it
    from sbmig.analyze.pom_parser import parse_poms
    ws = PathView(tmp_path / "alone")
    poms, _ = parse_poms(ws)
    top = next(p for p in poms if p.path == "APP/BATCH/pom.xml")
    assert po.is_pom_only(ws, top, poms) is False
    assert po.is_pom_only(ws, top.model_copy(update={"artifact_id": " "}), poms) is False


def test_z3_the_byproduct_names_are_read_once_per_question(tmp_path, monkeypatch):
    from sbmig.analyze.pom_parser import parse_poms
    files = {f"B{i}/pom.xml": batch_pom(aid=f"example-b{i}") for i in range(30)}  # 30 candidates, all pom-only
    ws = tree_a(tmp_path, **files)
    counts = {"markers": 0, "maven": 0}
    real_markers, real_maven = po.empty_folder_markers, po._maven_excluded
    monkeypatch.setattr(po, "empty_folder_markers",
                        lambda path=None: counts.__setitem__("markers", counts["markers"] + 1) or real_markers(path))
    monkeypatch.setattr(po, "_maven_excluded",
                        lambda: counts.__setitem__("maven", counts["maven"] + 1) or real_maven())
    poms, _ = parse_poms(ws)
    left = po.pom_only_tops(ws, poms, poms)
    assert len(left) == 31                                       # APP/BATCH and the 30 B<i>: every one was asked
    assert counts == {"markers": 1, "maven": 1}
    counts.update(markers=0, maven=0)
    pom_only_left_out(ws)                                        # one question through the aggregator: one read
    assert counts == {"markers": 1, "maven": 1}


def test_a_dotdot_property_in_the_parent_is_a_doubt_for_rule_1_only(tmp_path):
    """v2.1z-fm: the default question keeps its doubt; `paths=False` (the join through a parent) does not share it."""
    from sbmig.analyze.pom_parser import parse_poms
    head = '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
    for rel, text in {
            "APP/pom.xml": f"{head}<groupId>g</groupId><artifactId>app</artifactId><version>1</version>"
                           "<packaging>pom</packaging><properties><D>../../DEV</D></properties>"
                           "<modules><module>WEB</module></modules></project>",
            **{f"APP/{m}/pom.xml": f"{head}<parent><groupId>g</groupId><artifactId>app</artifactId><version>1</version>"
                                   f"</parent><artifactId>{m.lower()}</artifactId></project>" for m in ("WEB", "BATCH")}}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    ws = PathView(tmp_path)
    poms, _ = parse_poms(ws)
    tops = [p for p in poms if p.path in ("APP/pom.xml", "APP/BATCH/pom.xml")]
    assert po.pom_only_tops(ws, poms, tops) == []
    assert po.pom_only_tops(ws, poms, tops, paths=False) == ["APP/BATCH/pom.xml"]
