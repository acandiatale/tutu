"""Both reports tell what the LLM rewrite of the framework classes did, from the record only (`ConversionInfo.port_*`,
`ported`, `port_left`; docs/INTERFACES.md "v2.1z-dp" part 5): the Korean guide's 「프레임워크를 쓰던 클래스를 옮겨 쓴
결과」 and the English "Classes rewritten from the framework", both right after the carry sections. A record without a
port status renders exactly as before. The LLM's text is data and must stay inert in both renderers."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.fwconvert import carry
from sbmig.report import guide_ko, render_markdown
from sbmig.report import markdown as md
from sbmig.report.i18n import tr, tr_line
from sbmig.report.result_line import ATTENTION_FLAGS

from .test_convert_carry_report import CARRIED, IMPORTS, LIBS, carry_report, left_rows, record
from .test_framework_conversion_report import TITLE, section
from .test_report_i18n import _wording_problems

GOLDEN = Path(__file__).parent / "golden"
SHA = "0a1b2c3d4e5f"
B = "shopApp-boot/src/main/java/com/example/shop"
APPLIED_LINE = ("framework conversion: 3 class(es) that used the framework were rewritten by the LLM and 2 more were "
                "brought into shopApp-boot; the application was not started: check each class listed under \"Classes "
                "rewritten from the framework\"")
APPLIED_LINE_NONE_MORE = APPLIED_LINE.replace("and 2 more", "and 0 more")
UNCONFIRMED_LINE = (f"framework conversion: the tree could not be put back to commit {SHA} after the LLM rewrite of the "
                    "framework classes was rolled back; no build confirmed the delivered tree: compare it with that "
                    "commit")

PORTED = [
    {"name": "com.example.shop.web.OrderInterceptor", "file": f"{B}/web/OrderInterceptor.java", "how": "ported",
     "helpers": [f"{B}/web/OrderContext.java", f"{B}/web/OrderHeaders.java"],
     "assumptions": ["The framework called preHandle before every order request; the rewrite keeps the same check.",
                     "Session attribute names are the ones the framework used."],
     "registration": "The framework registered this class as a request interceptor; nothing registers it now.",
     "beans": ["orderInterceptor"]},
    {"name": "com.example.shop.service.PriceService", "file": f"{B}/service/PriceService.java", "how": "ported",
     "helpers": [], "assumptions": ["Rounding is half-up, as the framework's money helper did."], "registration": "",
     "beans": ["priceService", "priceCache"]},
    {"name": "com.example.shop.util.FwDateUtil", "file": f"{B}/util/FwDateUtil.java", "how": "ported", "helpers": [],
     "assumptions": [], "registration": "", "beans": []},
    {"name": "com.example.shop.web.FwAwareReporter", "file": f"{B}/web/FwAwareReporter.java", "how": "unchanged",
     "helpers": [], "assumptions": [], "registration": "", "beans": ["fwAwareReporter"]},
    {"name": "com.example.shop.batch.ReportJob", "file": f"{B}/batch/ReportJob.java", "how": "adapted", "helpers": [],
     "assumptions": [], "registration": "", "beans": []},
]
LEFT = [
    {"name": "com.example.shop.web.FwSessionFilter", "why": "blocked",
     "note": "The class depends on the framework's transaction context, which has no equivalent without it."},
    {"name": "com.example.shop.web.SessionAudit", "why": "needs-left-class",
     "note": "com.example.shop.web.FwSessionFilter"},
    {"name": "com.example.shop.web.SessionReport", "why": "needs-left-class",
     "note": "com.example.shop.web.FwSessionFilter"},
    {"name": "com.example.shop.legacy.HugeScreen", "why": "not-asked-size", "note": ""},
    {"name": "com.example.shop.service.TaxService", "why": "build-failed", "note": ""},
]
COUNTS = {"candidates": 8, "asked": 7, "ported": 3, "unlocked": 2, "left": 5, "builds": 2, "llm_calls": 9, "beans": 4,
          "context_files": 1, "helpers": 2, "renamed": 0, "adapted": 1}
# CARRIED["classes"] is 17: 17 - 3 ported - 2 helpers - 0 renamed - 1 adapted = 11 as written
WRITTEN = 11


INCOMPLETE_LINE = (f"framework conversion: the record of the LLM rewrite of the framework classes is incomplete (it "
                   f"could not be written in full); the rewritten classes are in commit {SHA}: check them against that "
                   "commit")


def handover_lines() -> list[str]:
    """The English hand-over lines of the port step (also fed to tests/report/test_restructure_lines_ko.py)."""
    return [APPLIED_LINE, UNCONFIRMED_LINE, INCOMPLETE_LINE]


def port_record(status: str, reason: str = "", ported=(), left=(), counts=None, **kw) -> dict:
    rec = record(left_rows(), CARRIED, LIBS, IMPORTS)
    rec.update(port_status=status, port_reason=reason, port=dict(counts or {}), ported=[dict(x) for x in ported],
               ported_total=len(ported), port_left=[dict(x) for x in left], port_left_total=len(left), **kw)
    return rec


def applied(**kw) -> dict:
    return port_record("applied", ported=PORTED, left=LEFT, counts=COUNTS, port_commit="9f8e7d6c5b4a", **kw)


def rolled_back() -> dict:
    left = [{"name": x["name"], "why": "rolled-back", "note": ""} for x in PORTED[:3]] + [LEFT[3]]
    return port_record("rolled-back", "build-failed", left=left, counts={**COUNTS, "ported": 0, "unlocked": 0})


def skipped(reason: str = "no-llm") -> dict:
    return port_record("skipped", reason)


def unconfirmed() -> dict:
    return port_record("unconfirmed", "rollback-failed",
                       left=[{"name": x["name"], "why": "rolled-back", "note": ""} for x in PORTED[:3]])


def port_report(rec: dict, follow=(), flags=()):
    r = carry_report(rec)
    r.manual_followups = list(follow) + list(r.manual_followups)
    r.flags = list(r.flags) + list(flags)
    return r


def applied_report():
    return port_report(applied(), [APPLIED_LINE], ["own-code-ported"])


def unconfirmed_report():
    return port_report(unconfirmed(), [UNCONFIRMED_LINE], ["convert-port-unconfirmed"])


def ko_part(r) -> str:
    out = section(render_markdown(r, "ko"), TITLE)
    start = out.index(f"### {guide_ko.PORT_TITLE_KO}")
    end = out.find("\n### ", start + 5)
    return out[start:end + 1 if end >= 0 else len(out)]


def en_part(r) -> str:
    out = section(render_markdown(r, "en"), "## Framework conversion")
    start = out.index(f"### {md.PORT_TITLE}")
    end = out.find("\n### ", start + 5)
    return out[start:end + 1 if end >= 0 else len(out)]


# ------------------------------------------------------------------------------------------- tables
def test_every_reason_and_why_has_both_languages():
    whys = ("blocked", "no-answer", "invalid-answer", "still-uses-framework", "bean-mismatch", "needs-left-class",
            "build-failed", "collision", "not-asked-cap", "not-asked-size", "not-asked-unreadable", "not-asked-masked",
            "not-asked-budget",
            "not-asked-time", "rolled-back")
    reasons = ("no-llm", "no-view", "view-differs", "layout-changed", "tree-dirty", "recarry-failed",
               "build-not-passed", "stopped", "time-budget", "build-failed", "build-unclear", "apply-failed", "commit-failed",
               "rollback-failed")
    assert set(md.PORT_LEFT_WHY_EN) == set(whys) == set(guide_ko.PORT_LEFT_WHY_KO)
    assert set(md.PORT_REASON_EN) == set(reasons) == set(guide_ko.PORT_REASON_KO)
    bad = {k: p for k, (t, s) in guide_ko.PORT_LEFT_WHY_KO.items() if (p := _wording_problems(f"{t}. {s}"))}
    assert not bad, bad


def test_the_two_new_carry_reasons_have_texts_in_both_renderers():
    for key in ("class:port-failed", "bean:not-restored"):
        assert key in md.CARRY_WHY_EN and key in guide_ko.CARRY_WHY_KO
        title, sentence, label = guide_ko.CARRY_WHY_KO[key]
        assert not _wording_problems(f"{title}. {sentence} {label}")
    rows = left_rows() + [carry.LeftRow("class", "com.example.x.Unlocked", "port-failed", file="src/Unlocked.java"),
                          carry.LeftRow("bean", "unlockedBean", "not-restored", cls="com.example.x.Unlocked",
                                        file="src/main/resources/applicationContext.xml")]
    r = carry_report(record(rows, CARRIED))
    ko = render_markdown(r, "ko")
    assert "**옮길 수 있게 됐지만 빌드를 통과하지 못한 클래스 (1건)**" in ko
    assert "**클래스는 넣었지만 다시 넣지 못한 Bean 정의 (1건)**" in ko and "`unlockedBean`" in ko
    en = render_markdown(r, "en")
    assert "- `class:port-failed` (1): became carriable" in en and "- `bean:not-restored` (1): its class" in en


# ------------------------------------------------------------------------------------------- no record
@pytest.mark.parametrize("lang", ["ko", "en"])
def test_no_section_without_a_port_status(lang):
    r = carry_report()
    out = render_markdown(r, lang)
    assert guide_ko.PORT_TITLE_KO not in out and md.PORT_TITLE not in out
    assert md.port_lines(r) == [] and guide_ko.port_lines(r) == []


# ------------------------------------------------------------------------------------------- applied
def test_applied_korean_lists_every_class_with_what_to_check():
    ko = ko_part(applied_report())
    assert ko.startswith(f"### {guide_ko.PORT_TITLE_KO}\n")
    assert ("결과 프로젝트에 넣지 못했던 클래스 8개 가운데 3개를 LLM이 프레임워크 없이 다시 작성해 넣었습니다. 이와 함께 "
            "옮길 수 있게 된 클래스 2개도 넣었습니다. 이 클래스들의 Bean 정의 4개도 다시 넣었습니다.") in ko
    assert "**애플리케이션은 시작해 보지 않았습니다.**" in ko and "**동작 확인 필요**" in ko
    for row in PORTED:
        assert f"- `{row['name']}`" in ko and f"결과 파일: `{row['file']}`" in ko
    assert "  - 함께 만든 파일: `shopApp-boot/src/main/java/com/example/shop/web/OrderContext.java`" in ko
    assert "  - 다시 넣은 Bean: `priceService`, `priceCache`" in ko
    assert "  - **직접 등록 필요**: 옛 프레임워크가 직접 호출하던 클래스입니다." in ko
    assert "    - Rounding is half-up, as the framework's money helper did." in ko
    assert "  - 넣은 방법: 원본 그대로 옮겼습니다." in ko
    assert ("  - 넣은 방법: 결과에 넣은 뒤 컴파일 오류가 나서 LLM이 컴파일되도록 고쳤습니다. LLM이 손댄 클래스이니 동작도 "
            "확인해 주세요.") in ko
    assert "다시 작성하지 않고" not in ko
    assert "옛 프레임워크를 직접 쓰지는 않았지만, 결과에 없던 클래스를 쓰고 있어서 함께 남았던 클래스입니다." in ko
    assert "  - LLM이 밝힌 가정: 없음" in ko
    assert "**LLM이 옮겨 쓸 수 없다고 답한 클래스 (1개)**" in ko
    assert "(먼저 옮겨야 하는 클래스: `com.example.shop.web.FwSessionFilter`)" in ko
    assert "(LLM이 밝힌 이유: The class depends on" in ko
    assert "결과 프로젝트에 넣지 않은 클래스는 5개입니다." in ko
    assert not _wording_problems(ko)


def test_applied_english_names_codes_counts_and_rows():
    en = en_part(applied_report())
    assert ("`convert.port`: the LLM rewrote 3 of the 8 classes left for using the framework (7 asked, 9 LLM calls) "
            "and 2 more classes came into `shopApp-boot` with them; 4 bean definitions were put back") in en
    assert "commit `9f8e7d6c5b4a`" in en and "**The application was not started.**" in en
    assert "Rewritten by the LLM (3 in this report):" in en and "classes that did not use the framework themselves but were left out with the classes above" in en
    assert "without a rewrite" not in en
    assert f"- `com.example.shop.web.FwAwareReporter`: `{B}/web/FwAwareReporter.java`, as it was" in en
    assert ", edited by the LLM because it did not compile once it came in: check its behaviour too" in en
    assert "  - beans put back: `priceService`, `priceCache`" in en
    assert "  - assumptions (the LLM's own statements, not checked by sbmig):" in en
    assert "- `needs-left-class` (2): refers to a class that was not ported" in en
    assert "  - `com.example.shop.web.SessionAudit`: needs `com.example.shop.web.FwSessionFilter`" in en


@pytest.mark.parametrize("k", [1, 2])
def test_english_counts_agree_with_their_nouns(k):
    counts = {key: k for key in COUNTS}
    en = en_part(port_report(port_record("applied", ported=PORTED[:1], counts=counts)))
    lead = en.split("\n")[2]
    if k == 1:
        assert ("the LLM rewrote 1 of the 1 class left for using the framework (1 asked, 1 LLM call) and 1 more class "
                "came into `shopApp-boot` with them; 1 bean definition was put back (1 bean file written)") in lead
        assert "(1 port build)" in lead
    else:
        assert ("the LLM rewrote 2 of the 2 classes left for using the framework (2 asked, 2 LLM calls) and 2 more "
                "classes came into `shopApp-boot` with them; 2 bean definitions were put back (2 bean files "
                "written)") in lead
        assert "(2 port builds)" in lead


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_beans_are_said_put_back_only_from_a_rows_beans(lang):
    out = ko_part(applied_report()) if lang == "ko" else en_part(applied_report())
    word = "다시 넣은 Bean" if lang == "ko" else "beans put back"
    lines = [x for x in out.splitlines() if word in x and x.startswith("  - ")]
    assert len(lines) == sum(1 for x in PORTED if x["beans"])


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_capped_list_says_how_many_it_shows(lang):
    rec = applied()
    rec["ported_total"], rec["port_left_total"] = 40, 12
    out = ko_part(port_report(rec)) if lang == "ko" else en_part(port_report(rec))
    if lang == "ko":
        assert "이번에 결과에 넣은 클래스 40개 가운데 5개만 적었습니다." in out and not _wording_problems(out)
        assert "결과 프로젝트에 넣지 않은 클래스는 12개입니다." in out and "보고서에는 5개만 적었습니다." in out
    else:
        assert "Showing 5 of the 40 classes brought in" in out and "Not ported (12, 5 in this report)" in out
        assert "- (+7 more, in the `port` key of `convert/carry.json`)" in out


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_not_restored_beans_are_pointed_at(lang):
    rows = left_rows() + [carry.LeftRow("bean", "fwAwareReporter", "not-restored", cls=PORTED[3]["name"],
                                        file="src/main/resources/applicationContext.xml")]
    rec = record(rows, CARRIED, LIBS, IMPORTS)
    rec.update({k: v for k, v in applied().items() if k.startswith("port") or k.startswith("ported")})
    out = ko_part(port_report(rec)) if lang == "ko" else en_part(port_report(rec))
    if lang == "ko":
        assert "Bean 정의 1개는 클래스는 결과에 들어왔지만" in out
    else:
        assert "1 bean definition of classes now in the result was not put back" in out


# ------------------------------------------------------------------------------------------- other statuses
def test_rolled_back_reads_as_the_conversion_without_those_classes():
    ko = ko_part(port_report(rolled_back()))
    assert ko.count("\n") > 3
    assert ("다시 작성한 클래스를 넣은 빌드가 세 번째에도 통과하지 못했거나 빌드를 실행할 수 없어서 LLM이 다시 작성한 클래스는 "
            "결과에 남기지 않았습니다. 사내 "
            "규정 전환은 끝났고") in ko
    assert "**다시 작성했지만 결과에 남기지 않은 클래스 (3개)**" in ko and "**파일이 커서 맡기지 않은 클래스 (1개)**" in ko
    assert "실패" not in ko and "미완료" not in ko and "동작 확인 필요" not in ko
    assert not _wording_problems(ko)
    en = en_part(port_report(rolled_back()))
    assert "`convert.port` status `rolled-back`, reason `build-failed`: none of the rewritten classes was kept" in en


@pytest.mark.parametrize("reason", sorted(md.PORT_REASON_EN) + ["new-code"])
def test_every_skip_reason_reads_in_both_languages(reason):
    r = port_report(skipped(reason))
    ko = ko_part(r)
    assert "다시 작성하지 않았습니다." in ko and "실패" not in ko.replace("성공하지 않아서", "")
    assert not _wording_problems(ko)
    if reason in guide_ko.PORT_REASON_KO:
        assert guide_ko.PORT_REASON_KO[reason] in ko
    else:
        assert "`new-code`" in ko
    en = en_part(r)
    assert md.PORT_REASON_EN.get(reason, "reason `new-code`") in en


def test_skipped_no_llm_names_no_setting():
    ko = ko_part(port_report(skipped()))
    assert ko.startswith(f"### {guide_ko.PORT_TITLE_KO}\n\n이번 실행에서는 LLM을 쓸 수 없어서 옛 프레임워크를 쓰던 클래스를")
    for word in ("convert.", "port_max", "carry.json", "asis", "max_llm_calls"):
        assert word not in ko


def test_nothing_says_no_class_could_be_rewritten():
    rec = port_record("nothing", left=LEFT, counts={**COUNTS, "ported": 0})
    ko = ko_part(port_report(rec))
    assert "LLM에 클래스 7개를 맡겼지만 결과에 넣을 수 있게 다시 작성된 클래스가 없었습니다." in ko
    en = en_part(port_report(rec))
    assert "no class could be rewritten and brought into the result" in en


def test_unconfirmed_heads_the_check_list_and_names_the_commit():
    r = unconfirmed_report()
    ko = render_markdown(r, "ko")
    checks = ko[ko.index("## 확인해 주세요"):]
    first = next(x for x in checks.splitlines() if x.startswith("1. "))
    assert first.startswith(f"1. **{guide_ko.UNCONFIRMED_LEAD}** — 최종 빌드가 성공한 뒤 옛 프레임워크를 쓰던 클래스를")
    assert f"커밋 `{SHA}`에 있습니다" in first
    # 같은 내용의 인계 줄은 한 번만 말한다
    assert checks.count(SHA) == 1
    part = ko_part(r)
    assert "이번 실행은 성공이 아닙니다." in part and f"커밋 `{SHA}`에 있습니다" in part
    assert "결과 프로젝트에 넣지 않은" not in part and "되돌리려던 클래스와 옮겨 쓰지 못한 클래스는 3개입니다." in part
    assert "may still hold part of the rewrite" in en_part(r)
    en = en_part(r)
    assert "flag `convert-port-unconfirmed`" in en


# ------------------------------------------------------------------------------------------- hostile LLM text
HOSTILE = "a|b`c <script>alert(1)</script>\n# head\n- item\n> quote [x](http://e) **b** ![i](j)"


@pytest.mark.parametrize("lang", ["ko", "en"])
@pytest.mark.parametrize("field", ["assumptions", "registration", "note", "name"])
def test_llm_text_stays_inert(lang, field):
    ported = [dict(PORTED[0])]
    left = [dict(LEFT[0])]
    if field == "assumptions":
        ported[0]["assumptions"] = [HOSTILE, "# " + HOSTILE, "- " + HOSTILE, "> " + HOSTILE, "1. x"]
    elif field == "registration":
        ported[0]["registration"] = "- " + HOSTILE
    elif field == "note":
        left[0]["note"] = "> " + HOSTILE
    else:
        ported[0]["name"] = HOSTILE
        left[0]["name"] = HOSTILE
    rec = port_record("applied", ported=ported, left=left, counts=COUNTS)
    out = ko_part(port_report(rec)) if lang == "ko" else en_part(port_report(rec))
    assert "<script>" not in out.replace("`", "") or "`a|bc <script>" in out     # only inside a code span
    for line in out.splitlines():
        body = line.lstrip()
        assert not body.startswith(("#", ">")) or body.startswith("### "), line
        # 목록 표시 뒤에 오는 것은 이스케이프된 글자이거나 고정 문구다
        if body.startswith("- "):
            assert not body[2:].startswith(("#", ">", "- ", "1.")), line
    assert "\n# head" not in out and "\n- item" not in out
    if field == "name":
        # 이름은 한 줄짜리 코드 구간이라 그 안의 기호는 그대로 보인다
        assert "`a|bc <script>alert(1)</script> # head - item > quote [x](http://e) **b** ![i](j)`" in out
    else:
        assert "](http" not in out.replace("\\](http", "")
        assert "\\<script\\>" in out and "a\\|b\\`c" in out


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_unknown_codes_print_the_code(lang):
    rec = port_record("weird", "odd-reason", ported=[{**PORTED[3], "how": "odd-how"}],
                      left=[{"name": "com.example.X", "why": "odd-why", "note": ""}], counts=COUNTS)
    out = ko_part(port_report(rec)) if lang == "ko" else en_part(port_report(rec))
    assert "`odd-why`" in out and "`weird`" in out
    rec = port_record("applied", ported=[{**PORTED[3], "how": "odd-how"}], counts=COUNTS)
    out = ko_part(port_report(rec)) if lang == "ko" else en_part(port_report(rec))
    assert "`odd-how`" in out


def test_malformed_rows_are_skipped_not_raised():
    rec = port_record("applied", ported=[{"name": ""}, {"name": "a.B", "helpers": "x/Y.java", "beans": None,
                                                         "assumptions": "one line"}], counts={"ported": -3})
    rec["port_left"] = [{"why": "blocked"}]
    r = port_report(rec)
    # report.json read back from an older or broken writer: rows that are not dicts
    r.conversion.ported.append("not a dict")
    r.conversion.port_left.append("x")
    for lang in ("ko", "en"):
        out = render_markdown(r, lang)
        assert "`a.B`" in out and "`x/Y.java`" in out


# ------------------------------------------------------------------------------------------- lines and flags
def test_the_restructure_line_list_holds_these_lines():
    from .test_restructure_lines_ko import LINES
    assert all(x in LINES for x in handover_lines())


def test_hand_over_lines_read_in_korean():
    assert tr_line("ko", APPLIED_LINE) == (
        "옛 프레임워크를 쓰던 클래스 3개를 LLM이 프레임워크 없이 다시 작성해 결과 프로젝트의 모듈(`shopApp-boot`)에 "
        "넣었습니다. 그 덕분에 옮길 수 있게 된 클래스 2개도 함께 넣었습니다. 애플리케이션은 시작해 보지 않았습니다. 위 "
        "사내 규정 전환 안내의 「프레임워크를 쓰던 클래스를 옮겨 쓴 결과」에서 클래스마다 동작을 확인해 주세요.")
    assert "0개" not in tr_line("ko", APPLIED_LINE_NONE_MORE) and tr_line("ko", APPLIED_LINE_NONE_MORE) != \
        APPLIED_LINE_NONE_MORE
    assert tr_line("ko", UNCONFIRMED_LINE) == (
        f"옛 프레임워크를 쓰던 클래스를 LLM이 다시 작성한 내용을 되돌렸지만, 프로젝트를 다시 작성하기 전 상태(커밋 {SHA})로 "
        "되돌리지 못했습니다. 그래서 결과는 어느 빌드로도 확인되지 않았습니다. 결과를 쓰기 전에 그 커밋과 비교해 주세요.")
    for line in handover_lines():
        assert tr_line("en", line) == line
        assert not _wording_problems(tr_line("ko", line))


def test_the_applied_line_is_a_check_item_beside_the_carry_items():
    ko = render_markdown(applied_report(), "ko")
    checks = ko[ko.index("## 확인해 주세요"):]
    item = next(x for x in checks.splitlines() if f"**{guide_ko.PORTED_LEAD_KO}**" in x)
    assert "클래스마다 동작을 확인해 주세요" in item
    assert checks.index("**옮기지 않은 원본 코드**") < checks.index(f"**{guide_ko.PORTED_LEAD_KO}**")


def test_flags_help_and_attention():
    assert "own-code-ported" not in ATTENTION_FLAGS and "convert-port-unconfirmed" in ATTENTION_FLAGS
    for flag in ("own-code-ported", "convert-port-unconfirmed"):
        assert flag in md.FLAG_HELP and tr("ko", md.FLAG_HELP[flag]) != md.FLAG_HELP[flag]
        assert not _wording_problems(tr("ko", md.FLAG_HELP[flag]))
    en = render_markdown(applied_report(), "en")
    assert "- `own-code-ported`: after the build passed" in en


# ------------------------------------------------------------------------------------------- pinned samples
def test_pinned_sample_of_an_applied_record():
    """The rendered port section of the applied sample is pinned (read top to bottom before pinning)."""
    assert ko_part(applied_report()) == (GOLDEN / "convert_port_ko.md").read_text(encoding="utf-8")
    assert en_part(applied_report()) == (GOLDEN / "convert_port_en.md").read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------- the rest of both reports
from types import SimpleNamespace

from sbmig.core.models import BuildResult, CodeChange, Phase, PhaseResult
from sbmig.report import changes as changes_mod

STEPS = ["transform.rewrite", "restructure.boot_pom", "restructure.review", "verify.build"]


def full_run(r, fix_loop: bool = False):
    """The report as a whole run leaves it: every stage ran and the final build passed."""
    pr = PhaseResult(phase=Phase.VERIFY, step_ids=STEPS)
    if fix_loop:
        pr.attempts = list(r.phases[0].attempts)
    fb = BuildResult(ok=True, goal="clean package", command=["mvn"], exit_code=0, duration_s=1.0, log_path="x.log")
    return r.model_copy(update={"phases": [pr], "final_build": fb})


def test_intro_counts_the_classes_in_the_result_by_kind():
    ko = render_markdown(applied_report(), "ko")
    assert ("결과 프로젝트에 둔 Java 클래스는 17개입니다. 그대로 옮긴 클래스 11개, LLM이 다시 작성한 클래스 3개, 넣은 뒤 "
            "LLM이 고친 클래스 1개, LLM이 새로 만든 파일 2개입니다. 원본 프로젝트가 직접 만든 클래스 가운데 결과에 넣지 "
            "못한 것은 5개입니다.") in ko
    assert "원본 프로젝트가 직접 만든 Java 클래스 가운데 결과 프로젝트에 둔 것은" not in ko
    assert "17개는 그대로 옮겼고" not in ko
    en = render_markdown(applied_report(), "en")
    assert ("the result holds 17 Java classes (11 carried over as written, 3 rewritten by the LLM, 1 brought in and "
            "edited by the LLM, 2 new files the LLM created) and 5 of the project's own classes are not in it") in en
    assert "of the project's own Java classes, 17" not in en
    assert "17 of the project's own Java classes were carried over as written" not in en


def test_carry_section_says_not_changed_only_of_the_as_written_classes():
    ko = render_markdown(applied_report(), "ko")
    assert "옮길 때 클래스의 내용은 바꾸지 않았습니다." not in ko
    assert "그대로 옮긴 클래스는 내용을 바꾸지 않았습니다." in ko
    assert ("- Java 클래스 17개(그대로 옮긴 클래스 11개, LLM이 다시 작성한 클래스 3개, 넣은 뒤 LLM이 고친 클래스 1개, LLM이 "
            "새로 만든 파일 2개): 모듈(`shopApp-boot`)의 `src/main/java` 아래에 패키지에 맞춰 두었습니다.") in ko
    en = render_markdown(applied_report(), "en")
    assert "- Classes: 17 (11 carried over as written, 3 rewritten by the LLM" in en
    assert "in their original packages" not in en and "Carried as written at the conversion" in en


@pytest.mark.parametrize("status", ["skipped", "rolled-back", "unconfirmed", "nothing"])
def test_without_an_applied_port_the_carry_sentences_stay(status):
    rec = {"skipped": skipped(), "rolled-back": rolled_back(), "unconfirmed": unconfirmed(),
           "nothing": port_record("nothing", left=LEFT, counts=COUNTS)}[status]
    ko = render_markdown(port_report(rec), "ko")
    assert "원본 프로젝트가 직접 만든 Java 클래스 가운데 17개는 그대로 옮겼고" in ko
    assert "옮길 때 클래스의 내용은 바꾸지 않았습니다." in ko
    en = render_markdown(port_report(rec), "en")
    assert "17 of the project's own Java classes were carried over as written" in en
    assert md.carried_class_kinds(port_report(rec)) is None


def test_the_carry_item_counts_only_the_as_written_classes():
    r = port_report(applied(), [APPLIED_LINE, carry.carried_line(CARRIED, "shopApp-boot")], ["own-code-ported"])
    ko = render_markdown(r, "ko")
    checks = ko[ko.index("## 확인해 주세요"):]
    item = next(x for x in checks.splitlines() if "**옮긴 원본 코드**" in x)
    assert f"클래스 {WRITTEN}개, 라이브러리 2개" in item and "클래스 17개" not in item
    en = render_markdown(r, "en")
    assert f"- own code carried over: {WRITTEN} classes, 2 libraries" in en and "17 classes" not in en
    # 반영하지 않은 실행은 줄을 그대로 둔다
    plain = port_report(skipped(), [carry.carried_line(CARRIED, "shopApp-boot")])
    assert "- own code carried over: 17 classes" in render_markdown(plain, "en")


def test_the_stage_sentence_names_the_rewrite_and_not_a_fix_loop_that_did_not_run():
    r = full_run(applied_report())
    ko = render_markdown(r, "ko")
    assert ("순서는 자동 변환(OpenRewrite), 구조 정리(사내 부모 pom과 필수 아티팩트 적용), 구조 검토, 빌드, 프레임워크를 쓰던 "
            "클래스를 LLM으로 다시 작성하는 단계입니다.") in ko
    assert "- 실행 단계: OpenRewrite 변환 → Spring Boot 프로젝트 pom 정리 → 구조 점검 → 최종 빌드 → 프레임워크를 쓰던 클래스 다시 " \
        "작성" in ko
    en = render_markdown(r, "en")
    assert ("- Then: OpenRewrite, company restructure (parent pom, mandatory artifacts), structure review, the build, the "
            "LLM rewrite of the framework classes (`convert.port`), as for any multi-module Spring Boot project") in en
    with_loop = full_run(applied_report(), fix_loop=True)
    assert "구조 검토, 빌드와 빌드 오류 수정, 프레임워크를 쓰던 클래스를" in render_markdown(with_loop, "ko")
    assert "structure review, build and fix loop, the LLM rewrite" in render_markdown(with_loop, "en")


def test_a_skipped_port_leaves_the_stage_sentence_as_it_was():
    r = full_run(port_report(skipped()), fix_loop=False)
    ko = render_markdown(r, "ko")
    assert "구조 검토, 빌드와 빌드 오류 수정입니다." in ko and "실행 단계: OpenRewrite 변환 → Spring Boot 프로젝트 pom 정리 → " \
        "구조 점검 → 최종 빌드\n" in ko
    assert "structure review, build and fix loop, as for any" in render_markdown(r, "en")


def test_the_port_files_are_listed_apart():
    r = applied_report()
    changes = [CodeChange(path=f"{B}/web/OrderInterceptor.java", status="added", added=5, diff="@@ -0,0 +1 @@\n+x",
                          by="port"),
               CodeChange(path="shopApp-boot/src/main/resources/applicationContext.xml", added=3, diff="@@ -1 +1 @@\n+y",
                          by="port"),
               CodeChange(path="shopApp-boot/pom.xml", added=1, removed=1, diff="@@ -1 +1 @@\n-a\n+b")]
    r = r.model_copy(update={"code_changes": changes, "code_changes_total": 3})
    ko = render_markdown(r, "ko")
    part = ko[ko.index("## 코드 수정 내역"):]
    assert "### 직접 수정한 파일 — 1개" in part and "### 프레임워크를 쓰던 클래스를 옮겨 쓴 파일 — 2개" in part
    first = part[part.index("### 직접 수정한 파일"):part.index("### 프레임워크를 쓰던 클래스를 옮겨 쓴 파일")]
    assert "shopApp-boot/pom.xml" in first and "OrderInterceptor" not in first
    assert f"「{guide_ko.PORT_TITLE_KO}」에 적었습니다" in part
    only = r.model_copy(update={"code_changes": changes[:2], "code_changes_total": 2})
    assert "### 직접 수정한 파일" not in render_markdown(only, "ko")
    assert not _wording_problems(part.split("```")[0])


class _Ws:
    def __init__(self, files=None, fail=False):
        self.files, self.fail, self.asked = files or [], fail, []

    def changed_between(self, a, b):
        self.asked.append((a, b))
        if self.fail:
            raise RuntimeError("bad object")
        return list(self.files)


def test_port_files_are_marked_from_the_commits_own_list(caplog):
    rep = SimpleNamespace(conversion=SimpleNamespace(port_commit="abc123"))
    rows = [CodeChange(path="a/X.java"), CodeChange(path="b/ctx.xml"), CodeChange(path="pom.xml")]
    ws = _Ws(["a/X.java", "b/ctx.xml"])
    changes_mod._mark_port_files(ws, rep, rows)
    assert ws.asked == [("abc123^", "abc123")] and [c.by for c in rows] == ["port", "port", ""]
    rows = [CodeChange(path="a/X.java")]
    with caplog.at_level("WARNING"):
        changes_mod._mark_port_files(_Ws(fail=True), rep, rows)
    assert rows[0].by == "" and "port commit abc123" in caplog.text
    none = SimpleNamespace(conversion=SimpleNamespace(port_commit=""))
    ws = _Ws(["a/X.java"])
    changes_mod._mark_port_files(ws, none, rows)
    assert ws.asked == [] and rows[0].by == ""


@pytest.mark.parametrize("status", ["applied", "rolled-back", "nothing", "unconfirmed", "skipped"])
def test_the_framework_group_points_at_the_port_section_when_the_step_ran(status):
    rec = {"applied": applied(), "rolled-back": rolled_back(), "unconfirmed": unconfirmed(), "skipped": skipped(),
           "nothing": port_record("nothing", left=LEFT, counts=COUNTS)}[status]
    ko = render_markdown(port_report(rec), "ko")
    en = render_markdown(port_report(rec), "en")
    said_ko = ("그래서 옮기지 않았습니다. 빌드가 성공한 뒤 LLM으로 다시 작성하는 단계를 실행했지만 이 클래스들은 결과에 넣지 "
               f"못했습니다. 클래스마다 까닭은 「{guide_ko.PORT_TITLE_KO}」에 있습니다. 이 클래스가 하던 일이 필요하면")
    said_en = ("; the LLM rewrite step ran after the build and did not bring these classes in: the reason for each is "
               "under \"Classes rewritten from the framework\"")
    assert (said_ko in ko) == (status != "skipped") and ko.count("LLM으로 다시 작성하는 단계를 실행했지만") <= 1
    assert (said_en in en) == (status != "skipped")


def test_unconfirmed_says_the_other_sections_are_before_the_rewrite():
    ko = ko_part(unconfirmed_report())
    assert ("옮긴 코드와 옮기지 않은 코드를 적은 다른 절은 다시 작성하기 전의 프로젝트를 기준으로 합니다. 하지만 결과 파일에는 "
            "LLM이 다시 작성한 클래스가 남아 있을 수 있습니다.") in ko
    assert "describe the project before the rewrite, while the delivered files may still hold the rewritten classes" \
        in en_part(unconfirmed_report())


def test_fix_loop_ran_reads_only_phase_attempts():
    assert not md.fix_loop_ran(SimpleNamespace(phases=[SimpleNamespace(attempts=[])]))
    assert md.fix_loop_ran(SimpleNamespace(phases=[SimpleNamespace(attempts=[object()])]))


# ------------------------------------------------------------------------------------------- masked, nothing, links
@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_masked_class_is_its_own_group(lang):
    left = [{"name": "com.example.shop.db.LegacyDs", "why": "not-asked-masked", "note": ""}, LEFT[3]]
    out = (ko_part if lang == "ko" else en_part)(port_report(port_record("nothing", left=left, counts=COUNTS)))
    if lang == "ko":
        assert "**보내면 안 되는 값이 있어 맡기지 않은 클래스 (1개)**" in out
        assert "클래스를 직접 다시 작성하고, 그 값은 소스에서 빼서 애플리케이션 설정이나 비밀 값 저장소로 옮겨 주세요." in out
        assert out.index("파일이 커서 맡기지 않은") < out.index("보내면 안 되는 값이 있어")
        assert not _wording_problems(out)
    else:
        assert "- `not-asked-masked` (1): not asked: the source holds a value sbmig never sends to an LLM" in out
    assert "`com.example.shop.db.LegacyDs`" in out


@pytest.mark.parametrize("reason", ["stopped", "time-budget"])
@pytest.mark.parametrize("asked", [0, 3])
def test_nothing_with_a_reason_says_why(reason, asked):
    rec = port_record("nothing", reason, left=LEFT, counts={**COUNTS, "ported": 0, "asked": asked})
    ko = ko_part(port_report(rec))
    why = guide_ko.PORT_REASON_KO[reason]
    if asked:
        assert (f"LLM에 클래스 3개를 맡겼지만 결과에 넣을 수 있게 다시 작성된 클래스가 없었고, {why} 나머지 클래스는 "
                "맡기지 못했습니다.") in ko
    else:
        assert f"다시 작성하려 했지만, {why} 한 클래스도 LLM에 맡기지 못했습니다." in ko
    assert "실패" not in ko and not _wording_problems(ko)
    en = en_part(port_report(rec))
    assert (f"`convert.port` status `nothing`, reason `{reason}`: no class could be rewritten and brought into the "
            f"result; {md.PORT_REASON_EN[reason]}.") in en


def test_nothing_without_a_reason_reads_as_before():
    rec = port_record("nothing", left=LEFT, counts={**COUNTS, "ported": 0})
    assert "LLM에 클래스 7개를 맡겼지만 결과에 넣을 수 있게 다시 작성된 클래스가 없었습니다." in ko_part(port_report(rec))
    assert "`convert.port` status `nothing`: no class could be rewritten and brought into the result. The result" \
        in en_part(port_report(rec))


LINKS = ["http://a.example.com/x at the start", "in the middle https://b.example.com/p of it",
         "at the end www.c.example.com", "in brackets (http://d.example.com/q)", "full stop https://e.example.com/r.",
         "</details></summary><h1>X</h1> [click](http://evil.example.com/a) http://bare.example.com/p",
         "rtl ‮edoc‬ and ‏mark, zero​width, ![img](http://evil.example.com/i.png)", "mail ops@example.com now"]


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_addresses_in_llm_text_are_not_links(lang):
    import re
    ported = [{**PORTED[0], "assumptions": LINKS, "registration": "register at http://reg.example.com/x."}]
    left = [{**LEFT[0], "note": "see www.blocked.example.com"}, {"name": "a.B", "why": "no-answer",
                                                                  "note": "(https://note.example.com)"},
            {"name": "a.C", "why": "invalid-answer", "note": "keeps `ticks` and http://g.example.com"}]
    out = (ko_part if lang == "ko" else en_part)(port_report(port_record("applied", ported=ported, left=left,
                                                                         counts=COUNTS)))
    # 코드 구간 밖에 남은 주소가 없다
    outside = re.sub(r"`[^`]*`", "", out.replace("\\`", ""))
    for token in ("http://", "https://", "www.", "@example.com"):
        assert token not in outside, (token, [x for x in outside.splitlines() if token in x])
    for addr in ("`http://a.example.com/x` at the start", "(`http://d.example.com/q`)", "`https://e.example.com/r`.",
                 "`www.c.example.com`", "`http://reg.example.com/x`.", "`www.blocked.example.com`",
                 "(`https://note.example.com`)", "\\[click\\](`http://evil.example.com/a`)",
                 "keeps \\`ticks\\` and `http://g.example.com`", "`ops@example.com`"):
        assert addr in out, addr
    assert "<h1>" not in out and "\\<h1\\>" in out


def test_llm_text_equals_md_text_without_an_address():
    for t in ["plain", "- item", "1. x", "a|b`c <b> # h > q [x](y)", "", "x" * 400, "a\nb"]:
        assert md.llm_text(t, 300) == md.md_text(t, 300)


def test_record_incomplete_line_reads_in_korean_and_matches_the_step():
    from sbmig.loop import convert as cv
    if not hasattr(cv, "port_record_incomplete_line"):
        pytest.skip("the step's line is not there yet")
    assert cv.port_record_incomplete_line(SHA) == INCOMPLETE_LINE
    ko = tr_line("ko", INCOMPLETE_LINE)
    assert ko == ("결과 프로젝트에는 옛 프레임워크를 쓰던 클래스를 LLM이 다시 작성한 클래스가 들어 있지만, 그 기록을 다 "
                  "남기지 못했습니다. 그래서 이 보고서의 다시 작성한 클래스 목록에는 빠진 것이 있을 수 있습니다. 다시 작성한 "
                  f"클래스는 모두 커밋 {SHA}에 있으니, 그 커밋의 파일을 확인해 주세요.")
    r = port_report(applied(), [INCOMPLETE_LINE])
    assert ko in render_markdown(r, "ko") and f"- {INCOMPLETE_LINE}" in render_markdown(r, "en")


@pytest.mark.parametrize("status", ["rolled-back", "skipped", "nothing", "unconfirmed"])
def test_other_statuses_hold_no_commit_and_no_rows(status):
    rec = {"rolled-back": rolled_back(), "skipped": skipped(), "unconfirmed": unconfirmed(),
           "nothing": port_record("nothing", left=LEFT, counts=COUNTS)}[status]
    r = port_report(rec)
    r = r.model_copy(update={"code_changes": [CodeChange(path="shopApp-boot/pom.xml", added=1, diff="@@ -1 +1 @@\n+b")],
                             "code_changes_total": 1})
    ko = render_markdown(r, "ko")
    assert "### 프레임워크를 쓰던 클래스를 옮겨 쓴 파일" not in ko and "### 직접 수정한 파일 — 1개" in ko
    assert "**동작 확인 필요**" not in ko and "Rewritten by the LLM" not in render_markdown(r, "en")


# ------------------------------------------------------------------------------------------- round two
TWICE = carry.LeftRow("class", "com.example.shop.web.AuditHook", "registered-twice",
                      file="shopApp-boot/src/main/java/com/example/shop/web/AuditHook.java", ref="auditHookBean")


def twice_report():
    rows = left_rows() + [TWICE]
    return port_report({**record(rows, CARRIED, LIBS, IMPORTS),
                        **{k: v for k, v in applied().items() if k.startswith("port") or k.startswith("ported")}},
                       [APPLIED_LINE], ["own-code-ported"])


def test_registered_twice_is_a_class_in_the_result_with_its_own_sentences():
    r = twice_report()
    ko = render_markdown(r, "ko")
    block = section(ko, TITLE)
    carried = block[block.index(f"### {guide_ko.CARRIED_TITLE_KO}"):block.index(f"### {guide_ko.LEFT_TITLE_KO}")]
    assert "**Bean이 두 번 등록되는 클래스 (1건)**" in carried
    assert ("- `com.example.shop.web.AuditHook` (결과 파일 `shopApp-boot/src/main/java/com/example/shop/web/AuditHook.java`, "
            "설정 파일의 Bean 이름 `auditHookBean`)") in carried
    assert "시작하기 전에 위의 Bean이 두 번 등록되는 클래스부터 정리해 주세요." in carried
    assert "설정 파일의 그 정의가 프로필(`<beans profile>`) 안에 있으면 그 프로필을 켰을 때에만 둘이 됩니다." in carried
    assert "AuditHook" not in block[block.index(f"### {guide_ko.LEFT_TITLE_KO}"):]
    # 결과에 없는 것의 수에 넣지 않는다
    assert md.carry_left_total(r) == md.carry_left_total(port_report(applied()))
    assert md.carry_class_state(r)[1] == md.carry_class_state(port_report(applied()))[1]
    checks = ko[ko.index("## 확인해 주세요"):]
    item = next(x for x in checks.splitlines() if f"**{guide_ko.TWICE_LEAD_KO} 1건**" in x)
    assert item.startswith("1. ") and "애플리케이션이 시작하지 않을 수 있는" in item
    assert not _wording_problems(carried) and not _wording_problems(item)
    en = render_markdown(r, "en")
    assert ("- `class:registered-twice` (1): carried and registered twice: the generated application's component scan "
            "registers it") in en
    assert ("a definition inside a `<beans profile>` element makes the second bean only while that profile is "
            "active") in en
    carried_en = en[en.index(f"### {md.CARRIED_TITLE}"):en.index(f"### {md.LEFT_TITLE}")]
    assert "AuditHook" in carried_en
    assert "it is not registered as a bean" not in carried_en.split("class:registered-twice")[1].split("\n")[0]


def test_build_unclear_and_build_failed_say_one_cause_each():
    ko = guide_ko.PORT_REASON_KO
    assert "세 번째" in ko["build-failed"] and "가릴 수 없어서" in ko["build-unclear"]
    assert "어느 클래스" not in ko["build-failed"] and "세 번째" not in ko["build-unclear"]
    en = md.PORT_REASON_EN
    assert en["build-failed"] == "the port build still failed at the third try, or could not run"
    assert "did not write" in en["build-unclear"] and "third" not in en["build-unclear"]
    rec = port_record("rolled-back", "build-unclear", left=[{"name": "a.B", "why": "rolled-back", "note": ""}],
                      counts=COUNTS)
    out = ko_part(port_report(rec))
    assert ko["build-unclear"] + " LLM이 다시 작성한 클래스는 결과에 남기지 않았습니다." in out
    assert not _wording_problems(out)


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_rolled_back_group_fits_a_class_that_was_only_brought_in(lang):
    out = (ko_part if lang == "ko" else en_part)(port_report(rolled_back()))
    if lang == "ko":
        assert ("이 단계에서 LLM이 다시 작성했거나 그와 함께 넣으려던 클래스입니다. 단계를 되돌렸거나 결과에 넣기 전에 "
                "단계가 끝나서 결과에 남기지 않았습니다.") in out
        assert "넣었다가 되돌" not in out and "모두 되돌렸습니다" not in out
        assert "LLM이 다시 작성했던 클래스입니다" not in out
    else:
        assert ("rewritten by the step, or due to come in with a rewritten class, and not kept: the step was rolled "
                "back or ended before it was applied") in out
        assert "taken out again" not in out and "were rolled back" not in out
        assert "rewritten and taken" not in out


def test_the_applied_line_without_other_classes_reads_in_korean():
    alone = ("framework conversion: 2 class(es) that used the framework were rewritten by the LLM and brought into "
             "shopApp-boot; the application was not started: check each class listed under \"Classes rewritten from "
             "the framework\"")
    from sbmig.loop import convert as cv
    if hasattr(cv, "PORT_APPLIED_ALONE_LINE"):
        assert cv.PORT_APPLIED_ALONE_LINE.format(n=2, module="shopApp-boot") == alone
    assert tr_line("ko", alone) == (
        "옛 프레임워크를 쓰던 클래스 2개를 LLM이 프레임워크 없이 다시 작성해 결과 프로젝트의 모듈(`shopApp-boot`)에 "
        "넣었습니다. 애플리케이션은 시작해 보지 않았습니다. 위 사내 규정 전환 안내의 「프레임워크를 쓰던 클래스를 옮겨 쓴 "
        "결과」에서 클래스마다 동작을 확인해 주세요.")
    r = port_report(applied(), [alone], ["own-code-ported"])
    checks = render_markdown(r, "ko")
    assert f"**{guide_ko.PORTED_LEAD_KO}** — 옛 프레임워크를 쓰던 클래스 2개를" in checks


def test_the_applied_paragraph_leaves_out_zero_more_classes():
    rec = port_record("applied", ported=PORTED[:3], counts={**COUNTS, "unlocked": 0}, port_commit="9f8e7d6c5b4a")
    en = en_part(port_report(rec))
    assert "0 more" not in en and "(7 asked, 9 LLM calls), into `shopApp-boot`; 4 bean definitions" in en
    ko = ko_part(port_report(rec))
    assert "0개" not in ko and "옮길 수 있게 된 클래스" not in ko


def test_the_port_commit_is_shown_with_twelve_characters():
    full = "0123456789abcdef0123456789abcdef01234567"
    rec = port_record("applied", ported=PORTED, counts=COUNTS, port_commit=full)
    en = en_part(port_report(rec))
    assert "commit `0123456789ab`)" in en and full not in en
    assert full not in render_markdown(port_report(rec), "ko")


@pytest.mark.parametrize("reason", ["stopped", "time-budget"])
def test_a_step_that_ended_before_anything_was_applied_claims_no_roll_back_of_the_tree(reason):
    rec = port_record("rolled-back", reason, left=[{"name": "a.B", "why": "rolled-back", "note": ""}], counts=COUNTS)
    ko = ko_part(port_report(rec))
    assert f"{guide_ko.PORT_REASON_KO[reason]} LLM이 다시 작성한 클래스는 결과에 남기지 않았습니다." in ko
    assert "되돌렸습니다" not in ko and "넣었다가" not in ko and not _wording_problems(ko)
    en = en_part(port_report(rec))
    assert f"reason `{reason}`: none of the rewritten classes was kept" in en and "rolled back;" not in en


def test_the_rolled_back_group_under_unconfirmed_says_the_files_may_still_hold_them_ko():
    ko = ko_part(unconfirmed_report())
    assert ("**결과에서 빼려고 한 클래스 (3개)**\n\n이 단계에서 LLM이 다시 작성했거나 그와 함께 넣으려던 클래스입니다. "
            "결과에서 빼려고 했지만 프로젝트를 되돌리지 못해서, 넘겨드린 파일에 남아 있을 수 있습니다. 위 문단을 먼저 확인해 "
            "주세요.") in ko
    assert "결과에 남기지 않았습니다" not in ko and not _wording_problems(ko)
    # 다른 상태는 그대로다
    assert "**다시 작성했지만 결과에 남기지 않은 클래스 (3개)**" in ko_part(port_report(rolled_back()))


def test_the_rolled_back_group_under_unconfirmed_says_the_files_may_still_hold_them_en():
    en = en_part(unconfirmed_report())
    assert ("- `rolled-back` (3): rewritten by the step, or due to come in with a rewritten class; the step meant to take "
            "them out, but the tree could not be put back: the delivered files may still hold them (see above)") in en
    assert "and not kept" not in en
    assert "and not kept: the step was rolled back" in en_part(port_report(rolled_back()))
