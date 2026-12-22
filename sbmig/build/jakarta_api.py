"""Jakarta API 아티팩트의 버전이 jakarta 패키지인지 javax 패키지인지 판단한다.

The table is ``knowledge/libraries/jakarta_api_floors.yml`` (`floors`: `g:a` → the first version whose classes
are in `jakarta.*`, or null when no version under those coordinates is). `jakarta.servlet:jakarta.servlet-api`
4.0.x carries `javax.servlet` (Jakarta EE 8): a pom that declares it is javax evidence, not jakarta evidence.
`pom_is_jakarta` (`sbmig.build.repo_versions`) reads this. A missing or unreadable file gives an empty table with
one warning: every `jakarta.*` dependency is then jakarta evidence, the behaviour before the table existed.
Contract: docs/INTERFACES.md "v2.1z-db"."""
from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

import yaml

log = logging.getLogger("sbmig.build.jakarta_api")

FLOORS_FILE = Path(__file__).resolve().parents[2] / "knowledge" / "libraries" / "jakarta_api_floors.yml"
_NUM_RE = re.compile(r"\d+(?:\.\d+)*")
_UNSET = object()

__all__ = ["FLOORS_FILE", "api_floors", "api_verdict", "in_table"]


@lru_cache(maxsize=4)
def _load(path: str) -> dict[str, Optional[tuple[int, ...]]]:
    """표 파일을 읽어 ``g:a``별 첫 jakarta 버전을 만든다. 같은 파일은 프로세스에서 한 번만 읽는다.
    형식이 틀린 줄은 건너뛴다. 파일을 읽지 못하면 경고를 남기고 빈 표를 반환한다.
    표가 비면 모든 버전을 "표에 없음"으로 답하게 된다."""
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        log.warning("jakarta API floor table not read (%s): %s", path, e)
        return {}
    rows = doc.get("floors") if isinstance(doc, dict) else None
    out: dict[str, Optional[tuple[int, ...]]] = {}
    for ga, v in (rows or {}).items():
        if not isinstance(ga, str) or ga.count(":") != 1:
            continue
        if v is None:
            out[ga.strip()] = None
            continue
        num = _numbers(str(v))
        if num is not None:
            out[ga.strip()] = num
    return out


def _numbers(version: str) -> Optional[tuple[int, ...]]:
    """버전 앞쪽의 숫자만 비교할 수 있는 튜플로 바꾼다. ``5.0.0-M1``은 (5, 0, 0)이다. 숫자로 시작하지 않으면 None이다."""
    m = _NUM_RE.match(str(version or "").strip())
    if m is None:
        return None
    return tuple(int(x) for x in m.group(0).split("."))


def api_floors(path: str | Path | None = None) -> dict[str, Optional[tuple[int, ...]]]:
    """``g:a``마다 첫 jakarta 버전(숫자 묶음)을 담은 표를 반환한다. 값이 None이면 jakarta 버전이 없는 좌표다.
    파일이 없거나 읽지 못하면 빈 표를 반환한다."""
    return _load(str(path or FLOORS_FILE))


def in_table(ga: str, path: str | Path | None = None) -> bool:
    """``g:a``가 버전에 따라 javax와 jakarta로 갈리는 API로 표에 올라 있으면 True를 반환한다.
    표에 있는 API는 이름이 아니라 버전으로 판단해야 한다."""
    return ga in api_floors(path)


def api_verdict(ga: str, version: Optional[str], path: str | Path | None = None) -> Optional[bool]:
    """표에 있는 API의 버전이 jakarta이면 True, javax이면 False를 반환한다.
    표에 없거나 버전을 숫자로 읽을 수 없으면 None을 반환한다.

    The release numbers are compared (`5.0.0-M1` counts as 5.0.0: the milestones of the first Jakarta major are
    already in `jakarta.*`). A range (`[4.0,5)`) or a property left unresolved is not a version: None."""
    floors = api_floors(path)
    floor = floors.get(ga, _UNSET)
    if floor is _UNSET:
        return None
    v = str(version or "").strip()
    if not v or "${" in v or v[0] in "[(" or "," in v:
        return None
    if floor is None:
        return False
    num = _numbers(v)
    if num is None:
        return None
    width = max(len(num), len(floor))
    return (num + (0,) * (width - len(num))) >= (floor + (0,) * (width - len(floor)))
