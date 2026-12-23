"""회사 SSO에 로그인한 사람만 웹 화면과 API를 쓰게 하는 모듈.

SSO is ON when any of `SBMIG_SSO_BASE_URL`, `SBMIG_SSO_VALID_PATH`, `SBMIG_SSO_LOGIN_PATH`, `SBMIG_SSO_REDIRECT_URL` is
non-empty (`SsoSettings.from_env`); ON but incomplete, a `CHANGE_ME` left, or a non-http(s) URL raises `SsoConfigError`
(`SSO_CONFIG_INVALID: ...`, one sentence naming the keys, never a value), and the web server does not start.

Pieces:
* `SsoClient`: the server-to-server calls. `_post(path, sid)` is shared by `valid_check` (validcheck) and `login_check`
  (logincheck): POST `base_url + path`, headers `Content-Type: application/x-www-form-urlencoded` and
  `Cookie: <key>=<sid>`, `httpx.Timeout(connect=2, read=4, write=4, pool=2)`, no redirects, body read capped at 64 KiB,
  TLS always verified (CA bundle `SBMIG_SSO_CA_FILE`, else `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`, `SSL_CERT_FILE`), env
  proxies as httpx does, a cookie jar that keeps nothing (an answer's Set-Cookie never reaches the next user's call).
* `judge(answer)`: valid only for status 200 + a first comma field (BOM / spaces stripped) that is non-empty, not the
  reject word (case-insensitive) and not markup (`<`); the reject word = invalid; anything else = unavailable.
* `SsoChecker`: verdicts cached by sha256(sid) (valid `RECHECK_SECONDS`, invalid min(recheck, 10), unavailable never, at
  most 10,000), one remote call per sid in flight, and the negative control: before the first positive verdict is
  trusted, validcheck is asked about a random value; unless that answer is "invalid", the endpoint cannot tell sessions
  apart and every verdict is unavailable until a later control passes (retried at most every 30 s).
  `SBMIG_SSO_SELF_CHECK=0` switches the control off.
* `SsoGuard`: pure ASGI middleware, outermost (added after `TokenGuard`). `/valid` (GET / POST) is handled here and
  never reaches the app or the cross-site check (session: the SSO cookie, else the first form field, else the first
  query parameter named `SBMIG_SSO_TOKEN_FIELD`, default the cookie key; a body that is not a form, over 64 KiB or not
  UTF-8 counts as no form, and the `sso return:` line says `content_type=<form|other|none>`); other requests need a valid SSO cookie or our `sbmig_sso` cookie.
  Redirect targets are only the configured login address and `/?sso=ok`.
* User line: for a final verdict valid, `SsoChecker` writes the comma items of the validcheck answer after the
  verdict item as one `sso user: ...` line, once per session value per process. `SBMIG_SSO_USER_FIELDS` unset or empty:
  every item (at most 32) labelled by its index (`all_user_info`); `<index>=<label>,...`: only the named items
  (`user_info`); `off`: no line, no extra decode. The answer is read as UTF-8, else the declared charset unless a
  single-byte default, else CP949. An item that is well-formed percent-encoding is decoded once (bytes as UTF-8, else
  CP949, else left as it arrived) before the cleaning; a value holding the sid, raw or decoded, reads `(session value)`.
* Person (v2.1z-ei, only when the registry of registrants is on: `SsoGuard(person_required=True)` and
  `SsoChecker(with_person=True)`): answer item `SBMIG_SSO_PERSON_ITEM` (default 1, counted after the verdict item)
  decoded like `_answer_items` and judged by `registrants.clean_person` (`person_of_answer`) is kept with the cached
  verdict and put into `scope["sbmig.person"]` before the app is called; a valid session without a usable person is
  refused (API 403 `{"error", "code": "no_person", "sso": true}`, page 403 in Korean) with one WARNING per session
  holding the shape only. With `person_required` false nothing of this runs.
* Name (v2.1z-fe, `GET /api/me`): answer item `SBMIG_SSO_NAME_ITEM` (no default; a placeholder or a bad value = no name and
  one WARNING naming the key, never a refused start) read by `name_of_answer`, kept with the cached verdict and put into
  `scope["sbmig.name"]`, with or without the registry. Nothing here logs it; the `sso user:` line above is the one
  place that may show it.

The session value (sid) never appears in a log line, an exception text, a page, a redirect URL or a response body: log
lines carry names, counts and verdicts, plus the answer items of the `sso user:` line (`SBMIG_SSO_USER_FIELDS=off`
switches it off). `install_access_log_filter` hides the query string of `/valid` in uvicorn's
access log for the same reason.
"""
from __future__ import annotations

import asyncio
import codecs
import hashlib
import http.cookiejar
import logging
import os
import re
import secrets
import socket
import ssl
import time
import unicodedata
from collections import OrderedDict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote, unquote_to_bytes, urlencode, urlsplit

import httpx
from starlette.requests import HTTPConnection, Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from .registrants import NO_PERSON_CODE, NO_PERSON_ERROR, PERSON_MAX, PERSON_SCOPE_KEY, clean_person

log = logging.getLogger("sbmig.web.sso")

BASE_URL_ENV = "SBMIG_SSO_BASE_URL"
VALID_PATH_ENV = "SBMIG_SSO_VALID_PATH"
LOGIN_PATH_ENV = "SBMIG_SSO_LOGIN_PATH"
REDIRECT_URL_ENV = "SBMIG_SSO_REDIRECT_URL"
COOKIE_ENV = "SBMIG_SSO_COOKIE"
RETURN_URL_ENV = "SBMIG_SSO_RETURN_URL"
REDIR_PARAM_ENV = "SBMIG_SSO_REDIR_PARAM"
REJECT_WORD_ENV = "SBMIG_SSO_REJECT_WORD"
RECHECK_ENV = "SBMIG_SSO_RECHECK_SECONDS"
SELF_CHECK_ENV = "SBMIG_SSO_SELF_CHECK"
CA_FILE_ENV = "SBMIG_SSO_CA_FILE"
TOKEN_FIELD_ENV = "SBMIG_SSO_TOKEN_FIELD"   # /valid에서 세션 값을 싣는 폼 필드와 쿼리 파라미터 이름. 없으면 쿠키 이름
USER_FIELDS_ENV = "SBMIG_SSO_USER_FIELDS"   # 로그에 남길 validcheck 답 항목. 없으면 모두, `<번호>=<이름>` 목록이면 그 항목만, off면 남기지 않는다
PERSON_ITEM_ENV = "SBMIG_SSO_PERSON_ITEM"   # validcheck 답에서 로그인한 사람의 id가 있는 항목 번호. 결과 항목 다음부터 1로 센다
NAME_ITEM_ENV = "SBMIG_SSO_NAME_ITEM"       # validcheck 답에서 화면 인사말에 쓸 이름이 있는 항목 번호. 없으면 이름을 쓰지 않는다
# 이 중 하나라도 값이 있으면 SSO를 켠 것으로 본다
SWITCH_ENVS = (BASE_URL_ENV, VALID_PATH_ENV, LOGIN_PATH_ENV, REDIRECT_URL_ENV)
ALL_ENVS = (BASE_URL_ENV, VALID_PATH_ENV, LOGIN_PATH_ENV, REDIRECT_URL_ENV, COOKIE_ENV, RETURN_URL_ENV,
            REDIR_PARAM_ENV, REJECT_WORD_ENV, RECHECK_ENV, SELF_CHECK_ENV, CA_FILE_ENV, TOKEN_FIELD_ENV,
            USER_FIELDS_ENV, PERSON_ITEM_ENV, NAME_ITEM_ENV)
URL_ENVS = (BASE_URL_ENV, REDIRECT_URL_ENV, RETURN_URL_ENV)
# 서버가 쓰는 CA 묶음을 찾는 순서. requests가 읽는 두 변수도 따른다
CA_ENVS = (CA_FILE_ENV, "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE")

CONFIG_ERROR = "SSO_CONFIG_INVALID"       # 시작을 거부할 때 메시지 앞에 붙인다. 운영자가 로그에서 이 값으로 찾는다
DEFAULT_REDIR_PARAM = "redir_url"
DEFAULT_REJECT_WORD = "Unauthenticated"
DEFAULT_RECHECK_S = 60
VALID_PATH = "/valid"                     # SSO가 로그인 뒤 브라우저를 돌려보내는 우리 주소
OWN_COOKIE = "sbmig_sso"                  # 세션 값이 쿠키가 아니라 폼이나 쿼리로 왔을 때 우리가 남기는 쿠키
OK_TARGET = "/?sso=ok"
TIMEOUT = httpx.Timeout(connect=2.0, read=4.0, write=4.0, pool=2.0)
MAX_BODY = 64 * 1024                      # SSO 응답과 /valid 폼 본문을 이만큼까지만 읽는다
MAX_SID = 4096
CACHE_MAX = 10_000
INVALID_TTL_MAX_S = 10
CONTROL_RETRY_S = 30.0
LOOP_WINDOW_S = 60.0
LOOP_LIMIT = 3                            # 같은 주소에서 60초 안에 이만큼 실패하면 SSO로 다시 보내지 않는다
LOOP_TABLE_MAX = 10_000
UNAVAILABLE_LOG_S = 30.0
MAX_LOGGED_NAMES = 20
MAX_NAME_LEN = 40
MAX_USER_FIELDS = 32
MAX_USER_INDEX = 99
DEFAULT_PERSON_ITEM = 1
NAME_SCOPE_KEY = "sbmig.name"             # 로그인한 사람의 이름을 요청 scope에 넣을 때 쓰는 키
NAME_MAX = 40                             # 화면에 보여 줄 이름의 최대 글자 수. 넘으면 자른다
MAX_USER_VALUE = 120                      # 로그 줄에 남기는 항목 값의 최대 글자 수. 넘으면 자르고 …를 붙인다
USER_FIELDS_RULE = ("not `off` and not a list of <index>=<label>: index 1 to 99, label of [A-Za-z0-9_.-] 1 to 40 characters, "
                    "no index or label twice, at most 32")

VALID, INVALID, UNAVAILABLE = "valid", "invalid", "unavailable"

_SID_RE = re.compile(rf"[\x21\x23-\x2B\x2D-\x3A\x3C-\x5B\x5D-\x7E]{{1,{MAX_SID}}}")   # RFC 6265 cookie-octet
_TOKEN_RE = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,256}")                         # RFC 7230 token (쿠키 이름)
_FIELD_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")                                     # /valid 폼 필드 이름
_HOST_RE = re.compile(r"[A-Za-z0-9.:\-\[\]]{1,255}")
_NAME_SAFE = re.compile(r"[^A-Za-z0-9_.-]")
_LABEL_RE = re.compile(r"[A-Za-z0-9_.-]{1,40}")
_INDEX_RE = re.compile(r"[0-9]{1,2}")
_NAME_LABEL = re.compile(r"[A-Za-z0-9_.-]{1,40}\s*=")   # 이름 앞에 붙어 오는 `항목이름=`
_PCT_MALFORMED = re.compile(r"%(?![0-9A-Fa-f]{2})")   # 뒤에 16진수 두 자리가 없는 %
SID_MASK = "(session value)"
# 로그 한 줄을 깨거나 숨은 문자를 넣을 수 있는 문자 종류. 모두 ?로 바꾼다
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"})
# 서블릿 컨테이너가 스스로 붙이는 1바이트 charset. 어떤 바이트든 읽혀서 한글이 깨지므로 선언되어 있어도 쓰지 않는다
SINGLE_BYTE_DEFAULTS = frozenset({"iso8859-1", "ascii", "cp1252"})


class SsoConfigError(ValueError):
    """SSO 설정이 켜져 있는데 빠졌거나 틀린 값이 있을 때 던지는 예외. 메시지에는 키 이름만 있고 값은 없다."""


def valid_sid(value: str | None) -> bool:
    """세션 값으로 쓸 수 있는지 확인한다. 쿠키에 쓸 수 있는 문자만 있고 길이가 1~4096자여야 한다."""
    return bool(value) and _SID_RE.fullmatch(value) is not None


def _env(environ: Mapping[str, str], name: str) -> str:
    """환경 변수 값을 앞뒤 공백 없이 반환한다. 값이 없거나 공백뿐이면 빈 문자열이고, 설정하지 않은 것으로 본다."""
    return (environ.get(name) or "").strip()


def parse_user_fields(value: str) -> tuple[tuple[int, str], ...] | None:
    """``SBMIG_SSO_USER_FIELDS`` 값을 (번호, 이름) 목록으로 읽는다. 규칙에 맞지 않으면 None을 반환한다.
    - 항목은 쉼표로 나누고 `<번호>=<이름>` 모양이다. 앞뒤 공백과 빈 항목은 무시한다
    - 번호는 1~99, 이름은 `[A-Za-z0-9_.-]` 1~40자다
    - 같은 번호나 같은 이름(대소문자 무시)이 두 번 오거나 32개를 넘으면 틀린 값이다"""
    out: list[tuple[int, str]] = []
    labels: set[str] = set()
    for entry in value.split(","):
        entry = entry.strip()
        if not entry:
            continue
        index, sep, label = entry.partition("=")
        index, label = index.strip(), label.strip()
        if not sep or not _INDEX_RE.fullmatch(index) or not _LABEL_RE.fullmatch(label):
            return None
        n = int(index)
        if not 1 <= n <= MAX_USER_INDEX or n in {i for i, _ in out} or label.casefold() in labels:
            return None
        out.append((n, label))
        labels.add(label.casefold())
        if len(out) > MAX_USER_FIELDS:
            return None
    return tuple(out)


def _join(base: str, path: str) -> str:
    """기본 주소 뒤에 경로를 붙인다. 사이의 슬래시는 하나만 남긴다."""
    if not path:
        return base
    return base.rstrip("/") + "/" + path.lstrip("/")


@dataclass(frozen=True)
class SsoSettings:
    """환경 변수에서 읽은 SSO 설정. ``from_env``가 만든다.

    Values are never logged or printed; `describe()` names which are set."""

    base_url: str
    valid_path: str
    login_path: str
    redirect_url: str
    cookie: str
    return_url: str
    redir_param: str = DEFAULT_REDIR_PARAM
    reject_word: str = DEFAULT_REJECT_WORD
    recheck_seconds: int = DEFAULT_RECHECK_S
    self_check: bool = True
    ca_file: str | None = None
    token_field: str = ""
    ca_source: str = "default"
    user_fields: tuple[tuple[int, str], ...] = ()
    user_line_off: bool = False
    person_item: int = DEFAULT_PERSON_ITEM
    name_item: int | None = None              # None이면 이름을 꺼내지 않는다

    @staticmethod
    def enabled(environ: Mapping[str, str] | None = None) -> bool:
        """SSO를 켰는지 확인한다. 켜는 네 변수 중 하나라도 값이 있으면 참이다."""
        env = os.environ if environ is None else environ
        return any(_env(env, n) for n in SWITCH_ENVS)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> SsoSettings | None:
        """환경 변수에서 SSO 설정을 읽는다. SSO를 켜지 않았으면 None을 반환한다.
        켰는데 필수 값이 없거나, ``CHANGE_ME``가 남았거나, 주소가 http/https가 아니면 SsoConfigError를 던진다."""
        env = os.environ if environ is None else environ
        if not cls.enabled(env):
            return None
        v = {n: _env(env, n) for n in ALL_ENVS}
        missing = [n for n in (BASE_URL_ENV, VALID_PATH_ENV, COOKIE_ENV) if not v[n]]
        if not v[REDIRECT_URL_ENV] and not v[LOGIN_PATH_ENV]:
            missing.append(f"{REDIRECT_URL_ENV} (or {LOGIN_PATH_ENV})")
        # 이름 항목은 인사말에만 쓴다. 틀린 값이어도 서버를 띄우고 이름만 쓰지 않는다
        placeholder = [n for n in ALL_ENVS if n != NAME_ITEM_ENV and "CHANGE_ME" in v[n].upper()]
        bad_url = []
        for n in URL_ENVS:
            if v[n] and n not in placeholder:
                parts = urlsplit(v[n])
                if parts.scheme.lower() not in ("http", "https") or not parts.netloc or parts.fragment:
                    bad_url.append(n)
        bad: list[str] = []
        if v[COOKIE_ENV] and COOKIE_ENV not in placeholder and not _TOKEN_RE.fullmatch(v[COOKIE_ENV]):
            bad.append(f"{COOKIE_ENV} (not a cookie name)")
        if v[TOKEN_FIELD_ENV] and TOKEN_FIELD_ENV not in placeholder and not _FIELD_RE.fullmatch(v[TOKEN_FIELD_ENV]):
            bad.append(f"{TOKEN_FIELD_ENV} (not a field name of [A-Za-z0-9_.-], 1 to 64 characters)")
        if v[REDIR_PARAM_ENV] and not _TOKEN_RE.fullmatch(v[REDIR_PARAM_ENV]):
            bad.append(f"{REDIR_PARAM_ENV} (not a parameter name)")
        user_fields: tuple[tuple[int, str], ...] = ()
        user_line_off = v[USER_FIELDS_ENV].lower() == "off"
        if v[USER_FIELDS_ENV] and not user_line_off and USER_FIELDS_ENV not in placeholder:
            parsed = parse_user_fields(v[USER_FIELDS_ENV])
            if parsed is None:
                bad.append(f"{USER_FIELDS_ENV} ({USER_FIELDS_RULE})")
            else:
                user_fields = parsed
        recheck = DEFAULT_RECHECK_S
        if v[RECHECK_ENV]:
            if re.fullmatch(r"\d{1,6}", v[RECHECK_ENV]):
                recheck = int(v[RECHECK_ENV])
            else:
                bad.append(f"{RECHECK_ENV} (not a whole number of seconds)")
        person_item = DEFAULT_PERSON_ITEM
        if v[PERSON_ITEM_ENV] and PERSON_ITEM_ENV not in placeholder:
            if _INDEX_RE.fullmatch(v[PERSON_ITEM_ENV]) and 1 <= int(v[PERSON_ITEM_ENV]) <= MAX_USER_INDEX:
                person_item = int(v[PERSON_ITEM_ENV])
            else:
                bad.append(f"{PERSON_ITEM_ENV} (not a whole number from 1 to {MAX_USER_INDEX})")
        name_item = None
        if _INDEX_RE.fullmatch(v[NAME_ITEM_ENV]) and 1 <= int(v[NAME_ITEM_ENV]) <= MAX_USER_INDEX:
            name_item = int(v[NAME_ITEM_ENV])
        self_check = v[SELF_CHECK_ENV].lower() not in ("0", "false", "no", "off")
        ca_file, ca_source = None, "default"
        for n in CA_ENVS:
            path = _env(env, n)
            if not path:
                continue
            if os.path.isfile(path):
                ca_file, ca_source = path, n
                break
            if n == CA_FILE_ENV:
                bad.append(f"{CA_FILE_ENV} (no such file)")
                break
        problems = []
        if missing:
            problems.append("missing " + ", ".join(missing))
        if placeholder:
            problems.append("still CHANGE_ME in " + ", ".join(placeholder))
        if bad_url:
            problems.append("not an http(s) URL with a host and no #fragment in " + ", ".join(bad_url))
        if bad:
            problems.append("bad value in " + ", ".join(bad))
        if problems:
            on = [n for n in SWITCH_ENVS if v[n]]
            raise SsoConfigError(f"{CONFIG_ERROR}: SSO sign-on is switched on ({', '.join(on)} set) but "
                                 f"{'; '.join(problems)}: fill these keys, or remove every SBMIG_SSO_* line to switch "
                                 f"SSO off")
        if v[NAME_ITEM_ENV] and name_item is None:
            log.warning("sso: %s is not a whole number from 1 to %d: the page greets without a name", NAME_ITEM_ENV,
                        MAX_USER_INDEX)
        redirect = v[REDIRECT_URL_ENV] or _join(v[BASE_URL_ENV], v[LOGIN_PATH_ENV])
        return cls(base_url=v[BASE_URL_ENV], valid_path=v[VALID_PATH_ENV], login_path=v[LOGIN_PATH_ENV],
                   redirect_url=redirect, cookie=v[COOKIE_ENV], return_url=v[RETURN_URL_ENV],
                   redir_param=v[REDIR_PARAM_ENV] or DEFAULT_REDIR_PARAM,
                   reject_word=v[REJECT_WORD_ENV] or DEFAULT_REJECT_WORD, recheck_seconds=recheck,
                   self_check=self_check, ca_file=ca_file, ca_source=ca_source,
                   token_field=v[TOKEN_FIELD_ENV] or v[COOKIE_ENV], user_fields=user_fields,
                   user_line_off=user_line_off, person_item=person_item, name_item=name_item)

    def url(self, path: str) -> str:
        """SSO 서버에 보낼 요청의 전체 주소를 만든다. 설정한 기본 주소 뒤에 경로를 붙인다."""
        return _join(self.base_url, path)

    def login_address(self, return_url: str) -> str:
        """브라우저를 보낼 로그인 주소를 만든다. 돌아올 주소는 인코딩해서 붙인다."""
        sep = "&" if "?" in self.redirect_url else "?"
        return f"{self.redirect_url}{sep}{self.redir_param}={quote(return_url, safe='')}"

    def describe(self) -> str:
        """시작 로그에 남길 설정 요약을 만든다. 주소, 경로, 값은 넣지 않는다."""
        return (f"validcheck {urlsplit(self.base_url).scheme}, logincheck "
                f"{'set' if self.login_path else 'unset'}, return URL "
                f"{'from ' + RETURN_URL_ENV if self.return_url else 'from the request Host'}, recheck "
                f"{self.recheck_seconds} s, form field "
                f"{'from ' + TOKEN_FIELD_ENV if self.token_field != self.cookie else 'named like the cookie'}, self-check {'on' if self.self_check else 'off'}, CA bundle {self.ca_source}, "
                f"user fields {'off' if self.user_line_off else len(self.user_fields) or 'all'}")


@dataclass(frozen=True)
class SsoAnswer:
    """SSO 서버의 답 하나. 연결에 실패하면 status가 None이고 error에 실패 종류가 들어 있다."""

    status: int | None
    body: bytes = b""
    error: str | None = None
    charset: str | None = None

    def first_field(self) -> str:
        """본문의 첫 번째 쉼표 항목을 반환한다. BOM과 앞뒤 공백은 지운다."""
        text = self.body.decode("utf-8", errors="replace").lstrip("﻿").strip()
        return text.split(",")[0].strip().lstrip("﻿").strip()

    def fields(self) -> int:
        """본문의 쉼표 항목 수를 반환한다. 본문이 비었으면 0이다."""
        text = self.body.decode("utf-8", errors="replace").lstrip("﻿").strip()
        return len(text.split(",")) if text else 0

    def reason(self) -> str:
        """SSO 서버의 답으로 로그인을 확인하지 못했을 때 운영자 로그에 남길 이유를 짧게 만든다.
        연결 실패, 200이 아닌 상태 코드, 빈 본문, HTML 본문을 구분한다. 답의 내용은 개인 정보일 수 있어 넣지 않는다."""
        if self.error:
            return f"transport={self.error}"
        if self.status != 200:
            return f"status={self.status}"
        first = self.first_field()
        return "empty body" if not first else ("markup body" if first.startswith("<") else "answer")


def judge(answer: SsoAnswer, reject_word: str = DEFAULT_REJECT_WORD) -> str:
    """validcheck 답으로 로그인한 세션인지 판단한다. valid, invalid, unavailable 중 하나를 반환한다.
    - 거절 단어(대소문자 무시)면 invalid다
    - 200이고 첫 항목이 비지 않았고 마크업이 아니면 valid다
    - 그 밖의 답(다른 상태 코드, 빈 본문, HTML, 연결 실패)은 unavailable이다"""
    if answer.error or answer.status != 200:
        return UNAVAILABLE
    first = answer.first_field()
    if not first:
        return UNAVAILABLE
    if first.casefold() == reject_word.casefold():
        return INVALID
    if first.startswith("<"):
        return UNAVAILABLE
    return VALID


def _answer_items(answer: SsoAnswer) -> list[str]:
    """답 본문을 문자열로 읽어 쉼표 항목으로 나눈다. UTF-8, 선언된 charset, CP949 순으로 읽는다.
    선언된 charset이 컨테이너 기본값 같은 1바이트 charset이면 건너뛴다. 모두 안 되면 깨진 문자를 바꿔 읽는다."""
    text = None
    for enc in ("utf-8", _declared_charset(answer.charset), "cp949"):
        if not enc:
            continue
        try:
            text = answer.body.decode(enc)
            break
        except (ValueError, LookupError):
            # UnicodeError도 ValueError다. 다음 방법으로 읽는다
            continue
    if text is None:
        text = answer.body.decode("utf-8", errors="replace")
    text = text.lstrip("\ufeff").strip()
    return text.split(",") if text else []


def _declared_charset(name: str | None) -> str | None:
    """SSO 서버가 응답 헤더에 선언한 charset을 본문을 읽을 때 써도 되면 그대로 반환한다.
    None이면 선언이 없거나, 모르는 이름이거나, 서버가 기본값으로 붙이는 1바이트 charset이다.
    1바이트 charset으로는 한글이 오류 없이 깨진 문자로 읽히므로 쓰지 않는다."""
    if not name:
        return None
    try:
        return None if codecs.lookup(name).name in SINGLE_BYTE_DEFAULTS else name
    except (LookupError, ValueError, TypeError):
        return None


def _clean_value(value: str) -> str:
    """SSO 답에서 온 값을 로그 한 줄에 안전하게 쓸 수 있게 만든다.
    줄바꿈 같은 제어 문자와 숨은 문자는 ?로 바꾸고, 너무 긴 값은 자른다."""
    out = "".join("?" if unicodedata.category(ch) in _UNSAFE_CATEGORIES else ch for ch in value)
    return out if len(out) <= MAX_USER_VALUE else out[:MAX_USER_VALUE] + "…"


def _percent_decode(item: str) -> str:
    """퍼센트 인코딩된 항목을 한 번 풀어서 반환한다. 풀 수 없으면 받은 그대로 반환한다.
    - 모든 `%` 뒤에 16진수 두 자리가 있을 때만 푼다. `100%` 같은 값은 그대로 둔다
    - 풀린 바이트는 UTF-8, CP949 순으로 읽는다. `+`는 공백으로 바꾸지 않는다"""
    if "%" not in item or _PCT_MALFORMED.search(item):
        return item
    raw = unquote_to_bytes(item)
    for enc in ("utf-8", "cp949"):
        try:
            return raw.decode(enc)
        except (ValueError, LookupError):
            continue
    return item


def _mask_sid(text: str, sid: str | None) -> str:
    """로그에 쓸 값에 세션 값이 섞여 있으면 가림 표시로 바꾼다. 세션 값을 아는 사람은 그 사람으로 로그인할 수 있다.
    ``sid``가 없으면 가릴 것이 없으므로 그대로 반환한다."""
    if not sid:
        return text
    return SID_MASK if text == sid else text.replace(sid, SID_MASK)


def _user_value(item: str, sid: str | None, label: str | None = None) -> str:
    """SSO 답의 항목 하나를 로그인 로그에 쓸 값으로 만든다. 퍼센트 인코딩을 풀고 세션 값을 가린다.
    ``label``을 주면 값 앞에 붙은 ``이름=``을 뗀다. 항목이 비었으면 ``(empty)``를 반환한다."""
    item = item.strip().lstrip("\ufeff").strip()
    if label is not None:
        named = re.match(rf"{re.escape(label)}\s*[=:]", item, re.IGNORECASE)
        if named:
            item = item[named.end():].strip()
    # 세션 값은 받은 문자열에서 한 번, 퍼센트 인코딩을 푼 뒤에 한 번 더 가린다
    value = _mask_sid(_percent_decode(_mask_sid(item, sid)), sid)
    if not value:
        return "(empty)"
    return _clean_value(value)


def all_user_info(answer: SsoAnswer, sid: str | None = None) -> list[tuple[str, str]]:
    """validcheck 답에서 결과 항목 뒤의 모든 항목을 (번호, 값) 목록으로 꺼낸다. 예외를 던지지 않는다.
    - 앞에서부터 32개까지만 꺼낸다
    - 항목은 이름이 붙어 있어도 통째로 쓴다
    - 비었으면 `(empty)`, 세션 값은 `(session value)`로 쓴다
    - 줄바꿈이나 제어 문자는 ?로 바꾸고 120자를 넘으면 자른다"""
    items = _answer_items(answer)[1:MAX_USER_FIELDS + 1]
    return [(str(i), _user_value(item, sid)) for i, item in enumerate(items, start=1)]


def user_info(answer: SsoAnswer, fields: tuple[tuple[int, str], ...] | list[tuple[int, str]],
              sid: str | None = None) -> list[tuple[str, str]]:
    """validcheck 답에서 운영자가 이름 붙인 항목을 (이름, 값) 목록으로 꺼낸다. 예외를 던지지 않는다.
    - 항목이 없으면 `(absent)`, 비었으면 `(empty)`다
    - 항목이 `<이름>=값`이나 `<이름>: 값` 모양이면 이름 부분을 뗀다
    - 줄바꿈이나 제어 문자는 ?로 바꾸고 120자를 넘으면 자른다
    - 값이 세션 값(``sid``)과 같으면 `(session value)`로 쓴다"""
    if not fields:
        return []
    items = _answer_items(answer)
    out: list[tuple[str, str]] = []
    for index, label in fields:
        out.append((label, "(absent)" if index >= len(items) else _user_value(items[index], sid, label)))
    return out


def person_of_answer(answer: SsoAnswer, item: int, sid: str | None = None) -> tuple[str | None, str]:
    """validcheck 답에서 로그인한 사람의 id를 꺼낸다. 예외를 던지지 않는다.
    쓸 수 있으면 (id, "")를, 아니면 (None, 어긋난 규칙)을 반환한다.

    The item is decoded like `_answer_items` (charset only) and judged by `registrants.clean_person`; it is not cut,
    masked or percent-decoded. A text that holds the session value, as it arrived or percent-decoded once, is
    refused here because `clean_person` does not know the session value. The rule names are the shape the WARNING
    of `SsoGuard` writes: absent, empty, too long, unsafe character, session value, unreadable."""
    try:
        items = _answer_items(answer)
        if item < 1 or item >= len(items):
            return None, "absent"
        raw = items[item]
        if sid and (sid in raw or sid in _percent_decode(raw)):
            return None, "session value"
        person = clean_person(raw)
        if person is not None:
            return person, ""
        text = raw.strip().lstrip("\ufeff").strip()
        if not text:
            return None, "empty"
        if len(text) > PERSON_MAX:
            return None, "too long"
        return None, "unsafe character"
    except Exception as e:  # noqa: BLE001 - 사람 id를 못 읽으면 사람이 없는 것으로 본다. 예외 종류만 남긴다
        return None, f"unreadable:{type(e).__name__}"


def name_of_answer(answer: SsoAnswer, item: int | None, sid: str | None = None) -> str:
    """validcheck 답에서 화면 인사말에 쓸 이름을 꺼낸다. 예외를 던지지 않는다.
    - 퍼센트 인코딩을 한 번 풀고 앞에 붙은 ``항목이름=``을 뗀다
    - 제어 문자와 숨은 문자는 지우고 이어진 공백은 하나로 줄인다. ``NAME_MAX``자를 넘으면 자른다
    - 항목이 없거나, 글자가 깨졌거나, 세션 값이 들어 있으면 빈 문자열을 반환한다

    Not `registrants.clean_person`: that one judges an id, which is never cut or changed. A `%` left after the decoding
    means the encoding was not understood."""
    try:
        items = _answer_items(answer)
        if item is None or not 1 <= item < len(items):
            return ""
        raw = items[item]
        text = _percent_decode(raw.strip().lstrip("\ufeff").strip())
        if sid and (sid in raw or sid in text):
            return ""
        text = _NAME_LABEL.sub("", text, count=1) if _NAME_LABEL.match(text) else text
        # 줄바꿈과 탭은 단어 사이를 나누므로 먼저 공백으로 바꾼다
        text = " ".join(text.split())
        text = "".join(ch for ch in text if unicodedata.category(ch) not in _UNSAFE_CATEGORIES).strip()
        if "%" in text or "\ufffd" in text or (sid and sid in text):
            return ""
        return text[:NAME_MAX].strip()
    except Exception as e:  # noqa: BLE001 - 이름을 못 읽어도 로그인은 막지 않는다. 예외 종류만 남긴다
        log.debug("sso: the name item was not read (%s)", type(e).__name__)
        return ""


def transport_reason(exc: BaseException) -> str:
    """연결 실패의 종류를 반환한다. 호스트나 주소는 넣지 않는다.
    timeout, dns, refused, tls-verify 중 하나이고, 모르는 실패는 ``other:<예외 클래스>``다."""
    seen: list[BaseException] = []
    cur: BaseException | None = exc
    while cur is not None and cur not in seen and len(seen) < 10:
        seen.append(cur)
        cur = cur.__cause__ or cur.__context__
    for e in seen:
        if isinstance(e, (httpx.TimeoutException, TimeoutError, socket.timeout)):
            return "timeout"
    for e in seen:
        if isinstance(e, ssl.SSLCertVerificationError):
            return "tls-verify"
        if isinstance(e, socket.gaierror):
            return "dns"
        if isinstance(e, ConnectionRefusedError):
            return "refused"
    return f"other:{type(exc).__name__}"


def ca_verify(settings: SsoSettings) -> ssl.SSLContext | bool:
    """SSO 서버 인증서를 검사할 TLS 설정을 반환한다. CA 묶음이 지정되지 않았으면 기본 설정(True)을 쓴다."""
    if settings.ca_file:
        return ssl.create_default_context(cafile=settings.ca_file)
    return True


class SsoClient:
    """SSO 서버에 validcheck와 logincheck를 보내는 클래스. httpx 클라이언트는 처음 쓸 때 만든다.

    One AsyncClient per event loop (a test client may run each request in a new loop); `aclose()` from the app's
    lifespan."""

    def __init__(self, settings: SsoSettings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport
        self._client: httpx.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _get_client(self) -> httpx.AsyncClient:
        """SSO 서버에 요청을 보낼 HTTP 클라이언트를 반환한다. 한 번 만든 것을 계속 쓰고, 이벤트 루프가 바뀌면 새로 만든다."""
        loop = asyncio.get_running_loop()
        if self._client is None or self._loop is not loop:
            # 받은 Set-Cookie를 다음 사람의 요청에 붙이지 않도록 아무것도 저장하지 않는 쿠키 저장소를 쓴다
            jar = http.cookiejar.CookieJar(policy=http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
            kwargs: dict = {"timeout": TIMEOUT, "follow_redirects": False, "cookies": jar}
            if self.transport is not None:
                kwargs["transport"] = self.transport
            else:
                kwargs["verify"] = ca_verify(self.settings)
            self._client = httpx.AsyncClient(**kwargs)
            self._loop = loop
        return self._client

    async def _post(self, path: str, sid: str) -> SsoAnswer:
        """SSO 서버의 ``path``에 세션 값을 쿠키로 붙여 POST를 보낸다. 실패해도 예외를 던지지 않는다.
        쓸 수 없는 세션 값은 보내지 않는다."""
        if not valid_sid(sid):
            return SsoAnswer(None, b"", "bad-session-value")
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Cookie": f"{self.settings.cookie}={sid}"}
        try:
            client = self._get_client()
            async with client.stream("POST", self.settings.url(path), headers=headers, content=b"") as resp:
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) >= MAX_BODY:
                        break
                return SsoAnswer(resp.status_code, bytes(body[:MAX_BODY]), charset=_known_charset(resp))
        except Exception as e:  # noqa: BLE001 - 연결 실패는 unavailable로 본다. 예외 문장은 남기지 않는다
            return SsoAnswer(None, b"", transport_reason(e))

    async def valid_check(self, sid: str) -> SsoAnswer:
        """이 세션 값이 로그인한 세션인지 SSO 서버에 확인하고 받은 답을 그대로 반환한다. 답은 ``judge``가 해석한다.
        주소는 기본 주소 뒤에 ``SBMIG_SSO_VALID_PATH``를 붙인 것이다."""
        return await self._post(self.settings.valid_path, sid)

    async def login_check(self, sid: str) -> SsoAnswer:
        """SSO 서버의 logincheck에 세션 값을 보내고 답을 그대로 반환한다. 운영자가 설정을 점검하는 명령에서만 쓴다.
        ``SBMIG_SSO_LOGIN_PATH``가 없으면 보내지 않고, 오류가 ``not-configured``인 답을 반환한다."""
        if not self.settings.login_path:
            return SsoAnswer(None, b"", "not-configured")
        return await self._post(self.settings.login_path, sid)

    async def aclose(self) -> None:
        """웹 서버나 점검 명령이 끝날 때 SSO 서버와의 연결을 닫는다. 연 적이 없으면 아무것도 하지 않고, 닫지 못해도 예외를 던지지 않는다."""
        client, self._client, self._loop = self._client, None, None
        if client is not None:
            try:
                await client.aclose()
            except Exception as e:  # noqa: BLE001 - 다른 이벤트 루프에서 만든 클라이언트는 닫지 못할 수 있다
                log.debug("sso: client not closed (%s)", type(e).__name__)


def _known_charset(resp: httpx.Response) -> str | None:
    """응답 Content-Type의 charset을 소문자로 반환한다. 없거나 Python이 모르는 이름이면 None이다."""
    try:
        name = resp.charset_encoding
        if not name:
            return None
        codecs.lookup(name)
        return name.strip().lower()
    except (LookupError, ValueError, TypeError):
        return None


def _sid_key(sid: str) -> str:
    """확인 결과를 기억할 때 쓸 키를 만든다. 세션 값을 그대로 메모리에 두지 않으려고 해시로 바꾼다."""
    return hashlib.sha256(sid.encode("utf-8")).hexdigest()


class SsoChecker:
    """세션 값의 확인 결과를 기억하고 같은 값의 동시 확인을 한 번으로 묶는 클래스. 첫 통과 전에 대조 확인을 한다.

    `clock` is a seam for tests (monotonic seconds)."""

    def __init__(self, settings: SsoSettings, client: SsoClient, clock: Callable[[], float] = time.monotonic,
                 with_person: bool = False):
        self.settings = settings
        self.client = client
        self.clock = clock
        self.with_person = with_person              # 참이면 valid 결과와 함께 사람 id를 꺼내 기억한다
        # 세션 값의 sha256마다 (결과, 만료 시각, 사람 id, 사람 id가 없는 이유, 이름)을 기억한다
        self._cache: OrderedDict[str, tuple[str, float, str | None, str, str]] = OrderedDict()
        self._inflight: dict[str, asyncio.Future] = {}
        self._control_ok = not settings.self_check
        self._control_at: float | None = None
        self._control_task: asyncio.Future | None = None
        self._unavailable_logged = -1e18
        self._users_logged: OrderedDict[str, None] = OrderedDict()   # 사용자 줄을 이미 남긴 세션 값의 sha256
        self.remote_calls = 0

    async def verdict(self, sid: str) -> str:
        """세션 값 하나를 확인해서 결과를 반환한다. 기억한 결과가 있으면 SSO 서버에 요청하지 않는다."""
        return (await self.check(sid))[0]

    async def check(self, sid: str) -> tuple[str, str | None, str]:
        """세션 값 하나를 확인하고 (결과, 사람 id, 사람 id가 없는 이유)를 반환한다.
        사람 id는 ``with_person``이 참이고 결과가 valid일 때만 있다. 결과와 같은 기간 동안 기억한다."""
        return (await self.check_named(sid))[:3]

    async def check_named(self, sid: str) -> tuple[str, str | None, str, str]:
        """``check``의 세 값 뒤에 로그인한 사람의 이름을 붙여 반환한다. 이름을 쓰지 않거나 읽지 못했으면 빈 문자열이다."""
        if not valid_sid(sid):
            return INVALID, None, "", ""
        key = _sid_key(sid)
        hit = self._cache.get(key)
        if hit is not None:
            if hit[1] > self.clock():
                return hit[0], hit[2], hit[3], hit[4]
            self._cache.pop(key, None)
        loop = asyncio.get_running_loop()
        task = self._inflight.get(key)
        if task is None or task.get_loop() is not loop:
            task = asyncio.ensure_future(self._check(key, sid))
            self._inflight[key] = task
            task.add_done_callback(lambda t, k=key: self._inflight.pop(k, None) if self._inflight.get(k) is t else None)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 확인 중 예상하지 못한 실패는 unavailable로 본다
            return UNAVAILABLE, None, "", ""

    async def _check(self, key: str, sid: str) -> tuple[str, str | None, str, str]:
        """세션 값 하나를 SSO 서버에 실제로 확인하고 결과를 기억한다. 기억한 결과가 없을 때만 호출한다.
        (결과, 사람 id, 사람 id가 없는 이유, 이름)을 반환한다.
        SSO 서버가 모르는 세션을 거절하는지 아직 확인하지 못했으면, 통과라는 답도 unavailable로 바꾼다.
        설정에서 그 확인을 껐으면 통과라는 답을 그대로 믿는다."""
        self.remote_calls += 1
        answer = await self.client.valid_check(sid)
        v = judge(answer, self.settings.reject_word)
        if v == VALID and not await self._control_passed():
            v = UNAVAILABLE
            self._note_unavailable("the self-check has not passed (validcheck cannot tell sessions apart)")
        elif v == UNAVAILABLE:
            self._note_unavailable(answer.reason())
        if v == VALID and not self.settings.user_line_off:
            self._note_user(key, sid, answer)
        person, problem = None, ""
        if v == VALID and self.with_person:
            person, problem = person_of_answer(answer, self.settings.person_item, sid)
            if person is None:
                problem = (f"answer items: {len(_answer_items(answer))}, item asked: {self.settings.person_item}, "
                           f"rule failed: {problem}")
        name = name_of_answer(answer, self.settings.name_item, sid) if v == VALID else ""
        self._store(key, v, person, problem, name)
        return v, person, problem, name

    def _note_user(self, key: str, sid: str, answer: SsoAnswer) -> None:
        """로그인한 사람의 정보를 운영자 로그에 한 줄 남긴다. 어떤 항목을 쓸지는 설정을 따르고, 없으면 받은 항목을 차례로 쓴다.
        세션마다 한 번만 남긴다. 항목을 읽지 못해도 로그인은 그대로 통과한다."""
        if key in self._users_logged:
            return
        try:
            items = len(_answer_items(answer))
            suffix = ""
            if self.settings.user_fields:
                pairs = user_info(answer, self.settings.user_fields, sid=sid)
            else:
                pairs = all_user_info(answer, sid=sid)
                if items - 1 > MAX_USER_FIELDS:
                    suffix = f", first {MAX_USER_FIELDS} written"
            text = ", ".join(f"{label}={value}" for label, value in pairs) or "(no items after the verdict)"
            log.info("sso user: %s (answer items: %d%s)", text, items, suffix)
        except Exception as e:  # noqa: BLE001 - 항목을 못 읽어도 로그인은 막지 않는다. 예외 종류만 남긴다
            log.debug("sso: user fields not written (%s)", type(e).__name__)
            return
        while len(self._users_logged) >= CACHE_MAX:
            self._users_logged.popitem(last=False)
        self._users_logged[key] = None

    def _store(self, key: str, v: str, person: str | None = None, problem: str = "",
               name: str = "") -> None:
        """확인 결과를 얼마 동안 기억해서 요청마다 SSO 서버에 확인하지 않게 한다.
        통과는 설정한 시간만큼 기억한다. 그동안은 SSO에서 로그아웃한 세션도 통과한다.
        거절도 설정한 시간만큼 기억하지만 ``INVALID_TTL_MAX_S``초를 넘지 않는다.
        unavailable은 기억하지 않아 다음 요청에서 다시 확인한다. 설정한 시간이 0이면 아무것도 기억하지 않는다."""
        ttl = {VALID: self.settings.recheck_seconds,
               INVALID: min(self.settings.recheck_seconds, INVALID_TTL_MAX_S)}.get(v, 0)
        if ttl <= 0:
            return
        now = self.clock()
        if len(self._cache) >= CACHE_MAX:
            for k in [k for k, entry in self._cache.items() if entry[1] <= now]:
                del self._cache[k]
            while len(self._cache) >= CACHE_MAX:
                self._cache.popitem(last=False)
        self._cache[key] = (v, now + ttl, person, problem, name)
        self._cache.move_to_end(key)

    def _note_unavailable(self, reason: str) -> None:
        """SSO 서버로 로그인을 확인하지 못한 이유를 경고 로그에 남긴다. 장애 중에 로그가 넘치지 않게 일정 시간에 한 번만 남긴다."""
        now = self.clock()
        if now - self._unavailable_logged >= UNAVAILABLE_LOG_S:
            self._unavailable_logged = now
            log.warning("sso: sign-on could not be checked (%s): requests get 503 until the SSO server answers "
                        "(this line repeats at most every %d s)", reason, int(UNAVAILABLE_LOG_S))

    async def _control_passed(self) -> bool:
        """SSO 서버가 모르는 세션을 거절한다는 것이 확인되었으면 True를 반환한다. 첫 로그인을 통과시키기 전에 확인한다.
        아무 값에나 통과라고 답하는 주소가 설정되면 누구나 들어올 수 있기 때문이다.
        설정에서 이 확인을 껐으면 확인하지 않고 True를 반환한다.
        한 번 통과하면 다시 확인하지 않는다. 실패하면 ``CONTROL_RETRY_S``초 뒤에 다시 확인하고, 그동안은 False다."""
        if self._control_ok:
            return True
        loop = asyncio.get_running_loop()
        task = self._control_task
        if task is None or task.done() or task.get_loop() is not loop:
            if self._control_at is not None and self.clock() - self._control_at < CONTROL_RETRY_S:
                return False
            self._control_at = self.clock()
            task = self._control_task = asyncio.ensure_future(self._run_control())
        try:
            return bool(await asyncio.shield(task))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 대조 확인이 실패하면 통과하지 못한 것으로 본다
            return False

    async def _run_control(self) -> bool:
        """임의로 만든 세션 값을 SSO 서버에 보내 거절하는지 확인한다. 거절하면 True다.
        통과라고 답하거나 답을 확인하지 못하면 경고를 남기고 False를 반환한다.
        이때는 다음 확인이 통과할 때까지 새로 확인하는 세션을 통과시키지 않는다."""
        self.remote_calls += 1
        answer = await self.client.valid_check(secrets.token_urlsafe(24))
        v = judge(answer, self.settings.reject_word)
        if v == INVALID:
            self._control_ok = True
            log.info("sso self-check passed: validcheck refuses a random session value (status=%s, fields=%d)",
                     answer.status, answer.fields())
            return True
        log.warning("sso self-check FAILED: validcheck answered %s for a random session value (%s, fields=%d, first "
                    "field is the reject word: no): the endpoint cannot tell sessions apart (wrong %s?) and nobody is "
                    "let in until a later check passes (retried at most every %d s)", v, answer.reason(),
                    answer.fields(), VALID_PATH_ENV, int(CONTROL_RETRY_S))
        return False


# ── 요청자에게 보여 주는 한국어 안내 페이지 ──
PAGE_UNAVAILABLE = ("SSO 서버에 연결하지 못했습니다", "잠시 뒤에 다시 시도해 주시기 바랍니다.")
PAGE_LOOP = ("SSO 로그인을 확인하지 못했습니다", "1분 정도 기다린 뒤 다시 시도해 주시기 바랍니다.")
PAGE_NOT_KEPT = ("브라우저에 로그인 정보가 저장되지 않았습니다",
                 "브라우저의 쿠키 차단 설정을 확인한 뒤 다시 시도해 주시기 바랍니다.")
PAGE_BAD_HOST = ("요청 주소를 확인하지 못했습니다", "주소창에 이 화면의 주소를 다시 입력해 주시기 바랍니다.")
API_UNAVAILABLE = "the SSO server could not be reached to check your sign-on: try again shortly"
API_REQUIRED = "SSO sign-on required: open the page in a browser to sign on"
PAGE_NO_PERSON = ("로그인한 사용자를 확인하지 못했습니다", "관리자에게 문의해 주시기 바랍니다.")
NO_STORE = {"Cache-Control": "no-store"}


def korean_page(page: tuple[str, str], status: int) -> HTMLResponse:
    """고정 문장으로 된 한국어 안내 페이지를 만든다. 요청에서 온 값은 넣지 않는다."""
    title, what_to_do = page
    html = (f"<!doctype html><html lang='ko'><meta charset='utf-8'><title>{title}</title>"
            f"<body style='font-family:sans-serif;padding:2em'><h3>{title}</h3><p>{what_to_do}</p>"
            f"<p><a href='/'>다시 시도</a></p></body></html>")
    return HTMLResponse(html, status_code=status, headers=NO_STORE)


def _parse_cookies(raw: str) -> dict[str, str]:
    """Cookie 헤더를 이름과 원래 값으로 나눈다. 같은 이름이 여러 번 오면 처음 값을 쓴다."""
    out: dict[str, str] = {}
    for part in raw.split(";"):
        name, sep, value = part.partition("=")
        name = name.strip()
        if sep and name and name not in out:
            out[name] = value.strip()
    return out


def _safe_names(names: list[str]) -> list[str]:
    """SSO에서 돌아온 요청의 폼과 쿼리에 있던 이름을 로그에 쓸 수 있게 정리한다. 값은 쓰지 않는다.
    안전하지 않은 문자는 _로 바꾸고, 긴 이름은 자르고, 중복을 빼고, 정해진 개수까지만 남긴다."""
    out: list[str] = []
    for n in names:
        s = _NAME_SAFE.sub("_", n)[:MAX_NAME_LEN]
        if s not in out:
            out.append(s)
        if len(out) >= MAX_LOGGED_NAMES:
            break
    return out


def _set_own_cookie(sid: str, secure: bool) -> tuple[bytes, bytes]:
    """폼이나 쿼리로 받은 세션 값을 우리 쪽 세션 쿠키로 저장하는 응답 헤더를 만든다. 다음 요청부터 이 쿠키로 확인한다.
    SimpleCookie는 '=' 같은 문자를 따옴표로 감싸므로 헤더를 직접 쓴다. 세션 값에는 쿠키에 쓸 수 있는 문자만 들어 있다."""
    value = f"{OWN_COOKIE}={sid}; HttpOnly; Path=/; SameSite=Lax" + ("; Secure" if secure else "")
    return b"set-cookie", value.encode("latin-1")


_DELETE_OWN = (b"set-cookie", f"{OWN_COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax".encode("latin-1"))


class SsoGuard:
    """SSO 로그인을 확인하는 미들웨어 클래스. 가장 바깥에 두고 /valid는 직접 처리한다.
    응답 본문을 감싸지 않는 순수 ASGI라서 SSE 스트림이 그대로 지나간다."""

    def __init__(self, app: ASGIApp, settings: SsoSettings, checker: SsoChecker,
                 page_paths: tuple[str, ...] = ("/",), person_required: bool = False):
        self.app = app
        self.settings = settings
        self.checker = checker
        self.page_paths = tuple(page_paths)
        # 참이면 로그인한 사람의 id를 scope에 넣고, id를 꺼내지 못한 요청은 거부한다
        self.person_required = bool(person_required)
        self._failures: OrderedDict[str, deque] = OrderedDict()
        self._no_person_logged: OrderedDict[str, None] = OrderedDict()   # 경고를 이미 남긴 세션 값의 sha256

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """요청 하나를 검사한다. 로그인이 확인되면 앱으로 넘기고, 아니면 로그인 주소로 보내거나 거부한다."""
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and scope.get("path") == VALID_PATH:
            await self._valid(scope, receive, send)
            return
        conn = HTTPConnection(scope)
        cookies = _parse_cookies(conn.headers.get("cookie", ""))
        candidates: list[str] = []
        for name in (self.settings.cookie, OWN_COOKIE):
            value = cookies.get(name)
            if valid_sid(value) and value not in candidates:
                candidates.append(value)
        any_unavailable = False
        for sid in candidates:
            v, person, problem, name = await self.checker.check_named(sid)
            if v == VALID:
                if self.person_required:
                    if person is None:
                        await self._no_person(scope, receive, send, sid, problem)
                        return
                    scope[PERSON_SCOPE_KEY] = person
                scope[NAME_SCOPE_KEY] = name
                marker = self._without_marker(scope)
                if marker is not None:
                    await marker(scope, receive, send)
                    return
                await self.app(scope, receive, send)
                return
            any_unavailable = any_unavailable or v == UNAVAILABLE
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        req = Request(scope)
        is_page = req.method == "GET" and req.url.path in self.page_paths
        if any_unavailable:
            resp: Response = (korean_page(PAGE_UNAVAILABLE, 503) if is_page
                              else JSONResponse({"error": API_UNAVAILABLE, "sso": True}, 503, headers=NO_STORE))
        elif not is_page:
            resp = JSONResponse({"error": API_REQUIRED, "sso": True}, 401, headers=NO_STORE)
        elif req.query_params.get("sso") == "ok":
            # 방금 SSO에서 돌아왔는데 세션이 없으면 다시 보내지 않는다. 브라우저가 쿠키를 저장하지 않은 경우다
            log.warning("sso: the browser came back from /valid without a usable session cookie (cookie blocked, or "
                        "the cookie is not sent to this host): 403 page, no redirect")
            resp = korean_page(PAGE_NOT_KEPT, 403)
        else:
            resp = self._to_login(scope, req)
        if OWN_COOKIE in cookies and resp.status_code in (303, 403):
            resp.raw_headers.append(_DELETE_OWN)
        await resp(scope, receive, send)

    async def _no_person(self, scope: Scope, receive: Receive, send: Send, sid: str, problem: str) -> None:
        """세션은 유효한데 SSO 답에서 사람 id를 꺼내지 못한 요청을 거부한다. 경고는 세션 값마다 한 번만 남긴다.

        The WARNING holds the shape only (item count, the item asked, the rule that failed), never a value."""
        key = _sid_key(sid)
        if key not in self._no_person_logged:
            while len(self._no_person_logged) >= CACHE_MAX:
                self._no_person_logged.popitem(last=False)
            self._no_person_logged[key] = None
            log.warning("sso: the validcheck answer of a valid session does not name the signed-on person (%s): "
                        "403 (check %s)", problem or "unknown", PERSON_ITEM_ENV)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        req = Request(scope)
        if req.method == "GET" and req.url.path in self.page_paths:
            resp: Response = korean_page(PAGE_NO_PERSON, 403)
        else:
            resp = JSONResponse({"error": NO_PERSON_ERROR, "code": NO_PERSON_CODE, "sso": True}, 403,
                                headers=NO_STORE)
        await resp(scope, receive, send)

    def _without_marker(self, scope: Scope) -> Response | None:
        """로그인된 화면 요청의 주소에 ``sso=ok``가 남아 있으면 그 파라미터만 뺀 같은 주소로 보내는 응답을 만든다.
        다시 읽을 때 세션이 끝났으면 403 안내 대신 로그인 화면으로 가게 하기 위해서다. 해당하지 않으면 None을 반환한다."""
        if scope["type"] != "http" or scope.get("method") != "GET":
            return None
        path = next((p for p in self.page_paths if p == scope.get("path")), None)
        if path is None:
            return None
        pairs = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
        if ("sso", "ok") not in pairs:
            return None
        rest = urlencode([(k, v) for k, v in pairs if (k, v) != ("sso", "ok")])
        return Response(status_code=303, headers={"Location": path + (f"?{rest}" if rest else ""), **NO_STORE})

    def _return_url(self, scope: Scope, req: Request) -> str | None:
        """SSO 로그인이 끝난 뒤 브라우저가 돌아올 주소를 정한다. 설정이 있으면 그것을, 없으면 요청의 Host로 만든 주소를 쓴다.
        None이면 Host가 호스트 이름의 형식이 아니다. 다른 곳으로 보내는 주소가 될 수 있어 쓰지 않는다."""
        if self.settings.return_url:
            return self.settings.return_url
        host = req.headers.get("host", "")
        if not _HOST_RE.fullmatch(host):
            return None
        scheme = "https" if scope.get("scheme") == "https" else "http"
        return f"{scheme}://{host}{VALID_PATH}"

    def _to_login(self, scope: Scope, req: Request) -> Response:
        """로그인하지 않은 사람을 SSO 로그인 화면으로 보내는 응답을 만든다.
        돌아올 주소를 정할 수 없으면 보내지 않고 400 안내 화면을 반환한다."""
        back = self._return_url(scope, req)
        if back is None:
            log.warning("sso: the request's Host header is not a plain host name: 400 page (set %s to avoid "
                        "deriving the return address from the request)", RETURN_URL_ENV)
            return korean_page(PAGE_BAD_HOST, 400)
        return Response(status_code=303, headers={"Location": self.settings.login_address(back), **NO_STORE})

    def _secure(self, scope: Scope) -> bool:
        """사용자가 https로 접속하는 서버면 True를 반환한다. 세션 쿠키에 ``Secure``를 붙일지 정할 때 쓴다.
        앞단 프록시가 https를 풀어서 넘기면 요청만으로는 알 수 없다. 그래서 설정한 돌아올 주소가 있으면 그것으로 정한다."""
        if self.settings.return_url:
            return urlsplit(self.settings.return_url).scheme.lower() == "https"
        return scope.get("scheme") == "https"

    def _client_key(self, req: Request) -> str:
        """로그인에 거듭 실패하는 브라우저를 구분할 키를 만든다.
        앞단 프록시 뒤에서는 모두 같은 주소로 보이므로 X-Forwarded-For의 첫 값도 함께 쓴다."""
        client = req.client.host if req.client else "-"
        fwd = req.headers.get("x-forwarded-for", "").split(",")[0].strip()[:64]
        return f"{client}|{fwd}"

    def _failure_count(self, key: str) -> int:
        """SSO에서 돌아왔지만 통과하지 못한 횟수에 이번 실패를 더하고, 최근 ``LOOP_WINDOW_S``초 안의 횟수를 반환한다.
        횟수가 한도가 되면 로그인 화면으로 다시 보내지 않는다. 두 서버 사이를 끝없이 오가는 것을 막는다."""
        now = self.checker.clock()
        times = self._failures.get(key)
        if times is None:
            if len(self._failures) >= LOOP_TABLE_MAX:
                for k in [k for k, d in self._failures.items() if not d or now - d[-1] > LOOP_WINDOW_S]:
                    del self._failures[k]
                while len(self._failures) >= LOOP_TABLE_MAX:
                    self._failures.popitem(last=False)
            times = self._failures[key] = deque(maxlen=LOOP_LIMIT)
        while times and now - times[0] > LOOP_WINDOW_S:
            times.popleft()
        times.append(now)
        self._failures.move_to_end(key)
        return len(times)

    async def _read_form(self, receive: Receive) -> tuple[list[tuple[str, str]], str]:
        """SSO가 돌려보낸 POST 요청의 폼을 읽어 ((이름, 값) 목록, 로그에 붙일 메모)를 반환한다.
        본문이 너무 크거나 폼으로 읽을 수 없으면 목록은 비고 메모에 이유가 있다. 이때는 폼에 세션 값이 없는 것으로 본다."""
        body = bytearray()
        too_big = False
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                break
            if not too_big:
                body += message.get("body", b"")
                if len(body) > MAX_BODY:
                    too_big, body = True, bytearray()
            if not message.get("more_body", False):
                break
        if too_big:
            return [], " (form body over 64 KiB: ignored)"
        try:
            text = bytes(body).decode("utf-8")
            pairs = parse_qsl(text, keep_blank_values=True, max_num_fields=500, errors="replace")
        except ValueError:
            # UnicodeDecodeError도 ValueError다. 폼이 아닌 본문은 세션이 없는 것으로 본다
            return [], " (form body not decodable: ignored)"
        return pairs, ""

    async def _valid(self, scope: Scope, receive: Receive, send: Send) -> None:
        """SSO 로그인을 마친 브라우저가 돌아오는 주소(``/valid``)를 처리한다. 쿠키, 폼, 쿼리에서 세션 값을 찾아 확인한다.
        - 통과하면 첫 화면으로 보낸다. 세션 값이 쿠키로 오지 않았으면 쿠키로 저장한다
        - SSO 서버로 확인하지 못했으면 503 안내 화면을 보낸다
        - 거절되거나 쓸 수 있는 세션 값이 없으면 로그인 화면으로 다시 보내고, 거듭 실패하면 403 안내 화면에서 멈춘다
        - GET과 POST가 아닌 요청은 405로 거절한다"""
        req = Request(scope)
        method = req.method
        if method not in ("GET", "POST"):
            await JSONResponse({"error": "use GET or POST on /valid", "sso": True}, 405,
                               headers={"Allow": "GET, POST", **NO_STORE})(scope, receive, send)
            return
        field = self.settings.token_field or self.settings.cookie
        cookies = _parse_cookies(req.headers.get("cookie", ""))
        raw_cookie = cookies.get(self.settings.cookie)
        form: list[tuple[str, str]] = []
        form_note = ""
        # Content-Type의 charset 같은 파라미터는 무시하고 종류만 본다
        raw_ctype = req.headers.get("content-type")
        ctype = (raw_ctype or "").split(";")[0].strip().lower()
        content_type = "none" if not ctype else ("form" if ctype == "application/x-www-form-urlencoded" else "other")
        if method == "POST" and content_type == "form":
            form, form_note = await self._read_form(receive)
        query = req.query_params.multi_items()
        cookie_state = "absent" if raw_cookie is None else ("present" if valid_sid(raw_cookie) else "unusable")
        # 후보는 SSO 쿠키, 폼 필드, 쿼리 순이다. 같은 이름이 여러 번 오면 처음 값을 쓴다
        # 브라우저에 지난 쿠키가 남아 있어도 폼의 새 값을 확인하도록 통과하는 첫 후보를 쓴다
        candidates: list[tuple[str, str]] = []
        for where, value in (("cookie", raw_cookie),
                             ("form", next((v for n, v in form if n == field), None)),
                             ("query", next((v for n, v in query if n == field), None))):
            if valid_sid(value) and value not in [c for _, c in candidates]:
                candidates.append((where, value))
        sid, source, verdict = None, "none", INVALID
        seen_unavailable = False
        for where, value in candidates:
            v = await self.checker.verdict(value)
            if v == VALID:
                sid, source, verdict = value, where, VALID
                break
            seen_unavailable = seen_unavailable or v == UNAVAILABLE
        if verdict != VALID and seen_unavailable:
            verdict = UNAVAILABLE
        log.info("sso return: method=%s content_type=%s cookie=%s form=[%s] query=[%s]%s", method, content_type,
                 cookie_state, ", ".join(_safe_names([n for n, _ in form])),
                 ", ".join(_safe_names([n for n, _ in query])), form_note)
        log.info("sso return: session from %s, verdict %s (candidates: %d)", source, verdict, len(candidates))
        if verdict == VALID:
            resp = Response(status_code=303, headers={"Location": OK_TARGET, **NO_STORE})
            if source != "cookie":
                resp.raw_headers.append(_set_own_cookie(sid, self._secure(scope)))
        elif verdict == UNAVAILABLE:
            resp = korean_page(PAGE_UNAVAILABLE, 503)
        elif self._failure_count(self._client_key(req)) >= LOOP_LIMIT:
            log.warning("sso return: %d failed returns from one client within %d s: 403 page instead of another "
                        "redirect to the SSO login (a redirect loop would hammer the SSO server)", LOOP_LIMIT,
                        int(LOOP_WINDOW_S))
            resp = korean_page(PAGE_LOOP, 403)
        else:
            resp = self._to_login(scope, req)
        await resp(scope, receive, send)


class _HideValidQuery(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        """접근 로그 한 줄에서 ``/valid`` 뒤의 쿼리를 가림 표시로 바꾼다. 줄은 버리지 않으므로 언제나 True를 반환한다."""
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) \
                and args[2].startswith(VALID_PATH + "?"):
            record.args = args[:2] + (VALID_PATH + "?<hidden>",) + args[3:]
        return True


def install_access_log_filter() -> None:
    """uvicorn 접근 로그에서 /valid 주소의 쿼리를 가린다. 세션 값이 쿼리로 올 수 있기 때문이다."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _HideValidQuery) for f in access.filters):
        access.addFilter(_HideValidQuery())


# ── sbmig sso-probe ──
PROBE_TRANSPORT: httpx.AsyncBaseTransport | None = None     # 테스트가 가짜 전송을 넣는 자리


def settings_lines(environ: Mapping[str, str] | None = None) -> list[str]:
    """설정마다 set / unset만 적은 줄을 반환한다. 주소는 scheme만 보여 준다."""
    env = os.environ if environ is None else environ
    parts = []
    for n in ALL_ENVS:
        value = _env(env, n)
        shown = "set" if value else "unset"
        if value and n in URL_ENVS:
            shown += f" ({urlsplit(value).scheme or '?'})"
        parts.append(f"{n}={shown}")
    return ["sso settings: " + " ".join(parts)]


async def _probe_async(settings: SsoSettings, login: bool,
                       transport: httpx.AsyncBaseTransport | None) -> tuple[list[str], int]:
    """운영자가 SSO 설정을 점검하는 명령(``sbmig sso-probe``)의 본체다. 임의의 세션 값을 보내 서버가 거절하는지 확인한다.
    (화면에 출력할 줄, 종료 코드)를 반환한다. 0이면 서버가 모르는 세션을 거절한 것이고, 1이면 거절을 확인하지 못한 것이다."""
    client = SsoClient(settings, transport=transport)
    lines: list[str] = [f"ca bundle: {settings.ca_source}"]
    try:
        checks = [("validcheck", client.valid_check)]
        if login:
            checks.append(("logincheck", client.login_check))
        control_ok = False
        for name, call in checks:
            answer = await call(secrets.token_urlsafe(24))
            if answer.error:
                lines.append(f"{name} (random session value): transport={answer.error}")
            else:
                reject = answer.first_field().casefold() == settings.reject_word.casefold()
                lines.append(f"{name} (random session value): status={answer.status} fields={answer.fields()} "
                             f"first field is the reject word: {'yes' if reject else 'no'}")
            if name == "validcheck":
                v = judge(answer, settings.reject_word)
                control_ok = v == INVALID
                lines.append(f"negative control: {'PASS' if control_ok else 'FAIL'} (verdict {v})"
                             + ("" if control_ok else ": the endpoint does not refuse an unknown session, so sign-on "
                                "would let nobody in (check SBMIG_SSO_BASE_URL / SBMIG_SSO_VALID_PATH)"))
        return lines, 0 if control_ok else 1
    finally:
        await client.aclose()


def run_probe(settings: SsoSettings, login: bool = False,
              transport: httpx.AsyncBaseTransport | None = None) -> tuple[list[str], int]:
    """validcheck(``--login``이면 logincheck도)에 임의 값을 보내 답의 모양을 보여 준다.
    대조 확인이 통과하면 0, 아니면 1을 함께 반환한다."""
    return asyncio.run(_probe_async(settings, login, transport if transport is not None else PROBE_TRANSPORT))
