"""프로젝트 zip을 받아 이관을 실행하고 진행 상황을 SSE로 보여 주는 FastAPI 웹 앱 모듈.

The routes hand the work to :class:`~sbmig.web.runs.RunManager`. An SSE generator waits in a thread-pool
thread (at most 256), so it never blocks the event loop. A token, when set, guards every request because
``result.zip`` holds company source. Behind a reverse proxy on the same PC every client looks like loopback:
switch the token on there.

    uvicorn sbmig.web.app:app --port 8765          (env SBMIG_WEB_OUT, SBMIG_WEB_REPO_ROOT)
    sbmig serve --port 8765                         (same app, via uvicorn.run)

Routes:
    GET  /                               the page (static/agent.html), also /index.html; /static/* = sbmig/web/static
    GET  /classic                        the page before it (static/index.html), linked from nowhere
    GET  /api/configs                    config/*.yml names ("configs") and the server's default choice
                                         ("default": `sbmig serve --config` / $SBMIG_WEB_CONFIGS, else
                                         artifacts.yml / artifacts.local-e2e.yml when present); "max_parallel"
                                         = how many migrations run at a time (Job modes, else 1); "framework"
                                         = {configured, name, fix_loop, remediation_always, convert_available,
                                         upgrade_available, upgrade_fix_loop, mode} of those configs (`mode` = the effective
                                         default: framework.mode, read as reduced while that mode is not
                                         available; `runs.effective_default_mode`)
    GET  /api/runs[?days=N][&keep=<id>]  known runs (newest first) with status ("runs"; a waiting run carries
                                         "queue", a Job run its "slot") and "parallel": {slots, running,
                                         waiting}; `days` = only runs started in the last N x 24 h (0 /
                                         omitted = all; not a non-negative integer -> 400); queued / running
                                         runs, a remediation waiting for an IVAS check, queued, running or
                                         resumed, and `keep` are always listed; "days" and "hidden" (left
                                         out) beside "runs"
    POST /api/runs?name=<file.zip>&project=<name>[&configs=a.yml,b.yml][&stop_after=...][&llm_provider=...]
                  [&flow=full|remediation][&framework_mode=reduced|convert|upgrade]
         body = the zip bytes                                       -> 202 {"run_id", "status"}
         `project` is required and must match `runs.PROJECT_RE` (letters, digits, `_`, `-`, 1-30, first a
         letter or digit; not trimmed), else 400 {"error", "message_ko"} before any body byte is read; the run
         id is `<project>-YYYYmmdd-HHMMSS-<hex 6>`.
         `configs` omitted = the server default; `configs=` (empty) = default.yml only; `flow` omitted =
         `full` (migration, then the chained remediation), `remediation` = remediation only, another value
         -> 400; `stop_after` with `flow=remediation` -> 400.
         `framework_mode` omitted = not chosen (the engine uses the server's `framework.mode`); another value ->
         400 {"error", "message_ko"}; `convert` while the configs cannot convert (`runs.convert_available`) or
         `upgrade` while they cannot upgrade (`runs.upgrade_available`) -> 400 {"error", "message_ko"}, all before
         any body byte is read; ignored with `flow=remediation`
    GET  /api/runs/{id}                  status ("framework": {name, scope, fix_loop} for a run in the reduced
                                         scope jdk-jakarta, from report.json or the journal; "project" when
                                         the upload carried one; "zip_name", the name result.zip is received
                                         under; "framework_mode" = the chosen mode, else report.json's, absent
                                         when neither has one;
                                         "conversion" = {framework, project, package, modules, counts,
                                         queue_total, datasource} for a converted run, from report.json, before
                                         it from the journal event framework_converted;
                                         "upgrade" = {state, reason, after_recipes, tree, framework,
                                         from_version, to_version, boot_version, modules, items_total} for a
                                         run in mode upgrade: state planned (intake decided, the step
                                         transform.framework_upgrade has not run) | upgraded | skipped (reason
                                         = the skip code) | failed (a stop; tree kept | restored | lost);
                                         from report.json (`upgrade`, the flag aborted:upgrade-failed, the
                                         hand-over lines), before it from the journal events
                                         framework_upgrade_planned / framework_upgraded /
                                         framework_upgrade_skipped / framework_upgrade_failed)
    GET  /api/runs/{id}/events           SSE: status | node | error | journal | log | report | ping | end
    POST /api/runs/{id}/stop             stop after the current graph node
    GET  /api/runs/{id}/files/{name}     report.md | report.json | result.zip | sbmig.log | journal.jsonl |
                                         changes.patch | plan.json | profile.json | errors.md | errors.jsonl;
                                         `?download=1` attaches; report.md / report.json are then named
                                         migration-report.md / migration-report.json; result.zip is received
                                         as <project>-migration.zip (`contract.zip_download_name`)
    GET  /api/runs/{id}/codediff         the code-change view (`sbmig.web.codediff`): the stored
                                         codediff/index.json; 404 {"error": "code diff not available"} without
                                         it, 409 while the run's final redaction pass is pending
    GET  /api/runs/{id}/codediff/files/{n}
                                         one file's entry + parsed hunks, no_newline, expandable
    GET  /api/runs/{id}/codediff/files/{n}/lines?start=&end=
                                         lines of the FINAL file read from result.zip (1-based, inclusive,
                                         clamped, at most 5,000 per call)
    /api/remediations...                 vulnerability remediation (separate LangGraph flow; in-process:
                                         worker threads of this process, one at a time; Job modes: runs in
                                         the build pod after the migration, chained ones read here by run id):
                                         POST (zip body) / GET list / GET readiness /
                                         GET {id} / result / resume / stop /
                                         GET files/{name} / DELETE {id}: `sbmig.remediations.api`
                                         (contract API.md)
    GET  /api/me                         {"name"}: the signed-on person's name (`SBMIG_SSO_NAME_ITEM`), "" without one
    POST /api/inspect                    {"poms": [{path, text}], "jars": [name]} -> {"framework": {detected: true |
                                         false | null, name}}: does this upload use the in-house framework; no run
                                         is created, no Maven (`sbmig.web.inspect`); 400 {"error", "message_ko"}
                                         over a cap or for another shape
    GET  /admin                          the admin page (static/admin.html; 404 text when the file is missing)
    /admin/api/...                       admin login / session / usage per project / log ZIPs:
                                         `sbmig.web.admin` (its own password + cookie `sbmig_admin`, behind
                                         the site token guard)

Access:
* with a token (`create_app(token=...)`, `$SBMIG_WEB_TOKEN`, `sbmig serve --token`) every request needs it:
  `Authorization: Bearer <token>`, or the HttpOnly cookie a `?token=<token>` request sets once (the page is
  then reloaded without the token in the address bar; SameSite=Strict, so other sites cannot use it);
* without a token only loopback clients (127.0.0.1 / ::1, and the IPv4-mapped ::ffff:127.0.0.1 a socket
  bound to `::` reports) are served; a LAN client gets 403 with the hint, even when plain
  `uvicorn ... --host 0.0.0.0` was started without one (`sbmig serve` refuses to start like that);
* open mode: `create_app(open_network=True)`, `sbmig serve --open` or `SBMIG_WEB_OPEN=1` serves every
  client without a token (the company runs the page on its intranet only); the server logs ONE warning at
  start. A configured token still wins;
* in every mode a state-changing request (not GET / HEAD / OPTIONS) that carries an `Origin` of another host
  or `Sec-Fetch-Site: cross-site` is refused with 403 (a page of another site could otherwise upload a ZIP,
  stop a run or resume a remediation through an employee's browser); clients that send neither header (curl,
  scripts) are unaffected;
* company SSO (`sbmig.web.sso`, env `SBMIG_SSO_*`): when switched on it is the ONLY door. `TokenGuard` runs with
  token=None / open_network=True (its cross-site refusal stays), `SsoGuard` is outermost and handles `/valid`;
  `SBMIG_WEB_TOKEN` / `SBMIG_WEB_OPEN` do not open anything then, loopback clients are not exempt.
* registry of registrants (`sbmig.web.registrants`, env `SBMIG_WEBDB_*`, v2.1z-ei; needs SSO, else the start is
  refused with `RegistrantsConfigError`): `SsoGuard` puts the signed-on person into `scope["sbmig.person"]` (a valid
  session without one gets 403 `no_person`), `RegistrantGuard` (`sbmig.web.registrant_guard`, just inside
  `SsoGuard`) answers every `/api/runs/<id>…` and `/api/remediations/<id>…` that is not the person's with one 404
  `{"error": "unknown run"}`; `GET /api/runs` lists only the person's runs and gains `"person"`; `POST /api/runs`
  asks the registry before reading the body and records the registrant right after the run id is claimed; the
  registry unreachable = 503 `registry_unavailable` (never "show everything"). Unset: nothing of this exists.
"""
from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import re
import secrets
import shutil
import zipfile
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import anyio
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from sbmig.core.config import PACKAGE_ROOT, load_dotenv_files

from . import registrants as registry
from .contract import build_info, zip_download_name
from .inspect import MAX_BODY as INSPECT_MAX_BODY
from .inspect import InspectError, check_upload, too_large_body
from .jsonsafe import FiniteJSONResponse, finite_dumps
from .registrants import (
    PERSON_SCOPE_KEY,
    REMEDIATION_PREFIX,
    Registrants,
    RegistrantSettings,
    RegistryUnavailable,
    remediation_key,
)
from .runs import (
    DOWNLOAD_NAMES,
    RUN_ID_RE,
    SERVED_FILES,
    FrameworkModeError,
    ProjectNameError,
    RunManager,
    check_flow,
    check_project,
)
from .sso import NAME_SCOPE_KEY, SsoChecker, SsoClient, SsoGuard, SsoSettings, install_access_log_filter

log = logging.getLogger("sbmig.web")

STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_MAX_UPLOAD_MB = 512
MAX_UPLOAD = DEFAULT_MAX_UPLOAD_MB * 1024 * 1024      # 기본 업로드 한도(바이트). resolve_max_upload 참고
MAX_UPLOAD_ENV = "SBMIG_MAX_UPLOAD_MB"
THREAD_POOL_SIZE = 256             # anyio 작업 스레드 수. 열린 SSE 스트림(브라우저 탭)마다 하나씩 잡는다
_END = object()
TOKEN_ENV = "SBMIG_WEB_TOKEN"
OPEN_ENV = "SBMIG_WEB_OPEN"              # "1"이나 "true"면 토큰 없이 모든 클라이언트를 받는다. 사내망 전용
CONFIGS_ENV = "SBMIG_WEB_CONFIGS"   # 모든 업로드가 쓰는 config/*.yml 이름을 쉼표로 나열한다(sbmig serve --config)
TOKEN_COOKIE = "sbmig_token"
COOKIE_MAX_AGE_S = 7 * 24 * 3600   # 브라우저가 일주일 동안 접근을 유지한다. 토큰 자체는 서버 밖으로 나가지 않는다
_LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}
ADMIN_PAGE = "admin.html"          # GET /admin이 보여 주는 관리자 페이지(static/admin.html)
MAIN_PAGE = "agent.html"           # GET /가 보여 주는 화면(static/agent.html)
CLASSIC_PAGE = "index.html"        # GET /classic이 보여 주는 이전 화면(static/index.html)
BRAND_ENV = "SBMIG_WEB_BRAND"             # 화면 왼쪽 위에 쓰는 제품 이름
BRAND_SUB_ENV = "SBMIG_WEB_BRAND_SUB"     # 제품 이름 아래의 작은 글자
DEFAULT_BRAND, DEFAULT_BRAND_SUB = "sbmig", "Migration Agent"
# 사이트 토큰 검사에서 페이지로 다루는 주소. ?token= 뒤 이동과 안내 HTML은 이 주소에만 적용된다
PAGE_PATHS = ("/", "/index.html", "/admin", "/classic")
# 등록자 기록을 켰을 때 스레드 덤프를 거절하는 문장. 덤프는 실행 중인 모든 실행의 id를 보여 준다
THREADS_REFUSED = ("the thread dump is not served while the registry of registrants is on (it names every running "
                   "run): send SIGUSR1 to the server process instead")


def brand_info() -> dict[str, str]:
    """화면에 쓸 제품 이름과 그 아래 글자를 환경 변수에서 읽는다. 없거나 빈 값이면 기본값을 쓴다."""
    return {"name": os.environ.get(BRAND_ENV, "").strip() or DEFAULT_BRAND,
            "sub": os.environ.get(BRAND_SUB_ENV, "").strip() or DEFAULT_BRAND_SUB}


def _ip_is_loopback(addr: str) -> bool:
    """IP 주소 문자열이 루프백인지 확인한다. 127.0.0.0/8, ::1, ``::ffff:127.x.x.x``를 루프백으로 본다.
    주소 형식이 아니면 ValueError를 던진다.

    A dual-stack socket bound to `::` reports an IPv4 browser on this machine as `::ffff:127.0.0.1`, which
    `ipaddress` before Python 3.13 does not call loopback; hence `ipv4_mapped`."""
    ip = ipaddress.ip_address(addr)
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped if mapped is not None else ip).is_loopback


def is_loopback_host(host: str | None) -> bool:
    """이 PC에서만 접근할 수 있는 주소인지 확인한다. 127.0.0.0/8, ::1, ``::ffff:127.0.0.0/8``, ``localhost``가 그렇다.
    ``0.0.0.0``, ``::``, 사내망 주소는 아니다. ``sbmig serve``가 토큰 없이 외부에 열리지 않게 막을 때 쓴다."""
    h = (host or "").strip().strip("[]").lower()
    if h in _LOOPBACK_NAMES:
        return True
    try:
        return _ip_is_loopback(h)
    except ValueError:
        return False


def _remote_client(scope: Scope) -> bool:
    """요청한 클라이언트가 루프백이 아닌 IP에서 왔는지 확인한다. IP가 없으면(유닉스 소켓, 테스트) 로컬로 본다.
    같은 PC의 리버스 프록시 뒤에서는 모든 클라이언트가 루프백으로 보인다. 그때는 토큰을 켜야 한다."""
    client = scope.get("client")
    host = client[0] if client else None
    try:
        return not _ip_is_loopback(str(host))
    except ValueError:
        return False


def open_network_requested(value: str | None = None) -> bool:
    """``SBMIG_WEB_OPEN``(또는 넘긴 값)이 1, true, yes, on 중 하나인지 확인한다.
    참이면 사내망 전용으로 보고 토큰 없이 모든 클라이언트를 받는다."""
    v = (os.environ.get(OPEN_ENV, "") if value is None else value).strip().lower()
    return v in ("1", "true", "yes", "on")


# 상태를 바꾸지 않는 메서드. 이 밖의 요청만 다른 사이트에서 왔는지 검사한다
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
# 상태 변경 요청을 보내도 되는 다른 호스트 목록. "*"면 검사하지 않는다
ALLOWED_ORIGINS_ENV = "SBMIG_WEB_ALLOWED_ORIGINS"
CROSS_SITE_MESSAGE = ("cross-site request refused: a page of another web site cannot start, stop or change a run "
                      "(Origin / Sec-Fetch-Site)")
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _split_host(value: str, scheme: str | None = None) -> tuple[str, int | None]:
    """``host[:port]`` 값을 소문자 호스트 이름과 포트로 나눈다. 포트가 없으면 ``scheme``의 기본 포트를, 그것도 없으면 None을 쓴다."""
    v = value.strip().lower()
    host, port = v, None
    if v.startswith("["):                        # IPv6 리터럴은 대괄호 뒤의 콜론만 포트로 본다
        end = v.find("]")
        host, rest = v[:end + 1], v[end + 1:]
        if rest.startswith(":") and rest[1:].isdigit():
            port = int(rest[1:])
    elif v.count(":") == 1:
        h, _, p = v.partition(":")
        if p.isdigit():
            host, port = h, int(p)
    if port is None and scheme:
        port = _DEFAULT_PORTS.get(scheme.lower())
    return host, port


def _same_host(origin: str, headers) -> bool:
    """``Origin`` 값이 요청의 자기 호스트(``Host``, 프록시가 남긴 ``X-Forwarded-Host``)를 가리키는지 확인한다.
    호스트 값에 포트가 있을 때만 포트도 비교한다. 앞단에서 TLS를 끝내면 브라우저는 https, 앱은 http로 보기 때문이다."""
    scheme, sep, rest = origin.strip().partition("://")
    if not sep or not rest or "/" in rest:
        return False                               # "null"(샌드박스 프레임, file://)이거나 잘못된 값
    o_host, o_port = _split_host(rest, scheme)
    candidates = [headers.get("host", "")]
    fwd = headers.get("x-forwarded-host", "")
    if fwd:
        candidates.append(fwd.split(",")[0])
    for cand in candidates:
        if not cand.strip():
            continue
        c_host, c_port = _split_host(cand)
        if c_host == o_host and (c_port is None or c_port == o_port):
            return True
    return False


def cross_site_request(scope: Scope) -> bool:
    """상태를 바꾸는 요청(GET, HEAD, OPTIONS 밖)이 다른 사이트의 페이지에서 왔는지 확인한다.
    - ``Origin``의 호스트가 자기 호스트가 아니거나 ``Sec-Fetch-Site: cross-site``이면 참이다
    - 두 헤더가 다 없는 클라이언트(curl, 운영 스크립트)는 받는다
    - ``Sec-Fetch-Site: same-origin``은 호스트를 비교하지 않고 받는다. 페이지가 바꿀 수 없는 브라우저 값이다
    - ``SBMIG_WEB_ALLOWED_ORIGINS``의 호스트도 받는다. ``Origin``에서 호스트를 읽을 수 없으면 이 목록과 비교하지 않는다"""
    if scope["type"] != "http" or scope.get("method", "GET").upper() in SAFE_METHODS:
        return False
    allowed = _allowed_origin_hosts()
    if "*" in allowed:
        return False
    req = Request(scope)
    origin = req.headers.get("origin")
    host = _origin_host(origin) if origin is not None else ""
    if host and host in allowed:
        return False
    site = req.headers.get("sec-fetch-site", "").strip().lower()
    if site == "cross-site":
        return True
    # 브라우저가 같은 출처라고 알려 준 요청은 호스트를 비교하지 않는다. 앞단 프록시가 Host를 바꿔도 화면이 막히지 않는다
    if site == "same-origin":
        return False
    return origin is not None and not _same_host(origin, req.headers)


def _named_host(value: str) -> str:
    """``host[:port]`` 값에 호스트 이름이 있으면 그대로, 없으면 빈 문자열을 반환한다.
    ``Origin`` 헤더와 허용 목록을 같은 기준으로 읽어, 호스트가 없는 값끼리 같다고 비교되지 않게 한다.
    빈 문자열이 되는 값은 빈 값, 포트만 있는 값(``:8443``), 빈 대괄호, 경로나 공백이 섞인 값이다."""
    if value.startswith((":", "[]")) or "/" in value or any(c.isspace() for c in value):
        return ""
    return value


def _origin_host(origin: str) -> str:
    """``Origin`` 헤더에서 ``host``나 ``host:port``를 소문자로 꺼낸다. 다른 사이트에서 온 요청인지 가릴 때 허용 목록과 비교한다.
    빈 문자열이면 호스트를 읽을 수 없는 값이다(``null``, 스킴이 없는 값, 경로가 붙은 값, 포트만 있는 값).
    이때는 허용 목록과 비교하지 않고 나머지 검사로 판단한다."""
    _scheme, _sep, rest = origin.strip().lower().partition("://")
    return _named_host(rest)


def _allowed_origin_hosts() -> set[str]:
    """``SBMIG_WEB_ALLOWED_ORIGINS``에 있는 호스트 집합을 반환한다. 다른 호스트의 화면에서 이 API를 써야 할 때만 쓴다.
    요청마다 웹 파드의 환경 변수를 다시 읽는다.
    호스트가 없는 항목(``https://``, ``:8443``)과 경로가 붙은 항목은 넣지 않는다. 설정을 잘못 써도 검사가 풀리지 않게 하기 위해서다.
    빈 집합이면 설정이 없거나 쓸 수 있는 항목이 없는 것이다. 이때는 따로 허용하는 호스트 없이 검사한다.

    Comma-separated `host` / `host:port` (a full origin `https://host` is accepted too): a portal on another
    host, or a proxy that rewrites `Host` without `X-Forwarded-Host` on a plain-http page (browsers send no
    `Sec-Fetch-Site` there). `*` switches the cross-site check off."""
    out: set[str] = set()
    for item in os.environ.get(ALLOWED_ORIGINS_ENV, "").split(","):
        v = item.strip().lower()
        host = _named_host(v.partition("://")[2].rstrip("/") if "://" in v else v)
        if host:
            out.add(host)
    return out


def _cookie_value(token: str) -> str:
    """토큰의 해시를 쿠키 값으로 만들어 반환한다. 토큰 자체는 브라우저에 남지 않는다."""
    return hashlib.sha256(("sbmig-web:" + token).encode("utf-8")).hexdigest()


class TokenGuard:
    """웹 요청의 접근을 제어하는 미들웨어 클래스. 규칙은 모듈 docstring에 있다.
    응답 본문을 감싸지 않도록 순수 ASGI로 작성했다. 그래서 SSE 스트림이 그대로 지나간다."""

    def __init__(self, app: ASGIApp, token: str | None = None, open_network: bool = False):
        self.app = app
        self.token = token or None
        self.cookie = _cookie_value(token) if token else ""
        self.open_network = bool(open_network)      # 토큰이 없을 때만 쓴다. 참이면 원격 클라이언트도 받는다

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """요청 하나의 접근 권한을 검사한다. lifespan처럼 http, websocket이 아닌 요청은 그대로 넘긴다.
        - 다른 사이트에서 온 상태 변경 요청은 토큰과 상관없이 403을 반환한다
        - 토큰이 없으면 열린 모드가 아닐 때 원격 클라이언트에 403을 반환한다
        - 토큰이 있으면 Bearer 헤더나 쿠키가 맞을 때 통과시킨다. 아니면 401을 반환한다
        - ``?token=``이 맞으면 쿠키를 설정한다. 페이지는 토큰을 뺀 주소로 303 이동하고, API는 Set-Cookie를 붙인다"""
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        req = Request(scope)
        # 토큰 검사보다 먼저 거부한다. 다른 사이트의 페이지가 직원 브라우저로 업로드, 중지, 조치 재개를 보내면 안 된다
        if cross_site_request(scope):
            await self._deny(scope, receive, send, req, 403, CROSS_SITE_MESSAGE)
            return
        if self.token is None:
            if _remote_client(scope) and not self.open_network:
                await self._deny(scope, receive, send, req, 403,
                                 f"this sbmig web UI serves this machine only: start it with {TOKEN_ENV} set "
                                 f"(sbmig serve --token) to share it on the network, or {OPEN_ENV}=1 (sbmig serve "
                                 f"--open) on a trusted intranet")
                return
            await self.app(scope, receive, send)
            return
        auth = req.headers.get("authorization", "")
        bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        # 비교 시간 차이로 토큰을 한 문자씩 알아낼 수 없도록 compare_digest로 비교한다
        if (bearer and secrets.compare_digest(bearer, self.token)) or \
                secrets.compare_digest(req.cookies.get(TOKEN_COOKIE, ""), self.cookie):
            await self.app(scope, receive, send)
            return
        given = req.query_params.get("token", "")
        if given and secrets.compare_digest(given, self.token):
            query = urlencode([(k, v) for k, v in req.query_params.multi_items() if k != "token"])
            if req.method == "GET" and req.url.path in PAGE_PATHS:
                resp = RedirectResponse(req.url.path + (f"?{query}" if query else ""), status_code=303)
            else:          # ?token=을 붙인 API 호출은 한 번 통과하고 다음 호출을 위한 쿠키를 남긴다
                resp = None
            set_cookie = {"key": TOKEN_COOKIE, "value": self.cookie, "httponly": True, "samesite": "strict",
                          "path": "/", "max_age": COOKIE_MAX_AGE_S}
            if resp is not None:
                resp.set_cookie(**set_cookie)
                await resp(scope, receive, send)
                return

            # 순수 ASGI라 응답 객체가 없다. 그래서 첫 메시지(http.response.start)의 헤더에 Set-Cookie를 넣는다
            async def send_with_cookie(message):
                if message["type"] == "http.response.start":
                    tmp = PlainTextResponse("")
                    tmp.set_cookie(**set_cookie)
                    cookie_header = [(k, v) for k, v in tmp.raw_headers if k == b"set-cookie"]
                    message = {**message, "headers": list(message.get("headers", [])) + cookie_header}
                await send(message)

            await self.app(scope, receive, send_with_cookie)
            return
        await self._deny(scope, receive, send, req, 401,
                         f"access token required: open this page as /?token=<token> once ({TOKEN_ENV} on the "
                         f"server), API clients send 'Authorization: Bearer <token>'")

    @staticmethod
    async def _deny(scope: Scope, receive: Receive, send: Send, req: Request, status: int, message: str) -> None:
        """거부 응답을 보낸다. 웹소켓은 1008로 닫는다. 페이지에는 안내 HTML을, API에는 JSON ``{"error": …}``를 보낸다."""
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if req.method == "GET" and req.url.path in PAGE_PATHS:
            resp = HTMLResponse(f"<!doctype html><meta charset='utf-8'><title>sbmig</title>"
                                f"<body style='font-family:sans-serif;padding:2em'><h3>sbmig web UI</h3>"
                                f"<p>{message}</p></body>", status_code=status)
        else:
            resp = JSONResponse({"error": message}, status_code=status)
        await resp(scope, receive, send)


def resolve_max_upload(max_upload_mb: int | None = None) -> int:
    """업로드 크기 상한(바이트)을 정한다.
    인자(``sbmig serve --max-upload-mb``) -> ``$SBMIG_MAX_UPLOAD_MB`` -> 기본값 512 MB 순으로 정한다.
    0이면 상한이 없다. 음수나 숫자가 아닌 값은 경고를 남기고 기본값을 쓴다."""
    source = "--max-upload-mb"
    if max_upload_mb is None:
        raw = os.environ.get(MAX_UPLOAD_ENV, "").strip()
        if raw:
            source = MAX_UPLOAD_ENV
            try:
                max_upload_mb = int(raw)
            except ValueError:
                log.warning("%s=%r is not a whole number of MB: using the default %d MB",
                            MAX_UPLOAD_ENV, raw, DEFAULT_MAX_UPLOAD_MB)
                max_upload_mb = None
    if max_upload_mb is None:
        return MAX_UPLOAD
    if max_upload_mb < 0:
        log.warning("%s=%d is negative: using the default %d MB (0 = no limit)", source, max_upload_mb,
                    DEFAULT_MAX_UPLOAD_MB)
        return MAX_UPLOAD
    return max_upload_mb * 1024 * 1024


def describe_max_upload(max_upload: int) -> str:
    """업로드 상한을 사람이 읽을 수 있는 문자열(``512 MB`` / ``no limit``)로 바꿔 반환한다."""
    return f"{max_upload // (1024 * 1024)} MB" if max_upload else "no limit"


def _ensure_console_logging() -> None:
    """sbmig 로그가 콘솔에 INFO 수준으로 출력되도록 콘솔 핸들러를 붙인다.
    ``uvicorn sbmig.web.app:app``으로 바로 띄우면 sbmig 로거를 설정하는 곳이 없기 때문이다."""
    from sbmig.cli import harden_console_streams, install_redaction_if_requested

    harden_console_streams()                 # cp949 콘솔에서 줄표 하나 때문에 "Logging error"가 나지 않게 한다
    # SBMIG_REDACT_OUTPUT=1이면 기록할 때 마스킹해야 한다. 그래서 uvicorn으로 바로 띄운 경우에도 여기서 설치한다.
    # 설치하지 못하면 서버를 띄우지 않는다
    install_redaction_if_requested()
    root = logging.getLogger("sbmig")
    if not any(not isinstance(h, logging.FileHandler) for h in root.handlers):
        h = logging.StreamHandler()
        h.setLevel(logging.INFO)
        from sbmig.core.stage import stage_formatter
        h.setFormatter(stage_formatter("%(asctime)s %(levelname)-7s [%(stage)s] %(name)s: %(message)s", datefmt=None))
        root.addHandler(h)
        if root.level == logging.NOTSET or root.level > logging.INFO:
            root.setLevel(logging.INFO)
        root.propagate = False


def _check_id(run_id: str) -> str:
    """URL의 실행 ID가 ``RUN_ID_RE`` 형식인지 검사하고 그대로 반환한다.
    형식이 틀리면 HTTPException(400)을 던진다. ``..`` 등으로 출력 폴더 밖을 가리키지 못하게 하기 위해서다."""
    if not RUN_ID_RE.match(run_id):
        raise HTTPException(400, "bad run id")
    return run_id


def _sse(event: str, data: Any) -> bytes:
    """SSE 이벤트 하나(``event:`` + ``data:`` JSON + 빈 줄)를 바이트로 만든다.
    한글은 그대로 내보낸다(``ensure_ascii=False``). NaN이나 무한대는 브라우저가 읽을 수 있게 null로 쓴다."""
    return f"event: {event}\ndata: {finite_dumps(data, ensure_ascii=False, default=str)}\n\n".encode()


async def _stream(events: Iterator[tuple[str, Any]]) -> AsyncIterator[bytes]:
    """블로킹되는 ``RunManager.events`` 생성기를 비동기 생성기로 감싼다. ``next()``는 작업 스레드에서 실행한다.
    브라우저 연결이 끊기면 생성기를 닫는다. 이때 ``next()``가 실행 중이면 그 스레드는 다음 이벤트가 올 때 끝난다."""
    try:
        while True:
            item = await anyio.to_thread.run_sync(next, events, _END)
            if item is _END:
                return
            yield _sse(*item)
    finally:
        close = getattr(events, "close", None)
        if callable(close):
            try:
                close()
            except ValueError:      # "generator already executing"이면 스레드가 next()를 실행 중이다. 곧 스스로 끝난다
                pass


# 업로드를 이 서버가 직접 실행하는데 git이 없을 때 시작 로그에 남기는 경고
NO_GIT_WARNING = ("web: this server runs uploads itself (%s mode) but no git is on PATH: no upload can run here; "
                  "the web image is made for Job dispatch mode (SBMIG_WEB_MODE=k8s-job)")


def warn_without_git(mode: str) -> None:
    """이 서버가 업로드를 직접 실행하는 방식인데 git이 없으면 경고 한 줄을 남긴다.
    서버는 그대로 뜬다. Job 방식이면 git을 찾지 않는다.

    The web image holds no git, JDK or Maven: only a server in k8s-job mode runs no pipeline itself. A server used
    only to look at finished runs must keep starting, so this is a WARNING line, never a refusal."""
    if mode == "k8s-job":
        return
    if shutil.which("git") is None:
        log.warning(NO_GIT_WARNING, mode)


def create_app(out_dir: Path, repo_root: Path = PACKAGE_ROOT, max_upload_mb: int | None = None,
               token: str | None = None, default_configs: list[str] | None = None,
               open_network: bool | None = None, mode: str | None = None, job_client: Any = None,
               max_parallel: int | None = None, sso_transport: Any = None, registrants: Any = None) -> FastAPI:
    """웹 앱을 만든다. 실행 관리자, 업로드 상한, 토큰, 라우트, 정적 파일, 시작과 종료 처리를 구성한다.
    - 인자가 None이면 환경 변수를 쓴다. ``token``은 ``SBMIG_WEB_TOKEN``, ``open_network``는 ``SBMIG_WEB_OPEN``이다
    - ``default_configs``는 ``SBMIG_WEB_CONFIGS``, ``max_parallel``은 ``SBMIG_JOB_MAX_PARALLEL``이다
    - 토큰 없이 열린 모드로 시작하면 WARNING을 한 번 남긴다
    - ``SBMIG_SSO_*``로 SSO를 켜면 SSO 로그인만 접근을 허용한다. 설정이 틀리면 SsoConfigError를 던진다
    - ``sso_transport``는 테스트가 SSO 서버 대신 넣는 httpx 전송이다
    - ``SBMIG_WEBDB_HOST``가 있으면 등록자 기록을 켠다. 로그인한 사람은 자기가 등록한 실행만 본다
    - ``registrants``는 테스트가 넣는 등록자 기록이다. SSO 없이 켜면 RegistrantsConfigError를 던진다"""
    load_dotenv_files()        # 서버 시작 변수(SBMIG_MAX_UPLOAD_MB 등)는 .env에 있어도 된다. 셸 값이 우선한다
    # SSO 설정은 실행 관리자를 만들기 전에 검사한다. 틀리면 서버를 띄우지 않는다
    sso_settings = SsoSettings.from_env()
    # 등록자 기록 설정도 먼저 검사한다. 로그인한 사람이 없으면 등록자를 알 수 없으므로 SSO 없이는 켤 수 없다
    store = registrants
    if store is None:
        reg_settings = RegistrantSettings.from_env()
        store = Registrants(reg_settings) if reg_settings is not None else None
    if store is not None and sso_settings is None:
        raise registry.sign_on_required()
    if default_configs is None:
        default_configs = [c.strip() for c in os.environ.get(CONFIGS_ENV, "").split(",") if c.strip()]
    mgr = RunManager(Path(out_dir), Path(repo_root), default_configs=default_configs, mode=mode, job_client=job_client,
                     max_parallel=max_parallel)
    warn_without_git(mgr.effective_mode)
    # 취약점 조치는 이관과 같은 기본 설정을 쓴다. in-process에서만 이 프로세스의 작업 스레드로 실행한다.
    # Job 모드에서는 빌드 파드가 실행한 결과를 보여 주고 재개 요청만 받는다
    from sbmig.remediations.api import create_router as create_remediation_router
    from sbmig.remediations.service import RemediationManager
    rem_mgr = RemediationManager(Path(out_dir), Path(repo_root), default_configs=mgr.default_configs,
                                 mode=mgr.effective_mode, run_manager=mgr)
    max_upload = resolve_max_upload(max_upload_mb)       # 바이트, 0이면 상한 없음
    token = (token if token is not None else os.environ.get(TOKEN_ENV, "")).strip() or None
    open_network = open_network_requested() if open_network is None else bool(open_network)
    sso_client = SsoClient(sso_settings, transport=sso_transport) if sso_settings is not None else None
    # SSO를 켜면 토큰과 열린 모드는 접근에 쓰지 않는다. 설정되어 있으면 시작 로그에 한 줄 남긴다
    sso_token_or_open = [n for n, on in ((TOKEN_ENV, bool(token)), (OPEN_ENV, bool(open_network))) if on]
    if sso_settings is not None:
        access = "access by company SSO sign-on (SBMIG_SSO_*)"
    elif token:
        access = f"access token required ({TOKEN_ENV})"
    elif open_network:
        access = f"no token, open to every client ({OPEN_ENV}: trusted intranet only)"
    else:
        access = "no token: loopback clients only"

    # SSE 스트림마다 스레드를 하나 쓴다. 그래서 시작할 때 스레드 한도를 늘린다.
    # 종료할 때는 이관에 중지를 요청하고 남은 Maven, OpenRewrite 프로세스를 강제 종료한다
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        _ensure_console_logging()
        limiter = anyio.to_thread.current_default_thread_limiter()   # SSE 스트림마다 이 스레드를 하나 잡는다
        limiter.total_tokens = max(limiter.total_tokens, THREAD_POOL_SIZE)
        log.info("sbmig web UI ready (runs under %s, configs from %s/config, default configs %s, upload limit %s, %s, mode %s%s)",
                 mgr.out_dir, mgr.repo_root, ",".join(mgr.default_configs()) or "- (default.yml only)",
                 describe_max_upload(max_upload), access, mgr.effective_mode,
                 f" — job template {mgr.job_template}" if mgr.effective_mode in ("k8s-job", "local-job") else "")
        if sso_settings is not None:
            log.info("sso sign-on on: %s", sso_settings.describe())
            if sso_token_or_open:
                log.info("sso sign-on is the only way in: %s not used for access while SBMIG_SSO_* is set",
                         " / ".join(sso_token_or_open))
        elif open_network and not token:
            log.warning("sbmig web UI is open to the network WITHOUT a token (%s): anyone who reaches it can download "
                        "result.zip (company source) and upload poms whose plugins Maven runs here — trusted intranet only",
                        OPEN_ENV)
        if store is not None:
            await _start_registry()
        yield
        if sso_client is not None:
            await sso_client.aclose()
        if store is not None:
            await run_in_threadpool(store.close)
        # 조치를 먼저 정리한다. 뒤의 RunManager.shutdown이 남은 Maven을 종료하기 때문이다
        log.info("remediations shut down: %s", rem_mgr.shutdown())
        info = mgr.shutdown()
        log.info("sbmig web UI shut down: %s", info)

    async def _start_registry() -> None:
        # 시작할 때 접속해 본다. 데이터베이스가 아직 뜨는 중이면 START_WAIT_S초까지 기다린다
        # 닿지 않아도 서버는 뜨고, 등록자 기록이 필요한 요청만 거부한다
        # 기다리는 일은 작업 스레드에서 하므로 이벤트 루프를 막지 않는다
        # 시작 줄에는 호스트, 포트, 데이터베이스, 계정만 남긴다. 비밀번호는 describe에 없다
        settings_obj = getattr(store, "_settings", None)
        what = settings_obj.describe() if isinstance(settings_obj, RegistrantSettings) else type(store).__name__
        log.info("registrants: registry on (%s, person = answer item %d)", what, sso_settings.person_item)
        try:
            ready = await run_in_threadpool(store.start, registry.START_WAIT_S)
        except Exception as e:  # noqa: BLE001 - start는 예외를 던지지 않는다. 던져도 서버는 띄우고 요청만 거부한다
            ready, why = False, type(e).__name__
        else:
            why = "the registrants WARNING above names the exception class and the SQLSTATE"
        if ready:
            log.info("registrants: ready")
        else:
            log.warning("registrants: not reachable at start (%s): requests that need it are refused until it "
                        "answers", why)

    app = FastAPI(title="sbmig", summary="JDK 21 + Spring Boot 4.1 migration agent — web UI", lifespan=lifespan)
    app.state.manager = mgr
    app.state.remediations = rem_mgr
    app.state.max_upload_bytes = max_upload
    app.state.token_required = bool(token)
    app.state.open_network = bool(open_network and not token)
    app.state.sso = None
    app.state.registrants = store
    if sso_settings is None:
        app.add_middleware(TokenGuard, token=token, open_network=open_network)
    else:
        # SSO가 유일한 출입구다. 토큰 검사는 끄고 다른 사이트 요청 거부만 남긴다.
        # 나중에 추가한 미들웨어가 바깥에 놓이므로 SsoGuard가 먼저 요청을 받는다
        app.state.token_required = False
        app.state.open_network = False
        app.add_middleware(TokenGuard, token=None, open_network=True)
        if store is not None:
            # 등록자 검사는 SsoGuard 바로 안쪽에 둔다. 남의 실행 주소는 다른 어떤 처리보다 먼저 같은 404로 답한다
            from sbmig.remediations.service import BadRemediationId

            from .registrant_guard import RegistrantGuard

            def _remediation_key(rid: str) -> str | None:
                # 이관에 이어서 실행한 조치는 그 실행 id로, 단독 조치는 rem: 접두사를 붙여 찾는다
                try:
                    return rid if rem_mgr.is_chained(rid) else remediation_key(rid)
                except BadRemediationId:
                    return None

            app.add_middleware(RegistrantGuard, registrants=store, remediation_key=_remediation_key)
        app.state.sso = SsoChecker(sso_settings, sso_client, with_person=store is not None)
        app.add_middleware(SsoGuard, settings=sso_settings, checker=app.state.sso, page_paths=PAGE_PATHS,
                           person_required=store is not None)
        install_access_log_filter()
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(create_remediation_router(rem_mgr))
    # 관리자 페이지(프로젝트별 토큰 사용량, 로그 ZIP)는 사이트 토큰 검사 뒤에서 자기 로그인을 한 번 더 요구한다
    from .admin import AdminAuth, create_admin_router
    app.state.admin_auth = AdminAuth()
    app.include_router(create_admin_router(mgr, app.state.admin_auth))
    # 코드 변경 화면은 빌드 파드가 남긴 codediff/ 산출물과 result.zip만 읽는다
    from .codediff import create_codediff_router
    app.include_router(create_codediff_router(mgr))

    def static_page(name: str):
        # 정적 파일 위치는 요청할 때 읽는다(테스트가 STATIC_DIR을 바꿀 수 있다)
        path = STATIC_DIR / name
        if not path.is_file():
            return PlainTextResponse(f"page not installed: sbmig/web/static/{name} is missing in this image", status_code=404)
        return FileResponse(path, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def page():
        return static_page(MAIN_PAGE)

    @app.get("/classic", include_in_schema=False)
    def classic_page():
        return static_page(CLASSIC_PAGE)

    @app.get("/admin", include_in_schema=False)
    def admin_page():
        # 정적 파일 위치는 요청할 때 읽는다(테스트가 STATIC_DIR을 바꿀 수 있다)
        path = STATIC_DIR / ADMIN_PAGE
        if not path.is_file():
            return PlainTextResponse(f"admin page not installed: sbmig/web/static/{ADMIN_PAGE} is missing in this "
                                     f"image", status_code=404)
        return FileResponse(path, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

    # 이름은 요청한 본인에게만 보낸다. SSO를 켜지 않았으면 언제나 빈 문자열이다
    @app.get("/api/me")
    def me(request: Request) -> JSONResponse:
        return JSONResponse({"name": request.scope.get(NAME_SCOPE_KEY) or ""}, headers={"Cache-Control": "no-store"})

    # 업로드하기 전에 사내 프레임워크 프로젝트인지 확인한다. 실행은 만들지 않고 받은 내용은 메모리에서만 읽는다
    @app.post("/api/inspect")
    async def inspect_upload(request: Request) -> JSONResponse:
        no_store = {"Cache-Control": "no-store"}
        try:
            length = request.headers.get("content-length", "")
            if length.isdigit() and int(length) > INSPECT_MAX_BODY:
                raise too_large_body()
            body = bytearray()
            async for chunk in request.stream():
                body += chunk
                if len(body) > INSPECT_MAX_BODY:
                    raise too_large_body()
            found = await run_in_threadpool(check_upload, bytes(body), mgr)
        except InspectError as e:
            return JSONResponse({"error": str(e), "message_ko": e.message_ko}, status_code=400, headers=no_store)
        return JSONResponse({"framework": found}, headers=no_store)

    @app.get("/api/configs")
    def configs() -> dict:
        return {"configs": mgr.configs(), "default": mgr.default_configs(), "repo_root": str(mgr.repo_root),
                "out_dir": str(mgr.out_dir), "max_upload_mb": max_upload // (1024 * 1024),      # 0이면 상한 없음
                "max_parallel": mgr.max_parallel,
                # 기본 설정이 사내 프레임워크를 지정하면 화면이 업로드 전에 줄인 범위를 알린다
                "framework": mgr.framework_info(),
                # 화면 맨 아래에 어느 빌드가 실행 중인지 보여 준다
                "build": build_info(),
                # 화면 왼쪽 위의 제품 이름과 그 아래 글자
                "brand": brand_info()}

    # 실행 목록과 함께 동시 실행 현황을 반환한다. 화면이 슬롯 부족 알림과 대기 순번을 보여 줄 때 쓴다
    @app.get("/api/runs")
    def runs(request: Request, days: str | None = None, keep: str | None = None) -> Any:
        # 최근 며칠 안의 실행만 보낸다. 음이 아닌 정수만 받는다. 0이나 생략이면 전체를 보낸다
        n = 0
        if days is not None:
            if not re.fullmatch(r"\d{1,6}", days):
                return JSONResponse({"error": "days must be a non-negative integer (0 = all)"}, status_code=400)
            n = int(days)
        if keep is not None and not RUN_ID_RE.match(keep):
            return JSONResponse({"error": "bad run id in keep"}, status_code=400)
        if store is None:
            return {**mgr.list_recent(n, keep), "parallel": mgr.parallel()}
        # 등록자 기록을 켜면 로그인한 사람이 등록한 실행만 본다. 남의 실행은 상태도 읽지 않는다
        person = request.scope.get(PERSON_SCOPE_KEY)
        if not person:
            return _no_person()
        try:
            keys = store.keys_of(person)
        except RegistryUnavailable:
            return _registry_unavailable()
        only = frozenset(k for k in keys if not k.startswith(REMEDIATION_PREFIX))
        return {**mgr.list_recent(n, keep if keep in only else None, only=only), "parallel": mgr.parallel(),
                "person": person}

    @app.get("/api/threads", response_class=PlainTextResponse)
    def threads() -> Any:
        """모든 스레드의 스택을 문자열로 반환하고 ``<out>/threads-<ts>.txt``에도 기록한다.
        Windows에는 SIGUSR1이 없다. 그래서 멈춘 위치를 확인할 때 쓴다.
        등록자 기록을 켜면 내주지 않는다. 스레드 이름에 모든 사람의 실행 id가 들어 있기 때문이다."""
        if store is not None:
            return JSONResponse({"error": THREADS_REFUSED}, status_code=403, headers={"Cache-Control": "no-store"})
        from sbmig.core.diag import dump_threads, thread_dump_text
        p = dump_threads(mgr.out_dir)
        return (f"# written to {p}\n" if p else "") + thread_dump_text()

    @app.post("/api/runs", status_code=202)
    async def start(request: Request, name: str = "project.zip", configs: str | None = None,
                    stop_after: str | None = None, llm_provider: str | None = None,
                    flow: str | None = None, project: str | None = None,
                    framework_mode: str | None = None) -> JSONResponse:
        def too_large() -> JSONResponse:
            return JSONResponse({"error": f"zip too large (max {describe_max_upload(max_upload)})"}, status_code=413)

        # 실행 방식은 본문을 받기 전에 확인한다. 잘못된 값으로 1 GB를 다 받은 뒤에 거절하지 않기 위해서다
        try:
            flow = check_flow(flow)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        # 프로젝트명도 본문을 받기 전에 확인한다. 거절 문장은 화면이 입력란 옆에 그대로 보여 준다
        try:
            project = check_project(project)
        except ProjectNameError as e:
            return JSONResponse({"error": str(e), "message_ko": e.message_ko}, status_code=400)
        # 프레임워크 프로젝트의 처리 방법도 본문을 받기 전에 확인한다. 고른 방법을 쓸 수 없는 서버면 여기서 거절한다
        fw_problem = await run_in_threadpool(mgr.framework_mode_problem, framework_mode, flow,
                                             None if configs is None else [c for c in configs.split(",") if c])
        if fw_problem is not None:
            return JSONResponse({"error": str(fw_problem), "message_ko": fw_problem.message_ko,
                                 "field": "framework_mode"}, status_code=400)
        # 등록자 기록을 켜면 본문을 받기 전에 데이터베이스를 쓸 수 있는지 확인한다. 등록자를 기록하지 못할 업로드는 받지 않는다
        on_claim = None
        claimed: list[str] = []           # 등록자를 적으려고 한 실행 id. 시작하지 못하면 그 기록을 지운다
        started = False
        if store is not None:
            person = request.scope.get(PERSON_SCOPE_KEY)
            if not person:
                return _no_person()
            try:
                await run_in_threadpool(store.ping)
            except RegistryUnavailable:
                return _registry_unavailable()

            def on_claim(run_id: str, _person: str = person) -> None:
                # 실행 id를 차지한 바로 뒤, 실행을 시작하기 전에 등록자를 적는다. 실패하면 실행 폴더가 지워진다
                claimed.append(run_id)
                store.record(run_id, _person)
        length = request.headers.get("content-length")
        if max_upload and length and length.isdigit() and int(length) > max_upload:
            return too_large()
        # 출력 볼륨의 여유 공간이 fleet.min_free_gb보다 작으면 본문을 받기 전에 거절한다(507)
        no_space = await run_in_threadpool(mgr.free_space_problem,
                                           None if configs is None else [c for c in configs.split(",") if c])
        if no_space:
            log.warning("upload refused: %s", no_space)
            return JSONResponse({"error": no_space}, status_code=507)
        # zip을 메모리에 올리지 않고 ``_uploads/.incoming-*.part``에 스트리밍으로 기록한다. 1 GB 가까운 파일도 온다
        # 조각마다 크기 상한과 zip 서명(PK)을 확인한다. 거부된 업로드 파일은 마지막에 지운다
        tmp = mgr.incoming_path()
        size, head = 0, b""
        try:
            async with await anyio.open_file(tmp, "wb") as f:
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    if len(head) < 2:
                        head = (head + chunk)[:2]
                        if len(head) == 2 and head != b"PK":
                            return JSONResponse({"error": "body is not a zip file"}, status_code=400)
                    size += len(chunk)
                    if max_upload and size > max_upload:
                        return too_large()
                    await f.write(chunk)
            if size == 0:
                return JSONResponse({"error": "zip body required"}, status_code=400)
            if head != b"PK":
                return JSONResponse({"error": "body is not a zip file"}, status_code=400)
            # configs를 주지 않으면 서버 기본값을, 빈 값을 주면 default.yml만 쓴다
            cfgs = mgr.default_configs() if configs is None else [c for c in configs.split(",") if c]
            # 설정 읽기, zip 풀기, 오케스트레이터 생성은 블로킹 작업이라 스레드풀에서 실행한다. 잘못된 요청은 400이다
            claim = {} if on_claim is None else {"on_claim": on_claim}
            try:
                rid = await run_in_threadpool(lambda: mgr.start_file(tmp, name, cfgs, stop_after or None,
                                                                     llm_provider or None, flow, project,
                                                                     framework_mode=framework_mode, **claim))
                started = True
            except RegistryUnavailable:
                return _registry_unavailable()
            except FrameworkModeError as e:
                return JSONResponse({"error": str(e), "message_ko": e.message_ko, "field": "framework_mode"},
                                    status_code=400)
            except (ValueError, OSError, zipfile.BadZipFile) as e:
                return JSONResponse({"error": str(e)}, status_code=400)
            return FiniteJSONResponse({"run_id": rid, "status": mgr.status(rid)}, status_code=202)
        finally:
            tmp.unlink(missing_ok=True)        # start_file이 실행 id 아래로 옮겼으면 이미 없다
            if claimed and not started:
                await run_in_threadpool(_forget_unstarted, claimed[-1])

    def _forget_unstarted(run_id: str) -> None:
        """등록자를 적은 뒤 시작하지 못한 실행의 기록을 지운다. 실행 폴더가 남아 있으면 지우지 않는다.

        Best effort: a failure is a DEBUG line with the run id and the exception class only. A row whose folder still
        exists is kept, so a run can never go on without its registrant."""
        try:
            if (Path(mgr.out_dir) / run_id).exists():
                return
            store.forget(run_id)
        except Exception as e:  # noqa: BLE001 - 지우지 못해도 업로드의 답은 바뀌지 않는다
            log.debug("registrants: the row of the unstarted run %s was not removed (%s)", run_id, type(e).__name__)

    @app.get("/api/runs/{run_id}")
    def status(run_id: str) -> JSONResponse:
        st = mgr.status(_check_id(run_id))
        # report.json의 NaN이나 무한대는 실행 목록처럼 null로 보낸다
        return FiniteJSONResponse(st, status_code=200 if st["exists"] else 404)

    @app.get("/api/runs/{run_id}/events")
    def events(run_id: str):
        if not mgr.status(_check_id(run_id))["exists"]:
            return JSONResponse({"error": "unknown run"}, status_code=404)
        # X-Accel-Buffering: no를 붙인다. 앞단 프록시(nginx 등)가 이벤트를 모았다가 한꺼번에 보내면 안 된다
        return StreamingResponse(_stream(mgr.events(run_id)), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    # 중지는 그래프 노드 사이에서만 적용된다. 진행 중인 Maven 빌드나 LLM 호출은 끊기지 않는다
    @app.post("/api/runs/{run_id}/stop")
    def stop(run_id: str) -> dict:
        return {"stopped": mgr.stop(_check_id(run_id))}

    @app.get("/api/runs/{run_id}/files/{name}")
    def files(run_id: str, name: str, download: str | None = None):
        # SERVED_FILES에 있는 이름만 내려준다(경로 조작 방지). zip, csv, jsonl은 첨부 파일로 내려준다
        if name not in SERVED_FILES:
            return JSONResponse({"error": "unknown file"}, status_code=404)
        # 마지막 마스킹이 남은 실행은 sbmig.log와 journal.jsonl만 내준다. 나머지는 409다
        # 두 파일은 기록할 때 마스킹된다
        rid = _check_id(run_id)
        if mgr.file_withheld(rid, name):
            return JSONResponse({"error": f"{name} is available once the run has finished (its outputs are redacted "
                                          f"at the end of the run)"}, status_code=409)
        path = mgr.run_dir(rid) / name
        if not path.is_file():
            return JSONResponse({"error": f"{name} not found"}, status_code=404)
        attach = download is not None or name.endswith((".zip", ".csv", ".jsonl"))
        # 변환된 프로젝트 ZIP은 <프로젝트명>-migration.zip으로 받게 한다. 실행 폴더 안의 이름은 그대로다
        shown = (zip_download_name(rid, "migration", mgr.project_name(rid)) if name == "result.zip"
                 else DOWNLOAD_NAMES.get(name, name))
        return FileResponse(path, media_type=SERVED_FILES[name], headers={"Cache-Control": "no-store"},
                            filename=shown if attach else None,
                            content_disposition_type="attachment" if attach else "inline")

    def _no_person() -> JSONResponse:
        from .registrant_guard import no_person
        return no_person()

    def _registry_unavailable() -> JSONResponse:
        from .registrant_guard import registry_unavailable
        return registry_unavailable()

    @app.exception_handler(HTTPException)
    async def _http_error(_: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    return app


# ``uvicorn sbmig.web.app:app``이 쓰는 앱 객체는 처음 접근할 때 만든다(PEP 562 ``__getattr__``).
# import할 때 기본 경로로 앱을 만들지 않는다. 그러면 ``sbmig serve``가 자기 인자로 create_app을 호출하기 전에
# 시작 검증이 먼저 실패한다
_module_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    """모듈 속성 ``sbmig.web.app.app``을 요청받으면 uvicorn용 앱을 처음 한 번 만들어 반환한다.
    다른 이름은 AttributeError를 던진다."""
    global _module_app
    if name != "app":
        raise AttributeError(name)
    if _module_app is None:
        load_dotenv_files()        # uvicorn으로 바로 띄울 때도 SBMIG_WEB_OUT, SBMIG_WEB_REPO_ROOT를 .env에서 읽는다
        _module_app = create_app(Path(os.environ.get("SBMIG_WEB_OUT", "out/web")),
                                 Path(os.environ.get("SBMIG_WEB_REPO_ROOT", str(PACKAGE_ROOT))))
    return _module_app
