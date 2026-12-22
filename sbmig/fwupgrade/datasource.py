"""컨텍스트 XML의 dbcp 데이터소스 빈을 ``spring.datasource.*`` 설정으로 옮길 수 있는지 판단하는 모듈.
비밀번호 값은 어디에도 옮기지 않는다.

Contract: docs/FW-UPGRADE.md section 6.3. The only caller is ``contextxml.plan_context``: it builds one
``Candidate`` per top-level declaration that is a datasource (``candidate``) and asks ``decide`` once for the whole
context. The bean moves only when every condition holds; otherwise it stays in the XML and gets the fixes of section
7 (the caller does that). The wall: a value reaches a ``Prop`` only when it passes the check for its key
(``_written_value``): a placeholder whose default passes the same check, or a literal of the key's form. The
password is written only as a placeholder without a default; the URL only when ``may_carry_credentials`` is false
for it (and for a placeholder's default). Reasons in ``DATASOURCE_KEPT`` are codes, never values.

What counts as a datasource declaration (top-level or in a profile):
- a ``<bean>`` whose class is one of ``datasource.classes`` (the movable ones);
- a ``<bean>`` whose class simple name ends with one of ``datasource.other_datasource_words``, or with one of them
  followed by ``Proxy`` (``TransactionAwareDataSourceProxy``, ``LazyConnectionDataSourceProxy``); "contains" would
  count ``DataSourceTransactionManager``;
- an element of another namespace whose local name is in ``datasource.namespace_elements``.
The movable bean moves only when it is the only datasource declaration and every occurrence of its id and names
outside its own element is a ``dataSource`` property reference of another bean (the caller finds that out and sets
``Candidate.referenced_otherwise``).

Items: ``DATASOURCE_KEPT`` = every failing condition, ``<reason>: <id>[, <properties>]`` per code of
``DATASOURCE_KEPT_REASONS``, in that tuple's order, joined by ``ITEM_SEPARATOR`` (``"; "``);
``DATASOURCE_OPTIONS`` for every moved bean = one item per code of ``DATASOURCE_OPTION_REASONS`` that applies
(``not-carried: <property names>``, ``pool-size-default``, ``pool-unlimited``, ``min-idle-default``): the pool the
Boot line creates does not behave like dbcp when a size is unset or below 1."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sbmig.fwconvert.datasource import may_carry_credentials, plain_name
from sbmig.fwupgrade.model import Item, Prop

# 데이터소스를 옮기지 않은 이유 코드
DATASOURCE_KEPT_REASONS = ("inside-profile", "unreadable-file", "placeholder-configurer-kept", "bean-attributes",
                           "constructor-arguments", "child-elements", "no-id", "name-taken", "password-form",
                           "password-literal", "no-url", "url-credentials", "value-form", "jndi-lookup", "not-dbcp",
                           "not-only-datasource", "referenced-otherwise", "placeholder-default",
                           "context-not-complete", "property-override")
# 옮긴 데이터소스에서 사람이 확인할 차이의 코드
DATASOURCE_OPTION_REASONS = ("not-carried", "pool-size-default", "pool-unlimited", "min-idle-default")
# 기본값이 있는 플레이스홀더를 옮기지 않는 속성
DEFAULT_FORBIDDEN = ("password", "url", "username")
# 이름 끝에 붙어도 데이터소스로 세는 말
PROXY_SUFFIX = "Proxy"
# 옮길 때 문제가 없는 빈 속성
ALLOWED_ATTRS = ("id", "name", "class", "destroy-method", "init-method", "lazy-init")
_CLASS_NAME = re.compile(r"^[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*){0,30}$")
_INT = re.compile(r"^-?[0-9]{1,9}$")
_BOOL = ("true", "false")


@dataclass
class Candidate:
    """데이터소스 선언 하나. 값은 이 모듈 안에서만 쓰고 밖으로 내보내지 않는다.

    ``kind``: movable (a class of ``datasource.classes``) | other (another DataSource class) | jndi (a namespace
    element). ``props`` maps a property name to ``(kind, value, plain)``; a property given twice is ``other``."""
    path: str
    id: str
    defines: list[str]
    kind: str
    profile: bool = False
    referenced_otherwise: bool = False
    props: dict[str, tuple[str, str, bool]] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)
    bad_attrs: bool = False
    ctor_args: int = 0
    extras: bool = False


@dataclass
class Decision:
    """데이터소스 판단 결과를 담는 클래스. ``moved``는 옮길 후보이고 옮기지 않으면 None이다.

    ``state``: moved | kept | none (the values of ``ContextPlan.datasource``)."""
    state: str = "none"
    moved: Candidate | None = None
    props: list[Prop] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)


def candidate(doc, d, rules) -> Candidate | None:
    """XML의 최상위 선언이 데이터소스이면 후보를 만들어 반환한다. 데이터소스가 아니면 None이다.
    옮길 수 없는 종류(JNDI 조회, 다른 풀 클래스)도 후보로 만든다. 데이터소스가 하나뿐인지 세어야 하기 때문이다."""
    el = d.el
    movable = set(rules.strs("datasource.classes"))
    words = rules.strs("datasource.other_datasource_words")
    elements = set(rules.strs("datasource.namespace_elements"))
    bean = d.bean
    if bean.element == "bean" and el.ns == doc.root.ns:
        if bean.cls in movable:
            kind = "movable"
        elif bean.simple and any(bean.simple.endswith(w) or bean.simple.endswith(w + PROXY_SUFFIX) for w in words):
            kind = "other"
        else:
            return None
    elif el.ns != doc.root.ns and bean.element in elements:
        kind = "jndi" if bean.element == "jndi-lookup" else "other"
    else:
        return None
    c = Candidate(path=d.path, id=bean.id, defines=list(d.defines), kind=kind, profile=d.profile,
                  ctor_args=bean.ctor_args, extras=bool(d.extras))
    c.bad_attrs = any(a.qname not in ALLOWED_ATTRS for a in el.attrs
                      if not a.qname.startswith("xmlns") and not a.prefix)
    for p in d.props:
        if p.name in c.props:
            c.props[p.name] = ("other", "", True)
            continue
        c.props[p.name] = (p.kind, p.value, p.plain)
        c.order.append(p.name)
    return c


def _placeholder(value: str) -> tuple[str, str | None] | None:
    from sbmig.fwupgrade.contextxml import single_placeholder
    return single_placeholder(value)


def _literal_ok(prop: str, key: str, value: str) -> bool:
    """플레이스홀더가 아닌 값을 설정 파일에 그대로 써도 되면 True를 반환한다. 속성마다 정해진 꼴만 받는다.
    비밀번호는 항상 False다. URL은 인증 정보가 섞여 있지 않아야 한다.
    이름, 드라이버 클래스, 자동 커밋은 정해진 꼴만, 그 밖의 속성은 정수만 받는다."""
    v = value.strip()
    if "${" in v or "#{" in v:
        return False
    if prop == "url":
        return bool(v) and not may_carry_credentials(v)
    if prop == "username":
        return plain_name(v)
    if prop == "password":
        return False
    if prop == "driverClassName":
        return bool(_CLASS_NAME.match(v))
    if prop == "defaultAutoCommit":
        return v.lower() in _BOOL
    return bool(_INT.match(v))


def _written_value(prop: str, key: str, value: str) -> str | None:
    """빈 속성 값을 ``application.properties``에 쓸 글로 바꿔 반환한다.
    플레이스홀더는 그대로 쓰고, 고정값은 그 속성에 맞는 꼴일 때만 쓴다.
    비밀 값일 수 있거나 꼴이 다르면 None이다. 그러면 데이터소스를 옮기지 않고 XML에 남긴다."""
    ph = _placeholder(value)
    if ph is not None:
        name, default = ph
        if default is None or default == "":
            return "${" + name + (":" if default == "" else "") + "}"
        # 계정과 접속 정보는 기본값이 있는 플레이스홀더를 쓰지 않는다. 기본값이 그대로 파일에 남는다
        if prop in DEFAULT_FORBIDDEN or not _literal_ok(prop, key, default):
            return None
        return "${" + name + ":" + default + "}"
    if not _literal_ok(prop, key, value):
        return None
    v = value.strip()
    return v.lower() if prop == "defaultAutoCommit" else v


# 여러 이유를 한 항목에 이을 때 쓰는 구분자. webplan.ITEM_SEPARATOR와 같은 값이다. 그 모듈은 가져오지 않는다
ITEM_SEPARATOR = "; "


def _kept(c: Candidate, reasons: list[tuple[str, list[str]]]) -> Item:
    """옮기지 않은 이유를 모두 담은 ``DATASOURCE_KEPT`` 항목을 만든다.
    이유마다 ``<reason>: <빈 id>[, <속성 이름>]``이고 ``DATASOURCE_KEPT_REASONS`` 순서로 ``; ``로 잇는다."""
    from sbmig.fwupgrade.contextxml import item_what
    rank = {r: i for i, r in enumerate(DATASOURCE_KEPT_REASONS)}
    parts = [item_what(r, [c.id, *names]) for r, names in sorted(reasons, key=lambda x: rank.get(x[0], len(rank)))]
    return Item("DATASOURCE_KEPT", c.path, ITEM_SEPARATOR.join(parts))


def _why_not(c: Candidate, keys: dict[str, str], *, nonstandard_placeholder: bool, unreadable: bool,
             taken: set[str], bean_name: str) -> list[tuple[str, list[str]]]:
    """옮기지 못하는 이유를 모두 찾아 (이유 코드, 속성 이름들) 목록으로 반환한다. 옮길 수 있으면 빈 목록이다.
    이유 코드에는 속성 이름만 붙인다. 값은 붙이지 않는다."""
    out: list[tuple[str, list[str]]] = []
    flags = (("inside-profile", c.profile), ("unreadable-file", unreadable),
             ("placeholder-configurer-kept", nonstandard_placeholder), ("bean-attributes", c.bad_attrs),
             ("constructor-arguments", bool(c.ctor_args)), ("child-elements", c.extras), ("no-id", not c.id),
             ("name-taken", bean_name in taken and bean_name not in c.defines),
             ("referenced-otherwise", c.referenced_otherwise))
    out += [(code, []) for code, hit in flags if hit]
    pw = c.props.get("password")
    if pw is not None:
        kind, value, plain = pw
        if kind != "value" or not plain:
            out.append(("password-form", []))
        elif value.strip() and _written_value("password", keys.get("password", ""), value) is None:
            out.append(("password-literal", []))
    url = c.props.get("url")
    url_form_bad = url is not None and url[0] == "value" and not url[2]
    if url is None or url[0] != "value" or not url[1].strip():
        out.append(("no-url", []))
    elif not url_form_bad and _has_default(url[1]):
        out.append(("placeholder-default", ["url"]))
    elif not url_form_bad and _written_value("url", keys.get("url", ""), url[1]) is None:
        out.append(("url-credentials", []))
    # 나머지 옮길 속성은 이름을 모아 한 이유로 쓴다. 비밀번호와 URL은 위에서 봤다
    bad = ["url"] if url_form_bad else []
    with_default: list[str] = []
    for prop in c.order:
        if prop not in keys or prop in ("password", "url"):
            continue
        kind, value, plain = c.props[prop]
        if kind == "value" and plain and prop in DEFAULT_FORBIDDEN and _has_default(value):
            with_default.append(prop)
        elif kind != "value" or not plain or _written_value(prop, keys[prop], value) is None:
            bad.append(prop)
    if with_default:
        out.append(("placeholder-default", with_default))
    if bad:
        out.append(("value-form", bad))
    return out


def _has_default(value: str) -> bool:
    """값이 ``${key:기본값}`` 꼴이고 기본값이 비어 있지 않으면 True를 반환한다."""
    ph = _placeholder(value)
    return ph is not None and bool(ph[1])


def _pool_items(c: Candidate, keys: dict[str, str], written: dict[str, str], min_one: set[str]) -> list[Item]:
    """데이터소스를 옮긴 뒤 풀이 이전과 다르게 동작할 수 있는 점을 확인 항목으로 만든다.
    옮기지 않은 속성, 정하지 않은 풀 크기, 제한 없음이던 풀 크기, 정하지 않은 최소 유휴 수를 알린다.
    dbcp와 Boot의 풀은 기본값이 다르다. 빈 목록이면 알릴 차이가 없다."""
    from sbmig.fwupgrade.contextxml import item_what
    out: list[Item] = []
    others = [p for p in c.order if p not in keys]
    if others:
        out.append(Item("DATASOURCE_OPTIONS", c.path, item_what("not-carried", others)))
    size_props = [p for p, k in keys.items() if k in min_one]
    given = [p for p in size_props if p in c.props]
    if not given:
        out.append(Item("DATASOURCE_OPTIONS", c.path, item_what("pool-size-default", [c.id])))
    elif not any(keys[p] in written for p in given):
        # dbcp에서 1보다 작은 크기는 제한이 없다는 뜻이다. 그 값은 옮기지 않았다
        out.append(Item("DATASOURCE_OPTIONS", c.path, item_what("pool-unlimited", [c.id] + given)))
    idle_props = [p for p, k in keys.items() if k.endswith("minimum-idle")]
    if not any(p in c.props for p in idle_props):
        out.append(Item("DATASOURCE_OPTIONS", c.path, item_what("min-idle-default", [c.id])))
    return out


def decide(cands: list[Candidate], *, nonstandard_placeholder: bool, unreadable: bool, taken: set[str],
           rules, complete: bool = True, overrides: bool = False) -> Decision:
    """데이터소스 후보 전체를 보고 옮길지 판단한다.
    옮길 수 있는 빈이 컨텍스트의 유일한 데이터소스이고 모든 조건을 지킬 때만 옮긴다.
    옮기지 않는 데이터소스마다 이유 코드가 담긴 ``DATASOURCE_KEPT`` 항목을 남긴다.
    옮긴 데이터소스에는 옮기지 않은 속성과 풀 기본값의 차이를 ``DATASOURCE_OPTIONS`` 항목으로 남긴다.
    ``overrides``가 True면 빈 이름으로 속성을 덮어쓰는 설정이 있다는 뜻이다. 그때는 옮기지 않는다."""
    out = Decision()
    keys = {str(k): str(v) for k, v in (rules.get("datasource.keys", {}) or {}).items()}
    min_one = set(rules.strs("datasource.min_one"))
    bean_name = rules.text("datasource.bean_name", "dataSource")
    if not cands:
        # 보지 못한 파일에 데이터소스가 있을 수 있다. 그때는 없다고 하지 않는다
        out.state = "kept" if unreadable or not complete else "none"
        if unreadable:
            out.items.append(Item("DATASOURCE_KEPT", "", "unreadable-file"))
        elif not complete:
            out.items.append(Item("DATASOURCE_KEPT", "", "context-not-complete"))
        return out
    out.state = "kept"
    movable = [c for c in cands if c.kind == "movable"]
    if len(cands) != 1 or len(movable) != 1:
        for c in cands:
            reason = {"jndi": "jndi-lookup", "other": "not-dbcp"}.get(c.kind, "not-only-datasource")
            if c.kind == "movable" and len(cands) > 1:
                reason = "not-only-datasource"
            out.items.append(_kept(c, [(reason, [])]))
        return out
    c = movable[0]
    why = _why_not(c, keys, nonstandard_placeholder=nonstandard_placeholder, unreadable=unreadable,
                   taken=taken, bean_name=bean_name)
    if not complete:
        why.insert(0, ("context-not-complete", []))
    if overrides:
        # 빈 이름으로 속성을 덮어쓰는 설정이 있으면 옮긴 풀에는 그 값이 들어가지 않는다
        why.insert(0, ("property-override", []))
    if why:
        out.items.append(_kept(c, why))
        return out
    written: dict[str, str] = {}
    # 같은 키를 두 속성이 주면 규칙 표에서 앞선 속성보다 dbcp2 이름(maxTotal)을 쓴다
    for prop in sorted(c.order, key=lambda p: 0 if p == "maxTotal" else 1):
        key = keys.get(prop)
        if not key or key in written:
            continue
        _kind, value, _plain = c.props[prop]
        if prop == "password" and not value.strip():
            continue
        v = _written_value(prop, key, value)
        if v is None:
            continue
        if key in min_one and _INT.match(v) and int(v) < 1:
            continue
        written[key] = v
    seen: set[str] = set()
    for key in keys.values():
        if key in written and key not in seen:
            seen.add(key)
            out.props.append(Prop(key, written[key]))
    if out.props:
        from sbmig.fwupgrade.contextxml import safe_names
        label = "".join(f"의 {n} 빈" for n in safe_names([c.id]))
        out.props[0].comment = f"DB 연결 설정. {c.path}{label}에서 옮겼다"
    out.items += _pool_items(c, keys, written, min_one)
    out.state = "moved"
    out.moved = c
    return out
