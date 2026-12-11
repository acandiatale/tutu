"""A taken class whose framework members could not all be shown to the LLM gets one more line in both reports
(docs/INTERFACES.md "v2.1z-dw" part 5). No line when the list is empty or absent; labels come from an uploaded jar
and go through the report's code-safe formatter."""
from __future__ import annotations

import pytest

from .test_convert_port_report import COUNTS, LEFT, PORTED, en_part, ko_part, port_record, port_report
from .test_report_i18n import _wording_problems

EN = "  - framework members whose content sbmig could not show to the LLM (their behaviour may be guessed): "
KO = "  - 내용을 LLM에 보여 주지 못한 프레임워크 멤버: "
KO_END = ". 이 부분은 추측으로 옮겼을 수 있습니다. 원본과 꼭 비교해 주세요."


def _report(*rows):
    return port_report(port_record("applied", ported=list(rows), left=LEFT, counts=COUNTS, port_commit="9f8e7d6c5b4a"))


def _line(out: str, prefix: str) -> str:
    [line] = [x for x in out.splitlines() if x.startswith(prefix)]
    return line


@pytest.mark.parametrize("lang", ["ko", "en"])
@pytest.mark.parametrize("value", [None, [], "", [""]])
def test_no_line_without_labels(lang, value):
    row = dict(PORTED[0])
    if value is not None:
        row["members_not_shown"] = value
    part = ko_part if lang == "ko" else en_part
    assert part(_report(row)) == part(_report(dict(PORTED[0])))
    assert "프레임워크 멤버" not in part(_report(row)) and "framework members" not in part(_report(row))


def test_the_line_comes_right_after_the_assumptions_in_both_languages():
    row = {**PORTED[0], "members_not_shown": ["FwText.split", "FwParamUtil.<clinit>"]}
    en = en_part(_report(row)).splitlines()
    at = en.index(EN + "`FwText.split`, `FwParamUtil.<clinit>`")
    assert en[at - 1].startswith("    - ") and "Session attribute names" in en[at - 1]
    ko = ko_part(_report(row)).splitlines()
    at = ko.index(KO + "`FwText.split`, `FwParamUtil.<clinit>`" + KO_END)
    assert "Session attribute names" in ko[at - 1]


def test_a_class_without_assumptions_gets_the_line_after_the_none_line():
    row = {**PORTED[2], "members_not_shown": ["FwDate.parse"]}
    en = en_part(_report(row)).splitlines()
    assert en[en.index("  - assumptions: none stated by the LLM") + 1] == EN + "`FwDate.parse`"
    ko = ko_part(_report(row)).splitlines()
    assert ko[ko.index("  - LLM이 밝힌 가정: 없음") + 1] == KO + "`FwDate.parse`" + KO_END


def test_at_most_ten_labels_then_the_rest_as_a_count():
    labels = [f"FwText.m{i:02d}" for i in range(13)]
    row = {**PORTED[1], "members_not_shown": labels}
    shown = ", ".join(f"`{x}`" for x in labels[:10])
    assert _line(en_part(_report(row)), EN) == EN + shown + " (+3 more)"
    assert _line(ko_part(_report(row)), KO) == KO + shown + " 외 3개" + KO_END


def test_exactly_ten_labels_have_no_count():
    labels = [f"FwText.m{i}" for i in range(10)]
    row = {**PORTED[1], "members_not_shown": labels}
    assert "more" not in _line(en_part(_report(row)), EN)
    assert "외" not in _line(ko_part(_report(row)), KO)


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_hostile_labels_stay_inside_one_code_span(lang):
    hostile = "Fw`x.<script>alert(1)</script>\n# head [l](http://e)"
    row = {**PORTED[0], "members_not_shown": [hostile]}
    out = ko_part(_report(row)) if lang == "ko" else en_part(_report(row))
    line = _line(out, KO if lang == "ko" else EN)
    assert "`Fwx.<script>alert(1)</script> # head [l](http://e)`" in line
    assert "\n# head" not in out and line.count("`") == 2


def test_the_korean_line_reads_as_a_polite_sentence():
    row = {**PORTED[0], "members_not_shown": ["FwText.split"]}
    line = _line(ko_part(_report(row)), KO)
    assert _wording_problems(line) == []


def test_a_row_of_another_how_also_gets_the_line_when_it_has_labels():
    row = {**PORTED[4], "members_not_shown": ["FwJob.run"]}
    assert _line(en_part(_report(row)), EN) == EN + "`FwJob.run`"
