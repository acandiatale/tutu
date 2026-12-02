"""The structure review leaves files the restructure kept outside the migrated build alone: such a pom is not in its
input, an issue that names one is dropped and the verdict follows what is left, and an edit that changes one is undone
for that file only, while the other edits of the answer stay and pass the usual checks (`Workspace.is_outside_build`)."""
from __future__ import annotations

import json

from sbmig.review.reviewer import StructureReviewer

from .test_reviewer import FakeLLM, FakeRunner, make_ws, profile

LEFT_POM = "batch/pom.xml"
BATCH = ('<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
         "<groupId>com.acme</groupId><artifactId>batch</artifactId><version>1</version></project>\n")


def _ws(tmp_path):
    ws = make_ws(tmp_path)
    (ws.root / "batch").mkdir()
    (ws.root / LEFT_POM).write_text(BATCH, encoding="utf-8")
    ws.commit("test: a folder kept outside the build")
    ws.set_outside_build([LEFT_POM])
    return ws


def _answer(issues, edits) -> str:
    review = {"verdict": "issues", "issues": issues, "analysis": "pins"}
    return (f"<review>{json.dumps(review)}</review>\n<analysis>pin</analysis>\n<solution>fix</solution>\n"
            f"<edits>{json.dumps(edits)}</edits>\n")


def _edit(path):
    return {"op": "pom", "path": path, "set_property": {"name": "project.build.sourceEncoding", "value": "UTF-8"}}


def test_an_issue_on_a_pom_outside_the_build_is_dropped_and_not_fixed(tmp_path, cfg):
    ws = _ws(tmp_path)
    issue = {"severity": "critical", "file": LEFT_POM, "problem": "explicit version", "fix_hint": "x"}
    llm = FakeLLM(_answer([issue], [_edit(LEFT_POM)]))
    rv = StructureReviewer(cfg, llm, FakeRunner()).review(ws, profile(), cfg, run_id="run-1")
    assert LEFT_POM not in llm.calls[0]["messages"][-1].content           # not in the review's input
    assert rv.issues == [] and (ws.root / LEFT_POM).read_text(encoding="utf-8") == BATCH
    assert rv.verdict == "ok"                                               # one verdict, after the dropping


def test_an_edit_to_a_kept_pom_is_undone_and_the_real_fix_stays(tmp_path, cfg):
    ws = _ws(tmp_path)
    comp = "module/comp-jar/pom.xml"
    issues = [{"severity": "critical", "file": comp, "problem": "encoding", "fix_hint": "x"},
              {"severity": "critical", "file": LEFT_POM, "problem": "spring 5", "fix_hint": "x"}]
    llm = FakeLLM(_answer(issues, [_edit(comp), _edit(LEFT_POM)]))
    rv = StructureReviewer(cfg, llm, FakeRunner()).review(ws, profile(), cfg, run_id="run-2")
    assert (ws.root / LEFT_POM).read_text(encoding="utf-8") == BATCH
    assert "<project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>" in ws.read(comp)
    assert not rv.reverted and rv.script_result is not None and rv.script_result.changed_files == [comp]
    assert rv.note.startswith(f"review edits changed 1 file(s): {comp}")
    assert rv.note.endswith("; undone for file(s) kept outside the migrated build: batch/pom.xml")
    assert [i.file for i in rv.issues] == [comp] and rv.verdict == "issues"
    assert len(llm.calls) == 1


def test_an_edit_set_that_only_touches_a_kept_pom_changes_nothing(tmp_path, cfg):
    ws = _ws(tmp_path)
    comp = "module/comp-jar/pom.xml"
    issue = {"severity": "critical", "file": comp, "problem": "encoding", "fix_hint": "x"}
    llm = FakeLLM(_answer([issue], [_edit(LEFT_POM)]))
    rv = StructureReviewer(cfg, llm, FakeRunner()).review(ws, profile(), cfg, run_id="run-3")
    assert (ws.root / LEFT_POM).read_text(encoding="utf-8") == BATCH and not ws.is_dirty()
    assert rv.note == ("review edits (1) changed nothing (already as asked); undone for file(s) kept outside the "
                       "migrated build: batch/pom.xml")
