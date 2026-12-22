"""레시피 실행이 실패했을 때 다음 실행 방식을 정하는 데 쓰는 도구 모음.
Maven 출력에서 실패한 플러그인을 읽고, 건너뛰기 속성 표를 읽고, 같은 reactor 모듈의 임시 jar와 pom을 만든다.

Pure helpers of the recipe-run ladder in `runner.OpenRewriteRunner.run` (rungs forked, tolerant, skipped,
nofork, nofork-stubs). Nothing here runs Maven. Contract: docs/INTERFACES.md "v2.1z-cr".
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger("sbmig.rewrite")

# 컴파일 오류를 넘기는 속성. maven-compiler-plugin의 compile, testCompile 모두 이 값을 읽는다
TOLERATE_COMPILE = "maven.compiler.failOnError=false"
COMPILER_ARTIFACT = "maven-compiler-plugin"
COMPILER_GOALS = ("compile", "testCompile")
REWRITE_ARTIFACT = "rewrite-maven-plugin"
# 기본 건너뛰기 표의 위치(저장소 루트 기준)
SKIP_TABLE_REL = "knowledge/rewrite/skip_properties.yml"
# 임시 저장소에 넣을 모듈 수의 상한. 넘는 모듈은 넣지 않는다
MAX_STUB_MODULES = 300
# target/classes를 jar로 묶을 때의 상한. 넘으면 빈 jar를 둔다
MAX_CLASSES_FILES = 100_000
MAX_CLASSES_BYTES = 512 * 1024 * 1024

# Maven의 실패 줄: `Failed to execute goal <g>:<a>:<v>:<goal> (<id>) on project <p>: <message>`.
# goal을 `antrun:run@x`처럼 짧은 이름으로 실행해도 Maven은 이 줄에 전체 좌표를 출력한다
_FAILED_GOAL_RE = re.compile(
    r"Failed to execute goal (?P<g>[A-Za-z0-9_.\-]+):(?P<a>[A-Za-z0-9_.\-]+):(?P<v>[^:\s]+):(?P<goal>[A-Za-z0-9_.\-]+)"
    r"(?: \((?P<id>[^)]*)\))? on project (?P<p>[^\s:]+)")
_COORD_PART_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-+]*$")
_MAVEN_VERSION_RE = re.compile(r"Apache Maven (\d+)\.(\d+)(?:\.(\d+))?")


@dataclass(frozen=True)
class FailedGoal:
    """Maven이 실패했다고 보고한 플러그인 실행 하나를 담는 클래스."""
    group_id: str
    artifact_id: str
    version: str
    goal: str
    execution: str
    project: str

    @property
    def key(self) -> str:
        """플러그인의 ``groupId:artifactId``를 반환한다. 이미 건너뛴 플러그인이 또 실패했는지 볼 때 쓴다."""
        return f"{self.group_id}:{self.artifact_id}"

    @property
    def is_compiler(self) -> bool:
        """컴파일러 플러그인에서 난 실패면 True를 반환한다.
        True면 컴파일 오류를 넘기고 다시 실행하고, False면 실패한 플러그인을 건너뛰고 다시 실행한다."""
        return self.artifact_id == COMPILER_ARTIFACT and self.goal in COMPILER_GOALS

    def short(self) -> str:
        """로그와 실패 이유에 쓸 짧은 이름을 반환한다. 예를 들면 ``maven-antrun-plugin:run (assemble)``이다."""
        return f"{self.artifact_id}:{self.goal}" + (f" ({self.execution})" if self.execution else "")


def failed_goals(text: str) -> list[FailedGoal]:
    """Maven 출력에서 실패한 플러그인 실행을 순서대로, 중복 없이 반환한다.
    좌표가 없는 실패(의존성 해결 실패, 부모 pom 없음)는 넣지 않는다."""
    out: list[FailedGoal] = []
    for line in (text or "").splitlines():
        if "Failed to execute goal" not in line:
            continue
        m = _FAILED_GOAL_RE.search(line)
        if not m:
            continue
        fg = FailedGoal(m.group("g"), m.group("a"), m.group("v"), m.group("goal"), m.group("id") or "",
                        m.group("p"))
        if fg not in out:
            out.append(fg)
    return out


def lifecycle_failure(text: str) -> FailedGoal | None:
    """fork한 생명주기에서 실패한 첫 플러그인 실행을 반환한다. 레시피 플러그인 자신의 실패는 넣지 않는다.
    없으면 None이다(모델 단계 실패, 의존성 해결 실패, 레시피 실패)."""
    for fg in failed_goals(text):
        if fg.artifact_id != REWRITE_ARTIFACT:
            return fg
    return None


# ------------------------------------------------------------------ 건너뛰기 속성 표
@dataclass(frozen=True)
class SkipRow:
    """플러그인 하나를 건너뛰게 하는 Maven 속성 한 줄을 담는 클래스."""
    plugin: str            # "<groupId>:<artifactId>" 또는 "<artifactId>"
    name: str
    value: str = "true"

    @property
    def artifact_id(self) -> str:
        """플러그인의 artifactId를 반환한다."""
        return self.plugin.rsplit(":", 1)[-1]

    @property
    def group_id(self) -> str:
        """플러그인의 groupId를 반환한다. 빈 문자열이면 표에 groupId를 쓰지 않은 줄이다.
        그런 줄은 artifactId만 같으면 맞는 줄로 본다."""
        return self.plugin.rsplit(":", 1)[0] if ":" in self.plugin else ""

    def matches(self, group_id: str, artifact_id: str) -> bool:
        """이 줄이 그 플러그인의 줄인지 반환한다. groupId는 양쪽에 있을 때만 비교한다."""
        if self.artifact_id != artifact_id:
            return False
        return not self.group_id or not group_id or self.group_id == group_id

    @property
    def define(self) -> str:
        """이 플러그인을 건너뛰게 하는 ``이름=값``을 반환한다. Maven 명령에서 ``-D`` 뒤에 붙인다."""
        return f"{self.name}={self.value}"


def parse_skip_row(row: Any) -> SkipRow | None:
    """표나 설정의 한 줄(dict 또는 plugin / property 속성을 가진 객체)을 SkipRow로 바꾼다.
    plugin과 property가 모두 있어야 하고, 이름에 공백이나 따옴표가 없어야 한다. 아니면 None이다."""
    if isinstance(row, dict):
        plugin, prop = row.get("plugin"), row.get("property")
    else:
        plugin, prop = getattr(row, "plugin", None), getattr(row, "property", None)
    if not isinstance(plugin, str) or not isinstance(prop, str):
        return None
    plugin, prop = plugin.strip(), prop.strip()
    name, _, value = prop.partition("=")
    name, value = name.strip(), (value.strip() if _ else "true")
    parts = plugin.split(":")
    if not plugin or len(parts) > 2 or not all(_COORD_PART_RE.match(p) for p in parts):
        return None
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", name) or not re.fullmatch(r"[A-Za-z0-9_.\-,/]*", value or "x"):
        return None
    return SkipRow(plugin=plugin, name=name, value=value or "true")


def load_skip_table(path: Path) -> list[SkipRow]:
    """기본 건너뛰기 표(``knowledge/rewrite/skip_properties.yml``의 ``plugins``)를 읽는다.
    모양이 틀린 줄은 경고를 남기고 뺀다. 파일이 없거나 깨졌으면 경고를 남기고 빈 목록을 반환한다.
    빈 목록이면 실패한 플러그인을 건너뛰는 재시도는 설정에 있는 플러그인만 할 수 있다."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        log.warning("rewrite: the skip property table %s could not be read (%s)", path, exc)
        return []
    rows: list[SkipRow] = []
    for raw in (data.get("plugins") or []) if isinstance(data, dict) else []:
        r = parse_skip_row(raw)
        if r is None:
            log.warning("rewrite: skip property table row ignored (needs plugin and property): %r", raw)
        elif r not in rows:
            rows.append(r)
    return rows


def merge_skip_rows(table: Sequence[SkipRow], company: Iterable[Any]) -> list[SkipRow]:
    """기본 표와 설정(``openrewrite.skip_properties``)의 줄을 합친다.
    설정에 적은 플러그인은 기본 표의 그 플러그인 줄을 모두 대신한다."""
    own: list[SkipRow] = []
    for raw in company or []:
        r = parse_skip_row(raw)
        if r is None:
            log.warning("rewrite: openrewrite.skip_properties row ignored (needs plugin and property): %r", raw)
        elif r not in own:
            own.append(r)
    kept = [t for t in table if not any(o.matches(t.group_id, t.artifact_id) for o in own)]
    return own + kept


def skip_defines(goal: FailedGoal, rows: Sequence[SkipRow]) -> list[str]:
    """실패한 플러그인을 건너뛰게 하는 ``이름=값`` 목록을 반환한다. 다음 레시피 실행의 ``-D`` 속성이 된다.
    빈 목록이면 표에 없는 플러그인이라 건너뛸 방법이 없다."""
    return list(dict.fromkeys(r.define for r in rows if r.matches(goal.group_id, goal.artifact_id)))


# ------------------------------------------------------------------ Maven 버전
def maven_version(version_text: str) -> tuple[int, int, int] | None:
    """``mvn -v`` 출력에서 Maven 버전을 읽는다. 읽지 못하면 None이다."""
    m = _MAVEN_VERSION_RE.search(version_text or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def supports_repo_tail(version: tuple[int, int, int] | None) -> bool:
    """Maven이 로컬 저장소를 하나 더 읽는 옵션(``maven.repo.local.tail``)을 지원하면 True를 반환한다. 3.9 이상이다.
    False면 임시 저장소를 쓸 수 없다. 버전을 모를 때도 False다."""
    return version is not None and version >= (3, 9, 0)


# ------------------------------------------------------------------ reactor 모듈의 임시 jar, pom
@dataclass
class Stub:
    """임시 저장소에 둘 reactor 모듈 하나를 담는 클래스."""
    group_id: str
    artifact_id: str
    version: str
    pom_path: str                                   # 프로젝트 루트 기준 pom 경로
    packaging: str = "jar"
    files: set[str] = field(default_factory=set)    # 둘 파일의 "<classifier>:<extension>" ("" 분류자 = 본 파일)
    pom_only: bool = False                          # 부모 pom이라 pom만 둔다
    parent_key: str = ""                            # reactor 안 부모의 groupId:artifactId. 밖의 부모면 빈 문자열
    held: set[str] = field(default_factory=set)     # 로컬 저장소에 이미 있는 파일("pom" 또는 "<classifier>:<extension>")

    @property
    def gav(self) -> str:
        """모듈의 좌표를 ``groupId:artifactId:version``으로 반환한다."""
        return f"{self.group_id}:{self.artifact_id}:{self.version}"


# 의존성 type이 정하는 분류자와 확장자. Maven의 기본 artifact handler 표와 같다
_TYPE_FILES = {"test-jar": ("tests", "jar"), "ejb-client": ("client", "jar"), "javadoc": ("javadoc", "jar"),
               "java-source": ("sources", "jar"), "war": ("", "war"), "ear": ("", "ear"), "rar": ("", "rar"),
               "pom": ("", "pom")}


def _safe_coord(g: str | None, a: str | None, v: str | None) -> bool:
    """좌표로 저장소 안의 폴더 경로를 만들어도 되면 True를 반환한다.
    ``${…}``가 남았거나 ``/``나 ``..``가 있는 좌표는 False다. 임시 저장소 밖에 파일을 쓰지 않게 막는다."""
    return bool(g and a and v and all(_COORD_PART_RE.match(x) for x in g.split(".")) and _COORD_PART_RE.match(a)
                and _VERSION_RE.match(v) and ".." not in v)


def plan_stubs(poms: Sequence[Any], *, cap: int = MAX_STUB_MODULES) -> tuple[list[Stub], list[str]]:
    """reactor의 다른 모듈이 의존하는 모듈과 그 모듈들의 reactor 안 부모 pom을 고른다.
    (임시 저장소에 둘 목록, 넣지 못한 이유)를 반환한다. ``poms``는 ``parse_poms``의 PomInfo 목록이다.

    A dependency is a reactor module when its g:a is one of the poms' and its version (resolved by the pom parser)
    is the module's or empty; `type` / `classifier` pick the file (`test-jar` = `-tests.jar`). Coordinates that are
    not plain Maven names (an unresolved `${…}`, a slash) are refused, so no path leaves the private folder."""
    by_ga: dict[str, Any] = {}
    for p in poms:
        if p.group_id and p.artifact_id:
            by_ga.setdefault(f"{p.group_id}:{p.artifact_id}", p)
    by_path = {p.path: p for p in poms}
    stubs: dict[str, Stub] = {}
    notes: list[str] = []

    def stub_for(p: Any, pom_only: bool) -> Stub | None:
        key = f"{p.group_id}:{p.artifact_id}"
        if key in stubs:
            if not pom_only:
                stubs[key].pom_only = False
            return stubs[key]
        if not _safe_coord(p.group_id, p.artifact_id, p.version):
            note = f"{key}:{p.version} (coordinates not resolvable from the poms)"
            if note not in notes:
                notes.append(note)
            return None
        if len(stubs) >= cap:
            note = f"more than {cap} modules: the rest is not placed"
            if note not in notes:
                notes.append(note)
            return None
        parent = by_ga.get(f"{p.parent.group_id}:{p.parent.artifact_id}") if p.parent is not None else None
        stubs[key] = Stub(p.group_id, p.artifact_id, p.version, p.path, p.packaging or "jar", pom_only=pom_only,
                          parent_key=f"{parent.group_id}:{parent.artifact_id}" if parent not in (None, p) else "")
        return stubs[key]

    for p in poms:
        for d in p.dependencies:
            target = by_ga.get(f"{d.group_id}:{d.artifact_id}")
            if target is None or target is p or (d.version and target.version and d.version != target.version):
                continue
            st = stub_for(target, False)
            if st is None:
                continue
            cls, ext = _TYPE_FILES.get((d.type or "jar").strip(), ("", "jar"))
            if d.classifier:
                cls = d.classifier.strip()
            if cls and not _COORD_PART_RE.match(cls):
                continue
            st.files.add(f"{cls}:{ext}")
    # 의존 대상 모듈의 pom을 저장소에서 읽으면 그 부모 pom도 저장소에서 찾는다. reactor 안 부모는 pom만 둔다
    for st in list(stubs.values()):
        p = by_path.get(st.pom_path)
        seen: set[str] = set()
        while p is not None and p.parent is not None and p.path not in seen:
            seen.add(p.path)
            parent = by_ga.get(f"{p.parent.group_id}:{p.parent.artifact_id}")
            if parent is None or parent is p:
                break
            if stub_for(parent, True) is None:
                break
            p = parent
    return list(stubs.values()), notes


# 의존성 해결 실패를 말하는 줄. 이 줄의 좌표가 해결하지 못한 아티팩트다
_RESOLUTION_MARKERS = ("Could not find artifact", "could not be resolved", "Could not resolve dependencies",
                       "Failed to read artifact descriptor", "Could not transfer artifact", "dependency:",
                       "Missing artifact", "was not found in")
_ARTIFACT_RE = re.compile(r"(?<![A-Za-z0-9_.\-])(?P<g>[A-Za-z0-9_][A-Za-z0-9_.\-]*):(?P<a>[A-Za-z0-9_][A-Za-z0-9_.\-]*):"
                          r"(?:jar|pom|war|ear|rar|ejb|ejb-client|test-jar|bundle|maven-plugin|zip)"
                          r"(?::[A-Za-z0-9_.\-]+){1,2}")


def unresolved_artifacts(text: str) -> list[str]:
    """Maven 출력에서 해결하지 못한 아티팩트의 ``groupId:artifactId``를 순서대로, 중복 없이 반환한다.
    ``for project <좌표>``의 프로젝트 자신은 넣지 않는다."""
    out: list[str] = []
    for line in (text or "").splitlines():
        if not any(m in line for m in _RESOLUTION_MARKERS):
            continue
        line = re.sub(r"for project \S+", "", line)
        for m in _ARTIFACT_RE.finditer(line):
            ga = f"{m.group('g')}:{m.group('a')}"
            if ga not in out:
                out.append(ga)
    return out


def missing_from(stubs: Sequence[Stub], local_repo: Path | Sequence[Path]) -> list[Stub]:
    """로컬 저장소가 이미 가진 파일을 ``held``에 적고, 둘 파일이 하나도 없는 모듈은 뺀 목록을 반환한다.
    로컬 저장소에 있는 모듈은 실제 jar가 쓰이도록 임시 저장소에 두지 않는다.

    The check is a file check on `<g path>/<a>/<v>/<a>-<v>[-<classifier>].<ext>` (and `.pom`). A parent whose pom the
    repository holds stays in the list (as held) so its children's poms may still be staged."""
    repos = [Path(local_repo)] if isinstance(local_repo, (str, Path)) else [Path(r) for r in local_repo]
    out: list[Stub] = []
    for st in stubs:
        base = f"{st.artifact_id}-{st.version}"
        held: set[str] = set()
        for r in repos:
            d = r.joinpath(*st.group_id.split("."), st.artifact_id, st.version)
            if (d / f"{base}.pom").is_file():
                held.add("pom")
            for spec in (st.files or {":jar"}):
                cls, ext = spec.split(":", 1)
                if (d / (f"{base}-{cls}.{ext}" if cls else f"{base}.{ext}")).is_file():
                    held.add(spec)
        st.held = held
        wanted = set() if st.pom_only else (st.files or {":jar"}) - held
        if st.pom_only and "pom" in held:
            out.append(st)          # 부모 pom은 저장소에 있다. 자식 pom을 둘 수 있게 목록에 남긴다
            continue
        if not st.pom_only and not wanted:
            continue
        out.append(st)
    return out


def _pack_classes(classes: Path, out: Path) -> int:
    """``target/classes``를 jar로 묶고 담은 파일 수를 반환한다. 링크는 따라가지 않는다.
    파일 수나 크기가 상한을 넘으면 빈 jar를 만들고 -1을 반환한다."""
    entries: list[tuple[Path, str]] = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(classes, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not (Path(dirpath) / d).is_symlink())
        for name in sorted(filenames):
            f = Path(dirpath) / name
            if f.is_symlink() or not f.is_file():
                continue
            total += f.stat().st_size
            entries.append((f, f.relative_to(classes).as_posix()))
            if len(entries) > MAX_CLASSES_FILES or total > MAX_CLASSES_BYTES:
                _empty_jar(out)
                return -1
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nCreated-By: sbmig\n")
        for f, arc in entries:
            if arc != "META-INF/MANIFEST.MF":
                zf.write(f, arc)
    return len(entries)


def _empty_jar(out: Path) -> None:
    """매니페스트만 든 jar를 만든다. 담을 클래스가 없어도 Maven이 의존성을 찾은 것으로 보게 한다."""
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nCreated-By: sbmig\n")


def pom_as_written_ok(pom: Path) -> bool:
    """모듈의 pom을 그대로 저장소에 두어도 Maven이 읽을 수 있는지 반환한다.
    자기 버전이나 부모 버전에 ``${…}``가 있으면(``${revision}``) 저장소에서 읽을 때 풀리지 않아 False다.

    Measured with Maven 3.9.10: such a pom read from a repository fails with `Could not find artifact
    <parent>:pom:${revision}`, while a module with no pom at all only gets `The POM for … is missing` (a warning)."""
    try:
        from sbmig.analyze.pom_parser import pom_encoding, xml_without_declaration
        data = pom.read_bytes()
        el = ET.fromstring(xml_without_declaration(data.decode(pom_encoding(data), errors="replace")))
    except (OSError, ValueError, LookupError, ET.ParseError):
        return False
    for c in el:
        name = c.tag.rsplit("}", 1)[-1] if isinstance(c.tag, str) else ""
        if name == "version" and "${" in (c.text or ""):
            return False
        if name == "parent":
            for pc in c:
                if isinstance(pc.tag, str) and pc.tag.rsplit("}", 1)[-1] == "version" and "${" in (pc.text or ""):
                    return False
    return True


def place_stubs(stubs: Sequence[Stub], root: Path, repo: Path) -> list[str]:
    """임시 저장소 ``repo``에 모듈의 jar와 pom을 둔다. 둔 모듈의 ``g:a:v``와 둔 파일을 목록으로 반환한다.
    본 jar는 모듈의 ``target/classes``로, ``tests`` jar는 ``target/test-classes``로 만들고, 없으면 빈 jar다.
    pom은 그대로 읽을 수 있고 reactor 안 부모의 pom도 둘 수 있을 때만 둔다. 프로젝트 폴더는 바꾸지 않는다.

    Measured with Maven 3.9.10: a module pom in the repository whose reactor parent pom is not there fails the whole
    resolution (`Failed to read artifact descriptor`), a missing pom is only a warning. A module inside the reactor
    takes its pom from the reactor anyway; the placed pom matters for a `-pl` selection without `-am`."""
    root = Path(root).resolve()
    repo = Path(repo).resolve()
    by_key = {f"{s.group_id}:{s.artifact_id}": s for s in stubs}
    pom_ok: dict[str, bool] = {}

    def can_place_pom(st: Stub, depth: int = 0) -> bool:
        key = f"{st.group_id}:{st.artifact_id}"
        if key not in pom_ok:
            pom_ok[key] = False             # 순환하면 두지 않는다
            pom = (root / st.pom_path).resolve()
            if "pom" in st.held:
                pom_ok[key] = True          # 로컬 저장소에 이미 있다
                return True
            ok = root in pom.parents and pom.is_file() and not pom.is_symlink() and pom_as_written_ok(pom)
            if ok and st.parent_key:
                parent = by_key.get(st.parent_key)
                ok = parent is not None and depth < 50 and can_place_pom(parent, depth + 1)
            pom_ok[key] = ok
        return pom_ok[key]

    placed: list[str] = []
    for st in stubs:
        pom = (root / st.pom_path).resolve()
        if root not in pom.parents:
            continue
        with_pom = can_place_pom(st) and "pom" not in st.held
        if st.pom_only and not with_pom:
            continue
        d = repo.joinpath(*st.group_id.split("."), st.artifact_id, st.version).resolve()
        if repo not in d.parents:
            continue
        d.mkdir(parents=True, exist_ok=True)
        base = f"{st.artifact_id}-{st.version}"
        what: list[str] = []
        if with_pom:
            shutil.copyfile(pom, d / f"{base}.pom")
            what.append("pom")
        if not st.pom_only:
            for spec in sorted((st.files or {":jar"}) - st.held):
                cls, ext = spec.split(":", 1)
                if ext == "pom":
                    continue
                out = d / (f"{base}-{cls}.{ext}" if cls else f"{base}.{ext}")
                src = {"": "classes", "tests": "test-classes"}.get(cls) if ext == "jar" else None
                classes = pom.parent / "target" / src if src else None
                usable = (classes is not None and classes.is_dir() and not classes.is_symlink()
                          and root in classes.resolve().parents)
                n = _pack_classes(classes, out) if usable else 0
                if not usable:
                    _empty_jar(out)
                what.append(out.name + (f" ({n} files from target/{src})" if n > 0 else " (empty)"))
        placed.append(f"{st.gav} [{', '.join(what)}]")
    return placed
