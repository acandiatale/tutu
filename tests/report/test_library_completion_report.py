"""v2.1z-cs: what the report says about Hystrix, Sleuth and Springfox comes from the run's record and the final tree.

- every completion state in both languages, from hand-built `LibraryCompletion` rows;
- the follow-up parts (`sbmig.report.eol.PARTS`) are selected on the final tree, and the shipped advisory texts are
  exactly their parts joined;
- setting keys are report-only: named by file as an old key or a value to check, never a reason for "partly";
- a leftover scan that did not finish leaves the whole follow-up and claims nothing about what is left;
- the table, the item and the completion section never disagree, and a replacement already in the tree is never
  pointed at as something to do;
- a report without `library_completions` and without a Handover row for the library reads as before; an old report
  whose Handover rows show part of a library replaced now reads "partly replaced" (accepted as the truer sentence)."""
from __future__ import annotations

import subprocess
import sys
import time
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from sbmig.core.models import (AdvisoryFinding, CaseType, HandoverSummary, LibraryCompletion, LibraryLeftover,
                               RunReport)
from sbmig.report import eol, render_markdown
from sbmig.report.guide_ko import advisory_item

ROOT = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 12, 1, 9, 0, 0, tzinfo=timezone.utc)
SLEUTH_ZIPKIN = "org.springframework.cloud:spring-cloud-sleuth-zipkin"
KEPT_KO = "이번 전환에서는 자동으로 바꾸지 않았습니다"
ENDPOINT = "management.tracing.export.zipkin.endpoint"


def _shipped(aid: str) -> dict:
    data = yaml.safe_load((ROOT / "knowledge/libraries/advisories.yml").read_text(encoding="utf-8"))
    return next(a for a in data["advisories"] if a["id"] == aid)


def finding(aid: str, outcome: str = "still-present", **kw) -> AdvisoryFinding:
    e = _shipped(aid)
    base = dict(advisory_id=aid, library=aid, status="eol", title=e["title"], title_ko=e["title_ko"],
                summary=e["summary"], summary_ko=e["summary_ko"], followup=e["followup"],
                followup_ko=e["followup_ko"], replacement=e.get("replacement"),
                replacement_version=e.get("replacement_version"), outcome=outcome)
    base.update(kw)
    return AdvisoryFinding(**base)


def left(lib: str, kind: str, file: str, what: str) -> LibraryLeftover:
    return LibraryLeftover(library=lib, kind=kind, file=file, what=what)


def report(*findings: AdvisoryFinding, completions=(), removed=(), added=(), followups=(), flags=()) -> RunReport:
    return RunReport(run_id="r1", project_name="billing", case_type=CaseType.SPRING_BOOT, started_at=T0,
                     success=True, build_passed=True, advisories=list(findings),
                     handover=(HandoverSummary(removed=list(removed), added=list(added)) if removed or added else None),
                     library_completions=list(completions), manual_followups=list(followups), flags=list(flags))


def _lead(md: str, title_ko: str) -> str:
    return next(x for x in md.splitlines() if title_ko in x)


# ---------------------------------------------------------------- shipped texts = parts joined
@pytest.mark.parametrize("aid", eol.LIBRARIES)
def test_shipped_followups_are_the_parts_joined(aid):
    e = _shipped(aid)
    assert e["followup"] == eol.joined(aid)
    assert e["followup_ko"] == eol.joined(aid, "ko")
    assert len({p.id for p in eol.PARTS[aid]}) == len(eol.PARTS[aid])


def test_no_advisory_text_states_a_boot4_coordinate_that_does_not_exist():
    for aid in eol.LIBRARIES:
        e = _shipped(aid)
        text = " ".join(str(e.get(k, "")) for k in ("summary", "summary_ko", "followup", "followup_ko", "replacement"))
        assert "spring-boot-starter-aop " not in text and "spring-boot-starter-aop`" not in text
        assert "management.zipkin.tracing.endpoint" not in text          # deprecated (level error) in Boot 4.1


def test_every_shipped_usage_rule_has_its_korean_words():
    from sbmig.report.guide_ko import LEFTOVER_RULES_KO
    data = yaml.safe_load((ROOT / "knowledge/libraries/completion.yml").read_text(encoding="utf-8"))
    libs = data.get("libraries", data)
    ids = {u["id"] for lib in eol.LIBRARIES for u in (libs.get(lib) or {}).get("usage", [])}
    assert ids and not ids - set(LEFTOVER_RULES_KO), sorted(ids - set(LEFTOVER_RULES_KO))


# ---------------------------------------------------------------- the final tree
class Scan:
    """What the stand-in detectors answer."""
    def __init__(self):
        self.rows: list[LibraryLeftover] = []
        self.complete = True
        self.why = ""


@pytest.fixture
def detectors(monkeypatch):
    """Stand-in for `sbmig.analyze.leftovers.scan_leftovers`."""
    scan = Scan()
    mod = types.ModuleType("sbmig.analyze.leftovers")

    def scan_leftovers(view, cfg, libraries=None, *, rules=None, asis_keys=None, asis_artifacts=None):
        scan.asis_keys = asis_keys
        rows = [r for r in scan.rows if libraries is None or r.library in libraries]
        return types.SimpleNamespace(rows=rows, complete=scan.complete, why=scan.why)

    mod.scan_leftovers = scan_leftovers
    mod.find_leftovers = lambda view, cfg, libraries=None, **kw: scan_leftovers(view, cfg, libraries).rows
    monkeypatch.setitem(sys.modules, "sbmig.analyze.leftovers", mod)
    return scan


class View:
    def __init__(self, root: Path):
        self.root = root


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def track(root: Path) -> View:
    """The final tree is a git work tree; only tracked files are read."""
    if not (root / ".git").exists():
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    return View(root)


def test_springfox_without_a_generated_bean_drops_the_grouped_openapi_todo(tmp_path, detectors):
    write(tmp_path, "web/src/main/java/a/SwaggerConfig.java", "@Configuration\npublic class SwaggerConfig {}\n")
    write(tmp_path, "web/pom.xml", SPRINGDOC_POM.replace("<version>3.2.1</version>", ""))
    f = finding("springfox", outcome="replaced")
    r = report(f, followups=[f"springfox → {f.replacement} applied by the migration; {f.followup}"])
    assert eol.fit_followups(r, track(tmp_path))
    assert "GroupedOpenApi" not in f.followup and "GroupedOpenApi" not in f.followup_ko
    assert "TODO" not in f.followup
    assert f.followup.startswith("Check that /swagger-ui/index.html")
    assert f.notes[-1] == "followup parts: swagger-ui (left out, not in the final tree: grouped-openapi, docket-todo)"
    assert r.manual_followups == [f"springfox → {f.replacement} applied by the migration; {f.followup}"]
    for lang in ("ko", "en"):
        assert "GroupedOpenApi" not in render_markdown(r, language=lang)
    before = f.model_copy(deep=True)
    assert not eol.fit_followups(r, track(tmp_path))       # a second call changes nothing
    assert f == before


def test_springfox_with_a_generated_bean_a_todo_and_a_written_version_keeps_them(tmp_path, detectors):
    write(tmp_path, "web/src/main/java/a/Docs.java",
          "import org.springdoc.core.models.GroupedOpenApi;\nclass Docs { GroupedOpenApi api() { return null; } }\n")
    write(tmp_path, "web/src/main/java/a/Two.java",
          "// TODO: The transformation of Docket to OpenAPI is too complex to be adequately handled in a recipe.\n")
    write(tmp_path, "web/pom.xml", "<project><dependencies><dependency><groupId>org.springdoc</groupId>"
                                   "<artifactId>springdoc-openapi-starter-webmvc-ui</artifactId><version>3.2.1</version>"
                                   "</dependency></dependencies></project>")
    f = finding("springfox", outcome="replaced")
    eol.fit_followups(report(f), track(tmp_path))
    assert f.followup == eol.joined("springfox") and f.followup_ko == eol.joined("springfox", "ko")
    assert f.notes[-1] == "followup parts: grouped-openapi, docket-todo, swagger-ui"


def test_an_untracked_file_is_not_read(tmp_path, detectors):
    write(tmp_path, "web/src/main/java/a/Kept.java", "class Kept {}\n")
    view = track(tmp_path)
    write(tmp_path, "web/src/main/java/a/Local.java", "class Local { GroupedOpenApi g; }\n")   # not added
    f = finding("springfox", outcome="replaced")
    eol.fit_followups(report(f), view)
    assert "grouped-openapi" in f.notes[-1].partition("left out")[2]


def test_hystrix_parts_follow_leftovers_markers_and_the_as_is_artifacts(tmp_path, detectors):
    write(tmp_path, "api/src/main/java/a/Svc.java", "class Svc {}\n")
    f = finding("hystrix", outcome="replaced",
                artifacts=["org.springframework.cloud:spring-cloud-starter-netflix-hystrix"])
    eol.fit_followups(report(f), track(tmp_path))
    assert f.notes[-1].startswith("followup parts: names, isolation (left out")
    assert "aspectj" not in f.followup and "Throwable" not in f.followup and "Turbine" not in f.followup

    detectors.rows += [left("hystrix", "usage", "api/src/main/java/a/Svc.java", "hystrix.fallback-throwable"),
                       left("hystrix", "usage", "api/pom.xml", "hystrix.aspect-starter"),
                       left("hystrix", "property", "api/src/main/resources/application.yml",
                            "hystrix.command.default.execution.isolation.thread.timeoutInMilliseconds")]
    write(tmp_path, "api/src/main/java/a/Cmd.java", "// MIGRATION-TODO: ported from HystrixCommand\n")
    g = finding("hystrix", artifacts=["org.springframework.cloud:spring-cloud-starter-netflix-hystrix-dashboard"])
    eol.fit_followups(report(g), track(tmp_path))
    assert g.followup == eol.joined("hystrix")
    assert g.notes[-1] == ("followup parts: names, timeouts, fallback-throwable, aspect-starter, isolation, ported, "
                           "dashboard")
    assert g.left == detectors.rows


def test_sleuth_endpoint_part_follows_the_value_check_row_and_the_written_version(tmp_path, detectors):
    write(tmp_path, "pom.xml", "<project><dependencies><dependency><groupId>io.micrometer</groupId>"
                               "<artifactId>micrometer-tracing-bridge-brave</artifactId></dependency>"
                               "</dependencies></project>")
    f = finding("sleuth", outcome="replaced")
    eol.fit_followups(report(f), track(tmp_path))
    assert f.notes[-1] == "followup parts: tracing-check (left out, not in the final tree: tracing-version, zipkin-endpoint)"

    write(tmp_path, "pom.xml", "<project><dependencies><dependency><groupId>io.micrometer</groupId>"
                               "<artifactId>micrometer-tracing</artifactId><version>1.0.4</version></dependency>"
                               "</dependencies></project>")
    detectors.rows.append(left("sleuth", "property", "web/src/main/resources/application.yml", ENDPOINT))
    g = finding("sleuth", outcome="replaced")
    eol.fit_followups(report(g), track(tmp_path))
    assert g.notes[-1] == "followup parts: tracing-version, zipkin-endpoint, tracing-check"


def test_a_commented_or_managed_or_excluded_entry_is_not_a_declared_dependency():
    pom = ("<project><dependencyManagement><dependencies><dependency><groupId>a</groupId><artifactId>m</artifactId>"
           "<version>1</version></dependency></dependencies></dependencyManagement><dependencies>"
           "<!-- <dependency><groupId>a</groupId><artifactId>c</artifactId></dependency> -->"
           "<dependency><groupId>a</groupId><artifactId>d</artifactId><exclusions><exclusion><groupId>a</groupId>"
           "<artifactId>x</artifactId></exclusion></exclusions></dependency></dependencies></project>")
    assert eol.pom_dependencies(pom) == [("a:m", "1", True), ("a:d", "", False)]


def test_the_pom_reader_is_linear_on_unclosed_openers():
    for blob in ("<!--" * 250_000, "<dependencyManagement>" * 45_000, "<dependency>" * 80_000,
                 "<dependency><exclusions>" * 40_000):
        t0 = time.monotonic()
        eol.pom_dependencies(blob[:1_000_000])
        assert time.monotonic() - t0 < 2.0


def test_the_sleuth_replacement_names_what_the_pom_declares(tmp_path, detectors):
    write(tmp_path, "web/pom.xml", "<project><dependencies><dependency><groupId>org.springframework.boot</groupId>"
                                   "<artifactId>spring-boot-starter-zipkin</artifactId></dependency></dependencies>"
                                   "</project>")
    f = finding("sleuth", outcome="replaced")
    r = report(f, followups=[f"sleuth → {f.replacement} applied by the migration; {f.followup}"])
    eol.fit_followups(r, track(tmp_path))
    assert f.replacement == "org.springframework.boot:spring-boot-starter-zipkin"
    assert "spring-boot-micrometer-tracing-brave" in f.replacement_version
    assert r.manual_followups[0].startswith("sleuth → org.springframework.boot:spring-boot-starter-zipkin applied")
    ko = render_markdown(r, language="ko")
    assert ("   - 교체한 라이브러리: `org.springframework.boot:spring-boot-starter-zipkin`(추적 모듈 "
            "`spring-boot-micrometer-tracing-brave`를 함께 가져옵니다)") in ko
    # a commented starter is not what the pom declares: the advisory's own text stays
    write(tmp_path, "web/pom.xml", "<project><dependencies><!-- <dependency><groupId>org.springframework.boot"
                                   "</groupId><artifactId>spring-boot-starter-zipkin</artifactId></dependency> -->"
                                   "</dependencies></project>")
    g = finding("sleuth", outcome="replaced")
    eol.fit_followups(report(g), track(tmp_path))
    assert g.replacement == _shipped("sleuth")["replacement"]


def test_a_company_followup_is_kept_and_a_missing_detector_fits_nothing(tmp_path, detectors, monkeypatch):
    write(tmp_path, "a/A.java", "class A {}\n")
    view = track(tmp_path)
    f = finding("springfox", outcome="replaced", followup="Ask the platform team.", followup_ko="플랫폼 팀에 문의해 주세요.")
    eol.fit_followups(report(f), view)
    assert f.followup == "Ask the platform team." and f.notes[-1] == "followup parts: kept as written (not the shipped text)"
    monkeypatch.setitem(sys.modules, "sbmig.analyze.leftovers", None)     # import fails
    g = finding("springfox", outcome="replaced")
    assert not eol.fit_followups(report(g), view)
    assert g.followup == eol.joined("springfox") and g.notes[-1].startswith(eol.INCOMPLETE_NOTE)
    assert not eol.fit_followups(report(finding("springfox")), None)


# ---------------------------------------------------------------- D3: a scan that did not finish
def test_an_incomplete_scan_prints_the_whole_followup_and_claims_nothing(tmp_path, detectors):
    write(tmp_path, "a/A.java", "class A {}\n")
    detectors.complete, detectors.why = False, "max-files"
    detectors.rows.append(left("hystrix", "usage", "a/A.java", "hystrix.fallback-throwable"))
    f = finding("hystrix", outcome="replaced")
    c = LibraryCompletion(library="hystrix", state="skipped", why="scan-incomplete")
    r = report(f, completions=[c])
    assert not eol.fit_followups(r, track(tmp_path))
    assert f.followup == eol.joined("hystrix") and f.left == []
    assert f.notes[-1] == "followup parts: not fitted (leftover scan incomplete: max-files)"
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert lead.endswith("이번 전환에서 교체했습니다. 아래 「할 일」대로 동작을 확인해 주세요.")
    assert "남은 부분" not in ko and "`Throwable`을 추가해야 합니다" in ko
    en = render_markdown(r, language="en")
    assert "the leftover scan of the final tree did not finish: nothing is said about what is left" in en
    assert "left after the run" not in en


def test_a_tree_that_is_not_a_git_work_tree_fits_nothing(tmp_path, detectors):
    write(tmp_path, "a/A.java", "class A {}\n")
    f = finding("springfox", outcome="replaced")
    assert not eol.fit_followups(report(f), View(tmp_path))
    assert f.notes[-1] == "followup parts: not fitted (leftover scan incomplete: not-git)"


# ---------------------------------------------------------------- D1: setting keys are report-only
def test_setting_keys_alone_never_make_a_library_partly_replaced(tmp_path, detectors):
    write(tmp_path, "a/A.java", "class A {}\n")
    write(tmp_path, "web/pom.xml", ZIPKIN_POM)
    detectors.rows += [left("sleuth", "property", "web/src/main/resources/application.yml", "spring.zipkin.sender.type"),
                       left("sleuth", "property", "web/src/main/resources/application.yml", ENDPOINT)]
    f = finding("sleuth", outcome="replaced")
    r = report(f, removed=[f"{SLEUTH_ZIPKIN}:3.1.10 (advisory:sleuth)"],
               added=["org.springframework.boot:spring-boot-starter-zipkin (advisory:sleuth)"])
    eol.fit_followups(r, track(tmp_path))
    assert eol.advisory_state(r, f) == "replaced"
    ko = render_markdown(r, language="ko")
    assert _lead(ko, f.title_ko).endswith("이번 전환에서 교체했습니다. 아래 「할 일」대로 동작을 확인해 주세요.")
    assert ("   - 설정 파일에 남은 옛 키: `web/src/main/resources/application.yml`의 `spring.zipkin.sender.type`. "
            "지금 버전에서는 읽지 않는 키입니다. 필요한 값이면 새 키로 옮기고, 아니면 지워 주세요.") in ko
    assert (f"   - 값을 확인할 설정: `web/src/main/resources/application.yml`의 `{ENDPOINT}`. Zipkin 서버가 span을 받는 "
            "전체 주소(`…/api/v2/spans`)인지 확인해 주세요.") in ko
    assert "남은 부분" not in ko
    en = render_markdown(r, language="en")
    assert "| replaced during the run (see End-of-life libraries) |" in en
    assert "  - setting keys (report only; sbmig does not edit settings files):" in en
    assert ("    - setting key `spring.zipkin.sender.type` in `web/src/main/resources/application.yml` "
            "(no longer read)") in en
    assert f"    - setting key `{ENDPOINT}` in `web/src/main/resources/application.yml` (check the value)" in en


# ---------------------------------------------------------------- every state, both languages
def test_partly_lists_what_is_left_by_file_in_both_languages():
    f = finding("sleuth", left=[left("sleuth", "management", "api/pom.xml", SLEUTH_ZIPKIN),
                                left("sleuth", "property", "web/src/main/resources/application.yml",
                                     "spring.zipkin.base-url")])
    c = LibraryCompletion(library="sleuth", state="partly", by=["llm"], tries=1,
                          before=[left("sleuth", "management", "api/pom.xml", SLEUTH_ZIPKIN),
                                  left("sleuth", "usage", "web/pom.xml", "sleuth.tracing-bridge")],
                          after=[left("sleuth", "management", "api/pom.xml", SLEUTH_ZIPKIN)])
    r = report(f, completions=[c], removed=[f"{SLEUTH_ZIPKIN}:3.1.10 (advisory:sleuth)"])
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert KEPT_KO not in ko
    assert "이번 전환에서 일부를 교체했지만 아직 남은 부분이 있습니다." in lead
    assert "아래 「남은 부분」을 바꾸고 「할 일」을 확인해 주세요." in lead
    assert f"   - 남은 부분: `api/pom.xml`의 `<dependencyManagement>` 항목 `{SLEUTH_ZIPKIN}`" in ko
    assert "`spring.zipkin.base-url`. 지금 버전에서는 읽지 않는 키입니다" in ko
    assert "llm" not in lead.lower()
    en = render_markdown(r, language="en")
    assert "| partly replaced during the run (see End-of-life libraries) |" in en
    assert "- **sleuth**: partly; by `llm`; LLM tries: 1" in en
    assert f"    - dependencyManagement entry `{SLEUTH_ZIPKIN}` in `api/pom.xml`" in en
    assert "  - before: 2 item(s)" in en


def test_not_finished_says_it_tried_and_left_the_project_as_it_built():
    rows = [left("hystrix", "usage", "api/src/main/java/a/Svc.java", "hystrix.fallback-throwable")]
    f = finding("hystrix", left=rows)
    c = LibraryCompletion(library="hystrix", state="not-finished", why="build-failed", tries=2, before=rows, after=rows)
    r = report(f, completions=[c], removed=["org.springframework.cloud:spring-cloud-starter-netflix-hystrix:"
                                            "2.2.10.RELEASE (advisory:hystrix)"])
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert ("빌드가 성공한 뒤 남은 부분도 바꾸려고 했지만 끝내지 못해서(바꾼 뒤 빌드가 실패했습니다), 빌드가 성공한 상태 "
            "그대로 두었습니다.") in lead
    assert ("   - 남은 부분: `api/src/main/java/a/Svc.java`: fallback 메서드에 마지막 `Throwable` 파라미터가 없습니다"
            "(Resilience4j가 찾지 못합니다)") in ko
    en = render_markdown(r, language="en")
    assert "partly replaced; finishing it after the build did not succeed" in en
    assert "- **hystrix**: not-finished (the build failed after the try (`build-failed`)); LLM tries: 2" in en
    assert "    - usage rule `hystrix.fallback-throwable` in `api/src/main/java/a/Svc.java`" in en


def test_not_finished_because_nothing_needed_a_change():
    rows = [left("springfox", "import", "web/src/main/java/a/Sec.java", "springfox.documentation.")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="not-finished", why="nothing-to-change: internal helper",
                          tries=1, before=rows, after=rows)
    r = report(f, completions=[c])
    lead = _lead(render_markdown(r, language="ko"), f.title_ko)
    assert "이번 전환에서는 자동으로 바꾸지 않았습니다." in lead       # no Handover row: the run did not touch Springfox
    assert "자동으로 고칠 곳을 찾지 못해서" in lead
    assert "(the LLM found nothing to change: internal helper)" in render_markdown(r, language="en")


@pytest.mark.parametrize("why,ko_words,en_words", [
    ("disabled", "설정에서 이 단계를 꺼 두었습니다", "switched off by the setting completion.enabled (`disabled`)"),
    ("no-llm", "쓸 수 있는 LLM도, 저장해 둔 수정 스크립트도 없었습니다", "no LLM available and no stored script (`no-llm`)"),
    ("llm-budget", "이번 실행에 허용된 LLM 호출을 다 썼습니다",
     "the run's LLM allowance (loop.max_llm_calls) was used up (`llm-budget`)"),
    ("max-llm-tries", "설정에서 LLM 요청 횟수를 0으로 두었습니다", "completion.max_llm_tries is 0 (`max-llm-tries`)"),
    ("stopped", "실행을 멈추라는 요청이 있었습니다", "a stop was requested (`stopped`)"),
    ("time-budget", "이번 실행에 허용된 시간이 다 되었습니다", "the run's time budget ran out (`time-budget`)"),
])
def test_skipped_names_its_cause_in_both_languages(why, ko_words, en_words):
    rows = [left("sleuth", "usage", "web/pom.xml", "sleuth.tracing-bridge")]
    f = finding("sleuth", left=rows)
    c = LibraryCompletion(library="sleuth", state="skipped", why=why, before=rows)
    r = report(f, completions=[c], removed=[f"{SLEUTH_ZIPKIN}:3.1.10 (advisory:sleuth)"])
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert f"빌드가 성공한 뒤 남은 부분은 자동으로 바꾸지 않았습니다({ko_words})." in lead
    assert "추적을 켜는 의존성이 없습니다" in ko
    en = render_markdown(r, language="en")
    assert f"- **sleuth**: skipped ({en_words}); LLM tries: 0" in en


@pytest.mark.parametrize("why,ko_words", [("no-improvement", "바꿔 봐도 남은 부분이 줄지 않았습니다"),
                                          ("apply-failed", "수정을 적용하지 못했습니다"),
                                          ("error: OSError: x", "내부 오류가 있었습니다")])
def test_not_finished_names_its_cause(why, ko_words):
    rows = [left("hystrix", "usage", "a/A.java", "hystrix.fallback-throwable")]
    f = finding("hystrix", left=rows)
    r = report(f, completions=[LibraryCompletion(library="hystrix", state="not-finished", why=why, before=rows,
                                                 after=rows)])
    assert f"끝내지 못해서({ko_words})" in render_markdown(r, language="ko")


def test_finished_reads_as_replaced_for_the_requester_and_shows_the_record_to_the_operator():
    f = finding("hystrix", outcome="replaced")
    c = LibraryCompletion(library="hystrix", state="finished", by=["script:eol-hystrix-abc:v2", "llm"], tries=1,
                          before=[left("hystrix", "usage", "api/src/main/java/a/Svc.java", "hystrix.fallback-throwable")])
    r = report(f, completions=[c])
    ko = render_markdown(r, language="ko")
    assert _lead(ko, f.title_ko).endswith(
        "**Netflix Hystrix는 지원이 종료되었습니다.** 이번 전환에서 교체했습니다. 아래 「할 일」대로 동작을 확인해 주세요.")
    assert "남은 부분" not in ko and "script:" not in ko
    en = render_markdown(r, language="en")
    assert "| replaced during the run; finished after the build (see End-of-life libraries) |" in en
    assert "- **hystrix**: finished; by `script:eol-hystrix-abc:v2`, `llm`; LLM tries: 1" in en
    assert "  - nothing of the library is left" in en


# ---------------------------------------------------------------- D6: a try that could not be put back
UNCONFIRMED_LINE = ("end-of-life library completion: api/src/main/java/a/Svc.java could not be put back after a failed "
                    "try, so no build confirmed the delivered tree; take it from commit 80de54fe9f19 (the tree of the "
                    "last passed build) before using the result")


def test_unconfirmed_is_worded_as_the_version_tidy_does():
    rows = [left("hystrix", "usage", "api/src/main/java/a/Svc.java", "hystrix.fallback-throwable")]
    f = finding("hystrix", left=rows)
    c = LibraryCompletion(library="hystrix", state="unconfirmed", why="build-failed", tries=1, before=rows, after=rows)
    r = report(f, completions=[c], followups=[UNCONFIRMED_LINE], flags=["library-completion-unconfirmed"])
    r.success, r.build_passed = False, False
    ko = render_markdown(r, language="ko")
    checks = ko.split("## 확인해 주세요", 1)[1]
    first = next(x for x in checks.splitlines() if x.startswith("1. "))
    assert first.startswith("1. **빌드로 확인되지 않은 결과** — 최종 빌드가 성공한 뒤 지원 종료 라이브러리의 남은 부분을 바꾸고")
    assert "커밋 `80de54fe9f19`에 있습니다" in first
    assert "   - `api/src/main/java/a/Svc.java`" in checks
    assert "end-of-life library completion:" not in ko                 # the English line is replaced by the item
    assert "맨 앞 「빌드로 확인되지 않은 결과」 항목을 먼저 봐 주세요." in _lead(ko, f.title_ko)
    assert "플래그 `library-completion-unconfirmed`" in ko or "library-completion-unconfirmed" in ko
    en = render_markdown(r, language="en")
    assert "partly replaced; a try after the build could not be put back, so no build confirmed the delivered tree" in en
    assert "- **hystrix**: unconfirmed (the build failed after the try (`build-failed`)); LLM tries: 1" in en
    assert ("- `library-completion-unconfirmed`: the end-of-life library completion could not put the project back "
            "after a try (a try whose build failed, or an ignored file a try changed)") in en
    assert "바꾼 뒤 빌드가 실패했거나, 자동 수정이 .gitignore가 숨기는 파일을 바꿨습니다" in ko
    assert UNCONFIRMED_LINE in en


def test_the_unconfirmed_line_reads_in_korean():
    from sbmig.report.i18n import tr_line
    assert tr_line("ko", UNCONFIRMED_LINE) == (
        "빌드가 성공한 뒤 지원 종료 라이브러리의 남은 부분을 바꾸다 빌드가 실패했는데, `api/src/main/java/a/Svc.java` 파일을 "
        "원래대로 되돌리지 못했습니다. 그래서 결과는 어느 빌드로도 확인되지 않았습니다. 결과를 쓰기 전에 커밋 "
        "80de54fe9f19(마지막으로 성공한 빌드의 프로젝트)에서 가져와 주세요.")


# ---------------------------------------------------------------- D4: one story per library
def test_a_finished_record_beside_a_still_present_advisory_does_not_contradict_itself():
    """Hand-built: the record says finished, the advisory's own check still finds an artifact."""
    f = finding("springfox", left=[left("springfox", "dependency", "web/pom.xml", "io.swagger:swagger-annotations")])
    c = LibraryCompletion(library="springfox", state="finished", by=["script:eol-springfox-1:v1"], tries=1,
                          before=[left("springfox", "usage", "web/pom.xml", "springfox.springdoc-dependency")])
    r = report(f, completions=[c], added=["org.springdoc:springdoc-openapi-starter-webmvc-ui:3.2.1 (advisory:springfox)"])
    en = render_markdown(r, language="en")
    assert "| partly replaced during the run (see End-of-life libraries) |" in en
    assert "- **springfox**: partly (the record says finished; the final check of the tree decides)" in en
    assert "    - dependency `io.swagger:swagger-annotations` in `web/pom.xml`" in en
    assert "nothing of the library is left" not in en
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert "「대체할 라이브러리」" not in lead                       # springdoc is already in the tree
    assert "   - 교체한 라이브러리: `org.springdoc:springdoc-openapi-starter-webmvc-ui`" in ko
    assert "   - 남은 부분: `web/pom.xml`의 의존성 `io.swagger:swagger-annotations`" in ko


def test_a_replaced_advisory_with_rows_left_reads_partly_everywhere():
    f = finding("hystrix", outcome="replaced",
                left=[left("hystrix", "usage", "a/A.java", "hystrix.fallback-throwable")])
    r = report(f)
    assert eol.advisory_state(r, f) == "partly"
    en = render_markdown(r, language="en")
    assert "| partly replaced during the run (see End-of-life libraries) |" in en
    assert "- **hystrix**: partly" in en


def test_a_still_present_item_without_rows_never_points_at_a_replacement_already_added():
    f = finding("springfox")
    r = report(f, added=["org.springdoc:springdoc-openapi-starter-webmvc-ui:3.2.1 (advisory:springfox)"])
    lead = _lead(render_markdown(r, language="ko"), f.title_ko)
    assert "「대체할 라이브러리」" not in lead and "아래 「할 일」을 확인해 주세요." in lead


# ---------------------------------------------------------------- reports before v2.1z-cs
def test_an_old_report_whose_handover_shows_part_replaced_now_reads_partly():
    """Accepted change: the old Korean sentence 「자동으로 바꾸지 않았습니다」 was false for such a report."""
    f = finding("sleuth", notes=[f"verify: still present after the run (pom:{SLEUTH_ZIPKIN})"])
    r = report(f, removed=[f"{SLEUTH_ZIPKIN}:3.1.10 (advisory:sleuth)"])
    ko = render_markdown(r, language="ko")
    assert KEPT_KO not in ko
    assert "이번 전환에서 일부를 교체했지만 아직 남은 부분이 있습니다." in _lead(ko, f.title_ko)
    assert "| partly replaced during the run |" in render_markdown(r, language="en")


def test_a_report_without_the_record_reads_as_before():
    """No completion row, no rows left and no Handover row for the library: the item is the same as without the report."""
    for f in (finding("sleuth"), finding("hystrix", detected_version="2.2.10.RELEASE"),
              finding("springfox", outcome="replaced"), finding("sleuth", outcome="unknown")):
        r = report(f)
        assert advisory_item(f, (), r) == advisory_item(f)
    f = finding("sleuth", detected_version="3.1.10")
    assert "이번 전환에서는 자동으로 바꾸지 않고 기존 버전(3.1.10)을 그대로 두었습니다." in advisory_item(f, (), report(f))
    en = render_markdown(report(finding("sleuth")), language="en")
    assert "| built with the as-is version pinned |" in en
    assert "End-of-life libraries" not in en


# ---------------------------------------------------------------- the springdoc version is asked for once
ZIPKIN_POM = ("<project><dependencies><dependency><groupId>org.springframework.boot</groupId>"
              "<artifactId>spring-boot-starter-zipkin</artifactId></dependency></dependencies></project>")
RESTRUCTURE_LINE = ("confirm org.springdoc:springdoc-openapi-starter-webmvc-ui 3.2.1 in web/pom.xml: the as-is build did "
                    "not resolve a version, so sbmig took the newest release the repository has")
SPRINGDOC_POM = ("<project><dependencies><dependency><groupId>org.springdoc</groupId>"
                 "<artifactId>springdoc-openapi-starter-webmvc-ui</artifactId><version>3.2.1</version>"
                 "</dependency></dependencies></project>")


ANNOTATIONS_POM = ("<project><dependencies><dependency><groupId>org.springdoc</groupId>"
                   "<artifactId>springdoc-openapi-starter-webmvc-ui</artifactId><version>3.2.1</version></dependency>"
                   "<dependency><groupId>io.swagger.core.v3</groupId><artifactId>swagger-annotations-jakarta</artifactId>"
                   "<version>2.2.56</version></dependency></dependencies></project>")


def _handover(r: RunReport, view) -> RunReport:
    from sbmig.report.handover import build_handover
    from tests.report.test_handover import as_is_profile
    r.handover = build_handover(as_is_profile(), view, r)
    return r


@pytest.mark.parametrize("restructure_asked", [True, False])
def test_the_owners_are_asked_once_to_confirm_the_versions_the_conversion_wrote(tmp_path, detectors, restructure_asked):
    write(tmp_path, "web/pom.xml", ANNOTATIONS_POM)
    view = track(tmp_path)
    f = finding("springfox", outcome="replaced")
    r = _handover(report(f, followups=[RESTRUCTURE_LINE] if restructure_asked else []), view)
    assert "version" not in f.followup.lower()
    en = render_markdown(r, language="en")
    springdoc_asks = [x for x in en.splitlines() if "springdoc-openapi-starter-webmvc-ui 3.2.1" in x]
    ours = [x for x in en.splitlines() if eol.CONFIRM_PREFIX.strip() in x]
    assert len(ours) == 1                                     # one line, in "From here on" only
    assert "io.swagger.core.v3:swagger-annotations-jakarta 2.2.56 in web/pom.xml" in ours[0]
    if restructure_asked:
        assert "springdoc-openapi-starter-webmvc-ui" not in ours[0]
        assert all(RESTRUCTURE_LINE in x for x in springdoc_asks)
    else:
        assert springdoc_asks == ours
    ko = render_markdown(r, language="ko")
    asks = [x for x in ko.splitlines() if "자동 변환이 pom에 직접 적은 버전을 확인해 주세요" in x]
    assert len(asks) == 1 and "`io.swagger.core.v3:swagger-annotations-jakarta` 2.2.56(`web/pom.xml`)" in asks[0]
    assert ("`org.springdoc:springdoc-openapi-starter-webmvc-ui` 3.2.1" in asks[0]) is not restructure_asked


def test_a_version_written_as_a_property_is_shown_as_its_number(tmp_path, detectors):
    """A project that had springdoc with a property of its own: the line shows the number and names the property,
    found in the pom itself or in another pom of the tree (the root); an undefined property stays as written."""
    write(tmp_path, "pom.xml", "<project><properties><springdoc.version>3.1.0</springdoc.version></properties></project>")
    write(tmp_path, "web/pom.xml", SPRINGDOC_POM.replace("<version>3.2.1</version>", "<version>${springdoc.version}</version>"))
    write(tmp_path, "api/pom.xml", ANNOTATIONS_POM.replace("<version>2.2.56</version>", "<version>${swagger.version}</version>")
          .replace("<version>3.2.1</version>", "<version>3.2.1</version>"))
    r = _handover(report(finding("springfox", outcome="replaced")), track(tmp_path))
    ours = [x for x in render_markdown(r, language="en").splitlines() if eol.CONFIRM_PREFIX.strip() in x]
    assert len(ours) == 1
    assert "org.springdoc:springdoc-openapi-starter-webmvc-ui 3.1.0 (property springdoc.version) in web/pom.xml" in ours[0]
    assert "io.swagger.core.v3:swagger-annotations-jakarta ${swagger.version} in api/pom.xml" in ours[0]
    assert "${springdoc.version}" not in ours[0]


def test_no_version_line_without_a_written_version_or_a_finished_scan(tmp_path, detectors):
    write(tmp_path, "web/pom.xml", SPRINGDOC_POM.replace("<version>3.2.1</version>", ""))
    view = track(tmp_path)
    f = finding("springfox", outcome="replaced")
    r = _handover(report(f), view)
    assert eol.CONFIRM_PREFIX.strip() not in render_markdown(r, language="en")
    detectors.complete = False
    g = finding("springfox", outcome="replaced")
    write(tmp_path, "web/pom.xml", ANNOTATIONS_POM)
    r2 = _handover(report(g), track(tmp_path))
    assert eol.CONFIRM_PREFIX.strip() not in render_markdown(r2, language="en")


# ---------------------------------------------------------------- keys the recipe does not move
def test_the_two_unmoved_sleuth_keys_say_what_the_owner_does():
    f = finding("sleuth", outcome="replaced",
                left=[left("sleuth", "property", "web/src/main/resources/application.yml", "spring.zipkin.encoding"),
                      left("sleuth", "property", "web/src/main/resources/application.yml",
                           "spring.sleuth.propagation.type")])
    r = report(f)
    ko = render_markdown(r, language="ko")
    assert ("   - 옮기지 않은 설정: `web/src/main/resources/application.yml`의 `spring.zipkin.encoding`. 새 키 "
            "`management.tracing.export.zipkin.encoding`은 `JSON`과 `PROTO3`만 받습니다(`THRIFT`는 없습니다).") in ko
    assert "`B3_MULTI`(여러 헤더)입니다" in ko
    assert "설정 파일에 남은 옛 키" not in ko                       # each key is said once, with its own advice
    en = render_markdown(r, language="en")
    assert ("    - setting key `spring.zipkin.encoding` in `web/src/main/resources/application.yml` (no longer read): "
            "not moved: management.tracing.export.zipkin.encoding takes JSON or PROTO3 only (no THRIFT)") in en
    assert "B3 (single header) or B3_MULTI (multiple headers)" in en


# ---------------------------------------------------------------- keys the upstream Sleuth recipe deletes
@pytest.mark.parametrize("key,ko_words,en_words", [
    ("spring.sleuth.sampler.rate",
     "이제 샘플링 설정은 `management.tracing.sampling.probability`(기본값 0.1) 하나뿐이고, 초당 개수로 제한하는 설정은 "
     "대신할 키가 없습니다",
     "management.tracing.sampling.probability (default 0.1) is the only sampler setting now; a rate limit"),
    ("spring.sleuth.supports-join", "대신하는 키는 `management.brave.tracing.span-joining-supported`입니다",
     "its counterpart is management.brave.tracing.span-joining-supported (default false"),
    ("spring.sleuth.trace-id128", "Spring Boot의 Brave 설정은 항상 128비트 trace id를 쓰므로 따로 설정할 것이 없습니다",
     "Spring Boot's Brave set-up always uses 128-bit trace ids"),
])
def test_a_key_the_conversion_deleted_is_named_with_what_replaces_it(key, ko_words, en_words):
    f = finding("sleuth", outcome="replaced", asis_keys=[key, "spring.zipkin.base-url"],
                notes=[eol.FIT_NOTE + "-"])
    r = report(f)
    ko = render_markdown(r, language="ko")
    assert f"   - 자동 변환이 지운 설정: `{key}`. {ko_words}" in ko
    en = render_markdown(r, language="en")
    assert "  - setting keys the conversion removed (the as-is project had them):" in en
    assert f"    - `{key}`: {en_words}" in en
    assert "spring.zipkin.base-url`:" not in en                      # only the keys the recipe deletes


def test_a_deleted_key_in_another_spelling_still_counts_and_a_key_still_there_is_not_called_removed():
    f = finding("sleuth", outcome="replaced", asis_keys=["spring.sleuth.supportsJoin", "spring.sleuth.trace-id128"],
                left=[left("sleuth", "property", "a.yml", "spring.sleuth.trace-id128")],
                notes=[eol.FIT_NOTE + "-"])
    gone = [k for k, _en, _ko in eol.deleted_keys(f)]
    assert gone == ["spring.sleuth.supports-join"]


def test_a_report_without_asis_keys_names_no_deleted_key():
    f = finding("sleuth", outcome="replaced")
    r = report(f)
    assert eol.deleted_keys(f) == []
    assert "자동 변환이 지운 설정" not in render_markdown(r, language="ko")
    assert "the conversion removed" not in render_markdown(r, language="en")


def test_the_moved_propagation_key_is_a_value_to_check_and_the_as_is_keys_reach_the_detectors(tmp_path, detectors):
    write(tmp_path, "a/A.java", "class A {}\n")
    detectors.rows.append(left("sleuth", "property", "web/src/main/resources/application.yml",
                               "management.tracing.propagation.type"))
    f = finding("sleuth", outcome="replaced", asis_keys=["spring.sleuth.propagation.type"])
    r = report(f)
    eol.fit_followups(r, track(tmp_path))
    assert detectors.asis_keys["sleuth"] == ["spring.sleuth.propagation.type"]
    assert eol.advisory_state(r, f) == "replaced"
    ko = render_markdown(r, language="ko")
    assert ("   - 값을 확인할 설정: `web/src/main/resources/application.yml`의 `management.tracing.propagation.type`. "
            "Sleuth 설정에서 옮겨 온 값입니다. 새 키는 `W3C`, `B3`(한 헤더), `B3_MULTI`(여러 헤더)를 받으니") in ko
    en = render_markdown(r, language="en")
    assert ("    - setting key `management.tracing.propagation.type` in `web/src/main/resources/application.yml` "
            "(check the value): moved from the Sleuth setting") in en


def test_the_advised_as_is_keys_are_one_list_and_every_one_has_words_in_both_languages():
    from sbmig.report.guide_ko import SETTING_HINTS_KO
    assert eol.ADVISED_ASIS_KEYS == {"sleuth": ("spring.sleuth.sampler.rate", "spring.sleuth.supports-join",
                                                "spring.sleuth.trace-id128", "spring.zipkin.encoding",
                                                "spring.sleuth.propagation.type", "spring.sleuth.enabled")}
    assert set(SETTING_HINTS_KO) == set(eol.UNMOVED_KEYS["sleuth"])
    for key in eol.UNMOVED_KEYS["sleuth"]:
        f = finding("sleuth", outcome="replaced", left=[left("sleuth", "property", "a.yml", key)])
        assert "not moved: " in render_markdown(report(f), language="en")


def test_the_moved_sleuth_switch_says_it_turns_off_export_and_propagation_only():
    f = finding("sleuth", outcome="replaced", asis_keys=["spring.sleuth.enabled"],
                left=[left("sleuth", "property", "web/src/main/resources/application.yml",
                           "management.tracing.export.enabled")])
    r = report(f)
    assert eol.advisory_state(r, f) == "replaced"
    assert "spring.sleuth.enabled" in eol.ADVISED_ASIS_KEYS["sleuth"]
    ko = render_markdown(r, language="ko")
    assert ("값을 확인할 설정: `web/src/main/resources/application.yml`의 `management.tracing.export.enabled`. 자동 변환이 "
            "`spring.sleuth.enabled`를 이 키로 옮겼습니다. 이 키를 false로 두면 trace를 내보내고 다른 서비스로 전파하는 것만 "
            "꺼지고, 추적 자체는 켜진 채로 남습니다. Spring Boot 4.1에는 추적 전체를 한 번에 끄는 키가 없으니") in ko
    en = render_markdown(r, language="en")
    assert ("(check the value): moved from spring.sleuth.enabled: false switches off exporting and propagating traces "
            "only, the tracer stays on; Spring Boot 4.1 has no key that switches all tracing off") in en


def test_an_ignored_file_that_could_not_be_put_back_is_worded_in_both_languages():
    rows = [left("hystrix", "usage", "a/A.java", "hystrix.fallback-throwable")]
    f = finding("hystrix", left=rows)
    c = LibraryCompletion(library="hystrix", state="unconfirmed", why="ignored-file-changed", tries=1, before=rows,
                          after=rows)
    r = report(f, completions=[c], flags=["library-completion-unconfirmed"])
    r.success, r.build_passed = False, False
    ko = render_markdown(r, language="ko")
    assert "프로젝트의 .gitignore가 숨기는 파일이 바뀌었는데 그 파일을 원래대로 되돌리지 못했습니다" in ko
    assert "다시 빌드했는데 실패했습니다" not in ko
    en = render_markdown(r, language="en")
    assert ("unconfirmed (a try changed a file the project's ignore rules hide and it could not be put back "
            "(`ignored-file-changed`))") in en


# ---------------------------------------------------------------- reasons that mean nothing was tried
def test_an_unavailable_replacement_is_said_as_such_and_not_as_a_failed_try():
    ga = "org.springdoc:springdoc-openapi-starter-webmvc-ui"
    rows = [left("springfox", "usage", "svc-a/pom.xml", "springfox.openapi-annotations-dependency")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="not-finished", why=f"artifact-unavailable: {ga}", before=rows,
                          after=rows)
    r = report(f, completions=[c])
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert (f"빌드가 성공한 뒤 남은 부분은 자동으로 바꾸지 않았습니다. 대체할 라이브러리(`{ga}`)가 sbmig가 빌드에 쓰는 저장소에 "
            "없기 때문입니다. 이 라이브러리를 저장소에 올려 달라고 요청한 뒤 마이그레이션을 다시 실행해 주세요.") in lead
    assert "끝내지 못해서" not in lead
    en = render_markdown(r, language="en")
    assert f"| not replaced: the replacement {ga} is not in the repository sbmig builds from |" in en
    assert "did not succeed" not in en
    assert (f"- **springfox**: not-finished (nothing was tried: the replacement {ga} is not in the repository sbmig "
            "builds from; have it added there, then run the migration again); LLM tries: 0") in en


@pytest.mark.parametrize("state,why", [("skipped", "no-llm"), ("skipped", "llm-budget"), ("skipped", "max-llm-tries"),
                                       ("skipped", "scan-incomplete"), ("skipped", "disabled"),
                                       ("not-finished", "no-llm"), ("not-finished", "llm-budget")])
def test_no_reason_that_means_nothing_was_tried_reads_as_a_failed_try(state, why):
    rows = [left("hystrix", "usage", "a/A.java", "hystrix.fallback-throwable")]
    f = finding("hystrix", left=rows)
    r = report(f, completions=[LibraryCompletion(library="hystrix", state=state, why=why, before=rows, after=rows)],
               removed=["org.springframework.cloud:spring-cloud-starter-netflix-hystrix:2.2.10.RELEASE (advisory:hystrix)"])
    ko = render_markdown(r, language="ko")
    en = render_markdown(r, language="en")
    if why != "scan-incomplete":
        assert "빌드가 성공한 뒤 남은 부분은 자동으로 바꾸지 않았습니다" in _lead(ko, f.title_ko)
    assert "끝내지 못해서" not in ko and "did not succeed" not in en


IGNORED_LINE = ("end-of-life library completion: a/local.yml, b/big.bin could not be put back after a failed try: the "
                "project's ignore rules hide them and sbmig keeps no copy of ignored files above the shield's limits, "
                "so a/local.yml, b/big.bin still hold what the try wrote and no build confirmed the delivered tree; "
                "compare them with the original upload before using the result")


def test_the_ignored_file_case_names_the_files_and_no_commit():
    rows = [left("hystrix", "usage", "a/A.java", "hystrix.fallback-throwable")]
    f = finding("hystrix", left=rows)
    c = LibraryCompletion(library="hystrix", state="unconfirmed", why="ignored-file-changed", tries=1, before=rows,
                          after=rows)
    r = report(f, completions=[c], followups=[IGNORED_LINE], flags=["library-completion-unconfirmed"])
    r.success, r.build_passed = False, False
    ko = render_markdown(r, language="ko")
    checks = ko.split("## 확인해 주세요", 1)[1]
    first = next(x for x in checks.splitlines() if x.startswith("1. "))
    assert "프로젝트의 .gitignore가 숨기는 파일이 바뀌었는데" in first and "처음 올린 프로젝트의 파일과 비교해 주세요" in first
    assert "커밋" not in first
    assert "   - `a/local.yml`" in checks and "   - `b/big.bin`" in checks
    assert "end-of-life library completion:" not in ko
    from sbmig.report.i18n import tr_line
    ko_line = tr_line("ko", IGNORED_LINE)
    assert ko_line.startswith("빌드가 성공한 뒤 지원 종료 라이브러리의 남은 부분을 바꾸다가 자동 수정이 `a/local.yml`, "
                              "`b/big.bin` 파일을 바꿨는데 원래대로 되돌리지 못했습니다.")
    assert "커밋" not in ko_line


# ---------------------------------------------------------------- "applied" only when a final pom declares it
SPRINGFOX_BOOT = "io.springfox:springfox-boot-starter:3.0.0 (advisory:springfox)"
SPRINGDOC = "org.springdoc:springdoc-openapi-starter-webmvc-ui"


def test_a_declared_replacement_reads_applied():
    f = finding("springfox", outcome="replaced")
    r = report(f, removed=[SPRINGFOX_BOOT], added=[f"{SPRINGDOC}:3.2.1 (advisory:springfox)"])
    assert eol.replacement_declared(r, f) is True
    ko = render_markdown(r, language="ko")
    assert _lead(ko, f.title_ko).endswith("이번 전환에서 교체했습니다. 아래 「할 일」대로 동작을 확인해 주세요.")
    assert f"   - 교체한 라이브러리: `{SPRINGDOC}`" in ko
    en = render_markdown(r, language="en")
    assert "| replaced during the run |" in en
    from sbmig.report.handover import _from_here
    assert f"verify springfox → {SPRINGDOC} (replaced during the run)" in " ".join(_from_here(r.handover, r, None))


def test_a_replacement_no_pom_declares_is_never_called_applied(tmp_path, detectors):
    write(tmp_path, "web/pom.xml", "<project><dependencies></dependencies></project>")
    f = finding("springfox", outcome="replaced")
    applied = f"springfox → {SPRINGDOC} applied by the migration; {f.followup}"
    r = report(f, removed=[SPRINGFOX_BOOT], followups=[applied])
    eol.fit_followups(r, track(tmp_path))
    assert not any("applied by the migration" in m for m in r.manual_followups)
    assert eol.replacement_declared(r, f) is False
    ko = render_markdown(r, language="ko")
    assert f"대신할 라이브러리(`{SPRINGDOC}`)는 최종 pom에 없습니다" in _lead(ko, f.title_ko)
    assert f"   - 대체할 라이브러리: `{SPRINGDOC}`" in ko and "교체한 라이브러리" not in ko
    en = render_markdown(r, language="en")
    assert "applied by the migration" not in en and "(replaced during the run)" not in en
    assert "| removed during the run; the replacement is not declared in any final pom |" in en
    from sbmig.report.handover import _from_here
    lines = _from_here(r.handover, r, None)
    assert any(x.startswith(f"verify springfox: removed during the run, but {SPRINGDOC} is not declared in any final "
                            "pom") for x in lines)
    assert not any("(replaced during the run)" in x for x in lines)


def test_springfox_removed_with_nothing_serving_the_api_documentation():
    rows = [left("springfox", "usage", "pom.xml", "springfox.springdoc-ui-missing")]
    f = finding("springfox", left=rows)
    r = report(f, removed=[SPRINGFOX_BOOT])
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert lead.split("** ", 1)[1].startswith("이번 전환에서 옛 라이브러리는 지웠지만, 대신할 라이브러리는 아직 들어가지 "
                                              "않았습니다.")
    assert ("   - 남은 부분: `pom.xml`: Springfox는 지웠지만 지금은 API 문서를 제공하는 라이브러리가 없습니다. springdoc "
            f"스타터(`{SPRINGDOC}`, WebFlux 모듈은 `springdoc-openapi-starter-webflux-ui`)를 넣어 주세요") in ko
    en = render_markdown(r, language="en")
    assert "| removed during the run; the replacement is not declared in any final pom (see End-of-life libraries) |" in en
    assert "    - usage rule `springfox.springdoc-ui-missing` in `pom.xml`" in en


def test_springfox_removed_and_springdoc_not_in_the_repository():
    rows = [left("springfox", "usage", "pom.xml", "springfox.springdoc-ui-missing")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="not-finished", why=f"artifact-unavailable: {SPRINGDOC}",
                          before=rows, after=rows)
    r = report(f, completions=[c], removed=[SPRINGFOX_BOOT])
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert "대신할 라이브러리는 아직 들어가지 않았습니다." in lead
    assert f"대체할 라이브러리(`{SPRINGDOC}`)가 sbmig가 빌드에 쓰는 저장소에 없기 때문입니다" in lead
    en = render_markdown(r, language="en")
    assert f"nothing was tried: the replacement {SPRINGDOC} is not in the repository sbmig builds from" in en


# ---------------------------------------------------------------- what the run did decides the state words
def test_a_library_the_run_did_not_touch_reads_not_replaced():
    ga = SPRINGDOC
    rows = [left("springfox", "dependency", "pom.xml", "io.springfox:springfox-swagger2")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="not-finished", why=f"artifact-unavailable: {ga}", before=rows,
                          after=rows)
    r = report(f, completions=[c])                       # no Handover row: nothing of Springfox changed
    en = render_markdown(r, language="en")
    assert f"| not replaced: the replacement {ga} is not in the repository sbmig builds from |" in en
    assert "partly replaced" not in en
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert "이번 전환에서는 자동으로 바꾸지 않았습니다." in lead and "일부를 교체" not in lead
    assert lead.endswith("이 라이브러리를 저장소에 올려 달라고 요청한 뒤 마이그레이션을 다시 실행해 주세요.")
    assert "「남은 부분」을 바꾸고" not in lead
    assert f"   - 남은 부분: `pom.xml`의 의존성 `io.springfox:springfox-swagger2`" in ko


def test_a_library_finished_by_sbmig_itself_reads_replaced_and_names_the_step_for_the_operator():
    rows = [left("sleuth", "management", "api/pom.xml", SLEUTH_ZIPKIN)]
    f = finding("sleuth", outcome="replaced")
    c = LibraryCompletion(library="sleuth", state="finished", by=["sbmig:stale-management"], tries=0, before=rows)
    r = report(f, completions=[c], removed=[f"{SLEUTH_ZIPKIN}:3.1.10 (advisory:sleuth)"],
               added=["org.springframework.boot:spring-boot-micrometer-tracing-brave (advisory:sleuth)"])
    ko = render_markdown(r, language="ko")
    assert _lead(ko, f.title_ko).endswith("이번 전환에서 교체했습니다. 아래 「할 일」대로 동작을 확인해 주세요.")
    assert "stale-management" not in ko
    en = render_markdown(r, language="en")
    assert ("- **sleuth**: finished; by `sbmig:stale-management` (sbmig removed the old library's "
            "`<dependencyManagement>` entries that no pom declares and no build resolves any more; no LLM, "
            "confirmed by a build); LLM tries: 0") in en
    assert "  - nothing of the library is left" in en


def test_a_compound_why_is_worded_part_by_part():
    rows = [left("springfox", "import", "a/A.java", "springfox.documentation.")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="not-finished", tries=1, before=rows, after=rows,
                          why="nothing-to-change: internal helper; stale-management: build-failed")
    r = report(f, completions=[c], removed=[SPRINGFOX_BOOT])
    en = render_markdown(r, language="en")
    assert ("not-finished (the LLM found nothing to change: internal helper; removing the unused "
            "`<dependencyManagement>` entries was undone (build-failed))") in en
    assert "자동으로 고칠 곳을 찾지 못해서" in _lead(render_markdown(r, language="ko"), f.title_ko)
    c2 = LibraryCompletion(library="springfox", state="not-finished", before=rows, after=rows,
                           why=f"artifact-unavailable: {SPRINGDOC}; stale-management: no-improvement")
    assert eol.unavailable_artifact(c2) == SPRINGDOC


def test_a_held_management_entry_and_a_rejected_try_are_worded():
    zipkin = "org.springframework.cloud:spring-cloud-sleuth-zipkin"
    rows = [left("sleuth", "management", "pom.xml", zipkin)]
    f = finding("sleuth", left=rows)
    c = LibraryCompletion(library="sleuth", state="not-finished", tries=1, before=rows, after=rows,
                          why=f"held-entry-removed; held-management: {zipkin} via com.example:docs-starter:1.0")
    en = render_markdown(report(f, completions=[c]), language="en")
    assert ("a try removed a `<dependencyManagement>` entry that had to stay (it still pins a version Maven "
            "resolves, or the dependency tree could not be read completely), so it was rolled back "
            "(`held-entry-removed`)") in en
    assert (f"the `<dependencyManagement>` entry {zipkin} stays: no pom declares it, but it still arrives through "
            "com.example:docs-starter:1.0 and pins the version Maven resolves; replace or exclude what brings it") in en


def test_an_unchecked_management_entry_is_worded_in_both_languages():
    zipkin = "org.springframework.cloud:spring-cloud-sleuth-zipkin"
    rows = [left("sleuth", "management", "pom.xml", zipkin)]
    f = finding("sleuth", left=rows)
    c = LibraryCompletion(library="sleuth", state="not-finished", tries=1, before=rows, after=rows,
                          why=f"held-entry-removed; unchecked-management: {zipkin}")
    en = render_markdown(report(f, completions=[c]), language="en")
    assert (f"the `<dependencyManagement>` entry {zipkin} stays: no pom declares it, but the dependency tree could "
            "not be read completely, so sbmig could not tell whether something still brings the library; if nothing "
            "does, the entry can be removed by hand") in en
    # 운영자용 절을 한국어로 만들 때 같은 말이 쓰인다
    from sbmig.report.markdown import completion_lines
    ko = "\n".join(completion_lines(report(f, completions=[c]), "ko"))
    assert (f"`<dependencyManagement>` 항목({zipkin})은 남겼습니다. 선언한 pom은 없지만 의존성 트리를 끝까지 읽지 못해, "
            "다른 의존성이 아직 이 라이브러리를 가져오는지 sbmig가 확인하지 못했습니다. 가져오는 것이 없으면 이 항목은 직접 "
            "지워도 됩니다") in ko


# ---------------------------------------------------------------- management entries sbmig kept on purpose
VIA = "com.example:docs-starter:2.0.9"
HELD = f"held-management: io.springfox:springfox-core via {VIA}"


def test_a_held_entry_alone_is_never_called_something_to_change():
    rows = [left("springfox", "management", "pom.xml", "io.springfox:springfox-core")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="partly", why=HELD, by=["sbmig:stale-management"],
                          before=rows, after=rows)
    r = report(f, completions=[c], removed=[SPRINGFOX_BOOT], added=[f"{SPRINGDOC}:3.2.1 (advisory:springfox)"])
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert "「남은 부분」" not in lead and "바꾸고" not in lead
    assert "   - 남은 부분:" not in ko
    assert ("   - 버전을 정하는 관리 항목: `pom.xml`의 `<dependencyManagement>` 항목 `io.springfox:springfox-core`. 이 "
            f"라이브러리를 선언하는 pom은 없지만 의존성(`{VIA}`)이 여전히 가져오고, 이 항목이 그 버전을 정합니다. 교체를 "
            f"마치려면 의존성(`{VIA}`)을 바꾸거나 거기서 이 라이브러리를 제외해 주세요. 항목만 지우면 실제로 쓰이는 버전이 바뀝니다.") in ko
    en = render_markdown(r, language="en")
    assert ("the `<dependencyManagement>` entry io.springfox:springfox-core stays: no pom declares it, but it still "
            f"arrives through {VIA}") in en


def test_a_held_entry_beside_an_ordinary_leftover():
    rows = [left("springfox", "management", "pom.xml", "io.springfox:springfox-core"),
            left("springfox", "dependency", "p/pom.xml", "io.springfox:springfox-spring-web")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="partly", why=HELD, before=rows, after=rows, by=["llm"])
    r = report(f, completions=[c], removed=[SPRINGFOX_BOOT], added=[f"{SPRINGDOC}:3.2.1 (advisory:springfox)"])
    ko = render_markdown(r, language="ko")
    assert "아래 「남은 부분」을 바꾸고 「할 일」을 확인해 주세요." in _lead(ko, f.title_ko)
    assert "   - 남은 부분: `p/pom.xml`의 의존성 `io.springfox:springfox-spring-web`\n" in ko
    assert "   - 버전을 정하는 관리 항목: `pom.xml`의 `<dependencyManagement>` 항목 `io.springfox:springfox-core`." in ko


def test_a_removed_held_entry_reads_true_as_the_first_reason():
    rows = [left("springfox", "management", "pom.xml", "io.springfox:springfox-core")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="not-finished", why=f"held-entry-removed; {HELD}", tries=1,
                          before=rows, after=rows)
    r = report(f, completions=[c], removed=[SPRINGFOX_BOOT], added=[f"{SPRINGDOC}:3.2.1 (advisory:springfox)"])
    lead = _lead(render_markdown(r, language="ko"), f.title_ko)
    assert ("끝내지 못해서(자동 수정이 아직 버전을 정하는 `<dependencyManagement>` 항목을 지워서 그 변경을 되돌렸습니다)"
            in lead)


def test_without_held_pieces_a_management_row_is_an_ordinary_leftover():
    rows = [left("sleuth", "management", "api/pom.xml", SLEUTH_ZIPKIN)]
    f = finding("sleuth", left=rows)
    c = LibraryCompletion(library="sleuth", state="partly", by=["llm"], before=rows, after=rows)
    ko = render_markdown(report(f, completions=[c], removed=[f"{SLEUTH_ZIPKIN}:3.1.10 (advisory:sleuth)"]),
                         language="ko")
    assert f"   - 남은 부분: `api/pom.xml`의 `<dependencyManagement>` 항목 `{SLEUTH_ZIPKIN}`" in ko
    assert "버전을 정하는 관리 항목" not in ko


# ---------------------------------------------------------------- management entries left because the tree was not read
UNCHECKED = "unchecked-management: io.springfox:springfox-core; unchecked-management: io.springfox:springfox-spi"
UNCHECKED_LINE = ("   - 확인하지 못한 관리 항목: `pom.xml`의 `<dependencyManagement>` 항목 `io.springfox:springfox-core`; "
                  "`pom.xml`의 `<dependencyManagement>` 항목 `io.springfox:springfox-spi`. 의존성 트리를 끝까지 읽지 "
                  "못해서, 다른 라이브러리가 이 라이브러리를 가져오는지 알 수 없어 남겨 두었습니다. 가져오는 라이브러리가 "
                  "없으면 이 항목은 지워도 됩니다. 가져오는 라이브러리가 있으면 이 항목이 그 버전을 정하므로, 그 "
                  "라이브러리를 먼저 바꾸거나 거기서 이 라이브러리를 제외해 주세요.")


def test_unchecked_entries_alone_get_their_own_line_and_no_change_sentence():
    rows = [left("springfox", "management", "pom.xml", "io.springfox:springfox-core"),
            left("springfox", "management", "pom.xml", "io.springfox:springfox-spi")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="partly", why=UNCHECKED, by=["llm"], before=rows, after=rows)
    r = report(f, completions=[c], removed=[SPRINGFOX_BOOT], added=[f"{SPRINGDOC}:3.2.1 (advisory:springfox)"])
    ko = render_markdown(r, language="ko")
    lead = _lead(ko, f.title_ko)
    assert "「남은 부분」" not in lead and "바꾸고" not in lead
    assert "   - 남은 부분:" not in ko
    assert UNCHECKED_LINE in ko
    assert eol.why_pieces(c) == []


def test_unchecked_entries_beside_an_ordinary_leftover_and_a_held_entry():
    rows = [left("springfox", "management", "pom.xml", "io.springfox:springfox-core"),
            left("springfox", "management", "pom.xml", "io.springfox:springfox-spi"),
            left("springfox", "management", "pom.xml", "io.springfox:springfox-schema"),
            left("springfox", "dependency", "p/pom.xml", "io.springfox:springfox-spring-web")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="partly", by=["llm"], before=rows, after=rows,
                          why=f"{UNCHECKED}; held-management: io.springfox:springfox-schema via {VIA}")
    r = report(f, completions=[c], removed=[SPRINGFOX_BOOT], added=[f"{SPRINGDOC}:3.2.1 (advisory:springfox)"])
    ko = render_markdown(r, language="ko")
    assert "아래 「남은 부분」을 바꾸고 「할 일」을 확인해 주세요." in _lead(ko, f.title_ko)
    assert "   - 남은 부분: `p/pom.xml`의 의존성 `io.springfox:springfox-spring-web`\n" in ko
    assert UNCHECKED_LINE in ko
    assert "   - 버전을 정하는 관리 항목: `pom.xml`의 `<dependencyManagement>` 항목 `io.springfox:springfox-schema`." in ko


def test_without_unchecked_pieces_nothing_changes():
    rows = [left("springfox", "management", "pom.xml", "io.springfox:springfox-core")]
    f = finding("springfox", left=rows)
    c = LibraryCompletion(library="springfox", state="partly", by=["llm"], before=rows, after=rows)
    ko = render_markdown(report(f, completions=[c], removed=[SPRINGFOX_BOOT]), language="ko")
    assert "확인하지 못한 관리 항목" not in ko
    assert "   - 남은 부분: `pom.xml`의 `<dependencyManagement>` 항목 `io.springfox:springfox-core`" in ko
