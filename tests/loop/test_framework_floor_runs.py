"""A framework project below the supported framework version is refused (`framework.min_supported_version`,
docs/INTERFACES.md "v2.1z-dn"): mode `convert` at intake before the conversion replaces the tree, every other run at
analysis after the framework evidence is complete; a converted run is not judged again; the remediation-only flow is
never judged; an unreadable version is not refused and one hand-over line says so; with the setting empty the journal
and the flags are those of a run without this check; a second analysis writes nothing twice."""
from __future__ import annotations

import copy
import logging
import re
import sys
import types
from pathlib import Path

import pytest

from sbmig.analyze import analyze_project
from sbmig.core.models import Phase
from sbmig.core.workspace import Workspace
from sbmig.report.i18n import tr_line
from sbmig.report.result_line import report_exit_code, report_result_line

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_intake_convert import MYBATIS, FakePipeline
from .test_orchestrator import make_orch

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
FW = "com.example.fw:example-fw-core"
REASON = ("the project uses the Example framework 1.0.0 (direct: pom.xml); Example framework projects are supported "
          "from version 2 — raise the framework to 2 or later and submit again (framework.min_supported_version)")
REASON_KO = ("이 프로젝트가 쓰는 Example 프레임워크 버전(1.0.0)은 지원하지 않습니다. 2 버전부터 지원합니다. 프레임워크를 2 "
             "버전 이상으로 올린 뒤 다시 신청해 주세요.")
FIRST = ("framework version not supported: Example framework below version 2 found at: "
         "com.example.fw:example-fw-core 1.0.0 (direct: pom.xml)")
FIRST_KO = "지원하는 버전(2 버전 이상)보다 낮은 Example 프레임워크를 찾은 곳: com.example.fw:example-fw-core 1.0.0 (직접 선언: pom.xml)"
UNKNOWN_HEAD = "framework version not judged: the Example framework version could not be read"
UNKNOWN = (f"{UNKNOWN_HEAD} at: com.example.fw:example-fw-core ${{fw.version}} (direct: pom.xml; not a plain version), "
           "so whether it is supported (version 2 or later) was not judged")


def _unknown(report) -> list[str]:
    return [m for m in report.manual_followups if m.startswith(UNKNOWN_HEAD)]


def _pom(version: str, extra: str = "") -> str:
    return (f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>shop</artifactId>"
            f"<version>1.0</version><packaging>war</packaging>{extra}<dependencies><dependency>"
            "<groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId>"
            f"<version>{version}</version></dependency></dependencies></project>\n")


def _files(version: str, **more: str) -> dict[str, str]:
    return {"pom.xml": _pom(version), ".gitignore": "target/\n",
            "src/main/java/com/example/A.java": "package com.example;\nclass A {}\n", **more}


def _ws(tmp_path: Path, files: dict[str, str], name: str = "a") -> Workspace:
    src = tmp_path / name / "shop"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return Workspace.from_input(src, tmp_path / f"out-{name}", run_id="t-run")


def _cfg(cfg, floor: str = "2", **fw):
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = ["example-fw-core"]
    c.framework.min_supported_version = floor
    for k, v in fw.items():
        setattr(c.framework, k, v)
    c.convert.versions = {MYBATIS: "3.0.5"}
    return c


def _run(cfg, ws, **run_kw):
    calls: list[dict] = []

    def build(w, call):
        calls.append(call)
        return ok_build()
    orch = make_orch(cfg, ws, analyzer=analyze_project, build=FakeBuildRunner(ws, fn=build))
    return orch, orch.run(**run_kw), calls


def _events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


@pytest.fixture()
def pipeline(monkeypatch):
    def install(convertible=True) -> FakePipeline:
        fake = FakePipeline(None, None, convertible)
        mod = types.ModuleType("sbmig.fwconvert.pipeline")
        mod.convert_project = fake.convert_project  # type: ignore[attr-defined]
        mod.has_convertible = fake.has_convertible  # type: ignore[attr-defined]
        mod.convertible_summary = fake.convertible_summary  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "sbmig.fwconvert.pipeline", mod)
        return fake
    return install


# ------------------------------------------------------------------------------------------------ at analysis
@pytest.mark.parametrize("mode", ["reduced", "upgrade"])
def test_a_project_below_the_floor_is_refused_at_analysis(cfg, tmp_path, mode, caplog):
    c = _cfg(cfg)
    c.upgrade.min_version = c.upgrade.version = "2.0.0"
    ws = _ws(tmp_path, _files("1.0.0"))
    with caplog.at_level(logging.INFO):
        orch, report, calls = _run(c, ws, framework_mode=mode)
    assert {"aborted", "framework-version-unsupported"} <= set(report.flags)
    assert report_exit_code(report) == 3 and calls == []                    # no build, no LLM
    line = report_result_line(report)
    assert "exit=3" in line and "llm=0" in line and "framework-version-unsupported" in line.split("attn=")[1]
    assert orch.abort_reason == REASON and f"run aborted: {REASON}" in report.manual_followups
    assert report.manual_followups[0] == FIRST
    assert report.handover.from_here[0] == FIRST
    # a refused run is never marked a framework run
    assert not [m for m in report.manual_followups if "JDK 21과 Jakarta만 적용했고" in m]
    assert "framework-project" not in report.flags and not _events(ws, "framework_project")
    assert "scope=" not in line and report.handover.from_here == [FIRST, f"run aborted: {REASON}"]
    ev = _events(ws, "framework_floor")
    assert len(ev) == 1 and ev[0]["result"] == "below" and ev[0]["checked"] == "analysis"
    assert ev[0]["floor"] == "2" and ev[0]["lowest"] == "1.0.0"
    assert ev[0]["items"] == [{"artifact": FW, "version": "1.0.0", "source": "direct", "where": "pom.xml"}]
    assert not _events(ws, "plan") and not _events(ws, "rewrite") and not _events(ws, "build")
    errors = [r for r in caplog.records if r.levelno == logging.ERROR and "framework floor (analysis): below" in r.message]
    assert len(errors) == 1
    assert tr_line("ko", REASON) == REASON_KO
    assert tr_line("ko", FIRST) == FIRST_KO


def test_at_or_above_the_floor_differs_only_by_the_event_and_the_info_line(cfg, tmp_path, caplog):
    ws_on, ws_off = _ws(tmp_path, _files("2.0.0"), "on"), _ws(tmp_path, _files("2.0.0"), "off")
    with caplog.at_level(logging.INFO):
        _, on, _ = _run(_cfg(cfg), ws_on, framework_mode="reduced")
    _, off, _ = _run(_cfg(cfg, floor=""), ws_off, framework_mode="reduced")
    names_on = [e["event"] for e in journal_events(ws_on)]
    names_off = [e["event"] for e in journal_events(ws_off)]
    assert [n for n in names_on if n != "framework_floor"] == names_off and names_on.count("framework_floor") == 1
    assert on.flags == off.flags and on.manual_followups == off.manual_followups
    assert report_result_line(on).split(" run=")[1] == report_result_line(off).split(" run=")[1]
    ev = _events(ws_on, "framework_floor")[0]
    assert ev["result"] == "ok" and ev["lowest"] == "2.0.0"
    infos = [r for r in caplog.records if "framework floor (analysis): ok" in r.message]
    assert len(infos) == 1 and infos[0].levelno == logging.INFO


def test_the_setting_empty_writes_nothing(cfg, tmp_path, caplog):
    ws = _ws(tmp_path, _files("1.0.0"))
    with caplog.at_level(logging.DEBUG):
        _, report, calls = _run(_cfg(cfg, floor=""), ws, framework_mode="reduced")
    assert not _events(ws, "framework_floor") and "framework-version-unsupported" not in report.flags
    assert report_exit_code(report) == 0 and calls
    assert not [r for r in caplog.records if "framework floor" in r.message]


def test_no_framework_artifacts_means_no_check(cfg, tmp_path):
    c = _cfg(cfg)
    c.framework.artifacts = []
    ws = _ws(tmp_path, _files("1.0.0"))
    _, report, _ = _run(c, ws, framework_mode="reduced")
    assert not _events(ws, "framework_floor") and "aborted" not in report.flags


def test_an_unreadable_version_is_not_refused_and_one_line_says_so(cfg, tmp_path):
    ws = _ws(tmp_path, _files("${fw.version}"))
    _, report, calls = _run(_cfg(cfg), ws, framework_mode="reduced")
    assert "aborted" not in report.flags and "framework-version-unsupported" not in report.flags and calls
    assert report.manual_followups.count(UNKNOWN) == 1
    assert tr_line("ko", UNKNOWN) == ("Example 프레임워크 버전을 확인하지 못한 곳: com.example.fw:example-fw-core "
                                      "${fw.version} (직접 선언: pom.xml; 버전 숫자로 읽을 수 없는 값). 그래서 지원하는 "
                                      "버전(2 버전 이상)인지 판단하지 않았습니다.")
    ev = _events(ws, "framework_floor")
    assert len(ev) == 1 and ev[0]["result"] == "unknown" and ev[0]["lowest"] is None


def test_a_project_without_the_framework_is_not_found(cfg, tmp_path):
    files = _files("1.0.0")
    files["pom.xml"] = files["pom.xml"].replace("example-fw-core", "other-lib")
    ws = _ws(tmp_path, files)
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="reduced")
    ev = _events(ws, "framework_floor")
    assert [e["result"] for e in ev] == ["not-found"] and ev[0]["items"] == [] and "aborted" not in report.flags


def test_the_lowest_module_refuses_a_reactor(cfg, tmp_path):
    root = (f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>shop</artifactId>"
            "<version>1.0</version><packaging>pom</packaging><modules><module>web</module><module>batch</module>"
            "</modules></project>\n")
    files = {"pom.xml": root, ".gitignore": "target/\n",
             "web/pom.xml": _pom("2.0.0").replace("<artifactId>shop</artifactId>", "<artifactId>shop-web</artifactId>"),
             "batch/pom.xml": _pom("1.0.0").replace("<artifactId>shop</artifactId>",
                                                    "<artifactId>shop-batch</artifactId>")}
    ws = _ws(tmp_path, files)
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="reduced")
    assert "framework-version-unsupported" in report.flags
    assert "(direct: batch/pom.xml)" in report.manual_followups[0] and "web/pom.xml" not in report.manual_followups[0]


def test_the_remediation_flow_is_never_judged(cfg, tmp_path):
    ws = _ws(tmp_path, _files("1.0.0"))
    _, report, _ = _run(_cfg(cfg), ws, flow="remediation")
    assert not _events(ws, "framework_floor") and "framework-version-unsupported" not in report.flags


def test_a_second_analysis_writes_once(cfg, tmp_path, caplog):
    """The analysis runs again after the layout normalisation on a report restored to its state before the first
    analysis: same answer, one journal event, one log line, the line once on the report."""
    ws = _ws(tmp_path, _files("${fw.version}"))
    orch = make_orch(_cfg(cfg), ws, analyzer=analyze_project, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build()))
    report = orch.run(stop_after=Phase.INTAKE, framework_mode="reduced")
    orch.report = report
    with caplog.at_level(logging.INFO):
        assert orch._step_analyze(report, None)
        snap = orch._pre_analyze
        for name in type(report).model_fields:
            setattr(report, name, copy.deepcopy(getattr(snap, name)))
        assert not _unknown(report)
        assert orch._step_analyze(report, None)
    assert len(_unknown(report)) == 1
    assert len(_events(ws, "framework_floor")) == 1
    assert len([r for r in caplog.records if "framework floor (analysis)" in r.message]) == 1


def test_a_second_analysis_of_a_refused_answer_refuses_again_without_a_second_event(cfg, tmp_path):
    ws = _ws(tmp_path, _files("1.0.0"))
    orch = make_orch(_cfg(cfg), ws, analyzer=analyze_project, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build()))
    report = orch.run(stop_after=Phase.INTAKE, framework_mode="reduced")
    orch.report = report
    assert not orch._step_analyze(report, None)
    assert not orch._step_analyze(report, None)
    assert len(_events(ws, "framework_floor")) == 1
    assert report.manual_followups.count(FIRST) == 1 and report.flags.count("framework-version-unsupported") == 1


# ------------------------------------------------------------------------------------------------ mode convert
def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and ".git" not in p.relative_to(root).parts}


def test_convert_refuses_at_intake_before_the_conversion(cfg, tmp_path, pipeline):
    fake = pipeline()
    ws = _ws(tmp_path, _files("1.0.0", **{"svc/order.xml": "<service id='order'/>\n"}))
    before = _snapshot(ws.root)
    orch, report, calls = _run(_cfg(cfg), ws, framework_mode="convert")
    assert {"aborted", "framework-version-unsupported"} <= set(report.flags) and report_exit_code(report) == 3
    assert fake.calls == [] and fake.checked == [] and calls == []
    assert not _events(ws, "framework_converted") and not _events(ws, "effective_depmgmt")
    ev = _events(ws, "framework_floor")
    assert len(ev) == 1 and ev[0]["checked"] == "intake" and ev[0]["result"] == "below"
    after = {k: v for k, v in _snapshot(ws.root).items() if k != ".gitignore"}
    assert after == {k: v for k, v in before.items() if k != ".gitignore"}
    assert not (ws.run_dir / "convert" / "asis").exists()
    assert report.project_name == "shop" and orch.abort_reason == REASON
    assert report.handover.from_here[:2] == [FIRST, f"run aborted: {REASON}"]


def test_convert_passes_at_intake_then_nothing_to_convert_and_analysis_refuses(cfg, tmp_path, pipeline):
    """Intake reads the build's poms only (no framework declared: not-found); the analysis also sees the framework
    jar in the tree, which decides because Maven knows no framework item at all. `convert.force: never` keeps the
    chosen run from converting a tree without framework files (docs/INTERFACES.md "v2.1z-dq")."""
    pipeline(convertible=False)
    files = _files("1.0.0")
    files["pom.xml"] = files["pom.xml"].replace("example-fw-core", "other-lib")
    ws = _with_jar(tmp_path, files, "conv-jar")
    c = _cfg(cfg)
    c.convert.force = "never"
    _, report, calls = _run(c, ws, framework_mode="convert")
    assert "framework-version-unsupported" in report.flags and calls == []
    ev = _events(ws, "framework_floor")
    assert len(ev) == 1 and ev[0]["checked"] == "analysis" and ev[0]["lowest"] == "1.0.0"
    assert _events(ws, "framework_convert_skipped")


def test_a_converted_run_is_not_judged_at_analysis(cfg, tmp_path, pipeline):
    fake = pipeline()
    ws = _ws(tmp_path, _files("2.0.0", **{"svc/order.xml": "<service id='order'/>\n"}))
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="convert")
    assert fake.calls and "framework-converted" in report.flags and "aborted" not in report.flags
    ev = _events(ws, "framework_floor")
    assert len(ev) == 1 and ev[0]["checked"] == "intake" and ev[0]["result"] == "ok"


def test_a_converted_run_with_an_unreadable_version_says_so_once(cfg, tmp_path, pipeline):
    pipeline()
    ws = _ws(tmp_path, _files("${fw.version}", **{"svc/order.xml": "<service id='order'/>\n"}))
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="convert")
    assert "framework-converted" in report.flags and len(_unknown(report)) == 1
    ev = _events(ws, "framework_floor")
    assert [(e["checked"], e["result"]) for e in ev] == [("intake", "unknown")]


# ------------------------------------------------------------------------------------------------ which items decide
def _module_pom(aid: str, version: str) -> str:
    return _pom(version).replace("<artifactId>shop</artifactId>", f"<artifactId>{aid}</artifactId>")


def test_a_pom_outside_the_build_is_not_judged(cfg, tmp_path):
    """A reactor at the floor plus an unlinked legacy pom (its own artifactId, not a stray copy) below it: before,
    the analyzer's evidence held the legacy pom and the run was refused; only the poms of the build count."""
    root = (f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>shop</artifactId>"
            "<version>1.0</version><packaging>pom</packaging><modules><module>web</module></modules></project>\n")
    files = {"pom.xml": root, ".gitignore": "target/\n", "web/pom.xml": _module_pom("shop-web", "2.0.0"),
             "legacy/pom.xml": _module_pom("legacy-app", "1.0.0")}
    ws = _ws(tmp_path, files)
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="reduced")
    project = _events(ws, "framework_project")[0]
    assert any(e["where"] == "legacy/pom.xml" for e in project["evidence"])      # the analyzer still sees it
    ev = _events(ws, "framework_floor")
    assert [e["result"] for e in ev] == ["ok"] and [i["where"] for i in ev[0]["items"]] == ["web/pom.xml"]
    assert "aborted" not in report.flags and not [m for m in report.manual_followups if "framework version" in m]


LIB = "src/main/webapp/WEB-INF/lib/example-fw-core-1.0.0.jar"


def _with_jar(tmp_path: Path, files: dict[str, str], name: str) -> Workspace:
    ws = _ws(tmp_path, files, name)
    target = ws.root / LIB
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(_stand_in_jar())
    return ws


def _stand_in_jar() -> bytes:
    """A jar named like the framework core whose pom.properties says 1.0.0 (the analyzer reads its coordinates)."""
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
        z.writestr("META-INF/maven/com.example.fw/example-fw-core/pom.properties",
                   "groupId=com.example.fw\nartifactId=example-fw-core\nversion=1.0.0\n")
        z.writestr("com/example/fw/Fw.class", b"\xca\xfe\xba\xbe")
    return buf.getvalue()


def test_a_stale_jar_beside_a_supported_pom_does_not_refuse(cfg, tmp_path):
    """Before, a jar whose g:a the pom also declares was bundled evidence and its 1.0.0 refused the project."""
    ws = _with_jar(tmp_path, _files("2.0.0"), "jar-ok")
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="reduced")
    ev = _events(ws, "framework_floor")
    assert [e["result"] for e in ev] == ["ok"] and ev[0]["lowest"] == "2.0.0"
    assert {i["source"] for i in ev[0]["items"]} == {"direct", "bundled"}          # the jar is still listed
    assert "aborted" not in report.flags


def test_only_the_jar_below_the_floor_refuses_and_names_it(cfg, tmp_path):
    files = _files("2.0.0")
    files["pom.xml"] = files["pom.xml"].replace("example-fw-core", "other-lib")
    ws = _with_jar(tmp_path, files, "jar-only")
    orch, report, _ = _run(_cfg(cfg), ws, framework_mode="reduced")
    ev = _events(ws, "framework_floor")
    assert [e["result"] for e in ev] == ["below"] and ev[0]["items"][0]["source"] == "bundled"
    assert orch.abort_reason.startswith(
        f"the project holds a jar of the Example framework 1.0.0 that no pom declares ({LIB}); ")
    assert f"(bundled: {LIB})" in report.manual_followups[0]


# ------------------------------------------------------------------------------------------------ what the requester reads
def _guide_parts(text: str) -> tuple[list[str], list[str]]:
    heads = [ln for ln in text.splitlines() if ln.startswith("## ")]
    check = text.split("## 확인해 주세요", 1)[1].split("\n## ", 1)[0]
    items = [ln for ln in check.splitlines() if re.match(r"^\d+\. ", ln)]
    return heads, items


def test_both_refusal_paths_read_the_same(cfg, tmp_path, pipeline):
    from sbmig.report.guide_ko import render_guide_ko
    pipeline()
    files = _files("1.0.0", **{"src/main/webapp/index.jsp": '<%@ page import="javax.servlet.http.HttpSession" %>\n',
                               "svc/order.xml": "<service id='order'/>\n"})
    _, at_analysis, _ = _run(_cfg(cfg), _ws(tmp_path, files, "ana"), framework_mode="reduced")
    _, at_intake, _ = _run(_cfg(cfg), _ws(tmp_path, files, "int"), framework_mode="convert")
    g1, g2 = render_guide_ko(at_analysis), render_guide_ko(at_intake)
    assert _guide_parts(g1) == _guide_parts(g2)
    heads, items = _guide_parts(g1)
    assert heads == ["## 확인해 주세요", "## 참고"] and len(items) == 2
    assert items[0].startswith("1. **실행 중단** — ") and items[1] == f"2. {FIRST_KO}"
    for g in (g1, g2):
        assert "적용합니다" not in g and "JSP" not in g and "범위:" not in g
    assert report_result_line(at_analysis).endswith("attn=aborted,framework-version-unsupported")
    assert report_result_line(at_intake).endswith("attn=aborted,framework-version-unsupported")


# ------------------------------------------------------------------------------------------------ what the pom text cannot tell
PROP = "<properties><fw.version>1.0.0</fw.version></properties>"
PROFILE = ("<profiles><profile><id>new</id><activation><activeByDefault>true</activeByDefault></activation>"
           "<properties><fw.version>2.0.0</fw.version></properties></profile></profiles>")
OTHER_PROFILE = ("<profiles><profile><id>x</id><properties><other.version>3</other.version></properties>"
                 "<dependencies><dependency><groupId>org.x</groupId><artifactId>other</artifactId><version>3</version>"
                 "</dependency></dependencies></profile></profiles>")
SVC = {"svc/order.xml": "<service id='order'/>\n"}


def _prop_files(extra: str, **more: str) -> dict[str, str]:
    files = _files("${fw.version}", **more)
    files["pom.xml"] = _pom("${fw.version}", extra)
    return files


def test_convert_with_a_profile_that_can_change_the_version_converts_and_says_so(cfg, tmp_path, pipeline):
    fake = pipeline()
    ws = _ws(tmp_path, _prop_files(PROP + PROFILE, **SVC), "profile")
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="convert")
    assert fake.calls and "framework-converted" in report.flags and "aborted" not in report.flags
    assert len(_unknown(report)) == 1
    ev = _events(ws, "framework_floor")
    assert [(e["checked"], e["result"]) for e in ev] == [("intake", "unknown")]
    assert ev[0]["items"] == [{"artifact": FW, "version": "1.0.0", "source": "direct", "where": "pom.xml",
                               "why": "a <profile> sets ${fw.version}"}]


def test_reduced_with_that_profile_and_no_capture_is_unknown_not_refused(cfg, tmp_path):
    """Without the as-is capture (fake Maven) the analysis falls back to the pom text and the same rule holds; with
    real Maven the capture gives 2.0.0 and the answer is ok."""
    ws = _ws(tmp_path, _prop_files(PROP + PROFILE), "profile-r")
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="reduced")
    assert "aborted" not in report.flags and len(_unknown(report)) == 1
    assert [e["result"] for e in _events(ws, "framework_floor")] == ["unknown"]


@pytest.mark.parametrize("name,extra,more", [
    ("plain-property", PROP, {}),
    ("other-profile", PROP + OTHER_PROFILE, {}),
    ("other-config", PROP, {".mvn/maven.config": "-Dother.version=3\n-DskipTests\n"}),
])
def test_convert_still_refuses_a_plain_below_floor_project(cfg, tmp_path, pipeline, name, extra, more):
    fake = pipeline()
    ws = _ws(tmp_path, _prop_files(extra, **SVC, **more), name)
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="convert")
    assert "framework-version-unsupported" in report.flags and fake.calls == []
    ev = _events(ws, "framework_floor")
    assert [(e["checked"], e["result"]) for e in ev] == [("intake", "below")] and "why" not in ev[0]["items"][0]


def test_a_range_beside_a_stale_jar_is_unknown(cfg, tmp_path):
    ws = _with_jar(tmp_path, _files("[1.0,3.0)"), "range-jar")
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="reduced")
    assert "aborted" not in report.flags and len(_unknown(report)) == 1
    # the line names what could not be read, as written
    assert "at: com.example.fw:example-fw-core [1.0,3.0) (direct: pom.xml; not a plain version), so" in _unknown(report)[0]
    ev = _events(ws, "framework_floor")
    assert [e["result"] for e in ev] == ["unknown"] and {i["source"] for i in ev[0]["items"]} == {"direct", "bundled"}


def test_a_test_scoped_declaration_alone_is_not_found(cfg, tmp_path):
    files = _files("1.0.0")
    files["pom.xml"] = files["pom.xml"].replace("<version>1.0.0</version>", "<version>1.0.0</version><scope>test</scope>")
    ws = _ws(tmp_path, files, "test-scope")
    _, report, _ = _run(_cfg(cfg), ws, framework_mode="reduced")
    assert "aborted" not in report.flags and [e["result"] for e in _events(ws, "framework_floor")] == ["not-found"]
