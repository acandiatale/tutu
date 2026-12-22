"""A framework `<classifier>` listed in `upgrade.drop_classifiers` (docs/INTERFACES.md "v2.1z-eq"): rule P2c removes
it from a family subject without asking any repository. An unlisted classifier is decided as before; an empty
setting plans byte for byte as before.

The classifier is the made-up `legacy`; framework names are the stand-ins (`com.example.fw`, `example-fw-*`), the
team's own group id `com.example.sys`."""
from __future__ import annotations

import pytest

from sbmig.fwupgrade.model import PomFacts, UpgradeOptions
from sbmig.fwupgrade.pipeline import check_result, upgrade_project
from sbmig.fwupgrade.pomplan import CLASSIFIER_REMOVED_REASONS, MAX_CLASSIFIER_CHECKS
from sbmig.fwupgrade.rules import load_rules
from sbmig.loop import upgrade as up
from sbmig.report import guide_ko, markdown, render_markdown
from tests.fwupgrade.test_modules import CORE, PARENT, G, core_match, dep, pom, write
from tests.fwupgrade.test_pomplan_classifier import (BOOT, CLS, PLAIN_ONLY, SPACED, TARGET, Repo, _maven, _planned,
                                                     cdep, classifiers, items, plan)
from tests.report.test_report_i18n import _wording_problems

SYS = "com.example.sys"
REMOVED_WHAT = f"configured: {G}:{CORE}:{CLS}"


def drop_rules(*values: str, **upgrade):
    return load_rules("Example", {"upgrade": {"drop_classifiers": list(values), **upgrade}})


@pytest.fixture
def rules():
    return drop_rules(CLS)


@pytest.fixture
def plain():
    return load_rules("Example")


def facts(repo=None, **kw) -> PomFacts:
    base = {"target_version": TARGET, "boot_version": BOOT, "java_version": "21", "jar_state": repo}
    base.update(kw)
    return PomFacts(**base)


class Raising:
    def __init__(self):
        self.asked: list = []

    def __call__(self, g, a, v, c):
        self.asked.append((g, a, v, c))
        raise RuntimeError("the lookup must not be called for a listed classifier")


# ------------------------------------------------------------------------------------------- the rule
@pytest.mark.parametrize("repo", [
    Repo({(CORE, CLS): "found", (CORE, None): "found"}),       # the repository has the classifier jar
    Repo(default="unreadable"),                                 # no repository answers
    Raising(),                                                  # the lookup fails
    None,                                                       # no lookup at all
])
def test_a_listed_classifier_goes_without_any_lookup(tmp_path, rules, plain, repo):
    write(tmp_path, "pom.xml", SPACED)
    p = plan(tmp_path, rules, facts(repo))
    # exactly the bytes of today's "absent + plain found" removal
    today = plan(tmp_path, plain, facts(Repo(PLAIN_ONLY)))
    assert p.files == today.files and classifiers(p.files["pom.xml"]) == []
    assert items(p, "CLASSIFIER_REMOVED") == [("CLASSIFIER_REMOVED", "pom.xml", REMOVED_WHAT)]
    assert items(p, "CLASSIFIER_KEPT") == []
    assert p.counts["classifiers_removed"] == 1 and p.counts["classifiers_kept"] == 0
    if repo is not None:
        assert repo.asked == []


@pytest.mark.parametrize("written, listed", [("LEGACY", "legacy"), ("legacy", "Legacy"), (" Legacy ", "legacy ")])
def test_the_match_ignores_case_and_white_space(tmp_path, written, listed):
    write(tmp_path, "pom.xml", pom("app", deps=cdep(cls=written)))
    repo = Repo({(CORE, written.strip()): "found"})
    p = plan(tmp_path, drop_rules(listed), facts(repo))
    assert classifiers(p.files["pom.xml"]) == [] and repo.asked == []
    assert items(p, "CLASSIFIER_REMOVED") == [("CLASSIFIER_REMOVED", "pom.xml",
                                               f"configured: {G}:{CORE}:{written.strip()}")]


@pytest.mark.parametrize("answers, kept", [
    ({("example-fw-web", "other"): "found"}, None),                                         # kept, no item
    ({("example-fw-web", None): "found"}, "removed"),                                       # absent + plain found
    ({}, f"no-plain-jar: example-fw-web-{TARGET}-other.jar"),                               # neither jar
    ({("example-fw-web", "other"): "unreadable"}, f"not-checked: example-fw-web-{TARGET}-other.jar"),
])
def test_an_unlisted_classifier_is_decided_as_today(tmp_path, rules, plain, answers, kept):
    write(tmp_path, "pom.xml", pom("app", deps=cdep() + cdep(a="example-fw-web", cls="other")))
    repo = Repo({**answers, (CORE, None): "found"})
    p = plan(tmp_path, rules, facts(repo))
    assert classifiers(p.files["pom.xml"]) == []                       # the listed one
    assert {(a, c) for _g, a, _v, c in repo.asked} <= {("example-fw-web", "other"), ("example-fw-web", None)}
    web = classifiers(p.files["pom.xml"], "example-fw-web")
    removed = [w for _c, _f, w in items(p, "CLASSIFIER_REMOVED")]
    assert REMOVED_WHAT in removed
    if kept == "removed":
        assert web == [] and f"{G}:example-fw-web:other" in removed
    else:
        assert web == ["other"]
        assert [w for _c, _f, w in items(p, "CLASSIFIER_KEPT")] == ([kept] if kept else [])


def test_listed_keys_do_not_count_against_the_limit(tmp_path):
    arts = [f"example-fw-m{i:02d}" for i in range(MAX_CLASSIFIER_CHECKS + 5)]
    deps = cdep() + "".join(cdep(a=a, cls="other") for a in arts)
    write(tmp_path, "pom.xml", pom("app", deps=deps))
    repo = Repo({(a, None): "found" for a in arts})
    p = plan(tmp_path, drop_rules(CLS, *(f"x{i}" for i in range(3))), facts(repo))
    asked_keys = {(a, c) for _g, a, _v, c in repo.asked if c}
    assert len(asked_keys) == MAX_CLASSIFIER_CHECKS and all(c == "other" for _a, c in asked_keys)
    assert classifiers(p.files["pom.xml"]) == []


def test_a_versionless_dependency_under_an_in_tree_management_entry(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("shop", packaging="pom", modules=["a"],
                                   props="<example-fw.version>1.0.0</example-fw.version>",
                                   managed=cdep(v="${example-fw.version}")))
    write(tmp_path, "a/pom.xml", pom("a", parent=PARENT, deps=cdep(v="")))
    repo = Raising()
    p = plan(tmp_path, rules, facts(repo))
    assert classifiers(p.files["pom.xml"]) == [] and classifiers(p.files["a/pom.xml"]) == []
    assert sorted(items(p, "CLASSIFIER_REMOVED")) == [("CLASSIFIER_REMOVED", "a/pom.xml", REMOVED_WHAT),
                                                      ("CLASSIFIER_REMOVED", "pom.xml", REMOVED_WHAT)]
    assert p.counts["classifiers_removed"] == 2 and repo.asked == []


def test_a_classifier_written_as_a_property(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", props="<fw.classifier>LEGACY</fw.classifier>",
                                   deps=cdep(cls="${fw.classifier}")))
    repo = Raising()
    p = plan(tmp_path, rules, facts(repo))
    assert classifiers(p.files["pom.xml"]) == [] and repo.asked == []
    assert items(p, "CLASSIFIER_REMOVED") == [("CLASSIFIER_REMOVED", "pom.xml", f"configured: {G}:{CORE}:LEGACY")]
    assert b"<fw.classifier>LEGACY</fw.classifier>" in p.files["pom.xml"]       # the property stays


def test_an_undefined_classifier_property_stays_unresolved(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=cdep(cls="${fw.classifier}")))
    p = plan(tmp_path, rules, facts(Raising()))
    assert items(p, "CLASSIFIER_KEPT") == [("CLASSIFIER_KEPT", "pom.xml", f"unresolved: {G}:{CORE}")]


def test_an_equal_plain_twin_makes_the_element_go_whole(tmp_path, rules, plain):
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, CORE, "1.0.0") + cdep()))
    p = plan(tmp_path, rules, facts(Raising()))
    today = plan(tmp_path, plain, facts(Repo(PLAIN_ONLY)))
    assert p.files == today.files and p.files["pom.xml"].count(f"<artifactId>{CORE}</artifactId>".encode()) == 1


def test_together_with_the_framework_group_id(tmp_path):
    write(tmp_path, "pom.xml", pom("shop", deps=dep(SYS, CORE, "1.0.0", f"<classifier>{CLS}</classifier>")))
    repo = Raising()
    p = plan(tmp_path, drop_rules(CLS, group_id=G), facts(repo, published=lambda g, a: g == G))
    data = p.files["pom.xml"]
    assert b"<classifier>" not in data and f"<groupId>{SYS}</groupId>".encode() not in data
    assert repo.asked == []
    assert items(p, "CLASSIFIER_REMOVED") == [("CLASSIFIER_REMOVED", "pom.xml", REMOVED_WHAT)]
    assert items(p, "GROUP_CHANGED") == [("GROUP_CHANGED", "pom.xml", f"{SYS}:{CORE}")]


def test_a_non_family_dependency_is_untouched(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, CORE, "1.0.0") +
                                   dep("org.other", "lib", "1.0", f"<classifier>{CLS}</classifier>")))
    p = plan(tmp_path, rules, facts(Raising()))
    assert classifiers(p.files["pom.xml"], "lib") == [CLS]
    assert not [i for i in p.items if i.code.startswith("CLASSIFIER_")]


def test_a_newer_pin_is_not_a_subject(tmp_path, rules):
    write(tmp_path, "pom.xml", pom("app", deps=dep(G, "example-fw-web", "1.0.0") + cdep(v="3.1.0")))
    p = plan(tmp_path, rules, facts(Raising()))
    assert classifiers(p.files["pom.xml"]) == [CLS]


@pytest.mark.parametrize("answers", [PLAIN_ONLY, {(CORE, CLS): "found"}, {}])
def test_an_empty_setting_plans_byte_for_byte_as_before(tmp_path, plain, answers):
    write(tmp_path, "pom.xml", SPACED)
    for empty in (drop_rules(), load_rules("Example", {"upgrade": {"drop_classifiers": None}})):
        a, b = Repo(answers), Repo(answers)
        today, now = plan(tmp_path, plain, facts(a)), plan(tmp_path, empty, facts(b))
        assert now.files == today.files and items(now) == items(today) and now.counts == today.counts
        assert a.asked == b.asked


def test_the_pipeline_items_pass_the_wall_and_reach_the_journal(tmp_path, rules):
    write(tmp_path, "pom.xml", SPACED)
    res = upgrade_project(tmp_path, rules, UpgradeOptions(framework="Example", core_match=core_match,
                                                          facts=facts(Raising())))
    assert res.upgraded and not res.errors, (res.reason, res.errors)
    before = [(i.code, i.file, i.what) for i in res.items]
    assert check_result(tmp_path, res, rules) == []
    assert [(i.code, i.file, i.what) for i in res.items] == before
    info = up.upgrade_info(res)
    assert {"code": "CLASSIFIER_REMOVED", "file": "pom.xml", "what": REMOVED_WHAT} in info.items
    assert info.counts["classifiers_removed"] == 1


# ------------------------------------------------------------------------------------------- config
def test_the_setting_is_validated_and_reaches_the_rules():
    from pydantic import ValidationError

    from sbmig.core.config import UpgradeConfig, load_config
    assert UpgradeConfig().drop_classifiers == [] and "upgrade" not in UpgradeConfig().overlay()
    assert UpgradeConfig(drop_classifiers=None).drop_classifiers == []
    assert UpgradeConfig(drop_classifiers=[" legacy ", "Old.v1_x-2"]).drop_classifiers == ["legacy", "Old.v1_x-2"]
    assert UpgradeConfig(drop_classifiers=[CLS]).overlay()["upgrade"] == {"drop_classifiers": [CLS]}
    for bad in (["a b"], [".legacy"], ["le..gacy"], ["le/gacy"], ["${x}"], [""], ["  "], [3], [None], "legacy", 3):
        with pytest.raises(ValidationError):
            UpgradeConfig(drop_classifiers=bad)
    cfg = load_config(overrides={"artifacts": {"parent": {"group_id": "g", "artifact_id": "a"}},
                                 "upgrade": {"drop_classifiers": [CLS]}})
    assert cfg.upgrade.drop_classifiers == [CLS]
    assert up.rules_overlay(cfg)["upgrade"]["drop_classifiers"] == [CLS]
    assert load_rules("Example", up.rules_overlay(cfg)).strs("upgrade.drop_classifiers") == [CLS]
    assert load_config(overrides={"artifacts": {"parent": {"group_id": "g", "artifact_id": "a"}}}
                       ).upgrade.drop_classifiers == []


# ------------------------------------------------------------------------------------------- reports
CONFIGURED = {"code": "CLASSIFIER_REMOVED", "file": "pom.xml", "what": REMOVED_WHAT}
ASKED = {"code": "CLASSIFIER_REMOVED", "file": "a/pom.xml", "what": f"{G}:example-fw-web:{CLS}"}
EN_LINE = (f"`pom.xml`: removed by the server's setting upgrade.drop_classifiers, the repository was not asked — "
           f"`{G}:{CORE}:{CLS}`")
KO_LINE = f"- `pom.xml`: 운영 설정에 따라 저장소에 확인하지 않고 지웠습니다(`{G}:{CORE}:{CLS}`)."


def test_the_reason_has_words_in_both_languages():
    assert CLASSIFIER_REMOVED_REASONS == ("configured",)
    for code in CLASSIFIER_REMOVED_REASONS:
        assert code in markdown.UPGRADE_REASONS_EN and code in guide_ko.UPGRADE_REASONS_KO
        ko = guide_ko.UPGRADE_REASONS_KO[code]
        assert not _wording_problems(ko) and "upgrade." not in ko and "drop_classifiers" not in ko


def test_item_lines_in_both_languages():
    assert markdown.upgrade_item(CONFIGURED) == EN_LINE
    assert guide_ko._upgrade_item_ko(CONFIGURED, "CLASSIFIER_REMOVED") == KO_LINE
    bare = {**CONFIGURED, "what": "configured"}                   # a name that could not be written safely
    assert markdown.upgrade_item(bare) == ("`pom.xml`: removed by the server's setting upgrade.drop_classifiers, "
                                           "the repository was not asked")
    assert guide_ko._upgrade_item_ko(bare, "CLASSIFIER_REMOVED") == "- `pom.xml`: 운영 설정에 따라 저장소에 확인하지 않고 지웠습니다."
    # an item removed after asking reads as before
    assert markdown.upgrade_item(ASKED) == f"`a/pom.xml`: artifact and classifier `{G}:example-fw-web:{CLS}`"


def test_both_reports_tell_the_two_kinds_apart():
    from tests.fwupgrade.test_pomplan_classifier import _report
    r = _report([CONFIGURED, ASKED], {"poms": 2, "family_versions": 2, "classifiers_removed": 2})
    en, ko = render_markdown(r, "en"), render_markdown(r, "ko")
    assert EN_LINE in en and f"`a/pom.xml`: artifact and classifier `{G}:example-fw-web:{CLS}`" in en
    assert "framework classifiers removed 2" in en
    assert KO_LINE in ko and f"- `a/pom.xml`: 아티팩트와 구분자 `{G}:example-fw-web:{CLS}`" in ko
    assert "**지운 프레임워크 jar 구분자(classifier) (2건)**" in ko
    for word in ("configured", "drop_classifiers", "upgrade."):
        assert word not in ko.split("지운 프레임워크 jar 구분자(classifier) (2건)")[1].split("\n**")[0]


# ------------------------------------------------------------------------------------------- real Maven
@pytest.mark.integration
def test_after_the_plan_maven_resolves_the_plain_jar(tmp_path):
    """The stand-in core 2.0.0 is in the local repository as a plain jar only; the lookup would say the classifier
    jar is there (so today's rule keeps it). The listed classifier is removed and Maven resolves the tree."""
    resolve, _core_dir = _maven(tmp_path)
    repo = Repo({(CORE, CLS): "found", (CORE, None): "found"})
    _planned(tmp_path / "kept", load_rules("Example"), SPACED, facts(repo))
    _planned(tmp_path / "dropped", drop_rules(CLS), SPACED, facts(Raising()))
    code, text = resolve(tmp_path / "dropped")
    assert code == 0, text[-4000:]
    code, text = resolve(tmp_path / "kept")
    assert code != 0 and f"{G}:{CORE}:jar:{CLS}:{TARGET}" in text, text[-4000:]
