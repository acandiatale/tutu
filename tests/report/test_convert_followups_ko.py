"""The hand-over lines the conversion step writes (`sbmig/loop/convert.py`: nothing to convert, duplicate request
mappings in the generated controllers, web.xml declarations not carried) have Korean. The English lines are built by the real code."""
from __future__ import annotations

from sbmig.core.models import FrameworkEvidence, FrameworkUse
from sbmig.loop import convert as cv
from sbmig.report.i18n import tr_line

DUPLICATES = ["GET /api/order: claimed by OrderController.list and Order2Controller.list",
              "GET /api/a and GET /api/A differ only in case: AController.x, A2Controller.y"]
MANY = [f"POST /api/x{i}: claimed by X.a{i} and Y.b{i}" for i in range(7)]


def lines() -> list[str]:
    """Real follow-ups of the conversion step (also fed to tests/report/test_report_i18n.py)."""
    return [cv.SKIPPED_LINE, cv.duplicate_followup(DUPLICATES), cv.duplicate_followup(MANY),
            cv.web_xml_followup(7, WEBXML_COUNTS), cv.web_xml_followup(1, {"unreadable": 1}), cv.FORCED_LINE,
            *(cv.chosen_skipped_line(r, 3) for r in CHOSEN), LOOK_ALIKE_LINE, *PLACED, STATIC_LINE, *FW_JAR_LINES,
            FW_DOUBT_LINE, BACKUP_WEBXML_LINE, STRAY_COPY_LINE,
            cv.still_reached_followup(STILL_REACHED)]


# a carried library that still brings the framework into the generated project (v2.1z-ft)
STILL_REACHED = FrameworkUse(evidence=[
    FrameworkEvidence(source="transitive", artifact="com.example.fw:example-fw-core", version="1.2.0", where="pom.xml",
                      via=["com.example.team:team-lib:1.0.0", "com.example.fw:example-fw-core:1.2.0"]),
    FrameworkEvidence(source="direct", artifact="com.example.fw:example-fw-web", where="pom.xml")])
CHOSEN = ("nothing to convert", "nothing readable", "carry off", "nothing to carry")
# the orchestrator's line for a forced conversion with files that only look like framework files (v2.1z-dq)
LOOK_ALIKE_LINE = cv.forced_unreadable_line(4)
# the two sentences of ConvertResult.skipped for files placed by their path (v2.1z-dq part 3)
PLACED = ["DEV/src: 42 Java source(s) outside the Maven source folders were treated as the project's sources",
          "DEV/config/context-main.xml: taken for classpath:spring/context-main.xml by its path; no classpath or web "
          "folder of the tree holds it"]
# two more lines of ConvertResult.skipped (sbmig/fwconvert/pipeline.py, owncarry.py)
STATIC_LINE = "STATIC/css/common.css: lands at the top of the static folder; no resource handler serves it"
BACKUP_WEBXML_LINE = __import__("sbmig.fwconvert.ctxcarry", fromlist=["x"]).BACKUP_WEB_XML_LINE.format(
    file="DEV/config_bak/web.xml")
# a folder holding a copy of a module, which the conversion does not read (sbmig/fwconvert/pipeline.py)
STRAY_COPY_LINE = __import__("sbmig.fwconvert.pipeline", fromlist=["x"]).STRAY_LINE.format(folder="APP/WEB/bin")
FW_JAR_LINES = ["framework library: com.example.fw:example-fw-core:1.0.0: no jar found under its artifact name or "
                "coordinates",
                "framework library: com.example.fw:example-fw-web: no jar found under its artifact name or coordinates "
                "(no version to look it up by)"]
FW_DOUBT_LINE = ("framework library: com.example.team:example-fw: looks like the framework, not confirmed (its jar could "
                 "not be read); carried as it is")
CHOSEN_TAIL = " 올린 그대로 두고 JDK 21, Jakarta만 적용하는 방법과 같이 처리했습니다."
CHOSEN_KO = {
    "nothing to convert": "이 프로젝트에는 사내 프레임워크의 서비스 XML도 SQL 파일도 없고, 이 서버는 그런 프로젝트를 전환하지 "
                          "않도록 설정되어 있습니다.",
    "nothing readable": "이름으로는 프레임워크 파일로 보이는 파일이 3개 있지만 하나도 읽지 못했고, 이 서버는 그런 프로젝트를 "
                        "전환하지 않도록 설정되어 있습니다.",
    "carry off": "이 프로젝트에는 사내 프레임워크의 서비스 XML도 SQL 파일도 없고, 이 서버는 프로젝트의 코드를 옮기지 않도록 "
                 "설정되어 있습니다.",
    "nothing to carry": "이 프로젝트에는 사내 프레임워크의 서비스 XML도 SQL 파일도 없고, 옮길 자바 소스와 화면 파일도 없습니다.",
}


def test_forced_line():
    assert tr_line("ko", cv.FORCED_LINE) == (
        "이 프로젝트에는 사내 프레임워크의 서비스 XML도 SQL 파일도 없어서 서비스 정의로 만든 코드는 없습니다. 프로젝트의 "
        "클래스, 라이브러리, Bean 설정, 화면 파일을 옮겨 Spring Boot 프로젝트로 만들었습니다.")
    assert tr_line("en", cv.FORCED_LINE) == cv.FORCED_LINE


def test_chosen_skipped_lines_name_the_reason_and_no_setting():
    for reason in CHOSEN:
        en = cv.chosen_skipped_line(reason, 3)
        ko = tr_line("ko", en)
        assert ko == "사내 규정으로 전환을 선택했지만 전환하지 않았습니다. " + CHOSEN_KO[reason] + CHOSEN_TAIL, reason
        assert "convert." not in ko and "carry_own" not in ko and "force" not in ko
    # the count of the "nothing readable" variant is the value it is given
    assert "파일이 12개 있지만" in tr_line("ko", cv.chosen_skipped_line("nothing readable", 12))
    # an unknown reason code falls back to the "nothing to convert" sentence, as the engine does
    assert tr_line("ko", cv.chosen_skipped_line("something new")) == tr_line("ko", cv.chosen_skipped_line(CHOSEN[0]))


def test_look_alike_and_placed_lines():
    assert tr_line("ko", LOOK_ALIKE_LINE) == ("이름으로는 프레임워크 파일로 보이는 파일이 4개 있었지만 하나도 프레임워크 "
                                             "파일로 읽지 못해, 그 파일에서는 아무것도 만들지 않았습니다.")
    assert tr_line("ko", PLACED[0]) == "DEV/src: Maven 소스 폴더 밖에 있는 Java 소스 42개도 프로젝트의 소스로 다뤘습니다."
    assert tr_line("ko", PLACED[1]) == ("DEV/config/context-main.xml: 설정이 가리키는 classpath:spring/context-main.xml "
                                       "파일이 클래스패스나 웹 폴더에 없어서, 경로 끝이 같은 이 파일을 그 파일로 보고 "
                                       "옮겼습니다.")


WEBXML_COUNTS = {"filter": 2, "servlet": 1, "listener": 1, "error-page": 1, "session-timeout": 1, "context-param": 1}


def test_nothing_to_convert_line():
    ko = tr_line("ko", cv.SKIPPED_LINE)
    assert ko == ("사내 규정 전환은 하지 않았습니다. 이 프로젝트에는 사내 프레임워크의 서비스 XML도 SQL 파일도 없어서, 올린 "
                  "그대로 두고 JDK 21, Jakarta만 적용하는 방법과 같이 처리했습니다.")
    assert tr_line("en", cv.SKIPPED_LINE) == cv.SKIPPED_LINE


def test_duplicate_mappings_line_names_every_address_and_handler():
    ko = tr_line("ko", cv.duplicate_followup(DUPLICATES))
    assert ko.startswith("사내 규정 전환으로 만든 컨트롤러에 여러 메서드가 함께 받는 주소가 2건 있습니다. 메서드를 하나만 "
                         "남기기 전에는 애플리케이션이 시작하지 않으니")
    assert "`GET /api/order`(`OrderController.list`, `Order2Controller.list`)" in ko
    assert "대소문자만 다른 `GET /api/a`, `GET /api/A`(AController.x, A2Controller.y)" in ko
    assert "claimed by" not in ko and "differ only" not in ko


def test_duplicate_mappings_line_cap_reads_in_korean():
    ko = tr_line("ko", cv.duplicate_followup(MANY))
    assert "주소가 7건 있습니다" in ko and ko.endswith("; 외 2건.") and "more" not in ko
    assert "`POST /api/x4`(`X.a4`, `Y.b4`)" in ko and "x5" not in ko


def test_web_xml_line_counts_by_kind_in_korean_and_points_to_the_section():
    en = cv.web_xml_followup(7, WEBXML_COUNTS)
    assert en.startswith(cv.WEBXML_LINE_HEAD)
    assert "(filter 2, servlet 1, listener 1, error-page 1, session-timeout 1, context-param 1)" in en
    ko = tr_line("ko", en)
    assert ko == ("원본 프로젝트의 web.xml에 선언된 설정 7건(필터 2건, 서블릿 1건, 리스너 1건, 오류 페이지 1건, 세션 만료 "
                  "시간 1건, 컨텍스트 설정 1건)이 결과 프로젝트에는 없습니다. 빌드는 이 설정 없이도 통과하므로 차이는 "
                  "애플리케이션을 실행할 때에만 드러납니다. 위 사내 규정 전환 안내의 「옮기지 않은 web.xml 설정」에서 "
                  "종류별 목록을 확인해 주세요.")
    assert "읽지 못한 파일 1건" in tr_line("ko", cv.web_xml_followup(1, {"unreadable": 1}))
    assert cv.web_xml_followup(0, {}) == ""


def test_static_and_framework_jar_lines():
    assert tr_line("ko", STATIC_LINE) == ("STATIC/css/common.css: 웹 루트 밖에 있는 정적 파일이라 폴더 구조 없이 정적 파일 "
                                         "폴더 맨 위에 두었습니다. 이 파일을 내려주는 주소는 아직 없습니다.")
    assert tr_line("ko", FW_JAR_LINES[0]) == ("프레임워크 라이브러리(com.example.fw:example-fw-core:1.0.0): 아티팩트 이름이나 "
                                             "좌표로 jar 파일을 찾지 못했습니다.")
    assert tr_line("ko", FW_JAR_LINES[1]).endswith("찾지 못했습니다. 버전이 적혀 있지 않아 찾을 수 없었습니다.")
    assert tr_line("ko", FW_DOUBT_LINE) == ("라이브러리(com.example.team:example-fw): 이름이 사내 프레임워크와 비슷하지만 그 jar "
                                              "파일을 읽지 못해 프레임워크의 옛 빌드인지 확인하지 못했습니다. 결과 프로젝트에 그대로 "
                                              "넣었습니다.")


def test_backup_web_xml_line():
    assert tr_line("ko", BACKUP_WEBXML_LINE) == ("DEV/config_bak/web.xml: 백업 폴더로 보이는 곳에 있는 web.xml 파일이라 읽지 "
                                                "않았습니다. WEB-INF 밖에 있는 다른 web.xml 파일을 읽었습니다.")
