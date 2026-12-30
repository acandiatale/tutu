"""프로젝트 안의 jar 가운데 예전 javax API로 컴파일되어 Jakarta를 지원하지 않는 것을 찾는 모듈.
최종 빌드에 남은 오류가 어느 jar에서 생겼는지도 함께 판단한다.

Two strengths. `build_error`: a remaining error involves a class of the jar, and that class or a supertype in the same jar
refers to a moved package. `loaded`: no error was traced to the jar, but one of its classes extends or implements a moved
type. A jar that only refers to a moved package is not named. A jar that could not be read completely is recorded with the
reason and never called javax-only. Reads bounded, no Maven, no network. Contract: docs/INTERFACES.md "v2.1z-gl"."""
from __future__ import annotations

import hashlib
import io
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from sbmig.core.ee_packages import moved_package
from sbmig.core.models import BuildError, JavaxOnlyJar

log = logging.getLogger(__name__)

__all__ = ["find_javax_jars", "jakarta_run", "scan_jar", "JarScan"]

SCAN_SECONDS = 20.0                     # jar를 모두 읽는 데 쓰는 시간의 상한
MAX_JARS = 400
MAX_ENTRIES = 50_000
MAX_READ_BYTES = 1024 * 1024 * 1024     # 압축을 풀어 읽는 바이트의 합 상한
MAX_ERRORS = 2_000
SHOWN_CLASSES = 5
SHOWN_PLACES = 50

# 다른 원인으로 생기는 오류. 줄에 jar의 클래스가 있어도 그 jar가 Jakarta를 지원하지 않아서 생긴 것으로 보지 않는다
_OTHER_CAUSE_RE = re.compile(r"package [\w.$]+ does not exist|cannot find symbol|cannot be resolved")
_OVERRIDE_RE = re.compile(r"does not override or implement a method from a supertype")
_EE_NAME_RE = re.compile(r"(?<![\w$.])(?:javax|jakarta)\.[a-z]")
_FQ_RE = re.compile(r"(?<![\w$.])((?:[a-z_][\w$]*\.)+[A-Z][\w$]*(?:\.[A-Z][\w$]*)*)")
_SIMPLE_RE = re.compile(r"(?<![\w$.])([A-Z][\w$]*)")
_WORD_RE = re.compile(r"(?<![\w$])([A-Za-z_$][\w$]*)")
_DECL_RE = re.compile(r"(?<![\w$])([A-Z][\w$]*)(?:<[^;(){}]{0,200}>)?(?:\[\])?[ \t]{1,20}([a-z_$][\w$]*)[ \t]{0,20}(?=[;=,):])")
_HEAD_RE = re.compile(r"(?<![\w$])(?:extends|implements)\s{1,20}([^{;()]{1,1000})")
_IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+([\w.]+(?:\.\*)?)[ \t]*;", re.MULTILINE)
_PACKAGE_RE = re.compile(r"^[ \t]*package[ \t]+([\w.]+)[ \t]*;", re.MULTILINE)


@dataclass
class _Class:
    supers: tuple[str, ...]
    moved: frozenset[str]               # 이 클래스가 참조하는 옮겨진 타입
    extends: frozenset[str]             # 그중 상위 타입으로 쓰는 것


@dataclass
class JarScan:
    """jar 하나를 읽은 결과를 담는 클래스. ``unread``에 이유가 있으면 끝까지 읽지 못한 것이다."""
    path: str
    classes: dict[str, _Class] = field(default_factory=dict)      # 내부 이름(a/b/C$D)마다
    names: dict[str, str] = field(default_factory=dict)           # 소스의 표기(a.b.C.D)에서 내부 이름으로
    jakarta: bool = False
    unread: str = ""

    @property
    def javax_only(self) -> bool:
        """끝까지 읽었고, 옮겨진 javax 타입을 참조하면서 jakarta 타입은 참조하지 않으면 True를 반환한다."""
        return not self.unread and not self.jakarta and any(c.moved for c in self.classes.values())

    def closure(self, name: str) -> list[str]:
        """클래스와, 같은 jar 안에 있는 그 상위 타입들을 반환한다."""
        out, todo = [], [name]
        seen: set[str] = set()
        while todo:
            n = todo.pop()
            if n in seen or n not in self.classes:
                continue
            seen.add(n)
            out.append(n)
            todo += self.classes[n].supers
        return out


def scan_jar(data: bytes, path: str, *, deadline: float | None = None, budget: int = MAX_READ_BYTES) -> tuple[JarScan, int]:
    """jar의 내용을 읽어 클래스마다 참조하는 옮겨진 타입을 모은다. (결과, 압축을 풀어 읽은 바이트)를 반환한다.
    API 자신의 클래스(``javax/`` 아래)는 세지 않는다. 읽지 못한 클래스가 하나라도 있으면 ``unread``에 이유를 남긴다."""
    from sbmig.analyze.packaged import ArchiveError, Caps, _open_zip, _Reader
    from sbmig.build.class_provider import MAX_CLASS_BYTES, MAX_JAR_BYTES, class_references
    scan = JarScan(path=path)
    caps = Caps(archive_bytes=MAX_JAR_BYTES, entry_bytes=MAX_CLASS_BYTES, entries=MAX_ENTRIES,
                total_read_bytes=budget, deadline=deadline)
    try:
        zf = _open_zip(io.BytesIO(data), len(data), caps, "jar")
    except ArchiveError as e:
        scan.unread = str(e)[:200]
        return scan, 0
    reader = _Reader(caps)
    with zf:
        for info in zf.infolist():
            n = info.filename
            if not n.endswith(".class") or n.startswith(("META-INF/", "javax/")) or n.endswith("module-info.class"):
                continue
            _sha, _size, body = reader.read(zf, info, keep=True)
            if body is None:
                scan.unread = reader.last_unread or "an unreadable entry"
                break
            got = class_references(body)
            if got is None:
                scan.unread = "a class file that cannot be read"
                break
            supers, refs = got
            moved = frozenset(r for r in refs if moved_package(r))
            name = n[:-len(".class")]
            # WAR처럼 접두 폴더가 있는 항목은 이름이 달라 소스의 클래스와 맞지 않을 뿐이다
            scan.classes[name] = _Class(tuple(supers), moved, frozenset(s for s in supers if s in moved))
            scan.names.setdefault(name.replace("/", ".").replace("$", "."), name)
            scan.jakarta = scan.jakarta or any(r.startswith("jakarta/") for r in refs)
    return scan, caps.spent


# ------------------------------------------------------------------------------------------------ 읽을 jar 고르기
def _read_file(root: Path, rel: str) -> tuple[bytes | None, str]:
    """프로젝트 안의 파일을 읽어 (내용, 읽지 못한 이유)를 반환한다. 심볼릭 링크를 지나는 경로는 열지 않는다."""
    from sbmig.build.class_provider import MAX_JAR_BYTES
    at = root
    for part in PurePosixPath(rel).parts:
        at = at / part
        if part == ".." or at.is_symlink():
            return None, "a symbolic link"
    try:
        if not at.is_file():
            return None, "not a file"
        if at.stat().st_size > MAX_JAR_BYTES:
            return None, f"over the size cap of {MAX_JAR_BYTES} bytes"
        return at.read_bytes(), ""
    except OSError as e:
        return None, type(e).__name__


def _places(ws: Any) -> list[str]:
    """빌드가 읽거나 WAR에 넣는 jar의 경로를 반환한다. 최종 pom이 ``system`` scope로 선언한 것이 먼저다."""
    from sbmig.analyze.edges import system_dependencies
    from sbmig.analyze.pom_parser import parse_poms
    declared = [d.resolved for d in system_dependencies(ws, parse_poms(ws)[0])
                if d.inside and d.exists and d.resolved and d.resolved.lower().endswith(".jar")]
    packaged = [p for p in ws.glob("*.jar") if PurePosixPath(p).parent.parts[-2:] == ("WEB-INF", "lib")]
    return list(dict.fromkeys([*sorted(declared), *sorted(packaged)]))


def _is_framework(name: str, key: str, path: str, cfg: Any, profile: Any) -> bool:
    fwc = getattr(cfg, "framework", None)
    if fwc is not None and (fwc.matches_jar(name) or (key and fwc.matches_key(key))):
        return True
    ev = list(getattr(getattr(profile, "framework", None), "evidence", None) or [])
    return any(e.artifact in (key, name) or (e.source == "bundled" and e.where == path) for e in ev)


def _framework_classes(scan: JarScan, cfg: Any) -> bool:
    """클래스의 절반 이상이 설정에 적은 프레임워크 패키지에 있으면 True를 반환한다. 이름을 바꾼 프레임워크 jar를 거른다."""
    prefixes = tuple(str(p).strip().rstrip(".*").replace(".", "/") + "/"
                     for p in getattr(getattr(cfg, "convert", None), "framework_packages", None) or [] if str(p).strip(" .*"))
    return bool(prefixes) and 2 * sum(n.startswith(prefixes) for n in scan.classes) >= max(len(scan.classes), 1)


def _left_out(jar: Any) -> bool:
    """동봉 jar 목록에서 빌드가 쓰지 않기로 판단한 jar면 True를 반환한다. 대체된 것, 컨테이너가 주는 API, 쓰지 않는 것이다."""
    from sbmig.analyze.jar_coords import is_container_api, provided_scope
    note = str(getattr(jar, "note", "") or "")
    if "superseded" in note or "restructure: container" in note or "restructure: unused" in note:
        return True
    if jar.scope == "provided" or provided_scope(jar.group_id, jar.artifact_id) or is_container_api(jar.provides):
        return True
    return jar.used is False and "wired" not in note


def _scans(ws: Any, cfg: Any, profile: Any, replaced: Iterable[dict[str, Any]]) -> list[JarScan]:
    """이름을 댈 수 있는 jar를 읽어 반환한다. 프레임워크, 대체된 jar, 쓰지 않는 jar, 컨테이너 API는 뺀다."""
    root = Path(ws.root)
    inv = list(getattr(profile, "bundled_jars", None) or [])
    by_sha = {j.sha1: j for j in inv if j.sha1}
    by_path = {j.path: j for j in inv}
    gone_sha = {str(w.get("sha1") or "") for w in replaced} - {""}
    gone_path = {str(p) for w in replaced for p in [w.get("path"), *(w.get("files") or [])] if p}
    deadline = time.monotonic() + SCAN_SECONDS
    budget = MAX_READ_BYTES
    out: list[JarScan] = []
    seen: set[str] = set()
    for i, rel in enumerate(_places(ws)):
        name = PurePosixPath(rel).name
        if rel in gone_path or _is_framework(name, "", rel, cfg, profile):
            continue
        if i >= MAX_JARS or budget <= 0 or time.monotonic() >= deadline:
            out.append(JarScan(path=rel, unread="the limit of the scan was reached"))
            continue
        data, why = _read_file(root, rel)
        if data is None:
            out.append(JarScan(path=rel, unread=why))
            continue
        sha = hashlib.sha1(data).hexdigest()
        if sha in seen or sha in gone_sha:
            continue
        seen.add(sha)
        jar = by_sha.get(sha) or by_path.get(rel)
        if jar is not None and (_left_out(jar) or _is_framework(name, jar.key, jar.path, cfg, profile)):
            continue
        scan, spent = scan_jar(data, rel, deadline=deadline, budget=budget)
        budget -= spent
        if not _framework_classes(scan, cfg):
            out.append(scan)
    return out


# ------------------------------------------------------------------------------------------------ 오류와 jar 잇기
def _text_of(e: BuildError) -> str:
    raw = str(e.raw or "")
    if e.file:
        raw = raw.replace(e.file, "")
    return "\n".join(str(x) for x in (e.message, e.symbol, e.location, raw) if x)[:20_000]


class _Source:
    """자바 소스 하나에서 줄에 쓰인 타입 이름을 찾는 클래스. 파일은 한 번만 읽는다."""

    def __init__(self, text: str):
        self.lines = text.splitlines()
        imports = _IMPORT_RE.findall(text)
        self.explicit = {i.rsplit(".", 1)[-1]: i for i in imports if not i.endswith(".*")}
        self.wild = [i[:-2] for i in imports if i.endswith(".*")]
        m = _PACKAGE_RE.search(text)
        self.package = m.group(1) if m else ""
        self.types: dict[str, set[str]] = {}      # 변수 이름마다 선언에 쓰인 타입
        for t, var in _DECL_RE.findall(text):
            self.types.setdefault(var, set()).add(t)
        self.heads = {n for h in _HEAD_RE.findall(text) for n in _SIMPLE_RE.findall(h)}

    def names(self, line: int, override: bool) -> tuple[list[str], set[str]]:
        """``line``번째 줄의 (전체 이름, 단순 이름)을 반환한다. 줄에 쓰인 변수는 선언된 타입으로 바꾼다."""
        from sbmig.build.class_provider import _code_of
        code = _code_of(self.lines[line - 1]) if 0 < line <= len(self.lines) else ""
        simple = set(_SIMPLE_RE.findall(code))
        for w in _WORD_RE.findall(code):
            simple |= self.types.get(w, set())
        return _FQ_RE.findall(code), simple | (self.heads if override else set())

    def uses_jakarta(self, line: int) -> bool:
        """``line``번째 줄부터 여섯 줄 안에 jakarta 패키지의 타입이 쓰였으면 True를 반환한다."""
        words = {w for ln in self.lines[line - 1:line + 5] for w in _SIMPLE_RE.findall(ln[:2000])}
        return any(self.explicit.get(w, "").startswith("jakarta.") for w in words) \
            or (any(w.startswith("jakarta.") for w in self.wild) and bool(words - {"Override"} - set(self.explicit)))

    def candidates(self, simple: str, own: Any) -> list[str]:
        """단순 이름이 가리킬 수 있는 전체 이름을 반환한다. import가 먼저고, 같은 패키지의 프로젝트 클래스면 비어 있다."""
        fq = self.explicit.get(simple)
        if fq:
            return [fq]
        here = f"{self.package}.{simple}" if self.package else simple
        return [] if own(here) else [here, *(f"{w}.{simple}" for w in self.wild)]


def _source(ws: Any, rel: str, cache: dict[str, _Source | None]) -> _Source | None:
    from sbmig.build.class_provider import MAX_SOURCE_BYTES
    if rel not in cache:
        try:
            cache[rel] = _Source(ws.read(rel)[:MAX_SOURCE_BYTES])
        except Exception:  # noqa: BLE001 - 읽지 못한 소스의 오류는 메시지로만 판단한다
            cache[rel] = None
    return cache[rel]


def _involved(e: BuildError, scans: list[JarScan], ws: Any, own: Any,
              cache: dict[str, _Source | None]) -> list[tuple[JarScan, str]]:
    """오류가 쓰는 jar의 클래스 가운데 옮겨진 타입을 참조하는 것을 (jar, 내부 이름)으로 반환한다."""
    text = _text_of(e)
    if _OTHER_CAUSE_RE.search(str(e.message or "")):
        return []
    override = bool(_OVERRIDE_RE.search(text))
    names = _FQ_RE.findall(text)
    src = _source(ws, e.file, cache) if e.file and e.file.endswith(".java") else None
    if src is not None and e.line:
        full, simple = src.names(e.line, override)
        names += full + [c for s in sorted(simple) for c in src.candidates(s, own)]
    names = [n for n in dict.fromkeys(names) if not n.startswith(("java.", "javax.", "jakarta.")) and not own(n)]
    ee = bool(_EE_NAME_RE.search(text))
    words = set(_WORD_RE.findall(text))
    if override:                                  # 메시지에 타입이 없다. 바로 아래의 메서드 선언이 jakarta 타입을 쓰는지 본다
        ee = src is not None and bool(e.line) and src.uses_jakarta(e.line or 0)
    out: list[tuple[JarScan, str]] = []
    for s in scans:
        for n in names:
            internal = s.names.get(n)
            if internal is None:
                continue
            moved = {m for c in s.closure(internal) for m in s.classes[c].moved}
            simple_moved = {m.rsplit("/", 1)[-1].rsplit("$", 1)[-1] for m in moved}
            if moved and (ee or (not override and simple_moved & words)):
                out.append((s, internal))
    return out


def _packages(types: Iterable[str]) -> list[str]:
    return sorted({p for p in map(moved_package, types) if p})


def _dotted(names: Iterable[str]) -> list[str]:
    return [n.replace("/", ".") for n in sorted(set(names))][:SHOWN_CLASSES]


def find_javax_jars(ws: Any, cfg: Any, profile: Any, errors: list[BuildError],
                    replaced: Iterable[dict[str, Any]] = ()) -> list[JavaxOnlyJar]:
    """Jakarta를 지원하지 않는 jar의 기록을 경로 순서로 반환한다. 읽지 못한 jar는 이유만 담아 뒤에 붙인다.
    ``errors``는 최종 빌드에 남은 오류 전부이고, ``replaced``는 실행이 Jakarta 버전으로 바꾼 jar의 기록이다."""
    scans = _scans(ws, cfg, profile, list(replaced))
    javax = [s for s in scans if s.javax_only]
    unread = [JavaxOnlyJar(path=s.path, unread=s.unread) for s in scans if s.unread]
    if not javax:
        return unread
    sources: dict[str, list[str]] = {}            # 자바 파일 이름마다 경로. 프로젝트가 직접 가진 클래스를 가리는 데 쓴다
    for p in ws.glob("*.java") if errors else []:
        sources.setdefault(PurePosixPath(p).stem, []).append("/" + p)

    def own(fq: str) -> bool:
        tail = "/" + fq.replace(".", "/") + ".java"
        return any(p.endswith(tail) for p in sources.get(fq.rsplit(".", 1)[-1], ()))

    rows = list({(e.file, e.line, e.message): e for e in errors}.values())
    cache: dict[str, _Source | None] = {}
    hits: dict[str, dict[int, set[str]]] = {}     # jar마다 오류 번호와 그 오류가 쓰는 클래스
    for i, e in enumerate(rows[:MAX_ERRORS]):
        for s, internal in _involved(e, javax, ws, own, cache):
            hits.setdefault(s.path, {}).setdefault(i, set()).add(internal)
    out: list[JavaxOnlyJar] = []
    for s in sorted(javax, key=lambda x: x.path):
        got = hits.get(s.path)
        if got:
            used = {c for v in got.values() for c in v}
            moved = {m for u in used for c in s.closure(u) for m in s.classes[c].moved}
            others = {i for p, v in hits.items() if p != s.path for i in v}
            places = dict.fromkeys(f"{rows[i].file}:{rows[i].line}" for i in sorted(got) if rows[i].file and rows[i].line)
            out.append(JavaxOnlyJar(path=s.path, packages=_packages(moved), classes=_dotted(used), strength="build_error",
                                    all_errors=len(got) == len(rows), candidate=set(got) <= others,
                                    places=list(places)[:SHOWN_PLACES]))
            continue
        loaded = {n: c.extends for n, c in s.classes.items() if c.extends}
        if loaded:
            out.append(JavaxOnlyJar(path=s.path, packages=_packages(m for v in loaded.values() for m in v),
                                    classes=_dotted(loaded), strength="loaded"))
    return out + unread


def jakarta_run(report: Any, cfg: Any) -> bool:
    """이 실행이 코드를 Jakarta로 바꿨으면 True를 반환한다. 바꾸지 않은 프로젝트에서는 javax jar가 문제가 아니다."""
    if getattr(getattr(report, "conversion", None), "converted", False):
        return True
    rs = cfg.openrewrite.recipes
    wanted = {str(i) for k in ("jakarta", "servlet_jakarta_10", "spring_framework_7", "spring_boot_4")
              for i in (getattr(rs, k, None) or [])}
    planned = {r.id for s in getattr(getattr(report, "plan", None), "steps", None) or [] for r in s.recipes or []}
    ran = any(rw.ok and not getattr(rw, "dry_run", False) for pr in report.phases or [] for rw in pr.rewrite_results or [])
    return ran and bool(planned & wanted)
