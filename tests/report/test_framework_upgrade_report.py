"""A run that upgraded the in-house framework after the recipes (`RunReport.upgrade`, docs/FW-UPGRADE.md) says so in both
reports: a section right under the head table, before the framework block, with the versions, modules, counts,
imported XML files and the check items grouped by code. The framework block of such a run no longer says "JDK 21
and Jakarta only" or "the framework version is kept". A run whose upgrade was skipped renders as a reduced run."""
from __future__ import annotations

import re

import pytest

from sbmig.analyze.framework import NO_FIX_LOOP_PREFIX, framework_followup, no_fix_loop_followup
from sbmig.core.models import UpgradeInfo
from sbmig.fwupgrade.model import COUNT_KEYS, ITEM_CODES
from sbmig.report import guide_ko, markdown, render_markdown
from sbmig.report.guide_ko import UPGRADE_COUNTS_KO, UPGRADE_GROUPS_KO, framework_upgrade_lines
from sbmig.report.markdown import UPGRADE_COUNTS_EN, UPGRADE_GROUPS_EN, framework_lines
from sbmig.report.markdown import framework_upgrade_lines as en_lines

from .test_report_i18n import _wording_problems
from .test_v21zck_conversion_complete import converted

KO_TITLE = "## Example 프레임워크를 업그레이드했습니다"
EN_TITLE = "## Framework upgraded"
# one item of every code, in the shape the modules write them (`<reason>[: <names>]` or names, model.py)
ITEMS = [
    {"code": "XML_BEANS_KEPT", "file": "src/main/resources/applicationContext.xml",
     "what": "shopDao, txManager, dataSource"},
    {"code": "CORE_BEAN_KEPT", "file": "src/main/resources/applicationContext.xml", "what": "property: serviceManager"},
    {"code": "PLACEHOLDER_KEPT", "file": "src/main/resources/applicationContext.xml",
     "what": "other-location: propertyConfigurer"},
    {"code": "DATASOURCE_KEPT", "file": "src/main/resources/applicationContext.xml", "what": "password-literal: dataSource"},
    {"code": "DATASOURCE_OPTIONS", "file": "src/main/resources/applicationContext.xml",
     "what": "not-carried: validationQuery, testOnBorrow"},
    {"code": "DISPATCHER_CARRIED", "file": "src/main/resources/admin-servlet.xml",
     "what": "localeInterceptor, adminController; order-set: urlMapping"},
    {"code": "DISPATCHER_NOT_CARRIED", "file": "src/main/webapp/WEB-INF/api-servlet.xml", "what": "id-clash: shopDao"},
    {"code": "WEB_INIT_PARAM", "file": "src/main/webapp/WEB-INF/web.xml", "what": "no-key: receiver, mode"},
    {"code": "WEB_FOLLOWUP", "file": "src/main/webapp/WEB-INF/web.xml", "what": "welcome-file: index.jsp"},
    {"code": "WEB_FOLLOWUP", "file": "src/main/webapp/WEB-INF/web.xml", "what": "dispatcher-path: receiver"},
    {"code": "WEB_FOLLOWUP", "file": "src/main/java/com/example/shop/boot/KeepResponseOpenAfterForward.java",
     "what": "keep-open-removed"},
    {"code": "REMOVED_MODULE", "file": "pom.xml", "what": "com.example.fw:example-fw-ui"},
    {"code": "PARENT_KEPT", "file": "pom.xml", "what": "com.example.corp:corp-parent"},
    {"code": "BOM_PIN_KEPT", "file": "pom.xml", "what": "org.springframework.boot:spring-boot-dependencies"},
    {"code": "CLASSIFIER_KEPT", "file": "pom.xml", "what": "no-plain-jar: example-fw-web-2.0.0-legacy.jar"},
    {"code": "CLASSIFIER_REMOVED", "file": "pom.xml", "what": "com.example.fw:example-fw-core:legacy"},
    {"code": "GROUP_CHANGED", "file": "pom.xml", "what": "com.example.sys:example-fw-core"},
    {"code": "RUNTIME_DEPENDENCY", "file": "pom.xml", "what": "org.jboss:jboss-vfs"},
    {"code": "XMLNS", "file": "", "what": "query: 4, service: 12"},
    {"code": "CONFIG_PATH", "file": "", "what": "example.properties"},
    {"code": "NOT_WEB", "file": "batch/pom.xml", "what": "batch"},
    {"code": "MONGO_OPTIONAL", "file": "src/main/resources/service/order-service.xml", "what": "ExampleMongoFind"},
    {"code": "UNREADABLE", "file": "src/main/resources/huge.xml", "what": "too-large"},
    {"code": "TX_MANAGERS", "file": "src/main/resources/applicationContext.xml",
     "what": "declaration-kept: mainTx, auditTx"},
]
COUNTS = {"poms": 2, "family_versions": 3, "managed_versions": 5, "context_files": 2, "beans_removed": 4,
          "beans_kept": 3, "dispatcher_files": 2, "dispatcher_carried": 1, "registrations": 2, "properties": 9,
          "xml_fixes": 2, "namespaces": 0, "logback_fixes": 1, "files_written": 6, "files_removed": 3}


def info(**kw) -> UpgradeInfo:
    base = dict(upgraded=True, framework="Example", from_version="1.0.0", to_version="2.0.0", boot_version="4.1.0",
                modules=[{"path": ".", "web": "true", "packaging": "war"},
                         {"path": "batch", "web": "false", "packaging": "jar"}],
                commit="0123456789abcdef", counts=dict(COUNTS), items=[dict(x) for x in ITEMS], items_total=len(ITEMS),
                kept_xml=["src/main/resources/applicationContext.xml", "src/main/resources/admin-servlet.xml"],
                removed=["src/main/webapp/WEB-INF/web.xml", "src/main/webapp/WEB-INF/shop-servlet.xml"], errors=[])
    base.update(kw)
    if base["from_version"] == base["to_version"] and "counts" not in kw:
        # a version that stayed raised no family version
        base["counts"] = {**base["counts"], "family_versions": 0}
    return UpgradeInfo(**base)


def report(built: bool = True, up: UpgradeInfo | None = None, **kw):
    """A reduced framework run (conversion done) that carries `report.upgrade`; fix loop on as upgrade.fix_loop."""
    r = converted(built=built, fix_loop=kw.pop("fix_loop", True), attempts=kw.pop("attempts", not built),
                  errors=kw.pop("errors", True))
    r.upgrade = up if up is not None else info()
    r.framework_mode = "upgrade"
    r.profile.framework.way = "upgrade" if r.upgrade.upgraded else ""
    if r.upgrade.upgraded:
        r.flags.append("framework-upgraded")
        # the hand-over lines the engine writes for an upgraded run (sbmig.analyze.framework)
        old = [x for x in r.manual_followups if x.startswith(NO_FIX_LOOP_PREFIX)]
        n = len(r.unresolved)
        r.manual_followups = [framework_followup(r.profile.framework)] + \
            [x for x in r.manual_followups if x not in old] + \
            ([no_fix_loop_followup(n, upgraded=True)] if old else [])
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def section(md: str, head: str) -> str:
    start = md.index(head)
    nxt = md.find("\n## ", start + len(head))
    return md[start:nxt if nxt >= 0 else len(md)]


# ------------------------------------------------------------------------------------------- tables
def test_every_item_code_has_a_group_in_both_languages():
    for table in (UPGRADE_GROUPS_EN, UPGRADE_GROUPS_KO):
        keys = [k for k, _, _ in table]
        assert sorted(k for k in keys if k not in ("(other)", "WEB_CHECK", "WEB_SAFEGUARD")) == sorted(ITEM_CODES)
        assert keys[-1] == "(other)"
    assert [k for k, _, _ in UPGRADE_GROUPS_EN] == [k for k, _, _ in UPGRADE_GROUPS_KO]


def test_every_korean_group_sentence_is_one_polite_sentence_saying_what_to_do():
    for _key, title, sentence in UPGRADE_GROUPS_KO:
        # one short paragraph that ends with what the owner does (a boundary sentence may come first)
        assert title and sentence.endswith(("주세요.", "니다.")) and sentence.count(". ") <= 3, sentence
        assert not _wording_problems(sentence), (sentence, _wording_problems(sentence))
        assert not _wording_problems(title), title
    for _key, title, sentence in UPGRADE_GROUPS_EN:
        assert title and sentence.endswith(".") and ": " in sentence, sentence


def test_every_count_key_has_a_label_in_both_languages():
    assert [k for k, _ in UPGRADE_COUNTS_EN] == list(COUNT_KEYS)
    assert [k for k, _ in UPGRADE_COUNTS_KO] == list(COUNT_KEYS)
    for _k, label in UPGRADE_COUNTS_KO:
        assert not _wording_problems(label), label


# ------------------------------------------------------------------------------------------- Korean guide
def test_guide_section_sits_under_the_head_table_before_the_framework_block():
    md = render_markdown(report(), "ko")
    head_end = md.index("| 플래그 |")
    assert head_end < md.index(KO_TITLE) < md.index("## Example 프레임워크 프로젝트") < md.index("이 문서는")
    assert md[md.index("\n", head_end) + 1:md.index(KO_TITLE)].strip() == ""


def test_guide_section_holds_versions_modules_counts_and_files():
    s = section(render_markdown(report(), "ko"), KO_TITLE)
    for x in ("- 프레임워크 버전: `1.0.0` → `2.0.0`", "- Spring Boot 버전: `4.1.0`",
              "| `.` | Spring Boot 애플리케이션으로 바꿈 | `war` |", "| `batch` | 버전과 XML 설정에서 필요한 부분만 고침 | `jar` |",
              "| 바꾼 pom | 2 |", "| 올린 프레임워크 버전 | 3 |", "| `application.properties`에 쓴 설정 | 9 |",
              "### 애플리케이션 클래스가 불러오는 XML 설정 파일",
              "- `src/main/resources/admin-servlet.xml`", "### 없앤 파일", "- `src/main/webapp/WEB-INF/web.xml`",
              "업그레이드한 프로젝트는 이어서 빌드했습니다.",
              "사내 부모 pom과 필수 아티팩트는 적용하지 않았습니다.", "`upgrade/items.json`"):
        assert x in s, x
    assert "네임스페이스를 넣은 파일" not in s                 # a count of 0 is not shown
    for word in ("사유", "관리됨", "hand-over", "인수인계", "COUNT", "files_written", "UNREADABLE"):
        assert word not in s, word


def test_guide_groups_every_code_once_in_the_fixed_order():
    s = section(render_markdown(report(), "ko"), KO_TITLE)
    check = s[s.index("### 직접 확인해 주세요"):]
    pos = []
    for key, title, sentence in UPGRADE_GROUPS_KO:
        if key == "(other)":
            assert f"**{title}" not in check
            continue
        head = f"**{title} (1건)**"
        assert check.count(head) == 1, head
        assert sentence in check
        pos.append(check.index(head))
    assert pos == sorted(pos)
    assert "- `src/main/resources/applicationContext.xml`: 남긴 Bean `shopDao, txManager, dataSource`" in check
    assert "- 서비스 XML 파일 12" in check or "SQL 파일 4; 서비스 XML 파일 12" in check
    assert "- `src/main/resources/applicationContext.xml`: 비밀번호가 값으로 적혀 있음 — `dataSource`" in check
    assert "- `src/main/webapp/WEB-INF/web.xml`: 시작 페이지 목록(Spring Boot는 정적 index.html만 보여 줌) — `index.jsp`" in check
    assert "- `src/main/resources/huge.xml`: 너무 큰 파일" in check
    assert f"곳이 {len(ITEMS)}건 있습니다" in check and "보고서에는" not in check
    assert "too-large" not in check and "password-literal" not in check


def test_guide_unknown_code_lands_in_the_last_group_with_its_code():
    up = info(items=[{"code": "SOMETHING_NEW", "file": "a.xml", "what": "x"}], items_total=1)
    s = section(render_markdown(report(up=up), "ko"), KO_TITLE)
    assert "**그 밖의 확인 항목 (1건)**" in s and "- `SOMETHING_NEW` `a.xml`: 내용은 파일에서 확인해 주세요" in s


def test_guide_caps_a_group_at_twenty_and_says_the_total():
    items = [{"code": "XML_BEANS_KEPT", "file": f"f{i}.xml", "what": "1 beans: a"} for i in range(23)]
    s = section(render_markdown(report(up=info(items=items, items_total=140)), "ko"), KO_TITLE)
    assert "**XML 설정 파일에 남겨 둔 Bean (23건)**" in s
    assert "`f19.xml`" in s and "`f20.xml`" not in s and "- 외 3건" in s
    assert "곳이 140건 있습니다" in s and "보고서에는 앞의 23건만 담았습니다." in s


def test_guide_lists_are_left_out_when_empty():
    up = info(items=[], items_total=0, kept_xml=[], removed=[], errors=[], modules=[], counts={})
    s = section(render_markdown(report(up=up), "ko"), KO_TITLE)
    for x in ("### 직접 확인해 주세요", "### 애플리케이션 클래스가 불러오는 XML", "### 없앤 파일", "### 업그레이드 중 남은 오류",
              "| 모듈 |", "| 업그레이드한 것 |"):
        assert x not in s, x


def test_guide_errors_are_listed_as_written():
    s = section(render_markdown(report(up=info(errors=["pom.xml: <version> not found"])), "ko"), KO_TITLE)
    assert "### 업그레이드 중 남은 오류" in s and "- pom.xml: \\<version\\> not found" in s


def test_check_section_points_at_the_block_first():
    md = render_markdown(report(), "ko")
    check = section(md, "## 확인해 주세요")
    first = re.findall(r"^\d+\. (.*)$", check, flags=re.MULTILINE)[0]
    assert first == (f"**프레임워크 업그레이드에서 확인할 곳 {len(ITEMS)}건** — 위 「Example 프레임워크를 업그레이드했습니다」 절의 "
                     "「직접 확인해 주세요」를 먼저 봐 주세요.")
    assert "프레임워크 업그레이드에서 확인할 곳" not in render_markdown(report(up=info(items=[], items_total=0)), "ko")


def test_framework_block_of_an_upgraded_run_does_not_say_the_version_is_kept():
    r = report()
    md = render_markdown(r, "ko")
    block = "\n".join(framework_lines(r, "ko"))
    assert "**Example 프레임워크를 Spring Boot를 지원하는 버전으로 올리고 JDK 21, Jakarta를 적용했습니다.**" in block
    assert "이번 실행에서 한 일: JDK 21과 Jakarta 변환, 프레임워크 업그레이드, 빌드 1회" in block
    assert "하지 않은 일: 구조 정리, 구조 검토. 사내 부모 pom과 필수 아티팩트는 적용하지 않았습니다." in block
    for bad in ("Jakarta만 적용", "jakarta만 적용", "프레임워크 버전은 그대로"):
        assert bad not in md, bad
    assert "- 범위: 프레임워크 업그레이드, JDK 21과 jakarta 적용(사내 프레임워크 프로젝트)" in md


def test_framework_block_without_a_name_and_without_the_fix_loop():
    r = report(built=False, fix_loop=False, attempts=False)
    r.profile.framework.name = ""
    block = "\n".join(framework_lines(r, "ko"))
    assert "**사내 프레임워크를 Spring Boot를 지원하는 버전으로 올리고 JDK 21, Jakarta를 적용했습니다.**" in block
    assert "빌드 오류 자동 수정(upgrade.fix_loop: false)" in block
    en = "\n".join(framework_lines(r, "en"))
    assert "(upgrade.fix_loop: false). The company parent pom and mandatory artifacts are not applied." in en
    assert "framework.fix_loop" not in en and "framework version stay" not in en


# ------------------------------------------------------------------------------------------- never "failed"
FAILED_WORDS_KO = ("미완료", "변환 실패", "변환이 실패", "업그레이드 실패", "업그레이드에 실패", "업그레이드하지 못",
                   "변환하지 못")


@pytest.mark.parametrize("fix_loop", [True, False], ids=["loop-on", "loop-off"])
def test_upgraded_run_whose_build_fails_reads_as_done(fix_loop):
    r = report(built=False, fix_loop=fix_loop, attempts=fix_loop)
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    assert "| **결과** | ✅ 프레임워크 업그레이드, JDK 21, Jakarta 변환 완료 (변환 뒤 빌드는 실패) |" in ko
    assert "| **Result** | ✅ UPGRADED AND CONVERTED (the build does not pass) |" in en
    for w in FAILED_WORDS_KO:
        assert w not in ko, w
    for w in ("NOT BUILDING", "NOT CONVERTED", "nothing was converted", "upgrade failed", "incomplete"):
        assert w not in en, w
    assert "프레임워크 업그레이드와 JDK 21, Jakarta 변환을 마쳤습니다. Example 프레임워크 프로젝트는 여기까지가" in ko
    s = section(ko, KO_TITLE)
    assert "그 결과는 맨 위 표의 결과 칸을 봐 주세요." in s
    assert "- Then: the build ran (the outcome is in Result at the top)" in en
    if not fix_loop:
        assert "프레임워크 업그레이드와 JDK 21, Jakarta 변환 뒤 최종 빌드에 남아 있는 오류입니다." in ko


def test_upgraded_run_that_builds():
    r = report(built=True)
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    assert "| **결과** | ✅ 빌드 성공 (최종 `mvn clean package`) |" in ko
    assert "업그레이드한 프로젝트는 이어서 빌드했습니다.\n" in section(ko, KO_TITLE)
    assert "| **Result** | ✅ BUILD SUCCESS (final `mvn clean package`) |" in en
    assert "| Scope | framework upgrade, JDK 21 and jakarta (in-house framework project) |" in en
    assert "JDK 21 and jakarta only" not in en and "get JDK 21 and Jakarta only" not in en
    assert "the framework version stay" not in en


# ------------------------------------------------------------------------------------------- skipped upgrade
def test_skipped_upgrade_gives_no_section_and_says_it_was_not_applied():
    """An upgrade that was chosen and skipped is not described as the reduced way's policy."""
    from sbmig.loop import upgrade as up_mod
    r = report(up=info(upgraded=False, to_version="", items=[], items_total=0, kept_xml=[], removed=[], counts={}))
    r.manual_followups = [up_mod.NOTHING_TO_CHANGE_LINE]
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    assert "업그레이드했습니다" not in ko and EN_TITLE not in en
    assert framework_upgrade_lines(r) == [] and en_lines(r) == []
    assert guide_ko.upgrade_pointer(r) is None
    assert _NOTICE_KO["reason"] in ko and _NOTICE_EN["reason"] in en
    assert "JDK 21, Jakarta만 적용합니다.**" not in ko and "get JDK 21 and Jakarta only" not in en


def test_a_run_without_upgrade_renders_as_before():
    r = converted()
    assert r.upgrade is None
    assert framework_upgrade_lines(r) == [] and en_lines(r) == []
    assert markdown.upgraded(r) is False


# ------------------------------------------------------------------------------------------- English report
def test_english_section_right_under_the_head_table():
    md = render_markdown(report(), "en")
    assert md.index("| Flags |") < md.index(EN_TITLE) < md.index("## Example framework project") < md.index("## Handover")
    s = section(md, EN_TITLE)
    for x in ("- Framework version: `1.0.0` → `2.0.0`", "- Spring Boot: `4.1.0`",
              "- Modules: `.` (made a Spring Boot application, war), `batch` (not web, jar)", "- Upgrade commit: `0123456789ab`", "poms changed 2",
              "properties written 9", "### Imported XML files (2)", "### Removed files (2)",
              f"### Upgrade check items ({len(ITEMS)})", "`upgrade/items.json`",
              "- `CONFIG_PATH` Configuration path and licence (1): ",
              "  - `src/main/resources/applicationContext.xml`: literal password — `dataSource`",
              "- Then: the build"):
        assert x in s, x
    order = [s.index(f"- `{k}` ") for k, _, _ in UPGRADE_GROUPS_EN if k != "(other)"]
    assert order == sorted(order)


def test_english_caps_and_total():
    items = [{"code": "NOT_WEB", "file": f"m{i}/pom.xml", "what": f"m{i}"} for i in range(25)]
    s = section(render_markdown(report(up=info(items=items, items_total=300)), "en"), EN_TITLE)
    assert "### Upgrade check items (300, 25 in this report)" in s and "  - (+5 more)" in s


def test_flag_help_for_the_upgraded_flag():
    en = render_markdown(report(), "en")
    assert "- `framework-upgraded`: the in-house framework upgrade was applied after the recipes" in en
    assert "became a Spring Boot project" not in en
    ko = render_markdown(report(), "ko")
    assert "플래그 `framework-upgraded`: 자동 변환(OpenRewrite) 다음 단계에서 사내 프레임워크 업그레이드를 적용했습니다." in ko


# ------------------------------------------------------------------------------------------- project text is inert
EVIL = "a`<b>x</b>`b\n# head\n- item **x** [l](http://e)"


def _evil_info() -> UpgradeInfo:
    return info(framework="Ex`am\n# ple", from_version="1`0\n# x", to_version="2.0`", boot_version="4<b>",
                modules=[{"path": "m`1\n- x", "web": "true", "packaging": "w`ar|x"}], commit="ab`c\n#",
                items=[{"code": "XML_BEANS_KEPT", "file": "p`q\n## h", "what": EVIL},
                       {"code": "DATASOURCE_KEPT", "file": EVIL, "what": "d`s\n# x: " + EVIL},
                       {"code": "N`EW\n# x", "file": "", "what": EVIL}], items_total=3,
                kept_xml=["k`x\n## y"], removed=["- " + EVIL], errors=["1. " + EVIL, "# " + EVIL])


def _code_spans_balanced(md: str) -> None:
    for line in md.splitlines():
        assert len(re.findall(r"(?<!\\)`", line)) % 2 == 0, line
        assert not re.search(r"(?<![\\`])<b>", re.sub(r"`[^`]*`", "", line)), line


@pytest.mark.parametrize("render", [en_lines, framework_upgrade_lines], ids=["english", "korean"])
def test_section_keeps_project_text_inert(render):
    lines = render(report(up=_evil_info()))
    md = "\n".join(lines)
    _code_spans_balanced(md)
    assert all("\n" not in x for x in lines)
    heads = [x for x in md.splitlines() if x.startswith("#")]
    assert all(h.startswith(("## ", "### ")) for h in heads), heads
    assert not any(h.startswith(("## h", "### h", "## y")) for h in heads)
    assert not any(x.startswith(("- item", "- - ", "1. ", "# ")) for x in md.splitlines())
    # a table row of the Korean module table keeps its three cells
    for row in (x for x in md.splitlines() if x.startswith("| `m")):
        assert len(re.findall(r"(?<!\\)\|", row)) == 4, row


def test_whole_reports_with_hostile_names_keep_their_headings():
    r = report(up=_evil_info())
    for lang in ("ko", "en"):
        md = render_markdown(r, lang)
        assert not re.search(r"^#{1,3} (head|h|y|x|ple)\b", md, flags=re.MULTILINE), lang


def test_analysis_rows_keep_the_as_is_labels():
    """The analysis runs before the upgrade step, so it describes the uploaded tree: the usual labels stay."""
    r = report()
    en, ko = render_markdown(r, "en"), render_markdown(r, "ko")
    assert "| As-is | java " in en and "After the framework upgrade" not in en
    assert "- 전환 전: " in ko and "업그레이드 뒤" not in ko
    assert guide_ko._before_word(r) == "변경 전"


@pytest.mark.parametrize("built", [True, False], ids=["built", "build-failed"])
def test_korean_section_sentences_read_as_workplace_korean(built):
    """Every sentence of the section, read top to bottom (item rows and tables hold project names, not checked)."""
    lines = framework_upgrade_lines(report(built=built)) + framework_lines(report(built=built), "ko")
    prose = [x for x in lines if x.strip() and not x.startswith(("- `", "|"))]
    for x in prose:
        assert not _wording_problems(x.replace("「직접 확인해 주세요」", "")), (x, _wording_problems(x))


# ------------------------------------------------------------------------------------------- engine hand-over lines
@pytest.mark.parametrize("errors", [1, 3])
def test_upgraded_no_fix_loop_line_is_the_pointer_to_the_remaining_errors(errors):
    from sbmig.core.models import BuildResult
    from tests.loop.fakes import compile_error
    r = report(built=False, fix_loop=False, attempts=False)
    errs = [compile_error(f"src/main/java/com/x/F{i}.java", msg="cannot find symbol") for i in range(errors)]
    r.unresolved = errs
    r.final_build = BuildResult(ok=False, goal="clean package", command=["mvn"], exit_code=1, duration_s=1.0,
                                log_path="/run/logs/verify.log", errors=errs)
    line = no_fix_loop_followup(errors, upgraded=True)
    assert line.startswith("upgraded framework project:")
    r.manual_followups = [framework_followup(r.profile.framework), line]
    check = section(render_markdown(r, "ko"), "## 확인해 주세요")
    pointer = f"**변환 뒤 남은 빌드 오류 {errors}건** — 자동으로 고치지 않았습니다. 아래 「변환 뒤 남은 빌드 오류」를 봐 주세요."
    assert check.count(pointer) == 1
    assert "업그레이드한 프로젝트라 빌드 오류를 자동으로 고치지 않았습니다" not in check
    items = re.findall(r"^\d+\. (.*)$", check, flags=re.MULTILINE)
    assert items.index(pointer) <= 1                       # right after the upgrade pointer, before anything else
    assert f"## 변환 뒤 남은 빌드 오류 — {errors}건" in render_markdown(r, "ko")


def test_old_no_fix_loop_line_is_still_the_pointer():
    r = converted()
    check = section(render_markdown(r, "ko"), "## 확인해 주세요")
    assert "**변환 뒤 남은 빌드 오류 1건** — 자동으로 고치지 않았습니다." in check


def test_upgraded_zero_error_line_is_an_item_pointing_at_the_build_log():
    r = report(built=False, fix_loop=False, attempts=False, errors=False)
    r.manual_followups = [framework_followup(r.profile.framework), no_fix_loop_followup(0, upgraded=True)]
    md = render_markdown(r, "ko")
    check = section(md, "## 확인해 주세요")
    from sbmig.report.i18n import tr_line
    ko_line = tr_line("ko", no_fix_loop_followup(0, upgraded=True))
    assert ko_line != no_fix_loop_followup(0, upgraded=True) and ko_line in check
    assert "**변환 뒤 남은 빌드 오류" not in check and "## 변환 뒤 남은 빌드 오류" not in md
    for w in FAILED_WORDS_KO:
        assert w not in md, w


@pytest.mark.parametrize("fix_loop", [True, False], ids=["loop-on", "loop-off"])
def test_framework_line_of_an_upgraded_run_agrees_with_the_section(fix_loop):
    r = report(built=False, fix_loop=fix_loop, attempts=fix_loop)
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    from sbmig.analyze.framework import upgrade_outcome_line
    planned = framework_followup(r.profile.framework)
    from sbmig.report.markdown import _settled_words
    # the default record: the web module `.` became an application, `batch` did not
    whole = markdown.whole_project_made(r.upgrade)
    assert not whole
    line = _settled_words(upgrade_outcome_line(r.profile.framework, True, whole=whole), r.final_build is not None)
    assert "프로젝트의 웹 모듈을 Spring Boot 애플리케이션으로 바꿨습니다" in line
    assert "바꿨습니다" in line
    assert ko.count(line) == 1 and planned not in ko      # the plan-time line reads in the past once the run ended
    for doc in (ko, en):
        assert "부모 pom과 프레임워크 버전은 그대로" not in doc
        assert "framework version stay" not in doc and "framework version is kept" not in doc
    block = "\n".join(framework_lines(r, "ko"))
    # the block names the setting; the hand-over line says the same in plain words, without the setting name
    assert ("upgrade.fix_loop: false" in block) == (not fix_loop) and "upgrade.fix_loop" not in line
    assert line.endswith("빌드 오류는 자동으로 고치도록 했습니다." if fix_loop else "빌드 오류는 자동으로 고치지 않았습니다.")


# ------------------------------------------------------------------------------------------- 전환 내용 / Versions replaced
def _with_handover(r, changes=()):
    from sbmig.core.models import HandoverSummary
    r.handover = HandoverSummary(java_before="1.8", java_after="21", changes=list(changes),
                                 added=["jakarta.servlet:jakarta.servlet-api"],
                                 removed=["javax.servlet:javax.servlet-api:3.1.0"])
    return r


def test_conversion_table_of_an_upgraded_run_compares_the_upload_with_the_end():
    """The hand-over is built from the uploaded tree and the final poms, so the upgrade's changes are in it."""
    ko = render_markdown(_with_handover(report()), "ko")
    conv = section(ko, "## 전환 내용")
    assert "| 항목 | 변경 전 | 변경 후 |" in conv and "업그레이드 뒤" not in conv
    en = render_markdown(_with_handover(report()), "en")
    assert "this list compares" not in en


def test_code_change_summary_names_the_upgrade():
    ko = render_markdown(report(), "ko")
    auto = section(ko, "## 코드 수정 내역")
    assert "- 이어서 Example 프레임워크를 업그레이드했습니다. 바꾼 내용은 위의 업그레이드 절에 정리했습니다." in auto
    assert "업그레이드했습니다." not in section(render_markdown(converted(), "ko"), "## 코드 수정 내역")


def test_properties_of_an_upgraded_run_say_the_framework_reads_its_own_file():
    r = report()
    r.handover = None
    from sbmig.core.models import HandoverSummary
    r.handover = HandoverSummary(properties_to_set=["db.url | unknown | src/main/resources/application.properties:3 | - | "
                                                    "DB_URL"])
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    assert "업그레이드한 프레임워크는 시작할 때 설정 폴더(`-DCONFIG_PATH`)의 프레임워크 설정 파일을 직접 읽습니다." in ko
    assert "The upgraded framework reads its own properties file from the configuration folder" in en
    plain = converted()
    plain.handover = r.handover
    assert "업그레이드한 프레임워크는" not in render_markdown(plain, "ko")


# ------------------------------------------------------------------------------------------- item sentences in Korean
_ENGLISH = re.compile(r"[A-Za-z][A-Za-z'-]*(?:[\s,;:()]+[A-Za-z][A-Za-z'-]*){3}")


def _english_outside_code(md: str) -> list[str]:
    out = []
    for line in md.splitlines():
        plain = re.sub(r"`[^`]*`", "", line).replace("\\", "")
        m = _ENGLISH.search(plain)
        if m:
            out.append(f"{m.group(0)!r} in {line!r}")
    return out


def test_web_followup_sentences_read_in_korean_and_names_stay_code_spans():
    from sbmig.loop.upgrade import upgrade_info  # noqa: F401  (the engine's record builder, imported for drift)
    session = ("session-timeout 30 min (web.xml) is written as server.servlet.session.timeout, which applies when the "
               "WAR runs with java -jar (embedded Tomcat); deployed to an external Tomcat instead, set it in that "
               "Tomcat's conf/web.xml <session-config> (default 30)")
    up = info(items=[{"code": "WEB_FOLLOWUP", "file": "src/main/webapp/WEB-INF/web.xml", "what": session},
                     {"code": "WEB_FOLLOWUP", "file": "src/main/webapp/WEB-INF/web.xml", "what": "contextConfigLocation"},
                     {"code": "WEB_FOLLOWUP", "file": "x.xml", "what": "some sentence nobody has translated yet"}],
              items_total=3)
    s = section(render_markdown(report(up=up), "ko"), KO_TITLE)
    assert ("- `src/main/webapp/WEB-INF/web.xml`: web.xml의 세션 시간 30분은 server.servlet.session.timeout으로 "
            "옮겼습니다.") in s
    assert "- `src/main/webapp/WEB-INF/web.xml`: 내용은 파일에서 확인해 주세요" in s       # not names for this code
    assert "- `x.xml`: 내용은 파일에서 확인해 주세요" in s and "nobody" not in s          # untranslated: never raw
    assert not _english_outside_code(s.replace("Spring Boot", "")), _english_outside_code(s)


@pytest.mark.parametrize("fixture", ["fw-upgrade-basic", "fw-upgrade-reactor"])
def test_the_real_pipeline_on_the_fixture_renders_without_english_sentences(tmp_path, fixture):
    """The fixture through the real pipeline (hand-filled facts, the helper of tests/fwupgrade/test_fixture_upgrade.py),
    then the Korean guide of the resulting record."""
    from sbmig.loop.upgrade import upgrade_info
    from tests.fwupgrade.test_fixture_upgrade import upgrade
    _root, res, _asis, _summary = upgrade(fixture, tmp_path)
    up = upgrade_info(res, "0123456789abcdef")
    assert up.items, "the fixture is expected to leave check items"
    s = section(render_markdown(report(up=up), "ko"), KO_TITLE)
    groups = guide_ko.upgrade_groups(up)
    for key in groups:
        title = next(t for k, t, _ in UPGRADE_GROUPS_KO if k == key)
        assert f"**{title} (" in s, key
    assert "**그 밖의 확인 항목" not in s
    assert not _english_outside_code(s.replace("Spring Boot", "")), _english_outside_code(s)
    # no raw reason code is left in a code span
    codes = {c for it in up.items for c, _ in guide_ko.upgrade_item_parts(it["what"], guide_ko.UPGRADE_REASONS_KO) if c}
    for c in codes:
        assert f"`{c}" not in s, c


_NOTICE_KO = {
    "reason": "**Example 프레임워크 업그레이드를 골랐지만 이번 실행에서는 업그레이드하지 않았습니다. 이유는 「확인해 주세요」에 "
              "있습니다.**",
    "before-step": "**Example 프레임워크 업그레이드를 골랐지만 업그레이드 단계 전에 실행이 끝나 업그레이드하지 않았습니다.**",
    "dry-run": "**Example 프레임워크 업그레이드를 골랐지만 이번 실행은 dry run이라 업그레이드하지 않았습니다.**",
}
_NOTICE_EN = {
    "reason": "**The Example framework upgrade was chosen but not applied in this run (see Manual follow-ups).**",
    "before-step": "**The Example framework upgrade was chosen but not applied: the run ended before the upgrade step.**",
    "dry-run": "**The Example framework upgrade was chosen but not applied: this run was a dry run.**",
}


def _end(case: str):
    """A finished upgrade-way run that did not apply the upgrade, for every way of not applying it."""
    from sbmig.loop import upgrade as up_mod
    r = converted()
    r.framework_mode = "upgrade"
    r.profile.framework.way = "upgrade"
    kind = "reason"
    if case in ("nothing to upgrade", "no root pom", "not declared in a pom", "nothing to change", "recipes did not run"):
        r.upgrade = info(upgraded=False, items=[], items_total=0) if case != "no root pom" else None
        r.manual_followups = [up_mod.skipped_line(case)]
    elif case == "stopped at the step":
        r.flags += ["aborted", up_mod.FLAG_FAILED]
        r.manual_followups = ["run aborted: " + up_mod.FAILED_PREFIX + "RuntimeError: x — the project was left as the "
                              "recipes left it"]
    elif case == "dry run":
        r.flags.append("dry-run")
        kind = "dry-run"
    else:                                   # stopped earlier, aborted before the step, --stop-after
        r.flags += {"stopped earlier": ["aborted"], "stop-after": ["stopped-after-transform"]}.get(case, [])
        r.final_build = None
        kind = "before-step"
    return r, kind


ENDS = ["nothing to upgrade", "no root pom", "not declared in a pom", "nothing to change", "recipes did not run",
        "stopped at the step", "dry run", "stopped earlier", "stop-after"]


@pytest.mark.parametrize("case", ENDS)
def test_an_upgrade_chosen_but_not_applied_says_why(case):
    r, kind = _end(case)
    ko, en = "\n".join(framework_lines(r, "ko")), "\n".join(framework_lines(r, "en"))
    assert _NOTICE_KO[kind] in ko and _NOTICE_EN[kind] in en
    assert "Jakarta만 적용합니다" not in ko
    md = render_markdown(r, "ko")
    if kind == "reason":
        check = section(md, "## 확인해 주세요")
        assert any(x for x in re.findall(r"^\d+\. (.*)$", check, flags=re.MULTILINE)
                   if "프레임워크 업그레이드" in x), check
    if kind == "before-step":
        assert "빌드 1회" not in ko and "one build" not in en


@pytest.mark.parametrize("up", [None, "skipped"], ids=["aborted-before-the-step", "nothing-to-change"])
def test_an_upgrade_chosen_but_not_applied_says_so(up):
    r = converted()
    r.framework_mode = "upgrade"
    r.profile.framework.way = "upgrade"
    r.upgrade = None if up is None else info(upgraded=False, items=[], items_total=0)
    if up:
        from sbmig.loop import upgrade as up_mod
        r.manual_followups = [up_mod.NOTHING_TO_CHANGE_LINE]
    ko, en = "\n".join(framework_lines(r, "ko")), "\n".join(framework_lines(r, "en"))
    kind = "reason" if up else "before-step"
    assert _NOTICE_KO[kind] in ko and _NOTICE_EN[kind] in en
    assert "Jakarta만 적용합니다" not in ko
    assert "빌드 오류 자동 수정(upgrade.fix_loop: false)" in ko and "framework.fix_loop" not in ko
    assert KO_TITLE not in render_markdown(r, "ko")


# ------------------------------------------------------------------------------------------- reasons, groups, lines
BIDI = "‮⁦‏"


def test_bidi_controls_are_removed_from_names():
    assert markdown.md_span("ab‮cd⁧") == "`abcd`"
    assert markdown.md_text("x‎y⁩z") == "xyz"
    up = info(items=[{"code": "XML_BEANS_KEPT", "file": f"a{BIDI}.xml", "what": f"b{BIDI}ean"}], items_total=1,
              kept_xml=[f"k{BIDI}.xml"], framework=f"Ex{BIDI}ample")
    for md in (render_markdown(report(up=up), "ko"), render_markdown(report(up=up), "en")):
        assert not any(ch in md for ch in "‎‏‪‫‬‭‮⁦⁧⁨⁩")


def test_web_followup_items_are_split_into_not_converted_and_to_check():
    up = info(items=[{"code": "WEB_FOLLOWUP", "file": "web.xml", "what": "security-constraint"},
                     {"code": "WEB_FOLLOWUP", "file": "web.xml", "what": "taglib"},
                     {"code": "WEB_FOLLOWUP", "file": "web.xml", "what": "dispatcher-path: receiver"},
                     {"code": "WEB_FOLLOWUP", "file": "web.xml", "what": "two-values: example.web.mvc.url-pattern"}],
              items_total=4)
    s = section(render_markdown(report(up=up), "ko"), KO_TITLE)
    assert "**`web.xml`에서 옮기지 않은 선언 (2건)**" in s
    assert "**`web.xml`과 dispatcher에서 확인할 설정 (2건)**" in s
    assert "- `web.xml`: 보안 제약(security-constraint)" in s
    assert "- `web.xml`: 두 곳에서 다른 값을 준 설정(처음 값을 씀) — `example.web.mvc.url-pattern`" in s
    en = section(render_markdown(report(up=up), "en"), EN_TITLE)
    assert "web.xml declarations not converted (2)" in en and "web.xml and dispatcher settings to check (2)" in en
    assert "move each one by hand" not in en


def test_web_reasons_fall_into_exactly_one_group():
    """The two groups come from the web plan: every web reason is in exactly one of them."""
    from sbmig.fwupgrade import webplan
    both = set(webplan.NOT_CONVERTED_REASONS) & set(webplan.CHECK_REASONS)
    neither = set(webplan.WEB_REASONS) - set(webplan.NOT_CONVERTED_REASONS) - set(webplan.CHECK_REASONS)
    assert not both and not neither
    for code in webplan.WEB_REASONS:
        up = info(items=[{"code": "WEB_FOLLOWUP", "file": "web.xml", "what": f"{code}: x"}], items_total=1)
        key = next(iter(guide_ko.upgrade_groups(up)))
        assert key == ("WEB_FOLLOWUP" if code in webplan.NOT_CONVERTED_REASONS else "WEB_CHECK"), code


def test_upgrade_commit_is_not_called_the_base_of_the_code_changes():
    en = section(render_markdown(report(), "en"), EN_TITLE)
    assert "- Upgrade commit: `0123456789ab`" in en and "base of the code changes" not in en


def test_moved_files_are_listed_apart_from_removed_ones():
    up = info(moved=["src/main/resources/spring/context-a.xml"])
    ko, en = render_markdown(report(up=up), "ko"), render_markdown(report(up=up), "en")
    assert "### 옮긴 파일" in ko and "- `src/main/resources/spring/context-a.xml`" in section(ko, KO_TITLE)
    assert "### Moved files (1)" in en


def test_namespace_item_names_the_kinds_and_the_reasons():
    up = info(items=[{"code": "XMLNS", "file": "", "what": "query: 1, service: 2"},
                     {"code": "XMLNS", "file": "", "what": "doctype: 2, no-namespace-schema: 1"}], items_total=2)
    s = section(render_markdown(report(up=up), "ko"), KO_TITLE)
    assert "- SQL 파일 1; 서비스 XML 파일 2" in s
    assert "- DOCTYPE 선언이 있는 파일 2; 네임스페이스 없는 스키마를 쓰는 파일 1" in s
    en = section(render_markdown(report(up=up), "en"), EN_TITLE)
    assert "  - SQL files 1; service XML files 2" in en and "  - files with a DOCTYPE 2; files with a no-namespace schema 1" in en


def test_a_run_stopped_at_the_step_reads_as_stopped_not_as_upgraded():
    from sbmig.loop import upgrade as up_mod
    reason = up_mod.FAILED_PREFIX + "RuntimeError: broke — the project was left as the recipes left it"
    r = converted()
    r.framework_mode = "upgrade"
    r.profile.framework.way = "upgrade"
    r.flags += ["aborted", up_mod.FLAG_FAILED]
    r.manual_followups = [f"run aborted: {reason}"]
    ko = render_markdown(r, "ko")
    assert KO_TITLE not in ko
    assert "자동 변환(OpenRewrite)을 마친 상태 그대로입니다" in ko
    assert "업그레이드를 골랐지만 이번 실행에서는 업그레이드하지 않았습니다" in ko


def test_every_item_line_of_every_reason_reads_in_korean():
    """Every exported reason code, one item each (in the current item format)."""
    from tests.report.test_upgrade_followups_ko import _reason_codes
    from sbmig.report.guide_ko import _upgrade_item_ko
    for code in sorted(_reason_codes()):
        line = _upgrade_item_ko({"code": "WEB_FOLLOWUP", "file": "f.xml", "what": f"{code}: x"}, "WEB_FOLLOWUP")
        assert re.search(r"[가-힣]", line) and f"`{code}" not in line, line


# every form `no_fix_loop_followup` returns: (errors, upgraded, key) = applied / planned-not-applied / reduced
_NO_FIX_FORMS = [(n, upg, key) for n in (0, 1, 3) for upg, key in ((True, "upgrade.fix_loop"),
                                                                   (False, "upgrade.fix_loop"),
                                                                   (False, "framework.fix_loop"))]


@pytest.mark.parametrize("errors, upgraded_run, key", _NO_FIX_FORMS)
def test_every_no_fix_loop_line_is_the_pointer_or_a_plain_item(errors, upgraded_run, key):
    from sbmig.core.models import BuildResult
    from sbmig.report.guide_ko import _NO_FIX_PTR
    from sbmig.report.i18n import tr_line
    from tests.loop.fakes import compile_error
    line = no_fix_loop_followup(errors, upgraded=upgraded_run, key=key)
    # the pointer needs a count; the zero-error form stays an item that points at the build log
    assert bool(_NO_FIX_PTR.match(line)) == (errors > 0), line
    r = report(built=False, fix_loop=False, attempts=False) if upgraded_run else converted(fix_loop=False)
    if not upgraded_run:
        r.framework_mode = "upgrade" if key == "upgrade.fix_loop" else ""
        r.profile.framework.way = "upgrade" if key == "upgrade.fix_loop" else ""
    errs = [compile_error(f"src/main/java/com/x/F{i}.java", msg="cannot find symbol") for i in range(errors)]
    r.unresolved = errs
    r.final_build = BuildResult(ok=False, goal="clean package", command=["mvn"], exit_code=1, duration_s=1.0,
                                log_path="/run/logs/verify.log", errors=errs)
    r.manual_followups = [line]
    check = section(render_markdown(r, "ko"), "## 확인해 주세요")
    ko = tr_line("ko", line)
    assert ko != line, line                                   # every form has Korean
    if errors:
        assert f"**변환 뒤 남은 빌드 오류 {errors}건** — 자동으로 고치지 않았습니다." in check
        assert ko not in check
    else:
        assert ko in check and "**변환 뒤 남은 빌드 오류" not in check


@pytest.mark.parametrize("outcome", ["applied", "skipped-at-the-step", "stopped-at-the-step"])
def test_the_analysis_line_of_the_upgrade_way_agrees_with_every_outcome(outcome):
    """`framework_followup` is written at analysis time and only names the way; the report says what happened."""
    from sbmig.loop import upgrade as up_mod
    if outcome == "applied":
        r = report()
    else:
        r = converted()
        r.framework_mode = "upgrade"
        r.profile.framework.way = "upgrade"
        if outcome == "skipped-at-the-step":
            r.upgrade = info(upgraded=False, items=[], items_total=0)
            r.manual_followups = [up_mod.NOTHING_TO_CHANGE_LINE]
        else:
            r.flags += ["aborted", up_mod.FLAG_FAILED]
            r.manual_followups = ["run aborted: " + up_mod.FAILED_PREFIX + "RuntimeError: x — the project was left as "
                                  "the recipes left it"]
    from sbmig.analyze.framework import upgrade_outcome_line
    line = framework_followup(r.profile.framework)
    assert "업그레이드 방식으로 진행하는 실행입니다" in line and "올렸습니다" not in line and "바꿨습니다" not in line
    r.manual_followups = [line] + r.manual_followups
    ko = render_markdown(r, "ko")
    assert line not in ko                                       # the plan-time line is settled into the past
    from sbmig.report.markdown import _settled_words
    whole = markdown.whole_project_made(r.upgrade) if outcome == "applied" else True
    settled = _settled_words(upgrade_outcome_line(r.profile.framework, outcome == "applied", whole=whole),
                             r.final_build is not None)
    if outcome == "stopped-at-the-step":         # the stop reason is the first item now (v2.1z-ed W1), not below
        from sbmig.report import guide_ko
        assert guide_ko.UP_REASON_BELOW_KO in settled
        settled = settled.replace(guide_ko.UP_REASON_BELOW_KO, guide_ko.UP_REASON_FIRST_KO)
    assert ko.count(settled) == 1 and "다른 항목에 있습니다" not in ko
    assert "설정(upgrade.fix_loop)에 따라 켜 두었습니다" not in ko
    notice = "업그레이드를 골랐지만 이번 실행에서는 업그레이드하지 않았습니다"
    assert (notice in ko) == (outcome != "applied")
    assert (KO_TITLE in ko) == (outcome == "applied")


# ------------------------------------------------------------------------------------------- ends of a run
def test_done_line_names_only_what_ran_in_a_reduced_run_that_never_built():
    from sbmig.core.models import Phase, PhaseResult, RewriteResult
    r = converted()
    r.final_build, r.phases = None, []
    assert "Done in this run: nothing yet (the run ended before the conversion)." in framework_lines(r, "en")
    assert "이번 실행에서 한 일: 아직 없습니다(변환 전에 실행이 끝났습니다)." in framework_lines(r, "ko")
    r.phases = [PhaseResult(phase=Phase.TRANSFORM, rewrite_results=[RewriteResult(ok=True, recipes=["x"])])]
    assert "Done in this run: JDK 21 and Jakarta conversion" in framework_lines(r, "en")
    assert not any("one build" in x for x in framework_lines(r, "en"))


@pytest.mark.parametrize("aborted", [True, False], ids=["stopped", "stop-after"])
def test_an_applied_upgrade_that_ended_before_the_build_says_so(aborted):
    r = report()
    r.final_build = None
    r.flags += ["aborted"] if aborted else ["stopped-after-transform"]
    ko = section(render_markdown(r, "ko"), KO_TITLE)
    en = section(render_markdown(r, "en"), EN_TITLE)
    assert "업그레이드한 뒤 빌드 전에 실행이 끝났습니다." in ko
    assert "결과 칸" not in ko and "빌드 로그" not in ko
    assert ("멈춘 이유는 「확인해 주세요」에 있습니다." in ko) == aborted
    assert "- Then: the run ended before the build" in en and "Result at the top" not in en


def test_a_secret_init_param_names_the_required_key():
    up = info(items=[{"code": "WEB_INIT_PARAM", "file": "web.xml",
                      "what": "secret-from-property: receiver, password, example.web.http-receiver.password"}],
              items_total=1)
    s = section(render_markdown(report(up=up), "ko"), KO_TITLE)
    assert ("- `web.xml`: 비밀 값이라 소스에 쓰지 않았습니다. `example.web.http-receiver.password`에 값이 없으면 "
            "애플리케이션이 시작하지 않으니 실행 환경에서 넣어 주세요(`receiver`의 `password`)") in s
    group = next(x for k, _t, x in UPGRADE_GROUPS_KO if k == "WEB_INIT_PARAM")
    assert "시작하지 않습니다" in group and "필요한" not in group
    en = section(render_markdown(report(up=up), "en"), EN_TITLE)
    assert "the application does not start without `example.web.http-receiver.password`" in en


def test_the_dispatcher_extension_words_say_the_same_in_both_languages():
    ko, en = guide_ko.UPGRADE_REASONS_KO["dispatcher-extension"], markdown.UPGRADE_REASONS_EN["dispatcher-extension"]
    # a near miss of the framework's own shapes, not "an extension the framework does not serve"
    assert "프레임워크가 받는 모양이 아니어서" in ko and "요청이 예전처럼 처리되는지 확인해 주세요" in ko
    assert "직접 처리하지 않는 확장자" not in ko
    assert "not one of the framework's shapes" in en and "does not serve" not in en


@pytest.mark.parametrize("code", ["XML_BEANS_KEPT", "MONGO_OPTIONAL", "NOT_WEB", "CONFIG_PATH"])
def test_names_equal_to_reason_codes_stay_names(code):
    from tests.report.test_upgrade_followups_ko import _reason_codes
    # a code's own reason may come without names (an unsafe bean id left out): that one is a reason
    for reason in sorted(_reason_codes() - set(markdown._own_bare_reasons(code))):
        line = guide_ko._upgrade_item_ko({"code": code, "file": "f.xml", "what": reason}, code)
        assert line.endswith(f"`{reason}`"), line
        assert guide_ko.UPGRADE_REASONS_KO[reason] not in line or guide_ko.UPGRADE_REASONS_KO[reason] in \
            guide_ko.UPGRADE_NAMES_KO.get(code, ""), line


def test_a_reason_is_read_only_before_the_first_colon():
    from tests.report.test_upgrade_followups_ko import _reason_codes
    for reason in sorted(_reason_codes()):
        it = {"code": "DATASOURCE_KEPT", "file": "f.xml", "what": f"password-literal: {reason}"}
        line = guide_ko._upgrade_item_ko(it, "DATASOURCE_KEPT")
        assert line == f"- `f.xml`: 비밀번호가 값으로 적혀 있음 — `{reason}`", line
    # a crafted path stays one finding: the names never become reasons
    it = {"code": "NOT_WEB", "file": "a/pom.xml", "what": "missing:encoding:too-large"}
    assert guide_ko._upgrade_item_ko(it, "NOT_WEB") == "- `a/pom.xml`: 모듈 `missing:encoding:too-large`"


def test_format_and_control_characters_are_removed():
    hostile = "a​b﻿c؜d⁠e\x07f­g"
    assert markdown.md_span(hostile) == "`abcdefg`"
    assert markdown.md_text(hostile) == "abcdefg"


def test_an_unchanged_or_unknown_earlier_version_is_said_so():
    same = info(from_version="2.0.0", to_version="2.0.0")
    ko, en = render_markdown(report(up=same), "ko"), render_markdown(report(up=same), "en")
    assert "- 프레임워크 버전: `2.0.0`(바뀌지 않았습니다)" in ko and "→" not in section(ko, KO_TITLE).split("|")[0]
    assert "이미 Spring Boot를 지원하는 버전이라 버전은 바꾸지 않고" in ko
    assert "- Framework version: `2.0.0` (unchanged)" in en and "was already on its Spring Boot line" in en
    unknown = info(from_version="unknown", to_version="2.0.0")
    ko = render_markdown(report(up=unknown), "ko")
    assert "- 프레임워크 버전: `2.0.0`(올리기 전 버전은 읽지 못했습니다)" in ko and "`unknown`" not in ko


def test_upgrade_texts_say_uploaded_not_raised():
    """In this feature "as uploaded" is 업로드한 그대로 ; 올리다 means raising the framework."""
    from sbmig.report.i18n import tr_line
    from tests.report.test_upgrade_followups_ko import lines
    for line in lines():
        assert "올린 그대로" not in tr_line("ko", line) and "올린 상태" not in tr_line("ko", line), line
    import inspect
    src = inspect.getsource(guide_ko.framework_upgrade_lines) + inspect.getsource(guide_ko._upgrade_after)
    assert "올린 그대로" not in src


@pytest.mark.parametrize("flag", ["dry-run", "stopped-after-plan"])
def test_a_run_without_a_build_does_not_speak_of_build_results(flag):
    r = converted()
    r.final_build, r.phases, r.unresolved = None, [], []
    r.flags.append(flag)
    r.manual_followups = []
    ko = render_markdown(r, "ko")
    lead = ko[ko.index("## 사내 프레임워크 프로젝트") if "## 사내" in ko else 0:ko.index("## 확인해 주세요")]
    assert "통과하지 않" not in lead and "빌드 로그" not in lead
    assert ("dry run이라" in lead) == (flag == "dry-run")
    assert ("빌드 전 단계에서 멈췄습니다" in lead) == (flag != "dry-run")


# ------------------------------------------------------------------------------------------- kind, items, properties
def test_upgrade_kind_comes_from_the_removed_web_xml():
    assert markdown.upgrade_kind(info()) == "application"
    versions = info(removed=[], kept_xml=[], counts={**COUNTS, "dispatcher_files": 0})
    assert markdown.upgrade_kind(versions) == "versions"
    ko = "\n".join(framework_upgrade_lines(report(up=versions)))
    en = "\n".join(en_lines(report(up=versions)))
    assert "프로젝트 구조는 바꾸지 않았습니다" in ko and "Spring Boot 애플리케이션으로 바꿨습니다" not in ko
    assert "structure was not changed" in en and "became a Spring Boot application" not in en
    para_ko = guide_ko._upgrade_paragraph(versions, "Example 프레임워크")
    para_en = markdown.upgrade_paragraph_en(versions, "the Example framework")
    assert "불러옵니다" not in para_ko and "imported" not in para_en      # no kept XML, no import clause
    full = render_markdown(report(up=versions), "ko")
    assert "프로젝트 구조는 바꾸지 않았고" in full


def test_a_module_is_made_an_application_only_when_its_web_xml_went():
    u = info(modules=[{"path": ".", "web": "true", "packaging": "war"},
                      {"path": "admin", "web": "true", "packaging": "war"}],
             removed=["admin/src/main/webapp/WEB-INF/web.xml"])
    assert not markdown.module_made_application(u, {"path": "."})
    assert markdown.module_made_application(u, {"path": "admin"})


def test_an_item_with_more_than_two_parts_is_a_file_with_sub_bullets():
    it = {"code": "DISPATCHER_CARRIED", "file": "src/main/resources/action-servlet.xml",
          "what": "urlMapping, simpleController; order-set: urlMapping; mvc-removed: annotation-driven; "
                  "interceptors-scoped: AuditInterceptor; application-wide: viewResolver; "
                  "addresses-may-open: component-scan, address-named-beans; same-class-in-root: a, b, +39980"}
    ko = guide_ko._upgrade_item_ko(it, "DISPATCHER_CARRIED")
    en = markdown.upgrade_item(it)
    assert ko.splitlines()[0] == "- `src/main/resources/action-servlet.xml`:"
    assert len([x for x in ko.splitlines() if x.startswith("  - ")]) == 7
    assert len([x for x in en.splitlines() if x.startswith("  - ")]) == 7
    assert "컴포넌트 스캔, 이름이 주소인 Bean" in ko and "`component-scan`" not in ko
    assert "외 39980개" in ko and "+39980" not in ko
    assert "and 39980 more" in en and "+39980" not in en


def test_properties_in_a_file_the_upgrade_changed_have_no_line_number():
    from sbmig.report.handover import PROPERTY_SEP, mark_upgraded_refs
    row = PROPERTY_SEP.join(["db.url", "container", "src/main/resources/ctx.xml:12, src/Main.java:3", "-", "-"])
    other = PROPERTY_SEP.join(["mail.host", "container", "src/main/resources/ctx.xml:20", "-", "-"])
    rows = mark_upgraded_refs([row, other], {"src/main/resources/ctx.xml"}, "spring.datasource.url=${db.url}\n")
    assert "src/main/resources/ctx.xml (now in application.properties), src/Main.java:3" in rows[0]
    assert "src/main/resources/ctx.xml (before the upgrade)" in rows[1]
    from sbmig.core.models import HandoverSummary
    r = report()
    r.handover = r.handover or HandoverSummary()
    r.handover.properties_to_set = rows
    ko = render_markdown(r, "ko")
    assert "`src/main/resources/ctx.xml`(업그레이드 전 위치)" in ko or "ctx.xml(업그레이드 전 위치)" in ko
    assert "(업그레이드 전 위치)라고 적은 곳은" in ko


def test_the_fix_loop_setting_is_upgrade_only_for_the_upgrade_way():
    r = report()
    assert markdown.fix_loop_setting(r.profile.framework) == "upgrade.fix_loop"
    r.profile.framework.way = ""
    assert markdown.fix_loop_setting(r.profile.framework) == "framework.fix_loop"


def test_the_settled_line_drops_the_loop_sentence_when_no_build_ran():
    old = "프로젝트입니다. 빌드 오류 자동 수정은 설정(upgrade.fix_loop)에 따라 켜 두었습니다."
    assert markdown._settled_words(old, True).endswith("빌드 오류는 자동으로 고치도록 했습니다.")
    assert markdown._settled_words(old, False) == "프로젝트입니다."
    assert "다른 항목" not in markdown._settled_words("올리지 않았습니다. 그 이유는 다른 항목에 있습니다. 끝.", True)


def _props_report(items=None):
    from sbmig.core.models import HandoverSummary
    from sbmig.report.handover import PROPERTY_SEP
    r = report(up=info(items=items if items is not None else [dict(x) for x in ITEMS]))
    r.handover = r.handover or HandoverSummary()
    r.handover.properties_to_set = [
        PROPERTY_SEP.join(["contextConfigLocation", "context-param", "web/WEB-INF/web.xml (before the upgrade)",
                           "Spring XML config is imported via @ImportResource (legacy-config/)", "-"]),
        PROPERTY_SEP.join(["stock.profile", "system-property", "web/WEB-INF/web.xml (before the upgrade)", "-",
                           "STOCK_PROFILE"])]
    r.handover.properties_guide = ["환경변수 표기: 점은 밑줄", "JNDI DataSource 는 사라집니다: legacy-config/ 사본의 "
                                   "<jee:jndi-lookup> 빈을 지우고"]
    return r


def test_an_upgraded_run_shows_no_restructure_copy_in_the_properties_section():
    r = _props_report(items=[])
    for lang in ("ko", "en"):
        sec = "\n".join(markdown.properties_lines(r.handover, r, lang))
        assert "legacy-config/" not in sec and "contextConfigLocation" not in sec
        assert "`stock.profile`" in sec and "환경변수 표기" in sec and "JNDI" not in sec


def test_the_jndi_hint_of_an_upgraded_run_comes_only_from_a_kept_jndi_datasource():
    r = _props_report(items=[{"code": "DATASOURCE_KEPT", "file": "ctx.xml", "what": "jndi-lookup: shopDs"}])
    ko = "\n".join(markdown.properties_lines(r.handover, r, "ko"))
    assert "내장 Tomcat에서는 JNDI DataSource를 찾을 수 없습니다" in ko and "legacy-config/" not in ko
    assert "XML에 그대로 둔 DB 연결 항목" in ko


def test_a_run_that_was_not_upgraded_keeps_its_properties_section():
    r = _props_report()
    r.upgrade = info(upgraded=False, items=[], items_total=0)
    ko = "\n".join(markdown.properties_lines(r.handover, r, "ko"))
    assert "contextConfigLocation" in ko and "legacy-config/ 사본" in ko


# ------------------------------------------------------------------------------------------- pipeline groups, new reasons
def test_every_pipeline_code_has_an_explicit_group():
    from sbmig.fwupgrade.pipeline import PIPELINE_REASONS
    assert set(PIPELINE_REASONS) <= set(markdown.PIPELINE_GROUPS)
    assert set(markdown.PIPELINE_GROUPS.values()) <= {"check", "not-converted", "safeguard"}


def test_boot_app_present_is_not_converted_and_says_what_to_do():
    u = info(items=[{"code": "WEB_FOLLOWUP", "file": "src/main/webapp/WEB-INF/web.xml",
                     "what": "boot-app-present: web.xml"}], items_total=1)
    assert list(markdown.upgrade_groups(u)) == ["WEB_FOLLOWUP"]
    ko = guide_ko._upgrade_item_ko(u.items[0], "WEB_FOLLOWUP")
    assert "Spring Boot가 `web.xml`을 읽지 않습니다" in ko and "직접 옮겨 주세요(`web.xml`)." in ko


def test_now_read_from_application_properties_is_decided_per_module():
    from sbmig.report.handover import PROPERTY_SEP, mark_upgraded_refs
    rows = [PROPERTY_SEP.join(["db.url", "container", "shop-web/src/main/resources/ctx.xml:3, "
                               "shop-batch/src/main/resources/ctx.xml:4", "-", "-"])]
    touched = {"shop-web/src/main/resources/ctx.xml", "shop-batch/src/main/resources/ctx.xml"}
    props = {"shop-web/": "spring.datasource.url=${db.url}\n", "shop-batch/": "x=1\n"}
    cell = mark_upgraded_refs(rows, touched, props)[0].split(PROPERTY_SEP)[2]
    assert "shop-web/src/main/resources/ctx.xml (now in application.properties)" in cell
    assert "shop-batch/src/main/resources/ctx.xml (before the upgrade)" in cell


def test_a_reactor_headline_names_the_modules_made_applications():
    u = info(modules=[{"path": "web", "web": "true", "packaging": "war"},
                      {"path": "core", "web": "false", "packaging": "jar"}],
             removed=["web/src/main/webapp/WEB-INF/web.xml"])
    assert markdown.made_applications(u) == ["web"] and not markdown.whole_project_made(u)
    en = markdown.upgrade_paragraph_en(u, "the Example framework")
    assert "the web module `web` became a Spring Boot application" in en and "the project became" not in en
    ko = guide_ko._upgrade_paragraph(u, "Example 프레임워크")
    assert "웹 모듈(`web`)을 Spring Boot 애플리케이션으로 바꿨습니다" in ko


def test_the_near_miss_and_the_proxy_names_read_as_what_they_are():
    it = {"code": "DISPATCHER_CARRIED", "file": "a-servlet.xml",
          "what": "no-json-view: json; root-proxying-applies: annotation-driven, config; "
                  "addresses-may-open: component-scan, address-named-beans"}
    ko = guide_ko._upgrade_item_ko(it, "DISPATCHER_CARRIED")
    assert "Spring Boot 설정으로 바꾸지 못한 이유: JSON 뷰 Bean이 없음(`json`). 설정 파일을 그대로 옮겨 불러옵니다." in ko
    assert "`tx:annotation-driven, aop:config`" in ko and "확인해 주세요(`tx:annotation-driven, aop:config`)." in ko
    assert "이름이 주소인 Bean도 받습니다" in ko and "(컴포넌트 스캔, 이름이 주소인 Bean)." in ko
    en = markdown.upgrade_item(it)
    assert "not turned into Spring Boot settings because of no JSON view bean (`json`)" in en
    assert "`tx:annotation-driven, aop:config`" in en


@pytest.mark.parametrize("code", ["filter-scope-wider", "filter-dispatcher-types", "welcome-file-not-served",
                                  "welcome-files-not-listed", "annotated-controllers", "boot-app-present",
                                  "dispatcher-extension", "filter-order-differs", "filter-without-mapping",
                                  "annotated-controllers-unchecked", "single-dispatcher", "root-files-open",
                                  "json-view-replaced", "json-view-kept", "project-configurer", "property-override",
                                  "application-wide"])
def test_filter_welcome_and_scan_sentences_say_what_changed_and_what_to_do(code):
    ko, en = guide_ko.UPGRADE_REASONS_KO[code], markdown.UPGRADE_REASONS_EN[code]
    assert ko.endswith("주세요") and ". " in ko, ko
    assert not _wording_problems(ko), ko
    assert ". " in en, en


def test_done_in_this_run_needs_a_recipe_result_that_succeeded():
    r = report()
    assert markdown.conversion_ran(r)
    r.phases = [p for p in r.phases if not p.rewrite_results]
    assert not markdown.conversion_ran(r)
    assert not any("JDK 21 and Jakarta conversion" in x for x in framework_lines(r, "en"))


def test_the_settled_line_of_a_versions_upgrade_says_what_was_done():
    u = info(removed=[], kept_xml=[], from_version="2.0.0", to_version="2.0.0")
    r = report(up=u)
    ko = render_markdown(r, "ko")
    assert "pom과 설정을 Spring Boot를 지원하는 프레임워크 버전에 맞췄습니다" in ko
    assert "프로젝트를 Spring Boot 애플리케이션으로 바꿨습니다" not in ko


def test_an_unavailable_stop_leads_with_who_acts():
    from sbmig.loop import upgrade as up_mod
    from sbmig.report.i18n import tr_line
    ko = tr_line("ko", "run aborted: " + up_mod.UNAVAILABLE_PREFIX + "upgrade.min_version is empty — set it")
    assert ko.startswith("실행 중단: 이 서버의 설정으로는 이 프로젝트의 프레임워크 업그레이드를 진행할 수 없습니다. "
                         "업로드한 프로젝트는 바꾸지 않았습니다. 다음 내용을 운영 담당자에게 전달해 주세요. ")


def test_the_settled_line_of_a_single_module_upgrade_names_the_project():
    u = info(modules=[{"path": ".", "web": "true", "packaging": "war"}])
    assert markdown.whole_project_made(u)
    ko = render_markdown(report(up=u), "ko")
    assert "프로젝트를 Spring Boot 애플리케이션으로 바꿨습니다" in ko and "프로젝트의 웹 모듈을" not in ko


def test_english_items_keep_the_code_quotes_of_their_own_sentences():
    it = {"code": "WEB_FOLLOWUP", "file": "web.xml", "what": "welcome-file-not-served: index.jsp"}
    en = markdown.upgrade_item(it)
    assert "\\`" not in en and "answer `/` or their folder" in en


def test_a_failed_build_without_a_conversion_speaks_of_the_build_only():
    from tests.report.test_framework_scope import _failed_no_loop
    r = _failed_no_loop()
    r.phases = [p for p in r.phases if not p.rewrite_results]
    ko = render_markdown(r, "ko")
    assert "빌드가 통과하지 않았습니다. 이번 실행에서는 자동 변환이 실행되지 않았습니다." in ko
    assert "## 남은 빌드 오류 — 1건" in ko and "「남은 빌드 오류」" in ko
    assert "변환 뒤" not in ko.split("## 코드 수정 내역")[0].split("## 확인해 주세요")[0]
    r2 = _failed_no_loop()
    assert "## 변환 뒤 남은 빌드 오류 — 1건" in render_markdown(r2, "ko")


@pytest.mark.parametrize("kept", [False, True])
def test_the_upgrade_paragraph_keeps_one_subject_per_sentence(kept):
    u = info(modules=[{"path": ".", "web": "true", "packaging": "war"}],
             **({"from_version": "2.0.0"} if kept else {}))
    ko = guide_ko._upgrade_paragraph(u, "Example 프레임워크")
    first = ko.split(". ")[0]
    assert ("버전은 그대로 두었습니다" in first) == kept
    assert "프로젝트를 Spring Boot 애플리케이션으로 바꿨습니다" in ko and ko.count("바꾸") <= 1


def test_the_no_fix_loop_line_without_a_conversion_points_at_the_build_errors():
    from sbmig.analyze.framework import no_fix_loop_followup
    from tests.report.test_framework_scope import _failed_no_loop
    r = _failed_no_loop()
    r.phases = [p for p in r.phases if not p.rewrite_results]
    r.manual_followups = [no_fix_loop_followup(1, converted=False)]
    ko = render_markdown(r, "ko")
    check = ko[ko.index("## 확인해 주세요"):]
    assert "**남은 빌드 오류 1건** — 자동으로 고치지 않았습니다. 아래 「남은 빌드 오류」를 봐 주세요." in check
    assert "변환 뒤" not in check.split("## 코드 수정 내역")[0]


def _mixed_reactor():
    return info(from_version="1.0.0", to_version="2.0.0",
                modules=[{"path": "shop-core", "web": "false", "packaging": "jar", "from_version": "1.0.0"},
                         {"path": "shop-web", "web": "true", "packaging": "war", "from_version": "2.0.0"},
                         {"path": "shop-api", "web": "false", "packaging": "jar", "from_version": ""}],
                removed=["shop-web/src/main/webapp/WEB-INF/web.xml"])


def test_a_reactor_on_different_versions_is_not_kept_and_shows_each_modules_version():
    u = _mixed_reactor()
    assert markdown.versions_differ(u) and not markdown.version_kept(u)
    ko = "\n".join(framework_upgrade_lines(report(up=u)))
    assert "| 모듈 | 처리 | 패키징 | 올리기 전 버전 |" in ko
    assert "| `shop-core` | 버전과 XML 설정에서 필요한 부분만 고침 | `jar` | `1.0.0` |" in ko
    assert "| `shop-api` | 버전과 XML 설정에서 필요한 부분만 고침 | `jar` | - |" in ko
    assert "`1.0.0` → `2.0.0`(모듈마다 올리기 전 버전이 달라 가장 낮은 버전을 적었습니다" in ko
    assert "바뀌지 않았습니다" not in ko
    en = "\n".join(en_lines(report(up=u)))
    assert "`shop-core` (not web, jar, from `1.0.0`)" in en and "`shop-api` (not web, jar)" in en


def test_a_single_version_project_keeps_its_module_table():
    u = info(modules=[{"path": ".", "web": "true", "packaging": "war", "from_version": "1.0.0"},
                      {"path": "batch", "web": "false", "packaging": "jar", "from_version": "1.0.0"}])
    ko = "\n".join(framework_upgrade_lines(report(up=u)))
    assert "| 모듈 | 처리 | 패키징 |" in ko and "올리기 전 버전" not in ko


def test_a_version_kept_needs_every_module_on_the_target():
    u = info(from_version="2.0.0", to_version="2.0.0",
             modules=[{"path": ".", "web": "true", "packaging": "war", "from_version": "2.0.0"}])
    assert markdown.version_kept(u)
    # an older record without module versions: a raised family version means it was not kept
    old = info(from_version="2.0.0", to_version="2.0.0", counts={**COUNTS, "family_versions": 2})
    assert not markdown.version_kept(old)


def test_shape_may_open_names_the_keys_that_switch_each_shape_off():
    it = {"code": "WEB_FOLLOWUP", "file": "shop-boot/pom.xml", "what": "shape-may-open: mvc, json"}
    ko = guide_ko._upgrade_item_ko(it, "WEB_FOLLOWUP", "Example")
    assert ko.endswith("설정에 다음 줄을 넣어 꺼 주세요: `example.web.mvc.enabled=false`, "
                       "`example.web.json.enabled=false`.")
    assert not _wording_problems(ko)
    en = markdown.upgrade_item(it, fw="Example")
    assert en.endswith("switch each off in its configuration: `example.web.mvc.enabled=false`, "
                       "`example.web.json.enabled=false`.")
    assert "<framework>.web.mvc.enabled=false" in guide_ko._upgrade_item_ko(it, "WEB_FOLLOWUP")


def test_a_json_view_item_reads_well_with_and_without_names():
    for what, tail in (("shopDao; json-view-kept: jsonView", "지금의 JSON 뷰로 바꿔 주세요(`jsonView`)."),
                       ("json-view-kept", "지금의 JSON 뷰로 바꿔 주세요.")):
        ko = guide_ko._upgrade_item_ko({"code": "XML_BEANS_KEPT", "file": "ctx.xml", "what": what}, "XML_BEANS_KEPT")
        assert ko.endswith(tail) and "애플리케이션이 시작하지 않으니" in ko, ko
        assert "`json-view-kept`" not in ko



def test_module_rows_say_what_happened_to_each_module():
    u = info(modules=[{"path": "classic", "web": "true", "packaging": "war", "changed": "true"},
                      {"path": "bootold", "web": "false", "packaging": "war", "boot_style": "true", "changed": "true"},
                      {"path": "untouched", "web": "false", "packaging": "jar", "changed": "false"}],
             removed=["classic/src/main/webapp/WEB-INF/web.xml"])
    ko = "\n".join(framework_upgrade_lines(report(up=u)))
    assert "| `bootold` | Spring Boot 방식 모듈(프레임워크 버전만 올림) | `war` |" in ko
    assert "| `untouched` | 바꾼 것 없음 | `jar` |" in ko
    en = "\n".join(en_lines(report(up=u)))
    assert "`bootold` (Spring Boot style module (framework version raised), war)" in en
    assert "`untouched` (not changed, jar)" in en and "not web" not in en.split("- Modules:")[1].split("\n")[0]


def test_the_not_web_sentence_is_true_for_a_module_that_was_not_changed():
    ko = dict((k, s) for k, _, s in UPGRADE_GROUPS_KO)["NOT_WEB"]
    en = dict((k, s) for k, _, s in UPGRADE_GROUPS_EN)["NOT_WEB"]
    assert ko == ("`web.xml`이 없는 모듈이라 Spring Boot 애플리케이션으로 바꾸지 않고 실행 방식을 그대로 두었습니다. 이 "
                  "모듈을 실행하는 방법(배치, 직접 만든 `main` 등)이 새 버전에서도 동작하는지 확인해 주세요.")
    assert en == ("These modules have no `web.xml`: they were not made Spring Boot applications and the way they are "
                  "started was left as it is; check that it (batch, own `main`) still works on the new version.")
    assert "버전과 XML 설정만" not in ko and "only their versions" not in en


def test_a_boot_style_module_raised_through_its_parent_reads_as_raised():
    u = info(modules=[{"path": ".", "web": "false", "packaging": "pom", "from_version": "", "changed": "true"},
                      {"path": "app", "web": "false", "packaging": "war", "from_version": "1.0.0",
                       "boot_style": "true", "changed": "true"}], removed=[])
    ko = "\n".join(framework_upgrade_lines(report(up=u)))
    assert "| `app` | Spring Boot 방식 모듈(프레임워크 버전만 올림) | `war` |" in ko


# ------------------------------------------------------------------------------------------- rootless upgrade (v2.1z-co)
def _rows_with_edited() -> UpgradeInfo:
    return info(modules=[{"path": "APP/WEB", "web": "true", "packaging": "war"},
                         {"path": "APP/BATCH", "web": "false", "packaging": "jar", "changed": "true", "edited": "false"},
                         {"path": "APP/LIB", "web": "false", "packaging": "jar", "changed": "true", "edited": "true"},
                         {"path": "APP/OLD", "web": "false", "packaging": "jar", "changed": "true"}])


def test_module_row_says_when_only_the_parent_pom_changed():
    ko = section(render_markdown(report(up=_rows_with_edited()), "ko"), KO_TITLE)
    assert "| `APP/BATCH` | 파일은 그대로이고 부모 pom의 변경이 적용됨 | `jar` |" in ko
    assert "| `APP/LIB` | 버전과 XML 설정에서 필요한 부분만 고침 | `jar` |" in ko
    assert "| `APP/OLD` | 버전과 XML 설정에서 필요한 부분만 고침 | `jar` |" in ko        # older record: as before
    en = section(render_markdown(report(up=_rows_with_edited()), "en"), EN_TITLE)
    assert "`APP/BATCH` (files untouched, the parent pom's changes apply, jar)" in en
    assert "`APP/LIB` (not web, jar)" in en and "`APP/OLD` (not web, jar)" in en


def test_ear_module_item_in_both_languages_and_a_jar_module_as_before():
    items = [{"code": "NOT_WEB", "file": "APP/EAR/pom.xml", "what": "ear-packaging: APP/EAR"},
             {"code": "NOT_WEB", "file": "APP/BATCH/pom.xml", "what": "APP/BATCH"}]
    up = info(items=items, items_total=2)
    ko = section(render_markdown(report(up=up), "ko"), KO_TITLE)
    assert ("- `APP/EAR/pom.xml`: 이 EAR에 들어가는 WAR가 Spring Boot 애플리케이션으로 바뀌었습니다(Jakarta Servlet 6). "
            "EAR를 배포하는 서버가 이 버전을 지원하는지, `application.xml`의 버전을 올려야 하는지 확인해 주세요"
            "(`APP/EAR`).") in ko
    assert "- `APP/BATCH/pom.xml`: 모듈 `APP/BATCH`" in ko
    en = section(render_markdown(report(up=up), "en"), EN_TITLE)
    assert ("`APP/EAR/pom.xml`: the WAR this EAR packages is now a Spring Boot application (Jakarta Servlet 6): check "
            "that the server the EAR is deployed to supports that line and whether the version of `application.xml` "
            "has to be raised (`APP/EAR`).") in en
    assert "`APP/BATCH/pom.xml`: module `APP/BATCH`" in en


def test_core_bean_kept_without_a_moved_datasource_reads_true():
    up = info(items=[{"code": "CORE_BEAN_KEPT", "file": "APP/WEB/src/main/resources/ctx.xml",
                      "what": "datasource-not-moved: txManager"}], items_total=1)
    ko = section(render_markdown(report(up=up), "ko"), KO_TITLE)
    assert "- `APP/WEB/src/main/resources/ctx.xml`: DB 연결을 설정 파일로 옮기지 않아 함께 남긴 Bean — `txManager`" in ko
    en = section(render_markdown(report(up=up), "en"), EN_TITLE)
    assert "kept because no datasource was moved to `spring.datasource.*` — `txManager`" in en
