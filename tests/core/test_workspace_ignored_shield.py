"""A roll-back puts back the files the project's ignore rules hide (`Workspace.shield_ignored`).

An uploaded `.gitignore` can hide a file that exists in the upload (a local settings file, a generated source
folder the build compiles). The as-is snapshot does not hold it. A try that edits it and reports it commits it
with `git add -f`; `revert_to(pre)` then deletes it (tracked in the try, untracked at `pre`). `shield_ignored()`
remembers the bytes of those files at HEAD; `revert_to` / `discard_uncommitted` write them back when git does not
track the path at the target and the target is the shield base or a later commit. Real git repositories only."""
from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest

import sbmig.core.workspace as wsmod
from sbmig.core.workspace import SHIELD_DIR, Workspace

LOCAL = "src/main/resources/application-local.yml"
ORIG = b"spring:\n  datasource:\n    password: local-only\n"
FOO = "src/main/java/com/x/Foo.java"


def make(tmp_path: Path, files: dict[str, bytes | str], *, init: bool = True) -> Workspace:
    src = tmp_path / "src" / "demo"
    for rel, data in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data, str) else data)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-shield")
    if init:
        ws.git_init()
    return ws


def base_files(**extra: bytes | str) -> dict[str, bytes | str]:
    files: dict[str, bytes | str] = {"pom.xml": "<project/>\n", FOO: "class Foo {}\n",
                                     ".gitignore": "application-local.yml\n", LOCAL: ORIG}
    files.update(extra)
    return files


def events(ws: Workspace, name: str) -> list[dict]:
    return [e for e in (json.loads(x) for x in ws.journal_path.read_text(encoding="utf-8").splitlines())
            if e.get("event") == name]


def shielded(ws: Workspace) -> list[str]:
    return [e.rel for e in ws._shield.entries] if ws._shield else []


# ------------------------------------------------------------------------------------------------ the defect
def test_without_a_shield_a_reverted_try_deletes_the_ignored_file(tmp_path):
    ws = make(tmp_path, base_files())
    pre = ws.head()
    (ws.root / LOCAL).write_bytes(b"edited\n")
    ws.commit("try", paths=[LOCAL])
    ws.revert_to(pre)
    assert not (ws.root / LOCAL).exists()          # the shape the shield exists for


def test_edited_committed_then_reverted_is_put_back_byte_for_byte(tmp_path):
    ws = make(tmp_path, base_files())
    assert ws.shield_ignored() == 1
    pre = ws.head()
    (ws.root / LOCAL).write_bytes(b"edited\n")
    sha = ws.commit("try", paths=[LOCAL])
    assert sha != pre and LOCAL in ws._git("ls-files").stdout      # force-added as today
    ws.revert_to(pre)
    assert (ws.root / LOCAL).read_bytes() == ORIG
    [ev] = events(ws, "ignored_restored")
    assert ev["paths"] == [LOCAL]
    [sh] = events(ws, "ignored_shield")
    assert sh["files"] == 1 and sh["bytes"] == len(ORIG) and sh["left_out"] == 0


def test_rejected_before_commit_discard_puts_it_back(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    (ws.root / LOCAL).write_bytes(b"edited by a rejected try\n")
    (ws.root / FOO).write_text("class Foo { x }\n")
    assert ws.is_dirty()
    ws.discard_uncommitted()
    assert (ws.root / LOCAL).read_bytes() == ORIG
    assert (ws.root / FOO).read_text() == "class Foo {}\n"


def test_deleted_by_a_script_is_put_back(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    pre = ws.head()
    (ws.root / LOCAL).unlink()
    (ws.root / FOO).write_text("class Foo { x }\n")
    ws.commit("try", paths=[LOCAL, FOO])
    ws.revert_to(pre)
    assert (ws.root / LOCAL).read_bytes() == ORIG


def test_kept_try_is_gits_then_older_targets_get_the_remembered_bytes(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    base = ws.head()
    (ws.root / LOCAL).write_bytes(b"kept edit\n")
    kept = ws.commit("kept try", paths=[LOCAL])
    (ws.root / LOCAL).write_bytes(b"second, failed edit\n")
    ws.commit("failed try", paths=[LOCAL])
    ws.revert_to(kept)                              # tracked at the target: git's
    assert (ws.root / LOCAL).read_bytes() == b"kept edit\n"
    assert events(ws, "ignored_restored") == []
    ws.revert_to(base)                              # untracked at the target: the remembered bytes
    assert (ws.root / LOCAL).read_bytes() == ORIG


def test_a_revert_older_than_the_shield_base_restores_nothing(tmp_path):
    ws = make(tmp_path, base_files())
    older = ws.head()
    (ws.root / FOO).write_text("class Foo { later }\n")
    ws.commit("later")
    ws.shield_ignored()
    (ws.root / LOCAL).unlink()
    ws.revert_to(older)
    assert not (ws.root / LOCAL).exists()
    assert events(ws, "ignored_restored") == []


def test_an_unchanged_file_is_not_rewritten_and_nothing_is_journaled(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    pre = ws.head()
    (ws.root / FOO).write_text("class Foo { x }\n")
    ws.commit("try")
    before = os.stat(ws.root / LOCAL).st_mtime_ns
    ws.revert_to(pre)
    assert os.stat(ws.root / LOCAL).st_mtime_ns == before
    assert events(ws, "ignored_restored") == []


def test_same_size_different_bytes_is_put_back(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    (ws.root / LOCAL).write_bytes(ORIG.replace(b"local", b"LOCAL"))
    ws.discard_uncommitted()
    assert (ws.root / LOCAL).read_bytes() == ORIG


def test_the_file_mode_is_kept(tmp_path):
    ws = make(tmp_path, base_files(**{"run-local.sh": "#!/bin/sh\necho hi\n",
                                      ".gitignore": "application-local.yml\nrun-local.sh\n"}))
    os.chmod(ws.root / "run-local.sh", 0o755)
    assert ws.shield_ignored() == 2
    pre = ws.head()
    (ws.root / "run-local.sh").unlink()
    ws.commit("try", paths=["run-local.sh"])
    ws.revert_to(pre)
    assert stat.S_IMODE(os.stat(ws.root / "run-local.sh").st_mode) == 0o755


def test_parent_folders_are_created(tmp_path):
    deep = "config/local/deep/secret.properties"
    ws = make(tmp_path, base_files(**{deep: "k=v\n", ".gitignore": "config/local/\n"}))
    assert shielded(ws) == [] and ws.shield_ignored() == 1
    pre = ws.head()
    import shutil
    shutil.rmtree(ws.root / "config")
    ws.commit("try", paths=["config"])
    ws.revert_to(pre)
    assert (ws.root / deep).read_text() == "k=v\n"


# ------------------------------------------------------------------------------------------------ what is shielded
def test_nested_gitignore_and_ignored_folders_are_shielded(tmp_path):
    ws = make(tmp_path, base_files(**{
        "module-a/.gitignore": "local.properties\n", "module-a/local.properties": "a=1\n",
        "secrets/one.txt": "1\n", "secrets/sub/two.txt": "2\n", ".gitignore": "application-local.yml\nsecrets/\n"}))
    assert ws.shield_ignored() == 4
    assert sorted(shielded(ws)) == sorted([LOCAL, "module-a/local.properties", "secrets/one.txt",
                                           "secrets/sub/two.txt"])


def test_info_exclude_global_and_sbmig_rules_are_not_the_projects(tmp_path):
    ws = make(tmp_path, base_files())
    # build products the workspace set aside, sbmig's own root lines (generated sources, *.class, .sbmig/)
    (ws.root / "lib").mkdir()
    (ws.root / "lib" / "copied.txt").write_text("from the build\n")
    ws.restore_build_byproducts(set())
    assert "/lib/copied.txt" in (ws.root / ".git" / "info" / "exclude").read_text()
    (ws.root / "src/main/generated/com").mkdir(parents=True)
    (ws.root / "src/main/generated/com/G.java").write_text("class G {}\n")
    (ws.root / "src/main/java/com/x/Stray.class").write_bytes(b"\xca\xfe")
    (ws.root / ".sbmig").mkdir()
    (ws.root / ".sbmig" / "state.json").write_text("{}\n")
    assert ws.shield_ignored() == 1
    assert shielded(ws) == [LOCAL]


def test_build_output_folders_are_not_shielded_but_a_source_package_named_build_is(tmp_path):
    ws = make(tmp_path, base_files(**{
        ".gitignore": "application-local.yml\nbuild/\nnode_modules/\n.gradle/\n*.log\n",
        "build/out.txt": "o\n", "web/node_modules/x/index.js": "x\n", ".gradle/cache.bin": "c\n",
        "target/app.log": "log\n", "module/build/app.log": "log\n",
        "src/main/java/com/x/build/Config.java": "class Config {}\n"}))
    assert sorted(shielded(ws) if ws.shield_ignored() else []) == sorted(
        [LOCAL, "src/main/java/com/x/build/Config.java"])


def test_a_link_is_never_shielded(tmp_path):
    ws = make(tmp_path, base_files(**{".gitignore": "application-local.yml\n*.lnk\n"}))
    os.symlink(LOCAL, ws.root / "settings.lnk")
    (ws.root / "linked-dir").mkdir()
    os.symlink(ws.root / "src", ws.root / "linked-dir" / "src.lnk")
    assert ws.shield_ignored() == 1 and shielded(ws) == [LOCAL]
    pre = ws.head()
    os.unlink(ws.root / "settings.lnk")
    ws.revert_to(pre)
    assert not (ws.root / "settings.lnk").exists() and not (ws.root / "settings.lnk").is_symlink()


def test_a_link_in_place_of_a_shielded_file_is_replaced_by_the_file(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    (ws.root / LOCAL).unlink()
    os.symlink(ws.root / FOO, ws.root / LOCAL)
    ws.discard_uncommitted()
    assert not (ws.root / LOCAL).is_symlink() and (ws.root / LOCAL).read_bytes() == ORIG
    assert (ws.root / FOO).read_text() == "class Foo {}\n"


def test_odd_names_spaces_brackets_non_ascii(tmp_path):
    names = ["conf/my local [dev].yml", "conf/설정 파일.properties", "conf/café-ü.txt"]
    ws = make(tmp_path, base_files(**{n: f"{i}\n" for i, n in enumerate(names)},
                                   **{".gitignore": "application-local.yml\nconf/*\n"}))
    assert ws.shield_ignored() == 4
    pre = ws.head()
    for n in names:
        (ws.root / n).write_text("edited\n")
    ws.commit("try", paths=names)
    assert all(n in ws._git("ls-files").stdout for n in names)
    ws.revert_to(pre)
    assert [(ws.root / n).read_text() for n in names] == ["0\n", "1\n", "2\n"]
    assert sorted(events(ws, "ignored_restored")[0]["paths"]) == sorted(names)


# ------------------------------------------------------------------------------------------------ bounds
def test_a_file_over_the_per_file_bound_is_left_out_and_counted(tmp_path, caplog):
    big = b"x" * (wsmod.SHIELD_FILE_MAX + 1)
    ws = make(tmp_path, base_files(**{"dump.bin": big, ".gitignore": "application-local.yml\n*.bin\n"}))
    with caplog.at_level("WARNING", logger="sbmig.core.workspace"):
        assert ws.shield_ignored() == 1
    [ev] = events(ws, "ignored_shield")
    assert ev == {**ev, "files": 1, "bytes": len(ORIG), "left_out": 1}
    assert sum("left out of the roll-back shield" in r.getMessage() for r in caplog.records) == 1


def test_the_file_count_and_total_bounds(tmp_path, monkeypatch):
    files = {f"local/f{i}.txt": "abcd\n" for i in range(6)}
    ws = make(tmp_path, base_files(**files, **{".gitignore": "application-local.yml\nlocal/\n"}))
    monkeypatch.setattr(wsmod, "SHIELD_FILES_MAX", 3)
    assert ws.shield_ignored() == 3
    assert events(ws, "ignored_shield")[-1]["left_out"] == 4
    monkeypatch.setattr(wsmod, "SHIELD_FILES_MAX", 100)
    monkeypatch.setattr(wsmod, "SHIELD_BYTES_MAX", 12)
    assert ws.shield_ignored() == 2                 # two 5-byte files; the rest would pass 12 bytes
    assert events(ws, "ignored_shield")[-1]["left_out"] == 5
    assert events(ws, "ignored_shield")[-1]["bytes"] == 10


def test_the_scan_bound_cuts_a_huge_ignored_folder(tmp_path, monkeypatch):
    files = {f"cache/f{i:03d}.txt": "c\n" for i in range(40)}
    ws = make(tmp_path, base_files(**files, **{".gitignore": "application-local.yml\ncache/\n"}))
    monkeypatch.setattr(wsmod, "SHIELD_SCAN_MAX", 10)
    n = ws.shield_ignored()
    assert 0 < n < 41
    assert events(ws, "ignored_shield")[-1].get("listing_cut") is True


# ------------------------------------------------------------------------------------------------ edges
def test_a_project_without_gitignore_shields_nothing_and_journals_nothing(tmp_path):
    files = base_files()
    del files[".gitignore"]
    ws = make(tmp_path, files)
    (ws.root / "target").mkdir()
    (ws.root / "target" / "x.class").write_bytes(b"\xca\xfe")
    assert ws.shield_ignored() == 0 and ws._shield is None
    assert events(ws, "ignored_shield") == []
    ws.revert_to(ws.head())                          # no shield: nothing to do


def test_a_workspace_that_is_not_a_git_repository_yet(tmp_path):
    ws = make(tmp_path, base_files(), init=False)
    assert not (ws.root / ".git").exists()
    assert ws.shield_ignored() == 0
    assert not (ws.root / ".git").exists()


def test_taking_it_again_replaces_the_earlier_one(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    (ws.root / LOCAL).write_bytes(b"second state\n")
    assert ws.shield_ignored() == 1
    store = ws.run_dir / SHIELD_DIR
    assert sorted(p.name for p in store.iterdir()) == ["00000"]
    (ws.root / LOCAL).unlink()
    ws.discard_uncommitted()
    assert (ws.root / LOCAL).read_bytes() == b"second state\n"


def test_copies_live_in_the_run_directory_not_in_the_project(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    store = ws.run_dir / SHIELD_DIR
    assert [p.read_bytes() for p in store.iterdir()] == [ORIG]
    assert not any(SHIELD_DIR in p.parts for p in ws.root.rglob("*"))
    assert not ws.is_dirty()


def test_a_failure_while_putting_back_is_a_warning_not_an_exception(tmp_path, monkeypatch, caplog):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    (ws.root / LOCAL).unlink()

    def boom(self, e):
        raise RuntimeError("disk gone")
    monkeypatch.setattr(Workspace, "_put_back", boom)
    with caplog.at_level("WARNING", logger="sbmig.core.workspace"):
        ws.discard_uncommitted()
    assert any("not checked after the roll-back" in r.getMessage() for r in caplog.records)


def test_a_folder_at_the_path_now_is_left_alone_with_a_warning(tmp_path, caplog):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    (ws.root / LOCAL).unlink()
    (ws.root / LOCAL).mkdir()
    (ws.root / LOCAL / "inner.txt").write_text("x\n")
    ws.commit("layout", paths=[LOCAL])
    with caplog.at_level("WARNING", logger="sbmig.core.workspace"):
        ws.discard_uncommitted()
    assert (ws.root / LOCAL).is_dir()
    assert events(ws, "ignored_restored") == []


def test_shield_never_raises(tmp_path, monkeypatch):
    ws = make(tmp_path, base_files())

    def boom(self):
        raise OSError("no listing")
    monkeypatch.setattr(Workspace, "_ignored_candidates", boom)
    assert ws.shield_ignored() == 0 and ws._shield is None


@pytest.mark.parametrize("n", [50_000])
def test_listing_cost_with_a_large_ignored_folder(tmp_path, n):
    """An ignored folder is one entry of the listing: git does not descend into a build folder."""
    ws = make(tmp_path, base_files(**{".gitignore": "application-local.yml\nbuild/\n"}))
    d = ws.root / "build" / "classes"
    for i in range(0, n, 1000):
        sub = d / f"d{i // 1000}"
        sub.mkdir(parents=True)
        for j in range(1000):
            (sub / f"f{j}.class").write_bytes(b"")
    import time
    t = time.monotonic()
    assert ws.shield_ignored() == 1
    assert time.monotonic() - t < 5.0


# ------------------------------------------------------------------------------------------------ restore_ignored / the try window
def test_restore_ignored_puts_back_an_edit_git_does_not_see(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    (ws.root / LOCAL).write_bytes(b"edited, invisible to git\n")
    assert not ws.is_dirty()
    assert ws.restore_ignored() == [LOCAL]
    assert (ws.root / LOCAL).read_bytes() == ORIG
    assert ws.restore_ignored() == []                # nothing left to put back


def test_restore_ignored_without_a_shield_is_empty(tmp_path):
    ws = make(tmp_path, base_files())
    assert ws.restore_ignored() == []


def test_restore_ignored_leaves_a_file_head_tracks_to_git(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    (ws.root / LOCAL).write_bytes(b"kept edit\n")
    ws.commit("kept", paths=[LOCAL])
    assert ws.restore_ignored() == []
    assert (ws.root / LOCAL).read_bytes() == b"kept edit\n"


def test_mark_sees_edited_missing_and_link_but_not_a_same_bytes_rewrite(tmp_path):
    ws = make(tmp_path, base_files(**{"local/a.txt": "a\n", "local/b.txt": "b\n", "local/c.txt": "c\n",
                                      ".gitignore": "application-local.yml\nlocal/\n"}))
    assert ws.shield_touched_since_mark() == ([], [])          # no shield, no mark
    ws.shield_ignored()
    assert ws.shield_touched_since_mark() == ([], [])          # no mark yet
    ws.shield_mark()
    (ws.root / LOCAL).write_bytes(b"edited\n")
    (ws.root / "local/a.txt").unlink()
    os.symlink(ws.root / FOO, ws.root / "local/b.txt.tmp")
    os.replace(ws.root / "local/b.txt.tmp", ws.root / "local/b.txt")    # a link in place of the file
    restorable, unrestorable = ws.shield_touched_since_mark()
    assert sorted(restorable) == sorted([LOCAL, "local/a.txt", "local/b.txt"]) and unrestorable == []


def test_mark_sees_a_same_size_rewrite_within_the_mtime_resolution(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    p = ws.root / LOCAL
    st = os.stat(p)
    os.utime(p, ns=(st.st_atime_ns, time.time_ns()))           # changed just now: racy
    ws.shield_mark()
    st = os.stat(p)
    p.write_bytes(ORIG.replace(b"local", b"LOCAL"))             # same size
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))            # same mtime, as a coarse file system would show
    assert ws.shield_touched_since_mark() == ([LOCAL], [])


def test_what_changes_outside_the_window_is_not_the_trys(tmp_path):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    (ws.root / LOCAL).write_bytes(b"rewritten by a build\n")     # before the mark: not the try's
    ws.shield_mark()
    assert ws.shield_touched_since_mark() == ([], [])


def test_touched_since_mark_never_raises(tmp_path, monkeypatch):
    ws = make(tmp_path, base_files())
    ws.shield_ignored()
    ws.shield_mark()

    def boom(p):
        raise RuntimeError("stat gone")
    monkeypatch.setattr(wsmod, "_lstat", boom)
    assert ws.shield_touched_since_mark() == ([], [])
    ws.shield_mark()                                             # fails quietly too


def test_the_since_the_shield_functions_are_gone(tmp_path):
    ws = make(tmp_path, base_files())
    assert not hasattr(ws, "shield_changed") and not hasattr(ws, "shield_unrestorable_changed")


@pytest.mark.parametrize("n", [50_000])
def test_mark_cost_at_the_listing_bound(tmp_path, monkeypatch, n):
    """2,000 shielded files and the rest left out (50,000 paths): a mark plus a comparison stays cheap."""
    files = {f"local/f{i:05d}.txt": "x" for i in range(n)}
    ws = make(tmp_path, base_files(**files, **{".gitignore": "application-local.yml\nlocal/\n"}))
    ws.shield_ignored()
    assert len(ws._shield.entries) == wsmod.SHIELD_FILES_MAX
    assert len(ws._shield.entries) + len(ws._shield.left_out) >= n - 10
    t = time.monotonic()
    ws.shield_mark()
    assert ws.shield_touched_since_mark() == ([], [])
    assert time.monotonic() - t < 10.0


# ------------------------------------------------------------------------------------------------ above the bounds
BIG = "src/main/resources/seed-local.sql"


def big_ws(tmp_path, monkeypatch, size=3000):
    """An ignored file above a small per-file bound (the real bound is 8 MiB; the rule is the same)."""
    monkeypatch.setattr(wsmod, "SHIELD_FILE_MAX", 1000)
    data = (b"insert into t values (1);\n" * (size // 26 + 1))[:size]
    ws = make(tmp_path, base_files(**{BIG: data, ".gitignore": "application-local.yml\n*-local.sql\n"}))
    assert ws.shield_ignored() == 1                  # application-local.yml only
    assert events(ws, "ignored_shield")[-1]["left_out"] == 1
    return ws, data


def as_a_try(ws, write):
    """Apply `write` inside the try window, as the fix loop does; return what the window saw."""
    ws.shield_mark()
    write()
    return ws.shield_touched_since_mark()


def test_the_bounds_are_8_mib_per_file_and_256_mib_together():
    assert (wsmod.SHIELD_FILE_MAX, wsmod.SHIELD_BYTES_MAX, wsmod.SHIELD_FILES_MAX) == (8 * 2**20, 256 * 2**20, 2000)


def test_build_output_folders_anywhere_and_target_build_only_before_src():
    from sbmig.core.workspace import _under_build_dir
    assert _under_build_dir("src/main/webapp/node_modules/x/index.js")
    assert _under_build_dir("src/main/frontend/.gradle/cache.bin")
    assert not _under_build_dir("src/main/java/com/x/build/Config.java")
    assert not _under_build_dir("src/main/java/com/x/target/T.java")
    assert _under_build_dir("module/target/app.log") and _under_build_dir("build/out.txt")


def test_a_2_mib_ignored_file_is_now_shielded_and_put_back(tmp_path):
    data = (b"insert into t values (1);\n" * 90000)[: 2 * 1024 * 1024]
    ws = make(tmp_path, base_files(**{BIG: data, ".gitignore": "application-local.yml\n*-local.sql\n"}))
    assert ws.shield_ignored() == 2
    pre = ws.head()
    (ws.root / BIG).write_bytes(b"truncated")
    ws.commit("try", paths=[BIG])
    ws.revert_to(pre)
    assert (ws.root / BIG).read_bytes() == data


def test_written_then_failed_above_the_bound_is_kept_not_deleted_and_loud(tmp_path, monkeypatch, caplog):
    ws, data = big_ws(tmp_path, monkeypatch)
    pre = ws.head()
    assert as_a_try(ws, lambda: (ws.root / BIG).write_bytes(b"truncated")) == ([], [BIG])
    ws.commit("try", paths=[BIG])
    assert BIG in ws._git("ls-files").stdout        # force-added by the try, as today
    with caplog.at_level("WARNING", logger="sbmig.core.workspace"):
        ws.revert_to(pre)
    assert (ws.root / BIG).read_bytes() == b"truncated"           # not deleted: the try's bytes, no copy exists
    assert BIG not in ws._git("ls-files").stdout                  # untracked again, the tree is at `pre`
    assert not ws.is_dirty()
    assert ws.shield_not_restored([BIG]) == [BIG]
    [ev] = events(ws, "ignored_not_restored")
    assert ev["paths"] == [BIG] and ev["missing"] == []
    assert sum("could not put back" in r.getMessage() and BIG in r.getMessage() for r in caplog.records) == 1


def test_deleted_by_a_script_above_the_bound_stays_deleted_and_the_event_says_so(tmp_path, monkeypatch):
    ws, _data = big_ws(tmp_path, monkeypatch)
    pre = ws.head()
    as_a_try(ws, lambda: ((ws.root / BIG).unlink(), (ws.root / FOO).write_text("class Foo { x }\n")))
    ws.commit("try", paths=[BIG, FOO])
    ws.revert_to(pre)
    assert not (ws.root / BIG).exists()
    [ev] = events(ws, "ignored_not_restored")
    assert ev["paths"] == [BIG] and ev["missing"] == [BIG]


def test_a_kept_try_above_the_bound_reports_nothing(tmp_path, monkeypatch):
    ws, _data = big_ws(tmp_path, monkeypatch)
    as_a_try(ws, lambda: (ws.root / BIG).write_bytes(b"kept edit"))
    ws.commit("kept try", paths=[BIG])
    assert ws.shield_not_restored([BIG]) == []                    # tracked from this commit on: git's
    assert events(ws, "ignored_not_restored") == []


def test_a_kept_try_reverted_further_back_keeps_the_kept_bytes(tmp_path, monkeypatch):
    ws, _data = big_ws(tmp_path, monkeypatch)
    base = ws.head()
    as_a_try(ws, lambda: (ws.root / BIG).write_bytes(b"kept edit"))
    ws.commit("kept try", paths=[BIG])
    ws.revert_to(base)
    assert (ws.root / BIG).read_bytes() == b"kept edit"
    assert events(ws, "ignored_not_restored")[0]["paths"] == [BIG]


def test_an_untouched_file_above_the_bound_reports_nothing(tmp_path, monkeypatch):
    ws, data = big_ws(tmp_path, monkeypatch)
    pre = ws.head()
    as_a_try(ws, lambda: (ws.root / FOO).write_text("class Foo { x }\n"))
    ws.commit("try")
    ws.revert_to(pre)
    assert (ws.root / BIG).read_bytes() == data
    assert events(ws, "ignored_not_restored") == []


def test_a_build_that_rewrites_a_big_ignored_file_between_tries_is_not_reported(tmp_path, monkeypatch):
    ws, _data = big_ws(tmp_path, monkeypatch)
    pre = ws.head()
    assert as_a_try(ws, lambda: (ws.root / FOO).write_text("class Foo { x }\n")) == ([], [])
    ws.commit("try")
    (ws.root / BIG).write_bytes(b"rebuilt bundle " * 300)         # the build, after the window
    ws.revert_to(pre)
    assert events(ws, "ignored_not_restored") == []
    assert ws.shield_not_restored([]) == []


def test_a_rejected_edit_above_the_bound_is_reported_once(tmp_path, monkeypatch):
    ws, _data = big_ws(tmp_path, monkeypatch)
    as_a_try(ws, lambda: (ws.root / BIG).write_bytes(b"edited by a rejected try"))
    ws.discard_uncommitted()
    ws.discard_uncommitted()
    assert ws.shield_not_restored([BIG]) == [BIG]
    assert len(events(ws, "ignored_not_restored")) == 1


def test_shield_not_restored_without_a_shield_and_never_raising(tmp_path, monkeypatch):
    ws = make(tmp_path, base_files())
    assert ws.shield_not_restored([BIG]) == []
    ws2, _ = big_ws(tmp_path / "two", monkeypatch)
    (ws2.root / BIG).unlink()

    def boom(self):
        raise OSError("no git")
    monkeypatch.setattr(Workspace, "_tracked_paths", boom)
    assert ws2.shield_not_restored([BIG]) == []


def test_shield_bytes(tmp_path):
    ws = make(tmp_path, base_files())
    assert ws.shield_bytes(LOCAL) is None             # no shield yet
    ws.shield_ignored()
    assert ws.shield_bytes(LOCAL) == ORIG
    assert ws.shield_bytes("./" + LOCAL) == ORIG
    assert ws.shield_bytes(FOO) is None               # tracked, not shielded
    import shutil
    shutil.rmtree(ws.run_dir / SHIELD_DIR)
    assert ws.shield_bytes(LOCAL) is None             # copy unreadable: None, no exception
