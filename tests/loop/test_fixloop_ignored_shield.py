"""The fix loop puts back a file the project's `.gitignore` hides when it rolls a try back.

The loop takes `Workspace.shield_ignored()` before its first try. A failed try that edited (or deleted) an
ignored settings file and reported it is committed with `git add -f` and reverted; without the shield the revert
deleted the file from the project folder and from the delivered ZIP. Real git, the real `BuildFixLoop`, the
repository's fake build runner, fake LLM and in-process script runner."""
from __future__ import annotations

import json
import zipfile

from sbmig.core.models import Phase
from sbmig.core.workspace import Workspace
from sbmig.loop import BuildFixLoop, LoopBudget
from sbmig.triage import Triager

from .fakes import FakeBuildRunner, FakeFixer, FakeKB, FakeScriptRunner, script
from .test_v21l_versions import FOO, _pom, _profile, pom_build

LOCAL = "src/main/resources/application-local.yml"
ORIG = b"spring:\n  datasource:\n    password: local-only\n"
STILL_BROKEN = f"p.write({FOO!r}, 'class Foo {{ broken again }}\\n')"
FIXED = script(f"p.write({FOO!r}, 'class Foo {{ ok }}\\n')")


def make_ws(tmp_path) -> Workspace:
    src = tmp_path / "src" / "demo"
    for rel, data in {"pom.xml": _pom([]).encode(), FOO: b"class Foo { broken }\n",
                      ".gitignore": b"application-local.yml\n", LOCAL: ORIG}.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-run")
    ws.git_init()
    return ws


def run_loop(cfg, ws, scripts, **kw):
    loop = BuildFixLoop(cfg, ws, FakeBuildRunner(ws, fn=pom_build(broken_file=FOO)), Triager(cfg),
                        FakeFixer(scripts=scripts), FakeKB(), _profile(), budget=LoopBudget.from_config(cfg),
                        script_runner=FakeScriptRunner(), **kw)
    return loop.run(Phase.VERIFY, "package", 4)


def journal(ws, name):
    return [e for e in (json.loads(x) for x in ws.journal_path.read_text(encoding="utf-8").splitlines())
            if e.get("event") == name]


def zipped(ws, rel):
    with zipfile.ZipFile(ws.zip_result()) as zf:
        name = f"{ws.root.name}/{rel}"
        return zf.read(name) if name in zf.namelist() else None


def test_a_failed_try_that_edited_an_ignored_file_leaves_it_byte_identical(cfg, tmp_path):
    ws = make_ws(tmp_path)
    failed = script(f"p.write({LOCAL!r}, 'resilience4j: {{}}\\n')\n{STILL_BROKEN}")
    pr = run_loop(cfg, ws, [failed, FIXED])
    assert pr.ok
    assert [a.outcome for a in pr.attempts] == ["no_change", "build_ok"]
    assert (ws.root / LOCAL).read_bytes() == ORIG
    assert zipped(ws, LOCAL) == ORIG                          # the delivered ZIP holds it
    assert LOCAL not in ws._git("ls-files").stdout            # the kept history never tracked it
    assert LOCAL not in ws.diff(ws.first_commit())            # nothing about it in changes.patch
    [sh] = journal(ws, "ignored_shield")
    assert sh["files"] == 1 and sh["left_out"] == 0
    assert any(LOCAL in e["paths"] for e in journal(ws, "ignored_restored"))


def test_a_failed_try_that_deleted_an_ignored_file_gets_it_back(cfg, tmp_path):
    ws = make_ws(tmp_path)
    failed = script(f"p.delete({LOCAL!r})\n{STILL_BROKEN}")
    pr = run_loop(cfg, ws, [failed, FIXED])
    assert pr.ok
    assert (ws.root / LOCAL).read_bytes() == ORIG
    assert zipped(ws, LOCAL) == ORIG


def test_a_try_rejected_before_its_commit_does_not_leave_its_edit(cfg, tmp_path):
    ws = make_ws(tmp_path)
    rejected = script(f"p.write({LOCAL!r}, 'edited by a rejected try\\n')\n{STILL_BROKEN}")
    calls: list[list[str]] = []

    def guard(w, pre, touched):
        calls.append(touched)
        return "rejected by the caller" if len(calls) == 1 else None
    pr = run_loop(cfg, ws, [rejected, FIXED], edit_guard=guard)
    assert pr.ok and pr.attempts[0].outcome == "apply_failed"
    assert (ws.root / LOCAL).read_bytes() == ORIG
    assert zipped(ws, LOCAL) == ORIG


def test_a_kept_edit_of_an_ignored_file_is_still_committed(cfg, tmp_path):
    ws = make_ws(tmp_path)
    kept = script(f"p.write({LOCAL!r}, 'migrated: true\\n')\np.write({FOO!r}, 'class Foo {{ ok }}\\n')")
    pr = run_loop(cfg, ws, [kept])
    assert pr.ok and pr.attempts[0].outcome == "build_ok"
    assert (ws.root / LOCAL).read_text() == "migrated: true\n"
    assert LOCAL in ws.diff(ws.first_commit())                # changes.patch shows the kept edit
    assert zipped(ws, LOCAL) == b"migrated: true\n"


def test_a_rejected_try_that_edited_only_the_ignored_file_does_not_leave_its_edit(cfg, tmp_path):
    # git status never shows an ignored file: the tree is not dirty, the rejection must still put it back
    ws = make_ws(tmp_path)
    rejected = script(f"p.write({LOCAL!r}, 'edited by a rejected try\\n')")
    calls: list[list[str]] = []

    def guard(w, pre, touched):
        calls.append(touched)
        return "rejected by the caller" if len(calls) == 1 else None
    pr = run_loop(cfg, ws, [rejected, FIXED], edit_guard=guard)
    assert pr.ok and pr.attempts[0].outcome == "apply_failed"
    assert (ws.root / LOCAL).read_bytes() == ORIG
    assert zipped(ws, LOCAL) == ORIG


def test_a_guard_that_forbids_settings_files_sees_the_ignored_one(cfg, tmp_path):
    ws = make_ws(tmp_path)
    edit = script(f"p.write({LOCAL!r}, 'resilience4j: {{}}\\n')\np.write({FOO!r}, 'class Foo {{ ok }}\\n')")
    calls: list[list[str]] = []

    def no_settings(w, pre, touched):
        calls.append(list(touched))
        bad = [p for p in touched if p.rsplit("/", 1)[-1].startswith("application")]
        return f"settings files must not change ({', '.join(bad)})" if bad else None
    pr = run_loop(cfg, ws, [edit, FIXED], edit_guard=no_settings)
    assert pr.ok
    first = pr.attempts[0]
    assert first.outcome == "apply_failed" and not first.applied and first.commit is None
    assert f"settings files must not change ({LOCAL})" in first.apply_errors
    assert LOCAL in calls[0] and FOO in calls[0]
    assert LOCAL not in calls[1]                                # the second try did not touch it
    assert (ws.root / LOCAL).read_bytes() == ORIG
    assert LOCAL not in ws._git("ls-files").stdout              # never force-added
    assert zipped(ws, LOCAL) == ORIG


def test_a_failed_try_on_an_ignored_file_above_the_bound_keeps_it_and_tells_the_hand_over(cfg, tmp_path,
                                                                                        monkeypatch):
    import sbmig.core.workspace as wsmod
    monkeypatch.setattr(wsmod, "SHIELD_FILE_MAX", 1000)        # the real bound is 8 MiB; the rule is the same
    big = "src/main/resources/seed-local.sql"
    data = (b"insert into t values (1);\n" * 200)[:3000]
    ws = make_ws(tmp_path)
    (ws.root / ".gitignore").write_text((ws.root / ".gitignore").read_text() + "*-local.sql\n")
    ws.commit("ignore rule")
    (ws.root / big).write_bytes(data)
    failed = script(f"p.write({big!r}, 'truncated')\n{STILL_BROKEN}")
    loop = BuildFixLoop(cfg, ws, FakeBuildRunner(ws, fn=pom_build(broken_file=FOO)), Triager(cfg),
                        FakeFixer(scripts=[failed, FIXED]), FakeKB(), _profile(), budget=LoopBudget.from_config(cfg),
                        script_runner=FakeScriptRunner())
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert pr.ok and [a.outcome for a in pr.attempts] == ["no_change", "build_ok"]
    assert (ws.root / big).read_bytes() == b"truncated"       # not deleted; no copy of the original exists
    assert zipped(ws, big) == b"truncated"                     # the delivered ZIP holds the file
    [line] = [f for f in loop.followups if f.startswith("ignored file not restored:")]
    assert f"`{big}` (changed)" in line and "keeps no copy of ignored files above" in line
    assert "compare it with the original upload" in line
    assert journal(ws, "ignored_not_restored")[0]["paths"] == [big]


def test_a_failed_try_without_an_ignored_file_above_the_bound_adds_no_line(cfg, tmp_path):
    ws = make_ws(tmp_path)
    failed = script(f"p.write({LOCAL!r}, 'edited\\n')\n{STILL_BROKEN}")
    loop = BuildFixLoop(cfg, ws, FakeBuildRunner(ws, fn=pom_build(broken_file=FOO)), Triager(cfg),
                        FakeFixer(scripts=[failed, FIXED]), FakeKB(), _profile(), budget=LoopBudget.from_config(cfg),
                        script_runner=FakeScriptRunner())
    assert loop.run(Phase.VERIFY, "package", 4).ok
    assert not any(f.startswith("ignored file not restored:") for f in loop.followups)


BUNDLE = "src/main/resources/static/app.bundle.js"


def bundle_ws(tmp_path):
    ws = make_ws(tmp_path)
    (ws.root / ".gitignore").write_text((ws.root / ".gitignore").read_text() + "app.bundle.js\n")
    ws.commit("ignore rule")
    (ws.root / BUNDLE).parent.mkdir(parents=True, exist_ok=True)
    (ws.root / BUNDLE).write_bytes(b"uploaded bundle\n" * 200)
    return ws


def rebuilding(builds: list[int]):
    """Maven stand-in whose every build rewrites the ignored bundle (as a frontend plugin does)."""
    inner = pom_build(broken_file=FOO)

    def fn(ws, call):
        builds.append(1)
        (ws.root / BUNDLE).write_bytes(f"bundle of build {len(builds)}\n".encode() * (200 + len(builds)))
        return inner(ws, call)
    return fn


def test_a_build_that_rewrites_a_big_ignored_bundle_is_not_blamed_on_the_tries(cfg, tmp_path, monkeypatch):
    import sbmig.core.workspace as wsmod
    monkeypatch.setattr(wsmod, "SHIELD_FILE_MAX", 1000)        # the bundle is past the bound (no copy)
    ws = bundle_ws(tmp_path)
    builds: list[int] = []
    failed = script(STILL_BROKEN)                              # a failed try, then a kept one
    loop = BuildFixLoop(cfg, ws, FakeBuildRunner(ws, fn=rebuilding(builds)), Triager(cfg),
                        FakeFixer(scripts=[failed, FIXED]), FakeKB(), _profile(), budget=LoopBudget.from_config(cfg),
                        script_runner=FakeScriptRunner())
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert pr.ok and [a.outcome for a in pr.attempts] == ["no_change", "build_ok"] and len(builds) >= 3
    assert all(loop.ignored_touched_by(a) == ([], []) for a in pr.attempts)
    assert not any(f.startswith("ignored file not restored:") for f in loop.followups)
    assert journal(ws, "ignored_not_restored") == []
    assert loop.note_unrestorable_ignored() == []


def test_a_build_that_rewrites_a_shielded_bundle_is_not_seen_by_the_guard(cfg, tmp_path):
    ws = bundle_ws(tmp_path)                                   # within the bounds: shielded with a copy
    builds: list[int] = []
    calls: list[list[str]] = []

    def guard(w, pre, touched):
        calls.append(list(touched))
        return None
    failed = script(STILL_BROKEN)
    loop = BuildFixLoop(cfg, ws, FakeBuildRunner(ws, fn=rebuilding(builds)), Triager(cfg),
                        FakeFixer(scripts=[failed, FIXED]), FakeKB(), _profile(), budget=LoopBudget.from_config(cfg),
                        script_runner=FakeScriptRunner(), edit_guard=guard)
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert pr.ok and len(calls) == 2
    assert all(BUNDLE not in c for c in calls)
    assert all(FOO in c for c in calls)


def test_a_try_that_writes_the_big_bundle_is_still_found(cfg, tmp_path, monkeypatch):
    import sbmig.core.workspace as wsmod
    monkeypatch.setattr(wsmod, "SHIELD_FILE_MAX", 1000)
    ws = bundle_ws(tmp_path)
    builds: list[int] = []
    writes = script(f"p.write({BUNDLE!r}, 'written by the try')\n{STILL_BROKEN}")
    loop = BuildFixLoop(cfg, ws, FakeBuildRunner(ws, fn=rebuilding(builds)), Triager(cfg),
                        FakeFixer(scripts=[writes, FIXED]), FakeKB(), _profile(), budget=LoopBudget.from_config(cfg),
                        script_runner=FakeScriptRunner())
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert pr.ok
    assert loop.ignored_touched_by(pr.attempts[0]) == ([], [BUNDLE])
    assert any(f.startswith(f"ignored file not restored: `{BUNDLE}`") for f in loop.followups)
    assert journal(ws, "ignored_not_restored")[0]["paths"] == [BUNDLE]
