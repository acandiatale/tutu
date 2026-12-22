"""`build.asis_java_home` with real Maven: a module that compiles `../../DEV/src` at source level 1.6 compiles nothing
on JDK 21 (the normalisation is refused, no class listed); with a JDK 8 as the as-is JDK the listing holds the class,
the normalisation passes and its proof ran on the same JDK.

Needs Maven, a JDK 21 and a JDK 8 (`JAVA8_HOME`, default the Corretto 8 of the development machine); skipped with a
reason otherwise. No fixture expectation depends on it."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from .test_normalize_maven import _events, _layout, _run, _web, _ws, mcfg  # noqa: F401 - the fixture is used by name

pytestmark = pytest.mark.integration

DEFAULT_JDK8 = "/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-1.8.0_362/Contents/Home"
SOURCE_16 = "<source>1.6</source><target>1.6</target>"


def _jdk8() -> str | None:
    home = (os.environ.get("JAVA8_HOME", "") or DEFAULT_JDK8).strip()
    java = Path(home) / "bin" / "java"
    if not java.is_file() or not (Path(home) / "bin" / "javac").is_file():
        return None
    cp = subprocess.run([str(java), "-version"], capture_output=True, text=True, timeout=60, check=False)
    return home if re.search(r'version "1\.8\.', cp.stderr + cp.stdout) else None


def test_source_16_lists_no_class_on_jdk21_and_is_refused(mcfg, tmp_path):  # noqa: F811
    mcfg.normalize.uncompiled = False                # the refusal of before v2.1z-eu (the default normalises it)
    ws = _ws(tmp_path, _layout(_web(exec_conf=SOURCE_16)))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "refused"
    assert "did not compile 1 source file(s) on this JDK" in rec.why
    assert report.packaging.asis_jdk is None


def test_source_16_on_the_asis_jdk_is_listed_normalised_and_proven_on_it(mcfg, tmp_path):  # noqa: F811
    jdk8 = _jdk8()
    if jdk8 is None:
        pytest.skip("no JDK 8 (set JAVA8_HOME)")
    mcfg.build.asis_java_home = jdk8
    ws = _ws(tmp_path, _layout(_web(exec_conf=SOURCE_16)))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert report.packaging.asis_jdk == 8
    asis = [e for e in _events(ws, "packaging_check") if e["side"] == "asis" and e["state"] == "listed"]
    assert [e.get("proof", False) for e in asis] == [False, True]
    assert all(e["asis_jdk"] == 8 for e in asis)
    first = json.loads((Path(ws.run_dir) / "normalize" / "asis-artifacts-first.json").read_text(encoding="utf-8"))
    assert [e["path"] for e in first["entries"] if e["kind"] == "class"] == ["com/example/bill/Codes.class"]
    logs = sorted(p.name for p in (Path(ws.run_dir) / "logs").glob("*asis-package*.log"))
    assert logs and all("asis-package-jdk8" in n for n in logs)
