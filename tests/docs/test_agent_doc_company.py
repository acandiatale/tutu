"""The copy of agent-doc/ that stays at the company (docs/agent-doc-company/) names no outside LLM product, its links
lead somewhere, each file fits a small context and its index lists every file.

The copy is not generated from agent-doc/: these tests do not compare the two packs.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACK = REPO / "docs" / "agent-doc-company"
DOCS = sorted(PACK.glob("*.md"))
PRODUCT_WORDS = re.compile(r"claude|anthropic|클로드|\bsonnet\b|\bhaiku\b|\bopus\b|서브에이전트", re.IGNORECASE)
LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
MAX_LINES = 350
MAX_BYTES = 30_000


def test_the_copy_exists() -> None:
    assert (PACK / "README.md").exists(), "docs/agent-doc-company/README.md (the index) is missing"
    assert len(DOCS) > 1


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_the_copy_names_no_outside_llm_product(doc: Path) -> None:
    lines = doc.read_text(encoding="utf-8").splitlines()
    found = [f"{doc.name}:{n}" for n, line in enumerate(lines, 1) if PRODUCT_WORDS.search(line)]
    assert not found, f"an outside LLM product is named at {found}"


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_the_copy_links_resolve(doc: Path) -> None:
    missing = []
    for target in LINK.findall(doc.read_text(encoding="utf-8")):
        if re.match(r"[a-z][a-z0-9+.-]*:", target):
            continue
        if not (doc.parent / target).exists():
            missing.append(target)
    assert not missing, f"{doc.name} links to files that do not exist: {missing}"


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_the_copy_fits_a_small_context(doc: Path) -> None:
    raw = doc.read_bytes()
    assert len(raw) <= MAX_BYTES, f"{doc.name} is {len(raw)} bytes (limit {MAX_BYTES})"
    assert raw.count(b"\n") <= MAX_LINES, f"{doc.name} has more than {MAX_LINES} lines"


def test_the_copy_index_lists_every_file() -> None:
    index = (PACK / "README.md").read_text(encoding="utf-8")
    unlisted = [doc.name for doc in DOCS if doc.name != "README.md" and doc.name not in index]
    assert not unlisted, f"docs/agent-doc-company/README.md does not list: {unlisted}"
