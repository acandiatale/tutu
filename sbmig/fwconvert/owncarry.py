"""원본 프로젝트가 직접 만든 자바 클래스와 pom의 라이브러리를 결과 프로젝트로 옮길 내용을 만드는 모듈.
옛 프레임워크에 얽힌 클래스와 옮길 수 없는 라이브러리는 이유와 함께 행으로 남긴다.

Contract: docs/INTERFACES.md "v2.1z-do", docs/FW-CONVERT.md section 3.8. Pure: reads the as-is tree (and jar files,
through the caller's reader), returns texts, never writes and never calls Maven.

Framework types (``framework_types``): the framework's artifacts are the as-is dependencies (``<dependencies>`` and
``<dependencyManagement>`` of every pom of the tree) that the caller's matcher (``FrameworkConfig.matches``) accepts,
that lie under the official group id (``upgrade.group_id``), whose name is a family name, or that are an old build of
the framework (``sbmig.fwconvert.family``); an artifact a pom of the tree builds is never one. For each, the jar is
read from the tree (a bundled ``*.jar`` by file name or by its ``pom.properties``), else the Maven local repository as
a file, else the caller's ``jar_bytes`` (``RepositoryLookup.jar_bytes``: the repository set, 20 MB cap). The packages
of the ``.class`` entries are the framework's packages (``ENTRY_CAP`` entries per jar, ``JAR_MAX_BYTES`` per file);
``framework_packages`` prefixes are added. An artifact found nowhere whose pom declares a ``<classifier>`` gets the
path of ``<a>-<v>-<classifier>.jar`` of the local repository in ``classifier_jars`` (the port's ``javap`` input only,
never package evidence). Only when no jar was read and nothing is configured the display name decides
(``FrameworkTypes.by_name``), with ONE skipped line; with no name either nothing is set aside and the line says so.

Own classes (``carry_classes``): candidates = ``.java`` files under a main source root of a pom of the tree
(``<build><sourceDirectory>`` or ``src/main/java``, then the ``compileSourceRoots`` of a ``maven-compiler-plugin``
configuration or execution and the ``<sources>`` of ``build-helper-maven-plugin:add-source``, resolved with the
properties of the pom and its parents in the tree, ``${basedir}`` = the pom's folder; ``inventory.SKIP_DIRS`` and links
never entered), then the files of the inferred folders (``source_plan``, docs/INTERFACES.md "v2.1z-dq" part 3: a
``.java`` file outside those roots and the test roots lies in the folder its package line names; a file whose path
does not end with its package's folders is an ``unreadable`` row; each folder is one ``skipped`` line). Package and
types come from the code with comments, strings, text blocks and char literals removed (one pass, linear). Left, in
this order: ``unreadable`` (cannot be read, larger than ``inventory.MAX_JAVA_BYTES``, no package declaration, no
type), ``converted`` (an activity class the conversion handles itself: in ``left``, never a row), ``duplicate`` (a
second file of the same fully qualified type, or of the same target path ignoring case: first by path wins),
``collision`` (target path taken by a generated file, case ignored), ``uses-framework`` (an import of any form or a
fully qualified name in the code that ``FrameworkTypes.owns`` and that is not own), then the closure
``refers-to-left`` over own references (imports of own types, fully qualified own names, simple names of own
classes of the same package or of an on-demand imported own package found as tokens). Everything else is carried
into ``<boot>/src/main/java/<package path>/<file name>`` with its text unchanged (a non-UTF-8 file is written as
UTF-8, a UTF-8 BOM is dropped; both counted in ``reencoded``).

Libraries (``carry_libraries``): ``<dependencies>`` of every pom of the tree (not management, not profiles), in pom
path order, first declaration of a g:a wins. Silently not carried: a module of the tree, a g:a a generated pom
declares. Rows: ``framework`` (``ref`` names an old build as one), ``container`` (``container_artifacts`` of
``knowledge/fwconvert/carry.yml``), ``test``, ``system``, ``unreadable`` (a pom that cannot be parsed; ``name`` = the
pom). Version: the literal; a ``${…}`` resolved through the properties of the pom and its parent chain inside the tree;
no version: the managed version of that chain; else none. A group of ``unversioned_groups`` never gets a version.

Jars (``carry_jars``): every ``*.jar`` of the upload that no pom declares (the caller's list from the analysis' rule,
else ``bundled_candidates``) is copied byte for byte to ``<boot>/lib/<name>`` as ``CarriedBytes`` and declared
nowhere; framework jars, container API jars and a second jar of the same name are rows.

Withheld classes (``carry_classes(..., withheld=…)``, docs/INTERFACES.md "v2.1z-dp"): a carriable class named there
is left with the given class why (``port-failed`` when the why is not a class why) after the ``uses-framework`` rows
and BEFORE the ``refers-to-left`` closure, so the closure and the context carry follow by the ordinary rules. An
empty or missing mapping changes nothing."""
from __future__ import annotations

import io
import os
import posixpath
import re
import stat
import zipfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from sbmig.fwconvert.carry import (
    KIND_CLASS,
    KIND_LIBRARY,
    WHY,
    FrameworkTypes,
    LeftRow,
    LibraryDep,
    OwnCarry,
)
from sbmig.fwconvert.family import FamilyMatch, family_of, find_old_builds
from sbmig.fwconvert.inventory import MAX_JAVA_BYTES, SKIP_DIRS, tree_walk
from sbmig.fwconvert.model import GeneratedFile, JarReads
from sbmig.fwconvert.naming import backup_like

CARRY_FILE = "knowledge/fwconvert/carry.yml"
POM_MAX_BYTES = 2 * 1024 * 1024         # 이보다 큰 pom은 읽지 않는다
POM_CAP = 2000                          # 읽는 pom 수의 상한
JAR_MAX_BYTES = 64 * 1024 * 1024        # 읽는 jar 파일 크기의 상한
JAR_CAP = 500                           # 프로젝트 안에서 살펴보는 jar 수의 상한
ENTRY_CAP = 50_000                      # jar 하나에서 보는 항목 수의 상한
JAVA_CAP = 50_000                       # 후보 자바 파일 수의 상한
CLASSIFIERS_MAX = 8                     # jar를 받을 때 아티팩트 하나에서 살펴보는 선언된 분류자 수의 상한

# 스프링 스테레오타입 어노테이션과 그 패키지
STEREOTYPES = {
    "Component": "org.springframework.stereotype",
    "Service": "org.springframework.stereotype",
    "Repository": "org.springframework.stereotype",
    "Controller": "org.springframework.stereotype",
    "Configuration": "org.springframework.context.annotation",
    "RestController": "org.springframework.web.bind.annotation",
    "ControllerAdvice": "org.springframework.web.bind.annotation",
    "RestControllerAdvice": "org.springframework.web.bind.annotation",
}

_CODE_START = re.compile(r'/\*|//|"""|"|\'')
_STR = re.compile(r'"(?:\\.|[^"\\\n])*"?')
_CHR = re.compile(r"'(?:\\.|[^'\\\n])*'?")
_PACKAGE = re.compile(r"^[ \t]*package\s+([A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*)\s*;", re.MULTILINE)
_IMPORT = re.compile(r"^[ \t]*import\s+(static\s+)?([A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*(?:\s*\.\s*\*)?)\s*;",
                     re.MULTILINE)
_DECL = re.compile(r"[{}]|(?<![\w$.@])(?:(@\s*interface)|class|interface|enum|record)\s+([A-Za-z_$][\w$]*)")
_DOTTED = re.compile(r"(?<![\w$.])[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+")
_TOKEN = re.compile(r"[A-Za-z_$][\w$]*")
_ANNOT = re.compile(r"@\s*((?:[a-z_$][\w$]*\.)*)([A-Z][\w$]*)\b")
_JAVA_NAME = re.compile(r"^[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*$")
_PROP = re.compile(r"\$\{([^}]+)\}")


# ---- 지식 목록 -------------------------------------------------------------------------


def load_carry_rules(path: str | Path | None = None) -> dict[str, Any]:
    """원본의 라이브러리를 옮길 때 쓰는 목록(``knowledge/fwconvert/carry.yml``)을 읽는다.
    버전을 빼고 옮길 groupId와, 서블릿 컨테이너가 제공해서 옮기지 않을 아티팩트가 들어 있다.
    파일을 읽지 못하면 두 목록이 모두 비어 있다. 이 목록으로 빼는 것이 없어진다."""
    if path is None:
        from sbmig.core.config import PACKAGE_ROOT
        path = PACKAGE_ROOT / CARRY_FILE
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {"unversioned_groups": [str(g).strip() for g in data.get("unversioned_groups") or [] if str(g).strip()],
            "container_artifacts": [str(g).strip() for g in data.get("container_artifacts") or [] if str(g).strip()]}


# ---- 원본 pom 읽기 -----------------------------------------------------------------------


@dataclass
class PomDep:
    """원본 pom에 선언된 의존성 하나. 속성은 풀지 않은 그대로다."""
    group_id: str
    artifact_id: str
    version: str = ""
    scope: str = ""
    classifier: str = ""
    type: str = ""
    optional: bool = False
    exclusions: tuple[str, ...] = ()
    system_path: str = ""


@dataclass
class AsisPom:
    """원본 트리의 pom 하나를 읽은 결과."""
    path: str                                   # 원본 루트 기준
    group_id: str = ""
    artifact_id: str = ""
    version: str = ""
    parent: tuple[str, str, str] = ("", "", "")     # 부모의 groupId, artifactId, version
    parent_path: str | None = None           # 부모의 relativePath. 요소가 없으면 None
    properties: dict[str, str] = field(default_factory=dict)
    deps: list[PomDep] = field(default_factory=list)
    managed: list[PomDep] = field(default_factory=list)
    source_dir: str = ""                        # <build><sourceDirectory> 값. 없으면 빈 문자열
    error: str = ""                             # 읽지 못한 이유. 읽었으면 빈 문자열
    # 컴파일 플러그인의 compileSourceRoots와 build-helper add-source 폴더. 속성은 풀지 않은 그대로다
    compile_roots: list[str] = field(default_factory=list)
    # compileSourceRoots를 하위 요소 없이 글로 적은 값. 폴더 여러 개를 쉼표나 줄바꿈으로 잇는다
    compile_texts: list[str] = field(default_factory=list)
    test_dir: str = ""                          # <build><testSourceDirectory> 값. 없으면 빈 문자열
    packaging: str = ""                         # <packaging> 값. 없으면 빈 문자열

    @property
    def dir(self) -> str:
        """pom이 있는 폴더를 원본 루트 기준으로 반환한다. 루트의 pom이면 빈 문자열이다."""
        d = PurePosixPath(self.path).parent.as_posix()
        return "" if d == "." else d

    @property
    def eff_group(self) -> str:
        """자기 groupId, 없으면 부모의 groupId를 반환한다."""
        return self.group_id or self.parent[0]

    @property
    def eff_version(self) -> str:
        """자기 version, 없으면 부모의 version을 반환한다."""
        return self.version or self.parent[2]


def _walk(root: Path) -> Iterable[tuple[str, Path]]:
    """원본 폴더의 파일을 (상대 경로, 경로)로 정해진 순서대로 낸다. ``SKIP_DIRS``의 폴더와 링크된 폴더에는 들어가지 않는다."""
    for cur, dirs, files in tree_walk(root):
        base = Path(cur)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (base / d).is_symlink())
        for f in sorted(files):
            p = base / f
            yield p.relative_to(root).as_posix(), p


def _regular(path: Path) -> bool:
    """링크가 아닌 일반 파일이면 True를 반환한다. 파일 정보를 읽지 못하면 False다."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except (OSError, ValueError):
        return False


def _read_capped(path: Path, limit: int) -> tuple[bytes | None, str]:
    """파일을 ``limit``까지 읽는다. (바이트, 오류)를 반환한다. 더 크거나 읽지 못하면 바이트는 None이다."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError as e:
        return None, f"cannot read ({e.strerror or e})"
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None, "not a regular file"
        with os.fdopen(fd, "rb", closefd=True) as fh:
            fd = -1
            data = fh.read(limit + 1)
    except OSError as e:
        return None, f"cannot read ({e.strerror or e})"
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > limit:
        return None, f"larger than {limit} bytes"
    return data, ""


def _xml_root(data: bytes) -> Any:
    """pom을 파싱해 루트 요소를 반환한다. 믿을 수 없는 입력이므로 엔티티와 외부 DTD는 읽지 않는다. 깨진 XML이면 예외를 던진다."""
    from lxml import etree
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    return etree.fromstring(data, parser)


def _local(el: Any) -> str:
    """네임스페이스를 뺀 요소 이름을 반환한다. 주석처럼 요소가 아닌 노드면 빈 문자열이다."""
    tag = getattr(el, "tag", None)
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(el: Any, name: str) -> Any:
    """이름이 같은 첫 자식 요소를 반환한다. 없거나 ``el``이 None이면 None이라서 이어서 호출해도 된다."""
    if el is None:
        return None
    for c in el:
        if _local(c) == name:
            return c
    return None


def _children(el: Any, name: str) -> list[Any]:
    """이름이 같은 자식 요소를 모두 반환한다. ``el``이 None이면 빈 목록이다."""
    return [c for c in el if _local(c) == name] if el is not None else []


def _text(el: Any, name: str) -> str:
    """자식 요소의 텍스트를 반환한다. 요소가 없거나 비어 있으면 빈 문자열이다."""
    c = _child(el, name)
    return (c.text or "").strip() if c is not None and isinstance(c.text, str) else ""


def _dep(el: Any) -> PomDep | None:
    """``<dependency>`` 요소 하나를 레코드로 읽는다. ``${…}`` 속성은 풀지 않고 쓰여 있는 그대로 둔다.
    artifactId가 없는 요소는 None이고, 의존성 목록에 넣지 않는다."""
    a = _text(el, "artifactId")
    if not a:
        return None
    ex = []
    for e in _children(_child(el, "exclusions"), "exclusion"):
        eg, ea = _text(e, "groupId"), _text(e, "artifactId")
        if ea:
            ex.append(f"{eg}:{ea}")
    return PomDep(group_id=_text(el, "groupId"), artifact_id=a, version=_text(el, "version"),
                  scope=_text(el, "scope"), classifier=_text(el, "classifier"), type=_text(el, "type"),
                  optional=_text(el, "optional").lower() == "true", exclusions=tuple(ex),
                  system_path=_text(el, "systemPath"))


COMPILE_ROOTS_CAP = 50                  # pom 하나에서 읽는 추가 소스 폴더 수의 상한
_COMPILER = "maven-compiler-plugin"
_HELPER = "build-helper-maven-plugin"


def _goals(ex: Any) -> list[str]:
    """플러그인 ``<execution>``이 실행하는 goal 이름을 반환한다. 소스 폴더를 더하는 실행인지 볼 때 쓴다."""
    return [(g.text or "").strip() for g in _children(_child(ex, "goals"), "goal") if isinstance(g.text, str)]


def _compile_roots(build: Any) -> tuple[list[str], list[str]]:
    """빌드의 컴파일 플러그인 compileSourceRoots와 build-helper add-source 폴더를 적힌 순서로 반환한다.
    두 번째 값은 하위 요소 없이 글로 적은 목록이다. 단계가 none인 실행과 테스트 컴파일 실행은 보지 않는다."""
    out: list[str] = []
    texts: list[str] = []

    def add(parent: Any, name: str) -> None:
        holder = _child(parent, name)
        if holder is not None and not any(_local(c) for c in holder):
            # 요소 안의 주석 뒤에 글이 이어질 수 있어 주석을 뺀 글 전체를 읽는다
            text = "".join([holder.text or ""] + [c.tail or "" for c in holder]).strip()
            if text and text not in texts and len(texts) < COMPILE_ROOTS_CAP:
                texts.append(text)
        for c in (list(holder) if holder is not None else []):
            # 주석 같은 요소가 아닌 마디는 건너뛴다
            if not _local(c):
                continue
            v = (c.text or "").strip() if isinstance(c.text, str) else ""
            if v and v not in out and len(out) < COMPILE_ROOTS_CAP:
                out.append(v)
    for pl in _children(_child(build, "plugins"), "plugin"):
        aid = _text(pl, "artifactId")
        if aid == _COMPILER:
            add(_child(pl, "configuration"), "compileSourceRoots")
            for ex in _children(_child(pl, "executions"), "execution"):
                goals = _goals(ex)
                if _text(ex, "phase") == "none" or _text(ex, "id") == "default-testCompile" or "testCompile" in goals:
                    continue
                add(_child(ex, "configuration"), "compileSourceRoots")
        elif aid == _HELPER:
            for ex in _children(_child(pl, "executions"), "execution"):
                if "add-source" in _goals(ex) and _text(ex, "phase") != "none":
                    add(_child(ex, "configuration"), "sources")
    return out, texts


def parse_pom(data: bytes, rel: str) -> AsisPom:
    """pom 바이트를 읽어 ``AsisPom``을 반환한다. 엔터티를 풀지 않는다. 읽지 못하면 ``error``에 이유가 있다."""
    pom = AsisPom(path=rel)
    try:
        root = _xml_root(data)
    except Exception as e:  # noqa: BLE001 - 깨진 XML은 오류로 남긴다
        pom.error = f"not well-formed XML ({type(e).__name__})"
        return pom
    if _local(root) != "project":
        pom.error = "the root element is not <project>"
        return pom
    pom.group_id, pom.artifact_id, pom.version = _text(root, "groupId"), _text(root, "artifactId"), _text(root, "version")
    pom.packaging = _text(root, "packaging")
    parent = _child(root, "parent")
    if parent is not None:
        pom.parent = (_text(parent, "groupId"), _text(parent, "artifactId"), _text(parent, "version"))
        rp = _child(parent, "relativePath")
        pom.parent_path = None if rp is None else (rp.text or "").strip()
    props = _child(root, "properties")
    for c in (list(props) if props is not None else []):
        name = _local(c)
        if name:
            pom.properties[name] = (c.text or "").strip() if isinstance(c.text, str) else ""
    pom.deps = [d for d in (_dep(e) for e in _children(_child(root, "dependencies"), "dependency")) if d]
    mgmt = _child(_child(root, "dependencyManagement"), "dependencies")
    pom.managed = [d for d in (_dep(e) for e in _children(mgmt, "dependency")) if d]
    build = _child(root, "build")
    pom.source_dir = _text(build, "sourceDirectory")
    pom.test_dir = _text(build, "testSourceDirectory")
    pom.compile_roots, pom.compile_texts = _compile_roots(build)
    if not pom.artifact_id:
        pom.error = "no artifactId"
    return pom


def read_poms(src_root: Path) -> list[AsisPom]:
    """원본 트리의 pom.xml을 모두 읽어 경로 순서로 반환한다. 루트 pom이 맨 앞이다.
    건너뛰는 폴더와 링크에는 들어가지 않는다. 너무 큰 pom은 ``error``가 있는 항목으로 남긴다."""
    root = Path(src_root)
    out: list[AsisPom] = []
    if not root.is_dir():
        return out
    for rel, path in _walk(root):
        if PurePosixPath(rel).name != "pom.xml" or not _regular(path):
            continue
        if len(out) >= POM_CAP:
            break
        data, err = _read_capped(path, POM_MAX_BYTES)
        out.append(AsisPom(path=rel, error=err) if data is None else parse_pom(data, rel))
    out.sort(key=lambda p: (p.path.count("/"), p.path))
    return out


class PomTree:
    """원본 트리의 pom들 사이의 부모 관계와 속성 풀이를 맡는 클래스."""

    def __init__(self, poms: list[AsisPom]) -> None:
        """읽은 pom을 경로와 ``g:a``로 찾을 수 있게 정리한다. 읽지 못한 pom은 ``broken``에 따로 둔다."""
        self.poms = [p for p in poms if not p.error]
        self.broken = [p for p in poms if p.error]
        self.by_path = {p.path: p for p in self.poms}
        self.by_ga: dict[str, AsisPom] = {}
        for p in self.poms:
            self.by_ga.setdefault(f"{p.eff_group}:{p.artifact_id}", p)

    def modules(self) -> set[str]:
        """프로젝트의 모듈이 직접 만드는 아티팩트의 ``g:a`` 집합을 반환한다. 이 아티팩트는 외부 라이브러리로 다루지 않는다."""
        return set(self.by_ga)

    def parent_of(self, pom: AsisPom) -> AsisPom | None:
        """트리 안에 있는 부모 pom을 반환한다. relativePath를 먼저 보고, 없으면 좌표로 찾는다."""
        g, a, _v = pom.parent
        if not a:
            return None
        if pom.parent_path != "":
            rel = pom.parent_path if pom.parent_path is not None else "../pom.xml"
            target = PurePosixPath(pom.dir or ".") / rel
            if not target.name.endswith(".xml"):
                target = target / "pom.xml"
            parts: list[str] = []
            for seg in target.parts:
                if seg == "..":
                    if not parts:
                        parts = ["\x00"]
                        break
                    parts.pop()
                elif seg not in (".", ""):
                    parts.append(seg)
            cand = self.by_path.get("/".join(parts))
            if cand is not None and cand.artifact_id == a and (not g or cand.eff_group == g):
                return cand
        cand = self.by_ga.get(f"{g}:{a}")
        return cand if cand is not None and cand is not pom else None

    def chain(self, pom: AsisPom) -> list[AsisPom]:
        """pom과 트리 안의 부모들을 가까운 순서로 반환한다. 순환은 끊는다."""
        out, seen = [], set()
        cur: AsisPom | None = pom
        while cur is not None and cur.path not in seen and len(out) < 20:
            seen.add(cur.path)
            out.append(cur)
            cur = self.parent_of(cur)
        return out

    def properties(self, pom: AsisPom) -> dict[str, str]:
        """pom에서 쓸 수 있는 속성을 반환한다. 가까운 pom의 값이 이긴다. project.* 값도 넣는다."""
        props: dict[str, str] = {}
        for p in reversed(self.chain(pom)):
            props.update(p.properties)
        for key, value in (("project.groupId", pom.eff_group), ("project.artifactId", pom.artifact_id),
                           ("project.version", pom.eff_version), ("pom.version", pom.eff_version),
                           ("project.parent.version", pom.parent[2]), ("project.parent.groupId", pom.parent[0])):
            if value:
                props[key] = value
        return props

    def resolve(self, pom: AsisPom, value: str) -> str:
        """pom에 쓰인 값의 ``${…}``를 그 pom과 부모 pom의 속성으로 풀어서 반환한다.
        다 풀지 못하면 빈 문자열이다. 좌표나 버전을 모른다는 뜻이고, ``${…}``가 든 값이 결과로 나가지 않게 한다."""
        text = value or ""
        if "${" not in text:
            return text
        props = self.properties(pom)
        for _ in range(10):
            new = _PROP.sub(lambda m: props.get(m.group(1).strip(), m.group(0)), text)
            if new == text:
                break
            text = new
        return "" if "${" in text else text

    def managed_version(self, pom: AsisPom, ga: str) -> str:
        """의존성에 버전이 없을 때, pom과 그 부모 pom들의 dependencyManagement가 정한 버전을 찾는다.
        빈 문자열이면 프로젝트 안의 pom만으로는 버전을 알 수 없다. 의존성은 버전 없이 옮긴다."""
        for p in self.chain(pom):
            for d in p.managed:
                key = f"{self.resolve(p, d.group_id)}:{self.resolve(p, d.artifact_id)}"
                if key == ga and d.version:
                    return self.resolve(p, d.version)
        return ""


# ---- 프레임워크 타입 ----------------------------------------------------------------------


def _jar_packages(data: bytes) -> tuple[set[str], str]:
    """jar 바이트에서 class 항목의 패키지를 모아 반환한다. (패키지, 메모)이고 zip이 아니면 메모에 이유가 있다."""
    pkgs: set[str] = set()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for n, info in enumerate(zf.infolist()):
                if n >= ENTRY_CAP:
                    return pkgs, f"more than {ENTRY_CAP} entries, the rest not read"
                name = info.filename
                if not name.endswith(".class") or "/" not in name:
                    continue
                if name.startswith("META-INF/versions/"):
                    name = name.split("/", 3)[3] if name.count("/") >= 3 else ""
                if name.startswith("META-INF/") or "/" not in name:
                    continue
                pkg = name.rsplit("/", 1)[0].replace("/", ".")
                if _JAVA_NAME.match(pkg):
                    pkgs.add(pkg)
    except (zipfile.BadZipFile, OSError, ValueError, EOFError, RuntimeError, NotImplementedError) as e:
        return set(), f"not a readable jar ({type(e).__name__})"
    return pkgs, ""


def _pom_properties(data: bytes) -> set[str]:
    """jar 안의 ``pom.properties``에서 ``g:a``를 모아 반환한다. 파일 이름만으로 알 수 없는 jar의 정체를 확인하는 데 쓴다.
    Maven으로 만들지 않은 jar나 깨진 jar는 빈 집합이다. 그때는 파일 이름으로 판단한다."""
    out: set[str] = set()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for n, info in enumerate(zf.infolist()):
                if n >= ENTRY_CAP:
                    break
                if info.filename.startswith("META-INF/maven/") and info.filename.endswith("/pom.properties") \
                        and info.file_size <= 64 * 1024:
                    vals: dict[str, str] = {}
                    for line in zf.read(info).decode("latin-1").splitlines():
                        k, sep, v = line.partition("=")
                        if sep:
                            vals[k.strip()] = v.strip()
                    if vals.get("groupId") and vals.get("artifactId"):
                        out.add(f"{vals['groupId']}:{vals['artifactId']}")
    except Exception:  # noqa: BLE001 - 깨진 jar는 좌표가 없는 것으로 본다
        return set()
    return out


def _declared(tree: PomTree, managed: bool = True) -> list[tuple[str, str, str]]:
    """원본 pom들이 선언한 의존성을 ``(groupId, artifactId, 버전)``으로 반환한다.
    ``managed``가 False면 버전 관리 항목과 테스트 의존성과 jar가 아닌 것을 뺀다."""
    out: list[tuple[str, str, str]] = []
    for pom in tree.poms:
        for d in pom.deps + (pom.managed if managed else []):
            g, a = tree.resolve(pom, d.group_id), tree.resolve(pom, d.artifact_id)
            if not a or (not managed and (tree.resolve(pom, d.scope) == "test"
                                          or tree.resolve(pom, d.type) not in ("", "jar"))):
                continue
            out.append((g, a, tree.resolve(pom, d.version) or tree.managed_version(pom, f"{g}:{a}")))
    return out


def tree_family(tree: PomTree, match: Callable[[str, str], bool] | None, *, official: str = "",
                prefixes: Iterable[str] = ()) -> FamilyMatch | None:
    """원본 pom들이 선언한 core를 기준으로 프레임워크 판단 함수를 만든다. 설정한 판단 함수가 없으면 None이다."""
    return family_of(match, [(g, a) for g, a, _v in _declared(tree)], own=tree.modules(), official=official,
                     prefixes=prefixes)


def framework_artifacts(tree: PomTree, match: Callable[[str, str], bool] | None) -> list[tuple[str, str, str]]:
    """원본 의존성 가운데 프레임워크 아티팩트를 ``(groupId, artifactId, 버전)``으로 반환한다.
    무엇이 프레임워크인지는 ``FamilyMatch``가 정한다. 트리가 직접 만드는 아티팩트는 넣지 않는다."""
    fam = tree_family(tree, match)
    if fam is None:
        return []
    own = tree.modules()
    seen: dict[str, str] = {}
    for g, a, v in _declared(tree):
        key = f"{g}:{a}"
        if key in own or not fam(g, a):
            continue
        if key not in seen or (not seen[key] and v):
            seen[key] = v
    return [(k.split(":", 1)[0], k.split(":", 1)[1], v) for k, v in sorted(seen.items())]


_CLASSIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def declared_classifiers(tree: PomTree) -> dict[str, set[str]]:
    """트리의 pom이 의존성마다 선언한 분류자를 ``groupId:artifactId``별로 모아 반환한다.
    풀리지 않는 값과 이름 규칙에 맞지 않는 값은 넣지 않는다.

    Dependency and dependencyManagement entries of every pom, resolved with ``tree.resolve`` like
    ``framework_artifacts``; a name must match ``_CLASSIFIER`` and hold no ``..`` (a pom is untrusted input)."""
    out: dict[str, set[str]] = {}
    for pom in tree.poms:
        for d in pom.deps + pom.managed:
            c = tree.resolve(pom, (getattr(d, "classifier", None) or "").strip()).strip()
            if not c or ".." in c or not _CLASSIFIER.fullmatch(c):
                continue
            g, a = tree.resolve(pom, d.group_id), tree.resolve(pom, d.artifact_id)
            if a:
                out.setdefault(f"{g}:{a}", set()).add(c)
    return out


def _repo_coords(g: str, a: str, v: str) -> bool:
    """좌표로 만든 로컬 저장소 경로가 그 버전 폴더 안에 머물면 True를 반환한다.
    pom은 믿을 수 없는 입력이라 빈 조각과 경로 구분자와 상위 폴더 표기를 막는다.

    ``g``: non-empty, every ``.``-separated segment non-empty without ``/`` or ``\\`` (a leading, trailing or double
    dot would make an absolute path or ``//``); ``a`` and ``v``: non-empty, not ``.``, without ``/``, ``\\`` or
    ``..``; none of the three holds ``:`` (a Windows drive) or a control character (a NUL makes ``os.lstat`` raise)."""
    if any(":" in x or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in x) for x in (g, a, v)):
        return False
    if not g or any(not seg or "/" in seg or "\\" in seg for seg in g.split(".")):
        return False
    return all(part and part != "." and "/" not in part and "\\" not in part and ".." not in part for part in (a, v))


def _classifier_jars(local_repo: Path, g: str, a: str, v: str, classifiers: Iterable[str]) -> list[Path]:
    """로컬 저장소의 버전 폴더에서 선언된 분류자가 붙은 jar 파일을 분류자 이름 순서로 반환한다.
    링크가 아닌 보통 파일이고 크기가 상한 이하인 것만 넣는다. 파일 내용은 읽지 않는다."""
    if not _repo_coords(g, a, v):
        return []
    out: list[Path] = []
    for c in sorted(set(classifiers)):
        if ".." in c or not _CLASSIFIER.fullmatch(c):
            continue
        f = local_repo / g.replace(".", "/") / a / v / f"{a}-{v}-{c}.jar"
        try:
            st = os.lstat(f)
        except (OSError, ValueError):
            continue
        if stat.S_ISREG(st.st_mode) and st.st_size <= JAR_MAX_BYTES:
            out.append(f)
    return out


TRANSITIVE_CAP = 50                     # 로컬 저장소 pom을 따라가며 찾는 프레임워크 아티팩트 수의 상한
TRANSITIVE_DEPTH = 5                    # 따라가는 깊이의 상한


LOCAL_VERSIONS_CAP = 20                 # 버전을 모르는 아티팩트에서 읽는 로컬 저장소 버전 폴더 수의 상한
_VERSION_PART = re.compile(r"\d+|[^\d.\-]+")


def _version_key(v: str) -> tuple:
    """버전을 새 순서로 정렬할 때 쓸 키를 만든다. ``1.10``이 ``1.9``보다 새 버전이 되게 한다."""
    # 숫자 조각은 숫자로, 나머지는 글자로 비교한다. 같은 자리에 숫자와 글자가 오면 숫자가 앞이다
    return tuple((0, int(x), "") if x.isdigit() else (1, 0, x) for x in _VERSION_PART.findall(v or ""))


def _repo_pom(local_repo: Path, g: str, a: str, v: str, notes: list[str]) -> AsisPom | None:
    """로컬 저장소에서 아티팩트의 pom을 읽는다. 없으면 None, 읽지 못하면 메모를 남기고 None을 반환한다."""
    f = Path(local_repo) / g.replace(".", "/") / a / v / f"{a}-{v}.pom"
    if not _regular(f):
        return None
    data, err = _read_capped(f, POM_MAX_BYTES)
    pom = parse_pom(data, f.name) if data is not None else AsisPom(path=f.name, error=err)
    if pom.error:
        notes.append(f"{g}:{a}:{v}: its pom in the local repository is not readable ({pom.error})")
        return None
    return pom


def _repo_chain(local_repo: Path, pom: AsisPom, notes: list[str]) -> list[AsisPom]:
    """pom과 로컬 저장소에 있는 그 부모들을 가까운 순서로 반환한다. 순환과 읽지 못한 부모는 메모에 남긴다."""
    chain = [pom]
    seen = {f"{pom.eff_group}:{pom.artifact_id}:{pom.eff_version}"}
    cur = pom
    for _ in range(TRANSITIVE_DEPTH):
        g, a, v = cur.parent
        if not a or not v:
            break
        key = f"{g}:{a}:{v}"
        if key in seen:
            notes.append(f"{key}: the parent chain of {pom.artifact_id} is a cycle, not followed further")
            break
        seen.add(key)
        parent = _repo_pom(local_repo, g, a, v, notes)
        if parent is None:
            break
        chain.append(parent)
        cur = parent
    return chain


def _local_versions(local_repo: Path, g: str, a: str, notes: list[str]) -> list[str]:
    """pom에서 버전을 알 수 없는 프레임워크 아티팩트를 위해, 로컬 저장소에 있는 버전을 찾는다.
    새 버전부터 ``LOCAL_VERSIONS_CAP``개까지 반환하고, 버전을 추측했다는 메모를 ``notes``에 남긴다.
    아티팩트가 로컬 저장소에 없거나 폴더를 읽지 못하면 빈 목록이다."""
    base = Path(local_repo) / g.replace(".", "/") / a
    names: list[str] = []
    try:
        if base.is_symlink() or not base.is_dir():
            return []
        with os.scandir(base) as it:
            for e in it:
                if e.is_dir(follow_symlinks=False) and not e.name.startswith("."):
                    names.append(e.name)
    except OSError:
        return []
    names.sort(key=_version_key, reverse=True)
    if names:
        notes.append(f"{g}:{a}: no version named; the {min(len(names), LOCAL_VERSIONS_CAP)} newest of {len(names)} "
                     "versions in the local repository were read")
    return names[:LOCAL_VERSIONS_CAP]


def transitive_artifacts(arts: list[tuple[str, str, str]], match: Callable[[str, str], bool] | None,
                         local_repo: Path | None) -> tuple[list[tuple[str, str, str]], list[str]]:
    """프레임워크 아티팩트의 pom을 로컬 Maven 저장소에서 읽어 그 pom이 끌어오는 프레임워크 아티팩트를 더한다.
    pom은 부모 pom의 의존성과 버전 관리도 물려받는다. 버전을 알 수 없으면 로컬 저장소의 버전을 모두 넣는다.
    (전체 아티팩트, 메모)를 반환한다. 네트워크와 Maven은 쓰지 않는다. 읽지 못한 pom은 메모에 남긴다.

    Followed: dependencies of such a pom and of its parents in the local repository (at most ``TRANSITIVE_DEPTH``
    parents; a cycle or an unreadable parent is a note) that ``FamilyMatch`` accepts.
    Version: the literal; a ``${…}`` resolved through the chain's properties, ``${project.version}`` and
    ``${project.parent.version}``; the chain's ``<dependencyManagement>``; else every version folder of that g:a in the
    local repository (newest first, at most ``LOCAL_VERSIONS_CAP``, a note), whose packages are all taken: more
    framework packages only leave more classes. At most ``TRANSITIVE_CAP`` entries and ``TRANSITIVE_DEPTH`` levels."""
    notes: list[str] = []
    if local_repo is None or not arts:
        return list(arts), notes
    out: list[tuple[str, str, str]] = []
    for g, a, v in arts:
        # 원본 pom에서도 버전을 몰랐던 아티팩트는 로컬 저장소의 버전을 모두 본다
        vs = [v] if v else (_local_versions(local_repo, g, a, notes) or [""])
        out += [(g, a, x) for x in vs]
    fam = family_of(match, [(g, a) for g, a, _v in out])
    seen = {f"{g}:{a}" for g, a, _v in out}
    level = [x for x in out if x[2]]
    for _ in range(TRANSITIVE_DEPTH):
        nxt: list[tuple[str, str, str]] = []
        for g, a, v in level:
            pom = _repo_pom(local_repo, g, a, v, notes)
            if pom is None:
                continue
            chain = _repo_chain(local_repo, pom, notes)
            props: dict[str, str] = {}
            for p in reversed(chain):
                props.update(p.properties)
            props.update({"project.version": pom.eff_version or v, "project.groupId": pom.eff_group or g,
                          "project.parent.version": pom.parent[2], "pom.version": pom.eff_version or v})

            def fill(text: str, values: dict[str, str] = props) -> str:
                for _i in range(5):
                    new = _PROP.sub(lambda m: values.get(m.group(1).strip(), m.group(0)), text or "")
                    if new == text:
                        break
                    text = new
                return text or ""
            managed = {f"{fill(d.group_id)}:{d.artifact_id}": fill(d.version) for p in reversed(chain)
                       for d in p.managed}
            for d in [d for p in chain for d in p.deps]:
                dg, da = fill(d.group_id), d.artifact_id
                if d.scope in ("test", "provided", "system") or "${" in dg + da:
                    continue
                key = f"{dg}:{da}"
                if key in seen or fam is None or not fam(dg, da):
                    continue
                dv = fill(d.version) if d.version else managed.get(key, "")
                versions = [dv] if dv and "${" not in dv else _local_versions(local_repo, dg, da, notes) or [""]
                if len(out) + len(versions) > TRANSITIVE_CAP:
                    notes.append(f"more than {TRANSITIVE_CAP} framework artifacts, the rest not followed")
                    return out, notes
                seen.add(key)
                for x in versions:
                    out.append((dg, da, x))
                    if x:
                        nxt.append((dg, da, x))
        if not nxt:
            break
        level = nxt
    return out, notes


def framework_jar(data: bytes, name: str, arts: list[tuple[str, str, str]],
                  match: Callable[[str, str], bool] | None) -> bool:
    """프로젝트 안 jar가 프레임워크의 jar면 True를 반환한다. ``pom.properties``의 좌표나 파일 이름으로 판단한다.
    프레임워크 타입과 jar 옮기기가 같은 규칙을 쓴다."""
    fam = family_of(match, [(g, a) for g, a, _v in arts])
    names = {a for _g, a, _v in arts}
    stem = re.sub(r"-\d[\w.\-]*$", "", name[:-4] if name.lower().endswith(".jar") else name)
    for key in _pom_properties(data):
        g, _, a = key.partition(":")
        if fam is not None and fam(g, a):
            return True
    # 좌표를 모르는 jar는 파일 이름이 선언한 프레임워크 이름이거나 설정한 패턴에 맞을 때만 프레임워크로 본다
    return stem in names or (fam is not None and fam.base("", stem))


def _bundled_jars(root: Path) -> list[tuple[str, Path]]:
    """프로젝트 안에 들어 있는 jar를 ``JAR_CAP``개까지 찾는다. 프레임워크 jar가 저장소가 아니라 프로젝트 안에 있을 수 있다."""
    out = []
    for rel, path in _walk(root):
        if rel.lower().endswith(".jar") and _regular(path):
            out.append((rel, path))
            if len(out) >= JAR_CAP:
                break
    return out


def _jar_file_path(jar_file: Callable[[str, str, str, str], Any], g: str, a: str, v: str, classifier: str,
                   notes: list[str]) -> str | None:
    """호출자의 함수에 jar 파일 경로를 묻는다. 링크가 아닌 보통 파일이고 크기가 상한 이하일 때만 경로를 반환한다.
    받아들이지 않은 답과 함수의 예외는 메모에 남기고 None을 반환한다. 예외를 던지지 않는다.

    The callable is untrusted like every other input of this module (docs/INTERFACES.md "v2.1z-dy" part 1): a
    ``str`` or ``os.PathLike`` answer counts only when ``os.lstat`` names a regular file (no link) not larger than
    ``JAR_MAX_BYTES``; ``None`` is a silent "not found"."""
    label = f"{a}-{v}" + (f"-{classifier}" if classifier else "") + ".jar"
    try:
        raw = jar_file(g, a, v, classifier)
    except Exception as e:  # noqa: BLE001 - 내려받기 실패는 찾지 못한 것으로 본다
        notes.append(f"{g}:{a}:{v}: the repository download failed ({type(e).__name__})")
        return None
    if raw is None:
        return None
    why = "not a path"
    try:
        if isinstance(raw, (str, os.PathLike)):
            p = Path(raw)
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode):
                why = "not a regular file"
            elif st.st_size > JAR_MAX_BYTES:
                why = f"larger than {JAR_MAX_BYTES // (1024 * 1024)} MB"
            else:
                return str(p)
    except (OSError, ValueError, TypeError):
        why = "no such file"
    notes.append(f"{g}:{a}:{v}: the downloaded {label} was not used ({why})")
    return None


def framework_types(src_root: Path, tree: PomTree, *, match: Callable[[str, str], bool] | None = None,
                    prefixes: Iterable[str] = (), name: str = "", local_repo: Path | None = None,
                    jar_bytes: Callable[[str, str, str], bytes | None] | None = None,
                    jar_file: Callable[[str, str, str, str], Any] | None = None) -> FrameworkTypes:
    """프레임워크가 제공하는 패키지를 찾아 ``FrameworkTypes``로 반환한다.
    프레임워크 jar를 프로젝트 안, 로컬 Maven 저장소, 저장소 조회기 순서로 찾아 읽는다.
    읽은 jar도 설정한 패키지도 없으면 이름으로 판단하는 결과를 반환한다. 예외를 던지지 않는다.
    jar를 찾지 못한 아티팩트는 pom이 선언한 분류자가 붙은 로컬 저장소 jar의 경로만 ``classifier_jars``에 남긴다.
    분류자 jar는 테스트나 소스를 담은 변형일 수 있어서 프레임워크 패키지는 그 jar에서 읽지 않는다.

    Classifier jars (docs/INTERFACES.md "v2.1z-dx" part 1): only when nothing was read for ``(g, a, v)``, ``v`` and
    ``local_repo`` are given, every classifier the tree's poms declare for ``g:a`` (``declared_classifiers``) names
    ``<local_repo>/<g as folders>/<a>/<v>/<a>-<v>-<classifier>.jar``; a regular file (no link) not larger than
    ``JAR_MAX_BYTES`` is appended to ``classifier_jars`` and the artifact's note says so. Its content is not read here:
    the port may read a class file it finds there by its full name (``sbmig.port.signatures`` / ``members`` treat
    every jar as hostile input), but ``packages``, ``sources``, ``jar_files`` and the by-name decision never come
    from it.

    Fetched files (docs/INTERFACES.md "v2.1z-dy" part 1), only with ``jar_file`` and only for coordinates that pass
    ``_repo_coords`` with a version: a plain jar read as bytes through ``jar_bytes`` also asks
    ``jar_file(g, a, v, "")`` and an accepted path goes to ``jar_files`` like a local file (the packages still come
    from the bytes); in the nothing-read branch the first ``CLASSIFIERS_MAX`` declared classifiers, in sorted order,
    take the local file, else ``jar_file(g, a, v, classifier)`` (more are named in one note
    ``<g>:<a>: <n> more declared classifiers not looked at``); accepted paths go to ``classifier_jars`` once each.
    ``jar_file=None`` gives what the code before it gave, value for value: every declared classifier is looked at
    and no new note is written."""
    fw = FrameworkTypes(prefixes=tuple(sorted({str(p).strip().rstrip(".") for p in prefixes if str(p).strip()})),
                        name=str(name or "").strip())
    arts, notes = transitive_artifacts(framework_artifacts(tree, match), match, local_repo)
    fw.notes.extend(notes)
    packages: set[str] = set()
    root = Path(src_root)
    bundled = _bundled_jars(root) if (arts or match is not None) else []
    coords: dict[str, set[str]] = {}       # 프로젝트 안 jar의 pom.properties 좌표. 한 번만 읽는다
    classifiers = declared_classifiers(tree) if (arts and (local_repo is not None or jar_file is not None)) else {}
    for g, a, v in arts:
        data, where = None, ""
        where_file: Path | None = None      # 읽은 jar가 파일이면 그 경로다
        for rel, path in bundled:
            stem = PurePosixPath(rel).name[:-4]
            if stem == a or (v and stem == f"{a}-{v}") or re.fullmatch(re.escape(a) + r"-\d[\w.\-]*", stem):
                data, err = _read_capped(path, JAR_MAX_BYTES)
                if data is not None:
                    where, where_file = rel, path
                    break
                fw.notes.append(f"{rel}: {err}")
        if data is None:
            for rel, path in bundled:
                if rel not in coords:
                    blob, _err = _read_capped(path, JAR_MAX_BYTES)
                    coords[rel] = _pom_properties(blob) if blob is not None else set()
                if f"{g}:{a}" in coords[rel]:
                    data, err = _read_capped(path, JAR_MAX_BYTES)
                    if data is not None:
                        where, where_file = rel, path
                        break
        if data is None and v and local_repo is not None and _repo_coords(g, a, v):
            f = Path(local_repo) / g.replace(".", "/") / a / v / f"{a}-{v}.jar"
            if _regular(f):
                data, err = _read_capped(f, JAR_MAX_BYTES)
                where = f"{a}-{v}.jar (local repository)" if data is not None else ""
                where_file = f if data is not None else None
                if data is None:
                    fw.notes.append(f"{g}:{a}:{v}: the local repository file {err}")
        if data is None and v and jar_bytes is not None:
            try:
                data = jar_bytes(g, a, v)
            except Exception as e:  # noqa: BLE001 - 조회 실패는 읽지 못한 것으로 본다
                fw.notes.append(f"{g}:{a}:{v}: the repository lookup failed ({type(e).__name__})")
                data = None
            where = f"{a}-{v}.jar (repository)" if data else ""
            if data and jar_file is not None and _repo_coords(g, a, v):
                # 바이트로 읽은 jar도 파일로 받아 두면 옮겨 쓰기의 리더가 읽는다. 패키지는 바이트에서 읽는다
                got = _jar_file_path(jar_file, g, a, v, "", fw.notes)
                where_file = Path(got) if got is not None else None
        if data is None:
            # 다른 파일 이름으로 들어 있는 jar는 아래에서 jar 규칙으로 따로 읽는다
            names = sorted(classifiers.get(f"{g}:{a}", set()))
            if jar_file is not None and len(names) > CLASSIFIERS_MAX:
                # 받기가 켜져 있을 때만 수를 줄인다. 꺼져 있으면 전과 같이 모두 본다
                more = f"{g}:{a}: {len(names) - CLASSIFIERS_MAX} more declared classifiers not looked at"
                if more not in fw.notes:
                    fw.notes.append(more)
                names = names[:CLASSIFIERS_MAX]
            found = _classifier_jars(Path(local_repo), g, a, v, names) if (v and local_repo is not None) else []
            taken_paths = [str(f) for f in found]
            fetched: list[str] = []                 # 받은 jar의 좌표로 만든 파일 이름
            if jar_file is not None and v and _repo_coords(g, a, v):
                # 분류자 이름 순서로 로컬 파일을 먼저 쓰고, 없을 때만 받는다
                local = {f.name: str(f) for f in found}
                taken_paths = []
                for c in sorted(set(names)):
                    label = f"{a}-{v}-{c}.jar"
                    if ".." in c or not _CLASSIFIER.fullmatch(c):
                        continue
                    if label in local:
                        taken_paths.append(local[label])
                        continue
                    got = _jar_file_path(jar_file, g, a, v, c, fw.notes)
                    if got is not None:
                        taken_paths.append(got)
                        fetched.append(label)
            if taken_paths:
                for p in taken_paths:
                    if p not in fw.classifier_jars:
                        fw.classifier_jars.append(p)
                held = ("the local repository holds " + ", ".join(f.name for f in found)
                        + " (declared classifier)") if found else ""
                got_names = (", ".join(fetched)
                             + " fetched from the repository (declared classifier)") if fetched else ""
                fw.notes.append(f"{g}:{a}:{v}: no plain jar read; " + "; ".join(x for x in (held, got_names) if x)
                                + ", given to the port's readers")
                continue
            fw.notes.append(f"{g}:{a}{':' + v if v else ''}: no jar found under its artifact name or coordinates"
                            + ("" if v else " (no version to look it up by)"))
            continue
        pkgs, note = _jar_packages(data)
        if note:
            fw.notes.append(f"{where}: {note}")
        if pkgs:
            packages |= pkgs
            fw.sources.append(where)
            if where_file is not None:
                fw.jar_files.append(str(where_file))
    # 프로젝트 안 jar 가운데 jar 규칙이 프레임워크 jar로 보는 것은 모두 패키지를 보탠다
    for rel, path in bundled:
        if rel in fw.sources:
            continue
        data, _err = _read_capped(path, JAR_MAX_BYTES)
        if data is None or not framework_jar(data, PurePosixPath(rel).name, arts, match):
            continue
        pkgs, note = _jar_packages(data)
        if note:
            fw.notes.append(f"{rel}: {note}")
        if pkgs:
            packages |= pkgs
            fw.sources.append(rel)
            fw.jar_files.append(str(path))
    if isinstance(match, FamilyMatch):
        # 옛 빌드의 jar는 파일 이름이 달라 위에서 찾지 못했을 수 있다. 비교하며 읽은 패키지를 더한다
        packages |= match.packages
    fw.packages = frozenset(packages)
    return fw


def framework_skipped_line(fw: FrameworkTypes) -> str:
    """프레임워크 jar를 하나도 읽지 못했을 때 보고서에 넣을 한 줄을 반환한다.
    클래스를 이름만 보고 가려냈는지, 이름도 몰라서 가려내지 못했는지 알려 준다. 담당자가 결과를 더 살펴봐야 한다.
    jar를 읽었거나 패키지 설정이 있으면 빈 문자열이고, 알릴 것이 없다."""
    if fw.by_package:
        return ""
    if fw.by_name:
        return (f"own classes: the framework's library could not be read; its classes were recognised by the name "
                f"'{fw.name}' (a package segment '{fw.name.lower()}' or a class name starting with '{fw.name}')")
    return ("own classes: the framework's library could not be read and the framework has no name; no class was set "
            "aside for the framework")


# ---- 자바 소스 읽기 ------------------------------------------------------------------------


def strip_java(text: str, keep_literals: bool = False) -> str:
    """주석, 문자열, 텍스트 블록, 문자 리터럴을 공백으로 바꾼 코드를 반환한다. 한 번만 훑는다.
    ``keep_literals``가 True면 주석만 공백으로 바꾸고 리터럴은 그대로 둔다.
    닫히지 않은 주석과 텍스트 블록은 파일 끝까지, 닫히지 않은 문자열은 줄 끝까지로 본다."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        m = _CODE_START.search(text, i)
        if not m:
            out.append(text[i:])
            break
        j = m.start()
        out.append(text[i:j])
        tok = m.group(0)
        if tok == "/*":
            end = text.find("*/", j + 2)
            i = n if end < 0 else end + 2
        elif tok == "//":
            end = text.find("\n", j)
            i = n if end < 0 else end
        elif tok == '"""':
            k = j + 3
            while True:
                end = text.find('"""', k)
                if end < 0:
                    i = n
                    break
                back = 0
                while end - back - 1 >= j + 3 and text[end - back - 1] == "\\":
                    back += 1
                if back % 2 == 0:
                    i = end + 3
                    break
                k = end + 1
        elif tok == '"':
            i = _STR.match(text, j).end()
        else:
            i = _CHR.match(text, j).end()
        is_comment = tok in ("/*", "//")
        out.append(text[j:i] if keep_literals and not is_comment else " ")
    return "".join(out)


def _decode_java(data: bytes) -> tuple[str, bool]:
    """자바 파일 바이트를 글로 바꾼다. (글, UTF-8로 바꿔 써야 하는지)를 반환한다."""
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data[3:].decode("utf-8"), True
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8"), False
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp949"), True
    except UnicodeDecodeError:
        return data.decode("latin-1"), True


@dataclass
class JavaUnit:
    """후보 자바 파일 하나를 읽은 결과."""
    path: str                                   # 원본 루트 기준
    text: str = ""
    reencode: bool = False
    package: str = ""
    types: list[str] = field(default_factory=list)      # 최상위 타입의 단순 이름. 주 타입이 맨 앞이다
    imports: list[tuple[bool, str]] = field(default_factory=list)   # (static인지, 이름)
    code: str = ""                              # 주석과 문자열을 뺀 코드
    error: str = ""
    declared: set[str] = field(default_factory=set)     # 파일이 선언한 모든 타입 이름. 중첩 타입 포함

    @property
    def fqn(self) -> str:
        """파일의 주 타입 이름을 패키지까지 붙여 반환한다. 패키지나 타입 선언이 없으면 빈 문자열이다."""
        return f"{self.package}.{self.types[0]}" if self.package and self.types else ""


def read_unit(path: Path, rel: str) -> JavaUnit:
    """자바 파일 하나를 읽어 패키지, 최상위 타입, 임포트를 찾는다. 읽지 못하면 ``error``에 이유가 있다."""
    unit = JavaUnit(path=rel)
    data, err = _read_capped(path, MAX_JAVA_BYTES)
    if data is None:
        unit.error = err
        return unit
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in data:
        # UTF-16처럼 NUL이 섞인 파일은 시도한 인코딩으로 읽을 수 없다
        unit.error = "encoding: not readable as text in UTF-8, MS949 or Latin-1"
        return unit
    text, reencode = _decode_java(data)
    return parse_unit(rel, text, reencode)


def parse_unit(rel: str, text: str, reencode: bool = False) -> JavaUnit:
    """자바 소스 글에서 패키지, 최상위 타입, 임포트를 찾아 ``JavaUnit``으로 반환한다. 파일은 읽지 않는다.
    패키지나 타입이 없으면 ``error``에 이유가 있다."""
    unit = JavaUnit(path=rel)
    unit.text, unit.reencode = text, reencode
    code = strip_java(unit.text)
    unit.code = code
    m = _PACKAGE.search(code)
    if m:
        unit.package = re.sub(r"\s+", "", m.group(1))
    unit.imports = [(bool(im.group(1)), re.sub(r"\s+", "", im.group(2))) for im in _IMPORT.finditer(code)]
    depth, types = 0, []
    for d in _DECL.finditer(code):
        tok = d.group(0)
        if tok == "{":
            depth += 1
        elif tok == "}":
            depth = max(0, depth - 1)
        elif d.group(2):
            unit.declared.add(d.group(2))
            if depth == 0:
                types.append(d.group(2))
    stem = PurePosixPath(rel).stem
    if stem == "package-info" and not types:
        # package-info는 타입이 없다. 패키지의 클래스와 같은 규칙으로 판단한다
        types = ["package-info"]
    if stem in types:
        types.remove(stem)
        types.insert(0, stem)
    unit.types = list(dict.fromkeys(types))
    if not unit.package:
        unit.error = "no package declaration"
    elif not unit.types:
        unit.error = "no type declaration found"
    return unit


_BASEDIRS = ("basedir", "project.basedir", "pom.basedir")
RESOLVE_CHARS = 4096                    # 속성을 푼 경로 값의 최대 길이


def _join_rel(base_dir: str, raw: str) -> str | None:
    """pom 폴더 기준 경로를 트리 루트 기준 경로로 바꾼다. 절대 경로이거나 트리를 벗어나면 None이다."""
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return None
    parts: list[str] = [p for p in base_dir.split("/") if p]
    for seg in raw.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(seg)
    return "/".join(parts)


def _resolve_path(tree: PomTree, pom: AsisPom, raw: str) -> str | None:
    """pom에 적힌 폴더 값을 속성으로 풀어 트리 루트 기준 경로로 반환한다.
    ``${basedir}``와 ``${project.basedir}``는 그 pom의 폴더다. 풀지 못하거나 트리를 벗어나면 None이다."""
    text = _resolve_value(tree, pom, raw)
    return None if text is None else _join_rel(pom.dir, text)


def _resolve_value(tree: PomTree, pom: AsisPom, raw: str) -> str | None:
    """pom에 적힌 값의 속성을 풀어 반환한다. 풀지 못한 속성이 남으면 None이다."""
    text = (raw or "").strip().replace("\\", "/")
    if "${" in text:
        props = tree.properties(pom)
        props.update({k: "." for k in _BASEDIRS})
        for _ in range(10):
            new = _PROP.sub(lambda m: props.get(m.group(1).strip(), m.group(0)), text)
            if new == text or len(new) > RESOLVE_CHARS:
                text = new
                break
            text = new
        if len(text) > RESOLVE_CHARS or "${" in text:
            return None
        text = text.replace("\\", "/")
    return text


_ROOT_SEP = re.compile(r"[,\r\n]")


def _text_roots(tree: PomTree, pom: AsisPom) -> list[str | None]:
    """글로 적은 compileSourceRoots의 폴더를 원본 루트 기준으로 반환한다. 속성 하나가 폴더 여러 개를 가질 수도 있다.

    The two forms are the ones `sbmig.restructure.normalize.compiled_source_roots` reads. The text is split before
    the properties are resolved, so that one unknown property drops its own folder only, and again after."""
    out: list[str | None] = []
    for piece in (p for text in pom.compile_texts for p in _ROOT_SEP.split(text) if p.strip()):
        value = _resolve_value(tree, pom, piece)
        out += [_join_rel(pom.dir, v.strip()) for v in _ROOT_SEP.split(value or "") if v.strip()]
    return out[:COMPILE_ROOTS_CAP]


def source_roots(tree: PomTree) -> list[str]:
    """원본 트리의 main 소스 폴더를 반환한다. pom의 sourceDirectory, 없으면 ``src/main/java``다.
    컴파일 플러그인의 compileSourceRoots와 build-helper add-source 폴더를 그 뒤에 더한다.
    속성은 pom과 트리 안의 부모 pom 값으로 푼다. 루트를 벗어나거나 풀지 못한 폴더와 test 폴더는 넣지 않는다.
    pom이 없으면 루트의 ``src/main/java``다."""
    roots: list[str] = []
    for pom in tree.poms or [AsisPom(path="pom.xml")]:
        rel = _main_root(tree, pom)
        if rel is not None and rel not in roots:
            roots.append(rel)
    for pom in tree.poms:
        for rel in _compile_root_list(tree, pom):
            if rel not in roots:
                roots.append(rel)
    return roots


def _main_root(tree: PomTree, pom: AsisPom) -> str | None:
    """pom의 주 소스 폴더를 원본 루트 기준으로 반환한다. ``sourceDirectory``가 없으면 ``src/main/java``다.
    속성을 풀지 못했거나, 원본 폴더를 벗어나거나, 테스트 폴더면 None이고 소스 폴더로 쓰지 않는다."""
    raw = (pom.source_dir or "src/main/java").replace("\\", "/")
    raw = re.sub(r"^\$\{(?:project\.)?basedir\}/?", "", raw)
    rel = _resolve_path(tree, pom, raw) if "${" in raw else _join_rel(pom.dir, raw)
    return rel if rel is not None and "/src/test/" not in f"/{rel}/" else None


def _compile_root_list(tree: PomTree, pom: AsisPom) -> list[str]:
    """플러그인 설정으로 더한 소스 폴더를 반환한다. 위치를 알 수 없는 폴더와 테스트 폴더는 뺀다."""
    out: list[str] = []
    for rel in [_resolve_path(tree, pom, raw) for raw in pom.compile_roots] + _text_roots(tree, pom):
        if rel is not None and "/src/test/" not in f"/{rel}/" and rel not in out:
            out.append(rel)
    return out


def pom_source_roots(tree: PomTree, pom: AsisPom) -> list[str]:
    """pom 하나가 정한 main 소스 폴더를 반환한다. sourceDirectory나 기본 폴더 뒤에 추가 소스 폴더가 온다."""
    main = _main_root(tree, pom)
    return ([main] if main is not None else []) + [r for r in _compile_root_list(tree, pom) if r != main]


def _holds_java(base: Path) -> bool:
    """폴더 아래에 일반 ``.java`` 파일이 하나라도 있으면 True를 반환한다. 링크와 건너뛰는 폴더에는 들어가지 않는다."""
    seen = 0
    try:
        if base.is_symlink() or not base.is_dir():
            return False
        for cur, dirs, files in tree_walk(base):
            here = Path(cur)
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (here / d).is_symlink())
            for f in files:
                seen += 1
                if seen > WALK_CAP:
                    return False
                if f.endswith(".java") and _regular(here / f):
                    return True
    except OSError:
        return False
    return False


def application_compiles(src_root: Path, tree: PomTree) -> bool:
    """애플리케이션 pom이 정한 소스 폴더 가운데 자바 파일이 있는 폴더가 있으면 True를 반환한다.
    애플리케이션 pom은 packaging이 war인 pom이다. war pom이 없으면 트리의 모든 pom이다."""
    root = Path(src_root)
    apps = [p for p in tree.poms if p.packaging.strip() == "war"] or tree.poms or [AsisPom(path="pom.xml")]
    for pom in apps:
        for rel in pom_source_roots(tree, pom):
            if _holds_java(root / rel if rel else root):
                return True
    return False


def test_roots(tree: PomTree) -> list[str]:
    """원본 트리의 test 소스 폴더를 반환한다. pom의 testSourceDirectory, 없으면 ``src/test/java``다."""
    roots: list[str] = []
    for pom in tree.poms or [AsisPom(path="pom.xml")]:
        rel = _resolve_path(tree, pom, pom.test_dir or "src/test/java")
        if rel is not None and rel not in roots:
            roots.append(rel)
    return roots


def find_candidates(src_root: Path, roots: list[str]) -> tuple[list[tuple[str, Path]], list[str]]:
    """main 소스 폴더 아래의 ``.java`` 파일을 경로 순서로 반환한다. (후보, 링크라서 건너뛴 경로)다."""
    root = Path(src_root)
    found: dict[str, Path] = {}
    links: list[str] = []
    for r in roots:
        base = root / r if r else root
        try:
            if base.is_symlink() or not base.is_dir():
                continue
        except OSError:
            continue
        for cur, dirs, files in tree_walk(base):
            here = Path(cur)
            keep = []
            for d in sorted(dirs):
                if d in SKIP_DIRS:
                    continue
                if (here / d).is_symlink():
                    links.append((here / d).relative_to(root).as_posix())
                    continue
                keep.append(d)
            dirs[:] = keep
            for f in sorted(files):
                if not f.endswith(".java"):
                    continue
                p = here / f
                rel = p.relative_to(root).as_posix()
                if p.is_symlink():
                    links.append(rel)
                    continue
                if len(found) < JAVA_CAP:
                    found.setdefault(rel, p)
    return sorted(found.items()), sorted(set(links))


INFER_HEAD_BYTES = 256 * 1024           # 패키지 줄을 찾으려고 읽는 파일 앞부분의 크기
WALK_CAP = 500_000                      # 소스 폴더 밖 자바 파일을 찾을 때 살펴보는 파일 수의 상한
INFERRED_LINE = "{folder}: {n} Java source(s) outside the Maven source folders were treated as the project's sources"
PACKAGE_MISMATCH = "the package declaration does not match the file's folder"


@dataclass
class SourcePlan:
    """옮기기가 살펴볼 자바 소스. pom이 정한 폴더와, 그 밖에서 패키지 줄로 찾은 폴더다."""
    declared: list[str] = field(default_factory=list)          # pom이 정한 main 소스 폴더
    # 패키지 줄로 찾은 폴더와 그 폴더의 파일. 파일 수가 많은 폴더가 앞이다
    inferred: list[tuple[str, list[tuple[str, Path]]]] = field(default_factory=list)
    rows: list[LeftRow] = field(default_factory=list)           # 폴더를 정하지 못한 파일

    def roots(self) -> list[str]:
        """옮기기가 볼 소스 폴더를 모두 반환한다. pom이 정한 폴더가 먼저고, 패키지 줄로 찾은 폴더가 뒤따른다."""
        return self.declared + [f for f, _files in self.inferred if f not in self.declared]

    def skipped(self, taken: set[str] | None = None) -> list[str]:
        """찾은 폴더마다 보고서의 skipped 줄 하나를 반환한다.
        ``taken``이 있으면 그 경로의 파일만 세고, 센 파일이 없는 폴더는 줄을 만들지 않는다."""
        out: list[str] = []
        for f, files in self.inferred:
            n = len(files) if taken is None else sum(1 for rel, _p in files if rel in taken)
            if n:
                out.append(INFERRED_LINE.format(folder=f or ".", n=n))
        return out


def _read_head(path: Path, limit: int) -> tuple[bytes | None, str]:
    """일반 파일의 앞부분을 ``limit``까지 읽는다. (바이트, 오류)를 반환한다. 링크는 따라가지 않는다."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError as e:
        return None, f"cannot read ({e.strerror or e})"
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None, "not a regular file"
        with os.fdopen(fd, "rb", closefd=True) as fh:
            fd = -1
            return fh.read(limit), ""
    except OSError as e:
        return None, f"cannot read ({e.strerror or e})"
    finally:
        if fd >= 0:
            os.close(fd)


def inferred_folder(path: Path, rel: str) -> tuple[str | None, str]:
    """파일의 패키지 줄로 소스 폴더를 정한다. (폴더, 오류)를 반환한다. 정하지 못하면 폴더는 None이다.
    폴더는 파일 경로에서 패키지 폴더를 뺀 앞부분이다. 경로가 패키지 폴더로 끝나지 않으면 정하지 않는다."""
    data, err = _read_head(path, INFER_HEAD_BYTES)
    if data is None:
        return None, err
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in data:
        return None, "encoding: not readable as text in UTF-8, MS949 or Latin-1"
    text, _re = _decode_java(data)
    m = _PACKAGE.search(strip_java(text))
    if not m:
        return None, "no package declaration"
    segs = re.sub(r"\s+", "", m.group(1)).split(".")
    dirs = rel.split("/")[:-1]
    if len(segs) > SEGMENTS_CAP or len(segs) > len(dirs) or dirs[len(dirs) - len(segs):] != segs:
        return None, PACKAGE_MISMATCH
    return "/".join(dirs[:len(dirs) - len(segs)]), ""


def _under(rel: str, roots: Iterable[str]) -> bool:
    """파일이 ``roots`` 가운데 한 폴더 아래에 있으면 True를 반환한다. 빈 문자열은 원본 루트라서 모든 파일이 맞는다."""
    return any(r == "" or rel.startswith(r + "/") for r in roots)


def source_plan(src_root: Path, tree: PomTree, backup_words: Iterable[str] | None = None) -> SourcePlan:
    """옮기기가 살펴볼 자바 소스 폴더를 정한다. 파일은 쓰지 않고 예외를 던지지 않는다.
    pom이 정한 폴더와 test 폴더 밖의 ``.java`` 파일은 패키지 줄로 폴더를 정한다. 폴더를 정하지 못한 파일은 행으로 남긴다.

    Inference runs only when no application pom compiles a ``.java`` file (``application_compiles``: the ``war``
    poms, else every pom, else the default root of a tree without poms; a declared folder of the pom itself holding a
    regular ``.java`` file counts). Otherwise nothing outside the declared folders is read and the plan is the
    declared folders alone, as before the inference existed.

    Inferred folders (docs/INTERFACES.md "v2.1z-dq", part 3): every regular ``.java`` file outside ``SKIP_DIRS``,
    under no declared main root, no declared test root and no ``/src/test/`` path; its head (``INFER_HEAD_BYTES``) is
    read once; links are never followed; at most ``WALK_CAP`` files are looked at and ``JAVA_CAP`` of them read.
    Folders are ordered: a folder without a backup-like segment (``naming.backup_like`` with ``backup_words``, default
    ``naming.BACKUP_WORDS``) before one with it, then by the number of files, most first, then by path."""
    plan = SourcePlan(declared=source_roots(tree))
    root = Path(src_root)
    # 애플리케이션의 소스 폴더를 pom이 알려 주면 그 밖의 파일은 읽지 않는다. 백업이나 예제 폴더를 더하지 않는다
    if application_compiles(root, tree):
        return plan
    tests = test_roots(tree)
    by_folder: dict[str, list[tuple[str, Path]]] = {}
    seen = read = 0
    try:
        for cur, dirs, files in tree_walk(root):
            here = Path(cur)
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (here / d).is_symlink())
            for f in sorted(files):
                seen += 1
                if seen > WALK_CAP or read >= JAVA_CAP:
                    return _finish(plan, by_folder, backup_words)
                if not f.endswith(".java"):
                    continue
                path = here / f
                rel = path.relative_to(root).as_posix()
                if (_under(rel, plan.declared) or _under(rel, tests) or "/src/test/" in f"/{rel}"
                        or not _regular(path)):
                    continue
                read += 1
                folder, err = inferred_folder(path, rel)
                if folder is None:
                    plan.rows.append(LeftRow(KIND_CLASS, rel, "unreadable", file=rel, ref=err))
                else:
                    by_folder.setdefault(folder, []).append((rel, path))
    except OSError:
        pass
    return _finish(plan, by_folder, backup_words)


def _finish(plan: SourcePlan, by_folder: dict[str, list[tuple[str, Path]]], words=None) -> SourcePlan:
    """찾은 소스 폴더를 우선순위대로 정렬해 계획에 넣는다. 같은 클래스가 여러 폴더에 있으면 앞의 폴더가 이긴다."""
    # 백업 이름의 폴더는 크기와 상관없이 뒤로 간다. 그다음 파일이 많은 폴더, 그다음 경로 순서다
    plan.inferred = [(f, sorted(by_folder[f])) for f in sorted(
        by_folder, key=lambda k: (backup_like(k, words), -len(by_folder[k]), k))]
    return plan


def has_java_sources(src_root: Path) -> bool:
    """옮기기가 살펴볼 자바 소스가 하나라도 있으면 True를 반환한다. 예외를 던지지 않는다."""
    try:
        tree = PomTree(read_poms(src_root))
        plan = source_plan(src_root, tree)
        if plan.inferred or plan.rows:
            return True
        found, links = find_candidates(Path(src_root), plan.declared)
        return bool(found or links)
    except Exception:  # noqa: BLE001 - 모르면 살펴볼 것이 있다고 본다
        return True


def carry_roots(src_root: Path) -> list[str]:
    """옮기기가 쓰는 소스 폴더를 반환한다. pom이 정한 폴더 뒤에 패키지 줄로 찾은 폴더가 온다."""
    tree = PomTree(read_poms(src_root))
    return source_plan(src_root, tree).roots()


# ---- 자바 클래스 옮기기 ----------------------------------------------------------------------


@dataclass
class _Refs:
    own: list[str] = field(default_factory=list)       # 참조하는 프로젝트 타입
    fw: str = ""                                        # 처음 찾은 프레임워크 타입
    fws: list[str] = field(default_factory=list)       # 모은 프레임워크 타입. 모으라고 했을 때만 채운다


SEGMENTS_CAP = 64                       # 타입이나 패키지 이름으로 보는 이름의 최대 조각 수


def _head(name: str, k: int = SEGMENTS_CAP) -> str:
    """점으로 이은 이름의 앞 ``k``조각을 반환한다. 이름 길이에 비례하는 시간만 쓴다."""
    i = -1
    for _ in range(k):
        i = name.find(".", i + 1)
        if i < 0:
            return name
    return name[:i]


def _own_prefix(name: str, own_types: set[str]) -> str:
    """점으로 이은 이름이 가리키는 프로젝트 클래스를 찾는다. 중첩 타입이나 메서드가 붙은 이름은 뒤에서부터 떼며 본다.
    프로젝트의 클래스가 아니면 빈 문자열이다."""
    head = name
    while head:
        if head in own_types:
            return head
        if "." not in head:
            return ""
        head = head.rsplit(".", 1)[0]
    return ""


def _in_own_package(name: str, own_pkgs: set[str]) -> bool:
    """이름이 프로젝트의 패키지 아래에 있으면 True를 반환한다. 이런 이름은 프레임워크 타입인지 따지지 않는다."""
    head = name
    while head:
        if head in own_pkgs:
            return True
        if "." not in head:
            return False
        head = head.rsplit(".", 1)[0]
    return False


def _references(unit: JavaUnit, own_types: set[str], own_pkgs: set[str], by_pkg: dict[str, dict[str, str]],
                fw: FrameworkTypes, collect: int = 0) -> _Refs:
    """자바 파일 하나가 참조하는 프로젝트 클래스와 프레임워크 타입을 찾는다. 이 결과로 클래스를 옮길 수 있는지 정한다.
    프레임워크 타입을 쓰거나 옮기지 못한 클래스를 참조하는 클래스는 옮기지 않는다.
    import, 본문의 전체 이름, import 없이 쓰는 같은 패키지의 클래스를 모두 본다.
    ``collect``가 0이면 프레임워크 타입은 처음 찾은 하나만 남기고, 0보다 크면 그 수까지 모은다."""
    refs = _Refs()
    own: set[str] = set()
    wild_pkgs: list[str] = []
    # 조각이 SEGMENTS_CAP개를 넘는 이름은 그 앞부분으로 판단한다. 그보다 긴 패키지나 타입은 없다

    def found(name: str) -> None:
        # 처음 찾은 이름은 행에 쓰고, 모으라고 했으면 한도까지 더 모은다
        if not refs.fw:
            refs.fw = name
        if collect and len(refs.fws) < collect and name not in refs.fws:
            refs.fws.append(name)

    def wanted() -> bool:
        return not refs.fw or (collect > 0 and len(refs.fws) < collect)

    for _static, full in unit.imports:
        # 패키지가 가질 수 있는 조각 수보다 긴 이름은 앞부분만 본다. 한 이름에 드는 시간이 길이에 비례한다
        name = _head(full)
        wildcard = full.endswith(".*") and name == full
        base = name[:-2] if wildcard else name
        hit = _own_prefix(base, own_types)
        if hit:
            own.add(hit)
            continue
        if wildcard and base in own_pkgs:
            wild_pkgs.append(base)
            continue
        if _in_own_package(base, own_pkgs):
            continue
        if wanted() and fw.known and fw.owns(name):
            found(name)
    body = _PACKAGE.sub(" ", _IMPORT.sub(" ", unit.code))
    for m in _DOTTED.finditer(body):
        name = _head(m.group(0))
        hit = _own_prefix(name, own_types)
        if hit:
            own.add(hit)
            continue
        parts = name.split(".")
        if not parts[0][:1].islower() or not any(p[:1].isupper() for p in parts[1:]):
            continue
        if _in_own_package(name, own_pkgs):
            continue
        if wanted() and fw.known and fw.owns(name):
            # 행에는 메서드나 필드를 뺀 타입 이름까지만 남긴다
            cut = next(i for i, p in enumerate(parts) if p[:1].isupper())
            found(".".join(parts[:cut + 1]))
    # 파일이 직접 선언한 이름은 같은 패키지 클래스를 가리키지 않는다
    tokens = set(_TOKEN.findall(body)) - unit.declared
    for pkg in [unit.package, *wild_pkgs]:
        for simple, fqn in by_pkg.get(pkg, {}).items():
            if simple in tokens:
                own.add(fqn)
    mine = {f"{unit.package}.{t}" for t in unit.types}
    refs.own = sorted(own - mine)
    return refs


def _spring_stereotype(unit: JavaUnit) -> Callable[[str, str], bool]:
    """어노테이션의 (한정자, 단순 이름)이 스프링의 등록 어노테이션인지 판단하는 함수를 반환한다.
    단순 이름은 스프링 패키지에서 임포트한 경우에만 센다. 전체 이름은 스프링 패키지와 같아야 한다."""
    imported: dict[str, str] = {}
    wild: set[str] = set()
    for static, name in unit.imports:
        if static:
            continue
        if name.endswith(".*"):
            wild.add(name[:-2])
        else:
            imported[name.rsplit(".", 1)[-1]] = name.rsplit(".", 1)[0] if "." in name else ""

    def registering(qual: str, simple: str) -> bool:
        pkg = STEREOTYPES.get(simple)
        if not pkg:
            return False
        if qual:
            return qual == pkg
        return imported.get(simple) == pkg or (simple not in imported and pkg in wild)
    return registering


def stereotype_of(unit: JavaUnit) -> str:
    """클래스에 붙은 스프링 스테레오타입 어노테이션을 ``@이름``으로 반환한다. 없으면 빈 문자열이다.
    단순 이름은 스프링 패키지에서 임포트한 경우에만 센다."""
    registering = _spring_stereotype(unit)
    for m in _ANNOT.finditer(unit.code):
        if registering(m.group(1).rstrip("."), m.group(2)):
            return f"@{m.group(2)}"
    return ""


BEAN_NAME_CAP = 200                     # 빈 이름으로 보는 문자열의 최대 길이
ANNOT_REGION_CAP = 64 * 1024            # 주 타입 선언 앞에서 어노테이션을 찾는 범위
_ANNOT_SINGLE = re.compile(r'@\s*[A-Za-z_$][\w$.]*\s*\(\s*"([^"\\\r\n]{1,' + str(BEAN_NAME_CAP) + r'})"\s*\)')
_ANNOT_START = re.compile(r"@\s*[A-Za-z_$]")
_ANNOT_NAMED = re.compile(r'(?<![\w$])(?:value|name)\s*=\s*"([^"\\\r\n]{1,' + str(BEAN_NAME_CAP) + r'})"')


def decapitalize(name: str) -> str:
    """클래스 단순 이름을 기본 빈 이름으로 바꾼다. 앞의 두 글자가 대문자면 그대로 둔다.

    The rule of ``java.beans.Introspector.decapitalize``, which Spring's ``AnnotationBeanNameGenerator`` uses."""
    if not name or (len(name) > 1 and name[0].isupper() and name[1].isupper()):
        return name
    return name[0].lower() + name[1:]


def bean_names(unit: JavaUnit) -> list[str]:
    """클래스가 어노테이션으로 등록했을 빈 이름을 반환한다. 기본 이름과 주 타입 어노테이션의 이름 문자열이다.
    문자열은 어노테이션의 유일한 인수이거나 ``value``, ``name`` 인수인 것만 센다.
    주 타입 앞에 어노테이션이 하나도 없거나 선언을 찾지 못하면 빈 목록을 반환한다.

    Read from ``unit.text`` with the comments taken out and the literals kept (``strip_java(…, keep_literals=True)``;
    ``unit.code`` has its strings stripped). Only the text between the last ``;`` (or a
    ``}`` outside parentheses, the end of another type's body) before the main type's declaration and the
    declaration is looked at, at most ``ANNOT_REGION_CAP`` characters,
    with patterns whose work is linear in that text; a literal with a backslash or a line break, or longer than
    ``BEAN_NAME_CAP``, is no name."""
    if not unit.types:
        return []
    out = [decapitalize(unit.types[0])]
    region = _main_region(unit)
    if region is None:
        return []
    # 어노테이션이 하나도 없는 클래스는 스캔으로 등록되지 않으므로 이름이 없다
    if not _ANNOT_START.search(region):
        return []
    for rx in (_ANNOT_SINGLE, _ANNOT_NAMED):
        for hit in rx.finditer(region):
            name = hit.group(1).strip()
            if name and name not in out:
                out.append(name)
    return out


def _main_region(unit: JavaUnit) -> str | None:
    """주 타입 선언 바로 앞의 어노테이션 자리를 주석을 뺀 글로 반환한다. 선언을 찾지 못하면 None이다."""
    main = unit.types[0]
    # 주석을 뺀 글에서 찾는다. 주석 안의 class 이름이나 ;가 어노테이션을 가리지 않는다
    text = strip_java(unit.text, keep_literals=True)
    m = re.search(r"(?<![\w$])(?:class|interface|enum|record)\s+" + re.escape(main) + r"(?![\w$])", text)
    if not m:
        return None
    end = m.start()
    begin = max(text.rfind(";", 0, end), end - ANNOT_REGION_CAP - 1) + 1
    region = text[begin:end]
    # 앞에 다른 타입의 본문이 있으면 그 끝 뒤부터 본다. 괄호 안의 }는 어노테이션의 배열 값이다
    depth, cut = 0, 0
    for i, ch in enumerate(region):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "}" and depth == 0:
            cut = i + 1
    return region[cut:]


def withheld_why(why: str) -> str:
    """보류할 클래스의 이유 코드를 반환한다. 클래스의 이유 코드가 아니면 ``port-failed``다."""
    why = str(why or "").strip()
    return why if why in WHY[KIND_CLASS] and why not in ("converted", "not-scanned", "registered-twice") \
        else "port-failed"


_ANNOT_AT = re.compile(r"@\s*((?:[A-Za-z_$][\w$]*\s*\.\s*)*)([A-Za-z_$][\w$]*)")


def _top_annotations(region: str) -> list[re.Match[str]]:
    """어노테이션 자리에서 다른 어노테이션의 인수 안이나 문자열 안이 아닌 어노테이션을 찾아 반환한다. 한 번만 훑는다."""
    out: list[re.Match[str]] = []
    depth, quote, i = 0, "", 0
    while i < len(region):
        ch = region[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth = max(0, depth - 1)
        elif ch == "@" and depth == 0:
            m = _ANNOT_AT.match(region, i)
            if m:
                out.append(m)
        i += 1
    return out
_NAMED_ARG = re.compile(r"\s*([A-Za-z_$][\w$]*)\s*=(?!=)")
_PLAIN_LITERAL = re.compile(r'"((?:[^"\\\r\n]|\\.)*)"')


def _annotation_args(region: str, at: int) -> list[str] | None:
    """``at``에서 시작하는 어노테이션 인수를 최상위 쉼표로 나눠 반환한다. 괄호가 없으면 None이다.
    문자열 안의 쉼표와 괄호는 나누지 않는다. 한 번만 훑는다."""
    i = at
    while i < len(region) and region[i].isspace():
        i += 1
    if i >= len(region) or region[i] != "(":
        return None
    depth, quote, start, args = 0, "", i + 1, []
    j = i
    while j < len(region):
        ch = region[j]
        if quote:
            if ch == "\\":
                j += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
            if depth == 0:
                args.append(region[start:j])
                return [a for a in args if a.strip()] if any(a.strip() for a in args) else []
        elif ch == "," and depth == 1:
            args.append(region[start:j])
            start = j + 1
        j += 1
    return []


def scan_name(unit: JavaUnit, mark: str) -> str:
    """컴포넌트 스캔이 클래스에 주는 빈 이름을 반환한다. 등록 어노테이션의 value 값, 없으면 기본 이름이다.
    value가 문자열 리터럴 하나가 아니거나(상수, 이어 붙인 문자열 등) 등록 어노테이션이 둘 이상이면 모르는 것으로 보고
    빈 문자열을 반환한다. 인수가 없거나 ``()``, ``("")``이면 기본 이름이다.

    The registering annotations are those ``stereotype_of`` counts (``_spring_stereotype``: Spring's by import or
    full name), outside the arguments of other annotations and outside strings, read in the region
    ``bean_names`` reads (comments out, literals kept, at most ``ANNOT_REGION_CAP`` before the main type's
    declaration); the value is the single positional argument or ``value = …``, as Spring's
    ``AnnotationBeanNameGenerator`` reads it. A literal with an escape is not taken as a plain name (``""``)."""
    if not unit.types:
        return ""
    default = decapitalize(unit.types[0])
    region = _main_region(unit)
    if region is None:
        return default
    registering = _spring_stereotype(unit)
    hits = [m for m in _top_annotations(region)
            if registering(re.sub(r"\s+", "", m.group(1)).rstrip("."), m.group(2))]
    if len(hits) >= 2:
        return ""
    if not hits:
        return default
    args = _annotation_args(region, hits[0].end())
    if not args:
        return default
    value = None
    for arg in args:
        named = _NAMED_ARG.match(arg)
        if named is None:
            value = arg if value is None else value
        elif named.group(1) == "value":
            value = arg[named.end():]
    if value is None:
        return default
    lit = _PLAIN_LITERAL.fullmatch(value.strip())
    if lit is None or value.strip().startswith('"""'):
        return ""
    body = lit.group(1)
    if "\\" in body or len(body) > BEAN_NAME_CAP:
        return ""
    return body.strip() or default


def carry_classes(src_root: Path, tree: PomTree, *, boot_module: str, fw: FrameworkTypes,
                  converted: Iterable[str] = (), taken: Iterable[str] = (),
                  withheld: Mapping[str, str] | None = None,
                  backup_words: Iterable[str] | None = None) -> OwnCarry:
    """원본의 자바 클래스 가운데 옮길 것과 옮기지 않을 것을 정해 ``OwnCarry``로 반환한다. 파일은 쓰지 않는다.
    ``converted``는 전환이 직접 바꾼 activity 클래스의 원본 경로다. 행을 만들지 않는다.
    ``taken``은 결과 프로젝트에 이미 있는 경로다. 대소문자를 가리지 않고 비교한다.
    ``withheld``의 클래스는 옮길 수 있어도 주어진 이유로 옮기지 않는다. 참조를 따라 빼기 전에 정한다."""
    res = OwnCarry(module=boot_module)
    root = Path(src_root)
    plan = source_plan(root, tree, backup_words)
    res.source_roots = plan.roots()
    candidates, links = find_candidates(root, plan.declared)
    # pom이 정한 폴더의 파일이 먼저다. 같은 클래스가 뒤에 또 있으면 뒤의 것은 duplicate 행이 된다
    for _folder, files in plan.inferred:
        candidates += files[:max(0, JAVA_CAP - len(candidates))]
    for rel in links:
        res.rows.append(LeftRow(KIND_CLASS, rel, "unreadable", file=rel, ref="symbolic link, not followed"))
    res.rows.extend(plan.rows)
    # 클래스 옮기기가 판단하는 자바 파일이다. 그 밖의 자바 파일은 classpath 파일 옮기기가 다룬다
    res.java_sources = frozenset([rel for rel, _p in candidates] + list(links)
                                 + [str(r.file) for r in plan.rows if r.file])
    conv = {str(p).replace("\\", "/") for p in converted}
    taken_low = {str(t).replace("\\", "/").lower() for t in taken}
    units = [read_unit(path, rel) for rel, path in candidates]
    left: dict[str, LeftRow] = {}
    rows: list[LeftRow] = []
    active: dict[str, JavaUnit] = {}        # 옮길 수도 있는 클래스. 주 타입 전체 이름 기준
    owner: dict[str, str] = {}              # 최상위 타입의 전체 이름과 그 주 타입
    dest_of: dict[str, str] = {}            # 대상 경로(소문자)와 처음 차지한 파일
    for unit in units:
        if unit.error:
            name = unit.fqn or unit.path
            rows.append(LeftRow(KIND_CLASS, name, "unreadable", file=unit.path, ref=unit.error))
            continue
        fqn = unit.fqn
        if unit.path in conv:
            left[fqn] = LeftRow(KIND_CLASS, fqn, "converted", file=unit.path)
            for t in unit.types:
                owner.setdefault(f"{unit.package}.{t}", fqn)
            continue
        if fqn in active or fqn in left:
            first = active[fqn].path if fqn in active else left[fqn].file
            rows.append(LeftRow(KIND_CLASS, fqn, "duplicate", file=unit.path, ref=first))
            continue
        dest = f"{boot_module}/src/main/java/{unit.package.replace('.', '/')}/{PurePosixPath(unit.path).name}"
        low = dest.lower()
        if low in dest_of:
            rows.append(LeftRow(KIND_CLASS, fqn, "duplicate", file=unit.path, ref=dest_of[low]))
            continue
        dest_of[low] = unit.path
        for t in unit.types:
            owner.setdefault(f"{unit.package}.{t}", fqn)
        if low in taken_low:
            row = LeftRow(KIND_CLASS, fqn, "collision", file=unit.path, ref=dest)
            left[fqn] = row
            rows.append(row)
            continue
        active[fqn] = unit
    own_types = set(owner)
    own_pkgs = {fqn.rsplit(".", 1)[0] for fqn in own_types}
    by_pkg: dict[str, dict[str, str]] = {}
    for t, main in owner.items():
        pkg, simple = t.rsplit(".", 1)
        by_pkg.setdefault(pkg, {}).setdefault(simple, main)
    refs: dict[str, list[str]] = {}
    for fqn, unit in active.items():
        r = _references(unit, own_types, own_pkgs, by_pkg, fw)
        targets = sorted({owner.get(t, t) for t in r.own} - {fqn})
        refs[fqn] = targets
        if r.fw:
            row = LeftRow(KIND_CLASS, fqn, "uses-framework", file=unit.path, ref=r.fw)
            left[fqn] = row
            rows.append(row)
    # 보류한 클래스는 참조를 따라 빼기 전에 옮기지 않을 클래스로 둔다
    held: set[str] = set()
    for fqn, why in sorted(dict(withheld or {}).items()):
        if fqn in active and fqn not in left:
            row = LeftRow(KIND_CLASS, fqn, withheld_why(why), file=active[fqn].path)
            left[fqn] = row
            rows.append(row)
            held.add(fqn)
    # 옮기지 않은 클래스를 참조하는 클래스도 옮기지 않는다. 더 바뀌지 않을 때까지 반복한다
    users: dict[str, list[str]] = {}
    for src, targets in refs.items():
        for t in targets:
            users.setdefault(t, []).append(src)
    pending = sorted(left)
    while pending:
        nxt: list[str] = []
        for gone in pending:
            for user in sorted(users.get(gone, [])):
                if user in left or user not in active:
                    continue
                ref = next(t for t in refs[user] if t in left)
                row = LeftRow(KIND_CLASS, user, "refers-to-left", file=active[user].path, ref=ref)
                left[user] = row
                rows.append(row)
                nxt.append(user)
        pending = sorted(nxt)
    for fqn, unit in active.items():
        if fqn in left:
            continue
        dest = f"{boot_module}/src/main/java/{unit.package.replace('.', '/')}/{PurePosixPath(unit.path).name}"
        res.files.append(GeneratedFile(dest, unit.text))
        res.carried[fqn] = dest
        if unit.reencode:
            res.reencoded += 1
        mark = stereotype_of(unit)
        if mark:
            res.stereotyped[fqn] = mark
            res.scan_names[fqn] = scan_name(unit, mark)
    res.left = left
    # 찾은 폴더의 줄은 프로젝트 클래스로 받아들인 파일만 센다. 중복이나 읽지 못한 파일뿐인 폴더는 줄이 없다
    accepted = {active[fqn].path for fqn in res.carried}
    accepted |= {row.file for row in left.values() if row.why not in ("duplicate", "unreadable")}
    res.skipped.extend(plan.skipped(accepted))
    # 옮긴 클래스가 스캔으로 등록하는 이름은 결과에 있는 빈이다. 옮기지 않은 클래스의 이름으로 보지 않는다
    registered = {name for fqn in res.stereotyped for name in bean_names(active[fqn])}
    for fqn in sorted(left):
        if (left[fqn].why in ("uses-framework", "refers-to-left") or fqn in held) and fqn in active:
            for name in bean_names(active[fqn]):
                if name not in registered:
                    res.left_beans.setdefault(name, fqn)
    order = {"unreadable": 0, "duplicate": 1, "collision": 2, "uses-framework": 3, "refers-to-left": 4,
             "port-failed": 5}
    res.rows = sorted(res.rows + rows, key=lambda r: (order.get(r.why, 9), r.name, r.file))
    return res


# ---- 라이브러리 옮기기 -----------------------------------------------------------------------


def carry_libraries(tree: PomTree, *, match: Callable[[str, str], bool] | None = None,
                    generated: Iterable[str] = (), carry_rules: dict[str, Any] | None = None,
                    resolved_system: Iterable[str] = ()) -> tuple[list[LibraryDep], list[LeftRow]]:
    """원본 pom들의 의존성 가운데 결과 boot 모듈로 옮길 것을 반환한다. (옮길 의존성, 옮기지 않은 행)이다.
    트리의 모듈과 결과 pom이 이미 선언한 g:a는 행 없이 뺀다. 버전은 추정하지 않는다."""
    rules = carry_rules if carry_rules is not None else load_carry_rules()
    container = set(rules.get("container_artifacts") or [])
    unversioned = set(rules.get("unversioned_groups") or [])
    own = tree.modules()
    gen = set(generated)
    resolved_system = set(resolved_system)
    fam = tree_family(tree, match)
    deps: list[LibraryDep] = []
    rows: list[LeftRow] = []
    seen: set[str] = set()
    for pom in tree.broken:
        rows.append(LeftRow(KIND_LIBRARY, pom.path, "unreadable", file=pom.path, ref=pom.error))
    for pom in tree.poms:
        for d in pom.deps:
            g, a = tree.resolve(pom, d.group_id), tree.resolve(pom, d.artifact_id)
            if not g or not a:
                raw = f"{d.group_id}:{d.artifact_id}"
                if raw not in seen:
                    seen.add(raw)
                    rows.append(LeftRow(KIND_LIBRARY, raw, "unreadable", file=pom.path,
                                        ref="the groupId or artifactId cannot be resolved"))
                continue
            key = f"{g}:{a}"
            if key in seen:
                continue
            seen.add(key)
            scope = tree.resolve(pom, d.scope)
            if key in own or key in gen:
                continue
            why = ref = ""
            if fam is not None and fam(g, a):
                why, ref = "framework", fam.old_builds.get(key, "")
            elif key in container:
                why = "container"
            elif scope == "test":
                why = "test"
            elif scope == "system" and key not in resolved_system:
                why = "system"
            elif scope == "system":
                # 찾은 system jar는 다른 프로젝트 안 jar처럼 lib 폴더로 옮긴다. 의존성으로는 넣지 않는다
                continue
            if why:
                rows.append(LeftRow(KIND_LIBRARY, key, why, file=pom.path, ref=ref))
                continue
            version = ""
            if g not in unversioned:
                version = tree.resolve(pom, d.version) if d.version else tree.managed_version(pom, key)
            deps.append(LibraryDep(group_id=g, artifact_id=a, version=version, scope=scope,
                                   classifier=tree.resolve(pom, d.classifier), type=tree.resolve(pom, d.type),
                                   optional=d.optional,
                                   exclusions=d.exclusions, source=pom.path))
    return deps, rows


# ---- 프로젝트 안 jar 옮기기 -------------------------------------------------------------------


def bundled_candidates(src_root: Path, tree: PomTree) -> list[str]:
    """어떤 pom도 선언하지 않은 프로젝트 안 jar의 경로를 반환한다. 원본 루트 기준이고 경로 순서다.
    건너뛰는 폴더와 빌드 산출물은 보지 않는다. pom의 system 의존성이 가리키는 jar는 뺀다.

    The pipeline's own fallback for `analyze.bundled_jars`' candidate rule; a run passes the analysis' list
    (`ConvertOptions.bundled_jars`) instead."""
    from sbmig.core.workspace import is_build_output_path
    root = Path(src_root)
    system: set[str] = set()
    for pom in tree.poms:
        for d in pom.deps:
            if d.scope == "system" and d.system_path:
                raw = re.sub(r"^\$\{(?:project\.)?basedir\}/?", "", d.system_path.replace("\\", "/"))
                if "${" not in raw:
                    system.add(posixpath.normpath(f"{pom.dir}/{raw}" if pom.dir else raw))
    out = []
    for rel, path in _walk(root):
        if rel.lower().endswith(".jar") and _regular(path) and not is_build_output_path(rel, root) \
                and rel not in system:
            out.append(rel)
            if len(out) >= JAR_CAP:
                break
    return out


def system_jars(src_root: Path, tree: PomTree) -> tuple[dict[str, str], set[str]]:
    """pom의 system 의존성이 가리키는 jar를 원본 트리 안에서 찾는다.
    (g:a와 찾은 jar의 원본 경로, 찾지 못한 g:a)를 반환한다. 트리 밖이나 링크, 없는 파일은 찾지 못한 것이다.

    ``systemPath`` = ``${project.basedir}/…``, ``${basedir}/…`` or a plain relative path, against the declaring pom's
    folder; any other ``${…}``, an absolute path, a path leaving the tree, a link anywhere on the way or a missing /
    non-regular file is unresolved."""
    root = Path(src_root)
    try:
        real_root = root.resolve()
    except OSError:
        return {}, set()
    found: dict[str, str] = {}
    missing: set[str] = set()
    for pom in tree.poms:
        for d in pom.deps:
            if tree.resolve(pom, d.scope) != "system":
                continue
            key = f"{tree.resolve(pom, d.group_id)}:{tree.resolve(pom, d.artifact_id)}"
            raw = re.sub(r"^\$\{(?:project\.)?basedir\}/?", "", (d.system_path or "").replace("\\", "/"))
            rel = ""
            if raw and "${" not in raw and not raw.startswith("/") and not re.match(r"^[A-Za-z]:", raw):
                cand = posixpath.normpath(f"{pom.dir}/{raw}" if pom.dir else raw)
                if cand != ".." and not cand.startswith("../"):
                    rel = cand
            ok = False
            if rel:
                p = root / rel
                try:
                    parts = PurePosixPath(rel).parts
                    links = any((root.joinpath(*parts[:i + 1])).is_symlink() for i in range(len(parts)))
                    ok = (not links and _regular(p) and p.resolve().is_relative_to(real_root))
                except OSError:
                    ok = False
            if ok:
                found.setdefault(key, rel)
            else:
                missing.add(key)
    return found, missing


def carry_jars(src_root: Path, tree: PomTree, *, boot_module: str, candidates: Iterable[str],
               match: Callable[[str, str], bool] | None = None, taken: Iterable[str] = (),
               carry_rules: dict[str, Any] | None = None,
               framework_arts: list[tuple[str, str, str]] | None = None
               ) -> tuple[list[Any], dict[str, str], list[LeftRow]]:
    """어떤 pom도 선언하지 않은 프로젝트 안 jar를 결과 boot 모듈의 ``lib/``로 옮길 내용을 만든다.
    프레임워크 jar와 컨테이너 API jar는 옮기지 않고 행을 남긴다. 이름이 겹치면 뒤의 jar는 행이 된다.
    (쓸 파일, 원본 경로와 결과 경로, 행)을 반환한다. pom에는 선언하지 않는다."""
    from sbmig.fwconvert.carry import CarriedBytes
    rules = carry_rules if carry_rules is not None else load_carry_rules()
    container = set(rules.get("container_artifacts") or [])
    container_names = {c.split(":", 1)[1] for c in container if ":" in c}
    arts = list(framework_arts) if framework_arts is not None else framework_artifacts(tree, match)
    taken_low = {str(t).lower() for t in taken}
    root = Path(src_root)
    files: list[Any] = []
    moved: dict[str, str] = {}
    rows: list[LeftRow] = []
    used: dict[str, str] = {}
    for rel in sorted(dict.fromkeys(str(c).replace("\\", "/") for c in candidates)):
        path = root / rel
        name = PurePosixPath(rel).name
        if not _regular(path):
            continue
        data, err = _read_capped(path, JAR_MAX_BYTES)
        if data is None:
            rows.append(LeftRow(KIND_LIBRARY, rel, "unreadable", file=rel, ref=err))
            continue
        coords = _pom_properties(data)
        stem = re.sub(r"-\d[\w.\-]*$", "", name[:-4])
        why = ""
        if framework_jar(data, name, arts, match):
            why = "framework"
        elif coords & container or stem in container_names:
            why = "container"
        if why:
            rows.append(LeftRow(KIND_LIBRARY, rel, why, file=rel, ref=min(coords) if coords else ""))
            continue
        dest = f"{boot_module}/lib/{name}"
        if dest.lower() in used or dest.lower() in taken_low:
            rows.append(LeftRow(KIND_LIBRARY, rel, "collision", file=rel, ref=used.get(dest.lower(), dest)))
            continue
        used[dest.lower()] = rel
        files.append(CarriedBytes(dest, "", data=data))
        moved[rel] = dest
    return files, moved, rows


# ---- 진입점 -------------------------------------------------------------------------------


def carry_own(src_root: Path, *, boot_module: str, match: Callable[[str, str], bool] | None = None,
              prefixes: Iterable[str] = (), name: str = "", local_repo: Path | None = None,
              jar_bytes: Callable[[str, str, str], bytes | None] | None = None, converted: Iterable[str] = (),
              taken: Iterable[str] = (), generated_deps: Iterable[str] = (),
              carry_rules: dict[str, Any] | None = None,
              bundled: Iterable[str] | None = None,
              withheld: Mapping[str, str] | None = None,
              backup_words: Iterable[str] | None = None,
              jar_file: Callable[[str, str, str, str], Any] | None = None, framework_group: str = "",
              family_prefixes: Iterable[str] = (), jar_reads: JarReads | None = None
              ) -> tuple[OwnCarry, FrameworkTypes]:
    """원본의 클래스와 라이브러리를 옮길 내용을 만들어 ``(OwnCarry, FrameworkTypes)``로 반환한다.
    프레임워크 타입을 먼저 정하고, 클래스와 라이브러리를 차례로 판단한다. 파일은 쓰지 않는다.
    ``withheld``는 클래스 전체 이름과 이유다. 그 클래스는 옮기지 않고 그 이유로 남긴다.
    ``jar_file``은 ``framework_types``에 그대로 넘긴다.
    ``framework_group``은 프레임워크의 공식 groupId, ``family_prefixes``는 계열 이름의 앞부분이다.
    이름만 프레임워크 같은 라이브러리는 jar를 비교해 옛 빌드인지 먼저 확인하고, 모든 단계가 그 판단을 쓴다."""
    tree = PomTree(read_poms(src_root))
    found_system, _missing = system_jars(src_root, tree)
    fam = match = tree_family(tree, match, official=framework_group, prefixes=family_prefixes)
    if fam is not None:
        find_old_builds(fam, _declared(tree, managed=False), reads=jar_reads, local_repo=local_repo,
                        jar_bytes=jar_bytes, files={k: Path(src_root) / rel for k, rel in found_system.items()})
    fw = framework_types(src_root, tree, match=match, prefixes=prefixes, name=name, local_repo=local_repo,
                         jar_bytes=jar_bytes, jar_file=jar_file)
    own = carry_classes(src_root, tree, boot_module=boot_module, fw=fw, converted=converted, taken=taken,
                        withheld=withheld, backup_words=backup_words)
    # system 의존성이 프레임워크 아티팩트면 library:framework 행 하나만 남긴다. jar로 다시 판단하지 않는다
    found_system = {k: v for k, v in found_system.items() if fam is None or not fam(*k.split(":", 1))}
    deps, lib_rows = carry_libraries(tree, match=match, generated=generated_deps, carry_rules=carry_rules,
                                     resolved_system=found_system)
    own.deps = deps
    own.libraries = [d.key for d in deps]
    cands = list(bundled) if bundled is not None else bundled_candidates(src_root, tree)
    cands += [rel for rel in found_system.values() if rel not in cands]
    arts, _notes = transitive_artifacts(framework_artifacts(tree, match), match, local_repo)
    jar_files, own.jars, jar_rows = carry_jars(src_root, tree, boot_module=boot_module, candidates=cands,
                                               match=match, taken=taken, carry_rules=carry_rules,
                                               framework_arts=arts)
    own.files = own.files + jar_files
    own.rows = own.rows + lib_rows + jar_rows
    line = framework_skipped_line(fw)
    if line:
        own.skipped.append(line)
    own.skipped.extend(f"framework library: {n}" for n in fw.notes)
    if fam is not None:
        own.skipped.extend(f"framework library: {k}: looks like the framework, not confirmed ({why}); carried as it is"
                           for k, why in sorted(fam.doubts.items()) if k in own.libraries or k in found_system)
    return own, fw
