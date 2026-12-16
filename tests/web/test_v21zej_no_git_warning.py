"""v2.1z-ej: a server that runs uploads itself warns once at start when no git is on PATH.

The web image holds no git, JDK or Maven; only a server in Job dispatch mode (k8s-job) runs no pipeline itself. The
server still starts (it may be used only to look at finished runs); nothing else changes.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sbmig.web.app as app_mod
from sbmig.core.config import PACKAGE_ROOT
from sbmig.web import create_app

from .test_job_mode import TEMPLATE, FakeJobClient, FakePod

LINE = ("web: this server runs uploads itself ({mode} mode) but no git is on PATH: no upload can run here; the web "
        "image is made for Job dispatch mode (SBMIG_WEB_MODE=k8s-job)")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    shutil.copy(PACKAGE_ROOT / "config" / "artifacts.local-e2e.yml", repo / "config" / "artifacts.local-e2e.yml")
    return repo


@pytest.fixture
def which(monkeypatch):
    """Patch `shutil.which` where app.py looks it up; `found` decides whether git is there; `asked` lists lookups."""
    state = {"found": False, "asked": []}
    real = shutil.which

    def fake(name, *a, **kw):
        if name == "git":
            state["asked"].append(name)
            return "/usr/bin/git" if state["found"] else None
        return real(name, *a, **kw)

    monkeypatch.setattr(app_mod.shutil, "which", fake)
    return state


def _lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "no git is on PATH" in r.getMessage()]


@pytest.mark.parametrize("mode", ["in-process", "local-job"])
def test_one_warning_per_non_job_mode_without_git_and_the_server_still_answers(tmp_path, repo, which, caplog, mode):
    with caplog.at_level(logging.DEBUG, logger="sbmig.web"):
        app = create_app(tmp_path / "out", repo, mode=mode)
        with TestClient(app) as c:
            assert c.get("/").status_code == 200
            assert c.get("/api/runs").status_code == 200
    assert _lines(caplog) == [LINE.format(mode=mode)]
    rec = next(r for r in caplog.records if "no git is on PATH" in r.getMessage())
    assert rec.levelno == logging.WARNING and rec.name == "sbmig.web"
    assert which["asked"] == ["git"]


@pytest.mark.parametrize("mode", ["in-process", "local-job"])
def test_no_line_with_git_present(tmp_path, repo, which, caplog, mode):
    which["found"] = True
    with caplog.at_level(logging.DEBUG, logger="sbmig.web"):
        create_app(tmp_path / "out", repo, mode=mode)
    assert _lines(caplog) == [] and which["asked"] == ["git"]


def test_no_line_and_no_lookup_in_job_dispatch_mode(tmp_path, repo, which, caplog, monkeypatch):
    monkeypatch.setenv("SBMIG_JOB_TEMPLATE", str(TEMPLATE))
    with caplog.at_level(logging.DEBUG, logger="sbmig.web"):
        app = create_app(tmp_path / "out", repo, mode="k8s-job",
                         job_client=FakeJobClient(pod=FakePod(), out_dir=tmp_path / "out"))
        assert app.state.manager.effective_mode == "k8s-job"
    assert _lines(caplog) == [] and which["asked"] == []


def test_k8s_job_outside_a_cluster_runs_locally_and_is_warned_as_local_job(tmp_path, repo, which, caplog, monkeypatch):
    """SBMIG_WEB_MODE=k8s-job off a cluster falls back to local-job, which runs the pipeline here: the effective mode
    decides."""
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    monkeypatch.setattr("sbmig.web.runs.in_cluster_available", lambda: False)
    monkeypatch.setattr("sbmig.web.runs.kubeconfig_path", lambda: None)
    with caplog.at_level(logging.DEBUG, logger="sbmig.web"):
        app = create_app(tmp_path / "out", repo, mode="k8s-job")
    assert app.state.manager.effective_mode == "local-job"
    assert _lines(caplog) == [LINE.format(mode="local-job")]
