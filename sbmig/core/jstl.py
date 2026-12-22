"""javax 시절 JSTL 아티팩트 목록을 읽는다. 전체 이관과 프레임워크 업그레이드가 같이 쓴다.

The list lives in ``knowledge/libraries/jstl.yml`` (`javax_era`, `g:a` strings) and nowhere else: the full
migration's restructure (`Restructurer._drop_javax_jstl`) and the framework upgrade (`sbmig.fwupgrade.pomplan.
_drop_javax_jstl`, which adds the rule word `boot.jstl_superseded` of a company overlay on top) both read it here.
A missing or unreadable file gives an empty list with one warning: nothing is removed then, which is the behaviour
of the code before the list existed (docs/INTERFACES.md "v2.1z-cx")."""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import yaml

log = logging.getLogger("sbmig.core.jstl")

JSTL_FILE = Path(__file__).resolve().parents[2] / "knowledge" / "libraries" / "jstl.yml"

# javax 시절 JSTL 대신 넣는 Jakarta JSTL. API와 구현 순서다
JAKARTA_JSTL = ("jakarta.servlet.jsp.jstl:jakarta.servlet.jsp.jstl-api", "org.glassfish.web:jakarta.servlet.jsp.jstl")
JAKARTA_JSTL_API = JAKARTA_JSTL[0]

# 바꾼 선언들의 scope가 다르면 넓은 쪽을 쓴다. 숫자가 작을수록 넓다. 표에 없는 scope는 compile로 본다
JSTL_SCOPE_ORDER = {"compile": 0, "runtime": 1, "provided": 2, "test": 3}

__all__ = ["JAKARTA_JSTL", "JAKARTA_JSTL_API", "JSTL_FILE", "JSTL_SCOPE_ORDER", "javax_era_jstl"]


@lru_cache(maxsize=4)
def _load(path: str) -> frozenset[str]:
    """JSTL 목록 파일을 읽는다. 같은 경로는 프로세스당 한 번만 읽는다. 읽지 못하면 경고를 남기고 빈 집합을 반환한다."""
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        log.warning("javax-era JSTL list not read (%s): %s", path, e)
        return frozenset()
    items = doc.get("javax_era") if isinstance(doc, dict) else None
    return frozenset(str(x).strip() for x in (items or []) if isinstance(x, str) and ":" in x)


def javax_era_jstl(path: str | Path | None = None) -> frozenset[str]:
    """Jakarta JSTL로 바꿔야 하는 javax 시절 JSTL 아티팩트의 ``groupId:artifactId`` 집합을 반환한다.
    재구성과 프레임워크 업그레이드가 pom의 의존성을 이 집합과 비교해서 바꾼다.
    목록 파일이 없거나 읽지 못하면 경고를 남기고 빈 집합을 반환한다. 이때는 JSTL 의존성을 바꾸지 않는다."""
    return _load(str(path or JSTL_FILE))
