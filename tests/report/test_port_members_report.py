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


# ---------------------------------------------------------------- v2.1z-dx: nothing of the framework was read
import json  # noqa: E402
from pathlib import Path  # noqa: E402

from sbmig.report import guide_ko  # noqa: E402
from sbmig.report import markdown as md  # noqa: E402

from .test_convert_port_report import applied_report  # noqa: E402

GOLDEN = Path(__file__).parent / "golden"
EN_UNREAD = ("- sbmig could not read the framework's class files ({why}): the LLM was shown neither the signatures "
             "nor the contents of the framework's members and rewrote from the source alone")
KO_UNREAD = ("- 프레임워크 jar를 읽지 못해 프레임워크 클래스의 시그니처와 내용을 LLM에 보여 주지 못했습니다. LLM은 원본 소스만 "
             "보고 옮겨 썼습니다. 다시 작성한 클래스가 있다면 프레임워크가 해 주던 일을 추측으로 옮겼을 수 있으니 원본과 꼭 "
             "비교해 주세요.")


def _unread(r, value):
    # object.__setattr__ also lets a test put a value the model would never hold (None, a number)
    object.__setattr__(r.conversion, "port_facts_unread", value)
    return r


@pytest.mark.parametrize("value,why", [("no-jar", "no framework jar on disk"),
                                       ("no-javap", "no javap found for the build's JDK")])
def test_the_unread_line_heads_the_port_section_in_both_languages(value, why):
    en = en_part(_unread(applied_report(), value)).splitlines()
    assert en[2] == EN_UNREAD.format(why=why) and en[3] == ""
    assert en[:2] == [f"### {md.PORT_TITLE}", ""]
    ko = ko_part(_unread(applied_report(), value)).splitlines()
    assert ko[2] == KO_UNREAD and ko[3] == ""
    assert ko[:2] == [f"### {guide_ko.PORT_TITLE_KO}", ""]


@pytest.mark.parametrize("value", ["no-jar", "no-javap"])
def test_the_unread_line_only_adds_two_lines(value):
    for part in (en_part, ko_part):
        before = part(applied_report()).splitlines()
        after = part(_unread(applied_report(), value)).splitlines()
        assert after[:2] + after[4:] == before


@pytest.mark.parametrize("value", ["", None, "odd", 3])
def test_without_a_known_value_both_reports_are_the_goldens(value):
    r = applied_report()
    if value is not None:
        _unread(r, value)
    assert en_part(r) == (GOLDEN / "convert_port_en.md").read_text(encoding="utf-8")
    assert ko_part(r) == (GOLDEN / "convert_port_ko.md").read_text(encoding="utf-8")


def _without_classes(status):
    if status == "nothing":
        rec = port_record("nothing", left=LEFT, counts={**COUNTS, "ported": 0})
    else:
        left = [{"name": "com.example.shop.web.OrderInterceptor", "why": "rolled-back", "note": ""}]
        rec = port_record("rolled-back", "build-failed", left=left, counts={**COUNTS, "ported": 0, "unlocked": 0})
    return port_report(rec)


@pytest.mark.parametrize("status", ["nothing", "rolled-back"])
def test_the_english_unread_line_holds_when_no_class_was_kept(status):
    for value, why in (("no-jar", "no framework jar on disk"), ("no-javap", "no javap found for the build's JDK")):
        out = en_part(_unread(_without_classes(status), value))
        assert EN_UNREAD.format(why=why) in out.splitlines()
        assert "below" not in out


@pytest.mark.parametrize("status", ["nothing", "rolled-back"])
def test_the_korean_unread_line_holds_when_no_class_was_kept(status):
    for value in ("no-jar", "no-javap"):
        out = ko_part(_unread(_without_classes(status), value))
        assert KO_UNREAD in out.splitlines()
        assert "아래 클래스" not in out


def test_the_korean_unread_line_reads_as_a_polite_sentence_without_a_setting_or_a_path():
    assert guide_ko.PORT_FACTS_UNREAD_KO == KO_UNREAD
    assert _wording_problems(KO_UNREAD) == []
    assert "convert." not in KO_UNREAD and "/" not in KO_UNREAD and "javap" not in KO_UNREAD


def test_a_report_json_written_before_the_field_renders_exactly_as_before():
    from sbmig.core.models import RunReport
    r = applied_report()
    data = json.loads(r.model_dump_json())
    data["conversion"].pop("port_facts_unread")
    old = RunReport.model_validate(data)
    assert old.conversion.port_facts_unread == ""
    assert en_part(old) == (GOLDEN / "convert_port_en.md").read_text(encoding="utf-8")
    assert ko_part(old) == (GOLDEN / "convert_port_ko.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("value", ["no-jar", "no-javap"])
def test_the_model_field_round_trips_through_report_json(value):
    from sbmig.core.models import RunReport
    r = applied_report()
    r.conversion.port_facts_unread = value
    back = RunReport.model_validate(json.loads(r.model_dump_json()))
    assert back.conversion.port_facts_unread == value and en_part(back) == en_part(r)
