"""2026-11-11: a finished migration whose build pod chained a vulnerability remediation shows its outcome on the page
(the `remediation` graph node and `/api/remediations/<run id>`; 404: none). Static checks on the page source, like
`test_page_queue.py`; the steps and the result are run by node in `test_agent_page.py`."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import sbmig.web

PAGE = (Path(__file__).resolve().parents[2] / "sbmig" / "web" / "static" / "agent.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _function(name: str) -> str:
    m = re.search(r"\n  (?:async )?function " + name + r"\(.*?\n  }\n", SCRIPT, re.S)
    assert m, name
    return m.group(0)


def test_rail_knows_the_remediation_node() -> None:
    assert "remediation: '취약점 조치'" in SCRIPT
    # driven by the build pod's journal lines: graph_node (start) and the node event of graph_node_end
    assert "name === 'graph_node' && ev.node === 'remediation'" in SCRIPT
    # runs that never emit the node never get the step
    assert ": ['intake', 'analyze', 'plan', 'phase', 'finalize'];" in _function("newRail")


def test_state_is_fetched_per_run_and_none_on_404() -> None:
    load = _function("loadRemediation")
    assert "/api/remediations/${encodeURIComponent(run.id)}" in load and "if (r.ok) rem = await r.json();" in load
    assert "if (run.gen !== gen) return;" in load                      # an answer for a run the user left is dropped
    assert "run.rem = rem && rem.status ? rem : null;" in load
    assert "if (st.state === 'finished') loadRemediation(run);" in _function("onStatus")


def test_status_labels_and_counts() -> None:
    for status, label in (("QUEUED", "대기"), ("RUNNING", "진행 중"),
                          ("AWAITING_CONFIRMATION", "업로드 확인 대기"), ("STOPPED", "중지됨"), ("INTERRUPTED", "중단됨"),
                          ("SUCCEEDED", "조치 완료"), ("INCOMPLETE", "일부만 조치됨"), ("FAILED", "실패")):
        assert f"{status}: '{label}'" in SCRIPT, status
    # the two count chips come from remCountChips: library counts, and the old finding counts for an older state
    assert "remCountChips(rem.counts || {})" in _function("resultOf")
    chips = _function("remCountChips")
    for token in ("c.baseline_libraries", "c.final_libraries", "c.fixed_libraries", "c.changed_libraries",
                  "c.baseline_findings", "c.final_findings", "c.proposals_applied"):
        assert token in chips, token


def test_resuming_state_polls() -> None:
    assert "if (run.rem && remActive(run.rem)) run.remPoll = setTimeout(" in _function("loadRemediation")
    assert "clearTimeout(run.remPoll);" in _function("leave")
    assert "jobActive(st.resume_job)" in SCRIPT.split("function remActive(st) {", 1)[1].split("\n", 1)[0]


def test_no_control_labelled_resume_jargon() -> None:
    assert "재개" not in PAGE                                                  # the user did not know the word
    assert not re.search(r">\s*재개\s*<", PAGE)


# ---- v2.1z-ba: the approval step of the remediation is removed

ADMIN = (Path(sbmig.web.__file__).parent / "static" / "admin.html").read_text(encoding="utf-8")


def test_no_approval_request_or_list_is_left() -> None:
    assert "/approvals" not in SCRIPT and "/proposals" not in SCRIPT
    for gone in ("approvalsView", "decidedView", "submitDecisions", "proposalRow", "groupBox", "rem.sel", "propKey",
                 "pending_approvals", "KIND_KO", "RISK_KO", "ORIGIN_KO", "class=\"selbar\"", ".selbar", ".pgroup", ".prop ",
                 "pre.diff", ".confirm {"):
        assert gone not in PAGE, gone
    # the word 승인 (remediation approval) is gone from both pages
    assert "승인" not in PAGE and "승인" not in ADMIN


def test_an_old_waiting_state_is_shown_as_ended() -> None:
    # compared with the literal value: the server-side constant may disappear
    assert "const LEGACY_WAITING = 'AWAITING_APPROVAL';" in SCRIPT
    assert "const LEGACY_WAITING_KO = '조치 미완료';" in SCRIPT
    assert "'이 실행의 취약점 조치는 끝나지 않았습니다. 프로젝트를 다시 올리면 끝까지 진행합니다.'" in SCRIPT
    assert "[LEGACY_WAITING]: LEGACY_WAITING_KO" in SCRIPT
    assert "if (rem.status === LEGACY_WAITING) notes.push(LEGACY_WAITING_NOTE);" in _function("resultOf")
    # not active: no polling. The list adds nothing after the migration's outcome
    assert "LEGACY_WAITING" not in SCRIPT.split("function remActive(st) {", 1)[1].split("\n", 1)[0]
    assert "LEGACY_WAITING" not in SCRIPT.split("const REM_SHORT =", 1)[1].split("};", 1)[0]
    # the admin page: the same neutral word
    assert "awaiting_approval: ['', '조치 미완료']" in ADMIN


@needs_node
def test_count_chips_count_libraries_and_keep_the_old_chips_for_an_old_state(tmp_path):
    states = [
        # a complete rescan: 7 vulnerable libraries before, 2 after, 5 fixed
        {"baseline_libraries": 7, "changed_libraries": 6, "final_libraries": 2, "fixed_libraries": 5,
         "baseline_findings": 20, "final_findings": 4, "proposals_applied": 9},
        # no complete rescan yet: no final count, the changed libraries instead of fixed ones
        {"baseline_libraries": 7, "changed_libraries": 3, "baseline_findings": 20, "proposals_applied": 4},
        # a complete rescan with nothing fixed: one chip only
        {"baseline_libraries": 4, "changed_libraries": 2, "final_libraries": 4, "fixed_libraries": 0,
         "baseline_findings": 6, "final_findings": 6, "proposals_applied": 2},
        # a state saved by an older version: the two old chips exactly
        {"baseline_findings": 20, "final_findings": 4, "proposals_applied": 9},
        {"baseline_findings": 20, "proposals_applied": 0},
        {},
    ]
    js = tmp_path / "chips.js"
    js.write_text(_function("remCountChips") + "\nconst states = " + json.dumps(states) + ";\n"
                  "process.stdout.write(JSON.stringify(states.map(remCountChips)));\n", encoding="utf-8")
    p = subprocess.run([NODE, str(js)], check=False, capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == [
        [["chip", "취약 라이브러리 7개 → 2개"], ["chip ok", "조치 완료 5개"]],
        [["chip", "취약 라이브러리 7개 → 검사 전"], ["chip ok", "버전 변경 3개"]],
        [["chip", "취약 라이브러리 4개 → 4개"]],
        [["chip", "취약점 20건 → 4건"], ["chip ok", "적용 9건"]],
        [["chip", "취약점 20건 → 검사 전"]],
        [],
    ]
