"""The other classpath files in both reports (docs/INTERFACES.md "v2.1z-ec"): the count line with the names, the
logging sentence once, the wider values sentence, one group per reason with the exact number, and the hand-over line in
Korean."""
from __future__ import annotations

from sbmig.fwconvert import carry
from sbmig.report import guide_ko, render_markdown
from sbmig.report import markdown as md
from sbmig.report.i18n import tr_line

from .test_convert_carry_report import CARRIED, IMPORTS, LIBS, carry_report, record
from .test_framework_conversion_report import TITLE, section
from .test_report_i18n import _wording_problems

RES = "shopApp-boot/src/main/resources"
FILES = ["codes.properties", "ehcache.xml", "logback.xml", "rules/parcel-rules.xml"]


def _rec(limit_total: int = 0, carried: dict | None = None, logging=("logback.xml",)) -> dict:
    rows = [carry.LeftRow("resource", "application.properties", "excluded", file="src/application.properties",
                          ref="application*.properties"),
            carry.LeftRow("resource", "logback.xml", "collision", file="WebContent/WEB-INF/classes/logback.xml",
                          ref="src/logback.xml")]
    rows += [carry.LeftRow("resource", f"d/f{i}.txt", "limit", file=f"src/d/f{i}.txt") for i in range(3)]
    rec = record(rows, carried if carried is not None else {**CARRIED, "resources": 4}, LIBS, IMPORTS)
    rec["carried_resources"] = [f"{RES}/{x}" for x in FILES]
    rec["carried_logging"] = list(logging)
    if limit_total:
        rec["own_left_counts"]["resource:limit"] = limit_total
        rec["own_left_listed"] = {"resource:limit": 3}
        rec["own_left_total"] += limit_total - 3
    return rec


def test_english_lists_the_files_names_the_logging_file_once_and_widens_the_values_sentence():
    en = render_markdown(carry_report(_rec(limit_total=40)), "en")
    assert ("- Other classpath files: 4, files of the project's classpath folders that no bean definition file names, "
            "copied byte for byte to the same classpath path of `shopApp-boot`: `codes.properties`, `ehcache.xml`, "
            "`logback.xml`, `rules/parcel-rules.xml`") in en
    assert en.count("The logging configuration `logback.xml` was carried as written.") == 1
    assert ("Values written in the carried bean definition, properties and other classpath files, passwords included, "
            "are in the result as they were in the upload") in en
    assert "Values written in the carried bean definition and properties files" not in en
    assert "- `resource:limit` (40): the carry's limit on the number or the total size" in en
    assert "  - (+37 more; `convert/carry.json` lists the first 3)" in en
    assert "- `resource:excluded` (1): a classpath file whose name the result must not take" in en
    assert "reads by itself" not in en


def test_korean_reads_as_the_guide_and_says_each_thing_once():
    ko = section(render_markdown(carry_report(_rec(limit_total=40)), "ko"), TITLE)
    line = ("- 그 밖의 클래스패스 파일 4개: Bean 설정 파일이 이름을 적지 않은, 프로젝트의 클래스패스 폴더에 있던 파일을 "
            "모듈(`shopApp-boot`)의 같은 클래스패스 경로에 그대로 옮겼습니다. 옮긴 파일: `codes.properties`, `ehcache.xml`, "
            "`logback.xml`, `rules/parcel-rules.xml`.")
    assert line in ko
    logging = ("로그 설정 파일(`logback.xml`)도 적힌 그대로 옮겼습니다. 이 파일이 가리키는 클래스나 경로(결과 프로젝트에 없는 "
               "라이브러리의 클래스, 예전 서버의 폴더 등)는 결과에 없을 수 있으니, 처음 시작할 때 로그가 어디에 남는지 확인해 "
               "주세요.")
    assert ko.count(logging) == 1
    assert "옮긴 Bean 설정 파일, properties 파일, 그 밖의 클래스패스 파일에 적힌 값은 비밀번호까지" in ko
    assert "**개수나 전체 크기 한도 때문에 옮기지 않은 클래스패스 파일 (40건)**" in ko
    assert "**결과에 옮기지 않기로 정해 둔 이름의 파일 (1건)**" in ko
    assert "스스로 읽는 파일" not in ko
    for text in (line, logging):
        assert not _wording_problems(text), text


def test_without_logging_or_resources_nothing_new_is_said():
    en = render_markdown(carry_report(_rec(logging=())), "en")
    assert "logging configuration" not in en
    plain = render_markdown(carry_report(record([], CARRIED, LIBS, IMPORTS)), "en")
    assert "Other classpath files" not in plain and "other classpath files" not in plain
    assert "Values written in the carried bean definition and properties files, passwords included" in plain
    ko = render_markdown(carry_report(record([], CARRIED, LIBS, IMPORTS)), "ko")
    assert "그 밖의 클래스패스 파일" not in ko


def test_the_hand_over_line_names_the_kind_in_korean():
    line = carry.left_line(3, {"resource:excluded": 2, "class:uses-framework": 1})
    assert line == ("own code not carried over: 3 items (1 class, 2 resource); the conversion section lists them")
    assert "클래스패스 파일 2건" in tr_line("ko", line)


def test_every_resource_reason_has_both_sentences():
    for why in carry.WHY[carry.KIND_RESOURCE]:
        key = f"resource:{why}"
        assert key in md.CARRY_WHY_EN and key in guide_ko.CARRY_WHY_KO


def test_the_collision_sentences_cover_a_file_folder_clash_and_the_new_reasons_read_well():
    assert "or a folder of this path is a file there" in md.CARRY_WHY_EN["resource:collision"]
    assert "이미 다른 파일이나 폴더가 있어서" in guide_ko.CARRY_WHY_KO["resource:collision"][1]
    assert guide_ko.CARRY_WHY_KO["resource:datasource-copy"][0] == "DB 접속 설정 파일로 보이는 파일"
    # S2: the sentence covers the same bytes, the password key and the same classpath path in another folder
    ko = guide_ko.CARRY_WHY_KO["resource:datasource-copy"][1]
    assert "내용이 같거나" in ko and "키를 적어 두었거나" in ko and "같은 클래스패스 경로" in ko and "한 번 더" not in ko
    en = md.CARRY_WHY_EN["resource:datasource-copy"]
    assert "same bytes" in en and "defines a key the password came from" in en and "in another folder" in en
    assert guide_ko.CARRY_WHY_KO["resource:skipped-folder"][0] == "이름 때문에 읽지 않은 폴더"
    for key in ("resource:collision", "resource:datasource-copy", "resource:skipped-folder"):
        title, sentence, label = guide_ko.CARRY_WHY_KO[key]
        assert not _wording_problems(f"{title}. {sentence} {label}"), key


def test_the_korean_logging_sentence_does_not_repeat_the_not_started_paragraph():
    ko = section(render_markdown(carry_report(_rec()), "ko"), TITLE)
    start = ko.index("로그 설정 파일(")
    assert "시작해 보지 않았" not in ko[start:ko.index("\n", start)]
