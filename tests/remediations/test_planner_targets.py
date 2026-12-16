"""planner.py: the target of a library with several findings, and the target when the scanner names no version.

Several findings of one library: the target is the lowest repository version that meets every finding (per-line
alternatives inside ONE finding's hint stay); when no version meets them all, the newest one that meets some is
proposed and the findings it leaves are recorded. No usable hint: the newest release of the current major line
(`remediation.policy.no_hint_target`), never a pre-release, a date-stamped or a denied version, and never again
without a newer one.
"""
from __future__ import annotations

from sbmig.remediations import planner as P
from sbmig.remediations.models import RISK_MAJOR, RISK_NO_HINT, RISK_PARTIAL, InventoryItem

from .test_planner import POM as POM_TEXT
from .test_planner import FakeSource, _cfg, _direct, _plan, project  # noqa: F401 - fixture


def _several(hints: dict[str, str], version="1.2.3"):
    item = _direct(version=version)
    item.finding_ids = sorted(hints)
    item.patched_versions = sorted({h for h in hints.values() if h})
    item.finding_hints = dict(hints)
    return item


def _only(plan):
    assert len(plan.proposals) + len(plan.residuals) == 1, (plan.proposals, plan.residuals)
    return plan.proposals[0] if plan.proposals else plan.residuals[0]


# ------------------------------------------------------------------------------------------------- several findings
def test_three_findings_on_three_lines_get_the_lowest_version_meeting_the_highest(project):
    item = _several({"CVE-1": "1.2.5", "CVE-2": "1.3.1", "CVE-3": "1.4.0"})
    src = FakeSource({"example:lib": ["1.2.3", "1.2.5", "1.3.1", "1.3.9", "1.4.0", "1.4.2", "1.5.0"]})
    p = _only(_plan(project, [item], source=src))
    assert (p.to_version, p.risks, p.uncovered) == ("1.4.0", [], [])
    assert p.finding_ids == ["CVE-1", "CVE-2", "CVE-3"]


def test_findings_naming_another_major_take_that_major_when_allowed(project):
    item = _several({"CVE-1": "1.2.5", "CVE-2": "2.0.4"})
    src = FakeSource({"example:lib": ["1.2.5", "1.9.0", "2.0.4", "2.1.0"]})
    p = _only(_plan(project, [item], source=src))
    assert (p.to_version, p.risks) == ("2.0.4", [RISK_MAJOR])


def test_per_line_alternatives_of_one_finding_stay_alternatives(project):
    # one finding: 1.2.9 on the 1.2 line or 1.3.2; another: anything from 1.2.7 up
    item = _several({"CVE-1": "1.2.9, 1.3.2", "CVE-2": "1.2.7"})
    src = FakeSource({"example:lib": ["1.2.8", "1.2.9", "1.3.0", "1.3.2"]})
    assert _only(_plan(project, [item], source=src)).to_version == "1.2.9"


def test_no_version_meets_every_finding_the_lowest_of_those_meeting_the_most_is_proposed(project):
    # the major the second finding needs is not allowed: of the 1.x versions meeting one finding the lowest
    item = _several({"CVE-1": "1.2.5", "CVE-2": "2.0.4"})
    src = FakeSource({"example:lib": ["1.2.5", "1.2.8", "1.9.0", "2.0.4"]})
    p = _only(_plan(project, [item], cfg=_cfg(policy={"allow_major": False}), source=src))
    assert (p.to_version, p.risks, p.uncovered) == ("1.2.5", [RISK_PARTIAL], ["CVE-2"])
    assert "1.2.5 meets the most: not met 2.0.4 (CVE-2); the rescan decides what is left" in p.note
    assert " and " not in p.note


def test_a_version_on_a_named_major_meeting_more_findings_wins(project):
    item = _several({"A": "1.2.5", "B": "1.4.0", "C": "2.0.1"})
    src = FakeSource({"example:lib": ["1.2.5", "1.3.0", "2.0.0"]})
    p = _only(_plan(project, [item], source=src))
    assert (p.to_version, p.uncovered) == ("2.0.0", ["C"])


def test_a_higher_finding_the_repository_lacks_leaves_a_partial_proposal(project):
    item = _several({"CVE-1": "1.2.5", "CVE-2": "1.4.0"})
    src = FakeSource({"example:lib": ["1.2.3", "1.2.5", "1.3.0"]})
    p = _only(_plan(project, [item], source=src))
    assert (p.to_version, p.uncovered) == ("1.2.5", ["CVE-2"])


def test_a_finding_without_a_readable_hint_beside_plain_ones_is_listed_as_not_covered(project):
    for hints in ({"A": "1.2.5", "B": "[1.3,)"}, {"A": "1.2.5", "B": ""}):
        item = _several(hints)
        p = _only(_plan(project, [item], source=FakeSource({"example:lib": ["1.2.5", "1.3.0", "1.9.9"]})))
        assert (p.to_version, p.risks, p.uncovered) == ("1.2.5", [RISK_PARTIAL], ["B"]), hints
        assert "finding(s) B name no plain patched version" in p.note


def test_nothing_meeting_any_finding_is_still_a_residual(project):
    item = _several({"CVE-1": "1.2.5", "CVE-2": "1.4.0"})
    r = _only(_plan(project, [item], source=FakeSource({"example:lib": ["1.2.3", "1.2.4"]})))
    assert r.reason == "no_candidate_version"
    assert r.facts == {"why": "repo_short", "need": "1.4.0", "repo_max": "1.2.4", "newest": "1.2.4"}


def test_partial_proposal_hash_and_saved_shape():
    plain = P.Proposal(id="p-1-1", round=1, ga="g:a", from_version="1", to_version="2", kind="direct_version")
    assert "uncovered" not in plain.to_dict()
    part = P.Proposal(id="p-1-1", round=1, ga="g:a", from_version="1", to_version="2", kind="direct_version",
                      uncovered=["CVE-2"])
    assert part.to_dict()["uncovered"] == ["CVE-2"] and part.compute_hash() == plain.compute_hash()


# ------------------------------------------------------------------------------------------------- no hint
NO_HINT_LIST = ["1.2.3", "1.2.4", "1.3.0", "1.4.0-RC1", "2.0.0", "20030203.000550"]


def test_no_hint_takes_the_newest_release_of_the_current_major(project):
    p = _only(_plan(project, [_direct(hints=())], source=FakeSource({"example:lib": NO_HINT_LIST})))
    assert (p.to_version, p.risks, p.evidence) == ("1.3.0", [RISK_NO_HINT], "repository:nexus.invalid")
    assert p.note == ("no patched version known (IVAS gave none): the newest release 1.3.0 of the 1.x line is "
                      "proposed; the rescan shows whether it fixes the finding")


def test_no_hint_latest_takes_the_newest_overall_only_with_allow_major(project):
    src = FakeSource({"example:lib": NO_HINT_LIST})
    p = _only(_plan(project, [_direct(hints=())], cfg=_cfg(policy={"no_hint_target": "latest"}), source=src))
    assert (p.to_version, p.risks) == ("2.0.0", [RISK_MAJOR, RISK_NO_HINT])
    cfg = _cfg(policy={"no_hint_target": "latest", "allow_major": False})
    assert _only(_plan(project, [_direct(hints=())], cfg=cfg, source=src)).to_version == "1.3.0"


def test_no_hint_skips_prereleases_and_denied_versions(project):
    cfg = _cfg(policy={"deny_versions": {"example:lib": ["1.3.0"]}})
    p = _only(_plan(project, [_direct(hints=())], cfg=cfg, source=FakeSource({"example:lib": NO_HINT_LIST})))
    assert p.to_version == "1.2.4"
    cfg = _cfg(policy={"allow_prerelease": True})
    assert _only(_plan(project, [_direct(hints=())], cfg=cfg,
                       source=FakeSource({"example:lib": NO_HINT_LIST}))).to_version == "1.4.0-RC1"


def test_no_hint_keeps_the_flavour_of_the_version_in_use(project):
    cases = [("1.2.0", ["1.2.0", "1.3.0", "1.3.0-jakarta"], "1.3.0"),
             ("1.2.0", ["1.2.0", "1.3.0", "1.3.0-jdk8", "1.3.0-jakarta"], "1.3.0"),
             ("1.4.0", ["1.4.0", "1.4.1", "1.4.1.redhat-00001", "1.4.2.redhat-00003"], "1.4.1"),
             ("33.0.0-jre", ["33.0.0-jre", "33.4.8-android", "33.4.8-jre"], "33.4.8-jre"),
             ("1.2.0-jakarta", ["1.2.0-jakarta", "1.3.0", "1.3.0-jakarta"], "1.3.0-jakarta")]
    for cur, listed, want in cases:
        (project / "pom.xml").write_text(POM_TEXT.replace("1.2.3", cur))
        item = _direct(version=cur, hints=())
        assert _only(_plan(project, [item], source=FakeSource({"example:lib": listed}))).to_version == want, cur


def test_no_hint_with_nothing_newer_says_exactly_that(project):
    r = _only(_plan(project, [_direct(hints=())], source=FakeSource({"example:lib": ["1.2.0", "1.2.3"]})))
    assert r.reason == "no_candidate_version"
    assert r.detail == ("no patched version known (IVAS gave none) and the repository has nothing newer than 1.2.3 "
                        "on the 1.x line")
    assert r.facts == {"why": "no_hint_nothing_newer", "line": "1.x"}


def test_newer_releases_that_are_not_eligible_are_named(project):
    cases = [("1.2.3", ["1.2.3", "2.0.0"], "2.0.0", "on another major (2.x)"),
             ("42.2.5.jre7", ["42.2.5.jre7", "42.7.4"], "42.7.4", "of another flavour (none instead of jre7)"),
             ("1.0-groovy-2.4", ["1.0-groovy-2.4", "1.3-groovy-2.4"], "1.3-groovy-2.4", "a pre-release by its version text"),
             ("r09", ["r09", "r10"], "r10", "of another flavour (r10 instead of r09)")]
    for cur, listed, top, cause in cases:
        (project / "pom.xml").write_text(POM_TEXT.replace("1.2.3", cur))
        r = _only(_plan(project, [_direct(version=cur, hints=())], source=FakeSource({"example:lib": listed})))
        assert r.facts["why"] == "no_hint_not_eligible" and r.facts["newest"] == top, (cur, r.facts)
        assert r.detail.endswith(f"no newer release of the repository is eligible: the newest, {top}, is {cause}"), r.detail
        assert "None" not in r.detail


def test_a_range_hint_counts_as_no_hint(project):
    r = _only(_plan(project, [_direct(hints=("[1.2.5,2.0)",))], source=FakeSource({"example:lib": ["1.2.3", "1.2.6"]})))
    assert (r.to_version, r.risks) == ("1.2.6", [RISK_NO_HINT])
    assert r.note.startswith("the IVAS patched hint '[1.2.5,2.0)' is not a plain version: the newest release 1.2.6")


def test_the_next_round_does_not_raise_it_again_without_a_newer_version(project):
    src = FakeSource({"example:lib": NO_HINT_LIST})
    first = _only(_plan(project, [_direct(hints=())], source=src))
    (project / "pom.xml").write_text((project / "pom.xml").read_text().replace("1.2.3", first.to_version))
    again = _only(_plan(project, [_direct(version=first.to_version, hints=())], source=src, round=2))
    assert again.reason == "no_candidate_version" and again.facts["why"] == "no_hint_not_eligible"
    assert again.facts["newest"] == "2.0.0"                        # only another major (and a date build) is newer


def test_the_setting_is_part_of_the_policy_hash():
    hashes = {P.policy_hash(_cfg(policy={"no_hint_target": v})) for v in ("same_major", "latest", "off")}
    assert len(hashes) == 3


def test_the_inventory_keeps_each_findings_hint(tmp_path):
    from sbmig.remediations.inventory import build_inventory
    from sbmig.remediations.models import Finding, ModuleResolution, ResolvedDep, ResolvedModel
    (tmp_path / "pom.xml").write_text(
        "<project><modelVersion>4.0.0</modelVersion><groupId>g</groupId><artifactId>app</artifactId>"
        "<version>1</version><dependencies><dependency><groupId>example</groupId><artifactId>lib</artifactId>"
        "<version>1.2.3</version></dependency></dependencies></project>\n", encoding="utf-8")
    model = ResolvedModel(modules=[ModuleResolution(dir=".", group_id="g", artifact_id="app", version="1",
                                                    dependencies=[ResolvedDep("example", "lib", "1.2.3", direct=True)])])
    fs = [Finding(id="CVE-1", kind="library", identifier="example:lib", version="1.2.3", patched_version="1.2.5"),
          Finding(id="CVE-2", kind="library", identifier="example:lib", version="1.2.3", patched_version="")]
    item = build_inventory(tmp_path, fs, model).items[0]
    assert isinstance(item, InventoryItem)
    assert item.finding_hints == {"CVE-1": "1.2.5", "CVE-2": ""}


# ------------------------------------------------------------------------------------------------- shared properties
SHARED = """<project>
  <modelVersion>4.0.0</modelVersion>
  <groupId>example</groupId>
  <artifactId>app</artifactId>
  <version>1</version>
  <properties>
    <kit.version>2.12.3</kit.version>
  </properties>
  <dependencies>
    <dependency>
      <groupId>example</groupId>
      <artifactId>core</artifactId>
      <version>${kit.version}</version>
    </dependency>
    <dependency>
      <groupId>example</groupId>
      <artifactId>databind</artifactId>
      <version>${kit.version}</version>
    </dependency>
  </dependencies>
</project>
"""


def _prop(ga, hints):
    from sbmig.remediations.models import O_DIRECT_PROPERTY, PomLocation
    fid = f"CVE-{ga.split(':')[1]}"
    return InventoryItem(ga=ga, version="2.12.3", origin=O_DIRECT_PROPERTY, finding_ids=[fid],
                         patched_versions=list(hints), finding_hints={fid: ", ".join(hints)},
                         location=PomLocation("pom.xml", 7, "2.12.3", property="kit.version", element="property"))


def test_no_hint_never_changes_a_property_another_artifact_uses(tmp_path):
    (tmp_path / "pom.xml").write_text(SHARED)
    src = FakeSource({"example:databind": ["2.12.3", "2.12.7", "2.18.1"], "example:core": ["2.12.3", "2.12.7", "2.18.1"]})
    r = _only(_plan(tmp_path, [_prop("example:databind", ())], source=src))
    assert r.reason == "manual_review" and r.facts["why"] == "no_hint_shared" and r.facts["others"] == "example:core"
    assert "does not change a shared property" in r.detail


def test_a_hinted_sibling_on_the_same_property_keeps_its_own_target(tmp_path):
    (tmp_path / "pom.xml").write_text(SHARED)
    src = FakeSource({"example:databind": ["2.12.3", "2.12.7", "2.18.1"], "example:core": ["2.12.3", "2.12.7", "2.18.1"]})
    plan = _plan(tmp_path, [_prop("example:core", ("2.12.7",)), _prop("example:databind", ())], source=src)
    assert [(p.ga, p.to_version, p.risks) for p in plan.proposals] == [("example:core", "2.12.7", [])]
    assert [(r.ga, r.facts.get("why")) for r in plan.residuals] == [("example:databind", "no_hint_shared")]


def test_a_no_hint_version_taken_back_earlier_is_not_proposed_again(project):
    src = FakeSource({"example:lib": NO_HINT_LIST})
    plan = _plan(project, [_direct(hints=())], source=src, rejected={(P.TAKEN_BACK, "example:lib", "1.3.0")})
    r = _only(plan)
    assert r.facts == {"why": "no_hint_broke_build", "target": "1.3.0"}
    assert r.detail.endswith("broke the candidate build and was put back; not proposed again in this run")
