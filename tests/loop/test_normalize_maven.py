"""The normalisation with the as-is builds done by real Maven (the orchestrator's own packager), offline: a module
whose WAR is compiled and copied from `../../DEV`. (a) an old class in the module's own `src/main/java` that the
original build never compiled: the rebuilt WAR holds one class more, everything is undone whatever
`normalize.keep_differences` says; (b) a backup copy of a
class elsewhere in the tree: the file the module's build compiled is moved, the backup stays; (c) compiler
settings on the removed execution: carried to the plugin level, the classes come out byte-identical; a different
value at the plugin level refuses the step and leaves the tree as it was; its includes / excludes are dropped, never
carried, so a module built later with that compiler entry compiles its own files of the same name pattern.

Skipped with a reason when Maven, a JDK 21 or a plugin of the local repository is missing."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from sbmig.analyze import analyze_project
from sbmig.build import mvn as mvnmod
from sbmig.core.workspace import Workspace

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_orchestrator import make_orch

pytestmark = pytest.mark.integration

DEFAULT_JDK21 = "/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-21.0.1/Contents/Home"
NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
NEEDED = ["org/apache/maven/plugins/maven-compiler-plugin/3.8.1", "org/apache/maven/plugins/maven-antrun-plugin/3.1.0",
          "org/apache/maven/plugins/maven-war-plugin/3.4.0"]


def _jdk21() -> str | None:
    for home in (os.environ.get("JAVA21_HOME", ""), DEFAULT_JDK21):
        java = Path(home.strip()) / "bin" / "java" if home.strip() else None
        if java is None or not java.is_file():
            continue
        cp = subprocess.run([str(java), "-version"], capture_output=True, text=True, timeout=60, check=False)
        if re.search(r'version "21[."]', cp.stderr + cp.stdout):
            return home.strip()
    return None


@pytest.fixture()
def mcfg(cfg):
    if shutil.which("mvn") is None:
        pytest.skip("Maven (mvn) is not on PATH")
    jdk = _jdk21()
    if jdk is None:
        pytest.skip("no JDK 21 (set JAVA21_HOME)")
    cfg.build.mvn = "mvn"
    cfg.build.java_home = jdk
    cfg.build.offline = True
    ok, detail = mvnmod.maven_available(cfg)
    if not ok:
        pytest.skip(f"Maven does not start: {detail}")
    repo = Path(mvnmod.local_repo_path(cfg) if hasattr(mvnmod, "local_repo_path") else Path.home() / ".m2/repository")
    missing = [n for n in NEEDED if not (Path(repo) / n).is_dir()]
    if missing:
        pytest.skip(f"not in the local repository: {missing}")
    return cfg


def _pom(aid: str, packaging: str, body: str = "") -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
            f"  <groupId>com.example</groupId><artifactId>{aid}</artifactId><version>1.0</version>"
            f"<packaging>{packaging}</packaging>\n{body}</project>\n")


def _web(exec_conf: str = "", plugin_conf: str = "") -> str:
    return _pom("bill-web", "war", f"""  <properties>
    <maven.compiler.source>1.8</maven.compiler.source><maven.compiler.target>1.8</maven.compiler.target>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
    <DIR_DEV>${{basedir}}/../../DEV</DIR_DEV>
  </properties>
  <build>
    <finalName>bill</finalName>
    <plugins>
      <plugin><artifactId>maven-compiler-plugin</artifactId><version>3.8.1</version>{plugin_conf}
        <executions>
          <execution><id>default-compile</id><phase>none</phase></execution>
          <execution><id>compile-dev</id><phase>compile</phase><goals><goal>compile</goal></goals>
            <configuration><compileSourceRoots><compileSourceRoot>${{DIR_DEV}}/src</compileSourceRoot></compileSourceRoots>{exec_conf}</configuration>
          </execution>
        </executions>
      </plugin>
      <plugin><artifactId>maven-antrun-plugin</artifactId><version>3.1.0</version>
        <executions>
          <execution><id>assemble-dev</id><phase>prepare-package</phase><goals><goal>run</goal></goals>
            <configuration><target>
              <copy todir="${{project.build.directory}}/bill"><fileset dir="${{DIR_DEV}}/public_html"/></copy>
            </target></configuration>
          </execution>
        </executions>
      </plugin>
      <plugin><artifactId>maven-war-plugin</artifactId><version>3.4.0</version>
        <configuration><failOnMissingWebXml>false</failOnMissingWebXml></configuration></plugin>
    </plugins>
  </build>
""")


CODES = "package com.example.bill;\npublic class Codes {\n  public static String hello(String who) { return \"real \" + who; }\n}\n"


def _layout(web: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    return {".gitignore": "target/\n",
            "APP/pom.xml": _pom("bill-all", "pom", "  <modules><module>WEB</module></modules>\n"),
            "APP/WEB/pom.xml": web,
            "DEV/src/com/example/bill/Codes.java": CODES,
            "DEV/public_html/index.jsp": "<html>bill</html>",
            **(extra or {})}


def _ws(tmp_path: Path, files: dict[str, str]) -> Workspace:
    src = tmp_path / "src" / "proj"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    w = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    w.git_init()
    return w


def _run(cfg, ws):
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()), analyzer=analyze_project)
    orch._asis_packager = orch._asis_package                 # the real as-is build with Maven
    return orch, orch.run()


def _events(ws, name):
    return [e for e in journal_events(ws) if e["event"] == name]


@pytest.mark.parametrize("share", [0.0, 0.1])
def test_a_class_the_original_never_compiled_undoes_the_step(mcfg, tmp_path, share):
    mcfg.normalize.keep_differences = share
    old = "package com.example.bill;\npublic class OldController { }\n"
    ws = _ws(tmp_path, _layout(_web(), {"APP/WEB/src/main/java/com/example/bill/OldController.java": old}))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "undone", rec
    assert "added: class `com/example/bill/OldController.class` of `APP/WEB`" in rec.differences
    assert "the module's own folders hold 1 file(s) the original build did not package" in rec.why
    assert (ws.root / "DEV/src/com/example/bill/Codes.java").is_file()
    assert "normalize:" not in ws._git("log", "--format=%s").stdout and "layout-differs" not in report.flags
    assert [e["state"] for e in _events(ws, "packaging_check") if e.get("proof")] == ["started", "listed"]


def test_a_backup_copy_stays_and_the_compiled_source_is_moved(mcfg, tmp_path):
    backup = CODES.replace("real ", "OLD BACKUP ")
    ws = _ws(tmp_path, _layout(_web(), {"DEV/backup/src/com/example/bill/Codes.java": backup}))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert {m["source"] for m in rec.moved} == {"DEV/src/com/example/bill/Codes.java", "DEV/public_html/index.jsp"}
    assert rec.left == {"DEV": ["DEV/backup/src/com/example/bill/Codes.java"]}
    moved = (ws.root / "APP/WEB/src/main/java/com/example/bill/Codes.java").read_text(encoding="utf-8")
    assert "real " in moved and "OLD BACKUP" not in moved
    first = (Path(ws.run_dir) / "normalize/asis-artifacts-first.json").read_text(encoding="utf-8")
    assert '"source": "DEV/src/com/example/bill/Codes.java"' in first


def test_a_file_the_ignore_rules_hide_is_copied_and_the_rebuilt_war_holds_it(mcfg, tmp_path):
    source, target = "DEV/public_html/help/양식.zip", "APP/WEB/src/main/webapp/help/양식.zip"
    ws = _ws(tmp_path, _layout(_web(), {".gitignore": "target/\n*.zip\n", source: "form"}))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized" and rec.differences == [], rec
    assert rec.hidden == [source] and rec.proof["page"] == {"asis": 2, "found": 2}
    assert (ws.root / source).read_bytes() == (ws.root / target).read_bytes() == b"form"


def test_compiler_settings_are_carried_and_the_classes_are_byte_identical(mcfg, tmp_path):
    ws = _ws(tmp_path, _layout(_web("<parameters>true</parameters><debug>false</debug>")))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert rec.proof["class"] == {"asis": 1, "found": 1}
    comp = next(r for r in rec.removals if "compile-dev" in r["label"])
    assert comp["carried"] == ["parameters", "debug"]
    pom = ws._git("show", f"{rec.commit}:APP/WEB/pom.xml").stdout
    assert "<parameters>true</parameters>" in pom and "compile-dev" not in pom and "<phase>none</phase>" not in pom


def test_a_conflicting_plugin_level_setting_refuses_and_the_tree_stays(mcfg, tmp_path):
    # another compiler execution stays and compiles with the plugin-level value, so the conflict refuses
    web = _web("<parameters>true</parameters>", "<configuration><parameters>false</parameters></configuration>")
    web = web.replace("<execution><id>default-compile</id><phase>none</phase></execution>",
                      "<execution><id>default-compile</id><phase>none</phase></execution>\n"
                      "          <execution><id>own</id><phase>compile</phase><goals><goal>compile</goal></goals>"
                      "</execution>")
    ws = _ws(tmp_path, _layout(web))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "refused"
    assert "sets the compiler setting `<parameters>` to `true`, the compiler plugin's own configuration sets `false`" \
        in rec.why
    assert (ws.root / "APP/WEB/pom.xml").read_text(encoding="utf-8") == web
    assert [e for e in _events(ws, "packaging_check") if e.get("proof")] == []


def test_a_plugin_level_value_no_compile_used_takes_the_removed_executions_value(mcfg, tmp_path):
    # v2.1z-es: only the removed execution compiled (default-compile is off), so the plugin-level <target> applied
    # to nothing; it takes the execution's value and the rebuilt classes are byte-identical (the proof compares them)
    web = _web("<source>1.8</source><target>1.8</target>",
               "<configuration><source>11</source><target>11</target></configuration>")
    ws = _ws(tmp_path, _layout(web))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert rec.proof["class"] == {"asis": 1, "found": 1}
    comp = next(r for r in rec.removals if "compile-dev" in r["label"])
    assert comp["overridden"] == ["source", "target"] and comp["carried"] == []
    pom = ws._git("show", f"{rec.commit}:APP/WEB/pom.xml").stdout
    assert "<source>1.8</source><target>1.8</target>" in pom and "<source>11</source>" not in pom


def test_sources_the_original_build_could_not_compile_refuse_the_step(mcfg, tmp_path):
    mcfg.normalize.uncompiled = False                # the refusal of before v2.1z-eu
    ws = _ws(tmp_path, _layout(_web("<source>1.6</source><target>1.6</target>")))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "refused", rec
    assert rec.why.startswith("the original build did not compile 1 source file(s) on this JDK: "
                              "`DEV/src/com/example/bill/Codes.java`; first error: `Source option 6 is no longer "
                              "supported")
    assert rec.why.endswith("raise the compiler's source / target to a level this JDK compiles, then run again")
    assert "`DEV/src/com/example/bill/Codes.java`" in rec.why and "hollow-reactor" in report.flags
    assert (ws.root / "DEV/src/com/example/bill/Codes.java").is_file()
    assert "normalize:" not in ws._git("log", "--format=%s").stdout


def test_a_file_the_removed_execution_excludes_stays_and_the_step_goes_through(mcfg, tmp_path):
    old = "package com.example.bill.legacy;\npublic class OldTool { }\n"
    ws = _ws(tmp_path, _layout(_web("<excludes><exclude>**/legacy/**</exclude></excludes>"),
                               {"DEV/src/com/example/bill/legacy/OldTool.java": old}))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert rec.left == {"DEV": ["DEV/src/com/example/bill/legacy/OldTool.java"]}
    comp = next(r for r in rec.removals if "compile-dev" in r["label"])
    assert comp["carried"] == [] and comp["dropped"] == ["excludes"]
    assert "legacy" not in (ws.root / "APP/WEB/pom.xml").read_text(encoding="utf-8")


def test_the_dropped_filter_does_not_reach_another_module_built_with_the_pom(mcfg, tmp_path):
    """The restructure merges modules under one compiler configuration: here the normalised module's compiler
    entry is put into another module's pom, as the merge does, and that module's own `legacy` class still compiles."""
    rates = "package com.example.core.legacy;\npublic class Rates { }\n"
    ws = _ws(tmp_path, _layout(_web("<debug>false</debug><excludes><exclude>**/legacy/**</exclude></excludes>"),
                               {"DEV/src/com/example/bill/legacy/OldTool.java": "package com.example.bill.legacy;\n"
                                                                                "public class OldTool { }\n"}))
    _orch, report = _run(mcfg, ws)
    assert report.layout_normalization is not None and report.layout_normalization.state == "normalized"
    web = (ws.root / "APP/WEB/pom.xml").read_text(encoding="utf-8")
    compiler = re.search(r"<plugin>\s*<artifactId>maven-compiler-plugin</artifactId>.*?</plugin>", web, re.S)
    assert compiler is not None and "<debug>false</debug>" in compiler.group(0)   # the entry the merge carries
    core = tmp_path / "core"
    (core / "src/main/java/com/example/core/legacy").mkdir(parents=True)
    (core / "src/main/java/com/example/core/legacy/Rates.java").write_text(rates, encoding="utf-8")
    (core / "pom.xml").write_text(_pom("bill-core", "jar", "  <properties><maven.compiler.source>1.8</maven.compiler."
                                       "source><maven.compiler.target>1.8</maven.compiler.target></properties>\n"
                                       f"  <build><plugins>{compiler.group(0)}</plugins></build>\n"), encoding="utf-8")
    env = {**os.environ, "JAVA_HOME": mcfg.build.java_home}
    cp = subprocess.run(["mvn", "-o", "-q", "-f", str(core / "pom.xml"), "compile"], capture_output=True, text=True,
                        env=env, timeout=600, check=False)
    assert cp.returncode == 0, cp.stdout[-2000:] + cp.stderr[-2000:]
    assert (core / "target/classes/com/example/core/legacy/Rates.class").is_file()


def test_a_file_whose_class_has_another_name_refuses_with_a_true_sentence(mcfg, tmp_path):
    helpers = "package com.example.bill;\nclass Util { static int one() { return 1; } }\n"
    ws = _ws(tmp_path, _layout(_web(), {"DEV/src/com/example/bill/Helpers.java": helpers}))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "refused", rec
    assert rec.why == ("1 source file(s) produced no class of their own name in the original artifact "
                       "(`DEV/src/com/example/bill/Helpers.java`): a file whose types have other names, or a file the "
                       "build leaves out in a way sbmig does not read; the module is left as it is")
    assert "normalize:" not in ws._git("log", "--format=%s").stdout


def test_sources_the_original_build_could_not_compile_move_by_the_compiler_folder(mcfg, tmp_path):
    # v2.1z-eu: the same upload with the default setting is normalised; its classes are not compared
    ws = _ws(tmp_path, _layout(_web("<source>1.6</source><target>1.6</target>")))
    _orch, report = _run(mcfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert (ws.root / "APP/WEB/src/main/java/com/example/bill/Codes.java").is_file()
    assert not (ws.root / "DEV/src/com/example/bill/Codes.java").exists()
    assert "class" not in rec.proof
    uc = next(r for r in rec.removals if r.get("kind") == "uncompiled-sources")
    assert uc["count"] == 1 and uc["files"] == ["DEV/src/com/example/bill/Codes.java"]
    assert uc["error"].startswith("Source option 6 is no longer supported")
    assert "layout-normalized" in report.flags and "hollow-reactor" not in report.flags
