"""v2.1z-ei: `sbmig.web.registrant_guard.RegistrantGuard` on raw ASGI scopes (no HTTP client normalises the path).

The guard refuses every `/api/runs/<id>…` and `/api/remediations/<id>…` that is not the signed-on person's with one
404, never calls the app for a refused request, never reads the body, and asks the store in a worker thread.
"""
from __future__ import annotations

import asyncio
import json
import threading

import pytest

from sbmig.web.registrant_guard import RegistrantGuard, guarded_id
from sbmig.web.registrants import PERSON_SCOPE_KEY, REMEDIATION_PREFIX, UNAVAILABLE_KO

from .registrants_fake import FakeRegistrants

RUN_A = "projA-20261216-120000-abcdef"
REM_A = "r20261216-120004-abcdef"
CHAINED = "projA-20261216-120000-abcdef"


class App:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def __call__(self, scope, receive, send):
        self.calls.append(scope.get("path", scope["type"]))
        if scope["type"] == "http":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"handler"})


def _rem_key(rid: str) -> str | None:
    if rid == REM_A:
        return REMEDIATION_PREFIX + rid
    if rid == CHAINED:
        return rid
    return None


def _guard(store=None, rem_key=_rem_key):
    app = App()
    store = store if store is not None else FakeRegistrants({RUN_A: "person-a", REMEDIATION_PREFIX + REM_A: "person-a"})
    return RegistrantGuard(app, registrants=store, remediation_key=rem_key), app, store


def _call(guard, path: str, person: str | None = "person-b", method: str = "GET", kind: str = "http",
          root_path: str = "") -> tuple[int | None, dict, bytes, list[dict]]:
    scope = {"type": kind, "path": path, "raw_path": path.encode("utf-8", "surrogateescape"), "method": method,
             "root_path": root_path, "query_string": b"", "headers": []}
    if person is not None:
        scope[PERSON_SCOPE_KEY] = person
    sent: list[dict] = []

    async def receive():
        raise AssertionError("the guard read the request body")

    async def send(message):
        sent.append(message)

    asyncio.run(guard(scope, receive, send))
    start = next((m for m in sent if m["type"] == "http.response.start"), None)
    status = start["status"] if start else None
    headers = {k.decode(): v.decode() for k, v in (start["headers"] if start else [])}
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, headers, body, sent


@pytest.mark.parametrize("path, expected", [
    ("/api/runs", None),
    ("/api/runs/", None),
    ("/api/remediations", None),
    ("/api/remediations/", None),
    ("/api/remediations/readiness", None),
    ("/api/remediations/readiness/", ("/api/remediations/", "readiness")),
    ("/api/runs/x", ("/api/runs/", "x")),
    ("/api/runs/x/files/report.md", ("/api/runs/", "x")),
    ("/api/runs//files", ("/api/runs/", "")),
    ("/api/remediations/r1/result", ("/api/remediations/", "r1")),
    ("/API/runs/x", None),
    ("/api/runsx/y", None),
    ("/admin/api/runs/x/logs.zip", None),
    ("/admin/api/runs/x/log", None),
    ("/admin/api/live", None),
    ("/static/x", None),
    ("/", None),
])
def test_guarded_id(path, expected):
    assert guarded_id(path) == expected


def test_the_registrant_reaches_the_app():
    guard, app, _ = _guard()
    status, _, body, _ = _call(guard, f"/api/runs/{RUN_A}/files/report.md", person="person-a")
    assert status == 200 and body == b"handler" and app.calls == [f"/api/runs/{RUN_A}/files/report.md"]


@pytest.mark.parametrize("path", [
    f"/api/runs/{RUN_A}",
    f"/api/runs/{RUN_A}/",
    f"/api/runs/{RUN_A}/events",
    "/api/runs/projZ-20261216-120000-abcdef",       # nobody registered it
    "/api/runs/..",
    f"/api/runs/../{RUN_A}",
    f"/api/runs/{RUN_A}\n",
    "/api/runs/" + "x" * 5000,
    "/api/runs//stop",
    f"/api/remediations/{REM_A}",
    f"/api/remediations/{CHAINED}/result",
    "/api/remediations/r20261216-999999-abcdef",
    "/api/remediations/..",
])
@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "POST", "DELETE"])
def test_one_404_for_everything_that_is_not_yours(path, method):
    guard, app, _ = _guard()
    status, headers, body, _ = _call(guard, path, method=method)
    assert app.calls == []
    assert status == 404 and json.loads(body) == {"error": "unknown run"}
    assert headers["cache-control"] == "no-store" and headers["content-type"] == "application/json"


def test_the_404_is_byte_identical_for_foreign_unregistered_and_bad_ids():
    guard, _, _ = _guard()
    answers = {(s, tuple(sorted(h.items())), b) for s, h, b, _ in
               (_call(guard, p) for p in (f"/api/runs/{RUN_A}", "/api/runs/projZ-20261216-120000-abcdef",
                                          "/api/runs/" + "x" * 5000, f"/api/remediations/{REM_A}",
                                          "/api/remediations/nope"))}
    assert len(answers) == 1


def test_bad_ids_are_refused_without_asking_the_store():
    guard, _, store = _guard()
    for path in ("/api/runs/" + "x" * 5000, "/api/runs/..", f"/api/runs/{RUN_A}\n", "/api/runs/a b",
                 "/api/runs//x", "/api/remediations/nope"):
        assert _call(guard, path)[0] == 404
    assert store.calls == []


def test_no_person_in_the_scope_is_403_on_guarded_paths_only():
    guard, app, _ = _guard()
    status, _headers, body, _ = _call(guard, f"/api/runs/{RUN_A}", person=None)
    assert status == 403 and json.loads(body)["code"] == "no_person" and app.calls == []
    assert _call(guard, "/api/configs", person=None)[0] == 200


def test_registry_down_is_503_and_never_show_everything():
    store = FakeRegistrants({RUN_A: "person-a"})
    store.down = True
    guard, app, _ = _guard(store)
    status, _headers, body, _ = _call(guard, f"/api/runs/{RUN_A}", person="person-a")
    data = json.loads(body)
    assert status == 503 and app.calls == []
    assert data == {"error": "the registry of registrants cannot be reached: try again shortly",
                    "code": "registry_unavailable", "message_ko": UNAVAILABLE_KO}


def test_an_unexpected_store_failure_is_503_too():
    class Broken(FakeRegistrants):
        def is_registrant(self, key, person):
            raise KeyError("x")

    guard, app, _ = _guard(Broken())
    assert _call(guard, f"/api/runs/{RUN_A}", person="person-a")[0] == 503 and app.calls == []


def test_store_and_remediation_lookups_run_in_a_worker_thread():
    main = threading.get_ident()
    threads: list[int] = []

    class Spy(FakeRegistrants):
        def is_registrant(self, key, person):
            threads.append(threading.get_ident())
            return super().is_registrant(key, person)

    def rem_key(rid):
        threads.append(threading.get_ident())
        return _rem_key(rid)

    guard, _, _ = _guard(Spy({RUN_A: "person-a", REMEDIATION_PREFIX + REM_A: "person-a"}), rem_key)
    _call(guard, f"/api/runs/{RUN_A}", person="person-a")
    _call(guard, f"/api/remediations/{REM_A}", person="person-a")
    assert len(threads) == 3 and main not in threads


def test_a_root_path_does_not_hide_the_route_path():
    guard, app, _ = _guard()
    status, *_ = _call(guard, f"/sbmig/api/runs/{RUN_A}", root_path="/sbmig")
    assert status == 404 and app.calls == []


def test_websocket_on_a_guarded_path_is_closed():
    guard, app, _ = _guard()
    *_, sent = _call(guard, f"/api/runs/{RUN_A}/events", kind="websocket")
    assert sent == [{"type": "websocket.close", "code": 1008}] and app.calls == []


def test_unguarded_paths_and_lifespan_pass_without_asking():
    guard, app, store = _guard()
    for path in ("/", "/static/app.js", "/api/configs", "/api/runs", "/api/remediations",
                 "/api/remediations/readiness", "/admin/api/runs/x/logs.zip", "/admin/api/runs/x/log",
                 "/admin/api/live", "/api/threads"):
        assert _call(guard, path)[0] == 200
    _call(guard, "", kind="lifespan")
    assert store.calls == [] and len(app.calls) == 11


# ── one question for "not yours" and "no such run" (timing and failure must not tell them apart) ──────────────────

def test_a_foreign_id_and_a_missing_id_make_the_same_store_calls_every_time():
    guard, app, store = _guard()
    ghost = "projZ-20261216-120000-abcdef"
    for _ in range(3):
        store.calls.clear()
        assert _call(guard, f"/api/runs/{RUN_A}", person="person-b")[0] == 404
        foreign = list(store.calls)
        store.calls.clear()
        assert _call(guard, f"/api/runs/{ghost}", person="person-b")[0] == 404
        missing = list(store.calls)
        assert [m for m, _ in foreign] == [m for m, _ in missing] == ["is_registrant"]
    assert app.calls == []


def test_the_guard_never_asks_person_of():
    class NoPersonOf(FakeRegistrants):
        def person_of(self, key):
            raise AssertionError("the guard asked person_of")

    guard, _app, _ = _guard(NoPersonOf({RUN_A: "person-a"}))
    assert _call(guard, f"/api/runs/{RUN_A}", person="person-a")[0] == 200
    assert _call(guard, f"/api/runs/{RUN_A}", person="person-b")[0] == 404


def test_with_the_store_down_a_foreign_id_and_a_missing_id_both_get_the_503():
    guard, _app, store = _guard()
    assert _call(guard, f"/api/runs/{RUN_A}", person="person-a")[0] == 200     # A's own id is served
    store.down = True
    foreign = _call(guard, f"/api/runs/{RUN_A}", person="person-b")
    missing = _call(guard, "/api/runs/projZ-20261216-120000-abcdef", person="person-b")
    assert foreign[0] == missing[0] == 503
    assert foreign[1] == missing[1] and foreign[2] == missing[2]
