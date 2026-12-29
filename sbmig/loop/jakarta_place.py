"""javax 라이브러리를 확인된 jakarta 빌드로 바꿀 때, 어느 pom의 어느 자리에 어떤 버전을 쓸지 정하고 고친다.
수정 루프의 사전 시도 ``sbmig-jakarta``가 쓴다. 어떤 빌드로 바꿀지는 수정 루프가 먼저 고른다.

`plan_item` / `plan_added` make one item of `BuildFixLoop._jakarta_plan`, `apply_item` edits the poms. Contract:
docs/INTERFACES.md "v2.1z-fd"; a declaration that reads a jar file (`<scope>system</scope>`): "v2.1z-gb"."""
from __future__ import annotations

import hashlib
import logging
import posixpath
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sbmig.core.models import GAV

if TYPE_CHECKING:                                       # pragma: no cover
    from sbmig.build.jakarta_discovery import JakartaBuild, JakartaDiscovery
    from sbmig.core.models import ErrorCluster
    from sbmig.loop.fixloop import BuildFixLoop

log = logging.getLogger("sbmig.loop.jakarta_place")

MAX_TREE_POMS = 400                                     # 어느 의존성이 라이브러리를 가져오는지 찾을 때 읽는 pom 수
MAX_TREE_DEPTH = 6
# sbmig가 system 선언 앞에 쓰는 주석의 문구다. 선언을 저장소 의존성으로 바꾸면 이 주석도 지운다
SYSTEM_COMMENT = "system scope keeps the build passing"


# ------------------------------------------------------------------ 버전을 정하는 곳
def _direct(ed: Any, key: str) -> list[Any]:
    return [e for e in ed.dependency_elements(False) if ed.gav_of(e).key == key]


def _managed(ed: Any, key: str) -> list[Any]:
    return [e for e in ed.dependency_elements(True) if ed.gav_of(e).key == key]


def _chain(loop: BuildFixLoop, pom: str) -> list[tuple[str, Any]]:
    """pom과 프로젝트 안의 부모 pom을 가까운 것부터 (경로, 편집기)로 반환한다. 읽지 못한 pom은 뺀다."""
    pairs = [(p, loop._pom_editor(p)) for p in loop._pom_chain(pom)]
    return [(p, ed) for p, ed in pairs if ed is not None]


def outside_version(loop: BuildFixLoop, key: str, module: str | None) -> str | None:
    """프로젝트가 상속하는 부모나 Boot BOM이 이 g:a에 정한 버전을 반환한다. 관리하지 않거나 모르면 None이다."""
    try:
        r = loop._versions()
        return r.managed_version(key, module) or r.boot_version(key, module) or None
    except Exception as e:  # noqa: BLE001 - 모르면 관리되지 않는 것으로 보고 버전을 직접 쓴다
        log.debug("managed version of %s unavailable: %s: %s", key, type(e).__name__, e)
        return None


def managed_build(loop: BuildFixLoop, d: JakartaDiscovery, b: JakartaBuild, version: str | None) -> JakartaBuild | None:
    """부모나 BOM이 정한 ``version``이 그 자체로 확인된 jakarta 빌드면 그 빌드를 반환한다.
    None이면 그 버전에 맡기면 안 된다는 뜻이다. javax 빌드이거나, jakarta 빌드인지 확인하지 못했다.

    `b` is the build the swap chose; its coordinates are the managed ones. The table names the first Jakarta release of
    its coordinates, so a managed version at or above it counts."""
    if not version or b.classifier:                     # classifier가 있으면 부모의 관리 항목이 적용되지 않는다
        return None
    if version == b.version:
        return b if b.verified else None
    from sbmig.build.jakarta_discovery import JakartaBuild, _Verifier
    from sbmig.plan.versions import compare_versions
    if b.from_table and (compare_versions(version, b.version) or 0) > 0:
        return JakartaBuild(b.group, b.artifact, version, source=b.source, verified=True, how=b.how)
    hit = next((x for x in d.builds if x.key == b.key and x.version == version and not x.classifier), None)
    if hit is None:
        cache = loop.__dict__.setdefault("_managed_builds", {})
        hit = cache.get((b.key, version))
        if hit is None:
            ok, how = False, "not asked"
            try:
                ok, how = _Verifier(loop._repository(), loop.cfg).verify(b.group, b.artifact, version, None)
            except Exception as e:  # noqa: BLE001 - 확인하지 못한 버전에는 맡기지 않는다
                log.debug("managed %s:%s not verified: %s: %s", b.key, version, type(e).__name__, e)
            hit = cache[(b.key, version)] = JakartaBuild(b.group, b.artifact, version, source=b.source, verified=ok,
                                                         how=how)
    return hit if hit.verified else None


# ------------------------------------------------------------------ jar 파일을 직접 읽는 선언
@dataclass
class SystemJar:
    """프로젝트 pom의 ``<scope>system</scope>`` 선언 하나를 담는 데이터 클래스.
    Maven은 이 선언의 버전을 보지 않고 ``path``의 파일을 읽는다. ``inside``는 그 파일이 프로젝트 안에 있는지다."""
    pom: str
    key: str
    path: str
    inside: bool


def is_system(ed: Any, el: Any) -> bool:
    """의존성 요소가 저장소가 아니라 ``<systemPath>``의 파일을 읽는 선언이면 True를 반환한다."""
    return (ed.text_of(el, "scope") or "") == "system" or bool(ed.text_of(el, "systemPath"))


def system_jars(loop: BuildFixLoop) -> list[SystemJar]:
    """프로젝트 pom들의 system scope 선언을 모두 찾아 읽는 파일의 경로를 풀어서 반환한다. 읽지 못한 pom은 뺀다.
    dependencyManagement 항목도 넣는다. 속성을 풀지 못한 경로는 pom에 쓰인 그대로 두고 프로젝트 밖으로 본다."""
    from sbmig.analyze.edges import resolve_system_path
    out: list[SystemJar] = []
    for raw in loop.ws.pom_files():
        pom = posixpath.normpath(raw.replace("\\", "/"))
        ed = loop._pom_editor(pom)
        if ed is None:
            continue
        props: dict[str, str] = {"project.version": ed.effective_version() or "",
                                 "project.artifactId": ed.artifact_id() or ""}
        for _p, x in reversed(_chain(loop, pom)):       # 부모 pom이 정한 속성까지 쓴다. 가까운 pom의 값이 이긴다
            props.update(x.properties())
        for el in [*ed.dependency_elements(False), *ed.dependency_elements(True)]:
            if not is_system(ed, el):
                continue
            text = ed.text_of(el, "systemPath") or ""
            path, inside = resolve_system_path(text, posixpath.dirname(pom), props, Path(loop.ws.root))
            out.append(SystemJar(pom, ed.gav_of(el).key, path or text, inside))
    return out


def digest(root: Path, rel: str) -> str:
    """프로젝트 안 파일의 SHA-1을 반환한다. 읽지 못하면 빈 문자열이다."""
    try:
        return hashlib.sha1((root / rel).read_bytes()).hexdigest()
    except OSError:
        return ""


def _jar_entries(root: Path, rel: str) -> frozenset[str] | None:
    """프로젝트 안 jar의 엔트리 이름을 반환한다. 읽지 못했거나 크기 상한을 넘으면 None이다.
    경로에 심볼릭 링크가 있으면 열지 않는다. 링크가 프로젝트 밖의 파일을 가리킬 수 있기 때문이다."""
    from sbmig.analyze.packaged import Caps, _open_zip
    from sbmig.build.class_provider import MAX_JAR_BYTES
    try:
        at = root
        for part in Path(rel).parts:
            at = at / part
            if part == ".." or at.is_symlink():
                return None
        if not at.is_file() or at.stat().st_size > MAX_JAR_BYTES:
            return None
        with at.open("rb") as fp:
            zf = _open_zip(fp, at.stat().st_size, Caps(archive_bytes=MAX_JAR_BYTES), at.name)
            try:
                return frozenset(i.filename for i in zf.infolist())
            finally:
                zf.close()
    except Exception as e:  # noqa: BLE001 - 깨진 jar는 읽지 못한 것으로 둔다
        log.debug("system jar %s not readable: %s: %s", rel, type(e).__name__, e)
        return None


def system_owner(loop: BuildFixLoop, classes: list[str]) -> tuple[SystemJar | None, str, list[str]]:
    """클래스가 실제로 들어 있는 jar 파일을 읽는 system 선언을 찾는다. 앞의 클래스부터 본다.
    (선언, 찾은 클래스, 그 클래스가 든 파일들)을 반환한다. 파일이 둘 이상이면 어느 것인지 알 수 없어 선언은 None이다.
    jar는 실행에서 한 번만 읽는다. 프로젝트 밖의 파일은 보지 않는다."""
    from sbmig.build.class_provider import class_entries, is_api_class
    names = [c for c in dict.fromkeys(classes) if c and not is_api_class(c)]
    decls = [s for s in system_jars(loop) if s.inside] if names else []
    cache: dict[str, frozenset[str] | None] = loop.__dict__.setdefault("_system_entries", {})
    root = Path(loop.ws.root)
    for s in decls:
        if s.path not in cache:
            cache[s.path] = _jar_entries(root, s.path)
    for cls in names:
        entries = class_entries(cls)
        hits = [s for s in decls if any(e in (cache[s.path] or ()) for e in entries)]
        if hits:
            files = list(dict.fromkeys(s.path for s in hits))
            one = len(files) == 1 and len({s.key for s in hits}) == 1
            return hits[0] if one else None, cls, files
    return None, "", []


def declared_as(loop: BuildFixLoop, lib: GAV, deps: list[tuple[str, GAV]]) -> dict[str, str]:
    """라이브러리를 선언한 pom과 그 pom에 쓰인 g:a를 반환한다. 보통은 라이브러리의 g:a 그대로다.
    어느 pom에도 그 g:a가 없으면 라이브러리의 jar 파일을 읽는 system 선언을 찾는다. 임시 좌표로 선언된 jar다.
    같은 파일인지는 경로와 내용으로 본다. 이름이 비슷하다는 이유로 고르지 않는다."""
    named = {p: lib.key for p, g in deps if g.key == lib.key}
    if named:
        return named
    root = Path(loop.ws.root)
    jars = [j for j in getattr(loop.profile, "bundled_jars", None) or [] if j.key == lib.key]
    if not jars:
        return {}
    out: dict[str, str] = {}
    for s in system_jars(loop):
        if not s.inside:
            continue
        for j in jars:
            sha = (j.sha1 or digest(root, j.path)).lower()
            copy = posixpath.join(posixpath.dirname(s.pom), "lib", posixpath.basename(j.path))
            if s.path == j.path or (digest(root, s.path) == sha if sha else s.path == copy):
                out.setdefault(s.pom, s.key)
    return out


def file_copies(loop: BuildFixLoop, path: str) -> tuple[list[str], str]:
    """(프로젝트 안에서 ``path``와 내용이 같은 jar 파일들, SHA-1)을 반환한다. ``path``가 맨 앞이다.
    모듈의 lib로 복사한 jar는 원래 폴더에도 남아 있을 수 있다."""
    root = Path(loop.ws.root)
    sha = digest(root, path)
    if not sha:
        return [path], ""
    size = (root / path).stat().st_size
    same = []
    for f in loop.ws.glob("*.jar"):
        rel = f.replace("\\", "/")
        try:
            if rel != path and (root / rel).stat().st_size == size and digest(root, rel) == sha:
                same.append(rel)
        except OSError:
            continue
    return [path, *sorted(same)], sha


# ------------------------------------------------------------------ 계획
def plan_item(loop: BuildFixLoop, pom: str, lib: GAV, b: JakartaBuild, d: JakartaDiscovery) -> dict[str, Any] | None:
    """이 라이브러리를 선언한 pom 하나를 어떻게 고칠지 정한다. 고칠 것이 없으면 None이다.
    버전은 지금 프로젝트가 쓰는 자리에 쓴다. 의존성의 버전, 속성, 프로젝트 안의 dependencyManagement 항목이다.
    프로젝트 밖의 부모나 BOM이 버전을 정하면, 그 버전이 확인된 jakarta 빌드일 때만 버전 없이 둔다.
    jar 파일을 읽는 system 선언이면 버전이 같아도 계획한다. 버전만 고쳐서는 읽는 파일이 바뀌지 않기 때문이다.

    `version` None = left to the outside manager (`managed` is its version); `own` = a direct declaration without a
    version gets its own; `system` (only for a system-scope declaration) = the `SystemJar` it reads today."""
    chain = _chain(loop, pom)
    if not chain or chain[0][0] != pom:
        return None
    ed = chain[0][1]
    direct, entry = _direct(ed, lib.key), _managed(ed, lib.key)
    inside = any(_managed(x, lib.key) for _p, x in chain)
    item: dict[str, Any] = {"pom": pom, "old": lib.key, "build": b, "version": b.version, "managed": "", "own": False}
    if inside:
        # 새 좌표의 관리 항목이 이미 있으면 그 버전은 이 빌드가 아닐 수 있다. 의존성에 버전을 직접 쓴다
        item["own"] = b.key != lib.key and any(_managed(x, b.key) for _p, x in chain)
    else:
        v = outside_version(loop, b.key, loop._coords(ed))
        hit = managed_build(loop, d, b, v)
        if hit is not None:
            item.update(build=hit, version=None, managed=v)
        item["own"] = hit is None
    if any(is_system(ed, e) for e in [*direct, *entry]):
        item["system"] = next((s for s in system_jars(loop) if s.pom == pom and s.key == lib.key), None)
        return item
    if b.key != lib.key or b.classifier:
        return item
    written = [v for v in (ed.gav_of(e).version for e in [*direct, *entry]) if v]
    for _p, x in chain:
        written = [x.resolve(v) or v for v in written]
    if any(v != item["version"] for v in written) or item["own"] and any(not ed.gav_of(e).version for e in direct):
        return item
    return None                                         # 부모 pom의 항목을 고치거나 이미 맞는 버전이다


def plan_added(loop: BuildFixLoop, c: ErrorCluster, lib: GAV, b: JakartaBuild, d: JakartaDiscovery
               ) -> tuple[dict[str, Any] | None, str]:
    """실패한 모듈의 pom이 선언하지 않은 라이브러리를 컴파일이 실패한 모듈의 pom에 직접 선언하는 계획을 만든다.
    Maven은 가까운 선언을 쓰므로, 좌표가 같으면 다른 라이브러리가 가져온 예전 빌드 대신 이 빌드가 쓰인다.
    좌표가 다르면 예전 빌드도 classpath에 남는다. 그래서 가져오는 의존성에서 예전 빌드를 뺀다.
    (계획, 하지 않은 이유)를 반환한다. 계획이 None이면 이유가 있다."""
    if any(f"{j.group_id}:{j.artifact_id}" == lib.key for j in getattr(loop.profile, "bundled_jars", None) or []):
        return None, "it is a jar inside the project"
    err = next((e for e in c.errors if e.file), None)
    pom = loop._nearest_pom(err.file.replace("\\", "/")) if err is not None else None
    ed = loop._pom_editor(pom) if pom else None
    if ed is None:
        return None, "the module that uses it is not known"
    pom = posixpath.normpath(pom.replace("\\", "/"))
    if any(_direct(x, lib.key) or (b.key == lib.key and _managed(x, lib.key)) for _p, x in _chain(loop, pom)):
        return None, "its own declaration was already changed"
    found = carriers(loop, pom, lib.key)
    if b.key != lib.key and not found:
        return None, "which dependency brings it in is not known"
    if b.key != lib.key and any(loop._is_framework_key(g.key) for g in found):
        return None, "a framework artifact brings it in"
    # 가져오는 의존성이 모두 provided면 새 선언도 provided다. 패키징에 새 jar가 들어가지 않게 한다
    scopes = {g.scope or "compile" for g in found}
    v = outside_version(loop, b.key, loop._coords(ed))
    inside = any(_managed(x, b.key) for _p, x in _chain(loop, pom))
    hit = None if inside else managed_build(loop, d, b, v)
    return {"pom": pom, "old": lib.key, "build": hit or b, "version": None if hit else b.version,
            "managed": (v or "") if hit else "", "own": True, "added": True, "old_version": lib.version or "",
            "through": [g.key for g in found], "scope": scopes.pop() if len(scopes) == 1 else "compile"}, ""


def carriers(loop: BuildFixLoop, pom: str, key: str) -> list[GAV]:
    """pom과 프로젝트 안 부모 pom의 의존성 가운데 라이브러리 ``key``를 가져오는 것을 반환한다.
    빌드가 받아 둔 로컬 저장소의 pom만 읽고 Maven은 실행하지 않는다. 빈 목록이면 찾지 못한 것이다."""
    from sbmig.build.class_provider import _versions_of
    from sbmig.restructure.pom_editor import PomEditor
    try:
        from sbmig.build.mvn import local_repo_path
        repo: Path = local_repo_path(loop.cfg)
    except Exception:  # noqa: BLE001
        return []
    own = {loop._coords(x): x for x in (loop._pom_editor(p) for p in loop.ws.pom_files()) if x is not None}
    cache: dict[str, list[GAV]] = {}

    def editor(g: GAV) -> Any:
        if g.key in own:
            return own[g.key]
        for v in reversed(_versions_of(repo, g)):
            f = repo.joinpath(*g.group_id.split("."), g.artifact_id, v, f"{g.artifact_id}-{v}.pom")
            try:
                if f.is_file():
                    return PomEditor(f)
            except Exception as e:  # noqa: BLE001 - 읽지 못한 pom은 가져오는 것이 없다고 본다
                log.debug("pom %s not readable: %s", f, e)
        return None

    def needs(g: GAV) -> list[GAV]:
        if g.coordinates not in cache:
            cache[g.coordinates] = []
            out: list[GAV] = []
            cur, seen = editor(g) if len(cache) <= MAX_TREE_POMS else None, 0
            while cur is not None and seen < MAX_TREE_DEPTH:      # 부모 pom이 선언한 의존성도 물려받는다
                for x in cur.dependencies():
                    if (x.scope or "compile") in ("compile", "runtime") and not x.optional:
                        grp = cur.effective_group_id() if x.group_id in ("${project.groupId}", "${groupId}") \
                            else cur.resolve(x.group_id)
                        v = cur.resolve(x.version) if x.version else None
                        out.append(x.model_copy(update={"group_id": grp or x.group_id,
                                                        "version": None if v and "${" in v else v}))
                parent = cur.get_parent()
                cur, seen = editor(parent) if parent is not None else None, seen + 1
            cache[g.coordinates] = out
        return cache[g.coordinates]

    def brings(start: GAV) -> bool:
        level, seen = [start], {start.key}
        for _ in range(MAX_TREE_DEPTH):
            level = [x for g in level for x in needs(g)]
            if any(x.key == key for x in level):
                return True
            level = [x for x in {x.key: x for x in level}.values() if x.key not in seen]
            seen |= {x.key for x in level}
        return False

    out: dict[str, GAV] = {}
    for _p, ed in _chain(loop, pom):
        for g in ed.dependencies():
            v = ed.resolve(g.version) if g.version else outside_version(loop, g.key, loop._coords(ed))
            g = g.model_copy(update={"version": None if v and "${" in v else v})
            if g.key not in out and g.scope != "test" and brings(g):
                out[g.key] = g
    return list(out.values())


# ------------------------------------------------------------------ 적용
def apply_item(loop: BuildFixLoop, i: dict[str, Any]) -> list[str]:
    """계획 하나를 pom에 적용하고 바꾼 pom 경로를 반환한다. dependencyManagement 항목은 고치고 지우지 않는다."""
    from sbmig.restructure.pom_editor import PomEditor
    b, pom = i["build"], i["pom"]
    ed = PomEditor(loop.ws.abs(pom))
    if i.get("added"):
        return _add(loop, ed, i)
    old = i["old"]
    og, _, oa = old.partition(":")
    direct, entries = _direct(ed, old), _managed(ed, old)
    for el in [*direct, *entries]:
        if is_system(ed, el):
            _drop_system(ed, el)
    if b.key != old or b.classifier:
        ed.replace_dependency(og, oa, GAV(group_id=b.group, artifact_id=b.artifact, classifier=b.classifier))
    changed = [pom]
    for el in [*direct, *entries]:
        if el.getparent() is None:
            continue                                    # 새 좌표가 이미 있어 예전 선언을 지웠다
        cur = ed.gav_of(el).version
        if i["version"] is None:
            ed.remove_version(el)
        elif el in entries or cur or i["own"]:
            home = _property_home(loop, pom, cur, old, i["version"]) if b.key == old else None
            if home is None:
                ed.set_ref_version(el, i["version"])
            elif home[0] == pom:
                ed.set_property(home[1], i["version"])
            else:
                up = PomEditor(loop.ws.abs(home[0]))
                if up.set_property(home[1], i["version"]):
                    up.save()
                    changed.append(home[0])
    ed.save()
    return changed


def _drop_system(ed: Any, el: Any) -> None:
    """선언이 파일 대신 저장소의 jar를 쓰게 한다. scope와 systemPath를 지우고 jar 파일은 그대로 둔다.
    예전 파일에 붙인 classifier와, sbmig가 이 선언 앞에 쓴 주석도 지운다."""
    for name in ("scope", "systemPath", "classifier"):
        ed.set_child_text(el, name, None)
    prev = el.getprevious()
    if prev is not None and not isinstance(prev.tag, str) and SYSTEM_COMMENT in (prev.text or ""):
        ed.remove_node(prev)


def _add(loop: BuildFixLoop, ed: Any, i: dict[str, Any]) -> list[str]:
    from lxml import etree
    b, pom, changed = i["build"], i["pom"], [i["pom"]]
    scope = i["scope"] if i["scope"] != "compile" else None
    ed.add_dependency(GAV(group_id=b.group, artifact_id=b.artifact, version=i["version"], classifier=b.classifier,
                          scope=scope))
    if b.key != i["old"]:
        og, _, oa = i["old"].partition(":")
        src = etree.fromstring(f"<exclusions><exclusion><groupId>{og}</groupId><artifactId>{oa}</artifactId></exclusion>"
                               "</exclusions>")
        for p, x in _chain(loop, pom):
            x = ed if p == pom else x
            els = [e for k in i["through"] for e in _direct(x, k)]
            for el in els:
                have = x.child(el, "exclusions")
                x.copy_into(have if have is not None else el, src[0] if have is not None else src)
            if els and p != pom:
                x.save()
                changed.append(p)
    ed.save()
    return changed


def _property_home(loop: BuildFixLoop, pom: str, version: str | None, key: str, new: str) -> tuple[str, str] | None:
    """버전이 ``${속성}``이면 그 속성을 정의한 프로젝트 pom과 속성 이름을 반환한다. 그 속성 값을 고치면 된다.
    None이면 의존성에 버전을 직접 쓴다. 버전이 속성이 아니거나, 속성이 프로젝트 밖에 있거나,
    같은 속성을 쓰는 다른 곳이 새 버전을 쓸 수 없을 때다."""
    from sbmig.restructure.pom_editor import property_ref
    prop = property_ref(version)
    if not prop:
        return None
    home = next((p for p, ed in _chain(loop, pom) if ed.has_property(prop)), None)
    if home is None:
        return None
    ref, uses, known, others = f"${{{prop}}}", 0, 0, set()
    for p in loop.ws.pom_files():
        ed = loop._pom_editor(p)
        if ed is None:
            continue
        uses += ed.to_string().count(ref)
        refs = [r for r in ed.artifact_refs() if (r.version or "").strip() == ref]
        known += len(refs)
        others |= {(r.group_id, r.artifact_id) for r in refs if r.key != key}
    if uses > known:
        return None                                     # 의존성이 아닌 곳에서도 쓰는 속성이다
    try:
        lookup = loop._repository() if others else None
        if any(new not in (lookup.versions(g, a) or []) for g, a in others):
            return None
    except Exception as e:  # noqa: BLE001 - 확인하지 못하면 다른 라이브러리의 버전을 바꾸지 않는다
        log.debug("versions of the other users of %s unavailable: %s: %s", ref, type(e).__name__, e)
        return None
    return home, prop
