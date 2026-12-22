"""A framework declared under another group id (docs/INTERFACES.md "v2.1z-ep"): a team re-published the framework's
jars under its own group id, where only old versions exist; the Boot line is published only under the framework's
own group id. With `upgrade.group_id` set, the target is looked up under that group id and the plan moves every
family element it raises to it. Empty: nothing changes.

The framework's own group id is the stand-in `com.example.fw`, the team's `com.example.sys`."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from lxml import etree

from sbmig.fwupgrade.model import COUNT_KEYS, ITEM_CODES, ITEM_NAMES_FIRST, PomFacts, Summary, UpgradeOptions
from sbmig.fwupgrade.modules import find_framework, read_tree, upgradable_summary
from sbmig.fwupgrade.pipeline import check_result, upgrade_project
from sbmig.fwupgrade.pomplan import GROUP_REASONS, core_published, plan_poms
from sbmig.fwupgrade.rules import load_rules
from sbmig.loop import upgrade as up
from sbmig.report import guide_ko, markdown, render_markdown
from sbmig.report.i18n import tr_line
from tests.fwupgrade.test_modules import CORE, PARENT, G, core_match, dep, pom, write
from tests.report.test_report_i18n import _wording_problems

SYS = "com.example.sys"
BOOT = "4.1.0"
TARGET = "2.0.0"
CLS = "legacy"
NS = {"m": "http://maven.apache.org/POM/4.0.0"}
WEB = "example-fw-web"
BATCH = "example-fw-batch"


@pytest.fixture
def plain():
    return load_rules("Example")


@pytest.fixture
def rules():
    return load_rules("Example", {"upgrade": {"group_id": G}})


def official_only(g: str, a: str) -> bool:
    """The repository: the target exists only under the framework's own group id."""
    return g == G


def facts(published=official_only, **kw) -> PomFacts:
    base = {"target_version": TARGET, "boot_version": BOOT, "java_version": "21", "published": published}
    base.update(kw)
    return PomFacts(**base)


def plan(root: Path, rules, f: PomFacts | None = None):
    s = upgradable_summary(root, rules, core_match)
    assert s.framework and s.upgradable, s.reason
    return plan_poms(root, s, rules, f or facts())


def items(p, code=None):
    return [(i.code, i.file, i.what) for i in p.items if code is None or i.code == code]


def coords(data: bytes, managed: bool | None = None) -> list[tuple[str, str, str]]:
    """(groupId, artifactId, version) of every dependency element, in document order."""
    root = etree.fromstring(data)
    out = []
    for el in root.iter(f"{{{NS['m']}}}dependency"):
        is_managed = el.getparent().getparent().tag.endswith("dependencyManagement")
        if managed is not None and is_managed != managed:
            continue
        out.append(tuple((el.findtext(f"m:{n}", default="", namespaces=NS) or "").strip()
                         for n in ("groupId", "artifactId", "version")))
    return out


def prop(data: bytes, name: str) -> str:
    return etree.fromstring(data).findtext(f"m:properties/m:{name}", default="", namespaces=NS)


# ------------------------------------------------------------------------------------------- setting empty / equal
def _trees(root: Path) -> list[Path]:
    """Trees of today's kinds, all under the framework's own group id."""
    out = []
    a = root / "explicit"
    write(a, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0") + dep(G, WEB, "1.0.0")))
    out.append(a)
    b = root / "reactor"
    write(b, "pom.xml", pom("shop", packaging="pom", modules=["a"],
                            props="<example-fw.version>1.0.0</example-fw.version>",
                            managed=dep(G, CORE, "${example-fw.version}")))
    write(b, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE) + dep(G, WEB)))
    out.append(b)
    c = root / "outside"
    write(c, "pom.xml", pom("shop", parent="<parent><groupId>com.example.corp</groupId><artifactId>corp-parent"
                                           "</artifactId><version>1.0</version></parent>",
                            deps=dep(G, CORE) + dep(G, WEB, "1.0.0", f"<classifier>{CLS}</classifier>")))
    out.append(c)
    return out


def test_setting_equal_to_the_declared_group_plans_as_today(tmp_path, plain, rules):
    for root in _trees(tmp_path):
        today = plan(root, plain, facts(lambda g, a: True))
        now = plan(root, rules, facts(lambda g, a: True))
        assert now.files == today.files and items(now) == items(today), root
        assert now.counts == today.counts and now.counts["groups_changed"] == 0


def test_setting_empty_keeps_the_declared_group(tmp_path, plain):
    # today's behaviour for a project under the team's group id: looked up and raised under that group id
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0")))
    asked = []

    def published(g, a):
        asked.append((g, a))
        return True
    p = plan(tmp_path, plain, facts(published))
    assert coords(p.files["pom.xml"]) == [(SYS, CORE, TARGET)]
    assert set(asked) == {(SYS, CORE)} and not items(p, "GROUP_CHANGED") and p.counts["groups_changed"] == 0


def test_the_summary_and_the_framework_know_both_group_ids(tmp_path, plain, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0") + dep(G, WEB, "1.0.0")))
    s = upgradable_summary(tmp_path, rules, core_match)
    assert (s.group_id, s.official_group_id, s.release_group()) == (SYS, G, G)
    fw = find_framework(read_tree(tmp_path, rules), core_match, rules)
    assert fw.member(SYS, CORE) and fw.member(G, WEB) and not fw.member("com.example.other", WEB)
    old = find_framework(read_tree(tmp_path, plain), core_match, plain)
    assert old.member(SYS, CORE) and not old.member(G, WEB)                # today's family: one group id
    assert upgradable_summary(tmp_path, plain, core_match).official_group_id == ""
    # declared equals configured: nothing to say
    assert Summary(group_id=G, core=CORE).release_group() == G


# ------------------------------------------------------------------------------------------- the core moves
def test_core_with_an_explicit_version(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0")))
    p = plan(tmp_path, rules)
    assert coords(p.files["pom.xml"]) == [(G, CORE, TARGET)]
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"{SYS}:{CORE}")]
    assert p.counts["groups_changed"] == 1 and p.counts["family_versions"] == 1
    assert not items(p, "REMOVED_MODULE")


def test_core_with_a_version_property(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", props="<fw.version>1.0.0</fw.version>",
                                   deps=dep(SYS, CORE, "${fw.version}")))
    data = plan(tmp_path, rules).files["pom.xml"]
    assert coords(data) == [(G, CORE, "${fw.version}")] and prop(data, "fw.version") == TARGET


def test_versionless_core_and_its_in_tree_management_move_together(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"], managed=dep(SYS, CORE, "1.0.0")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(SYS, CORE)))
    p = plan(tmp_path, rules)
    assert coords(p.files["pom.xml"], managed=True) == [(G, CORE, TARGET)]
    assert coords(p.files["a/pom.xml"]) == [(G, CORE, "")]
    assert sorted(items(p, "GROUP_CHANGED")) == [("GROUP_CHANGED", "a/pom.xml", f"{SYS}:{CORE}"),
                                                 ("GROUP_CHANGED", "pom.xml", f"{SYS}:{CORE}")]
    assert p.counts["groups_changed"] == 2


def test_versionless_core_under_an_outside_parent(tmp_path, rules):
    outside = ("<parent><groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId>"
               "<version>1.0</version></parent>")
    write(tmp_path, "pom.xml", pom("shop", parent=outside, deps=dep(SYS, CORE)))
    p = plan(tmp_path, rules)
    data = p.files["pom.xml"]
    # P2's entry is written under the framework's group id, and the dependency follows it
    assert (G, CORE, TARGET) in coords(data, managed=True)
    assert not any(g == SYS for g, _a, _v in coords(data))
    assert coords(data, managed=False)[0] == (G, CORE, "")
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"{SYS}:{CORE}")]


def test_the_framework_parent_and_the_dependencies_it_manages(tmp_path, rules):
    fw_parent = (f"<parent><groupId>{SYS}</groupId><artifactId>example-fw-parent</artifactId>"
                 "<version>1.0.0</version></parent>")
    write(tmp_path, "pom.xml", pom("shop", parent=fw_parent, deps=dep(SYS, CORE) + dep(SYS, WEB)))
    p = plan(tmp_path, rules)
    root = etree.fromstring(p.files["pom.xml"])
    assert root.findtext("m:parent/m:groupId", namespaces=NS) == G
    assert root.findtext("m:parent/m:version", namespaces=NS) == TARGET
    assert coords(p.files["pom.xml"], managed=False) == [(G, CORE, ""), (G, WEB, "")]
    assert p.counts["groups_changed"] == 3


def test_mixed_group_ids_are_one_family(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0") + dep(G, WEB, "1.0.0")))
    p = plan(tmp_path, rules)
    assert coords(p.files["pom.xml"]) == [(G, CORE, TARGET), (G, WEB, TARGET)]
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"{SYS}:{CORE}")]
    assert p.counts["family_versions"] == 2 and p.counts["groups_changed"] == 1


def test_a_member_not_published_under_the_official_group_stays(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0") + dep(SYS, BATCH, "1.0.0")))
    p = plan(tmp_path, rules, facts(lambda g, a: g == G and a == CORE))
    assert coords(p.files["pom.xml"]) == [(G, CORE, TARGET), (SYS, BATCH, "1.0.0")]
    assert items(p, "REMOVED_MODULE") == [("REMOVED_MODULE", "pom.xml", f"{SYS}:{BATCH}")]
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"{SYS}:{CORE}")]


def test_a_newer_pin_under_the_old_group_is_left_alone(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0") + dep(SYS, WEB, "3.1.0")))
    p = plan(tmp_path, rules)
    assert coords(p.files["pom.xml"]) == [(G, CORE, TARGET), (SYS, WEB, "3.1.0")]


# ------------------------------------------------------------------------------------------- the group id as a property
def test_a_group_property_all_of_whose_uses_move_is_changed(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", props=f"<fw.group>{SYS}</fw.group>",
                                   deps=dep("${fw.group}", CORE, "1.0.0") + dep("${fw.group}", WEB, "1.0.0")))
    p = plan(tmp_path, rules)
    data = p.files["pom.xml"]
    assert prop(data, "fw.group") == G
    assert coords(data) == [("${fw.group}", CORE, TARGET), ("${fw.group}", WEB, TARGET)]
    assert p.counts["groups_changed"] == 2


def test_a_group_property_with_a_use_that_stays_gets_literals(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", props=f"<fw.group>{SYS}</fw.group>",
                                   deps=dep("${fw.group}", CORE, "1.0.0") + dep("${fw.group}", BATCH, "1.0.0")))
    p = plan(tmp_path, rules, facts(lambda g, a: g == G and a == CORE))
    data = p.files["pom.xml"]
    assert prop(data, "fw.group") == SYS
    assert coords(data) == [(G, CORE, TARGET), ("${fw.group}", BATCH, "1.0.0")]


# ------------------------------------------------------------------------------------------- exclusion, duplicate
def test_an_exclusion_is_never_edited(tmp_path, rules):
    # D2: a team library built against the team's core excludes it; the library's own pom keeps declaring the old
    # coordinates, so the exclusion must keep naming them
    excl = (f"<exclusions><exclusion><groupId>{SYS}</groupId><artifactId>{CORE}</artifactId></exclusion>"
            "</exclusions>")
    lib = dep(SYS, "sys-common", "1.0.0", excl)
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0") + lib))
    p = plan(tmp_path, rules)
    data = p.files["pom.xml"]
    assert excl.encode() in data and lib.encode() in data                  # the exclusion's bytes are unchanged
    assert coords(data) == [(G, CORE, TARGET), (SYS, "sys-common", "1.0.0")]
    assert p.counts["groups_changed"] == 1
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"{SYS}:{CORE}")]


# D1: a family artifact under a third group id (neither the core's nor the configured one)
def test_a_family_module_under_a_third_group_is_moved_when_published(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0") + dep(SYS, WEB, "1.0.0")))
    p = plan(tmp_path, rules)
    assert coords(p.files["pom.xml"]) == [(G, CORE, TARGET), (G, WEB, TARGET)]
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"{SYS}:{WEB}")]
    assert p.counts["groups_changed"] == 1 and p.counts["family_versions"] == 2


def test_a_family_name_under_a_third_group_not_published_is_left_alone(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0") + dep(SYS, WEB, "1.0.0")))
    p = plan(tmp_path, rules, facts(lambda g, a: g == G and a == CORE))
    assert coords(p.files["pom.xml"]) == [(G, CORE, TARGET), (SYS, WEB, "1.0.0")]
    assert [i for i in items(p) if i[0] != "NOT_WEB"] == [] and p.counts["groups_changed"] == 0


def test_a_third_group_versionless_module_follows_its_management(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"],
                                   managed=dep(G, CORE, "1.0.0") + dep(SYS, WEB, "1.0.0")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE) + dep(SYS, WEB)))
    p = plan(tmp_path, rules)
    assert coords(p.files["pom.xml"], managed=True) == [(G, CORE, TARGET), (G, WEB, TARGET)]
    assert coords(p.files["a/pom.xml"]) == [(G, CORE, ""), (G, WEB, "")]


def test_setting_empty_leaves_a_third_group_alone(tmp_path, plain):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0") + dep(SYS, WEB, "1.0.0")))
    p = plan(tmp_path, plain, facts(lambda g, a: True))
    assert coords(p.files["pom.xml"]) == [(G, CORE, TARGET), (SYS, WEB, "1.0.0")]
    assert [i for i in items(p) if i[0] != "NOT_WEB"] == []


def test_a_duplicate_after_the_move_is_deleted_and_named(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0") + dep(G, CORE, "1.5.0")))
    p = plan(tmp_path, rules)
    assert coords(p.files["pom.xml"]) == [(G, CORE, TARGET)]
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"merged: {SYS}:{CORE}")]
    assert p.counts["groups_changed"] == 1


# D3: which of two equal-key declarations stays
def _twice(extra_sys: str, extra_fw: str, sys_first: bool) -> str:
    a, b = dep(SYS, CORE, "1.0.0", extra_sys), dep(G, CORE, "1.0.0", extra_fw)
    return pom("shop", deps=a + b if sys_first else b + a)


def _left(data: bytes) -> list[tuple[str, str, str, str, str]]:
    root = etree.fromstring(data)
    return [(e.findtext("m:groupId", namespaces=NS), e.findtext("m:version", namespaces=NS),
             e.findtext("m:scope", default="", namespaces=NS), e.findtext("m:optional", default="", namespaces=NS),
             ",".join(x.text for x in e.iterfind("m:exclusions/m:exclusion/m:artifactId", namespaces=NS)))
            for e in root.iterfind(".//m:dependency", namespaces=NS)]


EXCL = lambda *names: ("<exclusions>" + "".join(
    f"<exclusion><groupId>org.x</groupId><artifactId>{n}</artifactId></exclusion>" for n in names) + "</exclusions>")


@pytest.mark.parametrize("sys_first", [True, False])
@pytest.mark.parametrize("extra_sys, extra_fw, left, reason", [
    # the moved compile one covers the official test one: the test one goes
    ("", "<scope>test</scope>", [(G, TARGET, "", "", "")], "merged"),
    # the official compile one covers the moved test one: the moved one goes
    ("<scope>test</scope>", "", [(G, TARGET, "", "", "")], "merged"),
    # an optional one does not cover a plain one; the plain one covers it
    ("", "<optional>true</optional>", [(G, TARGET, "", "", "")], "merged"),
    # fewer exclusions cover more: the one with the subset stays
    (EXCL("a"), EXCL("a", "b"), [(G, TARGET, "", "", "a")], "merged"),
    # provided and runtime do not cover each other: both stay
    ("<scope>provided</scope>", "<scope>runtime</scope>", None, "duplicate"),
])
def test_two_declarations_after_the_move(tmp_path, rules, sys_first, extra_sys, extra_fw, left, reason):
    write(tmp_path, "pom.xml", _twice(extra_sys, extra_fw, sys_first))
    p = plan(tmp_path, rules)
    got = _left(p.files["pom.xml"])
    if left is None:
        assert sorted(got) == sorted([(G, TARGET, "provided", "", ""), (G, TARGET, "runtime", "", "")])
    else:
        assert got == left
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"{reason}: {SYS}:{CORE}")]
    assert p.counts["groups_changed"] == 1


def test_management_entries_follow_the_same_rule(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", managed=dep(SYS, CORE, "1.0.0") + dep(G, CORE, "1.0.0",
                                                                                "<scope>test</scope>"),
                                   deps=dep(SYS, CORE)))
    p = plan(tmp_path, rules)
    assert [(g, v, s) for g, v, s, _o, _e in _left(p.files["pom.xml"])] == [(G, TARGET, ""), (G, None, "")]


# ------------------------------------------------------------------------------------------- classifier (P2c)
def test_a_classifier_element_moves_and_p2c_asks_under_the_official_group(tmp_path, rules):
    asked = []

    def jar_state(g, a, v, c):
        asked.append((g, a, v, c))
        return "found" if c is None else "absent"
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0", f"<classifier>{CLS}</classifier>")))
    p = plan(tmp_path, rules, facts(jar_state=jar_state))
    data = p.files["pom.xml"]
    assert coords(data) == [(G, CORE, TARGET)] and b"<classifier>" not in data
    assert asked and {g for g, *_ in asked} == {G}
    assert items(p, "CLASSIFIER_REMOVED") == [("CLASSIFIER_REMOVED", "pom.xml", f"{G}:{CORE}:{CLS}")]
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"{SYS}:{CORE}")]


def test_a_property_moved_classifier_element_is_asked_under_the_official_group(tmp_path, rules):
    asked = []

    def jar_state(g, a, v, c):
        asked.append(g)
        return "found"
    write(tmp_path, "pom.xml", pom("shop", props=f"<fw.group>{SYS}</fw.group>",
                                   deps=dep("${fw.group}", CORE, "1.0.0", f"<classifier>{CLS}</classifier>")))
    p = plan(tmp_path, rules, facts(jar_state=jar_state))
    assert asked == [G] and prop(p.files["pom.xml"], "fw.group") == G


# ------------------------------------------------------------------------------------------- pipeline, journal
def test_the_pipeline_counts_and_items_pass_the_wall(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0")))
    res = upgrade_project(tmp_path, rules, UpgradeOptions(framework="Example", core_match=core_match,
                                                          facts=facts()))
    assert res.upgraded and not res.errors, (res.reason, res.errors)
    before = [(i.code, i.file, i.what) for i in res.items]
    assert check_result(tmp_path, res, rules) == []
    assert [(i.code, i.file, i.what) for i in res.items] == before
    info = up.upgrade_info(res)
    assert {"code": "GROUP_CHANGED", "file": "pom.xml", "what": f"{SYS}:{CORE}"} in info.items
    assert info.counts["groups_changed"] == 1


def test_the_journal_counts_carry_the_key_at_zero(tmp_path, plain):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0")))
    res = upgrade_project(tmp_path, plain, UpgradeOptions(framework="Example", core_match=core_match,
                                                          facts=facts(lambda g, a: True)))
    assert res.upgraded and res.counts["groups_changed"] == 0


def test_core_published_asks_under_the_official_group():
    asked = []
    f = facts(lambda g, a: asked.append((g, a)) or g == G)
    assert core_published(Summary(group_id=SYS, core=CORE, official_group_id=G), f)
    assert not core_published(Summary(group_id=SYS, core=CORE), f)
    assert asked == [(G, CORE), (SYS, CORE)]


def test_a_core_missing_under_the_official_group_is_named_with_it(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0")))
    res = upgrade_project(tmp_path, rules, UpgradeOptions(framework="Example", core_match=core_match,
                                                          facts=facts(lambda g, a: False)))
    assert not res.upgraded and res.reason.startswith(f"{G}:{CORE} has no release at {TARGET}")


# ------------------------------------------------------------------------------------------- config
def test_the_setting_is_validated_and_reaches_the_rules():
    from pydantic import ValidationError

    from sbmig.core.config import UpgradeConfig
    assert UpgradeConfig().group_id == "" and "group_id" not in (UpgradeConfig().overlay().get("upgrade") or {})
    assert UpgradeConfig(group_id=f" {G} ").group_id == G
    assert UpgradeConfig(group_id=G).overlay()["upgrade"]["group_id"] == G
    for bad in ("com example", "com..example", ".com", "com.", "com/example", "com:example", 3):
        with pytest.raises(ValidationError):
            UpgradeConfig(group_id=bad)


# ------------------------------------------------------------------------------------------- build_facts
class Lookup:
    def __init__(self, table: dict[str, list[str]]):
        self.table = table
        self.asked: list[tuple[str, str]] = []

    def versions(self, g, a):
        self.asked.append((g, a))
        return list(self.table.get(f"{g}:{a}", []))


@pytest.fixture
def bom(monkeypatch):
    from sbmig.build import boot_bom
    facts_ = boot_bom.BootBomFacts(version=BOOT, managed={}, properties={}, sources=["fake"])
    monkeypatch.setattr(boot_bom, "load_boot_bom_facts", lambda cfg, version=None: facts_)


def _cfg(cfg, official: str = ""):
    c = cfg.model_copy(deep=True)
    c.upgrade.min_version = TARGET
    c.upgrade.group_id = official
    c.upgrade.versions = {}
    return c


TABLE = {f"{SYS}:{CORE}": ["0.9.0", "1.0.0"], f"{G}:{CORE}": ["1.0.0", TARGET]}
SUMMARY = Summary(framework=True, upgradable=True, group_id=SYS, core=CORE, current_version="1.0.0")


def test_build_facts_looks_up_the_official_group(cfg, bom, tmp_path):
    lk = Lookup(TABLE)
    f = up.build_facts(_cfg(cfg, G), lk, SUMMARY, load_rules("Example"), tmp_path / "m2")
    assert f.problem == "" and f.target == TARGET
    assert (G, CORE) in lk.asked and (SYS, CORE) not in lk.asked
    assert f.pom.published(G, CORE)


SENT_EMPTY = (f"{SYS}:{CORE} 1.0.0 (the newest release in the repository set) is below upgrade.min_version {TARGET} — "
              f"the project declares the framework as {SYS}:{CORE}; publish {SYS}:{CORE} {TARGET} or later, set "
              "upgrade.version / upgrade.min_version, or set upgrade.group_id when the framework is published under "
              "another group id")
KO_EMPTY = (f"프로젝트가 프레임워크를 `{SYS}:{CORE}` 이름으로 선언하고 있고, 올릴 버전으로 찾은 값은 1.0.0(저장소의 최신 "
            f"릴리스)입니다. Spring Boot를 지원하는 첫 버전(upgrade.min_version {TARGET})보다 낮아 올릴 수 없습니다. "
            "프레임워크가 다른 groupId로 배포된다면 upgrade.group_id에 그 groupId를 지정해 주세요. 아니면 "
            f"`{SYS}:{CORE}` {TARGET} 이상을 저장소에 배포하거나 upgrade.version, upgrade.min_version을 맞춰 주세요.")


def test_the_floor_refusal_without_the_setting_names_it(cfg, bom, tmp_path):
    f = up.build_facts(_cfg(cfg), Lookup(TABLE), SUMMARY, load_rules("Example"), tmp_path / "m2")
    assert f.problem == SENT_EMPTY and f.pom is None
    ko = tr_line("ko", up.UNAVAILABLE_PREFIX + f.problem)
    assert ko.endswith(KO_EMPTY), ko
    assert not _wording_problems(KO_EMPTY)


def test_the_floor_refusal_with_the_setting_names_the_official_key(cfg, bom, tmp_path):
    table = {f"{G}:{CORE}": ["1.0.0", "1.5.0"]}
    f = up.build_facts(_cfg(cfg, G), Lookup(table), SUMMARY, load_rules("Example"), tmp_path / "m2")
    assert f.problem == (f"{G}:{CORE} 1.5.0 (the newest release in the repository set) is below upgrade.min_version "
                         f"{TARGET} — publish {G}:{CORE} {TARGET} or later, or set upgrade.version / "
                         "upgrade.min_version")
    assert "group_id" not in f.problem
    ko = tr_line("ko", up.UNAVAILABLE_PREFIX + f.problem)
    assert ko.endswith(f"올릴 버전 1.5.0(저장소의 최신 릴리스)이 upgrade.min_version {TARGET}보다 낮습니다({G}:{CORE}). "
                       f"{G}:{CORE} {TARGET} 이상을 저장소에 배포하거나 upgrade.version, upgrade.min_version을 맞춰 "
                       "주세요."), ko


def test_the_floor_refusal_of_a_pinned_version(cfg, bom, tmp_path):
    c = _cfg(cfg)
    c.upgrade.version = "1.5.0"
    f = up.build_facts(c, Lookup(TABLE), SUMMARY, load_rules("Example"), tmp_path / "m2")
    assert f.problem.startswith(f"{SYS}:{CORE} 1.5.0 (upgrade.version) is below") and "upgrade.group_id" in f.problem
    ko = tr_line("ko", up.UNAVAILABLE_PREFIX + f.problem)
    assert "1.5.0(upgrade.version에 지정한 값)입니다" in ko and "upgrade.group_id" in ko


# ------------------------------------------------------------------------------------------- reports
GROUP_ITEM = {"code": "GROUP_CHANGED", "file": "pom.xml", "what": f"{SYS}:{CORE}"}
MERGED_ITEM = {"code": "GROUP_CHANGED", "file": "a/pom.xml", "what": f"merged: {SYS}:{CORE}"}
EN_LINES = {
    "moved": f"`pom.xml`: declared before as `{SYS}:{CORE}`",
    "merged": f"`a/pom.xml`: declared twice after the change: only the declaration that covers the other was kept "
              f"— `{SYS}:{CORE}`",
    "duplicate": f"`a/pom.xml`: declared twice after the change with different scope, optional flag or exclusions: "
                 f"both declarations were kept; remove one — `{SYS}:{CORE}`",
}
KO_LINES = {
    "moved": f"- `pom.xml`: 예전 선언 `{SYS}:{CORE}`",
    "merged": f"- `a/pom.xml`: 바꾼 뒤 같은 선언이 둘이 되어 다른 쪽을 포함하는 선언 하나만 남긴 선언 — `{SYS}:{CORE}`",
    "duplicate": f"- `a/pom.xml`: 바꾼 뒤 같은 선언이 둘인데 scope, optional, exclusion이 서로 달라 둘 다 두었습니다. "
                 f"하나를 지워 주세요(`{SYS}:{CORE}`).",
}


def test_codes_reasons_and_counts_have_words_in_both_languages():
    assert "GROUP_CHANGED" in ITEM_CODES and "GROUP_CHANGED" in ITEM_NAMES_FIRST
    assert "groups_changed" in COUNT_KEYS
    for code in GROUP_REASONS:
        assert code in markdown.UPGRADE_REASONS_EN and code in guide_ko.UPGRADE_REASONS_KO
        assert not _wording_problems(guide_ko.UPGRADE_REASONS_KO[code])
    assert "GROUP_CHANGED" in markdown.UPGRADE_NAMES_EN and "GROUP_CHANGED" in guide_ko.UPGRADE_NAMES_KO
    ko_group = next(g for g in guide_ko.UPGRADE_GROUPS_KO if g[0] == "GROUP_CHANGED")
    assert not _wording_problems(ko_group[2])


def test_item_lines_in_both_languages():
    dup = {**MERGED_ITEM, "what": f"duplicate: {SYS}:{CORE}"}
    for key, it in (("moved", GROUP_ITEM), ("merged", MERGED_ITEM), ("duplicate", dup)):
        assert markdown.upgrade_item(it) == EN_LINES[key]
        assert guide_ko._upgrade_item_ko(it, it["code"]) == KO_LINES[key]


def _report(items_, counts):
    from tests.report.test_framework_upgrade_report import info, report
    return report(up=info(items=items_, items_total=len(items_), counts=counts))


def test_both_reports_show_the_group_and_the_count():
    r = _report([GROUP_ITEM], {"poms": 1, "family_versions": 1, "groups_changed": 1})
    en, ko = render_markdown(r, "en"), render_markdown(r, "ko")
    assert "framework group ids changed 1" in en
    assert "Framework dependencies moved to the framework's group id" in en and EN_LINES["moved"] in en
    assert "if the jar under the old group id was the project's own modified build" in en
    assert "| 공식 groupId로 바꾼 프레임워크 선언 | 1 |" in ko
    assert "**프레임워크 공식 groupId로 바꾼 의존성 (1건)**" in ko and KO_LINES["moved"] in ko
    assert "예전 groupId의 jar가 자체 수정본이었다면" in ko
    assert "GROUP_CHANGED" not in ko


def test_a_run_without_the_new_items_renders_as_before():
    base = {"poms": 2, "family_versions": 2}
    without = _report([], base)
    zeros = _report([], {**base, "groups_changed": 0})
    assert render_markdown(without, "en") == render_markdown(zeros, "en")
    assert render_markdown(without, "ko") == render_markdown(zeros, "ko")
    assert "group id" not in render_markdown(without, "en")


# ------------------------------------------------------------------------------------------- real Maven
def _maven(tmp_path: Path):
    """resolve(project, goal, extra) -> (exit, output) for real Maven offline with a fresh local repository holding
    `com.example.sys:example-fw-core:1.0.0` (a copy of the stand-in 1.0.0) and the developer's repository as a
    read-only tail; skips when Maven, JDK 21 or the stand-in is missing."""
    import subprocess

    from sbmig.build import mvn as mvnmod
    from sbmig.core.config import load_config
    from tests.fwupgrade.test_pomplan_maven import _jdk21
    if shutil.which("mvn") is None:
        pytest.skip("Maven (mvn) is not on PATH")
    jdk = _jdk21()
    if jdk is None:
        pytest.skip("no JDK 21 (set JAVA21_HOME)")
    cfg = load_config(overrides={"artifacts": {"parent": {"group_id": "g", "artifact_id": "a"}},
                                 "build": {"mvn": "mvn", "java_home": jdk}})
    tail = mvnmod.local_repo_path(cfg)
    src = tail / "com/example/fw" / CORE
    for v in ("1.0.0", TARGET):
        if not (src / v / f"{CORE}-{v}.jar").is_file():
            pytest.skip(f"{G}:{CORE}:{v} is not in {tail} (run fixtures/libs/install.sh)")
    if (tail / "com/example/sys").exists():
        pytest.skip(f"{tail} already holds {SYS}")
    for need in ("org/apache/maven/plugins/maven-dependency-plugin/3.8.1",):
        if not (tail / need).is_dir():
            pytest.skip(f"{tail} lacks {need}")
    fresh = tmp_path / "m2"
    # the team's re-upload: the old version only, under its own group id
    d = fresh / "com/example/sys" / CORE / "1.0.0"
    d.mkdir(parents=True)
    shutil.copyfile(src / "1.0.0" / f"{CORE}-1.0.0.jar", d / f"{CORE}-1.0.0.jar")
    (d / f"{CORE}-1.0.0.pom").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<project xmlns="http://maven.apache.org/POM/4.0.0">'
        f"<modelVersion>4.0.0</modelVersion><groupId>{SYS}</groupId><artifactId>{CORE}</artifactId>"
        "<version>1.0.0</version></project>\n", encoding="utf-8")

    # the team's web module and a team library (not family), both built against the team's core
    sys_core = ("<dependencies><dependency><groupId>com.example.sys</groupId><artifactId>example-fw-core</artifactId>"
                "<version>1.0.0</version></dependency></dependencies>")
    for a, jar in ((WEB, tail / "com/example/fw" / WEB / "1.0.0" / f"{WEB}-1.0.0.jar"),
                   ("sys-common", src / "1.0.0" / f"{CORE}-1.0.0.jar")):
        if not jar.is_file():
            continue
        d = fresh / "com/example/sys" / a / "1.0.0"
        d.mkdir(parents=True)
        shutil.copyfile(jar, d / f"{a}-1.0.0.jar")
        (d / f"{a}-1.0.0.pom").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<project xmlns="http://maven.apache.org/POM/4.0.0">'
            f"<modelVersion>4.0.0</modelVersion><groupId>{SYS}</groupId><artifactId>{a}</artifactId>"
            f"<version>1.0.0</version>{sys_core}</project>\n", encoding="utf-8")

    def resolve(project: Path, goal: str = "resolve", extra: tuple = ()) -> tuple[int, str]:
        cmd = mvnmod.with_project_mvn(cfg, mvnmod.base_command(cfg) + [
            "-o", "-B", f"-Dmaven.repo.local={fresh}", f"-Dmaven.repo.local.tail={tail}",
            f"org.apache.maven.plugins:maven-dependency-plugin:3.8.1:{goal}", *extra], project, top=project)
        cp = subprocess.run(cmd, cwd=str(project), check=False, env=mvnmod.mvn_env(cfg), capture_output=True,
                            timeout=200, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        return cp.returncode, cp.stdout + cp.stderr

    def published(g: str, a: str, v: str) -> bool:
        # what the repository set holds: the fresh repository first, then the developer's
        return any((r / Path(*g.split(".")) / a / v / f"{a}-{v}.jar").is_file() for r in (fresh, tail))
    return resolve, published, fresh


TREE = pom("shop", deps=dep(SYS, CORE, "1.0.0"))


@pytest.mark.integration
def test_after_the_plan_maven_resolves_the_official_core(tmp_path, rules):
    resolve, published, fresh = _maven(tmp_path)
    project = tmp_path / "p"
    write(project, "pom.xml", TREE)
    code, log = resolve(project)
    assert code == 0, log[-3000:]                              # as uploaded: the team's 1.0.0 resolves
    p = plan(project, rules, facts(lambda g, a: published(g, a, TARGET)))
    for rel, data in p.files.items():
        (project / rel).write_bytes(data)
    out = tmp_path / "deps.txt"
    code, log = resolve(project, "list", (f"-DoutputFile={out}", "-DexcludeTransitive=true"))
    assert code == 0, log[-4000:]
    listed = out.read_text(encoding="utf-8")
    assert f"{G}:{CORE}:jar:{TARGET}" in listed and SYS not in listed, listed
    assert not (fresh / "com/example/sys" / CORE / TARGET).exists()


@pytest.mark.integration
def test_without_the_setting_the_facts_refuse_with_the_new_sentence(tmp_path, cfg, bom):
    _resolve, published, _fresh = _maven(tmp_path)
    project = tmp_path / "p"
    write(project, "pom.xml", TREE)
    plain = load_rules("Example")
    s = upgradable_summary(project, plain, core_match)

    class RepoLookup:
        """The repository set as Maven sees it: the versions present under each group id."""

        def versions(self, g, a):
            return [v for v in ("1.0.0", TARGET) if published(g, a, v)]
    f = up.build_facts(_cfg(cfg), RepoLookup(), s, plain, tmp_path / "m2")
    assert f.problem.startswith(f"{SYS}:{CORE} 1.0.0 (the newest release in the repository set) is below "
                                f"upgrade.min_version {TARGET} — the project declares the framework as {SYS}:{CORE};")
    assert "upgrade.group_id" in f.problem
    good = up.build_facts(_cfg(cfg, G), RepoLookup(), s, load_rules("Example", {"upgrade": {"group_id": G}}),
                          tmp_path / "m2")
    assert good.problem == "" and good.target == TARGET


@pytest.mark.integration
def test_a_third_group_module_and_an_excluding_library_resolve_one_core(tmp_path, rules):
    """D1 and D2 on real Maven: core under the framework's group id, the team's web module under its own group id,
    and a team library that excludes the team's core. After the plan only the framework's 2.0.0 core is resolved."""
    resolve, published, _fresh = _maven(tmp_path)
    if not published(SYS, WEB, "1.0.0") or not published(G, WEB, TARGET):
        pytest.skip(f"the stand-in {WEB} 1.0.0 / {TARGET} is not in the local repository")
    excl = (f"<exclusions><exclusion><groupId>{SYS}</groupId><artifactId>{CORE}</artifactId></exclusion>"
            "</exclusions>")
    project = tmp_path / "p"
    write(project, "pom.xml", pom("shop", deps=dep(G, CORE, "1.0.0") + dep(SYS, WEB, "1.0.0")
                                  + dep(SYS, "sys-common", "1.0.0", excl)))
    p = plan(project, rules, facts(lambda g, a: published(g, a, TARGET)))
    for rel, data in p.files.items():
        (project / rel).write_bytes(data)
    assert excl.encode() in p.files["pom.xml"]
    out = tmp_path / "deps.txt"
    code, log = resolve(project, "list", (f"-DoutputFile={out}",))
    assert code == 0, log[-4000:]
    listed = out.read_text(encoding="utf-8")
    assert f"{G}:{CORE}:jar:{TARGET}" in listed and f"{G}:{WEB}:jar:{TARGET}" in listed, listed
    assert f"{SYS}:{CORE}" not in listed and f"{SYS}:{WEB}" not in listed, listed
