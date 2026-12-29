"""사내 프레임워크 jar에 든 클래스 이름을 읽어, 패키지가 어느 jar에 있는지 답하는 모듈.

Contract: `docs/INTERFACES.md` "v2.1z-fp". Pure: no import from `sbmig.loop`, no network, nothing is written. The fix
loop (`BuildFixLoop._family_index`) chooses the artifacts and gets the jars.

Jars are hostile input: only the ZIP's name list is read (never an entry's content), the entry count is checked before
`zipfile` parses the list, no path is built from an entry name, and a name that is not made of plain Java
identifiers is dropped, so every class name that leaves this module is safe to show in a prompt or a log."""
from __future__ import annotations

import io
import logging
import os
import re
import stat
from collections.abc import Iterable
from pathlib import Path

from sbmig.fwconvert.owncarry import JAR_MAX_BYTES

log = logging.getLogger("sbmig.build")

JAR_MAX_ENTRIES = 100_000              # 이름을 읽는 jar 하나의 항목 수 상한
ROOT_MIN_SEGMENTS = 3                  # jar의 공통 패키지를 프레임워크의 이름 범위로 보는 최소 단계 수

_CLASS_ENTRY_RE = re.compile(r"(?:[A-Za-z_][A-Za-z0-9_]*/)*[A-Za-z_][A-Za-z0-9_]*\.class")
_COORD_RE = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*")

Gav = tuple[str, str, str]


def safe_coordinates(group_id: str, artifact_id: str, version: str) -> bool:
    """좌표로 저장소 경로를 만들어도 되면 True를 반환한다. 영문자, 숫자, ``_ - .``만 허용한다.
    속성이 풀리지 않은 버전이나 버전 범위는 False다. 그런 아티팩트의 jar는 찾지 않는다."""
    return all(bool(x) and _COORD_RE.fullmatch(x) is not None for x in (group_id, artifact_id, version))


def local_jar(repo: Path, group_id: str, artifact_id: str, version: str) -> tuple[Path, str]:
    """로컬 Maven 저장소에서 jar가 있을 경로와 그 상태를 반환한다. 좌표는 ``safe_coordinates``로 먼저 확인해야 한다.
    상태는 셋이다. ``file``은 일반 파일이다. ``absent``는 파일이 없다. ``other``는 링크나 폴더라서 읽지 않는다."""
    path = repo.joinpath(*group_id.split("."), artifact_id, version, f"{artifact_id}-{version}.jar")
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return path, "absent"
    return path, "file" if stat.S_ISREG(mode) else "other"


def _folders(path: Path) -> list[str]:
    """폴더 바로 아래에 있는 실제 폴더의 이름을 정렬해서 반환한다. 링크는 뺀다. 읽지 못하면 빈 목록이다."""
    try:
        with os.scandir(path) as it:
            return sorted(e.name for e in it if e.is_dir(follow_symlinks=False) and _COORD_RE.fullmatch(e.name))
    except OSError:
        return []


def local_artifacts(repo: Path, group_id: str) -> list[str]:
    """로컬 Maven 저장소의 groupId 폴더 바로 아래에 있는 폴더 이름을 반환한다. artifactId의 후보다."""
    return _folders(repo.joinpath(*group_id.split("."))) if _COORD_RE.fullmatch(group_id or "") else []


def local_versions(repo: Path, group_id: str, artifact_id: str) -> list[str]:
    """로컬 Maven 저장소에 jar가 있는 버전만 반환한다. 순서는 이름순이고 버전의 높고 낮음과 다르다."""
    if not safe_coordinates(group_id, artifact_id, "0"):
        return []
    base = repo.joinpath(*group_id.split("."), artifact_id)
    return [v for v in _folders(base) if local_jar(repo, group_id, artifact_id, v)[1] == "file"]


def jar_classes(source: Path | bytes) -> list[str] | None:
    """jar에 든 최상위 클래스의 전체 이름 목록을 반환한다. jar의 파일 이름 목록만 읽고 내용은 풀지 않는다.
    중첩 클래스, ``META-INF`` 아래의 파일, 자바 이름이 아닌 항목은 뺀다.
    ZIP이 아니거나, 너무 크거나, 읽지 못하면 None을 반환한다. 링크는 따라가지 않는다. 예외를 던지지 않는다."""
    from sbmig.analyze.packaged import Caps, _open_zip
    try:
        if isinstance(source, (bytes, bytearray)):
            return _class_names(io.BytesIO(source), len(source), "jar", Caps, _open_zip)
        fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                     | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as fp:
            st = os.fstat(fp.fileno())
            if not stat.S_ISREG(st.st_mode):
                return None
            return _class_names(fp, st.st_size, Path(source).name, Caps, _open_zip)
    except Exception as e:  # noqa: BLE001 - 읽지 못한 jar는 클래스를 모르는 것으로 둔다
        log.debug("framework classes: a jar is not readable: %s", type(e).__name__)
        return None


def _class_names(fp, size: int, label: str, caps_type, open_zip) -> list[str]:
    zf = open_zip(fp, size, caps_type(archive_bytes=JAR_MAX_BYTES, entries=JAR_MAX_ENTRIES), label)
    try:
        names = [i.filename for i in zf.infolist()]
    finally:
        zf.close()
    out: dict[str, None] = {}
    for name in names:
        # module-info, META-INF, 중첩 클래스의 이름에는 - 나 $가 있어서 이 모양에 맞지 않는다
        if _CLASS_ENTRY_RE.fullmatch(name):
            out[name[:-len(".class")].replace("/", ".")] = None
    return list(out)


def _package_of(fqcn: str) -> str:
    return fqcn.rpartition(".")[0]


def _root_of(classes: Iterable[str]) -> str:
    """jar의 모든 클래스가 함께 쓰는 패키지 앞부분을 반환한다. 세 단계보다 짧으면 빈 문자열이다.
    두 단계 앞부분은 회사 이름까지만 같은 것이라, 프레임워크가 아닌 사내 라이브러리의 패키지도 덮는다."""
    common: list[str] | None = None
    for pkg in {_package_of(c) for c in classes}:
        parts = pkg.split(".") if pkg else []
        if common is None:
            common = parts
            continue
        n = 0
        while n < min(len(common), len(parts)) and common[n] == parts[n]:
            n += 1
        common = common[:n]
    return ".".join(common) if common and len(common) >= ROOT_MIN_SEGMENTS else ""


class FamilyIndex:
    """프레임워크 jar들의 클래스 이름을 모아 두고, 패키지나 클래스가 어느 jar에 있는지 답하는 클래스.
    수정 루프가 빌드 오류의 없는 패키지를 이 목록에서 찾아 LLM에 알려 준다.

    Built from `[(g, a, v, [fqcn, ...]), ...]`; the input order is the order of every answer except `classes_named`."""

    def __init__(self, jars: Iterable[tuple[str, str, str, list[str]]] = ()):
        self._jars: list[tuple[str, str, str, int]] = []
        self._packages: dict[str, list[Gav]] = {}
        self._simple: dict[str, set[tuple[str, str, str, str]]] = {}
        self._roots: set[str] = set()
        for g, a, v, classes in jars:
            self._jars.append((g, a, v, len(classes)))
            for pkg in dict.fromkeys(_package_of(c) for c in classes):
                if pkg:
                    self._packages.setdefault(pkg, []).append((g, a, v))
            for c in classes:
                self._simple.setdefault(c.rpartition(".")[2], set()).add((c, g, a, v))
            root = _root_of(classes)
            if root:
                self._roots.add(root)

    @property
    def jars(self) -> list[tuple[str, str, str, int]]:
        """읽은 jar의 (groupId, artifactId, 버전, 클래스 수) 목록을 반환한다."""
        return list(self._jars)

    @property
    def empty(self) -> bool:
        """클래스를 하나도 읽지 못했으면 True를 반환한다. 그때는 이 목록으로 아무것도 판단하지 않는다."""
        return not self._simple

    @property
    def package_count(self) -> int:
        """클래스가 들어 있는 패키지의 수를 반환한다."""
        return len(self._packages)

    def holders(self, package: str) -> list[Gav]:
        """그 패키지에 바로 속한 클래스가 있는 jar들의 좌표를 반환한다. 없으면 빈 목록이다."""
        return list(self._packages.get(package, ()))

    def classes_named(self, simple: str) -> list[tuple[str, str, str, str]]:
        """단순 이름이 같은 클래스를 (전체 이름, groupId, artifactId, 버전)으로 모두 찾아 정렬해서 반환한다.
        다른 패키지로 옮겨 간 클래스를 찾을 때 쓴다."""
        return sorted(self._simple.get(simple, ()))

    def covers(self, package: str) -> bool:
        """패키지가 프레임워크의 이름 범위에 들면 True를 반환한다. jar의 클래스가 함께 쓰는 패키지 앞부분이 그 범위다.
        True인데 ``holders``가 비어 있으면 읽은 jar에는 그 패키지가 없다. False면 이 목록은 그 패키지를 모른다."""
        return any(package == r or package.startswith(r + ".") for r in self._roots)

    def version_of(self, group_id: str, artifact_id: str) -> str:
        """읽은 jar 가운데 그 아티팩트의 버전을 반환한다. 읽은 적이 없으면 빈 문자열이다."""
        return next((v for g, a, v, _n in self._jars if (g, a) == (group_id, artifact_id)), "")
