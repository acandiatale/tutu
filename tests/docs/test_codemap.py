"""The code map page is generated from the workflow documents and must be current."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _builder():
    spec = importlib.util.spec_from_file_location("build_codemap", ROOT / "scripts/codemap/build_codemap.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_code_map_is_current():
    b = _builder()
    page = (ROOT / b.OUT).read_text(encoding="utf-8")
    assert page == b.render(ROOT), "docs/workflow changed: run python scripts/codemap/build_codemap.py"


def test_the_code_map_is_one_offline_file_and_its_links_have_targets():
    b = _builder()
    page = b.render(ROOT)
    assert not any(k in page for k in ("<link", " src=", "@import")) and not re.findall(r"url\((?!#)", page)
    ids = re.findall(r' id="([^"]+)"', page)
    assert len(ids) == len(set(ids))
    assert set(re.findall(r'href="#([^"]+)"', page)) <= set(ids)
    # the one link that leaves the page: the hand-over page beside it
    assert re.findall(r'href="(?!#)([^"]*)"', page) == ["../handover/handover.html"]


def test_the_page_starts_with_a_guide_and_shows_what_its_shapes_mean():
    b = _builder()
    page = b.render(ROOT)
    assert page.index('id="start"') < page.index('id="paths"') < page.index('class="keys"') < page.index('<svg class="flow"')
    assert {n[3] for f in b.FLOWS for n in f[3][0]} == {"start", "step", "dec", "bad", "ok"}      # each has a key above
    assert page.count('id="colors"') == 1 and page.index('id="colors"') < page.index('<h2 class="ch"')


def test_the_search_can_hide_a_row_and_reads_no_markup():
    b = _builder()
    page = b.render(ROOT)
    # a row is laid out as a grid, which shows it again unless the hidden attribute wins
    assert "[hidden]{display:none!important}" in b.CSS and ".row{display:grid" in b.CSS
    assert "innerHTML" not in b.JS and "insertAdjacentHTML" not in b.JS
    assert all(f'id="{i}"' in page for i in ("q", "qs", "nores"))
    assert page.count('<h2 class="ch"') == len(b.DOCS) and 'class="desc"><span class="d1">' in page


def test_a_description_is_split_at_sentence_ends_only():
    b = _builder()
    assert b.sentences("`POST /api/runs` 라우트(`start`)다. 값을 본다. `PK`가 아니면 400이다.") == [
        "`POST /api/runs` 라우트(`start`)다.", "값을 본다.", "`PK`가 아니면 400이다."]
    assert b.sentences("값(a. b)을 `x. y`로 본다") == ["값(a. b)을 `x. y`로 본다"]
    long = "한다. " + "조건을 본다. " * 30
    assert len(long) > b.LONG_DESC and b.desc_html(long).count('class="ds"') == 30 and b.desc_html("한다. 또 한다.").count('class="ds"') == 0


def test_every_path_step_is_a_row_of_a_call_table():
    b = _builder()
    paths = b.resolve_paths(b.parse(ROOT))      # stops on a name the tables do not hold
    assert [p["id"] for p in paths] == [p[0] for p in b.PATHS] and all(p["steps"] for p in paths)


def test_every_flow_chart_is_drawn_and_its_edges_join_its_own_nodes():
    b = _builder()
    page = b.render(ROOT)                           # stops on a chart node that names no row
    assert page.count('<svg class="flow"') == len(b.FLOWS)
    for _fid, _title, _when, (nodes, edges) in b.FLOWS:
        ids = [n[0] for n in nodes]
        assert len(ids) == len(set(ids)) and {x for e in edges for x in e[:2]} <= set(ids)
        assert len({(n[1], n[2]) for n in nodes}) == len(nodes)       # no two boxes in one cell
