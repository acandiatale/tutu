"""`sbmig serve` refuses to start on a wrong registry setting, with the sentence and exit code 2 (v2.1z-ei)."""
from __future__ import annotations

import pytest
from typer.testing import CliRunner

import sbmig.core.config as core_config
import sbmig.web.app as app_mod
from sbmig.web import registrants, sso
from sbmig.web.app import OPEN_ENV, TOKEN_ENV

SECRET = "made-up-throwaway-value"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (*sso.ALL_ENVS, *registrants.ALL_ENVS, TOKEN_ENV, OPEN_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(app_mod, "load_dotenv_files", lambda *a, **k: None)
    monkeypatch.setattr(core_config, "load_dotenv_files", lambda *a, **k: None)


def _serve(monkeypatch, tmp_path):
    import uvicorn

    from sbmig.cli import app

    started = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: started.append(kw))
    r = CliRunner().invoke(app, ["serve", "--out", str(tmp_path / "web")])
    return r, r.output + (r.stderr if r.stderr_bytes is not None else ""), started


def test_the_registry_without_sign_on_refuses_the_start(monkeypatch, tmp_path):
    monkeypatch.setenv(registrants.HOST_ENV, "db.example.invalid")
    monkeypatch.setenv(registrants.PASSWORD_ENV, SECRET)
    r, out, started = _serve(monkeypatch, tmp_path)
    assert r.exit_code == 2 and started == [], out
    assert registrants.CONFIG_ERROR in out and "SSO" in out
    assert SECRET not in out and "Traceback" not in out
    assert "sbmig web UI:" not in out          # refused before the start banner, like a wrong SSO setting


def test_a_wrong_registry_value_refuses_the_start_and_names_the_variable_only(monkeypatch, tmp_path):
    monkeypatch.setenv(registrants.HOST_ENV, "db.example.invalid")
    monkeypatch.setenv(registrants.PASSWORD_ENV, SECRET)
    monkeypatch.setenv(registrants.PORT_ENV, "70000")
    r, out, started = _serve(monkeypatch, tmp_path)
    assert r.exit_code == 2 and started == [], out
    assert registrants.CONFIG_ERROR in out and registrants.PORT_ENV in out
    assert SECRET not in out and "70000" not in out and "Traceback" not in out
    assert "sbmig web UI:" not in out


def test_without_the_registry_the_server_starts_as_before(monkeypatch, tmp_path):
    r, out, started = _serve(monkeypatch, tmp_path)
    assert r.exit_code == 0 and len(started) == 1, out
    assert registrants.CONFIG_ERROR not in out
