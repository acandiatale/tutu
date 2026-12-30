"""The owner (2026-11-19): "중단 요청은 프로젝트에 표시 할 때 주황색으로 바꿔줘 … 너무 빨가니까 문제 투성이 에이전트 같아" and
"지난 실행은 3일치만 보여주도록", "최근 3일내에 등록한 프로젝트만 보입니다. 라고 문구도 하나 넣어주고!".
A run a person stopped is shown in the caution colour (`warn`) everywhere; real failures and the engine's own aborts
stay red. 「지난 실행」 asks the server for the last RUNS_DAYS days, says so in a standing line, and offers the full list.
Static checks on the page source (the behaviour was looked at in a browser with hand-built runs)."""
from __future__ import annotations

import re
from pathlib import Path

import sbmig.web
from sbmig.core.workspace import STOP_REQUEST_REASON

PAGE = (Path(__file__).resolve().parents[2] / "sbmig" / "web" / "static" / "agent.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]


def _fn(name: str) -> str:
    return SCRIPT.split(f"function {name}", 1)[1].split("\n  }\n", 1)[0]


# ---- 1. a stop a person asked for is orange, not red

def test_title_and_list_line_of_a_user_stop_are_warn() -> None:
    describe = _fn("describe(st)")
    assert "if (userStop(st)) return { cls: 'warn', text: '중단되었습니다', short: '중단' };" in describe
    assert "cls: 'bad', text: '중단되었습니다'" not in SCRIPT
    # the server's flag first, an older server's fields as before
    user_stop = _fn("userStop(st)")
    assert "st.user_stop === true" in user_stop and "st.stop_requested && st.exit_code === 3" in user_stop
    # the old red 「진행하지 못했습니다 / 진행 못 함」 is gone (see test_refusal_* below)
    assert "진행 못 함" not in SCRIPT and "'진행하지 못했습니다'" not in SCRIPT
    # the mark of a list row follows the describe() class
    assert "const cls = headline(run).cls;" in _fn("markOf(run)") and "if (cls === 'warn') return 'part';" in _fn("markOf(run)")


def test_stop_reason_matches_the_engine_constant() -> None:
    m = re.search(r"function isStopReason\(r\) \{ return /(.+?)/\.test", SCRIPT)
    assert m
    js = m.group(1).replace("\\(", "(").replace("\\)", ")").replace("\\.", ".")
    assert STOP_REQUEST_REASON.startswith(js.lstrip("^"))
    assert not re.match(m.group(1), "Maven 변환 후 신청 부탁드립니다.")


# ---- 2. 「지난 실행」: the last three days

def test_recent_list_asks_the_server_for_the_constant() -> None:
    assert "RUNS_DAYS = 3," in SCRIPT and "runsAll = false," in SCRIPT
    fetch_runs = _fn("fetchRuns()")
    assert "days: String(runsAll ? 0 : RUNS_DAYS)" in fetch_runs
    assert "if (cur) q.set('keep', cur.id);" in fetch_runs
    assert "fetch('/api/runs?' + q.toString())" in fetch_runs


def test_recent_list_says_what_is_shown() -> None:
    draw = _fn("drawRuns(runs, hidden, refused)")
    # empty: never "nothing was ever run" while older runs exist
    assert "!runsAll && hidden ? '이 기간에 등록한 프로젝트가 없습니다.' : '아직 등록한 프로젝트가 없습니다.'" in draw
    # the control at the end, only when older runs exist (or to fold the full list back)
    assert "if (!refused && (runsAll || hidden)) {" in draw
    assert "runsAll ? `최근 ${RUNS_DAYS}일만 보기` : `이전 실행 보기 (${hidden}건)`" in draw
    assert "() => { runsAll = !runsAll; fetchRuns(); }" in draw


def test_page_comments_stay_plain() -> None:
    for ln in PAGE.splitlines():
        if ("중단" in ln or "지난 실행" in ln or "RUNS_DAYS" in ln) and ("//" in ln or "/*" in ln or "<!--" in ln):
            comment = ln.split("//", 1)[-1] if "//" in ln else ln
            assert "→" not in comment and "v2." not in comment, ln


# ---- 3. a run the engine could not take on (owner: "'진행 못 함' 을 처리 불가 로 바꾸자 … 색은 주황색으로 하자!")

def test_refusal_title_and_list_word_are_one_warn_state() -> None:
    describe = _fn("describe(st)")
    assert ("if (st.exit_code === 3 && abortText(st)) return engineRefusal(st)\n"
            "        ? { cls: 'warn', text: '처리할 수 없습니다', short: '처리 불가' }\n"
            "        : { cls: 'bad', text: '실행 중 오류가 났습니다', short: '실행 오류' };") in describe
    refusal = _fn("engineRefusal(st)")
    # an engine abort reason that is not an internal error; a web / pod side error (no abort_reason) stays red
    assert "!!st.abort_reason" in refusal and "!isInternalReason(st.abort_reason)" in refusal
    internal = SCRIPT.split("function isInternalReason(r) {", 1)[1].split("}\n", 1)[0]
    assert "internal error|missing component" in internal and "(Error|Exception)" in internal


def test_admin_page_uses_the_same_word() -> None:
    admin = (Path(sbmig.web.__file__).parent / "static" / "admin.html").read_text(encoding="utf-8")
    assert "진행 못 함" not in admin
    assert "aborted: ['warn', '처리 불가'], rejected: ['warn', '처리 불가']" in admin
    assert "stopped: ['warn', '중단']" in admin and "interrupted: ['bad', '중단']" in admin
