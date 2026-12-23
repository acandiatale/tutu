"""v2.1z-ex part S: after the last build passed, jar files whose library the build takes from the repository are removed
and a rebuild confirms it (`sbmig.loop.jar_cleanup_step`).

The REAL orchestrator with a fake Maven that packages a WAR the way the war plugin does (web folder + the resolved
libraries, `provided` ones into `WEB-INF/lib-provided`) and prints the dependency tree of the pom. What may go is
decided by the real `sbmig.restructure.jar_cleanup` (tests/restructure/test_jar_cleanup.py)."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.build import deptree
from sbmig.build.repo_versions import RepositoryLookup as RealLookup
from sbmig.cli import run_exit_code
from sbmig.core.models import JarCoordinate, Phase
from sbmig.core.workspace import Workspace
from sbmig.loop import jar_cleanup_step as step
from sbmig.loop import normalize_step
from sbmig.report.result_line import report_result_line
from sbmig.restructure.bundled_jars import unused_jar_followup
from sbmig.restructure.system_jars import webinf_left_followup
from tests.restructure.test_jar_cleanup import dep, jar_bytes, pom, write

from .fakes import FakeBuildRunner, FakeKB, bad_build, compile_error, journal_events, make_profile, ok_build
from .test_orchestrator import make_orch
from .test_orchestrator_framework import direct_use, reduced_plan

ENGINES = ["graph", "inline"]
A, B = "org.example.pub:pub-text", "org.example.pub:pub-csv"
LIB = "src/main/webapp/WEB-INF/lib/"
FILE_A, FILE_B = LIB + "pub-text-1.0.jar", LIB + "pub-csv-1.0.jar"
ERROR = "jar clean-up broke the build"


class Maven:
    """Builds `target/app-1.war` from the tree; `left_out`: libraries the WAR never holds; `fail`: labels that fail."""

    def __init__(self, repo: Path, left_out=(), fail=(), on_build=None):
        self.repo, self.left_out, self.fail, self.on_build = repo, set(left_out), set(fail), on_build
        self.trees: dict[str, dict[str, bytes]] = {}          # label -> the source tree it built

    def deps(self, ws):
        text = (ws.root / "pom.xml").read_text()
        for m in re.finditer(r"<groupId>(org[^<]+)</groupId>\s*<artifactId>([^<]+)</artifactId>\s*<version>([^<]+)"
                             r"</version>\s*(?:<scope>([^<]+)</scope>)?", text):
            yield m.group(1), m.group(2), m.group(3), m.group(4) or "compile"

    def __call__(self, ws, call):
        label = call["label"]
        if self.on_build:
            self.on_build(ws, label)
        self.trees[label] = snapshot(ws)
        if label in self.fail:
            return bad_build(compile_error("pom.xml", msg=ERROR))
        entries = {p.relative_to(ws.root / "src/main/webapp").as_posix(): p.read_bytes()
                   for p in (ws.root / "src/main/webapp").rglob("*") if p.is_file()}
        for g, a, v, scope in self.deps(ws):
            if a not in self.left_out:
                where = "WEB-INF/lib-provided/" if scope == "provided" else "WEB-INF/lib/"
                entries[f"{where}{a}-{v}.jar"] = \
                    (self.repo / g.replace(".", "/") / a / v / f"{a}-{v}.jar").read_bytes()
        war = ws.root / "target/app-1.war"
        war.parent.mkdir(exist_ok=True)
        with zipfile.ZipFile(war, "w") as z:
            for k, data in sorted(entries.items()):
                z.writestr(k, data)
        return ok_build()

    def tree_status(self, ws, cfg, module=None, includes=(), *, standalone=False):
        lines = [f"+- {g}:{a}:jar:{v}:{scope}" for g, a, v, scope in self.deps(ws)]
        # the real reader may run `package` with every plugin skipped: the artifacts are empty shells afterwards
        (ws.root / "target/app-1.war").write_bytes(b"shell")
        write(ws.root / "target/app-1-shell.jar", b"shell")
        return deptree.parse_tree("\n".join(["com.example:app:war:1", *lines])), None


def snapshot(ws) -> dict[str, bytes]:
    return {p.relative_to(ws.root).as_posix(): p.read_bytes() for p in ws.root.rglob("*")
            if p.is_file() and not {".git", "target"} & set(p.relative_to(ws.root).parts)}


def bundled(path: str, ga: str, data: bytes) -> JarCoordinate:
    g, a = ga.split(":")
    return JarCoordinate(path=path, sha1=hashlib.sha1(data).hexdigest(), group_id=g, artifact_id=a, version="1.0",
                         source="pom_properties")


def setup(cfg, tmp_path, monkeypatch, *, engine="graph", left_out=(), fail=(), on_build=None, plan=None, jars=True,
          real=True, origin="central", repository="", **kw):
    repo = tmp_path / "repo"
    for ga in (A, B):
        g, a = ga.split(":")
        write(repo / g.replace(".", "/") / a / "2.0" / f"{a}-2.0.jar", jar_bytes(ga, "2.0"))
        write(repo / g.replace(".", "/") / a / "2.0/_remote.repositories", f"{a}-2.0.jar>{origin}=\n")
    src = tmp_path / "src/app"
    write(src / "pom.xml", pom("app", dep(A, scope="provided") + dep(B)))
    if repository:
        write(src / "pom.xml", (src / "pom.xml").read_text().replace(
            "<dependencies>", f"<repositories><repository><id>project-repo</id><url>{repository}</url></repository>"
                              "</repositories><dependencies>", 1))
    write(src / "src/main/webapp/WEB-INF/web.xml", "<web-app/>")
    write(src / FILE_A, jar_bytes(A))
    write(src / FILE_B, jar_bytes(B))
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-jars")
    c = cfg.model_copy(deep=True)
    c.loop.engine = engine
    c.build.local_repo = str(repo)
    c.layout.final_version_tidy = "off"
    for k in [k for k in kw if hasattr(c.layout, k)]:
        setattr(c.layout, k, kw.pop(k))
    maven = Maven(repo, left_out, fail, on_build)
    monkeypatch.setattr(deptree, "dependency_tree_status", maven.tree_status)
    profile = make_profile()
    if plan is not None:
        profile.framework = direct_use()
    profile.bundled_jars = [bundled(FILE_A, A, jar_bytes(A)), bundled(FILE_B, B, jar_bytes(B))] if jars else []
    kb = FakeKB()
    orch = make_orch(c, ws, build=FakeBuildRunner(ws, fn=maven), profile=profile, plan=plan, kb=kb, **kw)
    # only the step under test sees a "real" Maven; every other reader stays off as with any fake runner
    inner = step.run

    def as_real(o, report, stop_after):
        o._real_maven = real
        try:
            inner(o, report, stop_after)
        finally:
            o._real_maven = False
    monkeypatch.setattr(step, "run", as_real)
    return SimpleNamespace(orch=orch, ws=ws, maven=maven, kb=kb, cfg=c)


def labels(s) -> list[str]:
    return [x for x in s.maven.trees if not x.startswith("verify")]


def war(s) -> list[str]:
    with zipfile.ZipFile(s.ws.root / "target/app-1.war") as z:
        return sorted(n for n in z.namelist() if n.endswith(".jar"))


def subjects(s) -> list[str]:
    return [x for x in s.ws._git("log", "--reverse", "--format=%s").stdout.splitlines() if x.startswith("jars: ")]


def events(s, name):
    return [e for e in journal_events(s.ws) if e.get("event") == name]


def assert_verdict_kept(s, report):
    assert report.success is True and report.build_passed is True and run_exit_code(report) == 0
    assert " exit=0 build=ok" in report_result_line(report)
    assert report.final_build.ok and report.unresolved == []
    assert not any(ERROR in (e.message or "") for e in report.error_entries)
    assert sum(len(p.attempts) for p in report.phases) == 0 and not events(s, "verify_loop_start")


def assert_all_back(s):
    """Byte for byte the tree of the last build before the step, on disk and in the commit."""
    assert snapshot(s.ws) == s.maven.trees["verify"]
    assert not s.ws.is_dirty()
    head = s.ws.tree_entries("HEAD")
    assert FILE_A in head and FILE_B in head


# ------------------------------------------------------------------------------------------------ done
@pytest.mark.parametrize("engine", ENGINES)
def test_done(cfg, tmp_path, monkeypatch, engine):
    s = setup(cfg, tmp_path, monkeypatch, engine=engine)
    report = s.orch.run()
    rec = report.removed_jars
    assert rec == {"state": "done", "why": "", "kept": [], "removed": [
        {"path": FILE_B, "upload_path": FILE_B, "ga": B, "file_version": "1.0", "version": "2.0", "module": "",
         "artifacts": ["target/app-1.war"], "scope_edit": ""},
        {"path": FILE_A, "upload_path": FILE_A, "ga": A, "file_version": "1.0", "version": "2.0", "module": "",
         "artifacts": ["target/app-1.war"], "scope_edit": "pom.xml"}]}
    assert json.loads((s.ws.run_dir / "logs/removed-jars.json").read_text()) == rec
    assert json.loads((s.ws.run_dir / "report.json").read_text())["removed_jars"] == rec
    assert "bundled-jars-removed" in report.flags and "bundled-jars-unconfirmed" not in report.flags
    # the files and the emptied folder are gone, the scope too, in one commit
    assert not (s.ws.root / LIB).exists() and "provided" not in (s.ws.root / "pom.xml").read_text()
    assert subjects(s) == [step.COMMIT] and not s.ws.is_dirty()
    assert war(s) == ["WEB-INF/lib/pub-csv-2.0.jar", "WEB-INF/lib/pub-text-2.0.jar"]
    # the confirming build is the run's last and final build, and built the delivered tree
    assert labels(s) == ["jars1"] and s.maven.trees["jars1"] == snapshot(s.ws)
    assert s.orch._verify_results == [report.final_build]
    assert [e["ok"] for e in events(s, "bundled_jars_cleanup_build")] == [True]
    assert_verdict_kept(s, report)


def test_the_framework_way_that_only_applies_recipes_does_it_too(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch, plan=reduced_plan(jsp=False))
    report = s.orch.run()
    assert report.removed_jars["state"] == "done" and len(report.removed_jars["removed"]) == 2


def test_nothing_turns_the_scope_back_after_the_step(cfg, tmp_path, monkeypatch):
    from sbmig.restructure import scope_restore
    order: list[str] = []
    real = scope_restore.restore_asis_scopes

    def restore(*a, **kw):
        order.append("restore")
        return real(*a, **kw)
    monkeypatch.setattr(scope_restore, "restore_asis_scopes", restore)
    s = setup(cfg, tmp_path, monkeypatch, plan=reduced_plan(jsp=False),
              on_build=lambda ws, label: order.append(label))
    calls = []
    inner = s.orch._restore_scopes_reduced
    monkeypatch.setattr(s.orch, "_restore_scopes_reduced", lambda *a, **k: (calls.append(list(order)), inner(*a, **k))[1])
    s.orch.run()
    assert calls and all("jars1" not in seen for seen in calls)
    assert order[-1] == "jars1" and "provided" not in s.ws._git("show", "HEAD:pom.xml").stdout


# ------------------------------------------------------------------------------------------------ S1, S2: when
@pytest.mark.parametrize("case", ["off", "no-jars", "build-failed", "stop-after", "dry-run"])
def test_a_run_without_the_step_leaves_no_trace(cfg, tmp_path, monkeypatch, case):
    kw = {"remove_bundled_jars": False} if case == "off" else {"jars": False} if case == "no-jars" else {}
    if case == "build-failed":
        kw["on_build"] = lambda ws, label: s.maven.fail.add(label)
    s = setup(cfg, tmp_path, monkeypatch, **kw)
    report = s.orch.run(stop_after=Phase.VERIFY if case == "stop-after" else None, dry_run=case == "dry-run")
    assert report.removed_jars is None and not (s.ws.run_dir / "logs/removed-jars.json").exists()
    assert events(s, "bundled_jars_cleanup") == [] and subjects(s) == [] and "bundled_jars_cleanup" not in report.timings_s
    assert not [f for f in report.flags if f in (step.FLAG_REMOVED, step.FLAG_UNCONFIRMED)]
    assert not [x for x in labels(s) if x.startswith("jars")]
    assert (s.ws.root / FILE_A).is_file() and "provided" in (s.ws.root / "pom.xml").read_text()


def test_only_files_that_never_go_need_no_maven(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch)
    monkeypatch.setattr(step.jc, "TRUSTED_SOURCES", ())
    monkeypatch.setattr(deptree, "dependency_tree_status", lambda *a, **k: pytest.fail("no Maven call is needed"))
    report = s.orch.run()
    assert report.removed_jars["state"] == "nothing" and report.removed_jars["removed"] == []
    assert [k["why"] for k in report.removed_jars["kept"]] == ["no-coordinates"] * 2
    assert labels(s) == [] and step.FLAG_REMOVED not in report.flags


def remote(monkeypatch, answer):
    """Every repository of the run answers a question about a jar with the status `answer`; returns the asked URLs."""
    asked: list[str] = []

    def status(self, url, credentials, timeout, method):
        asked.append(url)
        assert timeout <= step.ASK_SECONDS
        return (answer, "") if answer else (None, "unreachable (refused)")
    monkeypatch.setattr(RealLookup, "_urllib_status", status)
    monkeypatch.setattr("sbmig.build.repo_versions.RepositoryLookup", RealLookup)
    return asked


@pytest.mark.parametrize("origin", ["", "project-repo"])
@pytest.mark.parametrize("answer, removed, why", [(200, 2, ""), (404, 0, "only-copy"), (None, 0, "repository-not-asked"),
                                                  (401, 0, "repository-not-asked")])
def test_a_library_only_this_machine_has_keeps_its_file(cfg, tmp_path, monkeypatch, origin, answer, removed, why):
    asked = remote(monkeypatch, answer)
    s = setup(cfg, tmp_path, monkeypatch, origin=origin, repository="file://${project.basedir}/repo")
    report = s.orch.run()
    rec = report.removed_jars
    assert len(rec["removed"]) == removed and [k["why"] for k in rec["kept"]] == [why] * (2 - removed)
    assert [x["why"] for x in events(s, "bundled_jars_cleanup")[0]["only_copies"]] == [why] * (2 - removed)
    assert asked and all(u.startswith(("http://", "https://")) and u.endswith("-2.0.jar") for u in asked)
    assert (s.ws.root / FILE_A).exists() is not bool(removed) and labels(s) == (["jars1"] if removed else [])


def test_repositories_that_cannot_be_asked_keep_the_files(cfg, tmp_path, monkeypatch, caplog):
    s = setup(cfg, tmp_path, monkeypatch, origin="")                      # the stub of the test run has no such question
    assert [k["why"] for k in s.orch.run().removed_jars["kept"]] == ["repository-not-asked"] * 2
    assert "could not be asked" in caplog.text


def test_a_library_fetched_from_a_remote_repository_is_not_asked_for(cfg, tmp_path, monkeypatch):
    asked = remote(monkeypatch, 404)
    s = setup(cfg, tmp_path, monkeypatch, origin="company-mirror")
    assert len(s.orch.run().removed_jars["removed"]) == 2 and asked == []


def test_a_repository_folder_the_uploaded_pom_named_is_kept_without_maven(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch, repository="file:src/main/webapp/WEB-INF/lib")
    monkeypatch.setattr(deptree, "dependency_tree_status", lambda *a, **k: pytest.fail("no Maven call is needed"))
    inner = step.run

    def moved(o, report, stop_after):                       # an earlier step took the entry out of the pom
        p = s.ws.root / "pom.xml"
        p.write_text(re.sub("<repositories>.*</repositories>", "", p.read_text()))
        inner(o, report, stop_after)
    monkeypatch.setattr(step, "run", moved)
    rec = s.orch.run().removed_jars
    assert rec["state"] == "nothing" and [k["why"] for k in rec["kept"]] == ["project-repository"] * 2
    assert [x["path"] for x in events(s, "bundled_jars_cleanup")[0]["only_copies"]] == sorted([FILE_A, FILE_B])


# ------------------------------------------------------------------------------------------------ S4: unreadable
@pytest.mark.parametrize("how", ["no-maven", "failed", "raises", "no-module"])
def test_an_unreadable_tree_changes_nothing(cfg, tmp_path, monkeypatch, caplog, how):
    s = setup(cfg, tmp_path, monkeypatch, real=how != "no-maven")
    if how == "failed":
        monkeypatch.setattr(deptree, "dependency_tree_status", lambda *a, **k: ([], "exit 1"))
    if how == "no-module":
        monkeypatch.setattr(deptree, "dependency_tree_status", lambda *a, **k: ([], None))
    if how == "raises":
        def boom(*_a, **_k):
            raise RuntimeError("x")
        monkeypatch.setattr(deptree, "dependency_tree_status", boom)
    with caplog.at_level(logging.WARNING):
        report = s.orch.run()
    assert report.removed_jars["state"] == "skipped" and report.removed_jars["removed"] == []
    assert report.removed_jars["why"] == (step.WHY_ERROR if how == "raises" else step.WHY_TREE)
    assert {k["path"]: k["why"] for k in report.removed_jars["kept"]} == {FILE_A: "not-tried", FILE_B: "not-tried"}
    assert len([r for r in caplog.records if "jar clean-up skipped" in r.getMessage()]) == 1
    assert labels(s) == [] and subjects(s) == []
    assert_all_back(s)
    assert_verdict_kept(s, report)


def test_the_artifacts_of_the_last_build_survive_the_tree_reader(cfg, tmp_path, monkeypatch):
    # both libraries are not in the tree: nothing goes, and target/ still holds the final build's WAR
    s = setup(cfg, tmp_path, monkeypatch)

    def none(ws, *a, **k):
        s.maven.tree_status(ws, None)
        return deptree.parse_tree("com.example:app:war:1"), None
    monkeypatch.setattr(deptree, "dependency_tree_status", none)
    report = s.orch.run()
    assert report.removed_jars["state"] == "nothing"
    assert [k["why"] for k in report.removed_jars["kept"]] == ["not-resolved"] * 2
    assert "WEB-INF/lib/pub-text-1.0.jar" in war(s) and not (s.ws.root / "target/app-1-shell.jar").exists()
    assert_all_back(s)


# ------------------------------------------------------------------------------------------------ S7: not confirmed
def test_the_files_the_result_does_not_hold_go_back_alone(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch, left_out=["pub-text"])
    report = s.orch.run()
    rec = report.removed_jars
    assert rec["state"] == "done" and [r["path"] for r in rec["removed"]] == [FILE_B]
    assert rec["kept"] == [{"path": FILE_A, "ga": A, "why": "not-confirmed"}]
    assert labels(s) == ["jars1", "jars2"] and subjects(s) == [step.COMMIT, step.PARTIAL_COMMIT]
    # its scope edit went back with it, and the last build built the delivered tree
    before = s.maven.trees["verify"]
    assert snapshot(s.ws) == {k: v for k, v in before.items() if k != FILE_B} == s.maven.trees["jars2"]
    assert not s.ws.is_dirty()
    assert_verdict_kept(s, report)


@pytest.mark.parametrize("case, why, builds", [
    ({"fail": ["jars1"]}, step.WHY_BUILD, ["jars1", "jars-base"]),
    ({"left_out": ["pub-text"], "fail": ["jars2"]}, step.WHY_BUILD, ["jars1", "jars2", "jars-base"]),
    ({"left_out": ["pub-text", "pub-csv"]}, step.WHY_CONTENT, ["jars1", "jars-base"]),
])
@pytest.mark.parametrize("engine", ENGINES)
def test_everything_goes_back_when_no_build_confirms(cfg, tmp_path, monkeypatch, engine, case, why, builds):
    s = setup(cfg, tmp_path, monkeypatch, engine=engine, **case)
    mode = (s.ws.root / FILE_A).stat().st_mode
    report = s.orch.run()
    rec = report.removed_jars
    assert rec["state"] == "unconfirmed" and rec["why"] == why and rec["removed"] == []
    assert {k["path"]: k["why"] for k in rec["kept"]} == {FILE_A: "not-confirmed", FILE_B: "not-confirmed"}
    assert step.FLAG_UNCONFIRMED in report.flags and step.FLAG_REMOVED not in report.flags
    assert labels(s) == builds and subjects(s)[-1] == step.REVERT_COMMIT
    assert events(s, "bundled_jars_cleanup")[0]["builds"] == len(builds)       # the build after the put-back counts
    assert_all_back(s)
    assert (s.ws.root / FILE_A).stat().st_mode == mode
    assert s.maven.trees["jars-base"] == snapshot(s.ws)               # the last build is one of the delivered tree
    assert "WEB-INF/lib/pub-text-1.0.jar" in war(s)
    assert_verdict_kept(s, report)
    assert not list(s.ws.run_dir.glob(".jars-*")) and not list(s.ws.run_dir.glob(".artifacts-*"))


def test_a_stop_between_the_builds_puts_everything_back(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch, left_out=["pub-text"],
              on_build=lambda ws, label: ws.stop_request_path.write_text("x") if label == "jars1" else None)
    report = s.orch.run()
    assert report.removed_jars["state"] == "unconfirmed" and report.removed_jars["why"] == step.WHY_STOPPED
    assert labels(s) == ["jars1"]
    assert_all_back(s)
    # target/ holds the trial build's output: the packaging check must not read it as the result's
    assert [ok for _t, ok in s.orch._build_marks.values()] == [False]


def test_an_error_halfway_puts_everything_back(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch)

    def boom(*_a, **_k):
        raise OSError("disk went away")
    monkeypatch.setattr(step.jc, "apply_scope_edits", boom)
    report = s.orch.run()
    assert report.removed_jars["state"] == "unconfirmed" and report.removed_jars["why"] == step.WHY_ERROR
    assert_all_back(s)
    assert_verdict_kept(s, report)


def test_a_file_that_cannot_be_put_back_is_no_success(cfg, tmp_path, monkeypatch):
    def lose(ws, label):
        if label == "jars1":
            next(ws.run_dir.glob(".jars-*")).joinpath(FILE_A).unlink()
    s = setup(cfg, tmp_path, monkeypatch, fail=["jars1"], on_build=lose)
    report = s.orch.run()
    rec = report.removed_jars
    assert rec["state"] == step.STATE_NOT_RESTORED == "not-restored" and rec["why"] == step.WHY_LEFT
    # the lost file is not called kept, and is named in the journal
    assert rec["removed"] == [] and [k["path"] for k in rec["kept"]] == [FILE_B]
    assert events(s, "bundled_jars_cleanup")[0]["not_restored"] == rec["not_restored"] == [FILE_A]
    assert_not_restored(s, report)
    assert subjects(s)[-1] == step.LEFT_COMMIT and step.REVERT_COMMIT not in subjects(s)


def assert_not_restored(s, report):
    assert "bundled-jars-not-restored" in report.flags and step.FLAG_UNCONFIRMED not in report.flags
    assert report.success is False and report.build_passed is False and run_exit_code(report) != 0
    assert "bundled-jars-not-restored" in re.search(r" attn=(\S+)", report_result_line(report)).group(1).split(",")
    assert not [x for x in labels(s) if x == "jars-base"]


def test_an_error_while_putting_back_is_never_a_clean_put_back(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch, fail=["jars1"])

    def boom(*_a, **_k):
        raise RuntimeError("x")
    monkeypatch.setattr(step._Step, "_restore", boom)
    report = s.orch.run()
    assert report.removed_jars["state"] == "not-restored" and report.removed_jars["kept"] == []
    assert set(events(s, "bundled_jars_cleanup")[0]["not_restored"]) == {FILE_A, FILE_B, "pom.xml"}
    assert_not_restored(s, report)


def test_an_error_after_a_clean_put_back_stays_unconfirmed(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch, fail=["jars1"])
    real = step._Step._build

    def build(self, label, *a, **k):
        if label == "jars-base":
            raise RuntimeError("x")
        return real(self, label, *a, **k)
    monkeypatch.setattr(step._Step, "_build", build)
    report = s.orch.run()
    assert report.removed_jars["state"] == "unconfirmed" and step.FLAG_NOT_RESTORED not in report.flags
    assert_all_back(s)
    assert_verdict_kept(s, report)


# ------------------------------------------------------------------------------------------------ an interrupt
@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("label", ["jars1", "jars2"])
def test_an_interrupted_build_puts_everything_back_and_is_raised_again(cfg, tmp_path, monkeypatch, exc, label):
    def stop(ws, now):
        if now == label:
            raise exc
    s = setup(cfg, tmp_path, monkeypatch, left_out=["pub-text"] if label == "jars2" else [], on_build=stop)
    seen = []
    inner = step.run

    def spy(orch, report, stop_after):
        before = (list(orch._verify_results), report.final_build)
        try:
            inner(orch, report, stop_after)
        except BaseException as e:
            seen.append((type(e), report, before == (orch._verify_results, report.final_build)))
            raise
    monkeypatch.setattr(step, "run", spy)
    with pytest.raises(exc):
        s.orch.run()
    (kind, report, verdict_same), = seen
    assert kind is exc and verdict_same
    rec = json.loads((s.ws.run_dir / "logs/removed-jars.json").read_text())
    assert rec == report.removed_jars and rec["state"] == "unconfirmed" and rec["why"] == step.WHY_STOPPED
    assert {k["path"]: k["why"] for k in rec["kept"]} == {FILE_A: "not-confirmed", FILE_B: "not-confirmed"}
    assert step.FLAG_UNCONFIRMED in report.flags and step.FLAG_REMOVED not in report.flags
    assert_all_back(s)
    assert "jars-base" not in labels(s)
    # target/ holds output of the tree without the files
    assert [ok for _t, ok in s.orch._build_marks.values()] == [False]
    assert not list(s.ws.run_dir.glob(".jars-*"))


def test_an_interrupt_with_a_lost_file_says_so_and_keeps_the_originals(cfg, tmp_path, monkeypatch):
    def lose(ws, label):
        if label == "jars1":
            folder = ws.root / LIB
            folder.parent.mkdir(parents=True, exist_ok=True)
            folder.write_text("in the way")                       # nothing can be put back into this folder
            raise KeyboardInterrupt
    s = setup(cfg, tmp_path, monkeypatch, on_build=lose)
    with pytest.raises(KeyboardInterrupt):
        s.orch.run()
    rec = json.loads((s.ws.run_dir / "logs/removed-jars.json").read_text())
    assert rec["state"] == "not-restored" and rec["not_restored"] == [FILE_B, FILE_A] and rec["kept"] == []
    assert len([p for p in next(s.ws.run_dir.glob(".jars-*")).rglob("*.jar")]) == 2


def test_an_interrupt_before_anything_changed_is_recorded_as_skipped(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch)

    def stop(*_a, **_k):
        raise KeyboardInterrupt
    monkeypatch.setattr(deptree, "dependency_tree_status", stop)
    with pytest.raises(KeyboardInterrupt):
        s.orch.run()
    rec = json.loads((s.ws.run_dir / "logs/removed-jars.json").read_text())
    assert rec["state"] == "skipped" and {k["why"] for k in rec["kept"]} == {"not-tried"}
    assert_all_back(s)


def test_the_journal_names_the_files_before_the_first_build(cfg, tmp_path, monkeypatch):
    seen = []
    s = setup(cfg, tmp_path, monkeypatch, on_build=lambda ws, label: seen.extend(
        e for e in journal_events(ws) if label == "jars1" and e["event"].startswith("bundled_jars_cleanup")))
    s.orch.run()
    (e,) = seen
    assert e["event"] == "bundled_jars_cleanup_remove" and e["files"] == [FILE_B, FILE_A] and e["poms"] == ["pom.xml"]
    assert s.ws._git("cat-file", "-t", e["before"]).stdout.strip() == "commit" and e["store"].startswith(".jars-")


# ------------------------------------------------------------------------------------------------ other artifacts
def with_admin(s, monkeypatch, entries):
    """The artifacts of the build plus one more WAR: `entries()` = its jars now, path -> content."""
    from sbmig.analyze import packaged as pk
    real = pk.artifact_jars

    def jars(*a, **k):
        return [*real(*a, **k), pk.ArtifactJars("admin/target/admin.war", "admin", True, [
            pk.JarEntry(p, hashlib.sha256(d).hexdigest(), len(d)) for p, d in entries().items()])]
    monkeypatch.setattr(pk, "artifact_jars", jars)


def test_an_edit_that_changes_another_artifact_goes_back(cfg, tmp_path, monkeypatch, caplog):
    s = setup(cfg, tmp_path, monkeypatch)                         # another deployable follows the scope in the pom
    with_admin(s, monkeypatch, lambda: {} if "provided" in (s.ws.root / "pom.xml").read_text()
               else {"WEB-INF/lib/x.jar": b"x"})
    with caplog.at_level(logging.WARNING):
        report = s.orch.run()
    rec = report.removed_jars
    assert rec["state"] == "done" and [r["path"] for r in rec["removed"]] == [FILE_B]
    assert rec["kept"] == [{"path": FILE_A, "ga": A, "why": "not-confirmed"}] and labels(s) == ["jars1", "jars2"]
    assert "provided" in (s.ws.root / "pom.xml").read_text()
    assert any("admin/target/admin.war" in r.getMessage() for r in caplog.records)


def test_a_file_another_artifact_copied_goes_back(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch)
    write(s.ws.root / "pom.xml", pom("app", dep(A) + dep(B)))     # no scope edit in this run
    write(s.ws.root / "admin/pom.xml", pom("admin"))              # a module whose unpackaged folder holds the same bytes
    write(s.ws.root / "admin/dev-lib/pub-csv-1.0.jar", jar_bytes(B))
    s.ws.commit("admin")
    with_admin(s, monkeypatch, lambda: {"WEB-INF/lib/pub-csv-1.0.jar": p.read_bytes()}
               if (p := s.ws.root / FILE_B).is_file() else {})
    report = s.orch.run()
    rec = report.removed_jars
    assert [r["path"] for r in rec["removed"]] == [FILE_A] and (s.ws.root / FILE_B).is_file()
    assert {"path": FILE_B, "ga": B, "why": "not-confirmed"} in rec["kept"] and labels(s) == ["jars1", "jars2"]


def test_a_zip_that_loses_a_jar_puts_the_files_back(cfg, tmp_path, monkeypatch):
    """The guard is about every archive of the build, not only the deployable ones."""
    from sbmig.analyze import packaged as pk
    s = setup(cfg, tmp_path, monkeypatch)
    real = pk.artifact_jars

    def jars(*a, **k):                                             # a ZIP whose content follows a file of the project
        held = [pk.JarEntry("lib/x.jar", "0" * 64, 1)] if (s.ws.root / FILE_B).is_file() else []
        return [*real(*a, **k), pk.ArtifactJars("target/tools.zip", "", False, held)]
    monkeypatch.setattr(pk, "artifact_jars", jars)
    report = s.orch.run()
    # the loss cannot be tied to one file: the scope edit goes back first, then everything
    assert report.removed_jars["state"] == "unconfirmed" and report.removed_jars["removed"] == []
    assert_all_back(s)
    assert_verdict_kept(s, report)


def test_a_file_the_build_packs_somewhere_else_costs_no_build(cfg, tmp_path, monkeypatch):
    s = setup(cfg, tmp_path, monkeypatch)
    agent = "src/main/webapp/WEB-INF/agent/pub-csv-1.0.jar"
    write(s.ws.root / agent, (s.ws.root / FILE_B).read_bytes())
    for f in (FILE_A, FILE_B):
        (s.ws.root / f).unlink()
    s.ws.commit("agent")
    report = s.orch.run()
    assert report.removed_jars["state"] == "nothing" and labels(s) == [] and (s.ws.root / agent).is_file()
    assert report.removed_jars["kept"] == [{"path": agent, "ga": B, "why": "packaged-elsewhere"}]


def test_a_failed_build_is_named_in_the_log_with_its_first_error(cfg, tmp_path, monkeypatch, caplog):
    s = setup(cfg, tmp_path, monkeypatch, fail=["jars1"])
    log_file = tmp_path / "007-build-jars1.log"
    log_file.write_text("[INFO] x\n[ERROR] Failed to execute goal org.example:made-up-plugin:1:run: it broke\n")
    real = step._Step._build

    def build(self, label):
        ok, results = real(self, label)
        return ok, [x.model_copy(update={"log_path": str(log_file)}) for x in results]
    monkeypatch.setattr(step._Step, "_build", build)
    with caplog.at_level(logging.WARNING):
        s.orch.run()
    lines = [r.getMessage() for r in caplog.records if "the build failed without the jar files" in r.getMessage()]
    assert len(lines) == 1 and "007-build-jars1.log" in lines[0] and "it broke" in lines[0]
    assert str(tmp_path) not in lines[0]


# ------------------------------------------------------------------------------------------------ S9: earlier lines
def _lines(removed: list[str], tree: list[str], followups: list[str], left: list[str], loop: list[str]):
    res = SimpleNamespace(webinf_left=[(left, "w")])
    report = SimpleNamespace(manual_followups=followups, conversion=None)
    orch = SimpleNamespace(ws=SimpleNamespace(glob=lambda _p: tree), _restructure_results=[res],
                           loop=SimpleNamespace(followups=loop))
    step.drop_lines(orch, report, [{"path": p} for p in removed])
    return report.manual_followups, orch.loop.followups


def test_lines_about_a_removed_file_go_or_no_longer_name_it():
    left = [f"w/WEB-INF/lib/{n}.jar" for n in ("a", "b")]
    lines = ["keep me", unused_jar_followup("a.jar"), unused_jar_followup("b.jar"), webinf_left_followup(left, "w")]
    got, loop = _lines([left[0]], [left[1]], list(lines), left, [unused_jar_followup("a.jar"), "other"])
    assert got == ["keep me", unused_jar_followup("b.jar"), webinf_left_followup([left[1]], "w")] and loop == ["other"]
    got, _ = _lines(left, [], list(lines), left, [])
    assert got == ["keep me"]


def test_a_kept_file_of_the_same_name_keeps_its_line():
    line = unused_jar_followup("a.jar")
    assert _lines(["x/a.jar"], ["y/a.jar"], [line], [], [])[0] == [line]


def test_the_copied_jars_of_a_conversion_no_longer_name_a_removed_one():
    conv = SimpleNamespace(carried_jars=["app-boot/lib/a.jar", "app-boot/lib/b.jar"], carried={"jars": 2})
    orch = SimpleNamespace(ws=SimpleNamespace(glob=lambda _p: []), loop=None)
    step.drop_lines(orch, SimpleNamespace(manual_followups=[], conversion=conv), [{"path": "app-boot/lib/a.jar"}])
    assert conv.carried_jars == ["app-boot/lib/b.jar"] and conv.carried == {"jars": 1}


def test_the_normalisation_does_not_call_a_removed_jar_missing():
    from sbmig.core.models import LayoutNormalization

    def line(removed):
        rec = LayoutNormalization(state="normalized", module="APP/WEB", moved=[
            {"source": "DEV/lib/a.jar", "target": "APP/WEB/" + LIB + "a.jar", "source_root": "DEV/lib", "tail": "a.jar"},
            {"source": "DEV/x.txt", "target": "APP/WEB/x.txt", "source_root": "DEV", "tail": "x.txt"}])
        report = SimpleNamespace(manual_followups=[], upgrade=None)
        orch = SimpleNamespace(_normalization=rec, _removed_jar_paths=removed)
        normalize_step.finalize_lines(orch, report, {"APP/WEB/x.txt": "DEV/x.txt"})
        return report.manual_followups[0]
    assert "are not in the result" in line(set())
    assert "are not in the result" not in line({"DEV/lib/a.jar"})
    assert "replaced by the framework upgrade" not in line({"DEV/lib/a.jar"})
    clause = ("; 1 of them were jar files removed after the final build because the build takes the same libraries from "
              "the repository")
    assert line({"DEV/lib/a.jar"}).endswith(clause) and clause not in line(set())


def test_a_line_about_a_restored_scope_does_not_name_a_library_whose_scope_was_edited():
    from sbmig.restructure.scope_restore import SCOPE_NOTE_PREFIX, scope_note
    csv, api = "org.example.pub:pub-csv", "org.example.pub:pub-api"

    def item(ga, pom_):
        return f"{ga}: compile → provided (as-is scope, {pom_})"

    def entry(ga, pom_):
        return SimpleNamespace(file=pom_, message=f"scope restored: provided (as-is): {ga} (was compile)")
    pr = SimpleNamespace(notes=["other", scope_note([item(csv, "web/pom.xml"), item(csv, "admin/pom.xml"),
                                                     item(api, "web/pom.xml")]),
                                "transform: " + scope_note([item(csv, "web/pom.xml")])])
    entries = [entry(csv, "web/pom.xml"), entry(csv, "admin/pom.xml"), entry(api, "web/pom.xml")]
    orch = SimpleNamespace(errors=SimpleNamespace(_target=SimpleNamespace(entries=entries)))
    step.drop_scope_lines(orch, SimpleNamespace(phases=[pr]), {(csv, "web/pom.xml")})
    # admin's own scope is still provided: its line stays true
    assert pr.notes == ["other", SCOPE_NOTE_PREFIX + item(csv, "admin/pom.xml") + "; " + item(api, "web/pom.xml")]
    assert [(e.file, e.message.split()[4]) for e in entries] == [("admin/pom.xml", csv), ("web/pom.xml", api)]


def test_the_packaging_check_accounts_for_a_removed_jar(cfg, tmp_path, monkeypatch):
    from sbmig.analyze import packaged as pk
    seen = []
    real = pk.compare
    monkeypatch.setattr(pk, "compare", lambda *a, **k: (seen.append(k["replaced_files"]), real(*a, **k))[1])
    s = setup(cfg, tmp_path, monkeypatch)
    inner = s.orch._packaging_compare

    def with_listing(report):
        from sbmig.core.models import PackagingCheck
        s.orch._packaging = PackagingCheck(state="ok", mode="on")
        s.orch._packaging_asis = {"entries": [{"kind": "resource", "path": "pub-text-1.0.jar", "source": FILE_A,
                                               "artifact": "app.war", "module": "", "sha256": "0"}]}
        inner(report)
    monkeypatch.setattr(s.orch, "_packaging_compare", with_listing)
    report = s.orch.run()
    assert {FILE_A, FILE_B} <= seen[0] and report.packaging.missing == []


def test_the_restructure_hands_over_what_its_line_names(monkeypatch):
    from sbmig.core.interfaces import RestructureResult
    res = RestructureResult(ok=True, webinf_left=[(["w/a.jar"], "w")])
    assert res.webinf_left == [(["w/a.jar"], "w")] and "webinf_left" not in res.model_dump()
