"""v2.1z-cq: the version tidy after the final build (`RunReport.version_tidy`) in both reports.

Hand-built records: these tests pin the renderer rules (what each state shows, the kinds, the collapsed list);
the engine's states are driven by `tests/loop/test_version_tidy_step.py`. A report without the record renders
exactly as before (the English goldens of `test_guide_ko.py` stay byte-identical)."""
from __future__ import annotations

import pytest

from sbmig.core.models import TidiedVersion, VersionTidy
from sbmig.report import render_markdown

from .test_guide_ko import GOLDEN, en_goldens, guide_report, sec
from .test_report_i18n import _wording_problems

DATABIND = "com.fasterxml.jackson.core:jackson-databind"
LANG3 = "org.apache.commons:commons-lang3"
NEWER = "com.example:fast-lib"


def dep(key: str = DATABIND, version: str = "2.12.3", managed: str = "2.21.0", pom: str = "module/comp-jar/pom.xml",
        relation: str = "older", **kw) -> TidiedVersion:
    return TidiedVersion(pom=pom, key=key, version=version, managed=managed, relation=relation, **kw)


OLD_PIN = "com.example:old-api"


def removed() -> list[TidiedVersion]:
    return [dep(relation="same"),
            dep(LANG3, "3.9", "3.18.0", pom="pom.xml", kind="management"),
            dep("jackson.version", "2.12.3", "2.21.0", pom="pom.xml", kind="property")]


def kept() -> list[TidiedVersion]:
    return [dep(NEWER, "2.0.1", "1.9.0", relation="newer")]


def kept_older() -> list[TidiedVersion]:
    return [dep(OLD_PIN, "1.2", "2.0", relation="older"), dep(OLD_PIN + "-extra", "1.2", "2.0", relation="older")]


def tidy(state: str, **kw) -> VersionTidy:
    base = dict(state=state, mode="any")
    if state == "applied":
        base.update(removed=removed(), builds=1, commit="0123456789abcdef")
    elif state == "partial":
        base.update(why="build-failed", removed=removed(), kept=kept(), builds=2, commit="0123456789abcdef")
    elif state == "reverted":
        base.update(why="build-failed", kept=removed() + kept(), builds=2, commit="0123456789abcdef")
    base.update(kw)
    return VersionTidy(**base)


def both(t: VersionTidy | None, **kw) -> tuple[str, str]:
    r = guide_report(version_tidy=t, **kw)
    return render_markdown(r, "ko"), render_markdown(r, "en")


def tidy_ko(md: str) -> str:
    """The Korean tidy text: the sub-section of 전환 내용 plus the tidy item of 확인해 주세요."""
    out = []
    if "### 빌드 뒤 버전 표기 정리" in md:
        start = md.index("### 빌드 뒤 버전 표기 정리")
        out.append(md[start: md.index("\n## ", start)])
    for ln in sec(md, "## 확인해 주세요").splitlines():
        if "버전을 유지한 의존성" in ln or "버전을 그대로 둔 의존성" in ln:
            out.append(ln)
    return "\n".join(out)


# ------------------------------------------------------------------------------------------------ no record
def test_a_report_without_the_record_renders_as_before():
    plain_ko, plain_en = both(None)
    for name, r in en_goldens().items():
        assert r.version_tidy is None
        assert render_markdown(r, "en") == (GOLDEN / f"guide_en_{name}.md").read_text(encoding="utf-8")
    assert "Version tidy" not in plain_en and "버전 표기" not in plain_ko


@pytest.mark.parametrize("t", [tidy("nothing"), tidy("skipped", why="stopped"),
                               tidy("skipped", why="error: OSError: disk full"),
                               tidy("reverted", why="stopped", kept=[]), tidy("reverted", why="error: boom", kept=[])])
def test_states_a_requester_gains_nothing_from_leave_the_guide_unchanged(t):
    ko, en = both(t)
    assert ko == both(None)[0]
    assert "## Version tidy" in en and f"state `{t.state}`" in en


# ------------------------------------------------------------------------------------------------ applied
def test_applied_counts_and_lists_in_the_conversion_section():
    ko, en = both(tidy("applied"))
    conv = sec(ko, "## 전환 내용")
    assert "### 빌드 뒤 버전 표기 정리" in conv
    assert "버전을 관리하는 의존성 2개에서 pom의 버전 표기를 지웠습니다." in conv
    assert "버전 프로퍼티 1개도 지웠습니다." in conv
    assert "| `com.fasterxml.jackson.core:jackson-databind` | 2.12.3 | 2.21.0 | `module/comp-jar/pom.xml` |" in conv
    assert "## 확인해 주세요" in ko and "버전을 유지한 의존성" not in sec(ko, "## 확인해 주세요")
    for word in ("단계", "applied", "stage"):
        assert word not in tidy_ko(ko)
    v = sec(en, "## Version tidy")
    assert "state `applied`, mode `any`, 1 extra build(s), last tidy commit `0123456789ab`." in v
    assert "Every planned version was removed and the rebuild passed." in v
    assert v.count("| removed |") == 3 and "put back" not in v


def test_kinds_name_the_place_in_the_pom():
    ko, en = both(tidy("applied"))
    conv = sec(ko, "## 전환 내용")
    assert "| `org.apache.commons:commons-lang3` | 3.9 | 3.18.0 | `pom.xml`의 `<dependencyManagement>` |" in conv
    assert ("| 프로퍼티 `jackson.version` | 2.12.3 | 2.21.0 (부모 pom의 값, 이 프로퍼티를 쓰는 의존성 모두) | "
            "`pom.xml`의 `<properties>` |") in conv
    v = sec(en, "## Version tidy")
    assert "| `pom.xml` | dependencyManagement entry `org.apache.commons:commons-lang3` | 3.9 | 3.18.0 | older |" in v
    assert "| `pom.xml` | property `jackson.version` |" in v
    assert "| `module/comp-jar/pom.xml` | dependency `com.fasterxml.jackson.core:jackson-databind` |" in v


def test_unknown_managed_version_and_an_unused_property():
    t = tidy("applied", removed=[dep(managed=""), dep("old.version", "1.0", "", pom="pom.xml", kind="property")])
    conv = sec(both(t)[0], "## 전환 내용")
    assert "| `com.fasterxml.jackson.core:jackson-databind` | 2.12.3 | 부모 pom에서 지정 |" in conv
    assert "| 프로퍼티 `old.version` | 1.0 | 지움 |" in conv


def test_only_properties_are_counted_as_properties():
    t = tidy("applied", removed=[dep("a.version", "1", "2", kind="property")])
    conv = sec(both(t)[0], "## 전환 내용")
    lead = next(ln for ln in conv.splitlines() if ln.startswith("최종 빌드가 성공한 뒤"))
    assert "버전 프로퍼티 1개를 pom에서 지웠습니다." in lead and "의존성 " not in lead


def test_a_newer_version_that_was_removed_is_marked():
    t = tidy("applied", removed=[dep(), dep(NEWER, "2.0.1", "1.9.0", relation="newer")])
    conv = sec(both(t)[0], "## 전환 내용")
    assert f"| ⚠ `{NEWER}` | 2.0.1 | 1.9.0 |" in conv and "| `com.fasterxml" in conv
    assert "⚠ 표시한 1개는 pom에 적혀 있던 버전이 관리 버전보다 높았습니다. 버전이 낮아졌지만 빌드는 성공했습니다." in conv
    t = tidy("applied", removed=[dep(NEWER, "2.0.1", "1.9.0", relation="newer"), dep("com.example:x", "r7", "1.0",
                                                                                     relation="unknown")])
    conv = sec(both(t)[0], "## 전환 내용")
    assert "⚠ 표시한 2개는 pom에 적혀 있던 버전이 관리 버전보다 높거나 서로 비교할 수 없는 버전이었습니다." in conv


def test_the_same_key_in_two_poms_is_one_dependency():
    t = tidy("applied", removed=[dep(), dep(pom="module/boot-jar/pom.xml")])
    assert "의존성 1개에서" in sec(both(t)[0], "## 전환 내용")


def test_without_handover_the_section_holds_the_tidy_alone():
    ko, _ = both(tidy("applied"), handover=None)
    conv = sec(ko, "## 전환 내용")
    assert conv.startswith("## 전환 내용\n\n### 빌드 뒤 버전 표기 정리")


# ------------------------------------------------------------------------------------------------ partial
def test_partial_lists_what_went_and_one_item_for_what_stayed():
    ko, en = both(tidy("partial"))
    assert "의존성 2개에서 pom의 버전 표기를 지웠습니다." in sec(ko, "## 전환 내용")
    check = sec(ko, "## 확인해 주세요")
    items = [ln for ln in check.splitlines() if "관리 버전보다 높은 버전을 유지한 의존성" in ln]
    assert len(items) == 1
    assert "정한 버전으로는 빌드가 성공하지 않아" in items[0] and "담당 팀에서 판단해 주세요." in items[0]
    assert f"   - `{NEWER}`: pom에 적힌 버전 2.0.1, 관리 버전 1.9.0 (`module/comp-jar/pom.xml`)" in check
    v = sec(en, "## Version tidy")
    assert "state `partial`, mode `any`, 2 extra build(s)" in v
    assert v.count("| removed |") == 3 and f"`{NEWER}` | 2.0.1 | 1.9.0 | newer | put back |" in v
    assert "the versions that were newer than the managed ones (or not comparable) were put back" in v
    assert "관리 버전보다 낮은 버전을 유지한 의존성" not in check
    assert "하나씩 지워도" not in items[0]                       # one row: nothing to remove one by one


def test_partial_after_the_third_build_names_both_classes_apart():
    t = tidy("partial", removed=[dep(relation="same")], kept=kept() + kept_older(), builds=3)
    ko, en = both(t)
    check = sec(ko, "## 확인해 주세요")
    above = [ln for ln in check.splitlines() if "**관리 버전보다 높은 버전을 유지한 의존성**" in ln]
    below = [ln for ln in check.splitlines() if "**관리 버전보다 낮은 버전을 유지한 의존성**" in ln]
    assert len(above) == 1 and len(below) == 1
    assert "코드가 관리 버전으로도 동작할 수 있는지 확인하고" in above[0]
    assert "올리면 빌드가 성공하지 않아" in below[0] and "새 API로 옮긴 뒤에" in below[0]
    assert "일부는 하나씩 지워도 빌드가 성공할 수 있습니다." in below[0]
    lines = check.splitlines()
    i, j = lines.index(next(x for x in lines if x in above)), lines.index(next(x for x in lines if x in below))
    assert f"`{NEWER}`" in lines[i + 1] and f"`{OLD_PIN}`" in lines[j + 1] and f"`{OLD_PIN}-extra`" in lines[j + 2]
    v = sec(en, "## Version tidy")
    assert "3 extra build(s)" in v and "the older ones were put back too" in v
    assert v.count("| older | put back |") == 2 and "| same | removed |" in v


def test_partial_with_nothing_removed_has_the_item_only():
    ko, _ = both(tidy("partial", removed=[]))
    assert "### 빌드 뒤 버전 표기 정리" not in ko
    assert "관리 버전보다 높은 버전을 유지한 의존성" in sec(ko, "## 확인해 주세요")


# ------------------------------------------------------------------------------------------------ reverted
def test_reverted_is_one_item_with_the_list():
    ko, en = both(tidy("reverted"))
    assert "### 빌드 뒤 버전 표기 정리" not in ko
    check = sec(ko, "## 확인해 주세요")
    items = [ln for ln in check.splitlines() if "**pom에 적힌 버전을 그대로 둔 의존성**" in ln]
    assert len(items) == 1 and "지운 상태로는 빌드가 성공하지 않았습니다." in items[0]
    assert "일부는 하나씩 지워도 빌드가 성공할 수 있습니다." in items[0]
    assert "   - `org.apache.commons:commons-lang3`: pom에 적힌 버전 3.9, 관리 버전 3.18.0 (`pom.xml`의 " \
           "`<dependencyManagement>`)" in check
    assert "   - 프로퍼티 `jackson.version`: pom에 적힌 버전 2.12.3" in check
    v = sec(en, "## Version tidy")
    assert "Everything was put back (the rebuild failed)" in v and v.count("| put back |") == 4


@pytest.mark.parametrize("state", ["reverted", "skipped"])
def test_time_budget_is_one_calm_sentence(state):
    ko, en = both(tidy(state, why="time-budget", kept=removed() if state == "reverted" else []))
    conv = sec(ko, "## 전환 내용")
    assert "실행 시간이 다 되어, 부모 pom과 Spring Boot가 버전을 관리하는 의존성의 버전 표기는 정리하지 않았습니다. " \
           "pom의 버전은 최종 빌드가 성공했을 때와 같습니다." in conv
    assert "버전을 그대로 둔 의존성" not in ko
    assert "the time budget was used up" in sec(en, "## Version tidy")


def test_no_capture_is_one_calm_sentence():
    ko, en = both(tidy("skipped", why="no-capture"))
    assert "관리하는 버전 목록을 읽지 못해, pom에 적힌 버전 표기는 정리하지 않았습니다." in sec(ko, "## 전환 내용")
    assert "Not tidied (the managed versions could not be read (no effective-pom capture))" in sec(en, "## Version tidy")


def test_error_detail_and_unknown_codes_reach_the_english_report_only():
    ko, en = both(tidy("skipped", why="error: OSError: disk full"))
    assert "an unexpected error (`OSError: disk full`)" in en and "OSError" not in ko
    _, en = both(tidy("skipped", why="something-new"))
    assert "Not tidied (`something-new`)" in en


# ------------------------------------------------------------------------------------------------ long lists
def test_long_lists_are_collapsed():
    many = [dep(f"com.example:lib-{i:02d}", "1.0", "1.1") for i in range(12)]
    ko, _ = both(tidy("applied", removed=many))
    conv = sec(ko, "## 전환 내용")
    assert conv.count("| `com.example:lib-") == 8 and "나머지 4개는 `changes.patch`에서 볼 수 있습니다." in conv
    ko, _ = both(tidy("reverted", kept=many))
    check = sec(ko, "## 확인해 주세요")
    assert check.count("   - `com.example:lib-") == 10 and "   - 외 2개" in check


def test_english_table_is_capped():
    from sbmig.report.markdown import VERSION_TIDY_ROWS_MAX
    many = [dep(f"com.example:lib-{i:03d}", "1.0", "1.1") for i in range(VERSION_TIDY_ROWS_MAX + 5)]
    v = sec(both(tidy("applied", removed=many))[1], "## Version tidy")
    assert v.count("| removed |") == VERSION_TIDY_ROWS_MAX and "5 more row(s) in `report.json`" in v


# ------------------------------------------------------------------------------------------------ wording
@pytest.mark.parametrize("t", [tidy("applied"), tidy("partial"), tidy("reverted"),
                               tidy("partial", kept=kept() + kept_older(), builds=3),
                               tidy("skipped", why="time-budget"), tidy("skipped", why="no-capture"),
                               tidy("applied", removed=[dep(NEWER, "2.0.1", "1.9.0", relation="newer")])])
def test_korean_tidy_text_reads_as_a_guide(t):
    ko, _ = both(t)
    text = tidy_ko(ko) or sec(ko, "## 전환 내용").split("\n\n")[-2]
    assert text.strip()
    assert not _wording_problems(text), _wording_problems(text)
    for word in ("단계", "stage", "applied", "partial", "reverted", "skipped", "build-failed", "time-budget"):
        assert word not in text


# ------------------------------------------------------------------------------------------------ real-run findings
def test_a_property_row_is_not_marked_as_lowering_a_library():
    t = tidy("applied", removed=[dep(NEWER, "7.0.11", "7.0.8", relation="newer"),
                                 dep("spring.version", "7.0.11", "", kind="property", relation="newer")])
    conv = sec(both(t)[0], "## 전환 내용")
    assert "| 프로퍼티 `spring.version` | 7.0.11 | 지움 |" in conv and "⚠ 표시한 1개는" in conv


def test_a_pom_the_tidy_changed_says_so_in_the_code_changes():
    from sbmig.core.models import CodeChange
    pom = CodeChange(path="module/comp-jar/pom.xml", added=0, removed=1, diff="@@ -1 +1 @@\n-<version>2.12.3</version>\n")
    ko, _ = both(tidy("applied"), code_changes=[pom], code_changes_total=1)
    changes = sec(ko, "## 코드 수정 내역")
    assert "최종 빌드가 성공한 뒤 버전 표기를 정리한 pom입니다." in changes
    assert "- 최종 빌드가 성공한 뒤 버전 표기를 정리하면서 지운 줄도 이 diff에 있습니다(위 「전환 내용」)." in changes
    assert not _wording_problems(changes.split("```")[0])
    plain, _ = both(None, code_changes=[pom], code_changes_total=1)
    assert "버전 표기를 정리" not in plain


# ------------------------------------------------------------------------------------------------ fixture-run findings
def _tidied_handover():
    from sbmig.core.models import VersionChange
    from .test_guide_ko import handover
    rows = [VersionChange(key="com.h2database:h2", before="2.5.252", after=None, after_source="managed",
                          reason="recipe / fix script", pom="module/comp-jar/pom.xml"),
            VersionChange(key="com.zaxxer:HikariCP", before="7.1.0", after=None, after_source="managed",
                          reason="recipe / fix script", pom="module/boot-jar/pom.xml")]
    return handover(changes=rows, carried_over=[])


def test_the_older_version_table_credits_the_tidy():
    t = tidy("applied", removed=[dep("com.h2database:h2", "2.3.232", "2.4.240"),
                                 dep("com.zaxxer:HikariCP", "7.0.2", "7.0.2", pom="module/comp-jar/pom.xml",
                                     relation="same")])
    ko, en = both(t, handover=_tidied_handover())
    conv = sec(ko, "## 전환 내용")
    assert "| 의존성 `com.h2database:h2` | 2.5.252 | 부모 pom에서 지정 | 빌드 뒤 버전 표기 정리 |" in conv
    # same g:a, but the tidy removed it from another pom: the row keeps its own reason
    assert "| 의존성 `com.zaxxer:HikariCP` | 7.1.0 | 부모 pom에서 지정 | OpenRewrite 레시피 또는 빌드 오류 수정 |" in conv
    assert ("아래 표의 적혀 있던 버전은 최종 빌드가 성공했을 때 pom에 적혀 있던 버전입니다. 위 \"의존성 버전\" 표의 변경 "
            "전 값은 원래 프로젝트의 버전이라 서로 다를 수 있습니다.") in conv
    assert not _wording_problems(conv.split("### 빌드 뒤 버전 표기 정리")[1])
    assert "| dependency `com.h2database:h2` | 2.5.252 | managed | version tidy after the final build |" in en
    assert "| dependency `com.zaxxer:HikariCP` | 7.1.0 | managed | recipe / fix script |" in en
    assert "\"written\" is the version in the pom when the final build passed" in sec(en, "## Version tidy")


def test_the_reason_stays_without_a_tidy_or_when_it_was_put_back():
    for t in (None, tidy("reverted", kept=[dep("com.h2database:h2", "2.3.232", "2.4.240")])):
        ko, en = both(t, handover=_tidied_handover())
        assert "빌드 뒤 버전 표기 정리 |" not in ko and "version tidy after the final build" not in en


def test_no_comparison_sentence_without_the_older_table():
    ko, en = both(tidy("applied"), handover=None)
    assert "원래 프로젝트의 버전이라" not in ko and "\"written\" is the version" not in en


@pytest.mark.parametrize("t, which", [(tidy("partial", kept=kept() * 2), "더 높은"),
                                      (tidy("partial", kept=kept_older()), "더 낮은"),
                                      (tidy("reverted"), "pom에 적힌")])
def test_the_one_by_one_hint_asks_for_a_run_time_check(t, which):
    check = sec(both(t)[0], "## 확인해 주세요")
    assert "일부는 하나씩 지워도 빌드가 성공할 수 있습니다. 다만 하나를 지운 뒤에는 그 라이브러리를 쓰는 기능을 실행해서도 " \
           "확인해 주세요." in check
    assert f"프로젝트의 다른 모듈이 {which} 버전을 필요로 할 수 있고, 그런 차이는 빌드가 성공해도 실행할 때에야 드러날 수 " \
           "있습니다." in check
    item = next(ln for ln in check.splitlines() if "하나씩 지워도" in ln)
    assert not _wording_problems(item), _wording_problems(item)


# ------------------------------------------------------------------------------------------------ review T3 / T5 / T8
def test_an_overriding_property_is_marked_like_a_library():
    t = tidy("applied", removed=[dep("h2.version", "2.5.252", "2.4.240", pom="pom.xml", kind="property",
                                     relation="newer"),
                                 dep("dead.version", "1.0", "", pom="pom.xml", kind="property", relation="")])
    ko, en = both(t)
    conv = sec(ko, "## 전환 내용")
    assert ("| ⚠ 프로퍼티 `h2.version` | 2.5.252 | 2.4.240 (부모 pom의 값, 이 프로퍼티를 쓰는 의존성 모두) | "
            "`pom.xml`의 `<properties>` |") in conv
    assert "| 프로퍼티 `dead.version` | 1.0 | 지움 |" in conv
    assert ("⚠ 표시한 1개는 pom에 적혀 있던 버전이 관리 버전보다 높았습니다. 버전이 낮아졌지만 빌드는 성공했습니다. "
            "표시한 프로퍼티는 그 프로퍼티를 쓰는 의존성 모두의 버전을 바꿉니다. 동작이 바뀌지 않는지 확인해 주세요.") in conv
    assert not _wording_problems(conv.split("### 빌드 뒤 버전 표기 정리")[1])
    assert "| `pom.xml` | property `h2.version` | 2.5.252 | 2.4.240 | newer | removed |" in en
    t = tidy("applied", removed=[dep("x.version", "1.0", "2.0", kind="property", relation="unknown")])
    assert "| ⚠ 프로퍼티 `x.version` |" in sec(both(t)[0], "## 전환 내용")
    t = tidy("applied", removed=[dep("x.version", "1.0", "2.0", kind="property", relation="older")])
    assert "⚠" not in sec(both(t)[0], "## 전환 내용").split("### 빌드 뒤 버전 표기 정리")[1]


def test_the_english_line_names_the_last_tidy_commit():
    _, en = both(tidy("partial", commit="fedcba9876543210ff"))
    assert ", last tidy commit `fedcba987654`." in en
    _, en = both(tidy("nothing"))
    assert "commit" not in sec(en, "## Version tidy")


UNCONFIRMED_FU = ("version tidy: pom.xml, module/comp-jar/pom.xml could not be put back after a failed rebuild, so no "
                  "build confirmed the delivered tree; take them from commit 3f2a9c1b7d40 (the tree of the last passed "
                  "build) before using the result")


def unconfirmed_report():
    t = tidy("unconfirmed", why="build-failed", removed=[dep(), dep(LANG3, "3.9", "3.18.0", pom="pom.xml",
                                                                  kind="management")],
             kept=kept(), builds=1, commit="aaaabbbbccccdddd")
    base = guide_report()
    return guide_report(version_tidy=t, success=False, flags=["tests-not-compiled", "version-tidy-unconfirmed"],
                        manual_followups=list(base.manual_followups) + [UNCONFIRMED_FU])


def test_unconfirmed_is_the_first_item_and_said_once():
    r = unconfirmed_report()
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    check = sec(ko, "## 확인해 주세요")
    first = next(ln for ln in check.splitlines() if ln.startswith("1. "))
    assert first == ("1. **빌드로 확인되지 않은 결과** — 최종 빌드가 성공한 뒤 버전 표기를 정리하고 다시 빌드했는데 "
                     "실패했습니다. 그런데 아래 pom은 버전 표기를 원래대로 되돌리지 못했습니다. 그래서 결과는 어느 빌드로도 "
                     "확인되지 않았습니다. 마지막으로 성공한 빌드의 pom은 커밋 `3f2a9c1b7d40`에 있습니다. 결과를 쓰기 전에 "
                     "이 pom을 그 커밋에서 가져오거나, 결과를 빌드해 확인해 주세요.")
    assert f"   - `module/comp-jar/pom.xml`: `{DATABIND}`" in check and f"   - `pom.xml`: `{LANG3}`" in check
    assert "되돌리지 못했습니다" in first and check.count("되돌리지 못했습니다") == 1
    assert not _wording_problems(first)
    assert "### 빌드 뒤 버전 표기 정리" not in ko
    v = sec(en, "## Version tidy")
    assert "state `unconfirmed`" in v and "the run is not a success (flag `version-tidy-unconfirmed`)" in v
    assert "(the rebuild failed)" in v and v.count("| removed |") == 2 and v.count("| put back |") == 1
    assert "- `version-tidy-unconfirmed`: the version tidy after the final build could not put the poms back" in en


def test_the_unconfirmed_line_reads_in_korean_elsewhere():
    from sbmig.report.i18n import tr_line
    assert tr_line("ko", UNCONFIRMED_FU) == (
        "버전 표기를 정리한 뒤 다시 한 빌드가 실패했는데 다음 pom을 원래대로 되돌리지 못했습니다: pom.xml, "
        "module/comp-jar/pom.xml. 그래서 결과는 어느 빌드로도 확인되지 않았습니다. 결과를 쓰기 전에 커밋 3f2a9c1b7d40"
        "(마지막으로 성공한 빌드의 프로젝트)에서 이 pom을 가져와 주세요.")
    # the flag's help in the guide's 참고
    assert "플래그 `version-tidy-unconfirmed`: 최종 빌드 뒤 버전 표기를 정리하다" in render_markdown(unconfirmed_report(), "ko")


# ------------------------------------------------------------------------------------------------ measured / corrected
PLANNED_KO = "표의 이제 쓰는 버전은 정리할 때 예상한 버전입니다. 정리한 뒤 Maven에서 다시 읽어 확인하지는 못했습니다."
PLANNED_EN = ("The managed versions of the removed rows are the planned ones: they were not read back from Maven after "
              "the tidy.")


def test_planned_values_are_said_once_in_both_languages():
    ko, en = both(tidy("applied", measured="planned"))
    assert sec(ko, "## 전환 내용").count(PLANNED_KO) == 1 and not _wording_problems(PLANNED_KO)
    assert sec(en, "## Version tidy").count(PLANNED_EN) == 1


@pytest.mark.parametrize("measured", ["measured", ""])
def test_measured_or_unknown_says_nothing_in_korean(measured):
    ko, en = both(tidy("partial", measured=measured, corrected=2))
    assert "예상한 버전" not in ko and "다시 읽" not in ko and PLANNED_EN not in en
    said = "2 row(s) differed from the plan and show the measured value." in en
    assert said == (measured == "measured")
    ko0, en0 = both(tidy("partial", measured="measured", corrected=0))
    assert "differed from the plan" not in en0
