"""v2.1z-ei: the registry of registrants wired into the real app (`create_app(registrants=...)`).

The heart is the route walk: for EVERY route of the built app that has a path parameter, person B sends the request
with person A's id in the place of the first parameter; the handler must not be reached (a spy wraps each route's
ASGI app) and the answer must be the one 404 the guard gives for an id nobody registered or that does not exist.
A route with a path parameter that is neither under `/api/runs/` / `/api/remediations/` nor on the short allow-list
fails the walk, so a later route cannot be forgotten.

Fakes only: the SSO server is an `httpx.MockTransport`, the cookie key `EXAMPLE-SESSION-ID`, hosts
`*.example.invalid`, persons `person-a` / `person-b`; the store is `tests/web/registrants_fake.py`.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.routing import Mount

import sbmig.core.config as core_config
import sbmig.web.app as app_mod
from sbmig.core.config import PACKAGE_ROOT
from sbmig.web import create_app, sso
from sbmig.web import registrants as reg
from sbmig.web.app import OPEN_ENV, TOKEN_ENV
from sbmig.web.registrant_guard import RegistrantGuard

from .registrants_fake import FakeRegistrants
from .test_job_mode import TEMPLATE, FakeJobClient, FakePod

KEY = "EXAMPLE-SESSION-ID"
BASE = "https://sso.example.invalid"
SID_A, SID_B, SID_NOBODY = "sid-person-a", "sid-person-b", "sid-without-person"
PERSON_A, PERSON_B = "person-a", "person-b"
RUN_A = "projA-20261216-120000-abcdef"           # registered to person A, with a real run folder
RUN_B = "projB-20261216-120001-abcdef"           # registered to person B
RUN_ORPHAN = "projC-20261216-120002-abcdef"      # a real run folder nobody registered
RUN_NONE = "projD-20261216-120003-abcdef"        # registered nowhere, no folder
REM_A = "r20261216-120004-abcdef"                # a stand-alone remediation of person A (registry key rem:<id>)
REM_NONE = "r20261216-120005-abcdef"
CFG = "artifacts.local-e2e.yml"
EMPTY_ZIP = b"PK\x05\x06" + b"\0" * 18
# routes with a path parameter that the guard does not cover on purpose
ALLOWED_PREFIXES = ("/admin/api/", "/static")
NOT_YOURS = {"error": "unknown run"}


class FakeSso:
    def __init__(self) -> None:
        self.answers = {SID_A: f"OK,{PERSON_A},Kim", SID_B: f"OK,{PERSON_B},Lee", SID_NOBODY: "OK"}
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        name, _, sid = request.headers.get("cookie", "").partition("=")
        if name == KEY and sid in self.answers:
            return httpx.Response(200, text=self.answers[sid])
        return httpx.Response(200, text="Unauthenticated,")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    shutil.copy(PACKAGE_ROOT / "config" / CFG, repo / "config" / CFG)
    return repo


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (*sso.ALL_ENVS, *reg.ALL_ENVS, TOKEN_ENV, OPEN_ENV, "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
                 "SSL_CERT_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(app_mod, "load_dotenv_files", lambda *a, **k: None)
    monkeypatch.setattr(core_config, "load_dotenv_files", lambda *a, **k: None)


@pytest.fixture
def sso_env(monkeypatch):
    for k, v in {sso.BASE_URL_ENV: BASE, sso.VALID_PATH_ENV: "/api/validcheck",
                 sso.REDIRECT_URL_ENV: BASE + "/login", sso.COOKIE_ENV: KEY}.items():
        monkeypatch.setenv(k, v)


def _store() -> FakeRegistrants:
    return FakeRegistrants({RUN_A: PERSON_A, RUN_B: PERSON_B, reg.remediation_key(REM_A): PERSON_A})


def _app(tmp_path: Path, repo: Path, store, **kw):
    out = tmp_path / "out"
    app = create_app(out, repo, sso_transport=FakeSso().transport, registrants=store, **kw)
    return app, out


def _client(app) -> TestClient:
    return TestClient(app, follow_redirects=False, raise_server_exceptions=False)


def _as(sid: str) -> dict[str, str]:
    return {"cookie": f"{KEY}={sid}"}


def _make_run(out: Path, rid: str) -> None:
    (out / rid).mkdir(parents=True, exist_ok=True)


def _make_rem(out: Path, rid: str) -> None:
    from sbmig.remediations.service import REMEDIATIONS_DIR, RunPaths
    paths = RunPaths(out / REMEDIATIONS_DIR / rid)
    paths.state.parent.mkdir(parents=True, exist_ok=True)
    paths.state.write_text("{}", encoding="utf-8")


def _all_routes(app) -> list[tuple[str, set[str], object]]:
    """(full path, methods, route object) of every route, also those of included routers (FastAPI keeps them nested)."""
    out = []
    for route in app.router.routes:
        contexts = getattr(route, "effective_route_contexts", None)
        if callable(contexts):
            for ctx in contexts():
                out.append((ctx.path_format, set(ctx.methods or {"GET"}), ctx.original_route))
        elif isinstance(route, Mount):
            out.append((route.path + "/{path:path}", set(), route))
        else:
            out.append((route.path, set(getattr(route, "methods", None) or {"GET"}), route))
    return out


def _spy_routes(app) -> list[str]:
    """Wrap every route's `handle` so a test can tell which handlers were reached."""
    reached: list[str] = []
    for path, _methods, route in _all_routes(app):
        if isinstance(route, Mount):
            continue
        inner = route.handle

        async def spy(scope, receive, send, _inner=inner, _path=path):
            reached.append(_path)
            await _inner(scope, receive, send)

        route.handle = spy
    return reached


def _url(path: str, first: str) -> str:
    """The route path with `first` in the first parameter and a harmless value in the others."""
    names = [seg[1:-1].split(":")[0] for seg in path.split("/") if seg.startswith("{")]
    values = {"name": "report.md", "n": "0"}
    out = path
    for i, name in enumerate(names):
        value = first if i == 0 else values.get(name, "x")
        out = out.replace("{" + name + "}", value, 1).replace("{" + name + ":path}", value, 1)
    return out


def _param_routes(app) -> list[tuple[str, list[str]]]:
    return [(path, sorted(methods)) for path, methods, route in _all_routes(app) if "{" in path]


def _answer(resp: httpx.Response) -> tuple[int, bytes, dict[str, str]]:
    return resp.status_code, resp.content, dict(resp.headers)


# ── the route walk ───────────────────────────────────────────────────────────────────────────────────────────────

def test_every_route_with_a_path_parameter_refuses_another_persons_id(tmp_path, repo, sso_env):
    store = _store()
    app, out = _app(tmp_path, repo, store)
    _make_run(out, RUN_A)
    _make_run(out, RUN_ORPHAN)
    _make_rem(out, REM_A)
    reached = _spy_routes(app)
    routes = _param_routes(app)
    guarded = [(p, m) for p, m in routes if p.startswith(("/api/runs/", "/api/remediations/"))]
    stray = [p for p, _ in routes if (p, _) not in guarded and not p.startswith(ALLOWED_PREFIXES)]
    assert not stray, f"routes with a path parameter outside the guard and the allow-list: {stray}"
    assert len(guarded) >= 12, guarded          # runs, files, events, stop, codediff x3, remediations x6
    with _client(app) as c:
        checked = 0
        for path, methods in guarded:
            firsts = [RUN_A] if path.startswith("/api/runs/") else [RUN_A, REM_A]
            for method in methods:
                if method == "HEAD":
                    continue
                for first in firsts:
                    reference = None
                    for victim in (first, RUN_ORPHAN, RUN_NONE, REM_NONE, "%2E%2E", "a%2Fb", "x" * 5000):
                        before = len(reached)
                        resp = c.request(method, _url(path, victim), headers=_as(SID_B))
                        assert len(reached) == before, f"{method} {path} reached the handler for person B ({victim})"
                        answer = _answer(resp)
                        assert answer[0] == 404 and resp.json() == NOT_YOURS, (method, path, victim, answer)
                        assert resp.headers["cache-control"] == "no-store"
                        if reference is None:
                            reference = answer
                        assert answer == reference, (method, path, victim)
                        checked += 1
                    # the positive control: person A reaches the same handler with the same address
                    if method == "DELETE":
                        continue        # deleting A's remediation would change what the next rows see
                    before = len(reached)
                    c.request(method, _url(path, first), headers=_as(SID_A))
                    assert reached[before:] == [path], (method, path, first, reached[before:])
        assert checked >= 6 * len(guarded)
    # the store was asked about A's ids only through is_registrant: never person_of, keys_of, record, forget, everyone
    assert {m for m, _ in store.calls} <= {"is_registrant"}


def test_head_and_options_get_the_same_404(tmp_path, repo, sso_env):
    app, out = _app(tmp_path, repo, _store())
    _make_run(out, RUN_A)
    reached = _spy_routes(app)
    with _client(app) as c:
        for method in ("HEAD", "OPTIONS", "PUT", "PATCH"):
            resp = c.request(method, f"/api/runs/{RUN_A}", headers=_as(SID_B))
            assert resp.status_code == 404 and resp.headers["cache-control"] == "no-store", method
        assert reached == []


@pytest.mark.parametrize("raw", [
    f"/api/runs/{RUN_A}%2Ffiles%2Freport.md",
    f"/api/runs/{RUN_A}/",
    f"/api/runs/{RUN_A}//files/report.md",
    "/api/runs//files/report.md",
    f"/api/runs/{RUN_A}/../{RUN_A}",
    f"/api/remediations/{RUN_A}/",
    f"/api/remediations/{REM_A}%2Fresult",
    "/api/remediations/readiness/",
])
def test_path_tricks_never_reach_a_handler_for_person_b(tmp_path, repo, sso_env, raw):
    app, out = _app(tmp_path, repo, _store())
    _make_run(out, RUN_A)
    _make_rem(out, REM_A)
    reached = _spy_routes(app)
    with _client(app) as c:
        resp = c.get(raw, headers=_as(SID_B))
    assert resp.status_code == 404 and resp.json() == NOT_YOURS, (raw, resp.status_code, resp.text)
    assert reached == []


def test_upper_case_prefix_matches_no_route_and_reaches_no_handler(tmp_path, repo, sso_env):
    app, out = _app(tmp_path, repo, _store())
    _make_run(out, RUN_A)
    reached = _spy_routes(app)
    with _client(app) as c:
        for raw in (f"/API/runs/{RUN_A}", f"/Api/Runs/{RUN_A}/files/report.md", f"/api/RUNS/{RUN_A}"):
            assert c.get(raw, headers=_as(SID_B)).status_code == 404
    assert reached == []


def test_the_list_and_create_paths_and_readiness_pass_untouched(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, _store())
    reached = _spy_routes(app)
    with _client(app) as c:
        assert c.get("/api/remediations/readiness", headers=_as(SID_B)).status_code != 404
        assert c.get("/api/configs", headers=_as(SID_B)).status_code == 200
        assert c.get("/api/runs", headers=_as(SID_B)).status_code == 200
    assert "/api/remediations/readiness" in reached and "/api/runs" in reached


# ── no person, registry down ─────────────────────────────────────────────────────────────────────────────────────

def test_a_valid_session_without_a_person_is_refused_everywhere(tmp_path, repo, sso_env):
    app, out = _app(tmp_path, repo, _store())
    _make_run(out, RUN_A)
    reached = _spy_routes(app)
    with _client(app) as c:
        for path in ("/api/runs", f"/api/runs/{RUN_A}", "/api/configs"):
            resp = c.get(path, headers=_as(SID_NOBODY))
            assert resp.status_code == 403 and resp.json()["code"] == "no_person", path
        page = c.get("/", headers=_as(SID_NOBODY))
        assert page.status_code == 403 and "로그인한 사용자를 확인하지 못했습니다" in page.text
    assert reached == []


def test_registry_down_is_503_on_guarded_routes_list_and_upload(tmp_path, repo, sso_env):
    store = _store()
    app, out = _app(tmp_path, repo, store)
    _make_run(out, RUN_A)
    store.down = True
    reached = _spy_routes(app)
    with _client(app) as c:
        for method, path in (("GET", f"/api/runs/{RUN_A}"), ("GET", "/api/runs"),
                             ("POST", "/api/runs?project=demo&name=a.zip")):
            resp = c.request(method, path, headers=_as(SID_A), content=EMPTY_ZIP if method == "POST" else None)
            assert resp.status_code == 503, (method, path, resp.text)
            body = resp.json()
            assert body["code"] == "registry_unavailable" and body["message_ko"] == reg.UNAVAILABLE_KO
            assert "show" not in body
    assert reached in ([], ["/api/runs"], ["/api/runs", "/api/runs"])     # the list and the upload are handlers
    assert not [p for p in out.iterdir() if p.is_dir() and not p.name.startswith("_") and p.name != RUN_A]


# ── lists and uploads ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def job_app(tmp_path, repo, sso_env, monkeypatch):
    monkeypatch.setenv("SBMIG_JOB_POLL_S", "0.05")
    monkeypatch.setenv("SBMIG_JOB_TEMPLATE", str(TEMPLATE))
    store = FakeRegistrants()
    job = FakeJobClient(phases=["Creating"], pod=FakePod(), out_dir=tmp_path / "out")
    app, out = _app(tmp_path, repo, store, mode="k8s-job", job_client=job)
    return app, out, store


def _upload(c: TestClient, sid: str, project: str) -> httpx.Response:
    return c.post(f"/api/runs?name=p.zip&project={project}&configs={CFG}", content=EMPTY_ZIP, headers=_as(sid))


def test_each_person_lists_only_their_own_runs(job_app):
    app, out, store = job_app
    with _client(app) as c:
        ra = _upload(c, SID_A, "alpha")
        rb = _upload(c, SID_B, "beta")
        assert ra.status_code == 202 and rb.status_code == 202, (ra.text, rb.text)
        rid_a, rid_b = ra.json()["run_id"], rb.json()["run_id"]
        assert store.rows == {rid_a: PERSON_A, rid_b: PERSON_B}
        _make_run(out, RUN_ORPHAN)                 # a run from before the registry: nobody's
        la = c.get("/api/runs", headers=_as(SID_A)).json()
        lb = c.get("/api/runs", headers=_as(SID_B)).json()
        assert [r["run_id"] for r in la["runs"]] == [rid_a] and la["person"] == PERSON_A
        assert [r["run_id"] for r in lb["runs"]] == [rid_b] and lb["person"] == PERSON_B
        assert "parallel" in la
        # keep is honoured only for one of the person's own runs
        assert [r["run_id"] for r in c.get(f"/api/runs?keep={rid_b}", headers=_as(SID_A)).json()["runs"]] == [rid_a]
        # A reads A's run, B gets the one 404 for it
        assert c.get(f"/api/runs/{rid_a}", headers=_as(SID_A)).status_code == 200
        assert c.get(f"/api/runs/{rid_a}", headers=_as(SID_B)).json() == NOT_YOURS


def test_upload_asks_the_registry_before_the_body_and_records_after_the_claim(job_app):
    app, _out, store = job_app
    with _client(app) as c:
        resp = _upload(c, SID_A, "alpha")
        assert resp.status_code == 202
    calls = [m for m, _ in store.calls]
    assert calls[:2] == ["ping", "record"], calls
    assert store.calls[1] == ("record", resp.json()["run_id"])


def test_upload_whose_record_fails_starts_nothing_and_is_503(job_app):
    app, out, store = job_app

    def broken(key, person):
        raise reg.RegistryUnavailable(reg.UNAVAILABLE_ERROR)

    store.record = broken
    with _client(app) as c:
        resp = _upload(c, SID_A, "alpha")
    assert resp.status_code == 503 and resp.json()["code"] == "registry_unavailable"
    assert not [p for p in out.iterdir() if p.is_dir() and not p.name.startswith("_")]
    assert app.state.manager.runs == {}


# ── start, wiring, off ───────────────────────────────────────────────────────────────────────────────────────────

def test_registry_without_sso_refuses_the_start(tmp_path, repo):
    with pytest.raises(reg.RegistrantsConfigError) as e:
        create_app(tmp_path / "out", repo, registrants=_store())
    assert str(e.value).startswith(reg.CONFIG_ERROR) and "needs SSO sign-on" in str(e.value)


def test_registry_from_the_environment_without_sso_refuses_the_start(tmp_path, repo, monkeypatch):
    monkeypatch.setenv(reg.HOST_ENV, "db.example.invalid")
    monkeypatch.setenv(reg.PASSWORD_ENV, "made-up-throwaway-1")
    with pytest.raises(reg.RegistrantsConfigError) as e:
        create_app(tmp_path / "out", repo)
    assert "made-up-throwaway-1" not in str(e.value) and "needs SSO sign-on" in str(e.value)


def test_the_registry_is_built_from_the_environment(tmp_path, repo, sso_env, monkeypatch):
    monkeypatch.setenv(reg.HOST_ENV, "db.example.invalid")
    monkeypatch.setenv(reg.PASSWORD_ENV, "made-up-throwaway-2")
    app = create_app(tmp_path / "out", repo, sso_transport=FakeSso().transport)
    assert isinstance(app.state.registrants, reg.Registrants)
    assert "made-up-throwaway-2" not in repr(app.state.registrants)


def test_lifespan_starts_and_closes_the_store_and_logs_the_shape(tmp_path, repo, sso_env, monkeypatch):
    monkeypatch.setenv(sso.PERSON_ITEM_ENV, "2")
    records: list[logging.LogRecord] = []

    class Catch(logging.Handler):
        def emit(self, record):
            records.append(record)

    lg = logging.getLogger("sbmig.web")
    h = Catch(level=logging.DEBUG)
    lg.addHandler(h)
    try:
        store = _store()
        app, _ = _app(tmp_path, repo, store)
        with _client(app):
            assert store.started
        assert store.closed
        store2 = _store()
        store2.down = True
        app2, _ = _app(tmp_path / "second", repo, store2)
        with _client(app2):
            pass
    finally:
        lg.removeHandler(h)
    lines = [r.getMessage() for r in records]
    assert any(ln.startswith("registrants: registry on (") and "person = answer item 2" in ln for ln in lines)
    assert "registrants: ready" in lines
    assert any(ln.startswith("registrants: not reachable at start (") for ln in lines)
    assert not any(PERSON_A in ln for ln in lines)


def test_lifespan_starts_the_store_with_the_start_wait(tmp_path, repo, sso_env):
    """v2.1z-ej C1: the database is a second container of the web pod and may answer later than the server starts."""
    assert reg.START_WAIT_S == 45.0 and reg.START_RETRY_S == 1.0
    store = _store()
    app, _ = _app(tmp_path, repo, store)
    with _client(app):
        assert store.start_waits == [reg.START_WAIT_S]


@pytest.mark.parametrize("listens_after", [None, 3])
def test_lifespan_with_a_database_that_is_still_starting(tmp_path, repo, sso_env, listens_after):
    """The real store with a fake driver: the log lines a start prints when the engine answers late or never."""
    settings = reg.RegistrantSettings(host="db.example.invalid", password="made-up-throwaway-3")
    now = [0.0]
    tries = [0]

    class Conn:
        def run(self, sql, **params):
            return [[1]]

        def close(self):
            pass

    def connect(_settings):
        tries[0] += 1
        if listens_after is None or tries[0] <= listens_after:
            raise OSError("connection refused")
        return Conn()

    def sleep(s):
        now[0] += s

    store = reg.Registrants(settings, connect=connect, clock=lambda: now[0], sleep=sleep)
    records: list[logging.LogRecord] = []

    class Catch(logging.Handler):
        def emit(self, record):
            records.append(record)

    lg = logging.getLogger("sbmig.web")
    h = Catch(level=logging.DEBUG)
    lg.addHandler(h)
    try:
        app, _ = _app(tmp_path, repo, store)
        with _client(app):
            pass
    finally:
        lg.removeHandler(h)
    lines = [(r.levelname, r.getMessage()) for r in records if r.getMessage().startswith("registrants:")]
    waiting = ("INFO", "registrants: the database at db.example.invalid:5432/sbmig as sbmig_web does not answer yet: "
                       "waiting up to 45s")
    assert lines[0][1].startswith("registrants: registry on (") and lines[1] == waiting
    if listens_after is None:
        assert now[0] == 45.0 and tries[0] == 46
        assert [lv for lv, _ in lines[2:]] == ["WARNING", "WARNING"]
        assert lines[2][1].startswith("registrants: cannot ask the registry at ")
        assert lines[3][1].startswith("registrants: not reachable at start (")
    else:
        assert now[0] == 3.0 and tries[0] == 4
        assert lines[2:] == [("INFO", "registrants: ready")]
    assert not any("made-up-throwaway-3" in m for _, m in lines)


def test_a_server_without_the_registry_never_starts_one(tmp_path, repo, sso_env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(reg.Registrants, "start", lambda self, wait_s=0.0: calls.append(wait_s) or True)
    for app in (create_app(tmp_path / "out", repo, sso_transport=FakeSso().transport),
                create_app(tmp_path / "out2", repo)):
        with _client(app):
            pass
    assert calls == []


def test_middleware_order_sso_outside_registrant_guard_outside_the_rest(tmp_path, repo, sso_env):
    app, _ = _app(tmp_path, repo, _store())
    names = [m.cls.__name__ for m in app.user_middleware]
    # user_middleware[0] is the outermost
    assert names[:3] == ["SsoGuard", "RegistrantGuard", "TokenGuard"], names


def test_off_no_guard_no_person_key_no_store(tmp_path, repo, sso_env):
    app = create_app(tmp_path / "out", repo, sso_transport=FakeSso().transport)
    assert app.state.registrants is None
    assert RegistrantGuard not in [m.cls for m in app.user_middleware]
    sso_guard = next(m for m in app.user_middleware if m.cls.__name__ == "SsoGuard")
    assert not sso_guard.kwargs.get("person_required", False)
    with _client(app) as c:
        body = c.get("/api/runs", headers=_as(SID_A)).json()
        assert "person" not in body and set(body) >= {"runs", "parallel"}
        # with the registry off a valid session without a person item is let in as before
        assert c.get("/api/runs", headers=_as(SID_NOBODY)).status_code == 200


def test_off_without_sso_nothing_changes(tmp_path, repo):
    app = create_app(tmp_path / "out", repo)
    assert app.state.registrants is None
    assert [m.cls.__name__ for m in app.user_middleware] == ["TokenGuard"]
    with TestClient(app) as c:
        assert "person" not in c.get("/api/runs").json()


# ── routes without a path parameter that would name other persons' runs ──────────────────────────────────────────

def test_the_thread_dump_is_refused_with_the_registry_on_and_writes_no_file(tmp_path, repo, sso_env):
    app, out = _app(tmp_path, repo, _store())
    with _client(app) as c:
        resp = c.get("/api/threads", headers=_as(SID_A))
    assert resp.status_code == 403 and resp.headers["cache-control"] == "no-store"
    assert resp.json() == {"error": app_mod.THREADS_REFUSED}
    assert "SIGUSR1" in resp.json()["error"]
    assert not list(out.glob("threads-*")) if out.is_dir() else True


def test_the_thread_dump_is_unchanged_with_the_registry_off(tmp_path, repo, sso_env):
    app = create_app(tmp_path / "out", repo, sso_transport=FakeSso().transport)
    with _client(app) as c:
        resp = c.get("/api/threads", headers=_as(SID_A))
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/plain")
    assert "Thread" in resp.text or "thread" in resp.text



# ── a registry row of a start that failed after the claim ────────────────────────────────────────────────────────

def _run_folders(out: Path) -> list[str]:
    return sorted(p.name for p in out.iterdir() if p.is_dir() and not p.name.startswith("_")) if out.is_dir() else []


def test_a_bad_zip_after_the_claim_leaves_no_row_and_no_folder(tmp_path, repo, sso_env):
    store = FakeRegistrants()
    app, out = _app(tmp_path, repo, store)          # in-process: start_file opens the zip after the claim
    with _client(app) as c:
        # a zip signature with a broken body: accepted by the handler's PK check, refused by start_file after the claim
        resp = c.post(f"/api/runs?name=p.zip&project=alpha&configs={CFG}", content=b"PK\x03\x04 not a zip",
                      headers=_as(SID_A))
    assert resp.status_code == 400, resp.text
    methods = [m for m, _ in store.calls]
    assert "record" in methods and "forget" in methods, methods
    assert store.rows == {} and _run_folders(out) == []


def test_a_failing_forget_does_not_change_the_answer(tmp_path, repo, sso_env):
    store = FakeRegistrants()
    app, out = _app(tmp_path, repo, store)

    def broken(key):
        raise reg.RegistryUnavailable(reg.UNAVAILABLE_ERROR)

    store.forget = broken
    with _client(app) as c:
        resp = c.post(f"/api/runs?name=p.zip&project=alpha&configs={CFG}", content=b"PK\x03\x04 not a zip",
                      headers=_as(SID_A))
    assert resp.status_code == 400 and "error" in resp.json()
    reference = FakeRegistrants()
    app2, _ = _app(tmp_path / "second", repo, reference)
    with _client(app2) as c:
        same = c.post(f"/api/runs?name=p.zip&project=alpha&configs={CFG}", content=b"PK\x03\x04 not a zip",
                      headers=_as(SID_A))
    # the message names the upload's own path (a new run id each time): compare up to the path
    def shape(r):
        return r.status_code, sorted(r.json()), r.json()["error"].split(" /")[0]

    assert shape(same) == shape(resp)
    assert _run_folders(out) == []


def test_a_row_whose_folder_still_exists_is_kept(job_app, monkeypatch):
    app, _out, store = job_app
    mgr = app.state.manager

    def start_file(incoming, *a, on_claim=None, **k):
        rid = "alpha-20261216-120000-abcdef"
        (Path(mgr.out_dir) / rid).mkdir(parents=True)
        on_claim(rid)
        raise ValueError("refused after the claim, folder left in place")

    monkeypatch.setattr(mgr, "start_file", start_file)
    with _client(app) as c:
        resp = _upload(c, SID_A, "alpha")
    assert resp.status_code == 400
    assert store.rows == {"alpha-20261216-120000-abcdef": PERSON_A}
    assert "forget" not in [m for m, _ in store.calls]


def test_a_successful_start_keeps_the_row(job_app):
    app, _out, store = job_app
    with _client(app) as c:
        resp = _upload(c, SID_A, "alpha")
    assert resp.status_code == 202
    assert store.rows == {resp.json()["run_id"]: PERSON_A}
    assert "forget" not in [m for m, _ in store.calls]
