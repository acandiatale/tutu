"""Tests of sbmig.web.registrants (v2.1z-ei, contract sections 0 to 2): no database, no network.

The real-PostgreSQL proof is out/scratch/owner/ei-store/realdb.py (run by hand; it needs Docker).
"""
from __future__ import annotations

import ast
import inspect
import logging
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from sbmig.web import registrants as R
from sbmig.web.registrants import (
    CONFIG_ERROR,
    RegistrantSettings,
    Registrants,
    RegistrantsConfigError,
    RegistryUnavailable,
    clean_person,
)

from .registrants_fake import FakeRegistrants

ROOT = Path(__file__).resolve().parents[2]
SECRET = "Throwaway-Pw-9f3e"          # made-up; must never appear in a log, a repr or an exception text
SETTINGS = RegistrantSettings(host="db.example.invalid", port=5432, database="sbmig", user="sbmig_web",
                              password=SECRET)


# ── fakes ────────────────────────────────────────────────────────────────────────────────────────────────────────────
class DriverError(Exception):
    """Shaped like pg8000.exceptions.DatabaseError: args[0] is the server's field dict."""


class Db:
    """The rows of one fake server, shared by every connection made to it."""

    def __init__(self) -> None:
        self.rows: dict[str, str] = {}
        self.tables = False
        self.index = False
        self.connects = 0
        self.statements: list[tuple[str, dict]] = []
        self.refuse_connect = False


class FakeConn:
    def __init__(self, db: Db, fail_next: int = 0, delay: float = 0.0) -> None:
        self.db = db
        self.fail_next = fail_next
        self.delay = delay
        self.closed = False

    def run(self, sql: str, **params):
        if self.closed:
            raise DriverError("network error on a closed connection")
        if self.fail_next:
            self.fail_next -= 1
            raise DriverError({"S": "FATAL", "C": "57P01", "M": f"terminating connection {SECRET} person-a"})
        self.db.statements.append((sql, dict(params)))
        if self.delay:
            time.sleep(self.delay)
        rows = self.db.rows
        if sql == R.SQL_CREATE_TABLE:
            self.db.tables = True
            return []
        if sql == R.SQL_CREATE_INDEX:
            self.db.index = True
            return []
        assert self.db.tables, "a statement ran before the table was ensured"
        if sql == R.SQL_PING:
            return [[1]]
        if sql == R.SQL_RECORD:
            prior = 1 if params["key"] in rows else 0
            rows[params["key"]] = params["person"]
            return [[prior]]
        if sql == R.SQL_PERSON_OF:
            return [[rows[params["key"]]]] if params["key"] in rows else []
        if sql == R.SQL_KEYS_OF:
            return [[k] for k, p in rows.items() if p == params["person"]]
        if sql == R.SQL_EVERYONE:
            return [[k, p] for k, p in rows.items()]
        if sql == R.SQL_FORGET:
            rows.pop(params["key"], None)
            return []
        raise AssertionError(f"unexpected SQL: {sql}")

    def close(self) -> None:
        self.closed = True


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make(db: Db | None = None, clock: Clock | None = None, conns: list | None = None, **conn_kw):
    db = db or Db()
    made: list[FakeConn] = [] if conns is None else conns

    def connect(settings):
        assert settings is SETTINGS
        db.connects += 1
        if db.refuse_connect:
            raise DriverError({"S": "FATAL", "C": "28P01", "M": f"password authentication failed {SECRET}"})
        c = FakeConn(db, **conn_kw)
        made.append(c)
        return c

    store = Registrants(SETTINGS, connect=connect, clock=clock or Clock())
    return store, db, made


# ── clean_person ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, expected", [
    ("person-a", "person-a"),
    ("  person-a\t", "person-a"),
    ("\ufeffperson-a", "person-a"),
    ("\u3000person-a\u00a0\ufeff ", "person-a"),
    ("person\u00a0a", "person\u00a0a"),
    ("홍길동", "홍길동"),
    ("x'; drop table run_registrant; --", "x'; drop table run_registrant; --"),
    ('a"b\\c', 'a"b\\c'),
    ("caf%C3%A9", "caf%C3%A9"),                      # never percent-decoded
    ("\U0001d4b3\U0001f600", "\U0001d4b3\U0001f600"),  # 4-byte characters are kept
    ("a" * 128, "a" * 128),
    ("a b", "a b"),
])
def test_clean_person_keeps_the_text_exactly(text, expected):
    assert clean_person(text) == expected


@pytest.mark.parametrize("text", [
    None, "", "   ", "\ufeff", "a" * 129, "a\x00b", "a\nb", "a\x1bb", "a\u200bb", "a\u2028b", "a\ud800b",
    "a\ue000b", "a\u0378b", 42,
])
def test_clean_person_refuses(text):
    assert clean_person(text) is None


def test_clean_person_refuses_a_text_holding_the_session_value():
    assert clean_person("person-a EXAMPLE-SESSION-ID", session="EXAMPLE-SESSION-ID") is None
    assert clean_person("person-a", session="EXAMPLE-SESSION-ID") == "person-a"
    assert clean_person("person-a", session="") == "person-a"


def test_unsafe_categories_are_the_sso_modules():
    from sbmig.web import sso
    assert R._UNSAFE_CATEGORIES == sso._UNSAFE_CATEGORIES


# ── settings ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_settings_off_when_host_unset_or_blank():
    assert RegistrantSettings.from_env({}) is None
    assert RegistrantSettings.from_env({R.HOST_ENV: "  ", R.PASSWORD_ENV: SECRET}) is None


def test_settings_defaults_and_values():
    s = RegistrantSettings.from_env({R.HOST_ENV: "sbmig-db", R.PASSWORD_ENV: SECRET})
    assert (s.host, s.port, s.database, s.user, s.password) == ("sbmig-db", 5432, "sbmig", "sbmig_web", SECRET)
    s = RegistrantSettings.from_env({R.HOST_ENV: "10.0.0.9", R.PORT_ENV: "6543", R.NAME_ENV: "other_db",
                                     R.USER_ENV: "role_2", R.PASSWORD_ENV: f" {SECRET} "})
    assert (s.host, s.port, s.database, s.user, s.password) == ("10.0.0.9", 6543, "other_db", "role_2", f" {SECRET} ")


@pytest.mark.parametrize("name, value", [
    (R.HOST_ENV, "db host"), (R.HOST_ENV, "db/x"), (R.HOST_ENV, "h" * 256),
    (R.PORT_ENV, "0"), (R.PORT_ENV, "65536"), (R.PORT_ENV, "54x"), (R.PORT_ENV, "\uff15\uff14"), (R.PORT_ENV, "-1"),
    (R.NAME_ENV, "sbmig-db"), (R.NAME_ENV, "a" * 64), (R.NAME_ENV, "x;drop"),
    (R.USER_ENV, "web user"), (R.USER_ENV, "u" * 64), (R.USER_ENV, "rôle"),
    (R.PASSWORD_ENV, ""), (R.PASSWORD_ENV, "   "), (R.PASSWORD_ENV, "pw\x00zz"),
])
def test_settings_refuse_a_wrong_value_naming_the_variable_not_the_value(name, value):
    env = {R.HOST_ENV: "sbmig-db", R.PASSWORD_ENV: SECRET, name: value}
    with pytest.raises(RegistrantsConfigError) as info:
        RegistrantSettings.from_env(env)
    text = str(info.value)
    assert text.startswith(CONFIG_ERROR) and name in text
    if value.strip():
        assert value not in text
    assert SECRET not in text


def test_settings_missing_password():
    with pytest.raises(RegistrantsConfigError, match=rf"^{CONFIG_ERROR}: {R.PASSWORD_ENV} is required"):
        RegistrantSettings.from_env({R.HOST_ENV: "sbmig-db"})


def test_no_password_in_repr_or_describe():
    s = RegistrantSettings.from_env({R.HOST_ENV: "sbmig-db", R.PASSWORD_ENV: SECRET})
    for text in (repr(s), str(s), s.describe(), repr(Registrants(s, connect=lambda _s: None))):
        assert SECRET not in text
    assert s.describe() == "host sbmig-db, port 5432, database sbmig, role sbmig_web"


def test_settings_names_are_not_env_pins(tmp_path):
    from sbmig.web.contract import env_pin_names
    env = {n: "x" for n in R.ALL_ENVS}
    picked = env_pin_names(tmp_path, [], env)
    assert not set(R.ALL_ENVS) & set(picked)
    assert not any(n.startswith("SBMIG_DB_") for n in R.ALL_ENVS)


# ── the methods against a fake connection ────────────────────────────────────────────────────────────────────────────
def test_start_creates_table_and_index_and_twice_is_harmless():
    store, db, made = make()
    assert store.start() is True
    assert db.tables and db.index and db.connects == 1
    assert store.start() is True
    assert db.connects == 1
    store.close()
    assert made[0].closed
    store.close()


def test_record_person_of_keys_of_everyone_forget():
    store, db, _ = make()
    store.start()
    store.record("run-1", "person-a")
    store.record("run-2", "person-a")
    store.record("rem:r9", "person-b")
    assert store.person_of("run-1") == "person-a"
    assert store.person_of("rem:r9") == "person-b"
    assert store.person_of("run-unknown") is None
    assert store.keys_of("person-a") == frozenset({"run-1", "run-2"})
    assert store.keys_of("person-c") == frozenset()
    assert store.everyone() == {"run-1": "person-a", "run-2": "person-a", "rem:r9": "person-b"}
    store.forget("run-2")
    store.forget("run-never")
    assert store.keys_of("person-a") == frozenset({"run-1"})
    assert store.person_of("run-2") is None
    store.ping()


def test_values_are_only_bound_parameters():
    store, db, _ = make()
    hostile = ["x'; drop table run_registrant; --", "a\"b", "\U0001f600" * 128, "a" * 128, "$1 :key %s {0}"]
    for i, person in enumerate(hostile):
        store.record(f"run-{i}'--", person)
        assert store.keys_of(person) == frozenset({f"run-{i}'--"})
    for sql, params in db.statements:
        assert sql in {R.SQL_CREATE_TABLE, R.SQL_CREATE_INDEX, R.SQL_RECORD, R.SQL_KEYS_OF}
        for value in params.values():
            assert value not in sql


@pytest.mark.parametrize("key", ["", "k" * 201, "run\x00", "run\n1", "a\ud800", None, 7])
def test_record_refuses_a_bad_key(key):
    store, db, _ = make()
    with pytest.raises(ValueError):
        store.record(key, "person-a")
    assert db.connects == 0


@pytest.mark.parametrize("person", ["", " person-a", "person-a ", "a" * 129, "a\x00b", "a\u200bb", None, 1])
def test_record_refuses_a_person_clean_person_would_change(person):
    store, db, _ = make()
    with pytest.raises(ValueError):
        store.record("run-1", person)
    assert db.connects == 0


def test_bad_key_or_person_never_reaches_the_database():
    store, db, _ = make()
    db.refuse_connect = True
    assert store.person_of("run\x00") is None
    assert store.person_of("x" * 5000) is None
    assert store.keys_of("a\x00") == frozenset()
    store.forget("")
    assert db.connects == 0


def test_record_on_an_existing_key_replaces_and_warns_without_the_person(caplog):
    store, db, _ = make()
    store.record("run-1", "person-a")
    with caplog.at_level(logging.DEBUG, logger="sbmig.web.registrants"):
        store.record("run-1", "person-b")
    assert store.person_of("run-1") == "person-b"
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "run-1" in warnings[0].getMessage()
    assert "person-a" not in caplog.text and "person-b" not in caplog.text


def asked(db: Db, since: int) -> list[str]:
    return [sql for sql, _ in db.statements[since:]]


def test_person_of_always_asks():
    store, db, _ = make()
    store.record("run-1", "person-a")
    n = len(db.statements)
    assert store.person_of("run-1") == "person-a"
    assert store.person_of("run-1") == "person-a"
    assert store.person_of("run-2") is None
    assert asked(db, n) == [R.SQL_PERSON_OF] * 3


def test_person_of_brings_a_remembered_key_up_to_date_and_adds_none():
    store, db, _ = make()
    store.record("run-1", "person-a")
    db.rows["run-1"] = "person-b"             # changed behind the store's back
    db.rows["run-2"] = "person-c"
    assert store.person_of("run-1") == "person-b"
    assert store.person_of("run-2") == "person-c"
    assert dict(store._remembered) == {"run-1": "person-b"}
    del db.rows["run-1"]
    assert store.person_of("run-1") is None
    assert "run-1" not in store._remembered


def test_is_registrant_answers_the_registrant_from_memory():
    store, db, _ = make()
    store.record("run-1", "person-a")
    n = len(db.statements)
    assert store.is_registrant("run-1", "person-a") is True
    assert store.is_registrant("run-1", "person-a") is True
    assert asked(db, n) == []


def test_is_registrant_asks_once_each_time_for_another_persons_key_and_a_missing_key():
    store, db, _ = make()
    store.record("run-1", "person-a")
    n = len(db.statements)
    for _ in range(2):
        assert store.is_registrant("run-1", "person-b") is False
        assert asked(db, n) == [R.SQL_PERSON_OF]
        n = len(db.statements)
    for _ in range(2):
        assert store.is_registrant("run-none", "person-b") is False
        assert asked(db, n) == [R.SQL_PERSON_OF]
        n = len(db.statements)


def test_is_registrant_remembers_a_positive_database_answer():
    store, db, _ = make()
    store.start()
    db.rows["run-1"] = "person-a"
    n = len(db.statements)
    assert store.is_registrant("run-1", "person-a") is True
    assert asked(db, n) == [R.SQL_PERSON_OF]
    n = len(db.statements)
    assert store.is_registrant("run-1", "person-a") is True
    assert asked(db, n) == []


def test_is_registrant_refuses_unstorable_texts_without_asking():
    store, db, _ = make()
    db.refuse_connect = True
    for key, person in (("run\x00", "person-a"), ("x" * 5000, "person-a"), ("", "person-a"),
                        ("run-1", " person-a"), ("run-1", "a\x00"), ("run-1", None), (None, "person-a")):
        assert store.is_registrant(key, person) is False
    assert db.connects == 0


def test_database_down_another_persons_remembered_key_fails_like_a_missing_key():
    clock = Clock()
    store, db, made = make(clock=clock)
    store.record("run-1", "person-a")
    made[0].fail_next = 5
    db.refuse_connect = True
    with pytest.raises(RegistryUnavailable):
        store.is_registrant("run-1", "person-b")
    with pytest.raises(RegistryUnavailable):
        store.is_registrant("run-none", "person-b")
    assert store.is_registrant("run-1", "person-a") is True
    clock.now += R.RETRY_AFTER_S
    with pytest.raises(RegistryUnavailable) as other:
        store.is_registrant("run-1", "person-b")
    clock.now += R.RETRY_AFTER_S
    with pytest.raises(RegistryUnavailable) as missing:
        store.is_registrant("run-none", "person-b")
    assert str(other.value) == str(missing.value) == R.UNAVAILABLE_ERROR


def test_a_row_removed_by_hand_stays_true_for_its_registrant_until_restart():
    # known and documented: memory is not checked against the table
    store, db, _ = make()
    store.record("run-1", "person-a")
    del db.rows["run-1"]
    assert store.is_registrant("run-1", "person-a") is True
    assert store.is_registrant("run-1", "person-b") is False
    fresh, _db2, _ = make(db=db)
    assert fresh.is_registrant("run-1", "person-a") is False


def test_forget_then_is_registrant_asks_again():
    store, db, _ = make()
    store.record("run-1", "person-a")
    store.forget("run-1")
    n = len(db.statements)
    assert store.is_registrant("run-1", "person-a") is False
    assert asked(db, n) == [R.SQL_PERSON_OF]


def test_record_replacing_the_registrant_updates_memory():
    store, db, _ = make()
    store.record("run-1", "person-a")
    store.record("run-1", "person-b")
    n = len(db.statements)
    assert store.is_registrant("run-1", "person-b") is True
    assert asked(db, n) == []
    assert store.is_registrant("run-1", "person-a") is False
    assert asked(db, n) == [R.SQL_PERSON_OF]


def test_remembered_answers_are_bounded(monkeypatch):
    monkeypatch.setattr(R, "REMEMBER_MAX", 3)
    store, db, _ = make()
    for i in range(5):
        store.record(f"run-{i}", "person-a")
    assert list(store._remembered) == ["run-2", "run-3", "run-4"]
    n = len(db.statements)
    assert store.is_registrant("run-0", "person-a") is True
    assert asked(db, n) == [R.SQL_PERSON_OF]
    assert len(store._remembered) == 3


# ── unavailable, reconnect, back-off ─────────────────────────────────────────────────────────────────────────────────
def test_connect_failure_start_false_then_every_method_unavailable_and_back_off():
    clock = Clock()
    store, db, _ = make(clock=clock)
    db.refuse_connect = True
    assert store.start() is False
    assert db.connects == 1
    for call in (store.ping, lambda: store.record("run-1", "person-a"), lambda: store.person_of("run-1"),
                 lambda: store.is_registrant("run-1", "person-a"),
                 lambda: store.keys_of("person-a"), store.everyone, lambda: store.forget("run-1")):
        with pytest.raises(RegistryUnavailable):
            call()
    assert db.connects == 1, "no new attempt inside the back-off"
    clock.now += R.RETRY_AFTER_S - 0.01
    with pytest.raises(RegistryUnavailable):
        store.ping()
    assert db.connects == 1
    clock.now += 0.02
    with pytest.raises(RegistryUnavailable):
        store.ping()
    assert db.connects == 2, "one new attempt after the back-off, and it failed: a new back-off"
    with pytest.raises(RegistryUnavailable):
        store.ping()
    assert db.connects == 2
    db.refuse_connect = False
    clock.now += R.RETRY_AFTER_S
    store.ping()
    assert db.connects == 3
    store.record("run-1", "person-a")
    assert store.person_of("run-1") == "person-a"


def test_broken_connection_is_survived_by_one_reconnect():
    store, db, made = make()
    assert store.start()
    store.record("run-1", "person-a")
    store._remembered.clear()
    made[0].fail_next = 1                     # the server was restarted under a working connection
    assert store.person_of("run-1") == "person-a"
    assert db.connects == 2 and made[0].closed and not made[1].closed


def test_second_failure_raises_and_starts_the_back_off():
    clock = Clock()
    store, db, made = make(clock=clock)
    assert store.start()
    made[0].fail_next = 1
    db.refuse_connect = True
    with pytest.raises(RegistryUnavailable):
        store.everyone()
    assert db.connects == 2
    with pytest.raises(RegistryUnavailable):
        store.everyone()
    assert db.connects == 2
    db.refuse_connect = False
    clock.now += R.RETRY_AFTER_S
    assert store.everyone() == {}


def test_failure_on_a_fresh_connection_is_not_retried():
    store, db, made = make(fail_next=3)       # the table statement fails on every new connection
    assert store.start() is False
    assert db.connects == 1 and made[0].closed


def test_reconnect_whose_query_fails_again_raises():
    store, db, made = make()
    assert store.start()
    made[0].fail_next = 1

    real_open = store._open

    def open_then_break():
        c = real_open()
        c.fail_next = 1
        return c

    store._open = open_then_break
    with pytest.raises(RegistryUnavailable):
        store.ping()
    assert db.connects == 2 and store._conn is None


def test_no_secret_person_or_driver_text_in_logs_or_exceptions(caplog):
    clock = Clock()
    store, db, made = make(clock=clock)
    with caplog.at_level(logging.DEBUG):
        store.record("run-1", "person-a")
        made[0].fail_next = 2
        store._remembered.clear()
        db.refuse_connect = True
        with pytest.raises(RegistryUnavailable) as info:
            store.person_of("run-1")
        clock.now += R.RETRY_AFTER_S
        db.refuse_connect = False
        assert store.start() is True
        store.keys_of("person-a")
    exc = info.value
    assert str(exc) == R.UNAVAILABLE_ERROR
    assert exc.__cause__ is None and exc.__suppress_context__
    for text in (caplog.text, str(exc), repr(exc)):
        assert SECRET not in text
        assert "person-a" not in text
        assert "terminating connection" not in text and "password authentication" not in text
    assert "28P01" in caplog.text and "DriverError" in caplog.text
    assert "db.example.invalid:5432/sbmig as sbmig_web" in caplog.text


def test_start_never_raises_even_on_an_unexpected_error():
    def boom(_settings):
        raise KeyError("x")

    store = Registrants(SETTINGS, connect=boom, clock=Clock())
    assert store.start() is False
    store.close()


def test_two_threads_never_share_a_half_read_answer():
    store, db, _ = make(delay=0.02)
    for i in range(8):
        db.rows[f"run-{i}"] = f"person-{i}"
    store.start()
    got: dict[int, list] = {}
    errors: list[BaseException] = []

    def worker(i: int) -> None:
        try:
            got[i] = [store.keys_of(f"person-{i}") for _ in range(3)]
            assert store.is_registrant(f"run-{i}", f"person-{i}")
            assert not store.is_registrant(f"run-{(i + 1) % 8}", f"person-{i}")
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors
    for i in range(8):
        assert got[i] == [frozenset({f"run-{i}"})] * 3


def test_concurrent_calls_are_serialised_on_the_one_connection():
    active = 0
    peak = 0
    guard = threading.Lock()

    class Probe(FakeConn):
        def run(self, sql, **params):
            nonlocal active, peak
            with guard:
                active += 1
                peak = max(peak, active)
            try:
                time.sleep(0.005)
                return super().run(sql, **params)
            finally:
                with guard:
                    active -= 1

    db = Db()
    store = Registrants(SETTINGS, connect=lambda s: Probe(db), clock=Clock())
    store.start()
    threads = [threading.Thread(target=lambda: [store.ping() for _ in range(10)]) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert peak == 1


# ── the default driver seam ──────────────────────────────────────────────────────────────────────────────────────────
def test_default_connect_uses_pg8000_native_with_the_timeout(monkeypatch):
    seen = {}

    class Conn:
        def __init__(self, user, **kw):
            seen.update(user=user, **kw)

        def run(self, sql, **params):
            return [[1]]

        def close(self):
            pass

    native = types.ModuleType("pg8000.native")
    native.Connection = Conn
    pkg = types.ModuleType("pg8000")
    pkg.native = native
    monkeypatch.setitem(sys.modules, "pg8000", pkg)
    monkeypatch.setitem(sys.modules, "pg8000.native", native)
    assert Registrants(SETTINGS).start() is True
    assert seen == {"user": "sbmig_web", "host": "db.example.invalid", "port": 5432, "database": "sbmig",
                    "password": SECRET, "timeout": R.TIMEOUT_S, "application_name": R.APPLICATION_NAME}
    assert R.TIMEOUT_S == 3.0 and R.RETRY_AFTER_S == 5.0 and R.REMEMBER_MAX == 10_000


def test_importing_the_module_does_not_import_the_driver():
    code = ("import sys, sbmig.web.registrants as r; "
            "r.RegistrantSettings.from_env({}); "
            "assert 'pg8000' not in sys.modules, sorted(m for m in sys.modules if 'pg8000' in m)")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr


# ── SQL is constant text ─────────────────────────────────────────────────────────────────────────────────────────────
_SQL_WORDS = ("select ", "insert ", "update ", "delete ", "create ", "drop ", " from ", " where ", "alter ")


def test_sql_is_only_module_level_constant_text():
    source = Path(inspect.getfile(R)).read_text(encoding="utf-8")
    tree = ast.parse(source)
    constants = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id.startswith("SQL_"):
                assert isinstance(node.value, ast.Constant) and isinstance(node.value.value, str), node.targets[0].id
                constants[node.targets[0].id] = node.value.value
    assert {"SQL_CREATE_TABLE", "SQL_CREATE_INDEX", "SQL_RECORD", "SQL_PERSON_OF", "SQL_KEYS_OF", "SQL_EVERYONE",
            "SQL_FORGET", "SQL_PING"} <= set(constants)
    for name, sql in constants.items():
        assert "%" not in sql and "{" not in sql, name

    def text_parts(node) -> str:
        return " ".join(c.value for c in ast.walk(node) if isinstance(c, ast.Constant) and isinstance(c.value, str))

    for node in ast.walk(tree):
        built = None
        if isinstance(node, ast.JoinedStr):
            built = node
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.Add)):
            built = node
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("format", "join"):
            built = node
        if built is not None:
            text = text_parts(built).lower()
            assert not any(w in text for w in _SQL_WORDS), f"line {node.lineno} builds text that looks like SQL"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("run", "_ask"):
            first = node.args[0] if node.args else None
            assert isinstance(first, ast.Name) and (first.id.startswith("SQL_") or first.id == "sql"), \
                f"line {node.lineno}: a statement that is not a SQL_ constant"


# ── the stand-in stays compatible ────────────────────────────────────────────────────────────────────────────────────
def test_fake_registrants_has_the_same_public_methods():
    public = {n for n, v in vars(Registrants).items() if callable(v) and not n.startswith("_")}
    for name in public:
        real = inspect.signature(getattr(Registrants, name))
        fake = inspect.signature(getattr(FakeRegistrants, name))
        assert list(real.parameters) == list(fake.parameters), name
    fake = FakeRegistrants({"run-1": "person-a"})
    fake.down = True
    with pytest.raises(RegistryUnavailable):
        fake.person_of("run-1")


# ── the wait at start (v2.1z-ej C1) ──────────────────────────────────────────────────────────────────────────────────
NOT_LISTENING = "not-listening"


class Server:
    """A fake server whose answer to each new connection follows a script, then accepts.

    A script item is NOT_LISTENING (the driver's error without SQLSTATE, as for a refused TCP connection) or a SQLSTATE
    the server answers with (``57P03`` starting up, ``28P01`` wrong password)."""

    def __init__(self, script: list[str], forever: str | None = None) -> None:
        self.script = list(script)
        self.forever = forever
        self.db = Db()
        self.clock = Clock()
        self.sleeps: list[float] = []
        self.on_sleep = None

    def connect(self, settings):
        assert settings is SETTINGS
        self.db.connects += 1
        answer = self.script.pop(0) if self.script else self.forever
        if answer == NOT_LISTENING:
            raise DriverError(f"Can't create a connection to host db.example.invalid {SECRET}")
        if answer is not None:
            raise DriverError({"S": "FATAL", "C": answer, "M": f"server says no {SECRET}"})
        return FakeConn(self.db)

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.clock.now += seconds
        if self.on_sleep is not None:
            self.on_sleep()

    def store(self) -> Registrants:
        return Registrants(SETTINGS, connect=self.connect, clock=self.clock, sleep=self.sleep)


def _store_lines(caplog) -> list[tuple[int, str]]:
    return [(r.levelno, r.getMessage()) for r in caplog.records if r.name == R.__name__]


WAITING = ("registrants: the database at db.example.invalid:5432/sbmig as sbmig_web does not answer yet: "
           "waiting up to 45s")


def test_constants_of_the_wait():
    assert R.START_WAIT_S == 45.0 and R.START_RETRY_S == 1.0 and R.STARTING_UP == "57P03"
    assert inspect.signature(Registrants.start).parameters["wait_s"].default == 0.0
    assert inspect.signature(FakeRegistrants.start).parameters["wait_s"].default == 0.0


def test_wait_nothing_listens_three_tries_then_ready(caplog):
    srv = Server([NOT_LISTENING] * 3)
    store = srv.store()
    with caplog.at_level(logging.DEBUG, logger=R.__name__):
        assert store.start(wait_s=45) is True
    assert srv.db.connects == 4 and srv.sleeps == [1.0, 1.0, 1.0] and srv.clock.now == 1003.0
    assert _store_lines(caplog) == [(logging.INFO, WAITING)]
    assert store._retry_at is None
    store.record("run-1", "person-a")                 # no back-off: the store answers at once
    assert SECRET not in caplog.text


def test_wait_nothing_listens_for_the_whole_wait(caplog):
    srv = Server([], forever=NOT_LISTENING)
    store = srv.store()
    with caplog.at_level(logging.DEBUG, logger=R.__name__):
        assert store.start(wait_s=45) is False
    assert srv.clock.now - 1000.0 == 45.0, "the wait ends when wait_s has passed by the injected clock"
    assert srv.db.connects == 46 and srv.sleeps == [1.0] * 45
    lines = _store_lines(caplog)
    assert lines[0] == (logging.INFO, WAITING)
    # the last failure is logged as without a wait: one WARNING, and it starts the back-off
    assert [lv for lv, _ in lines] == [logging.INFO, logging.WARNING]
    assert lines[1][1].startswith("registrants: cannot ask the registry at db.example.invalid:5432/sbmig as "
                                  "sbmig_web (DriverError -)")
    with pytest.raises(RegistryUnavailable):
        store.ping()
    assert srv.db.connects == 46
    assert SECRET not in caplog.text and "Can't create" not in caplog.text


def test_wait_ends_at_once_on_a_wrong_password(caplog):
    srv = Server(["28P01"])
    store = srv.store()
    with caplog.at_level(logging.DEBUG, logger=R.__name__):
        assert store.start(wait_s=45) is False
    assert srv.db.connects == 1 and srv.sleeps == []
    lines = _store_lines(caplog)
    assert len(lines) == 1 and lines[0][0] == logging.WARNING and "(DriverError 28P01)" in lines[0][1]


def test_wait_ends_at_once_on_another_answer_after_waiting_began(caplog):
    srv = Server([NOT_LISTENING, "57P03", "3D000"])
    store = srv.store()
    with caplog.at_level(logging.DEBUG, logger=R.__name__):
        assert store.start(wait_s=45) is False
    assert srv.db.connects == 3 and srv.sleeps == [1.0, 1.0]
    assert [lv for lv, _ in _store_lines(caplog)] == [logging.INFO, logging.WARNING]
    assert "(DriverError 3D000)" in caplog.text


def test_wait_starting_up_twice_then_ready(caplog):
    srv = Server(["57P03", "57P03"])
    store = srv.store()
    with caplog.at_level(logging.DEBUG, logger=R.__name__):
        assert store.start(wait_s=45) is True
    assert srv.db.connects == 3 and srv.sleeps == [1.0, 1.0]
    assert _store_lines(caplog) == [(logging.INFO, WAITING)]
    assert srv.db.tables and srv.db.index


@pytest.mark.parametrize("wait_s", [0, 0.0, -5, float("nan"), float("inf"), None, "x"])
def test_no_wait_tries_once_as_before(caplog, wait_s):
    srv = Server([], forever=NOT_LISTENING)
    store = srv.store()
    with caplog.at_level(logging.DEBUG, logger=R.__name__):
        assert store.start(wait_s) is False
    assert srv.db.connects == 1 and srv.sleeps == []
    assert [lv for lv, _ in _store_lines(caplog)] == [logging.WARNING]


def test_no_wait_by_default_and_a_working_connection_only_pings():
    srv = Server([NOT_LISTENING])
    store = srv.store()
    assert store.start() is False and srv.db.connects == 1 and srv.sleeps == []
    srv.clock.now += R.RETRY_AFTER_S
    assert store.start(wait_s=45) is True and srv.db.connects == 2
    before = len(srv.db.statements)
    assert store.start(wait_s=45) is True
    assert srv.db.connects == 2 and [s for s, _ in srv.db.statements[before:]] == [R.SQL_PING]


def test_the_last_try_is_at_the_deadline_and_a_short_rest_is_slept_short():
    srv = Server([], forever=NOT_LISTENING)
    store = srv.store()
    assert store.start(wait_s=2.5) is False
    assert srv.sleeps == [1.0, 1.0, 0.5] and srv.db.connects == 4 and srv.clock.now == 1002.5


def test_a_slow_failing_try_counts_towards_the_deadline():
    srv = Server([], forever=NOT_LISTENING)
    real = srv.connect

    def slow(settings):
        srv.clock.now += R.TIMEOUT_S              # the driver waited for its timeout
        return real(settings)

    store = Registrants(SETTINGS, connect=slow, clock=srv.clock, sleep=srv.sleep)
    assert store.start(wait_s=10) is False
    assert srv.clock.now - 1000.0 <= 10 + R.TIMEOUT_S
    assert srv.db.connects == 3                     # tries at 0, 4, 8 (each 3 s plus 1 s rest); 12 > 10 ends it


def test_the_lock_is_free_while_sleeping_and_a_request_that_connected_ends_the_wait():
    srv = Server([NOT_LISTENING, NOT_LISTENING], forever=None)
    store = srv.store()
    seen: list[bool] = []

    def during_sleep():
        free = store._lock.acquire(blocking=False)
        seen.append(free)
        if free:
            store._lock.release()
        if len(seen) == 1:
            srv.script.clear()                      # the engine is up now
            store.ping()                            # a request connects first

    srv.on_sleep = during_sleep
    assert store.start(wait_s=45) is True
    assert seen == [True] and srv.db.connects == 2
    assert [s for s, _ in srv.db.statements][-1] == R.SQL_PING


def test_a_request_failing_during_the_wait_does_not_stop_the_wait():
    srv = Server([NOT_LISTENING] * 3)
    store = srv.store()

    def during_sleep():
        if srv.sleeps == [1.0]:
            with pytest.raises(RegistryUnavailable):
                store.ping()                        # fails on its own fresh connection: the back-off starts

    srv.on_sleep = during_sleep
    assert store.start(wait_s=45) is True
    assert store._retry_at is None, "a successful start clears a back-off a request started"
    store.ping()
