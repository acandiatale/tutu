"""The packaging check inside a run: the as-is side at intake in a copy of the tree (one package call, the listing in
`logs/asis-artifacts.json`, the copy deleted), the comparison after the last build, the record `report.packaging`, the
flag `packaged-content-missing` as an attention code, and a verdict that never changes because of it."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from sbmig.analyze.packaged import SKIP_WHYS, UNKNOWN_HEADS, UNKNOWN_NO_TIME, UNKNOWN_TRIAL_BUILD
from sbmig.core.models import PackagingCheck, Phase
from sbmig.core.workspace import Workspace
from sbmig.report.result_line import attention_codes, report_exit_code

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_orchestrator import make_orch

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _pom(aid: str, packaging: str, body: str = "") -> str:
    return (f'<?xml version="1.0"?><project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>'
            f"<artifactId>{aid}</artifactId><version>1.0</version><packaging>{packaging}</packaging>{body}</project>")


WAR_BODY = "<build><finalName>orders-web</finalName><sourceDirectory>src</sourceDirectory></build>"
LAYOUT = {".gitignore": "target/\n",
          "pom.xml": _pom("orders", "pom", "<modules><module>APP</module></modules>"),
          "APP/pom.xml": _pom("orders-all", "pom", "<modules><module>../DEV</module></modules>"),
          "DEV/pom.xml": _pom("orders-web", "war", WAR_BODY),
          "DEV/src/com/example/A.java": "class A {}",
          "DEV/src/app.properties": "a=1",
          "DEV/WebContent/index.jsp": "<%= 1 %>",
          "DEV/target/stale-upload.jar": "uploaded build output"}
STANDARD = {".gitignore": "target/\n", "pom.xml": _pom("demo", "war"),
            "src/main/java/com/example/A.java": "class A {}"}


def _zip(entries: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in entries.items():
            z.writestr(k, v)
    return buf.getvalue()


ASIS_WAR = {"WEB-INF/classes/com/example/A.class": "A", "WEB-INF/classes/app.properties": "a=1",
            "WEB-INF/web.xml": "<web-app/>", "index.jsp": "<%= 1 %>"}


def _ws(tmp_path: Path, files: dict[str, str]) -> Workspace:
    src = tmp_path / "src" / "proj"
    for rel, text in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    w = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    w.git_init()
    return w


class Packager:
    """Stands in for the as-is `package`: writes the WAR into the copy it is given."""

    def __init__(self, ok: bool = True, entries: dict[str, str] | None = None, line: str = "",
                 failures: list[str] | None = None):
        self.ok, self.entries, self.line = ok, entries if entries is not None else ASIS_WAR, line
        self.failures = list(failures or [])          # Maven outputs of the first calls, which fail
        self.calls: list[tuple[Path, float]] = []
        self.defines: list[list[str]] = []
        self.poms: list[str] = []
        self.seen: list[str] = []

    def __call__(self, tree: Path, timeout_s: float, defines: list[str]):
        self.calls.append((tree, timeout_s))
        self.defines.append(list(defines))
        self.seen = sorted(p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_file())
        self.poms.append((tree / "DEV/pom.xml").read_text(encoding="utf-8"))
        ok = self.ok if not self.failures else False
        if ok:
            (tree / "DEV/target").mkdir(parents=True, exist_ok=True)
            (tree / "DEV/target/orders-web.war").write_bytes(_zip(self.entries))
            _compiled(tree / "DEV/target/classes", self.entries)
            return True, "", ""
        text = self.failures.pop(0) if self.failures else ""
        return False, self.line or text.splitlines()[-1] if (self.line or text) else "", text


def _compiled(out: Path, entries: dict[str, str]) -> None:
    """Writes what javac wrote: the WAR's classes in the module's output folder (the as-is build ran there)."""
    for name, data in entries.items():
        if name.startswith("WEB-INF/classes/") and name.endswith(".class"):
            f = out / name[len("WEB-INF/classes/"):]
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(data, encoding="utf-8")


def _result_build(entries: dict[str, str]):
    def fn(ws, call):
        if call["label"].startswith("verify"):
            (ws.root / "DEV/target").mkdir(parents=True, exist_ok=True)
            (ws.root / "DEV/target/orders-web.war").write_bytes(_zip(entries))
        return ok_build()
    return fn


def _run(cfg, ws, packager, result_entries, **kw):
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=_result_build(result_entries)), asis_packager=packager)
    return orch, orch.run(**kw)


def test_missing_content_is_recorded_flagged_and_the_verdict_stays(cfg, tmp_path):
    ws = _ws(tmp_path, LAYOUT)
    pk = Packager()
    result = {k: v for k, v in ASIS_WAR.items() if k != "index.jsp"}
    _orch, report = _run(cfg, ws, pk, result)
    rec = report.packaging
    assert rec is not None and rec.state == "missing" and rec.mode == "auto"
    assert "APP/pom.xml: <module> ../DEV leaves its folder" in rec.evidence
    assert "DEV/pom.xml: <sourceDirectory> src" in rec.evidence
    assert rec.counts["page"] == {"asis": 1, "found": 0, "missing": 1}
    assert rec.counts["class"]["missing"] == 0 and rec.counts["descriptor"]["missing"] == 0
    assert [(m.kind, m.path, m.module, m.source) for m in rec.missing] == [
        ("page", "index.jsp", "DEV", "DEV/WebContent/index.jsp")]
    assert rec.asis_artifacts == ["DEV/target/orders-web.war"] and rec.result_artifacts == ["DEV/target/orders-web.war"]
    assert "packaged-content-missing" in report.flags
    assert report.build_passed is True
    assert "packaged-content-missing" in attention_codes(flags=report.flags, exit_code=report_exit_code(report))
    # never a verdict: the same run with the check off ends the same way
    cfg.packaging_check.mode = "off"
    ws_off = _ws(tmp_path / "off", LAYOUT)
    _o, off = _run(cfg, ws_off, Packager(), result)
    assert (off.success, report_exit_code(off), off.build_passed) == (
        report.success, report_exit_code(report), report.build_passed)
    assert set(report.flags) - set(off.flags) == {"packaged-content-missing"}
    # one package call on a copy under the run folder, without .git and without the uploaded target/
    assert len(pk.calls) == 1
    tree = pk.calls[0][0]
    assert tree.is_relative_to(Path(ws.run_dir)) and not tree.is_relative_to(ws.root)
    assert "DEV/target/stale-upload.jar" not in pk.seen and not any(s.startswith(".git/") for s in pk.seen)
    assert "DEV/src/app.properties" in pk.seen and "pom.xml" in pk.seen
    assert not (Path(ws.run_dir) / "packaging-asis").exists()               # the copy is gone
    listing = json.loads((Path(ws.run_dir) / "logs" / "asis-artifacts.json").read_text(encoding="utf-8"))
    assert {e["path"] for e in listing["entries"]} == {"com/example/A.class", "app.properties", "WEB-INF/web.xml",
                                                       "index.jsp"}
    ev = [e for e in journal_events(ws) if e["event"] == "packaging_check"]
    assert [(e["side"], e["state"]) for e in ev] == [("asis", "started"), ("asis", "listed"), ("result", "missing")]


def test_same_content_is_ok_and_not_flagged(cfg, tmp_path):
    ws = _ws(tmp_path, LAYOUT)
    _orch, report = _run(cfg, ws, Packager(), dict(ASIS_WAR))
    assert report.packaging is not None and report.packaging.state == "ok"
    assert "packaged-content-missing" not in report.flags


def test_standard_layout_is_skipped_without_a_build(cfg, tmp_path):
    ws = _ws(tmp_path, STANDARD)
    pk = Packager()
    _orch, report = _run(cfg, ws, pk, {})
    assert report.packaging is not None
    assert (report.packaging.state, report.packaging.why) == ("skipped", "standard-layout")
    assert pk.calls == []


def test_mode_always_observes_a_standard_layout(cfg, tmp_path):
    cfg.packaging_check.mode = "always"
    ws = _ws(tmp_path, LAYOUT)
    _orch, report = _run(cfg, ws, Packager(), dict(ASIS_WAR))
    assert report.packaging.state == "ok" and report.packaging.mode == "always"


def test_mode_off_records_off(cfg, tmp_path):
    cfg.packaging_check.mode = "off"
    ws = _ws(tmp_path, LAYOUT)
    pk = Packager()
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    assert (report.packaging.state, report.packaging.why) == ("skipped", "off") and pk.calls == []


def test_failed_asis_build_is_unknown_and_the_run_goes_on(cfg, tmp_path):
    ws = _ws(tmp_path, LAYOUT)
    pk = Packager(ok=False, line="[ERROR] Failed to execute goal x")
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    assert report.packaging.state == "unknown"
    assert report.packaging.why == "the as-is build failed: [ERROR] Failed to execute goal x"
    assert report.build_passed and "packaged-content-missing" not in report.flags
    assert not (Path(ws.run_dir) / "packaging-asis").exists()


def test_packager_that_raises_leaves_no_copy(cfg, tmp_path):
    ws = _ws(tmp_path, LAYOUT)

    def boom(tree, timeout_s, defines):
        raise RuntimeError("disk")
    _orch, report = _run(cfg, ws, boom, dict(ASIS_WAR))
    assert report.packaging.state == "unknown" and "RuntimeError: disk" in report.packaging.why
    assert report.packaging.why.startswith(UNKNOWN_HEADS)
    assert report.build_passed and not (Path(ws.run_dir) / "packaging-asis").exists()


def test_not_run_at_all_for_dry_run_and_stop_after(cfg, tmp_path):
    for kw in ({"dry_run": True}, {"stop_after": Phase.ANALYZE}):
        ws = _ws(tmp_path / str(len(kw)) / next(iter(kw)), LAYOUT)
        pk = Packager()
        _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR), **kw)
        assert report.packaging is None and pk.calls == []


def test_without_a_packager_an_injected_build_runner_skips_the_check(cfg, tmp_path):
    ws = _ws(tmp_path, LAYOUT)
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=_result_build(ASIS_WAR)))
    assert orch.run().packaging is None


def test_build_failed_and_stale_artifacts(cfg, tmp_path, monkeypatch):
    ws = _ws(tmp_path, LAYOUT)
    orch = make_orch(cfg, ws, asis_packager=Packager())
    report = orch.run()
    asis = orch._packaging_asis
    assert asis is not None
    base = PackagingCheck(state="skipped", mode="auto", evidence=["x"])
    # final builds that did not all pass: skipped, build-failed
    orch._packaging, orch._packaging_asis = base, asis
    monkeypatch.setattr(type(orch), "final_builds_passed", lambda self: False)
    orch._packaging_compare(report)
    assert (report.packaging.state, report.packaging.why) == ("skipped", "build-failed")
    # the last build of the root target failed after the passing ones (a put-back tidy): unknown
    monkeypatch.setattr(type(orch), "final_builds_passed", lambda self: True)
    orch._build_marks = {"": (0.0, False)}
    orch._packaging_compare(report)
    # the tail names the build target, empty for the project root
    assert report.packaging.state == "unknown" and report.packaging.why == UNKNOWN_TRIAL_BUILD


WAR_FAIL = ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-war-plugin:2.2:war (default-war) on project "
            "orders-web: Execution default-war of goal org.apache.maven.plugins:maven-war-plugin:2.2:war failed: "
            "Unable to load the mojo 'war' in the plugin 'org.apache.maven.plugins:maven-war-plugin:2.2'")
ANT_FAIL = ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-antrun-plugin:1.7:run (copy) on project "
            "orders-web: An Ant BuildException has occured: /old/path does not exist")
PINNED_BODY = ("<build><finalName>orders-web</finalName><sourceDirectory>src</sourceDirectory><plugins><plugin>"
               "<groupId>org.apache.maven.plugins</groupId><artifactId>maven-war-plugin</artifactId>"
               "<version>${war.version}</version></plugin><plugin><artifactId>maven-antrun-plugin</artifactId>"
               "<version>1.7</version></plugin></plugins></build><properties><war.version>2.2</war.version>"
               "</properties>")


def test_a_pinned_default_lifecycle_plugin_is_unpinned_in_the_copy_only(cfg, tmp_path):
    files = dict(LAYOUT, **{"DEV/pom.xml": _pom("orders-web", "war", PINNED_BODY)})
    ws = _ws(tmp_path, files)
    pk = Packager(failures=[WAR_FAIL])
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    rec = report.packaging
    assert rec.state == "ok" and len(pk.calls) == 2
    assert rec.asis_adjustments == [{"kind": "unpinned", "plugin": "org.apache.maven.plugins:maven-war-plugin",
                                     "version": "2.2"}]
    assert "${war.version}" in pk.poms[0] and "maven-war-plugin</artifactId><version>" not in pk.poms[1].replace(
        "\n", "").replace(" ", "")
    assert "<version>1.7</version>" in pk.poms[1]                       # another plugin keeps its pin
    assert "${war.version}" in (ws.root / "DEV/pom.xml").read_text(encoding="utf-8")   # the project is untouched
    listing = json.loads((Path(ws.run_dir) / "logs" / "asis-artifacts.json").read_text(encoding="utf-8"))
    assert listing["adjustments"] == rec.asis_adjustments and listing["builds"] == 2
    ev = [e for e in journal_events(ws) if e["event"] == "packaging_check" and e.get("state") == "listed"]
    assert ev[0]["adjustments"] == rec.asis_adjustments


def test_a_plugin_with_a_skip_property_is_skipped_and_named(cfg, tmp_path):
    ws = _ws(tmp_path, LAYOUT)
    pk = Packager(failures=[ANT_FAIL])
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    assert report.packaging.state == "ok"
    assert report.packaging.asis_adjustments == [{"kind": "skipped",
                                                  "plugin": "org.apache.maven.plugins:maven-antrun-plugin",
                                                  "version": "1.7"}]
    assert pk.defines == [["maven.compiler.failOnError=false"],
                          ["maven.compiler.failOnError=false", "maven.antrun.skip=true"]]


def test_the_same_plugin_is_never_adjusted_twice_and_the_last_line_is_kept(cfg, tmp_path):
    files = dict(LAYOUT, **{"DEV/pom.xml": _pom("orders-web", "war", PINNED_BODY)})
    ws = _ws(tmp_path, files)
    pk = Packager(failures=[WAR_FAIL, WAR_FAIL, WAR_FAIL])
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    rec = report.packaging
    assert rec.state == "unknown" and len(pk.calls) == 2
    assert rec.why.startswith("the as-is build failed: [ERROR] Failed to execute goal org.apache.maven.plugins:"
                              "maven-war-plugin:2.2:war")
    # the edit did not change the failure: it is not recorded as an adjustment, only journalled as tried
    assert rec.asis_adjustments == []
    ev = [e for e in journal_events(ws) if e["event"] == "packaging_check" and e.get("state") == "unknown"
          and e["side"] == "asis"]
    assert ev[0]["tried"] == [{"kind": "unpinned", "plugin": "org.apache.maven.plugins:maven-war-plugin",
                               "version": "2.2"}]


def test_the_number_of_as_is_builds_is_capped(cfg, tmp_path):
    cfg.packaging_check.max_asis_builds = 1
    ws = _ws(tmp_path, LAYOUT)
    pk = Packager(failures=[ANT_FAIL])
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    assert report.packaging.state == "unknown" and len(pk.calls) == 1 and report.packaging.asis_adjustments == []


def test_a_failure_without_a_plugin_line_is_not_adjusted(cfg, tmp_path):
    ws = _ws(tmp_path, LAYOUT)
    pk = Packager(failures=["[ERROR] Non-resolvable parent POM for com.example:x:1.0"])
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    assert report.packaging.state == "unknown" and len(pk.calls) == 1


def test_observed_after_the_plan_and_never_for_a_run_refused_at_analysis(cfg, tmp_path, monkeypatch):
    ws = _ws(tmp_path, LAYOUT)
    _orch, report = _run(cfg, ws, Packager(), dict(ASIS_WAR))
    names = [(e["event"], e.get("side")) for e in journal_events(ws)]
    assert names.index(("plan", None)) < names.index(("packaging_check", "asis")) < names.index(("rewrite", None)) \
        if ("rewrite", None) in names else names.index(("plan", None)) < names.index(("packaging_check", "asis"))
    assert "packaging_asis" in report.timings_s
    from sbmig.loop.orchestrator import Orchestrator

    def refused(self, report, stop_after):
        self._abort(report, "refused at analysis")
        return False
    monkeypatch.setattr(Orchestrator, "_step_analyze", refused)
    ws2 = _ws(tmp_path / "refused", LAYOUT)
    pk = Packager()
    _o, rep2 = _run(cfg, ws2, pk, dict(ASIS_WAR))
    assert pk.calls == [] and rep2.packaging is None and "packaging_asis" not in rep2.timings_s


def test_a_skipped_check_writes_no_timing_and_uses_the_listed_reasons(cfg, tmp_path):
    ws = _ws(tmp_path, STANDARD)
    _orch, report = _run(cfg, ws, Packager(), {})
    assert report.packaging.why in SKIP_WHYS and "packaging_asis" not in report.timings_s


def test_a_pom_sbmig_synthesized_from_build_xml_is_skipped(cfg, tmp_path, monkeypatch):
    from sbmig.core.models import PomSynthesis
    from sbmig.loop.orchestrator import Orchestrator
    real = Orchestrator._step_plan

    def with_synthesis(self, report, stop_after, dry_run):
        report.pom_synthesis = PomSynthesis.model_construct()
        return real(self, report, stop_after, dry_run)
    monkeypatch.setattr(Orchestrator, "_step_plan", with_synthesis)
    ws = _ws(tmp_path, LAYOUT)
    pk = Packager()
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    assert (report.packaging.state, report.packaging.why) == ("skipped", "ant-intake") and pk.calls == []


def test_a_pin_only_an_outside_parent_holds_goes_on_to_the_next_rung(cfg, tmp_path):
    cfg.openrewrite.skip_properties = [{"plugin": "org.apache.maven.plugins:maven-war-plugin",
                                        "property": "maven.war.skip"}]
    ws = _ws(tmp_path, LAYOUT)                         # DEV/pom.xml pins no war plugin: the pin is the parent's
    pk = Packager(failures=[WAR_FAIL])
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    assert pk.poms[0] == pk.poms[1]                    # nothing was edited
    assert report.packaging.asis_adjustments == [{"kind": "skipped",
                                                  "plugin": "org.apache.maven.plugins:maven-war-plugin",
                                                  "version": "2.2"}]
    assert pk.defines[1][-1] == "maven.war.skip=true"


def test_an_unrelated_pin_of_another_version_or_module_stays(cfg, tmp_path):
    body = ("<build><finalName>orders-web</finalName><plugins><plugin><artifactId>maven-war-plugin</artifactId>"
            "<version>3.4.0</version></plugin></plugins></build>")
    files = dict(LAYOUT, **{"DEV/pom.xml": _pom("orders-web", "war", body),
                            "APP/BATCH/pom.xml": _pom("orders-batch", "jar", "<build><plugins><plugin><artifactId>"
                                                      "maven-war-plugin</artifactId><version>2.2</version></plugin>"
                                                      "</plugins></build>")})
    ws = _ws(tmp_path, files)
    pk = Packager(failures=[WAR_FAIL])
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    assert report.packaging.state == "unknown" and len(pk.calls) == 1 and report.packaging.asis_adjustments == []


def test_the_time_limit_is_a_share_of_the_time_left_and_absent_without_a_budget(cfg, tmp_path):
    cfg.loop.max_total_minutes = 0                    # no time limit: only timeout_minutes
    ws = _ws(tmp_path, LAYOUT)
    pk = Packager()
    _orch, report = _run(cfg, ws, pk, dict(ASIS_WAR))
    # the build stops a quarter of the limit early so that the reading has time left
    assert report.packaging.state == "ok" and 890 < pk.calls[0][1] <= 900
    started = next(e for e in journal_events(ws) if e.get("state") == "started")
    assert started["limit_s"] == 1200.0 and started["read_reserve_s"] == 300.0
    cfg.loop.max_total_minutes = 10                   # 600 s left at most: 20 % = 120 s
    ws2 = _ws(tmp_path / "b", LAYOUT)
    pk2 = Packager()
    _o, r2 = _run(cfg, ws2, pk2, dict(ASIS_WAR))
    assert r2.packaging.state == "ok" and 80 < pk2.calls[0][1] <= 90
    cfg.loop.max_total_minutes = 4                    # 20 % of 240 s is under a minute: no as-is build
    ws3 = _ws(tmp_path / "c", LAYOUT)
    pk3 = Packager()
    _o, r3 = _run(cfg, ws3, pk3, dict(ASIS_WAR))
    assert pk3.calls == [] and r3.packaging.state == "unknown" and r3.packaging.why == UNKNOWN_NO_TIME


def test_the_as_is_build_writes_no_build_event_and_a_started_line(cfg, tmp_path):
    ws = _ws(tmp_path, LAYOUT)
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=_result_build(dict(ASIS_WAR))), asis_packager=None)
    orch._real_maven = True                         # the real packager, with a fake MavenRunner behind it

    class Runner:
        def __init__(self, tw, cfg, timeout_s=None):
            self.tw = tw

        def run(self, goal, **kw):
            self.tw.journal({"event": "build", "goal": goal, "ok": False})
            self.tw.journal({"event": "build_negative_cache_retry", "goal": goal})
            (self.tw.root / "DEV/target").mkdir(parents=True, exist_ok=True)
            (self.tw.root / "DEV/target/orders-web.war").write_bytes(_zip(ASIS_WAR))
            _compiled(self.tw.root / "DEV/target/classes", ASIS_WAR)
            return ok_build(goal)
    import sbmig.loop.orchestrator as o
    real = o.lazy_attr
    o.lazy_attr = lambda mod, name, what: Runner if name == "MavenRunner" else real(mod, name, what)
    try:
        report = orch.run()
    finally:
        o.lazy_attr = real
    events = journal_events(ws)
    asis = [e for e in events if e["event"] == "packaging_check" and e["side"] == "asis"]
    assert [e["state"] for e in asis] == ["started", "listed"]
    assert not [e for e in events if e["event"] == "build" and e.get("goal") == "package"]
    assert [e for e in events if e["event"] == "build_negative_cache_retry"]
    assert report.packaging.state == "ok"


def test_a_sigterm_during_the_as_is_build_reaches_the_previous_handler(cfg, tmp_path):
    """The copy is removed, the previous handler is back and receives the signal once, as at any other moment."""
    import os
    import signal
    ws = _ws(tmp_path, LAYOUT)
    got: list[int] = []

    def packager(tree, timeout_s, defines):
        (tree / "DEV/target").mkdir(parents=True, exist_ok=True)
        (tree / "DEV/target/partial.txt").write_text("maven was writing here")
        os.kill(os.getpid(), signal.SIGTERM)
        return True, "", ""

    def handler(signum, frame):
        got.append(signum)
        assert not (Path(ws.run_dir) / "packaging-asis").exists()      # removed before the signal goes on
    previous = signal.signal(signal.SIGTERM, handler)
    try:
        report = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=_result_build(dict(ASIS_WAR))),
                           asis_packager=packager).run()
        assert signal.getsignal(signal.SIGTERM) is handler
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert got == [signal.SIGTERM]
    assert not (Path(ws.run_dir) / "packaging-asis").exists()
    assert report.packaging.state == "unknown" and report.packaging.why.startswith(UNKNOWN_HEADS[0])


def test_an_xml_the_bean_step_deleted_is_accounted_and_not_flagged(cfg, tmp_path):
    """The step's record (`_bean_java_accounted`: as-is source -> Java classes) reaches the comparison: the as-is
    entry of the deleted file is neither missing nor found, and the run is not flagged (docs/INTERFACES.md
    "v2.1z-dv", follow-up 1)."""
    ws = _ws(tmp_path, LAYOUT)
    result = {k: v for k, v in ASIS_WAR.items() if k != "WEB-INF/classes/app.properties"}
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=_result_build(result)), asis_packager=Packager())
    orch._bean_java = lambda report, stop_after: orch._bean_java_accounted.update(
        {"DEV/src/app.properties": ["DEV/src/com/example/AppBeanConfig.java"]})
    report = orch.run()
    rec = report.packaging
    assert rec is not None and rec.state == "ok" and rec.missing == []
    assert rec.counts["resource"] == {"asis": 1, "found": 0, "missing": 0, "accounted": 1}
    assert "packaged-content-missing" not in report.flags
    logged = json.loads((Path(ws.run_dir) / "logs" / "result-artifacts.json").read_text(encoding="utf-8"))
    assert {"kind": "resource", "path": "app.properties", "by": "moved-to-java"} in logged["found_by"]
    # the same run without the step's record is missing that file, as before
    ws2 = _ws(tmp_path / "plain", LAYOUT)
    _o, plain = _run(cfg, ws2, Packager(), result)
    assert plain.packaging.state == "missing" and "packaged-content-missing" in plain.flags


def _upgrade_run(cfg, tmp_path, removed: list[str] | None, *, upgraded: bool = True, layout: dict | None = None):
    """A run of LAYOUT whose result WAR has no `WEB-INF/web.xml`; `removed` set = the upgrade's record of this run."""
    from sbmig.core.models import UpgradeInfo
    web_xml = "<web-app><filter><filter-name>log</filter-name></filter></web-app>"   # declares something
    ws = _ws(tmp_path, dict(layout or LAYOUT, **{"DEV/WebContent/WEB-INF/web.xml": web_xml}))
    asis = dict(ASIS_WAR, **{"WEB-INF/web.xml": web_xml})
    result = {k: v for k, v in asis.items() if k != "WEB-INF/web.xml"}
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=_result_build(result)), asis_packager=Packager(entries=asis))
    if removed is not None:
        def bean_java(report, stop_after):
            report.upgrade = UpgradeInfo(upgraded=upgraded, removed=list(removed))
        orch._bean_java = bean_java
    return ws, orch.run()


def test_the_web_xml_this_runs_upgrade_replaced_is_not_missing(cfg, tmp_path):
    """docs/INTERFACES.md "v2.1z-ea": the descriptor whose source is the upgrade's removed `web.xml` is found
    `registered`; no flag, no missing row; the other counts of the event are those of the same run without it."""
    ws, report = _upgrade_run(cfg, tmp_path, ["DEV/WebContent/WEB-INF/web.xml",
                                              "DEV/WebContent/WEB-INF/dispatcher-servlet.xml"])
    rec = report.packaging
    assert rec is not None and rec.state == "ok" and rec.missing == []
    assert rec.counts["descriptor"] == {"asis": 1, "found": 1, "missing": 0}
    assert "packaged-content-missing" not in report.flags
    logged = json.loads((Path(ws.run_dir) / "logs" / "result-artifacts.json").read_text(encoding="utf-8"))
    assert {"kind": "descriptor", "path": "WEB-INF/web.xml", "by": "registered"} in logged["found_by"]
    ev = [e for e in journal_events(ws) if e["event"] == "packaging_check" and e["side"] == "result"]
    assert [e["state"] for e in ev] == ["ok"]
    # without the upgrade's record the same run is missing that file, and only that changes
    ws2, plain = _upgrade_run(cfg, tmp_path / "plain", None)
    assert plain.packaging.state == "missing" and "packaged-content-missing" in plain.flags
    assert [(m.kind, m.source) for m in plain.packaging.missing] == [("descriptor", "DEV/WebContent/WEB-INF/web.xml")]
    assert {k: v for k, v in plain.packaging.counts.items() if k != "descriptor"} == \
        {k: v for k, v in rec.counts.items() if k != "descriptor"}


def test_an_upgrade_not_applied_or_another_file_removed_changes_nothing(cfg, tmp_path):
    for i, (removed, upgraded) in enumerate(((["DEV/WebContent/WEB-INF/web.xml"], False),
                                             (["DEV/WebContent/WEB-INF/dispatcher-servlet.xml"], True),
                                             (["OTHER/WebContent/WEB-INF/web.xml"], True))):
        _ws_, report = _upgrade_run(cfg, tmp_path / str(i), removed, upgraded=upgraded)
        assert report.packaging.state == "missing", (removed, upgraded)
        assert report.packaging.counts["descriptor"] == {"asis": 1, "found": 0, "missing": 1}
        assert "packaged-content-missing" in report.flags
