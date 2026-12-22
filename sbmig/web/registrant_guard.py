"""로그인한 사람이 자기가 등록한 실행과 조치의 주소만 쓰게 하는 미들웨어 모듈.
남의 실행, 등록자가 없는 실행, 없는 실행은 모두 같은 404로 답하고 앱을 부르지 않는다.

Contract v2.1z-ei section 4. Pure ASGI, placed INSIDE `SsoGuard` (which puts the person into
`scope["sbmig.person"]`) and outside everything else; built only when the registry is on.

* Guarded: every request (any method, http or websocket) whose route path (`starlette._utils.get_route_path`, the
  path the router matches) starts with `/api/runs/` or `/api/remediations/`, except the exact paths
  `/api/runs/`, `/api/remediations/` (they reach the list routes by the trailing-slash redirect) and
  `/api/remediations/readiness`. The first segment after the prefix is the id; an EMPTY first segment followed by
  more path (`/api/runs//x`) is refused like a foreign id (no route matches it today; refusing keeps a later route
  from being reachable without the check).
* Registry key: `/api/runs/<id>` -> the id (it must fullmatch `RUN_ID_RE`, else not yours without asking the store);
  `/api/remediations/<id>` -> `remediation_key(id)` (given by `create_app`: the run id for a remediation chained to a
  run, `rem:` + id for a stand-alone one, None for an id the remediation manager rejects = not yours).
* No person in the scope: 403 no_person. Not the registrant: 404 `{"error": "unknown run"}` + `Cache-Control:
  no-store`. The store cannot be asked (or fails in any way): 503 registry_unavailable. The request body is never
  read; store calls run in a worker thread.
* The one store question is `is_registrant(key, person)`: it answers from memory only when the asker is the
  remembered registrant, so another person's run and a run that does not exist take the same path (one database
  question each, every time) and fail the same way (503) while the database is down. `person_of` is not used here:
  a remembered registrant handed to anyone would tell by timing, or by 404 against 503, that a run exists.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

import anyio
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from .registrants import (
    NO_PERSON_CODE,
    NO_PERSON_ERROR,
    PERSON_SCOPE_KEY,
    UNAVAILABLE_CODE,
    UNAVAILABLE_ERROR,
    UNAVAILABLE_KO,
    RegistryUnavailable,
)

try:  # 라우터가 경로를 맞출 때 쓰는 함수다. root_path가 있으면 그만큼 뗀 경로다
    from starlette._utils import get_route_path as _route_path
except ImportError:  # pragma: no cover - 이 함수가 없는 starlette는 scope["path"]로 경로를 맞춘다
    def _route_path(scope: Scope) -> str:
        return scope.get("path", "")

log = logging.getLogger("sbmig.web.registrants")

RUNS_PREFIX = "/api/runs/"
REMEDIATIONS_PREFIX = "/api/remediations/"
READINESS_PATH = "/api/remediations/readiness"      # 조치 준비 상태는 실행 하나의 주소가 아니다
# 실행 id의 모양. 이 모양이 아니면 등록자 기록을 조회하지 않고 남의 실행으로 답한다
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
NOT_YOURS_BODY = {"error": "unknown run"}
NO_STORE = {"Cache-Control": "no-store"}


def not_yours() -> Response:
    """등록한 사람이 아닌 요청에 보내는 404 응답을 만든다.
    남의 실행, 등록자가 없는 실행, 없는 실행에 똑같이 보낸다. 그래서 응답만 보고는 그 실행이 있는지 알 수 없다."""
    return JSONResponse(NOT_YOURS_BODY, status_code=404, headers=NO_STORE)


def no_person() -> Response:
    """로그인은 했지만 누구인지 알 수 없는 요청에 보내는 403 응답을 만든다. 등록자인지 확인할 수 없어서 거부한다."""
    return JSONResponse({"error": NO_PERSON_ERROR, "code": NO_PERSON_CODE, "sso": True}, status_code=403,
                        headers=NO_STORE)


def registry_unavailable() -> Response:
    """등록자 기록을 조회할 수 없을 때 보내는 503 응답을 만든다.
    누구의 실행인지 모르는 동안에는 아무에게도 보여 주지 않는다. 다시 조회할 수 있게 되면 같은 요청이 통과할 수 있다."""
    return JSONResponse({"error": UNAVAILABLE_ERROR, "code": UNAVAILABLE_CODE, "message_ko": UNAVAILABLE_KO},
                        status_code=503, headers=NO_STORE)


def guarded_id(path: str) -> tuple[str, str] | None:
    """경로가 실행 하나나 조치 하나의 주소면 (접두사, 첫 마디)를 반환한다. 아니면 None이다.
    첫 마디가 빈 문자열이면 뒤에 경로가 더 있을 때만 반환한다."""
    for prefix in (RUNS_PREFIX, REMEDIATIONS_PREFIX):
        if not path.startswith(prefix):
            continue
        rest = path[len(prefix):]
        if not rest or path == READINESS_PATH:
            return None
        return prefix, rest.split("/", 1)[0]
    return None


class RegistrantGuard:
    """실행 하나와 조치 하나의 주소를 그 등록자에게만 넘기는 미들웨어 클래스.
    응답 본문을 감싸지 않는 순수 ASGI라서 SSE 스트림이 그대로 지나간다."""

    def __init__(self, app: ASGIApp, registrants: Any, remediation_key: Callable[[str], str | None]):
        self.app = app
        self.registrants = registrants
        self.remediation_key = remediation_key       # 조치 id의 기록 키를 반환한다. 막힌 호출이라 작업 스레드에서 호출한다

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """요청 하나를 검사한다. 등록자 본인의 요청이거나 지키는 주소가 아니면 앱으로 넘긴다."""
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        target = guarded_id(_route_path(scope))
        if target is None:
            await self.app(scope, receive, send)
            return
        person = scope.get(PERSON_SCOPE_KEY)
        if not isinstance(person, str) or not person:
            await self._refuse(scope, receive, send, no_person())
            return
        prefix, rid = target
        try:
            allowed = await anyio.to_thread.run_sync(self._allowed, prefix, rid, person)
        except RegistryUnavailable:
            await self._refuse(scope, receive, send, registry_unavailable())
            return
        except Exception as e:  # noqa: BLE001 - 조회할 수 없으면 거부한다. 예외 종류만 남긴다
            log.warning("registrants: the registry check failed (%s): 503", type(e).__name__)
            await self._refuse(scope, receive, send, registry_unavailable())
            return
        if not allowed:
            await self._refuse(scope, receive, send, not_yours())
            return
        await self.app(scope, receive, send)

    def _allowed(self, prefix: str, rid: str, person: str) -> bool:
        """이 사람이 주소에 있는 실행이나 조치를 등록한 사람이면 True를 반환한다. 기록을 조회하므로 작업 스레드에서 호출한다.
        id의 모양이 맞지 않거나 기록 키를 찾지 못하면 False다. 이때는 남의 실행과 똑같이 404로 답한다.
        등록자 기록을 조회할 수 없으면 ``RegistryUnavailable``을 던진다."""
        if not rid:
            return False
        if prefix == RUNS_PREFIX:
            if not _RUN_ID.fullmatch(rid):
                return False
            key: str | None = rid
        else:
            key = self.remediation_key(rid)
        if not key:
            return False
        return bool(self.registrants.is_registrant(key, person))

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send, resp: Response) -> None:
        """요청을 앱에 넘기지 않고 거부한다. HTTP에는 ``resp``를 보내고, 웹소켓은 정책 위반 코드로 닫는다."""
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await resp(scope, receive, send)
