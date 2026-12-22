"""LLM이 ``<edits>`` JSON으로 보낸 편집 목록을 적용하는 모듈.
수정 스크립트와 같은 도우미 API, 같은 제한으로 적용한다.

The company gateway has no tool calling, so the LLM sends its changes as data (``Edit``) and sbmig applies
them.

Spec: docs/v2/PLAN-v2.1.md §3.6. Ops: replace / write / create / delete / move / pom.
`edits_script(edits)` embeds every text as a literal (`repr`); `apply_edits` runs it through
`ScriptRunner.run` (static check, separate `python -I` process, path guard, encoding / line-end keeping)
and returns the same `ScriptRunResult`.

Failure rules (the loop rolls back and asks again):
- invalid edits (unknown op, a path outside the project, a missing field, a pom call the editor does not have)
  are refused before anything runs: status `rejected`, `problems` = one line per finding;
- a `replace` whose `old` text is not in the file fails the run: `error` = "edit 2: text not found in
  a/B.java" (an `old` that is gone while its `new` text is already there counts as applied); create over a
  different existing file, move of a missing source / onto an existing target and a missing pom fail the same
  way;
- the run is NOT atomic: edits before the failing one are already on disk (`changed_files` lists them). The
  caller restores the tree (git) on any status other than `ok`.

Pom edits name the editor calls of `p.pom(path)` (`POM_CALLS`, a whitelist):
`{"op": "pom", "path": "pom.xml", "add_dependency": {"group_id": "g", "artifact_id": "a", "version": null}}`;
argument names may be the Maven spelling (`groupId`), the snake spelling (`group_id`) or the editor's (`g`); a
`"g:a[:v]"` string or a positional list works too; several calls of one name go in a list of objects.
"""
from __future__ import annotations

import logging
import posixpath
import re
import textwrap
from collections.abc import Iterable, Sequence
from typing import Any, Optional

from sbmig.core.models import Edit, ScriptRunResult

from .api import MVN_WRITE_REFUSAL, under_mvn

log = logging.getLogger("sbmig.script.edits")

EDIT_OPS: tuple[str, ...] = ("replace", "write", "create", "delete", "move", "pom")

# 편집에서 쓸 수 있는 p.pom(path) 메서드와 그 인자(이름, 필수인지). 여기 없는 이름은 거부한다
# 읽기 전용 호출과 save()는 편집이 아니므로 넣지 않는다
POM_CALLS: dict[str, tuple[tuple[str, bool], ...]] = {
    "add_dependency": (("g", True), ("a", True), ("version", False), ("scope", False), ("type", False),
                       ("classifier", False)),
    "add_managed_dependency": (("g", True), ("a", True), ("version", False), ("scope", False), ("type", False),
                               ("classifier", False)),
    "remove_dependency": (("g", True), ("a", True)),
    "remove_managed_dependency": (("g", True), ("a", True)),
    "set_dependency_version": (("g", True), ("a", True), ("version", False)),
    "add_exclusion": (("g", True), ("a", True), ("ex_g", True), ("ex_a", True)),
    "set_property": (("key", True), ("value", True)),
    "remove_property": (("key", True),),
    "set_plugin_version": (("g", True), ("a", True), ("version", True)),
}
# 프롬프트에서 가르치는 인자 이름(`group_id` 등)을 편집기 인자 이름으로 바꾸는 표
_ARG_ALIASES: dict[str, str] = {
    "g": "g", "groupid": "g", "group": "g",
    "a": "a", "artifactid": "a", "artifact": "a",
    "version": "version", "v": "version",
    "scope": "scope", "type": "type", "classifier": "classifier",
    "exg": "ex_g", "exgroupid": "ex_g", "exclusiongroupid": "ex_g", "excludegroupid": "ex_g",
    "exclusiongroup": "ex_g",
    "exa": "ex_a", "exartifactid": "ex_a", "exclusionartifactid": "ex_a", "excludeartifactid": "ex_a",
    "exclusionartifact": "ex_a",
    "key": "key", "name": "key", "property": "key", "prop": "key",
    "value": "value",
}
# 문제 메시지에서 LLM에 보여 줄 인자 이름
_ARG_SHOWN = {"g": "group_id", "a": "artifact_id", "ex_g": "exclusion_group_id", "ex_a": "exclusion_artifact_id",
              "key": "name"}
# pom 호출이 아닌 편집 객체 키. pom 편집에서 이 밖의 키는 모두 호출 이름으로 본다
_ITEM_KEYS = {"op", "action", "path", "file", "pom", "comment", "note", "why", "reason", "description", "explanation",
              "old", "new", "count", "content", "text", "to", "desc", "summary", "change", "where", "location"}
# 현업용 편집 설명(`Edit.desc`)은 이 키 중 텍스트가 있는 첫 값을 쓴다
_DESC_KEYS = ("desc", "description", "summary", "change", "explanation", "comment", "note", "why", "reason")
_WHERE_KEYS = ("where", "location")
DESC_CHARS = 500
_OLD_KEYS = ("old", "search", "old_text", "find")
_NEW_KEYS = ("new", "replace", "new_text", "replacement")
_CONTENT_KEYS = ("content", "text", "new_content")
_TO_KEYS = ("to", "dst", "dest", "destination", "new_path", "target")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_EDIT_FAILED_RE = re.compile(r"^EditFailed: (.*?)(?: \(line \d+\))?$")
MAX_PROBLEMS = 20


# ---------------------------------------------------------------------------
# 편집 검사
# ---------------------------------------------------------------------------
def _norm_path(raw: Any) -> tuple[str, str]:
    """편집 경로를 검사해 (프로젝트 기준 posix 경로, 문제)를 반환한다.
    절대 경로, 프로젝트 밖, ``.git/`` 아래, ``.mvn/`` 아래 경로이면 문제를 채워 실행 전에 거부한다.
    편집은 모두 쓰기라서 ``.mvn`` 검사는 도우미 API와 같은 ``under_mvn``으로 한다."""
    if not isinstance(raw, str):
        return "", f"path must be a string, got {type(raw).__name__}"
    s = raw.strip().strip("`'\"").strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    if not s:
        return "", "empty path"
    if any(ord(c) < 32 for c in s):
        return "", f"path {raw.strip()!r} contains a control character"
    if s.startswith(("/", "~")) or _DRIVE_RE.match(s):
        return "", f"absolute path {raw.strip()!r}: use a path relative to the project root"
    rel = posixpath.normpath(s)
    if rel == "." or rel == ".." or rel.startswith("../"):
        return "", f"path {raw.strip()!r} leaves the project folder"
    if any(part.lower() == ".git" for part in rel.split("/")):
        return "", f"path {raw.strip()!r} is under .git/"
    if under_mvn(rel):
        return "", f"path {raw.strip()!r} is under .mvn/: {MVN_WRITE_REFUSAL}"
    return rel, ""


def _arg_key(name: str) -> str:
    return re.sub(r"[^a-z]", "", str(name).lower())


def _scalar(v: Any) -> tuple[Optional[str], bool]:
    """값을 편집기가 받는 문자열로 바꾼다. 바꿀 수 없는 값이면 두 번째 값이 False다.
    None은 부모가 관리하거나 값이 없다는 뜻이라 그대로 둔다. bool은 "true" / "false"로 바꾼다."""
    if v is None:
        return None, True
    if isinstance(v, bool):
        return ("true" if v else "false"), True
    if isinstance(v, (str, int, float)):
        return str(v), True
    return None, False


def pom_call_args(call: str, spec: Any) -> tuple[list[dict[str, Optional[str]]], list[str]]:
    """LLM이 준 인자를 ``call``의 키워드 인자 목록으로 바꾼다. 찾은 문제 목록도 함께 반환한다.
    객체, 객체 목록(호출 여러 번), 위치 인자 목록, ``"g:a[:v]"`` 문자열을 모두 받는다.
    문제가 하나라도 있으면 kwargs 목록은 비어 있다."""
    params = POM_CALLS.get(call)
    if params is None:
        return [], [f"unknown pom call {call!r} (allowed: {', '.join(POM_CALLS)})"]
    names = [p for p, _ in params]
    if isinstance(spec, list) and spec and all(isinstance(x, dict) for x in spec):
        out: list[dict[str, Optional[str]]] = []
        problems: list[str] = []
        for item in spec:
            got, probs = pom_call_args(call, item)
            out += got
            problems += probs
        return out, problems
    raw: dict[str, Any] = {}
    if isinstance(spec, dict):
        excl = spec.get("exclusion")
        for k, v in spec.items():
            if k == "exclusion" and isinstance(excl, dict) and call == "add_exclusion":
                for ek, ev in excl.items():
                    canon = _ARG_ALIASES.get(_arg_key(ek))
                    raw[{"g": "ex_g", "a": "ex_a"}.get(canon or "", f"?{ek}")] = ev
                continue
            canon = _ARG_ALIASES.get(_arg_key(k))
            raw[canon if canon in names else f"?{k}"] = v
    elif isinstance(spec, str) and names[:2] == ["g", "a"]:
        parts = spec.strip().split(":")
        if len(parts) < 2 or len(parts) > len(names):
            return [], [f"{call}: {spec!r} is not 'groupId:artifactId[:version]'"]
        raw = dict(zip(names, parts))
    elif isinstance(spec, list):
        if len(spec) > len(names):
            return [], [f"{call}: {len(spec)} arguments, it takes at most {len(names)} ({', '.join(names)})"]
        raw = dict(zip(names, spec))
    elif isinstance(spec, str) and names == ["key"]:
        raw = {"key": spec}
    else:
        return [], [f"{call}: arguments must be an object like "
                    f"{{{', '.join(repr(_ARG_SHOWN.get(n, n)) + ': …' for n in names)}}}"]
    problems = []
    kwargs: dict[str, Optional[str]] = {}
    for k, v in raw.items():
        if k.startswith("?"):
            problems.append(f"{call}: unknown argument {k[1:]!r} (allowed: "
                            f"{', '.join(_ARG_SHOWN.get(n, n) for n in names)})")
            continue
        val, ok = _scalar(v)
        if not ok:
            problems.append(f"{call}: argument {_ARG_SHOWN.get(k, k)!r} must be a string or null")
            continue
        kwargs[k] = val
    if call == "set_dependency_version":
        kwargs.setdefault("version", None)                # 값이 없으면 부모가 관리하도록 <version>을 지운다
    for name, required in params:
        if not required:
            continue
        v = kwargs.get(name)
        # set_plugin_version의 g가 빈 문자열이면 org.apache.maven.plugins로 본다
        empty_ok = name == "value" or (call == "set_plugin_version" and name == "g")
        if name not in kwargs or v is None or (v == "" and not empty_ok):
            problems.append(f"{call}: {_ARG_SHOWN.get(name, name)!r} is missing")
    return ([kwargs] if not problems else []), problems


def pom_calls(spec: dict[str, Any]) -> tuple[list[tuple[str, dict[str, Optional[str]]]], list[str]]:
    """pom 편집의 ``pom`` dict를 순서대로 (호출 이름, kwargs) 목록으로 바꾼다.
    허용 목록(``POM_CALLS``)에 없는 호출 이름은 거부하고 ``save``는 무시한다.

    Shapes: `{"add_dependency": {…}, "set_property": {…}}` or `{"call": "add_dependency", "args": {…}}`."""
    if not isinstance(spec, dict):
        return [], ["pom: the editor calls must be an object"]
    items = list(spec.items())
    call_name = spec.get("call") or spec.get("method")
    if isinstance(call_name, str) and ("args" in spec or "arguments" in spec):
        items = [(call_name, spec.get("args", spec.get("arguments")))]
    out: list[tuple[str, dict[str, Optional[str]]]] = []
    problems: list[str] = []
    for call, args in items:
        name = str(call).strip()
        if name == "save":
            continue                                      # save는 적용할 때 자동으로 호출한다
        got, probs = pom_call_args(name, args)
        problems += probs
        out += [(name, kw) for kw in got]
    if not out and not problems:
        problems.append("pom: no editor call (e.g. \"add_dependency\": {\"group_id\": …, \"artifact_id\": …})")
    return out, problems


def edit_problems(edits: Sequence[Edit]) -> list[str]:
    """LLM이 준 편집을 실행하기 전에 형식을 검사한다. 적용할 수 없는 이유를 "edit 2: …" 형식으로 한 줄씩 반환한다.
    하나라도 있으면 편집을 전부 실행하지 않는다. 빈 목록이면 실행해도 된다."""
    problems: list[str] = []
    for n, e in enumerate(edits, 1):
        for p in _one_edit_problems(e):
            problems.append(f"edit {n}: {p}")
    if len(problems) > MAX_PROBLEMS:
        problems = problems[:MAX_PROBLEMS] + [f"… {len(problems) - MAX_PROBLEMS} more problem(s)"]
    return problems


def _one_edit_problems(e: Edit) -> list[str]:
    """편집 하나를 검사해 문제 목록을 반환한다. op, 경로, replace의 old, move의 목적지, pom 호출을 확인한다."""
    if e.op not in EDIT_OPS:                              # model_construct()로 만든 Edit는 아무 값이나 가질 수 있다
        return [f"unknown op {e.op!r} (allowed: {', '.join(EDIT_OPS)})"]
    _, why = _norm_path(e.path)
    out = [why] if why else []
    if e.op == "replace":
        if not e.old:
            out.append("replace needs the exact current text in 'old'")
        elif e.old.replace("\r\n", "\n") == e.new.replace("\r\n", "\n"):
            out.append("replace with 'old' equal to 'new' changes nothing")
    elif e.op == "move":
        if not e.to:
            out.append("move needs the destination in 'to'")
        else:
            _, why = _norm_path(e.to)
            if why:
                out.append(f"to: {why}")
    elif e.op == "pom":
        if posixpath.basename(e.path.replace("\\", "/").strip()) != "pom.xml":
            out.append(f"pom edits take a pom.xml path, got {e.path!r}")
        out += pom_calls(e.pom)[1]
    return out


def _first(item: dict[str, Any], keys: Iterable[str]) -> tuple[bool, Any]:
    for k in keys:
        if k in item:
            return True, item[k]
    return False, None


def _one_line(v: Any, limit: int = DESC_CHARS) -> str:
    text = " ".join(str(v).split()) if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def edit_desc(item: dict[str, Any]) -> str:
    """편집 객체에서 LLM이 쓴 한 줄 설명을 만든다. 따로 준 ``where``가 설명에 없으면 앞에 붙인다.
    이 설명은 현업이 읽는 수정 기록에 들어간다. 설명 키는 ``desc`` 말고 ``description``, ``summary`` 등도 받는다."""
    desc = next((t for t in (_one_line(item.get(k)) for k in _DESC_KEYS) if t), "")
    where = next((t for t in (_one_line(item.get(k), 200) for k in _WHERE_KEYS) if t), "")
    if where and where not in desc:
        desc = f"{where}: {desc}" if desc else where
    return desc[:DESC_CHARS]


def edit_from_item(item: Any) -> tuple[Optional[Edit], list[str]]:
    """LLM JSON의 편집 객체 하나를 (``Edit``, 문제 목록)으로 바꾼다.
    키 이름은 조금 달라도 받아 주고, pom 편집의 나머지 키는 편집기 호출로 해석한다.

    Accepted spellings: `file` for `path`, `search` / `replace` for `old` / `new`, `dst` for `to`, …"""
    if not isinstance(item, dict):
        return None, [f"an edit must be an object, got {type(item).__name__}"]
    op = str(item.get("op") or item.get("action") or "").strip().lower()
    if not op:
        return None, ["no 'op' (one of: " + ", ".join(EDIT_OPS) + ")"]
    if op not in EDIT_OPS:
        return None, [f"unknown op {op!r} (allowed: {', '.join(EDIT_OPS)})"]
    has_path, path = _first(item, ("path", "file"))
    if not has_path:
        return None, [f"{op}: no 'path'"]
    rel, why = _norm_path(path)
    if why:
        return None, [why]
    data: dict[str, Any] = {"op": op, "path": rel, "desc": edit_desc(item)}
    problems: list[str] = []
    if op == "replace":
        has_old, old = _first(item, _OLD_KEYS)
        has_new, new = _first(item, _NEW_KEYS)
        if not has_old or not isinstance(old, str) or not old:
            problems.append("replace needs the exact current text in 'old'")
        if not has_new or not isinstance(new, str):
            problems.append("replace needs the replacement text in 'new' (\"\" removes the text)")
        count = item.get("count", -1)
        if count is None:
            count = -1
        if isinstance(count, bool) or not isinstance(count, int):
            try:
                count = int(str(count))
            except ValueError:
                problems.append(f"replace: count must be a number, got {count!r}")
                count = -1
        data.update(old=old if isinstance(old, str) else "", new=new if isinstance(new, str) else "",
                    count=count if count != 0 else -1)
    elif op in ("write", "create"):
        has_content, content = _first(item, _CONTENT_KEYS)
        if not has_content and op == "write":
            problems.append("write needs the complete new text in 'content'")
        if has_content and not isinstance(content, str):
            problems.append(f"{op}: 'content' must be a string")
        data["content"] = content if isinstance(content, str) else ""
    elif op == "move":
        has_to, to = _first(item, _TO_KEYS)
        if not has_to:
            problems.append("move needs the destination in 'to'")
        else:
            to_rel, why = _norm_path(to)
            if why:
                problems.append(f"to: {why}")
            data["to"] = to_rel
    elif op == "pom":
        spec: dict[str, Any] = dict(item["pom"]) if isinstance(item.get("pom"), dict) else {}
        for k, v in item.items():
            if k not in _ITEM_KEYS:
                spec[k] = v
        data["pom"] = spec
    if problems:
        return None, problems
    try:
        e = Edit(**data)
    except Exception as exc:  # pydantic ValidationError
        return None, [f"invalid edit: {exc}"]
    more = _one_edit_problems(e)
    return (None, more) if more else (e, [])


def edits_from_json(obj: Any) -> tuple[list[Edit], list[str]]:
    """파싱한 ``<edits>`` JSON을 ([Edit …], 문제 목록)으로 바꾼다.
    편집은 모두 적용하거나 하나도 적용하지 않는다. 그래서 문제가 하나라도 있으면 목록 전체를 거부한다.
    목록 말고 ``{"edits": [...]}``나 편집 객체 하나도 받는다."""
    if isinstance(obj, dict):
        obj = obj["edits"] if isinstance(obj.get("edits"), list) else [obj]
    if obj is None:
        return [], []
    if not isinstance(obj, list):
        return [], [f"<edits> must be a JSON list of edit objects, got {type(obj).__name__}"]
    edits: list[Edit] = []
    problems: list[str] = []
    for n, item in enumerate(obj, 1):
        e, probs = edit_from_item(item)
        problems += [f"edit {n}: {p}" for p in probs]
        if e is not None:
            edits.append(e)
    if len(problems) > MAX_PROBLEMS:
        problems = problems[:MAX_PROBLEMS] + [f"… {len(problems) - MAX_PROBLEMS} more problem(s)"]
    return (edits if not problems else []), problems


# ---------------------------------------------------------------------------
# 편집으로 스크립트 만들기
# ---------------------------------------------------------------------------
# 만든 스크립트의 앞부분. 편집은 fix(p) 안에서 순서대로 실행된다. 실패하면 EditFailed로 "edit N: …"을 던진다
_PREAMBLE = '''\
# sbmig v2.1: the LLM's <edits> applied directly (generated by sbmig.script.edits — {n} edit(s))


class EditFailed(Exception):
    pass


def fail(n, msg):
    raise EditFailed(f"edit {{n}}: {{msg}}")


def fix(p):
'''

_GUARD = '''\
    except EditFailed:
        raise
    except Exception as exc:
        fail({n}, {what} + f": {{exc}}")
'''


def _lit(s: str) -> str:
    """LLM이 준 텍스트가 코드로 해석되지 않도록 ``repr`` 리터럴로 바꾼다."""
    return repr(s.replace("\r\n", "\n"))


def _edit_body(n: int, e: Edit) -> list[str]:
    """편집 하나를 실행하는 코드 줄(``try:`` 블록 안)을 만든다.
    이미 적용된 상태이면 실패 대신 로그만 남긴다. 그래서 같은 편집을 다시 실행해도 안전하다."""
    path = _norm_path(e.path)[0]
    L = [f"        path = {_lit(path)}"]
    if e.op == "replace":
        count = e.count if e.count and e.count > 0 else -1
        L += ["        if not p.exists(path):",
              f'            fail({n}, f"file not found: {{path}}")',
              f"        old = {_lit(e.old)}",
              f"        new = {_lit(e.new)}",
              f"        k = p.replace(path, old, new, {count})",
              "        if k:",
              f'            p.log(f"edit {n}: {{path}}: replaced {{k}} occurrence(s)")',
              "        elif new and new in p.read(path):",
              f'            p.log(f"edit {n}: {{path}}: already applied (new text present)")',
              "        else:",
              f'            fail({n}, f"text not found in {{path}}")']
    elif e.op == "write":
        L += [f"        content = {_lit(e.content)}",
              "        if p.write(path, content):",
              f'            p.log(f"edit {n}: {{path}}: written ({{len(content)}} chars)")',
              "        else:",
              f'            p.log(f"edit {n}: {{path}}: unchanged")']
    elif e.op == "create":
        L += [f"        content = {_lit(e.content)}",
              "        if p.exists(path):",
              "            if p.read(path) != content:",
              f'                fail({n}, f"{{path}} already exists (use op write to replace it)")',
              f'            p.log(f"edit {n}: {{path}}: already there")',
              "        else:",
              "            p.create(path, content)",
              f'            p.log(f"edit {n}: {{path}}: created ({{len(content)}} chars)")']
    elif e.op == "delete":
        L += ["        if p.exists(path):",
              "            p.delete(path)",
              f'            p.log(f"edit {n}: {{path}}: deleted")',
              "        else:",
              f'            p.log(f"edit {n}: {{path}}: already gone")']
    elif e.op == "move":
        L += [f"        to = {_lit(_norm_path(e.to)[0])}",
              "        if p.exists(path):",
              "            if p.exists(to):",
              f'                fail({n}, f"cannot move {{path}}: {{to}} already exists")',
              "            p.move(path, to)",
              f'            p.log(f"edit {n}: {{path}} -> {{to}}")',
              "        elif p.exists(to):",
              f'            p.log(f"edit {n}: {{path}}: already moved to {{to}}")',
              "        else:",
              f'            fail({n}, f"nothing to move at {{path}}")']
    elif e.op == "pom":
        calls, _ = pom_calls(e.pom)
        L += ["        if not p.exists(path):",
              f'            fail({n}, f"pom not found: {{path}}")',
              "        pom = p.pom(path)",
              "        done = []"]
        for call, kwargs in calls:
            args = ", ".join(f"{k}={_lit(v) if v is not None else 'None'}" for k, v in kwargs.items())
            label = call + " " + ":".join(str(kwargs[k]) for k in ("g", "a", "key") if kwargs.get(k) is not None)
            if kwargs.get("value") is not None:
                label += "=" + str(kwargs["value"])
            elif kwargs.get("version") is not None and call != "remove_dependency":
                label += ":" + str(kwargs["version"])
            L += [f"        if pom.{call}({args}):",
                  f"            done.append({_lit(label.strip())})"]
        L += ["        if done:",
              "            pom.save()",
              f'            p.log(f"edit {n}: {{path}}: " + ", ".join(done))',
              "        else:",
              f'            p.log(f"edit {n}: {{path}}: nothing to change (already as asked)")']
    return L


def desc_comment(desc: str, indent: str = "    ", width: int = 116) -> list[str]:
    """편집 설명을 스크립트의 주석 줄로 만든다.
    공백과 줄바꿈은 한 칸으로 바꾼다. 설명이 주석 밖으로 나가 코드가 되지 않게 하기 위해서다.
    줄은 ``width``에서 나눈다."""
    text = _one_line(desc or "")
    if not text:
        return []
    return [f"{indent}# {ln}" for ln in textwrap.wrap(text, width=max(40, width - len(indent) - 2),
                                                      break_long_words=False, break_on_hyphens=False) or [text]]


def edits_script(edits: Sequence[Edit]) -> str:
    """``edits``를 도우미 API로 순서대로 적용하는 ``def fix(p)`` 코드를 만든다.
    편집이 잘못됐으면 ``edit_problems``의 문제를 담은 ValueError를 던진다.
    편집마다 ``desc``를 블록 위 주석으로 넣는다. 그래서 저장된 스크립트를 수정 기록처럼 읽을 수 있다.

    The code passes `check_script`; the loop may keep it with the try for traceability."""
    edits = list(edits)
    problems = edit_problems(edits)
    if problems:
        raise ValueError("; ".join(problems[:5]))
    lines = [_PREAMBLE.format(n=len(edits)).rstrip("\n")]
    if not edits:
        lines.append('    p.log("no edits")')
    for n, e in enumerate(edits, 1):
        what = f"{e.op} {_norm_path(e.path)[0]}"
        lines.append(f"    # edit {n}: {what}")
        lines += desc_comment(e.desc)
        lines.append("    try:")
        lines += _edit_body(n, e)
        lines.append(_GUARD.format(n=n, what=_lit(what)).rstrip("\n"))
    return "\n".join(lines) + "\n"


def edit_error(error: str) -> str:
    """실패한 편집 실행의 오류에서 예외 이름과 traceback을 빼고 첫 줄만 반환한다.
    시간 초과 같은 다른 오류는 그대로 반환한다.

    "EditFailed: edit 2: text not found in pom.xml (line 23)\\nscript traceback: …" becomes
    "edit 2: text not found in pom.xml"."""
    first = (error or "").strip().splitlines()[0] if (error or "").strip() else ""
    m = _EDIT_FAILED_RE.match(first)
    return m.group(1) if m else (error or "")


def summarize_edits(edits: Sequence[Edit]) -> str:
    """로그와 기록에 쓸 편집별 요약을 만든다. 설명이 있으면 뒤에 붙인다.
    예: "replace pom.xml", "pom a/pom.xml add_dependency — 설명"."""
    out = []
    for e in edits:
        if e.op == "pom":
            calls = [c for c, _ in pom_calls(e.pom)[0]]
            part = f"pom {e.path} " + ", ".join(calls)
        elif e.op == "move":
            part = f"move {e.path} -> {e.to}"
        else:
            part = f"{e.op} {e.path}"
        desc = _one_line(getattr(e, "desc", "") or "", 200)
        out.append(f"{part} — {desc}" if desc else part)
    return "; ".join(out)


def apply_edits(ws: Any, edits: Sequence[Edit], *, cfg: Any, errors: Iterable[Any] = (), runner: Any = None,
                timeout_s: Optional[int] = None) -> ScriptRunResult:
    """LLM의 편집을 작업 공간에 적용하고 ``ScriptRunResult``를 반환한다. 예외를 던지지 않는다.
    커밋하지 않고, 중간에 실패하면 앞의 편집은 이미 적용돼 있다.
    결과가 ``ok``가 아니면 호출자가 프로젝트를 되돌린다.
    잘못된 편집은 실행하지 않고 ``rejected``를 반환한다.

    Default runner: `ScriptRunner(cfg)` without the `script.max_code_chars` cap (the code is sbmig's own, a
    `write` may carry a whole file). `error` of a failed edit is "edit N: …" (`edit_error`)."""
    edits = list(edits or ())
    try:
        problems = edit_problems(edits)
        if problems:
            more = f" (+{len(problems) - 1} more)" if len(problems) > 1 else ""
            log.info("edits refused before running: %s%s", problems[0], more)
            return ScriptRunResult(status="rejected", problems=problems, error=f"edits refused: {problems[0]}{more}")
        if not edits:
            return ScriptRunResult(status="ok", log=["no edits"])
        code = edits_script(edits)
        if runner is None:
            from .runner import ScriptRunner
            script_cfg = cfg.script.model_copy(update={"max_code_chars": 0})
            runner = ScriptRunner(cfg.model_copy(update={"script": script_cfg}))
            runner.label = "edits"
        res = runner.run(ws, code, errors=list(errors or ()), timeout_s=timeout_s)
    except Exception as exc:  # noqa: BLE001 - 내부 오류도 예외 대신 결과로 반환한다
        log.debug("apply_edits failed", exc_info=True)
        return ScriptRunResult(status="error", error=f"sbmig could not apply the edits: {type(exc).__name__}: {exc}")
    if res.status != "ok" and res.error:
        res = res.model_copy(update={"error": edit_error(res.error)})
    return res


__all__ = [
    "EDIT_OPS",
    "POM_CALLS",
    "apply_edits",
    "desc_comment",
    "edit_desc",
    "edit_error",
    "edit_from_item",
    "edit_problems",
    "edits_from_json",
    "edits_script",
    "pom_call_args",
    "pom_calls",
    "summarize_edits",
]
