"""A full migration keeps every as-is file the restructure does not account for. Two company shapes on the REAL
orchestrator (real analyzer, planner and restructurer; fake Maven / OpenRewrite):

* `unlisted_batch`: `APP/pom.xml` lists `WEB` and `EAR`; `APP/BATCH` has a pom and a `main` class and no aggregator
  lists it. The merge takes `APP`, `APP/WEB`, `APP/EAR`; `APP/BATCH` stays whole, in the tree and in `result.zip`,
  and the report says where its main class is instead of "kept in comp-jar".
* `sibling_war`: `APP/pom.xml` lists `../DEV`, `./EAR`, `./BATCH`; `APP/WEB` holds only a sample `web.xml` and no
  pom. The merge takes the modules; `APP/WEB` stays, `DEV/.classpath` goes as an IDE by-product, and the web.xml
  that is part of the build is the one the hand-over talks about."""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

from sbmig.analyze import analyze_project
from sbmig.core.workspace import Workspace
from sbmig.plan import build_plan
from sbmig.restructure import Restructurer

from .fakes import FakeBuildRunner, journal_events, ok_build
from .test_orchestrator import make_orch

DATA = Path(__file__).parent / "data" / "left_in_place"
FLAG = "files-left-in-place"
LEFT = "files kept in "
OUTSIDE = ", outside the migrated build: "


def _ws(tmp_path: Path, shape: str) -> Workspace:
    src = tmp_path / "src" / shape
    shutil.copytree(DATA / shape, src)
    return Workspace.from_input(src, tmp_path / "out", run_id=f"t-{shape}")


def _run(cfg, ws):
    orch = make_orch(cfg, ws, analyzer=analyze_project, planner=build_plan, restructurer=Restructurer(),
                     build=FakeBuildRunner(ws, fn=lambda w, call: ok_build(call.get("goal") or "compile")))
    return orch.run()


def _event(ws, name: str) -> dict:
    [ev] = [e for e in journal_events(ws) if e.get("event") == name]
    return ev


def _zip_names(ws) -> list[str]:
    with zipfile.ZipFile(ws.run_dir / "result.zip") as zf:
        return zf.namelist()


def _same(ws, shape: str, rel: str) -> bool:
    return (ws.root / rel).read_bytes() == (DATA / shape / rel).read_bytes()


def test_an_unlisted_batch_folder_under_the_merged_aggregator_stays(cfg, tmp_path):
    ws = _ws(tmp_path, "unlisted_batch")
    report = _run(cfg, ws)
    assert _event(ws, "restructure")["ok"] is True
    batch = ["APP/BATCH/pom.xml", "APP/BATCH/src/main/java/com/example/billing/batch/CloseMonth.java"]
    for rel in batch:
        assert _same(ws, "unlisted_batch", rel), rel
        assert f"{ws.root.name}/{rel}" in _zip_names(ws), rel
    # the modules the aggregator lists are merged and their folders are gone
    for gone in ("APP/pom.xml", "APP/WEB", "APP/EAR"):
        assert not (ws.root / gone).exists(), gone
    ev = _event(ws, "restructure_files")
    assert ev["unaccounted"] == 0 and ev["left_paths"] == sorted(batch)
    assert FLAG in report.flags
    fu = report.manual_followups
    assert f"{LEFT}APP{OUTSIDE}2 files, e.g. {batch[0]}, {batch[1]}" in fu
    assert not any("CloseMonth kept in comp-jar" in f for f in fu)
    assert (f"main class com.example.billing.batch.CloseMonth is kept at {batch[1]}, outside the migrated build: the "
            "migrated build does not include it") in fu
    # no JSP reached the migrated modules (they stay in DEV, outside every module): no jasper sentence
    assert not any(f.startswith("JSPs under ") for f in fu)


def test_a_folder_without_a_pom_and_an_ide_file_in_the_sibling_war_shape(cfg, tmp_path):
    ws = _ws(tmp_path, "sibling_war")
    report = _run(cfg, ws)
    assert _event(ws, "restructure")["ok"] is True
    web_xml = "APP/WEB/src/main/webapp/WEB-INF/web.xml"
    assert _same(ws, "sibling_war", web_xml)
    assert f"{ws.root.name}/{web_xml}" in _zip_names(ws)
    assert not (ws.root / "DEV").exists()                                   # .classpath was its last file
    ev = _event(ws, "restructure_files")
    assert ev["unaccounted"] == 0 and ev["byproduct_paths"] == ["DEV/.classpath"]
    assert ev["left_paths"] == [web_xml]
    assert "APP/BATCH/pom.xml -> module/comp-jar/pom.xml" in ev["merged_paths"]
    fu = report.manual_followups
    assert f"{LEFT}APP{OUTSIDE}1 file, e.g. {web_xml}" in fu                # the fake recipe run changed nothing
    # the web.xml left in place is not the one the hand-over describes
    assert not any(f.startswith(f"web.xml at {web_xml}") for f in fu)
    assert any(f.startswith("web.xml at module/comp-jar/WebContent/WEB-INF/web.xml") for f in fu)
    # the batch module is listed: its main class was merged and is reported per module
    assert any(f.startswith("module APP/BATCH had main class com.example.orders.batch.NightlyJob") for f in fu)
    assert any(f.startswith("JSPs under module/comp-jar/WebContent require tomcat-embed-jasper") for f in fu)


# ------------------------------------------------------------------- the readers after the merge (one predicate)
def test_every_reader_skips_the_files_kept_outside_the_build(cfg, tmp_path):
    from sbmig.analyze.leftovers import tracked_files
    from sbmig.build.deptree import module_dirs
    from sbmig.fix.fixer import LLMFixer
    from sbmig.loop.orchestrator import outside_build_guard

    ws = _ws(tmp_path, "unlisted_batch")
    _run(cfg, ws)
    left = "APP/BATCH/src/main/java/com/example/billing/batch/CloseMonth.java"
    assert ws.is_outside_build(left) and ws.is_outside_build("APP/BATCH/pom.xml")
    # Maven is never started on a kept pom; the detectors and the fix prompt never see the kept files
    assert "APP/BATCH" not in module_dirs(ws)
    assert not any(f.startswith("APP/BATCH/") for f in tracked_files(ws))
    fixer = LLMFixer(cfg, client=object())
    path, cands = fixer.resolve_path(ws, left)
    assert path is None and not any(c.startswith("APP/BATCH/") for c in cands)
    path, cands = fixer.resolve_path(ws, "com.example.billing.batch.CloseMonth")
    assert path is None and cands == []
    # an attempt of the fix loop that changes a kept file is refused; other attempts reach the inner guard
    guard = outside_build_guard(lambda w, pre, touched: "inner")
    assert guard(ws, "HEAD", [left]) == f"files kept outside the migrated build must not change: {left}"
    assert guard(ws, "HEAD", ["module/comp-jar/pom.xml"]) == "inner"
    assert outside_build_guard()(ws, "HEAD", ["module/comp-jar/pom.xml"]) is None


def test_the_flag_is_an_attention_code():
    from sbmig.report.result_line import attention_codes

    assert attention_codes(flags=["files-left-in-place"], exit_code=0) == ["files-left-in-place"]


def test_no_spelling_of_a_kept_file_is_served_and_edits_are_judged_by_gits_paths(cfg, tmp_path):
    from sbmig.fix.fixer import LLMFixer
    from sbmig.loop.orchestrator import outside_build_guard

    ws = _ws(tmp_path, "unlisted_batch")
    _run(cfg, ws)
    pom = "APP/BATCH/pom.xml"
    fixer = LLMFixer(cfg, client=object())
    spellings = [pom, "APP//BATCH/pom.xml", "APP/BATCH/../BATCH/pom.xml", str(ws.root / pom)]
    if (ws.root / "app/batch/pom.xml").exists():                       # a file system that ignores letter case
        spellings.append("app/batch/pom.xml")
    for want in spellings:
        assert fixer.resolve_path(ws, want) == (None, []), want             # neither served nor "did you mean"
    # an edit written through another spelling reaches the guard as the path git reports
    head = ws.head()
    with open(ws.root / "APP/BATCH/../BATCH/pom.xml", "a", encoding="utf-8") as fh:
        fh.write("<!-- edited -->\n")
    touched = ws.changed_files_since(head)
    assert touched == [pom]
    assert outside_build_guard()(ws, head, touched) == f"files kept outside the migrated build must not change: {pom}"
