"""The orchestrator's `jar_file` closure (contract v2.1z-dy part 2): a framework jar no file holds is fetched
through the run's repository lookup into `<run dir>/convert/fwjars/`, never anywhere else, with caps, one log line
per jar and no credential."""
from __future__ import annotations

import io
import logging
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.build.repo_versions import RepositoryLookup as RealRepositoryLookup  # before conftest's stand-in
from sbmig.loop import fwfetch
from sbmig.loop.fwfetch import FETCH_DIR, JarFetcher
from sbmig.loop.orchestrator import Orchestrator

from .test_port_step import pcfg  # noqa: F401 - fixture

G, A, V = "com.example.fw", "example-fw-core", "1.0.0"


def _jar(n: int = 1) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(n):
            zf.writestr(f"com/example/fw/x/X{i}.class", b"\xca\xfe\xba\xbe")
    return buf.getvalue()


class FakeLookup:
    def __init__(self, answer=None, last_error: str = ""):
        self.asked: list[tuple] = []
        self.answer = _jar() if answer is None else answer
        self._last_error = last_error

    def jar_bytes(self, g, a, v, classifier=None, *, max_bytes=20 * 1024 * 1024):
        self.asked.append((g, a, v, classifier))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer(g, a, v, classifier) if callable(self.answer) else self.answer


def _fetcher(tmp_path: Path, lookup) -> tuple[JarFetcher, Path]:
    convert = tmp_path / "run" / "convert"
    return JarFetcher(convert, lambda: lookup), convert / FETCH_DIR


def _files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def _lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "sbmig.loop.fwfetch"]


@pytest.mark.parametrize("classifier, name", [("RELEASE", f"{A}-{V}-RELEASE.jar"), ("", f"{A}-{V}.jar")])
def test_the_jar_is_written_under_the_run_folder_with_its_name(tmp_path, caplog, classifier, name):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    lookup = FakeLookup()
    fetch, root = _fetcher(tmp_path, lookup)
    got = fetch(G, A, V, classifier)
    assert got == root / G / name and got.read_bytes() == _jar()
    assert lookup.asked == [(G, A, V, classifier or None)]
    assert _files(tmp_path) == [f"run/convert/{FETCH_DIR}/{G}/{name}"]        # no temporary file left
    assert _lines(caplog) == [f"framework conversion: {name} fetched from the repository for the port "
                              f"({len(_jar())} bytes)"]


def test_a_second_call_reuses_the_file_and_does_not_ask_again(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    lookup = FakeLookup()
    fetch, _ = _fetcher(tmp_path, lookup)
    first = fetch(G, A, V, "RELEASE")
    assert fetch(G, A, V, "RELEASE") == first and len(lookup.asked) == 1
    # a new fetcher of the same run folder (the carry is computed again) finds the file too
    again, _ = _fetcher(tmp_path, lookup)
    assert again(G, A, V, "RELEASE") == first and len(lookup.asked) == 1
    assert len(_lines(caplog)) == 1


@pytest.mark.parametrize("answer, why", [
    (b"<html><body>Sign in</body></html>", "not a jar"),
    (b"", "not in the repositories"),
    (None, "not in the repositories"),
    ("a string", "not in the repositories"),
])
def test_an_answer_that_is_not_a_jar_writes_nothing(tmp_path, caplog, answer, why):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    lookup = FakeLookup(answer=(lambda *_: answer))
    fetch, _ = _fetcher(tmp_path, lookup)
    assert fetch(G, A, V, "RELEASE") is None and fetch(G, A, V, "RELEASE") is None
    assert len(lookup.asked) == 1                       # a miss is not asked again in the same run
    assert _files(tmp_path) == []
    assert _lines(caplog) == [f"framework conversion: {A}-{V}-RELEASE.jar not fetched for the port ({why})"]


def test_the_lookups_last_error_is_shown_without_user_info(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    err = "unreachable (http://fetch-user:not-a-secret@nexus.example.invalid/repo/ refused)\nnext"
    fetch, _ = _fetcher(tmp_path, FakeLookup(answer=lambda *_: None, last_error=err))
    assert fetch(G, A, V, "RELEASE") is None
    line = _lines(caplog)[0]
    assert line == (f"framework conversion: {A}-{V}-RELEASE.jar not fetched for the port (not in the repositories "
                    "(unreachable (http://nexus.example.invalid/repo/ refused) next))")
    assert "not-a-secret" not in caplog.text and "fetch-user" not in caplog.text


def test_a_lookup_that_raises_writes_nothing_and_never_raises(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    lookup = FakeLookup(answer=RuntimeError("http://fetch-user:not-a-secret@nexus.example.invalid/"))
    fetch, _ = _fetcher(tmp_path, lookup)
    assert fetch(G, A, V, "RELEASE") is None
    assert _files(tmp_path) == [] and "not-a-secret" not in caplog.text
    assert _lines(caplog) == [f"framework conversion: {A}-{V}-RELEASE.jar not fetched for the port "
                              "(not in the repositories (lookup failed: RuntimeError))"]


@pytest.mark.parametrize("lookup", [None, False, object()])
def test_no_lookup_is_said(tmp_path, caplog, lookup):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    fetch, _ = _fetcher(tmp_path, lookup)
    assert fetch(G, A, V, "") is None
    assert _lines(caplog) == [f"framework conversion: {A}-{V}.jar not fetched for the port (no repository lookup)"]


@pytest.mark.parametrize("g, a, v, classifier", [
    ("..", A, V, "RELEASE"),
    (".com.example", A, V, ""),
    ("com..example", A, V, ""),
    ("com/example", A, V, ""),
    ("com\\example", A, V, ""),
    (G, "..", V, ""),
    (G, "sub/core", V, ""),
    (G, A, "../1", ""),
    (G, A, "1\\0", ""),
    ("C:", A, V, ""),
    (G, "C:core", V, ""),
    (G, A, "1.0\x00", ""),
    (G, A + "\n", V, ""),
    (G, A, V, "../RELEASE"),
    (G, A, V, "a/b"),
    (G, A, V, "a..b"),
    (G, A, V, "-lead"),
    (G, A, V, "x" * 65),
    (G, A, V, "C:x"),
    (G, A, "", "RELEASE"),
    (G, A, V, None),
    ("x" * 201, A, V, ""),
    ("CON", A, V, ""),
    ("con.example", "x", "1", ""),
    ("NUL", "x", "1", ""),
    ("aux", "x", "1", ""),
    ("Lpt9.example", "x", "1", ""),
    ("com.x ", A, V, ""),
    (G, A, "1.0 ", ""),
    (G, A, "1\u202e", ""),
    (G, A, "1\u2028", ""),
    ("com\u2215x", A, V, ""),
    (G, "a.", V, ""),
    (G, A, "1.", ""),
    (G, "caf\u00e9", V, ""),
])
def test_hostile_values_build_no_path_and_never_reach_the_lookup(tmp_path, caplog, g, a, v, classifier):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    lookup = FakeLookup()
    fetch, _ = _fetcher(tmp_path, lookup)
    assert fetch(g, a, v, classifier) is None
    assert lookup.asked == [] and _files(tmp_path) == [] and not (tmp_path / "run").exists()
    # the dependency is named only when the group and artifact ids are safe to write into the log
    named = fwfetch._group_ok(g) and fwfetch._part_ok(a)
    assert _lines(caplog) == [f"framework conversion: {g}:{a} not fetched for the port (coordinates refused)"
                              if named else
                              "framework conversion: a framework jar not fetched for the port (coordinates refused)"]


@pytest.mark.parametrize("g, a, v, classifier, named", [
    ("con.example", "x", "1", "", True),
    (G, A, "../1", "", True),
    (G, A, V, "a/b", True),
    (G, A + "\n", V, "", False),
    ("com/example", A, V, "", False),
    (G, "caf\u00e9", V, "", False),
])
def test_the_refused_line_names_a_safe_dependency(tmp_path, caplog, g, a, v, classifier, named):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    fetch, _ = _fetcher(tmp_path, FakeLookup())
    assert fetch(g, a, v, classifier) is None
    want = (f"framework conversion: {g}:{a} not fetched for the port (coordinates refused)" if named else
            "framework conversion: a framework jar not fetched for the port (coordinates refused)")
    assert _lines(caplog) == [want]


def test_a_linked_group_folder_is_not_written_through(tmp_path):
    lookup = FakeLookup()
    fetch, root = _fetcher(tmp_path, lookup)
    outside = tmp_path / "outside"
    outside.mkdir()
    root.mkdir(parents=True)
    (root / G).symlink_to(outside, target_is_directory=True)
    assert fetch(G, A, V, "RELEASE") is None
    assert list(outside.iterdir()) == [] and lookup.asked == []


def test_a_planted_link_at_the_target_is_not_returned(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    lookup = FakeLookup()
    fetch, root = _fetcher(tmp_path, lookup)
    (root / G).mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere.jar"
    elsewhere.write_bytes(_jar())
    (root / G / f"{A}-{V}-RELEASE.jar").symlink_to(elsewhere)
    # the target's real path leaves the folder: neither returned nor written through
    assert fetch(G, A, V, "RELEASE") is None
    assert lookup.asked == [] and elsewhere.read_bytes() == _jar()
    assert _lines(caplog) == [f"framework conversion: {A}-{V}-RELEASE.jar not fetched for the port "
                              "(write failed: outside the folder)"]
    # a link that stays inside the folder is not a regular file under that name either
    (root / G / f"{A}-{V}-RELEASE.jar").unlink()
    (root / G / "inside.jar").write_bytes(_jar())
    (root / G / f"{A}-{V}-RELEASE.jar").symlink_to(root / G / "inside.jar")
    fresh = JarFetcher(root.parent, lambda: lookup)
    assert fresh(G, A, V, "RELEASE") is None and lookup.asked == []


def test_the_file_cap(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    monkeypatch.setattr(fwfetch, "FW_FETCH_MAX_FILES", 2)
    lookup = FakeLookup()
    fetch, _ = _fetcher(tmp_path, lookup)
    assert [fetch(G, A, V, c) is not None for c in ("a", "b", "c", "d")] == [True, True, False, False]
    assert len(lookup.asked) == 2 and len(_files(tmp_path)) == 2
    assert _lines(caplog)[2:] == [f"framework conversion: {A}-{V}-{c}.jar not fetched for the port (too many files)"
                                  for c in ("c", "d")]
    assert fetch(G, A, V, "a") is not None                 # a file already written is still returned


def test_the_total_cap(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    size = len(_jar())
    monkeypatch.setattr(fwfetch, "FW_FETCH_MAX_TOTAL_BYTES", size * 2 + 1)
    fetch, _ = _fetcher(tmp_path, FakeLookup())
    assert [fetch(G, A, V, c) is not None for c in ("a", "b", "c", "d")] == [True, True, False, False]
    assert _lines(caplog)[2:] == [f"framework conversion: {A}-{V}-{c}.jar not fetched for the port "
                                  "(too large in total)" for c in ("c", "d")]


def test_the_caps_are_the_contracts():
    assert fwfetch.FW_FETCH_MAX_FILES == 60 and fwfetch.FW_FETCH_MAX_TOTAL_BYTES == 256 * 1024 * 1024


def test_a_failed_write_leaves_no_file_under_the_final_name(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    fetch, root = _fetcher(tmp_path, FakeLookup())

    def broken(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(fwfetch.os, "replace", broken)
    assert fetch(G, A, V, "RELEASE") is None
    assert _files(tmp_path) == []
    assert _lines(caplog) == [f"framework conversion: {A}-{V}-RELEASE.jar not fetched for the port "
                              "(write failed: OSError)"]


# ---- the orchestrator's options -------------------------------------------------------------


def _stub(tmp_path: Path, made: list):
    def version_lookup():
        made.append(1)
        return FakeLookup()
    return SimpleNamespace(cfg=SimpleNamespace(framework=None, build=SimpleNamespace(local_repo=str(tmp_path / "m2"),
                                                                                     settings_file="")),
                           ws=SimpleNamespace(run_dir=tmp_path / "run"),
                           _convert_version_lookup=version_lookup, _convert_bundled_jars=lambda: None)


def _ccfg(port: bool, carry_own: bool = True):
    return SimpleNamespace(carry_own=carry_own, port=port, framework_packages=[])


def test_port_off_gives_no_jar_file(tmp_path):
    made: list = []
    opts = Orchestrator._carry_options(_stub(tmp_path, made), _ccfg(port=False), None)
    assert opts.get("jar_file") is None and opts["carry_own"] is True
    assert Orchestrator._carry_options(_stub(tmp_path, made), _ccfg(port=True, carry_own=False), None) == \
        {"carry_own": False}


def test_port_on_gives_a_fetcher_over_the_same_lazy_lookup(tmp_path):
    made: list = []
    opts = Orchestrator._carry_options(_stub(tmp_path, made), _ccfg(port=True), None)
    fetch = opts["jar_file"]
    assert isinstance(fetch, JarFetcher) and made == []           # lazily made
    assert fetch.local_repo == tmp_path / "m2"                     # the local repository the carry looks in
    assert opts["jar_bytes"](G, A, V) == _jar() and made == [1]
    got = fetch(G, A, V, "RELEASE")
    assert made == [1]                                             # the same lookup, made once
    assert got == tmp_path / "run" / "convert" / FETCH_DIR / G / f"{A}-{V}-RELEASE.jar" and got.is_file()


def test_the_options_take_the_field():
    from sbmig.fwconvert.model import ConvertOptions
    assert ConvertOptions(source_name="shop").jar_file is None
    assert ConvertOptions(source_name="shop", jar_file=lambda *_: None).jar_file is not None


def test_nothing_but_the_folder_is_written(tmp_path):
    fetch, _ = _fetcher(tmp_path, FakeLookup())
    fetch(G, A, V, "RELEASE")
    fetch(G, A, V, "")
    assert _files(tmp_path) == [f"run/convert/{FETCH_DIR}/{G}/{A}-{V}-RELEASE.jar",
                                f"run/convert/{FETCH_DIR}/{G}/{A}-{V}.jar"]
    assert not any(n.endswith(".part") for n in os.listdir(tmp_path / "run" / "convert" / FETCH_DIR / G))


# ---- no archive a person downloads carries the fetched jars --------------------------------


def test_the_fetched_jars_reach_no_downloaded_archive(tmp_path):
    """The builders that read a run folder: the result ZIP (`Workspace.zip_result`, walks the project tree only),
    the admin page's one-run log ZIP (`admin.plan_run_logs_zip` via `run_diagnostic_files`: top-level text files,
    `logs/`, `remediation/`) and the all-runs log ZIP (`admin.plan_logs_zip`: fixed log members)."""
    from sbmig.core.workspace import Workspace
    from sbmig.web import admin

    run = tmp_path / "out" / "run-1"
    project = run / "project"
    project.mkdir(parents=True)
    (project / "pom.xml").write_text("<project/>", encoding="utf-8")
    (run / "sbmig.log").write_text("log\n", encoding="utf-8")
    (run / "journal.jsonl").write_text("{}\n", encoding="utf-8")
    fetch = JarFetcher(run / "convert", lambda: FakeLookup())
    got = fetch(G, A, V, "RELEASE")
    assert got is not None and got.is_file()
    (run / "convert" / "summary.json").write_text("{}", encoding="utf-8")

    plan = admin.plan_run_logs_zip(run, lambda rid: False)
    names = [arc for arc, _p, _s in plan.members] + [arc for arc, _why in plan.left_out]
    assert names and not any("convert/" in n or n.endswith(".jar") for n in names), names
    plan_all = admin.plan_logs_zip([run])
    assert plan_all.members and not any("convert/" in arc for arc, _p, _s in plan_all.members)

    ws = Workspace(project, run, "run-1")
    with zipfile.ZipFile(ws.zip_result()) as zf:
        assert zf.namelist() == ["project/pom.xml"]


# ---- review round 1 -----------------------------------------------------------------------


@pytest.mark.parametrize("form", ["file", "link", "folder", "dangling link"])
def test_a_name_the_local_repository_holds_is_never_fetched(tmp_path, caplog, form):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    m2 = tmp_path / "m2"
    vdir = m2 / "com/example/fw" / A / V
    vdir.mkdir(parents=True)
    local = vdir / f"{A}-{V}-RELEASE.jar"
    elsewhere = tmp_path / "elsewhere.zip"
    elsewhere.write_bytes(_jar())
    if form == "file":
        local.write_bytes(_jar())
    elif form == "link":
        local.symlink_to(elsewhere)
    elif form == "folder":
        local.mkdir()
    else:
        local.symlink_to(tmp_path / "gone.jar")
    lookup = FakeLookup()
    fetch = JarFetcher(tmp_path / "run" / "convert", lambda: lookup, local_repo=m2)
    assert fetch(G, A, V, "RELEASE") is None
    assert lookup.asked == [] and not (tmp_path / "run").exists()
    shown = {"file": "a file", "link": "a link", "folder": "a folder", "dangling link": "a link"}[form]
    assert _lines(caplog) == [f"framework conversion: {A}-{V}-RELEASE.jar not fetched for the port "
                              f"(the local repository holds that name as {shown}, not used)"]
    # another name of the same version folder is fetched as before
    assert fetch(G, A, V, "OTHER") is not None


def test_a_linked_local_classifier_jar_is_not_copied_through_the_real_lookup(tmp_path):
    """The reviewer's attack_locallink.py: owncarry refuses the linked local jar; the real lookup's local fallback
    would follow the link; the fetcher must not ask it."""
    from sbmig.core.config import load_config
    from sbmig.fwconvert.owncarry import PomTree, framework_types, read_poms

    repo_root = Path(__file__).resolve().parents[2]
    proj = tmp_path / "p"
    proj.mkdir()
    (proj / "pom.xml").write_text(
        "<project><modelVersion>4.0.0</modelVersion><groupId>com.example.shop</groupId><artifactId>s</artifactId>"
        "<version>1</version><dependencies><dependency><groupId>com.example.fw</groupId>"
        "<artifactId>example-fw-core</artifactId><version>1.0.0</version><classifier>RELEASE</classifier>"
        "</dependency></dependencies></project>", encoding="utf-8")
    secret = tmp_path / "outside-the-repository.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("private/notes.txt", "a file the link points at")
    secret.write_bytes(buf.getvalue())
    m2 = tmp_path / "m2"
    vd = m2 / "com/example/fw/example-fw-core/1.0.0"
    vd.mkdir(parents=True)
    os.symlink(secret, vd / "example-fw-core-1.0.0-RELEASE.jar")
    cfg = load_config(repo_root / "config" / "artifacts.local-e2e.yml", repo_root=repo_root)
    cfg.build.local_repo = str(m2)
    lk = RealRepositoryLookup(cfg, fetch_bytes=lambda *a: None)
    lk._sources = [("http://r1.example.invalid/", None, "a")]
    assert lk.jar_bytes(G, A, V, "RELEASE") == secret.read_bytes()      # the fallback the fetcher must avoid
    fw = framework_types(proj, PomTree(read_poms(proj)), match=lambda g, a: g == "com.example.fw", local_repo=m2,
                         jar_bytes=lambda g, a, v: lk.jar_bytes(g, a, v),
                         jar_file=JarFetcher(tmp_path / "run" / "convert", lambda: lk, local_repo=m2))
    assert fw.classifier_jars == [] and not (tmp_path / "run" / "convert" / FETCH_DIR).exists()


def test_the_asks_cap_counts_lookup_calls_only(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    monkeypatch.setattr(fwfetch, "FW_FETCH_MAX_ASKS", 3)
    lookup = FakeLookup(answer=lambda g, a, v, c: _jar() if c == "a" else None)
    fetch, _ = _fetcher(tmp_path, lookup)
    assert fetch(G, A, V, "a") is not None
    for _ in range(3):
        assert fetch(G, A, V, "a") is not None              # a reused file is not a call
    assert fetch(G, A, V, "b") is None and fetch(G, A, V, "b") is None   # a remembered miss is not a call
    assert fetch(G, A, V, "c") is None
    assert fetch(G, A, V, "d") is None and fetch(G, A, V, "e") is None
    assert len(lookup.asked) == 3
    assert [x for x in _lines(caplog) if "too many requests" in x] == [
        f"framework conversion: {A}-{V}-{c}.jar not fetched for the port (too many requests)" for c in ("d", "e")]


def test_the_time_cap_sums_the_time_inside_the_lookup(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    monkeypatch.setattr(fwfetch, "FW_FETCH_MAX_SECONDS", 100.0)
    now = [0.0]

    def slow(g, a, v, c):
        now[0] += 40.0                                       # each call takes 40 s of the clock
        return None
    lookup = FakeLookup(answer=slow)
    fetch = JarFetcher(tmp_path / "run" / "convert", lambda: lookup, clock=lambda: now[0])
    results = [fetch(G, A, V, c) for c in ("a", "b", "c", "d", "e")]
    assert results == [None] * 5 and len(lookup.asked) == 3 and fetch.spent == 120.0
    assert [x for x in _lines(caplog) if "out of time" in x] == [
        f"framework conversion: {A}-{V}-{c}.jar not fetched for the port (out of time)" for c in ("d", "e")]


def test_the_contract_caps_of_round_one():
    assert fwfetch.FW_FETCH_MAX_ASKS == 120 and fwfetch.FW_FETCH_MAX_SECONDS == 180


def test_an_answer_over_the_size_cap_is_too_large(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    monkeypatch.setattr(fwfetch, "JAR_MAX_BYTES", 10)
    fetch, _ = _fetcher(tmp_path, FakeLookup())
    assert fetch(G, A, V, "RELEASE") is None and _files(tmp_path) == []
    assert _lines(caplog) == [f"framework conversion: {A}-{V}-RELEASE.jar not fetched for the port (too large)"]


def test_a_name_that_differs_only_by_case_is_taken(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    lookup = FakeLookup()
    fetch, root = _fetcher(tmp_path, lookup)
    assert fetch(G, "Core", V, "") == root / G / f"Core-{V}.jar"
    assert fetch(G, "core", V, "") is None
    assert lookup.asked == [(G, "Core", V, None)]
    assert _lines(caplog)[-1] == f"framework conversion: core-{V}.jar not fetched for the port (name taken)"


def test_fwjars_itself_a_link_is_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    convert = tmp_path / "run" / "convert"
    convert.mkdir(parents=True)
    (convert / FETCH_DIR).symlink_to(real, target_is_directory=True)
    lookup = FakeLookup()
    assert JarFetcher(convert, lambda: lookup)(G, A, V, "") is None
    assert list(real.rglob("*")) == [] and lookup.asked == []


def test_a_group_folder_swapped_for_a_link_before_the_write_is_refused(tmp_path, caplog, monkeypatch):
    """The reviewer's attack_paths.py 1c: the group folder becomes a link between the checks and the open."""
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    convert = tmp_path / "run" / "convert"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    real_uuid = fwfetch.uuid.uuid4

    def swap():
        grp = convert / FETCH_DIR / G
        if grp.is_dir() and not grp.is_symlink():
            grp.rename(tmp_path / "moved")
            os.symlink(elsewhere, grp)
        return real_uuid()
    monkeypatch.setattr(fwfetch.uuid, "uuid4", swap)
    assert JarFetcher(convert, lambda: FakeLookup())(G, A, V, "") is None
    assert list(elsewhere.iterdir()) == []
    assert _lines(caplog) == [f"framework conversion: {A}-{V}.jar not fetched for the port "
                              "(write failed: outside the folder)"]


def test_a_group_folder_swapped_during_the_rename_is_cleaned_up(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    convert = tmp_path / "run" / "convert"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    real_replace = os.replace

    def swap_then_replace(src, dst):
        grp = convert / FETCH_DIR / G
        moved = tmp_path / "moved"
        grp.rename(moved)
        os.symlink(elsewhere, grp)
        real_replace(moved / Path(src).name, elsewhere / Path(dst).name)
    monkeypatch.setattr(fwfetch.os, "replace", swap_then_replace)
    assert JarFetcher(convert, lambda: FakeLookup())(G, A, V, "") is None
    assert list(elsewhere.iterdir()) == []                  # the file that landed outside was unlinked
    assert "(write failed: outside the folder)" in _lines(caplog)[0]


@pytest.mark.parametrize("g, a, v, classifier", [
    ("com.example.fw", "example-fw-core", "1.0.0", "RELEASE"),
    ("org.example_x", "core+ext", "2.3.4-SNAPSHOT", ""),
    ("io.example", "fw_core", "1.0.0.RELEASE", "jdk8"),
    ("com.example", "console", "1.0", ""),                 # CON only as a whole segment
    ("com.example.aux", "x", "1", ""),                     # only the group's first segment names the folder
    ("com.example", "con", "1", ""),                       # the file name starts with "<a>-"
    ("com.example", "x", "1.0.nul", ""),
    ("com.example", "aux", "1", "PRN"),
])
def test_ordinary_coordinates_pass(tmp_path, g, a, v, classifier):
    assert fwfetch._valid(g, a, v, classifier)


# ---- the pipeline passes the option, and the port step counts the fetched file ------------


def test_the_pipeline_passes_jar_file_and_the_port_step_counts_the_file(tmp_path, pcfg, caplog):
    from sbmig.fwconvert import port
    from sbmig.fwconvert.model import ConvertOptions
    from sbmig.fwconvert.pipeline import convert_project
    from sbmig.fwconvert.rules import load_rules

    from .test_port_step_unread import Javap, _scenario

    repo_root = Path(__file__).resolve().parents[2]
    rules = load_rules("Example", {"naming": {"package_root": "com.example.shop", "domains": [],
                                              "default_domain": ""}})
    lookup = FakeLookup()
    fetch = JarFetcher(tmp_path / "run" / "convert", lambda: lookup, local_repo=tmp_path / "m2")
    options = ConvertOptions(source_name="shop-app", override="shopApp", group_id="com.example.shop",
                             boot_version="4.1.0",
                             versions={"org.mybatis.spring.boot:mybatis-spring-boot-starter": "3.0.4"},
                             jdbc_drivers={"h2": "com.h2database:h2"}, carry_own=True,
                             framework_match=lambda g, a: a == "example-fw-core", local_repo=str(tmp_path / "m2"),
                             jar_bytes=lambda g, a, v: _jar() if a == "example-fw-core" else None, jar_file=fetch)
    res = convert_project(repo_root / "fixtures/projects/fw-convert-beans", tmp_path / "out", rules, options)
    fetched = tmp_path / "run" / "convert" / FETCH_DIR / G / f"{A}-{V}.jar"
    assert res.framework_types.jar_files == [str(fetched)] and fetched.is_file()
    assert (G, A, V, None) in lookup.asked

    s = _scenario(tmp_path / "step", pcfg, javap=Javap(True))
    s.port.framework_jars = lambda first: port.framework_jars(SimpleNamespace(result=res))
    with caplog.at_level(logging.INFO, logger="sbmig.loop.port_step"):
        s.run()
    assert [r.getMessage() for r in caplog.records if "framework jars on disk" in r.getMessage()] == \
        ["framework port: framework jars on disk=1 javap=found"]


def test_every_key_a_cap_stops_has_its_own_line(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="sbmig.loop.fwfetch")
    monkeypatch.setattr(fwfetch, "FW_FETCH_MAX_ASKS", 5)
    fetch, _ = _fetcher(tmp_path, FakeLookup(answer=lambda *_: None))
    keys = [f"k{i:02d}" for i in range(12)]
    assert all(fetch(G, A, V, c) is None for c in keys)
    lines = _lines(caplog)
    assert len(lines) == 12
    assert lines[5:] == [f"framework conversion: {A}-{V}-{c}.jar not fetched for the port (too many requests)"
                         for c in keys[5:]]
    assert all(f"{A}-{V}-{c}.jar not fetched" in line for c, line in zip(keys, lines))
