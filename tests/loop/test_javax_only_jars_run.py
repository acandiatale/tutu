"""A run that converts to Jakarta names the jars of the project that do not support it (v2.1z-gl): the finalize step with
fakes, and one run with real Maven and a made-up `javax.servlet` type (no real library)."""
from __future__ import annotations

import logging
import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from sbmig.core.models import BuildError, ErrorKind
from sbmig.core.workspace import Workspace

from ..analyze.classbytes import system_pom, vendor_jar
from .fakes import FakeBuildRunner, FakeFixer, FakeRewriteRunner, bad_build, journal_events, make_profile, ok_build, v2_plan
from .test_orchestrator import make_orch

LIB = "lib/example-lib.jar"
SRC = "src/main/java/com/example/app/A.java"
CODE = "package com.example.app;\nimport com.example.lib.VendorServlet;\npublic class A extends VendorServlet { }\n"
ITEM = "**Jakarta를 지원하지 않는 jar** — `lib/example-lib.jar` 파일은 Jakarta를 지원하지 않습니다."


def tree(tmp_path: Path, pom: str, jar: bytes | None) -> Workspace:
    src = tmp_path / "src" / "demo"
    (src / SRC).parent.mkdir(parents=True)
    (src / SRC).write_text(CODE)
    (src / "pom.xml").write_text(pom)
    if jar is not None:
        (src / "lib").mkdir()
        (src / LIB).write_bytes(jar)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    ws.git_init()
    return ws


def missing(ws, call):
    msg = "cannot access javax.servlet.http.HttpServlet\n  class file for javax.servlet.http.HttpServlet not found"
    return bad_build(BuildError(kind=ErrorKind.COMPILE, message=msg, raw=msg, file=SRC, line=3))


def run(cfg, ws, build, **kw):
    kw.setdefault("rewrite", FakeRewriteRunner(ws))
    return make_orch(cfg, ws, plan=v2_plan(review=False), profile=make_profile(), build=build,
                     fixer=FakeFixer(), **kw).run()


def ko(ws) -> str:
    return (ws.run_dir / "report.md").read_text(encoding="utf-8")


@pytest.fixture()
def kocfg(cfg):
    cfg.report.language = "ko"
    return cfg


def test_failed_run_names_the_jar(kocfg, tmp_path):
    ws = tree(tmp_path, system_pom(LIB), vendor_jar())
    report = run(kocfg, ws, FakeBuildRunner(ws, fn=missing))
    row, = report.javax_only_jars
    assert (row.path, row.strength, row.places) == (LIB, "build_error", [f"{SRC}:3"]) and not report.success
    assert ITEM in ko(ws) and "(`A.java` 3번째 줄)" in ko(ws)


def test_passed_run_mentions_the_jar_and_stays_a_success(kocfg, tmp_path):
    ws = tree(tmp_path, system_pom(LIB), vendor_jar())
    report = run(kocfg, ws, FakeBuildRunner(ws, fn=lambda w, c: ok_build()))
    assert report.success and [r.strength for r in report.javax_only_jars] == ["loaded"]
    assert "`lib/example-lib.jar` 파일은 예전 `javax.servlet` API를 사용합니다. 이 API를 쓰는 기능은" in ko(ws)


def test_the_check_never_fails_a_run(kocfg, tmp_path, monkeypatch, caplog):
    from sbmig.analyze import javax_jars

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(javax_jars, "find_javax_jars", boom)
    ws = tree(tmp_path, system_pom(LIB), vendor_jar())
    with caplog.at_level(logging.WARNING):
        report = run(kocfg, ws, FakeBuildRunner(ws, fn=lambda w, c: ok_build()))
    assert report.success and report.javax_only_jars == [] and "example-lib" not in ko(ws)
    assert len([r for r in caplog.records if "javax-only jar check failed" in r.message]) == 1


def test_a_run_that_did_not_convert_says_nothing(kocfg, tmp_path):
    ws = tree(tmp_path, system_pom(LIB), vendor_jar())
    report = run(kocfg, ws, FakeBuildRunner(ws, fn=missing), rewrite=FakeRewriteRunner(ws, ok=False, error="x"))
    assert report.javax_only_jars == []


def test_the_journal_does_not_change(kocfg, tmp_path):
    names = []
    for d, jar in (("a", None), ("b", vendor_jar())):
        ws = tree(tmp_path / d, system_pom(LIB), jar)
        run(kocfg, ws, FakeBuildRunner(ws, fn=lambda w, c: ok_build()))
        names.append([e.get("event") for e in journal_events(ws)])
    assert names[0] == names[1]


JDK21 = next((h for h in (os.environ.get("JAVA21_HOME", ""), os.environ.get("SBMIG_TEST_JAVA21_HOME", ""))
              if h and (Path(h) / "bin" / "javac").is_file()), "")


@pytest.mark.integration
@pytest.mark.skipif(not JDK21, reason="needs a JDK 21")
def test_real_maven_names_the_jar(kocfg, tmp_path):
    """Real javac text: the jar holds a class compiled against a `javax.servlet` type that is not in the build."""
    from sbmig.build import MavenRunner, maven_available
    kocfg.build.java_home = JDK21
    if not maven_available(kocfg)[0]:
        pytest.skip("Maven is not available")
    kocfg.build.extra_args = [*kocfg.build.extra_args, "-o"]
    stub = {"javax/servlet/http/HttpServlet": "package javax.servlet.http;\npublic abstract class HttpServlet { }\n",
            "com/example/lib/VendorServlet": "package com.example.lib;\npublic class VendorServlet extends "
                                             "javax.servlet.http.HttpServlet { }\n"}
    files = []
    for n, text in stub.items():
        f = tmp_path / "stub" / f"{n}.java"
        f.parent.mkdir(parents=True)
        f.write_text(text)
        files.append(str(f))
    subprocess.run([f"{JDK21}/bin/javac", "-d", str(tmp_path / "classes"), *files], check=True, capture_output=True)
    jar = tmp_path / "vendor.jar"
    with zipfile.ZipFile(jar, "w") as z:
        z.write(tmp_path / "classes/com/example/lib/VendorServlet.class", "com/example/lib/VendorServlet.class")
    pom = system_pom(LIB).replace("<packaging>war</packaging>", "<properties><maven.compiler.release>21"
                                  "</maven.compiler.release><project.build.sourceEncoding>UTF-8"
                                  "</project.build.sourceEncoding></properties>")
    ws = tree(tmp_path, pom, jar.read_bytes())
    report = run(kocfg, ws, MavenRunner(ws, kocfg))
    errors = [*report.unresolved, *(e for b in report.blocked for e in b.errors)]
    if not any("javax.servlet" in e.message for e in errors):
        pytest.skip(f"the offline build could not run: {[e.message for e in errors][:2]}")
    row, = report.javax_only_jars
    assert (row.path, row.strength, row.classes) == (LIB, "build_error", ["com.example.lib.VendorServlet"])
    assert ITEM in ko(ws) and "`A.java` 3번째 줄" in ko(ws)
