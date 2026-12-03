"""생성한 WebXmlRegistrations의 등록이 결과 코드에 살아 있는지 재구성의 기록과 비교하는 모듈.
결과물에서 등록되지 않은 web.xml 필터, 서블릿, 리스너를 인수인계 줄로 알린다.

The restructure records every registration it generated (`RestructureResult.web_xml_registrations`: kind, name,
class, bean method, the class `new` creates). At the end of the run the final generated class is read with
comments, strings and text blocks blanked (`sbmig.analyze.struts1.java_code_view`, one linear pass) and each
registration is judged by its own bean method: registered when that method exists, carries `@Bean` and returns
something else than `null`; when the method is gone, registered only if another `@Bean` method that is no recorded
method creates the class (`new C(` or `C::new`). What the LLM wrote otherwise does not matter. The reason comes from
a `// MIGRATION-TODO web.xml <kind> <name> …` marker or from what the run knows (the library and an empty Jakarta
lookup). A generated class that is gone or cannot be read makes every registration "could not be confirmed".
Each finding is one hand-over line and the attention flag `webxml-registration-disabled`. The final tree is read,
never edited. Contract: `docs/INTERFACES.md` "v2.1z-dd".
"""
from __future__ import annotations

import re
from dataclasses import dataclass

FLAG = "webxml-registration-disabled"
LINE_PREFIX = "web.xml "
MAX_BYTES = 2 * 1024 * 1024

_MARKER_RE = re.compile(r"^[ \t]*//[ \t]*MIGRATION-TODO[ \t]+web\.xml[ \t]+(?P<kind>filter|servlet|listener)[ \t]+"
                        r"(?P<name>[^\s(:]+)[ \t]*(?:\((?P<inside>[^)\n]*)\))?(?P<why>[^\n]*)$", re.MULTILINE)
_CLS_RE = re.compile(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+")
_GA_RE = re.compile(r"(?<![\w.\-:])([A-Za-z][\w\-]*(?:\.[\w\-]+)*:[A-Za-z][\w.\-]*)")
_IMPORT_RE = re.compile(r"(?m)^[ \t]*import[ \t]+([\w$.]+)[ \t]*;")
_BEAN_ANNOTATION_RE = re.compile(r"@[ \t\r\n]*(?:org\.springframework\.context\.annotation\.)?Bean\b")


@dataclass
class Disabled:
    """주석 표시 하나가 말하는 등록을 담는 클래스. 종류, web.xml 이름, 클래스, 표시에서 읽은 라이브러리다."""
    kind: str
    name: str
    cls: str
    library: str = ""          # 표시 줄에 적힌 g:a. 없으면 빈 문자열


@dataclass
class Finding:
    """결과 코드에서 확인하지 못한 등록 하나를 담는 클래스.
    ``state``는 missing(살아 있는 등록이 없음) 또는 unconfirmed(생성 클래스가 없거나 읽지 못함)다."""
    kind: str
    name: str
    cls: str
    state: str
    marker: Disabled | None = None
    why: str = ""              # unconfirmed의 이유. 비어 있으면 호출한 쪽이 생성 클래스 기준 이유를 준다
    detail: str = ""           # missing인데 메서드는 있는 경우: disabled(setEnabled(false)) 또는 null(null 반환)
    bean: str = ""             # 기록한 빈 메서드 이름


def markers(text: str) -> list[Disabled]:
    """``// MIGRATION-TODO web.xml …`` 표시 줄 목록을 반환한다. 등록이 빠진 이유를 쓸 때만 쓴다."""
    out: list[Disabled] = []
    for m in _MARKER_RE.finditer((text or "")[:MAX_BYTES]):
        cm = _CLS_RE.search(m.group("inside") or "")
        ga = _GA_RE.search(m.group("why") or "")
        out.append(Disabled(kind=m.group("kind"), name=m.group("name"), cls=cm.group(0) if cm else "",
                            library=ga.group(1).rstrip(".") if ga else ""))
    return out


@dataclass
class Member:
    """클래스 멤버 메서드 하나. 이름, 본문의 (시작, 끝), 머리에 ``@Bean``이 있는지다."""
    name: str
    start: int
    end: int
    bean: bool
    header: str = ""


_METHOD_NAME_RE = re.compile(r"([A-Za-z_$][\w$]*)[ \t\r\n]*\(")


def _method_name(header: str) -> str:
    # 머리에서 괄호 앞 마지막 이름이 메서드 이름이다. @Bean(...) 같은 애너테이션 이름은 뺀다
    name = ""
    for m in _METHOD_NAME_RE.finditer(header):
        i = m.start(1)
        j = i - 1
        while j >= 0 and header[j] in " \t\r\n":
            j -= 1
        if j >= 0 and header[j] in "@.":
            continue
        name = m.group(1)
    return name


def members(code: str) -> list[Member]:
    """주석과 문자열을 지운 코드에서 클래스 본문 바로 아래 멤버(메서드, 중첩 클래스)의 목록을 반환한다.
    중괄호 깊이를 한 번 훑어서 구한다. 애너테이션이나 필드의 배열 초기값 ``{…}``은 멤버 본문으로 보지 않는다."""
    out: list[Member] = []
    stack: list[bool] = []                              # 열린 중괄호마다 멤버 본문인지(True) 초기값인지(False)
    member_start, body_start, header = 0, -1, ""
    for i, ch in enumerate(code):
        if ch == "{":
            depth = len(stack)
            if depth == 0:
                stack.append(False)
                member_start = i + 1                    # 클래스 본문이 시작한다
                continue
            j = i - 1
            while depth == 1 and j >= member_start and code[j] in " \t\r\n":
                j -= 1
            prev = code[j] if depth == 1 and j >= member_start else ""
            body = depth == 1 and prev not in ("(", ",", "=")
            if body:
                body_start = i
                header = code[member_start:i]
            stack.append(body)
        elif ch == "}":
            if not stack:
                continue
            was_body = stack.pop()
            if was_body and len(stack) == 1 and body_start >= 0:
                out.append(Member(_method_name(header), body_start, i, bool(_BEAN_ANNOTATION_RE.search(header)),
                                  header))
                member_start, body_start = i + 1, -1
            elif not stack:
                member_start = i + 1
        elif ch == ";" and len(stack) == 1:
            member_start = i + 1                        # 필드 선언이 끝났다
    return out


def bean_bodies(code: str) -> list[tuple[int, int]]:
    """머리에 ``@Bean``이 붙은 멤버 본문의 (시작, 끝) 목록을 반환한다."""
    return [(m.start, m.end) for m in members(code) if m.bean]


def _created_re(reg: dict[str, str], code: str) -> re.Pattern[str]:
    new = (reg.get("new") or reg.get("cls") or "").replace("$", ".")
    names = [re.escape(new)]
    simple = new.rsplit(".", 1)[-1]
    if "." not in new:
        names = [r"(?:[\w$]+\.)*" + re.escape(new)]
    else:
        # import한 이름으로 시작하는 짧은 이름도 찾는다. 바깥 클래스를 import한 중첩 클래스(Filters.Audit)도 포함한다
        for imp in _IMPORT_RE.findall(code):
            if imp == new:
                names.append(re.escape(simple))
            elif new.startswith(imp + "."):
                names.append(re.escape(imp.rsplit(".", 1)[-1] + new[len(imp):]))
    alt = "|".join(names)
    return re.compile(r"(?<![\w$.])new[ \t\r\n]+(?:" + alt + r")[ \t\r\n]*(?:<[^<>(){};]*>)?[ \t\r\n]*\(|"
                      r"(?<![\w$.])(?:" + alt + r")[ \t\r\n]*::[ \t\r\n]*new\b")


_RETURN_RE = re.compile(r"(?<![\w$])return\b([^;]*);")


_DISABLED_RE = re.compile(r"\.[ \t\r\n]*setEnabled[ \t\r\n]*\([ \t\r\n]*false[ \t\r\n]*\)")
_CONDITIONAL_RE = re.compile(r"@[ \t\r\n]*(?:[\w$]+\.)*(Conditional[\w$]*)\b")
_IDENT_RE = re.compile(r"[A-Za-z_$][\w$]*")


def _only_null(body: str, var: str) -> bool:
    # 메서드 안에서 그 변수에 넣는 값이 모두 null이면 null을 돌려준다
    values = [m.group(1).strip() for m in re.finditer(r"(?<![\w$.])" + re.escape(var) + r"[ \t\r\n]*=(?!=)([^;]*);",
                                                      body)]
    return bool(values) and all(v == "null" for v in values)


def _returns_only_null(body: str) -> bool:
    # 본문의 return이 모두 null이거나 null만 넣은 변수면 등록 빈을 돌려주지 않는다
    values = [m.group(1).strip() for m in _RETURN_RE.finditer(body)]
    if not values:
        return False
    return all(v == "null" or (_IDENT_RE.fullmatch(v) is not None and _only_null(body, v)) for v in values)


def check_registrations(text: str | None, record: list[dict[str, str]]) -> list[Finding]:
    """기록한 등록 가운데 결과 코드에서 등록되지 않은 것을 반환한다.
    등록마다 기록한 빈 메서드로 판단한다. 메서드가 있고 ``@Bean``이며 ``null``만 반환하지 않으면 등록된 것이다.
    메서드가 없으면 다른 등록의 메서드가 아닌 ``@Bean`` 메서드가 그 클래스를 만들 때만 등록된 것이다.
    ``text``가 None이면(파일이 없거나 읽지 못함) 모든 등록이 unconfirmed다."""
    if text is None:
        return [Finding(r.get("kind", ""), r.get("name", ""), r.get("cls", ""), "unconfirmed") for r in record]
    from sbmig.analyze.struts1 import java_code_view
    code = java_code_view(text[:MAX_BYTES])
    found = members(code)
    by_name: dict[str, list[Member]] = {}
    for m in found:
        by_name.setdefault(m.name, []).append(m)
    recorded = {r.get("bean", "") for r in record if r.get("bean")}
    marks = markers(text)
    out: list[Finding] = []
    for r in record:
        own = [m for m in by_name.get(r.get("bean", ""), []) if m.bean]
        if own:
            body, head = code[own[0].start:own[0].end], own[0].header
            cond = _CONDITIONAL_RE.search(head)
            detail = "disabled" if _DISABLED_RE.search(body) else "null" if _returns_only_null(body) else ""
            if detail:
                mk = _marker_for(marks, r)
                out.append(Finding(r.get("kind", ""), r.get("name", ""), r.get("cls", ""), "missing", mk,
                                   detail=detail, bean=r.get("bean", "")))
                continue
            if cond:
                # 조건이 붙은 빈은 설정에 따라 등록되거나 안 된다. 코드만으로는 알 수 없다
                out.append(Finding(r.get("kind", ""), r.get("name", ""), r.get("cls", ""), "unconfirmed",
                                   why=UNCONFIRMED_CONDITIONAL.format(bean=r.get("bean", ""), ann=cond.group(1))))
                continue
            live = True
        elif by_name.get(r.get("bean", "")):
            live = False                                # 메서드는 있지만 @Bean이 아니다
        else:
            rx = _created_re(r, code)
            others = [m for m in found if m.bean and m.name not in recorded]
            mine = [m for m in found if m.name in recorded]
            # 다른 등록의 기록된 메서드 안에서 만드는 것은 그 등록의 것이라 세지 않는다
            made = [x for x in rx.finditer(code) if not any(m.start < x.start() < m.end for m in mine)]
            live = any(any(m.start < x.start() < m.end for m in others) for x in made)
            if not live and made:
                # 기록한 메서드는 없지만 클래스 어딘가에서 만든다. 등록되는지 이 코드만으로는 알 수 없다
                out.append(Finding(r.get("kind", ""), r.get("name", ""), r.get("cls", ""), "unconfirmed",
                                   why=UNCONFIRMED_ELSEWHERE.format(bean=r.get("bean", ""))))
                continue
        if live:
            continue
        out.append(Finding(r.get("kind", ""), r.get("name", ""), r.get("cls", ""), "missing", _marker_for(marks, r)))
    return out


def _marker_for(marks: list[Disabled], r: dict[str, str]) -> Disabled | None:
    return next((d for d in marks if d.cls and d.cls == r.get("cls")), None) or \
        next((d for d in marks if d.kind == r.get("kind") and d.name == r.get("name")), None)


def handover_line(f: Finding, path: str, library: str = "", *, none_found: bool = False,
                  jakarta_since: str = "", why: str = "", known: bool = False) -> str:
    """확인하지 못한 등록 하나의 인수인계 줄(영어)을 만든다. 한국어는 ``sbmig/report/i18n.py``의 패턴이 만든다.
    이유는 주석 표시가 있거나 실행이 이유를 알 때(``known``: 라이브러리를 찾았고 Jakarta 빌드가 없음)만 쓴다.
    ``library``는 g:a 또는 g:a:v이고, 모르면 빈 문자열이다. unconfirmed면 ``why``(생성 클래스가 없음 / 읽지 못함)를 쓴다."""
    who = f"{LINE_PREFIX}{f.kind} `{f.name}` (`{f.cls or '?'}`)"
    if f.state == "unconfirmed":
        return f"{who}: sbmig could not confirm that the result registers it ({f.why or why}); check that the " \
               "application registers it"
    if f.detail:
        what = "disables it (setEnabled(false))" if f.detail == "disabled" else "returns null"
        head = f"{who} is NOT registered in the result: its bean method `{f.bean}` in `{path}` {what}"
    else:
        head = f"{who} is NOT registered in the result: no @Bean method of `{path}` creates it any more"
    if f.marker is None and not known:
        return f"{head}; register it again as web.xml declared it"
    key = ":".join(library.split(":")[:2]) if library else ""
    if not library:
        return f"{head}; the library that provides it is not known; find that library, obtain its Jakarta build, " \
               "declare it and restore the bean"
    lib = f"; library `{library}`" + (": no Jakarta build was found in the repositories sbmig asked" if none_found else "")
    if jakarta_since:
        todo = f"; obtain `{key}:{jakarta_since}` (its first Jakarta release), declare it and restore the bean"
    else:
        todo = f"; obtain a Jakarta build of `{key}` or a replacement, declare it and restore the bean"
    return head + lib + todo


UNCONFIRMED_GONE = "the generated class `{path}` is not in the result"
UNCONFIRMED_ELSEWHERE = "its bean method `{bean}` is gone and the class is created outside a @Bean method"
UNCONFIRMED_CONDITIONAL = "its bean method `{bean}` carries @{ann}, so the configuration decides"
UNCONFIRMED_UNREADABLE = "the generated class `{path}` could not be read"


def library_changed_line(kind: str, name: str, cls: str, old: str, new: str, *, major: bool = False) -> str:
    """버전을 바꾼 라이브러리에서 오는 web.xml 등록 하나의 인수인계 줄(영어)을 만든다. 한국어는 i18n 패턴이 만든다."""
    return (f"{LINE_PREFIX}{kind} `{name}` (`{cls}`) runs on a library whose version this run changed: `{old}` → "
            f"`{new}`" + ("; a major upgrade — operator check" if major else "")
            + "; check its configuration and the pages it serves on the new version")


def safeguard_line(path: str, bean: str) -> str:
    """forward 뒤 응답을 열어 두는 빈이 결과에서 사라졌다는 인수인계 줄(영어)을 만든다."""
    return (f"the generated `{path}` no longer keeps the embedded Tomcat from finishing the response after a forward "
            f"(bean `{bean}` is gone): filters registered from web.xml that write after the chain may send empty pages; "
            "restore the bean")


def safeguard_live(text: str | None, bean: str) -> bool:
    """생성 클래스에 그 이름의 ``@Bean`` 메서드가 있고 ``null``만 반환하지 않으면 True를 반환한다."""
    if text is None or not bean:
        return False
    from sbmig.analyze.struts1 import java_code_view
    code = java_code_view(text[:MAX_BYTES])
    return any(m.name == bean and m.bean and not _returns_only_null(code[m.start:m.end]) for m in members(code))
