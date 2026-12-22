"""프로필 안의 ``<modules>`` 요소를 실행하는 동안 주석으로 치워 두고 끝에 그대로 되돌리는 글 함수 모듈.
pom의 나머지 글자는 바꾸지 않는다.

docs/INTERFACES.md "v2.1z-em". `set_aside(text)` replaces every `<modules>` element that is a direct child of a
`<profile>` under the project's `<profiles>` by one XML comment holding it (`MARK`, or `MARK_B64` with the
element's bytes in base64 when its text holds `--` or ends with `-`); `put_back(text)` turns those comments back
into the elements. `put_back(set_aside(t)[0])[0] == t` for every text `set_aside` accepts; a text that already
holds a marker comment is refused (`SetAsideError`), so a put-back never touches what sbmig did not set aside in
this run. The tokenizer knows comments, CDATA, processing instructions, declarations and tags; it never
re-serialises the file. `insert_into_profile` puts a recorded element back into a profile that lost its comment;
`replace_markers` turns the marker comments into one fixed note (`MOVED_NOTE`) when the generated root stays and
lists those modules from now on.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass

MARK = "sbmig:profile-modules"
MARK_B64 = "sbmig:profile-modules:b64"


class SetAsideError(ValueError):
    """글에서 프로필의 ``<modules>`` 요소를 안전하게 찾거나 바꿀 수 없을 때 던진다."""


@dataclass
class _Tok:
    kind: str          # comment, cdata, pi, decl, start, end, empty, text
    start: int
    end: int
    name: str = ""


def _local(name: str) -> str:
    return name.rsplit(":", 1)[-1]


def _tokens(text: str) -> list[_Tok]:
    """XML 글을 주석, CDATA, 처리 지시, 선언, 태그, 글자 조각으로 나눈다. 모양이 깨졌으면 SetAsideError를 던진다."""
    out: list[_Tok] = []
    i, n = 0, len(text)
    while i < n:
        lt = text.find("<", i)
        if lt < 0:
            out.append(_Tok("text", i, n))
            break
        if lt > i:
            out.append(_Tok("text", i, lt))
        if text.startswith("<!--", lt):
            end = text.find("-->", lt + 4)
            if end < 0:
                raise SetAsideError("unclosed comment")
            out.append(_Tok("comment", lt, end + 3))
            i = end + 3
        elif text.startswith("<![CDATA[", lt):
            end = text.find("]]>", lt + 9)
            if end < 0:
                raise SetAsideError("unclosed CDATA")
            out.append(_Tok("cdata", lt, end + 3))
            i = end + 3
        elif text.startswith("<?", lt):
            end = text.find("?>", lt + 2)
            if end < 0:
                raise SetAsideError("unclosed processing instruction")
            out.append(_Tok("pi", lt, end + 2))
            i = end + 2
        elif text.startswith("<!", lt):
            depth, j = 0, lt + 2              # DOCTYPE의 내부 선언 [...] 안의 '>'는 건너뛴다
            while j < n:
                c = text[j]
                if c == "[":
                    depth += 1
                elif c == "]":
                    depth -= 1
                elif c == ">" and depth <= 0:
                    break
                j += 1
            if j >= n:
                raise SetAsideError("unclosed declaration")
            out.append(_Tok("decl", lt, j + 1))
            i = j + 1
        else:
            j, quote = lt + 1, ""
            while j < n:                       # 따옴표 안의 '>'는 태그의 끝이 아니다
                c = text[j]
                if quote:
                    if c == quote:
                        quote = ""
                elif c in "\"'":
                    quote = c
                elif c == ">":
                    break
                j += 1
            if j >= n:
                raise SetAsideError("unclosed tag")
            body = text[lt + 1:j]
            if body.startswith("/"):
                out.append(_Tok("end", lt, j + 1, body[1:].strip()))
            else:
                name = body.split(None, 1)[0].rstrip("/") if body.strip() else ""
                if not name:
                    raise SetAsideError("empty tag")
                out.append(_Tok("empty" if body.rstrip().endswith("/") else "start", lt, j + 1, name))
            i = j + 1
    return out


@dataclass
class _Found:
    start: int
    end: int
    pid: str
    has_module: bool = False


_PROFILES = ("project", "profiles")
_PROFILE = ("project", "profiles", "profile")
_MODULES = ("project", "profiles", "profile", "modules")


def _profile_elements(text: str) -> tuple[list[_Found], list[tuple[str, int, bool]]]:
    """프로젝트의 ``<profiles>/<profile>/<modules>`` 가운데 ``<module>`` 자식이 있는 요소의 위치와, 프로필마다
    (id, ``</profile>`` 위치, ``<modules>`` 유무)를 반환한다. 글을 한 번만 훑는다.
    ``<module>``이 없는 ``<modules>``(빈 것, 주석만 있는 것)는 치우지 않지만 프로필에 ``<modules>``가 있는 것으로 센다.
    태그 짝이 맞지 않으면 SetAsideError를 던진다."""
    stack: list[str] = []
    path: list[str] = []                               # stack의 로컬 이름. 토큰마다 다시 만들지 않는다
    found: list[_Found] = []
    profiles: list[tuple[str, int, bool]] = []
    cur: list[dict] = []                               # 열린 프로필마다 {id, has, found}
    open_modules: _Found | None = None
    id_start = -1
    for t in _tokens(text):
        if t.kind == "start":
            local = _local(t.name)
            where = tuple(path)
            if where == _PROFILES and local == "profile":
                cur.append({"id": "", "has": False, "found": []})
            elif where == _PROFILE and local == "modules":
                open_modules = _Found(t.start, -1, "")
            elif where == _PROFILE and local == "id":
                id_start = t.end
            elif where == _MODULES and local == "module" and open_modules is not None:
                open_modules.has_module = True
            stack.append(t.name)
            path.append(local)
        elif t.kind == "empty":
            local = _local(t.name)
            where = tuple(path)
            if where == _PROFILES and local == "profile":
                profiles.append(("", -1, False))
            elif where == _PROFILE and local == "modules" and cur:
                cur[-1]["has"] = True                  # 빈 <modules/>도 <modules>다. 치우지 않지만 둘째를 넣지도 않는다
            elif where == _MODULES and local == "module" and open_modules is not None:
                open_modules.has_module = True
        elif t.kind == "end":
            if not stack or _local(stack[-1]) != _local(t.name):
                raise SetAsideError(f"unbalanced </{t.name}>")
            stack.pop()
            local = path.pop()
            where = tuple(path)
            if where == _PROFILE and local == "modules" and open_modules is not None:
                open_modules.end = t.end
                if cur:
                    cur[-1]["has"] = True
                    if open_modules.has_module:
                        cur[-1]["found"].append(open_modules)
                open_modules = None
            elif where == _PROFILE and local == "id" and id_start >= 0 and cur:
                cur[-1]["id"] = text[id_start:t.start].strip()
                id_start = -1
            elif where == _PROFILES and local == "profile" and cur:
                prof = cur.pop()
                for f in prof["found"]:
                    f.pid = prof["id"]
                found.extend(prof["found"])
                profiles.append((prof["id"], t.start, prof["has"]))
    if stack:
        raise SetAsideError(f"unclosed <{stack[-1]}>")
    found.sort(key=lambda f: f.start)
    return found, profiles


def _is_modules_element(elem: str) -> bool:
    """글이 ``<modules>`` 요소 하나(앞뒤 글자 없이)이면 True를 반환한다. 읽을 수 없으면 False다."""
    try:
        toks = _tokens(elem)
    except SetAsideError:
        return False
    if not toks or toks[0].kind != "start" or _local(toks[0].name) != "modules":
        return False
    depth = 0
    for i, t in enumerate(toks):
        if t.kind == "start":
            depth += 1
        elif t.kind == "end":
            depth -= 1
            if depth == 0:
                return i == len(toks) - 1 and _local(t.name) == "modules"
        if depth <= 0 and t.kind != "end":
            return False
    return False


def holds_marker(text: str) -> bool:
    """pom 글에 sbmig가 프로필의 ``<modules>``를 치워 둔 주석이 있으면 True를 반환한다.
    이런 pom은 올린 그대로의 내용을 보려면 먼저 되돌려야 한다."""
    return f"<!--{MARK}" in text


def set_aside(text: str, encoding: str = "utf-8") -> tuple[str, list[tuple[str, str]]]:
    """프로필의 ``<modules>`` 요소를 모두 주석으로 바꾼 글과 (프로필 id, 요소 원문) 목록을 반환한다.
    ``encoding``은 base64 형식에 쓸 파일의 인코딩이다. 이미 표시가 있거나 모양이 깨졌으면 SetAsideError를 던진다."""
    if holds_marker(text):
        raise SetAsideError("the pom already holds a set-aside profile list")
    found, _profiles = _profile_elements(text)
    out: list[str] = []
    pos = 0
    rows: list[tuple[str, str]] = []
    for f in found:
        elem = text[f.start:f.end]
        if "--" in elem or elem.endswith("-"):
            data = base64.b64encode(elem.encode(encoding.replace("-sig", ""))).decode("ascii")
            comment = f"<!--{MARK_B64} {data}-->"
        else:
            comment = f"<!--{MARK} {elem}-->"
        out += [text[pos:f.start], comment]
        pos = f.end
        rows.append((f.pid, elem))
    out.append(text[pos:])
    return "".join(out), rows


def _marker_element(body: str, encoding: str) -> str | None:
    """sbmig가 쓴 주석 본문에서 요소 원문을 꺼낸다. sbmig가 쓴 모양이 아니면 None을 반환한다. 예외를 던지지 않는다."""
    try:
        if body.startswith(MARK_B64 + " "):
            raw = base64.b64decode(body[len(MARK_B64) + 1:].strip(), validate=True)
            elem = raw.decode(encoding.replace("-sig", ""))
        elif body.startswith(MARK + " "):
            elem = body[len(MARK) + 1:]
        else:
            return None
    except (ValueError, UnicodeError, LookupError):
        return None
    return elem if _is_modules_element(elem) else None


def put_back(text: str, encoding: str = "utf-8") -> tuple[str, int]:
    """sbmig가 치워 둔 주석을 원래 ``<modules>`` 요소로 되돌린 글과 되돌린 수를 반환한다. 예외를 던지지 않는다.
    본문이 sbmig가 쓴 모양이 아닌 표시 주석(깨진 base64, 파일 인코딩으로 읽히지 않는 바이트, ``<modules>`` 요소 하나가
    아닌 글)은 그대로 둔다. 그 pom은 끝의 검사가 남은 것으로 알린다."""
    try:
        toks = _tokens(text)
    except SetAsideError:
        return text, 0
    out: list[str] = []
    pos, count = 0, 0
    for t in toks:
        if t.kind != "comment":
            continue
        elem = _marker_element(text[t.start + 4:t.end - 3], encoding)
        if elem is None:
            continue
        out += [text[pos:t.start], elem]
        pos = t.end
        count += 1
    out.append(text[pos:])
    return "".join(out), count


def insert_missing(text: str, rows: list[tuple[str, str]]) -> tuple[str, list[str], list[str]]:
    """기록한 (프로필 id, 요소)마다 그 프로필에 ``<modules>``가 없으면 요소를 마지막 자식으로 넣는다. 글을 한 번만 훑는다.
    (새 글, 넣은 프로필 id, 프로필을 찾지 못한 id)를 반환한다. 이미 ``<modules>``가 있는 프로필은 그대로 둔다."""
    try:
        _found, profiles = _profile_elements(text)
    except SetAsideError:
        return text, [], [pid for pid, _e in rows]
    by_id: dict[str, tuple[int, bool]] = {}
    for p, end, has in profiles:
        if end >= 0 and p not in by_id:
            by_id[p] = (end, has)
    inserts: list[tuple[int, str]] = []
    done: list[str] = []
    missing: list[str] = []
    for pid, elem in rows:
        hit = by_id.get(pid)
        if hit is None:
            missing.append(pid)
        elif not hit[1]:
            inserts.append((hit[0], elem))
            by_id[pid] = (hit[0], True)
            done.append(pid)
    for pos, elem in sorted(inserts, key=lambda x: x[0], reverse=True):
        text = text[:pos] + elem + text[pos:]
    return text, done, missing


def profile_has_modules(text: str, pid: str) -> bool | None:
    """id가 ``pid``인 프로필에 ``<modules>`` 요소가 있으면 True, 없으면 False, 그런 프로필이 없거나 글을 읽을 수
    없으면 None을 반환한다."""
    try:
        _found, profiles = _profile_elements(text)
    except SetAsideError:
        return None
    for p, end, has in profiles:
        if p == pid and end >= 0:
            return has
    return None


MOVED_NOTE = "<!-- the root pom.xml lists the modules this profile listed (sbmig) -->"


def replace_markers(text: str, note: str = MOVED_NOTE, encoding: str = "utf-8") -> tuple[str, int]:
    """sbmig가 치워 둔 주석을 ``note`` 주석으로 바꾼 글과 바꾼 수를 반환한다. 요소는 되돌리지 않는다.
    생성한 루트 pom이 남아 그 모듈을 나열할 때 쓴다. ``note``에는 표시 글자가 없다."""
    try:
        toks = _tokens(text)
    except SetAsideError:
        return text, 0
    out: list[str] = []
    pos, count = 0, 0
    for t in toks:
        if t.kind != "comment":
            continue
        if _marker_element(text[t.start + 4:t.end - 3], encoding) is None:
            continue
        out += [text[pos:t.start], note]
        pos = t.end
        count += 1
    out.append(text[pos:])
    return "".join(out), count


def insert_into_profile(text: str, pid: str, element: str) -> str | None:
    """id가 ``pid``인 프로필에 ``<modules>``가 없으면 기록한 요소를 그 프로필의 마지막 자식으로 넣은 글을 반환한다.
    그런 프로필이 없거나 이미 ``<modules>``가 있으면 None을 반환한다."""
    new, done, _missing = insert_missing(text, [(pid, element)])
    return new if done else None


def round_trips(text: str, encoding: str = "utf-8") -> bool:
    """치우고 되돌린 글이 원래 글과 같으면 True를 반환한다. 치울 수 없으면 False다."""
    try:
        new, _rows = set_aside(text, encoding)
        return put_back(new, encoding)[0] == text
    except (SetAsideError, ValueError, UnicodeError):
        return False
