"""v2.1z-ei, the main page (`sbmig/web/static/index.html`): with the registry of registrants on, each signed-on person
sees only the runs they registered. The page says whose runs the list shows (`person` in the list answer), shows the
server's Korean sentence when the registry cannot be reached (503 `registry_unavailable`) or the person is unknown
(403 `no_person`) where the person looks, and a run address that is not the person's (404 `{"error": "unknown run"}`,
the guard's one answer) is said once in Korean and closed. Without the new keys everything stays as it was.

The page's own functions are cut out of the file and run under node against a small stand-in of the DOM; the
stand-in records every `innerHTML` write, so a person id never reaching HTML is checked, not assumed."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import sbmig.web

PAGE = (Path(sbmig.web.__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
STYLE = PAGE.split("<style>", 1)[1].split("</style>", 1)[0]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

HOSTILE = "<img src=x onerror=alert(1)>"
LONG = "p" * 128
NO_PERSON_KO = "로그인한 사용자를 확인하지 못했습니다. 관리자에게 문의해 주시기 바랍니다."
DOWN_KO = "등록자 정보를 확인하지 못했습니다. 잠시 뒤에 다시 시도해 주시기 바랍니다."
NOT_YOURS_KO = "열 수 없는 실행입니다. 없는 실행이거나 다른 사람이 등록한 실행입니다. 지난 실행 목록에서 골라 주세요."


def _function(name: str) -> str:
    one = re.search(r"\n(  function " + re.escape(name) + r"\([^\n]*\{[^\n]*\})\n", SCRIPT)
    if one and one.group(1).count("{") == one.group(1).count("}"):
        return "\n" + one.group(1) + "\n"
    m = re.search(r"\n  (?:async )?function " + re.escape(name) + r"\(.*?\n  }\n", SCRIPT, re.DOTALL)
    assert m, name
    return m.group(0)


def _const(name: str) -> str:
    m = re.search(r"\n  const " + name + r" = '[^'\n]*';\n", SCRIPT)
    assert m, name
    return m.group(0)


# ---------------------------------------------------------------- markup and static rules
def test_markup_places_the_lines_where_the_person_looks() -> None:
    summary = PAGE.split('<details class="card history" id="history">', 1)[1].split("</summary>", 1)[0]
    assert '<span class="person" id="runperson"></span>' in summary
    assert '<span class="runnote" id="runnote" role="status"></span>' in summary
    # the upload refusal sits right under the start button
    actions = PAGE.split('<span class="startwrap" id="startwrap">', 1)[1]
    assert actions.index('<p class="upnote" id="upnote" role="alert"></p>') < actions.index("<!-- 고급 설정")


def test_person_line_is_cut_by_css_and_empty_lines_take_no_room() -> None:
    rule = STYLE.split("details.history summary .person {", 1)[1].split("}", 1)[0]
    for decl in ("overflow: hidden", "text-overflow: ellipsis", "white-space: nowrap", "min-width: 0", "flex-basis: 100%"):
        assert decl in rule, decl
    assert "details.history summary .person:empty, details.history summary .runnote:empty { display: none; }" in STYLE
    assert ".upnote:empty { display: none; }" in STYLE
    rn = STYLE.split("details.history summary .runnote {", 1)[1].split("}", 1)[0]
    assert "overflow-wrap: anywhere" in rn


def test_server_text_only_through_text_nodes() -> None:
    for fn in ("setRunPerson", "runsRefused", "closeNotYours", "firstLook", "scheduleRetry"):
        assert "innerHTML" not in _function(fn), fn
    for name in ("runperson", "runnote", "upnote"):
        assert f"$('{name}').innerHTML" not in SCRIPT and f"insertAdjacentHTML" not in _function("setRunPerson")
    # the person is read in one place only
    assert SCRIPT.count("d.person") == 1 and "setRunPerson(d.person);" in SCRIPT


def test_korean_wording_is_the_contract_one() -> None:
    assert "`${person} 님이 등록한 프로젝트만 보입니다.`" in SCRIPT
    assert f"const NO_PERSON_KO = '{NO_PERSON_KO}';" in SCRIPT
    assert f"const REGISTRY_DOWN_KO = '{DOWN_KO}';" in SCRIPT
    # no particle that depends on the last sound right after the id
    assert not re.search(r"\$\{person\}(?:이\(가\)|은\(는\)|을\(를\)|이|가|은|는|을|를)", SCRIPT)


def test_upload_refusal_is_checked_before_the_old_handling() -> None:
    handler = SCRIPT.split("$('start').addEventListener('click', async () => {", 1)[1].split("\n  });\n", 1)[0]
    i = handler.index("const refused = refusalKo(r, d);")
    assert i < handler.index("if (authProblem(r, d)) return;") < handler.index("attach(d.run_id")
    assert "if (refused) { setText('upnote', refused); return; }" in handler
    assert handler.index("setText('upnote', '');") < handler.index("await fetch('/api/runs?'")


# ---------------------------------------------------------------- the list, run under node
LIST_HARNESS = r"""
const els = {}, htmlWrites = [], toasts = [];
function mk(id) {
  return { id, textContent: '', attrs: {}, children: [], open: false, hidden: false,
           set innerHTML(v) { htmlWrites.push(String(v)); this.children = []; this._html = String(v); },
           get innerHTML() { return this._html || ''; },
           set title(v) { this.attrs.title = String(v); }, get title() { return this.attrs.title || ''; },
           removeAttribute(k) { delete this.attrs[k]; }, setAttribute(k, v) { this.attrs[k] = String(v); },
           replaceChildren() { this.children = []; this._html = ''; }, appendChild(c) { this.children.push(c); return c; } };
}
function $(id) { return els[id] || (els[id] = mk(id)); }
const document = { createElement: (t) => mk(t) };
function el(tag, cls, text) { const e = mk(tag); e.className = cls; if (text != null) e.textContent = String(text); return e; }
function setText(id, s) { const e = $(id); if (e.textContent !== s) e.textContent = s; }
function toast(msg, bad) { toasts.push(msg); }
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function authProblem(r, d) {
  if (noPerson(r, d)) { toast(NO_PERSON_KO, true); return true; }
  if (r.status !== 401 && r.status !== 403) return false;
  toast('old-auth', true); return true;
}
let parallelSeen = [];
function setParallel(p) { parallelSeen.push(p === undefined ? 'undefined' : p); }
function describe() { return { cls: 'ok', short: '완료' }; }
function remShort() { return ''; } function remShortCls() { return ''; }
const fmtWhen = () => '12/16 10:00';
function attach() {}
const FLOW_REM = 'remediation', RUNS_DAYS = 3;
let runsAll = false, current = null, runsSeq = 0;
let ANSWER = null;
async function fetch(url) { return { status: ANSWER.status, ok: ANSWER.status < 300, json: async () => ANSWER.body }; }
__CODE__
function view() {
  return { person: $('runperson').textContent, personTitle: $('runperson').attrs.title === undefined ? null : $('runperson').attrs.title,
           note: $('runnote').textContent, up: $('upnote').textContent, count: $('runcount').textContent,
           scope: $('runscope').textContent, rows: $('runs').children.map((c) => [c.className, c.textContent, c._html || '']),
           toasts: toasts.slice(), parallel: parallelSeen.slice() };
}
(async () => {
  const out = [];
  for (const a of __ANSWERS__) {
    if (a.up !== undefined) $('upnote').textContent = a.up;
    ANSWER = a; await fetchRuns(); out.push(view());
  }
  process.stdout.write(JSON.stringify({ out, html: htmlWrites }));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def _run_list(tmp_path: Path, answers: list[dict]) -> dict:
    code = "".join([_const("NO_PERSON_KO"), _const("REGISTRY_DOWN_KO"), _function("noPerson"), _function("registryDown"),
                    _function("refusalKo"), _function("setRunPerson"), _function("runsRefused"), _function("fetchRuns")])
    js = LIST_HARNESS.replace("__CODE__", code).replace("__ANSWERS__", json.dumps(answers))
    f = tmp_path / "list.js"
    f.write_text(js, encoding="utf-8")
    p = subprocess.run([NODE, str(f)], capture_output=True, text=True, timeout=60, encoding="utf-8", check=False)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


RUN = {"run_id": "20261216-100000-abcd", "state": "finished", "flow": "full", "project": "demo", "upload": "demo.zip",
       "started": 1765846800}


@needs_node
def test_without_the_new_keys_the_list_is_as_today(tmp_path):
    res = _run_list(tmp_path, [{"status": 200, "body": {"runs": [RUN], "hidden": 0, "parallel": None}},
                               {"status": 200, "body": {"runs": [], "hidden": 2}}])
    one, empty = res["out"]
    for v in (one, empty):
        assert v["person"] == "" and v["personTitle"] is None and v["note"] == "" and v["up"] == ""
        assert v["toasts"] == []
    assert one["count"] == "1건 · 최근 3일" and one["scope"] == "최근 3일 내에 등록한 프로젝트만 보입니다."
    assert len(one["rows"]) == 1 and "demo" in one["rows"][0][2]
    assert empty["rows"] == [["empty", "이 기간에 등록한 프로젝트가 없습니다.", ""], ["more", "", ""]]


@needs_node
@pytest.mark.parametrize("person", [HOSTILE, LONG, "person-a"])
def test_the_person_line_holds_the_id_as_text(tmp_path, person):
    res = _run_list(tmp_path, [{"status": 200, "body": {"runs": [RUN], "hidden": 0, "person": person}}])
    [v] = res["out"]
    line = f"{person} 님이 등록한 프로젝트만 보입니다."
    assert v["person"] == line and v["personTitle"] == line          # the whole text in title; CSS cuts the line
    assert all(person not in h for h in res["html"])                 # never through innerHTML
    assert v["scope"] == "최근 3일 내에 등록한 프로젝트만 보입니다." and v["note"] == ""


@needs_node
def test_a_list_without_person_after_one_with_clears_the_line(tmp_path):
    res = _run_list(tmp_path, [{"status": 200, "body": {"runs": [], "hidden": 0, "person": "person-a"}},
                               {"status": 200, "body": {"runs": [], "hidden": 0}}])
    assert res["out"][1]["person"] == "" and res["out"][1]["personTitle"] is None


@needs_node
def test_registry_down_shows_the_servers_sentence_in_the_list_and_the_next_poll_clears_it(tmp_path):
    down = {"status": 503, "body": {"error": "the registry of registrants cannot be reached: try again shortly",
                                    "code": "registry_unavailable", "message_ko": "서버 문장 " + HOSTILE}}
    ok = {"status": 200, "body": {"runs": [RUN], "hidden": 0, "person": "person-a"}}
    res = _run_list(tmp_path, [ok, dict(down, up="앞의 업로드 거절"), ok])
    before, refused, after = res["out"]
    assert refused["note"] == "서버 문장 " + HOSTILE
    assert refused["rows"] == [] and refused["count"] == "" and refused["scope"] == "" and refused["person"] == ""
    assert refused["toasts"] == []                                   # quiet: no toast every 15 seconds
    assert after["note"] == "" and after["up"] == "" and len(after["rows"]) == 1
    assert after["person"] == "person-a 님이 등록한 프로젝트만 보입니다."
    assert all(HOSTILE not in h for h in res["html"])


@needs_node
def test_registry_down_without_message_ko_falls_back_to_the_contract_sentence(tmp_path):
    res = _run_list(tmp_path, [{"status": 503, "body": {"code": "registry_unavailable"}},
                               {"status": 503, "body": {"code": "registry_unavailable", "message_ko": "  "}}])
    assert [v["note"] for v in res["out"]] == [DOWN_KO, DOWN_KO]


@needs_node
def test_other_503_and_other_403_keep_todays_handling(tmp_path):
    res = _run_list(tmp_path, [{"status": 503, "body": {"error": "x"}},
                               {"status": 403, "body": {"error": "local only"}}])
    plain503, plain403 = res["out"]
    assert plain503["note"] == "" and plain503["toasts"] == []
    assert plain403["note"] == "" and plain403["toasts"] == ["old-auth"]


@needs_node
def test_no_person_shows_the_korean_sentence(tmp_path):
    res = _run_list(tmp_path, [{"status": 403, "body": {"error": "the SSO answer does not name the signed-on person",
                                                        "code": "no_person", "sso": True}}])
    [v] = res["out"]
    assert v["note"] == NO_PERSON_KO and v["rows"] == []


# ---------------------------------------------------------------- a run address that is not the person's
OPEN_HARNESS = r"""
const els = {}, toasts = [], titles = [], timers = [];
let loads = 0, replaced = [], fetched = [];
function mk(id) { return { id, textContent: '', hidden: false, disabled: false, open: false, attrs: {}, scrolled: 0,
                           scrollIntoView() { this.scrolled++; } }; }
function $(id) { return els[id] || (els[id] = mk(id)); }
function setText(id, s) { const e = $(id); if (e.textContent !== s) e.textContent = s; }
function toast(msg, bad, ms) { toasts.push([msg, bad, ms || 0]); }
function setTitle(cls, text) { titles.push([cls, text]); }
function authProblem(r, d) { if (noPerson(r, d)) { toast(NO_PERSON_KO, true); return true; } return r.status === 401 || r.status === 403; }
function hideRemediation() {} function hideCodeDiff() {} function closeReport() {}
function loadRuns() { loads++; }
function attach(id, resume) { titles.push(['attach', id + ':' + resume]); }
function clearTimeout() {}
function setTimeout(fn, ms) { timers.push(ms); return timers.length; }
const history = { replaceState(a, b, url) { replaced.push(url); } };
const location = { pathname: '/', search: '' };
let es = { close() { this.closed = true; } }, current = 'R1', lastState = '', streamSeen = false;
const RETRY_MIN_MS = 2000, RETRY_MAX_MS = 30000, RETRY_GONE = 3;
const retry = { run: null, timer: null, delay: 0, gone: 0, gen: 0 };
function cancelRetry() { retry.timer = null; retry.run = null; retry.delay = 0; retry.gone = 0; retry.gen++; }
let ANSWER = null;
async function fetch(url) { fetched.push(url); if (!ANSWER) throw new Error('offline');
                            return { status: ANSWER.status, ok: ANSWER.status < 300, json: async () => ANSWER.body }; }
__CODE__
(async () => {
  const S = __SCENARIO__;
  ANSWER = S.answer; retry.delay = S.delay || 0; streamSeen = !!S.seen;
  if (S.probe) { await probe('R1', retry.gen); } else { lost('R1', 'network'); await new Promise((r) => setImmediate(r)); await new Promise((r) => setImmediate(r)); }
  process.stdout.write(JSON.stringify({ toasts, titles, timers, loads, replaced, fetched, current,
    runcard: $('runcard').hidden, historyOpen: $('history').open, railnote: $('railnote').textContent }));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def _open(tmp_path: Path, scenario: dict) -> dict:
    code = "".join([_const("NO_PERSON_KO"), _const("REGISTRY_DOWN_KO"), _const("NOT_YOURS_KO"),
                    _function("noPerson"), _function("registryDown"), _function("notYours"),
                    _function("lost"), _function("lostNote"), _function("firstLook"), _function("closeNotYours"),
                    _function("scheduleRetry"), _function("probe")])
    js = OPEN_HARNESS.replace("__CODE__", code).replace("__SCENARIO__", json.dumps(scenario))
    f = tmp_path / "open.js"
    f.write_text(js, encoding="utf-8")
    p = subprocess.run([NODE, str(f)], capture_output=True, text=True, timeout=60, encoding="utf-8", check=False)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


UNKNOWN = {"status": 404, "body": {"error": "unknown run"}}


@needs_node
def test_a_colleagues_link_is_said_once_and_the_list_comes_back(tmp_path):
    v = _open(tmp_path, {"answer": UNKNOWN})
    assert v["toasts"] == [[NOT_YOURS_KO, True, 12000]]
    assert v["current"] is None and v["runcard"] is True and v["historyOpen"] is True
    assert v["replaced"] == ["/"] and v["loads"] == 1 and v["timers"] == []     # no retry, no backoff
    assert v["fetched"] == ["/api/runs/R1"]
    assert not any(t[1] == "서버와 연결이 끊겼습니다" for t in v["titles"])


@needs_node
def test_the_retry_probe_also_stops_on_the_one_answer(tmp_path):
    v = _open(tmp_path, {"answer": UNKNOWN, "probe": True, "delay": 4000})
    assert v["toasts"] == [[NOT_YOURS_KO, True, 12000]] and v["current"] is None and v["timers"] == []


@needs_node
def test_an_unknown_run_on_a_server_without_the_registry_keeps_todays_path(tmp_path):
    # the app's own 404 for GET /api/runs/<id> carries the status dict, not {"error": "unknown run"}
    v = _open(tmp_path, {"answer": {"status": 404, "body": {"exists": False, "state": "unknown"}}})
    assert v["toasts"] == [] and v["current"] == "R1"
    assert v["titles"] == [["warn", "서버와 연결이 끊겼습니다"]] and v["timers"] == [2000]
    assert v["railnote"] == "자동으로 다시 연결합니다 (2초 뒤)."


@needs_node
def test_a_lost_stream_that_had_a_status_keeps_todays_path_without_a_probe(tmp_path):
    v = _open(tmp_path, {"answer": UNKNOWN, "seen": True})
    assert v["fetched"] == [] and v["titles"] == [["warn", "서버와 연결이 끊겼습니다"]] and v["timers"] == [2000]


@needs_node
def test_registry_down_on_a_run_address_says_so_and_retries(tmp_path):
    v = _open(tmp_path, {"answer": {"status": 503, "body": {"code": "registry_unavailable", "message_ko": DOWN_KO}}})
    assert v["titles"] == [["warn", "실행을 열지 못했습니다"]] and v["timers"] == [2000]
    assert v["railnote"] == DOWN_KO + " 자동으로 다시 연결합니다 (2초 뒤)." and v["current"] == "R1"
    p = _open(tmp_path, {"answer": {"status": 503, "body": {"code": "registry_unavailable"}}, "probe": True, "delay": 2000})
    assert p["railnote"] == DOWN_KO + " 자동으로 다시 연결합니다 (4초 뒤)."


@needs_node
def test_no_person_on_a_run_address(tmp_path):
    v = _open(tmp_path, {"answer": {"status": 403, "body": {"code": "no_person", "sso": True}}})
    assert v["toasts"] == [[NO_PERSON_KO, True, 0]] and v["timers"] == []
    assert ["bad", "로그인한 사용자를 확인하지 못했습니다"] in v["titles"]
