"""v2.1z-es part A: the framework ways `upgrade` and `reduced` normalise a module that builds from folders outside
itself, like a full migration; `normalize.framework: false` gives every framework run as before; the way `convert`,
the remediation flow and a dry run never normalise. A run that normalised never says that the project's structure
or folders were not changed (reports in both layouts, the hand-over lines, the page)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from sbmig.core.config import NormalizeConfig, load_config
from sbmig.core.models import (
    FLOW_FULL,
    FRAMEWORK_MODE_CONVERT,
    FRAMEWORK_MODE_REDUCED,
    FRAMEWORK_MODE_UPGRADE,
    LayoutNormalization,
)
from sbmig.loop import orchestrator as orch_mod
from sbmig.loop import upgrade as up
from sbmig.loop.normalize_step import wanted
from sbmig.report.i18n import tr_line


def _orch(*, mode: str = FRAMEWORK_MODE_UPGRADE, reduced: bool = True, framework: bool | None = None,
          nmode: str = "auto", flow: str = FLOW_FULL, dry_run: bool = False, done=None, listing: bool = True,
          cfg_without_key: bool = False):
    ncfg = SimpleNamespace(mode=nmode) if cfg_without_key else NormalizeConfig(
        mode=nmode, **({} if framework is None else {"framework": framework}))
    return SimpleNamespace(cfg=SimpleNamespace(normalize=ncfg), _normalization=done, _flow=flow, _dry_run=dry_run,
                           _framework_mode=mode, reduced_scope=reduced,
                           _packaging_asis={"entries": []} if listing else None,
                           _packaging=object() if listing else None)


# ----------------------------------------------------------------------------------------------------- wanted()
@pytest.mark.parametrize("mode,reduced,expect", [
    (FRAMEWORK_MODE_UPGRADE, True, True),     # the upgrade way (a reduced-scope run)
    (FRAMEWORK_MODE_REDUCED, True, True),     # the reduced way, also a fall-back to it decided at the start
    (FRAMEWORK_MODE_CONVERT, True, False),    # never the conversion
    (FRAMEWORK_MODE_CONVERT, False, False),
    ("", True, False),                        # a reduced-scope run with no framework way: refused as before
    ("", False, True),                        # a full migration: as before
    (FRAMEWORK_MODE_UPGRADE, False, True),    # a framework project migrated fully (framework.scope: full): as before
    (FRAMEWORK_MODE_REDUCED, False, True),
])
def test_wanted_in_every_mode(mode, reduced, expect):
    assert wanted(_orch(mode=mode, reduced=reduced)) is expect


@pytest.mark.parametrize("mode,reduced,expect", [
    (FRAMEWORK_MODE_UPGRADE, True, False),
    (FRAMEWORK_MODE_REDUCED, True, False),
    ("", False, True),                        # a full migration does not read the setting
    (FRAMEWORK_MODE_UPGRADE, False, True),
])
def test_wanted_with_the_setting_off_is_as_before(mode, reduced, expect):
    assert wanted(_orch(mode=mode, reduced=reduced, framework=False)) is expect


def test_a_setting_object_without_the_key_reads_as_on():
    assert wanted(_orch(cfg_without_key=True)) is True


@pytest.mark.parametrize("kw", [
    {"nmode": "off"}, {"flow": "remediation"}, {"dry_run": True}, {"listing": False},
    {"done": LayoutNormalization(state="undone")}, {"done": LayoutNormalization(state="normalized")},
])
@pytest.mark.parametrize("mode", [FRAMEWORK_MODE_UPGRADE, FRAMEWORK_MODE_REDUCED, ""])
def test_the_other_conditions_still_hold_for_every_way(kw, mode):
    assert wanted(_orch(mode=mode, reduced=bool(mode), **kw)) is False


# ----------------------------------------------------------------------------------------------------- the setting
def test_setting_defaults_to_true_and_reads_false(tmp_path):
    assert NormalizeConfig().framework is True
    from pathlib import Path
    art = Path(orch_mod.__file__).parents[2] / "config" / "artifacts.local-e2e.yml"
    assert load_config(art).normalize.framework is True                # config/default.yml
    yml = tmp_path / "off.yml"
    yml.write_text("normalize:\n  framework: false\n", encoding="utf-8")
    cfg = load_config(art, yml)
    assert cfg.normalize.framework is False and cfg.normalize.mode == "auto"


def test_default_yml_writes_the_key_with_its_comment():
    from pathlib import Path
    text = (Path(orch_mod.__file__).parents[2] / "config" / "default.yml").read_text(encoding="utf-8")
    block = text.split("\nnormalize:\n", 1)[1].split("\n\n", 1)[0]
    assert "  framework: true" in block


# ----------------------------------------------------------------------------------------------------- hand-over lines
def test_root_line_of_a_normalised_run_does_not_say_the_structure_is_kept():
    assert orch_mod.ROOT_KEEPS_STRUCTURE in orch_mod.ROOT_POM_REMOVED_LINE.format(module="APP")
    prof = orch_mod.ROOT_POM_REMOVED_PROFILES_LINE.format(module="APP", dirs="APP/X", ids="dev")
    assert orch_mod.ROOT_KEEPS_STRUCTURE in prof
    for line in (orch_mod.ROOT_POM_REMOVED_LINE.format(module="APP"), prof):
        new = line.replace(orch_mod.ROOT_KEEPS_STRUCTURE, orch_mod.ROOT_KEEPS_MODULES)
        assert "structure" not in new
        ko_old, ko_new = tr_line("ko", line), tr_line("ko", new)
        assert ko_new == ko_old and ko_new != new            # same Korean, which never spoke of the structure
        assert "구조" not in ko_new


@pytest.mark.parametrize("code", [up.SKIP_NOTHING, up.SKIP_NO_RECIPES])
@pytest.mark.parametrize("recipes", [None, ["org.openrewrite.java.migrate.UpgradeToJava21"]])
def test_step_skip_line_of_a_normalised_run(code, recipes):
    old = up.skipped_line(code, recipes)
    assert up.skipped_line(code, recipes, False) == old                # bytes as before without normalisation
    new = up.skipped_line(code, recipes, True)
    assert up.NOTHING_RESTRUCTURED in old and up.NOTHING_RESTRUCTURED not in new and up.NOTHING_CHANGED in new
    assert up.skip_reason_of(old) == code and up.skip_reason_of(new) == code
    ko_old, ko_new = tr_line("ko", old), tr_line("ko", new)
    assert "구조도 바꾸지 않았습니다." in ko_old and "구조" not in ko_new
    assert "프레임워크 버전은 그대로 두었고 업그레이드로 바꾼 파일은 없습니다." in ko_new
    assert ko_new != new


@pytest.mark.parametrize("code", [up.SKIP_BOOT_LINE, up.SKIP_NO_ROOT_POM, up.SKIP_NOT_DECLARED])
def test_other_skip_lines_do_not_change(code):
    assert up.skipped_line(code, None, True) == up.skipped_line(code)
