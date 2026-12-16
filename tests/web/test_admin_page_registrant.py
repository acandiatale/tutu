"""v2.1z-ei, the admin page (`sbmig/web/static/admin.html`): when the usage answer says `registrants` is `on` or
`unavailable`, each run row shows a column 등록자 (`-` for null), and `unavailable` adds one line 「등록자 정보를 읽지
못했습니다.」. Without the key the page is as before. The registrant is a person id, hostile input: it never enters
HTML, the table is drawn with an empty cell and the id is put in by `textContent`.

`runsTable`, `withRegistrants`, `fillRegistrants` and `setRegNote` are cut out of the page and run under node; the
stand-in root finds the empty cells in the HTML the page wrote, as a browser would."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import sbmig.web

PAGE = (Path(sbmig.web.__file__).parent / "static" / "admin.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
STYLE = PAGE.split("<style>", 1)[1].split("</style>", 1)[0]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

HOSTILE = "<img src=x onerror=alert(1)>"
LONG = "p" * 128
TODAY_HEAD = ('<thead><tr><th class="stick" scope="col">날짜</th><th scope="col">진행 방식</th><th scope="col">범위</th>'
              '<th scope="col">결과</th><th scope="col">모델</th>')


def _function(name: str) -> str:
    one = re.search(r"\n(  function " + re.escape(name) + r"\([^\n]*\{[^\n]*\})\n", SCRIPT)
    if one and one.group(1).count("{") == one.group(1).count("}"):
        return "\n" + one.group(1) + "\n"
    m = re.search(r"\n  (?:async )?function " + re.escape(name) + r"\(.*?\n  }\n", SCRIPT, re.DOTALL)
    assert m, name
    return m.group(0)


def test_markup_and_css() -> None:
    proj = PAGE.split('<h2 id="t-proj">', 1)[1].split("</section>", 1)[0]
    assert proj.index('<p class="costnote regnote" id="regnote" role="status"></p>') < proj.index('id="projbox"')
    assert ".costnote:empty { display: none; }" in STYLE                 # off: the empty line takes no room
    rule = STYLE.split("table.runs td.reg {", 1)[1].split("}", 1)[0]
    assert "max-width:" in rule and "overflow: hidden" in rule and "text-overflow: ellipsis" in rule
    assert "table.runs td.reg { max-width: 9em; }" in STYLE.split("@media (max-width: 640px)", 1)[1]


def test_every_table_draw_fills_the_cells() -> None:
    assert "fillRegistrants($('projects'));" in _function("renderProjects")
    toggle = _function("toggle")
    assert toggle.index("row.firstElementChild.innerHTML = runsTable(p, withCost);") < toggle.index("fillRegistrants(row);")
    assert "setRegNote();" in _function("load")
    # the registrant is never part of the HTML string
    assert "registrant" not in _function("runsTable")
    assert "innerHTML" not in _function("fillRegistrants") and "innerHTML" not in _function("setRegNote")


HARNESS = r"""
const els = {};
function mk(id) { return { id, textContent: '' }; }
function $(id) { return els[id] || (els[id] = mk(id)); }
const API = '/admin/api';
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const unesc = (s) => s.replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
const fmtDate = () => '12-16 10:00', fmtSize = () => '1 KB', modelName = (m) => esc(m.model || '');
const numCell = (v, cls) => `<td class="num">${v || 0}</td>`, callsCell = (r) => numCell(r.calls);
const costCell = () => '<td class="num">-</td>';
const flowTag = () => '<span class="flowtag">전체</span>', scopeText = () => '', resultChip = () => '<span>ok</span>';
// a root that finds the cells a browser would find in the HTML the page wrote
function rootOf(html) {
  const cells = [];
  const re = /<td class="reg" data-run="([^"]*)"><\/td>/g;
  let m;
  while ((m = re.exec(html))) {
    const cl = new Set(['reg']);
    cells.push({ dataset: { run: unesc(m[1]) }, textContent: '', attrs: {},
                 classList: { add: (c) => cl.add(c), remove: (c) => cl.delete(c), has: (c) => cl.has(c) },
                 set title(v) { this.attrs.title = String(v); }, removeAttribute(k) { delete this.attrs[k]; } });
  }
  return { cells, querySelectorAll(sel) { if (sel !== 'td.reg[data-run]') throw new Error(sel); return cells; } };
}
let data = null;
__CODE__
const out = [];
for (const d of __DATA__) {
  data = d;
  const p = d.projects[0];
  const html = runsTable(p, false);
  const root = rootOf(html);
  fillRegistrants(root);
  setRegNote();
  out.push({ html, cells: root.cells.map((c) => [c.dataset.run, c.textContent, c.attrs.title === undefined ? null : c.attrs.title, c.classList.has('dash')]),
             note: $('regnote').textContent });
}
process.stdout.write(JSON.stringify(out));
"""


def _run(tmp_path: Path, datas: list[dict]) -> list[dict]:
    code = "".join(_function(n) for n in ("runsTable", "withRegistrants", "fillRegistrants", "setRegNote"))
    js = HARNESS.replace("__CODE__", code).replace("__DATA__", json.dumps(datas))
    f = tmp_path / "admin.js"
    f.write_text(js, encoding="utf-8")
    p = subprocess.run([NODE, str(f)], capture_output=True, text=True, timeout=60, encoding="utf-8", check=False)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def _usage(runs: list[dict], **extra) -> dict:
    return {"projects": [{"project": "demo", "run_list": runs}], **extra}


def _run_row(rid: str, **extra) -> dict:
    return {"run_id": rid, "accepted_at": "2026-12-16T10:00:00Z", "flow": "full", "calls": 1, "input_tokens": 1,
            "output_tokens": 1, "total_tokens": 2, "has_logs": True, **extra}


@needs_node
def test_without_the_key_the_table_is_as_today(tmp_path):
    [v] = _run(tmp_path, [_usage([_run_row("r1", registrant="person-a")])])   # a stray row key alone changes nothing
    assert v["html"].startswith('<div class="runsbox">') and TODAY_HEAD in v["html"]
    assert "등록자" not in v["html"] and 'class="reg"' not in v["html"] and v["cells"] == []
    assert v["note"] == ""
    [e] = _run(tmp_path, [_usage([])])
    assert 'colspan="11"' in e["html"]


@needs_node
@pytest.mark.parametrize("who", [HOSTILE, LONG, "person-a"])
def test_on_shows_the_registrant_as_text(tmp_path, who):
    [v] = _run(tmp_path, [_usage([_run_row("r1", registrant=who), _run_row("r2", registrant=None), _run_row("r3")],
                                 registrants="on")])
    assert '<th scope="col">등록자</th>' in v["html"]
    assert who not in v["html"]                                   # the id never enters the HTML string
    cells = {c[0]: c[1:] for c in v["cells"]}
    assert cells["r1"] == [who, who, False]                       # whole id in title; CSS cuts the cell
    assert cells["r2"] == ["-", None, True] and cells["r3"] == ["-", None, True]
    assert v["note"] == ""


@needs_node
def test_unavailable_shows_dashes_and_the_line(tmp_path):
    [v, e] = _run(tmp_path, [_usage([_run_row("r1", registrant=None)], registrants="unavailable"),
                             _usage([], registrants="unavailable")])
    assert '<th scope="col">등록자</th>' in v["html"] and v["cells"] == [["r1", "-", None, True]]
    assert v["note"] == "등록자 정보를 읽지 못했습니다."
    assert 'colspan="12"' in e["html"]                            # the empty table spans the extra column


@needs_node
def test_an_unknown_value_of_the_key_draws_no_column(tmp_path):
    [v] = _run(tmp_path, [_usage([_run_row("r1", registrant="person-a")], registrants="off")])
    assert "등록자" not in v["html"] and v["note"] == ""
