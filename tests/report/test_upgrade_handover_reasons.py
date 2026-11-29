"""The version table of a framework run (`HandoverSummary.changes`, both reports) attributes a change to what made
it. In an upgraded run the upgrade commit (`report.upgrade.commit`) tells which versions the
`transform.framework_upgrade` step changed: a family version, a version handed to the Boot parent's management, and
a version a recipe changed before the step are told apart. A run that is not upgraded keeps its reasons."""
from __future__ import annotations

from sbmig.analyze.pom_parser import parse_poms
from sbmig.core.models import CaseType, MigrationPlan, ProjectProfile, UpgradeInfo
from sbmig.report import render_markdown
from sbmig.core.models import DecisionKind, FixAttempt, Phase, PhaseResult, TriageDecision
from sbmig.report.handover import (REASON_RECIPE, REASON_RECIPE_OR_UPGRADE, REASON_UPGRADE,
                                   REASON_UPGRADE_AND_OTHER, REASON_UPGRADE_AND_RECIPE, build_handover)
from tests.restructure.helpers import make_ws

from .test_handover import make_report

POM = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example.shop</groupId><artifactId>order-web</artifactId><version>1.0</version>
  <packaging>war</packaging>
  <properties>
    <fw.version>{fw}</fw.version>
    <spring.version>{spring}</spring.version>
  </properties>
  <dependencies>
    <dependency><groupId>com.example.fw</groupId><artifactId>example-fw-core</artifactId>
      <version>${{fw.version}}</version></dependency>
    <dependency><groupId>org.springframework</groupId><artifactId>spring-webmvc</artifactId>
      <version>${{spring.version}}</version></dependency>
    <dependency><groupId>com.h2database</groupId><artifactId>h2</artifactId>{h2}</dependency>
    <dependency><groupId>commons-io</groupId><artifactId>commons-io</artifactId><version>{io}</version></dependency>
  </dependencies>
</project>
"""


def pom(fw="1.0.0", spring="5.3.39", h2="<version>1.4.200</version>", io="2.6") -> str:
    return POM.format(fw=fw, spring=spring, h2=h2, io=io)


def _run(tmp_path, *, upgraded=True, commit=True):
    ws = make_ws(tmp_path, {"pom.xml": pom()}, "order-web")
    poms, _ = parse_poms(ws)
    profile = ProjectProfile(root=str(ws.root), name="order-web", case_type=CaseType.SPRING_LEGACY, poms=poms,
                             root_pom=poms[0])
    # the recipes: commons-io raised and spring.version raised
    ws.write("pom.xml", pom(spring="7.0.11", io="2.16.1"))
    ws.commit("rewrite: transform.rewrite")
    # the upgrade step: the family version, h2 handed to the Boot BOM, spring.version handed over too
    ws.write("pom.xml", pom(fw="2.0.0", spring="7.0.8", h2="", io="2.16.1"))
    sha = ws.commit("upgrade: framework on Spring Boot")
    plan = MigrationPlan(profile_fingerprint="f", case_type=profile.case_type, steps=[], scope="jdk-jakarta")
    up = UpgradeInfo(upgraded=upgraded, framework="Example", to_version="2.0.0", commit=sha if commit else "")
    r = make_report(plan=plan, upgrade=up if upgraded else None, phases=[], profile=profile)
    return ws, profile, r


def _reasons(h) -> dict[str, str]:
    return {c.key: c.reason for c in h.changes}


def test_upgraded_run_attributes_each_change_to_what_made_it(tmp_path):
    ws, profile, r = _run(tmp_path)
    got = _reasons(build_handover(profile, ws, r))
    assert got["com.example.fw:example-fw-core"] == REASON_UPGRADE                  # the family version
    assert got["org.springframework:spring-webmvc"] == REASON_UPGRADE_AND_RECIPE    # recipe, then the upgrade
    assert got["commons-io:commons-io"] == REASON_RECIPE                            # the recipe only
    h = build_handover(profile, ws, r)
    assert "com.h2database:h2" in got and got["com.h2database:h2"] == REASON_UPGRADE  # handed to the BOM
    r.handover = h
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    assert "| 의존성 `com.example.fw:example-fw-core` | 1.0.0 | 2.0.0 | 프레임워크 업그레이드 |" in ko
    assert "| 프레임워크 업그레이드와 OpenRewrite 레시피 |" in ko and "또는 빌드 오류 수정" not in ko
    assert "| 의존성 `commons-io:commons-io` | 2.6 | 2.16.1 | OpenRewrite 레시피 |" in ko
    assert "framework upgrade" in en


def test_without_the_commit_the_reason_does_not_guess(tmp_path):
    ws, profile, r = _run(tmp_path)
    r.upgrade.commit = "0" * 40                                                    # not in this repository
    got = _reasons(build_handover(profile, ws, r))
    assert set(got.values()) == {REASON_RECIPE_OR_UPGRADE}
    assert "OpenRewrite 레시피 또는 프레임워크 업그레이드(위의 업그레이드 절 참고)" in render_markdown(
        r.model_copy(update={"handover": build_handover(profile, ws, r)}), "ko")


def test_a_run_that_is_not_upgraded_keeps_its_reasons(tmp_path):
    ws, profile, r = _run(tmp_path, upgraded=False)
    h = build_handover(profile, ws, r)
    assert set(_reasons(h).values()) == {REASON_RECIPE}
    # the same report with an upgrade record that was skipped (upgraded=False) is byte-identical
    r2 = r.model_copy(update={"upgrade": UpgradeInfo(upgraded=False, framework="Example")})
    assert build_handover(profile, ws, r2).model_dump() == h.model_dump()


def _attempt(applied: bool) -> PhaseResult:
    a = FixAttempt(id="a1", phase=Phase.VERIFY, iteration=1, cluster_id="case:c1", outcome="no_change",
                   decision=TriageDecision(cluster_id="case:c1", kind=DecisionKind.SCRIPT), applied=applied)
    return PhaseResult(phase=Phase.VERIFY, attempts=[a])


def test_an_applied_fix_attempt_keeps_the_either_or_reason(tmp_path):
    ws, profile, r = _run(tmp_path)
    r.phases = [_attempt(applied=True)]
    got = _reasons(build_handover(profile, ws, r))
    assert got["org.springframework:spring-webmvc"] == REASON_UPGRADE_AND_OTHER
    assert got["com.example.fw:example-fw-core"] == REASON_UPGRADE


def test_a_fix_attempt_that_was_not_applied_names_only_the_recipes(tmp_path):
    ws, profile, r = _run(tmp_path)
    r.phases = [_attempt(applied=False)]
    assert _reasons(build_handover(profile, ws, r))["org.springframework:spring-webmvc"] == REASON_UPGRADE_AND_RECIPE
