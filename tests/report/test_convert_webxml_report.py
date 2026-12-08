"""Both reports tell what the source web.xml declared and the generated project does not have (docs/INTERFACES.md
"v2.1z-dm"): the Korean guide's 「옮기지 않은 web.xml 설정」 inside the conversion block, its first conversion item in
「확인해 주세요」, the English "web.xml declarations not carried". A conversion without rows renders as before."""
from __future__ import annotations

import re

from sbmig.fwconvert import webxml_left as wl
from sbmig.loop import convert as cv
from sbmig.report import render_markdown
from sbmig.report.guide_ko import WEBXML_LEFT_TITLE, WEBXML_NOTES_KO, web_xml_left_lines
from sbmig.report.markdown import FLAG_HELP, WEB_XML_LEFT_TITLE
from sbmig.report.markdown import web_xml_left_lines as en_lines

from .test_framework_conversion_report import TITLE, info, report, section
from .test_report_i18n import _wording_problems

F = "WebContent/WEB-INF/web.xml"


def rows() -> list[dict[str, str]]:
    r = wl._row
    return [r("filter", F, name="loginCheck", cls="com.example.shop.web.LoginCheckFilter", mapping="/secure/*",
              params="apiKey", source="src/main/java/com/example/shop/web/LoginCheckFilter.java"),
            r("servlet", F, name="dispatcher", cls="org.springframework.web.servlet.DispatcherServlet",
              mapping="*.do", params="contextConfigLocation", note=wl.NOTE_BOOT_OWN),
            r("listener", F, cls="com.example.shop.web.StartupListener"),
            r("error-page", F, name="404", mapping="/WEB-INF/error/404.jsp"),
            r("session-timeout", F, name="30"),
            r("context-param", F, name="dbPassword"),
            r("security", F, name="2", note="login-config FORM"),
            r("mime-mapping", F, name="xlsx", mapping="application/vnd.ms-excel"),
            r("unreadable", "admin/WEB-INF/web.xml", note=wl.NOTE_LENIENT)]


def _counts(rs):
    out: dict[str, int] = {}
    for x in rs:
        out[x["kind"]] = out.get(x["kind"], 0) + 1
    return out


def webxml_report(rs=None, total=None, **kw):
    rs = rows() if rs is None else rs
    total = len(rs) if total is None else total
    line = cv.web_xml_followup(total, _counts(rs))
    kw.setdefault("flags", ["tests-not-compiled", "framework-converted", cv.FLAG_WEBXML])
    return report(info(web_xml=rs, web_xml_total=total), manual_followups=[line, "web.xml not migrated"], **kw)


def _ko_section(md: str) -> str:
    start = md.index(f"### {WEBXML_LEFT_TITLE}")
    return md[start:md.index("\n### ", start + 5)]


def test_korean_section_sits_in_the_conversion_block_before_the_hand_over_items():
    md = render_markdown(webxml_report(), "ko")
    block = section(md, TITLE)
    assert f"### {WEBXML_LEFT_TITLE}" in block
    assert block.index("**DB 연결**") < block.index(WEBXML_LEFT_TITLE) < block.index("### 직접 확인해 주세요")


def test_korean_table_lists_every_row_in_owner_words():
    s = _ko_section(render_markdown(webxml_report(), "ko"))
    assert "| 종류 | 이름 | 클래스 | 적용 주소 | 원본 위치 |" in s
    body = [ln for ln in s.splitlines() if ln.startswith("| ") and not ln.startswith("| 종류")]
    assert [ln.split(" | ")[0][2:] for ln in body] == ["필터", "서블릿", "리스너", "오류 페이지", "세션 만료 시간",
                                                       "컨텍스트 설정", "보안 설정", "파일 형식(MIME)", "읽지 못한 파일"]
    assert ("| 필터 | `loginCheck` (설정 이름: `apiKey`) | `com.example.shop.web.LoginCheckFilter` | `/secure/*` | "
            f"`{F}`, 클래스 원본 `src/main/java/com/example/shop/web/LoginCheckFilter.java` |") in s
    assert WEBXML_NOTES_KO[wl.NOTE_BOOT_OWN] in body[1]
    assert "| 오류 코드 404 |" in body[3] and "| 30분 |" in body[4] and "보안 제약 2건, 로그인 방식 `FORM`" in body[6]
    assert "확장자 `xlsx`, 형식 `application/vnd.ms-excel`" in body[7]
    assert WEBXML_NOTES_KO[wl.NOTE_LENIENT] in body[8] and "`admin/WEB-INF/web.xml`" in body[8]
    for x in ("web.xml이 없습니다", "애플리케이션을 실행할 때에만 드러납니다", "`jakarta.servlet`", "원본 프로젝트에서 가져온",
              "등록에 쓰는 클래스는 필터 `FilterRegistrationBean`, 서블릿 `ServletRegistrationBean`, 리스너 "
              "`ServletListenerRegistrationBean`, 오류 페이지 `ErrorPageRegistrar`입니다.",
              "세션 만료 시간은 애플리케이션 설정 파일에 지정합니다.",
              "표의 주소와 경로는 원본 프로젝트 기준입니다.",
              "다음 종류만 담았습니다: 필터, 서블릿, 리스너, 오류 페이지, 세션 만료 시간, 시작 페이지, 컨텍스트 설정, 보안 설정, "
              "자원 참조, 파일 형식(MIME). 그 밖의 선언은 읽지 않았으니 원본 web.xml에서 확인해 주세요."):
        assert x in s, x
    assert "오류 페이지와 세션 만료 시간은" not in s                # an error page is not a setting in Spring Boot
    lead = s.split("\n\n")[1]
    assert "원본 프로젝트 기준" not in lead and "다음 종류만" not in lead      # the scope sentences close the section
    prose = [ln for ln in s.splitlines() if ln and not ln.startswith(("|", "#"))]
    bad = {ln: p for ln in prose if (p := _wording_problems(ln))}
    assert not bad, bad
    for ln in prose:
        assert not re.search(r"server\.|spring\.|\.properties|/Users/|/tmp/", ln), ln


def test_every_note_the_collector_writes_has_korean():
    notes = {v for k, v in vars(wl).items() if k.startswith("NOTE_")}
    assert notes == set(WEBXML_NOTES_KO)
    for ko in WEBXML_NOTES_KO.values():
        assert not _wording_problems(ko), ko


def test_a_capped_list_says_how_many_are_shown():
    s = _ko_section(render_markdown(webxml_report(total=250), "ko"))
    assert (f"전체 250건 가운데 필터, 서블릿, 리스너를 먼저 담아 {len(rows())}건만 보여 드립니다. 나머지는 원본 web.xml에서 "
            "확인해 주세요.") in s
    en = "\n".join(en_lines(webxml_report(total=250)))
    assert f"### {WEB_XML_LEFT_TITLE} (250, {len(rows())} in this report; the rest is in the source web.xml)" in en


def test_the_first_conversion_item_of_the_checks_points_to_the_section_with_counts():
    md = render_markdown(webxml_report(), "ko")
    checks = section(md, "## 확인해 주세요")
    items = [ln for ln in checks.splitlines() if re.match(r"^\d+\. ", ln)]
    assert items[0].startswith(f"1. **{WEBXML_LEFT_TITLE}** — 원본 프로젝트의 web.xml에 선언된 설정 9건(필터 1건, ")
    assert "「옮기지 않은 web.xml 설정」" in items[0]
    assert items[1].startswith("2. **사내 규정 전환에서 확인할 곳")
    assert "framework conversion:" not in checks


def test_english_section_holds_the_same_rows():
    md = render_markdown(webxml_report(), "en")
    block = section(md, "## Framework conversion")
    assert f"### {WEB_XML_LEFT_TITLE} (9)" in block
    assert block.index("- Then:") < block.index(WEB_XML_LEFT_TITLE) < block.index("### Conversion hand-over items")
    assert ("| filter | `loginCheck` | `com.example.shop.web.LoginCheckFilter` | `/secure/*` | `apiKey` | "
            f"`{F}` | `src/main/java/com/example/shop/web/LoginCheckFilter.java` | - |") in block
    assert f"| {wl.NOTE_BOOT_OWN} |" in block
    assert "| 30 minutes |" in block and "| 2 security-constraint(s) |" in block
    assert "- `webxml-not-carried`:" in md
    for x in ("Addresses and paths in the table are those of the source project",
              "declaration only: filter, servlet, listener, error-page, session-timeout, welcome-file, context-param, "
              "security, resource-ref, mime-mapping; any other declaration of the file was not read",
              "`FilterRegistrationBean`, `ServletRegistrationBean`, `ServletListenerRegistrationBean` and "
              "`ErrorPageRegistrar`; the session timeout is a setting"):
        assert x in block, x
    assert cv.FLAG_WEBXML in FLAG_HELP


def test_no_rows_no_section_and_the_reports_render_as_without_the_fields():
    plain = info()
    empty = info(web_xml=[], web_xml_total=0)
    assert plain.model_dump() == empty.model_dump()
    assert web_xml_left_lines(report(empty)) == [] and en_lines(report(empty)) == []
    for lang in ("ko", "en"):
        a = render_markdown(report(plain), lang)
        b = render_markdown(report(empty), lang)
        assert a == b
        assert WEBXML_LEFT_TITLE not in a and WEB_XML_LEFT_TITLE not in a and cv.FLAG_WEBXML not in a


def test_project_text_cannot_break_the_tables():
    rs = [wl._row("filter", "a|b/WEB-INF/web.xml", name="x|y`z", cls="com.example.A|B", mapping="/a|b",
                  params="p|q")]
    for lang in ("ko", "en"):
        md = render_markdown(webxml_report(rs), lang)
        line = next(ln for ln in md.splitlines() if "com.example.A" in ln)
        assert line.count(" | ") == (4 if lang == "ko" else 7), line


def test_the_shared_words_agree_across_modules():
    from sbmig.report.guide_ko import WEBXML_LOGIN_HEAD
    from sbmig.report.i18n import WEBXML_KIND_KO
    assert cv.WEBXML_SECTION == WEB_XML_LEFT_TITLE
    assert WEBXML_LOGIN_HEAD == wl.LOGIN_NOTE
    assert tuple(WEBXML_KIND_KO) == wl.KINDS
    from sbmig.report.markdown import WEB_XML_KINDS
    assert WEB_XML_KINDS == wl.KINDS
