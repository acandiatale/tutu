"""v2.1z-ef, the report side: a top pom left out because its folder holds only the pom (PM decisions U1–U3).

The hand-over lines and the aggregator reason read in Korean; the Korean guide names the pom once among the things to
know (the head of 「참고」), never as a numbered item of 「확인해 주세요」, also in a run that stopped; a conversion names
it in its own section (`ConversionInfo.pom_only`, en + ko); the flag has its help in both languages; a report without
a left-out pom renders as before."""
from __future__ import annotations

import json

from sbmig.analyze.pom_only import POM_ONLY_CONVERT_LINE, POM_ONLY_FLAG, POM_ONLY_LINE
from sbmig.core.models import ConversionInfo, RunReport
from sbmig.report import render_markdown
from sbmig.report.i18n import tr_line
from sbmig.report.markdown import flag_help

from .test_framework_conversion_report import info
from .test_framework_conversion_report import report as conv_report
from .test_handover import make_report
from .test_report_i18n import _wording_problems

POM = "APP/BATCH/pom.xml"
LINE = POM_ONLY_LINE.format(pom=POM)
CONVERT_LINE = POM_ONLY_CONVERT_LINE.format(pom=POM)
KO = ("`APP/BATCH/pom.xml`: 이 pom이 있는 폴더에는 pom 파일만 있어 빌드할 것이 없으므로 이번 실행에서 뺐습니다. "
      "파일은 그대로 두었습니다.")
KO_CONVERT = KO + " 만든 프로젝트에는 들어 있지 않습니다."
EN_CONVERT = "- Left out (holds only its pom): `APP/BATCH/pom.xml` — not in the generated project"
KO_SECTION = ("`APP/BATCH/pom.xml`: 이 pom이 있는 폴더에는 pom 파일만 있어 빌드할 것이 없으므로 이번 실행에서 뺐습니다. "
              "만든 프로젝트에는 들어 있지 않습니다.")


def _section(md: str, head: str) -> str:
    start = md.index(head)
    nxt = md.find("\n## ", start + len(head))
    return md[start:nxt if nxt >= 0 else len(md)]


def test_the_hand_over_lines_read_in_korean():
    assert tr_line("ko", LINE) == KO and tr_line("ko", CONVERT_LINE) == KO_CONVERT
    assert tr_line("en", LINE) == LINE
    for ko in (KO, KO_CONVERT):
        assert "폴더" in ko and f"`{POM}` 폴더" not in ko          # the value is a file: never called a folder
        assert not _wording_problems(ko), _wording_problems(ko)
    spaced = POM_ONLY_LINE.format(pom="APP/BATCH TOOL/pom.xml")
    assert tr_line("ko", spaced).startswith("`APP/BATCH TOOL/pom.xml`: ")


def test_the_flag_has_its_help_in_both_languages():
    en = flag_help(POM_ONLY_FLAG, "en")
    assert en == ("a top pom whose folder holds nothing but the pom was left out of this project without a root pom "
                  "(nothing to build); the file is left as it is")
    ko = flag_help(POM_ONLY_FLAG, "ko")
    assert ko == ("루트 pom이 없는 프로젝트에서 폴더에 pom 파일만 있는 최상위 pom은 빌드할 것이 없어 이번 실행에서 "
                  "뺐습니다. 파일은 그대로 두었습니다.")
    assert not _wording_problems(ko), _wording_problems(ko)


def test_the_guide_names_the_pom_once_among_the_things_to_know():
    r = make_report(flags=["tests-not-compiled", "aggregator-generated", POM_ONLY_FLAG],
                    manual_followups=["web.xml not migrated", LINE])
    md = render_markdown(r, "ko")
    assert md.count(KO) == 1
    ref = _section(md, "## 참고")
    assert ref.startswith(f"## 참고\n\n- {KO}\n\n<details>")
    assert KO not in _section(md, "## 확인해 주세요") and "APP/BATCH" not in _section(md, "## 확인해 주세요")
    en = render_markdown(r, "en")
    assert LINE in en                                    # the English Handover keeps the line as written


def test_a_stopped_run_keeps_the_stop_reason_first():
    r = make_report(flags=["tests-not-compiled", "aborted", POM_ONLY_FLAG],
                    manual_followups=[LINE, "run aborted: an example stop reason"])
    md = render_markdown(r, "ko")
    check = _section(md, "## 확인해 주세요")
    first = next(x for x in check.splitlines() if x.startswith("1. "))
    assert first.startswith("1. **실행 중단** — ")
    assert "APP/BATCH" not in check and _section(md, "## 참고").startswith(f"## 참고\n\n- {KO}\n")


def test_a_conversion_names_it_in_its_section_and_once_among_the_things_to_know():
    r = conv_report(info(names_from="top pom DEV/pom.xml", pom_only=[POM]),
                    manual_followups=["web.xml not migrated", CONVERT_LINE])
    en = render_markdown(r, "en")
    assert "- Names taken from: the top pom `DEV/pom.xml` (the project has no root pom)\n" + EN_CONVERT + "\n" in en
    ko = render_markdown(r, "ko")
    assert KO_SECTION in ko and ko.count(KO_CONVERT) == 1
    assert _section(ko, "## 참고").startswith(f"## 참고\n\n- {KO_CONVERT}\n")
    assert "APP/BATCH" not in _section(ko, "## 확인해 주세요")
    assert not _wording_problems(KO_SECTION)


def test_the_field_is_additive():
    old = info(names_from="top pom DEV/pom.xml").model_dump(mode="json")
    old.pop("pom_only")
    assert ConversionInfo.model_validate(old).pom_only == []
    r = conv_report(info(names_from="top pom DEV/pom.xml"))
    again = RunReport.model_validate_json(json.dumps(json.loads(r.model_dump_json()) | {
        "conversion": {k: v for k, v in json.loads(r.model_dump_json())["conversion"].items() if k != "pom_only"}}))
    for lang in ("en", "ko"):
        assert render_markdown(again, lang) == render_markdown(r, lang)
        assert "Left out (holds only its pom)" not in render_markdown(r, lang) and "pom 파일만" not in render_markdown(
            r, lang)


def test_the_conversion_section_writes_one_line_per_left_out_pom():
    two = ["APP/BATCH/pom.xml", "APP/TOOLS/pom.xml"]
    r = conv_report(info(names_from="top pom DEV/pom.xml", pom_only=two),
                    manual_followups=["web.xml not migrated", *(POM_ONLY_CONVERT_LINE.format(pom=p) for p in two)])
    ko = render_markdown(r, "ko")
    for p in two:
        line = (f"- `{p}`: 이 pom이 있는 폴더에는 pom 파일만 있어 빌드할 것이 없으므로 이번 실행에서 뺐습니다. "
                "만든 프로젝트에는 들어 있지 않습니다.")
        assert ko.count(line) == 1, line
    assert "`APP/BATCH/pom.xml`, `APP/TOOLS/pom.xml`" not in ko
    head = ko[ko.index("## Example"):ko.index("## 참고")]
    assert head.count("이 pom이 있는 폴더에는") == 2
    assert _section(ko, "## 참고").count("이 pom이 있는 폴더에는") == 2
    en = render_markdown(r, "en")
    assert "- Left out (holds only its pom): `APP/BATCH/pom.xml`, `APP/TOOLS/pom.xml` — not in the generated project" in en
