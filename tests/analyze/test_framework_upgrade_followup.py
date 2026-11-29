"""The hand-over line, the error-list note and the parent abort reason of a framework run, upgraded or not.

An upgraded run (`FrameworkUse.way == "upgrade"`) takes its fix loop from `upgrade.fix_loop` and its parent pom from the
upgrade, so its sentences name that key and that parent. Every other run keeps the sentences byte for byte (the old
texts are spelled out here as literals). `UPGRADED_LINES` is also read by tests/report/test_report_i18n.py, which checks
that every Korean line rule matches a real line."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from sbmig.analyze.framework import (
    NO_FIX_LOOP_NOTE,
    NO_FIX_LOOP_PREFIX,
    UPGRADE_NO_FIX_LOOP_NOTE,
    is_upgraded,
    no_fix_loop_followup,
    no_fix_loop_note,
    reduced_parent_reason,
)
from sbmig.core.models import FrameworkUse
from sbmig.report.i18n import tr_line
from tests.report.test_report_i18n import _wording_problems

COORDS = "com.example.fw:example-fw-parent:1.2.0"

# the texts as they were before upgraded runs got their own (a run that is not upgraded must still get these)
OLD_FOLLOWUP_ERRORS = ("framework project: build errors are not fixed automatically (framework.fix_loop: false) — 3 "
                       "error(s) remain after the JDK 21 + jakarta conversion; see the error list")
OLD_FOLLOWUP_LOG = ("framework project: build errors are not fixed automatically (framework.fix_loop: false) — the "
                    "build failed after the JDK 21 + jakarta conversion; see the build log")
OLD_NOTE = "not tried: framework project — build errors are not fixed automatically (framework.fix_loop: false)"
OLD_PARENT = (f"Maven cannot resolve the parent pom {COORDS}; a framework project keeps its own parent pom, so the "
              "repository must serve it (settings: default). Make the repository serve it and rerun")

# the blocked suggestion of an upgraded run's parent abort (BuildFixLoop._framework_parent_abort, pinned in
# tests/fix/test_upgrade_scope_prompt.py against the loop's own text)
UPGRADED_SUGGESTION = (f"parent `{COORDS}` is not resolvable with settings `default`: this is an upgraded framework "
                       "project (com.example.fw:example-fw-core) and keeps the parent the upgrade left — make the "
                       "repository serve it (or fix the settings / mirror) and rerun; nothing in the project can "
                       "replace it")
# a run planned as an upgrade whose step did not apply it (nothing to change, or the run ended before the step)
PLANNED_LINES = [no_fix_loop_followup(2, key="upgrade.fix_loop"), no_fix_loop_followup(0, key="upgrade.fix_loop")]
# a run whose recipes did not run or did not succeed: no "after the conversion"
UNCONVERTED_LINES = [no_fix_loop_followup(4, converted=False), no_fix_loop_followup(0, converted=False),
                     no_fix_loop_followup(4, key="upgrade.fix_loop", converted=False)]
UPGRADED_LINES = [no_fix_loop_followup(3, True), no_fix_loop_followup(0, True),
                  reduced_parent_reason(COORDS, "default", True), UPGRADED_SUGGESTION, *PLANNED_LINES]


def test_a_run_that_is_not_upgraded_keeps_every_text():
    assert NO_FIX_LOOP_NOTE == OLD_NOTE and no_fix_loop_note() == OLD_NOTE and no_fix_loop_note(False) == OLD_NOTE
    assert no_fix_loop_followup(3) == OLD_FOLLOWUP_ERRORS and no_fix_loop_followup(3, False) == OLD_FOLLOWUP_ERRORS
    assert no_fix_loop_followup(0) == OLD_FOLLOWUP_LOG
    assert reduced_parent_reason(COORDS, "default") == OLD_PARENT
    assert NO_FIX_LOOP_PREFIX in OLD_FOLLOWUP_ERRORS


def test_an_upgraded_run_names_upgrade_fix_loop_and_the_upgrade():
    up3, up0, parent, _ = UPGRADED_LINES[:4]
    for text in (up3, up0, no_fix_loop_note(True)):
        assert "(upgrade.fix_loop: false)" in text and "framework.fix_loop" not in text
    assert no_fix_loop_note(True) == UPGRADE_NO_FIX_LOOP_NOTE
    assert up3 == ("upgraded framework project: build errors are not fixed automatically (upgrade.fix_loop: false) — 3 "
                   "error(s) remain after the JDK 21 + jakarta conversion and the framework upgrade; see the error list")
    assert up0.endswith("— the build failed after the JDK 21 + jakarta conversion and the framework upgrade; see the "
                        "build log")
    assert "keeps its own parent" not in parent
    assert "the parent pom the upgrade left (the Spring Boot parent it set, or the project's own parent it kept)" in parent


def test_is_upgraded_is_the_way():
    assert is_upgraded(FrameworkUse(way="upgrade")) and not is_upgraded(FrameworkUse()) and not is_upgraded(None)


@pytest.mark.parametrize("line", UPGRADED_LINES, ids=["errors", "log", "parent", "suggestion", "planned-errors",
                                                    "planned-log"])
def test_the_upgraded_lines_have_calm_korean(line):
    ko = tr_line("ko", line)
    assert ko != line and not _wording_problems(ko), (ko, _wording_problems(ko))
    for bad in ("실패", "미완료", "framework.fix_loop"):
        assert bad not in ko, bad
    assert "업그레이드" in ko or "(upgrade.fix_loop: false)" in ko
    assert tr_line("en", line) == line
    # an abort reason is shown with its prefix too
    if line.startswith("Maven cannot resolve"):
        assert tr_line("ko", f"run aborted: {line}") == f"실행 중단: {ko}"


def test_the_upgraded_korean_keeps_its_values():
    assert "3건" in tr_line("ko", UPGRADED_LINES[0]) and "(upgrade.fix_loop: false)" in tr_line("ko", UPGRADED_LINES[0])
    assert COORDS in tr_line("ko", UPGRADED_LINES[2])
    ko = tr_line("ko", UPGRADED_SUGGESTION)
    assert f"`{COORDS}`" in ko and "com.example.fw:example-fw-core" in ko and "settings `default`" in ko


def test_the_plain_korean_is_unchanged():
    assert tr_line("ko", OLD_FOLLOWUP_ERRORS).startswith("사내 프레임워크 프로젝트라 빌드 오류를 자동으로 고치지 않았습니다"
                                                         "(framework.fix_loop: false).")
    assert tr_line("ko", OLD_PARENT) == ("부모 pom을 저장소에서 받지 못했습니다(" + COORDS + "). 프레임워크 프로젝트는 부모 "
                                         "pom을 바꾸지 않으므로 저장소에서 받을 수 있어야 합니다.")


# ---------------------------------------------------------------- the orchestrator decides as `_fix_loop_key` does
def _orch_stub(way: str, unresolved: int = 2, applied: bool = False):
    from sbmig.loop.orchestrator import Orchestrator
    use = FrameworkUse(scope="jdk-jakarta", way=way)
    stub = SimpleNamespace(profile=SimpleNamespace(framework=use), no_fix_loop=True,
                           _verify_results=[SimpleNamespace(ok=False)])
    stub._fix_loop_key = lambda: Orchestrator._fix_loop_key(stub)
    stub._first_lines_end = lambda report: 0
    from sbmig.core.models import Phase, PhaseResult, RewriteResult
    report = SimpleNamespace(unresolved=[object()] * unresolved, manual_followups=["other line"],
                             upgrade=SimpleNamespace(upgraded=applied) if way else None,
                             phases=[PhaseResult(phase=Phase.TRANSFORM, ok=True,
                                                 rewrite_results=[RewriteResult(ok=True, recipes=[])])])
    Orchestrator._no_fix_loop_followup(stub, report)
    return report


def test_the_orchestrator_hand_over_line_follows_the_way():
    assert _orch_stub("").manual_followups[0] == no_fix_loop_followup(2)
    assert _orch_stub("upgrade", applied=True).manual_followups[0] == no_fix_loop_followup(2, True)
    # planned, but the step changed nothing or the run ended before it: the plain line with the key that decided
    assert _orch_stub("upgrade").manual_followups[0] == PLANNED_LINES[0]
    assert PLANNED_LINES[0] == OLD_FOLLOWUP_ERRORS.replace("3 error(s)", "2 error(s)").replace(
        "framework.fix_loop", "upgrade.fix_loop")


# ---------------------------------------------------------------- the framework line of the hand-over (Korean)
FW_KEY = "com.example.fw:example-fw-core"
OLD_FW_TAIL = "JDK 21과 Jakarta만 적용했고 구조 정리와 구조 검토는 하지 않았습니다. 부모 pom과 프레임워크 버전은 그대로입니다."


def _use(way: str = "", fix_loop: bool = False, name: str = "Example") -> FrameworkUse:
    from sbmig.core.models import FrameworkEvidence
    ev = FrameworkEvidence(source="direct", artifact=FW_KEY, version="2.0.0", where="pom.xml")
    return FrameworkUse(patterns=[FW_KEY], evidence=[ev], scope="jdk-jakarta", name=name, fix_loop=fix_loop, way=way)


def test_the_framework_line_of_a_run_that_is_not_upgraded_is_unchanged():
    from sbmig.analyze.framework import framework_followup
    for fix_loop in (True, False):
        assert framework_followup(_use(fix_loop=fix_loop)) == (
            f"Example 프레임워크 프로젝트입니다({FW_KEY} 2.0.0, pom.xml에 직접 선언). " + OLD_FW_TAIL)


@pytest.mark.parametrize("fix_loop", [True, False], ids=["loop-on", "loop-off"])
def test_the_framework_line_of_an_upgraded_run_says_what_is_planned(fix_loop):
    """Written at analysis, before `transform.framework_upgrade`: true whether the step applies the upgrade, finds
    nothing to change or stops the run, so it names the way and the order, never a result."""
    from sbmig.analyze.framework import framework_followup
    line = framework_followup(_use("upgrade", fix_loop))
    head = (f"Example 프레임워크 프로젝트입니다({FW_KEY} 2.0.0, pom.xml에 직접 선언). 프레임워크 업그레이드 방식으로 "
            "진행하는 실행입니다. JDK 21과 Jakarta 레시피를 적용한 다음 프레임워크를 Spring Boot를 지원하는 버전으로 "
            "올리고 프로젝트를 Spring Boot 애플리케이션으로 바꾸는 단계를 둡니다. 구조 정리, 사내 부모 pom 적용, 구조 "
            "검토는 하지 않습니다. ")
    tail = "빌드 오류가 남으면 자동으로 고칩니다." if fix_loop else "빌드 오류 자동 수정은 하지 않습니다(upgrade.fix_loop: false)."
    assert line == head + tail
    for bad in ("Jakarta만 적용", "그대로", "실패", "미완료", "framework.fix_loop", "올렸", "바꿨", "적용했"):
        assert bad not in line, bad
    assert not _wording_problems(line), _wording_problems(line)
    # the line is Korean in the source; the line rules leave it as it is in both languages
    assert tr_line("ko", line) == line and tr_line("en", line) == line


def test_the_framework_line_without_a_name():
    from sbmig.analyze.framework import framework_followup
    assert framework_followup(_use("upgrade", name="")).startswith("사내 프레임워크 프로젝트입니다(")


# ---------------------------------------------------------------- the planned line, replaced once the outcome is known
@pytest.mark.parametrize("fix_loop", [True, False], ids=["loop-on", "loop-off"])
def test_the_planned_line_is_recognised_exactly(fix_loop):
    from sbmig.analyze.framework import framework_followup, is_planned_upgrade_line
    planned = framework_followup(_use("upgrade", fix_loop))
    assert is_planned_upgrade_line(planned)
    assert is_planned_upgrade_line(framework_followup(_use("upgrade", fix_loop, name="")))
    for other in (framework_followup(_use("")), framework_followup(_use("", fix_loop=True)), planned + " ",
                  planned.replace("둡니다", "두었습니다"), "x " + planned.split(". ", 1)[1], "", no_fix_loop_followup(2)):
        assert not is_planned_upgrade_line(other), other


@pytest.mark.parametrize("fix_loop", [True, False], ids=["loop-on", "loop-off"])
@pytest.mark.parametrize("applied", [True, False], ids=["applied", "not-applied"])
def test_the_outcome_lines_speak_of_the_past(applied, fix_loop):
    from sbmig.analyze.framework import framework_followup, is_planned_upgrade_line, upgrade_outcome_line
    use = _use("upgrade", fix_loop)
    line = upgrade_outcome_line(use, applied)
    head = f"Example 프레임워크 프로젝트입니다({FW_KEY} 2.0.0, pom.xml에 직접 선언). "
    assert line.startswith(head) and line != framework_followup(use) and not is_planned_upgrade_line(line)
    if applied:
        assert "바꿨습니다" in line and "올리지 않았습니다" not in line and "업로드한 그대로" not in line
    else:
        assert "프레임워크는 올리지 않았습니다" in line and "업로드한 그대로입니다" in line and "바꿨습니다" not in line
        assert "Jakarta" not in line                      # the run may have stopped before the recipes
    assert line.endswith("빌드 오류는 자동으로 고치도록 했습니다." if fix_loop else "빌드 오류는 자동으로 고치지 않았습니다.")
    assert "upgrade.fix_loop" not in line and "다른 항목" not in line          # no setting name, no vague pointer
    if not applied:
        assert "올리지 않은 이유는 아래 항목에 있습니다." in line
    for future in ("둡니다", "고칩니다", "하지 않습니다", "진행하는"):
        assert future not in line, future
    for bad in ("실패", "미완료", "올린 그대로", "framework.fix_loop"):
        assert bad not in line, bad
    assert not _wording_problems(line), _wording_problems(line)
    assert tr_line("ko", line) == line


def test_settle_replaces_only_the_planned_line():
    from sbmig.analyze.framework import framework_followup, settle_upgrade_line, upgrade_outcome_line
    use = _use("upgrade", True)
    lines = ["first", framework_followup(use), "last"]
    assert settle_upgrade_line(lines, use, True) == ["first", upgrade_outcome_line(use, True), "last"]
    assert settle_upgrade_line(lines, use, False) == ["first", upgrade_outcome_line(use, False), "last"]
    plain = _use("")
    assert settle_upgrade_line([framework_followup(plain)], plain, True) == [framework_followup(plain)]
    assert upgrade_outcome_line(FrameworkUse(way="upgrade", scope="jdk-jakarta"), True) == ""


# ---------------------------------------------------------------- what the caller knows (built, reason)
def test_the_outcome_line_follows_what_the_run_reached():
    from sbmig.analyze.framework import (UPGRADE_APPLIED_BODY, UPGRADE_NOT_APPLIED_BODY, UPGRADE_NOT_RAISED_BODY,
                                         is_planned_upgrade_line, upgrade_outcome_line)
    use = _use("upgrade", True)
    head = f"Example 프레임워크 프로젝트입니다({FW_KEY} 2.0.0, pom.xml에 직접 선언)."
    loop = "빌드 오류는 자동으로 고치도록 했습니다."
    # the defaults are the text callers got before
    assert upgrade_outcome_line(use, True) == f"{head} {UPGRADE_APPLIED_BODY} {loop}"
    assert upgrade_outcome_line(use, False) == f"{head} {UPGRADE_NOT_APPLIED_BODY} {loop}"
    # no build: no fix-loop clause
    assert upgrade_outcome_line(use, True, built=False) == f"{head} {UPGRADE_APPLIED_BODY}"
    # no reason written anywhere: no pointer to one
    assert upgrade_outcome_line(use, False, reason=False) == f"{head} {UPGRADE_NOT_RAISED_BODY} {loop}"
    plain = upgrade_outcome_line(use, False, built=False, reason=False)
    assert plain == f"{head} {UPGRADE_NOT_RAISED_BODY}"
    assert "이번 실행에서는 프레임워크를 올리지 않았습니다" in plain
    for line in (plain, upgrade_outcome_line(use, True, built=False)):
        assert "아래 항목" not in line and "고치도록 했습니다" not in line and not is_planned_upgrade_line(line)
        assert not _wording_problems(line), _wording_problems(line)


def test_settle_takes_the_same_facts_and_is_idempotent():
    from sbmig.analyze.framework import framework_followup, settle_upgrade_line, upgrade_outcome_line
    use = _use("upgrade", False)
    lines = ["a", framework_followup(use)]
    once = settle_upgrade_line(lines, use, False, built=False, reason=False)
    assert once == ["a", upgrade_outcome_line(use, False, built=False, reason=False)]
    assert settle_upgrade_line(once, use, True) == once            # a settled line is never settled again


def test_fix_loop_key_is_the_one_answer():
    from sbmig.analyze.framework import fix_loop_key
    from sbmig.loop.orchestrator import Orchestrator
    assert fix_loop_key(_use("upgrade")) == "upgrade.fix_loop"
    assert fix_loop_key(_use("")) == "framework.fix_loop" and fix_loop_key(None) == "framework.fix_loop"
    for way in ("", "upgrade"):
        stub = SimpleNamespace(profile=SimpleNamespace(framework=_use(way)))
        assert Orchestrator._fix_loop_key(stub) == fix_loop_key(_use(way))


def test_the_renderer_rewrite_finds_nothing_in_the_new_sentences():
    """`markdown._settled_words` rewrites stored reports written with the old sentences; on the new ones it is a no-op."""
    from sbmig.analyze.framework import upgrade_outcome_line
    from sbmig.report.markdown import _settled_words
    for fix_loop in (True, False):
        use = _use("upgrade", fix_loop)
        for applied in (True, False):
            for built in (True, False):
                for reason in (True, False):
                    line = upgrade_outcome_line(use, applied, built=built, reason=reason)
                    assert _settled_words(line, built) == line


def test_a_stored_report_with_the_old_sentences_still_reads_well():
    from sbmig.report.markdown import _settled_words
    head = f"Example 프레임워크 프로젝트입니다({FW_KEY} 2.0.0, pom.xml에 직접 선언). "
    old = (head + "프레임워크 업그레이드 방식으로 신청한 실행이지만 프레임워크는 올리지 않았습니다. 그 이유는 다른 항목에 있습니다. "
           "프레임워크 버전과 부모 pom은 업로드한 그대로입니다. 구조 정리, 사내 부모 pom 적용, 구조 검토는 하지 않았습니다. "
           "빌드 오류 자동 수정은 설정(upgrade.fix_loop)에 따라 켜 두었습니다.")
    built = _settled_words(old, True)
    assert "다른 항목" not in built and built.endswith("빌드 오류는 자동으로 고치도록 했습니다.")
    unbuilt = _settled_words(old, False)
    assert unbuilt.endswith("구조 검토는 하지 않았습니다.") and "  " not in unbuilt
    for line in (built, unbuilt):
        assert not _wording_problems(line), _wording_problems(line)


def test_settle_leaves_the_reduced_line_of_a_run_reset_at_the_step():
    """After `Orchestrator._upgrade_back_to_reduced` the profile is `way=""` and the hand-over holds the reduced line;
    settling changes nothing (the skip line of the engine gives the reason)."""
    from sbmig.analyze.framework import framework_followup, settle_upgrade_line
    back = _use("", fix_loop=False)
    lines = [framework_followup(back), "framework upgrade skipped: …"]
    for applied in (True, False):
        assert settle_upgrade_line(lines, back, applied, built=True, reason=True) == lines
    assert lines[0].endswith(OLD_FW_TAIL)


# ---------------------------------------------------------------- the applied line follows the kind and the version
@pytest.mark.parametrize("built", [True, False], ids=["built", "not-built"])
@pytest.mark.parametrize("kind, raised", [("application", True), ("application", False), ("versions", True),
                                          ("versions", False)])
def test_the_applied_line_follows_kind_and_raised(kind, raised, built):
    from sbmig.analyze.framework import UPGRADE_APPLIED_BODY, upgrade_outcome_line
    use = _use("upgrade", True)
    line = upgrade_outcome_line(use, True, built=built, kind=kind, raised=raised)
    assert ("Spring Boot 애플리케이션으로 바꿨습니다" in line) == (kind == "application")
    assert ("프로젝트 구조는 바꾸지 않았습니다" in line) == (kind == "versions")
    assert ("버전으로 올리고" in line) == raised
    assert ("이미" in line and "버전을 바꾸지 않았습니다" in line) == (not raised)
    assert line.endswith("빌드 오류는 자동으로 고치도록 했습니다.") == built
    assert "구조 정리, 사내 부모 pom 적용, 구조 검토는 하지 않았습니다." in line
    assert not _wording_problems(line), _wording_problems(line)
    if (kind, raised) == ("application", True):
        assert UPGRADE_APPLIED_BODY in line and line == upgrade_outcome_line(use, True, built=built)   # the default


@pytest.mark.parametrize("built", [True, False], ids=["built", "not-built"])
@pytest.mark.parametrize("raised", [True, False], ids=["raised", "kept"])
def test_the_web_module_form_when_not_the_whole_project_became_an_application(raised, built):
    from sbmig.analyze.framework import UPGRADE_WEB_MODULE_BODIES, upgrade_outcome_line
    use = _use("upgrade", True)
    line = upgrade_outcome_line(use, True, built=built, kind="application", raised=raised, whole=False)
    assert UPGRADE_WEB_MODULE_BODIES[raised] in line
    assert "프로젝트의 웹 모듈을 Spring Boot 애플리케이션으로 바꿨습니다" in line and "프로젝트를 Spring Boot" not in line
    assert ("버전으로 올리고" in line) == raised and ("이미 Spring Boot를 지원하는 버전이라" in line) == (not raised)
    assert line.endswith("빌드 오류는 자동으로 고치도록 했습니다.") == built
    assert not _wording_problems(line), _wording_problems(line)
    # whole=True (the default) and kind "versions" are not affected
    assert upgrade_outcome_line(use, True, built=built, raised=raised) == \
        upgrade_outcome_line(use, True, built=built, raised=raised, whole=True)
    assert upgrade_outcome_line(use, True, built=built, kind="versions", raised=raised, whole=False) == \
        upgrade_outcome_line(use, True, built=built, kind="versions", raised=raised)



def test_the_no_fix_loop_line_without_a_conversion():
    assert no_fix_loop_followup(3, converted=True) == OLD_FOLLOWUP_ERRORS      # a run whose recipes ran: unchanged
    assert no_fix_loop_followup(0, converted=True) == OLD_FOLLOWUP_LOG
    a, b, c = UNCONVERTED_LINES
    assert a == ("framework project: build errors are not fixed automatically (framework.fix_loop: false) — 4 "
                 "error(s) remain in the build; no conversion was applied in this run; see the error list")
    assert b == ("framework project: build errors are not fixed automatically (framework.fix_loop: false) — the "
                 "build failed; no conversion was applied in this run; see the build log")
    assert "(upgrade.fix_loop: false)" in c
    for line in UNCONVERTED_LINES:
        assert "after the" not in line and "conversion;" not in line.split("no conversion")[0]
        ko = tr_line("ko", line)
        # the report's word for the recipes is 자동 변환, and the section it points at has no 「변환 뒤」
        assert ko != line and "변환 뒤" not in ko and "이번 실행에서는 자동 변환이 실행되지 않았" in ko
        assert not _wording_problems(ko), _wording_problems(ko)


def test_the_orchestrator_passes_whether_the_recipes_ran():
    from sbmig.core.models import Phase, PhaseResult, RewriteResult
    from sbmig.loop.orchestrator import Orchestrator
    for results, want in (([], False), ([RewriteResult(ok=False, recipes=[])], False), ([RewriteResult(ok=True, recipes=[])], True)):
        use = FrameworkUse(scope="jdk-jakarta")
        stub = SimpleNamespace(profile=SimpleNamespace(framework=use), no_fix_loop=True,
                               _verify_results=[SimpleNamespace(ok=False)])
        stub._fix_loop_key = lambda: Orchestrator._fix_loop_key(stub)
        stub._first_lines_end = lambda report: 0
        report = SimpleNamespace(unresolved=[object()], manual_followups=[], upgrade=None,
                                 phases=[PhaseResult(phase=Phase.TRANSFORM, ok=True, rewrite_results=results)])
        Orchestrator._no_fix_loop_followup(stub, report)
        assert report.manual_followups == [no_fix_loop_followup(1, converted=want)]
