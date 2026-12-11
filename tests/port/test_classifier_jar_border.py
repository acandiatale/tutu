"""The border from a pom that declares the framework with a classifier to the port's question text
(contract v2.1z-dx part 1): `framework_types` finds `<a>-<v>-<classifier>.jar` in the local repository,
`framework_jars` hands it on, and the real `javap` readers get the constant value and the method's body."""
from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.fwconvert.owncarry import PomTree, framework_types, read_poms
from sbmig.fwconvert.port import framework_jars
from sbmig.port.members import used_members
from sbmig.port.signatures import public_signatures
from tests.port.test_members import _jdk21

FW_SOURCE = """package com.example.fw.util;
public final class FwParamUtil {
    public static final String PARAM_DELIMS = "|";
    private FwParamUtil() {}
    public static String[] splitParams(String s) { return s.split(java.util.regex.Pattern.quote(PARAM_DELIMS)); }
}
"""
APP_SOURCE = """package com.example.shop;
import com.example.fw.util.FwParamUtil;
public class ShopParams {
    public String[] read(String raw) {
        String d = FwParamUtil.PARAM_DELIMS;
        return FwParamUtil.splitParams(raw + d);
    }
}
"""
POM = """<project><modelVersion>4.0.0</modelVersion><groupId>com.example.shop</groupId>
<artifactId>shop-app</artifactId><version>1.0.0</version><dependencies>
<dependency><groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId><version>1.0.0</version>
<classifier>RELEASE</classifier></dependency></dependencies></project>"""
TYPE = "com.example.fw.util.FwParamUtil"


@pytest.fixture(scope="module")
def home() -> str:
    found = _jdk21()
    if not found:
        pytest.skip("no JDK 21 with javac, jar and javap found by /usr/libexec/java_home")
    return found


def _classifier_repo(home: str, root: Path) -> Path:
    src = root / "src" / "com" / "example" / "fw" / "util"
    src.mkdir(parents=True)
    (src / "FwParamUtil.java").write_text(FW_SOURCE, encoding="utf-8")
    classes = root / "classes"
    bin_ = Path(home) / "bin"
    subprocess.run([str(bin_ / "javac"), "-encoding", "UTF-8", "-d", str(classes), str(src / "FwParamUtil.java")],
                   check=True, timeout=120, capture_output=True)
    repo = root / "repo"
    vdir = repo / "com/example/fw/example-fw-core/1.0.0"
    vdir.mkdir(parents=True)
    subprocess.run([str(bin_ / "jar"), "cf", str(vdir / "example-fw-core-1.0.0-RELEASE.jar"), "-C", str(classes),
                    "."], check=True, timeout=120, capture_output=True)
    return repo


def test_a_classifier_jar_reaches_the_signatures_and_the_members(home, tmp_path, monkeypatch):
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANG", "C")
    repo = _classifier_repo(home, tmp_path / "fw")
    project = tmp_path / "project"
    project.mkdir()
    (project / "pom.xml").write_text(POM, encoding="utf-8")
    tree = PomTree(read_poms(project))

    fw = framework_types(project, tree, match=lambda g, a: g == "com.example.fw", name="Example", local_repo=repo)
    jar = repo / "com/example/fw/example-fw-core/1.0.0/example-fw-core-1.0.0-RELEASE.jar"
    assert fw.classifier_jars == [str(jar)] and fw.jar_files == [] and fw.packages == frozenset()
    assert any("example-fw-core-1.0.0-RELEASE.jar (declared classifier)" in n for n in fw.notes)

    # the shape `port_step` passes: the first carry, whose result holds the framework types
    first = SimpleNamespace(result=SimpleNamespace(framework_types=fw))
    jars = framework_jars(first)
    assert jars == [jar]

    sigs = public_signatures(home, jars, [TYPE], timeout_s=60.0)
    assert "PARAM_DELIMS" in sigs and 'PARAM_DELIMS = "|"' in sigs, sigs
    assert "splitParams(java.lang.String)" in sigs, sigs

    facts = used_members(home, jars, [TYPE], APP_SOURCE, timeout_s=60.0)
    assert "FwParamUtil.splitParams" in facts.shown, facts
    assert "Code:" in facts.text and "java/util/regex/Pattern.quote" in facts.text, facts.text
