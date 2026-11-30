"""v2.1z-cp: `build=` says what the final build did; `exit=` / `attn=` say whether the run is a success.

Every case drives the REAL orchestrator (fake Maven / rewrite / restructure only) into one way a run ends and reads
`report.build_passed`, `report.success`, the exit code and the token of `report_result_line`."""
from __future__ import annotations

import json

import pytest

from sbmig.cli import run_exit_code
from sbmig.core.models import CaseType, RunReport
from sbmig.report.result_line import passed_build_veto, report_build_ok, report_result_line

from .fakes import (FakeBuildRunner, FakeFixer, FakeRestructurer, FakeRewriteRunner, bad_build, compile_error,
                    make_profile, ok_build, v2_msa_plan, write_script)
from .test_framework_no_loop import run as fw_run
from .test_hollow_reactor import HOLLOW, _run as hollow_run, _ws as hollow_ws
from .test_orchestrator import make_orch
from .test_orchestrator_framework import reduced_orch
from .test_remediation_flow import ivas_env, one_fix, run_flow  # noqa: F401 - ivas_env is a fixture
from .test_restructure_reset import HalfwayRestructurer

ENGINES = ["graph", "inline"]


def _engine(cfg, engine):
    c = cfg.model_copy(deep=True)
    c.loop.engine = engine
    return c


def bare(**kw) -> RunReport:
    base = {"run_id": "old", "project_name": "p", "case_type": "pure_java", "started_at": "2026-11-30T00:00:00Z"}
    return RunReport.model_validate({**base, **kw})


def token(report) -> str:
    return report_result_line(report).split(" build=")[1].split()[0]


def stored(ws) -> dict:
    return json.loads((ws.run_dir / "report.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("engine", ENGINES)
def test_hollow_reactor_with_a_passing_build_says_build_ok(cfg, tmp_path, engine):
    ws = hollow_ws(tmp_path, HOLLOW)
    _orch, report = hollow_run(_engine(cfg, engine), ws)
    assert report.build_passed is True and report.success is False and run_exit_code(report) == 2
    line = report_result_line(report)
    assert " exit=2 build=ok " in line and "hollow-reactor" in line.split("attn=")[1]
    assert passed_build_veto(report) == "hollow-reactor"
    # the stored report carries the fact, and the journal's report event too
    assert stored(ws)["build_passed"] is True
    ev = [json.loads(x) for x in ws.journal_path.read_text().splitlines() if '"event": "report"' in x]
    assert ev and ev[-1]["build_passed"] is True


@pytest.mark.parametrize("crash", [True, False])
def test_failed_restructure_with_a_passing_build_says_build_ok(cfg, ws, crash):
    report = make_orch(cfg, ws, restructurer=HalfwayRestructurer(crash),
                       build=FakeBuildRunner(ws, fn=lambda w, c: ok_build())).run()
    assert "restructure-failed" in report.flags and not report.success and run_exit_code(report) == 2
    assert report.build_passed is True and token(report) == "ok"
    assert "restructure-failed" in report_result_line(report).split("attn=")[1]
    assert passed_build_veto(report) == "restructure-failed"


def test_ordinary_failed_final_build_says_fail(cfg, ws):
    cfg.loop.phases["verify"].max_iterations = 1
    report = make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, c: bad_build(compile_error())),
                       fixer=FakeFixer(script_fn=lambda w, c, ctx: write_script({"notes.txt": "x\n"}))).run()
    assert report.build_passed is False and not report.success and run_exit_code(report) == 2
    assert token(report) == "FAIL" and passed_build_veto(report) is None


def test_msa_with_one_failing_service_says_fail(cfg, ws):
    cfg.loop.phases["verify"].max_iterations = 1

    def build(w, c):
        return bad_build(compile_error("svc-a/src/main/java/A.java")) if c["module"] == "svc-a" else ok_build()
    report = make_orch(cfg, ws, plan=v2_msa_plan(), build=FakeBuildRunner(ws, fn=build), rewrite=FakeRewriteRunner(ws),
                       profile=make_profile(CaseType.MSA),
                       fixer=FakeFixer(script_fn=lambda w, c, ctx: write_script({"notes.txt": "x\n"}))).run()
    # the last service's build passed, the run's final builds did not
    assert report.build_passed is False and token(report) == "FAIL" and not report.success


def test_msa_whose_second_service_build_did_not_run_says_fail(cfg, ws):
    def build(w, c):
        if c["label"].startswith("verify") and c["module"] == "svc-b":
            raise OSError("mvn could not start")                         # svc-b's final build never gives a result
        return ok_build()
    orch = make_orch(cfg, ws, plan=v2_msa_plan(), build=FakeBuildRunner(ws, fn=build), rewrite=FakeRewriteRunner(ws),
                     profile=make_profile(CaseType.MSA))
    report = orch.run()
    assert [s.id for s in orch._verify_missing()] == ["verify.build@svc-b"]
    # svc-a passed; the planned final builds did not all run
    assert report.build_passed is False and not report.success and token(report) == "FAIL"


def test_msa_all_services_pass_says_ok(cfg, ws):
    report = make_orch(cfg, ws, plan=v2_msa_plan(), build=FakeBuildRunner(ws, fn=lambda w, c: ok_build()),
                       rewrite=FakeRewriteRunner(ws), profile=make_profile(CaseType.MSA)).run()
    assert report.success and report.build_passed is True and run_exit_code(report) == 0 and token(report) == "ok"


def test_aborted_run_whose_best_effort_build_passes_keeps_fail(cfg, ws):
    from sbmig.loop import MissingComponentError

    class Boom(FakeRestructurer):
        def apply(self, *a, **k):
            raise MissingComponentError("sbmig.restructure.Restructurer cannot be imported")
    build = FakeBuildRunner(ws, fn=lambda w, c: ok_build())
    report = make_orch(cfg, ws, build=build, restructurer=Boom()).run()
    assert "aborted" in report.flags and run_exit_code(report) == 3
    assert build.calls[-1]["label"] == "verify" and report.final_build is not None and report.final_build.ok
    # the stored fact says what the build did; the token of an aborted run stays as before
    assert report.build_passed is True
    assert " exit=3 build=FAIL " in report_result_line(report)
    assert passed_build_veto(report) is None


def test_framework_conversion_done_build_failed_says_fail(cfg, ws):
    ws.write("src/main/java/com/x/Foo.java", "class Foo { broken }\n")
    ws.commit("as-is broken")
    _orch, report, *_ = fw_run(cfg, ws, fix_loop=False)
    assert report.build_passed is False and not report.success and run_exit_code(report) == 2
    assert token(report) == "FAIL"


def test_framework_conversion_failed_build_passed_says_ok(cfg, ws):
    rewrite = FakeRewriteRunner(ws, ok=False, error="Failed to parse pom: Invalid UTF-8 middle byte 0xce")
    orch, *_ = reduced_orch(cfg, ws, rewrite=rewrite)
    report = orch.run()
    assert "rewrite-failed" in report.flags and not report.success and run_exit_code(report) == 2
    assert report.build_passed is True and token(report) == "ok"
    assert passed_build_veto(report) is None             # worded by the conversion labels, not as a passed-build veto


def test_remediation_only_flow_keeps_its_own_rule(cfg, tmp_path, ivas_env):  # noqa: F811
    _, _ws, report, _, _ = run_flow(cfg, tmp_path, one_fix())
    assert report.flow == "remediation" and report.build_passed is None
    assert " exit=0 build=ok " in report_result_line(report) and passed_build_veto(report) is None
    from .test_remediation_flow import FakeMaven
    _, _ws, failed, _, _ = run_flow(cfg, tmp_path / "b", one_fix(maven=FakeMaven(outcomes=[False])))
    assert failed.build_passed is None and " exit=2 build=FAIL " in report_result_line(failed)


@pytest.mark.parametrize("success, flags, expect", [
    (False, ["hollow-reactor"], "FAIL"),         # old report of a hollow reactor: as before
    (True, [], "ok"),
    (False, [], "FAIL"),
])
def test_report_without_build_passed_keeps_the_old_token(success, flags, expect):
    old = bare(**{"success": success, "flags": flags})
    assert old.build_passed is None
    assert report_result_line(old).split(" build=")[1].split()[0] == expect
    assert passed_build_veto(old) is None
    # the same for a report.json read as a dict (no build_passed key)
    assert passed_build_veto({"success": success, "flags": flags}) is None


def test_rules_do_not_contradict_each_other():
    # an aborted report never takes build_passed; the remediation flow never does either
    aborted = bare(**{"success": False, "flags": ["aborted"], "build_passed": True})
    assert report_build_ok(aborted) is False and report_build_ok(aborted.model_copy(update={"flags": []}), 3) is False
    rem = bare(**{"flow": "remediation", "build_passed": True,
                                    "remediation": {"status": "FAILED", "reason": "baseline_build_failed"}})
    assert report_build_ok(rem) is False
