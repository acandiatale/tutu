"""v2.1z-ed, the page: a stopped run says why once, in Korean.

A company run showed, under the step bar, `처리 불가: <the engine's English reason>` while the box 「사유」 below showed
the server's Korean sentence (`abort_reason_ko`) for the same reason; the requester read the English line as a second
error. The line under the step bar (`railnote`) now uses the first sentence of the Korean reason whenever the status
carries one, in every arrival order (journal event first, status first, reload, a run opened from the list of past
runs), and the engine's text only when there is no Korean sentence. The upgrade stop and the stop-request notes read
as before.

The page's own functions are cut out of the page and run under node with crafted status objects and journal events;
the wiring that the harness stands in for (setStatus -> setFwAbort -> renderFramework -> refreshAbortNote, and every
way of opening a run going through attach) is checked on the source."""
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
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

ENGINE = ("framework conversion is not available: the project has no root pom and 2 separate top poms "
          "(EXAMPLE/pom.xml, EXAMPLE/BATCH/pom.xml); set convert.package_root")
KO = ("프레임워크 전환을 할 수 없습니다. 루트 pom이 없고 서로 묶이지 않은 최상위 pom이 2개 있습니다. "
      "convert.package_root를 설정해 주세요.")
KO_FIRST = "프레임워크 전환을 할 수 없습니다."
INTERNAL = "internal error: ExampleError in example step"
STOP = "stopped by user (stop.request)"


def _function(name: str) -> str:
    one = re.search(r"\n(  function " + re.escape(name) + r"\([^\n]*\{[^\n]*\})\n", SCRIPT)
    if one and one.group(1).count("{") == one.group(1).count("}"):     # a function written on one line
        return "\n" + one.group(1) + "\n"
    m = re.search(r"\n  function " + re.escape(name) + r"\(.*?\n  }\n", SCRIPT, re.DOTALL)
    assert m, name
    return m.group(0)


def _line(prefix: str) -> str:
    m = re.search(r"\n(  " + re.escape(prefix) + r"[^\n]*?;)[^\n]*\n", SCRIPT)
    assert m, prefix
    return m.group(1)


def _attach_reset() -> str:
    """The line of attach() that clears the previous run's rail and framework state."""
    lines = [ln.strip() for ln in _function("attach").splitlines() if ln.strip().startswith("resetRail(runFlow);")]
    assert len(lines) == 1
    return lines[0]


HARNESS = r"""
function mkStep(node) {
  const set = new Set();
  return { dataset: { node },
           classList: { add: (c) => set.add(c), remove: (c) => set.delete(c), contains: (c) => set.has(c),
                        toggle: (c, on) => { if (on) set.add(c); else set.delete(c); } } };
}
let order = [];
function match(s, sel) {
  const m = /^\.step(?:\[data-(node|phase|placeholder)(?:="([^"]+)")?\])?((?::not\(\.[\w-]+\))*)$/.exec(sel);
  if (!m) throw new Error('selector not supported: ' + sel);
  if (m[1] && s.dataset[m[1]] !== m[2]) return false;
  for (const n of (m[3].match(/:not\(\.([\w-]+)\)/g) || [])) if (s.classList.contains(n.slice(6, -1))) return false;
  return true;
}
const noteClasses = new Set();
const els = { railnote: { textContent: '', classList: { toggle: (c, on) => { if (on) noteClasses.add(c); else noteClasses.delete(c); } } },
              rail: { querySelector: (sel) => order.find((s) => match(s, sel)) || null,
                      querySelectorAll: (sel) => order.filter((s) => match(s, sel)),
                      set innerHTML(v) { order = []; },
                      insertAdjacentHTML(where, html) { order.push(mkStep(/data-node="([^"]+)"/.exec(html)[1])); },
                      get lastElementChild() { return order[order.length - 1]; } } };
const $ = (id) => els[id];
function stepHtml(node) { return `<div data-node="${node}"></div>`; }
function placeSkipped() {} function setPodWait() {} function readyText() { return 'READY'; } function jobStep() {}
function loadRemediation() {} function setCurrent() {}
function setFramework() {} function setConversion() {} function setConvertSkipped() {}
function setUpgrade(u) { fwUp = u; }
const FLOW_FULL = 'full', FLOW_REM = 'remediation', FIXED = ['intake', 'analyze', 'plan'], REM_STEPS = ['intake', 'remediation', 'finalize'];
let runFlow = FLOW_FULL, railFlow = FLOW_FULL, queueText = '', current = null;
let convFailed = false, verifyFailed = false, convDone = null, buildPassed = null;
let fwUp = null, fwConv = null, fwEnd = null, runRem = null, lastRunSt = null, remLlm = null;
// renderFramework draws the cards and then calls refreshAbortNote (checked on the source below)
function renderFramework() { refreshAbortNote(); }
__CONSTS__
__FUNCS__
// the status handler's part that reads the Korean reason (setStatus calls setFwAbort(st), checked below)
let lastState = '';
function status(st) { lastState = st.state || ''; setFwAbort(st); settleAbortNote(st); }
function node(name, aborted) { onNode({ node: name, update: aborted ? { aborted } : {} }); }
// opening a run (upload, reload, a row of the list of past runs): the reset line of attach(), as written in the page
function open() { lastState = ''; __ATTACH__ }
// in the page a MutationObserver on the line calls toneRailNote (checked below); the harness calls it before reading
function snap() { toneRailNote(); return { note: els.railnote.textContent, warn: noteClasses.has('warn') }; }
const out = [];
"""


def _js(body: str) -> str:
    consts = "\n".join([
        _line("let abortNote"), _line("let abortKind"), _line("let stopAsked"), _line("const STOP_NOTE"),
        _line("const STOP_JOB_NOTE"), _line("let stopNoteKo"), _line("let fwAbort"), _line("let abortWait"),
    ])
    funcs = "\n".join(_function(n) for n in (
        "liveState", "abortNoteText", "settleAbortNote", "refreshAbortNote", "toneRailNote", "abortKoFirstSentence", "setFwAbort",
        "railSteps", "engineSeen", "isStopReason", "isInternalReason", "onNode", "resetRail"))
    harness = HARNESS.replace("__CONSTS__", consts).replace("__FUNCS__", funcs).replace("__ATTACH__", _attach_reset())
    return harness + body + "\nprocess.stdout.write(JSON.stringify(out));\n"


def _run(body: str, tmp_path: Path) -> list:
    f = tmp_path / "run.js"
    f.write_text(_js(body), encoding="utf-8")
    p = subprocess.run([NODE, str(f)], capture_output=True, text=True, timeout=60, encoding="utf-8", check=False)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def _st(ko: str | None = KO, reason: str = ENGINE) -> str:
    st = {"state": "finished", "success": False, "exit_code": 3, "abort_reason": reason}
    if ko is not None:
        st["abort_reason_ko"] = ko
    return json.dumps(st)


KO_LINE = {"note": f"처리 불가: {KO_FIRST}", "warn": True}


@needs_node
def test_journal_event_first_then_status(tmp_path):
    out = _run(f"""
    open(); status({{state: 'running'}}); node('intake', {json.dumps(ENGINE)}); out.push(snap());
    status({_st()}); out.push(snap());
    """, tmp_path)
    assert out[0] == {"note": "처리 불가", "warn": True}      # live: no English text while the status is to come (W3)
    assert out[1] == KO_LINE


@needs_node
def test_status_first_then_journal_event(tmp_path):
    out = _run(f"""
    open(); status({_st()}); node('intake', {json.dumps(ENGINE)}); out.push(snap());
    status({_st()}); out.push(snap());          // the same status again changes nothing
    """, tmp_path)
    assert out == [KO_LINE, KO_LINE]


@needs_node
def test_reload_and_a_run_opened_from_the_list(tmp_path):
    """A reload and a row of 「지난 실행」 both go through attach(): the stored journal and the status are replayed,
    in either order, after the reset line."""
    out = _run(f"""
    open(); node('intake', {json.dumps(ENGINE)}); status({_st()});
    open(); out.push(snap());
    node('intake', {json.dumps(ENGINE)}); status({_st()}); out.push(snap());
    open(); status({_st()}); node('intake', {json.dumps(ENGINE)}); out.push(snap());
    """, tmp_path)
    assert out[0] == {"note": "", "warn": False}
    assert out[1] == KO_LINE and out[2] == KO_LINE


@needs_node
def test_switching_runs_does_not_keep_the_previous_korean_sentence(tmp_path):
    other = "Gradle projects are not supported"
    out = _run(f"""
    open(); status({_st()}); node('intake', {json.dumps(ENGINE)}); out.push(snap());
    open(); status({{state: 'running'}}); node('intake', {json.dumps(other)}); out.push(snap());
    status({_st(None, other)}); out.push(snap());
    open(); status({_st(None, other)}); node('intake', {json.dumps(other)}); out.push(snap());
    """, tmp_path)
    assert out[0] == KO_LINE
    assert out[1] == {"note": "처리 불가", "warn": True}                       # live, the status is still to come
    assert out[2:] == [{"note": f"처리 불가: {other}", "warn": True}] * 2


@needs_node
def test_the_english_text_is_never_shown_when_a_korean_sentence_exists(tmp_path):
    out = _run(f"""
    for (const order of [0, 1]) {{
      open();
      if (order) {{ status({_st()}); node('intake', {json.dumps(ENGINE)}); }}
      else {{ node('intake', {json.dumps(ENGINE)}); status({_st()}); }}
      out.push(snap().note);
    }}
    """, tmp_path)
    for note in out:
        assert "framework conversion is not available" not in note and "convert.package_root" not in note
        assert note == f"처리 불가: {KO_FIRST}"


@needs_node
def test_engine_text_stays_without_a_korean_sentence_and_internal_errors_follow_the_same_rule(tmp_path):
    out = _run(f"""
    open(); node('intake', {json.dumps(ENGINE)}); status({_st(None)}); out.push(snap());
    open(); status({{state: 'running'}}); node('analyze', {json.dumps(INTERNAL)}); out.push(snap());
    status({_st("내부 오류로 실행을 멈췄습니다. 로그를 보내 주세요.", INTERNAL)}); out.push(snap());
    """, tmp_path)
    assert out[0] == {"note": f"처리 불가: {ENGINE}", "warn": True}
    assert out[1] == {"note": "오류", "warn": False}
    assert out[2] == {"note": "오류: 내부 오류로 실행을 멈췄습니다.", "warn": False}


@needs_node
def test_a_reason_without_a_sentence_end_is_shown_whole(tmp_path):
    out = _run(f"""
    open(); status({_st("Example 설정이 없어 진행하지 않음")}); node('intake', {json.dumps(ENGINE)}); out.push(snap().note);
    """, tmp_path)
    assert out == ["처리 불가: Example 설정이 없어 진행하지 않음"]


@needs_node
def test_upgrade_stop_line_is_unchanged(tmp_path):
    reason = "framework upgrade stopped before writing: example"
    ko = "프레임워크 업그레이드는 파일을 쓰기 전에 멈췄습니다. 무시 규칙을 확인해 주세요."
    out = _run(f"""
    open(); setUpgrade({{ state: 'failed' }}); node('verify', {json.dumps(reason)}); status({_st(ko, reason)}); out.push(snap());
    open(); setUpgrade({{ state: 'unavailable' }}); status({_st(ko, reason)}); node('verify', {json.dumps(reason)}); out.push(snap());
    """, tmp_path)
    assert out == [{"note": "처리 불가: 프레임워크 업그레이드는 파일을 쓰기 전에 멈췄습니다.", "warn": True}] * 2


@needs_node
def test_stop_request_notes_are_unchanged(tmp_path):
    out = _run(f"""
    open(); status({_st("중단 요청으로 실행을 멈췄습니다.", STOP)}); node('verify', {json.dumps(STOP)}); out.push(snap());
    open(); node('verify', {json.dumps(STOP)}); status({_st("중단 요청으로 실행을 멈췄습니다.", STOP)}); out.push(snap());
    """, tmp_path)
    assert out == [{"note": "중단 요청으로 멈췄습니다. 마지막 빌드는 하지 않았습니다.", "warn": True}] * 2


@needs_node
def test_a_line_another_note_replaced_is_not_overwritten(tmp_path):
    out = _run(f"""
    open(); node('intake', {json.dumps(ENGINE)}); els.railnote.textContent = 'OTHER'; status({_st()}); out.push(snap().note);
    """, tmp_path)
    assert out == ["OTHER"]


def test_wiring_the_harness_stands_in_for():
    """What the harness replaces by hand is wired this way in the page."""
    set_status = _function("setStatus")
    assert "setFwAbort(st);" in set_status
    assert "renderFramework();" in _function("setFwAbort")
    assert _calls(_function("renderFramework"), "refreshAbortNote();")
    assert _calls(set_status, "settleAbortNote(st);") and _calls(_function("settleAbortNote"), "refreshAbortNote();")
    assert "lastState = '';" in _function("attach") and _calls(set_status, "lastState = st.state || '';")
    assert "fwAbort = '';" in _attach_reset() and "resetRail(runFlow);" in _attach_reset()
    # every way of opening a run goes through attach(): upload, reconnect, a row of the list, the address
    assert "li.onclick = () => { attach(run.run_id" in SCRIPT
    assert "if (location.hash.length > 1) attach(" in SCRIPT
    # the journal handler takes the same sentence as the late refresh, and only for an abort that is not a stop request
    on_node = _function("onNode")
    assert "abortNote = kind === 'stopped' ? STOP_NOTE : abortNoteText();" in on_node
    assert "upStopFirstSentence" not in SCRIPT
    assert "new MutationObserver(toneRailNote).observe($('railnote')" in SCRIPT


def _calls(body: str, call: str) -> bool:
    """`call` starts a statement on a line that is not a comment (a commented-out call does not count)."""
    return any(ln.strip().startswith(call) or re.search(r"[;{]\s*" + re.escape(call), ln.split("//", 1)[0])
               for ln in body.splitlines() if not ln.strip().startswith("//"))


def test_the_wiring_check_fails_on_a_commented_out_call():
    body = _function("renderFramework")
    assert _calls(body, "refreshAbortNote();")
    assert not _calls(body.replace("refreshAbortNote();", "//refreshAbortNote();"), "refreshAbortNote();")
    assert not _calls(body.replace("refreshAbortNote();", "// refreshAbortNote();"), "refreshAbortNote();")


# ------------------------------------------------------------------- W3: a live run waits for the Korean reason
@needs_node
def test_live_run_shows_the_label_until_the_finished_status(tmp_path):
    out = _run(f"""
    open(); status({{state: 'running'}}); node('intake', {json.dumps(ENGINE)}); out.push(snap());
    status({{state: 'running'}}); out.push(snap());
    status({_st()}); out.push(snap());
    open(); status({{state: 'running'}}); node('intake', {json.dumps(ENGINE)}); status({_st(None)}); out.push(snap());
    """, tmp_path)
    assert out[0] == out[1] == {"note": "처리 불가", "warn": True}
    assert out[2] == KO_LINE
    assert out[3] == {"note": f"처리 불가: {ENGINE}", "warn": True}          # no Korean reason: the English text, as today


@needs_node
def test_a_finished_run_opened_later_and_a_user_stop_are_unchanged(tmp_path):
    out = _run(f"""
    open(); status({_st(None)}); node('intake', {json.dumps(ENGINE)}); out.push(snap());
    open(); status({_st()}); node('intake', {json.dumps(ENGINE)}); out.push(snap());
    open(); status({{state: 'running'}}); node('verify', {json.dumps(STOP)}); out.push(snap());
    """, tmp_path)
    assert out[0] == {"note": f"처리 불가: {ENGINE}", "warn": True}
    assert out[1] == KO_LINE
    assert out[2] == {"note": "중단 요청으로 멈췄습니다. 마지막 빌드는 하지 않았습니다.", "warn": True}


# ------------------------------------------------------------------- W2: the first sentence is not cut inside a path
@needs_node
def test_a_path_holding_the_sentence_end_is_not_cut(tmp_path):
    ko = ("루트 pom.xml이 없고 서로 묶이지 않은 최상위 pom이 2개(바다.web/pom.xml, 예시/pom.xml) 있어서 패키지 이름을 정할 수 "
          "없습니다. 설정을 확인해 주세요.")
    out = _run(f"""
    open(); status({_st(ko)}); node('intake', {json.dumps(ENGINE)}); out.push(snap().note);
    """, tmp_path)
    assert out == ["처리 불가: 루트 pom.xml이 없고 서로 묶이지 않은 최상위 pom이 2개(바다.web/pom.xml, 예시/pom.xml) 있어서 패키지 "
                   "이름을 정할 수 없습니다."]


@needs_node
def test_every_known_korean_reason_is_cut_at_a_sentence_end(tmp_path):
    from sbmig.web.runs import _abort_reason_ko

    from ..report.test_abort_reasons_ko import CASES
    kos = [k for k in (_abort_reason_ko(reason) for reason, _ in CASES) if k]
    assert len(kos) >= 20
    out = _run(f"""
    for (const ko of {json.dumps(kos, ensure_ascii=False)}) {{ setFwAbort({{abort_reason_ko: ko}}); out.push(abortKoFirstSentence()); }}
    """, tmp_path)
    for ko, first in zip(kos, out):
        m = re.match(r".*?다\.(?=\s|$)", ko.strip(), re.S)
        assert first == (m.group(0) if m else ko.strip()).strip()
        assert ko.strip().startswith(first) and (first == ko.strip() or first.endswith("다."))
        rest = ko.strip()[len(first):]
        assert rest == "" or rest[0].isspace()


# ------------------------------------------------------------------- W8: only a live run waits
@needs_node
def test_a_past_run_in_state_unknown_shows_its_reason(tmp_path):
    """A run folder without report.json has the state `unknown`: no finished status will come, so nothing waits."""
    unknown = json.dumps({"state": "unknown", "abort_reason": ENGINE})
    unknown_ko = json.dumps({"state": "unknown", "abort_reason": ENGINE, "abort_reason_ko": KO})
    out = _run(f"""
    open(); status({unknown}); node('intake', {json.dumps(ENGINE)}); out.push(snap());
    open(); status({unknown_ko}); node('intake', {json.dumps(ENGINE)}); out.push(snap());
    open(); status({{state: 'running'}}); node('intake', {json.dumps(ENGINE)}); status({unknown}); out.push(snap());
    """, tmp_path)
    assert out[0] == {"note": f"처리 불가: {ENGINE}", "warn": True}
    assert out[1] == KO_LINE
    assert out[2] == {"note": f"처리 불가: {ENGINE}", "warn": True}       # a later non-live state settles it


@needs_node
@pytest.mark.parametrize("live", ["queued", "running"])
def test_a_live_run_still_waits_for_its_finished_status(tmp_path, live):
    out = _run(f"""
    open(); status({{state: '{live}'}}); node('intake', {json.dumps(ENGINE)}); out.push(snap());
    status({{state: 'running'}}); out.push(snap());
    status({_st()}); out.push(snap());
    """, tmp_path)
    assert out[0] == out[1] == {"note": "처리 불가", "warn": True}
    assert out[2] == KO_LINE


def test_server_and_report_text_only_through_text_content():
    assert not re.search(r"railnote'\)\.innerHTML", SCRIPT)
    for name in ("abortNoteText", "refreshAbortNote", "abortKoFirstSentence", "setFwAbort"):
        assert "innerHTML" not in _function(name), name
