"""DispatcherServlet의 컨텍스트 XML에서 프레임워크 컨트롤러 설정을 알아보고 Boot 설정 키로 바꾸는 모듈.
알아본 빈을 뺀 나머지는 7절의 고침을 적용해서 그대로 가져갈 수 있게 돌려준다.

Contract: docs/FW-UPGRADE.md section 5.1, ``DispatcherFile`` in ``model.py``. A shape is recognised all or
nothing, from top-level declarations outside ``<beans profile>`` only:
- mvc: one ``SimpleUrlHandlerMapping`` (properties ``mappings`` / ``urlMap`` and ``order`` only) with exactly one
  mapping to a bean of class ``{Fw}SimpleController`` (no property, argument or other attribute), and exactly one
  ``InternalResourceViewResolver`` whose ``prefix`` / ``suffix`` are plain literals; its other properties may only
  be those of ``view_ignored_props`` and a ``viewClass`` whose simple name is in ``view_standard_classes``;
- json: the same mapping to ``{Fw}JsonController`` (properties only ``controller_ignored_props``), exactly one
  ``BeanNameViewResolver`` (property ``order`` only) and exactly one bean of a ``view_classes`` class without
  properties. When both shapes are present, mvc is recognised and the json beans are carried;
- restful: every bean of the REST controller class without properties or arguments is removed.
Evidence rule: a shape is recognised only when the ids and names of its beans occur nowhere else in the file
outside their own elements (``contextxml.names_outside``: attribute values, element text and comments alike).
Values written as properties must match ``_SAFE`` (path characters only). ``rest`` is the file without the
recognised beans after the section 7 fixes, empty when no declaration is left; ``whole`` is the complete file with
those fixes and ``whole_ids`` every id and name it defines (nested profiles included). In both, a handler mapping
of ``dispatcher.carried_mapping_classes`` without ``order`` gets ``dispatcher.carried_mapping_order``
(``_order_inserts``), nested profiles included; a bare ``mvc:`` element of ``dispatcher.removable_mvc`` is removed
(Spring Boot defines the same infrastructure beans). ``carried_notes`` names what was done for the
``DISPATCHER_CARRIED`` item (codes of ``DISPATCHER_CARRIED_REASONS``). ``problem``: a code of
``contextxml.UNREADABLE_REASONS`` for ``unreadable``, a code of ``DISPATCHER_REASONS`` for ``other`` when a mapping
to a framework controller was found and not recognised, else empty."""
from __future__ import annotations

import bisect
import re

from sbmig.fwupgrade.contextxml import (
    CONTEXT_NS,
    SPRING_PACKAGE,
    Decl,
    SpanIndex,
    XmlDoc,
    XmlElement,
    apply_spans,
    beans_root,
    cached,
    declarations,
    element_text,
    gc_paused,
    indentation,
    is_literal,
    legacy_edits,
    line_ending,
    names_outside,
    parse_xml,
    proxying_namespaces,
    removal_span,
    safe_names,
    split_names,
)
from sbmig.fwupgrade.model import DispatcherFile, MergeFacts, Prop, SpanEdit
from sbmig.fwupgrade.xmlfix import fix_plan

# 프레임워크 매핑이 있는데 모양을 알아보지 못한 이유 코드. ``DispatcherFile.problem``에 쓴다
DISPATCHER_REASONS = ("several-mappings", "mapping-property", "controller-property", "pattern-value",
                      "no-view-resolver", "several-view-resolvers", "view-property", "view-class", "view-value",
                      "no-json-view", "referenced-elsewhere")
# 옮긴 파일의 DISPATCHER_CARRIED 항목에 붙이는 이유 코드. order를 넣은 매핑 빈 id와 함께 쓴다
DISPATCHER_CARRIED_REASONS = ("order-set", "order-not-set", "mvc-removed", "mvc-namespace", "interceptors-scoped",
                              "application-wide", "view-resolver-conflict", "placeholder-configurer",
                              "same-class-in-root", "addresses-may-open", "root-proxying-applies",
                              "servlet-config-aware", "local-override-set", "json-view-replaced", "json-view-kept")
# Spring Boot에 이미 있는 매핑 클래스. 옮긴 것에는 order를 넣지 않고 항목에도 쓰지 않는다
BEAN_NAME_MAPPING = "BeanNameUrlHandlerMapping"
# parent 사슬을 따라가는 최대 단계
MAX_PARENT_DEPTH = 16
# URL 키를 읽는 핸들러 매핑 클래스(단순 이름). 키가 없는 매핑은 order를 넣지 않는다
MAPPING_KEY_CLASSES = ("SimpleUrlHandlerMapping",)
# 규칙에 없을 때 쓰는 값. DispatcherServlet이 타입으로 찾아 쓰던 빈의 클래스 이름 끝과 mvc 요소 이름이다
DEFAULT_WIDENING_SUFFIXES = ("ExceptionResolver", "ViewResolver", "LocaleResolver", "ThemeResolver",
                             "MultipartResolver", "HandlerAdapter")
DEFAULT_WIDENING_ELEMENTS = ("view-controller", "view-resolvers", "resources")
# 인터셉터 경로로 바꿀 수 있는 서블릿 패턴. 확장자 꼴과 경로 앞부분 꼴이다
_EXT_PATTERN = re.compile(r"^\*\.[A-Za-z0-9_.-]+$")
_PREFIX_PATTERN = re.compile(r"^/(?:[A-Za-z0-9_.~-]+/)*\*$")
DEFAULT_MAPPING_ORDER = "10"
# 설정 파일에 써도 되는 URL 패턴과 뷰 경로의 문자
_SAFE = re.compile(r"^[A-Za-z0-9_./*\-]{0,200}$")
MAPPING_PROPS = ("mappings", "urlMap", "order")
# 한 모양에서 파일 전체를 다시 찾아보는 횟수. 만든 파일에서 시간이 파일 크기의 제곱으로 늘지 않게 한다
MAX_FULL_CHECKS = 8
VIEW_RESOLVER_JSON_PROPS = ("order",)


def _plain_bean(d: Decl, allowed_props: tuple[str, ...] = ()) -> bool:
    """빈에 ``allowed_props`` 밖의 속성, 생성자 인수, 다른 자식 요소가 없으면 True를 반환한다.
    True인 빈에는 이 도구가 모르는 설정이 없다. 그래서 True일 때만 Boot 설정 키로 바꾼다."""
    bad_attr = any(a.qname not in ("id", "name", "class", "lazy-init") for a in d.el.attrs
                   if not a.qname.startswith("xmlns") and not a.prefix)
    return (not bad_attr and not d.bean.ctor_args and not d.extras
            and all(p.name in allowed_props for p in d.props))


def _mapping_entries(doc: XmlDoc, d: Decl) -> list[tuple[str, str]] | None:
    """매핑 빈의 (URL 패턴, 대상 빈 이름) 목록을 반환한다. 알 수 없는 꼴이면 None이다."""
    out: list[tuple[str, str]] = []
    for p in d.props:
        if p.name == "order":
            continue
        if p.kind == "value" and p.plain:
            for line in p.value.splitlines():
                if line.strip():
                    k, sep, v = line.partition("=")
                    if not sep:
                        return None
                    out.append((k.strip(), v.strip()))
            continue
        if p.kind != "other" or p.element is None:
            return None
        kids = [k for k in p.element.children if k.local != "description"]
        if len(kids) != 1:
            return None
        box = kids[0]
        if p.name == "mappings" and box.local == "props":
            for prop in box.children:
                text, plain = element_text(doc, prop)
                if prop.local != "prop" or not plain:
                    return None
                out.append((prop.get("key").strip(), text.strip()))
        elif p.name == "mappings" and box.local == "value":
            text, plain = element_text(doc, box)
            if not plain:
                return None
            for line in text.splitlines():
                if line.strip():
                    k, sep, v = line.partition("=")
                    if not sep:
                        return None
                    out.append((k.strip(), v.strip()))
        elif p.name == "urlMap" and box.local == "map":
            for entry in box.children:
                if entry.local != "entry":
                    return None
                target = entry.get("value-ref") or entry.get("value")
                if not target and len(entry.children) == 1 and entry.children[0].local == "ref":
                    target = entry.children[0].get("bean")
                if not target:
                    return None
                out.append((entry.get("key").strip(), target.strip()))
        else:
            return None
    return out


def _names_left(doc: XmlDoc, removed: list[Decl]) -> set[str]:
    """지우려는 빈의 이름 가운데 파일의 다른 곳에서도 쓰이는 것을 반환한다.
    빈 집합이면 지워도 된다. 하나라도 있으면 그 이름을 쓰는 곳이 깨질 수 있어서 이 모양으로 바꾸지 않는다."""
    names = {n for d in removed for n in d.defines}
    return names_outside(doc, [(d.el.start, d.el.end) for d in removed], names) if names else set()


def _refs_left(doc: XmlDoc, removed: list[Decl]) -> bool:
    """지우려는 빈의 id나 이름이 그 빈들의 요소 밖 어딘가에 나오면 True를 반환한다.
    속성 값이든 요소 글이든 가리지 않는다."""
    names = {n for d in removed for n in d.defines}
    return bool(names) and bool(names_outside(doc, [(d.el.start, d.el.end) for d in removed], names))


def _spring_simple(cls: str) -> str:
    """Spring 패키지의 클래스면 단순 이름을 반환한다. 아니면 빈 문자열이다.
    이름만 같은 프로젝트 클래스를 Spring 것으로 알아보아 지우거나 고치지 않기 위해서다."""
    cls = cls.strip()
    return cls.rsplit(".", 1)[-1] if cls.startswith(SPRING_PACKAGE) else ""


def _view_class_ok(vr: Decl, standard: list[str]) -> bool:
    """뷰 리졸버의 ``viewClass``가 Boot도 쓰는 표준 뷰 클래스면 True를 반환한다. 정하지 않았을 때도 True다."""
    for p in vr.props:
        if p.name == "viewClass":
            return p.kind == "value" and p.plain and _spring_simple(p.value) in standard
    return True


def _shape(doc: XmlDoc, decls: list[Decl], rules, which: str,
           own: frozenset = frozenset()) -> tuple[list[Decl] | None, list[Prop], str, list[str]]:
    """한 모양(mvc, json)을 알아본다. (빈 목록, 설정, 이유 코드, 이유가 가리키는 빈 이름)을 반환한다.
    알아보면 이유 코드가 비어 있다. 매핑과 컨트롤러는 있는데 알아보지 못하면 빈 목록이 None이고 이유 코드가 있다.
    가리킬 빈이 없는 이유(view resolver가 없음 등)는 이름 목록이 비어 있다."""
    spec = rules.get(f"dispatcher.shapes.{which}", {}) or {}
    mapping_classes = rules.strs("dispatcher.mapping_classes")
    controller = str(spec.get("controller", ""))
    by_name = {n: d for d in decls for n in d.defines if d.bean.element == "bean"}
    resolver_cls = str(spec.get("view_resolver", ""))
    resolvers = [d for d in decls if _spring_simple(d.bean.cls) == resolver_cls]
    view_classes = [str(x) for x in spec.get("view_classes") or []]
    json_views = [d for d in decls if _spring_simple(d.bean.cls) in view_classes]
    ignored = tuple(str(x) for x in spec.get("controller_ignored_props") or [])
    reason = ""
    names: list[str] = []
    checks = 0

    def miss(code: str, beans=()) -> None:
        # 처음 만난 이유 하나만 남긴다
        nonlocal reason, names
        if not reason:
            reason, names = code, [d.bean.id or d.bean.simple for d in beans]
    for m in decls:
        if _spring_simple(m.bean.cls) not in mapping_classes:
            continue
        entries = _entries_of(doc, m)
        if not entries:
            continue
        targets = [by_name.get(t) for _, t in entries]
        # 프로젝트가 만드는 클래스는 이름이 같아도 프레임워크의 컨트롤러가 아니다
        if not any(t is not None and t.bean.simple == controller and t.bean.cls not in own for t in targets):
            continue
        # 여기부터는 이 모양의 매핑이다. 알아보지 못하면 그 이유를 남긴다
        if len(entries) != 1:
            miss("several-mappings", [m])
            continue
        if not _plain_bean(m, MAPPING_PROPS):
            miss("mapping-property", [m])
            continue
        pattern, _target = entries[0]
        ctrl = targets[0]
        assert ctrl is not None
        if ctrl is m or not _plain_bean(ctrl, ignored):
            miss("controller-property", [ctrl])
            continue
        if not _SAFE.match(pattern):
            miss("pattern-value", [m])
            continue
        props = [Prop(str(spec.get("pattern_key")), pattern.lstrip("/"))]
        if which == "mvc":
            if len(resolvers) != 1:
                miss("no-view-resolver" if not resolvers else "several-view-resolvers", resolvers)
                continue
            vr = resolvers[0]
            view_keys = {str(k): str(v) for k, v in (spec.get("view_keys") or {}).items()}
            allowed = (*view_keys, "viewClass", *(str(x) for x in spec.get("view_ignored_props") or []))
            if not _plain_bean(vr, allowed):
                miss("view-property", [vr])
                continue
            if not _view_class_ok(vr, [str(x) for x in spec.get("view_standard_classes") or []]):
                miss("view-class", [vr])
                continue
            values = {p.name: p for p in vr.props}
            bad = False
            for name, key in view_keys.items():
                p = values.get(name)
                if p is None or p.kind != "value" or not p.plain or not _SAFE.match(p.value.strip()):
                    bad = True
                    break
                props.append(Prop(key, p.value.strip()))
            if bad:
                miss("view-value", [vr])
                continue
            group = [m, ctrl, vr]
        else:
            if len(resolvers) != 1 or len(json_views) != 1:
                miss("no-json-view", (resolvers if len(resolvers) > 1 else []) + (json_views if len(json_views) > 1 else []))
                continue
            bad_beans = ([resolvers[0]] if not _plain_bean(resolvers[0], VIEW_RESOLVER_JSON_PROPS) else []) + (
                [json_views[0]] if not _plain_bean(json_views[0]) else [])
            if bad_beans:
                miss("view-property", bad_beans)
                continue
            group = [m, ctrl, resolvers[0], json_views[0]]
        if len({id(d) for d in group}) != len(group):
            continue
        checks += 1
        if checks > MAX_FULL_CHECKS:
            # 더 찾지 않는다. 어느 빈인지는 모른다
            miss("referenced-elsewhere")
            break
        found = _names_left(doc, group)
        if found:
            miss("referenced-elsewhere", [d for d in group if set(d.defines) & found])
            continue
        return group, props, "", []
    return None, [], reason, safe_names(list(dict.fromkeys(names)))


def read_dispatcher(data: bytes, path: str, servlet: str, rules, patterns: list[str] | None = None,
                    own_classes: frozenset = frozenset()) -> DispatcherFile:
    """DispatcherServlet 하나의 컨텍스트 파일을 읽어 모양(mvc, json, other)과 Boot 설정 키를 알아낸다.
    알아본 빈을 뺀 나머지 파일은 ``rest``에 담는다. 파일이 없으면 ``missing``, 읽지 못하면 ``unreadable``이다.
    모양이 ``other``인데 프레임워크 매핑이 있었으면 알아보지 못한 이유 코드를 ``problem``에 담는다.
    ``patterns``는 그 서블릿의 URL 패턴이다. 알면 옮기는 인터셉터를 그 주소로만 좁힌다. None은 모른다는 뜻이다.
    ``own_classes``는 프로젝트가 소스나 클래스 파일을 가진 클래스다. 그런 컨트롤러는 프레임워크 것으로 보지 않는다."""
    if not data:
        return DispatcherFile(servlet=servlet, path=path, shape="missing")
    with gc_paused():
        return _read_dispatcher(data, path, servlet, cached(rules), patterns, own_classes)


def _entries_of(doc: XmlDoc, d: Decl) -> list[tuple[str, str]] | None:
    """매핑 빈의 ``mappings`` / ``urlMap`` 속성만 읽어 (키, 대상)을 반환한다. 둘 다 없거나 읽을 수 없으면 None이다.
    interceptors, order 같은 다른 속성은 키와 상관없으므로 여기서 보지 않는다."""
    only = Decl(path=d.path, el=d.el, bean=d.bean, props=[p for p in d.props if p.name in ("mappings", "urlMap")])
    return _mapping_entries(doc, only) if only.props else None


def _mapping_keys(doc: XmlDoc, d: Decl) -> list[str] | None:
    """핸들러 매핑 빈의 URL 키를 글자 그대로 반환한다. 읽을 수 없는 꼴이 하나라도 있으면 None이다.
    ``props``, ``map``/``entry``, ``key=value`` 글 꼴을 읽는다. 플레이스홀더나 SpEL이 든 키는 읽을 수 없는 것으로 본다."""
    if _spring_simple(d.bean.cls) not in MAPPING_KEY_CLASSES:
        return None
    entries = _entries_of(doc, d)
    if entries is None:
        return None
    keys = [k for k, _v in entries]
    if any(not k or "${" in k or "#{" in k for k in keys):
        return None
    return keys


def _order_allowed(doc: XmlDoc, d: Decl, patterns: list[str] | None) -> bool:
    """order를 넣어도 이 매핑이 dispatcher가 받던 주소 밖을 가져가지 않으면 True를 반환한다.
    order가 없으면 Boot의 정적 파일 매핑이 먼저 응답해서 이 매핑이 쓰이지 않는다. 그래서 되도록 넣는다.
    서블릿의 URL 패턴이나 매핑의 키를 읽을 수 없을 때도 False다. 기본 처리기를 정한 매핑도 False다.
    False면 그 빈은 고치지 않고 확인 항목으로 알린다.

    True only when the mapping has no ``defaultHandler`` / ``rootHandler``, every key is readable literal text, and
    one of these holds:
    - the patterns are the single-prefix case (``["/*"]``, the dispatcher that owns ``spring.mvc.servlet.path``);
    - the patterns include the default mapping ``/`` and every key is a literal path (no ``*``, ``?`` or ``{``):
      that dispatcher received every request no other servlet took, so a literal key was inside its addresses;
    - every pattern is an extension pattern and every key's last segment ends with one of those extensions."""
    if not patterns or any(p.name in ("defaultHandler", "rootHandler") for p in d.props):
        return False
    keys = _mapping_keys(doc, d)
    if not keys:
        return False
    if [p.strip() for p in patterns] == ["/*"]:
        return True
    # 기본 매핑(/)을 받던 dispatcher다. 다른 서블릿이 받지 않던 요청은 다 이 서블릿에 왔으므로 글자 그대로의 주소면 된다
    if "/" in [p.strip() for p in patterns]:
        return all(not any(c in k for c in "*?{") for k in keys)
    exts = []
    for p in patterns:
        p = p.strip()
        if not _EXT_PATTERN.match(p):
            return False
        exts.append(p[1:])
    return all(any(k.rsplit("/", 1)[-1].endswith(x) for x in exts) for k in keys)


def _order_inserts(doc: XmlDoc, decls: list[Decl], rules,
                   patterns: list[str] | None = None) -> tuple[list[SpanEdit], list[str], list[str]]:
    """order가 없는 핸들러 매핑 빈에 ``<property name="order">``를 넣는 편집을 만든다.
    (편집, 넣은 빈 id, 넣지 않은 빈 id)를 반환한다. 매핑이 dispatcher의 주소 밖을 가져갈 수 있으면 넣지 않는다.

    Spring Boot puts its static resource mapping for ``/**`` just above the lowest precedence; a mapping bean
    without ``order`` has the lowest one and never answers (measured on Boot 4.1.0). With an order a catch-all key
    (``/**``, a ``defaultHandler``) would answer static files and unknown addresses (measured), so the insert is made
    only under ``_order_allowed``. Beans of ``dispatcher.carried_mapping_classes`` without ``order`` (property or
    ``p:order``) are looked at, nested profiles included. The beans schema wants ``<description>`` and ``<meta>``
    first: the property goes after the leading ``description`` / ``meta`` children, indented like the bean's first
    child (else one level deeper); a self-closing bean becomes an open / close pair."""
    classes = set(rules.strs("dispatcher.carried_mapping_classes"))
    value = rules.text("dispatcher.carried_mapping_order", DEFAULT_MAPPING_ORDER).strip() or DEFAULT_MAPPING_ORDER
    if not classes or not re.fullmatch(r"-?[0-9]{1,9}", value):
        return [], [], []
    data, enc, root = doc.data, doc.encoding, doc.root
    nl = line_ending(data)
    tag = ((root.prefix + ":") if root.prefix else "") + "property"
    prop = f'<{tag} name="order" value="{value}"/>'.encode(enc)
    edits: list[SpanEdit] = []
    ids: list[str] = []
    refused: list[str] = []
    chain: _ParentChain | None = None
    for d in decls:
        el = d.el
        if d.bean.element != "bean" or el.ns != root.ns:
            continue
        # 자기 클래스가 있으면 사슬을 따라가지 않는다
        if not d.bean.cls and chain is None:
            chain = _ParentChain(doc)
        simple = _spring_simple(d.bean.cls) if d.bean.cls else chain.simple(d)
        # Spring Boot에 같은 매핑이 있으므로 주소가 그대로 응답한다. order도 넣지 않고 항목에도 쓰지 않는다
        if simple == BEAN_NAME_MAPPING or simple not in classes:
            continue
        if any(p.name == "order" for p in d.props):
            continue
        # 다른 빈이 물려받는 빈이나 물려받는 빈에는 넣지 않는다. 물려받은 order가 다른 주소를 가져갈 수 있다
        if chain is None:
            chain = _ParentChain(doc)
        inherits = el.attr("parent") is not None or el.get("abstract").strip() == "true" or chain.is_parent(d)
        if inherits or not _order_allowed(doc, d, patterns):
            refused.append(d.bean.id or simple)
            continue
        indent = indentation(data, el.start)
        first = el.children[0] if el.children else None
        child = indentation(data, first.start) if first is not None else b""
        if not child:
            child = indent + (b"\t" if indent.startswith(b"\t") else b"    ")
        lead = _leading(el, root.ns)
        if el.self_closing:
            slash = data.rfind(b"/", el.start, el.tag_end)
            close = b"</" + el.qname.encode(enc) + b">"
            edits.append(SpanEdit(slash, el.tag_end, b">" + nl + child + prop + nl + indent + close))
        else:
            at = lead[-1].end if lead else el.tag_end
            edits.append(SpanEdit(at, at, nl + child + prop))
        ids.append(d.bean.id or d.bean.simple)
    return edits, ids, refused


class _ParentChain:
    """파일 안에서 ``parent`` 사슬을 따라 빈의 클래스를 찾는 클래스. 사슬은 ``MAX_PARENT_DEPTH``까지만 따라간다.

    Bounded: each lookup follows at most ``MAX_PARENT_DEPTH`` links with a visited set (a cycle or a missing
    parent ends it as "not known"); results are memoised per bean name, so a file costs O(beans * depth)."""

    def __init__(self, doc: XmlDoc) -> None:
        self.by_name: dict[str, XmlElement] = {}
        self.parents: set[str] = set()
        for el in doc.elements:
            if el.ns != doc.root.ns or el.local != "bean":
                continue
            for n in [el.get("id"), *split_names(el.get("name"))]:
                if n and n not in self.by_name:
                    self.by_name[n] = el
            if el.get("parent").strip():
                self.parents.add(el.get("parent").strip())
        self._memo: dict[int, str] = {}

    def simple(self, d: Decl) -> str:
        """빈 클래스의 단순 이름을 반환한다. 클래스가 없으면 parent 사슬에서 찾는다. 모르면 빈 문자열이다."""
        el: XmlElement | None = d.el
        seen: set[int] = set()
        for _ in range(MAX_PARENT_DEPTH):
            if el is None or id(el) in seen:
                return ""
            if id(el) in self._memo:
                return self._memo[id(el)]
            seen.add(id(el))
            cls = el.get("class").strip()
            if cls:
                out = _spring_simple(cls)
                for x in seen:
                    self._memo[x] = out
                return out
            el = self.by_name.get(el.get("parent").strip())
        return ""

    def is_parent(self, d: Decl) -> bool:
        """다른 빈이 이 빈을 ``parent``로 쓰면 True를 반환한다. 그런 빈에 넣은 속성은 물려받는 빈에도 적용된다."""
        return bool(set(d.defines) & self.parents)


def _leading(el, ns: str) -> list:
    """빈의 맨 앞에 이어진 ``<description>``과 ``<meta>``를 반환한다. 스키마 때문에 새 속성은 이 뒤에 넣어야 한다."""
    out = []
    for c in el.children:
        if c.ns != ns or c.local not in ("description", "meta"):
            break
        out.append(c)
    return out


MVC_NS = "http://www.springframework.org/schema/mvc"


def _mvc_elements(doc: XmlDoc, decls: list[Decl], rules) -> tuple[list[SpanEdit], list[str], list[str]]:
    """옮기는 파일의 ``mvc:`` 요소를 본다. (지울 편집, 지운 요소 이름, 남긴 요소 이름)을 반환한다.
    ``dispatcher.removable_mvc``에 있고 속성도 자식 요소도 없는 것만 지운다. Spring Boot가 같은 일을 한다."""
    removable = set(rules.strs("dispatcher.removable_mvc"))
    edits: list[SpanEdit] = []
    removed: list[str] = []
    kept: list[str] = []
    for d in decls:
        el = d.el
        if el.ns != MVC_NS:
            continue
        bare = not el.children and not [a for a in el.attrs if not a.qname.startswith("xmlns")]
        if el.local in removable and bare:
            edits.append(SpanEdit(*removal_span(doc.data, el.start, el.end), b""))
            removed.append(el.local)
        else:
            kept.append(el.local)
    return edits, removed, kept


def _scoped_paths(patterns: list[str] | None) -> list[str] | None:
    """서블릿 URL 패턴을 인터셉터 경로로 바꿔 반환한다. 모르는 꼴이 하나라도 있으면 None이다.
    ``*.x``는 ``/**/*.x``, ``/x/*``는 ``/x/**``가 된다."""
    if not patterns:
        return None
    out: list[str] = []
    for p in patterns:
        p = p.strip()
        if _EXT_PATTERN.match(p):
            out.append("/**/" + p)
        elif _PREFIX_PATTERN.match(p):
            out.append(p[:-1] + "**")
        else:
            return None
    return list(dict.fromkeys(out))


def _interceptor_name(doc: XmlDoc, el) -> str:
    """확인 항목에서 인터셉터를 가리킬 이름을 정한다. 빈 id, 클래스 이름, 요소 이름 순서로 있는 것을 쓴다."""
    if el.local == "ref":
        return el.get("bean") or el.get("local") or "ref"
    if el.local == "bean":
        return el.get("id") or el.get("class").strip().rsplit(".", 1)[-1] or "bean"
    for ch in el.children:
        if ch.local in ("bean", "ref"):
            return _interceptor_name(doc, ch)
    return el.local


def _scope_interceptors(doc: XmlDoc, decls: list[Decl], patterns: list[str] | None,
                        fixes: list[SpanEdit]) -> tuple[list[SpanEdit], list[SpanEdit], list[str], list[str]]:
    """``<mvc:interceptors>`` 바로 아래의 모든 요청용 인터셉터를 서블릿 패턴으로 감싼다.
    (감싸는 편집, 남은 고침, 감싼 이름, 감싸지 못한 이름)을 반환한다.

    A direct ``<bean>`` / ``<ref>`` child becomes ``<mvc:interceptor>`` with one ``<mvc:mapping path>`` per pattern
    (``_scoped_paths``), the child's bytes inside unchanged except for the section 7 fixes that fall inside it
    (those are applied to the copy and taken out of ``fixes``). An ``<mvc:interceptor>`` keeps its own mappings and
    is named as not scoped (its paths were relative to the old servlet), as is every child when the patterns are
    unknown or of another form."""
    paths = _scoped_paths(patterns)
    data, enc = doc.data, doc.encoding
    nl = line_ending(data)
    edits: list[SpanEdit] = []
    scoped: list[str] = []
    unscoped: list[str] = []
    used: set[int] = set()
    ordered = sorted(fixes, key=lambda f: f.start)
    starts = [f.start for f in ordered]
    for d in decls:
        el = d.el
        if el.ns != MVC_NS or el.local != "interceptors":
            continue
        pre = (el.prefix + ":") if el.prefix else ""
        for ch in el.children:
            name = _interceptor_name(doc, ch)
            plain = ch.ns == doc.root.ns and ch.local in ("bean", "ref")
            if not plain or paths is None:
                if plain or (ch.ns == MVC_NS and ch.local == "interceptor"):
                    unscoped.append(name)
                continue
            # 정렬한 고침에서 이 요소 안의 것만 잘라 온다. 요소마다 전체를 훑지 않는다
            inner = ordered[bisect.bisect_left(starts, ch.start):bisect.bisect_left(starts, ch.end)]
            used.update(id(f) for f in inner)
            body = apply_spans(data[ch.start:ch.end],
                               [SpanEdit(f.start - ch.start, f.end - ch.start, f.data) for f in inner])
            indent = indentation(data, ch.start)
            step = b"\t" if indent.startswith(b"\t") else b"    "
            lines = [f'<{pre}mapping path="{x}"/>'.encode(enc) for x in paths]
            wrapped = (f"<{pre}interceptor>".encode(enc) + nl
                       + b"".join(indent + step + x + nl for x in lines) + indent + step + body + nl
                       + indent + f"</{pre}interceptor>".encode(enc))
            edits.append(SpanEdit(ch.start, ch.end, wrapped))
            scoped.append(name)
    return edits, [f for f in fixes if id(f) not in used], scoped, unscoped


def _widening(doc: XmlDoc, decls: list[Decl], rules) -> list[str]:
    """DispatcherServlet이 타입으로 찾아 쓰던 선언의 이름을 반환한다. 합친 뒤에는 모든 주소에 적용된다."""
    suffixes = tuple(rules.strs("dispatcher.widening_class_suffixes") or DEFAULT_WIDENING_SUFFIXES)
    elements = set(rules.strs("dispatcher.widening_mvc_elements") or DEFAULT_WIDENING_ELEMENTS)
    out: list[str] = []
    for d in decls:
        el = d.el
        if d.bean.element == "bean" and el.ns == doc.root.ns and d.bean.simple.endswith(suffixes):
            out.append(d.bean.id or d.bean.simple)
        elif el.ns == MVC_NS and el.local in elements:
            out.append(el.local)
    return out


def _carry(doc: XmlDoc, decls: list[Decl], rules, patterns: list[str] | None,
           fixes: list[SpanEdit]) -> tuple[list[SpanEdit], dict[str, list[str]]]:
    """서블릿 컨텍스트 파일을 애플리케이션 컨텍스트에 합칠 때 할 편집을 모두 모은다.
    매핑의 order, Boot와 겹치는 ``mvc:`` 요소, 인터셉터 범위, 이전 방식 설정 클래스, 받은 고침(``fixes``)을 다룬다.
    (편집 목록, 이유 코드별 빈 이름)을 반환한다. 두 번째 값은 무엇을 했는지 알리는 확인 항목이 된다."""
    orders, order_ids, refused = _order_inserts(doc, decls, rules, patterns)
    mvc, removed, kept = _mvc_elements(doc, decls, rules)
    gone = SpanIndex((e.start, e.end) for e in mvc)
    fixes = [f for f in fixes if not gone.inside(f.start)]
    wraps, fixes, scoped, unscoped = _scope_interceptors(doc, decls, patterns, fixes)
    # 6.2절에서 남는 이전 방식 설정 클래스는 옮기는 파일에서도 바꾼다. 설정 빈을 지우지는 않는다
    legacy: list[SpanEdit] = []
    override_set: list[str] = []
    for d in decls:
        if d.bean.element != "bean":
            continue
        edits_d, lo = legacy_edits(doc, d, rules)
        legacy += edits_d
        if lo:
            override_set.append(d.bean.id or _new_simple(edits_d[0], doc))
    wide = unscoped + _widening(doc, decls, rules) + list(_proxying(doc, decls, rules))
    notes = {"order-set": safe_names(order_ids), "order-not-set": safe_names(refused),
             "mvc-removed": safe_names(removed), "mvc-namespace": safe_names(kept),
             "interceptors-scoped": safe_names(scoped), "local-override-set": safe_names(override_set),
             "application-wide": safe_names(list(dict.fromkeys(wide)))}
    return orders + mvc + wraps + fixes + legacy, {k: v for k, v in notes.items() if v}


def _new_simple(edit: SpanEdit, doc: XmlDoc) -> str:
    """클래스를 바꾸는 편집에서 새 클래스의 단순 이름을 읽는다."""
    return edit.data.decode(doc.encoding, "replace").strip().rsplit(".", 1)[-1]


def _proxying(doc: XmlDoc, decls: list[Decl], rules) -> tuple[str, ...]:
    """주어진 선언 가운데 빈을 프록시로 감싸게 하는 요소(``aop:config`` 등)의 이름을 한 번씩 반환한다."""
    spaces = proxying_namespaces(rules)
    return tuple(dict.fromkeys(d.el.local for d in decls if d.el.local in spaces.get(d.el.ns, ())))


def _same_view(d: Decl, want: tuple, ignored: set[str], standard: list[str]) -> bool:
    """옮기는 뷰 리졸버가 mvc 모양에서 Boot 설정으로 바꾼 뷰 리졸버와 똑같이 동작하면 True를 반환한다.
    False면 두 뷰 리졸버가 서로 다른 화면 경로를 만들 수 있다. 그래서 확인 항목으로 알린다.

    All must hold: ``prefix`` and ``suffix`` are plain literals equal to ``want``; no other property (``p:``
    attributes included) than those of ``view_ignored_props``; a ``viewClass`` only when its simple name is in
    ``view_standard_classes``; no constructor argument or other child."""
    if d.bean.ctor_args or d.extras:
        return False
    vals: dict[str, object] = {}
    for p in d.props:
        if p.name in vals:
            return False
        vals[p.name] = p
    got = []
    for n in ("prefix", "suffix"):
        p = vals.pop(n, None)
        if p is None or p.kind != "value" or not p.plain or not is_literal(p.value):
            return False
        got.append(p.value.strip())
    if tuple(got) != want:
        return False
    vc = vals.pop("viewClass", None)
    if vc is not None and not (vc.kind == "value" and vc.plain and vc.value.strip().rsplit(".", 1)[-1] in standard):
        return False
    return all(name in ignored for name in vals)


def _hazards(doc: XmlDoc, decls: list[Decl], rules, merge: MergeFacts | None,
             patterns: list[str] | None = None) -> dict[str, list[str]]:
    """합치면서 달라질 수 있는 것을 이유 코드별 이름으로 반환한다. 필요한 정보가 없으면 그 이유는 쓰지 않는다."""
    out: dict[str, list[str]] = {}
    beans = [d for d in decls if d.bean.element == "bean" and d.el.ns == doc.root.ns]

    def label(d: Decl) -> str:
        return d.bean.id or d.bean.simple

    jsp = set(rules.strs("dispatcher.jsp_view_resolver_classes") or ["InternalResourceViewResolver"])
    if merge is not None and merge.mvc_view is not None:
        want = tuple(str(x) for x in merge.mvc_view)
        ignored = set(rules.strs("dispatcher.shapes.mvc.view_ignored_props"))
        standard = rules.strs("dispatcher.shapes.mvc.view_standard_classes")
        out["view-resolver-conflict"] = [label(d) for d in beans
                                         if d.bean.simple in jsp and not _same_view(d, want, ignored, standard)]
    # Spring Boot가 같은 이름의 리졸버를 따로 만든다. 옮긴 리졸버의 기본 뷰가 더는 응답하지 않을 수 있다
    conflicting = set(rules.strs("dispatcher.conflicting_view_resolver_classes"))
    cnv = [label(d) for d in beans if d.bean.simple in conflicting]
    if cnv:
        out["view-resolver-conflict"] = list(dict.fromkeys(out.get("view-resolver-conflict", []) + cnv))
    # 이름을 알리는 것뿐이므로 이름만 같은 프로젝트 클래스도 넣는다
    ph_simple = {c.rsplit(".", 1)[-1] for c in rules.strs("placeholder.spring_classes")}
    ph_simple |= set(rules.strs("placeholder.framework_classes"))
    ph_element = rules.text("placeholder.namespace_element", "property-placeholder")
    out["placeholder-configurer"] = [label(d) for d in beans if d.bean.simple in ph_simple] + [
        d.el.local for d in decls if d.el.ns == CONTEXT_NS and d.el.local == ph_element]
    if merge is not None and merge.root_classes:
        out["same-class-in-root"] = [label(d) for d in beans if d.bean.cls in merge.root_classes]
    # 그 dispatcher가 받던 주소 밖에서도 애너테이션 컨트롤러와 주소 이름 빈이 응답한다.
    # dispatcher가 / 나 /* 를 받았으면 모든 주소가 이미 그 dispatcher의 것이었다
    if patterns and not {p.strip() for p in patterns} & {"/", "/*"}:
        scans = set(rules.strs("dispatcher.scan_elements") or ["component-scan"])
        opened = []
        if any(el.ns == CONTEXT_NS and el.local in scans for el in doc.elements):
            opened.append("component-scan")
        if any(el.ns == MVC_NS and el.local == "annotation-driven" for el in doc.elements):
            opened.append("annotation-driven")
        if any(n.startswith("/") for d in beans for n in d.defines):
            opened.append("address-named-beans")
        out["addresses-may-open"] = opened
    if merge is not None and merge.root_proxying and beans:
        out["root-proxying-applies"] = [str(x) for x in merge.root_proxying]
    if merge is not None and merge.servlet_config_aware is not None:
        aware = []
        for d in beans:
            try:
                hit = bool(d.bean.cls) and bool(merge.servlet_config_aware(d.bean.cls))
            except Exception:  # noqa: BLE001
                # 클래스를 찾지 못하는 조회는 모르는 것으로 본다
                hit = False
            if hit:
                aware.append(label(d))
        out["servlet-config-aware"] = aware
    return {k: safe_names(list(dict.fromkeys(v))) for k, v in out.items() if safe_names(v)}


def carried_notes(d: DispatcherFile, rules, *, whole: bool = False, patterns: list[str] | None = None,
                  merge: MergeFacts | None = None, own_classes: frozenset = frozenset()) -> dict[str, list[str]]:
    """옮긴 파일에 한 일을 이유 코드별 이름 목록으로 반환한다. ``whole``이면 파일 전체 기준이다.
    ``patterns``와 ``own_classes``는 ``read_dispatcher``에 준 값과 같아야 한다.
    - ``order-set``: order를 넣은 핸들러 매핑 빈 id
    - ``mvc-removed``: Spring Boot가 대신하므로 지운 ``mvc:`` 요소 이름
    - ``mvc-namespace``: 남긴 ``mvc:`` 요소 이름. Spring Boot의 MVC 설정과 함께 있게 된다
    - ``interceptors-scoped``: 서블릿 패턴으로 감싼 인터셉터 이름
    - ``application-wide``: 그 서블릿에만 적용되던 것이 이제 모든 주소에 적용되는 선언 이름
    - ``order-not-set``과 합치면서 생기는 차이(``merge`` 정보가 필요한 것도 있다)는 ``DISPATCHER_CARRIED_REASONS`` 순서다
    항목에 써도 되는 이름만 담는다. ``json-view-replaced``와 ``json-view-kept``에는 이름을 쓸 수 없는 빈마다
    빈 문자열이 들어 있다.
    읽지 못한 파일이면 빈 dict다."""
    if d.shape in ("missing", "unreadable") or not d.data:
        return {}
    rules = cached(rules)
    doc, _problem = parse_xml(d.data, rules)
    if doc is None or not beans_root(doc):
        return {}
    decls = declarations(doc, d.path, rules)
    if not whole:
        gone = {id(x) for x in _recognise(doc, decls, rules, own_classes)[0]}
        decls = [x for x in decls if id(x) not in gone]
    notes = _carry(doc, decls, rules, patterns, [])[1]
    notes.update(_hazards(doc, decls, rules, merge, patterns))
    # 7절에서 바꾼 JSON 뷰와 바꾸지 못한 JSON 뷰. 옮기는 부분의 빈만 쓴다
    # 그런 클래스 이름이 파일에 없으면 고침 계획을 다시 세우지 않는다
    noted = set(rules.strs("xml_fixes.bare_only")) | set(rules.strs("xml_fixes.noted_classes"))
    planned = fix_plan(doc, rules)[1] if any(c.encode() in doc.data for c in noted) else {}
    names = {n for x in decls for n in x.defines} | {x.bean.simple for x in decls}
    for code, ids in planned.items():
        ids = [n for n in ids if n in names or n == ""]
        if ids:
            notes[code] = ids
    return {k: notes[k] for k in DISPATCHER_CARRIED_REASONS if notes.get(k)}


def ordered_ids(d: DispatcherFile, rules, *, whole: bool = False, patterns: list[str] | None = None) -> list[str]:
    """옮긴 파일에서 order를 넣은 핸들러 매핑 빈의 id를 반환한다. ``whole``이면 파일 전체 기준이다."""
    return carried_notes(d, rules, whole=whole, patterns=patterns).get("order-set", [])


def _recognise(doc: XmlDoc, all_decls: list[Decl], rules,
               own: frozenset = frozenset()) -> tuple[list[Decl], list[Prop], str, bool, str, list[str]]:
    """파일에서 프레임워크 컨트롤러 설정(mvc, json, REST)을 찾아 Boot 설정 키로 바꿀 빈을 정한다.
    (지울 빈, 대신 쓸 설정, 모양, REST 컨트롤러 여부, 알아보지 못한 이유 코드, 그 빈 이름)을 반환한다.
    모양이 ``other``면 mvc도 json도 아니다. 이때 이유 코드가 있으면 프레임워크 매핑은 있지만 바꾸지 못한 것이다."""
    decls = [d for d in all_decls if not d.profile and d.el.ns == doc.root.ns]
    removed: list[Decl] = []
    props: list[Prop] = []
    shape = "other"
    why = ""
    why_ids: list[str] = []
    for which in ("mvc", "json"):
        group, shape_props, reason, ids = _shape(doc, decls, rules, which, own)
        if group is None:
            if not why:
                why, why_ids = reason, ids
            continue
        removed += group
        props += shape_props
        shape = which
        why, why_ids = "", []
        break
    restful = False
    rest_cls = rules.text("dispatcher.restful.controller")
    rest_beans = [d for d in decls if rest_cls and d.bean.simple == rest_cls and d.bean.cls not in own
                  and _plain_bean(d)]
    if rest_beans and not _refs_left(doc, removed + rest_beans):
        removed += rest_beans
        restful = True
        props.append(Prop(rules.text("dispatcher.restful.enabled_key"), "true"))
    return removed, props, shape, restful, why, why_ids


def _read_dispatcher(data: bytes, path: str, servlet: str, rules, patterns: list[str] | None,
                     own: frozenset = frozenset()) -> DispatcherFile:
    """``read_dispatcher``의 본체다. 빈을 알아본 뒤 파일의 새 내용을 두 벌 만든다.
    - ``rest``: 알아본 빈을 뺀 나머지. 남는 선언이 없으면 빈 바이트다
    - ``whole``: 빈을 하나도 빼지 않은 파일 전체. 알아본 모양을 Boot 설정으로 바꾸지 않을 때 쓴다
    두 벌 모두 옮길 때 필요한 편집이 들어 있다. 읽지 못한 파일은 모양이 ``unreadable``이다."""
    doc, problem = parse_xml(data, rules)
    if doc is not None and not beans_root(doc):
        doc, problem = None, "not-beans-root"
    if doc is None:
        return DispatcherFile(servlet=servlet, path=path, data=data, shape="unreadable", problem=problem)
    all_decls = declarations(doc, path, rules)
    removed, props, shape, restful, why, why_ids = _recognise(doc, all_decls, rules, own)
    # 7절의 고침은 원본에서 한 번 구한다. 지우는 빈 안의 고침은 나머지 파일에 넣지 않는다
    fixes = fix_plan(doc, rules)[0]
    cuts = [SpanEdit(*removal_span(doc.data, d.el.start, d.el.end), b"") for d in removed]
    index = SpanIndex((c.start, c.end) for c in cuts)
    removed_ids = {id(d) for d in removed}
    left = [d for d in all_decls if id(d) not in removed_ids]
    # 옮겨 가는 파일에는 order, 빈 mvc 요소 빼기, 인터셉터 범위, 7절의 고침을 함께 적용한다
    # 한 번만 구한다. 나머지 파일은 지우는 빈 안에 떨어지는 편집을 뺀 것이다
    whole_edits, _ = _carry(doc, all_decls, rules, patterns, fixes)
    rest = apply_spans(doc.data, cuts + [e for e in whole_edits if not index.inside(e.start)])
    rest_ids = [n for d in left for n in d.defines]
    return DispatcherFile(servlet=servlet, path=path, data=data, shape=shape, props=props, restful=restful,
                          rest=rest if left else b"", rest_ids=rest_ids, whole=apply_spans(doc.data, whole_edits),
                          whole_ids=[n for d in all_decls for n in d.defines], problem=why,
                          problem_ids=why_ids if why else [])
