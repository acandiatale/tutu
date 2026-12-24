"""A module whose artifact is built from folders outside it is normalised inside a run: the files move into the
module's standard Maven folders by the as-is listing, the pom loses what reached outside, a second as-is build in a
copy proves the artifact unchanged, and the run continues as the run of the normalised tree (analysis and planning
once more, the proof's listing for the final comparison). A proof that fails puts everything back."""
from __future__ import annotations

import io
import re
import json
import zipfile
from pathlib import Path

from sbmig.analyze import analyze_project
from sbmig.core.workspace import Workspace
from sbmig.restructure.normalize import stop_reason

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_orchestrator import make_orch

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _pom(aid: str, packaging: str, body: str = "") -> str:
    return (f'<?xml version="1.0"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
            f"  <groupId>com.example</groupId><artifactId>{aid}</artifactId><version>1.0</version>"
            f"<packaging>{packaging}</packaging>\n{body}</project>\n")


def _web_pom(extra_task: str = "") -> str:
    return _pom("bill-web", "war", f"""  <properties>
    <DIR_DEV>${{basedir}}/../../DEV</DIR_DEV>
    <DIR_SRC>${{DIR_DEV}}/src</DIR_SRC>
    <keep.me>1</keep.me>
  </properties>
  <build>
    <finalName>bill</finalName>
    <plugins>
      <plugin><artifactId>maven-compiler-plugin</artifactId><version>3.8.1</version>
        <executions>
          <execution><id>default-compile</id><phase>none</phase></execution>
          <execution><id>compile-dev</id><phase>compile</phase><goals><goal>compile</goal></goals>
            <configuration><compileSourceRoots><compileSourceRoot>${{DIR_SRC}}</compileSourceRoot></compileSourceRoots>
            <outputDirectory>${{project.build.directory}}/dev-classes</outputDirectory></configuration>
          </execution>
        </executions>
      </plugin>
      <plugin><artifactId>maven-antrun-plugin</artifactId><version>3.1.0</version>
        <executions>
          <execution><id>assemble-dev</id><phase>prepare-package</phase><goals><goal>run</goal></goals>
            <configuration><target>
              <copy todir="${{project.build.directory}}/bill"><fileset dir="${{DIR_DEV}}/public_html"/></copy>
              <copy todir="${{project.build.directory}}/bill/WEB-INF"><fileset dir="${{DIR_DEV}}/config/web"/></copy>
              <copy todir="${{project.build.directory}}/bill/WEB-INF/classes"><fileset dir="${{DIR_DEV}}/config" includes="*.properties"/></copy>{extra_task}
            </target></configuration>
          </execution>
        </executions>
      </plugin>
      <plugin><artifactId>maven-war-plugin</artifactId><version>3.4.0</version></plugin>
    </plugins>
  </build>
""")


def _layout(extra_task: str = "") -> dict[str, str]:
    return {
        ".gitignore": "target/\n",
        "pom.xml": _pom("bill", "pom", "  <modules><module>APP</module></modules>\n"),
        "APP/pom.xml": _pom("bill-all", "pom", "  <modules><module>WEB</module></modules>\n"),
        "APP/WEB/pom.xml": _web_pom(extra_task),
        "APP/WEB/src/main/webapp/WEB-INF/web.xml": "<web-app><display-name>module copy</display-name></web-app>",
        "DEV/src/com/example/bill/Codes.java": "package com.example.bill;\npublic class Codes { class In {} }\n",
        "DEV/public_html/index.jsp": "<html>bill</html>",
        "DEV/public_html/css/a.css": "body{}",
        "DEV/config/web/web.xml": "<web-app><servlet/></web-app>",
        "DEV/config/app.properties": "a=1",
        "DEV/build.xml": '<project basedir="."><target name="c"><javac srcdir="src"/>'
                         '<war destfile="d.war" webxml="config/web/web.xml"><fileset dir="public_html"/></war>'
                         "</target></project>",
        "DEV/notes.jws": "workspace",
        "STATIC/index.html": "static",
    }


def _ws(tmp_path: Path, files: dict[str, str]) -> Workspace:
    src = tmp_path / "src" / "proj"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    w = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    w.git_init()
    return w


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in entries.items():
            z.writestr(k, v)
    return buf.getvalue()


class Packager:
    """Stands in for Maven: packages the copy the way its WEB pom says (antrun from DEV, or the standard folders)."""

    def __init__(self):
        self.calls: list[str] = []

    def __call__(self, tree: Path, timeout_s: float, defines: list[str]):
        pom = (tree / "APP/WEB/pom.xml").read_text(encoding="utf-8")
        legacy = "maven-antrun-plugin" in pom
        self.calls.append("legacy" if legacy else "standard")
        classes = {"com/example/bill/Codes.class": b"C", "com/example/bill/Codes$In.class": b"I"}
        tgt = tree / "APP/WEB/target"
        tgt.mkdir(parents=True, exist_ok=True)
        # what javac wrote: the legacy pom compiles into dev-classes, the standard one into classes
        out = tgt / ("dev-classes" if legacy else "classes")
        for name, data in classes.items():
            (out / name).parent.mkdir(parents=True, exist_ok=True)
            (out / name).write_bytes(data)
        if legacy:
            dev = tree / "DEV"
            war = {"index.jsp": (dev / "public_html/index.jsp").read_bytes(),
                   "css/a.css": (dev / "public_html/css/a.css").read_bytes(),
                   "WEB-INF/web.xml": (dev / "config/web/web.xml").read_bytes(),
                   "WEB-INF/classes/app.properties": (dev / "config/app.properties").read_bytes(),
                   "WEB-INF/lib/bill-dev.jar": _zip(classes)}
            if "extra.jar" in pom:
                (tgt / "extra.jar").write_bytes(_zip({"x.txt": b"x"}))
        else:
            web = tree / "APP/WEB/src/main"
            war = {"index.jsp": (web / "webapp/index.jsp").read_bytes(),
                   "css/a.css": (web / "webapp/css/a.css").read_bytes(),
                   "WEB-INF/web.xml": (web / "webapp/WEB-INF/web.xml").read_bytes(),
                   "WEB-INF/classes/app.properties": (web / "resources/app.properties").read_bytes(),
                   **{f"WEB-INF/classes/{k}": v for k, v in classes.items()}}
        (tgt / "bill.war").write_bytes(_zip(war))
        return True, "", ""


def _run(cfg, ws, packager):
    calls: list[int] = []

    def analyzer(w, c):
        calls.append(1)
        return analyze_project(w, c)
    build = FakeBuildRunner(ws, fn=lambda w, call: ok_build())
    orch = make_orch(cfg, ws, build=build, asis_packager=packager, analyzer=analyzer)
    return orch, orch.run(), calls


def test_normalised_tree_is_the_run_tree(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())
    pk = Packager()
    _orch, report, calls = _run(cfg, ws, pk)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized" and rec.module == "APP/WEB", rec
    assert pk.calls == ["legacy", "standard"]
    assert len(calls) == 2                                          # analysis once more on the normalised tree
    log = ws._git("log", "--format=%s").stdout
    assert "normalize: APP/WEB builds from its own folders" in log
    # the files are in the module's standard folders, the old places are empty but for what the WAR never held
    assert (ws.root / "APP/WEB/src/main/java/com/example/bill/Codes.java").is_file()
    assert (ws.root / "APP/WEB/src/main/resources/app.properties").is_file() or \
        "APP/WEB/src/main/resources/app.properties" in [m["target"] for m in rec.moved]
    assert {m["source"] for m in rec.moved} >= {"DEV/src/com/example/bill/Codes.java", "DEV/public_html/index.jsp",
                                                 "DEV/config/web/web.xml"}
    assert rec.left == {"DEV": ["DEV/build.xml", "DEV/notes.jws"]}
    assert not (ws.root / "DEV/src").exists() and not (ws.root / "DEV/public_html").exists()   # emptied folders go
    assert "DEV/build.xml" in rec.ant_files
    assert rec.replaced and rec.replaced[0]["target"] == "APP/WEB/src/main/webapp/WEB-INF/web.xml"
    saved = Path(ws.run_dir) / rec.replaced[0]["saved"]
    assert saved.read_text(encoding="utf-8").startswith("<web-app><display-name>module copy")
    # the pom without the two executions and the properties only they used
    commit_pom = ws._git("show", f"{rec.commit}:APP/WEB/pom.xml").stdout
    assert "maven-antrun-plugin" not in commit_pom and "maven-compiler-plugin" not in commit_pom
    assert "DIR_DEV" not in commit_pom and "<keep.me>1</keep.me>" in commit_pom and "maven-war-plugin" in commit_pom
    assert any("compile-dev" in r for r in rec.removed) and any("assemble-dev" in r for r in rec.removed)
    # the flags, the lines and the record are those of the normalised tree
    assert "layout-normalized" in report.flags
    assert "hollow-reactor" not in report.flags and "sources-outside-reactor" not in report.flags
    first_line = report.manual_followups[0]
    assert first_line.startswith("layout normalized: `APP/WEB` built its artifact from folders of the upload outside "
                                 "the module (`DEV`); before the migration ")
    # where the files are in the result, from the final tree (the fake restructure leaves them in the module)
    assert re.search(r"; in the result \d+ of them are in \d+ folder\(s\), listed in the section \"Layout normalisation\"",
                     first_line)
    assert rec.result_places["APP/WEB/src/main/java"] == 1
    assert any(m.startswith("layout normalized: removed from the upload's `APP/WEB/pom.xml` because it read from "
                            "outside the module: `maven-antrun-plugin` execution `assemble-dev`")
               for m in report.manual_followups)
    assert any("which had switched Maven's standard compile step off" in m for m in report.manual_followups)
    assert any("the Ant file `DEV/build.xml`" in m for m in report.manual_followups)
    assert sum(1 for m in report.manual_followups if m.startswith("layout normalized: ")) == len(
        set(m for m in report.manual_followups if m.startswith("layout normalized: ")))
    listing = json.loads((Path(ws.run_dir) / "logs/asis-artifacts.json").read_text(encoding="utf-8"))
    assert {e["source"] for e in listing["entries"] if e["kind"] == "page"} == {
        "APP/WEB/src/main/webapp/index.jsp", "APP/WEB/src/main/webapp/css/a.css"}
    assert (Path(ws.run_dir) / "normalize/asis-artifacts-first.json").is_file()
    ev = [e["event"] for e in journal_events(ws)]
    i_norm = ev.index("layout_normalized")
    assert ev.index("layout_normalize_applied") < i_norm < ev.index("replan")
    assert ev.count("analyze") == 2 and ev.count("plan") == 2
    assert ev.count("hollow_reactor") == 1 and ev.index("hollow_reactor") < i_norm   # the first look only
    assert ev.index("analyze") < i_norm < len(ev) - 1 - ev[::-1].index("analyze")
    proof = [e for e in journal_events(ws) if e["event"] == "packaging_check" and e.get("proof")]
    assert [e["state"] for e in proof] == ["started", "listed"]
    # the as-is side is not built a third time by the second planning
    assert len(pk.calls) == 2


def test_proof_that_fails_puts_everything_back(cfg, tmp_path):
    cfg.normalize.keep_differences = 0               # any difference puts everything back
    extra = '\n              <jar destfile="${project.build.directory}/extra.jar" basedir="${DIR_DEV}/config"/>'
    ws = _ws(tmp_path, _layout(extra))
    start = ws.head()
    before = {p.relative_to(ws.root).as_posix(): p.read_bytes() for p in ws.root.rglob("*")
              if p.is_file() and ".git" not in p.parts}
    pk = Packager()
    _orch, report, calls = _run(cfg, ws, pk)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "undone", rec
    assert rec.why == "the rebuilt artifacts lack 1 entry(ies) the original held (`extra.jar`)"
    assert rec.differences == ["lost: deliverable `extra.jar` of `APP/WEB`"]
    assert "layout-not-normalized" in report.flags and "layout-normalized" not in report.flags
    assert len(calls) == 1
    assert [m for m in report.manual_followups if rec.why in m] == [
        f"run aborted: {stop_reason('APP/WEB', rec.why)}"]                 # v2.1z-fc: the run stops there
    log = ws._git("log", "--format=%s", f"{start}..HEAD").stdout
    assert "normalize:" not in log                                  # the commit is gone with the undo
    for rel, data in before.items():
        assert (ws.root / rel).read_bytes() == data, rel
    listing = json.loads((Path(ws.run_dir) / "logs/asis-artifacts.json").read_text(encoding="utf-8"))
    assert any(e["source"] == "DEV/public_html/index.jsp" for e in listing["entries"])
    assert (Path(ws.run_dir) / "normalize/proof-artifacts.json").is_file()
    ev = [e["event"] for e in journal_events(ws)]
    assert "layout_normalize_undone" in ev and "replan" not in ev and ev.count("analyze") == 1


def test_mode_off_and_standard_layout_do_nothing(cfg, tmp_path):
    cfg.normalize.mode = "off"
    ws = _ws(tmp_path, _layout())
    pk = Packager()
    _orch, report, calls = _run(cfg, ws, pk)
    assert report.layout_normalization is None and pk.calls == ["legacy"] and len(calls) == 1
    assert "normalize:" not in ws._git("log", "--format=%s").stdout


def test_refused_when_a_class_source_declares_another_package(cfg, tmp_path):
    files = _layout()
    files["DEV/src/com/example/bill/Codes.java"] = "package com.other;\npublic class Codes { class In {} }\n"
    ws = _ws(tmp_path, files)
    _orch, report, calls = _run(cfg, ws, Packager())
    rec = report.layout_normalization
    assert rec is not None and rec.state == "refused" and "declares package `com.other`" in rec.why
    assert len(calls) == 1 and "layout-normalized" not in report.flags
    assert [m for m in report.manual_followups if rec.why in m] == [
        f"run aborted: {stop_reason('APP/WEB', rec.why)}"]                 # v2.1z-fc: the run stops there


def test_a_class_the_module_folder_holds_but_the_original_never_packaged_undoes(cfg, tmp_path):
    files = _layout()
    files["APP/WEB/src/main/java/com/example/bill/Old.java"] = "package com.example.bill;\nclass Old {}\n"
    ws = _ws(tmp_path, files)

    class WithOld(Packager):
        def __call__(self, tree, timeout_s, defines):
            out = super().__call__(tree, timeout_s, defines)
            if self.calls[-1] == "standard":           # default-compile switched on again compiles the stray class
                war = tree / "APP/WEB/target/bill.war"
                with zipfile.ZipFile(war, "a") as z:
                    z.writestr("WEB-INF/classes/com/example/bill/Old.class", b"O")
            return out
    _orch, report, calls = _run(cfg, ws, WithOld())
    rec = report.layout_normalization
    assert rec.state == "undone" and "added: class `com/example/bill/Old.class` of `APP/WEB`" in rec.differences
    assert rec.why == ("the module's own folders hold 1 file(s) the original build did not package "
                       "(`APP/WEB/src/main/java/com/example/bill/Old.java`): remove them or wire them into the build "
                       "and run again")
    assert (ws.root / "DEV/src/com/example/bill/Codes.java").is_file() and len(calls) == 1


def test_a_class_whose_bytes_change_undoes(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())

    class Changed(Packager):
        def __call__(self, tree, timeout_s, defines):
            out = super().__call__(tree, timeout_s, defines)
            if self.calls[-1] == "standard":
                war = tree / "APP/WEB/target/bill.war"
                entries = {}
                with zipfile.ZipFile(war) as z:
                    entries = {n: z.read(n) for n in z.namelist()}
                entries["WEB-INF/classes/com/example/bill/Codes.class"] = b"C2"
                war.write_bytes(_zip(entries))
            return out
    _orch, report, _calls = _run(cfg, ws, Changed())
    rec = report.layout_normalization
    assert rec.state == "undone"
    assert rec.why == "1 class(es) came out different from the original build (`com/example/bill/Codes.class`)"


def test_an_interrupt_during_the_proof_puts_the_tree_back_and_goes_on(cfg, tmp_path):
    import pytest
    ws = _ws(tmp_path, _layout())
    before = {p.relative_to(ws.root).as_posix(): p.read_bytes() for p in ws.root.rglob("*")
              if p.is_file() and ".git" not in p.parts}

    class Interrupt(Packager):
        def __call__(self, tree, timeout_s, defines):
            if self.calls:
                raise KeyboardInterrupt("SIGTERM")
            return super().__call__(tree, timeout_s, defines)
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()), asis_packager=Interrupt(),
                     analyzer=analyze_project)
    with pytest.raises(KeyboardInterrupt):
        orch.run()
    assert "normalize:" not in ws._git("log", "--format=%s").stdout and not ws.status_paths()
    for rel, data in before.items():
        assert (ws.root / rel).read_bytes() == data, rel
    ev = [e for e in journal_events(ws) if e["event"] == "layout_normalize_undone"]
    assert ev and ev[0]["why"] == "the run was interrupted"


def test_a_failure_while_moving_puts_the_tree_back(cfg, tmp_path, monkeypatch):
    from sbmig.loop import normalize_step
    ws = _ws(tmp_path, _layout())

    def half(orch, plan, edit):
        root = Path(orch.ws.root)
        m = plan.moved[0]
        (root / m.target).parent.mkdir(parents=True, exist_ok=True)
        (root / m.source).rename(root / m.target)
        raise OSError("disk full")
    monkeypatch.setattr(normalize_step, "_apply", half)
    _orch, report, calls = _run(cfg, ws, Packager())
    rec = report.layout_normalization
    assert rec.state == "undone" and rec.why == "the step failed (OSError: disk full)"
    assert "normalize:" not in ws._git("log", "--format=%s").stdout
    assert (ws.root / "DEV/src/com/example/bill/Codes.java").is_file() and len(calls) == 1


def test_no_time_for_the_second_build_moves_nothing(cfg, tmp_path, monkeypatch):
    from sbmig.loop.orchestrator import Orchestrator
    ws = _ws(tmp_path, _layout())
    limits = iter([600.0, 30.0])                     # the first as-is build had time, the proof would not
    monkeypatch.setattr(Orchestrator, "_packaging_time_limit", lambda self, pc: next(limits, 30.0))
    pk = Packager()
    _orch, report, _calls = _run(cfg, ws, pk)
    rec = report.layout_normalization
    assert rec.state == "undone" and rec.why == "no time was left to rebuild the as-is artifact"
    assert pk.calls == ["legacy"] and "normalize:" not in ws._git("log", "--format=%s").stdout


def test_a_backup_copy_of_a_class_does_not_win(cfg, tmp_path):
    files = _layout()
    files["DEV/backup/src/com/example/bill/Codes.java"] = "package com.example.bill;\npublic class Codes { old }\n"
    ws = _ws(tmp_path, files)
    _orch, report, _calls = _run(cfg, ws, Packager())
    rec = report.layout_normalization
    assert rec.state == "normalized", rec
    moved = {m["source"] for m in rec.moved}
    assert "DEV/src/com/example/bill/Codes.java" in moved and "DEV/backup/src/com/example/bill/Codes.java" not in moved
    assert "DEV/backup/src/com/example/bill/Codes.java" in rec.left["DEV"]


def test_a_stopped_run_says_that_a_complete_run_may_reorganise(cfg, tmp_path):
    from sbmig.core.models import Phase
    from sbmig.restructure.normalize import STOPPED_NOTE
    ws = _ws(tmp_path, _layout())
    pk = Packager()
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()), asis_packager=pk,
                     analyzer=analyze_project)
    report = orch.run(stop_after=Phase.PLAN)
    assert STOPPED_NOTE in report.plan.notes and pk.calls == [] and "layout-normalized" not in report.flags


def test_sources_the_original_build_did_not_compile_refuse_the_step(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())
    before = {p.relative_to(ws.root).as_posix(): p.read_bytes() for p in ws.root.rglob("*")
              if p.is_file() and ".git" not in p.parts}

    class NoClasses(Packager):
        def __call__(self, tree, timeout_s, defines):
            out = super().__call__(tree, timeout_s, defines)
            war = tree / "APP/WEB/target/bill.war"
            with zipfile.ZipFile(war) as z:
                entries = {n: z.read(n) for n in z.namelist() if not n.startswith("WEB-INF/lib/")}
            war.write_bytes(_zip(entries))                  # the old source level compiled nothing on this JDK
            return out
    pk = NoClasses()
    _orch, report, calls = _run(cfg, ws, pk)
    rec = report.layout_normalization
    assert rec.state == "refused", rec
    assert rec.why == ("the original build produced no class from `DEV/src` (1 source file(s)), so sbmig cannot tell "
                       "what the artifact needs from it; the module is left as it is")
    assert "hollow-reactor" in report.flags and "layout-normalized" not in report.flags
    assert pk.calls == ["legacy"] and len(calls) == 1
    for rel, data in before.items():
        assert (ws.root / rel).read_bytes() == data, rel


class Broken(Packager):
    """The as-is build that made the WAR but did not compile: no class in the WAR, a javac error in its log."""

    def __call__(self, tree, timeout_s, defines):
        out = super().__call__(tree, timeout_s, defines)
        war = tree / "APP/WEB/target/bill.war"
        with zipfile.ZipFile(war) as z:
            entries = {n: z.read(n) for n in z.namelist() if not n.startswith("WEB-INF/lib/")}
        war.write_bytes(_zip(entries))
        # the build's own log, as the real packager returns it
        return out[0], out[1], f"[ERROR] {tree}/DEV/src/com/example/bill/Codes.java:[2,8] cannot find symbol\n"


def test_a_refusal_never_shows_the_run_folder(cfg, tmp_path):
    cfg.normalize.uncompiled = False                 # the refusal of before v2.1z-eu
    ws = _ws(tmp_path, _layout())
    _orch, report, _calls = _run(cfg, ws, Broken())
    rec = report.layout_normalization
    assert rec.state == "refused" and "; first error: `DEV/src/com/example/bill/Codes.java:[2,8] cannot find symbol`;" \
        in rec.why and rec.why.endswith("make these sources compile on this JDK, then run again")
    run_dir = str(Path(ws.run_dir).resolve())
    md = (Path(ws.run_dir) / "report.md").read_text(encoding="utf-8")
    # 보고서 끝의 "Outputs" 목록은 운영자용 실행 폴더 경로라 뺀다. 정규화와 인수인계 줄만 본다
    lines = list(report.manual_followups) + [ln for ln in md.splitlines() if "layout" in ln or "normali" in ln]
    from sbmig.report.guide_ko import render_guide_ko
    lines += [ln for ln in render_guide_ko(report).splitlines() if "모듈 밖" in ln]
    assert lines and not [ln for ln in lines if run_dir in ln or str(ws.run_dir) in ln]


# v2.1z-eu: a project whose as-is build made the artifact but did not compile is normalised by the compiler's folder
def test_an_upload_that_did_not_compile_here_is_normalised(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())
    pk = Broken()
    _orch, report, calls = _run(cfg, ws, pk)
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert pk.calls == ["legacy", "standard"] and len(calls) == 2
    # the uncompiled source moved by its place under the compiler's source folder
    assert (ws.root / "APP/WEB/src/main/java/com/example/bill/Codes.java").is_file()
    assert {"source": "DEV/src/com/example/bill/Codes.java", "target": "APP/WEB/src/main/java/com/example/bill/Codes.java",
            "source_root": "DEV/src", "tail": "com/example/bill/Codes.java"} in rec.moved
    # the proof did not compare the classes: the second build compiled them, the first did not
    assert "class" not in rec.proof
    ev = next(e for e in journal_events(ws) if e["event"] == "layout_normalized")
    assert ev["uncompiled"] == 1
    assert ev["compile_error"] == "DEV/src/com/example/bill/Codes.java:[2,8] cannot find symbol"
    uc = [r for r in rec.removals if r.get("kind") == "uncompiled-sources"]
    assert uc == [{"kind": "uncompiled-sources", "label": "uncompiled sources", "what": "1 uncompiled sources",
                   "count": 1, "error": "DEV/src/com/example/bill/Codes.java:[2,8] cannot find symbol",
                   "files": ["DEV/src/com/example/bill/Codes.java"]}]
    line = ("layout normalized: the project as uploaded did not compile here (first error: "
            "`DEV/src/com/example/bill/Codes.java:[2,8] cannot find symbol`), so its 1 source file(s) were moved by "
            "the compiler's source folder and its classes were not compared; every other file of the artifact is "
            "the same; moved: `DEV/src/com/example/bill/Codes.java`")
    assert line in report.manual_followups
    assert "layout-normalized" in report.flags and "hollow-reactor" not in report.flags
    md = (Path(ws.run_dir) / "report.md").read_text(encoding="utf-8")
    assert ("The project as uploaded did not compile here (first error: `DEV/src/com/example/bill/Codes.java:[2,8] "
            "cannot find symbol`), so its 1 source file(s) were moved by the compiler's source folder and its classes "
            "were not compared; every other file of the artifact is the same.") in md
    assert str(Path(ws.run_dir).resolve()) not in "\n".join(report.manual_followups)


def test_the_setting_off_gives_the_refusal_of_before(cfg, tmp_path):
    cfg.normalize.uncompiled = False
    ws = _ws(tmp_path, _layout())
    pk = Broken()
    _orch, report, calls = _run(cfg, ws, pk)
    rec = report.layout_normalization
    assert rec.state == "refused" and pk.calls == ["legacy"] and len(calls) == 1
    assert rec.why == ("the original build did not compile 1 source file(s) on this JDK: "
                       "`DEV/src/com/example/bill/Codes.java`; first error: "
                       "`DEV/src/com/example/bill/Codes.java:[2,8] cannot find symbol`; sbmig cannot tell what the "
                       "artifact holds, so make these sources compile on this JDK, then run again")
    assert not [e for e in journal_events(ws) if e["event"] == "layout_normalized"]


def test_an_uncompiled_upload_whose_other_files_differ_is_kept_and_told(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())

    class BrokenAndChanged(Broken):
        def __call__(self, tree, timeout_s, defines):
            out = super().__call__(tree, timeout_s, defines)
            if "maven-antrun-plugin" not in (tree / "APP/WEB/pom.xml").read_text(encoding="utf-8"):
                war = tree / "APP/WEB/target/bill.war"
                with zipfile.ZipFile(war) as z:
                    entries = {n: z.read(n) for n in z.namelist()}
                entries["index.jsp"] = b"<html>other</html>"      # a page differs: the exemption is for classes only
                war.write_bytes(_zip(entries))
            return out
    _orch, report, _calls = _run(cfg, ws, BrokenAndChanged())
    rec = report.layout_normalization
    assert rec.state == "normalized", rec
    assert rec.differences == ["changed: page `index.jsp` of `APP/WEB`"] and "class" not in rec.proof
    assert "layout-differs" in report.flags
    text = "\n".join(report.manual_followups)
    assert "its classes were not compared; the other files of the artifact were compared, and what differs is told " \
           "separately; moved: `DEV/src/com/example/bill/Codes.java`" in text
    assert "every other file of the artifact is the same" not in text


def test_a_compile_error_without_files_to_account_for_changes_nothing(cfg, tmp_path):
    # the log has an error but every source has its class: the step runs as before, no uncompiled record
    ws = _ws(tmp_path, _layout())

    class ErrorInLog(Packager):
        def __call__(self, tree, timeout_s, defines):
            out = super().__call__(tree, timeout_s, defines)
            return out[0], out[1], "[WARNING] error: something unrelated\n"
    _orch, report, _calls = _run(cfg, ws, ErrorInLog())
    rec = report.layout_normalization
    assert rec.state == "normalized" and not [r for r in rec.removals if r.get("kind") == "uncompiled-sources"]
    ev = next(e for e in journal_events(ws) if e["event"] == "layout_normalized")
    assert "uncompiled" not in ev and "compile_error" not in ev


# v2.1z-eu third round: a listing whose war plugin removed files in a second build in the same copy moves nothing
WAR34_FAIL = ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-war-plugin:3.4.0:war (default-war) on "
              "project bill-web: Execution default-war of goal org.apache.maven.plugins:maven-war-plugin:3.4.0:war "
              "failed: Unable to load the mojo 'war'")
OUTDATED = ("[INFO] --- war:3.5.1:war (default-war) @ bill-web ---\n"
            "[INFO] deleting outdated resource WEB-INF/lib/vendor-a.jar\n"
            "[INFO] deleting outdated resource WEB-INF/lib/vendor-b.jar\n")


class SecondRung(Packager):
    """The first build stops in the pinned war plugin; the ladder unpins it and the second build in the same copy
    logs the outdated files the newer war plugin removed."""

    def __init__(self, text: str = OUTDATED, fail_first: bool = True):
        super().__init__()
        self.n, self.text, self.fail_first = 0, text, fail_first

    def __call__(self, tree, timeout_s, defines):
        self.n += 1
        if self.fail_first and self.n == 1:
            self.calls.append("failed")
            return False, WAR34_FAIL, WAR34_FAIL
        out = super().__call__(tree, timeout_s, defines)
        return out[0], out[1], self.text


def test_a_listing_with_files_the_newer_war_plugin_removed_moves_nothing(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())
    before = {p.relative_to(ws.root).as_posix(): p.read_bytes() for p in ws.root.rglob("*")
              if p.is_file() and ".git" not in p.parts}
    pk = SecondRung()
    _orch, report, calls = _run(cfg, ws, pk)
    rec = report.layout_normalization
    assert rec.state == "refused", rec
    assert rec.why == ("the upload was rebuilt here after its own build did not run on this JDK (another version of "
                       "`maven-war-plugin`); that build removed 2 file(s) other build steps had put into the web "
                       "application (`WEB-INF/lib/vendor-a.jar`, `WEB-INF/lib/vendor-b.jar`), so the as-is artifact is "
                       "not the one the project's own build makes")
    assert pk.calls == ["failed", "legacy"] and len(calls) == 1
    for rel, data in before.items():
        assert (ws.root / rel).read_bytes() == data, rel
    listing = json.loads((Path(ws.run_dir) / "logs/asis-artifacts.json").read_text(encoding="utf-8"))
    assert listing["outdated_deleted"] == {"count": 2, "names": ["WEB-INF/lib/vendor-a.jar",
                                                                 "WEB-INF/lib/vendor-b.jar"]}
    listed = [e for e in journal_events(ws) if e["event"] == "packaging_check" and e.get("state") == "listed"]
    assert listed[0]["outdated_deleted"] == 2
    from sbmig.report.i18n import tr_line
    ko = tr_line("ko", next(m for m in report.manual_followups if m.startswith("run aborted: ")))
    assert "다시 빌드했습니다(다른 버전으로 실행한 플러그인: `maven-war-plugin`)" in ko
    assert "`WEB-INF/lib/vendor-a.jar`, `WEB-INF/lib/vendor-b.jar`" in ko and "asis_java_home" not in ko


def test_the_same_line_in_a_single_build_records_nothing(cfg, tmp_path):
    # the project's own war plugin in one build: its own behaviour, the listing is used as before
    ws = _ws(tmp_path, _layout())
    _orch, report, _calls = _run(cfg, ws, SecondRung(fail_first=False))
    assert report.layout_normalization.state == "normalized"
    listing = json.loads((Path(ws.run_dir) / "normalize/asis-artifacts-first.json").read_text(encoding="utf-8"))
    assert "outdated_deleted" not in listing
    assert all("outdated_deleted" not in e for e in journal_events(ws) if e["event"] == "packaging_check")


def test_a_second_rung_without_the_line_records_nothing(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())
    _orch, report, _calls = _run(cfg, ws, SecondRung(text=""))
    assert report.layout_normalization.state == "normalized"


def test_a_module_joined_through_its_parent_is_no_candidate_but_keeps_its_files():
    """v2.1z-fl: such a module beside the web module must not make two; its own files are never moved into another."""
    from types import SimpleNamespace

    from sbmig.loop.normalize_step import joined_modules
    from sbmig.restructure.normalize import candidate_entries

    def orch(**g):
        return SimpleNamespace(_generated_root_record=lambda: g)
    mods = {"APP/WEB", "APP/BATCH", "APP/OPS/A"}
    assert joined_modules(orch(), mods) == set() == joined_modules(orch(modules=["APP"]), mods)
    skip = joined_modules(orch(modules=["APP", "APP/BATCH", "APP/OPS"], parent_only=["APP/BATCH", "APP/OPS"]), mods)
    assert skip == {"APP/BATCH", "APP/OPS/A"}
    assert joined_modules(orch(modules=["X", "X/APP"], parent_only=["X"]), {"X/APP/WEB"}) == set()
    entries = [{"kind": "class", "module": m, "source": s, "path": "A.class"} for m, s in (
        ("APP/WEB", "DEV/src/A.java"), ("APP/WEB", "APP/BATCH/src/B.java"), ("APP/BATCH", "DEV/batch/C.java"))]
    assert set(candidate_entries({"entries": entries}, mods)) == {"APP/WEB", "APP/BATCH"}
    assert candidate_entries({"entries": entries}, mods, skip=skip) == {"APP/WEB": entries[:1]}
