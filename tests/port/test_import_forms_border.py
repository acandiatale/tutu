"""Border: the names the carry's reference scan collects for the three import forms of a framework class, turned
into the class by `resolve_types`, give both readers the class's facts (a real JDK; skipped without one)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from sbmig.fwconvert import owncarry
from sbmig.fwconvert.carry import FrameworkTypes
from sbmig.port.members import resolve_types, used_members
from sbmig.port.signatures import public_signatures

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the JDK is found through /usr/libexec/java_home")

U = "com.example.fw.util.FwParamUtil"
FW_SRC = """package com.example.fw.util;
public class FwParamUtil {
    public static final String PARAM_DELIMS = "|";
    public static String[] splitParams(String s) { return s.split("\\\\|"); }
}
"""
FORMS = {
    "single-static": f"import static {U}.PARAM_DELIMS;\nimport static {U}.splitParams;\n"
                     "class A { String[] t(String s) { return splitParams(s + PARAM_DELIMS); } }",
    "static-wildcard": f"import static {U}.*;\nclass A {{ String[] t(String s) {{ return splitParams(s + PARAM_DELIMS); }} }}",
    "package-wildcard": "import com.example.fw.util.*;\n"
                        "class A { String[] t(String s) { return FwParamUtil.splitParams(s + FwParamUtil.PARAM_DELIMS); } }",
}


def _jdk21() -> str:
    try:
        cp = subprocess.run(["/usr/libexec/java_home", "-v", "21"], check=False, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    home = cp.stdout.strip()
    ok = cp.returncode == 0 and home and all((Path(home) / "bin" / t).is_file() for t in ("javac", "jar", "javap"))
    return home if ok else ""


@pytest.fixture(scope="module")
def fw(tmp_path_factory):
    home = _jdk21()
    if not home:
        pytest.skip("no JDK 21 found by /usr/libexec/java_home")
    root = tmp_path_factory.mktemp("importforms")
    src = root / "src" / "com" / "example" / "fw" / "util" / "FwParamUtil.java"
    src.parent.mkdir(parents=True)
    src.write_text(FW_SRC, encoding="utf-8")
    bin_ = Path(home) / "bin"
    subprocess.run([str(bin_ / "javac"), "-d", str(root / "classes"), str(src)], check=True, timeout=120,
                   capture_output=True)
    jar = root / "example-fw-core.jar"
    subprocess.run([str(bin_ / "jar"), "cf", str(jar), "-C", str(root / "classes"), "."], check=True, timeout=120,
                   capture_output=True)
    return home, jar, root


@pytest.mark.parametrize("form", sorted(FORMS))
def test_every_import_form_reaches_the_class_facts(fw, form):
    home, jar, root = fw
    source = "package com.example.app;\n" + FORMS[form]
    path = root / f"{form}.java"
    path.write_text(source, encoding="utf-8")
    unit = owncarry.read_unit(path, f"{form}.java")
    collected = owncarry._references(unit, set(), set(), {}, FrameworkTypes(prefixes=("com.example.fw",)),
                                     collect=40).fws
    assert collected and U not in collected          # the carry hands over the import as written
    cache: dict = {}
    names = resolve_types([jar], collected, source, cache=cache)
    assert names == (U,), (form, collected, names)
    assert 'PARAM_DELIMS = "|"' in public_signatures(home, [jar], names)
    facts = used_members(home, [jar], names, source, cache=cache)
    assert "FwParamUtil.splitParams" in facts.shown and "Code:" in facts.text
    assert not any("PARAM_DELIMS" in label for label in facts.not_shown)
