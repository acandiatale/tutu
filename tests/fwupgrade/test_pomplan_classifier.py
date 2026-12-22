"""A family dependency's `<classifier>` after P2 (docs/FW-UPGRADE.md section 4): the old framework line is published
only as `<a>-<v>-<classifier>.jar`, the Boot line without the classifier. The classifier goes only when the target
version's classifier jar exists nowhere and the plain jar exists; otherwise it stays, and an item names why.

The classifier is the made-up `legacy`; framework names are the stand-ins (`com.example.fw`, `example-fw-*`)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from lxml import etree

from sbmig.build.repo_versions import RepositoryLookup
from sbmig.fwupgrade.model import COUNT_KEYS, ITEM_CODES, ITEM_NAMES_FIRST, PomFacts, UpgradeOptions
from sbmig.fwupgrade.modules import upgradable_summary
from sbmig.fwupgrade.pipeline import check_result, upgrade_project
from sbmig.fwupgrade.pomplan import CLASSIFIER_REASONS, MAX_CLASSIFIER_CHECKS, plan_poms
from sbmig.fwupgrade.rules import load_rules
from sbmig.loop import upgrade as up
from sbmig.report import guide_ko, markdown, render_markdown
from tests.fwupgrade.test_modules import CORE, PARENT, G, core_match, dep, pom, write
from tests.report.test_report_i18n import _wording_problems

BOOT = "4.1.0"
TARGET = "2.0.0"
CLS = "legacy"
NS = {"m": "http://maven.apache.org/POM/4.0.0"}


@pytest.fixture
def rules():
    return load_rules("Example")


class Repo:
    """A fake `PomFacts.jar_state`: `files` maps (artifact, classifier or None) to an answer; default `absent`."""

    def __init__(self, files: dict | None = None, default: str = "absent"):
        self.files = dict(files or {})
        self.default = default
        self.asked: list[tuple[str, str, str, str | None]] = []

    def __call__(self, g, a, v, c):
        self.asked.append((g, a, v, c))
        assert v == TARGET
        return self.files.get((a, c), self.default)


PLAIN_ONLY = {(CORE, None): "found"}


def facts(repo=None, **kw) -> PomFacts:
    base = {"target_version": TARGET, "boot_version": BOOT, "java_version": "21", "jar_state": repo}
    base.update(kw)
    return PomFacts(**base)


def plan(root: Path, rules, f: PomFacts):
    s = upgradable_summary(root, rules, core_match)
    assert s.framework and s.upgradable, s.reason
    return plan_poms(root, s, rules, f)


def cdep(a: str = CORE, v: str = "1.0.0", cls: str = CLS, extra: str = "") -> str:
    return dep(G, a, v, f"<classifier>{cls}</classifier>{extra}")


def items(p, code=None):
    return [(i.code, i.file, i.what) for i in p.items if code is None or i.code == code]


def classifiers(data: bytes, artifact: str = CORE) -> list[str]:
    root = etree.fromstring(data)
    return [(e.text or "").strip() for e in
            root.xpath(f"//m:dependency[m:artifactId='{artifact}']/m:classifier", namespaces=NS)]


SPACED = f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example.shop</groupId>
    <artifactId>shop-lib</artifactId>
    <version>1.0.0</version>
    <dependencies>
        <!-- the framework -->
        <dependency>
            <groupId>{G}</groupId>
            <artifactId>{CORE}</artifactId>
            <version>1.0.0</version>
            <classifier>{CLS}</classifier>
            <scope>compile</scope>
        </dependency>
    </dependencies>
</project>
"""


# ------------------------------------------------------------------------------------------- R2 decisions
def test_only_the_plain_jar_removes_the_classifier_and_nothing_else(tmp_path, rules):
    write(tmp_path, "pom.xml", SPACED)
    kept = plan(tmp_path, rules, facts(Repo({(CORE, CLS): "found", (CORE, None): "found"}))).files["pom.xml"]
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    out = p.files["pom.xml"]
    # the same bytes as the plan that keeps it, minus exactly the classifier line
    line = f"            <classifier>{CLS}</classifier>\n".encode()
    assert line in kept and out == kept.replace(line, b"", 1)
    assert classifiers(out) == []
    assert items(p, "CLASSIFIER_REMOVED") == [("CLASSIFIER_REMOVED", "pom.xml", f"{G}:{CORE}:{CLS}")]
    assert items(p, "CLASSIFIER_KEPT") == []
    assert p.counts["classifiers_removed"] == 1 and p.counts["classifiers_kept"] == 0


def test_both_jars_present_keep_the_classifier_without_an_item(tmp_path, rules):
    write(tmp_path, "pom.xml", SPACED)
    repo = Repo({(CORE, CLS): "found", (CORE, None): "found"})
    p = plan(tmp_path, rules, facts(repo))
    assert classifiers(p.files["pom.xml"]) == [CLS]
    assert not [i for i in p.items if i.code.startswith("CLASSIFIER_")]
    assert p.counts["classifiers_removed"] == p.counts["classifiers_kept"] == 0
    assert repo.asked == [(G, CORE, TARGET, CLS)]          # the plain jar is not asked when the classifier jar is there


def test_only_the_classifier_jar_keeps_it_without_an_item(tmp_path, rules):
    write(tmp_path, "pom.xml", SPACED)
    p = plan(tmp_path, rules, facts(Repo({(CORE, CLS): "found"})))
    assert classifiers(p.files["pom.xml"]) == [CLS]
    assert not [i for i in p.items if i.code.startswith("CLASSIFIER_")]


def test_neither_jar_keeps_it_and_names_the_file_the_build_asks_for(tmp_path, rules):
    write(tmp_path, "pom.xml", SPACED)
    p = plan(tmp_path, rules, facts(Repo()))
    assert classifiers(p.files["pom.xml"]) == [CLS]
    assert items(p, "CLASSIFIER_KEPT") == [("CLASSIFIER_KEPT", "pom.xml", f"no-plain-jar: {CORE}-{TARGET}-{CLS}.jar")]
    assert p.counts["classifiers_kept"] == 1


@pytest.mark.parametrize("answers", [
    {(CORE, CLS): "unreadable", (CORE, None): "found"},          # a repository did not answer for the classifier jar
    {(CORE, CLS): "absent", (CORE, None): "unreadable"},          # ... or for the plain jar
    {(CORE, CLS): "something-else", (CORE, None): "found"},       # an answer that is not one of the three
])
def test_an_unreadable_repository_keeps_it_not_checked(tmp_path, rules, answers):
    write(tmp_path, "pom.xml", SPACED)
    p = plan(tmp_path, rules, facts(Repo(answers)))
    assert classifiers(p.files["pom.xml"]) == [CLS]
    assert items(p, "CLASSIFIER_KEPT") == [("CLASSIFIER_KEPT", "pom.xml", f"not-checked: {CORE}-{TARGET}-{CLS}.jar")]


def test_no_lookup_or_a_failing_lookup_is_not_checked(tmp_path, rules):
    write(tmp_path, "pom.xml", SPACED)
    for f in (facts(None), facts(lambda g, a, v, c: 1 / 0)):
        p = plan(tmp_path, rules, f)
        assert classifiers(p.files["pom.xml"]) == [CLS]
        assert [i.what for i in p.items if i.code == "CLASSIFIER_KEPT"] == [f"not-checked: {CORE}-{TARGET}-{CLS}.jar"]


def test_a_classifier_held_in_a_property(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", props=f"<fw.classifier>{CLS}</fw.classifier>",
                                   deps=cdep(cls="${fw.classifier}")))
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    assert classifiers(p.files["pom.xml"]) == []
    assert items(p, "CLASSIFIER_REMOVED") == [("CLASSIFIER_REMOVED", "pom.xml", f"{G}:{CORE}:{CLS}")]
    # the property stays: only the element and its line go
    assert b"<fw.classifier>legacy</fw.classifier>" in p.files["pom.xml"]


def test_a_classifier_property_the_tree_does_not_define_is_unresolved(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=cdep(cls="${fw.classifier}")))
    repo = Repo(PLAIN_ONLY)
    p = plan(tmp_path, rules, facts(repo))
    assert classifiers(p.files["pom.xml"]) == ["${fw.classifier}"]
    assert items(p, "CLASSIFIER_KEPT") == [("CLASSIFIER_KEPT", "pom.xml", f"unresolved: {G}:{CORE}")]
    assert repo.asked == []


# ------------------------------------------------------------------------------------------- R1 subjects
def test_management_entry_and_versionless_dependency_lose_it_together(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"],
                                   props="<example-fw.version>1.0.0</example-fw.version>",
                                   managed=cdep(v="${example-fw.version}")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=cdep(v="")))
    repo = Repo(PLAIN_ONLY)
    p = plan(tmp_path, rules, facts(repo))
    assert classifiers(p.files["pom.xml"]) == [] and classifiers(p.files["a/pom.xml"]) == []
    assert sorted(items(p, "CLASSIFIER_REMOVED")) == [("CLASSIFIER_REMOVED", "a/pom.xml", f"{G}:{CORE}:{CLS}"),
                                                      ("CLASSIFIER_REMOVED", "pom.xml", f"{G}:{CORE}:{CLS}")]
    assert p.counts["classifiers_removed"] == 2
    assert repo.asked == [(G, CORE, TARGET, CLS), (G, CORE, TARGET, None)]   # one decision per key


def test_a_profile_entry(tmp_path, rules):
    prof = f"<profile><id>p</id><dependencies>{cdep()}</dependencies></profile>"
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, CORE, "1.0.0"), profiles=prof))
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    assert classifiers(p.files["pom.xml"]) == []
    assert items(p, "CLASSIFIER_REMOVED") == [("CLASSIFIER_REMOVED", "pom.xml", f"{G}:{CORE}:{CLS}")]


def test_already_at_the_target_is_a_subject(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, "example-fw-web", "1.0.0") + cdep(v=TARGET)))
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    assert classifiers(p.files["pom.xml"]) == []


def test_a_newer_pin_is_left_alone(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, "example-fw-web", "1.0.0") + cdep(v="3.1.0")))
    repo = Repo(PLAIN_ONLY)
    p = plan(tmp_path, rules, facts(repo))
    assert classifiers(p.files["pom.xml"]) == [CLS]
    assert not [i for i in p.items if i.code.startswith("CLASSIFIER_")] and repo.asked == []


def test_a_module_without_a_release_and_a_non_jar_type_are_left_alone(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=cdep() + cdep(a="example-fw-mongo") +
                                   cdep(a="example-fw-web", extra="<type>zip</type>")))
    repo = Repo({(CORE, None): "found", ("example-fw-mongo", None): "found", ("example-fw-web", None): "found"})
    p = plan(tmp_path, rules, facts(repo, published=lambda g, a: a != "example-fw-mongo"))
    out = p.files["pom.xml"]
    assert classifiers(out) == [] and classifiers(out, "example-fw-mongo") == [CLS]
    assert classifiers(out, "example-fw-web") == [CLS]
    assert {c[1] for c in repo.asked} == {CORE}


def test_a_non_family_classifier_is_left_alone(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=cdep() + dep("org.other", "lib", "1.0", f"<classifier>{CLS}</classifier>")))
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    assert classifiers(p.files["pom.xml"], "lib") == [CLS]


CORP = ("<parent><groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId><version>1</version>"
        "<relativePath>../corp-parent/pom.xml</relativePath></parent>")
FW_PARENT = (f"<parent><groupId>{G}</groupId><artifactId>example-fw-parent</artifactId><version>1.0.0</version>"
             "<relativePath/></parent>")


def _managed(data: bytes, artifact: str = CORE) -> list[tuple[str, str | None]]:
    root = etree.fromstring(data)
    return [(e.findtext("m:version", namespaces=NS), e.findtext("m:classifier", namespaces=NS))
            for e in root.xpath(f"/m:project/m:dependencyManagement/m:dependencies/m:dependency"
                                f"[m:artifactId='{artifact}']", namespaces=NS)]


# ---- 1. P2 writes the management entry with the element's own key
def test_p2_writes_the_entry_with_the_classifier_and_r2_keeps_it(tmp_path, rules):
    # an outside parent manages the classifier element; the classifier jar exists at the target: it stays, at 2.0.0
    write(tmp_path, "pom.xml", pom("app", parent=CORP, deps=cdep(v="")))
    p = plan(tmp_path, rules, facts(Repo({(CORE, CLS): "found", (CORE, None): "found"})))
    out = p.files["pom.xml"]
    assert _managed(out) == [(TARGET, CLS)] and classifiers(out) == [CLS, CLS]
    assert not [i for i in p.items if i.code.startswith("CLASSIFIER_")]
    assert p.counts["family_versions"] == 1


def test_p2_entry_and_element_lose_the_classifier_together(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", parent=CORP, deps=cdep(v="")))
    repo = Repo(PLAIN_ONLY)
    p = plan(tmp_path, rules, facts(repo))
    out = p.files["pom.xml"]
    assert _managed(out) == [(TARGET, None)] and classifiers(out) == []
    assert items(p, "CLASSIFIER_REMOVED") == [("CLASSIFIER_REMOVED", "pom.xml", f"{G}:{CORE}:{CLS}")]
    assert p.counts["classifiers_removed"] == 2
    assert repo.asked == [(G, CORE, TARGET, CLS), (G, CORE, TARGET, None)]


def test_p2_entry_kept_with_an_item_names_the_target_file(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", parent=CORP, deps=cdep(v="")))
    p = plan(tmp_path, rules, facts(Repo()))
    assert _managed(p.files["pom.xml"]) == [(TARGET, CLS)]
    assert items(p, "CLASSIFIER_KEPT") == [("CLASSIFIER_KEPT", "pom.xml", f"no-plain-jar: {CORE}-{TARGET}-{CLS}.jar")]


def test_p2_entry_beside_a_plain_twin_in_one_management_list(tmp_path, rules):
    # the module has a plain and a classifier element without versions; the root's list gets both entries, and after
    # the removal the classifier entry, equal to the plain one but for the classifier, goes whole (R3)
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"], parent=CORP))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE) +
                                     dep(G, CORE, extra=f"<classifier>{CLS}</classifier><scope>test</scope>")))
    found = plan(tmp_path, rules, facts(Repo({(CORE, CLS): "found", (CORE, None): "found"})))
    assert _managed(found.files["pom.xml"]) == [(TARGET, None), (TARGET, CLS)]
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    assert _managed(p.files["pom.xml"]) == [(TARGET, None)]
    deps = etree.fromstring(p.files["a/pom.xml"]).xpath("/m:project/m:dependencies/m:dependency", namespaces=NS)
    assert len(deps) == 2 and classifiers(p.files["a/pom.xml"]) == []      # the module's twins differ (scope)


def test_a_plain_versionless_element_gets_todays_entry(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", parent=CORP, deps=dep(G, CORE)))
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    assert _managed(p.files["pom.xml"]) == [(TARGET, None)]
    assert b"<classifier>" not in p.files["pom.xml"] and p.counts["family_versions"] == 1


def test_p2_entry_with_a_type(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", parent=CORP, deps=dep(G, CORE, extra="<type>zip</type>")))
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    root = etree.fromstring(p.files["pom.xml"])
    assert root.xpath(f"/m:project/m:dependencyManagement//m:dependency[m:artifactId='{CORE}']/m:type/text()",
                      namespaces=NS) == ["zip"]


def test_versionless_managed_by_a_plain_in_tree_entry_gets_its_own_entry(tmp_path, rules):
    # the chain manages plain g:a only: P2 writes the same-key entry into the top pom, then R2 decides
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"],
                                   props="<example-fw.version>1.0.0</example-fw.version>",
                                   managed=dep(G, CORE, "${example-fw.version}")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=cdep(v="")))
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    assert classifiers(p.files["a/pom.xml"]) == []
    assert _managed(p.files["pom.xml"]) == [("${example-fw.version}", None)]   # the twin entry went whole
    assert sorted(items(p, "CLASSIFIER_REMOVED")) == [("CLASSIFIER_REMOVED", "a/pom.xml", f"{G}:{CORE}:{CLS}"),
                                                      ("CLASSIFIER_REMOVED", "pom.xml", f"{G}:{CORE}:{CLS}")]


# ---- 3. the framework's own parent outside the tree
def test_versionless_under_the_framework_parent_raised_to_the_target(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", parent=FW_PARENT, deps=dep(G, CORE, "1.0.0") + cdep(a="example-fw-web", v="")))
    repo = Repo({("example-fw-web", None): "found"})
    p = plan(tmp_path, rules, facts(repo))
    out = p.files["pom.xml"]
    assert xp_parent_version(out) == TARGET and classifiers(out, "example-fw-web") == []
    assert items(p, "CLASSIFIER_REMOVED") == [("CLASSIFIER_REMOVED", "pom.xml", f"{G}:example-fw-web:{CLS}")]
    p = plan(tmp_path, rules, facts(Repo()))
    assert items(p, "CLASSIFIER_KEPT") == [("CLASSIFIER_KEPT", "pom.xml",
                                            f"no-plain-jar: example-fw-web-{TARGET}-{CLS}.jar")]


def xp_parent_version(data: bytes) -> str:
    return etree.fromstring(data).findtext("m:parent/m:version", namespaces=NS)


@pytest.mark.parametrize("version, subject", [(TARGET, True), ("3.1.0", False)])
def test_framework_parent_already_at_or_above_the_target(tmp_path, rules, version, subject):
    parent = FW_PARENT.replace("<version>1.0.0</version>", f"<version>{version}</version>")
    write(tmp_path, "pom.xml", pom("app", parent=parent, deps=cdep(a="example-fw-web", v="") + cdep(v="1.0.0")))
    repo = Repo({("example-fw-web", None): "found", (CORE, None): "found"})
    p = plan(tmp_path, rules, facts(repo))
    assert (classifiers(p.files["pom.xml"], "example-fw-web") == []) is subject
    assert (("example-fw-web", None) in [(c[1], c[3]) for c in repo.asked]) is subject


def test_framework_parent_without_a_target_release_is_not_a_subject(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", parent=FW_PARENT, deps=cdep(a="example-fw-web", v="") + cdep(v="1.0.0")))
    repo = Repo(PLAIN_ONLY)
    p = plan(tmp_path, rules, facts(repo, published=lambda g, a: a != "example-fw-parent"))
    assert classifiers(p.files["pom.xml"], "example-fw-web") == [CLS]
    assert "example-fw-web" not in {c[1] for c in repo.asked}


def test_versionless_with_nothing_at_the_target_is_not_a_subject(tmp_path, rules):
    # in-tree management with the same key is a newer pin: the plan leaves it, the element is not at the target
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"],
                                   managed=cdep(v="3.1.0") + dep(G, "example-fw-web", "1.0.0")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=cdep(v="") + dep(G, "example-fw-web")))
    repo = Repo(PLAIN_ONLY)
    p = plan(tmp_path, rules, facts(repo))
    assert classifiers((tmp_path / "a/pom.xml").read_bytes()) == [CLS] and "a/pom.xml" not in p.files
    assert not [i for i in p.items if i.code.startswith("CLASSIFIER_")] and repo.asked == []


# ------------------------------------------------------------------------------------------- R3 duplicates
def test_an_equal_twin_makes_the_classifier_element_go_whole(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, CORE, "1.0.0") + cdep()))
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    out = p.files["pom.xml"]
    root = etree.fromstring(out)
    deps = root.xpath(f"/m:project/m:dependencies/m:dependency[m:artifactId='{CORE}']", namespaces=NS)
    assert len(deps) == 1 and classifiers(out) == []
    assert deps[0].findtext("m:version", namespaces=NS) == TARGET
    assert p.counts["classifiers_removed"] == 1


def test_a_twin_that_differs_keeps_both_and_loses_only_the_classifier(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, CORE, "1.0.0", "<scope>provided</scope>") + cdep()))
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    out = p.files["pom.xml"]
    deps = etree.fromstring(out).xpath(f"/m:project/m:dependencies/m:dependency[m:artifactId='{CORE}']",
                                       namespaces=NS)
    assert len(deps) == 2 and classifiers(out) == []


def test_twins_in_different_lists_are_not_merged(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", managed=dep(G, CORE, "1.0.0"), deps=cdep()))
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    out = p.files["pom.xml"]
    assert len(etree.fromstring(out).xpath(f"//m:dependency[m:artifactId='{CORE}']", namespaces=NS)) == 2


# ------------------------------------------------------------------------------------------- R4 bound, R5
def test_at_most_forty_keys_are_asked(tmp_path, rules):
    arts = [f"example-fw-m{i:02d}" for i in range(MAX_CLASSIFIER_CHECKS + 1)]
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, CORE, "1.0.0") + "".join(cdep(a=a) for a in arts)))
    repo = Repo({(a, None): "found" for a in arts})
    p = plan(tmp_path, rules, facts(repo))
    assert len({c[1] for c in repo.asked}) == MAX_CLASSIFIER_CHECKS
    assert p.counts["classifiers_removed"] == MAX_CLASSIFIER_CHECKS and p.counts["classifiers_kept"] == 1
    assert items(p, "CLASSIFIER_KEPT") == [("CLASSIFIER_KEPT", "pom.xml", f"not-checked: {arts[-1]}-{TARGET}-{CLS}.jar")]


def test_planning_writes_nothing(tmp_path, rules):
    # a dry run of the upgrade never applies the plan; the plan itself lists the items and edits no file
    write(tmp_path, "pom.xml", SPACED)
    before = (tmp_path / "pom.xml").read_bytes()
    p = plan(tmp_path, rules, facts(Repo(PLAIN_ONLY)))
    assert items(p, "CLASSIFIER_REMOVED") and (tmp_path / "pom.xml").read_bytes() == before


def test_a_tree_without_a_family_classifier_plans_as_before(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"],
                                   props="<example-fw.version>1.0.0</example-fw.version>",
                                   managed=dep(G, CORE, "${example-fw.version}")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=dep(G, CORE) +
                                     dep("org.other", "lib", "1.0", f"<classifier>{CLS}</classifier>")))

    def boom(*_a):
        raise AssertionError("no lookup for a tree without a family classifier")
    today = plan(tmp_path, rules, facts(None))
    now = plan(tmp_path, rules, facts(boom))
    assert now.files == today.files and items(now) == items(today) and now.counts == today.counts
    assert now.counts["classifiers_removed"] == now.counts["classifiers_kept"] == 0


# ------------------------------------------------------------------------------------------- pipeline, journal
def test_the_pipeline_counts_and_items_pass_the_wall(tmp_path, rules):
    write(tmp_path, "pom.xml", SPACED)
    res = upgrade_project(tmp_path, rules, UpgradeOptions(framework="Example", core_match=core_match,
                                                          facts=facts(Repo(PLAIN_ONLY))))
    assert res.upgraded and not res.errors, (res.reason, res.errors)
    before = [(i.code, i.file, i.what) for i in res.items]
    assert check_result(tmp_path, res, rules) == []
    assert [(i.code, i.file, i.what) for i in res.items] == before          # the wall did not have to repair them
    assert res.counts["classifiers_removed"] == 1 and res.counts["classifiers_kept"] == 0
    info = up.upgrade_info(res)
    assert {"code": "CLASSIFIER_REMOVED", "file": "pom.xml", "what": f"{G}:{CORE}:{CLS}"} in info.items
    assert info.counts["classifiers_removed"] == 1


def test_build_facts_passes_the_lookups_file_check():
    class L:
        def jar_state(self, g, a, v, c=None):
            return "found"
    assert up._jar_state_of(L())(G, CORE, TARGET, CLS) == "found"
    assert up._jar_state_of(object()) is None and up._jar_state_of(None) is None


# ------------------------------------------------------------------------------------------- the lookup's method
def _lookup(tmp_path, answers: dict, sources=("https://repo.example/m2/",)):
    from sbmig.core.config import load_config
    cfg = load_config(overrides={"artifacts": {"parent": {"group_id": "g", "artifact_id": "a"}},
                                 "build": {"local_repo": str(tmp_path / "m2")}})
    calls: list[tuple[str, str]] = []

    def status(url, creds, timeout, method):
        calls.append((url, method))
        for (base, m), ans in answers.items():
            if url.startswith(base) and (m is None or m == method):
                return ans
        return 404, "HTTP 404"
    look = RepositoryLookup(cfg, status=status)
    look._sources = [(u, None, "test") for u in sources]
    return look, calls


JAR = f"com/example/fw/{CORE}/{TARGET}/{CORE}-{TARGET}-{CLS}.jar"


def test_jar_state_found_absent_and_unreadable(tmp_path):
    a, b = "https://a.example/m2/", "https://b.example/m2/"
    look, calls = _lookup(tmp_path, {(b, None): (200, "")}, (a, b))
    assert look.jar_state(G, CORE, TARGET, CLS) == "found"
    assert [m for _u, m in calls] == ["HEAD", "HEAD"] and calls[1][0] == b + JAR
    assert look.jar_state(G, CORE, TARGET, CLS) == "found" and len(calls) == 2          # cached
    look, _ = _lookup(tmp_path, {}, (a, b))
    assert look.jar_state(G, CORE, TARGET, CLS) == "absent"
    look, _ = _lookup(tmp_path, {(a, None): (None, "timeout after 3s")}, (a, b))
    assert look.jar_state(G, CORE, TARGET, CLS) == "unreadable"
    look, _ = _lookup(tmp_path, {(a, None): (401, "HTTP 401")}, (a, b))
    assert look.jar_state(G, CORE, TARGET, CLS) == "unreadable"
    look, _ = _lookup(tmp_path, {(a, None): (500, "HTTP 500"), (b, None): (200, "")}, (a, b))
    assert look.jar_state(G, CORE, TARGET, CLS) == "found"                                 # another one has it
    look, _ = _lookup(tmp_path, {}, ())
    assert look.jar_state(G, CORE, TARGET, CLS) == "unreadable"                            # no repository set


def test_jar_state_falls_back_to_a_first_byte_get_and_counts_failures(tmp_path):
    a = "https://a.example/m2/"
    look, calls = _lookup(tmp_path, {(a, "HEAD"): (405, "HTTP 405"), (a, "RANGE"): (206, "")}, (a,))
    assert look.jar_state(G, CORE, TARGET, None) == "found"
    assert [m for _u, m in calls] == ["HEAD", "RANGE"] and calls[0][0].endswith(f"{CORE}-{TARGET}.jar")
    look, calls = _lookup(tmp_path, {(a, None): (None, "timeout after 3s")}, (a,))
    look.jar_state(G, CORE, TARGET, "x1")
    look.jar_state(G, CORE, TARGET, "x2")
    assert look.jar_state(G, CORE, TARGET, "x3") == "unreadable" and len(calls) == 2      # skipped after two


def test_jar_state_reads_the_local_repository_first(tmp_path):
    a = "https://a.example/m2/"
    look, calls = _lookup(tmp_path, {}, (a,))
    f = tmp_path / "m2" / JAR
    f.parent.mkdir(parents=True)
    f.write_bytes(b"")                                                                    # empty: not a jar
    assert look.jar_state(G, CORE, TARGET, CLS) == "absent"
    look, calls = _lookup(tmp_path, {}, (a,))
    f.write_bytes(b"PK")
    assert look.jar_state(G, CORE, TARGET, CLS) == "found" and calls == []
    if hasattr(os, "symlink"):
        look, _ = _lookup(tmp_path, {}, (a,))
        f.rename(f.with_name("real.jar"))
        os.symlink(f.with_name("real.jar"), f)
        assert look.jar_state(G, CORE, TARGET, CLS) == "absent"                           # a link is not a file


@pytest.mark.parametrize("bad", [
    {"classifier": "x/../../y"}, {"classifier": "a b"}, {"classifier": "%2e%2e"}, {"classifier": ""},
    {"artifact_id": "example-fw-core/../x"}, {"group_id": ".hidden"}, {"version": "2.0.0/.."},
])
def test_jar_state_refuses_hostile_coordinates_before_any_access(tmp_path, monkeypatch, bad):
    a = "https://a.example/m2/"
    look, calls = _lookup(tmp_path, {(a, None): (200, "")}, (a,))
    touched: list[str] = []
    real_lstat, real_lexists = os.lstat, os.path.lexists
    monkeypatch.setattr(os, "lstat", lambda p, *k, **kw: touched.append(str(p)) or real_lstat(p, *k, **kw))
    monkeypatch.setattr(os.path, "lexists", lambda p: touched.append(str(p)) or real_lexists(p))
    args = {"group_id": G, "artifact_id": CORE, "version": TARGET, "classifier": CLS, **bad}
    assert look.jar_state(args["group_id"], args["artifact_id"], args["version"], args["classifier"]) == "unreadable"
    assert calls == [] and touched == []
    # the same lookup still answers for good coordinates
    assert look.jar_state(G, CORE, TARGET, CLS) == "found" and len(calls) == 1


def test_a_hostile_classifier_is_kept_not_checked(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=cdep(cls="x/../../y")))
    look, calls = _lookup(tmp_path, {}, ("https://a.example/m2/",))
    p = plan(tmp_path, rules, facts(look.jar_state))
    assert classifiers(p.files["pom.xml"]) == ["x/../../y"] and calls == []
    assert items(p, "CLASSIFIER_KEPT") == [("CLASSIFIER_KEPT", "pom.xml", f"not-checked: {G}:{CORE}")]


# ---- a version spelled differently from the target
@pytest.mark.parametrize("where", ["dependency", "management", "parent"])
def test_a_target_spelled_differently_is_not_a_subject(tmp_path, rules, where):
    spelled = f"{TARGET}.RELEASE"                       # Maven orders it equal to the target; the file names differ
    if where == "dependency":
        write(tmp_path, "pom.xml", pom("app", deps=dep(G, "example-fw-web", "1.0.0") + cdep(v=spelled)))
        rel, art = "pom.xml", CORE
    elif where == "management":
        write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"],
                                       managed=cdep(v=spelled) + dep(G, "example-fw-web", "1.0.0")))
        write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=cdep(v="") + dep(G, "example-fw-web")))
        rel, art = "a/pom.xml", CORE
    else:
        parent = FW_PARENT.replace("<version>1.0.0</version>", f"<version>{spelled}</version>")
        write(tmp_path, "pom.xml", pom("app", parent=parent, deps=dep(G, CORE, "1.0.0") +
                                       cdep(a="example-fw-web", v="")))
        rel, art = "pom.xml", "example-fw-web"
    repo = Repo({(CORE, None): "found", ("example-fw-web", None): "found"})
    p = plan(tmp_path, rules, facts(repo))
    assert classifiers(p.files.get(rel) or (tmp_path / rel).read_bytes(), art) == [CLS]
    assert not [i for i in p.items if i.code.startswith("CLASSIFIER_")] and repo.asked == []


@pytest.mark.parametrize("where", ["dependency", "management", "parent"])
def test_the_target_spelled_exactly_is_a_subject(tmp_path, rules, where):
    if where == "dependency":
        write(tmp_path, "pom.xml", pom("app", deps=dep(G, "example-fw-web", "1.0.0") + cdep(v=TARGET)))
        rel, art = "pom.xml", CORE
    elif where == "management":
        write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"],
                                       managed=cdep(v=TARGET) + dep(G, "example-fw-web", "1.0.0")))
        write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=cdep(v="") + dep(G, "example-fw-web")))
        rel, art = "a/pom.xml", CORE
    else:
        parent = FW_PARENT.replace("<version>1.0.0</version>", f"<version>{TARGET}</version>")
        write(tmp_path, "pom.xml", pom("app", parent=parent, deps=dep(G, CORE, "1.0.0") +
                                       cdep(a="example-fw-web", v="")))
        rel, art = "pom.xml", "example-fw-web"
    p = plan(tmp_path, rules, facts(Repo({(CORE, None): "found", ("example-fw-web", None): "found"})))
    assert classifiers(p.files[rel], art) == []


# ------------------------------------------------------------------------------------------- R6 reports
def test_codes_reasons_and_counts_have_words_in_both_languages():
    assert {"CLASSIFIER_REMOVED", "CLASSIFIER_KEPT"} <= set(ITEM_CODES)
    assert "CLASSIFIER_REMOVED" in ITEM_NAMES_FIRST and "CLASSIFIER_KEPT" not in ITEM_NAMES_FIRST
    assert {"classifiers_removed", "classifiers_kept"} <= set(COUNT_KEYS)
    for code in CLASSIFIER_REASONS:
        assert code in markdown.UPGRADE_REASONS_EN and code in guide_ko.UPGRADE_REASONS_KO
        assert not _wording_problems(guide_ko.UPGRADE_REASONS_KO[code])
    for code in ("CLASSIFIER_REMOVED", "CLASSIFIER_KEPT"):
        assert code in markdown.UPGRADE_NAMES_EN and code in guide_ko.UPGRADE_NAMES_KO


REMOVED = {"code": "CLASSIFIER_REMOVED", "file": "pom.xml", "what": f"{G}:{CORE}:{CLS}"}
KEPT = {"code": "CLASSIFIER_KEPT", "file": "a/pom.xml", "what": f"no-plain-jar: {CORE}-{TARGET}-{CLS}.jar"}
NOT_CHECKED = {"code": "CLASSIFIER_KEPT", "file": "a/pom.xml", "what": f"not-checked: {CORE}-{TARGET}-{CLS}.jar"}
UNRESOLVED = {"code": "CLASSIFIER_KEPT", "file": "b/pom.xml", "what": f"unresolved: {G}:{CORE}"}

EN_LINES = {
    "removed": f"`pom.xml`: artifact and classifier `{G}:{CORE}:{CLS}`",
    "kept": f"`a/pom.xml`: file not found at the new version, nor the jar without the classifier — "
            f"`{CORE}-{TARGET}-{CLS}.jar`",
    "not-checked": f"`a/pom.xml`: file not confirmed in the repositories (a repository refused the request or did not "
                   f"answer, there was no lookup, or the check limit was reached) — `{CORE}-{TARGET}-{CLS}.jar`",
    "unresolved": f"`b/pom.xml`: dependency whose classifier holds a property the project does not define — "
                  f"`{G}:{CORE}`",
}
KO_LINES = {
    "removed": f"- `pom.xml`: 아티팩트와 구분자 `{G}:{CORE}:{CLS}`",
    "kept": f"- `a/pom.xml`: 새 버전에서 찾지 못한 파일(구분자가 붙지 않은 jar도 없는 경우) — `{CORE}-{TARGET}-{CLS}.jar`",
    "not-checked": f"- `a/pom.xml`: 저장소에 있는지 확인하지 못한 파일(저장소가 요청을 거절했거나 응답하지 않았거나, "
                   f"조회하지 않았거나, 확인 개수 상한을 넘은 경우) — `{CORE}-{TARGET}-{CLS}.jar`",
    "unresolved": f"- `b/pom.xml`: 구분자에 프로젝트에서 값을 찾지 못한 속성이 있는 의존성 — `{G}:{CORE}`",
}


def test_item_lines_in_both_languages():
    for key, it in (("removed", REMOVED), ("kept", KEPT), ("not-checked", NOT_CHECKED), ("unresolved", UNRESOLVED)):
        assert markdown.upgrade_item(it) == EN_LINES[key]
        assert guide_ko._upgrade_item_ko(it, it["code"]) == KO_LINES[key]


def _report(items_, counts):
    from tests.report.test_framework_upgrade_report import info, report
    return report(up=info(items=items_, items_total=len(items_), counts=counts))


def test_both_reports_show_the_groups_and_counts():
    r = _report([REMOVED, KEPT], {"poms": 2, "family_versions": 2, "classifiers_removed": 1, "classifiers_kept": 1})
    en, ko = render_markdown(r, "en"), render_markdown(r, "ko")
    assert "framework classifiers removed 1" in en and "framework classifiers to check 1" in en
    assert EN_LINES["removed"] in en and EN_LINES["kept"] in en
    assert "Framework classifiers to check" in en and "Framework classifiers removed" in en
    assert "| 지운 프레임워크 jar 구분자(classifier) | 1 |" in ko
    assert "| 확인이 필요해 그대로 둔 프레임워크 jar 구분자(classifier) | 1 |" in ko
    assert KO_LINES["removed"] in ko and KO_LINES["kept"] in ko
    assert "**확인이 필요한 프레임워크 jar 구분자(classifier) (1건)**" in ko
    assert "**지운 프레임워크 jar 구분자(classifier) (1건)**" in ko
    for word in ("no-plain-jar", "not-checked", "CLASSIFIER_"):
        assert word not in ko                                  # the en layout is the diagnostic one: it shows codes
    assert "no-plain-jar" not in en


def test_a_run_without_the_new_items_renders_as_before():
    base = {"poms": 2, "family_versions": 2}
    without = _report([], base)
    zeros = _report([], {**base, "classifiers_removed": 0, "classifiers_kept": 0})
    assert render_markdown(without, "en") == render_markdown(zeros, "en")
    assert render_markdown(without, "ko") == render_markdown(zeros, "ko")
    assert "classifier" not in render_markdown(without, "en").lower()


# ------------------------------------------------------------------------------------------- real Maven
def _maven(tmp_path: Path):
    """(resolve(project) -> (exit, output), the developer's local repository) for real Maven offline, with a fresh
    local repository whose read-only tail is the developer's; skips when Maven, JDK 21 or the stand-in is missing."""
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
    core_dir = tail / "com/example/fw" / CORE / TARGET
    if not (core_dir / f"{CORE}-{TARGET}.jar").is_file():
        pytest.skip(f"{G}:{CORE}:{TARGET} is not in {tail} (run fixtures/libs/install.sh)")
    if (core_dir / f"{CORE}-{TARGET}-{CLS}.jar").exists():
        pytest.skip(f"a {CLS} classifier jar of {CORE} {TARGET} exists in {tail}")
    for need in (f"org/springframework/boot/spring-boot-starter-parent/{BOOT}",
                 f"org/springframework/boot/spring-boot-dependencies/{BOOT}",
                 "org/apache/maven/plugins/maven-dependency-plugin/3.8.1"):
        if not (tail / need).is_dir():
            pytest.skip(f"{tail} lacks {need}")
    fresh = tmp_path / "m2"
    fresh.mkdir(exist_ok=True)

    def resolve(project: Path, goal: str = "resolve", extra: tuple = ()) -> tuple[int, str]:
        cmd = mvnmod.with_project_mvn(cfg, mvnmod.base_command(cfg) + [
            "-o", "-B", f"-Dmaven.repo.local={fresh}", f"-Dmaven.repo.local.tail={tail}",
            f"org.apache.maven.plugins:maven-dependency-plugin:3.8.1:{goal}", *extra], project, top=project)
        cp = subprocess.run(cmd, cwd=str(project), check=False, env=mvnmod.mvn_env(cfg), capture_output=True,
                            timeout=200, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        return cp.returncode, cp.stdout + cp.stderr
    return resolve, core_dir


def _planned(project: Path, rules, text: str, f: PomFacts):
    write(project, "pom.xml", text)
    p = plan(project, rules, f)
    for rel, data in p.files.items():
        (project / rel).write_bytes(data)
    return p


@pytest.mark.integration
def test_the_upgraded_tree_resolves_only_without_the_classifier(tmp_path, rules):
    """The stand-in core 2.0.0 is in the local repository as a plain jar only. The plan that keeps `legacy` does not
    resolve; the plan that removes it does."""
    resolve, core_dir = _maven(tmp_path)
    _planned(tmp_path / "kept", rules, SPACED, facts(None))
    _planned(tmp_path / "removed", rules, SPACED, facts(Repo(PLAIN_ONLY)))
    code, text = resolve(tmp_path / "removed")
    assert code == 0, text[-4000:]
    code, text = resolve(tmp_path / "kept")
    assert code != 0 and f"{G}:{CORE}:jar:{CLS}:{TARGET}" in text, text[-4000:]
    # the developer's repository was only read
    assert not (core_dir / f"{CORE}-{TARGET}-{CLS}.jar.lastUpdated").exists()


@pytest.mark.integration
def test_a_twin_that_differs_still_resolves(tmp_path, rules):
    """R3, second case: two declarations of the same g:a stay (the twin is `provided`). Maven 3.9 warns about the
    duplicate and takes the LAST declaration; the tree resolves."""
    resolve, _core_dir = _maven(tmp_path)
    text = SPACED.replace("<dependencies>", "<dependencies>\n" + dep(G, CORE, "1.0.0", "<scope>provided</scope>"), 1)
    p = _planned(tmp_path / "p", rules, text, facts(Repo(PLAIN_ONLY)))
    assert classifiers(p.files["pom.xml"]) == []
    out = tmp_path / "deps.txt"
    code, log = resolve(tmp_path / "p", "list", (f"-DoutputFile={out}", "-DexcludeTransitive=true"))
    assert code == 0, log[-4000:]
    assert "must be unique" in log and "duplicate declaration of version" in log, log[-3000:]
    listed = out.read_text(encoding="utf-8")
    assert f"{G}:{CORE}:jar:{TARGET}:compile" in listed, listed            # the last declaration (compile) wins


def test_where_a_kept_classifier_shows():
    """en: under `## Framework upgraded` / `### Upgrade check items`; ko: under the upgrade section's
    `### 직접 확인해 주세요`, while `## 확인해 주세요` only points there (it does not list the item itself)."""
    r = _report([KEPT], {"poms": 1, "classifiers_kept": 1})
    en, ko = render_markdown(r, "en"), render_markdown(r, "ko")
    head = en.index("## Framework upgraded")
    check = en.index("### Upgrade check items (1)", head)
    assert check < en.index("- `CLASSIFIER_KEPT` Framework classifiers to check (1): ", check) < en.index(
        "  - " + EN_LINES["kept"], check) < en.index("## Handover")
    handover = en[en.index("## Handover"):]
    assert "legacy.jar" not in handover
    up_check = ko.index("### 직접 확인해 주세요", ko.index("## Example 프레임워크를 업그레이드했습니다"))
    assert up_check < ko.index("**확인이 필요한 프레임워크 jar 구분자(classifier) (1건)**", up_check) < ko.index(
        KO_LINES["kept"], up_check)
    s = ko.index("## 확인해 주세요")
    part = ko[s:ko.find("\n## ", s + 5)]
    assert ("1. **프레임워크 업그레이드에서 확인할 곳 1건** — 위 「Example 프레임워크를 업그레이드했습니다」 절의 「직접 확인해 "
            "주세요」를 먼저 봐 주세요.") in part
    assert "legacy.jar" not in part and "구분자" not in part


CORP_POM = f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>
  <groupId>com.example.corp</groupId><artifactId>corp-parent</artifactId><version>1</version><packaging>pom</packaging>
  <dependencyManagement><dependencies>
    <dependency><groupId>{G}</groupId><artifactId>{CORE}</artifactId><version>1.0.0</version>
      <classifier>{CLS}</classifier></dependency>
  </dependencies></dependencyManagement>
</project>
"""


@pytest.mark.integration
def test_versionless_under_an_outside_parent_resolves_after_the_plan(tmp_path, rules):
    """(ii) The module's parent is outside the tree and manages `g:a:jar:legacy` at 1.0.0; the module declares `g:a`
    with classifier `legacy` and no version; only the plain jar exists at the target. Kept, Maven asks for the old
    `g:a:jar:legacy:1.0.0`; removed, the entry P2 writes manages it and the tree resolves."""
    resolve, _core_dir = _maven(tmp_path)
    text = pom("app", parent=CORP, deps=cdep(v=""))
    for name, f in (("kept", facts(None)), ("removed", facts(Repo(PLAIN_ONLY)))):
        write(tmp_path / name, "corp-parent/pom.xml", CORP_POM)
        _planned(tmp_path / name / "p", rules, text, f)
    code, log = resolve(tmp_path / "removed" / "p")
    assert code == 0, log[-4000:]
    code, log = resolve(tmp_path / "kept" / "p")
    # kept without a lookup: the P2 entry carries the classifier now, so Maven asks for the TARGET classifier jar
    assert code != 0 and f"{G}:{CORE}:jar:{CLS}:{TARGET}" in log, log[-4000:]


@pytest.mark.integration
def test_versionless_with_both_jars_resolves_the_classifier_jar_at_the_target(tmp_path, rules):
    """(i) The same outside parent; both jars exist at 2.0.0 (the classifier jar made in the fresh local repository).
    Kept with no item, and Maven now resolves `g:a:jar:legacy:2.0.0`, not the parent's 1.0.0."""
    resolve, core_dir = _maven(tmp_path)
    fresh_dir = tmp_path / "m2" / "com/example/fw" / CORE / TARGET
    fresh_dir.mkdir(parents=True)
    shutil.copy2(core_dir / f"{CORE}-{TARGET}.pom", fresh_dir / f"{CORE}-{TARGET}.pom")
    shutil.copy2(core_dir / f"{CORE}-{TARGET}.jar", fresh_dir / f"{CORE}-{TARGET}.jar")
    shutil.copy2(core_dir / f"{CORE}-{TARGET}.jar", fresh_dir / f"{CORE}-{TARGET}-{CLS}.jar")
    write(tmp_path, "corp-parent/pom.xml", CORP_POM)
    p = _planned(tmp_path / "p", rules, pom("app", parent=CORP, deps=cdep(v="")),
                 facts(Repo({(CORE, CLS): "found", (CORE, None): "found"})))
    assert not [i for i in p.items if i.code.startswith("CLASSIFIER_")]
    out = tmp_path / "deps.txt"
    code, log = resolve(tmp_path / "p", "list", (f"-DoutputFile={out}", "-DexcludeTransitive=true"))
    assert code == 0, log[-4000:]
    assert f"{G}:{CORE}:jar:{CLS}:{TARGET}:compile" in out.read_text(encoding="utf-8")


@pytest.mark.integration
def test_versionless_under_the_framework_parent_resolves_after_the_plan(tmp_path, rules):
    """(iii) The stand-in framework parent 1.0.0 (outside the tree) manages plain `example-fw-web`; the module declares
    it with classifier `legacy` and no version. Kept, Maven finds no version for `...:jar:legacy`; removed, the
    raised parent 2.0.0 manages it and the tree resolves."""
    resolve, core_dir = _maven(tmp_path)
    repo = core_dir.parents[1]
    for need in ("example-fw-parent/1.0.0", "example-fw-parent/2.0.0", "example-fw-web/2.0.0"):
        if not (repo / need).is_dir():
            pytest.skip(f"the stand-in {need} is not in the local repository")
    text = pom("app", parent=FW_PARENT, deps=dep(G, CORE, "1.0.0") + cdep(a="example-fw-web", v=""))
    for name, f in (("kept", facts(None)), ("removed", facts(Repo({("example-fw-web", None): "found"})))):
        p = _planned(tmp_path / name, rules, text, f)
        assert xp_parent_version(p.files["pom.xml"]) == TARGET
    code, log = resolve(tmp_path / "removed")
    assert code == 0, log[-4000:]
    code, log = resolve(tmp_path / "kept")
    assert code != 0 and f"{G}:example-fw-web:jar:{CLS}" in log and "is missing" in log, log[-4000:]
