"""The forced conversion of fixtures/projects/fw-convert-outside, no Maven (docs/INTERFACES.md "v2.1z-dq"): sources
compiled from DEV/src by a compiler execution, a backup copy outside it, pages under DEV/public_html, settings under
DEV/config; what a reader of the result depends on, across the pipeline, the class carry and the context carry."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from sbmig.fwconvert.model import ConvertOptions
from sbmig.fwconvert.pipeline import convert_project, recarry
from sbmig.fwconvert.rules import load_rules
from sbmig.fwconvert.skeleton import MYBATIS_STARTER

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "fixtures/projects/fw-convert-outside"
RULES = load_rules("Example", {"naming": {"package_root": "com.example.roster", "domains": [], "default_domain": ""}})
BOOT = "rosterApp-boot"
STATIC = f"{BOOT}/src/main/webapp/WEB-INF/static/rosterApp"
PASSWORD = "roster-example-only"
FRAMEWORK_USERS = {"com.example.roster.support.BadgePrinter": "com.example.fw.core.FwStrings",
                   "com.example.roster.support.HealthProbe": "com.example.fw.core.FwResult"}


def _options(tmp_path: Path) -> ConvertOptions:
    return ConvertOptions(source_name="roster-app", override="rosterApp", group_id="com.example.roster",
                          boot_version="4.1.0", versions={MYBATIS_STARTER: "4.1.0"},
                          jdbc_drivers={"h2": "com.h2database:h2"}, carry_own=True, force=True,
                          framework_match=lambda g, a: a == "example-fw-core", local_repo=str(tmp_path / "no-repo"))


@pytest.fixture
def converted(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIXTURE, src)
    out = tmp_path / "out"
    res = convert_project(src, out, RULES, _options(tmp_path))
    return src, out, res


def _files(out: Path) -> set[str]:
    return {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}


def test_converted_and_forced(converted):
    _src, _out, res = converted
    assert res.converted and res.forced and res.errors == []


def test_every_source_of_dev_src_is_written_or_has_a_row(converted):
    src, out, res = converted
    written = _files(out)
    rows = {r.file: r for r in res.own.rows if r.kind == "class"}
    for p in sorted((src / "DEV/src").rglob("*.java")):
        rel = p.relative_to(src).as_posix()
        dest = f"{BOOT}/src/main/java/" + p.relative_to(src / "DEV/src").as_posix()
        assert dest in written or rel in rows, rel
    for name, ref in FRAMEWORK_USERS.items():
        row = res.own.left[name]
        assert (row.why, row.ref) == ("uses-framework", ref)
    assert not any("DEV/src" in s for s in res.skipped)


def test_the_backup_copy_is_not_read(converted):
    src, out, res = converted
    # the WAR module compiles DEV/src: nothing outside the declared folders is looked at
    assert not any("DEV/backup" in r.file for r in res.own.rows)
    carried = (out / BOOT / "src/main/java/com/example/roster/util/NameUtil.java").read_bytes()
    assert carried == (src / "DEV/src/com/example/roster/util/NameUtil.java").read_bytes()
    assert b"OLD-BACKUP" not in carried
    assert not any("DEV/backup" in s for s in res.skipped)


def test_pages_keep_their_web_path_under_the_static_folder(converted):
    _src, out, res = converted
    written = _files(out)
    # the copy rule drops WEB-INF/jsp after a web root, as for a WebContent tree
    assert {f"{STATIC}/member/member-list.jsp", f"{STATIC}/team/team-list.jsp", f"{STATIC}/index.jsp",
            f"{STATIC}/css/roster.css", f"{STATIC}/js/roster.js"} <= written
    assert f"{STATIC}/member-list.jsp" not in written and f"{STATIC}/roster.css" not in written
    assert not any(s.startswith("DEV/public_html") for s in res.skipped)


def test_settings_taken_by_their_path_are_named_and_imported(converted):
    _src, out, res = converted
    taken = [s for s in res.skipped if " taken for " in s]
    assert taken == [
        "DEV/config/applicationContext.xml: taken for classpath:applicationContext.xml by its path; no classpath or "
        "web folder of the tree holds it",
        "DEV/config/connection/db.properties: taken for classpath:connection/db.properties by its path; no classpath "
        "or web folder of the tree holds it",
        "DEV/config/roster.properties: taken for classpath:roster.properties by its path; no classpath or web folder "
        "of the tree holds it"]
    app = (out / BOOT / "src/main/java/com/example/roster/rosterApp/RosterAppApplication.java").read_text()
    assert '@ImportResource({"classpath:applicationContext.xml"})' in app
    assert (out / BOOT / "src/main/resources/applicationContext.xml").is_file()


def test_the_result_fields_hold_no_password(converted):
    _src, _out, res = converted
    fields = [res.errors, res.skipped, res.unexposed, [(q.component, q.reason, q.excerpt) for q in res.queue],
              [r.as_dict() for r in res.own.rows], [r.as_dict() for r in res.context.rows]]
    assert PASSWORD not in repr(fields)


def test_only_a_byte_copy_of_the_projects_own_file_holds_the_password(converted):
    src, out, _res = converted
    holders = {rel for rel in _files(out) if PASSWORD.encode() in (out / rel).read_bytes()}
    carried = f"{BOOT}/src/main/resources/connection/db.properties"
    assert holders == {carried}
    assert (out / carried).read_bytes() == (src / "DEV/config/connection/db.properties").read_bytes()
    for rel in (f"{BOOT}/src/main/resources/application.yml", f"{BOOT}/src/main/resources/applicationContext.xml"):
        assert PASSWORD.encode() not in (out / rel).read_bytes(), rel


def test_the_hand_over_says_the_carried_files_keep_their_values(converted):
    _src, _out, res = converted
    items = [q for q in res.queue if q.reason.startswith("[DATASOURCE_PASSWORD]")]
    assert len(items) == 1
    reason = items[0].reason
    assert "the carried bean and properties files keep their values as written" in reason
    assert "DEV/config/connection/db.properties" in reason and PASSWORD not in reason
    assert PASSWORD not in (items[0].excerpt or "")


def test_recarry_agrees_with_the_first_pass(converted, tmp_path):
    src, out, res = converted
    rec = recarry(src, RULES, _options(tmp_path), scratch=tmp_path / "scratch")
    assert rec.errors == [] and rec.result.forced
    assert rec.result.skipped == [s for s in res.skipped if s in rec.result.skipped]
    assert [s for s in res.skipped if " taken for " in s or "Java source(s)" in s] == \
        [s for s in rec.result.skipped if " taken for " in s or "Java source(s)" in s]
    assert [r.as_dict() for r in rec.result.own.rows] == [r.as_dict() for r in res.own.rows]
    assert [r.as_dict() for r in rec.result.context.rows] == [r.as_dict() for r in res.context.rows]
    assert rec.result.own.carried == res.own.carried
    for f in rec.skeleton:
        assert (out / f.path).read_text(encoding="utf-8") == f.text, f.path


# ---- WAR 모듈이 아무것도 컴파일하지 않는 경우 ----------------------------------------------------


@pytest.fixture
def hollow(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIXTURE, src)
    pom = src / "APP/WEB/pom.xml"
    text = pom.read_text(encoding="utf-8")
    hollowed = re.sub(r"\s*<execution>\s*<id>compile-dev</id>.*?</execution>", "", text, flags=re.S)
    assert hollowed != text and "compile-dev" not in hollowed
    pom.write_text(hollowed, encoding="utf-8")
    out = tmp_path / "out"
    return src, out, convert_project(src, out, RULES, _options(tmp_path))


def test_a_hollow_war_gets_dev_src_inferred(hollow):
    src, out, res = hollow
    assert res.converted and res.forced and res.errors == []
    java = sorted((src / "DEV/src").rglob("*.java"))
    rows = {r.file for r in res.own.rows if r.kind == "class"}
    for p in java:
        rel = p.relative_to(src).as_posix()
        assert (out / BOOT / "src/main/java" / p.relative_to(src / "DEV/src")).is_file() or rel in rows, rel
    taken = len(res.own.carried) + sum(1 for n in FRAMEWORK_USERS if n in res.own.left)
    assert taken == len(java)
    lines = [s for s in res.skipped if "Java source(s)" in s]
    assert lines == [f"DEV/src: {len(java)} Java source(s) outside the Maven source folders were treated as the "
                     "project's sources"]
    dup = [r for r in res.own.rows if r.why == "duplicate"]
    assert [(r.file, r.ref) for r in dup] == [("DEV/backup/src/com/example/roster/util/NameUtil.java",
                                               "DEV/src/com/example/roster/util/NameUtil.java")]
    carried = (out / BOOT / "src/main/java/com/example/roster/util/NameUtil.java").read_bytes()
    assert carried == (src / "DEV/src/com/example/roster/util/NameUtil.java").read_bytes()


def test_a_hollow_war_recarries_the_same(hollow, tmp_path):
    src, out, res = hollow
    rec = recarry(src, RULES, _options(tmp_path), scratch=tmp_path / "scratch")
    assert rec.errors == [] and rec.result.forced
    assert [s for s in rec.result.skipped if "Java source(s)" in s] == [s for s in res.skipped if "Java source(s)" in s]
    assert [r.as_dict() for r in rec.result.own.rows] == [r.as_dict() for r in res.own.rows]
    assert rec.result.own.carried == res.own.carried


# ---- 더 큰 백업 폴더 ---------------------------------------------------------------------


def _with_copy(hollow_src: Path, folder: str) -> None:
    old = hollow_src / folder
    shutil.copytree(hollow_src / "DEV/src", old)
    for f in old.rglob("NameUtil.java"):
        f.write_text(f.read_text(encoding="utf-8").replace("{", "{ /* OLD-COPY */", 1), encoding="utf-8")
    for i in range(5):
        p = old / f"com/example/roster/util/Extra{i}.java"
        p.write_text(f"package com.example.roster.util;\npublic class Extra{i} {{}}\n", encoding="utf-8")


@pytest.mark.parametrize("folder, overlay", [("DEV/old_src", None), ("DEV/legacy_src", ["legacy"])])
def test_a_bigger_backup_folder_does_not_win(hollow, tmp_path, folder, overlay):
    src, _out, _res = hollow
    _with_copy(src, folder)
    rules = RULES if overlay is None else load_rules(
        "Example", {"naming": {"package_root": "com.example.roster", "domains": [], "default_domain": ""},
                    "files": {"backup_words": overlay}})
    out = tmp_path / "out-copy"
    res = convert_project(src, out, rules, _options(tmp_path))
    carried = (out / BOOT / "src/main/java/com/example/roster/util/NameUtil.java").read_bytes()
    assert carried == (src / "DEV/src/com/example/roster/util/NameUtil.java").read_bytes()
    dup = {r.file for r in res.own.rows if r.why == "duplicate"}
    assert f"{folder}/com/example/roster/util/NameUtil.java" in dup
    assert not any(f.startswith("DEV/src/") for f in dup)
    lines = [s for s in res.skipped if "Java source(s)" in s]
    assert lines[0].startswith("DEV/src: ") and lines[-1].startswith(f"{folder}: 5 Java source(s)")
    rec = recarry(src, rules, _options(tmp_path), scratch=tmp_path / "scratch-copy")
    assert rec.errors == [] and rec.result.own.carried == res.own.carried
    assert [r.as_dict() for r in rec.result.own.rows] == [r.as_dict() for r in res.own.rows]
    assert [s for s in rec.result.skipped if "Java source(s)" in s] == lines


# ---- 백업 낱말이 빈 설정 옮기기까지 가는지 ----------------------------------------------------

LEGACY_WEB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="http://java.sun.com/xml/ns/javaee" version="3.0">
  <context-param><param-name>contextConfigLocation</param-name>
    <param-value>classpath:legacyContext.xml</param-value></context-param>
  <listener><listener-class>org.springframework.web.context.ContextLoaderListener</listener-class></listener>
</web-app>
"""


def test_the_runs_backup_words_reach_the_context_carry(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIXTURE, src)
    legacy = src / "DEV/config_legacy/web/web.xml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text(LEGACY_WEB_XML, encoding="utf-8")
    rules = load_rules("Example", {"naming": {"package_root": "com.example.roster", "domains": [], "default_domain": ""},
                                   "files": {"backup_words": ["legacy"]}})
    line = "DEV/config_legacy/web/web.xml: a web.xml outside WEB-INF in a backup-like folder, not read"
    res = convert_project(src, tmp_path / "out", rules, _options(tmp_path))
    assert res.converted and line in res.skipped
    assert "classpath:legacyContext.xml" not in res.context.imports
    rec = recarry(src, rules, _options(tmp_path), scratch=tmp_path / "scratch")
    assert rec.errors == [] and line in rec.result.skipped
    # without the word the folder is not backup-like and no such line is written
    plain = convert_project(src, tmp_path / "out-plain", RULES, _options(tmp_path))
    assert line not in plain.skipped
