"""The planner on a tree without a pom at its top (v2.1z-el, rule 2): each build target's top pom plays "the root
pom" for the modules that target reached; the inventory keeps its roots so the planner reads the same reactor; the
new residuals for an unreadable target pom and for an inventory without roots; trees with a top pom are unchanged
(the byte-for-byte checks are in test_default_plan_unchanged.py and the scratch comparison of the increment)."""
from __future__ import annotations

import json
import types

from sbmig.core.config import RemediationConfig, RemediationPolicyConfig
from sbmig.remediations import graph, i18n
from sbmig.remediations import planner as P
from sbmig.remediations.inventory import ProjectPoms, build_inventory
from sbmig.remediations.models import (
    K_MANAGED_OVERRIDE,
    K_OWN_MANAGEMENT_VERSION,
    O_BOM_MANAGED,
    Finding,
    Inventory,
    ModuleResolution,
    ResolvedDep,
    ResolvedModel,
    read_json,
)

from .fakes import (
    FakeScanner,
    FakeVersions,
    Recorder,
    ScriptedInventory,
    make_cfg,
    make_components,
    make_run,
    scan_result,
)

T = "example:t"
LIB = "example:lib"


def pom(a, *, packaging="jar", parent=None, modules=(), deps="", dm="", props="", relpath=None):
    par = ""
    if parent:
        g, pa, v = parent
        rp = "" if relpath is None else (f"    <relativePath>{relpath}</relativePath>\n" if relpath else "    <relativePath/>\n")
        par = f"  <parent>\n    <groupId>{g}</groupId>\n    <artifactId>{pa}</artifactId>\n    <version>{v}</version>\n{rp}  </parent>\n"
    mods = ("  <modules>\n" + "".join(f"    <module>{m}</module>\n" for m in modules) + "  </modules>\n") if modules else ""
    pr = f"  <properties>\n{props}  </properties>\n" if props else ""
    d = f"  <dependencyManagement>\n    <dependencies>\n{dm}    </dependencies>\n  </dependencyManagement>\n" if dm else ""
    dep = f"  <dependencies>\n{deps}  </dependencies>\n" if deps else ""
    return (f"<project>\n  <modelVersion>4.0.0</modelVersion>\n{par}  <groupId>com.example</groupId>\n"
            f"  <artifactId>{a}</artifactId>\n  <version>1.0.0</version>\n  <packaging>{packaging}</packaging>\n"
            f"{mods}{pr}{d}{dep}</project>\n")


def dep(ga, version=None, extra=""):
    g, a = ga.split(":")
    v = f"      <version>{version}</version>\n" if version else ""
    return f"    <dependency>\n      <groupId>{g}</groupId>\n      <artifactId>{a}</artifactId>\n{v}{extra}    </dependency>\n"


def mdep(ga, version):
    return "".join("  " + ln + "\n" for ln in dep(ga, version).splitlines())


EXTERNAL = ("com.example.inhouse", "base-parent", "4.0.0")


def write(base, files):
    for name, text in files.items():
        f = base / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return base


def resolved(roots, mods):
    """mods: module dir -> list of (ga, version, direct, path)"""
    out = []
    for d, deps in mods.items():
        out.append(ModuleResolution(dir=d, group_id="com.example", artifact_id=d.replace("/", "-"), version="1.0.0",
                                    dependencies=[ResolvedDep(group_id=ga.split(":")[0], artifact_id=ga.split(":")[1],
                                                              version=v, direct=direct, path=list(path))
                                                  for ga, v, direct, path in deps]))
    return ResolvedModel(modules=out, roots=list(roots))


def via_lib(version="1.0"):
    return [(LIB, "1.0", True, []), (T, version, False, [f"{LIB}:1.0"])]


def cfg(**kw):
    return types.SimpleNamespace(remediation=RemediationConfig(policy=RemediationPolicyConfig(), **kw))


VERSIONS = FakeVersions({T: ["1.0", "1.1"], LIB: ["1.0", "1.1"]})
FIND_T = [Finding(id="CVE-T", kind="library", identifier=T, version="1.0", patched_version="1.1")]


def plan_tree(project, res, findings=FIND_T, c=None, versions=VERSIONS):
    inv = build_inventory(project, findings, res)
    assert inv.complete, inv.notes
    return inv, P.plan_round(project, inv, c or cfg(), versions, round=1, source_tree_hash="t" * 64)


def by_pom(pl):
    return {p.edits[0].pom: p for p in pl.proposals}


# ------------------------------------------------------------------------------------------- one target
def test_one_target_gets_the_entry_in_its_own_top_pom(tmp_path):
    proj = write(tmp_path, {"DEV/pom.xml": pom("dev", deps=dep(LIB, "1.0"))})
    inv, pl = plan_tree(proj, resolved(["DEV"], {"DEV": via_lib()}))
    assert inv.roots == ["DEV"]
    assert pl.residuals == []
    (p,) = pl.proposals
    assert p.kind == K_MANAGED_OVERRIDE and p.edits[0].pom == "DEV/pom.xml" and p.modules == ["DEV"]
    assert p.note.startswith("adds a <dependencyManagement> entry example:t:1.1 to DEV/pom.xml: pins the transitive")
    assert "root pom" not in json.dumps(pl.to_dict())


def test_a_target_whose_top_pom_has_a_parent_outside_the_project(tmp_path):
    proj = write(tmp_path, {"DEV/pom.xml": pom("dev", parent=EXTERNAL, relpath="", deps=dep(LIB, "1.0"))})
    _inv, pl = plan_tree(proj, resolved(["DEV"], {"DEV": via_lib()}))
    (p,) = pl.proposals
    assert p.edits[0].pom == "DEV/pom.xml" and pl.residuals == []


def test_an_aggregator_target_gets_one_entry_for_both_modules(tmp_path):
    files = {"DEV/pom.xml": pom("dev", packaging="pom", modules=("core", "web")),
             "DEV/core/pom.xml": pom("dev-core", parent=("com.example", "dev", "1.0.0"), deps=dep(LIB, "1.0")),
             "DEV/web/pom.xml": pom("dev-web", parent=("com.example", "dev", "1.0.0"), deps=dep(LIB, "1.0"))}
    proj = write(tmp_path, files)
    _inv, pl = plan_tree(proj, resolved(["DEV"], {"DEV": [], "DEV/core": via_lib(), "DEV/web": via_lib()}))
    assert pl.residuals == []
    (p,) = pl.proposals
    assert p.edits[0].pom == "DEV/pom.xml" and p.modules == ["DEV/core", "DEV/web"]


def test_two_targets_that_need_the_same_override_get_two_proposals(tmp_path):
    files = {"svc-a/pom.xml": pom("svc-a", deps=dep(LIB, "1.0")), "svc-b/pom.xml": pom("svc-b", deps=dep(LIB, "1.0"))}
    proj = write(tmp_path, files)
    _inv, pl = plan_tree(proj, resolved(["svc-a", "svc-b"], {"svc-a": via_lib(), "svc-b": via_lib()}))
    assert pl.residuals == []
    props = by_pom(pl)
    assert sorted(props) == ["svc-a/pom.xml", "svc-b/pom.xml"]
    assert props["svc-a/pom.xml"].modules == ["svc-a"] and props["svc-b/pom.xml"].modules == ["svc-b"]
    assert [p.id for p in pl.proposals] == ["p-1-1", "p-1-2"]


def test_a_module_that_does_not_inherit_its_targets_top_pom_gets_its_own_pom(tmp_path):
    files = {"DEV/pom.xml": pom("dev", packaging="pom", modules=("core", "web")),
             "DEV/core/pom.xml": pom("dev-core", parent=("com.example", "dev", "1.0.0"), deps=dep(LIB, "1.0")),
             "DEV/web/pom.xml": pom("dev-web", parent=EXTERNAL, relpath="", deps=dep(LIB, "1.0"))}
    proj = write(tmp_path, files)
    _inv, pl = plan_tree(proj, resolved(["DEV"], {"DEV": [], "DEV/core": via_lib(), "DEV/web": via_lib()}))
    assert pl.residuals == []
    props = by_pom(pl)
    assert sorted(props) == ["DEV/pom.xml", "DEV/web/pom.xml"]
    assert props["DEV/pom.xml"].modules == ["DEV/core"] and props["DEV/web/pom.xml"].modules == ["DEV/web"]


def test_module_overrides_off_names_the_targets_pom(tmp_path):
    files = {"DEV/pom.xml": pom("dev", packaging="pom", modules=("core", "web")),
             "DEV/core/pom.xml": pom("dev-core", parent=("com.example", "dev", "1.0.0"), deps=dep(LIB, "1.0")),
             "DEV/web/pom.xml": pom("dev-web", parent=EXTERNAL, relpath="", deps=dep(LIB, "1.0"))}
    proj = write(tmp_path, files)
    _inv, pl = plan_tree(proj, resolved(["DEV"], {"DEV": [], "DEV/core": via_lib(), "DEV/web": via_lib()}),
                         c=cfg(module_overrides=False))
    assert pl.proposals == []
    (r,) = pl.residuals
    assert r.detail == ("module(s) DEV/web do not inherit from DEV/pom.xml: an override entry there would not reach "
                        "them")
    assert i18n.ko_text(r.detail) == ("DEV/web 모듈은 DEV/pom.xml 파일에서 설정을 물려받지 않습니다. 그 파일에 버전을 "
                                      "지정해도 이 모듈에는 적용되지 않으므로, 모듈의 pom.xml에 조치된 버전을 지정해야 "
                                      "합니다.")
    assert i18n.detail_group(r.detail)[0] == "not_inheriting_target"


def test_an_existing_entry_in_the_targets_top_pom_changes_its_version_text(tmp_path):
    files = {"DEV/pom.xml": pom("dev", packaging="pom", modules=("core",), dm=mdep(T, "1.0")),
             "DEV/core/pom.xml": pom("dev-core", parent=("com.example", "dev", "1.0.0"), deps=dep(LIB, "1.0"))}
    proj = write(tmp_path, files)
    _inv, pl = plan_tree(proj, resolved(["DEV"], {"DEV": [], "DEV/core": via_lib()}))
    assert pl.residuals == []
    (p,) = pl.proposals
    assert p.kind == K_OWN_MANAGEMENT_VERSION and p.edits[0].op == "replace" and p.edits[0].pom == "DEV/pom.xml"
    assert (p.edits[0].old, p.edits[0].new) == ("1.0", "1.1")
    added = [ln for ln in p.diff.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    assert added == ["+        <version>1.1</version>"] or (len(added) == 1 and "<dependency>" not in added[0])


def test_a_version_managed_by_a_bom_on_a_rootless_tree(tmp_path):
    bom = ("      <dependency>\n        <groupId>example</groupId>\n        <artifactId>bom</artifactId>\n"
           "        <version>1.0</version>\n        <type>pom</type>\n        <scope>import</scope>\n      </dependency>\n")
    proj = write(tmp_path, {"DEV/pom.xml": pom("dev", dm=bom, deps=dep(T))})
    inv, pl = plan_tree(proj, resolved(["DEV"], {"DEV": [(T, "1.0", True, [])]}))
    (it,) = [i for i in inv.items if i.ga == T]
    assert it.origin == O_BOM_MANAGED
    assert pl.residuals == []
    (p,) = pl.proposals
    assert p.kind == K_MANAGED_OVERRIDE and p.edits[0].pom == "DEV/pom.xml"
    assert "overrides the version managed by example:bom:1.0 (1.0 → 1.1)" in p.note


def test_a_module_reached_by_two_targets_goes_to_the_target_it_inherits(tmp_path):
    files = {"svc-a/pom.xml": pom("svc-a", packaging="pom", modules=("../common",)),
             "svc-b/pom.xml": pom("svc-b", packaging="pom", modules=("../common",)),
             "common/pom.xml": pom("common", parent=("com.example", "svc-b", "1.0.0"), relpath="../svc-b/pom.xml",
                                   deps=dep(LIB, "1.0"))}
    proj = write(tmp_path, files)
    pp = ProjectPoms(proj, roots=["svc-a", "svc-b"])
    assert pp.targets_of["common"] == ["svc-a", "svc-b"] and pp.target_of("common") == "svc-a"
    _inv, pl = plan_tree(proj, resolved(["svc-a", "svc-b"], {"svc-a": [], "svc-b": [], "common": via_lib()}))
    (p,) = pl.proposals
    assert p.edits[0].pom == "svc-b/pom.xml" and p.modules == ["common"]


def test_targets_are_recorded_in_root_order_not_reactor_order(tmp_path):
    files = {"a/pom.xml": pom("a", packaging="pom", modules=("x",)), "a/x/pom.xml": pom("x", packaging="pom",
                                                                                         modules=("../../shared",)),
             "b/pom.xml": pom("b", packaging="pom", modules=("../shared",)), "shared/pom.xml": pom("shared")}
    pp = ProjectPoms(write(tmp_path, files), roots=["a", "b"])
    # b reaches shared one level earlier than a does, but a comes first among the roots
    assert pp.target_of("shared") == "a" and pp.targets_of["shared"] == ["a", "b"]
    assert pp.target_of("a/x") == "a" and pp.target_of("b") == "b" and pp.target_of("nowhere") is None


# ------------------------------------------------------------------------------------------- residuals
def _item(modules=("DEV",)):
    inv = Inventory.from_dict({"items": [{"ga": T, "version": "1.0", "origin": "transitive", "patched_versions": ["1.1"],
                                          "finding_ids": ["CVE-T"], "modules": list(modules), "via": [f"{LIB}:1.0"]}]})
    return inv.items[0]


def test_an_unreadable_target_pom_is_its_own_residual_in_both_languages(tmp_path):
    proj = write(tmp_path, {"DEV/pom.xml": "<project><broken>\n", "svc/pom.xml": pom("svc")})
    inv = Inventory(items=[_item(("DEV", "svc"))], roots=["DEV", "svc"])
    pl = P.plan_round(proj, inv, cfg(), VERSIONS, round=1, source_tree_hash="t" * 64)
    (r,) = pl.residuals
    assert r.detail == "cannot place an override entry safely: the pom.xml of build target DEV is not readable"
    assert r.modules == ["DEV"]
    assert i18n.ko_text(r.detail) == ("빌드 대상 DEV의 pom.xml을 읽을 수 없어 dependencyManagement에 버전 지정을 "
                                      "추가하지 못했습니다.")
    assert i18n.detail_group(r.detail)[0] == "target_unreadable"
    # the other target still gets its entry
    (p,) = pl.proposals
    assert p.edits[0].pom == "svc/pom.xml" and p.modules == ["svc"]


def test_no_sentence_calls_a_missing_top_pom_unreadable(tmp_path):
    proj = write(tmp_path, {"DEV/pom.xml": pom("dev")})
    # an inventory saved before the roots were kept: it resumes with what it saved, and says so plainly
    old = Inventory.from_dict({"items": [_item().to_dict()], "complete": True, "notes": []})
    assert old.roots == []
    pl = P.plan_round(proj, old, cfg(), VERSIONS, round=1, source_tree_hash="t" * 64)
    (r,) = pl.residuals
    assert r.detail == P.NO_TARGET_KNOWN and "not readable" not in r.detail
    assert i18n.ko_text(r.detail).startswith("프로젝트 최상위에 pom.xml이 없고 빌드 대상도 알 수 없어")
    # with the roots the same item is planned
    pl = P.plan_round(proj, Inventory(items=[_item()], roots=["DEV"]), cfg(), VERSIONS, round=1,
                      source_tree_hash="t" * 64)
    assert [p.edits[0].pom for p in pl.proposals] == ["DEV/pom.xml"] and pl.residuals == []


def test_an_unreadable_pom_at_the_top_keeps_todays_sentence(tmp_path):
    proj = write(tmp_path, {"pom.xml": "<project><broken>\n"})
    pl = P.plan_round(proj, Inventory(items=[_item((".",))]), cfg(), VERSIONS, round=1, source_tree_hash="t" * 64)
    (r,) = pl.residuals
    assert r.detail == "cannot place an override entry safely: the root pom.xml is not readable"


# ------------------------------------------------------------------------------------------- inventory JSON
def test_the_inventory_keeps_its_roots_through_its_json(tmp_path):
    proj = write(tmp_path, {"DEV/pom.xml": pom("dev", deps=dep(LIB, "1.0"))})
    inv = build_inventory(proj, FIND_T, resolved(["DEV"], {"DEV": via_lib()}))
    data = json.loads(json.dumps(inv.to_dict()))
    assert data["roots"] == ["DEV"]
    again = Inventory.from_dict(data)
    assert again.roots == ["DEV"]
    pl = P.plan_round(proj, again, cfg(), VERSIONS, round=1, source_tree_hash="t" * 64)
    assert [p.edits[0].pom for p in pl.proposals] == ["DEV/pom.xml"]


def test_a_tree_with_a_top_pom_writes_no_roots_key(tmp_path):
    proj = write(tmp_path, {"pom.xml": pom("app", deps=dep(LIB, "1.0"))})
    inv = build_inventory(proj, FIND_T, resolved([], {".": via_lib()}))
    assert "roots" not in inv.to_dict() and inv.roots == []


def test_the_plan_step_reads_the_roots_back_from_inventory_json(tmp_path):
    """The graph plans from the round's saved inventory.json (also on a resume): the roots survive that file."""
    state, paths = make_run(tmp_path, {"DEV/pom.xml": pom("dev", deps=dep(LIB, "1.0")),
                                       "DEV/src/main/java/App.java": "class App {}\n"})
    comps = make_components(scan=FakeScanner({"baseline": [scan_result(FIND_T[0])]}),
                            inventory=ScriptedInventory([Inventory(items=[_item()], roots=["DEV"])]),
                            versions=VERSIONS, plan=P.plan_round)
    rec = Recorder()
    graph.run_remediation(state, paths, make_cfg(), comps, save=rec.save, journal=rec.journal,
                          stop=lambda: paths.plan(1).is_file())
    assert read_json(paths.round_dir(1) / "inventory.json")["roots"] == ["DEV"]
    plan = read_json(paths.plan(1))
    assert [p["edits"][0]["pom"] for p in plan["proposals"]] == ["DEV/pom.xml"] and plan["residuals"] == []
