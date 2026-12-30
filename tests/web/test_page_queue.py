"""v2.1z-ae (2026-11-10): up to N build Jobs at a time, the rest wait — the page (`sbmig/web/static/agent.html`) tells a waiting
person that they wait, how many are ahead and that the run starts by itself, from `parallel` / `queue` in the status answers; a
notice on the upload card says when every slot is taken. Static checks on the page source (the browser behaviour was checked
with a headless Chromium when the page changed); `tests/web/test_app.py` already pins the offline rule for `src="http` /
`href="http` / `@import` / web fonts."""
from __future__ import annotations

import re
from pathlib import Path


PAGE = (Path(__file__).resolve().parents[2] / "sbmig" / "web" / "static" / "agent.html").read_text(encoding="utf-8")


def test_page_reads_parallel_and_queue() -> None:
    for token in (".parallel", ".queue", ".position", ".ahead", ".slots", ".running", ".waiting"):
        assert token in PAGE, token
    # the upload card notice: a polite live region, driven by /api/runs (polled) and status events
    assert re.search(r'<p\b[^>]*\bid="busynote"[^>]*\brole="status"', PAGE) or re.search(r'<p\b[^>]*\brole="status"[^>]*\bid="busynote"', PAGE)
    assert "setParallel(d.parallel)" in PAGE and "setParallel(st.parallel)" in PAGE


def test_waiting_texts() -> None:
    for text in ("대기 중 — 다음 차례입니다", "대기 중 — 앞에 ${q.ahead}건이 기다립니다", "대기 ${q.position}번",
                 "지금 올리면 대기 ${p.waiting + 1}번째로 기다렸다가 자동으로 시작합니다.",
                 "자리가 나면 자동으로 시작합니다.", "차례가 오면 자동으로 시작합니다."):
        assert text in PAGE, text
    # older servers (no parallel / queue): a sentence without a number
    assert "대기 중 — 앞의 실행이 끝나면 시작합니다" in PAGE and "앞의 실행이 끝나면 자동으로 시작합니다." in PAGE


def test_one_at_a_time_wording_gone() -> None:
    for old in ("지식 베이스를 함께 쓰기 때문", "다음 이관은 기다립니다", "끝난 것을 확인한 뒤 다음 이관을 시작합니다"):
        assert old not in PAGE, old


def test_no_external_url_in_css_or_single_quoted_attributes() -> None:
    assert not re.search(r"""url\(\s*['"]?\s*(?:https?:)?//""", PAGE)
    assert not re.search(r"""\b(?:src|href)\s*=\s*'(?:https?:)?//""", PAGE)


def _script() -> str:
    return PAGE.split("<script>", 1)[1].split("</script>", 1)[0]


def test_reconnects_after_server_restart() -> None:
    """An `end` with a `reason` (web-pod restart) or a dropped connection on an unfinished run re-attaches to the same run with
    backoff instead of freezing the card; a run the server no longer knows (404 a few times) stops the retries."""
    js = _script()
    assert "if (d && d.reason) { run.restarting = true; dropped(run, '서버가 다시 시작되는 중입니다.'); return; }" in js
    assert "on('error', (d) => { if (!d) dropped(run, '서버와 연결이 끊겼습니다.'); });" in js
    assert re.search(r"RETRY_MIN_MS\s*=\s*2000", js) and re.search(r"RETRY_MAX_MS\s*=\s*30000", js) and "RETRY_GONE" in js
    assert "Math.min(run.delay * 2, RETRY_MAX_MS)" in js
    assert "r.status === 404" in js and "run.gone = 0; follow(run, st); return;" in js
    assert "if (cur) leave(cur);" in js and "clearTimeout(run.retry);" in js        # picking another run stops the retry
    # a finished run is never re-attached after its stream ends
    dropped = js.split("function dropped(run, why) {", 1)[1].split("\n  }\n", 1)[0]
    assert dropped.index("run.st.state === 'finished'") < dropped.index("retryLater(run, why);")
    for text in ("자동으로 다시 연결합니다.", "서버에서 이 실행을 찾지 못했습니다. 왼쪽 목록에서 확인해 주세요."):
        assert text in js, text


def test_stop_is_bound_to_its_run_and_reads_stopped() -> None:
    js = _script()
    block = js.split("$('stop').addEventListener('click'", 1)[1].split("\n  });\n", 1)[0]
    assert "const run = cur;" in block and "encodeURIComponent(run.id)}/stop`" in block and "paintRun(run)" in block
    assert "if (run !== cur) return;" in js.split("function paintRun(run) {", 1)[1][:60]
    assert "d.stopped === false" in block and "이미 끝난 실행입니다. 중단할 것이 없습니다." in block


def test_run_list_answers_in_order_and_coalesced() -> None:
    js = _script()
    assert "RUNS_COALESCE_MS = 300" in js
    assert "const seq = ++runsSeq," in js and "if (seq !== runsSeq) return;" in js
