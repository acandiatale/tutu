"""graph.py: a version chosen without a patched version that breaks the candidate build is taken back at once when
the build fix loop does not run first (`remediation.no_hint_fix_loop` off, or no loop possible).

The proposals made without a hint are put back (no LLM), the round is applied and built again without them, and
each becomes a residual saying that the newest release broke the build. Only when that build fails too does the
round go on as before (the build fix loop, `candidate_build_failed`). The loop-first order is in
`test_no_hint_fix_first.py`."""
from __future__ import annotations

import json

from sbmig.remediations import graph
from sbmig.remediations.models import (FAILED, INCOMPLETE, SUCCEEDED, BuildOutcome, Proposal, RoundPlan, TextEdit)

from .fakes import (FakeMaven, FakeScanner, Recorder, ScriptedPlanner, finding, make_cfg, make_components, make_run,
                    scan_result)

POM = """<project>
  <modelVersion>4.0.0</modelVersion>
  <groupId>example</groupId>
  <artifactId>app</artifactId>
  <version>0.1</version>
  <dependencies>
    <dependency>
      <groupId>example</groupId>
      <artifactId>lib</artifactId>
      <version>1.0</version>
    </dependency>
    <dependency>
      <groupId>example</groupId>
      <artifactId>util</artifactId>
      <version>3.0</version>
    </dependency>
  </dependencies>
</project>
"""


def _props():
    fix = Proposal(id="p-1-1", round=1, ga="example:lib", from_version="1.0", to_version="1.1", kind="direct_version",
                   evidence="repository:nexus.invalid", finding_ids=["CVE-2026-0001"],
                   edits=[TextEdit(pom="pom.xml", line=0, old="1.0", new="1.1")])
    newest = Proposal(id="p-1-2", round=1, ga="example:util", from_version="3.0", to_version="3.9", kind="direct_version",
                      risks=["no_hint"], evidence="repository:nexus.invalid", finding_ids=["CVE-2026-0002"],
                      edits=[TextEdit(pom="pom.xml", line=0, old="3.0", new="3.9")])
    return [fix, newest]


class Fixer:
    def __init__(self):
        self.calls = 0

    def __call__(self, *a, **k):
        self.calls += 1
        raise AssertionError("the build fix loop must not run before the take-back")


def _run(tmp_path, outcomes, final):
    state, paths = make_run(tmp_path, {"pom.xml": POM, "src/main/java/App.java": "class App {}\n"})
    base = [finding(), finding(ga="example:util", version="3.0", cve="CVE-2026-0002")]
    fixer = Fixer()
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(*base)], "final-r1": [final], "final-r2": [final]}),
        maven=FakeMaven(outcomes=outcomes),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="", proposals=_props())]),
        fixer=fixer)
    rec = Recorder()
    cfg = make_cfg(max_rounds=1, no_hint_fix_loop=False)
    out = graph.run_remediation(state, paths, cfg, comps, save=rec.save, journal=rec.journal, stop=rec.stop)
    return out, paths, rec, fixer


def test_the_no_hint_bump_is_taken_back_and_the_other_fix_is_delivered(tmp_path):
    fail = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build.log", summary="[ERROR] cannot find symbol legacy()")
    out, paths, rec, fixer = _run(tmp_path, [True, fail, True],
                                  scan_result(finding(ga="example:util", version="3.0", cve="CVE-2026-0002")))
    assert out.status == INCOMPLETE, (out.status, out.reason, out.message)
    assert fixer.calls == 0
    events = [e["event"] for e in rec.events]
    assert "no_hint_taken_back" in events and "no_hint_rebuilt" in events
    back = next(e for e in rec.events if e["event"] == "no_hint_taken_back")
    assert (back["proposal"], back["to"]) == ("p-1-2", "3.9")
    plan = RoundPlan.from_dict(json.loads(paths.plan(1).read_text(encoding="utf-8")))
    assert [(p.id, p.decision) for p in plan.proposals] == [("p-1-1", "auto"), ("p-1-2", graph.D_TAKEN_BACK)]
    assert out.rounds[0].applied == ["p-1-1"] and out.rounds[0].committed
    pom = (paths.accepted / "pom.xml").read_text(encoding="utf-8")
    assert "<version>1.1</version>" in pom and "<version>3.0</version>" in pom
    r = next(x for x in out.residuals if x.ga == "example:util")
    assert r.facts["why"] == "no_hint_broke_build" and r.facts["target"] == "3.9"
    assert r.detail.startswith("no patched version known (IVAS gave none); the newest release 3.9 broke the candidate "
                               "build and was put back")
    assert (paths.round_dir(1) / graph.TAKEN_BACK_LOG).is_file()
    md = paths.report_md.read_text(encoding="utf-8")
    block = md.split("### `example:util` 3.0", 1)[1]
    assert "그 버전에서는 빌드가 실패해 원래 버전으로 되돌렸습니다(올려 본 버전 3.9)" in block
    assert "## 조치 완료 — 라이브러리 1개" in md


def test_when_the_build_still_fails_the_round_fails_as_before(tmp_path):
    fail = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build.log", summary="[ERROR] broken")
    out, _paths, rec, _fixer = _run(tmp_path, [True, fail, fail], scan_result())
    assert out.status == FAILED and out.reason == "candidate_build_failed"
    assert [e["ok"] for e in rec.events if e["event"] == "no_hint_rebuilt"] == [False]


def test_no_take_back_without_a_no_hint_proposal(tmp_path):
    state, paths = make_run(tmp_path, {"pom.xml": POM, "src/main/java/App.java": "class App {}\n"})
    props = _props()
    props[1].risks = []
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(finding())], "final-r1": [scan_result()]}),
        maven=FakeMaven(outcomes=[True, False]),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="", proposals=props)]))
    rec = Recorder()
    out = graph.run_remediation(state, paths, make_cfg(), comps, save=rec.save, journal=rec.journal, stop=rec.stop)
    assert out.status == FAILED and "no_hint_taken_back" not in [e["event"] for e in rec.events]
    assert SUCCEEDED != out.status


def test_several_no_hint_bumps_are_taken_back_together_and_said_so(tmp_path):
    state, paths = make_run(tmp_path, {"pom.xml": POM, "src/main/java/App.java": "class App {}\n"})
    props = _props()
    props[0].risks = ["no_hint"]
    fail = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build.log", summary="[ERROR] broken")
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(finding(), finding(ga="example:util", version="3.0",
                                                                      cve="CVE-2026-0002"))]}),
        maven=FakeMaven(outcomes=[True, fail]),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="", proposals=props)]))
    rec = Recorder()
    out = graph.run_remediation(state, paths, make_cfg(), comps, save=rec.save, journal=rec.journal, stop=rec.stop)
    assert [e["proposal"] for e in rec.events if e["event"] == "no_hint_taken_back"] == ["p-1-1", "p-1-2"]
    assert "no_hint_rebuilt" not in [e["event"] for e in rec.events]          # nothing left to build
    by = {r.ga: r for r in out.residuals}
    assert by["example:lib"].facts["with"] == "example:util" and by["example:util"].facts["with"] == "example:lib"
    md = paths.report_md.read_text(encoding="utf-8")
    assert "어느 버전이 빌드를 깨뜨렸는지는 나누어 확인하지 않았습니다." in md
    assert "그 버전에서는 빌드가 실패해" not in md


def test_a_taken_back_library_the_rescan_no_longer_reports_is_not_fixed(tmp_path):
    fail = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build.log", summary="[ERROR] cannot find symbol legacy()")
    out, paths, _rec, _fixer = _run(tmp_path, [True, fail, True], scan_result())      # the rescan reports nothing
    assert out.status == INCOMPLETE
    assert out.counts["fixed_libraries"] == 1 and out.counts["manual_libraries"] == 1
    assert sum(out.counts[k] for k in ("fixed_libraries", "inhouse_libraries", "raised_libraries", "manual_libraries",
                                       "other_libraries")) == out.counts["baseline_libraries"] == 2
    md = paths.report_md.read_text(encoding="utf-8")
    head = md.splitlines()[3]
    assert "모두 조치" not in head and "가운데 1개를 조치했습니다" in head
    assert "조치하지 못한 1개는 프로젝트에서 직접 확인해야 합니다." in head
    assert "## 조치 완료 — 라이브러리 1개" in md and "## 직접 확인이 필요한 취약점 — 라이브러리 1개" in md
    assert "이번 재검사에서는 이 라이브러리가 보고되지 않았습니다." in md


def test_libraries_taken_back_together_are_not_told_to_port_code(tmp_path):
    state, paths = make_run(tmp_path, {"pom.xml": POM, "src/main/java/App.java": "class App {}\n"})
    props = _props()
    props[0].risks = ["no_hint"]
    fail = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build.log", summary="[ERROR] broken")
    comps = make_components(
        scan=FakeScanner({"baseline": [scan_result(finding(), finding(ga="example:util", version="3.0",
                                                                      cve="CVE-2026-0002"))]}),
        maven=FakeMaven(outcomes=[True, fail]),
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="", proposals=props)]))
    rec = Recorder()
    graph.run_remediation(state, paths, make_cfg(), comps, save=rec.save, journal=rec.journal, stop=rec.stop)
    md = paths.report_md.read_text(encoding="utf-8")
    assert "바뀐 API에 맞게 코드를 고칠 수 있는지" not in md
    assert "되돌린 버전을 하나씩 올려 빌드해 보고, 어느 버전이 빌드를 깨뜨리는지 확인해 주세요." in md


def test_a_round_still_failing_after_the_take_back_names_its_log_and_no_ids(tmp_path):
    fail = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build.log", summary="[ERROR] broken")
    again = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build-without-newest.log", summary="[ERROR] broken")
    out, paths, _rec, _fixer = _run(tmp_path, [True, fail, again], scan_result())
    assert out.status == FAILED
    md = paths.report_md.read_text(encoding="utf-8")
    reader = md.split("## 처리 기록", 1)[0]
    assert "p-1-" not in reader
    steps = md.split("## 해야 할 일", 1)[1].split("\n## ", 1)[0]
    assert "`rounds/1/build-without-newest.log`" in steps and "`rounds/1/build.log`" not in steps
