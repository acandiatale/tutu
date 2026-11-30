"""The fixture `fw-upgrade-rootless` has the company shape and upgrades as `APP/pom.xml` being the root.

The company shape (docs/INTERFACES.md "v2.1z-co"): no `pom.xml` at the project root, `APP/pom.xml` is parent and
aggregator of `APP/BATCH` (jar), `APP/WEB` (war) and `APP/EAR` (ear); `DB/`, `STATIC/` and `DEV/` hold no pom.
Here the intake's own planner (`sbmig.analyze.aggregator`) writes the generated root into a temp copy, and
`sbmig.fwupgrade.pipeline` runs with `UpgradeOptions.generated_root` (hand-filled facts as in
`test_fixture_upgrade`). The run's removal of that pom, the commits, the report and the built ear are asserted by
the fixture's expected.json in the real run: `scripts/e2e.py --only fw-upgrade-rootless`; the last test checks that
expected.json keeps pinning them. Unit speed: no Maven, no JVM.
"""
from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest
from lxml import etree

from sbmig.analyze.aggregator import aggregator_pom_text, plan_aggregator, write_aggregator
from sbmig.analyze.analyzer import PathView
from sbmig.fwupgrade.model import UpgradeOptions
from sbmig.fwupgrade.pipeline import check_result, upgradable_summary, upgrade_project
from sbmig.fwupgrade.rules import load_rules
from sbmig.loop.upgrade import apply_edits
from sbmig.report.i18n import tr_line
from tests.fwupgrade import test_fixture_upgrade as fx

NAME = "fw-upgrade-rootless"
FIXTURE = fx.FIXTURES / NAME
POM_NS = {"m": "http://maven.apache.org/POM/4.0.0"}
NO_POM_DIRS = ("DB", "STATIC", "DEV")
HANDOVER = ("no pom.xml at the project root: sbmig used a temporary root pom listing APP for this run and "
            "removed it again; the result keeps the project's own structure, build it from APP as before")
HANDOVER_KO = ("프로젝트 루트에 pom.xml이 없어 실행하는 동안에만 임시 루트 pom을 만들어 썼고 결과에는 넣지 않았습니다. "
               "빌드는 예전처럼 `APP`에서 하시면 됩니다.")
IGNORE = shutil.ignore_patterns("target", "replay", "expected.json", "sbmig.e2e.yml", "README.md")


def pom(path: Path) -> etree._Element:
    return etree.parse(str(path)).getroot()


def text(root: etree._Element, xpath: str) -> str | None:
    return root.findtext(xpath, namespaces=POM_NS)


def files_under(root: Path, top: str) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted((root / top).rglob("*")) if p.is_file()}


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    """The fixture as uploaded, the generated root written by the intake's planner, then the upgrade."""
    root = tmp_path_factory.mktemp("rootless") / NAME
    shutil.copytree(FIXTURE, root, ignore=IGNORE)
    asis = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    plan = plan_aggregator(PathView(root))
    assert plan is not None
    write_aggregator(PathView(root), plan, restructure_follows=False)
    generated = (root / "pom.xml").read_bytes()
    rules = load_rules("Example", fx.overlay(NAME))
    summary = upgradable_summary(root, rules, fx.core_match, "pom.xml")
    assert summary.framework and summary.upgradable, summary.reason
    facts = dataclasses.replace(fx.facts(NAME), asis_poms={k: v for k, v in asis.items() if k.endswith("pom.xml")})
    res = upgrade_project(root, rules, UpgradeOptions(framework="Example", core_match=fx.core_match, facts=facts,
                                                      generated_root="pom.xml"))
    assert res.upgraded and res.errors == [], res.errors
    assert check_result(root, res) == []
    apply_edits(root, res.edits, root.parent / "aside", root.parent / "apply.json").finish()
    return root, res, asis, plan, generated


# ------------------------------------------------------------------------------------------------- as uploaded
def test_the_fixture_has_the_company_shape():
    assert not (FIXTURE / "pom.xml").exists()
    assert sorted(p.relative_to(FIXTURE).as_posix() for p in FIXTURE.rglob("pom.xml")) == \
        ["APP/BATCH/pom.xml", "APP/EAR/pom.xml", "APP/WEB/pom.xml", "APP/pom.xml"]
    top = pom(FIXTURE / "APP/pom.xml")
    assert top.find("m:parent", POM_NS) is None and text(top, "m:packaging") == "pom"
    assert [m.text for m in top.findall("m:modules/m:module", POM_NS)] == ["BATCH", "WEB", "EAR"]
    assert text(pom(FIXTURE / "APP/EAR/pom.xml"), "m:packaging") == "ear"
    assert text(pom(FIXTURE / "APP/WEB/pom.xml"), "m:packaging") == "war"
    assert (FIXTURE / "APP/WEB/src/main/webapp/WEB-INF/web.xml").is_file()
    assert not list((FIXTURE / "APP/BATCH").rglob("web.xml"))
    for d in NO_POM_DIRS:
        assert files_under(FIXTURE, d) and not list((FIXTURE / d).rglob("pom.xml")), d
    # the EAR's own group: the generated root takes it, the application class must not
    assert text(pom(FIXTURE / "APP/EAR/pom.xml"), "m:groupId") == "com.example.ledger.deploy"
    assert text(top, "m:groupId") == "com.example.ledger"


def test_the_intake_plans_a_root_for_the_single_top_pom(run):
    _root, _res, _asis, plan, generated = run
    assert plan.modules == ["APP"]
    assert plan.group_id == "com.example.ledger.deploy" and plan.name == "ledger"
    text_ = generated.decode("utf-8")
    assert text_ == aggregator_pom_text(plan, restructure_follows=False)
    assert "The restructure merges them" not in text_ and "<module>APP</module>" in text_


# ------------------------------------------------------------------------------------------------- the upgrade
def test_the_generated_root_is_never_edited_and_has_no_row(run):
    root, res, _asis, _plan, generated = run
    assert (root / "pom.xml").read_bytes() == generated
    assert not any("pom.xml" in (e.path, e.dest) for e in res.edits)
    rows = [(r["path"], r["packaging"], r["web"], r["changed"], r["edited"]) for r in res.modules]
    # BATCH and EAR change only through their parent APP/pom.xml: changed, not edited
    assert rows == [("APP", "pom", "false", "true", "true"), ("APP/BATCH", "jar", "false", "true", "false"),
                    ("APP/WEB", "war", "true", "true", "true"), ("APP/EAR", "ear", "false", "true", "false")]
    for module in ("APP/BATCH", "APP/EAR"):
        assert not any(e.path.startswith(f"{module}/") or e.dest.startswith(f"{module}/") for e in res.edits), module
    assert not any(i.file == "pom.xml" for i in res.items)


def test_app_pom_is_the_root_the_upgrade_raises(run):
    root, _res, _asis, _plan, _gen = run
    top = pom(root / "APP/pom.xml")
    assert (text(top, "m:parent/m:groupId"), text(top, "m:parent/m:artifactId"), text(top, "m:parent/m:version")) \
        == ("org.springframework.boot", "spring-boot-starter-parent", "4.1.0")
    assert text(top, "m:properties/m:example-fw.version") == "2.0.0"
    assert text(top, "m:properties/m:java.version") == "21"
    for module in ("BATCH", "WEB", "EAR"):           # the modules keep APP as their parent
        p = pom(root / f"APP/{module}/pom.xml")
        assert text(p, "m:parent/m:artifactId") == "ledger-app", module
    assert "spring-boot" not in (root / "APP/BATCH/pom.xml").read_text(encoding="utf-8")
    assert "spring-boot" not in (root / "APP/EAR/pom.xml").read_text(encoding="utf-8")


def test_the_application_class_takes_the_group_of_app_pom(run):
    root, res, _asis, _plan, _gen = run
    apps = [e.path for e in res.edits if e.path.endswith("Application.java")]
    assert apps == ["APP/WEB/src/main/java/com/example/ledger/boot/LedgerWebApplication.java"]
    src = (root / apps[0]).read_text(encoding="utf-8")
    assert src.startswith("package com.example.ledger.boot;") and "deploy" not in src
    assert not list(root.rglob("deploy"))


def test_the_folders_without_a_pom_are_untouched(run):
    root, res, asis, _plan, _gen = run
    for d in NO_POM_DIRS:
        assert not any(e.path.startswith(f"{d}/") or e.dest.startswith(f"{d}/") for e in res.edits), d
        assert files_under(root, d) == {k: v for k, v in asis.items() if k.startswith(f"{d}/")}, d


def test_the_web_module_is_made_a_boot_application(run):
    root, res, _asis, _plan, _gen = run
    web = "APP/WEB/src/main/webapp/WEB-INF"
    assert sorted(res.removed) == [f"{web}/{n}" for n in ("action-servlet.xml", "json-servlet.xml", "web.xml")]
    assert (root / web / "jsp/ledger/list.jsp").is_file()
    assert {i.code for i in res.items} >= {"NOT_WEB", "XML_BEANS_KEPT"}
    not_web = sorted((i.file, i.what) for i in res.items if i.code == "NOT_WEB")
    assert not_web == [("APP/BATCH/pom.xml", "APP/BATCH"), ("APP/EAR/pom.xml", "ear-packaging: APP/EAR")]
    kept = sorted(i.what for i in res.items if i.code == "CORE_BEAN_KEPT")
    assert kept == ["datasource-not-moved: queryLoader", "datasource-not-moved: queryManager"]


# ------------------------------------------------------------------------------------------------- the words
def test_the_hand_over_line_has_its_korean_sentence():
    assert tr_line("ko", HANDOVER) == HANDOVER_KO


def test_the_korean_module_table_reads_true_for_this_result(run):
    """「처리」 per row: BATCH and EAR changed only through APP/pom.xml, so their files are named untouched."""
    from sbmig.report.guide_ko import module_how_ko

    _root, res, _asis, _plan, _gen = run
    assert {r["path"]: module_how_ko(res, r) for r in res.modules} == {
        "APP": "버전과 XML 설정에서 필요한 부분만 고침",
        "APP/BATCH": "파일은 그대로이고 부모 pom의 변경이 적용됨",
        "APP/WEB": "Spring Boot 애플리케이션으로 바꿈",
        "APP/EAR": "파일은 그대로이고 부모 pom의 변경이 적용됨",
    }


def test_expected_json_pins_what_the_rule_promises():
    """The real run's assertions: removal, flags, the hand-over line, the module rows, no root pom anywhere
    delivered, the three folders byte-identical, the result built from APP/."""
    exp = json.loads((FIXTURE / "expected.json").read_text(encoding="utf-8"))["expect"]
    assert exp["success"] and exp["exit_code"] == 0 and exp["max_llm_calls"] == 0
    assert {"aggregator-generated", "aggregator-removed", "framework-upgraded"} <= set(exp["flags"])
    assert HANDOVER in exp["followups_contains"] and HANDOVER in exp["handover"]["from_here_contains"]
    events = exp["journal_events"]
    assert {"event": "aggregator_generated", "path": "pom.xml", "modules": ["APP"]} in events
    assert {"event": "aggregator_removed", "path": "pom.xml", "modules": ["APP"]} in events
    up = next(e for e in events if e["event"] == "framework_upgraded")
    assert [up[f"modules.{i}.path"] for i in range(4)] == ["APP", "APP/BATCH", "APP/WEB", "APP/EAR"]
    assert {"event": "framework_upgraded", "modules.4.path": "regex:.*"} in exp["journal_events_absent"]
    assert {"event": "aggregator_kept"} in exp["journal_events_absent"]
    assert [e["event"] for e in exp["journal_sequence"]][-1] == "aggregator_removed"
    checks = [next(iter(c.items())) for c in exp["post_checks"]]
    assert ("file_absent", {"path": "pom.xml"}) in checks
    zip_check = next(s for k, s in checks if k == "archive_entries" and s["path"] == "../result.zip")
    assert r"project/pom\.xml" in zip_check["absent"] and r"project/APP/pom\.xml" in zip_check["present"]
    same = {s["path"] for k, s in checks if k == "file_same_as"}
    assert same == {p for d in NO_POM_DIRS for p in files_under(FIXTURE, d)}
    built = {s["path"] for k, s in checks if k == "archive_entries"}
    assert {"APP/BATCH/target/ledger-batch-1.0.0.jar", "APP/WEB/target/ledger-web.war",
            "APP/EAR/target/ledger.ear"} <= built
    assert up["modules.1.edited"] == up["modules.3.edited"] == "false"
    assert up["modules.0.edited"] == up["modules.2.edited"] == "true"
    others = {(s["path"], s.get("contains")) for k, s in checks if k == "file_contains"}
    assert ("../errors.md", "# Error list — ledger-app — ") in others
    assert ("../upgrade/items.json", '"what": "ear-packaging: APP/EAR"') in others
    report = [s for k, s in checks if k == "file_contains" and s["path"] == "../report.md"]
    texts = [s.get("contains") or "" for s in report]
    assert any("4 pom(s)" in x for x in texts)
    assert any("`APP/EAR` (files untouched, the parent pom's changes apply, ear)" in x for x in texts)
    assert any("the WAR this EAR packages is now a Spring Boot application" in x for x in texts)
    assert any("kept because no datasource was moved" in x for x in texts)
    # the recipes also touch the generated root; the count names only files of the delivered tree
    assert any(x.endswith("UpgradeSpringFramework_7_0 | 5 | yes |") for x in texts)
    # the javax inventory runs while the generated root still exists (the upgrade leaves no javax jar)
    assert {"event": "javax_api_inventory", "jars": []} in events
    assert "javax-api-on-classpath" in exp["forbidden_flags"]
    assert any(s.get("contains") == HANDOVER and s.get("not_contains") == "no aggregator pom: sbmig generated"
               for s in report)
