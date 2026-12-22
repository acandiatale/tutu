"""빌드가 성공한 뒤 부모 체인이 관리하는 버전 표기를 지울 계획을 세우고 pom에 적용하는 모듈.
지운 것은 관리 버전과의 관계(same, older, newer, unknown)별로 다시 되돌릴 수 있다.

Entry points (the border with the engine, `sbmig/loop/orchestrator.py`):

    has_tidy_candidates(ws, cfg, *, mode) -> bool                       # poms only, no Maven; True when in doubt
    plan_version_tidy(ws, cfg, effective, *, mode) -> TidyPlan          # never raises, never writes
    apply_version_tidy(ws, plan, *, relations=ALL_RELATIONS) -> list[str]   # sorted rel paths changed

`effective` is the capture of the FINAL tree in the shape of `sbmig.build.effective.load_effective`; only its
`by_module` entries (keyed by g:a) are used. A pom whose module is not in it, or whose g:a another project pom
shares, is left whole (no row of any kind). The engine snapshots the pom bytes, applies everything, builds, and
puts classes back by restoring the snapshot and applying a subset of relations: applying any subset on the
pre-tidy tree gives exactly that subset's part of the full result. Levels: same < older < newer = unknown. A row
that is right only once another row is applied carries the higher class (its `relation` is that class).

Principle: an edit the tidy cannot fully account for, or that no build of the run can confirm, is not made.
What is planned (mode `any`; `gte` plans `same` and `older` only):
* `dependency`: the `<version>` of a dependency in the top-level `<dependencies>` whose g:a the module's capture
  manages. `managed` is the capture's value for the module, except when a planned override-property row changes
  it: a chain value differing from the captured one, and a planned override property of the pom's in-project chain
  whose value is the captured one, give the chain value (and at least that property row's class). Left with a
  note: an own provider entry whose resolved version is not the captured one, a g:a managed in a profile, a g:a
  named WITH a version inside a `<plugin>` of the same pom (processor paths, plugin dependencies). Versions inside
  `<profiles>` are never touched (no build of the run activates them).
* `management`: an own top-level `<dependencyManagement>` entry holding only groupId / artifactId / version
  (`PLAIN_MANAGEMENT`; scope, type, classifier, exclusions, optional = the entry stays, with a note). The capture
  shows the entry's own value, so the value it shadows comes from the parent chain facts
  (`ParentChainFacts.managed_for` of the pom's company parent, without the Boot add-on). When the pom's in-project
  chain has any `<scope>import</scope>` entry, what lies under the entry is unknown (Maven lets the project's own
  import win over the inherited management): every own entry of that chain stays, with a note. Unknown underneath,
  or an ancestor's own entry for the same g:a, or two plain entries of one g:a: the entry stays. The edit finds the
  node by the planner's key (plain entries only, the planner's index).
* `property`: a property overriding a parent chain property (`override_name_sets`), once no pom references it,
  with the chain's value in `managed` and the relation of the two values; a property only removed versions
  referenced, and an orphan version-like property (`VERSION_LIKE_RE`, only with chain facts): no `managed`. Only
  top-level `<properties>`; a name referenced outside the poms stays.
Never touched: protected keys, own modules, `system` scope, a classifier or non-jar type, plugins, an unresolvable
`${…}`. Contract: docs/INTERFACES.md "v2.1z-cq".
"""
from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sbmig.core.config import Config
from sbmig.core.models import TidiedVersion
from sbmig.plan.versions import compare_versions

from .pom_editor import PomEditError, PomEditor
from .restructurer import (
    JAVA_PROPS,
    VERSION_LIKE_RE,
    chain_managed_for,
    manages_boot_from_facts,
    names_referenced_outside_poms,
    override_name_sets,
    own_module_keys,
    pom_chain,
    protected_keys,
    resolve_version,
)

log = logging.getLogger("sbmig.restructure.version_tidy")

ALL_RELATIONS: tuple[str, ...] = ("same", "older", "newer", "unknown")
LEVEL = {"same": 0, "older": 1, "newer": 2, "unknown": 2}
# 통째로 지워도 되는 관리 항목의 자식 이름. scope, type, exclusions가 있으면 지우면 의미가 바뀐다
PLAIN_MANAGEMENT = frozenset({"groupId", "artifactId", "version"})


@dataclass
class _Edit:
    """pom 안의 지울 위치 하나를 담는 클래스."""
    row: TidiedVersion
    where: str                    # dependency | management | property
    group: str = ""
    artifact: str = ""
    index: int = 0                # 같은 열쇠의 선언 중 몇 번째인지
    raw: str = ""                 # 지울 때 확인하는 원래 텍스트


@dataclass
class TidyPlan:
    """빌드 뒤 버전 정리 계획을 담는 클래스.
    ``skipped``가 비어 있지 않으면 계획하지 않은 것이다(no-capture, mode-off, error)."""
    rows: list[TidiedVersion] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    skipped: str = ""
    mode: str = ""
    edits: list[_Edit] = field(default_factory=list, repr=False)

    @property
    def empty(self) -> bool:
        """지울 것이 하나도 없으면 True를 반환한다."""
        return not self.rows

    def rows_of(self, relations: Iterable[str]) -> list[TidiedVersion]:
        """지울 버전 가운데 관리 버전과의 관계(same, older, newer, unknown)가 ``relations``에 있는 것만 반환한다."""
        want = set(relations)
        return [r for r in self.rows if r.relation in want]


def relation_of(managed: str, written: str) -> str:
    """pom에 쓰인 버전이 부모 체인이 관리하는 버전보다 낮은지 높은지 비교한다. 지웠을 때 버전이 어떻게 바뀌는지 알 수 있다.
    ``older``는 쓰인 버전이 더 낮아 지우면 올라가는 것, ``newer``는 더 높아 지우면 내려가는 것이다.
    같으면 ``same``, 비교할 수 없으면 ``unknown``이다."""
    if managed and managed == written:
        return "same"
    cmp = compare_versions(managed or None, written or None)
    if cmp is None:
        return "unknown"
    return "same" if cmp == 0 else "older" if cmp > 0 else "newer"


def _higher(own: str, other: str) -> str:
    """두 관계 중 등급이 높은 것을 반환한다. 같으면 ``own``이다."""
    return other if LEVEL[other] > LEVEL[own] else own


def _is_import(ed: PomEditor, el: Any) -> bool:
    """BOM을 가져오는 관리 항목(``<scope>import</scope>``)이면 True를 반환한다. 버전 하나가 아니라서 정리하지 않는다."""
    return (ed.text_of(el, "scope") or "") == "import"


def _is_plain_entry(ed: PomEditor, el: Any) -> bool:
    """관리 항목에 좌표와 버전만 있으면 True를 반환한다. 이런 항목은 통째로 지워도 버전 말고는 바뀌는 것이 없다."""
    return {ed.local_name(x) for x in ed.children(el)} <= PLAIN_MANAGEMENT


def _plain_entries(ed: PomEditor, group: str, artifact: str) -> list[Any]:
    """이 pom에서 통째로 지워도 되는 g:a의 관리 항목을 선언 순서대로 반환한다.
    같은 g:a가 여러 번 선언돼 있어도 계획 때 정한 항목을 순서로 다시 찾는다."""
    return [el for el in ed.dependency_elements(True)
            if ed.text_of(el, "groupId") == group and ed.text_of(el, "artifactId") == artifact
            and _is_plain_entry(ed, el)]


def _profile_manages(ed: PomEditor, key: str) -> bool:
    """pom의 프로필 가운데 이 g:a의 버전을 관리하는 것이 있으면 True를 반환한다.
    프로필이 켜지면 관리 버전이 달라질 수 있어서, 이런 g:a의 버전은 지우지 않는다."""
    for prof in ed.children(ed.child(ed.root, "profiles"), "profile"):
        for d in ed.children(ed.find_in(prof, "dependencyManagement/dependencies"), "dependency"):
            if f"{ed.text_of(d, 'groupId') or ''}:{ed.text_of(d, 'artifactId') or ''}" == key:
                return True
    return False


def _plugin_pinned(ed: PomEditor) -> set[str]:
    """``<plugin>`` 안에서 버전과 함께 적힌 g:a 집합을 반환한다. processor path와 플러그인 의존성이다."""
    out: set[str] = set()
    for plugin in ed.root.iter():
        if not isinstance(plugin.tag, str) or ed.local_name(plugin) != "plugin":
            continue
        for el in plugin.iter():
            if el is plugin or not isinstance(el.tag, str):
                continue
            g, a, v = ed.text_of(el, "groupId"), ed.text_of(el, "artifactId"), ed.text_of(el, "version")
            if g and a and v and ed.local_name(el) != "plugin":
                out.add(f"{g}:{a}")
    return out


def _project_poms(ws: Any) -> list[str]:
    """정리할 프로젝트 pom의 경로를 반환한다. ``src/`` 아래의 pom은 빌드에 쓰는 pom이 아니라서 뺀다."""
    return [p for p in ws.pom_files() if "/src/" not in f"/{p}"]


# ====================================================================== 캡처 전에 pom만 보는 검사
def has_tidy_candidates(ws: Any, cfg: Config, *, mode: str) -> bool:
    """Maven 없이 pom만 읽어 정리할 후보가 하나라도 있는지 반환한다.
    모드가 any, gte가 아니면 False다. 판단하지 못하면 True를 반환한다. 예외를 던지지 않는다.

    A candidate: an explicit version on a top-level dependency that is not protected / own / system /
    classifier / non-jar; a plain own management entry with a version (not protected / own, not an import); or a
    top-level property with a version-like value or a name ending `.version` / `-version`."""
    if mode not in ("any", "gte"):
        return False
    try:
        eds: dict[str, PomEditor] = {}
        for p in _project_poms(ws):
            try:
                eds[p] = PomEditor(ws.abs(p))
            except PomEditError:
                continue
        protected = protected_keys(cfg)
        own = own_module_keys(eds)
        for ed in eds.values():
            for el in ed.dependency_elements(False):
                g = ed.gav_of(el)
                if g.version and g.key not in protected and g.key not in own and (g.scope or "") != "system" \
                        and (g.type or "jar") == "jar" and not g.classifier:
                    return True
            for el in ed.dependency_elements(True):
                g = ed.gav_of(el)
                if g.version and not _is_import(ed, el) and _is_plain_entry(ed, el) \
                        and g.key not in protected and g.key not in own:
                    return True
            for name, value in ed.properties().items():
                if name in JAVA_PROPS:
                    continue
                if name.endswith((".version", "-version")) or VERSION_LIKE_RE.match((value or "").strip()):
                    return True
        return False
    except Exception as e:  # noqa: BLE001 - 판단하지 못하면 캡처를 하도록 True를 반환한다
        log.warning("version tidy candidate scan failed: %s: %s", type(e).__name__, e)
        return True


# ====================================================================== 계획
def plan_version_tidy(ws: Any, cfg: Config, effective: dict[str, Any] | None, *, mode: str) -> TidyPlan:
    """최종 트리의 effective pom 캡처로 지울 버전 표기를 계획해 반환한다.
    캡처가 없거나 모드가 any, gte가 아니면 ``skipped``를 채워 반환한다. 예외를 던지지 않고 파일을 쓰지 않는다."""
    plan = TidyPlan(mode=mode)
    if mode not in ("any", "gte"):
        plan.skipped = "mode-off"
        return plan
    if not isinstance(effective, dict) or not isinstance(effective.get("by_module"), dict) \
            or not effective.get("by_module"):
        plan.skipped = "no-capture"
        plan.notes.append("no effective pom of the final tree: nothing is removed")
        return plan
    try:
        _plan(ws, cfg, effective, plan)
    except Exception as e:  # 프로젝트 파일은 믿을 수 없다. 계획이 실패해도 실행은 계속한다
        log.warning("version tidy planning failed: %s: %s", type(e).__name__, e, exc_info=True)
        return TidyPlan(mode=mode, skipped="error", notes=[f"planning failed: {type(e).__name__}: {e}"[:300]])
    return plan


def _load_facts(cfg: Config) -> Any:
    """사내 부모 체인이 관리하는 버전과 속성을 읽는다. 읽지 못하면 None이고, effective pom 캡처만으로 판단한다."""
    try:
        from sbmig.build import parent_chain
        return parent_chain.load_parent_chain_facts(cfg)
    except Exception as e:  # noqa: BLE001 - 부모 체인 정보는 보조 자료다
        log.debug("parent chain facts unavailable: %s", e)
        return None


@dataclass
class _Dep:
    """의존성 행 후보 하나를 담는 클래스."""
    pom: str
    key: str
    group: str
    artifact: str
    index: int
    raw: str
    explicit: str
    captured: str
    chain: str                    # 부모 체인의 값. 모르면 빈 문자열
    provider: str | None          # 버전을 정하는 자기 관리 항목이 있는 pom


def _plan(ws: Any, cfg: Config, effective: dict[str, Any], plan: TidyPlan) -> None:
    """``plan_version_tidy``의 본문이다. 부모 체인이 이미 관리해서 pom에 쓸 필요가 없는 버전을 찾아 ``plan``에 채운다.
    자기 관리 항목, ``<dependencies>``의 버전, 버전 속성을 차례로 본다. 셋은 서로 영향을 주므로 결과가 같아질 때까지 계산한다.
    관리 버전을 확실히 알 수 없는 것은 남기고 이유를 노트로 쓴다. 예외를 막지 않는다."""
    allowed = {"same", "older"} if plan.mode == "gte" else set(ALL_RELATIONS)
    eds: dict[str, PomEditor] = {}
    for p in _project_poms(ws):
        try:
            eds[p] = PomEditor(ws.abs(p))
        except PomEditError as e:
            plan.notes.append(f"skipped unparsable pom {p}: {e}"[:300])
    facts = _load_facts(cfg)
    have_facts = facts is not None and not getattr(facts, "empty", True)
    protected = protected_keys(cfg)
    own = own_module_keys(eds)
    by_module: dict[str, Any] = effective.get("by_module") or {}

    chains: dict[str, list[str]] = {p: [q for q in pom_chain(ws, p) if q in eds] for p in eds}
    props_of: dict[str, dict[str, str]] = {}
    for p in eds:
        props: dict[str, str] = {}
        for q in reversed(chains[p]):               # 조상 속성부터 쌓고 자기 속성으로 덮어쓴다
            props.update(eds[q].properties())
        props_of[p] = props

    def module_managed(p: str) -> dict[str, str] | None:
        ed = eds[p]
        aid = ed.artifact_id() or ""
        mod = by_module.get(f"{ed.effective_group_id()}:{aid}")
        if mod is None and aid:
            hits = [v for k, v in by_module.items() if k.split(":")[-1] == aid]
            mod = hits[0] if len(hits) == 1 else None
        if not isinstance(mod, dict):
            return None
        return dict(mod.get("managed") or {})

    eff_of: dict[str, dict[str, str] | None] = {p: module_managed(p) for p in eds}
    # 같은 g:a의 pom이 둘이면 어느 캡처가 어느 pom 것인지 알 수 없다. 둘 다 그대로 둔다
    ga_count: dict[str, int] = {}
    for ed in eds.values():
        ga = f"{ed.effective_group_id()}:{ed.artifact_id() or ''}"
        ga_count[ga] = ga_count.get(ga, 0) + 1
    for p, ed in eds.items():
        if ga_count[f"{ed.effective_group_id()}:{ed.artifact_id() or ''}"] > 1 and eff_of[p] is not None:
            eff_of[p] = None
            plan.notes.append(f"{p}: another pom of the project has the same coordinates, left as it is")
        elif eff_of[p] is None:
            plan.notes.append(f"{p}: not in the effective pom of the final tree, left as it is")
    captured = {p for p, m in eff_of.items() if m is not None}
    chain_m: dict[str, dict[str, str]] = {
        p: (chain_managed_for(facts, ws, eds[p], p, own=True) if have_facts else {}) for p in captured}

    def own_entry(q: str, key: str) -> Any:
        ed = eds[q]
        for el in ed.dependency_elements(True):
            if ed.gav_of(el).key == key and not _is_import(ed, el):
                return el
        return None

    def chain_imports(p: str) -> list[str]:
        return [f"{eds[q].gav_of(el).key} ({q})" for q in chains[p]
                for el in eds[q].dependency_elements(True) if _is_import(eds[q], el)]

    edits: list[_Edit] = []
    # ---------------------------------------------------------------- 자기 <dependencyManagement> 항목
    for q in sorted(captured):
        ed, eff = eds[q], eff_of[q] or {}
        imports = chain_imports(q)
        counts: dict[str, int] = {}
        for el in ed.dependency_elements(True):
            if _is_plain_entry(ed, el):
                k = ed.gav_of(el).key
                counts[k] = counts.get(k, 0) + 1
        for el in ed.dependency_elements(True):
            g = ed.gav_of(el)
            if _is_import(ed, el) or not g.version or not g.group_id or not g.artifact_id:
                continue
            if g.key in protected or g.key in own or "${" in g.group_id + g.artifact_id:
                continue
            explicit = resolve_version(ed, g.version, props_of[q])
            if explicit is None:
                continue
            if imports:
                # 프로젝트의 import BOM이 상속한 관리보다 이길 수 있다. 아래에 무엇이 있는지 모른다
                plan.notes.append(f"{q}: dependencyManagement {g.key} {explicit} left: the project imports "
                                  f"{', '.join(imports)}, so the version underneath is unknown")
                continue
            under = chain_m[q].get(g.key, "")
            if not under:
                if not have_facts:
                    plan.notes.append(f"{q}: dependencyManagement {g.key} {explicit} left: the version it shadows "
                                      "is unknown (no parent chain facts)")
                continue                                  # 아무도 관리하지 않는다. 프로젝트가 관리하는 라이브러리다
            if not _is_plain_entry(ed, el):
                extra = sorted({ed.local_name(x) for x in ed.children(el)} - PLAIN_MANAGEMENT)
                plan.notes.append(f"{q}: dependencyManagement {g.key} {explicit} left: the entry also carries "
                                  f"{', '.join(f'<{x}>' for x in extra)}")
                continue
            if counts.get(g.key, 0) > 1:
                plan.notes.append(f"{q}: dependencyManagement {g.key} left: declared more than once")
                continue
            if any(own_entry(a, g.key) is not None for a in chains[q][1:]):
                continue                                  # 프로젝트 조상도 관리한다. 프로젝트가 관리하는 라이브러리다
            if eff.get(g.key) and eff[g.key] != explicit:
                plan.notes.append(f"{q}: dependencyManagement {g.key} {explicit} left: the effective pom shows "
                                  f"{eff[g.key]} (another declaration governs it)")
                continue
            rel = relation_of(under, explicit)
            if rel not in allowed:
                continue
            row = TidiedVersion(pom=q, key=g.key, kind="management", version=explicit, managed=under, relation=rel)
            edits.append(_Edit(row, "management", g.group_id, g.artifact_id, 0, g.version.strip()))

    # ---------------------------------------------------------------- <dependencies>의 명시 버전 후보
    deps: list[_Dep] = []
    for p in sorted(captured):
        ed, eff = eds[p], eff_of[p] or {}
        pinned = _plugin_pinned(ed)
        counts: dict[str, int] = {}
        for el in ed.dependency_elements(False):
            g = ed.gav_of(el)
            idx = counts.get(g.key, 0)
            counts[g.key] = idx + 1
            if not g.version or g.key in protected or g.key in own or (g.scope or "") == "system":
                continue
            if (g.type or "jar") != "jar" or g.classifier or "${" in g.group_id + g.artifact_id:
                continue
            m_eff = eff.get(g.key)
            if not m_eff:
                continue                                  # 아무도 관리하지 않는다
            explicit = resolve_version(ed, g.version, props_of[p])
            if explicit is None:
                continue
            if g.key in pinned:
                plan.notes.append(f"{p}: {g.key} {explicit} left: a plugin of the same pom names it with a version")
                continue
            if any(_profile_manages(eds[q], g.key) for q in chains[p]):
                plan.notes.append(f"{p}: {g.key} {explicit} left: a profile's dependencyManagement manages it")
                continue
            provider = next((q for q in chains[p] if own_entry(q, g.key) is not None), None)
            if provider is not None:
                pg = eds[provider].gav_of(own_entry(provider, g.key))
                if pg.classifier or (pg.type or "jar") != "jar":
                    continue
                own_v = resolve_version(eds[provider], pg.version or "", props_of[provider])
                if own_v != m_eff:
                    plan.notes.append(f"{p}: {g.key} {explicit} left: the effective pom shows {m_eff}, "
                                      f"the entry in {provider} says {own_v or '-'}")
                    continue
            chain_v = "" if provider is not None else chain_m[p].get(g.key, "")
            deps.append(_Dep(p, g.key, g.group_id, g.artifact_id, idx, g.version.strip(), explicit, m_eff, chain_v,
                             provider))

    # ---------------------------------------------------------------- 속성과 맞물린 관계를 고정될 때까지 정한다
    # 덮어쓰는 속성 행이 지워지면 그 속성으로 정해지던 관리 버전이 체인의 값으로 바뀐다
    prop_edits: list[_Edit] = []
    dep_edits: list[_Edit] = []
    mgmt_rows = {(e.row.pom, e.row.key): e.row for e in edits}
    for _round in range(6):
        override_rows = {(e.row.pom, e.row.key): e.row for e in prop_edits if e.row.managed}
        new_dep_edits: list[_Edit] = []
        for d in deps:
            managed, cls_floor = d.captured, "same"
            # 버전을 정하던 자기 관리 항목도 지우면 그 항목 아래의 값이 된다. 둘 중 높은 등급을 따른다
            mrow = mgmt_rows.get((d.provider, d.key)) if d.provider is not None else None
            if mrow is not None:
                managed, cls_floor = mrow.managed, mrow.relation
            elif d.chain and d.chain != d.captured:
                for q in chains[d.pom]:
                    hit = next((r for (pq, _k), r in override_rows.items()
                                if pq == q and r.version == d.captured), None)
                    if hit is not None:
                        managed, cls_floor = d.chain, hit.relation
                        break
            rel = relation_of(managed, d.explicit)
            if rel not in allowed:
                continue
            row = TidiedVersion(pom=d.pom, key=d.key, kind="dependency", version=d.explicit, managed=managed,
                                relation=_higher(rel, cls_floor))
            new_dep_edits.append(_Edit(row, "dependency", d.group, d.artifact, d.index, d.raw))
        new_prop_edits = _plan_properties(ws, cfg, eds, props_of, facts, have_facts, edits + new_dep_edits,
                                          allowed, captured, notes=None)
        same = ([(e.row.pom, e.row.key, e.row.relation, e.row.managed) for e in new_dep_edits + new_prop_edits]
                == [(e.row.pom, e.row.key, e.row.relation, e.row.managed) for e in dep_edits + prop_edits])
        dep_edits, prop_edits = new_dep_edits, new_prop_edits
        if same:
            break
    # 마지막 계산에서 노트를 남긴다
    prop_edits = _plan_properties(ws, cfg, eds, props_of, facts, have_facts, edits + dep_edits, allowed,
                                  captured, notes=plan.notes)
    plan.edits = edits + dep_edits + prop_edits
    order = {"management": 0, "dependency": 1, "property": 2}
    plan.edits.sort(key=lambda e: (e.row.pom, order[e.where]))
    plan.rows = [e.row for e in plan.edits]


def _texts_at(ws: Any, eds: dict[str, PomEditor], edits: list[_Edit], level: int) -> list[str]:
    """버전을 지운 뒤의 pom 텍스트를 파일을 바꾸지 않고 미리 만든다. 어떤 버전 속성이 더는 쓰이지 않는지 볼 때 쓴다.
    ``level``은 ``LEVEL``의 등급이다. 그 등급까지의 편집만 적용한다."""
    out: list[str] = []
    for p, ed in eds.items():
        mine = [e for e in edits if e.row.pom == p and LEVEL[e.row.relation] <= level]
        if not mine:
            out.append(ed.to_string())
            continue
        try:
            copy = PomEditor(ws.abs(p))
        except PomEditError:
            out.append(ed.to_string())
            continue
        for e in mine:
            _apply_edit(copy, e)
        out.append(copy.to_string())
    return out


def _plan_properties(ws: Any, cfg: Config, eds: dict[str, PomEditor], props_of: dict[str, dict[str, str]],
                     facts: Any, have_facts: bool, versions: list[_Edit], allowed: set[str], captured: set[str], *,
                     notes: list[str] | None) -> list[_Edit]:
    """버전 속성 중 지울 것의 편집 목록을 반환한다. 캡처에 있는 pom에 정의된 최상위 속성만 본다.
    값은 다른 속성을 풀어서 비교한다. ``notes``를 주면 남기는 이유를 적는다.

    Repeated until stable: a property removed here can leave another one dead (`<a>${b}</a>`)."""
    original = [ed.to_string() for ed in eds.values()]

    def manages_boot() -> bool:
        v = cfg.artifacts.parent_manages_spring_boot
        return v if isinstance(v, bool) else manages_boot_from_facts(facts)[0]

    chain_names, parent_names = override_name_sets(cfg, facts if have_facts else None, manages_boot)
    overrides = chain_names | parent_names
    chain_props: dict[str, str] = dict(getattr(facts, "properties", None) or {}) if have_facts else {}
    chain_refs = set(getattr(facts, "referenced_properties", None) or ()) if have_facts else set()

    def one_pass(extra: list[_Edit], say: Any) -> list[_Edit]:
        edits = versions + extra
        texts = {lv: _texts_at(ws, eds, edits, lv) for lv in (0, 1, 2)}

        def first_free(name: str) -> int | None:
            ref = f"${{{name}}}"
            return next((lv for lv in (0, 1, 2) if not any(ref in t for t in texts[lv])), None)

        def dependent_relation(name: str, level: int) -> str:
            # 이 속성을 참조하던 지운 항목 중 그 등급의 관계를 쓴다
            ref = f"${{{name}}}"
            rels = [e.row.relation for e in edits if ref in e.raw and LEVEL[e.row.relation] == level]
            return rels[0] if rels else {0: "same", 1: "older", 2: "newer"}[level]

        cands: list[tuple[str, str, str, str, str, str]] = []   # (pom, 이름, 원래 값, 푼 값, 관계, 관리 값)
        for p, ed in eds.items():
            if p not in captured:
                continue                                  # 캡처에 없는 pom은 그대로 둔다
            for name, value in ed.properties().items():
                if name in JAVA_PROPS:
                    continue
                value = (value or "").strip()
                resolved = resolve_version(ed, value, props_of[p]) if value else None
                ref = f"${{{name}}}"
                free = first_free(name)
                if name in overrides:
                    if free is None:
                        say(f"{p}: property {name} kept: still referenced")
                        continue
                    if resolved is None:
                        say(f"{p}: property {name} kept: its value {value} cannot be resolved")
                        continue
                    chain_v = chain_props.get(name, "")
                    own_rel = relation_of(chain_v, resolved) if chain_v else "unknown"
                    if own_rel not in allowed:
                        continue
                    rel = _higher(own_rel, dependent_relation(name, free)) if free else own_rel
                    cands.append((p, name, value, resolved, rel, chain_v))
                    continue
                if free is None or name in chain_props or name in chain_refs:
                    continue
                if any(ref in t for t in original):
                    # 지운 항목만 참조하던 속성이다
                    cands.append((p, name, value, resolved or value, dependent_relation(name, free), ""))
                elif have_facts and VERSION_LIKE_RE.match(value):
                    cands.append((p, name, value, value, "same", ""))        # 아무도 참조하지 않는 속성
        if not cands:
            return []
        used = names_referenced_outside_poms(ws, sorted({c[1] for c in cands}), eds.keys())
        out: list[_Edit] = []
        for p, name, value, resolved, rel, managed in cands:
            if name in used:
                say(f"{p}: property {name} kept: referenced outside the poms")
                continue
            row = TidiedVersion(pom=p, key=name, kind="property", version=resolved, managed=managed, relation=rel)
            out.append(_Edit(row, "property", raw=value))
        return out

    def quiet(_line: str) -> None:
        return None

    extra: list[_Edit] = []
    for _ in range(6):
        nxt = one_pass(extra, quiet)
        if [(e.row.pom, e.row.key, e.row.relation) for e in nxt] == \
                [(e.row.pom, e.row.key, e.row.relation) for e in extra]:
            break
        extra = nxt
    if notes is not None:
        return one_pass(extra, notes.append)
    return extra


# ====================================================================== 적용
def _apply_edit(ed: PomEditor, e: _Edit) -> bool:
    """편집 하나를 편집기에 적용한다. 대상이 계획 때와 다르면 손대지 않고 False를 반환한다."""
    if e.where == "dependency":
        same = [el for el in ed.dependency_elements(False)
                if ed.text_of(el, "groupId") == e.group and ed.text_of(el, "artifactId") == e.artifact]
        if e.index >= len(same):
            return False
        el = same[e.index]
        v = ed.text_of(el, "version")
        if v is None or v.strip() != e.raw:
            return False
        return bool(ed.remove_version(el))
    if e.where == "management":
        plain = _plain_entries(ed, e.group, e.artifact)
        if e.index >= len(plain):
            return False
        el = plain[e.index]
        if (ed.text_of(el, "version") or "").strip() != e.raw:
            return False
        cont = el.getparent()
        ed.remove_node(el)
        ed.remove_if_empty(cont)
        ed.remove_if_empty(ed.child(ed.root, "dependencyManagement"))
        return True
    if e.where == "property":
        props = ed.child(ed.root, "properties")
        for c in ed.children(props):
            if ed.local_name(c) == e.row.key and (c.text or "").strip() == e.raw:
                ed.remove_node(c)
                ed.remove_if_empty(props)
                return True
        return False
    return False


def apply_version_tidy(ws: Any, plan: TidyPlan, *, relations: Iterable[str] = ALL_RELATIONS) -> list[str]:
    """계획 중 주어진 관계의 편집을 작업 트리의 pom에 적용하고, 바뀐 pom의 상대 경로를 정렬해 반환한다.
    서식과 주석은 그대로 둔다. 커밋과 빌드는 하지 않는다. 파일을 쓰지 못하면 OSError를 던진다."""
    want = set(relations)
    by_pom: dict[str, list[_Edit]] = {}
    for e in plan.edits:
        if e.row.relation in want:
            by_pom.setdefault(e.row.pom, []).append(e)
    changed: list[str] = []
    for p, edits in by_pom.items():
        try:
            ed = PomEditor(ws.abs(p))
        except PomEditError as ex:
            log.warning("version tidy: %s not applied: %s", p, ex)
            continue
        for e in edits:
            if not _apply_edit(ed, e):
                log.info("version tidy: %s %s %s not found as planned in %s", e.where, e.row.key, e.raw, p)
        if ed.changed:
            ed.save()
            changed.append(p)
    return sorted(changed)


__all__ = ["ALL_RELATIONS", "LEVEL", "PLAIN_MANAGEMENT", "TidyPlan", "apply_version_tidy", "has_tidy_candidates",
           "plan_version_tidy", "relation_of"]
