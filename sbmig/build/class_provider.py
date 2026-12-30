"""오류 줄에 쓰인 클래스와 그 클래스를 제공하는 라이브러리를 찾는 모듈.
javac 문구가 라이브러리를 말하지 않는 오류에서 쓴다.

`cannot access javax.servlet.Filter` names only the javax type the library still uses; the library itself
is the class on the failing line (`new FilterRegistrationBean<>(new com.x.LibFilter())` in the generated
`WebXmlRegistrations.java`, or a simple name an explicit import resolves). Only the platform's own packages
(`PLATFORM_PREFIXES`) are skipped by name; whether a class on the line is the owner is decided by evidence:
when the error names a missing `javax.*` type, the class file must refer to that package (`class_refers`).
Means, cheapest first, all bounded and read-only: the jars of the dependencies the project poms declare (in
the local repository), the run's bundled-jar inventory. The classpath resolution is the caller's last means
(one per run, see `BuildFixLoop._line_class_library`). Contract: `docs/INTERFACES.md` "v2.1z-dd".
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from pathlib import Path

from sbmig.core.models import GAV, JarCoordinate

log = logging.getLogger("sbmig.build")

# 플랫폼 자신의 패키지다. 오류 줄에 있어도 원인 후보로 보지 않는다
PLATFORM_PREFIXES = ("java.", "javax.", "jakarta.")
# javac 문구가 소유 클래스로 이 타입을 말하면 라이브러리를 말한 것으로 보지 않는다
API_PREFIXES = ("java.", "javax.", "jakarta.", "jdk.", "sun.", "com.sun.", "org.springframework.", "org.slf4j.",
                "ch.qos.logback.", "org.apache.logging.", "org.apache.commons.logging.", "lombok.", "kotlin.")
MAX_LINE_CHARS = 4000                 # 오류 줄 하나에서 읽는 글자 수
MAX_SOURCE_BYTES = 2 * 1024 * 1024    # 오류 파일에서 읽는 바이트 수
MAX_JAR_BYTES = 64 * 1024 * 1024      # 클래스 확인을 위해 여는 jar 하나의 크기 상한
MAX_JARS = 60                         # 한 클래스를 찾으며 여는 jar 수 상한
MAX_VERSIONS = 3                      # 버전을 모르는 선언에서 확인하는 로컬 저장소 버전 수
MAX_CLASS_BYTES = 4 * 1024 * 1024     # 근거를 찾으려고 읽는 class 엔트리 하나의 크기 상한

_FQ_RE = re.compile(r"(?<![\w$.])((?:[a-z_][\w$]*\.)+[A-Z][\w$]*)")
_SIMPLE_RE = re.compile(r"(?<![\w$.])([A-Z][\w$]*)\b")
_IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+([\w.]+)[ \t]*;", re.MULTILINE)
_STRING_RE = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
_JAVAX_TYPE_RE = re.compile(r"(?<![\w$.])(javax\.[a-z_][a-z0-9_]*)\.(?:[a-z_][\w$]*\.)*[A-Z][\w$]*")


def is_api_class(fqcn: str) -> bool:
    """플랫폼이나 이관 대상 API의 클래스면 True를 반환한다. javac가 라이브러리를 말했는지 판단할 때 쓴다."""
    return fqcn.startswith(API_PREFIXES)


def missing_javax_packages(text: str) -> list[bytes]:
    """오류 문구에 나온 javax 타입의 패키지를 class 파일 안의 표기(``javax/servlet/``)로 반환한다.
    수정 루프가 이 목록으로 오류를 일으킨 라이브러리를 찾는다. 이 패키지를 참조하는 class 파일이 든 jar가 원인이다.
    오류 문구에 javax 타입이 없으면 빈 목록이다. 그때는 클래스가 들어 있는지만 보고 jar를 고른다."""
    out: list[bytes] = []
    for m in _JAVAX_TYPE_RE.finditer(text or ""):
        b = (m.group(1).replace(".", "/") + "/").encode()
        if b not in out:
            out.append(b)
    return out


def _code_of(line: str) -> str:
    # 문자열과 줄 주석은 클래스 이름으로 보지 않는다
    code = _STRING_RE.sub('""', line[:MAX_LINE_CHARS])
    cut = code.find("//")
    return code[:cut] if cut >= 0 else code


def line_classes(text: str, line: int, *, own: Callable[[str], bool] = lambda _fq: False) -> list[str]:
    """소스 ``text``의 ``line``번째 줄에 쓰인 라이브러리 클래스 FQCN 목록을 반환한다.
    줄에 전체 이름으로 쓴 클래스가 먼저고, 그다음이 import로 찾은 단순 이름이다.
    java, javax, jakarta 패키지와 ``own``이 프로젝트 클래스라고 답한 것은 뺀다."""
    if not text or line < 1:
        return []
    lines = text.splitlines()
    if line > len(lines):
        return []
    code = _code_of(lines[line - 1])
    out: list[str] = []

    def add(fq: str) -> None:
        if fq in out or fq.startswith(PLATFORM_PREFIXES):
            return
        try:
            if own(fq):
                return
        except Exception:  # noqa: BLE001 - 판단하지 못하면 후보로 둔다
            pass
        out.append(fq)

    for m in _FQ_RE.finditer(code):
        add(m.group(1))
    imports = {imp.rsplit(".", 1)[-1]: imp for imp in _IMPORT_RE.findall(text[:MAX_SOURCE_BYTES])}
    for m in _SIMPLE_RE.finditer(code):
        start = m.start(1)
        if start > 0 and code[start - 1] == ".":
            continue
        fq = imports.get(m.group(1))
        if fq:
            add(fq)
    return out


def class_entries(fqcn: str) -> list[str]:
    """FQCN이 jar 안에서 가질 수 있는 class 엔트리 이름 목록을 반환한다. 중첩 클래스 경로도 넣는다."""
    from sbmig.build.classpath import _class_entries
    return [e for e, _src in _class_entries(fqcn)]


def jar_has_class(jar: Path, fqcn: str) -> bool | None:
    """jar 파일에 그 클래스가 있으면 True, 없으면 False를 반환한다. 읽지 못한 jar면 None이다.
    크기와 항목 수 상한을 지키는 읽기 함수(``sbmig.analyze.packaged``)로 연다."""
    from sbmig.analyze.packaged import Caps, _open_zip
    entries = class_entries(fqcn)
    if not entries:
        return False
    try:
        size = jar.stat().st_size
        with jar.open("rb") as fp:
            zf = _open_zip(fp, size, Caps(archive_bytes=MAX_JAR_BYTES), jar.name)
            try:
                names = {i.filename for i in zf.infolist()}
            finally:
                zf.close()
    except Exception as e:  # noqa: BLE001 - 깨진 jar(CRC, 압축 스트림, 형식)는 읽지 못한 것으로 둔다
        log.debug("class provider: %s not readable: %s", jar, e)
        return None
    return any(e in names for e in entries)


MAX_SUPERTYPES = 16              # 근거를 찾으며 따라가는 상위 타입(같은 jar 안) 수 상한
_CP_SIZES = {3: 4, 4: 4, 5: 8, 6: 8, 7: 2, 8: 2, 9: 4, 10: 4, 11: 4, 12: 4, 15: 3, 16: 2, 17: 4, 18: 4, 19: 2, 20: 2}


def _constant_pool(data: bytes) -> tuple[dict[int, str], dict[int, int], list[int], int] | None:
    """class 파일의 상수 풀을 읽어 (문자열 상수, 클래스 상수, 디스크립터 번호, 상수 풀이 끝나는 위치)를 반환한다.
    class 파일이 아니거나 모르는 상수가 있으면 None이고, 깨졌으면 예외를 던진다."""
    import struct
    if data[:4] != b"\xca\xfe\xba\xbe":
        return None
    count = struct.unpack(">H", data[8:10])[0]
    pos, i = 10, 1
    utf8: dict[int, str] = {}
    classes: dict[int, int] = {}
    descs: list[int] = []
    while i < count:
        tag = data[pos]
        if tag == 1:
            n = struct.unpack(">H", data[pos + 1:pos + 3])[0]
            utf8[i] = data[pos + 3:pos + 3 + n].decode("utf-8", errors="replace")
            pos += 3 + n
        elif tag in _CP_SIZES:
            if tag == 7:
                classes[i] = struct.unpack(">H", data[pos + 1:pos + 3])[0]
            elif tag == 12:                         # NameAndType의 둘째 값이 디스크립터다
                descs.append(struct.unpack(">H", data[pos + 3:pos + 5])[0])
            elif tag == 16:                         # MethodType
                descs.append(struct.unpack(">H", data[pos + 1:pos + 3])[0])
            pos += 1 + _CP_SIZES[tag]
            if tag in (5, 6):
                i += 1                              # long과 double은 두 칸을 차지한다
        else:
            return None
        i += 1
    return utf8, classes, descs, pos


def _class_head(data: bytes) -> tuple[dict[int, str], list[str], int] | None:
    """class 파일의 앞부분을 읽어 (문자열 상수, 상위 타입 이름, 필드 목록이 시작하는 위치)를 반환한다.
    상위 타입만 볼 때와 필드, 메서드까지 볼 때 같이 쓴다. class 파일이 아니면 None이고, 깨졌으면 예외를 던진다."""
    import struct
    pool = _constant_pool(data)
    if pool is None:
        return None
    utf8, classes, _descs, pos = pool
    _flags, _this, sup, n_if = struct.unpack(">HHHH", data[pos:pos + 8])
    idx = [sup] + [struct.unpack(">H", data[pos + 8 + 2 * k:pos + 10 + 2 * k])[0] for k in range(n_if)]
    return utf8, [utf8[classes[x]] for x in idx if x in classes and classes[x] in utf8], pos + 8 + 2 * n_if


_DESC_TYPE_RE = re.compile(r"L([^;<>()\[]+);")


def class_references(data: bytes) -> tuple[list[str], set[str]] | None:
    """class 파일의 (상위 타입, 참조하는 모든 타입)을 내부 이름(``a/b/C``)으로 반환한다. 읽지 못하면 None이다.
    클래스 상수와 디스크립터만 본다. 문자열 상수나 애너테이션에 나온 이름은 참조로 보지 않는다."""
    shape = class_shape(data)
    if shape is None:
        return None
    try:
        pool = _constant_pool(data)
        if pool is None:
            return None
        utf8, classes, descs, _pos = pool
        out: set[str] = set()
        for name in (utf8[i] for i in classes.values()):
            if name.startswith("["):
                out.update(_DESC_TYPE_RE.findall(name))
            else:
                out.add(name)
        for d in (*shape[1], *(utf8[i] for i in descs)):
            out.update(_DESC_TYPE_RE.findall(d))
        return shape[0], out
    except Exception:  # noqa: BLE001 - 깨진 class 파일은 읽지 못한 것으로 둔다
        return None


def supertypes(data: bytes) -> list[str]:
    """class 파일에서 상위 클래스와 인터페이스의 내부 이름(``a/b/C``)을 반환한다.
    얇은 하위 클래스는 javax 타입을 직접 참조하지 않으므로, 이 이름을 따라가 상위 타입의 class 파일도 확인한다.
    class 파일이 아니거나 깨져서 읽지 못하면 빈 목록이다. 그때는 상위 타입을 더 따라가지 않는다."""
    try:
        head = _class_head(data)
        return head[1] if head is not None else []
    except Exception:  # noqa: BLE001 - 깨진 class 파일은 상위 타입이 없는 것으로 둔다
        return []


def class_shape(data: bytes) -> tuple[list[str], list[str]] | None:
    """class 파일의 (상위 타입 이름, 필드와 메서드의 디스크립터)를 반환한다. 읽지 못하면 None이다.
    상수 풀의 문자열이나 애너테이션은 넣지 않는다. 글자로만 나온 이름은 그 타입을 쓴다는 근거가 아니기 때문이다."""
    import struct
    try:
        head = _class_head(data)
        if head is None:
            return None
        utf8, sups, pos = head
        out: list[str] = []
        for _part in ("fields", "methods"):
            n = struct.unpack(">H", data[pos:pos + 2])[0]
            pos += 2
            for _ in range(n):
                _flags, _name, desc, attrs = struct.unpack(">HHHH", data[pos:pos + 8])
                pos += 8
                out.append(utf8[desc])
                for _a in range(attrs):
                    pos += 6 + struct.unpack(">I", data[pos + 2:pos + 6])[0]
        return (sups, out) if pos <= len(data) else None
    except Exception:  # noqa: BLE001 - 깨진 class 파일은 읽지 못한 것으로 둔다
        return None


def class_refers(jar: Path, fqcn: str, needles: Iterable[bytes]) -> bool | None:
    """jar 안 그 클래스나 같은 jar 안의 상위 타입 class 파일이 ``needles``(``javax/servlet/`` 같은 패키지 표기)를 담으면 True다.
    클래스가 없거나 아무도 담지 않으면 False, 읽지 못하면 None이다. 엔트리마다 크기 상한 안에서 읽는다.

    A thin subclass (SiteMesh 2's `PageFilter extends SiteMeshFilter`) names no javax type itself: its
    superclass and interfaces inside the same jar are read too (at most `MAX_SUPERTYPES` classes)."""
    from sbmig.analyze.packaged import Caps, _open_zip
    wanted = [n for n in needles if n]
    if not wanted:
        return False
    try:
        size = jar.stat().st_size
        with jar.open("rb") as fp:
            zf = _open_zip(fp, size, Caps(archive_bytes=MAX_JAR_BYTES), jar.name)
            try:
                names = {i.filename: i for i in zf.infolist()}
                first = next((e for e in class_entries(fqcn) if e in names), None)
                if first is None:
                    return False
                todo, seen = [first], {first}
                while todo and len(seen) <= MAX_SUPERTYPES:
                    info = names[todo.pop(0)]
                    if info.file_size > MAX_CLASS_BYTES or info.compress_size > MAX_CLASS_BYTES:
                        return None
                    with zf.open(info) as f:
                        data = f.read(MAX_CLASS_BYTES + 1)
                    if any(n in data for n in wanted):
                        return True
                    for sup in supertypes(data):
                        entry = sup + ".class"
                        if entry in names and entry not in seen and not sup.startswith("java/"):
                            seen.add(entry)
                            todo.append(entry)
            finally:
                zf.close()
    except Exception as e:  # noqa: BLE001 - 깨진 jar나 엔트리(CRC, 압축 스트림)는 읽지 못한 것으로 둔다
        log.debug("class provider: %s not readable: %s", jar, e)
        return None
    return False


JAVAX_SERVLET, JAKARTA_SERVLET = "javax/servlet/", "jakarta/servlet/"


def javax_servlet_class(jar: Path, fqcn: str) -> bool | None:
    """jar 안의 그 클래스가 javax.servlet용으로 컴파일된 것이면 True를 반환한다. 아니면 False다.
    클래스가 없거나 읽지 못하면 None이다. 등록을 결과에서 빼는 근거로 쓰므로 확실한 것만 True다.
    - 클래스나 같은 jar 안의 상위 타입이 javax.servlet 타입을 상속하거나 구현한다
    - 상속으로 알 수 없으면, 필드나 메서드의 디스크립터에 javax.servlet 타입이 있다
    - jakarta.servlet 쪽에도 같은 근거가 있으면 False다. 두 쪽을 모두 지원하는 라이브러리는 실행된다

    Strings and annotations are no evidence. Same bounds as `class_refers`: at most `MAX_SUPERTYPES` classes of one
    jar, each at most `MAX_CLASS_BYTES`."""
    from sbmig.analyze.packaged import Caps, _open_zip
    sups: list[str] = []
    descs: list[str] = []
    try:
        size = jar.stat().st_size
        with jar.open("rb") as fp:
            zf = _open_zip(fp, size, Caps(archive_bytes=MAX_JAR_BYTES), jar.name)
            try:
                names = {i.filename: i for i in zf.infolist()}
                first = next((e for e in class_entries(fqcn) if e in names), None)
                if first is None:
                    return None
                todo, seen = [first], {first}
                while todo:
                    info = names[todo.pop(0)]
                    if info.file_size > MAX_CLASS_BYTES or info.compress_size > MAX_CLASS_BYTES:
                        return None
                    with zf.open(info) as f:
                        shape = class_shape(f.read(MAX_CLASS_BYTES + 1))
                    if shape is None:
                        return None
                    sups += shape[0]
                    descs += shape[1]
                    for sup in shape[0]:
                        entry = sup + ".class"
                        if entry in names and entry not in seen and len(seen) < MAX_SUPERTYPES:
                            seen.add(entry)
                            todo.append(entry)
            finally:
                zf.close()
    except Exception as e:  # noqa: BLE001 - 깨진 jar나 엔트리는 읽지 못한 것으로 둔다
        log.debug("class provider: %s not readable: %s", jar, e)
        return None
    old, new = (any(s.startswith(x) for s in sups) for x in (JAVAX_SERVLET, JAKARTA_SERVLET))
    if old or new:
        return old and not new
    old, new = (any("L" + x in d for d in descs) for x in (JAVAX_SERVLET, JAKARTA_SERVLET))
    return old and not new


def _owns(jar: Path, fqcn: str, refers: tuple[bytes, ...]) -> bool:
    # 오류가 javax 타입을 말하면 class 파일이 그 패키지를 참조해야 소유 클래스다. 말하지 않으면 있으면 된다
    if refers:
        return bool(class_refers(jar, fqcn, refers))
    return bool(jar_has_class(jar, fqcn))


def _repo_jar(repo: Path, g: GAV, version: str) -> Path:
    tail = f"-{g.classifier}" if g.classifier else ""
    return repo.joinpath(*g.group_id.split("."), g.artifact_id, version, f"{g.artifact_id}-{version}{tail}.jar")


def _versions_of(repo: Path, g: GAV) -> list[str]:
    """선언된 의존성의 jar를 찾아볼 버전 목록을 반환한다. 선언에 버전이 있으면 그 버전 하나다.
    버전이 없거나 속성, 범위로 쓰여 있으면 로컬 저장소에 받아 둔 버전 가운데 이름순으로 마지막 몇 개를 쓴다.
    로컬 저장소에 받아 둔 것이 없으면 빈 목록이고, 그 의존성은 건너뛴다."""
    if g.version and "${" not in g.version and not g.version.startswith(("[", "(")):
        return [g.version]
    d = repo.joinpath(*g.group_id.split("."), g.artifact_id)
    try:
        names = sorted(x.name for x in d.iterdir() if x.is_dir())
    except OSError:
        return []
    return names[-MAX_VERSIONS:]


def declared_provider(repo: Path | None, deps: Iterable[GAV], fqcn: str,
                      refers: tuple[bytes, ...] = ()) -> GAV | None:
    """선언된 의존성의 로컬 저장소 jar 가운데 그 클래스를 가진 것의 좌표를 반환한다. 없으면 None이다.
    ``refers``가 있으면 그 패키지를 참조하는 class 파일만 인정한다.
    버전을 모르는 선언은 로컬 저장소의 최근 버전 몇 개를 본다. 여는 jar 수에 상한이 있다."""
    if repo is None or not fqcn:
        return None
    opened = 0
    seen: set[str] = set()
    for g in deps:
        if not g.group_id or not g.artifact_id or g.type not in (None, "", "jar"):
            continue
        for v in _versions_of(repo, g):
            ident = f"{g.key}:{v}:{g.classifier or ''}"
            if ident in seen:
                continue
            seen.add(ident)
            jar = _repo_jar(repo, g, v)
            if not jar.is_file():
                continue
            if opened >= MAX_JARS:
                return None
            opened += 1
            try:
                owns = _owns(jar, fqcn, tuple(refers))
            except Exception as e:  # noqa: BLE001 - 읽지 못한 jar는 건너뛰고 다음 jar를 본다
                log.debug("class provider: %s skipped: %s", jar, e)
                owns = False
            if owns:
                return g.model_copy(update={"version": v})
    return None


def bundled_provider(root: Path, jars: Iterable[JarCoordinate], fqcn: str,
                     refers: tuple[bytes, ...] = ()) -> JarCoordinate | None:
    """번들 jar 목록에서 그 클래스의 패키지를 제공하는 jar를 반환한다. 없으면 None이다.
    jar 파일을 읽을 수 있으면 클래스가 실제로 있는지 확인한다. 경로가 프로젝트 밖이면 쓰지 않는다.
    ``refers``가 있으면 class 파일이 그 패키지를 참조해야 하고, 읽지 못한 jar는 쓰지 않는다."""
    from sbmig.analyze.bundled_jars import providers
    pkg = fqcn.rsplit(".", 1)[0] if "." in fqcn else ""
    if not pkg:
        return None
    try:
        hits = list(providers(list(jars), pkg) or [])
    except Exception as e:  # noqa: BLE001
        log.debug("class provider: bundled providers(%s): %s", pkg, e)
        return None
    try:
        base = root.resolve()
    except OSError:
        return None
    for j in hits:
        p = (root / j.path)
        try:
            inside = p.resolve().is_relative_to(base)
        except OSError:
            inside = False
        if not inside:
            continue
        if refers:
            if p.is_file() and class_refers(p, fqcn, refers):
                return j
            continue
        has = jar_has_class(p, fqcn) if p.is_file() else None
        if has is False:
            continue
        return j
    return None


def classpath_provider(entries: Iterable[Path | str], repo: Path | None, root: Path, fqcn: str,
                       refers: tuple[bytes, ...] = ()) -> GAV | None:
    """이미 구한 classpath 항목에서 그 클래스를 가진 jar의 좌표를 반환한다. 없으면 None이다.
    프로젝트 안의 jar(reactor 형제 모듈)와 디렉토리는 보지 않는다. ``refers``가 있으면 그 패키지를 참조해야 한다."""
    from sbmig.build.classpath import _jar_entries, gav_for_jar
    entries_of = class_entries(fqcn)
    try:
        base = root.resolve()
    except OSError:
        return None
    for cp in entries:
        jar = Path(cp)
        try:
            if jar.suffix.lower() not in (".jar", ".zip") or not jar.is_file() or jar.resolve().is_relative_to(base):
                continue
            if not any(e in _jar_entries(jar) for e in entries_of):
                continue
            if refers and not class_refers(jar, fqcn, refers):
                continue
            g = gav_for_jar(jar, repo)
        except Exception as e:  # noqa: BLE001 - 읽지 못한 jar는 건너뛴다
            log.debug("class provider: classpath entry %s skipped: %s", jar, e)
            continue
        if g is not None:
            return g
    return None
