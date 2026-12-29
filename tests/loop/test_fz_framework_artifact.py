"""v2.1z-fz: a missing package of the framework is answered from the framework's jars in every run, and the artifact is
added without the LLM (docs/INTERFACES.md "v2.1z-fz"): the pre-try `sbmig-framework-artifact` and the configured index."""
from __future__ import annotations

import pytest

from sbmig.build.fwindex import local_artifacts, local_versions
from sbmig.core.models import Phase
from sbmig.loop import fixloop
from sbmig.loop.fixloop import SBMIG_FRAMEWORK_ARTIFACT_SOURCE as SOURCE
from sbmig.restructure.pom_editor import PomEditor

from .fakes import FakeFixer, bad_build, ok_build
from .test_family_package_facts import (
    CORE,
    CORE_CLASSES,
    FOO,
    NEW,
    OLD,
    WEB,
    G,
    Lookup,
    case,
    classes_jar,
    fw_loop,
    guess,
    put_jar,
)
from .test_v21l_versions import _pom, _versions, subjects

TEAM = "com.example.team"
BIZ, T_BIZ = f"{G}:example-fw-biz", f"{TEAM}:example-fw-biz"
IO = "commons-io:commons-io"
PKG = f"{G}.biz"
SRC = f"package com.x;\nimport {PKG}.Order;\nclass Foo {{ }}\n"


def loop_of(cfg, tmp_path, *, run="full", official=G, version=NEW, floor="", jars=((BIZ, NEW, f"{PKG}.Order"),), **kw):
    """`run`: full (no framework seen by the analysis) or upgraded."""
    c = cfg.model_copy(deep=True)
    c.upgrade.group_id, c.upgrade.version, c.upgrade.min_version = official, version, floor
    kw.setdefault("deps", [(IO, "2.11.0")] if run == "full" else [(CORE, NEW)])
    kw["files"] = {FOO: SRC, **(kw.get("files") or {})}
    loop = fw_loop(c, tmp_path, reduced=run != "full", upgraded=run != "full", **kw)
    for key, v, *classes in jars:
        put_jar(tmp_path / "repo", key, v, *classes)
    return loop


def needs(key=BIZ, pkg=PKG, pom="pom.xml", file=FOO):
    """Maven stand-in: `pkg` is missing until `pom` declares `key`."""
    def fn(ws, call):
        if any(g.key == key for g in PomEditor(ws.abs(pom)).dependencies()):
            return ok_build()
        [e] = case(pkg).errors
        e.file = file
        return bad_build(e)
    return fn


def holder(pkg=PKG, key=BIZ, v=NEW, tail=None):
    return (f"framework artifact {key} holds package {pkg} (read from its jar at {v}): add that artifact to the failing "
            f"module's pom{tail or f' at version {v}'}")


def never(*_a, **_k):
    raise AssertionError("not expected")


# ------------------------------------------------------------------------------------------------------ the pre-try
@pytest.mark.parametrize("run", ["full", "upgraded"])
@pytest.mark.parametrize("managed", [False, True])
def test_the_holder_is_added_without_the_llm(cfg, tmp_path, run, managed):
    fixer = FakeFixer()
    loop = loop_of(cfg, tmp_path, run=run, fixer=fixer, build=needs(), managed={BIZ: NEW} if managed else {})
    before = _versions(loop.ws)
    pr = loop.run(Phase.VERIFY, "package", 3)
    assert pr.ok and fixer.script_calls == []
    assert _versions(loop.ws) == {**before, BIZ: None if managed else NEW}
    [att] = pr.attempts
    assert (att.source, att.outcome, att.llm_usage.calls) == (SOURCE, "build_ok", 0)
    assert att.decision.rationale == \
        f"sbmig-framework-artifact: {BIZ} holds package {PKG} (read from its jar at {NEW}) — no LLM call"
    assert subjects(loop.ws)[0] == f"fix(sbmig-framework-artifact): {att.cluster_id}"


def test_a_useless_try_is_rolled_back_and_the_llm_is_asked_with_the_fact(cfg, tmp_path):
    fixer = FakeFixer()
    loop = loop_of(cfg, tmp_path, fixer=fixer, build=lambda ws, call: bad_build(*case(PKG).errors))
    before = loop.ws.read("pom.xml")
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert [a.source for a in pr.attempts].count(SOURCE) == 1 and pr.attempts[0].source == SOURCE
    assert fixer.script_calls and loop.ws.read("pom.xml") == before
    assert holder() in loop._library_hints(case(PKG))


@pytest.mark.parametrize("key,version", [(BIZ, NEW), (BIZ, OLD), (T_BIZ, OLD)])
def test_a_pom_that_declares_the_holder_gets_no_try(cfg, tmp_path, key, version):
    loop = loop_of(cfg, tmp_path, deps=[(key, version)])
    assert loop._framework_artifact_targets(case(PKG)) is None


def test_the_used_class_picks_the_holder(cfg, tmp_path):
    jars = ((WEB, NEW, f"{PKG}.Page"), (BIZ, NEW, f"{PKG}.Order"))
    loop = loop_of(cfg, tmp_path, jars=jars)
    assert [x[1][1] for x in loop._framework_artifact_plan(case(PKG))] == ["example-fw-biz"]
    assert len(loop._framework_artifact_plan(case(PKG, line=3))) == 2             # no class known: every holder


def test_the_pom_of_the_failing_module_is_changed(cfg, tmp_path):
    file = "svc/src/main/java/com/x/Bar.java"
    root = _pom([]).replace("<dependencies>", "<packaging>pom</packaging><modules><module>svc</module></modules>"
                            "<dependencies>")
    loop = loop_of(cfg, tmp_path, build=needs(pom="svc/pom.xml", file=file),
                   files={"pom.xml": root, "svc/pom.xml": _pom([], "svc"), file: SRC.replace("Foo", "Bar")})
    assert loop.run(Phase.VERIFY, "package", 3).ok
    assert _versions(loop.ws, "svc/pom.xml") == {BIZ: NEW} and _versions(loop.ws) == {}


# ------------------------------------------------------------------------------------------------- not configured: as before
@pytest.mark.parametrize("kw", [{"official": ""}, {"patterns": ()}])
def test_without_the_settings_a_full_run_is_as_before(cfg, tmp_path, monkeypatch, kw):
    monkeypatch.setattr("sbmig.build.fwindex.jar_classes", never)
    fixer = FakeFixer()
    loop = loop_of(cfg, tmp_path, managed={CORE: NEW}, fixer=fixer, build=needs(), **kw)
    assert loop._library_hints(case(PKG)) == [guess(PKG, "example-fw-core")]
    pr = loop.run(Phase.VERIFY, "package", 2)
    assert fixer.script_calls and all(a.source != SOURCE for a in pr.attempts)


def test_an_upgraded_run_without_the_official_group_id_gets_the_fact_only(cfg, tmp_path):
    loop = loop_of(cfg, tmp_path, run="upgraded", official="", managed={BIZ: NEW})
    assert loop._package_facts(case(PKG)) == [holder(tail=", version-less")]
    assert loop._framework_artifact_targets(case(PKG)) is None


# --------------------------------------------------------------------------------------- the index of a full run
def test_a_full_run_without_a_holder_keeps_the_managed_line(cfg, tmp_path):
    """A package the framework's jars cover and none holds: outside a framework run nothing is claimed about it."""
    loop = loop_of(cfg, tmp_path, managed={CORE: NEW}, jars=[(CORE, NEW, *CORE_CLASSES, f"{G}.core.a.B")])
    assert not loop._family_index().empty and loop._family_index().covers(f"{G}.old")
    assert loop._package_facts(case(f"{G}.old")) == [guess(f"{G}.old", "example-fw-core")]
    assert loop._package_facts(case(f"{G}.core")) == [holder(f"{G}.core", CORE, tail=", version-less")]


def test_a_case_without_a_missing_package_builds_no_index(cfg, tmp_path, monkeypatch):
    loop = loop_of(cfg, tmp_path)
    monkeypatch.setattr(loop, "_read_family_index", never)
    c = case(PKG)
    c.errors[0].message = c.errors[0].raw = "cannot find symbol"
    assert loop._framework_artifact_targets(c) is None and loop._package_facts(c) == []
    assert loop._framework_artifact_targets(case("javax.servlet")) is None
    assert "_family_idx" not in loop.__dict__


def test_the_names_come_from_four_places_under_the_official_group_id(cfg, tmp_path):
    names = ("core", "managed", "declared", "local")
    loop = loop_of(cfg, tmp_path, managed={f"{TEAM}:example-fw-managed": OLD, "org.other:lib": "1"},
                   deps=[(f"{TEAM}:example-fw-declared", OLD), (IO, "2")],
                   jars=[(f"{G}:example-fw-local", NEW, f"{G}.l.L"), (f"{G}:unrelated", NEW, "a.B")])
    (tmp_path / "repo/com/example/fw/example-fw-link").symlink_to(tmp_path)
    assert sorted(loop._configured_candidates()) == sorted((G, f"example-fw-{n}", NEW) for n in names)


def test_the_cut_keeps_the_names_of_the_settings(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(fixloop, "FW_INDEX_MAX_JARS", 2)
    loop = loop_of(cfg, tmp_path, jars=[(f"{G}:example-fw-a{i}", NEW, f"{G}.l.L") for i in range(4)])
    assert [a for _g, a, _v in loop._configured_candidates()] == ["example-fw-core", "example-fw-a0"]


def test_an_artifact_the_project_builds_is_no_candidate(cfg, tmp_path):
    loop = loop_of(cfg, tmp_path, files={"pom.xml": _pom([], "example-fw-biz").replace("com.x<", f"{G}<")})
    assert [a for _g, a, _v in loop._configured_candidates()] == ["example-fw-core"]


@pytest.mark.parametrize("kw,want", [
    ({"managed": {BIZ: "2.0.1"}}, "2.0.1"),                                     # the chain's version first
    ({}, NEW),                                                                  # upgrade.version
    ({"version": "", "lookup": Lookup(versions=[OLD, "2.1.0", "3.0.0-M1"])}, "2.1.0"),    # the newest release
    ({"version": "", "floor": "2.0.0"}, "2.10.0"),                              # the highest local folder with a jar
    ({"version": "", "floor": "2.0.0", "lookup": Lookup(versions=[OLD])}, "2.10.0"),      # an answer below the floor
    ({"version": OLD, "floor": "2.0.0"}, "2.10.0"),
    ({"version": "", "floor": "5.0"}, None)])
def test_the_version_of_a_candidate(cfg, tmp_path, kw, want):
    jars = [(BIZ, v, f"{PKG}.Order") for v in (OLD, "2.9.0", "2.10.0", "2.11.0-SNAPSHOT")]
    loop = loop_of(cfg, tmp_path, jars=jars, **kw)
    (tmp_path / "repo/com/example/fw/example-fw-biz/4.0.0").mkdir()              # a folder without its jar
    assert {a: v for _g, a, v in loop._configured_candidates()}.get("example-fw-biz") == want


def test_the_target_is_asked_once_and_a_failing_lookup_is_no_answer(cfg, tmp_path):
    lookup, calls = Lookup({BIZ: classes_jar(f"{PKG}.Order")}), []
    lookup.versions = lambda g, a: calls.append(f"{g}:{a}") or [NEW]
    loop = loop_of(cfg, tmp_path, version="", lookup=lookup, jars=(), managed={T_BIZ: OLD})
    assert loop._package_facts(case(PKG)) == [holder()] == loop._package_facts(case(PKG))
    assert calls == [CORE] and lookup.asked.count(f"{BIZ}:{NEW}") == 1

    def boom(g, a):
        raise OSError("offline")
    lookup.versions = boom
    loop = loop_of(cfg, tmp_path / "b", version="", lookup=lookup, jars=())
    assert loop._configured_candidates() == [] and loop._family_index().empty


def test_an_applied_upgrade_also_reads_the_names_of_the_settings_and_the_local_folder(cfg, tmp_path):
    """Neither a pom nor the chain names the artifact."""
    loop = loop_of(cfg, tmp_path, run="upgraded", deps=[(f"{TEAM}:example-fw-core", None)])
    assert loop._family_candidates() == [(G, "example-fw-core", NEW), (TEAM, "example-fw-core", NEW),
                                         (G, "example-fw-biz", NEW)]


def test_the_local_repository_helpers_refuse_odd_names(tmp_path):
    put_jar(tmp_path, BIZ, NEW, "a.B")
    assert local_artifacts(tmp_path, G) == ["example-fw-biz"] and local_versions(tmp_path, G, "example-fw-biz") == [NEW]
    assert local_artifacts(tmp_path, "../x") == local_artifacts(tmp_path, "") == local_versions(tmp_path, G, "..") == []
