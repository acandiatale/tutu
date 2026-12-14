"""Both reports name the locations the bean step could not resolve (contract v2.1z-ea part 2): the English line keeps
its count sentence and adds the names, the Korean section of an applied step gets 「찾지 못한 XML 위치」; at most 10
names, then the count of the rest (recorded names past ten plus `unresolved_unnamed`, never `unresolved` minus the
names). A record without names (an older run, or every location only counted) gives the count sentence alone in
English and the Korean paragraph without a list."""
from __future__ import annotations

import pytest

from sbmig.report import beanjava as bj
from sbmig.report import render_markdown

from .test_bean_java_report import HANDOVER_LINE, info, report, rows_applied, section
from .test_report_i18n import _wording_problems

COUNT_SENTENCE = ("location (a pattern, a placeholder, a location that is not written as a plain string, or a file "
                  "that is not in the folders the step reads) could not be resolved: not opened, not edited.")
KO_PARAGRAPH = ("애플리케이션 클래스나 XML 파일이 불러오는 위치 가운데 {n}개는 파일을 찾지 못해서 열어 보지 않았고 고치지도 "
                "않았습니다. 와일드카드나 속성 값(`${{...}}`)을 쓴 위치, 문자열로 직접 적지 않은 위치, XML을 찾는 폴더에 파일이 "
                "없는 위치가 여기에 해당합니다. "
                "이 위치에 있는 빈 정의는 Java 설정으로 옮기지 않았으니 예전처럼 동작하는지 확인해 주세요.")
KO_HEAD = "### 찾지 못한 XML 위치"


def applied(**kw):
    return report(info(**kw), [HANDOVER_LINE], [bj.FLAG_APPLIED])


def test_one_location_is_named_in_both_reports():
    r = applied(unresolved=1, unresolved_locations=["classpath:context-extra.xml"])
    en = section(render_markdown(r, "en"), f"## {bj.TITLE_EN}")
    assert f"1 {COUNT_SENTENCE} Locations: `classpath:context-extra.xml`." in en
    ko = section(render_markdown(r, "ko"), f"## {bj.TITLE_KO}")
    part = ko[ko.index(KO_HEAD):]
    assert part.splitlines()[:5] == [KO_HEAD, "", KO_PARAGRAPH.format(n=1), "", "- `classpath:context-extra.xml`"]
    assert not _wording_problems(part.splitlines()[2])


def test_one_location_that_failed_twice_has_one_name_and_no_tail():
    # the reviewer's case: one missing location imported by two XML files
    r = applied(unresolved=2, unresolved_locations=["classpath:gone.xml"], unresolved_unnamed=0)
    en = section(render_markdown(r, "en"), f"## {bj.TITLE_EN}")
    assert f"2 locations {COUNT_SENTENCE[len('location '):]} Locations: `classpath:gone.xml`.\n" in en
    ko = render_markdown(r, "ko")
    part = ko[ko.index(KO_HEAD):]
    assert "- `classpath:gone.xml`\n\n" in part and "그 밖에" not in part


def test_at_most_ten_names_then_the_count_of_the_rest():
    names = [f"classpath:gone-{i}.xml" for i in range(16)]
    r = applied(unresolved=16, unresolved_locations=names)
    en = section(render_markdown(r, "en"), f"## {bj.TITLE_EN}")
    line = next(x for x in en.splitlines() if COUNT_SENTENCE[len("location "):] in x)
    assert line.startswith("16 locations (")
    assert line.endswith(", `classpath:gone-9.xml` and 6 more.")
    assert "gone-10" not in line
    ko = render_markdown(r, "ko")
    part = ko[ko.index(KO_HEAD):]
    assert "- `classpath:gone-9.xml`\n- 그 밖에 6개가 더 있습니다." in part and "gone-10" not in part


def test_locations_not_recorded_are_counted_at_the_end_of_both_lists():
    r = applied(unresolved=3, unresolved_locations=["classpath:context-extra.xml"], unresolved_unnamed=2)
    en = section(render_markdown(r, "en"), f"## {bj.TITLE_EN}")
    assert "3 locations (" in en and "Locations: `classpath:context-extra.xml` and 2 more." in en
    ko = render_markdown(r, "ko")
    assert "- `classpath:context-extra.xml`\n- 그 밖에 2개가 더 있습니다." in ko[ko.index(KO_HEAD):]


@pytest.mark.parametrize("kw", [{}, {"unresolved_locations": [], "unresolved_unnamed": 2}])
def test_no_name_gives_the_count_sentence_alone_and_the_korean_paragraph_without_a_list(kw):
    r = applied(unresolved=2, **kw)                 # an older record without the keys, or every location counted
    en = section(render_markdown(r, "en"), f"## {bj.TITLE_EN}")
    assert f"\n2 locations {COUNT_SENTENCE[len('location '):]}\n" in en and "Locations:" not in en and " more" not in en
    ko = render_markdown(r, "ko")
    part = section(ko, f"## {bj.TITLE_KO}")
    part = part[part.index(KO_HEAD):]
    assert part.rstrip("\n").splitlines() == [KO_HEAD, "", KO_PARAGRAPH.format(n=2)]
    assert "그 밖에" not in part and "이름을 적지" not in part


def test_no_unresolved_location_adds_nothing():
    for lang, title in (("en", bj.TITLE_EN), ("ko", bj.TITLE_KO)):
        text = render_markdown(applied(unresolved=0, unresolved_locations=[]), lang)
        assert COUNT_SENTENCE not in text and KO_HEAD not in text, lang
    assert render_markdown(applied(unresolved=0), "ko") == \
        render_markdown(applied(unresolved=0, unresolved_locations=[]), "ko")


def test_a_step_that_moved_nothing_keeps_its_one_korean_line():
    rows = [{**x, "state": "unchanged", "why": "rolled-back", "xml_state": "kept", "java": [], "beans_java": []}
            for x in rows_applied()]
    r = report(info("not-applied", "build-failed", rows=rows, unresolved=1,
                    unresolved_locations=["classpath:context-extra.xml"]))
    ko = render_markdown(r, "ko")
    sec = section(ko, f"## {bj.TITLE_KO_NOT_MOVED}\n")
    assert len([x for x in sec.splitlines()[1:] if x.strip()]) == 1 and KO_HEAD not in ko
    assert "Locations: `classpath:context-extra.xml`." in render_markdown(r, "en")


def test_a_name_is_inert_text():
    r = applied(unresolved=1, unresolved_locations=["classpath:`x`|<b>.xml\n## heading"])
    for lang in ("en", "ko"):
        text = render_markdown(r, lang)
        assert "\n## heading" not in text, lang
