"""사내 프레임워크 버전이 회사가 지원하는 가장 낮은 버전보다 낮은지 판단하는 모듈.
판단할 근거를 모으고, 거절 문구와 저널 내용을 만든다.

The setting is `framework.min_supported_version` (a company value; empty = no check). `below` is the one rule
for "lower": the leading numeric dot-separated components, as many as the floor names, compared as numbers; a
qualifier never makes a version lower. It deliberately does not use `sbmig.plan.versions.parse_version` (Maven's
qualifier ordering would call `4.0.0-SNAPSHOT` lower than `4`). `judge` takes the items of one moment (intake for
mode `convert`, analysis otherwise) and the LOWEST readable version decides. The artifacts the patterns of
`framework.artifacts` accept are the items (never the framework's whole group), and an artifact a pom of the tree
builds is never one. Only when those give no answer (`undecided`) are two wider readings taken: the same artifact
name under another group id (`other_group_items`), and, with no item at all, the declarations a planned upgrade
raises (`upgrade_family_items`). Contract: docs/INTERFACES.md "v2.1z-dn", "v2.1z-gd".
"""
from __future__ import annotations

import fnmatch
import logging
import posixpath
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("sbmig.analyze.framework_floor")

FLOOR_FLAG = "framework-version-unsupported"
FLOOR_PREFIX = "framework version not supported:"
UNKNOWN_PREFIX = "framework version not judged:"
SETTING = "framework.min_supported_version"
LINE_ITEMS = 5                                 # 인수인계 줄에 적는 항목 수
JOURNAL_ITEMS = 20                             # 저널에 적는 항목 수
IN_HOUSE = "in-house"                          # 프레임워크 이름을 모를 때 영어 문장에 쓰는 말
OTHER_GROUP = "direct-other-group"             # 설정한 아티팩트를 다른 groupId로 선언한 항목
UPGRADE_FAMILY = "upgrade-family"              # 업그레이드가 올릴 계열 아티팩트의 선언
UPGRADE_PARENT = "upgrade-family-parent"       # 업그레이드가 올릴 계열 부모 pom
_WIDER = (OTHER_GROUP, UPGRADE_FAMILY, UPGRADE_PARENT)

_MAX_LEN = 64
_MAX_DIGITS = 9
_LEADING_RE = re.compile(r"\d+(?:\.\d+)*")


def _parts(text: Any) -> tuple[int, ...] | None:
    """버전 앞부분의 숫자 마디를 읽는다. 판단할 수 없는 값이면 None을 반환한다."""
    if not isinstance(text, str):
        return None
    s = text.strip()
    if not s or len(s) > _MAX_LEN or "${" in s or any(ch in s for ch in "[(,"):
        return None
    m = _LEADING_RE.match(s)
    if m is None:
        return None
    pieces = m.group(0).split(".")
    if any(len(p) > _MAX_DIGITS for p in pieces):
        return None
    return tuple(int(p) for p in pieces)


def below(version: Any, floor: Any) -> bool | None:
    """버전이 지원하는 가장 낮은 버전보다 낮으면 True, 아니면 False를 반환한다. 판단할 수 없으면 None이다.
    - 두 값의 앞부분 숫자 마디만 본다. 3.9.9-RELEASE는 3.9.9, 4.0.0.RELEASE는 4.0.0이다
    - 기준 값이 적은 마디 수만큼 숫자로 비교한다. 버전에 없는 마디는 0으로 본다
    - 빈 값, 숫자로 시작하지 않는 값, ``${``가 남은 값, 범위, 너무 긴 값은 None이다

    `4.0.0-SNAPSHOT` and `4.0.0-RC1` are not below `4`: the company means the version line. Linear work on any
    input (64 characters at most, no backtracking)."""
    v, f = _parts(version), _parts(floor)
    if v is None or f is None:
        return None
    padded = v + (0,) * max(0, len(f) - len(v))
    return padded[:len(f)] < f


@dataclass
class FloorItem:
    """판단에 쓴 프레임워크 아티팩트 하나를 담는 클래스. 아티팩트, 버전, 출처, 올린 트리 안의 위치다."""
    artifact: str
    version: str | None
    source: str
    where: str
    why: str = ""                              # pom 글 밖에서 버전이 바뀔 수 있으면 그 이유. 있으면 판단에 쓰지 않는다
    module: str = ""                           # 이 항목이 속한 모듈의 pom 경로. 모르거나 집계 pom이면 빈 값이다
    maven: bool = False                        # Maven이 정한 버전이고 선언의 <version> 글과 다르면 True
    written: str | None = None                 # 판단하지 못한 항목이면 pom에 쓰인 버전 글

    @property
    def readable(self) -> bool:
        """판단에 쓸 수 있는 버전이면 True를 반환한다.
        버전 글을 숫자로 읽을 수 없거나 pom 밖에서 버전이 바뀔 수 있으면(``why``) False다."""
        return not self.why and _parts(self.version) is not None

    def journal(self) -> dict[str, Any]:
        """저널에 넣을 항목 내용을 반환한다. 이유는 있을 때만 넣는다."""
        out = {"artifact": self.artifact, "version": self.version, "source": self.source, "where": self.where}
        if self.why:
            out["why"] = self.why
        return out

    def place(self) -> str:
        """어디서 찾았는지를 ``<출처>: <위치>`` 꼴로 반환한다. 부모에서 온 항목은 ``parent of <위치>``다.
        부모에서 온 항목의 위치는 그것을 물려받은 pom이다."""
        if self.source in ("parent", UPGRADE_PARENT):
            return f"parent of {self.where}"
        # 넓게 찾은 선언도 pom의 직접 선언이다. 어떻게 찾았는지는 저널의 source에만 남긴다
        source = "direct" if self.source in _WIDER else self.source
        return f"{source}: {self.where}" + (", resolved by Maven" if self.maven else "")

    def text(self) -> str:
        """인수인계 줄에 쓰는 ``<g:a> <버전> (<찾은 곳>)`` 꼴의 문자열을 반환한다."""
        return f"{self.artifact} {self.version or '?'} ({self.place()})"

    def unread_text(self) -> str:
        """판단하지 못한 항목을 ``<g:a> <쓰인 버전> (<찾은 곳>; <이유>)`` 꼴로 반환한다. 쓰인 버전이 없으면 뺀다."""
        shown = self.written if self.written is not None else self.version
        head = self.artifact + (f" {shown}" if shown else "")
        return f"{head} ({self.place()}" + (f"; {self.why}" if self.why else "") + ")"


@dataclass
class FloorResult:
    """판단 결과를 담는 클래스. below, ok, unknown, not-found 가운데 하나와 그 근거다."""
    result: str
    floor: str
    lowest: str | None
    checked: str
    items: list[FloorItem] = field(default_factory=list)
    below_items: list[FloorItem] = field(default_factory=list)
    deciding: list[FloorItem] = field(default_factory=list)
    capture: bool = False                      # 접수에서 Maven의 effective pom으로 판단했으면 True

    @property
    def lowest_item(self) -> FloorItem | None:
        """판단에 쓴 항목 가운데 가장 낮은 버전의 항목을 반환한다. 읽을 수 있는 버전이 없으면 None이다."""
        return _lowest(self.deciding)

    def journal(self) -> dict[str, Any]:
        """저널 ``framework_floor`` 줄의 내용을 반환한다. 항목은 20개까지 담는다."""
        out = {"event": "framework_floor", "result": self.result, "floor": self.floor, "lowest": self.lowest,
               "checked": self.checked, "items": [i.journal() for i in self.items[:JOURNAL_ITEMS]]}
        if self.capture:
            out["capture"] = True
        return out


def _lowest(items: list[FloorItem]) -> FloorItem | None:
    """버전이 가장 낮은 항목을 반환한다. 거부 사유와 로그에 프로젝트의 프레임워크 버전으로 보여 준다.
    자릿수가 다른 버전은 뒤를 0으로 채워 비교한다. 읽을 수 있는 버전이 하나도 없으면 None이다."""
    known = [i for i in items if i.readable]
    if not known:
        return None
    width = max(len(_parts(i.version) or ()) for i in known)
    return min(known, key=lambda i: (_parts(i.version) or ()) + (0,) * (width - len(_parts(i.version) or ())))


def judge(items: Iterable[FloorItem], floor: str, checked: str) -> FloorResult:
    """항목 목록을 지원하는 가장 낮은 버전과 비교해 판단한다.
    - 항목이 없으면 not-found다
    - 판단에 쓰는 항목 가운데 기준보다 낮은 것이 하나라도 있으면 below다
    - 낮은 것은 없는데 버전을 읽지 못한 항목이 하나라도 있으면 unknown, 모두 읽었으면 ok다
    - 프로젝트 안의 jar(bundled)는 Maven이 아는 항목이 하나도 없을 때, 또는 같은 모듈에 Maven이 아는 항목이 없을 때만
      판단에 쓴다. 모듈을 모르는 jar는 Maven이 아는 항목이 있으면 쓰지 않는다

    `items` keeps every item for the journal; `deciding` is what the answer was taken from. A range or `LATEST`
    beside a stale jar of the same module stays `unknown`."""
    items = list(items)
    known_by_maven = [i for i in items if i.source != "bundled"]
    maven_modules = {i.module for i in known_by_maven if i.module}
    deciding = known_by_maven + [i for i in items if i.source == "bundled"
                                 and (not known_by_maven or (i.module and i.module not in maven_modules))]
    res = FloorResult(result="not-found", floor=floor, lowest=None, checked=checked, items=items, deciding=deciding)
    if not items:
        return res
    res.below_items = [i for i in deciding if i.readable and below(i.version, floor) is True]
    if res.below_items:
        res.result = "below"
        low = _lowest(res.below_items)
        res.lowest = low.version if low is not None else None
        return res
    if not deciding or any(not i.readable for i in deciding):
        res.result = "unknown"
        return res
    res.result = "ok"
    low = res.lowest_item
    res.lowest = low.version if low is not None else None
    return res


# ------------------------------------------------------------------ 근거 모으기
def _tree_keys(poms: Iterable[Any]) -> set[str]:
    """프로젝트 안에 있는 pom들의 ``groupId:artifactId``를 반환한다. 프로젝트 자신의 모듈은 판단에서 빼려고 쓴다."""
    return {f"{p.group_id}:{p.artifact_id}" for p in poms if getattr(p, "group_id", None) and getattr(p, "artifact_id", None)}


def _applies(e: Any, fw: Any) -> bool:
    """찾은 프레임워크 아티팩트를 버전 판단에 쓸지 정한다.
    다른 라이브러리가 끌어온 것(transitive)은 ``framework.transitive`` 설정이 ``apply``일 때만 쓴다."""
    return e.source != "transitive" or getattr(fw, "transitive", "apply") == "apply"


def _capture_version(capture: dict | None, module_key: str | None, artifact: str, where: str) -> str | None:
    """as-is effective pom 캡처에서 모듈이 실제로 쓰는 아티팩트 버전을 찾는다. 없으면 None을 반환한다."""
    if not isinstance(capture, dict):
        return None
    by_module = capture.get("by_module") or {}
    if by_module:
        own = by_module.get(module_key) if module_key else None
        direct = own.get("direct") if isinstance(own, dict) else None
    else:
        mods = capture.get("modules") or []
        single = mods[0] if mods else None
        # 모듈이 하나인 캡처는 그 모듈의 pom과 위치가 같을 때만 쓴다
        if not ((single and single == module_key) or (not mods and where == "pom.xml")):
            return None
        direct = capture.get("direct")
    if not isinstance(direct, dict):
        return None
    v = direct.get(artifact)
    return v.strip() if isinstance(v, str) and v.strip() else None


def analysis_items(use: Any, cfg: Any, poms: Iterable[Any], capture: dict | None,
                   build: Iterable[str] | None = None, facts: TextFacts | None = None) -> list[FloorItem]:
    """분석이 찾은 프레임워크 근거 가운데 판단할 항목을 반환한다.
    direct, parent, bundled는 늘 넣고 transitive는 ``framework.transitive: apply``일 때만 넣는다.
    direct 근거는 빌드에 드는 pom(``build``)의 선언만 넣는다. 빌드에 들지 않는 트리의 pom은 판단하지 않는다.
    direct 근거의 버전은 캡처에 Maven이 정한 값이 있으면 그 값을 쓰고, 없으면 pom을 읽은 값을 쓴다.

    `framework.scope` does not matter here. An artifact a pom of the tree builds is left out. `build` = the pom
    paths of `intake_poms` (None = every pom); a `where` that is no pom of the tree (a module key from the
    dependency tree) is kept. `facts` (`text_facts`): a declaration whose own scope is `test` is no item, and a
    version read from the pom text that a profile or `.mvn/maven.config` can change is unreadable (only when the
    capture has no version for it)."""
    fw = getattr(cfg, "framework", None)
    poms = list(poms or [])
    own = _tree_keys(poms)
    paths = {p.path for p in poms}
    in_build = set(build) if build is not None else paths
    key_of = {p.path: f"{p.group_id}:{p.artifact_id}" for p in poms
              if getattr(p, "group_id", None) and getattr(p, "artifact_id", None)}
    out: list[FloorItem] = []
    for e in list(getattr(use, "evidence", None) or []):
        if not _applies(e, fw) or e.artifact in own:
            continue
        if e.source == "direct" and e.where in paths and e.where not in in_build:
            continue
        if e.source == "direct" and facts is not None and (e.where, e.artifact) in facts.test_only:
            continue
        module = _module_of(e, paths, poms, in_build)
        if e.source == "direct":
            out.append(_declared(e.source, e.artifact, e.version, e.where, module, key_of.get(e.where), capture, facts))
        else:
            out.append(_unread(FloorItem(artifact=e.artifact, version=e.version, source=e.source, where=e.where,
                                         module=module)))
    return out


def _declared(source: str, artifact: str, text_version: str | None, where: str, module: str, module_key: str | None,
              capture: dict | None, facts: TextFacts | None) -> FloorItem:
    """pom의 선언 하나를 판단 항목으로 만든다. 캡처에 Maven이 정한 버전이 있으면 그 값을, 없으면 pom을 읽은 값을 쓴다.
    pom을 읽은 값은 profile이나 ``.mvn/maven.config``가 바꿀 수 있으면 읽지 못한 것으로 둔다."""
    version, why, maven, written = text_version, "", False, None
    resolved = _capture_version(capture, module_key, artifact, where)
    if resolved:
        version = resolved
        # Maven이 정한 버전이 선언에 쓰인 글과 다르면 그렇게 적는다
        if facts is not None and (where, artifact) in facts.own_text:
            text = facts.own_text[(where, artifact)]
            maven = text is None or text.strip() != resolved
    elif facts is not None:
        why = facts.doubts.get((where, artifact), "")
        written = facts.written.get((where, artifact))
    return _unread(FloorItem(artifact=artifact, version=version, source=source, where=where, why=why, module=module,
                             maven=maven, written=written))


# ------------------------------------------------------------------ 설정한 아티팩트로 답이 없을 때의 넓은 근거
def undecided(res: FloorResult) -> bool:
    """설정한 아티팩트만으로 답이 나오지 않았으면 True를 반환한다. 이때만 넓은 근거를 더 본다.
    이미 통과하거나 거절한 답은 넓은 근거로 바꾸지 않는다."""
    return res.result in ("unknown", "not-found")


def _other_group(fw: Any, group_id: str, artifact_id: str) -> bool:
    """설정한 패턴과 artifactId는 같고 groupId만 다르면 True를 반환한다.
    artifactId 부분이 ``*``뿐인 패턴은 모든 이름에 맞으므로 보지 않는다."""
    if not artifact_id or fw.matches(group_id, artifact_id):
        return False
    names = [p.split(":", 1)[1].strip() for p in fw.patterns() if ":" in p]
    return any(n.strip("*") and fnmatch.fnmatchcase(artifact_id, n) for n in names)


def other_group_items(ws: Any, cfg: Any, poms: Iterable[Any], capture: dict | None) -> list[FloorItem]:
    """설정한 프레임워크 아티팩트를 다른 groupId로 선언한 것을 판단 항목으로 반환한다.
    빌드에 드는 pom의 ``<dependencies>``만 본다. 트리가 만드는 아티팩트와 test 범위 선언은 뺀다.
    버전은 직접 선언(direct)과 같은 방법으로 읽는다.

    The company repository holds one artifactId under many group ids. Detection does not change: these exist only
    inside the floor check."""
    fw = getattr(cfg, "framework", None)
    if fw is None:
        return []
    poms = list(poms or [])
    own = _tree_keys(poms)
    rows: dict[tuple[str, str], str | None] = {}
    for p in intake_poms(ws, poms)[0]:
        for d in p.dependencies:
            if d.key not in own and _other_group(fw, d.group_id or "", d.artifact_id or ""):
                rows.setdefault((p.path, d.key), d.version)
    if not rows:
        return []
    return _wider_items(ws, cfg, poms, capture, rows, OTHER_GROUP)


def upgrade_family_items(ws: Any, cfg: Any, poms: Iterable[Any], capture: dict | None, rules: Any,
                         core_match: Callable[[str, str], bool]) -> list[FloorItem]:
    """업그레이드가 올릴 프레임워크 계열의 선언을 판단 항목으로 반환한다. 다른 항목이 하나도 없을 때만 부른다.
    업그레이드와 같은 함수로 찾고, 빌드에 드는 pom의 선언과 프로젝트 밖의 계열 부모 pom을 본다.
    관리 항목과 test 범위 선언은 뺀다. profile 안에만 있는 선언은 켜질지 알 수 없어 읽지 못한 것으로 둔다."""
    from sbmig.fwupgrade.modules import family_deps, find_framework, read_tree
    poms = list(poms or [])
    tree = read_tree(Path(ws.root), rules)
    fam = find_framework(tree, core_match, rules)
    if not fam.group_id or not fam.used:
        return []
    in_build = {p.path for p in intake_poms(ws, poms)[0]}
    versions = {(p.path, d.key): d.version for p in poms for d in p.dependencies}
    rows: dict[tuple[str, str], str | None] = {}
    parents: list[FloorItem] = []
    for rel in sorted(tree.poms):
        if rel not in in_build:
            continue
        for d in family_deps(tree, rel, fam):
            if not d.managed:
                key = (rel, f"{d.group_id}:{d.artifact_id}")
                rows.setdefault(key, versions.get(key) or d.resolved or d.version or None)
        tp = tree.poms[rel]
        if tp.parent_gav is not None and not tp.parent:
            g, a, v = (tree.resolve(rel, x) for x in tp.parent_gav)
            if fam.member(g, a):
                parents.append(_unread(FloorItem(artifact=f"{g}:{a}", version=v or tp.parent_gav[2] or None,
                                                 source=UPGRADE_PARENT, where=rel, module=rel)))
    return (_wider_items(ws, cfg, poms, capture, rows, UPGRADE_FAMILY) if rows else []) + parents


def _wider_items(ws: Any, cfg: Any, poms: list[Any], capture: dict | None,
                 rows: dict[tuple[str, str], str | None], source: str) -> list[FloorItem]:
    """넓게 찾은 선언(pom 경로와 g:a, pom에서 읽은 버전)을 판단 항목으로 만든다. test 범위 선언은 뺀다."""
    names = {key for _, key in rows}
    facts = text_facts(ws, cfg, lambda g, a: f"{g}:{a}" in names)
    key_of = {p.path: f"{p.group_id}:{p.artifact_id}" for p in poms if p.group_id and p.artifact_id}
    out: list[FloorItem] = []
    for (where, artifact), version in rows.items():
        if (where, artifact) in facts.test_only:
            continue
        item = _declared(source, artifact, version, where, where, key_of.get(where), capture, facts)
        if (where, artifact) not in facts.own_text and _capture_version(capture, key_of.get(where), artifact,
                                                                         where) is None:
            item.why = f"a <profile> declares or manages {artifact}"      # profile 밖에는 선언이 없다
        out.append(item)
    return out


NOT_PLAIN = "not a plain version"


def _unread(item: FloorItem) -> FloorItem:
    """버전을 읽을 수 없는 항목에 이유를 붙인다. 저널과 판단하지 않았다는 줄에 나온다."""
    if not item.why and _parts(item.version) is None:
        item.why = NOT_PLAIN
    return item


def _module_of(e: Any, paths: set[str], poms: list[Any], in_build: set[str]) -> str:
    """근거가 속한 모듈의 pom 경로를 반환한다. 모르면 빈 값이다.
    - direct, parent, transitive는 그 pom이다. transitive의 위치가 pom이 아니면 빈 값이다
    - bundled는 jar 위의 가장 가까운 빌드 pom이다. 그 pom이 집계 pom(packaging pom)이면 빈 값이다"""
    if e.source != "bundled":
        return e.where if e.where in paths else ""
    jar = (e.where or "").replace("\\", "/")
    above = [p for p in poms if p.path in in_build
             and (not posixpath.dirname(p.path) or jar.startswith(posixpath.dirname(p.path) + "/"))]
    if not above:
        return ""
    best = max(above, key=lambda p: len(posixpath.dirname(p.path))).path
    pom = next((p for p in poms if p.path == best), None)
    return "" if pom is None or (pom.packaging or "jar") == "pom" else best


def _module_path(p: Any, m: str) -> str:
    """``<module>`` 원문을 프로젝트 기준의 pom 경로로 바꾼다. 폴더를 썼으면 그 안의 ``pom.xml``이다."""
    base = posixpath.dirname(p.path.replace("\\", "/"))
    target = posixpath.normpath(posixpath.join(base or ".", m.strip().replace("\\", "/").rstrip("/")))
    if not target.endswith(".xml"):
        target = posixpath.join(target, "pom.xml")
    return posixpath.normpath(target)


def _reach(starts: list[Any], by_path: dict[str, Any]) -> list[Any]:
    """``starts``의 pom에서 ``<modules>``를 끝까지 따라가 만나는 pom을 모두 반환한다. ``starts``도 들어간다.
    실제로 빌드되는 pom만 버전 판단에 쓰려고 접수가 호출한다. 프로젝트에 없는 모듈은 건너뛴다."""
    out: list[Any] = []
    seen: set[str] = set()
    stack = list(starts)
    while stack:
        p = stack.pop()
        if p.path in seen:
            continue
        seen.add(p.path)
        out.append(p)
        for m in p.modules or []:
            child = by_path.get(_module_path(p, m))
            if child is not None:
                stack.append(child)
    return out


def intake_poms(ws: Any, poms: list[Any]) -> tuple[list[Any], str]:
    """접수에서 판단할 빌드의 pom과 그것을 고른 방법을 반환한다. 트리에 아무것도 쓰지 않는다.
    - 루트 pom.xml이 있으면 그 pom과 그 모듈로 닿는 pom이다(``root``)
    - 없으면 접수가 만들 루트 집계 pom이 묶을 pom이다(``aggregator``)
    - 둘 다 정하지 못하면 읽은 모든 pom이다(``all``)"""
    by_path = {p.path: p for p in poms}
    root = by_path.get("pom.xml")
    if root is not None:
        return _reach([root], by_path), "root"
    try:
        from sbmig.analyze.aggregator import plan_aggregator
        plan = plan_aggregator(ws)
    except Exception as e:  # noqa: BLE001 - 계획을 세우지 못하면 모든 pom을 본다
        log.debug("framework floor: aggregator plan unavailable: %s", type(e).__name__)
        plan = None
    if plan is not None and plan.modules:
        starts = [by_path[posixpath.join(d, "pom.xml") if d else "pom.xml"] for d in plan.modules
                  if (posixpath.join(d, "pom.xml") if d else "pom.xml") in by_path]
        if starts:
            return _reach(starts, by_path), "aggregator"
    return list(poms), "all"


def intake_items(ws: Any, cfg: Any) -> tuple[list[FloorItem], str]:
    """접수에서 올린 트리의 pom 선언만 읽어 판단할 항목과 pom을 고른 방법을 반환한다. Maven은 호출하지 않는다.
    빌드에 드는 pom의 ``<dependencies>`` 직접 선언만 본다. test 범위 선언은 빼고, profile이나 ``.mvn/maven.config``가
    바꿀 수 있는 버전은 읽지 못한 것으로 둔다.

    The direct reading is `sbmig.analyze.framework.detect_framework` on the judged poms (same matcher, same
    `where`); `parse_poms` already leaves the stray pom copies out (`find_stray_pom_copies`)."""
    from sbmig.analyze.framework import detect_framework
    from sbmig.analyze.pom_parser import parse_poms
    poms = parse_poms(ws)[0]
    judged, how = intake_poms(ws, poms)
    own = _tree_keys(poms)
    facts = text_facts(ws, cfg)
    use = detect_framework(ws, cfg, judged, [], effective={})
    out: list[FloorItem] = []
    for e in list(getattr(use, "evidence", None) or []):
        if e.source != "direct" or e.artifact in own or (e.where, e.artifact) in facts.test_only:
            continue
        out.append(_unread(FloorItem(artifact=e.artifact, version=e.version, source="direct", where=e.where,
                                     why=facts.doubts.get((e.where, e.artifact), ""),
                                     written=facts.written.get((e.where, e.artifact)))))
    return out, how


def capture_items(ws: Any, cfg: Any, capture: dict) -> list[FloorItem]:
    """접수에서 캡처한 effective pom으로 분석과 같은 판단 항목을 만든다. 트리의 jar도 본다. Maven은 호출하지 않는다.
    direct는 Maven이 정한 버전을 쓰고, 프로젝트 밖 부모에서 온 parent 근거도 들어간다. transitive는 없다.

    Stray pom copies are left out of the poms (`parse_poms`) and their folders out of the jar scan; a jar scan that
    fails gives no jar."""
    from sbmig.analyze.framework import detect_framework
    from sbmig.analyze.pom_parser import find_stray_pom_copies, parse_poms
    poms = parse_poms(ws)[0]
    try:
        from sbmig.analyze.bundled_jars import scan_bundled_jars
        strays = [st.dir for st in find_stray_pom_copies(ws) if st.dir]
        jars = [j for j in scan_bundled_jars(ws, cfg, poms)
                if not any(j.path.replace("\\", "/").startswith(d.rstrip("/") + "/") for d in strays)]
    except Exception as e:  # noqa: BLE001 - jar를 읽지 못하면 jar 없이 판단한다
        log.debug("framework floor at intake: jar scan failed: %s", type(e).__name__)
        jars = []
    use = detect_framework(ws, cfg, poms, jars, effective=capture)
    build = [p.path for p in intake_poms(ws, poms)[0]]
    return analysis_items(use, cfg, poms, capture, build, text_facts(ws, cfg))


# ------------------------------------------------------------------ pom 글로는 알 수 없는 버전
@dataclass
class TextFacts:
    """pom 글만으로는 버전을 믿을 수 없는 선언과 test 범위 선언을 담는 클래스. 키는 (pom 경로, g:a)다."""
    doubts: dict[tuple[str, str], str] = field(default_factory=dict)
    test_only: set[tuple[str, str]] = field(default_factory=set)
    own_text: dict[tuple[str, str], str | None] = field(default_factory=dict)   # 선언 자신의 <version> 글. 없으면 None
    written: dict[tuple[str, str], str | None] = field(default_factory=dict)    # 버전 글. 없으면 관리 항목의 글


_REF_RE = re.compile(r"\$\{([^}]{1,200})\}")


def _refs(text: str | None, props: dict[str, str], limit: int = 50) -> set[str]:
    """버전 글이 거치는 속성 이름을 모두 반환한다. 속성이 다른 속성을 쓰면 그것도 넣는다."""
    out: set[str] = set()
    todo = list(_REF_RE.findall(text or ""))
    while todo and len(out) < limit:
        name = todo.pop()
        if name in out:
            continue
        out.add(name)
        todo.extend(_REF_RE.findall(props.get(name, "") or ""))
    return out


def _profile_facts(ws: Any, path: str, props: dict[str, str]) -> tuple[set[str], set[str]]:
    """pom의 ``<profile>``들이 정하는 속성 이름과, 선언하거나 관리하는 artifactId를 반환한다. 활성 조건은 보지 않는다."""
    from sbmig.analyze import pom_parser as pp
    names: set[str] = set()
    arts: set[str] = set()
    try:
        root = pp.ET.fromstring(pp.xml_without_declaration(pp.read_pom_text(ws, path)).encode("utf-8"))
    except Exception as e:  # noqa: BLE001 - 읽지 못하면 profile이 없는 것으로 본다. 파서도 이 pom을 읽지 못한다
        log.debug("framework floor: profiles of %s not read: %s", path, type(e).__name__)
        return names, arts
    for prof in pp._children(pp._child(root, "profiles"), "profile"):
        for c in list(pp._child(prof, "properties") if pp._child(prof, "properties") is not None else []):
            if pp._local(c.tag):
                names.add(pp._local(c.tag))
        for dep in [*pp._children(pp._child(prof, "dependencies"), "dependency"),
                    *pp._children(pp._path(prof, "dependencyManagement", "dependencies"), "dependency")]:
            a = pp.interpolate(pp._text(dep, "artifactId"), props)
            if a:
                arts.add(a)
    return names, arts


def _config_props(ws: Any) -> set[str]:
    """sbmig의 빌드가 읽는 ``.mvn/maven.config``가 ``-D``로 정하는 속성 이름을 반환한다.
    빌드는 프로젝트 루트에서 시작하므로 그 폴더에서 찾는다. 모듈 폴더의 ``.mvn``은 읽지 않는다.

    The same single lookup `capture_effective_depmgmt` makes through `with_project_mvn(cfg, cmd, ws.root,
    top=ws.root)`; the words of a line are split as `project_maven_settings` does."""
    from sbmig.build.mvn import _prop_name, project_maven_settings, project_mvn_dir
    root = Path(ws.root)
    try:
        d = project_mvn_dir(root, root)
        cfgs = project_maven_settings(d) if d is not None else None
    except Exception:  # noqa: BLE001 - 읽지 못하면 없는 것으로 본다
        cfgs = None
    return {_prop_name(p) for p in cfgs.properties if _prop_name(p)} if cfgs is not None else set()


def text_facts(ws: Any, cfg: Any, wanted: Callable[[str, str], bool] | None = None) -> TextFacts:
    """트리의 pom을 읽어 프레임워크 아티팩트 선언 가운데 버전을 pom 글로 믿을 수 없는 것과 test 범위인 것을 모은다.
    - 버전 글이 거치는 속성을 그 pom이나 트리 안 조상 pom의 ``<profile>``이 정하면 믿을 수 없다(활성 조건과 관계없이)
    - 그 pom들의 ``<profile>``이 같은 아티팩트를 선언하거나 관리해도 믿을 수 없다
    - ``.mvn/maven.config``가 그 속성을 ``-D``로 정해도 믿을 수 없다
    - 그 pom의 같은 아티팩트 선언이 모두 test 범위면 판단 항목이 아니다
    ``wanted``를 주면 설정한 패턴 대신 그 함수가 고른 아티팩트의 선언을 본다.
    예외를 던지지 않는다. 읽지 못한 것은 없는 것으로 본다.

    A literal version with no such profile stays readable. The maven.config reader is `sbmig.build.mvn`'s (the
    one `with_project_mvn` uses)."""
    from sbmig.analyze import pom_parser as pp
    out = TextFacts()
    fw = getattr(cfg, "framework", None)
    if fw is None:
        return out
    try:
        raws, _ = pp._read_raw_poms(ws)
        strays = {st.path for st in pp.stray_pom_copies(raws)}
        raws = [r for r in raws if r.path not in strays]
        pp.build_pom_infos(raws)
    except Exception as e:  # noqa: BLE001 - 읽지 못하면 아무것도 의심하지 않는다. 파서가 읽은 값 그대로다
        log.debug("framework floor: pom texts not read: %s", type(e).__name__)
        return out
    profiles: dict[str, tuple[set[str], set[str]]] = {}
    mvn_props = _config_props(ws)
    for r in raws:
        props = r.effective_props or {}
        matching = []
        for d in r.deps:
            g, a = pp.interpolate(d.group_id, props) or "", pp.interpolate(d.artifact_id, props) or ""
            if (wanted or fw.matches)(g, a):
                matching.append((f"{g}:{a}", d))
        if not matching:
            continue
        chain = pp._chain(r)
        raw_props: dict[str, str] = {}
        for c in chain:
            raw_props.update(c.properties)
        prof_names: set[str] = set()
        prof_arts: set[str] = set()
        for c in chain:
            if c.path not in profiles:
                profiles[c.path] = _profile_facts(ws, c.path, c.effective_props or {})
            prof_names |= profiles[c.path][0]
            prof_arts |= profiles[c.path][1]
        by_key: dict[str, list[Any]] = {}
        for key, d in matching:
            by_key.setdefault(key, []).append(d)
        managed = None                                # 체인의 관리 항목. 가까운 pom이 먼저다
        for key, decls in by_key.items():
            for c in reversed(chain):
                managed = next((x for x in c.managed if f"{pp.interpolate(x.group_id, props)}:"
                                f"{pp.interpolate(x.artifact_id, props)}" == key), None)
                if managed is not None:
                    break

            def scope_of(x: Any, props: dict = props, managed: Any = managed) -> str:
                # 자기 범위가 없으면 관리 항목의 범위를 쓴다
                own = (pp.interpolate(x.scope, props) or "").strip()
                return own or ((pp.interpolate(managed.scope, props) or "").strip() if managed is not None else "")
            if all(scope_of(x) == "test" for x in decls):
                out.test_only.add((r.path, key))
                continue
            d = next(x for x in decls if scope_of(x) != "test")
            text = d.version
            out.own_text[(r.path, key)] = d.version
            if text is None and managed is not None:      # 버전은 체인의 관리 항목에서 온다
                text = managed.version
            out.written[(r.path, key)] = text
            names = _refs(text, raw_props)
            art = key.split(":", 1)[1]
            why = ""
            if names & prof_names:
                why = f"a <profile> sets ${{{min(names & prof_names)}}}"
            elif art in prof_arts:
                why = f"a <profile> declares or manages {key}"
            elif names & mvn_props:
                why = f".mvn/maven.config sets ${{{min(names & mvn_props)}}}"
            if why:
                out.doubts[(r.path, key)] = why
    return out


# ------------------------------------------------------------------ 문장
def name_en(name: str) -> str:
    """영어 문장에 쓸 프레임워크 이름을 반환한다. 이름이 없으면 ``in-house``다."""
    return (name or "").strip() or IN_HOUSE


def abort_reason(res: FloorResult, name: str) -> str:
    """거절할 때의 중단 사유를 영어 한 문장으로 만든다. 가장 낮은 버전과 그 위치, 지원하는 버전을 담는다.
    ``sbmig.report.i18n.PATTERNS``가 이 문장을 한국어로 바꾼다. 문장을 바꾸면 패턴도 함께 고친다."""
    n = name_en(name)
    low = res.lowest_item
    if low is not None and low.source == "bundled":
        # 프로젝트 안의 jar가 정한 거절은 jar를 바꾸거나 지우라고 말한다. pom에는 그 버전이 없다
        return (f"the project holds a jar of the {n} framework {res.lowest} that no pom declares ({low.where}); {n} "
                f"framework projects are supported from version {res.floor} — replace the jar with version "
                f"{res.floor} or later, or remove it when it is a leftover, and submit again ({SETTING})")
    if low is not None and low.source in _WIDER:
        # 설정한 이름 그대로가 아닌 선언이다. 무엇을 보고 거절했는지 아티팩트를 적는다
        return (f"the project uses {low.artifact} {res.lowest} ({low.place()}), an artifact of the {n} framework; {n} "
                f"framework projects are supported from version {res.floor} — raise the framework to {res.floor} or "
                f"later and submit again ({SETTING})")
    where = low.place() if low is not None else "?"
    return (f"the project uses the {n} framework {res.lowest} ({where}); {n} framework projects are supported from "
            f"version {res.floor} — raise the framework to {res.floor} or later and submit again ({SETTING})")


def refusal_followup(res: FloorResult, name: str) -> str:
    """거절할 때의 인수인계 첫 줄을 영어로 만든다. 기준보다 낮은 항목을 5개까지 적고 나머지는 수만 적는다.
    중단 사유를 되풀이하지 않고 찾은 곳만 적는다."""
    shown = ", ".join(i.text() for i in res.below_items[:LINE_ITEMS])
    more = len(res.below_items) - LINE_ITEMS
    tail = f" and {more} more" if more > 0 else ""
    return f"{FLOOR_PREFIX} {name_en(name)} framework below version {res.floor} found at: {shown}{tail}"


def unknown_followup(res: FloorResult, name: str) -> str:
    """버전을 읽지 못해 판단하지 않았다는 인수인계 줄을 영어로 만든다. 읽지 못한 항목을 5개까지 적는다.
    항목이 없으면(업그레이드할 실행에서 분석이 찾지 못한 경우) 어디인지 적지 않는다."""
    unread = [i for i in res.deciding if not i.readable]
    at = ""
    if unread:
        more = len(unread) - LINE_ITEMS
        at = " at: " + ", ".join(i.unread_text() for i in unread[:LINE_ITEMS]) + (f" and {more} more" if more > 0 else "")
    return (f"{UNKNOWN_PREFIX} the {name_en(name)} framework version could not be read{at}, so whether it is supported "
            f"(version {res.floor} or later) was not judged")


def log_line(res: FloorResult, name: str) -> str:
    """판단 결과를 로그 한 줄로 만든다.
    프로젝트가 왜 거부되거나 통과했는지 로그만 보고 알 수 있게 결과, 가장 낮은 버전, 지원 하한, 근거 항목을 담는다."""
    items = ", ".join(i.text() for i in res.items[:LINE_ITEMS]) or "none"
    return (f"framework floor ({res.checked}): {res.result} — {name_en(name)} framework, lowest "
            f"{res.lowest or 'unknown'}, supported from {res.floor} (items: {items})")
