"""docs/workflow 의 호출 표가 코드와 맞는지 검사한다.

Every row of a call table (`| 순서 | 함수 | 파일 | 하는 일 |`) in `docs/workflow/*.md` must name a file that exists
and a function or `Class.method` that the file defines. A renamed function then fails here instead of leaving a
hand-over document that points nowhere.
"""
from __future__ import annotations

import ast
import re
from functools import lru_cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs" / "workflow"
HEADER = re.compile(r"^\|\s*순서\s*\|\s*함수\s*\|\s*파일\s*\|\s*하는 일\s*\|\s*$")
TICK = re.compile(r"`([^`]+)`")


def _rows() -> list[tuple[str, int, str, str]]:
    out: list[tuple[str, int, str, str]] = []
    for doc in sorted(DOCS.glob("*.md")):
        in_table = False
        for no, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
            if HEADER.match(line):
                in_table = True
                continue
            if not in_table:
                continue
            if not line.startswith("|"):
                in_table = False
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 4 or set(cells[0]) <= set("-: "):
                continue
            out.append((doc.name, no, cells[1], cells[2]))
    return out


@lru_cache(maxsize=None)
def _defined(rel: str) -> frozenset[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    names: set[str] = set()
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in tree.body:
        if isinstance(node, funcs):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            names.add(node.name)
            for sub in node.body:
                if isinstance(sub, funcs):
                    names.add(f"{node.name}.{sub.name}")
    return frozenset(names)


ROWS = _rows()


def test_the_workflow_documents_have_call_tables():
    assert DOCS.is_dir(), "docs/workflow is missing"
    assert len(ROWS) >= 100, f"only {len(ROWS)} call-table rows found: was the table header changed?"


@pytest.mark.parametrize("doc,line,func_cell,file_cell", ROWS, ids=[f"{d}:{n}" for d, n, _, _ in ROWS])
def test_a_call_table_row_names_code_that_exists(doc, line, func_cell, file_cell):
    funcs, files = TICK.findall(func_cell), TICK.findall(file_cell)
    assert len(funcs) == 1, f"{doc}:{line}: the 함수 cell must hold one name in backticks: {func_cell!r}"
    assert len(files) == 1, f"{doc}:{line}: the 파일 cell must hold one path in backticks: {file_cell!r}"
    rel, name = files[0], funcs[0]
    assert (ROOT / rel).is_file(), f"{doc}:{line}: no such file: {rel}"
    assert rel.endswith(".py"), f"{doc}:{line}: a call-table row names a Python file: {rel}"
    assert name in _defined(rel), f"{doc}:{line}: {rel} does not define {name}"
