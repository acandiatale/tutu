"""What the source web.xml declared and the generated project does not have (`sbmig.fwconvert.webxml_left`,
docs/INTERFACES.md "v2.1z-dm"): one row per declaration, names only, never a value; an unreadable file is said so; the
rows are capped with filters, servlets and listeners kept first."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sbmig.analyze.webxml import parse_web_xml
from sbmig.core.workspace import Workspace
from sbmig.fwconvert import webxml_left as wl

MARKER = "SECRET-MARKER-7f3a"
WEB_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<web-app xmlns="https://jakarta.ee/xml/ns/jakartaee" version="5.0">
  <display-name>shop</display-name>
  <context-param>
    <param-name>dbPassword</param-name>
    <param-value>{MARKER}-context</param-value>
  </context-param>
  <context-param>
    <param-name>contextConfigLocation</param-name>
    <param-value>classpath:root-context.xml</param-value>
  </context-param>
  <filter>
    <filter-name>encoding</filter-name>
    <filter-class>org.springframework.web.filter.CharacterEncodingFilter</filter-class>
  </filter>
  <filter>
    <filter-name>loginCheck</filter-name>
    <filter-class>com.example.shop.web.LoginCheckFilter</filter-class>
    <init-param>
      <param-name>apiKey</param-name>
      <param-value>{MARKER}-init</param-value>
    </init-param>
    <init-param>
      <param-name>excludes</param-name>
      <param-value>/login</param-value>
    </init-param>
  </filter>
  <filter>
    <filter-name>unmapped</filter-name>
    <filter-class>com.example.shop.web.UnusedFilter</filter-class>
  </filter>
  <filter-mapping>
    <filter-name>loginCheck</filter-name>
    <url-pattern>/secure/*</url-pattern>
    <servlet-name>report</servlet-name>
  </filter-mapping>
  <filter-mapping>
    <filter-name>encoding</filter-name>
    <url-pattern>/*</url-pattern>
  </filter-mapping>
  <listener>
    <listener-class>org.springframework.web.context.ContextLoaderListener</listener-class>
  </listener>
  <listener>
    <listener-class>com.example.shop.web.StartupListener</listener-class>
  </listener>
  <servlet>
    <servlet-name>dispatcher</servlet-name>
    <servlet-class>org.springframework.web.servlet.DispatcherServlet</servlet-class>
    <init-param>
      <param-name>contextConfigLocation</param-name>
      <param-value>/WEB-INF/dispatcher.xml</param-value>
    </init-param>
  </servlet>
  <servlet>
    <servlet-name>report</servlet-name>
    <servlet-class>com.example.shop.web.ReportServlet$Inner</servlet-class>
  </servlet>
  <servlet>
    <servlet-name>own</servlet-name>
    <servlet-class>com.example.shop.web.DispatcherServlet</servlet-class>
  </servlet>
  <servlet-mapping>
    <servlet-name>dispatcher</servlet-name>
    <url-pattern>*.do</url-pattern>
  </servlet-mapping>
  <servlet-mapping>
    <servlet-name>report</servlet-name>
    <url-pattern>/report/*</url-pattern>
  </servlet-mapping>
  <session-config><session-timeout>30</session-timeout></session-config>
  <welcome-file-list><welcome-file>index.jsp</welcome-file></welcome-file-list>
  <error-page><error-code>404</error-code><location>/WEB-INF/error/404.jsp</location></error-page>
  <error-page><exception-type>java.lang.Throwable</exception-type><location>/error.jsp</location></error-page>
  <mime-mapping><extension>xlsx</extension><mime-type>application/vnd.ms-excel</mime-type></mime-mapping>
  <resource-ref><res-ref-name>jdbc/shop</res-ref-name></resource-ref>
  <security-constraint><web-resource-collection><url-pattern>/admin/*</url-pattern></web-resource-collection>
  </security-constraint>
  <login-config><auth-method>FORM</auth-method></login-config>
</web-app>
"""


def _ws(tmp_path: Path, files: dict[str, str]) -> Workspace:
    src = tmp_path / "src" / "shop"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return Workspace.from_input(src, tmp_path / "out", run_id="t-webxml")


def _by(rows, kind):
    return [r for r in rows if r["kind"] == kind]


def test_every_kind_of_declaration_is_a_row_with_names_only():
    index = wl.source_index(["src/main/java/com/example/shop/web/LoginCheckFilter.java",
                             "src/main/java/com/example/shop/web/ReportServlet.java",
                             "bin/src/com/example/shop/web/LoginCheckFilter.java"])
    rows = wl.rows_of(parse_web_xml(WEB_XML, "WebContent/WEB-INF/web.xml"), "WebContent/WEB-INF/web.xml", index)
    assert all(set(r) == set(wl.FIELDS) and all(isinstance(v, str) for v in r.values()) for r in rows)
    assert MARKER not in json.dumps(rows)
    # 필터는 체인 순서(첫 filter-mapping 순서), 매핑이 없는 필터는 맨 뒤
    f = _by(rows, "filter")
    assert [x["name"] for x in f] == ["loginCheck", "encoding", "unmapped"]
    assert f[0]["cls"] == "com.example.shop.web.LoginCheckFilter"
    assert f[0]["mapping"] == "/secure/*, servlet: report"
    assert f[0]["params"] == "apiKey, excludes"
    assert f[0]["source"] == "src/main/java/com/example/shop/web/LoginCheckFilter.java"
    assert f[1]["source"] == "" and f[1]["note"] == ""          # Spring's own filter: no table, no note
    s = {x["name"]: x for x in _by(rows, "servlet")}
    assert s["dispatcher"]["note"] == wl.NOTE_BOOT_OWN and s["dispatcher"]["params"] == "contextConfigLocation"
    assert s["dispatcher"]["mapping"] == "*.do"
    assert s["report"]["source"] == "src/main/java/com/example/shop/web/ReportServlet.java"   # nested class
    assert s["own"]["note"] == ""                                # same simple name, not Spring's class
    li = _by(rows, "listener")
    assert [x["cls"] for x in li] == ["org.springframework.web.context.ContextLoaderListener",
                                      "com.example.shop.web.StartupListener"]
    assert li[0]["note"] == wl.NOTE_BOOT_OWN and li[1]["note"] == ""
    assert [(x["name"], x["mapping"]) for x in _by(rows, "error-page")] == [
        ("404", "/WEB-INF/error/404.jsp"), ("java.lang.Throwable", "/error.jsp")]
    assert [x["name"] for x in _by(rows, "session-timeout")] == ["30"]
    assert [x["name"] for x in _by(rows, "welcome-file")] == ["index.jsp"]
    assert [x["name"] for x in _by(rows, "context-param")] == ["dbPassword", "contextConfigLocation"]
    assert [(x["name"], x["note"]) for x in _by(rows, "security")] == [("1", "login-config FORM")]
    assert [x["name"] for x in _by(rows, "resource-ref")] == ["jdbc/shop"]
    assert [(x["name"], x["mapping"]) for x in _by(rows, "mime-mapping")] == [("xlsx", "application/vnd.ms-excel")]
    assert not _by(rows, "unreadable")
    assert {r["file"] for r in rows} == {"WebContent/WEB-INF/web.xml"}


def test_a_display_name_only_descriptor_declares_nothing():
    text = '<web-app version="3.1"><display-name>shop-app</display-name></web-app>'
    assert wl.rows_of(parse_web_xml(text, "w"), "w") == []
    assert wl.rows_of(parse_web_xml("", "w"), "w") == []


@pytest.mark.parametrize("text", ["<beans/>", "not xml at all", "<<<"])
def test_a_file_without_a_readable_web_app_is_one_unreadable_row(text):
    rows = wl.rows_of(parse_web_xml(text, "w"), "w")
    assert rows == [{**{k: "" for k in wl.FIELDS}, "kind": "unreadable", "file": "w", "note": wl.NOTE_NO_ROOT}]


def test_a_leniently_read_file_keeps_its_rows_and_says_they_may_be_incomplete():
    text = ("<web-app><filter><filter-name>a</filter-name><filter-class>com.example.A</filter-class></filter>"
            "<listener><listener-class>com.example.L</listener-class></listener><broken></web-app>")
    rows = wl.rows_of(parse_web_xml(text, "w"), "w")
    assert [r["kind"] for r in rows][-1] == "unreadable" and rows[-1]["note"] == wl.NOTE_LENIENT
    assert "filter" in [r["kind"] for r in rows]


def test_collect_reads_the_as_is_tree_and_leaves_stray_copies_and_build_output_out(tmp_path):
    ws = _ws(tmp_path, {
        "pom.xml": "<project/>",
        "WebContent/WEB-INF/web.xml": WEB_XML,
        "src/main/java/com/example/shop/web/LoginCheckFilter.java": "package com.example.shop.web; class X {}",
        "admin/src/main/webapp/WEB-INF/web.xml": "<web-app><listener><listener-class>com.example.A</listener-class>"
                                                 "</listener></web-app>",
        "bin/WebContent/WEB-INF/web.xml": WEB_XML,
        "target/shop/WEB-INF/web.xml": WEB_XML,
        # a web.xml outside WEB-INF is read only when its root is web-app (test_webxml_left_outside.py)
        "docs/web.xml": "<?xml version='1.0'?>\n<faces-config/>\n",
    })
    left = wl.collect(ws, skip_dirs=["bin"])
    assert left.files == ["WebContent/WEB-INF/web.xml", "admin/src/main/webapp/WEB-INF/web.xml"]
    assert left.total == len(left.rows) == 18
    assert left.counts["filter"] == 3 and left.counts["listener"] == 3 and left.counts["servlet"] == 3
    # 두 번째 파일의 리스너도 리스너 묶음 안에 파일 순서대로 온다
    li = _by(left.rows, "listener")
    assert li[-1]["file"] == "admin/src/main/webapp/WEB-INF/web.xml"
    kinds = [r["kind"] for r in left.rows]
    assert kinds == sorted(kinds, key=wl.KINDS.index)
    assert _by(left.rows, "filter")[0]["source"] == "src/main/java/com/example/shop/web/LoginCheckFilter.java"
    assert MARKER not in json.dumps(left.rows)


def test_a_file_too_large_and_an_unreadable_file_are_said_so(tmp_path):
    ws = _ws(tmp_path, {"a/WEB-INF/web.xml": WEB_XML, "b/WEB-INF/web.xml": "<web-app/>"})
    left = wl.collect(ws, max_bytes=100)
    assert [(r["kind"], r["file"], r["note"]) for r in left.rows] == [
        ("unreadable", "a/WEB-INF/web.xml", wl.NOTE_TOO_LARGE)]
    (ws.root / "b/WEB-INF/web.xml").chmod(0)
    try:
        left = wl.collect(ws)
    finally:
        (ws.root / "b/WEB-INF/web.xml").chmod(0o644)
    assert ("unreadable", "b/WEB-INF/web.xml", wl.NOTE_NOT_READ) in [(r["kind"], r["file"], r["note"])
                                                                     for r in left.rows]


def test_a_search_that_fails_is_unknown_not_nothing(tmp_path, monkeypatch):
    import sbmig.analyze.source_scanner as sc

    def boom(ws):
        raise OSError("listing failed")
    monkeypatch.setattr(sc, "web_xml_paths", boom)
    left = wl.collect(_ws(tmp_path, {"pom.xml": "<project/>"}))
    assert left.total == 1 and left.rows[0]["kind"] == "unreadable" and left.rows[0]["note"] == wl.NOTE_SEARCH_FAILED


def test_no_descriptor_is_nothing(tmp_path):
    left = wl.collect(_ws(tmp_path, {"pom.xml": "<project/>"}))
    assert left.rows == [] and left.total == 0 and left.files == [] and left.counts == {}


def _filters(n: int, mappings_each: int = 1) -> str:
    decl = "".join(f"<filter><filter-name>f{i}</filter-name><filter-class>com.example.F{i}</filter-class></filter>"
                   for i in range(n))
    maps = "".join(f"<filter-mapping><filter-name>f{i}</filter-name><url-pattern>/p{i}/{k}/*</url-pattern>"
                   "</filter-mapping>" for i in range(n) for k in range(mappings_each))
    return f"<web-app>{decl}{maps}</web-app>"


def test_three_hundred_filters_are_capped_with_the_total_kept(tmp_path):
    ws = _ws(tmp_path, {"WEB-INF/web.xml": _filters(300)})
    left = wl.collect(ws)
    assert left.total == 300 and len(left.rows) == wl.ROWS_CAP and left.counts == {"filter": 300}
    assert [r["name"] for r in left.rows] == [f"f{i}" for i in range(wl.ROWS_CAP)]     # chain order kept


def test_three_hundred_mappings_of_one_filter_are_one_row_with_a_capped_list():
    rows = wl.rows_of(parse_web_xml(_filters(1, 300), "w"), "w")
    assert len(rows) == 1
    assert rows[0]["mapping"].endswith(f" (+{300 - wl.LIST_CAP})")
    assert rows[0]["mapping"].count("/p0/") == wl.LIST_CAP


def test_the_cap_cuts_the_other_kinds_before_filters_servlets_and_listeners():
    rows = ([wl._row("context-param", "w", name=f"c{i}") for i in range(250)]
            + [wl._row("filter", "w", name=f"f{i}") for i in range(120)]
            + [wl._row("unreadable", "x", note=wl.NOTE_NOT_READ)])
    rows = wl.ordered(rows, ["w", "x"])
    kept = wl.capped(rows)
    assert len(kept) == wl.ROWS_CAP
    assert len(_by(kept, "filter")) == 120 and len(_by(kept, "unreadable")) == 1
    assert len(_by(kept, "context-param")) == wl.ROWS_CAP - 121
    assert [r["kind"] for r in kept][:120] == ["filter"] * 120


def test_spring_classes_are_matched_by_full_name_only():
    assert wl._note("org.springframework.web.servlet.DispatcherServlet") == wl.NOTE_BOOT_OWN
    assert wl._note("org.springframework.web.context.ContextLoaderListener") == wl.NOTE_BOOT_OWN
    for other in ("DispatcherServlet", "com.example.DispatcherServlet",
                  "org.springframework.web.filter.CharacterEncodingFilter",
                  "org.springframework.web.context.request.RequestContextListener"):
        assert wl._note(other) == "", other
