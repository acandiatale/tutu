"""The framework line of a finished run whose conversion was chosen and not done (docs/INTERFACES.md "v2.1z-dq" part 4): it says
so and why, in place of the plain reduced-scope sentence. The page's own functions run under node."""
from __future__ import annotations

from pathlib import Path

import pytest

from .test_agent_page import _run, needs_node

REDUCED = "Example 프레임워크는 JDK 21, Jakarta만 적용합니다."
SKIP_HEAD = "사내 규정으로 전환을 선택했지만 전환하지 않았습니다."


def _line(tmp_path: Path, skip: dict, **st) -> str:
    st = {"state": "finished", "flow": "full", "success": False, "exit_code": 2, "framework": {"name": "Example", "scope": "jdk-jakarta"},
          "conversion_skipped": skip, **st}
    return _run(tmp_path, "return fwOutcome(data, 'Example', false);", st)


@needs_node
@pytest.mark.parametrize("reason,why", [
    ("nothing to convert", "이 프로젝트에는 Example 프레임워크의 서비스 XML과 SQL 파일이 없고, 서버 설정에 따라 전환하지 않았습니다."),
    ("nothing readable", "이 프로젝트에는 읽을 수 있는 Example 프레임워크의 서비스 XML과 SQL 파일이 없고, 서버 설정에 따라 "
                         "전환하지 않았습니다."),
    ("carry off", "이 프로젝트에는 Example 프레임워크의 서비스 XML과 SQL 파일이 없고, 서버 설정에 따라 전환하지 않았습니다."),
    ("nothing to carry", "이 프로젝트에는 옮길 자바 소스와 화면 파일이 없어 전환하지 않았습니다."),
])
def test_a_chosen_and_skipped_conversion_replaces_the_reduced_notice(tmp_path, reason, why):
    skip = {"reason": reason, "chosen": True}
    assert _line(tmp_path, skip, conversion_complete=True) == (
        f"{SKIP_HEAD} {why} 올린 그대로 두고 JDK 21, Jakarta만 적용하는 방법으로 진행했습니다.")
    # the reduced way was not applied either: only the head
    assert _line(tmp_path, skip) == SKIP_HEAD


@needs_node
def test_an_unchosen_skip_a_dry_run_or_an_unknown_reason_keeps_the_reduced_notice(tmp_path):
    for skip in ({"reason": "nothing to convert", "chosen": False}, {"reason": "dry_run", "chosen": True},
                 {"reason": "who knows", "chosen": True}, {"reason": "nothing to convert"}):
        assert _line(tmp_path, skip) == REDUCED, skip
