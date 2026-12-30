"""Jars inside the project that do not support Jakarta (`sbmig.analyze.javax_jars`): reading, choosing, mapping errors.
Contract: docs/INTERFACES.md "v2.1z-gl"."""
from __future__ import annotations

import hashlib
import io
import zipfile

import pytest

from sbmig.analyze import javax_jars as jj
from sbmig.core.ee_packages import moved_package
from sbmig.core.models import (BuildError, CaseType, ErrorKind, FrameworkEvidence, FrameworkUse, JarCoordinate,
                               ProjectProfile)
from sbmig.core.workspace import Workspace

from .classbytes import HTTP_SERVLET, REQ, class_bytes, jar_bytes, system_pom, util_jar, vendor_jar

LIB = "lib/example-lib.jar"
WEB = "src/main/webapp/WEB-INF/lib/example-lib.jar"
SRC = "src/main/java/com/example/app/A.java"


def project(tmp_path, jars: dict[str, bytes], declared: tuple[str, ...] = (LIB,), source: str = "") -> Workspace:
    root = tmp_path / "src" / "demo"
    (root / SRC).parent.mkdir(parents=True)
    (root / SRC).write_text(source or "package com.example.app;\nclass A {}\n")
    (root / "pom.xml").write_text(system_pom(*declared))
    for p, b in jars.items():
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_bytes(b)
    return Workspace.from_input(root, tmp_path / "out", run_id="r")


def prof(*jars: JarCoordinate, **kw) -> ProjectProfile:
    return ProjectProfile(root="/x", name="demo", case_type=CaseType.SERVLET_TOMCAT, bundled_jars=list(jars), **kw)


def err(message: str, line: int | None = None, file: str | None = SRC, raw: str = "") -> BuildError:
    return BuildError(kind=ErrorKind.COMPILE, message=message, raw=raw or message, file=file, line=line)


def find(ws, cfg, errors=(), profile=None, replaced=()):
    return jj.find_javax_jars(ws, cfg, profile or prof(), list(errors), replaced)


# ------------------------------------------------------------------------------------------------ the package set
@pytest.mark.parametrize("name, package", [
    ("javax/servlet/http/HttpServlet", "javax.servlet"), ("javax/persistence/Entity", "javax.persistence"),
    ("javax/transaction/UserTransaction", "javax.transaction"), ("javax/annotation/PostConstruct", "javax.annotation"),
    ("javax/xml/bind/JAXBContext", "javax.xml.bind"), ("javax/annotation/security/RolesAllowed", "javax.annotation.security"),
    ("javax/transaction/xa/XAResource", ""), ("javax/annotation/Nonnull", ""), ("javax/annotation/processing/Processor", ""),
    ("com/shaded/javax/servlet/Filter", ""), ("javax/sql/DataSource", ""), ("javax/naming/Context", ""),
    ("javax/xml/parsers/SAXParser", ""), ("javax/crypto/Cipher", ""), ("javax/servletx/A", ""),
    ("jakarta/servlet/Filter", "")])
def test_moved_package(name, package):
    assert moved_package(name) == package


# ------------------------------------------------------------------------------------------------ reading a jar
def test_scan_reads_types_not_text():
    data = jar_bytes({"a/S": class_bytes("a/S", strings=("javax/servlet/Filter", "Ljavax/servlet/Filter;")),
                      "a/X": class_bytes("a/X", refs=("javax/transaction/xa/XAResource", "javax/annotation/Nonnull",
                                                      "com/shaded/javax/servlet/Filter"))})
    scan, _ = jj.scan_jar(data, "x.jar")
    assert not scan.unread and not scan.javax_only
    for one in (class_bytes("a/D", methods=(f"([L{REQ};)V",)), class_bytes("a/R", refs=(f"[L{REQ};",)),
                class_bytes("a/E", HTTP_SERVLET)):
        assert jj.scan_jar(jar_bytes({"a/B": one}), "x.jar")[0].javax_only


def test_jar_with_both_namespaces_and_api_jar_are_not_javax_only():
    both = vendor_jar(**{"a/J": class_bytes("a/J", interfaces=("jakarta/servlet/Filter",))})
    assert not jj.scan_jar(both, "x.jar")[0].javax_only
    api = jar_bytes({HTTP_SERVLET: class_bytes(HTTP_SERVLET, "javax/servlet/GenericServlet")})
    assert not jj.scan_jar(api, "x.jar")[0].javax_only


def test_unreadable_jars_keep_the_reason_only(tmp_path, cfg, monkeypatch):
    from sbmig.build import class_provider
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a/A.class", class_bytes("a/A", HTTP_SERVLET))
        z.writestr("a/B.class", b"\0" * (3 * 1024 * 1024))
    broken = vendor_jar(**{"a/Bad": b"\xca\xfe\xba\xbe\0\0"})
    jars = {"lib/a.jar": b"not a zip", "lib/b.jar": bomb.getvalue(), "lib/c.jar": broken, "lib/d.jar": b"x" * 9_000}
    ws = project(tmp_path, jars, tuple(jars))
    monkeypatch.setattr(class_provider, "MAX_JAR_BYTES", 8_000)
    rows = find(ws, cfg)
    assert [r.path for r in rows] == list(jars)
    assert all(r.unread and not r.strength and not r.packages for r in rows)
    assert "ratio" in rows[1].unread and "size cap" in rows[3].unread


def test_limits_stop_the_scan(tmp_path, cfg, monkeypatch):
    ws = project(tmp_path, {LIB: vendor_jar()})
    monkeypatch.setattr(jj, "SCAN_SECONDS", -1.0)
    assert [bool(r.unread) for r in find(ws, cfg)] == [True]
    monkeypatch.setattr(jj, "SCAN_SECONDS", 20.0)
    monkeypatch.setattr(jj, "MAX_ENTRIES", 2)
    assert "entries" in find(ws, cfg)[0].unread


def test_symbolic_link_is_not_opened(tmp_path, cfg):
    outside = tmp_path / "outside.jar"
    outside.write_bytes(vendor_jar())
    ws = project(tmp_path, {})
    (ws.root / "lib").mkdir()
    (ws.root / LIB).symlink_to(outside)
    assert all(r.unread and not r.strength for r in find(ws, cfg))


# ------------------------------------------------------------------------------------------------ which jars
def test_declared_and_packaged_jars_are_read_and_others_are_not(tmp_path, cfg):
    j = vendor_jar()
    ws = project(tmp_path, {LIB: j, WEB: j, "docs/old.jar": vendor_jar(**{"a/A": class_bytes("a/A")})})
    assert [(r.path, r.strength) for r in find(ws, cfg)] == [(LIB, "loaded")]      # one content, one row
    (ws.root / "pom.xml").write_text(system_pom())
    row, = find(ws, cfg)
    assert (row.path, row.packages, row.strength) == (WEB, ["javax.servlet"], "loaded")
    assert "com.example.lib.VendorFilter" in row.classes and "com.example.lib.ChildServlet" not in row.classes


def test_jar_that_only_refers_to_a_moved_package_is_not_named(tmp_path, cfg):
    assert find(project(tmp_path, {LIB: util_jar()}), cfg) == []


@pytest.mark.parametrize("change", [
    {"note": "superseded: g:a is managed"}, {"note": "restructure: unused, not wired"}, {"note": "restructure: container API"},
    {"scope": "provided"}, {"provides": ["javax.servlet", "javax.servlet.http"]}, {"used": False}])
def test_classified_jars_are_left_out(tmp_path, cfg, change):
    ws = project(tmp_path, {WEB: vendor_jar()}, ())
    sha = hashlib.sha1(vendor_jar()).hexdigest()
    assert find(ws, cfg, profile=prof(JarCoordinate(path="WebContent/WEB-INF/lib/example-lib.jar", sha1=sha, **change))) == []
    assert find(ws, cfg, profile=prof(JarCoordinate(path=WEB, sha1=sha, used=True)))


def test_framework_and_replaced_jars_are_left_out(tmp_path, cfg):
    ws = project(tmp_path, {LIB: vendor_jar()})
    fw = FrameworkUse(evidence=[FrameworkEvidence(source="bundled", artifact="example-lib.jar", where=LIB)])
    assert find(ws, cfg, profile=prof(framework=fw)) == []
    named = cfg.model_copy(deep=True)
    named.framework.artifacts = ["example-lib"]
    assert find(ws, named) == []
    packages = cfg.model_copy(deep=True)
    packages.convert.framework_packages = ["com.example.lib"]
    assert find(ws, packages) == []
    sha = hashlib.sha1((ws.root / LIB).read_bytes()).hexdigest()
    assert find(ws, cfg, replaced=[{"path": "lib/other.jar", "files": [], "sha1": sha}]) == []
    assert find(ws, cfg, replaced=[{"path": LIB, "files": [LIB], "sha1": ""}]) == []
    assert find(ws, cfg)


# ------------------------------------------------------------------------------------------------ errors to jars
SOURCE = """package com.example.app;
import com.example.lib.VendorServlet;
import com.example.lib.*;
import jakarta.servlet.http.HttpServletRequest;
class A extends VendorServlet {
  void a(HttpServletRequest r, VendorUtil u) {
    u.who(r);
    Object f = new VendorFilter();
    Plain p = new Plain(); int n = p;
  }
  @Override
  protected void doGet(HttpServletRequest r) {}
  void b() { com.example.lib.VendorUtil.x(); } // VendorFilter
}
"""
MISSING = "cannot access javax.servlet.http.HttpServlet\n  class file for javax.servlet.http.HttpServlet not found"
CONVERT = "incompatible types: jakarta.servlet.http.HttpServletRequest cannot be converted to javax.servlet.http.HttpServletRequest"


@pytest.mark.parametrize("message, line, classes", [
    (MISSING, 5, ["com.example.lib.VendorServlet"]),
    (CONVERT, 7, ["com.example.lib.VendorUtil"]),                                      # only a variable on the line
    ("incompatible types: com.example.lib.VendorFilter cannot be converted to jakarta.servlet.Filter", 8,
     ["com.example.lib.VendorFilter"]),
    ("incompatible types: VendorFilter cannot be converted to Filter", 8, ["com.example.lib.VendorFilter"]),
    ("com.example.app.A is not abstract and does not override abstract method "
     "handle(javax.servlet.http.HttpServletRequest) in com.example.lib.VendorHandler", None, ["com.example.lib.VendorHandler"]),
    ("method does not override or implement a method from a supertype", 11, ["com.example.lib.VendorServlet"]),
    (CONVERT, 13, ["com.example.lib.VendorUtil"])])
def test_error_shapes_that_name_the_jar(tmp_path, cfg, message, line, classes):
    ws = project(tmp_path, {LIB: vendor_jar()}, source=SOURCE)
    row, = find(ws, cfg, [err(message, line)])
    assert (row.strength, row.classes, row.packages) == ("build_error", classes, ["javax.servlet"])
    assert row.all_errors and not row.candidate and row.places == ([f"{SRC}:{line}"] if line else [])


@pytest.mark.parametrize("message, line", [
    ("cannot find symbol", 7), ("package com.example.lib does not exist", 2),
    ("incompatible types: java.lang.String cannot be converted to int", 7),
    ("incompatible types: com.example.lib.Plain cannot be converted to jakarta.servlet.Filter", 9),
    (CONVERT, 6000), (CONVERT, 3)])
def test_errors_of_another_cause_are_not_tied_to_the_jar(tmp_path, cfg, message, line):
    ws = project(tmp_path, {LIB: vendor_jar()}, source=SOURCE)
    assert [r.strength for r in find(ws, cfg, [err(message, line)])] == ["loaded"]


def test_supertype_in_the_same_jar_counts(tmp_path, cfg):
    ws = project(tmp_path, {LIB: vendor_jar()}, source=SOURCE.replace("VendorServlet", "ChildServlet"))
    row, = find(ws, cfg, [err(MISSING, 5), err("cannot find symbol", 8)])
    assert row.classes == ["com.example.lib.ChildServlet"] and row.packages == ["javax.servlet"]
    assert not row.all_errors


def test_every_jar_that_holds_the_class_is_a_candidate(tmp_path, cfg):
    two = vendor_jar(**{"a/Extra": class_bytes("a/Extra")})
    ws = project(tmp_path, {LIB: vendor_jar(), "lib/other.jar": two}, (LIB, "lib/other.jar"), SOURCE)
    assert [(r.path, r.candidate) for r in find(ws, cfg, [err(CONVERT, 7)])] == [(LIB, True), ("lib/other.jar", True)]


def test_a_project_class_of_the_same_name_is_not_the_jars(tmp_path, cfg):
    ws = project(tmp_path, {LIB: vendor_jar()}, source=SOURCE.replace("import com.example.lib.*;", ""))
    (ws.root / SRC).with_name("VendorUtil.java").write_text("package com.example.app;\nclass VendorUtil {}\n")
    assert [r.strength for r in find(ws, cfg, [err(CONVERT, 7)])] == ["loaded"]
