"""The hand-over page is generated from docs/handover/HANDOVER.md: the page is current, what the document names exists,
and the generator (scripts/handbook/build_handover.py) refuses markdown it does not support."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from tests.docs.doc_checks import _LINK, _SKIP_CHARS, _tokens
from tests.docs.test_agent_doc import LOCAL_FILES

REPO = Path(__file__).resolve().parents[2]
MD = REPO / "docs/handover/HANDOVER.md"
PAGE = REPO / "docs/handover/handover.html"
TOP_LEVEL = ("sbmig/", "config/", "knowledge/", "deploy/", "docs/", "agent-doc/", "scripts/", "tests/", "fixtures/")
MAX_LINES = 650
MAX_BYTES = 64_000

needs_md = pytest.mark.skipif(not MD.is_file(), reason="docs/handover/HANDOVER.md is not written yet")
needs_page = pytest.mark.skipif(not (MD.is_file() and PAGE.is_file()), reason="docs/handover/handover.html is not built yet")


def _builder():
    spec = importlib.util.spec_from_file_location("build_handover", REPO / "scripts/handbook/build_handover.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


B = _builder()


def _flow_lines(text: str) -> list[str]:
    blocks = re.findall(r"^```flow[ \t]*\n(.*?)^```", text, flags=re.S | re.M)
    return [line for block in blocks for line in block.splitlines() if line.strip()]


def _missing_paths(tokens: list[str]) -> list[str]:
    missing = set()
    for tok in tokens:
        t = tok.strip()
        if not t.startswith(TOP_LEVEL) or any(c in _SKIP_CHARS for c in t):
            continue                                                    # a placeholder or a glob is not one path
        path = re.sub(r"(\.\w+):.*$", r"\1", t).rstrip("/")             # `file.py:function` names the file
        if path not in LOCAL_FILES and not (REPO / path).exists():
            missing.add(tok)
    return sorted(missing)


# ---- the real document

@needs_page
def test_the_page_is_current():
    assert PAGE.read_text(encoding="utf-8") == B.render(MD.read_text(encoding="utf-8")), (
        "docs/handover/HANDOVER.md changed: run python scripts/handbook/build_handover.py")


@needs_md
def test_the_document_builds_and_has_a_shortcut_to_the_warnings():
    assert 'class="towarn"' in B.render(MD.read_text(encoding="utf-8"))


@needs_md
def test_relative_links_resolve():
    # the page this generator writes is checked by test_the_page_is_current, so a link to it may come first
    targets = {t: (MD.parent / t).resolve() for t in _LINK.findall(MD.read_text(encoding="utf-8"))}
    bad = [t for t, path in targets.items() if not path.exists() and path != PAGE]
    assert not bad, f"broken relative links: {sorted(set(bad))}"


@needs_md
def test_backticked_and_flow_paths_exist():
    text = MD.read_text(encoding="utf-8")
    # a code place may name a function after the file (`file.py function`): the first word is the path
    places = [p.split()[0] for line in _flow_lines(text) if line.count(" | ") == 2
              for p in re.split(r",\s+", line.split(" | ")[2].replace("`", "").strip()) if p.strip()]
    missing = _missing_paths(_tokens(text) + places)
    assert not missing, f"repo paths that do not exist: {missing}"


@needs_md
def test_flow_lines_have_two_or_three_fields():
    lines = _flow_lines(MD.read_text(encoding="utf-8"))
    assert lines, "the document has no flow block"
    bad = [line for line in lines if len(line.split(" | ")) not in (2, 3)]
    assert not bad, f"flow lines without 2 or 3 fields: {bad}"


@needs_md
def test_the_document_stays_within_its_size():
    data = MD.read_bytes()
    lines = len(data.splitlines())
    assert lines <= MAX_LINES and len(data) <= MAX_BYTES, f"{lines} lines / {len(data)} bytes"


# ---- the generator

HEAD = "# T\n\n## 1. S\n\n"                       # the text under test starts on line 5


def _body(md: str) -> str:
    return B.render(HEAD + md + "\n").split("<main>")[1].split("</main>")[0]


@pytest.mark.parametrize("md, line, words", [
    ("a <b>x</b>", 5, "raw HTML"),
    ("one\ntwo <br> three", 6, "raw HTML"),
    ("- a\n- b <i>c</i>", 6, "raw HTML"),
    ("> **주의** a\n> <hr>", 6, "raw HTML"),
    ("```java\nx\n```", 5, "info string"),
    ("```\nx\n```", 5, "info string"),
    ("```text\nx", 5, "not closed"),
    ("| a | b |\n|---|---|\n| 1 | 2 |\n| 1 |", 8, "cells"),
    ("| a | b |\n|---|\n| 1 | 2 |", 6, "cells"),
    ("```flow\na | b\nonly a name\n```", 7, "2 or 3 fields"),
    ("```flow\na | b | c | d\n```", 6, "2 or 3 fields"),
    ("- a\n  - b\n    - c", 7, "two levels"),
    ("1. a\n  - b", 6, "needs 3 spaces"),
    ("> just a quote", 5, "blockquote"),
    ("![x](y.png)", 5, "image"),
    ("[x](https://example.com)", 5, "relative"),
    ("a[^1]", 5, "footnote"),
    ("an *emphasis*", 5, "single *"),
    ("**이름(값)**은 다릅니다", 5, "plain **"),
    ("`open", 5, "inline code"),
    ("a\n\n---", 7, "horizontal rule"),
    ("#### deep", 5, "heading"),
    ("## 3. skipped", 5, "expected 2"),
    ("[x](#nowhere)", 5, "anchor"),
])
def test_unsupported_markdown_names_its_line(md, line, words):
    with pytest.raises(B.HandoverError) as e:
        B.render(HEAD + md + "\n")
    assert e.value.line == line and words in str(e.value) and f"line {line}:" in str(e.value)


def test_a_flow_block_becomes_numbered_steps():
    out = _body("```flow\n접수 | ZIP을 <받습니다>\n\n빌드 | 돌립니다 | sbmig/a.py, `sbmig/b.py:run`\n```")
    assert out.count("<li>") == 2 and '<ol class="flow">' in out
    assert '<span class="name">접수</span></div><div class="what">ZIP을 &lt;받습니다&gt;</div>' in out
    assert '<code class="chip">sbmig/a.py</code><code class="chip">sbmig/b.py:run</code>' in out


@pytest.mark.parametrize("word, cls", [("주의", "warn"), ("참고", "note"), ("먼저", "first")])
def test_a_callout_is_marked_by_its_kind(word, cls):
    out = _body(f"> **{word}** one\n> two\n>\n> - item")
    assert f'<aside class="callout {cls}"><b class="kind">{word}</b><div><p>one\ntwo</p><ul><li>item</li></ul></div>' in out


def test_a_table_keeps_code_and_links():
    out = _body("| a | b |\n|---|--:|\n| `x<y` | [**d**](../a.md) |")
    assert "<th>a</th>" in out and "<td><code>x&lt;y</code></td>" in out
    assert '<td class="r"><a href="../a.md"><strong>d</strong></a></td>' in out


def test_lists_nest_two_levels_and_keep_their_start_number():
    out = _body("- a\n  more\n  1. b\n  2. c\n- d\n\ntext\n\n3. e\n4. f")
    assert "<ul><li>a\nmore<ol><li>b</li>\n<li>c</li></ol></li>\n<li>d</li></ul>" in out
    assert '<ol start="3"><li>e</li>\n<li>f</li></ol>' in out


def test_text_is_escaped_everywhere():
    evil = "<script>alert(1)</script>"
    page = B.render(f"# T `{evil}`\n\n> lead `{evil}`\n\n## 1. S `{evil}`\n\n`{evil}` & a < b\n\n```text\n{evil}\n```\n\n"
                    f"```flow\n{evil} | {evil} | {evil}\n```\n")
    assert evil not in page and page.count("<script>") == 1 and "&amp; a &lt; b" in page


def test_an_anchor_follows_the_heading_like_on_the_git_page():
    page = B.render("# T\n\n## 1. 코드 지도: 어디를 `먼저`\n\n[x](#1-코드-지도-어디를-먼저) [y](#작은-제목)\n\n### 작은 제목\n")
    assert '<section class="sec" id="1-코드-지도-어디를-먼저">' in page and '<h3 id="작은-제목">' in page


def test_the_page_is_one_offline_file_whose_script_reads_no_markup():
    page = B.render("# T\n\n## 1. 주의할 곳\n\ntext\n\n## 2. b\n\ntext\n")
    assert not any(k in page for k in ("<link ", " src=", "@import", "url(", "http://", "https://"))
    assert "innerHTML" not in page and "insertAdjacentHTML" not in page
    assert "[hidden]{display:none!important}" in page and 'class="towarn" href="#1-주의할-곳"' in page
    ids = re.findall(r' id="([^"]+)"', page)
    assert len(ids) == len(set(ids)) and set(re.findall(r'href="#([^"]+)"', page)) <= set(ids)


def test_check_tells_a_stale_page_from_a_current_one(tmp_path):
    src, out = tmp_path / "a.md", tmp_path / "a.html"
    src.write_text(HEAD + "one\n", encoding="utf-8")
    args = ["--src", str(src), "--out", str(out)]
    assert B.main([*args, "--check"]) == 1 and B.main(args) == 0 and B.main([*args, "--check"]) == 0
    first = out.read_bytes()
    assert B.main(args) == 0 and out.read_bytes() == first
    src.write_text(HEAD + "two\n", encoding="utf-8")
    assert B.main([*args, "--check"]) == 1
