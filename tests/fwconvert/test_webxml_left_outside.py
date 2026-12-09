"""`webxml_left.collect` reads a `web.xml` that lies outside `WEB-INF` when its root element is `web-app`
(docs/INTERFACES.md "v2.1z-dq", part 3): its rows are like any other file's, the same declaration in two files is
two rows, build output and test sources stay out, an unreadable one is an `unreadable` row."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from sbmig.core.workspace import Workspace
from sbmig.fwconvert import webxml_left as wl

WEB = """<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="http://java.sun.com/xml/ns/javaee" version="3.0">
  <filter><filter-name>audit</filter-name><filter-class>com.example.billing.web.AuditFilter</filter-class></filter>
  <filter-mapping><filter-name>audit</filter-name><url-pattern>*.do</url-pattern></filter-mapping>
  <context-param><param-name>contextConfigLocation</param-name><param-value>classpath:app.xml</param-value></context-param>
</web-app>
"""


def _ws(tmp_path: Path, files: dict[str, str]) -> Workspace:
    src = tmp_path / "src" / "shop"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return Workspace.from_input(src, tmp_path / "out", run_id="t-webxml-out")


def test_a_web_xml_outside_web_inf_gives_rows_with_its_path(tmp_path):
    ws = _ws(tmp_path, {"DEV/config/web/web.xml": WEB, "APP/pom.xml": "<project/>"})
    got = wl.collect(ws)
    assert got.files == ["DEV/config/web/web.xml"]
    assert {(r["kind"], r["name"], r["file"]) for r in got.rows} == {
        ("filter", "audit", "DEV/config/web/web.xml"), ("context-param", "contextConfigLocation", "DEV/config/web/web.xml")}


def test_a_loose_web_xml_beside_a_regular_one_is_not_read(tmp_path, monkeypatch):
    from sbmig.fwconvert import ctxcarry
    ws = _ws(tmp_path, {"DEV/config/web/web.xml": WEB, "APP/WEB/src/main/webapp/WEB-INF/web.xml": WEB})
    reads: list[str] = []
    real = ctxcarry._read_capped
    monkeypatch.setattr(ctxcarry, "_read_capped", lambda p, n, head=False: reads.append(str(p)) or real(p, n, head))
    got = wl.collect(ws)
    assert got.files == ["APP/WEB/src/main/webapp/WEB-INF/web.xml"]
    assert {r["file"] for r in got.rows} == {"APP/WEB/src/main/webapp/WEB-INF/web.xml"}
    # no loose file was even sniffed
    assert reads == []


def test_two_loose_files_without_a_regular_one_are_two_files_with_their_own_rows(tmp_path):
    ws = _ws(tmp_path, {"DEV/config/web.xml": WEB, "DEV/config2/web.xml": WEB})
    got = wl.collect(ws)
    assert got.files == ["DEV/config/web.xml", "DEV/config2/web.xml"]
    assert [r["file"] for r in got.rows if r["kind"] == "filter"] == got.files


def test_a_loose_file_in_a_backup_folder_loses_to_another_loose_file(tmp_path):
    ws = _ws(tmp_path, {"DEV/config/web.xml": WEB, "DEV/backup/config/web.xml": WEB})
    got = wl.collect(ws)
    assert got.files == ["DEV/config/web.xml"]
    assert {r["file"] for r in got.rows} == {"DEV/config/web.xml"}


def test_other_roots_build_output_and_test_sources_are_not_read(tmp_path):
    ws = _ws(tmp_path, {"DEV/config/web.xml": "<?xml version='1.0'?>\n<project/>\n",
                        "APP/WEB/pom.xml": "<project/>",
                        "APP/WEB/target/conf/web.xml": WEB,
                        "APP/WEB/src/test/resources/web.xml": WEB})
    got = wl.collect(ws)
    assert got.files == [] and got.rows == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_an_unreadable_web_xml_outside_web_inf_is_an_unreadable_row(tmp_path):
    ws = _ws(tmp_path, {"DEV/config/web/web.xml": WEB})
    p = ws.abs("DEV/config/web/web.xml")
    p.chmod(0)
    try:
        got = wl.collect(ws)
    finally:
        p.chmod(0o644)
    assert got.rows == [wl._row("unreadable", "DEV/config/web/web.xml", note=wl.NOTE_NOT_READ)]


def test_the_number_of_files_outside_web_inf_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(wl, "MAX_LOOSE", 2)
    ws = _ws(tmp_path, {f"DEV/c{i}/web.xml": WEB for i in range(4)})
    got = wl.collect(ws)
    assert got.files == ["DEV/c0/web.xml", "DEV/c1/web.xml"]


def test_the_heads_read_for_web_xml_outside_web_inf_are_bounded(tmp_path, monkeypatch):
    from sbmig.fwconvert import ctxcarry
    ws = _ws(tmp_path, {f"DEV/c{i:04d}/web.xml": "<?xml version='1.0'?>\n<project/>\n"
                        for i in range(wl.MAX_LOOSE_SNIFFED + 50)})
    reads: list[str] = []
    real = ctxcarry._read_capped

    def counted(path, limit, head=False):
        reads.append(str(path))
        return real(path, limit, head)

    monkeypatch.setattr(ctxcarry, "_read_capped", counted)
    got = wl.collect(ws)
    assert got.files == [] and got.rows == []
    assert len(reads) == wl.MAX_LOOSE_SNIFFED


STUB = ('<?xml version="1.0"?>\n<web-app><display-name>billing</display-name>'
        "<welcome-file-list><welcome-file>index.html</welcome-file></welcome-file-list></web-app>\n")


def test_beside_a_stub_the_loose_file_is_read_and_the_stub_gives_its_rows_as_before(tmp_path):
    ws = _ws(tmp_path, {"DEV/config/web/web.xml": WEB, "APP/WEB/src/main/webapp/WEB-INF/web.xml": STUB})
    got = wl.collect(ws)
    assert got.files == ["APP/WEB/src/main/webapp/WEB-INF/web.xml", "DEV/config/web/web.xml"]
    assert [(r["kind"], r["name"], r["file"]) for r in got.rows] == [
        ("filter", "audit", "DEV/config/web/web.xml"),
        ("welcome-file", "index.html", "APP/WEB/src/main/webapp/WEB-INF/web.xml"),
        ("context-param", "contextConfigLocation", "DEV/config/web/web.xml")]


def test_the_fixture_company_outside_sources(tmp_path):
    import shutil
    src = tmp_path / "src" / "shop"
    shutil.copytree(Path(__file__).resolve().parents[2] / "fixtures/projects/company-outside-sources", src)
    got = wl.collect(Workspace.from_input(src, tmp_path / "out", run_id="t-cos"))
    assert "DEV/config/web/web.xml" in got.files
    loose = {(r["kind"], r["name"]) for r in got.rows if r["file"] == "DEV/config/web/web.xml"}
    assert loose == {("filter", "auditFilter"), ("servlet", "billing"), ("listener", ""), ("welcome-file", "index.jsp"),
                     ("context-param", "contextConfigLocation")}
