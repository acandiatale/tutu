"""루트 pom이 없는 프로젝트에서 폴더에 pom 하나만 있는 최상위 pom을 찾는 모듈.
그런 pom은 빌드할 것이 없다. 최상위 pom을 셀 때 빼고 실행이 그 이름을 남긴다.

Contract v2.1z-ef rules 1, 2 and 4. `pom_only_tops(ws, poms, tops)` names the top poms that hold nothing but
themselves; `sbmig.analyze.aggregator` leaves them out of `top_poms` and of the root aggregator plan when the
tree has no root pom and several top poms. The file is never touched. When in doubt (an unreadable folder, a
link, a scan that hit its cap, a pom that cannot be read) a pom is NOT pom-only: today's behaviour.

A pom is pom-only when ALL hold:
* its folder holds no regular file besides `pom.xml`, not counting IDE and version-control metadata and build
  output (the existing lists: `hollow._PRUNE`, `pom_parser.SKIP_DIR_PARTS`, `file_accounting.BYPRODUCT_*`,
  `.DS_Store` that intake drops), the empty-folder markers of `knowledge/config/pom_only.yml`, the names Maven's
  resource copying never packages (`resources.maven_excluded_*` of `knowledge/fwconvert/context_beans.yml`, read
  through `load_context_rules`) and empty folders; inside `.settings/` only the files
  `file_accounting.is_byproduct` calls IDE by-products do not count (Y3); links are never followed (a link = doubt);
* it lists no `<module>` (main or profile);
* no other pom names it as parent, depends on it or manages it (and no in-tree plugin has its artifactId), and no
  `artifactId` element of another pom outside that pom's own top level and `<parent>` holds its artifactId (Y1);
* no element of it (or of its in-tree parent poms) names a build folder (`BUILD_FOLDER_TAGS`) or holds a `..`
  path segment; `..` in `<parent><relativePath>` does not count (PM decision Q2); no text or attribute of it (or of
  its in-tree parents) names one of `OTHER_FOLDER_PROPERTIES` (Y4);
* its own artifactId is not empty and holds no `${` (Z2), and no pom of the tree that is in the run was skipped by
  `parse_poms` (a "pom skipped" warning: not well-formed, unreadable, a broken link; a stray copy does not count),
  since a pom the parser did not read could name it (Z1, `parser_skipped`, checked in
  `aggregator._leave_out_pom_only`). A skipped pom that no parsed pom lists as a module or names as its in-tree
  parent is not in the run (`pom_parser.unreadable_not_in_run`, contract v2.1z-eo part 2): `parse_poms` gives no
  warning for it, so it does not count here, and the run names it once (`UNREADABLE_LINE`).
The ignore lists are read once per question (Z3).

`paths=False` is the question of the join through a `<parent>` (contract v2.1z-fm): a build folder element or a `..`
path segment, in the pom or in an in-tree parent, is then no doubt. There a doubt would build an empty module, and a
pom that builds from outside its folder is kept out by `aggregator._reads_outside`. Everything else stays a doubt.
"""
from __future__ import annotations

import fnmatch
import logging
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Optional

from sbmig.core.models import GAV, PomInfo

from .hollow import _PRUNE
from .pom_parser import SKIP_DIR_PARTS, read_pom_text, xml_without_declaration

log = logging.getLogger("sbmig.analyze")

# 인수인계와 저널에 쓰는 이유 문구
POM_ONLY_REASON = "holds only its pom: nothing to build; not part of this run"
# 뺀 pom마다 남기는 인수인계 줄. 집계 pom을 만든 실행과 전환한 실행이 다르다.
# 집계 pom을 만든 실행의 줄은 임시 루트 pom을 나중에 지워도 맞도록 루트 pom을 말하지 않는다
POM_ONLY_LINE = "{pom} " + POM_ONLY_REASON + " (the file is left as it is)"
POM_ONLY_CONVERT_LINE = ("{pom} " + POM_ONLY_REASON
                         + " (the file is left as it is; the generated project does not contain it)")
# 읽지 못했고 어느 pom도 모듈이나 부모로 가리키지 않아 이번 실행에 들지 않는 pom의 인수인계 줄
UNREADABLE_REASON = "could not be read as XML: not part of this run"
UNREADABLE_LINE = ("{pom} " + UNREADABLE_REASON
                   + " (what it would build was neither converted nor built; the file is left as it is)")
UNREADABLE_FLAG = "pom-unreadable-left-out"
UNREADABLE_EVENT = "pom_unreadable_left_out"
# 세 인수인계 줄을 알아보는 정규식. 보고서가 번역하고 안내서의 참고에 옮길 때 쓴다.
# 읽지 못한 pom의 줄이면 빈 unread 그룹이 맞는다. 다른 줄이면 그 그룹은 None이다
POM_ONLY_LINE_RE = re.compile(r"^(?P<pom>.+?) (?:holds only its pom: nothing to build; not part of this run "
                              r"\(the file is left as it is(?P<conv>; the generated project does not contain it)?\)"
                              r"|(?P<unread>)could not be read as XML: not part of this run \(what it would build was neither "
                              r"converted nor built; the file is left as it is\))$")
POM_ONLY_FLAG = "pom-only-left-out"
POM_ONLY_EVENT = "pom_only_left_out"
# 빈 폴더 표시 파일의 이름을 담은 지식 파일
MARKERS_FILE = "knowledge/config/pom_only.yml"
# 폴더 하나를 볼 때 읽는 항목 수의 상한. 넘으면 판단하지 않고 pom만 있는 폴더가 아니라고 본다
SCAN_ENTRY_CAP = 5000
# 이 요소가 있으면 pom이 다른 폴더의 소스를 빌드할 수 있다
BUILD_FOLDER_TAGS = frozenset({
    "sourceDirectory", "testSourceDirectory", "scriptSourceDirectory", "resources", "testResources",
    "webResources", "warSourceDirectory", "compileSourceRoots", "testCompileSourceRoots", "sources",
    "webappDirectory", "warSourceIncludes"})
# 세지 않는 폴더. 새로 만들지 않고 프로젝트가 이미 쓰는 목록을 모은다.
# .settings 폴더는 들어가서 본다. 그 안에서는 재구성의 부산물 규칙이 IDE 파일로 보는 파일만 세지 않는다
_SETTINGS_DIR = ".settings"
_IGNORED_DIRS = (frozenset(_PRUNE) | frozenset(SKIP_DIR_PARTS)) - {_SETTINGS_DIR}
# 이 속성을 쓰는 pom은 자기 폴더가 아닌 곳을 기준으로 빌드할 수 있다
OTHER_FOLDER_PROPERTIES = ("maven.multiModuleProjectDirectory", "session.executionRootDirectory",
                           "project.parent.basedir", "user.dir")
# parse_poms가 읽지 못한 pom에 남기는 경고의 머리. 모듈 복사본(pom ignored)은 여기에 들지 않는다
PARSER_SKIP_PREFIX = "pom skipped"
_DOTDOT_RE = re.compile(r"(?:^|[/\\])\.\.(?:[/\\]|$)")


def _dir(path: str) -> str:
    """pom이 있는 폴더를 반환한다. 루트의 pom이면 빈 문자열이다."""
    return path.replace("\\", "/").rpartition("/")[0]


def empty_folder_markers(path: str | Path | None = None) -> frozenset[str]:
    """빈 폴더를 git에 올리려고 두는 표시 파일의 이름을 지식 파일에서 읽어 반환한다.
    폴더에 pom 말고 다른 파일이 있는지 볼 때 이 파일은 세지 않는다.
    지식 파일을 읽지 못하거나 거기에 목록이 없으면 빈 집합이고, 표시 파일도 보통 파일로 센다."""
    import yaml
    if path is None:
        from sbmig.core.config import PACKAGE_ROOT
        path = PACKAGE_ROOT / MARKERS_FILE
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return frozenset()
    names = data.get("empty_folder_markers") if isinstance(data, dict) else None
    return frozenset(str(n) for n in names if str(n).strip()) if isinstance(names, list) else frozenset()


def _maven_excluded() -> tuple[tuple[str, ...], frozenset[str]]:
    """Maven이 리소스를 복사할 때 빼는 (파일 이름 패턴, 폴더 이름)을 전환 지식에서 읽어 반환한다.
    빌드에 들어가지 않는 파일이라 pom만 있는 폴더인지 볼 때 세지 않는다.
    읽지 못하면 둘 다 비어 있고, 그런 파일도 보통 파일로 센다."""
    try:
        # 전환 패키지가 무거워 여기서 import한다
        from sbmig.fwconvert.ctxcarry import load_context_rules
        res = load_context_rules().get("resources") or {}
        names = res.get("maven_excluded_names") or []
        folders = res.get("maven_excluded_folders") or []
        return (tuple(str(n) for n in names if str(n)) if isinstance(names, list) else (),
                frozenset(str(f) for f in folders if str(f)) if isinstance(folders, list) else frozenset())
    except Exception as e:  # noqa: BLE001 - 목록을 못 읽으면 그 이름도 센다. 오늘과 같은 쪽이다
        log.debug("pom-only check: Maven's default excludes not read: %s: %s", type(e).__name__, e)
        return (), frozenset()


def _byproducts() -> tuple[frozenset[str], tuple[str, ...], tuple[str, ...], frozenset[str]]:
    """세지 않는 파일 이름, 파일 패턴, pom 옆의 빌드 출력 폴더, 어디서나 들어가지 않는 폴더를 반환한다.
    재구성과 전환이 쓰는 목록을 그대로 쓴다."""
    # 재구성 패키지가 analyze를 import한다. 순환 import를 피하려고 여기서 import한다
    from sbmig.restructure.file_accounting import BYPRODUCT_DIRS, BYPRODUCT_FILES, BYPRODUCT_GLOBS
    maven_names, maven_folders = _maven_excluded()
    return (frozenset(BYPRODUCT_FILES) | {".DS_Store"} | empty_folder_markers(),
            tuple(BYPRODUCT_GLOBS) + maven_names, tuple(BYPRODUCT_DIRS), _IGNORED_DIRS | maven_folders)


def parser_skipped(warnings: list[str]) -> bool:
    """``parse_poms``의 경고에 읽지 못한 pom이 있으면 True를 반환한다. 모듈 복사본 경고는 세지 않는다."""
    return any(str(w).startswith(PARSER_SKIP_PREFIX) for w in warnings)


def only_the_pom(root: Path, rel_dir: str, is_ignored: Optional[Callable[[str], bool]] = None,
                 lists: Optional[tuple[frozenset[str], tuple[str, ...], tuple[str, ...], frozenset[str]]] = None
                 ) -> bool:
    """``rel_dir`` 폴더에 ``pom.xml`` 말고 세는 파일이 없으면 True를 반환한다.
    링크를 만나거나 읽지 못하거나 상한을 넘으면 False를 반환한다. 예외를 던지지 않는다.

    Iterative, linear, stops at the first file that counts. Links (file or folder) are never followed and make the
    answer False. Folders the walk ignores (`_IGNORED_DIRS`, `target` directly beside the pom, `is_ignored`
    of the workspace) are not entered."""
    base = root / rel_dir if rel_dir else root
    try:
        pom = base / "pom.xml"
        if base.is_symlink() or not base.is_dir() or pom.is_symlink() or not pom.is_file():
            return False
    except OSError:
        return False
    # 묻는 쪽이 한 번 읽어 넘기면 pom마다 지식 파일을 다시 읽지 않는다
    files, globs, output_dirs, ignored_dirs = lists if lists is not None else _byproducts()
    from sbmig.restructure.file_accounting import is_byproduct
    start = len(rel_dir) + 1 if rel_dir else 0

    def counts(rel: str, name: str) -> bool:
        inner = rel[start:]                               # pom 폴더 기준 경로
        if _SETTINGS_DIR in inner.split("/")[:-1]:
            return not is_byproduct(inner)                # .settings 안에서는 IDE가 쓰는 파일만 세지 않는다
        return name not in files and not any(fnmatch.fnmatch(name, g) for g in globs)

    stack: list[tuple[str, str, bool]] = [(str(base), rel_dir, True)]
    seen = 0
    while stack:
        path, rel, top = stack.pop()
        try:
            with os.scandir(path) as it:
                for e in it:
                    seen += 1
                    if seen > SCAN_ENTRY_CAP or e.is_symlink():
                        return False
                    child = f"{rel}/{e.name}" if rel else e.name
                    if e.is_dir(follow_symlinks=False):
                        if e.name in ignored_dirs or (top and e.name in output_dirs) \
                                or (is_ignored is not None and is_ignored(child)):
                            continue
                        stack.append((e.path, child, False))
                    elif e.is_file(follow_symlinks=False):
                        if not (top and e.name == "pom.xml") and counts(child, e.name):
                            return False
                    else:
                        return False                       # 소켓, FIFO 같은 특수 파일이면 판단하지 않는다
        except OSError:
            return False
    return True


def _project(ws: Any, rel: str) -> Optional[ET.Element]:
    """pom 파일을 파싱해 최상위 요소를 반환한다.
    읽지 못하면 None이다. 이때 호출하는 쪽은 pom만 있는 폴더라고 판단하지 않는다."""
    try:
        return ET.fromstring(xml_without_declaration(read_pom_text(ws, rel)).encode("utf-8"))
    except (OSError, ValueError, LookupError, ET.ParseError) as e:
        log.debug("pom-only check: %s unreadable: %s", rel, e)
        return None


def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _parent_paths(project: ET.Element) -> set[int]:
    """``<parent><relativePath>`` 요소의 id를 반환한다. 부모 경로는 빌드 폴더가 아니라서 ``..``를 보지 않는다."""
    return {id(c) for p in project if _local(p.tag) == "parent" for c in p if _local(c.tag) == "relativePath"}


def builds_elsewhere(project: ET.Element, paths: bool = True) -> bool:
    """pom이 모듈을 나열하거나 빌드 폴더를 지정하거나 ``..`` 경로를 담고 있으면 True를 반환한다.
    프로필 안의 요소와 속성 값도 본다. 주석과 부모 pom의 ``relativePath``는 보지 않는다.
    ``paths``가 False면 빌드 폴더와 ``..`` 경로는 보지 않는다."""
    skip = _parent_paths(project)
    for el in project.iter():
        if id(el) in skip:
            continue
        name = _local(el.tag)
        if paths and name in BUILD_FOLDER_TAGS:
            return True
        if name == "module" and (el.text or "").strip():
            return True
        if paths and (_DOTDOT_RE.search((el.text or "").strip())
                      or any(_DOTDOT_RE.search(str(v).strip()) for v in el.attrib.values())):
            return True
        if _names_other_folder(el):
            return True
    return False


def _names_other_folder(el: ET.Element) -> bool:
    """요소의 글이나 속성 값이 다른 폴더를 기준으로 삼는 속성(``OTHER_FOLDER_PROPERTIES``)을 쓰면 True를 반환한다.
    그런 pom은 자기 폴더 밖의 파일을 빌드할 수 있어 pom만 있는 pom으로 보지 않는다."""
    texts = [el.text or "", *(str(v) for v in el.attrib.values())]
    return any(p in t for t in texts for p in OTHER_FOLDER_PROPERTIES)


def _links_to(dep: Optional[GAV], target: PomInfo) -> bool:
    """좌표 ``dep``가 ``target`` pom을 가리킬 수 있으면 True를 반환한다. groupId가 없거나 ``${…}``여도 가리킨다고 본다."""
    if dep is None or not dep.artifact_id or dep.artifact_id != target.artifact_id:
        return False
    g = dep.group_id or ""
    return not g or "${" in g or g == (target.group_id or "")


def _referenced(top: PomInfo, poms: list[PomInfo]) -> bool:
    """다른 pom이 ``top``을 부모로 두거나 의존하거나 관리하거나 플러그인으로 쓰면 True를 반환한다.
    이런 pom은 폴더에 pom밖에 없어도 빌드에 필요하므로 실행에서 빼지 않는다."""
    for q in poms:
        if q is top or q.path == top.path:
            continue
        if _links_to(q.parent, top) or any(_links_to(d, top) for d in (*q.dependencies, *q.dependency_management)):
            return True
        if any(pl.artifact_id == top.artifact_id for pl in q.plugins):
            return True
    return False


def named_artifacts(project: ET.Element) -> set[str]:
    """pom 안의 ``artifactId`` 값 가운데 그 pom 자신의 것과 부모 pom의 것을 뺀 값을 반환한다.
    프로필, 플러그인, 플러그인 의존성, 확장, 제외 목록에 적힌 값도 모두 들어간다."""
    own = {id(c) for c in project if _local(c.tag) == "artifactId"}
    own |= {id(c) for p in project if _local(p.tag) == "parent" for c in p}
    return {(el.text or "").strip() for el in project.iter()
            if _local(el.tag) == "artifactId" and id(el) not in own and (el.text or "").strip()}


def _named_by_others(ws: Any, poms: list[PomInfo]) -> Optional[dict[str, set[str]]]:
    """pom마다 :func:`named_artifacts`를 한 번씩 읽어 경로별로 반환한다. 하나라도 읽지 못하면 None이다."""
    out: dict[str, set[str]] = {}
    for q in poms:
        project = _project(ws, q.path)
        if project is None:
            return None
        out[q.path] = named_artifacts(project)
    return out


def _parents_build_elsewhere(ws: Any, pom: PomInfo, poms: list[PomInfo], paths: bool = True) -> bool:
    """프로젝트 안의 부모 pom 중 하나라도 빌드 폴더나 ``..`` 경로를 정하면 True를 반환한다. 부모를 읽지 못해도 True다.
    ``paths``가 False면 다른 폴더를 기준으로 삼는 속성만 본다."""
    seen: set[str] = {pom.path}
    cur = pom
    while cur.parent is not None:
        parents = [q for q in poms if q.path not in seen and _links_to(cur.parent, q)]
        if not parents:
            return False
        nxt = parents[0]
        seen.add(nxt.path)
        project = _project(ws, nxt.path)
        if project is None:
            return True
        skip = _parent_paths(project)
        for el in project.iter():                       # 부모의 모듈 목록은 자식이 물려받지 않는다
            if id(el) in skip:
                continue
            name = _local(el.tag)
            if paths and (name in BUILD_FOLDER_TAGS or _DOTDOT_RE.search((el.text or "").strip())):
                return True
            if _names_other_folder(el):
                return True
        cur = nxt
    return False


def is_pom_only(ws: Any, top: PomInfo, poms: list[PomInfo],
                named: Optional[dict[str, set[str]]] = None,
                lists: Optional[tuple[frozenset[str], tuple[str, ...], tuple[str, ...], frozenset[str]]] = None,
                paths: bool = True) -> bool:
    """최상위 pom ``top``이 규칙 1의 pom만 있는 pom이면 True를 반환한다. 의심스러우면 False다. 예외를 던지지 않는다.
    ``named``는 :func:`_named_by_others`의 결과다. 없으면 여기서 읽는다.
    ``paths``가 False면 빌드 폴더 지정과 ``..`` 경로를 의심스러운 것으로 보지 않는다.

    Referenced = `_referenced` (parent, dependency, managed dependency, plugin) OR any other pom names its
    artifactId in an `artifactId` element outside its own top level and its `<parent>` (PM decision Y1: profiles,
    plugin dependencies, extensions, exclusions)."""
    try:
        # 이름이 비었거나 식이면 다른 pom이 이 pom을 가리키는지 물을 수 없다
        aid = str(top.artifact_id or "").strip()
        if not aid or "${" in aid:
            return False
        if _referenced(top, poms):
            return False
        named = named if named is not None else _named_by_others(ws, poms)
        if named is None or any(top.artifact_id in named.get(q.path, set()) for q in poms if q.path != top.path):
            return False
        project = _project(ws, top.path)
        if project is None or builds_elsewhere(project, paths):
            return False
        if _parents_build_elsewhere(ws, top, poms, paths):
            return False
        is_ignored = getattr(ws, "is_ignored", None)
        return only_the_pom(Path(ws.root), _dir(top.path), is_ignored if callable(is_ignored) else None, lists)
    except Exception as e:  # noqa: BLE001 - 판단하지 못하면 오늘과 같게 둔다
        log.debug("pom-only check failed for %s: %s: %s", top.path, type(e).__name__, e)
        return False


def pom_only_tops(ws: Any, poms: list[PomInfo], tops: list[PomInfo], paths: bool = True) -> list[str]:
    """최상위 pom ``tops`` 중 pom만 있는 pom의 경로를 정렬해서 반환한다.
    모두 pom만 있는 pom이면 아무것도 빼지 않으므로 빈 목록을 반환한다. 예외를 던지지 않는다.
    ``paths``는 :func:`is_pom_only`의 것과 같다."""
    named = _named_by_others(ws, poms)                 # pom마다 한 번만 읽는다
    if named is None:
        return []
    lists = _byproducts()                              # 세지 않는 이름도 한 번만 읽는다
    out = sorted(t.path for t in tops if t.path != "pom.xml" and is_pom_only(ws, t, poms, named, lists, paths))
    return out if len(out) < len(tops) else []
