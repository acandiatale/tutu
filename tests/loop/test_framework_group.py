"""v2.1z-fq: in an applied framework upgrade a framework artifact is declared under `upgrade.group_id`
(docs/INTERFACES.md "v2.1z-fq"): what an attempt writes, and the pre-try `sbmig-framework-group`."""
from __future__ import annotations

import logging

import pytest

from sbmig.build.signatures import fill_signatures
from sbmig.core.models import GAV, BuildError, DecisionKind, ErrorCluster, ErrorKind, FixAttempt, Phase, ScriptRunResult, TriageDecision
from sbmig.loop.fixloop import SBMIG_FRAMEWORK_GROUP_SOURCE
from sbmig.restructure.pom_editor import PomEditor

from .fakes import FakeFixer, answer, bad_build, ok_build
from .test_family_package_facts import CORE, CORE_CLASSES, FOO, NEW, OLD, WEB, G, Lookup, add, fw_loop, put_jar
from .test_v21l_versions import NS, _pom, _versions, pom_build, subjects

TEAM = "com.example.team"
T_CORE, T_WEB = f"{TEAM}:example-fw-core", f"{TEAM}:example-fw-web"
IO = "commons-io:commons-io"


def group_loop(cfg, tmp_path, *, official=G, lookup=None, **kw):
    c = cfg.model_copy(deep=True)
    c.upgrade.group_id = official
    return fw_loop(c, tmp_path, lookup=lookup, **kw)


def published(*keys, versions=(OLD, NEW)):
    """A repository that lists `versions` for `keys` only."""
    lk = Lookup()
    lk.versions = lambda g, a: list(versions) if f"{g}:{a}" in keys else []
    return lk


def note(key):
    a = key.split(":")[1]
    return (f"framework artifact {key} is declared as {G}:{a}: the upgraded framework is published under that group "
            "id only")


def dep(key, version=None, extra=""):
    g, a = key.split(":")
    return (f"<dependency><groupId>{g}</groupId><artifactId>{a}</artifactId>"
            + (f"<version>{version}</version>" if version else "") + extra + "</dependency>")


def project(deps="", managed="", profile="", props=""):
    return (f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.x</groupId><artifactId>demo</artifactId>"
            f"<version>1.0.0</version><properties>{props}</properties>"
            f"<dependencyManagement><dependencies>{managed}</dependencies></dependencyManagement>"
            f"<dependencies>{deps}</dependencies><profiles><profile><id>p</id><dependencies>{profile}</dependencies>"
            "</profile></profiles></project>\n")


def after_attempt(loop, text, rel="pom.xml"):
    """The poms after an attempt wrote `text`; returns (pom text, the attempt's notes)."""
    pre = loop.ws.head()
    loop.ws.write(rel, text)
    att = FixAttempt(id="a1", cluster_id="c1", phase=Phase.VERIFY, iteration=1,
                     decision=TriageDecision(cluster_id="c1", kind=DecisionKind.SCRIPT, rationale="t"))
    res = ScriptRunResult(status="ok", changed_files=[rel])
    loop._official_groups(att, res, pre)
    assert res.changed_files == [rel]
    return loop.ws.read(rel), att.notes


def not_found(key, version=NEW, module="demo"):
    g, a = key.split(":")
    return fill_signatures(BuildError(
        kind=ErrorKind.DEPENDENCY_RESOLUTION, module=module,
        message=f"Could not find artifact {key}:jar:{version} in company (https://nexus.example.invalid/repo)",
        artifact=GAV(group_id=g, artifact_id=a, version=version, type="jar")))


def cluster(*errors):
    return ErrorCluster(id="case:gone", kind=ErrorKind.DEPENDENCY_RESOLUTION, module="demo", errors=list(errors))


def gone_while_declared(*keys):
    """Maven stand-in: an artifact of `keys` is not found while a pom declares it."""
    def fn(ws, call):
        errs = [not_found(g.key, g.version or NEW) for rel in ws.pom_files()
                for g in PomEditor(ws.abs(rel)).dependencies() if g.key in keys]
        return bad_build(*errs) if errs else ok_build()
    return fn


# ------------------------------------------------------------------------------------------ 1. what an attempt writes
def test_an_artifact_added_under_a_team_group_id_goes_to_the_official_one(cfg, tmp_path, caplog):
    """Through a whole round: the twin is known from its jar, and the version rules see the official key."""
    caplog.set_level(logging.INFO)
    fixer = FakeFixer(scripts=[answer(edits=[add(T_WEB), {"op": "write", "path": FOO, "content": "class Foo { ok }\n"}])])
    loop = group_loop(cfg, tmp_path, fixer=fixer, build=pom_build(broken_file=FOO))
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    put_jar(tmp_path / "repo", WEB, NEW, f"{G}.web.Page")
    found = [*loop._family_candidates(), (*WEB.split(":"), NEW)]
    loop._family_candidates = lambda: found
    pr = loop.run(Phase.VERIFY, "package", 3)
    assert pr.ok and _versions(loop.ws) == {CORE: NEW, WEB: NEW}
    assert pr.attempts[0].notes.count(note(T_WEB)) == 1
    assert [r.getMessage() for r in caplog.records].count(note(T_WEB)) == 1


def test_the_repository_answers_when_the_index_does_not_hold_the_twin(cfg, tmp_path):
    loop = group_loop(cfg, tmp_path, lookup=published(WEB))
    text, notes = after_attempt(loop, _pom([(CORE, NEW), (T_WEB, NEW)]))
    assert _versions(loop.ws) == {CORE: NEW, WEB: NEW} and TEAM not in text and notes == [note(T_WEB)]


def test_an_element_whose_group_id_the_attempt_changed_is_put_back(cfg, tmp_path):
    loop = group_loop(cfg, tmp_path, lookup=published(CORE))
    before = loop.ws.read("pom.xml")
    text, notes = after_attempt(loop, _pom([(T_CORE, NEW)]))
    assert text == before and notes == [note(T_CORE)]


def test_managed_and_profile_entries_and_a_property_group_id(cfg, tmp_path):
    loop = group_loop(cfg, tmp_path, lookup=published(CORE, WEB), files={"pom.xml": project(dep(CORE, NEW))})
    text, notes = after_attempt(loop, project(
        dep(CORE, NEW), managed=dep(T_WEB, NEW), profile=dep("${team}:example-fw-web"), props=f"<team>{TEAM}</team>"))
    assert text.count(f"<groupId>{G}</groupId><artifactId>example-fw-web") == 2
    assert f"<team>{TEAM}</team>" in text and "${team}" not in text
    assert notes == [note(T_WEB)]                                               # once per pom and artifact


def test_the_added_duplicate_is_removed_and_another_classifier_is_not_a_duplicate(cfg, tmp_path):
    loop = group_loop(cfg, tmp_path, lookup=published(CORE))
    sources = "<classifier>sources</classifier>"
    text, _notes = after_attempt(loop, project(dep(T_CORE, OLD) + dep(CORE, NEW) + dep(T_CORE, NEW, sources)))
    assert text.count("<dependency>") == 2 and OLD not in text and TEAM not in text and sources in text


def test_an_older_element_and_an_exclusion_stay(cfg, tmp_path):
    ex = f"<exclusions><exclusion><groupId>{TEAM}</groupId><artifactId>example-fw-core</artifactId></exclusion></exclusions>"
    old = dep(CORE, NEW) + dep(T_CORE, OLD)
    loop = group_loop(cfg, tmp_path, lookup=published(CORE, WEB), files={"pom.xml": project(old)})
    want = project(old.replace(OLD, NEW) + dep(IO, "2.11.0", ex))               # a changed version alone is no change
    assert after_attempt(loop, want) == (want, [])


@pytest.mark.parametrize("kw", [
    {"lookup": None}, {"lookup": published()}, {"lookup": published(WEB, versions=(OLD,))},          # no twin
    {"lookup": published(WEB), "official": ""}, {"lookup": published(WEB), "upgraded": False},
    {"lookup": published(WEB), "reduced": False}])
def test_nothing_changes_without_a_twin_a_setting_or_an_applied_upgrade(cfg, tmp_path, kw):
    loop = group_loop(cfg, tmp_path, **kw)
    want = _pom([(CORE, NEW), (T_WEB, NEW)])
    assert after_attempt(loop, want) == (want, [])
    assert loop._framework_group_targets(cluster(not_found(T_WEB))) is None
    assert loop._framework_group_facts(cluster(not_found(T_WEB))) == []


def test_a_failing_lookup_is_no_twin(cfg, tmp_path):
    lk = published(WEB)

    def boom(g, a):
        raise OSError("offline")
    lk.versions = boom
    want = _pom([(CORE, NEW), (T_WEB, NEW)])
    assert after_attempt(group_loop(cfg, tmp_path, lookup=lk), want) == (want, [])


# ------------------------------------------------------------------------------------------------------ 2. the pre-try
def test_a_declaration_of_the_project_is_moved_without_the_llm(cfg, tmp_path):
    fixer = FakeFixer()
    loop = group_loop(cfg, tmp_path, lookup=published(CORE, WEB), fixer=fixer, deps=[(CORE, NEW), (T_WEB, NEW)],
                      build=gone_while_declared(T_WEB))
    pr = loop.run(Phase.VERIFY, "package", 3)
    assert pr.ok and fixer.script_calls == [] and _versions(loop.ws) == {CORE: NEW, WEB: NEW}
    [att] = pr.attempts
    assert (att.source, att.outcome, att.llm_usage.calls) == (SBMIG_FRAMEWORK_GROUP_SOURCE, "build_ok", 0)
    assert att.notes[0] == note(T_WEB)
    assert att.decision.rationale == \
        f"sbmig-framework-group: {T_WEB} is published under {G} only at {NEW} — no LLM call"
    assert any(s.startswith("fix(sbmig-framework-group): ") for s in subjects(loop.ws))


def test_every_declaration_moves_and_the_official_one_is_kept(cfg, tmp_path):
    text = project(dep(WEB) + dep("${team}:example-fw-web", OLD), managed=dep(T_WEB, NEW), profile=dep(T_WEB),
                   props=f"<team>{TEAM}</team>")
    loop = group_loop(cfg, tmp_path, lookup=published(WEB), files={"pom.xml": text},
                      build=gone_while_declared("${team}:example-fw-web"))
    assert loop._framework_group_targets(cluster(not_found(T_WEB))) == ["pom.xml"]
    # the stand-in reports the literal key; the pom writes a property
    loop.build_runner.fn = lambda ws, call: bad_build(not_found(T_WEB)) if "${team}" in ws.read("pom.xml") else ok_build()
    assert loop.run(Phase.VERIFY, "package", 3).ok
    out = loop.ws.read("pom.xml")
    assert out.count("<artifactId>example-fw-web</artifactId>") == 3 and OLD not in out
    assert out.count(TEAM) == 1 and f"<team>{TEAM}</team>" in out


def test_declared_nowhere_in_the_project_is_a_fact_not_a_try(cfg, tmp_path):
    fixer = FakeFixer()
    loop = group_loop(cfg, tmp_path, lookup=published(CORE, WEB), fixer=fixer,
                      build=lambda ws, call: bad_build(not_found(T_WEB)))
    c = cluster(not_found(T_WEB))
    line = (f"{T_WEB}:{NEW} is not published: the upgraded framework is published under {G} only, and no pom of the "
            f"project declares {T_WEB} (a pom outside the project does)")
    assert loop._framework_group_targets(c) is None and loop._framework_group_facts(c) == [line]
    assert line in loop._library_hints(c)
    pr = loop.run(Phase.VERIFY, "package", 2)
    assert fixer.script_calls and all(a.source != SBMIG_FRAMEWORK_GROUP_SOURCE for a in pr.attempts)


def test_other_artifacts_and_an_unreachable_repository_take_todays_path(cfg, tmp_path):
    loop = group_loop(cfg, tmp_path, lookup=published(CORE, WEB, "org.lib:x"), deps=[(CORE, NEW), (T_WEB, NEW)])
    late = not_found(T_WEB)
    late.message = f"Could not transfer artifact {T_WEB}:jar:{NEW}: Connect timed out; could not resolve dependencies"
    for e in (not_found(IO), not_found(CORE), late):
        assert loop._framework_group_targets(cluster(e)) is None and loop._framework_group_facts(cluster(e)) == []


def test_a_pair_is_tried_once_and_a_useless_try_is_rolled_back(cfg, tmp_path):
    fixer = FakeFixer()
    loop = group_loop(cfg, tmp_path, lookup=published(CORE, WEB), fixer=fixer, deps=[(CORE, NEW), (T_WEB, NEW)],
                      build=lambda ws, call: bad_build(not_found(T_WEB)))
    pr = loop.run(Phase.VERIFY, "package", 4)
    assert [a.source for a in pr.attempts].count(SBMIG_FRAMEWORK_GROUP_SOURCE) == 1
    assert fixer.script_calls and _versions(loop.ws) == {CORE: NEW, T_WEB: NEW}
