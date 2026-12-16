"""v2.1z-ei: the signed-on person read from the SSO validcheck answer (`sbmig.web.sso`).

`SBMIG_SSO_PERSON_ITEM` (default 1, counted after the verdict item) names the item; `person_of_answer` decodes it like
`_answer_items` and judges it with `registrants.clean_person`; `SsoChecker(with_person=True)` keeps it with the cached
verdict; `SsoGuard(person_required=True)` puts it into `scope["sbmig.person"]` or refuses the request. With
`person_required` false nothing of this runs (the existing `tests/web/test_sso.py` passes untouched).
Fakes only: `EXAMPLE-SESSION-ID`, `sso.example.invalid`, persons like `person-a`.
"""
from __future__ import annotations

import asyncio
import logging

import httpx
import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from sbmig.web import sso
from sbmig.web.registrants import PERSON_SCOPE_KEY
from sbmig.web.sso import (
    VALID,
    SsoAnswer,
    SsoChecker,
    SsoClient,
    SsoConfigError,
    SsoGuard,
    SsoSettings,
    person_of_answer,
)

KEY = "EXAMPLE-SESSION-ID"
BASE = "https://sso.example.invalid"
SID = "sid-for-tests-123"
ENV = {sso.BASE_URL_ENV: BASE, sso.VALID_PATH_ENV: "/api/validcheck", sso.REDIRECT_URL_ENV: BASE + "/login",
       sso.COOKIE_ENV: KEY}


def _settings(**extra: str) -> SsoSettings:
    s = SsoSettings.from_env({**ENV, **extra})
    assert s is not None
    return s


def _answer(text: str | bytes, charset: str | None = None) -> SsoAnswer:
    return SsoAnswer(200, text if isinstance(text, bytes) else text.encode("utf-8"), charset=charset)


# ── settings ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_person_item_default_and_value():
    assert _settings().person_item == 1
    assert _settings(**{sso.PERSON_ITEM_ENV: "3"}).person_item == 3
    assert _settings(**{sso.PERSON_ITEM_ENV: " 99 "}).person_item == 99


@pytest.mark.parametrize("bad", ["0", "100", "-1", "1.5", "one", "007", "1,2"])
def test_a_wrong_person_item_refuses_the_start_naming_the_rule_not_the_value(bad):
    with pytest.raises(SsoConfigError) as e:
        _settings(**{sso.PERSON_ITEM_ENV: bad})
    text = str(e.value)
    assert sso.PERSON_ITEM_ENV in text and "1 to 99" in text
    assert f" {bad} " not in text and f"({bad})" not in text


def test_settings_lines_name_the_person_item_by_shape_only():
    line = sso.settings_lines({**ENV, sso.PERSON_ITEM_ENV: "2"})[0]
    assert f"{sso.PERSON_ITEM_ENV}=set" in line and "=2" not in line
    assert f"{sso.PERSON_ITEM_ENV}=unset" in sso.settings_lines(ENV)[0]


def test_describe_is_unchanged_by_the_person_item():
    assert _settings().describe() == _settings(**{sso.PERSON_ITEM_ENV: "2"}).describe()


# ── person_of_answer ─────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("body, item, person, rule", [
    ("OK,person-a,Kim", 1, "person-a", ""),
    ("OK,person-a,Kim", 2, "Kim", ""),
    ("﻿OK, person-a ,Kim", 1, "person-a", ""),
    ("OK,%ED%99%8D", 1, "%ED%99%8D", ""),                 # never percent-decoded: taken as the SSO gives it
    ("OK,user_id=person-a", 1, "user_id=person-a", ""),   # never cut
    ("OK", 1, None, "absent"),
    ("OK,person-a", 2, None, "absent"),
    ("OK,  ,Kim", 1, None, "empty"),
    ("OK," + "p" * 129, 1, None, "too long"),
    ("OK,person\u200ba", 1, None, "unsafe character"),
    ("OK,person\x07a", 1, None, "unsafe character"),
    (f"OK,x{SID}y", 1, None, "session value"),
    ("OK,x%73id-for-tests-123", 1, None, "session value"),   # the session value percent-encoded
])
def test_person_of_answer(body, item, person, rule):
    assert person_of_answer(_answer(body), item, SID) == (person, rule)


def test_person_of_answer_reads_cp949_like_the_user_line():
    body = "OK,홍길동".encode("cp949")
    assert person_of_answer(_answer(body, charset="iso-8859-1"), 1, SID) == ("홍길동", "")


def test_person_of_answer_keeps_128_characters_exactly():
    assert person_of_answer(_answer("OK," + "p" * 128), 1, SID) == ("p" * 128, "")


# ── checker ──────────────────────────────────────────────────────────────────────────────────────────────────────

class _Sso:
    def __init__(self, body: str = "OK,person-a,Kim"):
        self.body = body
        self.calls = 0
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        _, _, sid = request.headers.get("cookie", "").partition("=")
        if sid.startswith("sid-"):
            self.calls += 1
            return httpx.Response(200, text=self.body)
        return httpx.Response(200, text="Unauthenticated,")


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_checker_keeps_the_person_with_the_cached_verdict():
    fake, clock = _Sso(), _Clock()
    settings = _settings()
    checker = SsoChecker(settings, SsoClient(settings, transport=fake.transport), clock=clock, with_person=True)

    async def go():
        first = await checker.check(SID)
        second = await checker.check(SID)
        assert await checker.verdict(SID) == VALID
        clock.now += settings.recheck_seconds + 1
        fake.body = "OK,person-b"
        third = await checker.check(SID)
        await checker.client.aclose()
        return first, second, third

    first, second, third = asyncio.run(go())
    assert first == (VALID, "person-a", "") and second == first
    assert third == (VALID, "person-b", "")
    assert fake.calls == 2          # the cached session did not ask the SSO again


def test_checker_without_with_person_computes_nothing(monkeypatch):
    fake = _Sso()
    settings = _settings()
    checker = SsoChecker(settings, SsoClient(settings, transport=fake.transport))
    monkeypatch.setattr(sso, "person_of_answer", lambda *a, **k: pytest.fail("person read with the registry off"))
    assert asyncio.run(checker.check(SID)) == (VALID, None, "")


def test_checker_names_the_shape_when_there_is_no_person():
    fake = _Sso(body="OK")
    settings = _settings(**{sso.PERSON_ITEM_ENV: "2"})
    checker = SsoChecker(settings, SsoClient(settings, transport=fake.transport), with_person=True)
    v, person, problem = asyncio.run(checker.check(SID))
    assert (v, person) == (VALID, None)
    assert problem == "answer items: 1, item asked: 2, rule failed: absent"


# ── guard ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _guarded(fake: _Sso, person_required: bool, **extra: str):
    settings = _settings(**extra)
    seen: list[dict] = []

    async def echo(request):
        seen.append(dict(request.scope))
        return JSONResponse({"person": request.scope.get(PERSON_SCOPE_KEY, "-")})

    inner = Starlette(routes=[Route("/", echo), Route("/api/x", echo, methods=["GET", "POST"])])
    checker = SsoChecker(settings, SsoClient(settings, transport=fake.transport), with_person=person_required)
    app = SsoGuard(inner, settings, checker, page_paths=("/",), person_required=person_required)
    return app, seen


@pytest.fixture
def logs():
    records: list[logging.LogRecord] = []

    class Catch(logging.Handler):
        def emit(self, record):
            records.append(record)

    lg = logging.getLogger("sbmig.web.sso")
    h = Catch(level=logging.DEBUG)
    old = lg.level
    lg.addHandler(h)
    lg.setLevel(logging.DEBUG)
    yield records
    lg.removeHandler(h)
    lg.setLevel(old)


def test_guard_puts_the_person_into_the_scope():
    app, seen = _guarded(_Sso(), True)
    with TestClient(app) as c:
        r = c.get("/api/x", headers={"cookie": f"{KEY}={SID}"})
    assert r.json() == {"person": "person-a"} and seen[0][PERSON_SCOPE_KEY] == "person-a"


def test_guard_without_person_required_puts_nothing_into_the_scope():
    app, seen = _guarded(_Sso(body="OK"), False)
    with TestClient(app) as c:
        r = c.get("/api/x", headers={"cookie": f"{KEY}={SID}"})
    assert r.status_code == 200 and r.json() == {"person": "-"} and PERSON_SCOPE_KEY not in seen[0]


def test_a_person_key_sent_by_nobody_cannot_be_forged_through_headers():
    app, _seen = _guarded(_Sso(), True)
    with TestClient(app) as c:
        r = c.get("/api/x", headers={"cookie": f"{KEY}={SID}", "sbmig.person": "person-b",
                                     "x-sbmig-person": "person-b"})
    assert r.json() == {"person": "person-a"}


@pytest.mark.parametrize("body", ["OK", "OK,  ", "OK,a\nb", f"OK,{SID}"])
def test_guard_refuses_a_valid_session_without_a_person(body, logs):
    app, seen = _guarded(_Sso(body=body), True)
    with TestClient(app, follow_redirects=False) as c:
        api = c.post("/api/x", headers={"cookie": f"{KEY}={SID}"}, content=b"body")
        page = c.get("/", headers={"cookie": f"{KEY}={SID}"})
        again = c.get("/api/x", headers={"cookie": f"{KEY}={SID}"})
    assert seen == []
    assert api.status_code == 403 and api.json() == {"error": "the SSO answer does not name the signed-on person",
                                                      "code": "no_person", "sso": True}
    assert api.headers["cache-control"] == "no-store" and again.status_code == 403
    assert page.status_code == 403 and "로그인한 사용자를 확인하지 못했습니다" in page.text
    assert "관리자에게 문의해 주시기 바랍니다." in page.text
    warnings = [r.getMessage() for r in logs if r.levelno == logging.WARNING and "signed-on person" in r.getMessage()]
    assert len(warnings) == 1, warnings          # one per session key
    assert "item asked: 1" in warnings[0] and "answer items:" in warnings[0] and "rule failed:" in warnings[0]
    assert SID not in warnings[0] and "a\nb" not in warnings[0]


def test_guard_websocket_without_a_person_is_closed():
    app, _ = _guarded(_Sso(body="OK"), True)
    from starlette.websockets import WebSocketDisconnect
    with TestClient(app) as c, pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws", headers={"cookie": f"{KEY}={SID}"}):
            pass


def test_no_person_value_reaches_a_log_line(logs):
    app, _ = _guarded(_Sso(body="OK,person-secret-id"), True)
    with TestClient(app) as c:
        c.get("/api/x", headers={"cookie": f"{KEY}={SID}"})
    # the `sso user:` line is the operator's own diagnostic and stays as it is; nothing else names the person
    others = [r.getMessage() for r in logs if not r.getMessage().startswith("sso user:")]
    assert not [m for m in others if "person-secret-id" in m]


def test_the_person_item_is_not_pinned_into_the_build_pod_environment():
    from sbmig.core.config import PACKAGE_ROOT
    from sbmig.web.contract import env_pin_names
    names = env_pin_names(PACKAGE_ROOT, [], environ={**ENV, sso.PERSON_ITEM_ENV: "2"})
    assert sso.PERSON_ITEM_ENV not in names
