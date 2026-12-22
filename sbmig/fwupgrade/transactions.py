"""XML에 트랜잭션 관리자가 여럿일 때 Spring Boot의 트랜잭션 자동 설정을 끌지 판단하는 모듈.
XML 파일은 고치지 않는다.

Contract: docs/FW-UPGRADE.md section 6.4. The only caller is ``pipeline._web_module`` (a web module the upgrade
makes a Spring Boot application). It passes the Spring XML files that end up in that application's one context and
that the upgrade read, in their final content (kept root files with what they import inside the module, carried
dispatcher files): ``survey`` reads them with ``contextxml.parse_xml`` (no scanner of its own) and ``decide`` gives
the decision.

Measured on Spring Boot 4.1.0: ``TransactionAutoConfiguration`` applies ``@EnableTransactionManagement``, whose
advisor has the bean name ``<tx:annotation-driven>`` registers and replaces it under classic overriding
(``boot.xml_import_props``). Boot's interceptor asks for the one ``TransactionManager`` by type, so with two managers
every ``@Transactional`` call fails (``NoUniqueBeanDefinitionException``) or runs on the ``primary`` one, whatever
the declaration names. Excluding that auto-configuration keeps the XML's own advisor.

A seen manager is a named top-level (or profile) bean definition, not ``abstract="true"``, for which (a) its class's
simple name ends with ``transactions.manager_class_suffixes``, or (b) a ``tx:annotation-driven`` / ``tx:advice``
names it (absent attribute = ``transactionManager``), or (c) a property of ``transactions.manager_ref_properties``
refers to it (``<property ref>``, ``<ref bean>``, ``p:…-ref``). Aliases and the ``name`` attribute are one manager.
What a bean of ``transactions.jta_wrappers`` takes as ``transactionManager`` / ``userTransaction`` or by
constructor is the JTA provider's object and never a manager. A name (b) / (c) give that no seen file defines counts.
A name with ``${`` or ``#{`` is not followed (Spring resolves it at start; the survey cannot)."""
from __future__ import annotations

from dataclasses import dataclass, field

from sbmig.fwupgrade.contextxml import C_NS, P_NS, beans_root, declarations, parse_xml, safe_names

TX_NS = "http://www.springframework.org/schema/tx"
# 트랜잭션 확인 항목의 사유 코드
TX_REASONS = ("declaration-kept", "declaration-replaced", "declarations-differ", "no-declaration")
# transaction-manager 속성이 없을 때 Spring이 찾는 관리자 이름
DEFAULT_MANAGER = "transactionManager"
# JTA 감싸개가 이 이름의 속성으로 받는 것은 JTA 제공자의 객체다
JTA_PROVIDER_PROPERTIES = ("transactionManager", "userTransaction")
ITEM_CODE = "TX_MANAGERS"
DEFAULT_SUFFIXES = ("TransactionManager",)
DEFAULT_REF_PROPERTIES = ("transactionManager",)
DEFAULT_JTA_WRAPPERS = ("JtaTransactionManager",)


@dataclass
class Manager:
    """찾은 트랜잭션 관리자 하나. ``name``은 대표 이름이고 ``path``는 정의한 파일이다. 정의를 못 봤으면 빈 문자열이다."""
    name: str
    path: str = ""
    primary: bool = False


@dataclass
class Survey:
    """파일들에서 찾은 트랜잭션 관리자와 ``<tx:annotation-driven>`` 선언.

    ``declarations`` holds ``(path, manager name)`` per declaration in document order; the name is "" when it cannot
    be followed. ``unread`` lists the paths that could not be parsed (not seen)."""
    managers: list[Manager] = field(default_factory=list)
    declarations: list[tuple[str, str]] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)


@dataclass
class TxDecision:
    """모듈 하나의 판단. ``excludes``가 있으면 그 클래스를 ``spring.autoconfigure.exclude``에 쓴다.

    ``reason`` is "" (nothing to do) or one of ``TX_REASONS`` without ``declarations-differ``; ``differ`` lists the
    managers the declarations name when they are not all the same. ``file`` is where the item points."""
    reason: str = ""
    managers: list[str] = field(default_factory=list)
    differ: list[str] = field(default_factory=list)
    excludes: list[str] = field(default_factory=list)
    file: str = ""

    def what(self, reason: str = "") -> str:
        """확인 항목의 글을 반환한다. ``reason``을 주면 판단의 사유 대신 그 사유를 쓴다."""
        head = reason or self.reason
        names = safe_names(self.managers)
        out = f"{head}: {', '.join(names)}" if names else head
        differ = safe_names(self.differ)
        if self.differ:
            out += "; declarations-differ" + (f": {', '.join(differ)}" if differ else "")
        return out


def _rule_list(rules, path: str, default: tuple[str, ...]) -> tuple[str, ...]:
    """규칙의 문자열 목록을 반환한다. 규칙에 키가 없으면 ``default``다. 빈 값은 뺀다."""
    if rules is None or rules.get(path) is None:
        return default
    return tuple(s.strip() for s in rules.strs(path) if s.strip())


def _simple(cls: str) -> str:
    """클래스 이름에서 패키지를 뺀 이름을 반환한다."""
    return cls.strip().rsplit(".", 1)[-1]


def _followable(name: str) -> bool:
    """XML만 보고 어느 빈인지 알 수 있는 이름이면 True를 반환한다. 빈 이름은 False다.
    ``${``나 ``#{``가 있는 이름도 실행할 때 정해져 알 수 없으므로 False다."""
    return bool(name) and "${" not in name and "#{" not in name


def _ref_target(el, root_ns: str) -> str:
    """``<property>``나 ``<constructor-arg>``가 참조하는 빈 이름을 반환한다. ``ref`` 속성과 ``<ref>`` 요소를 본다.
    그렇게 쓴 참조가 없으면 빈 문자열이다. 값이나 안쪽 빈을 직접 쓴 경우가 그렇다. 목록 안의 참조는 보지 않는다."""
    target = el.get("ref").strip()
    if target:
        return target
    for ch in el.children:
        if ch.ns == root_ns and ch.local == "ref":
            return (ch.get("bean") or ch.get("local") or ch.get("parent")).strip()
    return ""


def survey(files: list[tuple[str, bytes]], rules) -> Survey:
    """보는 파일들에서 트랜잭션 관리자와 선언을 찾아 반환한다. 읽지 못한 파일은 ``unread``에 넣고 건너뛴다.
    파일은 고치지 않는다. 같은 이름은 별칭이나 ``name`` 속성으로 들어와도 관리자 하나로 센다."""
    suffixes = _rule_list(rules, "transactions.manager_class_suffixes", DEFAULT_SUFFIXES)
    ref_props = set(_rule_list(rules, "transactions.manager_ref_properties", DEFAULT_REF_PROPERTIES))
    wrappers = _rule_list(rules, "transactions.jta_wrappers", DEFAULT_JTA_WRAPPERS)
    out = Survey()
    # 이름 -> (대표 이름, 파일, 단순 클래스 이름, primary, abstract). 같은 이름은 뒤 정의가 이긴다(예전 덮어쓰기와 같다)
    defs: dict[str, tuple[str, str, str, bool, bool]] = {}
    aliases: dict[str, str] = {}
    order: list[str] = []                               # 관리자 후보 이름이 처음 나온 순서
    named: list[str] = []                               # (b)와 (c)가 가리킨 이름
    providers: list[str] = []                           # JTA 제공자의 객체
    for path, data in files:
        doc, _problem = parse_xml(data, rules)
        if doc is None or not beans_root(doc):
            out.unread.append(path)
            continue
        root_ns = doc.root.ns
        for d in declarations(doc, path, rules):
            el = d.el
            if el.ns == root_ns and el.local == "alias":
                target, alias = el.get("name").strip(), el.get("alias").strip()
                if target and alias and alias != target:
                    aliases[alias] = target
                continue
            if el.ns == TX_NS and el.local == "jta-transaction-manager":
                # 이 요소는 transactionManager라는 이름으로 JtaTransactionManager를 등록한다
                defs[DEFAULT_MANAGER] = (DEFAULT_MANAGER, path, "JtaTransactionManager", False, False)
                order.append(DEFAULT_MANAGER)
                continue
            if not d.defines or (el.ns == root_ns and el.local == "import"):
                continue
            is_bean = el.ns == root_ns and el.local == "bean"
            simple = _simple(el.get("class")) if is_bean else ""
            primary = is_bean and el.get("primary").strip() == "true"
            abstract = is_bean and el.get("abstract").strip() == "true"
            canon = d.defines[0]
            for n in d.defines:
                defs[n] = (canon, path, simple, primary, abstract)
            if is_bean and simple and not abstract and any(simple.endswith(s) for s in suffixes):
                order.append(canon)
        # 선언과 참조는 안쪽 빈까지 문서 전체에서 찾는다. 요소 목록은 한 번만 읽는다
        for el in doc.elements:
            if el.ns == TX_NS and el.local in ("annotation-driven", "advice"):
                name = el.get("transaction-manager").strip() or DEFAULT_MANAGER
                ok = _followable(name)
                if ok:
                    named.append(name)
                    order.append(name)
                if el.local == "annotation-driven":
                    out.declarations.append((path, name if ok else ""))
                continue
            owner = el.parent if el.ns == root_ns and el.local in ("property", "constructor-arg") else None
            if owner is not None:
                wrapper = owner.ns == root_ns and owner.local == "bean" and \
                    any(_simple(owner.get("class")).endswith(w) for w in wrappers if w)
                target = _ref_target(el, root_ns)
                if not _followable(target):
                    continue
                if el.local == "constructor-arg":
                    if wrapper:
                        providers.append(target)
                    continue
                pname = el.get("name").strip()
                if wrapper and pname in JTA_PROVIDER_PROPERTIES:
                    providers.append(target)
                elif pname in ref_props:
                    named.append(target)
                    order.append(target)
                continue
            if el.ns == root_ns and el.local == "bean":
                wrapper = any(_simple(el.get("class")).endswith(w) for w in wrappers if w)
                for a in el.attrs:
                    if a.ns not in (P_NS, C_NS) or not a.local.endswith("-ref"):
                        continue
                    target = a.value.strip()
                    if not _followable(target):
                        continue
                    pname = a.local[:-4]
                    if wrapper and (a.ns == C_NS or pname in JTA_PROVIDER_PROPERTIES):
                        providers.append(target)
                    elif a.ns == P_NS and pname in ref_props:
                        named.append(target)
                        order.append(target)

    def canonical(name: str) -> str:
        seen: set[str] = set()
        while name in aliases and name not in seen:
            seen.add(name)
            name = aliases[name]
        return defs[name][0] if name in defs else name

    excluded = {canonical(p) for p in providers}
    named_canon = {canonical(n) for n in named}
    found: dict[str, Manager] = {}
    for n in order:
        c = canonical(n)
        if c in found or c in excluded:
            continue
        entry = defs.get(c)
        if entry is not None and entry[4]:
            continue                                    # abstract 정의는 관리자가 아니다
        # (a)로만 찾은 이름은 대표 정의가 관리자 클래스여야 한다(뒤 정의가 다른 클래스로 덮었을 수 있다)
        if entry is not None and c not in named_canon and not any(entry[2].endswith(s) for s in suffixes):
            continue
        found[c] = Manager(c, entry[1] if entry else "", bool(entry and entry[3]))
    out.managers = list(found.values())
    out.declarations = [(p, canonical(n) if n else "") for p, n in out.declarations]
    return out


def tx_excludes(rules) -> list[str]:
    """``boot.tx_declared_excludes``의 클래스 이름 목록을 반환한다. 비었거나 없으면 끈 것이다."""
    out: list[str] = []
    for n in rules.strs("boot.tx_declared_excludes") if rules is not None else []:
        n = n.strip()
        if n and n not in out:
            out.append(n)
    return out


def decide(sv: Survey, rules) -> TxDecision:
    """관리자와 선언을 보고 판단을 반환한다.
    관리자가 둘보다 적으면 아무것도 하지 않는다. 선언이 없으면 확인 항목만 남긴다.
    primary가 하나뿐이고 모든 선언이 그 관리자를 가리키면 아무것도 하지 않는다.
    그 밖에는 규칙의 자동 설정 클래스를 끄도록 ``excludes``를 채운다. 규칙이 비어 있으면 끄지 못한다고 남긴다."""
    out = TxDecision()
    if len(sv.managers) < 2:
        return out
    out.managers = [m.name for m in sv.managers]
    first_manager = next((m.path for m in sv.managers if m.path), "")
    if not sv.declarations:
        out.reason = "no-declaration"
        out.file = first_manager
        return out
    primaries = [m for m in sv.managers if m.primary]
    named = [n for _p, n in sv.declarations]
    if len(primaries) == 1 and all(n == primaries[0].name for n in named):
        return TxDecision()                             # Boot가 타입으로 고르는 관리자가 선언이 고른 관리자다
    distinct: list[str] = []
    for n in named:
        if n not in distinct:
            distinct.append(n)
    if len(distinct) > 1:
        out.differ = [n for n in distinct if n]
    out.file = sv.declarations[0][0]
    out.excludes = tx_excludes(rules)
    out.reason = "declaration-kept" if out.excludes else "declaration-replaced"
    return out
