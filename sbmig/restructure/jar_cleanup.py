"""빌드가 저장소에서 받는 라이브러리와 같은 프로젝트 안 jar 파일을 골라, 지울 계획과 기록을 만드는 모듈.
Maven과 git은 실행하지 않는다. 단계의 순서와 빌드는 ``sbmig.loop.jar_cleanup_step``이 맡는다.

Contract "v2.1z-ex", part S. A removed file must satisfy: no artifact holds a copy of it; every deployable artifact (WAR
or Boot executable) that held the copy, or (for a file uploaded under `WEB-INF/lib/` nothing packaged) every deployable
built from its module or a module depending on it, holds the library in `WEB-INF/lib/` or `BOOT-INF/lib/`; in any other
case it is enough that a reactor module resolves the library. `plan` says for which files that can hold, `failed` says
for which files the rebuilt artifacts do not show it."""
from __future__ import annotations

import hashlib
import logging
import posixpath
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sbmig.analyze.packaged import ArtifactJars, JarEntry, maven_roots, module_of

from .bundled_jars import TRUSTED_SOURCES
from .pom_editor import PomEditError, PomEditor

log = logging.getLogger("sbmig.restructure.jar_cleanup")

# 지울 후보가 될 수 없는 jar의 이유 코드
NO_COORDINATES = "no-coordinates"
SYSTEM = "system"
NAMED_IN_POM = "named-in-pom"
WEB_CONTENT = "web-content"
NOT_RESTORABLE = "not-restorable"
# 후보였지만 남긴 jar의 이유 코드
NOT_RESOLVED = "not-resolved"
NOT_EDITABLE = "provided-not-editable"
NOT_CONFIRMED = "not-confirmed"
CONTENT_DIFFERS = "content-differs"
NAME_NOT_USUAL = "name-not-usual"
NOT_TRIED = "not-tried"
# 분석이 저장소의 jar와 내용을 비교해 좌표를 정한 출처. 파일 이름이 달라도 그 라이브러리다
PROVEN_SOURCES = ("name_lookup",)

LIB_DIRS = ("WEB-INF/lib/", "BOOT-INF/lib/")            # 컨테이너와 실행 파일이 라이브러리를 읽는 자리
PACKAGED_SCOPES = ("compile", "runtime")
JAR_TYPES = (None, "", "jar", "bundle", "ejb")          # jar 파일로 받는 의존성 종류
# 산출물 안의 라이브러리 폴더. provided를 따로 두는 lib-provided도 들어간다
_LIBRARY_DIR = re.compile(r"^(?:WEB-INF|BOOT-INF)/lib[^/]*/")
# 클래스패스에 있지만 웹으로도 서비스되는 폴더
STATIC_ROOTS = ("src/main/resources/static", "src/main/resources/public", "src/main/resources/META-INF/resources")


@dataclass
class JarFile:
    """트리에 있는 jar 파일 하나와 분석이 알아낸 좌표를 담는 클래스."""
    path: str                 # 지금 트리의 경로
    upload_path: str          # 올린 프로젝트의 경로. 찾지 못했으면 빈 값이다
    sha256: str
    size: int
    jar: Any                  # JarCoordinate
    module: str = ""          # 파일이 있는 모듈 폴더

    @property
    def ga(self) -> str:
        """믿을 수 있는 곳에서 읽은 ``groupId:artifactId``를 반환한다. 빈 문자열이면 좌표를 믿을 수 없는 jar다."""
        return self.jar.key if self.jar.source in TRUSTED_SOURCES else ""


@dataclass(frozen=True)
class Lib:
    """모듈의 의존성 트리에 나온 라이브러리 하나를 담는 클래스."""
    ga: str
    version: str
    scope: str
    classifier: str = ""
    kind: str = ""            # jar가 아닌 의존성 종류. jar면 빈 값이다
    carrier: str = ""         # 이 라이브러리를 가져온 직접 의존성의 g:a. 모듈이 직접 선언했으면 빈 값이다


@dataclass
class ModuleLibs:
    """모듈 하나에서 Maven이 받는 라이브러리를 담는 클래스."""
    pom: str
    key: str                  # 모듈 자신의 g:a
    libs: list[Lib] = field(default_factory=list)

    @property
    def dir(self) -> str:
        """모듈 폴더를 반환한다. 루트 모듈은 빈 문자열이다."""
        return posixpath.dirname(self.pom)


@dataclass(frozen=True)
class ScopeEdit:
    """모듈 pom의 의존성 선언 하나에서 scope를 어떻게 고칠지 담는 클래스."""
    pom: str
    ga: str                   # 풀어 쓴 g:a
    classifier: str = ""
    scope: str = ""           # 새로 쓸 scope. 빈 값이면 <scope>를 지운다


@dataclass
class Planned:
    """지울 jar 파일 하나와, 지운 뒤 확인할 것을 담는 클래스."""
    file: JarFile
    lib: Lib
    needs: list[str] = field(default_factory=list)      # 라이브러리가 들어 있어야 하는 산출물. 없으면 받기만 하면 된다
    edits: tuple[ScopeEdit, ...] = ()
    version: str = ""         # 다시 만든 산출물에서 읽은 버전
    artifacts: list[str] = field(default_factory=list)  # 다시 만든 산출물 가운데 라이브러리가 든 것


@dataclass
class Plan:
    """지울 파일과 남길 파일을 담는 클래스."""
    rows: list[Planned] = field(default_factory=list)
    kept: list[dict[str, str]] = field(default_factory=list)


def kept_row(file: JarFile, why: str) -> dict[str, str]:
    """남긴 파일 하나의 기록을 만든다."""
    return {"path": file.path, "ga": file.ga, "why": why}


# ------------------------------------------------------------------ 후보
def find_files(root: Path, tree_jars: Iterable[str], listed: Iterable[Any], upload_of: Callable[[str, str], str],
               module_dirs: set[str]) -> list[JarFile]:
    """분석이 찾은 동봉 jar(``listed``)를 지금 트리에서 찾아 경로순으로 반환한다.
    파일은 옮겨졌을 수 있어 내용으로 찾는다. 같은 내용의 사본이 여럿이면 모두 넣는다.
    ``upload_of(경로, 분석이 적은 경로)``는 올린 프로젝트의 자리를 알려 준다."""
    by_sha: dict[str, Any] = {}
    by_path: dict[str, Any] = {}
    for j in listed:
        if j.sha1:
            by_sha.setdefault(j.sha1.lower(), j)
        else:
            by_path[j.path] = j
    out: list[JarFile] = []
    for rel in sorted(set(tree_jars)):
        p = Path(root) / rel
        try:
            if not p.is_file():
                continue
            data = p.read_bytes()
        except OSError as e:
            log.debug("jar clean-up: %s not read: %s", rel, e)
            continue
        jar = by_sha.get(hashlib.sha1(data).hexdigest()) or by_path.get(rel)
        if jar is not None:
            out.append(JarFile(rel, upload_of(rel, jar.path), hashlib.sha256(data).hexdigest(), len(data), jar,
                               module_of(rel, module_dirs) or ""))
    return out


@dataclass(frozen=True)
class Copy:
    """트리에 있는 jar 파일 하나의 자리와 내용 해시를 담는 클래스. 산출물 안의 사본이 어느 파일의 것인지 정할 때 쓴다."""
    path: str
    module: str
    sha256: str


def tree_copies(root: Path, tree_jars: Iterable[str], module_dirs: set[str]) -> list[Copy]:
    """트리의 모든 jar 파일의 자리와 해시를 반환한다. 분석이 나열하지 않은 jar도 넣는다. 읽지 못한 파일은 뺀다."""
    out: list[Copy] = []
    for rel in sorted(set(tree_jars)):
        try:
            sha = hashlib.sha256((Path(root) / rel).read_bytes()).hexdigest()
        except OSError as e:
            log.debug("jar clean-up: %s not read: %s", rel, e)
            continue
        out.append(Copy(rel, module_of(rel, module_dirs) or "", sha))
    return out


def web_roots(root: Path, poms: Iterable[str], paths: Iterable[str]) -> set[str]:
    """웹으로 서비스되는 폴더를 모아 반환한다. ``WEB-INF``의 바로 위 폴더, pom이 정한 웹 루트, 정적 파일 폴더다.
    ``paths``에는 올린 프로젝트와 지금 트리의 파일 경로를 함께 넣는다."""
    out: set[str] = set()
    for p in paths:
        parts = p.split("/")
        if "WEB-INF" in parts[:-1]:
            out.add("/".join(parts[:parts.index("WEB-INF")]))
    for pom in poms:
        base = posixpath.dirname(pom)
        out |= {d for d, role, _prefix in maven_roots(root, pom) if role == "web"}
        out |= {posixpath.join(base, s) for s in STATIC_ROOTS}
    return out


def _served(path: str, roots: set[str]) -> bool:
    """경로가 웹 루트 아래에 있고 ``WEB-INF`` 안이 아니면 True를 반환한다."""
    parts = path.split("/")
    if not path or "WEB-INF" in parts[:-1]:
        return False
    return any(not r or path.startswith(r + "/") for r in roots)


_COMMENT_RE = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>", re.DOTALL)


def _without_comments(text: str) -> str:
    """pom 글에서 XML 주석을 뺀 글을 반환한다. 주석처럼 보여도 CDATA 안에 있으면 값이므로 남긴다."""
    return _COMMENT_RE.sub(lambda m: " " if m.group(0).startswith("<!--") else m.group(0), text)


def never_reason(file: JarFile, *, system: set[str], pom_texts: Iterable[str], roots: set[str],
                 restorable: bool) -> str:
    """지울 후보가 될 수 없는 이유 코드를 반환한다. 빈 문자열이면 후보다.
    pom의 주석에만 나오는 파일 이름은 빌드가 쓰지 않으므로 이유가 되지 않는다.
    Windows처럼 대소문자를 가리지 않는 디스크에서는 pom이 다른 표기로 적어도 같은 파일이라 대소문자를 무시하고 비교한다."""
    name = posixpath.basename(file.path).casefold()
    if file.path.casefold() in {p.casefold() for p in system}:
        return SYSTEM
    if not file.ga:
        return NO_COORDINATES
    if any(name in _without_comments(t).casefold() for t in pom_texts):
        return NAMED_IN_POM
    if _served(file.path, roots) or _served(file.upload_path, roots):
        return WEB_CONTENT
    return "" if restorable else NOT_RESTORABLE


# ------------------------------------------------------------------ Maven이 받는 라이브러리
def module_libs(roots: Iterable[Any], key_of: Mapping[str, str]) -> dict[str, ModuleLibs]:
    """의존성 트리(``deptree.TreeNode``의 루트 목록)를 모듈 폴더마다의 라이브러리 목록으로 바꾼다.
    ``key_of``는 pom마다의 g:a다. 두 pom의 g:a가 같으면 어느 쪽의 트리인지 몰라서 둘 다 뺀다."""
    pom_of: dict[str, list[str]] = {}
    for pom, key in key_of.items():
        pom_of.setdefault(key, []).append(pom)
    out: dict[str, ModuleLibs] = {}
    for root in roots:
        poms = pom_of.get(root.gav.key, [])
        if len(poms) != 1 or posixpath.dirname(poms[0]) in out:
            continue
        ml = ModuleLibs(poms[0], root.gav.key)
        for direct in root.children:
            for node in direct.walk():
                if not node.omitted:
                    ml.libs.append(Lib(node.gav.key, node.gav.version or "", node.scope or "",
                                       node.gav.classifier or "",
                                       "" if node.gav.type in JAR_TYPES else str(node.gav.type),
                                       "" if node is direct else direct.gav.key))
        out[ml.dir] = ml
    return out


def _name_tail(file: JarFile) -> str:
    """파일 이름에서 ``<artifactId>-<version>-`` 뒤에 붙은 말(classifier일 수 있다)을 반환한다. 없으면 빈 문자열이다."""
    stem = posixpath.basename(file.path)[:-4]
    head = f"{file.jar.artifact_id}-{file.jar.version}-"
    return stem[len(head):] if file.jar.version and stem.startswith(head) else ""


def not_the_artifact(file: JarFile, local: LocalJars) -> str:
    """파일이 자기 좌표의 라이브러리 그대로라고 볼 수 없으면 그 이유 코드를 반환한다. 빈 문자열이면 그대로다.
    로컬 저장소에 같은 좌표와 버전의 jar가 있으면 바이트를 비교한다. 다르면 고친 jar이거나 이름을 바꾼 classifier jar다.
    없으면 분석이 내용으로 확인했거나 파일 이름이 저장소의 이름과 같을 때만 그대로라고 본다."""
    a, v, tail = file.jar.artifact_id, file.jar.version or "", _name_tail(file)
    repo_sha = local.sha(file.ga, v, tail)
    if repo_sha:
        return "" if repo_sha == file.sha256 else CONTENT_DIFFERS
    stem = posixpath.basename(file.path)[:-4]
    usual = tail or stem == a or (v and stem == f"{a}-{v}")
    return "" if usual or file.jar.source in PROVEN_SOURCES else NAME_NOT_USUAL


def _lib_of(ml: ModuleLibs | None, file: JarFile) -> Lib | None:
    """모듈이 받는 라이브러리 가운데 파일과 같은 것을 찾는다. classifier도 같아야 한다. None이면 받지 않는 것이다."""
    tail = _name_tail(file)
    found = [x for x in ml.libs if x.ga == file.ga and not x.kind and x.classifier == tail
             and x.scope in (*PACKAGED_SCOPES, "provided")] if ml is not None else []
    return found[0] if found else None


# ------------------------------------------------------------------ 산출물 안의 라이브러리
class LocalJars:
    """로컬 Maven 저장소에 있는 jar의 sha256을 알려 주는 클래스. 같은 파일은 한 번만 읽는다."""

    def __init__(self, repo: Path | None):
        self.repo = Path(repo) if repo else None
        self._sha: dict[tuple[str, str, str], str] = {}

    def sha(self, ga: str, version: str, classifier: str = "") -> str:
        """그 좌표의 jar 파일의 sha256을 반환한다. 빈 문자열이면 로컬 저장소에 파일이 없는 것이다."""
        key = (ga, version, classifier)
        if key not in self._sha:
            self._sha[key] = ""
            g, _, a = ga.partition(":")
            if self.repo is not None and g and a and version and not {"/", "\\"} & set(g + a + version + classifier):
                name = f"{a}-{version}" + (f"-{classifier}" if classifier else "") + ".jar"
                try:
                    data = (self.repo / g.replace(".", "/") / a / version / name).read_bytes()
                    self._sha[key] = hashlib.sha256(data).hexdigest()
                except OSError:
                    pass
        return self._sha[key]


def _in_lib(entry: JarEntry) -> bool:
    return any(entry.path.startswith(d) and "/" not in entry.path[len(d):] for d in LIB_DIRS)


def library_version(entry: JarEntry, lib: Lib, local: LocalJars, bundled: set[str]) -> str | None:
    """산출물 안의 jar가 저장소에서 받은 ``lib``이면 그 버전을 반환한다. 다른 jar면 None이다.
    ``bundled``는 프로젝트 안 jar 파일들의 sha256이다. 빌드가 받는 바로 그 버전의 jar가 아니면 그 사본은 세지 않는다."""
    repo_sha = local.sha(lib.ga, lib.version, lib.classifier)
    if entry.sha256 and entry.sha256 == repo_sha:
        return lib.version
    if not entry.sha256 or entry.sha256 in bundled:
        return None
    a = lib.ga.partition(":")[2]
    tail = (f"-{lib.classifier}" if lib.classifier else "") + ".jar"
    name = posixpath.basename(entry.path)
    m = re.match(rf"^(?:.*-)?{re.escape(a)}-(\d.*?){re.escape(tail)}$", name)
    named = m.group(1) if m else ""
    if named and entry.sha256 == local.sha(lib.ga, named, lib.classifier):
        return named
    if entry.keys == (lib.ga,) and (named or not lib.classifier):
        return named or lib.version
    # 로컬 저장소에서 파일을 찾지 못한 경우에만 이름으로 정한다
    return lib.version if not repo_sha and name == f"{a}-{lib.version}{tail}" else None


def _is_copy(entry: JarEntry, file: JarFile) -> bool:
    """산출물 안의 jar가 그 파일의 사본이면 True를 반환한다. 내용을 읽지 못했으면 크기가 같을 때 사본으로 본다."""
    return entry.sha256 == file.sha256 if entry.sha256 else entry.size == file.size


def _belongs(art: ArtifactJars, file: JarFile, copies: Iterable[Copy]) -> bool:
    """산출물 안의 사본을 ``file``의 사본으로 볼지 정한다. 산출물을 만든 모듈에 바이트가 같은 다른 jar 파일이 있으면
    그 파일의 사본이다. 두 파일이 같은 모듈에 있으면 어느 쪽인지 알 수 없어서 둘 다의 사본으로 본다."""
    return art.module == file.module or not any(
        c.sha256 == file.sha256 and c.path != file.path and c.module == art.module for c in copies)


def _holds(art: ArtifactJars, lib: Lib, local: LocalJars, bundled: set[str]) -> str | None:
    """산출물의 라이브러리 폴더에 ``lib``이 있으면 그 버전을 반환한다. 없으면 None이다."""
    return next((v for e in art.jars if _in_lib(e)
                 if (v := library_version(e, lib, local, bundled)) is not None), None)


# ------------------------------------------------------------------ provided를 준 선언
def _expand(text: str | None, props: Mapping[str, str]) -> str:
    cur = (text or "").strip()
    for _ in range(5):
        new = re.sub(r"\$\{([^}]+)\}", lambda m: props.get(m.group(1), m.group(0)), cur)
        if new == cur:
            break
        cur = new
    return cur


def _chain_props(eds: Sequence[PomEditor]) -> dict[str, str]:
    """부모 체인의 속성을 합쳐 반환한다. 가까운 pom의 값이 우선한다."""
    props: dict[str, str] = {}
    for ed in reversed(eds):
        props.update({k: v or "" for k, v in ed.properties().items()})
    gid, ver = eds[0].effective_group_id() or "", eds[0].effective_version() or ""
    for prefix in ("project.", "pom.", ""):
        props.setdefault(f"{prefix}groupId", gid)
        props.setdefault(f"{prefix}version", ver)
    parent = eds[0].get_parent()
    if parent is not None:
        props.setdefault("project.parent.groupId", parent.group_id or "")
        props.setdefault("project.parent.version", parent.version or "")
    return props


def _matches(ed: PomEditor, els: Iterable[Any], ga: str, classifier: str, props: Mapping[str, str]) -> list[Any]:
    return [el for el in els
            if f"{_expand(ed.text_of(el, 'groupId'), props)}:{_expand(ed.text_of(el, 'artifactId'), props)}" == ga
            and _expand(ed.text_of(el, "classifier"), props) == classifier
            and _expand(ed.text_of(el, "type"), props) in JAR_TYPES]


def find_scope(root: Path, chain: Sequence[str], ga: str, classifier: str = "") -> ScopeEdit | None:
    """모듈이 ``ga``를 ``provided``가 아니게 받도록 모듈 pom의 의존성 선언을 어떻게 고칠지 정한다.
    ``chain``은 [모듈 pom, 부모, ...]이고 프로젝트 안의 pom만 담는다. 관리 항목과 부모 pom은 다른 모듈도 쓰므로 고치지 않는다.
    선언에 적힌 ``provided``는 지운다. 관리 항목 때문에 다시 ``provided``가 되면 ``compile``을 적는다.
    None이면 고칠 수 없는 것이다. 모듈 pom에 선언이 없거나 두 번 있을 때, 프로필 안에도 있을 때, scope를 풀지 못할 때다."""
    try:
        eds = [PomEditor(Path(root) / pom) for pom in chain]
    except PomEditError as e:
        log.debug("jar clean-up: the poms of %s not read: %s", chain[:1], e)
        return None
    if not eds:
        return None
    props = _chain_props(eds)
    managed = ""
    for ed in reversed(eds):
        for prof in ed.children(ed.child(ed.root, "profiles"), "profile"):
            els = [*ed.children(ed.find_in(prof, "dependencies"), "dependency"),
                   *ed.children(ed.find_in(prof, "dependencyManagement/dependencies"), "dependency")]
            if _matches(ed, els, ga, classifier, props):
                return None
        for el in _matches(ed, ed.dependency_elements(True), ga, classifier, props):
            managed = _expand(ed.text_of(el, "scope"), props)      # 가까운 pom의 관리 항목이 이긴다
    own = _matches(eds[0], eds[0].dependency_elements(False), ga, classifier, props)
    scope = _expand(eds[0].text_of(own[0], "scope"), props) if len(own) == 1 else "?"
    if scope not in ("", "provided"):
        return None
    # 선언에 scope가 없는데 provided로 받으면, 프로젝트 안이든 밖이든 관리 항목이 그렇게 정한 것이다
    return ScopeEdit(chain[0], ga, classifier, "compile" if managed == "provided" or not scope else "")


def _managed_provided(root: Path, chain: Sequence[str], ga: str, classifier: str) -> bool:
    """프로젝트 안의 가장 가까운 관리 항목이 ``ga``를 ``provided``로 정했으면 True를 반환한다. 읽지 못해도 True다."""
    try:
        eds = [PomEditor(Path(root) / pom) for pom in chain]
    except PomEditError as e:
        log.debug("jar clean-up: the poms of %s not read: %s", chain[:1], e)
        return True
    props = _chain_props(eds) if eds else {}
    for ed in eds:
        if hits := _matches(ed, ed.dependency_elements(True), ga, classifier, props):
            return _expand(ed.text_of(hits[-1], "scope"), props) == "provided"
    return False


def apply_scope_edits(root: Path, edits: Iterable[ScopeEdit], chain_of: Callable[[str], Sequence[str]]) -> list[str]:
    """모듈 pom의 선언마다 scope를 지우거나 새로 쓰고 바꾼 pom 경로를 반환한다.
    선언을 다시 찾지 못하면 PomEditError를 던진다. 호출한 쪽이 모두 되돌린다."""
    changed: list[str] = []
    for e in sorted(set(edits), key=lambda x: (x.pom, x.ga, x.classifier)):
        props = _chain_props([PomEditor(Path(root) / p) for p in chain_of(e.pom)])
        ed = PomEditor(Path(root) / e.pom)
        hits = _matches(ed, ed.dependency_elements(False), e.ga, e.classifier, props)
        scope = ed.child(hits[0], "scope") if len(hits) == 1 else None
        if len(hits) != 1 or (scope is None and not e.scope):
            raise PomEditError(f"{e.pom}: the declaration of {e.ga} was not found again")
        if e.scope:
            ed.set_child_text(hits[0], "scope", e.scope)
        else:
            ed.remove_node(scope)
        ed.save()
        if e.pom not in changed:
            changed.append(e.pom)
    return changed


# ------------------------------------------------------------------ 계획
def _container_api(jar: Any) -> bool:
    """컨테이너가 제공하는 API의 jar면 True를 반환한다. 이런 라이브러리의 ``provided``는 지우지 않는다."""
    from sbmig.analyze.jar_coords import is_container_api, provided_scope
    return provided_scope(jar.group_id, jar.artifact_id) or is_container_api(jar.provides or jar.packages) \
        or (jar.scope or "") == "provided"


class _Planner:
    """파일마다 원칙을 지킬 수 있는지 정하는 클래스. ``plan``이 만들어 쓴다."""

    def __init__(self, root: Path, libs: Mapping[str, ModuleLibs], artifacts: Sequence[ArtifactJars],
                 chain_of: Callable[[str], Sequence[str]], local: LocalJars, bundled: set[str], copies: Sequence[Copy]):
        self.root, self.libs, self.artifacts, self.chain_of = root, dict(libs), list(artifacts), chain_of
        self.local, self.bundled, self.copies = local, bundled, list(copies)
        self.dir_of = {m.key: d for d, m in self.libs.items()}

    def _uses(self, module: str) -> list[str]:
        """모듈이 함께 패키징하는 프로젝트 안 모듈 폴더를 반환한다."""
        ml = self.libs.get(module)
        return list(dict.fromkeys(self.dir_of[x.ga] for x in (ml.libs if ml else [])
                                  if x.ga in self.dir_of and x.scope in PACKAGED_SCOPES))

    def needs(self, file: JarFile) -> list[ArtifactJars]:
        """라이브러리가 들어 있어야 하는 산출물을 반환한다. 빈 목록이면 어느 모듈이든 받기만 하면 된다."""
        holders = [a for a in self.artifacts if any(_is_copy(e, file) for e in a.jars)
                   and _belongs(a, file, self.copies)]
        if holders:
            return [a for a in holders if a.deployable]
        if "/WEB-INF/lib/" not in f"/{file.upload_path}":
            return []
        deployables = [a for a in self.artifacts if a.deployable]
        # 모듈로 가려지지 않으면 배포하는 산출물 모두에 들어 있어야 한다
        return [a for a in deployables if a.module == file.module or file.module in self._uses(a.module)] or deployables

    def _edit(self, module: str, lib: Lib) -> ScopeEdit | tuple[str, str] | None:
        """모듈에서 ``provided``를 없앨 방법을 정한다. 모듈 pom의 선언을 고치거나, 그 라이브러리를 가져온 직접 의존성을
        따라간다. 따라갈 때는 (모듈 pom, 직접 의존성의 g:a)다. None이면 없앨 수 없는 것이다."""
        pom = self.libs[module].pom
        chain = self.chain_of(pom)
        if not lib.carrier:
            return find_scope(self.root, chain, lib.ga, lib.classifier)
        carrier = next((x for x in self.libs[module].libs if x.ga == lib.carrier and not x.carrier), None)
        if carrier is None or carrier.scope != "provided" or _managed_provided(self.root, chain, lib.ga, lib.classifier):
            return None
        return pom, lib.carrier

    def judge(self, file: JarFile) -> tuple[str, Lib | None, list[str], list[ScopeEdit | tuple[str, str]]]:
        """(남길 이유, 라이브러리, 산출물, 필요한 scope 수정)을 반환한다. 이유가 빈 문자열이면 지울 수 있다."""
        none: tuple[Lib | None, list[str], list[Any]] = (None, [], [])
        if file.ga in self.dir_of:
            return NOT_RESOLVED, *none                       # 프로젝트가 직접 만드는 모듈이다
        needs = self.needs(file)
        if not needs:
            mine = _lib_of(self.libs.get(file.module), file)
            lib = mine or next((x for d in sorted(self.libs) if (x := _lib_of(self.libs[d], file)) is not None), None)
            if lib is None:
                return NOT_RESOLVED, *none
            why = not_the_artifact(file, self.local)
            return (why, *none) if why else ("", lib, [], [])
        found: list[tuple[ArtifactJars, str, Lib]] = []      # 산출물, 라이브러리를 받는 모듈, 라이브러리
        for art in needs:
            where, lib = art.module, _lib_of(self.libs.get(art.module), file)
            if lib is None:
                uses = sorted(self._uses(art.module), key=lambda d: d != file.module)
                for d in uses:
                    if (lib := _lib_of(self.libs[d], file)) is not None:
                        where = d
                        break
                if lib is None or lib.scope != "provided":
                    return NOT_RESOLVED, *none
            found.append((art, where, lib))
        if why := not_the_artifact(file, self.local):
            return why, *none
        edits: list[ScopeEdit | tuple[str, str]] = []
        for art, where, lib in found:
            if lib.scope != "provided":
                continue
            # Boot 실행 jar는 provided도 BOOT-INF/lib에 넣는다. 이미 들어 있으면 고칠 것이 없다
            boot = [e for e in art.jars if e.path.startswith("BOOT-INF/lib/")]
            others = [e for e in art.jars if not _is_copy(e, file)]
            if any(_holds(ArtifactJars(art.artifact, art.module, True, es), lib, self.local, self.bundled) is not None
                   for es in (boot, others)):
                continue
            edit = None if _container_api(file.jar) else self._edit(where, lib)
            if edit is None:
                return NOT_EDITABLE, *none
            if edit not in edits:
                edits.append(edit)
        # 기록은 고친 pom을 하나만 말한다. 두 모듈의 pom을 고쳐야 하는 파일은 남긴다
        if len(edits) > 1:
            return NOT_EDITABLE, *none
        return "", found[0][2], [a.artifact for a in needs], edits


def plan(files: Sequence[JarFile], kept: Iterable[dict[str, str]], *, root: Path, libs: Mapping[str, ModuleLibs],
         artifacts: Sequence[ArtifactJars], chain_of: Callable[[str], Sequence[str]], local: LocalJars,
         bundled: set[str], copies: Sequence[Copy]) -> Plan:
    """후보마다 지울지 남길지 정한다. 파일은 바꾸지 않는다.
    ``files``는 후보, ``kept``는 후보가 아닌 파일의 기록, ``libs``는 모듈마다 받는 라이브러리, ``artifacts``는 지금
    산출물, ``chain_of``는 pom의 프로젝트 안 부모 체인, ``bundled``는 프로젝트 안 jar 파일들의 sha256,
    ``copies``는 트리에 있는 모든 jar 파일이다."""
    out = Plan(kept=list(kept))
    planner = _Planner(Path(root), libs, artifacts, chain_of, local, bundled, copies)
    ready: list[tuple[JarFile, Lib, list[str], list[ScopeEdit | tuple[str, str]]]] = []
    for f in files:
        why, lib, needs, edits = planner.judge(f)
        if why or lib is None:
            out.kept.append(kept_row(f, why or NOT_RESOLVED))
        else:
            ready.append((f, lib, needs, edits))
    # 직접 의존성을 따라 provided가 된 라이브러리는, 같은 pom에서 그 의존성을 이미 고치기로 했을 때만 함께 지운다
    made = {(e.pom, e.ga): e for _f, _l, _n, edits in ready for e in edits if isinstance(e, ScopeEdit)}
    for f, lib, needs, edits in ready:
        done = [e if isinstance(e, ScopeEdit) else made.get(e) for e in edits]
        if None in done:
            out.kept.append(kept_row(f, NOT_EDITABLE))
        else:
            out.rows.append(Planned(f, lib, needs, tuple(e for e in done if e is not None), lib.version))
    return out


def with_shared_edits(back: Sequence[Planned], rows: Sequence[Planned]) -> list[Planned]:
    """되돌릴 파일(``back``)과 같은 scope 수정에 기대는 파일을 모두 더해 반환한다. 수정이 돌아가면 함께 확인되지 않는다."""
    out = list(back)
    while True:
        gone = {e for r in out for e in r.edits}
        more = [r for r in rows if not any(r is x for x in out) and gone & set(r.edits)]
        if not more:
            return out
        out += more


# ------------------------------------------------------------------ 확인
def failed(rows: Sequence[Planned], artifacts: Sequence[ArtifactJars], local: LocalJars,
           bundled: set[str], copies: Sequence[Copy]) -> list[Planned]:
    """다시 만든 산출물에서 원칙이 지켜지지 않은 파일을 반환한다. 빈 목록이면 모두 확인된 것이다.
    확인된 파일에는 라이브러리가 든 산출물과 실제로 든 버전을 적는다. ``copies``는 지우기 전 트리의 jar 파일이다."""
    by_name = {a.artifact: a for a in artifacts}
    bad: list[Planned] = []
    for r in rows:
        # 파일이 저장소의 jar와 바이트까지 같으면 라이브러리 자신이 사본으로 보인다. 산출물마다 하나는 라이브러리다
        same = r.file.sha256 == local.sha(r.lib.ga, r.lib.version, r.lib.classifier)
        left = [sum(1 for e in a.jars if _is_copy(e, r.file)) for a in artifacts if _belongs(a, r.file, copies)]
        held = {a.artifact: v for a in artifacts if a.deployable
                if (v := _holds(a, r.lib, local, bundled)) is not None}
        if any(n > (1 if same else 0) for n in left) or any(n not in by_name or n not in held for n in r.needs):
            bad.append(r)
            continue
        r.artifacts = list(r.needs) or sorted(held)
        r.version = next((held[n] for n in r.artifacts), "") or r.lib.version
    return bad


def _library_paths(art: ArtifactJars) -> frozenset[str]:
    """산출물의 라이브러리 폴더에 든 jar의 경로를 반환한다."""
    return frozenset(e.path for e in art.jars if _LIBRARY_DIR.match(e.path))


def changed_elsewhere(rows: Sequence[Planned], before: Iterable[ArtifactJars],
                      after: Iterable[ArtifactJars]) -> tuple[list[str], list[Planned]]:
    """지운 파일 때문에 달라지면 안 되는데 달라진 산출물과, 그래서 되돌릴 파일을 반환한다. 둘 다 비면 그대로다.
    - 어느 파일의 ``needs``에도 없는 산출물은 라이브러리 폴더에 든 jar의 경로가 전과 같아야 한다
    - 파일의 사본이 들어 있던 산출물은, 그 산출물을 ``needs``에 넣은 같은 내용의 파일이 없으면 사본을 잃지 않아야 한다
    사본을 잃게 한 파일과 scope를 고친 파일을 되돌린다. 어느 파일 때문인지 알 수 없는 변화가 있으면 모두 되돌린다."""
    needed = {n for r in rows for n in r.needs}
    old = {a.artifact: a for a in before if a.deployable}
    new = {a.artifact: a for a in after if a.deployable}
    names: set[str] = set()
    back: list[Planned] = []

    def count(art: ArtifactJars | None, r: Planned) -> int:
        return sum(1 for e in art.jars if _is_copy(e, r.file)) if art is not None else 0

    edited = [r for r in rows if r.edits]
    for name in sorted({*old, *new}):
        a, b = old.get(name), new.get(name)
        checked = {r.file.sha256 for r in rows if name in r.needs}      # 이 산출물은 ``failed``가 확인하는 파일
        lost = [r for r in rows if r.file.sha256 not in checked and count(b, r) < count(a, r)]
        differs = name not in needed and (a is None or b is None or _library_paths(a) != _library_paths(b))
        if lost or differs:
            names.add(name)
            back += [*lost, *(edited if differs else [])] or list(rows)
    return sorted(names), [r for r in rows if any(r is x for x in back)]


# ------------------------------------------------------------------ 기록
def record(state: str, why: str = "", removed: Iterable[Planned] = (),
           kept: Iterable[dict[str, str]] = (), not_restored: Iterable[str] | None = None) -> dict[str, Any]:
    """``logs/removed-jars.json``과 ``RunReport.removed_jars``에 넣는 기록을 만든다. 같은 파일은 한 번만 넣는다.
    ``not_restored``는 되돌리지 못한 파일과 pom의 경로다. None이면 그 상태가 아니라서 키도 넣지 않는다."""
    rows = [{"path": r.file.path, "upload_path": r.file.upload_path, "ga": r.file.ga,
             "file_version": r.file.jar.version or "", "version": r.version, "module": r.file.module,
             "artifacts": list(r.artifacts), "scope_edit": r.edits[0].pom if r.edits else ""} for r in removed]
    seen: dict[str, dict[str, str]] = {}
    for k in kept:
        seen[k["path"]] = dict(k)
    return {"state": state, "why": why, "removed": sorted(rows, key=lambda x: x["path"]),
            "kept": [seen[p] for p in sorted(seen)],
            **({} if not_restored is None else {"not_restored": sorted(not_restored)})}
