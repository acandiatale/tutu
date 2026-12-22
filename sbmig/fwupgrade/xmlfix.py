"""남는 Spring XML과 logback 설정에서 새 라이브러리에 없는 클래스 이름과 속성을 고치는 모듈.
고치는 요소의 바이트만 바꾸고 나머지는 그대로 둔다.

Contract: docs/FW-UPGRADE.md section 7, table ``xml_fixes`` of the rules file. A fix is made only where the old
form no longer exists on the target line (it cannot make a start worse). Every ``<bean>`` at any depth (inner beans
too) in the namespace of the ``<beans>`` root is looked at:
- ``class`` equal to a key of ``xml_fixes.classes`` gets the new name (full names only); a class of
  ``xml_fixes.bare_only`` only for a bean without ``<property>``, ``p:`` / ``c:`` attribute or constructor argument
  (any other bean of it keeps its class: reason ``json-view-kept``); a renamed class of ``xml_fixes.noted_classes``
  is named (``json-view-replaced``: what the new class writes can differ);
- ``<ref local="x"/>`` (and ``<idref local>``) becomes ``bean="x"`` when ``xml_fixes.ref_local`` is true;
- an attribute of ``xml_fixes.attributes`` on an element of that local name (any namespace) is renamed.
No fix renames a property, and nothing depends on bean inheritance: the pool class and ``MappingJackson2JsonView``
are not in the table (both still exist; the pom plan keeps their libraries). Each changed attribute counts as one
fix. A file that cannot be parsed is returned unchanged with 0."""
from __future__ import annotations

from sbmig.fwupgrade.contextxml import (
    C_NS,
    P_NS,
    XmlDoc,
    XmlElement,
    apply_spans,
    cached,
    parse_xml,
    safe_names,
    split_names,
)
from sbmig.fwupgrade.model import SpanEdit

# 고친 것과 고치지 않은 것을 알리는 이유 코드
FIX_NOTE_REASONS = ("json-view-replaced", "json-view-kept")


def fix_spring_xml(data: bytes, rules) -> tuple[bytes, int]:
    """Spring XML 하나에 7절의 고침을 적용하고 (새 바이트, 고친 수)를 반환한다.
    읽지 못하는 파일과 ``<beans>``가 루트가 아닌 파일은 그대로 반환한다."""
    new, n, _notes = fix_spring_xml_report(data, rules)
    return new, n


def fix_spring_xml_report(data: bytes, rules) -> tuple[bytes, int, dict[str, list[str]]]:
    """``fix_spring_xml``과 같고, 알릴 것을 이유 코드별 빈 이름으로 함께 반환한다.
    코드는 ``json-view-replaced``(바꾼 JSON 뷰)와 ``json-view-kept``(바꾸지 못한 JSON 뷰)다.
    이름을 쓸 수 없는 빈은 빈 문자열로 한 번씩 들어 있다."""
    doc, _problem = parse_xml(data, rules)
    if doc is None or doc.root.local != "beans":
        return data, 0, {}
    edits, notes = fix_plan(doc, rules)
    if not edits:
        return data, 0, notes
    return apply_spans(data, edits), len(edits), notes


def parent_refs_of(doc: XmlDoc) -> set[str]:
    """문서에서 ``parent``로 쓰인 이름과 ``<alias>``가 가리키는 빈 이름을 반환한다. 빈 안의 빈도 본다."""
    out: set[str] = set()
    for el in doc.elements:
        if el.ns != doc.root.ns:
            continue
        if el.local == "bean" and el.get("parent").strip():
            out.add(el.get("parent").strip())
        elif el.local == "alias" and el.get("name").strip():
            out.add(el.get("name").strip())
    return out


def _label(el: XmlElement) -> str:
    """확인 항목에서 빈을 부를 이름을 정한다. ``id``, ``name``의 첫 이름, 패키지를 뺀 클래스 이름 순서로 찾는다."""
    return el.get("id") or next(iter(split_names(el.get("name"))), "") or el.get("class").strip().rsplit(".", 1)[-1]


def fix_edits(doc: XmlDoc, rules) -> list[SpanEdit]:
    """읽은 Spring XML에 적용할 7절의 고침을 구간 편집 목록으로 반환한다. 편집 하나가 고침 하나다.
    루트가 ``<beans>``가 아니면 빈 목록이다."""
    return fix_plan(doc, rules)[0]


def fix_plan(doc: XmlDoc, rules) -> tuple[list[SpanEdit], dict[str, list[str]]]:
    """7절의 고침과 알릴 것을 반환한다. 알릴 것은 이유 코드(``FIX_NOTE_REASONS``)별 빈 이름이다.
    이름을 쓸 수 없는 빈은 빈 문자열로 한 번씩 들어 있다. 이름 없이 이유만 쓰라는 뜻이다."""
    if doc.root.local != "beans":
        return [], {}
    rules = cached(rules)
    classes = {str(k): str(v) for k, v in (rules.get("xml_fixes.classes", {}) or {}).items()}
    attr_renames = {str(k): {str(a): str(b) for a, b in (v or {}).items()}
                    for k, v in (rules.get("xml_fixes.attributes", {}) or {}).items() if isinstance(v, dict)}
    bare_only = set(rules.strs("xml_fixes.bare_only"))
    noted = set(rules.strs("xml_fixes.noted_classes"))
    ref_local = bool(rules.get("xml_fixes.ref_local", True))
    beans_ns = doc.root.ns
    edits: list[SpanEdit] = []
    replaced: list[str] = []
    kept: list[str] = []
    for el in doc.elements:
        if el.ns == beans_ns and el.local == "bean":
            ca = el.attr("class")
            cls = ca.value.strip() if ca is not None and ca.plain else ""
            if cls in classes and ca is not None:
                if cls in bare_only and not _bare(el):
                    # 새 클래스에 없는 속성을 쓸 수 있다. 바꾸지 않고 알린다
                    kept.append(_label(el))
                else:
                    edits.append(SpanEdit(ca.vstart, ca.vend, classes[cls].encode(doc.encoding)))
                    if cls in noted:
                        replaced.append(_label(el))
        elif ref_local and el.ns == beans_ns and el.local in ("ref", "idref"):
            a = el.attr("local")
            if a is not None and el.attr("bean") is None:
                edits.append(SpanEdit(a.start, a.name_end, b"bean"))
        if el.local in attr_renames:
            names = {a.qname for a in el.attrs}
            for a in el.attrs:
                new = attr_renames[el.local].get(a.qname)
                if new and new not in names:
                    edits.append(SpanEdit(a.start, a.name_end, new.encode(doc.encoding)))
    notes = {"json-view-replaced": _names(replaced), "json-view-kept": _names(kept)}
    return edits, {k: v for k, v in notes.items() if v}


def _names(labels: list[str]) -> list[str]:
    """빈 이름에서 중복을 빼고 확인 항목에 써도 되는 이름만 남긴다. 쓸 수 없는 이름은 그 수만큼 빈 문자열로 남긴다."""
    # 안전한 이름이 없는 빈도 하나씩 빈 문자열로 남긴다. 이름 없이 이유만이라도 쓰게 한다
    unique = list(dict.fromkeys(labels))
    safe = safe_names(unique)
    return safe + [""] * (len(unique) - len(safe))


def _bare(el: XmlElement) -> bool:
    """클래스만 정하고 속성값이나 생성자 인수를 하나도 주지 않은 빈이면 True를 반환한다.
    이런 빈은 새 클래스에 없는 속성을 쓸 일이 없어서 클래스 이름만 바꿔도 된다."""
    if any(ch.local in ("property", "constructor-arg") for ch in el.children):
        return False
    return not any(a.ns in (P_NS, C_NS) for a in el.attrs)


def fix_logback(data: bytes) -> tuple[bytes, int]:
    """logback 설정의 ``<logger>`` 안에 ``<level value="x"/>`` 하나만 있으면 ``level="x"`` 속성으로 바꾼다.
    (새 바이트, 고친 수)를 반환한다. 읽지 못하는 파일은 그대로 반환한다.

    The logger's content must be white space and that one ``<level>`` element (no comment, no other attribute on
    it); a logger that already has ``level`` is left alone. The value's raw bytes are copied as written."""
    doc, _problem = parse_xml(data)
    if doc is None:
        return data, 0
    edits: list[SpanEdit] = []
    for el in doc.elements:
        if el.local != "logger" or el.self_closing or el.attr("level") is not None or len(el.children) != 1:
            continue
        lv = el.children[0]
        if lv.local != "level" or lv.ns != el.ns or not lv.self_closing or len(lv.attrs) != 1:
            continue
        va = lv.attr("value")
        if va is None:
            continue
        before = data[el.tag_end:lv.start]
        after = data[lv.end:el.close_start]
        if before.strip() or after.strip():
            continue
        start_tag = data[el.start:el.tag_end]
        # 시작 태그의 닫는 > 앞에 level 속성을 넣고 빈 요소로 만든다
        head = start_tag[:-1].rstrip()
        quote = b'"' if b'"' not in va.raw else b"'"
        new = head + b" level=" + quote + va.raw + quote + b"/>"
        edits.append(SpanEdit(el.start, el.end, new))
    if not edits:
        return data, 0
    return apply_spans(data, edits), len(edits)

