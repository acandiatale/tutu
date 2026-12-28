"""프레임워크 업그레이드에서 바뀌는 pom들의 새 내용을 만드는 모듈. 파일에는 쓰지 않는다.

Contract: docs/FW-UPGRADE.md section 4, rules P2 to P6 (P1, choosing the target, is the pipeline's: the target
arrives in ``PomFacts``). Entry: ``plan_poms(root, summary, rules, facts)``; ``core_published(summary, facts)`` is
the U9 check for the caller. Edits go through ``sbmig.restructure.pom_editor.PomEditor`` on every pom
``modules.read_tree`` read (modules and in-tree parents); only changed poms are returned, in their own encoding.

Decisions where the document is silent (*sbmig*, named in the hand-over report):
- P2 also covers a `<parent>` that is a family artifact outside the tree, and family entries inside `<profiles>`;
  a version is never lowered; a property is changed where it is defined (nearest pom of the chain, once) only when
  every `${name}` use in the tree is a family version that is raised, else the literal goes on the dependency; a
  family dependency whose version is written nowhere in the tree (a parent outside the tree manages it) gets
  one `<dependencyManagement>` entry at the target in the topmost pom of its chain: the project's own management
  wins over the outside parent's, covers every module of the chain at once and also the family artifacts that
  arrive transitively, which an explicit version on each dependency would not; a
  version property whose name starts with a family prefix and that only the family uses (or nobody in the tree)
  is raised with it (a child overriding the framework parent's property);
- with `upgrade.group_id` set (`Framework.official`) a family element declared under another group id is moved to
  that group id in the same plan that raises its version, when `<official>:<artifactId>` is published at the
  target (`_move_groups`, item `GROUP_CHANGED`); every "is published at the target" answer asks under the
  official group id (`_Ctx.published`);
- an old build of the framework under another group id whose own name is not published officially is declared as
  the official artifact whose jar holds its classes (`_old_builds` decides from the jars, `_replace_old_builds`
  writes it as the last step, item `GROUP_CHANGED` reason `replaced`);
- after P2 a family dependency's `<classifier>` is removed only when the target version's classifier jar exists in
  no repository of the set (every one answered) nor the local repository and the plain jar exists (item
  `CLASSIFIER_REMOVED`); otherwise it stays, with item `CLASSIFIER_KEPT` and a reason of `CLASSIFIER_REASONS`
  unless the classifier jar was found (`_classifiers`, docs/FW-UPGRADE.md section 4); a classifier listed in
  `upgrade.drop_classifiers` is removed without asking (item `CLASSIFIER_REMOVED`, reason `configured`);
- P3 applies to every pom whose parent is not inside the tree (the reactor root and every other chain top). Under
  the starter parent `java.version` is set to the target Java version; with a kept parent the compiler settings go
  into an existing `maven-compiler-plugin` configuration of that pom, else into `maven.compiler.release` /
  `maven.compiler.parameters` properties (no plugin is declared without a version);
- P3 under a new starter parent: a pom that filters resources gets `useDefaultDelimiters=true` on
  maven-resources-plugin (the starter parent filters `@…@` only);
- P4 also removes a `dependencyManagement` entry of a Boot-managed artifact (own entries shadow the BOM) when the
  entry carries nothing but coordinates, version, scope and a jar type; a removed BOM-property override is kept
  while some pom still references it. A pin above the BOM's version stays (`newer_pins_kept`). In a chain whose
  parent outside the tree is kept (item `PARENT_KEPT`) nothing is removed: explicit versions get the BOM's
  version, a version-less dependency of a BOM artifact gets a management entry at the BOM's version in the
  chain's top pom (the outside parent's management would beat the imported BOM), property overrides and
  orphaned properties stay (the parent may manage or read them);
- a module whose kept XML uses a class of `boot.kept_class_libraries` (`PomFacts.kept_libraries`) gets that
  library unless its chain declares it (no version when the BOM manages it, else `runtime_versions`, else item
  `RUNTIME_DEPENDENCY`); a declared one keeps its version; a module in `PomFacts.datasource_kept` gets
  `boot.jdbc_library` the same way unless it declares it, gets the JDBC starter or declares that starter;
- P5 adds the Boot-managed artifacts of the rules (`boot.*`) without a version; only `boot.runtime_dependencies`
  take versions from `PomFacts.runtime_versions`;
- P6 sets `failOnMissingWebXml` in every `maven-war-plugin` of the web module's chain, or as the property of that
  name when no such plugin is declared;
- a web module that gets the jakarta JSTL pair loses the javax-era JSTL declarations (`knowledge/libraries/jstl.yml`)
  of its pom and its in-tree chain; a module whose JSPs use no JSTL keeps them;
- after P2 / P4 a version property whose every pre-edit reference was a version this plan removed or replaced,
  and that nothing references any more (poms, or other project files as Maven filtering would), is removed.
  Neither removal is counted yet (no count key) and neither is an item: the diff shows them.

Every step is linear in the size of the poms: reference counts come from one regex pass per text (`_refs`),
version and property edits change elements directly instead of the editor's mutators (each of which serialises
the whole document twice)."""
from __future__ import annotations

import logging
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

from lxml import etree

from sbmig.build.repo_versions import parse_version
from sbmig.core.jstl import javax_era_jstl
from sbmig.core.models import GAV, PluginInfo
from sbmig.fwupgrade.model import ITEM_CODES, Item, Module, PomFacts, PomPlan, Summary
from sbmig.fwupgrade.modules import (
    UNREADABLE_REASONS,
    Framework,
    Tree,
    child,
    configured_group,
    dep_key,
    dependency_elements,
    family_prefix,
    family_prefixes,
    managed_in_chain,
    own_artifacts,
    parse_pom_bytes,
    read_tree,
    safe_coordinate,
    safe_dir,
    safe_file,
    safe_name,
    text,
    unwritten_family_keys,
)
from sbmig.restructure.pom_editor import PomEditError, PomEditor, property_ref
from sbmig.restructure.restructurer import VERSION_LIKE_RE

log = logging.getLogger(__name__)

COMPILER = ("org.apache.maven.plugins", "maven-compiler-plugin")
WAR_PLUGIN = ("org.apache.maven.plugins", "maven-war-plugin")
_DEFAULTS = {
    "boot.parent": {"group_id": "org.springframework.boot", "artifact_id": "spring-boot-starter-parent"},
    "boot.bom": {"group_id": "org.springframework.boot", "artifact_id": "spring-boot-dependencies"},
    "boot.plugin": {"group_id": "org.springframework.boot", "artifact_id": "spring-boot-maven-plugin"},
    "boot.tomcat": {"group_id": "org.springframework.boot", "artifact_id": "spring-boot-starter-tomcat",
                    "scope": "provided"},
    "boot.jdbc_starter": {"group_id": "org.springframework.boot", "artifact_id": "spring-boot-starter-jdbc"},
    "boot.jasper": {"group_id": "org.apache.tomcat.embed", "artifact_id": "tomcat-embed-jasper", "scope": "provided"},
    "boot.jdbc_library": {"group_id": "org.springframework", "artifact_id": "spring-jdbc"},
}
RESOURCES_PLUGIN = ("org.apache.maven.plugins", "maven-resources-plugin")
# 확인할 대상이 아티팩트가 아니라 pom인 항목 코드. 내용이 같아도 pom마다 하나씩 남긴다
PER_POM_CODES = frozenset({"UNREADABLE", "PARENT_KEPT", "BOM_PIN_KEPT"})
_REF_RE = re.compile(r"\$\{([^${}]{1,200})\}")


def _max_xml_bytes(rules: Any) -> int:
    """읽을 XML 파일 하나의 최대 크기를 바이트로 반환한다. 규칙의 ``files.max_xml_kb``이고, 잘못된 값이면 4 MiB다."""
    try:
        kb = int(rules.get("files.max_xml_kb", 4096) or 4096)
    except (TypeError, ValueError):
        kb = 4096
    return max(1, kb) * 1024


def _refs(texts: Any) -> Counter[str]:
    """pom 텍스트들에서 ``${이름}`` 참조를 이름별로 센다.
    속성을 바꾸거나 지워도 다른 곳에 영향이 없는지 정할 때 이 수를 비교한다."""
    out: Counter[str] = Counter()
    for t in texts:
        out.update(_REF_RE.findall(t))
    return out


def _set_version(ed: PomEditor, el: Any, version: str) -> bool:
    """요소의 ``<version>`` 텍스트를 바꾼다. 문서 전체를 다시 직렬화하지 않는다. 바뀌었으면 True다."""
    v = ed.child(el, "version")
    if v is None or ((v.text or "").strip() == version and len(v) == 0):
        return False
    for k in list(v):
        v.remove(k)
    v.text = version
    return True


def _drop_version(ed: PomEditor, el: Any) -> bool:
    """요소의 ``<version>``을 지운다. 지웠으면 True다."""
    v = ed.child(el, "version")
    if v is None:
        return False
    ed.remove_node(v)
    return True


def _property_elements(ed: PomEditor) -> dict[str, list[Any]]:
    """pom의 맨 위 ``<properties>``에 있는 요소를 이름별로 반환한다. 같은 이름이 여러 번 있으면 모두 담는다."""
    out: dict[str, list[Any]] = {}
    for el in ed.children(ed.child(ed.root, "properties")):
        out.setdefault(ed.local_name(el), []).append(el)
    return out


def _drop_property(ed: PomEditor, els: list[Any]) -> None:
    """받은 속성 요소를 모두 지운다. 그래서 ``<properties>``가 비면 함께 지운다."""
    props = els[0].getparent() if els else None
    for el in els:
        ed.remove_node(el)
    ed.remove_if_empty(props)


def _coord(rules: Any, path: str) -> dict[str, str]:
    """규칙에서 아티팩트 좌표 하나를 읽는다. 값이 없거나 groupId나 artifactId가 빠졌으면 기본 좌표를 반환한다."""
    v = rules.get(path, None)
    return v if isinstance(v, dict) and v.get("group_id") and v.get("artifact_id") else dict(_DEFAULTS[path])


def _coords(rules: Any, path: str) -> list[dict[str, str]]:
    """규칙에서 아티팩트 좌표 목록을 읽는다. groupId나 artifactId가 빠진 것은 뺀다. 목록이 없으면 빈 목록이다."""
    v = rules.get(path, None)
    return [x for x in v if isinstance(x, dict) and x.get("group_id") and x.get("artifact_id")] \
        if isinstance(v, list) else []


def pom_bytes(ed: PomEditor) -> bytes:
    """편집기의 현재 내용을 저장할 때와 같은 바이트로 반환한다. 인코딩과 BOM을 원래대로 둔다."""
    return ed.to_bytes()


def core_published(summary: Summary, facts: PomFacts) -> bool:
    """core 아티팩트에 대상 버전 릴리스가 있으면 True를 반환한다. 없으면 업그레이드를 멈춰야 한다.
    공식 groupId를 설정했으면 그 groupId로 묻는다."""
    if not summary.group_id or not summary.core:
        return False
    try:
        return bool(facts.published(summary.release_group(), summary.core))
    except Exception:  # noqa: BLE001 - 조회 함수가 실패하면 릴리스가 없는 것으로 본다
        return False


class _Ctx:
    """pom 계획을 세우는 동안의 상태를 담는 클래스. pom마다의 편집기, 확인 항목, 개수를 모은다.
    각 단계는 이 편집기를 차례로 고친다. 마지막에 처음과 달라진 pom만 계획에 담긴다."""

    def __init__(self, tree: Tree, rules: Any, facts: PomFacts, fw: Framework):
        self.tree, self.rules, self.facts, self.fw = tree, rules, facts, fw
        self.eds: dict[str, PomEditor] = {}
        self.items: list[Item] = []
        self.counts = {"poms": 0, "family_versions": 0, "managed_versions": 0, "newer_pins_kept": 0,
                       "classifiers_removed": 0, "classifiers_kept": 0, "groups_changed": 0}
        # 공식 groupId로 옮긴 요소(id -> 요소). 요소를 붙잡아 두어야 id가 다른 요소에 다시 쓰이지 않는다
        self.moved: dict[int, Any] = {}
        self._seen_items: set[tuple[str, str, str]] = set()
        # 이번 계획 뒤 대상 버전에 있는 계열 의존성 요소(명시 버전을 올렸거나 이미 대상 버전이다)
        self.at_target: list[tuple[str, Any]] = []
        # starter parent를 새로 넣은 최상위 pom, 부모를 그대로 두고 BOM을 넣은 최상위 pom
        self.new_starter: set[str] = set()
        self.kept_parent: set[str] = set()
        self.pins_seen: set[tuple[str, str]] = set()
        # 올라온 그대로의 pom(경로 -> 루트 요소, 읽지 못하면 None). facts.asis_poms가 None이면 None이다
        self.asis: dict[str, Any] | None = None
        if facts.asis_poms is not None:
            limit = _max_xml_bytes(rules)
            self.asis = {rel: (parse_pom_bytes(data) if isinstance(data, bytes) and len(data) <= limit else None)
                         for rel, data in facts.asis_poms.items()}
        self._asis_props: dict[str, dict[str, str] | None] = {}
        self.removed_modules: set[str] = set()
        self.own_props: set[tuple[str, str]] = set()
        # 지운 버전이 ``${이름}``으로 참조하던 속성 이름과 그 횟수
        self.removed_refs: Counter[str] = Counter()
        # 지운 javax JSTL 선언과 고아가 된 버전 속성. 개수 키가 정해지기 전까지 counts에 넣지 않는다
        self.jstl_removed: list[str] = []
        self.props_removed: list[str] = []
        self.original_texts: dict[str, str] = {}

    def asis_props(self, rel: str) -> dict[str, str] | None:
        """올라온 pom의 ``<properties>``를 반환한다. 그 pom이 없거나 읽지 못하면 None이다."""
        if rel in self._asis_props:
            return self._asis_props[rel]
        root = (self.asis or {}).get(rel)
        out: dict[str, str] | None = None
        if root is not None:
            out = {}
            props = child(root, "properties")
            for el in props if props is not None else []:
                name = _local_name(el)
                if name:
                    out[name] = (el.text or "").strip()
        self._asis_props[rel] = out
        return out

    def asis_resolve(self, rel: str, value: str) -> str:
        """값에 든 ``${...}``를 처음 올라온 pom들의 속성으로 바꿔 반환한다.
        앞 단계의 레시피가 버전을 바꿨어도 프로젝트가 원래 쓴 버전을 알 수 있다.
        부모까지의 pom 가운데 하나라도 올라온 내용이 없거나 다 바꾸지 못하면 빈 문자열이다.
        받은 값이 비어 있거나 바꾼 값이 지나치게 길어질 때도 빈 문자열이다. 모두 원래 버전을 모른다는 뜻이다."""
        cur = (value or "").strip()
        if "${" not in cur:
            return cur
        merged: dict[str, str] = {}
        for q in reversed(self.tree.chain(rel)):
            props = self.asis_props(q)
            if props is None:
                return ""
            merged.update(props)
        builtins = self.tree.props(rel)
        for _ in range(10):
            if "${" not in cur:
                break
            cur = _REF_RE.sub(lambda m: merged.get(m.group(1), builtins.get(m.group(1), m.group(0))), cur)
            if len(cur) > 10_000:
                return ""
        return "" if "${" in cur else cur

    def uploaded_pin(self, rel: str, ed: PomEditor, el: Any, managed: bool) -> bool:
        """BOM보다 높은 이 명시 버전이 올라온 pom에 같은 자리, 같은 값으로 있었으면 True를 반환한다.
        올라온 pom을 모르면(``asis_poms``가 None) 지금 pom을 올라온 것으로 본다."""
        if self.asis is None:
            return True
        root = self.asis.get(rel)
        if root is None:
            return False                              # 이번 실행이 만들었거나 옮긴 pom이다
        key = tuple(ed.text_of(el, n) or "" for n in ("groupId", "artifactId", "version"))
        if not any(managed == m and (text(e, "groupId"), text(e, "artifactId"), text(e, "version")) == key
                   for e, m in dependency_elements(root)):
            return False
        return self.asis_resolve(rel, key[2]) == self.tree.resolve(rel, key[2])

    def uploaded_property(self, rel: str, name: str, value: str) -> bool:
        """이 속성이 처음 올라온 pom에도 같은 값으로 있었으면 True를 반환한다.
        True면 프로젝트가 직접 정한 버전이라 BOM보다 높아도 지우지 않는다.
        처음 올라온 pom들을 아예 받지 않았으면 True다. 받았는데 이 pom의 내용만 없으면 False다."""
        if self.asis is None:
            return True
        props = self.asis_props(rel)
        return props is not None and props.get(name) == value

    def forget_version(self, ed: PomEditor, el: Any) -> None:
        """버전을 지우거나 바꾸기 직전에 호출한다. 그 버전이 속성을 가리켰으면 속성 이름을 기록한다.
        마지막 단계가 이 기록을 보고 더 쓰이지 않는 버전 속성을 지운다."""
        name = property_ref(ed.text_of(el, "version") or "")
        if name:
            self.removed_refs[name] += 1

    def item(self, code: str, file: str, what: str) -> None:
        """사람이 확인할 항목 하나를 남긴다. 보고서가 이 항목들을 모아 확인할 일로 보여 준다.
        - 대부분의 코드는 ``what``에 적은 아티팩트나 모듈이 확인할 대상이다. 여러 pom에서 나와도 처음 하나만 남긴다
        - ``PER_POM_CODES``의 코드는 pom 자체가 확인할 대상이다. 내용이 같아도 pom마다 하나씩 남긴다
        - 경로를 항목에 쓸 수 없는 pom(한글 폴더 등)은 파일 이름 없이 남긴다. 그런 pom이 여럿이면 하나로 합쳐진다"""
        # 이 모듈의 항목은 이름(g:a, 모듈 폴더)이거나 이유 코드다. 안전한 이름이 아니면 빼고 남긴다
        if what and not all(safe_name(part.strip()) for part in what.split(":")):
            what = ""
        if not safe_name(file.replace(" ", "_")) and file:
            file = ""
        key = (code, what, file if code in PER_POM_CODES else "")
        if key not in self._seen_items:
            self._seen_items.add(key)
            self.items.append(Item(code, file, what))

    def published(self, g: str, a: str) -> bool:
        """계열 아티팩트에 대상 버전 릴리스가 있는지 묻는다. 공식 groupId를 설정했으면 그 groupId로 묻는다."""
        try:
            return bool(self.facts.published(self.fw.release_group(g), a))
        except Exception:  # noqa: BLE001
            return False

    def group_of(self, rel: str, el: Any) -> str:
        """의존성 요소의 groupId를 푼 값으로 반환한다. 공식 groupId로 옮긴 요소는 그 groupId다."""
        if id(el) in self.moved:
            return self.fw.official
        return self.tree.resolve(rel, self.eds[rel].text_of(el, "groupId") or "")

    def managed(self, g: str, a: str) -> bool:
        """Boot BOM이 이 아티팩트의 버전을 정하면 True를 반환한다. 조회에 실패하면 False다."""
        try:
            return bool(self.facts.managed(g, a))
        except Exception:  # noqa: BLE001
            return False

    def top(self, rel: str) -> str:
        """이 pom에서 부모를 따라 올라갈 때 프로젝트 안에서 마지막에 만나는 pom을 반환한다."""
        chain = self.tree.chain(rel)
        return chain[-1] if chain else rel

    def under_starter(self, rel: str) -> bool:
        """이 pom이 Boot starter parent를 물려받으면 True를 반환한다. 그러면 버전을 따로 쓰지 않아도 된다."""
        ed = self.eds.get(self.top(rel))
        par = ed.get_parent() if ed is not None else None
        bp = _coord(self.rules, "boot.parent")
        return par is not None and (par.group_id, par.artifact_id) == (bp["group_id"], bp["artifact_id"])


def _older(a: str, b: str) -> bool:
    """Maven 버전 순서로 ``a``가 ``b``보다 낮으면 True를 반환한다.

    ``sbmig.build.repo_versions.parse_version``: trailing zeros ignored, ``RELEASE`` / ``Final`` / ``GA`` equal
    to the plain release, SNAPSHOT / M / RC below it, unknown words lowest."""
    return parse_version(a) < parse_version(b)


# ---------------------------------------------------------------------------
# P2 프레임워크 계열 버전
# ---------------------------------------------------------------------------
def _add_managed_key(ed: PomEditor, g: str, a: str, version: str, typ: str, cls: str) -> Any:
    """type이나 classifier가 있는 관리 항목 하나를 넣고 그 요소를 반환한다. 같은 키의 항목이 이미 있으면 그 요소다.

    ``PomEditor.add_managed_dependency`` keys an existing entry by g:a only, so with a plain `g:a` entry already
    there it would add nothing; this writes the entry with its full key (a jar type is not written)."""
    def key_of(el: Any) -> tuple[str, str, str, str]:
        return (ed.text_of(el, "groupId") or "", ed.text_of(el, "artifactId") or "",
                ed.text_of(el, "type") or "jar", (ed.text_of(el, "classifier") or "").strip())
    want = (g, a, typ or "jar", cls)
    for el in ed.dependency_elements(True):
        if key_of(el) == want:
            return el
    gav = GAV(group_id=g, artifact_id=a, version=version, type=typ if typ and typ != "jar" else None,
              classifier=cls or None)
    if not any(key_of(el)[:2] == (g, a) for el in ed.dependency_elements(True)):
        ed.add_managed_dependency(gav)
    else:
        cont = ed._deps_container(True, create=True)
        el = ed._append_new(cont, "dependency")
        for name, val in (("groupId", g), ("artifactId", a), ("version", version), ("type", gav.type),
                          ("classifier", gav.classifier)):
            if val:
                etree.SubElement(el, ed.q(name)).text = val
        ed.reindent(el)
    return next((el for el in ed.dependency_elements(True) if key_of(el) == want), None)


def _family(c: _Ctx) -> None:
    """프레임워크 계열 버전을 대상 버전으로 올린다. 더 새 버전은 낮추지 않는다.
    - 속성을 쓰는 곳이 모두 올릴 계열 버전이면 속성을 정의한 곳에서 한 번 바꾼다
    - 다른 아티팩트도 그 속성을 쓰면 계열 의존성에 버전을 직접 쓰고 속성은 둔다
    - 계열 이름으로 시작하는 버전 속성은 계열만 쓰거나 아무도 쓰지 않으면 함께 올린다

    The last rule keeps the family on one line when a child pom overrides the version property of a framework
    parent outside the tree (the parent's managed entries read the child's value). Every reference count comes
    from one pass over the pre-edit texts (`_refs`), so the step is linear in the size of the tree."""
    target = c.facts.target_version
    tree, fw = c.tree, c.fw
    rows: list[tuple[str, Any, str, str, str]] = []        # (pom, 요소, g, a, 쓰인 버전)
    for rel in sorted(c.eds):
        ed = c.eds[rel]
        for el, _managed in dependency_elements(ed.root):
            g = tree.resolve(rel, ed.text_of(el, "groupId") or "")
            a = tree.resolve(rel, ed.text_of(el, "artifactId") or "")
            if fw.member(g, a):
                rows.append((rel, el, g, a, ed.text_of(el, "version") or ""))
    raise_rows: list[tuple[str, Any, str, str, str]] = []
    moving: list[tuple[str, Any, str, str, str]] = []       # (pom, 요소, 옛 g, a, 종류) 공식 groupId로 옮길 요소
    for rel, el, g, a, version in rows:
        if not version:
            continue                                  # 버전은 관리 항목이 정한다
        if not c.published(g, a):
            c.removed_modules.add(f"{g}:{a}")
            c.item("REMOVED_MODULE", rel, f"{g}:{a}")
            continue
        resolved = tree.resolve(rel, version)
        if c.asis is not None:
            # 레시피가 바꾼 값이면 올라온 값으로 판단한다. 낮추지 않는 규칙은 프로젝트가 쓴 버전을 지키는 것이다
            resolved = c.asis_resolve(rel, version) or resolved
        if resolved and not _older(resolved, target):
            if resolved == target:
                # 이미 대상 버전이다. 글자까지 같아야 한다. 표기가 다르면 Maven이 찾는 파일 이름도 다르다
                c.at_target.append((rel, el))
                if fw.moves(g):
                    moving.append((rel, el, g, a, "dependency"))
            continue                                  # 이미 대상 버전이거나 더 새 버전이면 낮추지 않는다
        raise_rows.append((rel, el, g, a, version))
        c.at_target.append((rel, el))
        if fw.moves(g):
            moving.append((rel, el, g, a, "dependency"))
    total = _refs(c.original_texts.values())
    raised = Counter(n for _r, _e, _g, _a, v in raise_rows if (n := property_ref(v)))
    changed: set[tuple[str, str]] = set()

    def family_only(name: str) -> bool:
        return total.get(name, 0) == raised.get(name, 0)

    for rel, el, _g, _a, version in raise_rows:
        ed = c.eds[rel]
        name = property_ref(version)
        where = tree.defining_pom(rel, name) if name else ""
        if name and where and where in c.eds and family_only(name):
            if (where, name) not in changed:
                c.eds[where].set_property(name, target)
                changed.add((where, name))
            c.counts["family_versions"] += 1
            continue
        c.forget_version(ed, el)
        if _set_version(ed, el, target):
            c.counts["family_versions"] += 1
    # 자식 pom이 덮어쓴 버전 속성도 올린다. Maven은 그 속성을 의존성을 쓰는 pom에서 풀기 때문이다
    fam = Counter(n for _r, _e, g, a, v in rows if (n := property_ref(v)) and f"{g}:{a}" not in c.removed_modules)
    pairs = sorted({(rel, n) for rel, _e, g, a, v in rows
                    if (n := property_ref(v)) and f"{g}:{a}" not in c.removed_modules})
    for rel, name in pairs:
        if total.get(name, 0) != fam.get(name, 0):
            continue                                  # 계열이 아닌 곳도 이 속성을 쓴다
        for q in sorted(c.eds):
            if q == rel or (q, name) in changed or rel not in tree.chain(q):
                continue
            value = tree.poms[q].properties.get(name)
            if value is None:
                continue
            up = c.asis_props(q) if c.asis is not None else None
            judged = (up or {}).get(name, value).strip()
            if not VERSION_LIKE_RE.match(judged) or not _older(judged, target):
                continue
            c.eds[q].set_property(name, target)
            changed.add((q, name))
            c.counts["family_versions"] += 1
    # 계열 이름의 버전 속성을 함께 올린다. 프로젝트 밖 부모의 관리 항목이 이 값을 읽을 수 있다
    stems = {p.rstrip("-_.") for p in (fw.prefix, *fw.prefixes) if p.rstrip("-_.")}
    for rel in sorted(c.eds):
        for name, value in tree.poms[rel].properties.items():
            if (rel, name) in changed or not any(name.startswith(st) for st in stems):
                continue
            v = value.strip()
            if not VERSION_LIKE_RE.match(v) or not _older(v, target) or not family_only(name):
                continue
            c.eds[rel].set_property(name, target)
            changed.add((rel, name))
    # 버전이 프로젝트 안에 없는 계열 의존성은 체인 맨 위 pom의 관리 항목에 대상 버전을 쓴다
    # 관리 항목은 그 의존성과 같은 키(type, classifier 포함)로 쓴다. 키가 다르면 Maven이 그 의존성에 쓰지 않는다
    written: set[tuple[str, str, str, str, str]] = set()
    for rel, g, a, typ, cls in unwritten_family_keys(tree, fw):
        if not c.published(g, a):
            c.removed_modules.add(f"{g}:{a}")
            c.item("REMOVED_MODULE", rel, f"{g}:{a}")
            continue
        top = c.top(rel)
        wg = fw.release_group(g)                      # 다른 groupId로 선언했으면 관리 항목은 공식 groupId로 쓴다
        if (top, wg, a, typ, cls) in written or top not in c.eds:
            continue
        written.add((top, wg, a, typ, cls))
        if not cls and typ == "jar":
            c.eds[top].add_managed_dependency(GAV(group_id=wg, artifact_id=a, version=target))
        else:
            el = _add_managed_key(c.eds[top], wg, a, target, typ, cls)
            if el is not None:
                c.at_target.append((top, el))         # 이 계획이 대상 버전으로 쓴 관리 항목이다
        c.counts["family_versions"] += 1
    # 프로젝트 밖의 부모가 프레임워크 계열이면 그 버전도 올린다
    parents_moved: set[str] = set()
    for rel in sorted(c.eds):
        tp = tree.poms[rel]
        if tp.parent or tp.parent_gav is None:
            continue
        g, a, v = tp.parent_gav
        if not fw.member(g, a) or not v:
            continue
        if not c.published(g, a):
            c.removed_modules.add(f"{g}:{a}")
            c.item("REMOVED_MODULE", rel, f"{g}:{a}")
            continue
        resolved = tree.resolve(rel, v)
        if resolved and not _older(resolved, target):
            if resolved == target and fw.moves(g):
                parents_moved.add(rel)                # 이미 대상 버전이면 groupId만 옮긴다
            continue
        if fw.moves(g):
            parents_moved.add(rel)
        if c.eds[rel].set_parent_version(target):
            c.counts["family_versions"] += 1
    if fw.official:
        _move_groups(c, moving, parents_moved)


# ---------------------------------------------------------------------------
# P2와 함께: 다른 groupId로 선언한 계열 요소를 공식 groupId로 옮긴다
# ---------------------------------------------------------------------------
# GROUP_CHANGED 항목의 사유 코드. ``what``은 ``<사유>: <옛 g>:<a>``다. 사유가 없으면 ``<옛 g>:<a>``만 쓴다
GROUP_REASONS = (
    "merged",               # 옮기고 나니 같은 목록에 같은 선언이 있어 다른 쪽을 덮는 선언 하나만 남겼다
    "duplicate",            # 옮기고 나니 같은 선언이 둘인데 scope, optional, exclusion이 달라 둘 다 두었다
    "replaced",             # 옛 jar의 클래스가 새 프레임워크 jar에 있어 그 아티팩트로 바꿔 썼다
)
# scope의 넓이. 넓은 scope가 좁은 scope를 덮는다. provided와 runtime은 서로 덮지 않는다
_SCOPE_RANK = {"compile": 3, "provided": 2, "runtime": 2, "test": 1}


def _move_groups(c: _Ctx, moving: list[tuple[str, Any, str, str, str]], parents_moved: set[str]) -> None:
    """공식 groupId(설정 upgrade.group_id)와 다른 groupId로 선언한 계열 요소의 ``<groupId>``를 공식 groupId로 바꾼다.
    - 버전을 올렸거나 이미 대상 버전인 요소와 프로젝트 밖의 계열 부모를 옮긴다
    - 버전 없는 의존성은 버전을 정하는 관리 항목이나 부모가 옮겨질 때 함께 옮긴다
    - ``<exclusion>``은 바꾸지 않는다. 제외된 쪽 라이브러리의 pom은 그대로 옛 좌표를 선언하기 때문이다
    - groupId가 속성이면 그 속성을 쓰는 곳이 모두 옮겨질 때만 속성을 바꾸고, 아니면 요소에 값을 직접 쓴다
    - 옮긴 뒤 같은 목록에 같은 키의 선언이 생기면 다른 쪽을 덮는 선언 하나만 남기고, 덮는 쪽이 없으면 둘 다 둔다

    Called at the end of `_family`, so `moving` holds exactly the explicit-version elements P2 raised or found at
    the target (a newer pin and a `REMOVED_MODULE` artifact are not moved) and `parents_moved` the poms whose
    outside family parent P2 raised or found at the target. A version-less element follows what gives it its
    version: the nearest same-key management entry of its in-tree chain (moved or not), else the chain top's
    family parent, else the entry P2 wrote under the official group id (`unwritten_family_keys`, written when the
    artifact is published). One `GROUP_CHANGED` item per moved element and pom (`<old g>:<a>`; `merged: <old
    g>:<a>` when one of two equal-key declarations was deleted, `duplicate: <old g>:<a>` when both stay, see
    `_covers`); count `groups_changed` per element. An `<exclusion>` is never edited: it names what the excluded
    dependency's own pom declares, and that pom does not change."""
    tree, fw = c.tree, c.fw
    targets: list[tuple[str, Any, str, str, str]] = list(moving)
    moved_ids = {id(el) for _r, el, _g, _a, _k in moving}
    # 버전 있는 관리 항목(체인의 같은 키를 찾는 데 쓴다)
    managed_rows: dict[str, list[tuple[tuple[str, str, str, str], Any]]] = {}
    for rel in sorted(c.eds):
        for el, managed in dependency_elements(c.eds[rel].root):
            if managed and text(el, "version"):
                managed_rows.setdefault(rel, []).append((dep_key(tree, rel, el), el))
    for rel in sorted(c.eds):
        for el, _managed in dependency_elements(c.eds[rel].root):
            if text(el, "version"):
                continue
            key = dep_key(tree, rel, el)
            g, a = key[0], key[1]
            if not fw.member(g, a) or not fw.moves(g):
                continue
            chain = tree.chain(rel)
            hit = None
            for q in chain:
                hit = next((m for k, m in managed_rows.get(q, []) if k == key), None)
                if hit is not None:
                    break
            if hit is not None:
                move = id(hit) in moved_ids
            else:
                top = tree.poms.get(chain[-1]) if chain else None
                pg = top.parent_gav if top is not None else None
                if pg is not None and fw.member(tree.resolve(top.path, pg[0]), tree.resolve(top.path, pg[1])):
                    move = top.path in parents_moved
                else:
                    move = c.published(g, a)          # P2가 공식 groupId로 관리 항목을 썼다
            if move:
                targets.append((rel, el, g, a, "dependency"))
    for rel in sorted(parents_moved):
        el = c.eds[rel].child(c.eds[rel].root, "parent")
        tp = tree.poms[rel]
        if el is not None and tp.parent_gav is not None:
            targets.append((rel, el, tree.resolve(rel, tp.parent_gav[0]) or tp.parent_gav[0],
                            tree.resolve(rel, tp.parent_gav[1]) or tp.parent_gav[1], "parent"))
    if not targets:
        return
    total = _refs(c.original_texts.values())
    uses = Counter(n for rel, el, _g, _a, _k in targets
                   if (n := property_ref(c.eds[rel].text_of(el, "groupId") or "")))
    changed: set[tuple[str, str]] = set()
    seen: set[tuple[str, str]] = set()
    gone: dict[int, Any] = {}                         # 겹쳐서 지운 요소. 붙잡아 두어 id가 다시 쓰이지 않게 한다
    for rel, el, g, a, kind in targets:
        ed = c.eds[rel]
        if id(el) in c.moved or id(el) in gone:
            continue
        name = property_ref(ed.text_of(el, "groupId") or "")
        where = tree.defining_pom(rel, name) if name else ""
        if name and where and where in c.eds and total.get(name, 0) == uses.get(name, 0):
            if (where, name) not in changed:
                c.eds[where].set_property(name, fw.official)
                changed.add((where, name))
        else:
            node = ed.child(el, "groupId")
            if node is None:
                continue
            for k in list(node):
                node.remove(k)
            node.text = fw.official
        c.moved[id(el)] = el
        c.counts["groups_changed"] += 1
        what = safe_coordinate(g, a)
        twin = _moved_twin(c, rel, el, a) if kind == "dependency" else None
        if twin is not None:
            if _covers(c, rel, twin, el):
                drop, reason = el, "merged"           # 남는 선언이 옮긴 선언을 덮는다
            elif _covers(c, rel, el, twin):
                drop, reason = twin, "merged"         # 옮긴 선언이 다른 쪽을 덮는다
            else:
                drop, reason = None, "duplicate"      # 어느 쪽도 다른 쪽을 덮지 않는다. 둘 다 두고 알린다
            if drop is not None:
                c.forget_version(ed, drop)
                _remove_dependency(ed, drop)
                gone[id(drop)] = drop
            what = f"{reason}: {what}" if what else reason
        if (rel, what) not in seen:
            seen.add((rel, what))
            c.items.append(Item("GROUP_CHANGED", rel if safe_name(rel.replace(" ", "_")) else "", what))


def _moved_twin(c: _Ctx, rel: str, el: Any, a: str) -> Any:
    """옮긴 요소와 같은 키(groupId, artifactId, type, classifier)의 다른 선언이 같은 목록에 있으면 그 요소를 반환한다.
    없으면 None이다."""
    ed, tree = c.eds[rel], c.tree

    def key(e: Any) -> tuple[str, str, str, str]:
        return (c.group_of(rel, e), tree.resolve(rel, ed.text_of(e, "artifactId") or ""),
                tree.resolve(rel, ed.text_of(e, "type") or "") or "jar",
                tree.resolve(rel, ed.text_of(e, "classifier") or "") or (ed.text_of(e, "classifier") or "").strip())
    parent = el.getparent()
    mine = key(el)
    if mine[1] != a:
        return None
    return next((other for other in (ed.children(parent) if parent is not None else [])
                 if other is not el and ed.local_name(other) == "dependency" and key(other) == mine), None)


def _covers(c: _Ctx, rel: str, a_el: Any, b_el: Any) -> bool:
    """선언 A가 선언 B를 덮으면 True를 반환한다. 버전은 보지 않는다.
    - A의 scope가 B와 같거나 더 넓어야 한다
    - B가 optional이 아니면 A도 optional이 아니어야 한다
    - A의 exclusion이 B의 exclusion에 모두 들어 있어야 한다

    Scope order: compile (also the empty default) covers provided, runtime and test; provided and runtime each
    cover test and not each other; any other scope (system, import) covers only itself."""
    ed, tree = c.eds[rel], c.tree

    def val(e: Any, name: str) -> str:
        raw = (ed.text_of(e, name) or "").strip()
        return (tree.resolve(rel, raw) or raw).strip().lower()

    def excl(e: Any) -> frozenset[tuple[str, str]]:
        return frozenset((tree.resolve(rel, ed.text_of(x, "groupId") or "") or (ed.text_of(x, "groupId") or ""),
                          tree.resolve(rel, ed.text_of(x, "artifactId") or "") or (ed.text_of(x, "artifactId") or ""))
                         for x in ed.children(ed.child(e, "exclusions"), "exclusion"))
    sa, sb = val(a_el, "scope") or "compile", val(b_el, "scope") or "compile"
    if sa != sb:
        ra, rb = _SCOPE_RANK.get(sa), _SCOPE_RANK.get(sb)
        if ra is None or rb is None or ra <= rb:
            return False
    if val(a_el, "optional") == "true" and val(b_el, "optional") != "true":
        return False
    return excl(a_el) <= excl(b_el)


# ---------------------------------------------------------------------------
# P2 다음: 대상 버전에 없는 계열 의존성의 classifier
# ---------------------------------------------------------------------------
# CLASSIFIER_KEPT 항목의 사유 코드. ``what``은 ``<사유>: <이름>``이다
CLASSIFIER_REASONS = (
    "not-checked",          # 저장소에 묻지 않았거나 읽지 못한 저장소가 있었거나 확인 개수 상한에 닿았다
    "no-plain-jar",         # classifier가 붙은 jar도 붙지 않은 jar도 대상 버전에서 찾지 못했다
    "unresolved",           # classifier의 ``${...}``를 프로젝트 안에서 풀지 못했다
)
# CLASSIFIER_REMOVED 항목의 사유 코드. ``what``은 ``<사유>: <이름>``이다. 저장소에 물어 지웠으면 이름만 쓴다
CLASSIFIER_REMOVED_REASONS = (
    "configured",           # 설정 upgrade.drop_classifiers에 있는 값이라 저장소에 묻지 않고 지웠다
)
MAX_CLASSIFIER_CHECKS = 40      # 한 실행에서 저장소에 확인하는 (groupId, artifactId, classifier) 개수의 상한
_DUP_IGNORED = {"groupId", "artifactId", "version", "classifier", "type"}
_PLAIN_TOKEN = re.compile(r"[A-Za-z0-9._-]+")


def _drop_listed(c: _Ctx) -> frozenset[str]:
    """저장소에 조회하지 않고 지울 classifier 목록을 소문자로 반환한다. 운영자가 ``upgrade.drop_classifiers``에 정한 값이다.
    빈 집합이면 모든 classifier를 저장소에 조회해서 정한다."""
    try:
        values = c.rules.strs("upgrade.drop_classifiers")
    except Exception:  # noqa: BLE001 - 규칙 객체가 이 값을 모르면 설정하지 않은 것으로 본다
        return frozenset()
    return frozenset(v.strip().lower() for v in values if v.strip())


def _jar_state(c: _Ctx, g: str, a: str, classifier: str | None) -> str:
    """대상 버전의 jar 하나가 있는지 묻는다. 묻지 못하면 ``unreadable``이다."""
    ask = c.facts.jar_state
    if ask is None:
        return "unreadable"
    try:
        state = str(ask(g, a, c.facts.target_version, classifier or None) or "")
    except Exception:  # noqa: BLE001 - 조회 함수가 실패하면 읽지 못한 것으로 본다
        return "unreadable"
    return state if state in ("found", "absent") else "unreadable"


def _dep_signature(c: _Ctx, rel: str, el: Any) -> tuple:
    """버전, classifier, 좌표를 뺀 의존성 요소의 내용을 비교할 수 있게 반환한다. 기본값은 채워서 비교한다."""
    ed = c.eds[rel]
    out: dict[str, Any] = {"scope": "compile", "optional": "false"}
    for k in ed.children(el):
        name = ed.local_name(k)
        if not name or name in _DUP_IGNORED:
            continue
        if name == "exclusions":
            out[name] = frozenset((c.tree.resolve(rel, ed.text_of(x, "groupId") or ""),
                                   c.tree.resolve(rel, ed.text_of(x, "artifactId") or ""))
                                  for x in ed.children(k) if ed.local_name(x) == "exclusion")
        else:
            out[name] = c.tree.resolve(rel, (k.text or "").strip()) or (k.text or "").strip()
    if out.get("exclusions") == frozenset():
        del out["exclusions"]
    return tuple(sorted(out.items(), key=lambda kv: kv[0]))


def _plain_twin(c: _Ctx, rel: str, el: Any, g: str, a: str) -> Any:
    """같은 목록에 classifier 없는 같은 g:a(jar) 선언이 있으면 그 요소를 반환한다. 없으면 None이다."""
    ed = c.eds[rel]
    parent = el.getparent()
    for other in ed.children(parent) if parent is not None else []:
        if other is el or ed.local_name(other) != "dependency" or (ed.text_of(other, "classifier") or "").strip():
            continue
        og = c.group_of(rel, other)
        oa = c.tree.resolve(rel, ed.text_of(other, "artifactId") or "")
        otype = c.tree.resolve(rel, ed.text_of(other, "type") or "") or "jar"
        if (og, oa, otype) == (g, a, "jar"):
            return other
    return None


def _classifier_item(c: _Ctx, seen: set[tuple[str, str, str]], code: str, rel: str, what: str) -> None:
    """pom마다 한 번 classifier 항목을 남긴다. 파일 이름이 안전하지 않으면 빼고 남긴다."""
    file = rel if safe_name(rel.replace(" ", "_")) else ""
    if (code, file, what) not in seen:
        seen.add((code, file, what))
        c.items.append(Item(code, file, what))


def _family_parent_at_target(c: _Ctx, chain: list[str]) -> bool:
    """체인 맨 위 pom의 부모가 프로젝트 밖의 프레임워크 부모이고 이 계획 뒤 대상 버전이면 True를 반환한다.
    P2와 같은 판단이다. 대상 버전 릴리스가 없거나 더 새 버전이면 False다."""
    tp = c.tree.poms.get(chain[-1]) if chain else None
    if tp is None or tp.parent or tp.parent_gav is None:
        return False
    g, a, v = (c.tree.resolve(tp.path, x) for x in tp.parent_gav)
    if not tp.parent_gav[2] or not g or not a or not c.fw.member(g, a) or not c.published(g, a):
        return False
    # P2가 올리면 대상 버전의 글자가 된다. 이미 대상 버전이면 글자까지 같아야 한다
    return not v or _older(v, c.facts.target_version) or v == c.facts.target_version


def _classifiers(c: _Ctx) -> None:
    """대상 버전으로 올린 계열 의존성의 ``<classifier>``를 대상 버전의 저장소 사정에 맞춘다.
    - 대상 버전에 classifier가 붙은 jar가 있으면 그대로 둔다
    - 그 jar가 어디에도 없고 붙지 않은 jar가 있으면 ``<classifier>`` 요소를 지우고 ``CLASSIFIER_REMOVED`` 항목을 남긴다
    - 그 밖에는 그대로 두고 ``CLASSIFIER_KEPT`` 항목에 사유를 남긴다

    Subjects (R1): every element `dependency_elements` yields (dependencies and management, main and profiles)
    that is a family member, has a non-empty `<classifier>`, type jar (or none) and is at the target after P2: its
    explicit version was raised by this plan or already resolves to the target's exact text (`_Ctx.at_target`;
    a spelling Maven orders as equal, such as a `.RELEASE` suffix, names other files and is not one), or it has no
    version and the nearest management entry of its in-tree chain with the same key (g, a, type, classifier) is
    such an element (which includes the same-key entry P2 writes for `unwritten_family_keys`), or, when the chain
    has no entry with that key, the parent outside the tree of the chain's top pom is the framework's own parent
    at the target after this plan (`_family_parent_at_target`): after a removal that parent manages the plain
    element. A newer pin and a `REMOVED_MODULE` artifact are not subjects. Decision once per (g, a, classifier)
    in sorted order, at most `MAX_CLASSIFIER_CHECKS` keys asked (`PomFacts.jar_state`); "absent" is the lookup's answer only when every repository said so.
    A classifier listed in the setting `upgrade.drop_classifiers` (compared ignoring case, after stripping) is
    removed without any lookup and without counting against the limit; its item reads `configured: g:a:classifier`.
    Removal (R3): when the same list of the same pom then holds the same g:a (jar, no classifier), the element is
    deleted whole if both are equal apart from version and classifier (scope, optional, exclusions and any other
    child), otherwise only the classifier goes. Counts: `classifiers_removed`, `classifiers_kept` per element."""
    tree, fw, target = c.tree, c.fw, c.facts.target_version
    at = {id(el) for _r, el in c.at_target}
    # (pom, 요소, g, a, 쓰인 classifier, 푼 classifier)
    cands: list[tuple[str, Any, str, str, str, str]] = []
    managed_keys: dict[str, list[tuple[tuple[str, str, str], Any]]] = {}
    for rel in sorted(c.eds):
        ed = c.eds[rel]
        for el, managed in dependency_elements(ed.root):
            raw = (ed.text_of(el, "classifier") or "").strip()
            if not raw:
                continue
            g = c.group_of(rel, el)
            a = tree.resolve(rel, ed.text_of(el, "artifactId") or "")
            if not g or not a or not fw.member(g, a) or f"{g}:{a}" in c.removed_modules:
                continue
            raw_type = (ed.text_of(el, "type") or "").strip()
            if raw_type and tree.resolve(rel, raw_type) != "jar":
                continue
            cls = tree.resolve(rel, raw)
            if managed and ed.text_of(el, "version"):
                managed_keys.setdefault(rel, []).append(((g, a, cls or raw), el))
            cands.append((rel, el, g, a, raw, cls))
    subjects: list[tuple[str, Any, str, str, str, str]] = []
    for rel, el, g, a, raw, cls in cands:
        ed = c.eds[rel]
        if ed.text_of(el, "version"):
            if id(el) in at:
                subjects.append((rel, el, g, a, raw, cls))
            continue
        # 버전이 없으면 체인에서 가장 가까운 같은 키의 관리 항목이 대상 버전이어야 한다
        key = (g, a, cls or raw)
        chain = tree.chain(rel)
        hit = None
        for q in chain:
            hit = next((m for k, m in managed_keys.get(q, []) if k == key), None)
            if hit is not None:
                if id(hit) in at:
                    subjects.append((rel, el, g, a, raw, cls))
                break
        if hit is None and _family_parent_at_target(c, chain):
            # 같은 키의 관리 항목이 없고 프로젝트 밖의 부모가 대상 버전의 프레임워크 부모다. 그 부모가 버전을 정한다
            subjects.append((rel, el, g, a, raw, cls))
    if not subjects:
        return
    decisions: dict[tuple[str, str, str], tuple[str, str]] = {}
    asked = 0
    listed = _drop_listed(c)
    for g, a, cls, raw in sorted({(g, a, cls, raw) for _r, _e, g, a, raw, cls in subjects}):
        key = (g, a, cls or raw)
        if key in decisions:
            continue
        if cls and cls.strip().lower() in listed:
            decisions[key] = ("remove", "configured")      # 운영자가 지우라고 적은 값이다. 저장소에 묻지 않는다
            continue
        if not cls:
            decisions[key] = ("kept", "unresolved")
            continue
        if c.facts.jar_state is None or asked >= MAX_CLASSIFIER_CHECKS:
            decisions[key] = ("kept", "not-checked")
            continue
        asked += 1
        state = _jar_state(c, g, a, cls)
        if state == "found":
            decisions[key] = ("keep", "")
        elif state == "absent":
            plain = _jar_state(c, g, a, None)
            decisions[key] = (("remove", "") if plain == "found"
                              else ("kept", "no-plain-jar" if plain == "absent" else "not-checked"))
        else:
            decisions[key] = ("kept", "not-checked")
    seen: set[tuple[str, str, str]] = set()
    for rel, el, g, a, raw, cls in subjects:
        how, reason = decisions[(g, a, cls or raw)]
        if how == "keep":
            continue
        ed = c.eds[rel]
        coord = safe_coordinate(g, a)
        if how == "kept":
            c.counts["classifiers_kept"] += 1
            # 파일 이름은 저장소에 물을 수 있는 classifier일 때만 쓴다(``RepositoryLookup.jar_state``와 같은 조건)
            name = f"{a}-{target}-{cls}.jar" if cls and _PLAIN_TOKEN.fullmatch(cls) and ".." not in cls \
                and not cls.startswith(".") else ""
            names = name if name and safe_name(name) else coord
            _classifier_item(c, seen, "CLASSIFIER_KEPT", rel, f"{reason}: {names}" if names else reason)
            continue
        twin = _plain_twin(c, rel, el, g, a)
        if twin is not None and _dep_signature(c, rel, twin) == _dep_signature(c, rel, el):
            c.forget_version(ed, el)
            _remove_dependency(ed, el)                # 같은 선언이 남으므로 이 요소를 통째로 지운다
        else:
            node = ed.child(el, "classifier")
            if node is not None:
                ed.remove_node(node)
        c.counts["classifiers_removed"] += 1
        what = f"{coord}:{cls}" if coord and safe_name(cls) else coord
        if reason:
            what = f"{reason}: {what}" if what else reason
        _classifier_item(c, seen, "CLASSIFIER_REMOVED", rel, what)


# ---------------------------------------------------------------------------
# P3 Boot 버전 관리
# ---------------------------------------------------------------------------
def _ensure_conf(ed: PomEditor, plugin: Any, values: dict[str, str]) -> None:
    """플러그인의 ``<configuration>``에 값을 쓴다. 없으면 만들고, 같은 이름의 값이 있으면 바꾼다."""
    conf = ed.child(plugin, "configuration")
    if conf is None:
        ed.set_child_text(plugin, "configuration", "")
        conf = ed.child(plugin, "configuration")
    for k, v in values.items():
        ed.set_child_text(conf, k, v)


def _boot_management(c: _Ctx) -> None:
    """프로젝트의 라이브러리 버전을 대상 Boot 버전이 정하게 만들고 Java 버전을 맞춘다. 맨 위 pom만 고친다.
    - 부모가 없으면 Boot starter parent를 부모로 넣는다
    - 이미 starter parent를 쓰고 있으면 버전만 올린다
    - 프로젝트 밖의 다른 부모가 있으면 그대로 두고 Boot BOM을 import한다. 이때 ``PARENT_KEPT`` 항목을 남긴다"""
    boot, java = c.facts.boot_version, c.facts.java_version
    bp, bom = _coord(c.rules, "boot.parent"), _coord(c.rules, "boot.bom")
    for rel in sorted(c.eds):
        if c.tree.poms[rel].parent:
            continue                                  # 프로젝트 안에 부모가 있으면 그 부모가 맡는다
        ed = c.eds[rel]
        par = ed.get_parent()
        if par is None:
            ed.set_parent(GAV(group_id=bp["group_id"], artifact_id=bp["artifact_id"], version=boot), "")
            ed.set_property("java.version", java)
            c.own_props.add((rel, "java.version"))
            c.new_starter.add(rel)
            continue
        if (par.group_id, par.artifact_id) == (bp["group_id"], bp["artifact_id"]):
            cur = c.tree.resolve(rel, par.version or "")
            if not cur or _older(cur, boot):
                ed.set_parent_version(boot)
            ed.set_property("java.version", java)
            c.own_props.add((rel, "java.version"))
            continue
        # 부모는 그대로 두고 Boot BOM을 dependencyManagement 맨 앞에 넣는다
        # 그 부모가 Spring Boot보다 오래된 버전을 관리할 수 있다. 보고서가 알리도록 항목을 남긴다
        c.kept_parent.add(rel)
        c.item("PARENT_KEPT", rel, f"{par.group_id}:{par.artifact_id}")
        existing = [e for e in ed.dependency_elements(True)
                    if (ed.text_of(e, "groupId"), ed.text_of(e, "artifactId")) == (bom["group_id"], bom["artifact_id"])]
        if existing:
            for e in existing:
                cur = c.tree.resolve(rel, ed.text_of(e, "version") or "")
                if not cur or _older(cur, boot):
                    ed.set_ref_version(e, boot)
        else:
            ed.add_managed_dependency(GAV(group_id=bom["group_id"], artifact_id=bom["artifact_id"], version=boot,
                                          type="pom", scope="import"), first=True)
        compilers = ed.find_plugins(*COMPILER, where="all")
        if compilers:
            for pl in compilers:
                _ensure_conf(ed, pl, {"parameters": "true", "release": java})
        else:
            ed.set_property("maven.compiler.release", java)
            ed.set_property("maven.compiler.parameters", "true")
            c.own_props.update({(rel, "maven.compiler.release"), (rel, "maven.compiler.parameters")})


def _boot_plugin_versions(c: _Ctx) -> None:
    """프로젝트에 이미 있는 Spring Boot 플러그인의 버전을 맞춘다.
    starter parent 아래면 버전을 지우고, 아니면 대상 Boot 버전을 쓴다."""
    pl = _coord(c.rules, "boot.plugin")
    for rel in sorted(c.eds):
        ed = c.eds[rel]
        for el in ed.find_plugins(pl["group_id"], pl["artifact_id"], where="all"):
            if c.under_starter(rel):
                ed.remove_version(el)
            else:
                ed.set_ref_version(el, c.facts.boot_version)


# ---------------------------------------------------------------------------
# P4 Boot가 관리하는 버전
# ---------------------------------------------------------------------------
def _remove_dependency(ed: PomEditor, el: Any) -> None:
    """``<dependency>`` 하나를 지우고 비게 된 ``<dependencies>``와 ``<dependencyManagement>``도 지운다."""
    parent = el.getparent()
    grand = parent.getparent() if parent is not None else None
    ed.remove_node(el)
    ed.remove_if_empty(parent)
    if grand is not None and ed.local_name(grand) == "dependencyManagement":
        ed.remove_if_empty(grand)


_PLAIN_MANAGED = {"groupId", "artifactId", "version", "scope", "type"}


def _managed_versions(c: _Ctx) -> None:
    """Boot BOM이 관리하는 아티팩트의 명시 버전을 정리한다.
    - starter parent 아래면 명시 버전과 좌표뿐인 관리 항목을 지운다
    - 프로젝트 밖의 부모를 그대로 둔 체인이면 지우지 않고 BOM의 버전으로 바꾼다. 부모의 오래된 관리 버전이 이기지 않게 한다
    - BOM보다 높은 버전은 그대로 둔다
    - BOM 버전 속성을 덮어쓴 값은 아무도 참조하지 않고 BOM보다 높지 않을 때만 지운다

    Under a kept parent the property overrides are left alone. A pin above the BOM (Maven order,
    `PomFacts.managed_versions` / `bom_property_values`) is counted in `newer_pins_kept`, and only when the
    uploaded pom (`PomFacts.asis_poms`) had the same value at the same place: a value this run's recipes wrote
    (the upgrade runs after them) is an ordinary managed version. A pom without an uploaded counterpart keeps no
    pin. An artifact the BOM manages but whose BOM version is unknown keeps its explicit version under a kept
    parent."""
    bom = _coord(c.rules, "boot.bom")
    known = c.facts.managed_versions or {}
    for rel in sorted(c.eds):
        ed = c.eds[rel]
        kept = c.top(rel) in c.kept_parent
        for el, managed in dependency_elements(ed.root):
            g = c.tree.resolve(rel, ed.text_of(el, "groupId") or "")
            a = c.tree.resolve(rel, ed.text_of(el, "artifactId") or "")
            if not g or not a or c.fw.member(g, a) or (g, a) == (bom["group_id"], bom["artifact_id"]):
                continue
            version = ed.text_of(el, "version") or ""
            if not version or (ed.text_of(el, "scope") or "") in ("system", "import"):
                continue
            if (ed.text_of(el, "type") or "jar") != "jar" or ed.text_of(el, "classifier"):
                continue
            if not c.managed(g, a):
                continue
            bom_v = known.get(f"{g}:{a}", "")
            resolved = c.tree.resolve(rel, version)
            if bom_v and resolved and parse_version(resolved) > parse_version(bom_v) \
                    and c.uploaded_pin(rel, ed, el, managed):
                c.counts["newer_pins_kept"] += 1      # 프로젝트가 BOM보다 높게 고정한 버전은 그대로 둔다
                continue
            if kept:
                if bom_v and resolved != bom_v:
                    c.forget_version(ed, el)
                    if _set_version(ed, el, bom_v):
                        c.counts["managed_versions"] += 1
                continue
            if not managed:
                c.forget_version(ed, el)
                if _drop_version(ed, el):
                    c.counts["managed_versions"] += 1
                continue
            # 관리 항목은 버전 없이 둘 수 없다. 좌표와 버전뿐인 항목만 통째로 지운다
            names = {ed.local_name(x) for x in ed.children(el)}
            if names <= _PLAIN_MANAGED:
                c.forget_version(ed, el)
                _remove_dependency(ed, el)
                c.counts["managed_versions"] += 1
    _pin_kept_parent_management(c)
    _own_bom_imports(c)
    names = set(c.facts.bom_properties or ())
    if not names:
        return
    values = c.facts.bom_property_values or {}
    for _ in range(10):
        progress = False
        refs = _refs(ed.to_string() for ed in c.eds.values())
        for rel in sorted(c.eds):
            if c.top(rel) in c.kept_parent:
                continue                              # 부모를 그대로 둔 체인의 속성은 건드리지 않는다
            ed = c.eds[rel]
            index = _property_elements(ed)
            for name in sorted(set(index) & names):
                if (rel, name) in c.own_props or refs.get(name):
                    continue                          # 아직 쓰는 곳이 있으면 지우지 않는다
                value = (index[name][-1].text or "").strip()
                bom_v = values.get(name, "")
                if bom_v and value and parse_version(value) > parse_version(bom_v) \
                        and c.uploaded_property(rel, name, value):
                    if (rel, name) not in c.pins_seen:
                        c.pins_seen.add((rel, name))
                        c.counts["newer_pins_kept"] += 1
                    continue
                _drop_property(ed, index[name])
                c.counts["managed_versions"] += 1
                progress = True
        if not progress:
            break


def boot_bom_imports(cfg: Any, version: str) -> dict[str, str]:
    """Spring Boot BOM이 import하는 BOM과 그 버전(g:a -> 버전)을 반환한다. 읽지 못하면 빈 dict다.
    ``PomFacts.bom_imports``를 채울 때 호출한다. 예외를 던지지 않는다.

    Reads `spring-boot-dependencies:<version>` the way `sbmig.build.boot_bom.load_boot_bom_facts` does (local
    repository first, then the repository lookup) and keeps the `<scope>import</scope>` `<type>pom</type>` rows
    with their `${…}` resolved from the BOM's own properties."""
    try:
        from sbmig.build import boot_bom as bb
        reader = bb.PomReader(cfg, bb.local_repository(cfg), limit=1)
        text_, _where = reader.pom(bb.BOOT_GROUP, bb.BOOT_BOM, version)
        bom = bb.parse_pom(text_) if text_ else None
        if bom is None:
            return {}
        resolve = bb.make_resolver(bom.properties, bb.pom_builtins(bom))
        out: dict[str, str] = {}
        for g, a, v, typ, scope in bom.managed:
            if scope != "import" or typ != "pom":
                continue
            rg, ra, rv = resolve(g), resolve(a), resolve(v)
            if rg and ra and rv:
                out.setdefault(f"{rg}:{ra}", rv)
        return out
    except Exception:  # noqa: BLE001 - 보조 정보라서 읽지 못하면 빈 값으로 둔다
        return {}


def _covered_bom(c: _Ctx, g: str, a: str) -> str:
    """프로젝트가 import한 BOM을 Spring Boot BOM이 덮으면 Boot가 쓰는 그 BOM의 버전을 반환한다. 아니면 빈 문자열이다.
    - ``PomFacts.bom_imports``가 있으면 Boot BOM이 같은 BOM을 import할 때만 덮는 것으로 본다
    - 없으면 Boot BOM이 같은 groupId의 아티팩트를 관리할 때만 덮는 것으로 보고 그 가운데 가장 높은 버전을 쓴다

    The estimate (no `bom_imports`, i.e. the Boot BOM was readable and its imports were not) is conservative:
    group ids must be equal, no sub-group match, because a BOM wrongly taken as covered is removed and leaves its
    artifacts without a version. A release train's BOM carries the version of its artifacts, so the highest
    managed version of the group is the train's version. A BOM whose artifacts live in another group (Jackson's
    `com.fasterxml.jackson:jackson-bom` manages `com.fasterxml.jackson.core:*`) is not recognised by the estimate
    and stays."""
    imports = getattr(c.facts, "bom_imports", None)
    if imports is not None:
        return str(imports.get(f"{g}:{a}", "") or "")
    best = ""
    for key, v in (c.facts.managed_versions or {}).items():
        mg = key.split(":", 1)[0]
        if mg == g and v and (not best or parse_version(v) > parse_version(best)):
            best = v
    return best


def _own_bom_imports(c: _Ctx) -> None:
    """프로젝트가 직접 import한 BOM 가운데 Spring Boot BOM이 덮는 것을 명시 버전처럼 정리한다.
    - starter parent 아래면 Boot가 쓰는 버전보다 높지 않을 때 import 항목을 지운다
    - Boot보다 높고 올라온 pom에 같은 값으로 있던 버전은 프로젝트가 고정한 것으로 보고 둔다
    - 프로젝트 밖의 부모를 그대로 둔 체인이면 지우지 않고 Boot가 쓰는 버전으로 바꾼다

    The project's own management wins over the parent's (and over the starter parent's), so an own import of
    `spring-framework-bom` 6.1 keeps every Spring jar on 6.1 under Spring Boot 4.1. Profiles and in-tree parent
    poms are covered (every pom of the tree is visited); a property only the entry used goes with it (the orphan
    rule, through `forget_version`). Counted in `managed_versions`; a kept pin in `newer_pins_kept`.

    The Boot BOM's own import (`spring-boot-dependencies`) is a covered BOM too, at the target Boot version: under
    the starter parent (added by this plan or already there) it is removed, under a kept outside parent it is set
    to the target. A pin of it above the target stays and also gets an item (`BOM_PIN_KEPT` when the contract
    has that code, else `PARENT_KEPT`), because a Boot BOM above the parent's line is unusual."""
    bom = _coord(c.rules, "boot.bom")
    pin_code = "BOM_PIN_KEPT" if "BOM_PIN_KEPT" in ITEM_CODES else "PARENT_KEPT"
    for rel in sorted(c.eds):
        ed = c.eds[rel]
        kept = c.top(rel) in c.kept_parent
        for el, managed in dependency_elements(ed.root):
            if not managed or (ed.text_of(el, "scope") or "") != "import" or (ed.text_of(el, "type") or "") != "pom":
                continue
            g = c.tree.resolve(rel, ed.text_of(el, "groupId") or "")
            a = c.tree.resolve(rel, ed.text_of(el, "artifactId") or "")
            if not g or not a or c.fw.member(g, a):
                continue
            boot_bom = (g, a) == (bom["group_id"], bom["artifact_id"])
            boot_v = c.facts.boot_version if boot_bom else _covered_bom(c, g, a)
            version = ed.text_of(el, "version") or ""
            if not boot_v or not version:
                continue
            resolved = c.tree.resolve(rel, version)
            if resolved and parse_version(resolved) > parse_version(boot_v) and c.uploaded_pin(rel, ed, el, True):
                c.counts["newer_pins_kept"] += 1      # 프로젝트가 Boot보다 높게 고정한 BOM은 그대로 둔다
                if boot_bom:
                    c.item(pin_code, rel, f"{g}:{a}")
                continue
            c.forget_version(ed, el)
            if kept:
                if _set_version(ed, el, boot_v):
                    c.counts["managed_versions"] += 1
                continue
            _remove_dependency(ed, el)
            c.counts["managed_versions"] += 1


def _pin_kept_parent_management(c: _Ctx) -> None:
    """부모를 그대로 둔 체인에서 버전 없는 의존성의 관리 버전을 BOM의 버전으로 체인 맨 위 pom에 쓴다.
    프로젝트 밖의 부모가 관리하는 버전은 import한 BOM보다 우선한다. 그래서 그 부모의 오래된 버전이 쓰인다.

    Only artifacts the BOM manages with a known version (`PomFacts.managed_versions`), jar type without classifier,
    that no pom of the chain manages itself. The entry equals the BOM's version, so it changes nothing when the
    outside parent does not manage the artifact. Counted in `managed_versions`."""
    known = c.facts.managed_versions or {}
    done: set[tuple[str, str, str]] = set()
    for rel in sorted(c.eds):
        top = c.top(rel)
        if top not in c.kept_parent or top not in c.eds:
            continue
        chain = c.tree.chain(rel)
        for el, managed in dependency_elements(c.eds[rel].root):
            ed = c.eds[rel]
            if managed or ed.text_of(el, "version"):
                continue
            if (ed.text_of(el, "type") or "jar") != "jar" or ed.text_of(el, "classifier"):
                continue
            g = c.tree.resolve(rel, ed.text_of(el, "groupId") or "")
            a = c.tree.resolve(rel, ed.text_of(el, "artifactId") or "")
            bom_v = known.get(f"{g}:{a}", "")
            if not g or not a or not bom_v or c.fw.member(g, a) or (top, g, a) in done:
                continue
            if any(q in c.eds and c.eds[q].has_managed_dependency(g, a) for q in chain):
                continue
            done.add((top, g, a))
            c.eds[top].add_managed_dependency(GAV(group_id=g, artifact_id=a, version=bom_v))
            c.counts["managed_versions"] += 1


# ---------------------------------------------------------------------------
# P5, P6 웹 모듈
# ---------------------------------------------------------------------------
def _gav(d: dict[str, str], version: str | None = None, scope: str | None = None) -> GAV:
    """규칙에서 읽은 좌표를 pom에 넣을 ``GAV``로 바꾼다. ``scope``를 주지 않으면 규칙에 있는 scope를 쓴다."""
    return GAV(group_id=d["group_id"], artifact_id=d["artifact_id"], version=version,
               scope=scope if scope is not None else (d.get("scope") or None))


def _web_module(c: _Ctx, m: Module) -> None:
    """웹 모듈의 pom을 실행 가능한 Boot WAR를 만드는 pom으로 바꾼다.
    - 웹 starter와 내장 Tomcat을 넣고, JSP나 옮긴 데이터소스가 있으면 거기에 필요한 의존성도 넣는다
    - Boot 플러그인을 넣고 packaging을 ``war``로 바꾼다
    - web.xml이 없어도 WAR를 만들도록 war 플러그인 설정이나 속성을 쓴다
    버전을 알 수 없는 실행용 의존성은 넣지 않고 ``RUNTIME_DEPENDENCY`` 항목으로 알린다."""
    ed = c.eds.get(m.pom)
    if ed is None:
        return
    rel = m.pom
    starter = c.under_starter(rel)
    g, a = c.facts.web_starter
    ed.add_dependency(GAV(group_id=g, artifact_id=a))
    if m.dir in c.facts.datasource_moved:
        ed.add_dependency(_gav(_coord(c.rules, "boot.jdbc_starter")))
    if m.has_jsp:
        ed.add_dependency(_gav(_coord(c.rules, "boot.jasper")))
        if m.uses_jstl:
            for d in _coords(c.rules, "boot.jstl"):
                ed.add_dependency(_gav(d))
            _drop_javax_jstl(c, rel)
    for d in _coords(c.rules, "boot.runtime_dependencies"):
        key = f"{d['group_id']}:{d['artifact_id']}"
        if ed.has_dependency(d["group_id"], d["artifact_id"]):
            continue
        version = (c.facts.runtime_versions or {}).get(key, "")
        if not version:
            c.item("RUNTIME_DEPENDENCY", rel, key)
            continue
        ed.add_dependency(_gav(d, version=version))
    tomcat = _coord(c.rules, "boot.tomcat")
    ed.add_dependency(_gav(tomcat, scope=tomcat.get("scope") or "provided"), if_absent=False)
    pl = _coord(c.rules, "boot.plugin")
    if not ed.has_plugin(pl["group_id"], pl["artifact_id"]):
        if starter:
            ed.add_plugin(PluginInfo(group_id=pl["group_id"], artifact_id=pl["artifact_id"]))
        else:
            ed.add_plugin(PluginInfo(group_id=pl["group_id"], artifact_id=pl["artifact_id"],
                                     version=c.facts.boot_version), executions=[{"goals": ["repackage"]}])
    if m.packaging != "war" or ed.packaging() != "war":
        ed.set_packaging("war")
    wars = [(q, el) for q in c.tree.chain(rel) if q in c.eds
            for el in c.eds[q].find_plugins(*WAR_PLUGIN, where="all")]
    for q, el in wars:
        if starter:
            c.eds[q].remove_version(el)
        _ensure_conf(c.eds[q], el, {"failOnMissingWebXml": "false"})
    if not wars:
        ed.set_property("failOnMissingWebXml", "false")
        c.own_props.add((rel, "failOnMissingWebXml"))


def _drop_javax_jstl(c: _Ctx, rel: str) -> None:
    """jakarta JSTL을 넣은 웹 모듈에서 javax 시절 JSTL 선언을 지운다. 프로젝트 안의 부모 pom도 본다.
    javax JSTL jar가 남으면 JSTL core URI의 TLD를 가로채서 JSP가 실행 중에 실패한다.

    List: the shared `knowledge/libraries/jstl.yml` (`sbmig.core.jstl.javax_era_jstl`, the full migration reads
    the same one) plus the rule word `boot.jstl_superseded` (`g:a`) of a company overlay. Dependencies and
    dependency-management entries, top level and inside `<profiles>`, of the module pom and its in-tree chain."""
    keys = set(javax_era_jstl()) | set(c.rules.strs("boot.jstl_superseded"))
    for q in c.tree.chain(rel):
        ed = c.eds.get(q)
        if ed is None:
            continue
        for el, _managed in dependency_elements(ed.root):
            g = c.tree.resolve(q, ed.text_of(el, "groupId") or "")
            a = c.tree.resolve(q, ed.text_of(el, "artifactId") or "")
            if f"{g}:{a}" not in keys:
                continue
            c.forget_version(ed, el)
            _remove_dependency(ed, el)
            c.jstl_removed.append(f"{q}: {g}:{a}")


# ---------------------------------------------------------------------------
# 고아가 된 버전 속성
# ---------------------------------------------------------------------------
_SCAN_CHUNK = 1024 * 1024
_SCAN_LIMIT = 256 * 1024 * 1024          # pom 밖 참조를 찾을 때 읽는 바이트 상한. 넘으면 모든 이름을 남긴다


def referenced_outside_poms(root: Path, names: list[str], poms: set[str], skip_dirs: set[str],
                            scan_roots: list[str]) -> set[str]:
    """Maven이 필터링할 수 있는 프로젝트 파일이 ``${이름}``이나 ``@이름@``으로 참조하는 이름을 반환한다.
    필터링되는 리소스는 Maven이 속성을 치환한다. 그래서 이런 속성은 지우면 안 된다.
    ``scan_roots`` 아래의 파일만 본다. 링크는 따라가지 않는다. 다 읽지 못하면 모든 이름을 반환한다.

    The match rule is `sbmig.restructure.restructurer.names_referenced_outside_poms` (every text file under
    the roots counts; a NUL in the first 8 KiB = binary, skipped). Narrower than it in WHERE it looks: only
    under `scan_roots` (`_filter_roots`: each module's `src/` plus every `<directory>` / `<filter>` /
    `<descriptor>` a pom names, the whole module when such a path cannot be resolved); a README or a test
    expectation file at a module root is no filtering input of a default build. Walls: no symlink, regular
    files only, `files.skip_dirs` pruned below a root, at most `_SCAN_LIMIT` bytes in all."""
    want = sorted({n for n in names if n})
    if not want:
        return set()
    alt = b"|".join(re.escape(n.encode("utf-8")) for n in want)
    pat = re.compile(rb"\$\{(" + alt + rb")\}|@(" + alt + rb")@")
    keep = max(len(n.encode("utf-8")) for n in want) + 3
    found: set[str] = set()
    budget = [_SCAN_LIMIT]

    def scan(path: str) -> bool:
        """파일 하나를 읽어 참조를 모은다. 읽기 상한을 넘으면 False를 반환한다."""
        with open(path, "rb") as fh:
            tail, first = b"", True
            while True:
                chunk = fh.read(_SCAN_CHUNK)
                if not chunk:
                    return True
                budget[0] -= len(chunk)
                if budget[0] < 0:
                    return False
                if first and b"\x00" in chunk[:8192]:
                    return True                        # 바이너리 파일은 치환 대상이 아니다
                first = False
                buf = tail + chunk
                for m in pat.finditer(buf):
                    found.add((m.group(1) or m.group(2)).decode("utf-8"))
                tail = buf[-keep:]

    stack: list[Path] = []
    for rel in sorted(set(scan_roots), reverse=True):
        f, _why = safe_file(root, rel)
        if f is not None:
            try:
                if rel not in poms and not scan(str(f)):
                    return set(want)
            except OSError:
                pass
            continue
        d = safe_dir(root, rel)
        if d is not None:
            stack.append(d)
    seen: set[str] = set()
    while stack:
        d = stack.pop()
        if str(d) in seen:
            continue
        seen.add(str(d))
        try:
            with os.scandir(d) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            return set(want)
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name not in skip_dirs:
                        stack.append(Path(e.path))
                    continue
                if not e.is_file(follow_symlinks=False):
                    continue
                if Path(e.path).relative_to(root).as_posix() in poms:
                    continue
                if not scan(e.path):
                    return set(want)
            except OSError:
                continue
            if len(found) == len(want):
                return found
    return found


_PATH_ELEMENTS = frozenset({"directory", "filter", "descriptor"})
_BASEDIR_PREFIXES = ("${project.basedir}/", "${basedir}/")


def _filter_roots(tree: Tree) -> list[str]:
    """Maven이 필터링할 수 있는 파일이 있는 경로 목록을 반환한다. 모듈마다 ``src``와 pom이 적은 경로다.
    풀 수 없는 경로가 있으면 그 모듈 폴더 전체를 넣는다."""
    out: set[str] = set()
    for rel, tp in tree.poms.items():
        out.add(_join(tp.dir, "src"))
        for el in tp.root.iter():
            if _local_name(el) not in _PATH_ELEMENTS:
                continue
            raw = (el.text or "").strip().replace("\\", "/")
            if not raw:
                continue
            for pre in _BASEDIR_PREFIXES:
                raw = raw.removeprefix(pre)
            value = tree.resolve(rel, raw)
            parts = value.split("/") if value else []
            if not value or value.startswith("/") or ".." in parts or ":" in value:
                out.add(tp.dir)                        # 어디를 가리키는지 모르면 모듈 전체를 본다
            else:
                out.add(_join(tp.dir, value.strip("/")))
    return sorted(out)


def _join(d: str, rel: str) -> str:
    """모듈 폴더와 그 안의 경로를 잇는다. 폴더 ``.``은 프로젝트 루트라 앞에 붙이지 않는다."""
    return rel if d == "." else (d if rel in ("", ".") else f"{d}/{rel}")


def _local_name(el: Any) -> str:
    """이름공간을 뺀 요소 이름을 반환한다. 주석처럼 요소가 아닌 노드면 빈 문자열이다."""
    tag = getattr(el, "tag", None)
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _orphan_properties(c: _Ctx) -> None:
    """지운 버전만 참조하던 버전 속성을 지운다. 다른 곳이 참조하던 속성은 남긴다.
    - 편집 전에 그 속성의 참조가 모두 이번에 지운 버전이었어야 한다
    - 편집 뒤 어느 pom도 참조하지 않아야 하고 값이 버전처럼 생겨야 한다
    - pom이 아닌 파일이 참조하면 남긴다

    At least as careful as `Restructurer._drop_orphan_version_properties`: same value shape
    (`VERSION_LIKE_RE`), same outside-pom scan; narrower candidates (only names whose every pre-edit reference
    was a version this plan removed). Properties this plan wrote are never candidates, nor any property of a
    chain whose parent outside the tree is kept (that parent may read it)."""
    before = _refs(c.original_texts.values())
    after = _refs(ed.to_string() for ed in c.eds.values())
    props = {rel: ed.properties() for rel, ed in c.eds.items()}
    cands: list[tuple[str, str, str]] = []
    for name, removed in sorted(c.removed_refs.items()):
        if before.get(name, 0) != removed or after.get(name):
            continue
        for rel in sorted(c.eds):
            value = props[rel].get(name)
            if value is None or (rel, name) in c.own_props or not VERSION_LIKE_RE.match(value.strip()):
                continue
            if c.top(rel) in c.kept_parent:
                continue                              # 프로젝트 밖의 부모가 이 속성을 읽을 수 있다
            cands.append((rel, name, value.strip()))
    if not cands:
        return
    used = referenced_outside_poms(c.tree.root, [n for _r, n, _v in cands], set(c.tree.poms),
                                   set(c.rules.strs("files.skip_dirs")), _filter_roots(c.tree))
    for rel, name, value in cands:
        if name in used:
            continue
        ed = c.eds[rel]
        els = _property_elements(ed).get(name, [])
        if els:
            _drop_property(ed, els)
            c.props_removed.append(f"{rel}: {name}={value}")


def _declared(c: _Ctx, rel: str, g: str, a: str) -> bool:
    """모듈 pom이나 프로젝트 안의 부모 pom이 이 g:a를 직접 의존성으로 선언했으면 True를 반환한다."""
    return any(q in c.eds and c.eds[q].has_dependency(g, a) for q in c.tree.chain(rel))


def _add_library(c: _Ctx, m: Module, d: dict[str, str]) -> None:
    """의존성 하나를 버전 없이 넣는다. Boot BOM이 관리하지 않으면 넣지 않고 ``RUNTIME_DEPENDENCY`` 항목을 남긴다."""
    ed = c.eds.get(m.pom)
    if ed is None or _declared(c, m.pom, d["group_id"], d["artifact_id"]):
        return
    if not c.managed(d["group_id"], d["artifact_id"]):
        c.item("RUNTIME_DEPENDENCY", m.pom, f"{d['group_id']}:{d['artifact_id']}")
        return
    ed.add_dependency(_gav(d))


def _declared_in_dependencies(c: _Ctx, rel: str, g: str, a: str) -> bool:
    """체인의 pom 가운데 하나가 이 g:a를 ``<dependencies>``에 선언했으면 True를 반환한다. 프로필도 센다.
    관리 항목만 있는 것은 선언으로 보지 않는다."""
    for q in c.tree.chain(rel):
        ed = c.eds.get(q)
        if ed is None:
            continue
        for el, managed in dependency_elements(ed.root):
            if not managed and (c.tree.resolve(q, ed.text_of(el, "groupId") or ""),
                                c.tree.resolve(q, ed.text_of(el, "artifactId") or "")) == (g, a):
                return True
    return False


def _kept_libraries(c: _Ctx, modules: list[Module]) -> None:
    """남는 Spring XML이 쓰는 클래스의 라이브러리를 모듈 pom에 넣는다. 이미 선언한 것은 버전까지 그대로 둔다.
    - Boot BOM이 관리하면 버전 없이 넣는다
    - 아니면 ``PomFacts.runtime_versions``의 버전으로 넣는다
    - 버전을 모르면 넣지 않고 ``RUNTIME_DEPENDENCY`` 항목을 남긴다

    Input: `PomFacts.kept_libraries` (module dir -> set of `g:a`, filled by the pipeline from the classes of
    `boot.kept_class_libraries` its kept XML uses). "Declared" = a `<dependencies>` entry (a profile counts) of the
    module pom or a parent pom of the tree; a management entry alone is not."""
    wanted = getattr(c.facts, "kept_libraries", None) or {}
    for m in modules:
        ed = c.eds.get(m.pom)
        if ed is None:
            continue
        for key in sorted(wanted.get(m.dir, set()) or set()):
            g, _, a = str(key).partition(":")
            if not g or not a or _declared_in_dependencies(c, m.pom, g, a):
                continue
            if c.managed(g, a):
                ed.add_dependency(GAV(group_id=g, artifact_id=a))
                continue
            version = (c.facts.runtime_versions or {}).get(key, "")
            if not version:
                c.item("RUNTIME_DEPENDENCY", m.pom, key)
                continue
            ed.add_dependency(GAV(group_id=g, artifact_id=a, version=version))


def _jdbc_library(c: _Ctx, modules: list[Module]) -> None:
    """datasource가 XML에 남은 모듈에 ``boot.jdbc_library``(spring-jdbc)를 넣는다.
    datasource를 옮겨 JDBC starter를 받는 모듈과 이미 선언한 모듈에는 넣지 않는다.

    Plain spring-jdbc, never the Boot JDBC starter: the starter would switch on Boot's own datasource
    auto-configuration next to the project's kept bean. "Already declared" also covers an in-tree parent's direct
    dependency and the JDBC starter itself."""
    d = _coord(c.rules, "boot.jdbc_library")
    starter = _coord(c.rules, "boot.jdbc_starter")
    for m in modules:
        if m.dir not in (c.facts.datasource_kept or set()) or m.dir in (c.facts.datasource_moved or set()):
            continue
        if _declared(c, m.pom, starter["group_id"], starter["artifact_id"]):
            continue
        _add_library(c, m, d)


def _filters_resources(root: Any) -> bool:
    """pom에 ``<filtering>true</filtering>``가 있으면 True를 반환한다. 리소스 안의 ``${...}``를 Maven이 바꾼다는 뜻이다."""
    for el in root.iter():
        if _local_name(el) == "filtering" and (el.text or "").strip().lower() == "true":
            return True
    return False


def _filter_delimiters(c: _Ctx) -> None:
    """새로 starter parent를 받은 체인에서 리소스를 필터링하는 pom에 Maven 기본 구분자를 다시 켠다.
    starter parent는 구분자를 ``@...@``로만 바꾼다. 그대로 두면 ``${...}``가 치환되지 않는다.

    `<useDefaultDelimiters>true</useDefaultDelimiters>` on maven-resources-plugin (build plugins of the pom
    that declares `<filtering>true</filtering>`, no version: the Boot BOM's plugin management has it); both
    `${…}` and `@…@` are then replaced, as before the upgrade. An explicit `useDefaultDelimiters` the project
    wrote is left as it is."""
    for rel in sorted(c.eds):
        if c.top(rel) not in c.new_starter:
            continue
        ed = c.eds[rel]
        if not _filters_resources(ed.root):
            continue
        plugins = ed.find_plugins(*RESOURCES_PLUGIN, where="build")
        if not plugins:
            ed.add_plugin(PluginInfo(group_id=RESOURCES_PLUGIN[0], artifact_id=RESOURCES_PLUGIN[1],
                                     configuration={"useDefaultDelimiters": "true"}))
            continue
        for pl in plugins:
            conf = ed.child(pl, "configuration")
            if conf is not None and ed.child(conf, "useDefaultDelimiters") is not None:
                continue
            _ensure_conf(ed, pl, {"useDefaultDelimiters": "true"})


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------
# NOT_WEB 항목의 사유 코드. ``what``은 ``<사유>: <모듈 폴더>``이다. 사유가 없으면 모듈 폴더만 쓴다
NOT_WEB_REASONS = (
    "ear-packaging",        # packaging이 ear인 모듈. 안에 든 WAR가 Jakarta Servlet 6의 Spring Boot 애플리케이션이 된다
)


def _extra_members(tree: Tree, fw: Framework, facts: PomFacts) -> frozenset[tuple[str, str]]:
    """이름은 사내 프레임워크 같은데 다른 groupId로 선언한 아티팩트를 찾아 (groupId, artifactId)로 반환한다.
    공식 groupId에 대상 버전이 있는 것만 담는다. 담긴 아티팩트는 프레임워크와 함께 버전을 올리고 공식 groupId로 옮긴다.
    저장소에 없는 것은 팀이 따로 만든 라이브러리일 수 있어 담지 않는다. 조회에 실패한 것도 담지 않는다.
    공식 groupId를 설정하지 않았거나 프로젝트에서 프레임워크를 찾지 못했으면 빈 집합이다.

    Such an element (`com.example.sys:example-fw-web` beside a core under the official group id) is then family
    for the whole plan: P2 raises it, `_move_groups` moves it, P2c and the parent rule see it, and the planned
    poms read again (`pipeline._raised_modules`) find it under the official group id. One not published under
    the official group id stays out of the family: it may be a team's own library with a similar name, and it
    gets no item, as before. Dependencies, management entries (profiles included) and `<parent>`; never an
    `<exclusion>`."""
    if not fw.official or not fw.group_id:
        return frozenset()
    seen: set[tuple[str, str]] = set()
    for rel in sorted(tree.poms):
        tp = tree.poms[rel]
        pairs = [(tree.resolve(rel, text(el, "groupId")), tree.resolve(rel, text(el, "artifactId")))
                 for el, _m in dependency_elements(tp.root)]
        if tp.parent_gav is not None:
            pairs.append((tree.resolve(rel, tp.parent_gav[0]), tree.resolve(rel, tp.parent_gav[1])))
        seen.update((g, a) for g, a in pairs if g and a and g not in (fw.group_id, fw.official))
    out: set[tuple[str, str]] = set()
    for g, a in sorted(seen):
        if not fw.name_matches(g, a):
            continue
        try:
            ok = bool(facts.published(fw.official, a))
        except Exception:  # noqa: BLE001 - 조회 함수가 실패하면 릴리스가 없는 것으로 본다
            ok = False
        if ok:
            out.add((g, a))
    return frozenset(out)


# ---------------------------------------------------------------------------
# 다른 groupId와 다른 이름으로 올린 프레임워크의 옛 빌드
# ---------------------------------------------------------------------------
OLD_BUILD_MIN_SHARE = 0.5       # 옛 jar의 클래스 가운데 새 프레임워크에 있어야 하는 비율
MAX_OLD_BUILDS = 20             # 한 계획에서 내용을 확인하는 옛 빌드 (g, a, 버전)의 상한
MAX_OFFICIAL_JARS = 20          # 클래스를 읽는 공식 아티팩트의 상한


def _plain_jar(tree: Tree, rel: str, el: Any) -> bool:
    """의존성 요소가 저장소의 jar를 가리키면 True를 반환한다. 다른 type과 system, import scope는 False다."""
    typ = text(el, "type")
    return (not typ or tree.resolve(rel, typ) == "jar") and \
        (tree.resolve(rel, text(el, "scope")) or text(el, "scope")) not in ("system", "import")


def _managed_version(tree: Tree, rel: str, key: tuple[str, str, str, str]) -> str:
    """pom의 부모 체인에서 같은 키의 관리 항목이 정한 버전을 반환한다. 없거나 풀지 못하면 빈 문자열이다."""
    return tree.resolve(rel, managed_in_chain(tree, rel, key))


def _old_builds(tree: Tree, fw: Framework, facts: PomFacts) -> dict[tuple[str, str], str]:
    """팀이 다른 groupId로 올린 프레임워크의 옛 빌드를 찾아 (g, a)와 바꿔 쓸 공식 아티팩트 이름을 반환한다.
    - 이름이 프레임워크 같고, 같은 이름이 공식 groupId의 대상 버전에 없는 jar만 본다
    - 옛 jar의 클래스가 공식 jar들에 절반 이상 있으면 바꾼다. 가장 많이 든 아티팩트 하나를 고른다
    - 버전을 모르거나 jar를 읽지 못하면 그대로 둔다. core의 클래스를 읽지 못하면 아무것도 바꾸지 않는다

    Contract: docs/INTERFACES.md "v2.1z-fs". The decision is per `(g, a)`: when the poms name several versions of
    one, a readable version below the share leaves it alone, and the hits of the readable ones are summed."""
    ask = facts.jar_classes
    if ask is None or not fw.official or not fw.group_id:
        return {}

    def published(a: str) -> bool | None:
        try:
            return bool(facts.published(fw.official, a))
        except Exception:  # noqa: BLE001 - 조회에 실패하면 없는 것인지 알 수 없다
            return None

    def read(g: str, a: str, v: str) -> frozenset[str]:
        try:
            return frozenset(ask(g, a, v) or ())
        except Exception:  # noqa: BLE001 - 읽지 못한 jar는 클래스를 모르는 것으로 둔다
            return frozenset()

    def shown(*parts: str) -> str:
        return ":".join(p if safe_name(p) else "?" for p in parts)

    found: set[tuple[str, str, str]] = set()
    declared: set[str] = set()                        # 같은 이름이 공식 groupId에도 있는 계열 아티팩트
    for rel in sorted(tree.poms):
        for el, _managed in dependency_elements(tree.poms[rel].root):
            g, a = tree.resolve(rel, text(el, "groupId")), tree.resolve(rel, text(el, "artifactId"))
            if not g or not fw.looks_named(g, a):
                continue
            state = published(a)
            if state:
                declared.add(a)
            if state is not False or g == fw.official or not _plain_jar(tree, rel, el):
                continue
            v = tree.resolve(rel, text(el, "version")) if text(el, "version") else \
                _managed_version(tree, rel, dep_key(tree, rel, el))
            if v:
                found.add((g, a, v))
    if not found:
        return {}
    names = [fw.core, *sorted((declared | set(facts.family_names)) - {fw.core})][:MAX_OFFICIAL_JARS]
    official = {fw.core: read(fw.official, fw.core, facts.target_version)}
    if not official[fw.core]:
        log.info("framework jar %s: not read", shown(fw.official, fw.core, facts.target_version))
        return {}
    for name in names[1:]:
        official[name] = read(fw.official, name, facts.target_version)
    union = frozenset().union(*official.values())
    checked = [(k, read(*k)) for k in sorted(found)[:MAX_OLD_BUILDS]]
    hits: dict[tuple[str, str], Counter[str]] = {}
    short: set[tuple[str, str]] = set()
    for (g, a, _v), classes in checked:
        if classes and len(classes & union) / len(classes) < OLD_BUILD_MIN_SHARE:
            short.add((g, a))
        elif classes:
            hits.setdefault((g, a), Counter()).update({n: len(classes & got) for n, got in official.items()})
    out = {k: min(n, key=lambda x: (-n[x], x != fw.core, x)) for k, n in hits.items() if k not in short}
    for (g, a, v), classes in checked:
        if not classes:
            log.info("framework jar %s: not read", shown(g, a, v))
            continue
        each = sorted(((n, len(classes & got)) for n, got in official.items()), key=lambda x: (-x[1], x[0]))
        where = ", ".join(f"{shown(n)} {k}" for n, k in each if k)
        log.info("framework jar %s: %d of %d classes are in the upgraded framework%s: %s", shown(g, a, v),
                 len(classes & union), len(classes), f" ({where})" if where else "",
                 f"replaced by {shown(fw.official, out[(g, a)])}" if (g, a) in out else "left as it is")
    return out


def _replace_old_builds(c: _Ctx) -> None:
    """``_old_builds``가 고른 옛 빌드의 선언을 공식 아티팩트로 바꿔 쓴다. pom 계획의 마지막 단계다.
    - groupId와 artifactId를 바꾸고, 쓰여 있던 버전은 대상 버전으로 바꾸고, ``<classifier>``는 지운다
    - 같은 목록에 그 공식 아티팩트가 이미 있으면 이 선언을 지운다
    - scope, optional, exclusion은 그대로 두고 ``<exclusion>`` 안의 옛 좌표도 바꾸지 않는다

    A version-less element stays version-less when a management entry of its in-tree chain (rewritten here too)
    gave it its version; managed by a pom outside the project only, it gets the literal target: that pom manages
    the old coordinates. One `GROUP_CHANGED` item per pom and artifact (`replaced: <old g>:<a>, <new g>:<a>`),
    count `groups_changed` per element."""
    tree, fw = c.tree, c.fw
    seen: set[tuple[str, str]] = set()
    for rel in sorted(c.eds) if fw.replaced else ():
        ed = c.eds[rel]
        for el, managed in dependency_elements(ed.root):
            g, a = c.group_of(rel, el), tree.resolve(rel, text(el, "artifactId"))
            target = fw.replaced.get((g, a))
            if target is None or not _plain_jar(tree, rel, el):
                continue
            twin = _plain_twin(c, rel, el, fw.official, target)
            if twin is not None:
                if not managed:
                    _widen(c, rel, twin, el)
                _remove_dependency(ed, el)
            else:
                literal = bool(text(el, "version")) or not _managed_version(tree, rel, dep_key(tree, rel, el))
                ed.set_child_text(el, "groupId", fw.official)
                ed.set_child_text(el, "artifactId", target)
                ed.set_child_text(el, "version", c.facts.target_version if literal else None)
                ed.set_child_text(el, "classifier", None)
            c.counts["groups_changed"] += 1
            names = ", ".join(x for x in (safe_coordinate(g, a), safe_coordinate(fw.official, target)) if x)
            what = f"replaced: {names}" if names else "replaced"
            if (rel, what) not in seen:
                seen.add((rel, what))
                c.items.append(Item("GROUP_CHANGED", rel if safe_name(rel.replace(" ", "_")) else "", what))


def _widen(c: _Ctx, rel: str, kept: Any, gone: Any) -> None:
    """지울 선언의 scope가 남길 선언보다 넓으면 남길 선언에 그 scope를 쓴다. optional도 한쪽이 아니면 지운다.
    그대로 지우면 test로만 선언한 아티팩트가 남아 컴파일이 깨질 수 있다."""
    ed, tree = c.eds[rel], c.tree

    def val(el: Any, name: str) -> str:
        return (tree.resolve(rel, text(el, name)) or text(el, name)).lower()
    old, new = val(kept, "scope") or "compile", val(gone, "scope") or "compile"
    if _SCOPE_RANK.get(new, 0) > _SCOPE_RANK.get(old, 9):
        ed.set_child_text(kept, "scope", None if new == "compile" else new)
    if val(kept, "optional") == "true" and val(gone, "optional") != "true":
        ed.set_child_text(kept, "optional", None)


def plan_poms(root: Path, summary: Summary, rules: Any, facts: PomFacts, generated_root: str = "") -> PomPlan:
    """업그레이드에서 바뀌는 pom의 새 바이트를 만든다. 바뀐 pom만 ``files``에 담는다. 파일에는 쓰지 않는다.
    - 올릴 것이 없는 프로젝트면 빈 계획을 반환한다
    - core 아티팩트에 대상 버전 릴리스가 없으면 아무 pom도 바꾸지 않고 ``REMOVED_MODULE`` 항목만 남긴다
    - 대상 버전에 릴리스가 없는 계열 아티팩트는 버전을 그대로 두고 ``REMOVED_MODULE`` 항목을 남긴다
    - 웹 모듈도 Boot 방식 모듈도 아닌 모듈마다 ``NOT_WEB`` 항목을 남긴다
    - 프로젝트 밖의 부모를 그대로 둔 최상위 pom마다 ``PARENT_KEPT`` 항목을 남긴다. 부모가 같아도 pom마다 남긴다
    - 편집기가 읽지 못한 pom은 고치지 않고 pom마다 ``UNREADABLE`` 항목을 남긴다
    - ``generated_root``의 임시 루트 pom은 고치지 않는다. 그 pom이 나열한 pom이 루트 pom 자리에 선다

    The generated root is not in the tree (``modules.read_tree``), so every rule that acts on "the pom whose
    parent is not in the tree" acts on the top pom it lists (docs/INTERFACES.md "v2.1z-co")."""
    plan = PomPlan(counts={"poms": 0, "family_versions": 0, "managed_versions": 0, "newer_pins_kept": 0,
                           "classifiers_removed": 0, "classifiers_kept": 0, "groups_changed": 0})
    if not summary.framework or not summary.upgradable or not summary.group_id:
        return plan
    if not core_published(summary, facts):
        plan.items.append(Item("REMOVED_MODULE", "", f"{summary.release_group()}:{summary.core}"))
        return plan
    tree = read_tree(Path(root), rules, generated_root)
    fw = Framework(group_id=summary.group_id, core=summary.core, prefix=family_prefix(summary.core),
                   prefixes=family_prefixes(rules), own=own_artifacts(tree), official=configured_group(rules))
    fw.extra = _extra_members(tree, fw, facts)
    fw.replaced = _old_builds(tree, fw, facts)
    c = _Ctx(tree, rules, facts, fw)
    c.items.extend(tree.problems)
    originals: dict[str, bytes] = {}
    for rel in sorted(tree.poms):
        try:
            ed = PomEditor(Path(root) / rel)
        except PomEditError:
            c.item("UNREADABLE", rel, "not-parsed")
            continue
        c.eds[rel] = ed
        originals[rel] = pom_bytes(ed)
        c.original_texts[rel] = ed.to_string()
    _family(c)
    _classifiers(c)
    _boot_management(c)
    by_pom = {m.pom: m for m in summary.modules}
    for rel in tree.modules:
        m = by_pom.get(rel)
        if m is None:
            continue
        if m.web_xml:
            _web_module(c, m)
        elif m.packaging != "pom" and not m.boot_style:
            # EAR 모듈은 사유를 앞에 붙인다. 안에 든 WAR가 Spring Boot 애플리케이션이 된다
            ear = (m.packaging or "").strip().lower() == "ear"
            c.item("NOT_WEB", rel, f"ear-packaging: {m.dir}" if ear else m.dir)
    in_tree = [by_pom[r] for r in tree.modules if r in by_pom]
    _kept_libraries(c, in_tree)
    _jdbc_library(c, in_tree)
    _filter_delimiters(c)
    _boot_plugin_versions(c)
    _managed_versions(c)
    _orphan_properties(c)
    _replace_old_builds(c)
    for rel in sorted(c.eds):
        data = pom_bytes(c.eds[rel])
        if data != originals[rel]:
            plan.files[rel] = data
    c.counts["poms"] = len(plan.files)
    plan.items = c.items
    plan.counts = c.counts
    return plan


__all__ = [
    "CLASSIFIER_REASONS",
    "CLASSIFIER_REMOVED_REASONS",
    "COMPILER",
    "GROUP_REASONS",
    "MAX_CLASSIFIER_CHECKS",
    "NOT_WEB_REASONS",
    "OLD_BUILD_MIN_SHARE",
    "RESOURCES_PLUGIN",
    "UNREADABLE_REASONS",
    "WAR_PLUGIN",
    "boot_bom_imports",
    "core_published",
    "plan_poms",
    "pom_bytes",
    "referenced_outside_poms",
]
