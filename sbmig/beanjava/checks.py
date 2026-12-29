"""LLM 답을 믿기 전에 형식과 옮긴 빈의 이름, 클래스, 플레이스홀더, 수명 속성, 더한 동작을 검사하는 모듈.
결과는 코드와 이름뿐이고 값은 담지 않는다.

Contract: docs/INTERFACES.md "v2.1z-dv" part 3, "Checks before an answer is believed", with the review decisions of
2026-12-10 (findings ``bean-extra`` and ``attribute-lost``, sub-code ``unicode-escape``). The checks ask only for
what the text decides; a correct answer is never refused for style.

Reading the Java text (``scan_java``): comments become spaces and string literals keep their quotes with their
inside blanked, so offsets stay; the decoded literals are kept with their spans. A name inside a comment counts for
nothing. Any ``\\uXXXX`` escape is refused first: javac decodes them before it reads anything, so no check could be
trusted after one.

- Names (``bean-missing`` / ``bean-extra``): the ``@Bean`` declarations of the main class give names (``name =`` /
  ``value =`` / the bare value, one literal or an array; else the method name). Each moving element is a group: a
  bean's id and names plus the moving aliases that point at it (a ``util:`` element: its id). The group's names must
  all be on ONE declaration, the one whose first name belongs to the group; a name of no group is ``bean-extra``.
  An alias on its own ``@Bean`` method is therefore ``bean-missing``.
- ``placeholder-lost``: each ``${…}`` / ``#{…}`` of a moving element is inside a string literal, or (a single
  ``${key}`` / ``${key:default}``) its key is the first literal argument of ``getProperty`` /
  ``getRequiredProperty``, with a second argument exactly when the placeholder has a default (its text unchecked).
- ``attribute-lost`` (a mention check, not a proof): for a moving element with ``scope`` other than singleton,
  ``lazy-init="true"``, ``primary="true"``, ``depends-on``, ``init-method`` or ``destroy-method`` other than
  ``close`` / ``shutdown``, the main class's code or literals mention the scope word, ``Lazy``, ``Primary``, each
  depends-on name (in a literal), the method name (a literal or an identifier: ``x.init()`` counts).
- ``adds-behaviour``: the listed annotations anywhere, a static or (top-level class body) instance initializer,
  ``Runtime.getRuntime``, ``ProcessBuilder``, ``System.exit``, and any Spring annotation on a helper file.
- ``destroy-lost``: a moving element without ``destroy-method`` whose class source directly implements
  ``AutoCloseable`` / ``Closeable`` (``Element.closeable``) while its ``@Bean`` says ``destroyMethod = ""``: Spring
  closes the XML bean, the Java one would not be (proven by the integration test). The reverse (a ``close()`` the
  ``@Bean`` default starts calling) is not checked: a superclass nobody read may be closeable.
- ``factory-call``: a literal starting with ``&``; ``FACTORY_BEAN_PREFIX``; a call ``m(…)`` / ``this.m(…)`` (with or
  without arguments) of a sibling ``@Bean`` method declared to return ``FactoryBean`` / ``SmartFactoryBean`` or the
  class of a moving element the survey knows to be a FactoryBean, not followed by ``.getObject()``.
Not caught (limits): swapped constructor arguments, a ``ref`` replaced by ``new``, the destroy method ``@Bean``
infers, a FactoryBean method declared ``Object``, ``this::m``, ``'&' + "x"``, a FactoryBean injected as a parameter.
"""
from __future__ import annotations

import posixpath
import re
from collections.abc import Collection, Mapping, Sequence

from sbmig.beanjava.answer import ANSWER_PROBLEMS, UNICODE_ESCAPE
from sbmig.beanjava.appclass import unquote
from sbmig.beanjava.model import Answer, Element, Finding, Survey, XmlFile, kept_elements
from sbmig.beanjava.prompt import safe_name
from sbmig.fix.prompt_mask import MASK_TOKEN
from sbmig.fwconvert import owncarry as oc
from sbmig.fwupgrade.contextxml import single_placeholder, split_names

_CODE_START = re.compile(r'/\*|//|"""|"|\'')
_STR = re.compile(r'"(?:\\.|[^"\\\n])*"?')
_CHR = re.compile(r"'(?:\\.|[^'\\\n])*'?")
_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_CONFIGURATION = re.compile(r"@\s*(?:org\s*\.\s*springframework\s*\.\s*context\s*\.\s*annotation\s*\.\s*)?"
                            r"Configuration\b")
_ADDS = re.compile(r"@\s*(?:[A-Za-z_$][\w$]*\s*\.\s*)*(ComponentScans?|ImportResource|Import|PropertySources?|"
                   r"Profile|Conditional[\w$]*|SpringBootApplication|EnableAutoConfiguration|Enable[\w$]*)\b")
_ADDS_CALLS = (("Runtime.getRuntime", re.compile(r"\bRuntime\s*\.\s*getRuntime\b")),
               ("ProcessBuilder", re.compile(r"\bProcessBuilder\b")),
               ("System.exit", re.compile(r"\bSystem\s*\.\s*exit\b")),
               ("static-initializer", re.compile(r"(?<![\w$])static\s*\{")))
_BEAN_ANN = re.compile(r"@\s*(?:[A-Za-z_$][\w$]*\s*\.\s*)*Bean\b(?!\s*\.)")
_ANN_ANY = re.compile(r"@\s*([A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*)")
_METHOD_HEAD = re.compile(r"\s*((?:(?:public|protected|private|static|final|synchronized)\s+)*)"
                          r"((?:[A-Za-z_$][\w$]*\s*\.\s*)*[A-Za-z_$][\w$]*(?:\s*<[^(){};]{0,400}?>)?(?:\s*\[\s*\])*)"
                          r"\s+([A-Za-z_$][\w$]*)\s*\(")
_GET_PROPERTY = re.compile(r"(?<![\w$])(?:getProperty|getRequiredProperty)\s*\(")
_FACTORY_TYPES = frozenset({"FactoryBean", "SmartFactoryBean"})
_JAVA_LANG_ANNOTATIONS = frozenset({"Override", "SuppressWarnings", "Deprecated", "FunctionalInterface",
                                    "SafeVarargs"})
_NO_DESTROY_CHECK = frozenset({"", "close", "shutdown", "(inferred)"})


# ---- 자바 글 읽기 ------------------------------------------------------------------------------------------------

def scan_java(text: str) -> tuple[str, list[tuple[int, int, str]]]:
    """주석을 공백으로, 문자열 안쪽을 공백으로 바꾼 같은 길이의 코드와 (시작, 끝, 글) 리터럴 목록을 반환한다.
    한 번만 훑는다. 줄바꿈은 그대로 둔다."""
    out: list[str] = []
    lits: list[tuple[int, int, str]] = []
    i, n = 0, len(text)

    def blank(s: str) -> str:
        return "".join("\n" if c == "\n" else " " for c in s)

    while i < n:
        m = _CODE_START.search(text, i)
        if not m:
            out.append(text[i:])
            break
        j = m.start()
        out.append(text[i:j])
        tok = m.group(0)
        if tok == "/*":
            end = text.find("*/", j + 2)
            i = n if end < 0 else end + 2
            out.append(blank(text[j:i]))
            continue
        if tok == "//":
            end = text.find("\n", j)
            i = n if end < 0 else end
            out.append(blank(text[j:i]))
            continue
        if tok == '"""':
            k = j + 3
            while True:
                end = text.find('"""', k)
                if end < 0:
                    i = n
                    break
                back = 0
                while end - back - 1 >= j + 3 and text[end - back - 1] == "\\":
                    back += 1
                if back % 2 == 0:
                    i = end + 3
                    break
                k = end + 1
            body = text[j + 3:max(j + 3, i - 3)]
            body = body.split("\n", 1)[1] if "\n" in body else body
            lits.append((j, i, "\n".join(ln.strip() for ln in body.split("\n")).strip("\n")))
            out.append('"' + blank(text[j + 1:i - 1]) + '"' if i - j >= 2 else blank(text[j:i]))
            continue
        if tok == '"':
            i = _STR.match(text, j).end()
            lit = text[j:i]
            lits.append((j, i, unquote(lit if lit.endswith('"') and len(lit) > 1 else lit + '"')))
            out.append('"' + blank(text[j + 1:i - 1]) + '"' if i - j >= 2 else '"')
            continue
        i = _CHR.match(text, j).end()
        out.append("'" + blank(text[j + 1:i - 1]) + "'" if i - j >= 2 else "'")
    return "".join(out), lits


def split_java(text: str) -> tuple[str, list[str]]:
    """자바 글을 코드와 문자열 리터럴 목록으로 나눠 반환한다. 코드에서는 주석과 리터럴 안쪽이 공백이다.
    코드에서 이름을 찾을 때 주석이나 문자열 속의 같은 단어에 속지 않게 한다. 위치가 필요하면 ``scan_java``를 쓴다."""
    code, lits = scan_java(text)
    return code, [v for _s, _e, v in lits]


def _close_paren(code: str, k: int, limit: int = 8000) -> int:
    """``code[k]``의 여는 괄호와 짝인 닫는 괄호의 위치를 반환한다. 못 찾으면 -1이다."""
    depth = 0
    for j in range(k, min(len(code), k + limit)):
        if code[j] == "(":
            depth += 1
        elif code[j] == ")":
            depth -= 1
            if depth == 0:
                return j
    return -1


def _segments(code: str, a: int, b: int) -> list[tuple[int, int]]:
    """``code[a:b]``를 괄호 밖의 쉼표로 나눠 (시작, 끝) 구간 목록을 반환한다.
    어노테이션 인수와 배열 항목을 하나씩 읽을 때 쓴다. 쉼표가 없으면 구간은 하나다."""
    out: list[tuple[int, int]] = []
    depth, s = 0, a
    for j in range(a, b):
        c = code[j]
        if c in "({[":
            depth += 1
        elif c in ")}]":
            depth -= 1
        elif c == "," and depth == 0:
            out.append((s, j))
            s = j + 1
    out.append((s, b))
    return out


def _lits_in(lits: list[tuple[int, int, str]], a: int, b: int) -> list[str]:
    """``a``와 ``b`` 사이에 온전히 들어 있는 문자열 리터럴의 값만 반환한다."""
    return [v for s, e, v in lits if s >= a and e <= b]


def bean_decls(code: str, lits: list[tuple[int, int, str]], *, consts: Mapping[str, str] | None = None
               ) -> list[tuple[str, str, int, tuple[str, ...], int, str | None]]:
    """``@Bean`` 메서드마다 (반환 타입, 메서드 이름, 이름 위치, 빈 이름들, 중괄호 깊이, destroyMethod 값)을 반환한다.
    destroyMethod를 쓰지 않았으면 마지막 값은 None이다.
    이름 인수는 문자열 리터럴이거나 ``consts``에 있는 상수다. 풀지 못한 이름은 빠진다."""
    found: list[tuple[str, str, int, tuple[str, ...], int, str | None]] = []
    depth_at = _depths(code)
    starts = {s: v for s, _e, v in lits}
    for m in _BEAN_ANN.finditer(code):
        pos = m.end()
        names: list[str] | None = None
        destroy: str | None = None
        k = pos
        while k < len(code) and code[k].isspace():
            k += 1
        if k < len(code) and code[k] == "(":
            close = _close_paren(code, k)
            if close < 0:
                continue
            segs = _segments(code, k + 1, close)
            for s, e in segs:
                if re.match(r"\s*destroyMethod\s*=", code[s:e]):
                    got = _lits_in(lits, s, e)
                    destroy = got[0] if len(got) == 1 else "?"
            keyed = [(s, e) for s, e in segs if re.match(r"\s*(?:name|value)\s*=", code[s:e])]
            plain = [(s, e) for s, e in segs if "=" not in code[s:e] and code[s:e].strip()]
            for s, e in keyed or plain[:1]:
                names = (names or []) + _name_items(code, s, e, starts, consts or {})
            pos = close + 1
        for _ in range(16):
            k = pos
            while k < len(code) and code[k].isspace():
                k += 1
            am = _ANN_ANY.match(code, k)
            if am is None:
                break
            pos = am.end()
            q = pos
            while q < len(code) and code[q].isspace():
                q += 1
            if q < len(code) and code[q] == "(":
                close = _close_paren(code, q)
                pos = close + 1 if close >= 0 else pos
        hm = _METHOD_HEAD.match(code, pos)
        if hm is None:
            continue
        method = hm.group(3)
        found.append((re.sub(r"\s+", "", hm.group(2)), method, hm.start(3),
                      tuple(names) if names is not None else (method,), depth_at[m.start()], destroy))
    return found


def _depths(code: str) -> list[int]:
    """위치마다 그 앞의 중괄호 깊이를 담은 목록을 반환한다. 리터럴과 주석은 이미 지운 코드다."""
    out = [0] * (len(code) + 1)
    d = 0
    for i, c in enumerate(code):
        out[i] = d
        if c == "{":
            d += 1
        elif c == "}":
            d -= 1
    out[len(code)] = d
    return out


def _name_items(code: str, s: int, e: int, starts: Mapping[int, str], consts: Mapping[str, str]) -> list[str]:
    """``name = …`` 구간에서 이름 하나하나를 읽어 반환한다. 리터럴과 풀 수 있는 상수만 이름이 된다."""
    eq = code.find("=", s, e)
    a = eq + 1 if eq >= 0 and re.match(r"\s*(?:name|value)\s*=", code[s:e]) else s
    while a < e and code[a] in " \t\r\n{":
        a += 1
    b = e
    while b > a and code[b - 1] in " \t\r\n}":
        b -= 1
    out: list[str] = []
    for x, y in _segments(code, a, b):
        while x < y and code[x].isspace():
            x += 1
        item = code[x:y].strip()
        if x in starts and item.startswith('"'):
            out.append(starts[x])
        elif re.fullmatch(r"[A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)?", item):
            key = re.sub(r"\s+", "", item)
            if key in consts:
                out.append(consts[key])
    return out


_CONST = re.compile(r"(?<![\w$])(?:(?:static|final|public|private|protected)\s+)*"
                    r"(?:static\s+final|final\s+static)\s+String\s+([A-Za-z_$][\w$]*)\s*=\s*")


def _constants(scans: Mapping[str, tuple[str, list[tuple[int, int, str]]]], main_path: str) -> dict[str, str]:
    """주 클래스와 도움 파일의 ``static final String`` 상수를 리터럴로 정한 것만 모아 반환한다.
    주 클래스의 것은 이름만으로, 도움 파일의 것은 ``클래스.이름``으로 찾는다."""
    out: dict[str, str] = {}
    for path, (code, lits) in scans.items():
        starts = {s: (e, v) for s, e, v in lits}
        owner = posixpath.basename(path)[:-5]
        for m in _CONST.finditer(code):
            hit = starts.get(m.end())
            if hit is None:
                continue
            j = hit[0]
            while j < len(code) and code[j].isspace():
                j += 1
            if j >= len(code) or code[j] != ";":
                continue
            name = m.group(1)
            out[f"{owner}.{name}"] = hit[1]
            if path == main_path:
                out.setdefault(name, hit[1])
    return out


# ---- 결과 ------------------------------------------------------------------------------------------------------

def _format(sub: str) -> Finding:
    """형식 문제 하나를 ``Finding``으로 만든다. 모르는 세부 코드는 ``no-answer``로 바꾼다."""
    return Finding("format", (sub if sub in ANSWER_PROBLEMS else "no-answer",))


def _show(names: Sequence[str]) -> tuple[tuple[str, ...], int]:
    """이름을 기록에 그대로 쓸 수 있는 것과 숨길 것으로 나눈다. 쓸 수 있는 이름과 숨긴 이름의 수를 반환한다.
    이름처럼 보이지 않는 글은 LLM이 지어낸 값일 수 있어서 수만 남긴다."""
    ok = tuple(dict.fromkeys(n for n in names if safe_name(n)))
    return ok, sum(1 for n in names if not safe_name(n))


def _finding(code: str, names: Sequence[str], count: int | None = None) -> Finding:
    """이름이 있는 문제 하나를 ``Finding``으로 만든다. ``count``를 주지 않으면 숨긴 이름의 수가 들어간다."""
    shown, hidden = _show(names)
    return Finding(code, shown, hidden if count is None else count)


def check_answer(survey: Survey, file: XmlFile, answer: Answer, *, written: Collection[str] = ()) -> list[Finding]:
    """LLM 답이 XML의 빈을 빠뜨리거나 바꾸지 않았는지 검사하고 문제 목록을 반환한다. 답을 프로젝트에 쓰기 전에 호출한다.
    빈 목록이면 답을 받아들인다. 문제가 있으면 그 내용을 붙여 LLM에 다시 요청한다.
    ``written``은 이미 받아들인 다른 답이 쓰는 경로다. 같은 경로를 쓰면 ``path-taken``이다.
    예외를 던지지 않는다. 검사하다 실패한 답은 형식 오류로 본다."""
    try:
        return _check(survey, file, answer, written)
    except Exception:  # noqa: BLE001 - 검사하다 생긴 예외는 형식 오류로 본다
        return [_format("no-answer")]


def _check(survey: Survey, file: XmlFile, answer: Answer, written: Collection[str] = ()) -> list[Finding]:
    """검사를 모두 실행하고 찾은 문제를 모아 반환한다. 첫 문제에서 멈추지 않는다. 다음 요청에 한꺼번에 알리기 위해서다.
    읽지 못한 답과 ``\\uXXXX`` 이스케이프가 있는 답은 더 검사할 수 없으므로 형식 문제 하나만 반환한다.
    검사 대상은 LLM이 옮긴 요소다. ``<keep-xml>``로 남긴 요소와 그 별칭은 뺀다."""
    if answer.status != "ok":
        return [_format(answer.reason if answer.status == "invalid" else "no-answer")]
    files = dict(answer.files)
    if any(UNICODE_ESCAPE.search(text) for text in files.values()):
        return [_format("unicode-escape")]
    t = file.target
    out: list[Finding] = []
    offered_names = {n for e in file.offered for n in e.names}
    staying = {n for e in file.elements if not e.offered for n in (*e.names, e.tag)}
    unknown = [k for k in answer.kept if k not in offered_names and k not in staying]
    kept, aliases = kept_elements(file, answer.kept)
    moved = [e for e in file.offered if e.index not in kept and e.index not in aliases]
    out += [_format(s) for s in dict.fromkeys(_placement(survey, file, files, bool(moved)))]
    taken = {str(w).lower() for w in written or ()}
    clash = [p for p in files if p.lower() in taken]
    if clash:
        out.append(_finding("path-taken", clash))
    if unknown:
        out.append(_finding("unknown-keep", unknown))
    scans = {p: scan_java(text) for p, text in files.items()}
    main = scans.get(t.java_path)
    consts = _constants(scans, t.java_path)
    codes = [c for c, _l in scans.values()]
    all_lits = [lit for _c, ls in scans.values() for lit in ls]
    lit_values = [v for _s, _e, v in all_lits]
    code = "\n".join(codes)
    idents = set(_IDENT.findall(code))
    decls = bean_decls(*main, consts=consts) if main is not None else []
    if any(d[4] != 1 for d in decls):
        out.insert(0, _format("nested-bean"))
    decls = [d for d in decls if d[4] == 1]
    missing, extra = _names(moved, decls)
    if missing:
        out.append(_finding("bean-missing", missing))
    if extra:
        out.append(_finding("bean-extra", extra))
    no_class: list[str] = []
    for e in moved:
        simple = e.cls.rsplit(".", 1)[-1].rsplit("$", 1)[-1] if e.cls else ""
        if simple and _IDENT.fullmatch(simple) and simple not in idents and not any(simple in x for x in lit_values):
            no_class.append(e.key)
    if no_class:
        out.append(_finding("class-missing", no_class))
    lost, lost_names = _placeholders_lost(moved, scans)
    if lost:
        out.append(_finding("placeholder-lost", lost_names, lost))
    if main is not None:
        gone = _attributes_lost(moved, main)
        if gone:
            out.append(_finding("attribute-lost", gone))
    unclosed = [e.key for e in moved if e.closeable and "destroy-method" not in dict(e.attrs)
                and any(d[5] == "" and e.key in d[3] for d in decls)]
    if unclosed:
        out.append(_finding("destroy-lost", unclosed))
    adds = _adds(scans, t.java_path)
    if adds:
        out.append(Finding("adds-behaviour", tuple(dict.fromkeys(adds))))
    if any(MASK_TOKEN in text for text in files.values()):
        out.append(Finding("mask-token"))
    fc = _factory_calls(scans, moved)
    if fc is not None:
        out.append(fc)
    return out


def _placement(survey: Survey, file: XmlFile, files: dict[str, str], moving: bool) -> list[str]:
    """답의 Java 파일이 정해 준 위치와 모양을 지켰는지 검사하고 형식 문제의 세부 코드 목록을 반환한다.
    폴더, 패키지, 파일마다 타입 하나, 주 클래스의 이름과 ``@Configuration``을 본다. 이미 있는 파일과 겹치는지도 본다.
    ``moving``은 옮긴 요소가 있는지다. 옮긴 요소가 있으면 주 클래스 파일이 꼭 있어야 한다."""
    t = file.target
    subs: list[str] = []
    if moving and t.java_path not in files:
        subs.append("main-file-missing")
    other_targets = {f.target.java_path.lower() for f in survey.files if f is not file and f.target.java_path}
    other_targets |= {p.lower() for f in survey.files for p in (f.aliases_path, f.scheduling_path) if p}
    taken = survey.taken.get(t.folder, frozenset())
    for path, text in files.items():
        if posixpath.dirname(path) != t.folder or not path.endswith(".java"):
            subs.append("path-outside-folder")
            continue
        if path != t.java_path and (posixpath.basename(path).lower() in taken or path.lower() in other_targets
                                    or path.lower() == t.java_path.lower()):
            subs.append("path-taken")
        unit = oc.parse_unit(path, text)
        stem = posixpath.basename(path)[:-5]
        if len(unit.types) != 1 or unit.types[0] != stem:
            subs.append("not-one-type")
        if unit.package != t.package:
            subs.append("wrong-package")
    main = files.get(t.java_path)
    if main is not None:
        code, _l = scan_java(main)
        cm = re.search(r"(?<![\w$.@])class\s+" + re.escape(t.class_name) + r"\b", code)
        ann = _CONFIGURATION.search(code)
        if cm is None or ann is None or ann.start() > cm.start():
            subs.append("no-configuration")
    return subs


def _names(moved: list[Element], decls: list[tuple[str, str, int, tuple[str, ...], int, str | None]]
           ) -> tuple[list[str], list[str]]:
    """옮긴 요소의 이름이 ``@Bean`` 이름으로 그대로 있는지 맞춰 보고 (빠진 이름, XML에 없던 이름)을 반환한다.
    다른 빈이 이름으로 찾기 때문에 이름이 달라지면 안 된다. 둘 다 비어 있으면 이름이 모두 맞는 것이다.
    빈 하나의 id, 다른 이름, 별칭은 ``@Bean`` 하나에 모두 있어야 한다. 별칭만 따로 만든 ``@Bean``은 빠진 것으로 본다."""
    groups: list[list[str]] = []
    group_of: dict[str, int] = {}
    alias_of: dict[str, list[str]] = {}
    for e in moved:
        if e.target:
            alias_of.setdefault(e.target, []).extend(e.names)
    for e in moved:
        if e.target:
            continue
        g = list(e.names)
        for n in e.names:
            g += [a for a in alias_of.get(n, ()) if a not in g]
        for n in g:
            group_of.setdefault(n, len(groups))
        groups.append(g)
    extra: list[str] = []
    owner: dict[int, set[str]] = {}
    for _rt, _m, _at, names, _depth, _destroy in decls:
        for n in names:
            if n not in group_of:
                extra.append(n)
        gi = group_of.get(names[0]) if names else None
        if gi is not None and gi not in owner:
            owner[gi] = set(names)
    missing: list[str] = []
    for gi, g in enumerate(groups):
        own = owner.get(gi, set())
        missing += [n for n in g if n not in own]
    return missing, extra


def _placeholders_lost(moved: list[Element], scans: dict[str, tuple[str, list[tuple[int, int, str]]]]
                       ) -> tuple[int, list[str]]:
    """XML에 있던 ``${…}``와 ``#{…}``가 Java 코드에도 있는지 확인한다. 설정값을 LLM이 고정값으로 바꾸는 것을 막는다.
    문자열에 그대로 있거나 ``getProperty``로 같은 키를 읽으면 있는 것으로 본다.
    (사라진 플레이스홀더 수, 그 요소 이름 목록)을 반환한다. 모두 있으면 0과 빈 목록이다."""
    lit_text = "\n".join(v for _c, ls in scans.values() for _s, _e, v in ls)
    props: set[tuple[str, bool]] = set()
    for code, lits in scans.values():
        starts = {s: (e, v) for s, e, v in lits}
        for m in _GET_PROPERTY.finditer(code):
            k = m.end()
            while k < len(code) and code[k].isspace():
                k += 1
            hit = starts.get(k)
            if hit is None:
                continue
            j = hit[0]
            while j < len(code) and code[j].isspace():
                j += 1
            props.add((hit[1], j < len(code) and code[j] == ","))
    lost, names = 0, []
    for e in moved:
        gone = 0
        for p in e.placeholders:
            if p in lit_text:
                continue
            single = single_placeholder(p)
            if single is not None and (single[0].strip(), single[1] is not None) in props:
                continue
            gone += 1
        if gone:
            lost += gone
            names.append(e.key)
    return lost, names


def _attributes_lost(moved: list[Element], main: tuple[str, list[tuple[int, int, str]]]) -> list[str]:
    """빈의 scope, lazy-init, primary, depends-on, init-method, destroy-method가 주 클래스에 언급되는지 확인한다.
    언급되지 않은 것을 ``요소:속성``으로 반환한다. 빈 목록이면 빠진 속성이 없다. Spring 기본값과 같은 값은 보지 않는다.
    그 단어가 코드에 있는지만 본다. 맞는 빈에 붙었는지까지는 확인하지 않는다."""
    code, lits = main
    values = [v for _s, _e, v in lits]
    low_code = code.lower()
    idents = set(_IDENT.findall(code))
    gone: list[str] = []

    def said(word: str) -> bool:
        return word in values or word in idents

    for e in moved:
        for attr, value in e.attrs:
            v = value.strip()
            ok = True
            if attr == "scope" and v and v != "singleton":
                ok = v.lower() in low_code or any(v.lower() in x.lower() for x in values)
            elif attr == "lazy-init" and v == "true":
                ok = re.search(r"\bLazy\b(?!\s*\(\s*(?:value\s*=\s*)?false\s*\))", code) is not None
            elif attr == "primary" and v == "true":
                ok = re.search(r"\bPrimary\b", code) is not None
            elif attr == "depends-on" and v:
                ok = all(n in values for n in split_names(v))
            elif attr == "init-method" and v:
                ok = said(v)
            elif attr == "destroy-method" and v not in _NO_DESTROY_CHECK:
                ok = said(v)
            if not ok:
                gone.append(f"{e.key}:{attr}")
    return gone


def _initializer(code: str) -> bool:
    """맨 바깥 클래스 본문에 인스턴스 초기화 블록(이름 없는 ``{ … }``)이 있으면 True를 반환한다.
    XML에는 없던 코드가 객체를 만들 때 실행되므로 더한 동작으로 본다. 주석과 문자열을 지운 코드를 받는다."""
    depth = 0
    prev = ""
    for c in code:
        if c == "{":
            if depth == 1 and prev in (";", "}", "{"):
                return True
            depth += 1
        elif c == "}":
            depth -= 1
        if not c.isspace():
            prev = c
    return False


def _adds(scans: dict[str, tuple[str, list[tuple[int, int, str]]]], main_path: str) -> list[str]:
    """XML에 없던 동작을 LLM이 더했는지 찾아 그 이름을 반환한다. 빈 목록이면 아래에서 찾는 것이 없다.
    컴포넌트 스캔 같은 어노테이션, 초기화 블록, 프로세스 실행을 찾는다. 도움 파일에는 Spring 어노테이션도 쓸 수 없다."""
    adds: list[str] = []
    for path, (code, _lits) in scans.items():
        adds += [m.group(1) for m in _ADDS.finditer(code)]
        adds += [name for name, rx in _ADDS_CALLS if rx.search(code)]
        if _initializer(code):
            adds.append("instance-initializer")
        if path != main_path:
            adds += _spring_annotations(code)
    return adds


def _spring_annotations(code: str) -> list[str]:
    """도움 파일의 Spring 어노테이션 이름을 반환한다. 임포트나 전체 이름으로 Spring 것인지 정한다."""
    imports = {m.group(2).rsplit(".", 1)[-1]: m.group(2) for m in
               re.finditer(r"(?m)^\s*import\s+(static\s+)?([\w$.]+)\s*;", code)}
    wild = bool(re.search(r"(?m)^\s*import\s+org\.springframework[\w$.]*\.\*\s*;", code))
    out: list[str] = []
    for m in _ANN_ANY.finditer(code):
        full = re.sub(r"\s+", "", m.group(1))
        if full == "interface":
            continue
        simple = full.rsplit(".", 1)[-1]
        if full.startswith("org.springframework.") or imports.get(simple, "").startswith("org.springframework.") \
                or (wild and "." not in full and simple not in imports and simple not in _JAVA_LANG_ANNOTATIONS):
            out.append(simple)
    return out


def _factory_calls(scans: dict[str, tuple[str, list[tuple[int, int, str]]]], moved: list[Element]) -> Finding | None:
    """FactoryBean이 만든 객체 대신 FactoryBean 자체를 가져다 쓰는 코드를 찾는다. XML의 ``ref``는 만든 객체를 뜻한다.
    ``&이름``, ``FACTORY_BEAN_PREFIX``, ``getObject()`` 없이 FactoryBean의 ``@Bean`` 메서드를 호출하는 코드가 대상이다.
    그런 코드가 없으면 None이다."""
    names: list[str] = [v[1:] for _c, ls in scans.values() for _s, _e, v in ls if v.startswith("&")]
    factory_simple = {e.cls.rsplit(".", 1)[-1].rsplit("$", 1)[-1] for e in moved if e.factory and e.cls}
    for code, lits in scans.values():
        if re.search(r"\bFACTORY_BEAN_PREFIX\b", code):
            names.append("FACTORY_BEAN_PREFIX")
        for rtype, name, at, _bn, _depth, _destroy in bean_decls(code, lits):
            base = rtype.split("<", 1)[0].rsplit(".", 1)[-1]
            if base not in _FACTORY_TYPES and base not in factory_simple:
                continue
            for c in re.finditer(r"(?<![\w$.])(?:this\s*\.\s*)?" + re.escape(name) + r"\s*\(", code):
                if c.start() <= at < c.end():
                    continue
                close = _close_paren(code, c.end() - 1)
                if close < 0:
                    continue
                if re.match(r"\s*\.\s*getObject\s*\(", code[close + 1:close + 65]):
                    continue
                names.append(name)
                break
    if not names:
        return None
    return _finding("factory-call", names)


# ---- 다음 요청의 문장 ---------------------------------------------------------------------------------------------

_SUB_TEXT = {
    "empty": "The answer was empty.",
    "too-large": "The answer was too large.",
    "nul": "The answer held a NUL character.",
    "unclosed-fence": "A code fence was not closed: close every ```java block with ``` on a line of its own.",
    "no-path": "A ```java block had no path: write the file's path alone on the line just before the block.",
    "file-twice": "The same file was answered twice: answer each file once.",
    "too-many-files": "More than two Java files: write the given class and at most one helper file.",
    "file-too-large": "A Java file was larger than 256 KiB.",
    "no-java-block": "The answer held no ```java block and no <keep-xml> tag.",
    "keep-tag": 'A <keep-xml> tag was malformed: write <keep-xml bean="NAME">reason</keep-xml>.',
    "path-outside-folder": "A file path was outside the given folder: write the given path, and a helper file only "
                           "in the same folder.",
    "not-one-type": "Each Java file must declare exactly one top-level type, named like the file.",
    "wrong-package": "A Java file did not declare the given package.",
    "no-configuration": "The given class must be declared with the given name and annotated @Configuration.",
    "main-file-missing": "The given class at the given path was missing: elements you do not keep must be in it.",
    "path-taken": "A helper file path names a file that already exists: choose another name.",
    "unicode-escape": "The answer used a \\uXXXX escape: write no \\uXXXX escapes anywhere (not in strings, not in "
                      "comments); write the characters themselves.",
    "nested-bean": "A @Bean method was inside a nested type: every @Bean method must be a direct member of the given "
                   "class.",
    "no-answer": "The answer could not be read.",
}


def problems_text(findings: Sequence[Finding]) -> tuple[str, ...]:
    """검사 결과를 다음 요청에 넣을 문장으로 바꿔 반환한다. 이름만 쓰고 값은 쓰지 않는다."""
    out: list[str] = []
    for f in findings or ():
        names = ", ".join(f'"{n}"' for n in f.names[:40] if safe_name(n))
        more = f" (and {f.count} more)" if f.count and f.code != "placeholder-lost" else ""
        if f.code == "format":
            out.append(_SUB_TEXT.get(f.names[0] if f.names else "no-answer", _SUB_TEXT["no-answer"]))
        elif f.code == "unknown-keep":
            out.append(f"These <keep-xml> names are not offered elements: {names}{more}. Name an offered element by "
                       "its id or first name, an <alias> by its alias.")
        elif f.code == "bean-missing":
            out.append(f"These bean names of elements you did not keep are not on the right @Bean method: "
                       f"{names}{more}. Every name, other name and alias of a bean goes on the ONE @Bean method of "
                       "that bean (an alias never gets its own method), written as string literals; or keep the "
                       "element with <keep-xml>.")
        elif f.code == "bean-extra":
            out.append(f"Your @Bean methods define names that are not moving from the XML: {names}{more}. Define "
                       "exactly the beans you move, by their XML names, and nothing else.")
        elif f.code == "path-taken":
            out.append(f"These file paths are already written by the answer for another XML file: {names}{more}. "
                       "Give your helper file another name.")
        elif f.code == "class-missing":
            out.append(f"The class of these elements does not appear in your Java code: {names}{more}. Create the "
                       "bean of the class the XML names, or keep the element with <keep-xml>.")
        elif f.code == "placeholder-lost":
            out.append(f"{f.count} placeholder(s) (${{...}} or #{{...}}) of these elements are not in a string "
                       f"literal of your Java code exactly as written in the XML: {names}. Write each one verbatim.")
        elif f.code == "attribute-lost":
            out.append(f"These bean attributes are not carried by your Java code: {names}{more} (element:attribute). "
                       "Keep the scope, lazy-init, primary, depends-on, init-method and destroy-method of each bean.")
        elif f.code == "destroy-lost":
            out.append(f"These beans implement AutoCloseable or Closeable and their XML names no destroy-method, so "
                       f"Spring closes them: {names}{more}. Remove destroyMethod = \"\" from their @Bean (the "
                       "default closes them the same way).")
        elif f.code == "adds-behaviour":
            out.append(f"Your Java code adds behaviour the XML does not have: {names}. Remove it (no such "
                       "annotations, no initializer blocks or process calls, no Spring annotation on a helper "
                       "file).")
        elif f.code == "mask-token":
            out.append("Your Java code holds the mask token. A masked value must not be written: keep that element "
                       "in the XML with <keep-xml>.")
        elif f.code == "factory-call":
            out.append(f"Your Java code obtains a FactoryBean itself where the XML means the object it makes: "
                       f"{names}{more}. Refer to such a bean by name as the XML does (never call its @Bean method "
                       "and never use a name starting with &), or keep the element with <keep-xml>.")
    return tuple(out)
