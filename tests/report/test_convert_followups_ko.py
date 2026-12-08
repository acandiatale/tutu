"""The hand-over lines the conversion step writes (`sbmig/loop/convert.py`: nothing to convert, duplicate request
mappings in the generated controllers, web.xml declarations not carried) have Korean. The English lines are built by the real code."""
from __future__ import annotations

from sbmig.loop import convert as cv
from sbmig.report.i18n import tr_line

DUPLICATES = ["GET /api/order: claimed by OrderController.list and Order2Controller.list",
              "GET /api/a and GET /api/A differ only in case: AController.x, A2Controller.y"]
MANY = [f"POST /api/x{i}: claimed by X.a{i} and Y.b{i}" for i in range(7)]


def lines() -> list[str]:
    """Real follow-ups of the conversion step (also fed to tests/report/test_report_i18n.py)."""
    return [cv.SKIPPED_LINE, cv.duplicate_followup(DUPLICATES), cv.duplicate_followup(MANY),
            cv.web_xml_followup(7, WEBXML_COUNTS), cv.web_xml_followup(1, {"unreadable": 1})]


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
