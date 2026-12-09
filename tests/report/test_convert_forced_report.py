"""Both reports of mode `convert` after docs/INTERFACES.md "v2.1z-dq": a forced conversion (no service XML and no SQL
file of the framework) says that nothing was generated from service definitions, hides the empty service counts and
says where the names came from; a run whose conversion was chosen and not done says so at the head of the framework
block instead of "JDK 21 and Jakarta only"; files the conversion placed by their path are listed apart from the
files it did not read."""
from __future__ import annotations

from sbmig.loop import convert as cv
from sbmig.report import guide_ko
from sbmig.report.markdown import framework_conversion_lines as en_lines
from sbmig.report.markdown import framework_lines

from .test_convert_followups_ko import PLACED
from .test_framework_conversion_report import info, report
from .test_framework_scope import DIRECT, _report, _use

ZERO_COUNTS = {"services": 0, "mappers": 0, "statements": 0, "java_files": 2, "jsp": 12, "static": 40,
               "js_rewritten": 0, "pages": 3}


def forced(**kw):
    base = dict(forced=True, names_from="top pom APP/pom.xml", counts=ZERO_COUNTS, queue=[], queue_total=0,
                unexposed=[], errors=[], skipped=[*PLACED, "page: dashboard: no JSP"])
    base.update(kw)
    return report(info(**base), manual_followups=[cv.FORCED_LINE, "web.xml not migrated"])


# ------------------------------------------------------------------------------- a forced conversion
def test_korean_guide_of_a_forced_conversion():
    text = "\n".join(guide_ko.framework_conversion_lines(forced()))
    assert ("이 프로젝트에는 Example 프레임워크의 서비스 XML도 SQL 파일도 없어서 서비스 정의로 만든 코드는 없습니다. 대신 "
            "프로젝트의 클래스, 라이브러리, Bean 설정, 화면 파일을 옮겨 Spring Boot 프로젝트로 만들었습니다.") in text
    assert "서비스 XML과 SQL 파일에서 새로 만들었" not in text
    assert "패키지와 프로젝트 이름은 `APP/pom.xml`에서 가져왔습니다." in text
    # no zero row reads as a failure
    assert "| 서비스 |" not in text and "| SQL 문 |" not in text and "| 0 |" not in text
    assert "| 화면(JSP) | 12 |" in text
    for word in ("실패", "미완료", "0개", "0건"):
        assert word not in text, word
    # placed files have their own list, in Korean; the rest stays under 읽지 않은 파일
    placed = text.split(f"### {guide_ko.PLACED_TITLE_KO}", 1)[1].split("### ", 1)[0]
    assert "- DEV/src: Maven 소스 폴더 밖에 있는 Java 소스 42개도 프로젝트의 소스로 다뤘습니다." in placed
    assert "treated as" not in text and "taken for" not in text
    not_read = text.split("### 읽지 않은 파일", 1)[1]
    assert "page: dashboard: no JSP" in not_read and "DEV/src" not in not_read
    # names the guide gives no setting
    assert "convert." not in text and "names_from" not in text


def test_korean_guide_names_the_source_of_the_names_only_for_a_top_pom():
    for src in ("root pom", "convert.package_root", ""):
        text = "\n".join(guide_ko.framework_conversion_lines(forced(names_from=src)))
        assert "가져왔습니다" not in text and "convert.package_root" not in text, src


def test_the_forced_hand_over_line_is_not_repeated_in_the_check_list():
    items = "\n".join(guide_ko.check_items(forced()))
    assert "서비스 정의로 만든 코드는 없습니다" not in items and "web.xml not migrated" in items


def test_english_section_of_a_forced_conversion():
    text = "\n".join(en_lines(forced()))
    assert ("The project has no service XML and no SQL file of the framework, so nothing was generated from service "
            "definitions: the project's classes, libraries, bean settings and pages were carried over") in text
    assert "were generated from the service XML" not in text
    assert "- Names taken from: the top pom `APP/pom.xml` (the project has no root pom)" in text
    assert "- Counts: java\\_files 2, jsp 12, static 40, pages 3" in text
    assert "### Files placed without a declared location (2)" in text and "### Files not read (1)" in text
    assert "failed" not in text.lower()


def test_english_names_from_of_an_ordinary_conversion():
    r = report(info(names_from="root pom"))
    assert "- Names taken from: the root pom" in "\n".join(en_lines(r))
    r = report(info(names_from="convert.package_root"))
    assert "the setting `convert.package_root`" in "\n".join(en_lines(r))
    # without the field nothing is printed and the counts keep their zero rows
    r = report(info(counts={"services": 0, "jsp": 1}))
    text = "\n".join(en_lines(r))
    assert "Names taken from" not in text and "- Counts: services 0, jsp 1" in text
    assert "| 서비스 | 0 |" in "\n".join(guide_ko.framework_conversion_lines(r))


# ------------------------------------------------------------------- a chosen conversion that was not done
def skipped(reason: str):
    return _report(_use(DIRECT, name="Example"), framework_mode="convert",
                   manual_followups=[cv.chosen_skipped_line(reason, 2), "other line"])


def test_framework_block_of_a_chosen_and_skipped_conversion():
    for reason in ("nothing to convert", "nothing readable", "carry off", "nothing to carry"):
        r = skipped(reason)
        ko = framework_lines(r, "ko")
        assert ko[2] == "**사내 규정으로 전환을 선택했지만 전환하지 않았습니다. " + ko[2].split("않았습니다. ", 1)[1]
        assert ko[2].endswith("올린 그대로 두고 JDK 21, Jakarta만 적용하는 방법과 같이 처리했습니다.**")
        assert not any("JDK 21, Jakarta만 적용합니다" in x for x in ko)
        en = framework_lines(r, "en")
        assert en[2] == ("**The conversion to a generated Spring Boot project was chosen for this run but not done: the "
                         "project was left as uploaded and got JDK 21 and Jakarta only (the reason is in Manual "
                         "follow-ups).**")
        assert not any("get JDK 21 and Jakarta only" in x for x in en)
        # the Korean head says it, so the check list does not say it again; the English list keeps the line
        items = "\n".join(guide_ko.check_items(r))
        assert "전환을 선택했지만" not in items and "other line" in items


def test_an_unchosen_skip_keeps_the_scope_sentence():
    r = _report(_use(DIRECT, name="Example"), framework_mode="convert", manual_followups=[cv.SKIPPED_LINE])
    assert "**Example 프레임워크는 JDK 21, Jakarta만 적용합니다.**" in framework_lines(r, "ko")
    assert any("사내 규정 전환" in x for x in guide_ko.check_items(r))


# ------------------------------------------------------- review round 1: controllers, flag, placed lines
from sbmig.fwconvert import carry as fwcarry  # noqa: E402
from sbmig.report import markdown as md  # noqa: E402

from .test_convert_carry_report import record  # noqa: E402
from .test_convert_followups_ko import BACKUP_WEBXML_LINE, FW_JAR_LINES, STATIC_LINE  # noqa: E402

WEB_LAYER = ("context", "DEV/config/web/app-servlet.xml", "web-layer", "", "", "")


def controllers(refs, web_layer=True, forced_run=True, pages=3):
    spec = [("class", f"com.example.web.C{i}", "not-scanned", "", f"app-boot/src/main/java/C{i}.java", ref)
            for i, ref in enumerate(refs)]
    spec.append(("class", "com.example.util.Plain", "not-scanned", "", "x/Plain.java", "@Component"))
    if web_layer:
        spec.append(WEB_LAYER)
    rows = [fwcarry.LeftRow(kind=k, name=n, why=w, cls=c, file=f, ref=r) for k, n, w, c, f, r in spec]
    rec = record(rows, {"classes": 5})
    counts = {**ZERO_COUNTS, "pages": pages}
    return report(info(forced=forced_run, counts=counts, queue=[], queue_total=0, unexposed=[], errors=[], **rec),
                  manual_followups=[cv.FORCED_LINE] if forced_run else [])


KO_HEAD = ("프로젝트가 직접 만든 컨트롤러 {n}개는 결과 프로젝트에 옮겼지만 아직 Bean으로 등록되지 않습니다. 그래서 이 컨트롤러가 "
           "받던 주소는 지금 결과에서 응답하지 않습니다.")
KO_WHY = ("컨트롤러를 찾던 설정이 화면 처리용 Bean 설정 파일에 있었고, 그 파일은 옮기지 않았기 때문입니다. 아래 「옮겼지만 Bean으로 "
          "등록되지 않는 클래스」와 「옮기지 않은 원본 코드와 설정」의 화면 처리용 Bean 설정 파일을 확인해 주세요.")
EN_HEAD = ("{n} controller class(es) of the project were carried but are not registered as beans, so the addresses they "
           "served do not answer in the result.")
EN_WHY = "The dispatcher's context file that scanned them is not carried (rows `context:web-layer`)."


def test_forced_head_names_controllers_that_do_not_answer():
    refs = ["@Controller", "RestController", "@org.springframework.stereotype.Controller"]
    for n in (1, 3):
        r = controllers(refs[:n])
        ko, en = "\n".join(guide_ko.framework_conversion_lines(r)), "\n".join(en_lines(r))
        lead = ko.split("\n\n")[1]
        assert KO_HEAD.format(n=n) + " " + KO_WHY in lead
        assert lead.index("Spring Boot 프로젝트로 만들었습니다.") < lead.index(KO_HEAD.format(n=n)) < lead.index("화면 파일(JSP")
        assert EN_HEAD.format(n=n) + " " + EN_WHY in en
    # without a web-layer row the reason is left out and only the list is named
    r = controllers(refs[:1], web_layer=False)
    ko, en = "\n".join(guide_ko.framework_conversion_lines(r)), "\n".join(en_lines(r))
    assert KO_HEAD.format(n=1) + " 아래 「옮겼지만 Bean으로 등록되지 않는 클래스」를 확인해 주세요." in ko
    assert "화면 처리용 Bean 설정 파일에 있었고" not in ko
    assert EN_HEAD.format(n=1) in en and EN_WHY not in en
    # no controller among the rows, or a conversion that is not forced: no sentence
    for r in (controllers([]), controllers(refs, forced_run=False)):
        assert md.forced_controllers_left(r) == 0
        assert "응답하지 않습니다" not in "\n".join(guide_ko.framework_conversion_lines(r))
        assert "do not answer" not in "\n".join(en_lines(r))


def test_not_registered_group_of_a_forced_run_names_only_page_controllers():
    group = "\n".join(guide_ko.framework_conversion_lines(controllers(["@Controller"])))
    assert ("필요한 클래스는 직접 등록해 주세요. JSP 화면을 보여 주려고 새로 만든 화면 컨트롤러가 있으니, 그 컨트롤러와 같은 "
            "주소를 받는지 확인한 뒤 등록해 주세요.") in group
    assert "새로 만든 컨트롤러와 주소가 겹칠 수" not in group
    group = "\n".join(guide_ko.framework_conversion_lines(controllers(["@Controller"], pages=0)))
    assert "필요한 클래스는 직접 등록해 주세요.\n" in group and "화면 컨트롤러가 있으니" not in group
    # a conversion that is not forced keeps the sentence (the goldens pin it too)
    plain = "\n".join(guide_ko.framework_conversion_lines(controllers(["@Controller"], forced_run=False)))
    assert "원본 화면 주소를 받는 컨트롤러는 새로 만든 컨트롤러와 주소가 겹칠 수 있으니 확인한 뒤 등록해 주세요." in plain


def test_flag_convert_forced_has_a_sentence_in_both_languages():
    en = md.flag_help("convert-forced", "en")
    assert en and en.startswith("the project has no service XML and no SQL file of the framework")
    assert md.flag_help("convert-forced", "ko") == (
        "이 프로젝트에는 프레임워크의 서비스 XML과 SQL 파일이 없어서, 서비스 정의로 코드를 만들지 않고 프로젝트의 클래스, "
        "라이브러리, Bean 설정, 화면 파일만 옮겨 전환했습니다. 자세한 내용은 보고서 맨 위의 전환 안내에 있습니다.")


def test_static_and_framework_jar_lines_are_listed_in_korean():
    r = forced(skipped=[*PLACED, STATIC_LINE, *FW_JAR_LINES, "page: dashboard: no JSP"])
    ko = "\n".join(guide_ko.framework_conversion_lines(r))
    placed = ko.split(f"### {guide_ko.PLACED_TITLE_KO}", 1)[1].split("### ", 1)[0]
    assert "- STATIC/css/common.css: 웹 루트 밖에 있는 정적 파일이라 폴더 구조 없이 정적 파일 폴더 맨 위에 두었습니다." in placed
    not_read = ko.split("### 읽지 않은 파일", 1)[1]
    assert "한국어로 옮기지 못한 이유는 원문 그대로 적었습니다." in not_read
    assert "프레임워크 라이브러리(com.example.fw:example-fw-core:1.0.0)" in not_read and "no jar found" not in ko
    assert "lands at the top" not in ko and "- page: dashboard: no JSP" in not_read
    en = "\n".join(en_lines(r))
    assert f"### {md.PLACED_TITLE} (3)" in en and "### Files not read (3)" in en
    # a list that holds only lines without a Korean form keeps its lead
    only = "\n".join(guide_ko.framework_conversion_lines(forced(skipped=["page: dashboard: no JSP"])))
    assert "이유는 원문 그대로 적었습니다." in only and "한국어로 옮기지 못한" not in only


def test_not_read_lead_follows_what_is_translated():
    def lead(rows):
        text = "\n".join(guide_ko.framework_conversion_lines(forced(skipped=rows)))
        return text.split("### 읽지 않은 파일\n\n", 1)[1].split("\n", 1)[0]
    assert lead(FW_JAR_LINES[:1]) == "전환하면서 읽지 않았거나 결과에 넣지 않은 파일입니다."
    assert lead([FW_JAR_LINES[0], BACKUP_WEBXML_LINE]) == "전환하면서 읽지 않았거나 결과에 넣지 않은 파일입니다."
    assert lead(["page: x: no JSP"]).endswith(" 이유는 원문 그대로 적었습니다.")
    assert lead([*FW_JAR_LINES[:1], "page: x: no JSP"]).endswith(" 한국어로 옮기지 못한 이유는 원문 그대로 적었습니다.")


def test_forced_head_says_only_what_the_screen_counts_show():
    def head(counts):
        r = forced(counts=counts)
        return "\n".join(guide_ko.framework_conversion_lines(r)).split("\n\n")[1], "\n".join(en_lines(r))
    ko, en = head(ZERO_COUNTS)                                   # pages and static files, no script rewritten
    assert ko.endswith("화면 파일(JSP, JS, CSS, 이미지)은 복사했습니다.") and "ajax" not in ko and "JSP 경로" not in ko
    assert "; the screen files were copied." in en and "ajax addresses" not in en and "JSP paths" not in en
    ko, en = head({**ZERO_COUNTS, "js_rewritten": 2})
    assert ko.endswith("화면 파일(JSP, JS, CSS, 이미지)은 복사했고, 스크립트 2개에 있는 ajax 호출 주소를 새 구조에 맞게 "
                       "고쳤습니다.")
    assert "the screen files were copied and the ajax addresses of 2 script file(s) were rewritten." in en
    ko, en = head({"java_files": 2, "pages": 0})                 # no screen file at all
    assert "화면 파일" not in ko and "라이브러리, Bean 설정을 옮겨 Spring Boot 프로젝트로 만들었습니다." in ko
    assert "bean settings were carried over." in en and "screen files" not in en and "pages were carried" not in en
    # a conversion that is not forced keeps its sentence
    plain = "\n".join(guide_ko.framework_conversion_lines(report(info())))
    assert "화면 파일(JSP, JS, CSS, 이미지)은 복사하고, 그 안의 ajax 호출 주소와 JSP 경로를 새 구조에 맞게 고쳤습니다." in plain


def test_checklist_names_the_controllers_that_do_not_answer():
    items = guide_ko.check_items(controllers(["@Controller", "RestController"]))
    want = ("**등록되지 않은 컨트롤러** — 프로젝트가 직접 만든 컨트롤러 2개는 결과 프로젝트에 옮겼지만 Bean으로 등록되지 않아, 이 "
            "컨트롤러가 받던 주소는 지금 결과에서 응답하지 않습니다. 새로 만든 화면 컨트롤러와 같은 주소를 받는지 확인한 뒤 "
            "Bean으로 등록해 주세요. 목록은 위 사내 규정 전환 안내의 「옮겼지만 Bean으로 등록되지 않는 클래스」에 있습니다.")
    assert want in items
    items = guide_ko.check_items(controllers(["@Controller"], pages=0))
    assert any("컨트롤러 1개는" in x and "필요한 컨트롤러를 Bean으로 등록해 주세요." in x for x in items)
    # placed before the generic item about carried code when there is one
    r = controllers(["@Controller"])
    r.manual_followups.append(fwcarry.carried_line({"classes": 5}, "app-boot"))
    items = guide_ko.check_items(r)
    i = next(i for i, x in enumerate(items) if x.startswith("**등록되지 않은 컨트롤러**"))
    j = next(i for i, x in enumerate(items) if x.startswith(f"**{guide_ko.CARRIED_LEAD_KO}**"))
    assert i < j
    # not forced, or forced without a controller: no item
    for r in (controllers(["@Controller"], forced_run=False), controllers([])):
        assert not any("등록되지 않은 컨트롤러" in x for x in guide_ko.check_items(r))
