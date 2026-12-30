"""v2.1z-ck, the page: a framework project (scope `jdk-jakarta`) whose JDK 21 + Jakarta conversion is done reads as
done (완료, success colour) also when the build after it fails. The user: "사내 프레임워크는 이정도면 완료니까 미완료로
하지말고 … 완료로 화면에 표시되도록 해줘! 빌드가 안되더라도 프로세스상으로는 완료니까!"

The status carries `conversion_complete: true` for such a run. The page's helpers are cut out of the page and run
under node with crafted status objects and journal events (no server key needed); the wiring is checked on the
source. The rail was also looked at in a real browser against a stored run."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from .test_agent_page import PURE


PAGE = (Path(__file__).resolve().parents[2] / "sbmig" / "web" / "static" / "agent.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

TITLE = "JDK 21, Jakarta 변환을 마쳤습니다. 변환 뒤 빌드는 통과하지 않았습니다"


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


def _const_block(start: str, end: str) -> str:
    i = SCRIPT.index(start)
    j = SCRIPT.index(end, i) + len(end)
    return SCRIPT[i:j]


def _node(js: str, tmp_path: Path):
    f = tmp_path / "run.js"
    f.write_text(js, encoding="utf-8")
    p = subprocess.run([NODE, str(f)], capture_output=True, text=True, timeout=60, encoding="utf-8", check=False)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


# ------------------------------------------------------------------------------------------------- 1. describe()
def _describe_js() -> str:
    parts = [
        "const FLOW_FULL = 'full', FLOW_REM = 'remediation';",
        _line("const CONV_DONE_TITLE"),
        _const_block("  const VETO_TITLE = {", "'재구성 실패 (빌드 통과)'] };"),
        _line("const LEGACY_WAITING ="),
        _line("const LEGACY_WAITING_KO"),
        _const_block("  const REM_TITLE = {", "RUNNING: ['', '취약점 조치 진행 중', '진행 중'] };"),
        _function("qpos"), _function("convDoneOf"), _function("vetoOf"), _function("describe"), _function("userStop"),
        _function("isInternalReason"), _function("engineRefusal"), _function("abortText"), _function("remTitle"),
    ]
    return "\n".join(parts)


BASE = {"state": "finished", "flow": "full", "success": False, "exit_code": 2}
OLD = {"cls": "warn", "text": "빌드가 끝까지 가지 못했습니다. 남은 오류 3건", "short": "미완료"}


@needs_node
def test_describe_reads_a_converted_framework_run_as_done(tmp_path):
    cases = [
        {**BASE, "conversion_complete": True, "open": 3},
        {**BASE, "conversion_complete": True, "open": 2, "blocked": 1},
        {**BASE, "conversion_complete": True},
        {**BASE, "conversion_complete": True, "unresolved": 4},
        # not true: exactly as before
        {**BASE, "open": 3},
        {**BASE, "conversion_complete": False, "open": 3},
        {**BASE, "conversion_complete": "true", "open": 3},
        # the earlier cases keep their wording
        {**BASE, "conversion_complete": True, "user_stop": True},
        {**BASE, "conversion_complete": True, "exit_code": 3, "abort_reason": "Maven 변환 후 신청 부탁드립니다."},
        {**BASE, "conversion_complete": True, "exit_code": 3},
        {**BASE, "conversion_complete": True, "success": True, "exit_code": 0},
        {"state": "running", "flow": "full", "conversion_complete": True},
    ]
    js = _describe_js() + f"\nprocess.stdout.write(JSON.stringify({json.dumps(cases)}.map(describe)));\n"
    out = _node(js, tmp_path)
    assert out[0] == {"cls": "ok", "text": f"{TITLE}. 남은 오류 3건", "short": "완료"}
    assert out[1] == {"cls": "ok", "text": f"{TITLE}. 남은 오류 2건, 막힌 항목 1건", "short": "완료"}
    assert out[2] == {"cls": "ok", "text": TITLE, "short": "완료"}
    assert out[3] == {"cls": "ok", "text": f"{TITLE}. 남은 오류 4건", "short": "완료"}
    assert out[4] == OLD and out[5] == OLD and out[6] == OLD
    assert out[7] == {"cls": "warn", "text": "중단되었습니다", "short": "중단"}
    assert out[8] == {"cls": "warn", "text": "처리할 수 없습니다", "short": "처리 불가"}
    assert out[9]["short"] == "끊김" and out[9]["cls"] == "bad"
    assert out[10] == {"cls": "ok", "text": "빌드에 성공했습니다", "short": "완료"}
    assert out[11]["short"] == "진행 중"


@needs_node
def test_describe_done_only_for_exit_0_2_or_no_recorded_code(tmp_path):
    """A container that ended with another code after report.json was written (137: pod killed during the chained
    remediation) is not a done conversion; it reads exactly as it did before this increment. Exit 0 with a failed
    build is the Job-mode Worker's own code (unless SBMIG_FAIL_JOB_ON_BUILD_FAIL=1), so it counts like 2."""
    cases = [
        {**BASE, "conversion_complete": True, "open": 3, "exit_code": 0},
        {**BASE, "open": 3, "exit_code": 0},
        {**BASE, "conversion_complete": True, "open": 3, "exit_code": 2},
        {**BASE, "conversion_complete": True, "open": 3, "exit_code": None},
        {k: v for k, v in {**BASE, "conversion_complete": True, "open": 3}.items() if k != "exit_code"},
        {**BASE, "conversion_complete": True, "open": 3, "exit_code": 137},
        {**BASE, "open": 3, "exit_code": 137},
        {**BASE, "conversion_complete": True, "open": 3, "exit_code": 1},
        {**BASE, "conversion_complete": True, "open": 3, "exit_code": 3},
        {**BASE, "open": 3, "exit_code": 3},
    ]
    js = _describe_js() + (f"\nconst cs = {json.dumps(cases)};\n"
                           "process.stdout.write(JSON.stringify({ d: cs.map(describe), done: cs.map(convDoneOf) }));\n")
    out = _node(js, tmp_path)
    d0, done0 = out["d"][:2], out["done"][:2]
    # exit 0 with the key: done; exit 0 without it: what it read before this increment
    assert done0 == [True, False]
    assert d0[0] == {"cls": "ok", "text": f"{TITLE}. 남은 오류 3건", "short": "완료"}
    assert d0[1] == OLD
    d, done = out["d"][2:], out["done"][2:]
    assert done == [True, True, True, False, False, False, False, False]
    assert d[0]["short"] == d[1]["short"] == d[2]["short"] == "완료" and d[0]["cls"] == "ok"
    # exit 137 with the key reads byte for byte as exit 137 without it (the wording before this increment)
    assert d[3] == d[4] == OLD
    assert d[5] == OLD
    # exit 3 unchanged, with or without the key
    assert d[6] == d[7] == {"cls": "bad", "text": "실행이 중간에 끊겼습니다", "short": "끊김"}


# ------------------------------------------------------------------------------------------------- 2. the build step
def _rail_js(body: str) -> str:
    """`body` plays a run on the page's own step list; `snap()` is the state of its build step (`warn`: caution)."""
    return PURE + """
const out = []; let rail;
function reset(reduced) { rail = newRail('full'); railNode(rail, { node: 'plan', update: { phases: ['transform', 'verify'] } }); rail.reduced = !!reduced; }
const journal = (ev) => railJournal(rail, ev), finished = (st) => railStatus(rail, st);
const step = (name) => rail.steps.find((s) => s.phase === name || s.node === name), snap = () => step('verify').state;
""" + body + "\nprocess.stdout.write(JSON.stringify(out));\n"


VERIFY_FAIL = {"event": "phase_end", "phase": "verify", "ok": False}
STEP_OK = {"event": "rewrite", "step": "transform.rewrite", "ok": True, "dry_run": False}
STEP_BAD = {"event": "rewrite", "step": "transform.rewrite", "ok": False, "dry_run": False}
ATTEMPT_BAD = {"event": "rewrite", "recipes": ["x"], "ok": False, "dry_run": False}   # a single try the runner retries
DONE = {"state": "finished", "success": False, "exit_code": 2, "conversion_complete": True}
FAILED = {"state": "finished", "success": False, "exit_code": 2}


@needs_node
def test_live_rail_of_a_reduced_run(tmp_path):
    body = f"""
    const FAIL = {json.dumps(VERIFY_FAIL)};
    // 1. reduced run, the build fails: caution
    reset(true); journal({json.dumps(ATTEMPT_BAD)}); journal({json.dumps(STEP_OK)}); journal(FAIL); out.push(snap());
    // 2. reduced run whose conversion failed
    reset(true); journal({json.dumps(STEP_BAD)}); journal(FAIL); out.push(snap());
    // 3. rewrite_failed after the build
    reset(true); journal(FAIL); journal({{event: 'rewrite_failed', step: 'transform.rewrite'}}); out.push(snap());
    // 4. a full run
    reset(false); journal(FAIL); out.push(snap());
    // 5. the scope becomes known after the phase_end
    reset(false); journal(FAIL); journal({{event: 'framework_project', scope: 'jdk-jakarta'}}); out.push(snap());
    // 6. a build that passed is not touched
    reset(true); journal({{event: 'phase_end', phase: 'verify', ok: true}}); out.push(snap());
    // 7. a dry-run step result is not a failed conversion
    reset(true); journal({{event: 'rewrite', step: 'x', ok: false, dry_run: true}}); journal(FAIL); out.push(snap());
    """
    assert _node(_rail_js(body), tmp_path) == ["warn", "failed", "failed", "failed", "warn", "pending", "warn"]


@needs_node
def test_final_status_corrects_the_mark_either_way(tmp_path):
    body = f"""
    const DONE = {json.dumps(DONE)}, FAILED = {json.dumps(FAILED)}, FAIL = {json.dumps(VERIFY_FAIL)};
    const play = (reduced, st, first) => {{ reset(reduced); if (first) finished(st); journal(FAIL); if (!first) finished(st); out.push(snap()); }};
    play(true, FAILED); play(false, DONE);                      // the live guess was wrong, either way
    play(true, DONE, true); play(true, FAILED, true);           // opened from the list: the status first, the journal after it
    play(true, {{ ...DONE, exit_code: 137 }}); play(true, {{ ...DONE, exit_code: 137 }}, true);      // killed after the report
    play(false, {{ ...DONE, exit_code: null }}); play(false, {{ ...DONE, exit_code: 0 }}); play(true, {{ ...FAILED, exit_code: 0 }});
    // a stopped or refused step keeps its own mark
    for (const own of ['stopped', 'refused']) {{ reset(true); step('verify').state = own; journal(FAIL); out.push(snap()); }}
    """
    assert _node(_rail_js(body), tmp_path) == ["failed", "warn", "warn", "failed", "failed", "failed", "warn", "warn", "failed",
                                               "stopped", "refused"]


@needs_node
def test_a_caution_step_counts_as_finished(tmp_path):
    body = f"""
    // the chained remediation is the current step after finalize when the build step carries the caution mark
    reset(true); for (const n of ['intake', 'analyze', 'transform']) step(n).state = 'done';
    journal({json.dumps(VERIFY_FAIL)}); journal({{event: 'graph_node', node: 'remediation'}}); railNode(rail, {{ node: 'finalize', update: {{}} }});
    out.push(['remediation', 'verify', 'finalize'].map((n) => step(n).state));
    // a later engine node does not pick the build step as the next one
    reset(true); for (const n of ['intake', 'analyze', 'transform']) step(n).state = 'done';
    journal({json.dumps(VERIFY_FAIL)}); railNode(rail, {{ node: 'analyze', update: {{}} }});
    out.push(rail.steps.filter((s) => s.state === 'current').map((s) => s.phase || s.node));
    """
    assert _node(_rail_js(body), tmp_path) == [["current", "warn", "done"], ["finalize"]]


@needs_node
def test_result_card_chips_are_the_same_with_and_without_the_key(tmp_path):
    js = PURE + """
const base = { state: 'finished', success: false, exit_code: 2, open: 3, blocked: 1, resolved: 2, files: ['result.zip'] };
process.stdout.write(JSON.stringify([base, { ...base, conversion_complete: true }].map((st) => resultOf(st, null).chips)));"""
    without, with_key = _node(js, tmp_path)
    assert with_key == without == [["ok", "해결 2건"]]                      # the counts in the title are not repeated
