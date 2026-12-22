"""Writes under a project's `.mvn/` folder are refused (the builds of a run never read it): the helper API `p`
(every write-type call, root and module level, any case, the resolved path), the `<edits>` check before running,
reads unchanged, look-alike names allowed, and the rules sentence the LLM reads."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from sbmig.core.config import Config
from sbmig.core.models import Edit
from sbmig.core.workspace import Workspace
from sbmig.script import apply_edits, helper_api_doc
from sbmig.script.api import MVN_WRITE_REFUSAL, FixHelper, PathRefused, under_mvn
from sbmig.script.edits import edit_problems

POM = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId>
  <artifactId>demo</artifactId>
  <version>1.0</version>
</project>
"""
SETTINGS = "<settings><mirrors><mirror><url>https://nexus.example.invalid/repo</url></mirror></mirrors></settings>\n"


def _tree(root: Path) -> Path:
    for rel, text in {
        "pom.xml": POM,
        ".mvn/maven.config": "-s .mvn/settings.nexus.xml\n",
        ".mvn/settings.nexus.xml": SETTINGS,
        "APP/pom.xml": POM,
        "APP/.mvn/settings.nexus.xml": SETTINGS,
        "APP/src/A.java": "class A {}\n",
        "lib/a.mvn": "x\n",
        "lib/x.mvn.xml": "<x/>\n",
        ".mvnw": "#!/bin/sh\n",
        "mod/.mvn/jvm.config": "-Xmx1g\n",
        "mod/src/B.java": "class B {}\n",
    }.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return root


def _snapshot(root: Path) -> dict[str, bytes]:
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            full = Path(dirpath) / name
            out[full.relative_to(root).as_posix()] = full.read_bytes()
    return out


@pytest.fixture()
def p(tmp_path: Path) -> FixHelper:
    return FixHelper(_tree(tmp_path / "proj"))


@pytest.mark.parametrize("rel, hit", [
    (".mvn/x", True), ("APP/.mvn/settings.nexus.xml", True), (".MVN/x", True), ("a/b/.Mvn/c/d", True),
    (".mvn", True), ("APP\\.mvn\\maven.config", True),
    ("a.mvn", False), ("lib/x.mvn.xml", False), (".mvnw", False), ("mvn/x", False), (".mvn2/x", False),
    ("x/.mvn.bak/y", False),
    # Windows trims a trailing dot or space of a name: these land in `.mvn`
    (".mvn./settings.xml", True), (".mvn../x", True), (".MVN. /x", True), ("APP/.mvn /x", True), (".mvn. .", True),
    (".mvn.xml", False), ("a.mvn.", False), (". mvn/x", False),
])
def test_under_mvn(rel, hit):
    assert under_mvn(rel) is hit


@pytest.mark.parametrize("call", [
    lambda p, t: p.write(t, "x"),
    lambda p, t: p.create(t + ".new", "x"),
    lambda p, t: p.replace(t, p.read(t)[:3], "zz"),
    lambda p, t: p.sub(t, ".", "z", count=1),
    lambda p, t: p.delete(t),
    lambda p, t: p.move(t, "moved.xml"),
    lambda p, t: p.move("APP/src/A.java", t.rsplit("/", 1)[0] + "/A.java"),
    lambda p, t: p.write(t.rsplit("/", 1)[0] + "/new/deep/file.txt", "x"),   # creating folders under it
], ids=["write", "create", "replace", "sub", "delete", "move-src", "move-dst", "write-new-folder"])
@pytest.mark.parametrize("target", [".mvn/settings.nexus.xml", "APP/.mvn/settings.nexus.xml",
                                    "APP/.MVN/settings.nexus.xml", "mod/.mvn/jvm.config"])
def test_every_write_call_is_refused(p, tmp_path, call, target):
    before = _snapshot(tmp_path / "proj")
    with pytest.raises(PathRefused) as ei:
        call(p, target)
    assert MVN_WRITE_REFUSAL in str(ei.value)
    assert p._refusals and MVN_WRITE_REFUSAL in p._refusals[0]
    assert _snapshot(tmp_path / "proj") == before
    assert not p._changed


def test_pom_save_under_mvn_is_refused(tmp_path):
    root = _tree(tmp_path / "proj")
    (root / ".mvn/sub").mkdir()
    (root / ".mvn/sub/pom.xml").write_text(POM, encoding="utf-8")
    p = FixHelper(root)
    pom = p.pom(".mvn/sub/pom.xml")                  # opening it is a read
    pom.set_property("a", "b")
    with pytest.raises(PathRefused, match="do not read the project's .mvn/ folder"):
        pom.save()
    assert (root / ".mvn/sub/pom.xml").read_text(encoding="utf-8") == POM


@pytest.mark.parametrize("call", [lambda p: p.delete("APP"), lambda p: p.move("APP", "APP2"),
                                  lambda p: p.delete("mod")], ids=["delete-parent", "move-parent", "delete-module"])
def test_a_folder_holding_mvn_is_neither_deleted_nor_moved(p, tmp_path, call):
    before = _snapshot(tmp_path / "proj")
    with pytest.raises(PathRefused, match="holds a .mvn/ folder"):
        call(p)
    assert _snapshot(tmp_path / "proj") == before


def test_a_symlink_into_mvn_is_refused_by_its_resolved_path(tmp_path):
    root = _tree(tmp_path / "proj")
    try:
        (root / "cfg").symlink_to(root / ".mvn", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not available")
    p = FixHelper(root)
    with pytest.raises(PathRefused, match="do not read the project's .mvn/ folder"):
        p.write("cfg/settings.nexus.xml", "x")
    assert (root / ".mvn/settings.nexus.xml").read_text(encoding="utf-8") == SETTINGS


def test_reads_and_listings_are_unchanged(p):
    assert p.read(".mvn/maven.config") == "-s .mvn/settings.nexus.xml\n"
    assert p.read("APP/.MVN/settings.nexus.xml".replace(".MVN", ".mvn")) == SETTINGS
    assert p.exists(".mvn/settings.nexus.xml") and p.exists("APP/.mvn")
    assert ".mvn/maven.config" in p.files() and "APP/.mvn/settings.nexus.xml" in p.files("**/.mvn/*")
    assert p.pom("pom.xml").text() == POM
    assert not p._refusals


def test_look_alike_names_stay_writable(p, tmp_path):
    root = tmp_path / "proj"
    assert p.write("lib/a.mvn", "y\n") and p.write("lib/x.mvn.xml", "<y/>\n") and p.write(".mvnw", "#!/bin/bash\n")
    assert p.create(".mvn2/x", "z") and p.move("lib/a.mvn", "lib/b.mvn") and p.delete("lib/x.mvn.xml")
    assert (root / "lib/b.mvn").read_text() == "y\n" and (root / ".mvnw").read_text() == "#!/bin/bash\n"
    assert not p._refusals


def test_other_writes_and_deletes_are_unchanged(p, tmp_path):
    root = tmp_path / "proj"
    assert p.replace("APP/src/A.java", "class A", "public class A") == 1
    assert p.move("APP/src", "APP/src2") and p.delete("mod/src")
    assert (root / "APP/src2/A.java").read_text() == "public class A {}\n"
    assert not p._refusals


def test_the_rules_sentence_tells_the_llm():
    doc = helper_api_doc()
    assert "writes under any `.mvn/` folder raise `PathRefused`" in doc
    assert "do not read `.mvn/` or any Maven settings file of the project" in doc
    assert "repository access comes from the server's settings" in doc
    assert "an artifact the repositories do not serve cannot be fixed there" in doc


def test_the_review_prompt_tells_it_too():
    from sbmig.review.reviewer import system_prompt
    text = system_prompt(_cfg())
    assert "Never edit a `.mvn/` folder" in text and "repository access comes from the server's settings" in text


# --------------------------------------------------------------------------- <edits>
@pytest.mark.parametrize("edit", [
    Edit(op="write", path=".mvn/settings.nexus.xml", content="x"),
    Edit(op="replace", path="APP/.mvn/settings.nexus.xml", old="<settings>", new="<settings> "),
    Edit(op="create", path="APP/.MVN/new.xml", content="x"),
    Edit(op="delete", path="mod/.mvn/jvm.config"),
    Edit(op="move", path=".mvn/maven.config", to="maven.config"),
    Edit(op="move", path="APP/src/A.java", to=".mvn/A.java"),
    Edit(op="pom", path=".mvn/pom.xml", pom={"set_property": {"name": "a", "value": "b"}}),
], ids=["write", "replace", "create", "delete", "move-src", "move-dst", "pom"])
def test_edits_under_mvn_are_refused_before_running(edit):
    problems = edit_problems([edit])
    assert problems and "is under .mvn/" in problems[0] and MVN_WRITE_REFUSAL in problems[0]


def test_edits_look_alikes_pass_the_check():
    assert edit_problems([Edit(op="write", path="lib/a.mvn", content="x"), Edit(op="write", path=".mvnw", content="x"),
                          Edit(op="replace", path="lib/x.mvn.xml", old="<x/>", new="<y/>")]) == []


def _cfg() -> Config:
    cfg = Config(artifacts={"parent": {"group_id": "com.example", "artifact_id": "parent"}})
    cfg.script.timeout_seconds = 30
    return cfg


def test_apply_edits_refuses_and_leaves_the_tree(tmp_path):
    src = _tree(tmp_path / "src-project")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="mvn-guard")
    ws.git_init()
    before = _snapshot(ws.root)
    res = apply_edits(ws, [Edit(op="write", path="APP/.mvn/settings.nexus.xml", content="x")], cfg=_cfg())
    assert res.status == "rejected" and MVN_WRITE_REFUSAL in res.error
    assert {k: v for k, v in _snapshot(ws.root).items() if not k.startswith(".git/")} == \
        {k: v for k, v in before.items() if not k.startswith(".git/")}


def test_apply_edits_deleting_a_folder_holding_mvn_fails_in_the_run(tmp_path):
    src = _tree(tmp_path / "src-project")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="mvn-guard2")
    ws.git_init()
    res = apply_edits(ws, [Edit(op="delete", path="mod")], cfg=_cfg())
    assert res.status == "error" and "holds a .mvn/ folder" in res.error
    assert (ws.root / "mod/.mvn/jvm.config").read_text() == "-Xmx1g\n"


@pytest.mark.parametrize("target", [".mvn./settings.nexus.xml", "APP/.MVN. /settings.nexus.xml", ".mvn../maven.config"])
def test_trailing_dots_or_spaces_do_not_slip_past_the_guard(p, tmp_path, target):
    before = _snapshot(tmp_path / "proj")
    with pytest.raises(PathRefused, match="do not read the project's .mvn/ folder"):
        p.write(target, "x")
    assert _snapshot(tmp_path / "proj") == before


@pytest.mark.parametrize("path", [".mvn./settings.nexus.xml", "APP/.MVN. /settings.nexus.xml"])
def test_edits_with_trailing_dots_or_spaces_are_refused(path):
    problems = edit_problems([Edit(op="write", path=path, content="x")])
    assert problems and "is under .mvn/" in problems[0] and MVN_WRITE_REFUSAL in problems[0]
