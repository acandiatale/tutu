"""생성한 애플리케이션 클래스의 ``@ImportResource`` 위치를 읽고, 생성한 모양 그대로 위치를 빼는 모듈.
모양이 생성한 것과 다르면 고치지 않는다.

Contract: docs/INTERFACES.md "v2.1z-dv" parts 2 and 4. Three generated shapes:
- ``convert``: ``sbmig/fwconvert/skeleton.py`` writes ``@ImportResource({"a", "b"})`` on one line; the edit is that
  module's own ``import_resource_edit`` (it regenerates the whole text and refuses any other text);
- ``template``: the upgrade's and the restructure's ``Application.java.j2`` write ``@ImportResource({`` on a line,
  one literal per line indented by eight spaces with a comma after all but the last, and ``})``. An emptied list
  removes the annotation lines, the ``ImportResource`` import line and the one Javadoc line the template writes only
  when there are imports, so the result equals the template rendered without imports.
Any other text has the shape "": its literals are still read (a run's own class that a later step reformatted) but
nothing is removed from it, so no file it imports is deleted.
"""
from __future__ import annotations

import re

from sbmig.fwconvert import owncarry as oc
from sbmig.fwconvert.skeleton import import_resource_edit

MAX_APP_CHARS = 1_000_000
IMPORT_LINE = "import org.springframework.context.annotation.ImportResource;"
# 템플릿이 위치가 있을 때만 쓰는 Javadoc 줄. 목록이 비면 함께 뺀다
TEMPLATE_DOC_LINES = (
    " * The beans of the project are the XML files the classic web application loaded, imported below in their order.",
    " * Legacy XML bean definitions are imported with {@code @ImportResource} (copied to legacy-config/).",
)
_LITERAL = r'"(?:[^"\\\r\n]|\\(?:[\\"\'nrtbfs]|[0-7]{1,3}|u+[0-9a-fA-F]{4}))*"'
_LITERAL_RX = re.compile(_LITERAL)
_ANNOTATION = re.compile(r"@\s*(?:org\s*\.\s*springframework\s*\.\s*context\s*\.\s*annotation\s*\.\s*)?"
                         r"ImportResource\s*\(\s*(\{(?:[^{}\"]|" + _LITERAL + r"){0,20000}\}|" + _LITERAL + r")\s*\)")
_ITEM_LINE = re.compile(r"        (" + _LITERAL + r")(,?)")
_ESCAPES = {"\\": "\\", '"': '"', "'": "'", "n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "s": " "}


def unquote(literal: str) -> str:
    """자바 문자열 리터럴 하나를 글자로 바꿔 반환한다. 따옴표를 포함한 리터럴을 받는다."""
    body = literal[1:-1]
    out: list[str] = []
    i, n = 0, len(body)
    while i < n:
        ch = body[i]
        if ch != "\\" or i + 1 >= n:
            out.append(ch)
            i += 1
            continue
        nxt = body[i + 1]
        if nxt == "u":
            j = i + 1
            while j < n and body[j] == "u":
                j += 1
            try:
                out.append(chr(int(body[j:j + 4], 16)))
            except ValueError:
                out.append(body[i:j + 4])
            i = j + 4
        elif nxt in "01234567":
            j = i + 1
            while j < n and j < i + 4 and body[j] in "01234567":
                j += 1
            out.append(chr(int(body[i + 1:j], 8) & 0xFF))
            i = j
        else:
            out.append(_ESCAPES.get(nxt, nxt))
            i += 2
    return "".join(out)


def read_locations(text: str) -> tuple[list[str], int]:
    """``@ImportResource``의 위치 글자 목록과 글자로 읽지 못한 항목 수를 반환한다. 어노테이션이 없으면 빈 목록이다.

    Comments are removed first (literals kept). A list item that is not one string literal (a constant, a
    concatenation) counts as not read; so does a second ``@ImportResource``."""
    if not isinstance(text, str) or len(text) > MAX_APP_CHARS:
        return [], 0
    code = oc.strip_java(text, keep_literals=True)
    found = list(_ANNOTATION.finditer(code))
    if not found:
        return [], 1 if _mentions_annotation(code) else 0
    m = found[0]
    inner = m.group(1)
    if inner.startswith('"'):
        return [unquote(inner)], len(found) - 1
    body = inner[1:-1]
    locs = [unquote(x) for x in _LITERAL_RX.findall(body)]
    rest = _LITERAL_RX.sub("", body).replace(",", "").strip()
    return locs, (1 if rest else 0) + len(found) - 1


def _mentions_annotation(code: str) -> bool:
    # 읽지 못한 꼴의 @ImportResource가 있으면 위치를 모른다
    return re.search(r"@\s*(?:[\w$]+\s*\.\s*)*ImportResource\b", code) is not None


def shape_of(text: str, locations: list[str]) -> str:
    """애플리케이션 클래스 글이 생성한 모양이면 그 이름(convert, template)을, 아니면 빈 문자열을 반환한다."""
    try:
        if not locations or len(text) > MAX_APP_CHARS:
            return ""
        if import_resource_edit(text, locations) == text:
            return "convert"
        block = _template_block(text.split("\n"))
        if block is not None and [unquote(x) for x in block[2]] == list(locations):
            return "template"
    except Exception:  # noqa: BLE001 - 모양을 알 수 없는 글은 고치지 않는다
        return ""
    return ""


def _template_block(lines: list[str]) -> tuple[int, int, list[str]] | None:
    """템플릿 모양의 목록이면 (여는 줄, 닫는 줄, 리터럴 목록)을 반환한다. 아니면 None이다."""
    opens = [i for i, ln in enumerate(lines) if ln == "@ImportResource({"]
    if len(opens) != 1 or lines.count(IMPORT_LINE) != 1:
        return None
    i = opens[0]
    lits: list[str] = []
    j = i + 1
    while j < len(lines) and lines[j] != "})":
        m = _ITEM_LINE.fullmatch(lines[j])
        if m is None:
            return None
        lits.append(m.group(1))
        j += 1
        last = j < len(lines) and lines[j] == "})"
        if bool(m.group(2)) == last:
            return None
    if j >= len(lines) or not lits:
        return None
    return i, j, lits


def remove_locations(text: str, shape: str, remove: set[str]) -> str | None:
    """생성한 모양의 글에서 ``remove``에 든 위치를 뺀 글을 반환한다. 고칠 수 없으면 None이다.
    목록이 비면 어노테이션과 그 import 줄을 뺀다."""
    try:
        locs, bad = read_locations(text)
        if bad or shape_of(text, locs) != shape or not shape:
            return None
        keep = [x for x in locs if x not in remove]
        if shape == "convert":
            return import_resource_edit(text, keep)
        lines = text.split("\n")
        block = _template_block(lines)
        if block is None:
            return None
        i, j, lits = block
        kept_lits = [lit for lit in lits if unquote(lit) not in remove]
        if kept_lits:
            items = [f"        {lit}{',' if k < len(kept_lits) - 1 else ''}" for k, lit in enumerate(kept_lits)]
            return "\n".join(lines[:i + 1] + items + lines[j:])
        out = lines[:i] + lines[j + 1:]
        out = [ln for ln in out if ln != IMPORT_LINE and ln not in TEMPLATE_DOC_LINES]
        return "\n".join(out)
    except Exception:  # noqa: BLE001
        return None
