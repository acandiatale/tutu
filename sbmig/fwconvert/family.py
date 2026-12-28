"""원본이 선언한 라이브러리가 사내 프레임워크의 것인지 이름과 groupId로 판단하는 모듈.
이름만 프레임워크 같은 라이브러리는 jar의 클래스를 비교해 옛 빌드인지 확인한다.

Contract: docs/FW-CONVERT.md 3.8 "Framework types". ``FamilyMatch`` is the one decision the carry asks, called like
the matcher it wraps (``match(group_id, artifact_id)``):
- the group id is the official one (``upgrade.group_id``);
- or the wrapped matcher (``framework.artifacts``) accepts it;
- or its NAME is a family name whatever the group id (``sbmig.fwupgrade.modules.Framework.name_matches``: the
  prefix of the core artifact, ``upgrade.family_prefixes``);
- or it was found to be an old build of the framework (``find_old_builds``).
A group id that is not the official one never makes its other artifacts framework artifacts: teams publish the
framework under their own group id beside their own libraries. Without the setting no group id is official.

``find_old_builds`` reads jars only when the project declares an artifact that is framework-named in the wide sense
(``Framework.looks_named``) and is not accepted by the rules above. No exception leaves this module."""
from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from sbmig.fwconvert.model import JarReads
from sbmig.fwupgrade.modules import Framework, _pick_core, family_prefix
from sbmig.fwupgrade.pomplan import OLD_BUILD_MIN_SHARE

MAX_JARS = 20                   # 옛 빌드인지 비교하려고 읽는 jar 수의 상한
MAX_SECONDS = 60.0              # jar를 읽는 데 쓰는 시간의 상한

Match = Callable[[str, str], bool]
Artifact = tuple[str, str, str]         # groupId, artifactId, 버전


@dataclass
class FamilyMatch:
    """아티팩트가 프레임워크의 것이면 True를 반환하는 판단 함수. 설정한 판단 함수 자리에 그대로 넣어 쓴다."""
    base: Match
    official: str = ""
    names: Framework = field(default_factory=Framework)
    old_builds: dict[str, str] = field(default_factory=dict)    # 옛 빌드의 g:a와 이유
    doubts: dict[str, str] = field(default_factory=dict)        # 확인하지 못한 g:a와 이유
    packages: set[str] = field(default_factory=set)             # 옛 빌드 jar에 든 클래스의 패키지

    def __call__(self, group_id: str, artifact_id: str) -> bool:
        return bool(self.official and group_id == self.official) or f"{group_id}:{artifact_id}" in self.old_builds \
            or bool(self.base(group_id, artifact_id)) or self.names.name_matches(group_id, artifact_id)


def family_of(match: Match | None, artifacts: Iterable[tuple[str, str]], *, own: Iterable[str] = (),
              official: str = "", prefixes: Iterable[str] = ()) -> FamilyMatch | None:
    """설정한 판단 함수에 계열 이름 규칙을 더한 ``FamilyMatch``를 만든다. 이미 만든 것이면 그대로 반환한다.
    ``artifacts``는 core를 찾을 (groupId, artifactId)이고 ``own``은 프로젝트가 직접 만드는 g:a다.
    판단 함수가 없으면 None을 반환한다. 그때는 어떤 것도 프레임워크로 보지 않는다."""
    if match is None or isinstance(match, FamilyMatch):
        return match

    def base(g: str, a: str) -> bool:
        try:
            return bool(match(g, a))
        except Exception:  # noqa: BLE001 - 잘못된 패턴은 맞지 않는 것으로 본다
            return False
    mine = {str(k) for k in own}
    found = [(g, a) for g, a in artifacts if a and f"{g}:{a}" not in mine and base(g, a)]
    group, core = _pick_core(found) if found else ("", "")
    names = Framework(group_id=group, core=core, prefix=family_prefix(core),
                      prefixes=tuple(sorted({str(p).strip() for p in prefixes if str(p).strip()})),
                      own=frozenset((g, a) for g, _, a in (k.partition(":") for k in mine)))
    return FamilyMatch(base=base, official=str(official or "").strip(), names=names)


def _reader(reads: JarReads, local_repo: Path | None, fetch: Callable[[str, str, str], bytes | None] | None,
            files: Mapping[str, Path]) -> Callable[[Artifact], frozenset[str] | None]:
    """jar의 최상위 클래스 이름을 읽는 함수를 만든다. 프로젝트 안의 파일, 로컬 저장소, 저장소 순서로 찾는다.
    읽지 못했거나 상한을 넘으면 None을 반환한다. 예외를 던지지 않는다."""
    # fwindex가 owncarry를 임포트하므로 여기서 임포트한다
    from sbmig.build.fwindex import jar_classes, local_jar, safe_coordinates

    def load(g: str, a: str, v: str) -> frozenset[str] | None:
        source: Path | bytes | None = files.get(f"{g}:{a}")
        if source is None:
            path, state = local_jar(Path(local_repo), g, a, v) if local_repo is not None else (None, "absent")
            if state == "other":
                return None
            source = path if state == "file" else (fetch(g, a, v) if fetch is not None else None)
        names = jar_classes(source) if source else None
        return frozenset(names) if names is not None else None

    def read(key: Artifact) -> frozenset[str] | None:
        if key in reads.classes:
            return reads.classes[key]
        if not safe_coordinates(*key) or len(reads.classes) >= MAX_JARS or reads.seconds >= MAX_SECONDS:
            return None
        t0 = time.monotonic()
        try:
            got = load(*key)
        except Exception:  # noqa: BLE001 - 읽지 못한 jar는 클래스를 모르는 것으로 둔다
            got = None
        reads.seconds += time.monotonic() - t0
        reads.classes[key] = got
        return got
    return read


def find_old_builds(fam: FamilyMatch, declared: Iterable[Artifact], *, reads: JarReads | None = None,
                    local_repo: Path | None = None, jar_bytes: Callable[[str, str, str], bytes | None] | None = None,
                    files: Mapping[str, Path] | None = None) -> None:
    """이름이 프레임워크 같은 의존성이 옛 빌드인지 jar로 확인해 ``fam.old_builds``와 ``fam.doubts``에 적는다.
    - 클래스의 절반 이상이 프로젝트가 선언한 프레임워크 jar들에 있으면 옛 빌드다
    - jar를 읽지 못해 비교할 수 없으면 확인하지 못한 것으로 적는다. 절반이 안 되면 아무것도 적지 않는다
    - 이름이 프레임워크 같은 의존성이 없으면 jar를 하나도 읽지 않는다

    An artifact declared at several versions is an old build when one of its versions is. When a framework jar could
    not be read, a share below the limit proves nothing and is a doubt."""
    arts = sorted(set(declared))
    own = fam.names.own
    asked = [(g, a, v) for g, a, v in arts if (g, a) not in own and not fam(g, a) and fam.names.looks_named(g, a)]
    if not asked:
        return
    read = _reader(reads if reads is not None else JarReads(), local_repo, jar_bytes, dict(files or {}))
    known = [x for x in arts if x[:2] not in own and fam(*x[:2])]
    held = {x: read(x) for x in known}
    union = frozenset().union(*(c for c in held.values() if c))
    missing = sorted(f"{g}:{a}" for (g, a, _v), c in held.items() if not c)
    doubts: dict[str, str] = {}
    for g, a, v in asked:
        key = f"{g}:{a}"
        classes = read((g, a, v))
        if classes is None:
            doubts[key] = "its jar could not be read"
        elif classes and len(classes & union) / len(classes) >= OLD_BUILD_MIN_SHARE:
            best = min((x for x in known if held[x]), key=lambda x: (-len(classes & held[x]), x))
            fam.old_builds[key] = f"old build of {best[0]}:{best[1]}"
            fam.packages |= {c.rsplit(".", 1)[0] for c in classes if "." in c}
        elif classes and (missing or not known):
            doubts[key] = f"the jar of {missing[0]} could not be read" if missing else \
                "the project declares no framework library to compare it with"
    fam.doubts.update({k: why for k, why in doubts.items() if k not in fam.old_builds})
