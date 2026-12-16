"""The shared-property guard sees a property written through the property (v2.1z-el, rule 3a), and the newest release
in the `no_candidate_version` words (rule 3c).

The guard's sentence is unchanged; only its reach grows: `<jcl.version>${spring.version}</jcl.version>` makes the
artifacts declared with `${jcl.version}` users of `${spring.version}` (any depth, cycles seen once), and through the
inventory's roots it reads the poms of a tree without a top pom. An artifact that is only transitive never blocks a
raise (spring-core 7 simply stops bringing spring-jcl)."""
from __future__ import annotations

import types

from sbmig.core.config import RemediationConfig, RemediationPolicyConfig
from sbmig.remediations import i18n
from sbmig.remediations import planner as P
from sbmig.remediations.inventory import build_inventory
from sbmig.remediations.models import Finding, ModuleResolution, ResolvedDep, ResolvedModel

from .fakes import FakeVersions

SF = "org.springframework"
CORE, JCL = f"{SF}:spring-core", f"{SF}:spring-jcl"
LISTING = {CORE: ["6.2.10", "6.2.11", "6.2.19", "7.0.0", "7.0.3"], JCL: ["6.2.10", "6.2.11", "6.2.19"]}
SHARED = (f"version property ${{spring.version}} (pom.xml) also sets the version of {JCL}; 7.0.3 is not in the "
          f"repository for {JCL}: the property is not changed automatically")


def dep(a, version=None):
    v = f"      <version>{version}</version>\n" if version else ""
    return f"    <dependency>\n      <groupId>{SF}</groupId>\n      <artifactId>{a}</artifactId>\n{v}    </dependency>\n"


def pom(deps, props="", artifact="app"):
    p = f"  <properties>\n{props}  </properties>\n" if props else ""
    return (f"<project>\n  <modelVersion>4.0.0</modelVersion>\n  <groupId>com.example</groupId>\n"
            f"  <artifactId>{artifact}</artifactId>\n  <version>1.0.0</version>\n{p}  <dependencies>\n{deps}"
            "  </dependencies>\n</project>\n")


PROP = "    <spring.version>6.2.10</spring.version>\n"


def cfg():
    return types.SimpleNamespace(remediation=RemediationConfig(policy=RemediationPolicyConfig()))


def finding(a, hint="7.0.3"):
    return Finding(id="CVE-A", kind="library", identifier=f"{SF}:{a}", version="6.2.10", patched_version=hint)


def resolved(deps, module=".", roots=()):
    return ResolvedModel(roots=list(roots), modules=[ModuleResolution(
        dir=module, group_id="com.example", artifact_id="app", version="1.0.0",
        dependencies=[ResolvedDep(group_id=SF, artifact_id=a, version=v, direct=direct, path=list(path))
                      for a, v, direct, path in deps])])


BOTH_DIRECT = [("spring-core", "6.2.10", True, []), ("spring-jcl", "6.2.10", True, [])]


def plan(tmp_path, files, deps, findings, module=".", roots=(), listing=LISTING):
    for name, text in files.items():
        f = tmp_path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    inv = build_inventory(tmp_path, findings, resolved(deps, module, roots))
    assert inv.complete, inv.notes
    return P.plan_round(tmp_path, inv, cfg(), FakeVersions(listing), round=1, source_tree_hash="t" * 64)


# ------------------------------------------------------------------------------------------- rule 3a
def test_a_property_chain_gives_todays_shared_property_residual(tmp_path):
    """s1c of the second diagnosis: spring-jcl through a second property defined as ${spring.version}."""
    files = {"pom.xml": pom(dep("spring-core", "${spring.version}") + dep("spring-jcl", "${spring-jcl.version}"),
                            PROP + "    <spring-jcl.version>${spring.version}</spring-jcl.version>\n")}
    pl = plan(tmp_path, files, BOTH_DIRECT, [finding("spring-core")])
    assert pl.proposals == []
    (r,) = pl.residuals
    assert (r.ga, r.reason, r.detail) == (CORE, "manual_review", SHARED)


def test_a_chain_of_two_steps_and_a_cycle(tmp_path):
    props = (PROP + "    <mid.version>${spring.version}</mid.version>\n    <jcl.version>${mid.version}</jcl.version>\n"
             "    <loop.a>${loop.b}</loop.a>\n    <loop.b>${loop.a}-${spring.version}</loop.b>\n")
    files = {"pom.xml": pom(dep("spring-core", "${spring.version}") + dep("spring-jcl", "${jcl.version}"), props)}
    pl = plan(tmp_path, files, BOTH_DIRECT, [finding("spring-core")])
    assert pl.proposals == [] and [r.detail for r in pl.residuals] == [SHARED]


def test_a_chain_whose_other_user_has_the_target_is_raised(tmp_path):
    files = {"pom.xml": pom(dep("spring-core", "${spring.version}") + dep("spring-jcl", "${spring-jcl.version}"),
                            PROP + "    <spring-jcl.version>${spring.version}</spring-jcl.version>\n")}
    listing = dict(LISTING, **{JCL: LISTING[JCL] + ["7.0.3"]})
    pl = plan(tmp_path, files, BOTH_DIRECT, [finding("spring-core")], listing=listing)
    assert pl.residuals == []
    (p,) = pl.proposals
    assert (p.kind, p.to_version, p.edits[0].old) == ("property_version", "7.0.3", "6.2.10")


def test_a_derived_property_with_its_own_literal_is_not_a_user(tmp_path):
    files = {"pom.xml": pom(dep("spring-core", "${spring.version}") + dep("spring-jcl", "${jcl.version}"),
                            PROP + "    <jcl.version>6.2.10</jcl.version>\n")}
    (p,) = plan(tmp_path, files, BOTH_DIRECT, [finding("spring-core")]).proposals
    assert p.to_version == "7.0.3"


def test_the_shared_property_on_a_tree_without_a_top_pom(tmp_path):
    files = {"DEV/pom.xml": pom(dep("spring-core", "${spring.version}") + dep("spring-jcl", "${spring.version}"), PROP),
             "APP/BATCH/pom.xml": pom("", artifact="batch")}
    pl = plan(tmp_path, files, BOTH_DIRECT, [finding("spring-core")], module="DEV", roots=["DEV"])
    assert pl.proposals == []
    (r,) = pl.residuals
    assert r.detail == SHARED.replace("(pom.xml)", "(DEV/pom.xml)")
    assert i18n.ko_text(r.detail).startswith("DEV/pom.xml의 버전 property ${spring.version}에서")


def test_an_artifact_that_is_only_transitive_never_blocks_a_raise(tmp_path):
    """s4: spring-jcl arrives only through spring-core 6.2.10; spring-core 7 stops bringing it."""
    files = {"pom.xml": pom(dep("spring-core", "${spring.version}"), PROP)}
    deps = [("spring-core", "6.2.10", True, []), ("spring-jcl", "6.2.10", False, [f"{CORE}:6.2.10"])]
    pl = plan(tmp_path, files, deps, [finding("spring-core")])
    (p,) = pl.proposals
    assert (p.ga, p.kind, p.to_version) == (CORE, "property_version", "7.0.3") and pl.residuals == []


# ------------------------------------------------------------------------------------------- rule 3c
def test_a_hinted_version_not_in_the_repository_names_the_newest_release(tmp_path):
    files = {"pom.xml": pom(dep("spring-jcl", "6.2.10"))}
    pl = plan(tmp_path, files, [("spring-jcl", "6.2.10", True, [])], [finding("spring-jcl")],
              listing={JCL: ["6.2.10", "6.2.11", "6.2.19", "6.3.0-RC1"]})
    (r,) = pl.residuals
    assert r.reason == "no_candidate_version"
    assert r.detail.endswith("; the hinted 7.0.3 is not in the repository (the newest release there is 6.2.19)")
    assert r.facts["newest"] == "6.2.19" and r.facts["repo_max"] == "6.3.0-RC1" and r.facts["why"] == "repo_short"
    assert i18n.ko_text(r.detail).endswith(
        "IVAS가 알려 준 버전 중 7.0.3 버전은 저장소에 없습니다(저장소에 있는 가장 새 버전: 6.2.19).")


def test_no_listing_no_newest_words(tmp_path):
    files = {"pom.xml": pom(dep("spring-jcl", "6.2.10"))}
    pl = plan(tmp_path, files, [("spring-jcl", "6.2.10", True, [])], [finding("spring-jcl")], listing={})
    (r,) = pl.residuals
    assert r.detail.endswith("; the hinted 7.0.3 is not in the repository") and "newest" not in r.facts


def test_an_unreadable_host_never_names_a_newest(tmp_path):
    class Unread(FakeVersions):
        def unreadable(self, g, a):
            return ["https://nexus.invalid/second/"]
    for name, text in {"pom.xml": pom(dep("spring-jcl", "6.2.10"))}.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    inv = build_inventory(tmp_path, [finding("spring-jcl")], resolved([("spring-jcl", "6.2.10", True, [])]))
    pl = P.plan_round(tmp_path, inv, cfg(), Unread(LISTING), round=1, source_tree_hash="t" * 64)
    (r,) = pl.residuals
    assert "could not be confirmed" in r.detail and "newest" not in r.detail and "newest" not in r.facts
