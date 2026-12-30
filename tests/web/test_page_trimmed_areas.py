"""The page shows neither advanced settings nor the list of other run files (the admin page serves those)."""
from pathlib import Path

PAGE = (Path(__file__).resolve().parents[2] / "sbmig" / "web" / "static" / "agent.html").read_text(encoding="utf-8")


def test_other_files_are_not_listed_on_the_page():
    assert "그 밖의 파일" not in PAGE and "고급 설정" not in PAGE
    # the notice about a missing result ZIP stays
    assert "변환된 프로젝트 ZIP이 없습니다" in PAGE
