"""The kept Spring Boot BOM pin of two poms: the pom plan's items, and the clean-up of the record after a version tidy.

The removed row of the second test is written by hand: `plan_version_tidy` skips import entries today, so it makes no
such row itself. The test holds the clean-up to its contract (a pom's item goes with that pom's pin only)."""
from __future__ import annotations

import json
from dataclasses import asdict

import pytest

from sbmig.core.workspace import Workspace
from sbmig.fwupgrade.modules import upgradable_summary
from sbmig.fwupgrade.pomplan import plan_poms
from sbmig.fwupgrade.rules import load_rules
from sbmig.loop import upgrade as up
from tests.fwupgrade.test_modules import CORE, G, core_match, dep, pom, write
from tests.fwupgrade.test_pomplan import BOOT_DEPS, facts_imports
from tests.loop.test_version_tidy_step import UpgradeInfo, _pin_row

BOM = "org.springframework.boot:spring-boot-dependencies"


@pytest.fixture
def pinned(tmp_path):
    """Modules `a` and `b` both import Spring Boot's BOM above the target; the upgrade record as the plan made it."""
    src = tmp_path / "src" / "up"
    write(src, "pom.xml", pom("shop", packaging="pom", modules=["a", "b"]))
    for m in ("a", "b"):
        write(src, f"{m}/pom.xml", pom(m, managed=BOOT_DEPS.format(v="9.9.0"), deps=dep(G, CORE, "1.0.0")))
    rules = load_rules("Example")
    plan = plan_poms(src, upgradable_summary(src, rules, core_match), rules, facts_imports())
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-two-pins")
    sha = ws.git_init()
    items = [asdict(i) for i in plan.items]
    info = UpgradeInfo(upgraded=True, commit=sha or ws.head(), counts=dict(plan.counts), items=items,
                       items_total=len(items))
    d = ws.run_dir / up.UPGRADE_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / up.ITEMS_FILE).write_text(json.dumps(items))
    return ws, info


def _pins(items) -> list[tuple[str, str]]:
    return [(i["file"], i["what"]) for i in items if i["code"] == up.PIN_KEPT_CODE]


def test_both_poms_that_keep_the_same_pin_are_named(pinned):
    _ws, info = pinned
    assert info.counts["newer_pins_kept"] == 2
    assert _pins(info.items) == [("a/pom.xml", BOM), ("b/pom.xml", BOM)]


def test_the_pin_that_stays_is_still_named_after_the_other_was_tidied(pinned):
    ws, info = pinned
    up.drop_tidied_pins(info, ws, [_pin_row(pom="a/pom.xml")])
    assert info.counts["newer_pins_kept"] == 1
    assert _pins(info.items) == [("b/pom.xml", BOM)]
    assert _pins(json.loads((ws.run_dir / up.UPGRADE_DIR / up.ITEMS_FILE).read_text())) == [("b/pom.xml", BOM)]
