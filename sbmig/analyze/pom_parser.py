"""프로젝트 안의 pom.xml을 읽어서 모듈, 의존성, Java / Boot / Spring 버전을 뽑는 모듈.
네트워크나 mvn은 쓰지 않는다.

No network, no mvn; poms with or without the Maven namespace read the same. ``analyze_project`` calls
:func:`parse_poms`, then :func:`module_order`; the aggregator plan, advisory checks, the structure review
and the handover report use it too. Parents outside the project (the company ``base-parent``) and imported
BOMs are not read, so values that come from them are unknown here. A broken pom is skipped with a warning,
never raised.

Two passes:
1. parse every pom.xml into a `_RawPom` (own coordinates, parent, properties, deps, depMgmt, plugins, modules);
2. link the in-repo parent chain (relativePath + GAV, then GAV against all repo poms), compute effective
   properties (parent chain + own + well-known project.* keys), interpolate `${prop}` and fill dependency
   versions from the effective dependencyManagement, then derive java / Boot / Spring versions.
"""
from __future__ import annotations

import codecs
import logging
import posixpath
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional, Protocol

from sbmig.core.models import GAV, PluginInfo, PomInfo
from sbmig.core.workspace import DEFAULT_ENCODING_CANDIDATES, is_build_output_path

log = logging.getLogger("sbmig.analyze")

SKIP_DIR_PARTS = {"node_modules", ".git", ".idea", ".svn"}     # pom 옆의 `target/`도 따로 건너뛴다
BOOT_GROUP = "org.springframework.boot"
BOOT_PARENTS = {"spring-boot-starter-parent", "spring-boot-parent"}
SPRING_CORE_ARTIFACTS = ("spring-core", "spring-context", "spring-webmvc", "spring-web", "spring-beans")
COMPILER_PLUGIN = "maven-compiler-plugin"
_PROP_RE = re.compile(r"\$\{([^}]+)\}")


class WorkspaceView(Protocol):
    """분석기가 ``Workspace``에서 쓰는 기능(root, glob, read, pom_files)만 정한 프로토콜.
    실행 작업공간과 PathView 모두 이 형태를 따른다."""
    root: Any

    def glob(self, pattern: str) -> list[str]: ...
    def read(self, rel: Any, encoding: str = "utf-8") -> str: ...
    def pom_files(self) -> list[str]: ...


# ---------------------------------------------------------------------------
# 보조 함수
# ---------------------------------------------------------------------------
def is_skipped_path(rel: str) -> bool:
    """분석에서 뺄 경로면 True를 반환한다.
    node_modules, .git, .idea, .svn, 빌드 출력(``target/``), ``src/test/resources``가 대상이다.
    ``src/test/resources``는 그 안의 테스트용 pom을 모듈로 보지 않으려고 뺀다."""
    parts = rel.replace("\\", "/").split("/")
    if any(p in SKIP_DIR_PARTS for p in parts) or is_build_output_path(rel):
        return True
    return "src/test/resources" in rel.replace("\\", "/")


def _local(tag: Any) -> str:
    """``{네임스페이스}이름``에서 이름만 반환한다. 네임스페이스가 없는 pom도 똑같이 읽을 수 있다."""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _child(el: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if el is None:
        return None
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _children(el: Optional[ET.Element], name: str) -> list[ET.Element]:
    if el is None:
        return []
    return [c for c in el if _local(c.tag) == name]


def _text(el: Optional[ET.Element], name: str) -> Optional[str]:
    c = _child(el, name)
    if c is None or c.text is None:
        return None
    t = c.text.strip()
    return t or None


def _path(el: Optional[ET.Element], *names: str) -> Optional[ET.Element]:
    """자식 요소 이름을 차례로 따라 내려간 요소를 반환한다. 중간에 없으면 None을 반환한다."""
    cur = el
    for n in names:
        cur = _child(cur, n)
        if cur is None:
            return None
    return cur


def interpolate(value: Optional[str], props: dict[str, str], depth: int = 0) -> Optional[str]:
    """``${key}``를 ``props[key]``로 치환한다. 모르는 키는 그대로 둔다.
    속성이 서로를 참조해도 끝나도록 10단계까지만 치환한다."""
    if value is None or "${" not in value or depth > 10:
        return value

    def repl(m: re.Match[str]) -> str:
        key = m.group(1)
        return props[key] if key in props else m.group(0)

    new = _PROP_RE.sub(repl, value)
    if new == value:
        return new
    return interpolate(new, props, depth + 1)


def _flat_config(el: Optional[ET.Element]) -> dict[str, Any]:
    """플러그인 ``<configuration>``을 1단계 딕셔너리로 바꾼다.
    자식이 모두 단순 값이면 목록으로 만든다. 더 깊은 구조는 버린다."""
    out: dict[str, Any] = {}
    if el is None:
        return out
    for c in el:
        name = _local(c.tag)
        if not name:
            continue
        kids = [k for k in c if _local(k.tag)]
        if not kids:
            out[name] = (c.text or "").strip()
        elif all(len(list(k)) == 0 for k in kids):
            out[name] = [(k.text or "").strip() for k in kids]
    return out


# ---------------------------------------------------------------------------
# 원시 파싱
# ---------------------------------------------------------------------------
@dataclass
class _RawDep:
    group_id: str
    artifact_id: str
    version: Optional[str]
    scope: Optional[str]
    type: Optional[str]
    classifier: Optional[str]
    optional: bool


@dataclass
class _RawPlugin:
    group_id: str
    artifact_id: str
    version: Optional[str]
    configuration: dict[str, Any]
    managed: bool


@dataclass
class _RawPom:
    """pom 하나를 치환 전 상태로 파싱한 결과를 담는 클래스.
    부모 연결(``parent_raw``)과 유효 속성은 2단계에서 채운다."""
    path: str
    group_id: Optional[str]
    artifact_id: str
    version: Optional[str]
    packaging: str
    parent: Optional[GAV]
    parent_relative_path: Optional[str]     # None이면 요소 없음(기본 ../pom.xml), ""이면 명시적으로 비움
    modules: list[str]
    properties: dict[str, str]
    deps: list[_RawDep]
    managed: list[_RawDep]
    plugins: list[_RawPlugin]
    parent_raw: Optional["_RawPom"] = None
    effective_props: dict[str, str] = field(default_factory=dict)
    repositories: list[str] = field(default_factory=list)   # pom에 쓰인 그대로의 저장소 URL
    profile_modules: list[str] = field(default_factory=list)   # 프로필 안의 ``<module>`` 원문. 활성화와 상관없이 모두
    parent_declared: bool = False                           # ``<parent>`` 요소가 있으면 True. artifactId가 없어도 True

    @property
    def eff_group(self) -> Optional[str]:
        return self.group_id or (self.parent.group_id if self.parent else None)

    @property
    def eff_version(self) -> Optional[str]:
        return self.version or (self.parent.version if self.parent else None)

    @property
    def dir(self) -> str:
        d = posixpath.dirname(self.path)
        return d


def _parse_dep(el: ET.Element) -> Optional[_RawDep]:
    """``<dependency>`` 하나를 파싱한다. artifactId가 없으면 None을 반환한다."""
    g, a = _text(el, "groupId"), _text(el, "artifactId")
    if not a:
        return None
    return _RawDep(group_id=g or "", artifact_id=a, version=_text(el, "version"), scope=_text(el, "scope"),
                   type=_text(el, "type"), classifier=_text(el, "classifier"),
                   optional=(_text(el, "optional") or "").lower() == "true")


def _parse_plugins(container: Optional[ET.Element], managed: bool) -> list[_RawPlugin]:
    """``<plugins>``의 플러그인 목록을 파싱한다.
    groupId가 없으면 Maven 기본값 ``org.apache.maven.plugins``를 쓴다."""
    out = []
    for p in _children(_child(container, "plugins"), "plugin"):
        a = _text(p, "artifactId")
        if not a:
            continue
        out.append(_RawPlugin(group_id=_text(p, "groupId") or "org.apache.maven.plugins", artifact_id=a,
                              version=_text(p, "version"), configuration=_flat_config(_child(p, "configuration")),
                              managed=managed))
    return out


_REPO_URL_RE = re.compile(r"<(repository|pluginRepository)>(?:(?!</\1>).)*?<url>\s*([^<]+?)\s*</url>(?:(?!</\1>).)*?</\1>",
                          re.S)
_XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


def repository_urls(text: str) -> list[str]:
    """pom에 선언된 저장소 URL을 중복 없이 순서대로 반환한다. 폐쇄망에서 접속할 수 없는 저장소를 찾는 데 쓴다.
    ``<repository>``와 ``<pluginRepository>``를 보고, profile 안의 것도 넣는다.
    주석과 distributionManagement는 뺀다.

    These are the repositories Maven contacts in addition to the settings (RUNBOOK §0.1)."""
    body = _XML_COMMENT_RE.sub("", text)
    body = re.sub(r"<distributionManagement>.*?</distributionManagement>", "", body, flags=re.S)
    out: list[str] = []
    for m in _REPO_URL_RE.finditer(body):
        url = m.group(2).strip()
        if url and url not in out:
            out.append(url)
    return out


# ---------------------------------------------------------------------------
# 인코딩과 XML 선언
# ---------------------------------------------------------------------------
_XML_DECL_RE = re.compile(r"^\s*<\?xml\b[^>]*\?>")
_DECL_ENCODING_RE = re.compile(rb"^\s*<\?xml\b[^>]*?\bencoding\s*=\s*[\"']([A-Za-z0-9._:-]+)[\"']")
# Python 코덱 목록에 없는 Java 인코딩 이름을 Python 코덱으로 바꾸는 표
_JAVA_ENCODING_ALIASES = {"x-windows-949": "cp949", "windows-949": "cp949", "x-euc-kr": "euc_kr"}
# 한글 계열은 모두 cp949로 읽는다. cp949는 EUC-KR을 포함한다.
# 그래서 선언은 EUC-KR인데 확장 한글이 들어 있는 pom도 깨지지 않는다
_KOREAN_CODECS = {"euc_kr", "cp949"}


def xml_without_declaration(text: str) -> str:
    """디코딩된 XML 텍스트에서 BOM과 맨 앞의 XML 선언을 뗀다.
    UTF-8 바이트로 파서에 넘기기 전에 호출한다. 선언의 ``encoding=``이 바이트와 어긋나면 안 되기 때문이다.

    expat rejects multi-byte declarations such as EUC-KR / MS949 and raises LookupError on names it does not
    know (x-windows-949)."""
    return _XML_DECL_RE.sub("", text.lstrip("\ufeff"), count=1)


def xml_codec(name: str | None) -> str | None:
    """XML 선언의 encoding 이름에 맞는 Python 코덱 이름을 반환한다. 모르는 이름이거나 빈 값이면 None을 반환한다.
    ``x-windows-949`` 같은 Java 이름도 받는다. 한글 계열은 상위 집합인 ``cp949``를 반환한다.

    Korean family = EUC-KR, KSC5601, MS949, CP949."""
    if not name:
        return None
    n = name.strip().lower()
    try:
        codec = codecs.lookup(_JAVA_ENCODING_ALIASES.get(n, n)).name
    except LookupError:
        return None
    return "cp949" if codec in _KOREAN_CODECS else codec


def pom_encoding(data: bytes, candidates: Iterable[str] = DEFAULT_ENCODING_CANDIDATES) -> str:
    """pom 바이트를 어떤 인코딩으로 읽을지 정한다. 모두 실패하면 ``utf-8``을 반환한다.
    BOM -> UTF-8 -> XML 선언의 인코딩 -> ``candidates`` 순서로 본다. 파일 전체가 오류 없이 읽히는 첫 인코딩을 쓴다.
    UTF-8을 선언보다 먼저 보는 건 ``Workspace.read``와 순서를 맞추려고다. 그래야 분석과 재구성이 같은 인코딩으로 읽는다.

    BOM: UTF-8 → "utf-8-sig", UTF-16 → "utf-16". The declared Korean family decodes as cp949. The last-resort
    "utf-8" is read with replacement characters by the caller."""
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    m = _DECL_ENCODING_RE.match(data)
    declared = xml_codec(m.group(1).decode("ascii")) if m else None
    order: list[str] = []
    for enc in ("utf-8", declared, *candidates):
        if enc and enc not in order:
            order.append(enc)
    for enc in order:
        try:
            data.decode(enc)                 # 오류를 허용하지 않고 읽는다
        except (UnicodeDecodeError, LookupError):
            continue
        return enc
    return "utf-8"


def read_pom_text(ws: WorkspaceView, rel: str) -> str:
    """pom을 맞는 인코딩으로 읽어서 텍스트를 반환한다. 인코딩은 :func:`pom_encoding`으로 정한다.
    바이트를 읽지 못하면 ``ws.read(rel)``을 쓴다.
    ``PathView``의 기본 utf-8 읽기는 cp949 pom의 한글을 깨뜨려서 쓰지 않는다.

    Candidate order = the workspace's `encoding_candidates` when it has one."""
    try:
        data = (Path(ws.root) / rel).read_bytes()
    except (OSError, TypeError, ValueError):
        return ws.read(rel)
    cands = tuple(getattr(ws, "encoding_candidates", None) or DEFAULT_ENCODING_CANDIDATES)
    return ws.read(rel, encoding=pom_encoding(data, cands))


def parse_pom_text(text: str | bytes, path: str) -> _RawPom:
    """pom 하나를 속성 치환 없이 그대로 파싱한다.
    XML이 깨졌거나, 최상위가 ``<project>``가 아니거나, artifactId가 없으면 ValueError를 던진다."""
    # 선언된 인코딩이 UTF-8 바이트와 다르면 expat이 오류를 낸다. 디코딩한 텍스트에서 선언을 떼고 UTF-8로 넘긴다
    if isinstance(text, (bytes, bytearray)):
        data = bytes(text)
        text = data.decode(pom_encoding(data), errors="replace")
    try:
        root = ET.fromstring(xml_without_declaration(text).encode("utf-8"))
    except ET.ParseError as e:
        raise ValueError(f"{path}: not well-formed XML ({e})") from e
    if _local(root.tag) != "project":
        raise ValueError(f"{path}: root element is <{_local(root.tag)}>, expected <project>")
    artifact = _text(root, "artifactId")
    if not artifact:
        raise ValueError(f"{path}: missing <artifactId>")
    parent_el = _child(root, "parent")
    parent = None
    rel_path: Optional[str] = None
    if parent_el is not None:
        pg, pa = _text(parent_el, "groupId"), _text(parent_el, "artifactId")
        if pa:
            parent = GAV(group_id=pg or "", artifact_id=pa, version=_text(parent_el, "version"))
        rp = _child(parent_el, "relativePath")
        if rp is not None:
            rel_path = (rp.text or "").strip()
    props: dict[str, str] = {}
    props_el = _child(root, "properties")
    for c in (list(props_el) if props_el is not None else []):
        name = _local(c.tag)
        if name:
            props[name] = (c.text or "").strip()
    deps = [d for d in (_parse_dep(e) for e in _children(_child(root, "dependencies"), "dependency")) if d]
    managed = [d for d in (_parse_dep(e) for e in
                           _children(_path(root, "dependencyManagement", "dependencies"), "dependency")) if d]
    build = _child(root, "build")
    plugins = _parse_plugins(build, managed=False) + _parse_plugins(_child(build, "pluginManagement"), managed=True)
    modules = [(m.text or "").strip() for m in _children(_child(root, "modules"), "module") if (m.text or "").strip()]
    profile_modules = [(m.text or "").strip() for prof in _children(_child(root, "profiles"), "profile")
                       for m in _children(_child(prof, "modules"), "module") if (m.text or "").strip()]
    return _RawPom(path=path, group_id=_text(root, "groupId"), artifact_id=artifact, version=_text(root, "version"),
                   packaging=_text(root, "packaging") or "jar", parent=parent, parent_relative_path=rel_path,
                   modules=modules, properties=props, deps=deps, managed=managed, plugins=plugins,
                   profile_modules=profile_modules, parent_declared=parent_el is not None)


# ---------------------------------------------------------------------------
# pom 그래프
# ---------------------------------------------------------------------------
def find_pom_files(ws: WorkspaceView) -> list[str]:
    """프로젝트의 pom.xml 경로를 정렬해서 반환한다.
    건너뛸 경로와 접수에서 제외한 폴더(``ws.ignored_dirs``)는 뺀다."""
    try:
        files = ws.pom_files()
    except Exception:  # pragma: no cover - defensive
        files = ws.glob("pom.xml")
    ignored = getattr(ws, "is_ignored", None)
    return sorted(f.replace("\\", "/") for f in files
                  if not is_skipped_path(f) and not (callable(ignored) and ignored(f)))


def _module_pom_path(pom_path: str, module: str) -> str:
    """``<module>`` 값을 모듈 pom의 프로젝트 상대 경로로 바꾼다. ``a/b``는 ``a/b/pom.xml``이 된다."""
    base = posixpath.dirname(pom_path)
    target = posixpath.normpath(posixpath.join(base or ".", module.strip().replace("\\", "/").rstrip("/")))
    if not target.endswith(".xml"):
        target = posixpath.join(target, "pom.xml")
    return posixpath.normpath(target)


@dataclass
class StrayPom:
    """IDE 출력 폴더나 백업 폴더에 들어 있는 모듈 복사본 pom을 담는 클래스.
    어느 ``<modules>``에도 없고, 다른 pom과 groupId:artifactId가 같은 pom이다.
    모든 검사에서 빼고 인수인계에 남긴다. 모듈로 등록하면 Maven이 "duplicated in the reactor"로 거부한다."""
    path: str                 # 무시한 pom. 예: boot/bin/pom.xml
    duplicate_of: str         # 원본 pom. 예: boot/pom.xml
    coordinates: str          # "groupId:artifactId". 둘 다 그룹이 없으면 ":artifactId"
    nested: bool              # 원본 pom 디렉토리 안에 있으면 True

    @property
    def dir(self) -> str:
        return posixpath.dirname(self.path)

    def why(self) -> str:
        """경고, 저널, 인수인계에 함께 쓰는 짧은 영문 이유를 반환한다."""
        where = "inside the directory of" if self.nested else "beside the module"
        return (f"`{self.path}` has the same coordinates as `{self.duplicate_of}` (`{self.coordinates}`), lies {where} "
                f"`{self.duplicate_of}` and no pom lists it as a module")


def _under(path: str, folder: str) -> bool:
    """``path``가 ``folder`` 폴더 아래에 있으면 True를 반환한다. 빈 폴더 이름은 프로젝트 루트다."""
    return not folder or path.startswith(folder + "/")


def stray_pom_copies(raws: list[_RawPom], all_poms: Optional[Iterable[str]] = None) -> list[StrayPom]:
    """파싱한 pom 중 모듈 복사본을 찾아 반환한다.
    루트가 아니고 어느 ``<modules>``에도 없는 pom이 다른 pom과 좌표가 같으면 복사본으로 본다.
    단, 그 다른 pom의 폴더 안에 있거나, 그 다른 pom이 reactor에 들어 있어야 한다.
    둘 다 나열되지 않은 형제 pom과 이미 나열된 pom은 여기서 빼지 않는다.
    자기 폴더 아래에 있는 pom의 복사본으로는 보지 않는다. 폴더 아래의 pom이 모두 복사본에 속할 때만 복사본으로 본다.

    Two unlisted siblings with equal coordinates (a rootless tree) are left alone. A LISTED duplicate is
    handled by `reactor_duplicate` and the structure review's invariant check, not here. Contract v2.1z-eo
    part 3: the original never lies under the candidate's folder, and "reachable" counts only listings by poms
    outside the candidate's folder (P3-R1); a `<module>` inside any profile is a listing too (the company's
    `APP/pom.xml` lists `EAR`, which has its coordinates, only in a profile); a candidate whose folder holds a pom
    that is not part of the copy is not a copy, repeated until nothing changes (P3-R2, `copies_hiding_only_copies`).
    `all_poms` = every pom file of the scan, the ones the
    parser skipped included; without it only `raws` count."""
    listers: dict[str, set[str]] = {}
    for r in raws:
        # 프로필 안의 <module>도 나열이다. 프로필로 나열한 모듈을 복사본으로 숨기지 않는다
        for m in (*r.modules, *r.profile_modules):
            listers.setdefault(_module_pom_path(r.path, m), set()).add(r.path)
    by_key: dict[str, list[_RawPom]] = {}
    for r in raws:
        by_key.setdefault(f"{r.eff_group or ''}:{r.artifact_id}", []).append(r)
    out: list[StrayPom] = []
    for r in raws:
        if r.path == "pom.xml" or r.path in listers or not r.artifact_id:
            continue
        key = f"{r.eff_group or ''}:{r.artifact_id}"
        # 자기 폴더 아래의 pom은 원본이 될 수 없다. 그 폴더를 숨기면 원본도 함께 숨는다
        others = [q for q in by_key[key] if q is not r and not _under(q.path, r.dir)]
        if not others:
            continue
        nested = [q for q in others if q.path != r.path and (q.dir == "" or r.dir.startswith(q.dir + "/"))]
        # 후보 자신이나 그 폴더 안의 pom이 나열해서 닿는 pom은 닿는다고 보지 않는다
        reachable = [q for q in others if q.path == "pom.xml"
                     or any(not _under(x, r.dir) for x in listers.get(q.path, ()))]
        pick = (sorted(nested, key=lambda q: -len(q.dir)) or sorted(reachable, key=lambda q: q.path) or [None])[0]
        if pick is None:
            continue
        out.append(StrayPom(path=r.path, duplicate_of=pick.path, coordinates=key, nested=bool(nested)))
    if not out:
        return out
    paths = sorted({*(r.path for r in raws), *(str(p).replace("\\", "/") for p in (all_poms or ()))})
    return copies_hiding_only_copies(out, paths, raws)


def _references(raws: Iterable[_RawPom]) -> dict[str, set[str]]:
    """pom 경로마다 그 pom을 모듈(본문과 프로필)로 나열하거나 프로젝트 안 부모로 가리키는 pom의 경로를 반환한다.
    IDE가 만든 모듈 복사본의 폴더를 숨기기 전에, 그 안의 pom을 폴더 밖에서 쓰는지 확인하는 데 쓴다.
    결과에 없는 pom은 가리키는 pom을 찾지 못한 것이다. 부모 경로에 ``${…}``가 있으면 따라가지 않는다."""
    refs: dict[str, set[str]] = {}
    for r in raws:
        for m in (*r.modules, *r.profile_modules):
            refs.setdefault(_module_pom_path(r.path, m), set()).add(r.path)
        if r.parent_declared and "${" not in (r.parent_relative_path or ""):
            t = _parent_target(r)
            if t is not None:
                refs.setdefault(t, set()).add(r.path)
    return refs


def copies_hiding_only_copies(strays: list[StrayPom], pom_paths: Iterable[str],
                              raws: Optional[Iterable[_RawPom]] = None) -> list[StrayPom]:
    """폴더 아래의 pom이 모두 복사본에 속하는 복사본만 반환한다. 하나를 빼면 다시 본다. 순서는 그대로다.
    복사본으로 찾은 pom과, 폴더 안의 pom만 나열하거나 부모로 가리키는 pom이 복사본에 속한다.
    접수가 폴더를 숨기기 전에도 같은 규칙으로 확인한다.

    PM decision on P3-R2 (v2.1z-eo): a pom under the candidate's folder keeps the folder visible when a pom outside
    the folder lists it (main or profile `<modules>`) or names it as in-tree parent, or when nothing references it
    at all and no copy rule named it. A pom the parser skipped follows the same test. `raws` = the parsed poms the
    references are read from; without them only the named copies count."""
    paths = list(pom_paths)
    refs = _references(raws or [])
    out = list(strays)
    while True:
        named = {s.path for s in out}

        def part_of_copy(pom: str, folder: str) -> bool:
            if pom in named:
                return True
            by = refs.get(pom, set())
            return bool(by) and all(_under(x, folder) for x in by)

        keep = [s for s in out if all(part_of_copy(p, s.dir) for p in paths if p != s.path and _under(p, s.dir))]
        if len(keep) == len(out):
            return out
        for s in out:
            if s not in keep:
                log.debug("pom %s not treated as a copy of %s: its folder %s holds a pom that is not part of the copy",
                          s.path, s.duplicate_of, s.dir)
        out = keep


def guard_stray_copies(ws: WorkspaceView, strays: list[StrayPom]) -> list[StrayPom]:
    """찾은 모듈 복사본 가운데 폴더째 숨겨도 되는 것만 반환한다. 접수가 폴더를 숨기기 직전에 호출한다.
    폴더 안에 복사본이 아닌 pom이 있으면 진짜 모듈까지 가려지므로 뺀다. 기준은 :func:`copies_hiding_only_copies`다."""
    raws, _failed, files = _parse_all(ws)
    return copies_hiding_only_copies(strays, files, raws)


def _parse_all(ws: WorkspaceView) -> tuple[list[_RawPom], list[tuple[str, str]], list[str]]:
    """프로젝트의 pom을 모두 치환 전 상태로 파싱한다. (파싱 결과, 읽지 못한 pom의 (경로, 이유), 찾은 pom 경로)를 반환한다."""
    raws: list[_RawPom] = []
    failed: list[tuple[str, str]] = []
    files = find_pom_files(ws)
    for rel in files:
        try:
            # cp949 pom의 한글 속성 값이 깨지지 않게 감지한 인코딩으로 읽는다
            text = read_pom_text(ws, rel)
            raw = parse_pom_text(text, rel)
            raw.repositories = repository_urls(text)
            raws.append(raw)
        except (ValueError, OSError, LookupError) as e:
            failed.append((rel, str(e)))
    return raws, failed, files


def _parent_target(r: _RawPom | PomInfo) -> Optional[str]:
    """``r``의 ``<parent>``가 프로젝트 안에서 가리키는 pom 경로를 반환한다. 가리키지 않으면 None이다.
    ``relativePath``가 없으면 Maven 기본값 ``../pom.xml``이다. 빈 ``<relativePath/>``는 저장소에서만 찾는다."""
    rel = r.parent_relative_path
    if rel is None:
        rel = "../pom.xml"
    rel = rel.strip().replace("\\", "/")
    if not rel:
        return None
    cand = posixpath.normpath(posixpath.join(posixpath.dirname(r.path) or ".", rel))
    if not cand.endswith(".xml"):
        cand = posixpath.join(cand, "pom.xml")
    return posixpath.normpath(cand)


def unreadable_not_in_run(raws: list[_RawPom], skipped: Iterable[str]) -> list[str]:
    """읽지 못한 pom ``skipped`` 가운데 이번 실행에 들지 않는 pom을 순서대로 반환한다.
    읽은 pom이 모듈로 나열하거나 프로젝트 안 부모로 가리키면 실행에 든다. 풀리지 않은 ``${…}``가 있으면 모두 든다.

    Contract v2.1z-eo part 2. "Lists" = main or profile `<module>` of any parsed pom (stray copies included);
    "names as parent" = `<relativePath>` or the default `../pom.xml` of any `<parent>` element. A `${` in a module
    entry or a relativePath = doubt: every skipped pom is in the run. A reference names a skipped pom when the paths
    are equal ignoring case (Maven on a case-insensitive file system reads `<module>batch</module>` as `BATCH`). The root `pom.xml`, a path not named
    `pom.xml` (a link the workspace resolved) and a tree where no pom parsed are always in the run (today's
    behaviour)."""
    skipped = [s for s in skipped]
    if not raws or not skipped:
        return []
    named: set[str] = set()
    for r in raws:
        for m in (*r.modules, *r.profile_modules):
            if "${" in m:
                return []
            named.add(_module_pom_path(r.path, m))
        if r.parent_declared:
            if "${" in (r.parent_relative_path or ""):
                return []
            t = _parent_target(r)
            if t is not None:
                named.add(t)
    # 대소문자를 가리지 않는 파일 시스템에서는 Maven이 batch로 BATCH 폴더를 읽는다. 그래서 대소문자를 무시하고 비교한다
    named_cf = {n.casefold() for n in named}
    # 파일 이름이 pom.xml이 아니면 링크를 따라간 경로다. 무엇을 가리키는지 몰라 실행에 든다고 본다
    return [s for s in skipped if s != "pom.xml" and posixpath.basename(s) == "pom.xml"
            and s.casefold() not in named_cf]


UNREADABLE_LEFT_OUT_PREFIX = "pom left out (unreadable, not part of the run)"


def _read_with_files(ws: WorkspaceView) -> tuple[list[_RawPom], list[str], list[str]]:
    """프로젝트의 pom을 모두 파싱해서 (파싱 결과, 경고, 찾은 pom 경로)를 반환한다.
    읽지 못했지만 이번 실행에 들지 않는 pom은 경고에 넣지 않는다. 실행이 접수에서 한 번 이름을 남긴다."""
    raws, failed, files = _parse_all(ws)
    left = set(unreadable_not_in_run(raws, [rel for rel, _e in failed]))
    warnings: list[str] = []
    for rel, err in failed:
        if rel in left:
            log.debug("%s: %s", UNREADABLE_LEFT_OUT_PREFIX, err)
            continue
        msg = f"pom skipped (parse failure): {err}"
        log.warning(msg)
        warnings.append(msg)
    return raws, warnings, files


def _read_raw_poms(ws: WorkspaceView) -> tuple[list[_RawPom], list[str]]:
    """프로젝트의 pom을 모두 치환 전 상태로 파싱해서 (파싱 결과, 경고)를 반환한다.
    ``${…}`` 식이 그대로 남아 있어 pom에 실제로 쓰인 값을 봐야 할 때 쓴다. 모듈 복사본도 들어 있다."""
    raws, warnings, _files = _read_with_files(ws)
    return raws, warnings


def unreadable_left_out(ws: WorkspaceView) -> list[str]:
    """읽지 못했고 이번 실행에 들지 않는 pom의 경로를 정렬해서 반환한다. 파일은 바꾸지 않는다. 예외를 던지지 않는다."""
    try:
        raws, failed, _files = _parse_all(ws)
        return sorted(unreadable_not_in_run(raws, [rel for rel, _e in failed]))
    except Exception as e:  # noqa: BLE001 - 찾지 못하면 알릴 것이 없다. 경고는 오늘처럼 남는다
        log.debug("unreadable pom lookup failed: %s: %s", type(e).__name__, e)
        return []


def find_stray_pom_copies(ws: WorkspaceView) -> list[StrayPom]:
    """프로젝트에서 모듈 복사본 pom을 찾는다. 접수가 호출한다. 파일은 바꾸지 않는다."""
    raws, _failed, files = _parse_all(ws)
    return stray_pom_copies(raws, files)


def _resolve_parent(raw: _RawPom, by_path: dict[str, _RawPom], all_raw: list[_RawPom]) -> Optional[_RawPom]:
    """프로젝트 안에서 ``raw``의 부모 pom을 찾는다. 없으면 외부 부모로 보고 None을 반환한다.
    Maven처럼 relativePath(기본 ``../pom.xml``)를 먼저 본다. 맞지 않으면 프로젝트 전체에서 좌표로 찾는다."""
    if raw.parent is None:
        return None

    def gav_match(c: _RawPom) -> bool:
        """``c``가 선언된 부모 좌표와 모순되지 않는지 확인한다. 그룹과 버전은 둘 다 값이 있을 때만 비교한다."""
        if c is raw or c.artifact_id != raw.parent.artifact_id:  # type: ignore[union-attr]
            return False
        if raw.parent.group_id and c.eff_group and c.eff_group != raw.parent.group_id:  # type: ignore[union-attr]
            return False
        pv, cv = raw.parent.version, c.eff_version  # type: ignore[union-attr]
        if pv and cv and "${" not in pv and "${" not in cv and pv != cv:
            return False
        return True

    rel = raw.parent_relative_path
    # 요소가 없으면 Maven 기본값 ``../pom.xml``을 쓴다. 빈 ``<relativePath/>``이면 좌표로만 찾는다
    if rel is None:
        rel = "../pom.xml"
    if rel:
        cand = posixpath.normpath(posixpath.join(raw.dir or ".", rel))
        if not cand.endswith(".xml"):
            cand = posixpath.join(cand, "pom.xml")
        cand = posixpath.normpath(cand)
        c = by_path.get(cand)
        if c is not None and gav_match(c):
            return c
    matches = [c for c in all_raw if gav_match(c)]
    return matches[0] if matches else None


def _chain(raw: _RawPom) -> list[_RawPom]:
    """최상위 조상부터 ``raw``까지의 부모 체인을 반환한다. 순환이 있어도 멈춘다."""
    out: list[_RawPom] = []
    seen: set[int] = set()
    cur: Optional[_RawPom] = raw
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        out.append(cur)
        cur = cur.parent_raw
    return list(reversed(out))


def _effective_props(raw: _RawPom) -> dict[str, str]:
    """이 pom에서 실제로 쓰이는 속성 값을 반환한다.
    부모 체인의 맨 위부터 ``<properties>``를 차례로 덮어쓰고, ``project.*``, ``parent.*`` 키를 더한다.
    ``basedir``은 "."로 둔다. 마지막에 속성끼리의 참조를 한 번 치환한다."""
    props: dict[str, str] = {}
    for p in _chain(raw):
        props.update(p.properties)
    if raw.eff_version:
        props["project.version"] = raw.eff_version
        props["pom.version"] = raw.eff_version
    if raw.eff_group:
        props["project.groupId"] = raw.eff_group
    props["project.artifactId"] = raw.artifact_id
    if raw.parent:
        if raw.parent.version:
            props["project.parent.version"] = raw.parent.version
            props["parent.version"] = raw.parent.version
        if raw.parent.group_id:
            props["project.parent.groupId"] = raw.parent.group_id
    props.setdefault("project.basedir", ".")
    props.setdefault("basedir", ".")
    # 조회할 때마다 치환하지 않도록 미리 한 번 치환해 둔다
    return {k: interpolate(v, props) or "" for k, v in props.items()}


def _to_gav(d: _RawDep, props: dict[str, str], version: Optional[str] = None) -> GAV:
    """파싱한 의존성의 속성을 치환해서 GAV로 바꾼다."""
    return GAV(group_id=interpolate(d.group_id, props) or "", artifact_id=interpolate(d.artifact_id, props) or "",
               version=interpolate(version if version is not None else d.version, props),
               scope=interpolate(d.scope, props), type=interpolate(d.type, props),
               classifier=interpolate(d.classifier, props), optional=d.optional)


def _effective_managed(raw: _RawPom) -> dict[str, GAV]:
    """부모 체인 전체의 dependencyManagement를 합쳐 반환한다. 아래 pom이 위를 덮어쓴다.
    프로젝트 밖 부모와 import된 BOM이 관리하는 버전은 들어 있지 않다."""
    out: dict[str, GAV] = {}
    for p in _chain(raw):
        for d in p.managed:
            g = _to_gav(d, p.effective_props)
            out[g.key] = g
    return out


def _effective_plugin_mgmt(raw: _RawPom) -> dict[str, tuple[Optional[str], dict[str, Any]]]:
    """부모 체인의 플러그인 선언을 ``group:artifact``마다 (버전, 합친 configuration)으로 모은다.
    자식 pom에서 버전 없이 선언한 플러그인을 채우는 데 쓴다."""
    out: dict[str, tuple[Optional[str], dict[str, Any]]] = {}
    for p in _chain(raw):
        for pl in p.plugins:
            key = f"{pl.group_id}:{pl.artifact_id}"
            ver = interpolate(pl.version, p.effective_props)
            prev = out.get(key)
            cfg = {**(prev[1] if prev else {}), **pl.configuration}
            out[key] = (ver or (prev[0] if prev else None), cfg)
    return out


def _clean_version(v: Optional[str]) -> Optional[str]:
    """버전을 반환한다. 풀리지 않은 ``${...}``가 남아 있으면 None을 반환한다."""
    if not v or "${" in v:
        return None
    return v


def build_pom_infos(raws: list[_RawPom]) -> list[PomInfo]:
    """파싱한 pom 목록으로 PomInfo 목록을 만들어 입력 순서대로 반환한다.
    Java / Boot / Spring 버전을 자기 pom에서 찾지 못하면 프로젝트 안 부모의 값을 쓴다."""
    by_path = {r.path: r for r in raws}
    for r in raws:
        r.parent_raw = _resolve_parent(r, by_path, raws)
    # 부모 값이 먼저 있어야 해서 체인의 위쪽 pom부터 계산한다
    for r in sorted(raws, key=lambda x: len(_chain(x))):
        r.effective_props = _effective_props(r)

    infos: dict[str, PomInfo] = {}
    for r in sorted(raws, key=lambda x: len(_chain(x))):
        props = r.effective_props
        managed = _effective_managed(r)
        deps: list[GAV] = []
        for d in r.deps:
            g = _to_gav(d, props)
            if not g.version and g.key in managed:
                g.version = managed[g.key].version
                if not g.scope and managed[g.key].scope:
                    g.scope = managed[g.key].scope
            deps.append(g)
        dm = [_to_gav(d, props) for d in r.managed]
        mgmt = _effective_plugin_mgmt(r)
        plugins: list[PluginInfo] = []
        for pl in r.plugins:
            key = f"{pl.group_id}:{pl.artifact_id}"
            ver = interpolate(pl.version, props)
            conf = {k: (interpolate(v, props) if isinstance(v, str) else v) for k, v in pl.configuration.items()}
            if not pl.managed and key in mgmt:
                ver = ver or mgmt[key][0]
                conf = {**mgmt[key][1], **conf}
            plugins.append(PluginInfo(group_id=pl.group_id, artifact_id=pl.artifact_id, version=ver,
                                      configuration=conf))
        parent_info = infos.get(r.parent_raw.path) if r.parent_raw else None
        info = PomInfo(
            path=r.path,
            group_id=r.eff_group,
            artifact_id=r.artifact_id,
            version=interpolate(r.eff_version, props),
            packaging=interpolate(r.packaging, props) or "jar",
            parent=r.parent,
            parent_relative_path=r.parent_relative_path,
            parent_in_repo=r.parent_raw is not None,
            modules=list(r.modules),
            properties=dict(r.properties),
            dependencies=deps,
            dependency_management=dm,
            repositories=[interpolate(u, props) or u for u in r.repositories],
            plugins=plugins,
            # Boot 플러그인이 ``<build><plugins>``에 있어야 Boot 앱이다. pluginManagement에만 있으면 세지 않는다
            has_spring_boot_plugin=any(p.group_id == BOOT_GROUP and p.artifact_id == "spring-boot-maven-plugin"
                                       for p, raw_pl in zip(plugins, r.plugins) if not raw_pl.managed),
            is_root=r.parent_raw is None,
        )
        info.is_aggregator = info.packaging == "pom" and bool(info.modules)
        info.java_version = _java_version(props, plugins, r.plugins) or (parent_info.java_version if parent_info else None)
        info.spring_boot_version = _boot_version(r, props, deps, dm) or (
            parent_info.spring_boot_version if parent_info else None)
        info.spring_version = _spring_version(props, deps, managed) or (
            parent_info.spring_version if parent_info else None)
        infos[r.path] = info
    return [infos[r.path] for r in raws]


def _java_version(props: dict[str, str], plugins: list[PluginInfo], raw_plugins: list[_RawPlugin]) -> Optional[str]:
    """Java 버전을 구한다. 값이 없으면 None을 반환한다.
    maven-compiler-plugin의 release / source / target을 먼저 보고, 없으면 ``maven.compiler.*``와
    ``java.version`` 속성을 본다."""
    for p in plugins:
        if p.artifact_id == COMPILER_PLUGIN:
            for k in ("release", "source", "target"):
                v = p.configuration.get(k)
                if isinstance(v, str) and _clean_version(v):
                    return v
    for k in ("maven.compiler.release", "maven.compiler.source", "maven.compiler.target", "java.version"):
        v = _clean_version(props.get(k))
        if v:
            return v
    return None


def _boot_version(r: _RawPom, props: dict[str, str], deps: list[GAV], dm: list[GAV]) -> Optional[str]:
    """Boot 버전을 구한다.
    Boot 부모, spring-boot-dependencies BOM, ``spring-boot.version`` 속성, Boot 의존성 순으로 본다."""
    if r.parent and r.parent.group_id == BOOT_GROUP and r.parent.artifact_id in BOOT_PARENTS:
        v = _clean_version(interpolate(r.parent.version, props))
        if v:
            return v
    for g in dm:
        if g.group_id == BOOT_GROUP and g.artifact_id == "spring-boot-dependencies":
            v = _clean_version(g.version)
            if v:
                return v
    v = _clean_version(props.get("spring-boot.version"))
    if v:
        return v
    for g in deps:
        if g.group_id == BOOT_GROUP and g.artifact_id.startswith("spring-boot"):
            v = _clean_version(g.version)
            if v:
                return v
    return None


def _spring_version(props: dict[str, str], deps: list[GAV], managed: dict[str, GAV]) -> Optional[str]:
    """Spring Framework 버전을 구한다.
    속성(``spring-framework.version``, ``spring.version``), 핵심 spring-* 의존성, BOM 순으로 본다."""
    for k in ("spring-framework.version", "spring.version"):
        v = _clean_version(props.get(k))
        if v:
            return v
    for g in deps:
        if g.group_id == "org.springframework" and g.artifact_id in SPRING_CORE_ARTIFACTS:
            v = _clean_version(g.version)
            if v:
                return v
    bom = managed.get("org.springframework:spring-framework-bom")
    return _clean_version(bom.version) if bom else None


def parse_poms(ws: WorkspaceView) -> tuple[list[PomInfo], list[str]]:
    """프로젝트의 모든 pom을 파싱해서 (PomInfo 목록, 경고)를 반환한다.
    파싱하지 못한 pom과 모듈 복사본은 경고를 남기고 뺀다.

    Stray copies get a `pom ignored (stray copy): …` warning; every consumer (analysis, aggregator, structure
    review, restructure, Handover) relies on them being absent here. Contract: `v2.1z-h`."""
    raws, warnings, files = _read_with_files(ws)
    strays = stray_pom_copies(raws, files)
    if strays:
        drop = {st.path for st in strays}
        raws = [r for r in raws if r.path not in drop]
        for st in strays:
            # 실행 중에 여러 번 호출돼서 DEBUG로 남긴다. INFO 로그는 접수가 한 번만 남긴다
            msg = f"pom ignored (stray copy): {st.why()} — not a module"
            log.debug(msg)
            warnings.append(msg)
    return build_pom_infos(raws), warnings


def module_order(poms: Iterable[PomInfo]) -> list[str]:
    """pom 경로를 Maven reactor와 비슷한 순서로 반환한다.
    루트 pom부터 ``<modules>``를 따라 내려가며 나열한다. 어디에도 나열되지 않은 pom은 경로순으로 뒤에 붙인다."""
    poms = list(poms)
    by_path = {p.path: p for p in poms}
    referenced: set[str] = set()

    def module_path(p: PomInfo, m: str) -> str:
        base = posixpath.dirname(p.path)
        target = posixpath.normpath(posixpath.join(base or ".", m))
        if not target.endswith(".xml"):
            target = posixpath.join(target, "pom.xml")
        return posixpath.normpath(target)

    for p in poms:
        for m in p.modules:
            referenced.add(module_path(p, m))
    roots = sorted((p for p in poms if p.path not in referenced),
                   key=lambda p: (p.path.count("/"), p.path))
    out: list[str] = []
    seen: set[str] = set()

    def visit(p: PomInfo) -> None:
        if p.path in seen:
            return
        seen.add(p.path)
        out.append(p.path)
        for m in p.modules:
            child = by_path.get(module_path(p, m))
            if child is not None:
                visit(child)

    for r in roots:
        visit(r)
    for p in sorted(poms, key=lambda p: p.path):
        visit(p)
    return out


def pom_dir(path: str) -> str:
    """pom 경로의 디렉토리를 반환한다. 최상위 pom.xml이면 빈 문자열을 반환한다."""
    return posixpath.dirname(path)


def owning_pom(file_path: str, poms: Iterable[PomInfo]) -> Optional[PomInfo]:
    """``file_path``가 속한 모듈의 pom을 반환한다. 디렉토리가 가장 깊게 겹치는 pom이다."""
    best: Optional[PomInfo] = None
    best_len = -1
    for p in poms:
        d = pom_dir(p.path)
        if d == "" or file_path == d or file_path.startswith(d + "/"):
            if len(d) > best_len:
                best, best_len = p, len(d)
    return best
