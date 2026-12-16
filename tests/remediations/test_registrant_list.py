"""v2.1z-ei: the remediation manager and its list / upload / delete routes take the registry of registrants.

`RemediationManager.list(page, size, only=...)` holds only items whose registry key is in `only` (``rem:<id>`` for a
stand-alone remediation, the run id for a chained one) and `total` counts only those; `submit(..., on_claim=...)`
calls `on_claim(id)` once the id is claimed, and its exception removes the folder and propagates. The routes read the
person from the ASGI scope and the store from `app.state.registrants`; no store = today's behaviour.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sbmig.core.config import PACKAGE_ROOT, load_config
from sbmig.remediations import service as service_mod
from sbmig.remediations.api import create_router
from sbmig.web import registrants as reg

from ..web.registrants_fake import FakeRegistrants
from .fakes import DEFAULT_FILES, deterministic_zip
from .test_service import RUN_ID, WAIT, chained, job_manager, manager, upload

ZIP = deterministic_zip({k: v.encode() for k, v in DEFAULT_FILES.items()})
UNAVAILABLE = {"error": reg.UNAVAILABLE_ERROR, "code": reg.UNAVAILABLE_CODE, "message_ko": reg.UNAVAILABLE_KO}
NO_PERSON = {"error": reg.NO_PERSON_ERROR, "code": reg.NO_PERSON_CODE, "sso": True}


@pytest.fixture(scope="module")
def base_cfg():
    cfg = load_config(PACKAGE_ROOT / "config" / "artifacts.local-e2e.yml")
    return cfg.model_copy(update={"remediation": cfg.remediation.model_copy(update={"trusted_projects": True})})


@pytest.fixture(autouse=True)
def ivas_env(monkeypatch):
    monkeypatch.setenv("IVAS_BASE_URL", "https://ivas.invalid")
    monkeypatch.setenv("IVAS_USER_ID", "tester")
    monkeypatch.setenv("IVAS_PASSWORD", "pw-for-tests-only")


def test_the_prefix_is_the_registry_modules() -> None:
    assert service_mod.REMEDIATION_PREFIX == reg.REMEDIATION_PREFIX
    assert reg.remediation_key("r1") == service_mod.REMEDIATION_PREFIX + "r1"


# ---------------------------------------------------------------------------- the manager
def _submit(mgr, tmp_path, **kw) -> str:
    sid = mgr.submit(upload(tmp_path), "app.zip", None, **kw).id
    assert mgr.wait(sid, WAIT)
    return sid


def _ids(listing) -> list[str]:
    return [r["id"] for r in listing["items"]]


def test_list_only(tmp_path, base_cfg, monkeypatch) -> None:
    chained(tmp_path, base_cfg)
    mgr = manager(tmp_path, base_cfg)
    a = _submit(mgr, tmp_path)
    b = _submit(mgr, tmp_path)
    full = mgr.list()
    assert mgr.list(only=None) == full and full["total"] == 3
    loaded: list[str] = []
    chain_looked: list[str] = []
    real_load, real_chain = mgr._load, mgr.chain_paths
    monkeypatch.setattr(mgr, "_load", lambda rid: loaded.append(rid) or real_load(rid))
    monkeypatch.setattr(mgr, "chain_paths", lambda rid: chain_looked.append(rid) or real_chain(rid))

    mine = mgr.list(only=frozenset({reg.remediation_key(a)}))
    assert _ids(mine) == [a] and mine["total"] == 1
    assert b not in loaded and RUN_ID not in chain_looked          # another person's item is not read at all

    loaded.clear()
    mine = mgr.list(only=frozenset({RUN_ID, reg.remediation_key(b)}))
    assert sorted(_ids(mine)) == sorted([b, RUN_ID]) and mine["total"] == 2 and a not in loaded
    # a bare stand-alone id (no prefix) is not its key; a run id without a chained remediation lists nothing
    assert mgr.list(only=frozenset({a, "other-run-20261216-000000-abcdef"}))["total"] == 0
    assert mgr.list(only=frozenset({"../x", reg.remediation_key("../x")}))["total"] == 0

    loaded.clear()
    chain_looked.clear()
    empty = mgr.list(only=frozenset())
    assert empty["items"] == [] and empty["total"] == 0 and loaded == [] and chain_looked == []
    mgr.shutdown()


def test_submit_on_claim_raising_leaves_nothing(tmp_path, base_cfg) -> None:
    mgr = manager(tmp_path, base_cfg)
    seen: list[str] = []

    class Down(Exception):
        pass

    def claim(rid: str) -> None:
        seen.append(rid)
        assert (mgr.root / rid).is_dir()
        raise Down("no")

    src = upload(tmp_path)
    with pytest.raises(Down):
        mgr.submit(src, "app.zip", None, on_claim=claim)
    assert len(seen) == 1 and not (mgr.root / seen[0]).exists()
    assert src.is_file() and mgr.list()["total"] == 0
    assert [p for p in mgr.root.iterdir() if not p.name.startswith(".")] == []
    mgr.shutdown()


def test_submit_on_claim_gets_the_id(tmp_path, base_cfg) -> None:
    mgr = manager(tmp_path, base_cfg)
    seen: list[str] = []
    sid = _submit(mgr, tmp_path, on_claim=seen.append)
    assert seen == [sid]
    mgr.shutdown()


def test_job_mode_refuses_before_on_claim(tmp_path, base_cfg) -> None:
    mgr = job_manager(tmp_path, base_cfg)
    seen: list[str] = []
    with pytest.raises(service_mod.NotAvailable):
        mgr.submit(upload(tmp_path), "app.zip", None, on_claim=seen.append)
    assert seen == []


# ---------------------------------------------------------------------------- the routes
class Person:
    def __init__(self) -> None:
        self.id: str | None = "person-a"


def make_client(mgr, store=None, who: Person | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(create_router(mgr, 10 * 1024 * 1024))
    if store is not None:
        app.state.registrants = store

    async def asgi(scope, receive, send):
        if scope["type"] == "http" and who is not None and who.id is not None:
            scope[reg.PERSON_SCOPE_KEY] = who.id
        await app(scope, receive, send)
    return TestClient(asgi)


def post_zip(client):
    return client.post("/api/remediations?name=app.zip", content=ZIP, headers={"Content-Type": "application/zip"})


def test_without_a_store_the_routes_are_as_before(tmp_path, base_cfg) -> None:
    mgr = manager(tmp_path, base_cfg)
    c = make_client(mgr)
    r = post_zip(c)
    assert r.status_code == 202
    rid = r.json()["id"]
    assert mgr.wait(rid, WAIT)
    d = c.get("/api/remediations").json()
    assert _ids(d) == [rid] and d["total"] == 1 and set(d) == {"items", "page", "size", "total"}
    assert c.delete(f"/api/remediations/{rid}").status_code == 204
    mgr.shutdown()


def test_upload_records_and_the_list_shows_only_the_persons_items(tmp_path, base_cfg) -> None:
    chained(tmp_path, base_cfg)
    mgr = manager(tmp_path, base_cfg)
    store = FakeRegistrants({RUN_ID: "person-b"})
    who = Person()
    c = make_client(mgr, store, who)
    r = post_zip(c)
    assert r.status_code == 202, r.text
    a = r.json()["id"]
    assert mgr.wait(a, WAIT)
    assert store.rows[reg.remediation_key(a)] == "person-a"
    assert ("ping", None) in store.calls and ("record", reg.remediation_key(a)) in store.calls
    who.id = "person-b"
    r = post_zip(c)
    b = r.json()["id"]
    assert mgr.wait(b, WAIT)

    who.id = "person-a"
    d = c.get("/api/remediations").json()
    assert _ids(d) == [a] and d["total"] == 1
    who.id = "person-b"
    d = c.get("/api/remediations").json()
    assert sorted(_ids(d)) == sorted([b, RUN_ID]) and d["total"] == 2
    who.id = "person-c"
    d = c.get("/api/remediations").json()
    assert d["items"] == [] and d["total"] == 0
    mgr.shutdown()


def test_no_person_is_refused(tmp_path, base_cfg) -> None:
    mgr = manager(tmp_path, base_cfg)
    store = FakeRegistrants()
    who = Person()
    who.id = None
    c = make_client(mgr, store, who)
    for r in (c.get("/api/remediations"), post_zip(c)):
        assert r.status_code == 403 and r.json() == NO_PERSON
    assert store.calls == [] and mgr.list()["total"] == 0
    mgr.shutdown()


def test_registry_down_is_503_and_nothing_is_kept(tmp_path, base_cfg) -> None:
    mgr = manager(tmp_path, base_cfg)
    store = FakeRegistrants()
    store.down = True
    c = make_client(mgr, store, Person())
    r = c.get("/api/remediations")
    assert r.status_code == 503 and r.json() == UNAVAILABLE
    r = post_zip(c)
    assert r.status_code == 503 and r.json() == UNAVAILABLE
    assert [m for m, _ in store.calls] == ["keys_of", "ping"]       # refused before the body was read
    assert mgr.list()["total"] == 0
    mgr.shutdown()


def test_record_failing_after_the_claim_removes_the_folder(tmp_path, base_cfg) -> None:
    class DownOnRecord(FakeRegistrants):
        def record(self, key, person):
            self.calls.append(("record", key))
            raise reg.RegistryUnavailable("the registry of registrants cannot be reached")

    mgr = manager(tmp_path, base_cfg)
    store = DownOnRecord()
    c = make_client(mgr, store, Person())
    r = post_zip(c)
    assert r.status_code == 503 and r.json() == UNAVAILABLE
    # a record that failed may still have landed: the row is forgotten too, best effort
    assert [m for m, _ in store.calls] == ["ping", "record", "forget"]
    assert mgr.list()["total"] == 0
    assert [p for p in mgr.root.iterdir() if not p.name.startswith(".")] == []
    assert not list((mgr.root / ".incoming").glob("*"))
    mgr.shutdown()


def test_job_mode_upload_is_refused_before_the_registry(tmp_path, base_cfg) -> None:
    mgr = job_manager(tmp_path, base_cfg)
    store = FakeRegistrants()
    r = post_zip(make_client(mgr, store, Person()))
    assert r.status_code == 409 and r.json()["code"] == "not_available"
    assert store.calls == []


def test_delete_forgets_the_key_and_a_failing_forget_does_not_fail_it(tmp_path, base_cfg) -> None:
    mgr = manager(tmp_path, base_cfg)
    store = FakeRegistrants()
    c = make_client(mgr, store, Person())
    ids = []
    for _ in range(2):
        rid = post_zip(c).json()["id"]
        assert mgr.wait(rid, WAIT)
        ids.append(rid)
    assert c.delete(f"/api/remediations/{ids[0]}").status_code == 204
    assert ("forget", reg.remediation_key(ids[0])) in store.calls and reg.remediation_key(ids[0]) not in store.rows
    store.down = True
    assert c.delete(f"/api/remediations/{ids[1]}").status_code == 204
    assert not (mgr.root / ids[1]).exists()
    mgr.shutdown()


def test_a_failed_delete_forgets_nothing(tmp_path, base_cfg) -> None:
    chained(tmp_path, base_cfg)
    mgr = manager(tmp_path, base_cfg)
    store = FakeRegistrants({RUN_ID: "person-a"})
    c = make_client(mgr, store, Person())
    r = c.delete(f"/api/remediations/{RUN_ID}")
    assert r.status_code == 409
    assert store.rows == {RUN_ID: "person-a"} and not any(m == "forget" for m, _ in store.calls)
    mgr.shutdown()


def test_route_refusals_are_the_guards_byte_for_byte(tmp_path, base_cfg) -> None:
    from sbmig.web import registrant_guard as guard

    def wire(resp) -> tuple[int, list[tuple[str, str]], bytes]:
        # the guard's answer as it goes over the wire, through the same test client
        async def asgi(scope, receive, send):
            await resp(scope, receive, send)
        r = TestClient(asgi).get("/")
        return r.status_code, sorted(r.headers.items()), r.content

    mgr = manager(tmp_path, base_cfg)
    down = FakeRegistrants()
    down.down = True
    nobody = Person()
    nobody.id = None
    cases = [(make_client(mgr, down, Person()), guard.registry_unavailable()),
             (make_client(mgr, FakeRegistrants(), nobody), guard.no_person())]
    for client, expected in cases:
        want = wire(expected)
        assert ("cache-control", "no-store") in want[1]
        for r in (client.get("/api/remediations"), post_zip(client)):
            assert (r.status_code, sorted(r.headers.items()), r.content) == want
    mgr.shutdown()


# ---------------------------------------------------------------------------- reviewer findings
def _garbage(client):
    return client.post("/api/remediations?name=app.zip", content=b"PK garbage", headers={"Content-Type": "application/zip"})


def test_a_refused_zip_after_the_claim_leaves_no_row_and_no_folder(tmp_path, base_cfg) -> None:
    mgr = manager(tmp_path, base_cfg)
    store = FakeRegistrants()
    c = make_client(mgr, store, Person())
    r = _garbage(c)
    assert r.status_code == 400 and r.json()["code"] == "not_zip"
    recorded = [k for m, k in store.calls if m == "record"]
    assert len(recorded) == 1 and ("forget", recorded[0]) in store.calls
    assert store.rows == {}
    assert [p for p in mgr.root.iterdir() if not p.name.startswith(".")] == []
    mgr.shutdown()


def test_a_failing_forget_does_not_change_the_answer(tmp_path, base_cfg) -> None:
    class DownOnForget(FakeRegistrants):
        def forget(self, key):
            self.calls.append(("forget", key))
            raise reg.RegistryUnavailable("the registry of registrants cannot be reached")

    mgr = manager(tmp_path, base_cfg)
    store = DownOnForget()
    ok = make_client(manager(tmp_path / "plain", base_cfg))
    want = _garbage(ok)
    c = make_client(mgr, store, Person())
    r = _garbage(c)
    assert (r.status_code, r.json()) == (want.status_code, want.json())
    assert any(m == "forget" for m, _ in store.calls)
    mgr.shutdown()


def test_a_row_whose_folder_still_exists_is_kept(tmp_path, base_cfg, monkeypatch) -> None:
    mgr = manager(tmp_path, base_cfg)
    store = FakeRegistrants()
    monkeypatch.setattr(mgr, "work_dir_exists", lambda rid: True)
    r = _garbage(make_client(mgr, store, Person()))
    assert r.status_code == 400
    assert len(store.rows) == 1 and not any(m == "forget" for m, _ in store.calls)
    mgr.shutdown()


def test_an_accepted_upload_keeps_its_row(tmp_path, base_cfg) -> None:
    mgr = manager(tmp_path, base_cfg)
    store = FakeRegistrants()
    r = post_zip(make_client(mgr, store, Person()))
    assert r.status_code == 202
    rid = r.json()["id"]
    assert mgr.wait(rid, WAIT)
    assert store.rows == {reg.remediation_key(rid): "person-a"}
    assert not any(m == "forget" for m, _ in store.calls)
    mgr.shutdown()


def test_chained_keys_are_checked_before_any_path_is_built(tmp_path, base_cfg, monkeypatch) -> None:
    import pathlib
    chained(tmp_path, base_cfg)
    outside = tmp_path / "x" / service_mod.CHAIN_DIR
    outside.mkdir(parents=True)
    (outside / "state.json").write_text((tmp_path / "out" / RUN_ID / service_mod.CHAIN_DIR / "state.json")
                                        .read_text(encoding="utf-8"), encoding="utf-8")
    mgr = manager(tmp_path, base_cfg)
    clean = mgr.list(only=frozenset({RUN_ID}))
    base = (tmp_path / "out").resolve()
    touched: list[pathlib.Path] = []
    real = pathlib.Path.is_file

    def spy(self):
        touched.append(self)
        return real(self)
    monkeypatch.setattr(pathlib.Path, "is_file", spy)
    bad = {"../x", "a/b", "_uploads", "..", "/etc", "x/../../x", "a\\..\\x"}
    got = mgr.list(only=frozenset({RUN_ID, *bad}))
    monkeypatch.setattr(pathlib.Path, "is_file", real)
    assert got == clean
    for p in touched:
        assert p.resolve().is_relative_to(base), p
    mgr.shutdown()
