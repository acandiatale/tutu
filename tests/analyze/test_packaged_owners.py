"""Which module packaged an entry. The as-is listing has one row per module that packages a file at a path, an entry of
a bundled library jar belongs to the module that built the jar, and the final comparison looks for a file several
modules packaged in each module's own artifact. A `web.xml` row names the configuration files it wires."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from sbmig.analyze import packaged as pk

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _pom(aid: str, packaging: str = "jar", body: str = "") -> str:
    return (f'<?xml version="1.0"?><project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example.shop</groupId>'
            f"<artifactId>{aid}</artifactId><version>1.0</version><packaging>{packaging}</packaging>{body}</project>")


def _zip(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def _write(root: Path, files: dict[str, bytes | str]) -> None:
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data, str) else data)


def _infos(root: Path) -> list[pk.ModuleInfo]:
    return pk.module_infos(root, sorted(p.relative_to(root).as_posix() for p in root.rglob("pom.xml")))


def _list(root: Path) -> dict:
    return pk.list_asis(root, _infos(root), pk.ProjectFiles.walk(root), pk.Caps())


def _index(root: Path) -> pk.ResultIndex:
    return pk.index_result(root, _infos(root), pk.Caps())


def _rows(listing: dict, path: str) -> list[tuple]:
    return sorted((e["module"], e.get("outer"), e["source"]) for e in listing["entries"] if e["path"] == path)


def _boot(classes: dict[str, str], libs: dict[str, bytes] | None = None) -> bytes:
    return _zip({**{f"BOOT-INF/classes/{k}": v for k, v in classes.items()},
                 **{f"BOOT-INF/lib/{k}": v for k, v in (libs or {}).items()}})


def _two_apps(root: Path, *, other: str = "a=1") -> None:
    _write(root, {"admin/pom.xml": _pom("admin"), "web/pom.xml": _pom("web"), "conf/app.properties": "a=1",
                  "admin/target/admin-1.0.jar": _boot({"com/example/Admin.class": "A", "app.properties": "a=1"}),
                  "web/target/web-1.0.jar": _boot({"com/example/Web.class": "W", "app.properties": other})})


# ------------------------------------------------------------------------------------------------ one row per module
def test_a_file_two_modules_package_has_a_row_for_each(tmp_path):
    _two_apps(tmp_path)
    listing = _list(tmp_path)
    assert _rows(listing, "app.properties") == [("admin", None, "conf/app.properties"),
                                                ("web", None, "conf/app.properties")]
    assert len(listing["entries"]) == 4


def test_the_result_must_hold_a_shared_file_in_each_module_that_is_still_there(tmp_path):
    asis, res = tmp_path / "asis", tmp_path / "res"
    _two_apps(asis)
    _two_apps(res)
    ok = pk.compare(_list(asis), _index(res))
    assert ok.state == "ok" and ok.counts["resource"] == {"asis": 2, "found": 2, "missing": 0}
    _write(res, {"web/target/web-1.0.jar": _boot({"com/example/Web.class": "W"})})
    lost = pk.compare(_list(asis), _index(res))
    assert lost.state == "missing"
    assert [(m.path, m.module, m.source) for m in lost.missing] == [("app.properties", "web", "conf/app.properties")]


def test_a_module_the_restructure_took_apart_is_looked_for_in_the_whole_result(tmp_path):
    asis, res = tmp_path / "asis", tmp_path / "res"
    _two_apps(asis)
    # `web` is still a folder, but its class went to `back`: its files are not expected in its own artifact
    _write(res, {"admin/pom.xml": _pom("admin"), "web/pom.xml": _pom("web"), "back/pom.xml": _pom("back"),
                 "admin/target/admin-1.0.jar": _boot({"com/example/Admin.class": "A", "app.properties": "a=1"}),
                 "web/target/web-1.0.jar": _zip({"x.txt": "x"}),
                 "back/target/back-1.0.jar": _zip({"com/example/Web.class": "W"})})
    assert pk.compare(_list(asis), _index(res)).state == "ok"


def test_one_moved_file_answers_for_both_modules_that_shared_it(tmp_path):
    _two_apps(tmp_path)
    listing = _list(tmp_path)
    idx = pk.ResultIndex(cp_paths={"com/example/Admin.class", "com/example/Web.class"},
                         cp_items=[("moved/app.properties", "h")])
    rec = pk.compare(listing, idx, final_files={"conf/app.properties": [("back/moved/app.properties", "h", [])]})
    assert rec.state == "ok" and rec.counts["resource"]["found"] == 2


# ------------------------------------------------------------------------------------------------ bundled libraries
def _library(root: Path, jar: bytes, *, twin: bool = False) -> None:
    _write(root, {"app/pom.xml": _pom("app"), "core/pom.xml": _pom("core"), "conf/core.properties": "c=1",
                  "core/src/main/java/com/example/Core.java": "package com.example; class Core {}",
                  "core/target/core-1.0.jar": jar,
                  "app/target/app-1.0.jar": _boot({"com/example/App.class": "A"}, {"core-1.0.jar": jar})})
    if twin:
        _write(root, {"copy/pom.xml": _pom("core")})


CORE = {"com/example/Core.class": "C", "core.properties": "c=1"}
DESCRIPTOR = {"META-INF/maven/com.example.shop/core/pom.properties": "groupId=com.example.shop\nartifactId=core\n"}


@pytest.mark.parametrize("jar", [_zip({**CORE, **DESCRIPTOR}), _zip(CORE)], ids=["coordinates", "bytes"])
def test_an_entry_of_a_bundled_library_belongs_to_the_module_that_built_it(tmp_path, jar):
    _library(tmp_path, jar)
    listing = _list(tmp_path)
    assert _rows(listing, "core.properties") == [("core", "app", "conf/core.properties")]
    assert _rows(listing, "com/example/Core.class") == [("core", "app", "core/src/main/java/com/example/Core.java")]
    assert _rows(listing, "com/example/App.class") == [("app", None, "")]


def test_a_library_whose_builder_is_not_known_stays_with_the_module_that_bundles_it(tmp_path):
    _library(tmp_path, _zip({**CORE, **DESCRIPTOR}), twin=True)                 # two modules with these coordinates
    _write(tmp_path, {"core/target/core-1.0.jar": _zip({"other.txt": "o"})})    # and other bytes in target/
    assert _rows(_list(tmp_path), "core.properties") == [("app", None, "conf/core.properties")]


def test_an_ear_adds_no_row_for_what_a_module_built(tmp_path):
    war = _zip({"index.jsp": "j", "WEB-INF/web.xml": "<web-app/>"})
    repacked = _zip({"WEB-INF/web.xml": "<web-app/>", "index.jsp": "j", "only.html": "o"})
    _write(tmp_path, {"web/pom.xml": _pom("web", "war"), "web/target/web-1.0.war": war,
                      "ear/pom.xml": _pom("ear", "ear"), "ear/target/ear-1.0.ear": _zip({"w.war": repacked})})
    listing = _list(tmp_path)
    assert _rows(listing, "index.jsp") == [("web", None, "")] and _rows(listing, "only.html") == [("ear", None, "")]


def test_a_jar_file_two_wars_carry_has_a_row_for_each(tmp_path):
    vendor = _zip({"vendor/V.class": "v"})
    _write(tmp_path, {"DEV/lib/vendor.jar": vendor, "a/pom.xml": _pom("a", "war"), "b/pom.xml": _pom("b", "war"),
                      "a/target/a-1.0.war": _zip({"WEB-INF/lib/vendor.jar": vendor}),
                      "b/target/b-1.0.war": _zip({"WEB-INF/lib/vendor.jar": vendor})})
    assert [(r["module"], r["source"]) for r in _list(tmp_path)["lib_files"]] == [
        ("a", "DEV/lib/vendor.jar"), ("b", "DEV/lib/vendor.jar")]


# ------------------------------------------------------------------------------------------------ what web.xml names
def _web(body: str) -> bytes:
    return f'<web-app xmlns="http://java.sun.com/xml/ns/javaee">{body}</web-app>'.encode()


def _param(tag: str, name: str, value: str) -> str:
    return f"<{tag}><param-name>{name}</param-name><param-value>{value}</param-value></{tag}>"


LISTENER = "<listener><listener-class>org.springframework.web.context.ContextLoaderListener</listener-class></listener>"
SERVLET = ("<servlet><servlet-name>mvc</servlet-name><servlet-class>org.springframework.web.servlet.DispatcherServlet"
           "</servlet-class>{}</servlet>")


@pytest.mark.parametrize("body,names", [
    ("<display-name>x</display-name>", []),
    (LISTENER, ["WEB-INF/applicationContext.xml"]),
    (LISTENER + _param("context-param", "contextConfigLocation",
                       "classpath:root.xml, classpath*:/spring/*-ctx.xml\n /WEB-INF/${env}/a.xml;/WEB-INF/classes/b.xml"),
     ["WEB-INF/*/a.xml", "b.xml", "root.xml", "spring/*-ctx.xml"]),
    (SERVLET.format(""), ["WEB-INF/mvc-servlet.xml"]),
    (SERVLET.format(_param("init-param", "contextConfigLocation", "")), []),
    (_param("context-param", "log4jConfigLocation", "/WEB-INF/log4j.properties")
     + _param("context-param", "remote", "file:/etc/app.xml"), ["WEB-INF/log4j.properties"]),
    ("<filter><filter-name>f</filter-name>" + _param("init-param", "exclusions", "*.js,*.css,/static/*") + "</filter>",
     []),
])
def test_the_files_a_web_xml_names(body, names):
    assert pk.web_xml_names(_web(body)) == names


def test_a_web_xml_that_cannot_be_read_names_nothing_known(tmp_path):
    assert pk.web_xml_names(b"<web-app><broken") is None
    assert pk.web_xml_names(b'<!DOCTYPE web-app [<!ENTITY e "x">]><web-app>&e;</web-app>') is None
    _write(tmp_path, {"a/pom.xml": _pom("a", "war"), "b/pom.xml": _pom("b", "war"),
                      "a/target/a-1.0.war": _zip({"WEB-INF/web.xml": _web(LISTENER)}),
                      "b/target/b-1.0.war": _zip({"WEB-INF/web.xml": "<broken"})})
    rows = {e["module"]: e for e in _list(tmp_path)["entries"]}
    assert rows["a"]["names"] == ["WEB-INF/applicationContext.xml"] and "names" not in rows["b"]
