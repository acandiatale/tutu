"""graph.py, contract v2.1z-el rule 3b: a raise that leaves another artifact without a release is put back.

When a round's candidate build fails because Maven could not FIND an artifact that no applied proposal is about, at
a version that an applied proposal set (case i), or because Maven's model says a version is missing while the round
raised a parent / BOM (case ii), no source edit can help: those proposals are put back before the build fix loop and
before the no-hint take-back, the candidate is made again from what is left and built once more, and each proposal
put back becomes a `manual_review` residual that names the stranded artifact.

The Maven text below is real output of Maven 3.9.10 on JDK 21 (a project depending on
`org.springframework:spring-jcl:${spring.version}` with 7.0.2, and one importing `spring-framework-bom` 7.0.2 with a
versionless `spring-jcl`), with the local path of the pom replaced. Everything else is a fake."""
from __future__ import annotations

import json

import pytest

from sbmig.remediations import graph, i18n
from sbmig.remediations.models import (FAILED, INCOMPLETE, STOPPED, BuildOutcome, Finding, Proposal, RemediationState,
                                       RoundPlan, TextEdit)

from .fakes import (FakeMaven, FakeScanner, FakeVersions, Recorder, ScriptedPlanner, finding, make_cfg,
                    make_components, make_run, scan_result)

SF = "org.springframework"
POM = """<project>
  <modelVersion>4.0.0</modelVersion>
  <groupId>example</groupId>
  <artifactId>app</artifactId>
  <version>0.1</version>
  <properties>
    <spring.version>6.2.10</spring.version>
    <spring-web.version>6.2.10</spring-web.version>
    <bom.version>6.2.10</bom.version>
  </properties>
  <dependencies>
    <dependency>
      <groupId>example</groupId>
      <artifactId>lib</artifactId>
      <version>1.0</version>
    </dependency>
    <dependency>
      <groupId>com.example.corp</groupId>
      <artifactId>corp-lib</artifactId>
      <version>1.0</version>
    </dependency>
  </dependencies>
</project>
"""
FILES = {"pom.xml": POM, "src/main/java/App.java": "class App {}\n"}

# Maven 3.9.10, JDK 21: `mvn -B -ntp clean package -Dmaven.test.skip=true`, spring-jcl 7.0.2 (no such release)
CASE_I_LOG = """[INFO] Scanning for projects...
[INFO]
[INFO] -------------------------< com.example:case-i >-------------------------
[INFO] Building case-i 1.0.0
[INFO]   from pom.xml
[INFO] --------------------------------[ jar ]---------------------------------
[WARNING] The POM for org.springframework:spring-jcl:jar:7.0.2 is missing, no dependency information available
[INFO] ------------------------------------------------------------------------
[INFO] BUILD FAILURE
[INFO] ------------------------------------------------------------------------
[INFO] Total time:  2.316 s
[INFO] ------------------------------------------------------------------------
[ERROR] Failed to execute goal on project case-i: Could not resolve dependencies for project com.example:case-i:jar:1.0.0
[ERROR] dependency: org.springframework:spring-jcl:jar:7.0.2 (compile)
[ERROR] \tCould not find artifact org.springframework:spring-jcl:jar:7.0.2 in central (https://repo.maven.apache.org/maven2)
[ERROR] -> [Help 1]
[ERROR]
[ERROR] To see the full stack trace of the errors, re-run Maven with the -e switch.
[ERROR] Re-run Maven using the -X switch to enable full debug logging.
[ERROR]
[ERROR] For more information about the errors and possible solutions, please read the following articles:
[ERROR] [Help 1] http://cwiki.apache.org/confluence/display/MAVEN/DependencyResolutionException
"""
# the same build again with the failure cached in the local repository (what a build without `-U` prints)
CASE_I_CACHED_LOG = CASE_I_LOG.replace(
    "\\tCould not find artifact org.springframework:spring-jcl:jar:7.0.2 in central (https://repo.maven.apache.org/maven2)",
    "\\torg.springframework:spring-jcl:jar:7.0.2 was not found in https://repo.maven.apache.org/maven2 during a previous "
    "attempt. This failure was cached in the local repository and resolution is not reattempted until the update "
    "interval of central has elapsed or updates are forced")
# Maven 3.9.10, JDK 21: spring-framework-bom 7.0.2 imported, `spring-jcl` declared without a version
CASE_II_LOG = """[INFO] Scanning for projects...
[ERROR] [ERROR] Some problems were encountered while processing the POMs:
[ERROR] 'dependencies.dependency.version' for org.springframework:spring-jcl:jar is missing. @ line 26, column 17
 @
[ERROR] The build could not read 1 project -> [Help 1]
[ERROR]
[ERROR]   The project com.example:case-ii:1.0.0 (/work/case-ii/pom.xml) has 1 error
[ERROR]     'dependencies.dependency.version' for org.springframework:spring-jcl:jar is missing. @ line 26, column 17
[ERROR]
[ERROR] To see the full stack trace of the errors, re-run Maven with the -e switch.
[ERROR] Re-run Maven using the -X switch to enable full debug logging.
[ERROR]
[ERROR] For more information about the errors and possible solutions, please read the following articles:
[ERROR] [Help 1] http://cwiki.apache.org/confluence/display/MAVEN/ProjectBuildingException
"""
LISTING = {f"{SF}:spring-jcl": ["6.2.10", "6.2.11", "6.2.19", "7.0.0-M1"],
           f"{SF}:spring-core": ["6.2.10", "7.0.2"], "example:lib": ["1.0", "1.1"]}
JCL_LINE = ("version 7.0.2 cannot be used: with it the build asks for org.springframework:spring-jcl:7.0.2, which "
            "Maven could not find (the newest release of org.springframework:spring-jcl the repository lists is "
            "6.2.19); the change was put back")


def raise_core(no_hint=False, pid="p-1-1"):
    return Proposal(id=pid, round=1, ga=f"{SF}:spring-core", from_version="6.2.10", to_version="7.0.2",
                    kind="property_version", risks=["no_hint"] if no_hint else [], evidence="repository:nexus.invalid",
                    finding_ids=["CVE-2026-1000"],
                    edits=[TextEdit(pom="pom.xml", line=7, old="<spring.version>6.2.10", new="<spring.version>7.0.2")])


def raise_web(pid="p-1-3"):
    return Proposal(id=pid, round=1, ga=f"{SF}:spring-web", from_version="6.2.10", to_version="7.0.2",
                    kind="property_version", evidence="repository:nexus.invalid", finding_ids=["CVE-2026-1001"],
                    edits=[TextEdit(pom="pom.xml", line=8, old="<spring-web.version>6.2.10",
                                    new="<spring-web.version>7.0.2")])


def raise_bom(pid="p-1-1"):
    return Proposal(id=pid, round=1, ga=f"{SF}:spring-framework-bom", from_version="6.2.10", to_version="7.0.2",
                    kind="bom_version", risks=["bom"], evidence="policy:pins", finding_ids=["CVE-2026-1000"],
                    edits=[TextEdit(pom="pom.xml", line=9, old="<bom.version>6.2.10", new="<bom.version>7.0.2")])


def fix_lib(pid="p-1-2"):
    return Proposal(id=pid, round=1, ga="example:lib", from_version="1.0", to_version="1.1", kind="direct_version",
                    evidence="repository:nexus.invalid", finding_ids=["CVE-2026-0001"],
                    edits=[TextEdit(pom="pom.xml", line=15, old="<version>1.0", new="<version>1.1")])


class NoFixer:
    """The build fix loop must not run for a failure no source edit can help."""

    def __init__(self):
        self.calls = 0

    def run(self, *a, **k):
        self.calls += 1
        raise AssertionError("the build fix loop ran")


CORE = finding(ga=f"{SF}:spring-core", version="6.2.10", cve="CVE-2026-1000")
WEB = finding(ga=f"{SF}:spring-web", version="6.2.10", cve="CVE-2026-1001")
LIB = finding()


class LimitedMaven(FakeMaven):
    """A scripted fake build with a call limit: a loop of the tries fails the test instead of hanging it."""

    def package(self, project, log_path, stop=None, targets=None):
        assert len(self.package_calls) < 30, "more than 30 builds: the tries do not end"
        return super().package(project, log_path, stop, targets)


def go(tmp_path, props, outcomes, logs, *, final=None, cfg=None, rec=None, fixer=None, listing=None, on_package=None,
       base=None):
    state, paths = make_run(tmp_path, FILES)
    rec = rec or Recorder()
    maven = LimitedMaven(outcomes=outcomes, logs=logs, on_package=on_package)
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(*(base or [CORE, LIB]))],
                          "final-r1": [final or scan_result(CORE)], "final-r2": [final or scan_result(CORE)]}),
        maven=maven, versions=FakeVersions(LISTING if listing is None else listing),
        fixer=None if fixer is False else fixer if fixer is not None else NoFixer(),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="", proposals=props)]))
    out = graph.run_remediation(state, paths, cfg or make_cfg(max_rounds=1), comps, save=rec.save,
                                journal=rec.journal, stop=rec.stop)
    return out, paths, rec, maven, comps


def fail(log="rounds/1/build.log"):
    return BuildOutcome(ok=False, exit_code=1, log=log, summary="[ERROR] BUILD FAILURE")


def text(t):
    return lambda project: t


OK = text("[INFO] BUILD SUCCESS\n")


def names(rec):
    return [e["event"] for e in rec.events]


def ev(rec, name):
    return [e for e in rec.events if e["event"] == name]


def decisions(paths, r=1):
    plan = RoundPlan.from_dict(json.loads(paths.plan(r).read_text(encoding="utf-8")))
    return [(p.id, p.decision) for p in plan.proposals]


def residual(out, ga):
    return next(x for x in out.residuals if x.ga == ga)


# ------------------------------------------------------------------------------------------------ case (i)
@pytest.mark.parametrize("log", [CASE_I_LOG, CASE_I_CACHED_LOG], ids=["could-not-find", "cached"])
def test_a_raise_that_strands_spring_jcl_is_put_back_and_the_other_fix_is_delivered(tmp_path, log):
    fixer = NoFixer()
    out, paths, rec, maven, _ = go(tmp_path, [raise_core(), fix_lib()], [True, fail(), True], [OK, text(log), OK],
                                   fixer=fixer)
    assert out.status == INCOMPLETE, (out.status, out.reason, out.message)
    assert fixer.calls == 0
    assert "failed_candidate_delivered" not in names(rec) and "no_hint_taken_back" not in names(rec)
    put = ev(rec, "strands_artifact_put_back")
    assert [(e["proposal"], e["ga"], e["from"], e["to"], e["stranded"]) for e in put] == [
        ("p-1-1", f"{SF}:spring-core", "6.2.10", "7.0.2", f"{SF}:spring-jcl")]
    assert "spring-jcl:jar:7.0.2" in put[0]["error"]
    assert [{k: e[k] for k in ("round", "ok", "applied", "put_back")} for e in ev(rec, "strands_artifact_rebuilt")] == [
        {"round": 1, "ok": True, "applied": ["p-1-2"], "put_back": ["p-1-1"]}]
    assert decisions(paths) == [("p-1-1", graph.D_STRANDS), ("p-1-2", "auto")]
    rs = out.rounds[0]
    assert rs.applied == ["p-1-2"] and rs.committed and rs.build.ok
    assert out.delivery is not None and out.delivery.build_ok
    pom = (paths.accepted / "pom.xml").read_text(encoding="utf-8")
    assert "<spring.version>6.2.10</spring.version>" in pom and "<version>1.1</version>" in pom
    r = residual(out, f"{SF}:spring-core")
    assert r.reason == "manual_review" and r.detail == JCL_LINE
    assert r.facts == {"why": "strands_artifact", "target": "7.0.2", "stranded": f"{SF}:spring-jcl",
                       "newest": "6.2.19", "error": put[0]["error"], "put_back": "p-1-1"}
    rd = paths.round_dir(1)
    assert (rd / "build.log").read_text(encoding="utf-8") == log                   # the failure stays
    assert (rd / graph.STRANDS_LOG).is_file() and rs.build.log == f"rounds/1/{graph.STRANDS_LOG}"
    # the border with i18n.py: the Korean line of the residual is the rule's text, and the report shows it
    ko = i18n.ko_display(r.detail)
    assert ko != r.detail and "되돌렸습니다" in ko and "6.2.19" in ko
    md = paths.report_md.read_text(encoding="utf-8")
    block = md.split(f"### `{SF}:spring-core` 6.2.10", 1)[1]
    assert i18n.ko_text(r.detail) in block
    assert "`org.springframework:spring-jcl` 라이브러리를 더 쓰지 않아도 되는지" in block
    assert "- 조치하지 못한 이유: 7.0.2 버전으로는 올릴 수 없습니다." in block            # F8: nothing applied elsewhere
    assert "sbmig는 의존성을 빼거나 바꾸지 않습니다." in block
    assert "## 조치 완료 — 라이브러리 1개" in md


def test_without_a_listing_the_sentence_has_no_newest(tmp_path):
    out, *_ = go(tmp_path, [raise_core(), fix_lib()], [True, fail(), True], [OK, text(CASE_I_LOG), OK],
                 listing={"example:lib": ["1.0", "1.1"]})
    r = residual(out, f"{SF}:spring-core")
    assert r.detail == ("version 7.0.2 cannot be used: with it the build asks for org.springframework:spring-jcl:7.0.2, "
                        "which Maven could not find; the change was put back")
    assert "newest" not in r.facts


def test_every_proposal_with_that_target_goes_back_together_and_says_so(tmp_path):
    out, paths, rec, *_ = go(tmp_path, [raise_core(), fix_lib(), raise_web()], [True, fail(), True],
                             [OK, text(CASE_I_LOG), OK], base=[CORE, LIB, WEB])
    assert [e["proposal"] for e in ev(rec, "strands_artifact_put_back")] == ["p-1-1", "p-1-3"]
    assert decisions(paths) == [("p-1-1", graph.D_STRANDS), ("p-1-2", "auto"), ("p-1-3", graph.D_STRANDS)]
    core, web = residual(out, f"{SF}:spring-core"), residual(out, f"{SF}:spring-web")
    assert core.detail == JCL_LINE + f" together with {SF}:spring-web"
    assert web.detail.endswith(f"; the change was put back together with {SF}:spring-core")
    assert core.facts["with"] == f"{SF}:spring-web" and web.facts["with"] == f"{SF}:spring-core"
    assert out.rounds[0].applied == ["p-1-2"] and out.rounds[0].committed


def test_nothing_left_ends_like_a_round_with_nothing_to_apply(tmp_path):
    out, paths, rec, maven, _ = go(tmp_path, [raise_core()], [True, fail()], [OK, text(CASE_I_LOG)],
                                   base=[CORE], final=scan_result(CORE))
    assert out.status == INCOMPLETE and "strands_artifact_rebuilt" not in names(rec)
    assert len(maven.package_calls) == 2                       # the baseline and the one failed candidate
    assert out.delivery is not None and out.delivery.round == 0 and out.delivery.build_ok
    assert out.rounds[0].applied == [] and not out.rounds[0].committed


def test_a_version_chosen_without_a_hint_is_put_back_by_this_rule_first(tmp_path):
    out, paths, rec, *_ = go(tmp_path, [raise_core(no_hint=True), fix_lib()], [True, fail(), True],
                             [OK, text(CASE_I_LOG), OK], cfg=make_cfg(max_rounds=1, no_hint_fix_loop=True))
    assert "no_hint_taken_back" not in names(rec) and "remediation_fix_start" not in names(rec)
    assert [e["proposal"] for e in ev(rec, "strands_artifact_put_back")] == ["p-1-1"]
    assert residual(out, f"{SF}:spring-core").detail == JCL_LINE
    assert out.rounds[0].applied == ["p-1-2"] and out.rounds[0].committed


def test_a_later_round_does_not_propose_the_same_raise_again(tmp_path):
    state, paths = make_run(tmp_path, FILES)
    rec = Recorder()
    second = RoundPlan(round=2, source_tree_hash="", policy_hash="", proposals=[raise_core(pid="p-2-1")])
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(CORE, LIB)], "final-r1": [scan_result(CORE)],
                          "final-r2": [scan_result(CORE)]}),
        maven=LimitedMaven(outcomes=[True, fail(), True], logs=[OK, text(CASE_I_LOG), OK]),
        versions=FakeVersions(LISTING), fixer=NoFixer(),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                        proposals=[raise_core(), fix_lib()]), second]))
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=2), comps, save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert decisions(paths, 2) == [("p-2-1", graph.D_STRANDS_SKIPPED)]           # F5: never applied in round 2
    assert ev(rec, "strands_artifact_not_again")[0]["proposal"] == "p-2-1"
    plan2 = RoundPlan.from_dict(json.loads(paths.plan(2).read_text(encoding="utf-8")))
    assert plan2.residuals[0].detail == JCL_LINE + "; not proposed again in this run"
    assert out.status == INCOMPLETE and len([x for x in out.residuals if x.ga == f"{SF}:spring-core"]) == 1
    md = paths.report_md.read_text(encoding="utf-8")
    round2 = md.split("라운드 2**", 1)[1].split("\n**", 1)[0]
    assert "앞 라운드에서 되돌려 다시 올리지 않음" in round2 and "다른 라이브러리 때문에 되돌림" not in round2


# ------------------------------------------------------------------------------------------------ case (ii)
def test_a_bom_raise_that_leaves_a_version_unmanaged_is_put_back(tmp_path):
    fixer = NoFixer()
    out, paths, rec, *_ = go(tmp_path, [raise_bom(), fix_lib()], [True, fail(), True], [OK, text(CASE_II_LOG), OK],
                             fixer=fixer)
    assert out.status == INCOMPLETE and fixer.calls == 0 and "failed_candidate_delivered" not in names(rec)
    # F3: the residual is the vulnerable library behind the BOM raise; the BOM is a fact
    assert not any(x.ga == f"{SF}:spring-framework-bom" for x in out.residuals)
    r = residual(out, f"{SF}:spring-core")
    assert (r.version, r.origin, r.finding_ids) == ("6.2.10", "direct_literal", ["CVE-2026-1000"])
    # G2: the detail and the to-do name the BOM that was raised
    assert r.detail == ("version 7.0.2 of org.springframework:spring-framework-bom cannot be used: with it nothing "
                        "manages the version of org.springframework:spring-jcl any more; the change was put back")
    assert r.facts["stranded"] == f"{SF}:spring-jcl" and "newest" not in r.facts
    assert r.facts["via"] == f"{SF}:spring-framework-bom"
    assert r.facts["error"].startswith("'dependencies.dependency.version' for org.springframework:spring-jcl:jar is "
                                       "missing.")
    assert out.rounds[0].applied == ["p-1-2"] and out.rounds[0].committed
    assert i18n.ko_display(r.detail) != r.detail
    md = paths.report_md.read_text(encoding="utf-8")
    assert ("pom에 `org.springframework:spring-jcl`의 버전을 직접 적은 뒤 `org.springframework:spring-framework-bom`의 "
            "버전을 올려 주세요") in md
    block = md.split(f"### `{SF}:spring-core` 6.2.10", 1)[1].split("\n## ", 1)[0]
    assert i18n.ko_text(r.detail) in block
    assert f"### `{SF}:spring-framework-bom`" not in md                     # the block is the vulnerable library
    assert "이번 실행에서 다루지 않았습니다" not in md and "그 밖의 라이브러리" not in md
    assert "| 직접 확인 필요 | 1개 |" in md


def test_a_missing_version_without_a_parent_or_bom_raise_is_not_this_rule(tmp_path):
    ref = go(tmp_path / "ref", [raise_core(), fix_lib()], [True, fail()], [OK, text(CASE_II_LOG)], fixer=False)
    assert ref[0].status == FAILED and "strands_artifact_put_back" not in names(ref[2])


# ------------------------------------------------------------------------------------------------ not this rule
def _today(tmp_path, monkeypatch, props, log, outcomes=None):
    """The same run twice: with the rule and with `_stranded` answering nothing (the flow before the rule)."""
    outcomes = outcomes or [True, fail()]
    out, paths, rec, *_ = go(tmp_path / "new", props, list(outcomes), [OK, text(log)], fixer=False)
    with monkeypatch.context() as m:
        m.setattr(graph, "_stranded", lambda *a, **k: [])
        out0, paths0, rec0, *_ = go(tmp_path / "old", props, list(outcomes), [OK, text(log)], fixer=False)

    def view(o, p, r):
        d = o.to_dict()
        for k in ("created", "updated", "owner"):
            d.pop(k, None)
        return (json.dumps(d, sort_keys=True).replace(str(p.root), "<R>"),
                [json.dumps(e, sort_keys=True).replace(str(p.root), "<R>") for e in r.events],
                p.report_md.read_text(encoding="utf-8").replace(str(p.root), "<R>"))
    assert view(out, paths, rec) == view(out0, paths0, rec0)
    assert "strands_artifact_put_back" not in names(rec)
    return out


def test_a_failure_naming_a_proposals_own_artifact_is_todays_flow(tmp_path, monkeypatch):
    own = CASE_I_LOG.replace("org.springframework:spring-jcl:jar:7.0.2", "org.springframework:spring-core:jar:7.0.2")
    out = _today(tmp_path, monkeypatch, [raise_core(), fix_lib()], own)
    assert out.status == FAILED and out.reason == "candidate_build_failed"


def test_a_missing_artifact_at_a_version_no_proposal_set_is_todays_flow(tmp_path, monkeypatch):
    other = CASE_I_LOG.replace("org.springframework:spring-jcl:jar:7.0.2", "com.example:other:jar:9.9")
    out = _today(tmp_path, monkeypatch, [raise_core(), fix_lib()], other)
    assert out.status == FAILED


def test_a_transfer_error_is_not_a_missing_artifact(tmp_path, monkeypatch):
    transfer = CASE_I_LOG.replace(
        "Could not find artifact org.springframework:spring-jcl:jar:7.0.2 in central (https://repo.maven.apache.org/maven2)",
        "Could not transfer artifact org.springframework:spring-jcl:jar:7.0.2 from/to central "
        "(https://repo.maven.apache.org/maven2): Connection reset")
    _today(tmp_path, monkeypatch, [raise_core(), fix_lib()], transfer)


def test_an_ordinary_compile_failure_is_todays_flow(tmp_path, monkeypatch):
    compile_log = ("[ERROR] COMPILATION ERROR : \n[ERROR] /work/src/main/java/App.java:[3,5] cannot find symbol\n"
                   "[INFO] BUILD FAILURE\n")
    _today(tmp_path, monkeypatch, [raise_core(), fix_lib()], compile_log)


def test_a_parent_pom_that_cannot_be_resolved_is_todays_flow(tmp_path, monkeypatch):
    parent = ("[ERROR] [ERROR] Some problems were encountered while processing the POMs:\n"
              "[ERROR] Non-resolvable parent POM for example:app:0.1: Could not find artifact "
              "com.example.inhouse:base-parent:pom:7.0.2 in central (https://repo.maven.apache.org/maven2) and "
              "'parent.relativePath' points at no local POM @ line 3, column 11\n[INFO] BUILD FAILURE\n")
    _today(tmp_path, monkeypatch, [raise_core(), fix_lib()], parent)


# ------------------------------------------------------------------------------------------------ stop and resume
class Killed(BaseException):
    """The pod dies (not an Exception: nothing in the graph catches it)."""


def _ref(tmp_path):
    out, paths, *_ = go(tmp_path, [raise_core(), fix_lib()], [True, fail(), True], [OK, text(CASE_I_LOG), OK])
    return _final(out, paths)


def _final(out, paths):
    rs = out.rounds[0]
    return {"status": out.status, "reason": out.reason, "applied": list(rs.applied), "committed": rs.committed,
            "decisions": decisions(paths), "facts": dict(residual(out, f"{SF}:spring-core").facts),
            "detail": residual(out, f"{SF}:spring-core").detail,
            "pom": (paths.accepted / "pom.xml").read_text(encoding="utf-8")}


def _resume(rec, paths, outcomes, logs):
    rec2 = Recorder()
    saved = RemediationState.from_dict(rec.saves[-1])
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(CORE, LIB)], "final-r1": [scan_result(CORE)]}),
        maven=LimitedMaven(outcomes=outcomes, logs=logs), versions=FakeVersions(LISTING), fixer=NoFixer(),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                        proposals=[raise_core(), fix_lib()])]))
    out = graph.run_remediation(saved, paths, make_cfg(max_rounds=1), comps, save=rec2.save, journal=rec2.journal,
                                stop=rec2.stop)
    return out, rec2


def test_a_stop_before_the_put_back_stops_and_a_resume_puts_back(tmp_path):
    ref = _ref(tmp_path / "ref")
    rec = Recorder()
    n = {"calls": 0}

    def on_package(project):
        n["calls"] += 1
        if n["calls"] == 2:
            rec.stop_flag = True                            # asked to stop during the failing candidate build
    out, paths, *_ = go(tmp_path / "run", [raise_core(), fix_lib()], [True, fail()], [OK, text(CASE_I_LOG)],
                        rec=rec, on_package=on_package)
    assert out.status == STOPPED and "strands_artifact_put_back" not in names(rec)
    out2, rec2 = _resume(rec, paths, [fail(), True], [text(CASE_I_LOG), OK])
    assert [e["proposal"] for e in ev(rec2, "strands_artifact_put_back")] == ["p-1-1"]
    assert _final(out2, paths) == ref


def test_a_kill_during_the_build_after_the_put_back_resumes_without_the_raise(tmp_path):
    ref = _ref(tmp_path / "ref")
    rec = Recorder()
    n = {"calls": 0}

    def on_package(project):
        n["calls"] += 1
        if n["calls"] == 3:
            raise Killed()                                  # during the build of what is left
    with pytest.raises(Killed):
        go(tmp_path / "run", [raise_core(), fix_lib()], [True, fail(), True], [OK, text(CASE_I_LOG)], rec=rec,
           on_package=on_package)
    assert rec.saves[-1]["next_node"] == "build" and rec.saves[-1]["rounds"][0]["applied"] == ["p-1-2"]
    paths = make_run(tmp_path / "run", FILES)[1]
    out, rec2 = _resume(rec, paths, [True], [OK])
    assert "strands_artifact_put_back" not in names(rec2)
    assert _final(out, paths) == ref
    rd = paths.round_dir(1)
    assert (rd / "build.log").read_text(encoding="utf-8") == CASE_I_LOG
    assert out.rounds[0].build.log == f"rounds/1/{graph.STRANDS_LOG}"


def test_a_kill_between_the_put_backs_plan_and_its_save_makes_the_candidate_again(tmp_path, monkeypatch):
    ref = _ref(tmp_path / "ref")
    rec = Recorder()
    real = graph.write_json_atomic
    hit = {"n": 0}

    def kill_after_plan(path, data):
        real(path, data)
        if path.name == "plan.json" and any(p.get("decision") == graph.D_STRANDS for p in data.get("proposals", [])) \
                and not hit["n"]:
            hit["n"] += 1
            raise Killed()                                  # the step's plan is written (first); its state is not saved
    monkeypatch.setattr(graph, "write_json_atomic", kill_after_plan)
    with pytest.raises(Killed):
        go(tmp_path / "run", [raise_core(), fix_lib()], [True, fail()], [OK, text(CASE_I_LOG)], rec=rec)
    monkeypatch.setattr(graph, "write_json_atomic", real)
    assert rec.saves[-1]["next_node"] == "build" and rec.saves[-1]["rounds"][0]["applied"] == ["p-1-1", "p-1-2"]
    paths = make_run(tmp_path / "run", FILES)[1]
    # the plan says p-1-1 is put back, the saved state has no residual for it: the plan follows the state (p-1-1 is
    # applied again), the build fails again and the rule puts the raise back once more
    out, rec2 = _resume(rec, paths, [fail(), True], [text(CASE_I_LOG), OK])
    assert _final(out, paths) == ref
    assert [e["proposals"] for e in ev(rec2, "strands_artifact_applied_again")] == [["p-1-1"]]


# ------------------------------------------------------------------------------------------------ F1: which proposals
SVC = """<project>
  <modelVersion>4.0.0</modelVersion>
  <groupId>example</groupId>
  <artifactId>{a}</artifactId>
  <version>0.1</version>
  <properties>
    <spring.version>6.2.10</spring.version>
  </properties>
</project>
"""
MSA_FILES = {"svc-a/pom.xml": SVC.format(a="svc-a"), "svc-b/pom.xml": SVC.format(a="svc-b")}


def raise_in(svc, pid):
    return Proposal(id=pid, round=1, ga=f"{SF}:spring-core", from_version="6.2.10", to_version="7.0.2",
                    kind="property_version", evidence="repository:nexus.invalid", finding_ids=["CVE-2026-1000"],
                    modules=[svc], edits=[TextEdit(pom=f"{svc}/pom.xml", line=7, old="<spring.version>6.2.10",
                                                   new="<spring.version>7.0.2")])


def test_separate_services_put_back_only_the_proposal_of_the_target_whose_log_names_the_artifact(tmp_path):
    state, paths = make_run(tmp_path, MSA_FILES)
    state.build_targets = ["svc-a", "svc-b"]
    rec = Recorder()
    failed_b = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build-svc-b.log",
                            summary="build target svc-b:\n[ERROR] Failed to execute goal on project svc-b")
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(CORE)], "final-r1": [scan_result(CORE)]}),
        maven=LimitedMaven(outcomes=[True, failed_b, True], logs=[OK, text(CASE_I_LOG), OK]),
        versions=FakeVersions(LISTING), fixer=NoFixer(),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                        proposals=[raise_in("svc-a", "p-1-1"), raise_in("svc-b", "p-1-2")])]))
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1), comps, save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert [e["proposal"] for e in ev(rec, "strands_artifact_put_back")] == ["p-1-2"]
    assert decisions(paths) == [("p-1-1", "auto"), ("p-1-2", graph.D_STRANDS)]
    assert out.rounds[0].applied == ["p-1-1"] and out.rounds[0].committed
    r = residual(out, f"{SF}:spring-core")
    assert r.modules == ["svc-b"] and "with" not in r.facts and "together with" not in r.detail
    assert "<spring.version>7.0.2" in (paths.accepted / "svc-a" / "pom.xml").read_text(encoding="utf-8")
    # F8: the block also holds svc-a's applied raise, so the reason names the module it is about
    md = paths.report_md.read_text(encoding="utf-8")
    assert "- 조치하지 못한 이유(`svc-b` 모듈): 7.0.2 버전으로는 올릴 수 없습니다." in md
    assert "- 조치하지 못한 이유: 7.0.2 버전으로는" not in md


def test_a_put_back_covering_the_whole_block_keeps_the_plain_reason_label(tmp_path):
    state, paths = make_run(tmp_path, MSA_FILES)
    state.build_targets = ["svc-a", "svc-b"]
    rec = Recorder()
    failed_b = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build-svc-b.log",
                            summary="build target svc-b:\n[ERROR] Failed to execute goal on project svc-b")
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(CORE, LIB)], "final-r1": [scan_result(CORE)]}),
        maven=LimitedMaven(outcomes=[True, failed_b, True], logs=[OK, text(CASE_I_LOG), OK]),
        versions=FakeVersions(LISTING), fixer=NoFixer(),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                        proposals=[raise_in("svc-b", "p-1-2")])]))
    graph.run_remediation(state, paths, make_cfg(max_rounds=1), comps, save=rec.save, journal=rec.journal,
                          stop=rec.stop)
    md = paths.report_md.read_text(encoding="utf-8")
    assert "- 조치하지 못한 이유: 7.0.2 버전으로는 올릴 수 없습니다." in md and "모듈):" not in md


def test_a_failed_target_that_cannot_be_told_puts_nothing_back(tmp_path):
    state, paths = make_run(tmp_path, MSA_FILES)
    state.build_targets = ["svc-a", "svc-b"]
    rec = Recorder()
    unnamed = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build.log", summary="[ERROR] BUILD FAILURE")
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(CORE)]}),
        maven=LimitedMaven(outcomes=[True, unnamed], logs=[OK, text(CASE_I_LOG)]),
        versions=FakeVersions(LISTING),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                        proposals=[raise_in("svc-a", "p-1-1"), raise_in("svc-b", "p-1-2")])]))
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1), comps, save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert "strands_artifact_put_back" not in names(rec) and out.status == FAILED


def raise_corp(pid="p-1-4"):
    return Proposal(id=pid, round=1, ga="com.example.corp:corp-lib", from_version="1.0", to_version="7.0.2",
                    kind="direct_version", evidence="repository:nexus.invalid", finding_ids=["CVE-2026-2000"],
                    edits=[TextEdit(pom="pom.xml", line=20, old="<version>1.0", new="<version>7.0.2")])


CORP = finding(ga="com.example.corp:corp-lib", version="1.0", cve="CVE-2026-2000")


def test_a_raise_of_another_group_to_the_same_number_stays(tmp_path):
    out, paths, rec, *_ = go(tmp_path, [raise_core(), raise_corp()], [True, fail(), True],
                             [OK, text(CASE_I_LOG), OK], base=[CORE, CORP], final=scan_result(CORE))
    assert [e["proposal"] for e in ev(rec, "strands_artifact_put_back")] == ["p-1-1"]
    assert decisions(paths) == [("p-1-1", graph.D_STRANDS), ("p-1-4", "auto")]
    assert residual(out, f"{SF}:spring-core").detail == JCL_LINE                  # no "together with corp-lib"
    assert out.rounds[0].applied == ["p-1-4"] and out.rounds[0].committed


# G1: a try that did not help is taken back before the next one. Logs of the culprit of ANOTHER group (s2-ab):
# alpha-lib 2.0 needs com.example.beta:beta-gone:2.0, which nobody has; beta-lib shares beta-gone's groupId
GONE_LOG = CASE_I_LOG.replace("org.springframework:spring-jcl:jar:7.0.2", "com.example.beta:beta-gone:jar:2.0")


def raise_ab(a, pid, line):
    return Proposal(id=pid, round=1, ga=a, from_version="1.0", to_version="2.0", kind="direct_version",
                    evidence="repository:nexus.invalid", finding_ids=[f"CVE-{pid}"],
                    edits=[TextEdit(pom="pom.xml", line=line, old="<version>1.0", new="<version>2.0")])


AB_POM = POM.replace("<groupId>example</groupId>\n      <artifactId>lib</artifactId>",
                     "<groupId>com.example.alpha</groupId>\n      <artifactId>alpha-lib</artifactId>").replace(
    "<groupId>com.example.corp</groupId>\n      <artifactId>corp-lib</artifactId>",
    "<groupId>com.example.beta</groupId>\n      <artifactId>beta-lib</artifactId>")
ALPHA, BETA = "com.example.alpha:alpha-lib", "com.example.beta:beta-lib"


def go_ab(tmp_path, outcomes, logs, cfg=None):
    state, paths = make_run(tmp_path, {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    rec = Recorder()
    base = [finding(ga=ALPHA, version="1.0", cve="CVE-p-1-1"), finding(ga=BETA, version="1.0", cve="CVE-p-1-2")]
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(*base)], "final-r1": [scan_result(base[0])]}),
        maven=LimitedMaven(outcomes=outcomes, logs=logs), versions=FakeVersions({}), fixer=NoFixer(),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                        proposals=[raise_ab(ALPHA, "p-1-1", 15), raise_ab(BETA, "p-1-2", 20)])]))
    out = graph.run_remediation(state, paths, cfg or make_cfg(max_rounds=1), comps, save=rec.save,
                                journal=rec.journal, stop=rec.stop)
    return out, paths, rec


def test_a_culprit_of_another_group_is_found_and_the_innocent_raise_is_delivered(tmp_path):
    # builds: baseline, both (fails on beta-gone), without beta (fails the same way), beta again without alpha (passes)
    out, paths, rec = go_ab(tmp_path, [True, fail(), fail(), True], [OK, text(GONE_LOG), text(GONE_LOG), OK])
    put = ev(rec, "strands_artifact_put_back")
    assert [(e["proposal"], e.get("trial")) for e in put] == [("p-1-2", True), ("p-1-1", True)]
    again = ev(rec, "strands_artifact_applied_again")
    assert [(e["proposals"], e["stranded"]) for e in again] == [(["p-1-2"], "com.example.beta:beta-gone")]
    assert decisions(paths) == [("p-1-1", graph.D_STRANDS), ("p-1-2", "auto")]
    assert out.rounds[0].applied == ["p-1-2"] and out.rounds[0].committed
    assert "<version>2.0</version>" in (paths.accepted / "pom.xml").read_text(encoding="utf-8").split("beta-lib", 1)[1]
    assert [x.ga for x in out.residuals if (x.facts or {}).get("why") == "strands_artifact"] == [ALPHA]
    a = residual(out, ALPHA)
    assert "trial" not in a.facts and "with" not in a.facts
    # H2: the failed try's log is kept; build-put-back.log is the build whose result is kept
    rd = paths.round_dir(1)
    assert (rd / "build-put-back-try1.log").read_text(encoding="utf-8") == GONE_LOG
    assert (rd / graph.STRANDS_LOG).read_text(encoding="utf-8") == OK(None)
    assert again[0]["log"] == "rounds/1/build-put-back-try1.log"
    assert a.detail == ("version 2.0 cannot be used: with it the build asks for com.example.beta:beta-gone:2.0, which "
                        "Maven could not find; the change was put back")
    md = paths.report_md.read_text(encoding="utf-8")
    assert "pom에서 그 의존성을 빼고 버전을 직접 올려 주세요." in md and "`-`" not in md          # no via: word for word


def test_when_neither_group_alone_helps_both_go_back_together(tmp_path):
    out, paths, rec = go_ab(tmp_path, [True, fail(), fail(), fail(), True],
                            [OK, text(GONE_LOG), text(GONE_LOG), text(GONE_LOG), OK])
    # the third step puts both back: nothing is left, so the round ends like one with nothing to apply
    assert [e["put_back"] for e in ev(rec, "strands_artifact_rebuilt")] == [["p-1-2"], ["p-1-1"]]
    assert [(e["proposal"], e.get("trial")) for e in ev(rec, "strands_artifact_put_back")][2:] == [
        ("p-1-2", None), ("p-1-1", None)]
    assert decisions(paths) == [("p-1-1", graph.D_STRANDS), ("p-1-2", graph.D_STRANDS)]
    by = {x.ga: x for x in out.residuals}
    assert by[ALPHA].facts["with"] == BETA and by[BETA].facts["with"] == ALPHA
    assert not any("trial" in (x.facts or {}) for x in out.residuals)
    assert out.rounds[0].applied == [] and not out.rounds[0].committed


def test_without_time_for_a_further_try_both_go_back_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(graph._Holder, "time_left", lambda self: 1.0)
    out, paths, rec = go_ab(tmp_path, [True, fail()], [OK, text(GONE_LOG)])
    assert [e["put_back"] for e in ev(rec, "strands_artifact_rebuilt")] == []           # nothing left to build
    assert [e["proposal"] for e in ev(rec, "strands_artifact_put_back")] == ["p-1-2", "p-1-1"]
    assert not any(e.get("trial") for e in ev(rec, "strands_artifact_put_back"))
    assert decisions(paths) == [("p-1-1", graph.D_STRANDS), ("p-1-2", graph.D_STRANDS)]


def test_a_kill_during_the_first_try_resumes_the_tries(tmp_path):
    ref, ref_paths, _ = go_ab(tmp_path / "ref", [True, fail(), fail(), True], [OK, text(GONE_LOG), text(GONE_LOG), OK])
    state, paths = make_run(tmp_path / "run", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    rec = Recorder()
    n = {"calls": 0}

    def on_package(project):
        n["calls"] += 1
        if n["calls"] == 3:
            raise Killed()                                      # during the build without beta-lib (the first try)
    base = [finding(ga=ALPHA, version="1.0", cve="CVE-p-1-1"), finding(ga=BETA, version="1.0", cve="CVE-p-1-2")]

    def comps(maven):
        return make_components(
            scan=FakeScanner({"baseline": [scan_result(*base)], "final-r1": [scan_result(base[0])]}), maven=maven,
            versions=FakeVersions({}), fixer=NoFixer(),
            plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                            proposals=[raise_ab(ALPHA, "p-1-1", 15), raise_ab(BETA, "p-1-2", 20)])]))
    with pytest.raises(Killed):
        graph.run_remediation(state, paths, make_cfg(max_rounds=1),
                              comps(LimitedMaven(outcomes=[True, fail(), fail()], logs=[OK, text(GONE_LOG)],
                                              on_package=on_package)),
                              save=rec.save, journal=rec.journal, stop=rec.stop)
    saved = RemediationState.from_dict(rec.saves[-1])
    assert any((x.facts or {}).get("trial") == "true" for x in saved.residuals)
    rec2 = Recorder()
    out = graph.run_remediation(saved, paths, make_cfg(max_rounds=1),
                                comps(LimitedMaven(outcomes=[fail(), True], logs=[text(GONE_LOG), OK])),
                                save=rec2.save, journal=rec2.journal, stop=rec2.stop)
    assert decisions(paths) == decisions(ref_paths) == [("p-1-1", graph.D_STRANDS), ("p-1-2", "auto")]
    assert [x.ga for x in out.residuals] == [x.ga for x in ref.residuals] == [ALPHA]
    assert out.rounds[0].applied == ["p-1-2"] and out.status == ref.status


# ------------------------------------------------------------------------------------------------ F2: not stranded
# Maven 3.9.10 (the reviewer's run r09-b1.3): the proposal's own artifact at its target has a parent POM nobody has
OWN_PARENT_LOG = """[INFO] BUILD FAILURE
[ERROR] Failed to execute goal on project app: Could not collect dependencies for project com.example:app:jar:1.0.0
[ERROR] Failed to read artifact descriptor for com.example.corp:corp-lib:jar:7.0.2
[ERROR] \tCaused by: The following artifacts could not be resolved: com.example.corp:corp-lib-parent:pom:7.0.2 (absent): Could not find artifact com.example.corp:corp-lib-parent:pom:7.0.2 in central (https://repo.maven.apache.org/maven2)
[ERROR] -> [Help 1]
"""


def test_a_missing_parent_of_the_proposals_own_artifact_is_todays_flow(tmp_path, monkeypatch):
    out = _today(tmp_path, monkeypatch, [raise_corp(), fix_lib()], OWN_PARENT_LOG)
    assert out.status == FAILED


def test_a_missing_artifact_of_type_pom_is_todays_flow(tmp_path, monkeypatch):
    pom_log = CASE_I_LOG.replace("spring-jcl:jar:7.0.2", "spring-jcl-parent:pom:7.0.2")
    _today(tmp_path, monkeypatch, [raise_core(), fix_lib()], pom_log)


def test_a_missing_import_pom_at_the_target_is_todays_flow(tmp_path, monkeypatch):
    imp = ("[ERROR] [ERROR] Some problems were encountered while processing the POMs:\n"
           "[ERROR] Non-resolvable import POM: The following artifacts could not be resolved: "
           "org.springframework:spring-framework-bom:pom:7.0.2 (absent): Could not find artifact "
           "org.springframework:spring-framework-bom:pom:7.0.2 in central (https://repo.maven.apache.org/maven2) "
           "@ line 12, column 19\n[INFO] BUILD FAILURE\n")
    _today(tmp_path, monkeypatch, [raise_core(), fix_lib()], imp)


# ------------------------------------------------------------------------------------------------ H1: stop / kill
def _ab_final(out, paths):
    return {"status": out.status, "applied": list(out.rounds[0].applied), "committed": out.rounds[0].committed,
            "decisions": decisions(paths),
            "residuals": sorted((x.ga, x.detail, tuple(sorted((x.facts or {}).items()))) for x in out.residuals),
            "pom": (paths.accepted / "pom.xml").read_text(encoding="utf-8"),
            "delivery": out.delivery.round if out.delivery else None}


CALL_LIMIT = 30          # a fake build or step called more often than this fails the test: a loop is a failure


class TreeMaven(FakeMaven):
    """Builds from the candidate it is given: the build fails on beta-gone exactly while alpha-lib is at 2.0."""

    def package(self, project, log_path, stop=None, targets=None):
        assert len(self.package_calls) < CALL_LIMIT, f"more than {CALL_LIMIT} builds: the tries do not end"
        pom = (project / "pom.xml").read_text(encoding="utf-8")
        bad = "<version>2.0</version>" in pom.split("alpha-lib", 1)[1].split("</dependency>", 1)[0]
        self.outcomes = [fail(f"rounds/1/{log_path.name}")] if bad else [True]
        self.logs = [text(GONE_LOG if bad else OK(None))]
        return super().package(project, log_path, stop, targets)


def _ab_comps(maven):
    base = [finding(ga=ALPHA, version="1.0", cve="CVE-p-1-1"), finding(ga=BETA, version="1.0", cve="CVE-p-1-2")]
    return make_components(
        scan=FakeScanner({"baseline": [scan_result(*base)], "final-r1": [scan_result(base[0])]}), maven=maven,
        versions=FakeVersions({}), fixer=NoFixer(),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                        proposals=[raise_ab(ALPHA, "p-1-1", 15), raise_ab(BETA, "p-1-2", 20)])]))


@pytest.mark.parametrize("how", ["stop", "kill"])
@pytest.mark.parametrize("point", ["after_undo", "after_save_before_plan"])
def test_a_stop_or_kill_between_the_tries_ends_like_the_uninterrupted_run(tmp_path, monkeypatch, how, point):
    ref_state, ref_paths = make_run(tmp_path / "ref", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    r0 = Recorder()
    ref_out = graph.run_remediation(ref_state, ref_paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()),
                                    save=r0.save, journal=r0.journal, stop=r0.stop)
    ref = _ab_final(ref_out, ref_paths)
    assert ref["decisions"] == [("p-1-1", graph.D_STRANDS), ("p-1-2", "auto")] and ref["applied"] == ["p-1-2"]
    state, paths = make_run(tmp_path / "run", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    rec = Recorder()
    hit = {"n": 0}
    if point == "after_undo":
        real = graph._undo_trial

        def hook(h):
            real(h)
            if not hit["n"]:
                hit["n"] += 1
                if how == "kill":
                    raise Killed()
                rec.stop_flag = True                            # the reviewer's window (s3-k2)
        monkeypatch.setattr(graph, "_undo_trial", hook)
    else:
        real_w = graph.write_json_atomic

        def hook_w(path, data):
            # the save of the second try is done; the plan that records it is not written yet
            if path.name == "plan.json" and not hit["n"] and any(
                    x.get("decision") == graph.D_STRANDS_TRIAL and x["id"] == "p-1-1" for x in data.get("proposals", [])):
                hit["n"] += 1
                if how == "kill":
                    raise Killed()
                rec.stop_flag = True
            return real_w(path, data)
        monkeypatch.setattr(graph, "write_json_atomic", hook_w)
    maven = TreeMaven()
    try:
        out = graph.run_remediation(state, paths, make_cfg(max_rounds=1), _ab_comps(maven), save=rec.save,
                                    journal=rec.journal, stop=rec.stop)
    except Killed:
        out = None
    monkeypatch.undo()
    assert hit["n"] == 1
    if out is not None and out.status != "STOPPED":
        # a stop that came too late for any check: the run ended by itself and must equal the reference
        assert _ab_final(out, paths) == ref
        return
    saved = RemediationState.from_dict(rec.saves[-1])
    if saved.status == "STOPPED":
        saved.status = "QUEUED"
    rec2 = Recorder()
    out2 = graph.run_remediation(saved, paths, make_cfg(max_rounds=1),
                                 _ab_comps(TreeMaven()),
                                 save=rec2.save, journal=rec2.journal, stop=rec2.stop)
    assert _ab_final(out2, paths) == ref
    assert not any("trial" in (x.facts or {}) for x in out2.residuals)
    assert graph.D_STRANDS_TRIAL not in [d for _i, d in decisions(paths)]


def test_a_try_without_its_residual_is_not_read_as_helped(tmp_path, monkeypatch):
    # the state the reviewer's s3-k2 saved: plan p-1-2 on trial, the trial residual gone
    ref_state, ref_paths = make_run(tmp_path / "ref", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    r0 = Recorder()
    ref = _ab_final(graph.run_remediation(ref_state, ref_paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()),
                                          save=r0.save, journal=r0.journal, stop=r0.stop), ref_paths)
    state, paths = make_run(tmp_path / "run", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    rec = Recorder()
    n = {"calls": 0}

    class KillOnTry(TreeMaven):
        def package(self, project, log_path, stop=None, targets=None):
            n["calls"] += 1
            if n["calls"] == 3:
                raise Killed()                                  # the build of the first try
            return super().package(project, log_path, stop, targets)
    with pytest.raises(Killed):
        graph.run_remediation(state, paths, make_cfg(max_rounds=1), _ab_comps(KillOnTry()), save=rec.save,
                              journal=rec.journal, stop=rec.stop)
    saved = RemediationState.from_dict(rec.saves[-1])
    assert ("p-1-2", graph.D_STRANDS_TRIAL) in decisions(paths)
    saved.residuals = []                                        # the trial residual is gone
    rec2 = Recorder()
    out = graph.run_remediation(saved, paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()), save=rec2.save,
                                journal=rec2.journal, stop=rec2.stop)
    assert _ab_final(out, paths) == ref
    assert [e["why"] for e in ev(rec2, "strands_artifact_applied_again") if "why" in e] == ["the try was not recorded"]


def test_a_stop_before_the_trys_build_is_not_read_as_helped(tmp_path):
    ref_state, ref_paths = make_run(tmp_path / "ref", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    r0 = Recorder()
    ref = _ab_final(graph.run_remediation(ref_state, ref_paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()),
                                          save=r0.save, journal=r0.journal, stop=r0.stop), ref_paths)
    state, paths = make_run(tmp_path / "run", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    rec = Recorder()
    n = {"calls": 0}

    class StopOnTry(TreeMaven):
        # like ServerMaven: a stop before the build starts gives a failed outcome without building
        def package(self, project, log_path, stop=None, targets=None):
            n["calls"] += 1
            if n["calls"] == 3:
                rec.stop_flag = True
                return BuildOutcome(ok=False, log=log_path.name, summary="stop requested before the build started")
            return super().package(project, log_path, stop, targets)
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1), _ab_comps(StopOnTry()), save=rec.save,
                                journal=rec.journal, stop=rec.stop)
    assert out.status == STOPPED and ("p-1-2", graph.D_STRANDS_TRIAL) in decisions(paths)
    saved = RemediationState.from_dict(rec.saves[-1])
    saved.status = "QUEUED"
    rec2 = Recorder()
    out2 = graph.run_remediation(saved, paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()), save=rec2.save,
                                 journal=rec2.journal, stop=rec2.stop)
    assert _ab_final(out2, paths) == ref


def test_a_kill_between_the_settles_plan_and_its_save_ends_like_the_uninterrupted_run(tmp_path, monkeypatch):
    ref_state, ref_paths = make_run(tmp_path / "ref", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    r0 = Recorder()
    ref = _ab_final(graph.run_remediation(ref_state, ref_paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()),
                                          save=r0.save, journal=r0.journal, stop=r0.stop), ref_paths)
    state, paths = make_run(tmp_path / "run", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    rec = Recorder()
    real = graph.write_json_atomic

    def hook(path, data):
        real(path, data)
        if path.name == "plan.json" and [x["decision"] for x in data["proposals"]] == [graph.D_STRANDS, "auto"]:
            raise Killed()                                  # the settle wrote the plan; its state save did not happen
    monkeypatch.setattr(graph, "write_json_atomic", hook)
    with pytest.raises(Killed):
        graph.run_remediation(state, paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()), save=rec.save,
                              journal=rec.journal, stop=rec.stop)
    monkeypatch.undo()
    saved = RemediationState.from_dict(rec.saves[-1])
    assert any((x.facts or {}).get("trial") for x in saved.residuals)
    rec2 = Recorder()
    out = graph.run_remediation(saved, paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()), save=rec2.save,
                                journal=rec2.journal, stop=rec2.stop)
    assert _ab_final(out, paths) == ref


# ------------------------------------------------------------------------------------------------ J1: the tries end
def _seed(monkeypatch, ga, modules=("zz",)):
    """The reviewer's s4-merge hook: an ordinary residual of the library exists before the tries."""
    from sbmig.remediations.models import Residual
    real = graph._strand_passes

    def wrapped(h, r, cand, outcome):
        if not any(x.detail == "seeded" for x in h.state.residuals):
            h.state.residuals.append(Residual(ga=ga, version="1.0", origin="direct_literal", reason="manual_review",
                                              detail="seeded", modules=list(modules)))
        return real(h, r, cand, outcome)
    monkeypatch.setattr(graph, "_strand_passes", wrapped)


def _run_ab(tmp_path, maven=None, rec=None):
    state, paths = make_run(tmp_path, {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    rec = rec or Recorder()
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1), _ab_comps(maven or TreeMaven()), save=rec.save,
                                journal=rec.journal, stop=rec.stop)
    return out, paths, rec


def test_a_try_beside_an_ordinary_residual_of_its_library_ends_and_both_are_kept(tmp_path, monkeypatch):
    _seed(monkeypatch, BETA)                                   # the innocent raise's library (s4-merge)
    out, paths, rec = _run_ab(tmp_path)
    assert decisions(paths) == [("p-1-1", graph.D_STRANDS), ("p-1-2", "auto")] and out.rounds[0].applied == ["p-1-2"]
    assert "<version>2.0</version>" in (paths.accepted / "pom.xml").read_text(encoding="utf-8").split("beta-lib", 1)[1]
    assert sorted((x.ga, x.detail == "seeded") for x in out.residuals) == [(ALPHA, False), (BETA, True)]
    assert len(ev(rec, "strands_artifact_rebuilt")) == 2 and not ev(rec, "strands_artifact_tries_over")


def test_a_put_back_and_an_ordinary_residual_of_one_library_are_both_reported(tmp_path, monkeypatch):
    _seed(monkeypatch, ALPHA)                                  # the culprit's library: two rows side by side
    out, paths, rec = _run_ab(tmp_path)
    rows = [x for x in out.residuals if x.ga == ALPHA]
    assert sorted(x.detail == "seeded" for x in rows) == [False, True]
    assert out.counts["residual"] == 2
    md = paths.report_md.read_text(encoding="utf-8")
    block = md.split(f"### `{ALPHA}` 1.0", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]
    assert "- 조치하지 못한 이유(`zz` 모듈): 원문: `seeded`" in block
    assert "- 조치하지 못한 이유: 2.0 버전으로는 올릴 수 없습니다." in block        # the put-back row has no modules here
    # K2: the two to-dos differ, so each carries its reason's label
    assert "- 해야 할 일(`zz` 모듈): 담당 팀에서 확인한 뒤 pom의 버전을 직접 올려 주세요." in block
    assert "- 해야 할 일: 이 버전으로 올리려면 `com.example.beta:beta-gone` 라이브러리를" in block
    assert f"| 직접 확인 필요 | 1개 |" in md and "| 합계 (조치 전) | 2개 |" in md


def test_a_try_that_is_never_recorded_ends_after_one_restart_with_everything_together(tmp_path, monkeypatch):
    real = graph._merge_residuals

    def drop_trials(st, residuals):                            # a residual store that loses every try
        real(st, [x for x in residuals if (x.facts or {}).get("trial") != "true"])
    monkeypatch.setattr(graph, "_merge_residuals", drop_trials)
    out, paths, rec = _run_ab(tmp_path)
    assert [e["proposals"] for e in ev(rec, "strands_artifact_tries_over")] == [["p-1-2"]]
    assert decisions(paths) == [("p-1-1", graph.D_STRANDS), ("p-1-2", graph.D_STRANDS)]
    assert sorted(x.ga for x in out.residuals) == [ALPHA, BETA]
    assert len([e for e in ev(rec, "strands_artifact_applied_again") if e.get("why")]) == 2


@pytest.mark.parametrize("saves", [True, False], ids=["step-saves", "step-never-saves"])
def test_a_put_back_that_never_helps_stops_at_a_bound_and_the_old_flow_follows(tmp_path, monkeypatch, saves):
    n = {"k": 0}

    def broken(h, r, cand, outcome, hit, back, on_saved=None, **kw):   # a step that builds but changes nothing
        n["k"] += 1
        assert n["k"] <= CALL_LIMIT, f"the put-back was called more than {CALL_LIMIT} times: the bound is gone"
        if saves and on_saved is not None:
            on_saved()
        log = GONE_LOG.replace("beta-gone:jar:2.0", f"beta-gone{n['k']}:jar:2.0")
        h.paths.build_log(r).write_text(log, encoding="utf-8")
        return None, BuildOutcome(ok=False, exit_code=1, log=f"rounds/{r}/build.log", summary="[ERROR] BUILD FAILURE")
    monkeypatch.setattr(graph, "_put_back_stranding", broken)
    out, paths, rec = _run_ab(tmp_path)
    bound = ev(rec, "strands_artifact_bound")
    # recorded steps: the book's artifacts bound (2 proposals) ends it; unrecorded steps: the in-call pass cap
    want = "stranded artifacts per round (2)" if saves else "passes in one call (12)"
    assert [b["bound"] for b in bound if "then" not in b] == [want]
    assert out.status == FAILED and out.reason == "candidate_build_failed"


def test_at_the_try_count_bound_the_final_step_is_taken_once(tmp_path, monkeypatch):
    # three tries were already counted for the artifact (as a resume after a lost final step could find)
    real = graph._book

    def book(h, r):
        b = real(h, r)
        b["tries"].setdefault("com.example.beta:beta-gone|2.0", 3)
        return b
    monkeypatch.setattr(graph, "_book", book)
    out, paths, rec = _run_ab(tmp_path)
    forced = [b for b in ev(rec, "strands_artifact_bound") if b.get("then")]
    assert [b["bound"] for b in forced] == ["tries per stranded artifact (3)"]
    assert decisions(paths) == [("p-1-1", graph.D_STRANDS), ("p-1-2", graph.D_STRANDS)]
    assert out.status == INCOMPLETE and out.rounds[0].applied == [] and out.delivery.round == 0


# ------------------------------------------------------------------------------------------------ J2: every save
class PlanCheckRecorder(Recorder):
    """Checks at EVERY save that the plan on disk and the saved residuals say the same about rule 3b's put-backs."""

    def __init__(self, paths):
        super().__init__()
        self.paths, self.bad = paths, []

    def save(self, state):
        super().save(state)
        r = state.round
        pf = self.paths.plan(r)
        if not r or not pf.is_file():
            return
        plan = RoundPlan.from_dict(json.loads(pf.read_text(encoding="utf-8")))
        dec = {x.id: x.decision for x in plan.proposals}
        trial = {i for x in state.residuals if (x.facts or {}).get("trial") == "true"
                 for i in str(x.facts.get("put_back", "")).split(",") if i in dec}
        on_trial = {i for i, d in dec.items() if d == graph.D_STRANDS_TRIAL}
        if trial != on_trial:
            self.bad.append((len(self.saves), state.next_node, sorted(on_trial), sorted(trial)))


@pytest.mark.parametrize("stop_at", [None, 2, 3, 4, "undo"])
def test_every_saved_state_agrees_with_the_plan_on_the_tries(tmp_path, monkeypatch, stop_at):
    state, paths = make_run(tmp_path, {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    rec = PlanCheckRecorder(paths)
    n = {"calls": 0}
    if stop_at == "undo":
        real_undo = graph._undo_trial

        def undo(h):                                           # the stop arrives while the try is undone (s3-k2)
            rec.stop_flag = True
            real_undo(h)
        monkeypatch.setattr(graph, "_undo_trial", undo)

    class StopAt(TreeMaven):
        def package(self, project, log_path, stop=None, targets=None):
            n["calls"] += 1
            if stop_at is not None and n["calls"] == stop_at:
                rec.stop_flag = True
            return super().package(project, log_path, stop, targets)
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1), _ab_comps(StopAt()), save=rec.save,
                                journal=rec.journal, stop=rec.stop)
    monkeypatch.undo()
    for _ in range(3):
        if out.status != STOPPED:
            break
        saved = RemediationState.from_dict(rec.saves[-1])
        saved.status = "QUEUED"
        rec.stop_flag = False
        out = graph.run_remediation(saved, paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()), save=rec.save,
                                    journal=rec.journal, stop=rec.stop)
    assert rec.bad == []
    assert decisions(paths) == [("p-1-1", graph.D_STRANDS), ("p-1-2", "auto")]


# ------------------------------------------------------------------------------------------------ K1: lost steps
class BothMaven(TreeMaven):
    """s5-both: the build fails on beta-gone while alpha-lib OR beta-lib is at 2.0 (both raises strand it)."""

    def package(self, project, log_path, stop=None, targets=None):
        assert len(self.package_calls) < CALL_LIMIT, f"more than {CALL_LIMIT} builds: the tries do not end"
        pom = (project / "pom.xml").read_text(encoding="utf-8")
        bad = any("<version>2.0</version>" in pom.split(a, 1)[1].split("</dependency>", 1)[0]
                  for a in ("alpha-lib", "beta-lib"))
        self.outcomes = [fail(f"rounds/1/{log_path.name}")] if bad else [True]
        self.logs = [text(GONE_LOG if bad else OK(None))]
        return FakeMaven.package(self, project, log_path, stop, targets)


@pytest.mark.parametrize("point", ["final_plan_before_state", "after_book_restart"])
def test_a_kill_that_loses_a_step_ends_like_the_uninterrupted_run(tmp_path, monkeypatch, point):
    ref_out, ref_paths, _ = _run_ab(tmp_path / "ref", BothMaven())
    ref = _ab_final(ref_out, ref_paths)
    assert ref["applied"] == [] and ref["delivery"] == 0 and ref["status"] == INCOMPLETE
    state, paths = make_run(tmp_path / "run", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    rec = Recorder()
    real_rw = graph._remake_without
    hit = {"n": 0}

    def rw(h, r, cand, gone, decision, *a, **kw):
        if decision == graph.D_STRANDS and gone and kw.get("restore") is not None and not hit["n"]:
            hit["n"] += 1
            real_save = h.save

            def dying_save():                               # the final step's plan is written, its state is not
                h.save = real_save
                raise Killed()
            h.save = dying_save
        return real_rw(h, r, cand, gone, decision, *a, **kw)
    monkeypatch.setattr(graph, "_remake_without", rw)
    with pytest.raises(Killed):
        graph.run_remediation(state, paths, make_cfg(max_rounds=1), _ab_comps(BothMaven()), save=rec.save,
                              journal=rec.journal, stop=rec.stop)
    monkeypatch.undo()
    saved = RemediationState.from_dict(rec.saves[-1])
    if point == "after_book_restart":
        # resume once more and die right where the restart would be built (s5-d: after the restart was decided)
        rec_b = Recorder()
        real_aa = graph._apply_again

        def aa(h, r, cand, restored, on_saved=None):
            raise Killed()
        monkeypatch.setattr(graph, "_apply_again", aa)
        try:
            graph.run_remediation(saved, paths, make_cfg(max_rounds=1), _ab_comps(BothMaven()), save=rec_b.save,
                                  journal=rec_b.journal, stop=rec_b.stop)
        except Killed:
            pass
        monkeypatch.setattr(graph, "_apply_again", real_aa)
        if rec_b.saves:
            saved = RemediationState.from_dict(rec_b.saves[-1])
    rec2 = Recorder()
    out = graph.run_remediation(saved, paths, make_cfg(max_rounds=1), _ab_comps(BothMaven()), save=rec2.save,
                                journal=rec2.journal, stop=rec2.stop)
    assert _ab_final(out, paths) == ref
    assert out.status == INCOMPLETE and not ev(rec2, "failed_candidate_delivered")



def test_one_shared_to_do_stays_one_unlabelled_line():
    from types import SimpleNamespace
    from sbmig.remediations import report
    from sbmig.remediations.models import Residual
    rows = [Residual(ga=ALPHA, version="1.0", origin="direct_literal", reason="manual_review", detail="x",
                     modules=["svc-a"], facts={"why": "strands_artifact", "put_back": "p-1-1", "stranded": "g:gone"}),
            Residual(ga=ALPHA, version="1.0", origin="direct_literal", reason="manual_review", detail="y",
                     modules=["svc-b"], facts={"why": "strands_artifact", "put_back": "p-1-2", "stranded": "g:gone"})]
    fx = SimpleNamespace(committed=[], left_decl={}, groups={}, lib_of=lambda ga: set(), hints_of=lambda g, v: [],
                         raised=lambda g, v: False)
    lines = report._owner_lines(fx, rows)
    assert [ln for ln in lines if ln.startswith("- 해야 할 일")] == [
        "- 해야 할 일: 이 버전으로 올리려면 `g:gone` 라이브러리를 더 쓰지 않아도 되는지 담당 팀에서 확인해 주세요. 더 쓰지 "
        "않아도 되면 pom에서 그 의존성을 빼고 버전을 직접 올려 주세요. sbmig는 의존성을 빼거나 바꾸지 않습니다."]
    assert [ln[:24] for ln in lines if ln.startswith("- 조치하지 못한 이유")] == [
        "- 조치하지 못한 이유(`svc-a` 모듈)", "- 조치하지 못한 이유(`svc-b` 모듈)"]


def test_two_kills_in_the_same_gap_are_steps_never_taken_not_lost_records(tmp_path, monkeypatch):
    ref_out, ref_paths, _ = _run_ab(tmp_path / "ref")
    ref = _ab_final(ref_out, ref_paths)
    state, paths = make_run(tmp_path / "run", {"pom.xml": AB_POM, "src/main/java/App.java": "class App {}\n"})
    real_rw = graph._remake_without
    kills = {"n": 0}

    def rw(h, r, cand, gone, decision, *a, **kw):
        if decision == graph.D_STRANDS_TRIAL and kills["n"] < 2:
            kills["n"] += 1
            real_save = h.save

            def dying():                                    # the try's plan is written, its state is not saved
                h.save = real_save
                raise Killed()
            h.save = dying
        return real_rw(h, r, cand, gone, decision, *a, **kw)
    monkeypatch.setattr(graph, "_remake_without", rw)
    saved, rec = state, Recorder()
    for _ in range(2):
        rec = Recorder()
        with pytest.raises(Killed):
            graph.run_remediation(saved, paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()), save=rec.save,
                                  journal=rec.journal, stop=rec.stop)
        saved = RemediationState.from_dict(rec.saves[-1])
    monkeypatch.undo()
    rec2 = Recorder()
    out = graph.run_remediation(saved, paths, make_cfg(max_rounds=1), _ab_comps(TreeMaven()), save=rec2.save,
                                journal=rec2.journal, stop=rec2.stop)
    assert kills["n"] == 2 and _ab_final(out, paths) == ref
    assert not ev(rec2, "strands_artifact_tries_over")


# ------------------------------------------------------------------------------------------------ L1: kept only if
# s6-gamma: the culprit gamma-lib 1.0 -> 5.0 needs com.example.beta:beta-gone:3.0, which nobody has; two innocent
# raises happen to target 3.0 (beta-two shares beta-gone's groupId, eps-lib does not)
GAMMA_POM = """<project>
  <modelVersion>4.0.0</modelVersion>
  <groupId>example</groupId>
  <artifactId>app</artifactId>
  <version>0.1</version>
  <dependencies>
    <dependency>
      <groupId>com.example.beta</groupId>
      <artifactId>beta-two</artifactId>
      <version>1.0</version>
    </dependency>
    <dependency>
      <groupId>com.example.eps</groupId>
      <artifactId>eps-lib</artifactId>
      <version>1.0</version>
    </dependency>
    <dependency>
      <groupId>com.example.gamma</groupId>
      <artifactId>gamma-lib</artifactId>
      <version>1.0</version>
    </dependency>
  </dependencies>
</project>
"""
GONE3_LOG = CASE_I_LOG.replace("org.springframework:spring-jcl:jar:7.0.2", "com.example.beta:beta-gone:jar:3.0")
TWO, EPS, GAMMA = "com.example.beta:beta-two", "com.example.eps:eps-lib", "com.example.gamma:gamma-lib"


def raise_to(ga, pid, line, to):
    return Proposal(id=pid, round=1, ga=ga, from_version="1.0", to_version=to, kind="direct_version",
                    evidence="repository:nexus.invalid", finding_ids=[f"CVE-{pid}"],
                    edits=[TextEdit(pom="pom.xml", line=line, old="<version>1.0", new=f"<version>{to}")])


class GammaMaven(LimitedMaven):
    """Fails on beta-gone 3.0 exactly while gamma-lib is at 5.0, whatever else is applied."""

    def package(self, project, log_path, stop=None, targets=None):
        pom = (project / "pom.xml").read_text(encoding="utf-8")
        bad = "<version>5.0</version>" in pom.split("gamma-lib", 1)[1].split("</dependency>", 1)[0]
        self.outcomes = [fail(f"rounds/1/{log_path.name}")] if bad else [True]
        self.logs = [text(GONE3_LOG if bad else OK(None))]
        return super().package(project, log_path, stop, targets)


def _gamma(tmp_path, props, monkeypatch=None, rule=True):
    state, paths = make_run(tmp_path, {"pom.xml": GAMMA_POM, "src/main/java/App.java": "class App {}\n"})
    rec = Recorder()
    base = [finding(ga=p.ga, version="1.0", cve=f"CVE-{p.id}") for p in props]
    comps = make_components(scan=FakeScanner({"baseline": [scan_result(*base)]}), maven=GammaMaven(),
                            versions=FakeVersions({}),
                            plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                                            proposals=props)]))
    if not rule:
        monkeypatch.setattr(graph, "_stranded", lambda *a, **k: None)
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1), comps, save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    if not rule:
        monkeypatch.undo()
    end = {"status": out.status, "reason": out.reason, "applied": list(out.rounds[0].applied),
           "decisions": decisions(paths), "residuals": sorted((x.ga, x.detail) for x in out.residuals),
           "delivered_failed": bool(out.delivery and not out.delivery.build_ok)}
    return out, paths, rec, end


def _gamma_props(innocents=2):
    props = [raise_to(TWO, "p-1-1", 10, "3.0"), raise_to(EPS, "p-1-2", 15, "3.0"), raise_to(GAMMA, "p-1-3", 20, "5.0")]
    return props if innocents == 2 else props[1:]


@pytest.mark.parametrize("innocents", [2, 1], ids=["two-innocents", "one-innocent"])
@pytest.mark.parametrize("short", [False, True], ids=["time", "short-on-time"])
def test_a_put_back_that_explains_nothing_is_taken_back_and_the_old_end_follows(tmp_path, monkeypatch, innocents, short):
    if short:
        monkeypatch.setattr(graph._Holder, "time_left", lambda self: 1.0)
    out, paths, rec, end = _gamma(tmp_path / "new", _gamma_props(innocents))
    _o0, _p0, _r0, old = _gamma(tmp_path / "old", _gamma_props(innocents), monkeypatch, rule=False)
    assert end == old                                       # the end of the code before this increment
    assert end["status"] == FAILED and end["reason"] == "candidate_build_failed" and end["delivered_failed"]
    assert all(d == "auto" for _i, d in end["decisions"]) and not any("beta-gone" in d for _g, d in end["residuals"])
    said = ev(rec, "strands_artifact_explained_nothing")
    want = ["p-1-1", "p-1-2"] if innocents == 2 else ["p-1-2"]
    assert [(e["stranded"], e["version"], e["proposals"]) for e in said] == [("com.example.beta:beta-gone", "3.0", want)]
    md = paths.report_md.read_text(encoding="utf-8")
    assert "beta-gone의 3.0 버전이 필요한데" not in md


@pytest.mark.parametrize("cut", ["before_plan", "after_plan", "after_state"])
def test_a_kill_around_the_take_back_of_an_explaining_nothing_put_back_ends_the_same(tmp_path, monkeypatch, cut):
    _o, _p, _r, ref = _gamma(tmp_path / "ref", _gamma_props())
    state, paths = make_run(tmp_path / "run", {"pom.xml": GAMMA_POM, "src/main/java/App.java": "class App {}\n"})
    real_rw = graph._remake_without
    hit = {"n": 0}

    def rw(h, r, cand, gone, decision, log_name, what, restore=frozenset(), on_saved=None):
        if what == "the version(s) applied again" and restore and not hit["n"]:
            hit["n"] += 1
            if cut == "before_plan":
                raise Killed()
            if cut == "after_plan":
                real_save = h.save

                def dying():
                    h.save = real_save
                    raise Killed()
                h.save = dying
            else:
                def dying_cb():
                    raise Killed()                          # after the state save, before the book write
                on_saved = dying_cb
        return real_rw(h, r, cand, gone, decision, log_name, what, restore=restore, on_saved=on_saved)
    monkeypatch.setattr(graph, "_remake_without", rw)
    props = _gamma_props()
    base = [finding(ga=p.ga, version="1.0", cve=f"CVE-{p.id}") for p in props]

    def comps():
        return make_components(scan=FakeScanner({"baseline": [scan_result(*base)]}), maven=GammaMaven(),
                               versions=FakeVersions({}),
                               plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                                               proposals=props)]))
    rec = Recorder()
    with pytest.raises(Killed):
        graph.run_remediation(state, paths, make_cfg(max_rounds=1), comps(), save=rec.save, journal=rec.journal,
                              stop=rec.stop)
    monkeypatch.undo()
    saved = RemediationState.from_dict(rec.saves[-1])
    rec2 = Recorder()
    out = graph.run_remediation(saved, paths, make_cfg(max_rounds=1), comps(), save=rec2.save, journal=rec2.journal,
                                stop=rec2.stop)
    end = {"status": out.status, "reason": out.reason, "applied": list(out.rounds[0].applied),
           "decisions": decisions(paths), "residuals": sorted((x.ga, x.detail) for x in out.residuals),
           "delivered_failed": bool(out.delivery and not out.delivery.build_ok)}
    assert hit["n"] == 1 and end == ref


# ------------------------------------------------------------------------------------------------ M1: a later round
PARENT_POM = """<project>
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>com.example.corp</groupId>
    <artifactId>corp-parent3</artifactId>
    <version>1.0</version>
  </parent>
  <artifactId>app</artifactId>
  <dependencies>
    <dependency>
      <groupId>com.example.corp</groupId>
      <artifactId>corp-lib</artifactId>
    </dependency>
    <dependency>
      <groupId>example</groupId>
      <artifactId>lib</artifactId>
      <version>1.0</version>
    </dependency>
  </dependencies>
</project>
"""
CORP_X_MISSING = CASE_II_LOG.replace("org.springframework:spring-jcl", "com.example.corp:corp-x")
CORP_X_NOT_FOUND = CASE_I_LOG.replace("org.springframework:spring-jcl:jar:7.0.2", "com.example.corp:corp-x:jar:2.0")
CORP_LIB = Finding(id="CVE-2026-3000", kind="library", identifier="com.example.corp:corp-lib", version="1.0",
                   patched_version="1.6")


class ParentMaven(LimitedMaven):
    """Fails while the parent (or the BOM) is at 2.0, with the log given."""

    def __init__(self, log, **kw):
        super().__init__(**kw)
        self.fail_log = log

    def package(self, project, log_path, stop=None, targets=None):
        bad = "<version>2.0</version>" in (project / "pom.xml").read_text(encoding="utf-8").split("</parent>", 1)[0]
        self.outcomes = [fail(f"rounds/{log_path.parent.name}/{log_path.name}")] if bad else [True]
        self.logs = [text(self.fail_log if bad else OK(None))]
        return super().package(project, log_path, stop, targets)


def _parent_raise(rnd, kind="parent_version", ga="com.example.corp:corp-parent3"):
    return Proposal(id=f"p-{rnd}-1", round=rnd, ga=ga, from_version="1.0", to_version="2.0", kind=kind,
                    risks=["parent"], evidence="policy:pins", finding_ids=["CVE-2026-3000"],
                    edits=[TextEdit(pom="pom.xml", line=6, old="1.0", new="2.0")])


@pytest.mark.parametrize("case", ["parent-case-ii", "bom-case-i"])
def test_a_later_round_keeps_one_true_block_for_a_parent_or_bom_put_back(tmp_path, case):
    kind, ga, log = (("parent_version", "com.example.corp:corp-parent3", CORP_X_MISSING) if case == "parent-case-ii"
                     else ("bom_version", "com.example.corp:corp-bom", CORP_X_NOT_FOUND))
    state, paths = make_run(tmp_path, {"pom.xml": PARENT_POM, "src/main/java/App.java": "class App {}\n"})
    rec = Recorder()
    lib = fix_lib()
    lib.edits = [TextEdit(pom="pom.xml", line=17, old="<version>1.0", new="<version>1.1")]
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(CORP_LIB, LIB)], "final-r1": [scan_result(CORP_LIB)],
                          "final-r2": [scan_result(CORP_LIB)]}),
        maven=ParentMaven(log), versions=FakeVersions({}), fixer=NoFixer(),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                        proposals=[_parent_raise(1, kind, ga), lib]),
                              RoundPlan(round=2, source_tree_hash="", policy_hash="",
                                        proposals=[_parent_raise(2, kind, ga)])]))
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=2), comps, save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert decisions(paths, 2) == [("p-2-1", graph.D_STRANDS_SKIPPED)]
    plan2 = RoundPlan.from_dict(json.loads(paths.plan(2).read_text(encoding="utf-8")))
    assert [(x.ga, x.detail.endswith("; not proposed again in this run"), x.facts.get("via")) for x in plan2.residuals] \
        == [("com.example.corp:corp-lib", True, ga)]
    assert "-:" not in plan2.residuals[0].detail and " - " not in plan2.residuals[0].detail
    corp = [x for x in out.residuals if x.ga == "com.example.corp:corp-lib"]
    assert len(corp) == 1 and not any(x.ga == ga for x in out.residuals)
    md = paths.report_md.read_text(encoding="utf-8")
    assert f"### `{ga}`" not in md and md.count("### `com.example.corp:corp-lib` 1.0") == 1
    block = md.split("### `com.example.corp:corp-lib` 1.0", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]
    assert block.count("- 조치하지 못한 이유") == 1 and f"{ga}의 버전을 2.0 버전으로 올릴 수 없습니다" in block
    assert "`-`" not in md and "-의 " not in md
    assert "| 직접 확인 필요 | 1개 |" in md and "| 합계 (조치 전) | 2개 |" in md


def test_a_later_round_after_a_put_back_in_one_of_two_targets(tmp_path):
    state, paths = make_run(tmp_path, MSA_FILES)
    state.build_targets = ["svc-a", "svc-b"]
    rec = Recorder()
    failed_b = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build-svc-b.log",
                            summary="build target svc-b:\n[ERROR] Failed to execute goal on project svc-b")
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(CORE)], "final-r1": [scan_result(CORE)],
                          "final-r2": [scan_result(CORE)]}),
        maven=LimitedMaven(outcomes=[True, failed_b, True], logs=[OK, text(CASE_I_LOG), OK]),
        versions=FakeVersions(LISTING), fixer=NoFixer(),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                        proposals=[raise_in("svc-a", "p-1-1"), raise_in("svc-b", "p-1-2")]),
                              RoundPlan(round=2, source_tree_hash="", policy_hash="",
                                        proposals=[raise_in("svc-b", "p-2-1")])]))
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=2), comps, save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert decisions(paths, 2) == [("p-2-1", graph.D_STRANDS_SKIPPED)]
    rows = [x for x in out.residuals if (x.facts or {}).get("why") == "strands_artifact"]
    assert len(rows) == 1 and rows[0].modules == ["svc-b"]
    md = paths.report_md.read_text(encoding="utf-8")
    assert md.count("조치하지 못한 이유(`svc-b` 모듈): 7.0.2 버전으로는 올릴 수 없습니다.") == 1


def test_no_earlier_record_writes_no_made_up_sentence(tmp_path, monkeypatch):
    real = graph._not_again

    def lost_record(h, r, plan):                            # the earlier residual's record is gone (should not happen)
        for x in h.state.residuals:
            if x.facts and "put_back" in x.facts:
                x.facts = {k: v for k, v in x.facts.items() if k != "put_back"}
        return real(h, r, plan)
    monkeypatch.setattr(graph, "_not_again", lost_record)
    state, paths = make_run(tmp_path, FILES)
    rec = Recorder()
    second = RoundPlan(round=2, source_tree_hash="", policy_hash="", proposals=[raise_core(pid="p-2-1")])
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(CORE, LIB)], "final-r1": [scan_result(CORE)],
                          "final-r2": [scan_result(CORE)]}),
        maven=LimitedMaven(outcomes=[True, fail(), True], logs=[OK, text(CASE_I_LOG), OK]),
        versions=FakeVersions(LISTING), fixer=NoFixer(),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                        proposals=[raise_core(), fix_lib()]), second]))
    graph.run_remediation(state, paths, make_cfg(max_rounds=2), comps, save=rec.save, journal=rec.journal,
                          stop=rec.stop)
    plan2 = RoundPlan.from_dict(json.loads(paths.plan(2).read_text(encoding="utf-8")))
    assert plan2.residuals == [] and decisions(paths, 2) == [("p-2-1", graph.D_STRANDS_SKIPPED)]
    assert ev(rec, "strands_artifact_not_again")[0]["earlier_record"] == "not found"


# ------------------------------------------------------------------------------------------------ M2: closed stays
@pytest.mark.parametrize("innocents", [1, 2])
def test_after_a_close_a_resume_makes_no_second_put_back_of_the_same_artifact(tmp_path, monkeypatch, innocents):
    # with one innocent the tries counted one try only, so only the close (not the try-count bound) stops a retry
    props = _gamma_props(innocents)
    base = [finding(ga=p.ga, version="1.0", cve=f"CVE-{p.id}") for p in props]
    builds = {"n": 0}

    class Counting(GammaMaven):
        def package(self, project, log_path, stop=None, targets=None):
            builds["n"] += 1
            return super().package(project, log_path, stop, targets)

    def comps():
        return make_components(scan=FakeScanner({"baseline": [scan_result(*base)]}), maven=Counting(),
                               versions=FakeVersions({}),
                               plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                                               proposals=props)]))
    state, paths = make_run(tmp_path / "ref", {"pom.xml": GAMMA_POM, "src/main/java/App.java": "class App {}\n"})
    r0 = Recorder()
    graph.run_remediation(state, paths, make_cfg(max_rounds=1), comps(), save=r0.save, journal=r0.journal,
                          stop=r0.stop)
    ref_builds, ref_put = builds["n"], len(ev(r0, "strands_artifact_put_back"))
    builds["n"] = 0
    state, paths = make_run(tmp_path / "run", {"pom.xml": GAMMA_POM, "src/main/java/App.java": "class App {}\n"})
    rec = Recorder()
    real_rw = graph._remake_without

    def rw(h, r, cand, gone, decision, log_name, what, restore=frozenset(), on_saved=None):
        if what == "the version(s) applied again" and restore and on_saved is not None:
            def close_then_die():
                on_saved()
                raise Killed()                              # the book says closed; the candidate is not made yet
            return real_rw(h, r, cand, gone, decision, log_name, what, restore=restore, on_saved=close_then_die)
        return real_rw(h, r, cand, gone, decision, log_name, what, restore=restore, on_saved=on_saved)
    monkeypatch.setattr(graph, "_remake_without", rw)
    with pytest.raises(Killed):
        graph.run_remediation(state, paths, make_cfg(max_rounds=1), comps(), save=rec.save, journal=rec.journal,
                              stop=rec.stop)
    monkeypatch.undo()
    rec2 = Recorder()
    out = graph.run_remediation(RemediationState.from_dict(rec.saves[-1]), paths, make_cfg(max_rounds=1), comps(),
                                save=rec2.save, journal=rec2.journal, stop=rec2.stop)
    assert out.status == FAILED
    assert len(ev(rec, "strands_artifact_explained_nothing")) + len(ev(rec2, "strands_artifact_explained_nothing")) == 1
    assert len(ev(rec, "strands_artifact_put_back")) + len(ev(rec2, "strands_artifact_put_back")) == ref_put
    assert builds["n"] == ref_builds and not ev(rec2, "strands_artifact_put_back")
