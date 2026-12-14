"""v2.1z-eb: the hand-over line of a library the framework runs on, rendered in both languages and read back."""
from __future__ import annotations

import re

import pytest

from sbmig.analyze.framework_libs import LIBRARIES, AdapterUse, KeptLibrary, kept_line
from sbmig.report import render_markdown
from sbmig.report.i18n import tr_line

from .test_framework_scope import DIRECT, _report, _use

LIB = LIBRARIES["ehcache2"]
CASES = {
    "library": None,
    "java": AdapterUse(java=["src/main/java/a/CacheConfig.java"]),
    "xml": AdapterUse(xml=["DEV/src/main/resources/applicationContext.xml"]),
    "both-many": AdapterUse(java=[f"src/A{i}.java" for i in range(6)], xml=["ctx.xml"]),
    "not-all-none": AdapterUse(incomplete="file-cap"),
    "not-all-found": AdapterUse(xml=["ctx.xml"], incomplete="too-large"),
    "stopped-none": AdapterUse(incomplete="upgrade-stopped"),
    "stopped-found": AdapterUse(xml=["ctx.xml"], incomplete="upgrade-stopped"),
    "stopped-and-cap": AdapterUse(incomplete="upgrade-stopped,file-cap"),
}
PARTICLES = ("은", "는", "이", "가", "을", "를", "로", "으로", "와", "과")


def _ko(name: str, case: str) -> str:
    return tr_line("ko", kept_line(LIB, name, CASES[case]))


@pytest.mark.parametrize("case", sorted(CASES))
@pytest.mark.parametrize("name", ["Example", ""])
def test_every_case_is_translated(name, case):
    en = kept_line(LIB, name, CASES[case])
    ko = tr_line("ko", en)
    assert ko != en and not re.search(r"[A-Za-z]{3,} [a-z]{3,} [a-z]{3,}", re.sub(r"`[^`]*`", "", ko)), ko
    who = "Example 프레임워크" if name else "사내 프레임워크"
    assert ko.startswith(f"{who}의 캐시 관리자는 Ehcache 2(`net.sf.ehcache`) 라이브러리를 씁니다. 그래서 이 라이브러리는 "
                         "바꾸지 않고 그대로 둡니다.")
    assert ko.count("그대로 둡니다") == 1
    # words a requester must not read: a setting name, a replacement, "failed", "not complete"
    for bad in ("runs_on", "framework.runs", "JCache", "Ehcache 3", "Caffeine", "ehcache.xml", "실패", "미완료", "빼 주세요"):
        assert bad not in ko
    # no particle whose form depends on the last sound directly after a value (a code span or a closing paren)
    for p in PARTICLES:
        assert not re.search(r"[`)]" + p + r"(?![가-힣])", ko), (p, ko)
    assert ko.endswith(".")


def test_the_adapter_sentences():
    assert _ko("Example", "library") == ("Example 프레임워크의 캐시 관리자는 Ehcache 2(`net.sf.ehcache`) 라이브러리를 "
                                         "씁니다. 그래서 이 라이브러리는 바꾸지 않고 그대로 둡니다.")
    xml = _ko("Example", "xml")
    assert ("다만 Spring 6부터는 Spring이 제공하던 연결 클래스의 패키지가 없어졌습니다: "
            "`org.springframework.cache.ehcache`(EhCacheCacheManager, EhCacheManagerFactoryBean).") in xml
    assert ("Spring XML에서 Bean 클래스로 쓴 파일(애플리케이션이 기동하지 않습니다): "
            "`DEV/src/main/resources/applicationContext.xml`.") in xml
    assert "빌드" not in xml                      # the build may have failed for another reason: never claim it passed
    assert xml.endswith("이 패키지의 클래스로 만든 프로젝트의 Bean만 바꿔 주세요.") and "Java 파일" not in xml
    java = _ko("Example", "java")
    assert "Java 파일(Spring 6부터 컴파일되지 않습니다): `src/main/java/a/CacheConfig.java`." in java
    assert "Spring XML" not in java
    many = _ko("Example", "both-many")
    assert "`src/A4.java` 외 1개." in many and "`src/A5.java`" not in many and "`ctx.xml`." in many
    assert many.index("Java 파일") < many.index("Spring XML에서") and "빌드" not in many
    assert _ko("Example", "not-all-none").endswith(
        "다만 Spring 6부터는 Spring이 제공하던 연결 클래스의 패키지가 없어졌습니다: `org.springframework.cache.ehcache`. "
        "프로젝트의 파일을 모두 확인하지는 못해서, 이 패키지를 쓰는 파일이 있는지는 알 수 없습니다.")
    assert _ko("Example", "not-all-found").endswith(
        "이 패키지의 클래스로 만든 프로젝트의 Bean만 바꿔 주세요. 프로젝트의 파일을 모두 확인하지는 못해서, 이 패키지를 쓰는 "
        "파일이 더 있을 수 있습니다.")


def test_an_upgrade_that_stopped_has_its_own_korean():
    stopped = "업그레이드가 중간에 멈춰서, 파일은 업그레이드가 멈춘 상태 그대로 확인했습니다."
    none = _ko("Example", "stopped-none")
    assert none.endswith("`org.springframework.cache.ehcache`. " + stopped) and "모두 확인하지는 못해서" not in none
    assert _ko("Example", "stopped-found").endswith("이 패키지의 클래스로 만든 프로젝트의 Bean만 바꿔 주세요. " + stopped)
    assert _ko("Example", "stopped-and-cap").endswith(
        stopped + " 프로젝트의 파일을 모두 확인하지는 못해서, 이 패키지를 쓰는 파일이 있는지는 알 수 없습니다.")


def test_a_library_without_wording_and_a_line_of_another_shape():
    plain = kept_line(KeptLibrary(name="dbcp1", label="dbcp1"), "Example")
    assert tr_line("ko", plain) == "Example 프레임워크는 dbcp1 라이브러리를 씁니다. 그래서 이 라이브러리는 바꾸지 않고 그대로 둡니다."
    # a file list that does not have the shape the code writes stays English rather than half-translated
    odd = kept_line(LIB, "Example", CASES["xml"]).replace("Spring XML bean class, the application does not start: ",
                                                            "something else: ")
    assert tr_line("ko", odd) == odd


def test_both_renderers_put_the_line_beside_the_advisory_items():
    from sbmig.core.models import AdvisoryFinding
    line = kept_line(LIB, "Example", CASES["xml"])
    adv = AdvisoryFinding(advisory_id="commons-dbcp1", library="dbcp1", status="eol", policy="guide",
                          title="Commons DBCP 1.4 is EOL", followup="swap it", title_ko="Commons DBCP 1.4 지원 종료",
                          followup_ko="바꿔 주세요")
    r = _report(_use(DIRECT, name="Example"), manual_followups=["other follow-up line", line], advisories=[adv])
    ko = render_markdown(r, "ko")
    items = [x for x in ko.split("## 확인해 주세요", 1)[1].split("\n## ", 1)[0].splitlines() if re.match(r"^\d+\. ", x)]
    at = next(i for i, x in enumerate(items) if "캐시 관리자는" in x)
    assert "Commons DBCP" in items[at - 1] and at < next(i for i, x in enumerate(items) if "other follow-up" in x)
    assert sum("캐시 관리자는" in x for x in items) == 1
    from sbmig.report.handover import build_handover
    from .test_handover import as_is_profile
    fh = build_handover(as_is_profile(), None, r).from_here
    assert fh.index(line) == fh.index(next(x for x in fh if x.startswith("Commons DBCP"))) + 1
    assert fh.index(line) < fh.index("other follow-up line")


def test_both_renderers_show_the_line_once_where_follow_ups_go():
    line = kept_line(LIB, "Example", CASES["xml"])
    r = _report(_use(DIRECT, name="Example"), manual_followups=[line])
    ko = render_markdown(r, "ko")
    assert ko.count("캐시 관리자는") == 1 and "Spring XML에서 Bean 클래스로 쓴 파일" in ko and line not in ko
    assert "Ehcache 3" not in ko and "JCache" not in ko
    en = render_markdown(r, "en")
    assert line in en and "Replace EhCacheCacheManager" not in en
