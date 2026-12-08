"""graph.py: a version chosen without a patched version that breaks the candidate build goes to the build fix loop
first (docs/INTERFACES.md "v2.1z-dl").

With `remediation.no_hint_fix_loop` on, the loop runs on the whole candidate, those versions included. Fixed and
confirmed: every proposal stays. Any other end: the loop's result is set aside, the versions are taken back, the round
is built once more, and only then may the loop run once more on the candidate without them. Fakes only (no Maven, no
LLM): the fixer stores fixed bytes under `work_dir/fixed/` and never writes the candidate."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sbmig.remediations import graph
from sbmig.remediations.models import (
    FAILED,
    INCOMPLETE,
    STOPPED,
    SUCCEEDED,
    BuildOutcome,
    FixResult,
    RemediationState,
    RoundPlan,
)

from .fakes import (
    FakeMaven,
    FakeScanner,
    Recorder,
    ScriptedPlanner,
    finding,
    make_cfg,
    make_components,
    make_run,
    scan_result,
)
from .test_graph_fix_loop import APP, FIXED, FakeFixer
from .test_no_hint_take_back import POM, _props

FILES = {"pom.xml": POM, APP: "class App {}\n"}
UTIL = finding(ga="example:util", version="3.0", cve="CVE-2026-0002")
FAIL = BuildOutcome(ok=False, exit_code=1, log="rounds/1/build.log", summary="[ERROR] cannot find symbol legacy()")


class Killed(BaseException):
    """The pod dies (not an Exception: nothing in the graph catches it)."""


class SeqFixer(FakeFixer):
    """A fake fixer whose calls end as scripted: "fix" (fixed, App.java changed), "nofix" (ran, an applied source
    change was built and did not help), "refused" (ran, every attempt refused: nothing was built), "stop" (ran and ended
    `stop requested` after the stop flag was set), "kill" (the pod dies inside the loop)."""

    def __init__(self, script: list[str], rec: Recorder | None = None):
        super().__init__()
        self.script, self.rec = list(script), rec

    def run(self, cfg, tree, work_dir, **kw):
        what = self.script[len(self.calls)] if len(self.calls) < len(self.script) else "nofix"
        self.fixed = what == "fix"
        self.reason = "not fixed: 1 error(s) left"
        if what == "stop":
            assert self.rec is not None
            self.rec.stop_flag = True
            self.reason = graph.R_FIX_STOP
        out = super().run(cfg, tree, work_dir, **kw)
        if what == "kill":
            raise Killed()
        if not out.fixed:
            out.source_built = what != "refused"
        return out


def comps(maven, fixer, final=None):
    return make_components(
        scan=FakeScanner({"baseline": [scan_result(finding(), UTIL)], "final-r1": [final or scan_result()],
                          "final-r2": [final or scan_result()]}),
        maven=maven, fixer=fixer,
        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="", proposals=_props())]))


def go(tmp_path, outcomes, fixer, *, final=None, cfg=None, rec=None, on_package=None, logs=None):
    state, paths = make_run(tmp_path, FILES)
    rec = rec or Recorder()
    maven = FakeMaven(outcomes=outcomes, on_package=on_package, logs=logs)
    out = graph.run_remediation(state, paths, cfg or make_cfg(max_rounds=1), comps(maven, fixer, final),
                                save=rec.save, journal=rec.journal, stop=rec.stop)
    return out, paths, rec


def names(rec: Recorder) -> list[str]:
    return [e["event"] for e in rec.events]


def ev(rec: Recorder, name: str) -> list[dict]:
    return [e for e in rec.events if e["event"] == name]


def decisions(paths) -> list[tuple[str, str]]:
    plan = RoundPlan.from_dict(json.loads(paths.plan(1).read_text(encoding="utf-8")))
    return [(p.id, p.decision) for p in plan.proposals]


def util_residual(out):
    return next(r for r in out.residuals if r.ga == "example:util")


# ------------------------------------------------------------------------------------------------ (a) kept
def test_the_loop_fixes_the_build_and_the_guess_stays(tmp_path):
    fx = SeqFixer(["fix"])
    out, paths, rec = go(tmp_path, [True, FAIL, True], fx)
    assert out.status == SUCCEEDED, (out.reason, out.message)
    [call] = fx.calls
    assert call["applied"] == ["p-1-1", "p-1-2"]                 # the loop works on the candidate with the guess
    assert "no_hint_taken_back" not in names(rec) and "no_hint_rebuilt" not in names(rec)
    [kept] = ev(rec, "no_hint_kept_by_fix")
    assert {k: kept[k] for k in ("round", "proposal", "ga", "from", "to", "changed")} == {
        "round": 1, "proposal": "p-1-2", "ga": "example:util", "from": "3.0", "to": "3.9", "changed": 1}
    assert decisions(paths) == [("p-1-1", "auto"), ("p-1-2", "auto")]
    rs = out.rounds[0]
    assert rs.applied == ["p-1-1", "p-1-2"] and rs.committed and rs.fix.fixed and rs.fix.changed == [APP]
    assert rs.fix_discarded == []
    pom = (paths.accepted / "pom.xml").read_text(encoding="utf-8")
    assert "<version>1.1</version>" in pom and "<version>3.9</version>" in pom
    assert (paths.accepted / APP).read_text(encoding="utf-8") == FIXED
    md = paths.report_md.read_text(encoding="utf-8")
    block = md.split("- **`util` 3.0 → 3.9**", 1)[1].split("\n- **", 1)[0]
    assert graph_kept_line() in block
    # 어느 버전이 빌드를 깨뜨렸는지 말하지 않는다
    assert "어느 버전이 빌드를 깨뜨렸는지는 나누어 확인하지 않았습니다. 이 버전은 그대로 두었습니다." in block
    assert md.count(graph_kept_line()) == 1
    assert "## 빌드 오류 수정" in md and "p-1-2" not in md.split("## 처리 기록", 1)[0]


def graph_kept_line() -> str:
    from sbmig.remediations.report import KEPT_BY_FIX_KO
    return KEPT_BY_FIX_KO


# ------------------------------------------------------------------------------------------------ (b) taken back after
def test_the_loop_does_not_fix_the_guess_is_taken_back_and_the_build_passes(tmp_path):
    fx = SeqFixer(["nofix"])
    out, paths, rec = go(tmp_path, [True, FAIL, True], fx, final=scan_result(UTIL))
    assert out.status == INCOMPLETE, (out.reason, out.message)
    assert len(fx.calls) == 1 and fx.calls[0]["applied"] == ["p-1-1", "p-1-2"]
    [back] = ev(rec, "no_hint_taken_back")
    assert back["proposal"] == "p-1-2" and back["after_fix_loop"] is True
    seq = [n for n in names(rec) if n in ("remediation_fix_loop", "remediation_fix_discarded", "no_hint_taken_back",
                                          "no_hint_rebuilt", "round_committed")]
    assert seq == ["remediation_fix_loop", "remediation_fix_loop", "remediation_fix_discarded", "no_hint_taken_back",
                   "no_hint_rebuilt", "round_committed"]
    assert decisions(paths) == [("p-1-1", "auto"), ("p-1-2", graph.D_TAKEN_BACK)]
    rs = out.rounds[0]
    assert rs.applied == ["p-1-1"] and rs.committed and rs.fix is None
    [gone] = rs.fix_discarded
    assert gone.reason == graph.R_FIX_TAKEN_BACK and gone.attempted and not gone.ended_round and gone.llm_calls == 2
    r = util_residual(out)
    assert r.facts["why"] == "no_hint_broke_build" and r.facts["fix_tried"] == "true"
    assert graph.TAKEN_BACK_TRIED in r.detail
    first = paths.round_dir(1) / graph.FIRST_LOOP_DIR
    assert (first / graph.LOOP_FILE).is_file() and not (paths.round_dir(1) / graph.FIX_DIR).exists()
    assert json.loads((first / graph.LOOP_FILE).read_text(encoding="utf-8"))["loop"] == gone.loop_id
    md = paths.report_md.read_text(encoding="utf-8")
    assert md.count("되돌리기 전에 소스를 자동으로 고쳐 보았지만 빌드가 통과하지 않았습니다.") == 1
    assert "그 버전에서는 빌드가 실패해 원래 버전으로 되돌렸습니다(올려 본 버전 3.9)" in md
    from sbmig.remediations import report
    assert report.fix_summary(out)["llm_calls"] == 2              # the set-aside loop's calls are still counted


# ------------------------------------------------------------------------------------------------ (c) second loop fixes
def test_after_the_take_back_the_build_fails_and_the_second_loop_fixes_it(tmp_path):
    fx = SeqFixer(["nofix", "fix"])
    out, paths, rec = go(tmp_path, [True, FAIL, FAIL, True], fx, final=scan_result(UTIL))
    assert out.status == INCOMPLETE, (out.reason, out.message)
    assert [c["applied"] for c in fx.calls] == [["p-1-1", "p-1-2"], ["p-1-1"]]
    assert ev(rec, "no_hint_taken_back")[0]["after_fix_loop"] is True
    assert [e["ok"] for e in ev(rec, "no_hint_rebuilt")] == [False]
    rs = out.rounds[0]
    assert rs.committed and rs.fix.fixed and rs.applied == ["p-1-1"]
    assert [f.reason for f in rs.fix_discarded] == [graph.R_FIX_TAKEN_BACK]
    assert (paths.round_dir(1) / graph.FIRST_LOOP_DIR / graph.LOOP_FILE).is_file()   # the second loop kept it
    assert "no_hint_kept_by_fix" not in names(rec)
    md = paths.report_md.read_text(encoding="utf-8")
    assert graph_kept_line() not in md


# ------------------------------------------------------------------------------------------------ (d) second loop fails
def test_after_the_take_back_neither_loop_fixes_and_the_round_fails_as_before(tmp_path):
    fx = SeqFixer(["nofix", "nofix"])
    out, paths, _rec = go(tmp_path, [True, FAIL, FAIL, FAIL], fx)
    assert out.status == FAILED and out.reason == "candidate_build_failed", out.message
    assert len(fx.calls) == 2
    assert out.message.endswith(" | automatic build fix: not fixed: 1 error(s) left")
    assert out.message.count("automatic build fix") == 1
    rs = out.rounds[0]
    assert rs.fix is not None and not rs.fix.fixed and [f.reason for f in rs.fix_discarded] == [graph.R_FIX_TAKEN_BACK]
    assert decisions(paths)[1] == ("p-1-2", graph.D_TAKEN_BACK)


# ------------------------------------------------------------------------------------------------ (e) confirm fails
def test_the_first_loop_fixed_but_its_confirming_build_fails_the_guess_is_taken_back(tmp_path):
    fx = SeqFixer(["fix"])
    out, paths, rec = go(tmp_path, [True, FAIL, FAIL, True], fx, final=scan_result(UTIL))
    assert out.status == INCOMPLETE, (out.reason, out.message)
    assert len(fx.calls) == 1
    assert ev(rec, "no_hint_taken_back")[0]["after_fix_loop"] is True
    rs = out.rounds[0]
    assert rs.applied == ["p-1-1"] and rs.committed and rs.fix is None
    [gone] = rs.fix_discarded
    assert gone.reason == graph.R_FIX_TAKEN_BACK and gone.discarded_changed == [APP] and not gone.changed
    assert util_residual(out).facts["fix_tried"] == "true"
    assert (paths.accepted / APP).read_text(encoding="utf-8") == FILES[APP]       # the fix is not in the result
    assert "no_hint_kept_by_fix" not in names(rec)


def test_a_fix_that_cannot_be_applied_is_taken_back_too(tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "_overlay_fix", lambda h, r: False)
    fx = SeqFixer(["fix"])
    out, _paths, rec = go(tmp_path, [True, FAIL, True], fx, final=scan_result(UTIL))
    assert out.status == INCOMPLETE, (out.reason, out.message)
    rs = out.rounds[0]
    assert [f.reason for f in rs.fix_discarded] == [graph.R_FIX_TAKEN_BACK] and not rs.fix_discarded[0].ended_round
    assert ev(rec, "no_hint_taken_back")[0]["after_fix_loop"] is True
    assert graph.R_FIX_UNUSABLE not in out.message


# ------------------------------------------------------------------------------------------------ (f) no time
def test_no_time_for_the_first_loop_takes_back_at_once_and_still_builds(tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "first_loop_seconds", lambda h, first: 0.0)
    fx = SeqFixer(["fix"])
    out, paths, rec = go(tmp_path, [True, FAIL, True], fx, final=scan_result(UTIL))
    assert out.status == INCOMPLETE, (out.reason, out.message)
    assert fx.calls == []
    [back] = ev(rec, "no_hint_taken_back")
    assert back["after_fix_loop"] is False
    assert [e["ok"] for e in ev(rec, "no_hint_rebuilt")] == [True]
    rs = out.rounds[0]
    # a loop that never started is not a discarded fix: nothing is set aside, no folder, no record line
    assert rs.committed and rs.fix is None and rs.fix_discarded == []
    assert not (paths.round_dir(1) / graph.FIRST_LOOP_DIR).exists()
    assert [(e["phase"], e.get("reason")) for e in ev(rec, "remediation_fix_loop")] == [("not_started", graph.R_FIX_TIME)]
    assert "fix_tried" not in util_residual(out).facts and graph.TAKEN_BACK_TRIED not in util_residual(out).detail
    md = paths.report_md.read_text(encoding="utf-8")
    assert "되돌리기 전에 소스를 자동으로 고쳐 보았지만" not in md and "빌드 오류 자동 수정" not in md


# ------------------------------------------------------------------------------------------------ (g) / (h) unchanged
OLD_ORDER = ["remediation_fix_loop", "no_hint_taken_back", "no_hint_rebuilt"]


def test_switch_off_takes_back_at_once_without_the_new_key(tmp_path):
    fx = SeqFixer(["fix"])
    out, _paths, rec = go(tmp_path, [True, FAIL, True], fx, final=scan_result(UTIL),
                         cfg=make_cfg(max_rounds=1, no_hint_fix_loop=False))
    assert out.status == INCOMPLETE and fx.calls == []
    [back] = ev(rec, "no_hint_taken_back")
    assert "after_fix_loop" not in back
    assert [n for n in names(rec) if n in OLD_ORDER] == ["no_hint_taken_back", "no_hint_rebuilt"]
    assert out.rounds[0].fix_discarded == [] and "fix_tried" not in util_residual(out).facts


def test_switch_off_a_failing_take_back_build_runs_the_loop_as_before(tmp_path):
    fx = SeqFixer(["fix"])
    _out, _paths, rec = go(tmp_path, [True, FAIL, FAIL, True], fx, final=scan_result(UTIL),
                         cfg=make_cfg(max_rounds=1, no_hint_fix_loop=False))
    assert [c["applied"] for c in fx.calls] == [["p-1-1"]]
    assert [n for n in names(rec) if n in OLD_ORDER] == ["no_hint_taken_back", "no_hint_rebuilt",
                                                          "remediation_fix_loop", "remediation_fix_loop"]


def test_without_a_guess_the_loop_runs_as_before(tmp_path):
    state, paths = make_run(tmp_path, FILES)
    props = _props()
    props[1].risks = []
    fx = SeqFixer(["fix"])
    rec = Recorder()
    c = make_components(scan=FakeScanner({"baseline": [scan_result(finding(), UTIL)], "final-r1": [scan_result()]}),
                        maven=FakeMaven(outcomes=[True, FAIL, True]), fixer=fx,
                        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="", proposals=props)]))
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1), c, save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert out.status == SUCCEEDED and len(fx.calls) == 1
    assert not [n for n in names(rec) if n.startswith("no_hint_")]
    assert out.rounds[0].fix_discarded == [] and not (paths.round_dir(1) / graph.FIRST_LOOP_DIR).exists()


class BuiltFixer(SeqFixer):
    """Every result says that a source change was built, as the real loop's result does after an applied edit."""

    def run(self, cfg, tree, work_dir, **kw):
        out = super().run(cfg, tree, work_dir, **kw)
        out.source_built = True
        return out


def test_only_the_first_loop_stores_that_a_source_change_was_built(tmp_path):
    # a run without a guess: the stored result of its loop is what it was before
    state, paths = make_run(tmp_path, FILES)
    props = _props()
    props[1].risks = []
    rec = Recorder()
    c = make_components(scan=FakeScanner({"baseline": [scan_result(finding(), UTIL)], "final-r1": [scan_result()]}),
                        maven=FakeMaven(outcomes=[True, FAIL, True]), fixer=BuiltFixer(["fix"]),
                        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="", proposals=props)]))
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1), c, save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert out.rounds[0].fix.fixed and "source_built" not in out.rounds[0].fix.to_dict()
    # the switch off: the loop after the take-back
    out, _paths, _rec = go(tmp_path / "off", [True, FAIL, FAIL, True], BuiltFixer(["fix"]), final=scan_result(UTIL),
                           cfg=make_cfg(max_rounds=1, no_hint_fix_loop=False))
    assert out.rounds[0].fix.fixed and "source_built" not in out.rounds[0].fix.to_dict()
    # the new order: the loop that was set aside keeps the fact, the loop after the take-back does not
    out, _paths, _rec = go(tmp_path / "on", [True, FAIL, FAIL, True], BuiltFixer(["nofix", "fix"]),
                           final=scan_result(UTIL))
    rs = out.rounds[0]
    assert [f.source_built for f in rs.fix_discarded] == [True]
    assert rs.fix.fixed and "source_built" not in rs.fix.to_dict()


def test_without_a_fixer_the_guess_is_taken_back_at_once(tmp_path):
    out, _paths, rec = go(tmp_path, [True, FAIL, True], None, final=scan_result(UTIL))
    assert out.status == INCOMPLETE
    assert ev(rec, "no_hint_taken_back")[0]["after_fix_loop"] is False
    assert out.rounds[0].fix_discarded == []


# ------------------------------------------------------------------------------------------------ (i) stop
def test_a_stop_during_the_first_loop_stops_and_a_resume_runs_the_loop_again(tmp_path):
    rec = Recorder()
    fx = SeqFixer(["stop"], rec)
    out, paths, rec = go(tmp_path, [True, FAIL], fx, rec=rec)
    assert out.status == STOPPED and out.message == graph.FIX_STOPPED.format(r=1)
    assert "no_hint_taken_back" not in names(rec) and decisions(paths)[1] == ("p-1-2", "auto")
    rec2 = Recorder()
    fx2 = SeqFixer(["fix"])
    saved = RemediationState.from_dict(rec.saves[-1])
    again = graph.run_remediation(saved, paths, make_cfg(max_rounds=1), comps(FakeMaven(outcomes=[FAIL, True]), fx2),
                                  save=rec2.save, journal=rec2.journal, stop=rec2.stop)
    assert again.status == SUCCEEDED, again.message
    assert len(fx2.calls) == 1 and [e["proposal"] for e in ev(rec2, "no_hint_kept_by_fix")] == ["p-1-2"]
    assert [f.reason for f in again.rounds[0].fix_discarded] == [graph.R_FIX_STOP]


# ------------------------------------------------------------------------------------------------ (j) tolerated
def test_a_tolerated_baseline_takes_the_guess_back_without_a_loop(tmp_path):
    state, paths = make_run(tmp_path, FILES)
    state.baseline_tolerated = True
    fx = SeqFixer(["fix"])
    logs = [lambda p: "[ERROR] /x/src/main/java/App.java:[1,1] old error\n[INFO] BUILD FAILURE\n",
            lambda p: "[ERROR] /x/src/main/java/App.java:[2,1] new error\n[INFO] BUILD FAILURE\n",
            lambda p: "[ERROR] /x/src/main/java/App.java:[1,1] old error\n[INFO] BUILD FAILURE\n"]
    rec = Recorder()
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1),
                                comps(FakeMaven(outcomes=[False, False, False], logs=logs), fx, scan_result(UTIL)),
                                save=rec.save, journal=rec.journal, stop=rec.stop)
    assert fx.calls == []
    assert ev(rec, "no_hint_taken_back")[0]["after_fix_loop"] is False
    assert out.rounds[0].fix_discarded == []


# ------------------------------------------------------------------------------------------------ (k) re-entry
def _final(out, paths):
    rs = out.rounds[0]
    return {"status": out.status, "reason": out.reason, "applied": list(rs.applied), "committed": rs.committed,
            "decisions": decisions(paths), "facts": dict(util_residual(out).facts) if any(
                r.ga == "example:util" for r in out.residuals) else None,
            "fixed": bool(rs.fix and rs.fix.fixed),
            "pom": (paths.accepted / "pom.xml").read_text(encoding="utf-8"),
            "app": (paths.accepted / APP).read_text(encoding="utf-8"),
            "first_loop": (paths.round_dir(1) / graph.FIRST_LOOP_DIR).is_dir(),
            "loop_dir": (paths.round_dir(1) / graph.FIX_DIR).is_dir() and rs.fix is None}


def _resume(rec, paths, outcomes, fixer, final=None, *, logs=None, cfg=None):
    rec2 = Recorder()
    saved = RemediationState.from_dict(rec.saves[-1])
    out = graph.run_remediation(saved, paths, cfg or make_cfg(max_rounds=1),
                                comps(FakeMaven(outcomes=outcomes, logs=logs), fixer, final),
                                save=rec2.save, journal=rec2.journal, stop=rec2.stop)
    return out, rec2


def _kill_once(monkeypatch, name, when=lambda *a: True):
    real = getattr(graph, name)
    hit = {"n": 0}

    def wrapped(*a, **k):
        if not hit["n"] and when(*a):
            hit["n"] += 1
            raise Killed()
        return real(*a, **k)
    monkeypatch.setattr(graph, name, wrapped)


def _not_fixed_reference(tmp_path):
    out, paths, _ = go(tmp_path / "ref", [True, FAIL, True], SeqFixer(["nofix"]), final=scan_result(UTIL))
    return _final(out, paths)


@pytest.mark.parametrize("point", ["set_aside", "keep_folder", "take_back"])
def test_reentry_after_a_loop_that_did_not_fix_ends_as_the_uninterrupted_run(tmp_path, monkeypatch, point):
    ref = _not_fixed_reference(tmp_path)
    if point == "set_aside":
        _kill_once(monkeypatch, "_set_aside_first_loop")           # after the loop's result is saved
    elif point == "keep_folder":
        _kill_once(monkeypatch, "_keep_first_loop")                 # after the set-aside save, before the rename
    else:
        _kill_once(monkeypatch, "_take_back_no_hint")               # after the set-aside, before the take-back
    fx = SeqFixer(["nofix"])
    rec = Recorder()
    with pytest.raises(Killed):
        go(tmp_path / "run", [True, FAIL], fx, rec=rec, final=scan_result(UTIL))
    monkeypatch.undo()
    paths = make_run(tmp_path / "run", FILES)[1]
    out, rec2 = _resume(rec, paths, [FAIL, True], fx, scan_result(UTIL))
    assert len(fx.calls) == 1                                       # the loop does not run again
    assert _final(out, paths) == ref
    assert [f.reason for f in out.rounds[0].fix_discarded] == [graph.R_FIX_TAKEN_BACK]
    assert ev(rec2, "no_hint_taken_back")[0]["after_fix_loop"] is True


WITH_LOG = "[ERROR] the build with the versions chosen without a patched version\n"
WITHOUT_LOG = "[INFO] the build without them\n"


@pytest.mark.parametrize("switch", [True, False])
def test_reentry_after_the_take_back_save_builds_without_the_guess(tmp_path, switch):
    cfg = make_cfg(max_rounds=1, no_hint_fix_loop=switch)
    out0, paths0, _ = go(tmp_path / "ref", [True, FAIL, True], SeqFixer(["nofix"]), final=scan_result(UTIL), cfg=cfg)
    ref = _final(out0, paths0)
    fx = SeqFixer(["nofix"])
    rec = Recorder()
    n = {"calls": 0}

    def on_package(project):
        n["calls"] += 1
        if n["calls"] == 3:
            raise Killed()                                          # during the take-back's build
    with pytest.raises(Killed):
        go(tmp_path / "run", [True, FAIL, True], fx, rec=rec, final=scan_result(UTIL), on_package=on_package, cfg=cfg,
           logs=[lambda p: "[INFO] baseline\n", lambda p: WITH_LOG])
    assert rec.saves[-1]["next_node"] == "build" and rec.saves[-1]["rounds"][0]["applied"] == ["p-1-1"]
    paths = make_run(tmp_path / "run", FILES)[1]
    out, rec2 = _resume(rec, paths, [True], fx, scan_result(UTIL), logs=[lambda p: WITHOUT_LOG], cfg=cfg)
    assert len(fx.calls) == (1 if switch else 0) and _final(out, paths) == ref
    assert "no_hint_taken_back" not in names(rec2)
    rd = paths.round_dir(1)
    assert (rd / "build.log").read_text(encoding="utf-8") == WITH_LOG              # the first failure stays
    assert (rd / graph.TAKEN_BACK_LOG).read_text(encoding="utf-8") == WITHOUT_LOG
    assert out.rounds[0].build.log == f"rounds/1/{graph.TAKEN_BACK_LOG}"
    md = paths.report_md.read_text(encoding="utf-8")
    assert f"로그 `rounds/1/{graph.TAKEN_BACK_LOG}`" in md and "로그 `rounds/1/build.log`" not in md


def test_reentry_after_a_saved_fix_confirms_and_keeps_the_guess(tmp_path):
    out0, paths0, _ = go(tmp_path / "ref", [True, FAIL, True], SeqFixer(["fix"]))
    ref = _final(out0, paths0)
    fx = SeqFixer(["fix"])
    rec = Recorder()

    def on_package(project):
        if (Path(project) / APP).read_text(encoding="utf-8") == FIXED:
            raise Killed()                                          # during the confirming build
    with pytest.raises(Killed):
        go(tmp_path / "run", [True, FAIL, True], fx, rec=rec, on_package=on_package)
    assert rec.saves[-1]["rounds"][0]["fix"]["fixed"] is True
    paths = make_run(tmp_path / "run", FILES)[1]
    out, rec2 = _resume(rec, paths, [True], fx)
    assert len(fx.calls) == 1 and _final(out, paths) == ref and out.status == SUCCEEDED
    assert [e["proposal"] for e in ev(rec2, "no_hint_kept_by_fix")] == ["p-1-2"]


def test_reentry_after_a_failed_confirming_build_takes_back(tmp_path, monkeypatch):
    out0, paths0, _ = go(tmp_path / "ref", [True, FAIL, FAIL, True], SeqFixer(["fix"]), final=scan_result(UTIL))
    ref = _final(out0, paths0)
    _kill_once(monkeypatch, "_set_aside_first_loop")               # the failed confirming build is saved
    fx = SeqFixer(["fix"])
    rec = Recorder()
    with pytest.raises(Killed):
        go(tmp_path / "run", [True, FAIL, FAIL], fx, rec=rec, final=scan_result(UTIL))
    assert rec.saves[-1]["rounds"][0]["fix"]["reason"] == graph.R_FIX_CONFIRM_FAILED
    monkeypatch.undo()
    paths = make_run(tmp_path / "run", FILES)[1]
    out, _ = _resume(rec, paths, [FAIL, True], fx, scan_result(UTIL))
    assert len(fx.calls) == 1 and _final(out, paths) == ref


def test_reentry_after_a_kill_inside_the_first_loop_runs_it_again(tmp_path):
    fx = SeqFixer(["kill", "nofix"])
    rec = Recorder()
    with pytest.raises(Killed):
        go(tmp_path / "run", [True, FAIL], fx, rec=rec, final=scan_result(UTIL))
    paths = make_run(tmp_path / "run", FILES)[1]
    out, rec2 = _resume(rec, paths, [FAIL, True], fx, scan_result(UTIL))
    assert len(fx.calls) == 2 and out.status == INCOMPLETE
    reasons = [f.reason for f in out.rounds[0].fix_discarded]
    assert reasons[0].startswith("interrupted") and reasons[-1] == graph.R_FIX_TAKEN_BACK
    assert ev(rec2, "no_hint_taken_back")[0]["after_fix_loop"] is True
    assert decisions(paths)[1] == ("p-1-2", graph.D_TAKEN_BACK)


def test_a_not_started_first_loop_is_not_forgotten_while_the_guess_is_applied(tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "first_loop_seconds", lambda h, first: 0.0)
    _kill_once(monkeypatch, "_take_back_no_hint")                  # the not-started result is saved, nothing taken back
    fx = SeqFixer(["fix"])
    rec = Recorder()
    with pytest.raises(Killed):
        go(tmp_path / "run", [True, FAIL], fx, rec=rec, final=scan_result(UTIL))
    assert rec.saves[-1]["rounds"][0]["fix"]["reason"] == graph.R_FIX_TIME
    monkeypatch.undo()
    paths = make_run(tmp_path / "run", FILES)[1]
    out, rec2 = _resume(rec, paths, [FAIL, True], fx, scan_result(UTIL))
    assert fx.calls == [] and ev(rec2, "no_hint_taken_back")[0]["after_fix_loop"] is False
    assert "fix_tried" not in util_residual(out).facts
    assert out.rounds[0].fix is None and out.rounds[0].fix_discarded == []


def test_the_second_loop_does_not_remove_a_folder_it_could_not_move(tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "_keep_first_loop", lambda h, r, work: None)      # the rename fails every time
    fx = SeqFixer(["nofix", "fix"])
    out, paths, _ = go(tmp_path, [True, FAIL, FAIL], fx)
    assert len(fx.calls) == 1                                       # the second loop was not started
    assert (paths.round_dir(1) / graph.FIX_DIR / graph.LOOP_FILE).is_file()
    assert out.status == FAILED and "could not be moved" in out.message
    assert isinstance(out.rounds[0].fix, FixResult) and not out.rounds[0].fix.attempted



# ------------------------------------------------------------------------------------------------ fix_tried
def test_a_loop_whose_every_attempt_was_refused_is_not_a_tried_fix(tmp_path):
    out, paths, _rec = go(tmp_path, [True, FAIL, True], SeqFixer(["refused"]), final=scan_result(UTIL))
    r = util_residual(out)
    assert r.facts["why"] == "no_hint_broke_build" and "fix_tried" not in r.facts
    assert graph.TAKEN_BACK_TRIED not in r.detail
    md = paths.report_md.read_text(encoding="utf-8")
    assert "자동으로 고쳐 보았지만" not in md
    gone = out.rounds[0].fix_discarded[0]
    assert gone.attempted and gone.llm_calls == 2 and not gone.source_built      # the record and usage stay


def test_one_applied_attempt_that_did_not_help_is_a_tried_fix(tmp_path):
    out, paths, _rec = go(tmp_path, [True, FAIL, True], SeqFixer(["nofix"]), final=scan_result(UTIL))
    assert util_residual(out).facts["fix_tried"] == "true"
    assert paths.report_md.read_text(encoding="utf-8").count("되돌리기 전에 소스를 자동으로 고쳐 보았지만") == 1


# ------------------------------------------------------------------------------------------------ time
CAP = 1800.0          # fix_loop_max_minutes 30
BUILD = 10.0          # every build takes 10 s on the fake clock
RESERVE = 300.0       # max(300, 2 × 10 s)


class Clock:
    """A fake run clock: builds advance it by BUILD; a loop that is told to use its time advances it by its
    allowance. `stop.time_left` is what `chain._Budget.wrap` attaches in a real run."""

    def __init__(self, total: float):
        self.t, self.total = 0.0, total

        def stop() -> bool:
            return False
        stop.time_left = lambda: self.total - self.t
        self.stop = stop

    def tick(self, _project=None) -> None:
        self.t += BUILD


class TimedFixer(FakeFixer):
    """Fixes the build only when the guess (`p-1-2`) is not applied (the hinted raise's break alone is fixable);
    otherwise uses its whole allowance and ends not fixed. Records each call's allowance."""

    def __init__(self, clock: Clock):
        super().__init__()
        self.clock, self.allowances = clock, []

    def run(self, cfg, tree, work_dir, **kw):
        import time
        allowance = kw["deadline"] - time.monotonic()
        self.allowances.append(allowance)
        self.fixed = "p-1-2" not in [p.id for p in kw["applied"]]
        self.reason = "not fixed: 1 error(s) left"
        out = super().run(cfg, tree, work_dir, **kw)
        if not out.fixed:
            out.source_built = True
            self.clock.t += allowance
        return out


def slow(ok: bool) -> BuildOutcome:
    return BuildOutcome(ok=ok, exit_code=0 if ok else 1, log="rounds/1/build.log", seconds=BUILD,
                        summary="" if ok else "[ERROR] cannot find symbol legacy()")


def timed(tmp_path, total: float, *, switch: bool = True):
    clock = Clock(total)
    fx = TimedFixer(clock)
    state, paths = make_run(tmp_path, FILES)
    rec = Recorder()
    # baseline, first candidate (guess and hinted raise), the build without the guess, the confirming build
    maven = FakeMaven(outcomes=[slow(True), slow(False), slow(False), slow(True)], on_package=clock.tick)
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1, fix_loop_max_minutes=30, no_hint_fix_loop=switch),
                                comps(maven, fx, scan_result(UTIL)), save=rec.save, journal=rec.journal,
                                stop=clock.stop)
    return out, paths, rec, fx


def _outcome(out, paths):
    rs = out.rounds[0]
    return {"status": out.status, "reason": out.reason, "build_ok": bool(rs.build and rs.build.ok),
            "delivered": out.delivery is not None and out.delivery.build_ok, "applied": list(rs.applied),
            "pom": (paths.accepted / "pom.xml").read_text(encoding="utf-8")}


def test_with_room_for_one_loop_only_the_first_loop_does_not_start(tmp_path):
    # time left at the first loop: reserve + one build + the cap + 30 s, less than two loops need
    total = 2 * BUILD + RESERVE + BUILD + CAP + 30
    out, paths, rec, fx = timed(tmp_path / "new", total)
    off, opaths, _orec, _ofx = timed(tmp_path / "off", total, switch=False)
    assert len(fx.allowances) == 1 and fx.allowances[0] == pytest.approx(CAP, abs=1)   # only the later loop ran
    assert ev(rec, "no_hint_taken_back")[0]["after_fix_loop"] is False
    assert _outcome(out, paths) == _outcome(off, opaths)
    assert out.status == INCOMPLETE and out.rounds[0].fix.fixed
    # what the reader and the stored round get are those of the switch-off run
    assert _report(paths) == _report(opaths)
    rs, ors = out.rounds[0], off.rounds[0]
    assert _fix_dict(rs.fix) == _fix_dict(ors.fix) and rs.fix_discarded == ors.fix_discarded == []
    first = ev(rec, "remediation_fix_loop")[0]
    assert (first["phase"], first["reason"]) == ("not_started", graph.R_FIX_TIME)


def _report(paths) -> str:
    import re
    md = paths.report_md.read_text(encoding="utf-8")
    return re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:\d\d)?", "<ts>", md)


def _fix_dict(fix) -> dict:
    d = fix.to_dict() if fix is not None else {}
    d.pop("loop_id", None)                     # a random token per loop
    return d


def test_with_room_for_both_loops_the_first_loop_gets_the_full_cap(tmp_path):
    total = 2 * BUILD + RESERVE + BUILD + 2 * CAP + 100
    _out, _paths, _rec, fx = timed(tmp_path, total)
    assert fx.allowances[0] == pytest.approx(CAP, abs=1)


def test_in_between_the_first_loop_gets_the_remainder_and_the_later_loop_what_it_would_have_had(tmp_path):
    total = 2 * BUILD + RESERVE + BUILD + CAP + 600
    out, _paths, _rec, fx = timed(tmp_path / "new", total)
    _off, _opaths, _orec, ofx = timed(tmp_path / "off", total, switch=False)
    assert len(fx.allowances) == 2
    assert fx.allowances[0] == pytest.approx(600, abs=1)
    assert fx.allowances[1] == pytest.approx(ofx.allowances[0], abs=1)
    assert out.status == INCOMPLETE and out.rounds[0].fix.fixed


def test_without_a_time_limit_the_first_loop_gets_the_cap():
    from types import SimpleNamespace
    h = SimpleNamespace(rcfg=SimpleNamespace(fix_loop_max_minutes=30), time_left=lambda: None,
                        state=SimpleNamespace(baseline_build=None))
    assert graph.first_loop_seconds(h, slow(False)) == CAP
    h.time_left = lambda: RESERVE + BUILD + CAP + 59          # one second short of a first loop
    assert graph.first_loop_seconds(h, slow(False)) == pytest.approx(59)



# ------------------------------------------------------------------------------------------------ the kept line
def test_a_kept_version_that_was_the_only_change_of_its_round_says_nothing_about_splitting(tmp_path):
    from sbmig.remediations.report import KEPT_BY_FIX_KO, KEPT_BY_FIX_ONE_KO
    state, paths = make_run(tmp_path, FILES)
    rec = Recorder()
    c = make_components(scan=FakeScanner({"baseline": [scan_result(UTIL)], "final-r1": [scan_result()]}),
                        maven=FakeMaven(outcomes=[True, FAIL, True]), fixer=SeqFixer(["fix"]),
                        plan=ScriptedPlanner([RoundPlan(round=1, source_tree_hash="", policy_hash="",
                                                        proposals=[_props()[1]])]))
    out = graph.run_remediation(state, paths, make_cfg(max_rounds=1), c, save=rec.save, journal=rec.journal,
                                stop=rec.stop)
    assert out.rounds[0].applied == ["p-1-2"] and [e["proposal"] for e in ev(rec, "no_hint_kept_by_fix")] == ["p-1-2"]
    md = paths.report_md.read_text(encoding="utf-8")
    assert md.count(KEPT_BY_FIX_ONE_KO) == 1 and KEPT_BY_FIX_KO not in md
    assert "나누어 확인하지 않았습니다" not in md
