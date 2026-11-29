"""남는 Spring XML과 logback 설정에서 새 라이브러리에 없는 클래스 이름과 속성을 고치는 모듈.
고치는 요소의 바이트만 바꾸고 나머지는 그대로 둔다.

Contract: docs/FW-UPGRADE.md section 7, table ``xml_fixes`` of the rules file. Every ``<bean>`` at any depth (inner
beans too) in the namespace of the ``<beans>`` root is looked at:
- ``class`` equal to a key of ``xml_fixes.classes`` gets the new name (full names only);
- for a class of ``xml_fixes.properties`` (the name before the rename) the ``<property name>`` and ``p:``
  attributes (``p:x`` and ``p:x-ref``) are renamed on every bean whose class resolves to it through ``parent``
  (``FixScope``: the files seen together); beans that cannot be judged are named (``fix_plan``);
- ``<ref local="x"/>`` (and ``<idref local>``, removed from the beans schema at the same time) becomes
  ``bean="x"`` when ``xml_fixes.ref_local`` is true;
- an attribute of ``xml_fixes.attributes`` on an element of that local name (any namespace) is renamed.
Each changed attribute counts as one fix. A file that cannot be parsed is returned unchanged with 0."""
from __future__ import annotations

from sbmig.fwupgrade.contextxml import (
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


def _rename_attr_name(doc: XmlDoc, attr, new_local: str) -> SpanEdit:
    # 접두사가 있으면 그 뒤의 이름만 바꾼다
    start = attr.start + (len(attr.prefix.encode(doc.encoding)) + 1 if attr.prefix else 0)
    return SpanEdit(start, attr.name_end, new_local.encode(doc.encoding))


def fix_spring_xml(data: bytes, rules) -> tuple[bytes, int]:
    """Spring XML 하나에 7절의 고침을 적용하고 (새 바이트, 고친 수)를 반환한다.
    읽지 못하는 파일과 ``<beans>``가 루트가 아닌 파일은 그대로 반환한다."""
    new, n, _skipped = fix_spring_xml_report(data, rules)
    return new, n


def fix_spring_xml_report(data: bytes, rules) -> tuple[bytes, int, list[str]]:
    """``fix_spring_xml``과 같고, 상속 때문에 고치지 못한 빈 이름(``xml-fix-not-applied``)을 함께 반환한다."""
    doc, _problem = parse_xml(data, rules)
    if doc is None or doc.root.local != "beans":
        return data, 0, []
    edits, skipped = fix_plan(doc, rules, FixScope([doc]))
    if not edits:
        return data, 0, skipped
    return apply_spans(data, edits), len(edits), skipped


class FixScope:
    """함께 보는 파일들의 빈 이름과 ``parent`` 사슬을 담는 클래스. 7절의 속성 이름 바꾸기가 상속을 따라가게 한다.

    ``complete`` = every file of the context is in ``docs``. Resolution is memoised: every bean is walked once
    (a chain stops at a bean with its own class, a missing parent or a cycle), so a scope costs O(beans)."""

    def __init__(self, docs: list[XmlDoc], *, complete: bool = True) -> None:
        self.complete = complete
        self.by_name: dict[str, XmlElement] = {}
        self.parents: set[str] = set()
        for doc in docs:
            for el in doc.elements:
                if el.ns != doc.root.ns or el.local != "bean":
                    continue
                for n in [el.get("id"), *split_names(el.get("name"))]:
                    if n and n not in self.by_name:
                        self.by_name[n] = el
                if el.get("parent").strip():
                    self.parents.add(el.get("parent").strip())
        self._memo: dict[int, tuple[str, XmlElement | None]] = {}

    def resolve(self, el: XmlElement) -> tuple[str, XmlElement | None]:
        """빈의 클래스를 정하는 빈을 찾는다. (``class``, 그 빈) 또는 (``missing`` | ``cycle`` | ``none``, None)이다."""
        path: list[XmlElement] = []
        seen: set[int] = set()
        cur = el
        while True:
            if id(cur) in self._memo:
                res = self._memo[id(cur)]
                break
            if cur.get("class").strip():
                res = ("class", cur)
                break
            seen.add(id(cur))
            path.append(cur)
            parent = cur.get("parent").strip()
            if not parent:
                res = ("none", None)
                break
            nxt = self.by_name.get(parent)
            if nxt is None:
                res = ("missing", None)
                break
            if id(nxt) in seen:
                res = ("cycle", None)
                break
            cur = nxt
        for x in path:
            self._memo[id(x)] = res
        self._memo.setdefault(id(cur), res)
        return res

    def inherited(self, el: XmlElement) -> bool:
        """이 빈이 추상 빈이거나 다른 빈이 ``parent``로 쓰면 True를 반환한다."""
        names = {el.get("id"), *split_names(el.get("name"))} - {""}
        return el.get("abstract").strip() == "true" or bool(names & self.parents)


def _label(el: XmlElement) -> str:
    return el.get("id") or next(iter(split_names(el.get("name"))), "")


def fix_edits(doc: XmlDoc, rules, scope: FixScope | None = None) -> list[SpanEdit]:
    """읽은 Spring XML에 적용할 7절의 고침을 구간 편집 목록으로 반환한다. 편집 하나가 고침 하나다.
    루트가 ``<beans>``가 아니면 빈 목록이다. ``scope``가 없으면 이 파일만 보고 상속을 따라간다."""
    return fix_plan(doc, rules, scope or FixScope([doc]))[0]


def fix_plan(doc: XmlDoc, rules, scope: FixScope) -> tuple[list[SpanEdit], list[str]]:
    """7절의 고침과 상속 때문에 고치지 않은 빈 이름을 반환한다. 이름은 ``xml-fix-not-applied`` 항목에 쓴다.

    The property renames of a renamed class (``xml_fixes.properties``) apply to every bean whose class resolves to
    it through its ``parent`` chain in ``scope`` (``p:`` attributes included). When the scope is not complete, a bean
    of such a class that is abstract or named as ``parent`` keeps its class (unseen children may inherit it) and
    the bean and its family in the scope are named. A bean whose ``parent`` is not in the scope (or is a cycle) and
    that sets a property some rename would change is named too: its parent may be renamed where it is seen.
    The other section 7 classes (JSON view, scheduler beans) only change the class: nothing to inherit wrongly."""
    if doc.root.local != "beans":
        return [], []
    rules = cached(rules)
    classes = {str(k): str(v) for k, v in (rules.get("xml_fixes.classes", {}) or {}).items()}
    prop_renames = {str(k): {str(a): str(b) for a, b in (v or {}).items()}
                    for k, v in (rules.get("xml_fixes.properties", {}) or {}).items() if isinstance(v, dict)}
    attr_renames = {str(k): {str(a): str(b) for a, b in (v or {}).items()}
                    for k, v in (rules.get("xml_fixes.attributes", {}) or {}).items() if isinstance(v, dict)}
    ref_local = bool(rules.get("xml_fixes.ref_local", True))
    renamed_props = {name for m in prop_renames.values() for name in m}
    beans_ns = doc.root.ns
    edits: list[SpanEdit] = []
    skipped: list[str] = []

    def held_back(root_el: XmlElement) -> bool:
        # 보지 못한 파일의 자식이 물려받을 수 있는 빈은 바꾸지 않는다
        return not scope.complete and scope.inherited(root_el)

    for el in doc.elements:
        if el.ns == beans_ns and el.local == "bean":
            ca = el.attr("class")
            cls = ca.value.strip() if ca is not None and ca.plain else ""
            if cls in classes and ca is not None:
                if cls in prop_renames and held_back(el):
                    skipped.append(_label(el))
                else:
                    edits.append(SpanEdit(ca.vstart, ca.vend, classes[cls].encode(doc.encoding)))
            kind, root_el = scope.resolve(el)
            if kind == "class" and root_el is not None:
                rc = root_el.attr("class")
                root_cls = rc.value.strip() if rc is not None and rc.plain else ""
                renames = prop_renames.get(root_cls, {})
                if renames:
                    if held_back(root_el):
                        skipped.append(_label(el))
                    else:
                        edits += _property_renames(doc, el, renames)
            elif kind in ("missing", "cycle") and renamed_props & _set_props(doc, el):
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
    return edits, safe_names(list(dict.fromkeys(skipped)))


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

