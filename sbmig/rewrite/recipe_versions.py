"""레시피 파일의 버전 플레이스홀더를 실행 전에 sbmig가 정한 버전으로 바꾸는 모듈.
Boot 아티팩트는 목표 Boot 버전을, 관리되지 않는 아티팩트는 저장소의 최신 정식 릴리스를 쓴다.

A composite of this repository never asks OpenRewrite to pick a version (`latest.release` took release
candidates and a newer Boot line). Its catalog entry declares each version it writes
(`versions: [{placeholder, groupId, artifactId, source}]`); this module resolves them once per process and
repository configuration:

* `target-boot`: the run's target Spring Boot version (`sbmig.build.target_boot`: the version the configured parent
  chain manages when it manages Boot on the setting's major, else `cfg.target.spring_boot_version`;
  `TargetBoot.recipe_version`), passed by the planner as `boot`;
* `repository-release`: `sbmig.build.repo_versions.newest_stable_release`, the function the restructure's version
  rules use for an artifact nothing manages (never a pre-release, milestone, RC or snapshot).

The planner calls `resolve` once per plan to decide whether a set can run (a version it cannot resolve leaves the set
out, with a plan note `recipe set <set> left out: <g:a> not found …`) and stores the values in the recipe step
(`PlanStep.params["recipe_versions"]`, `to_params`); the runner substitutes what the plan holds (`from_params`) and
resolves nothing itself. Nothing is cached beyond one call: a failed lookup never outlives the planning that made
it (a fleet or the in-process web server plans many projects in one process). Contract:
`docs/INTERFACES.md "v2.1z-cs"`.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from sbmig.core.config import Config

log = logging.getLogger("sbmig.rewrite")

TOKEN = "@sbmig.version:{name}@"
NOT_FOUND = "not found in the repository"
NO_ANSWER = "not found (the repository did not answer)"


@dataclass
class ResolvedVersion:
    """플레이스홀더 하나에 정한 버전과 그 출처를 담는 데이터 클래스."""
    placeholder: str
    group_id: str
    artifact_id: str
    source: str
    value: Optional[str] = None
    why: str = ""                    # 값을 정하지 못한 이유(NOT_FOUND / NO_ANSWER)

    @property
    def ga(self) -> str:
        """버전을 정할 아티팩트의 ``groupId:artifactId``를 반환한다."""
        return f"{self.group_id}:{self.artifact_id}"

    def describe(self) -> str:
        """계획 노트와 저널에 쓸 한 줄을 만든다. 정한 버전과 출처를 쓰고, 정하지 못했으면 그 이유를 쓴다."""
        if self.value is None:
            return f"{self.ga} {self.why}"
        origin = ("target Spring Boot version" if self.source == "target-boot"
                  else "newest stable release in the repository")
        return f"{TOKEN.format(name=self.placeholder)} = {self.value} ({self.source}: {origin} of {self.ga})"


@dataclass
class Resolution:
    """레시피 id 목록의 플레이스홀더를 정한 결과를 담는 데이터 클래스."""
    values: dict[str, ResolvedVersion] = field(default_factory=dict)

    @property
    def missing(self) -> list[ResolvedVersion]:
        """버전을 정하지 못한 플레이스홀더를 반환한다. 하나라도 있으면 계획은 그 레시피 묶음을 뺀다."""
        return [v for v in self.values.values() if v.value is None]

    @property
    def resolved(self) -> list[ResolvedVersion]:
        """버전을 정한 플레이스홀더를 반환한다."""
        return [v for v in self.values.values() if v.value is not None]


def declared(recipe_ids: Iterable[str], cfg: Config) -> list[tuple[str, dict[str, str]]]:
    """레시피 id들의 카탈로그 항목이 선언한 플레이스홀더를 (레시피 id, 선언) 목록으로 반환한다.
    선언에는 플레이스홀더 이름, 아티팩트 좌표, 버전을 정하는 방법이 있다. 버전을 직접 쓰지 않는 레시피는 담기지 않는다."""
    from sbmig.plan.catalog import default_catalog
    cat = default_catalog(cfg)
    out: list[tuple[str, dict[str, str]]] = []
    for rid in recipe_ids:
        e = cat.get(rid)
        for v in (e.versions if e is not None else []):
            out.append((rid, dict(v)))
    return out


def resolve(recipe_ids: Iterable[str], cfg: Config, lookup: Any = None, boot: Any = None) -> Resolution:
    """레시피 id들이 선언한 플레이스홀더의 버전을 정해 반환한다. 예외는 던지지 않고 결과를 저장해 두지도 않는다.
    ``boot``가 있으면 Boot 아티팩트에 그 목표 버전을 쓴다. 없으면 설정 값을 쓴다.

    `lookup` is a `RepositoryLookup` (one is made from `cfg` on first need when not given, shared by the
    placeholders of this call). `boot` is a `sbmig.build.target_boot.TargetBoot` (the planner's answer for the
    run; its `recipe_version`); None = `cfg.target.spring_boot_version`."""
    res = Resolution()
    made: list[Any] = [lookup]
    for _rid, d in declared(recipe_ids, cfg):
        name = d["placeholder"]
        if name in res.values:
            continue
        rv = ResolvedVersion(placeholder=name, group_id=d["groupId"], artifact_id=d["artifactId"], source=d["source"])
        if rv.source == "target-boot":
            target = boot.recipe_version if boot is not None else cfg.target.spring_boot_version
            rv.value = str(target or "") or None
            rv.why = "" if rv.value else "no target Spring Boot version configured"
        else:
            try:
                if made[0] is None:
                    from sbmig.build import repo_versions
                    made[0] = repo_versions.RepositoryLookup(cfg)
                from sbmig.build.repo_versions import newest_stable_release
                value, err = newest_stable_release(made[0], rv.group_id, rv.artifact_id)
            except Exception as e:  # noqa: BLE001 - an unresolved version leaves the set out, never a failed plan
                value, err = None, f"{type(e).__name__}: {e}"
            rv.value = value
            rv.why = "" if value else (NOT_FOUND if _answered(err) else NO_ANSWER)
            if value is None:
                log.info("recipe version %s: %s %s (%s)", name, rv.ga, rv.why, err or "-")
        res.values[name] = rv
    return res


def _answered(err: str) -> bool:
    """버전 조회가 실패했을 때, 저장소가 응답했고 쓸 수 있는 릴리스가 없는 것이면 True를 반환한다.
    False면 저장소의 답을 받지 못한 것이라 릴리스가 없다고 말할 수 없다. 계획 노트의 이유가 이 값에 따라 달라진다.

    `RepositoryLookup` words a miss everywhere as an empty error or `maven-metadata.xml not found at …` (HTTP 404);
    no repository URL, an unreadable remote (timeout, connection, 5xx, 401/403) or an exception is "did not answer"."""
    t = str(err or "")
    return not t or t.startswith("maven-metadata.xml not found")


def to_params(resolution: Resolution) -> dict[str, dict[str, str]]:
    """정한 버전을 계획 단계의 params에 넣을 dict로 바꾼다. 정하지 못한 플레이스홀더는 넣지 않는다."""
    return {name: {"value": rv.value, "source": rv.source, "groupId": rv.group_id, "artifactId": rv.artifact_id}
            for name, rv in resolution.values.items() if rv.value}


def from_params(values: Any) -> Resolution:
    """계획 단계의 params에 있는 버전을 Resolution으로 되돌린다. 모양이 틀린 항목은 건너뛴다."""
    res = Resolution()
    for name, d in (values or {}).items() if isinstance(values, dict) else []:
        if isinstance(d, dict) and d.get("value"):
            res.values[str(name)] = ResolvedVersion(placeholder=str(name), group_id=str(d.get("groupId") or ""),
                                                    artifact_id=str(d.get("artifactId") or ""),
                                                    source=str(d.get("source") or ""), value=str(d["value"]))
    return res


def substitute(text: str, resolution: Resolution) -> str:
    """rewrite.yml 텍스트의 플레이스홀더를 정한 버전으로 바꿔 반환한다. 정하지 못한 플레이스홀더는 그대로 둔다."""
    for name, rv in resolution.values.items():
        if rv.value:
            text = text.replace(TOKEN.format(name=name), rv.value)
    return text


def unresolved_tokens(text: str) -> list[str]:
    """rewrite.yml 텍스트에 바뀌지 않고 남은 플레이스홀더의 이름을 정렬해 반환한다. 빈 목록이면 모두 바뀌었다."""
    from sbmig.plan.catalog import PLACEHOLDER_RE
    return sorted(set(PLACEHOLDER_RE.findall(text)))
