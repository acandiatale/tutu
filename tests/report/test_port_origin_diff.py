"""A class the framework rewrite brought into the result is compared with its original in the uploaded tree (the
run's first commit), both in `RunReport.code_changes` and in `codediff/` (docs/INTERFACES.md "v2.1z-dp" part 5,
"A rewritten class is shown against its original"), on a real temporary git workspace: the first commit holds the
as-is class, the conversion commit does not, the port commit holds the rewritten class at another path."""
from __future__ import annotations

import json
import logging

import pytest

from sbmig.core.models import CaseType, ConversionInfo, RunReport, utcnow
from sbmig.core.workspace import Workspace
from sbmig.report import render_markdown
from sbmig.report.changes import collect_code_changes, port_source
from sbmig.report.codediff import write_code_diff

from .test_codediff import by_path, check_artifact, hunks

SRC = "src/main/java/com/x/Foo.java"
DEST = "app-boot/src/main/java/com/x/Foo.java"
HELPER = "app-boot/src/main/java/com/x/FooHelp.java"
CTX = "app-boot/src/main/resources/applicationContext.xml"
AS_IS = "package com.x;\n\nimport com.example.fw.Fw;\n\npublic class Foo {\n  int a = 1;\n  int b = 2;\n}\n"
PORTED = "package com.x;\n\nimport java.util.Objects;\n\npublic class Foo {\n  int a = 1;\n  int b = 2;\n}\n"


@pytest.fixture()
def run(tmp_path):
    """(workspace, conversion commit, port commit) of a converted run whose port step was applied."""
    src = tmp_path / "proj"
    (src / "src/main/java/com/x").mkdir(parents=True)
    (src / "pom.xml").write_text("<project><artifactId>demo</artifactId></project>\n", encoding="utf-8")
    (src / SRC).write_text(AS_IS, encoding="utf-8")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-po")
    ws.git_init()
    # 전환: 원본을 지우고 만든 프로젝트를 둔다
    (ws.root / SRC).unlink()
    (ws.root / "pom.xml").unlink()
    for rel, text in {"pom.xml": "<project><artifactId>gen</artifactId></project>\n",
                      "app-boot/src/main/java/com/g/App.java": "package com.g;\nclass App {}\n",
                      CTX: "<beans>\n</beans>\n"}.items():
        p = ws.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    base = ws.commit("convert: generated Spring Boot project")
    ws.change_base_commit = base
    # 옮겨 쓰기: 다시 작성한 클래스, 함께 만든 파일, 되살린 Bean 정의
    for rel, text in {DEST: PORTED, HELPER: "package com.x;\nclass FooHelp {}\n",
                      CTX: "<beans>\n  <bean id=\"foo\" class=\"com.x.Foo\"/>\n</beans>\n"}.items():
        p = ws.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    sha = ws.commit("port: classes rewritten from the framework")
    return ws, base, sha


def report(sha: str, source: str = SRC, status: str = "applied") -> RunReport:
    rows = [{"name": "com.x.Foo", "file": DEST, "source": source, "how": "ported", "helpers": [HELPER],
             "assumptions": [], "registration": "", "beans": ["foo"]}]
    conv = ConversionInfo(converted=True, port_status=status, port_commit=sha if status == "applied" else "",
                          ported=rows if status == "applied" else [], port={"ported": 1})
    return RunReport(run_id="t-po", project_name="demo", case_type=CaseType.SPRING_BOOT, started_at=utcnow(),
                     conversion=conv)


def write_port_record(ws: Workspace, sha: str, source: str = SRC, status: str = "applied") -> None:
    d = ws.run_dir / "convert"
    d.mkdir(parents=True, exist_ok=True)
    port = {"status": status, "reason": "", "counts": {}, "commit": sha if status == "applied" else "",
            "ported": [{"name": "com.x.Foo", "file": DEST, "source": source, "how": "ported"}], "left": []}
    (d / "carry.json").write_text(json.dumps({"port": port}), encoding="utf-8")


def rows_by_path(r: RunReport) -> dict:
    return {c.path: c for c in r.code_changes}


# ------------------------------------------------------------------------------------------- code_changes
def test_the_rewritten_class_is_compared_with_its_original(run):
    ws, base, sha = run
    r = report(sha)
    collect_code_changes(ws, r, base)
    got = rows_by_path(r)
    foo = got[DEST]
    assert (foo.status, foo.origin, foo.by, foo.added, foo.removed) == ("modified", SRC, "port", 1, 1)
    assert "-import com.example.fw.Fw;" in foo.diff and "+import java.util.Objects;" in foo.diff
    assert "+public class Foo" not in foo.diff
    helper = got[HELPER]
    assert (helper.status, helper.origin, helper.by) == ("added", "", "port")
    ctx = got[CTX]
    assert (ctx.status, ctx.origin, ctx.by) == ("modified", "", "port")


def _today(ws, base, sha) -> dict:
    r = report(sha, status="skipped")
    r.conversion.port_commit = sha            # 표시는 하되 원본은 모르는 행
    collect_code_changes(ws, r, base)
    return {c.path: c.model_dump() for c in r.code_changes}


@pytest.mark.parametrize("source", ["", "src/main/java/com/x/Gone.java", "/etc/passwd", "../outside/Foo.java",
                                    "src\\main\\Foo.java", "src/main/java/com/x"])
def test_without_a_readable_source_the_row_is_as_before(run, source):
    ws, base, sha = run
    r = report(sha, source=source)
    collect_code_changes(ws, r, base)
    foo = rows_by_path(r)[DEST]
    assert (foo.status, foo.origin, foo.added, foo.removed) == ("added", "", 8, 0)
    assert foo.diff.startswith("@@ -0,0 +1,8 @@")


def test_a_failing_git_call_keeps_the_rows_and_warns(run, monkeypatch, caplog):
    ws, base, sha = run
    real = ws.tree_entries

    def boom(treeish):
        if treeish == ws.first_commit():
            raise RuntimeError("no such tree")
        return real(treeish)

    monkeypatch.setattr(ws, "tree_entries", boom)
    r = report(sha)
    with caplog.at_level(logging.WARNING):
        collect_code_changes(ws, r, base)
    foo = rows_by_path(r)[DEST]
    assert (foo.status, foo.origin) == ("added", "") and "not compared with their originals" in caplog.text


def test_a_status_other_than_applied_changes_nothing(run):
    ws, base, sha = run
    plain = report(sha, status="rolled-back")
    collect_code_changes(ws, plain, base)
    assert all(not c.origin and not c.by for c in plain.code_changes)


def test_port_source_refuses_what_is_not_a_relative_posix_path():
    assert port_source("src/main/java/A.java") == "src/main/java/A.java"
    for bad in ("", None, "/a/B.java", "a/../B.java", "./a/B.java", "a\\B.java", "C:/a/B.java", "a//B.java"):
        assert port_source(bad) == "", bad


def test_the_korean_guide_says_what_the_class_is_compared_with(run):
    ws, base, sha = run
    r = report(sha)
    collect_code_changes(ws, r, base)
    r.code_changes_total = len(r.code_changes)
    ko = render_markdown(r, "ko")
    assert f"#### `{DEST}` (원본 파일(`{SRC}`)과 비교, +1 −1)" in ko
    assert f"#### `{HELPER}` (새 파일, +2)" in ko
    assert "원본 파일을 적은 클래스는 올린 프로젝트의 원본 파일과 비교했고" in ko


# ------------------------------------------------------------------------------------------- codediff
def test_the_code_change_view_takes_the_original_as_origin(run, cfg):
    ws, base, sha = run
    write_port_record(ws, sha)
    write_code_diff(ws, cfg)
    index = json.loads((ws.run_dir / "codediff" / "index.json").read_text(encoding="utf-8"))
    patch = (ws.run_dir / "codediff" / "patch.bin").read_bytes()
    check_artifact(ws, index, patch)
    foo = by_path(index, DEST)
    assert (foo["status"], foo["old_path"], foo["changed"], foo["added"], foo["removed"]) == ("moved", SRC, True, 1, 1)
    body = hunks(index, patch, DEST)
    assert b"-import com.example.fw.Fw;" in body and b"+import java.util.Objects;" in body
    assert by_path(index, HELPER)["status"] == "added"
    assert index["base"] == base


@pytest.mark.parametrize("case", ["no-record", "not-applied", "no-source", "not-in-first", "broken-record"])
def test_the_code_change_view_is_as_before_without_a_usable_origin(run, cfg, case):
    ws, base, sha = run
    if case == "not-applied":
        write_port_record(ws, sha, status="rolled-back")
    elif case == "no-source":
        write_port_record(ws, sha, source="")
    elif case == "not-in-first":
        write_port_record(ws, sha, source="src/main/java/com/x/Gone.java")
    elif case == "broken-record":
        d = ws.run_dir / "convert"
        d.mkdir(parents=True, exist_ok=True)
        (d / "carry.json").write_text("{not json", encoding="utf-8")
    write_code_diff(ws, cfg)
    index = json.loads((ws.run_dir / "codediff" / "index.json").read_text(encoding="utf-8"))
    check_artifact(ws, index, (ws.run_dir / "codediff" / "patch.bin").read_bytes())
    foo = by_path(index, DEST)
    assert (foo["status"], foo["old_path"], foo["added"], foo["removed"]) == ("added", None, 8, 0)
    assert sorted(f["path"] for f in index["files"] if f["status"] == "moved") == []
