"""The run and result cards of mode `convert` (docs/INTERFACES.md "v2.1z-dq" part 4): a forced conversion (no service
XML and no SQL file of the framework) adds one sentence to the conversion notice; a run whose conversion was chosen
and not done shows a notice in the caution colour that says so and why, in place of the plain reduced-scope notice.
The page's own functions run under node against a stand-in of the two cards."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import sbmig.web

PAGE = (Path(sbmig.web.__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _block(start: str, end: str) -> str:
    i = SCRIPT.index(start)
    return SCRIPT[i:SCRIPT.index(end, i)]


def _function(name: str) -> str:
    i = SCRIPT.index(f"  function {name}(")
    return SCRIPT[i:SCRIPT.index("\n  }\n", i) + 4]


_CONV = _block("  // 사내 규정으로 전환한 실행의 요약이다", "  // 프레임워크 업그레이드를 고른 실행의 상태다")
_STUBS = """
const els = {};
function $(id) { if (!els[id]) els[id] = { hidden: true, textContent: '', cls: new Set(),
  classList: { toggle(c, on) { if (on) els[id].cls.add(c); else els[id].cls.delete(c); } } }; return els[id]; }
function setText(id, s) { $(id).textContent = s; }
let fwReduced = @RED@; let fwInfo = @RED@ ? { name: 'Example', fixLoop: false } : null; let fwUp = null;
let fwEnd = @END@;
function fwCfgName() { return 'Example'; }
function fwName(n) { return n ? `${n} 프레임워크` : '사내 프레임워크'; }
function fwHead() { return 'REDUCED-HEAD'; } function fwBody() { return 'REDUCED-BODY'; }
function upText() { return ['UP', 'UP']; } function refreshAbortNote() {} function placeSkipped() {} function markVerify() {}
"""


def _cards(calls: list[str], *, reduced: bool = True, ended: bool = False) -> dict:
    code = (_STUBS.replace("@RED@", "true" if reduced else "false")
            .replace("@END@", "{ success: false }" if ended else "null")
            + _CONV + _function("renderFramework") + "\nrenderFramework();\n" + "\n".join(calls)
            + "\nconsole.log(JSON.stringify(Object.fromEntries(['fwnote', 'fwresult'].map((id) => [id, {"
              "hidden: $(id).hidden, caution: $(id).cls.has('caution'), head: $(id + '-head').textContent, "
              "body: $(id + '-body').textContent}]))));")
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30, check=True).stdout
    return json.loads(out)


SKIP_HEAD = "사내 규정으로 전환을 선택했지만 전환하지 않았습니다."


@needs_node
@pytest.mark.parametrize("reason,why", [
    ("nothing to convert", "이 프로젝트에는 Example 프레임워크의 서비스 XML과 SQL 파일이 없고, 서버 설정에 따라 전환하지 않았습니다."),
    ("nothing readable", "이 프로젝트에는 읽을 수 있는 Example 프레임워크의 서비스 XML과 SQL 파일이 없고, 서버 설정에 따라 "
                         "전환하지 않았습니다."),
    ("carry off", "이 프로젝트에는 Example 프레임워크의 서비스 XML과 SQL 파일이 없고, 서버 설정에 따라 전환하지 않았습니다."),
    ("nothing to carry", "이 프로젝트에는 옮길 자바 소스와 화면 파일이 없어 전환하지 않았습니다."),
])
def test_a_chosen_and_skipped_conversion_replaces_the_reduced_notice(reason, why):
    for src in (f"setConvertSkipped({json.dumps({'reason': reason, 'chosen': True})});",          # the status
                f"setConvertSkipped({json.dumps({'event': 'framework_convert_skipped', 'reason': reason, 'chosen': True, 'candidates': 2})});"):
        got = _cards([src])
        for card in got.values():
            assert card == {"hidden": False, "caution": True, "head": SKIP_HEAD,
                            "body": why + " 올린 그대로 두고 JDK 21, Jakarta만 적용하는 방법으로 진행합니다."}
    # a finished run says what was done
    card = _cards([f"setConvertSkipped({json.dumps({'reason': reason, 'chosen': True})});"], ended=True)["fwresult"]
    assert card["body"] == why + " 올린 그대로 두고 JDK 21, Jakarta만 적용하는 방법으로 진행했습니다."


@needs_node
def test_an_unchosen_skip_a_dry_run_or_an_unknown_reason_keeps_the_reduced_notice():
    for src in ({"reason": "nothing to convert", "chosen": False}, {"reason": "dry_run", "chosen": True},
                {"reason": "who knows", "chosen": True}, {"reason": "nothing to convert"}):
        card = _cards([f"setConvertSkipped({json.dumps(src)});"])["fwnote"]
        assert card == {"hidden": False, "caution": False, "head": "REDUCED-HEAD", "body": "REDUCED-BODY"}, src


@needs_node
def test_a_live_event_the_setting_did_not_decide_keeps_the_reduced_notice():
    ev = {"event": "framework_convert_skipped", "reason": "nothing to convert", "chosen": True, "candidates": 0}
    card = _cards([f"setConvertSkipped({json.dumps({**ev, 'policy': False})});"])["fwnote"]
    assert card == {"hidden": False, "caution": False, "head": "REDUCED-HEAD", "body": "REDUCED-BODY"}
    # an older build pod writes no policy: still a chosen skip
    for e in (ev, {**ev, "policy": True}):
        card = _cards([f"setConvertSkipped({json.dumps(e)});"])["fwnote"]
        assert card["caution"] is True and card["head"] == SKIP_HEAD


@needs_node
def test_a_new_run_clears_the_caution():
    card = _cards([f"setConvertSkipped({json.dumps({'reason': 'carry off', 'chosen': True})});",
                   "setConvertSkipped(null);"])["fwnote"]
    assert card["caution"] is False and card["head"] == "REDUCED-HEAD"
    assert "setConversion(null); setUpgrade(null); fwEnd = null; setConvertSkipped(null);" in SCRIPT


@needs_node
def test_a_forced_conversion_adds_one_sentence_and_no_caution():
    conv = {"framework": "Example", "project": "myShop", "modules": ["myShop-boot"], "queue_total": 0}
    plain = _cards([f"setConversion({json.dumps(conv)});"], reduced=False)["fwnote"]
    forced = _cards([f"setConversion({json.dumps({**conv, 'forced': True})});"], reduced=False)["fwnote"]
    sentence = ("이 프로젝트에는 Example 프레임워크의 서비스 XML과 SQL 파일이 없어서, 프로젝트의 클래스와 설정, 화면 파일을 "
                "옮겨 만들었습니다. ")
    assert sentence not in plain["body"]
    assert forced["body"] == plain["body"].replace("). ", "). " + sentence, 1)
    assert forced["caution"] is False and forced["head"] == plain["head"]
    # a conversion wins over an earlier skip notice of the same run
    both = _cards([f"setConvertSkipped({json.dumps({'reason': 'carry off', 'chosen': True})});",
                   f"setConversion({json.dumps(conv)});"], reduced=False)["fwnote"]
    assert both["caution"] is False and both["head"] == plain["head"]


def test_the_page_reads_the_status_field_and_the_live_event():
    assert ("if (st.conversion_skipped && typeof st.conversion_skipped === 'object') "
            "setConvertSkipped(st.conversion_skipped);") in SCRIPT
    assert "if (name === 'framework_convert_skipped') setConvertSkipped(ev);" in SCRIPT
    # the caution colour, not the error colour
    assert ".fwnote.caution { border-color: var(--warn-tint); border-left-color: var(--warn); background: var(--warn-tint); }" in PAGE
    assert "var(--bad" not in PAGE.split(".fwnote.caution {", 1)[1].split("\n", 1)[0]
    # values go in as text
    for fn in ("setConvertSkipped", "skipBody", "skipHead", "convBody", "renderFramework"):
        body = _function(fn)
        assert "innerHTML" not in body and "insertAdjacentHTML" not in body, fn
