"""Both reports tell what the step that rewrites imported Spring XML bean definitions as Java configuration did, from
the record only (`RunReport.bean_java`, docs/INTERFACES.md "v2.1z-dv" parts 6, 7, 9a): the English section "Bean
definitions as Java configuration" and the Korean 「XML 빈 설정을 Java 설정으로 옮겼습니다」 (or one calm line when
nothing was moved). A report without the record renders exactly as before. Record text is data and stays inert."""
from __future__ import annotations

import re

import pytest

from sbmig.core.models import BeanJavaInfo
from sbmig.report import beanjava as bj
from sbmig.report import guide_ko, render_markdown
from sbmig.report import markdown as md
from sbmig.report.i18n import tr, tr_line
from sbmig.report.result_line import ATTENTION_FLAGS

from .test_framework_upgrade_report import info as upgrade_info
from .test_framework_upgrade_report import report as upgrade_report
from .test_handover import make_report
from .test_report_i18n import _wording_problems

R = "app-boot/src/main/resources/legacy-config"
J = "app-boot/src/main/java/com/example/app"
HANDOVER_LINE = ("Spring XML bean definitions were rewritten as Java configuration by the LLM (12 definition(s) in 2 "
                 "class(es)); the build passed and the application was not started: start it and check these classes: "
                 "ApplicationContextDaoBeanConfig, ApplicationContextBeanConfig")
ONE_CLASS_LINE = ("Spring XML bean definitions were rewritten as Java configuration by the LLM (1 definition(s) in 1 "
                  "class(es)); the build passed and the application was not started: start it and check these classes: "
                  "ContextBeanConfig")


UNCONFIRMED_LINE = ("bean definitions as Java configuration: the tree could not be put back to commit 0a1b2c3d4e5f when "
                    "the step tried to take its changes back; no build confirmed the delivered tree: compare it with that "
                    "commit")
# the elements moved by rule, exactly as sbmig.loop.beanjava_step.applied_line writes them
RULE_LINE = ("Spring XML elements were moved to Java configuration by rule, without the LLM: component-scan 2, "
             "aspectj-autoproxy 1, alias 1, annotation-config 1 (classes: ABeanConfig, BBeanConfig); the build passed and "
             "the application was not started: start it and check: the classes the component scan finds, the aspects, "
             "the beans used by an alias, the beans wired by annotations")
RULE_ALIAS_LINE = ("Spring XML elements were moved to Java configuration by rule, without the LLM: alias 1 (classes: "
                   "ABeanConfig); the build passed and the application was not started: start it and check: the beans "
                   "used by an alias")
RULE_NO_CLASS_LINE = ("Spring XML elements were moved to Java configuration by rule, without the LLM: annotation-config 1 "
                      "(classes: none needed); the build passed and the application was not started: start it and check: "
                      "the beans wired by annotations")
RULE_AND_BEANS_LINE = (ONE_CLASS_LINE + "; also moved by rule, without the LLM: component-scan 1 (classes: "
                       "ContextBeanConfig); check at start: the classes the component scan finds")
RULE_JOBS_LINE = ("Spring XML elements were moved to Java configuration by rule, without the LLM: scheduled-tasks 1, "
                  "scheduler 2 (classes: ABeanConfigScheduling); the build passed and the application was not started: "
                  "start it and check: the scheduled jobs run at their times, the pool of the scheduler")
RULE_JOBS_AND_BEANS_LINE = (ONE_CLASS_LINE + "; also moved by rule, without the LLM: scheduled-tasks 1 (classes: "
                            "ContextBeanConfig, ContextBeanConfigScheduling); check at start: the scheduled jobs run at "
                            "their times")
UNCONFIRMED_NO_SHA = UNCONFIRMED_LINE.replace("0a1b2c3d4e5f", "?")


def handover_lines() -> list[str]:
    """The step's hand-over lines in the exact shape of B's constants (also fed to tests/report/test_report_i18n.py)."""
    return [HANDOVER_LINE, ONE_CLASS_LINE, UNCONFIRMED_LINE, RULE_LINE, RULE_ALIAS_LINE, RULE_NO_CLASS_LINE,
            RULE_AND_BEANS_LINE, RULE_JOBS_LINE, RULE_JOBS_AND_BEANS_LINE]


def rows_applied() -> list[dict]:
    return [
        {"xml": f"{R}/applicationContext-dao.xml", "app": f"{J}/Application.java", "state": "moved", "why": "",
         "xml_state": "deleted", "java": [f"{J}/ApplicationContextDaoBeanConfig.java"],
         "beans_java": ["dataSource", "sqlSessionFactory", "orderDao", "userDao", "dao"], "beans_xml": [], "asks": 1},
        {"xml": f"{R}/applicationContext.xml", "app": f"{J}/Application.java", "state": "moved", "why": "",
         "xml_state": "reduced", "java": [f"{J}/ApplicationContextBeanConfig.java", f"{J}/ApplicationContextHelper.java"],
         "beans_java": ["a", "b", "c", "d", "e", "f", "g"],
         "beans_xml": [{"name": "tx:annotation-driven", "why": "namespace-element"},
                       {"name": "baseDao", "why": "parent-child"},
                       {"name": "mailSender", "why": "model-kept"},
                       {"name": "factoryUser", "why": "factory-reference"},
                       {"name": "oddOne", "why": "brand-new-reason"}], "asks": 2},
        {"xml": f"{R}/security.xml", "app": f"{J}/Application.java", "state": "unchanged", "why": "nothing-offered",
         "xml_state": "kept", "java": [], "beans_java": [], "beans_xml": [], "asks": 0},
        {"xml": f"{R}/big.xml", "app": f"{J}/Application.java", "state": "unchanged", "why": "too-large",
         "xml_state": "kept", "java": [], "beans_java": [], "beans_xml": [], "asks": 0},
        {"xml": f"{R}/kept-all.xml", "app": f"{J}/Application.java", "state": "unchanged", "why": "model-kept",
         "xml_state": "kept", "java": [], "beans_java": [], "beans_xml": [], "asks": 1},
    ]


def info(status: str = "applied", reason: str = "", rows=None, **kw) -> BeanJavaInfo:
    base = dict(status=status, reason=reason, commit="abcdef0123456789" if status == "applied" else "",
                asks=3, builds=1, files=rows_applied() if rows is None else rows,
                counts={"files": 4, "moved": 12, "staying": 6}, unresolved=1)
    base.update(kw)
    return BeanJavaInfo(**base)


def report(rec: BeanJavaInfo | None, follow=(), flags=(), **kw):
    r = make_report(**kw)
    r.bean_java = rec
    r.manual_followups = list(follow) + list(r.manual_followups)
    r.flags = list(r.flags) + list(flags)
    return r


def applied_report(**kw):
    return report(info(), [HANDOVER_LINE], [bj.FLAG_APPLIED], **kw)


def section(text: str, head: str) -> str:
    start = text.index(head)
    nxt = text.find("\n## ", start + len(head))
    return text[start:nxt if nxt >= 0 else len(text)]


# ------------------------------------------------------------------------------------------- no record
def test_a_report_without_the_record_renders_as_before():
    plain = make_report()
    assert plain.bean_java is None
    for lang in ("en", "ko"):
        assert render_markdown(plain, lang) == render_markdown(report(None), lang)
    assert bj.TITLE_EN not in render_markdown(plain, "en")
    assert "XML 빈 설정" not in render_markdown(plain, "ko")


# ------------------------------------------------------------------------------------------- applied
def test_applied_en_section():
    en = section(render_markdown(applied_report(), "en"), f"## {bj.TITLE_EN}")
    assert "Status `applied`: the LLM rewrote 12 bean definitions of the imported Spring XML as 2 Java configuration " \
           "classes; the build passed on this tree (1 build, 3 LLM calls, commit `abcdef012345`)." in en
    assert "**The application was not started.**" in en
    assert "Counts: `files` 4, `moved` 12, `staying` 6" in en
    assert "1 location (a pattern" in en
    assert (f"| `{R}/applicationContext-dao.xml` | `moved` | `deleted` | `ApplicationContextDaoBeanConfig` | 5 | 0 | - |"
            in en)
    assert "`ApplicationContextBeanConfig`, `ApplicationContextHelper` | 7 | 5 |" in en
    assert f"| `{R}/big.xml` | `unchanged` | `kept` | - | - | - | larger than the size limit |" in en
    assert f"| `{R}/kept-all.xml` | `unchanged` | `kept` | - | - | - | the LLM kept every offered element" in en
    assert f"- `baseDao` in `{R}/applicationContext.xml`: an abstract or parent / child definition" in en
    assert "- `mailSender`" in en and "the LLM kept it in the XML" in en
    assert "- `oddOne`" in en and "reason `brand-new-reason`" in en


def test_applied_ko_section_and_check_item():
    ko = render_markdown(applied_report(), "ko")
    sec = section(ko, f"## {bj.TITLE_KO}")
    assert "XML 파일에 있던 빈 정의 12개를 Java 설정 클래스 2개로 옮겼습니다. 빌드는 통과했습니다." in sec
    assert "| `…/applicationContext-dao.xml` (파일 삭제) | `ApplicationContextDaoBeanConfig` | 5 | 0 |" in sec
    assert "| `…/applicationContext.xml` (일부 남음) | `ApplicationContextBeanConfig`, `ApplicationContextHelper` | 7 | 5 |" \
        in sec
    assert "- `tx:annotation-driven`: 네임스페이스 요소는 옮기지 않고 XML에 둡니다." in sec
    assert "- `baseDao`: 부모 정의와 자식 정의는 옮기지 않고 XML에 둡니다." in sec
    assert "- `oddOne`: 이 빈은 XML에 그대로 둡니다." in sec           # an unknown reason gets a neutral sentence
    assert "brand-new-reason" not in ko
    assert f"- `{R}/big.xml`: 파일이 커서 LLM에 맡기지 않고 그대로 두었습니다." in sec
    assert f"- `{R}/kept-all.xml`: LLM이 이 파일의 빈을 모두 XML에 두는 편이 낫다고 판단해 그대로 두었습니다." in sec
    # the section comes before the check list it points to, and the check list holds the hand-over item
    assert ko.index(f"## {bj.TITLE_KO}") < ko.index("## 확인해 주세요")
    checks = section(ko, "## 확인해 주세요")
    item = next(x for x in checks.splitlines() if "Java 설정 클래스 2개로 옮겼습니다" in x)
    assert "애플리케이션을 띄워 보지는 않았습니다" in item
    assert "`ApplicationContextDaoBeanConfig`, `ApplicationContextBeanConfig`" in item
    for text in (sec, item):
        assert not _wording_problems(text.replace(bj.TITLE_KO, "")), _wording_problems(text)
        assert "—" not in text and "→" not in text


def test_the_ko_table_uses_full_paths_when_two_files_share_a_name():
    rows = rows_applied()[:2]
    rows[1] = {**rows[1], "xml": "other-boot/src/main/resources/applicationContext-dao.xml"}
    ko = render_markdown(report(info(rows=rows)), "ko")
    assert f"| `{R}/applicationContext-dao.xml` (파일 삭제) |" in ko
    assert "| `other-boot/src/main/resources/applicationContext-dao.xml` (일부 남음) |" in ko


def test_a_row_that_holds_counts_instead_of_names():
    rows = [{"xml": f"{R}/a.xml", "app": "", "state": "moved", "why": "", "xml_state": "reduced",
             "java": [f"{J}/ABeanConfig.java"], "beans_java": 4, "beans_xml": 2, "asks": 1}]
    r = report(info(rows=rows))
    en, ko = render_markdown(r, "en"), render_markdown(r, "ko")
    assert "| `ABeanConfig` | 4 | 2 |" in en and "- 2 more without names in the record" in en
    assert "| `ABeanConfig` | 4 | 2 |" in ko and "이름을 적지 않은 빈 2개도 XML에 그대로 두었습니다." in ko
    assert bj.moved_totals(r) == (4, 1, ["ABeanConfig"])


# ------------------------------------------------------------------------------------------- not moved
@pytest.mark.parametrize("status,reason", [
    ("skipped", "build-not-passed"), ("skipped", "no-llm"), ("not-applied", "nothing-accepted"),
    ("not-applied", "build-unclear"), ("not-applied", "build-failed"), ("not-applied", "stopped"),
    ("not-applied", "some-future-reason"), ("skipped", "")])
def test_skipped_and_not_applied_are_one_calm_line(status, reason):
    rows = [] if status == "skipped" else [{**x, "state": "unchanged", "why": "rolled-back", "xml_state": "kept",
                                            "java": [], "beans_java": []} for x in rows_applied()]
    r = report(info(status, reason, rows=rows))
    ko = render_markdown(r, "ko")
    sec = section(ko, f"## {bj.TITLE_KO_NOT_MOVED}\n")
    body = [x for x in sec.splitlines()[1:] if x.strip()]
    assert len(body) == 1, body
    assert body[0].endswith("XML 파일은 전처럼 애플리케이션 클래스에서 불러옵니다.")
    assert not re.search("실패|미완료|failed", body[0]) and not _wording_problems(body[0])
    if reason in bj.REASON_KO:
        assert body[0].startswith(bj.REASON_KO[reason])
    assert bj.TITLE_KO not in ko and "Java 설정 클래스" not in section(ko, "## 확인해 주세요")
    en = section(render_markdown(r, "en"), f"## {bj.TITLE_EN}")
    assert f"Status `{status}`" in en and "the XML files are imported as before" in en
    if reason and reason not in bj.REASON_EN:
        assert f"reason `{reason}`" in en
    assert "Beans staying" not in en


@pytest.mark.parametrize("status,reason", [("skipped", "no-module"), ("skipped", "tree-dirty")])
def test_the_agents_own_problems_are_plain_for_the_requester_and_named_for_the_operator(status, reason):
    r = report(info(status, reason, rows=[]))
    ko = section(render_markdown(r, "ko"), f"## {bj.TITLE_KO_NOT_MOVED}\n")
    assert ko.splitlines()[2] == ("이번 실행에서는 XML 빈 설정을 Java 설정으로 옮기지 않았습니다. XML 파일은 전처럼 "
                                  "애플리케이션 클래스에서 불러옵니다. 따로 하실 일은 없습니다.")
    en = section(render_markdown(r, "en"), f"## {bj.TITLE_EN}")
    assert bj.REASON_EN[reason] in en
    if reason == "no-module":
        assert "the agent's bean-java package (`sbmig.beanjava`) could not be loaded" in en


def test_a_stop_before_anything_was_applied():
    rows = [{**rows_applied()[0], "state": "unchanged", "why": "stopped", "xml_state": "kept", "java": [],
             "beans_java": []}]
    r = report(info("not-applied", "stopped", rows=rows))
    assert "a stop request came before anything of this file was applied" in render_markdown(r, "en")
    assert render_markdown(r, "ko").count("실행을 멈추라는 요청이 있어서 XML 빈 설정은 Java 설정으로 옮기지 않았습니다.") == 1


def test_nothing_to_ask_is_quiet_and_never_mentions_the_llm():
    rows = [{**rows_applied()[2]}, {**rows_applied()[3]}]
    r = report(info("not-applied", "nothing-to-ask", rows=rows, asks=0, builds=0))
    ko = render_markdown(r, "ko")
    line = section(ko, f"## {bj.TITLE_KO_NOT_MOVED}\n").splitlines()[2]
    assert line == ("불러오는 XML 파일에서 Java 설정으로 옮길 수 있는 빈 정의를 찾지 못했습니다. XML 파일은 전처럼 "
                    "애플리케이션 클래스에서 불러옵니다. 따로 하실 일은 없습니다.")
    assert "LLM" not in line and not _wording_problems(line)
    assert "Java 설정 클래스" not in section(ko, "## 확인해 주세요")
    en = section(render_markdown(r, "en"), f"## {bj.TITLE_EN}")
    assert "reason `nothing-to-ask`: nothing of the step is in the result; no XML file was sent to the LLM (each " \
           "file's reason is in the table below), so nothing was built; the XML files are imported as before " \
           "(0 builds, 0 LLM calls)." in en


def test_rollback_failed_reads_per_status():
    r = report(info("not-applied", "rollback-failed", rows=[]))
    assert "taking one file back between builds failed" in render_markdown(r, "en")
    assert render_markdown(r, "ko").count("빌드 사이에 파일을 되돌리는 중에 문제가 생겨서 XML 빈 설정은") == 1
    u = report(info("unconfirmed", "rollback-failed", rows=[]), flags=[bj.FLAG_UNCONFIRMED])
    assert "taking one file back between builds" not in render_markdown(u, "en")


def test_unconfirmed_both_renderers():
    rows = [{**x, "state": "unchanged", "why": "rollback-failed", "xml_state": "unknown"} for x in rows_applied()[:2]]
    rows.append({**rows_applied()[3], "why": "too-large"})        # a file never asked stays as it was
    r = report(info("unconfirmed", "build-unclear", rows=rows),
               follow=[UNCONFIRMED_LINE], flags=[bj.FLAG_UNCONFIRMED], success=False)
    en = section(render_markdown(r, "en"), f"## {bj.TITLE_EN}")
    assert "Status `unconfirmed`, reason `build-unclear`" in en and f"flag `{bj.FLAG_UNCONFIRMED}`" in en
    assert "the step tried to take its changes back and could not put the tree back" in en
    assert "the delivered tree may still hold part of them" in en
    # no row claims a state nobody knows; the file never asked keeps its own reason
    assert f"| `{R}/applicationContext-dao.xml` | `unknown` | `unknown` | `ApplicationContextDaoBeanConfig` | - | - | " \
           "the step could not take its " \
           "changes back: the state of this file is not known |" in en
    assert f"| `{R}/big.xml` | `unchanged` | `kept` | - | - | - | larger than the size limit |" in en
    assert "taken back" not in en.replace("tried to take its changes back", "").replace("could not take its changes "
                                                                                         "back", "")
    assert "kept`" not in en.replace(f"`{R}/big.xml` | `unchanged` | `kept`", "")
    ko = render_markdown(r, "ko")
    sec = section(ko, f"## {bj.TITLE_KO_NOT_MOVED}\n")
    assert bj.UNCONFIRMED_LINE_KO in sec
    assert "되돌렸지만" not in render_markdown(r, "ko")
    assert "| XML 파일 |" not in sec                                   # no table suggests which files moved
    first = section(ko, "## 확인해 주세요").split("\n1. ", 1)[1].splitlines()[0]
    assert first.startswith("**빌드로 확인되지 않은 결과**: 빌드가 통과한 뒤 XML 빈 설정을 Java 설정으로 옮겼다가 "
                            "되돌리려 했지만 되돌리지 못했습니다. 넘겨드린 결과에 옮긴 내용 일부가 남아 있을 수 있고")
    assert "커밋 `0a1b2c3d4e5f`" in first
    # the step's English line is said by that first item, not a second time
    checks = section(ko, "## 확인해 주세요")
    assert "옮기기 전의 프로젝트는 커밋 0a1b2c3d4e5f에 있으니" not in checks
    assert checks.count("빌드로 확인되지 않은 결과") == 1
    assert UNCONFIRMED_LINE in render_markdown(r, "en")
    assert not _wording_problems(bj.UNCONFIRMED_LINE_KO) and not _wording_problems(first)


def test_flags_help_and_attention():
    assert bj.FLAG_UNCONFIRMED in ATTENTION_FLAGS and bj.FLAG_APPLIED not in ATTENTION_FLAGS
    for flag in (bj.FLAG_APPLIED, bj.FLAG_UNCONFIRMED):
        assert flag in md.FLAG_HELP and tr("ko", md.FLAG_HELP[flag]) != md.FLAG_HELP[flag]
        assert not _wording_problems(tr("ko", md.FLAG_HELP[flag]))
    assert f"- `{bj.FLAG_APPLIED}`: after the build passed" in render_markdown(applied_report(), "en")


# ------------------------------------------------------------------------------------------- data stays inert
def test_record_text_is_data():
    evil = "<script>x</script>|`b`\n# head"
    rows = [{"xml": evil, "app": "", "state": "moved", "why": "", "xml_state": "reduced",
             "java": [f"{J}/{evil}.java"], "beans_java": [evil], "beans_xml": [{"name": evil, "why": evil}],
             "asks": 1},
            {"xml": evil, "state": "unchanged", "why": evil, "xml_state": evil, "java": "x", "beans_java": None,
             "beans_xml": {"nope": 1}},
            "not a row", {"no": "xml"}]
    # a record of the wrong shape (as an older or hand-edited report.json could hold) is built without validation
    rec = BeanJavaInfo.model_construct(**{**info().model_dump(), "files": rows, "counts": {evil: 2, "bad": "x"},
                                          "reason": evil})
    r = report(rec)
    for lang in ("en", "ko"):
        out = render_markdown(r, lang)
        # inside a code span the text is shown as written; outside one it would be HTML
        assert "<script>" not in re.sub(r"`[^`\n]*`", "", out)
        assert "\n# head" not in out
        for line in out.splitlines():
            if line.startswith("| `") and "script" in line:
                assert line.count(" | ") >= 3          # the table row is not split by the value
    assert len(bj.rows_of(r)) == 2


# ------------------------------------------------------------------------------------------- other flows agree
def _upgrade_rows() -> list[dict]:
    return [{"xml": "src/main/resources/applicationContext.xml", "app": "src/main/java/a/Application.java",
             "state": "moved", "why": "", "xml_state": "deleted", "java": ["src/main/java/a/AppContextBeanConfig.java"],
             "beans_java": ["shopDao"], "beans_xml": [], "asks": 1},
            {"xml": "src/main/resources/admin-servlet.xml", "app": "src/main/java/a/Application.java",
             "state": "moved", "why": "", "xml_state": "reduced", "java": ["src/main/java/a/AdminServletBeanConfig.java"],
             "beans_java": ["x"], "beans_xml": [{"name": "mvc:annotation-driven", "why": "namespace-element"}],
             "asks": 1}]


def test_the_upgrade_section_after_an_applied_step():
    """The step corrects the upgrade record itself (`upgrade.after_bean_java`); the reports add the pointers."""
    items = [dict(x) for x in upgrade_info().items if x["file"] != "src/main/resources/applicationContext.xml"]
    items.append({"code": "XML_BEANS_KEPT", "file": "src/main/resources/admin-servlet.xml", "what": "localeResolver"})
    corrected = upgrade_info(kept_xml=["src/main/resources/admin-servlet.xml"], items=items, items_total=len(items))
    r = upgrade_report(up=corrected)
    r.bean_java = info(rows=_upgrade_rows())
    en, ko = render_markdown(r, "en"), render_markdown(r, "ko")
    up_en = section(en, "## Framework upgraded")
    assert "### Imported XML files (1)" in up_en
    assert "After the build passed, the LLM moved 2 bean definitions of the imported XML to Java configuration " \
           f"classes (see \"{bj.TITLE_EN}\")." in up_en
    assert "Part of these beans was then moved to Java configuration" in up_en
    up_ko = section(ko, "## Example 프레임워크를 업그레이드했습니다")
    assert "빌드가 통과한 뒤에는 불러오던 XML의 빈 정의 2개를 Java 설정 클래스로 옮겼습니다." in up_ko
    assert "이 가운데 일부는 이어서 Java 설정으로 옮겼습니다." in up_ko
    # beans_kept stays as recorded (contract 11.11) and is labelled as counted before the move
    assert "beans kept in the XML (counted before the move to Java configuration) 3" in up_en
    assert "| XML에 남긴 Bean(Java 설정으로 옮기기 전) | 3 |" in up_ko
    plain = upgrade_report(up=upgrade_info())
    assert "beans kept in the XML 3" in render_markdown(plain, "en")
    # the reports read the corrected fields as they are and recompute nothing
    assert r.upgrade is corrected and r.upgrade.kept_xml == ["src/main/resources/admin-servlet.xml"]


def test_the_renderers_do_not_correct_the_flows_records():
    """Border with the step (PM, 2026-12-10): list fields are corrected by the step, never at render time."""
    stale = upgrade_info()
    r = upgrade_report(up=stale)
    r.bean_java = info(rows=_upgrade_rows())
    before = r.model_dump()
    up_en = section(render_markdown(r, "en"), "## Framework upgraded")
    assert "### Imported XML files (2)" in up_en
    assert r.model_dump() == before


def test_without_moved_beans_the_upgrade_section_is_unchanged():
    r = upgrade_report(up=upgrade_info())
    r2 = upgrade_report(up=upgrade_info())
    r2.bean_java = info("skipped", "no-llm", rows=[])
    for lang in ("en", "ko"):
        head = "## Framework upgraded" if lang == "en" else "## Example 프레임워크를 업그레이드했습니다"
        assert section(render_markdown(r, lang), head) == section(render_markdown(r2, lang), head)


def test_an_upgrade_item_on_a_deleted_file_names_it_as_the_original_file():
    """DATASOURCE_OPTIONS tells which options of the ORIGINAL definition were not carried; after an applied step that
    deleted its file, both renderers say the file is the original one and is gone. Nothing changes otherwise."""
    opts = {"code": "DATASOURCE_OPTIONS", "file": "src/main/resources/applicationContext.xml",
            "what": "not-carried: validationQuery, testOnBorrow"}
    up = upgrade_info(kept_xml=["src/main/resources/admin-servlet.xml"], items=[opts], items_total=1)
    r = upgrade_report(up=up)
    r.bean_java = info(rows=_upgrade_rows())
    en = section(render_markdown(r, "en"), "## Framework upgraded")
    line_en = next(x for x in en.splitlines() if "validationQuery" in x)
    assert line_en.startswith("  - `src/main/resources/applicationContext.xml` (the original file, deleted after its "
                              "beans moved to Java configuration): ")
    ko = section(render_markdown(r, "ko"), "## Example 프레임워크를 업그레이드했습니다")
    line_ko = next(x for x in ko.splitlines() if "validationQuery" in x)
    assert line_ko.startswith("- `src/main/resources/applicationContext.xml`(빈을 Java 설정으로 옮기면서 지운 원래 파일): ")
    assert not _wording_problems(line_ko)
    # the same item when the file was only reduced, or without the step, renders as before
    plain = upgrade_report(up=up)
    for rows in (None, [{**x, "xml_state": "reduced"} for x in _upgrade_rows()]):
        r2 = upgrade_report(up=up)
        r2.bean_java = None if rows is None else info(rows=rows)
        for lang, head in (("en", "## Framework upgraded"), ("ko", "## Example 프레임워크를 업그레이드했습니다")):
            a = [x for x in section(render_markdown(plain, lang), head).splitlines() if "validationQuery" in x]
            b = [x for x in section(render_markdown(r2, lang), head).splitlines() if "validationQuery" in x]
            assert a == b


def test_the_original_file_wording_holds_for_any_item_code():
    """PM, 14:34 KST: every upgrade item of a deleted file stays except XML_BEANS_KEPT; the place wording is general."""
    gone = "src/main/resources/applicationContext.xml"
    items = [{"code": "DISPATCHER_CARRIED", "file": gone, "what": "localeInterceptor, adminController"},
             {"code": "UNREADABLE", "file": gone, "what": "too-large"},
             {"code": "DISPATCHER_CARRIED", "file": gone,
              "what": "a; order-set: urlMapping; id-clash: shopDao"},
             {"code": "DISPATCHER_CARRIED", "file": "src/main/resources/admin-servlet.xml", "what": "otherBean"}]
    r = upgrade_report(up=upgrade_info(kept_xml=["src/main/resources/admin-servlet.xml"], items=items,
                                       items_total=len(items)))
    r.bean_java = info(rows=_upgrade_rows())
    en = section(render_markdown(r, "en"), "## Framework upgraded")
    ko = section(render_markdown(r, "ko"), "## Example 프레임워크를 업그레이드했습니다")
    en_lines = [x for x in en.splitlines() if f"`{gone}`" in x]
    ko_lines = [x for x in ko.splitlines() if f"`{gone}`" in x and x.startswith("- ")]
    assert len(en_lines) == 3 and all("(the original file, deleted after its beans moved to Java configuration)" in x
                                      for x in en_lines)
    assert len([x for x in ko_lines if "(빈을 Java 설정으로 옮기면서 지운 원래 파일)" in x]) == 3
    # a many-part item keeps its sub-list under the place line, with no bare "-" head
    assert not any(x.rstrip().endswith("원래 파일): -") or x.rstrip().endswith("configuration): -")
                   for x in (en + ko).splitlines())
    # the item of a file that still exists keeps its plain place
    assert any(x.strip().startswith("- `src/main/resources/admin-servlet.xml`: ") for x in en.splitlines())
    assert not any("admin-servlet.xml`(빈을" in x for x in ko.splitlines())


def test_an_import_only_file_cut_or_deleted_by_the_step():
    """A row `unchanged` / `nothing-offered` can be `reduced` (its <import> of a deleted file was cut) or `deleted`."""
    rows = rows_applied()[:1] + [
        {"xml": f"{R}/root.xml", "app": "", "state": "unchanged", "why": "nothing-offered", "xml_state": "deleted",
         "java": [], "beans_java": [], "beans_xml": [], "asks": 0},
        {"xml": f"{R}/main.xml", "app": "", "state": "unchanged", "why": "nothing-offered", "xml_state": "reduced",
         "java": [], "beans_java": [], "beans_xml": [], "asks": 0}]
    r = report(info(rows=rows))
    ko = section(render_markdown(r, "ko"), f"## {bj.TITLE_KO}")
    assert f"- `{R}/root.xml`: 다른 XML 파일을 불러오기만 하던 파일입니다. 불러오던 파일이 모두 없어져서 이 파일도 " \
           "지웠습니다." in ko
    assert f"- `{R}/main.xml`: 다른 XML 파일을 불러오는 파일입니다. 이 파일의 빈은 옮기지 않았고, 지운 파일을 불러오던 " \
           "줄만 뺐습니다." in ko
    assert "### 그대로 둔 XML 파일" not in ko
    assert not _wording_problems(ko.replace(bj.TITLE_KO, ""))
    en = render_markdown(r, "en")
    assert f"| `{R}/root.xml` | `unchanged` | `deleted` | - | - | - | only imported other files; deleted with the " \
           "files it imported |" in en
    assert f"| `{R}/main.xml` | `unchanged` | `reduced` | - | - | - | no element could be offered; its `<import>` " \
           "of a deleted file was cut |" in en
    assert bj.deleted_xml(r, f"{R}/root.xml") and not bj.deleted_xml(r, f"{R}/main.xml")


def test_the_packaging_table_shows_entries_moved_to_java_only_when_there_are_some():
    from .test_packaging_report import both, missing
    plain_ko, plain_en = both(missing())
    assert "moved to Java configuration" not in plain_en
    counts = {**missing().counts, "resource": {"asis": 9, "found": 4, "missing": 4, "accounted": 1}}
    ko, en = both(missing(counts=counts))
    assert "| kind | as-is | found | missing | moved to Java configuration |" in en
    assert "| resource | 9 | 4 | 4 | 1 |" in en and "| page | 6 | 1 | 5 | 0 |" in en
    assert tr("ko", "| kind | as-is | found | missing | moved to Java configuration |") != \
        "| kind | as-is | found | missing | moved to Java configuration |"
    counts["page"] = {**counts["page"], "uncompared": 2}
    _, en2 = both(missing(counts=counts))
    assert "| page | 6 | 1 | 5 | 0 | 2 |" in en2


def test_notes_and_the_carry_line_say_what_happened_after_them():
    from sbmig.core.models import Phase, PhaseResult
    note = "1 XML bean config(s) copied to module/boot-jar legacy-config/ and imported; 2 reached by <import> copied"
    tail = f"(after the build passed, bean definitions of these files were moved to Java configuration; see"
    r = applied_report()
    r.phases = [PhaseResult(phase=Phase.RESTRUCTURE, notes=[note])]
    for lang in ("en", "ko"):
        out = render_markdown(r, lang)
        line = next(x for x in out.splitlines() if "copied to module/boot-jar" in x)
        assert tail in line
    r.bean_java = None
    assert tail not in render_markdown(r, "en")
    assert bj.note_text(applied_report(), "restructure: 3 XML bean config(s) → @ImportResource").endswith(
        f"see \"{bj.TITLE_EN}\")")
    assert bj.note_text(applied_report(), "something else") == "something else"
    assert bj.carried_tail_en(applied_report()).startswith(" when carried; their bean definitions were then moved")
    assert bj.carried_tail_en(report(info("skipped", "no-llm", rows=[]))) == ""


def test_the_conversion_carry_sentences_in_korean_say_what_happened_after_them():
    from .test_convert_carry_report import carry_report
    plain = carry_report()
    before = render_markdown(plain, "ko")
    r = carry_report()
    r.bean_java = info()
    ko = render_markdown(r, "ko")
    sec_line = next(x for x in ko.splitlines() if x.startswith("- Spring Bean 설정 파일"))
    assert ("옮겼습니다. 옮긴 Bean 설정 파일의 빈 정의 일부는 빌드가 통과한 뒤 Java 설정으로 다시 옮겼습니다. 자세한 "
            f"내용은 아래 「{bj.TITLE_KO}」에 있습니다.") in sec_line
    item = next(x for x in section(ko, "## 확인해 주세요").splitlines() if "**옮긴 원본 코드**" in x)
    assert item.endswith("옮긴 Bean 설정 파일의 빈 정의 일부는 빌드가 통과한 뒤 Java 설정으로 다시 옮겼습니다. 자세한 "
                         f"내용은 위 「{bj.TITLE_KO}」에 있습니다.")
    for text in (sec_line, item):
        assert not _wording_problems(text.replace(bj.TITLE_KO, ""))
    # without moved beans the guide is byte for byte as before
    r2 = carry_report()
    r2.bean_java = info("skipped", "no-llm", rows=[])
    after = render_markdown(r2, "ko")
    for pick in (lambda t: [x for x in t.splitlines() if x.startswith("- Spring Bean 설정 파일")],
                 lambda t: [x for x in section(t, "## 확인해 주세요").splitlines() if "**옮긴 원본 코드**" in x]):
        assert pick(after) == pick(before) and pick(before)


def test_only_xml_names_are_printed():
    rows = [{"xml": f"{R}/a.xml", "app": "", "state": "moved", "why": "", "xml_state": "reduced",
             "java": [f"{J}/ABeanConfig.java", f"{J}/bad name.java"], "beans_java": ["ok", "no good"],
             "beans_xml": [{"name": "keep.me", "why": "autowire"}, {"name": "x y`z", "why": "autowire"},
                           {"name": "(element 7)", "why": "no-name"}], "asks": 1}]
    r = report(info(rows=rows))
    en, ko = render_markdown(r, "en"), render_markdown(r, "ko")
    for out in (en, ko):
        assert "`keep.me`" in out and "x y" not in out and "element 7" not in out and "bad name" not in out
        assert "| `ABeanConfig` | 2 | 3 |" in out
    assert "- 2 more without names in the record" in en
    assert "이름을 적지 않은 빈 2개도 XML에 그대로 두었습니다." in ko


def test_unnamed_names_are_counted():
    rows = rows_applied()[:1]
    rows[0] = {**rows[0], "unnamed": 2}
    r = report(info(rows=rows))
    assert "2 bean names the survey did not see were left out of the record (counted only)." in render_markdown(r, "en")
    assert "이름을 확인하지 못해 위 표와 목록에 적지 않은 빈이 2개 있습니다." in render_markdown(r, "ko")


def test_the_unconfirmed_line_reads_in_korean():
    from sbmig.loop import beanjava_step as step
    assert step.UNCONFIRMED_LINE.format(sha="0a1b2c3d4e5f") == UNCONFIRMED_LINE
    assert tr_line("ko", UNCONFIRMED_LINE) == (
        "XML 빈 설정을 Java 설정으로 옮겼다가 되돌리려 했지만, 옮기기 전 상태로 되돌리지 못했습니다. 넘겨드린 결과에 옮긴 "
        "내용 일부가 남아 있을 수 있고, 어느 빌드로도 확인되지 않았습니다. 옮기기 전의 프로젝트는 커밋 0a1b2c3d4e5f에 "
        "있으니, 결과를 쓰기 전에 그 커밋과 비교해 주세요.")
    # the step's earlier wording still reads the same (reports stored before the change)
    older = UNCONFIRMED_LINE.replace("when the step tried to take its changes back", "after the step was taken back")
    assert tr_line("ko", older) == tr_line("ko", UNCONFIRMED_LINE) and bj.UNCONFIRMED_RE.match(older)
    assert tr_line("ko", UNCONFIRMED_NO_SHA).endswith("결과를 쓰기 전에 빌드해 확인해 주세요.")
    for line in (UNCONFIRMED_LINE, UNCONFIRMED_NO_SHA):
        assert not _wording_problems(tr_line("ko", line))


def test_every_code_of_the_package_and_the_step_has_a_sentence():
    from sbmig.beanjava import model
    from sbmig.loop import beanjava_step as step
    for code in (*model.STAY_REASONS, model.MODEL_KEPT):
        assert code in bj.STAY_WHY_EN and code in bj.STAY_WHY_KO, code
    for code in (*model.FILE_REASONS, *step.FILE_WHYS):
        assert code in bj.FILE_WHY_EN and code in bj.FILE_WHY_KO, code
    for code in (*step.REASONS, "build-not-passed", "no-llm"):
        assert code in bj.REASON_EN, code
        # the agent's own problems get the plain line without a reason
        assert (code in bj.REASON_KO) != (code in bj.INTERNAL_REASONS), code
    assert tuple(bj.STATUSES) == tuple(step.STATUSES)
    assert bj.FLAG_APPLIED == step.FLAG_APPLIED and bj.FLAG_UNCONFIRMED == step.FLAG_UNCONFIRMED
    assert bj.HANDOVER_RE.match(step.APPLIED_LINE.format(n=3, m=2, classes="ABeanConfig, BBeanConfig"))
    assert bj.UNCONFIRMED_RE.match(step.UNCONFIRMED_LINE.format(sha="?"))


# ------------------------------------------------------------------------------------------- the hand-over line
def test_the_handover_line_reads_in_korean():
    ko = tr_line("ko", HANDOVER_LINE)
    assert ko == ("XML 파일에 있던 빈 정의 12개를 LLM이 Java 설정 클래스 2개로 옮겼습니다. 빌드는 통과했지만 "
                  "애플리케이션을 띄워 보지는 않았습니다. 띄워서 빈이 모두 만들어지는지, 주요 기능이 전과 같은지 "
                  "확인해 주세요. 옮긴 클래스: `ApplicationContextDaoBeanConfig`, `ApplicationContextBeanConfig`")
    assert bj.HANDOVER_RE.match(HANDOVER_LINE)
    assert tr_line("en", HANDOVER_LINE) == HANDOVER_LINE
    assert not _wording_problems(ko)


def test_the_guide_module_uses_the_shared_tables():
    assert set(bj.STAY_WHY_EN) == set(bj.STAY_WHY_KO)
    assert set(bj.FILE_WHY_EN) == set(bj.FILE_WHY_KO)
    assert set(bj.REASON_KO) <= set(bj.REASON_EN)
    for text in [*bj.STAY_WHY_KO.values(), *bj.FILE_WHY_KO.values(), bj.not_moved_line_ko(make_report())]:
        assert not _wording_problems(text), text
    assert guide_ko.bean_java is bj


# ------------------------------------------------------------------------------------- elements moved by rule (v2.1z-fj)
def _rule_row(name: str, by_rule: list[str], *, beans=(), java=True, stay=()) -> dict:
    return {"xml": f"{R}/{name}.xml", "app": f"{J}/Application.java", "state": "moved", "why": "",
            "xml_state": "reduced" if stay else "deleted", "java": [f"{J}/{name.upper()}BeanConfig.java"] if java else [],
            "beans_java": list(beans), "beans_xml": [{"name": n, "why": w} for n, w in stay], "by_rule": by_rule,
            "asks": 0}


def test_the_rule_lines_are_the_ones_the_step_writes():
    from sbmig.loop.beanjava_step import applied_line
    a = _rule_row("a", ["ctx:component-scan", "aop:aspectj-autoproxy", "context:annotation-config"])
    b = _rule_row("b", ["alias", "context:component-scan"])
    assert applied_line([a, b]) == RULE_LINE
    assert applied_line([_rule_row("a", ["alias"])]) == RULE_ALIAS_LINE
    assert applied_line([_rule_row("a", ["context:annotation-config"], java=False)]) == RULE_NO_CLASS_LINE
    one = {**_rule_row("a", ["context:component-scan"], beans=["x"]), "java": [f"{J}/ContextBeanConfig.java"]}
    assert applied_line([one]) == RULE_AND_BEANS_LINE
    jobs = {**_rule_row("a", ["task:scheduler", "task:scheduled-tasks", "task:scheduler"]),
            "java": [f"{J}/ABeanConfigScheduling.java"]}
    assert applied_line([jobs]) == RULE_JOBS_LINE
    both = {**_rule_row("a", ["t:scheduled-tasks"], beans=["x"]),
            "java": [f"{J}/ContextBeanConfig.java", f"{J}/ContextBeanConfigScheduling.java"]}
    assert applied_line([both]) == RULE_JOBS_AND_BEANS_LINE


def test_the_rule_lines_read_in_korean():
    assert tr_line("ko", RULE_ALIAS_LINE) == (
        "XML 파일에 있던 요소(`<alias>`)를 LLM 없이 정해진 규칙대로 Java 설정으로 옮겼습니다. 빌드는 통과했지만 "
        "애플리케이션을 띄워 보지는 않았습니다. 띄워서 별칭으로 쓰는 빈을 찾는지 확인해 주세요. 옮긴 클래스: `ABeanConfig`")
    both = tr_line("ko", RULE_AND_BEANS_LINE)
    assert both.startswith(tr_line("ko", ONE_CLASS_LINE)) and "`<context:component-scan>`" in both
    assert "컴포넌트 스캔으로 찾는 클래스가 모두 등록되는지도" in both
    assert "옮긴 클래스" not in tr_line("ko", RULE_NO_CLASS_LINE)
    assert tr_line("ko", RULE_JOBS_LINE) == (
        "XML 파일에 있던 요소(`<task:scheduled-tasks>`, `<task:scheduler>`)를 LLM 없이 정해진 규칙대로 Java 설정으로 옮겼습니다. "
        "빌드는 통과했지만 애플리케이션을 띄워 보지는 않았습니다. 띄워서 예약 작업이 정해진 시각에 실행되는지, 스케줄러의 풀 크기가 "
        "전과 같은지 확인해 주세요. 옮긴 클래스: `ABeanConfigScheduling`")
    assert tr_line("ko", RULE_JOBS_AND_BEANS_LINE).endswith("옮긴 클래스: `ContextBeanConfigScheduling`")
    for line in (RULE_LINE, RULE_ALIAS_LINE, RULE_NO_CLASS_LINE, RULE_AND_BEANS_LINE, RULE_JOBS_LINE,
                 RULE_JOBS_AND_BEANS_LINE):
        ko = tr_line("ko", line)
        assert not _wording_problems(ko) and "by rule" not in ko, ko


def test_a_run_that_only_moved_elements_by_rule_in_both_renderers():
    rows = [_rule_row("a", ["context:component-scan", "context:component-scan", "context:annotation-config"],
                      stay=[("aDao", "no-answer")]), _rule_row("b", ["alias"])]
    rep = report(info(rows=rows), [RULE_LINE], [bj.FLAG_APPLIED])
    en = section(render_markdown(rep, "en"), f"## {bj.TITLE_EN}")
    assert "Status `applied`: elements of the imported Spring XML were moved to Java configuration by rule" in en
    assert "the LLM rewrote" not in en and "0 bean definitions" not in en
    assert f"- `<context:component-scan>` (2) of `{R}/a.xml`: as `@ComponentScan`" in en
    assert f"- `<alias>` of `{R}/b.xml`: as a small class that registers the alias" in en
    assert "also check that the classes the component scan finds are there; that the beans used by an alias are found" in en
    assert "`aDao`" in en and "gave no usable answer" in en
    ko = section(render_markdown(rep, "ko"), f"## {bj.TITLE_KO}")
    assert "빈 정의 0개" not in ko
    assert f"- `{R}/a.xml`의 `<context:component-scan>` 2개: `@ComponentScan`으로 옮겼습니다." in ko
    assert f"- `{R}/b.xml`의 `<alias>`: 별칭을 등록하는 작은 클래스로 옮겼습니다." in ko
    assert "- `aDao`: LLM에서 쓸 수 있는 답을 받지 못해 XML에 남겼습니다." in ko
    assert not _wording_problems(ko.replace(bj.TITLE_KO, ""))


def test_beans_and_elements_are_counted_apart():
    rows = [_rule_row("a", ["context:component-scan"], beans=["x", "y"]), _rule_row("b", ["alias"])]
    rep = report(info(rows=rows), [], [bj.FLAG_APPLIED])
    assert bj.moved_totals(rep) == (2, 1, ["ABeanConfig"])
    assert bj.rule_kinds(rep) == ["component-scan", "alias"]
    ko = section(render_markdown(rep, "ko"), f"## {bj.TITLE_KO}")
    assert "XML 파일에 있던 빈 정의 2개를 Java 설정 클래스 1개로 옮겼습니다." in ko and "LLM 없이 옮긴 XML 요소" in ko


def test_scheduled_jobs_in_both_renderers():
    row = {**_rule_row("a", ["task:scheduled-tasks", "task:scheduler"]), "java": [f"{J}/ABeanConfigScheduling.java"]}
    rep = report(info(rows=[row]), [RULE_JOBS_LINE], [bj.FLAG_APPLIED])
    en = section(render_markdown(rep, "en"), f"## {bj.TITLE_EN}")
    assert f"- `<task:scheduled-tasks>` of `{R}/a.xml`: as a `@Bean` that registers the same jobs at the same times" in en
    assert "also check that the scheduled jobs run at their times; that the scheduler's pool is as before" in en
    ko = section(render_markdown(rep, "ko"), f"## {bj.TITLE_KO}")
    assert f"- `{R}/a.xml`의 `<task:scheduler>`: 이름과 풀 크기가 같은 `ThreadPoolTaskScheduler` 빈으로 옮겼습니다." in ko
    assert "같은 작업을 같은 시각에 실행하도록 등록하는 `@Bean`으로 옮겼습니다." in ko and "ABeanConfigScheduling" in ko
    assert not _wording_problems(ko.replace(bj.TITLE_KO, ""))


def test_a_tag_the_report_does_not_know_is_not_printed():
    rep = report(info(rows=[_rule_row("a", ["context:component-scan", "x:evil", "| pipe"])]), [], [bj.FLAG_APPLIED])
    for lang in ("en", "ko"):
        text = render_markdown(rep, lang)
        assert "x:evil" not in text and "| pipe" not in text


def test_the_import_note_after_a_rule_only_run():
    note = "2 XML bean config(s) copied to boot legacy-config/ and imported"
    rep = report(info(rows=[_rule_row("a", ["alias"])]), [], [bj.FLAG_APPLIED])
    assert bj.note_text(rep, note).startswith(note + " (after the build passed, elements of these files were moved")
    assert bj.note_text(rep, "another note") == "another note"


def test_every_rule_kind_has_its_sentences():
    from sbmig.beanjava import elements as el
    from sbmig.loop.beanjava_step import RULE_CHECKS
    kinds = {el.COMPONENT_SCAN, el.AUTOPROXY, el.ALIAS, el.ANNOTATION_CONFIG, el.SCHEDULED_TASKS, el.SCHEDULER}
    for table in (bj.RULE_FORM_EN, bj.RULE_FORM_KO, bj.RULE_CHECK_EN, bj.RULE_CHECK_KO, RULE_CHECKS):
        assert set(table) == kinds
