"""INTERFACES "v2.1z-cp": a run whose final builds passed (`build_passed`) and that is not a success only because
of `hollow-reactor` or `restructure-failed` is never worded as a failed build, in the English report and in the
Korean guide. The reports come from the REAL orchestrator (the fakes of tests/loop); every other end and a report
written before the field existed (`build_passed` None) read exactly as before."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.analyze import analyze_project
from sbmig.core.workspace import Workspace
from sbmig.report import render_markdown
from sbmig.report.guide_ko import head_lines, purpose_lines
from sbmig.report.markdown import result_label
from sbmig.report.result_line import report_result_line
from tests.loop.fakes import (
    FakeBuildRunner,
    FakeRewriteRunner,
    bad_build,
    compile_error,
    make_project,
    ok_build,
)
from tests.loop.test_hollow_reactor import HOLLOW, _ws
from tests.loop.test_orchestrator import FOO, make_orch
from tests.loop.test_restructure_reset import HalfwayRestructurer
from tests.loop.test_v21zck_reduced_run_records import _failing_build
from tests.loop.test_v21zck_reduced_run_records import _run as reduced_run

HOLLOW_EN = "❌ SOURCES NOT MIGRATED (the build passed)"
HOLLOW_KO = "❌ 소스가 이관되지 않았습니다 (빌드는 통과했습니다)"
RESTR_EN = "❌ RESTRUCTURE FAILED (the build passed)"
RESTR_KO = "❌ 재구성에 실패했습니다 (빌드는 통과했습니다)"
FAILED_EN = "❌ NOT BUILDING"
FAILED_KO = "❌ 빌드 실패"
# what a failed build reads like; none of it may appear for a run whose build passed
FAILED_WORDS_EN = ("NOT BUILDING", "No structured errors were captured", "although its final build failed",
                   "final build failed", "build does not pass")
FAILED_WORDS_KO = ("빌드 실패", "최종 빌드가 아직 통과하지 않습니다", "빌드가 통과하지 않았습니다", "빌드는 통과하지 않았",
                   "남은 빌드 오류", "해결하지 못한 오류", "빌드는 실패")


def _ws_plain(tmp_path: Path) -> Workspace:
    w = Workspace.from_input(make_project(tmp_path), tmp_path / "out", run_id="t-run")
    w.git_init()
    return w


def hollow(cfg, tmp_path):
    ws = _ws(tmp_path, HOLLOW)
    return make_orch(cfg, ws, analyzer=analyze_project, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build())).run()


def restructure_failed(cfg, tmp_path):
    ws = _ws_plain(tmp_path)
    return make_orch(cfg, ws, restructurer=HalfwayRestructurer(False),
                     build=FakeBuildRunner(ws, fn=lambda w, c: ok_build())).run()


def failed_build(cfg, tmp_path):
    ws = _ws_plain(tmp_path)
    return make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, c: bad_build(compile_error(FOO)))).run()


def aborted_hollow(cfg, tmp_path):
    """A hollow tree stopped by the user after the conversion; whatever ran after the abort, it reads as aborted."""
    ws = _ws(tmp_path, HOLLOW)
    rw = FakeRewriteRunner(ws)
    ws.stop_requested = lambda: bool(rw.runs)          # type: ignore[method-assign]
    return make_orch(cfg, ws, analyzer=analyze_project, rewrite=rw,
                     build=FakeBuildRunner(ws, fn=lambda w, c: ok_build())).run()


def converted_not_built(cfg, tmp_path):
    return reduced_run(cfg, _ws_plain(tmp_path), build_fn=_failing_build)[0]


def success(cfg, tmp_path):
    ws = _ws_plain(tmp_path)
    return make_orch(cfg, ws, build=FakeBuildRunner(ws, fn=lambda w, c: ok_build())).run()


def _old(report):
    """The same report as one written before `build_passed` existed."""
    return report.model_copy(update={"build_passed": None})


def _both(report, cfg) -> tuple[str, str]:
    return render_markdown(report, "en", cfg), render_markdown(report, "ko", cfg)


# ------------------------------------------------------------------------------------- the engine's ends
def test_hollow_reactor_with_a_passing_build(cfg, tmp_path):
    r = hollow(cfg, tmp_path)
    assert r.build_passed is True and not r.success and "hollow-reactor" in r.flags
    en, ko = _both(r, cfg)
    assert f"| **Result** | {HOLLOW_EN} |" in en
    assert f"| **결과** | {HOLLOW_KO} |" in ko
    assert f"`{report_result_line(r)}`" in en and f"`{report_result_line(r)}`" in ko
    for w in FAILED_WORDS_EN:
        assert w not in en, w
    for w in FAILED_WORDS_KO:
        assert w not in ko, w
    # the reason is still named first where the owning team reads it
    assert "were NOT migrated" in en.split("### From here on, your team", 1)[1].split("\n2. ", 1)[0]
    assert "1. Maven reactor가 컴파일하는 소스가 없습니다." in ko


def test_failed_restructure_with_a_passing_build(cfg, tmp_path):
    r = restructure_failed(cfg, tmp_path)
    assert r.build_passed is True and not r.success and "restructure-failed" in r.flags
    assert "hollow-reactor" not in r.flags
    en, ko = _both(r, cfg)
    assert f"| **Result** | {RESTR_EN} |" in en
    assert f"| **결과** | {RESTR_KO} |" in ko
    # no error list was kept: the section says the build passed instead of pointing at a failed build's log
    assert "None. The final build passed." in en
    for w in FAILED_WORDS_EN:
        assert w not in en, w
    for w in FAILED_WORDS_KO:
        assert w not in ko, w


def test_hollow_reactor_wins_over_a_failed_restructure(cfg, tmp_path):
    r = hollow(cfg, tmp_path)
    r.flags.append("restructure-failed")
    assert result_label(r) == HOLLOW_EN and result_label(r, "ko") == HOLLOW_KO


def test_an_ordinary_failed_build_reads_as_before(cfg, tmp_path):
    r = failed_build(cfg, tmp_path)
    assert r.build_passed is False and not r.success
    en, ko = _both(r, cfg)
    assert f"| **Result** | {FAILED_EN} (final `mvn clean package`) |" in en
    assert f"| **결과** | {FAILED_KO} (최종 `mvn clean package`) |" in ko
    assert "최종 빌드가 아직 통과하지 않습니다." in ko
    assert _both(_old(r), cfg) == (en, ko)


def test_a_failed_build_on_a_hollow_reactor_is_a_failed_build(cfg, tmp_path):
    """The veto label needs a passing build: a hollow tree whose build fails keeps NOT BUILDING."""
    r = hollow(cfg, tmp_path)
    r = r.model_copy(update={"build_passed": False})
    assert result_label(r) == FAILED_EN and result_label(r, "ko") == FAILED_KO
    assert "최종 빌드가 아직 통과하지 않습니다." in "\n".join(purpose_lines(r))


def test_an_aborted_run_reads_as_aborted(cfg, tmp_path):
    r = aborted_hollow(cfg, tmp_path)
    assert "aborted" in r.flags and not r.success
    en, ko = _both(r, cfg)
    assert HOLLOW_EN not in en and HOLLOW_KO not in ko
    assert "| **결과** | ❌ 실행 중단 (" in ko
    assert f"| **Result** | {FAILED_EN} (final `mvn clean package`) |" in en
    # whatever `build_passed` says, an aborted run renders as it did without it
    assert _both(_old(r), cfg) == (en, ko)
    assert _both(r.model_copy(update={"build_passed": True}), cfg) == (en, ko)


def test_a_framework_run_whose_conversion_is_done(cfg, tmp_path):
    r = converted_not_built(cfg, tmp_path)
    assert r.build_passed is False and not r.success
    en, ko = _both(r, cfg)
    assert "| **Result** | ✅ CONVERTED (the build does not pass) |" in en
    assert "| **결과** | ✅ JDK 21, Jakarta 변환 완료 (변환 뒤 빌드는 실패) |" in ko
    assert _both(_old(r), cfg) == (en, ko)


def test_a_successful_run(cfg, tmp_path):
    r = success(cfg, tmp_path)
    assert r.build_passed is True and r.success
    en, ko = _both(r, cfg)
    assert "| **Result** | ✅ BUILD SUCCESS (final `mvn clean package`) |" in en
    assert "| **결과** | ✅ 빌드 성공 (최종 `mvn clean package`) |" in ko
    assert _both(_old(r), cfg) == (en, ko)


# ------------------------------------------------------------------------------------- old reports
@pytest.mark.parametrize("make", [hollow, restructure_failed], ids=["hollow", "restructure"])
def test_a_report_without_build_passed_reads_as_before(cfg, tmp_path, make):
    r = _old(make(cfg, tmp_path))
    en, ko = _both(r, cfg)
    assert f"| **Result** | {FAILED_EN} (final `mvn clean package`) |" in en
    assert f"| **결과** | {FAILED_KO} (최종 `mvn clean package`) |" in ko
    assert head_lines(r)[2] == f"| **결과** | {FAILED_KO} (최종 `mvn clean package`) |"
    assert HOLLOW_EN not in en and RESTR_EN not in en


def test_the_same_report_from_report_json_renders_the_same(cfg, tmp_path):
    """`build_passed` survives report.json: the run folder read back renders the new label."""
    from sbmig.core.models import RunReport

    r = hollow(cfg, tmp_path)
    back = RunReport.model_validate_json(r.model_dump_json())
    assert back.build_passed is True and _both(back, cfg) == _both(r, cfg)


# ------------------------------------------------------------------------------------- the remediation sentence
REM_A = ("Chained after the migration's BUILD SUCCESS (remediation.after_migration); it does not change the migration "
         "result above.")
REM_B = ("Chained after the migration although its final build failed (a framework project: "
         "remediation.after_failed_build); it does not change the migration result above.")
REM_C = ("Chained after the migration although it is not a success (its build passed; a framework project: "
         "remediation.after_failed_build); it does not change the migration result above.")
REM_A_KO = "마이그레이션 빌드가 성공한 뒤 이어서 실행했습니다."
REM_B_KO = "마이그레이션 빌드는 통과하지 않았지만, 프레임워크 프로젝트라 취약점 조치를 이어서 실행했습니다."
REM_C_KO = "마이그레이션 빌드는 통과했지만 마이그레이션이 성공한 것은 아닙니다. 프레임워크 프로젝트라 취약점 조치를 이어서 실행했습니다."
REM_ALL = (REM_A, REM_B, REM_C)
REM_ALL_KO = (REM_A_KO, REM_B_KO, REM_C_KO)


def _chained_reduced(cfg, tmp_path, monkeypatch, *, hollow_tree=False, build_ok=True, rewrite_ok=True):
    """A framework run (reduced scope) with the remediation chained, on the real orchestrator. Without IVAS values
    the chain is entered and saved as skipped, which is the record every chained report carries first."""
    from tests.loop.test_orchestrator_framework import FakeFw, install, reduced_orch

    for name in ("IVAS_BASE_URL", "IVAS_USER_ID", "IVAS_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    install(monkeypatch, FakeFw())
    ws = _ws(tmp_path, HOLLOW) if hollow_tree else _ws_plain(tmp_path)
    c = cfg.model_copy(deep=True)
    c.remediation.after_migration = True
    rw = FakeRewriteRunner(ws) if rewrite_ok else \
        FakeRewriteRunner(ws, ok=False, error="Failed to parse pom: Invalid UTF-8 middle byte 0xce")
    build = FakeBuildRunner(ws, fn=(lambda w, call: ok_build()) if build_ok else
                            (lambda w, call: bad_build(compile_error(FOO))))
    orch, *_ = reduced_orch(c, ws, rewrite=rw, build=build)
    r = orch.run()
    assert isinstance(r.remediation, dict) and r.remediation.get("status")
    return r


def _rem_sentences(r, cfg) -> tuple[list[str], list[str]]:
    en, ko = _both(r, cfg)
    return [x for x in REM_ALL if x in en], [x for x in REM_ALL_KO if x in ko]


def test_remediation_after_a_success(cfg, tmp_path, monkeypatch):
    r = _chained_reduced(cfg, tmp_path, monkeypatch)
    assert r.success and r.build_passed is True
    assert _rem_sentences(r, cfg) == ([REM_A], [REM_A_KO])
    assert _both(_old(r), cfg) == _both(r, cfg)


def test_remediation_after_a_failed_build(cfg, tmp_path, monkeypatch):
    r = _chained_reduced(cfg, tmp_path, monkeypatch, build_ok=False)
    assert not r.success and r.build_passed is False
    assert _rem_sentences(r, cfg) == ([REM_B], [REM_B_KO])


@pytest.mark.parametrize("hollow_tree", [False, True], ids=["plain", "hollow"])
def test_remediation_after_a_passing_build_that_is_not_a_success(cfg, tmp_path, monkeypatch, hollow_tree):
    """The conversion failed and the build passed: the remediation is chained by remediation.after_failed_build."""
    r = _chained_reduced(cfg, tmp_path, monkeypatch, hollow_tree=hollow_tree, rewrite_ok=False)
    assert "rewrite-failed" in r.flags and ("hollow-reactor" in r.flags) == hollow_tree
    assert not r.success and r.build_passed is True
    assert _rem_sentences(r, cfg) == ([REM_C], [REM_C_KO])
    # a report without `build_passed` keeps the earlier rule: a skipped chain read as BUILD SUCCESS
    old = _old(r)
    assert _rem_sentences(old, cfg) == ([REM_A], [REM_A_KO])


def test_remediation_sentence_on_a_ran_chain(cfg, tmp_path):
    """The graph does not chain after a restructure that failed; a report carrying a chain anyway gets case (c)."""
    r = restructure_failed(cfg, tmp_path)
    r.remediation = {"status": "SUCCEEDED", "dir": "remediation"}
    assert _rem_sentences(r, cfg) == ([REM_C], [REM_C_KO])
    # the same report without `build_passed`: the earlier rule, "although its final build failed"
    assert _rem_sentences(_old(r), cfg) == ([REM_B], [REM_B_KO])


# ------------------------------------------------------------------------------------- the console summary
CONSOLE_ENDS = {"hollow": (hollow, " - SOURCES NOT MIGRATED (the build passed)   run t-run"),
                "restructure": (restructure_failed, " - RESTRUCTURE FAILED (the build passed)   run t-run"),
                "failed-build": (failed_build, " - NOT BUILDING   run t-run"),
                "aborted": (aborted_hollow, " - NOT BUILDING   run t-run"),
                "converted": (converted_not_built, " - CONVERTED (the build does not pass)   run t-run"),
                "success": (success, " - BUILD SUCCESS   run t-run")}


@pytest.mark.parametrize("end", list(CONSOLE_ENDS))
def test_console_line(cfg, tmp_path, end):
    from .test_v21zck_conversion_complete import _console

    make, tail = CONSOLE_ENDS[end]
    r = make(cfg, tmp_path)
    assert _console(r).endswith(tail)
    old = _console(_old(r))
    # a report without `build_passed` prints today's line: only the two new names fall back to NOT BUILDING
    assert old.endswith(" - NOT BUILDING   run t-run" if end in ("hollow", "restructure") else tail)
