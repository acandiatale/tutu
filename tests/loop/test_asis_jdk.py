"""A JDK for the project as uploaded (`build.asis_java_home`): used only by the packaging check's as-is build and the
normalisation's proof build, only when the project's Java level is at or below its major, with the JDK 21 ladder as
the fallback; a setting that cannot be used is a preflight warning; null is the behaviour without it."""
from __future__ import annotations

import json
from pathlib import Path

from sbmig.analyze import analyze_project
from sbmig.build import asis_jdk
from sbmig.core.models import PackagingCheck

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_normalize_layout import Packager as NormPackager
from .test_normalize_layout import _layout as norm_layout
from .test_normalize_layout import _ws as norm_ws
from .test_orchestrator import make_orch
from .test_packaging_check import ASIS_WAR, LAYOUT, Packager, _pom, _result_build, _ws


def _jdk(tmp_path: Path, version: str = "1.8.0_362", javac: bool = True, release: bool = True) -> Path:
    home = tmp_path / "jdk-asis"
    (home / "bin").mkdir(parents=True)
    if javac:
        (home / "bin" / "javac").write_text("#!/bin/sh\n", encoding="utf-8")
    if release:
        (home / "release").write_text(f'JAVA_VERSION="{version}"\nIMPLEMENTOR="x"\n', encoding="utf-8")
    return home


class JdkPackager(Packager):
    """The as-is `package` that also says which JDK it ran on; `fail_on` homes fail with their own reason."""

    def __init__(self, fail_on: tuple[str, ...] = (), **kw):
        super().__init__(**kw)
        self.homes: list[str | None] = []
        self.fail_on = fail_on

    def __call__(self, tree: Path, timeout_s: float, defines: list[str], java_home: str | None = None):
        self.homes.append(java_home)
        if java_home is not None and java_home in self.fail_on:
            self.calls.append((tree, timeout_s))
            self.defines.append(list(defines))
            # a broken build leaves its output behind; the fallback must not see it
            (tree / "DEV/target").mkdir(parents=True, exist_ok=True)
            (tree / "DEV/target/half-built.txt").write_text("x", encoding="utf-8")
            return False, "[ERROR] Failed to execute goal x:y:1:z on project orders-web: broken on this JDK", ""
        return super().__call__(tree, timeout_s, defines)


def _layout_at(level: str | None, module_level: str | None = None) -> dict[str, str]:
    files = dict(LAYOUT)
    if level is not None:
        files["DEV/pom.xml"] = _pom("orders-web", "war", "<properties><maven.compiler.source>" + level
                                    + "</maven.compiler.source></properties><build><finalName>orders-web</finalName>"
                                    "<sourceDirectory>src</sourceDirectory></build>")
    if module_level is not None:
        files["pom.xml"] = _pom("orders", "pom", "<properties><java.version>" + module_level
                                + "</java.version></properties><modules><module>APP</module></modules>")
    return files


def _run(cfg, ws, packager):
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=_result_build(dict(ASIS_WAR))), asis_packager=packager,
                     analyzer=analyze_project)
    return orch, orch.run()


def _asis_events(ws) -> list[dict]:
    return [e for e in journal_events(ws) if e["event"] == "packaging_check" and e["side"] == "asis"]


# ------------------------------------------------------------------ the level decides
def test_a_project_without_a_level_is_built_on_the_asis_jdk(cfg, tmp_path):
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = _ws(tmp_path, LAYOUT)
    pk = JdkPackager()
    _orch, report = _run(cfg, ws, pk)
    assert pk.homes == [str(home.absolute())]
    assert report.packaging.state == "ok" and report.packaging.asis_jdk == 8
    ev = _asis_events(ws)
    assert ev[0]["state"] == "started" and ev[0]["asis_jdk"] == 8 and ev[0]["java_level"] is None
    assert ev[-1]["state"] == "listed" and ev[-1]["asis_jdk"] == 8 and "asis_jdk_failed" not in ev[-1]
    listing = json.loads((Path(ws.run_dir) / "logs" / "asis-artifacts.json").read_text(encoding="utf-8"))
    assert listing["asis_jdk"] == 8 and listing["builds"] == 1
    result = [e for e in journal_events(ws) if e["event"] == "packaging_check" and e["side"] == "result"]
    assert result[0]["asis_jdk"] == 8


def test_a_level_below_or_equal_uses_it_and_a_level_above_does_not(cfg, tmp_path):
    for level, used in (("1.6", True), ("1.8", True), ("8", True), ("11", False), ("17", False)):
        base = tmp_path / level
        home = _jdk(base)
        cfg.build.asis_java_home = str(home)
        ws = _ws(base, _layout_at(level))
        pk = JdkPackager()
        _orch, report = _run(cfg, ws, pk)
        assert pk.homes == ([str(home.absolute())] if used else [None]), level
        assert report.packaging.asis_jdk == (8 if used else 21), level
        assert _asis_events(ws)[0]["java_level"] == asis_jdk.major_of(level)


def test_the_highest_level_of_a_multi_module_tree_decides(cfg, tmp_path):
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = _ws(tmp_path, _layout_at("1.6", module_level="17"))
    pk = JdkPackager()
    _orch, report = _run(cfg, ws, pk)
    assert pk.homes == [None] and report.packaging.asis_jdk == 21
    assert _asis_events(ws)[0]["java_level"] == 17


def test_the_level_reads_the_effective_properties_of_a_parent_outside_the_tree():
    class P:
        def __init__(self, v):
            self.java_version = v
    assert asis_jdk.project_level([P(None)], {"java.version": "17"}) == 17
    assert asis_jdk.project_level([P("1.6"), P("1.7")], {}) == 7
    assert asis_jdk.project_level([P(None)], {"maven.compiler.source": "${java.version}"}) is None
    assert asis_jdk.project_level([], None) is None
    assert [asis_jdk.major_of(v) for v in ("1.8.0_362", "21.0.1", "1.6", "8", "x", None)] == [8, 21, 6, 8, None, None]


# ------------------------------------------------------------------ the fallback
def test_a_build_that_breaks_on_the_asis_jdk_falls_back_to_todays_ladder(cfg, tmp_path):
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = _ws(tmp_path, LAYOUT)
    pk = JdkPackager(fail_on=(str(home.absolute()),))
    _orch, report = _run(cfg, ws, pk)
    assert pk.homes == [str(home.absolute()), None]
    assert pk.defines == [["maven.compiler.failOnError=false"]] * 2
    assert "DEV/target/half-built.txt" not in pk.seen          # the fallback runs in a fresh copy
    assert report.packaging.state == "ok" and report.packaging.asis_jdk == 21
    last = _asis_events(ws)[-1]
    assert last["state"] == "listed" and last["builds"] == 2 and last["asis_jdk"] == 21
    assert "broken on this JDK" in last["asis_jdk_failed"]


def test_the_asis_jdk_rung_does_not_take_a_rung_of_the_jdk21_ladder(cfg, tmp_path):
    from .test_packaging_check import PINNED_BODY, WAR_FAIL
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    cfg.packaging_check.max_asis_builds = 2
    files = dict(LAYOUT, **{"DEV/pom.xml": _pom("orders-web", "war", PINNED_BODY)})
    ws = _ws(tmp_path, files)
    pk = JdkPackager(fail_on=(str(home.absolute()),), failures=[WAR_FAIL])
    _orch, report = _run(cfg, ws, pk)
    # one build on the as-is JDK, then the two builds the cap allows on JDK 21 (the second one unpinned)
    assert pk.homes == [str(home.absolute()), None, None]
    assert report.packaging.state == "ok" and report.packaging.asis_adjustments[0]["kind"] == "unpinned"


# ------------------------------------------------------------------ null and unusable settings
def test_null_setting_calls_the_packager_as_before_and_records_nothing(cfg, tmp_path):
    ws = _ws(tmp_path, LAYOUT)
    pk = JdkPackager()
    _orch, report = _run(cfg, ws, pk)
    assert pk.homes == [None] and report.packaging.asis_jdk is None
    assert not [e for e in journal_events(ws) if "asis_jdk" in e or "asis_java_home" in e]
    listing = json.loads((Path(ws.run_dir) / "logs" / "asis-artifacts.json").read_text(encoding="utf-8"))
    assert "asis_jdk" not in listing


def test_an_unusable_setting_is_one_warning_and_the_run_goes_on(cfg, tmp_path, caplog):
    cases = {"missing": tmp_path / "nowhere",
             "jre": _jdk(tmp_path / "jre", javac=False),
             "unreadable": _jdk(tmp_path / "norelease", release=False)}
    for name, home in cases.items():
        cfg.build.asis_java_home = str(home)
        ws = _ws(tmp_path / name, LAYOUT)
        pk = JdkPackager()
        caplog.clear()
        _orch, report = _run(cfg, ws, pk)
        assert pk.homes == [None], name
        assert report.packaging.state == "ok" and report.packaging.asis_jdk is None and report.build_passed
        pre = [e for e in journal_events(ws) if e["event"] == "preflight"]
        assert pre[0]["asis_java_home"].startswith("unusable: "), name
        warnings = [r.getMessage() for r in caplog.records if r.getMessage().startswith("preflight: WARNING")]
        assert len(warnings) == 1 and "build.asis_java_home" in warnings[0], (name, warnings)
        assert "the builds of the project as uploaded use the migration's JDK" in warnings[0]


def test_the_maven_check_refuses_a_jdk_maven_does_not_start_on(cfg, tmp_path):
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    seen: list[str] = []

    def mvn(c):
        seen.append(c.build.java_home)
        return False, "The JAVA_HOME environment variable is not defined correctly"
    got = asis_jdk.check(cfg, run_mvn=mvn)
    assert isinstance(got, asis_jdk.Problem) and "Maven does not start with JAVA_HOME=" in got.why
    assert seen == [str(home.absolute())] and cfg.build.java_home != str(home.absolute())
    # the version comes from `mvn -v` when the folder has no release file
    (home / "release").rename(home / "release.old")
    got = asis_jdk.check(cfg, run_mvn=lambda c: (True, "Apache Maven 3.9.9; Java version: 1.8.0_362, runtime: x"))
    assert got == asis_jdk.AsisJdk(home=str(home.absolute()), major=8)


def test_the_remediation_flow_does_not_look_at_the_setting(cfg, tmp_path):
    cfg.build.asis_java_home = str(tmp_path / "nowhere")
    ws = _ws(tmp_path, LAYOUT)
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build()))
    from types import SimpleNamespace

    from sbmig.core.models import FLOW_REMEDIATION
    orch._flow = FLOW_REMEDIATION
    orch._preflight(SimpleNamespace(flags=[], manual_followups=[]))
    pre = [e for e in journal_events(ws) if e["event"] == "preflight"]
    assert pre and "asis_java_home" not in pre[-1] and orch._asis_jdk is None


# ------------------------------------------------------------------ the proof uses the first listing's JDK
class NormJdkPackager(NormPackager):
    def __init__(self, fail_on: tuple[str, ...] = ()):
        super().__init__()
        self.homes: list[str | None] = []
        self.fail_on = fail_on
        self.n = 0

    def __call__(self, tree: Path, timeout_s: float, defines: list[str], java_home: str | None = None):
        self.homes.append(java_home)
        self.n += 1
        if java_home in self.fail_on and self.n > 1:
            return False, "[ERROR] the proof build failed on this JDK", ""
        return super().__call__(tree, timeout_s, defines)


def _norm_run(cfg, ws, packager):
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, call: ok_build()), asis_packager=packager,
                     analyzer=analyze_project)
    return orch, orch.run()


def test_the_proof_build_uses_the_jdk_of_the_first_listing(cfg, tmp_path):
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = norm_ws(tmp_path, norm_layout())
    pk = NormJdkPackager()
    _orch, report = _norm_run(cfg, ws, pk)
    assert report.layout_normalization.state == "normalized"
    assert pk.calls == ["legacy", "standard"] and pk.homes == [str(home.absolute())] * 2
    proof = [e for e in _asis_events(ws) if e.get("proof")]
    assert proof and all(e["asis_jdk"] == 8 for e in proof)
    assert report.packaging.asis_jdk == 8


def test_a_proof_that_fails_on_that_jdk_does_not_fall_back(cfg, tmp_path):
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = norm_ws(tmp_path, norm_layout())
    pk = NormJdkPackager(fail_on=(str(home.absolute()),))
    _orch, report = _norm_run(cfg, ws, pk)
    assert pk.homes == [str(home.absolute())] * 2                  # no third build on JDK 21
    assert report.layout_normalization.state == "undone"
    assert report.packaging.asis_jdk == 8                           # the first listing and its record are back


def test_a_proof_build_that_fails_is_never_a_proof(cfg, tmp_path):
    """Without the setting too: the failed rebuild left the first listing in place and the proof compared it with itself."""
    ws = norm_ws(tmp_path, norm_layout())

    class Failing(NormPackager):
        def __call__(self, tree, timeout_s, defines):
            if self.calls:
                self.calls.append("failed")
                return False, "[ERROR] the rebuild failed", ""
            return super().__call__(tree, timeout_s, defines)
    pk = Failing()
    _orch, report = _norm_run(cfg, ws, pk)
    assert pk.calls[:2] == ["legacy", "failed"]
    rec = report.layout_normalization
    assert rec.state == "undone" and "could not be rebuilt" in rec.why


def test_a_first_listing_on_jdk21_proves_on_jdk21(cfg, tmp_path):
    home = _jdk(tmp_path, version="1.7.0_80")                       # a JDK 7 home: the level 8 project is above it
    cfg.build.asis_java_home = str(home)
    files = norm_layout()
    files["pom.xml"] = files["pom.xml"].replace("<packaging>pom</packaging>",
                                                "<packaging>pom</packaging><properties><java.version>1.8"
                                                "</java.version></properties>")
    ws = norm_ws(tmp_path, files)
    pk = NormJdkPackager()
    _orch, report = _norm_run(cfg, ws, pk)
    assert report.layout_normalization.state == "normalized"
    assert pk.homes == [None, None] and report.packaging.asis_jdk == 21


def test_the_record_field_defaults_to_none():
    assert PackagingCheck().asis_jdk is None


# ------------------------------------------------------------------ a build that needed the tolerance is not taken
def _javac_error(tree: Path) -> str:
    return (f"[INFO] Compiling 1 source file\n[ERROR] {tree}/DEV/src/com/example/A.java:[3,32] cannot access "
            "org.example.Lib\n  class file has wrong version 61.0, should be 52.0\n[INFO] BUILD SUCCESS\n")


class TolerantPackager(JdkPackager):
    """The as-is JDK compiles nothing (the tolerant flag hides it) and Maven still says BUILD SUCCESS."""

    def __call__(self, tree, timeout_s, defines, java_home=None):
        ok, line, _text = super().__call__(tree, timeout_s, defines, java_home)
        return ok, line, _javac_error(tree) if java_home is not None else ""


def test_an_asis_jdk_build_with_a_compile_error_is_not_taken(cfg, tmp_path):
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = _ws(tmp_path, LAYOUT)
    pk = TolerantPackager()
    _orch, report = _run(cfg, ws, pk)
    assert pk.homes == [str(home.absolute()), None]             # the copy was made again and JDK 21 built it
    rec = report.packaging
    assert (rec.asis_jdk, rec.asis_from, rec.migration_jdk) == (21, "migration", 21)
    assert rec.state == "ok"                                      # the JDK 21 listing compiled without an error
    last = _asis_events(ws)[-1]
    assert last["asis_jdk"] == 21
    assert last["asis_jdk_failed"] == ("the build on Java 8 did not compile: DEV/src/com/example/A.java:[3,32] "
                                       "cannot access org.example.Lib")
    assert str(ws.run_dir) not in json.dumps(last)


class CompileErrorPackager(Packager):
    """The migration's JDK cannot compile the sources (the tolerant flag hides it): the listing has no class."""

    def __call__(self, tree, timeout_s, defines):
        super().__call__(tree, timeout_s, defines)
        return True, "", f"[ERROR] Source option 6 is no longer supported. Use 8 or later.\n{_javac_error(tree)}"


def test_classes_of_a_build_that_did_not_compile_are_not_compared(cfg, tmp_path):
    ws = _ws(tmp_path, LAYOUT)
    _orch, report = _run(cfg, ws, CompileErrorPackager())
    rec = report.packaging
    assert rec.state == "unknown" and "packaged-content-missing" not in report.flags
    assert asis_jdk_classes(rec.why) == ("21", "Source option 6 is no longer supported. Use 8 or later.")
    assert rec.asis_jdk is None and rec.asis_from == ""               # the setting is not in use
    listing = json.loads((Path(ws.run_dir) / "logs" / "asis-artifacts.json").read_text(encoding="utf-8"))
    assert listing["compile_jdk"] == 21 and listing["compile_error"].startswith("Source option 6")


def asis_jdk_classes(why: str):
    from sbmig.analyze.packaged import classes_uncompared
    return classes_uncompared(why)


# ------------------------------------------------------------------ a failed proof build is told in fixed words
class ProofFails(NormJdkPackager):
    def __init__(self, home: str | None):
        super().__init__()
        self.home = home

    def __call__(self, tree, timeout_s, defines, java_home=None):
        self.homes.append(java_home)
        self.n += 1
        if self.n > 1:
            return False, (f"[ERROR] Failed to execute goal org.codehaus.mojo:properties-maven-plugin:1.2.1:"
                           f"read-project-properties (read-db) on project bill-web: Properties could not be loaded "
                           f"from File: {tree}/DEV/config/db.properties"), ""
        return NormPackager.__call__(self, tree, timeout_s, defines)


def test_a_failed_proof_build_reaches_no_reader_with_a_server_path(cfg, tmp_path):
    from sbmig.report import render_markdown
    for name, use in (("null", False), ("asis", True)):
        base = tmp_path / name
        if use:
            cfg.build.asis_java_home = str(_jdk(base))
        else:
            cfg.build.asis_java_home = None
        ws = norm_ws(base, norm_layout())
        pk = ProofFails(cfg.build.asis_java_home)
        _orch, report = _norm_run(cfg, ws, pk)
        rec = report.layout_normalization
        assert rec.state == "undone", name
        assert rec.why == ("the as-is artifact could not be rebuilt from the new layout: the build stopped in "
                           "`properties-maven-plugin:read-project-properties`")
        # the reports list the run folder's own files on purpose; no sentence about the normalisation holds a path
        lines = list(report.manual_followups) + [rec.why]
        assert not [x for x in lines if str(ws.run_dir) in x or "packaging-asis" in x], (name, lines)
        for lang in ("en", "ko"):
            text = render_markdown(report, lang)
            assert "packaging-asis" not in text and "could not be loaded" not in text, (name, lang)
        ko = render_markdown(report, "ko")
        assert ("옮긴 구조로 원래 산출물을 다시 만들지 못했습니다(빌드가 `properties-maven-plugin:read-project-properties` "
                "실행에서 멈췄습니다)") in ko
        proof = [e for e in _asis_events(ws) if e.get("proof")]
        assert "properties-maven-plugin" in proof[-1]["why"]              # the Maven line stays in the journal


# ------------------------------------------------------------------ "it compiled" is decided by the artifacts and the whole log
class FakeRunner:
    """Stands in for MavenRunner inside the real `_asis_package`: writes the WAR into the copy and a log file on disk."""
    calls: list = []
    war: dict = {}
    late_error = True

    def __init__(self, tw, cfg, timeout_s=0):
        self.tw, self.cfg = tw, cfg

    def run(self, goal, extra_args=(), label="", skip_test_compile=False):
        from types import SimpleNamespace
        tree = Path(self.tw.root)
        FakeRunner.calls.append(self.cfg.build.java_home)
        (tree / "DEV/target").mkdir(parents=True, exist_ok=True)
        from .test_packaging_check import _zip
        (tree / "DEV/target/orders-web.war").write_bytes(_zip(dict(FakeRunner.war)))
        from .test_packaging_check import _compiled
        _compiled(tree / "DEV/target/classes", dict(FakeRunner.war))
        log = self.tw.new_log_path(f"build-{label}")
        with open(log, "w", encoding="utf-8") as fh:
            for i in range(70_000):
                fh.write(f"[INFO] note {i:06d} " + "x" * 100 + "\n")
            if FakeRunner.late_error and len(FakeRunner.calls) == 1:
                fh.write(f"[ERROR] {tree}/DEV/src/com/example/A.java:[3,32] cannot access org.example.Lib\n")
            fh.write("[INFO] BUILD SUCCESS\n")
        return SimpleNamespace(ok=True, log_path=str(log), errors=[], summary="", exit_code=0)


def _real_package_run(cfg, ws, monkeypatch, war, late_error=True):
    import sbmig.build as build_pkg
    FakeRunner.calls, FakeRunner.war, FakeRunner.late_error = [], war, late_error
    monkeypatch.setattr(build_pkg, "MavenRunner", FakeRunner)
    orch = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=_result_build(dict(ASIS_WAR))), analyzer=analyze_project)
    orch._asis_packager = orch._asis_package
    return orch, orch.run()


def test_a_late_compile_error_in_a_large_log_on_disk_is_found(cfg, tmp_path, monkeypatch):
    # null setting: the class is in the listing, but the log of seven megabytes ends with a compile error
    ws = _ws(tmp_path / "null", LAYOUT)
    _orch, report = _real_package_run(cfg, ws, monkeypatch, ASIS_WAR)
    logs = sorted((Path(ws.run_dir) / "logs").glob("*asis-package*.log"))
    assert logs and logs[0].stat().st_size > 7 * 1024 * 1024
    rec = report.packaging
    assert rec.state == "unknown" and asis_jdk_classes(rec.why) == (
        "21", "DEV/src/com/example/A.java:[3,32] cannot access org.example.Lib")
    # with the as-is JDK: its build is not taken, the listing comes from JDK 21 whose log is clean
    home = _jdk(tmp_path / "asis")
    cfg.build.asis_java_home = str(home)
    ws2 = _ws(tmp_path / "asis", LAYOUT)
    _orch, report2 = _real_package_run(cfg, ws2, monkeypatch, ASIS_WAR)
    assert FakeRunner.calls == [str(home.absolute()), cfg.build.java_home]
    rec2 = report2.packaging
    assert (rec2.state, rec2.asis_jdk, rec2.asis_from) == ("ok", 21, "migration")
    assert rec2.asis_jdk_failed == {"kind": "compile",
                                    "detail": "DEV/src/com/example/A.java:[3,32] cannot access org.example.Lib"}
    from sbmig.report import render_markdown
    assert ("- `build.asis_java_home` (JDK 8): the build did not compile (`DEV/src/com/example/A.java:[3,32] cannot "
            "access org.example.Lib`); the listing is from JDK 21.") in render_markdown(report2, "en")
    assert "asis_java_home" not in render_markdown(report2, "ko")


def test_a_module_with_sources_and_a_clean_log_but_no_class_did_not_compile(cfg, tmp_path, monkeypatch):
    ws = _ws(tmp_path, LAYOUT)
    no_class = {k: v for k, v in ASIS_WAR.items() if not k.endswith(".class")}
    _orch, report = _real_package_run(cfg, ws, monkeypatch, no_class, late_error=False)
    rec = report.packaging
    assert rec.state == "unknown"
    from sbmig.analyze.packaged import classes_no_class
    assert classes_no_class(rec.why) == {"jdk": "21", "module": "DEV", "sources": 1, "more": 0}


def test_both_jdks_failing_to_compile_name_both_and_the_configured_ones_first_error(cfg, tmp_path):
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = _ws(tmp_path, LAYOUT)

    class BothFail(JdkPackager):
        def __call__(self, tree, timeout_s, defines, java_home=None):
            ok, line, _t = super().__call__(tree, timeout_s, defines, java_home)
            err = ("[ERROR] Source option 6 is no longer supported. Use 8 or later.\n" if java_home is None else
                   f"[ERROR] {tree}/DEV/src/com/example/A.java:[1,1] cannot access x\n")
            return ok, line, err
    _orch, report = _run(cfg, ws, BothFail())
    rec = report.packaging
    assert asis_jdk_classes(rec.why) == ("8, 21", "DEV/src/com/example/A.java:[1,1] cannot access x")


# ------------------------------------------------------------------ v2.1z-eu: the as-is JDK's listing when neither compiles
def test_when_neither_jdk_compiles_the_listing_of_the_asis_jdk_is_taken(cfg, tmp_path, caplog):
    from .test_packaging_check import PINNED_BODY, WAR_FAIL
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    cfg.packaging_check.max_asis_builds = 2
    files = dict(LAYOUT, **{"DEV/pom.xml": _pom("orders-web", "war", PINNED_BODY)})
    ws = _ws(tmp_path, files)

    class NeitherCompiles(JdkPackager):
        def __call__(self, tree, timeout_s, defines, java_home=None):
            if java_home is None and not self.failed_once:
                self.failed_once = True                          # the first JDK 21 rung: the pinned war plugin
                self.homes.append(None)
                return False, WAR_FAIL.splitlines()[-1], WAR_FAIL
            ok, line, text = super().__call__(tree, timeout_s, defines, java_home)
            if not ok:
                return ok, line, text
            err = (f"[ERROR] {tree}/DEV/src/com/example/A.java:[1,1] cannot access x\n" if java_home is not None
                   else "[ERROR] Source option 6 is no longer supported. Use 8 or later.\n")
            return ok, line, err
    pk = NeitherCompiles()                           # the migration JDK's ladder needs the unpinned war plugin
    pk.failed_once = False
    with caplog.at_level("INFO", logger="sbmig"):
        _orch, report = _run(cfg, ws, pk)
    assert pk.homes == [str(home.absolute()), None, None]
    rec = report.packaging
    # the listing is the one of the as-is JDK's build: its own plugin versions, no adjustment of the other build
    assert (rec.asis_jdk, rec.asis_from, rec.asis_adjustments, rec.asis_jdk_failed) == (8, "asis_home", [], {})
    listing = json.loads((Path(ws.run_dir) / "logs" / "asis-artifacts.json").read_text(encoding="utf-8"))
    assert listing["compile_jdk"] == "8, 21" and listing["adjustments"] == [] and listing["asis_jdk"] == 8
    assert listing["compile_error"] == "DEV/src/com/example/A.java:[1,1] cannot access x"
    assert "asis_jdk_failed" not in listing
    assert asis_jdk_classes(rec.why) == ("8, 21", "DEV/src/com/example/A.java:[1,1] cannot access x")
    msgs = [r.getMessage() for r in caplog.records]
    assert any("was not taken" in m for m in msgs)                       # today's WARNING stays
    assert any("the listing of the as-is build on Java 8 is taken" in m for m in msgs)


def test_when_the_migration_jdk_build_fails_the_uncompiled_asis_listing_is_taken(cfg, tmp_path):
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = _ws(tmp_path, LAYOUT)

    class LadderFails(TolerantPackager):
        def __call__(self, tree, timeout_s, defines, java_home=None):
            if java_home is None:
                self.homes.append(None)
                return False, "[ERROR] Failed to execute goal x:y:1:z on project orders-web: broken", ""
            return super().__call__(tree, timeout_s, defines, java_home)
    pk = LadderFails()
    _orch, report = _run(cfg, ws, pk)
    assert pk.homes[0] == str(home.absolute()) and None in pk.homes
    rec = report.packaging
    assert rec.asis_from == "asis_home" and rec.asis_jdk == 8 and rec.state == "unknown"
    listing = json.loads((Path(ws.run_dir) / "logs" / "asis-artifacts.json").read_text(encoding="utf-8"))
    assert listing["compile_jdk"] == "8, 21"


def test_only_the_migration_jdk_compiling_keeps_todays_choice(cfg, tmp_path):
    # the same as `test_an_asis_jdk_build_with_a_compile_error_is_not_taken`, said for the new rule
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = _ws(tmp_path, LAYOUT)
    _orch, report = _run(cfg, ws, TolerantPackager())
    assert (report.packaging.asis_from, report.packaging.asis_jdk, report.packaging.state) == ("migration", 21, "ok")


def test_the_proof_on_the_asis_jdk_is_taken_when_the_first_listing_did_not_compile(cfg, tmp_path):
    from .test_normalize_layout import _zip as nzip
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = norm_ws(tmp_path, norm_layout())

    class NoneCompiles(NormJdkPackager):
        def __call__(self, tree, timeout_s, defines, java_home=None):
            out = super().__call__(tree, timeout_s, defines, java_home)
            import zipfile
            war = tree / "APP/WEB/target/bill.war"
            with zipfile.ZipFile(war) as z:
                entries = {n: z.read(n) for n in z.namelist() if not n.startswith("WEB-INF/lib/")
                           and not n.endswith(".class")}
            war.write_bytes(nzip(entries))
            for c in tree.rglob("*.class"):
                c.unlink()
            return out[0], out[1], f"[ERROR] {tree}/DEV/src/com/example/bill/Codes.java:[2,8] cannot find symbol\n"
    pk = NoneCompiles()
    _orch, report = _norm_run(cfg, ws, pk)
    h = str(home.absolute())
    # first: the as-is JDK (no compile), the migration JDK (no compile): the as-is JDK's listing; the proof on it
    assert pk.homes == [h, None, h]
    rec = report.layout_normalization
    assert rec.state == "normalized", rec
    proof = [e for e in _asis_events(ws) if e.get("proof")]
    assert proof[-1]["state"] == "listed" and proof[-1]["asis_jdk"] == 8


def test_a_proof_that_does_not_compile_after_a_first_listing_that_did_is_dropped_as_today(cfg, tmp_path):
    home = _jdk(tmp_path)
    cfg.build.asis_java_home = str(home)
    ws = norm_ws(tmp_path, norm_layout())

    class ProofNoCompile(NormJdkPackager):
        def __call__(self, tree, timeout_s, defines, java_home=None):
            out = super().__call__(tree, timeout_s, defines, java_home)
            if self.n > 1:
                return out[0], out[1], f"[ERROR] {tree}/APP/WEB/src/main/java/A.java:[2,8] cannot find symbol\n"
            return out
    pk = ProofNoCompile()
    _orch, report = _norm_run(cfg, ws, pk)
    assert pk.homes == [str(home.absolute())] * 2
    assert report.layout_normalization.state == "undone"
