"""다시 쓸 클래스가 쓰는 프레임워크 멤버의 본문을 `javap -v -p`로 읽어 LLM에 보여 줄 글로 만드는 모듈.
실패하면 어떤 경우든 빈 결과를 반환한다.

Contract: out/scratch/portbody/CONTRACT.md (v2.1z-dw), part 2; docs/INTERFACES.md "v2.1z-dw" once the PM files it.

`used_members(java_home, jars, types, source, …) -> MemberFacts`.

* Reading: the jars' file lists are read here (own central-directory reader, regular files of at most 256 MiB,
  at most `MAX_ENTRIES` entries); a class is asked of `javap` only when its entry is in a list. `javap` runs
  through `sbmig.port.signatures.run_javap` (mode `bodies` = `-v -p`, UTF-8 options), at most `MAX_CHILDREN`
  children per call, each with the time left of ONE deadline and a raw cap of `MAX_BYTES`. Round 1 reads the
  asked types; later rounds read what the selection still needs (superclasses, superinterfaces, owners of other
  framework types). A capped output loses its last class (it may be cut). A timeout or no output in round 1 =
  `MemberFacts()`; later, what could not be read is listed as not shown when the bytecode names it. Every phase
  (jar lists, the source scan, parsing, selection, the text) checks the same deadline; past it = `MemberFacts()`.
* Order of work. (1) Every type about to be asked is read from the jar first (`_class_info`) and given to `javap`
  only when it is "clean": no Utf8 text that `javap` prints raw holds a line break or another control character,
  so nothing in a class file can put a line into the output. A type that cannot be read, is not clean, or is
  named twice in one jar gets ONE label `Simple.*` in `not_shown`. (2) A child's output is believed only when
  every class in it is complete, was asked, and carries at its fixed place (the line after `Last modified`) the
  SHA-256 (JDK 18+) or MD5 (JDK 8, 11) of the very bytes checked in (1); otherwise the whole output is dropped
  and each of its types gets `Simple.*`. So a class is shown from proven text or not at all. A type the cap cut
  off, or one `javap` did not print, also gets `Simple.*`. Lines are split at `\n` only.
* Strings are never taken from what `javap` prints (it trims trailing blanks, and its escaping differs between
  versions): a string operand (`ldc #N`) and a String bootstrap argument (`#N`) are rendered from entry N of the
  checked class file. One rendering, a Java string literal (`_literal`). A method handle argument is read in both
  forms (`REF_invokeStatic a/B.m:(…)` on JDK 9+, `invokestatic a/B.m:(…)` on JDK 8); one that cannot be read
  hides the member that holds the `invokedynamic`.
* The jar reader finds the end record as the JDK does (the last one whose comment reaches the end of the file).
* A class that also exists under `META-INF/versions/<N>/` in any jar: its body depends on the runtime, so its
  used members are not shown. A block with a line longer than `MAX_LINE` is not shown.
* Parsing is one pass over lines; each line is cut at `_PARSE_LINE` characters before any pattern touches it, and
  every pattern is anchored and has no nested repetition (no backtracking over a long line). The source scan is
  one tokenisation and two forward passes; a dotted name is read for at most `_NAME_PARTS` parts.
* Selection, order and text: the contract's rules 1 to 6, order (a) to (f). Labels `Simple.name`,
  `Simple.<init>`, `Simple.<clinit>`; when two types the call met share a simple name, their labels use the
  fully qualified name. The books are kept by (type, member), labels are made only for the result. Rule 5 walks
  the superclass and the superinterfaces (level by level, the superclass first), up to 3 levels. A block is the
  method as `javap -c` prints it (the `-v` code lines moved two columns left; descriptor, flags, stack sizes,
  line and variable tables, stack maps and other attributes dropped) and one `bootstrap #N:` line per
  `invokedynamic` entry the block uses (the bootstrap method's name, then its arguments).
"""
from __future__ import annotations

import bisect
import hashlib
import logging
import os
import re
import stat
import struct
import sys
import time
import unicodedata
import zlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from sbmig.fwconvert.owncarry import strip_java
from sbmig.port.signatures import (
    MAX_TYPES,
    javap_tool,
    prints_exact_constants,
    run_javap,
    valid_jar_paths,
    valid_type_names,
)

log = logging.getLogger("sbmig.port")

MAX_CHILDREN = 4
MAX_BYTES = 8 * 1024 * 1024
MAX_JAR_BYTES = 256 * 1024 * 1024
MAX_ENTRIES = 300_000
MAX_LABELS = 40
NOT_SHOWN_NAMES = 20
MAX_LINE = 2000
MAX_LABEL = 200
MAX_SOURCE = 2_000_000
CLOSURE_DEPTH = 3
SUPER_LEVELS = 3
_PARSE_LINE = 8000
_CACHE_CAP = 5000
_NAME_PARTS = 64
_MAX_INTERFACES = 64

OBJECT_NAMES = frozenset({"equals", "hashCode", "toString", "getClass", "wait", "notify", "notifyAll", "clone",
                          "finalize"})

# 우선순위: 이름으로 부른 메서드, 생성자, 다른 이름, 같은 타입 안의 호출, 다른 프레임워크 타입, 정적 초기화
CAT_QUALIFIED, CAT_CTOR, CAT_NAME, CAT_CLOSURE, CAT_OTHER, CAT_CLINIT = range(6)

_INSN = re.compile(r"(\d+): (\w+)")
_POOL = re.compile(r"\s*#(\d+) = (\w+)")
_BSM_HEAD = re.compile(r"  (\d+): #\d+ (\S+) (\S+)")
_BSM_ARG = re.compile(r"      #(\d+) ?")
_INDY = re.compile(r"InvokeDynamic #(\d+):")
_CHECKSUM = re.compile(r"  (SHA-256|MD5) checksum ([0-9a-f]{32}|[0-9a-f]{64})")
_HANDLE_KINDS = frozenset({"getField", "getStatic", "putField", "putStatic", "invokeVirtual", "invokeStatic",
                           "invokeSpecial", "newInvokeSpecial", "invokeInterface"})
_TOKEN = re.compile(r"[^\W\d][\w$]*|\$[\w$]*|::|\d[\w.]*|\S")

Key = tuple[str, str]


@dataclass(frozen=True)
class MemberFacts:
    """LLM에 보여 줄 프레임워크 멤버 본문 글과, 보여 준 멤버와 보여 주지 못한 멤버의 이름을 담는다.

    `text` "" = nothing to show; `shown` = labels whose body is in `text`; `not_shown` = labels that are used but
    whose body is NOT in `text`. Both tuples sorted, unique, at most 40."""
    text: str = ""
    shown: tuple[str, ...] = ()
    not_shown: tuple[str, ...] = ()


class _Deadline(Exception):
    pass


def _check(deadline: float) -> None:
    """정한 시각이 지났으면 ``_Deadline``을 던져 작업 전체를 멈춘다. 오래 걸릴 수 있는 반복에서 가끔 호출한다."""
    if time.monotonic() > deadline:
        raise _Deadline


@dataclass
class _Member:
    header: str                          # 보여 주기만 하는 선언 줄. 확인한 값이 아니다
    descriptor: str | None = None        # javap가 출력한 "descriptor:" 줄
    kind: str = ""                       # 클래스 파일에서 읽은 종류. method, init, clinit, field
    name: str = ""
    static: bool = False
    constant: bool = False
    has_code: bool = False
    code: list[str] = field(default_factory=list)
    calls: list[tuple[str | None, str]] = field(default_factory=list)
    fields: list[str | None] = field(default_factory=list)     # 본문이 쓰는 정적 필드의 소유 타입
    indys: list[int] = field(default_factory=list)
    ldc: dict[int, int] = field(default_factory=dict)          # 코드 줄마다의 상수 번호. 모르면 -1
    block: str = ""
    ok: bool = False                                           # 본문을 보여 줘도 되는지


@dataclass
class _Bootstrap:
    method: str = ""
    args: list[tuple[int, str]] = field(default_factory=list)
    refs: list[tuple[str | None, str]] = field(default_factory=list)
    bad: bool = False                                          # 읽지 못한 메서드 핸들 인자가 있는지


@dataclass
class _Class:
    name: str = ""
    super: str = ""
    interfaces: list[str] = field(default_factory=list)
    members: list[_Member] = field(default_factory=list)
    bootstraps: dict[int, _Bootstrap] = field(default_factory=dict)
    checksum: tuple[str, str] = ("", "")                       # 정해진 줄에서 읽은 (알고리즘, 해시)
    head_lines: int = 0
    info: _Info | None = None                                  # javap에 주기 전에 확인한 클래스 파일
    versioned: bool = False
    complete: bool = False
    index: dict[str, list[int]] | None = None                  # 메서드 이름마다 `members` 안의 위치

    def _names(self) -> dict[str, list[int]]:
        """메서드 이름마다 ``members`` 안의 위치를 담은 표를 반환한다. 처음 호출할 때 만든다. 필드는 넣지 않는다."""
        if self.index is None:
            self.index = {}
            for i, m in enumerate(self.members):
                if m.kind in ("method", "init", "clinit"):
                    self.index.setdefault(m.name, []).append(i)
        return self.index

    def positions(self, name: str) -> list[int]:
        """이름이 같은 메서드들의 ``members`` 안 위치를 반환한다. 오버로드가 있으면 여러 개다."""
        return self._names().get(name, [])

    def methods(self, name: str) -> list[_Member]:
        """이름이 같은 메서드를 모두 반환한다. 이 클래스에 선언된 것만 찾는다."""
        return [self.members[i] for i in self.positions(name)]

    def declares(self, name: str) -> bool:
        """이 클래스가 그 이름의 메서드를 직접 선언하면 True를 반환한다. 물려받은 메서드는 세지 않는다."""
        return name in self._names()


@dataclass
class _Listing:
    where: dict[str, tuple] = field(default_factory=dict)      # 클래스마다 (jar, 압축 방식, 압축 크기, 원래 크기, 위치)
    versioned: set[str] = field(default_factory=set)           # Java 버전별 본문(META-INF/versions)이 있는 클래스
    dups: set[str] = field(default_factory=set)                # jar 하나에 두 번 든 클래스

    def __contains__(self, name: object) -> bool:
        """그 클래스가 jar들 가운데 하나에 들어 있으면 True를 반환한다."""
        return name in self.where


# ---------------------------------------------------------------- the jars' file lists

def _jar_classes(path: str, deadline: float) -> tuple[dict[str, tuple], frozenset[str], frozenset[str]]:
    """jar의 파일 목록(중앙 디렉터리)만 읽어 어떤 클래스가 어디에 들어 있는지 모은다. 압축은 풀지 않는다.
    (클래스마다의 위치, Java 버전별 본문이 있는 클래스, 두 번 든 클래스)를 반환한다.
    너무 크거나 jar로 읽을 수 없으면 셋 다 비어 있다."""
    empty: tuple[dict[str, tuple], frozenset[str], frozenset[str]] = ({}, frozenset(), frozenset())
    st = os.stat(path)
    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_JAR_BYTES or st.st_size < 22:
        return empty
    size = st.st_size
    with open(path, "rb") as fh:
        tail_len = min(size, 65535 + 22)
        fh.seek(size - tail_len)
        tail = fh.read(tail_len)
        # JDK와 같은 방법으로 끝 레코드를 찾는다. 주석이 파일 끝에서 정확히 끝나는 마지막 레코드다
        at = len(tail)
        while True:
            at = tail.rfind(b"PK\x05\x06", 0, at)
            if at < 0:
                return empty
            if at + 22 <= len(tail) and at + 22 + struct.unpack("<H", tail[at + 20:at + 22])[0] == len(tail):
                break
        total, cd_size, cd_off = struct.unpack("<xxxxxxxxxxHII", tail[at:at + 20])
        if total == 0xFFFF or cd_size == 0xFFFFFFFF or cd_off == 0xFFFFFFFF:
            loc = at - 20
            if loc < 0 or tail[loc:loc + 4] != b"PK\x06\x07":
                return empty
            (z64_off,) = struct.unpack("<Q", tail[loc + 8:loc + 16])
            if z64_off + 56 > size:
                return empty
            fh.seek(z64_off)
            z64 = fh.read(56)
            if len(z64) < 56 or z64[:4] != b"PK\x06\x06":
                return empty
            total, cd_size, cd_off = struct.unpack("<QQQ", z64[32:56])
        if cd_off + cd_size > size or cd_size > MAX_JAR_BYTES:
            return empty
        fh.seek(cd_off)
        cd = fh.read(cd_size)
    out: dict[str, tuple] = {}
    versioned: set[str] = set()
    dups: set[str] = set()
    i, n, count = 0, len(cd), 0
    while i + 46 <= n and count < MAX_ENTRIES:
        if cd[i:i + 4] != b"PK\x01\x02":
            break
        method, = struct.unpack("<H", cd[i + 10:i + 12])
        csize, usize, name_len, extra_len, comment_len = struct.unpack("<IIHHH", cd[i + 20:i + 34])
        local, = struct.unpack("<I", cd[i + 42:i + 46])
        raw = cd[i + 46:i + 46 + name_len]
        i += 46 + name_len + extra_len + comment_len
        count += 1
        if count % 4096 == 0:
            _check(deadline)
        if not raw.endswith(b".class"):
            continue
        name = raw[:-6].decode("utf-8", errors="replace")
        if name.startswith("META-INF/versions/"):
            parts = name.split("/", 3)
            if len(parts) == 4:
                versioned.add(parts[3].replace("/", "."))
            continue
        name = name.replace("/", ".")
        if name in out:
            dups.add(name)
        out[name] = (path, method, csize, usize, local)
    return out, frozenset(versioned), frozenset(dups)


def _listing(cp: Sequence[str], deadline: float, cache: dict) -> _Listing:
    """클래스패스의 모든 jar에서 클래스 목록을 모아 하나로 합친다. 읽지 못한 jar는 건너뛴다.
    같은 클래스가 여러 jar에 있으면 앞의 jar 것을 쓴다. javap도 같은 순서로 찾는다.
    jar마다 읽은 목록은 ``cache``에 넣어 같은 실행에서 다시 읽지 않는다."""
    out = _Listing()
    for p in cp:
        try:
            st = os.stat(p)
        except OSError:
            continue
        key = ("sbmig.port.members:jar", p, st.st_size, st.st_mtime_ns)
        got = cache.get(key)
        if got is None:
            try:
                got = _jar_classes(p, deadline)
            except (OSError, ValueError, struct.error):
                got = ({}, frozenset(), frozenset())
            if len(cache) < _CACHE_CAP:
                cache[key] = got
        where, versioned, dups = got
        for name, w in where.items():
            if name not in out.where:
                out.where[name] = w
                if name in dups:
                    out.dups.add(name)
        out.versioned |= versioned
    return out


def _class_bytes(where: tuple) -> bytes | None:
    """jar에서 클래스 파일 하나의 압축을 풀어 바이트로 반환한다. ``where``는 클래스 목록에 있는 위치다.
    너무 크거나, 모르는 압축 방식이거나, 목록에 쓰인 위치나 크기와 내용이 맞지 않으면 None이다.
    클래스 목록에 없는 클래스라 ``where``가 비어 있을 때도 None이다."""
    if len(where) != 5:
        return None
    path, method, csize, usize, local = where
    if csize > MAX_BYTES or usize > MAX_BYTES or method not in (0, 8):
        return None
    with open(path, "rb") as fh:
        fh.seek(local)
        head = fh.read(30)
        if len(head) < 30 or head[:4] != b"PK\x03\x04":
            return None
        name_len, extra_len = struct.unpack("<HH", head[26:30])
        fh.seek(local + 30 + name_len + extra_len)
        data = fh.read(csize)
    if method == 0:
        return data[:usize] if len(data) >= usize else None
    out = zlib.decompressobj(-15).decompress(data, usize)
    return out if len(out) == usize else None


def _mutf8(raw: bytes) -> str | None:
    """클래스 파일 안의 문자열 바이트(수정 UTF-8)를 문자열로 바꾼다. 짝이 맞는 서로게이트는 문자 하나로 합친다.
    None이면 올바른 문자열이 아니다."""
    try:
        text = raw.replace(b"\xc0\x80", b"\x00").decode("utf-8", errors="surrogatepass")
        return text.encode("utf-16-le", errors="surrogatepass").decode("utf-16-le", errors="surrogatepass")
    except UnicodeError:
        return None


_FIXED = {3: 4, 4: 4, 5: 8, 6: 8, 7: 2, 8: 2, 9: 4, 10: 4, 11: 4, 12: 4, 15: 3, 16: 2, 17: 4, 18: 4, 19: 2, 20: 2}
_NAME_REFS = {7: (0,), 12: (0, 2), 16: (0,), 19: (0,), 20: (0,)}   # Utf8 글을 가리키는 상수
_LINE_BREAKERS = frozenset("\u2028\u2029")


def _control(text: str) -> bool:
    """줄바꿈이나 제어 문자가 있으면 True를 반환한다. 이런 글은 javap 출력에 가짜 줄을 만들 수 있다."""
    return any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in _LINE_BREAKERS for ch in text)


@dataclass
class _Info:
    data: bytes = b""
    this: str = ""
    super: str = ""
    interfaces: list[str] = field(default_factory=list)
    strings: dict[int, str | None] = field(default_factory=dict)   # String 상수 번호마다의 값
    tags: dict[int, int] = field(default_factory=dict)             # 상수 번호마다의 종류
    # 클래스 파일 순서대로 필드 다음에 메서드. (이름, 디스크립터, 접근 플래그, ConstantValue가 있는지)
    members: list[tuple[str, str, int, bool]] = field(default_factory=list)
    fields: int = 0
    clean: bool = False


class _Bad(Exception):
    pass


class _Reader:
    """클래스 파일의 바이트를 앞에서부터 차례로 읽는 클래스. 남은 바이트보다 많이 읽으려 하면 ``_Bad``를 던진다."""

    def __init__(self, data: bytes, pos: int) -> None:
        self.data, self.pos = data, pos

    def take(self, n: int) -> bytes:
        """다음 ``n``바이트를 읽고 그만큼 앞으로 간다."""
        if n < 0 or self.pos + n > len(self.data):
            raise _Bad
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def u1(self) -> int:
        return self.take(1)[0]

    def u2(self) -> int:
        return struct.unpack(">H", self.take(2))[0]

    def u4(self) -> int:
        return struct.unpack(">I", self.take(4))[0]


_ANNOTATIONS = frozenset({b"RuntimeVisibleAnnotations", b"RuntimeInvisibleAnnotations"})
_PARAM_ANNOTATIONS = frozenset({b"RuntimeVisibleParameterAnnotations", b"RuntimeInvisibleParameterAnnotations"})
_TYPE_ANNOTATIONS = frozenset({b"RuntimeVisibleTypeAnnotations", b"RuntimeInvisibleTypeAnnotations"})
_ANNOTATION_DEPTH = 32
# 타입 애너테이션의 target_type마다 target_info의 바이트 수. -1은 길이가 변하는 지역 변수 표다
_TARGET_INFO = {0x00: 1, 0x01: 1, 0x10: 2, 0x11: 2, 0x12: 2, 0x13: 0, 0x14: 0, 0x15: 0, 0x16: 1, 0x17: 2,
                0x40: -1, 0x41: -1, 0x42: 2, 0x43: 2, 0x44: 2, 0x45: 2, 0x46: 2, 0x47: 3, 0x48: 3, 0x49: 3,
                0x4A: 3, 0x4B: 3}


@dataclass
class _Walk:
    utf8: dict[int, bytes]
    raw_refs: set[int]
    unknown: list[bytes]
    deadline: float
    ticks: int = 0

    def tick(self) -> None:
        """읽은 항목을 세고, 1024개마다 시간이 넘었는지 확인한다."""
        self.ticks += 1
        if self.ticks % 1024 == 0:
            _check(self.deadline)


def _element_value(r: _Reader, w: _Walk, depth: int) -> None:
    """애너테이션 값 하나를 읽고, 그 값이 가리키는 글의 번호를 ``w.raw_refs``에 모은다.
    javap가 그대로 출력하는 글이라 줄바꿈이 없는지 나중에 확인해야 한다. 모르는 모양이면 ``_Bad``를 던진다."""
    if depth > _ANNOTATION_DEPTH:
        raise _Bad
    w.tick()
    tag = chr(r.u1())
    if tag in "BCDFIJSZ":
        r.u2()                                 # 숫자로 출력되는 상수다
    elif tag in "sc":
        w.raw_refs.add(r.u2())
    elif tag == "e":
        w.raw_refs.add(r.u2())
        w.raw_refs.add(r.u2())
    elif tag == "@":
        _annotation(r, w, depth + 1)
    elif tag == "[":
        for _ in range(r.u2()):
            _element_value(r, w, depth + 1)
    else:
        raise _Bad


def _annotation(r: _Reader, w: _Walk, depth: int) -> None:
    """애너테이션 하나의 타입, 속성 이름, 값을 읽는다. 너무 깊게 겹쳐 있으면 ``_Bad``를 던진다."""
    if depth > _ANNOTATION_DEPTH:
        raise _Bad
    w.raw_refs.add(r.u2())
    for _ in range(r.u2()):
        w.tick()
        w.raw_refs.add(r.u2())
        _element_value(r, w, depth + 1)


def _type_annotation(r: _Reader, w: _Walk) -> None:
    """타입에 붙은 애너테이션 하나를 읽는다. 붙은 위치 정보는 건너뛴다. 모르는 위치 종류면 ``_Bad``를 던진다."""
    size = _TARGET_INFO.get(r.u1())
    if size is None:
        raise _Bad
    if size < 0:
        r.take(6 * r.u2())
    else:
        r.take(size)
    r.take(2 * r.u1())                         # type_path
    _annotation(r, w, 0)


def _annotations(name: bytes, body: _Reader, w: _Walk) -> None:
    """애너테이션이 든 속성 하나를 끝까지 읽는다. 속성 이름에 따라 안의 구조가 다르다.
    바이트가 남거나 모자라면 ``_Bad``를 던진다. 그 클래스는 읽을 수 없는 것으로 본다."""
    if name in _ANNOTATIONS:
        for _ in range(body.u2()):
            _annotation(body, w, 0)
    elif name in _PARAM_ANNOTATIONS:
        for _ in range(body.u1()):
            for _ in range(body.u2()):
                _annotation(body, w, 0)
    elif name in _TYPE_ANNOTATIONS:
        for _ in range(body.u2()):
            w.tick()
            _type_annotation(body, w)
    else:                                      # AnnotationDefault
        _element_value(body, w, 0)
    if body.pos != len(body.data):
        raise _Bad


def _attributes(r: _Reader, w: _Walk, depth: int) -> set[bytes]:
    """클래스, 필드, 메서드에 붙은 속성을 모두 읽고 속성 이름을 반환한다.
    javap가 그대로 출력하는 글의 번호는 ``w.raw_refs``에 모은다. 모르는 속성의 본문은 ``w.unknown``에 따로 둔다.
    javap가 긴 글을 그대로 출력하는 속성(``SourceDebugExtension``)이 있으면 ``_Bad``를 던진다."""
    if depth > 3:
        raise _Bad
    names: set[bytes] = set()
    for _ in range(r.u2()):
        w.tick()
        name_idx = r.u2()
        w.raw_refs.add(name_idx)
        body = _Reader(r.take(r.u4()), 0)
        name = w.utf8.get(name_idx, b"")
        names.add(name)
        if name in (b"SourceFile", b"Signature"):
            w.raw_refs.add(body.u2())
        elif name == b"Code":
            body.take(4)
            body.take(body.u4())
            body.take(8 * body.u2())
            _attributes(body, w, depth + 1)
        elif name in (b"LocalVariableTable", b"LocalVariableTypeTable"):
            for _ in range(body.u2()):
                body.take(4)
                w.raw_refs.add(body.u2())
                w.raw_refs.add(body.u2())
                body.take(2)
        elif name == b"MethodParameters":
            for _ in range(body.u1()):
                w.raw_refs.add(body.u2())
                body.take(2)
        elif name == b"InnerClasses":
            for _ in range(body.u2()):
                body.take(4)
                w.raw_refs.add(body.u2())
                body.take(2)
        elif name == b"Record":
            for _ in range(body.u2()):
                w.raw_refs.add(body.u2())
                w.raw_refs.add(body.u2())
                _attributes(body, w, depth + 1)
        elif name in _ANNOTATIONS or name in _PARAM_ANNOTATIONS or name in _TYPE_ANNOTATIONS \
                or name == b"AnnotationDefault":
            _annotations(name, body, w)
        elif name == b"SourceDebugExtension":
            raise _Bad                 # javap가 그대로 출력하는 글이다
        elif name not in (b"LineNumberTable", b"StackMapTable", b"Exceptions", b"ConstantValue",
                          b"BootstrapMethods", b"NestHost", b"NestMembers", b"PermittedSubclasses",
                          b"EnclosingMethod", b"Deprecated", b"Synthetic"):
            w.unknown.append(body.data)
        # 나머지 아는 속성은 글을 직접 가리키지 않는다. 클래스나 상수 같은 다른 항목만 가리킨다
    return names


def _unknown_pairs(bodies: list[bytes]) -> set[int]:
    """모르는 속성의 본문에 나오는 두 바이트 값을 모든 위치에서 모은다.
    상수 번호가 여기 있으면 그 속성이 글을 가리킬 수도 있다고 보고 안전한 쪽으로 정한다."""
    seen: set[int] = set()
    for body in bodies:
        for start in (0, 1):
            part = body[start:]
            part = part[:len(part) - len(part) % 2]
            if part:
                seen.update(memoryview(part).cast("H"))      # 바이트 순서는 `_pair`가 맞춘다
    return seen


def _pair(index: int) -> int:
    """상수 번호를 `_unknown_pairs`가 모은 값과 비교할 수 있게 바이트 순서를 맞춘다."""
    return int.from_bytes(index.to_bytes(2, "big"), sys.byteorder)


def _member_name(name: str | None) -> bool:
    """올바른 메서드나 필드 이름이면 True를 반환한다. 생성자와 정적 초기화의 이름도 올바른 이름이다."""
    return bool(name) and (name in ("<init>", "<clinit>") or name.replace("$", "_").isidentifier())


def _refused(info: _Info) -> _Info:
    """읽기는 했지만 javap에 주면 안 되는 클래스로 표시한다."""
    info.clean = False
    return info


def _class_info(data: bytes | None, escapes_strings: bool, deadline: float = float("inf")) -> _Info | None:
    """클래스 파일을 javap에 주기 전에 읽는다. javap가 그대로 찍는 글에 줄바꿈이나 제어 문자가 없어야 깨끗하다.

    Clean = no Utf8 entry that javap prints raw holds a character below 0x20, 0x7F to 0x9F, U+2028 or U+2029.
    On a javap that escapes string operands (`escapes_strings`) a Utf8 entry that ONLY String constants refer to
    may hold the characters javap escapes, but not U+2028 / U+2029 (JDK 11 and 21 print those raw in
    `// String`); on an older javap every Utf8 entry counts. "Only": no other pool entry, no field or method name
    or descriptor, no attribute name, no SourceFile / Signature / local variable / parameter / inner class name
    refers to it, and its index does not occur in the body of an attribute this reader does not know.
    None = not readable as a class file."""
    if not data or len(data) < 10 or data[:4] != b"\xca\xfe\xba\xbe":
        return None
    try:
        r = _Reader(data, 8)
        count = r.u2()
        utf8: dict[int, bytes] = {}
        string_refs: dict[int, int] = {}
        raw_refs: set[int] = set()
        class_names: dict[int, int] = {}
        tags: dict[int, int] = {}
        nat_names: set[int] = set()
        idx = 1
        while idx < count:
            if idx % 4096 == 0:
                _check(deadline)
            tag = r.u1()
            tags[idx] = tag
            if tag == 1:
                utf8[idx] = r.take(r.u2())
            elif tag in _FIXED:
                body = r.take(_FIXED[tag])
                if tag == 8:
                    string_refs[idx] = struct.unpack(">H", body[:2])[0]
                for off in _NAME_REFS.get(tag, ()):
                    raw_refs.add(struct.unpack(">H", body[off:off + 2])[0])
                if tag == 7:
                    class_names[idx] = struct.unpack(">H", body[:2])[0]
                if tag == 12:
                    nat_names.add(struct.unpack(">H", body[:2])[0])
                if tag in (5, 6):
                    idx += 1
            else:
                return None
            idx += 1
        r.take(2)
        this_i, super_i = r.u2(), r.u2()
        ifaces = [r.u2() for _ in range(r.u2())]
        walk = _Walk(utf8, raw_refs, [], deadline)
        unknown = walk.unknown
        member_refs: list[tuple[int, int, int, bool]] = []
        fields = 0
        for part in range(2):                  # 필드 다음에 메서드
            for _ in range(r.u2()):
                walk.tick()
                access, name_i, desc_i = r.u2(), r.u2(), r.u2()
                raw_refs.add(name_i)
                raw_refs.add(desc_i)
                attrs = _attributes(r, walk, 0)
                member_refs.append((name_i, desc_i, access, b"ConstantValue" in attrs))
                fields += part == 0
        _attributes(r, walk, 0)
    except (_Bad, struct.error):
        return None

    def name(i: int) -> str:
        text = _mutf8(utf8.get(class_names.get(i, -1), b"")) or ""
        return text.replace("/", ".")

    _check(deadline)
    # 여러 String 상수가 같은 Utf8 항목을 가리켜도 그 항목은 한 번만 읽는다
    texts: dict[int, str | None] = {}
    for k, (i, raw) in enumerate(utf8.items()):
        if k % 4096 == 0:
            _check(deadline)
        texts[i] = _mutf8(raw)
    info = _Info(data=data, this=name(this_i), super=name(super_i) if super_i else "",
                 interfaces=[name(i) for i in ifaces[:_MAX_INTERFACES]], tags=tags)
    info.strings = {i: texts.get(ref) for i, ref in string_refs.items()}
    info.members = [(texts.get(n) or "", texts.get(d) or "", a, c) for n, d, a, c in member_refs]
    info.fields = fields
    # 멤버의 이름과 NameAndType의 이름은 모두 올바른 식별자여야 한다
    for i in {n for n, _, _, _ in member_refs} | nat_names:
        if not _member_name(texts.get(i)):
            return _refused(info)
    only_strings = set(string_refs.values()) - raw_refs
    pairs = _unknown_pairs(unknown)
    _check(deadline)
    clean = True
    for k, (i, text) in enumerate(texts.items()):
        if k % 4096 == 0:
            _check(deadline)
        if text is None:
            clean = clean and i in only_strings and escapes_strings
            continue
        if i in only_strings and escapes_strings:
            if any(ch in _LINE_BREAKERS for ch in text) or (_control(text) and _pair(i) in pairs):
                clean = False
        elif _control(text):
            clean = False
    info.clean = clean and bool(info.this)
    return info


_ESC = {'"': '\\"', "\\": "\\\\", "\n": "\\n", "\t": "\\t", "\r": "\\r", "\b": "\\b", "\f": "\\f"}


_LOOKALIKES = frozenset("\u115f\u1160\u3164\uffa0\u2800")


def _literal(text: str) -> str:
    """문자열을 자바 문자열 리터럴 모양으로 적는다. 끝의 공백도 그대로 보인다.
    글자, 숫자, 문장 부호, 기호와 공백만 그대로 적고 나머지는 `\\uXXXX`로 적는다.

    Our one rendering; it does not try to look like any `javap` version. As itself: U+0020 and a character whose
    general category starts with L, N, P or S, except the blank look-alikes U+115F, U+1160, U+3164, U+FFA0,
    U+2800. The five named escapes, quote and backslash as `\\"` `\\\\` `\\n` `\\t` `\\r` `\\b` `\\f`.
    Everything else (Z*, C*, M*) as `\\uXXXX`, a non-BMP one as its two surrogates."""
    out = ['"']
    for ch in text:
        if ch in _ESC:
            out.append(_ESC[ch])
        elif ch == " " or (unicodedata.category(ch)[0] in "LNPS" and ch not in _LOOKALIKES):
            out.append(ch)
        else:
            units = ch.encode("utf-16-be", errors="surrogatepass")
            out.extend(f"\\u{int.from_bytes(units[i:i + 2], 'big'):04x}" for i in range(0, len(units), 2))
    out.append('"')
    return "".join(out)


def _binary_name(name: str, listing: _Listing) -> str | None:
    """소스에 쓰인 타입 이름을 jar 안의 클래스 이름으로 바꾼다. 중첩 타입의 ``.``을 ``$``로 바꿔 가며 찾는다.
    뒤에서부터 세 번까지 바꿔 보고, 그래도 jar에서 찾지 못하면 None이다."""
    if name in listing:
        return name
    cut = name
    for _ in range(3):
        at = cut.rfind(".")
        if at <= 0:
            return None
        cut = cut[:at] + "$" + cut[at + 1:]
        if cut in listing:
            return cut
    return None


def _simple(binary: str) -> str:
    """패키지를 뺀 이름을 반환한다. 중첩 타입이면 바깥 타입까지 ``Outer.Inner``로 쓴다."""
    return binary.rsplit(".", 1)[-1].replace("$", ".")


def _innermost(binary: str) -> str:
    """패키지와 바깥 타입을 모두 뺀 이름을 반환한다. 소스에서 그 타입을 쓸 때의 이름과 비교한다."""
    return binary.rsplit(".", 1)[-1].rsplit("$", 1)[-1]


# ---------------------------------------------------------------- parsing javap -v -p

def _cut(line: str) -> str:
    """너무 긴 줄을 ``MAX_LINE``자에서 자르고 줄임표를 붙인다."""
    return line if len(line) <= MAX_LINE else line[:MAX_LINE] + " …"


def _indent(line: str) -> int:
    """줄 앞의 공백 수를 반환한다. javap 출력은 들여쓰기로 줄의 종류를 구분한다."""
    return len(line) - len(line.lstrip(" "))


def _ref(text: str) -> tuple[str | None, str] | None:
    """javap가 출력한 멤버 참조(``owner/Name.method:(…)``)에서 (소유 타입, 이름)을 꺼낸다.
    소유 타입이 None이면 그 클래스 자신의 멤버다. javap는 이때 타입을 쓰지 않는다. 읽을 이름이 없으면 None이다."""
    at = text.find(":(")
    if at < 0:
        at = text.find(":")
    head = (text[:at] if at >= 0 else text).strip()
    if not head:
        return None
    if head.endswith('"') and '."' in head:
        q = head.rfind('."')
        owner, name = head[:q], head[q + 1:]
    elif "." in head and not head.endswith('"'):
        dot = head.rfind(".")
        owner, name = head[:dot], head[dot + 1:]
    else:
        owner, name = None, head
    name = name.strip('"')
    owner = owner.replace("/", ".") if owner else None
    return (owner, name) if name else None


def _depth0(text: str) -> str:
    """선언 줄에서 제네릭(꺾쇠 괄호와 그 안)을 지운 글을 반환한다."""
    out, depth = [], 0
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _declaration(c: _Class, line: str) -> None:
    """클래스 선언 줄에서 이름, 상위 클래스, 상위 인터페이스를 읽어 ``c``에 채운다. 이미 채운 이름은 바꾸지 않는다.
    JDK 8의 javap는 ``this_class`` 줄을 출력하지 않아서 선언 줄도 읽어야 한다."""
    words = _depth0(line).replace(",", " , ").split()
    for i, w in enumerate(words[:-1]):
        if w not in ("class", "interface", "enum", "record"):
            continue
        if not c.name:
            c.name = words[i + 1]
        rest = words[i + 2:]
        mode = ""
        for t in rest:
            if t in ("extends", "implements"):
                mode = "super" if (t == "extends" and w != "interface") else "iface"
            elif t == ",":
                continue
            elif mode == "super":
                if not c.super:
                    c.super = t
                mode = ""
            elif mode == "iface" and len(c.interfaces) < _MAX_INTERFACES and t not in c.interfaces:
                c.interfaces.append(t)
        return


def _code_line(m: _Member, line: str) -> None:
    """바이트코드 한 줄을 멤버의 본문에 더하고, 그 줄이 쓰는 것을 기록한다.
    호출하는 메서드, 정적 필드의 소유 타입, 람다 번호, 문자열 상수 번호다.
    호출 관계는 함께 보여 줄 멤버를 고를 때 쓴다."""
    body = line.strip()
    im = _INSN.match(body)
    if im:
        op = im.group(2)
        at = body.find(" // ")
        comment = body[at + 4:] if at >= 0 else ""
        if op in ("ldc", "ldc_w") and comment.startswith("String"):
            words = body.split()
            ok = len(words) > 2 and words[2].startswith("#") and words[2][1:].isdigit()
            m.ldc[len(m.code)] = int(words[2][1:]) if ok else -1
        elif op.startswith("invoke") and op != "invokedynamic":
            for kind in ("Method ", "InterfaceMethod "):
                if comment.startswith(kind):
                    r = _ref(comment[len(kind):])
                    if r:
                        m.calls.append(r)
                    break
        elif op == "invokedynamic":
            dm = _INDY.match(comment)
            if dm:
                idx = int(dm.group(1))
                if idx not in m.indys:
                    m.indys.append(idx)
        elif op in ("getstatic", "putstatic") and comment.startswith("Field "):
            r = _ref(comment[6:])
            if r:
                m.fields.append(r[0])
    m.code.append(line.removeprefix("  "))


def _parse(text: str, deadline: float, drop_last: bool) -> list[_Class]:
    """`javap -v -p` 출력을 클래스별로 나눠 읽는다. 줄 수에 비례하는 시간만 쓴다."""
    classes: list[_Class] = []
    cur: _Class | None = None
    member: _Member | None = None
    state = "none"            # 지금 읽는 부분. none, head, pool, members, after, bsm
    code = ""                 # Code 속성 안의 줄을 남길지. keep, skip
    in_code = False
    bsm: _Bootstrap | None = None
    for count, raw in enumerate(text.split("\n")):
        if count % 8192 == 0:
            _check(deadline)
        line = raw.removesuffix("\r")[:_PARSE_LINE]
        if line.startswith("Classfile "):
            cur = _Class()
            classes.append(cur)
            member, state, in_code, bsm = None, "head", False, None
            continue
        if cur is None:
            continue
        if state == "head":
            s = line.strip()
            cur.head_lines += 1
            # 해시는 첫 줄인 "Last modified" 바로 다음 줄에 있을 때만 인정한다
            if cur.head_lines == 1 and not line.startswith("  Last modified "):
                cur.head_lines = 99
            elif cur.head_lines == 2:
                cm = _CHECKSUM.fullmatch(line)
                if cm:
                    cur.checksum = (cm.group(1), cm.group(2).lower())
            elif s.startswith("this_class:") and " // " in s:
                cur.name = s.split(" // ", 1)[1].strip().replace("/", ".")
            elif s.startswith("super_class:") and " // " in s:
                cur.super = s.split(" // ", 1)[1].strip().replace("/", ".")
            elif line == "Constant pool:":
                state = "pool"
            elif line == "{":
                state = "members"
            elif line and not line.startswith(" "):
                _declaration(cur, line)
            continue
        if state == "pool":
            if line == "{":
                state = "members"
            continue
        if state == "members":
            if line == "}":
                state, member, in_code = "after", None, False
                cur.complete = True
                continue
            ind = _indent(line)
            if ind == 2 and line.strip():
                member = _Member(header=line)
                cur.members.append(member)
                in_code = False
                continue
            if member is None or not line.strip():
                continue
            if ind == 4:
                s = line.strip()
                in_code = False
                if s.startswith("descriptor:") and member.descriptor is None:
                    member.descriptor = s[11:].strip()
                elif s == "Code:":
                    in_code, code = True, "skip"
                    member.has_code = True
                continue
            if not in_code or ind < 4:
                continue
            body = line.strip()
            if _INSN.match(body):
                code = "keep"
                _code_line(member, line)
            elif ind == 6 and body == "Exception table:":
                code = "keep"
                member.code.append(line[2:])
            elif ind == 6 and not body[:1].isdigit():
                code = "skip"          # stack=, LineNumberTable: 같은 표와 그 아래 줄이다
            elif code == "keep":
                member.code.append(line.removeprefix("  "))
            continue
        # 멤버가 끝난 뒤에는 BootstrapMethods만 읽는다
        if line == "BootstrapMethods:":
            state, bsm = "bsm", None
            continue
        if state == "bsm":
            if line and not line.startswith(" "):
                state, bsm = "after", None
                continue
            hm = _BSM_HEAD.match(line)
            if hm:
                bsm = _Bootstrap()
                r = _ref(hm.group(3))
                bsm.method = r[1] if r else ""
                if len(cur.bootstraps) < 70000:
                    cur.bootstraps[int(hm.group(1))] = bsm
                continue
            am = _BSM_ARG.match(line)
            if am and bsm is not None and len(bsm.args) < 64:
                bsm.args.append((int(am.group(1)), line[am.end():]))
    if drop_last and classes:
        classes.pop()
    return classes


def _digest(alg: str, data: bytes) -> str:
    """javap가 출력한 해시와 비교할 해시를 계산한다. JDK 버전에 따라 SHA-256이나 MD5다."""
    return hashlib.sha256(data).hexdigest() if alg == "SHA-256" else hashlib.md5(data).hexdigest()


def _handle(text: str) -> tuple[str | None, str] | None:
    """람다가 가리키는 메서드의 (소유 타입, 이름)을 읽는다. 읽지 못하면 None이다.
    JDK 9 이상은 ``REF_invokeStatic a/B.m:(…)``로, JDK 8은 ``invokestatic a/B.m:(…)``로 출력한다."""
    kind, _, rest = text.partition(" ")
    kind = kind.removeprefix("REF_")
    if kind.lower() not in {k.lower() for k in _HANDLE_KINDS} or not rest:
        return None
    return _ref(rest)


def _members_agree(c: _Class, info: _Info) -> bool:
    """javap가 출력한 멤버가 클래스 파일의 멤버와 개수, 순서, 디스크립터까지 같으면 True를 반환한다.
    False면 그 출력을 믿지 않고 본문을 보여 주지 않는다.

    `javap -p` prints the fields, then the methods, in class-file order (checked on JDK 8 and 21): the k-th
    printed member must carry the k-th member's descriptor, and the counts must agree."""
    if len(c.members) != len(info.members):
        return False
    return all(m.descriptor == d for m, (_, d, _, _) in zip(c.members, info.members))


def _finish(c: _Class, info: _Info, listing: _Listing) -> None:
    """믿을 수 있다고 확인한 클래스를 마무리한다. 이름, 종류, 상위 타입은 javap 출력이 아니라 클래스 파일의 값으로 채운다.
    그다음 본문이 있는 멤버마다 LLM에 보여 줄 글을 만든다."""
    c.info = info
    c.versioned = c.name in listing.versioned
    c.super, c.interfaces = info.super, list(info.interfaces)
    # 출력된 선언 줄은 보여 주기만 한다. 이름과 종류는 클래스 파일에서 읽는다
    for k, (m, (name, _, access, constant)) in enumerate(zip(c.members, info.members)):
        m.name = name
        m.kind = "field" if k < info.fields else {"<init>": "init", "<clinit>": "clinit"}.get(name, "method")
        m.static, m.constant = bool(access & 0x0008), constant
    for b in c.bootstraps.values():
        for pool, text in b.args:
            if info.tags.get(pool) == 15:
                r = _handle(text)
                if r is None:
                    b.bad = True
                else:
                    b.refs.append(r)
    for m in c.members:
        if m.has_code and m.kind in ("method", "init", "clinit"):
            m.block, m.ok = _block(c, m)


def _block(c: _Class, m: _Member) -> tuple[str, bool]:
    """멤버 하나를 LLM에 보여 줄 글로 만들고 (글, 보여 줘도 되는지)를 반환한다.
    문자열 값은 javap 출력 대신 클래스 파일에서 읽은 값으로 바꿔 쓴다.
    값이나 람다를 하나라도 읽지 못했거나, Java 버전마다 본문이 다른 클래스거나, 너무 긴 줄이 있으면 False다."""
    ok = not c.versioned and c.info is not None
    strings = c.info.strings if c.info is not None else {}
    lines = [m.header, "    Code:"]
    for i, line in enumerate(m.code):
        if i in m.ldc:
            value = strings.get(m.ldc[i])
            at = line.find(" // String")
            if value is None or at < 0:
                ok = False
            else:
                line = line[:at] + " // String " + _literal(value)
        lines.append(line)
    for idx in m.indys:
        b = c.bootstraps.get(idx)
        if b is None:
            ok = False
            continue
        ok = ok and not b.bad
        args = []
        for pool, text in b.args:
            if pool in strings:
                value = strings[pool]
                ok = ok and value is not None
                args.append(_literal(value) if value is not None else "?")
            else:
                args.append(text)
        lines.append(f"  bootstrap #{idx}: {b.method} " + ", ".join(args))
    if any(len(line) > MAX_LINE for line in lines):
        ok = False
    return "\n".join(lines), ok


# ---------------------------------------------------------------- the class's source

@dataclass
class _Source:
    calls: dict[str, int] = field(default_factory=dict)              # 이름마다 처음 나온 위치
    qualified: dict[tuple[str, str], int] = field(default_factory=dict)
    qfields: set[tuple[str, str]] = field(default_factory=set)
    bare: set[str] = field(default_factory=set)
    news: set[str] = field(default_factory=set)
    extends: set[str] = field(default_factory=set)                 # extends에 쓴 이름의 마지막 부분


def _ident(tok: str) -> bool:
    """토큰이 Java 이름처럼 시작하면 True를 반환한다. 예약어도 True다."""
    return bool(tok) and (tok[0].isalpha() or tok[0] in "_$")


def _dotted(toks: list[str], j: int) -> tuple[str, int]:
    """``j``에서 시작하는 ``a.b.C`` 꼴의 이름을 읽어 (마지막 부분, 이름 다음 위치)를 반환한다.
    이름이 없으면 마지막 부분이 빈 문자열이다. 점으로 이은 부분은 정해진 수까지만 읽는다."""
    last, n = "", len(toks)
    for _ in range(_NAME_PARTS):
        if j >= n or not _ident(toks[j]):
            break
        last = toks[j]
        if j + 1 < n and toks[j + 1] == ".":
            j += 2
            continue
        j += 1
        break
    return last, j


def _source_facts(source: str, deadline: float) -> _Source:
    """다시 쓸 클래스의 소스에서 호출한 이름, ``타입.필드`` 꼴의 이름, ``new``로 만든 타입, 상속한 타입을 모은다.
    프레임워크 멤버 가운데 무엇을 보여 줄지 고르는 근거다. 문법을 해석하지 않고 토큰만 본다."""
    out = _Source()
    code = strip_java(source[:MAX_SOURCE])
    _check(deadline)
    toks: list[str] = []
    poss: list[int] = []
    for k, m in enumerate(_TOKEN.finditer(code)):
        if k % 16384 == 0:
            _check(deadline)
        toks.append(m.group(0))
        poss.append(m.start())
    n = len(toks)
    for i, t in enumerate(toks):
        if i % 16384 == 0:
            _check(deadline)
        if not _ident(t):
            continue
        nxt = toks[i + 1] if i + 1 < n else ""
        prev = toks[i - 1] if i > 0 else ""
        qual = toks[i - 2] if i > 1 and prev == "." and _ident(toks[i - 2]) else ""
        if nxt == "(":
            out.calls.setdefault(t, poss[i])
            if qual:
                out.qualified.setdefault((qual, t), poss[i])
        elif prev == "::":
            out.calls.setdefault(t, poss[i])
        elif qual:
            out.qfields.add((qual, t))
        elif prev != ".":
            out.bare.add(t)
        if t == "new":
            last, j = _dotted(toks, i + 1)
            if last and j < n and toks[j] in ("(", "<"):
                out.news.add(last)
    # 클래스 선언의 extends를 찾는다. 앞으로만 읽어서 걸리는 시간이 소스 길이에 비례한다
    i = 0
    while i < n:
        if i % 16384 == 0:
            _check(deadline)
        if toks[i] == "class" and i + 1 < n and _ident(toks[i + 1]) and (i == 0 or toks[i - 1] != "."):
            j = i + 2
            if j < n and toks[j] == "<":
                depth = 0
                while j < n and toks[j] not in ("{", ";"):
                    depth += {"<": 1, ">": -1}.get(toks[j], 0)
                    j += 1
                    if depth <= 0:
                        break
            if j < n and toks[j] == "extends":
                last, j = _dotted(toks, j + 1)
                if last:
                    out.extends.add(last)
            i = max(j, i + 1)
        else:
            i += 1
    return out


# ---------------------------------------------------------------- selection

class _Unread:
    """멤버를 찾다가 아직 읽지 않은 타입 ``owner``를 만났음을 나타내는 클래스."""

    def __init__(self, owner: str) -> None:
        self.owner = owner


class _Selection:
    """보여 줄 멤버와 그 우선순위, 더 읽어야 할 타입, 보여 주지 못하는 멤버를 모으는 클래스."""

    def __init__(self, classes: dict[str, _Class], absent: set[str], listing: _Listing) -> None:
        self.classes = classes
        self.absent = absent
        self.listing = listing
        self.needed: dict[str, None] = {}
        self.rank: dict[Key, tuple[int, int]] = {}
        self.unresolved: set[Key] = set()           # 고른 본문이 쓰지만 클래스를 읽지 못한 것
        self.beyond: set[Key] = set()               # 고른 본문이 호출하지만 깊이 상한을 넘은 것
        self.counter = 10_000_000

    def resolve(self, cls: str, name: str, want: bool = True) -> Key | _Unread | None:
        """메서드를 실제로 선언한 타입을 찾는다. 그 타입에서 시작해 상위 클래스와 인터페이스로 한 단계씩 올라간다.
        - (타입, 이름)이면 찾은 것이다
        - ``_Unread``면 아직 읽지 않은 타입이 있어 더 찾지 못했다. ``want``가 True면 다음에 읽을 타입으로 올린다
        - None이면 정해진 단계 안에서 찾지 못했다. jar에 없거나 읽을 수 없는 타입은 건너뛰고 찾는다
        생성자와 정적 초기화는 물려받지 않으므로 처음 타입에서만 찾는다."""
        frontier, seen = [cls], set()
        for level in range(SUPER_LEVELS + 1):
            nxt: list[str] = []
            for cur in frontier:
                if cur in seen:
                    continue
                seen.add(cur)
                c = self.classes.get(cur)
                if c is None:
                    if cur in self.listing and cur not in self.absent:
                        if want:
                            self.needed.setdefault(cur, None)
                        return _Unread(cur)
                    continue
                if c.declares(name):
                    return (cur, name)
                if level == 0 and name in ("<init>", "<clinit>"):
                    return None
                if c.super:
                    nxt.append(c.super)
                nxt.extend(c.interfaces)
            frontier = nxt
        return None

    def add(self, key: Key, cat: int, pos: int | None = None) -> bool:
        """멤버를 보여 줄 목록에 넣는다. ``cat``은 우선순위이고 작을수록 먼저 보여 준다.
        새로 넣었거나 우선순위가 올라갔으면 True를 반환한다. ``pos``가 없으면 넣은 순서를 쓴다."""
        if pos is None:
            self.counter += 1
            pos = self.counter
        old = self.rank.get(key)
        if old is None or (cat, pos) < old:
            self.rank[key] = (cat, pos)
            return True
        return False

    def ordered(self) -> list[Key]:
        """보여 줄 멤버를 우선순위가 높은 것부터 반환한다. 문자 수 상한을 넘으면 뒤의 것부터 빠진다."""
        return sorted(self.rank, key=lambda k: self.rank[k])


def _select(src: _Source, requested: list[str], classes: dict[str, _Class], absent: set[str],
            listing: _Listing, deadline: float) -> _Selection:
    """LLM에 보여 줄 프레임워크 멤버를 고른다.
    1. 다시 쓸 클래스의 소스가 쓰는 메서드, 생성자, 정적 초기화를 고른다
    2. 고른 본문이 호출하는 멤버를 정해진 깊이까지 따라가며 더한다. 다른 타입으로는 한 번만 넘어간다
    아직 읽지 않은 타입이 필요하면 ``needed``에 남긴다. 그러면 호출하는 쪽이 그 타입을 읽고 다시 고른다."""
    sel = _Selection(classes, absent, listing)
    seeds: list[tuple[Key, int]] = []
    for t in requested:
        c = classes.get(t)
        if c is None:
            continue
        s = _innermost(t)
        for k, (name, pos) in enumerate(src.calls.items()):
            if k % 4096 == 0:
                _check(deadline)
            qualified = (s, name) in src.qualified
            if name in OBJECT_NAMES and not qualified:
                continue
            r = sel.resolve(t, name)
            if isinstance(r, tuple):
                cat = CAT_QUALIFIED if qualified else CAT_NAME
                sel.add(r, cat, src.qualified[(s, name)] if qualified else pos)
                seeds.append((r, cat))
        extended = s in src.extends
        if (s in src.news or extended) and c.declares("<init>"):
            sel.add((t, "<init>"), CAT_CTOR, 0)
            seeds.append(((t, "<init>"), CAT_CTOR))
        statics = {m.name for m in c.members if m.kind == "field" and m.static and not m.constant}
        if any((s, f) in src.qfields or (extended and f in src.bare) for f in statics) and c.declares("<clinit>"):
            sel.add((t, "<clinit>"), CAT_CLINIT)
            seeds.append(((t, "<clinit>"), CAT_CLINIT))
    # 얕은 것부터 따라간다. 그래서 멤버마다 가장 얕은 깊이에서 먼저 처리된다
    best: dict[Key, tuple[int, bool]] = {}
    queue: list[tuple[Key, int, int, bool]] = [(k, cat, 0, True) for k, cat in seeds]
    head = 0
    while head < len(queue):
        if head % 1024 == 0:
            _check(deadline)
        key, cat, depth, cross = queue[head]
        head += 1
        seen = best.get(key)
        if seen is not None and seen[0] <= depth and (seen[1] or not cross):
            continue
        best[key] = (depth if seen is None else min(depth, seen[0]), cross or (seen is not None and seen[1]))
        c = classes.get(key[0])
        if c is None:
            continue
        for m in c.methods(key[1]):
            refs = list(m.calls)
            for idx in m.indys:
                b = c.bootstraps.get(idx)
                if b is not None:
                    refs.extend(b.refs)
            for owner, name in refs:
                if owner is None or owner == key[0]:
                    if depth >= CLOSURE_DEPTH:
                        r = sel.resolve(key[0], name, want=False)
                        if isinstance(r, tuple):
                            sel.beyond.add(r)
                        continue
                    r = sel.resolve(key[0], name)
                    child_cat = max(cat, CAT_CLOSURE)
                    if isinstance(r, tuple):
                        sel.add(r, child_cat)
                        queue.append((r, child_cat, depth + 1, cross))
                    elif isinstance(r, _Unread):
                        sel.unresolved.add((key[0], name))
                elif cross and owner in listing and owner not in absent:
                    r = sel.resolve(owner, name)
                    child_cat = max(cat, CAT_OTHER)
                    if isinstance(r, tuple):
                        sel.add(r, child_cat)
                        queue.append((r, child_cat, 0, False))
                    elif isinstance(r, _Unread):
                        sel.unresolved.add((owner, name))
                elif owner in listing and owner not in absent:
                    r = sel.resolve(owner, name, want=False)
                    if isinstance(r, tuple):
                        sel.beyond.add(r)
                    elif isinstance(r, _Unread):
                        sel.unresolved.add((owner, name))
            if any(o is None or o == key[0] for o in m.fields) and key[1] != "<clinit>" and c.declares("<clinit>"):
                ck = (key[0], "<clinit>")
                if sel.add(ck, CAT_CLINIT) or ck not in best:
                    queue.append((ck, CAT_CLINIT, depth, cross))
    return sel


# ---------------------------------------------------------------- the text

def _label_block(classes: dict[str, _Class], key: Key) -> tuple[str, bool]:
    """이름이 같은 메서드의 본문을 모두 이어 (글, 모두 보여 줘도 되는지)를 반환한다.
    글이 비어 있으면 본문이 없는 메서드이거나, 그런 이름의 메서드가 없거나, 클래스를 읽지 못한 것이다."""
    c = classes.get(key[0])
    if c is None:
        return "", False
    ms = [m for m in c.methods(key[1]) if m.block]
    return "\n\n".join(m.block for m in ms), all(m.ok for m in ms)


def _labeller(types: set[str]):
    """멤버를 ``타입.이름`` 꼴의 짧은 이름으로 바꾸는 함수를 만들어 반환한다.
    ``types`` 안에 짧은 이름이 같은 타입이 둘 이상이면 그 타입은 패키지까지 쓴다."""
    counts: dict[str, int] = {}
    for t in types:
        counts[_innermost(t)] = counts.get(_innermost(t), 0) + 1

    def label(key: Key) -> str:
        owner = key[0].replace("$", ".") if counts.get(_innermost(key[0]), 0) > 1 else _simple(key[0])
        lab = f"{owner}.{key[1]}"
        return lab if len(lab) <= MAX_LABEL else lab[:MAX_LABEL] + "…"
    return label


def _not_shown_line(labels: list[str]) -> str:
    """쓰이지만 본문을 보여 주지 못한 멤버의 이름을 한 줄로 쓴다. LLM이 모르는 부분을 추측하지 않게 알린다.
    이름은 정해진 수까지만 쓰고 나머지는 개수로 쓴다. 그런 멤버가 없으면 빈 문자열이다."""
    if not labels:
        return ""
    head = ", ".join(labels[:NOT_SHOWN_NAMES])
    more = len(labels) - NOT_SHOWN_NAMES
    return _cut("Not shown: " + head + (f" (+{more} more)" if more > 0 else ""))


def _compose(classes: dict[str, _Class], order: list[str], shown: list[Key], hidden: list[str]) -> str:
    """고른 멤버의 본문을 클래스별로 묶어 프롬프트에 넣을 글로 만든다. 클래스는 ``order`` 순서로 쓴다.
    한 클래스 안에서는 원래 선언된 순서를 따른다. 보여 주지 못한 멤버의 이름은 맨 끝에 한 줄로 쓴다."""
    by_class: dict[str, list[int]] = {}
    for cls, name in shown:
        c = classes.get(cls)
        if c is not None:
            by_class.setdefault(cls, []).extend(c.positions(name))
    parts: list[str] = []
    for cls in order:
        c = classes.get(cls)
        if c is None or cls not in by_class:
            continue
        blocks = [c.members[i].block for i in sorted(set(by_class[cls])) if c.members[i].block]
        if blocks:
            parts.append(f"// {cls}\n" + "\n\n".join(blocks))
    line = _not_shown_line(hidden)
    if line:
        parts.append(line)
    return "\n\n".join(parts)


def _render(classes: dict[str, _Class], requested: list[str], sel: _Selection, max_chars: int,
            max_member_chars: int, deadline: float) -> MemberFacts:
    """고른 멤버를 우선순위대로 문자 수 상한 안에서 담아 최종 결과를 만든다.
    너무 길거나, 보여 주면 안 되거나, 상한 때문에 담지 못한 멤버는 이름만 ``not_shown``에 남긴다.
    추상 메서드처럼 본문이 없는 멤버는 어느 쪽에도 넣지 않는다."""
    shown: list[Key] = []
    hidden: set[Key] = set(sel.unresolved)
    hidden.update(k for k in sel.beyond if k not in sel.rank and _label_block(classes, k)[0])
    used, types_in = 0, set()
    for n, key in enumerate(sel.ordered()):
        if n % 1024 == 0:
            _check(deadline)
        block, ok = _label_block(classes, key)
        if not block:
            continue                       # abstract나 native라 본문이 없다
        if not ok or len(block) > max_member_chars:
            hidden.add(key)
            continue
        extra = len(block) + 2 + (0 if key[0] in types_in else len(key[0]) + 5)
        if used + extra > max_chars:
            hidden.add(key)
            continue
        shown.append(key)
        types_in.add(key[0])
        used += extra
    label = _labeller(set(classes) | {k[0] for k in sel.rank} | {k[0] for k in hidden})
    order = list(dict.fromkeys([*requested, *(k[0] for k in shown)]))
    hidden -= set(shown)
    labels = sorted({label(k) for k in hidden})
    while True:
        _check(deadline)
        text = _compose(classes, order, shown, labels)
        if len(text) <= max_chars or not shown:
            break
        # 넘치면 우선순위가 가장 낮은 멤버부터 뺀다
        key = shown.pop()
        if key not in hidden:
            hidden.add(key)
            lab = label(key)
            i = bisect.bisect_left(labels, lab)
            if i == len(labels) or labels[i] != lab:
                labels.insert(i, lab)
    if len(text) > max_chars:
        text = text[:max_chars]
    shown_labels = sorted({label(k) for k in shown})
    return MemberFacts(text=text if text.strip() else "", shown=tuple(shown_labels[:MAX_LABELS]),
                       not_shown=tuple(labels[:MAX_LABELS]))


# ---------------------------------------------------------------- the names to ask for

def resolve_types(jars: Sequence[Path], types: Sequence[str], source: str = "", *, own: Sequence[str] = (),
                  timeout_s: float = 5.0, cache: dict | None = None) -> tuple[str, ...]:
    """import 문 그대로 적힌 이름을 jar에 실제로 있는 클래스 이름으로 바꾼다.
    소스의 import 줄에 근거가 있을 때만 바꾸고, 조금이라도 의심스러우면 그 이름은 고르지 않는다.

    Rules (contract CONTRACT-DX "Part 4, revised"): 1. a class of the jars stays itself; 2. a name the source
    imports with `static` (`X.*` or `X.member`) gives `X` when `X` is a class of the jars; 3. `B.*` that the source
    imports without `static`: the top-level classes of package B (or the direct member classes of class B) whose
    simple name N is an identifier of the source, except when N is single-imported from elsewhere, is in `own` (the
    simple names of the classes of the source's own package), is declared by the source, or is a class of a second
    wildcard of this call; 4. anything else is kept as given. Rules 1, 2 and 4 come first in the order given, rule
    3's classes after them, sorted, and only they are cut to keep the result within `MAX_TYPES` valid names. Without
    a source (or over `MAX_SOURCE`) only rule 1 applies. On a failure, or when no jar can be listed, the names come
    back as given. `cache` is the dict `used_members` takes (the same listing keys). Never raises."""
    try:
        return _resolve(jars, types, str(source or ""), own, float(timeout_s),
                        cache if isinstance(cache, dict) else {})
    except Exception as e:  # noqa: BLE001 - 바꾸지 못하면 받은 이름 그대로 묻는다
        log.debug("framework type names not resolved (%s)", type(e).__name__)
        return tuple(types or ())


# 타입이 아닌 단어. 이 단어 뒤에 나온 이름은 선언이 아니라 사용이다
_NOT_TYPE = frozenset({"return", "new", "throw", "case", "instanceof", "else", "import", "package", "extends",
                       "implements", "throws", "yield", "assert", "default", "do", "try", "finally"})
_TYPE_DECL = frozenset({"class", "interface", "enum", "record"})


@dataclass
class _Imports:
    statics: set[str] = field(default_factory=set)            # `import static`에 쓰인 이름 그대로
    wildcards: set[str] = field(default_factory=set)          # `import a.b.*;`의 `a.b`
    singles: dict[str, str] = field(default_factory=dict)     # `import a.b.C;`의 짧은 이름마다 전체 이름
    idents: set[str] = field(default_factory=set)             # 코드에 나온 모든 이름
    declared: set[str] = field(default_factory=set)           # 소스가 선언한 타입과 변수의 이름


def _imports(source: str, deadline: float) -> _Imports:
    """소스에서 import 문, 쓰인 이름, 소스가 직접 선언한 이름을 모은다. 주석과 문자열은 지우고 본다.
    ``import a.b.*``로 들어온 이름이 실제로 어느 클래스인지 정하는 근거다."""
    out = _Imports()
    code = strip_java(source)
    _check(deadline)
    toks = [m.group(0) for m in _TOKEN.finditer(code)]
    n = len(toks)
    i = 0
    while i < n:
        if i % 16384 == 0:
            _check(deadline)
        t = toks[i]
        prev = toks[i - 1] if i > 0 else ""
        if t == "import" and prev != ".":
            j = i + 1
            static = j < n and toks[j] == "static"
            if static:
                j += 1
            parts: list[str] = []
            while j < n and len(parts) < _NAME_PARTS * 4:
                if _ident(toks[j]) or (toks[j] == "*" and parts and parts[-1] == "."):
                    parts.append(toks[j])
                    j += 1
                    if parts[-1] == "*":
                        break
                    if j < n and toks[j] == ".":
                        parts.append(".")
                        j += 1
                        continue
                break
            if j < n and toks[j] == ";" and parts and parts[-1] != ".":
                name = "".join(parts)
                if static:
                    out.statics.add(name)
                elif name.endswith(".*"):
                    out.wildcards.add(name[:-2])
                elif "." in name:
                    out.singles[name.rpartition(".")[2]] = name
            i = max(j, i + 1)
            continue
        if _ident(t):
            out.idents.add(t)
            nxt = toks[i + 1] if i + 1 < n else ""
            if prev in _TYPE_DECL and (i < 2 or toks[i - 2] != "."):
                out.declared.add(t)
            elif prev == "interface" and i > 1 and toks[i - 2] == "@":
                out.declared.add(t)
            elif ((_ident(prev) and prev not in _NOT_TYPE) or prev in (">", "]")) and nxt in ("=", ";", ",", ")", ":"):
                out.declared.add(t)
        i += 1
    return out


def _resolve(jars: Sequence[Path], types: Sequence[str], source: str, own: Sequence[str], timeout_s: float,
             cache: dict) -> tuple[str, ...]:
    """``resolve_types``의 실제 작업을 한다. 바꿀 근거가 없는 이름은 받은 그대로 둔다.
    와일드카드로 찾은 클래스는 다른 이름 뒤에 붙이고, 전체 수가 상한을 넘지 않게 자른다.
    시간이 없거나 읽을 수 있는 jar가 없으면 받은 이름을 그대로 반환한다."""
    given = tuple(types or ())
    if timeout_s <= 0 or not given:
        return given
    deadline = time.monotonic() + timeout_s
    cp = []
    for p in valid_jar_paths(jars):
        try:
            if os.stat(p).st_size <= MAX_JAR_BYTES:
                cp.append(p)
        except OSError:
            continue
    if not cp:
        return given
    listing = _listing(cp, deadline, cache)
    if not listing.where:
        return given

    def binary(name: str) -> str | None:
        b = _binary_name(name, listing) if len(name) <= 512 else None
        return b if b and valid_type_names([b]) == [b] else None

    imp = _imports(source, deadline) if source and len(source) <= MAX_SOURCE else None
    own_names = {str(x) for x in list(own or ())[:10_000]}
    first: dict[str, None] = {}
    wild: list[str] = []                        # 규칙 3을 적용할 와일드카드 이름
    for k, raw in enumerate(given):
        if k % 256 == 0:
            _check(deadline)
        name = str(raw)
        if name in first or name in wild:
            continue
        if binary(name):
            first.setdefault(name, None)                        # 규칙 1
        elif imp is not None and name in imp.statics:
            owner = name[:-2] if name.endswith(".*") else name.rpartition(".")[0]
            first.setdefault(owner if owner and binary(owner) else name, None)     # 규칙 2
        elif imp is not None and name.endswith(".*") and name[:-2] in imp.wildcards:
            wild.append(name)
        else:
            first.setdefault(name, None)                        # 규칙 4
    if not wild or imp is None:
        return tuple(first)
    # 3. 와일드카드 하나마다 후보 클래스를 모은다. 목록은 한 번만, 길이에 비례해 훑는다
    packages: dict[str, list[str]] = {}
    nested: dict[str, list[str]] = {}
    for i, cls in enumerate(listing.where):
        if i % 16384 == 0:
            _check(deadline)
        pkg, _, simple = cls.rpartition(".")
        if "$" not in simple:
            packages.setdefault(pkg, []).append(cls)
        else:
            outer, _, inner = cls.rpartition("$")
            if _ident(inner) and not inner[0] == "$":
                nested.setdefault(outer, []).append(cls)
    candidates: dict[str, list[tuple[str, str]]] = {}            # 와일드카드마다 (짧은 이름, 클래스) 목록
    for name in wild:
        base = name[:-2]
        b = binary(base)
        found = nested.get(b, []) if b else packages.get(base, [])
        if not found and not b:
            first.setdefault(name, None)                        # jar에 그런 패키지도 클래스도 없다
            continue
        candidates[name] = [(c.rpartition("$")[2] if b else c.rpartition(".")[2], c) for c in found]
    seen: dict[str, int] = {}
    for pairs in candidates.values():
        for simple in {s for s, _ in pairs}:
            seen[simple] = seen.get(simple, 0) + 1
    taken: set[str] = set()
    for pairs in candidates.values():
        _check(deadline)
        for simple, cls in pairs:
            single = imp.singles.get(simple)
            if (simple in imp.idents and seen[simple] == 1 and simple not in own_names
                    and simple not in imp.declared and (single is None or single == cls.replace("$", "."))
                    and valid_type_names([cls]) == [cls]):
                taken.add(cls)
    room = MAX_TYPES - len(valid_type_names(list(first)))
    extra = [c for c in sorted(taken) if c not in first][:max(0, room)]
    return (*first, *extra)


# ---------------------------------------------------------------- the call

def used_members(java_home: str, jars: Sequence[Path], types: Sequence[str], source: str, *,
                 timeout_s: float = 20.0, max_chars: int = 24000, max_member_chars: int = 6000,
                 cache: dict | None = None) -> MemberFacts:
    """다시 쓸 클래스의 소스가 쓰는 프레임워크 멤버를 골라 그 본문을 `javap` 바이트코드로 보여 줄 글을 만든다.
    JDK나 jar나 타입이 없거나, 시간이 넘거나, 출력을 읽을 수 없으면 빈 결과를 반환한다.
    `timeout_s`는 호출 전체의 시간이고, 자식 프로세스는 최대 4개이며 하나도 남기지 않는다.

    `cache` is a dict the caller owns (one per run): jar file lists and parsed classes are kept there under
    keys that start with "sbmig.port.members". Never raises."""
    try:
        return _used(java_home, jars, types, source, float(timeout_s), int(max_chars), int(max_member_chars),
                     cache if isinstance(cache, dict) else {})
    except _Deadline:
        log.debug("framework members not read: out of time after %.1f s", float(timeout_s))
        return MemberFacts()
    except Exception as e:  # noqa: BLE001 - 본문은 없어도 묻기는 계속한다
        log.debug("framework members not read (%s)", type(e).__name__)
        return MemberFacts()


def _used(java_home: str, jars: Sequence[Path], types: Sequence[str], source: str, timeout_s: float,
          max_chars: int, max_member_chars: int, cache: dict) -> MemberFacts:
    """``used_members``의 실제 작업을 한다. 아래를 더 읽을 타입이 없거나 시간이나 실행 횟수가 다할 때까지 반복한다.
    1. 타입의 클래스 파일을 jar에서 직접 읽어 javap에 줘도 안전한지 확인한다
    2. javap를 실행하고, 출력의 해시가 확인한 클래스 파일과 같을 때만 믿는다
    3. 보여 줄 멤버를 고르고, 거기에 더 필요한 타입을 다음에 읽는다
    첫 실행이 실패하면 빈 결과를 반환한다. 그 뒤에 읽지 못한 타입은 보여 주지 못했다고 이름만 남긴다."""
    deadline = time.monotonic() + max(0.0, timeout_s)
    if max_chars <= 0 or max_member_chars <= 0 or timeout_s <= 0:
        return MemberFacts()
    javap = javap_tool(java_home)
    if javap is None:
        return MemberFacts()
    names = valid_type_names(types)
    cp = []
    for p in valid_jar_paths(jars):
        try:
            if os.stat(p).st_size <= MAX_JAR_BYTES:
                cp.append(p)
        except OSError:
            continue
    if not names or not cp:
        return MemberFacts()
    listing = _listing(cp, deadline, cache)
    requested: list[str] = []
    missing: list[str] = []           # 요청했지만 어느 jar에도 없는 타입
    for t in names:
        b = _binary_name(t, listing)
        if b and b not in requested and valid_type_names([b]) == [b]:
            requested.append(b)
        elif b is None and t not in missing and listing.where:
            missing.append(t)         # jar 목록을 하나라도 읽었을 때만 없다고 말할 수 있다
    if not requested and not missing:
        return MemberFacts()
    src = _source_facts(str(source or ""), deadline)
    stamp = (str(javap), tuple((p, os.stat(p).st_size, os.stat(p).st_mtime_ns) for p in cp))
    escapes = prints_exact_constants(javap)
    classes: dict[str, _Class] = {}
    absent: set[str] = set()
    opaque: set[str] = set()          # 쓰이지만 본문을 전혀 보여 줄 수 없는 타입
    asked: set[str] = set()
    children = 0
    first = True
    reserve = min(1.0, timeout_s * 0.1)
    to_read = list(requested)
    while to_read:
        pending: list[str] = []
        infos: dict[str, _Info] = {}
        for n in to_read:
            key = ("sbmig.port.members:class", stamp, n)
            hit = cache.get(key, "")
            if hit == "":
                # 1. javap에 주기 전에 클래스 파일을 확인한다
                info = None
                if valid_type_names([n]) == [n] and n not in listing.dups:
                    _check(deadline)
                    try:
                        info = _class_info(_class_bytes(listing.where.get(n, ())), escapes, deadline)
                    except (OSError, ValueError, struct.error, zlib.error):
                        info = None
                if info is None or not info.clean or info.this != n:
                    hit = "opaque"
                    if len(cache) < _CACHE_CAP:
                        cache[key] = hit
                elif len(pending) < MAX_TYPES:
                    pending.append(n)
                    infos[n] = info
                    continue
                else:
                    continue
            asked.add(n)
            if hit is None:
                absent.add(n)
            elif hit == "opaque":
                opaque.add(n)
            else:
                classes[n] = hit
        if pending:
            # 두 번째 실행부터는 멤버를 고르고 글을 만들 시간을 조금 남긴다
            remaining = deadline - time.monotonic() - (0.0 if first else reserve)
            if children >= MAX_CHILDREN or remaining <= 0.05:
                break
            res = run_javap(javap, "bodies", cp, pending, timeout_s=remaining, max_bytes=MAX_BYTES)
            children += 1
            asked.update(pending)
            if not res.started or res.timed_out:
                if first:
                    return MemberFacts()
                break
            parsed = _parse(res.data.decode("utf-8", errors="replace"), deadline, drop_last=res.capped)
            # 2. 출력에 든 모든 클래스가 1에서 확인한 바이트와 같을 때만 출력을 믿는다
            names_seen = [c.name for c in parsed]
            trusted = len(set(names_seen)) == len(names_seen) and all(
                c.complete and c.name in infos and c.checksum[1]
                and _digest(c.checksum[0], infos[c.name].data) == c.checksum[1]
                and _members_agree(c, infos[c.name]) for c in parsed)
            if not trusted:
                log.debug("framework members: javap output not proven for %d type(s)", len(pending))
            for c in parsed if trusted else ():
                _check(deadline)
                _finish(c, infos[c.name], listing)
            got = {c.name: c for c in parsed} if trusted else {}
            for n in pending:
                c = got.get(n)
                if c is not None:
                    classes[n] = c
                    value: object = c
                else:
                    # 출력을 믿을 수 없거나, 출력 상한에 잘렸거나, javap가 출력하지 않은 클래스다
                    opaque.add(n)
                    value = "opaque"
                if len(cache) < _CACHE_CAP:
                    cache[("sbmig.port.members:class", stamp, n)] = value
        first = False
        sel = _select(src, requested, classes, absent | opaque, listing, deadline)
        to_read = [n for n in sel.needed if n not in asked]
    # 마지막 자식 뒤에도 읽지 못한 클래스는 읽지 못한 채로 두고 고른다
    sel = _select(src, requested, classes, absent | opaque, listing, deadline)
    sel.unresolved.update((t, "*") for t in opaque)
    # 어느 jar에도 없는 요청 타입도 보여 주지 못한 타입으로 적는다
    sel.unresolved.update((t, "*") for t in missing)
    facts = _render(classes, requested, sel, max_chars, max_member_chars, deadline)
    log.debug("framework members: shown=%d not_shown=%d chars=%d javap=%d", len(facts.shown), len(facts.not_shown),
              len(facts.text), children)
    return facts
