"""The normalisation of a module that builds a jar, a WAR and an EAR around them from folders outside itself, with the
as-is builds done by real Maven, offline, on a JDK 8. The copy step that filled the EAR's work folder read outside the
module and goes with the move, so the ear goal finds no `application.xml`: the EAR executions are removed, the as-is
artifact is built once more and compared, and only that second build decides.

Skipped with a reason when Maven, a JDK or a plugin of the local repository is missing."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from sbmig.build import mvn as mvnmod
from sbmig.core.workspace import Workspace
from sbmig.loop import normalize_step
from sbmig.restructure import normalize as nz

from .test_asis_jdk_maven import _jdk8
from .test_normalize_maven import NS, _events, _pom, _run, mcfg  # noqa: F401 - mcfg is a fixture
from .test_normalize_system_path import _fw_jar

pytestmark = pytest.mark.integration

NEEDED = {"antrun": "3.0.0", "compiler": "3.3", "jar": "2.4", "dependency": "3.1.2", "war": "2.2", "ear": "2.8",
          "resources": "2.6"}
EAR_POM = f"""<?xml version="1.0" encoding="UTF-8"?>
<project {NS}>
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example.app</groupId><artifactId>p1</artifactId><version>1.0.0</version>
  <properties>
    <javaVersion>1.8</javaVersion><enc>UTF-8</enc>
    <META_INF>META-INF</META_INF><WEB_INF>WEB-INF</WEB_INF><LIB>lib</LIB>
    <DIR_DEV>${{basedir}}/../DEV</DIR_DEV>
    <DIR_CONFIG>${{DIR_DEV}}/config</DIR_CONFIG>
    <DIR_LIB>${{DIR_DEV}}/lib</DIR_LIB>
    <DIR_SRC>${{DIR_DEV}}/src</DIR_SRC>
    <DIR_PUBLIC_HTML>${{DIR_DEV}}/WebContent</DIR_PUBLIC_HTML>
    <DIR_TARGET>${{basedir}}/target</DIR_TARGET>
    <DIR_JAR>${{DIR_TARGET}}/P1JAR</DIR_JAR>
    <DIR_WEB>${{DIR_TARGET}}/P1WEB</DIR_WEB>
    <DIR_EAR>${{DIR_TARGET}}/P1EAR</DIR_EAR>
  </properties>
  <dependencies>
@DEPS@  </dependencies>
  <build>
    <finalName>P1</finalName>
    <plugins>
      <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-antrun-plugin</artifactId><version>3.0.0</version>
        <executions><execution><id>prepare</id><phase>initialize</phase><goals><goal>run</goal></goals>
          <configuration><target>
            <echo>prepare</echo>
            <mkdir dir="${{DIR_JAR}}"/>
            <mkdir dir="${{DIR_WEB}}/${{META_INF}}"/>
            <mkdir dir="${{DIR_WEB}}/${{WEB_INF}}/${{LIB}}"/>
            <mkdir dir="${{DIR_EAR}}"/>
            <copy todir="${{DIR_WEB}}" overwrite="true"><fileset dir="${{DIR_PUBLIC_HTML}}"><include name="**"/></fileset></copy>
            <copy todir="${{DIR_WEB}}/${{WEB_INF}}" overwrite="true"><fileset dir="${{DIR_CONFIG}}/web/"><include name="**"/></fileset></copy>
            <copy todir="${{DIR_EAR}}/META-INF" overwrite="true"><fileset dir="${{DIR_CONFIG}}/application/"><include name="**"/></fileset></copy>
            <copy todir="${{DIR_JAR}}" overwrite="true"><fileset dir="${{DIR_SRC}}"><exclude name="**/*.java"/></fileset></copy>
          </target></configuration></execution></executions>
      </plugin>
      <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-compiler-plugin</artifactId><version>3.3</version>
        <executions>
          <execution><id>default-compile</id><phase>none</phase></execution>
          <execution><id>default-testCompile</id><phase>none</phase></execution>
          <execution><id>java-compile</id><phase>compile</phase><goals><goal>compile</goal></goals>
            <configuration><encoding>${{enc}}</encoding><source>${{javaVersion}}</source><target>${{javaVersion}}</target>
              <basedir>${{DIR_SRC}}</basedir><outputDirectory>${{DIR_JAR}}</outputDirectory><outputFileName>p1</outputFileName>
              <compileSourceRoots>${{DIR_SRC}}</compileSourceRoots></configuration></execution>
        </executions>
      </plugin>
      <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-jar-plugin</artifactId><version>2.4</version>
        <executions>
          <execution><id>default-jar</id><phase>none</phase></execution>
          <execution><id>jar-packaging</id><phase>package</phase><goals><goal>jar</goal></goals>
            <configuration><finalName>P1JAR</finalName><classesDirectory>${{DIR_JAR}}</classesDirectory>
              <outputDirectory>${{DIR_WEB}}/${{WEB_INF}}/${{LIB}}</outputDirectory></configuration></execution>
        </executions>
      </plugin>
      <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-dependency-plugin</artifactId><version>3.1.2</version>
        <executions>
          <execution><id>default-dependency</id><phase>none</phase><goals><goal>copy</goal></goals></execution>
          <execution><id>lib-copy</id><phase>package</phase><goals><goal>copy-dependencies</goal></goals>
            <configuration><outputDirectory>${{DIR_WEB}}/${{WEB_INF}}/${{LIB}}</outputDirectory>
              <overWriteIfNewer>true</overWriteIfNewer><overWriteSnapshots>true</overWriteSnapshots></configuration></execution>
        </executions>
      </plugin>
      <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-war-plugin</artifactId><version>2.2</version>
        <executions>
          <execution><id>default-war</id><phase>none</phase></execution>
          <execution><id>web-packaging</id><phase>package</phase><goals><goal>war</goal></goals>
            <configuration><warName>P1WEB</warName><outputDirectory>${{DIR_EAR}}</outputDirectory>
              <workDirectory>${{DIR_WEB}}</workDirectory><webappDirectory>${{DIR_WEB}}</webappDirectory></configuration></execution>
        </executions>
      </plugin>
      <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-ear-plugin</artifactId><version>2.8</version>
        <executions>
          <execution><id>default-ear</id><phase>none</phase></execution>
          <execution><id>default-generate-application-xml</id><phase>none</phase></execution>
          <execution><id>ear-packaging</id><phase>package</phase><goals><goal>ear</goal></goals>
            <configuration><finalName>P1</finalName><outputDirectory>${{DIR_TARGET}}</outputDirectory>
              <earSourceDirectory>${{DIR_EAR}}</earSourceDirectory><workDirectory>${{DIR_EAR}}</workDirectory>
              <packagingIncludes>**</packagingIncludes></configuration></execution>
        </executions>
      </plugin>
      <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-resources-plugin</artifactId><version>2.6</version>
        <executions>
          <execution><id>default-resources</id><phase>none</phase></execution>
          <execution><id>default-testResources</id><phase>none</phase></execution>
        </executions>
      </plugin>
    </plugins>
  </build>
</project>
"""
LIBS = ("example-fw-core", "example-lib")
FILES = {
    ".gitignore": "target/\n",
    "APP/pom.xml": _pom("p1-all", "pom", "  <modules><module>EAR</module></modules>\n"),
    "APP/DEV/src/com/example/app/Codes.java": "package com.example.app;\npublic class Codes {\n  public static String "
                                              "hello() { return com.example.fw.Core.name(); }\n}\n",
    "APP/DEV/src/com/example/app/codes.properties": "a=1\n",
    "APP/DEV/WebContent/index.jsp": "<html>p1</html>",
    "APP/DEV/config/web/web.xml": '<web-app version="2.5"><display-name>p1</display-name></web-app>',
    "APP/DEV/config/web/server-web.xml": "<server-web/>",
    "APP/DEV/config/application/application.xml": '<application version="5"><module><web><web-uri>P1WEB.war</web-uri>'
                                                  "<context-root>/p1</context-root></web></module></application>",
}


@pytest.fixture()
def ear_cfg(mcfg):  # noqa: F811
    jdk8 = _jdk8()
    if jdk8 is None:
        pytest.skip("no JDK 8")
    repo = Path(mvnmod.local_repo_path(mcfg)) / "org/apache/maven/plugins"
    missing = [f"{a}:{v}" for a, v in NEEDED.items() if not list((repo / f"maven-{a}-plugin" / v).glob("*.jar"))]
    if missing:
        pytest.skip(f"not in the local repository: {missing}")
    mcfg.build.asis_java_home = jdk8
    return mcfg


def _workspace(cfg, tmp_path: Path, pom: str = EAR_POM, extra: dict[str, str] | None = None) -> Workspace:
    src = tmp_path / "src" / "proj"
    deps = "".join(f"    <dependency><groupId>com.example.app</groupId><artifactId>{a}</artifactId><version>5.2.2</version>"
                   f"<scope>system</scope><systemPath>${{DIR_LIB}}/fwlib/{a}-5.2.2.jar</systemPath></dependency>\n"
                   for a in LIBS)
    for rel, text in {**FILES, "APP/EAR/pom.xml": pom.replace("@DEPS@", deps), **(extra or {})}.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text, encoding="utf-8")
    jar = _fw_jar(cfg, tmp_path)
    for a in LIBS:                                                       # the same class, another file per library
        buf = io.BytesIO(jar)
        with zipfile.ZipFile(buf, "a") as z:
            z.writestr(f"{a}.txt", a)
        p = src / f"APP/DEV/lib/fwlib/{a}-5.2.2.jar"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(buf.getvalue())
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    ws.git_init()
    return ws


def _tree(ws: Workspace) -> dict[str, bytes]:
    return {p.relative_to(ws.root).as_posix(): p.read_bytes() for p in ws.root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(ws.root).parts}


def _proofs(ws: Workspace) -> list[str]:
    return [e["state"] for e in _events(ws, "packaging_check") if e.get("proof") and e["state"] != "started"]


def test_the_ear_execution_goes_and_the_second_proof_passes(ear_cfg, tmp_path, caplog):
    caplog.set_level("INFO")
    ear_cfg.normalize.keep_differences = 0                       # the EAR left out on purpose is no difference
    ws = _workspace(ear_cfg, tmp_path)
    _orch, report = _run(ear_cfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert "maven-ear-plugin:2.8:ear (ear-packaging)" in caplog.text
    first = next((Path(ws.run_dir) / "logs").glob("002-*asis-package*.log")).read_text(encoding="utf-8")
    assert "P1EAR/META-INF/application.xml does not exist" in first
    assert _proofs(ws) == ["unknown", "listed"]
    assert rec.differences == [] and rec.why == "" and "layout-differs" not in report.flags
    assert rec.proof == {"class": {"asis": 1, "found": 1}, "resource": {"asis": 1, "found": 1},
                         "page": {"asis": 4, "found": 4}, "descriptor": {"asis": 1, "found": 1}}
    pom = ws._git("show", f"{rec.commit}:APP/EAR/pom.xml").stdout
    assert "ear-packaging" not in pom and "<id>default-ear</id><phase>none</phase>" in pom and "web-packaging" in pom
    # what is said
    assert _events(ws, "layout_normalized")[0]["ear_dropped"] == {"count": 1, "folders": ["APP/DEV/config/application"]}
    assert sum("stopped in the EAR plugin" in r.getMessage() for r in caplog.records) == 1
    lines = [m for m in report.manual_followups if "no longer assembles the EAR" in m]
    assert len(lines) == 1 and "stay in `APP/DEV/config/application`" in lines[0] and "`P1WEB.war`" in lines[0]
    assert "APP/DEV/config/application/application.xml" in ws._git("ls-files").stdout
    assert not any("application.xml" in f for files in rec.left.values() for f in files)
    antrun = next(r for r in rec.removals if "maven-antrun-plugin" in r["label"])
    copy = "copy `APP/DEV/config/application` to `APP/EAR/target/P1EAR/META-INF`"
    assert copy in antrun["gone"] and copy not in antrun["taken"]


def test_a_second_proof_that_differs_puts_everything_back(ear_cfg, tmp_path, monkeypatch):
    old = "package com.example.app;\npublic class Old { }\n"
    ws = _workspace(ear_cfg, tmp_path, extra={"APP/EAR/src/main/java/com/example/app/Old.java": old})
    seen: dict[str, object] = {}
    real_apply, real_undo = normalize_step._apply, normalize_step._undo

    def apply(orch, plan, edit):
        seen["before"] = (_tree(ws), ws.head())
        return real_apply(orch, plan, edit)

    def undo(*args):
        real_undo(*args)
        seen["after"] = (_tree(ws), ws.head())
    monkeypatch.setattr(normalize_step, "_apply", apply)
    monkeypatch.setattr(normalize_step, "_undo", undo)
    _orch, report = _run(ear_cfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "undone" and _proofs(ws) == ["unknown", "listed"], rec
    assert "the module's own folders hold 1 file(s)" in rec.why and rec.why.endswith(f"; {nz.EAR_TRIED}")
    assert seen["after"] == seen["before"]


def test_an_ear_that_can_still_be_assembled_stays(ear_cfg, tmp_path):
    pom = EAR_POM.replace("<packagingIncludes>**</packagingIncludes>",
                          "<applicationXml>${basedir}/application.xml</applicationXml>")
    ws = _workspace(ear_cfg, tmp_path, pom, {"APP/EAR/application.xml": FILES["APP/DEV/config/application/application.xml"]})
    _orch, report = _run(ear_cfg, ws)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized" and _proofs(ws) == ["listed"], rec
    assert rec.proof["deliverable"] == {"asis": 1, "found": 1}
    assert "ear-packaging" in ws._git("show", f"{rec.commit}:APP/EAR/pom.xml").stdout
    assert "ear_dropped" not in _events(ws, "layout_normalized")[0]
    assert not any("assembles the EAR" in m for m in report.manual_followups)


def test_a_proof_that_stops_in_another_plugin_is_not_tried_again(ear_cfg, tmp_path, monkeypatch):
    why = normalize_step.rebuild_failed_why("the as-is build failed: [ERROR] Failed to execute goal "
                                            "org.apache.maven.plugins:maven-war-plugin:2.2:war (web-packaging) on p1: x")
    calls: list[int] = []

    def prove(*_a, **_k):
        calls.append(1)
        return False, {}, [], why
    monkeypatch.setattr(normalize_step, "_prove", prove)
    ws = _workspace(ear_cfg, tmp_path)
    _orch, report = _run(ear_cfg, ws)
    assert calls == [1] and report.layout_normalization.state == "undone" and report.layout_normalization.why == why
