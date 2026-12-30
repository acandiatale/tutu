"""Company SSO sign-on for the web UI (`sbmig.web.sso`): with SBMIG_SSO_* set, SSO is the only door; off, nothing changes.
Fakes only: the SSO server is an `httpx.MockTransport`, the cookie key is `EXAMPLE-SESSION-ID`, hosts are `*.example.invalid`."""
from __future__ import annotations

import asyncio
import logging
import shutil
import socket
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from typer.testing import CliRunner

import sbmig.core.config as core_config
import sbmig.web.app as app_mod
from sbmig.core.config import PACKAGE_ROOT
from sbmig.web import create_app, sso
from sbmig.web.app import OPEN_ENV, TOKEN_ENV, TokenGuard
from sbmig.web.sso import (
    INVALID,
    UNAVAILABLE,
    VALID,
    SsoAnswer,
    SsoChecker,
    SsoClient,
    SsoConfigError,
    SsoSettings,
    judge,
)

KEY = "EXAMPLE-SESSION-ID"
BASE = "https://sso.example.invalid"
LOGIN = "https://sso.example.invalid/login"
GOOD = "good-session-1"
SECRET = "Zx9SECRETsid0123456789+/=="          # a distinctive value that must never leak (cookie octets only)
TOKEN = "s3cret-token-for-tests"
REJECT = "Unauthenticated"


class FakeSso:
    """The SSO server: answers validcheck / logincheck like the company sample (always HTTP 200, comma text)."""

    def __init__(self, sessions: set[str] | None = None):
        self.sessions = set(sessions if sessions is not None else {GOOD, SECRET})
        self.mode = "normal"          # normal | always (a page that answers 200 to everything) | down | status | markup
        self.status = 200
        self.body: str | None = None
        self.calls: list[httpx.Request] = []
        self.delay = 0.0
        self.down_sids: set[str] = set()      # these session values time out, the others are answered
        self.valid_body: str | bytes = "user01,Kim,DEV"     # the answer for a signed-on session (text or raw bytes)
        self.content_type: str | None = None                # the answer's Content-Type for a signed-on session
        self.transport = httpx.MockTransport(self.handle)

    def sids(self) -> list[str]:
        return [r.headers.get("cookie", "").partition("=")[2] for r in self.calls]

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.mode == "down" or request.headers.get("cookie", "").partition("=")[2] in self.down_sids:
            raise httpx.ConnectTimeout("timed out")
        if self.body is not None:
            return httpx.Response(self.status, text=self.body)
        if self.mode == "always":
            return httpx.Response(200, text="OK,someone")
        key, _, sid = request.headers.get("cookie", "").partition("=")
        if key == KEY and sid in self.sessions:
            if isinstance(self.valid_body, bytes) or self.content_type:
                body = self.valid_body if isinstance(self.valid_body, bytes) else self.valid_body.encode("utf-8")
                headers = {"content-type": self.content_type} if self.content_type else {}
                return httpx.Response(200, content=body, headers=headers)
            return httpx.Response(200, text=self.valid_body)
        return httpx.Response(200, text=f"{REJECT},")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    shutil.copy(PACKAGE_ROOT / "config" / "artifacts.local-e2e.yml", repo / "config" / "artifacts.local-e2e.yml")
    return repo


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (*sso.ALL_ENVS, TOKEN_ENV, OPEN_ENV, "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE"):
        monkeypatch.delenv(name, raising=False)
    # a developer's .env must not switch SSO on or off under the tests
    monkeypatch.setattr(app_mod, "load_dotenv_files", lambda *a, **k: None)
    monkeypatch.setattr(core_config, "load_dotenv_files", lambda *a, **k: None)


@pytest.fixture
def sso_env(monkeypatch):
    values = {sso.BASE_URL_ENV: BASE, sso.VALID_PATH_ENV: "/api/validcheck", sso.LOGIN_PATH_ENV: "/api/logincheck",
              sso.REDIRECT_URL_ENV: LOGIN, sso.COOKIE_ENV: KEY}
    for k, v in values.items():
        monkeypatch.setenv(k, v)
    return values


@pytest.fixture
def logs():
    """Every record of the sbmig loggers (the app's console setup may stop propagation, which caplog relies on)."""
    records: list[logging.LogRecord] = []

    class _Catch(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    catch = _Catch(level=logging.DEBUG)
    loggers = [logging.getLogger(n) for n in ("sbmig", "sbmig.web", "sbmig.web.sso", "uvicorn.access")]
    old = [lg.level for lg in loggers]
    for lg in loggers:
        lg.addHandler(catch)
        lg.setLevel(logging.DEBUG)
    yield records
    for lg, lv in zip(loggers, old):
        lg.removeHandler(catch)
        lg.setLevel(lv)


def _messages(records: list[logging.LogRecord]) -> list[str]:
    return [r.getMessage() for r in records]


def _app(tmp_path: Path, repo: Path, fake: FakeSso, **kw):
    app = create_app(tmp_path / "out", repo, sso_transport=fake.transport, **kw)
    clock = Clock()
    if app.state.sso is not None:
        app.state.sso.clock = clock
    return app, clock


def _client(app, **kw) -> TestClient:
    return TestClient(app, follow_redirects=False, **kw)


def _cookie(sid: str, name: str = KEY) -> dict[str, str]:
    return {"cookie": f"{name}={sid}"}


# ── off / startup ────────────────────────────────────────────────────────────────────────────────────────────────


def test_off_nothing_changes(tmp_path, repo):
    fake = FakeSso()
    app, _ = _app(tmp_path, repo, fake)
    assert app.state.sso is None
    assert [m.cls for m in app.user_middleware] == [TokenGuard]
    c = _client(app)
    assert c.get("/api/runs").status_code == 200 and c.get("/").status_code == 200
    # /valid is an ordinary unknown path when SSO is off
    assert c.get("/valid").status_code == 404 and fake.calls == []
    assert SsoSettings.from_env() is None


@pytest.mark.parametrize("env, named", [
    ({sso.BASE_URL_ENV: BASE}, [sso.VALID_PATH_ENV, sso.COOKIE_ENV, sso.REDIRECT_URL_ENV]),
    ({sso.BASE_URL_ENV: "http://CHANGE_ME_SSO_HOST", sso.VALID_PATH_ENV: "CHANGE_ME_SSO_VALID_PATH",
      sso.REDIRECT_URL_ENV: LOGIN, sso.COOKIE_ENV: "CHANGE_ME_SSO_COOKIE"},
     [sso.BASE_URL_ENV, sso.VALID_PATH_ENV, sso.COOKIE_ENV]),
    ({sso.BASE_URL_ENV: "ftp://sso.example.invalid", sso.VALID_PATH_ENV: "/v", sso.REDIRECT_URL_ENV: "javascript:x",
      sso.COOKIE_ENV: KEY}, [sso.BASE_URL_ENV, sso.REDIRECT_URL_ENV]),
    ({sso.LOGIN_PATH_ENV: "/login", sso.BASE_URL_ENV: BASE, sso.VALID_PATH_ENV: "/v", sso.COOKIE_ENV: "bad;name"},
     [sso.COOKIE_ENV]),
])
def test_startup_refusal(tmp_path, repo, monkeypatch, env, named):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(SsoConfigError) as e:
        create_app(tmp_path / "out", repo)
    msg = str(e.value)
    assert msg.startswith("SSO_CONFIG_INVALID: ") and msg.count("\n") == 0
    assert all(n in msg for n in named), msg
    assert "sso.example.invalid" not in msg and "/login" not in msg          # names only, never a value


def test_serve_refuses_to_start_with_the_sentence(monkeypatch, tmp_path):
    import uvicorn

    from sbmig.cli import app

    started = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: started.append(kw))
    monkeypatch.setenv(sso.BASE_URL_ENV, "http://CHANGE_ME_SSO_HOST")
    r = CliRunner().invoke(app, ["serve", "--host", "0.0.0.0", "--out", str(tmp_path / "web")])
    out = r.output + (r.stderr if r.stderr_bytes is not None else "")
    assert r.exit_code == 2 and started == [] and "SSO_CONFIG_INVALID" in out and sso.BASE_URL_ENV in out


def test_serve_with_sso_needs_no_token_on_a_lan_address(monkeypatch, tmp_path, sso_env):
    import uvicorn

    from sbmig.cli import app

    started = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: started.append(kw))
    monkeypatch.setenv(OPEN_ENV, "1")
    r = CliRunner().invoke(app, ["serve", "--host", "0.0.0.0", "--out", str(tmp_path / "web")])
    assert r.exit_code == 0, r.output
    assert started and "company SSO sign-on" in r.output and "SBMIG_WEB_OPEN not used for access" in r.output
    assert "open to everyone" not in r.output and "SBMIG_WEB_OPEN=1 uvicorn" not in r.output


# ── pages, API, SSE ──────────────────────────────────────────────────────────────────────────────────────────────


def test_page_without_session_redirects_to_login_with_the_encoded_return_url(tmp_path, repo, sso_env, monkeypatch):
    fake = FakeSso()
    app, _ = _app(tmp_path, repo, fake)
    r = _client(app).get("/")
    assert r.status_code == 303
    assert r.headers["location"] == f"{LOGIN}?redir_url={quote('http://testserver/valid', safe='')}"
    https = _client(app, base_url="https://testserver").get("/admin")
    assert https.headers["location"] == f"{LOGIN}?redir_url={quote('https://testserver/valid', safe='')}"
    assert fake.calls == []                          # no session: nothing asked upstream
    # a login address that already has a query joins with &; the env return URL wins over the Host
    monkeypatch.setenv(sso.REDIRECT_URL_ENV, LOGIN + "?app=sbmig")
    monkeypatch.setenv(sso.RETURN_URL_ENV, "https://sbmig.example.invalid/valid")
    monkeypatch.setenv(sso.REDIR_PARAM_ENV, "back")
    app2, _ = _app(tmp_path / "2", repo, fake)
    r = _client(app2).get("/index.html")
    assert r.headers["location"] == f"{LOGIN}?app=sbmig&back={quote('https://sbmig.example.invalid/valid', safe='')}"


def test_login_address_from_base_and_login_path(sso_env, monkeypatch):
    monkeypatch.delenv(sso.REDIRECT_URL_ENV)
    s = SsoSettings.from_env()
    assert s.redirect_url == BASE + "/api/logincheck"
    assert s.url("api/validcheck") == s.url("/api/validcheck") == BASE + "/api/validcheck"


def test_bad_host_gets_a_400_page(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, FakeSso())
    r = _client(app).get("/", headers={"host": "bad_host!x"})
    assert r.status_code == 400 and "요청 주소를 확인하지 못했습니다" in r.text and "location" not in r.headers
    assert "bad_host" not in r.text


def test_api_without_session_is_401_with_sso_true(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, FakeSso())
    c = _client(app)
    for method, path in (("GET", "/api/runs"), ("GET", "/api/configs"), ("POST", "/api/runs/x/stop"),
                         ("GET", "/static/agent.html"), ("HEAD", "/")):
        r = c.request(method, path)
        assert r.status_code == 401, path
        if method != "HEAD":
            assert r.json()["sso"] is True and "SSO" in r.json()["error"]


def test_valid_sso_cookie_passes_page_api_and_sse(tmp_path, repo, sso_env):
    fake = FakeSso()
    app, _ = _app(tmp_path, repo, fake)

    async def ticks():
        for i in range(3):
            yield f"event: ping\ndata: {i}\n\n".encode()

    app.add_api_route("/api/test-sse", lambda: StreamingResponse(ticks(), media_type="text/event-stream"))
    c = _client(app)
    h = _cookie(GOOD)
    assert c.get("/", headers=h).status_code == 200
    assert c.get("/api/runs", headers=h).status_code == 200
    assert c.get("/admin", headers=h).status_code in (200, 404)
    with c.stream("GET", "/api/test-sse", headers=h) as r:
        body = b"".join(r.iter_bytes())
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert body.count(b"event: ping") == 3
    # our own cookie works too, and a stale SSO cookie next to it does not stop it
    assert c.get("/api/runs", headers={"cookie": f"{KEY}=stale-value; sbmig_sso={GOOD}"}).status_code == 200


def test_websocket_without_session_is_closed(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, FakeSso())
    with pytest.raises(WebSocketDisconnect) as e, _client(app).websocket_connect("/ws"):
        pass
    assert e.value.code == 1008


def test_bearer_token_alone_does_not_open_the_door(tmp_path, repo, sso_env, monkeypatch, logs):
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    monkeypatch.setenv(OPEN_ENV, "1")
    fake = FakeSso()
    app, _ = _app(tmp_path, repo, fake)
    assert app.state.token_required is False and app.state.open_network is False
    with _client(app, client=("127.0.0.1", 5000)) as c:            # loopback is not exempt either
        r = c.get("/api/runs", headers={"Authorization": f"Bearer {TOKEN}"})
        assert r.status_code == 401 and r.json()["sso"] is True
        assert c.get(f"/api/runs?token={TOKEN}").status_code == 401
        assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    msgs = _messages(logs)
    ready = next(m for m in msgs if m.startswith("sbmig web UI ready"))
    assert "access by company SSO sign-on" in ready and "token required" not in ready
    assert any("not used for access" in m and TOKEN_ENV in m and OPEN_ENV in m for m in msgs)
    assert not any("WITHOUT a token" in m for m in msgs)
    assert app.state.sso.client._client is None                    # closed by the lifespan


# ── /valid ───────────────────────────────────────────────────────────────────────────────────────────────────────


def test_valid_by_cookie_sets_no_own_cookie(tmp_path, repo, sso_env, logs):
    app, _ = _app(tmp_path, repo, FakeSso())
    r = _client(app).post("/valid", headers=_cookie(GOOD))
    assert r.status_code == 303 and r.headers["location"] == "/?sso=ok"
    assert "set-cookie" not in r.headers
    assert "sso return: method=POST content_type=none cookie=present form=[] query=[]" in _messages(logs)


@pytest.mark.parametrize("how", ["form", "query", "get-query"])
def test_valid_by_form_field_or_query_sets_our_cookie(tmp_path, repo, sso_env, how, logs):
    app, _ = _app(tmp_path, repo, FakeSso())
    c = _client(app)
    if how == "form":
        r = c.post("/valid", data={KEY: GOOD, "other name!": "x"})
    elif how == "query":
        r = c.post(f"/valid?{KEY}={GOOD}")
    else:
        r = c.get(f"/valid?{KEY}={GOOD}&lang=ko")
    assert r.status_code == 303 and r.headers["location"] == "/?sso=ok"
    assert r.headers["set-cookie"] == f"sbmig_sso={GOOD}; HttpOnly; Path=/; SameSite=Lax"
    line = next(m for m in _messages(logs) if m.startswith("sso return: method="))
    if how == "form":
        assert line == f"sso return: method=POST content_type=form cookie=absent form=[{KEY}, other_name_] query=[]"
    elif how == "get-query":
        assert line == f"sso return: method=GET content_type=none cookie=absent form=[] query=[{KEY}, lang]"
    assert (f"sso return: session from {'form' if how == 'form' else 'query'}, verdict valid (candidates: 1)"
            in _messages(logs))
    # the cookie we set opens the door afterwards
    assert c.get("/api/runs", headers=_cookie(GOOD, "sbmig_sso")).status_code == 200


def test_token_field_names_the_form_field(tmp_path, repo, sso_env, monkeypatch, logs):
    app, _ = _app(tmp_path, repo, FakeSso())
    assert _client(app).post("/valid", data={KEY: GOOD}).headers["location"] == "/?sso=ok"     # default: the cookie key
    monkeypatch.setenv(sso.TOKEN_FIELD_ENV, "exToken")
    app2, _ = _app(tmp_path / "2", repo, FakeSso())
    c = _client(app2)
    r = c.post("/valid", data={"exToken": GOOD})
    assert r.headers["location"] == "/?sso=ok" and r.headers["set-cookie"].startswith(f"sbmig_sso={GOOD};")
    assert c.get(f"/valid?exToken={GOOD}").headers["location"] == "/?sso=ok"
    # the cookie key is no longer the field name; the SSO cookie itself is still read first
    assert c.post("/valid", data={KEY: GOOD}).headers["location"].startswith(LOGIN)
    assert c.post("/valid", headers=_cookie(GOOD)).headers["location"] == "/?sso=ok"
    monkeypatch.setenv(sso.TOKEN_FIELD_ENV, "bad field!")
    with pytest.raises(SsoConfigError, match=sso.TOKEN_FIELD_ENV):
        SsoSettings.from_env()


def test_form_with_a_charset_parameter_and_a_repeated_field(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, FakeSso())
    c = _client(app)
    form = {"content-type": "application/x-www-form-urlencoded; charset=UTF-8"}
    r = c.post("/valid", content=f"{KEY}={GOOD}".encode(), headers=form)
    assert r.headers["location"] == "/?sso=ok"
    # the FIRST value counts: a good value after a bad one is not used, a bad value after a good one does not matter
    assert c.post("/valid", content=f"{KEY}=unknown&{KEY}={GOOD}".encode(), headers=form).headers["location"].startswith(LOGIN)
    assert c.post("/valid", content=f"{KEY}={GOOD}&{KEY}=unknown".encode(), headers=form).headers["location"] == "/?sso=ok"


@pytest.mark.parametrize("kind", ["json", "oversized", "undecodable", "none"])
def test_a_body_that_is_not_a_form_means_no_session_and_is_logged(tmp_path, repo, sso_env, kind, logs):
    fake = FakeSso()
    app, _ = _app(tmp_path, repo, fake)
    c = _client(app)
    if kind == "json":
        r = c.post("/valid", json={KEY: GOOD})
    elif kind == "oversized":
        r = c.post("/valid", content=(f"{KEY}={GOOD}&pad=" + "x" * (64 * 1024)).encode(),
                   headers={"content-type": "application/x-www-form-urlencoded"})
    elif kind == "undecodable":
        r = c.post("/valid", content=f"{KEY}={GOOD}&n=".encode() + b"\xff\xfe",
                   headers={"content-type": "application/x-www-form-urlencoded"})
    else:
        r = c.post("/valid", content=f"{KEY}={GOOD}".encode(), headers={"content-type": ""})
    assert r.status_code == 303 and r.headers["location"].startswith(LOGIN) and fake.calls == []
    line = next(m for m in _messages(logs) if m.startswith("sso return: method="))
    expected = {"json": "content_type=other", "oversized": "content_type=form", "undecodable": "content_type=form",
                "none": "content_type=none"}[kind]
    assert line.startswith(f"sso return: method=POST {expected} cookie=absent form=[] query=[]"), line
    if kind == "oversized":
        assert line.endswith("(form body over 64 KiB: ignored)")
    if kind == "undecodable":
        assert line.endswith("(form body not decodable: ignored)")
    assert "sso return: session from none, verdict invalid (candidates: 0)" in _messages(logs)


def test_a_stale_cookie_does_not_hide_the_fresh_form_value(tmp_path, repo, sso_env, logs):
    fake = FakeSso()
    app, _ = _app(tmp_path, repo, fake)
    c = _client(app)
    r = c.post("/valid", data={KEY: GOOD}, headers=_cookie("old-session"))
    assert r.status_code == 303 and r.headers["location"] == "/?sso=ok"
    assert r.headers["set-cookie"].startswith(f"sbmig_sso={GOOD};")
    assert "sso return: session from form, verdict valid (candidates: 2)" in _messages(logs)


def test_stale_cookie_and_stale_form_go_to_login_after_asking_both_once(tmp_path, repo, sso_env, logs):
    fake = FakeSso()
    app, _ = _app(tmp_path, repo, fake)
    r = _client(app).post(f"/valid?{KEY}=old-session", data={KEY: "old-form"}, headers=_cookie("old-session"))
    assert r.status_code == 303 and r.headers["location"].startswith(LOGIN) and "set-cookie" not in r.headers
    assert fake.sids().count("old-session") == 1 and fake.sids().count("old-form") == 1
    assert "sso return: session from none, verdict invalid (candidates: 2)" in _messages(logs)


def test_invalid_cookie_and_unavailable_form_is_503(tmp_path, repo, sso_env, logs):
    fake = FakeSso()
    fake.down_sids.add("form-value")
    app, _ = _app(tmp_path, repo, fake)
    r = _client(app).post("/valid", data={KEY: "form-value"}, headers=_cookie("old-session"))
    assert r.status_code == 503 and "SSO 서버에 연결하지 못했습니다" in r.text
    assert "sso return: session from none, verdict unavailable (candidates: 2)" in _messages(logs)


def test_the_sso_ok_marker_leaves_the_address_bar(tmp_path, repo, sso_env):
    fake = FakeSso()
    app, _ = _app(tmp_path, repo, fake)
    c = _client(app)
    calls = []
    app.add_api_route("/api/echo", lambda sso: calls.append(sso) or {"sso": sso})
    r = c.get("/?sso=ok", headers=_cookie(GOOD))
    assert r.status_code == 303 and r.headers["location"] == "/" and r.headers["cache-control"] == "no-store"
    r = c.get("/admin?sso=ok&x=1", headers=_cookie(GOOD))
    assert r.status_code == 303 and r.headers["location"] == "/admin?x=1"
    r = c.get("/index.html?a=1&sso=ok&b=2", headers=_cookie(GOOD))
    assert r.headers["location"] == "/index.html?a=1&b=2"
    # an API path is passed through untouched
    r = c.get("/api/echo?sso=ok", headers=_cookie(GOOD))
    assert r.status_code == 200 and r.json() == {"sso": "ok"} and calls == ["ok"]
    # no session: the plain page goes to the login, the marked page shows the 403 page as before
    r = c.get("/")
    assert r.status_code == 303 and r.headers["location"].startswith(LOGIN)
    r = c.get("/?sso=ok")
    assert r.status_code == 403 and "브라우저에 로그인 정보가 저장되지 않았습니다" in r.text


def test_own_cookie_is_secure_behind_https(tmp_path, repo, sso_env, monkeypatch):
    app, _ = _app(tmp_path, repo, FakeSso())
    r = _client(app, base_url="https://testserver").post("/valid", data={KEY: GOOD})
    assert r.headers["set-cookie"].endswith("; Secure")
    monkeypatch.setenv(sso.RETURN_URL_ENV, "https://sbmig.example.invalid/valid")
    app2, _ = _app(tmp_path / "2", repo, FakeSso())
    assert _client(app2).post("/valid", data={KEY: GOOD}).headers["set-cookie"].endswith("; Secure")


def test_valid_without_or_with_a_rejected_session_goes_back_to_login(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, FakeSso())
    c = _client(app)
    r = c.post("/valid", data={KEY: "unknown-session"})
    assert r.status_code == 303 and r.headers["location"].startswith(LOGIN + "?redir_url=")
    assert "set-cookie" not in r.headers


def test_loop_guard_third_failure_is_a_403_page(tmp_path, repo, sso_env):
    app, clock = _app(tmp_path, repo, FakeSso())
    c = _client(app, client=("10.1.2.3", 4000))
    assert c.get("/valid").status_code == 303
    assert c.post("/valid", data={KEY: "unknown"}).status_code == 303
    r = c.get("/valid")
    assert r.status_code == 403 and "location" not in r.headers and "SSO 로그인을 확인하지 못했습니다" in r.text
    assert "다시 시도" in r.text and "href='/'" in r.text
    # another client is not affected; after 60 s the same client is sent to the login again
    assert _client(app, client=("10.9.9.9", 4000)).get("/valid").status_code == 303
    clock.now += 61
    assert c.get("/valid").status_code == 303


def test_back_from_sso_without_a_session_is_a_403_page(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, FakeSso())
    r = _client(app).get("/?sso=ok", headers={"cookie": "sbmig_sso=gone-session"})
    assert r.status_code == 403 and "location" not in r.headers
    assert "브라우저에 로그인 정보가 저장되지 않았습니다" in r.text
    assert "sbmig_sso=; Max-Age=0" in r.headers.get("set-cookie", "")


def test_stale_own_cookie_is_deleted_on_the_login_redirect(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, FakeSso())
    r = _client(app).get("/", headers={"cookie": "sbmig_sso=gone-session"})
    assert r.status_code == 303 and "sbmig_sso=; Max-Age=0" in r.headers["set-cookie"]


def test_cross_origin_post_valid_is_accepted_but_api_post_is_still_refused(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, FakeSso())
    c = _client(app)
    foreign = {"origin": "https://sso.example.invalid", "sec-fetch-site": "cross-site"}
    r = c.post("/valid", data={KEY: GOOD}, headers=foreign)
    assert r.status_code == 303 and r.headers["location"] == "/?sso=ok"
    r = c.post("/api/runs?project=p", content=b"PK", headers={**foreign, **_cookie(GOOD)})
    assert r.status_code == 403 and "cross-site" in r.json()["error"]


def test_valid_rejects_other_methods(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, FakeSso())
    assert _client(app).put("/valid").status_code == 405


# ── validcheck request and verdicts ───────────────────────────────────────────────────────────────────────────────


def test_the_validcheck_request(tmp_path, repo, sso_env):
    fake = FakeSso()
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    req = next(r for r in fake.calls if r.headers["cookie"] == f"{KEY}={GOOD}")
    assert req.method == "POST" and str(req.url) == BASE + "/api/validcheck"
    assert req.headers["content-type"] == "application/x-www-form-urlencoded"
    assert req.extensions["timeout"] == {"connect": 2.0, "read": 4.0, "write": 4.0, "pool": 2.0}
    assert sso.TIMEOUT == httpx.Timeout(connect=2.0, read=4.0, write=4.0, pool=2.0)


def test_login_check_shares_the_post():
    fake = FakeSso()
    client = SsoClient(SsoSettings(base_url=BASE + "/", valid_path="v", login_path="/api/logincheck",
                                   redirect_url=LOGIN, cookie=KEY, return_url=""), transport=fake.transport)

    async def go():
        a = await client.login_check(GOOD)
        await client.aclose()
        return a

    a = asyncio.run(go())
    assert a.status == 200 and str(fake.calls[0].url) == BASE + "/api/logincheck"
    assert fake.calls[0].headers["cookie"] == f"{KEY}={GOOD}"


def test_set_cookie_of_an_answer_is_never_sent_with_the_next_call():
    calls: list[httpx.Request] = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, text="u1", headers={"set-cookie": "JSESSIONID=abc; Path=/"})

    client = SsoClient(SsoSettings(base_url=BASE, valid_path="/v", login_path="", redirect_url=LOGIN, cookie=KEY,
                                   return_url=""), transport=httpx.MockTransport(handle))

    async def go():
        await client.valid_check("a1")
        await client.valid_check("b2")
        await client.aclose()

    asyncio.run(go())
    assert [r.headers["cookie"] for r in calls] == [f"{KEY}=a1", f"{KEY}=b2"]


@pytest.mark.parametrize("status, body, verdict", [
    (200, "user01,Kim", VALID),
    (200, "user01", VALID),
    (200, "Unauthenticated", INVALID),
    (200, "unauthenticated,", INVALID),
    (200, "UNAUTHENTICATED,x,y", INVALID),
    (200, "﻿Unauthenticated,", INVALID),
    (200, "  Unauthenticated  ,x", INVALID),
    (200, "﻿  user01 ,x", VALID),
    (200, "", UNAVAILABLE),
    (200, "   ", UNAVAILABLE),
    (200, ",user", UNAVAILABLE),
    (200, "<html><body>login</body></html>", UNAVAILABLE),
    (200, "  <!doctype html>", UNAVAILABLE),
    (500, "user01", UNAVAILABLE),
    (302, "", UNAVAILABLE),
    (404, "Unauthenticated", UNAVAILABLE),
])
def test_verdict_rule(status, body, verdict):
    assert judge(SsoAnswer(status, body.encode("utf-8")), REJECT) == verdict


def test_verdict_rule_transport_errors_and_custom_word():
    assert judge(SsoAnswer(None, b"", "timeout")) == UNAVAILABLE
    assert judge(SsoAnswer(200, b"NOPE,1"), "nope") == INVALID


@pytest.mark.parametrize("mode", ["down", "status", "markup", "empty"])
def test_unavailable_answers_give_503(tmp_path, repo, sso_env, mode):
    fake = FakeSso()
    if mode == "down":
        fake.mode = "down"
    else:
        fake.status, fake.body = {"status": (502, "user01"), "markup": (200, "<html>"), "empty": (200, "")}[mode]
    app, _ = _app(tmp_path, repo, fake)
    c = _client(app)
    r = c.get("/api/runs", headers=_cookie(GOOD))
    assert r.status_code == 503 and r.json()["sso"] is True
    page = c.get("/", headers=_cookie(GOOD))
    assert page.status_code == 503 and "SSO 서버에 연결하지 못했습니다" in page.text and "다시 시도" in page.text
    v = c.post("/valid", data={KEY: GOOD})
    assert v.status_code == 503 and "SSO 서버에 연결하지 못했습니다" in v.text


def test_a_timeout_is_unavailable():
    def handle(request):
        raise httpx.ReadTimeout("slow")

    client = SsoClient(SsoSettings(base_url=BASE, valid_path="/v", login_path="", redirect_url=LOGIN, cookie=KEY,
                                   return_url=""), transport=httpx.MockTransport(handle))
    a = asyncio.run(client.valid_check(GOOD))
    assert a.error == "timeout" and judge(a) == UNAVAILABLE


def test_transport_reasons():
    def chained(exc, cause):
        try:
            raise exc from cause
        except Exception as e:  # noqa: BLE001
            return e

    import ssl

    assert sso.transport_reason(httpx.ConnectTimeout("x")) == "timeout"
    assert sso.transport_reason(chained(httpx.ConnectError("x"), socket.gaierror(-2, "no name"))) == "dns"
    assert sso.transport_reason(chained(httpx.ConnectError("x"), ConnectionRefusedError())) == "refused"
    assert sso.transport_reason(chained(httpx.ConnectError("x"), ssl.SSLCertVerificationError("bad"))) == "tls-verify"
    assert sso.transport_reason(httpx.ConnectError("x")) == "other:ConnectError"


# ── cache, single flight, negative control ────────────────────────────────────────────────────────────────────────


def test_cache_one_remote_call_then_recheck_after_expiry(tmp_path, repo, sso_env):
    fake = FakeSso()
    app, clock = _app(tmp_path, repo, fake)
    c = _client(app)
    for _ in range(5):
        assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    assert fake.sids().count(GOOD) == 1 and len(fake.calls) == 2        # the session + one negative control
    clock.now += 59
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200 and fake.sids().count(GOOD) == 1
    clock.now += 2
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200 and fake.sids().count(GOOD) == 2
    # the session is logged out at the SSO: refused once the remembered verdict has expired
    fake.sessions.discard(GOOD)
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    clock.now += 61
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 401
    # a rejection is remembered for at most 10 s
    calls = len(fake.calls)
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 401 and len(fake.calls) == calls
    clock.now += 11
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 401 and len(fake.calls) == calls + 1


def test_unavailable_is_never_cached(tmp_path, repo, sso_env):
    fake = FakeSso()
    fake.mode = "down"
    app, _ = _app(tmp_path, repo, fake)
    c = _client(app)
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 503
    fake.mode = "normal"
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200


def test_single_flight():
    fake = FakeSso()
    fake.delay = 0.05
    settings = SsoSettings(base_url=BASE, valid_path="/v", login_path="", redirect_url=LOGIN, cookie=KEY, return_url="")
    checker = SsoChecker(settings, SsoClient(settings, transport=fake.transport))

    async def go():
        out = await asyncio.gather(*[checker.verdict(GOOD) for _ in range(20)], checker.verdict("other-1"))
        await checker.client.aclose()
        return out

    out = asyncio.run(go())
    assert out[:20] == [VALID] * 20 and out[20] == INVALID
    assert fake.sids().count(GOOD) == 1 and fake.sids().count("other-1") == 1
    assert len(fake.calls) == 3                     # GOOD, other-1, one negative control


def test_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(sso, "CACHE_MAX", 5)
    fake = FakeSso(sessions={f"s{i}" for i in range(20)})
    settings = SsoSettings(base_url=BASE, valid_path="/v", login_path="", redirect_url=LOGIN, cookie=KEY, return_url="")
    checker = SsoChecker(settings, SsoClient(settings, transport=fake.transport))

    async def go():
        for i in range(20):
            assert await checker.verdict(f"s{i}") == VALID

    asyncio.run(go())
    assert len(checker._cache) == 5 and all(GOOD not in k for k in checker._cache)


def test_negative_control_endpoint_that_never_rejects_lets_nobody_in(tmp_path, repo, sso_env, logs):
    fake = FakeSso()
    fake.mode = "always"
    app, clock = _app(tmp_path, repo, fake)
    c = _client(app)
    r = c.get("/api/runs", headers=_cookie(GOOD))
    assert r.status_code == 503 and r.json()["sso"] is True
    assert c.post("/valid", data={KEY: GOOD}).status_code == 503
    assert any("sso self-check FAILED" in m for m in _messages(logs))
    # the control is retried at most every 30 s
    n = len(fake.calls)
    assert c.get("/api/runs", headers=_cookie("another-1")).status_code == 503
    assert len(fake.calls) == n + 1                 # the session asked, the control not again
    # the endpoint is fixed: the next control passes and sessions work
    fake.mode = "normal"
    clock.now += 31
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    assert any("sso self-check passed" in m for m in _messages(logs))


def test_self_check_can_be_switched_off(tmp_path, repo, sso_env, monkeypatch):
    monkeypatch.setenv(sso.SELF_CHECK_ENV, "0")
    fake = FakeSso()
    fake.mode = "always"
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).get("/api/runs", headers=_cookie(GOOD)).status_code == 200 and len(fake.calls) == 1


# ── the session value never leaks ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("bad", ["a;b", "a\r\nX-Injected: 1", "a b", 'a"b', "a,b", "x" * 4097, "한글"])
def test_a_bad_session_value_is_never_sent_upstream(tmp_path, repo, sso_env, bad):
    fake = FakeSso()
    app, _ = _app(tmp_path, repo, fake)
    c = _client(app)
    r = c.get(f"/valid?{KEY}={quote(bad, safe='')}")
    assert r.status_code == 303 and r.headers["location"].startswith(LOGIN)
    r = c.post("/valid", data={KEY: bad})
    assert r.status_code == 303 and r.headers["location"].startswith(LOGIN)
    assert fake.calls == []
    a = asyncio.run(SsoClient(SsoSettings.from_env(), transport=fake.transport).valid_check(bad))
    assert a.error == "bad-session-value" and fake.calls == []
    assert sso.valid_sid("x" * 4096) and not sso.valid_sid("x" * 4097) and not sso.valid_sid("")


def test_the_session_value_appears_in_no_log_body_or_location(tmp_path, repo, sso_env, logs):
    fake = FakeSso()
    app, clock = _app(tmp_path, repo, fake)
    responses = []
    with _client(app) as c:
        responses.append(c.post("/valid", data={KEY: SECRET}))
        responses.append(c.get(f"/valid?{KEY}={quote(SECRET, safe='')}"))
        responses.append(c.post("/valid", headers=_cookie(SECRET)))
        responses.append(c.get("/", headers=_cookie(SECRET)))
        responses.append(c.get("/api/runs", headers=_cookie(SECRET)))
        fake.sessions.discard(SECRET)
        clock.now += 100
        responses.append(c.get("/", headers=_cookie(SECRET)))
        responses.append(c.get("/api/runs", headers=_cookie(SECRET)))
        responses.append(c.post("/valid", data={KEY: SECRET}))
        fake.mode = "down"
        clock.now += 100
        responses.append(c.get("/api/runs", headers=_cookie(SECRET)))
        responses.append(c.get("/", headers=_cookie(SECRET)))
        responses.append(c.post("/valid", data={KEY: SECRET}))
    assert {r.status_code for r in responses} >= {200, 303, 401, 503}
    for r in responses:
        assert SECRET not in r.text and SECRET not in r.headers.get("location", "")
        assert quote(SECRET, safe="") not in r.headers.get("location", "")
    text = "\n".join(_messages(logs)) + "\n".join(str(r.args) for r in logs) + "\n".join(str(r.msg) for r in logs)
    assert SECRET not in text and quote(SECRET, safe="") not in text
    assert any(m.startswith("sso return: method=") for m in _messages(logs))


def test_uvicorn_access_log_hides_the_query_of_valid(tmp_path, repo, sso_env):
    _app(tmp_path, repo, FakeSso())
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("10.0.0.1:1", "GET", f"/valid?{KEY}={SECRET}", "1.1", 303), None)
    for f in logging.getLogger("uvicorn.access").filters:
        f.filter(record)
    assert SECRET not in record.getMessage() and "/valid?<hidden>" in record.getMessage()


# ── sso-probe ─────────────────────────────────────────────────────────────────────────────────────────────────────


def _probe(monkeypatch, fake: FakeSso | None, *args: str):
    from sbmig.cli import app

    monkeypatch.setattr(sso, "PROBE_TRANSPORT", fake.transport if fake else None)
    r = CliRunner().invoke(app, ["sso-probe", *args])
    return r, r.output


def test_sso_probe_passes_and_prints_no_host_path_or_value(monkeypatch, sso_env):
    fake = FakeSso()
    r, out = _probe(monkeypatch, fake, "--login")
    assert r.exit_code == 0, out
    assert f"{sso.BASE_URL_ENV}=set (https)" in out and f"{sso.RETURN_URL_ENV}=unset" in out
    assert f"{sso.TOKEN_FIELD_ENV}=unset" in out and f"{sso.USER_FIELDS_ENV}=unset" in out
    assert "validcheck (random session value): status=200 fields=2 first field is the reject word: yes" in out
    assert "logincheck (random session value): status=200" in out
    assert "negative control: PASS" in out
    assert "sso.example.invalid" not in out and "/api/validcheck" not in out and KEY not in out
    assert len(fake.calls) == 2 and str(fake.calls[1].url).endswith("/api/logincheck")


def test_sso_probe_names_the_user_fields_key_and_nothing_else_changes(monkeypatch, sso_env):
    fake = FakeSso()
    fake.valid_body = "kim01,E0000001"
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "1=user_id,2=emp_no")
    r, out = _probe(monkeypatch, fake)
    assert r.exit_code == 0, out
    assert f"{sso.USER_FIELDS_ENV}=set" in out and "user_id" not in out and "sso user:" not in out
    assert "negative control: PASS" in out and len(fake.calls) == 1


def test_sso_probe_fails_when_the_endpoint_never_rejects(monkeypatch, sso_env):
    fake = FakeSso()
    fake.mode = "always"
    r, out = _probe(monkeypatch, fake)
    assert r.exit_code == 1 and "first field is the reject word: no" in out and "negative control: FAIL" in out


def test_sso_probe_transport_failure_prints_a_class_only(monkeypatch, sso_env):
    def handle(request):
        raise httpx.ConnectError("[Errno 8] nodename nor servname: sso.example.invalid") from socket.gaierror(8, "x")

    class F:
        transport = httpx.MockTransport(handle)

    r, out = _probe(monkeypatch, F())
    assert r.exit_code == 1 and "transport=dns" in out and "sso.example.invalid" not in out


def test_sso_probe_not_configured_or_refused_is_3(monkeypatch):
    r, out = _probe(monkeypatch, None)
    assert r.exit_code == 3 and "SSO is not configured" in out
    monkeypatch.setenv(sso.BASE_URL_ENV, "http://CHANGE_ME_SSO_HOST")
    r, out = _probe(monkeypatch, None)
    assert r.exit_code == 3 and "SSO_CONFIG_INVALID" in out and "CHANGE_ME_SSO_HOST" not in out


# ── pages and deploy ──────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("page", ["pages/classic.html", "agent.html", "admin.html"])
def test_the_page_wraps_fetch_once(page):
    folder = Path(__file__).resolve().parent if "/" in page else Path(sso.__file__).parent / "static"
    text = (folder / page).read_text(encoding="utf-8")
    assert text.count("window.fetch = async") == 1 and "body.sso === true" in text
    assert "location.assign('/')" in text and "sessionStorage" in text and "10000" in text
    head = text[text.index("<script>"):]
    assert head.index("window.fetch = async") < head.index("fetch(", head.index("window.fetch = async") + 40)


def test_the_shipped_configmap_carries_placeholders_that_refuse_to_start(tmp_path, repo, monkeypatch):
    import yaml

    cm = next(d for d in yaml.safe_load_all((PACKAGE_ROOT / "deploy" / "k8s" / "20-configmap.yaml").read_text(
        encoding="utf-8")) if d and d["metadata"]["name"] == "sbmig-env")["data"]
    keys = {k: v for k, v in cm.items() if k.startswith("SBMIG_SSO_")}
    assert set(keys) == {sso.BASE_URL_ENV, sso.VALID_PATH_ENV, sso.LOGIN_PATH_ENV, sso.COOKIE_ENV,
                         sso.RETURN_URL_ENV, sso.TOKEN_FIELD_ENV}
    assert keys[sso.BASE_URL_ENV] == "http://CHANGE_ME_SSO_HOST" and keys[sso.COOKIE_ENV] == "CHANGE_ME_SSO_COOKIE"
    for k, v in keys.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(SsoConfigError, match="CHANGE_ME"):
        SsoSettings.from_env()
    # web pod only: the Job template does not forward them and the env pins never name them
    template = (PACKAGE_ROOT / "deploy" / "k8s" / "81-web-job.template.yaml").read_text(encoding="utf-8")
    assert "SBMIG_SSO_" not in template
    from sbmig.web import contract
    assert not [n for n in contract.env_pins(PACKAGE_ROOT, ["artifacts.local-e2e.yml"], dict(keys))
                if n.startswith("SBMIG_SSO_")]


# ── user fields in the operator log ───────────────────────────────────────────────────────────────────────────────

FIELD = "exToken"
USER_LINE = "sso user: "


def _user_lines(records: list[logging.LogRecord]) -> list[str]:
    # the fixture listens on several loggers of one hierarchy: a propagated record arrives more than once
    unique = list({id(r): r for r in records}.values())
    return [m for m in _messages(unique) if m.startswith(USER_LINE)]


def _settings(**kw) -> SsoSettings:
    return SsoSettings(base_url=BASE, valid_path="/v", login_path="", redirect_url=LOGIN, cookie=KEY, return_url="",
                       **kw)


def test_user_fields_setting_good_value_keeps_the_order(sso_env, monkeypatch):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, " 3 = dept_name , 1=user_id,2= emp_no ,12=mail, ")
    s = SsoSettings.from_env()
    assert s.user_fields == ((3, "dept_name"), (1, "user_id"), (2, "emp_no"), (12, "mail"))
    assert s.describe().endswith(", user fields 4")
    assert sso.USER_FIELDS_ENV in sso.ALL_ENVS and sso.USER_FIELDS_ENV not in sso.SWITCH_ENVS


@pytest.mark.parametrize("value", [
    "0=verdict", "x=user_id", "100=user_id", "1=user id", "1=" + "a" * 41, "1=user_id,1=emp_no",
    "1=user_id,2=USER_ID", ",".join(f"{i}=f{i}" for i in range(1, 34)), "1=user_id,dept_name", "1=", "=user_id",
    "１=user_id", "1=사번", "offf", "off,1=user_id", "disabled",
])
def test_user_fields_setting_refusals_name_the_key_never_the_value(sso_env, monkeypatch, value):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, value)
    with pytest.raises(SsoConfigError) as e:
        SsoSettings.from_env()
    msg = str(e.value)
    assert sso.USER_FIELDS_ENV in msg and sso.USER_FIELDS_RULE in msg and msg.count("\n") == 0
    assert value not in msg
    for part in value.split(","):
        label = part.partition("=")[2]
        if len(label) > 2:
            assert label not in msg, label


def test_user_fields_setting_placeholder_and_alone(sso_env, monkeypatch):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "CHANGE_ME_SSO_USER_FIELDS")
    with pytest.raises(SsoConfigError, match=f"still CHANGE_ME in .*{sso.USER_FIELDS_ENV}") as e:
        SsoSettings.from_env()
    assert "CHANGE_ME_SSO_USER_FIELDS" not in str(e.value)
    # alone it does not switch SSO on
    for k in sso_env:
        monkeypatch.delenv(k)
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "1=user_id")
    assert SsoSettings.from_env() is None
    # 32 entries are allowed, an empty value is the default (every item)
    monkeypatch.setenv(sso.USER_FIELDS_ENV, ",".join(f"{i}=f{i}" for i in range(1, 33)))
    for k, v in sso_env.items():
        monkeypatch.setenv(k, v)
    assert len(SsoSettings.from_env().user_fields) == 32
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "  ")
    s = SsoSettings.from_env()
    assert s.user_fields == () and s.user_line_off is False


def test_describe_names_the_three_modes(sso_env, monkeypatch):
    assert SsoSettings.from_env().describe().endswith(", user fields all")
    assert _settings().describe().endswith(", user fields all")          # built directly = the unset environment
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "1=user_id,2=dept_name")
    assert SsoSettings.from_env().describe().endswith(", user fields 2")
    for off in ("off", "OFF", " off "):
        monkeypatch.setenv(sso.USER_FIELDS_ENV, off)
        s = SsoSettings.from_env()
        assert s.describe().endswith(", user fields off") and s.user_line_off and s.user_fields == ()


@pytest.mark.parametrize("off", ["off", "OFF", " off "])
def test_user_fields_off_writes_no_user_line(tmp_path, repo, sso_env, monkeypatch, logs, off):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, off)
    app, _ = _app(tmp_path, repo, FakeSso())
    c = _client(app)
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    assert c.post("/valid", data={KEY: SECRET}).headers["location"] == "/?sso=ok"
    assert _user_lines(logs) == [] and len(app.state.sso._users_logged) == 0


def test_unset_writes_every_item_by_its_number_through_valid(tmp_path, repo, sso_env, monkeypatch, logs):
    monkeypatch.setenv(sso.TOKEN_FIELD_ENV, FIELD)
    fake = FakeSso(sessions={GOOD, "good-session-2"})
    fake.valid_body = "OK,kim01,E0000001,개발1팀,,someone@example.invalid"
    app, clock = _app(tmp_path, repo, fake)
    c = _client(app)
    assert c.post("/valid", data={FIELD: GOOD}).headers["location"] == "/?sso=ok"
    expected = "sso user: 1=kim01, 2=E0000001, 3=개발1팀, 4=(empty), 5=someone@example.invalid (answer items: 6)"
    assert _user_lines(logs) == [expected]
    assert c.post("/valid", data={FIELD: GOOD}).headers["location"] == "/?sso=ok"
    clock.now += 61
    assert c.get("/api/runs", headers=_cookie(GOOD, "sbmig_sso")).status_code == 200
    assert fake.sids().count(GOOD) == 2 and _user_lines(logs) == [expected]
    assert c.post("/valid", data={FIELD: "good-session-2"}).headers["location"] == "/?sso=ok"
    assert len(_user_lines(logs)) == 2


def test_unset_writes_every_item_through_the_sso_cookie(tmp_path, repo, sso_env, logs):
    fake = FakeSso()
    fake.valid_body = "OK,user_id=kim01,Mail : someone@example.invalid"
    app, clock = _app(tmp_path, repo, fake)
    c = _client(app)
    for _ in range(3):
        assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    clock.now += 61
    assert c.get("/", headers=_cookie(GOOD)).status_code == 200
    # items that name themselves are shown whole: the operator sees the names the server sends
    assert _user_lines(logs) == ["sso user: 1=user_id=kim01, 2=Mail : someone@example.invalid (answer items: 3)"]


def test_unset_with_a_verdict_only_answer(tmp_path, repo, sso_env, logs):
    fake = FakeSso()
    fake.valid_body = "OK"
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    assert _user_lines(logs) == ["sso user: (no items after the verdict) (answer items: 1)"]


def test_unset_writes_the_first_32_items_of_a_long_answer(tmp_path, repo, sso_env, logs):
    fake = FakeSso()
    fake.valid_body = "OK," + ",".join(f"v{i}" for i in range(1, 41))
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    line, = _user_lines(logs)
    assert line == ("sso user: " + ", ".join(f"{i}=v{i}" for i in range(1, 33))
                    + " (answer items: 41, first 32 written)")
    assert sso.all_user_info(SsoAnswer(200, b"OK,a\r\nb, ,x")) == [("1", "a??b"), ("2", "(empty)"), ("3", "x")]


def test_unset_masks_the_echoed_session_value(tmp_path, repo, sso_env, logs):
    fake = FakeSso()
    fake.valid_body = f"OK,kim01,{SECRET},sid={SECRET}"
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).post("/valid", data={KEY: SECRET}).headers["location"] == "/?sso=ok"
    assert _user_lines(logs) == ["sso user: 1=kim01, 2=(session value), 3=sid=(session value) (answer items: 4)"]
    text = "\n".join(_messages(logs)) + "\n".join(str(r.args) for r in logs) + "\n".join(str(r.msg) for r in logs)
    assert SECRET not in text


def test_user_line_once_per_session_through_valid(tmp_path, repo, sso_env, monkeypatch, logs):
    monkeypatch.setenv(sso.TOKEN_FIELD_ENV, FIELD)
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "3=dept_name,1=user_id,4=mail")
    fake = FakeSso(sessions={GOOD, "good-session-2"})
    fake.valid_body = "OK,kim01,E0000001,개발1팀,someone@example.invalid"
    app, clock = _app(tmp_path, repo, fake)
    c = _client(app)
    assert c.post("/valid", data={FIELD: GOOD}).headers["location"] == "/?sso=ok"
    assert _user_lines(logs) == [
        "sso user: dept_name=개발1팀, user_id=kim01, mail=someone@example.invalid (answer items: 5)"]
    rec = next(r for r in logs if r.getMessage().startswith(USER_LINE))
    assert rec.name == "sbmig.web.sso" and rec.levelno == logging.INFO
    # the same session again, and after the remembered verdict expired: no second line
    assert c.post("/valid", data={FIELD: GOOD}).headers["location"] == "/?sso=ok"
    assert c.get("/api/runs", headers=_cookie(GOOD, "sbmig_sso")).status_code == 200
    clock.now += 61
    assert c.get("/api/runs", headers=_cookie(GOOD, "sbmig_sso")).status_code == 200
    assert fake.sids().count(GOOD) == 2 and len(_user_lines(logs)) == 1
    # another session writes its own line
    assert c.post("/valid", data={FIELD: "good-session-2"}).headers["location"] == "/?sso=ok"
    assert len(_user_lines(logs)) == 2


def test_user_line_once_per_session_through_the_sso_cookie(tmp_path, repo, sso_env, monkeypatch, logs):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "1=user_id")
    fake = FakeSso()
    fake.valid_body = "OK,kim01"
    app, clock = _app(tmp_path, repo, fake)
    c = _client(app)
    for _ in range(3):
        assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    clock.now += 61
    assert c.get("/", headers=_cookie(GOOD)).status_code == 200
    assert _user_lines(logs) == ["sso user: user_id=kim01 (answer items: 2)"]
    assert c.get("/api/runs", headers=_cookie(SECRET)).status_code == 200
    assert len(_user_lines(logs)) == 2


def test_user_info_absent_and_empty():
    a = SsoAnswer(200, b"OK,kim01,  ,")
    assert sso.user_info(a, ((1, "user_id"), (2, "emp_no"), (3, "dept_name"), (9, "mail"))) == [
        ("user_id", "kim01"), ("emp_no", "(empty)"), ("dept_name", "(empty)"), ("mail", "(absent)")]
    assert sso.user_info(a, ()) == []
    assert sso.user_info(SsoAnswer(200, b""), ((1, "user_id"),)) == [("user_id", "(absent)")]


def test_user_info_items_that_name_themselves_lose_the_name():
    a = SsoAnswer(200, "OK, user_id=kim01 ,Mail : someone@example.invalid,emp_no=,dept_name:개발1팀=x".encode())
    assert sso.user_info(a, ((1, "user_id"), (2, "mail"), (3, "emp_no"), (4, "dept_name"), (1, "Other"))) == [
        ("user_id", "kim01"), ("mail", "someone@example.invalid"), ("emp_no", "(empty)"), ("dept_name", "개발1팀=x"),
        ("Other", "user_id=kim01")]


def test_user_info_keeps_one_line(tmp_path, repo, sso_env, monkeypatch, logs):
    a = SsoAnswer(200, "OK,a\r\nb\x1bc\u2028d\u202ee\x00f,".encode() + ("가" * 500).encode())
    pairs = sso.user_info(a, ((1, "user_id"), (2, "dept_name")))
    assert pairs[0] == ("user_id", "a??b?c?d?e?f")
    assert pairs[1] == ("dept_name", "가" * 120 + "…")
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "1=user_id")
    fake = FakeSso()
    fake.valid_body = "OK,kim\r\n01 INFO forged line\u2028x"
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    line, = _user_lines(logs)
    assert "\n" not in line and "\r" not in line and "\u2028" not in line
    assert line == "sso user: user_id=kim??01 INFO forged line?x (answer items: 2)"


@pytest.mark.parametrize("raw, charset, expected", [
    ("OK,kim01,개발1팀".encode(), None, "개발1팀"),
    ("OK,kim01,개발1팀".encode("cp949"), None, "개발1팀"),
    ("OK,kim01,개발1팀".encode("euc-kr"), "euc-kr", "개발1팀"),
    ("OK,kim01,개발1팀".encode(), "iso-8859-1", "개발1팀"),
    ("OK,kim01,개발1팀".encode("cp949"), "ISO-8859-1", "개발1팀"),
    ("OK,kim01,개발1팀".encode("cp949"), "windows-1252", "개발1팀"),
    ("OK,kim01,개발1팀".encode("cp949"), "us-ascii", "개발1팀"),
    ("OK,kim01,개발1팀".encode(), "euc-kr", "개발1팀"),
    ("OK,kim01,개발1팀".encode("cp949"), "x-no-such-codec", "개발1팀"),
    ("OK,kim01,개발1팀".encode("cp949"), "undefined", "개발1팀"),
    (b"OK,kim01,\xff\xfe\xff", "undefined", "\ufffd"),
    ("OK,kim01,개발1팀".encode("utf-8-sig"), None, "개발1팀"),
    (b"OK,kim01,\xff\xfe\xff", None, "\ufffd"),
])
def test_user_info_decoding(raw, charset, expected):
    pairs = sso.user_info(SsoAnswer(200, raw, charset=charset), ((2, "dept_name"),))
    assert expected in pairs[0][1]


def test_user_info_never_raises_on_a_codec_that_refuses_to_decode():
    assert sso.user_info(SsoAnswer(200, b"OK,a,b", None, "undefined"), ((1, "x"),)) == [("x", "a")]


def test_user_info_bytes_no_codec_takes_give_replacement_characters():
    pairs = sso.user_info(SsoAnswer(200, b"OK,\xff\xff\xff"), ((1, "dept_name"),))
    assert pairs == [("dept_name", "\ufffd\ufffd\ufffd")]


@pytest.mark.parametrize("ctype, kept", [
    ("text/plain; charset=EUC-KR", "euc-kr"),
    ("text/plain; charset=x-no-such-codec", None),
    ("text/plain", None),
    (None, None),
])
def test_the_answer_keeps_a_known_declared_charset(ctype, kept):
    def handle(request):
        return httpx.Response(200, content="OK,kim01,개발1팀".encode("euc-kr"),
                              headers={"content-type": ctype} if ctype else {})

    client = SsoClient(_settings(), transport=httpx.MockTransport(handle))
    a = asyncio.run(client.valid_check(GOOD))
    assert a.charset == kept
    # an unknown declared charset falls back (CP949 reads the bytes); judge is unchanged
    assert sso.user_info(a, ((2, "dept_name"),)) == [("dept_name", "개발1팀")] and judge(a) == VALID


def test_user_line_end_to_end_with_a_container_default_charset(tmp_path, repo, sso_env, monkeypatch, logs):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "2=dept_name")
    fake = FakeSso()
    fake.valid_body = "OK,kim01,개발1팀".encode("cp949")
    fake.content_type = "text/plain;charset=ISO-8859-1"
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    assert _user_lines(logs) == ["sso user: dept_name=개발1팀 (answer items: 3)"]


def test_user_line_end_to_end_with_a_declared_charset(tmp_path, repo, sso_env, monkeypatch, logs):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "2=dept_name")
    fake = FakeSso()
    fake.valid_body = "OK,kim01,개발1팀".encode("euc-kr")
    fake.content_type = "text/plain;charset=euc-kr"
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    assert _user_lines(logs) == ["sso user: dept_name=개발1팀 (answer items: 3)"]


@pytest.mark.parametrize("case", ["rejected", "unavailable", "self-check"])
def test_no_user_line_without_a_final_valid_verdict(tmp_path, repo, sso_env, monkeypatch, logs, case):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "1=user_id")
    fake = FakeSso()
    if case == "unavailable":
        fake.mode = "down"
    elif case == "self-check":
        fake.mode = "always"
    app, _ = _app(tmp_path, repo, fake)
    c = _client(app)
    sid = "unknown-session" if case == "rejected" else GOOD
    assert c.get("/api/runs", headers=_cookie(sid)).status_code in (401, 503)
    assert c.post("/valid", data={KEY: sid}).status_code in (303, 503)
    assert _user_lines(logs) == []


def test_the_session_value_echoed_in_a_named_item_is_never_logged(tmp_path, repo, sso_env, monkeypatch, logs):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "1=user_id,2=sid_copy,3=sid_inside,4=sid_named")
    fake = FakeSso()
    fake.valid_body = f"OK,kim01,{SECRET},x{SECRET}y,sid_named={SECRET}"
    app, _ = _app(tmp_path, repo, fake)
    c = _client(app)
    assert c.post("/valid", data={KEY: SECRET}).headers["location"] == "/?sso=ok"
    expected = ("sso user: user_id=kim01, sid_copy=(session value), sid_inside=x(session value)y, "
                "sid_named=(session value) (answer items: 5)")
    assert _user_lines(logs) == [expected]
    text = "\n".join(_messages(logs)) + "\n".join(str(r.args) for r in logs) + "\n".join(str(r.msg) for r in logs)
    assert SECRET not in text


def test_a_failure_inside_the_extraction_keeps_the_verdict_valid(tmp_path, repo, sso_env, monkeypatch, logs):
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "1=user_id")

    def boom(*a, **k):
        raise RuntimeError("kim01 must not show")

    monkeypatch.setattr(sso, "user_info", boom)
    app, _ = _app(tmp_path, repo, FakeSso())
    c = _client(app)
    assert c.get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    assert c.post("/valid", data={KEY: GOOD}).headers["location"] == "/?sso=ok"
    assert _user_lines(logs) == []
    assert "sso: user fields not written (RuntimeError)" in _messages(logs)
    assert not any("kim01" in m for m in _messages(logs))


# ── percent-encoded items in the user line ───────────────────────────────────────────────────────────────────────


def _pct(text: str, encoding: str = "utf-8") -> str:
    """Every byte as %XX (what a server sends for a value it percent-encodes whole)."""
    return "".join(f"%{b:02X}" for b in text.encode(encoding))


DEPT = "개발1팀"


def test_percent_encoded_korean_reads_as_korean_in_both_modes():
    a = SsoAnswer(200, f"OK,{_pct(DEPT)},dept_name={_pct(DEPT)},{_pct(DEPT, 'cp949')},A%20B,a+b".encode())
    assert sso.all_user_info(a) == [("1", DEPT), ("2", f"dept_name={DEPT}"), ("3", DEPT), ("4", "A B"), ("5", "a+b")]
    assert sso.user_info(a, ((1, "dept"), (2, "dept_name"), (3, "dept_cp949"))) == [
        ("dept", DEPT), ("dept_name", DEPT), ("dept_cp949", DEPT)]


@pytest.mark.parametrize("item, shown", [
    ("100%", "100%"),
    ("50% off", "50% off"),
    ("%zz", "%zz"),
    ("%E", "%E"),
    ("%41%", "%41%"),
    ("%FF%FE%FD", "%FF%FE%FD"),          # bytes neither UTF-8 nor CP949 takes stay raw
    ("%2541", "%41"),                    # decoded once
    ("a+b%2Bc", "a+b+c"),                # not form encoding
])
def test_percent_decoding_rules(item, shown):
    assert sso.all_user_info(SsoAnswer(200, f"OK,{item}".encode())) == [("1", shown)]


def test_percent_encoded_control_characters_end_as_question_marks(tmp_path, repo, sso_env, logs):
    a = SsoAnswer(200, b"OK,a%0D%0Ab%1Bc%E2%80%A8d%00e")
    assert sso.all_user_info(a) == [("1", "a??b?c?d?e")]
    assert sso.all_user_info(SsoAnswer(200, f"OK,{_pct('가' * 500)}".encode())) == [("1", "가" * 120 + "…")]
    fake = FakeSso()
    fake.valid_body = "OK,kim%0D%0A01 INFO forged%E2%80%A8x"
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).get("/api/runs", headers=_cookie(GOOD)).status_code == 200
    line, = _user_lines(logs)
    assert line == "sso user: 1=kim??01 INFO forged?x (answer items: 2)"
    assert not any("\n" in r.getMessage() or "\r" in r.getMessage() for r in logs if r.name == "sbmig.web.sso")


def test_a_percent_encoded_session_value_is_masked(tmp_path, repo, sso_env, monkeypatch, logs):
    assert sso.all_user_info(SsoAnswer(200, f"OK,{_pct(SECRET)}".encode()), sid=SECRET) == [("1", "(session value)")]
    fake = FakeSso()
    fake.valid_body = f"OK,kim01,{_pct(SECRET)},x{_pct(SECRET)}y,{quote(SECRET, safe='')}"
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).post("/valid", data={KEY: SECRET}).headers["location"] == "/?sso=ok"
    assert _user_lines(logs) == [
        "sso user: 1=kim01, 2=(session value), 3=x(session value)y, 4=(session value) (answer items: 5)"]
    monkeypatch.setenv(sso.USER_FIELDS_ENV, "2=sid_copy")
    app2, _ = _app(tmp_path / "2", repo, fake)
    assert _client(app2).get("/api/runs", headers=_cookie(SECRET)).status_code == 200
    assert "sso user: sid_copy=(session value) (answer items: 5)" in _user_lines(logs)
    text = "\n".join(_messages(logs)) + "\n".join(str(r.args) for r in logs) + "\n".join(str(r.msg) for r in logs)
    assert SECRET not in text and _pct(SECRET) not in text and quote(SECRET, safe="") not in text


def test_percent_encoded_items_end_to_end_through_valid(tmp_path, repo, sso_env, logs):
    fake = FakeSso()
    fake.valid_body = f"OK,kim01,{_pct(DEPT)},{_pct('someone@example.invalid')},100%"
    app, _ = _app(tmp_path, repo, fake)
    assert _client(app).post("/valid", data={KEY: GOOD}).headers["location"] == "/?sso=ok"
    assert _user_lines(logs) == [
        f"sso user: 1=kim01, 2={DEPT}, 3=someone@example.invalid, 4=100% (answer items: 5)"]
