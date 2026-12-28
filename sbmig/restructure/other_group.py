"""다른 groupId로 선언된 사내 아티팩트가 설정에 있는 것과 같은 라이브러리인지 jar의 클래스로 확인하는 모듈.
같은 것이면 as-is pom의 선언을 정식 좌표로 바꿔 두고, 그 뒤 단계는 처음부터 정식 좌표로 선언된 것처럼 처리한다.

Contract: docs/INTERFACES.md "v2.1z-fv". The company repository holds one artifactId under many group ids, so a name
alone never decides: at least half of the declared jar's top-level classes must be in the official jar.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sbmig.plan.versions import version_lt

from .pom_editor import PomEditError, PomEditor, property_ref

log = logging.getLogger("sbmig.restructure")

MIN_SHARE = 0.5                        # 선언한 jar의 클래스 가운데 공식 jar에 있어야 하는 비율
MAX_JARS = 20                          # 재구성 한 번에 읽는 jar 수의 상한
MAX_SECONDS = 60.0                     # 그 jar들을 읽고 받는 데 쓰는 시간의 상한. 받기 전에 확인한다


class JarReader:
    """jar의 최상위 클래스 이름을 읽는 클래스. 로컬 저장소의 jar를 먼저 읽고, 없으면 저장소에서 받는다.
    같은 jar는 한 번만 읽는다. 읽지 못했거나 상한을 넘으면 None을 반환하고 예외를 던지지 않는다."""

    def __init__(self, cfg: Any, lookup: Any) -> None:
        self.cfg, self.lookup = cfg, lookup           # lookup은 RepositoryLookup을 돌려주는 함수다
        self.cache: dict[tuple[str, str, str], frozenset[str] | None] = {}
        self.spent = 0.0

    def __call__(self, g: str, a: str, v: str) -> frozenset[str] | None:
        from sbmig.build.fwindex import safe_coordinates

        key = (g, a, v)
        if key in self.cache:
            return self.cache[key]
        if not safe_coordinates(g, a, v) or len(self.cache) >= MAX_JARS or self.spent >= MAX_SECONDS:
            return None
        t0 = time.monotonic()
        try:
            self.cache[key] = self._load(g, a, v)
        except Exception as e:  # noqa: BLE001 - 읽지 못한 jar는 클래스를 모르는 것으로 둔다
            log.debug("in-house artifact: a jar could not be read: %s", type(e).__name__)
            self.cache[key] = None
        self.spent += time.monotonic() - t0
        return self.cache[key]

    def _load(self, g: str, a: str, v: str) -> frozenset[str] | None:
        from sbmig.build.fwindex import jar_classes, local_jar
        from sbmig.build.mvn import local_repo_path

        path, state = local_jar(Path(local_repo_path(self.cfg)), g, a, v)
        if state == "other":
            return None
        source: Any = path if state == "file" else None
        if source is None:
            fetch = getattr(self.lookup(), "jar_bytes", None)
            source = fetch(g, a, v) if callable(fetch) else None
        names = jar_classes(source) if source else None
        return frozenset(names) if names else None


@dataclass
class _Found:
    """다른 groupId로 선언된 좌표 하나를 담는다. ``refs``는 (pom, 참조) 목록, ``versions``는 풀어 낸 버전들이다."""
    spec: Any
    mandatory: bool
    refs: list[tuple[str, Any]] = field(default_factory=list)
    versions: set[str] = field(default_factory=set)
    plain: bool = True                 # 클래스가 든 보통 jar로만 선언했고 버전을 모두 알아냈다


def not_same_followup(key: str, official: str, why: str) -> str:
    """같은 라이브러리로 확인하지 못해 그대로 둔 선언의 인수인계 줄을 만든다. 한국어는 ``sbmig/report/i18n.py``에 있다."""
    return (f"`{key}` has the artifactId of the in-house artifact `{official}` under another group id and was left as "
            f"declared: {why} — if it is the same library, declare `{official}` instead")


def _shown(*parts: str | None) -> str:
    """로그에 쓸 좌표를 만든다. 좌표에 쓸 수 없는 글자가 있으면 ``?``로 쓴다."""
    from sbmig.build.fwindex import safe_coordinates

    return ":".join(p if p and safe_coordinates(p, p, p) else "?" for p in parts)


def _find(r: Any, c: Any, eds: dict[str, PomEditor], optional_only: bool) -> dict[str, _Found]:
    """설정에 있는 사내 아티팩트와 이름이 같고 groupId가 다른 선언을 ``g:a``별로 모은다.
    설정에 적힌 좌표(별칭 포함)와 프로젝트 자신의 모듈은 뺀다."""
    A = c.cfg.artifacts
    specs: dict[str, tuple[Any, bool]] = {}
    for s, mandatory in [*(() if optional_only else ((s, True) for s in A.mandatory)), *((s, False) for s in A.optional)]:
        specs.setdefault(s.artifact_id, (s, mandatory))
    known = r._protected_keys(c) | {x for s in A.mandatory for x in s.aliases}
    known |= r._own_keys(eds)
    found: dict[str, _Found] = {}
    loose: list[tuple[_Found, PomEditor, str]] = []
    for p, ed in eds.items():
        props: dict[str, str] = {}
        for q in reversed(r._chain(c, p)):
            props.update(eds[q].properties() if q in eds else {})
        for ref in ed.artifact_refs():
            g, _, a = ref.key.rpartition(":")
            if a not in specs:
                continue
            g = (r._resolve_version(ed, g, props) or "") if g else ""
            key = f"{g}:{a}"
            if not g or ref.key in known or key in known:
                continue
            spec, mandatory = specs[a]
            f = found.setdefault(key, _Found(spec, mandatory))
            f.refs.append((p, ref))
            if (ed.text_of(ref.element, "type") or "jar") != "jar" or \
                    (ed.text_of(ref.element, "scope") or "") in ("system", "import"):
                f.plain = False
            if ref.version:
                v = r._resolve_version(ed, ref.version, props)
                f.versions |= {v} if v else set()
                f.plain = f.plain and bool(v)
            else:
                loose.append((f, ed, key))
    for f, ed, key in loose:                          # 프로젝트에 버전이 하나도 없으면 as-is 빌드가 정한 버전을 쓴다
        if f.versions:
            continue
        data = r._asis_capture(c)
        if data:
            hit = r._asis_version(data, *r._capture_module(data.get("by_module") or {}, ed), key)
            f.versions |= {hit[0]} if hit else set()
    return found


def _official_version(r: Any, c: Any, spec: Any) -> str | None:
    """재구성이 이 사내 아티팩트에 쓰는 버전을 반환한다. 부모 체인의 버전 속성, 설정, 부모의 관리 버전 순으로 본다."""
    facts = r._chain_facts(c)
    props = dict(getattr(facts, "company_properties", None) or {})
    for n in r._spec_property_names(spec):
        if props.get(n) and "${" not in props[n]:
            return props[n]
    return spec.version or (getattr(facts, "managed", None) or {}).get(spec.key)


def adopt_other_groups(r: Any, c: Any, *, optional_only: bool = False) -> None:
    """다른 groupId로 선언된 사내 아티팩트를 확인하고, 같은 라이브러리면 모든 pom의 선언을 정식 좌표로 바꾼다.
    확인하지 못한 선언은 손대지 않고 인수인계 한 줄을 남긴다. 해당하는 선언이 없으면 아무 jar도 읽지 않는다.

    `r` is the Restructurer. Runs before any file moves, so the later steps (the mandatory filter of the back
    module, the optional bump) see an ordinary official declaration. A renamed mandatory one gets its configured
    version here: a module no later step aligns would otherwise name a version the official group id may not have."""
    if not (c.cfg.artifacts.optional or (c.cfg.artifacts.mandatory and not optional_only)):
        return
    eds: dict[str, PomEditor] = {}
    for p in r._project_poms(c):
        try:
            eds[p] = PomEditor(c.ws.abs(p))
        except PomEditError:
            continue
    found = _find(r, c, eds, optional_only)
    if not found:
        return
    read = JarReader(c.cfg, lambda: r._repo_lookup(c))
    floor = getattr(c.cfg.artifacts, "optional_version_policy", "floor") == "floor"
    dropped: list[tuple[str, str]] = []
    for key, f in sorted(found.items()):
        g, _, a = key.rpartition(":")
        spec = f.spec
        want = _official_version(r, c, spec)
        why, same = "", bool(f.versions) and f.plain and bool(want)
        if not same:
            log.info("in-house artifact %s: not read", _shown(g, a, next(iter(sorted(f.versions)), None)))
        for v in sorted(f.versions) if same else ():
            mine = read(g, a, v)
            official = read(spec.group_id, spec.artifact_id, want) if mine else None
            if not mine or not official:
                log.info("in-house artifact %s: not read", _shown(g, a, v))
                same, why = False, ""
                break
            n = len(mine & official)
            same = n / len(mine) >= MIN_SHARE
            if not same:
                why = f"only {n} of its {len(mine)} classes are in the in-house jar"
            elif floor and not f.mandatory and version_lt(want, v) is True:
                same, why = False, f"its version {v} is newer than the in-house {want}"
            log.info("in-house artifact %s: %d of %d classes are in %s: %s", _shown(g, a, v), n, len(mine),
                     _shown(spec.group_id, spec.artifact_id, want), "treated as it" if same else "left as it is")
            if not same:
                break
        if not same:
            c.followup(not_same_followup(key, spec.key, why or "the classes of the two jars could not be compared"))
            continue
        managed = {p for p, ref in f.refs if ref.section == "dependencyManagement"}
        for p, ref in f.refs:
            eds[p].rename_ref(ref.element, spec.group_id, spec.artifact_id)
            if f.mandatory and (ref.version or (ref.section == "dependencies" and not managed & set(r._chain(c, p)))):
                eds[p].set_ref_version(ref.element, spec.version)
                prop = property_ref(ref.version)
                if prop:
                    dropped.append((p, prop))
        for p in dict.fromkeys(p for p, _ in f.refs):
            c.note(f"{key} renamed to {spec.key} in {p} (its jar holds the classes of the in-house artifact)")
    r._drop_unused_properties(c, eds, dropped, why="only the renamed in-house artifact used it")
    for ed in eds.values():
        c.save(ed)
