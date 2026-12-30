"""The EAR a module wraps around its WAR: which plugin executions go when the rebuild stopped there, which copy steps
filled the EAR's work folder, and what the record says in both languages."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.core.models import LayoutNormalization, RunReport
from sbmig.loop.normalize_step import rebuild_failed_why
from sbmig.report.i18n import tr_line
from sbmig.report.markdown import normalization_lines
from sbmig.restructure import normalize as nz

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
OFF = "<execution><id>default-ear</id><phase>none</phase></execution>"
RUNS = ("<execution><id>wrap</id><phase>package</phase><goals><goal>ear</goal></goals><configuration>"
        "<earSourceDirectory>${W}/ear</earSourceDirectory><workDirectory>${W}/ear</workDirectory></configuration></execution>")
ANT = """<plugin><artifactId>maven-antrun-plugin</artifactId><executions><execution><id>prep</id><goals><goal>run</goal></goals>
  <configuration><target><property name="p" value="q"/><mkdir dir="${W}/ear"/>
    <copy todir="${W}/web"><fileset dir="${DEV}/web"/></copy>
    <copy todir="${W}/ear/META-INF"><fileset dir="${DEV}/application/"/></copy>
    <copy todir="${W}/ear/shared"><fileset dir="${DEV}/shared"/></copy>
  </target></configuration></execution></executions></plugin>"""


def _write(root: Path, executions: str, packaging: str = "", more: str = "") -> None:
    pom = root / "APP/EAR/pom.xml"
    pom.parent.mkdir(parents=True, exist_ok=True)
    pom.write_text(f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>g</groupId><artifactId>p1</artifactId>"
                   f"<version>1</version>{packaging}<properties><DEV>${{basedir}}/../DEV</DEV><W>${{basedir}}/target</W>"
                   f"</properties><build><plugins>{ANT}<plugin><artifactId>maven-ear-plugin</artifactId><version>2.8</version>"
                   f"<executions>{executions}</executions>{more}</plugin></plugins></build></project>", encoding="utf-8")


@pytest.mark.parametrize("raw,expected", [
    ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-ear-plugin:2.8:ear (wrap) on project p1: x", True),
    ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-war-plugin:2.2:war (w) on project p1: "
     "maven-ear-plugin", False),
    ("[ERROR] Failed to execute goal on project p1: Could not resolve dependencies", False)])
def test_only_a_build_that_stopped_in_the_ear_plugin_counts(raw, expected):
    assert nz.stopped_in_ear(rebuild_failed_why(f"the as-is build failed: {raw}")) is expected


def test_the_running_execution_goes_and_the_switched_off_one_stays(tmp_path):
    _write(tmp_path, OFF + RUNS)
    data, rec = nz.drop_ear(tmp_path, "APP/EAR")
    assert b"wrap" not in data and OFF.encode() in data
    assert rec["count"] == 1 and rec["gone"] == ["ear"]
    assert rec["label"] == "`maven-ear-plugin` execution `wrap` (phase package)"


@pytest.mark.parametrize("more,stays", [("", False), ("<configuration><version>5</version></configuration>", True)])
def test_a_plugin_entry_left_empty_goes(tmp_path, more, stays):
    _write(tmp_path, RUNS + RUNS.replace("wrap", "wrap2"), more=more)
    data, rec = nz.drop_ear(tmp_path, "APP/EAR")
    assert rec["count"] == 2 and (b"maven-ear-plugin" in data) is stays and b"maven-antrun-plugin" in data


def test_a_module_of_packaging_ear_and_one_without_a_running_execution_are_left(tmp_path):
    _write(tmp_path, RUNS, "<packaging>ear</packaging>")
    assert nz.drop_ear(tmp_path, "APP/EAR") is None and nz.ear_copies(tmp_path, "APP/EAR") == {}
    _write(tmp_path, OFF)
    assert nz.drop_ear(tmp_path, "APP/EAR") is None and nz.ear_copies(tmp_path, "APP/EAR") == {}


def test_the_copies_into_the_ears_folder_are_read_and_a_folder_with_moved_files_is_not_the_ears_own(tmp_path):
    _write(tmp_path, RUNS)
    got = nz.ear_copies(tmp_path, "APP/EAR", moved=["APP/DEV/shared/a.xml"])
    assert got == {"copy `APP/DEV/application` to `APP/EAR/target/ear/META-INF`": ["APP/DEV/application"]}
    assert nz.ear_copies(tmp_path / "none", "APP/EAR") == {}


def test_only_the_modules_ear_file_leaves_the_comparison():
    rows = [{"kind": "deliverable", "path": "P1.ear", "module": "APP/EAR"},
            {"kind": "deliverable", "path": "x.jar", "module": "APP/EAR"},
            {"kind": "deliverable", "path": "P2.ear", "module": "OTHER"}, {"kind": "page", "path": "a.ear", "module": "APP/EAR"}]
    listing = {"entries": rows}
    assert nz.without_ear(listing, "APP/EAR")["entries"] == rows[1:] and listing["entries"] == rows


@pytest.mark.parametrize("folders", [["APP/DEV/application"], []])
def test_one_line_and_one_bullet_tell_it_in_both_languages(folders):
    rec = LayoutNormalization(state="normalized", module="APP/EAR", artifact="P1WEB.war", pom="APP/EAR/pom.xml", removals=[
        {"kind": nz.EAR_WRAP, "label": "`maven-ear-plugin` execution `wrap` (phase package)", "count": 1, "gone": ["ear"],
         "artifact": "P1WEB.war", "folders": folders}])
    lines = [ln for ln in nz.record_lines(rec, None) if "EAR:" in ln]
    assert len(lines) == 1 and len(lines[0]) <= nz.LINE_LIMIT
    ko = tr_line("ko", lines[0])
    assert ko != lines[0] and "`P1WEB.war`" in ko and "EAR를 만들지 않습니다" in ko
    assert ("APP/DEV/application" in ko) is bool(folders) is ("own files" in lines[0])
    report = RunReport.model_construct(layout_normalization=rec)
    for lang, word in (("en", "no longer run: ear"), ("ko", "더는 실행하지 않는 작업: ear")):
        text = normalization_lines(report, lang)
        assert any("`maven-ear-plugin`" in ln for ln in text) and f"  - {word}" in text and "- " not in text
