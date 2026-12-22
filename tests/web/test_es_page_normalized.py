"""v2.1z-es part A, the page: the framework box of a run that normalised its layout (journal `layout_normalized`)
does not say that the project's structure was not changed; a run without that event reads as before. The page's
own functions run under node (the harness of test_framework_mode_upgrade)."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from .test_framework_mode_upgrade import _CARD, _STUBS, _V, SCRIPT

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _box(up: dict, norm: bool) -> list[str]:
    code = (_STUBS.replace("FIX", "true") + _CARD + "\n" + (f"fwNorm = {json.dumps(norm)};\n")
            + f"setUpgrade({json.dumps(up)});\nsetFwEnd({json.dumps({'state': 'finished', 'success': True})});\n"
            + "console.log(JSON.stringify(upText(fwUp, fwInfo).slice(0, 2)));")
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30, check=True).stdout
    return json.loads(out)


@needs_node
@pytest.mark.parametrize("src", [
    {**_V, "state": "upgraded", "kind": "versions", "ended": "", "built": True},
    {**_V, "state": "upgraded", "kind": "versions", "from_version": "2.0.0", "ended": "", "built": True},
])
def test_versions_box_of_a_normalised_run(src):
    before = " ".join(_box(src, False))
    assert "프로젝트 구조는 바꾸지 않았습니다." in before
    head, body = _box(src, True)
    assert "구조는 바꾸지 않았" not in head + body
    assert "모듈 밖 폴더의 파일을 모듈로 옮긴 것 말고는 프로젝트 구조를 바꾸지 않았습니다." in body


@needs_node
def test_application_box_is_the_same_either_way():
    src = {**_V, "state": "upgraded", "kind": "application", "whole": False, "applications": ["APP/WEB"],
           "ended": "", "built": True}
    assert _box(src, True) == _box(src, False)


def test_the_journal_event_sets_the_mark_and_a_new_run_clears_it():
    row = SCRIPT.split("function journalRow(ev) {", 1)[1].split("\n  }\n", 1)[0]
    assert "if (name === 'layout_normalized' && !fwNorm) { fwNorm = true; renderFramework(); }" in row
    assert "setUpgrade(null); fwEnd = null; setConvertSkipped(null); fwNorm = false;" in SCRIPT
    assert "layout_normalize_undone" not in row.replace("되돌린 실행(layout_normalize_undone)", "")


def _fn(name: str) -> str:
    import re
    m = re.search(r"\n  function " + re.escape(name) + r"\(.*?\n  }\n", SCRIPT, re.DOTALL)
    assert m, name
    return m.group(0)


def _reduced_box(norm: bool, fix: bool, name: str = "Example") -> list[str]:
    code = (f"let fwNorm = {json.dumps(norm)}; let fwRemAlways = false; const FW_REM_ALWAYS = 'REM';\n"
            + _fn("fwHead") + _fn("fwBody")
            + f"console.log(JSON.stringify([fwHead({{name: {json.dumps(name)}, fixLoop: {json.dumps(fix)}}}), "
              f"fwBody({{name: {json.dumps(name)}, fixLoop: {json.dumps(fix)}}})]));")
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30, check=True).stdout
    return json.loads(out)


@needs_node
@pytest.mark.parametrize("fix", [True, False])
@pytest.mark.parametrize("name", ["Example", ""])
def test_reduced_box_of_a_normalised_run(fix, name):
    head, body = _reduced_box(False, fix, name)
    assert "구조 정리" in body and "모듈 밖" not in head        # as before without the event
    head, body = _reduced_box(True, fix, name)
    assert "구조 정리" not in head + body
    assert "모듈 밖 폴더의 파일을 모듈로 옮긴 뒤 JDK 21, Jakarta만 적용합니다." in head
    assert body.startswith("회사 표준 구조로 바꾸는 재구성")


@needs_node
@pytest.mark.parametrize("norm", [True, False])
def test_every_framework_box_text_of_a_normalised_run(norm):
    """Planned, running, finished; upgrade (each state) and reduced: no sentence says the structure was not
    arranged / not changed when the run normalised."""
    states = [{**_V, "state": "planned"},
              {**_V, "state": "upgraded", "kind": "versions"},
              {**_V, "state": "upgraded", "kind": "versions", "from_version": "2.0.0"},
              {**_V, "state": "upgraded", "kind": "application", "whole": False, "applications": ["APP/WEB"]},
              {**_V, "state": "skipped", "reason": "nothing to change"},
              {**_V, "state": "skipped", "reason": "recipes did not run"}]
    stubs = _STUBS.replace("FIX", "true").replace("function fwBody() { return 'REDUCED-BODY'; }", "")
    for src in states:
        for end in (None, {"state": "finished", "success": True}):
            code = (stubs + _fn("fwBody") + _CARD + f"\nfwNorm = {json.dumps(norm)};\nsetUpgrade({json.dumps(src)});\n"
                    + (f"setFwEnd({json.dumps(end)});\n" if end else "")
                    + "console.log(JSON.stringify(upText(fwUp, fwInfo).slice(0, 2)));")
            out = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30,
                                            check=True).stdout)
            text = " ".join(out)
            if norm:
                assert "구조 정리" not in text and "구조는 바꾸지 않았" not in text, (src, end, text)
