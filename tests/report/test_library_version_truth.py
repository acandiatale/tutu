"""What both reports say about an advisory library's version and about the build comes from the final tree and the
build's outcome (`sbmig.report.libversion`, `result_line.report_build_ok`).

A zero-LLM pre-try raised `struts2-core` 2.5.33 to 7.5.1: the item must not say the as-is version was kept, and in a
failed run neither the item, the major-upgrade pointer, the operator-check section nor a flag text may say the build
passed. The reports are the guide tests' full `RunReport` objects with the pre-try's records added the way a run
stores them (versions table row, error-list try, operator check)."""
from __future__ import annotations

from sbmig.core.models import AdvisoryFinding, DependencyChange, FixTry, OperatorCheck, VersionChange
from sbmig.report import render_markdown
from sbmig.report.libversion import library_version, replacement_with_run_version

from .test_guide_ko import entry, failed_report, guide_report, handover

STRUTS = "org.apache.struts:struts2-core"
POM = "app-back/pom.xml"


def struts2(**kw) -> AdvisoryFinding:
    base = dict(advisory_id="struts2", library="struts2", status="incompatible",
                title="Struts 2 needs 7.x for Jakarta; 7.x moves com.opensymphony.xwork2 to org.apache.struts2",
                summary="Struts 6.x and older are javax.servlet.", detected_version="2.5.33", artifacts=[STRUTS],
                outcome="still-present",
                replacement="org.apache.struts:struts2-core 7.x (+ same-version plugins); long term Spring MVC",
                replacement_version="7.x", followup="Upgrade every struts2-* artifact to one 7.x version.",
                title_ko="Struts 2를 Jakarta로 옮기려면 7.x가 필요합니다",
                summary_ko="Struts 6.x 이하는 javax.servlet 기반입니다.",
                followup_ko="모든 struts2-* 아티팩트를 같은 7.x 버전으로 올려 주세요.",
                replacement_ko="`org.apache.struts:struts2-core` 7.x(플러그인도 같은 버전). 장기적으로는 Spring MVC")
    base.update(kw)
    return AdvisoryFinding(**base)


def _raised() -> dict:
    """The records a run keeps when the pre-try `sbmig-jakarta` raised struts2-core and the try was kept."""
    change = DependencyChange(path=POM, key=STRUTS, before="2.5.33", after="7.5.1", kind="major")
    t = FixTry(n=1, round=1, source="sbmig-jakarta", applied="edits", files=[POM], major_upgrades=[change],
               analysis=f"a dependency still compiled against javax.* is called with jakarta types: {STRUTS}",
               result="improved")
    row = VersionChange(key=STRUTS, before="2.5.33", after="7.5.1", before_source="declared",
                        after_source="declared", reason="advisory:struts2", pom=POM)
    h = handover()
    h.changes = [*h.changes, row]
    h.from_here = ['operator checks: 1 major upgrade(s) — see "Operator checks" above', *h.from_here]
    check = OperatorCheck(change=change, case_id="f2b133edd9", source="fix r1 try 1", guide_source="sbmig",
                          guide=f"{STRUTS} 2.5.33 → 7.5.1 ({POM})")
    return dict(advisories=[struts2()], handover=h, operator_checks=[check],
                error_entries=[entry(1, tries=[t])], flags=["tests-not-compiled", "major-upgrade"])


def _failed():
    return failed_report(build_passed=False, **_raised())


def _passed():
    return guide_report(build_passed=True, **_raised())


# ---------------------------------------------------------------------------------------------------------------------
# the version sentence reads the final tree
# ---------------------------------------------------------------------------------------------------------------------
def test_the_fact_names_both_versions_and_the_pre_try():
    fact = library_version(_failed(), struts2())
    assert (fact.state, fact.before, fact.after, fact.key, fact.by) == ("changed", "2.5.33", "7.5.1", STRUTS,
                                                                        "sbmig-jakarta")


def test_kept_only_when_the_final_poms_still_hold_the_version():
    r = failed_report(advisories=[struts2()])
    assert library_version(r, struts2()).state == "kept"
    ko = render_markdown(r, "ko")
    assert "기존 버전(2.5.33)을 그대로 두었습니다" in ko


def test_gone_when_the_final_poms_no_longer_declare_it():
    h = handover()
    h.removed = [*h.removed, f"{STRUTS}:2.5.33"]
    r = failed_report(advisories=[struts2(outcome="unknown")], handover=h)
    assert library_version(r, struts2()).state == "gone"
    assert "결과물의 pom에서 이 라이브러리 선언이 빠졌습니다" in render_markdown(r, "ko")
    assert "removed from the final poms" in render_markdown(r, "en")


def test_korean_item_of_a_failed_run_says_what_changed_and_that_it_is_not_confirmed():
    ko = render_markdown(_failed(), "ko")
    assert "기존 버전(2.5.33)을 그대로 두었습니다" not in ko
    assert ("이번 전환에서 LLM을 쓰지 않는 자동 수정(sbmig-jakarta) 단계에서 버전을 바꿨습니다(기존 `2.5.33`, "
            "결과물 `7.5.1`). 최종 빌드는 통과하지 않았으므로, 이 버전으로 동작하는지는 아직 확인되지 않았습니다.") in ko
    # the replacement line shows the version this run applied, not the advisory's line, and is not asked again
    assert "   - 이번 전환에서 적용한 버전: `org.apache.struts:struts2-core` 7.5.1(플러그인도 같은 버전)" in ko
    assert "아래 「대체할 라이브러리」로 바꾸고" not in ko.split("**Struts 2")[1].split("\n2. ")[0]


def test_korean_item_of_a_passed_run_has_no_failed_build_sentence():
    ko = render_markdown(_passed(), "ko")
    assert "단계에서 버전을 바꿨습니다(기존 `2.5.33`, 결과물 `7.5.1`)." in ko
    assert "아직 확인되지 않았습니다" not in ko


def test_english_cell_names_the_versions_and_the_outcome():
    en = render_markdown(_failed(), "en")
    assert ("| **struts2** | 2.5.33 | incompatible | version changed from 2.5.33 to 7.5.1 by the zero-LLM pre-try "
            "`sbmig-jakarta`; the final build did not pass |") in en
    assert "built with the as-is version pinned" not in en
    assert "→ `org.apache.struts:struts2-core 7.5.1 (+ same-version plugins); long term Spring MVC` 7.5.1" in en
    passed = render_markdown(_passed(), "en")
    assert "version changed from 2.5.33 to 7.5.1 by the zero-LLM pre-try `sbmig-jakarta` |" in passed


def test_replacement_keeps_its_text_when_the_run_changed_another_library():
    f = struts2(replacement="Spring MVC", replacement_version="n/a", replacement_ko="Spring MVC")
    assert replacement_with_run_version("Spring MVC", f, "7.5.1") == "Spring MVC"


# ---------------------------------------------------------------------------------------------------------------------
# "the build passed" only when it did
# ---------------------------------------------------------------------------------------------------------------------
def test_failed_run_never_says_the_build_passed():
    ko = render_markdown(_failed(), "ko")
    en = render_markdown(_failed(), "en")
    for text in ("빌드는 되지만", "빌드는 통과했지만", "(빌드는 통과)"):
        assert text not in ko, text
    assert "**메이저 버전을 올린 변경 1건** — 버전은 바꿨지만 최종 빌드는 통과하지 않았습니다." in ko
    assert "아래 변경은 메이저 버전을 올렸거나 라이브러리를 바꾼 것이고, 최종 빌드는 통과하지 않았습니다." in ko
    assert "The build passes, but" not in en and "(the build passes)" not in en
    assert "These changes cross a major version line or replace a library, and the final build did not pass" in en
    assert "and the final build did not pass: check it together with the remaining errors" in en


def test_passed_run_keeps_its_sentences():
    ko = render_markdown(_passed(), "ko")
    en = render_markdown(_passed(), "en")
    assert "**메이저 버전을 올린 변경 1건** — 빌드는 되지만 동작이 바뀔 수 있습니다." in ko
    assert "빌드는 통과했지만 아래 변경은 메이저 버전을 올렸거나" in ko
    assert "The build passes, but these changes cross a major version line" in en
    assert "(the build passes): the operator verifies the runtime behaviour" in en


# ---------------------------------------------------------------------------------------------------------------------
# a version the parent chain or a BOM decides now, several outcomes, a BOM the advisory itself names
# ---------------------------------------------------------------------------------------------------------------------
SLF = "org.slf4j:jcl-over-slf4j"


def slf4j(**kw) -> AdvisoryFinding:
    base = dict(advisory_id="slf4j-1-pin", library="slf4j-1-pin", status="incompatible",
                title="SLF4J 1.7 pins break logging on Boot 4", detected_version="1.7.36", artifacts=[SLF],
                outcome="still-present", replacement="org.slf4j:slf4j-api (Boot-managed)",
                followup="Drop explicit versions on org.slf4j:*.", title_ko="SLF4J 1.7 버전 지정이 남아 있습니다",
                followup_ko="org.slf4j:* 의존성의 버전 표기를 지워 주세요.")
    base.update(kw)
    return AdvisoryFinding(**base)


def _managed_handover(**row):
    h = handover()
    h.changes = [*h.changes, VersionChange(key=SLF, before="1.7.36", after=None, before_source="declared",
                                           after_source="managed", reason="advisory:slf4j-1-pin",
                                           pom="module/comp-jar/pom.xml", **row)]
    return h


def test_a_version_the_parent_now_decides_is_not_called_kept():
    r = guide_report(build_passed=True, advisories=[slf4j()], handover=_managed_handover())
    fact = library_version(r, slf4j())
    assert (fact.state, fact.before, fact.after) == ("managed", "1.7.36", "")
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    assert "기존 버전(1.7.36)을 그대로 두었습니다" not in ko
    assert ("이번 전환에서 pom에 적혀 있던 버전 표기(기존 `1.7.36`)를 지웠습니다. 이제 부모 pom이나 가져온 BOM이 "
            "버전을 정합니다.") in ko
    assert "explicit version 1.7.36 removed; the parent / imported BOM decides it now |" in en
    assert "built with the as-is version pinned" not in en


def test_a_managed_version_in_a_failed_run_only_says_the_build_did_not_pass():
    r = failed_report(build_passed=False, advisories=[slf4j()], handover=_managed_handover())
    ko = render_markdown(r, "ko")
    assert "이제 부모 pom이나 가져온 BOM이 버전을 정합니다. 최종 빌드는 통과하지 않았습니다." in ko
    assert "이 버전으로 동작하는지는" not in ko


def test_the_version_tidy_names_who_removed_it_and_the_version_the_build_used():
    from sbmig.core.models import TidiedVersion, VersionTidy
    tidy = VersionTidy(state="applied", measured="measured", removed=[TidiedVersion(
        pom="module/comp-jar/pom.xml", key=SLF, version="1.7.36", managed="2.0.17", relation="older")])
    r = guide_report(build_passed=True, advisories=[slf4j()], handover=_managed_handover(), version_tidy=tidy)
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    assert ("이번 전환에서 빌드 뒤 버전 정리 단계에서 pom에 적혀 있던 버전 표기(기존 `1.7.36`)를 지웠습니다. 이제 부모 "
            "pom이나 가져온 BOM이 버전을 정합니다(빌드에서 쓴 버전 `2.0.17`).") in ko
    assert ("explicit version 1.7.36 removed; the parent / imported BOM decides it now (the build used 2.0.17) — by "
            "the version tidy after the build |") in en


def test_several_outcomes_are_all_named():
    h = handover()
    h.changes = [*h.changes, VersionChange(key=STRUTS, before="2.5.33", after="7.5.1", pom=POM,
                                           elsewhere=["app-admin/pom.xml=2.5.33", "app-batch/pom.xml=managed"])]
    r = failed_report(build_passed=False, advisories=[struts2()], handover=h)
    fact = library_version(r, struts2())
    assert fact.state == "mixed" and [o.state for o in fact.outcomes] == ["changed", "kept", "managed"]
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    assert ("이번 전환의 결과는 모듈마다 다릅니다(기존 `2.5.33`). `app-back/pom.xml`: 결과물 버전 `7.5.1`; "
            "`app-admin/pom.xml`: 기존 버전 유지; `app-batch/pom.xml`: 버전 표기를 지우고 부모 pom이나 BOM이 정함. "
            "최종 빌드는 통과하지 않았으므로") in ko
    assert ("the outcome differs by module (as-is 2.5.33): app-back/pom.xml: 7.5.1; app-admin/pom.xml: as-is version "
            "kept; app-batch/pom.xml: managed by the parent / BOM; the final build did not pass |") in en


def test_more_than_three_outcomes_name_three_and_count_the_rest():
    h = handover()
    h.changes = [*h.changes, VersionChange(key=STRUTS, before="2.5.33", after="7.5.1", pom=POM,
                                           elsewhere=[f"m{i}/pom.xml=2.5.33" for i in range(4)])]
    ko = render_markdown(failed_report(build_passed=False, advisories=[struts2()], handover=h), "ko")
    assert "; 그 밖의 모듈 2개도 결과가 다릅니다." in ko


def test_a_bom_the_advisory_names_is_a_version_change_not_a_removal():
    cloud = "org.springframework.cloud:spring-cloud-dependencies"
    f = AdvisoryFinding(advisory_id="spring-cloud-bom", library="spring-cloud-bom", status="superseded",
                        title="Spring Cloud release train older than the Boot 4 train", detected_version="2021.0.9",
                        artifacts=[cloud], outcome="replaced", replacement=cloud, replacement_version="2025.1.x",
                        notes=["verify: still declared at 2025.1.5 (≥ 2025.1) → replaced"],
                        followup="Verify the Spring Cloud train.", title_ko="Spring Cloud 릴리스 트레인이 오래되었습니다",
                        followup_ko="Spring Cloud 트레인을 확인해 주세요.")
    h = handover()
    h.changes = [*h.changes, VersionChange(kind="bom", key=cloud, before="2021.0.9", after="2025.1.5", pom="pom.xml")]
    r = guide_report(build_passed=True, advisories=[f], handover=h)
    from sbmig.report.eol import replacement_declared
    assert replacement_declared(r, f) is True
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    assert "옛 라이브러리는 지웠지만" not in ko and "최종 pom에 없습니다" not in ko
    assert ("**Spring Cloud 릴리스 트레인이 오래되었습니다.** 이번 전환에서 버전이 바뀌었습니다(기존 `2021.0.9`, 결과물 "
            "`2025.1.5`). 아래 「할 일」을 확인해 주세요.") in ko
    # the run raised the BOM the advisory names: the item shows the run's train, not the advisory's line
    assert f"   - 이번 전환에서 적용한 버전: `{cloud}` 2025.1.5" in ko
    assert "version changed from 2021.0.9 to 2025.1.5 during the run |" in en
    assert "the replacement is not declared" not in en


def test_a_bom_added_by_the_run_counts_as_declared():
    cloud = "org.springframework.cloud:spring-cloud-dependencies"
    f = AdvisoryFinding(advisory_id="x", library="x", status="eol", title="t", artifacts=["com.example:old"],
                        outcome="replaced", replacement=cloud)
    h = handover()
    h.added = [*h.added, f"bom {cloud}:2025.1.5"]
    from sbmig.report.eol import replacement_declared
    assert replacement_declared(guide_report(advisories=[f], handover=h), f) is True


def test_a_framework_run_words_the_version_from_the_final_tree_too():
    from sbmig.core.models import FrameworkUse
    from .test_guide_ko import plan as full_plan
    plan = full_plan().model_copy(update={"scope": "jdk-jakarta"})
    prof = failed_report().profile.model_copy(update={"framework": FrameworkUse(patterns=["example-fw-core"],
                                                                                scope="jdk-jakarta")})
    r = failed_report(build_passed=False, plan=plan, profile=prof, **_raised())
    ko = render_markdown(r, "ko")
    assert "기존 버전(2.5.33)을 그대로 두었습니다" not in ko
    assert "단계에서 버전을 바꿨습니다(기존 `2.5.33`, 결과물 `7.5.1`). 최종 빌드는 통과하지 않았으므로" in ko


def test_an_aborted_run_names_its_last_build_once():
    from sbmig.report.guide_ko import _last_build_ko
    from .test_guide_ko import aborted_report
    from sbmig.core.models import BuildResult
    fb = BuildResult(ok=True, goal="clean package", command=[], exit_code=0, duration_s=1, log_path="")
    # the head and the lead already say that the run stopped: the sentence names only the build's own result
    assert _last_build_ko(aborted_report(final_build=fb)) == "마지막 빌드는 통과했습니다"
    failed = fb.model_copy(update={"ok": False, "exit_code": 1})
    assert _last_build_ko(aborted_report(final_build=failed)) == "마지막 빌드는 통과하지 않았습니다"


def test_the_versions_table_records_other_poms_that_hold_the_library_differently(tmp_path, cfg):
    from .test_handover import BOOT_POM, EFFECTIVE, as_is_profile, final_tree, make_report
    from sbmig.report.handover import build_handover
    view = final_tree(tmp_path)
    boot = view.root / "module/boot-jar/pom.xml"
    # the boot module still declares guava at the as-is version, the comp module raised it
    boot.write_text(BOOT_POM.replace(
        "<dependencies>", "<dependencies><dependency><groupId>com.google.guava</groupId>"
        "<artifactId>guava</artifactId><version>20.0</version></dependency>", 1))
    h = build_handover(as_is_profile(), view, make_report(), effective=EFFECTIVE, cfg=cfg)
    row = next(c for c in h.changes if c.key == "com.google.guava:guava")
    # the first pom read gives the row, every other pom with another outcome is in `elsewhere`
    outcomes = {f"{row.pom}={row.after}", *row.elsewhere}
    assert row.before == "20.0" and outcomes == {"module/boot-jar/pom.xml=20.0", "module/comp-jar/pom.xml=33.0-jre"}
