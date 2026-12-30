"""v2.1z-ei, the main page (`sbmig/web/static/agent.html`): with the registry of registrants on, each signed-on person
sees only the runs they registered. The page shows the server's Korean sentence when the registry cannot be reached
(503 `registry_unavailable`) or the person is unknown (403 `no_person`) where the person looks, and a run address that
is not the person's (404 `{"error": "unknown run"}`, the guard's one answer) is said once in Korean and closed.

The page's own functions are cut out of the file and run under node; what they hand on is recorded."""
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

HOSTILE = "<img src=x onerror=alert(1)>"
NO_PERSON_KO = "로그인한 사용자를 확인하지 못했습니다. 관리자에게 문의해 주시기 바랍니다."
DOWN_KO = "등록자 정보를 확인하지 못했습니다. 잠시 뒤에 다시 시도해 주시기 바랍니다."
NOT_YOURS_KO = "열 수 없는 실행입니다. 없는 실행이거나 다른 사람이 등록한 실행입니다. 왼쪽 목록에서 골라 주세요."


def _function(name: str) -> str:
    one = re.search(r"\n(  function " + re.escape(name) + r"\([^\n]*\{[^\n]*\})\n", SCRIPT)
    if one and one.group(1).count("{") == one.group(1).count("}"):
        return "\n" + one.group(1) + "\n"
    m = re.search(r"\n  (?:async )?function " + re.escape(name) + r"\(.*?\n  }\n", SCRIPT, re.DOTALL)
    assert m, name
    return m.group(0)


def test_korean_wording_is_the_contract_one() -> None:
    assert f"const NO_PERSON_KO = '{NO_PERSON_KO}';" in SCRIPT
    assert f"const REGISTRY_DOWN_KO = '{DOWN_KO}';" in SCRIPT


def test_upload_refusal_is_checked_before_the_old_handling() -> None:
    body = _function("uploadError")
    assert "if (refused) return { text: refused, next: 'retry' };" in body
    assert body.index("const refused = refusalKo(r, d);") < body.index("status === 401 || status === 403")


def _node(tmp_path: Path, js: str):
    f = tmp_path / "run.js"
    f.write_text(PURE + js, encoding="utf-8")
    p = subprocess.run([NODE, str(f)], capture_output=True, text=True, timeout=60, encoding="utf-8", check=False)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


# ---------------------------------------------------------------- the list, run under node
RUN = {"run_id": "demo-1", "state": "finished"}


def _run_list(tmp_path: Path, answers: list[dict]) -> list:
    """What `fetchRuns` hands to `drawRuns` for each answer; [] when the list stays as it is."""
    return _node(tmp_path, """
const RUNS_DAYS = 3, cur = null; let runsAll = false, runsSeq = 0, drawn = [], ANSWER = null;
function setParallel() {} function drawRuns(...a) { drawn.push(a); }
async function fetch() { return { status: ANSWER.status, ok: ANSWER.status < 300, json: async () => ANSWER.body }; }
""" + _function("fetchRuns") + f"""
(async () => {{ const out = []; for (ANSWER of {json.dumps(answers)}) {{ drawn = []; await fetchRuns(); out.push(drawn); }}
  process.stdout.write(JSON.stringify(out)); }})();""")


@needs_node
def test_without_the_new_keys_the_list_is_as_today(tmp_path):
    assert _run_list(tmp_path, [{"status": 200, "body": {"runs": [RUN], "hidden": 0}},
                                {"status": 200, "body": {"runs": [], "hidden": 2}}]) == [[[[RUN], 0, ""]], [[[], 2, ""]]]


@needs_node
def test_registry_down_shows_the_servers_sentence_in_the_list_and_the_next_poll_clears_it(tmp_path):
    down = {"status": 503, "body": {"code": "registry_unavailable", "message_ko": "서버 문장 " + HOSTILE}}
    ok = {"status": 200, "body": {"runs": [RUN], "hidden": 0, "person": "person-a"}}
    assert _run_list(tmp_path, [ok, down, ok]) == [[[[RUN], 0, ""]], [[[], 0, "서버 문장 " + HOSTILE]], [[[RUN], 0, ""]]]
    # the sentence goes in as text
    assert "el('li', 'empty', refused ||" in _function("drawRuns")


@needs_node
def test_registry_down_without_message_ko_falls_back_to_the_contract_sentence(tmp_path):
    out = _run_list(tmp_path, [{"status": 503, "body": {"code": "registry_unavailable"}},
                               {"status": 503, "body": {"code": "registry_unavailable", "message_ko": "  "}}])
    assert out == [[[[], 0, DOWN_KO]]] * 2


@needs_node
def test_other_503_and_other_403_say_nothing(tmp_path):
    assert _run_list(tmp_path, [{"status": 503, "body": {"error": "x"}}, {"status": 403, "body": {"error": "local only"}}]) == [[], []]


@needs_node
def test_no_person_shows_the_korean_sentence(tmp_path):
    [drawn] = _run_list(tmp_path, [{"status": 403, "body": {"code": "no_person", "sso": True}}])
    assert drawn == [[[], 0, NO_PERSON_KO]]


# ---------------------------------------------------------------- a run address, run under node
UNKNOWN = {"status": 404, "body": {"error": "unknown run"}}


def _open(tmp_path: Path, answer: dict, *, seen: bool = False, gone: int = 0) -> list:
    """What the page does with the answer about a run whose stream was refused."""
    return _node(tmp_path, """
const RETRY_GONE = 3, did = [];
const dead = (run, text) => did.push(['dead', text]), retryLater = (run, why) => did.push(['retry', why]), follow = () => did.push(['follow']);
async function fetch(url) { did.push(url); return { status: A.status, ok: A.status < 300, json: async () => A.body }; }
""" + _function("probe") + f"""
const A = {json.dumps(answer)}, run = {{ id: 'R1', gen: 1, gone: {gone}, st: {json.dumps({"state": "running"} if seen else None)} }};
(async () => {{ await probe(run, 1, 'LOST'); await probe(run, 0, 'LOST'); process.stdout.write(JSON.stringify(did)); }})();""")


@needs_node
def test_a_colleagues_link_is_said_once_and_the_list_comes_back(tmp_path):
    for seen in (False, True):                       # the first look and the probe of a retry
        got = _open(tmp_path, UNKNOWN, seen=seen)
        assert got == ["/api/runs/R1", ["dead", NOT_YOURS_KO], "/api/runs/R1"]          # no retry; a late answer is dropped
    dead = _function("dead")
    assert "leave(run);" in dead and "run.said = text;" in dead and "loadRuns();" in dead


@needs_node
def test_an_unknown_run_on_a_server_without_the_registry_is_not_called_someone_elses(tmp_path):
    # the app's own 404 for GET /api/runs/<id> carries the status dict, not {"error": "unknown run"}
    answer = {"status": 404, "body": {"exists": False, "state": "unknown"}}
    gone = ["dead", "서버에서 이 실행을 찾지 못했습니다. 왼쪽 목록에서 확인해 주세요."]
    assert _open(tmp_path, answer)[1] == gone and _open(tmp_path, answer, seen=True, gone=2)[1] == gone
    assert _open(tmp_path, answer, seen=True)[1] == ["retry", "LOST"]


@needs_node
def test_registry_down_on_a_run_address_says_so_and_retries(tmp_path):
    body = {"code": "registry_unavailable"}
    assert _open(tmp_path, {"status": 503, "body": body})[1] == ["retry", DOWN_KO]
    assert _open(tmp_path, {"status": 503, "body": {**body, "message_ko": "서버 문장"}}, seen=True)[1] == ["retry", "서버 문장"]


@needs_node
def test_no_person_on_a_run_address(tmp_path):
    assert _open(tmp_path, {"status": 403, "body": {"code": "no_person", "sso": True}})[1] == ["dead", NO_PERSON_KO]
