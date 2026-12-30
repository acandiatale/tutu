"""v2.1z-es part A, the page: the framework text of a run that normalised its layout (journal `layout_normalized`)
does not say that the project's structure was not changed; a run without that event reads as before. The page's
own functions run under node (the harness of test_framework_mode_upgrade)."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from .test_agent_page import PURE, SCRIPT, _j, _run
from .test_framework_mode_upgrade import _V, _card

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _box(up: dict, norm: bool) -> list[str]:
    return _card(("up", up), ("end", {"state": "finished", "success": True}), norm=norm)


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


@needs_node
def test_the_journal_event_sets_the_mark_and_an_undone_one_clears_it(tmp_path):
    js = """return data.map((evs) => { const r = newRail('full'); for (const [, e] of evs) railJournal(r, e); return r.moved === true; });"""
    on, off = _j("layout_normalized"), _j("layout_normalize_undone")
    assert _run(tmp_path, js, [[], [on], [on, off]]) == [False, True, False]
    # a new run starts with a new step list; the mark goes with the run's own list into its framework line
    assert "fwLine(st, run.mode, fwCfgName(), !!rail && rail.moved)" in SCRIPT and "run.es = src; run.rail = null;" in SCRIPT


def _reduced_box(norm: bool, fix: bool, name: str = "Example") -> list[str]:
    fw = json.dumps({"name": name, "fixLoop": fix})
    code = PURE + f"fwNorm = {json.dumps(norm)}; console.log(JSON.stringify([fwHead({fw}), fwBody({fw})]));"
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
    for src in states:
        for end in (None, {"state": "finished", "success": True}):
            out = _card(("up", src), ("end", end), norm=norm)
            text = " ".join(out)
            if norm:
                assert "구조 정리" not in text and "구조는 바꾸지 않았" not in text, (src, end, text)
