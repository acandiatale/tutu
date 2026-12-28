"""v2.1z-fp: in a framework run `package <p> does not exist` is answered from the framework's jars
(docs/INTERFACES.md "v2.1z-fp"): which artifact holds `<p>`, or that none does and where the class is now."""
from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from sbmig.core.models import ErrorCluster, ErrorKind, FrameworkEvidence, FrameworkUse, JarCoordinate, Phase
from sbmig.loop import fixloop
from sbmig.loop.fixloop import VersionResolver
from tests.build.test_fwindex import jar_bytes

from .fakes import FakeFixer, answer, compile_error, journal_events, make_profile
from .test_v21l_versions import _pom, _versions, _ws, make_loop, missing, pom_build

G = "com.example.fw"
CORE, WEB, GHOST = f"{G}:example-fw-core", f"{G}:example-fw-web", f"{G}:example-fw-ghost"
OLD, NEW = "1.2.0", "2.0.0"
FOO = "src/main/java/com/x/Foo.java"
SRC = f"package com.x;\nimport {G}.old.Helper;\nclass Foo {{ broken }}\n"
CORE_CLASSES = (f"{G}.core.Engine", f"{G}.util.Helper")


class Lookup:
    """RepositoryLookup stand-in: `jars` = {g:a -> bytes}; records the jars asked."""

    def __init__(self, jars=None, versions=()):
        self.jars, self.asked, self._versions = jars or {}, [], list(versions)

    def jar_bytes(self, g, a, v):
        self.asked.append(f"{g}:{a}:{v}")
        return self.jars.get(f"{g}:{a}")

    def versions(self, g, a):
        return self._versions


def classes_jar(*fqcns: str) -> bytes:
    return jar_bytes(*(c.replace(".", "/") + ".class" for c in fqcns))


def put_jar(repo: Path, key: str, version: str, *fqcns: str) -> Path:
    g, a = key.split(":")
    f = repo.joinpath(*g.split("."), a, version, f"{a}-{version}.jar")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(classes_jar(*fqcns))
    return f


def fw_loop(cfg, tmp_path, *, managed=None, asis=None, upgraded=True, reduced=True, lookup=None, files=None,
            deps=None, fixer=None, build=None, patterns=(CORE,), profile=None):
    c = cfg.model_copy(deep=True)
    c.framework.artifacts = list(patterns)
    c.build.local_repo = str(tmp_path / "repo")
    ws = _ws(tmp_path, {"pom.xml": _pom(deps if deps is not None else [(CORE, NEW if upgraded else OLD)]), FOO: SRC,
                        **(files or {})})
    loop = make_loop(c, ws, fixer or FakeFixer(), build or pom_build())
    loop.profile = profile or make_profile()
    if reduced:
        loop.profile.framework = FrameworkUse(
            patterns=list(patterns), scope="jdk-jakarta", way="upgrade" if upgraded else "",
            evidence=[FrameworkEvidence(source="direct", artifact=CORE, version=OLD, where="pom.xml")])
        if upgraded:
            loop.upgrade = SimpleNamespace(upgraded=True, to_version=NEW, boot_version="4.1.0")
    loop._version_resolver = VersionResolver(asis or {}, {"managed": managed or {}}, repository=lambda: lookup)
    loop._repo_lookup, loop._repo_lookup_off = lookup, lookup is None
    return loop


def case(pkg: str, line: int = 2) -> ErrorCluster:
    e = compile_error(msg=f"package {pkg} does not exist", l2=f"compile|package_does_not_exist|{pkg}")
    e.file, e.line, e.module = FOO, line, "demo"
    return ErrorCluster(id=f"case:{pkg}", kind=ErrorKind.COMPILE, module="demo", errors=[e])


def guess(pkg: str, *arts: str) -> str:
    return f"managed artifacts under {G} (add the one that holds {pkg}, version-less): {', '.join(arts)}"


def infos(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records
            if r.levelno == logging.INFO and r.getMessage().startswith("framework classes:")]


# ------------------------------------------------------------------------------------------------ A. a jar holds it
def test_the_managed_artifact_that_holds_the_package_is_named(cfg, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    loop = fw_loop(cfg, tmp_path, managed={CORE: NEW, WEB: NEW, "org.other:lib": "1"})
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    put_jar(tmp_path / "repo", WEB, NEW, f"{G}.web.Page")
    want = [f"framework artifact {WEB} holds package {G}.web (read from its jar at {NEW}): add that artifact to the "
            "failing module's pom, version-less"]
    assert loop._package_facts(case(f"{G}.web")) == want
    assert loop._library_hints(case(f"{G}.web")) == want                       # it reaches the prompt section
    assert infos(caplog) == ["framework classes: indexed 2 jar(s), 3 package(s), 3 class(es)"]     # built once


def test_an_unmanaged_artifact_is_named_with_the_version_of_its_jar(cfg, tmp_path):
    loop = fw_loop(cfg, tmp_path, deps=[(CORE, NEW)])
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    assert loop._managed_keys() == set()
    assert loop._package_facts(case(f"{G}.core")) == [
        f"framework artifact {CORE} holds package {G}.core (read from its jar at {NEW}): add that artifact to the "
        f"failing module's pom at version {NEW}"]


def test_managed_is_asked_for_the_failing_module(cfg, tmp_path):
    """Another module's parent managing the artifact does not make a version-less entry valid here."""
    loop = fw_loop(cfg, tmp_path)
    loop._version_resolver = VersionResolver({}, {"by_module": {"com.x:demo": {"managed": {"a:b": "1"}},
                                                                "com.x:other": {"managed": {WEB: NEW}}}})
    put_jar(tmp_path / "repo", WEB, NEW, f"{G}.web.Page")
    [line] = loop._package_facts(case(f"{G}.web"))
    assert line.endswith(f"at version {NEW}")


def test_at_most_three_holders(cfg, tmp_path):
    keys = [f"{G}:example-fw-m{i}" for i in range(5)]
    loop = fw_loop(cfg, tmp_path, managed=dict.fromkeys(keys, NEW))
    for k in keys:
        put_jar(tmp_path / "repo", k, NEW, f"{G}.split.C")
    assert len(loop._package_facts(case(f"{G}.split"))) == 3


# ------------------------------------------------------------------------------------------------ B. no jar holds it
def test_a_package_no_jar_holds_is_said_so_and_the_class_is_located(cfg, tmp_path):
    """The company case: a managed group id is a prefix of the package and lists an artifact no repository has."""
    managed = {CORE: NEW, GHOST: NEW}
    loop = fw_loop(cfg, tmp_path, managed=managed)
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    out = loop._package_facts(case(f"{G}.old"))
    assert out == [f"no framework jar holds package {G}.old (jars read: example-fw-core {NEW}): do not add a dependency "
                   "for it",
                   f"class Helper is at {G}.util.Helper in {CORE}: change the import"]
    # without the jars the guess is what it was
    bare = fw_loop(cfg, tmp_path / "bare", managed=managed)
    assert bare._package_facts(case(f"{G}.old")) == [guess(f"{G}.old", "example-fw-core", "example-fw-ghost")]


def test_the_class_lines_are_bounded_and_an_unreadable_source_adds_none(cfg, tmp_path):
    loop = fw_loop(cfg, tmp_path, managed={CORE: NEW})
    put_jar(tmp_path / "repo", CORE, NEW, *(f"{G}.p{i}.Helper" for i in range(5)))
    assert len(loop._package_facts(case(f"{G}.old"))) == 1 + 3
    c = case(f"{G}.old")
    c.errors[0].file = "src/main/java/com/x/Gone.java"
    assert len(loop._package_facts(c)) == 1
    c.errors[0].file = "../../outside.java"
    assert len(loop._package_facts(c)) == 1
    assert len(loop._package_facts(case(f"{G}.old", line=3))) == 1              # that line uses no class of it


def test_the_jar_list_is_cut(cfg, tmp_path):
    keys = [f"{G}:example-fw-m{i:02d}" for i in range(10)]
    loop = fw_loop(cfg, tmp_path, managed=dict.fromkeys(keys, NEW))
    for k in keys:
        put_jar(tmp_path / "repo", k, NEW, f"{G}.a.A", f"{G}.b.B")
    assert f"example-fw-m07 {NEW}, … (+2)): do not add" in loop._package_facts(case(f"{G}.old"))[0]


def test_a_package_of_the_project_or_of_a_bundled_jar_keeps_the_old_line(cfg, tmp_path):
    """`do not add a dependency` would be false: a sibling module or a bundled jar holds the package."""
    own = f"{G}.app"
    prof = make_profile()
    prof.bundled_jars = [JarCoordinate(path="WEB-INF/lib/v.jar", provides=[f"{G}.vendor"], source="unknown"),
                         JarCoordinate(path="WEB-INF/lib/example-fw-core-1.2.0.jar", provides=[f"{G}.old"])]
    loop = fw_loop(cfg, tmp_path, managed={CORE: NEW}, profile=prof,
                   files={"lib/src/main/java/com/example/fw/app/A.java": f"package {own};\nclass A {{}}\n"})
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    assert loop._package_facts(case(own)) == [guess(own, "example-fw-core")]
    first, second = loop._package_facts(case(f"{G}.vendor"))
    assert first.startswith("the project bundles `WEB-INF/lib/v.jar`")          # the bundled lines come first
    assert second == guess(f"{G}.vendor", "example-fw-core")
    # the framework's own old jar in the tree is no reason to guess
    assert loop._package_facts(case(f"{G}.old"))[1].startswith(f"no framework jar holds package {G}.old ")


# ------------------------------------------------------------------------------------------------ C. as before
def test_a_package_outside_the_framework_keeps_the_managed_list(cfg, tmp_path):
    loop = fw_loop(cfg, tmp_path, managed={CORE: NEW, "org.other:lib": "1"})
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    assert loop._package_facts(case("org.other.x")) == [
        "managed artifacts under org.other (add the one that holds org.other.x, version-less): lib"]
    assert loop._package_facts(case("javax.servlet")) == []


def test_a_run_without_the_framework_scope_reads_no_jar(cfg, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    loop = fw_loop(cfg, tmp_path, managed={CORE: NEW}, reduced=False, lookup=Lookup())
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    monkeypatch.setattr("sbmig.build.fwindex.jar_classes", lambda s: pytest.fail("a jar was read"))
    for pkg in (f"{G}.core", f"{G}.old"):
        assert loop._package_facts(case(pkg)) == [guess(pkg, "example-fw-core")]
    assert loop._family_index() is None and infos(caplog) == [] and loop._repo_lookup.asked == []


# ------------------------------------------------------------------------------------------------ the index of a run
def test_an_artifact_whose_jar_is_nowhere_is_logged_once(cfg, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    loop = fw_loop(cfg, tmp_path, managed={CORE: NEW, GHOST: NEW}, lookup=Lookup())
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    loop._package_facts(case(f"{G}.core"))
    loop._package_facts(case(f"{G}.old"))
    assert infos(caplog) == [
        f"framework classes: {GHOST}:{NEW} not indexed (no jar in the local or remote repositories)",
        "framework classes: indexed 1 jar(s), 2 package(s), 2 class(es)"]


def test_a_jar_only_the_lookup_has_is_read_from_memory(cfg, tmp_path):
    lookup = Lookup({WEB: classes_jar(f"{G}.web.Page")})
    loop = fw_loop(cfg, tmp_path, managed={CORE: NEW, WEB: NEW}, lookup=lookup)
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    assert loop._package_facts(case(f"{G}.web"))[0].startswith(f"framework artifact {WEB} holds package {G}.web ")
    assert lookup.asked == [f"{WEB}:{NEW}"]                                     # the local jar was not asked for
    assert [p.name for p in (tmp_path / "repo").rglob("*.jar")] == [f"example-fw-core-{NEW}.jar"]


def test_the_lookup_is_capped_by_calls_and_by_time(cfg, tmp_path, monkeypatch, caplog):
    keys = [f"{G}:example-fw-m{i:02d}" for i in range(50)]
    lookup = Lookup()
    loop = fw_loop(cfg, tmp_path, managed=dict.fromkeys(keys, NEW), lookup=lookup)
    assert len(loop._family_candidates()) == fixloop.FW_INDEX_MAX_JARS
    assert loop._family_index().empty and len(lookup.asked) == fixloop.FW_INDEX_MAX_ASKS
    assert loop._package_facts(case(f"{G}.old"))[0].startswith("managed artifacts under ")     # empty index: as before
    caplog.set_level(logging.INFO)
    slow = Lookup()
    loop = fw_loop(cfg, tmp_path / "slow", managed=dict.fromkeys(keys, NEW), lookup=slow)
    clock = iter(range(0, 100_000, 25))
    monkeypatch.setattr(loop, "_mark", lambda what: None)
    monkeypatch.setattr(fixloop, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    loop._family_index()
    assert len(slow.asked) == 3                                                 # 25 s each: 75 s after the third
    assert any("60 seconds were spent on downloads" in x for x in infos(caplog))


def test_a_link_in_place_of_the_local_jar_is_not_followed(cfg, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    lookup = Lookup({CORE: classes_jar(*CORE_CLASSES)})
    loop = fw_loop(cfg, tmp_path, managed={CORE: NEW}, lookup=lookup)
    f = put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    real = f.rename(tmp_path / "real.jar")
    f.symlink_to(real)
    assert loop._family_index().empty and lookup.asked == []                    # RepositoryLookup would read the link
    assert infos(caplog)[0].endswith("not indexed (its path in the local repository is not a regular file)")


def test_the_same_artifact_id_under_two_group_ids_is_two_candidates(cfg, tmp_path):
    team = "org.team.upload"
    loop = fw_loop(cfg, tmp_path, managed={f"{team}:example-fw-web": "7", WEB: NEW, "a.b:unrelated": "1"})
    assert loop._family_candidates() == [(G, "example-fw-core", NEW), (G, "example-fw-web", NEW),
                                         (team, "example-fw-web", "7")]


# ------------------------------------------------------------------------- v2.1z-fr: the official group id only
TEAM = "org.team.upload"
T_CORE = f"{TEAM}:example-fw-core"


def team_loop(cfg, tmp_path, *, official=G, upgraded=True, jars=(), lookup=None, **kw):
    """A pom outside the project manages the core under a team's group id at the old version; its jar is local."""
    c = cfg.model_copy(deep=True)
    c.upgrade.group_id = official
    loop = fw_loop(c, tmp_path, managed={T_CORE: OLD}, upgraded=upgraded, deps=[(T_CORE, None)], lookup=lookup, **kw)
    put_jar(tmp_path / "repo", T_CORE, OLD, f"{G}.core.Engine", f"{G}.old.Helper")
    for key, v, *classes in jars:
        put_jar(tmp_path / "repo", key, v, *classes)
    return loop


@pytest.mark.parametrize("where", ["local", "lookup"])
def test_an_upgraded_run_names_the_official_group_id_only(cfg, tmp_path, caplog, where):
    caplog.set_level(logging.INFO)
    local = where == "local"
    loop = team_loop(cfg, tmp_path, jars=[(CORE, NEW, *CORE_CLASSES)] if local else [],
                     lookup=None if local else Lookup({CORE: classes_jar(*CORE_CLASSES)}))
    assert loop._family_candidates() == [(G, "example-fw-core", NEW), (TEAM, "example-fw-core", OLD)]
    assert loop._package_facts(case(f"{G}.core")) == [
        f"framework artifact {CORE} holds package {G}.core (read from its jar at {NEW}): add that artifact to the "
        f"failing module's pom at version {NEW}"]
    # only the old jar holds this one: the LLM is told where the class is now
    assert loop._package_facts(case(f"{G}.old")) == [
        f"no framework jar holds package {G}.old (jars read: example-fw-core {NEW}): do not add a dependency for it",
        f"class Helper is at {G}.util.Helper in {CORE}: change the import"]
    assert infos(caplog) == [
        f"framework classes: {T_CORE}:{OLD} left out (the upgraded framework is {CORE})",
        "framework classes: indexed 1 jar(s), 2 package(s), 2 class(es)"]


def test_the_team_jar_stays_when_the_official_one_is_nowhere(cfg, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    loop = team_loop(cfg, tmp_path, lookup=Lookup())
    [line] = loop._package_facts(case(f"{G}.core"))
    assert line.startswith(f"framework artifact {T_CORE} holds package {G}.core ") and line.endswith(", version-less")
    assert not any("left out" in x for x in infos(caplog))


def test_the_managed_version_of_the_official_key_wins_and_the_cut_comes_last(cfg, tmp_path, monkeypatch):
    loop = team_loop(cfg, tmp_path)
    loop._version_resolver = VersionResolver({}, {"managed": {CORE: "2.0.1", T_CORE: OLD, f"{TEAM}:example-fw-web": OLD}})
    want = [(G, "example-fw-core", "2.0.1"), (TEAM, "example-fw-core", OLD), (G, "example-fw-web", NEW),
            (TEAM, "example-fw-web", OLD)]
    assert loop._family_candidates() == want
    monkeypatch.setattr(fixloop, "FW_INDEX_MAX_JARS", 3)
    assert loop._family_candidates() == want[:3]


@pytest.mark.parametrize("kw", [{"upgraded": False}, {"official": ""}])
def test_without_an_applied_upgrade_or_the_setting_the_candidates_are_as_declared(cfg, tmp_path, caplog, kw):
    caplog.set_level(logging.INFO)
    loop = team_loop(cfg, tmp_path, **kw)
    assert loop._family_candidates() == [(TEAM, "example-fw-core", OLD)]
    loop._family_candidates = lambda: [(TEAM, "example-fw-core", OLD), (G, "example-fw-core", NEW)]
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    assert len(loop._family_index().jars) == 2 and not any("left out" in x for x in infos(caplog))
    [line] = loop._package_facts(case(f"{G}.core"))                             # one line per artifactId, the first
    assert line.startswith(f"framework artifact {T_CORE} ")


def test_versions_managed_then_upgraded_then_declared(cfg, tmp_path):
    deps = [(CORE, OLD), (WEB, "1.1.0"), (GHOST, None)]
    up = fw_loop(cfg, tmp_path, managed={CORE: "2.0.1"}, deps=deps)
    assert up._family_candidates() == [(G, "example-fw-core", "2.0.1"), (G, "example-fw-web", NEW),
                                       (G, "example-fw-ghost", NEW)]
    kept = fw_loop(cfg, tmp_path / "k", deps=deps, upgraded=False)
    assert kept._family_candidates() == [(G, "example-fw-core", OLD), (G, "example-fw-web", "1.1.0"),
                                         (G, "example-fw-ghost", "")]
    assert kept._family_index().empty                                           # no version, no jar: no exception


def test_without_a_declaration_the_evidence_of_the_analysis_is_used(cfg, tmp_path):
    kept = fw_loop(cfg, tmp_path, deps=[], upgraded=False)
    assert kept._family_candidates() == [(G, "example-fw-core", OLD)]
    up = fw_loop(cfg, tmp_path / "up", deps=[])
    up.cfg.upgrade.group_id = "com.example.official"
    assert up._family_candidates() == [("com.example.official", "example-fw-core", NEW)]


def test_a_failure_leaves_the_old_line(cfg, tmp_path, monkeypatch):
    loop = fw_loop(cfg, tmp_path, managed={CORE: NEW})
    monkeypatch.setattr(loop, "_family_candidates", lambda: 1 / 0)
    assert loop._package_facts(case(f"{G}.core")) == [guess(f"{G}.core", "example-fw-core")]


# ------------------------------------------------------------------------------------------------ the version fill
def add(key: str) -> dict:
    g, a = key.split(":")
    return {"op": "pom", "path": "pom.xml", "pom": {"add_dependency": {"group_id": g, "artifact_id": a}}}


@pytest.mark.parametrize("key,asis", [(WEB, {WEB: OLD}), (WEB, {}), (f"{G}:example-fw-base", {})])
def test_a_family_artifact_added_without_a_version_gets_the_version_of_its_jar(cfg, tmp_path, key, asis):
    """The resolver alone answers the as-is line (or the newest release), and it never answers for a framework artifact."""
    fixer = FakeFixer(scripts=[answer(edits=[add(key), {"op": "write", "path": FOO, "content": "class Foo { ok }\n"}])])
    loop = fw_loop(cfg, tmp_path, asis={"managed": asis}, lookup=Lookup(versions=["9.9.9"]), fixer=fixer,
                   patterns=(CORE, f"{G}:example-fw-base"), build=pom_build(broken_file=FOO))
    put_jar(tmp_path / "repo", CORE, NEW, *CORE_CLASSES)
    put_jar(tmp_path / "repo", key, NEW, f"{G}.web.Page")
    # only an artifact a pom or the chain names is a candidate; one a second pom of the project declares stands here
    found = [*loop._family_candidates(), (*key.split(":"), NEW)]
    loop._family_candidates = lambda: found
    if asis:
        assert loop._versions().resolve(key, "com.x:demo", allow_repository=True) == (OLD, "asis")
    pr = loop.run(Phase.VERIFY, "package", 3)
    assert pr.ok and _versions(loop.ws)[key] == NEW
    [ev] = [e for e in journal_events(loop.ws) if e["event"] == "version_filled"]
    assert ev["source"] == "framework-jar" and ev["version"] == NEW


def test_a_missing_version_of_a_family_artifact_is_the_version_of_its_jar(cfg, tmp_path):
    deps = [(CORE, NEW), (WEB, None)]

    def plan(where, **kw):
        loop = fw_loop(cfg, tmp_path / where, asis={"managed": {WEB: OLD}}, deps=deps, **kw)
        put_jar(tmp_path / where / "repo", WEB, NEW, f"{G}.web.Page")
        return loop._version_plan(ErrorCluster(id="c", kind=ErrorKind.POM_INVALID, errors=[missing(WEB)]))[0]
    assert plan("up") == [("pom.xml", G, "example-fw-web", NEW, "framework-jar")]
    assert plan("kept", upgraded=False) == [("pom.xml", G, "example-fw-web", OLD, "asis")]     # the as-is line is right


def test_other_artifacts_are_resolved_as_before_and_build_no_index(cfg, tmp_path):
    loop = fw_loop(cfg, tmp_path, managed={WEB: NEW})
    assert loop._family_version("commons-io:commons-io", "com.x:demo") is None
    assert loop._family_version(WEB, "com.x:demo") is None                      # managed: stays version-less
    assert "_family_idx" not in loop.__dict__
