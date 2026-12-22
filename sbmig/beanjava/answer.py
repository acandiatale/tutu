"""LLM 답에서 Java 파일 블록과 ``<keep-xml>`` 태그를 읽는 모듈.
답은 믿을 수 없는 텍스트로 보고, 예외 없이 입력 길이에 비례하는 일만 한다.

Contract: docs/INTERFACES.md "v2.1z-dv" part 3, "Answer format". A line scanner:
- a fence opens on a line that starts (after white space) with three or more backticks and closes on a line of
  backticks only, at least as many; an unclosed fence is ``invalid`` (``unclosed-fence``);
- a ```` ```java ```` block (or a block without a language whose path ends in ``.java``) is a file; its path is the
  line just before the fence (markdown decoration ``#``, ``*``, `````, ``-``, ``File:`` / ``Path:`` and a trailing
  ``:`` removed), else the first line inside the fence when it is a path alone (optionally behind ``//``), and that
  line is then not part of the file; blocks of another language are ignored;
- ``<keep-xml bean="NAME">reason</keep-xml>`` (or ``<keep-xml bean="NAME"/>``) is read outside fences only; the
  reason is logged at DEBUG (masked, capped) and goes nowhere else.
``invalid`` reasons are sub-codes of the ``format`` finding (``ANSWER_PROBLEMS``); they never hold answer text.
"""
from __future__ import annotations

import logging
import re

from sbmig.beanjava.model import Answer, XmlFile
from sbmig.fix.prompt_mask import mask_text

log = logging.getLogger("sbmig.beanjava")

MAX_ANSWER_CHARS = 600_000
MAX_FILE_CHARS = 256 * 1024
MAX_FILES = 2
MAX_KEEPS = 2000
# 형식 검사에서 나오는 세부 코드. 다음 요청의 문장은 checks.problems_text가 만든다
ANSWER_PROBLEMS = ("empty", "too-large", "nul", "unclosed-fence", "no-path", "file-twice", "too-many-files",
                   "file-too-large", "no-java-block", "keep-tag", "path-outside-folder", "not-one-type",
                   "wrong-package", "no-configuration", "main-file-missing", "path-taken", "unicode-escape",
                   "nested-bean", "no-answer")
# javac가 다른 무엇보다 먼저 푸는 \uXXXX 이스케이프. 앞의 역슬래시 수가 짝수일 때만 이스케이프다
UNICODE_ESCAPE = re.compile(r"(?<!\\)(?:\\\\)*\\u+[0-9a-fA-F]{4}")

_OPEN = re.compile(r"(`{3,})\s*([\w+#.-]*)")
_PATH = re.compile(r"[\w$.-]+(?:/[\w$.-]+)*\.java")
_DECOR = re.compile(r"^(?:[#>*`\-\s]|(?:file|path)\s*:)+", re.IGNORECASE)
_KEEP_OPEN = re.compile(r'<keep-xml\s+bean\s*=\s*"([^"\n]{0,300})"\s*(/?)>')


def _clean_path_line(line: str) -> str:
    """코드 블록 바로 앞 줄에서 Java 파일 경로를 읽는다. LLM이 붙인 ``#``, ``*``, ``File:`` 같은 장식은 뗀다.
    경로만 있는 줄이 아니면 빈 문자열을 반환한다. 그때 ``java`` 블록이면 블록 안의 첫 줄에서 경로를 찾는다."""
    s = _DECOR.sub("", line.strip())
    s = s.strip().strip("`*").strip()
    if s.endswith(":"):
        s = s[:-1].strip()
    if s.startswith("./"):
        s = s[2:]
    return s if _PATH.fullmatch(s) else ""


def _inside_path(line: str) -> str:
    """코드 블록 안의 첫 줄에서 Java 파일 경로를 읽는다. ``// 경로``처럼 주석으로 쓴 줄도 받는다.
    블록 앞에 경로가 없을 때 쓴다. 여기서도 빈 문자열이 나오면 답 전체가 형식 오류(``no-path``)다."""
    s = line.strip()
    for pre in ("//", "/*"):
        if s.startswith(pre):
            s = s[len(pre):].strip()
    if s.endswith("*/"):
        s = s[:-2].strip()
    if s.startswith("./"):
        s = s[2:]
    return s if _PATH.fullmatch(s) else ""


def _keeps(outside: str) -> tuple[list[tuple[str, str]], bool]:
    """코드 블록 밖의 글에서 ``<keep-xml>`` 태그를 읽는다. LLM이 Java로 옮기지 않고 XML에 남기겠다고 한 빈이다.
    (이름, 이유) 목록과 형식이 맞는지를 반환한다. 태그가 없으면 빈 목록과 True다.
    태그 하나라도 형식이 틀리거나 태그가 너무 많으면 False다. 그러면 답 전체를 형식 오류로 본다."""
    out: list[tuple[str, str]] = []
    pos = 0
    while len(out) <= MAX_KEEPS:
        i = outside.find("<keep-xml", pos)
        if i < 0:
            return out, True
        m = _KEEP_OPEN.match(outside, i)
        if m is None:
            return out, False
        if m.group(2):
            out.append((m.group(1).strip(), ""))
            pos = m.end()
            continue
        j = outside.find("</keep-xml>", m.end())
        if j < 0:
            return out, False
        out.append((m.group(1).strip(), outside[m.end():j]))
        pos = j + len("</keep-xml>")
    return out, False


def parse_answer(text: str, file: XmlFile) -> Answer:
    """LLM 답을 형식 규칙대로 읽어 ``Answer``를 반환한다. LLM 응답을 받은 직후에 호출한다.
    ``ok``면 Java 파일과 XML에 남길 빈 이름이 들어 있다. 형식이 틀리면 ``invalid``이고 ``reason``이 세부 코드다.
    답이 비어 있으면 ``no-answer``다. 내용이 맞는지는 보지 않는다. 그 검사는 ``check_answer``가 한다. 예외를 던지지 않는다."""
    try:
        return _parse(text, file)
    except Exception as e:  # noqa: BLE001 - 답을 읽다 생긴 예외는 형식 오류로 본다
        log.debug("beanjava answer parse failed (%s)", type(e).__name__)
        return Answer(status="invalid", reason="empty")


def _parse(text: str, file: XmlFile) -> Answer:
    """답을 한 줄씩 읽어 코드 블록과 그 밖의 글로 나누고, 블록마다 경로를 찾아 ``Answer``를 만든다.
    Java가 아닌 블록은 무시한다. 형식이 하나라도 틀리면 바로 ``invalid``를 반환한다.
    Java 파일도 ``<keep-xml>`` 태그도 없으면 ``no-java-block``이다. 요청한 클래스 파일은 ``files``의 맨 앞에 둔다."""
    if not isinstance(text, str) or not text.strip():
        return Answer(status="no-answer", reason="empty")
    if len(text) > MAX_ANSWER_CHARS:
        return Answer(status="invalid", reason="too-large")
    if "\x00" in text:
        return Answer(status="invalid", reason="nul")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    outside: list[str] = []
    blocks: list[tuple[str, str, list[str]]] = []      # (언어, 앞 줄, 본문)
    last_line = ""
    fence_len = 0
    lang = ""
    before = ""
    body: list[str] = []
    for line in text.split("\n"):
        s = line.strip()
        if fence_len:
            if s and set(s) == {"`"} and len(s) >= fence_len:
                blocks.append((lang, before, body))
                fence_len, body, last_line = 0, [], ""
            else:
                body.append(line)
            continue
        m = _OPEN.match(s)
        if m:
            fence_len, lang, before, body = len(m.group(1)), m.group(2).lower(), last_line, []
            continue
        outside.append(line)
        if s:
            last_line = line
    if fence_len:
        return Answer(status="invalid", reason="unclosed-fence")
    files: dict[str, str] = {}
    for lang, before, body in blocks:
        path = _clean_path_line(before)
        if lang not in ("java", "") or (lang == "" and not path):
            continue
        if not path:
            first = next((k for k, ln in enumerate(body) if ln.strip()), None)
            if first is not None:
                path = _inside_path(body[first])
                if path:
                    body = body[:first] + body[first + 1:]
        if not path:
            return Answer(status="invalid", reason="no-path")
        if path in files:
            return Answer(status="invalid", reason="file-twice")
        content = "\n".join(body).strip("\n")
        if len(content) > MAX_FILE_CHARS:
            return Answer(status="invalid", reason="file-too-large")
        if UNICODE_ESCAPE.search(content):
            return Answer(status="invalid", reason="unicode-escape")
        files[path] = content + "\n"
        if len(files) > MAX_FILES:
            return Answer(status="invalid", reason="too-many-files")
    keeps, ok = _keeps("\n".join(outside))
    if not ok:
        return Answer(status="invalid", reason="keep-tag")
    for name, reason in keeps:
        log.debug("beanjava %s: keep-xml %r: %s", file.path, name[:80], mask_text(" ".join(reason.split()))[:300])
    kept = tuple(dict.fromkeys(name for name, _r in keeps))
    if not files and not kept:
        return Answer(status="invalid", reason="no-java-block")
    main = file.target.java_path
    ordered = {main: files[main]} if main in files else {}
    ordered.update({p: c for p, c in files.items() if p != main})
    return Answer(status="ok", files=ordered, kept=kept)
