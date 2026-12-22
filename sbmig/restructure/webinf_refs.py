"""WEB-INF 아래 JSP를 옮기지 않아야 하는 근거를 프로젝트 코드에서 찾는 모듈. 근거가 있으면 재구성은 JSP를 하나도 옮기지 않는다.

The restructure moves JSPs from ``WEB-INF/<top>/…`` to ``WEB-INF/jsp/<top>/…`` (the company layout). A path that
sbmig does not rewrite and that points under ``WEB-INF`` then names a file that is gone. Three kinds of evidence are
read here (the caller, `Restructurer._webinf_keep`, keeps only names of something that would move, and then keeps
EVERY JSP under ``WEB-INF`` where it was):

* a string literal (or text block) of a ``.java`` file outside Maven's test sources holding ``/WEB-INF/<name>`` or
  ``WEB-INF/<name>`` at the literal's start; the text may go on or end right after the name
  (``"/WEB-INF/pages" + path``);
* the text ``/WEB-INF/<name>`` in a JSP, JSP fragment or tag file of a web root;
* a ``param-value`` of ``web.xml`` (context-param, servlet / filter init-param): the generated registrations carry
  init-params unchanged and nothing rewrites a context-param.

A literal that ENDS at ``WEB-INF/`` or ``/WEB-INF`` (``"/WEB-INF/" + dir``) names no folder: it is collected as
"built at run time" (``WebinfRefs.runtime``), itself a reason. Every reader is bounded (bytes per file, files,
total bytes) and linear: Java literals come from `sbmig.analyze.struts1.java_string_literals` (one forward pass), a
name is read by a forward loop of at most `_MAX_SEGMENT` characters per occurrence. Never raises. Contract:
docs/INTERFACES.md "v2.1z-dg".
"""
from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from sbmig.analyze.struts1 import PAGE_EXT, java_string_literals

log = logging.getLogger("sbmig.restructure")

MAX_JAVA_BYTES = 2 * 1024 * 1024       # java 파일 하나에서 읽는 바이트 수
MAX_PAGE_BYTES = 256 * 1024            # JSP / 태그 파일 하나에서 읽는 바이트 수
MAX_WEBXML_BYTES = 2 * 1024 * 1024     # web.xml 하나에서 읽는 바이트 수
MAX_FILES = 50_000                     # 종류마다 읽는 파일 수
MAX_TOTAL_BYTES = 256 * 1024 * 1024    # 한 번의 탐색에서 읽는 전체 바이트 수
_MAX_SEGMENT = 256                     # WEB-INF/ 뒤에서 폴더 이름으로 읽는 글자 수
_MAX_TOPS = 200                        # 글 하나에서 모으는 폴더 수
_MARK = "WEB-INF/"
# 폴더 이름이 끝나는 글자. 경로 구분자, 따옴표, 괄호, 공백, 연산자다
_END = frozenset("/\"'<>`,;=()[]{}|\\ \t\r\n?#*+%:&")
NOT_KEPT = frozenset({"jsp", "classes", "lib"})     # 이 폴더는 근거가 되지 않는다


@dataclass
class WebinfRefs:
    """프로젝트 코드가 가리키는 WEB-INF 폴더와 근거 파일을 담는 클래스."""
    tops: dict[str, list[str]] = field(default_factory=dict)    # 폴더 이름: 가리킨 파일(처음 본 순서)
    runtime: list[str] = field(default_factory=list)            # /WEB-INF/에서 끝나는 문자열을 가진 java 파일
    incomplete: bool = False                                    # 상한에 걸려 끝까지 읽지 못했다

    def add(self, top: str, where: str) -> None:
        """폴더와 그 폴더를 가리킨 파일을 기록한다. 같은 파일은 한 번만 기록한다."""
        files = self.tops.setdefault(top, [])
        if where not in files:
            files.append(where)


def webinf_tops(text: str, *, literal: bool) -> tuple[set[str], bool]:
    """글에서 ``WEB-INF/`` 바로 아래 폴더 이름의 집합과, 글이 ``WEB-INF/``에서 끝나는지를 반환한다.
    ``literal``이 참이면 java 문자열 하나로 보고 맨 앞의 ``WEB-INF/``도 센다. 거짓이면 앞에 ``/``가 있어야 한다.

    A name is the text after the mark up to the next `_END` character (``/WEB-INF/pages/a.jsp`` and
    ``"/WEB-INF/pages"`` both give ``pages``); ``.`` / ``..`` / empty names are no names. The run-time flag is set
    only for a literal whose text ends right after ``WEB-INF/`` or after ``WEB-INF`` at its start or after a
    ``/`` (``"/WEB-INF"``)."""
    tops: set[str] = set()
    runtime = False
    n = len(text)
    i = text.find(_MARK)
    while i >= 0 and len(tops) < _MAX_TOPS:
        j = i + len(_MARK)
        k = j
        while k < n and k - j < _MAX_SEGMENT and text[k] not in _END:
            k += 1
        if (i > 0 and text[i - 1] == "/") or (literal and i == 0):
            seg = text[j:k]
            if seg and seg not in (".", ".."):
                tops.add(seg)
            elif literal and j == n:
                runtime = True
        i = text.find(_MARK, max(k, j))
    # 문자열이 /WEB-INF로 끝나면(뒤에 / 없이) 실행 중에 경로를 잇는다
    if literal and text.endswith("WEB-INF") and (len(text) == 7 or text[-8] == "/"):
        runtime = True
    return tops, runtime


@dataclass
class KeepReasons:
    """WEB-INF 아래 JSP의 자리를 지키는 이유를 담는 클래스. 경로는 모두 as-is 경로다."""
    libs: list[str] = field(default_factory=list)       # WEB-INF 경로를 가리키는 라이브러리 설정 파일
    targets: list[str] = field(default_factory=list)    # 프로젝트 코드가 가리키는 /WEB-INF/<이름>
    files: list[str] = field(default_factory=list)      # 그렇게 가리키는 프로젝트 파일
    runtime: list[str] = field(default_factory=list)    # /WEB-INF/에서 끝나는 문자열을 가진 java 파일

    @property
    def found(self) -> bool:
        """JSP를 원래 WEB-INF 경로에 둬야 할 이유가 하나라도 있으면 True를 반환한다. False면 표준 폴더로 옮겨도 된다."""
        return bool(self.libs or self.files or self.runtime)


def keep_line(n: int, front: str, r: KeepReasons) -> str:
    """WEB-INF 아래 JSP의 자리를 지켰다는 안내 줄을 반환한다. 이유마다 경로를 세 개까지 쓴다.

    The Korean pattern in `sbmig/report/i18n.py` depends on this exact wording."""
    parts: list[str] = []
    if r.libs:
        many = len(r.libs) > 1
        parts.append(f"the library configuration file{'s' if many else ''} {listed(r.libs)} name{'' if many else 's'} "
                     "a path there")
    if r.files:
        parts.append(f"the project's own code points into {listed(r.targets)} ({listed(r.files)})")
    if r.runtime:
        parts.append(f"the project's code builds a path under /WEB-INF/ at run time ({listed(r.runtime)})")
    return (f"{n} JSP(s) under /WEB-INF/ keep the web paths they had in {front} and were not moved to /WEB-INF/jsp/: "
            + "; ".join(parts))


def is_test_source(rel: str) -> bool:
    """Maven의 테스트 소스(``src/test/java/``, ``src/test/resources/`` 안의 파일)면 True를 반환한다. 테스트 소스는 근거가 아니다."""
    r = f"/{rel}"
    return "/src/test/java/" in r or "/src/test/resources/" in r


def _read(path: Path, cap: int) -> str | None:
    """파일 앞부분을 UTF-8로 읽어 반환한다. 읽지 못하면 None을 반환한다."""
    try:
        with open(path, "rb") as fp:
            return fp.read(cap).decode("utf-8", errors="replace")
    except OSError:
        return None


def scan(java: Iterable[tuple[str, Path]], pages: Iterable[tuple[str, Path]],
         web_xmls: Iterable[tuple[str, Path]]) -> WebinfRefs:
    """java 소스, JSP / 태그 파일, web.xml에서 WEB-INF 폴더를 가리키는 경로를 찾아 반환한다.
    인자는 (보고서에 쓸 경로, 파일) 쌍이다. 예외를 던지지 않는다.

    `pages` entries that are no JSP / tag file (by extension) are skipped. Caps: `MAX_FILES` per kind,
    `MAX_TOTAL_BYTES` overall; hitting one sets `incomplete` (what was read still counts)."""
    out = WebinfRefs()
    budget = [MAX_TOTAL_BYTES]

    def read(path: Path, cap: int) -> str | None:
        if budget[0] <= 0:
            out.incomplete = True
            return None
        text = _read(path, min(cap, budget[0]))
        if text is not None:
            budget[0] -= len(text)
        return text

    try:
        for count, (where, path) in enumerate(java):
            if count >= MAX_FILES:
                out.incomplete = True
                break
            text = read(path, MAX_JAVA_BYTES)
            if not text or "WEB-INF" not in text:
                continue
            runtime = False
            for lit in java_string_literals(text):
                if "WEB-INF" not in lit:
                    continue
                tops, rt = webinf_tops(lit, literal=True)
                runtime = runtime or rt
                for t in sorted(tops):
                    out.add(t, where)
            if runtime and where not in out.runtime:
                out.runtime.append(where)
        count = 0
        for where, path in pages:
            if not path.name.lower().endswith(PAGE_EXT):
                continue
            count += 1
            if count > MAX_FILES:
                out.incomplete = True
                break
            text = read(path, MAX_PAGE_BYTES)
            if not text or _MARK not in text:
                continue
            for t in sorted(webinf_tops(text, literal=False)[0]):
                out.add(t, where)
        from sbmig.analyze.webxml import parse_web_xml

        for where, path in web_xmls:
            text = read(path, MAX_WEBXML_BYTES)
            if not text or _MARK not in text:
                continue
            model = parse_web_xml(text, where)
            values = [*model.context_params.values()]
            for s in model.servlets:
                values += s.init_params.values()
            for f in model.filters:
                values += f.init_params.values()
            for v in values:
                for t in sorted(webinf_tops((v or "").strip(), literal=True)[0]):
                    out.add(t, where)
    except Exception as e:  # noqa: BLE001
        # 찾다가 실패하면 찾은 데까지만 쓴다. 재구성을 멈추지 않는다
        log.warning("WEB-INF path scan stopped: %s", e)
        out.incomplete = True
    return out


def listed(files: list[str], shown: int = 3) -> str:
    """인수인계 줄에 넣을 파일 목록을 만든다. 줄이 길어지지 않게 앞의 ``shown``개만 이름을 쓰고 나머지는 개수로 쓴다."""
    head = ", ".join(f"`{f}`" for f in files[:shown])
    return head + (f" and {len(files) - shown} more" if len(files) > shown else "")
