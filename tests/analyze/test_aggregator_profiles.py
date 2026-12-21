"""v2.1z-em: in a tree without a root pom, intake reads `<modules>` declared inside `<profiles>`.

A pom another pom lists in a profile is not a top pom; the generated root pom also lists the poms only
profiles reach; a pom with the same `groupId:artifactId` as one already reached is not listed; a tree
without profile `<modules>` is planned as before. For the run the profile `<modules>`
of the poms involved are set aside (`set_aside_profile_modules`) and put back at the end
(`put_back_profile_modules`); the default reach is main `<modules>` only; all or nothing
(`profile_not_set_aside`). The text functions themselves: `tests/analyze/test_profile_modules.py`."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from sbmig.analyze.aggregator import (
    aggregator_pom_text,
    dedupe_reactor,
    no_root_pom_reason,
    plan_aggregator,
    put_back_profile_modules,
    reactor_duplicates,
    reactor_followups,
    set_aside_profile_modules,
    top_poms,
    write_aggregator,
)
from sbmig.analyze.analyzer import PathView

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "fixtures" / "projects" / "rootless-profile-modules"
SIBLING = REPO / "fixtures" / "projects" / "sibling-aggregator-dup"
G = "com.example.pm"
TAIL = ("the root aggregator pom lists them too, and while sbmig runs those profile lists are set aside, so each "
        "module is built once whatever profile is active")


def prof(pid: str, mods: list[str], default: bool = False, act: str = "") -> str:
    act = "<activation><activeByDefault>true</activeByDefault></activation>" if default else act
    return f"<profile><id>{pid}</id>{act}<modules>{''.join(f'<module>{m}</module>' for m in mods)}</modules></profile>"


def pom(aid: str, packaging: str = "jar", modules: tuple[str, ...] = (), profiles: tuple[str, ...] = (),
        deps: str = "", group: str = G) -> str:
    mods = f"<modules>{''.join(f'<module>{m}</module>' for m in modules)}</modules>" if modules else ""
    profs = f"<profiles>{''.join(profiles)}</profiles>" if profiles else ""
    return ('<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
            f"<groupId>{group}</groupId><artifactId>{aid}</artifactId><version>1.0.0</version>"
            f"<packaging>{packaging}</packaging>{mods}<dependencies>{deps}</dependencies>{profs}</project>")


def dep(aid: str, typ: str = "") -> str:
    t = f"<type>{typ}</type>" if typ else ""
    return f"<dependency><groupId>{G}</groupId><artifactId>{aid}</artifactId><version>1.0.0</version>{t}</dependency>"


def tree(root: Path, files: dict[str, str]) -> PathView:
    """Writes the poms; a module pom (not packaging pom) gets a source file, as real projects have (a folder with
    only its pom is "pom-only" and changes the plan)."""
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        if rel.endswith("pom.xml") and "<packaging>pom" not in text:
            src = p.parent / "src/main/java/example"
            src.mkdir(parents=True, exist_ok=True)
            (src / "A.java").write_text("package example; class A {}\n", encoding="utf-8")
    return PathView(root)


def fixture(tmp_path: Path) -> PathView:
    shutil.copytree(FIXTURE, tmp_path / "p")
    return PathView(tmp_path / "p")


# ---------------------------------------------------------------------------- profile listings: tops and reach
def test_1_a_profile_only_aggregator_lists_every_module_and_says_why(tmp_path):
    ws = fixture(tmp_path)
    plan = plan_aggregator(ws)
    assert plan is not None
    assert plan.modules == ["APP", "DEV", "APP/COMMON", "APP/BATCH"]
    assert plan.profile_modules == ["DEV", "APP/COMMON", "APP/BATCH"]
    assert plan.excluded == [] and plan.pom_only == [] and plan.profile_skipped == []
    assert plan.set_aside == ["APP/pom.xml"] and plan.profile_not_set_aside == ""
    assert [(pl.pom, pl.profiles, pl.modules) for pl in plan.profile_listings] == [
        ("APP/pom.xml", ["dev", "prod"], ["DEV", "APP/COMMON", "APP/BATCH"])]
    assert plan.reason == (
        "no pom.xml at the project root; APP/pom.xml aggregates the project (4 poms, incl. DEV beside it) — a root "
        "aggregator pom listing APP lets Maven run from the project root; listed only inside profiles: APP/pom.xml "
        f"(dev, prod): DEV, APP/COMMON, APP/BATCH — {TAIL}")
    text = aggregator_pom_text(plan)
    assert ("<module>APP</module>\n        <module>DEV</module>\n        <module>APP/COMMON</module>\n        "
            "<module>APP/BATCH</module>") in text
    assert "built together in one reactor:\n     APP, DEV, APP/COMMON, APP/BATCH." in text


def test_2_overlapping_profiles_give_the_union_in_first_declaration_order(tmp_path):
    ws = tree(tmp_path, {
        "APP/pom.xml": pom("app", "pom", profiles=(prof("dev", ["../DEV", "BATCH"]),
                                                   prof("prod", ["TOOLS", "BATCH", "../DEV"]))),
        "DEV/pom.xml": pom("dev", "war"), "APP/BATCH/pom.xml": pom("batch"), "APP/TOOLS/pom.xml": pom("tools")})
    plan = plan_aggregator(ws)
    assert plan is not None and plan.modules == ["APP", "DEV", "APP/BATCH", "APP/TOOLS"]
    assert [(pl.pom, pl.profiles, pl.modules) for pl in plan.profile_listings] == [
        ("APP/pom.xml", ["dev", "prod"], ["DEV", "APP/BATCH", "APP/TOOLS"])]
    assert plan.reason.endswith(f"; listed only inside profiles: APP/pom.xml (dev, prod): DEV, APP/BATCH, APP/TOOLS "
                                f"— {TAIL}")


def test_3_an_active_by_default_profile_s_modules_are_appended_like_any_other(tmp_path):
    """The profile lists are set aside for the run, so the default reach is main `<modules>` only."""
    ws = tree(tmp_path, {
        "APP/pom.xml": pom("app", "pom", profiles=(prof("all", ["../DEV", "BATCH"], default=True),
                                                   prof("prod", ["../DEV", "BATCH"]))),
        "DEV/pom.xml": pom("dev", "war"), "APP/BATCH/pom.xml": pom("batch")})
    plan = plan_aggregator(ws)
    assert plan is not None and plan.modules == ["APP", "DEV", "APP/BATCH"] and plan.set_aside == ["APP/pom.xml"]
    assert plan.reason.endswith(f"; listed only inside profiles: APP/pom.xml (all, prod): DEV, APP/BATCH — {TAIL}")


def test_4_main_modules_plus_one_more_in_a_profile_not_active_by_default(tmp_path):
    ws = tree(tmp_path, {
        "APP/pom.xml": pom("app", "pom", modules=("../DEV",), profiles=(prof("batch", ["BATCH"]),)),
        "DEV/pom.xml": pom("dev", "war"), "APP/BATCH/pom.xml": pom("batch")})
    plan = plan_aggregator(ws)
    assert plan is not None and plan.modules == ["APP", "APP/BATCH"] and plan.profile_modules == ["APP/BATCH"]
    assert plan.reason.endswith(f"; listed only inside profiles: APP/pom.xml (batch): APP/BATCH — {TAIL}")


def test_5_a_profile_only_aggregator_whose_ear_depends_on_the_war(tmp_path):
    ws = tree(tmp_path, {
        "APP/pom.xml": pom("app", "pom", profiles=(prof("dev", ["../DEV", "EAR", "BATCH"]),)),
        "DEV/pom.xml": pom("dev", "war"), "APP/BATCH/pom.xml": pom("batch"),
        "APP/EAR/pom.xml": pom("app-ear", "ear", deps=dep("dev", "war"))})
    plan = plan_aggregator(ws)
    assert plan is not None and plan.modules == ["APP", "DEV", "APP/EAR", "APP/BATCH"] and plan.excluded == []
    assert plan.name == "app"                                  # the EAR app-ear names it


def test_6_a_listed_aggregator_brings_its_main_modules_and_a_nested_one_its_profile_modules(tmp_path):
    ws = tree(tmp_path, {
        "APP/pom.xml": pom("app", "pom", profiles=(prof("dev", ["NEST", "NEST2"]),)),
        "APP/NEST/pom.xml": pom("nest", "pom", modules=("X", "Y")),
        "APP/NEST/X/pom.xml": pom("x"), "APP/NEST/Y/pom.xml": pom("y"),
        "APP/NEST2/pom.xml": pom("nest2", "pom", profiles=(prof("q", ["Z"]),)),
        "APP/NEST2/Z/pom.xml": pom("z")})
    plan = plan_aggregator(ws)
    assert plan is not None
    assert plan.modules == ["APP", "APP/NEST", "APP/NEST2", "APP/NEST2/Z"]      # X, Y arrive through APP/NEST
    assert [(pl.pom, pl.profiles, pl.modules) for pl in plan.profile_listings] == [
        ("APP/pom.xml", ["dev"], ["APP/NEST", "APP/NEST2"]), ("APP/NEST2/pom.xml", ["q"], ["APP/NEST2/Z"])]
    assert plan.reason.endswith("; listed only inside profiles: APP/pom.xml (dev): APP/NEST, APP/NEST2; "
                                f"APP/NEST2/pom.xml (q): APP/NEST2/Z — {TAIL}")
    assert plan.set_aside == ["APP/pom.xml", "APP/NEST2/pom.xml"]
    write_aggregator(ws, plan)
    set_aside_profile_modules(ws, plan)
    assert reactor_duplicates(ws) == []


def test_7_two_profile_variants_with_the_same_coordinates_list_only_the_first(tmp_path):
    ws = tree(tmp_path, {
        "APP/pom.xml": pom("app", "pom", profiles=(prof("dev", ["../WEB-DEV", "BATCH"]), prof("prod", ["../WEB-PRD"]))),
        "WEB-DEV/pom.xml": pom("web", "war", modules=()), "WEB-PRD/pom.xml": pom("web", "war"),
        "APP/BATCH/pom.xml": pom("batch")})
    plan = plan_aggregator(ws)
    assert plan is not None and plan.modules == ["APP", "WEB-DEV", "APP/BATCH"]
    assert plan.profile_skipped == [("WEB-PRD/pom.xml", "same coordinates as WEB-DEV/pom.xml")]
    assert plan.reason.endswith(f"(dev): WEB-DEV, APP/BATCH — {TAIL}; not listed: WEB-PRD/pom.xml (same coordinates "
                                "as WEB-DEV/pom.xml)")


def test_7b_poms_a_skipped_pom_would_bring_are_not_listed(tmp_path):
    ws = tree(tmp_path, {
        "APP/pom.xml": pom("app", "pom", profiles=(prof("dev", ["../A"]), prof("prod", ["../B"]))),
        "A/pom.xml": pom("agg", "pom", modules=("core",)), "A/core/pom.xml": pom("core-a"),
        "B/pom.xml": pom("agg", "pom", profiles=(prof("p", ["extra"]),)), "B/extra/pom.xml": pom("extra")})
    plan = plan_aggregator(ws)
    assert plan is not None and plan.modules == ["APP", "A"] and plan.profile_modules == ["A"]
    assert plan.profile_skipped == [("B/pom.xml", "same coordinates as A/pom.xml")]


def _strip_profile_modules(root: Path) -> None:
    """The committed code's reading: the tree with every profile `<modules>` element removed."""
    import re
    for f in root.rglob("pom.xml"):
        f.write_text(re.sub(r"(<profile><id>[^<]*</id>(?:<activation>.*?</activation>)?)<modules>.*?</modules>", r"\1",
                            f.read_text(encoding="utf-8")), encoding="utf-8")


@pytest.mark.parametrize("bad", ["${env.mod}", "MISSING", "../../OUT", "BATCH/other.xml"])
def test_8_one_entry_that_cannot_be_followed_sets_nothing_aside_and_plans_as_before(tmp_path, bad):
    files = {"APP/pom.xml": pom("app", "pom", profiles=(prof("dev", ["../DEV", "BATCH", bad]),)),
             "DEV/pom.xml": pom("dev", "war"), "APP/BATCH/pom.xml": pom("batch", deps=dep("dev", "war"))}
    plan = plan_aggregator(tree(tmp_path / "p", files))
    plain = tree(tmp_path / "q", files)
    _strip_profile_modules(tmp_path / "q")
    assert "<modules>" not in (tmp_path / "q/APP/pom.xml").read_text(encoding="utf-8")
    before = plan_aggregator(plain)
    assert plan is not None and before is not None
    assert plan.profile_not_set_aside == f"APP/pom.xml: the module entry {bad} of profile dev cannot be followed"
    assert (plan.modules, plan.reason, plan.excluded, plan.name, plan.artifact_id, plan.set_aside) == \
        (before.modules, before.reason, before.excluded, before.name, before.artifact_id, [])
    assert plan.profile_modules == [] and plan.profile_listings == []


def test_8b_a_pom_that_cannot_be_edited_safely_sets_nothing_aside(tmp_path):
    """A pom that already holds a set-aside comment (a tree left by an interrupted run) is not edited."""
    app = pom("app", "pom", profiles=(prof("dev", ["../DEV", "BATCH"]),)).replace(
        "<profiles>", "<!--sbmig:profile-modules <modules><module>X</module></modules>--><profiles>")
    plan = plan_aggregator(tree(tmp_path, {"APP/pom.xml": app, "DEV/pom.xml": pom("dev", "war"),
                                           "APP/BATCH/pom.xml": pom("batch", deps=dep("dev", "war"))}))
    assert plan is not None and plan.set_aside == []
    assert plan.profile_not_set_aside == "APP/pom.xml: the profile's <modules> element cannot be set aside safely"


def test_8c_a_cycle_through_profiles_is_followed(tmp_path):
    ws = tree(tmp_path, {
        "APP/pom.xml": pom("app", "pom", profiles=(prof("dev", ["../DEV", "BATCH"]),)),
        "DEV/pom.xml": pom("dev", "war", profiles=(prof("back", ["../APP"]),)),      # a cycle back to APP
        "APP/BATCH/pom.xml": pom("batch")})
    plan = plan_aggregator(ws)
    assert plan is not None and plan.modules == ["APP", "DEV", "APP/BATCH"]
    assert plan.set_aside == ["APP/pom.xml", "DEV/pom.xml"]
    write_aggregator(ws, plan)
    set_aside_profile_modules(ws, plan)
    assert reactor_duplicates(ws) == []


# ------------------------------------------------------------------------------- set aside, put back, generated mark
def test_9_with_the_lists_set_aside_nothing_is_listed_twice_and_the_put_back_is_exact(tmp_path):
    ws = fixture(tmp_path)
    before = (tmp_path / "p/APP/pom.xml").read_bytes()
    plan = plan_aggregator(ws)
    write_aggregator(ws, plan)
    records = set_aside_profile_modules(ws, plan)
    assert [(r["pom"], r["profiles"]) for r in records] == [("APP/pom.xml", ["dev", "prod"])]
    assert (tmp_path / "p/APP/pom.xml").read_bytes() != before
    dups = reactor_duplicates(ws)
    assert dups == [] and dedupe_reactor(ws, duplicates=dups) == [] and reactor_followups(dups) == []
    res = put_back_profile_modules(ws, records)
    assert res == {"put": ["APP/pom.xml"], "inserted": [], "gone": [], "left": []}
    assert (tmp_path / "p/APP/pom.xml").read_bytes() == before
    # an UPLOADED root pom (no mark) listing the same modules keeps today's note for the profiles
    up = tmp_path / "up"
    shutil.copytree(FIXTURE, up)
    (up / "pom.xml").write_text(pom("root", "pom", modules=("APP", "DEV", "APP/COMMON", "APP/BATCH")), encoding="utf-8")
    dups = reactor_duplicates(PathView(up))
    assert sorted(d.dir for d in dups) == ["APP/BATCH", "APP/COMMON", "DEV"]
    assert all(not d.is_duplicate and [pid for _p, _t, pid in d.inactive] == ["dev", "prod"] for d in dups)
    assert len(reactor_followups(dups)) == 6
    assert plan_aggregator(PathView(up)) is None                 # a tree with a root pom is not planned


def test_9a_put_back_paths(tmp_path):
    """Comment lost (inserted), pom gone (skipped), a marker the put-back cannot remove (left), a write that fails."""
    ws = fixture(tmp_path)
    before = (tmp_path / "p/APP/pom.xml").read_bytes()
    plan = plan_aggregator(ws)
    records = set_aside_profile_modules(ws, plan)
    text = (tmp_path / "p/APP/pom.xml").read_text(encoding="utf-8")
    import re
    (tmp_path / "p/APP/pom.xml").write_text(re.sub(r"<!--sbmig:profile-modules .*?-->", "", text, flags=re.DOTALL),
                                           encoding="utf-8")
    res = put_back_profile_modules(ws, records)
    assert res["inserted"] == ["APP/pom.xml"] and res["left"] == []
    after = (tmp_path / "p/APP/pom.xml").read_text(encoding="utf-8")            # the profile's last child again
    assert all(e in after for e in records[0]["elements"])
    assert after.count("<modules>") == before.decode("utf-8").count("<modules>")
    assert put_back_profile_modules(ws, [{"pom": "GONE/pom.xml", "profiles": [], "elements": []}])["gone"] == \
        ["GONE/pom.xml"]
    (tmp_path / "p/DEV/pom.xml").write_text("<project><!--sbmig:profile-modules <modules/>--></project>",
                                           encoding="utf-8")
    assert put_back_profile_modules(ws, [])["left"] == ["DEV/pom.xml"]                # the end check finds it
    set_aside_profile_modules(ws, plan)
    (tmp_path / "p/APP/pom.xml").chmod(0o444)
    try:
        assert "APP/pom.xml" in put_back_profile_modules(ws, records)["left"]
    finally:
        (tmp_path / "p/APP/pom.xml").chmod(0o644)


def test_9b_a_root_whose_comment_holds_the_mark_text_keeps_its_notes(tmp_path):
    """An uploaded root pom with the mark text in a comment is an uploaded root pom."""
    up = tmp_path / "up"
    shutil.copytree(FIXTURE, up)
    text = pom("root", "pom", modules=("APP", "DEV")).replace("<modelVersion>", "<!-- generated by sbmig long ago --><modelVersion>")
    (up / "pom.xml").write_text(text, encoding="utf-8")
    assert sorted(d.dir for d in reactor_duplicates(PathView(up))) == ["DEV"]


# ------------------------------------------------------------------------- reactor duplicates from profiles
def _r9(tmp_path: Path, files: dict[str, str]) -> list[tuple[str, list[str]]]:
    ws = tree(tmp_path, files)
    return [(d.dir, [pid for _p, _t, pid in d.inactive]) for d in reactor_duplicates(ws)]


def test_r9_a_default_profile_and_another_profile_of_the_same_pom_give_no_note(tmp_path):
    """-Pprod switches the activeByDefault `dev` off, so BATCH is listed once: the note would be false."""
    root = pom("root", "pom", modules=("APP",))
    app = pom("app", "pom", profiles=(prof("dev", ["BATCH"], default=True), prof("prod", ["BATCH"])))
    assert _r9(tmp_path, {"pom.xml": root, "APP/pom.xml": app, "APP/BATCH/pom.xml": pom("batch")}) == []


def test_d10_main_modules_and_a_profile_of_the_same_pom_are_one_listing(tmp_path):
    """Maven merges a pom's own module lists, so `-Pprod` lists BATCH
    once (real Maven: `test_d10_real_maven_*`)."""
    root = pom("root", "pom", modules=("APP",))
    app = pom("app", "pom", modules=("BATCH",), profiles=(prof("prod", ["BATCH"]),))
    assert _r9(tmp_path, {"pom.xml": root, "APP/pom.xml": app, "APP/BATCH/pom.xml": pom("batch")}) == []


def test_d10_two_default_profiles_of_one_pom_are_one_listing(tmp_path):
    """Earlier, the second listing was removed from APP/pom.xml ("the APP listing was removed")."""
    root = pom("root", "pom", modules=("APP",))
    app = pom("app", "pom", profiles=(prof("a", ["BATCH"], default=True), prof("b", ["BATCH"], default=True)))
    ws = tree(tmp_path, {"pom.xml": root, "APP/pom.xml": app, "APP/BATCH/pom.xml": pom("batch")})
    assert reactor_duplicates(ws) == [] and dedupe_reactor(ws) == []
    assert (tmp_path / "APP/pom.xml").read_text(encoding="utf-8") == app


def test_d10_the_same_text_twice_in_one_block_is_still_a_repeat(tmp_path):
    root = pom("root", "pom", modules=("APP",))
    app = pom("app", "pom", modules=("BATCH", "BATCH"))
    dups = reactor_duplicates(tree(tmp_path, {"pom.xml": root, "APP/pom.xml": app, "APP/BATCH/pom.xml": pom("batch")}))
    assert [(d.dir, d.remove) for d in dups] == [("APP/BATCH", [("APP/pom.xml", "BATCH")])]


def test_d10_narrowed_a_profile_row_stays_when_another_pom_lists_the_module(tmp_path):
    """Two tops: the root lists APP/BATCH, APP's `dev` (activeByDefault) and `prod` list it too:
    `-Pprod` switches `dev` off and lists BATCH beside the root's listing: the note stays."""
    root = pom("root", "pom", modules=("APP", "APP/BATCH"))
    app = pom("app", "pom", profiles=(prof("dev", ["BATCH"], default=True), prof("prod", ["BATCH"])))
    rows = _r9(tmp_path, {"pom.xml": root, "APP/pom.xml": app, "APP/BATCH/pom.xml": pom("batch")})
    assert rows == [("APP/BATCH", ["prod"])]


def test_r9_a_default_profile_of_one_pom_and_a_profile_of_another_keep_the_note(tmp_path):
    root = pom("root", "pom", modules=("A", "B"))
    a = pom("a", "pom", profiles=(prof("dev", ["../SHARED"], default=True),))
    b = pom("b", "pom", profiles=(prof("prod", ["../SHARED"]),))
    assert _r9(tmp_path, {"pom.xml": root, "A/pom.xml": a, "B/pom.xml": b, "SHARED/pom.xml": pom("shared")}) == \
        [("SHARED", ["prod"])]


# ------------------------------------------------------------------------------- no profile modules: as before
def test_10_a_tree_without_profile_modules_is_planned_as_before(tmp_path):
    shutil.copytree(SIBLING, tmp_path / "agg")
    plan = plan_aggregator(PathView(tmp_path / "agg"))
    assert plan is not None and plan.modules == ["APP"]
    assert plan.reason == ("no pom.xml at the project root; APP/pom.xml aggregates the project (4 poms, incl. DEV beside "
                           "it) — a root aggregator pom listing APP lets Maven run from the project root")
    assert (plan.profile_modules, plan.profile_listings, plan.profile_skipped) == ([], [], [])
    assert aggregator_pom_text(plan) == SIBLING_POM
    lone = tree(tmp_path / "lone", {
        "APP/pom.xml": pom("portal-app", "pom", modules=("./WEB", "./EAR")),
        "APP/WEB/pom.xml": pom("portal-web", "war"), "APP/EAR/pom.xml": pom("portal-ear", "ear", deps=dep("portal-web", "war")),
        "APP/BATCH/pom.xml": pom("portal-batch")})
    plan = plan_aggregator(lone)
    assert plan is not None and plan.modules == ["APP"] and plan.excluded == ["APP/BATCH/pom.xml"]
    assert plan.reason == ("no pom.xml at the project root; APP/pom.xml is the only aggregator pom (3 poms) — a root "
                           "aggregator pom listing APP lets Maven run from the project root; not listed by it and not "
                           "linked: APP/BATCH/pom.xml (left out — add them to its <modules> if they belong to the "
                           "application)")
    assert (plan.profile_modules, plan.profile_listings, plan.profile_skipped) == ([], [], [])
    assert aggregator_pom_text(plan, restructure_follows=False) == LONE_POM


SIBLING_POM = """<?xml version="1.0" encoding="UTF-8"?>
<!-- generated by sbmig: the project had no aggregator pom at its root; built together in one reactor:
     APP. The restructure merges them into the company layout. -->
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 http://maven.apache.org/xsd/maven-4.0.0.xsd">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example.dup</groupId>
    <artifactId>dup-aggregator</artifactId>
    <version>1.0.0-SNAPSHOT</version>
    <packaging>pom</packaging>

    <properties>
        <sbmig.project-name>dup</sbmig.project-name>
    </properties>

    <modules>
        <module>APP</module>
    </modules>
</project>
"""
LONE_POM = """<?xml version="1.0" encoding="UTF-8"?>
<!-- generated by sbmig: the project had no aggregator pom at its root; built together in one reactor:
     APP. -->
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 http://maven.apache.org/xsd/maven-4.0.0.xsd">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example.pm</groupId>
    <artifactId>portal</artifactId>
    <version>1.0.0</version>
    <packaging>pom</packaging>

    <properties>
        <sbmig.project-name>portal</sbmig.project-name>
    </properties>

    <modules>
        <module>APP</module>
    </modules>
</project>
"""


# ------------------------------------------------------------------------- profile listings in other shapes
def test_11_two_unlinked_aggregators_listing_only_in_profiles_are_two_applications(tmp_path):
    ws = tree(tmp_path, {
        "APP/pom.xml": pom("app", "pom", profiles=(prof("dev", ["WEB", "BATCH"]),)),
        "APP/WEB/pom.xml": pom("app-web", "war"), "APP/BATCH/pom.xml": pom("app-batch"),
        "OPS/pom.xml": pom("ops", "pom", group="com.example.ops", profiles=(prof("dev", ["TOOL"]),)),
        "OPS/TOOL/pom.xml": pom("ops-tool", group="com.example.ops")})
    assert plan_aggregator(ws) is None
    why = no_root_pom_reason(ws)
    assert ("the top-level poms (APP/pom.xml, OPS/pom.xml) hold 2 aggregator poms (APP/pom.xml, OPS/pom.xml) that are "
            "not linked to each other — independent applications") in why


def test_12_top_poms_reach_follows_the_profiles(tmp_path):
    tops = top_poms(fixture(tmp_path))
    assert [(t.path, t.reach, t.aggregates) for t in tops] == [("APP/pom.xml", 4, True)]


# ------------------------------------------------------------------------------------------------ the upgrade's check
def test_15_the_framework_upgrade_check_sees_the_framework_after_the_root_is_generated(tmp_path):
    """APP lists its modules only in profiles and uses the framework: before v2.1z-em no root was generated and the
    upgrade's check said `no root pom`."""
    from sbmig.fwupgrade.modules import upgradable_summary
    from sbmig.fwupgrade.rules import load_rules

    fw = "<dependency><groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId><version>1.0.0</version></dependency>"
    root = tmp_path / "u2"
    ws = tree(root, {"APP/pom.xml": pom("app", "pom", group="g", profiles=(prof("dev", ["../DEV", "BATCH"]),)),
                     "DEV/pom.xml": pom("dev", "war", group="g", deps=fw),
                     "APP/BATCH/pom.xml": pom("app-batch", group="g", deps=fw)})
    plan = plan_aggregator(ws)
    assert plan is not None and plan.modules == ["APP", "DEV", "APP/BATCH"]
    write_aggregator(ws, plan)
    s = upgradable_summary(root, load_rules("Example"), lambda g, a: a == "example-fw-core")
    assert s.framework is True


# ------------------------------------------------------------------------------------------------ real Maven
def _reactor(root: Path) -> tuple[list[str], str]:
    out = subprocess.run(["mvn", "-o", "-B", "validate"], cwd=root, capture_output=True, text=True, timeout=200, check=False)
    text = out.stdout + out.stderr
    lines = text.splitlines()
    start = next((i for i, x in enumerate(lines) if "Reactor Build Order:" in x), None)
    order = []
    if start is not None:
        for x in lines[start + 2:]:
            m = re.match(r"^\[INFO\] (\S+)\s+\[(\w+)\]$", x)
            if not m:
                break
            order.append(m.group(1))
    return order, text


@pytest.mark.integration
@pytest.mark.parametrize("default", [False, True])
def test_16_real_maven_builds_every_module_once_from_the_generated_root(tmp_path, default):
    if shutil.which("mvn") is None:
        pytest.skip("mvn is not on PATH")
    root = tmp_path / "p"
    shutil.copytree(FIXTURE, root)
    if default:                                          # the same with `dev` active by default
        app = root / "APP/pom.xml"
        app.write_text(app.read_text(encoding="utf-8").replace(
            "<id>dev</id>", "<id>dev</id>\n      <activation><activeByDefault>true</activeByDefault></activation>"),
            encoding="utf-8")
    plan = plan_aggregator(PathView(root))
    assert plan is not None and plan.modules == ["APP", "DEV", "APP/COMMON", "APP/BATCH"]
    write_aggregator(PathView(root), plan)
    set_aside_profile_modules(PathView(root), plan)
    order, text = _reactor(root)
    assert "duplicated in the reactor" not in text, text[-2000:]
    assert "BUILD SUCCESS" in text, text[-2000:]
    assert sorted(order) == sorted(["profmods-app", "profmods-web", "profmods-common", "profmods-batch",
                                    plan.artifact_id]), order


@pytest.mark.integration
@pytest.mark.parametrize("shape,args", [("main+prod", ["-Pprod"]), ("two-defaults", [])])
def test_d10_real_maven_two_listings_in_one_pom_are_one(tmp_path, shape, args):
    """Measured: Maven merges a pom's own module lists (main + profile `prod` with -Pprod; two
    activeByDefault profiles), so the reactor holds BATCH once and sbmig writes no row, note or edit."""
    if shutil.which("mvn") is None:
        pytest.skip("mvn is not on PATH")
    profs = ((prof("prod", ["BATCH"]),) if shape == "main+prod"
             else (prof("a", ["BATCH"], default=True), prof("b", ["BATCH"], default=True)))
    app = pom("app", "pom", modules=("BATCH",) if shape == "main+prod" else (), profiles=profs)
    ws = tree(tmp_path / "p", {"pom.xml": pom("root", "pom", modules=("APP",)), "APP/pom.xml": app,
                               "APP/BATCH/pom.xml": pom("batch")})
    assert reactor_duplicates(ws) == [] and dedupe_reactor(ws) == []
    import subprocess
    out = subprocess.run(["mvn", "-o", "-B", *args, "validate"], cwd=tmp_path / "p", capture_output=True, text=True,
                         timeout=200, check=False)
    text = out.stdout + out.stderr
    print(f"\n{shape} {args}: {[x for x in text.splitlines() if x.endswith(('[pom]', '[jar]'))][:6]}")
    assert "duplicated in the reactor" not in text and "BUILD SUCCESS" in text, text[-2000:]


def test_a_the_packaging_evidence_reads_a_set_aside_pom_as_uploaded(tmp_path):
    """Packaging evidence: the only evidence is APP's profile `<module>../DEV</module>`; set aside for the run, it still
    counts (`layout_evidence` puts the lists back in memory; the file keeps its marker)."""
    from sbmig.analyze.packaged import layout_evidence
    ws = fixture(tmp_path)
    root = tmp_path / "p"
    assert layout_evidence(root, ["APP/pom.xml"]) == ["APP/pom.xml: <module> ../DEV leaves its folder"]
    plan = plan_aggregator(ws)
    write_aggregator(ws, plan)
    set_aside_profile_modules(ws, plan)
    assert "sbmig:profile-modules" in (root / "APP/pom.xml").read_text(encoding="utf-8")
    assert layout_evidence(root, ["pom.xml", "APP/pom.xml", "DEV/pom.xml"]) == \
        ["APP/pom.xml: <module> ../DEV leaves its folder"]
    assert "sbmig:profile-modules" in (root / "APP/pom.xml").read_text(encoding="utf-8")


def test_e7_the_end_scan_reads_a_utf16_pom_in_its_encoding(tmp_path):
    """A UTF-16 pom that still holds the marker is found."""
    ws = fixture(tmp_path)
    (tmp_path / "p/DEV/pom.xml").write_bytes(
        '<?xml version="1.0" encoding="UTF-16"?><project><!--sbmig:profile-modules <modules/>--></project>'
        .encode("utf-16"))
    assert put_back_profile_modules(ws, [])["left"] == ["DEV/pom.xml"]


def test_e4_a_profile_without_a_module_is_no_problem_for_the_check(tmp_path):
    for extra in ("<modules></modules>", "<modules><!-- <module>BATCH</module> --></modules>", "<modules>  </modules>"):
        ws = tree(tmp_path / str(len(extra)), {
            "APP/pom.xml": pom("app", "pom", profiles=(prof("dev", ["../DEV", "BATCH"]),
                                                       f"<profile><id>local</id>{extra}</profile>")),
            "DEV/pom.xml": pom("dev", "war"), "APP/BATCH/pom.xml": pom("batch")})
        plan = plan_aggregator(ws)
        assert plan is not None and plan.profile_not_set_aside == "" and plan.set_aside == ["APP/pom.xml"], extra


def test_e6_a_pom_over_8_mib_is_not_set_aside(tmp_path):
    big = pom("app", "pom", profiles=(prof("dev", ["../DEV", "BATCH"]),)).replace(
        "</project>", "<!--" + "x" * (8 * 1024 * 1024) + "--></project>")
    plan = plan_aggregator(tree(tmp_path, {"APP/pom.xml": big, "DEV/pom.xml": pom("dev", "war"),
                                           "APP/BATCH/pom.xml": pom("batch", deps=dep("dev", "war"))}))
    assert plan is not None and plan.set_aside == []
    assert plan.profile_not_set_aside == "APP/pom.xml: the profile's <modules> element cannot be set aside safely"
