"""The normalisation of a module whose pom names an uploaded jar by `<systemPath>` while its WAR carries the same file,
with the as-is builds done by real Maven, offline. The jar is moved with the other files of the WAR, so the pom must
name the new place: without that the rebuild of the as-is artifact stops with "Could not resolve dependencies" and the
whole step is undone. A jar another pom names too is copied, and an undone step leaves the tree as it was.

Skipped with a reason when Maven, a JDK 21 or a plugin of the local repository is missing."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from sbmig.core.workspace import Workspace
from sbmig.loop import normalize_step
from sbmig.restructure import normalize as nz

from .test_normalize_maven import _events, _layout, _pom, _run, _web, mcfg  # noqa: F401 - mcfg is a fixture

pytestmark = pytest.mark.integration

JAR = "DEV/lib/fwlib/example-fw-core-5.2.2.jar"
PLACED = "APP/WEB/src/main/webapp/WEB-INF/lib/example-fw-core-5.2.2.jar"
NEW_PATH = "${project.basedir}/src/main/webapp/WEB-INF/lib/example-fw-core-5.2.2.jar"
OLD_PATH = "${DIR_LIB}/fwlib/example-fw-core-5.2.2.jar"
USES = ("package com.example.bill;\npublic class Codes {\n"
        "  public static String hello(String who) { return com.example.fw.Core.name() + who; }\n}\n")


def _dep(path: str = OLD_PATH) -> str:
    return ("<dependency><groupId>com.example.app</groupId><artifactId>example-fw-core</artifactId>"
            f"<version>5.2.2</version><scope>system</scope><systemPath>{path}</systemPath></dependency>")


def _web_pom() -> str:
    """The WAR module: DEV's sources compiled against the jar, DEV's pages and jars copied into the WAR."""
    web = _web().replace("<DIR_DEV>${basedir}/../../DEV</DIR_DEV>",
                         "<DIR_DEV>${basedir}/../../DEV</DIR_DEV><DIR_LIB>${DIR_DEV}/lib</DIR_LIB>")
    web = web.replace("  <build>\n", f"  <dependencies>{_dep()}</dependencies>\n  <build>\n", 1)
    return web.replace("            </target>", '              <copy todir="${project.build.directory}/bill/WEB-INF/lib" '
                                                'flatten="true"><fileset dir="${DIR_LIB}" includes="**/*.jar"/></copy>\n'
                                                "            </target>")


def _fw_jar(cfg, tmp_path: Path) -> bytes:
    """A jar with one class, compiled here."""
    work = tmp_path / "fwjar"
    (work / "com/example/fw").mkdir(parents=True)
    src = work / "com/example/fw/Core.java"
    src.write_text('package com.example.fw;\npublic class Core { public static String name() { return "fw "; } }\n',
                   encoding="utf-8")
    home = Path(cfg.build.java_home) / "bin"
    subprocess.run([str(home / "javac"), "--release", "8", str(src)], check=True, capture_output=True, timeout=120)
    subprocess.run([str(home / "jar"), "cf", str(work / "fw.jar"), "-C", str(work), "com/example/fw/Core.class"],
                   check=True, capture_output=True, timeout=120)
    return (work / "fw.jar").read_bytes()


def _workspace(cfg, tmp_path: Path, extra: dict[str, str] | None = None) -> Workspace:
    src = tmp_path / "src" / "proj"
    files = _layout(_web_pom(), {"DEV/src/com/example/bill/Codes.java": USES, **(extra or {})})
    for rel, text in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text, encoding="utf-8")
    (src / JAR).parent.mkdir(parents=True, exist_ok=True)
    (src / JAR).write_bytes(_fw_jar(cfg, tmp_path))
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    ws.git_init()
    return ws


def test_the_moved_jar_is_named_at_its_new_place_and_the_proof_passes(mcfg, tmp_path, caplog):  # noqa: F811
    caplog.set_level("INFO")
    ws = _workspace(mcfg, tmp_path)
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert {"source": JAR, "target": PLACED}.items() <= next(m for m in rec.moved if m["source"] == JAR).items()
    pom = ws._git("show", f"{rec.commit}:APP/WEB/pom.xml").stdout
    assert f"<systemPath>{NEW_PATH}</systemPath>" in pom and OLD_PATH not in pom
    assert rec.differences == [] and rec.proof["class"] == {"asis": 1, "found": 1}
    assert rec.proof["page"] == {"asis": 2, "found": 2}                         # the page and the jar
    assert not (ws.root / JAR).exists()
    # what is said: the journal's count, one log line, one hand-over line
    assert _events(ws, "layout_normalized")[0]["system_paths"] == {"count": 1, "copied": 0}
    assert sum("<systemPath> value(s) of APP/WEB/pom.xml" in r.getMessage() for r in caplog.records) == 1
    assert [m for m in report.manual_followups if "<systemPath>" in m] == [
        "layout normalized: 1 `<systemPath>` value(s) in the upload's `APP/WEB/pom.xml` were changed to name the files in "
        "`APP/WEB/src/main/webapp/WEB-INF/lib`, where those files were taken before the migration"]


def test_without_the_edit_the_proof_stops_at_the_missing_jar(mcfg, tmp_path, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(nz, "follow_system_paths", lambda *a, **k: {})
    ws = _workspace(mcfg, tmp_path)
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "undone" and rec.why.endswith("the build failed"), rec
    assert "Could not resolve dependencies for project com.example:bill-web:war:1.0" in caplog.text
    assert (ws.root / JAR).is_file() and not (ws.root / PLACED).exists()


def _tree(ws: Workspace) -> dict[str, bytes]:
    return {p.relative_to(ws.root).as_posix(): p.read_bytes() for p in ws.root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(ws.root).parts}


@pytest.mark.parametrize("shared", [False, True])
def test_an_undone_step_leaves_the_tree_as_it_was(mcfg, tmp_path, monkeypatch, shared):  # noqa: F811
    """With the jar moved, and with the jar copied because the parent pom names it too."""
    dep = _dep("${basedir}/../DEV/lib/fwlib/example-fw-core-5.2.2.jar")
    parent = _pom("bill-all", "pom", "  <modules><module>WEB</module></modules>\n  <dependencyManagement><dependencies>"
                                     f"{dep}</dependencies></dependencyManagement>\n")
    ws = _workspace(mcfg, tmp_path, {"APP/pom.xml": parent} if shared else None)
    seen: dict[str, dict[str, bytes]] = {}
    real_apply = normalize_step._apply

    def apply(orch, plan, edit):
        seen["before"], seen["head"] = _tree(ws), ws.head()
        assert (JAR in [m.source for m in plan.copied]) is shared and plan.kept == ([JAR] if shared else [])
        out = real_apply(orch, plan, edit)
        assert (ws.root / JAR).exists() is shared and (ws.root / PLACED).is_file()
        return out

    def undo(*args):
        real_undo(*args)
        seen["after"], seen["head_after"] = _tree(ws), ws.head()
    real_undo = normalize_step._undo
    monkeypatch.setattr(normalize_step, "_apply", apply)
    monkeypatch.setattr(normalize_step, "_undo", undo)
    monkeypatch.setattr(normalize_step, "_prove", lambda *a, **k: (False, {}, [], "the build failed"))
    _orch, report = _run(mcfg, ws)
    assert report.layout_normalization.state == "undone"
    assert seen["after"] == seen["before"] and seen["head_after"] == seen["head"]


def test_a_jar_another_pom_names_is_copied_and_the_proof_passes(mcfg, tmp_path):  # noqa: F811
    tool = _pom("bill-tool", "jar", f"  <dependencies>{_dep('${basedir}/../../' + JAR)}</dependencies>\n")
    parent = _pom("bill-all", "pom", "  <modules><module>WEB</module><module>TOOL</module></modules>\n")
    ws = _workspace(mcfg, tmp_path, {"APP/pom.xml": parent, "APP/TOOL/pom.xml": tool})
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert JAR in [m["source"] for m in rec.copied] and JAR not in [m["source"] for m in rec.moved]
    assert ws._git("show", f"{rec.commit}:{JAR}").returncode == 0
    assert NEW_PATH in ws._git("show", f"{rec.commit}:APP/WEB/pom.xml").stdout
    assert ws._git("show", f"{rec.commit}:APP/TOOL/pom.xml").stdout == tool
    assert not any(JAR in files for files in rec.left.values())      # it is told by its own line, not as left over
    assert _events(ws, "layout_normalized")[0]["system_paths"] == {"count": 1, "copied": 1}
    line = next(m for m in report.manual_followups if "<systemPath>" in m)
    assert "; 1 file(s) were copied into `APP/WEB/src/main/webapp/WEB-INF/lib`, not moved, because" in line
    assert "copied under another name" not in report.manual_followups[0]
