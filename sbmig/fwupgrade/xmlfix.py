"""남는 Spring XML과 logback 설정에서 새 라이브러리에 없는 클래스 이름과 속성을 고치는 모듈.
고치는 요소의 바이트만 바꾸고 나머지는 그대로 둔다.

Contract: docs/FW-UPGRADE.md section 7, table ``xml_fixes`` of the rules file. Every ``<bean>`` at any depth (inner
beans too) in the namespace of the ``<beans>`` root is looked at:
- ``class`` equal to a key of ``xml_fixes.classes`` gets the new name (full names only);
- for a class of ``xml_fixes.properties`` (the name before the rename) the bean's own ``<property name>`` and
  ``p:`` attributes (``p:x`` and ``p:x-ref``) are renamed;
- ``<ref local="x"/>`` (and ``<idref local>``, removed from the beans schema at the same time) becomes
  ``bean="x"`` when ``xml_fixes.ref_local`` is true;
- an attribute of ``xml_fixes.attributes`` on an element of that local name (any namespace) is renamed.
Each changed attribute counts as one fix. A file that cannot be parsed is returned unchanged with 0."""
from __future__ import annotations

from sbmig.fwupgrade.contextxml import P_NS, XmlDoc, apply_spans, cached, parse_xml
from sbmig.fwupgrade.model import SpanEdit


def _rename_attr_name(doc: XmlDoc, attr, new_local: str) -> SpanEdit:
    # 접두사가 있으면 그 뒤의 이름만 바꾼다
    start = attr.start + (len(attr.prefix.encode(doc.encoding)) + 1 if attr.prefix else 0)
    return SpanEdit(start, attr.name_end, new_local.encode(doc.encoding))


def fix_spring_xml(data: bytes, rules) -> tuple[bytes, int]:
    """Spring XML 하나에 7절의 고침을 적용하고 (새 바이트, 고친 수)를 반환한다.
    읽지 못하는 파일과 ``<beans>``가 루트가 아닌 파일은 그대로 반환한다."""
    doc, _problem = parse_xml(data, rules)
    if doc is None or doc.root.local != "beans":
        return data, 0
    edits = fix_edits(doc, rules)
    if not edits:
        return data, 0
    return apply_spans(data, edits), len(edits)


def fix_edits(doc: XmlDoc, rules) -> list[SpanEdit]:
    """읽은 Spring XML에 적용할 7절의 고침을 구간 편집 목록으로 반환한다. 편집 하나가 고침 하나다.
    루트가 ``<beans>``가 아니면 빈 목록이다."""
    if doc.root.local != "beans":
        return []
    rules = cached(rules)
    classes = {str(k): str(v) for k, v in (rules.get("xml_fixes.classes", {}) or {}).items()}
    prop_renames = {str(k): {str(a): str(b) for a, b in (v or {}).items()}
                    for k, v in (rules.get("xml_fixes.properties", {}) or {}).items() if isinstance(v, dict)}
    attr_renames = {str(k): {str(a): str(b) for a, b in (v or {}).items()}
                    for k, v in (rules.get("xml_fixes.attributes", {}) or {}).items() if isinstance(v, dict)}
    ref_local = bool(rules.get("xml_fixes.ref_local", True))
    beans_ns = doc.root.ns
    edits: list[SpanEdit] = []
    for el in doc.elements:
        if el.ns == beans_ns and el.local == "bean":
            ca = el.attr("class")
            cls = ca.value.strip() if ca is not None and ca.plain else ""
            if cls in classes and ca is not None:
                edits.append(SpanEdit(ca.vstart, ca.vend, classes[cls].encode(doc.encoding)))
            renames = prop_renames.get(cls, {})
            if renames:
                edits += _property_renames(doc, el, renames)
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
    return edits


def _property_renames(doc: XmlDoc, el, renames: dict[str, str]) -> list[SpanEdit]:
    edits: list[SpanEdit] = []
    present = {ch.get("name") for ch in el.children if ch.ns == doc.root.ns and ch.local == "property"}
    present |= {a.local.removesuffix("-ref") for a in el.attrs if a.ns == P_NS}
    for ch in el.children:
        if ch.ns != doc.root.ns or ch.local != "property":
            continue
        na = ch.attr("name")
        if na is None or not na.plain:
            continue
        new = renames.get(na.value)
        # 새 이름의 속성이 이미 있으면 둘이 겹치므로 바꾸지 않는다
        if new and new not in present:
            edits.append(SpanEdit(na.vstart, na.vend, new.encode(doc.encoding)))
    for a in el.attrs:
        if a.ns != P_NS:
            continue
        base, ref = (a.local[:-4], "-ref") if a.local.endswith("-ref") else (a.local, "")
        new = renames.get(base)
        if new and new not in present:
            edits.append(_rename_attr_name(doc, a, new + ref))
    return edits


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

