"""Both reports tell what the conversion carried from the source project and what it left, from the record only
(`ConversionInfo.carried`, `carried_libraries`, `context_imports`, `own_module`, `own_left`, `own_left_total`,
`own_left_counts`; docs/INTERFACES.md "v2.1z-do"): the Korean guide's 「원본에서 옮긴 코드와 설정」 and 「옮기지 않은 원본
코드와 설정」 inside the conversion block, the English "Own code carried over" / "Own code not carried over". A record
without carry data renders exactly as before. The hand-over lines are the real output of `carry.carried_line` /
`carry.left_line`."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.fwconvert import carry
from sbmig.report import guide_ko, render_markdown
from sbmig.report import markdown as md
from sbmig.report.i18n import tr, tr_line
from sbmig.report.result_line import ATTENTION_FLAGS

from .test_framework_conversion_report import TITLE, info, report, section
from .test_report_i18n import _wording_problems

GOLDEN = Path(__file__).parent / "golden"
F = "src/main/resources/applicationContext.xml"
P = "pom.xml"
RESULT_FILE = "shopApp-boot/src/main/java/com/example/shop/web/LegacyController.java"   # 결과 프로젝트의 경로
# one row of every kind and every reason code (carry.WHY)
SPEC = [
    ("class", "com.example.shop.util.MaskingService", "uses-framework", "", "src/MaskingService.java",
     "com.example.fw.core.FwStrings"),
    ("class", "com.example.shop.web.FwAwareReporter", "refers-to-left", "", "src/FwAwareReporter.java",
     "com.example.shop.util.MaskingService"),
    ("class", "com.example.shop.domain.ProductVO", "duplicate", "", "backup/ProductVO.java", ""),
    ("class", "com.example.shop.shopApp.ShopAppApplication", "collision", "", "src/ShopAppApplication.java", ""),
    ("class", "src/main/java/Broken.java", "unreadable", "", "src/main/java/Broken.java", ""),
    ("class", "com.example.shop.web.LegacyController", "not-scanned", "", RESULT_FILE, "@Controller"),
    ("bean", "dataSource", "replaced", "org.apache.commons.dbcp2.BasicDataSource", F, "application.yml"),
    ("bean", "batchDs", "other-datasource", "org.apache.commons.dbcp2.BasicDataSource", F, ""),
    ("bean", "viewResolver", "web-layer", "org.springframework.web.servlet.view.InternalResourceViewResolver", F, ""),
    ("bean", "okResult", "framework-class", "com.example.fw.core.FwResult", F, ""),
    ("bean", "maskingService", "class-left", "com.example.shop.util.MaskingService", F,
     "com.example.shop.util.MaskingService"),
    ("bean", "fwAwareReporter", "refers-to-left", "com.example.shop.web.FwAwareReporter", F, "okResult"),
    ("element", "tx:annotation-driven", "not-carried", "", F, ""),
    ("context", "WebContent/WEB-INF/dispatcher-servlet.xml", "web-layer", "", "", ""),
    ("context", "src/main/resources/old-context.xml", "not-declared", "", "", ""),
    ("context", "classpath*:conf/${env}/*.xml", "unresolved", "", "WebContent/WEB-INF/web.xml", ""),
    ("context", "src/main/resources/broken.xml", "unreadable", "", "", ""),
    ("context", "WebContent/WEB-INF/applicationContext.xml", "collision", "", "", ""),
    ("library", "com.example.fw:example-fw-core", "framework", "", P, ""),
    ("library", "javax.servlet:javax.servlet-api", "container", "", P, ""),
    ("library", "junit:junit", "test", "", P, ""),
    ("library", "com.vendor:crypto", "system", "", P, ""),
    ("library", "sub/pom.xml", "unreadable", "", "", ""),
    ("library", "WebContent/WEB-INF/lib/crypto.jar", "collision", "", "", "lib/crypto.jar"),
    ("property", "classpath:features.properties", "file-missing", "", F, ""),
    ("property", "src/main/resources/application.properties", "collision", "", "", ""),
]
CARRIED = {"classes": 17, "libraries": 2, "context_files": 2, "beans": 11, "properties": 2, "aliases": 1}
LIBS = ["org.apache.commons:commons-lang3", "org.apache.commons:commons-dbcp2"]
IMPORTS = ["classpath:applicationContext.xml"]


def left_rows(spec=SPEC) -> list[carry.LeftRow]:
    return [carry.LeftRow(kind=k, name=n, why=w, cls=c, file=f, ref=r) for k, n, w, c, f, r in spec]


def record(rows: list[carry.LeftRow], carried: dict, libs=(), imports=(), cap: int = carry.ROWS_CAP) -> dict:
    counts: dict[str, int] = {}
    for x in rows:
        counts[carry.count_key(x)] = counts.get(carry.count_key(x), 0) + 1
    return dict(carried=dict(carried), carried_libraries=list(libs), context_imports=list(imports),
                own_module="shopApp-boot", own_left=[x.as_dict() for x in carry.cap_rows(rows, cap)],
                own_left_total=len(rows), own_left_counts=counts)


def handover_lines() -> list[str]:
    """Real hand-over lines of the carry (also fed to tests/report/test_report_i18n.py)."""
    full = record(left_rows(), CARRIED)
    return [carry.carried_line(CARRIED, "shopApp-boot"), carry.carried_line({}, "x-boot"),
            carry.left_line(full["own_left_total"], full["own_left_counts"]), carry.left_line(0, {}),
            carry.left_line(3, {"resource:excluded": 2, "class:uses-framework": 1})]


def carry_report(rec: dict | None = None, **kw):
    rec = record(left_rows(), CARRIED, LIBS, IMPORTS) if rec is None else rec
    follow = []
    flags = ["tests-not-compiled", "framework-converted"]
    if any(rec.get("carried", {}).values()):
        follow.append(carry.carried_line(rec["carried"], rec["own_module"]))
        flags.append(carry.FLAG_CARRIED)
    if carry.left_count(rec.get("own_left_total", 0), rec.get("own_left_counts", {})):
        follow.append(carry.left_line(rec["own_left_total"], rec["own_left_counts"]))
        flags.append(carry.FLAG_LEFT)
    kw.setdefault("flags", flags)
    return report(info(**rec), manual_followups=follow + ["web.xml not migrated"], **kw)


def _ko_part(md_text: str, head: str, stop: str = "\n### ") -> str:
    start = md_text.index(head)
    end = md_text.find(stop, start + len(head))
    return md_text[start:end if end >= 0 else len(md_text)]


# ------------------------------------------------------------------------------------------- the Korean guide
def test_every_known_reason_has_owner_words_and_the_tables_cover_the_closed_lists():
    keys = {f"{k}:{w}" for k in carry.KINDS for w in carry.WHY[k]}
    assert set(guide_ko.CARRY_WHY_KO) == keys
    assert set(md.CARRY_WHY_EN) == keys
    bad = {k: p for k, (title, sentence, label) in guide_ko.CARRY_WHY_KO.items()
           if (p := _wording_problems(f"{title}. {sentence} {label}"))}
    assert not bad, bad


def test_korean_block_lists_what_was_carried_and_every_row_by_reason():
    ko = render_markdown(carry_report(), "ko")
    block = section(ko, TITLE)
    carried = _ko_part(block, f"### {guide_ko.CARRIED_TITLE_KO}")
    assert "Java 클래스 17개: 모듈(`shopApp-boot`)의 `src/main/java` 아래에 원래 패키지 그대로" in carried
    assert "`org.apache.commons:commons-lang3`, `org.apache.commons:commons-dbcp2`" in carried
    assert "Spring Bean 설정 파일 2개(Bean 11개)" in carried and "`classpath:applicationContext.xml`" in carried
    assert "별칭(alias) 1개" in carried and "properties 파일 2개" in carried
    # 옮겼지만 등록되지 않는 클래스는 옮긴 쪽에 있다
    assert "**옮겼지만 Bean으로 등록되지 않는 클래스 (1건)**" in carried and "`@Controller`" in carried
    left = block[block.index(f"### {guide_ko.LEFT_TITLE_KO}"):block.index(f"### {guide_ko.CONVERT_CHECK_TITLE}")]
    assert "결과 프로젝트에 넣지 않은 것이 25건 있습니다" in left
    assert "properties 파일 2개: Bean 설정 파일이 읽는 파일을 같은 클래스패스로 옮겼습니다." in carried
    assert "옮긴 Bean 설정 파일과 properties 파일에 적힌 값은 비밀번호까지 올린 파일 그대로 결과에 들어 있습니다." in carried
    for kind, name, why, *_ in SPEC:
        key = f"{kind}:{why}"
        where = carried if key == md.NOT_SCANNED else left
        assert f"**{guide_ko.CARRY_WHY_KO[key][0]} (" in where, key
        assert f"`{name}`" in where, name
    assert "LegacyController" not in left
    # 같은 이름을 두 번 적지 않는다
    assert "`com.example.shop.util.MaskingService`, 클래스 `com.example.shop.util.MaskingService`" not in left
    assert not _wording_problems(block[block.index(f"### {guide_ko.CARRIED_TITLE_KO}"):])


def test_korean_lead_words_the_own_classes_from_the_record():
    ko = render_markdown(carry_report(), "ko")
    assert "원본 프로젝트가 직접 만든 Java 클래스 가운데 17개는 그대로 옮겼고 5개는 옮기지 않았습니다." in ko
    assert "원본의 Java 클래스(유틸, 엔티티 등)는 옮기지 않았습니다." not in ko
    only_left = render_markdown(carry_report(record(left_rows([x for x in SPEC if x[2] != "not-scanned"]), {})), "ko")
    assert "원본 프로젝트가 직접 만든 Java 클래스 5개는 모두 옮기지 못했습니다." in only_left
    assert f"### {guide_ko.CARRIED_TITLE_KO}" not in only_left and "시작해 보지 않았습니다" not in only_left
    no_class = render_markdown(carry_report(record([], {"libraries": 1}, ["a:b"])), "ko")
    assert "원본 프로젝트에는 옮길 Java 클래스가 없었습니다." in no_class
    assert f"### {guide_ko.LEFT_TITLE_KO}" not in no_class


def test_start_up_was_not_tried_is_said_once_with_the_three_causes():
    ko = render_markdown(carry_report(), "ko")
    block = section(ko, TITLE)
    assert block.count("**애플리케이션은 시작해 보지 않았습니다.**") == 1
    assert ("보통 넷 가운데 하나입니다. 결과 프로젝트에 없는 라이브러리, 새 버전에서 없어진 클래스, 원래 서버에서 받던 "
            "값(JNDI, 시스템 속성, 프로젝트 밖의 파일), 아래 목록의 Bean을 `@Autowired`, `@Qualifier`, `@Resource`로 주입받는 "
            "옮긴 클래스입니다.") in block
    assert block.count("옮긴 클래스가 클래스패스 폴더가 아닌 다른 폴더나 서버의 경로에서 읽는 파일은 옮기지 않았고 어느 "
                       "목록에도 없습니다. 그런 파일은 원본 프로젝트에 있습니다.") == 1
    assert "스스로 읽는 파일" not in block
    part = block[block.index(f"### {guide_ko.CARRIED_TITLE_KO}"):block.index(f"### {guide_ko.CONVERT_CHECK_TITLE}")]
    assert "비워 둔" not in part and "환경 변수" not in part
    assert "아래 목록을 먼저 찾아 보고" in block
    carried_only = section(render_markdown(carry_report(record([], CARRIED, LIBS, IMPORTS)), "ko"), TITLE)
    assert "아래 목록" not in carried_only and "시작해 보지 않았습니다" in carried_only
    en = render_markdown(carry_report(), "en")
    assert en.count("Start-up was not tried.") == 1
    assert "a value the application used to get from its server (JNDI, a system property, a file outside the project)" \
        in en and "withheld" not in en
    assert ", and a carried class that takes (`@Autowired`, `@Qualifier`, `@Resource`) a bean listed below." in en
    assert en.count("A file a carried class reads from a folder that is not one of the project's classpath folders, "
                    "or by a path on the server, was not carried and is in no list; it is in the original project.") == 1
    assert "reads by itself" not in en
    assert "- Properties files: 2\n" in en


def test_a_requesters_guide_names_no_setting_and_no_server_path():
    rows = [carry.LeftRow(kind=k, name=f"{n}{i}", why=w, cls=c, file=f, ref=r) for i in range(20)
            for k, n, w, c, f, r in SPEC]
    ko = render_markdown(carry_report(record(rows, CARRIED, LIBS, IMPORTS, cap=30)), "ko")
    block = section(ko, TITLE)
    part = block[block.index(f"### {guide_ko.CARRIED_TITLE_KO}"):block.index(f"### {guide_ko.CONVERT_CHECK_TITLE}")]
    for word in ("carry_own", "framework_packages", "convert.", "carry.json", "allow-bean-definition"):
        assert word not in part, word
    assert "운영 담당자에게 요청해 주세요" in part


def test_a_capped_list_shows_every_row_it_holds_and_more_from_the_uncapped_counts():
    many = left_rows() + [carry.LeftRow("class", f"com.example.x.C{i}", "uses-framework", file=f"src/C{i}.java",
                                        ref="com.example.fw.core.Fw") for i in range(400)]
    rec = record(many, CARRIED, cap=40)
    assert len(rec["own_left"]) == 40
    ko = section(render_markdown(carry_report(rec), "ko"), TITLE)
    assert "결과 프로젝트에 넣지 않은 것이 425건 있습니다" in ko and "보고서에는 39건만 이름을 적고" in ko
    shown = [x for x in rec["own_left"] if x["kind"] == "class" and x["why"] == "uses-framework"]
    assert f"**옛 프레임워크를 쓰는 클래스 (401건)**" in ko
    assert f"- 외 {401 - len(shown)}건" in ko
    for row in rec["own_left"]:
        assert f"`{row['name']}`" in ko, row["name"]
    en = section(render_markdown(carry_report(rec), "en"), "## Framework conversion")
    assert "### Own code not carried over (425, 39 in this report)" in en
    assert f"(+{401 - len(shown)} more, in `convert/carry.json`)" in en


def test_a_reason_the_cap_cut_entirely_still_shows_its_number():
    rec = record(left_rows(), CARRIED)
    rec["own_left"] = [x for x in rec["own_left"] if x["why"] != "file-missing"]
    ko = section(render_markdown(carry_report(rec), "ko"), TITLE)
    assert "**찾지 못한 properties 파일 (1건)**" in ko and "- 외 1건" in ko


def test_hostile_rows_stay_inert_and_unknown_codes_print_the_code():
    rows = [carry.LeftRow("class", "a|b`c<script>alert(1)</script>\nX", "uses-framework", file="x|y.java",
                          ref="`fw`"),
            carry.LeftRow("class", "L" * 5000, "refers-to-left", ref="M" * 5000),
            carry.LeftRow("weird", "w.Name", "odd"),
            carry.LeftRow("bean", "noWhy", "")]
    rec = record(rows, {"classes": 1})
    for lang, head in (("ko", TITLE), ("en", "## Framework conversion")):
        out = section(render_markdown(carry_report(rec), lang), head)
        assert "`a|bc<script>alert(1)</script> X`" in out          # one code span: inert, one line
        assert "L" * 300 not in out and "M" * 300 not in out
        assert "\nX" not in out
    ko = section(render_markdown(carry_report(rec), "ko"), TITLE)
    assert "**분류 `weird:odd` (1건)**" in ko and "**분류 `bean:-` (1건)**" in ko
    en = section(render_markdown(carry_report(rec), "en"), "## Framework conversion")
    assert "- `weird:odd` (1)" in en and "- `bean:` (1)" in en


def test_web_xml_sentence_follows_the_record():
    from .test_convert_webxml_report import rows as webxml_rows
    rec = record(left_rows(), CARRIED)
    rec.update(web_xml=webxml_rows(), web_xml_total=len(webxml_rows()))
    ko = render_markdown(report(info(**rec)), "ko")
    assert "이 프로젝트에서 만든 클래스여서 결과 프로젝트에 없습니다" not in ko
    assert "「옮기지 않은 원본 코드와 설정」에 없는 클래스는 결과 프로젝트에 옮겼지만 등록하지는 않았으니" in ko
    en = render_markdown(report(info(**rec)), "en")
    assert "it is in the result when it is not listed under \"Own code not carried over\"" in en


# ------------------------------------------------------------------------------------------- record without data
def test_a_record_without_carry_data_keeps_the_old_sentences_and_has_no_carry_sections():
    ko = render_markdown(report(), "ko")
    assert "원본의 Java 클래스(유틸, 엔티티 등)는 옮기지 않았습니다." in ko
    assert guide_ko.CARRIED_TITLE_KO not in ko and guide_ko.LEFT_TITLE_KO not in ko
    en = render_markdown(report(), "en")
    assert "the project's own Java classes (utilities, entities) were not carried over" in en
    assert md.CARRIED_TITLE not in en and md.LEFT_TITLE not in en
    assert not md.carry_recorded(report())


def test_pinned_sample_of_a_full_record():
    """The rendered carry sections of the full record are pinned (read top to bottom before pinning)."""
    ko = section(render_markdown(carry_report(), "ko"), TITLE)
    ko = ko[ko.index(f"### {guide_ko.CARRIED_TITLE_KO}"):ko.index(f"### {guide_ko.CONVERT_CHECK_TITLE}")]
    en = section(render_markdown(carry_report(), "en"), "## Framework conversion")
    en = en[en.index(f"### {md.CARRIED_TITLE}"):en.index("### Conversion hand-over items")]
    assert ko == (GOLDEN / "convert_carry_ko.md").read_text(encoding="utf-8")
    assert en == (GOLDEN / "convert_carry_en.md").read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------- lines and flags
def test_hand_over_lines_read_in_korean_from_the_real_output():
    carried_en, carried_zero, left_en, left_zero, left_resources = handover_lines()
    assert "클래스패스 파일 2건" in tr_line("ko", left_resources)
    assert tr_line("ko", carried_en) == (
        "원본 프로젝트가 직접 만든 코드와 설정을 결과 프로젝트의 모듈(`shopApp-boot`)에 옮겼습니다. 클래스 17개, 라이브러리 2개, "
        "Bean 설정 파일 2개(Bean 11개), properties 파일 2개입니다. 애플리케이션은 시작해 보지 않았습니다. 위 사내 규정 "
        "전환 안내에서 옮긴 내용과 시작할 때 확인할 것을 봐 주세요.")
    assert tr_line("ko", carried_zero) != carried_zero
    assert tr_line("ko", left_en) == (
        "원본 프로젝트가 직접 만든 코드와 설정 가운데 결과 프로젝트에 옮기지 않은 것이 25건(클래스 5건, Bean 정의 6건, "
        "설정 요소 1건, Bean 설정 파일 5건, 라이브러리 6건, properties 항목 2건) 있습니다. 위 사내 규정 전환 안내에서 이유별 "
        "목록을 확인해 주세요.")
    assert tr_line("ko", left_zero) == ("원본 프로젝트가 직접 만든 코드와 설정 가운데 결과 프로젝트에 옮기지 않은 것이 "
                                        "0건 있습니다. 위 사내 규정 전환 안내에서 이유별 목록을 확인해 주세요.")
    for line in handover_lines():
        assert tr_line("en", line) == line


def test_the_check_list_puts_the_carry_items_right_after_the_conversion_block_items():
    ko = render_markdown(carry_report(), "ko")
    checks = ko[ko.index("## 확인해 주세요"):]
    first = checks.index("1. **옮기지 않은 원본 코드** — ")
    assert first < checks.index("2. **옮긴 원본 코드** — ") < checks.index("**사내 규정 전환에서 확인할 곳")


def test_flags_have_help_in_both_languages_and_are_not_attention_codes():
    for flag in (carry.FLAG_CARRIED, carry.FLAG_LEFT):
        assert flag in md.FLAG_HELP and flag not in ATTENTION_FLAGS
        assert tr("ko", md.FLAG_HELP[flag]) != md.FLAG_HELP[flag]
    ko = render_markdown(carry_report(), "ko")
    assert f"플래그 `{carry.FLAG_CARRIED}`: 사내 규정 전환에서 원본 프로젝트가 직접 만든" in ko
    assert f"플래그 `{carry.FLAG_LEFT}`: 원본 프로젝트가 직접 만든" in ko
    en = render_markdown(carry_report(), "en")
    assert f"- `{carry.FLAG_CARRIED}`: the conversion carried" in en


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_no_value_reaches_a_report(lang):
    rows = left_rows() + [carry.LeftRow("property", "db.secret", "file-missing", file="a.properties")]
    out = render_markdown(carry_report(record(rows, CARRIED)), lang)
    # 행에는 값 칸이 없다. 키 이름만 있다
    assert "`db.secret`" in out
    assert "=" not in "".join(x for x in out.splitlines() if "db.secret" in x)



# ------------------------------------------------------------------------------------------- numbers agree with left_line
def _left_numbers(out: str, lang: str) -> list[int]:
    import re
    if lang == "ko":
        return [int(x) for x in re.findall(r"결과 프로젝트에 넣지 않은 것이 (\d+)건", out)] + \
            [int(x) for x in re.findall(r"결과 프로젝트에 옮기지 않은 것이 (\d+)건", out)]
    return [int(x) for x in re.findall(r"### Own code not carried over \((\d+)", out)] + \
        [int(x) for x in re.findall(r"own code not carried over: (\d+) items", out)]


@pytest.mark.parametrize("case", ["with-not-scanned", "without-not-scanned"])
@pytest.mark.parametrize("lang", ["ko", "en"])
def test_every_not_carried_number_agrees_with_left_line(case, lang):
    spec = SPEC if case == "with-not-scanned" else [x for x in SPEC if x[2] != "not-scanned"]
    rec = record(left_rows(spec), CARRIED, LIBS, IMPORTS)
    want = carry.left_count(rec["own_left_total"], rec["own_left_counts"])
    assert carry.left_line(rec["own_left_total"], rec["own_left_counts"]).startswith(
        f"own code not carried over: {want} items")
    out = render_markdown(carry_report(rec), lang)
    got = _left_numbers(out, lang)
    assert len(got) == 2 and set(got) == {want}, got
    assert md.carry_left_total(carry_report(rec)) == want


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_record_whose_only_rows_are_not_scanned_classes_has_no_not_carried_part(lang):
    rec = record(left_rows([x for x in SPEC if x[2] == "not-scanned"]), {"classes": 3})
    assert carry.left_count(rec["own_left_total"], rec["own_left_counts"]) == 0
    r = carry_report(rec)
    assert carry.FLAG_LEFT not in r.flags and not any(x.startswith("own code not carried") for x in r.manual_followups)
    out = render_markdown(r, lang)
    assert _left_numbers(out, lang) == []
    assert (guide_ko.LEFT_TITLE_KO if lang == "ko" else md.LEFT_TITLE) not in out
    assert "`com.example.shop.web.LegacyController`" in out
    if lang == "ko":
        assert "**옮겼지만 Bean으로 등록되지 않는 클래스 (1건)**" in out
        assert "Java 클래스(유틸, 엔티티 등) 3개는 그대로 옮겼습니다" in out and "옮기지 않았습니다. 아래" not in out
    else:
        assert "- `class:not-scanned` (1)" in out and "the project's own Java classes (3) were carried over" in out


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_withheld_name_is_plain_text_not_a_code_span(lang):
    rows = [carry.LeftRow("context", md.WITHHELD_NAME, "unresolved", file="WebContent/WEB-INF/web.xml")]
    out = render_markdown(carry_report(record(rows, {"classes": 1})), lang)
    assert f"`{md.WITHHELD_NAME}`" not in out
    if lang == "ko":
        assert "- (인증 정보가 들어 있을 수 있어 이름을 적지 않았습니다) (원본 `WebContent/WEB-INF/web.xml`)" in out
    else:
        assert f"  - {md.WITHHELD_NAME} (file `WebContent/WEB-INF/web.xml`)" in out


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_not_scanned_row_names_its_result_path_not_a_source(lang):
    out = render_markdown(carry_report(), lang)
    if lang == "ko":
        assert (f"- `com.example.shop.web.LegacyController` (결과 파일 `{RESULT_FILE}`, 어노테이션 `@Controller`)"
                in out)
        assert f"원본 `{RESULT_FILE}`" not in out
        assert "(원본 `src/MaskingService.java`" in out               # 다른 행은 원본 경로다
    else:
        assert "it is not registered as a bean (file = its place in the result)" in out
        assert f"  - `com.example.shop.web.LegacyController` (file `{RESULT_FILE}`, ref `@Controller`)" in out


# ------------------------------------------------------------------------------------------- password sentences
OLD_DB_KO = ("비밀번호는 옮기지 않았으니 실행 환경에서 `SPRING_DATASOURCE_PASSWORD` 환경 변수로 넣어 주세요.")
OLD_GROUP_KO = "원본 설정 파일에 적혀 있던 DB 비밀번호는 결과에 옮기지 않았으니"
OLD_DB_EN = "the password is not carried over (`application.yml` reads `${SPRING_DATASOURCE_PASSWORD:}`)"


@pytest.mark.parametrize("carried", [{"context_files": 1}, {"properties": 1}, CARRIED])
def test_with_carried_settings_the_password_sentences_say_what_is_true(carried):
    r = carry_report(record([], carried))
    ko = render_markdown(r, "ko")
    assert ("비밀번호는 `application.yml`에 넣지 않았으니 실행 환경에서 `SPRING_DATASOURCE_PASSWORD` 환경 변수로 넣어 "
            "주세요.") in ko
    assert guide_ko.DATASOURCE_PASSWORD_CARRIED_KO in ko
    assert OLD_DB_KO not in ko and OLD_GROUP_KO not in ko
    assert ko.count("옮긴 Bean 설정 파일과 properties 파일에 적힌 값은 비밀번호까지 올린 파일 그대로 결과에 들어 "
                    "있습니다.") == 1
    en = render_markdown(r, "en")
    assert "the password is not written into `application.yml` (it reads `${SPRING_DATASOURCE_PASSWORD:}`)" in en
    assert OLD_DB_EN not in en
    assert en.count("passwords included, are in the result as they were in the upload") == 1


@pytest.mark.parametrize("rec", [None, "classes-only"])
def test_without_carried_settings_the_password_sentences_stay_as_before(rec):
    r = report() if rec is None else carry_report(record(left_rows(), {"classes": 2, "libraries": 1}))
    ko = render_markdown(r, "ko")
    assert OLD_DB_KO in ko and OLD_GROUP_KO in ko
    assert "비밀번호까지 올린 파일 그대로" not in ko
    en = render_markdown(r, "en")
    assert OLD_DB_EN in en and "passwords included" not in en


# ------------------------------------------------------------------------------------------- copied jars
JARS = ["shopApp-boot/lib/vendor-crypto.jar", "shopApp-boot/lib/sso-client.jar"]


def test_copied_jars_are_listed_in_the_carried_section():
    rec = record([], {"classes": 1, "jars": 2})
    rec["carried_jars"] = JARS
    ko = section(render_markdown(carry_report(rec), "ko"), TITLE)
    assert ("- 프로젝트 안 jar 2개: 어떤 pom에도 선언되지 않고 프로젝트 폴더에 들어 있던 jar를 모듈(`shopApp-boot`)의 "
            "`lib` 폴더에 그대로 복사했습니다. 복사한 jar: `shopApp-boot/lib/vendor-crypto.jar`, "
            "`shopApp-boot/lib/sso-client.jar`. 빌드에는 결과 프로젝트의 클래스가 쓰는 jar만 연결하고") in ko
    en = section(render_markdown(carry_report(rec), "en"), "## Framework conversion")
    assert ("- Project jars: 2, jars the project kept in its own folders with no pom declaring them, copied byte for "
            "byte into the `lib` folder of `shopApp-boot`: `shopApp-boot/lib/vendor-crypto.jar`, "
            "`shopApp-boot/lib/sso-client.jar`; the build connects only those a class of the result needs") in en
    many = record([], {"jars": 40})
    many["carried_jars"] = [f"shopApp-boot/lib/j{i}.jar" for i in range(40)]
    assert "j29.jar` 외 10개." in render_markdown(carry_report(many), "ko")
    assert "j29.jar` (+10 more)" in render_markdown(carry_report(many), "en")


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_record_without_jars_has_no_jar_line(lang):
    out = render_markdown(carry_report(), lang)
    assert "프로젝트 안 jar" not in out and "Project jars" not in out


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_hostile_jar_name_stays_inside_its_span(lang):
    rec = record([], {"jars": 1})
    rec["carried_jars"] = ["shopApp-boot/lib/a`b\n" + "x" * 300 + ".jar"]
    out = render_markdown(carry_report(rec), lang)
    line = next(x for x in out.splitlines() if "shopApp-boot/lib/ab" in x)
    assert "`shopApp-boot/lib/ab " + "x" * 100 in line
    assert "x" * 250 not in line and line.count("`") % 2 == 0


# ------------------------------------------------------------------------------------------- one datasource
def test_without_a_left_list_the_start_up_paragraph_names_three_causes():
    ko = render_markdown(carry_report(record([], CARRIED, LIBS, IMPORTS)), "ko")
    assert "보통 셋 가운데 하나입니다." in ko and "주입받는" not in ko
    en = render_markdown(carry_report(record([], CARRIED, LIBS, IMPORTS)), "en")
    assert "a file outside the project)." in en and "a bean listed below" not in en


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_second_datasource_row_names_nothing_that_stands_in(lang):
    rows = left_rows([("bean", "batchDs", "other-datasource", "org.apache.commons.dbcp2.BasicDataSource", F, "")])
    out = render_markdown(carry_report(record(rows, {"classes": 1, "context_files": 1})), lang)
    if lang == "ko":
        assert "**두 번째 데이터 소스 Bean (1건)**" in out
        assert "결과 프로젝트는 데이터 소스를 하나만 둡니다." in out
        line = next(x for x in out.splitlines() if "`batchDs`" in x)
        assert "대신 쓰는 설정" not in line
    else:
        assert "- `bean:other-datasource` (1): a second datasource: the result keeps exactly one" in out
        assert "application.yml" not in next(x for x in out.splitlines() if "`batchDs`" in x)


KEPT = {"name": "dataSource", "file": "src/main/resources/applicationContext.xml"}


def _kept_report(placeholders: list[str]):
    from sbmig.core.models import PropertyInventory
    rec = record(left_rows(), CARRIED, LIBS, IMPORTS)
    inv = PropertyInventory(placeholders_written=placeholders,
                            placeholder_files=["shopApp-boot/src/main/resources/application.properties"])
    return carry_report(dict(rec, datasource="unresolved", datasource_kept=KEPT), properties=inv)


KEPT_HEAD_KO = ("**DB 연결**: " + guide_ko.DB_MISSING_KO["unresolved"] + " 그래서 `application.yml`에 DB 연결 설정을 넣지 "
                "않았습니다. 대신 원본의 데이터 소스 정의를 그대로 옮겼습니다(이름 `dataSource`, 원본 "
                "`src/main/resources/applicationContext.xml`). 애플리케이션은 이 정의로 DB에 연결합니다. 이 정의가 있는 "
                "동안에는 `spring.datasource` 아래에 넣은 값을 쓰지 않습니다. ")
KEPT_HEAD_EN = ("- Datasource: not configured (unresolved); `application.yml` has no `spring.datasource` keys; the project's "
                "own datasource definition `dataSource` (`src/main/resources/applicationContext.xml`) was carried as "
                "written and the application connects with it; `spring.datasource` values are not used while it is "
                "there; ")


def test_a_kept_definition_with_placeholder_keys_says_the_server_file_is_not_enough():
    r = _kept_report(["jdbc.driver", "jdbc.url"])
    ko = render_markdown(r, "ko")
    assert KEPT_HEAD_KO + guide_ko.KEPT_PLACEHOLDERS_KO in ko
    assert "JNDI, 프로젝트 밖의 파일" not in ko.split("**DB 연결**")[1].split("\n")[0]
    assert "`spring.datasource` 값을 직접 넣어 주세요" not in ko and guide_ko.DATASOURCE_KEPT_KO in ko
    en = render_markdown(r, "en")
    assert (KEPT_HEAD_EN + "values it takes through `${…}` that the project's own files do not define stand in "
            "`application.properties` with the temporary value `__SET_ME__`") in en
    assert "the application does not start without them" not in en
    for out in (ko, en):
        assert "jdbc:" not in out                      # no value of any key


@pytest.mark.parametrize("written", [[], ["spring.datasource.url", "spring.datasource.password"]])
def test_a_kept_definition_without_its_own_placeholder_keys_gets_the_short_form(written):
    r = _kept_report(written)
    ko = render_markdown(r, "ko")
    assert KEPT_HEAD_KO + "이 정의가 쓰는 값은 애플리케이션을 실행하는 곳에 있어야 합니다." in ko
    assert guide_ko.KEPT_PLACEHOLDERS_KO not in ko
    en = render_markdown(r, "en")
    assert KEPT_HEAD_EN + "the values it uses must exist where the application runs" in en and "JNDI, a file" not in en


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_jndi_lookup_row_tells_how_to_connect(lang):
    rows = left_rows([("bean", "dataSource", "replaced", "org.springframework.jndi.JndiObjectFactoryBean", F,
                       "spring.datasource")])
    r = carry_report(dict(record(rows, {"classes": 1, "context_files": 1}), datasource="jndi"))
    out = render_markdown(r, lang)
    if lang == "ko":
        assert guide_ko.JNDI_REPLACED_KO in out
        assert "있어야 시작하므로 `spring.datasource` 값을 직접 넣어 주세요." in out     # DB 문단은 그대로다
    else:
        assert ("a row whose stand-in is `spring.datasource` looked the datasource up in the server's JNDI and the "
                "embedded Tomcat has no JNDI, so it was not carried") in out
        assert "`spring.datasource.jndi-name` takes the original JNDI name" in out
    plain = render_markdown(carry_report(record(left_rows(), CARRIED)), lang)
    assert "jndi-name" not in plain


def test_without_a_kept_definition_the_not_configured_paragraph_stays():
    r = carry_report(dict(record(left_rows(), {"classes": 2, "context_files": 1}), datasource="jndi"))
    ko = render_markdown(r, "ko")
    assert "있어야 시작하므로 `spring.datasource` 값을 직접 넣어 주세요." in ko and "원본의 데이터 소스 정의" not in ko
    en = render_markdown(r, "en")
    assert "keys and the application does not start without them" in en


# ------------------------------------------------------------------------------------------- empty embedded database
OLD_NOT_CONFIGURED_KO = "애플리케이션은 DB 연결 설정이 있어야 시작하므로 `spring.datasource` 값을 직접 넣어 주세요."
OLD_NOT_CONFIGURED_EN = "keys and the application does not start without them"


def test_with_carried_libraries_the_not_configured_paragraph_names_both_cases():
    r = carry_report(dict(record(left_rows(), CARRIED, LIBS), datasource="not_found"))
    ko = render_markdown(r, "ko")
    assert ("**DB 연결**: " + guide_ko.DB_MISSING_KO["not_found"] + " 그래서 `application.yml`에 DB 연결 설정을 넣지 "
            "않았습니다. " + guide_ko.DB_TWO_CASES_KO) in ko
    assert OLD_NOT_CONFIGURED_KO not in ko
    en = render_markdown(r, "en")
    assert ("- Datasource: not configured (not\\_found); `application.yml` has no `spring.datasource` keys: without them "
            "the application does not start, or, when an embedded database (H2, HSQLDB, Derby) is among the carried "
            "libraries, it starts on an empty embedded database and the first query fails; fill them either way") in en
    assert OLD_NOT_CONFIGURED_EN not in en


@pytest.mark.parametrize("rec", [None, "no-library"])
def test_without_a_carried_library_the_not_configured_paragraph_stays(rec):
    conv = info(datasource="not_found") if rec is None else \
        info(**dict(record(left_rows(), {"classes": 2}), datasource="not_found"))
    r = report(conv)
    assert OLD_NOT_CONFIGURED_KO in render_markdown(r, "ko") and guide_ko.DB_TWO_CASES_KO not in render_markdown(r, "ko")
    assert OLD_NOT_CONFIGURED_EN in render_markdown(r, "en") and "empty embedded database" not in render_markdown(r, "en")


# ------------------------------------------------------------------------------------------- own datasource class
def _replaced_report(refs: list[str]):
    rows = left_rows([("bean", f"b{i}", "replaced", "x.Cls", F, ref) for i, ref in enumerate(refs)])
    return carry_report(record(rows, {"classes": 1, "context_files": 1}))


@pytest.mark.parametrize("refs", [["application.yml"], ["spring.datasource"], ["transactionManager", "spring.datasource"]])
def test_a_replaced_datasource_row_warns_about_an_own_datasource_bean(refs):
    r = _replaced_report(refs)
    ko = render_markdown(r, "ko")
    assert ko.count(guide_ko.OWN_DATASOURCE_KO) == 1
    en = render_markdown(r, "en")
    assert en.count(md.OWN_DATASOURCE_EN) == 1
    if "spring.datasource" in refs:
        assert ko.index(guide_ko.JNDI_REPLACED_KO) < ko.index(guide_ko.OWN_DATASOURCE_KO)
        assert en.index("`spring.datasource.jndi-name` takes the original JNDI name") < en.index(md.OWN_DATASOURCE_EN)


def test_a_replaced_group_with_other_stand_ins_only_has_no_datasource_warning():
    r = _replaced_report(["spring-boot transactionManager", "mybatis-spring-boot sqlSessionFactory"])
    assert guide_ko.OWN_DATASOURCE_KO not in render_markdown(r, "ko")
    assert md.OWN_DATASOURCE_EN not in render_markdown(r, "en")
