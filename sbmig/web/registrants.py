"""누가 어느 실행을 등록했는지 PostgreSQL에 기록하고 조회하는 모듈.
설정이 없으면 쓰이지 않고, 그때 웹 화면은 모든 실행을 보여 준다.

The registry holds one row per run: its key and the person who uploaded it. The key of a migration run is its
run id (the remediation chained to that run shares it); the key of a stand-alone remediation is
``REMEDIATION_PREFIX`` + its id. The person is the text ``SsoGuard`` took from the SSO answer.
The database driver is imported only when a connection is made, so a server without the settings never loads it.

Working notes (contract: out/scratch/owner/contract.md sections 0 to 2, v2.1z-ei):
- Every SQL text is a module-level constant with named parameters (``:key``). A test reads this file's source and
  fails on any f-string, ``%`` or ``.format`` next to SQL. Unqualified names land in the role's own schema
  (role ``sbmig_web`` owns schema ``sbmig_web``; PostgreSQL's default search_path starts with ``"$user"``).
- One connection, one lock. Every asking method holds the lock for the whole exchange, so two threads never share
  a half-read answer. A failure on a connection that had worked closes it and tries once more on a fresh one (the
  server was restarted); a second failure, or a failure on a fresh connection, raises ``RegistryUnavailable`` and
  starts the back-off: for ``RETRY_AFTER_S`` every asking method fails at once without touching the network.
- A fresh connection runs the two ``CREATE … IF NOT EXISTS`` statements before anything else, so a table dropped
  behind the server's back comes back at the next connection.
- Keys and persons that could not be stored (empty, too long, control or unassigned characters, lone surrogates)
  are refused before the database is asked: ``record`` raises ``ValueError``; ``person_of`` answers None,
  ``is_registrant`` False, ``keys_of`` an empty set and ``forget`` does nothing. A request path can therefore never trip the back-off with a
  text the database would reject.
- ``is_registrant(key, person)`` answers from memory only when the remembered registrant of that key is the asker
  (memory filled by ``record`` and by a positive ``is_registrant``; ``REMEMBER_MAX``, oldest dropped first). Every
  other pair takes the same path: one ``SQL_PERSON_OF`` question. So another person's run and a missing run cost the
  same time and fail the same way while the database is down (a remembered answer for anyone would let a person
  tell that a run exists). ``person_of`` always asks. ``record`` and ``forget`` update what is remembered. A row
  removed by hand in the database stays True for its registrant until the web pod restarts.
- ``start(wait_s)`` waits for a database that is still starting (the engine is the second container of the web pod
  and may answer later than the web server starts). A try that fails with no SQLSTATE (nothing listens yet) or with
  ``57P03`` (the engine is starting up) is tried again every ``START_RETRY_S`` until ``wait_s`` has passed; any other
  SQLSTATE ends the wait at once. One INFO line when the waiting begins; the tries inside are not logged and do not
  start the back-off; only the last failure is logged and starts it, as without a wait. The lock is held during a
  try only, never while sleeping.
- Logs carry host, port, database, role, the exception class and the SQLSTATE only: never the password, a person,
  or the driver's message text. ``RegistryUnavailable`` is raised ``from None`` so no driver text rides along.
"""
from __future__ import annotations

import logging
import math
import os
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

log = logging.getLogger(__name__)

HOST_ENV = "SBMIG_WEBDB_HOST"              # 이 값이 있으면 등록자 기록을 쓴다
PORT_ENV = "SBMIG_WEBDB_PORT"
NAME_ENV = "SBMIG_WEBDB_NAME"
USER_ENV = "SBMIG_WEBDB_USER"
PASSWORD_ENV = "SBMIG_WEBDB_PASSWORD"
ALL_ENVS = (HOST_ENV, PORT_ENV, NAME_ENV, USER_ENV, PASSWORD_ENV)

DEFAULT_PORT = 5432
DEFAULT_NAME = "sbmig"
DEFAULT_USER = "sbmig_web"
CONFIG_ERROR = "WEBDB_CONFIG_INVALID"      # 시작을 거부할 때 메시지 앞에 붙인다. 운영자가 로그에서 이 값으로 찾는다

PERSON_SCOPE_KEY = "sbmig.person"          # SsoGuard가 로그인한 사람의 id를 넣는 ASGI scope 키
REMEDIATION_PREFIX = "rem:"                # 단독 조치의 기록 키는 이 접두사와 조치 id를 붙인 값이다
PERSON_MAX = 128                           # 사람 id의 최대 글자 수. 넘으면 사람으로 보지 않는다
KEY_MAX = 200                              # 기록 키의 최대 글자 수
TIMEOUT_S = 3.0                            # 접속과 질의 한 번의 제한 시간
RETRY_AFTER_S = 5.0                        # 실패한 뒤 이 시간 동안은 다시 접속하지 않고 바로 실패로 답한다
START_WAIT_S = 45.0                        # 웹 서버가 시작할 때 데이터베이스가 뜨기를 기다리는 최대 시간
START_RETRY_S = 1.0                        # 시작을 기다리는 동안 다시 접속해 보는 간격
STARTING_UP = "57P03"                      # 데이터베이스가 아직 시작하는 중이라는 SQLSTATE
REMEMBER_MAX = 10_000                      # 기억해 두는 기록 키의 최대 수
APPLICATION_NAME = "sbmig-web"             # 데이터베이스의 접속 목록에 보이는 이름

# 화면과 API가 함께 쓰는 거절 문장. 등록자 기록을 조회할 수 없을 때다
UNAVAILABLE_ERROR = "the registry of registrants cannot be reached: try again shortly"
UNAVAILABLE_CODE = "registry_unavailable"
UNAVAILABLE_KO = "등록자 정보를 확인하지 못했습니다. 잠시 뒤에 다시 시도해 주시기 바랍니다."
NO_PERSON_ERROR = "the SSO answer does not name the signed-on person"
NO_PERSON_CODE = "no_person"

# 저장하면 안 되는 문자 종류. 제어 문자, 숨은 서식 문자, 줄 구분, 서로게이트, 사용자 정의, 미지정 문자다
# The same set as sbmig.web.sso._UNSAFE_CATEGORIES; a test pins that the two stay equal.
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"})
_HOST_RE = re.compile(r"[A-Za-z0-9.:\-\[\]]{1,255}")
_PORT_RE = re.compile(r"[0-9]{1,5}")
_IDENT_RE = re.compile(r"[A-Za-z0-9_]{1,63}")

# ── SQL 문장 ─────────────────────────────────────────────────────────────────────────────────────────────────────────
# 모든 값은 이름 붙은 매개변수로만 넘긴다
SQL_CREATE_TABLE = (
    "CREATE TABLE IF NOT EXISTS run_registrant ("
    "run_key text PRIMARY KEY, "
    "person text NOT NULL, "
    "created_at timestamptz NOT NULL DEFAULT now())"
)
SQL_CREATE_INDEX = "CREATE INDEX IF NOT EXISTS run_registrant_person ON run_registrant (person)"
SQL_PING = "SELECT 1"
# 같은 키가 이미 있으면 등록자를 바꾼다. 앞에 있던 행이 있었는지를 함께 돌려받는다
SQL_RECORD = (
    "WITH prior AS (SELECT 1 FROM run_registrant WHERE run_key = :key) "
    "INSERT INTO run_registrant (run_key, person) VALUES (:key, :person) "
    "ON CONFLICT (run_key) DO UPDATE SET person = EXCLUDED.person, created_at = now() "
    "RETURNING (SELECT count(*) FROM prior)"
)
SQL_PERSON_OF = "SELECT person FROM run_registrant WHERE run_key = :key"
SQL_KEYS_OF = "SELECT run_key FROM run_registrant WHERE person = :person"
SQL_EVERYONE = "SELECT run_key, person FROM run_registrant"
SQL_FORGET = "DELETE FROM run_registrant WHERE run_key = :key"


class RegistrantsConfigError(ValueError):
    """등록자 기록의 설정이 틀렸을 때 던지는 예외. 메시지는 변수 이름과 규칙만 담고 값은 담지 않는다."""


class RegistryUnavailable(RuntimeError):
    """데이터베이스를 조회할 수 없을 때 던지는 예외. 메시지에 비밀번호, 사람 id, 드라이버의 문장을 담지 않는다."""


def _has_unsafe(text: str) -> bool:
    """숨은 문자나 제어 문자가 하나라도 있으면 True를 반환한다. 사람 id와 기록 키로 쓸 수 없는 값을 가려낸다."""
    return any(unicodedata.category(ch) in _UNSAFE_CATEGORIES for ch in text)


def clean_person(text: str | None, *, session: str | None = None) -> str | None:
    """SSO 답의 항목 하나가 사람 id로 쓸 수 있는 값이면 그대로, 아니면 None을 반환한다.
    앞뒤 공백과 BOM만 뗀다. 비었거나 ``PERSON_MAX``자를 넘거나 숨은 문자나 제어 문자가 있으면 None이다.
    ``session``을 주면 그 세션 값이 들어 있는 값도 None이다.

    The id is never cut, masked or decoded: two different texts must stay two different persons.
    The unsafe set is the one ``sbmig.web.sso`` names. ``session`` is keyword-only and optional (an addition to the
    contract's signature): the caller may also check the session value itself."""
    if not isinstance(text, str):
        return None
    start, end = 0, len(text)
    while start < end and (text[start].isspace() or text[start] == "\ufeff"):
        start += 1
    while end > start and (text[end - 1].isspace() or text[end - 1] == "\ufeff"):
        end -= 1
    person = text[start:end]
    if not person or len(person) > PERSON_MAX or _has_unsafe(person):
        return None
    if session and session in person:
        return None
    return person


def _clean_key(key: object) -> str | None:
    """실행이나 조치의 기록 키로 쓸 수 있는 값이면 그대로 반환한다.
    None이면 비었거나, 너무 길거나, 숨은 문자가 있는 값이다. 이런 키는 데이터베이스에 보내지 않는다."""
    if not isinstance(key, str) or not key or len(key) > KEY_MAX or _has_unsafe(key):
        return None
    return key


def remediation_key(rid: str) -> str:
    """이관 없이 취약점 조치만 등록했을 때 쓸 기록 키를 만든다. 접두사를 붙여서 이관 실행의 id와 겹치지 않게 한다."""
    return REMEDIATION_PREFIX + rid


def _bad(name: str, rule: str) -> RegistrantsConfigError:
    """틀린 설정을 알리는 예외를 만든다. 비밀 값이 로그에 남지 않게 환경 변수 이름과 규칙만 담고 값은 담지 않는다."""
    return RegistrantsConfigError(f"{CONFIG_ERROR}: {name} {rule}")


def sign_on_required() -> RegistrantsConfigError:
    """SSO 로그인 없이 등록자 기록을 켰을 때 던질 예외를 만든다. 로그인한 사람이 없으면 등록자를 알 수 없다."""
    return RegistrantsConfigError(
        f"{CONFIG_ERROR}: the registry of registrants ({HOST_ENV}) needs SSO sign-on (SBMIG_SSO_*): without sign-on "
        f"there is no person to register a run to; switch SSO on, or remove {HOST_ENV} to switch the registry off")


@dataclass(frozen=True)
class RegistrantSettings:
    """등록자 기록에 접속하는 설정. 비밀번호는 출력과 로그에 나오지 않는다."""

    host: str
    port: int = DEFAULT_PORT
    database: str = DEFAULT_NAME
    user: str = DEFAULT_USER
    password: str = field(default="", repr=False)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> RegistrantSettings | None:
        """환경 변수에서 설정을 읽는다. ``SBMIG_WEBDB_HOST``가 없으면 None을 반환한다.
        값이 틀리면 ``RegistrantsConfigError``를 던진다.

        A host that is empty after stripping counts as unset (the SSO settings read empty the same way). The
        password is taken as given (not stripped) and only has to be non-empty. Messages name the variable and the
        rule, never the value."""
        env = os.environ if environ is None else environ
        host = (env.get(HOST_ENV) or "").strip()
        if not host:
            return None
        if not _HOST_RE.fullmatch(host):
            raise _bad(HOST_ENV, "is not a host name or address ([A-Za-z0-9.:-] and brackets, 1 to 255 characters)")
        port_text = (env.get(PORT_ENV) or "").strip()
        port = DEFAULT_PORT
        if port_text:
            if not _PORT_RE.fullmatch(port_text) or not 1 <= int(port_text) <= 65535:
                raise _bad(PORT_ENV, "is not a port number from 1 to 65535")
            port = int(port_text)
        database = (env.get(NAME_ENV) or "").strip() or DEFAULT_NAME
        if not _IDENT_RE.fullmatch(database):
            raise _bad(NAME_ENV, "is not a database name of [A-Za-z0-9_], 1 to 63 characters")
        user = (env.get(USER_ENV) or "").strip() or DEFAULT_USER
        if not _IDENT_RE.fullmatch(user):
            raise _bad(USER_ENV, "is not a role name of [A-Za-z0-9_], 1 to 63 characters")
        password = env.get(PASSWORD_ENV) or ""
        if not password.strip():
            raise _bad(PASSWORD_ENV, f"is required when {HOST_ENV} is set")
        if "\x00" in password:
            raise _bad(PASSWORD_ENV, "must not hold a NUL character")
        return cls(host=host, port=port, database=database, user=user, password=password)

    def describe(self) -> str:
        """시작 로그에 남길 한 줄을 반환한다. 비밀번호는 넣지 않는다."""
        return f"host {self.host}, port {self.port}, database {self.database}, role {self.user}"


def _connect_pg8000(settings: RegistrantSettings) -> Any:
    """설정대로 PostgreSQL에 접속해서 접속 객체를 반환한다. 실패하면 드라이버의 예외가 그대로 난다.
    드라이버는 접속할 때만 불러온다. 등록자 기록을 쓰지 않는 서버에는 드라이버가 없어도 된다."""
    import pg8000.native

    return pg8000.native.Connection(
        settings.user, host=settings.host, port=settings.port, database=settings.database,
        password=settings.password, timeout=TIMEOUT_S, application_name=APPLICATION_NAME,
    )


def _sqlstate(exc: BaseException) -> str:
    """데이터베이스 오류의 종류를 알 수 있게 드라이버 예외에서 SQLSTATE 코드만 꺼낸다.
    오류 문장에는 비밀 값이 섞일 수 있어 로그에 쓰지 않는다. 서버가 답한 코드가 없으면 ``-``를 반환한다."""
    arg = exc.args[0] if exc.args else None
    code = arg.get("C") if isinstance(arg, dict) else None
    return code if isinstance(code, str) and re.fullmatch(r"[0-9A-Z]{5}", code) else "-"


class Registrants:
    """등록자 기록을 읽고 쓰는 클래스. 접속 하나를 잠금으로 보호해서 쓴다.
    ``start``와 ``close``를 뺀 모든 메서드는 조회할 수 없으면 ``RegistryUnavailable``을 던진다.

    `connect` is a seam for tests: a callable that takes the settings and returns an object with
    `run(sql, **params)` and `close()`. `clock` is monotonic seconds; `sleep` waits between the tries of `start`."""

    def __init__(self, settings: RegistrantSettings, connect: Callable[[RegistrantSettings], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self._settings = settings
        self._connect = connect or _connect_pg8000
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._conn: Any = None
        self._retry_at: float | None = None
        self._remembered: OrderedDict[str, str] = OrderedDict()

    def __repr__(self) -> str:
        """로그나 오류 화면에 객체가 찍혀도 비밀번호가 보이지 않게 접속 대상만 보여 준다."""
        return f"Registrants({self._settings.describe()})"

    # ── 접속과 질의 ──────────────────────────────────────────────────────────────────────────────────────────────────
    def _where(self) -> str:
        """로그에 남길 접속 대상을 한 줄로 만든다. 비밀번호는 넣지 않는다."""
        s = self._settings
        return f"{s.host}:{s.port}/{s.database} as {s.user}"

    def _open(self) -> Any:
        """새로 접속하고 테이블과 인덱스가 없으면 만든다. 접속할 때마다 하므로 데이터베이스를 새로 만들어도 따로 준비할 것이 없다.
        준비하다가 실패하면 접속을 닫고 예외를 그대로 던진다."""
        conn = self._connect(self._settings)
        try:
            conn.run(SQL_CREATE_TABLE)
            conn.run(SQL_CREATE_INDEX)
        except BaseException:
            self._drop(conn)
            raise
        return conn

    @staticmethod
    def _drop(conn: Any) -> None:
        """더 쓰지 않을 접속을 닫는다. 예외를 던지지 않는다."""
        try:
            conn.close()
        except Exception:
            # 이미 끊긴 접속은 닫다가 실패해도 된다
            pass

    def _fail(self, exc: BaseException) -> RegistryUnavailable:
        """데이터베이스를 쓸 수 없게 된 것을 로그에 남기고, 호출하는 쪽이 던질 예외를 만들어 반환한다.
        ``RETRY_AFTER_S``초 동안은 다시 접속하지 않게 한다. 그동안 온 요청은 기다리지 않고 바로 거절된다."""
        self._retry_at = self._clock() + RETRY_AFTER_S
        log.warning("registrants: cannot ask the registry at %s (%s %s); requests that need it are refused for %ss",
                    self._where(), type(exc).__name__, _sqlstate(exc), int(RETRY_AFTER_S))
        return RegistryUnavailable(UNAVAILABLE_ERROR)

    def _ask(self, sql: str, **params: Any) -> list:
        """SQL 하나를 실행하고 결과 행을 반환한다. 데이터베이스에 가는 모든 조회와 기록이 여기를 지난다.
        쓰던 접속에서 실패하면 한 번 다시 접속해서 실행한다. 그래도 안 되거나 새 접속이 실패하면 ``RegistryUnavailable``을 던진다.
        실패한 뒤 ``RETRY_AFTER_S``초 동안은 접속해 보지 않고 바로 같은 예외를 던진다.
        호출하는 쪽이 ``self._lock``을 잡고 있어야 한다.

        Run one statement under the lock. Caller must hold ``self._lock``."""
        if self._retry_at is not None:
            if self._clock() < self._retry_at:
                raise RegistryUnavailable(UNAVAILABLE_ERROR)
            self._retry_at = None
        fresh = self._conn is None
        try:
            if fresh:
                self._conn = self._open()
            return self._conn.run(sql, **params)
        except Exception as exc:
            if self._conn is not None:
                self._drop(self._conn)
                self._conn = None
            if fresh:
                raise self._fail(exc) from None
            log.info("registrants: the connection to %s broke (%s %s); connecting again once",
                     self._where(), type(exc).__name__, _sqlstate(exc))
        try:
            self._conn = self._open()
            return self._conn.run(sql, **params)
        except Exception as exc:
            if self._conn is not None:
                self._drop(self._conn)
                self._conn = None
            raise self._fail(exc) from None

    def _remember(self, key: str, person: str) -> None:
        """확인한 등록자를 메모리에 기억한다. 같은 사람이 같은 실행을 다시 열 때 데이터베이스를 조회하지 않게 한다.
        ``REMEMBER_MAX``개를 넘으면 가장 오래 쓰지 않은 것부터 잊는다."""
        self._remembered[key] = person
        self._remembered.move_to_end(key)
        while len(self._remembered) > REMEMBER_MAX:
            self._remembered.popitem(last=False)

    # ── 공개 메서드 ──────────────────────────────────────────────────────────────────────────────────────────────────
    def start(self, wait_s: float = 0.0) -> bool:
        """접속해서 테이블과 인덱스가 없으면 만든다. 준비되면 True다. 예외를 던지지 않는다.
        데이터베이스가 아직 뜨는 중이면 ``wait_s``초까지 ``START_RETRY_S``초마다 다시 접속해 본다.
        비밀번호가 틀린 것처럼 서버가 다른 답을 하면 바로 멈춘다.

        A second call on a working connection only pings. The last failure starts the back-off like any other;
        the tries inside the wait do not. ``wait_s`` of 0 (or negative, or not a finite number) tries once, as
        before the wait existed. The deadline is ``wait_s`` after the first try began, so one try that hits the
        driver's timeout counts towards it; the whole call can take ``wait_s`` plus one ``TIMEOUT_S``."""
        try:
            wait = float(wait_s)
        except (TypeError, ValueError):
            wait = 0.0
        if not math.isfinite(wait) or wait < 0:
            wait = 0.0
        began = self._clock()
        waiting = False
        while True:
            with self._lock:
                try:
                    if self._conn is not None:
                        # 이미 접속했거나, 기다리는 사이에 다른 요청이 접속했다
                        self._ask(SQL_PING)
                        return True
                    try:
                        self._conn = self._open()
                    except Exception as exc:
                        failure: Exception = exc
                    else:
                        self._retry_at = None
                        return True
                except RegistryUnavailable:
                    return False
                except Exception as exc:
                    # 예상하지 못한 실패도 시작을 막지 않는다. 요청은 조회할 수 없다는 답으로 거절된다
                    self._fail(exc)
                    return False
                left = began + wait - self._clock()
                if left <= 0 or _sqlstate(failure) not in ("-", STARTING_UP):
                    self._fail(failure)
                    return False
                if not waiting:
                    waiting = True
                    log.info("registrants: the database at %s does not answer yet: waiting up to %ss",
                             self._where(), f"{wait:g}")
            # 기다리는 동안에는 잠금을 놓는다
            self._sleep(min(START_RETRY_S, left))

    def ping(self) -> None:
        """지금 데이터베이스를 쓸 수 있는지 확인한다. 쓸 수 있으면 아무것도 반환하지 않는다.
        쓸 수 없으면 ``RegistryUnavailable``을 던진다."""
        with self._lock:
            self._ask(SQL_PING)

    def record(self, key: str, person: str) -> None:
        """기록 키의 등록자를 적는다. 이미 있는 키면 등록자를 바꾸고 WARNING을 남긴다.
        키가 비었거나 ``KEY_MAX``자를 넘거나, 사람 id가 ``clean_person``을 그대로 통과하지 못하면 ``ValueError``를 던진다."""
        if _clean_key(key) is None:
            raise ValueError("registry key must be 1 to 200 printable characters")
        if not isinstance(person, str) or clean_person(person) != person:
            raise ValueError("person is not a clean person id")
        with self._lock:
            rows = self._ask(SQL_RECORD, key=key, person=person)
            self._remember(key, person)
        replaced = bool(rows and rows[0] and rows[0][0])
        if replaced:
            log.warning("registrants: key %s had a registrant already (left over from a deleted run); replaced", key)

    def is_registrant(self, key: str, person: str) -> bool:
        """그 사람이 기록 키를 등록했는지 확인한다.
        기억해 둔 등록자가 요청한 사람과 같을 때만 데이터베이스를 조회하지 않는다.
        남의 키와 없는 키는 똑같이 한 번 조회하고, 조회할 수 없으면 똑같이 ``RegistryUnavailable``을 던진다.
        저장할 수 없는 키나 사람 id로 쓸 수 없는 문자면 조회하지 않고 False다.

        The one path for every pair that is not a remembered (key, asker) match keeps "another person's run" and
        "no such run" alike in time and in failure: a guard built on this method cannot be used to learn that a
        run exists. A row removed by hand stays True for its registrant until the web pod restarts."""
        if _clean_key(key) is None or not isinstance(person, str) or clean_person(person) != person:
            return False
        with self._lock:
            if self._remembered.get(key) == person:
                self._remembered.move_to_end(key)
                return True
            rows = self._ask(SQL_PERSON_OF, key=key)
            if rows and rows[0][0] == person:
                self._remember(key, person)
                return True
            return False

    def person_of(self, key: str) -> str | None:
        """기록 키의 등록자를 반환한다. 기록이 없으면 None이다.
        언제나 데이터베이스를 조회한다. 저장할 수 없는 키는 조회하지 않고 None이다.

        Never answered from memory (see ``is_registrant``). A key already remembered is brought up to date with the
        answer; a key not remembered is not added."""
        if _clean_key(key) is None:
            return None
        with self._lock:
            rows = self._ask(SQL_PERSON_OF, key=key)
            person = rows[0][0] if rows else None
            if key in self._remembered:
                if person is None:
                    self._remembered.pop(key, None)
                else:
                    self._remember(key, person)
            return person

    def keys_of(self, person: str) -> frozenset[str]:
        """그 사람이 등록한 모든 기록 키를 반환한다. 실행 목록에서 본인이 등록한 실행만 남길 때 쓴다.
        빈 집합이면 등록한 것이 없거나 사람 id로 쓸 수 없는 값이다. 조회할 수 없으면 ``RegistryUnavailable``을 던진다."""
        if not isinstance(person, str) or clean_person(person) != person:
            return frozenset()
        with self._lock:
            rows = self._ask(SQL_KEYS_OF, person=person)
        return frozenset(r[0] for r in rows)

    def everyone(self) -> dict[str, str]:
        """모든 기록을 키와 등록자의 dict로 반환한다. 관리자 페이지가 쓴다."""
        with self._lock:
            rows = self._ask(SQL_EVERYONE)
        return {r[0]: r[1] for r in rows}

    def forget(self, key: str) -> None:
        """기록 키의 기록을 지운다. 없으면 아무 일도 하지 않는다."""
        if _clean_key(key) is None:
            return
        with self._lock:
            self._remembered.pop(key, None)
            self._ask(SQL_FORGET, key=key)

    def close(self) -> None:
        """접속을 닫는다. 예외를 던지지 않는다."""
        with self._lock:
            if self._conn is not None:
                self._drop(self._conn)
                self._conn = None
