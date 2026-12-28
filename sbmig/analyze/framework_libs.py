"""사내 프레임워크가 직접 쓰는 라이브러리를 프레임워크 실행에서 어떻게 알릴지 정하는 모듈.
프로젝트가 Spring에서 없어진 그 라이브러리의 연결 클래스를 직접 쓰는 파일도 찾는다.

Contract: docs/INTERFACES.md "v2.1z-eb". Which libraries the framework runs on is the setting
``framework.runs_on``: library names of `sbmig.analyze.libraries.LIBRARY_RULES`, default ``[ehcache2]``. A name
that is not such a library changes nothing and is logged once as a warning; an advisory id is not a library
name. This module only knows how to word them (``LIBRARIES``; a known library without wording gets the generic
line and the generic fix-prompt section). In a framework run (``profile.framework`` found: the reduced scope and
the upgrade; a converted run, ``way`` = ``convert``, is a general migration and not one):

- ``split_findings`` takes the advisories of those libraries out of the run's findings, so no reader (both
  reports, the hand-over, the page, the plan notes, the fix-loop hints, ``sbmig analyze``) tells the requester
  to replace them;
- ``framework_lines`` writes ONE English hand-over line per such library at the end of the run, from the final
  tree: the library stays, and, when the project itself names Spring's removed adapter package (a Java reference
  outside comments and strings, or a ``<bean class>`` of a Spring XML file), the files and what to do; when not
  every file could be checked (a cap, a file over the size cap or unreadable, an unreadable tree, an upgrade
  that stopped, an error inside the scan) the line says so; a file over the size cap is searched as bytes and
  counts as unchecked only when it holds the package name; a folder the workspace listing cannot list is not
  seen (a limit); after an upgrade that stopped midway the line says the files were checked as it left them;
  `sbmig.report.i18n` has its Korean pattern;
- ``framework_note_body`` replaces the ``## fix-loop: <name>`` section of a knowledge note in the fix prompt and
  drops the clauses of other lines that name the library's group.

An empty ``framework.runs_on`` or a run that is not a framework run changes nothing. Files are hostile input:
links and non-regular files are not read, files over the XML cap are not read, XML (first) and Java each have
their own budget of ``MAX_FILES`` files and ``MAX_BYTES`` bytes, Spring XML is read by the upgrade's scanner
(`sbmig.fwupgrade.contextxml`: no entity, no DTD, comments are not elements), Java by
`sbmig.analyze.struts1.java_code_view` (comments and strings blanked). A file that cannot be read is not evidence.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

log = logging.getLogger("sbmig.analyze.framework_libs")

MAX_FILES = 4000                    # 한 종류(XML, Java)의 검사에서 읽는 파일 수의 상한
MAX_BYTES = 64 * 1024 * 1024        # 한 종류(XML, Java)의 검사에서 읽는 바이트의 상한
MAX_SHOWN = 5                       # 문장에 보여 주는 파일 수(종류마다)


@dataclass(frozen=True)
class KeptLibrary:
    """프레임워크가 쓰는 라이브러리 하나를 문장에 쓸 때 필요한 이름을 담는 클래스.

    ``adapter`` is Spring's own package for the library that Spring 6 removed (empty = none); ``fix_note`` is the
    English section the fix prompt gets instead of the note's ``## fix-loop: <name>`` section (empty = the
    generic section, ``generic_fix_note``)."""
    name: str
    label: str
    group: str = ""
    role: str = ""
    adapter: str = ""
    adapter_classes: tuple[str, ...] = ()
    fix_note: str = ""


LIBRARIES: dict[str, KeptLibrary] = {
    "ehcache2": KeptLibrary(
        name="ehcache2", label="Ehcache 2", group="net.sf.ehcache", role="cache manager",
        adapter="org.springframework.cache.ehcache",
        adapter_classes=("EhCacheCacheManager", "EhCacheManagerFactoryBean"),
        fix_note=(
            "## fix-loop: ehcache2 (framework project)\n"
            "The framework's own cache manager runs on Ehcache 2 (`net.sf.ehcache`): keep that dependency, its "
            "version and every ehcache.xml exactly as they are, and add no Ehcache 3, JCache or Caffeine dependency.\n"
            "- `package org.springframework.cache.ehcache does not exist`: Spring 6 removed only Spring's adapter "
            "classes (EhCacheCacheManager, EhCacheManagerFactoryBean). The smallest change that compiles: in the "
            "project's own class, drop that import and the code that builds the adapter; where the project still "
            "needs a Spring `CacheManager` bean, write a small one in the project over `net.sf.ehcache.CacheManager`, "
            "or remove the bean when nothing uses it.")),
}


def generic_fix_note(name: str) -> str:
    """따로 준비한 설명이 없는 라이브러리에 쓰는 수정 프롬프트 절을 영어로 만든다.
    프레임워크가 이 라이브러리 위에서 동작하므로 LLM이 빌드 오류를 고칠 때 지우거나 바꾸지 말라고 알린다."""
    return (f"## fix-loop: {name} (framework project)\n"
            f"The framework itself runs on this library ({name}): keep its dependency and its configuration exactly "
            "as they are; do not replace or remove it.")


# ---------------------------------------------------------------------------
# 프레임워크 실행과 설정
# ---------------------------------------------------------------------------
_WARNED: set[str] = set()


def known_libraries() -> frozenset[str]:
    """sbmig가 아는 라이브러리 이름(``LIBRARY_RULES``의 이름)을 반환한다.
    ``framework.runs_on`` 설정에 잘못 쓴 이름이 있는지 확인할 때 쓴다."""
    from sbmig.analyze.libraries import LIBRARY_RULES
    return frozenset(r.name for r in LIBRARY_RULES)


def framework_run(profile: Any) -> bool:
    """프레임워크 아티팩트를 찾은 실행(줄인 범위, 업그레이드)이면 True를 반환한다.
    사내 규정으로 전환한 실행은 라이브러리가 프레임워크를 가져와도 프레임워크 실행이 아니다."""
    use = getattr(profile, "framework", None)
    return use is not None and bool(getattr(use, "found", False)) and getattr(use, "way", "") != "convert"


def runs_on(cfg: Any) -> list[str]:
    """``framework.runs_on``에서 sbmig가 아는 라이브러리 이름만 반환한다. 모르는 이름은 경고를 한 번 남기고 뺀다."""
    names = getattr(getattr(cfg, "framework", None), "runs_on", None) or []
    known = known_libraries()
    out: list[str] = []
    for n in names:
        name = str(n or "").strip()
        if not name or name in out:
            continue
        if name not in known:
            if name not in _WARNED:
                _WARNED.add(name)
                log.warning("framework.runs_on: '%s' is not a library name sbmig knows; it changes nothing", name)
            continue
        out.append(name)
    return out


def conversion_configured(cfg: Any) -> bool:
    """설정한 처리 방법이 사내 규정 전환이고 이 설정으로 쓸 수 있으면 True를 반환한다. 전환한 실행은 일반 권고를 그대로 보여 준다."""
    try:
        return str(cfg.framework.mode) == "convert" and bool(cfg.convert.available() and cfg.framework.display_name())
    except Exception:  # noqa: BLE001 - 읽지 못한 설정은 전환하지 않는 것으로 본다
        return False


def kept_names(profile: Any, cfg: Any) -> list[str]:
    """이 실행에서 바꾸거나 지우면 안 되는 라이브러리 이름을 반환한다. 사내 프레임워크가 필요로 하는 라이브러리다.
    인수인계 안내와 수정 프롬프트가 이 이름을 보고 교체하라는 일반 안내를 하지 않는다.
    빈 목록이면 모든 라이브러리에 일반 안내를 그대로 쓴다. 프레임워크 실행이 아니거나 설정에 지정한 이름이 없는 경우다."""
    return runs_on(cfg) if framework_run(profile) else []


def split_findings(findings: Iterable[Any], profile: Any, cfg: Any) -> tuple[list[Any], list[Any]]:
    """권고 목록을 (보여 줄 권고, 프레임워크가 쓰는 라이브러리라 빼는 권고)로 나눈다. 순서는 그대로다.
    라이브러리 이름으로만 맞춘다. 프레임워크 실행이 아니거나 설정이 비어 있으면 모든 권고를 보여 준다."""
    items = list(findings or [])
    keep = set(kept_names(profile, cfg))
    if not keep:
        return items, []
    kept = [f for f in items if getattr(f, "library", None) in keep]
    return [f for f in items if f not in kept], kept


def library_used(profile: Any, name: str) -> bool:
    """분석기가 이 라이브러리를 찾았으면 True를 반환한다."""
    return any(getattr(u, "name", None) == name for u in getattr(profile, "libraries", None) or [])


# ---------------------------------------------------------------------------
# 프로젝트가 연결 클래스를 쓰는 파일
# ---------------------------------------------------------------------------
@dataclass
class AdapterUse:
    """연결 클래스 패키지를 쓰는 프로젝트 파일 목록. 모든 파일을 확인하지 못했으면 ``incomplete``에 이유가 있다."""
    java: list[str] = field(default_factory=list)
    xml: list[str] = field(default_factory=list)
    incomplete: str = ""

    @property
    def found(self) -> bool:
        """Spring 어댑터 패키지를 쓰는 파일을 하나라도 찾았으면 True를 반환한다."""
        return bool(self.java or self.xml)


class _Budget:
    """검사 한 번에 읽을 수 있는 파일 수와 바이트의 남은 양을 세는 클래스.
    큰 프로젝트에서 검사가 끝없이 길어지지 않게 한다. ``over``는 어느 상한에 걸렸는지다."""

    def __init__(self, files: int, nbytes: int) -> None:
        self.files = files
        self.bytes = nbytes
        self.over = ""

    def take(self, size: int) -> bool:
        """``size`` 바이트 파일 하나를 읽어도 되면 남은 양에서 빼고 True를 반환한다.
        상한을 넘으면 ``over``에 이유를 남기고 False를 반환한다. 이때 호출하는 쪽은 그 파일을 읽지 않는다."""
        if self.files <= 0:
            self.over = "file-cap"
            return False
        if size > self.bytes:
            self.over = "byte-cap"
            return False
        self.files -= 1
        self.bytes -= size
        return True


def _root(ws: Any) -> Optional[Path]:
    root = getattr(ws, "root", None)
    return Path(root) if root is not None else None


CHUNK = 1024 * 1024                 # 크기 상한을 넘는 파일을 나눠 읽는 단위


def _holds(path: Path, needle: bytes, chunk: int = 0) -> Optional[bool]:
    """파일의 바이트에 ``needle``이 있는지 나눠 읽으며 찾는다. 경계에 걸친 이름도 찾는다. 읽지 못하면 None이다.
    링크와 일반 파일이 아닌 것은 열지 않는다."""
    import stat as _stat
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        if not _stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=True) as fh:
            fd = -1
            tail = b""
            while True:
                block = fh.read(chunk or CHUNK)
                if not block:
                    return False
                if needle in tail + block:
                    return True
                tail = (tail + block)[-(len(needle) - 1):] if len(needle) > 1 else b""
    except OSError:
        return None
    finally:
        if fd >= 0:
            os.close(fd)


def _read(ws: Any, rel: str, budget: _Budget, misses: list[str], needle: bytes = b"") -> Optional[bytes]:
    """프로젝트 파일을 상한 안에서 읽는다. 링크와 일반 파일이 아닌 것은 읽지 않는다.
    읽지 못한 파일과 예산을 넘긴 파일은 ``misses``에 이유를 남기고 None을 반환한다.
    크기 상한을 넘는 파일은 바이트에서 ``needle``을 찾고, 있을 때만 확인하지 못한 파일로 남긴다(근거로 보지는 않는다)."""
    from sbmig.fwupgrade.contextxml import read_xml_bytes
    root = _root(ws)
    if root is None or budget.over:
        return None
    path = root / rel
    try:
        size = path.lstat().st_size
    except OSError:
        misses.append("cannot-read")
        return None
    if not budget.take(size):
        return None
    data, problem = read_xml_bytes(path, None)
    if data is None and problem == "cannot-read":
        misses.append(problem)
    elif data is None and problem == "too-large":
        held = _holds(path, needle) if needle else True
        if held is None:
            misses.append("cannot-read")
        elif held:
            misses.append("too-large")
    return data


def _candidates(ws: Any, pattern: str) -> list[str]:
    """빌드에 들어가는 프로젝트 파일 가운데 이름이 ``pattern``에 맞는 것을 반환한다. 빌드 밖에 남긴 파일과 pom은 뺀다."""
    from sbmig.analyze.source_scanner import project_files
    rels = project_files(ws, pattern)
    is_outside = getattr(ws, "is_outside_build", None)
    out: list[str] = []
    for rel in rels:
        if pattern == "*.xml" and rel.rsplit("/", 1)[-1] == "pom.xml":
            continue
        if callable(is_outside) and is_outside(rel):
            continue
        out.append(rel)
    return sorted(out)


def _java_names(data: bytes, package: str) -> bool:
    """Java 파일이 ``package``의 클래스를 코드에서 쓰면 True를 반환한다. 주석과 문자열에 나온 이름은 세지 않는다."""
    from sbmig.analyze.struts1 import java_code_view
    if package.encode("ascii") not in data:
        return False
    view = java_code_view(data.decode("latin-1"))
    return re.search(r"(?<![\w.])" + re.escape(package).replace(r"\.", r"\s*\.\s*") + r"\s*[.;*]", view) is not None


def _xml_names(data: bytes, rel: str, package: str) -> bool:
    """Spring XML이 ``package``의 클래스를 Bean으로 등록하면 True를 반환한다.
    이름만 나오고 Bean 클래스가 아니거나 Spring 설정으로 읽을 수 없는 XML이면 False다."""
    from sbmig.fwupgrade.contextxml import all_bean_classes, read_context
    if package.encode("ascii") not in data:
        return False
    cf = read_context(data, rel, None)
    if not getattr(cf, "ok", False):
        return False
    return any(c == package or c.startswith(package + ".") for c in all_bean_classes(cf))


def adapter_uses(ws: Any, package: str, *, max_files: int = MAX_FILES, max_bytes: int = MAX_BYTES) -> AdapterUse:
    """``package``를 쓰는 프로젝트의 Spring XML 파일과 Java 파일을 찾는다. 예외를 던지지 않는다.
    XML을 먼저 보고, XML과 Java는 따로 예산을 쓴다. XML은 Spring ``<beans>`` 파일의 Bean 클래스만,
    Java는 주석과 문자열 밖의 이름만 근거로 본다. 모든 파일을 확인하지 못했으면 ``incomplete``에 이유를 남긴다."""
    out = AdapterUse()
    if not package:
        return out
    root = _root(ws)
    try:
        if root is None or not root.is_dir() or not os.access(root, os.R_OK | os.X_OK):
            out.incomplete = "unreadable-tree"
            return out
        os.listdir(root)
    except OSError:
        out.incomplete = "unreadable-tree"
        return out
    reasons: list[str] = []
    for kind, pattern, check in ((out.xml, "*.xml", lambda d, r: _xml_names(d, r, package)),
                                 (out.java, "*.java", lambda d, r: _java_names(d, package))):
        budget = _Budget(max_files, max_bytes)
        try:
            for rel in _candidates(ws, pattern):
                data = _read(ws, rel, budget, reasons, package.encode("ascii"))
                if budget.over:
                    break
                if data is not None and check(data, rel):
                    kind.append(rel)
        except Exception as e:  # noqa: BLE001 - 검사가 실행을 멈추면 안 된다
            log.warning("adapter scan of %s stopped: %s: %s", pattern, type(e).__name__, e)
            reasons.append(f"error:{type(e).__name__}")
        if budget.over:
            reasons.append(budget.over)
    out.incomplete = ",".join(dict.fromkeys(reasons))
    return out


# ---------------------------------------------------------------------------
# 인수인계 문장(영어. 한국어는 sbmig.report.i18n)
# ---------------------------------------------------------------------------
STAYS = " stays as it is: "
ADAPTER_HEAD = ". Spring 6 removed its adapter package "
JAVA_PART = "Java, does not compile on Spring 6+: "
XML_PART = "Spring XML bean class, the application does not start: "
TODO = ". Replace the project's own beans of that package; only those beans change"
NOT_ALL = ". Not every file of the project could be checked for that package"
STOPPED = ". The upgrade stopped midway, so the files were checked as it left them"
UPGRADE_STOPPED = "upgrade-stopped"           # 업그레이드가 중간에 멈춘 실행. 파일은 멈춘 상태 그대로 확인한다
_KEPT_LINE_RE = re.compile(r"^[^`]+?(?: \(`[^`]+`\))? stays as it is: the .+? framework(?:'s [a-z ]+)? runs on it")


def is_kept_line(line: str) -> bool:
    """``kept_line``이 만든 인수인계 줄이면 True를 반환한다. 보고서가 권고 항목 옆에 두는 데 쓴다."""
    return bool(_KEPT_LINE_RE.match(" ".join(str(line or "").split())))


def _span(text: str) -> str:
    from sbmig.analyze.struts1 import code_span
    return code_span(text)


def _files(paths: list[str]) -> str:
    """안내 문장에 넣을 파일 목록을 만든다. 앞의 몇 개만 보여 주고 나머지는 ``(+N more)``로 줄인다."""
    shown = ", ".join(_span(p) for p in paths[:MAX_SHOWN])
    more = len(paths) - MAX_SHOWN
    return shown + (f" (+{more} more)" if more > 0 else "")


def library_of(name: str) -> KeptLibrary:
    """라이브러리 이름의 문장용 정보를 반환한다. 문장 정보가 없는 이름이면 이름만 담는다."""
    return LIBRARIES.get(name) or KeptLibrary(name=name, label=name)


def kept_line(lib: KeptLibrary, framework_name: str, uses: Optional[AdapterUse] = None) -> str:
    """그대로 둘 라이브러리의 인수인계 줄을 영어로 만든다.
    연결 클래스를 쓰는 파일이 있으면 파일과 할 일을 붙이고, 모든 파일을 확인하지 못했으면 그 사실을 붙인다."""
    who = f"the {framework_name} framework" if str(framework_name or "").strip() else "the in-house framework"
    head = lib.label + (f" (`{lib.group}`)" if lib.group else "") + STAYS
    head += f"{who}'s {lib.role} runs on it" if lib.role else f"{who} runs on it"
    if uses is None or not lib.adapter:
        return head
    reasons = [x for x in uses.incomplete.split(",") if x]
    tail = (STOPPED if UPGRADE_STOPPED in reasons else "") + \
        (NOT_ALL if any(x != UPGRADE_STOPPED for x in reasons) else "")
    if not uses.found:
        return head + (f"{ADAPTER_HEAD}`{lib.adapter}`{tail}" if tail else "")
    parts = []
    if uses.java:
        parts.append(JAVA_PART + _files(uses.java))
    if uses.xml:
        parts.append(XML_PART + _files(uses.xml))
    classes = f" ({', '.join(lib.adapter_classes)})" if lib.adapter_classes else ""
    return f"{head}{ADAPTER_HEAD}`{lib.adapter}`{classes}, which the project names itself: {'; '.join(parts)}{TODO}{tail}"


def framework_lines(ws: Any, profile: Any, cfg: Any, *, incomplete: str = "") -> tuple[list[str], list[dict]]:
    """프레임워크 실행의 인수인계 줄과 저널 기록을 만든다. 최종 트리에서 읽는다. 예외를 던지지 않는다.
    분석기가 라이브러리를 찾았거나 프로젝트가 연결 클래스를 쓰는 라이브러리만 줄을 만든다.
    ``incomplete``는 최종 트리를 다 믿을 수 없는 이유다(업그레이드가 중간에 멈춘 실행)."""
    lines: list[str] = []
    records: list[dict] = []
    name = str(getattr(getattr(profile, "framework", None), "name", "") or "")
    for lib_name in kept_names(profile, cfg):
        lib = library_of(lib_name)
        uses = adapter_uses(ws, lib.adapter) if lib.adapter else AdapterUse()
        if incomplete and lib.adapter:
            uses.incomplete = ",".join(x for x in (incomplete, uses.incomplete) if x)
        if not (library_used(profile, lib_name) or uses.found):
            continue
        line = kept_line(lib, name, uses)
        if line not in lines:
            lines.append(line)
        records.append({"library": lib_name, "java": len(uses.java), "xml": len(uses.xml),
                        "incomplete": uses.incomplete})
    return lines, records


# ---------------------------------------------------------------------------
# 수정 프롬프트의 노트
# ---------------------------------------------------------------------------
_HEADING_RE = re.compile(r"^#{1,6}\s")


def _without_group(line: str, groups: list[str]) -> Optional[str]:
    """줄에서 그룹 이름을 말하는 ``;`` 절만 뺀 줄을 반환한다. 남는 절이 없으면 None이다."""
    if not any(g in line for g in groups):
        return line
    clauses = line.split("; ")
    keep = [c for c in clauses if not any(g in c for g in groups)]
    if not keep or not "".join(keep).strip(" -*"):
        return None
    text = "; ".join(keep)
    if line.rstrip().endswith(".") and not text.rstrip().endswith("."):
        text = text.rstrip() + "."
    return text


def framework_note_body(body: str, names: Iterable[str]) -> str:
    """프레임워크 실행의 수정 프롬프트에 넣을 노트 본문을 만든다.
    그대로 둘 라이브러리의 ``## fix-loop: <이름>`` 절을 프레임워크용 절로 바꾸고, 다른 줄에서 그 라이브러리의 그룹을 말하는 절은 뺀다.
    바꿀 것이 없으면 본문을 그대로 반환한다."""
    libs = [library_of(n) for n in dict.fromkeys(names)]
    if not libs or not body:
        return body
    groups = [lib.group for lib in libs if lib.group]
    out: list[str] = []
    skipping = False
    for line in body.split("\n"):
        head = line.strip()
        if _HEADING_RE.match(head):
            skipping = False
            hit = next((lib for lib in libs if head.lstrip("#").strip() == f"fix-loop: {lib.name}"), None)
            if hit is not None:
                skipping = True
                out.extend([*(hit.fix_note or generic_fix_note(hit.name)).split("\n"), ""])
                continue
        if skipping:
            continue
        kept = _without_group(line, groups) if groups else line
        if kept is not None:
            out.append(kept)
    return "\n".join(out)
