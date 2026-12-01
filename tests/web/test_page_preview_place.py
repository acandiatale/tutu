"""Where the run report preview sits in the result card (user, 2026-12-01: "마이그레이션 보고서 미리보기는 마이그레이션
보고서 받기, 프로젝트 받기 아래에 펼칠 수 있도록"). The preview `<details id="preview">` comes right after the download
buttons `#maindl` (only the no-ZIP note `#otherfiles`, empty in the usual case, between them) and before the
remediation block `#remed`; it stays closed until the reader opens it. A remediation-only run hides `#maindl`, so
`showResult` moves the note and the preview after the remediation block, where the preview was before. Each report's
preview thus sits under its own download buttons. Static checks on the page source, like `test_page_code_diff.py`."""
from __future__ import annotations

import re
from pathlib import Path

import sbmig.web

PAGE = (Path(sbmig.web.__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
STYLE = PAGE.split("<style>", 1)[1].split("</style>", 1)[0]


def _ids_in_card() -> list[str]:
    card = PAGE[PAGE.index('<section class="card result" id="resultcard"'):]
    card = card[:card.index("</section>")]
    # the direct children of the card: lines indented by four spaces
    return re.findall(r'\n    <(?:div|details)\b[^>]*\bid="([^"]+)"', card)


def test_preview_comes_right_after_the_download_buttons_and_before_the_remediation() -> None:
    ids = _ids_in_card()
    i = ids.index("maindl")
    assert ids[i:i + 4] == ["maindl", "otherfiles", "preview", "remed"], ids
    assert ids[-1] == "cdblock"                                    # nothing is left at the old place
    between = PAGE[PAGE.index('id="maindl"'):PAGE.index('<details class="preview" id="preview" hidden>')]
    between = between[between.index('<div class="otherfiles" id="otherfiles"></div>'):]
    assert re.fullmatch(r'<div class="otherfiles" id="otherfiles"></div>\s*<!--[^\n]*-->\s*', between), between


def test_preview_stays_closed_until_opened() -> None:
    assert '<details class="preview" id="preview" hidden>' in PAGE        # no open attribute
    assert "$('preview').open = " not in SCRIPT and "$('preview').open=" not in SCRIPT


def test_placement_follows_the_flow_and_an_empty_note_leaves_no_gap() -> None:
    assert "(remOnly ? $('remed') : $('maindl')).after($('otherfiles'), $('preview'));" in SCRIPT
    assert "$('remed').before($('otherfiles'))" not in SCRIPT
    assert ".otherfiles:empty { display: none; }" in STYLE


def test_comment_above_the_preview_says_where_it_is() -> None:
    at = PAGE.index('<details class="preview" id="preview" hidden>')
    comment = PAGE[PAGE.rindex("<!--", 0, at):at]
    assert "보고서 받기, 변환된 프로젝트 받기 버튼 바로 아래" in comment
    assert "\n" not in comment.strip()
    assert not re.search(r"[—→]|\bv\d+\.\d|\d{4}-\d{2}-\d{2}|\*\*", comment)
