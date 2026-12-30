"""v2.1z-ex: the jar files removed after the final build (`RunReport.removed_jars`) in both reports.

Hand-made records in the shape of `logs/removed-jars.json`; the step itself is tested under tests/restructure and
tests/loop. A report without the record renders as before (the English goldens of `test_guide_ko.py`)."""
from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from sbmig.core.models import CodeChange, HandoverSummary, JarCoordinate
from sbmig.loop import jar_cleanup_step as step
from sbmig.report import render_markdown
from sbmig.report.handover import _from_here
from sbmig.report.i18n import tr_line
from sbmig.report.markdown import bundled_jars_lines, flag_help
from sbmig.report.removed_jars import (
    MOVED_CLAUSE,
    NOT_RESTORED,
    UNUSED_WHY,
    handover_line,
    record,
    removed_jars_ko,
    unused_line,
)
from sbmig.report.result_line import attention_codes
from sbmig.restructure import jar_cleanup as jc
from sbmig.restructure import normalize as nz

from .test_guide_ko import GOLDEN, en_goldens, guide_report, sec
from .test_report_i18n import _wording_problems

CLI, CSV = "commons-cli:commons-cli", "org.apache.commons:commons-csv"
LIB = "src/main/webapp/WEB-INF/lib/"


def row(ga: str = CLI, old: str = "1.2", new: str = "1.4", scope: str = "", **kw) -> dict:
    path = f"{LIB}{ga.split(':')[1]}-{old or 'x'}.jar"
    return {"path": path, "upload_path": path, "ga": ga, "file_version": old, "version": new, "module": "",
            "artifacts": ["target/desk-web.war"], "scope_edit": scope, **kw}


def rec(state: str = "done", why: str = "", removed: list[dict] | None = None, kept: list[dict] | None = None) -> dict:
    if removed is None:
        removed = [row(scope="pom.xml"), row(CSV, "1.8", "1.8")] if state == "done" else []
    if kept is None:
        kept = [{"path": f"{LIB}example-stamp-1.0.jar", "ga": "", "why": "no-coordinates"}]
    return {"state": state, "why": why, "removed": removed, "kept": kept}


def with_record(value, **kw):
    """The full guide report with bundled jars and the record; the hand-over list is built from the record."""
    r = guide_report(**kw)
    r.profile.bundled_jars = [
        JarCoordinate(path=f"{LIB}commons-cli-1.2.jar", group_id="commons-cli", artifact_id="commons-cli", version="1.2",
                      source="pom_properties", provides=["org.apache.commons.cli"], used=True),
        JarCoordinate(path=f"{LIB}commons-csv-1.8.jar", group_id="org.apache.commons", artifact_id="commons-csv",
                      version="1.8", source="pom_properties", provides=["org.apache.commons.csv"], used=True),
        JarCoordinate(path=f"{LIB}example-stamp-1.0.jar", provides=["com.example.stamp"], used=True)]
    r.removed_jars = value
    if r.handover is not None:
        r.handover.from_here = _from_here(HandoverSummary(), r, None)
    return r


def both(value, **kw) -> tuple[str, str]:
    r = with_record(value, **kw)
    return render_markdown(r, "ko"), render_markdown(r, "en")


LINES = [handover_line(with_record(x)) for x in (
    rec(),
    rec(removed=[row(CSV, "1.8", "1.8")], kept=[]),
    rec(removed=[row(f"com.example:lib{i}", scope="pom.xml") for i in range(7)]),
    rec(removed=[]),
    rec("unconfirmed", ""), rec("skipped", ""), rec(NOT_RESTORED, step.WHY_LEFT))]
LOST = [f"{LIB}commons-cli-1.2.jar", "pom.xml"]
LINES += [handover_line(with_record({**rec(NOT_RESTORED, step.WHY_LEFT), "not_restored": x})) for x in (
    LOST, [f"{LIB}lib{i}.jar" for i in range(13)])]


def idle(n: int = 1, **kw) -> list[dict]:
    """Rows of files a conversion copied and the result does not use."""
    return [row(f"com.example:idle{i}", new="", why=jc.COPIED_NOT_USED, path=f"desk-boot/lib/idle{i}-1.2.jar", **kw)
            for i in range(n)]


LINES += [unused_line(with_record(rec(removed=idle(n)))) for n in (1, 7)]
WHYS = {k: v for k, v in vars(step).items() if k.startswith("WHY_")}
LINES += [handover_line(with_record(rec(s, w))) for s in ("unconfirmed", "skipped") for n, w in WHYS.items()
          if n != "WHY_LEFT"]
LINES += list(WHYS.values())


# ------------------------------------------------------------------------------------------------ no record
@pytest.mark.parametrize("value", [None, rec("nothing", removed=[])])
def test_without_a_record_or_with_nothing_to_do_the_reports_are_unchanged(value):
    assert record(with_record(value)) is None
    assert both(value) == both(None)
    for name, r in en_goldens().items():
        assert render_markdown(r, "en") == (GOLDEN / f"guide_en_{name}.md").read_text(encoding="utf-8")
    ko, en = both(None)
    assert "clean-up" not in en and "removed, now" not in en and "지운 파일" not in ko


# ------------------------------------------------------------------------------------------------ English
def test_english_handover_counts_and_table():
    _, en = both(rec())
    line = ("bundled jar clean-up: 2 jar file(s) removed, the build takes the same libraries from the repository and a "
            "rebuild confirmed the result; 1 of them had another version than the build takes now: verify what uses "
            "them; no longer `provided`, so that the result packages the library: `commons-cli:commons-cli`; "
            "1 jar file(s) kept (reasons in `logs/removed-jars.json`) — see \"Bundled jars (declared by no pom)\"")
    assert line in sec(en, "## Handover")
    s = sec(en, "## Bundled jars")
    assert "A jar marked as removed is no longer in the result" in s
    cli = next(x for x in s.splitlines() if "commons-cli-1.2.jar" in x)
    assert "`commons-cli:commons-cli:1.2`" in cli
    assert cli.endswith("| removed, now `commons-cli:commons-cli:1.4` from the repository |")
    assert next(x for x in s.splitlines() if "example-stamp" in x).endswith("| coordinates unknown |")


def test_a_moved_jar_is_found_by_its_place_in_the_result_too():
    moved = row(CSV, "1.8", "1.8", upload_path="DEV/lib/commons-csv-1.8.jar")
    lines = bundled_jars_lines(with_record(rec(removed=[moved])))
    assert next(x for x in lines if "commons-csv" in x).endswith("commons-csv:1.8` from the repository |")


@pytest.mark.parametrize("state,head", [
    ("unconfirmed", "bundled jar clean-up was put back, no jar file was removed: the reason"),
    ("skipped", "bundled jar clean-up did not run, no jar file was removed: the reason")])
def test_nothing_removed_states_mark_no_jar(state, head):
    value = rec(state, "the reason.", removed=[row()])          # rows of a step that was put back say nothing
    ko, en = both(value)
    assert head in sec(en, "## Handover")
    assert "| removed, now" not in en and "파일 지움" not in ko and "### 저장소의" not in ko
    conv = sec(ko, "## 전환 내용")
    assert ("지운 jar 파일은 없습니다" if state == "unconfirmed" else "jar 파일은 모두 그대로 있습니다") in conv
    assert "the reason" not in ko                                # an English reason never reaches the requester


def test_every_reason_of_the_step_reads_in_the_guide():
    assert len(WHYS) >= 8 and "WHY_LEFT" in WHYS
    for name, why in WHYS.items():
        if name != "WHY_LEFT":
            conv = sec(both(rec("skipped", why))[0], "## 전환 내용")
            assert f"jar 파일은 모두 그대로 있습니다. {tr_line('ko', why)}" in conv and why not in conv


def test_files_that_could_not_be_put_back_are_the_first_item_and_never_called_put_back():
    ko, en = both(rec(NOT_RESTORED, step.WHY_LEFT), build_passed=False)
    line = "bundled jar clean-up: the result without the jar files was not confirmed and some files could not be put back"
    assert line in sec(en, "## Handover")
    assert "was put back" not in en and "no jar file was removed" not in en
    items = sec(ko, "## 확인해 주세요")
    assert "1. **빌드로 확인되지 않은 결과** — 최종 빌드가 성공한 뒤" in items and items.count("되돌리지도 못했습니다") == 1
    assert "모두 되돌렸습니다" not in ko and "지운 jar 파일은 없습니다" not in ko


def test_both_reports_name_the_files_that_are_not_back():
    ko, en = both({**rec(NOT_RESTORED, step.WHY_LEFT), "not_restored": LOST}, build_passed=False)
    assert f"before it is used; not back: `{LOST[0]}`, `pom.xml`" in sec(en, "## Handover")
    items = sec(ko, "## 확인해 주세요")
    assert f"되돌리지 못한 파일은 다음과 같습니다.\n   - `{LOST[0]}`\n   - `pom.xml`\n2. " in items


def test_a_long_list_of_files_that_are_not_back_is_capped_and_an_older_record_names_none():
    many = [f"{LIB}lib{i}.jar" for i in range(13)]
    ko, en = both({**rec(NOT_RESTORED, step.WHY_LEFT), "not_restored": many})
    line = next(x for x in en.splitlines() if "not back: " in x)
    assert re.search(r"lib\d\.jar` and \d+ more$", line)          # whole, never cut in the middle of a path
    assert line.count(LIB) + int(line.rsplit(" and ", 1)[1].split()[0]) == 13
    assert "lib9.jar`\n   - 외 3개\n" in ko
    assert "lib10.jar" not in sec(ko, "## 확인해 주세요")
    ko, en = both(rec(NOT_RESTORED, step.WHY_LEFT))
    assert "not back:" not in en and "다음과 같습니다.\n   -" not in sec(ko, "## 확인해 주세요").split("2. ")[0]
    ko, en = both({**rec(), "not_restored": LOST})                # the key means nothing in another state
    assert "not back" not in en and "되돌리지 못한" not in ko


def test_an_unknown_reason_code_breaks_nothing_and_is_counted():
    codes = ["content-differs", "name-not-usual", "not-tried", "a-code-of-tomorrow", ""]
    kept = [{"path": f"{LIB}k{i}.jar", "ga": "", "why": c} for i, c in enumerate(codes)] + [{"path": f"{LIB}k9.jar"}]
    ko, en = both(rec(kept=kept))
    assert "2 jar file(s) removed" in en and "; 6 jar file(s) kept (reasons in" in en
    assert not any(c in ko + en for c in codes if c)
    for state in ("unconfirmed", "skipped", NOT_RESTORED):
        assert both(rec(state, "", kept=kept)) == both(rec(state, "", kept=[]))


def kept_report(why: str, state: str = "done", path: str = "tools/lib/commons-lang-2.6.jar", note: str = "", **kw):
    value = rec(state, removed=[] if state == "nothing" else None, kept=[{"path": path, "ga": "x:y", "why": why, **kw}])
    r = with_record(value)
    r.profile.bundled_jars.append(JarCoordinate(
        path="tools/lib/commons-lang-2.6.jar", group_id="commons-lang", artifact_id="commons-lang", version="2.6",
        source="pom_properties", provides=["org.apache.commons.lang"], used=False, note=note))
    return r


def status_of(r, lang: str) -> str:
    line = next(x for x in bundled_jars_lines(r, lang) if "commons-lang-2.6.jar" in x)
    return line.rsplit(" | ", 1)[1].removesuffix(" |")


@pytest.mark.parametrize("why, en, ko", [
    (jc.PACKAGED_ELSEWHERE, "kept, the result packages it outside the library folder", "파일 유지 (라이브러리 폴더 밖에서도 사용)"),
    (jc.NOT_PACKAGED, "kept, not part of the packaged result",
     "파일 유지 (빌드 결과물에 들어가지 않는 파일)"),
    (jc.ONLY_COPY, "kept, no repository other machines can reach has it", "파일 유지 (저장소에 없는 유일한 사본)"),
    (jc.NOT_ASKED, "kept, the repositories could not be asked whether they have it", "파일 유지 (저장소 조회 실패)"),
    (jc.PROJECT_REPOSITORY, "kept, part of a Maven repository folder inside the project",
     "파일 유지 (프로젝트 안의 Maven 저장소 폴더)")])
def test_a_file_kept_for_another_use_reads_with_its_reason(why, en, ko):
    for state in ("done", "nothing", "unconfirmed"):
        for note in ("", "superseded: the chain manages it"):
            r = kept_report(why, state, note=note)
            assert (status_of(r, "en"), status_of(r, "ko")) == (en, ko)
    moved = kept_report(why, path="app-back/lib/commons-lang-2.6.jar", upload_path="tools/lib/commons-lang-2.6.jar")
    assert status_of(moved, "ko") == ko
    assert not _wording_problems(ko)


def test_only_the_status_of_a_file_kept_for_another_use_changes():
    for why in ("not-resolved", "not-confirmed", "content-differs"):          # any other reason: as without the record
        assert status_of(kept_report(why), "en") == "unused" and status_of(kept_report(why), "ko") == "참조 없음"
        for lang in ("en", "ko"):
            assert render_markdown(kept_report(why, "nothing"), lang) == render_markdown(kept_report("", "nothing"), lang)
    for lang in ("en", "ko"):
        old = bundled_jars_lines(kept_report("not-resolved"), lang)
        new = bundled_jars_lines(kept_report(jc.NOT_PACKAGED), lang)
        assert [i for i, (a, b) in enumerate(zip(old, new, strict=True)) if a != b] == [
            next(i for i, x in enumerate(old) if "commons-lang-2.6.jar" in x)]


def test_a_line_of_the_step_is_not_said_twice():
    ko, en = both(rec(), manual_followups=["bundled jar clean-up: something the step wrote"])
    assert "something the step wrote" not in sec(en, "## Handover")
    assert "something the step wrote" not in ko


# ------------------------------------------------------------------------------------------------ Korean
def test_korean_guide_names_the_files_and_why():
    ko, _ = both(rec())
    conv = sec(ko, "## 전환 내용")
    assert "### 저장소의 라이브러리로 바꾼 jar 파일" in conv
    assert "프로젝트 안에 있던 jar 파일 2개를 지웠습니다. 같은 라이브러리를 이제 Maven이 저장소에서 받아 오므로" in conv
    assert f"| `{LIB}commons-cli-1.2.jar` | `commons-cli:commons-cli` | `1.2` | `1.4` |" in conv
    assert "애플리케이션과 함께 패키징되도록 pom에서 그 설정을 해제했습니다: `commons-cli:commons-cli`(`pom.xml`)" in conv
    assert "버전이 다른 라이브러리는" in conv
    assert "| 파일 지움 (저장소에서 받음: `commons-cli:commons-cli:1.4`) |" in sec(ko, "## 프로젝트에 포함된 jar")
    assert "clean-up" not in ko and "removed-jars" not in ko     # said once, no file of the server
    own = "\n".join(removed_jars_ko(with_record(rec())))
    assert not _wording_problems(own) and "layout." not in own


def test_korean_says_only_what_applies():
    conv = sec(both(rec(removed=[row(CSV, "1.8", "1.8")]))[0], "## 전환 내용")
    assert "jar 파일 1개를 지웠습니다" in conv and "`provided`" not in conv and "버전이 다른 라이브러리는" not in conv
    assert both(rec(removed=[]))[0] == both(None)[0]


def test_korean_section_without_handover_data():
    assert "### 저장소의 라이브러리로 바꾼 jar 파일" in sec(both(rec(), handover=None)[0], "## 전환 내용")


def test_the_diff_of_the_edited_pom_says_so():
    change = CodeChange(path="pom.xml", status="modified", added=0, removed=1, diff="@@ -1 +0,0 @@\n-<scope>")
    ko, _ = both(rec(), code_changes=[change], code_changes_total=1)
    assert "- jar 파일을 지우면서 `provided` 설정을 해제한 줄도 이 diff에 있습니다" in ko
    assert "최종 빌드가 성공한 뒤 `provided` 설정을 해제한 pom입니다." in ko
    ko, _ = both(rec(removed=[row()]), code_changes=[change], code_changes_total=1)
    assert "이 diff에 있습니다" not in ko


def test_a_long_library_list_does_not_push_the_end_of_the_english_line_out():
    rows = [row(f"com.example.a.rather.long.group:library{'-with-a-long-name' * 6}-{i}", scope="pom.xml") for i in range(7)]
    _, en = both(rec(removed=rows))
    line = next(x for x in en.splitlines() if "bundled jar clean-up: 7" in x)
    assert line.endswith("— see \"Bundled jars (declared by no pom)\"") and " more; 1 jar file(s) kept" in line


def test_values_from_the_project_cannot_break_the_table():
    ko, en = both(rec(removed=[row(new="1|4`x")]))
    assert "1\\|4x" in ko and "1\\|4x" in en


# ------------------------------------------------------------------------------------------------ v2.1z-gf
def test_files_a_conversion_copied_and_the_result_does_not_use():
    assert UNUSED_WHY == jc.COPIED_NOT_USED
    value = rec(removed=[row(), *idle(7, upload_path=f"{LIB}commons-csv-1.8.jar")])
    ko, en = both(value)
    hand = sec(en, "## Handover")
    assert "clean-up: 1 jar file(s) removed, the build takes" in hand
    assert ("clean-up: 7 jar file(s) the conversion had copied into `desk-boot/lib` removed, no pom of the result uses "
            "them; the upload still has them") in hand and "`idle4-1.2.jar` and 2 more" in hand
    assert "| removed, no pom of the result uses it |" in en and "The status says why." in en
    conv = sec(ko, "## 전환 내용")
    assert "jar 파일 1개를 지웠습니다. 같은 라이브러리를" in conv and "jar 파일 7개를 지웠습니다. 결과 프로젝트의" in conv
    assert "| 파일 지움 (결과의 pom이 쓰지 않음) |" in ko and "copied-not-used" not in ko
    assert not _wording_problems("\n".join(removed_jars_ko(with_record(value))))


def test_only_unused_files_give_only_their_own_line():
    ko, en = both(rec(removed=idle(2)))
    assert en.count("bundled jar clean-up: ") == 1 and "no jar file was removed" not in en
    assert "### 저장소의 라이브러리로 바꾼" not in ko and "### 결과에서 쓰지 않아 지운 jar 파일" in ko
    assert unused_line(with_record(rec())) is None and unused_line(with_record(rec("unconfirmed", removed=idle()))) is None


# ------------------------------------------------------------------------------------------------ translation, flags
@pytest.mark.parametrize("line", LINES)
def test_every_line_has_korean(line):
    ko = tr_line("ko", line)
    assert ko != line and not _wording_problems(ko)


def test_flags_have_texts():
    assert NOT_RESTORED == step.STATE_NOT_RESTORED
    for flag in (step.FLAG_REMOVED, step.FLAG_UNCONFIRMED, step.FLAG_NOT_RESTORED):
        en, ko = flag_help(flag), flag_help(flag, "ko")
        assert en and ko and en != ko and not _wording_problems(ko)


def test_only_files_that_are_not_back_have_an_attention_code():
    assert "bundled-jars-not-restored" in attention_codes(flags=[step.FLAG_NOT_RESTORED], exit_code=2)
    assert attention_codes(flags=[step.FLAG_UNCONFIRMED, step.FLAG_REMOVED], exit_code=0) == []


def test_the_normalisation_line_counts_the_removed_jars_in_both_reports():
    rows = [{"source": f"DEV/folder{i % 4}/f{i}", "source_root": f"DEV/folder{i % 4}"} for i in range(14)]
    nrec = SimpleNamespace(module="APP/WEB", artifact="claims.war", tops=["DEV"], copied=[], moved=rows,
                           proof={"page": {"asis": 14, "found": 14}})
    line = nz.summary_line(nrec, ({"src/main/a": 5, "src/main/b": 5}, 0), 3, 1)
    assert "; 1" + MOVED_CLAUSE in line and len(line) > 500
    r = with_record(rec())
    r.handover.from_here.append(line)
    en, ko = render_markdown(r, "en"), render_markdown(r, "ko")
    assert line in sec(en, "## Handover")                          # not cut: 10 + 3 + 1 = 14 can be read
    assert "그중 1개는 jar 파일이고, 같은 라이브러리를 이제 저장소에서 받아 오므로 최종 빌드가 성공한 뒤 지웠습니다." in ko
