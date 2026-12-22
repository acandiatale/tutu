"""프레임워크를 쓰던 클래스 하나를 다시 써 달라고 LLM에 묻고 답을 읽는 모듈.
답은 믿을 수 없는 텍스트로 보고 형식 규칙을 지킨 파일만 돌려준다. 프로젝트에는 아무것도 쓰지 않는다.

Contract: docs/INTERFACES.md "v2.1z-dp", part 4.
* `build_messages` -> system prompt (prompts/port_system_v1.md) + one user message whose first line is
  `port: <FQN>` / `adapt: <FQN>` (replay entries match it). `source`, `context`, `previous` go through
  `mask_file_text`; problems, signatures and members through `mask_text`. Mode `port` with a non-blank
  `members` gets the section `MEMBERS_HEADING` directly after the signatures (v2.1z-dw); `members == ""` leaves
  the user message byte for byte as before. Context is capped at 8 files / 48,000 chars.
* `parse_answer` is a line scanner, linear on any input, never raises. Rules of the answer format:
  - `<file path="…">` must START a line and `</file>` must stand ALONE on a line (whitespace around allowed);
    everything between is the file. A `</file>` inside Java text is therefore only a problem when it stands
    alone on a line; a line starting with `<file ` inside a body means a missing close tag (invalid).
  - `<assumptions>`, `<registration>`, `<blocked>` are read only OUTSIDE file bodies.
  - one surrounding code fence of a body is removed; CRLF is read as LF; a NUL anywhere is invalid.
  - the whole answer above `_MAX_ANSWER_CHARS` is invalid before any scan.
  The `reason` of an invalid answer is at most 300 characters, names paths (shortened, printable) and never
  holds file content: the step shows it to the LLM on the second ask.
* `ask` never raises: nothing sent (source not checkable for secrets, prompt not built, or the mask changes the
  class's own source: reason `REASON_MASKED`, in both modes) = `not-sent`, the client is not called; client exception or a response without text = `llm-error`; empty text or `NO_FIX_RESPONSE` (what the fake and replay
  clients answer when nothing matches) = `no-answer`. The client is used as given (budget wrapper, recorder).
* Logging: DEBUG only, sizes and statuses; never LLM or project text.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from sbmig.core.interfaces import ChatMessage
from sbmig.fix.prompt_mask import MASK_TOKEN, WITHHELD, mask_file_text, mask_text

log = logging.getLogger("sbmig.port")

ROLE = "port"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
PROMPT_VERSION = "v1"

MAX_HELPERS = 8
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 1024 * 1024
MAX_ASSUMPTIONS = 8
MAX_ASSUMPTION_CHARS = 300
MAX_REASON_CHARS = 300
MAX_CONTEXT_FILES = 8
MAX_CONTEXT_CHARS = 48_000
MAX_PROBLEMS = 40
MAX_PROBLEM_CHARS = 1000
MAX_PATH_CHARS = 400
# 파일 상한 합계보다 조금 큰 크기. 이보다 긴 답은 읽어 보지 않고 거절한다
_MAX_ANSWER_CHARS = MAX_TOTAL_BYTES + 64 * 1024

STATUSES = ("ported", "blocked", "invalid", "no-answer", "llm-error", "not-sent")
# 클래스 소스에 가린 값이 있어서 보내지 않았을 때의 사유 코드
REASON_MASKED = "masked-source"

_OPEN_RE = re.compile(r'<file\s+path\s*=\s*"([^"\n]{0,%d})"\s*>' % (MAX_PATH_CHARS + 1))
_FENCE_LINE_RE = re.compile(r"`{3,}[\w+.-]{0,32}")
_SEGMENT_RE = re.compile(r"[^\W\d][\w$]*|\$[\w$]*")
# 빈 정의 정보에서 온 타입 이름. 점과 `$`로 이은 Java 이름만 받는다
# 빈 정의 정보에서 온 빈 이름. 공백과 백틱이 없는 짧은 이름만 받는다
_BEAN_NAME_RE = re.compile(r"[\w.$#:/-]{1,200}")
_TYPE_NAME_RE = re.compile(r"(?:[^\W\d]|\$)[\w$]*(?:\.(?:[^\W\d]|\$)[\w$]*)*")
_LANG_NAME = {"ko": "Korean", "en": "English"}
# 프레임워크 멤버의 바이트코드 절 제목. 시스템 프롬프트 규칙 6이 앞부분을 그대로 인용한다
MEMBERS_TITLE = "What the framework members this class uses do"
MEMBERS_HEADING = f"## {MEMBERS_TITLE} (bytecode of the framework's class files, `javap -c`)"


@dataclass(frozen=True)
class PortFile:
    """LLM에 보내거나 LLM이 돌려준 파일 하나(경로와 내용)를 담는 클래스."""
    path: str
    text: str


@dataclass(frozen=True)
class PortRequest:
    """클래스 하나를 다시 써 달라는 요청에 들어가는 자료를 담는 클래스.
    `path`는 패키지 경로(`com/example/Foo.java`)이고, 두 번째 요청이면 `previous`와 `problems`가 채워진다.

    `signatures == ""` means not available (the prompt says so). `members` is `MemberFacts.text` of
    `sbmig.port.members` (bytecode of the framework members the class uses); `""` = no section. `beans` are `BeanFact` dicts (names and
    counts only). `target` = `{java, boot}`. `language` = the language of the assumption lines."""
    name: str
    path: str
    source: str
    mode: str = "port"
    framework: str = ""
    framework_types: Sequence[str] = ()
    signatures: str = ""
    members: str = ""
    beans: Sequence[Mapping[str, Any]] = ()
    mapping: str = ""
    context: Sequence[PortFile] = ()
    target: Mapping[str, Any] = field(default_factory=dict)
    language: str = "en"
    previous: Sequence[PortFile] = ()
    problems: Sequence[str] = ()


@dataclass(frozen=True)
class PortAnswer:
    """LLM 답을 읽은 결과를 담는 클래스.
    `files`는 경로에서 내용으로 가는 dict이고 클래스 파일이 맨 앞이다. `ported`가 아니면 비어 있다.

    status: ported | blocked | invalid | no-answer | llm-error | not-sent (nothing was sent to the LLM).
    `reason`: the blocked reason (LLM text, capped), or sbmig's short reason for the other non-ported statuses."""
    status: str
    files: Mapping[str, str] = field(default_factory=dict)
    assumptions: tuple[str, ...] = ()
    registration: str = ""
    reason: str = ""


# ---------------------------------------------------------------------------
# 프롬프트
# ---------------------------------------------------------------------------
@lru_cache(maxsize=2)
def _system_prompt(version: str = PROMPT_VERSION) -> str:
    """시스템 프롬프트 파일을 읽어 반환한다. 한 번 읽은 내용은 다시 읽지 않는다."""
    return (PROMPTS_DIR / f"port_system_{version}.md").read_text(encoding="utf-8")


def _fence(text: str) -> str:
    """본문을 감쌀 코드 펜스를 만든다. 본문 안의 가장 긴 백틱 묶음보다 길게 해서 본문이 중간에 끊기지 않게 한다."""
    longest = run = 0
    for ch in text:
        if ch == "`":
            run += 1
            if run > longest:
                longest = run
        else:
            run = 0
    return "`" * max(3, longest + 1)


def _block(text: str, lang: str = "java") -> str:
    """본문을 코드 펜스로 감싸 프롬프트에 넣을 코드 블록으로 만든다."""
    f = _fence(text)
    body = text if text.endswith("\n") else text + "\n"
    return f"{f}{lang}\n{body}{f}"


def _files_of(items: Any) -> list[PortFile]:
    """요청에 담긴 파일들을 `PortFile` 목록으로 맞춘다. (경로, 내용) 쌍 목록이나 dict로 와도 된다.
    모양을 알 수 없는 것은 뺀다. 받은 것이 없으면 빈 목록이다."""
    if not items:
        return []
    if isinstance(items, Mapping):
        items = list(items.items())
    out: list[PortFile] = []
    for it in items:
        if isinstance(it, PortFile):
            out.append(it)
        elif isinstance(it, (tuple, list)) and len(it) == 2:
            out.append(PortFile(str(it[0]), str(it[1])))
        elif hasattr(it, "path") and hasattr(it, "text"):
            out.append(PortFile(str(it.path), str(it.text)))
    return out


def _target_line(request: PortRequest) -> str:
    """새 코드가 맞춰야 할 Java와 Spring Boot 버전을 프롬프트에 쓸 한 줄로 만든다. Java 버전이 없으면 21이다."""
    t = dict(request.target or {})
    java = str(t.get("java") or "21").strip()
    boot = str(t.get("boot") or "").strip()
    boot_text = f"Spring Boot {boot}" if boot else "the run's Spring Boot line"
    return f"Java {java}, {boot_text}, Jakarta EE (`jakarta.*`, never `javax.*` EE packages)"


def _bean_class(b: Mapping[str, Any], own: str) -> str:
    """빈 정의의 클래스가 다시 쓸 클래스 자신이 아니면 그 이름을 반환한다. 그 안의 중첩 클래스일 때가 그렇다.
    빈 문자열이면 다시 쓸 클래스 자신의 빈이거나 클래스 이름을 쓸 수 없는 정의다. 프롬프트에 이름을 따로 쓰지 않는다."""
    cls = b.get("class")
    if not isinstance(cls, str) or len(cls) > 512 or not _TYPE_NAME_RE.fullmatch(cls) or cls == own:
        return ""
    return cls


def _factory_bean(b: Mapping[str, Any]) -> str:
    """다른 빈의 메서드가 이 빈을 만들면(``factory-bean``) 그 빈의 이름을 반환한다.
    그런 빈이 정해져 있지 않거나 이름을 프롬프트에 쓸 수 없으면 빈 문자열이다."""
    fb = b.get("factory_bean")
    return fb if isinstance(fb, str) and _BEAN_NAME_RE.fullmatch(fb) else ""


def _bean_line(b: Mapping[str, Any], own: str = "") -> str:
    """XML의 빈 정의 하나를 프롬프트에 쓸 한 줄로 만든다. 빈 이름, 파일, 속성 이름, 생성자 인수 등을 담는다.
    LLM은 이 줄을 보고 새 클래스에 남겨야 할 setter와 생성자를 안다."""
    def names(key: str) -> str:
        v = b.get(key) or ()
        if isinstance(v, str):
            v = [v]
        return ", ".join(str(x) for x in list(v)[:40]) or "-"

    cls = _bean_class(b, own)
    of = f" of `{cls}`" if cls else ""
    parts = [f"bean `{b.get('name') or '(no id)'}`{of} in `{b.get('file') or '?'}`"]
    factory = _factory_bean(b)
    if factory:
        # 다른 빈이 만드는 정의다. 생성자 인자와 factory-method는 이 클래스에 요구하는 것이 아니다
        method = b.get("factory_method")
        method = method if isinstance(method, str) and _BEAN_NAME_RE.fullmatch(method) else ""
        parts.append(f"made by bean `{factory}`" + (f", method `{method}`" if method else ""))
    parts.append(f"properties: {names('properties')}")
    if not factory:
        args = b.get("constructor_args") or 0
        if isinstance(args, (list, tuple)):
            args = len(args)
        arg_text = f"constructor args: {args}"
        if b.get("constructor_names"):
            arg_text += f" (named: {names('constructor_names')})"
        parts.append(arg_text)
    for key, label in (("init_method", "init-method"), ("destroy_method", "destroy-method"),
                       ("factory_method", "factory-method")):
        if key == "factory_method" and factory:
            continue
        if b.get(key):
            parts.append(f"{label}: {b.get(key)}")
    if b.get("lookup_methods"):
        parts.append(f"lookup-method: {names('lookup_methods')}")
    return "- " + "; ".join(parts)


def build_messages(request: PortRequest, cfg: Any = None) -> list[dict]:
    """요청 하나로 LLM에 보낼 메시지(system, user)를 만든다.
    프로젝트에서 온 내용(소스, 참고 소스, 이전 답)은 비밀 값을 가린 뒤에 넣는다.
    user 메시지의 첫 줄은 `port: <FQN>` 또는 `adapt: <FQN>`이다.

    `cfg` is accepted for the contract's signature; nothing in it changes the prompt today."""
    mode = "adapt" if request.mode == "adapt" else "port"
    lang = _LANG_NAME.get(request.language, "English")
    lines: list[str] = [f"{mode}: {request.name}", f"path: {request.path}", f"mode: {mode}",
                        f"target: {_target_line(request)}"]
    if request.framework:
        lines.append(f"framework: {request.framework}")
    lines.append(f"assumptions language: write every <assumptions> line in {lang}")
    lines.append("")
    if mode == "port":
        lines.append("Task: this class uses the framework. Rewrite it for the target WITHOUT the framework, following "
                     "the rules of the system prompt.")
    else:
        lines.append("Task: this class does not use the framework, but it did not compile on the target. Change only "
                     "what the compiler errors below need; keep everything else as it is.")
    types = [str(t) for t in (request.framework_types or ())][:40]
    if types:
        lines += ["", "## Framework types this class refers to", *[f"- `{t}`" for t in types]]
    lines += ["", "## Public signatures of the framework types"]
    sig = (request.signatures or "").strip()
    if sig:
        lines.append(_block(mask_text(sig), "text"))
    else:
        lines.append("Public signatures of the framework types are not available. Do not invent their members "
                     "silently: for every framework member whose behaviour you had to guess, add an <assumptions> "
                     "line that says what you assumed.")
    members = (request.members or "").strip()
    if mode == "port" and members:
        # 비어 있으면 절을 넣지 않는다. 그때 user 메시지는 이 절이 생기기 전과 바이트까지 같다
        lines += ["", MEMBERS_HEADING, _block(mask_text(members), "text")]
    beans = [b for b in (request.beans or ()) if isinstance(b, Mapping)]
    if beans:
        lines += ["", "## Bean definitions of this class (they stay in the XML and must still work)",
                  *[_bean_line(b, request.name) for b in beans[:40]],
                  "For each definition keep: per property a `public` `set<Name>(…)` with exactly one parameter, "
                  "declared in the class or inherited from a superclass in your answer or in the project; a "
                  "constructor with EXACTLY as many parameters as constructor args, keeping the parameter names when "
                  "the definition names its arguments; every named init-method and destroy-method, without "
                  "parameters; the factory-method, `static`; every lookup-method.",
                  "Also keep every public setter and every constructor parameter count the class has now (a parent "
                  "definition, autowiring or another XML file may use them), even a constructor that looks unused: "
                  "never replace one by a static factory method. Exception: a setter or constructor with a "
                  "parameter of a framework type may go, or stay with another parameter type, unless a definition "
                  "above needs it. A parameter's type may change."]
        if any(_factory_bean(b) for b in beans[:40]):
            # 다른 빈이 만드는 정의가 있을 때만 덧붙인다
            lines.append("A line with `made by` is a definition another bean creates: it needs no constructor or "
                         "factory-method of this class; keep its properties and named methods.")
        if any(_bean_class(b, request.name) for b in beans[:40]):
            # 중첩 타입의 정의가 있을 때만 덧붙인다. 없으면 프롬프트는 그대로다
            lines.append("A line that names a type with `of` is a definition of that nested type: keep its members "
                         "on that type, not on the class.")
    if (request.mapping or "").strip():
        lines += ["", "## Annotation mapping from the migration guide", mask_text(request.mapping.strip())]
    src = mask_file_text(request.path, request.source or "")
    lines += ["", f"## Source of {request.path}", _block(src)]
    ctx = _files_of(request.context)
    if ctx:
        lines += ["", "## Other sources this class refers to (read only: never answer one of them as a <file>)"]
        used, left = 0, 0
        for i, f in enumerate(ctx):
            text = mask_file_text(f.path, f.text or "")
            if i >= MAX_CONTEXT_FILES or used + len(text) > MAX_CONTEXT_CHARS:
                left += 1
                continue
            used += len(text)
            lines += [f"### {f.path}", _block(text)]
        if left:
            lines.append(f"({left} more source file(s) left out for size.)")
    prev = _files_of(request.previous)
    probs = [mask_text(" ".join(str(p).split())[:MAX_PROBLEM_CHARS]) for p in (request.problems or ()) if str(p).strip()]
    if prev:
        lines += ["", "## Your previous answer (not taken)"]
        for f in prev[: MAX_HELPERS + 1]:
            lines += [f"### {f.path}", _block(mask_file_text(f.path, f.text or ""))]
    if probs:
        if prev:
            # 다음 줄들은 주어 없이 시작하는 문장이다. 무엇에 대한 문장인지 먼저 말한다
            lines += ["", "## Why your previous answer was not taken",
                      "Your previous files were checked. Each point says what to change; fix every one:"]
        else:
            lines += ["", "## Compiler errors" if mode == "adapt" else "## Problems to fix"]
        lines += [f"- {p}" for p in probs[:MAX_PROBLEMS]]
        if len(probs) > MAX_PROBLEMS:
            lines.append(f"- ({len(probs) - MAX_PROBLEMS} more)")
    if prev:
        lines += ["", "Answer again with the COMPLETE answer in the format of the system prompt."]
    return [{"role": "system", "content": _system_prompt()}, {"role": "user", "content": "\n".join(lines) + "\n"}]


# ---------------------------------------------------------------------------
# 답 읽기
# ---------------------------------------------------------------------------
def _short(text: str, limit: int = MAX_REASON_CHARS) -> str:
    """글을 한 줄로 만들고 ``limit``자까지만 남긴다."""
    s = " ".join(str(text).split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _show(path: str) -> str:
    """LLM이 쓴 경로를 사유에 넣어도 되게 다듬는다. 출력할 수 없는 문자는 ``?``로 바꾸고 80자로 줄인다."""
    p = "".join(ch if ch.isprintable() else "?" for ch in path[:120])
    return repr(p if len(p) <= 80 else p[:79] + "…")


def _invalid(reason: str) -> PortAnswer:
    """형식 규칙을 어긴 답이라는 결과를 만든다. 사유는 다음 요청에서 LLM에 보여 준다."""
    return PortAnswer(status="invalid", reason=_short(reason))


def _path_problem(path: str) -> str:
    """LLM이 답한 파일 경로가 Java 패키지 경로 모양인지 확인하고 문제를 문장으로 반환한다. 빈 문자열이면 맞는 경로다.
    절대 경로나 ``..``가 있는 경로를 여기서 막아 소스 폴더 밖에 쓰지 못하게 한다."""
    if not path:
        return "empty path"
    if len(path) > MAX_PATH_CHARS:
        return "path too long"
    if "\\" in path:
        return "not a POSIX path (backslash)"
    if path.startswith("/") or ":" in path:
        return "not a relative path"
    if not path.endswith(".java"):
        return "not a .java path"
    segs = path.split("/")
    if any(s in ("", ".", "..") for s in segs):
        return "path with an empty, '.' or '..' segment"
    if not all(_SEGMENT_RE.fullmatch(s) for s in segs[:-1]) or not _SEGMENT_RE.fullmatch(segs[-1][:-5]):
        return "path is not a Java package path"
    return ""


def _strip_fence(body: list[str]) -> list[str]:
    """LLM이 파일 내용을 코드 펜스로 감쌌으면 그 펜스 한 겹을 벗긴다. 펜스가 없으면 받은 그대로 반환한다."""
    i, j = 0, len(body) - 1
    while i <= j and not body[i].strip():
        i += 1
    while j >= i and not body[j].strip():
        j -= 1
    if i < j and _FENCE_LINE_RE.fullmatch(body[i].strip()) and set(body[j].strip()) == {"`"} \
            and len(body[j].strip()) >= 3:
        return body[i + 1:j]
    return body


def _section(outside: str, tag: str) -> tuple[Optional[str], str]:
    """바깥 텍스트에서 `<tag>…</tag>` 첫 블록을 찾는다. (내용, 문제)를 반환한다. 없으면 (None, "")이다."""
    start = outside.find(f"<{tag}>")
    if start < 0:
        return None, ""
    end = outside.find(f"</{tag}>", start)
    if end < 0:
        return None, f"<{tag}> without </{tag}>"
    return outside[start + len(tag) + 2:end], ""


def parse_answer(text: str, request: PortRequest) -> PortAnswer:
    """LLM 답을 형식 규칙대로 읽는다. 예외를 던지지 않고 입력 길이에 비례하는 일만 한다.
    규칙을 어긴 답은 `invalid`이고, `reason`에는 다음 요청에서 LLM에 보여 줄 짧은 사유가 들어간다.

    Rules: docs/INTERFACES.md "v2.1z-dp" part 4 and the module docstring."""
    try:
        return _parse(text, request)
    except Exception as e:  # noqa: BLE001 - 답을 읽다 생긴 예외는 형식 오류로 본다
        log.debug("port answer parse failed (%s)", type(e).__name__)
        return _invalid("the answer could not be read")


def _parse(text: str, request: PortRequest) -> PortAnswer:
    """``parse_answer``의 실제 작업을 한다. 답을 한 줄씩 읽어 `<file>` 블록과 그 밖의 글로 나눈다.
    다시 쓸 클래스의 파일이 꼭 있어야 하고, 보조 파일의 수와 크기에는 상한이 있다.
    `<blocked>`만 있는 답은 LLM이 이 클래스를 다시 쓸 수 없다고 한 것이다. 그때 상태는 `blocked`다."""
    if not isinstance(text, str) or not text.strip():
        return PortAnswer(status="no-answer", reason="empty answer")
    if len(text) > _MAX_ANSWER_CHARS:
        return _invalid(f"answer too large ({len(text)} characters; all files together at most 1 MiB)")
    if MASK_TOKEN in text:
        return _invalid("mask-token")
    if "\x00" in text:
        return _invalid("the answer holds a NUL character")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    files: dict[str, str] = {}
    outside: list[str] = []
    cur_path: Optional[str] = None
    body: list[str] = []
    for line in text.split("\n"):
        if cur_path is None:
            stripped = line.lstrip()
            if stripped.startswith("<file"):
                m = _OPEN_RE.match(stripped)
                if m is None:
                    return _invalid('malformed <file> tag: write <file path="com/example/Foo.java"> on a line of '
                                    "its own")
                cur_path = m.group(1)
                body = []
                rest = stripped[m.end():]
                if rest.strip():
                    body.append(rest)
            elif stripped.startswith("</file>"):
                return _invalid("</file> without an open <file>")
            else:
                outside.append(line)
            continue
        s = line.strip()
        if s == "</file>":
            problem = _path_problem(cur_path)
            if problem:
                return _invalid(f"file {_show(cur_path)}: {problem}")
            if cur_path in files:
                return _invalid(f"file {_show(cur_path)} answered twice")
            content = "\n".join(_strip_fence(body))
            if not content.strip():
                return _invalid(f"file {_show(cur_path)} is empty")
            files[cur_path] = content if content.endswith("\n") else content + "\n"
            cur_path = None
            continue
        if line.lstrip().startswith("<file ") or line.lstrip().startswith("<file\t"):
            return _invalid(f"file {_show(cur_path)}: a new <file> starts before </file> (put </file> alone on a "
                            "line after each file)")
        body.append(line)
    if cur_path is not None:
        return _invalid(f"file {_show(cur_path)}: missing </file> (it must stand alone on its own line)")
    out = "\n".join(outside)
    blocked, problem = _section(out, "blocked")
    if problem:
        return _invalid(problem)
    if blocked is not None:
        if files:
            return _invalid("<blocked> must stand alone: no <file> next to it")
        return PortAnswer(status="blocked", reason=_short(blocked) or "no reason given")
    if not files:
        return _invalid("no <file> and no <blocked> block")
    if request.path not in files:
        return _invalid(f"no <file> for the class itself (path must be exactly {_show(request.path)})")
    helpers = [p for p in files if p != request.path]
    if len(helpers) > MAX_HELPERS:
        return _invalid(f"{len(helpers)} helper files (at most {MAX_HELPERS})")
    total = 0
    for p, c in files.items():
        n = len(c.encode("utf-8", "surrogatepass"))
        if n > MAX_FILE_BYTES:
            return _invalid(f"file {_show(p)} is larger than 256 KiB")
        total += n
    if total > MAX_TOTAL_BYTES:
        return _invalid("all files together are larger than 1 MiB")
    raw_assumptions, problem = _section(out, "assumptions")
    if problem:
        return _invalid(problem)
    assumptions: list[str] = []
    for ln in (raw_assumptions or "").split("\n"):
        s = ln.strip()
        if s[:2] in ("- ", "* "):
            s = s[2:].strip()
        if s:
            assumptions.append(s)
    if len(assumptions) > MAX_ASSUMPTIONS:
        return _invalid(f"{len(assumptions)} assumption lines (at most {MAX_ASSUMPTIONS})")
    if any(len(a) > MAX_ASSUMPTION_CHARS for a in assumptions):
        return _invalid(f"an assumption line is longer than {MAX_ASSUMPTION_CHARS} characters")
    registration, problem = _section(out, "registration")
    if problem:
        return _invalid(problem)
    ordered = {request.path: files[request.path], **{p: files[p] for p in helpers}}
    return PortAnswer(status="ported", files=ordered, assumptions=tuple(assumptions),
                      registration=_short(registration or ""))


# ---------------------------------------------------------------------------
# 호출
# ---------------------------------------------------------------------------
def _in_flight() -> Any:
    """LLM 호출 중임을 알리는 컨텍스트를 반환한다. 준비하지 못하면 아무 일도 하지 않는 컨텍스트다."""
    try:
        from sbmig.fix.client import llm_call_in_flight  # LLM 호출 중에는 루프 감시가 경고하지 않게 한다
        return llm_call_in_flight()
    except Exception:  # noqa: BLE001
        return nullcontext()


def _unset(v: Optional[str]) -> bool:
    """설정의 모델 이름이 정해지지 않았으면 True를 반환한다. 비었거나 ``default``거나 ``${…}``가 풀리지 않은 값이다."""
    return not v or "${" in v or v == "default"


def _no_fix_text() -> str:
    """가짜 LLM과 재생 LLM이 맞는 응답이 없을 때 주는 정해진 문구를 반환한다. 이 문구가 오면 답이 없는 것으로 본다."""
    try:
        from sbmig.fix.client import NO_FIX_RESPONSE
        return NO_FIX_RESPONSE
    except Exception:  # noqa: BLE001
        return "<analysis>no fix</analysis>"


def ask(llm: Any, cfg: Any, request: PortRequest, *, metadata: Mapping[str, Any]) -> PortAnswer:
    """LLM에 클래스 하나를 다시 써 달라고 한 번 묻고 읽은 답을 반환한다. 예외를 던지지 않는다.
    - 클라이언트가 예외를 던지면 `llm-error`다
    - 답이 비었거나 맞는 답이 없다는 응답이면 `no-answer`다
    - 소스의 비밀 값 검사를 끝내지 못했거나 프롬프트를 만들지 못하면 호출하지 않고 `not-sent`를 반환한다
    - 클래스 소스에 가린 값이 있으면 호출하지 않고 `not-sent`를 반환한다. 사유는 `REASON_MASKED`다

    The client is used as given (role `port`, `metadata` passed through, `max_tokens` from `llm.max_output_tokens`).
    A cut answer (`finish_reason` length / max_tokens) that is invalid gets that fact in front of its reason."""
    try:
        masked = mask_file_text(request.path, request.source or "")
        if masked == WITHHELD:
            log.debug("port %s: source could not be checked for secrets; not asked", request.name)
            return PortAnswer(status="not-sent",
                              reason="the class source could not be checked for secrets, so it was not sent")
        if masked != (request.source or ""):
            # 가린 값이 빠진 소스로 다시 쓰면 애플리케이션에 필요한 값이 소리 없이 사라진다. 보내지 않는다
            log.debug("port %s: source holds a masked value; not asked", request.name)
            return PortAnswer(status="not-sent", reason=REASON_MASKED)
        raw = build_messages(request, cfg)
        messages = [ChatMessage(role=m["role"], content=m["content"]) for m in raw]
    except Exception as e:  # noqa: BLE001
        log.debug("port %s: prompt not built (%s)", request.name, type(e).__name__)
        return PortAnswer(status="not-sent", reason=_short(f"prompt not built: {type(e).__name__}"))
    llm_cfg = getattr(cfg, "llm", None)
    model = getattr(llm_cfg, "model", None)
    model = None if _unset(model) else model
    max_tokens = getattr(llm_cfg, "max_output_tokens", None)
    temperature = getattr(llm_cfg, "temperature", None)
    log.debug("port %s: asking (mode %s, %d chars sent)", request.name, request.mode,
              sum(len(m.content) for m in messages))
    try:
        with _in_flight():
            resp = llm.complete(messages, model=model, max_tokens=max_tokens, temperature=temperature, role=ROLE,
                                metadata=dict(metadata or {}))
    except Exception as e:  # noqa: BLE001 - 전송 오류, 한도 초과, 예산 초과는 모두 llm-error다
        log.debug("port %s: client raised %s", request.name, type(e).__name__)
        return PortAnswer(status="llm-error", reason=_short(mask_text(f"{type(e).__name__}: {e}")))
    content = getattr(resp, "content", None)
    if not isinstance(content, str):
        return PortAnswer(status="llm-error", reason="the client returned no text")
    if not content.strip() or content.strip() == _no_fix_text():
        log.debug("port %s: no usable response", request.name)
        return PortAnswer(status="no-answer", reason="no usable response")
    ans = parse_answer(content, request)
    finish = str(getattr(resp, "finish_reason", "") or "")
    if ans.status == "invalid" and finish in ("length", "max_tokens"):
        ans = _invalid("the answer was cut at the output token limit; " + ans.reason)
    log.debug("port %s: answer %s (%d chars, %d file(s), %d assumption(s))", request.name, ans.status, len(content),
              len(ans.files), len(ans.assumptions))
    return ans
