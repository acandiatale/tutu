"""XML 파일 하나의 빈 정의를 Java 설정으로 옮겨 달라는 LLM 메시지를 만드는 모듈.
XML은 비밀 값을 가린 글만 넣고, 프로젝트 클래스는 시그니처만 넣는다.

Contract: docs/INTERFACES.md "v2.1z-dv" part 3. The user message's first line is ``beanjava: <xml path>`` (replay
entries match it). It holds: the XML path, the masked XML text (never cut), the numbered element list, the class to
write (path, package, name), the signatures (cut by the survey, masked again here with ``mask_text``) and, on a
second ask, the previous answer (masked) and the problems.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path

from sbmig.beanjava.model import Answer, Element, XmlFile
from sbmig.fix.prompt_mask import MASK_TOKEN, mask_file_text, mask_text

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
PROMPT_VERSION = "v1"
MAX_PROBLEMS = 40
MAX_PROBLEM_CHARS = 1000
# 기록과 메시지에 쓸 수 있는 이름. XML 이름 문자로만 된 짧은 이름이다
SAFE_NAME = re.compile(r"^[A-Za-z_:][\w.:$#/-]{0,127}$")


@lru_cache(maxsize=2)
def system_prompt(version: str = PROMPT_VERSION) -> str:
    """옮기는 규칙과 답 형식이 든 시스템 프롬프트를 파일에서 읽어 반환한다. 한 번 읽은 글은 캐시에 둔다."""
    return (PROMPTS_DIR / f"beanjava_system_{version}.md").read_text(encoding="utf-8")


def fence(text: str, lang: str = "") -> str:
    """글을 코드 펜스로 감싸 반환한다. 글 안의 가장 긴 백틱 줄보다 긴 펜스를 쓴다."""
    longest = max((len(m.group(0)) for m in re.finditer(r"`{3,}", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{lang}\n{text.rstrip(chr(10))}\n{ticks}"


def safe_name(name: str) -> bool:
    """기록과 메시지에 그대로 써도 되는 이름이면 True를 반환한다. XML 이름에 쓰는 문자로만 된 128자 이하의 이름이다.
    False면 호출하는 쪽이 이름 대신 요소 번호나 개수를 쓴다. 이름처럼 보이지 않는 글이 새어 나가지 않게 한다."""
    return bool(name) and SAFE_NAME.match(name) is not None


def element_label(e: Element) -> str:
    """요소 목록에 쓰는 이름표를 반환한다. 쓸 수 없는 이름은 번호로 대신한다."""
    names = [n for n in e.names if safe_name(n)]
    if e.names and not names:
        return f"`{e.tag}` (element {e.index})"
    if not names:
        return f"`{e.tag}`"
    shown = ", ".join(f'"{n}"' for n in names[:6])
    return f"`{e.tag}` {shown}" + (f" (alias of \"{e.target}\")" if e.target and safe_name(e.target) else "")


def build_messages(file: XmlFile, signatures: str, *, previous: Answer | None = None,
                   problems: Sequence[str] = (), written: Sequence[str] = ()) -> list[dict]:
    """XML 파일 하나에 대한 system, user 메시지를 만든다. XML은 조사에서 가린 글을 그대로 쓴다."""
    t = file.target
    lines = [f"beanjava: {file.path}", f"xml: {file.path}", f"class to write: {t.java_path}",
             f"package: {t.package}", f"class name: {t.class_name}", "",
             ("Task: rewrite the OFFERED elements of this XML file as the one Java configuration class above, "
              "following the rules of the system prompt."), "",
             f"## XML file {file.path} (secret values replaced by {MASK_TOKEN})", fence(file.masked, "xml"), "",
             "## Top-level elements (`<import>` and `<description>` stay and are not listed)"]
    for e in file.elements:
        state = "offered" if e.offered else f"stays ({e.stay_why})"
        lines.append(f"{e.index}. {element_label(e)}: {state}")
    lines += ["", "## Project classes the offered elements name (package, imports, public constructors and setters)"]
    sig = (signatures or "").strip()
    lines.append(fence(mask_text(sig), "text") if sig else "(none found in the project's sources)")
    taken = [w for w in (written or ()) if isinstance(w, str) and w.startswith(t.folder + "/")][:50]
    if taken:
        lines += ["", "## Files already written by the answers for other XML files (do not use these paths)",
                  *[f"- {w}" for w in taken]]
    probs = [mask_text(" ".join(str(p).split())[:MAX_PROBLEM_CHARS]) for p in (problems or ()) if str(p).strip()]
    if previous is not None and previous.files:
        lines += ["", "## Your previous answer (not taken)"]
        for path, text in list(previous.files.items())[:2]:
            lines += [path, fence(mask_file_text(path, text), "java")]
        for k in previous.kept[:200]:
            if safe_name(k):
                lines.append(f'<keep-xml bean="{k}">…</keep-xml>')
    if probs:
        lines += ["", "## Why your previous answer was not taken" if previous is not None else "## Problems to fix",
                  "Each point says what to change; fix every one:"]
        lines += [f"- {p}" for p in probs[:MAX_PROBLEMS]]
        if len(probs) > MAX_PROBLEMS:
            lines.append(f"- ({len(probs) - MAX_PROBLEMS} more)")
    if previous is not None or probs:
        lines += ["", "Answer again with the COMPLETE answer in the format of the system prompt."]
    return [{"role": "system", "content": system_prompt()}, {"role": "user", "content": "\n".join(lines) + "\n"}]
