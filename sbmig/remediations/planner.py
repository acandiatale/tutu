"""취약점 조치에서 버전 변경 제안과 조치하지 못한 항목을 만드는 계획 모듈.
인벤토리를 받아 라운드마다 어떤 pom의 어떤 버전을 바꿀지 정한다.

Every proposal is applied (decision `auto`). The risk flags (major, parent, bom, managed_override) describe a
change for the report; they decide nothing. The inventory splits an item by module, so an item marked as
reached through an in-house artifact is in-house for every one of its modules (its owner publishes the fix).
Maven's management key is g:a:type:classifier: one override entry, and one proposal, per variant of the g:a
that resolves at the vulnerable version, per target pom. Every comparison of an IVAS-reported version with a
Maven / repository one goes through `matching.same_version` (case-insensitive, Maven's rule).

Order: inventory -> plan -> apply; entry points `plan_round`, `policy_hash`, `RepositoryVersionSource`.
Each proposal gets its diff and hash here. A new version comes only from `policy.pins` or from a version
an approved repository really lists; the IVAS patched version is a hint, never evidence. The lowest
version in the same major is chosen first; a higher major only with `allow_major`. A parent / BOM version
changes only when the server pins that parent / BOM. A transitive version, and a parent- / BOM-managed
one without a pin, gets an override entry in `<dependencyManagement>`; a module that does not inherit the
root pom gets it in its own pom. An in-house artifact, and anything reached through one, is never
proposed (`inhouse_artifact`). A dependency resolved with a classifier or a non-jar type gets an override
entry with the same type and classifier.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sbmig.build.repo_versions import is_prerelease, parse_version

from . import apply as _apply
from . import inventory as _inv
from .inhouse import inhouse_keys
from .inventory import split_patched_versions as split_hints
from .matching import ga_key as ga_key_of
from .matching import same_ga, same_version
from .models import (
    D_AUTO,
    E_INSERT,
    K_BOM_VERSION,
    K_DIRECT_VERSION,
    K_MANAGED_OVERRIDE,
    K_OWN_MANAGEMENT_VERSION,
    K_PARENT_VERSION,
    K_PROPERTY_VERSION,
    MANUAL_ORIGINS,
    O_BOM_MANAGED,
    O_DIRECT_LITERAL,
    O_DIRECT_PROPERTY,
    O_OWN_MANAGEMENT,
    O_PARENT_MANAGED,
    O_TRANSITIVE,
    R_INHOUSE_ARTIFACT,
    R_INVENTORY_INCOMPLETE,
    R_MANUAL_REVIEW,
    R_NO_CANDIDATE_VERSION,
    R_POLICY_DENIED,
    R_STALE_LOCATION,
    R_UNKNOWN_PROVENANCE,
    RISK_BOM,
    RISK_MAJOR,
    RISK_MANAGED_OVERRIDE,
    RISK_NO_HINT,
    RISK_PARENT,
    RISK_PARTIAL,
    Inventory,
    InventoryItem,
    ModuleSource,
    PomLocation,
    Proposal,
    Residual,
    RoundPlan,
    TextEdit,
    canonical_json,
    sha256_text,
)

log = logging.getLogger("sbmig.remediations.planner")

EVIDENCE_PINS = "policy:pins"
# 힌트 없이 고른 버전이 수정본 빌드를 깨뜨려 되돌렸다는 표시. 그래프가 rejected 키의 첫 값으로 넘긴다
TAKEN_BACK = "no_hint_taken_back"
TAKEN_BACK_DETAIL = ("no patched version known (IVAS gave none); the newest release {t} broke the candidate build "
                     "and was put back")
# 같은 라운드에서 힌트 없이 고른 버전 여럿을 함께 되돌렸을 때의 문장. 어느 것이 빌드를 깨뜨렸는지는 나누어 보지 않는다
TAKEN_BACK_GROUP = ("no patched version known (IVAS gave none); the newest release {t} was put back together with {o} "
                    "after the candidate build failed")
# 목록에 없는 버전을 저장소에 직접 확인하는 수. 라이브러리마다 이만큼만 확인한다
PROBE_LIMIT = 3
# 계획 하나에서 하는 직접 확인의 총수. 라이브러리가 많아도 계획이 오래 걸리지 않게 한다
PROBE_PLAN_LIMIT = 30
# override 제안의 note에 항상 넣는 문장이다.
# 넣은 항목은 이후 부모, BOM, 직접 의존성을 올려도 바뀌지 않는다는 경고다
OVERRIDE_WARNING = ("later upgrades of the parent / BOM / direct dependency will NOT move this version any more — "
                    "the owners must remove the override when the parent / BOM / direct dependency catches up")
# classifier / 형식이 있는 override 항목의 note다. 일반 jar 항목에는 붙이지 않는다
VARIANT_NOTE = ("the entry names {what} like the resolved dependency: an entry without it would not govern that "
                "dependency")
_LIST_CAP = 20                       # 설명이 너무 길어지지 않도록 나열하는 버전 수를 제한한다


# ---------------------------------------------------------------------------------------------------- 정책 해시
def _rem(cfg: Any) -> Any:
    return cfg.remediation


def _policy_dict(policy: Any) -> dict[str, Any]:
    if hasattr(policy, "model_dump"):
        return policy.model_dump()
    return dict(vars(policy))


def policy_hash(cfg: Any) -> str:
    """제안 내용을 바꾸는 서버 설정의 해시를 계산한다.
    ``remediation.policy``, ``failed_candidate``, ``ignore_actions``, 사내 아티팩트 키, 프레임워크 패턴이 들어간다.
    해시가 바뀌면 재개한 실행은 그 라운드의 계획을 다시 만든다.

    A stored hash that differs makes `graph._plan` plan the current round again. Optional fields are added
    only when they differ from the default (`inhouse_framework` when patterns exist, `module_overrides` only
    when false), so configurations without them keep their hash. Group names are never hashed, only the
    resolved keys."""
    from .ivas import ignore_set
    rem = _rem(cfg)
    keys = inhouse_keys(cfg)
    data: dict[str, Any] = {
        "policy": _policy_dict(rem.policy),
        "failed_candidate": str(rem.failed_candidate),
        "ignore_actions": sorted(ignore_set(getattr(rem, "ignore_actions", None))),
        "inhouse": sorted(keys),
    }
    # 패턴이 없으면 넣지 않는다. 그래야 기존 설정의 해시가 그대로다
    patterns = sorted(getattr(keys, "patterns", ()) or ())
    if patterns:
        data["inhouse_framework"] = patterns
    # 모듈 pom 제안을 끈 경우에만 넣는다. 그래야 기본 설정의 해시가 바뀌지 않는다
    if not bool(getattr(rem, "module_overrides", True)):
        data["module_overrides"] = False
    return sha256_text(canonical_json(data))


# ---------------------------------------------------------------------------------------------------- 버전 출처
class RepositoryVersionSource:
    """저장소에서 버전 목록과 버전의 근거를 조회하는 클래스.
    근거는 버전 목록을 준 저장소의 호스트다. 승인된 호스트일 때만 인정한다.
    로컬 저장소에만 있는 버전은 근거가 되지 않는다.

    `interfaces.VersionSource` over `RepositoryLookup`. Approved hosts: the `allowed_hosts` argument (a list
    or a callable) if given, else `ServerMaven(cfg).allowed_hosts()` (`remediation.allowed_repository_hosts` +
    the hosts of the server settings.xml). Tests inject a fake `lookup`."""

    def __init__(self, cfg: Any, *, project_root: Path | None = None, lookup: Any = None,
                 allowed_hosts: Any = None):
        self.cfg = cfg
        self.project_root = project_root
        self._lookup = lookup
        self._allowed_src = allowed_hosts
        self._allowed: set[str] | None = None
        self._confirmed: dict[tuple[str, str, str], str] = {}        # 직접 확인한 버전의 근거. 없으면 빈 문자열
        self._probe_count: dict[tuple[str, str], int] = {}
        self._plan_probes = 0                                         # 이 계획에서 한 직접 확인 수
        self._unchecked: dict[tuple[str, str], set[str]] = {}          # 한도 때문에 확인하지 않은 버전
        self._probe_unreadable: dict[tuple[str, str], list[str]] = {}

    @property
    def lookup(self) -> Any:
        """저장소 조회 객체를 처음 쓸 때 만들어 반환한다.
        ``RepositoryLookup``은 만드는 시점에 모듈 속성으로 찾는다. 테스트가 가짜 구현으로 바꿀 수 있게 하려는 것이다."""
        if self._lookup is None:
            from sbmig.build import repo_versions as rv
            self._lookup = rv.RepositoryLookup(self.cfg, project_root=self.project_root)
        return self._lookup

    def allowed_hosts(self) -> set[str]:
        """승인된 저장소 호스트(소문자)를 반환한다.
        정할 수 없으면 빈 집합이다. 그러면 어떤 저장소도 근거가 되지 않는다. 결과는 처음 한 번만 계산한다."""
        if self._allowed is None:
            src = self._allowed_src
            hosts: list[str] = []
            try:
                if callable(src):
                    hosts = list(src() or [])
                elif src is not None:
                    hosts = list(src)
                elif self.cfg is not None and getattr(self.cfg, "remediation", None) is not None:
                    from .maven import ServerMaven
                    hosts = list(ServerMaven(self.cfg).allowed_hosts())
            except Exception as e:  # noqa: BLE001 - unknown approved hosts = no evidence, never a crash
                log.warning("remediation allowed hosts unavailable: %s", type(e).__name__)
                hosts = []
            self._allowed = {str(h).strip().lower() for h in hosts if str(h).strip()}
        return self._allowed

    def _listing(self, group_id: str, artifact_id: str) -> Any:
        """라이브러리의 버전 목록을 저장소별로 조회한 결과를 반환한다. 버전마다 어느 저장소에 있는지 들어 있다.
        조회 객체가 이 기능을 지원하지 않거나 조회에 실패하면 None이다. 근거가 없는 것으로 다룬다."""
        fn = getattr(self.lookup, "listing", None)
        if not callable(fn):
            return None
        try:
            return fn(group_id, artifact_id)
        except Exception as e:  # noqa: BLE001 - 읽지 못한 저장소는 근거가 없는 것으로 본다
            log.warning("remediation listing(%s:%s): %s", group_id, artifact_id, type(e).__name__)
            return None

    def _host(self, url: str) -> str:
        """저장소 주소의 호스트 이름을 소문자로 반환한다. 읽을 수 없는 주소면 빈 문자열이고, 승인되지 않은 것으로 다룬다."""
        try:
            return (urlsplit(url).hostname or "").lower()
        except ValueError:
            return ""

    def approved(self, url: str) -> bool:
        """저장소 주소의 호스트가 승인된 호스트면 True를 반환한다.
        올릴 버전은 승인된 저장소에 있는 것 가운데서만 고른다. 그 밖의 저장소에만 있는 버전은 근거로 쓰지 않는다."""
        host = self._host(url)
        return bool(host) and host in self.allowed_hosts()

    def versions(self, group_id: str, artifact_id: str) -> list[str]:
        """승인된 저장소에 있는 버전 목록을 중복 없이 ``parse_version`` 오름차순으로 반환한다.
        승인되지 않은 호스트만 가진 버전과 로컬 저장소에만 있는 버전은 넣지 않는다. 조회에 실패하면 빈 목록이다.

        With a lookup that has `listing` (the real `RepositoryLookup`): the versions an APPROVED host lists, plus the
        versions `confirm` found on an approved host; a host that is not approved never decides a target. A lookup
        without `listing` (test fakes) keeps its `versions` (their `evidence` decides)."""
        got: list[str] = []
        listing = self._listing(group_id, artifact_id)
        if listing is not None:
            got = [v for v, urls in listing.versions.items() if any(self.approved(u) for u in urls)]
        else:
            try:
                got = list(self.lookup.versions(group_id, artifact_id) or [])
            except Exception as e:  # noqa: BLE001 - an unreadable repository is "no evidence", never a crash
                log.warning("remediation versions(%s:%s): %s", group_id, artifact_id, type(e).__name__)
                got = []
        got += [v for (g, a, v), ev in self._confirmed.items() if (g, a) == (group_id, artifact_id) and ev]
        return sorted(dict.fromkeys(v for v in got if v), key=parse_version)

    def _host_evidence(self, url: str, group_id: str, artifact_id: str, version: str) -> str:
        """버전을 준 저장소가 승인된 호스트면 근거 문자열 "repository:<host>"를 반환한다.
        아니면 빈 문자열이다. 근거가 없는 버전은 올릴 버전으로 고르지 않는다."""
        host = self._host(url)
        if not host:
            return ""
        if host not in self.allowed_hosts():
            log.warning("remediation: %s:%s:%s served by an unapproved repository host %s — no evidence",
                        group_id, artifact_id, version, host)
            return ""
        return f"repository:{host}"

    def evidence(self, group_id: str, artifact_id: str, version: str) -> str:
        """``version``의 근거 "repository:<host>"를 반환한다.
        승인된 호스트가 그 버전을 목록에 줬거나 직접 확인에서 pom을 줬을 때만 반환한다. 아니면 빈 문자열이다.

        Listing first (the first approved repository of the set whose list holds the version), then a version
        `confirm` found. A lookup without `listing` reads the answering URL from `lookup._answered[(g, a)]`."""
        hit = self._confirmed.get((group_id, artifact_id, version))
        if hit:
            return hit
        listing = self._listing(group_id, artifact_id)
        if listing is not None:
            url = next((u for u in listing.versions.get(version, []) if self.approved(u)), "")
            return f"repository:{self._host(url)}" if url else ""
        if version not in self.versions(group_id, artifact_id):
            return ""
        answered = getattr(self.lookup, "_answered", {}) or {}
        url = answered.get((group_id, artifact_id))
        if not url:
            return ""          # 로컬 저장소나 출처를 모르는 목록은 근거로 인정하지 않는다
        return self._host_evidence(url, group_id, artifact_id, version)

    def begin_plan(self) -> None:
        """계획 하나를 시작할 때 호출한다. 직접 확인 수를 계획마다 다시 센다."""
        self._plan_probes = 0
        self._probe_count = {}
        self._unchecked = {}

    def unchecked(self, group_id: str, artifact_id: str) -> set[str]:
        """확인 횟수 한도 때문에 이 계획에서 직접 확인하지 않은 버전을 반환한다.
        이런 버전은 저장소에 없다고 쓰면 안 된다. 조치하지 못한 이유를 쓸 때 확인하지 못한 버전으로 알린다."""
        return set(self._unchecked.get((group_id, artifact_id), set()))

    def no_approved_host(self, group_id: str, artifact_id: str) -> list[str]:
        """저장소 목록에 저장소는 있는데 승인된 호스트가 하나도 없으면 조회한 저장소 주소 목록을 반환한다.
        승인된 저장소가 하나라도 있거나 목록을 알 수 없으면 빈 목록이다."""
        listing = self._listing(group_id, artifact_id)
        asked = [u for u, _o in (getattr(listing, "asked", []) or [])] if listing is not None else []
        if not asked or any(self.approved(u) for u in asked):
            return []
        return asked

    def confirm(self, group_id: str, artifact_id: str, version: str) -> str:
        """목록에 없는 버전 하나를 승인된 저장소마다 직접 확인한다(pom을 받아 본다). 찾으면 근거를, 아니면 빈 문자열을 반환한다.
        라이브러리마다 ``PROBE_LIMIT``개, 계획 하나에 ``PROBE_PLAN_LIMIT``개까지만 확인한다.
        조회 객체가 확인을 지원하지 않으면 빈 문자열이다.

        Only approved repositories are asked (`probe(…, accept=…)`); the found version then counts in `versions`
        and `evidence`. Probes that could not read an approved repository are remembered for `unreadable`. A
        repository whose probes time out is skipped for the rest of the run like one whose listing did
        (`RepositoryLookup.probe`)."""
        key = (group_id, artifact_id, version)
        if key in self._confirmed:
            return self._confirmed[key]
        fn = getattr(self.lookup, "probe", None)
        if not callable(fn):
            return ""
        done = self._probe_count.get((group_id, artifact_id), 0)
        if done >= PROBE_LIMIT or self._plan_probes >= PROBE_PLAN_LIMIT:
            # 한도 때문에 확인하지 않았다. 나중에 "저장소에 없다"고 쓰지 않도록 기억해 둔다
            self._unchecked.setdefault((group_id, artifact_id), set()).add(version)
            return ""
        self._probe_count[(group_id, artifact_id)] = done + 1
        self._plan_probes += 1
        try:
            try:
                url, unread = fn(group_id, artifact_id, version, accept=self.approved)
            except TypeError:
                url, unread = fn(group_id, artifact_id, version)
        except Exception as e:  # noqa: BLE001 - 확인하지 못하면 근거가 없다
            log.warning("remediation probe(%s:%s:%s): %s", group_id, artifact_id, version, type(e).__name__)
            url, unread = "", ["repository set"]
        for u in unread or []:
            if u != "repository set" and not self.approved(u):
                continue
            got = self._probe_unreadable.setdefault((group_id, artifact_id), [])
            if u not in got:
                got.append(u)
        ev = self._host_evidence(url, group_id, artifact_id, version) if url else ""
        self._confirmed[key] = ev
        return ev

    def unreadable(self, group_id: str, artifact_id: str) -> list[str]:
        """이 라이브러리를 조회할 때 읽지 못한 승인된 저장소의 주소(계정 정보 없음) 목록을 반환한다. 모두 읽었으면 빈 목록이다.
        승인되지 않은 저장소는 넣지 않는다. 조회 객체가 저장소 전체 목록을 주지 않으면 빈 목록이다."""
        listing = self._listing(group_id, artifact_id)
        out = [u for u in (getattr(listing, "unreadable", []) or []) if u == "repository set" or self.approved(u)] \
            if listing is not None else []
        for u in self._probe_unreadable.get((group_id, artifact_id), []):
            if u not in out:
                out.append(u)
        return out

    def answers_everywhere(self, group_id: str, artifact_id: str) -> bool:
        """저장소 전체에 물어볼 수 있는 조회 객체면 True를 반환한다. 그래야 "저장소에 없다"고 말할 수 있다."""
        return callable(getattr(self.lookup, "listing", None))


# ---------------------------------------------------------------------------------------------------- 도우미
def _major(v: str) -> int | None:
    key = parse_version(v)
    first = key[0] if key else None
    return first[1] if first and first[0] == 2 else None


# 첫 숫자가 이보다 크면 날짜로 번호를 매긴 빌드(20030203.000550)로 보고 메이저 번호로 쓰지 않는다
_DATE_MAJOR = 9999


def _dated(v: str) -> bool:
    """첫 숫자가 9999보다 큰 날짜형 버전인지 확인한다. 예: commons-io의 "20030203.000550".

    Such a version is never an upgrade of a normal version and never comparable with a normal hint."""
    m = _major(v)
    return m is not None and m > _DATE_MAJOR


def _newer(a: str, b: str) -> bool:
    return parse_version(a) > parse_version(b)


def _ga_parts(ga: str) -> tuple[str, str]:
    g, _, a = ga.partition(":")
    return g, a


def _denied(ga: str, deny: list[str]) -> bool:
    g, _a = _ga_parts(ga)
    return any(d == ga or d == f"{g}:*" for d in deny or [])


def _cap(vs: list[str]) -> str:
    if not vs:
        return "nothing"
    head = ", ".join(vs[:_LIST_CAP])
    return head + (f" (+{len(vs) - _LIST_CAP} more)" if len(vs) > _LIST_CAP else "")


def _read_line(project: Path, loc: PomLocation) -> str | None:
    """pom 위치가 가리키는 줄의 내용을 읽는다.
    apply와 같은 인코딩 규칙으로 읽는다. 줄이 없거나 읽지 못하면 None을 반환한다."""
    try:
        path = _apply._safe_path(project, loc.pom)
        doc = _apply._PomText(path.read_bytes(), loc.pom)
    except (_apply.EditError, OSError):
        return None
    lines = _apply._split_lines(doc.text)
    if not isinstance(loc.line, int) or loc.line < 1 or loc.line > len(lines):
        return None
    return lines[loc.line - 1]


def _stale(project: Path, loc: PomLocation) -> str:
    """pom 위치가 아직 유효한지 확인한다. 그 줄에 ``loc.text``가 정확히 한 번 있지 않으면 이유 한 줄을 반환한다.
    문제가 없으면 빈 문자열을 반환한다."""
    line = _read_line(project, loc)
    if line is None:
        return f"{loc.pom}:{loc.line} no longer exists or cannot be read"
    count = line.count(loc.text) if loc.text else 0
    if count != 1:
        return f"{loc.pom}:{loc.line} contains {loc.text!r} {count} time(s), expected exactly once (file changed?)"
    return ""


@dataclass
class _Change:
    """제안이 되기 전의 변경 하나를 담는 클래스. 같은 줄을 고치는 변경끼리 합친 뒤 Proposal로 만든다."""
    ga: str
    from_version: str
    to_version: str
    kind: str
    edit: TextEdit
    evidence: str
    finding_ids: list[str]
    risks: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    origin: str = ""
    # 이 값이 버전을 정하는 모듈. 비어 있으면 from 버전이던 모든 모듈이다
    modules: list[str] = field(default_factory=list)
    also_modules: list[str] = field(default_factory=list)     # 같은 버전이 다른 경로로 해석된 모듈
    # 이 변경이 조치하지 못한 항목이 될 때 보고서에 보여 줄 경로와 사내 아티팩트다. plan_round가 채운다
    via: list[str] = field(default_factory=list)
    inhouse: list[str] = field(default_factory=list)
    # override 항목의 관리 키에 붙는 "<type>/<classifier>"다. 일반 jar와 다른 변경은 빈 문자열이다
    variant: str = ""
    # 조치하지 못한 항목이 될 때 보고서에 넘길 모듈별 경로와 IVAS 쪽 버전 표기다. plan_round가 채운다
    sources: list[ModuleSource] = field(default_factory=list)
    reported_version: str = ""
    # 이 버전으로 해결되지 않는 취약점 ID. 모두 해결하는 버전이 없어 일부만 해결하는 버전을 고른 경우다
    uncovered: list[str] = field(default_factory=list)


def _scope(item: InventoryItem) -> tuple[list[str], list[str]]:
    """항목의 (버전을 정하는 모듈, also 모듈)을 반환한다.
    버전을 정하는 모듈은 modules에서 also_modules를 뺀 나머지다."""
    also = sorted(set(item.also_modules or []))
    return sorted(set(item.modules or []) - set(also)), also


def _variants_of(src: ModuleSource) -> list[str]:
    """모듈 하나의 형식 / classifier 목록을 반환한다. 일반 jar는 빈 문자열이다.
    인벤토리는 한 모듈에 변종이 여럿이면 ", "로 이어 붙인다. "jar/"는 일반 jar와 같다."""
    out = []
    for v in (src.variant or "").split(","):
        v = v.strip()
        out.append("" if v in ("", "jar/") else v)
    return out


def _variant_modules(item: InventoryItem, variant: str) -> list[str]:
    """이 형식 / classifier로 해석된 모듈 목록을 반환한다. 모듈별 출처가 없으면 항목의 모든 모듈이다."""
    hit = sorted({s.module for s in item.sources or [] if variant in _variants_of(s)})
    return hit or sorted(set(item.modules or []))


def _variant_sources(item: InventoryItem, variant: str | None) -> list[ModuleSource]:
    if variant is None:
        return list(item.sources or [])
    hit = [s for s in item.sources or [] if variant in _variants_of(s)]
    return hit or list(item.sources or [])


def _residual(item: InventoryItem, reason: str, detail: str, *, variant: str | None = None,
              modules: list[str] | None = None, facts: dict[str, str] | None = None) -> Residual:
    """버전을 올릴 수 없는 인벤토리 항목을 조치하지 못한 항목으로 만든다. 보고서가 이 항목으로 이유와 할 일을 안내한다.
    ``reason``은 사유 코드, ``detail``은 영어 설명, ``facts``는 보고서 문장에 넣을 값이다."""
    # 사내 아티팩트 g:a는 inhouse_artifact 항목에만 남긴다. 다른 사유의 항목은 프로젝트가 고칠 몫이다
    # modules를 주면 그 모듈(pom 하나가 다루는 모듈)만의 항목으로 만든다
    mods = sorted(set(item.modules or [])) if modules is None else sorted(set(modules))
    srcs = _variant_sources(item, variant)
    if modules is not None:
        srcs = [s for s in srcs if s.module in set(mods)] or srcs
    return Residual(ga=item.ga, version=item.version, origin=item.origin, reason=reason, detail=detail,
                    finding_ids=list(item.finding_ids), modules=mods,
                    via=list(item.via or []),
                    inhouse=sorted(set(item.inhouse or [])) if reason == R_INHOUSE_ARTIFACT else [],
                    sources=srcs, reported_version=item.reported_version or "", facts=dict(facts or {}))


def _change_residual(c: _Change, reason: str, detail: str, facts: dict[str, str] | None = None) -> Residual:
    """제안이 되지 못한 변경을 조치하지 못한 항목으로 바꾼다.
    올릴 버전은 골랐지만 pom의 내용이 인벤토리와 다르거나 버전 지정을 안전하게 추가할 수 없을 때 쓴다.
    이 실행의 앞 라운드에서 빌드를 깨뜨렸거나 효과가 없었던 변경도 다시 제안하지 않고 이렇게 남긴다."""
    return Residual(ga=c.ga, version=c.from_version, origin=c.origin, reason=reason, detail=detail,
                    finding_ids=list(c.finding_ids), modules=sorted(set(c.modules) | set(c.also_modules)),
                    via=list(c.via), inhouse=sorted(set(c.inhouse)) if reason == R_INHOUSE_ARTIFACT else [],
                    sources=list(c.sources), reported_version=c.reported_version, facts=dict(facts or {}))


def _inhouse_residual(item: InventoryItem) -> Residual | None:
    """항목이 사내 아티팩트 자체이거나 사내 아티팩트를 거쳐 들어왔으면 ``inhouse_artifact`` 항목을 반환한다.
    직접 선언이나 프로젝트의 dependencyManagement 항목은 g:a가 사내 아티팩트일 때만 사내 항목이 된다.
    사내 항목이 아니면 None을 반환한다.

    The inventory splits an item by module (an item never mixes in-house and project modules), so `inhouse`
    non-empty means every module of the item gets it through an in-house artifact. The origin guard is a
    defence: a direct / own-management item is the project's own declaration."""
    if not item.inhouse:
        return None
    if item.ga in item.inhouse:
        return _residual(item, R_INHOUSE_ARTIFACT, f"{item.ga} is an in-house artifact: its owner publishes the fixed version")
    if item.origin in (O_TRANSITIVE, O_PARENT_MANAGED, O_BOM_MANAGED):
        return _residual(item, R_INHOUSE_ARTIFACT, f"brought in by the in-house artifact(s) {', '.join(item.inhouse)}: "
                                                   "only their owner can change it")
    return None


_LINE_NUMS = re.compile(r"\d+")


def _line(v: str) -> tuple[int, int]:
    """버전의 major.minor를 숫자 쌍으로 반환한다. 숫자가 없는 자리는 0이다.
    예: "2.12.7.1"은 (2, 12), "3"은 (3, 0)."""
    head = re.match(r"\d+(?:\.\d+)*", (v or "").strip())
    nums = [int(x) for x in _LINE_NUMS.findall(head.group(0))] if head else []
    nums += [0, 0]
    return nums[0], nums[1]


def _fixes(v: str, alternatives: list[str]) -> bool:
    """``v``가 발견 항목 하나의 패치 버전 묶음을 만족하는지 확인한다.
    가장 높은 대안 이상이거나, 다른 대안과 major.minor가 같으면서 그 대안 이상이면 만족한다."""
    top = max(alternatives, key=parse_version)
    pv = parse_version(v)
    for h in alternatives:
        if pv >= parse_version(h) and (h == top or _line(v) == _line(h)):
            return True
    return False


@dataclass
class _Choice:
    """새 버전을 고른 결과를 담는 클래스. ``target``이 비어 있으면 고르지 못한 것이고 ``reason``과 ``notes``가 이유다.
    ``facts``는 보고서가 담당자에게 쓸 문장의 재료다(필요한 버전, 저장소의 최고 버전, 읽지 못한 저장소)."""
    target: str = ""
    evidence: str = ""
    reason: str = ""
    notes: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    uncovered: list[str] = field(default_factory=list)      # 이 버전으로 해결되지 않는 취약점 ID
    facts: dict[str, str] = field(default_factory=dict)


def _no(reason: str, note: str, **facts: str) -> _Choice:
    """올릴 버전을 고르지 못했다는 결과를 만든다. 사유와 설명은 조치하지 못한 항목에 그대로 들어간다.
    ``facts``는 보고서 문장에 넣을 값이고, 빈 값은 뺀다."""
    return _Choice(reason=reason, notes=[note], facts={k: v for k, v in facts.items() if v})


def _need(groups: list[list[str]]) -> str:
    """모든 힌트를 만족하려면 적어도 필요한 버전을 반환한다. 힌트마다 가장 낮은 대안을 구해 그중 가장 높은 것이다."""
    lows = [min(alts, key=parse_version) for alts in groups if alts]
    return max(lows, key=parse_version) if lows else ""


def _risks(ch: _Choice, target: str, current: str) -> list[str]:
    """고른 버전의 주의 표시 목록을 만든다. 메이저가 바뀌면 ``major``를 더한다."""
    out = [r for r in ch.risks if r != RISK_MAJOR]
    return out + ([RISK_MAJOR] if _major(target) != _major(current) else [])


def _no_hint_mode(policy: Any) -> str:
    """패치 버전을 모르는 라이브러리를 어떻게 올릴지 정책 값을 읽는다.
    ``same_major``는 지금 메이저 안에서 가장 새 릴리스를 고른다. ``latest``는 메이저 변경이 허용됐을 때 전체에서 고른다.
    ``off``는 버전을 고르지 않고 조치하지 못한 항목으로 남긴다. 모르는 값이면 ``same_major``로 본다."""
    mode = str(getattr(policy, "no_hint_target", "same_major") or "same_major")
    return mode if mode in ("same_major", "latest", "off") else "same_major"


def _usable(v: str, current: str, cur_dated: bool, deny_versions: set[str], policy: Any) -> str:
    """저장소에 있는 버전 하나를 올릴 버전의 후보로 쓸 수 있는지 본다. 쓸 수 있으면 빈 문자열을 반환한다.
    쓸 수 없으면 제외 사유를 반환한다. 지금 버전 이하("older"), 날짜형 번호, 정책에서 금지한 버전, 사전 릴리스다."""
    if not _newer(v, current):
        return "older"
    if _dated(v) and not cur_dated:
        return "date-stamped"
    if v in deny_versions:
        return "deny_versions"
    if is_prerelease(v) and not policy.allow_prerelease:
        return "prerelease"
    return ""


def _uncovered_ids(item: InventoryItem, groups: list[list[str]], target: str) -> list[str]:
    """``target``으로 올려도 해결되지 않는 취약점의 ID를 반환한다. 취약점마다 알려 준 패치 버전과 비교한다.
    모든 취약점을 해결하는 버전이 없어 일부만 해결하는 버전을 골랐을 때, 남는 취약점을 알리는 데 쓴다.
    빈 목록이 모두 해결된다는 뜻은 아니다. 패치 버전을 알려 주지 않은 취약점은 비교할 수 없어 넣지 않는다."""
    out = []
    for fid, hint in sorted((item.finding_hints or {}).items()):
        alts = split_hints(hint)
        if alts and alts in groups and not _fixes(target, alts):
            out.append(fid)
    return out


def _probe_hints(source: Any, g: str, a: str, current: str, groups: list[list[str]], listed: list[str]) -> list[str]:
    """IVAS가 알려 준 버전 중 목록에 없는 것을 저장소에 직접 확인한다. 찾은 버전을 더한 목록을 반환한다.
    높은 버전부터 확인한다. 몇 개까지 확인할지는 ``source``가 정한다."""
    confirm = getattr(source, "confirm", None)
    if not callable(confirm):
        return listed
    asked = sorted({h for alts in groups for h in alts if _newer(h, current)
                    and not any(same_version(h, v) for v in listed)}, key=parse_version, reverse=True)
    found = [h for h in asked if confirm(g, a, h)]
    return sorted(dict.fromkeys(listed + found), key=parse_version) if found else listed


def _hosts(source: Any, g: str, a: str) -> list[str]:
    """이 라이브러리를 조회할 때 읽지 못한 저장소의 주소 목록을 반환한다.
    목록이 비어 있지 않으면 버전이 없다고 단정하지 않고, 읽지 못한 저장소를 이유에 함께 쓴다.
    조회 객체가 이 정보를 주지 않으면 모두 읽은 것으로 보고 빈 목록을 반환한다."""
    fn = getattr(source, "unreadable", None)
    try:
        return list(fn(g, a) or []) if callable(fn) else []
    except Exception:  # noqa: BLE001 - 모르면 모두 읽은 것으로 본다
        return []


def _newest_release(listed: list[str]) -> str:
    """저장소 목록에서 가장 새 릴리스를 반환한다. 사전 릴리스는 빼고, 일반 버전이 있으면 날짜형 번호도 뺀다.
    목록이 비었거나 릴리스가 없으면 빈 문자열이다."""
    rel = [v for v in listed if not is_prerelease(v)]
    rel = [v for v in rel if not _dated(v)] or rel
    return max(rel, key=parse_version) if rel else ""


def _missing_words(source: Any, g: str, a: str, missing: list[str], newest: str = "") -> str:
    """IVAS가 알려 준 버전이 목록에 없을 때 쓰는 문장을 만든다.
    저장소를 하나라도 읽지 못했으면 "없다"가 아니라 "확인하지 못했다"고 쓴다.
    ``newest``를 주면 "없다" 뒤에 저장소의 가장 새 릴리스를 괄호로 붙인다."""
    if not missing:
        return ""
    unread = _hosts(source, g, a)
    skipped = [h for h in missing if h in _unchecked(source, g, a)]
    checked = [h for h in missing if h not in skipped]
    out = ""
    if checked:
        names = ", ".join(checked)
        if unread:
            out += f"; the hinted {names} could not be confirmed: {', '.join(unread)} could not be read"
        else:
            out += f"; the hinted {names} {'is' if len(checked) == 1 else 'are'} not in the repository"
            if newest:
                out += f" (the newest release there is {newest})"
    if skipped:
        # 확인 횟수를 넘어 직접 확인하지 않은 버전은 "없다"고 하지 않는다
        out += f"; the hinted {', '.join(skipped)} could not be confirmed: the check limit of this run was reached"
    return out


_NO_APPROVED = "no approved repository host in the repository set ({h}): the versions could not be checked"


def _no_approved(source: Any, g: str, a: str) -> list[str]:
    """저장소 목록에 저장소는 있는데 승인된 호스트가 하나도 없으면 조회한 저장소 주소 목록을 반환한다.
    이때는 버전이 없는 것이 아니라 승인 설정이 필요하다고 이유를 쓴다. 그 밖의 경우나 알 수 없으면 빈 목록이다."""
    fn = getattr(source, "no_approved_host", None)
    try:
        return list(fn(g, a) or []) if callable(fn) else []
    except Exception:  # noqa: BLE001 - 모르면 승인된 저장소가 있다고 본다
        return []


def _unchecked(source: Any, g: str, a: str) -> set[str]:
    """확인 횟수 한도 때문에 직접 확인하지 않은 버전 집합을 반환한다. 저장소에 없는 버전과 구분할 때 쓴다.
    조회 객체가 이 정보를 주지 않으면 모두 확인한 것으로 보고 빈 집합을 반환한다."""
    fn = getattr(source, "unchecked", None)
    try:
        return set(fn(g, a) or []) if callable(fn) else set()
    except Exception:  # noqa: BLE001 - 모르면 모두 확인한 것으로 본다
        return set()


_QUAL_TAIL = re.compile(r"(?:[.\-_][\d.\-_]*|(?<=^v)\d+)$")
_PRE_WORD = re.compile(r"(?:^|[.\-_])(?:alpha|beta|rc|cr|m|milestone|snapshot|preview|pre|ea|dev|a|b)[\d.\-_]*$")


def _qualifier(v: str) -> str:
    """버전의 숫자 부분 뒤에 붙은 한정어를 소문자로 반환한다. 한정어 끝의 빌드 번호는 뺀다. 없으면 빈 문자열이다.
    예: "33.0.0-jre"는 "jre", "1.4.2.redhat-00003"은 "redhat", "1.3.0"은 ""."""
    head = re.match(r"\d+(?:\.\d+)*", (v or "").strip())
    rest = (v or "").strip()[head.end():] if head else (v or "")
    # 숫자만 있는 꼬리(_362, -00003)는 빌드 번호다. 한정어로 보지 않는다
    q = _QUAL_TAIL.sub("", _QUAL_TAIL.sub("", rest.lower()).lstrip(".-_"))
    # 사전 릴리스 표시(rc1, beta2 등)는 한정어로 보지 않는다. 사전 릴리스를 쓸지는 allow_prerelease가 정한다
    return _QUAL_TAIL.sub("", _PRE_WORD.sub("", q)).strip(".-_")


def _first_with_evidence(source: Any, g: str, a: str, versions: list[str]) -> tuple[str, str]:
    """후보 버전을 주어진 순서대로 보며 승인된 저장소에 있다는 근거가 있는 첫 버전과 그 근거를 반환한다.
    순서는 호출한 쪽이 정한 우선순위다. 근거가 있는 버전이 없으면 빈 문자열 두 개를 반환한다."""
    for v in versions:
        ev = source.evidence(g, a, v)
        if ev:
            return v, ev
    return "", ""


def _unknown_hint_ids(item: InventoryItem) -> list[str]:
    """버전으로 읽을 수 있는 힌트가 없는 취약점 ID를 반환한다(힌트 없음, 범위, 문장).
    이런 취약점은 고른 버전이 해결하는지 알 수 없다. 그래서 제안에 따로 표시하고 재검사로 확인한다."""
    out = []
    for fid, hint in sorted((item.finding_hints or {}).items()):
        alts = split_hints(hint)
        if not alts or not all(_apply.is_version_text(h) for h in alts):
            out.append(fid)
    return out


def _no_hint_choice(item: InventoryItem, policy: Any, source: Any, current: str, mode: str,
                    deny_versions: set[str], bad: list[str]) -> _Choice:
    """IVAS가 패치 버전을 알려 주지 않은 라이브러리의 버전을 고른다.
    ``same_major``면 지금 메이저의 가장 새 릴리스, ``latest``면 ``allow_major``일 때 전체에서 가장 새 릴리스다.
    지금 버전과 한정어가 같은 버전만 본다(``-jre``는 ``-jre``, 한정어 없는 버전은 한정어 없는 버전).
    지금보다 새 버전이 없으면 조치하지 못한 항목의 사유를 반환한다."""
    g, a = _ga_parts(item.ga)
    cur_dated = _dated(current)
    listed = list(source.versions(g, a))
    qual = _qualifier(current)
    cands = [v for v in listed if not _usable(v, current, cur_dated, deny_versions, policy) and _qualifier(v) == qual]
    cur_major = _major(current)
    whole = mode == "latest" and policy.allow_major
    pool = cands if whole else [v for v in cands if _major(v) == cur_major]
    # 메이저 번호를 읽을 수 없는 버전(r09 등)은 버전 라인을 쓰지 않는다
    line = "" if whole or cur_major is None or cur_dated else f"{cur_major}.x"
    why_hint = ("the IVAS patched hint " + ", ".join(repr(h) for h in bad) + " is not a plain version"
                if bad else "no patched version known (IVAS gave none)")
    unread = _hosts(source, g, a)
    if not pool:
        nobody = [] if listed else _no_approved(source, g, a)
        if nobody:
            return _no(R_NO_CANDIDATE_VERSION, _NO_APPROVED.format(h=", ".join(nobody)), why="no_approved_host",
                       hosts=", ".join(nobody))
        newer = [v for v in listed if _newer(v, current)]
        if newer:
            # 새 릴리스는 있지만 고를 수 없었다. 가장 새 것과 그 까닭을 쓴다
            # 날짜형 번호는 숫자로 가장 커 보인다. 일반 버전이 있으면 그중 가장 새 것을 쓴다
            top = max([v for v in newer if not _dated(v)] or newer, key=parse_version)
            cause = _not_eligible(top, current, qual, cur_dated, deny_versions, policy, whole)
            return _no(R_NO_CANDIDATE_VERSION,
                       f"{why_hint} and no newer release of the repository is eligible: the newest, {top}, is {cause}",
                       why="no_hint_not_eligible", newest=top, cause=cause.split(" (", 1)[0].replace(" ", "_"),
                       flavour=_qualifier(top), current_flavour=qual, line=line)
        where = f" on the {line} line" if line else ""
        note = f"{why_hint} and the repository has nothing newer than {current}{where}"
        if unread:
            note += f" ({', '.join(unread)} could not be read)"
        return _no(R_NO_CANDIDATE_VERSION, note, why="no_hint_nothing_newer", line=line,
                   unreadable=", ".join(unread))
    target, evidence = _first_with_evidence(source, g, a, sorted(pool, key=parse_version, reverse=True))
    if not evidence:
        return _no(R_NO_CANDIDATE_VERSION, f"the repository gave no evidence for {max(pool, key=parse_version)}",
                   why="no_evidence")
    where = f"of the {line} line" if line else "overall"
    risks = [RISK_NO_HINT] + ([RISK_MAJOR] if _major(target) != cur_major else [])
    return _Choice(target=target, evidence=evidence, risks=risks,
                   notes=[f"{why_hint}: the newest release {target} {where} is proposed; the rescan shows whether "
                          "it fixes the finding"])


def _not_eligible(v: str, current: str, qual: str, cur_dated: bool, deny_versions: set[str], policy: Any,
                  whole: bool) -> str:
    """지금보다 새 릴리스 ``v``를 고르지 않은 까닭을 영어 한 구절로 반환한다.
    새 릴리스가 있는데도 올리지 못한 라이브러리의 이유에 들어가고, 보고서는 이 구절을 한국어로 바꾼다.
    ``whole``은 다른 메이저까지 후보로 보았다는 뜻이다. 그때는 메이저가 다른 것을 까닭으로 쓰지 않는다."""
    if v in deny_versions:
        return "denied by the policy"
    if _dated(v) and not cur_dated:
        return "date-stamped"
    if cur_dated:
        return "not comparable with the date-stamped current version"
    if _qualifier(v) != qual:
        return f"of another flavour ({_qualifier(v) or 'none'} instead of {qual or 'none'})"
    if is_prerelease(v) and not policy.allow_prerelease:
        return "a pre-release by its version text"
    if not whole and _major(v) != _major(current):
        return f"on another major ({_major(v)}.x)" if _major(v) is not None else "on another version line"
    return "not usable"


def _cover(v: str, item: InventoryItem, groups: list[list[str]]) -> int:
    """``v``가 해결하는 취약점 수를 센다. 취약점별 힌트를 모르면 만족하는 힌트 줄 수다."""
    per = [split_hints(h) for h in (item.finding_hints or {}).values()]
    per = [alts for alts in per if alts and all(_apply.is_version_text(h) for h in alts)]
    if per:
        return sum(1 for alts in per if _fixes(v, alts))
    return sum(1 for alts in groups if _fixes(v, alts))


def _choose_target(item: InventoryItem, policy: Any, source: Any, current: str) -> _Choice:
    """새 버전을 고른다. 고르지 못하면 ``target``이 빈 결과에 사유 코드와 설명이 담긴다.
    1. ``policy.pins``에 있으면 그 버전을 쓴다
    2. 없으면 승인된 저장소의 버전 중 모든 취약점의 IVAS 힌트를 만족하는 가장 낮은 버전을 고른다.
       같은 메이저를 먼저 찾고, ``allow_major``일 때만 힌트가 가리키는 더 높은 메이저를 찾는다
    3. 모두를 만족하는 버전이 없으면 가장 많은 취약점을 해결하는 버전 중 가장 낮은 것을 고르고, 해결하지 못하는 취약점을 기록한다
    4. 쓸 수 있는 힌트가 없으면 ``policy.no_hint_target``에 따라 가장 새 릴리스를 고른다
    예: 현재 2.12.3, 힌트 "2.12.7.1, 2.13.4.2"면 2.12.7.1 이상인 2.12.x를 먼저, 없으면 2.13.4.2 이상을 고른다.

    Hints: different findings AND together; the versions inside one finding's hint are per-line alternatives
    (OR): the highest alternative or above, or >= another alternative on that alternative's major.minor line
    (`_fixes`). Candidates are the versions an approved host serves (`source.versions`); the first of the order
    with evidence wins (a candidate without evidence is skipped, never a residual of its own). A hinted version
    the listing lacks is probed (`source.confirm`) before it is called missing; "not in the repository" is
    written only when every approved repository answered. A finding without a readable hint beside findings with
    plain ones is listed as not covered (`partial`). Residuals: a date-stamped current version against normal
    hints -> `no_candidate_version`; a current version that already meets every hint -> `manual_review` (ask
    IVAS). `no_hint_target: off` restores the residuals for a missing / non-plain hint."""
    g, a = _ga_parts(item.ga)
    deny_versions = set((policy.deny_versions or {}).get(item.ga, []) or [])
    pin = (policy.pins or {}).get(item.ga)
    groups = [alts for alts in (split_hints(h) for h in item.patched_versions or []) if alts]
    if pin:
        if not _newer(pin, current):
            return _no(R_NO_CANDIDATE_VERSION, f"policy pin {pin} is not newer than the current {current}", why="pin")
        if pin in deny_versions:
            return _no(R_NO_CANDIDATE_VERSION, f"policy pin {pin} is also listed in policy.deny_versions", why="pin")
        if _major(pin) != _major(current) and not policy.allow_major:
            # allow_major가 false면 서버 pin이어도 메이저 변경은 제안하지 않는다
            return _no(R_NO_CANDIDATE_VERSION, f"policy pin {pin} is a major change and policy.allow_major is false",
                       why="pin")
        notes = []
        unmet = [", ".join(alts) for alts in groups
                 if all(_apply.is_version_text(h) for h in alts) and not _fixes(pin, alts)]
        if unmet:
            notes.append(f"policy pin {pin} is below the IVAS patched hint {'; '.join(unmet)}")
        return _Choice(target=pin, evidence=EVIDENCE_PINS, notes=notes)
    mode = _no_hint_mode(policy)
    bad = [h for alts in groups for h in alts if not _apply.is_version_text(h)]
    plain = [alts for alts in groups if all(_apply.is_version_text(h) for h in alts)]
    if mode == "off" or not plain:
        if not groups:
            if mode == "off":
                return _no(R_NO_CANDIDATE_VERSION, "no patched version known (IVAS gave none) and no policy pin",
                           why="no_hint_off")
            return _no_hint_choice(item, policy, source, current, mode, deny_versions, [])
        if bad:
            if mode == "off":
                # 범위나 문장을 버전으로 읽으면 엉뚱한 버전을 고른다. 사람이 확인하도록 남긴다
                return _no(R_NO_CANDIDATE_VERSION,
                           "IVAS patched version hint(s) " + ", ".join(repr(h) for h in bad) + " are not plain "
                           "versions; not chosen automatically", why="hint_not_plain")
            return _no_hint_choice(item, policy, source, current, mode, deny_versions, bad)
    # 읽을 수 있는 힌트가 있는 취약점이 있으면 그 힌트로 고른다. 힌트를 읽을 수 없는 취약점은 해결했다고 보지 않는다
    unknown = _unknown_hint_ids(item) if mode != "off" else []
    groups = plain
    shown = "; ".join(", ".join(alts) for alts in groups)
    need = _need(groups)
    cur_dated = _dated(current)
    if cur_dated and not any(_dated(h) for alts in groups for h in alts):
        # 날짜형 버전은 숫자로는 어떤 힌트보다 높아 보인다. 비교하지 않고 사람이 정하도록 남긴다
        return _no(R_NO_CANDIDATE_VERSION,
                   f"the current version {current} is date-stamped and cannot be compared with the IVAS patched hint "
                   f"{shown}; not chosen automatically", why="dated", need=need)
    if all(_fixes(current, alts) for alts in groups):
        # 현재 버전이 이미 힌트를 만족하면 올릴 근거가 없다. 라운드마다 올리지 않도록 IVAS 확인 요청 항목으로 남긴다
        return _no(R_MANUAL_REVIEW,
                   f"IVAS still reports {current} although it meets the patched hint {shown}: ask the IVAS team to check "
                   "the finding", why="meets_hint", need=need)
    listed = _probe_hints(source, g, a, current, groups, list(source.versions(g, a)))
    excluded: list[str] = []
    cands: list[str] = []
    some: list[str] = []                                 # 힌트를 하나라도 만족하는 버전
    for v in listed:
        why = _usable(v, current, cur_dated, deny_versions, policy)
        if why == "older":
            continue                                     # 현재 이하 버전은 제외 목록에도 넣지 않는다
        if why:
            excluded.append(f"{v} ({why})")
        elif not all(_fixes(v, alts) for alts in groups):
            excluded.append(f"{v} (< patched hint {shown})")
            if any(_fixes(v, alts) for alts in groups):
                some.append(v)
        else:
            cands.append(v)
    cands.sort(key=parse_version)
    cur_major = _major(current)
    named = {_major(h) for alts in groups for h in alts}
    same = [v for v in cands if _major(v) == cur_major]
    higher_all = [v for v in cands if (_major(v) or 0) > (cur_major or 0)]
    higher = [v for v in higher_all if _major(v) in named] if policy.allow_major else []
    top = max(listed, key=parse_version) if listed else ""
    same_top = max((v for v in listed if _major(v) == cur_major), key=parse_version, default="")
    unread = ", ".join(_hosts(source, g, a))
    target, evidence = _first_with_evidence(source, g, a, same + higher)
    if target:
        if not unknown:
            return _Choice(target=target, evidence=evidence)
        return _Choice(target=target, evidence=evidence, risks=[RISK_PARTIAL], uncovered=list(unknown),
                       notes=[_unknown_note(item, unknown, target)])
    # 모든 취약점을 해결하는 버전이 없다. 가장 많은 취약점을 해결하는 버전 중 가장 낮은 것을 고른다.
    # 다른 메이저는 allow_major이고 힌트가 그 메이저를 가리킬 때만 본다. 한정어는 지금 버전과 같은 것만 본다
    qual = _qualifier(current)
    allowed = [v for v in some if _qualifier(v) == qual and (
        _major(v) == cur_major or (policy.allow_major and (_major(v) or 0) > (cur_major or 0) and _major(v) in named))]
    allowed.sort(key=lambda v: (-_cover(v, item, groups), parse_version(v)))
    target, evidence = _first_with_evidence(source, g, a, allowed)
    if target:
        left = [alts for alts in groups if not _fixes(target, alts)]
        ids = _uncovered_ids(item, groups, target)
        every = ", ".join(", ".join(x) for x in groups)
        notes = [f"no repository version meets every IVAS patched hint ({every}); {target} meets the most: not met "
                 f"{', '.join(', '.join(x) for x in left)}" + (f" ({', '.join(ids)})" if ids else "")
                 + "; the rescan decides what is left"]
        if unknown:
            notes.append(_unknown_note(item, unknown, target))
        risks = [RISK_PARTIAL] + ([RISK_MAJOR] if _major(target) != cur_major else [])
        return _Choice(target=target, evidence=evidence, notes=notes, risks=risks,
                       uncovered=sorted(dict.fromkeys(ids + unknown)))
    if higher_all and not policy.allow_major:
        return _no(R_NO_CANDIDATE_VERSION,
                   f"only major upgrades are available ({_cap(higher_all)}) and policy.allow_major is false",
                   why="only_major", need=need, repo_max=same_top, line=f"{cur_major}.x")
    if higher_all and not higher:
        return _no(R_NO_CANDIDATE_VERSION,
                   f"only other major versions are available ({_cap(higher_all)}) and no IVAS patched hint names that "
                   f"major (hint {shown})", why="major_not_hinted", need=need, repo_max=same_top, line=f"{cur_major}.x")
    if same or higher:
        return _no(R_NO_CANDIDATE_VERSION, f"the repository gave no evidence for {(same + higher)[0]}",
                   why="no_evidence")
    if not listed:
        nobody = _no_approved(source, g, a)
        if nobody:
            return _no(R_NO_CANDIDATE_VERSION, _NO_APPROVED.format(h=", ".join(nobody)), why="no_approved_host",
                       need=need, hosts=", ".join(nobody))
    facts = (f"repository listed {_cap(listed)}; excluded: {_cap(excluded)}; "
             f"needed > {current} and ≥ patched hint {shown}")
    missing = [h for alts in groups for h in alts if not any(same_version(h, v) for v in listed)]
    # 힌트 버전이 저장소에 없으면 저장소에 있는 가장 새 릴리스도 쓴다. 목록에서만 가져오고 추측하지 않는다
    newest = _newest_release(listed) if missing and not unread else ""
    facts += _missing_words(source, g, a, missing, newest)
    unchecked = [h for h in missing if h in _unchecked(source, g, a)]
    checked = [h for h in missing if h not in unchecked]
    return _no(R_NO_CANDIDATE_VERSION, facts, why="repo_short", need=need, repo_max=top, unreadable=unread,
               unchecked=", ".join(unchecked), newest=newest if checked else "")


def _unknown_note(item: InventoryItem, ids: list[str], target: str) -> str:
    """버전으로 읽을 수 있는 힌트가 없는 취약점을 알리는 영어 메모를 만들어 제안에 붙인다.
    ``target``이 그 취약점을 고치는지는 알 수 없고 재검사 결과로 알 수 있다는 내용이다."""
    hints = [(item.finding_hints or {}).get(i, "") for i in ids]
    shown = ", ".join(repr(h) for h in hints if h) or "none"
    return (f"finding(s) {', '.join(ids)} name no plain patched version ({shown}): {target} is not known to fix "
            "them; the rescan decides")


# 버전 property를 쓰는 곳으로 세는 요소. 이 요소의 <version>이 property를 쓰면 그 g:a도 같은 값으로 바뀐다
_VERSION_HOLDERS = ("dependency", "plugin", "extension")


def _property_users(pp: Any, loc: PomLocation) -> list[tuple[str, str, Any]]:
    """``loc``이 가리키는 property 정의를 버전으로 쓰는 (g:a, 버전 문자열, pom) 목록을 반환한다.
    dependency, plugin, extension의 ``<version>``만 센다. 같은 이름을 다시 정의한 pom의 사용처는 값이 다르니 뺀다.
    이 property로 값을 정하는 다른 property가 있으면 그 property를 쓰는 곳도 센다. 몇 단계든 따라가고 순환은 한 번만 본다.
    버전 문자열은 그런 property를 처음 property로 바꿔 쓴 값이다.

    Example: `<jcl.version>${spring.version}</jcl.version>` and `<version>${jcl.version}</version>` on spring-jcl
    give ("org.springframework:spring-jcl", "${spring.version}", pom), so the caller's substitution of the target
    for `${spring.version}` yields the version spring-jcl would ask for."""
    home = next((pf for pf in pp.poms.values() if pf.ok and pf.rel == loc.pom), None)
    defn = home.props.get(loc.property) if home is not None else None
    if defn is None:
        return []
    root_needle = "${" + loc.property + "}"
    out: list[tuple[str, str, Any]] = []
    # (property 이름, 정의 요소, 그 property 대신 넣을 글자). 처음 property는 자기 자신이다
    todo: list[tuple[str, Any, str]] = [(loc.property, defn, root_needle)]
    done: set[int] = set()
    while todo:
        name, el_def, expand = todo.pop(0)
        if id(el_def) in done:
            continue                                     # 순환하거나 이미 본 정의다
        done.add(id(el_def))
        needle = "${" + name + "}"
        for pf in pp.poms.values():
            if not pf.ok:
                continue
            hit = pp.lookup(pf, name)
            if hit is None or hit[1] is not el_def:
                continue
            for el in pf.root.iter():
                if not isinstance(el.tag, str) or needle not in (el.text or ""):
                    continue
                text = (el.text or "").strip().replace(needle, expand)
                holder = el.getparent()
                if holder is not None and _inv._local(holder) == "properties" and el is pf.props.get(_inv._local(el)):
                    # 이 property로 값을 정하는 다른 property다. 그 property를 쓰는 곳도 함께 바뀐다
                    todo.append((_inv._local(el), el, text))
                    continue
                if _inv._local(el) != "version" or holder is None:
                    continue
                kind = _inv._local(holder)
                if kind not in _VERSION_HOLDERS:
                    continue
                g = pp.interp(pf, _inv._text(_inv._kid(holder, "groupId")))
                if not g and kind == "plugin":
                    g = "org.apache.maven.plugins"            # 플러그인의 groupId 기본값이다
                a = pp.interp(pf, _inv._text(_inv._kid(holder, "artifactId")))
                out.append((f"{g}:{a}", text, pf))
    return out


def _property_others(poms: _Poms, loc: PomLocation, ga: str) -> list[str] | None:
    """``loc``의 버전 property를 함께 쓰는 다른 아티팩트의 g:a 목록을 반환한다.
    pom 모델을 읽지 못하면 확인할 수 없으므로 ["(unknown)"]을 반환한다. 그러면 바꾸지 않는다."""
    if not loc.property:
        return []
    try:
        users = _property_users(poms.pp, loc)
    except Exception as e:  # noqa: BLE001 - 확인하지 못하면 함께 쓴다고 본다
        log.warning("remediation: users of ${%s} not determined: %s", loc.property, type(e).__name__)
        return ["(unknown)"]
    return sorted({u for u, _t, _pf in users if not same_ga(u, ga)})


def _no_hint_shared(loc: PomLocation, others: list[str]) -> str:
    """패치 버전을 모르는 라이브러리가 다른 아티팩트와 버전 property를 함께 써서 바꾸지 않았다는 설명을 만든다.
    추측으로 고른 버전이 다른 아티팩트까지 바꾸지 않게 하려고 직접 확인 항목으로 남긴다."""
    return (f"no patched version known (IVAS gave none) and the version property ${{{loc.property}}} ({loc.pom}) also "
            f"sets the version of {', '.join(others)}: a version chosen without a patched version does not change a "
            "shared property")


def _shared_property_problem(poms: _Poms, loc: PomLocation, ga: str, target: str, policy: Any, source: Any) -> str:
    """버전 property를 함께 쓰는 다른 아티팩트에 ``target`` 버전이 있는지 확인한다.
    하나라도 없으면 이유 한 줄을 반환한다. 모두 있거나 쓰는 곳이 하나뿐이면 빈 문자열이다.

    "Exists" = a policy pin naming that version, or the same version source's listing with evidence. An
    unreadable pom model returns "" (the check is skipped, with a WARNING)."""
    if not loc.property:
        return ""
    try:
        users = _property_users(poms.pp, loc)
    except Exception as e:  # noqa: BLE001 - an unreadable model leaves the plan as it was before this check
        log.warning("remediation: users of ${%s} not determined: %s", loc.property, type(e).__name__)
        return ""
    others = sorted({u for u, _t, _pf in users if not same_ga(u, ga)})
    if not others:
        return ""
    needle = "${" + loc.property + "}"
    missing: list[str] = []
    seen: set[tuple[str, str]] = set()
    for uga, text, pf in users:
        if same_ga(uga, ga):
            continue
        wanted = poms.pp.interp(pf, text.replace(needle, target))
        if (uga, wanted) in seen:
            continue
        seen.add((uga, wanted))
        pin = (policy.pins or {}).get(uga)
        if pin and same_version(pin, wanted):
            continue
        g, a = _ga_parts(uga)
        hit = None if "${" in wanted else next((v for v in source.versions(g, a) if same_version(v, wanted)), None)
        if hit is None or not source.evidence(g, a, hit):
            missing.append(uga)
    if not missing:
        return ""
    return (f"version property ${{{loc.property}}} ({loc.pom}) also sets the version of {', '.join(others)}; {target} is "
            f"not in the repository for {', '.join(sorted(set(missing)))}: the property is not changed automatically")


def _change_for(project: Path, item: InventoryItem, policy: Any, source: Any, poms: _Poms, *,
                parents: frozenset[str] = frozenset(), module_overrides: bool = True) -> list[_Change | Residual]:
    """인벤토리 항목 하나를 변경과 조치하지 못한 항목의 목록으로 바꾼다.
    override는 대상 pom과 형식 / classifier마다 하나씩 만든다."""
    got = _change_for_one(project, item, policy, source, poms, parents=parents, module_overrides=module_overrides)
    return got if isinstance(got, list) else [got]


def _change_for_one(project: Path, item: InventoryItem, policy: Any, source: Any, poms: _Poms, *,
                    parents: frozenset[str] = frozenset(),
                    module_overrides: bool = True) -> _Change | Residual | list[_Change | Residual]:
    """인벤토리 항목 하나를 어떻게 고칠지 정한다. 올릴 버전과 고칠 위치를 찾으면 변경을 반환한다.
    프로젝트가 버전을 직접 정하면 그 줄을 고친다. 부모나 BOM이 정하면 서버가 고정한 부모나 BOM 버전으로 올린다.
    고정한 버전이 없거나 전이 의존성이면 버전 지정을 추가한다.
    자동으로 고칠 수 없으면 조치하지 못한 항목을 반환한다. 정책 금지, 사내 아티팩트, 올릴 버전이 없는 경우 등이다."""
    if item.origin in MANUAL_ORIGINS:
        return _residual(item, R_MANUAL_REVIEW, item.reason or f"{item.origin}: not changed automatically")
    if _denied(item.ga, policy.deny):
        return _residual(item, R_POLICY_DENIED, f"{item.ga} matches policy.deny")
    # 사내 아티팩트는 담당자만 고칠 수 있다. 프로젝트에 override를 넣으면 담당자의 수정과 어긋나서 제안하지 않는다
    inhouse = _inhouse_residual(item)
    if inhouse is not None:
        if (inhouse.reason == R_INHOUSE_ARTIFACT and item.ga not in item.inhouse
                and item.origin in (O_PARENT_MANAGED, O_BOM_MANAGED) and set(item.inhouse) <= parents):
            # 회사 부모가 관리하는 버전이라도 서버 정책이 그 부모를 pin했으면 부모 버전을 제안한다
            # pin이 없을 때만 사내 아티팩트 항목으로 남긴다
            got = _managed_change(project, item, policy)
            if got is not None:
                return got
        return inhouse
    if item.origin in (O_PARENT_MANAGED, O_BOM_MANAGED):
        got = _managed_change(project, item, policy)
        return got if got is not None else _override_change(project, item, policy, source, poms,
                                                            module_overrides=module_overrides)
    if item.origin == O_TRANSITIVE:
        return _override_change(project, item, policy, source, poms, module_overrides=module_overrides)
    if item.origin not in (O_DIRECT_LITERAL, O_DIRECT_PROPERTY, O_OWN_MANAGEMENT):
        return _residual(item, R_MANUAL_REVIEW, f"unknown origin {item.origin!r}")
    loc = item.location
    if loc is None:
        return _residual(item, R_MANUAL_REVIEW, "no version location in the project poms")
    if not _apply.is_version_text(loc.text):
        return _residual(item, R_MANUAL_REVIEW, f"{loc.pom}:{loc.line} version text {loc.text!r} is not a plain version")
    stale = _stale(project, loc)
    if stale:
        return _residual(item, R_STALE_LOCATION, stale)
    current = item.version or loc.text
    ch = _choose_target(item, policy, source, current)
    if not ch.target:
        return _residual(item, ch.reason, "; ".join(ch.notes), facts=ch.facts)
    target, evidence, notes = ch.target, ch.evidence, list(ch.notes)
    if item.origin == O_DIRECT_LITERAL:
        kind = K_DIRECT_VERSION
    elif item.origin == O_DIRECT_PROPERTY or loc.property:
        kind = K_PROPERTY_VERSION
    else:
        kind = K_OWN_MANAGEMENT_VERSION
    if kind == K_PROPERTY_VERSION:
        # 힌트 없이 고른 버전은 다른 아티팩트도 쓰는 property를 바꾸지 않는다
        if RISK_NO_HINT in ch.risks:
            others = _property_others(poms, loc, item.ga)
            if others:
                return _residual(item, R_MANUAL_REVIEW, _no_hint_shared(loc, others),
                                 facts={"why": "no_hint_shared", "property": loc.property, "others": ", ".join(others),
                                        "target": target})
        # property를 함께 쓰는 아티팩트 중 목표 버전이 없는 것이 있으면 바꾸지 않는다. 직접 확인 항목으로 남긴다
        shared = _shared_property_problem(poms, loc, item.ga, target, policy, source)
        if shared:
            return _residual(item, R_MANUAL_REVIEW, shared)
        prop = loc.property or "?"
        notes.append(f"property ${{{prop}}} may govern other artifacts")
    governed, also = _scope(item)
    if also:
        # 같은 g:a:version을 다른 경로로 가져오는 모듈에는 이 수정이 적용되지 않을 수 있다.
        # 검증에서 실패로 치지 않는다. 다음 라운드에서 다시 계획한다
        notes.append(f"also resolved in {', '.join(also)} through another origin; this edit may not govern them — "
                     f"whatever stays at {current} is planned in the next round")
    risks = _risks(ch, target, current)
    return _Change(ga=item.ga, from_version=current, to_version=target, kind=kind,
                   edit=TextEdit(pom=loc.pom, line=loc.line, old=loc.text, new=target), evidence=evidence,
                   finding_ids=list(item.finding_ids), risks=risks, notes=notes, origin=item.origin,
                   modules=governed, also_modules=also, uncovered=list(ch.uncovered))


def _managed_change(project: Path, item: InventoryItem, policy: Any) -> _Change | Residual | None:
    """부모 / BOM이 관리하는 버전을 부모 / BOM 버전으로 고치는 변경을 만든다.
    서버가 그 부모 / BOM을 pin했으면 부모 / BOM 버전 변경이나 조치하지 못한 항목을 반환한다.
    pin이 없으면 None을 반환한다. 그러면 호출한 쪽이 override로 고친다.
    어느 부모 버전이 취약점을 고치는지는 서버 pin 말고는 근거가 없다."""
    kind_word = "parent" if item.origin == O_PARENT_MANAGED else "BOM"
    mloc = item.manager_location
    parts = item.manager.split(":") if item.manager else []
    if len(parts) < 2:
        return None
    mga = f"{parts[0]}:{parts[1]}"
    pin = (policy.pins or {}).get(mga)
    if not pin:
        return None
    if mloc is None:
        return _residual(item, R_UNKNOWN_PROVENANCE,
                         f"policy pins the {kind_word} {mga} at {pin}, but its version text is not in the project poms")
    if _denied(mga, policy.deny):
        return _residual(item, R_POLICY_DENIED, f"the {kind_word} {mga} matches policy.deny")
    if not _apply.is_version_text(mloc.text):
        return _residual(item, R_MANUAL_REVIEW, f"{mloc.pom}:{mloc.line} {kind_word} version {mloc.text!r} is not plain")
    stale = _stale(project, mloc)
    if stale:
        return _residual(item, R_STALE_LOCATION, stale)
    current = parts[2] if len(parts) > 2 and parts[2] else mloc.text
    if not _newer(pin, current):
        return _residual(item, R_NO_CANDIDATE_VERSION, f"policy pin {pin} for {mga} is not newer than {current}")
    if _major(pin) != _major(current) and not policy.allow_major:
        return _residual(item, R_NO_CANDIDATE_VERSION,
                         f"policy pin {pin} for {mga} is a major change and policy.allow_major is false")
    kind = K_PARENT_VERSION if item.origin == O_PARENT_MANAGED else K_BOM_VERSION
    risks = [RISK_PARENT if kind == K_PARENT_VERSION else RISK_BOM]
    if _major(pin) != _major(current):
        risks.append(RISK_MAJOR)
    return _Change(ga=mga, from_version=current, to_version=pin, kind=kind,
                   edit=TextEdit(pom=mloc.pom, line=mloc.line, old=mloc.text, new=pin), evidence=EVIDENCE_PINS,
                   finding_ids=list(item.finding_ids), risks=risks, origin=item.origin,
                   notes=[(f"raises the {kind_word} {mga} {current} → {pin} (server pin) for {item.ga}:{item.version}; "
                           "the versions it manages may change too")])


class _Poms:
    """루트 pom과 reactor의 lxml 모델을 처음 필요할 때 한 번만 읽어 두는 클래스.
    ``roots``는 인벤토리를 만든 reactor 루트 목록이다. 비어 있으면 최상위 pom 하나다."""

    def __init__(self, project: Path, roots: list[str] | None = None):
        self.project = project
        self.roots = list(roots or [])
        self._pp: Any = None

    @property
    def pp(self) -> Any:
        if self._pp is None:
            self._pp = _inv.ProjectPoms(self.project, roots=self.roots or None)
        return self._pp


class _PomsOf(_Poms):
    """이미 읽은 ``ProjectPoms``를 ``_Poms``처럼 넘길 때 쓰는 클래스."""

    def __init__(self, pp: Any):
        super().__init__(pp.project)
        self._pp = pp


def _split_variant(variant: str) -> tuple[str, str]:
    """인벤토리의 "<type>/<classifier>" 표기를 (type, classifier)로 나눈다. 빈 문자열은 일반 jar이고 ("jar", "")다.
    추가할 버전 지정에 형식과 classifier를 쓰거나, 이미 있는 항목과 비교할 때 쓴다."""
    if not variant:
        return "jar", ""
    t, _, c = variant.partition("/")
    return (t or "jar"), c


def _variant_words(variant: str) -> str:
    t, c = _split_variant(variant)
    parts = ([f"type {t}"] if t != "jar" else []) + ([f"classifier {c}"] if c else [])
    return " and ".join(parts)


def _same_key(pp: Any, pom: Any, dep: Any, ga: str, variant: str) -> bool:
    """``<dependency>`` 요소가 이 관리 키(g:a:type:classifier)인지 확인한다. 값의 속성은 ``pom`` 기준으로 해석한다."""
    g = pp.interp(pom, _inv._text(_inv._kid(dep, "groupId")))
    a = pp.interp(pom, _inv._text(_inv._kid(dep, "artifactId")))
    if f"{g}:{a}" != ga:
        return False
    t = pp.interp(pom, _inv._text(_inv._kid(dep, "type"))) or "jar"
    c = pp.interp(pom, _inv._text(_inv._kid(dep, "classifier")))
    return (t, c) == _split_variant(variant)


def _pom_entries(pp: Any, pf: Any, ga: str, variant: str = "") -> list[tuple[Any, str]]:
    """pom의 ``<dependencyManagement>``에서 이 관리 키(g:a, 형식, classifier)의 항목을 찾는다. import 항목은 뺀다.
    반환값은 (항목, 위치) 목록이다. 위치는 최상위면 빈 문자열, 프로필이면 "profile <id>"다.
    일반 jar 항목은 classifier가 붙은 의존성을 관리하지 않는다. 그래서 형식과 classifier까지 같아야 센다."""
    out = []
    for dep, where in _inv._deps(pf, management=True):
        if _inv._text(_inv._kid(dep, "scope")) == "import":
            continue
        if _same_key(pp, pf, dep, ga, variant):
            out.append((dep, where))
    return out


def _declared_with_version(pp: Any, mdir: str, ga: str, variant: str) -> str:
    """모듈과 그 부모 체인에서 이 관리 키의 의존성을 버전과 함께 선언했는지 확인한다.
    선언이 있으면 "<pom> (<버전>)"을, 없으면 빈 문자열을 반환한다. 처음 찾은 선언에 버전이 없으면 빈 문자열이다.
    선언된 버전은 ``<dependencyManagement>``보다 우선한다. 그래서 override 항목으로는 바뀌지 않는다."""
    mod = pp.poms.get(mdir)
    if mod is None:
        return ""
    for pf in pp.chain(mod):
        for dep, _ in _inv._deps(pf, management=False):
            if _same_key(pp, mod, dep, ga, variant):
                ver = _inv._text(_inv._kid(dep, "version"))
                if ver:
                    return f"{pf.rel} ({ver})"
                return ""
    return ""


def _pom_words(pp: Any, pf: Any) -> str:
    # 루트 pom은 "the root pom.xml"로, 모듈 pom은 프로젝트 기준 경로로 쓴다. i18n 규칙이 이 문구를 알아본다
    return "the root pom.xml" if pf is pp.poms.get(".") else pf.rel


def _key_modules(item: InventoryItem, variant: str, scope: list[str]) -> list[str]:
    """이 관리 키로 해석된 모듈 중 ``scope`` 안의 모듈을 반환한다."""
    mods = _variant_modules(item, variant) if item.variants else sorted(set(item.modules))
    if not item.modules:
        return mods                    # 모듈을 모르는 항목(이전 인벤토리)은 범위를 좁히지 않는다
    return sorted(set(mods) & set(scope))


def _scoped_sources(item: InventoryItem, variant: str | None, modules: list[str]) -> list[ModuleSource]:
    srcs = _variant_sources(item, variant if item.variants else None)
    hit = [s for s in srcs if s.module in set(modules)]
    return hit or srcs


def _existing_entry_change(project: Path, item: InventoryItem, policy: Any, source: Any, pp: Any,
                           entries: list[tuple[Any, str]], variant: str = "", *, pf: Any = None,
                           scope: list[str] | None = None) -> _Change | Residual:
    """pom에 이 관리 키의 항목이 이미 있을 때 항목을 더 넣지 않고 기존 항목의 버전을 고친다.
    최상위 항목 하나뿐이고 버전 값이 해석된 버전과 같으면 변경을 반환한다. 아니면 조치하지 못한 항목이다.

    `pf` is the pom holding the entries (default: the root pom); `scope` the modules that pom's entry governs
    (default: every module of the item)."""
    root = pp.poms.get(".")
    pf = pf if pf is not None else root
    where_pom = _pom_words(pp, pf)
    scope = sorted(set(scope if scope is not None else item.modules))
    dep, where = entries[0]
    if where or len(entries) > 1:
        places = ", ".join(w or "top level" for _d, w in entries)
        return _residual(item, R_MANUAL_REVIEW, f"{where_pom} already has <dependencyManagement> entries for "
                                                f"{item.ga} ({places}); a second entry is never added", variant=variant,
                         modules=scope)
    vel = _inv._kid(dep, "version")
    ref = pp.resolve_version(pf, _inv._text(vel))
    loc = None
    if ref.kind == "literal":
        loc = _inv.location_of(pf, vel, "management")
    elif ref.kind == "property" and ref.pom is not None:
        loc = _inv.location_of(ref.pom, ref.el, "property", ref.prop)
    if loc is None or not same_version(ref.value, item.version) or not _apply.is_version_text(loc.text):
        return _residual(item, R_MANUAL_REVIEW,
                         f"{where_pom} already has a <dependencyManagement> entry for {item.ga} whose version "
                         f"({_inv._text(vel) or 'none'}) is not the resolved {item.version} as plain text; "
                         "a second entry is never added", variant=variant, modules=scope)
    stale = _stale(project, loc)
    if stale:
        return _residual(item, R_STALE_LOCATION, stale, variant=variant, modules=scope)
    ch = _choose_target(item, policy, source, item.version)
    if not ch.target:
        return _residual(item, ch.reason, "; ".join(ch.notes), variant=variant, modules=scope, facts=ch.facts)
    target, evidence, notes = ch.target, ch.evidence, list(ch.notes)
    kind = K_PROPERTY_VERSION if loc.property else K_OWN_MANAGEMENT_VERSION
    if loc.property:
        # 힌트 없이 고른 버전은 다른 아티팩트도 쓰는 property를 바꾸지 않는다
        if RISK_NO_HINT in ch.risks:
            others = _property_others(_PomsOf(pp), loc, item.ga)
            if others:
                return _residual(item, R_MANUAL_REVIEW, _no_hint_shared(loc, others), variant=variant, modules=scope,
                                 facts={"why": "no_hint_shared", "property": loc.property,
                                        "others": ", ".join(others), "target": target})
        shared = _shared_property_problem(_PomsOf(pp), loc, item.ga, target, policy, source)
        if shared:
            return _residual(item, R_MANUAL_REVIEW, shared, variant=variant, modules=scope)
        notes.append(f"property ${{{loc.property}}} may govern other artifacts")
    notes.append(f"uses the existing <dependencyManagement> entry of {where_pom}")
    risks = _risks(ch, target, item.version)
    modules = _key_modules(item, variant, scope)
    return _Change(ga=item.ga, from_version=item.version, to_version=target, kind=kind,
                   edit=TextEdit(pom=loc.pom, line=loc.line, old=loc.text, new=target), evidence=evidence,
                   finding_ids=list(item.finding_ids), risks=risks, notes=notes, origin=item.origin,
                   modules=modules, sources=_scoped_sources(item, variant, modules), uncovered=list(ch.uncovered))


def _override_note(item: InventoryItem, target: str, where: str = "the root pom.xml") -> str:
    what = f"adds a <dependencyManagement> entry {item.ga}:{target} to {where}"
    if item.origin == O_TRANSITIVE:
        chain = " → ".join(item.via) or "another dependency"
        return f"{what}: pins the transitive dependency brought by {chain} ({item.version} → {target})"
    manager = item.manager or "a parent / BOM outside the project"
    return f"{what}: overrides the version managed by {manager} ({item.version} → {target})"


def _override_keys(item: InventoryItem) -> list[str] | None:
    """override 항목을 넣을 관리 키 목록을 반환한다. 일반 jar는 "", 그 밖은 "<type>/<classifier>"다.
    인벤토리가 변종 표시만 남기고 형식 / classifier를 알려 주지 않았으면 None을 반환한다.

    One key per variant in `item.variants`, plus the plain jar when a module resolves it (a module source without a
    variant, or "jar/" among its variants) or when the item has no variants at all. None = the reason carries
    `inventory.VARIANT_MARK` but `variants` is empty (an older inventory)."""
    variants = sorted(dict.fromkeys(v for v in item.variants or [] if v and v != "jar/"))
    if not variants:
        if _inv.VARIANT_MARK in (item.reason or ""):
            return None
        return [""]
    plain = any("" in _variants_of(s) for s in item.sources or [])
    return ([""] if plain else []) + variants


@dataclass
class _Target:
    """override 항목을 넣을 pom 하나와 그 항목이 적용되는 모듈을 담는 클래스."""
    pf: Any
    modules: list[str]


def _module_targets(pp: Any, root: Any, item: InventoryItem, modules: list[str] | None = None
                    ) -> tuple[list[str], list[_Target], list[str]]:
    """항목의 모듈을 (루트 pom을 상속하는 모듈, 루트 밖 모듈의 대상 pom 목록, pom을 읽지 못한 모듈)로 나눈다.
    루트 밖 모듈이 같은 항목의 다른 루트 밖 모듈을 상속하면, 가장 가까운 그 모듈의 pom에 함께 묶는다.
    ``modules``를 주면 항목의 모듈 대신 그 모듈만 나눈다.

    A module outside the root's reach whose in-project chain holds another outside module of the item is governed
    by the nearest such module's pom (an entry there is inherited); every other outside module gets its own pom."""
    inside, unreadable = [], []
    outside: dict[str, Any] = {}
    for mdir in sorted(set(item.modules or [] if modules is None else modules)):
        pf = pp.poms.get(mdir)
        if pf is None or not pf.ok:
            unreadable.append(mdir)
        elif root in pp.chain(pf):
            inside.append(mdir)
        else:
            outside[mdir] = pf
    owner_of = {id(pf): mdir for mdir, pf in outside.items()}
    groups: dict[str, list[str]] = {}
    for mdir, pf in outside.items():
        owner = next((owner_of[id(p)] for p in pp.chain(pf)[1:] if id(p) in owner_of), mdir)
        groups.setdefault(owner, []).append(mdir)
    targets = [_Target(outside[o], sorted(ms)) for o, ms in sorted(groups.items())]
    return inside, targets, unreadable


TARGET_UNREADABLE = "cannot place an override entry safely: the pom.xml of build target {t} is not readable"
NO_TARGET_KNOWN = ("cannot place an override entry safely: the project has no pom.xml at its top and its build targets "
                   "are not known")


def _place_target(pp: Any, mdir: str) -> str | None:
    """모듈의 빌드 대상을 고른다. 그 모듈에 닿은 대상 중 모듈이 최상위 pom을 물려받는 대상이 먼저다.
    그런 대상이 없으면 처음 닿은 대상이고, 어느 대상도 닿지 않았으면 None이다."""
    cands = list(pp.targets_of.get(mdir) or [])
    pf = pp.poms.get(mdir)
    if pf is not None and pf.ok:
        chain = pp.chain(pf)
        for t in cands:
            tpf = pp.poms.get(t)
            if tpf is not None and tpf in chain:
                return t
    return cands[0] if cands else None


def _override_places(project: Path, pp: Any, item: InventoryItem) -> list[tuple[Any, list[str]]] | Residual:
    """override 항목을 넣을 기준 pom과 그 pom이 맡는 모듈 목록을 정한다.
    최상위 pom이 있으면 그 pom 하나가 모든 모듈을 맡는다. 읽을 수 없으면 조치하지 못한 항목을 반환한다.
    최상위 pom이 없으면 모듈을 빌드 대상별로 묶고 대상의 최상위 pom이 그 묶음을 맡는다.
    대상의 pom을 읽을 수 없는 묶음은 기준 pom 자리에 조치하지 못한 항목이 들어간다.

    Without a pom at the top and with the inventory's roots: one place per build target (the target's top pom
    plays "the root pom" for the modules it reached, `_place_target`); a module no target reached gets its own
    pom as its place, or the residual `TARGET_UNREADABLE` when it lies in a target whose pom is not readable.
    Without roots (an inventory saved before the roots were kept) the residual `NO_TARGET_KNOWN`."""
    modules = sorted(set(item.modules or []))
    top_file = (Path(project) / "pom.xml").is_file()
    root = pp.poms.get(".")
    if root is None and top_file:
        root = pp._load(".")           # 최상위 pom이 있는데 루트 목록에 없으면 지금처럼 그 pom을 기준으로 한다
    if root is not None and root.ok:
        return [(root, modules)]
    if top_file:
        # 최상위 pom이 있는데 읽을 수 없다. 지금과 같은 문장이다
        return _residual(item, R_MANUAL_REVIEW, "cannot place an override entry safely: the root pom.xml is not readable")
    if pp.roots == ["."]:
        return _residual(item, R_MANUAL_REVIEW, NO_TARGET_KNOWN)
    if not modules:
        if len(pp.roots) == 1 and pp.poms.get(pp.roots[0]) is not None and pp.poms[pp.roots[0]].ok:
            return [(pp.poms[pp.roots[0]], [])]
        return _residual(item, R_MANUAL_REVIEW, NO_TARGET_KNOWN)
    groups: dict[str, list[str]] = {}
    lone: list[str] = []
    for mdir in modules:
        t = _place_target(pp, mdir)
        if t is None:
            lone.append(mdir)
        else:
            groups.setdefault(t, []).append(mdir)
    places: list[tuple[Any, list[str]]] = []
    for t, mods in sorted(groups.items()):
        tpf = pp.poms.get(t)
        if tpf is None or not tpf.ok:
            places.append((_residual(item, R_MANUAL_REVIEW, TARGET_UNREADABLE.format(t=t), modules=mods), mods))
        else:
            places.append((tpf, mods))
    bad: dict[str, list[str]] = {}
    for mdir in lone:
        # 어느 대상도 닿지 않은 모듈이다. 그 모듈이 있는 대상의 pom을 읽을 수 없으면 그 대상을 말한다
        home = next((r for r in pp.roots if mdir == r or mdir.startswith(r.rstrip("/") + "/")), None)
        hpf = pp.poms.get(home) if home else None
        if home is not None and (hpf is None or not hpf.ok):
            bad.setdefault(home, []).append(mdir)
            continue
        pf = pp.poms.get(mdir)
        if pf is None and (Path(project) / _inv._pom_rel(mdir)).is_file():
            pf = _inv.parse_pom_file(Path(project), mdir)
        if pf is None or not pf.ok:
            places.append((_residual(item, R_MANUAL_REVIEW, f"cannot place an override entry safely: the pom.xml of "
                                                            f"module {mdir} is not readable", modules=[mdir]), [mdir]))
        else:
            places.append((pf, [mdir]))
    for home, mods in sorted(bad.items()):
        places.append((_residual(item, R_MANUAL_REVIEW, TARGET_UNREADABLE.format(t=home), modules=sorted(mods)), mods))
    return places


def _override_ready(project: Path, item: InventoryItem, policy: Any, source: Any, pp: Any, root: Any,
                    place_modules: list[str], good: list[str], out: list[_Change | Residual], *,
                    module_overrides: bool) -> list[tuple[_Target, str]]:
    """기준 pom 하나가 맡는 모듈에 대해 override 항목을 넣을 (대상 pom, 관리 키) 목록을 반환한다.
    기존 항목의 버전 변경과 조치하지 못한 항목은 ``out``에 더한다."""
    inside, module_targets, unreadable = _module_targets(pp, root, item, place_modules)
    all_modules = sorted(set(place_modules))
    if not module_overrides or not (module_targets or unreadable):
        # 기준 pom 하나만 대상이다. 기준 pom 밖 모듈이 있으면 기존 항목만 고치고 새 항목은 넣지 않는다
        targets = [_Target(root, all_modules)]
        outside = sorted(set(unreadable) | {m for tg in module_targets for m in tg.modules})
    else:
        targets = ([_Target(root, inside)] if inside else []) + module_targets
        outside = []
        for mdir in unreadable:
            out.append(_residual(item, R_MANUAL_REVIEW, f"cannot place an override entry safely: the pom.xml of module "
                                                        f"{mdir} is not readable", modules=[mdir]))
    inserts: list[tuple[_Target, str]] = []
    for tg in targets:
        for key in good:
            scope = _key_modules(item, key, tg.modules) if item.variants else list(tg.modules)
            if not scope and item.modules:
                continue
            entries = _pom_entries(pp, tg.pf, item.ga, key)
            if entries:
                out.append(_existing_entry_change(project, item, policy, source, pp, entries, key, pf=tg.pf,
                                                  scope=tg.modules))
            else:
                inserts.append((tg, key))
    if not inserts:
        return []
    if outside:
        # 최상위 pom이면 "the root pom.xml", 빌드 대상의 pom이면 그 경로를 쓴다
        out.append(_residual(item, R_MANUAL_REVIEW,
                             f"module(s) {', '.join(outside)} do not inherit from {_pom_words(pp, root)}: an "
                             "override entry there would not reach them"))
        return []
    ready: list[tuple[_Target, str]] = []
    for tg, key in inserts:
        mods = _key_modules(item, key, tg.modules) if item.variants else list(tg.modules)
        declared = [hit for mdir in mods if (hit := _declared_with_version(pp, mdir, item.ga, key))]
        if declared:
            out.append(_residual(item, R_MANUAL_REVIEW,
                                 f"{item.ga} is declared with a version in {', '.join(sorted(set(declared)))}: a declared "
                                 "version wins over <dependencyManagement>, so an override entry would not change it",
                                 variant=key, modules=tg.modules))
        else:
            ready.append((tg, key))
    return ready


def _override_change(project: Path, item: InventoryItem, policy: Any, source: Any, poms: _Poms, *,
                     module_overrides: bool = True) -> list[_Change | Residual]:
    """간접 의존성과 부모 / BOM 관리 버전을 override 항목으로 고친다.
    루트 pom을 상속하는 모듈은 루트 pom에 넣는다. 상속하지 않는 모듈은 그 모듈의 pom에 넣는다(``module_overrides``).
    최상위 pom이 없으면 빌드 대상마다 그 대상의 최상위 pom이 루트 pom 역할을 한다.
    대상 pom과 형식 / classifier마다 변경을 하나씩 만든다. 막힌 경우는 그 pom의 모듈만 조치하지 못한 항목이 된다.

    Per place (`_override_places`: the root pom, or per build target its top pom), per target pom
    (`_module_targets`) and per management key (`_override_keys`): an existing entry for the key in that pom ->
    its version text (`_existing_entry_change`); a version declared on the dependency in the module's in-project
    chain -> residual; else one inserted entry. The target version is chosen once per item. With
    `module_overrides` false only the place's pom is a target; when an insert is needed and a module is outside
    its reach, that place gives the residual "module(s) … do not inherit from <the root pom.xml | path>"."""
    kind_word = "transitive dependency" if item.origin == O_TRANSITIVE else "managed version"
    keys = _override_keys(item)
    if keys is None:
        return [_residual(item, R_MANUAL_REVIEW,
                          f"{kind_word} {item.ga} resolves as a non-jar type or with a classifier ({item.reason}); "
                          "a plain override entry would not govern it")]
    pp = poms.pp
    places = _override_places(project, pp, item)
    if isinstance(places, Residual):
        return [places]
    out: list[_Change | Residual] = []
    good: list[str] = []
    for key in keys:
        t, c = _split_variant(key)
        if key and not (_apply.is_coordinate_text(t) and (not c or _apply.is_coordinate_text(c))):
            out.append(_residual(item, R_MANUAL_REVIEW,
                                 f"{kind_word} {item.ga} resolves as {key}, which cannot be written as plain override "
                                 "coordinates", variant=key))
        else:
            good.append(key)
    ready: list[tuple[_Target, str]] = []
    for root, place_modules in places:
        if isinstance(root, Residual):
            out.append(root)
            continue
        ready += _override_ready(project, item, policy, source, pp, root, place_modules, good, out,
                                 module_overrides=module_overrides)
    if not ready:
        return out
    current = item.version
    if not _apply.is_version_text(current or ""):
        return out + [_residual(item, R_MANUAL_REVIEW, f"resolved version {current!r} is not a plain version")]
    ch = _choose_target(item, policy, source, current)
    if not ch.target:
        return out + [_residual(item, ch.reason, "; ".join(ch.notes), facts=ch.facts)]
    target, evidence, notes = ch.target, ch.evidence, list(ch.notes)
    g, a = _ga_parts(item.ga)
    risks = [RISK_MANAGED_OVERRIDE] + _risks(ch, target, current)
    for tg, key in ready:
        t, c = _split_variant(key)
        try:
            edit = _apply.locate_override(project, g, a, target, t, c, pom=tg.pf.rel)
        except (_apply.EditError, OSError) as e:
            out.append(_residual(item, R_MANUAL_REVIEW, f"cannot place an override entry safely: {e}", variant=key,
                                 modules=tg.modules))
            continue
        extra = [VARIANT_NOTE.format(what=_variant_words(key))] if key else []
        modules = _key_modules(item, key, tg.modules)
        out.append(_Change(ga=item.ga, from_version=current, to_version=target, kind=K_MANAGED_OVERRIDE, edit=edit,
                           evidence=evidence, finding_ids=list(item.finding_ids), risks=list(risks), origin=item.origin,
                           notes=[_override_note(item, target, _pom_words(pp, tg.pf)), *extra, *notes,
                                  OVERRIDE_WARNING],
                           modules=modules, variant=key, sources=_scoped_sources(item, key, modules),
                           uncovered=list(ch.uncovered)))
    return out


def _merge(group: list[_Change], project: Path | None = None) -> _Change:
    """같은 pom 줄을 고치는 변경이나 같은 관리 키의 override를 하나로 합친다.
    발견 항목 ID는 합치고, 목표 버전은 가장 높은 것을 쓴다. override면 위치를 다시 찾는다."""
    first = group[0]
    if len(group) == 1:
        return first
    # 힌트 없이 고른 목표는 힌트가 있는 변경과 합칠 때 가장 높은 목표를 정하는 데 끼지 않는다
    hinted = [c for c in group if RISK_NO_HINT not in c.risks]
    best = max(hinted or group, key=lambda c: parse_version(c.to_version))
    ids: list[str] = []
    for c in group:
        ids += [i for i in c.finding_ids if i not in ids]
    notes = list(dict.fromkeys(n for c in group for n in c.notes))
    others = sorted({f"{c.ga}:{c.from_version}" for c in group[1:]})
    insert = first.edit.op == E_INSERT
    notes.append(f"one {'override entry' if insert else 'edit'} also covers {', '.join(others)} "
                 f"({'same artifact' if insert else 'same version line'})")
    if best is not first:
        notes.append(f"target {best.to_version} chosen for {best.ga} (highest of the merged targets)")
    risks = sorted({r for c in group for r in c.risks if r not in (RISK_MAJOR, RISK_PARTIAL, RISK_NO_HINT)}
                   | {r for r in best.risks if r in (RISK_PARTIAL, RISK_NO_HINT)})
    if _major(best.to_version) != _major(first.from_version):
        risks.append(RISK_MAJOR)
    if insert:
        g, a = _ga_parts(first.ga)
        t, c = _split_variant(first.variant)
        edit = _apply.locate_override(Path(project or "."), g, a, best.to_version, t, c, pom=first.edit.pom)
    else:
        edit = TextEdit(pom=first.edit.pom, line=first.edit.line, old=first.edit.old, new=best.to_version)
    # 버전을 정하는 모듈은 모두 합친다. 어느 변경에서든 버전을 정하는 모듈은 also에서 뺀다
    # 범위가 빈 변경이 하나라도 있으면 어느 모듈에 적용되는지 모른다. 그래서 합친 제안도 범위를 비워 둔다
    if all(c.modules for c in group):
        governed = sorted({m for c in group for m in c.modules})
        also = sorted({m for c in group for m in c.also_modules} - set(governed))
    else:
        governed, also = [], []
    sources: dict[tuple[str, str], ModuleSource] = {}
    for ch in group:
        for src in ch.sources:
            sources.setdefault((src.module, src.variant), src)
    return _Change(ga=first.ga, from_version=first.from_version, to_version=best.to_version, kind=first.kind, edit=edit,
                   evidence=best.evidence, finding_ids=ids, risks=sorted(risks), notes=notes, origin=first.origin,
                   modules=governed, also_modules=also, via=list(first.via),
                   inhouse=sorted({x for ch in group for x in ch.inhouse}), variant=first.variant,
                   sources=[sources[k] for k in sorted(sources)], reported_version=first.reported_version,
                   uncovered=list(best.uncovered))


def _governed_sources(change: _Change) -> list[ModuleSource]:
    """제안이 다루는 모듈의 출처만 반환한다. 다루는 모듈이 비어 있으면(부모 / BOM 제안) 모두 반환한다."""
    if not change.modules:
        return list(change.sources)
    governed = set(change.modules)
    return [s for s in change.sources if s.module in governed]


def _was_ineffective(c: _Change, to_version: str, rejected: set[tuple[str, ...]]) -> bool:
    """이 실행의 앞 라운드에서 효과가 없어 뺀 override 항목인지 확인한다.
    키는 (g:a, 버전, 형식 / classifier, pom)이다. 그 pom에 넣는 override 항목만 맞춰 본다.
    g:a와 버전은 대소문자를 구분하지 않는다."""
    for r in rejected:
        if len(r) < 4 or not same_ga(r[0], c.ga) or not same_version(r[1], to_version) or r[2] != c.variant:
            continue
        if c.edit.op == E_INSERT and c.edit.pom == r[3]:
            return True
    return False


def plan_round(project: Path, inventory: Inventory, cfg: Any, source: Any, *, round: int, source_tree_hash: str,
               rejected: set[tuple[str, ...]] | None = None) -> RoundPlan:
    """라운드 하나의 계획을 만든다(``interfaces.PlanFn``).
    항목마다 제안이나 조치하지 못한 항목을 만든다. 같은 pom 줄은 합친 뒤 diff와 해시를 붙인다.
    제안은 모두 ``auto``이고 ID는 ``p-<round>-<n>``이다. 입력이 같으면 결과도 같다.
    인벤토리가 불완전하면 아무것도 제안하지 않는다. 모든 항목을 ``inventory_incomplete``로 남긴다.

    `rejected` holds (g:a, to_version, variant, pom) for an override entry the graph dropped as ineffective in
    this run (variant = `apply.override_variant`, "" for a plain jar), and (`TAKEN_BACK`, g:a, to_version) for
    a version chosen without a hint that the graph took back because the candidate build failed: such a
    change is a residual (`no_hint_broke_build`), never proposed again in this run."""
    project = Path(project)
    rem = _rem(cfg)
    policy = rem.policy
    phash = policy_hash(cfg)
    # 회사 부모(parents 그룹)의 g:a. 이 부모가 관리하는 버전은 서버 pin이 있으면 부모 버전 제안을 먼저 검토한다
    parents = frozenset(k for k, grp in inhouse_keys(cfg).items() if grp == "parents")
    rejected = set(rejected or set())
    # 루트 pom을 상속하지 않는 모듈에는 그 모듈의 pom에 override 항목을 제안한다. 설정에 없으면 켠 것으로 본다
    module_overrides = bool(getattr(rem, "module_overrides", True))
    plan = RoundPlan(round=round, source_tree_hash=source_tree_hash, policy_hash=phash)
    items = sorted(inventory.items, key=lambda i: (i.ga, i.version, i.origin,
                                                   i.location.pom if i.location else "", i.location.line if i.location else 0))
    if not inventory.complete:
        # 불완전한 인벤토리로 계획하면 빠진 항목이 0건처럼 보인다. 계획하지 않고 모두 남긴다
        plan.notes.append("inventory incomplete: nothing planned (" + "; ".join(inventory.notes or ["no detail"]) + ")")
        plan.residuals = [_residual(i, R_INVENTORY_INCOMPLETE, "inventory incomplete") for i in items]
        return plan
    changes: list[_Change] = []
    # 인벤토리와 같은 reactor를 읽는다. 최상위 pom이 없는 프로젝트는 빌드 대상 폴더들이 루트다
    poms = _Poms(project, list(getattr(inventory, "roots", None) or []))
    begin =getattr(source, "begin_plan", None)
    if callable(begin):
        begin()
    taken_back = {(ga_key_of(x[1]), x[2]) for x in rejected if len(x) == 3 and x[0] == TAKEN_BACK}
    for item in items:
        for got in _change_for(project, item, policy, source, poms, parents=parents, module_overrides=module_overrides):
            if isinstance(got, Residual):
                plan.residuals.append(got)
                continue
            if RISK_NO_HINT in got.risks and (ga_key_of(got.ga), got.to_version) in taken_back:
                # 이 실행의 앞 라운드에서 빌드를 깨뜨려 되돌린 버전이다. 다시 제안하지 않는다
                plan.residuals.append(_change_residual(
                    got, R_MANUAL_REVIEW, f"{TAKEN_BACK_DETAIL.format(t=got.to_version)}; not proposed again in this run",
                    facts={"why": "no_hint_broke_build", "target": got.to_version}))
                continue
            # 나중에 diff 실패 등으로 남게 되어도 보고서가 경로와 모듈별 출처를 보여 줄 수 있도록 옮겨 둔다
            got.via, got.inhouse = list(item.via or []), sorted(set(item.inhouse or []))
            if not got.sources:
                got.sources = list(item.sources or [])
            got.reported_version = item.reported_version or ""
            changes.append(got)
    # 같은 pom 줄의 replace끼리, 같은 pom과 관리 키의 override끼리 합친다
    # override 위치는 모두 원래 파일 기준이다. apply가 제안 ID 순서로 한 번에 넣는다
    groups: dict[tuple[str, int, str, str], list[_Change]] = {}
    for c in changes:
        key = (c.edit.pom, 0, c.ga, c.variant) if c.edit.op == E_INSERT else (c.edit.pom, c.edit.line, "", "")
        groups.setdefault(key, []).append(c)
    merged: list[tuple[_Change, list[_Change]]] = []
    for key in sorted(groups):
        group = groups[key]
        if len({c.edit.old for c in group}) > 1:
            for c in group:
                plan.residuals.append(_change_residual(c, R_STALE_LOCATION, f"{key[0]}:{key[1]}: inventory names "
                                                                            "different version texts for one line"))
            continue
        try:
            merged.append((_merge(group, project), group))
        except (_apply.EditError, OSError) as e:
            for c in group:
                plan.residuals.append(_change_residual(c, R_MANUAL_REVIEW, f"cannot place an override entry safely: {e}"))
    n = 0
    for change, group in merged:
        if any(_was_ineffective(c, change.to_version, rejected) for c in group):
            for c in group:
                plan.residuals.append(_change_residual(c, R_MANUAL_REVIEW,
                                                       f"the override entry for {change.ga} → {change.to_version} in "
                                                       f"{change.edit.pom} had no effect in an earlier round of this "
                                                       "run; not proposed again"))
            continue
        try:
            diff = _apply.render_diff(project, [change.edit])
        except (_apply.EditError, OSError) as e:
            for c in group:
                plan.residuals.append(_change_residual(c, R_STALE_LOCATION, str(e)))
            continue
        n += 1
        p = Proposal(id=f"p-{round}-{n}", round=round, ga=change.ga, from_version=change.from_version,
                     to_version=change.to_version, kind=change.kind, risks=sorted(change.risks),
                     decision=D_AUTO, evidence=change.evidence,
                     finding_ids=list(change.finding_ids), edits=[change.edit], diff=diff,
                     source_tree_hash=source_tree_hash, policy_hash=phash, note="; ".join(change.notes),
                     modules=list(change.modules), also_modules=list(change.also_modules),
                     sources=_governed_sources(change), uncovered=list(change.uncovered))
        p.proposal_hash = p.compute_hash()
        plan.proposals.append(p)
    plan.residuals.sort(key=lambda r: (r.ga, r.version, r.reason))
    log.info("remediation plan round %s: %d proposal(s), %d residual(s)", round, len(plan.proposals), len(plan.residuals))
    return plan


# 그래프가 계획 없이도 정책 해시를 계산할 수 있게 붙여 둔다. 재개할 때 지난 계획을 그대로 쓰지 않기 위해서다
plan_round.policy_hash = policy_hash   # type: ignore[attr-defined]
