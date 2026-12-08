"""report.md says where a library comes from (들어온 경로), the case-insensitive IVAS spelling, the retitled
`not_inheriting_root` group and the per-module in-house split (sbmig/remediations/report.py, i18n.py)."""
from __future__ import annotations

import re

from sbmig.remediations import report
from sbmig.remediations.models import (
    Finding,
    ModuleSource,
    PomLocation,
    Residual,
    ScanResult,
    write_json_atomic,
)

from .test_report import BANNED_WORDS, COMP, CORE, _company, _detached, _section

LIB_A, LIB_B = "com.example:lib-a:1.0", "com.example:lib-b:2.0"
PARENT = "org.example:parent:1.2.3"


def _by_ga(state, ga):
    return [r for r in state.residuals if r.ga == ga]


def _with_sources(tmp_path):
    """The company state with module sources on every residual: the three source kinds and a variant in both
    sections, one row whose modules share a source, one row whose modules differ."""
    state, paths = _company(tmp_path)
    m0, = _by_ga(state, "org.example:m0")
    m0.sources = [ModuleSource(module=m, how="transitive", via=[LIB_A, LIB_B]) for m in ("app-a", "app-b")]
    m2, = _by_ga(state, "org.example:m2")
    m2.sources = [
        ModuleSource(module="app-a", how="direct_literal",
                     declared=PomLocation(pom="back/pom.xml", line=123, text="1.0")),
        ModuleSource(module="app-b", how="transitive", via=[LIB_A]),
        ModuleSource(module="app-c", how="transitive", via=[LIB_A]),
        ModuleSource(module="app-d", how="parent_managed", manager=PARENT,
                     declared=PomLocation(pom="app-d/pom.xml", line=40, text="")),
        ModuleSource(module="app-e", how="direct_property",
                     declared=PomLocation(pom="pom.xml", line=12, text="1.0", property="m2.version", element="property")),
    ]
    netty, = _by_ga(state, "org.example:netty")
    netty.sources = [ModuleSource(module="app-a", how="transitive", via=[LIB_A], variant="jar/jakarta")]
    json_, = _by_ga(state, "org.example:json")
    json_.sources = [ModuleSource(module="app-domain", how="transitive", via=[f"{CORE}:4.0"], inhouse=[CORE])]
    web, = _by_ga(state, "org.example:spring-web")
    web.sources = [ModuleSource(module="app-store", how="parent_managed", manager=f"{COMP}:4.0", inhouse=[COMP])]
    yaml, = _by_ga(state, "org.example:yaml")
    yaml.sources = [ModuleSource(module="app-domain", how="transitive", via=[f"{CORE}:4.0"], variant="test-jar/tests",
                                 inhouse=[CORE])]
    return state, paths


def test_manual_rows_say_how_each_module_gets_the_library(tmp_path):
    state, paths = _with_sources(tmp_path)
    md = report.build_report_md(state, paths)
    people = _section(md, "직접 확인이 필요한 취약점")
    m0 = people.split("### `org.example:m0` 1.0", 1)[1].split("### ", 1)[0]
    # shared by every module of the library: one line, without module names
    assert f"- 들어온 경로: `{LIB_A}` > `{LIB_B}` 경로로 가져옴" in m0 and m0.count(f"`{LIB_A}` > `{LIB_B}`") == 1
    # differing: one sub-item per group of modules, modules with the same source together
    m2 = people.split("### `org.example:m2` 1.0", 1)[1].split("### ", 1)[0]
    assert "- 들어온 경로:\n" in m2
    assert "  - `app-a` 모듈: `back/pom.xml` 123행에 직접 선언" in m2                       # direct declaration
    assert f"  - `app-b`, `app-c` 모듈: `{LIB_A}` 경로로 가져옴" in m2                     # transitive, shared by two
    assert f"  - `app-d` 모듈: `app-d/pom.xml` 40행에 선언, `{PARENT}`에서 버전 지정" in m2  # managed version
    assert "  - `app-e` 모듈: `pom.xml` 12행에 직접 선언, 버전 property `m2.version`" in m2
    # a library without sources (m1) names its modules instead
    m1 = people.split("### `org.example:m1` 1.0", 1)[1].split("### ", 1)[0]
    assert "- 사용 모듈: `app-c`" in m1 and "들어온 경로" not in m1
    netty = people.split("### `org.example:netty` 4.1", 1)[1]
    assert f"- 들어온 경로: `{LIB_A}` 경로로 가져옴, classifier `jakarta`" in netty
    assert "classifier(같은 버전의 jar를 용도별로 나누는 이름, 예: jakarta)가 붙어 있거나" in netty


def test_inhouse_rows_say_how_each_module_gets_the_library(tmp_path):
    state, paths = _with_sources(tmp_path)
    sec = _section(report.build_report_md(state, paths), "사내 라이브러리에서 발생한 취약점")
    core = sec.split(f"### `{CORE}`", 1)[1].split("### ", 1)[0]
    assert "| 의존 경로 |" in core                         # the artifactId column stays
    # the 의존 경로 column already says the path: only a row with something more (here a variant) gets an entry
    assert "들어온 경로:" in core and "- `org.example:json`" not in core
    assert f"- `org.example:yaml` 1.3: `{CORE}:4.0` 경로로 가져옴, 형식 `test-jar` classifier `tests`" in core
    comp = sec.split(f"### `{COMP}`", 1)[1].split("### ", 1)[0]
    assert "들어온 경로" not in comp                       # "부모 pom에서 버전 지정" in the column covers it
    web = sec.split("### `com.example.inhouse:inhouse-web`", 1)[1].split("### ", 1)[0]
    assert "들어온 경로" not in web
    # modules with different sources do get the entry
    json_, = _by_ga(state, "org.example:json")
    json_.modules = ["app-domain", "app-store"]
    json_.sources.append(ModuleSource(module="app-store", how="transitive", via=[f"{CORE}:4.0", LIB_A], inhouse=[CORE]))
    core = _section(report.build_report_md(state, paths), "사내 라이브러리에서 발생한 취약점").split(f"### `{CORE}`", 1)[1]
    assert f"  - `app-store` 모듈: `{CORE}:4.0` > `{LIB_A}` 경로로 가져옴" in core


def test_sources_survive_the_state_file(tmp_path):
    from sbmig.remediations.models import RemediationState
    state, paths = _with_sources(tmp_path)
    again = RemediationState.from_dict(state.to_dict())
    srcs = [s for r in again.residuals for s in r.sources]
    assert srcs and all(isinstance(s, ModuleSource) for s in srcs)
    assert any(isinstance(s.declared, PomLocation) for s in srcs)
    assert report.build_report_md(again, paths) == report.build_report_md(state, paths)


def test_no_partial_inhouse_note_and_the_new_report_reads_well(tmp_path):
    state, paths = _with_sources(tmp_path)
    for r in state.residuals:            # an old state may still carry `inhouse` on a manual row: no note any more
        if r.reason == "manual_review":
            r.inhouse = [CORE]
    md = report.build_report_md(state, paths)
    assert "일부 모듈은 사내 라이브러리에서 가져옴" not in md
    assert "루트 pom을 상속하지 않는 모듈" not in md and "상속" not in md.split("## 처리 기록", 1)[0]
    assert _detached(md) == [], _detached(md)
    head = md.split("## 처리 기록", 1)[0]
    for word in BANNED_WORDS:
        assert word not in head, word
    new_parts = "\n".join(ln for ln in head.splitlines() if "들어온 경로" in ln or ln.lstrip().startswith("- `"))
    assert "→" not in new_parts and "—" not in new_parts      # no arrow / em dash in the new lines


def test_reported_version_is_shown_once_and_counted(tmp_path):
    state, paths = _company(tmp_path)
    r = Residual(ga="org.example:ver", version="2.2.0.RELEASE", origin="transitive", reason="manual_review",
                 detail="no patched version known (IVAS gave none) and no policy pin", finding_ids=["CVE-2026-0900"],
                 modules=["app-a"], reported_version="2.2.0.release")
    state.residuals.append(r)
    base = ScanResult.from_dict(__import__("json").loads(paths.scan("baseline").read_text(encoding="utf-8")))
    base.findings.append(Finding(id="CVE-2026-0900", kind="library", identifier="org.example:ver",
                                 version="2.2.0.release", action="NE", score=9.1))
    write_json_atomic(paths.scan("baseline"), base.to_dict())
    md = report.build_report_md(state, paths)
    people = _section(md, "직접 확인이 필요한 취약점")
    row = next(ln for ln in people.splitlines() if "`org.example:ver`" in ln)
    assert "2.2.0.RELEASE (IVAS 표기: 2.2.0.release)" in row
    assert row.startswith("| 🔴 9.1 |") and "🔴 CVE-2026-0900 (9.1)" in row      # scored across the case difference
    assert md.count("IVAS 표기") == 1
    assert "## 직접 확인이 필요한 취약점 — 라이브러리 5개" in md            # counted across the case difference


def test_an_item_split_by_module_is_counted_once(tmp_path):
    state, paths = _company(tmp_path)
    m1, = _by_ga(state, "org.example:m1")
    m1.inhouse = []
    part = Residual(ga="org.example:m1", version="1.0", origin="transitive", reason="inhouse_artifact",
                    detail=f"brought in by the in-house artifact(s) {CORE}: only their owner can change it",
                    finding_ids=list(m1.finding_ids), modules=["app-x"], via=[f"{CORE}:4.0", "org.example:m1:1.0"],
                    inhouse=[CORE],
                    sources=[ModuleSource(module="app-x", how="transitive", via=[f"{CORE}:4.0"], inhouse=[CORE])])
    state.residuals.append(part)
    md = report.build_report_md(state, paths)
    lines = md.splitlines()
    # 7 left = 4 in-house + 4 manual - 1 in both: the total still reads as "남은 7개"
    # each library counted once: m1 under the in-house owners, named once more for the project's part
    assert "조치하지 못한 7개 중 4개는 사내 라이브러리 담당자에게 요청해야 하고, 3개는 프로젝트에서 직접 확인해야 합니다." in lines[3]
    assert ("사내 라이브러리로 센 것 가운데 1개는 모듈에 따라 프로젝트에서도 조치해야 합니다. 「사내 라이브러리에서 발생한 "
            "취약점」에 함께 적었습니다.") in lines[3]
    assert "### `org.example:m1` 1.0 — 프로젝트에서 할 일" in _section(md, "사내 라이브러리에서 발생한 취약점")
    assert "`org.example:m1`" in _section(md, "사내 라이브러리에서 발생한 취약점")
    assert "`org.example:m1`" not in _section(md, "직접 확인이 필요한 취약점")        # one section per library
    assert _detached(md) == []


def test_an_old_state_renders_by_library(tmp_path):
    """A state written before module sources and residual facts existed (no modules, via, in-house or sources)."""
    state, paths = _company(tmp_path, legacy=True)
    md = report.build_report_md(state, paths)
    heads = [ln for ln in md.splitlines() if ln.startswith("## ")]
    assert heads == ["## 요약", "## 해야 할 일", "## 조치 완료 — 라이브러리 1개",
                     "## 사내 라이브러리에서 발생한 취약점 — 라이브러리 3개", "## 직접 확인이 필요한 취약점 — 라이브러리 4개",
                     "## 변경하지 않은 것", "## 처리 기록"]
    people = _section(md, "직접 확인이 필요한 취약점")
    assert people.count("\n### ") == 4 and "- 해야 할 일: " in people
    assert "이 모듈들은 프로젝트 최상위 pom.xml이 아니라 회사 부모 pom에서 설정을 물려받습니다." in people
    assert "| 구분 |" not in md and "구분:" not in md and _detached(md) == []
    record = md.split("## 처리 기록", 1)[1]
    assert record.count("· `manual_review` ·") == 4 and record.count("· `inhouse_artifact` ·") == 3
    state, paths = _company(tmp_path / "now")
    md = report.build_report_md(state, paths)
    assert "들어온 경로" not in md and "IVAS 표기" not in md


def test_variant_words_never_show_a_raw_plain_jar():
    words = report._variant_words
    assert words("") == "" and words("jar/") == ""
    assert words("jar/jakarta") == "classifier `jakarta`"
    assert words("test-jar/") == "형식 `test-jar`"
    assert words("test-jar/tests") == "형식 `test-jar` classifier `tests`"
    assert words("jar/, jar/jakarta") == "사용 형태 2가지(일반 jar, classifier `jakarta`)"
    assert words("jar/jdk8, test-jar/tests") == "사용 형태 2가지(classifier `jdk8`, 형식 `test-jar` classifier `tests`)"
    for v in ("jar/, jar/jakarta", "jar/jdk8, test-jar/tests", "test-jar/"):
        assert "jar/" not in words(v)
        assert all("," not in x and "/" not in x for x in re.findall(r"`([^`]*)`", words(v)))     # one value per code span


def test_a_module_with_the_plain_jar_and_a_variant(tmp_path):
    state, paths = _with_sources(tmp_path)
    netty, = _by_ga(state, "org.example:netty")
    netty.sources[0].variant = "jar/, jar/jakarta"
    md = report.build_report_md(state, paths)
    netty_block = md.split("### `org.example:netty` 4.1", 1)[1]
    line = next(ln for ln in netty_block.splitlines() if ln.startswith("- 들어온 경로:"))
    assert line.endswith(f"`{LIB_A}` 경로로 가져옴, 사용 형태 2가지(일반 jar, classifier `jakarta`)")
    assert "jar/" not in md.split("## 처리 기록", 1)[0] and _detached(md) == []


def test_a_library_whose_modules_get_it_differently_lists_each_way(tmp_path):
    """An item's origin is the item's; an also-module may declare the library itself. The library block lists the
    way of every group of modules and never claims one origin for all."""
    state, paths = _with_sources(tmp_path)
    people = _section(report.build_report_md(state, paths), "직접 확인이 필요한 취약점")
    m2 = people.split("### `org.example:m2` 1.0", 1)[1].split("### ", 1)[0]
    assert "간접 의존성" not in m2 and "  - `app-a` 모듈: `back/pom.xml` 123행에 직접 선언" in m2
    assert "| 🟠 7.5 | `org.example:m2` | 1.0 | 알 수 없음 |" in people
