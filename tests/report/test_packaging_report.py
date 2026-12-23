"""v2.1z-cv: what a reader is told about `RunReport.packaging` (the as-is artifacts against the result's).

Hand-built records pin the renderer rules: `missing` is the FIRST item of 확인해 주세요 and an English section,
`unknown` one calm line, `ok` / `skipped` nothing in the guide and one English line. The check is never a
verdict, so no sentence words the run as failed because of it."""
from __future__ import annotations

import pytest

from sbmig.analyze import packaged
from sbmig.core.models import HandoverSummary, PackagedEntry, PackagingCheck
from sbmig.report import render_markdown
from sbmig.report.handover import PACKAGING_MISSING_PREFIX, _from_here, packaging_missing_line
from sbmig.report.guide_ko import PACKAGED_UNKNOWN_KO
from sbmig.report.markdown import PACKAGING_ROWS_MAX, flag_help

from .test_guide_ko import GOLDEN, en_goldens, guide_report, sec
from .test_report_i18n import _wording_problems
from .test_version_tidy_report import UNCONFIRMED_FU, tidy

FLAG = "packaged-content-missing"
PAGES = ["index.jsp", "css/site.css", "images/logo.png", "js/app.js", "WEB-INF/jsp/order/list.jsp"]
RESOURCES = ["applicationContextWeb.xml", "config/orders.properties", "log4j.properties", "mapper/OrderMapper.xml"]


def entries() -> list[PackagedEntry]:
    out = [PackagedEntry(kind="page", path=p, artifact="orders-web.war", module="DEV", source=f"DEV/WebContent/{p}")
           for p in PAGES]
    out += [PackagedEntry(kind="resource", path=p, artifact="orders-web.war", module="DEV", source=f"DEV/src/{p}")
            for p in RESOURCES]
    out.append(PackagedEntry(kind="deliverable", path="orders-kcm.jar", artifact="orders-kcm.jar", module="APP/BATCH"))
    return out


def missing(**kw) -> PackagingCheck:
    base = dict(state="missing", mode="auto",
                asis_artifacts=["DEV/target/orders-web.war", "APP/BATCH/target/orders-batch.jar"],
                result_artifacts=["module/boot-jar/target/orders-boot-1.0.0.jar"],
                counts={"class": {"asis": 5, "found": 5, "missing": 0}, "page": {"asis": 6, "found": 1, "missing": 5},
                        "resource": {"asis": 9, "found": 5, "missing": 4},
                        "deliverable": {"asis": 1, "found": 0, "missing": 1}},
                missing=entries(), notes=["not required: META-INF/MANIFEST.MF, 31 third-party jars"])
    base.update(kw)
    return PackagingCheck(**base)


def both(pc: PackagingCheck | None, **kw) -> tuple[str, str]:
    kw.setdefault("build_passed", True)
    if pc is not None and pc.state == "missing":
        kw.setdefault("flags", ["tests-not-compiled", FLAG])
    r = guide_report(packaging=pc, **kw)
    return render_markdown(r, "ko"), render_markdown(r, "en")


def items(ko: str) -> list[str]:
    """The numbered lines of 확인해 주세요, each with its sub-lines."""
    out: list[str] = []
    for ln in sec(ko, "## 확인해 주세요").splitlines():
        if ln[:1].isdigit() and ". " in ln[:4]:
            out.append(ln)
        elif ln.startswith("   ") and out:
            out[-1] += "\n" + ln
    return out


# ------------------------------------------------------------------------------------------------ no record
def test_a_report_without_the_record_renders_as_before():
    for name, r in en_goldens().items():
        assert r.packaging is None
        assert render_markdown(r, "en") == (GOLDEN / f"guide_en_{name}.md").read_text(encoding="utf-8")
    ko, en = both(None)
    assert "Packaged content" not in en and "결과물에 빠진 파일" not in ko and "결과물 비교" not in ko


# ------------------------------------------------------------------------------------------------ missing
def test_missing_is_the_first_item_with_counts_kinds_examples_and_folders():
    ko, _ = both(missing())
    first = items(ko)[0]
    head, *subs = first.split("\n")
    assert head == (
        "1. **결과물에 빠진 파일** — 원래 빌드가 만든 산출물(`orders-web.war`, `orders-batch.jar`)에 들어 있던 파일 "
        "10개가 이관한 결과물(`orders-boot-1.0.0.jar`)에는 들어 있지 않습니다. 종류별로 설정과 리소스 파일 4개, 웹 "
        "파일(JSP, 정적 파일, `WEB-INF` 아래 파일) 5개, 함께 만들던 다른 산출물 1개입니다. 빌드는 성공했지만, 이 파일이 "
        "없으면 애플리케이션이 시작하지 않거나 일부 화면과 기능이 동작하지 않을 수 있습니다. 아래 원래 폴더와 예시를 "
        "보고, 필요한 파일이 결과물에 들어가도록 옮겨 주세요.")
    assert subs == [
        "   - `DEV` 폴더의 설정과 리소스 파일: `DEV/src/applicationContextWeb.xml`, `DEV/src/config/orders.properties`, "
        "`DEV/src/log4j.properties` 외 1개",
        "   - `DEV` 폴더의 웹 파일(JSP, 정적 파일, `WEB-INF` 아래 파일): `DEV/WebContent/index.jsp`, "
        "`DEV/WebContent/css/site.css`, `DEV/WebContent/images/logo.png` 외 2개",
        "   - `APP/BATCH` 폴더의 함께 만들던 다른 산출물: `orders-kcm.jar`"]
    assert not _wording_problems(first), _wording_problems(first)
    assert "컴파일된 클래스" not in head                       # a kind with nothing missing is not named


def test_missing_stays_first_before_the_unconfirmed_and_advisory_items():
    base = guide_report()
    ko, _ = both(missing(), version_tidy=tidy("unconfirmed", why="build-failed", builds=1),
                 manual_followups=list(base.manual_followups) + [UNCONFIRMED_FU])
    got = items(ko)
    assert got[0].startswith("1. **결과물에 빠진 파일**") and got[1].startswith("2. **빌드로 확인되지 않은 결과**")


def test_the_check_never_words_the_run_as_failed():
    ko, en = both(missing())
    first = items(ko)[0]
    for word in ("실패", "성공이 아닙니다", "failed"):
        assert word not in first
    section = sec(en, "## Packaged content")
    assert "fail" not in section.lower() and "not a success" not in section


def test_without_a_passed_build_the_item_does_not_say_it_built():
    ko, _ = both(missing(), build_passed=None)
    first = items(ko)[0]
    assert "빌드는 성공했지만" not in first and " 이 파일이 없으면 애플리케이션이 시작하지 않거나" in first
    r = guide_report(packaging=missing(), build_passed=None)
    assert "the build passes" not in packaging_missing_line(r)


def test_a_folder_at_the_top_and_entries_without_a_project_file():
    pc = missing(missing=[PackagedEntry(kind="descriptor", path="WEB-INF/web.xml", artifact="app.war", module="")],
                 counts={"descriptor": {"asis": 1, "found": 0, "missing": 1}})
    first = items(both(pc)[0])[0]
    assert "종류별로 `web.xml` 1개입니다." in first
    assert "   - 프로젝트 최상위 폴더의 `web.xml`: `WEB-INF/web.xml`" in first


def test_a_bounded_list_says_where_the_rest_is():
    many = [PackagedEntry(kind="resource", path=f"r{i}.xml", artifact="a.war", module=f"M{i % 10}") for i in range(30)]
    pc = missing(missing=many, counts={"resource": {"asis": 300, "found": 50, "missing": 250}})
    first = items(both(pc)[0])[0]
    assert "파일 250개가" in first
    assert first.count("\n   - `M") == 8
    # 8 groups of 3 examples shown; 6 more listed in the record; 220 only counted
    assert first.endswith("   - 여기 적지 않은 6개는 `report.json`의 `packaging`에서 볼 수 있습니다.\n"
                          "   - 이 밖에 결과물에 없는 파일이 220개 더 있습니다(파일 이름은 기록하지 않았습니다).")
    pc = missing(missing=many[:3], counts={"resource": {"asis": 300, "found": 50, "missing": 250}})
    last = items(both(pc)[0])[0]
    assert "report.json" not in last
    assert last.endswith("   - 이 밖에 결과물에 없는 파일이 247개 더 있습니다(파일 이름은 기록하지 않았습니다).")


def test_missing_english_section():
    _, en = both(missing())
    v = sec(en, "## Packaged content")
    assert ("10 file(s) the as-is build put into its artifacts are not in the result's artifacts (flag "
            "`packaged-content-missing`, mode `auto`). The application may build and still not start without them.") in v
    assert "| kind | as-is | found | missing |\n|---|---|---|---|\n| resource | 9 | 5 | 4 |\n| page | 6 | 1 | 5 |\n" \
           "| class | 5 | 5 | 0 |\n| deliverable | 1 | 0 | 1 |" in v
    assert "- As-is artifacts: `DEV/target/orders-web.war`, `APP/BATCH/target/orders-batch.jar`" in v
    assert "- Result artifacts: `module/boot-jar/target/orders-boot-1.0.0.jar`" in v
    assert "| page | `index.jsp` | `orders-web.war` | `DEV` | `DEV/WebContent/index.jsp` |" in v
    assert "| deliverable | `orders-kcm.jar` | `orders-kcm.jar` | `APP/BATCH` | - |" in v
    assert "Notes:\n- not required: META-INF/MANIFEST.MF, 31 third-party jars" in v
    assert en.index("## Packaged content") < en.index("## Error list")


def test_the_english_list_is_capped():
    many = [PackagedEntry(kind="page", path=f"p{i}.jsp", artifact="a.war", module="WEB") for i in range(PACKAGING_ROWS_MAX + 5)]
    pc = missing(missing=many, counts={"page": {"asis": 200, "found": 0, "missing": 200}})
    v = sec(both(pc)[1], "## Packaged content")
    assert v.count("| page | `p") == PACKAGING_ROWS_MAX
    assert f"{200 - PACKAGING_ROWS_MAX} more missing file(s) not listed here" in v


# ------------------------------------------------------------------------------------------------ hand-over
def test_the_handover_line_and_the_guide_say_it_once():
    r = guide_report(packaging=missing(), build_passed=True, flags=[FLAG])
    line = packaging_missing_line(r)
    assert line == ("packaged content missing: 10 file(s) the as-is build put into its artifacts are not in the "
                    "result's artifacts (classpath resource(s) 4, web file(s) 5, other archive(s) 1), e.g. "
                    "`DEV/src/applicationContextWeb.xml`, `DEV/WebContent/index.jsp`, `orders-kcm.jar` — the build "
                    "passes, but the application may not start without them; see \"Packaged content\"")
    out = _from_here(HandoverSummary(), r.model_copy(update={"manual_followups": [line + " (engine copy)"]}), None)
    assert out[0] == line and sum(x.startswith(PACKAGING_MISSING_PREFIX) for x in out) == 1
    h = r.handover.model_copy(update={"from_here": [line, *r.handover.from_here]})
    ko = render_markdown(r.model_copy(update={"handover": h}), "ko")
    assert "packaged content missing" not in ko and sec(ko, "## 확인해 주세요").count("결과물에 빠진 파일") == 1


@pytest.mark.parametrize("state", ["ok", "skipped", "unknown"])
def test_no_handover_line_unless_missing(state):
    assert packaging_missing_line(guide_report(packaging=missing(state=state))) is None


# ------------------------------------------------------------------------------------------------ unknown
def test_unknown_is_one_calm_line_at_the_end():
    pc = PackagingCheck(state="unknown", mode="always", why="as-is build: [ERROR] Failed to execute goal war:war")
    ko, en = both(pc)
    got = items(ko)
    assert got[-1].endswith(
        "**결과물 비교** — 원래 빌드의 산출물과 이관한 결과물을 비교하지 못했습니다. 원래 빌드가 산출물에 넣던 파일이 "
        "결과물에도 모두 들어 있는지는 확인하지 않았습니다. 이유: `as-is build: [ERROR] Failed to execute goal war:war`.")
    assert "\n" not in got[-1] and not _wording_problems(got[-1].split(" 이유: ")[0])
    v = sec(en, "## Packaged content")
    assert ("The as-is artifacts and the result's could not be compared (`as-is build: [ERROR] Failed to execute goal "
            "war:war`); nothing is said about what the result packages.") in v


# ------------------------------------------------------------------------------------------------ ok / skipped
@pytest.mark.parametrize("pc, line", [
    (PackagingCheck(state="ok", mode="always", asis_artifacts=["a/target/a.war"], result_artifacts=["b.jar", "c.jar"]),
     "Everything the as-is build packaged is in the result's artifacts (state `ok`, mode `always`, 1 as-is and 2 "
     "result artifact(s) compared)."),
    (PackagingCheck(state="skipped", mode="auto", why="standard-layout"),
     "Not compared (state `skipped`, mode `auto`: `standard-layout`).")])
def test_ok_and_skipped_leave_the_guide_unchanged_and_take_one_english_line(pc, line):
    ko, en = both(pc)
    assert ko == both(None)[0]
    assert sec(en, "## Packaged content") == f"## Packaged content\n\n{line}\n"


# ------------------------------------------------------------------------------------------------ flag
def test_flag_help_both_languages():
    assert flag_help(FLAG).startswith("files the as-is build put into its artifacts")
    ko = flag_help(FLAG, "ko")
    assert ko.startswith("원래 빌드가 산출물에 넣던 파일") and "—" not in ko and ko.endswith("봐 주세요.")
    assert not _wording_problems(ko), _wording_problems(ko)
    ko_md, en = both(missing())
    assert f"- `{FLAG}`: files the as-is build put into its artifacts" in en
    assert f"- 플래그 `{FLAG}`: 원래 빌드가 산출물에 넣던 파일" in ko_md


# ------------------------------------------------------------------------------------------------ engine values
def test_the_evidence_that_switched_the_check_on_is_in_the_english_section():
    pc = missing(evidence=["APP/pom.xml: <module> ../DEV leaves its folder", "DEV/pom.xml: maven-war-plugin webResources"])
    v = sec(both(pc)[1], "## Packaged content")
    assert ("- Compared because of: `APP/pom.xml: <module> ../DEV leaves its folder`; "
            "`DEV/pom.xml: maven-war-plugin webResources`") in v
    assert "Compared because of" not in sec(both(missing())[1], "## Packaged content")


@pytest.mark.parametrize("head", packaged.UNKNOWN_HEADS)
def test_every_reason_the_engine_writes_for_unknown_reads_in_korean(head):
    """Iterates the engine's own tuple: a new head without a Korean sentence fails here."""
    assert head in PACKAGED_UNKNOWN_KO, f"no Korean sentence for the unknown reason {head!r}"
    ko_sentence, label, empty = PACKAGED_UNKNOWN_KO[head]
    for why in (head + "TAIL-42", head.strip()):
        last = items(both(PackagingCheck(state="unknown", mode="auto", why=why))[0])[-1]
        assert f" {ko_sentence}" in last
        assert head.strip() not in last and "이유:" not in last
        if why.endswith("TAIL-42") and "{n}" in label:
            assert last.endswith(ko_sentence)              # a count head shows digits only
        elif why.endswith("TAIL-42"):
            assert last.endswith("`TAIL-42`.")
        elif empty:
            assert last.endswith(f"{ko_sentence} {label} {empty}.")
        else:
            assert last.endswith(ko_sentence)
        assert not _wording_problems(last.split("`")[0]), _wording_problems(last)


def test_the_korean_reasons_name_only_heads_the_engine_writes():
    assert set(PACKAGED_UNKNOWN_KO) <= set(packaged.UNKNOWN_HEADS)


def test_the_trial_build_reason_names_the_build_and_never_says_the_last_build_failed():
    for tail, shown in (("module/boot-jar", "`module/boot-jar`"), ("", "프로젝트 전체 빌드")):
        last = items(both(PackagingCheck(state="unknown", mode="auto",
                                         why=packaged.UNKNOWN_TRIAL_BUILD + tail))[0])[-1]
        assert last.endswith("빌드 폴더의 산출물은 마지막으로 성공한 빌드 뒤에 실행한 시험 빌드가 만든 것이라, 결과 "
                             f"프로젝트의 산출물로 비교할 수 없었습니다. 그 빌드: {shown}.")
        for word in ("통과하지 않", "실패", "the project"):
            assert word not in last


@pytest.mark.parametrize("why", packaged.SKIP_WHYS)
def test_every_skipped_reason_leaves_the_guide_unchanged(why):
    ko, en = both(PackagingCheck(state="skipped", mode="auto", why=why), build_passed=why != "build-failed")
    assert ko == both(None, build_passed=why != "build-failed")[0]
    assert f"Not compared (state `skipped`, mode `auto`: `{why}`)." in en


def test_one_project_file_packaged_under_two_names_is_shown_with_its_packaged_name():
    """A real shape A record: the as-is build copied applicationContextWeb.xml also as applicationContext.xml."""
    web = "DEV/src/applicationContextWeb.xml"
    rows = [PackagedEntry(kind="resource", path="applicationContext.xml", artifact="ledger-web.war", module="DEV",
                          source=web),
            PackagedEntry(kind="resource", path="applicationContextExt.xml", artifact="ledger-web.war", module="DEV",
                          source="DEV/src/applicationContextExt.xml"),
            PackagedEntry(kind="resource", path="applicationContextWeb.xml", artifact="ledger-web.war", module="DEV",
                          source=web)]
    pc = missing(missing=rows, counts={"resource": {"asis": 3, "found": 0, "missing": 3}})
    first = items(both(pc)[0])[0]
    assert first.endswith("   - `DEV` 폴더의 설정과 리소스 파일: `DEV/src/applicationContextWeb.xml`(산출물 안 이름 "
                          "`applicationContext.xml`, `applicationContextWeb.xml`), `DEV/src/applicationContextExt.xml`")
    assert first.count("DEV/src/applicationContextWeb.xml") == 1
    assert not _wording_problems(first)
    line = packaging_missing_line(guide_report(packaging=pc, build_passed=True))
    assert "e.g. `DEV/src/applicationContextWeb.xml`, `DEV/src/applicationContextExt.xml` —" in line


# ------------------------------------------------------------------------------------------------ as-is adjustments
WAR = "org.apache.maven.plugins:maven-war-plugin"
ANTRUN = "org.apache.maven.plugins:maven-antrun-plugin"
ADJUSTED = [{"kind": "unpinned", "plugin": WAR, "version": "2.2"}, {"kind": "skipped", "plugin": ANTRUN, "version": ""}]


def test_each_adjustment_is_one_sub_line_of_the_missing_item():
    first = items(both(missing(asis_adjustments=ADJUSTED))[0])[0]
    assert first.endswith(
        f"   - 원래 빌드의 `{WAR}` 플러그인은 pom에 적힌 버전(`2.2`)으로는 실행되지 않아, 비교할 때만 Maven 기본 "
        "버전으로 바꿔 실행했습니다. 프로젝트의 pom은 바꾸지 않았습니다.\n"
        f"   - 원래 빌드의 `{ANTRUN}` 플러그인은 실행되지 않아 건너뛰고 비교했습니다. 이 플러그인이 산출물에 넣던 "
        "파일은 비교에 들어 있지 않습니다.")
    assert not _wording_problems(first), _wording_problems(first)
    unpinned = items(both(missing(asis_adjustments=[{"kind": "unpinned", "plugin": WAR, "version": ""}]))[0])[0]
    assert f"`{WAR}` 플러그인은 pom에 적힌 버전으로는 실행되지 않아" in unpinned
    other = items(both(missing(asis_adjustments=[{"kind": "new-kind", "plugin": WAR}]))[0])[0]
    assert WAR not in other


def test_each_adjustment_is_one_english_line():
    v = sec(both(missing(asis_adjustments=ADJUSTED))[1], "## Packaged content")
    assert f"- The as-is build ran with `{WAR}` at Maven's default version instead of `2.2`." in v
    assert f"- The as-is build ran with `{ANTRUN}` skipped: what it packages is not in this comparison." in v
    v = sec(both(PackagingCheck(state="unknown", mode="auto", why=packaged.UNKNOWN_ASIS_BUILD + "x",
                                asis_adjustments=ADJUSTED[:1]))[1], "## Packaged content")
    assert "at Maven's default version instead of `2.2`." in v


@pytest.mark.parametrize("pc", [PackagingCheck(state="ok", mode="auto", asis_adjustments=ADJUSTED),
                                PackagingCheck(state="skipped", mode="auto", why="build-failed",
                                               asis_adjustments=ADJUSTED)])
def test_no_adjustment_is_told_for_ok_or_skipped(pc):
    ko, en = both(pc)
    assert ko == both(None)[0]
    assert "maven-war-plugin" not in sec(en, "## Packaged content")


# ------------------------------------------------------------------------------------------------ hostile names
HOSTILE = "WEB-INF/a`b|c\nd<b>x</b>.jsp"


def test_a_name_from_an_archive_cannot_break_either_renderer():
    pc = missing(missing=[PackagedEntry(kind="page", path=HOSTILE, artifact="w|a`r.war", module="D|EV",
                                        source="D|EV/" + HOSTILE)],
                 counts={"page": {"asis": 1, "found": 0, "missing": 1}}, asis_artifacts=["D|EV/target/w|a`r.war"])
    ko, en = both(pc)
    row = next(ln for ln in sec(en, "## Packaged content").splitlines() if ln.startswith("| page | `"))
    # five cells: escaped pipes only, one code span per name, nothing of the name outside a span
    assert row.replace("\\|", "").count("|") == 6
    assert "| `WEB-INF/ab\\|c d<b>x</b>.jsp` | `w\\|ar.war` | `D\\|EV` | `D\\|EV/WEB-INF/ab\\|c d<b>x</b>.jsp` |" in row
    first = items(ko)[0]
    assert "`D|EV/WEB-INF/ab|c d<b>x</b>.jsp`" in first and "\\|" not in first
    assert "`D|EV` 폴더의 웹 파일" in first and "(`w|ar.war`)" in first
    line = packaging_missing_line(guide_report(packaging=pc, build_passed=True))
    assert "e.g. `D|EV/WEB-INF/ab|c d<b>x</b>.jsp` —" in line and "\n" not in line


# ------------------------------------------------------------------------------------------------ uncompared, root
def test_entries_read_past_the_limits_get_a_column_and_one_korean_sub_line():
    counts = {"resource": {"asis": 9, "found": 0, "missing": 4, "uncompared": 5},
              "page": {"asis": 6, "found": 1, "missing": 5, "uncompared": 0}}
    ko, en = both(missing(counts=counts))
    v = sec(en, "## Packaged content")
    assert ("| kind | as-is | found | missing | not compared |\n|---|---|---|---|---|\n| resource | 9 | 0 | 4 | 5 |\n"
            "| page | 6 | 1 | 5 | 0 |") in v
    first = items(ko)[0]
    assert "\n   - 파일 5개는 크기나 시간 상한 때문에 읽지 못해 비교하지 못했습니다." in first
    assert not _wording_problems(first)
    ko, en = both(missing())
    assert "not compared" not in en and "읽지 못해 비교하지 못했습니다" not in ko


def test_the_english_trial_build_reason_names_the_project_root_instead_of_a_dangling_colon():
    _, en = both(PackagingCheck(state="unknown", mode="auto", why=packaged.UNKNOWN_TRIAL_BUILD))
    v = sec(en, "## Packaged content")
    assert "so they are not the final tree's: the project root`); nothing is said" in v
    _, en = both(PackagingCheck(state="unknown", mode="auto", why=packaged.UNKNOWN_TRIAL_BUILD + "module/boot-jar"))
    assert "final tree's: module/boot-jar`)" in sec(en, "## Packaged content")


def test_the_partial_reason_says_how_many_files_were_not_read_and_does_not_contradict_itself():
    pc = PackagingCheck(state="unknown", mode="auto", why=packaged.UNKNOWN_PARTIAL + "3")
    ko, en = both(pc)
    last = items(ko)[-1]
    assert last.endswith(
        "**결과물 비교** — 원래 빌드의 산출물 가운데 일부 파일을 크기나 시간 상한 안에서 읽지 못해, 비교를 끝까지 하지 "
        "못했습니다. 읽은 파일은 모두 결과물에 들어 있고, 읽지 못한 파일은 비교에 들어 있지 않습니다. 읽지 못한 파일은 "
        "3개입니다.")
    assert "확인하지 않았습니다" not in last and not _wording_problems(last)
    v = sec(en, "## Packaged content")
    assert ("The comparison is not complete (`some entries were not read within the size or time limits; everything "
            "that was read is in the result's artifacts: 3 entry(ies) not read`): the entries that were not read are "
            "not covered by it.") in v
    assert "nothing is said" not in v


# ------------------------------------------------------------------------------------------------ the as-is JDK
JDK_EN = "- The as-is build ran on JDK 8 (`build.asis_java_home`); the migration's builds run on JDK 21."
JDK_KO = "비교용 원래 빌드는 JDK(버전 8)로 실행했습니다. 이관 빌드는 JDK(버전 21)로 실행했습니다."


@pytest.mark.parametrize("pc", [
    PackagingCheck(state="ok", mode="always", asis_jdk=8, asis_from="asis_home", migration_jdk=21,
                   asis_artifacts=["a.war"], result_artifacts=["b.war"]),
    missing(asis_jdk=8, asis_from="asis_home", migration_jdk=21),
    PackagingCheck(state="unknown", mode="always", asis_jdk=8, asis_from="asis_home", migration_jdk=21,
                   why=packaged.UNKNOWN_ASIS_READ + "x")])
def test_both_reports_name_the_asis_jdk_when_it_is_not_the_migrations(pc):
    ko, en = both(pc)
    assert JDK_EN in sec(en, "## Packaged content")
    assert "- 비교용 원래 빌드의 JDK: 버전 8, 이관 빌드는 버전 21" in ko
    if pc.state in ("missing", "unknown"):
        item = next(x for x in items(ko) if x.startswith(("1. **결과물에 빠진 파일**", f"{len(items(ko))}. **결과물 비교**")))
        assert JDK_KO in item
    assert not _wording_problems(JDK_KO)


@pytest.mark.parametrize("jdk", [None, 21])
def test_nothing_is_said_when_the_migrations_jdk_built_the_listing(jdk):
    pc = PackagingCheck(state="ok", mode="always", asis_jdk=jdk, asis_artifacts=["a.war"], result_artifacts=["b.war"])
    ko, en = both(pc)
    assert "asis_java_home" not in ko and "asis_java_home" not in en
    assert "비교용 원래 빌드" not in ko and ko == both(None)[0]


def test_the_sentence_reads_both_jdks_from_the_record_and_needs_the_asis_home():
    # a migration on JDK 25 whose listing came from it: nothing is credited to build.asis_java_home
    pc = PackagingCheck(state="ok", mode="always", asis_jdk=25, asis_from="migration", migration_jdk=25,
                        asis_artifacts=["a.war"], result_artifacts=["b.war"])
    ko, en = both(pc)
    assert "asis_java_home" not in ko and "asis_java_home" not in en
    pc = pc.model_copy(update={"asis_jdk": 11, "asis_from": "asis_home"})
    ko, en = both(pc)
    assert ("- The as-is build ran on JDK 11 (`build.asis_java_home`); the migration's builds run on JDK 25."
            in sec(en, "## Packaged content"))
    assert "- 비교용 원래 빌드의 JDK: 버전 11, 이관 빌드는 버전 25" in ko


CLASSES_WHY = packaged.UNKNOWN_CLASSES + "21; first error: Source option 6 is no longer supported. Use 8 or later."


def test_uncompiled_classes_are_not_compared_and_both_reports_say_why():
    pc = PackagingCheck(state="unknown", mode="always", why=CLASSES_WHY,
                        counts={"class": {"asis": 0, "found": 0, "missing": 0},
                                "resource": {"asis": 9, "found": 9, "missing": 0}})
    ko, en = both(pc)
    v = sec(en, "## Packaged content")
    assert ("The classes were not compared: the original build did not compile on JDK 21 (first error: `Source option "
            "6 is no longer supported. Use 8 or later.`), so its artifacts may lack classes. A JDK the project was "
            "written for can be set in `build.asis_java_home`; the original is then built on it.") in v
    assert "Everything else the as-is build packaged is in the result's artifacts." in v
    assert "Everything the as-is build packaged" not in v
    last = items(ko)[-1]
    assert ("클래스는 비교하지 않았습니다. 원래 빌드가 JDK(버전 21)에서 소스를 컴파일하지 못했습니다(첫 오류: `Source "
            "option 6 is no longer supported. Use 8 or later.`). 그래서 원래 산출물에 클래스가 빠져 있을 수 있습니다.") in last
    assert "asis_java_home" not in ko                        # a requester is never told a server setting
    assert last.endswith("클래스 말고 원래 빌드가 산출물에 넣던 파일은 모두 결과물에 들어 있습니다.")
    assert not _wording_problems(last.split("`")[0])
    # with the setting in use the hint is not repeated
    ko2, en2 = both(pc.model_copy(update={"asis_from": "migration", "asis_jdk": 21, "migration_jdk": 21,
                                          "asis_setting": "usable"}))
    assert "can be set in" not in en2 and "asis_java_home" not in ko2
    # configured and unusable: the English report says so instead of "can be set"
    ko4, en4 = both(pc.model_copy(update={"asis_setting": "unusable"}))
    assert ("`build.asis_java_home` is set but not usable (see the preflight WARNING in `sbmig.log`)."
            in sec(en4, "## Packaged content")) and "can be set in" not in en4 and "asis_java_home" not in ko4
    # missing elsewhere: the state is missing and the classes sentence follows the lead and the sub-lines
    ko3, en3 = both(missing(why=CLASSES_WHY))
    assert "The classes were not compared" in sec(en3, "## Packaged content")
    assert "클래스는 비교하지 않았습니다." in items(ko3)[0]


def test_an_empty_listing_is_not_ok():
    pc = PackagingCheck(state="unknown", mode="always", why=packaged.UNKNOWN_EMPTY)
    ko, en = both(pc)
    assert "The as-is artifacts held nothing to compare" in sec(en, "## Packaged content")
    assert items(ko)[-1].endswith("원래 빌드의 산출물에 비교할 파일이 하나도 없었습니다.")


def test_a_configured_jdk_whose_build_was_not_taken_is_one_english_line_and_silence_in_korean():
    pc = PackagingCheck(state="ok", mode="always", asis_jdk=21, asis_from="migration", migration_jdk=21,
                        asis_setting="usable", asis_home_jdk=8,
                        asis_jdk_failed={"kind": "compile", "detail": "src/main/java/p/N.java:[3,32] cannot access x"},
                        asis_artifacts=["a.jar"], result_artifacts=["b.jar"])
    ko, en = both(pc)
    assert ("- `build.asis_java_home` (JDK 8): the build did not compile (`src/main/java/p/N.java:[3,32] cannot access "
            "x`); the listing is from JDK 21.") in sec(en, "## Packaged content")
    assert ko == both(None)[0]
    stopped = pc.model_copy(update={"asis_jdk_failed": {"kind": "stopped", "detail": "maven-enforcer-plugin:enforce"}})
    assert ("- `build.asis_java_home` (JDK 8): the build stopped in `maven-enforcer-plugin:enforce`; the listing is "
            "from JDK 21.") in sec(both(stopped)[1], "## Packaged content")


def test_when_both_jdks_failed_to_compile_both_are_named_with_the_first_error_of_the_configured_one():
    why = packaged.UNKNOWN_CLASSES + "8, 21; first error: src/main/java/p/N.java:[3,32] cannot access x"
    pc = PackagingCheck(state="unknown", mode="always", why=why, asis_setting="usable", asis_jdk=21,
                        asis_from="migration", migration_jdk=21, asis_home_jdk=8,
                        asis_jdk_failed={"kind": "compile", "detail": "src/main/java/p/N.java:[3,32] cannot access x"},
                        counts={"class": {"asis": 0, "found": 0, "missing": 0}})
    ko, en = both(pc)
    assert ("The classes were not compared: the original build compiled neither on JDK 8 nor on JDK 21 (first error on "
            "JDK 8: `src/main/java/p/N.java:[3,32] cannot access x`), so its artifacts may lack classes."
            in sec(en, "## Packaged content"))
    last = items(ko)[-1]
    assert ("원래 빌드가 JDK(버전 8), JDK(버전 21) 모두에서 소스를 컴파일하지 못했습니다(JDK(버전 8)의 첫 오류: "
            "`src/main/java/p/N.java:[3,32] cannot access x`).") in last
    assert not _wording_problems(last.split("`")[0])


def test_a_module_without_class_files_is_a_fact_not_a_first_error():
    why = packaged.UNKNOWN_CLASSES + "21; no class file from module `DEV` (3 Java source(s))"
    pc = PackagingCheck(state="unknown", mode="always", why=why,
                        counts={"class": {"asis": 0, "found": 0, "missing": 0}, "page": {"asis": 1, "found": 1,
                                                                                          "missing": 0}})
    ko, en = both(pc)
    v = sec(en, "## Packaged content")
    assert ("The classes were not compared: module `DEV`: the original build produced no class file from its 3 Java "
            "source(s) on JDK 21.") in v and "first error" not in v
    last = items(ko)[-1]
    assert ("클래스는 비교하지 않았습니다. 원래 빌드가 JDK(버전 21)에서 모듈(`DEV`)의 Java 소스 3개로 class 파일을 하나도 "
            "만들지 못했습니다.") in last and "첫 오류" not in last and "module" not in last
    assert not _wording_problems(last.split("`")[0])


def test_a_compile_that_left_no_class_is_never_called_a_first_error():
    from sbmig.restructure.normalize import compiled_nothing_sentence
    counts = {"class": {"asis": 0, "found": 0, "missing": 0}, "page": {"asis": 1, "found": 1, "missing": 0}}
    why = packaged.UNKNOWN_CLASSES + "21; first error: " + compiled_nothing_sentence("APP/WEB", 156, 1)
    ko, en = both(PackagingCheck(state="unknown", mode="always", why=why, counts=counts))
    v = sec(en, "## Packaged content")
    assert ("The classes were not compared: module `APP/WEB`: the original build produced no class file from its 156 "
            "Java source(s) on JDK 21. 1 more module(s) likewise.") in v and "first error" not in v
    last = items(ko)[-1]
    assert ("원래 빌드가 JDK(버전 21)에서 모듈(`APP/WEB`)의 Java 소스 156개로 class 파일을 하나도 만들지 못했습니다. 다른 "
            "모듈 1개도 같습니다.") in last and "첫 오류" not in last and "Maven compiled" not in last
    assert not _wording_problems(last.split("`")[0])


def test_classes_packaged_elsewhere_are_not_compared_and_nothing_says_did_not_compile():
    why = (packaged.UNKNOWN_ELSEWHERE + "`` were not compared: the original build compiled them, but the artifacts it "
           "packaged hold none of them")
    pc = PackagingCheck(state="unknown", mode="always", why=why,
                        counts={"page": {"asis": 1, "found": 1, "missing": 0}})
    ko, en = both(pc)
    v = sec(en, "## Packaged content")
    assert ("The classes of the project root module were not compared: the original build compiled them, but the "
            "artifacts it packaged hold none of them (they are packaged elsewhere, for example in an attached jar).") in v
    assert "did not compile" not in en and "asis_java_home" not in v
    last = items(ko)[-1]
    assert ("프로젝트 최상위 폴더의 클래스는 비교하지 않았습니다. 원래 빌드는 이 클래스를 컴파일했지만 원래 산출물에는 넣지 "
            "않았습니다(따로 붙인 jar처럼 다른 곳에 넣었습니다).") in last
    assert "컴파일하지 못했" not in ko
    ko2, en2 = both(missing(why=why.replace("``", "`DEV`")))
    assert "The classes of module `DEV` were not compared" in sec(en2, "## Packaged content")
    assert "모듈(`DEV`)의 클래스는 비교하지 않았습니다." in items(ko2)[0]
