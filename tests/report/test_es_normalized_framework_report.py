"""v2.1z-es part A, the reports: a framework run that normalised its layout (`RunReport.layout_normalization`
state `normalized`) never says that the project's structure was not changed, in either layout; a run that did not
normalise (none, undone, refused) renders byte for byte as before."""
from __future__ import annotations

import re

import pytest

from sbmig.core.models import LayoutNormalization
from sbmig.report import guide_ko, markdown, render_markdown
from sbmig.report.writer import settle_report

from .test_framework_upgrade_report import COUNTS, info, report

VERSIONS = {"removed": [], "kept_xml": [], "counts": {**COUNTS, "dispatcher_files": 0}}
# the sentences a normalised run may not show (structure or folders unchanged)
FALSE_KO = re.compile(r"구조는 바꾸지 않았|구조도 바꾸지 않았|구조는 그대로|구조를 그대로")
FALSE_EN = re.compile(r"(?<!module, )the project's structure was not changed|own structure")


def _norm(state: str = "normalized") -> LayoutNormalization:
    return LayoutNormalization(state=state, module="APP/WEB", artifact="web.war",
                               moved=[{"source": "DEV/src/a/A.java", "target": "APP/WEB/src/main/java/a/A.java",
                                       "source_root": "DEV/src", "tail": "a/A.java"}])


def _run(kind: str, kept: bool, norm: LayoutNormalization | None):
    kw = dict(VERSIONS) if kind == "versions" else {}
    if kept:
        kw["from_version"] = "2.0.0"
        if "counts" in kw:
            kw["counts"] = {**kw["counts"], "family_versions": 0}
    up = info(**kw)
    r = report(up=up)
    r.layout_normalization = norm
    if norm is not None and norm.state == "normalized":
        r.flags.append("layout-normalized")
    settle_report(r)
    return r


CASES = [(k, kept) for k in ("versions", "application") for kept in (False, True)]


@pytest.mark.parametrize("kind,kept", CASES)
def test_a_normalised_run_never_says_the_structure_was_kept(kind, kept):
    r = _run(kind, kept, _norm())
    assert markdown.upgrade_kind(r.upgrade) == kind and markdown.version_kept(r.upgrade) is kept
    ko, en = render_markdown(r, "ko"), render_markdown(r, "en")
    assert not FALSE_KO.search(ko), FALSE_KO.search(ko)
    assert not FALSE_EN.search(en), FALSE_EN.search(en)
    # the hand-over lines that report.json carries say it too (the page and the console read them)
    for line in list(r.manual_followups) + list(getattr(r.handover, "from_here", None) or []):
        assert not FALSE_KO.search(line) and not FALSE_EN.search(line), line


@pytest.mark.parametrize("kind,kept", CASES)
@pytest.mark.parametrize("state", [None, "undone", "refused"])
def test_a_run_that_did_not_normalise_renders_as_before(kind, kept, state):
    base = _run(kind, kept, None)
    other = _run(kind, kept, None if state is None else _norm(state))
    for lang in ("en", "ko"):
        a = render_markdown(base, lang)
        b = render_markdown(other, lang)
        # the undone / refused record has its own lines elsewhere; the framework sections are the same bytes
        assert markdown.framework_lines(base, lang) == markdown.framework_lines(other, lang)
        assert a.split("\n## ", 2)[:2] == b.split("\n## ", 2)[:2]
    assert guide_ko.framework_upgrade_lines(base) == guide_ko.framework_upgrade_lines(other)
    assert markdown.framework_upgrade_lines(base) == markdown.framework_upgrade_lines(other)
    if kind == "versions":
        assert "프로젝트 구조는 바꾸지 않았습니다." in "\n".join(guide_ko.framework_upgrade_lines(base))
        assert "the project's structure was not changed." in "\n".join(markdown.framework_upgrade_lines(base))


def test_normalised_versions_wording_in_both_layouts():
    r = _run("versions", False, _norm())
    en = "\n".join(markdown.framework_upgrade_lines(r))
    assert ("apart from the files the layout normalisation moved into the module, the project's structure was not "
            "changed.") in en
    ko = "\n".join(guide_ko.framework_upgrade_lines(r))
    assert "그 버전에 맞췄습니다. 모듈 밖 폴더의 파일을 모듈로 옮긴 것 말고는 프로젝트 구조를 바꾸지 않았습니다." in ko
    blk_en, blk_ko = "\n".join(markdown.framework_lines(r, "en")), "\n".join(markdown.framework_lines(r, "ko"))
    assert "**The Example framework was upgraded to its Spring Boot line; JDK 21 and Jakarta were applied.**" in blk_en
    assert "Done in this run: layout normalisation, JDK 21 and Jakarta conversion, framework upgrade" in blk_en
    assert "이번 실행에서 한 일: 모듈 밖 폴더 정리, JDK 21과 Jakarta 변환, 프레임워크 업그레이드" in blk_ko
    # the framework hand-over line (written in Korean by the engine) is settled to the true wording
    line = next(x for x in r.manual_followups if "프레임워크 프로젝트입니다" in x)
    assert markdown.NORMALIZED_STRUCTURE_KO in line and markdown.NOT_RESTRUCTURED_KO not in line


def test_normalised_versions_kept_has_its_own_bold_line():
    r = _run("versions", True, _norm())
    en, ko = "\n".join(markdown.framework_lines(r, "en")), "\n".join(markdown.framework_lines(r, "ko"))
    assert ("**The Example framework was already on its Spring Boot line and kept its version; JDK 21 and Jakarta "
            "were applied.**") in en
    assert "**Example 프레임워크는 이미 Spring Boot를 지원하는 버전이라 버전을 바꾸지 않았고, JDK 21, Jakarta를 적용했습니다.**" in ko
    assert "애플리케이션" not in ko.split("\n\n")[1]


def test_normalised_application_paragraph_drops_the_kept_structure_clause():
    r = _run("application", False, _norm())
    ko = "\n".join(guide_ko.framework_upgrade_lines(r))
    assert "이어서 웹 모듈(" in ko or "이어서 프로젝트를 Spring Boot" in ko
    assert "구조는 그대로 둔 채" not in ko
    base = "\n".join(guide_ko.framework_upgrade_lines(_run("application", False, None)))
    assert "프로젝트 구조는 그대로 둔 채" in base


def test_settled_words_touch_only_a_normalised_run():
    line = "X. " + markdown.NOT_RESTRUCTURED_KO + " Y."
    assert markdown._settled_words(line, True) == line
    assert markdown._settled_words(line, True, False) == line
    assert markdown._settled_words(line, True, True) == "X. " + markdown.NORMALIZED_STRUCTURE_KO + " Y."


def test_layout_normalized_reads_the_state_only():
    class R:
        layout_normalization = None
    assert markdown.layout_normalized(R()) is False
    for state, want in (("normalized", True), ("undone", False), ("refused", False)):
        R.layout_normalization = _norm(state)
        assert markdown.layout_normalized(R()) is want


def test_not_done_line_names_the_company_restructure_when_normalised():
    r = _run("application", False, _norm())
    ko, en = "\n".join(markdown.framework_lines(r, "ko")), "\n".join(markdown.framework_lines(r, "en"))
    assert "하지 않은 일: 회사 표준 구조로 바꾸는 재구성, 구조 검토." in ko and "구조 정리" not in ko
    assert "Not done: restructure into the company layout, structure review." in en
    line = next(x for x in r.manual_followups if "프레임워크 프로젝트입니다" in x)
    assert "회사 표준 구조로 바꾸는 재구성, 사내 부모 pom 적용, 구조 검토는 하지 않았습니다." in line
    base = _run("application", False, None)
    assert "하지 않은 일: 구조 정리, 구조 검토." in "\n".join(markdown.framework_lines(base, "ko"))


@pytest.mark.parametrize("norm", [True, False])
def test_a_reduced_run_that_normalised_says_so_in_its_framework_line(norm):
    from sbmig.analyze.framework import framework_followup

    from .test_v21zck_conversion_complete import converted
    r = converted(built=True, fix_loop=True, attempts=False, errors=False)
    r.manual_followups = [framework_followup(r.profile.framework)] + list(r.manual_followups)
    if norm:
        r.layout_normalization = _norm()
        r.flags.append("layout-normalized")
    before = list(r.manual_followups)
    settle_report(r)
    line = r.manual_followups[0]
    if not norm:
        assert r.manual_followups == before
        assert "JDK 21과 Jakarta만 적용했고 구조 정리와 구조 검토는 하지 않았습니다." in line
        return
    assert "모듈 밖 폴더의 파일을 모듈로 옮긴 뒤 JDK 21과 Jakarta만 적용했고, 회사 표준 구조로 바꾸는 재구성과 구조 검토는 " \
           "하지 않았습니다." in line
    ko = render_markdown(r, "ko")
    assert not FALSE_KO.search(ko) and "구조 정리" not in ko.split("## 참고", 1)[0]
    assert "이번 실행에서 한 일: 모듈 밖 폴더 정리" in ko


def test_section_renders_the_part_b_record_kinds():
    """The record kinds of the pom shapes: the resource switch and the overridden compiler values are removals; the source
    copies and the files fed to another module are not, so they get their own paragraph after the list."""
    rec = _norm()
    rec.removals = [
        {"what": "", "kind": "switch-resources",
         "label": "`maven-resources-plugin` execution `default-resources` (phase none)"},
        {"what": "", "kind": "execution", "label": "`maven-compiler-plugin` execution `c` (phase compile)",
         "taken": ["compiled `DEV/src`"], "overridden": ["source", "target"]},
        {"what": "", "kind": "source-copies", "label": "x", "count": 9, "files": ["DEV/src/a/C.java"]},
        {"what": "", "kind": "fed-elsewhere", "label": "`maven-antrun-plugin` execution `p` (phase initialize)",
         "module": "APP/EAR", "folder": "APP/WEB/target/ear", "count": 1,
         "entries": [{"entry": "META-INF/a.xml", "source": "DEV/src/a.xml"}]}]
    r = _run("application", False, rec)
    en = "\n".join(markdown.normalization_lines(r, "en"))
    ko = "\n".join(markdown.normalization_lines(r, "ko"))
    assert "  - it had switched the standard copy of `src/main/resources` off" in en
    assert "  - Maven 기본 리소스 복사(`src/main/resources`)를 끄던 설정입니다" in ko
    assert "  - compiler plugin settings that now hold this execution values: `<source>`, `<target>`" in en
    assert "  - 이 실행의 값으로 바꾼 컴파일러 플러그인 설정: `<source>`, `<target>`" in ko
    assert ("Source copies not carried: 9 `.java` file(s) the as-is artifact held beside the classes compiled from "
            "them: `DEV/src/a/C.java` (+8 more)") in en
    assert "옮기지 않은 소스 사본: 원래 산출물이 컴파일한 클래스 옆에 함께 넣던 `.java` 파일 9개: `DEV/src/a/C.java` 외 8개" in ko
    assert "- x" not in en and "\nThe removed `maven-antrun-plugin` execution `p`" in en
    assert "layout normalized" not in en and "layout normalized" not in ko and "META-INF/a.xml" in ko
    # neither is listed as a removal
    removed = en.split("Removed from the upload's", 1)[1].split("\n\n", 2)[1]
    assert "source" not in removed.lower().split("`<source>`")[0] or "Source copies" not in removed
    assert "Source copies" not in removed and "also copied" not in removed


def _fed_run(state: str = "ok", count: int | None = None):
    from sbmig.core.models import PackagingCheck
    rec = _norm()
    entries = [{"entry": "META-INF/applicationContext.xml", "source": "DEV/src/applicationContext.xml"},
               {"entry": "META-INF/jboss-deployment-structure.xml",
                "source": "DEV/public_html/WEB-INF/jboss-deployment-structure.xml"}]
    rec.removals = [{"what": "", "kind": "fed-elsewhere", "label": "`maven-antrun-plugin` execution `p` (phase initialize)",
                     "module": "APP/EAR", "folder": "APP/WEB/target/ear", "count": count or len(entries),
                     "entries": entries}]
    r = _run("application", False, rec)
    r.packaging = PackagingCheck(state=state, mode="auto", asis_artifacts=["APP/WEB/target/shop.war"],
                                 result_artifacts=["APP/WEB/target/shop.war"])
    return r


def test_layout_section_lists_every_fed_file_in_both_layouts():
    r = _fed_run()
    en = "\n".join(markdown.normalization_lines(r, "en"))
    ko = "\n".join(markdown.normalization_lines(r, "ko"))
    assert ("The removed `maven-antrun-plugin` execution `p` (phase initialize) also copied 2 file(s) of the upload "
            "into `APP/WEB/target/ear`, a folder that the module `APP/EAR` packages; the result's build does not put "
            "them there, so the result's `APP/EAR` artifact no longer contains them") in en
    assert "- `META-INF/applicationContext.xml` (upload file `DEV/src/applicationContext.xml`)" in en
    assert ("- `META-INF/jboss-deployment-structure.xml` (upload file "
            "`DEV/public_html/WEB-INF/jboss-deployment-structure.xml`)") in en
    assert "결과의 `APP/EAR` 산출물에는 아래 파일이 없습니다" in ko
    assert "- `META-INF/applicationContext.xml`(올린 파일 `DEV/src/applicationContext.xml`)" in ko
    assert "- `META-INF/jboss-deployment-structure.xml`(올린 파일 " in ko
    assert "그 점검의 빠진 파일에 들어 있지 않습니다" in ko
    more = "\n".join(markdown.normalization_lines(_fed_run(count=25), "en"))
    assert "- 23 more in the run's `journal.jsonl`" in more


@pytest.mark.parametrize("state", ["ok", "missing", "unknown", "skipped"])
def test_packaged_content_never_says_everything_when_files_were_fed_elsewhere(state):
    r = _fed_run(state)
    for lang in ("en", "ko"):
        text = "\n".join(markdown.packaging_lines(r, lang))
        assert "Everything the as-is build packaged" not in text
        assert "원래 빌드가 산출물에 넣던 파일이 모두 결과 산출물에 들어 있습니다" not in text
    en = "\n".join(markdown.packaging_lines(r, "en"))
    assert ("2 file(s) the as-is build put into the folder that module `APP/EAR` packages are not put there by the "
            "result's build (listed in \"Layout normalisation\")") in en
    ko = "\n".join(markdown.packaging_lines(r, "ko"))
    assert "원래 빌드가 `APP/EAR` 모듈이 산출물로 묶는 폴더에 넣던 파일 2개는 이관한 빌드가 그 폴더에 넣지 않습니다" in ko
    if state == "ok":
        assert "Every compared entry of the as-is artifacts is in the result's artifacts (state `ok`" in en
    assert r.packaging.state == state                       # the check's state is not changed


def test_packaged_content_without_fed_files_is_as_before():
    from sbmig.core.models import PackagingCheck
    r = _run("application", False, _norm())
    r.packaging = PackagingCheck(state="ok", mode="auto", asis_artifacts=["a"], result_artifacts=["a"])
    assert ("Everything the as-is build packaged is in the result's artifacts (state `ok`, mode `auto`, 1 as-is "
            "and 1 result artifact(s) compared).") in "\n".join(markdown.packaging_lines(r, "en"))


def test_carried_and_overridden_names_show_the_written_value():
    rec = _norm()
    rec.removals = [{"what": "", "kind": "execution", "label": "`maven-compiler-plugin` execution `c` (phase compile)",
                     "taken": ["compiled `DEV/src`"], "carried": ["encoding"], "overridden": ["source", "target"],
                     "values": {"source": "1.8", "target": "1.8"}}]
    r = _run("application", False, rec)
    en = "\n".join(markdown.normalization_lines(r, "en"))
    assert "this execution values: `<source>` (`1.8`), `<target>` (`1.8`)" in en
    assert "own configuration: `<encoding>`" in en and "`<encoding>` (" not in en
    ko = "\n".join(markdown.normalization_lines(r, "ko"))
    assert "이 실행의 값으로 바꾼 컴파일러 플러그인 설정: `<source>` (`1.8`), `<target>` (`1.8`)" in ko
