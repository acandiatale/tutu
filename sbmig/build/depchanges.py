"""수정 시도나 구조 검토 커밋이 pom에서 실제로 바꾼 의존성 좌표를 찾는 모듈.
LLM이 금지된 메이저 업그레이드를 했는지 운영자가 확인할 수 있게 알린다.

``changes_in_commit`` runs after every fix-loop try and after the structure review commit. ``major`` and
``replaced`` changes become ``major_upgrades`` and operator check lines, shown first in the handover and as
``SBMIG-RESULT … major=N``. Nothing is blocked, reverted or failed because of them.
docs/INTERFACES.md "v2.1d". The prompt carries the policy (no major upgrade on the LLM's own); this module is
the read-back guard that notices what really changed, e.g. SiteMesh 2 (`opensymphony:sitemesh:2.4.2`) replaced
by `org.sitemesh:sitemesh:3.2.1`.

`dependency_changes(before, after, path)` reads two versions of ONE pom and lists every coordinate change as
`DependencyChange` (dependencies, dependencyManagement, plugins, pluginManagement, `<parent>`): kind `major` when the
major number of the version changed, `replaced` when one library was removed and another added that stands in for it
(same artifactId, or one artifactId contains the other, or the old artifactId is the new groupId's last segment),
`minor` / `added` / `removed` otherwise. `${property}` versions are resolved from the same pom's `<properties>` where
possible. Pure text in, never raises (a pom that does not parse → []).

`changes_in_commit(ws, pre, sha)` does it for every `pom.xml` changed between two commits; `apply_table(changes,
libraries)` marks the changes a person's table entry allows; `still_applied(ws, change)` says whether the final tree
still carries it (a rolled-back try is not reported); `synthesized_guide(changes, lang)` is the operator guide sbmig
writes when the LLM gave no `<verify>`.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from sbmig.core.models import DependencyChange

log = logging.getLogger("sbmig.build.depchanges")

SECTIONS = ("dependencies", "dependencyManagement", "plugins", "pluginManagement", "parent")
# 메이저 버전은 최대 3자의 접두 문자 뒤에 나오는 첫 숫자다. ${…}는 major_of가 따로 None으로 처리한다
_MAJOR_RE = re.compile(r"^\D{0,3}?(\d+)")
_PROP_RE = re.compile(r"\$\{([^}]+)\}")
_WORD_SPLIT_RE = re.compile(r"[-._]")
GUIDE_LINE_MAX = 160


def major_of(version: Optional[str]) -> Optional[int]:
    """Maven 버전의 메이저 숫자를 반환한다. 버전을 올릴 때 메이저가 바뀌는지 비교하는 데 쓴다.
    ``${x}``, 빈 값, None, ``RELEASE``, ``LATEST``처럼 숫자로 비교할 수 없는 값이면 None이다.

    `2.4.2` is 2, `3.3.0-RC1` is 3, `v2.1` is 2."""
    if version is None:
        return None
    v = str(version).strip()
    if not v or "${" in v:
        return None
    m = _MAJOR_RE.match(v)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:  # pragma: no cover - 정규식이 숫자만 잡는다
        return None


# ---------------------------------------------------------------------------------------------------------------------
# pom 하나 읽기
# ---------------------------------------------------------------------------------------------------------------------
@dataclass
class _Coord:
    group_id: str
    artifact_id: str
    version: Optional[str]           # 속성을 풀 수 있으면 푼 값, 못 풀면 `${…}` 그대로, <version>이 없으면 None
    classifier: Optional[str] = None

    @property
    def key(self) -> str:
        return f"{self.group_id}:{self.artifact_id}"

    @property
    def ident(self) -> tuple[str, str, str]:
        return self.group_id, self.artifact_id, self.classifier or ""


def _resolver(ed: Any):
    """``${prop}``을 푸는 함수를 만들어 반환한다. 같은 pom의 ``<properties>``와 ``${project.version}`` 같은 값을 쓴다.
    풀지 못하는 값은 그대로 둔다. 속성 값만 바꿔서 버전을 올린 시도도 잡으려고 속성을 푼다.

    Nested references are followed up to five levels; `${project.version}` / `${pom.version}` is the pom's
    version or its parent's."""
    props = ed.properties()
    own = ed.effective_version() or ""
    builtins = {"project.version": own, "pom.version": own, "version": own,
                "project.groupId": ed.effective_group_id() or "", "project.artifactId": ed.artifact_id() or ""}
    parent = ed.get_parent()
    if parent is not None and parent.version:
        builtins["project.parent.version"] = parent.version

    def resolve(value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        v = value.strip()
        for _ in range(5):
            if "${" not in v:
                break
            nv = _PROP_RE.sub(lambda m: props.get(m.group(1), builtins.get(m.group(1)) or m.group(0)), v)
            if nv == v:
                break
            v = nv
        return v or None

    return resolve


def _coords(ed: Any) -> dict[str, list[_Coord]]:
    """pom 하나의 의존성 좌표를 구역별로 모은다. 버전은 속성을 푼 값이다."""
    resolve = _resolver(ed)
    out: dict[str, list[_Coord]] = {s: [] for s in SECTIONS}
    for section, managed in (("dependencies", False), ("dependencyManagement", True)):
        for el in ed.dependency_elements(managed):
            gav = ed.gav_of(el)
            if not gav.artifact_id:
                continue
            out[section].append(_Coord(gav.group_id, gav.artifact_id, resolve(gav.version), gav.classifier or None))
    for section, where in (("plugins", "build"), ("pluginManagement", "management")):
        for el in ed.plugin_elements(where):
            g, a = ed.plugin_key(el).split(":", 1)
            if not a:
                continue
            out[section].append(_Coord(g, a, resolve(ed.text_of(el, "version") or None)))
    parent = ed.get_parent()
    if parent is not None and parent.artifact_id:
        out["parent"].append(_Coord(parent.group_id, parent.artifact_id, resolve(parent.version)))
    return out


def _parse(text: str, path: str) -> Any:
    """텍스트를 PomEditor로 파싱한다. 비어 있거나 pom이 아니면 None이다.
    그래서 새로 생긴 pom과 지운 pom은 비교하지 않는다."""
    if not text or not text.strip():
        return None
    from sbmig.restructure.pom_editor import PomEditor
    try:
        return PomEditor(path or "pom.xml", text=text)
    except Exception as e:  # noqa: BLE001 - PomEditError, 인코딩 문제
        log.debug("depchanges: %s does not parse: %s", path, e)
        return None


# ---------------------------------------------------------------------------------------------------------------------
# 두 텍스트 비교
# ---------------------------------------------------------------------------------------------------------------------
def _version_kind(before: Optional[str], after: Optional[str]) -> str:
    mb, ma = major_of(before), major_of(after)
    return "major" if mb is not None and ma is not None and mb != ma else "minor"


def _words(artifact_id: str) -> list[str]:
    return [w for w in _WORD_SPLIT_RE.split(artifact_id.lower()) if w]


def _contains_word(longer: str, shorter: str) -> bool:
    """짧은 문자열이 긴 문자열의 접두어이거나 단어 단위로 들어 있는지 반환한다.
    4자 미만이면 정확히 같을 때만 참이다.

    Examples: `sitemesh` in `spring-boot-starter-sitemesh`; `spring-boot-starter-web` in
    `spring-boot-starter-webmvc`."""
    lo, sh = longer.lower(), shorter.lower()
    if len(sh) < 4 or lo == sh:
        return lo == sh
    if lo.startswith(sh):
        return True
    lw, sw = _words(lo), _words(sh)
    n = len(sw)
    return any(lw[i:i + n] == sw for i in range(len(lw) - n + 1)) if n else False


def _pair_rank(old: _Coord, new: _Coord) -> Optional[int]:
    """빠진 ``old``를 들어온 ``new``가 대신한다고 볼 수 있는 정도를 반환한다. 작을수록 가깝다.
    0은 같은 artifactId, 1은 한쪽 이름이 다른 쪽을 단어로 포함할 때, 2는 이전 artifactId가 새 groupId의 끝일 때다.
    관계가 없으면 None이다."""
    oa, na = old.artifact_id.lower(), new.artifact_id.lower()
    if oa == na:
        return 0
    a, b = (oa, na) if len(oa) >= len(na) else (na, oa)
    if _contains_word(a, b):
        return 1
    if oa == new.group_id.lower().rsplit(".", 1)[-1]:
        return 2
    return None


def _note_for(c: _Coord) -> str:
    return f"{c.key}:{c.classifier}" if c.classifier else ""


def _section_changes(section: str, before: list[_Coord], after: list[_Coord], path: str) -> list[DependencyChange]:
    """한 구역의 변경 전후 좌표를 비교한다.
    - 같은 (g, a, classifier)의 버전 변경은 major, minor로 나눈다. classifier만 바뀐 것도 버전 변경으로 본다
    - 남은 빠진 항목과 들어온 항목은 ``_pair_rank``로 짝지어 replaced로 묶는다. 짝이 없으면 removed, added다
    - parent는 하나뿐이라서 g:a가 바뀌면 replaced다"""
    out: list[DependencyChange] = []
    b_by: dict[tuple, _Coord] = {}
    for c in before:
        b_by.setdefault(c.ident, c)
    a_by: dict[tuple, _Coord] = {}
    for c in after:
        a_by.setdefault(c.ident, c)

    if section == "parent":                               # parent는 하나뿐이라서 g:a가 바뀌면 교체다
        ob, oa = next(iter(b_by.values()), None), next(iter(a_by.values()), None)
        if ob and oa:
            if ob.key != oa.key:
                out.append(DependencyChange(path=path, key=ob.key, before=ob.version, after=oa.version,
                                            kind="replaced", replaced_by=oa.key, section="parent"))
            elif ob.version != oa.version:
                out.append(DependencyChange(path=path, key=ob.key, before=ob.version, after=oa.version,
                                            kind=_version_kind(ob.version, oa.version), section="parent"))
        elif ob:
            out.append(DependencyChange(path=path, key=ob.key, before=ob.version, kind="removed", section="parent"))
        elif oa:
            out.append(DependencyChange(path=path, key=oa.key, after=oa.version, kind="added", section="parent"))
        return out

    removed: list[_Coord] = []
    for ident, ob in b_by.items():
        oa = a_by.get(ident)
        if oa is None:
            removed.append(ob)
        elif ob.version != oa.version:
            out.append(DependencyChange(path=path, key=ob.key, before=ob.version, after=oa.version,
                                        kind=_version_kind(ob.version, oa.version), section=section,
                                        note=_note_for(oa)))
    added = [oa for ident, oa in a_by.items() if ident not in b_by]

    # 같은 g:a에 classifier만 다르면(ehcache와 ehcache:jakarta) 버전, classifier 변경으로 본다
    for ob in list(removed):
        twin = next((oa for oa in added if oa.key == ob.key), None)
        if twin is None:
            continue
        removed.remove(ob)
        added.remove(twin)
        kind = _version_kind(ob.version, twin.version)
        out.append(DependencyChange(path=path, key=ob.key, before=ob.version, after=twin.version, kind=kind,
                                    section=section,
                                    note=f"classifier {ob.classifier or 'none'} → {twin.classifier or 'none'}"))

    # 서로 대신하는 빠진 항목과 들어온 항목을 replaced로 묶는다. 가장 가까운 짝부터, 한 번 짝지은 항목은 다시 쓰지 않는다
    pairs: list[tuple[int, int, int]] = []
    for i, ob in enumerate(removed):
        for j, oa in enumerate(added):
            r = _pair_rank(ob, oa)
            if r is not None:
                pairs.append((r, i, j))
    used_r: set[int] = set()
    used_a: set[int] = set()
    replaced: list[tuple[int, DependencyChange]] = []
    for r, i, j in sorted(pairs):
        if i in used_r or j in used_a:
            continue
        used_r.add(i)
        used_a.add(j)
        ob, oa = removed[i], added[j]
        note = " ".join(n for n in (_note_for(ob), _note_for(oa)) if n)
        replaced.append((i, DependencyChange(path=path, key=ob.key, before=ob.version, after=oa.version,
                                             kind="replaced", replaced_by=oa.key, section=section, note=note)))
    out += [c for _i, c in sorted(replaced, key=lambda t: t[0])]
    out += [DependencyChange(path=path, key=ob.key, before=ob.version, kind="removed", section=section,
                             note=_note_for(ob)) for i, ob in enumerate(removed) if i not in used_r]
    out += [DependencyChange(path=path, key=oa.key, after=oa.version, kind="added", section=section,
                             note=_note_for(oa)) for j, oa in enumerate(added) if j not in used_a]
    return out


def dependency_changes(before: str, after: str, path: str) -> list[DependencyChange]:
    """pom 하나의 변경 전후 텍스트를 비교해 좌표 변경 목록을 반환한다.
    예외를 던지지 않는다. 한쪽이 비었거나 파싱되지 않으면 빈 목록을 반환한다.
    ``path``는 프로젝트 기준 상대 경로이고 결과에 그대로 들어간다."""
    try:
        path = (path or "pom.xml").replace("\\", "/")
        eb, ea = _parse(before, path), _parse(after, path)
        if eb is None or ea is None:
            return []
        cb, ca = _coords(eb), _coords(ea)
        out: list[DependencyChange] = []
        for section in SECTIONS:
            out += _section_changes(section, cb[section], ca[section], path)
        return out
    except Exception as e:
        log.debug("dependency_changes(%s) failed: %s", path, e, exc_info=True)
        return []


def changes_in_commit(ws: Any, pre: str, sha: str) -> list[DependencyChange]:
    """두 커밋 사이에 바뀐 모든 ``pom.xml``의 좌표 변경을 반환한다.
    예외를 던지지 않는다. git 조회가 실패하면 빈 목록이다."""
    try:
        if not pre or not sha or pre == sha:
            return []
        if hasattr(ws, "changed_between"):
            files = list(ws.changed_between(pre, sha))
        else:
            cp = ws._git("diff", "--name-only", pre, sha, check=False)
            files = [f for f in (cp.stdout or "").splitlines() if f.strip()]
    except Exception as e:  # noqa: BLE001
        log.debug("changes_in_commit(%s..%s): %s", pre, sha, e)
        return []
    out: list[DependencyChange] = []
    for f in files:
        rel = str(f).replace("\\", "/").strip()
        if rel.rsplit("/", 1)[-1] != "pom.xml":
            continue
        try:
            before = _file_at(ws, pre, rel) or ""
            after = _file_at(ws, sha, rel) or ""
        except Exception as e:  # noqa: BLE001
            log.debug("changes_in_commit: %s at %s/%s: %s", rel, pre, sha, e)
            continue
        out += dependency_changes(before, after, rel)
    return out


def _file_at(ws: Any, sha: str, rel: str) -> Optional[str]:
    if hasattr(ws, "file_at"):
        return ws.file_at(sha, rel)
    cp = ws._git("show", f"{sha}:{rel}", check=False)                  # pragma: no cover - 이전 작업공간
    return cp.stdout if cp.returncode == 0 else None


# ---------------------------------------------------------------------------------------------------------------------
# 사람이 관리하는 라이브러리 표
# ---------------------------------------------------------------------------------------------------------------------
def _entry_for(libraries: list[Any], key: Optional[str]) -> Optional[Any]:
    from sbmig.core.jakarta_libraries import match_library
    return match_library(libraries, key)


def _first_sentence(text: str) -> str:
    from sbmig.core.jakarta_libraries import first_sentence
    return first_sentence(text or "")


def apply_table(changes: Iterable[DependencyChange], libraries: Iterable[Any]) -> None:
    """라이브러리 표(``JakartaLibrary``)가 허락한 변경에 ``approved``와 ``note``를 표시한다. 예외를 던지지 않는다.
    항목에 ``allow_major``가 있거나, 같은 메이저 안에서 표의 ``version``이 ``after``와 같을 때만 승인한다.
    메이저를 건너는 표의 버전은 참고 정보다. note만 달고 운영자 확인 항목으로 남긴다.

    Approval rules:
    * `allow_major` on the entry of `key` or `replaced_by`: a person allowed the move to the entry's `version`
      (the change must land on that major line, or carry no version);
    * the entry's `version` == `after` for the library the entry describes (`key`'s own entry, or for a `replaced`
      change an entry whose coordinates cover both `key` and `replaced_by`, i.e. a relocation the table knows).
    Otherwise a `major` / `replaced` change whose OLD library has a same-major table release gets the note
    `the table offers a same-major jakarta release: <version>`."""
    try:
        libs = list(libraries or [])
        for ch in changes:
            try:
                _apply_one(ch, libs)
            except Exception as e:  # noqa: BLE001
                log.debug("apply_table(%s): %s", getattr(ch, "key", "?"), e)
    except Exception as e:  # noqa: BLE001
        log.debug("apply_table: %s", e)


def _apply_one(ch: DependencyChange, libs: list[Any]) -> None:
    """변경 하나에 라이브러리 표를 적용한다.
    새 라이브러리(``replaced_by``) 항목을 먼저 보고, 이전 라이브러리(``key``) 항목을 나중에 본다."""
    old_e = _entry_for(libs, ch.key)
    new_e = _entry_for(libs, ch.replaced_by) if ch.replaced_by else None
    target_key = ch.replaced_by or ch.key
    for e in [x for x in (new_e, old_e) if x is not None]:
        jk = getattr(e, "jakarta_key", None)
        if jk and jk != target_key:
            continue                    # 항목의 버전은 jakarta_key 좌표의 버전이다. 다른 좌표로 간 변경은 승인하지 않는다
        version = getattr(e, "version", None)
        keys = set(getattr(e, "all_keys", None) or [getattr(e, "key", "")])
        on_line = ch.after is None or ch.after == version or (
            major_of(ch.after) is not None and major_of(ch.after) == major_of(version))
        covers = target_key in keys and (ch.kind != "replaced" or ch.key in keys)
        # 표의 고정 버전은 같은 메이저 안에서만 승인이다. 메이저를 건너려면 사람이 지정한 allow_major가 있어야 한다
        # 기본 표의 메이저를 건너는 버전은 정보일 뿐 승인이 아니다(프롬프트 규칙 14)
        same_line = major_of(ch.before) is None or major_of(ch.after) is None or \
            major_of(ch.before) == major_of(ch.after)
        pinned = covers and version is not None and version == ch.after
        if (getattr(e, "allow_major", False) and on_line) or (pinned and same_line):
            ch.approved = True
            src = getattr(e, "source", "shipped")
            first = _first_sentence(getattr(e, "note", ""))
            ch.note = f"approved by the {src} table" + (f": {first}" if first else "")
            return
        if pinned and ch.needs_operator:
            ch.note = f"the {getattr(e, 'source', 'shipped')} table knows this jakarta release (no same-major jakarta build listed)"
            return
    if ch.needs_operator and old_e is not None and getattr(old_e, "jakarta_key", None) in (None, "", ch.key):
        v = getattr(old_e, "version", None)
        if v and major_of(v) is not None and major_of(v) == major_of(ch.before):
            ch.note = f"the table offers a same-major jakarta release: {v}"


# ---------------------------------------------------------------------------------------------------------------------
# 최종 pom 확인
# ---------------------------------------------------------------------------------------------------------------------
def _read(ws: Any, rel: str) -> Optional[str]:
    """최종 확인에 쓸 pom 내용을 워크스페이스에서 읽는다. ``ws.read``가 실패하면 파일을 직접 읽는다.
    파일이 지워졌거나 읽지 못하면 None을 반환한다. 그러면 그 변경은 남아 있지 않은 것으로 본다."""
    if hasattr(ws, "read"):
        try:
            return ws.read(rel)
        except Exception as e:  # noqa: BLE001 - 아래에서 파일을 직접 읽어 본다
            log.debug("still_applied: ws.read(%s): %s", rel, e)
    if hasattr(ws, "abs"):
        try:
            return Path(ws.abs(rel)).read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            return None
    return None


def still_applied(ws: Any, change: DependencyChange) -> bool:
    """최종 프로젝트의 pom에 그 변경이 아직 남아 있으면 True를 반환한다.
    보고할 때 되돌려진 시도를 빼는 데 쓴다. 읽지 못하면 False다. 예외를 던지지 않는다.

    "Still there" = `key` (or `replaced_by`) at the `after` version; a removal = the key is gone."""
    try:
        text = _read(ws, change.path)
        ed = _parse(text or "", change.path)
        if ed is None:
            return False
        coords = _coords(ed).get(change.section, [])

        def present(key: Optional[str], version: Optional[str], *, any_version: bool) -> bool:
            hits = [c for c in coords if c.key == key]
            if not hits:
                return False
            return any_version or any(c.version == version for c in hits)

        if change.kind == "removed":
            return not any(c.key == change.key for c in coords)
        if change.kind == "added":
            return present(change.key, change.after, any_version=True)
        if change.kind == "replaced":
            return present(change.replaced_by, change.after, any_version=change.after is None)
        return present(change.key, change.after, any_version=change.after is None)
    except Exception as e:  # noqa: BLE001
        log.debug("still_applied(%s): %s", getattr(change, "key", "?"), e)
        return False


# ---------------------------------------------------------------------------------------------------------------------
# sbmig가 직접 쓰는 운영자 확인 사항
# ---------------------------------------------------------------------------------------------------------------------
def _cap(line: str) -> str:
    return line if len(line) <= GUIDE_LINE_MAX else line[: GUIDE_LINE_MAX - 1].rstrip() + "…"


def _majors(ch: DependencyChange) -> str:
    mb, ma = major_of(ch.before), major_of(ch.after)
    return f"{mb}.x → {ma}.x" if mb is not None and ma is not None and mb != ma else ""


def synthesized_guide(changes: Iterable[DependencyChange], lang: str = "ko") -> str:
    """LLM이 ``<verify>``를 주지 않았을 때 sbmig가 대신 운영자 확인 사항을 만든다.
    메이저 업그레이드나 라이브러리 교체마다 한 블록을 만든다.
    ``lang``이 ko로 시작하면 한국어로, 아니면 영어로 쓴다. 확인할 것이 없으면 빈 문자열을 반환한다.

    A block: the coordinates and the major line crossed, then the generic checks (configuration files /
    registrations / renamed packages / runtime) and, when a person's table approved it, that note. Every line
    is capped at GUIDE_LINE_MAX (160) characters."""
    try:
        ko = (lang or "ko").lower().startswith("ko")
        blocks: list[str] = []
        seen: set[tuple] = set()
        for ch in changes or []:
            if not getattr(ch, "needs_operator", False):
                continue
            ident = (ch.path, ch.key, ch.replaced_by, ch.before, ch.after)
            if ident in seen:
                continue
            seen.add(ident)
            majors = _majors(ch)
            lib = ch.replaced_by or ch.key
            if ko:
                if ch.kind == "replaced":
                    head = (f"{ch.text} ({ch.path}): 라이브러리가 다른 라이브러리로 바뀌었습니다"
                            + (f" ({majors})" if majors else "") + " — 패키지·설정·등록 방식이 달라질 수 있습니다")
                else:
                    head = (f"{ch.text} ({ch.path}): 메이저 버전이 바뀌었습니다"
                            + (f" ({majors})" if majors else "") + " — API·설정이 달라질 수 있습니다")
                lines = [head,
                         f"- {lib} 의 설정 파일(XML / properties / yaml)이 새 버전 형식에 맞는지 확인하세요",
                         "- web.xml / Java 설정의 filter · servlet · listener 등록과 클래스 이름이 새 버전과 맞는지 확인하세요",
                         "- 프로젝트 코드의 바뀐 패키지·삭제된 클래스를 확인하세요 (MIGRATION-TODO 표시를 검색)",
                         f"- {lib} 를 쓰는 화면·배치를 실제로 실행해 확인하세요 (런타임 스모크 테스트)"]
                if ch.approved:
                    lines.append(f"- 사람이 라이브러리 표에서 승인한 변경입니다: {ch.note}" if ch.note
                                 else "- 사람이 라이브러리 표에서 승인한 변경입니다")
            else:
                if ch.kind == "replaced":
                    head = (f"{ch.text} ({ch.path}): replaced by another library"
                            + (f" ({majors})" if majors else "") + " — packages, configuration and registration may differ")
                else:
                    head = (f"{ch.text} ({ch.path}): the major version changed"
                            + (f" ({majors})" if majors else "") + " — API and configuration may differ")
                lines = [head,
                         f"- check that {lib}'s configuration files (XML / properties / yaml) match the new version",
                         "- check the filter / servlet / listener registrations (web.xml / Java config) and their class names",
                         "- check renamed packages and removed classes in the project's code (search for MIGRATION-TODO)",
                         f"- run the screens / jobs that use {lib} (runtime smoke test)"]
                if ch.approved:
                    lines.append(f"- a person approved this change in the library table: {ch.note}" if ch.note
                                 else "- a person approved this change in the library table")
            blocks.append("\n".join(_cap(x) for x in lines))
        return "\n\n".join(blocks)
    except Exception as e:  # noqa: BLE001
        log.debug("synthesized_guide: %s", e)
        return ""
