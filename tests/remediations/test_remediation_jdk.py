"""The JDK of a remediation-only run: chosen once, used by every Maven call, one fallback, resume, identity.

docs/INTERFACES.md "v2.1z-df". Fakes only: a recording `FakeMaven`, the real `ServerMaven` over a recording runner,
fake JDK folders (a `release` file and an empty `bin/javac`), no IVAS, no real mvn.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sbmig.build.mvn import ProcessResult
from sbmig.core.config import BuildConfig
from sbmig.remediations import chain, graph
from sbmig.remediations import jdk as jdk_mod
from sbmig.remediations.maven import ServerMaven
from sbmig.remediations.models import (
    FAILED,
    STOPPED,
    SUCCEEDED,
    BuildJdk,
    BuildOutcome,
    RemediationState,
    read_json,
)
from sbmig.report.markdown import remediation_jdk_line_en, remediation_jdk_line_ko

from .fakes import POM, FakeMaven, Recorder, make_cfg, make_run
from .test_chain import ENV, _zip, go, one_fix_components, only, project
from .test_graph_fix_loop import FakeFixer


@pytest.fixture()
def ivas_env(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)


POM8 = POM.replace("<version>0.1</version>",
                   "<version>0.1</version>\n  <properties><maven.compiler.source>1.8</maven.compiler.source>"
                   "<maven.compiler.target>1.8</maven.compiler.target></properties>", 1)
POM17 = POM.replace("<version>0.1</version>",
                    "<version>0.1</version>\n  <properties><maven.compiler.release>17</maven.compiler.release>"
                    "</properties>", 1)
APP = {"src/main/java/App.java": "class App {}\n"}


def fake_jdk(root: Path, version: str) -> Path:
    (root / "bin").mkdir(parents=True, exist_ok=True)
    (root / "bin" / "javac").write_text("", encoding="utf-8")
    (root / "release").write_text(f'JAVA_VERSION="{version}"\n', encoding="utf-8")
    return root


def with_build(cfg, tmp_path: Path, asis: str | None):
    server = fake_jdk(tmp_path / "server-jdk", "21.0.1")
    cfg.build = BuildConfig(java_home=str(server), asis_java_home=asis, settings_file=str(tmp_path / "s.xml"))
    return cfg


class JdkMaven(FakeMaven):
    """A `FakeMaven` that knows the run's JDK: every package / resolve call records it; `fail_on` lists the JDK
    homes ("" = the server's) on which the baseline / candidate package fails."""

    def __init__(self, *a, fail_on: tuple[str, ...] = (), probe_ok: bool = True, **kw):
        super().__init__(*a, **kw)
        self.java_home: str | None = None
        self.calls: list[tuple[str, str]] = []
        self.fail_on = fail_on
        self.probes: list[str] = []
        self.probe_ok = probe_ok

    def use_java_home(self, home):
        self.java_home = str(home) if home else None

    def maven_probe(self, cfg):
        self.probes.append(str(cfg.build.java_home))
        return (self.probe_ok, "Apache Maven 3.9.9; Java version: 1.8.0_362" if self.probe_ok else "no java")

    def package(self, project, log_path, stop=None, targets=None):
        if stop is not None and stop():          # 진짜 ServerMaven처럼 시작 전에 중지를 본다
            return BuildOutcome(ok=False, log=Path(log_path).name, summary="stop requested before the build started")
        self.calls.append(("package", self.java_home or ""))
        if (self.java_home or "") in self.fail_on:
            self.outcomes.insert(0, BuildOutcome(
                ok=False, exit_code=1, log=Path(log_path).name,
                summary="[ERROR] Failed to execute goal compile: Fatal error compiling: java.lang.IllegalAccessError: "
                        "class lombok.javac.apt.LombokProcessor cannot access class "
                        "com.sun.tools.javac.processing.JavacProcessingEnvironment"))
        return super().package(project, log_path, stop, targets)

    def resolve(self, project, work, targets=None):
        self.calls.append(("resolve", self.java_home or ""))
        return super().resolve(project, work, targets)


def per_jdk(calls):
    out: dict[str, int] = {}
    for _what, home in calls:
        out[home] = out.get(home, 0) + 1
    return out


# ---------------------------------------------------------------------------- the choice
@pytest.mark.parametrize("pom,level,source", [(POM8, 8, "asis"), (POM17, 17, "server"), (POM, None, "asis")],
                         ids=["level-8", "level-17", "no-level"])
def test_choice_follows_the_project_level(tmp_path, pom, level, source):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    cfg = with_build(make_cfg(), tmp_path, str(jdk8))
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "pom.xml").write_text(pom, encoding="utf-8")
    got = jdk_mod.choose(cfg, proj, None)
    assert got is not None and got.level == level and got.source == source and got.server_major == 21
    assert got.major == (8 if source == "asis" else 21)
    assert got.home == (str(jdk8.absolute()) if source == "asis" else "")


def test_choice_is_none_without_the_setting_and_server_when_unusable(tmp_path, caplog):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "pom.xml").write_text(POM8, encoding="utf-8")
    assert jdk_mod.choose(with_build(make_cfg(), tmp_path, None), proj, None) is None
    assert jdk_mod.choose(make_cfg(), proj, None) is None            # no build section at all
    gone = jdk_mod.choose(with_build(make_cfg(), tmp_path, str(tmp_path / "missing")), proj, None)
    assert gone.source == "server" and gone.major == 21 and gone.home == "" and "does not exist" in gone.why
    assert "cannot be used" in caplog.text and "WARNING" in caplog.text
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    m = JdkMaven(probe_ok=False)
    refused = jdk_mod.choose(with_build(make_cfg(), tmp_path, str(jdk8)), proj, m.maven_probe)
    assert refused.source == "server" and "Maven does not start" in refused.why
    assert m.probes == [str(jdk8.absolute())]                       # the probe ran with the as-is JAVA_HOME


# ---------------------------------------------------------------------------- every Maven call of a run
def test_every_maven_call_of_a_run_uses_the_chosen_jdk(tmp_path, ivas_env):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    cfg = with_build(make_cfg(), tmp_path, str(jdk8))
    m = JdkMaven()
    z = _zip(tmp_path, {"pom.xml": POM8, **APP})
    out, j = only(tmp_path / "run", z, cfg=cfg, comps=one_fix_components(maven=m))
    assert out.status == SUCCEEDED, out.message
    home = str(jdk8.absolute())
    assert per_jdk(m.calls) == {home: len(m.calls)} and len(m.calls) >= 4      # baseline, before, candidate, after
    [ev] = [e for e in j.events if e["event"] == "remediation_jdk"]
    assert ev["source"] == "asis" and ev["major"] == 8 and ev["level"] == 8 and ev["setting"] == "build.asis_java_home"
    state = read_json(chain.chain_paths(tmp_path / "run").state)
    assert state["jdk"]["home"] == home and state["jdk"]["major"] == 8
    summary = chain.summary(out, tmp_path / "run")
    assert summary["jdk"] == {"major": 8, "source": "asis", "server": 21, "level": 8, "reason": "asis"}
    report = chain.chain_paths(tmp_path / "run").report_md.read_text(encoding="utf-8")
    assert "이 프로젝트는 작성된 Java 버전에 맞춰 JDK(버전 8)로 빌드했습니다." in report
    assert "build.asis_java_home" not in report and str(jdk8) not in report


def test_a_java17_project_runs_on_the_server_jdk(tmp_path, ivas_env):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    m = JdkMaven()
    out, j = only(tmp_path / "run", _zip(tmp_path, {"pom.xml": POM17, **APP}),
                  cfg=with_build(make_cfg(), tmp_path, str(jdk8)), comps=one_fix_components(maven=m))
    assert out.status == SUCCEEDED and per_jdk(m.calls) == {"": len(m.calls)}
    [ev] = [e for e in j.events if e["event"] == "remediation_jdk"]
    assert ev["source"] == "server" and ev["major"] == 21 and "above Java 8" in ev["why"]
    report = chain.chain_paths(tmp_path / "run").report_md.read_text(encoding="utf-8")
    assert "JDK(버전" not in report


def test_the_fix_loop_builds_with_the_runs_jdk(tmp_path):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    cfg = with_build(make_cfg(), tmp_path, str(jdk8))
    state, paths = make_run(tmp_path, cfg=cfg)
    state.jdk = BuildJdk(major=8, home=str(jdk8), source="asis", level=8, server_major=21, asis_major=8)
    seen: list[str] = []

    class Fixer(FakeFixer):
        def run(self, cfg, *a, **kw):
            seen.append(str(cfg.build.java_home))
            return super().run(cfg, *a, **kw)
    m = JdkMaven(outcomes=[True, False, True])
    out = graph.run_remediation(state, paths, cfg, one_fix_components(maven=m, fixer=Fixer()), save=Recorder().save,
                                journal=Recorder().journal, stop=lambda: False)
    assert out.status == SUCCEEDED, out.message
    assert seen == [str(jdk8)]                                       # the loop's MavenRunner reads build.java_home
    assert per_jdk(m.calls) == {str(jdk8): len(m.calls)} and len(m.calls) >= 5   # incl. the confirmation build
    assert str(cfg.build.java_home) != str(jdk8)                     # the server config is not changed


def test_server_maven_puts_the_runs_jdk_into_every_child_environment(tmp_path):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    cfg = with_build(make_cfg(), tmp_path, str(jdk8))
    (tmp_path / "s.xml").write_text("<settings/>", encoding="utf-8")
    envs: list[str] = []

    def runner(cmd, *, cwd, env, log_path, timeout_s):
        envs.append(env["JAVA_HOME"])
        assert env["PATH"].split(":")[0] == str(Path(env["JAVA_HOME"]) / "bin")
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        Path(log_path).write_text("[INFO] BUILD SUCCESS\n", encoding="utf-8")
        return ProcessResult(exit_code=0, text="[INFO] BUILD SUCCESS\n", duration_s=0.0)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "pom.xml").write_text(POM, encoding="utf-8")
    m = ServerMaven(cfg, runner=runner, maven_probe=lambda c: (True, "Java version: 21.0.1"))
    m.package(proj, tmp_path / "l1.log")
    m.use_java_home(str(jdk8))
    m.package(proj, tmp_path / "l2.log")
    m.resolve(proj, tmp_path / "work")
    m.use_java_home(None)
    m.package(proj, tmp_path / "l3.log")
    server = str(Path(cfg.build.java_home).absolute())
    assert envs[0] == server and envs[-1] == server and set(envs[1:-1]) == {str(jdk8.absolute())}
    assert m.readiness() == [] or all("JDK" not in p for p in m.readiness())   # readiness judges the server JDK


# ---------------------------------------------------------------------------- one fallback
def test_a_baseline_that_fails_on_the_asis_jdk_is_tried_once_on_the_server_jdk(tmp_path, ivas_env):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    home = str(jdk8.absolute())
    m = JdkMaven(fail_on=(home,))
    out, j = only(tmp_path / "run", _zip(tmp_path, {"pom.xml": POM, **APP}),
                  cfg=with_build(make_cfg(), tmp_path, str(jdk8)), comps=one_fix_components(maven=m))
    assert out.status == SUCCEEDED, out.message
    assert m.calls[0] == ("package", home) and per_jdk(m.calls[1:]) == {"": len(m.calls) - 1}
    assert [t["major"] for t in out.jdk.tried] == [8, 21] and [t["ok"] for t in out.jdk.tried] == [False, True]
    assert "IllegalAccessError" in out.jdk.tried[0]["error"] and out.jdk.source == "server" and out.jdk.home == ""
    assert out.baseline_build.log.endswith("build-jdk21.log")
    names = [e["event"] for e in j.events]
    assert "remediation_jdk_fallback" in names and "remediation_jdk_fallback_done" in names
    s = chain.summary(out, tmp_path / "run")["jdk"]
    assert s["tried"] == [8, 21] and s["tried_ok"] == [False, True]
    assert remediation_jdk_line_ko({"jdk": s}) == ""                  # the server's JDK built it
    assert "passed on the server's Java 21" in remediation_jdk_line_en({"jdk": s})


def test_both_jdks_failing_ends_baseline_build_failed_naming_both(tmp_path, ivas_env):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    home = str(jdk8.absolute())
    m = JdkMaven(fail_on=(home, ""))
    out, _ = only(tmp_path / "run", _zip(tmp_path, {"pom.xml": POM8, **APP}),
                  cfg=with_build(make_cfg(), tmp_path, str(jdk8)), comps=one_fix_components(maven=m))
    assert out.status == FAILED and out.reason == "baseline_build_failed"
    assert per_jdk(m.calls) == {home: 1, "": 1}
    assert out.message.startswith("the baseline build failed on both JDKs (Java 8, then Java 21) | Java 8: ")
    assert out.message.count("IllegalAccessError") == 2 and "build.asis_java_home" not in out.message
    report = chain.chain_paths(tmp_path / "run").report_md.read_text(encoding="utf-8")
    assert "올린 프로젝트가 조치 전 빌드에서 실패했습니다." in report
    assert "JDK(버전 8)와 JDK(버전 21)로 각각 빌드해 보았지만 모두 실패했습니다." in report
    assert "`baseline/build.log` 파일(JDK 8)과 `baseline/build-jdk21.log` 파일(JDK 21)을" in report
    assert "build.asis_java_home" not in report
    s = chain.summary(out, tmp_path / "run")
    assert s["baseline_build_ok"] is False and s["jdk"]["tried_ok"] == [False, False]
    assert "it failed on the server's Java 21 too" in remediation_jdk_line_en(s)


def test_a_stop_during_the_asis_baseline_is_not_retried(tmp_path):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    cfg = with_build(make_cfg(), tmp_path, str(jdk8))
    state, paths = make_run(tmp_path, cfg=cfg)
    state.jdk = BuildJdk(major=8, home=str(jdk8), source="asis", server_major=21, asis_major=8)
    rec = Recorder()
    m = JdkMaven(fail_on=(str(jdk8),), on_package=lambda p: setattr(rec, "stop_flag", True))
    out = graph.run_remediation(state, paths, cfg, one_fix_components(maven=m), save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert out.status == STOPPED and len(m.calls) == 1 and out.jdk.home == str(jdk8)


# ---------------------------------------------------------------------------- resume
def _halted(tmp_path, home: str) -> tuple[RemediationState, object, object]:
    cfg = with_build(make_cfg(), tmp_path, home)
    state, paths = make_run(tmp_path, cfg=cfg)
    state.jdk = BuildJdk(major=8, home=home, source="asis", level=8, server_major=21, asis_major=8)
    state.status, state.node, state.next_node = STOPPED, "baseline_build", "baseline_build"
    return state, paths, cfg


def test_resume_with_the_stored_jdk_gone_ends_not_ready_without_a_build(tmp_path):
    state, paths, cfg = _halted(tmp_path, str(tmp_path / "gone-jdk8"))
    m = JdkMaven()
    rec = Recorder()
    out = graph.run_remediation(state, paths, cfg, one_fix_components(maven=m), save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert out.status == FAILED and out.reason == "not_ready" and m.calls == []
    assert out.message == graph.JDK_GONE.format(m=8)
    assert [e["event"] for e in rec.events].count("remediation_jdk_unusable") == 1
    report = paths.report_md.read_text(encoding="utf-8")
    head = report.split("## ", 1)[0]
    assert "이 작업을 시작할 때 쓴 JDK(버전 8)를 서버에서 더 이상 쓸 수 없어서 이어서 빌드하지 않았습니다." in head
    assert "준비되지 않았습니다" not in head and "빌드했습니다" not in head and "상세:" not in head


def test_resume_with_a_jdk_whose_version_changed_is_refused(tmp_path):
    home = fake_jdk(tmp_path / "jdk8", "11.0.2")                    # the folder now holds another JDK
    state, paths, cfg = _halted(tmp_path, str(home))
    m = JdkMaven()
    out = graph.run_remediation(state, paths, cfg, one_fix_components(maven=m), save=Recorder().save,
                                journal=Recorder().journal, stop=lambda: False)
    assert out.status == FAILED and out.reason == "not_ready" and m.calls == []


def test_resume_with_the_stored_jdk_usable_goes_on_with_it(tmp_path):
    home = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    state, paths, cfg = _halted(tmp_path, str(home))
    m = JdkMaven()
    out = graph.run_remediation(state, paths, cfg, one_fix_components(maven=m), save=Recorder().save,
                                journal=Recorder().journal, stop=lambda: False)
    assert out.status == SUCCEEDED and per_jdk(m.calls) == {str(home): len(m.calls)}
    assert m.probes == [str(home)]                                    # one `mvn -v` with the stored JAVA_HOME


# ---------------------------------------------------------------------------- identity
def test_setting_null_changes_nothing(tmp_path, ivas_env):
    m = JdkMaven()
    out, j = only(tmp_path / "run", _zip(tmp_path, {"pom.xml": POM8, **APP}),
                  cfg=with_build(make_cfg(), tmp_path, None), comps=one_fix_components(maven=m))
    assert out.status == SUCCEEDED and out.jdk is None and m.java_home is None and m.probes == []
    assert "jdk" not in read_json(chain.chain_paths(tmp_path / "run").state)
    assert "jdk" not in chain.summary(out, tmp_path / "run")
    assert not [e for e in j.events if str(e["event"]).startswith("remediation_jdk")]


def test_the_chained_remediation_never_chooses_a_jdk(tmp_path, ivas_env, monkeypatch):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    monkeypatch.setattr(jdk_mod, "choose", lambda *a, **k: pytest.fail("chained runs choose no JDK"))
    run_dir, root = project(tmp_path, {"pom.xml": POM8, **APP})
    m = JdkMaven()
    cfg = with_build(make_cfg(after_migration=True), tmp_path, str(jdk8))
    out, j = go(run_dir, root, cfg=cfg, comps=one_fix_components(maven=m))
    assert out.status == SUCCEEDED and out.jdk is None and m.java_home is None
    assert "jdk" not in read_json(chain.chain_paths(run_dir).state)
    assert not [e for e in j.events if str(e["event"]).startswith("remediation_jdk")]


def test_the_choice_is_not_in_the_policy_hash(tmp_path):
    from sbmig.remediations import planner
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    assert planner.policy_hash(with_build(make_cfg(), tmp_path, None)) == \
        planner.policy_hash(with_build(make_cfg(), tmp_path, str(jdk8)))


# ---------------------------------------------------------------------------- the run's report
@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_runs_report_names_the_jdk_in_both_languages(lang):
    from sbmig.core.models import CaseType, RunReport, utcnow
    from sbmig.report.markdown import render_remediation_flow
    rem = {"status": "SUCCEEDED", "reason": "", "counts": {}, "files": {},
           "jdk": {"major": 8, "source": "asis", "server": 21, "level": 8, "reason": "asis"}}
    r = RunReport(run_id="r1", project_name="app", case_type=CaseType.UNKNOWN, started_at=utcnow(), flow="remediation",
                  remediation=rem)
    text = render_remediation_flow(r, lang)
    if lang == "ko":
        assert "- 이 프로젝트는 작성된 Java 버전에 맞춰 JDK(버전 8)로 빌드했습니다." in text
        assert "asis_java_home" not in text
    else:
        assert "- JDK: every build used Java 8, the JDK for projects as uploaded (project Java level 8), not the " \
               "server's Java 21" in text
        assert "asis_java_home" not in text
    del rem["jdk"]
    plain = r.model_copy(update={"remediation": rem})
    assert "JDK" not in render_remediation_flow(plain, lang)


# ---------------------------------------------------------------------------- the fix loop's scope
class ScopeFixer(FakeFixer):
    """Records the `fix_scope` keyword the graph passes (absent = None)."""

    def __init__(self):
        super().__init__()
        self.scopes: list = []

    def run(self, cfg, tree, work_dir, *, fix_scope=None, **kw):
        self.scopes.append(fix_scope)
        return super().run(cfg, tree, work_dir, **kw)


def test_a_remediation_only_run_gives_the_fix_loop_its_own_scope(tmp_path, ivas_env):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    fx = ScopeFixer()
    m = JdkMaven(outcomes=[True, False, True])
    out, _ = only(tmp_path / "run", _zip(tmp_path, {"pom.xml": POM8, **APP}),
                  cfg=with_build(make_cfg(), tmp_path, str(jdk8)), comps=one_fix_components(maven=m, fixer=fx))
    assert out.status == SUCCEEDED, out.message
    [(scope, lines)] = fx.scopes
    assert scope == "remediation"
    assert lines[0].startswith("this run: no migration; the project stays as uploaded (Java level 8, built with JDK 8)")
    assert "example:lib 1.0 -> 1.1" in lines[1] and not any(str(jdk8) in x for x in lines)


def test_a_remediation_only_run_on_the_server_jdk_names_jdk_21(tmp_path, ivas_env):
    fx = ScopeFixer()
    m = JdkMaven(outcomes=[True, False, True])
    out, _ = only(tmp_path / "run", _zip(tmp_path, {"pom.xml": POM17, **APP}),
                  cfg=with_build(make_cfg(), tmp_path, None), comps=one_fix_components(maven=m, fixer=fx))
    assert out.status == SUCCEEDED, out.message
    [(scope, lines)] = fx.scopes
    assert scope == "remediation" and "(Java level 17, built with JDK 21)" in lines[0]


def test_a_resumed_remediation_only_run_keeps_its_scope(tmp_path, ivas_env):
    from .test_chain import Journal
    fx = ScopeFixer()
    stop = {"on": False}
    m = JdkMaven(outcomes=[True, False, True], on_package=lambda p: stop.update(on=True))
    cfg = with_build(make_cfg(), tmp_path, None)
    comps = one_fix_components(maven=m, fixer=fx)
    run_dir = tmp_path / "run"
    first = chain.run_only(run_dir, _zip(tmp_path, {"pom.xml": POM8, **APP}), cfg, run_id="run-1", journal=Journal(),
                           stop=lambda: stop["on"], components=comps)
    assert first.status == STOPPED and fx.scopes == []
    (run_dir / "report.json").write_text(json.dumps({"flow": "remediation"}), encoding="utf-8")
    m.on_package = None
    out = chain.resume(run_dir, cfg, journal=Journal(), stop=lambda: False, components=comps)
    assert out.status == SUCCEEDED, out.message
    [(scope, lines)] = fx.scopes
    assert scope == "remediation" and "(Java level 8, built with JDK 21)" in lines[0]


def test_a_resume_without_the_runs_report_keeps_the_scope_from_the_state(tmp_path, ivas_env):
    from .test_chain import Journal
    fx = ScopeFixer()
    stop = {"on": False}
    m = JdkMaven(outcomes=[True, False, True], on_package=lambda p: stop.update(on=True))
    cfg = with_build(make_cfg(), tmp_path, None)
    comps = one_fix_components(maven=m, fixer=fx)
    run_dir = tmp_path / "run"
    first = chain.run_only(run_dir, _zip(tmp_path, {"pom.xml": POM17, **APP}), cfg, run_id="run-1", journal=Journal(),
                           stop=lambda: stop["on"], components=comps)
    assert first.status == STOPPED and not (run_dir / "report.json").exists()
    assert read_json(chain.chain_paths(run_dir).state)["flow"] == "remediation"
    m.on_package = None
    out = chain.resume(run_dir, cfg, journal=Journal(), stop=lambda: False, components=comps)
    assert out.status == SUCCEEDED, out.message
    [(scope, lines)] = fx.scopes
    assert scope == "remediation" and "(Java level 17, built with JDK 21)" in lines[0]


def test_a_resume_without_the_runs_report_says_no_migration_build_passed(tmp_path, ivas_env):
    from .test_chain import Journal
    stop = {"on": False}
    m = JdkMaven(outcomes=[False, False], on_package=lambda p: stop.update(on=True))
    cfg = with_build(make_cfg(), tmp_path, None)
    run_dir = tmp_path / "run"
    first = chain.run_only(run_dir, _zip(tmp_path, {"pom.xml": POM8, **APP}), cfg, run_id="run-1", journal=Journal(),
                           stop=lambda: stop["on"], components=one_fix_components(maven=m))
    assert first.status == STOPPED and not (run_dir / "report.json").exists()
    m.on_package = None
    out = chain.resume(run_dir, cfg, journal=Journal(), stop=lambda: False, components=one_fix_components(maven=m))
    assert out.status == FAILED and out.reason == "baseline_build_failed"
    assert "the migration's final build passed" not in out.message


def test_the_chained_state_records_no_flow(tmp_path, ivas_env):
    run_dir, root = project(tmp_path, {"pom.xml": POM8, **APP})
    out, _ = go(run_dir, root, cfg=with_build(make_cfg(after_migration=True), tmp_path, None),
                comps=one_fix_components(maven=JdkMaven()))
    assert out.status == SUCCEEDED and out.flow == "" and not out.remediation_only
    assert "flow" not in read_json(chain.chain_paths(run_dir).state)


def test_the_chained_fix_loop_gets_no_scope(tmp_path, ivas_env):
    fx = ScopeFixer()
    run_dir, root = project(tmp_path, {"pom.xml": POM8, **APP})
    m = JdkMaven(outcomes=[True, False, True])
    out, _ = go(run_dir, root, cfg=with_build(make_cfg(after_migration=True), tmp_path, None),
                comps=one_fix_components(maven=m, fixer=fx))
    assert out.status == SUCCEEDED, out.message
    assert fx.scopes == [None]


def test_run_fix_loop_puts_the_scope_into_every_request(cfg, tmp_path):
    from tests.loop.fakes import FakeFixer as LoopFixer
    from tests.remediations.test_fixer import make_tree
    from tests.remediations.test_fixer import run as fix_run
    tree = make_tree(tmp_path)
    fx = LoopFixer(scripts=[])
    fix_run(cfg, tree, llm_fixer=fx, fix_scope=("remediation", ["this run: no migration", "only change: x"]))
    assert fx.contexts and all(c.scope == "remediation" and c.scope_facts[0] == "this run: no migration"
                               for c in fx.contexts)
    tree2 = make_tree(tmp_path / "b")
    fx2 = LoopFixer(scripts=[])
    fix_run(cfg, tree2, llm_fixer=fx2)
    assert fx2.contexts and all(c.scope == "full" and c.scope_facts == [] for c in fx2.contexts)


# ---------------------------------------------------------------------------- a stop inside the fallback
class StopOnSecondCopy:
    """Wraps the fake intake: the second `copy_tree` (the fallback's fresh copy) sets the stop flag."""

    def __init__(self, inner, rec):
        self.inner, self.rec, self.copies = inner, rec, 0

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def copy_tree(self, *a, **kw):
        self.copies += 1
        if self.copies == 2:
            self.rec.stop_flag = True
        return self.inner.copy_tree(*a, **kw)


def test_a_stop_in_the_fallbacks_copy_leaves_that_attempt_unbuilt_and_the_resume_tells_the_truth(tmp_path):
    from .fakes import FakeIntakeFns
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    home = str(jdk8)
    cfg = with_build(make_cfg(), tmp_path, home)
    state, paths = make_run(tmp_path, cfg=cfg)
    state.jdk = BuildJdk(major=8, home=home, source="asis", level=None, server_major=21, asis_major=8)
    rec = Recorder()
    m = JdkMaven(fail_on=(home,), logs=[lambda p: "AS-IS JDK 8 LOG\n", lambda p: "SERVER JDK 21 LOG\n"])
    comps = one_fix_components(maven=m, intake=StopOnSecondCopy(FakeIntakeFns(), rec))
    out = graph.run_remediation(state, paths, cfg, comps, save=rec.save, journal=rec.journal, stop=rec.stop,
                                remediation_only=True)
    assert out.status == STOPPED and m.calls == [("package", home)]
    assert [a["source"] for a in out.jdk.tried] == ["asis"]           # the server attempt was never built
    rec.stop_flag = False
    out = graph.run_remediation(out, paths, cfg, comps, save=rec.save, journal=rec.journal, stop=rec.stop,
                                remediation_only=True)
    assert out.status == SUCCEEDED, out.message
    assert m.calls[0] == ("package", home) and per_jdk(m.calls[1:]) == {"": len(m.calls) - 1}
    assert [(a["major"], a["ok"]) for a in out.jdk.tried] == [(8, False), (21, True)]
    assert (paths.root / "baseline" / "build.log").read_text(encoding="utf-8") == "AS-IS JDK 8 LOG\n"
    assert (paths.root / "baseline" / "build-jdk21.log").read_text(encoding="utf-8") == "SERVER JDK 21 LOG\n"
    s = chain.summary(out, paths.root.parent)["jdk"]
    assert remediation_jdk_line_ko({"jdk": s}) == ""
    assert remediation_jdk_line_en({"jdk": s}) == (
        "- JDK: the baseline build was tried first on Java 8 (the JDK for projects as uploaded) and failed; it passed "
        "on the server's Java 21, and every build from then on used Java 21")
    report = paths.report_md.read_text(encoding="utf-8")
    assert "모두 실패했습니다" not in report


# ---------------------------------------------------------------------------- the first error
def test_the_first_error_is_a_compile_error_line_relative_to_the_project(tmp_path):
    proj = tmp_path / "remediation" / "baseline" / "tree"
    log_file = tmp_path / "build.log"
    log_file.write_text("[INFO] Compiling 3 source files\n[ERROR] COMPILATION ERROR : \n[INFO] -------------\n"
                        f"[ERROR] {proj}/src/main/java/a/Pay.java:[9,8] class, interface, or enum expected\n"
                        "[ERROR] Failed to execute goal org.apache.maven.plugins:maven-compiler-plugin:3.1:compile\n",
                        encoding="utf-8")
    got = jdk_mod.first_error(log_file, proj, "[ERROR] COMPILATION ERROR :\n[ERROR] Failed to execute goal x")
    assert got == "src/main/java/a/Pay.java:[9,8] class, interface, or enum expected"
    assert str(tmp_path) not in got


def test_without_a_compile_error_the_failed_goal_line_is_the_first_error(tmp_path):
    log_file = tmp_path / "build.log"
    log_file.write_text("[ERROR] COMPILATION ERROR : \n[ERROR] Failed to execute goal compile: Fatal error compiling: "
                        "java.lang.IllegalAccessError: class lombok.X\n", encoding="utf-8")
    summary = log_file.read_text(encoding="utf-8")
    got = jdk_mod.first_error(log_file, tmp_path, summary)
    assert got.startswith("Failed to execute goal compile: Fatal error compiling: java.lang.IllegalAccessError")
    assert jdk_mod.first_error(None, None, "[ERROR] COMPILATION ERROR :\n[ERROR] \n") == ""


def test_the_failed_goal_line_comes_from_the_log_file_without_the_projects_folder(tmp_path):
    proj = tmp_path / "baseline" / "tree"
    log_file = tmp_path / "build.log"
    log_file.write_text("[INFO] Building demo\n[ERROR] Failed to execute goal org.example:gen:1.0:run (default) on "
                        f"project demo: cannot read {proj}/src/main/gen/a.txt\n", encoding="utf-8")
    got = jdk_mod.first_error(log_file, proj, "[ERROR] COMPILATION ERROR :")
    assert got == "Failed to execute goal org.example:gen:1.0:run (default) on project demo: cannot read src/main/gen/a.txt"


@pytest.mark.parametrize("line,name", [
    ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-enforcer-plugin:3.4.1:enforce (e) on project x: "
     "Error reading /home/build/data/.m2/settings.xml: unexpected end of file", "settings.xml"),
    ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-install-plugin:3.1.1:install on project x: Failed "
     "to install artifact: /home/build/.m2/repository/com/example/x/1.0/x-1.0.jar (Permission denied)", "x-1.0.jar"),
    ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-compiler-plugin:3.1:compile on project x: Fatal "
     "error compiling: invalid flag in /opt/jdks/corretto-8/jre/lib/rt.jar", "rt.jar"),
], ids=["settings", "local-repository", "jdk-folder"])
def test_the_recorded_error_masks_every_server_path_and_keeps_the_file_name(tmp_path, line, name):
    log_file = tmp_path / "build.log"
    log_file.write_text(f"[INFO] Building x\n{line}\n", encoding="utf-8")
    got = jdk_mod.first_error(log_file, tmp_path / "remediation" / "baseline" / "tree", line)
    assert "/home/build" not in got and "/opt/jdks" not in got and str(tmp_path) not in got
    assert got.startswith("Failed to execute goal") and got.rstrip(" (Permission denied)").endswith(name) or name in got


SERVER_ROOTS = ["C:\\Users\\alice\\.m2\\repository", "/home/alice/.m2/repository", "/Users/John Smith/.m2",
                "/opt/jdks/corretto-8", "/srv/sbmig/out/run-1"]


@pytest.mark.parametrize("line,want", [
    ("error reading C:/Users/alice/.m2/repository/com/example/bad/1.0/bad-1.0.jar; zip END header not found",
     "error reading …/bad-1.0.jar; zip END header not found"),
    ("file:/home/alice/.m2/repository/x.jar not readable", "…/x.jar not readable"),
    ("\\\\server\\share\\maven\\repo\\x.jar missing", "…\\x.jar missing"),
    ("Error reading /Users/John Smith/.m2/settings.xml: unexpected end of file",
     "Error reading …/settings.xml: unexpected end of file"),
], ids=["windows-forward-slashes", "file-uri", "unc", "space-in-folder"])
def test_known_server_folders_are_masked_whatever_the_path_looks_like(line, want):
    assert jdk_mod.mask_paths(line, "/srv/sbmig/out/run-1/remediation/baseline/tree", SERVER_ROOTS) == want


@pytest.mark.parametrize("line", [
    "src/main/java/A.java:[3,5] cannot find symbol",
    "Could not find artifact com.example.nowhere:does-not-exist:jar:9.9.9 in central "
    "(https://repo.maven.apache.org/maven2)",
    "Failed to collect from http://nexus.invalid:8081/repository/maven-public/",
    "com.example:demo-core:jar:1.0.0",
], ids=["javac-line", "repository-url", "http-url", "coordinate"])
def test_lines_without_a_server_path_are_not_changed(line):
    assert jdk_mod.mask_paths(line, "/srv/sbmig/out/run-1/remediation/baseline/tree", SERVER_ROOTS) == line


@pytest.mark.parametrize("roots,line", [
    (["/opt/java8"], "Could not transfer from http://mirror.invalid/opt/java8/files/x.tar.gz: 404"),
    (["/data/.m2/repository"], "Failed to read artifact descriptor from "
     "https://nexus.invalid/data/.m2/repository/com/example/x/1.0/x-1.0.pom"),
    (["src"], "src/main/java/A.java:[3,5] cannot find symbol"),
    (["target", "lib"], "target/classes and lib/x.jar were not found"),
], ids=["url-after-host", "repository-url", "relative-src", "relative-target-lib"])
def test_a_root_is_replaced_only_where_an_absolute_path_starts(roots, line):
    assert jdk_mod.mask_paths(line, "/srv/sbmig/out/run-1/remediation/baseline/tree", roots) == line


def test_a_root_with_a_tilde_is_the_expanded_folder():
    home_x = str(Path("~/x").expanduser())
    got = jdk_mod.mask_paths(f"cannot read {home_x}/lib/y.jar", None, ["~/x"])
    assert got == "cannot read …/y.jar" and home_x not in got


def test_a_build_summary_without_a_known_root_is_unchanged():
    summary = ("[ERROR] Failed to execute goal org.apache.maven.plugins:maven-compiler-plugin:3.1:compile "
               "(default-compile) on project demo-core: Compilation failure " + "x" * 400 + "\n"
               "[ERROR] src/main/java/A.java:[3,5] cannot find symbol\n--- tail ---\n"
               "[INFO] see https://repo.maven.apache.org/maven2/org/x/1.0/x-1.0.pom\n[INFO] BUILD FAILURE")
    assert jdk_mod.mask_paths(summary, None, SERVER_ROOTS, keep_lines=True) == summary


def test_the_baseline_summary_is_stored_and_reported_without_a_server_folder(tmp_path, ivas_env):
    home = str(Path.home())
    summary = ("[ERROR] Failed to execute goal on project demo-core: Could not resolve dependencies for project "
               "com.example:demo-core:jar:1.0.0\n[ERROR] dependency: com.example.local:bad:jar:1.0 (system)\n"
               f"[ERROR] \tat specified path {home}/work/libs/no-such.jar")
    failed = BuildOutcome(ok=False, exit_code=1, log="baseline/build.log", summary=summary)
    m = JdkMaven(outcomes=[failed])
    out, _ = only(tmp_path / "run", _zip(tmp_path, {"pom.xml": POM8, **APP}),
                  cfg=with_build(make_cfg(), tmp_path, None), comps=one_fix_components(maven=m))
    assert out.status == FAILED and out.reason == "baseline_build_failed"
    assert home not in out.baseline_build.summary and "at specified path …/work/libs/no-such.jar" in out.baseline_build.summary
    assert home not in out.message
    assert "com.example.local:bad:jar:1.0" in out.baseline_build.summary
    paths = chain.chain_paths(tmp_path / "run")
    for f in (paths.report_md, paths.report_json, paths.state):
        assert home not in f.read_text(encoding="utf-8"), f.name


def test_the_project_folder_becomes_relative_before_the_server_folders_are_masked():
    proj = "/srv/sbmig/out/run-1/remediation/baseline/tree"
    got = jdk_mod.mask_paths(f"cannot read {proj}/src/a.txt (rounds in /srv/sbmig/out/run-1/remediation/rounds/1)",
                             proj, SERVER_ROOTS)
    assert got == "cannot read src/a.txt (rounds in …/1)"


def test_an_unresolvable_dependency_is_named_in_the_recorded_error(tmp_path):
    log_file = tmp_path / "build.log"
    log_file.write_text(
        "[ERROR] Failed to execute goal on project demo-core: Could not resolve dependencies for project "
        "com.example:demo-core:jar:1.0.0\n"
        "[ERROR] dependency: com.example.nowhere:does-not-exist:jar:9.9.9 (compile)\n"
        "[ERROR] \tCould not find artifact com.example.nowhere:does-not-exist:jar:9.9.9 in central "
        "(https://repo.maven.apache.org/maven2)\n", encoding="utf-8")
    got = jdk_mod.first_error(log_file, tmp_path, "")
    assert got == ("Failed to execute goal on project demo-core: Could not resolve dependencies for project "
                   "com.example:demo-core:jar:1.0.0 (dependency: com.example.nowhere:does-not-exist:jar:9.9.9)")


def test_an_attempt_error_is_never_empty():
    assert jdk_mod.first_error(None, None, "[INFO] something odd\nbuild could not run: OSError") == \
        "build could not run: OSError"
    assert jdk_mod.first_error(None, None, "") != ""


# ---------------------------------------------------------------------------- a build without Maven's verdict
def test_a_timed_out_asis_baseline_is_not_tried_on_the_other_jdk(tmp_path, ivas_env):
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    cfg = with_build(make_cfg(), tmp_path, str(jdk8))
    minutes = cfg.remediation.build_timeout_minutes
    timed_out = BuildOutcome(ok=False, exit_code=None, timed_out=True, log="baseline/build.log",
                             summary=f"timed out after {minutes * 60:.0f}s\n[INFO] Compiling 3 source files")
    m = JdkMaven(outcomes=[timed_out])
    out, j = only(tmp_path / "run", _zip(tmp_path, {"pom.xml": POM8, **APP}), cfg=cfg,
                  comps=one_fix_components(maven=m))
    assert out.status == FAILED and out.reason == "baseline_build_failed"
    assert m.calls == [("package", str(jdk8.absolute()))]                 # the server's JDK is not tried
    assert [(a["major"], a["error"]) for a in out.jdk.tried] == [(8, f"timed out after {minutes * 60:.0f} s")]
    assert out.jdk.source == "asis" and not out.jdk.fell_back
    assert out.message.startswith(f"the baseline build with Java 8 did not finish within {minutes:g} minutes | "
                                  f"timed out after {minutes * 60:.0f}s")
    assert "remediation_jdk_no_verdict" in [e["event"] for e in j.events]
    report = chain.chain_paths(tmp_path / "run").report_md.read_text(encoding="utf-8")
    assert f"JDK(버전 8)로 한 조치 전 빌드가 제한 시간 {minutes:g}분 안에 끝나지 않았습니다." in report
    assert "모두" not in report.split("## ", 1)[0] and "빌드했습니다" not in report.split("## ", 1)[0]
    s = chain.summary(out, tmp_path / "run")
    assert s["jdk"]["reason"] == "asis" and remediation_jdk_line_ko(s) == ""


def test_a_failed_asis_attempt_and_a_timed_out_server_attempt_are_said_as_what_they_were(tmp_path, ivas_env):
    from sbmig.core.models import CaseType, RunReport, utcnow
    from sbmig.report.markdown import render_remediation_flow
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    home = str(jdk8.absolute())
    cfg = with_build(make_cfg(), tmp_path, str(jdk8))
    minutes = cfg.remediation.build_timeout_minutes
    timed_out = BuildOutcome(ok=False, exit_code=None, timed_out=True, log="baseline/build-jdk21.log",
                             summary=f"timed out after {minutes * 60:.0f}s")
    m = JdkMaven(fail_on=(home,), outcomes=[timed_out])
    out, _ = only(tmp_path / "run", _zip(tmp_path, {"pom.xml": POM8, **APP}), cfg=cfg,
                  comps=one_fix_components(maven=m))
    assert out.status == FAILED and out.reason == "baseline_build_failed"
    assert [(a["major"], a["ok"], a["ended"]) for a in out.jdk.tried] == [(8, False, True), (21, False, False)]
    assert out.jdk.tried[1]["error"] == f"timed out after {minutes * 60:.0f} s"
    assert out.message.startswith(f"the baseline build failed on Java 8, and the build on Java 21 did not finish "
                                  f"within {minutes:g} minutes | Java 8: ")
    report = chain.chain_paths(tmp_path / "run").report_md.read_text(encoding="utf-8")
    head = report.split("## 처리 기록", 1)[0]
    assert (f"JDK(버전 8)로 한 조치 전 빌드는 실패했고, JDK(버전 21)로 다시 한 빌드는 제한 시간 {minutes:g}분 안에 "
            "끝나지 않았습니다.") in head
    assert "모두" not in head and "빌드 오류와 빌드 시간 확인하기" in head
    s = chain.summary(out, tmp_path / "run")
    assert s["jdk"]["tried_ended"] == [True, False]
    r = RunReport(run_id="r1", project_name="app", case_type=CaseType.UNKNOWN, started_at=utcnow(), flow="remediation",
                  remediation=s)
    ko, en = render_remediation_flow(r, "ko"), render_remediation_flow(r, "en")
    assert "모두" not in ko and "제한 시간" in ko
    assert "did not finish (timed out)" in en and "failed on the server's Java 21 too" not in en


def test_an_old_state_without_the_flow_field_resumed_without_a_report_gets_the_migrations_scope(tmp_path, ivas_env):
    """The documented limit: a state written before the field existed, with no `report.json`, is taken as chained."""
    from .test_chain import Journal
    fx = ScopeFixer()
    stop = {"on": False}
    m = JdkMaven(outcomes=[True, False, True], on_package=lambda p: stop.update(on=True))
    cfg = with_build(make_cfg(), tmp_path, None)
    comps = one_fix_components(maven=m, fixer=fx)
    run_dir = tmp_path / "run"
    chain.run_only(run_dir, _zip(tmp_path, {"pom.xml": POM17, **APP}), cfg, run_id="run-1", journal=Journal(),
                   stop=lambda: stop["on"], components=comps)
    state_file = chain.chain_paths(run_dir).state
    data = read_json(state_file)
    del data["flow"]                                       # as the code before this field wrote it
    state_file.write_text(json.dumps(data), encoding="utf-8")
    m.on_package = None
    out = chain.resume(run_dir, cfg, journal=Journal(), stop=lambda: False, components=comps)
    assert out.status == SUCCEEDED, out.message
    assert fx.scopes == [None]


# ---------------------------------------------------------------------------- what the web serves
def test_no_served_file_of_a_remediation_only_run_names_the_jdk_folder_or_the_setting(tmp_path, ivas_env):
    from sbmig.core.models import CaseType, RunReport, utcnow
    from sbmig.remediations.service import _FIXED_FILES
    from sbmig.report.markdown import render_remediation_flow
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    home = str(jdk8.absolute())
    for case_name, fail_on in (("asis", ()), ("fallback", (home,)), ("both", (home, ""))):
        m = JdkMaven(fail_on=fail_on)
        run_dir = tmp_path / f"run-{case_name}"
        out, _ = only(run_dir, _zip(tmp_path / case_name, {"pom.xml": POM8, **APP}),
                      cfg=with_build(make_cfg(), tmp_path, str(jdk8)), comps=one_fix_components(maven=m))
        paths = chain.chain_paths(run_dir)
        summary = chain.summary(out, run_dir)
        r = RunReport(run_id="r1", project_name="app", case_type=CaseType.UNKNOWN, started_at=utcnow(),
                      flow="remediation", remediation=summary)
        served = {"run report.json (remediation part)": json.dumps(summary),
                  "run report.md (ko)": render_remediation_flow(r, "ko"),
                  "run report.md (en)": render_remediation_flow(r, "en")}
        # 조치 API가 내주는 파일. 운영 로그(journal.jsonl, remediation.log)와 ZIP은 따로 본다
        for name, where in _FIXED_FILES.items():
            if name in ("journal.jsonl", "remediation.log") or name.endswith(".zip"):
                continue
            f = where(paths)
            if f.is_file():
                served[name] = f.read_text(encoding="utf-8", errors="replace")
        for name, text in served.items():
            assert home not in text and str(jdk8) not in text, (case_name, name)
            assert "asis_java_home" not in text, (case_name, name)
        # 재개에 필요한 폴더는 state.json에만 있다
        assert (home in paths.state.read_text(encoding="utf-8")) == (case_name == "asis")


# ---------------------------------------------------------------------------- sentences
def test_a_project_without_a_declared_level_is_not_said_to_be_written_for_it():
    view = {"major": 8, "source": "asis", "server": 21, "level": None, "reason": "asis"}
    assert remediation_jdk_line_ko({"jdk": view}) == "이 프로젝트는 pom에 Java 버전이 적혀 있지 않아 JDK(버전 8)로 빌드했습니다."
    assert "no Java level declared in the poms" in remediation_jdk_line_en({"jdk": view})


def test_a_run_that_ended_not_ready_is_not_said_to_have_built_with_the_jdk():
    view = {"major": 8, "source": "asis", "server": 21, "level": 8, "reason": "asis"}
    rem = {"reason": "not_ready", "jdk": view}
    assert remediation_jdk_line_ko(rem) == ""
    en = remediation_jdk_line_en(rem)
    assert en.startswith("- JDK: this run builds with Java 8 (project Java level 8)") and "every build" not in en


def test_the_korean_guide_says_both_failed_once(tmp_path, ivas_env):
    from sbmig.core.models import CaseType, RunReport, utcnow
    from sbmig.report.markdown import render_remediation_flow
    jdk8 = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    m = JdkMaven(fail_on=(str(jdk8.absolute()), ""))
    out, _ = only(tmp_path / "run", _zip(tmp_path, {"pom.xml": POM8, **APP}),
                  cfg=with_build(make_cfg(), tmp_path, str(jdk8)), comps=one_fix_components(maven=m))
    r = RunReport(run_id="r1", project_name="app", case_type=CaseType.UNKNOWN, started_at=utcnow(), flow="remediation",
                  remediation=chain.summary(out, tmp_path / "run"))
    text = render_remediation_flow(r, "ko")
    assert text.count("모두에서 실패했습니다") + text.count("모두 실패했습니다") == 1, text


# ---------------------------------------------------------------------------- odd stored values
@pytest.mark.parametrize("change", ["relative-home", "jdk-string", "tried-string", "major-word", "attempt-major-word",
                                    "level-word"])
def test_an_odd_stored_record_ends_not_ready_without_an_exception(tmp_path, change):
    home = fake_jdk(tmp_path / "jdk8", "1.8.0_362")
    state, paths, cfg = _halted(tmp_path, str(home))
    data = state.to_dict()
    if change == "relative-home":
        data["jdk"]["home"] = "jdk8"
    elif change == "jdk-string":
        data["jdk"] = "Java 8"
    elif change == "tried-string":
        data["jdk"]["tried"] = "8"
    elif change == "attempt-major-word":
        data["jdk"]["tried"] = [{"major": "eight", "source": "asis", "ok": False, "error": "x", "log": "b.log"}]
    elif change == "level-word":
        data["jdk"]["level"] = "1.8"
    else:
        data["jdk"]["major"] = "eight"
    odd = RemediationState.from_dict(data)
    m = JdkMaven()
    rec = Recorder()
    out = graph.run_remediation(odd, paths, cfg, one_fix_components(maven=m), save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert out.status == FAILED and out.reason == "not_ready" and m.calls == [] and m.java_home is None
    assert out.message in (graph.JDK_RECORD_BAD, graph.JDK_GONE.format(m=8))
    assert chain.summary(out, paths.root.parent).get("jdk") is None or change == "relative-home"
    assert paths.report_md.is_file()
