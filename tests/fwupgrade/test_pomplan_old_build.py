"""An old build of the framework under another group id and another name (docs/INTERFACES.md "v2.1z-fs"): the pom plan
reads the jars and declares the official artifact whose jar holds the old jar's classes."""
from __future__ import annotations

import logging
from pathlib import Path

import pytest
from lxml import etree

from sbmig.build.fwindex import jar_classes
from sbmig.core.models import UpgradeInfo
from sbmig.fwupgrade.model import Summary, UpgradeOptions
from sbmig.fwupgrade.pipeline import check_result, upgrade_project
from sbmig.loop import upgrade as up
from sbmig.report import guide_ko, markdown
from tests.build.test_fwindex import jar_bytes
from tests.fwupgrade.test_modules import CORE, PARENT, G, core_match, dep, pom, write
from tests.fwupgrade.test_pomplan_group import (  # noqa: F401
    NS,
    TARGET,
    WEB,
    _cfg,
    bom,
    coords,
    facts,
    items,
    plan,
    rules,
)

TEAM = "com.example.team"
OLD, SEC = "example-fw", "example-fw-security"
NEW_CORE = [f"{G}.core.{x}" for x in ("Engine", "Context", "Loader", "Util")]


def jar(root: Path, g: str, a: str, v: str, classes: list[str]) -> Path:
    f = root.joinpath(*g.split("."), a, v, f"{a}-{v}.jar")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(jar_bytes(*(c.replace(".", "/") + ".class" for c in classes)))
    return f


class Repo:
    """Real jars in a Maven folder; the official core is there, `published` answers from the folder."""

    def __init__(self, root: Path, core=NEW_CORE):
        self.root, self.asked = root, []
        if core:
            self.add(G, CORE, TARGET, core)

    def add(self, g, a, v, classes):
        jar(self.root, g, a, v, classes)
        return self

    def published(self, g, a):
        return g == G and (a == CORE or self.root.joinpath(*g.split("."), a, TARGET).is_dir())

    def classes(self, g, a, v):
        self.asked.append((g, a, v))
        f = self.root.joinpath(*g.split("."), a, v, f"{a}-{v}.jar")
        names = jar_classes(f) if f.is_file() else None
        return None if names is None else frozenset(names)

    def facts(self, **kw):
        return facts(self.published, **{"jar_classes": self.classes, **kw})


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "m2")


@pytest.fixture
def app(tmp_path):
    return tmp_path / "app"


def same_as_today(app, rules, repo, **kw):  # noqa: F811
    now, today = plan(app, rules, repo.facts(**kw)), plan(app, rules, facts(repo.published))
    assert (now.files, items(now), now.counts) == (today.files, items(today), today.counts)
    return now


def one(data: bytes, a: str):
    return next(e for e in etree.fromstring(data).iter(f"{{{NS['m']}}}dependency")
                if e.findtext("m:artifactId", namespaces=NS) == a)


def replaced(a, target=CORE):
    return ("GROUP_CHANGED", "pom.xml", f"replaced: {TEAM}:{a}, {G}:{target}")


# a
def test_an_old_build_is_declared_as_the_artifact_that_holds_its_classes(app, repo, rules, caplog):  # noqa: F811
    caplog.set_level(logging.INFO)
    repo.add(TEAM, OLD, "1.0", [*NEW_CORE[:3], f"{G}.gone.Old"])
    write(app, "pom.xml", pom("shop", deps=dep(G, WEB, "1.0.0") + dep(TEAM, OLD, "1.0"),
                              managed=dep(G, CORE, "1.0.0")))
    p = plan(app, rules, repo.facts())
    assert coords(p.files["pom.xml"], False)[1] == (G, CORE, TARGET)
    assert items(p, "GROUP_CHANGED") == [replaced(OLD)]
    assert p.counts["groups_changed"] == 1
    assert (f"framework jar {TEAM}:{OLD}:1.0: 3 of 4 classes are in the upgraded framework ({CORE} 3): replaced by "
            f"{G}:{CORE}") in caplog.messages


# b
def test_below_the_share_the_plan_is_todays(app, repo, rules, caplog):  # noqa: F811
    caplog.set_level(logging.INFO)
    repo.add(TEAM, SEC, "1.0", [NEW_CORE[0], "x.A", "x.B"])
    write(app, "pom.xml", pom("shop", deps=dep(TEAM, CORE, "1.0.0") + dep(TEAM, SEC, "1.0")))
    p = same_as_today(app, rules, repo)
    assert ("REMOVED_MODULE", "pom.xml", f"{TEAM}:{SEC}") in items(p)
    assert (f"framework jar {TEAM}:{SEC}:1.0: 1 of 3 classes are in the upgraded framework ({CORE} 1): left as it "
            "is") in caplog.messages


def test_a_member_that_is_replaced_is_not_a_removed_module(app, repo, rules):  # noqa: F811
    repo.add(TEAM, SEC, "1.0", NEW_CORE[:2]).add(G, WEB, TARGET, [f"{G}.web.Page"])
    write(app, "pom.xml", pom("shop", deps=dep(TEAM, CORE, "1.0.0") + dep(TEAM, SEC, "1.0")))
    p = plan(app, rules, repo.facts())
    assert coords(p.files["pom.xml"], False)[0] == (G, CORE, TARGET) and not items(p, "REMOVED_MODULE")
    assert TEAM not in p.files["pom.xml"].decode()
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"{TEAM}:{CORE}"), replaced(SEC)]
    assert p.counts["groups_changed"] == 2


# c
def test_two_old_jars_of_one_list_leave_one_declaration(app, repo, rules):  # noqa: F811
    repo.add(TEAM, OLD, "1.0", NEW_CORE[:2]).add(TEAM, SEC, "1.1", NEW_CORE[2:])
    write(app, "pom.xml", pom("shop", packaging="pom", modules=["a"], managed=dep(G, CORE, "1.0.0")))
    write(app, "a/pom.xml", pom("a", parent=PARENT, deps=dep(TEAM, OLD, "1.0") + dep(TEAM, SEC, "1.1") + dep(G, WEB, "1")))
    p = plan(app, rules, repo.facts())
    assert [x for x in coords(p.files["a/pom.xml"]) if x[1] != WEB] == [(G, CORE, TARGET)]
    assert p.counts["groups_changed"] == 2


# d
def test_a_management_entry_and_its_version_less_use_move_together(app, repo, rules):  # noqa: F811
    repo.add(TEAM, OLD, "1.6", NEW_CORE)
    write(app, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"], props="<old.v>1.6</old.v>",
                              managed=dep(TEAM, OLD, "${old.v}")))
    write(app, "a/pom.xml", pom("a", parent=PARENT, deps=dep(TEAM, OLD)))
    write(app, "b/pom.xml", pom("b", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    p = plan(app, rules, repo.facts())
    assert (G, CORE, TARGET) in coords(p.files["pom.xml"], True)
    assert coords(p.files["a/pom.xml"], False) == [(G, CORE, "")]


def test_a_use_only_an_outside_pom_manages_gets_the_target(app, repo, rules):  # noqa: F811
    repo.add(TEAM, OLD, "1.0", NEW_CORE)
    write(app, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"]))
    write(app, "a/pom.xml", pom("a", parent=PARENT, deps=dep(TEAM, OLD, "1.0") + dep(G, CORE, "1.0.0")))
    write(app, "b/pom.xml", pom("b", parent=PARENT, deps=dep(TEAM, OLD)))
    p = plan(app, rules, repo.facts())
    assert coords(p.files["b/pom.xml"]) == [(G, CORE, TARGET)]
    # alone it is no candidate: its version is unknown
    write(app, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    repo.asked.clear()
    same_as_today(app, rules, repo)
    assert repo.asked == []


# e, f, i
def test_jars_are_asked_only_for_an_unpublished_framework_name_under_another_group(app, repo, rules):  # noqa: F811
    repo.add(G, WEB, TARGET, [f"{G}.web.Page"])
    write(app, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0") + dep(TEAM, WEB, "1.0.0") + dep(G, SEC, "1.0")
                              + dep(TEAM, "example-fwx", "1.0") + dep(TEAM, "other", "1.0")
                              + dep(TEAM, OLD, "1.0", "<type>pom</type>")
                              + dep(TEAM, OLD, "1.0", "<scope>system</scope>")))
    p = same_as_today(app, rules, repo)
    assert repo.asked == [] and (G, WEB, TARGET) in coords(p.files["pom.xml"])


def test_the_projects_own_artifact_is_no_candidate(app, repo, rules):  # noqa: F811
    write(app, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"]))
    write(app, "a/pom.xml", pom(OLD, group=TEAM, parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    write(app, "b/pom.xml", pom("b", parent=PARENT, deps=dep(TEAM, OLD, "1.0.0")))
    same_as_today(app, rules, repo)
    assert repo.asked == []


# g, k
def test_the_classifier_goes_and_scope_and_exclusions_stay(app, repo, rules):  # noqa: F811
    repo.add(TEAM, OLD, "1.0", NEW_CORE)
    ex = f"<exclusions><exclusion><groupId>{TEAM}</groupId><artifactId>{OLD}</artifactId></exclusion></exclusions>"
    write(app, "pom.xml", pom("shop", managed=dep(G, CORE, "1.0.0"), deps=dep(G, WEB, "1.0.0", ex) + dep(
        TEAM, OLD, "1.0", "<classifier>jdk</classifier><scope>provided</scope><optional>true</optional>" + ex)))
    data = plan(app, rules, repo.facts()).files["pom.xml"]
    el = [e for e in etree.fromstring(data).iter(f"{{{NS['m']}}}dependency") if e.find("m:scope", NS) is not None
          and e.findtext("m:artifactId", namespaces=NS) == CORE][0]
    assert el.find("m:classifier", NS) is None and el.findtext("m:scope", namespaces=NS) == "provided"
    assert el.findtext("m:optional", namespaces=NS) == "true"
    assert data.decode().count(f"<artifactId>{OLD}</artifactId>") == 2         # the two exclusions


def test_a_narrower_official_declaration_takes_the_wider_scope(app, repo, rules):  # noqa: F811
    repo.add(TEAM, OLD, "1.0", NEW_CORE)
    write(app, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0", "<scope>test</scope>") + dep(TEAM, OLD, "1.0")))
    data = plan(app, rules, repo.facts()).files["pom.xml"]
    assert [x for x in coords(data) if x[1] in (CORE, OLD)] == [(G, CORE, TARGET)]
    assert one(data, CORE).find("m:scope", NS) is None


# h
@pytest.mark.parametrize("case", ["no reader", "old", "core", "raises"])
def test_what_cannot_be_read_changes_nothing(app, tmp_path, rules, case, caplog):  # noqa: F811
    caplog.set_level(logging.INFO)
    repo = Repo(tmp_path / "m2", core=None if case == "core" else NEW_CORE)
    if case != "old":
        repo.add(TEAM, OLD, "1.0", NEW_CORE)
    write(app, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0") + dep(TEAM, OLD, "1.0")))
    kw = {"no reader": {"jar_classes": None}, "raises": {"jar_classes": lambda *a: 1 / 0}}.get(case, {})
    same_as_today(app, rules, repo, **kw)
    if case == "old":
        assert f"framework jar {TEAM}:{OLD}:1.0: not read" in caplog.messages


def test_several_versions_of_one_name_are_decided_together(app, repo, rules):  # noqa: F811
    repo.add(TEAM, OLD, "1.0", NEW_CORE).add(TEAM, OLD, "1.1", ["x.A", "x.B"])
    write(app, "pom.xml", pom("shop", packaging="pom", modules=["a"], deps=dep(TEAM, OLD, "1.0")))
    write(app, "a/pom.xml", pom("a", parent=PARENT, deps=dep(TEAM, OLD, "1.1") + dep(G, CORE, "1.0.0")))
    same_as_today(app, rules, repo)


# j
def test_the_most_hits_win_and_a_tie_goes_to_the_core(app, repo, rules):  # noqa: F811
    web = [f"{G}.web.{x}" for x in "ABC"]
    repo.add(G, "example-fw-a", TARGET, web).add(TEAM, OLD, "1.0", [NEW_CORE[0], *web])
    repo.add(TEAM, SEC, "1.0", [*NEW_CORE[:3], *web])
    write(app, "pom.xml", pom("shop", deps=dep(G, WEB, "1.0.0") + dep(TEAM, OLD, "1.0") + dep(TEAM, SEC, "1.0"),
                              managed=dep(G, CORE, "1.0.0")))
    p = plan(app, rules, repo.facts(family_names=(CORE, "example-fw-a")))
    assert items(p, "GROUP_CHANGED") == [replaced(OLD, "example-fw-a"), replaced(SEC)]


# 10 and the wall
def test_the_pipeline_counts_the_module_as_raised(app, repo, rules):  # noqa: F811
    repo.add(TEAM, OLD, "1.0", NEW_CORE)
    write(app, "pom.xml", pom("shop", packaging="pom", modules=["a", "b", "c"]))
    write(app, "a/pom.xml", pom("a", parent=PARENT, deps=dep(TEAM, OLD, "1.0")))
    write(app, "b/pom.xml", pom("b", parent=PARENT, deps=dep(G, CORE, "1.0.0")))
    write(app, "c/pom.xml", pom("c", parent=PARENT, deps=dep("com.example.shop", "a", "1.0.0")))
    res = upgrade_project(app, rules, UpgradeOptions(framework="Example", core_match=core_match, facts=repo.facts()))
    assert res.upgraded and not res.errors and check_result(app, res, rules) == []
    assert {r["path"]: r["changed"] for r in res.modules}["a"] == "true"
    assert {r["path"]: r["changed"] for r in res.modules}["c"] == "true"       # through a: only if a is really raised
    info = up.upgrade_info(res)
    assert up.declared_after_upgrade(f"{TEAM}:{OLD}", info, G) == f"{G}:{CORE}"
    assert isinstance(info, UpgradeInfo) and up.declared_after_upgrade(f"{TEAM}:{SEC}", info, G) == f"{TEAM}:{SEC}"


# l
def test_build_facts_reads_the_local_jar_first_then_the_lookup(cfg, bom, tmp_path, rules, monkeypatch):  # noqa: F811
    m2 = tmp_path / "m2"
    Repo(m2).add(G, WEB, TARGET, ["w.W"]).add(G, "other", TARGET, ["o.O"]).add(G, SEC, "1.0", ["s.S"])
    (m2.joinpath(*G.split(".")) / "example-fw-link").symlink_to(m2.joinpath(*G.split(".")) / WEB)

    class Remote:
        asked: list[tuple[str, str, str]] = []

        def versions(self, g, a):
            return [TARGET] if (g, a) == (G, CORE) else []

        def jar_bytes(self, g, a, v):
            self.asked.append((g, a, v))
            if a == "boom":
                raise OSError("down")
            return jar_bytes("r/R.class") if a == OLD else None

    s = Summary(framework=True, upgradable=True, group_id=G, core=CORE, current_version="1.0.0")
    f = up.build_facts(_cfg(cfg, G), Remote(), s, rules, m2).pom
    assert f.family_names == (CORE, WEB)
    assert f.jar_classes(G, WEB, TARGET) == frozenset({"w.W"}) and Remote.asked == []
    for _ in range(2):
        assert f.jar_classes(TEAM, OLD, "1.0") == frozenset({"r.R"}) and f.jar_classes(TEAM, "boom", "1") is None
        assert f.jar_classes(TEAM, "../x", "1") is None
    assert Remote.asked == [(TEAM, OLD, "1.0"), (TEAM, "boom", "1")]
    monkeypatch.setattr(up, "OLD_BUILD_MAX_JARS", 3)
    assert f.jar_classes(TEAM, OLD, "2") is None and len(Remote.asked) == 2
    monkeypatch.setattr(up, "OLD_BUILD_MAX_JARS", 40)
    monkeypatch.setattr(up, "OLD_BUILD_MAX_SECONDS", 0)
    assert f.jar_classes(TEAM, OLD, "2") is None and f.jar_classes(TEAM, OLD, "1.0") == frozenset({"r.R"})
    assert up.build_facts(_cfg(cfg), Remote(), s, rules, m2).pom.family_names == ()


# m
def test_both_reports_say_why():
    it = {"code": "GROUP_CHANGED", "file": "pom.xml", "what": f"replaced: {TEAM}:{OLD}, {G}:{CORE}"}
    assert markdown.upgrade_item(it) == (
        "`pom.xml`: an old build of the framework under another name: its classes are in the new framework's jar, so "
        f"the declaration now names that artifact (old, new) — `{TEAM}:{OLD}, {G}:{CORE}`")
    assert guide_ko._upgrade_item_ko(it, it["code"]) == (
        "- `pom.xml`: 예전 jar의 클래스가 새 프레임워크 jar에 들어 있어 그 아티팩트로 바꾼 선언(예전, 새 이름 순서) — "
        f"`{TEAM}:{OLD}, {G}:{CORE}`")
