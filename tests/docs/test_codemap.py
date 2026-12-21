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
    assert not any(k in page for k in ("<link", " src=", "@import", "url("))
    ids = re.findall(r' id="([^"]+)"', page)
    assert len(ids) == len(set(ids))
    assert set(re.findall(r'href="#([^"]+)"', page)) <= set(ids)
    assert not re.findall(r'href="(?!#)', page)


def test_every_path_step_is_a_row_of_a_call_table():
    b = _builder()
    paths = b.resolve_paths(b.parse(ROOT))      # stops on a name the tables do not hold
    assert [p["id"] for p in paths] == [p[0] for p in b.PATHS] and all(p["steps"] for p in paths)
