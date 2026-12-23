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
never edited. Contract: `docs/INTERFACES.md` "v2.1z-dd". `creation_line`, `commented_out` and `cannot_run_line` serve
`sbmig.loop.webxml_javax` (a registration that compiles but cannot run); they only compute text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

FLAG = "webxml-registration-disabled"
# 생성한 내장 Tomcat 보완 파일이 실행이 쓴 그대로가 아닐 때의 플래그(두 흐름 모두)
SAFEGUARD_FLAG = "tomcat-safeguard-changed"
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
    """멤버 선언부에서 메서드 이름을 찾는다. 재구성이 기록한 빈 메서드와 이름으로 맞춰 본다. 없으면 빈 문자열이다."""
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
    """``@Bean``이 붙은 메서드 본문의 (시작, 끝) 위치를 모두 반환한다. ``code``는 주석과 문자열을 지운 코드다."""
    return [(m.start, m.end) for m in members(code) if m.bean]


def _created_re(reg: dict[str, str], code: str) -> re.Pattern[str]:
    """등록할 클래스를 코드에서 만드는 곳(``new C(``, ``C::new``)을 찾는 정규식을 만든다.
    기록한 빈 메서드가 없어졌을 때, 다른 메서드가 같은 필터나 서블릿을 만드는지 확인하는 데 쓴다."""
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
    """메서드 안에서 그 변수에 넣는 값이 모두 ``null``이면 True를 반환한다. 이 변수를 반환하는 빈은 등록되지 않는다.
    값을 넣는 곳이 없으면 False다."""
    values = [m.group(1).strip() for m in re.finditer(r"(?<![\w$.])" + re.escape(var) + r"[ \t\r\n]*=(?!=)([^;]*);",
                                                      body)]
    return bool(values) and all(v == "null" for v in values)


def _returns_only_null(body: str) -> bool:
    """메서드가 ``null``이나 ``null``만 넣은 변수만 반환하면 True를 반환한다. 메서드가 있어도 등록은 되지 않은 것이다.
    ``return``이 없으면 False다."""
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


def _own_member(code: str, row: dict[str, str]) -> Member | None:
    return next((m for m in members(code) if m.bean and m.name and m.name == row.get("bean", "")), None)


def creation_line(text: str, row: dict[str, str]) -> int:
    """등록의 빈 메서드 안에서 등록할 클래스를 만드는 줄의 번호(1부터)를 반환한다. 찾지 못하면 0이다."""
    from sbmig.analyze.struts1 import java_code_view
    code = java_code_view(text[:MAX_BYTES])
    m = _own_member(code, row)
    if m is None:
        return 0
    at = _created_re(row, code).search(code, m.start, m.end)
    return code.count("\n", 0, at.start()) + 1 if at else 0


def commented_out(text: str, row: dict[str, str], why: str) -> str | None:
    """등록의 빈 메서드를 줄 주석으로 바꾸고 위에 ``MIGRATION-TODO web.xml`` 표시 줄을 넣은 코드를 반환한다.
    그 메서드가 없거나, 같은 줄에 다른 코드가 있어 그것까지 주석이 되면 None이다. 나머지 줄은 바이트까지 그대로다."""
    from sbmig.analyze.struts1 import _JAVA_SKIP_RE
    if len(text) > MAX_BYTES:
        return None
    # 원문에서 자를 위치가 필요하므로 주석과 문자열을 같은 길이의 공백으로 바꾼다
    code = _JAVA_SKIP_RE.sub(lambda x: re.sub(r"[^\r\n]", " ", x.group(0)), text)
    m = _own_member(code, row)
    if m is None:
        return None
    start = m.start - len(m.header.lstrip())
    first = code.rfind("\n", 0, start) + 1
    last = code.find("\n", m.end)
    last = len(text) if last < 0 else last
    if code[first:start].strip() or code[m.end + 1:last].strip():
        return None
    indent = text[first:start] if not text[first:start].strip() else ""
    eol = "\r\n" if text[first:last].endswith("\r") else "\n"
    # 이름의 공백, 괄호, 콜론, 역슬래시는 표시 줄의 모양을 깨므로 바꿔 쓴다
    name = re.sub(r"[\s(:\\]+", "_", row.get("name", "")) or "-"
    out = [f"{indent}// MIGRATION-TODO web.xml {row.get('kind', '')} {name} ({row.get('cls', '')}): {why}{eol}"]
    for ln in text[first:last].split("\n"):
        body = ln[len(indent):] if ln.startswith(indent) else ln.lstrip(" \t")
        out.append(f"{indent}// {body}" if body.strip() else f"{indent}//{body[-1:] if body.endswith(chr(13)) else ''}")
    return text[:first] + out[0] + "\n".join(out[1:]) + text[last:]


def _marker_for(marks: list[Disabled], r: dict[str, str]) -> Disabled | None:
    """빠진 등록에 대해 코드에 남은 ``MIGRATION-TODO`` 표시를 찾는다. 인수인계 줄에 빠진 이유를 쓸 때 쓴다.
    클래스가 같은 표시가 먼저고, 없으면 종류와 이름이 같은 표시다. 둘 다 없으면 None이다."""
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


def cannot_run_line(kind: str, name: str, cls: str, library: str = "") -> str:
    """결과에 등록되어 있지만 라이브러리가 javax.servlet용이라 실행되지 않는 등록의 인수인계 줄(영어)을 만든다.
    빼고 나면 빌드가 실패해 되돌린 등록이나, 멈추라는 요청 때문에 빼지 않은 등록이다. 한국어는 i18n 패턴이 만든다."""
    key = ":".join(library.split(":")[:2]) if library else ""
    return (f"{LINE_PREFIX}{kind} `{name}` (`{cls}`) is registered in the result but cannot run: "
            + (f"library `{library}`" if library else "its library")
            + " is built on javax.servlet; before the application is started, obtain a Jakarta build of "
            + (f"`{key}`" if key else "it") + " or a replacement and declare it, or remove the registration")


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
    """내장 Tomcat이 forward 뒤에 응답을 닫지 않게 하는 빈이 결과에서 사라졌다는 인수인계 줄(영어)을 만든다.
    이 빈이 없으면 web.xml 필터가 뒤에 쓰는 내용이 빠져 빈 화면이 나갈 수 있다."""
    return (f"the generated `{path}` no longer keeps the embedded Tomcat from finishing the response after a forward "
            f"(bean `{bean}` is gone): filters registered from web.xml that write after the chain may send empty pages; "
            "restore the bean")


def as_written(data: bytes | None, sha256: str) -> bool:
    """생성 파일의 바이트가 쓴 때와 같은 SHA-256 값이면 True를 반환한다. 파일이 없으면 False다.
    생성한 보완 파일은 수정 루프가 바꿀 것이 아니다. 그래서 내용을 해석하지 않고 바이트로만 비교한다."""
    if data is None or not sha256:
        return False
    import hashlib
    return hashlib.sha256(data).hexdigest() == sha256


# 보완 파일 종류마다, 쓴 그대로가 아니면 무엇이 일어나는지
_CHANGED_EFFECT = {
    "keep-open": "filters registered from web.xml that write after the chain may send empty pages under java -jar",
    "jsp-mapping": "the project's servlet mapped to *.jsp / *.jspx may not be called under java -jar",
    "context-xml": "an external Tomcat 11 may finish the response after a forward, so filters registered from web.xml "
                   "that write after the chain may send empty pages there",
}


def safeguard_changed_line(path: str, kind: str = "keep-open") -> str:
    """생성한 보완 파일이 실행이 쓴 그대로가 아니라는 인수인계 줄(영어)을 만든다. 종류마다 그 결과를 함께 쓴다.
    종류를 모르면 forward 뒤 응답 유지 클래스의 문장을 쓴다."""
    effect = _CHANGED_EFFECT.get(kind, _CHANGED_EFFECT["keep-open"])
    return f"the generated `{path}` is no longer as the run wrote it (changed or removed): {effect}; put it back as generated"


def safeguard_live(text: str | None, bean: str) -> bool:
    """sbmig가 만든 내장 Tomcat 보완 빈이 결과 코드에 아직 살아 있으면 True를 반환한다.
    그 이름의 ``@Bean`` 메서드가 있고 ``null``만 반환하지 않아야 한다. 파일이 없으면(``text``가 None) False다."""
    if text is None or not bean:
        return False
    from sbmig.analyze.struts1 import java_code_view
    code = java_code_view(text[:MAX_BYTES])
    return any(m.name == bean and m.bean and not _returns_only_null(code[m.start:m.end]) for m in members(code))


_CONTEXT_TAG_RE = re.compile(r"<\s*Context\b")
_CONTEXT_ATTR_RE = re.compile(r"""\bsuspendWrappedResponseAfterForward\s*=\s*["']false["']""")
MAX_TAG_CHARS = 64 * 1024                      # <Context> 시작 태그 하나에서 읽는 최대 글자 수


def _without_xml_comments(text: str) -> str:
    """XML 주석을 뺀 글을 반환한다. 글을 한 번만 훑는다. 닫히지 않은 주석은 끝까지 주석으로 본다."""
    out: list[str] = []
    i = 0
    while True:
        j = text.find("<!--", i)
        if j < 0:
            out.append(text[i:])
            return "".join(out)
        out.append(text[i:j])
        k = text.find("-->", j + 4)
        if k < 0:
            return "".join(out)
        i = k + 3


def context_xml_live(text: str | None) -> bool:
    """``context.xml``의 ``<Context>``가 forward 뒤 응답을 열어 두는 속성(값 ``false``)을 지니면 True를 반환한다.
    주석 안의 글은 보지 않는다. 파일이 없으면 False다."""
    if text is None:
        return False
    code = _without_xml_comments(text[:MAX_BYTES])
    # 루트 요소인 첫 <Context> 시작 태그만 본다
    m = _CONTEXT_TAG_RE.search(code)
    if m is None:
        return False
    end = code.find(">", m.end(), m.end() + MAX_TAG_CHARS)
    return end >= 0 and bool(_CONTEXT_ATTR_RE.search(code, m.end(), end))
