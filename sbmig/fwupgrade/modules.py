"""올라온 Maven 프로젝트의 모듈을 찾고 프레임워크 업그레이드 대상인지 판단하는 모듈. 파일은 읽기만 한다.

Contract: docs/FW-UPGRADE.md section 3 (and the module facts section 4 needs). Entry functions:
``find_modules(root, rules, core_match)``, ``upgradable_summary(root, rules, core_match)``,
``family_prefix(core_artifact)``; ``read_tree(root, rules)`` is the shared reader ``pomplan`` uses.

Walls (the tree is untrusted):
- modules are the poms reached from ``pom.xml`` through ``<modules>`` (top level and inside ``<profiles>``); a
  directory that no ``<modules>`` lists is not a module. A path that leaves the root, passes a symlinked directory,
  is not a regular file, lies under ``files.skip_dirs`` or is above ``files.max_xml_kb`` is not read;
- poms are parsed by lxml with entities, DTD loading and network off and without ``huge_tree`` (libxml2's depth
  limit stays on); a pom that does not parse is a ``problems`` item (``UNREADABLE``), never an exception;
- content scans (``@SpringBootApplication``, JSTL markers) are byte searches over at most ``_MAX_SCAN`` bytes per
  file and ``_MAX_ENTRIES`` directory entries per module; no regex runs over file content except the anchored
  ``package`` line regex, whose classes are disjoint (linear).

A parent "inside the tree" is the pom ``<parent><relativePath>`` (default ``../pom.xml``) points to when it is
inside the root and its groupId:artifactId equal the ``<parent>`` coordinates; such a pom is read even when no
``<modules>`` lists it (``TreePom.module`` False). Properties are inherited along that chain (child wins);
profile properties are not part of the resolution.

A root pom that intake generated for a single top pom (``generated_root``, docs/INTERFACES.md "v2.1z-co") is read
only for its ``<modules>``: it is not in ``Tree.poms`` or ``Tree.modules``, never anybody's in-tree parent, and
its problems are dropped. ``Tree.top_pom`` is the pom that stands for "the root pom" in names: the generated
root's first listed pom (its top pom; the poms after it are modules only profiles list, v2.1z-em), else
``pom.xml``."""
from __future__ import annotations

import os
import posixpath
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lxml import etree

from sbmig.analyze.pom_parser import pom_encoding, xml_without_declaration
from sbmig.build.repo_versions import parse_version
from sbmig.fwupgrade.model import FamilyDep, Item, Module, Summary

CoreMatch = Callable[[str, str], bool]

# 아티팩트 이름 끝에 붙는 역할 단어. 이 단어를 떼어 낸 앞부분이 프레임워크 계열의 공통 접두어다
_ROLE_WORDS = frozenset({"core", "starter", "parent", "bom", "boot", "common", "base", "api"})
_MAX_SCAN = 4 * 1024 * 1024
_MAX_ENTRIES = 200_000
_MAX_POMS = 2_000
_PROP_RE = re.compile(r"\$\{([^${}]{1,200})\}")
_PACKAGE_RE = re.compile(rb"^[ \t]*package[ \t]+([A-Za-z_][\w.]*)[ \t]*;", re.MULTILINE)
_IDENT = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_$")
_BOOT_ANNOTATIONS = ("SpringBootApplication", "EnableAutoConfiguration")
_STOP_CACHE: dict[tuple[str, ...], Any] = {}


def _code_stop(names: tuple[str, ...]) -> Any:
    """자바 소스에서 다음에 멈출 곳을 찾는 정규식을 반환한다. 주석과 문자열의 시작, 그리고 애너테이션 이름이다.
    같은 이름 묶음의 정규식은 한 번만 만든다."""
    hit = _STOP_CACHE.get(names)
    if hit is None:
        alt = b"|".join(re.escape(n.encode("ascii", "ignore")) for n in names)
        hit = _STOP_CACHE[names] = re.compile(rb"[/\"']|" + alt)
    return hit
_MAX_VALUE = 10_000                       # 속성을 풀어 이보다 길어지면 풀지 못한 것으로 본다

# UNREADABLE 항목의 what에 쓰는 이유 코드
UNREADABLE_REASONS = ("missing", "symbolic-link", "not-regular", "too-large", "not-parsed", "outside-project",
                      "placeholder")
# 확인 항목에 넣어도 되는 이름. 이 모양이 아니면 이름을 빼고 이유 코드만 남긴다
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.$/-]{1,200}$")
# 올라온 버전을 찾지 못했을 때 Summary.current_version에 넣는 값
UNKNOWN_VERSION = "unknown"


def safe_name(name: str) -> bool:
    """확인 항목에 그대로 넣어도 되는 이름이면 True를 반환한다. 영문자, 숫자, ``_ . $ / -``만 허용한다."""
    return bool(name) and bool(_SAFE_NAME.match(name))


def safe_coordinate(group_id: str, artifact_id: str) -> str:
    """확인 항목에 쓸 ``groupId:artifactId``를 만든다.
    둘 중 하나라도 항목에 쓸 수 없는 이름이면 빈 문자열이다. 그때는 항목에 좌표가 들어가지 않는다."""
    return f"{group_id}:{artifact_id}" if safe_name(group_id) and safe_name(artifact_id) else ""


@dataclass
class TreePom:
    """프로젝트 안의 pom 하나를 안전하게 읽은 결과를 담는 클래스.
    ``module``이 False면 어떤 ``<modules>``에도 없고 자식 pom의 부모로만 읽은 pom이다.

    `parent` is the path of the in-tree parent pom ("" when the parent is outside the tree or absent);
    `parent_gav` the `<parent>` coordinates as written (None without `<parent>`)."""
    path: str
    dir: str
    root: Any
    module: bool = True
    group_id: str = ""
    artifact_id: str = ""
    version: str = ""
    packaging: str = "jar"
    parent_gav: tuple[str, str, str] | None = None
    relative_path: str | None = None
    parent: str = ""
    properties: dict[str, str] = field(default_factory=dict)
    module_refs: list[str] = field(default_factory=list)
    # 모듈 참조가 어디에 있는지. top(맨 위), active(기본으로 켜지는 프로필), inactive(그 밖의 프로필)
    module_where: list[str] = field(default_factory=list)


@dataclass
class Tree:
    """프로젝트의 pom들을 읽은 결과를 담는 클래스. 읽지 못한 pom은 ``problems``에 확인 항목으로 남긴다.

    `modules` keeps the reactor order (declaration order, depth first from the root pom)."""
    root: Path
    poms: dict[str, TreePom] = field(default_factory=dict)
    modules: list[str] = field(default_factory=list)
    problems: list[Item] = field(default_factory=list)
    # 접수가 만든 임시 루트 pom의 경로. 모듈 목록을 찾을 때만 읽고 poms에는 넣지 않는다
    generated: str = ""
    # 임시 루트 pom이 처음 나열한 pom(최상위 pom). 이름을 정할 때 루트 pom 대신 쓴다
    stand_in: str = ""
    _props: dict[str, dict[str, str]] = field(default_factory=dict, repr=False, compare=False)

    @property
    def top_pom(self) -> str:
        """이름을 정할 때 루트 pom으로 보는 pom의 경로를 반환한다. 없으면 빈 문자열이다.
        임시 루트 pom을 읽었으면 그 pom이 처음 나열한 pom이다."""
        if self.generated:
            return self.stand_in
        return "pom.xml" if "pom.xml" in self.poms else ""

    def chain(self, path: str) -> list[str]:
        """``path``부터 프로젝트 안의 부모를 따라 올라간 pom 경로 목록을 반환한다. 첫 항목이 ``path``다."""
        out: list[str] = []
        cur = path
        while cur and cur in self.poms and cur not in out:
            out.append(cur)
            cur = self.poms[cur].parent
        return out

    def props(self, path: str) -> dict[str, str]:
        """``path`` pom에서 보이는 속성을 반환한다. 부모의 속성을 먼저 쌓고 자식 값으로 덮어쓴다.
        트리는 읽은 뒤 바뀌지 않으므로 pom마다 한 번만 계산한다. 반환한 값을 고치면 안 된다."""
        hit = self._props.get(path)
        if hit is not None:
            return hit
        out: dict[str, str] = {}
        for p in reversed(self.chain(path)):
            out.update(self.poms[p].properties)
        tp = self.poms.get(path)
        if tp is not None:
            version = tp.version or (tp.parent_gav[2] if tp.parent_gav else "")
            group = tp.group_id
            for k, v in (("project.version", version), ("project.groupId", group),
                         ("project.artifactId", tp.artifact_id), ("version", version),
                         ("project.parent.version", tp.parent_gav[2] if tp.parent_gav else ""),
                         ("project.parent.groupId", tp.parent_gav[0] if tp.parent_gav else "")):
                if v and k not in out:
                    out[k] = v
        self._props[path] = out
        return out

    def defining_pom(self, path: str, name: str) -> str:
        """속성 ``name``의 값을 정하는 pom의 경로를 반환한다. ``path``부터 부모로 올라가며 처음 만나는 pom이다.
        버전이 ``${이름}``일 때 어느 pom을 고쳐야 하는지 찾는 데 쓴다.
        이 pom과 프로젝트 안의 부모 pom에 그 속성이 없으면 빈 문자열이다. 프로젝트 밖의 부모가 정했을 수도 있다."""
        for p in self.chain(path):
            if name in self.poms[p].properties:
                return p
        return ""

    def resolve(self, path: str, value: str) -> str:
        """pom에 쓰인 값의 ``${...}``를 ``path`` pom에서 보이는 속성으로 풀어 실제 값을 반환한다. Maven은 실행하지 않는다.
        하나라도 풀지 못하면 빈 문자열이다. 프로젝트 밖의 부모가 정하거나 정의되지 않은 속성이라 값을 모른다.
        받은 값이 비어 있거나, 속성이 서로를 펼쳐 값이 지나치게 길어질 때도 빈 문자열이다."""
        cur = (value or "").strip()
        if "${" not in cur:
            return cur
        props = self.props(path)
        for _ in range(10):
            if "${" not in cur:
                break
            cur = _PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), cur)
            if len(cur) > _MAX_VALUE:
                return ""                          # 속성이 서로를 겹겹이 펼치는 값이다
        return "" if "${" in cur else cur


# ---------------------------------------------------------------------------
# 파일 읽기 벽
# ---------------------------------------------------------------------------
def _local(el: Any) -> str:
    """이름공간을 뺀 요소 이름을 반환한다. 주석처럼 요소가 아닌 노드면 빈 문자열이다."""
    return etree.QName(el).localname if isinstance(getattr(el, "tag", None), str) else ""


def child(el: Any, name: str) -> Any:
    """``el``의 자식 가운데 로컬 이름이 ``name``인 첫 요소를 반환한다. 없으면 None을 반환한다."""
    if el is None:
        return None
    for c in el:
        if _local(c) == name:
            return c
    return None


def children(el: Any, name: str) -> list[Any]:
    """``el``의 바로 아래 자식 가운데 이름이 ``name``인 요소를 모두 반환한다. ``el``이 None이면 빈 목록이다.
    그래서 ``child``로 찾은 결과를 확인하지 않고 바로 넘겨도 된다."""
    return [c for c in el if _local(c) == name] if el is not None else []


def text(el: Any, name: str) -> str:
    """자식 요소 ``name``의 텍스트를 앞뒤 공백 없이 반환한다. ``<version>`` 같은 값을 읽는 데 쓴다.
    요소가 없을 때와 비어 있을 때 모두 빈 문자열이다. 둘을 구분해야 하면 ``child``를 쓴다."""
    c = child(el, name)
    return (c.text or "").strip() if c is not None else ""


def _rel_ok(rel: str, skip: set[str]) -> bool:
    """pom이 가리키는 상대 경로를 따라가도 되면 True를 반환한다.
    프로젝트 밖으로 나가는 경로, 절대 경로, 건너뛸 폴더(``skip``) 아래의 경로는 False다.
    비었거나 역슬래시나 NUL 문자가 있는 경로도 False다."""
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return False
    parts = rel.split("/")
    return ".." not in parts and not any(p in skip for p in parts[:-1])


def safe_file(root: Path, rel: str) -> tuple[Path | None, str]:
    """프로젝트 안의 일반 파일이면 (경로, "")를 반환한다. 아니면 (None, 이유 코드)를 반환한다.
    링크인 폴더나 파일, 이름 있는 파이프, 장치 파일은 따라가지 않는다.
    이유 코드는 ``missing``, ``symbolic-link``, ``not-regular`` 가운데 하나다."""
    cur = root
    parts = [p for p in rel.split("/") if p and p != "."]
    if not parts:
        return None, "missing"
    for i, part in enumerate(parts):
        cur = cur / part
        try:
            st = os.lstat(cur)
        except OSError:
            return None, "missing"
        last = i == len(parts) - 1
        if stat.S_ISLNK(st.st_mode):
            return None, "symbolic-link"
        if last and not stat.S_ISREG(st.st_mode):
            return None, "not-regular"
        if not last and not stat.S_ISDIR(st.st_mode):
            return None, "missing"
    return cur, ""


def safe_dir(root: Path, rel: str) -> Path | None:
    """프로젝트 안의 폴더이고 가는 길에 링크가 없으면 그 경로를 반환한다. 아니면 None을 반환한다."""
    cur = root
    for part in [p for p in rel.split("/") if p and p != "."]:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except OSError:
            return None
        if not stat.S_ISDIR(st.st_mode):
            return None
    return cur


def read_capped(path: Path, limit: int) -> bytes | None:
    """파일을 ``limit`` 바이트까지만 읽어 반환한다. 더 크면 None을 반환한다."""
    try:
        if path.stat().st_size > limit:
            return None
        with open(path, "rb") as fh:
            data = fh.read(limit + 1)
    except OSError:
        return None
    return None if len(data) > limit else data


def parse_pom_bytes(raw: bytes) -> Any:
    """pom 바이트를 안전한 설정으로 파싱해 루트 요소를 반환한다. ``<project>``가 아니거나 읽지 못하면 None이다.
    엔티티 해석, DTD 읽기, 네트워크 접근을 막는다. 깊이 제한도 그대로 둔다."""
    codec = pom_encoding(raw)
    try:
        txt = raw.decode(codec)
    except (UnicodeDecodeError, LookupError):
        txt = raw.decode("utf-8", errors="replace")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False,
                             huge_tree=False, remove_comments=True, remove_pis=True)
    try:
        root = etree.fromstring(xml_without_declaration(txt).encode("utf-8"), parser)
    except (etree.XMLSyntaxError, ValueError):
        return None
    return root if root is not None and _local(root) == "project" else None


def _max_xml(rules: Any) -> int:
    """규칙 ``files.max_xml_kb``가 정한 XML 크기 상한을 바이트로 반환한다. 값이 잘못되면 4096KB로 본다."""
    try:
        kb = int(rules.get("files.max_xml_kb", 4096) or 4096)
    except (TypeError, ValueError):
        kb = 4096
    return max(1, kb) * 1024


def _skip(rules: Any) -> set[str]:
    return set(rules.strs("files.skip_dirs"))


def _read_one(tree: Tree, rel: str, rules: Any, module: bool) -> TreePom | None:
    """pom 파일 하나를 읽어 좌표, 부모, 속성, 모듈 목록을 담는다. 프로필 안의 ``<modules>``도 함께 모은다.
    읽지 못하면 None을 반환하고 ``tree.problems``에 이유를 남긴다. 호출하는 쪽은 그 pom 없이 계속한다.
    ``module``이 False면 부모로만 찾아본 pom이다. 그런 pom은 파일이 없어도 문제로 남기지 않는다."""
    path, why = safe_file(tree.root, rel)
    if path is None:
        if module or why != "missing":
            tree.problems.append(Item("UNREADABLE", rel, why))
        return None
    raw = read_capped(path, _max_xml(rules))
    if raw is None:
        tree.problems.append(Item("UNREADABLE", rel, "too-large"))
        return None
    root = parse_pom_bytes(raw)
    if root is None:
        tree.problems.append(Item("UNREADABLE", rel, "not-parsed"))
        return None
    d = posixpath.dirname(rel) or "."
    parent_el = child(root, "parent")
    pg = (text(parent_el, "groupId"), text(parent_el, "artifactId"), text(parent_el, "version")) \
        if parent_el is not None else None
    rp_el = child(parent_el, "relativePath") if parent_el is not None else None
    tp = TreePom(path=rel, dir=d, root=root, module=module,
                 group_id=text(root, "groupId") or (pg[0] if pg else ""), artifact_id=text(root, "artifactId"),
                 version=text(root, "version") or (pg[2] if pg else ""),
                 packaging=text(root, "packaging") or "jar", parent_gav=pg,
                 relative_path=None if rp_el is None else (rp_el.text or "").strip())
    for p in child(root, "properties") if child(root, "properties") is not None else []:
        name = _local(p)
        if name:
            tp.properties[name] = (p.text or "").strip()
    refs = [((m.text or "").strip(), "top") for m in children(child(root, "modules"), "module")]
    for prof in children(child(root, "profiles"), "profile"):
        on = text(child(prof, "activation"), "activeByDefault").lower() == "true"
        refs += [((m.text or "").strip(), "active" if on else "inactive")
                 for m in children(child(prof, "modules"), "module")]
    refs = [(r, w) for r, w in refs if r]
    tp.module_refs = [r for r, _w in refs]
    tp.module_where = [w for _r, w in refs]
    return tp


def _pom_path(base_dir: str, ref: str) -> str:
    """``<module>``이나 ``<relativePath>``에 쓰인 값을 프로젝트 기준 pom 경로로 바꾼다. 폴더면 ``pom.xml``을 붙인다."""
    ref = ref.replace("\\", "/").strip()
    joined = posixpath.normpath(posixpath.join("" if base_dir == "." else base_dir, ref))
    if not joined.endswith(".xml"):
        joined = posixpath.join(joined, "pom.xml")
    return joined


def generated_rel(root: Path, generated_root: str) -> str:
    """접수가 만든 임시 루트 pom의 경로를 프로젝트 기준 상대 경로로 바꿔 반환한다. 절대 경로로 받아도 된다.
    임시 루트 pom은 항상 루트의 ``pom.xml``이다. 값이 없거나 다른 파일이면 빈 문자열이다.
    빈 문자열이면 임시 루트 pom이 없는 프로젝트로 보고 루트 pom도 일반 pom으로 읽는다."""
    value = (generated_root or "").strip().replace("\\", "/")
    if not value:
        return ""
    if posixpath.isabs(value) or re.match(r"^[A-Za-z]:/", value):
        try:
            value = Path(value).resolve().relative_to(Path(root).resolve()).as_posix()
        except (OSError, ValueError):
            return ""
    value = posixpath.normpath(value)
    return value if value == "pom.xml" else ""


def read_tree(root: Path, rules: Any, generated_root: str = "") -> Tree:
    """루트 pom에서 ``<modules>``를 따라가며 프로젝트의 pom을 모두 읽는다. 파일은 바꾸지 않는다.
    루트 pom이 없으면 빈 결과를 반환한다. 읽지 못한 pom은 ``problems``에 남기고 계속 진행한다.
    ``generated_root``가 있으면 그 pom은 모듈 목록만 읽고 결과에 넣지 않는다."""
    tree = Tree(root=Path(root))
    gen = generated_rel(Path(root), generated_root)
    gen_refs: list[str] = []
    skip = _skip(rules)
    todo = ["pom.xml"]
    queued = {"pom.xml"}
    while todo and len(tree.poms) < _MAX_POMS:
        rel = todo.pop()
        if rel in tree.poms:
            continue
        tp = _read_one(tree, rel, rules, module=True)
        if tp is None:
            if rel == "pom.xml":
                return tree
            continue
        if rel == gen:
            tree.generated = gen                       # 임시 루트 pom은 모듈 목록만 쓴다
        else:
            tree.poms[rel] = tp
            tree.modules.append(rel)
        nxt: list[str] = []
        for ref, where in zip(tp.module_refs, tp.module_where):
            if "${" in ref:
                # 속성으로 쓴 모듈은 따라가지 않는다. 기본으로 켜지는 곳에 있을 때만 이름 없이 항목을 남긴다
                if where != "inactive":
                    tree.problems.append(Item("UNREADABLE", rel, "placeholder"))
                continue
            p = _pom_path(tp.dir, ref)
            if not _rel_ok(p, skip):
                tree.problems.append(Item("UNREADABLE", rel, f"outside-project: {ref}" if safe_name(ref)
                                          else "outside-project"))
                continue
            if rel == gen:
                gen_refs.append(p)
            if p not in queued:
                queued.add(p)
                nxt.append(p)
        # 깊이 우선으로 읽어서 Maven이 모듈을 나열하는 순서와 비슷하게 둔다. todo의 끝이 다음 차례다
        todo.extend(reversed(nxt))
    # 프로젝트 안의 부모 pom을 찾는다. 모듈 목록에 없는 부모도 읽는다
    pending = list(tree.poms)
    while pending:
        rel = pending.pop(0)
        tp = tree.poms[rel]
        if tp.parent_gav is None or tp.relative_path == "":
            continue
        target = _pom_path(tp.dir, tp.relative_path or "../pom.xml")
        if not _rel_ok(target, skip) or target == rel or (gen and target == gen):
            continue
        par = tree.poms.get(target)
        if par is None and len(tree.poms) < _MAX_POMS:
            par = _read_one(tree, target, rules, module=False)
            if par is not None:
                tree.poms[target] = par
                pending.append(target)
        if par is not None and (par.group_id, par.artifact_id) == tp.parent_gav[:2]:
            tp.parent = target
    for tp in tree.poms.values():
        if tp.parent and tp.parent in tree.chain(tp.parent)[1:]:
            tp.parent = ""                     # 부모가 서로를 가리키는 고리는 끊는다
    for tp in tree.poms.values():
        if not tp.group_id and tp.parent:
            tp.group_id = tree.poms[tp.parent].group_id
    if tree.generated:
        # 임시 루트 pom의 문제는 프로젝트의 것이 아니다
        tree.problems = [p for p in tree.problems if p.file != gen]
        listed = list(dict.fromkeys(r for r in gen_refs if r in tree.poms))
        # 최상위 pom이 항상 처음이다. 뒤의 pom은 프로필 안에서만 나열되어 덧붙인 모듈이다
        tree.stand_in = listed[0] if listed else ""
    return tree


# ---------------------------------------------------------------------------
# 의존성과 프레임워크 계열
# ---------------------------------------------------------------------------
def dependency_elements(root: Any) -> list[tuple[Any, bool]]:
    """pom의 ``<dependency>`` 요소를 (요소, dependencyManagement 여부) 목록으로 반환한다.
    ``<profiles>`` 안의 선언도 포함한다."""
    out: list[tuple[Any, bool]] = []
    for base in [root, *children(child(root, "profiles"), "profile")]:
        out += [(d, False) for d in children(child(base, "dependencies"), "dependency")]
        out += [(d, True) for d in children(child(child(base, "dependencyManagement"), "dependencies"),
                                            "dependency")]
    return out


def family_prefix(core_artifact: str) -> str:
    """core 아티팩트 이름에서 끝의 역할 단어를 뗀 접두어를 반환한다. 예: ``example-fw-core``는 ``example-fw-``다.
    역할 단어가 없으면 이름 뒤에 ``-``를 붙여 반환한다."""
    name = (core_artifact or "").strip()
    for i in range(len(name) - 1, 0, -1):
        if name[i] in "-_.":
            if name[i + 1:].lower() in _ROLE_WORDS:
                return name[:i + 1]
            break
    return name + "-" if name else ""


def _pick_core(found: list[tuple[str, str]]) -> tuple[str, str]:
    """core로 볼 아티팩트를 고른다. 이름이 역할 단어 core로 끝나는 것을 먼저 고른다."""
    found = sorted(set(found))
    cores = [f for f in found if f[1].lower().endswith(("-core", "_core", ".core"))]
    return (cores or found)[0]


@dataclass
class Framework:
    """프로젝트에서 찾은 프레임워크의 groupId, core 아티팩트, 계열 접두어를 담는 클래스.
    ``used``는 어떤 pom이 계열 아티팩트를 의존성이나 부모로 쓰는지다. 관리 항목만 있으면 False다.

    `prefixes` = the core's `family_prefix` plus the rule word `upgrade.family_prefixes`. `official` is the
    setting `upgrade.group_id` (the group id the framework is published under, `configured_group`): with it the
    family is recognised under `group_id` and `official` both. Empty = only `group_id`, as before. `extra` are
    further `(groupId, artifactId)` pairs under a third group id that the pom plan accepts as family because
    `<official>:<artifactId>` is published at the target (`pomplan._extra_members`); empty everywhere else."""
    group_id: str = ""
    core: str = ""
    prefix: str = ""
    core_match: CoreMatch | None = None
    prefixes: tuple[str, ...] = ()
    used: bool = False
    # 프로젝트의 pom이 만드는 아티팩트(g, a). 이름이 계열처럼 보여도 계열이 아니다
    own: frozenset[tuple[str, str]] = frozenset()
    # 설정 upgrade.group_id. 프레임워크가 공식으로 배포되는 groupId다. 비어 있으면 선언된 groupId만 계열로 본다
    official: str = ""
    # 세 번째 groupId로 선언했지만 공식 groupId에 대상 버전이 있어 계열로 보는 (g, a). pom 계획만 채운다
    extra: frozenset[tuple[str, str]] = frozenset()
    # 다른 groupId의 옛 빌드 (g, a)와 그 클래스가 든 공식 아티팩트 이름. pom 계획만 채운다
    replaced: dict[tuple[str, str], str] = field(default_factory=dict)

    def member(self, group_id: str, artifact_id: str) -> bool:
        """g:a가 프레임워크 계열이면 True를 반환한다. groupId가 같고 이름이 접두어로 시작해야 한다.
        설정한 공식 groupId도 같은 groupId로 본다. 프로젝트의 pom이 만드는 아티팩트는 계열이 아니다."""
        if not self.group_id or not artifact_id or (group_id, artifact_id) in self.replaced:
            return False                              # 다른 공식 아티팩트로 바꿔 쓸 옛 빌드는 올리거나 옮기지 않는다
        if group_id != self.group_id and (not self.official or group_id != self.official) \
                and (group_id, artifact_id) not in self.extra:
            return False
        return self.name_matches(group_id, artifact_id)

    def name_matches(self, group_id: str, artifact_id: str) -> bool:
        """groupId는 보지 않고 이름만으로 계열처럼 보이면 True를 반환한다. 프로젝트가 만드는 아티팩트는 아니다."""
        if not artifact_id or (group_id, artifact_id) in self.own:
            return False
        if any(p and artifact_id.startswith(p) for p in (self.prefix, *self.prefixes)):
            return True
        return bool(self.core_match and _safe_match(self.core_match, group_id, artifact_id))

    def looks_named(self, group_id: str, artifact_id: str) -> bool:
        """``name_matches``보다 넓게, 접두어에서 끝의 구분자를 뗀 이름 그대로인 것과 다른 구분자로 이은 것도 본다.
        예: 접두어가 ``example-fw-``면 ``example-fw``와 ``example-fw_tag``도 True다."""
        if not artifact_id or (group_id, artifact_id) in self.own:
            return False
        stems = {p.rstrip("-_.") for p in (self.prefix, *self.prefixes)} - {""}
        return any(artifact_id == s or artifact_id.startswith((s + "-", s + "_", s + ".")) for s in stems) \
            or self.name_matches(group_id, artifact_id)

    def release_group(self, group_id: str) -> str:
        """계열 아티팩트의 릴리스를 찾을 groupId를 반환한다. 공식 groupId를 설정했으면 그 값이다."""
        return self.official or group_id

    def moves(self, group_id: str) -> bool:
        """이 groupId로 선언한 계열 의존성을 공식 groupId로 바꿔 써야 하면 True를 반환한다.
        공식 groupId를 설정하지 않았으면 항상 False다. 그때는 선언된 groupId를 그대로 둔다."""
        return bool(self.official) and group_id != self.official


def configured_group(rules: Any) -> str:
    """사내 프레임워크가 공식으로 배포되는 groupId를 규칙의 ``upgrade.group_id``에서 읽는다. 설정이 덧씌우는 값이다.
    빈 문자열이면 설정하지 않은 것이다. 그때는 프로젝트가 선언한 groupId만 프레임워크 계열로 보고 바꾸지 않는다."""
    if rules is None:
        return ""
    try:
        return str(rules.text("upgrade.group_id") or "").strip()
    except Exception:  # noqa: BLE001 - 규칙 객체가 이 값을 모르면 설정하지 않은 것으로 본다
        return ""


def _safe_match(core_match: CoreMatch, g: str, a: str) -> bool:
    """설정이 g:a를 프레임워크의 core 아티팩트로 인정하면 True를 반환한다. 확인하다 실패하면 False다."""
    try:
        return bool(core_match(g, a))
    except Exception:  # noqa: BLE001 - 설정 함수가 실패하면 맞지 않는 것으로 본다
        return False


def family_prefixes(rules: Any) -> tuple[str, ...]:
    """프레임워크 계열 아티팩트 이름의 앞부분 목록을 규칙의 ``upgrade.family_prefixes``에서 읽는다.
    pom에 core 아티팩트가 없는 프로젝트도 이 이름으로 프레임워크를 쓰는지 알아본다.
    빈 튜플이면 core 아티팩트가 있는 프로젝트만 알아볼 수 있다."""
    if rules is None:
        return ()
    return tuple(sorted({p.strip() for p in rules.strs("upgrade.family_prefixes") if p.strip()}))


def own_artifacts(tree: Tree) -> frozenset[tuple[str, str]]:
    """프로젝트의 pom들이 직접 만드는 아티팩트(groupId, artifactId)를 모아 반환한다.
    프로젝트 모듈의 이름이 프레임워크처럼 생겨도 프레임워크로 보지 않으려고 쓴다."""
    return frozenset((tree.resolve(rel, tp.group_id), tree.resolve(rel, tp.artifact_id))
                     for rel, tp in tree.poms.items() if tp.artifact_id)


def find_framework(tree: Tree, core_match: CoreMatch, rules: Any = None) -> Framework:
    """프로젝트 pom들에서 프레임워크를 찾는다. 없으면 빈 값을 반환한다.
    - ``<dependencies>``(프로필 안 포함)에 core나 계열 아티팩트가 있거나 ``<parent>``가 계열이면 쓰는 것으로 본다
    - dependencyManagement에만 있으면 쓰지 않는 것으로 본다
    - core가 프로젝트에 없으면 ``upgrade.family_prefixes``로 계열을 알아보고 groupId는 그 선언에서 읽는다"""
    extra = family_prefixes(rules)
    own = own_artifacts(tree)
    official = configured_group(rules)
    core_used: list[tuple[str, str]] = []
    core_managed: list[tuple[str, str]] = []
    member_used: list[tuple[str, str]] = []
    for rel in sorted(tree.poms):
        tp = tree.poms[rel]
        rows = [(tree.resolve(rel, text(el, "groupId")), tree.resolve(rel, text(el, "artifactId")), managed)
                for el, managed in dependency_elements(tp.root)]
        if tp.parent_gav is not None:
            rows.append((tree.resolve(rel, tp.parent_gav[0]), tree.resolve(rel, tp.parent_gav[1]), False))
        for g, a, managed in rows:
            if not g or not a or (g, a) in own:
                continue
            if _safe_match(core_match, g, a):
                (core_managed if managed else core_used).append((g, a))
            elif not managed and any(a.startswith(p) for p in extra):
                member_used.append((g, a))
    if official:
        # 공식 groupId와 다른 groupId의 선언이 있으면 그 groupId를 선언된 groupId로 본다. 공식 groupId는 따로 계열이다
        core_used = [k for k in core_used if k[0] != official] or core_used
        core_managed = [k for k in core_managed if k[0] != official] or core_managed
    if core_used or core_managed:
        g, a = _pick_core(core_used or core_managed)
        fw = Framework(group_id=g, core=a, prefix=family_prefix(a), core_match=core_match, prefixes=extra, own=own,
                       official=official)
    elif member_used:
        g, a = min({k for k in member_used if k[0] != official} or set(member_used))
        # core가 없으면 접두어와 core 이름을 이어 본다. 설정이 core로 인정하면 그 이름을 쓴다
        guess = next((p + "core" for p in sorted(p for p in extra if a.startswith(p))
                      if _safe_match(core_match, g, p + "core")), "")
        fw = Framework(group_id=g, core=guess or a, prefix=family_prefix(guess or a), core_match=core_match,
                       prefixes=extra, own=own, official=official)
    else:
        return Framework(core_match=core_match, prefixes=extra)
    # 관리 항목이 아닌 선언이나 부모 가운데 계열이 하나라도 있어야 프레임워크 프로젝트다
    for rel in sorted(tree.poms):
        tp = tree.poms[rel]
        if any(not managed and fw.member(tree.resolve(rel, text(el, "groupId")),
                                         tree.resolve(rel, text(el, "artifactId")))
               for el, managed in dependency_elements(tp.root)):
            fw.used = True
            break
        if tp.parent_gav is not None and fw.member(tree.resolve(rel, tp.parent_gav[0]),
                                                   tree.resolve(rel, tp.parent_gav[1])):
            fw.used = True
            break
    return fw


def family_deps(tree: Tree, rel: str, fw: Framework) -> list[FamilyDep]:
    """pom 하나가 선언한 프레임워크 계열 의존성 목록을 반환한다. 프로필 안의 선언도 포함한다."""
    out: list[FamilyDep] = []
    tp = tree.poms[rel]
    for el, managed in dependency_elements(tp.root):
        g, a = tree.resolve(rel, text(el, "groupId")), tree.resolve(rel, text(el, "artifactId"))
        if not fw.member(g, a):
            continue
        version = text(el, "version")
        m = _PROP_RE.fullmatch(version) if version else None
        prop = m.group(1) if m else ""
        prop_pom = tree.defining_pom(rel, prop) if prop else ""
        out.append(FamilyDep(group_id=g, artifact_id=a, version=version, resolved=tree.resolve(rel, version),
                             pom=rel, managed=managed, prop=prop if prop_pom else "", prop_pom=prop_pom))
    return out


# ---------------------------------------------------------------------------
# 모듈 내용 검사
# ---------------------------------------------------------------------------
class _Budget:
    """모듈 하나를 검사할 때 더 볼 수 있는 폴더 항목 수를 담는 클래스. 여러 번의 순회가 함께 깎아 쓴다."""

    def __init__(self, n: int):
        self.n = n


def _walk_files(base: Path, skip: set[str], budget: _Budget, exts: tuple[str, ...]):
    """``base`` 아래의 일반 파일 가운데 확장자가 ``exts``인 것을 이름 순서로 내놓는다. 링크는 따라가지 않는다."""
    stack = [base]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        dirs: list[Path] = []
        for e in entries:
            budget.n -= 1
            if budget.n < 0:
                return
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name not in skip:
                        dirs.append(Path(e.path))
                elif e.is_file(follow_symlinks=False) and e.name.lower().endswith(exts):
                    yield Path(e.path)
            except OSError:
                continue
        stack.extend(reversed(dirs))


def _head(path: Path, limit: int = _MAX_SCAN) -> bytes:
    """파일을 앞에서 ``limit`` 바이트까지 읽는다. 읽지 못하면 빈 바이트다. 찾는 내용이 없는 파일로 본다."""
    try:
        with open(path, "rb") as fh:
            return fh.read(limit)
    except OSError:
        return b""


def has_boot_annotation(data: bytes, names: tuple[str, ...] | None = None) -> bool:
    """자바 소스 바이트에 Boot 애플리케이션 애너테이션이 있으면 True를 반환한다.
    애너테이션 이름은 ``names``(규칙 ``files.boot_annotations``)이고 기본은 ``@SpringBootApplication``과
    ``@EnableAutoConfiguration``이다.
    ``@org.springframework.boot.autoconfigure.SpringBootApplication``처럼 전체 이름으로 쓴 것도 센다.
    주석과 문자열, 문자 리터럴 안에 있는 것은 세지 않는다.

    One forward pass: the code state jumps with ``_CODE_STOP`` (a char class or a literal, no backtracking) and
    every comment / literal is skipped with ``find`` from its start, so each byte is examined a bounded number
    of times. A text block (three quotes) ends at the next three quotes; a string or char literal ends at its
    unescaped quote or at the line end. Nothing is scanned after the last raw occurrence of the name."""
    keys = tuple(sorted({x for x in (names or _BOOT_ANNOTATIONS) if x and x.isidentifier()})) or _BOOT_ANNOTATIONS
    stop = _code_stop(keys)
    last = max(data.rfind(k.encode("ascii", "ignore")) for k in keys)
    if last < 0:
        return False
    size, i = len(data), 0
    nl = [-1]                                               # 다음 줄바꿈 위치. 지나갈 때만 다시 찾는다
    while i <= last:
        m = stop.search(data, i)
        if m is None or m.start() > last:
            return False
        k = m.start()
        ch = data[k]
        if ch == 0x2F:                                         # /
            nxt = data[k + 1:k + 2]
            if nxt == b"/":
                e = data.find(b"\n", k + 2)
                i = size if e < 0 else e + 1
            elif nxt == b"*":
                e = data.find(b"*/", k + 2)
                i = size if e < 0 else e + 2
            else:
                i = k + 1
        elif ch == 0x22 and data[k:k + 3] == b'"""':           # 텍스트 블록
            e = data.find(b'"""', k + 3)
            i = size if e < 0 else e + 3
        elif ch in (0x22, 0x27):                               # 문자열과 문자 리터럴
            i = _literal_end(data, k + 1, ch, nl)
        else:
            n = m.end() - k
            if (k + n >= size or data[k + n] not in _IDENT) and _qualified_at(data, k):
                return True
            i = k + n
    return False


def _literal_end(data: bytes, start: int, quote: int, nl: list[int]) -> int:
    """문자열이 끝나는 다음 위치를 반환한다. 닫는 따옴표가 없으면 줄 끝에서 끝난다.
    ``nl``은 호출 사이에 다음 줄바꿈 위치를 기억해 두는 칸이다."""
    if nl[0] < start:
        e = data.find(b"\n", start)
        nl[0] = len(data) if e < 0 else e
    stop = nl[0]
    q = bytes([quote])
    j = start
    while True:
        e = data.find(q, j, stop)
        if e < 0:
            return stop
        # 따옴표 앞의 역슬래시가 홀수 개면 이스케이프된 따옴표다
        b = e - 1
        while b >= start and data[b] == 0x5C:
            b -= 1
        if (e - 1 - b) % 2 == 0:
            return e + 1
        j = e + 1


def _qualified_at(data: bytes, i: int) -> bool:
    """``i``의 이름 앞이 ``@`` 또는 ``@패키지.``이면 True를 반환한다. 앞쪽은 200바이트까지만 본다."""
    if i > 0 and data[i - 1] == 0x40:
        return True
    if i == 0 or data[i - 1] != 0x2E:
        return False
    j, stop = i - 1, max(-1, i - 200)
    while j > stop and (data[j] in _IDENT or data[j] == 0x2E):
        j -= 1
    return j >= 0 and data[j] == 0x40


def source_dir(tp: TreePom | None) -> str:
    """pom의 ``build/sourceDirectory``가 쓸 수 있는 값이면 그것을, 아니면 ``src/main/java``를 반환한다. 모듈 폴더 기준이다.
    속성, 절대 경로, ``..``, 역슬래시가 든 값은 기본 폴더로 본다.

    The one rule of a module's main source folder for the upgrade and every step after it (v2.1z-ea): the
    upgrade's module scan, its plan, and the bean step (`pom_source_dir`) call this function."""
    sd = text(child(tp.root, "build"), "sourceDirectory") if tp is not None else ""
    if sd and "${" not in sd and not sd.startswith("/") and ".." not in sd.split("/") and "\\" not in sd:
        return sd.strip("/")
    return "src/main/java"


def pom_source_dir(root: Path, pom_rel: str) -> str:
    """프로젝트 안 pom 하나를 읽어 그 모듈의 main 소스 폴더를 모듈 폴더 기준으로 반환한다. 읽지 못하면 기본 폴더다.
    링크나 일반 파일이 아닌 pom은 읽지 않는다."""
    path, _ = safe_file(Path(root), str(pom_rel).replace("\\", "/"))
    raw = read_capped(path, _POM_MAX_BYTES) if path is not None else None
    el = parse_pom_bytes(raw) if raw is not None else None
    tp = TreePom(path=pom_rel, dir=posixpath.dirname(pom_rel), root=el) if el is not None else None
    return source_dir(tp)


_POM_MAX_BYTES = 4096 * 1024        # pom 하나를 읽는 크기 상한. files.max_xml_kb의 기본값과 같다


def _join(d: str, rel: str) -> str:
    """모듈 폴더와 그 안의 경로를 잇는다. ``.``은 프로젝트 루트라 앞에 붙이지 않는다."""
    return rel if d == "." else f"{d}/{rel}"


# 웹 애플리케이션이라고 볼 아티팩트. g:a 또는 g: (그 groupId의 모든 아티팩트)
WEB_APP_ARTIFACTS = (
    "javax.servlet:javax.servlet-api", "javax.servlet:servlet-api", "jakarta.servlet:jakarta.servlet-api",
    "javax.servlet.jsp:", "jakarta.servlet.jsp:", "org.springframework:spring-webmvc",
    "org.springframework.boot:spring-boot-starter-web", "org.springframework.boot:spring-boot-starter-webmvc",
    "org.springframework.boot:spring-boot-starter-tomcat", "org.springframework.boot:spring-boot-starter-jetty",
    "org.springframework.boot:spring-boot-starter-undertow", "org.springframework.boot:spring-boot-starter-jersey",
    "org.apache.tomcat.embed:", "org.eclipse.jetty:", "io.undertow:",
)


def _web_app_keys(rules: Any) -> tuple[set[str], tuple[str, ...]]:
    """웹 애플리케이션이라고 볼 아티팩트 목록을 (``g:a`` 이름, groupId 전체를 뜻하는 ``g:``)로 나눠 반환한다."""
    keys = rules.strs("files.web_app_artifacts") or list(WEB_APP_ARTIFACTS)
    exact = {k for k in keys if not k.endswith(":")}
    groups = tuple(k for k in keys if k.endswith(":"))
    return exact, groups


def is_web_app(tree: Tree, rel: str, rules: Any, m: Module) -> bool:
    """모듈이 웹 애플리케이션이면 True를 반환한다. 애매하면 True다.
    - web.xml, war 패키징, 웹 루트 폴더, JSP가 있으면 웹 애플리케이션이다
    - 모듈과 프로젝트 안 부모 pom의 의존성이나 관리 항목에 ``files.web_app_artifacts``가 있으면 웹 애플리케이션이다

    A false "yes" costs two harmless properties (the shape switch-offs); a false "no" leaves addresses open, so
    every doubt answers yes. Profiles count; resolution is static (no Maven)."""
    if m.web_xml or m.packaging == "war" or m.has_jsp:
        return True
    tp = tree.poms[rel]
    if any(safe_dir(tree.root, _join(tp.dir, r.strip("/"))) is not None for r in rules.strs("files.webapp_roots")):
        return True
    exact, groups = _web_app_keys(rules)
    for q in tree.chain(rel):
        for el, _managed in dependency_elements(tree.poms[q].root):
            g, a = tree.resolve(q, text(el, "groupId")), tree.resolve(q, text(el, "artifactId"))
            if f"{g}:{a}" in exact or any(f"{g}:" == k for k in groups):
                return True
    return False


def _module_of(tree: Tree, rel: str, rules: Any, fw: Framework) -> Module:
    """모듈 하나의 pom과 파일을 보고 업그레이드에 필요한 정보를 모은다.
    web.xml의 위치, 이미 Boot 방식인지, 자바 패키지, JSP와 JSTL을 쓰는지, 프레임워크 의존성과 버전이다.
    폴더가 아주 크면 ``_MAX_ENTRIES``까지만 본다. 읽지 못한 파일은 건너뛴다."""
    tp = tree.poms[rel]
    skip = _skip(rules)
    m = Module(pom=rel, dir=tp.dir, group_id=tp.group_id, artifact_id=tp.artifact_id, packaging=tp.packaging,
               parent=tp.parent, has_parent=tp.parent_gav is not None)
    web_xml = rules.text("files.web_xml", "WEB-INF/web.xml").strip("/")
    roots = [r.strip("/") for r in rules.strs("files.webapp_roots")]
    for r in roots:
        cand = _join(tp.dir, f"{r}/{web_xml}")
        path, _ = safe_file(tree.root, cand)
        if path is not None:
            m.webapp, m.web_xml = _join(tp.dir, r), cand
            break
    budget = _Budget(_MAX_ENTRIES)
    boot_names = tuple(rules.strs("files.boot_annotations")) or _BOOT_ANNOTATIONS
    src = safe_dir(tree.root, _join(tp.dir, source_dir(tp)))
    if src is not None:
        for f in _walk_files(src, skip, budget, (".java",)):
            data = _head(f)
            if not m.boot_style and has_boot_annotation(data, boot_names):
                m.boot_style = True
            pm = _PACKAGE_RE.search(data[:65536])
            if pm:
                m.packages.add(pm.group(1).decode("ascii", "replace"))
            else:
                parent = f.parent.relative_to(src).as_posix()
                if parent and parent != ".":
                    m.packages.add(parent.replace("/", "."))
    exts = tuple(e.lower() for e in rules.strs("files.jsp_extensions")) or (".jsp",)
    markers = [x.encode("utf-8") for x in rules.strs("files.jstl_markers")]
    for r in [*roots, "src/main/resources/META-INF/resources"]:
        base = safe_dir(tree.root, _join(tp.dir, r))
        if base is None:
            continue
        for f in _walk_files(base, skip, budget, exts):
            m.has_jsp = True
            if m.uses_jstl:
                break
            data = _head(f)
            if any(mk in data for mk in markers):
                m.uses_jstl = True
                break
        if m.uses_jstl:
            break
    m.family = family_deps(tree, rel, fw) if fw.group_id else []
    m.web_app = is_web_app(tree, rel, rules, m)
    m.family_version = module_family_version(tree, rel, fw, rules)
    return m


def _modules(tree: Tree, rules: Any, fw: Framework) -> list[Module]:
    return [_module_of(tree, rel, rules, fw) for rel in tree.modules]


def find_modules(root: Path, rules: Any, core_match: CoreMatch, generated_root: str = "") -> list[Module]:
    """프로젝트의 Maven 모듈 목록을 반환한다. 루트 pom이 없으면 빈 목록이다.
    ``<modules>``에 없는 폴더, 링크인 폴더, ``files.skip_dirs`` 아래 폴더는 모듈로 보지 않는다.
    모듈마다 웹 모듈 여부, JSP, 프레임워크 계열 의존성을 채운다. 임시 루트 pom은 모듈이 아니다."""
    tree = read_tree(Path(root), rules, generated_root)
    return _modules(tree, rules, find_framework(tree, core_match, rules))


def unwritten_family(tree: Tree, fw: Framework) -> list[tuple[str, str, str]]:
    """버전이 프로젝트 안 어디에도 적혀 있지 않은 계열 의존성을 (pom, g, a) 목록으로 반환한다.
    버전이 없는 의존성인데 같은 체인에 버전 있는 관리 항목이 없고 프로젝트 밖의 부모가 계열이 아닌 경우다.
    그 버전은 프로젝트 밖의 부모가 정한다."""
    return [(rel, g, a) for rel, g, a, _t, _c in unwritten_family_keys(tree, fw)]


def unwritten_family_keys(tree: Tree, fw: Framework) -> list[tuple[str, str, str, str, str]]:
    """``unwritten_family``와 같은 의존성을 Maven 관리 키까지 붙여 (pom, g, a, type, classifier) 목록으로 반환한다.
    type 기본값은 jar다. 풀지 못한 classifier는 쓰인 그대로 둔다.

    The management entry P2 writes for such a dependency must carry the same key: an entry without the
    classifier does not manage `g:a:jar:<classifier>` (Maven compares groupId, artifactId, type and classifier)."""
    out: list[tuple[str, str, str, str, str]] = []
    if not fw.group_id:
        return out
    managed: dict[str, set[tuple[str, str, str, str]]] = {}
    for rel, tp in tree.poms.items():
        managed[rel] = {dep_key(tree, rel, el) for el, m in dependency_elements(tp.root)
                        if m and text(el, "version") and fw.member(*dep_key(tree, rel, el)[:2])}
    for rel in sorted(tree.poms):
        chain = tree.chain(rel)
        top = tree.poms[chain[-1]] if chain else tree.poms[rel]
        if top.parent_gav is not None and fw.member(tree.resolve(top.path, top.parent_gav[0]),
                                                    tree.resolve(top.path, top.parent_gav[1])):
            continue                                  # 계열 부모를 올리면 그 부모가 버전을 정한다
        for el, m in dependency_elements(tree.poms[rel].root):
            key = dep_key(tree, rel, el)
            if m or text(el, "version") or not fw.member(key[0], key[1]):
                continue
            if any(key in managed.get(q, set()) for q in chain):
                continue
            out.append((rel, key[0], key[1], key[2], key[3] or text(el, "classifier")))
    return out


def _outside_version(tree: Tree, rel: str, g: str, a: str, rules: Any) -> str:
    """프로젝트 밖 부모 pom을 로컬 저장소에서 읽어 g:a의 관리 버전을 반환한다. 찾지 못하면 빈 문자열이다.
    저장소 위치는 규칙 ``upgrade.local_repository``다. 비어 있으면 찾지 않는다.

    One level only: the parent's own `<dependencyManagement>`, `${…}` resolved with its own properties and
    `project.version`. Read through the same walls as a project pom (regular file, `files.max_xml_kb`)."""
    repo = rules.text("upgrade.local_repository").strip() if rules is not None else ""
    chain = tree.chain(rel)
    top = tree.poms[chain[-1]] if chain else None
    if not repo or top is None or top.parent_gav is None:
        return ""
    pg, pa, pv = (tree.resolve(top.path, x) for x in top.parent_gav)
    if not (safe_name(pg) and safe_name(pa) and safe_name(pv)):
        return ""
    path = Path(repo).joinpath(*pg.split("."), pa, pv, f"{pa}-{pv}.pom")
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return ""
    except OSError:
        return ""
    raw = read_capped(path, _max_xml(rules))
    proot = parse_pom_bytes(raw) if raw is not None else None
    if proot is None:
        return ""
    props = {_local(p): (p.text or "").strip() for p in (child(proot, "properties") if child(proot, "properties")
                                                         is not None else [])}
    props.setdefault("project.version", text(proot, "version") or pv)
    for el, managed in dependency_elements(proot):
        if managed and (text(el, "groupId"), text(el, "artifactId")) == (g, a):
            v = text(el, "version")
            for _ in range(10):
                if "${" not in v:
                    break
                v = _PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), v)
                if len(v) > _MAX_VALUE:
                    return ""
            return "" if "${" in v else v
    return ""


def _profile_values(tree: Tree, rel: str, name: str) -> list[str]:
    """체인의 pom 프로필이 속성 ``name``에 주는 값들을 반환한다. 어느 프로필이 켜지는지는 따지지 않는다."""
    out: list[str] = []
    for q in tree.chain(rel):
        for prof in children(child(tree.poms[q].root, "profiles"), "profile"):
            props = child(prof, "properties")
            for el in props if props is not None else []:
                if _local(el) == name:
                    out.append((el.text or "").strip())
    return out


def _resolve_low(tree: Tree, rel: str, value: str) -> str:
    """버전 값을 푼다. 기본 속성으로 풀리지 않는 ``${이름}`` 하나는 프로필이 주는 값 가운데 가장 낮은 값으로 푼다.
    풀지 못하면 빈 문자열을 반환한다.

    Which profile is active is never guessed: the lowest value any profile gives is the module's lowest possible
    version, which is what the "is it below the target" decision needs."""
    resolved = tree.resolve(rel, value)
    if resolved:
        return resolved
    m = _PROP_RE.fullmatch((value or "").strip())
    if not m:
        return ""
    cands = [v for v in (tree.resolve(rel, x) for x in _profile_values(tree, rel, m.group(1))) if v]
    return _lowest(cands)


def dep_key(tree: Tree, rel: str, el: Any) -> tuple[str, str, str, str]:
    """의존성 요소의 Maven 관리 키(groupId, artifactId, type, classifier)를 반환한다. type 기본값은 jar다."""
    return (tree.resolve(rel, text(el, "groupId")), tree.resolve(rel, text(el, "artifactId")),
            tree.resolve(rel, text(el, "type")) or "jar", tree.resolve(rel, text(el, "classifier")))


def managed_in_chain(tree: Tree, rel: str, key: tuple[str, str, str, str]) -> str:
    """체인의 dependencyManagement에서 같은 관리 키의 버전 텍스트를 찾는다. 없으면 빈 문자열이다.
    가까운 pom의 항목이 이긴다. 버전의 속성은 호출하는 쪽이 쓰는 pom에서 푼다."""
    for q in tree.chain(rel):
        for el, managed in dependency_elements(tree.poms[q].root):
            if managed and dep_key(tree, q, el) == key:
                v = text(el, "version")
                if v:
                    return v
    return ""


def module_family_version(tree: Tree, rel: str, fw: Framework, rules: Any) -> str:
    """모듈 pom 자신이 선언한 계열 의존성과 계열 부모 가운데 가장 낮은 버전을 업그레이드 전 기준으로 반환한다.
    - 계열을 직접 선언하지 않으면 빈 문자열이다
    - 버전이 없는 의존성은 체인의 관리 항목, 그다음 프로젝트 밖 부모의 관리 항목으로 찾는다
    - 하나라도 버전을 읽지 못하면 ``UNKNOWN_VERSION``이다. 모르는 버전은 대상보다 낮은 것으로 본다"""
    if not fw.group_id or rel not in tree.poms:
        return ""
    tp = tree.poms[rel]
    found: list[str] = []
    unknown = False
    for el, managed in dependency_elements(tp.root):
        if managed:
            continue
        key = dep_key(tree, rel, el)
        if not fw.member(key[0], key[1]):
            continue
        version = text(el, "version")
        if version:
            v = _resolve_low(tree, rel, version)
        else:
            # Maven은 관리 버전의 속성을 그 의존성을 쓰는 pom에서 푼다. 자식이 덮어쓴 값이 이긴다
            mv = managed_in_chain(tree, rel, key)
            v = _resolve_low(tree, rel, mv) if mv else _outside_version(tree, rel, key[0], key[1], rules)
        if v:
            found.append(v)
        else:
            unknown = True
    if tp.parent_gav is not None and not tp.parent and fw.member(tree.resolve(rel, tp.parent_gav[0]),
                                                                 tree.resolve(rel, tp.parent_gav[1])):
        v = _resolve_low(tree, rel, tp.parent_gav[2])
        if v:
            found.append(v)
        else:
            unknown = True
    if unknown:
        return UNKNOWN_VERSION
    return _lowest(found)


def _lowest(versions: list[str]) -> str:
    """가장 낮은 버전을 반환한다. 모르는 버전은 빼고 비교하고, 아는 버전이 하나도 없으면 빈 문자열이다."""
    best = ""
    for v in versions:
        if v and v != UNKNOWN_VERSION and (not best or parse_version(v) < parse_version(best)):
            best = v
    return best


def _newest(versions: list[str]) -> str:
    """가장 높은 버전을 반환한다. 버전이 하나도 없으면 빈 문자열이다."""
    best = ""
    for v in versions:
        if not v:
            continue
        if not best:
            best = v
            continue
        if parse_version(v) > parse_version(best):
            best = v
    return best


def upgradable_summary(root: Path, rules: Any, core_match: CoreMatch, generated_root: str = "") -> Summary:
    """프로젝트가 프레임워크를 쓰는지, 올릴 것이 있는지 내용을 보고 판단한다. 파일은 읽기만 한다.
    - 어떤 pom도 프레임워크 계열을 의존성이나 부모로 쓰지 않으면 프레임워크 프로젝트가 아니다
    - dependencyManagement에만 있으면 프레임워크 프로젝트가 아니다
    - web.xml이 없고 이미 Boot 방식이며 버전이 대상보다 낮지 않으면 올릴 것이 없다
    - 그 밖에는 올린다

    The target versions are `upgrade.min_version` (set whenever the upgrade runs) and `upgrade.version` (when
    pinned); below either = upgradable. When neither is known, a Boot-style project without `web.xml` counts as
    already on the Boot line (the older lines support only the classic style). Versions are per module
    (`Module.family_version`, `module_family_version`): the tree is "already upgraded" only when every module
    that declares the family is not below the target. `current_version` is the LOWEST known module version (the
    report's "from"); `UNKNOWN_VERSION` when no version is known and some module's version cannot be read (an
    unknown version counts as below the target). With ``generated_root`` that pom is no module (``read_tree``)."""
    tree = read_tree(Path(root), rules, generated_root)
    fw = find_framework(tree, core_match, rules)
    modules = _modules(tree, rules, fw)
    if not fw.group_id or not fw.used:
        why = "no pom of the project declares an artifact of the framework family"
        if "pom.xml" not in tree.poms and not tree.generated:
            why = "the project has no readable root pom"
        elif fw.group_id:
            why = "the framework appears only in dependencyManagement, no pom uses it"
        return Summary(framework=False, upgradable=False, reason=why, modules=modules)
    versions = [m.family_version for m in modules if m.family_version]
    current = _lowest(versions)
    if not current and (UNKNOWN_VERSION in versions or unwritten_family(tree, fw)):
        current = UNKNOWN_VERSION                     # 어느 모듈의 버전도 읽지 못했다
    s = Summary(framework=True, group_id=fw.group_id, core=fw.core, current_version=current, modules=modules,
                official_group_id=fw.official if fw.official != fw.group_id else "")
    web = [m for m in modules if m.web_xml]
    if not web and any(m.boot_style for m in modules):
        refs = [v for v in (rules.text("upgrade.version").strip(), rules.text("upgrade.min_version").strip()) if v]
        # 계열을 선언한 모듈 가운데 하나라도 대상보다 낮거나 버전을 모르면 올린다
        below = any(v == UNKNOWN_VERSION or any(parse_version(v) < parse_version(r) for r in refs)
                    for v in versions) or (current == UNKNOWN_VERSION)
        if not below:
            s.upgradable = False
            s.reason = "the project is already in Boot style" + (
                f" on a version not below {max(refs, key=parse_version)}" if refs and current else "")
            return s
    s.upgradable = True
    s.reason = (f"the project declares the framework {fw.core}; {len(web)} web module(s), "
                f"{len(modules) - len(web)} other module(s)")
    return s


__all__ = [
    "UNKNOWN_VERSION",
    "UNREADABLE_REASONS",
    "WEB_APP_ARTIFACTS",
    "Framework",
    "Tree",
    "TreePom",
    "child",
    "children",
    "configured_group",
    "dep_key",
    "dependency_elements",
    "family_deps",
    "family_prefix",
    "family_prefixes",
    "find_framework",
    "find_modules",
    "generated_rel",
    "has_boot_annotation",
    "is_web_app",
    "module_family_version",
    "own_artifacts",
    "parse_pom_bytes",
    "read_capped",
    "read_tree",
    "safe_coordinate",
    "safe_dir",
    "safe_file",
    "safe_name",
    "text",
    "unwritten_family",
    "unwritten_family_keys",
    "upgradable_summary",
]
