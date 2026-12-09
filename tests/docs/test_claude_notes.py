"""CLAUDE.md is the short form of the working notes and docs/notes/ the long form: CLAUDE.md stays small (it is read
on every request), every notes file it names exists, every notes file is named in it, every notes file stays small
enough for one read, and every index line's bold title is a `###` heading in the notes file it points to (the title is
the key a reader searches for)."""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CLAUDE = REPO / "CLAUDE.md"
NOTES = REPO / "docs" / "notes"
CLAUDE_MAX_BYTES = 40_000
NOTE_MAX_BYTES = 50_000
_NOTE_REF = re.compile(r"docs/notes/([A-Za-z0-9_.-]+\.md)")
_INDEX_LINE = re.compile(r"^- \*\*(.+?)\*\*:")


def _claude() -> str:
    return CLAUDE.read_text(encoding="utf-8")


def _headings(path: Path) -> set[str]:
    return {line[4:].strip() for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("### ")}


def test_claude_md_stays_short() -> None:
    size = len(CLAUDE.read_bytes())
    assert size <= CLAUDE_MAX_BYTES, (
        f"CLAUDE.md is {size} bytes (limit {CLAUDE_MAX_BYTES}): put the new note into its file under docs/notes/ and "
        f"give CLAUDE.md at most one index line for it")


def test_every_named_notes_file_exists() -> None:
    missing = sorted({name for name in _NOTE_REF.findall(_claude()) if not (NOTES / name).is_file()})
    assert not missing, f"CLAUDE.md names notes files that do not exist: {missing}"


def test_every_notes_file_is_named_in_claude_md() -> None:
    named = set(_NOTE_REF.findall(_claude()))
    files = sorted(p.name for p in NOTES.glob("*.md") if p.name != "README.md")
    assert files, "docs/notes/ holds no notes file"
    unnamed = [name for name in files if name not in named]
    assert not unnamed, f"notes files that CLAUDE.md does not name: {unnamed}"


def test_every_notes_file_is_listed_in_its_readme() -> None:
    readme = (NOTES / "README.md").read_text(encoding="utf-8")
    unlisted = [p.name for p in NOTES.glob("*.md") if p.name != "README.md" and p.name not in readme]
    assert not unlisted, f"docs/notes/README.md does not list: {unlisted}"


def test_every_notes_file_fits_one_read() -> None:
    big = {p.name: len(p.read_bytes()) for p in NOTES.glob("*.md") if len(p.read_bytes()) > NOTE_MAX_BYTES}
    assert not big, f"notes files over {NOTE_MAX_BYTES} bytes, split them: {big}"


def test_every_index_title_is_a_heading_of_its_notes_file() -> None:
    current: str | None = None
    checked, bad = 0, []
    for line in _claude().splitlines():
        if line.startswith("#"):
            refs = _NOTE_REF.findall(line)
            current = refs[0] if len(refs) == 1 else None
            continue
        m = _INDEX_LINE.match(line)
        if not m:
            continue
        refs = _NOTE_REF.findall(line)
        target = refs[-1] if refs else current
        if target is None:
            continue
        checked += 1
        title = re.sub(r"\s+", " ", m.group(1)).strip()
        path = NOTES / target
        if not path.is_file() or title not in _headings(path):
            bad.append(f"{title[:80]!r} -> docs/notes/{target}")
    assert checked, "CLAUDE.md has no index lines"
    assert not bad, "index titles that are not a `###` heading of their notes file:\n" + "\n".join(bad)
