"""v2.1z-ei: `GET /admin/api/usage` with the registry of registrants.

Off: the answer is as before (no `registrants` key, no `registrant` on a row). On: every run row gains `registrant`
(the person or null) and the answer `"registrants": "on"`; the store is asked once per request (`everyone()`), never once
per run. Down: rows carry null, the answer says `"unavailable"`, the usage itself is still answered. No person in a log.
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi.testclient import TestClient

from sbmig.web.admin import add_registrants

from .registrants_fake import FakeRegistrants
from .test_admin import SHOP1, SHOP2, _app, _login, _shop_runs
from .test_admin import _env  # noqa: F401 - autouse: the test password, no token
from .test_admin import repo as repo  # noqa: F401 - the fixture


def _rows(data: dict) -> list[dict]:
    return [r for p in data["projects"] for r in p["run_list"]]


def _client(tmp_path: Path, repo: Path, store=None) -> TestClient:
    app, _ = _app(tmp_path, repo)
    if store is not None:
        app.state.registrants = store
    _shop_runs(tmp_path / "out")
    c = TestClient(app)
    assert _login(c).status_code == 200
    return c


def test_off_the_usage_is_as_before(tmp_path: Path, repo: Path) -> None:
    c = _client(tmp_path, repo)
    data = c.get("/admin/api/usage").json()
    assert "registrants" not in data
    assert _rows(data) and all("registrant" not in r for r in _rows(data))


def test_on_every_row_names_its_registrant_with_one_question(tmp_path: Path, repo: Path, caplog) -> None:
    store = FakeRegistrants({SHOP1: "person-a", "rem:r20261216-000000-abcdef": "person-b"})
    c = _client(tmp_path, repo, store)
    caplog.set_level(logging.DEBUG)
    data = c.get("/admin/api/usage").json()
    assert data["registrants"] == "on"
    by_id = {r["run_id"]: r for r in _rows(data)}
    assert by_id[SHOP1]["registrant"] == "person-a"
    assert by_id[SHOP2]["registrant"] is None
    assert all("registrant" in r for r in _rows(data))
    assert store.calls == [("everyone", None)]                    # once per request, never once per run
    assert "person-a" not in caplog.text


def test_down_the_usage_is_still_answered(tmp_path: Path, repo: Path, caplog) -> None:
    store = FakeRegistrants({SHOP1: "person-a"})
    off = _client(tmp_path / "off", repo).get("/admin/api/usage").json()
    store.down = True
    c = _client(tmp_path, repo, store)
    caplog.set_level(logging.DEBUG)
    r = c.get("/admin/api/usage")
    assert r.status_code == 200
    data = r.json()
    assert data["registrants"] == "unavailable"
    assert all(row["registrant"] is None for row in _rows(data))
    assert data["totals"] == off["totals"]
    assert "person-a" not in caplog.text


def test_add_registrants_catches_any_store_failure() -> None:
    class Broken:
        def everyone(self):
            raise OSError("socket closed")

    data = {"projects": [{"run_list": [{"run_id": "x"}]}]}
    assert add_registrants(data, Broken()) == {"projects": [{"run_list": [{"run_id": "x", "registrant": None}]}],
                                               "registrants": "unavailable"}
    assert add_registrants({"projects": []}, FakeRegistrants()) == {"projects": [], "registrants": "on"}
