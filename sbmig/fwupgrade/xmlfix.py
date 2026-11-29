"""남는 Spring XML과 logback 설정에서 새 라이브러리에 없는 클래스 이름과 속성을 고치는 모듈.
고치는 요소의 바이트만 바꾸고 나머지는 그대로 둔다.

Contract: docs/FW-UPGRADE.md section 7, table ``xml_fixes`` of the rules file. Every ``<bean>`` at any depth (inner
beans too) in the namespace of the ``<beans>`` root is looked at:
- ``class`` equal to a key of ``xml_fixes.classes`` gets the new name (full names only);
- a rename whose new class differs in properties (the pool class of ``xml_fixes.properties`` with its property
  renames, the JSON view classes of ``xml_fixes.bare_only``) only for a stand-alone bean (``fix_plan``, decided
  with one tree-wide ``FixScope``); every other bean of such a class is named;
- ``<ref local="x"/>`` (and ``<idref local>``, removed from the beans schema at the same time) becomes
  ``bean="x"`` when ``xml_fixes.ref_local`` is true;
- an attribute of ``xml_fixes.attributes`` on an element of that local name (any namespace) is renamed.
Each changed attribute counts as one fix. A file that cannot be parsed is returned unchanged with 0."""
from __future__ import annotations

from dataclasses import dataclass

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

# 새 클래스에 없는 속성이 많아 속성을 하나도 정하지 않은 빈만 바꾸는 클래스(규칙에 없을 때 쓴다)
DEFAULT_BARE_ONLY = ("org.springframework.web.servlet.view.json.MappingJacksonJsonView",
                     "org.springframework.web.servlet.view.json.MappingJackson2JsonView")


def _rename_attr_name(doc: XmlDoc, attr, new_local: str) -> SpanEdit:
    # 접두사가 있으면 그 뒤의 이름만 바꾼다
    start = attr.start + (len(attr.prefix.encode(doc.encoding)) + 1 if attr.prefix else 0)
    return SpanEdit(start, attr.name_end, new_local.encode(doc.encoding))


def fix_spring_xml(data: bytes, rules, scope: FixScope | None = None) -> tuple[bytes, int]:
    """Spring XML 하나에 7절의 고침을 적용하고 (새 바이트, 고친 수)를 반환한다.
    읽지 못하는 파일과 ``<beans>``가 루트가 아닌 파일은 그대로 반환한다."""
    new, n, _skipped = fix_spring_xml_report(data, rules, scope)
    return new, n


def fix_spring_xml_report(data: bytes, rules, scope: FixScope | None = None) -> tuple[bytes, int, list[str]]:
    """``fix_spring_xml``과 같고, 고치지 않은 빈 이름(``xml-fix-not-applied``)을 함께 반환한다.
    ``scope``가 없으면 이 파일만 보고 판단한다."""
    doc, _problem = parse_xml(data, rules)
    if doc is None or doc.root.local != "beans":
        return data, 0, []
    edits, skipped = fix_plan(doc, rules, scope if scope is not None else local_scope([doc]))
    if not edits:
        return data, 0, skipped
    return apply_spans(data, edits), len(edits), skipped


@dataclass(frozen=True)
class FixScope:
    """속성 이름이 바뀌는 클래스 이름 바꾸기를 판단하는 범위. 프로젝트 전체에서 한 번 만든다.

    ``parents_named`` = every name a kept Spring XML file of the tree uses as ``parent`` (inner beans included)
    plus the target of every ``<alias>`` (an aliased bean counts as possibly inherited from); ``complete`` = every
    one of those files could be read. Built by the pipeline from ``contextxml.parent_refs`` over the tree's kept
    XML files and handed to every place that fixes XML."""
    parents_named: frozenset = frozenset()
    complete: bool = True


def local_scope(docs: list[XmlDoc]) -> FixScope:
    """주어진 문서만 보고 범위를 만든다. 프로젝트 전체 범위를 받지 못한 호출이 쓴다."""
    names: set[str] = set()
    for doc in docs:
        names |= parent_refs_of(doc)
    return FixScope(frozenset(names), True)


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
    return el.get("id") or next(iter(split_names(el.get("name"))), "") or el.get("class").strip().rsplit(".", 1)[-1]


def fix_edits(doc: XmlDoc, rules, scope: FixScope | None = None) -> list[SpanEdit]:
    """읽은 Spring XML에 적용할 7절의 고침을 구간 편집 목록으로 반환한다. 편집 하나가 고침 하나다.
    루트가 ``<beans>``가 아니면 빈 목록이다. ``scope``가 없으면 이 파일만 보고 판단한다."""
    return fix_plan(doc, rules, scope if scope is not None else local_scope([doc]))[0]


def fix_plan(doc: XmlDoc, rules, scope: FixScope | None) -> tuple[list[SpanEdit], list[str]]:
    """7절의 고침과 고치지 않은 빈 이름을 반환한다. 이름은 ``xml-fix-not-applied`` 항목에 쓴다.
    항목에 쓸 수 없는 이름의 빈은 빈 문자열로 한 번씩 들어 있다. 이름 없이 이유만 쓰라는 뜻이다.
    ``scope``가 None이면 판단할 수 없는 것으로 보고 조심해야 하는 이름 바꾸기를 하지 않는다.

    A rename whose new class differs in properties (every class of ``xml_fixes.properties``, and the JSON view
    classes of ``xml_fixes.bare_only``) is made only for a stand-alone bean: its own ``class`` is the old class, it
    has no ``parent`` attribute, is not ``abstract``, none of its id and names is in ``scope.parents_named``, and
    ``scope.complete``. A JSON view must also set no property, ``p:`` / ``c:`` attribute or constructor argument.
    Nothing follows a ``parent`` chain. Every bean of such an old class that is not renamed is named, and so is a
    bean with a ``parent`` attribute that sets a property one of the renames would change (its parent may be one).
    The scheduler classes, ``<ref local>`` and the mongo attribute are changed as before: their old forms no longer
    exist, so the edit cannot make a start worse."""
    if doc.root.local != "beans":
        return [], []
    rules = cached(rules)
    classes = {str(k): str(v) for k, v in (rules.get("xml_fixes.classes", {}) or {}).items()}
    prop_renames = {str(k): {str(a): str(b) for a, b in (v or {}).items()}
                    for k, v in (rules.get("xml_fixes.properties", {}) or {}).items() if isinstance(v, dict)}
    attr_renames = {str(k): {str(a): str(b) for a, b in (v or {}).items()}
                    for k, v in (rules.get("xml_fixes.attributes", {}) or {}).items() if isinstance(v, dict)}
    bare_only = set(rules.strs("xml_fixes.bare_only") or DEFAULT_BARE_ONLY)
    ref_local = bool(rules.get("xml_fixes.ref_local", True))
    renamed_props = {name for m in prop_renames.values() for name in m}
    beans_ns = doc.root.ns
    edits: list[SpanEdit] = []
    skipped: list[str] = []
    for el in doc.elements:
        if el.ns == beans_ns and el.local == "bean":
            ca = el.attr("class")
            cls = ca.value.strip() if ca is not None and ca.plain else ""
            careful = cls in prop_renames or cls in bare_only
            if cls in classes and ca is not None:
                if not careful:
                    edits.append(SpanEdit(ca.vstart, ca.vend, classes[cls].encode(doc.encoding)))
                elif _stand_alone(doc, el, scope) and (cls not in bare_only or _bare(doc, el)):
                    edits.append(SpanEdit(ca.vstart, ca.vend, classes[cls].encode(doc.encoding)))
                    edits += _property_renames(doc, el, prop_renames.get(cls, {}))
                else:
                    skipped.append(_label(el))
            elif el.attr("parent") is not None and renamed_props & _set_props(doc, el):
                # 부모가 이름이 바뀌는 클래스일 수 있다. 사슬은 따라가지 않고 알린다
                skipped.append(_label(el))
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
    # 안전한 이름이 없는 빈도 하나씩 빈 문자열로 남긴다. 이름 없이 이유만이라도 쓰게 한다
    unique = list(dict.fromkeys(skipped))
    safe = safe_names(unique)
    return edits, safe + [""] * (len(unique) - len(safe))


def _stand_alone(doc: XmlDoc, el: XmlElement, scope: FixScope | None) -> bool:
    """다른 빈과 상속으로 이어지지 않은 빈이면 True를 반환한다. 범위가 없거나 다 읽지 못했으면 False다."""
    if scope is None or not scope.complete:
        return False
    if el.attr("parent") is not None or el.get("abstract").strip() == "true":
        return False
    names = {el.get("id"), *split_names(el.get("name"))} - {""}
    return not (names & scope.parents_named)


def _bare(doc: XmlDoc, el: XmlElement) -> bool:
    """속성, ``p:`` / ``c:`` 속성, 생성자 인수가 하나도 없는 빈이면 True를 반환한다."""
    if any(ch.local in ("property", "constructor-arg") for ch in el.children):
        return False
    return not any(a.ns in (P_NS, C_NS) for a in el.attrs)


def _set_props(doc: XmlDoc, el) -> set[str]:
    out = {ch.get("name") for ch in el.children if ch.ns == doc.root.ns and ch.local == "property"}
    return out | {a.local.removesuffix("-ref") for a in el.attrs if a.ns == P_NS}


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

