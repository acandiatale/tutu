"""v2.1z-eg: the advisory item says which case the project is in, in every reader of the advisory text (the from-here
line, the manual follow-ups, the English table cell, the Korean item); renders without a usage record are byte for
byte those of the code before (golden written by that code, see tests/advisory/eg_samples.py)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from sbmig.advisory import followups_for
from sbmig.advisory.catalog import AdvisoryCatalog
from sbmig.advisory.usage import usage_text
from sbmig.core.models import AdvisoryUsage, RunReport
from sbmig.report import render_markdown
from sbmig.report.guide_ko import advisory_item

from tests.advisory.eg_samples import EHCACHE_FOLLOWUP, ehcache, hystrix, render_all, report

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "tests/advisory/golden/eg_before.json"
SPEC = AdvisoryCatalog.from_files([REPO / "knowledge/libraries/advisories.yml"]).get("ehcache2").usage
JAVA = "src/main/java/com/example/cache/LocalCache.java"


def usage(case: str, **kw) -> AdvisoryUsage:
    u = AdvisoryUsage(case=case, **kw)
    u.counts = {"adapter_java": len(u.adapter_java), "adapter_xml": len(u.adapter_xml),
                "library_java": len(u.library_java), "library_xml": len(u.library_xml),
                "auto_files": len(u.auto_files)}
    u.text, u.text_ko = usage_text(u, SPEC, "en"), usage_text(u, SPEC, "ko")
    return u


CASES = {
    "direct": usage("direct", library_java=[JAVA]),
    "adapter": usage("adapter", adapter_java=["src/main/java/com/example/CacheConfig.java"],
                     adapter_xml=["src/main/resources/applicationContext.xml"]),
    "declared": usage("declared"),
    "declared-auto": usage("declared", auto_files=["src/main/resources/ehcache.xml"]),
    "unknown": usage("unknown", library_java=[JAVA], incomplete="file-cap"),
}


def rendered(case: str) -> RunReport:
    return report([ehcache(usage=CASES[case])])


# ---------------------------------------------------------------------------------------------- byte identity
def test_renders_without_a_usage_record_are_those_of_the_code_before():
    """Guard (passes before and after): no finding, a kept framework run, an ehcache2 finding without a record."""
    assert render_all() == json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_old_report_json_loads_and_dumps_unchanged():
    old = json.loads(json.loads(GOLDEN.read_text(encoding="utf-8"))["old"]["json"])
    assert all("usage" not in a for a in old["advisories"])
    r = RunReport.model_validate(old)
    assert all(f.usage is None for f in r.advisories)
    assert json.loads(r.model_dump_json()) == old


def test_record_round_trips_in_report_json():
    r = report([ehcache(usage=CASES["direct"]), hystrix()])
    back = RunReport.model_validate_json(r.model_dump_json())
    assert back.advisories[0].usage == CASES["direct"]
    assert "usage" not in json.loads(back.model_dump_json())["advisories"][1]          # hystrix: no record


# ---------------------------------------------------------------------------------------------- English
def _line(r: RunReport) -> str:
    return next(x for x in r.handover.from_here if x.startswith("Ehcache 2"))


def test_direct_en():
    r = rendered("direct")
    line = _line(r)
    assert line.startswith("Ehcache 2 — Spring 6+ removed org.springframework.cache.ehcache (EhCacheCacheManager): "
                           "No Java file and no Spring XML bean definition of the project uses Spring's adapter; "
                           "its own files use Ehcache 2")
    assert EHCACHE_FOLLOWUP not in line and "Replace EhCacheCacheManager" not in line
    assert line.endswith("(replacement: org.ehcache:ehcache (classifier jakarta) through JCache 3.12.0)")
    fu = followups_for(r.advisories)[0]
    assert "Replace EhCacheCacheManager" not in fu and fu in r.manual_followups
    md = render_markdown(r, "en")
    row = next(x for x in md.splitlines() if x.startswith("| **ehcache2**"))
    assert "no Spring XML bean definition of the project uses Spring's adapter" in row and "Replace EhCacheCacheManager" not in row
    assert "→ `org.ehcache:ehcache (classifier jakarta) through JCache` 3.12.0" in row
    assert md.count("Replace EhCacheCacheManager") == 0


def test_adapter_en_keeps_the_follow_up():
    r = rendered("adapter")
    line = _line(r)
    assert "These beans must be replaced. Replace EhCacheCacheManager with JCacheCacheManager" in line
    md = render_markdown(r, "en")
    row = next(x for x in md.splitlines() if x.startswith("| **ehcache2**"))
    assert row.index("Spring's adapter") < row.index("Replace EhCacheCacheManager")


@pytest.mark.parametrize("case", ["declared", "declared-auto"])
def test_declared_en_has_no_follow_up_and_no_replacement(case):
    r = rendered(case)
    line = _line(r)
    assert "Replace EhCacheCacheManager" not in line and "replacement:" not in line
    md = render_markdown(r, "en")
    row = next(x for x in md.splitlines() if x.startswith("| **ehcache2**"))
    assert "→ `org.ehcache" not in row and "Replace EhCacheCacheManager" not in row
    assert ("found nothing in the project's own code" in line) == (case == "declared")


def test_unknown_en_keeps_the_follow_up_after_its_sentence():
    line = _line(rendered("unknown"))
    assert line.index("could not be told") < line.index("Replace EhCacheCacheManager")


@pytest.mark.parametrize("case", sorted(CASES))
def test_other_lines_are_unchanged(case):
    """H3: every line that is not the ehcache2 item is byte for byte the one without a record."""
    with_rec, without = rendered(case), report([ehcache()])
    a = [x for x in render_markdown(with_rec, "en").splitlines() if "hcache" not in x]
    b = [x for x in render_markdown(without, "en").splitlines() if "hcache" not in x]
    assert a == b


# ---------------------------------------------------------------------------------------------- Korean
def _item(case: str) -> str:
    r = rendered(case)
    return advisory_item(r.advisories[0], [], r)


def test_direct_ko():
    it = _item("direct")
    assert "할 일:" not in it and "대체할 라이브러리" not in it
    assert "교체할 때 쓸 라이브러리는 아래 「권장하는 대체 라이브러리」에 있습니다." in it
    lines = it.splitlines()
    i = next(n for n, x in enumerate(lines) if "설명:" in x)
    assert lines[i + 1].strip().startswith("- 사용 현황: 이 프로젝트의 Java 파일과 Spring XML 빈 정의 중에는 Spring의 어댑터를 쓰는 곳이 없고")


def test_adapter_ko_keeps_what_to_do():
    it = _item("adapter")
    assert "할 일:" in it and "대체할 라이브러리" in it and "사용 현황: 이 프로젝트는 Spring 6에서 삭제된 어댑터" in it


@pytest.mark.parametrize("case", ["declared", "declared-auto"])
def test_declared_ko(case):
    it = _item(case)
    assert "할 일:" not in it and "대체할 라이브러리" not in it and "바꾸고" not in it
    assert ("바꿀 것은 찾지 못했습니다" in it) == (case == "declared")


def test_unknown_ko():
    it = _item("unknown")
    assert "할 일:" in it and "확인하지 못했습니다" in it


@pytest.mark.parametrize("case", sorted(CASES))
def test_guide_has_the_item_once_and_no_english_follow_up(case):
    r = rendered(case)
    ko = render_markdown(r, "ko")
    assert ko.count("사용 현황:") == 1
    if case not in ("adapter", "unknown"):
        assert "EhCacheCacheManager`를 `JCacheCacheManager`로" not in ko and "Replace EhCacheCacheManager" not in ko
    assert not re.search(r"`[^`]*`(은|는|이|가|을|를|로|으로|와|과)\b", CASES[case].text_ko)


# ---------------------------------------------------------------------------------------------- K4
def test_declared_follow_up_never_carries_the_replacement():
    """The replacement's first token is not in the declared text, so only the case rule keeps the hint out."""
    f = ehcache(usage=CASES["declared"], replacement="com.example:cache-next", replacement_version="9.9")
    line = followups_for([f])[0]
    assert "cache-next" not in line and "(replacement:" not in line
    d = ehcache(usage=CASES["direct"], replacement="com.example:cache-next", replacement_version="9.9")
    assert followups_for([d])[0].endswith("(replacement: com.example:cache-next 9.9)")


# ---------------------------------------------------------------------------------------------- K6
def _p(kind: str, i: int) -> str:
    head = f"module/{kind}/src/main/java/com/example/{kind}{i}/"
    return head + "x" * (120 - len(head) - len(".java")) + ".java"


def _bound(case: str) -> AdvisoryUsage:
    files = lambda k: [_p(k, i) for i in range(5)]  # noqa: E731
    kw = {"adapter": dict(adapter_java=files("aj"), adapter_xml=files("ax")),
          "direct-auto": dict(library_java=files("lj"), auto_files=files("au")),
          "mention": dict(library_java=files("lj"), mention_files=files("mf"))}[case]
    real = "direct" if case == "direct-auto" else "unknown" if case == "mention" else case
    inc = "adapter-mentioned,file-cap" if case == "mention" else "byte-cap"
    u = usage(real, incomplete=inc, as_left=True, **kw)
    assert all(len(p) == 120 for v in kw.values() for p in v)
    return u


ENDS = {"adapter": ("These beans must be replaced.", "이 빈은 반드시 바꿔야 합니다."),
        "direct-auto": ("check the application's cache configuration after the migration.", "캐시 설정을 확인해 주세요."),
        "mention": ("Check them: a use of the adapter there must be replaced.",
                    "그 부분은 반드시 바꿔야 하니 확인해 주세요.")}
PARTIAL = ("Not every file of the project could be checked.", "프로젝트의 모든 파일을 확인하지는 못했습니다.")
AS_LEFT = ("The run stopped, so the files were checked as it left them.", "실행이 중간에 멈춰, 파일은 멈춘 때의 상태로 확인했습니다.")


@pytest.mark.parametrize("case", sorted(ENDS))
def test_no_renderer_cuts_the_action_or_the_doubt_at_the_bounds(case):
    u = _bound(case)
    r = report([ehcache(usage=u), hystrix()])
    en, ko = render_markdown(r, "en"), render_markdown(r, "ko")
    lines = en.splitlines()
    here = [x for x in lines if re.match(r"^\d+\. Ehcache 2 — ", x)]
    cell = [x for x in lines if x.startswith("| **ehcache2**")]
    manual = [x for x in lines if x.startswith("- Ehcache 2 — ")]
    item = ko[ko.index("**Ehcache 2:"):ko.index("**Hystrix")]
    assert len(here) == len(cell) == len(manual) == 1
    want_en = (ENDS[case][0], PARTIAL[0], AS_LEFT[0])
    want_ko = (ENDS[case][1], PARTIAL[1], AS_LEFT[1])
    for where in (here[0], cell[0], manual[0]):
        assert all(w in where for w in want_en), (case, where[-300:])
        assert "…" not in where
    assert all(w in item for w in want_ko), item[-400:]


def test_a_from_here_line_without_a_record_keeps_its_cut():
    """Guard for K6: only the item with a record gets the long cap; another long line is still cut at 500."""
    long = hystrix().model_copy(update={"followup": "replace @HystrixCommand " + "and check the fallbacks " * 40})
    r = report([ehcache(usage=CASES["direct"]), long])
    line = next(x for x in render_markdown(r, "en").splitlines() if re.match(r"^\d+\. Hystrix is discontinued", x))
    assert line.endswith("…") and len(line) <= 520
