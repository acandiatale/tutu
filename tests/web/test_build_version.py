"""v2.1z-ez: which build is running. `contract.image_version()` / `build_info()`, the `build` key of
`GET /api/configs`, the line at the bottom of the page, the build pod's journal and log, both Dockerfiles."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sbmig.core.config import load_config
from sbmig.web import contract, worker
from sbmig.web.app import create_app

ROOT = Path(__file__).resolve().parents[2]
PAGE = (ROOT / "sbmig" / "web" / "static" / "index.html").read_text(encoding="utf-8")
SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
NODE = shutil.which("node")
ENV = contract.IMAGE_VERSION_ENV
SHA = "a256076" + "0123456789abcdef" * 2 + "0"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.setattr(contract, "_image_version_cache", [])


@pytest.fixture
def checkout(tmp_path, monkeypatch) -> Path:
    """A repo root of the test's own: `image_version` finds the root from the module's file."""
    root = tmp_path / "checkout"
    (root / "sbmig" / "web").mkdir(parents=True)
    monkeypatch.setattr(contract, "__file__", str(root / "sbmig" / "web" / "contract.py"))
    return root


def _git(root: Path, head: str, **files: str) -> None:
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text(head, encoding="utf-8")
    for name, text in files.items():
        p = root / ".git" / name.replace("__", "/").replace("packed_refs", "packed-refs")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- image_version: the environment

@pytest.mark.parametrize("raw, want", [
    ("a256076", "a256076"),
    ("  2026-12-23 15:52+09:00 (ABC-1/x_y@z #2)  ", "2026-12-23 15:52+09:00 (ABC-1/x_y@z #2)"),
    ("<b>v1</b>\n\"x\"", "?b?v1?/b???x?"),
    ("가1", "?1"),
    ("x" * 65, "x" * 64),
])
def test_the_environment_value(monkeypatch, checkout, raw, want):
    _git(checkout, SHA)                                    # the variable wins over the checkout
    monkeypatch.setenv(ENV, raw)
    assert contract.image_version() == want


@pytest.mark.parametrize("raw", ["", "   "])
def test_an_empty_value_falls_back_to_the_checkout(monkeypatch, checkout, raw):
    _git(checkout, SHA)
    monkeypatch.setenv(ENV, raw)
    assert contract.image_version() == SHA[:7]


# ---------------------------------------------------------------- image_version: the checkout

def test_loose_ref(checkout):
    _git(checkout, "ref: refs/heads/flow\n", refs__heads__flow=SHA + "\n")
    assert contract.image_version() == "a256076"


def test_packed_ref(checkout):
    packed = f"# pack-refs with: peeled\n{'b' * 40} refs/heads/flow-2\n{SHA} refs/heads/flow\n^{'c' * 40}\n"
    _git(checkout, "ref: refs/heads/flow\n", packed_refs=packed)
    assert contract.image_version() == "a256076"


def test_a_packed_line_cut_at_the_read_limit_is_not_used(checkout):
    line = f"{SHA} refs/heads/flow"
    pad = "#" * (contract.GIT_FILE_MAX_BYTES - len(line) - 1) + "\n"
    _git(checkout, "ref: refs/heads/flow\n", packed_refs=pad + line + "-other\n")
    assert contract.image_version() == ""


def test_detached_head(checkout):
    _git(checkout, SHA + "\n")
    assert contract.image_version() == "a256076"


@pytest.mark.parametrize("head", ["not a commit", "z" * 40, "a" * 39, "", "ref: refs/heads/gone", "ref: a\0b"])
def test_a_head_without_a_commit(checkout, head):
    _git(checkout, head)
    assert contract.image_version() == ""


def test_no_git_and_git_as_a_file(checkout):
    assert contract.image_version() == ""
    contract._image_version_cache.clear()
    (checkout / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
    assert contract.image_version() == ""


def test_computed_once(monkeypatch, checkout):
    assert contract.image_version() == ""                  # an empty answer is kept too
    monkeypatch.setenv(ENV, "later")
    assert contract.image_version() == ""


# ---------------------------------------------------------------- build_info and GET /api/configs

def test_configs_carries_the_build(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV, "test-123")
    (tmp_path / "repo" / "config").mkdir(parents=True)
    d = TestClient(create_app(tmp_path / "out", tmp_path / "repo")).get("/api/configs").json()
    assert list(d) == ["configs", "default", "repo_root", "out_dir", "max_upload_mb", "max_parallel", "framework", "build",
                       "brand"]
    assert d["build"] == contract.build_info() == {
        "image_version": "test-123", "code": contract.sbmig_version(), "started": contract.PROCESS_STARTED}
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", d["build"]["started"])
    assert datetime.fromisoformat(d["build"]["started"]).tzinfo is not None


def test_a_part_that_fails_is_empty(monkeypatch):
    def boom() -> str:
        raise RuntimeError("no")
    monkeypatch.setattr(contract, "image_version", boom)
    monkeypatch.setattr(contract, "sbmig_version", boom)
    assert contract.build_info() == {"image_version": "", "code": "", "started": contract.PROCESS_STARTED}


# ---------------------------------------------------------------- the page

def _build_js() -> str:
    start = SCRIPT.index("  function buildText(b) {")
    return SCRIPT[start:SCRIPT.index("  async function loadConfigs() {", start)]


def test_the_line_is_filled_with_text_content_only():
    assert PAGE.count('id="buildline"') == 1
    assert re.search(r'<p class="muted small" id="buildline"[^>]* hidden></p>\s*</main>', PAGE)
    js = _build_js()
    assert "el.textContent = buildText(b)" in js and "innerHTML" not in js and "insertAdjacentHTML" not in js
    assert "new Date" not in js
    assert "showBuild(d.build);" in SCRIPT


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_what_the_line_says():
    at = "2026-12-23T15:52:07+09:00"
    cases = [
        ({"image_version": "a256076", "code": "0.1.0+1a2b", "started": at},
         "버전 a256076 · 코드 0.1.0+1a2b · 서버 시작 2026-12-23 15:52"),
        ({"image_version": "", "code": "0.1.0+1a2b", "started": at}, "코드 0.1.0+1a2b · 서버 시작 2026-12-23 15:52"),
        ({"code": "0.1.0+1a2b", "started": "soon"}, "코드 0.1.0+1a2b"),
        ({"image_version": "", "code": "", "started": ""}, ""),
        ({"image_version": 7}, ""),
        (None, ""),
    ]
    js = ("const el = { textContent: '', hidden: true }; const $ = () => el;\n" + _build_js()
          + f"\nconsole.log(JSON.stringify({json.dumps([c for c, _ in cases])}"
            ".map((b) => { showBuild(b); return [el.textContent, el.hidden]; })));")
    p = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == [[want, not want] for _, want in cases]


# ---------------------------------------------------------------- the build pod

@pytest.mark.parametrize("value, logged", [("test-123", "test-123"), ("", "-")])
def test_worker_journal_and_log(monkeypatch, tmp_path, checkout, capsys, value, logged):
    monkeypatch.setenv(ENV, value)
    repo, run_id = tmp_path / "repo", "20261223-120000-abcd"
    (repo / "config").mkdir(parents=True)
    run_dir = tmp_path / "out" / run_id
    run_dir.mkdir(parents=True)
    zip_path = run_dir / "source.zip"
    zip_path.write_bytes(b"PK\x03\x04 fake zip")
    contract.RequestRecord(
        run_id=run_id, accepted_at=contract.utc_now(), upload="app.zip", configs=[],
        zip_sha256=contract.sha256_file(zip_path), config_digests=contract.config_digests(repo, []),
        sbmig_version=contract.sbmig_version(), mode="k8s-job", attempt=1).write(run_dir)
    environ = {"SBMIG_SOURCE_ZIP": str(zip_path), "SBMIG_OUT": str(tmp_path / "out"), "SBMIG_RUN_ID": run_id,
               "SBMIG_APP_DIR": str(repo), "SBMIG_PYTHON": "py", "SBMIG_KB_DIR": str(tmp_path / "kb")}
    assert worker.main([], environ=environ, run_child=lambda cmd, cwd, env: 0,
                       install_signals=lambda handler: lambda: None) == 0
    events = [json.loads(ln) for ln in (run_dir / "journal.jsonl").read_text(encoding="utf-8").splitlines()]
    started = next(e for e in events if e["event"] == "worker_started")
    assert started["image_version"] == value and started["sbmig_version"] == contract.sbmig_version()
    first = capsys.readouterr().out.splitlines()[0]
    assert first.endswith(f"sbmig {contract.sbmig_version()} image_version={logged}")


# ---------------------------------------------------------------- the images, the configuration

@pytest.mark.parametrize("name", ["Dockerfile.web", "Dockerfile.build"])
def test_dockerfiles_declare_the_argument_last(name):
    text = (ROOT / "deploy" / "docker" / name).read_text(encoding="utf-8")
    block = f"\nARG {ENV}=\nENV {ENV}=${{{ENV}}}\n"
    assert text.count(block) == 1
    assert not re.search(r"^(ARG|COPY|RUN) ", text.split(block)[1], re.M)      # only the last layers are rebuilt


def test_the_variable_is_not_configuration(monkeypatch):
    yml = ROOT / "config" / "artifacts.local-e2e.yml"
    before, plain = contract.env_pin_names(ROOT, [], {}), load_config(yml)
    monkeypatch.setenv(ENV, "test-123")
    assert contract.env_pin_names(ROOT, [], {ENV: "test-123"}) == before and ENV not in before
    with_value = load_config(yml)
    assert with_value.model_dump() == plain.model_dump()
    assert with_value._config_warnings == plain._config_warnings
