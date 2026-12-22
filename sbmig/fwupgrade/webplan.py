"""web.xml과 dispatcher XML을 Spring Boot 속성, 등록 빈, 가져올 XML 파일로 바꾸는 계획을 만드는 모듈.

Contract: docs/FW-UPGRADE.md sections 5.1 and 5.2 (items: section 10). Pure functions: the
caller parses ``web.xml`` (``sbmig.analyze.webxml.parse_web_xml``), reads the dispatcher files
(``dispatcher.read_dispatcher``), passes the raw ``web.xml`` bytes as ``data`` and writes the result.

- Nothing that ``web.xml`` declares disappears silently: every declaration becomes a property, a registration bean,
  a kept file or an item. ``ELEMENT_HANDLING`` says, per top-level element of the servlet schema, which of those
  it becomes; the model covers part of them and a second, walled pass over ``data`` covers the rest (session
  cookie and tracking mode, env entries, references, ordering, ...).
- Items never carry a sentence: ``what`` is ``<reason>`` or ``<reason>: <names>`` with a code of ``WEB_REASONS``;
  a name is written only when it consists of name characters, is short and passes the value wall.
- Registration beans come from ``sbmig.restructure.webxml_registrations.plan_registrations`` with the skip table of
  ``knowledge/config/web_xml_rules.yml`` plus one row per framework class found in the model (matched by simple
  name, keyed by the FQCN as written). Its follow-up sentences are not used; the items are rebuilt from the
  structure (model + plan fields).
- Wall: a property value is written only when its name holds no secret word and the value passes
  ``sbmig.fwconvert.datasource.may_carry_credentials`` (or is one ``${...}`` placeholder). A registration's
  init-param that fails the wall is read at start-up from ``<web.init_param_key_prefix><bean>.<param>``
  (``Environment.getRequiredProperty``), never written as a literal; an error page whose location fails it is
  not generated.
- ``DISPATCHER_CARRIED`` items are parts joined by ``ITEM_SEPARATOR`` (``"; "``): the carried bean ids, then
  the parts of ``dispatcher.carried_notes`` in the order of ``dispatcher.DISPATCHER_CARRIED_REASONS``
  (``order-set``, counted in ``counts["mapping_orders"]``; ``mvc-removed``; ``mvc-namespace``), then the near-miss
  code of an ``other`` file (``dispatcher.DISPATCHER_REASONS``). A removed ``default-servlet-handler`` writes
  ``web.default_servlet_key=true``, as a prefix-mapped single dispatcher does.
- A dispatcher file is removed only when it was understood: ``missing`` / ``unreadable`` files, and a carried file
  whose bean ids clash, stay where they are.
- Exactly one ``DispatcherServlet`` mapped to one path prefix (``/app/*``) gives ``spring.mvc.servlet.path``; any
  other mapping that Boot's ``/`` does not serve the same way is an item. An extension mapping (``*.mvc``) of a
  recognised shape is served by the framework's own handler mapping and needs nothing."""
from __future__ import annotations

import bisect
import contextvars
import dataclasses
import posixpath
import re
from collections.abc import Callable
from typing import Any

from lxml import etree

from sbmig.core.models import WebXmlModel
from sbmig.fwconvert.datasource import WALL_WORDS, may_carry_credentials
from sbmig.fwupgrade.model import DispatcherFile, Item, MergeFacts, Prop, WebPlan
from sbmig.restructure.webxml_registrations import (
    ERROR_STATUS_CODES,
    ClassInfo,
    RegistrationFacts,
    SkipRule,
    conditions_hold,
    java_string,
    load_skip_rules,
    plan_registrations,
    source_name,
)
from sbmig.restructure.webxml_registrations import (
    RULES_FILE as SKIP_RULES_FILE,
)

DEFAULT_DISPATCHER = "org.springframework.web.servlet.DispatcherServlet"
DEFAULT_SERVLET_KEY = "server.servlet.register-default-servlet"
CONTEXT_PARAM = "contextConfigLocation"
SHAPES = ("mvc", "json")
MAX_VALUE_CHARS = 1024
MAX_NAME_CHARS = 80
_SPLIT = re.compile(r"[,;\s]+")
_ONE_PLACEHOLDER = re.compile(r"^\$\{[A-Za-z0-9_.\-]{1,128}(?::[^${}\s]{0,256})?\}$")
_SAFE_FILE = re.compile(r"[^A-Za-z0-9_.\-]")
_ALNUM = re.compile(r"[^a-z0-9]")
_NAME = re.compile(r"^[A-Za-z0-9_.\-/*$]{1,80}$")
_KEY_PART = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")
_NOT_ALNUM = re.compile(r"[^a-z0-9]")
_TRAILING_LITERAL = re.compile(r'("(?:[^"\\]|\\.)*")\)$')
# 규칙 파일이 없을 때 쓰는 비밀 이름 단어. knowledge/fwupgrade/rules.yml의 web.secret_words와 같다
DEFAULT_SECRET_WORDS = ("pass", "pwd", "secret", "token", "key", "credential", "auth", "cert", "sign", "salt", "hmac",
                        "encrypt", "private", "pin")
DEFAULT_SECRET_EXACT = ("pw",)
DEFAULT_WELCOME = ("index.html", "index.htm", "index.jsp")
MAX_ITEM_NAMES = 50
_DISPATCHER_TYPES = ("REQUEST", "FORWARD", "INCLUDE", "ERROR", "ASYNC")
_WALL: contextvars.ContextVar[tuple[tuple[str, ...], frozenset[str]]] = contextvars.ContextVar(
    "fwupgrade_secret_wall", default=(DEFAULT_SECRET_WORDS, frozenset(DEFAULT_SECRET_EXACT)))
_PREFIX = re.compile(r"^/[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)*/\*$")

# 확인 항목의 사유 코드. 보고서가 이 코드를 한국어 문장으로 바꾼다
WEB_REASONS = (
    # dispatcher
    "dispatcher-file-missing", "second-dispatcher", "id-clash", "dispatcher-init-param", "dispatcher-config-class",
    "dispatcher-multipart", "dispatcher-prefix", "dispatcher-extension", "dispatcher-path",
    # init-param과 값
    "no-key", "unsafe-value", "secret-from-property", "extra-url-pattern",
    # 루트 컨텍스트 위치
    "context-location-refused", "context-location-unused",
    # 등록
    "not-registered", "boot-setting-needed", "jsp-file-servlet", "invalid-class", "filter-on-replaced-servlet",
    "filter-scope-wider", "filter-dispatcher-types", "welcome-file-not-served", "welcome-files-not-listed",
    "filter-order-differs", "filter-without-mapping", "root-files-open",
    "error-page-status", "error-page-exception", "error-page-location",
    # 세션
    "session-no-expiry", "session-config",
    # web.xml 요소
    "welcome-file", "mime-mapping", "security-constraint", "login-config", "security-role",
    "deny-uncovered-http-methods", "distributable", "resource-ref", "resource-env-ref", "env-entry", "ejb-ref",
    "ejb-local-ref", "service-ref", "message-destination-ref", "message-destination", "persistence-context-ref",
    "persistence-unit-ref", "data-source", "jms-connection-factory", "jms-destination", "mail-session",
    "connection-factory", "administered-object", "post-construct", "pre-destroy", "jsp-config", "taglib",
    "locale-encoding-mapping-list", "request-character-encoding", "response-character-encoding",
    "absolute-ordering", "module-name", "unknown-element",
    # 파일
    "parse-warning", "not-scanned", "too-large", "unparsed",
)

# DISPATCHER_CARRIED 항목의 부분을 잇는 구분자. 첫 부분은 빈 id, 다음은 "<사유>: <이름>" 또는 "<사유>"다
ITEM_SEPARATOR = "; "

# 원래 프로젝트에 선언돼 있었지만 옮기지 않은 것의 사유 코드. 담당자가 어떻게 할지 정해야 한다
NOT_CONVERTED_REASONS = tuple(r for r in WEB_REASONS if r not in (
    "second-dispatcher", "dispatcher-extension", "dispatcher-path", "secret-from-property", "filter-scope-wider",
    "filter-dispatcher-types", "filter-order-differs", "root-files-open"))
# 옮기거나 바꿨으니 확인만 하면 되는 사유 코드. WEB_REASONS는 이 둘로 빠짐없이 나뉜다
CHECK_REASONS = tuple(r for r in WEB_REASONS if r not in NOT_CONVERTED_REASONS)

# 서블릿 스키마의 최상위 요소마다 어디로 가는지. registration, property, item, ignored(실행에 영향이 없다)
ELEMENT_HANDLING: dict[str, str] = {
    "servlet": "registration", "servlet-mapping": "registration", "filter": "registration",
    "filter-mapping": "registration", "listener": "registration", "error-page": "registration",
    "context-param": "property", "session-config": "property", "display-name": "property",
    "default-context-path": "property",
    "description": "ignored", "icon": "ignored",
    **{e: "item" for e in (
        "welcome-file-list", "mime-mapping", "security-constraint", "login-config", "security-role",
        "deny-uncovered-http-methods", "distributable", "resource-ref", "resource-env-ref", "env-entry", "ejb-ref",
        "ejb-local-ref", "service-ref", "message-destination-ref", "message-destination",
        "persistence-context-ref", "persistence-unit-ref", "data-source", "jms-connection-factory",
        "jms-destination", "mail-session", "connection-factory", "administered-object", "post-construct",
        "pre-destroy", "jsp-config", "taglib", "locale-encoding-mapping-list", "request-character-encoding",
        "response-character-encoding", "absolute-ordering", "module-name")},
}
# 모델이 다루는 요소. 바이트 검사는 이 요소를 건너뛴다
_MODEL_ELEMENTS = {"servlet", "servlet-mapping", "filter", "filter-mapping", "listener", "error-page",
                   "context-param", "display-name", "welcome-file-list", "mime-mapping", "security-constraint",
                   "login-config", "distributable", "description", "icon"}
# 이름 자식 요소. 확인 항목에 요소의 이름으로 쓴다
_NAME_CHILDREN = ("env-entry-name", "res-ref-name", "resource-env-ref-name", "ejb-ref-name", "service-ref-name", "message-destination-ref-name",
                  "message-destination-name", "persistence-context-ref-name", "persistence-unit-ref-name", "name",
                  "role-name", "lifecycle-callback-method", "taglib-uri", "url-pattern", "locale")

# 속성 묶음 위에 붙이는 설명
_C_DISPATCHER = "dispatcher XML에서 옮긴 프레임워크 웹 설정"
_C_OFF = "프로젝트에 없던 주소는 열지 않는다"
_C_WEB = "web.xml 선언을 대신하는 설정"
_C_SESSION = "web.xml의 세션 설정"
_C_CONTEXT = "web.xml의 context-param"
_C_SERVLET = "web.xml의 DispatcherServlet 설정"


def _simple(cls: str) -> str:
    """클래스 이름에서 패키지와 바깥 클래스를 뺀 이름을 반환한다."""
    return (cls or "").strip().replace("$", ".").rsplit(".", 1)[-1]


def _locations(value: str) -> list[str]:
    """``contextConfigLocation`` 값 하나에 이어 쓴 여러 위치를 나눠 목록으로 반환한다."""
    return [p for p in _SPLIT.split(value or "") if p]


def _local(el: Any) -> str:
    """이름공간을 뺀 요소 이름을 반환한다. 요소가 아닌 노드면 빈 문자열이다."""
    tag = el.tag
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _webapp_relative(location: str) -> str | None:
    """``contextConfigLocation`` 항목 하나를 webapp 루트 기준 경로로 바꾼다.
    ``classpath:`` 항목은 쓰인 그대로 반환한다. 루트 밖을 가리키면 None을 반환한다."""
    loc = location.strip()
    if loc.startswith(("classpath:", "classpath*:")):
        return loc
    if ":" in loc.split("/", 1)[0]:          # file:, http: 같은 다른 위치는 다루지 않는다
        return None
    norm = posixpath.normpath(loc.lstrip("/"))
    if not norm or norm == "." or norm == ".." or norm.startswith("../"):
        return None
    return norm


def _dispatcher_classes(rules) -> set[str]:
    """DispatcherServlet으로 볼 서블릿 클래스 이름을 반환한다. 규칙에 목록이 없으면 Spring의 클래스 하나다."""
    return set(rules.strs("dispatcher.servlet_classes") or [DEFAULT_DISPATCHER])


def dispatcher_servlets(model: WebXmlModel, rules) -> list[tuple[str, str]]:
    """web.xml의 DispatcherServlet마다 컨텍스트 파일을 찾아 ``(서블릿 이름, 파일 경로)`` 목록으로 반환한다.
    경로는 webapp 루트 기준이다. ``contextConfigLocation``이 없으면 ``WEB-INF/<namespace 또는 이름>-servlet.xml``이다.
    파일이 여러 개면 파일마다 한 줄씩 반환한다. ``classpath:`` 항목은 쓰인 그대로 둔다.
    루트 밖을 가리키는 경로와 XML이 아닌 설정 클래스(``contextClass``)는 빼고 반환한다."""
    classes = _dispatcher_classes(rules)
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for s in model.servlets:
        if (s.servlet_class or "").strip() not in classes:
            continue
        if s.init_params.get("contextClass", "").strip():
            continue
        if CONTEXT_PARAM in s.init_params:
            locs = _locations(s.init_params[CONTEXT_PARAM])
        else:
            ns = s.init_params.get("namespace", "").strip()
            locs = [f"WEB-INF/{ns}.xml" if ns else f"WEB-INF/{s.name}-servlet.xml"]
        for loc in locs:
            rel = _webapp_relative(loc)
            if rel is not None and (s.name, rel) not in seen:
                seen.add((s.name, rel))
                out.append((s.name, rel))
    return out


def secret_name(name: str) -> bool:
    """이름이 비밀 값을 뜻할 수 있으면 True를 반환한다.
    영문자와 숫자만 남기고 소문자로 바꾼 이름에 ``web.secret_words``의 단어가 들어 있거나 ``web.secret_exact``와 같으면 그렇다.
    ``keyword``처럼 해롭지 않은 이름도 걸린다. 그 값은 설정 키에서 읽게 될 뿐이다."""
    words, exact = _WALL.get()
    low = _NOT_ALNUM.sub("", (name or "").lower())
    if not low:
        return False
    return low in exact or any(w in low for w in words)


def _wall_from(rules) -> tuple[tuple[str, ...], frozenset[str]]:
    """이름이 비밀 값을 뜻하는지 볼 때 쓰는 단어를 규칙에서 읽는다. 규칙에 없으면 기본 단어를 쓴다.
    (이름에 들어 있으면 걸리는 단어들, 이름과 같아야 걸리는 단어들)을 반환한다. ``secret_name``이 이 값을 쓴다."""
    words = tuple(_NOT_ALNUM.sub("", str(w).lower()) for w in (rules.strs("web.secret_words") or DEFAULT_SECRET_WORDS))
    exact = frozenset(_NOT_ALNUM.sub("", str(w).lower()) for w in (rules.strs("web.secret_exact")
                                                                    or DEFAULT_SECRET_EXACT))
    return tuple(w for w in words if w), frozenset(w for w in exact if w)


def safe_value(name: str, value: str) -> bool:
    """속성 값으로 그대로 써도 되는 값이면 True를 반환한다.
    이름에 비밀번호나 토큰을 뜻하는 말이 있으면 False다. 값은 플레이스홀더 하나이거나 인증 정보 검사를 통과해야 한다.
    줄바꿈이 있거나 너무 긴 값도 False다."""
    if secret_name(name):
        return False
    v = value or ""
    if len(v) > MAX_VALUE_CHARS or "\n" in v or "\r" in v:
        return False
    if _ONE_PLACEHOLDER.match(v.strip()):
        return True
    return not may_carry_credentials(v)


def safe_name(text: str) -> bool:
    """확인 항목에 그대로 써도 되는 이름이면 True를 반환한다.
    영문자, 숫자, ``_ . - / * $``로만 된 80자 이하의 값이고 값 검사도 통과해야 한다."""
    if not _NAME.match(text or ""):
        return False
    # 이름 문자에는 @, %, =, 공백이 없다. 그래서 값 검사는 비밀을 뜻하는 단어만 보면 같은 결과다
    low = text.lower()
    return not any(w in low for w in WALL_WORDS)


def _item(code: str, file: str, reason: str, names: list[str] | tuple[str, ...] = (), *, keys: bool = False) -> Item:
    """``<사유>: <이름>`` 꼴의 확인 항목을 만든다. 항목에 써도 되는 이름만 넣고, 남는 이름이 없으면 사유만 쓴다.
    ``keys``가 True면 이름이 설정 키라는 뜻이다. 그때는 문자만 검사한다."""
    # 설정 키는 이름 문자로만 만든다. init-param 이름은 생성 소스에도 있으므로 값 검사를 하지 않는다
    shown = [n for n in dict.fromkeys(names) if (_NAME.match(n) if keys else safe_name(n))]
    return Item(code, file, f"{reason}: {', '.join(shown)}" if shown else reason)


class _Props:
    """``application.properties``에 쓸 속성을 넣은 순서대로 모으는 클래스. 같은 키는 처음 값을 쓴다."""

    def __init__(self) -> None:
        self.rows: list[Prop] = []
        self.keys: set[str] = set()

    def add(self, key: str, value: str, comment: str) -> bool:
        """속성 하나를 더한다. 이미 있는 키면 더하지 않고 False를 반환한다. ``comment``는 파일에서 속성 위에 붙는 설명이다."""
        if key in self.keys:
            return False
        self.keys.add(key)
        self.rows.append(Prop(key=key, value=value, comment=comment))
        return True


def _framework_rules(model: WebXmlModel, rules,
                     own_classes: frozenset[str] = frozenset()) -> dict[str, tuple[str, dict]]:
    """모델에 나온 프레임워크 클래스를 찾아 ``{FQCN: (종류, 규칙 행)}``으로 반환한다. 단순 이름으로 맞춘다.
    프로젝트에 소스나 class 파일이 있는 클래스(``own_classes``)는 이름이 같아도 프레임워크 것으로 보지 않는다.

    `own_classes` holds the web.xml class names as written (trimmed); the pipeline fills it."""
    filters = rules.get("web.filters", {}) or {}
    servlets = rules.get("web.servlets", {}) or {}
    found: dict[str, tuple[str, dict]] = {}
    for f in model.filters:
        row = filters.get(_simple(f.filter_class))
        if isinstance(row, dict) and f.filter_class.strip() not in own_classes:
            found[f.filter_class] = ("filter", row)
    for s in model.servlets:
        row = servlets.get(_simple(s.servlet_class or ""))
        if isinstance(row, dict) and s.servlet_class and s.servlet_class.strip() not in own_classes:
            found[s.servlet_class] = ("servlet", row)
    return found


def _skip_table(fw: dict[str, tuple[str, dict]]) -> dict[str, SkipRule]:
    """등록 클래스를 만들지 않을 필터와 서블릿의 표를 반환한다. 클래스 이름으로 찾는다.
    일반 이관이 쓰는 표에, 새 버전의 사내 프레임워크가 스스로 등록하는 클래스를 더한 것이다.
    필터 행에는 등록 대신 쓸 속성도 담는다. 서블릿의 속성은 따로 만든다."""
    from sbmig.core.config import PACKAGE_ROOT
    table = dict(load_skip_rules(PACKAGE_ROOT / SKIP_RULES_FILE))
    for fqcn, (kind, row) in fw.items():
        if kind == "filter" and row.get("like") and row["like"] in table:
            like = table[row["like"]]
            table[fqcn] = SkipRule(cls=fqcn, reason=f"the framework's Boot line uses {like.cls.rsplit('.', 1)[-1]}'s "
                                   f"settings: {like.reason}", property=like.property,
                                   properties=dict(like.properties), set=dict(like.set))
        elif kind == "filter":
            sets = {str(k): str(v) for k, v in (row.get("set") or {}).items()}
            table[fqcn] = SkipRule(cls=fqcn, reason="the framework's Boot line registers it", set=sets)
        else:
            # 서블릿 속성은 아래에서 직접 만든다. 여기서는 등록만 막는다
            table[fqcn] = SkipRule(cls=fqcn, reason="the framework's Boot line registers it")
    return table


def _servlet_props(s, row: dict, props: _Props, items: list[Item], src: str) -> None:
    """프레임워크 서블릿 하나를 ``<prefix>.*`` 속성으로 옮긴다. 맞는 키가 없는 init-param은 확인 항목으로 남긴다."""
    prefix = str(row.get("prefix") or "").strip(".")
    if not prefix:
        return
    comment = "web.xml의 프레임워크 서블릿을 대신하는 설정"
    props.add(f"{prefix}.enabled", "true", comment)
    pats = list(s.url_patterns)
    if pats:
        if safe_value("url-pattern", pats[0]):
            props.add(f"{prefix}.url-pattern", pats[0], comment)
        else:
            items.append(_item("WEB_INIT_PARAM", src, "unsafe-value", [f"{s.name}.url-pattern"]))
        if len(pats) > 1:
            items.append(_item("WEB_FOLLOWUP", src, "extra-url-pattern", [s.name]))
    keys = {_ALNUM.sub("", str(k).lower()): str(k) for k in row.get("keys") or []}
    no_key: list[str] = []
    unsafe: list[str] = []
    for pname in sorted(s.init_params):
        key = keys.get(_ALNUM.sub("", pname.lower()))
        value = s.init_params[pname].strip()
        if not key:
            no_key.append(f"{s.name}.{pname}")
        elif not value or not safe_value(pname, value):
            unsafe.append(f"{s.name}.{pname}")
        else:
            props.add(f"{prefix}.{key}", value, comment)
    if no_key:
        items.append(_item("WEB_INIT_PARAM", src, "no-key", no_key))
    if unsafe:
        items.append(_item("WEB_INIT_PARAM", src, "unsafe-value", unsafe))


def _carried_name(servlet: str, used: set[str], resources_dir: str) -> str:
    """리소스 폴더로 옮길 dispatcher XML의 새 경로를 서블릿 이름으로 만든다. 이미 쓴 이름이면 번호를 붙인다.
    정한 이름은 ``used``에 더한다."""
    base = _SAFE_FILE.sub("_", servlet).lstrip(".") or "dispatcher"
    name, i = f"{base}-servlet.xml", 2
    while name in used:
        name, i = f"{base}-servlet-{i}.xml", i + 1
    used.add(name)
    return f"{resources_dir.rstrip('/')}/{name}"


# ---- web.xml 바이트 검사 ----------------------------------------------------------------------------------


def _raw_root(data: bytes, rules) -> tuple[Any, str]:
    """web.xml 바이트를 안전하게 파싱해 루트 요소를 반환한다. 실패하면 ``(None, 사유 코드)``를 반환한다.
    외부 엔티티, DTD, 네트워크는 쓰지 않는다. 크기 상한을 넘으면 읽지 않는다."""
    cap = int(rules.get("files.max_xml_kb", 4096) or 4096) * 1024
    if len(data) > cap:
        return None, "too-large"
    for recover in (False, True):
        parser = etree.XMLParser(load_dtd=False, no_network=True, resolve_entities=False, remove_comments=True,
                                 remove_pis=True, huge_tree=False, recover=recover)
        try:
            root = etree.fromstring(data, parser)
        except (etree.XMLSyntaxError, ValueError):
            continue
        if root is not None and _local(root) == "web-app":
            return root, ""
    return None, "unparsed"


def _text(el: Any, name: str) -> str:
    """바로 아래 자식 가운데 이름이 ``name``인 첫 요소의 글을 반환한다. 없으면 빈 문자열이다."""
    for c in el:
        if _local(c) == name:
            return "".join(c.itertext()).strip()
    return ""


def _element_names(el: Any) -> list[str]:
    """옮기지 못한 web.xml 요소를 확인 항목에서 무엇이라고 부를지 정한다. 이름을 담은 자식이나 요소의 글을 쓴다.
    쓸 이름이 없으면 빈 목록이다. 그때 항목에는 사유만 남는다."""
    for n in _NAME_CHILDREN:
        t = _text(el, n)
        if t:
            return [t]
    t = "".join(el.itertext()).strip() if len(el) == 0 else ""
    return [t] if t else []


def _session_extras(sc: Any, rules, props: _Props, items: list[Item], src: str) -> None:
    """session-config의 cookie-config와 tracking-mode를 Boot 속성으로 옮긴다. 모르는 자식은 확인 항목으로 남긴다."""
    cookie_keys = rules.get("web.session_cookie", {}) or {}
    left: list[str] = []
    modes: list[str] = []
    for child in sc:
        name = _local(child)
        if name in ("session-timeout", ""):
            continue
        if name == "tracking-mode":
            mode = "".join(child.itertext()).strip().upper()
            if mode in ("COOKIE", "URL", "SSL"):
                modes.append(mode.lower())
            else:
                left.append("tracking-mode")
            continue
        if name != "cookie-config":
            left.append(name)
            continue
        for c in child:
            cname = _local(c)
            if not cname:
                continue
            value = "".join(c.itertext()).strip()
            key = cookie_keys.get(cname)
            if cname == "max-age" and re.fullmatch(r"-?\d{1,10}", value):
                value = f"{value}s"
            if key and value and safe_value(cname, value):
                props.add(str(key), value, _C_SESSION)
            elif key and value:
                items.append(_item("WEB_INIT_PARAM", src, "unsafe-value", [f"cookie-config.{cname}"]))
            else:
                left.append(f"cookie-config.{cname}")
    if modes:
        props.add(rules.text("web.session_tracking_key", "server.servlet.session.tracking-modes"),
                  ",".join(dict.fromkeys(modes)), _C_SESSION)
    if left:
        items.append(_item("WEB_FOLLOWUP", src, "session-config", left))


def _raw_pass(data: bytes | None, rules, props: _Props, items: list[Item], src: str) -> Any:
    """모델이 다루지 않는 web.xml 요소를 바이트에서 찾아 속성이나 확인 항목으로 남긴다. 읽은 루트 요소를 반환한다.
    파일을 읽지 못하면 확인 항목 하나를 남기고 None을 반환한다."""
    if data is None:
        items.append(_item("WEB_FOLLOWUP", src, "not-scanned"))
        return None
    root, problem = _raw_root(data, rules)
    if root is None:
        items.append(_item("WEB_FOLLOWUP", src, problem))
        return None
    found: dict[str, list[str]] = {}
    for el in root:
        name = _local(el)
        if not name or name in _MODEL_ELEMENTS:
            continue
        if name == "session-config":
            _session_extras(el, rules, props, items, src)
            continue
        if name == "default-context-path":
            value = "".join(el.itertext()).strip()
            if value and safe_value(name, value):
                props.add(str(rules.get("web.context_path_key", "server.servlet.context-path")), value, _C_WEB)
            elif value:
                items.append(_item("WEB_INIT_PARAM", src, "unsafe-value", [name]))
            continue
        reason = name if ELEMENT_HANDLING.get(name) == "item" else "unknown-element"
        names = _element_names(el) if reason != "unknown-element" else [name]
        found.setdefault(reason, []).extend(names)
    for reason, names in found.items():
        items.append(_item("WEB_FOLLOWUP", src, reason, names))
    return root


# ---- 등록 계획에서 확인 항목 만들기 ----------------------------------------------------------------------------


def _registration_items(model: WebXmlModel, reg, table: dict[str, SkipRule], facts: RegistrationFacts,
                        items: list[Item], src: str, scanned: bool, welcome_known: bool = False) -> None:
    """등록 클래스로 옮기지 못했거나 동작이 달라질 수 있는 web.xml 선언을 찾아 확인 항목으로 남긴다.
    등록 계획(``plan_registrations``)은 항목을 만들지 않는다. 그래서 web.xml의 선언과 계획을 비교해서 찾는다."""
    def add(reason: str, names: list[str]) -> None:
        items.append(_item("WEB_FOLLOWUP", src, reason, names))

    not_registered, needs_setting = [], []
    filter_params = {f.name: f.init_params for f in model.filters}
    for s in reg.skipped:
        rule = table.get(s["cls"])
        if rule is None or rule.cls.endswith("DispatcherServlet"):
            continue
        params = filter_params.get(s["name"], {})
        if rule.requires and not conditions_hold(rule.requires, facts, [s["name"], params.get("targetBeanName", "")]):
            not_registered.append(s["name"])
        elif rule.property and not (rule.properties or rule.set) or rule.property and not facts.filter_properties:
            needs_setting.append(s["name"])
    if not_registered:
        add("not-registered", not_registered)
    if needs_setting:
        add("boot-setting-needed", needs_setting)

    jsp = [s.name for s in model.servlets if s.jsp_file and not s.servlet_class]
    if jsp:
        add("jsp-file-servlet", jsp)
    skipped_names = {s["name"] for s in reg.skipped}
    unmapped = [f.name for f in model.filters if not f.order and f.name not in skipped_names]
    if unmapped:
        # 매핑이 없는 필터는 예전에도 돌지 않았다. 등록하면 모든 요청에 걸리므로 등록하지 않는다
        add("filter-without-mapping", unmapped)
    invalid = [k for k, cls in ([("servlet", s.servlet_class) for s in model.servlets if s.servlet_class
                                 and s.name not in skipped_names]
                                + [("filter", f.filter_class) for f in model.filters if f.name not in skipped_names]
                                + [("listener", li) for li in model.listeners
                                   if li.rsplit(".", 1)[-1] not in skipped_names])
               if source_name(cls) is None]
    if invalid:
        add("invalid-class", invalid)

    status, exception = [], []
    for ep in model.error_pages:
        if ep.error_code is not None and ep.error_code not in ERROR_STATUS_CODES:
            status.append(str(ep.error_code))
        elif ep.error_code is None and ep.exception_type and source_name(ep.exception_type.replace(
                "javax.servlet.", "jakarta.servlet.")) is None:
            exception.append("exception-type")
    if status:
        add("error-page-status", status)
    if exception:
        add("error-page-exception", exception)

    if not welcome_known and any(w.strip("/") != "index.html" for w in model.welcome_files):
        add("welcome-file", list(model.welcome_files))
    if model.mime_mappings:
        add("mime-mapping", sorted(model.mime_mappings))
    if model.security_constraints:
        add("security-constraint", [])
    if model.login_config:
        add("login-config", [model.login_config])
    if model.distributable:
        add("distributable", [])
    if not scanned and model.resource_refs:
        add("resource-ref", list(model.resource_refs))
    if not scanned and model.taglibs:
        add("taglib", [])
    if model.warnings:
        add("parse-warning", [])


def _servlet_name_mappings(model: WebXmlModel, reg, rules, items: list[Item], src: str) -> None:
    """서블릿 이름으로 건 필터 매핑을 Spring Boot에서 같은 요청을 받는 매핑으로 바꾼다.
    - Boot가 대신한 서블릿은 그 서블릿의 url-pattern을 web.xml에 쓴 그대로 붙인다
    - ``/``에 매핑된 DispatcherServlet은 Boot의 dispatcherServlet 이름으로 건다. 필터의 ``/``는 루트 주소 하나뿐이다
    - 이 모듈이 같은 이름으로 등록하는 서블릿은 이름 매핑을 그대로 둔다
    url-pattern이 없는 서블릿에만 걸린 필터는 등록하지 않는다. 등록하면 모든 주소에 걸리기 때문이다.
    이름 매핑만 있다가 url-pattern을 얻은 필터는 자기 url-pattern이 있는 필터들 뒤로 순서를 옮긴다.

    Servlet spec 6.2.4: url-pattern matches run before servlet-name matches, each group in web.xml order."""
    servlets = {s.name: s for s in model.servlets}
    classes = _dispatcher_classes(rules)
    dispatcher_names = {s.name for s in model.servlets if (s.servlet_class or "").strip() in classes}
    boot_name = rules.text("web.boot_dispatcher_name", "dispatcherServlet")
    registered = {b["name_lit"] for b in reg.servlets}
    filters = {java_string(f.name): f for f in model.filters}
    keep, dropped, partial, wider = [], [], [], []
    moved: set[int] = set()
    overlaps = _overlap_check(model, registered)
    for b in reg.filters:
        decl = filters.get(b["name_lit"])
        if decl is None or not decl.servlet_names:
            keep.append(b)
            continue
        # 목록 대신 dict로 모은다. 매핑이 많아도 한 번씩만 본다
        pats = dict.fromkeys(decl.url_patterns)
        names: dict[str, None] = {}
        lost = widened = False
        for sn in decl.servlet_names:
            if sn == "*" or java_string(sn) in registered:
                names[sn] = None
                continue
            target = servlets.get(sn)
            # /와 /*의 DispatcherServlet은 Boot의 dispatcherServlet이 대신한다. 필터의 /*는 다른 서블릿 요청까지 잡는다
            if target is not None and sn in dispatcher_names and ({"/", "/*"} & set(target.url_patterns)):
                names[boot_name] = None
                widened = widened or len(dispatcher_names) > 1
            elif target is not None and target.url_patterns:
                pats.update(dict.fromkeys(target.url_patterns))
                # 옮겨 붙인 패턴이 아직 등록되는 다른 서블릿의 주소와 겹치면 그 요청에서도 필터가 돈다
                widened = widened or any(overlaps(p) for p in target.url_patterns)
            else:
                lost = True
        if widened:
            wider.append(decl.name)
        if not pats and not names:
            dropped.append(decl.name)
            continue
        if lost:
            partial.append(decl.name)
        if not decl.url_patterns and pats:
            moved.add(id(b))
        b["patterns"] = [java_string(p) for p in pats]
        b["servlet_names"] = [java_string(n) for n in names]
        keep.append(b)
    if moved:
        # 자기 url-pattern이 있는 필터, 옮긴 필터, 이름 매핑만 남은 필터 순서다. 같은 묶음 안에서는 web.xml 순서다
        def group(b: dict) -> int:
            decl = filters.get(b["name_lit"])
            if id(b) in moved:
                return 1
            return 0 if decl is None or decl.url_patterns or not decl.servlet_names else 2
        keep = sorted(keep, key=lambda b: (group(b), b["order"]))
        for n, b in enumerate(keep, 1):
            b["order"] = n
    reg.filters = keep
    if dropped or partial:
        items.append(_item("WEB_FOLLOWUP", src, "filter-on-replaced-servlet", dropped + partial))
    if wider:
        items.append(_item("WEB_FOLLOWUP", src, "filter-scope-wider", wider))
    early = _order_changes(model, keep, filters, registered)
    if early:
        items.append(_item("WEB_FOLLOWUP", src, "filter-order-differs", early))


def _order_changes(model: WebXmlModel, keep: list[dict], filters: dict[str, Any], registered: set[str]) -> list[str]:
    """Boot가 대신한 서블릿의 요청에서 필터 둘의 순서가 예전과 달라진 필터 이름을 web.xml 순서로 반환한다.
    예전 순서는 url-pattern으로 맞은 필터, 그다음 서블릿 이름으로 맞은 필터다. 각 묶음은 web.xml 순서다.
    새 순서는 url-pattern으로 등록한 필터, 그다음 이름으로 등록한 필터다. 각 묶음은 등록 순서 값 순서다.

    Per replaced servlet S: G = the registered filters name-mapped to S (they run on S's requests by name, both-kind
    filters included), U = the registered filters with url-patterns of their own that are not in G. Classic runs
    U then G; a pair (u, g) is inverted when g now runs before u, a pair inside G when the new keys disagree with
    the web.xml order. Linear in mappings plus a sort: the largest new position of U outside G comes from one
    descending list, a u is named when it lies above the smallest position of G of any servlet it is not in, and
    pairs inside G come from prefix maxima / suffix minima over G in web.xml order."""
    pos: dict[str, tuple[int, int]] = {}
    for b in keep:
        pos[b["name_lit"]] = (0 if b["patterns"] else 1, b["order"])
    decls = {lit: filters[lit] for lit in pos if lit in filters}
    groups: dict[str, list[str]] = {}
    for lit, decl in decls.items():
        for sn in decl.servlet_names:
            if sn != "*" and java_string(sn) not in registered:
                groups.setdefault(sn, []).append(lit)
    if not groups:
        return []
    own_url = sorted((lit for lit, d in decls.items() if d.url_patterns), key=lambda x: pos[x], reverse=True)
    named: set[str] = set()
    thresholds: list[tuple[tuple[int, int], set[str]]] = []
    for sn, members in groups.items():
        g = set(dict.fromkeys(members))
        if not g:
            continue
        low = min(pos[x] for x in g)
        # U 가운데 G에 없는 것의 가장 늦은 위치. 앞에서부터 G에 든 것만 건너뛴다
        top = next((x for x in own_url if x not in g), None)
        if top is not None:
            for x in g:
                if pos[x] < pos[top]:
                    named.add(x)
            thresholds.append((low, g))
        # G 안의 쌍: web.xml 순서와 새 순서가 어긋나는 원소
        seq = sorted(g, key=lambda x: decls[x].order)
        best = (-1, -1)
        for x in seq:
            if best > pos[x]:
                named.add(x)
            best = max(best, pos[x])
        worst = (10 ** 9, 10 ** 9)
        for x in reversed(seq):
            if worst < pos[x]:
                named.add(x)
            worst = min(worst, pos[x])
    # U 쪽: 어떤 서블릿의 G에도 들지 않으면서 그 G의 가장 이른 위치보다 늦게 도는 필터
    thresholds.sort(key=lambda t: t[0])
    for u in own_url:
        for low, g in thresholds:
            if u in g:
                continue
            if pos[u] > low:
                named.add(u)
            break
    return [decls[x].name for x in sorted(named, key=lambda x: decls[x].order)]


def _overlap_check(model: WebXmlModel, registered: set[str]) -> Callable[[str], bool]:
    """옮겨 붙일 패턴이 아직 등록되는 서블릿의 경로 패턴과 겹치는지 알려 주는 함수를 반환한다.
    확장자 패턴은 접두어 서블릿이나 그 확장자로 끝나는 정확한 경로와 겹친다.
    접두어 패턴은 그 안의 더 긴 접두어나 정확한 경로와 겹친다."""
    prefixes: list[str] = []
    exact: list[str] = []
    for sv in model.servlets:
        if java_string(sv.name) not in registered:
            continue
        for q in sv.url_patterns:
            if q.endswith("/*"):
                prefixes.append(q[:-1])
            elif q.startswith("/") and q != "/":
                exact.append(q)
    prefixes.sort()
    exact.sort()
    exts = {posixpath.splitext(q)[1] for q in exact}

    def starts_inside(sorted_list: list[str], head: str, longer_than: int) -> bool:
        i = bisect.bisect_left(sorted_list, head)
        while i < len(sorted_list) and sorted_list[i].startswith(head):
            if len(sorted_list[i]) > longer_than:
                return True
            i += 1
        return False

    def overlaps(p: str) -> bool:
        if p.startswith("*."):
            return bool(prefixes) or p[1:] in exts
        if p.endswith("/*") and len(p) > 2:
            head = p[:-1]
            return starts_inside(prefixes, head, len(head)) or starts_inside(exact, head, 0)
        return False

    return overlaps


def _raw_filter_mappings(root: Any) -> dict[str, list[tuple[str, ...]]]:
    """web.xml 바이트에서 필터마다 ``<filter-mapping>``의 dispatcher 종류를 매핑 하나씩 모아 반환한다.
    ``<dispatcher>``가 없는 매핑은 ``REQUEST``로 센다."""
    out: dict[str, list[tuple[str, ...]]] = {}
    for el in root:
        if _local(el) != "filter-mapping":
            continue
        name = _text(el, "filter-name")
        if not name:
            continue
        types = [("".join(c.itertext()).strip().upper()) for c in el if _local(c) == "dispatcher"]
        types = [t for t in types if t in _DISPATCHER_TYPES]
        out.setdefault(name, []).append(tuple(sorted(set(types or ["REQUEST"]), key=_DISPATCHER_TYPES.index)))
    return out


def _filter_dispatcher_types(root: Any, model: WebXmlModel, reg, items: list[Item], src: str) -> None:
    """매핑마다 dispatcher 종류가 다른 필터는 모든 매핑의 종류를 합쳐 등록한다. 예전보다 적은 요청에서 돌지 않는다.
    모든 매핑이 같은 종류인 필터는 건드리지 않는다."""
    if root is None:
        return
    raw = _raw_filter_mappings(root)
    by_lit = {java_string(f.name): f for f in model.filters}
    mixed = []
    for b in reg.filters:
        decl = by_lit.get(b["name_lit"])
        sets = raw.get(decl.name, []) if decl is not None else []
        if len(set(sets)) <= 1:
            continue
        union = sorted({t for st in sets for t in st}, key=_DISPATCHER_TYPES.index)
        b["dispatchers"] = [f"jakarta.servlet.DispatcherType.{t}" for t in union]
        mixed.append(decl.name)
    if mixed:
        items.append(_item("WEB_FOLLOWUP", src, "filter-dispatcher-types", mixed))


def welcome_names(model: WebXmlModel, rules) -> list[str]:
    """컨테이너가 환영 파일로 찾던 이름을 반환한다. web.xml에 목록이 있으면 그 목록, 없으면 ``web.welcome_defaults``다.
    파이프라인이 웹앱 폴더에서 이 이름의 파일을 찾아 ``plan_web(welcome=...)``에 넘긴다."""
    if model.welcome_files:
        return [w.strip().lstrip("/") for w in model.welcome_files if w.strip()]
    return [str(w) for w in (rules.strs("web.welcome_defaults") or DEFAULT_WELCOME)]


def _welcome_items(model: WebXmlModel, rules, welcome: list[str] | None, truncated: bool, items: list[Item],
                   src: str) -> bool:
    """Spring Boot가 내주지 않는 환영 파일을 확인 항목으로 남긴다. ``welcome``이 없으면 False를 반환한다.
    폴더마다 컨테이너가 내준 파일은 목록 순서로 처음 있는 이름 하나다. 그 파일만 본다.
    웹앱 루트에서 내준 파일이 ``index.html``이면 Spring Boot도 내주므로 남기지 않는다."""
    if welcome is None:
        return False
    order = {n: i for i, n in enumerate(welcome_names(model, rules))}
    found = sorted({w.strip().lstrip("/") for w in welcome if w and w.strip()})
    served: dict[str, tuple[int, str]] = {}
    for path in found:
        if _under_hidden(path):
            continue
        best = None
        for name, rank in order.items():
            if (path == name or path.endswith("/" + name)) and (best is None or rank < best[0]):
                best = (rank, path[:len(path) - len(name)])
        if best is None:
            continue
        rank, folder = best
        if folder not in served or rank < served[folder][0]:
            served[folder] = (rank, path)
    lost = sorted(p for f, (_r, p) in served.items() if not (f == "" and p == "index.html"))
    shown = [w for w in lost if safe_name(w)]
    if lost:
        items.append(_item("WEB_FOLLOWUP", src, "welcome-file-not-served", shown[:MAX_ITEM_NAMES]))
    if truncated or len(shown) > MAX_ITEM_NAMES:
        items.append(_item("WEB_FOLLOWUP", src, "welcome-files-not-listed"))
    # 목록에 있는데 파일이 없는 이름은 서블릿 주소일 수 있다. Spring Boot는 그 주소를 환영 페이지로 쓰지 않는다
    names = {posixpath.basename(w) for w in found} | set(found)
    declared = [w.strip().lstrip("/") for w in model.welcome_files if w.strip()]
    missing = [w for w in declared if w not in names and w != "index.html"]
    if missing:
        items.append(_item("WEB_FOLLOWUP", src, "welcome-file", missing))
    return True


def _under_hidden(path: str) -> bool:
    """서버가 브라우저에 내주지 않는 ``WEB-INF``나 ``META-INF`` 안의 경로면 True를 반환한다."""
    top = path.split("/", 1)[0].upper()
    return top in ("WEB-INF", "META-INF")


def _withhold_secrets(model: WebXmlModel, reg, prefix: str, items: list[Item], src: str) -> None:
    """등록 빈의 init-param 가운데 비밀일 수 있는 값을 설정 키에서 읽게 바꾼다. 값은 소스에 쓰지 않는다.
    위치가 값 검사를 통과하지 못한 error page는 만들지 않는다."""
    by_servlet = {java_string(s.name): s for s in model.servlets}
    by_filter = {java_string(f.name): f for f in model.filters}
    for beans, decls in ((reg.servlets, by_servlet), (reg.filters, by_filter)):
        for b in beans:
            b["env"] = False
            decl = decls.get(b["name_lit"])
            if decl is None:
                continue
            params = dict(decl.init_params)
            if b.get("proxy"):
                params.pop("targetBeanName", None)
            out = []
            for i, (pname, value) in enumerate(params.items()):
                if safe_value(pname, value):
                    out.append((java_string(pname), java_string(value)))
                    continue
                part = pname if _KEY_PART.match(pname) else f"param{i + 1}"
                key = f"{prefix}{b['bean']}.{part}"
                out.append((java_string(pname), f"env.getRequiredProperty({java_string(key)})"))
                b["env"] = True
                # 순서는 빈, 매개변수, 설정 키다. 기동할 때 이 키가 꼭 있어야 한다
                items.append(_item("WEB_INIT_PARAM", src, "secret-from-property", [b["bean"], part, key], keys=True))
            b["params"] = out
    unsafe = [ep for ep in model.error_pages if not safe_value("location", ep.location)
              and (ep.error_code is None or ep.error_code in ERROR_STATUS_CODES)]
    if unsafe:
        lits = {java_string(ep.location) for ep in unsafe}

        def withheld(entry: str) -> bool:
            m = _TRAILING_LITERAL.search(entry)
            return m is not None and m.group(1) in lits

        reg.error_pages = [e for e in reg.error_pages if not withheld(e)]
        items.append(_item("WEB_FOLLOWUP", src, "error-page-location",
                           [str(ep.error_code) for ep in unsafe if ep.error_code is not None]))


# ---- DispatcherServlet ------------------------------------------------------------------------------------


def _dispatcher_settings(model: WebXmlModel, rules, recognised: set[str], facts: RegistrationFacts,
                         props: _Props, items: list[Item], src: str) -> None:
    """DispatcherServlet의 매핑과 init-param을 Boot 설정으로 옮긴다. 옮기지 못한 것은 확인 항목으로 남긴다."""
    classes = _dispatcher_classes(rules)
    servlets = [s for s in model.servlets if (s.servlet_class or "").strip() in classes]
    known = rules.get("web.dispatcher_params", {}) or {}
    handled = set(rules.strs("web.dispatcher_params_handled")) | {CONTEXT_PARAM}

    def add(code: str, reason: str, names: list[str]) -> None:
        items.append(_item(code, src, reason, names))

    params_left, config_class, multipart = [], [], []
    for s in servlets:
        if s.init_params.get("contextClass", "").strip():
            config_class.append(s.name)
        for pname, value in s.init_params.items():
            if pname in handled:
                continue
            key = known.get(pname)
            if key and safe_value(pname, value) and value.strip():
                props.add(str(key), value.strip(), _C_SERVLET)
            else:
                params_left.append(f"{s.name}.{pname}")
        if s.multipart_location is not None and not facts.multipart_keys:
            multipart.append(s.name)
    if params_left:
        add("WEB_INIT_PARAM", "dispatcher-init-param", params_left)
    if config_class:
        add("WEB_FOLLOWUP", "dispatcher-config-class", config_class)
    if multipart:
        add("WEB_FOLLOWUP", "dispatcher-multipart", multipart)

    # 매핑: DispatcherServlet 하나가 경로 접두어 하나에 매핑돼 있으면 spring.mvc.servlet.path로 주소를 지킨다
    path = servlet_path(model, rules)
    if path:
        props.add(str(rules.get("web.servlet_path_key", "spring.mvc.servlet.path")), path, _C_SERVLET)
        # 웹앱 루트의 정적 파일은 예전처럼 /에서 컨테이너의 기본 서블릿이 내준다
        props.add(rules.text("web.default_servlet_key", DEFAULT_SERVLET_KEY), "true", _C_SERVLET)
        return
    # /나 /*의 DispatcherServlet은 예전에 모든 요청을 받았다. 이제 웹앱 루트의 파일을 Spring Boot가 내준다
    root_open = [s.name for s in servlets if {"/", "/*"} & set(s.url_patterns)]
    if root_open:
        add("WEB_FOLLOWUP", "root-files-open", root_open)
    for s in servlets:
        for p in s.url_patterns:
            if p in ("/", "/*"):
                continue
            if p.startswith("*."):
                if s.name not in recognised:
                    add("WEB_FOLLOWUP", "dispatcher-extension", [s.name, p])
            elif p.endswith("/*"):
                add("WEB_FOLLOWUP", "dispatcher-prefix", [s.name, p])
            else:
                add("WEB_FOLLOWUP", "dispatcher-path", [s.name, p])


def servlet_path(model: WebXmlModel, rules) -> str:
    """DispatcherServlet이 하나뿐이고 경로 접두어 하나(``/x/*``)에 매핑돼 있으면 ``/x``를 반환한다. 아니면 빈 문자열이다.
    이때 ``spring.mvc.servlet.path``로 그 주소를 지킨다."""
    classes = _dispatcher_classes(rules)
    servlets = [s for s in model.servlets if (s.servlet_class or "").strip() in classes]
    if len(servlets) != 1 or len(servlets[0].url_patterns) != 1 or not _PREFIX.match(servlets[0].url_patterns[0]):
        return ""
    path = servlets[0].url_patterns[0][:-2]
    return path if safe_value("path", path) else ""


def boot_patterns(model: WebXmlModel, rules) -> dict[str, list[str]]:
    """서블릿 이름마다 Spring Boot에서 그 dispatcher가 받는 주소 패턴을 반환한다.
    ``dispatcher.read_dispatcher``와 ``carried_notes``에 이 값을 넘긴다.
    접두어 하나뿐인 dispatcher는 ``spring.mvc.servlet.path`` 안에서 모든 요청을 받으므로 ``/*``다."""
    out = {s.name: list(s.url_patterns or []) for s in model.servlets}
    if servlet_path(model, rules):
        classes = _dispatcher_classes(rules)
        for s in model.servlets:
            if (s.servlet_class or "").strip() in classes:
                out[s.name] = ["/*"]
    return out


def _carried_item(d: DispatcherFile, dest: str, ids: list[str], rules, whole: bool,
                  counts: dict[str, int], patterns: list[str] | None,
                  merge: MergeFacts | None = None,
                  own_classes: frozenset[str] = frozenset()) -> tuple[Item, bool]:
    """옮긴 dispatcher 파일 하나의 ``DISPATCHER_CARRIED`` 항목을 만든다. 기본 서블릿이 필요한지도 함께 반환한다.
    빈 id 다음에 ``DISPATCHER_CARRIED_REASONS``의 이유를 그 순서대로, 마지막에 모양에 거의 맞았던 이유를 ``; ``로 잇는다.
    이유는 모두 ``<사유>: <이름>`` 꼴이다. 이름 없는 사유를 쓰지 않는다. 이 항목의 콜론 없는 부분은 빈 이름으로 읽힌다."""
    from sbmig.fwupgrade.dispatcher import DISPATCHER_CARRIED_REASONS, DISPATCHER_REASONS, carried_notes
    from sbmig.loop.callee import takes_keyword
    kw: dict[str, Any] = {"whole": whole, "patterns": patterns}
    if merge is not None and takes_keyword(carried_notes, "merge"):
        kw["merge"] = merge
    if own_classes and takes_keyword(carried_notes, "own_classes"):
        kw["own_classes"] = own_classes
    notes = carried_notes(d, rules, **kw)
    counts["mapping_orders"] = counts.get("mapping_orders", 0) + len(notes.get("order-set", []))
    parts = [", ".join(i for i in dict.fromkeys(ids) if safe_name(i))]
    for code in DISPATCHER_CARRIED_REASONS:
        named = _named_part(code, notes.get(code) or [])
        if named:
            parts.append(named)
    if d.shape == "other" and d.problem in DISPATCHER_REASONS:
        # 거의 맞았던 빈을 모르면 서블릿 이름을 쓴다
        about = list(getattr(d, "problem_ids", None) or []) or [d.servlet]
        parts.append(_named_part(d.problem, about) or _named_part(d.problem, ["dispatcher"]))
    # 지운 default-servlet-handler는 맞지 않는 요청을 컨테이너의 기본 서블릿에 넘기던 설정이다
    default_servlet = "default-servlet-handler" in notes.get("mvc-removed", [])
    return Item("DISPATCHER_CARRIED", dest, ITEM_SEPARATOR.join(p for p in parts if p)), default_servlet


def _named_part(code: str, names: list[str]) -> str:
    """확인 항목에 이어 쓸 ``<사유>: <이름>`` 한 부분을 만든다. 항목에 써도 되는 이름만 넣는다.
    그런 이름이 없으면 빈 문자열이고, 이 사유는 항목에 쓰지 않는다."""
    shown = [n for n in dict.fromkeys(names) if safe_name(n)]
    return f"{code}: {', '.join(shown)}" if shown else ""


_IMPORT = re.compile(rb"^[ \t]*import[ \t]+([\w.]+(?:\.\*)?)[ \t]*;", re.MULTILINE)
_PACKAGE = re.compile(rb"^[ \t]*package[ \t]+([\w.]+)[ \t]*;", re.MULTILINE)
SERVLET_CONFIG_AWARE = "org.springframework.web.context.ServletConfigAware"
MAX_SUPER_DEPTH = 8
MAX_TYPE_VISITS = 64


def servlet_config_aware_from(source: Callable[[str], bytes | None]) -> Callable[[str], bool]:
    """클래스가 ``ServletConfigAware``를 구현하는지 알려 주는 함수를 반환한다. 프로젝트 소스로 판단한다.
    직접 구현하거나, 소스가 보이는 상위 클래스나 인터페이스가 구현하면 True다. 소스를 모르는 클래스는 False다.
    ``org.springframework.web.context.*`` 같은 와일드카드 import도 따라간다.

    Depth at most ``MAX_SUPER_DEPTH`` and at most ``MAX_TYPE_VISITS`` sources read per question."""
    cache: dict[str, bool] = {}

    def resolve(name: str, pkg: str, imports: list[str], wildcards: list[str]) -> str:
        name = name.strip().split("<", 1)[0].strip()
        if not name or "." in name:
            return name
        for imp in imports:
            if imp.rsplit(".", 1)[-1] == name:
                return imp
        for w in wildcards:
            if f"{w}.{name}" == SERVLET_CONFIG_AWARE:
                return SERVLET_CONFIG_AWARE
        local = f"{pkg}.{name}" if pkg else name
        if source(local):
            return local
        for w in wildcards:
            if source(f"{w}.{name}"):
                return f"{w}.{name}"
        return local

    def aware(fqcn: str, depth: int, visits: list[int]) -> bool:
        if fqcn == SERVLET_CONFIG_AWARE:
            return True
        if fqcn in cache:
            return cache[fqcn]
        cache[fqcn] = False
        visits[0] += 1
        data = source(fqcn) if depth <= MAX_SUPER_DEPTH and visits[0] <= MAX_TYPE_VISITS else None
        if not data:
            return False
        simple = fqcn.rsplit(".", 1)[-1].split("$")[-1]
        pm = _PACKAGE.search(data)
        pkg = pm.group(1).decode("ascii", "replace") if pm else ""
        imports, wildcards = [], []
        for m in _IMPORT.finditer(data):
            imp = m.group(1).decode("ascii", "replace")
            (wildcards if imp.endswith(".*") else imports).append(imp.removesuffix(".*"))
        # 선언 한 곳만 찾는다. 같은 단어가 많은 파일에서도 한 번만 검사한다
        decl = re.search(rb"\b(class|interface)\s+" + re.escape(simple.encode()) + rb"\b", data)
        if decl is None:
            return False
        tail = data[decl.end():decl.end() + 4000]
        head = tail.split(b"{", 1)[0].split(b";", 1)[0].decode("ascii", "replace")
        ext = re.search(r"\bextends\s+([\w.$\s,<>?]+?)(?:\bimplements\b|$)", head)
        impl = re.search(r"\bimplements\s+([\w.$\s,<>?]+)", head)
        supers = [x for x in (ext.group(1).split(",") if ext else [])]
        supers += [x for x in (impl.group(1).split(",") if impl else [])]
        for n in supers:
            target = resolve(n, pkg, imports, wildcards)
            if target and aware(target, depth + 1, visits):
                cache[fqcn] = True
                break
        return cache[fqcn]

    return lambda fqcn: aware(fqcn, 0, [0])


def _merge_facts(merge: MergeFacts | None, ordered: list[DispatcherFile], rules,
                 source: Callable[[str], bytes | None] | None) -> MergeFacts:
    """dispatcher XML을 루트 컨텍스트에 합칠 때 생길 문제를 찾는 데 쓸 정보를 채워 반환한다. 받은 것은 바꾸지 않는다.
    - MVC 모양의 dispatcher가 쓰던 뷰의 앞뒤 경로. 그런 dispatcher가 없으면 None이다
    - 클래스가 ``ServletConfigAware``를 구현하는지 알려 주는 함수. 프로젝트 소스를 읽을 수 있을 때만 채운다"""
    base = merge if merge is not None else MergeFacts()
    view = None
    keys = rules.get("dispatcher.shapes.mvc.view_keys", {}) or {}
    for d in ordered:
        if d.shape == "mvc":
            got = {p.key: p.value for p in d.props if safe_value(p.key, p.value)}
            view = (got.get(str(keys.get("prefix", "spring.mvc.view.prefix")), ""),
                    got.get(str(keys.get("suffix", "spring.mvc.view.suffix")), ""))
            break
    aware = base.servlet_config_aware
    if source is not None:
        aware = servlet_config_aware_from(source)
    return dataclasses.replace(base, mvc_view=view, servlet_config_aware=aware)


def shape_switch_offs(rules, present: set[str]) -> list[Prop]:
    """모듈에 없는 dispatcher 모양의 주소를 끄는 속성을 반환한다. ``present``는 모듈에 있는 모양(mvc, json)이다.
    web.xml이 없는 Boot 방식 모듈에도 쓴다."""
    out = []
    for shape in SHAPES:
        key = rules.text(f"dispatcher.shapes.{shape}.enabled_key")
        if shape not in present and key:
            out.append(Prop(key=key, value="false", comment=_C_OFF))
    return out


# ---- 진입점 ----------------------------------------------------------------------------------------------


def plan_web(model: WebXmlModel, dispatchers: list[DispatcherFile], rules, *,
             lookup: Callable[[str], ClassInfo | None], taken_ids: set[str],
             resources_dir: str = "src/main/resources", facts: RegistrationFacts | None = None,
             data: bytes | None = None, merge: MergeFacts | None = None,
             source: Callable[[str], bytes | None] | None = None, welcome: list[str] | None = None,
             welcome_truncated: bool = False, own_classes: frozenset[str] = frozenset()) -> WebPlan:
    """web.xml 하나와 읽어 둔 dispatcher 파일로 웹 모듈의 편집 계획을 만든다.
    - 알아본 dispatcher 모양은 프레임워크 속성으로 옮긴다. 프로젝트에 없는 모양은 끈다
    - 그 밖의 dispatcher 빈은 ``resources_dir``로 옮겨 가져오게 한다. 빈 id가 겹치면 옮기지 않는다
    - 나머지 선언은 등록 빈, Boot 속성, 확인 항목이 된다. 아무 데도 가지 않고 사라지는 선언은 없다
    ``data``는 web.xml 원본 바이트다. 모델에 없는 요소를 찾는 데 쓴다. 없으면 그 요소들은 확인 항목 하나로 남는다.
    ``taken_ids``는 가져오는 루트 컨텍스트 파일들이 정의한 빈 id다. 잘못된 입력에도 예외를 던지지 않는다.

    `lookup(fqcn)` finds a project class (as in a restructure). `facts` decides the skip rows' `requires:`.
    `merge` (docs/FW-UPGRADE.md section 5.1, `MergeFacts`) is copied with `mvc_view` and `servlet_config_aware` filled and handed to
    `dispatcher.carried_notes`. `servlet_config_aware` comes from `source(fqcn) -> bytes | None` (the project
    source of a class); without `source` it stays as given (None = unknown, the hazard is not reported).
    `welcome` are the webapp-relative paths of the files the pipeline found whose path is, or ends with `/` +, a
    name of `welcome_names(model, rules)` (bounded walk, `WEB-INF` / `META-INF` left out); `welcome_truncated` =
    the walk hit its budget. None = not looked for (the declared list is then named as `welcome-file`).
    `own_classes` are the classes the tree holds a source or class file for (never framework classes); the same set
    the dispatcher files were read with goes to every `carried_notes` call. Empty = not known."""
    token = _WALL.set(_wall_from(rules))
    try:
        return _plan_web(model, dispatchers, rules, lookup=lookup, taken_ids=taken_ids, resources_dir=resources_dir,
                         facts=facts, data=data, merge=merge, source=source, welcome=welcome,
                         welcome_truncated=welcome_truncated, own_classes=own_classes)
    finally:
        _WALL.reset(token)


def _plan_web(model: WebXmlModel, dispatchers: list[DispatcherFile], rules, *, lookup, taken_ids: set[str],
              resources_dir: str, facts: RegistrationFacts | None, data: bytes | None,
              merge: MergeFacts | None, source: Callable[[str], bytes | None] | None,
              welcome: list[str] | None = None, welcome_truncated: bool = False,
              own_classes: frozenset[str] = frozenset()) -> WebPlan:
    """``plan_web``의 실제 작업을 한다. ``plan_web``이 비밀 값 검사에 쓸 단어를 정한 뒤 호출한다.
    1. dispatcher 파일마다 속성으로 바꿀지, 리소스 폴더로 옮길지, 지울지 정한다
    2. 루트 컨텍스트의 위치와 context-param을 옮긴다
    3. 필터, 서블릿, 리스너, 세션 같은 나머지 선언을 등록 빈, 속성, 확인 항목으로 바꾼다
    같은 키의 속성은 먼저 넣은 값이 남는다. 그래서 순서를 바꾸면 결과가 달라질 수 있다."""
    plan = WebPlan()
    props = _Props()
    src = model.path
    facts = facts if facts is not None else RegistrationFacts()
    shape_props: dict[str, list[Prop]] = {}
    recognised: set[str] = set()
    taken = set(taken_ids)
    used_names: set[str] = set()
    order = {s.name: i for i, s in enumerate(model.servlets)}
    restful = False
    default_servlet = False
    patterns = boot_patterns(model, rules)
    ordered = sorted(dispatchers, key=lambda x: (order.get(x.servlet, len(order)), x.servlet, x.path))
    merged = _merge_facts(merge, ordered, rules, source)

    # dispatcher 파일: web.xml 선언 순서로 본다
    for d in ordered:
        if d.shape == "missing":
            plan.items.append(_item("WEB_FOLLOWUP", src, "dispatcher-file-missing", [d.servlet]))
            continue
        if d.shape == "unreadable":
            plan.items.append(Item("UNREADABLE", d.path, d.problem or "unparsed"))
            continue
        plan.counts["dispatcher_files"] = plan.counts.get("dispatcher_files", 0) + 1
        rest, rest_ids, whole = d.rest, list(d.rest_ids), False
        if d.shape in SHAPES and d.shape not in shape_props:
            shape_props[d.shape] = list(d.props)
            recognised.add(d.servlet)
        elif d.shape in SHAPES:
            # 같은 모양이 이미 있다. 이 파일은 알아본 빈까지 통째로 옮긴다
            rest, rest_ids, whole = d.whole, list(d.whole_ids), True
            plan.items.append(_item("WEB_FOLLOWUP", d.path, "second-dispatcher", [d.servlet]))
        restful = restful or d.restful
        if not rest.strip():
            plan.removed.append(d.path)
            continue
        clash = sorted(set(rest_ids) & taken)
        if clash:
            plan.items.append(_item("DISPATCHER_NOT_CARRIED", d.path, "id-clash", clash))
            continue
        dest = _carried_name(d.servlet, used_names, resources_dir)
        plan.carried.append((dest, rest))
        taken |= set(rest_ids)
        plan.removed.append(d.path)
        plan.counts["dispatcher_carried"] = plan.counts.get("dispatcher_carried", 0) + 1
        item, needs_default = _carried_item(d, dest, rest_ids, rules, whole, plan.counts,
                                            patterns.get(d.servlet), merged, own_classes)
        plan.items.append(item)
        default_servlet = default_servlet or needs_default

    for shape in SHAPES:
        for p in shape_props.get(shape, []):
            if safe_value(p.key, p.value):
                props.add(p.key, p.value, p.comment or _C_DISPATCHER)
            else:
                plan.items.append(_item("WEB_INIT_PARAM", src, "unsafe-value", [p.key]))
    if default_servlet:
        props.add(rules.text("web.default_servlet_key", DEFAULT_SERVLET_KEY), "true", _C_SERVLET)
    if restful:
        key = rules.text("dispatcher.restful.enabled_key")
        if key:
            props.add(key, "true", _C_DISPATCHER)
    for p in shape_switch_offs(rules, set(shape_props)):
        props.add(p.key, p.value, p.comment)

    # 루트 컨텍스트 파일: ContextLoaderListener가 있을 때만 contextConfigLocation을 읽는다
    listener = rules.text("web.context_listener", "org.springframework.web.context.ContextLoaderListener")
    param = rules.text("web.context_param", CONTEXT_PARAM)
    if model.context_params.get(param, "").strip():
        if listener in model.listeners:
            refused = 0
            for loc in _locations(model.context_params[param]):
                if _webapp_relative(loc) is not None and safe_value("location", loc):
                    plan.context_locations.append(loc)
                else:
                    refused += 1
            if refused:
                plan.items.append(_item("WEB_FOLLOWUP", src, "context-location-refused"))
        else:
            plan.items.append(_item("WEB_FOLLOWUP", src, "context-location-unused"))

    # 나머지 context-param은 Boot 키로, 표에 없으면 서블릿 컨텍스트 매개변수로 옮긴다
    cp_rules = rules.get("web.context_params", {}) or {}
    cp_keys = cp_rules.get("keys", {}) or {}
    cp_prefix = str(cp_rules.get("prefix") or "server.servlet.context-parameters.")
    cp_handled = set(cp_rules.get("handled_elsewhere") or []) | {param}
    cp_unsafe, cp_odd = [], 0
    for name, value in model.context_params.items():
        if name in cp_handled:
            continue
        if not safe_value(name, value):
            cp_unsafe.append(name)
            continue
        if name in cp_keys:
            props.add(str(cp_keys[name]), value.strip(), _C_CONTEXT)
        elif _NAME.match(name) and "$" not in name:
            # 대괄호로 써야 이름의 대소문자와 _가 그대로 남는다. 느슨한 바인딩이 두 이름을 하나로 합치지 않는다
            props.add(f"{cp_prefix.rstrip('.')}.[{name}]", value, _C_CONTEXT)
        else:
            cp_odd += 1
    if cp_unsafe:
        plan.items.append(_item("WEB_INIT_PARAM", src, "unsafe-value", cp_unsafe))
    if cp_odd:
        plan.items.append(_item("WEB_INIT_PARAM", src, "no-key"))
    if model.display_name:
        if safe_value("display-name", model.display_name):
            props.add(str(rules.get("web.display_name_key", "server.servlet.application-display-name")),
                      model.display_name, _C_WEB)
        else:
            plan.items.append(_item("WEB_INIT_PARAM", src, "unsafe-value", ["display-name"]))

    # 나머지 web.xml 선언
    fw = _framework_rules(model, rules, own_classes)
    table = _skip_table(fw)
    reg = plan_registrations(model, rules=table, lookup=lookup, component_scan=False, war=True, facts=facts)
    for s in model.servlets:
        if s.servlet_class in fw and fw[s.servlet_class][0] == "servlet":
            _servlet_props(s, fw[s.servlet_class][1], props, plan.items, src)
    unsafe_reg = []
    for key, value, why in reg.properties:
        name = why.rsplit(" ", 1)[-1]
        if safe_value(name, value) and safe_value(key, value):
            props.add(key, value, _C_WEB)
        else:
            unsafe_reg.append(key)
    if unsafe_reg:
        plan.items.append(_item("WEB_INIT_PARAM", src, "unsafe-value", unsafe_reg))
    if reg.session_timeout is not None:
        if reg.session_timeout > 0:
            props.add(rules.text("web.session_key", "server.servlet.session.timeout"), f"{reg.session_timeout}m",
                      _C_SESSION)
        else:
            plan.items.append(_item("WEB_FOLLOWUP", src, "session-no-expiry"))
    _dispatcher_settings(model, rules, recognised, facts, props, plan.items, src)
    raw = _raw_pass(data, rules, props, plan.items, src)
    scanned = raw is not None
    welcome_known = _welcome_items(model, rules, welcome, welcome_truncated, plan.items, src)
    _registration_items(model, reg, table, facts, plan.items, src, scanned, welcome_known)
    _filter_dispatcher_types(raw, model, reg, plan.items, src)
    _servlet_name_mappings(model, reg, rules, plan.items, src)
    _withhold_secrets(model, reg, rules.text("web.init_param_key_prefix", "web.init."), plan.items, src)

    plan.registrations = reg if reg.has_beans else None
    plan.counts["registrations"] = len(reg.servlets) + len(reg.filters) + len(reg.listeners) + \
        (1 if reg.error_pages else 0)
    plan.props = props.rows
    plan.counts["properties"] = len(plan.props)
    plan.counts.setdefault("mapping_orders", 0)
    if src and src not in plan.removed:
        plan.removed.insert(0, src)
    return plan
