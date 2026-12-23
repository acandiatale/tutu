"""The upload card asks first whether the project is a framework project: 진행 방식, then the project name, then the
question (two radios, none checked at load), and only with 예 the picker of the framework way (`#fwpick`) below it.
With 예 the chosen way is sent as `framework_mode`; with 아니요 or no answer nothing is sent and the server's default
applies, and the line under the question names that default (`/api/configs` → `framework.mode`). The question is shown
under the condition the picker had (the server offers a choice and the flow is 전체 진행). The page's own code runs
under node against a small stand-in of the DOM built from the card's markup; `fetch` is recorded, so the tests read
the exact query string the start button sends."""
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
INTAKE = PAGE.split('class="card intake"', 1)[1].split("</section>", 1)[0]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

FULL = {"configured": True, "name": "Example", "fix_loop": False, "remediation_always": False,
        "convert_available": True, "upgrade_available": True, "upgrade_fix_loop": True, "mode": "upgrade"}


# ---------------------------------------------------------------- the markup
def _fieldset(fid: str) -> str:
    return INTAKE.split(f'<fieldset class="flowpick" id="{fid}" hidden>', 1)[1].split("</fieldset>", 1)[0]


def test_card_order_is_flow_name_question_picker():
    order = [INTAKE.index(x) for x in ('id="flowpick"', 'class="projfield"', 'id="fwask"', 'id="fwpick"', 'id="drop"')]
    assert order == sorted(order)


def test_question_has_two_radios_none_checked():
    ask = _fieldset("fwask")
    assert '<legend id="fwask-title">사내 프레임워크 프로젝트인가요?</legend>' in ask
    radios = re.findall(r'<input type="radio" name="fw_project"[^>]*>', ask)
    assert radios == ['<input type="radio" name="fw_project" id="fwask-yes" value="yes" autocomplete="off">',
                      '<input type="radio" name="fw_project" id="fwask-no" value="no" autocomplete="off">']
    assert '<label class="flowopt" for="fwask-yes">' in ask and '<label class="flowopt" for="fwask-no">' in ask
    assert '<span class="nm">예</span>' in ask and '<span class="nm">아니요</span>' in ask
    assert '<p class="picknote" id="fwask-note"></p>' in ask
    assert "checked" not in ask


def test_new_code_writes_text_only():
    for fn in ("fwServerMode", "fwAskShown", "fwAnswer", "setFwAnswer", "chosenFwMode", "syncFwMode",
               "setUploadFramework"):
        body = SCRIPT.split(f"function {fn}(", 1)[1].split("\n  }\n", 1)[0]
        assert "innerHTML" not in body and "insertAdjacentHTML" not in body, fn


# ---------------------------------------------------------------- the page's code under node
def _function(name: str) -> str:
    one = re.search(r"\n(  function " + re.escape(name) + r"\([^\n]*\{[^\n]*\})\n", SCRIPT)
    if one and one.group(1).count("{") == one.group(1).count("}"):
        return "\n" + one.group(1) + "\n"
    m = re.search(r"\n  (?:async )?function " + re.escape(name) + r"\(.*?\n  }\n", SCRIPT, re.DOTALL)
    assert m, name
    return m.group(0)


def _slice() -> str:
    """From the flow choice to the end of the start button's handler: every reader of the choice."""
    i = SCRIPT.index("  // ---- 진행 방식:")
    j = SCRIPT.index("$('start').addEventListener('click', async () => {", i)
    j = SCRIPT.index("\n  });\n", j) + len("\n  });\n")
    return SCRIPT[i:j]


def _radios() -> list[dict]:
    out = []
    pat = (r'<label class="(flowopt[^"]*)" for="([^"]+)"( hidden)?>\s*<input type="radio" name="([^"]+)" '
           r'id="([^"]+)" value="([^"]+)"([^>]*)>')
    for cls, _for, hidden, name, rid, value, rest in re.findall(pat, INTAKE):
        out.append({"id": rid, "name": name, "value": value, "checked": "checked" in rest,
                    "labelHidden": bool(hidden), "labelOn": " on" in cls})
    return out


HARNESS = r"""
const els = {};
function mk(id) {
  const cl = { s: new Set(), add(c) { this.s.add(c); }, remove(c) { this.s.delete(c); },
               toggle(c, on) { if (on === undefined) on = !this.s.has(c); if (on) this.s.add(c); else this.s.delete(c); return on; },
               contains(c) { return this.s.has(c); } };
  return { id, hidden: false, disabled: false, textContent: '', value: '', checked: false, innerHTML: '', attrs: {},
           classList: cl, _ls: {}, _label: null,
           addEventListener(ev, fn) { (this._ls[ev] = this._ls[ev] || []).push(fn); },
           setAttribute(k, v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; },
           insertAdjacentHTML() {}, focus() {}, scrollIntoView() {}, contains() { return false; },
           closest() { return this._label; } };
}
function $(id) { return els[id] || (els[id] = mk(id)); }
const RADIOS = [];
for (const r of __RADIOS__) {
  const el = $(r.id); el.type = 'radio'; el.name = r.name; el.value = r.value; el.checked = r.checked;
  el._label = mk('label-' + r.id); el._label.hidden = r.labelHidden; if (r.labelOn) el._label.classList.add('on');
  RADIOS.push(el);
}
for (const id of ['fwask', 'fwpick', 'adv']) $(id).hidden = true;
const document = {
  querySelectorAll(sel) {
    const m = /^input\[name="([^"]+)"\](:checked)?$/.exec(sel);
    if (!m) return [];
    return RADIOS.filter((r) => r.name === m[1] && (!m[2] || r.checked));
  },
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
};
const window = { addEventListener() {} };
let CONFIG = {};
const SENT = [];
async function fetch(url, opts) {
  if (url === '/api/configs') return { status: 200, ok: true, json: async () => CONFIG };
  SENT.push(url);
  return { status: 202, ok: true, json: async () => ({ run_id: 'r1', status: { state: 'queued' } }) };
}
function toast() {} function authProblem() { return false; } function uploadToast() { return ''; }
function setParallel() {} function attach() {} function setStatus() {} function renderFramework() {}
const fmtMB = (b) => b + ' B';
let maxUploadMb = 0, defaultConfigs = [], file = null, uploading = false;
const FLOW_FULL = 'full', FLOW_REM = 'remediation';
let fwRemAlways = false;
const FW_REM_ALWAYS = '취약점 조치는 빌드 결과와 관계없이 이어서 합니다.';
function setText(id, s) { const el = $(id); if (el.textContent !== s) el.textContent = s; }
__CODE__
function pick(id) {
  const el = $(id);
  for (const r of RADIOS) if (r.name === el.name) r.checked = false;
  el.checked = true;
  for (const fn of el._ls.change || []) fn();
}
async function start() {
  file = { name: 'p.zip', size: 10 }; $('project').value = 'abc123';
  const before = SENT.length;
  for (const fn of $('start')._ls.click || []) await fn();
  const url = SENT[before] || '';
  return Object.fromEntries(new URLSearchParams(url.split('?')[1] || ''));
}
function view() {
  const checked = (n) => { const r = document.querySelector(`input[name="${n}"]:checked`); return r ? r.value : ''; };
  return { ask: !$('fwask').hidden, pick: !$('fwpick').hidden, answer: checked('fw_project'),
           mode: checked('framework_mode'), title: $('fwask-title').textContent, note: $('fwask-note').textContent,
           head: $('fwupload-head').textContent, body: $('fwupload-body').textContent,
           noteShown: !$('fwask-note').hidden,
           options: RADIOS.filter((r) => r.name === 'framework_mode' && !r._label.hidden).map((r) => r.value),
           on: RADIOS.filter((r) => r._label.classList.contains('on')).map((r) => r.id) };
}
(async () => {
  const out = [];
  __STEPS__
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def _run(tmp_path: Path, config: dict, steps: str) -> list:
    code = "\n".join([_slice(), _function("buildText"), _function("showBuild"), _function("loadConfigs"), _function("advShown"), _function("chosenConfigs"),
                      _function("startQuery"), _function("describeConfigs"), _function("convHead"),
                      _function("setUploadFramework")])
    js = (HARNESS.replace("__RADIOS__", json.dumps(_radios())).replace("__CODE__", code)
          .replace("__STEPS__", f"CONFIG = {json.dumps({'configs': [], 'default': [], 'framework': config})};\n"
                                "await loadConfigs();\n" + steps))
    f = tmp_path / "card.js"
    f.write_text(js, encoding="utf-8")
    p = subprocess.run([NODE, str(f)], capture_output=True, text=True, timeout=60, encoding="utf-8", check=False)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


NOTE_UP = "아니요를 고르거나 답하지 않아도 프레임워크 프로젝트로 확인되면 '프레임워크 업그레이드'로 처리합니다."


@needs_node
def test_at_load_the_question_is_unanswered_and_the_picker_hidden(tmp_path):
    [v] = _run(tmp_path, FULL, "out.push(view());")
    assert v["ask"] is True and v["pick"] is False and v["answer"] == ""
    assert v["title"] == "Example 프레임워크 프로젝트인가요?"
    assert v["note"] == NOTE_UP
    assert "fwask-yes" not in v["on"] and "fwask-no" not in v["on"]
    # the notice at the top of the card says what the server does with a framework project: the upgrade
    assert v["head"] == "Example 프레임워크를 쓰는 프로젝트는 프레임워크를 Spring Boot를 지원하는 버전으로 올립니다."


@needs_node
def test_what_is_sent_without_an_answer_with_no_and_with_yes(tmp_path):
    out = _run(tmp_path, FULL, """
      out.push(await start());                                   // no answer
      pick('fwask-no'); out.push(view()); out.push(await start());
      pick('fwask-yes'); out.push(view()); out.push(await start());
      pick('fwask-yes'); pick('fwmode-convert'); out.push(view()); out.push(await start());
      pick('fwask-no'); pick('fwmode-convert'); out.push(await start());   // a hidden picker is not read
    """)
    none, no_view, no, yes_view, yes, conv_view, conv, no_after_conv = out
    assert "framework_mode" not in none and none["flow"] == "full" and none["project"] == "abc123"
    assert no_view["pick"] is False and no_view["answer"] == "no" and "fwask-no" in no_view["on"]
    assert "framework_mode" not in no
    assert yes_view["pick"] is True and yes_view["mode"] == "upgrade" and "fwask-yes" in yes_view["on"]
    assert yes["framework_mode"] == "upgrade"
    assert conv_view["mode"] == "convert"
    assert conv_view["head"] == "Example 프레임워크 프로젝트를 사내 규정의 Spring Boot 프로젝트로 전환합니다."
    assert conv["framework_mode"] == "convert"
    assert "framework_mode" not in no_after_conv


@needs_node
def test_a_successful_start_clears_the_answer(tmp_path):
    [after] = _run(tmp_path, FULL, """
      pick('fwask-yes'); pick('fwmode-convert'); await start(); out.push(view());
    """)
    assert after["answer"] == "" and after["pick"] is False and after["mode"] == "upgrade"
    assert after["head"] == "Example 프레임워크를 쓰는 프로젝트는 프레임워크를 Spring Boot를 지원하는 버전으로 올립니다."


@needs_node
def test_the_answer_is_kept_while_the_remediation_flow_hides_it(tmp_path):
    rem, back, back_sent, rem_sent = _run(tmp_path, FULL, """
      pick('fwask-yes'); pick('fwmode-convert');
      pick('flow-remediation'); out.push(view());
      pick('flow-full'); out.push(view()); out.push(await start());
      pick('fwask-yes'); pick('fwmode-convert'); pick('flow-remediation'); out.push(await start());
    """)
    assert rem["ask"] is False and rem["pick"] is False
    assert rem_sent["flow"] == "remediation" and "framework_mode" not in rem_sent
    assert back["ask"] is True and back["pick"] is True and back["answer"] == "yes" and back["mode"] == "convert"
    assert back_sent["framework_mode"] == "convert"


@needs_node
def test_the_line_under_the_question_names_the_servers_default(tmp_path):
    reduced = {**FULL, "upgrade_available": False, "upgrade_fix_loop": False, "mode": "reduced"}
    convert = {**FULL, "mode": "convert"}
    [r] = _run(tmp_path, reduced, "out.push(view());")
    [c] = _run(tmp_path, convert, "out.push(view());")
    assert r["note"] == "아니요를 고르거나 답하지 않아도 프레임워크 프로젝트로 확인되면 'JDK 21, Jakarta만 적용'으로 처리합니다."
    assert c["note"] == "아니요를 고르거나 답하지 않아도 프레임워크 프로젝트로 확인되면 '사내 규정으로 전환'으로 처리합니다."
    [ry] = _run(tmp_path, reduced, "pick('fwask-yes'); out.push(view());")
    assert ry["pick"] is True and ry["mode"] == "reduced"


@needs_node
def test_without_a_name_the_question_says_in_house_framework(tmp_path):
    [v] = _run(tmp_path, {**FULL, "name": ""}, "out.push(view());")
    assert v["title"] == "사내 프레임워크 프로젝트인가요?"


@needs_node
def test_no_question_where_the_server_offers_no_choice(tmp_path):
    for cfg in ({**FULL, "upgrade_available": False, "convert_available": False, "mode": "reduced"},
                {**FULL, "configured": False}):
        v, sent = _run(tmp_path, cfg, "out.push(view()); out.push(await start());")
        assert v["ask"] is False and v["pick"] is False
        assert "framework_mode" not in sent


# ---------------------------------------------------------------- 예 alone gives the server's default way
REDUCED_DEFAULT = {**FULL, "mode": "reduced"}            # the upgrade is available, the configured default is reduced
CONVERT_DEFAULT = {**FULL, "mode": "convert"}


@needs_node
@pytest.mark.parametrize("cfg,options,sent", [
    (FULL, ["upgrade", "convert"], "upgrade"),
    (REDUCED_DEFAULT, ["upgrade", "reduced", "convert"], "reduced"),
    (CONVERT_DEFAULT, ["upgrade", "convert"], "convert"),
    ({**REDUCED_DEFAULT, "convert_available": False}, ["upgrade", "reduced"], "reduced"),
])
def test_yes_alone_sends_the_servers_default_way(tmp_path, cfg, options, sent):
    v, query = _run(tmp_path, cfg, "pick('fwask-yes'); out.push(view()); out.push(await start());")
    assert v["pick"] is True and v["options"] == options and v["mode"] == sent
    assert query["framework_mode"] == sent


@needs_node
def test_after_a_start_the_picker_returns_to_the_servers_default(tmp_path):
    [v] = _run(tmp_path, REDUCED_DEFAULT, """
      pick('fwask-yes'); pick('fwmode-upgrade'); await start(); pick('fwask-yes'); out.push(view());
    """)
    assert v["mode"] == "reduced"


# ---------------------------------------------------------------- the line under the question and the notice
@needs_node
def test_the_line_under_the_question_hides_while_yes_is_picked(tmp_path):
    none, yes, no = _run(tmp_path, FULL, """
      out.push(view()); pick('fwask-yes'); out.push(view()); pick('fwask-no'); out.push(view());
    """)
    assert none["noteShown"] is True and yes["noteShown"] is False and no["noteShown"] is True


UP_BODY = "프로젝트를 그 자리에서 Spring Boot 방식으로 바꾸고 빌드 오류를 고칩니다. 사내 부모 pom은 적용하지 않습니다."
CONV_BODY = "Spring Boot 프로젝트로 다시 만든 뒤 사내 부모 pom을 적용하고, 구조 검토와 빌드 오류 수정까지 진행합니다."
RED_BODY = "구조 정리와 빌드 오류 자동 수정은 하지 않고, 변환한 프로젝트와 빌드 결과를 보고서와 함께 드립니다."


@needs_node
@pytest.mark.parametrize("cfg,unanswered,yes", [
    (FULL, "Example 프레임워크를 쓰는 프로젝트는 프레임워크를 Spring Boot를 지원하는 버전으로 올립니다.",
     "Example 프레임워크를 Spring Boot를 지원하는 버전으로 올립니다."),
    (CONVERT_DEFAULT, "Example 프레임워크를 쓰는 프로젝트는 사내 규정의 Spring Boot 프로젝트로 전환합니다.",
     "Example 프레임워크 프로젝트를 사내 규정의 Spring Boot 프로젝트로 전환합니다."),
    (REDUCED_DEFAULT, "Example 프레임워크를 쓰는 프로젝트는 JDK 21, Jakarta만 적용합니다.",
     "Example 프레임워크를 쓰는 프로젝트는 JDK 21, Jakarta만 적용합니다."),
])
def test_the_notice_speaks_conditionally_until_yes(tmp_path, cfg, unanswered, yes):
    none, no, picked = _run(tmp_path, cfg, """
      out.push(view()); pick('fwask-no'); out.push(view()); pick('fwask-yes'); out.push(view());
    """)
    assert none["head"] == unanswered and no["head"] == unanswered
    assert picked["head"] == yes
    body = {"upgrade": UP_BODY, "convert": CONV_BODY, "reduced": RED_BODY}[cfg["mode"]]
    assert none["body"] == no["body"] == picked["body"] == body


@needs_node
def test_the_notice_without_a_name(tmp_path):
    [v] = _run(tmp_path, {**FULL, "name": ""}, "out.push(view());")
    assert v["head"] == "사내 프레임워크를 쓰는 프로젝트는 프레임워크를 Spring Boot를 지원하는 버전으로 올립니다."
