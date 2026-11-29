"""The plan of a framework run whose framework was upgraded at intake (out/scratch/fwupgrade/WAVE2.md design point 3).

The scope stays jdk-jakarta (`decide_scope` is not changed): transform.rewrite, transform.jsp_jakarta, verify.build;
no restructure, no company parents, no structure review. Two differences when the profile carries
`framework.way == "upgrade"`: the recipe buckets are those a full run of the project's case uses (unless
`upgrade.recipe_sets` names others), and the scope note says "framework upgrade planned to <version> on Spring Boot
<version>". The fix-loop switch (`upgrade.fix_loop`) is marked on the profile by the orchestrator
(tests/loop/test_intake_upgrade.py); the planner only words it."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.analyze import analyze_path
from sbmig.core.models import FrameworkEvidence, FrameworkUse, ProjectProfile
from sbmig.plan import build_plan
from sbmig.plan.planner import upgraded_profile
from tests.analyze.helpers import make_boot27, make_spring_legacy

FW = "com.example.fw:example-fw-core"
J21 = "org.openrewrite.java.migrate.UpgradeToJava21"
JAKARTA = "org.openrewrite.java.migrate.jakarta.JavaxMigrationToJakarta"


def _marked(profile: ProjectProfile, way: str = "upgrade", fix_loop: bool = True) -> ProjectProfile:
    from sbmig.plan.planner import upgrade_reason
    reason = upgrade_reason("2.0.0", "4.1.0") if way else "framework artifact found → scope jdk-jakarta"
    profile.framework = FrameworkUse(
        patterns=[FW], evidence=[FrameworkEvidence(source="direct", artifact=FW, version="1.0.0", where="pom.xml")],
        scope="jdk-jakarta", reason=reason, way=way, fix_loop=fix_loop)
    return profile


def _recipes(plan, sid="transform.rewrite"):
    return [r.id for r in next(s for s in plan.steps if s.id == sid).recipes]


def _no_restructure(plan):
    assert not any(s.id.startswith(("restructure.", "transform.compile")) for s in plan.steps)


@pytest.fixture
def boot_profile(tmp_path: Path, cfg):
    cfg.framework.artifacts = [FW]
    return analyze_path(make_boot27(tmp_path), cfg)


@pytest.fixture
def legacy_profile(tmp_path: Path, cfg):
    cfg.framework.artifacts = [FW]
    return analyze_path(make_spring_legacy(tmp_path), cfg)


def test_upgraded_profile_reads_the_way(boot_profile):
    assert not upgraded_profile(boot_profile) and not upgraded_profile(None)
    assert upgraded_profile(_marked(boot_profile))
    assert not upgraded_profile(_marked(boot_profile, way=""))


def test_boot_case_gets_the_full_run_buckets(boot_profile, cfg):
    full = build_plan(boot_profile.model_copy(update={"framework": None}, deep=True), cfg)
    plan = build_plan(_marked(boot_profile), cfg)
    assert plan.scope == "jdk-jakarta"
    _no_restructure(plan)
    assert [s.id for s in plan.steps] == ["transform.rewrite", "transform.framework_upgrade", "verify.build"]
    up = plan.steps[1]
    assert up.phase.value == "transform" and up.params == {"mode": "framework_upgrade"}
    # the same recipes a full run of this Spring Boot project plans
    assert _recipes(plan) == _recipes(full)
    assert set(cfg.openrewrite.recipes.spring_boot_4) <= set(_recipes(plan))
    note = plan.notes[0]
    assert note.startswith("scope: jdk-jakarta") and "framework upgrade planned to 2.0.0 on Spring Boot 4.1.0" in note
    assert "framework version are kept" not in note and "with the fix loop" in note
    assert any("recipe sets of a full spring_boot run" in n for n in plan.notes)
    assert "framework upgrade planned" in plan.steps[0].reason and "at intake" not in plan.steps[0].reason


def test_legacy_case_gets_the_full_run_buckets(legacy_profile, cfg):
    full = build_plan(legacy_profile.model_copy(update={"framework": None}, deep=True), cfg)
    plan = build_plan(_marked(legacy_profile), cfg)
    _no_restructure(plan)
    assert _recipes(plan) == _recipes(full)
    assert JAKARTA in _recipes(plan) and set(cfg.openrewrite.recipes.spring_framework_7) <= set(_recipes(plan))


def test_upgrade_recipe_sets_win(boot_profile, cfg):
    cfg.upgrade.recipe_sets = ["jdk21", "jakarta"]
    plan = build_plan(_marked(boot_profile), cfg)
    ids = _recipes(plan)
    assert J21 in ids and JAKARTA in ids
    assert not set(cfg.openrewrite.recipes.spring_boot_4) & set(ids)
    assert "upgrade.recipe_sets" in plan.notes[0]
    assert any("upgrade.recipe_sets (jdk21, jakarta)" in n for n in plan.notes)


def test_framework_recipe_sets_do_not_apply_to_an_upgraded_run(boot_profile, cfg):
    cfg.framework.recipe_sets = ["jdk21"]
    plan = build_plan(_marked(boot_profile), cfg)
    assert set(cfg.openrewrite.recipes.spring_boot_4) <= set(_recipes(plan))


def test_a_reduced_run_is_unchanged(boot_profile, cfg):
    plan = build_plan(_marked(boot_profile, way=""), cfg)
    assert _recipes(plan) == [i for i in [*cfg.openrewrite.recipes.jdk21, *cfg.openrewrite.recipes.jakarta]
                              if i in _recipes(plan)]
    assert not set(cfg.openrewrite.recipes.spring_boot_4) & set(_recipes(plan))
    assert "the parent poms and the framework version are kept" in plan.notes[0]


def test_fix_loop_off_is_worded(boot_profile, cfg):
    plan = build_plan(_marked(boot_profile, fix_loop=False), cfg)
    assert "without the fix loop (upgrade.fix_loop)" in plan.notes[0]


def test_jsps_get_the_rename_with_the_boot_set(boot_profile, cfg):
    p = _marked(boot_profile)
    p.source.jsp_count = 2
    plan = build_plan(p, cfg)
    assert [s.id for s in plan.steps] == ["transform.rewrite", "transform.jsp_jakarta", "transform.framework_upgrade",
                                          "verify.build"]
    reduced = _marked(boot_profile.model_copy(deep=True), way="")
    reduced.source.jsp_count = 2
    cfg.framework.recipe_sets = ["jdk21"]
    assert "transform.jsp_jakarta" not in [s.id for s in build_plan(reduced, cfg).steps]


def test_a_profile_without_sources_still_gets_the_step(boot_profile, cfg):
    p = _marked(boot_profile)
    p.source.java_files = 0
    assert [s.id for s in build_plan(p, cfg).steps] == ["transform.framework_upgrade", "verify.build"]
