"""The port step on the real modules (docs/INTERFACES.md "v2.1z-dp"): `fixtures/projects/fw-convert-port` converted by
the real `convert_project` (real git, the real tree swap with the as-is view kept), then the real step through
`port_step.load_deps()` (real `recarry`, `sbmig.fwconvert.port`, `sbmig.port.ask`) with the fixture's replayed answers.
The build runner is a fake scripted per case; the framework's public signatures are not read (no JDK call). No Maven,
no network."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sbmig.analyze import analyze_project
from sbmig.core.workspace import Workspace
from sbmig.fix.client import make_llm_client
from sbmig.loop import convert as cv
from sbmig.loop import port_step
from sbmig.plan import build_plan
from sbmig.report.guide_ko import render_guide_ko
from sbmig.report.markdown import render_markdown

from .fakes import FakeBuildRunner, bad_build, compile_error, journal_events, ok_build
from .test_orchestrator import make_orch

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "fixtures" / "projects" / "fw-convert-port"
MYBATIS = "org.mybatis.spring.boot:mybatis-spring-boot-starter"
BOOT_JAVA = "deskApp-boot/src/main/java/com/example/desk"
PKG = "com.example.desk"


def _cfg(cfg, port: bool = True):
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = ["example-fw-core"]
    c.framework.mode = "convert"
    c.convert.versions = {MYBATIS: "9.9.9"}           # pinned: no repository lookup
    c.convert.port = port
    c.layout.module_dir = ""
    c.layout.boot_module = "{name}-boot"
    c.layout.comp_module = "{name}-back"
    c.layout.front_module = "{name}-front"
    c.layout.boot_as_is = "in-place"
    c.llm.provider = "fake"
    c.llm.base_url = f"replay:{FIXTURE / 'replay'}"
    c.llm.record_dir = None
    c.loop.max_llm_calls = 0
    return c


class Builds:
    """The fake build runner's answer per call: the verify build passes; a port build is decided by `port`."""

    def __init__(self, ws: Workspace, port):
        self.ws, self.port, self.labels = ws, port, []

    def __call__(self, w, call):
        label = str(call.get("label") or "")
        self.labels.append(label)
        if label.startswith("port"):
            return self.port(self, label)
        return ok_build(call.get("goal") or "compile")

    def text(self, rel: str) -> str | None:
        p = self.ws.root / rel
        return p.read_text(encoding="utf-8") if p.is_file() else None


def padstart_fails(b: Builds, label: str):
    """A build of the tree as javac would see it: the replayed first answer of InvoiceNumberer calls padStart."""
    rel = f"{BOOT_JAVA}/support/InvoiceNumberer.java"
    if "padStart" in (b.text(rel) or ""):
        return bad_build(compile_error(file=rel, msg="cannot find symbol", line=9), goal="clean package")
    return ok_build("clean package")


def _run(cfg, tmp_path: Path, port, *, port_on: bool = True, before=None):
    c = _cfg(cfg, port_on)
    ws = Workspace.from_input(FIXTURE, tmp_path / "out", run_id="t-port-real")
    builds = Builds(ws, port)
    orch = make_orch(c, ws, analyzer=analyze_project, planner=build_plan, build=FakeBuildRunner(ws, fn=builds),
                     llm=make_llm_client(c))
    orch._convert_version_lookup = lambda: None        # no network for a jar the local repository lacks
    real = port_step.load_deps

    def deps():
        d = real()
        d.signatures = lambda *a, **k: ""
        return d
    if before is not None:
        before(orch, ws)
    report = _with_deps(orch, deps)
    return orch, ws, report, builds


def _with_deps(orch, deps):
    old = port_step.load_deps
    port_step.load_deps = deps
    try:
        return orch.run()
    finally:
        port_step.load_deps = old


def _tries(ws):
    return [(e["name"].rsplit(".", 1)[1], e["n"], e["mode"], e["status"], e["why"])
            for e in journal_events(ws) if e.get("event") == "convert_port_try"]


def _events(ws, name):
    return [e for e in journal_events(ws) if e.get("event") == name]


def _port_commit(ws) -> str:
    for line in ws._git("log", "--format=%H %s").stdout.splitlines():
        sha, _, subject = line.partition(" ")
        if subject == cv.PORT_COMMIT:
            return sha
    return ""


MS = f"{BOOT_JAVA}/service/MaskingService.java"
SR = f"{BOOT_JAVA}/support/StatusReporter.java"
IN = f"{BOOT_JAVA}/support/InvoiceNumberer.java"
LH = f"{BOOT_JAVA}/web/LoginCheckHook.java"
MU = f"{BOOT_JAVA}/web/MaskedUserResolver.java"
TM = f"{BOOT_JAVA}/service/TextMask.java"


def test_the_replayed_port_is_applied_and_both_reports_say_so(cfg, tmp_path):
    orch, ws, report, builds = _run(cfg, tmp_path, padstart_fails)
    conv = report.conversion
    assert conv.port_status == "applied", (conv.port_status, conv.port_reason, conv.port_left, report.flags)
    assert report.success and cv.FLAG_PORTED in report.flags and builds.labels == ["verify", "port1", "port2"]
    assert conv.port == {"candidates": 6, "asked": 5, "ported": 4, "unlocked": 1, "left": 2, "builds": 2,
                         "llm_calls": 7, "beans": 5, "context_files": 1, "helpers": 1, "renamed": 1, "adapted": 0}
    assert _tries(ws) == [("MaskingService", 1, "port", "taken", ""), ("AuditBridge", 1, "port", "blocked", "blocked"),
                          ("InvoiceNumberer", 1, "port", "taken", ""),
                          ("StatusReporter", 1, "port", "refused", "still-uses-framework"),
                          ("StatusReporter", 2, "port", "taken", ""), ("LoginCheckHook", 1, "port", "taken", ""),
                          ("InvoiceNumberer", 2, "port", "taken", "")]
    statuses = {e["status"] for e in _events(ws, "convert_port_try")}
    assert statuses <= set(port_step.TRY_STATUSES)
    sha = _port_commit(ws)
    assert sha and conv.port_commit == sha
    files = set(ws._git("show", "--name-only", "--format=", sha).stdout.split())
    assert {MS, SR, IN, LH, MU, TM} <= files and all(f.startswith("deskApp-boot/") for f in files), files
    assert len(ws._git("log", "--format=%s").stdout.splitlines()) == len(
        set(ws._git("log", "--format=%H").stdout.splitlines()))
    assert [s for s in ws._git("log", "--format=%s").stdout.splitlines() if s == cv.PORT_COMMIT] == [cv.PORT_COMMIT]
    assert "padStart" not in (ws.root / IN).read_text(encoding="utf-8") and not ws.is_dirty()
    rows = {r["name"].rsplit(".", 1)[1]: r for r in conv.ported}
    assert rows["MaskingService"]["helpers"] == [TM] and len(rows["MaskingService"]["assumptions"]) == 2
    assert rows["LoginCheckHook"]["registration"] and rows["MaskedUserResolver"]["how"] == "renamed"
    assert [(r["name"].rsplit(".", 1)[1], r["why"]) for r in conv.port_left] == [
        ("AuditBridge", "blocked"), ("FileDropClient", "not-asked-masked")]
    assert "\n" not in conv.port_left[0]["note"] and len(conv.port_left[0]["note"]) <= 300
    assert not (ws.run_dir / "convert" / "asis").exists()
    [ev] = _events(ws, "convert_port")
    assert ev["status"] == "applied" and ev["commit"] == sha and ev["counts"] == conv.port
    assert [e["label"] for e in _events(ws, "convert_port_build")] == ["port1", "port2"]
    record = json.loads((ws.run_dir / "convert" / cv.CARRY_FILE).read_text(encoding="utf-8"))
    assert record["port"]["status"] == "applied" and f"{PKG}.service.MaskingService" in record["classes"]
    en = render_markdown(report, "en", cfg=orch.cfg)
    ko = render_guide_ko(report, orch.cfg)
    assert "Classes rewritten from the framework" in en and "프레임워크를 쓰던 클래스를 옮겨 쓴 결과" in ko
    for name in ("MaskingService", "StatusReporter", "InvoiceNumberer", "LoginCheckHook", "AuditBridge"):
        assert name in en and name in ko, name
    assert "<blocked>" not in en and "<file" not in en


def test_the_second_request_carries_the_as_is_source_the_previous_files_and_the_errors(cfg, tmp_path,
                                                                                       monkeypatch):
    from sbmig.port import ask as ask_mod
    seen = []
    real = ask_mod.ask

    def spy(llm, c, request, *, metadata):
        seen.append(request)
        return real(llm, c, request, metadata=metadata)
    monkeypatch.setattr(ask_mod, "ask", spy)
    _orch, ws, report, _builds = _run(cfg, tmp_path, padstart_fails)
    assert report.conversion.port_status == "applied"
    second = [r for r in seen if r.name == f"{PKG}.support.InvoiceNumberer"][1]
    assert second.mode == "port" and "padStart" not in second.source and "FwStrings" in second.source
    prev = [(f.path, f.text) for f in second.previous]
    assert prev and prev[0][0] == "com/example/desk/support/InvoiceNumberer.java" and "padStart" in prev[0][1]
    assert IN in second.problems[0] and "cannot find symbol" in second.problems[0]


def _blame_unclear(b: Builds, label: str):
    return bad_build(compile_error(file="deskApp-boot/pom.xml", msg="something else"), goal="clean package")


def test_a_failure_the_step_did_not_cause_rolls_back_and_runs_the_base_build(cfg, tmp_path):
    seen = {}

    def before(orch, ws):
        real = orch._convert_port

        def spy(report, stop_after):
            seen["head0"] = ws.head()
            return real(report, stop_after)
        orch._convert_port = spy
    orch, ws, report, builds = _run(cfg, tmp_path, _blame_unclear, before=before)
    conv = report.conversion
    assert (conv.port_status, conv.port_reason) == ("rolled-back", "build-unclear")
    assert builds.labels == ["verify", "port1", "port-base"] and report.success
    assert not _port_commit(ws) and not ws.is_dirty() and not (ws.root / MS).exists()
    assert ws._git("rev-parse", "HEAD").stdout.strip() != "" and conv.port_commit == ""
    assert {r["why"] for r in conv.port_left} == {"rolled-back", "blocked", "not-asked-masked"}
    assert not (ws.run_dir / "convert" / "asis").exists() and seen["head0"]


def test_a_third_failed_build_rolls_back(cfg, tmp_path):
    def always(b: Builds, label: str):
        if label == "port-base":
            return ok_build("clean package")
        for rel in (MS, SR, LH, IN):
            if b.text(rel) is not None:
                return bad_build(compile_error(file=rel, msg="cannot find symbol"), goal="clean package")
        return ok_build("clean package")
    orch, ws, report, builds = _run(cfg, tmp_path, always)
    conv = report.conversion
    assert (conv.port_status, conv.port_reason) == ("rolled-back", "build-failed"), conv.port_left
    assert builds.labels == ["verify", "port1", "port2", "port3", "port-base"] and conv.port["builds"] == 3
    assert not _port_commit(ws) and not ws.is_dirty() and report.success


def test_an_unconfirmed_port_is_named_first_in_both_reports(cfg, tmp_path):
    def before(orch, ws):
        def broken(sha):
            raise RuntimeError("the tree is locked")
        ws.revert_to = broken
    orch, ws, report, builds = _run(cfg, tmp_path, _blame_unclear, before=before)
    conv = report.conversion
    assert (conv.port_status, conv.port_reason) == ("unconfirmed", "rollback-failed")
    assert cv.FLAG_PORT_UNCONFIRMED in report.flags and not report.success and not report.build_passed
    head0 = ws._git("rev-parse", "HEAD~1").stdout.strip()
    line = cv.port_unconfirmed_line(head0)
    assert report.manual_followups[0] == line
    en = render_markdown(report, "en", cfg=orch.cfg)
    ko = render_guide_ko(report, orch.cfg)
    assert head0[:12] in en and head0[:12] in ko
    todo = ko.split("\n## 확인해 주세요\n", 1)[1]
    first_item = next(line for line in todo.splitlines() if line.startswith("1. "))
    assert head0[:12] in first_item, first_item


def test_with_the_switch_off_the_view_is_gone_after_the_commit_and_no_port_event(cfg, tmp_path):
    seen = {}

    def before(orch, ws):
        real = orch._convert_done

        def spy(report, *a, **k):
            seen["asis"] = (ws.run_dir / "convert" / "asis").exists()
            return real(report, *a, **k)
        orch._convert_done = spy
    orch, ws, report, builds = _run(cfg, tmp_path, padstart_fails, port_on=False, before=before)
    assert seen == {"asis": False} and report.success and builds.labels == ["verify"]
    assert not [e for e in journal_events(ws) if str(e.get("event", "")).startswith("convert_port")]
    assert report.conversion.port_status == "" and cv.FLAG_PORTED not in report.flags
