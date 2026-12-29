"""v2.1z-fz part 3: a dependency an attempt added and the repository does not have is not added twice
(docs/INTERFACES.md "v2.1z-fz"): the fact line of later cases and the refusal before a build."""
from __future__ import annotations

import pytest

from sbmig.core.models import Phase

from .fakes import FakeFixer, answer, bad_build, journal_events, ok_build
from .test_family_package_facts import FOO, NEW, OLD, WEB, G, case, fw_loop
from .test_framework_group import not_found
from .test_v21l_versions import _versions

GHOST = f"{G}.biz:example-fw-biz"
PKG = f"{G}.biz"


def line(key=GHOST, v=NEW):
    return f"an earlier attempt added {key}:{v} and the repository does not have it: do not add it again"


def adds(key=GHOST, version=NEW):
    g, a = key.split(":")
    dep = {"group_id": g, "artifact_id": a, **({"version": version} if version else {})}
    return answer(edits=[{"op": "pom", "path": "pom.xml", "pom": {"add_dependency": dep}}])


def maven(message=None, gone=(GHOST,), good=()):
    """`gone` is in no repository; without it the package is missing until a dependency of `good` is declared."""
    def fn(ws, call):
        have = _versions(ws)
        for key in gone:
            if key in have:
                e = not_found(key, have[key] or NEW)
                if message:
                    e.message = message
                return bad_build(e)
        return ok_build() if any(k in have for k in good) else bad_build(*case(PKG).errors)
    return fn


def run(cfg, tmp_path, scripts, build, rounds=6):
    fixer = FakeFixer(scripts=scripts)
    loop = fw_loop(cfg, tmp_path, reduced=False, upgraded=False, fixer=fixer, build=build,
                   files={FOO: f"import {PKG}.Order;\nclass Foo {{ }}\n"})
    return loop, fixer, loop.run(Phase.VERIFY, "package", rounds)


def refusals(loop):
    return [e for e in journal_events(loop.ws) if e["event"] == "missing_dependency_again"]


def test_the_second_attempt_is_refused_before_a_build_and_every_later_case_is_told(cfg, tmp_path):
    loop, fixer, pr = run(cfg, tmp_path, [adds(), adds(), adds(WEB)], maven(good=(WEB,)))
    assert pr.ok and _versions(loop.ws)[WEB] == NEW and GHOST not in _versions(loop.ws)
    first, second, third = pr.attempts
    assert first.applied and first.outcome == "reverted"
    assert (second.applied, second.outcome, second.apply_errors) == (False, "apply_failed", [line()])
    assert third.outcome == "build_ok" and len(refusals(loop)) == 1
    assert loop._library_hints(case("org.other")) == [line()]                    # another case is told too


def test_another_version_is_not_refused(cfg, tmp_path):
    loop, _fixer, pr = run(cfg, tmp_path, [adds(), adds(version=OLD), adds(WEB)], maven(good=(WEB,)))
    assert pr.ok and refusals(loop) == [] and pr.attempts[1].applied
    assert loop._missing_added_facts() == [line(v=OLD), line()]                  # the latest first


def test_a_repository_that_did_not_answer_is_not_remembered(cfg, tmp_path):
    late = f"Could not transfer artifact {GHOST}:jar:{NEW}: Connect timed out; could not resolve dependencies"
    loop, _fixer, _pr = run(cfg, tmp_path, [adds()], maven(late), rounds=2)
    assert loop._missing_added == {} and loop._library_hints(case("org.other")) == []


def test_a_missing_artifact_no_attempt_added_is_not_remembered(cfg, tmp_path):
    """The attempt adds one artifact; Maven misses another one, as it does for a dependency of a dependency."""
    def build(ws, call):
        return bad_build(not_found("org.other:transitive")) if WEB in _versions(ws) else bad_build(*case(PKG).errors)
    loop, _fixer, pr = run(cfg, tmp_path, [adds(WEB)], build, rounds=2)
    assert any(a.applied for a in pr.attempts) and loop._missing_added == {}


def test_a_module_of_the_project_is_not_remembered(cfg, tmp_path):
    loop, _fixer, _pr = run(cfg, tmp_path, [adds("com.x:demo", "1.0.0")], maven(gone=("com.x:demo",)), rounds=2)
    assert loop._added_deps and loop._missing_added == {}


@pytest.mark.parametrize("version,refused", [("", True), (NEW, True), (OLD, False), ("${v}", True)])
def test_how_the_version_is_written(cfg, tmp_path, version, refused):
    """Version-less counts as the same when the chain manages the version that was not found."""
    from sbmig.core.models import DecisionKind, FixAttempt, TriageDecision
    from sbmig.loop.fixloop import VersionResolver

    from .test_v21l_versions import _pom
    loop = fw_loop(cfg, tmp_path, reduced=False, upgraded=False)
    loop._version_resolver = VersionResolver({}, {"managed": {GHOST: NEW}})
    loop._missing_added[(*GHOST.split(":"), NEW)] = {NEW}
    pre, before = loop.ws.head(), loop.ws.read("pom.xml")
    loop.ws.write("pom.xml", _pom([(GHOST, version or None)]).replace(
        "<dependencies>", f"<properties><v>{NEW}</v></properties><dependencies>"))
    att = FixAttempt(id="a1", cluster_id="c1", phase=Phase.VERIFY, iteration=1, source="llm-edit",
                     decision=TriageDecision(cluster_id="c1", kind=DecisionKind.SCRIPT, rationale="t"))
    assert loop._missing_dependency_rejected(att, pre, ["pom.xml"], "edits") is refused
    assert (loop.ws.read("pom.xml") == before) is refused


def test_at_most_five_lines_and_none_without_a_memory(cfg, tmp_path):
    loop = fw_loop(cfg, tmp_path, reduced=False, upgraded=False)
    assert loop._missing_added_facts() == []
    for i in range(7):
        loop._missing_added[("g", f"a{i}", "1")] = {"1"}
    assert [x.split()[4] for x in loop._missing_added_facts()] == [f"g:a{i}:1" for i in (6, 5, 4, 3, 2)]
