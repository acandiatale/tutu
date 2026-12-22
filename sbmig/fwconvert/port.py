"""프레임워크를 쓰던 클래스를 옮겨 쓴 결과를 결과 트리에 반영할 내용을 계산하는 모듈.
폴더와 바이트만 다루고 워크스페이스, LLM, Maven은 쓰지 않는다.

Contract: docs/INTERFACES.md "v2.1z-dp" part 3. Callers: ``sbmig/loop/port_step.py`` (the step), ``sbmig/port`` (the
asking side reads ``Candidate`` / ``BeanFact``).

The view is the as-is tree the conversion read (``<run dir>/convert/asis``). ``View.put`` writes a rewritten class in
place of its as-is file and helper types as new files of the same source root; ``View.drop`` puts the as-is bytes back.
The carry is never re-implemented here: ``pipeline.recarry`` recomputes it on the view and ``plan`` takes the
difference between the first carry and the recomputed one. Every decision is visible in the recompute: a dropped
candidate is ``View.drop`` (its as-is bytes are back, the carry sees ``uses-framework`` again), any other exclusion is
``withheld``.

Rules that hold for every function:
- Project files are untrusted: only regular files inside the root, no symbolic link on the way (``_safe``), the size
  caps of ``owncarry`` (``MAX_JAVA_BYTES`` for sources, ``files.max_xml_kb`` for XML), linear scans, and no exception
  leaves the module except ``PortApplyError`` from ``apply``.
- Bean facts hold names and counts only: no property value, constructor-arg value or ``<value>`` text is kept.
- ``apply`` only creates files (exclusive create) and replaces a context file whose bytes equal ``baseline(dest)``
  and the generated application class / ``application.yml`` through ``skeleton.import_resource_edit`` /
  ``overriding_edit``. A failure half-way removes what the call created, puts back what it replaced and raises.
- ``plan`` never fails silently: an internal failure or a carry it cannot account for (a new class without text,
  a class or context file of the first carry that the recompute no longer writes at the same path) is a line in
  ``PortPlan.problems``, and ``apply`` refuses such a plan before writing anything.
- The context part of ``apply`` is all or nothing (see ``apply``): a set of carried XML files refers to itself by
  ``<import>`` and bean references, so half of it can stop the start-up that the build does not run."""
from __future__ import annotations

import copy
import heapq
import os
import re
import stat
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from sbmig.fwconvert import owncarry as oc
from sbmig.fwconvert.carry import KIND_BEAN, KIND_CLASS, LeftRow
from sbmig.fwconvert.inventory import MAX_JAVA_BYTES
from sbmig.fwconvert.model import ConvertResult, Layout

FRAMEWORK_TYPES_CAP = 40                # 후보 하나에 남기는 프레임워크 타입 이름 수의 상한
HELPERS_CAP = 8                         # 클래스 하나에 함께 넣을 수 있는 새 타입 파일 수의 상한
BEAN_FACTS_CAP = 200                    # 후보 하나에 남기는 빈 정의 수의 상한
NAMES_CAP = 200                         # 빈 정의 하나에 남기는 속성 이름 수의 상한
NAME_CHARS = 200                        # 이름 하나의 최대 길이
PATH_CHARS = 1024                       # 경로 하나의 최대 길이
CTOR_SCAN = 200                         # 생성자 선언으로 살펴보는 자리 수의 상한
CTOR_WINDOW = 4096                      # 생성자 괄호를 찾는 거리의 상한
TOKEN_SEGMENTS = 40                     # javax 이름으로 보는 이름의 최대 조각 수

_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_JAVA_NAME = re.compile(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*")


class PortApplyError(Exception):
    """결과 트리에 쓰다가 중간에 실패했을 때 던지는 예외. 이 호출이 만든 파일은 이미 지운 뒤다."""


# ---- 안전하게 읽고 쓰기 ---------------------------------------------------------------------


def _clean(rel: Any) -> str | None:
    """루트 기준 상대 경로를 정리해 반환한다. 루트를 벗어나거나 이상한 경로면 None이다."""
    if not isinstance(rel, str):
        return None
    s = rel.replace("\\", "/")
    if not s or len(s) > PATH_CHARS or "\x00" in s or s.startswith("/") or re.match(r"^[A-Za-z]:", s):
        return None
    parts = s.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return s


def _safe(root: Path, rel: str, *, exist: bool) -> Path | None:
    """루트 안의 경로를 반환한다. 가는 길에 링크나 폴더가 아닌 것이 있거나, 실제 경로가 루트 밖이면 None이다.
    ``exist``가 True면 마지막이 일반 파일이어야 하고, False면 마지막이 아직 없어야 한다.
    False일 때 없는 중간 폴더는 괜찮다.

    Two walls: every component below the root is examined with ``lstat`` (no link anywhere on the way), and the
    path is resolved and must lie inside the resolved root (a root reached through a link of its own is fine)."""
    clean = _clean(rel)
    if clean is None:
        return None
    parts = clean.split("/")
    cur = Path(root)
    try:
        if not stat.S_ISDIR(os.stat(cur).st_mode):
            return None
        real_root = Path(root).resolve()
        found: Path | None = None
        for i, part in enumerate(parts):
            cur = cur / part
            last = i == len(parts) - 1
            try:
                mode = os.lstat(cur).st_mode
            except FileNotFoundError:
                if exist:
                    return None
                # 없는 폴더 아래는 모두 없다
                found = Path(root).joinpath(*parts)
                break
            if last:
                if exist and stat.S_ISREG(mode):
                    found = cur
                break
            if not stat.S_ISDIR(mode):
                return None
        if found is None or not found.resolve().is_relative_to(real_root):
            return None
        return found
    except (OSError, RuntimeError, ValueError):
        return None


def _read(root: Path, rel: str, limit: int = MAX_JAVA_BYTES) -> bytes | None:
    """루트 안의 일반 파일을 읽는다. 안전하지 않은 경로거나, ``limit``보다 크거나, 읽지 못하면 None이다."""
    path = _safe(root, rel, exist=True)
    if path is None:
        return None
    data, _err = oc._read_capped(path, limit)
    return data


def _replace_bytes(path: Path, data: bytes) -> None:
    """파일을 같은 폴더의 임시 파일에 쓴 뒤 바꿔치기한다. 권한은 원래 파일 것을 쓴다."""
    mode = os.lstat(path).st_mode
    fd, tmp = tempfile.mkstemp(prefix=".sbmig-port-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, stat.S_IMODE(mode))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class _Writes:
    """한 번의 쓰기에서 만든 파일과 폴더, 바꾼 파일을 기억했다가 되돌린다."""

    def __init__(self, root: Path) -> None:
        """``root`` 아래에만 쓴다. ``files``와 ``dirs``는 새로 만든 것, ``replaced``는 바꾼 파일과 원래 내용이다."""
        self.root = Path(root)
        self.files: list[Path] = []
        self.dirs: list[Path] = []
        self.replaced: list[tuple[Path, bytes]] = []

    def create(self, rel: str, data: bytes) -> None:
        """새 파일을 만들어 쓴다. 없는 중간 폴더도 만들고, 만든 것은 모두 기억한다.
        이미 있는 파일은 덮어쓰지 않는다. 파일이 있거나 경로가 안전하지 않으면 ``FileExistsError``를 던진다."""
        path = _safe(self.root, rel, exist=False)
        if path is None:
            raise FileExistsError(rel)
        missing: list[Path] = []
        d = path.parent
        while not os.path.lexists(d):
            missing.append(d)
            d = d.parent
        for d in reversed(missing):
            os.mkdir(d)
            self.dirs.append(d)
        # 폴더를 만든 사이에 링크가 생기지 않았는지 다시 본다
        if _safe(self.root, rel, exist=False) is None:
            raise FileExistsError(rel)
        with open(path, "xb") as fh:
            self.files.append(path)
            fh.write(data)

    def replace(self, rel: str, data: bytes, expect: bytes) -> None:
        """있는 파일의 내용을 바꾸고 원래 내용을 기억한다.
        지금 내용이 ``expect``와 다르면 다른 쪽이 고친 파일이므로 쓰지 않고 ``RuntimeError``를 던진다."""
        path = _safe(self.root, rel, exist=True)
        if path is None:
            raise FileNotFoundError(rel)
        cur, _err = oc._read_capped(path, max(len(expect), len(data)) + 1)
        if cur != expect:
            raise RuntimeError(f"{rel}: changed while it was written")
        _replace_bytes(path, data)
        self.replaced.append((path, expect))

    def undo(self) -> list[str]:
        """지금까지 쓴 것을 모두 되돌린다. 바꾼 파일은 원래 내용으로 돌리고, 만든 파일과 빈 폴더는 지운다.
        중간에 실패했을 때 호출한다. 되돌리지 못한 파일을 목록으로 반환한다. 빈 목록이면 모두 되돌린 것이다."""
        problems: list[str] = []
        for path, data in reversed(self.replaced):
            try:
                _replace_bytes(path, data)
            except OSError as e:
                problems.append(f"{path.name}: not put back ({e.__class__.__name__})")
        for path in reversed(self.files):
            try:
                os.unlink(path)
            except OSError as e:
                problems.append(f"{path.name}: not removed ({e.__class__.__name__})")
        for d in sorted(self.dirs, key=lambda p: -len(p.parts)):
            try:
                os.rmdir(d)
            except OSError:
                pass
        self.files, self.dirs, self.replaced = [], [], []
        return problems


# ---- 후보 ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class BeanFact:
    """후보 클래스의 빈 정의 하나. 이름과 개수만 담고 값은 담지 않는다."""
    file: str                                   # 빈 정의가 있는 설정 파일. 뷰 기준
    name: str                                   # id, 없으면 name의 첫 이름. 둘 다 없으면 빈 문자열
    properties: tuple[str, ...] = ()            # property 이름(p: 속성 포함)
    constructor_args: int = 0                   # constructor-arg 개수(c: 속성 포함)
    init_method: str = ""
    destroy_method: str = ""
    factory_method: str = ""
    constructor_names: tuple[str, ...] = ()     # constructor-arg의 name이나 c:<이름>으로 준 매개변수 이름
    lookup_methods: tuple[str, ...] = ()        # lookup-method와 replaced-method의 메서드 이름
    cls: str = ""                               # 빈의 클래스. 중첩 타입이면 ``Name$Inner`` 꼴이다
    factory_bean: str = ""                      # factory-bean으로 준 빈 이름. 있으면 factory-method는 그 빈의 메서드다

    def as_dict(self) -> dict[str, Any]:
        """프롬프트와 기록에 넣을 사전으로 바꾼다."""
        return {"file": self.file, "name": self.name, "properties": list(self.properties),
                "constructor_args": self.constructor_args, "init_method": self.init_method,
                "destroy_method": self.destroy_method, "factory_method": self.factory_method,
                "constructor_names": list(self.constructor_names), "lookup_methods": list(self.lookup_methods),
                "class": self.cls, "factory_bean": self.factory_bean}


@dataclass(frozen=True)
class Candidate:
    """프레임워크를 써서 옮기지 않은 클래스 하나. 경로는 뷰 기준이고 ``/``로 잇는다."""
    name: str                                   # 클래스 전체 이름
    file: str                                   # 원본 파일
    source_root: str                            # 원본 파일이 있는 소스 폴더. 루트면 빈 문자열
    size: int = 0                               # 원본 파일 크기(바이트)
    refs: tuple[str, ...] = ()                  # 원본이 참조하는 다른 후보
    framework_types: tuple[str, ...] = ()       # 원본이 참조하는 프레임워크 타입. 이름순, 최대 40개
    beans: tuple[BeanFact, ...] = ()            # 이 클래스의 빈 정의

    @property
    def path(self) -> str:
        """소스 폴더를 뺀 패키지 경로(``com/example/Foo.java``)를 반환한다. LLM 답은 이 경로로 파일을 가리킨다."""
        return self.file[len(self.source_root) + 1:] if self.source_root else self.file

    @property
    def package(self) -> str:
        """패키지 이름을 반환한다. 패키지가 없는 클래스면 빈 문자열이다."""
        return self.name.rsplit(".", 1)[0] if "." in self.name else ""


def _own(first: Any) -> Any:
    """옮기기 결과에서 클래스와 라이브러리 부분을 꺼낸다. 그 부분이 없으면 None이다."""
    return getattr(getattr(first, "result", None), "own", None)


def _ctx(first: Any) -> Any:
    """옮기기 결과에서 빈 설정 부분을 꺼낸다. 그 부분이 없으면 None이다."""
    return getattr(getattr(first, "result", None), "context", None)


def _fw(first: Any) -> Any:
    """옮기기 결과에서 프레임워크 타입 판단 기준을 꺼낸다. 없으면 어떤 타입도 프레임워크로 보지 않는 빈 기준이다."""
    fw = getattr(getattr(first, "result", None), "framework_types", None)
    if fw is None:
        from sbmig.fwconvert.carry import FrameworkTypes
        fw = FrameworkTypes()
    return fw


def _roots(view: Path) -> list[str]:
    """뷰(원본 프로젝트의 복사본)의 자바 소스 폴더를 반환한다."""
    try:
        # pom이 정한 폴더 뒤에 패키지 줄로 찾은 폴더도 넣는다. 옮기기와 같은 폴더를 본다
        return oc.carry_roots(Path(view))
    except Exception:  # noqa: BLE001 - 읽지 못한 pom은 기본 소스 폴더로 본다
        return ["src/main/java"]


def _source_root(file: str, roots: Iterable[str]) -> str:
    """파일이 들어 있는 소스 폴더를 찾는다. 겹치면 가장 긴 폴더를 쓴다. 빈 문자열이면 뷰의 루트를 소스 폴더로 본다."""
    best = None
    for r in roots:
        if (r == "" or file.startswith(r + "/")) and (best is None or len(r) > len(best)):
            best = r
    if best is not None:
        return best
    # 소스 폴더를 모르면 패키지 경로 앞부분을 소스 폴더로 본다
    return ""


class _Universe:
    """원본 프로젝트의 클래스 이름과 패키지. 참조를 찾을 때 쓴다."""

    def __init__(self, first: Any, extra: Iterable[str] = ()) -> None:
        """첫 옮기기가 다룬 클래스를 모두 모은다. ``extra``는 LLM이 새로 만든 타입처럼 더할 이름이다."""
        own = _own(first)
        names = set(getattr(own, "carried", {}) or {}) | set(getattr(own, "left", {}) or {}) | set(extra)
        self.types = {n for n in names if "." in n}
        self.pkgs = {n.rsplit(".", 1)[0] for n in self.types}
        self.by_pkg: dict[str, dict[str, str]] = {}
        for n in sorted(self.types):
            pkg, simple = n.rsplit(".", 1)
            self.by_pkg.setdefault(pkg, {}).setdefault(simple, n)
        self.fw = _fw(first)

    def refs(self, unit: Any) -> Any:
        """자바 파일이 참조하는 프로젝트 클래스와 프레임워크 타입을 찾는다. 옮기기와 같은 규칙을 쓴다."""
        return oc._references(unit, self.types, self.pkgs, self.by_pkg, self.fw, collect=FRAMEWORK_TYPES_CAP)


def _unit(root: Path, rel: str) -> Any:
    """뷰의 자바 파일을 읽어 파싱한다. 읽을 수 없으면 예외 대신 ``error``에 이유가 있는 결과를 반환한다."""
    path = _safe(root, rel, exist=True)
    if path is None:
        unit = oc.JavaUnit(path=rel)
        unit.error = "not a regular file inside the view"
        return unit
    return oc.read_unit(path, rel)


def _of_class(cls: str, name: str) -> bool:
    """빈의 클래스가 후보 클래스이거나 그 중첩 타입(``Name$Inner``)이면 True를 반환한다."""
    return cls == name or cls.startswith(name + "$")


def _bean_facts(view: Path, first: Any, name: str) -> tuple[BeanFact, ...]:
    """후보 클래스와 그 중첩 타입의 빈 정의를 첫 옮기기가 읽은 설정 파일에서 찾아 반환한다. 이름과 개수만 담는다."""
    from sbmig.fwupgrade import contextxml as cx
    ctx = _ctx(first)
    files = sorted({str(r.file) for r in (getattr(ctx, "rows", None) or [])
                    if r.kind == KIND_BEAN and r.file and (_of_class(str(r.cls), name) or _of_class(str(r.ref), name))})
    out: list[BeanFact] = []
    for rel in files:
        path = _safe(Path(view), rel, exist=True)
        if path is None:
            continue
        data, _problem = cx.read_xml_bytes(path, None)
        if data is None:
            continue
        doc, _problem = cx.parse_xml(data)
        if doc is None:
            continue
        beans_ns = {cx.BEANS_NS, doc.root.ns}
        for el in doc.elements:
            cls = el.get("class").strip()
            if el.local != "bean" or el.ns not in beans_ns or not _of_class(cls, name):
                continue
            props: list[str] = []
            ctor = 0
            ctor_names: list[str] = []
            c_attrs: set[str] = set()
            lookups: list[str] = []
            for ch in el.children:
                if ch.ns not in beans_ns:
                    continue
                if ch.local == "property" and ch.get("name").strip():
                    props.append(ch.get("name").strip()[:NAME_CHARS])
                elif ch.local == "constructor-arg":
                    ctor += 1
                    if _IDENT.fullmatch(ch.get("name").strip()):
                        ctor_names.append(ch.get("name").strip()[:NAME_CHARS])
                elif ch.local in ("lookup-method", "replaced-method") and _IDENT.fullmatch(ch.get("name").strip()):
                    lookups.append(ch.get("name").strip()[:NAME_CHARS])
            for a in el.attrs:
                local = a.local[:-4] if a.local.endswith("-ref") else a.local
                if a.ns == cx.P_NS and local:
                    props.append(local[:NAME_CHARS])
                elif a.ns == cx.C_NS and local and local not in c_attrs:
                    c_attrs.add(local)
                    ctor += 1
                    # c:_0 꼴은 순서다. 이름으로 준 것만 매개변수 이름으로 남긴다
                    if _IDENT.fullmatch(local) and not re.fullmatch(r"_\d+", local):
                        ctor_names.append(local[:NAME_CHARS])
            bean_id = el.get("id").strip() or next(iter(cx.split_names(el.get("name"))), "")
            out.append(BeanFact(file=rel, name=bean_id[:NAME_CHARS],
                                properties=tuple(dict.fromkeys(props))[:NAMES_CAP], constructor_args=ctor,
                                init_method=el.get("init-method").strip()[:NAME_CHARS],
                                destroy_method=el.get("destroy-method").strip()[:NAME_CHARS],
                                factory_method=el.get("factory-method").strip()[:NAME_CHARS],
                                constructor_names=tuple(dict.fromkeys(ctor_names))[:NAMES_CAP],
                                lookup_methods=tuple(dict.fromkeys(lookups))[:NAMES_CAP], cls=cls[:NAME_CHARS],
                                factory_bean=el.get("factory-bean").strip()[:NAME_CHARS]))
            if len(out) >= BEAN_FACTS_CAP:
                return tuple(out)
    return tuple(out)


def _ask_order(names: list[str], refs: dict[str, tuple[str, ...]]) -> list[str]:
    """참조되는 후보가 먼저 오도록 줄을 세운다. 순서가 같거나 서로 참조하면 이름순이다."""
    waiting = {n: {r for r in refs.get(n, ()) if r in refs and r != n} for n in names}
    users: dict[str, list[str]] = {}
    for n, rs in waiting.items():
        for r in rs:
            users.setdefault(r, []).append(n)
    ready = [n for n, rs in waiting.items() if not rs]
    heapq.heapify(ready)
    rest = set(names)
    out: list[str] = []
    while rest:
        if ready:
            n = heapq.heappop(ready)
            if n not in rest:
                continue
        else:
            # 서로 참조하는 후보는 이름이 앞선 것부터 묻는다
            n = min(rest)
        rest.discard(n)
        out.append(n)
        for u in users.get(n, ()):
            w = waiting[u]
            if n in w:
                w.discard(n)
                if not w and u in rest:
                    heapq.heappush(ready, u)
    return out


def candidates(view: Path, first: Any) -> list[Candidate]:
    """첫 옮기기에서 프레임워크를 써서 빠진 클래스를 물어볼 순서대로 반환한다.
    다른 후보가 참조하는 후보가 먼저 온다. 순서가 같거나 서로 참조하면 이름순이다. 예외를 던지지 않는다."""
    try:
        return _candidates(Path(view), first)
    except Exception:  # noqa: BLE001 - 읽지 못하면 물어볼 후보가 없다
        return []


def _candidates(view: Path, first: Any) -> list[Candidate]:
    """프레임워크를 써서 옮기지 못한 클래스를 LLM에 고쳐 달라고 요청할 순서대로 반환한다.
    후보마다 쓰는 프레임워크 타입, 참조하는 다른 후보, 빈 정의를 함께 모은다. 프롬프트에 넣을 정보다.
    클래스 옮기기 결과가 없거나 그런 클래스가 없으면 빈 목록이고, 고쳐 쓸 것이 없다."""
    own = _own(first)
    if own is None:
        return []
    rows = [r for r in own.rows if r.kind == KIND_CLASS and r.why == "uses-framework"]
    names = sorted({r.name for r in rows})
    by_name = {r.name: r for r in rows}
    roots = _roots(view)
    uni = _Universe(first)
    made: dict[str, Candidate] = {}
    refs_of: dict[str, tuple[str, ...]] = {}
    for name in names:
        row = by_name[name]
        rel = _clean(row.file) or ""
        unit = _unit(view, rel) if rel else oc.JavaUnit(path="", error="no file")
        size = 0
        try:
            p = _safe(view, rel, exist=True) if rel else None
            size = os.lstat(p).st_size if p is not None else 0
        except OSError:
            size = 0
        fws: tuple[str, ...] = ()
        refs: tuple[str, ...] = ()
        if not unit.error:
            r = uni.refs(unit)
            fws = tuple(sorted(set(r.fws)))[:FRAMEWORK_TYPES_CAP]
            refs = tuple(sorted({t for t in r.own if t in by_name and t != name}))
        refs_of[name] = refs
        made[name] = Candidate(name=name, file=rel, source_root=_source_root(rel, roots), size=size, refs=refs,
                               framework_types=fws, beans=_bean_facts(view, first, name))
    return [made[n] for n in _ask_order(names, refs_of)]


def class_target(view: Path, first: Any, name: str) -> Candidate | None:
    """후보가 아닌 클래스(옮긴 클래스나 다른 이유로 빠진 클래스)를 ``View.put``에 넘길 모양으로 반환한다.
    원본 파일을 모르거나 뷰에 없으면 None이다. 컴파일 오류를 고쳐 쓸 때 쓴다.

    The file of a left class is its row's ``file``; a carried class has none in ``OwnCarry``, so its file is found
    by the carry's own mapping (``<boot>/src/main/java/<package path>`` under each source root of the view)."""
    try:
        own = _own(first)
        if own is None:
            return None
        roots = _roots(Path(view))
        rel = ""
        row = own.left.get(name)
        if row is not None:
            rel = _clean(row.file) or ""
        elif name in own.carried:
            dest = own.carried[name]
            marker = "/src/main/java/"
            tail = dest.split(marker, 1)[1] if marker in dest else ""
            for r in roots:
                cand = f"{r}/{tail}" if r else tail
                if tail and _safe(Path(view), cand, exist=True) is not None:
                    rel = cand
                    break
        if not rel or _safe(Path(view), rel, exist=True) is None:
            return None
        size = os.lstat(Path(view) / rel).st_size
        return Candidate(name=name, file=rel, source_root=_source_root(rel, roots), size=size,
                         beans=_bean_facts(Path(view), first, name))
    except Exception:  # noqa: BLE001
        return None


# ---- 뷰 -----------------------------------------------------------------------------------


class View:
    """as-is 트리(뷰)에 옮겨 쓴 클래스를 넣고 빼는 클래스. as-is 바이트는 메모리에 둔다.
    뷰는 절반만 바뀐 채로 남지 않는다. 실패하면 호출 전 상태로 되돌린다."""

    def __init__(self, root: Path, first: Any) -> None:
        """``root``는 원본 프로젝트의 복사본이고 ``first``는 첫 옮기기 결과다. 고친 클래스는 이 복사본에만 쓴다."""
        self.root = Path(root)
        self.first = first
        self._orig: dict[str, bytes] = {}           # 클래스 파일의 뷰 경로와 as-is 바이트
        self._class_file: dict[str, str] = {}       # 넣은 클래스와 그 파일의 뷰 경로
        self._helpers: dict[str, list[str]] = {}    # 넣은 클래스와 함께 만든 새 파일
        self._dirs: dict[str, list[Path]] = {}      # 새 파일 때문에 만든 폴더

    # ---- 조회 -------------------------------------------------------------------------------

    def ported(self) -> dict[str, list[str]]:
        """넣은 클래스마다 뷰에 쓴 경로를 반환한다. 클래스 파일이 맨 앞이다."""
        return {n: [f, *self._helpers.get(n, [])] for n, f in sorted(self._class_file.items())}

    def original(self, rel: str) -> bytes | None:
        """넣기 전 클래스 파일의 as-is 바이트를 반환한다. 바꾼 적이 없으면 None이다."""
        return self._orig.get(rel)

    def helper_names(self) -> set[str]:
        """LLM 답이 새 파일로 만든 타입의 전체 이름을 반환한다.
        첫 옮기기 결과에는 없는 이름이라서, 참조를 찾을 때 프로젝트의 타입으로 더해 준다."""
        out: set[str] = set()
        roots = _roots(self.root)
        for rels in self._helpers.values():
            for rel in rels:
                out.add(self._fqn_of(rel, roots))
        return {n for n in out if n}

    def _fqn_of(self, rel: str, roots: list[str] | None = None) -> str:
        """뷰의 자바 파일 경로를 클래스 전체 이름으로 바꾼다. 자바 파일이 아니면 빈 문자열이다."""
        roots = _roots(self.root) if roots is None else roots
        root = _source_root(rel, roots)
        tail = rel[len(root) + 1:] if root else rel
        return tail[:-5].replace("/", ".") if tail.endswith(".java") else ""

    # ---- 넣기 -------------------------------------------------------------------------------

    def _taken(self) -> set[str]:
        """결과 프로젝트에서 이미 쓰고 있는 경로를 소문자로 모은다. LLM 답의 새 파일이 이 경로와 겹치면 받지 않는다."""
        first = self.first
        own, ctx = _own(first), _ctx(first)
        taken = {str(t).lower() for t in getattr(first, "taken", ()) or ()}
        taken |= {str(p).lower() for p in (getattr(own, "carried", {}) or {}).values()}
        taken |= {str(getattr(f, "path", "")).lower() for f in (getattr(own, "files", None) or [])}
        taken |= {str(getattr(f, "path", "")).lower() for f in (getattr(ctx, "files", None) or [])}
        taken |= {str(getattr(f, "path", "")).lower() for f in (getattr(first, "skeleton", None) or [])}
        return taken

    def _check(self, cand: Candidate, files: Mapping[str, str]) -> tuple[list[str], dict[str, bytes]]:
        """LLM이 고쳐 쓴 답을 뷰에 쓰기 전에 검사한다. (문제 목록, 뷰 경로와 쓸 내용)을 반환한다.
        - 클래스 파일이 있어야 하고, 이름과 패키지, 최상위 타입이 원본과 같아야 한다
        - 새 파일은 정해진 개수까지만 받는다. 프로젝트나 결과에 이미 있는 타입과 경로는 쓸 수 없다
        - 파일마다 경로와 패키지가 맞고, 크기가 상한 안이고, 자바로 읽을 수 있어야 한다
        문제가 하나라도 있으면 호출하는 쪽은 쓰지 않는다. 문제 문장은 영어이고 LLM에 다시 요청할 때 쓴다."""
        problems: list[str] = []
        out: dict[str, bytes] = {}
        if not isinstance(files, Mapping) or not files:
            return ["the answer holds no file"], {}
        if len(files) > HELPERS_CAP + 1:
            return [f"the answer holds {len(files)} files; at most {HELPERS_CAP} helper files are allowed"], {}
        boot = getattr(self.first, "boot_module", "") or getattr(_own(self.first), "module", "")
        ident = getattr(getattr(self.first, "result", None), "identity", None)
        gen_pkg = getattr(ident, "package_base", "") or ""
        fw = _fw(self.first)
        uni = _Universe(self.first, self.helper_names())
        helpers = self._helpers.get(cand.name, [])
        roots = _roots(self.root) if helpers else []
        own_helpers = {self._fqn_of(r, roots) for r in helpers}
        taken = self._taken()
        seen_low: set[str] = set()
        if cand.path not in files:
            problems.append(f"the class file {cand.path} is missing from the answer")
        if _safe(self.root, cand.file, exist=True) is None:
            problems.append(f"{cand.file}: the class file is not a regular file of the view")
        for path, text in files.items():
            clean = _clean(path)
            if clean is None or not clean.endswith(".java") or not isinstance(text, str):
                problems.append(f"{str(path)[:NAME_CHARS]}: not a relative .java path with a text")
                continue
            if len(text) > MAX_JAVA_BYTES:
                problems.append(f"{clean}: larger than {MAX_JAVA_BYTES} bytes")
                continue
            try:
                data = text.encode("utf-8")
            except UnicodeEncodeError:
                problems.append(f"{clean}: the text cannot be written as UTF-8")
                continue
            if len(data) > MAX_JAVA_BYTES:
                problems.append(f"{clean}: larger than {MAX_JAVA_BYTES} bytes")
                continue
            if clean.lower() in seen_low:
                problems.append(f"{clean}: named twice in the answer")
                continue
            seen_low.add(clean.lower())
            unit = oc.parse_unit(clean, text)
            if unit.error:
                problems.append(f"{clean}: {unit.error}")
                continue
            stem = PurePosixPath(clean).stem
            pkg_dir = str(PurePosixPath(clean).parent).replace("/", ".")
            pkg_dir = "" if pkg_dir == "." else pkg_dir
            if unit.package != pkg_dir:
                problems.append(f"{clean}: declares package {unit.package}, its path says {pkg_dir or '(none)'}")
                continue
            if not unit.types or unit.types[0] != stem:
                problems.append(f"{clean}: declares no type named {stem}")
                continue
            fqn = f"{unit.package}.{stem}"
            if clean == cand.path:
                if fqn != cand.name:
                    problems.append(f"{clean}: the class must keep its name and package ({cand.name})")
                    continue
                # 클래스 파일은 원본이 선언한 최상위 타입을 그대로 선언해야 한다
                want = self._asis_types(cand)
                if want is not None and sorted(unit.types) != sorted(want):
                    problems.append(f"{clean}: the file must declare exactly the top-level types its original "
                                    f"declares ({', '.join(want)}), not {', '.join(unit.types)}")
                    continue
                out[cand.file] = data
                continue
            if len(unit.types) != 1:
                problems.append(f"{clean}: a helper file declares exactly one top-level type, this one declares "
                                f"{len(unit.types)} ({', '.join(unit.types[:5])})")
                continue
            rel = f"{cand.source_root}/{clean}" if cand.source_root else clean
            if gen_pkg and (unit.package == gen_pkg or unit.package.startswith(gen_pkg + ".")):
                problems.append(f"{clean}: a helper may not lie in the generated package {gen_pkg}")
                continue
            if fw.known and fw.owns(fqn):
                problems.append(f"{clean}: a helper may not lie in a package the framework owns")
                continue
            if fqn in uni.types and fqn not in own_helpers:
                problems.append(f"{clean}: the type {fqn} exists already in the project")
                continue
            dest = f"{boot}/src/main/java/{clean}" if boot else f"src/main/java/{clean}"
            if dest.lower() in taken:
                problems.append(f"{clean}: its result path {dest} is taken")
                continue
            if rel not in self._helpers.get(cand.name, []):
                if _safe(self.root, rel, exist=False) is None or self._case_twin(rel):
                    problems.append(f"{clean}: the file exists already in the view or its folder is not a plain folder")
                    continue
            out[rel] = data
        return problems, out

    def _asis_types(self, cand: Candidate) -> list[str] | None:
        """원본 클래스 파일이 선언한 최상위 타입 이름을 반환한다. 읽지 못하면 None이다."""
        data = self._orig.get(cand.file)
        if data is None:
            data = _read(self.root, cand.file)
        if data is None:
            return None
        unit = oc.parse_unit(cand.file, oc._decode_java(data)[0])
        return list(unit.types) if not unit.error else None

    def _case_twin(self, rel: str) -> bool:
        """같은 폴더에 대소문자만 다른 이름이 있으면 True를 반환한다. Windows와 macOS에서는 같은 파일이 된다."""
        parent = (self.root / rel).parent
        name = PurePosixPath(rel).name.lower()
        try:
            with os.scandir(parent) as it:
                return any(e.name.lower() == name for e in it)
        except OSError:
            return False

    def put(self, cand: Candidate, files: Mapping[str, str]) -> list[str]:
        """클래스 파일을 as-is 자리에 쓰고 새 타입 파일을 같은 소스 폴더에 새로 만든다. 모두 쓰거나 하나도 쓰지 않는다.
        문제가 있으면 아무것도 쓰지 않고 문제 목록을 반환한다. 성공하면 빈 목록이다.
        같은 클래스를 다시 넣으면 앞서 만든 새 파일을 지우고 새 답으로 바꾼다.

        Placement rules (contract part 3): every path is the package path of the type it declares; the class file keeps
        its name and package; a helper may not exist in the view, may not lie in the generated package root, in a
        package the framework owns or outside the source root, and its result path may not be taken by the first carry
        or a generated file."""
        try:
            problems, data = self._check(cand, files)
        except Exception as e:  # noqa: BLE001
            problems, data = [f"the answer could not be checked ({e.__class__.__name__})"], {}
        if problems:
            return problems
        try:
            return self._write(cand, data)
        except Exception as e:  # noqa: BLE001
            return [f"the view could not be written ({e.__class__.__name__})"]

    def _write(self, cand: Candidate, data: dict[str, bytes]) -> list[str]:
        """검사를 통과한 답을 뷰에 쓴다. 같은 클래스의 앞선 답이 만든 새 파일은 먼저 지운다.
        성공하면 빈 목록을 반환하고, 되돌릴 수 있게 원본 내용과 만든 파일을 기억한다.
        하나라도 실패하면 뷰를 호출 전 상태로 돌리고 이유를 반환한다."""
        class_rel = cand.file
        prev_class = _read(self.root, class_rel)
        if prev_class is None:
            return [f"{class_rel}: the class file cannot be read"]
        prev_helpers: dict[str, bytes] = {}
        for rel in self._helpers.get(cand.name, []):
            b = _read(self.root, rel)
            if b is not None:
                prev_helpers[rel] = b
        w = _Writes(self.root)
        removed: list[str] = []
        try:
            for rel in prev_helpers:
                path = _safe(self.root, rel, exist=True)
                if path is None:
                    raise FileNotFoundError(rel)
                os.unlink(path)
                removed.append(rel)
            w.replace(class_rel, data[class_rel], prev_class)
            for rel, b in data.items():
                if rel != class_rel:
                    w.create(rel, b)
        except Exception as e:  # noqa: BLE001 - 하나라도 실패하면 호출 전 상태로 되돌린다
            w.undo()
            back = _Writes(self.root)
            for rel in removed:
                try:
                    back.create(rel, prev_helpers[rel])
                except OSError:
                    pass
            return [f"the view could not be written ({e.__class__.__name__})"]
        self._orig.setdefault(class_rel, prev_class)
        self._class_file[cand.name] = class_rel
        self._helpers[cand.name] = [rel for rel in data if rel != class_rel]
        self._dirs.setdefault(cand.name, []).extend(w.dirs)
        return []

    def drop(self, name: str) -> list[str]:
        """넣은 클래스의 as-is 바이트를 되돌리고 함께 만든 새 파일을 지운다. 되돌리지 못한 것을 반환한다."""
        problems: list[str] = []
        rel = self._class_file.get(name)
        if rel is None:
            return problems
        try:
            path = _safe(self.root, rel, exist=True)
            if path is None:
                raise FileNotFoundError(rel)
            _replace_bytes(path, self._orig[rel])
        except Exception as e:  # noqa: BLE001
            problems.append(f"{rel}: the as-is bytes could not be put back ({e.__class__.__name__})")
        for h in self._helpers.get(name, []):
            try:
                path = _safe(self.root, h, exist=True)
                if path is not None:
                    os.unlink(path)
                elif os.path.lexists(self.root / h):
                    problems.append(f"{h}: not a regular file of the view, not removed")
            except OSError as e:
                problems.append(f"{h}: not removed ({e.__class__.__name__})")
        for d in sorted(self._dirs.get(name, []), key=lambda p: -len(p.parts)):
            try:
                os.rmdir(d)
            except OSError:
                pass
        if not problems:
            self._class_file.pop(name, None)
            self._helpers.pop(name, None)
            self._dirs.pop(name, None)
            self._orig.pop(rel, None)
        return problems


# ---- 넣은 답 검사 ----------------------------------------------------------------------------


def still_uses(view: View, cand: Candidate, first: Any, waiting: Iterable[str] = ()) -> list[str]:
    """넣은 클래스와 새 타입 파일이 아직 참조하는 프레임워크 타입과 빠진 클래스의 이름을 반환한다.
    빈 목록이면 깨끗하다. 옮기기와 같은 참조 검사를 쓴다. 읽지 못하면 그 이유를 한 줄 반환한다.
    ``waiting``은 아직 물어보지 않은 후보의 이름이다. 그 후보는 빠진 클래스로 보지 않는다.
    문자열이 프레임워크 타입의 전체 이름과 똑같으면(``Class.forName``) 그 타입을 쓰는 것으로 본다.

    Left classes = rows of the first carry that are not ``refers-to-left``, minus the classes put into the view and
    the waiting candidates; a ``refers-to-left`` class counts as left only while one of its own references is left
    (worked out over their as-is files, linear in the number of such classes). ``uses_split`` sorts the result."""
    try:
        return _still_uses(view, cand, first, frozenset(waiting or ()))
    except Exception as e:  # noqa: BLE001
        return [f"the reference check could not run ({e.__class__.__name__})"]


def _still_uses(view: View, cand: Candidate, first: Any, waiting: frozenset[str]) -> list[str]:
    """고쳐 쓴 클래스가 아직도 옮길 수 없는 것을 참조하는지 찾는다. 찾은 이름의 목록을 반환한다.
    빈 목록이면 그런 참조가 없다. 파일을 읽지 못하면 그 이유도 목록에 넣는다.
    프레임워크 타입, 문자열에 든 프레임워크 클래스 이름, 옮기지 못한 채 남는 프로젝트 클래스를 본다.
    ``waiting``은 아직 요청하지 않은 후보다. 곧 고쳐질 수 있으므로 남는 클래스로 세지 않는다."""
    own = _own(first)
    if own is None:
        return ["the first carry is missing"]
    ported = view.ported()
    uni = _Universe(first, view.helper_names())
    gone = set(ported) | {cand.name} | set(waiting)
    left = {n for n, r in own.left.items() if r.why != "refers-to-left" and n not in gone}
    # 다른 클래스 때문에 빠진 클래스는 그 참조가 아직 빠져 있을 때만 빠진 것으로 본다
    pending: dict[str, set[str]] = {}
    for n, r in own.left.items():
        if r.why != "refers-to-left" or n in gone:
            continue
        unit = _unit(view.root, _clean(r.file) or "")
        targets = set(uni.refs(unit).own) if not unit.error else {r.ref}
        pending[n] = {t for t in targets if t != n}
    users: dict[str, list[str]] = {}
    for n, ts in pending.items():
        for t in ts:
            users.setdefault(t, []).append(n)
    work = sorted(left)
    while work:
        t = work.pop()
        for u in users.get(t, ()):
            if u not in left:
                left.add(u)
                work.append(u)
    files = ported.get(cand.name) or [cand.file]
    out: list[str] = []
    for rel in files:
        unit = _unit(view.root, rel)
        if unit.error:
            out.append(f"{rel}: {unit.error}")
            continue
        r = uni.refs(unit)
        out += [n for n in r.fws if n not in out]
        out += [n for n in _framework_strings(unit.text, uni.fw) if n not in out]
        out += sorted(t for t in r.own if t in left and t not in out)
    return out[:FRAMEWORK_TYPES_CAP * 2]


_LITERALS = re.compile(r"'(?:\\.|[^'\\\n])*'?|\"(?:\\.|[^\"\\\n])*\"?")


def _framework_strings(text: str, fw: Any) -> list[str]:
    """주석을 뺀 소스에서 내용이 프레임워크 타입의 전체 이름과 똑같은 문자열 리터럴을 찾아 반환한다.
    이름을 언급하는 문장은 세지 않는다. 한 번만 훑는다."""
    if not getattr(fw, "known", False):
        return []
    found: list[str] = []
    for m in _LITERALS.finditer(oc.strip_java(text, keep_literals=True)):
        lit = m.group(0)
        if len(lit) < 4 or lit[0] != '"' or lit[-1] != '"':
            continue
        body = lit[1:-1]
        if len(body) > 4 * NAME_CHARS or not _JAVA_NAME.fullmatch(body) or "." not in body:
            continue
        name = oc._head(body)
        # 타입이어야 한다. 마지막 조각이 대문자로 시작하는 이름만 본다
        if name == body and name.rsplit(".", 1)[-1][:1].isupper() and fw.owns(name) and name not in found:
            found.append(name)
            if len(found) >= FRAMEWORK_TYPES_CAP:
                break
    return found


def uses_split(names: Iterable[str], first: Any) -> tuple[list[str], list[str], list[str]]:
    """``still_uses``의 결과를 (프레임워크 타입, 빠진 클래스, 그 밖의 줄)로 나눠 반환한다.
    빠진 클래스는 원본 프로젝트의 클래스 이름이다. 경로와 이유가 든 줄은 그 밖의 줄이다."""
    own = _own(first)
    known = set(getattr(own, "carried", {}) or {}) | set(getattr(own, "left", {}) or {})
    fws: list[str] = []
    left: list[str] = []
    other: list[str] = []
    for raw in names or ():
        n = str(raw)
        if not _JAVA_NAME.fullmatch(n):
            other.append(n)
        elif n in known:
            left.append(n)
        else:
            fws.append(n)
    return fws, left, other


# ---- 선언 읽기 ---------------------------------------------------------------------------------

_MODIFIERS = frozenset({"public", "protected", "private", "static", "final", "abstract", "synchronized", "native",
                        "default", "strictfp", "transient", "volatile", "sealed", "non"})
_NOT_MEMBERS = frozenset({"if", "for", "while", "switch", "catch", "synchronized", "return", "new", "throw", "super",
                          "this", "assert", "try", "else", "do", "case", "yield"})
_SCAN = re.compile(r"[{};]|(?<![\w$.@])(class|interface|enum|record)\s+([A-Za-z_$][\w$]*)"
                   r"|(?<![\w$.@])([A-Za-z_$][\w$]*)\s*\(")
_ANNOTATION = re.compile(r"@\s*[A-Za-z_$][\w$.]*(?:\s*\([^()]*\))?")     # 매개변수의 어노테이션
DECL_PREFIX = 512                       # 멤버 선언 앞에서 한정자와 반환 타입을 찾는 거리의 상한
SUPER_LEVELS = 8                        # 물려받은 멤버를 찾으려고 읽는 상위 클래스 단계 수의 상한


@dataclass(frozen=True)
class _Member:
    kind: str                           # method 또는 ctor
    name: str
    params: int
    varargs: bool
    names: tuple[str, ...]
    private: bool
    static: bool
    public: bool = False
    types: tuple[str, ...] = ()         # 매개변수마다 타입으로 쓴 글


def _params(code: str, open_at: int) -> tuple[int, bool, tuple[str, ...], int, bool, tuple[str, ...]]:
    """``(`` 위치부터 짝이 맞는 ``)``까지 읽어 (매개변수 수, 가변 인수인지, 이름들, 끝 위치, 찾았는지, 타입들)을 반환한다.
    ``CTOR_WINDOW``까지만 본다. 찾지 못하면 본 곳의 끝 위치를 돌려준다."""
    stop = min(len(code), open_at + CTOR_WINDOW)
    depth, angle, i = 0, 0, open_at
    cuts: list[int] = []
    while i < stop:
        ch = code[i]
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
            if depth == 0:
                break
        elif ch == "<":
            angle += 1
        elif ch == ">":
            angle = max(0, angle - 1)
        elif ch == "," and depth == 1 and angle == 0:
            cuts.append(i)
        i += 1
    if i >= stop:
        return 0, False, (), stop, False, ()
    inner = code[open_at + 1:i]
    if not inner.strip():
        return 0, False, (), i + 1, True, ()
    pieces = []
    start = open_at + 1
    for c in cuts:
        pieces.append(code[start:c])
        start = c + 1
    pieces.append(code[start:i])
    names: list[str] = []
    types: list[str] = []
    varargs = False
    for piece in pieces:
        if "..." in piece:
            varargs = True
        bare = _ANNOTATION.sub(" ", piece)
        words = _IDENT.findall(bare)
        if words:
            names.append(words[-1])
            types.append(bare[:bare.rfind(words[-1])].strip())
    return len(pieces), varargs, tuple(names), i + 1, True, tuple(types)


def _outside_parens(text: str, opening: str = "(", closing: str = ")") -> str:
    """괄호 안의 글을 뺀 글을 반환한다. 어노테이션의 인수와 타입 인수를 지울 때 쓴다. 한 번만 훑는다."""
    out: list[str] = []
    depth = 0
    for ch in text:
        if ch == opening:
            depth += 1
        elif ch == closing:
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _is_setter(x: _Member) -> bool:
    """빈 속성을 쓰는 setter면 True를 반환한다. public이고 매개변수 하나, static과 가변 인수가 아니다."""
    return (x.kind == "method" and x.name.startswith("set") and len(x.name) > 3 and x.params == 1
            and not x.varargs and not x.static and x.public)


def _declarations(code: str) -> dict[str, list[_Member]]:
    """주석과 문자열을 뺀 코드에서 타입마다 생성자와 메서드 선언을 찾아 반환한다. 키는 ``Outer$Inner`` 꼴이다.
    선언은 이름 뒤 괄호와 그 뒤의 ``{``, ``;``, ``throws``로 알아본다. 호출은 선언이 아니다. 한 번만 훑는다.
    interface 본문에서 한정자 없이 선언한 메서드는 public이다.

    Linear: one ``finditer``; a parameter list is read at most ``CTOR_WINDOW`` characters ahead and the scan then
    skips what it read; the modifiers are read from at most ``DECL_PREFIX`` characters before a declaration."""
    out: dict[str, list[_Member]] = {}
    stack: list[str] = []               # 열린 블록. 타입 본문이면 그 경로, 아니면 빈 문자열
    interfaces: set[str] = set()        # interface 본문의 경로
    pending = ""                        # 이름을 읽고 본문 { 를 기다리는 타입
    pending_kind = ""
    pending_record: _Member | None = None
    stmt = 0
    skip = 0
    for m in _SCAN.finditer(code):
        if m.start() < skip:
            continue
        tok = m.group(0)
        if tok == "{":
            if pending:
                outer = stack[-1] if stack else ""
                inside_type = not stack or bool(outer)
                path = (f"{outer}${pending}" if outer else pending) if inside_type else ""
                stack.append(path)
                if path:
                    out.setdefault(path, [])
                    if pending_kind == "interface":
                        interfaces.add(path)
                    if pending_record is not None:
                        out[path].append(pending_record)
                pending, pending_kind, pending_record = "", "", None
            else:
                stack.append("")
            stmt = m.end()
        elif tok == "}":
            if stack:
                stack.pop()
            stmt = m.end()
        elif tok == ";":
            stmt = m.end()
        elif m.group(1):
            pending, pending_kind = m.group(2), m.group(1)
            pending_record = None
            if m.group(1) == "record":
                at = code.find("(", m.end(), m.end() + DECL_PREFIX)
                brace = code.find("{", m.end(), m.end() + DECL_PREFIX)
                if at >= 0 and (brace < 0 or at < brace):
                    n, var, names, end, ok, types = _params(code, at)
                    skip = end
                    if ok:
                        pending_record = _Member("ctor", pending, n, var, names, False, False, True, types)
        else:
            name = m.group(3)
            top = stack[-1] if stack else ""
            if not top or name in _NOT_MEMBERS:
                continue
            n, var, names, end, ok, types = _params(code, m.end() - 1)
            skip = end
            if not ok:
                continue
            after = code[end:end + 256].lstrip()
            if not (after[:1] in ("{", ";") or after.startswith(("throws", "default"))):
                continue
            prefix = _outside_parens(code[max(stmt, m.start() - DECL_PREFIX):m.start()])
            prefix = _outside_parens(re.sub(r"@\s*[A-Za-z_$][\w$.]*", " ", prefix), "<", ">")
            # 쉼표 앞은 다른 선언이다. 열거 상수나 한 줄에 여럿 선언한 필드다
            prefix = prefix.rsplit(",", 1)[-1]
            # 값을 넣는 필드 선언의 호출은 멤버 선언이 아니다
            if "=" in prefix:
                continue
            words = _IDENT.findall(prefix)
            mods = {w for w in words if w in _MODIFIERS}
            rest = [w for w in words if w not in _MODIFIERS]
            simple = top.rsplit("$", 1)[-1]
            public = "public" in mods or (top in interfaces and "private" not in mods)
            if name == simple and not rest:
                out.setdefault(top, []).append(_Member("ctor", name, n, var, names, "private" in mods, False,
                                                       public, types))
            elif rest:
                out.setdefault(top, []).append(_Member("method", name, n, var, names, "private" in mods,
                                                       "static" in mods, public, types))
    return out


def _cap(name: str) -> str:
    """첫 문자를 대문자로 바꾼다. 속성 이름으로 getter와 setter 이름을 만들 때 쓴다."""
    return name[:1].upper() + name[1:]


def _extends(code: str, simple: str) -> str:
    """주석과 문자열을 뺀 코드에서 타입의 ``extends`` 절에 쓴 이름을 반환한다. 없으면 빈 문자열이다.
    타입 이름 뒤의 타입 매개변수 목록(``<T extends X>``) 안의 extends는 보지 않는다."""
    m = re.search(r"(?<![\w$])(?:class|interface|enum|record)\s+" + re.escape(simple) + r"(?![\w$])", code)
    if not m:
        return ""
    start = m.end()
    stop = min(len(code), start + CTOR_WINDOW)
    i = start
    while i < stop and code[i].isspace():
        i += 1
    if i < stop and code[i] == "<":
        # 타입 매개변수 목록을 건너뛴다
        depth = 0
        while i < stop:
            if code[i] == "<":
                depth += 1
            elif code[i] == ">":
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            i += 1
        start = i
    end = code.find("{", start, stop)
    head = code[start:end if end >= 0 else stop]
    words = head.split()
    if "extends" not in words:
        return ""
    i = words.index("extends")
    tail = []
    for w in words[i + 1:]:
        if w in ("implements", "permits"):
            break
        tail.append(w)
    return " ".join(tail)


def _ctors(members: list[_Member]) -> list[_Member]:
    """생성자 목록을 반환한다. 선언한 생성자가 없으면 매개변수 없는 기본 생성자 하나다."""
    found = [x for x in members if x.kind == "ctor"]
    return found or [_Member("ctor", "", 0, False, (), False, False, True)]


def _type_key(cand_name: str, fact: BeanFact) -> str:
    """빈의 클래스를 선언 사전의 키(``Name`` 또는 ``Name$Inner``)로 바꾼다. 빈 정의와 맞춰 볼 멤버를 찾는 데 쓴다.
    후보 클래스나 그 중첩 타입이 아니면 후보 클래스의 키를 쓴다."""
    simple = cand_name.rsplit(".", 1)[-1]
    cls = fact.cls or cand_name
    pkg = cand_name.rsplit(".", 1)[0] + "." if "." in cand_name else ""
    key = cls[len(pkg):] if pkg and cls.startswith(pkg) else simple
    return key if key == simple or key.startswith(simple + "$") else simple


# ---- 상위 클래스 ------------------------------------------------------------------------------


@dataclass
class _Source:
    """읽은 자바 파일 하나. 패키지, 한 타입씩 가져온 임포트, 선언을 담는다."""
    package: str
    imports: dict[str, str]             # 단순 이름과 전체 이름
    code: str
    decls: dict[str, list[_Member]]
    wild: tuple[str, ...] = ()          # 패키지 전체를 가져온 임포트의 패키지


def _source(text: str) -> _Source:
    """자바 소스에서 패키지, import, 타입마다 선언한 멤버를 읽는다. 빈 정의와 맞는지 비교할 때 쓴다."""
    unit = oc.parse_unit("X.java", text)
    imports = {n.rsplit(".", 1)[-1]: n for static, n in unit.imports if not static and not n.endswith(".*")}
    wild = tuple(dict.fromkeys(n[:-2] for static, n in unit.imports if not static and n.endswith(".*")))
    return _Source(unit.package, imports, unit.code, _declarations(unit.code), wild)


class _Supers:
    """뷰 안의 소스 파일에서 상위 클래스를 따라가며 물려받은 메서드를 모은다.
    상위 클래스가 뷰의 파일이 아니면(라이브러리 클래스, 풀리지 않는 이름, 너무 큰 파일) 모은 목록은 닫히지 않는다."""

    def __init__(self, root: Path, original: Callable[[str], bytes | None] | None = None,
                 added: Iterable[str] = ()) -> None:
        """``original``을 주면 고쳐 쓰기 전의 프로젝트를 읽는다. 바꾼 파일은 원본 내용으로 읽고 ``added``의 파일은 없는 것으로 본다."""
        self.root = Path(root)
        self.roots = _roots(self.root)
        self.files: dict[str, _Source | None] = {}
        self.original = original
        self.added = frozenset(added)

    def _load(self, rel: str) -> _Source | None:
        """파일을 읽는다. 원본 쪽이면 이 단계가 넣기 전의 바이트를 읽고, 이 단계가 새로 만든 파일은 없는 것으로 본다."""
        if rel not in self.files:
            data: bytes | None
            if self.original is not None and rel in self.added:
                data = None
            elif self.original is not None and self.original(rel) is not None:
                data = self.original(rel)
            else:
                data = _read(self.root, rel)
            self.files[rel] = _source(oc._decode_java(data)[0]) if data is not None else None
        return self.files[rel]

    def _file(self, fqn: str) -> tuple[_Source, str, str] | None:
        """전체 이름의 타입을 담은 뷰의 파일을 찾아 (파일, 키, 경로)를 반환한다. 중첩 타입도 찾는다."""
        parts = fqn.split(".")
        for i in range(len(parts), max(len(parts) - 3, 0), -1):
            rel_tail = "/".join(parts[:i]) + ".java"
            key = "$".join(parts[i - 1:])
            for r in self.roots:
                rel = f"{r}/{rel_tail}" if r else rel_tail
                src = self._load(rel)
                if src is not None and key in src.decls:
                    return src, key, rel
        return None

    def _exact(self, package: str, name: str) -> tuple[_Source, str, str] | None:
        """패키지의 ``<name>.java`` 파일이 소스 폴더 아래에 있으면 (파일, 키, 경로)를 반환한다.
        와일드카드 import의 패키지에 상위 클래스가 있는지 볼 때 쓴다. 그 패키지에 없으면 None이다."""
        rel_tail = (package.replace(".", "/") + "/" if package else "") + name + ".java"
        for r in self.roots:
            rel = f"{r}/{rel_tail}" if r else rel_tail
            src = self._load(rel)
            if src is not None and name in src.decls:
                return src, name, rel
        return None

    def _resolve(self, src: _Source, here: str, name: str, key: str = "") -> tuple[_Source, str, str] | None:
        """``extends``에 쓴 이름을 Java가 찾는 순서로 뷰의 파일에서 찾는다. 찾지 못하면 None이다.
        단순 이름은 감싸는 타입의 멤버 타입(안쪽부터), 같은 파일의 다른 최상위 타입, 한 타입 임포트, 같은 패키지,
        패키지 전체 임포트 순서다. 타입 자신의 중첩 타입은 자기 extends 절에서 보이지 않는다."""
        name = re.sub(r"\s+", "", _outside_parens(name, "<", ">")).split(",", 1)[0]
        if not _JAVA_NAME.fullmatch(name):
            return None
        head, _, rest = name.partition(".")
        tail = ("$" + rest.replace(".", "$")) if rest else ""
        # 감싸는 타입의 멤버 타입을 안쪽부터 본다. 타입 자신은 감싸는 타입이 아니다
        outer = key.split("$")[:-1]
        while outer:
            cand = "$".join(outer) + "$" + head + tail
            if cand in src.decls:
                return src, cand, here
            outer.pop()
        if head + tail in src.decls and head != key:
            return src, head + tail, here
        if head in src.imports:
            return self._file(src.imports[head] + ("." + rest if rest else ""))
        if rest:
            found = self._file(name)
            if found is not None:
                return found
        own = self._file(f"{src.package}.{name}" if src.package else name)
        if own is not None or rest:
            return own
        hits = [h for h in (self._exact(pkg, head) for pkg in src.wild) if h is not None]
        return hits[0] if len(hits) == 1 else None

    def methods(self, src: _Source, key: str, here: str = "") -> tuple[list[_Member], bool]:
        """타입과 상위 클래스가 선언한 메서드를 모아 (메서드 목록, 닫혔는지)를 반환한다.
        상위 클래스는 SUPER_LEVELS 단계까지 읽고 같은 파일의 타입은 한 번만 본다. 다 읽지 못하면 닫히지 않은 것이다."""
        out = [x for x in src.decls.get(key, []) if x.kind == "method"]
        seen = {(here, key)}
        cur, cur_key, cur_rel = src, key, here
        for level in range(SUPER_LEVELS + 1):
            ext = _extends(cur.code, cur_key.rsplit("$", 1)[-1])
            if not ext or re.sub(r"\s+", "", ext) in ("Object", "java.lang.Object"):
                return out, True
            if level == SUPER_LEVELS:
                return out, False
            found = self._resolve(cur, cur_rel, ext, cur_key)
            if found is None:
                return out, False
            cur, cur_key, cur_rel = found
            if (cur_rel, cur_key) in seen:
                # 서로 상속하는 고리는 거기서 멈춘다
                return out, True
            seen.add((cur_rel, cur_key))
            out += [x for x in cur.decls.get(cur_key, []) if x.kind == "method"]
        return out, False


def _findings(decls: dict[str, list[_Member]], key: str, fact: BeanFact,
              inherited: tuple[list[_Member], bool] | None = None,
              asis: list[_Member] | None = None) -> list[tuple[str, str]]:
    """빈 정의 하나가 요구하는 선언 가운데 없는 것을 (종류, 이름) 목록으로 반환한다.
    setter, 중첩 속성의 getter, init, destroy, lookup 메서드는 상위 클래스가 선언해도 된다.
    상위 클래스가 뷰 밖이면 원본 클래스와 비교한다. 원본이 뷰 안에서 가졌던 멤버가 없으면 문제다.
    원본도 뷰 안에서 갖지 않았으면 알 수 없으므로 판단하지 않는다. 생성자와 factory 메서드는 클래스 자신만 본다.
    factory-bean이 있는 정의는 다른 빈의 메서드가 객체를 만들므로 이 클래스에 요구하는 것이 없다.

    ``inherited`` = (the methods of the type and its superclasses, whether that list is closed); ``None`` = the
    type's own methods, closed. ``asis`` = the methods the as-is class had within the view (its own file and the
    superclasses read the same way); ``None`` = nothing is judged on an open chain."""
    if fact.factory_bean:
        return []
    members = decls.get(key, [])
    own: dict[str, list[_Member]] = {}
    for x in members:
        if x.kind == "method":
            own.setdefault(x.name, []).append(x)
    pool, closed = inherited if inherited is not None else ([x for x in members if x.kind == "method"], True)
    methods: dict[str, list[_Member]] = {}
    for x in pool:
        methods.setdefault(x.name, []).append(x)
    before: dict[str, list[_Member]] = {}
    for x in asis or ():
        before.setdefault(x.name, []).append(x)

    def lacks(names: Iterable[str], ok: Callable[[_Member], bool]) -> bool:
        # 새 글에 없으면 문제다. 다만 상위 클래스가 뷰 밖이면 원본이 뷰 안에서 가졌던 경우만 문제다
        names = list(names)
        if any(ok(x) for n in names for x in methods.get(n, [])):
            return False
        return closed or any(ok(x) for n in names for x in before.get(n, []))

    missing: list[tuple[str, str]] = []
    for prop in fact.properties:
        head = re.split(r"[.\[]", prop, maxsplit=1)[0]
        if not _IDENT.fullmatch(head):
            continue
        if "." in prop or "[" in prop:
            if lacks(("get" + _cap(head), "is" + _cap(head)), lambda x: x.params == 0):
                missing.append(("getter", prop))
        elif lacks(("set" + _cap(head),), _is_setter):
            missing.append(("property", prop))
    for kind, name in (("init-method", fact.init_method), ("destroy-method", fact.destroy_method)):
        if name and _IDENT.fullmatch(name) and lacks((name,), lambda x: x.params == 0):
            missing.append((kind, name))
    if fact.factory_method and _IDENT.fullmatch(fact.factory_method):
        if not any(x.static for x in own.get(fact.factory_method, [])):
            missing.append(("factory-method", fact.factory_method))
    elif fact.constructor_args or fact.constructor_names:
        want = max(fact.constructor_args, len(fact.constructor_names))
        names = set(fact.constructor_names)
        if not any(not c.private and (c.params == want or (c.varargs and want >= c.params - 1))
                   and names <= set(c.names) for c in _ctors(members)):
            missing.append(("constructor", str(want)))
    for name in fact.lookup_methods:
        if lacks((name,), lambda x: True):
            missing.append(("lookup-method", name))
    return missing


def _framework_param(member: _Member, framework: Iterable[str]) -> bool:
    """매개변수 타입 가운데 프레임워크 타입이 있으면 True를 반환한다.
    타입 인수, 배열, 어노테이션, final은 빼고 본다. 전체 이름이나 단순 이름이 같으면 프레임워크 타입이다."""
    full = set(framework)
    simple = {n.rsplit(".", 1)[-1] for n in full}
    for text in member.types:
        bare = _outside_parens(text, "<", ">").replace("...", " ").replace("[", " ").replace("]", " ")
        words = [w for w in re.findall(r"[A-Za-z_$][\w$.]*", bare) if w != "final"]
        if not words:
            continue
        # 전체 이름으로 쓴 타입은 이름 전체가 같아야 하고, 단순 이름은 단순 이름끼리 비교한다
        if words[-1] in full if "." in words[-1] else words[-1] in simple:
            return True
    return False


def _keeps(old: dict[str, list[_Member]], new: dict[str, list[_Member]], framework: Iterable[str] = (),
           inherited: Callable[[str], tuple[list[_Member], bool]] | None = None,
           constructors: bool = True) -> list[tuple[str, str, str]]:
    """원본이 선언한 public setter와 생성자 매개변수 수 가운데 새 글에 없는 것을 (타입, 종류, 이름이나 수)로 반환한다.
    빈 정의의 모양을 읽지 않는다. 매개변수 타입이 프레임워크 타입인 멤버는 그대로 남길 수 없으므로 세지 않는다.
    setter는 뷰 안의 상위 클래스가 선언해도 된다. 뷰 밖의 상위 클래스는 대신하지 못한다.
    ``constructors``가 False면 생성자는 보지 않는다.

    Every type of the as-is file counts (the keys of ``old``: top-level and nested types). ``inherited(key)`` =
    the new methods of that type with its superclasses and whether the list is closed; ``None`` = the type's own
    methods, closed."""
    framework = tuple(framework)
    out: list[tuple[str, str, str]] = []
    for key in sorted(old):
        before, after = old[key], new.get(key, [])
        pool, _closed = inherited(key) if inherited is not None else ([x for x in after if x.kind == "method"], True)
        have = {x.name for x in pool if _is_setter(x)}
        want = {x.name for x in before if _is_setter(x) and not _framework_param(x, framework)}
        for name in sorted(want - have):
            out.append((key, "setter", name))
        if not constructors:
            continue
        now = _ctors(after)
        for c in _ctors(before):
            if _framework_param(c, framework):
                continue
            if c.varargs:
                ok = any(x.varargs for x in now)
            else:
                ok = any(x.params == c.params or (x.varargs and c.params >= x.params - 1) for x in now)
            if not ok and (key, "constructor", str(c.params)) not in out:
                out.append((key, "constructor", str(c.params)))
    return out


def bean_mismatch(view: View, cand: Candidate) -> list[str]:
    """빈 정의가 요구하는데 옮겨 쓴 클래스가 선언하지 않는 것을 한 문장씩 반환한다. 빈 목록이면 맞는다.
    setter는 public이고 매개변수 하나에 static이 아니어야 하고, 생성자는 인수 수와 이름이 맞고 private이 아니어야 한다.
    init, destroy 메서드는 매개변수가 없고 factory 메서드는 static이어야 한다. lookup 메서드는 선언되어 있어야 한다.
    생성자와 factory 메서드가 아닌 멤버는 뷰 안의 상위 클래스가 선언해도 된다. 상위 클래스가 뷰 밖이면 판단하지 않는다.
    빈 정의가 없어도 원본이 선언한 public setter는 모두 남아 있어야 한다. 하위 클래스의 빈 정의가 쓸 수 있다.
    빈 정의가 하나라도 있으면 원본의 생성자 매개변수 수도 남아 있어야 한다.
    extends가 그대로인 클래스는 원본에도 없던 멤버를 문제로 보지 않는다."""
    try:
        return _bean_mismatch(view, cand)
    except Exception as e:  # noqa: BLE001
        return [f"the bean check could not run ({e.__class__.__name__})"]


def _bean_mismatch(view: View, cand: Candidate) -> list[str]:
    """고쳐 쓴 클래스가 원래 빈 정의로도 만들어지는지 확인한다. 맞지 않는 점을 LLM에 보여 줄 영어 문장으로 반환한다.
    빈 정의가 쓰는 setter, 생성자, 초기화 메서드 등이 없으면 문제다. 원본에도 없던 것은 문제로 보지 않는다.
    원본이 선언한 setter를 없앤 것도 문제다. 다른 XML이 그 setter를 쓸 수 있다.
    빈 목록이면 맞지 않는 점이 없다."""
    data = _read(view.root, cand.file)
    if data is None:
        return [f"{cand.file}: the class file cannot be read"]
    new_src = _source(oc._decode_java(data)[0])
    orig = view.original(cand.file)
    # 원본 쪽은 따로 읽는다. 같은 글이어도 상위 클래스는 넣기 전의 파일에서 찾는다
    old_src = _source(oc._decode_java(orig if orig is not None else data)[0])
    # 새 글은 지금의 뷰에서, 원본은 이 단계가 넣기 전의 파일에서 상위 클래스를 읽는다
    supers = _Supers(view.root)
    added = [rel for rels in view.ported().values() for rel in rels[1:]]
    supers_asis = _Supers(view.root, original=view.original, added=added)
    memo: dict[tuple[int, str], tuple[list[_Member], bool]] = {}

    def inherited(src: _Source, key: str) -> tuple[list[_Member], bool]:
        mk = (id(src), key)
        if mk not in memo:
            memo[mk] = (supers_asis if src is old_src else supers).methods(src, key, cand.file)
        return memo[mk]
    out: list[str] = []
    for fact in cand.beans:
        key = _type_key(cand.name, fact)
        simple = key.rsplit("$", 1)[-1]
        same_base = _extends(new_src.code, simple) == _extends(old_src.code, simple)
        before = set(_findings(old_src.decls, key, fact, inherited(old_src, key))) if same_base else set()
        label = f"bean {fact.name or '(no name)'} in {fact.file}"
        asis_pool = inherited(old_src, key)[0]
        for kind, name in _findings(new_src.decls, key, fact, inherited(new_src, key), asis_pool):
            if (kind, name) in before:
                continue
            head = _cap(re.split(r"[.\[]", name, maxsplit=1)[0])
            if kind == "property":
                line = (f"{label}: property {name} needs a public method set{head} with exactly one parameter, not "
                        "static, declared in the class or in a superclass that is part of your answer or of the "
                        "project")
            elif kind == "getter":
                line = f"{label}: property {name} needs a method get{head}() without parameters"
            elif kind == "constructor":
                line = (f"{label}: {name} constructor arguments need a constructor of {key.replace('$', '.')} with "
                        f"exactly {name} parameters that is not private")
                if fact.constructor_names:
                    line += f" and has parameters named {', '.join(fact.constructor_names)}"
            elif kind == "factory-method":
                line = f"{label}: factory-method {name} needs a static method {name}"
            elif kind == "lookup-method":
                line = f"{label}: lookup-method {name} needs a method {name} declared in the class"
            else:
                line = f"{label}: {kind} {name} needs a method {name}() without parameters"
            if line not in out:
                out.append(line)
    # 빈 정의가 없는 후보도 setter는 지킨다. 생성자는 빈 정의가 있을 때만 본다
    for key, kind, what in _keeps(old_src.decls, new_src.decls, cand.framework_types,
                                  lambda k: inherited(new_src, k), constructors=bool(cand.beans)):
        shown = key.replace("$", ".")
        if kind == "setter" and cand.beans:
            line = (f"{shown} must keep a public method {what} with one parameter: its original declares it and the "
                    "port keeps the setters of a class that is defined as a bean; declare it in the class or in a "
                    "superclass that is part of your answer or of the project; the parameter's type may change")
        elif kind == "setter":
            line = (f"{shown} must keep a public method {what} with one parameter: its original declares it, and a "
                    "bean definition of a subclass or another XML file may set the property through it; declare it "
                    "in the class or in a superclass that is part of your answer or of the project; the parameter's "
                    "type may change")
        else:
            line = (f"{shown} must keep a constructor with {what} parameters: its original declares one and the port "
                    "keeps the constructors of a class that is defined as a bean; the parameters' types may change")
        if line not in out:
            out.append(line)
    return out


# ---- javax 이름 ------------------------------------------------------------------------------


def rename_javax(text: str) -> tuple[str, int]:
    """자바 소스 글 전체에서 분석기 표에 있는 javax EE 이름을 jakarta로 바꾼다. (바꾼 글, 바꾼 수)를 반환한다.
    더 긴 이름의 일부는 바꾸지 않는다. 한 번만 훑는다. 바꿀 것이 없으면 받은 글을 그대로 반환한다.

    The analyzer's token pattern and table (``sbmig.analyze.jsp``, ``jakarta_packages.yml``) and the longest-prefix
    rule of ``javax_ee_token``; comments and strings are part of the text. A name with more than ``TOKEN_SEGMENTS``
    segments is not a package name and is left alone (it keeps the prefix search linear)."""
    try:
        from sbmig.analyze.jsp import jakarta_rules
        from sbmig.restructure.jsp_jakarta import JAVAX_TOKEN_RE, jakarta_targets
        if "javax" not in text:
            return text, 0
        by_from = dict(jakarta_rules())
        if not by_from:
            return text, 0
        targets = jakarta_targets()
        out: list[str] = []
        pos = n = 0
        for m in JAVAX_TOKEN_RE.finditer(text):
            token = m.group(0)
            parts = token.split(".")
            if len(parts) > TOKEN_SEGMENTS:
                continue
            new = None
            for i in range(len(parts) - 1, 1, -1):
                frm = ".".join(parts[:i])
                rec = by_from.get(frm)
                if rec is None:
                    continue
                rest = parts[i:]
                if rec or rest[0] == "*" or rest[0][:1].isupper():
                    to = targets.get(frm) or "jakarta" + frm[len("javax"):]
                    new = to + token[len(frm):]
                break
            if not new or new == token:
                continue
            out.append(text[pos:m.start()])
            out.append(new)
            pos = m.end()
            n += 1
        if not n:
            return text, 0
        out.append(text[pos:])
        return "".join(out), n
    except Exception:  # noqa: BLE001 - 표를 읽지 못하면 바꾸지 않는다
        return text, 0


# ---- 계획 ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanClass:
    """결과 트리에 새로 넣을 클래스 하나."""
    name: str
    dest: str                                   # 결과 루트 기준 경로. 옮기기가 정한 경로다
    how: str                                    # ported, unchanged, renamed, adapted 가운데 하나
    data: bytes
    helpers: tuple[tuple[str, bytes], ...] = ()  # 함께 넣을 새 타입 파일의 (결과 경로, 바이트)
    beans: tuple[str, ...] = ()                 # 이 클래스 덕분에 되살아나는 빈 이름
    source: str = ""                            # 올린 트리에서 이 클래스의 경로. 뷰 기준이고 모르면 빈 문자열


@dataclass(frozen=True)
class PlanFile:
    """결과 트리에 쓸 빈 설정 파일이나 properties 파일 하나."""
    dest: str
    data: bytes
    kind: str                                   # replace(첫 옮기기와 바이트가 다름), new(첫 옮기기가 쓰지 않음)
    beans: tuple[str, ...] = ()                 # 이 파일에서 되살아나는 빈 이름
    first: bytes | None = None                  # 첫 옮기기가 쓴 바이트. new면 None


@dataclass(frozen=True)
class RestoredBean:
    """첫 옮기기에서 빠졌다가 다시 계산한 옮기기에서 남는 빈 정의 하나."""
    name: str
    cls: str
    file: str                                   # 원본 설정 파일
    dest: str = ""                              # 그 설정 파일의 결과 경로. 모르면 빈 문자열
    owner: str = ""                             # 이 빈을 되살린 클래스. 모르면 빈 문자열


@dataclass
class PortPlan:
    """첫 옮기기와 다시 계산한 옮기기의 차이. 결과 트리에 반영할 내용이다."""
    classes: list[PlanClass] = field(default_factory=list)
    context: list[PlanFile] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)            # 다시 계산한 @ImportResource 목록
    left: list[dict[str, str]] = field(default_factory=list)    # 아직 빠진 후보와 앞서 옮길 수 있던 클래스
    result: ConvertResult | None = None                         # 다시 계산한 결과
    first_imports: list[str] = field(default_factory=list)      # 첫 옮기기의 @ImportResource 목록
    boot_module: str = ""
    app_path: str = ""                                          # 생성한 애플리케이션 클래스의 결과 경로
    yml_path: str = ""                                          # 생성한 application.yml의 결과 경로
    restored: list[RestoredBean] = field(default_factory=list)
    first_result: ConvertResult | None = None                   # 첫 옮기기의 결과
    # 계획을 믿을 수 없는 이유. 하나라도 있으면 반영하지 않는다. 이름과 경로만 담는다
    problems: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        """결과 프로젝트에 반영할 클래스, 설정 파일, import 변경이 하나도 없으면 True를 반환한다."""
        return not self.classes and not self.context and self.imports == self.first_imports


def _bean_key(row: LeftRow) -> tuple[str, str, str]:
    """두 옮기기 결과에서 같은 빈의 행을 짝지을 키(파일, 이름, 클래스)를 만든다."""
    return (str(row.file), str(row.name), str(row.cls))


def _restored(first: Any, now: Any) -> list[tuple[str, str, str, str]]:
    """클래스를 고쳐 쓴 덕분에 다시 살아난 빈을 (파일, 이름, 클래스, ref)로 반환한다.
    첫 옮기기에서는 빠졌지만 다시 계산한 옮기기에서는 빠지지 않은 빈이다."""
    def rows(rec: Any) -> list[LeftRow]:
        return [r for r in (getattr(_ctx(rec), "rows", None) or []) if r.kind == KIND_BEAN]
    left_now = Counter(_bean_key(r) for r in rows(now))
    out: list[tuple[str, str, str, str]] = []
    for r in rows(first):
        k = _bean_key(r)
        if left_now.get(k, 0) > 0:
            left_now[k] -= 1
            continue
        out.append((*k, str(r.ref)))
    return out


def plan(view: View, first: Any, now: Any, ported: Mapping[str, list[str]]) -> PortPlan:
    """첫 옮기기와 다시 계산한 옮기기의 차이를 결과 트리에 반영할 계획으로 반환한다.
    클래스는 내용으로 나눈다. 원본 그대로면 unchanged, javax 이름만 바꿨으면 renamed다.
    LLM이 바꾼 후보는 ported, 후보가 아닌데 고쳐 쓴 클래스는 adapted다. 예외를 던지지 않는다.
    계산하지 못했거나 두 옮기기가 맞지 않으면 ``problems``에 이유를 남긴다. 그런 계획은 반영하지 않는다."""
    try:
        out = _plan(view, first, now, ported)
    except Exception as e:  # noqa: BLE001 - 계산하지 못하면 반영하지 않을 계획으로 돌려준다
        out = PortPlan(result=getattr(now, "result", None), first_result=getattr(first, "result", None))
        out.problems = [f"the plan could not be computed ({e.__class__.__name__})"]
    out.problems = _capped(out.problems)
    return out


PROBLEM_CHARS = 300                     # 문제 한 줄의 최대 길이
PROBLEMS_CAP = 20                       # 남기는 문제 줄 수의 상한


def _capped(lines: list[str]) -> list[str]:
    """문제 줄을 한 줄 300자, 20줄로 줄인다. 넘친 줄은 개수만 한 줄로 남긴다."""
    out = [str(x)[:PROBLEM_CHARS] for x in lines[:PROBLEMS_CAP]]
    if len(lines) > PROBLEMS_CAP:
        out.append(f"({len(lines) - PROBLEMS_CAP} more)")
    return out


def _plan(view: View, first: Any, now: Any, ported: Mapping[str, list[str]]) -> PortPlan:
    """첫 옮기기와 다시 계산한 옮기기를 비교해, 결과 프로젝트에 더하거나 바꿀 것을 계획으로 만든다. 파일은 쓰지 않는다.
    - 새로 옮길 수 있게 된 클래스와, 그 클래스와 함께 만든 새 타입
    - 새로 생기거나 내용이 달라진 빈 설정 파일, 다시 살아난 빈
    - 끝내 옮기지 못한 클래스와 이유
    첫 옮기기의 클래스가 빠지거나 경로가 달라지면 ``problems``에 남긴다. 그런 계획은 반영하지 않는다."""
    own1, own2 = _own(first), _own(now)
    ctx1, ctx2 = _ctx(first), _ctx(now)
    res = getattr(now, "result", None)
    out = PortPlan(result=res, first_result=getattr(first, "result", None),
                   imports=list(getattr(ctx2, "imports", None) or []),
                   first_imports=list(getattr(ctx1, "imports", None) or []),
                   boot_module=str(getattr(now, "boot_module", "") or getattr(own2, "module", "") or ""))
    ident = getattr(res, "identity", None)
    if ident is not None:
        from sbmig.fwconvert.skeleton import application_class
        layout = Layout(ident)
        out.app_path = layout.java_path(layout.pkg, application_class(layout))
        out.yml_path = f"{ident.modules.boot}/src/main/resources/application.yml"
    if own1 is None or own2 is None:
        missing = " and ".join(n for n, o in (("first", own1), ("recomputed", own2)) if o is None)
        out.problems.append(f"the {missing} carry has no class result")
        return out
    # 첫 옮기기가 쓴 클래스는 다시 계산해도 같은 경로에 있어야 한다. 아니면 기록이 트리와 어긋난다
    for name, dest in sorted(own1.carried.items()):
        again = own2.carried.get(name)
        if again is None:
            out.problems.append(f"{name}: carried by the first carry at {dest}, not carried any more")
        elif again != dest:
            out.problems.append(f"{name}: carried by the first carry at {dest}, now at {again}")
    cands = {r.name for r in own1.rows if r.kind == KIND_CLASS and r.why == "uses-framework"}
    text_of = {f.path: f.text for f in own2.files if getattr(f, "data", None) is None and f.path.endswith(".java")}
    roots = _roots(view.root)
    boot = out.boot_module
    dest_to_name = {d: n for n, d in own2.carried.items()}
    # 넣은 클래스의 새 타입 파일을 결과 경로로 바꿔 주인을 정한다
    helper_owner: dict[str, str] = {}
    for name, rels in ported.items():
        for rel in list(rels)[1:]:
            root = _source_root(rel, roots)
            tail = rel[len(root) + 1:] if root else rel
            dest = f"{boot}/src/main/java/{tail}"
            hname = dest_to_name.get(dest)
            if hname:
                helper_owner[hname] = name
    new = sorted(n for n in own2.carried if n not in own1.carried)
    restored = _restored(first, now)
    sources = dict(getattr(ctx2, "sources", None) or {})
    file_dest = {src: dest for dest, src in sources.items()}
    names = set(new)
    beans_of: dict[str, list[str]] = {}
    for file, bname, cls, ref in restored:
        owner = cls if cls in names else (ref if ref in names else "")
        owner = helper_owner.get(owner, owner)
        out.restored.append(RestoredBean(name=bname, cls=cls, file=file, dest=file_dest.get(file, ""), owner=owner))
        if owner:
            beans_of.setdefault(owner, []).append(bname)
    for name in new:
        if name in helper_owner:
            continue
        dest = own2.carried[name]
        text = text_of.get(dest)
        if text is None:
            out.problems.append(f"{name}: carried at {dest} but the recomputed carry holds no text for it")
            continue
        data = text.encode("utf-8", "surrogatepass")
        how = ""
        if name in ported:
            rel = list(ported[name])[0]
            orig = view.original(rel)
            rule = oc._decode_java(orig)[0].encode("utf-8", "surrogatepass") if orig is not None else None
            if data != rule:
                how = "ported" if name in cands else "adapted"
        if not how:
            renamed, n = rename_javax(text)
            if n:
                how, data = "renamed", renamed.encode("utf-8", "surrogatepass")
            else:
                how = "unchanged"
        helpers = tuple(sorted((own2.carried[h], text_of.get(own2.carried[h], "").encode("utf-8", "surrogatepass"))
                               for h, o in helper_owner.items() if o == name and own2.carried.get(h) in text_of))
        row = own1.left.get(name)
        out.classes.append(PlanClass(name=name, dest=dest, how=how, data=data, helpers=helpers,
                                     beans=tuple(beans_of.get(name, ())),
                                     source=(_clean(getattr(row, "file", "")) or "") if row is not None else ""))
    first_files = {f.path: _bytes_of(f) for f in (getattr(ctx1, "files", None) or [])}
    now_paths = {f.path for f in (getattr(ctx2, "files", None) or [])}
    for path in sorted(set(first_files) - now_paths):
        out.problems.append(f"{path}: written by the first carry, not by the recomputed carry")
    for f in getattr(ctx2, "files", None) or []:
        data = _bytes_of(f)
        before = first_files.get(f.path)
        if before is not None and before == data:
            continue
        src = sources.get(f.path, "")
        beans = tuple(b.name for b in out.restored if src and b.file == src)
        out.context.append(PlanFile(dest=f.path, data=data, kind="new" if before is None else "replace",
                                    beans=beans, first=before))
    for name, row in sorted(own2.left.items()):
        if name in cands or row.why == "port-failed" or name in ported:
            out.left.append({"name": name, "why": row.why, "note": row.ref})
    return out


def _bytes_of(f: Any) -> bytes:
    """생성 파일 레코드가 실제로 쓸 바이트를 반환한다. 바이트로 옮긴 파일은 그대로, 텍스트 파일은 UTF-8로 바꾼다."""
    data = getattr(f, "data", None)
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    return str(getattr(f, "text", "")).encode("utf-8")


# ---- 결과 트리에 쓰기 ------------------------------------------------------------------------


@dataclass
class Applied:
    """결과 트리에 쓴 결과."""
    written: list[str] = field(default_factory=list)            # 만들거나 고친 결과 경로
    skipped: list[dict[str, str]] = field(default_factory=list)  # 쓰지 않은 것. kind, name, why, 그 밖의 이름
    beans: list[str] = field(default_factory=list)              # 되살린 빈 이름
    context_files: list[str] = field(default_factory=list)      # 만들거나 고친 설정 파일


def _under(path: str, boot: str) -> bool:
    """경로가 boot 모듈 안이면 True를 반환한다. 반영은 이 모듈 밖에 아무것도 쓰지 않는다."""
    clean = _clean(path)
    return bool(clean) and bool(boot) and clean.startswith(boot.rstrip("/") + "/")


def apply(tree: Path, plan: PortPlan, *, baseline: Callable[[str], bytes | None]) -> Applied:
    """계획을 결과 트리에 쓴다. 클래스는 새로 만들기만 하고, 이미 있는 경로의 클래스는 ``collision``으로 건너뛴다.
    설정 파일은 모두 쓰거나 하나도 쓰지 않는다. 바꿀 파일의 바이트가 ``baseline``과 다르거나, 새 파일 자리가 있거나,
    생성한 애플리케이션 클래스나 application.yml이 생성한 모양이 아니면 하나도 쓰지 않고 그 빈을 ``not-restored``로 남긴다.
    클래스를 하나라도 건너뛰면 설정 파일도 쓰지 않는다. 중간에 실패하면 만든 것을 지우고 ``PortApplyError``를 던진다.
    ``problems``가 있는 계획은 아무것도 쓰지 않고 ``PortApplyError``를 던진다.

    Nothing outside the boot module is touched; nothing that exists is deleted or renamed. ``baseline(dest)`` gives
    the bytes of a path at the conversion commit (``None`` = unknown: the file is not replaced). A plan with
    ``problems`` is refused with ``PortApplyError`` before anything is written."""
    tree = Path(tree)
    boot = plan.boot_module
    if plan.problems:
        # 믿을 수 없는 계획은 아무것도 쓰지 않고 거절한다
        raise PortApplyError("the plan has problems and is not applied: " + "; ".join(plan.problems[:3]))
    done = Applied()
    w = _Writes(tree)
    try:
        ok_classes: list[PlanClass] = []
        for pc in plan.classes:
            paths = [pc.dest] + [d for d, _ in pc.helpers]
            bad = next((d for d in paths if not _under(d, boot) or not d.endswith(".java")), None)
            if bad is not None:
                done.skipped.append({"kind": "class", "name": pc.name, "why": "collision", "dest": bad})
                continue
            taken = next((d for d in paths if _safe(tree, d, exist=False) is None), None)
            if taken is not None:
                done.skipped.append({"kind": "class", "name": pc.name, "why": "collision", "dest": taken})
                continue
            ok_classes.append(pc)
        ctx_ok, edits = _context_ready(tree, plan, baseline, bool(done.skipped))
        for pc in ok_classes:
            for dest, data in [(pc.dest, pc.data), *pc.helpers]:
                w.create(dest, data)
                done.written.append(dest)
        if ctx_ok:
            for pf in plan.context:
                if pf.kind == "new":
                    w.create(pf.dest, pf.data)
                else:
                    w.replace(pf.dest, pf.data, baseline(pf.dest) or b"")
                done.written.append(pf.dest)
                done.context_files.append(pf.dest)
            for dest, (old, new) in edits.items():
                w.replace(dest, new, old)
                done.written.append(dest)
            done.beans = [b.name for b in plan.restored]
        else:
            for b in plan.restored:
                done.skipped.append({"kind": "bean", "name": b.name, "why": "not-restored", "cls": b.cls,
                                     "file": b.file, "dest": b.dest})
        return done
    except Exception as e:  # noqa: BLE001 - 쓰다가 실패하면 만든 것을 지우고 알린다
        left = w.undo()
        raise PortApplyError(f"the port could not be written ({e.__class__.__name__}: {e})"
                             + (f"; not undone: {', '.join(left)}" if left else "")) from None


def _context_ready(tree: Path, plan: PortPlan, baseline: Callable[[str], bytes | None],
                   class_skipped: bool) -> tuple[bool, dict[str, tuple[bytes, bytes]]]:
    """빈 설정 파일을 모두 쓸 수 있는지 쓰기 전에 확인한다. 하나라도 쓸 수 없으면 (False, 빈 dict)이다.
    그때 호출하는 쪽은 빈 설정과 애플리케이션 파일을 그대로 두고 클래스만 쓴다.
    클래스를 하나라도 건너뛰었거나, 새 파일의 경로에 이미 파일이 있거나, 바꿀 파일이 전환 직후의 내용(``baseline``)과
    다르면 쓸 수 없다. 애플리케이션 클래스나 application.yml을 고칠 수 없을 때도 같다.
    쓸 수 있으면 함께 고칠 애플리케이션 클래스와 application.yml의 (전, 후) 바이트를 경로별로 반환한다."""
    from sbmig.fwconvert.skeleton import import_resource_edit, overriding_edit
    if not plan.context and plan.imports == plan.first_imports:
        return not class_skipped, {}
    if class_skipped:
        return False, {}
    boot = plan.boot_module
    for pf in plan.context:
        if not _under(pf.dest, boot):
            return False, {}
        if pf.kind == "new":
            if _safe(tree, pf.dest, exist=False) is None:
                return False, {}
        else:
            try:
                base = baseline(pf.dest)
            except Exception:  # noqa: BLE001
                base = None
            cur = _read(tree, pf.dest, max(len(pf.data), len(base or b"")) + 1) if base is not None else None
            if base is None or cur is None or cur != base:
                return False, {}
    edits: dict[str, tuple[bytes, bytes]] = {}
    if plan.imports != plan.first_imports:
        if not plan.imports or not _under(plan.app_path, boot) or not _under(plan.yml_path, boot):
            return False, {}
        app = _read(tree, plan.app_path)
        yml = _read(tree, plan.yml_path)
        if app is None or yml is None:
            return False, {}
        try:
            new_app = import_resource_edit(app.decode("utf-8"), plan.imports)
            new_yml = overriding_edit(yml.decode("utf-8"))
        except UnicodeDecodeError:
            return False, {}
        if new_app is None or new_yml is None:
            return False, {}
        if new_app.encode("utf-8") != app:
            edits[plan.app_path] = (app, new_app.encode("utf-8"))
        if new_yml.encode("utf-8") != yml:
            edits[plan.yml_path] = (yml, new_yml.encode("utf-8"))
    return True, edits


# ---- 빌드 실패의 원인과 최종 결과 ---------------------------------------------------------------


def blame(plan: PortPlan, files: Iterable[str]) -> tuple[list[str], bool]:
    """빌드 오류가 난 파일로 책임 있는 클래스를 찾는다. (클래스 이름 목록, 모두 설명되는지)를 반환한다.
    오류 파일이 하나도 없거나 이 단계가 쓴 클래스 파일이 아닌 파일이 있으면 설명되지 않는 것이다.

    A file may be relative to the result root or absolute; an absolute one matches a planned path by its suffix."""
    try:
        owner: dict[str, str] = {}
        for pc in plan.classes:
            owner[pc.dest] = pc.name
            for d, _ in pc.helpers:
                owner[d] = pc.name
        names: set[str] = set()
        seen = False
        clear = True
        for raw in files:
            f = str(raw or "").replace("\\", "/").strip()
            if not f:
                continue
            seen = True
            hit = owner.get(f.lstrip("./")) or next((n for d, n in owner.items() if f.endswith("/" + d)), "")
            if hit:
                names.add(hit)
            else:
                clear = False
        return sorted(names), seen and clear
    except Exception:  # noqa: BLE001
        return [], False


def final_result(plan: PortPlan, applied: Applied) -> ConvertResult:
    """반영한 뒤의 결과 트리를 설명하는 전환 결과를 반환한다. 다시 계산한 결과에 쓰지 않은 것을 더한다.
    되살리지 못한 빈은 ``not-restored`` 행이 되고, 건너뛴 클래스는 ``collision`` 행이 된다.

    When the context part was not written, the context files, imports and counts are the first carry's (that is
    what the tree holds) and every restored bean is a ``not-restored`` row."""
    base = plan.result if plan.result is not None else ConvertResult()
    res = copy.copy(base)
    own = copy.copy(base.own) if base.own is not None else None
    ctx = copy.copy(base.context) if base.context is not None else None
    skipped_classes = [s for s in applied.skipped if s.get("kind") == "class"]
    skipped_beans = [s for s in applied.skipped if s.get("kind") == "bean"]
    if own is not None:
        own.carried = dict(own.carried)
        own.left = dict(own.left)
        own.rows = list(own.rows)
        own.files = list(own.files)
        own.stereotyped = dict(own.stereotyped)
        for s in skipped_classes:
            name = s.get("name", "")
            dest = own.carried.pop(name, s.get("dest", ""))
            own.stereotyped.pop(name, None)
            helpers = {d for pc in plan.classes if pc.name == name for d, _ in pc.helpers}
            own.files = [f for f in own.files if f.path != dest and f.path not in helpers]
            for h in [n for n, d in own.carried.items() if d in helpers]:
                own.carried.pop(h, None)
            row = LeftRow(KIND_CLASS, name, "collision", file="", ref=dest)
            own.left[name] = row
            own.rows.append(row)
    if ctx is not None:
        ctx.rows = list(ctx.rows)
        ctx.counts = dict(ctx.counts)
        written = set(applied.context_files)
        if skipped_beans or (plan.context and not written):
            first_ctx = getattr(plan.first_result, "context", None)
            if first_ctx is not None:
                ctx.files = list(first_ctx.files)
                ctx.imports = list(first_ctx.imports)
                ctx.counts = dict(first_ctx.counts)
                ctx.sources = dict(getattr(first_ctx, "sources", {}) or {})
        for s in skipped_beans:
            ctx.rows.append(LeftRow(KIND_BEAN, s.get("name", ""), "not-restored", cls=s.get("cls", ""),
                                    file=s.get("file", ""), ref=s.get("dest", "")))
    res.own, res.context = own, ctx
    return res


def framework_jars(first: Any) -> list[Path]:
    """첫 옮기기가 읽은 프레임워크 jar 가운데 파일로 있는 것의 경로를 반환한다.
    저장소에서 받아 실행 폴더에 파일로 둔 jar도 넣는다.
    분류자가 붙은 jar는 로컬 저장소의 것이든 받은 것이든 읽은 jar 뒤에 넣는다. 보통 파일만 넣고 같은 경로는 한 번만 넣는다.

    Members: ``FrameworkTypes.jar_files`` then ``classifier_jars`` (docs/INTERFACES.md "v2.1z-dx", "v2.1z-dy")."""
    out: list[Path] = []
    try:
        fw = _fw(first)
        raws = list(getattr(fw, "jar_files", None) or []) + list(getattr(fw, "classifier_jars", None) or [])
        for raw in raws:
            p = Path(str(raw))
            try:
                if stat.S_ISREG(os.lstat(p).st_mode) and p not in out:
                    out.append(p)
            except OSError:
                continue
    except Exception:  # noqa: BLE001
        return out
    return out


OWN_NAMES_CAP = 5_000            # own_names가 돌려주는 이름 수의 상한


def own_names(first: Any, package: str) -> tuple[str, ...]:
    """첫 옮기기가 아는 프로젝트 클래스 가운데 패키지가 ``package``인 것의 단순 이름을 반환한다.
    옮긴 클래스와 남긴 클래스를 모두 본다. 이름순이고 5,000개까지다. 읽지 못하면 빈 튜플이다.

    The same two maps `_Universe` reads (`first.result.own.carried` / `.left`, keys = full class names); a
    package of "" means the default package (names without a dot)."""
    try:
        want = str(package)
        own = _own(first)
        names: set[str] = set()
        for part in (getattr(own, "carried", None), getattr(own, "left", None)):
            if not isinstance(part, Mapping):
                continue
            for full in part:
                full = str(full)
                pkg, _, simple = full.rpartition(".")
                if pkg == want and simple:
                    names.add(simple)
        return tuple(sorted(names)[:OWN_NAMES_CAP])
    except Exception:  # noqa: BLE001 - 읽지 못하면 아무 이름도 주지 않는다
        return ()


def adapt_candidate(view: Any, now: Any, name: str) -> Candidate | None:
    """컴파일 오류를 고쳐 쓸 클래스를 ``View.put``에 넘길 모양으로 반환한다. 찾지 못하면 None이다.
    ``view``는 ``View``나 뷰 폴더다. ``now``는 그 클래스를 옮기거나 빠뜨린 옮기기 결과다.

    The same as ``class_target(view_root, now, name)``; kept for the step's call shape."""
    root = view.root if isinstance(view, View) else Path(view)
    return class_target(root, now, name)
