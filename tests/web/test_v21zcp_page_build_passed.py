"""v2.1z-cp, the page: a run whose final builds passed and that is not a success because of `hollow-reactor` or
`restructure-failed` (the status carries `build_passed: true` and `build_veto`) is not worded or marked as a failed
build: the title says the build passed and why the run is still not a success, the list line says the same in short,
the reason box at the top of the result card shows the report's hand-over line, the build step of the rail is never a
red cross. Every other run (no `build_passed`, a failed build, a stop, an abort, a framework run whose conversion is
done) reads exactly as before. The page's helpers run under node with status objects of the shape the server sends
(tests/web/test_v21zcp_build_passed_status.py drives the engine for those)."""
from __future__ import annotations

import json

from .test_agent_page import PURE
from .test_v21zck_page_fw_done import (
    OLD,
    SCRIPT,
    TITLE,
    VERIFY_FAIL,
    _describe_js,
    _function,
    _node,
    _rail_js,
    needs_node,
)

HOLLOW_TITLE = "빌드는 통과했지만 소스가 이관되지 않았습니다"
RS_TITLE = "빌드는 통과했지만 재구성에 실패했습니다"
HOLLOW_LINE = ("the Maven reactor compiles no sources: 1 java lie outside its modules (DEV: java 1) and were NOT migrated "
               "— the as-is build only packaged files produced elsewhere; move those sources into the modules' own "
               "folders (or link them in the module poms) and run again")
HOLLOW_KO = "Maven reactor가 컴파일하는 소스가 없습니다. 소스를 먼저 모듈로 옮겨야 합니다."
BASE = {"state": "finished", "flow": "full", "success": False, "exit_code": 2}
HOLLOW = {**BASE, "build_passed": True,
          "build_veto": {"flag": "hollow-reactor", "reason": HOLLOW_LINE, "reason_ko": HOLLOW_KO}}
RS = {**BASE, "build_passed": True, "build_veto": {"flag": "restructure-failed", "reason": "restructure step x failed"}}


@needs_node
def test_describe_words_a_passed_build_as_passed(tmp_path):
    cases = [
        HOLLOW, RS, {**HOLLOW, "open": 2}, {**HOLLOW, "exit_code": 0}, {**HOLLOW, "exit_code": None},
        # exactly as before
        {**BASE, "open": 3},                                                  # an old folder: no key
        {**BASE, "open": 3, "build_passed": False},                           # an ordinary failed build
        {**HOLLOW, "open": 3, "build_passed": False},                         # the flag without a passed build
        {**HOLLOW, "open": 3, "build_passed": "true"},
        {**HOLLOW, "open": 3, "build_veto": {"flag": "javax-api-on-classpath"}},   # a flag the page does not know
        {**HOLLOW, "open": 3, "build_veto": "hollow-reactor"},
        {**HOLLOW, "open": 3, "exit_code": 137},                              # a pod killed after the report
        {**HOLLOW, "exit_code": 3},                                           # aborted
        {**HOLLOW, "user_stop": True},                                        # stopped
        {**BASE, "exit_code": 3, "abort_reason": "Maven 변환 후 신청 부탁드립니다."},
        {**BASE, "conversion_complete": True, "open": 3, "build_passed": False},   # a framework run, converted
        {**BASE, "success": True, "exit_code": 0, "build_passed": True},
        {**HOLLOW, "state": "running"},
        # a conversion-only run whose conversion failed while its build passed (the reports' first name)
        {**BASE, "build_passed": True, "build_veto": {"flag": "rewrite-failed", "reason": "x"}},
    ]
    js = _describe_js() + f"\nprocess.stdout.write(JSON.stringify({json.dumps(cases)}.map(describe)));\n"
    out = _node(js, tmp_path)
    assert out[0] == {"cls": "warn", "text": HOLLOW_TITLE, "short": "소스 미이관 (빌드 통과)"}
    assert out[1] == {"cls": "warn", "text": RS_TITLE, "short": "재구성 실패 (빌드 통과)"}
    assert out[2] == {"cls": "warn", "text": f"{HOLLOW_TITLE}. 남은 오류 2건", "short": "소스 미이관 (빌드 통과)"}
    assert out[3] == out[4] == out[0]
    for i in range(5, 12):
        assert out[i] == OLD, i
    assert out[12] == {"cls": "bad", "text": "실행이 중간에 끊겼습니다", "short": "끊김"}
    assert out[13] == {"cls": "warn", "text": "중단되었습니다", "short": "중단"}
    assert out[14] == {"cls": "warn", "text": "처리할 수 없습니다", "short": "처리 불가"}
    assert out[15] == {"cls": "ok", "text": f"{TITLE}. 남은 오류 3건", "short": "완료"}
    assert out[16] == {"cls": "ok", "text": "빌드에 성공했습니다", "short": "완료"}
    assert out[17]["short"] == "진행 중"
    assert out[18] == {"cls": "warn", "text": "빌드는 통과했지만 자동 변환에 실패했습니다", "short": "변환 실패 (빌드 통과)"}
    # no word of a failed build in the new titles
    for d in out[:5]:
        assert "가지 못했습니다" not in d["text"] and "실패로" not in d["text"]


@needs_node
def test_the_reason_is_the_hand_over_line(tmp_path):
    cases = [HOLLOW, {**HOLLOW, "build_veto": {"flag": "hollow-reactor", "reason": HOLLOW_LINE}},
             {**HOLLOW, "build_veto": {"flag": "hollow-reactor"}}, {**BASE, "open": 3}]
    js = _describe_js() + f"\nprocess.stdout.write(JSON.stringify({json.dumps(cases)}.map(vetoOf)));\n"
    out = _node(js, tmp_path)
    assert out[0]["why"] == HOLLOW_KO                  # the Korean of the line first
    assert out[1]["why"] == HOLLOW_LINE                # else the line as the report wrote it
    assert out[2]["why"] == ""                         # no line: no reason box, the title still says it
    assert out[3] is None


@needs_node
def test_result_card_shows_the_reason(tmp_path):
    cases = [HOLLOW, {**HOLLOW, "exit_code": 3, "abort_reason": "x", "abort_reason_ko": "멈춘 이유"}, {**BASE, "open": 3}]
    js = PURE + f"\nprocess.stdout.write(JSON.stringify({json.dumps(cases)}.map((st) => resultOf(st, null)).map((r) => [r.cls, r.why])));\n"
    # the abort lines are untouched; the reason of a passed build takes the same place, in the caution tone
    assert _node(js, tmp_path) == [["warn", HOLLOW_KO], ["warn", "멈춘 이유"], ["warn", ""]]


@needs_node
def test_the_build_step_of_a_passed_build_is_not_a_red_cross(tmp_path):
    body = f"""
    const HOLLOW = {json.dumps(HOLLOW)}, FAIL = {json.dumps(VERIFY_FAIL)};
    // the verify phase ended ok (as in a real hollow reactor): the finished status leaves the step alone
    reset(); step('verify').state = 'done'; journal({{event: 'phase_end', phase: 'verify', ok: true}}); finished(HOLLOW); out.push(snap());
    // a verify phase_end that said failed, with a passed final build: the step is done, not a red cross
    reset(); journal(FAIL); finished(HOLLOW); out.push(snap());
    // opened from the list: the status first, the journal after it
    reset(); finished(HOLLOW); journal(FAIL); out.push(snap());
    // an ordinary failed build and an old folder
    reset(); journal(FAIL); finished({{state: 'finished', success: false, exit_code: 2, build_passed: false}}); out.push(snap());
    reset(); journal(FAIL); finished({{state: 'finished', success: false, exit_code: 2}}); out.push(snap());
    // a framework run whose conversion is done keeps its caution mark
    reset(true); journal(FAIL); finished({{state: 'finished', success: false, exit_code: 2, conversion_complete: true, build_passed: false}}); out.push(snap());
    """
    assert _node(_rail_js(body), tmp_path) == ["done", "done", "done", "failed", "failed", "warn"]


def test_list_line_and_title_use_the_same_describe():
    # the list words each row with headline(run).short, the card with headline(st).text; both come from describe()
    assert "const d = describe(st), tail" in _function("headline")
    assert "[headline(run).short, remShort(run)]" in SCRIPT and "let d = headline(st);" in _function("resultOf")
