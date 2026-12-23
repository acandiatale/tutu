"""v2.1z-ed rule 4, the page: a remediation that did not start (`not_started: true` on its node event) is drawn with
the existing 「하지 않음」 look (`.step.skipped`), not with a check mark; 「마무리」 keeps its check mark; the step is
never the current step and never the bar's last finished step. A remediation that ran is drawn as today. A past run
is drawn from the server's own node events (the journal read by `RunManager.events`), so the picture is the same.

The page's own functions are cut out of the page and run under node, as in test_v21zed_page_stop_reason.py."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import sbmig.web

from .test_v21zed_remediation_not_run import REFUSED_OLD, _past_run

PAGE = (Path(sbmig.web.__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
CSS = PAGE.split("<style>", 1)[1].split("</style>", 1)[0]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
REFUSAL = "example refusal: the project cannot be taken"


def _function(name: str) -> str:
    one = re.search(r"\n(  function " + re.escape(name) + r"\([^\n]*\{[^\n]*\})\n", SCRIPT)
    if one and one.group(1).count("{") == one.group(1).count("}"):
        return "\n" + one.group(1) + "\n"
    m = re.search(r"\n  function " + re.escape(name) + r"\(.*?\n  }\n", SCRIPT, re.DOTALL)
    assert m, name
    return m.group(0)


def _line(prefix: str) -> str:
    m = re.search(r"\n(  " + re.escape(prefix) + r"[^\n]*?;)[^\n]*\n", SCRIPT)
    assert m, prefix
    return m.group(1)


HARNESS = r"""
function mkStep(node) {
  const set = new Set();
  const en = { textContent: node };
  return { dataset: { node }, title: '', en,
           classList: { add: (...c) => c.forEach((x) => set.add(x)), remove: (...c) => c.forEach((x) => set.delete(x)),
                        contains: (c) => set.has(c), toggle: (c, on) => { if (on) set.add(c); else set.delete(c); } },
           querySelector: (sel) => (sel === '.en' ? en : null),
           classes: () => [...set].sort() };
}
let order = [];
function match(s, sel) {
  const m = /^\.step(?:\[data-(node|phase)="([^"]+)"\])?((?::not\(\.[\w-]+\))*)$/.exec(sel);
  if (!m) throw new Error('selector not supported: ' + sel);
  if (m[1] && s.dataset[m[1]] !== m[2]) return false;
  for (const n of (m[3].match(/:not\(\.([\w-]+)\)/g) || [])) if (s.classList.contains(n.slice(6, -1))) return false;
  return true;
}
const els = { railnote: { textContent: '' },
              rail: { querySelector: (sel) => order.find((s) => match(s, sel)) || null,
                      querySelectorAll: (sel) => order.filter((s) => match(s, sel)),
                      set innerHTML(v) { order = []; },
                      insertAdjacentHTML(where, html) { order.push(mkStep(/data-node="([^"]+)"/.exec(html)[1])); },
                      get lastElementChild() { return order[order.length - 1]; } } };
const $ = (id) => els[id];
function stepHtml(node) { return `<div data-node="${node}"></div>`; }
function placeSkipped() {} function setPodWait() {} function readyText() { return 'READY'; } function jobStep() {}
function toneRailNote() {} function abortNoteText() { return 'ABORT'; }
const loaded = []; function loadRemediation(id) { loaded.push(id); }
const FLOW_FULL = 'full', FLOW_REM = 'remediation', FIXED = ['intake', 'analyze', 'plan'], REM_STEPS = ['intake', 'remediation', 'finalize'];
let runFlow = FLOW_FULL, railFlow = FLOW_FULL, queueText = '', current = 'run-1';
let convFailed = false, verifyFailed = false, convDone = null, buildPassed = null;
let abortNote = '', abortKind = '', abortRaw = '', stopAsked = false, stopNoteKo = '';
let abortWait = false, lastState = 'finished';
const STOP_NOTE = 'STOP';
__FUNCS__
function snap() {
  const steps = railSteps(); let last = -1;
  steps.forEach((n, i) => { if (['done', 'failed', 'stopped', 'refused', 'buildwarn'].some((c) => n.classList.contains(c))) last = i; });
  const by = (n) => order.find((s) => s.dataset.node === n);
  const rem = by('remediation');
  return { finalize: by('finalize').classes(), remediation: rem ? rem.classes() : null, en: rem ? rem.en.textContent : null,
           title: rem ? rem.title : null, current: (steps.find((s) => s.classList.contains('current')) || {dataset: {}}).dataset.node || null,
           last: last >= 0 ? steps[last].dataset.node : null, loaded: loaded.length };
}
const out = [];
resetRail(FLOW_FULL);
for (const ev of EVENTS) onNode(ev);
out.push(snap());
process.stdout.write(JSON.stringify(out));
"""


def _script(events: list[dict], more: str = "") -> str:
    funcs = "\n".join(_function(n) for n in ("railSteps", "engineSeen", "isStopReason", "isInternalReason", "setCurrent",
                                              "onNode", "markNotRun", "resetRail", "liveState", "remStep"))
    return (HARNESS.replace("__FUNCS__", funcs).replace("EVENTS", json.dumps(events))
            .replace("out.push(snap());", more + "\nout.push(snap());"))


def _node(js: str, tmp_path: Path) -> dict:
    f = tmp_path / "run.js"
    f.write_text(js, encoding="utf-8")
    p = subprocess.run([NODE, str(f)], capture_output=True, text=True, timeout=60, encoding="utf-8", check=False)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)[0]


def _run(events: list[dict], tmp_path: Path) -> dict:
    return _node(_script(events), tmp_path)


REFUSED = [{"node": "intake", "update": {"phase": "intake", "aborted": REFUSAL}},
           {"node": "finalize", "update": {"phase": None}},
           {"node": "remediation", "update": {"phase": None, "not_started": True}}]
NOT_RUN = {"finalize": ["done"], "remediation": ["skipped"], "en": "하지 않음",
           "title": "이번 실행에서는 취약점 조치를 시작하지 않았습니다", "current": None, "last": "finalize", "loaded": 0}


@needs_node
def test_refused_run_draws_the_remediation_as_not_done(tmp_path):
    assert _run(REFUSED, tmp_path) == NOT_RUN


@needs_node
def test_a_run_whose_remediation_ran_is_drawn_as_today(tmp_path):
    ran = [{"node": "intake", "update": {"phase": "intake"}}, {"node": "finalize", "update": {"phase": None}},
           {"node": "remediation", "update": {"phase": None, "remediation": {"status": "SUCCEEDED", "reason": ""}}}]
    got = _run(ran, tmp_path)
    assert got["remediation"] == ["done"] and got["en"] == "remediation" and got["title"] == ""
    assert got["last"] == "remediation" and got["loaded"] == 1


@needs_node
def test_a_stopped_remediation_flow_node_is_drawn_as_today(tmp_path):
    """An aborted remediation node (the remediation-only flow's stop) keeps its stop mark even with the field."""
    ev = [{"node": "intake", "update": {"phase": "intake"}},
          {"node": "remediation", "update": {"phase": None, "aborted": "stopped by user (stop.request)", "not_started": True}}]
    got = _run(ev, tmp_path)
    assert got["remediation"] == ["stopped"] and got["en"] == "remediation"


RAN = [{"node": "intake", "update": {"phase": "intake"}}, {"node": "finalize", "update": {"phase": None}}]


@needs_node
def test_a_skipped_remediation_node_is_drawn_as_not_done(tmp_path):
    """The scan settings are missing: the node ran, the remediation did not (`status: skipped`, no `not_started`)."""
    got = _run([*RAN, {"node": "remediation", "update": {"phase": None, "remediation": {"status": "skipped", "reason": "not_ready"}}}], tmp_path)
    assert got == NOT_RUN


@needs_node
def test_the_skip_line_of_the_journal_draws_it_before_and_after_the_node(tmp_path):
    """A pod's run or a past run: the node event tells nothing, the journal line does. The other flow keeps its refusal mark."""
    block = re.search(r"\n    if \(name === 'remediation_skipped'.*?\n    }\n", SCRIPT, re.DOTALL).group(0)
    skip = "function skipLine() { const name = 'remediation_skipped', REM_RUNNING_NOTE = 'RUNNING';" + block + "}\n"
    node = {"node": "remediation", "update": {"phase": None}}
    for order in ("skipLine(); onNode(NODE);", "onNode(NODE); skipLine();"):
        js = _script(RAN, skip + "$('railnote').textContent = 'RUNNING'; " + order.replace("NODE", json.dumps(node))
                     + " if ($('railnote').textContent) throw new Error('note left');")
        got = _node(js, tmp_path)
        assert {k: v for k, v in got.items() if k != "loaded"} == {k: v for k, v in NOT_RUN.items() if k != "loaded"}, order
    js = _script(RAN, skip + "railFlow = FLOW_REM; skipLine();")
    assert _node(js, tmp_path)["remediation"] is None


@needs_node
def test_past_run_rebuilt_from_the_journal_draws_the_same_picture(tmp_path):
    """The node events the server builds from a stored journal (here one written before the field existed)."""
    events = _past_run(tmp_path, REFUSED_OLD)
    assert _run(events, tmp_path) == NOT_RUN


def test_the_not_done_look_is_the_existing_skipped_look():
    assert ".rail .step.skipped .dot { border-style: dashed;" in CSS
    on_node = _function("onNode")
    assert "if (notRun) markNotRun(el); else el.classList.add(kind);" in on_node
    assert ":not(.buildwarn):not(.skipped)')" in on_node            # never taken as the running remediation
    assert "textContent = '하지 않음'" in _function("markNotRun") and "innerHTML" not in _function("markNotRun")
