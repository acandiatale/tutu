"""report.language (en | ko): Korean report.md, English unchanged, report.json language-independent, table drift."""
from __future__ import annotations

import ast
import json
import re
import string
from pathlib import Path

from sbmig.analyze.framework import no_fix_loop_followup
from sbmig.build.pomless import handover_line
from sbmig.core.models import BlockedItem, BlockReason, BuildError, ErrorKind, Phase
from sbmig.core.workspace import Workspace
from sbmig.report import build_handover, render_markdown, write_report
from sbmig.report import handover as handover_mod
from sbmig.report import inventory as inventory_mod
from sbmig.report import markdown as markdown_mod
from sbmig.report.i18n import PATTERNS, STRINGS, normalize, tr, tr_line

from .test_blocked_report import blocked_items
from .test_handover import EFFECTIVE, as_is_profile, final_tree, make_report
from .test_merge_conflicts import DIFFERING, IDENTICAL
from .test_properties_handover import inventory
from .test_report import sample_report

KO = STRINGS["ko"]
EN_HEADINGS = ("# Migration report — ", "## Handover — what we replaced, what is yours", "## Error list",
               "## Manual follow-ups", "## Flags",
               "### Versions replaced", "### Libraries needing your attention", "### From here on, your team",
               "### Properties to set before running", "| Run id |", "**Merge conflicts**")
GUIDE_HEADINGS = ("# 마이그레이션 보고서 — ", "## 전환 내용", "### 의존성 버전", "## 확인해 주세요", "## 해결하지 못한 오류",
                  "## 진행하지 않은 항목", "## 실행 전에 설정할 프로퍼티", "| 실행 ID |", "**모듈 병합에서 겹친 파일**",
                  "## 참고")


def _full_report(tmp_path, cfg):
    """Handover with versions, advisories, merge conflicts, properties, blocked, unresolved and flags."""
    blocked = BlockedItem(id="b1", reason=BlockReason.EXTERNAL_JAVAX_API, phase=Phase.SPRING, cluster_id="c")
    report = make_report(blocked=[blocked], flags=["test-compile-skipped", "rewrite-parse-problems"],
                         unresolved=[BuildError(kind=ErrorKind.COMPILE, message="cannot find symbol",
                                                file="src/A.java", line=3, symbol="class Foo")],
                         merge_conflicts=[DIFFERING, IDENTICAL], properties=inventory(), success=False)
    report.handover = build_handover(as_is_profile(), final_tree(tmp_path), report, effective=EFFECTIVE, cfg=cfg)
    return report


def test_korean_headings_replace_english(tmp_path, cfg):
    # v2.1z-as: `ko` renders the guide (sbmig/report/guide_ko.py); the English report keeps its diagnostic layout
    report = _full_report(tmp_path, cfg)
    ko = render_markdown(report, language="ko")
    en = render_markdown(report)
    for e in EN_HEADINGS:
        assert e in en, e
        assert e not in ko, e
    for k in GUIDE_HEADINGS:
        assert k in ko, k
    for gone in ("## 인수인계", "## 에러 목록", "## 수동 후속 조치", "## 플래그", "### 이후 담당 팀이 할 일"):
        assert gone not in ko, gone
    assert "❌ 빌드 실패" in ko and "NOT BUILDING" not in ko
    assert "| 항목 | 변경 전 | 변경 후 | 비고 |" in ko and "새 부모 pom에 버전이 없어 기존 버전을 유지" in ko
    assert "| 키 | 변경 전 설정 위치 | 참조 위치 | 기록한 값 | 설정 방법 |" in ko
    # Handover data lines (English in report.json) are rendered in Korean …
    assert "**진행하지 않은 항목 1건**" in ko and "1 cluster(s) blocked" not in ko
    assert "**기존 버전을 유지한 의존성** — `org.apache.commons:commons-lang3`" in ko
    assert "중복 파일 1개를 하나로 합쳤습니다" in ko and "kept the copy from" not in ko
    # … identifiers, free-text follow-ups and compiler messages stay English
    assert "- 플래그 `test-compile-skipped`: 메인 코드는 빌드되지만" in ko
    assert "web.xml not migrated" in ko and "| `src/A.java` | 3 | cannot find symbol |" in ko


def test_blocked_not_building_in_korean():
    r = sample_report()
    r.blocked = blocked_items()
    ko = render_markdown(r, language="ko")
    assert "## 진행하지 않은 항목" in ko and "## Blocked" not in ko and "## 차단됨" not in ko
    assert "| **차단됨** |" not in ko                       # the head table holds six rows only
    assert "| 구분 | 아티팩트 / 클래스 | 필요한 타입 → 실제 타입 | 파일 | 수정 횟수 | 조치 방법 |" in ko
    assert "(클래스 `com.company.legacy.web.LegacyRequestHelper`)" in ko
    assert "<details><summary><code>blk-1</code> 관련 오류 1건</summary>" in ko
    # no error list was kept: the last build's unresolved errors are listed by file
    sec = ko.split("## 해결하지 못한 오류 — 5건", 1)[1].split("\n## ", 1)[0]
    assert "| `src/A.java` | 3 | cannot find symbol |" in sec and "| `core` | - | weird |" in sec
    assert "| 시작 / 종료 |" in ko and "(2분 05초)" in ko and "핸들러" not in ko
    assert "- plan: plan note" in ko and "- spring: spring note" in ko
    assert "Blocked —" not in ko and "item(s)" not in ko and "error(s)" not in ko


def test_success_in_korean():
    ok = render_markdown(sample_report(success=True).model_copy(update={"timings_s": {}}), language="ko")
    assert "✅ 빌드 성공" in ok and "## 해결하지 못한 오류" not in ok and "지식 베이스" not in ok
    assert "BUILD SUCCESS" not in ok and "## 전환 내용" not in ok


def test_english_default_is_unchanged(tmp_path, cfg):
    for r in (sample_report(), sample_report(success=True), _full_report(tmp_path, cfg)):
        en = render_markdown(r)
        assert render_markdown(r, language="en") == en
        assert render_markdown(r, language="fr") == en and render_markdown(r, language=None) == en  # type: ignore[arg-type]
    assert normalize("KO") == "ko" and normalize("") == "en" and normalize(None) == "en"


def test_writer_uses_cfg_language_and_json_is_language_independent(tmp_path, cfg):
    assert cfg.report.language == "en"
    ko_cfg = cfg.model_copy(update={"report": cfg.report.model_copy(update={"language": "ko"})})
    out: dict[str, tuple[str, str]] = {}
    base = sample_report()                                              # one instance: its timestamps are fixed
    for name, c in (("en", cfg), ("ko", ko_cfg), ("none", None)):
        rep = base.model_copy(deep=True)
        ws = Workspace(tmp_path / "p", tmp_path / "run", "run-1")      # same run dir → same report_* outputs
        paths = write_report(rep, ws, c)
        out[name] = (Path(paths["report_md"]).read_text(encoding="utf-8"),
                     Path(paths["report_json"]).read_text(encoding="utf-8"))
    assert out["ko"][0].startswith("# 마이그레이션 보고서 — demo")
    assert out["en"][0].startswith("# Migration report — demo") and out["none"][0] == out["en"][0]
    assert out["en"][1] == out["ko"][1] == out["none"][1]
    assert json.loads(out["ko"][1])["project_name"] == "demo"
    ws = Workspace(tmp_path / "p2", tmp_path / "run2", "run-2")
    assert Path(write_report(sample_report(), ws, cfg, language="ko")["report_md"]).read_text(
        encoding="utf-8").startswith("# 마이그레이션 보고서")


def test_company_example_config_selects_korean():
    from sbmig.core.config import load_config

    root = Path(__file__).resolve().parents[2]
    c = load_config(root / "config" / "artifacts.example.yml", repo_root=root)
    assert c.report.language == "ko"
    from sbmig.core.config import ReportConfig
    assert ReportConfig().language == "en"


# ---------------------------------------------------------------- table drift
def _tr_literals(path: Path) -> set[str]:
    """Every string literal passed as the text argument of `tr(lang, "…")` in a module."""
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr"
                and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)):
            out.add(node.args[1].value)
    return out


def _used_keys() -> set[str]:
    used = _tr_literals(Path(markdown_mod.__file__))
    used |= set(markdown_mod.FLAG_HELP.values()) | set(markdown_mod.FLAG_PREFIX_HELP.values())
    used |= set(markdown_mod.FLAG_HELP_NOT_BUILT.values())             # the same flags in a failed run
    used.add(markdown_mod.STRUTS1_REGISTRATION_HELP)                    # v2.1z-ee: struts1-project by registration
    used.add(markdown_mod.NORMALIZED_DIFFERS_HELP)                      # v2.1z-fb: a move kept with differences
    used.add(markdown_mod.NOT_NORMALIZED_STOPPED_HELP)                  # v2.1z-fc: a move put back, the run stopped
    used |= {markdown_mod.BLOCKED_TITLE, markdown_mod.HANDOVER_TITLE, markdown_mod.PROPERTIES_TITLE,
             markdown_mod.JAVAX_JARS_TITLE, markdown_mod.REVIEW_TITLE, markdown_mod.ERROR_LIST_TITLE,
             markdown_mod.FIXES_TITLE, markdown_mod.SEEN_FIX_TITLE, markdown_mod.BUNDLED_TITLE}
    used |= set(markdown_mod.SEEN_TITLES.values())                      # v2.1 error list group headings
    used |= {v for k, v in vars(handover_mod).items() if k.startswith("REASON_")}       # VersionChange.reason
    used |= set(handover_mod.PROPERTY_COLUMNS)
    used |= _tr_literals(Path(inventory_mod.__file__))                    # inventory.md (`sbmig inventory`)
    return used


def test_korean_table_matches_the_strings_the_modules_use():
    used = _used_keys()
    assert len(used) > 80
    missing = sorted(used - set(KO))
    stale = sorted(set(KO) - used)
    assert not missing, f"no Korean translation for: {missing}"
    assert not stale, f"Korean table keys no module uses: {stale}"


def test_korean_values_non_empty_and_same_placeholders():
    def fields(s: str) -> set[str]:
        return {f for _, f, _, _ in string.Formatter().parse(s) if f}

    for en, ko in KO.items():
        assert ko.strip(), en
        assert fields(en) == fields(ko), en
    assert tr("ko", "{n} item(s) — ", n=2) == "2건 — " and tr("en", "{n} item(s) — ", n=2) == "2 item(s) — "
    assert tr("ko", "not in the table") == "not in the table"


def _reactor_lines(root: Path) -> list[str]:
    """v2.1k lines from the real code: every `reactor_followups` sentence and the blocked suggestion."""
    from sbmig.analyze.aggregator import dedupe_reactor, reactor_duplicates, reactor_followups
    from sbmig.analyze.analyzer import PathView
    from sbmig.loop.blocked_registry import reactor_duplicate_suggestion

    def pom(aid: str, mods: tuple[str, ...] = (), profiles: str = "") -> str:
        m = "<modules>" + "".join(f"<module>{x}</module>" for x in mods) + "</modules>" if mods else ""
        return (f'<project xmlns="http://maven.apache.org/POM/4.0.0"><artifactId>{aid}</artifactId>'
                f"<packaging>pom</packaging>{m}{profiles}</project>")

    def prof(pid: str, mod: str, default: bool) -> str:
        act = "<activation><activeByDefault>true</activeByDefault></activation>" if default else ""
        return f"<profiles><profile><id>{pid}</id>{act}<modules><module>{mod}</module></modules></profile></profiles>"

    trees = {
        "company": {"pom.xml": pom("r", ("APP", "DEV")), "APP/pom.xml": pom("app", ("../DEV",)), "DEV/pom.xml": pom("d")},
        "nested": {"pom.xml": pom("r", ("A", "B")), "A/pom.xml": pom("a", ("../LIB",)),
                   "B/pom.xml": pom("b", ("../LIB",)), "LIB/pom.xml": pom("l")},
        "repeat": {"pom.xml": pom("r", ("APP",)), "APP/pom.xml": pom("app", ("./X", "./X")), "APP/X/pom.xml": pom("x")},
        "left": {"pom.xml": pom("r", ("DEV",), prof("all", "./DEV", True)), "DEV/pom.xml": pom("d")},
        "inactive": {"pom.xml": pom("r", ("APP", "DEV")), "APP/pom.xml": pom("app", profiles=prof("full", "../DEV", False)),
                     "DEV/pom.xml": pom("d")},
    }
    out: list[str] = []
    for name, files in trees.items():
        for rel, text in files.items():
            (root / name / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / name / rel).write_text(text, encoding="utf-8")
        ws = PathView(root / name)
        dups = reactor_duplicates(ws)
        dedupe_reactor(ws, duplicates=dups)
        out += reactor_followups(dups)
    assert len(out) == 5, out
    err = BuildError(kind=ErrorKind.UNKNOWN, message="Project 'g:a:1.0' is duplicated in the reactor @")
    out.append(reactor_duplicate_suggestion(BlockedItem(id="b", reason=BlockReason.REACTOR_DUPLICATE,
                                                        phase=Phase.VERIFY, cluster_id="c", errors=[err])))
    return out


def handover_lines(tmp_path, cfg) -> list[str]:
    """Real English lines from the code: one or more per `PATTERNS` entry (also used by the sample renderer)."""
    lines: list[str] = []
    report = _full_report(tmp_path, cfg)
    lines += report.handover.from_here + report.handover.merge_conflicts
    # carried-over summary + cap line
    prof = as_is_profile()
    from sbmig.core.models import GAV
    extra = [GAV(group_id="org.lib", artifact_id=f"lib{i}") for i in range(7)]
    prof.poms[0].dependencies += extra
    eff = {**EFFECTIVE, "managed": {**EFFECTIVE["managed"], **{g.key: f"1.{i}" for i, g in enumerate(extra)}}}
    view = final_tree(tmp_path / "cap")
    comp = view.root / "module/comp-jar/pom.xml"
    comp.write_text(comp.read_text().replace("</dependencies>", "".join(
        f"<dependency><groupId>org.lib</groupId><artifactId>lib{i}</artifactId><version>1.{i}</version>"
        "</dependency>" for i in range(7)) + "</dependencies>"))
    lines += build_handover(prof, view, make_report(manual_followups=[f"follow-up {i}" for i in range(40)]),
                            effective=eff, cfg=cfg).from_here
    # no placeholders written, LLM-rewritten files, missing effective pom, no profile
    fs = [f.model_copy(update={"llm_fixed_files": ["src/main/java/com/x/A.java"]}) if f.advisory_id == "hystrix"
          else f for f in make_report().advisories]
    rep2 = make_report(properties=inventory(placeholders=False), advisories=fs)
    h2 = build_handover(as_is_profile(), final_tree(tmp_path / "np"), rep2, effective=None, cfg=cfg)
    lines += h2.from_here + h2.notes
    lines += build_handover(None, None, make_report()).notes
    # X1b: javax API jars — the pointer (no orchestrator follow-up) and the follow-up itself (pointer suppressed)
    from sbmig.core.models import JavaxApiJar
    jars = [JavaxApiJar(artifact=GAV.parse("javax.persistence:javax.persistence-api:2.2"),
                        via=GAV.parse("org.qlrm:qlrm:2.1.1"))]
    lines += build_handover(as_is_profile(), final_tree(tmp_path / "jx"),
                            make_report(javax_api_jars=jars, manual_followups=[]), effective=EFFECTIVE,
                            cfg=cfg).from_here
    fu = ("1 javax API jar(s) still on the classpath after the migration (see the report section) — the libraries "
          "that drag them in need Jakarta builds: `org.qlrm:qlrm:2.1.1`")
    h3 = build_handover(as_is_profile(), final_tree(tmp_path / "jx2"),
                        make_report(javax_api_jars=jars, manual_followups=[fu]), effective=EFFECTIVE,
                        cfg=cfg).from_here
    assert not any("see that section" in x for x in h3)
    lines += h3
    # v2.1z-ex: jar files removed after the final build
    from .test_removed_jars_report import LINES as jar_lines
    lines += jar_lines
    # v2 structure review: script changed files / critical not fixed / warnings / the cap line
    from .test_review_report import review_report
    lines += handover_mod.review_followups(review_report(script="ok"))
    lines += handover_mod.review_followups(review_report(script="error", warnings=12))
    # v2.1d: the operator checks pointer (first "from here on" line)
    from sbmig.core.models import DependencyChange, OperatorCheck
    chk = OperatorCheck(change=DependencyChange(path="pom.xml", key="org.sitemesh:sitemesh", before="2.4.2",
                                                after="3.2.1", kind="major"))
    h4 = build_handover(as_is_profile(), final_tree(tmp_path / "oc"), make_report(operator_checks=[chk]),
                        effective=EFFECTIVE, cfg=cfg).from_here
    assert h4[0] == handover_mod.operator_checks_item(1)
    lines += h4
    # v2.1h: JSPs left with javax references — the rename on (files it could not rewrite) and off
    jsp_prof = as_is_profile()
    jsp_prof.source.jsp_javax_files = 2
    off = cfg.model_copy(deep=True)
    off.layout.jsp_jakarta_rename = False
    # v2.1z-ck: a run whose final build did not pass gets the sentence without "the build passes"
    from sbmig.core.models import BuildResult
    for c in (cfg, off):
        for built in (True, False):
            fb = BuildResult(ok=built, goal="clean package", command=["mvn"], exit_code=0 if built else 1,
                             duration_s=1.0, log_path="")
            # the outcome is read by the reports' one rule (build_passed), as a finished run stores it
            rep = make_report(profile=jsp_prof, final_build=fb, success=built, build_passed=built)
            lines += build_handover(as_is_profile(), final_tree(tmp_path / f"jsp{len(lines)}"), rep,
                                    effective=EFFECTIVE, cfg=c).from_here
    # v2.1z-ck: the orchestrator's follow-ups for files OpenRewrite could not read (reduced run) and for literal
    # versions the recipes left (Orchestrator._report_parse_problems / _report_unresolved_versions)
    lines.append("OpenRewrite could not read 2 source file(s) (src/main/java/com/x/A.java, src/main/java/com/x/B.java): "
                 "the JDK 21 / Jakarta recipes skipped them, so they are not converted — check and convert them by hand")
    lines.append("OpenRewrite could not read some source files (their names are in the rewrite log "
                 "`logs/003-rewrite-transform.rewrite.log`): the JDK 21 / Jakarta recipes skipped them, so they are "
                 "not converted — check and convert them by hand")
    lines.append("the recipe run could not download Maven metadata (proxy / rate limit): literal versions `4.0.x` "
                 "remain in pom.xml, app/pom.xml — re-run sbmig later or set the versions by hand")

    # v2.1k: reactor duplicate follow-ups (orchestrator → manual_followups) and the reactor_duplicate suggestion
    lines += _reactor_lines(tmp_path / "rx")
    # v2.1r: the file_lock suggestion
    from sbmig.loop.blocked_registry import FILE_LOCK_SUGGESTION, compose_suggestion
    lines.append(FILE_LOCK_SUGGESTION)
    # v2.1y: the needs_owner suggestions — a sibling of a declined case, and the fallback without the LLM's sentence
    from sbmig.core.models import BlockedItem, BlockReason, Phase
    from sbmig.loop.fixloop import NEEDS_OWNER_KO
    lines.append(f"same cause as 70cf5d17c7: iBATIS 2 has no Spring 7 support — {NEEDS_OWNER_KO}")
    lines.append(compose_suggestion(BlockedItem(id="b", reason=BlockReason.NEEDS_OWNER, phase=Phase.VERIFY,
                                                cluster_id="c")))

    # v2.1z-e: the jakarta build search record / the unmatched owner class on a blocked item (fixloop._jakarta_evidence)
    from sbmig.build.jakarta_discovery import JakartaBuild, JakartaDiscovery
    from sbmig.loop.fixloop import JAKARTA_SEARCH_PREFIX, UNMAPPED_PREFIX
    jd = JakartaDiscovery(key="com.example.grid8:grid8", current="1.0.6",
                          searched=["same coordinates: 3 release(s) newer than 1.0.6 checked, none jakarta",
                                    "Nexus search name=*grid*: no other artifact with that stem"],
                          probed=["grid8-jakarta", "com.example.grid9:grid9"])
    lines.append(f"{JAKARTA_SEARCH_PREFIX} {jd.key}: {jd.searched_text()} — none verified")
    jd.builds.append(JakartaBuild("com.example.grid8", "grid8", "2.0.5-jakarta", source="same", verified=True,
                                  how="version qualifier", major_change=True))
    lines.append(f"{JAKARTA_SEARCH_PREFIX} {jd.key}: {jd.searched_text()} — verified build(s): "
                 + ", ".join(b.coordinates for b in jd.verified))
    lines.append(f"{JAKARTA_SEARCH_PREFIX} {jd.key}: no repository lookup (libraries.lookup off or unreachable)")
    lines.append(f"{UNMAPPED_PREFIX} com.vendor.grid.GridExporter could not be matched to a dependency (classpath, package "
                 f"tokens, local jars) — run mvn dependency:tree in the module and look the library's jakarta build up in Nexus")
    # v2.1z-cq: the version tidy could not put poms back (the orchestrator's UNCONFIRMED_LINE, both forms)
    lines.append("version tidy: pom.xml could not be put back after a failed rebuild, so no build confirmed the "
                 "delivered tree; take it from commit 3f2a9c1b7d40 (the tree of the last passed build) before using "
                 "the result")
    lines.append("version tidy: svc-a/pom.xml, svc-b/pom.xml could not be put back after a failed rebuild, so no "
                 "build confirmed the delivered tree; take them from commit 3f2a9c1b7d40 (the tree of the last passed "
                 "build) before using the result")
    # the versions the conversion wrote, asked once (sbmig.report.eol.version_confirm_line)
    lines.append("confirm the versions the conversion wrote (not managed by the Spring Boot BOM): "
                 "org.springdoc:springdoc-openapi-starter-webmvc-ui 3.2.1 in web/pom.xml, "
                 "io.swagger.core.v3:swagger-annotations-jakarta 2.2.56 in web/pom.xml")
    # an ignored file a fix try changed or deleted and that could not be put back (both forms)
    from sbmig.core.workspace import unrestorable_note
    lines.append(unrestorable_note("config/application-local.yml", False))
    lines.append(unrestorable_note("data/big.bin", True))
    # v2.1z-cs: the completion changed an ignored file it could not put back (one file, two files)
    lines.append("end-of-life library completion: config/application-local.yml could not be put back after a failed "
                 "try: the project's ignore rules hide it and sbmig keeps no copy of ignored files above the shield's "
                 "limits, so config/application-local.yml still holds what the try wrote and no build confirmed the "
                 "delivered tree; compare it with the original upload before using the result")
    # v2.1z-cs: the end-of-life library completion could not put its files back (both forms)
    lines.append("end-of-life library completion: api/src/main/java/a/Svc.java could not be put back after a failed "
                 "try, so no build confirmed the delivered tree; take it from commit 3f2a9c1b7d40 (the tree of the "
                 "last passed build) before using the result")
    lines.append("end-of-life library completion: the project could not be put back after a failed try, so no build "
                 "confirmed the delivered tree; take it from commit 3f2a9c1b7d40 (the tree of the last passed build) "
                 "before using the result")
    # v2.1z-c: the hollow-reactor first line (with / without unresolved ${…} directories) and the soft line
    from sbmig.analyze.hollow import HollowResult, hollow_followup, outside_followup
    hr = HollowResult(outside={"java": 120, "jsp": 35, "web": 25},
                      outside_by_dir={"DEV": {"java": 120, "jsp": 35}, "STATIC": {"web": 25}}, war=True)
    lines.append(hollow_followup(hr))
    hr.unresolved = ["${DIR_xxxWEB}", "${DIR_xxxJAR}"]
    lines.append(hollow_followup(hr))
    lines.append(outside_followup(HollowResult(inside={"java": 1, "jsp": 0, "web": 0},
                                               outside={"java": 3, "jsp": 0, "web": 0},
                                               outside_by_dir={"old": {"java": 3}})))

    # v2.1z-d: the ADF first line under both policies and the traces note
    from sbmig.analyze.adf import AdfInventory, adf_followup, traces_followup
    adf_inv = AdfInventory(entities=12, view_objects=20, app_modules=2, pages=34, task_flows=5, java_total=1546, java_adf=900,
                           tables=[f"T{i}" for i in range(11)])
    adf_inv.families = {"bc4j": ["m/Emp.xml"], "java": ["m/EmpImpl.java"], "model": [], "faces": []}
    adf = adf_inv.summary()
    lines.append(adf_followup(adf))
    lines.append(adf_followup(adf, "continue"))
    adf_inv.families = {"bc4j": [], "java": [], "model": [], "faces": ["p/main.jspx"]}
    lines.append(traces_followup(adf_inv.summary()))

    # v2.1z-cz: the Struts 1 first line under both policies and the traces note
    from sbmig.analyze import struts1 as s1
    s1_inv = s1.Struts1Inventory(java_total=40, java_struts=31, action_classes=18, form_classes=9, jsp_total=60,
                                 jsp_struts=44, config_files=2, action_mappings=25, form_beans=11)
    s1_inv.families = {"code": ["src/a/ListAction.java"], "wiring": ["WEB-INF/web.xml"], "build": ["pom.xml: s:s:1"]}
    lines.append(s1.project_followup(s1_inv.summary()))
    lines.append(s1.project_followup(s1_inv.summary(), "continue"))
    s1_inv.families = {"code": [], "wiring": ["WEB-INF/struts-config.xml"], "build": ["lib/struts.jar"]}
    lines.append(s1.traces_followup(s1_inv.summary()))
    s1_inv.families = {"code": [], "wiring": [], "build": ["pom.xml: org.apache.struts:struts-core:1.3.10"]}
    s1_inv.test_files = ["src/test/java/a/LegacyTest.java"]
    lines.append(s1.traces_followup(s1_inv.summary()))
    s1_inv.incomplete, s1_inv.error = ["descriptors"], "descriptors: OSError: name too long (WEB-INF/web.xml)"
    s1_inv.unread = ["WEB-INF/web.xml"]
    lines.append(s1.incomplete_followup(s1_inv.summary()))
    # v2.1z-ee: a project by its registered servlet and action mappings, no code of its own on Struts 1
    s1_reg = s1.Struts1Inventory(java_total=176, jsp_total=93, config_files=30, action_mappings=162, form_beans=30,
                                 linked_mappings=150, servlets=["WEB-INF/web.xml: org.apache.struts.action.ActionServlet"])
    s1_reg.families = {"code": [], "wiring": ["WEB-INF/web.xml"], "build": []}
    lines.append(s1.project_followup(s1_reg.summary()))
    lines.append(s1.project_followup(s1_reg.summary(), "continue"))

    # the framework floor: the abort reason, the refusal first line (with and without a "more" tail) and the
    # not-judged line
    from sbmig.analyze import framework_floor as ffl
    fl_items = [ffl.FloorItem("com.example.fw:example-fw-core", "1.0.0", "direct", "web/pom.xml"),
                ffl.FloorItem("com.example.fw:example-fw-core", "1.0.0", "parent", "batch/pom.xml")]
    fl = ffl.judge(fl_items, "2", "analysis")
    lines.append(ffl.abort_reason(fl, "Example"))
    lines.append(ffl.refusal_followup(fl, "Example"))
    fl_many = ffl.judge([ffl.FloorItem("com.example.fw:example-fw-core", "1.0.0", "direct", f"m{i}/pom.xml")
                         for i in range(7)], "2", "analysis")
    lines.append(ffl.refusal_followup(fl_many, "Example"))
    lines.append(ffl.unknown_followup(ffl.judge([fl_items[0].__class__("com.example.fw:example-fw-core", "${v}",
                                                                       "direct", "pom.xml")], "2", "analysis"),
                                      "Example"))
    # the not-judged line without a place (the upgrade planned, nothing found) and with many places and reasons
    lines.append(ffl.unknown_followup(ffl.judge([], "2", "analysis"), "Example"))
    unread = [ffl.FloorItem("com.example.fw:example-fw-core", "1.0.0", "direct", f"m{i}/pom.xml",
                            why="a <profile> sets ${fw.version}", written="${fw.version}") for i in range(6)]
    unread.append(ffl.FloorItem("com.example.fw:example-fw-core", "[1.0,3.0)", "direct", "x/pom.xml",
                                why=ffl.NOT_PLAIN))
    lines.append(ffl.unknown_followup(ffl.judge(unread, "2", "analysis"), "Example"))
    # the abort reason of a refusal that rests on a jar of the tree, and a version Maven resolved
    jar = ffl.FloorItem("com.example.fw:example-fw-core", "1.0.0", "bundled", "web/WEB-INF/lib/example-fw-core-1.0.0.jar")
    lines.append(ffl.abort_reason(ffl.judge([jar], "2", "analysis"), "Example"))
    team = ffl.FloorItem("com.example.team:example-fw-core", "1.0", ffl.OTHER_GROUP, "web/pom.xml")
    lines.append(ffl.abort_reason(ffl.judge([team], "4", "analysis"), "Example"))
    resolved = ffl.FloorItem("com.example.fw:example-fw-core", "1.0.0", "direct", "pom.xml", maven=True)
    lines.append(ffl.refusal_followup(ffl.judge([resolved], "2", "analysis"), "Example"))

    # v2.1z-h: the stray pom copy follow-up, inside the module's directory and beside it (orchestrator.stray_pom_followup)
    from sbmig.analyze.pom_parser import StrayPom
    from sbmig.loop.orchestrator import stray_pom_followup
    lines.append(stray_pom_followup(StrayPom("boot/bin/pom.xml", "boot/pom.xml", "com.x:xxx-boot", True)))
    lines.append(stray_pom_followup(StrayPom("backup/boot/pom.xml", "boot/pom.xml", "com.x:xxx-boot", False)))

    # v2.1z-fi: the JDK's own tools.jar was a dependency (one pom, two poms with two coordinates, a plugin)
    from sbmig.analyze import jdk_tools_jar as jt
    one = jt.Removed("pom.xml", "jdk.tools:jdk.tools", "fixed")
    lines.append(jt.followup([one]))
    lines.append(jt.followup([one, jt.Removed("web/pom.xml", "com.sun:tools", "portable")]))
    lines.append(jt.followup([one, jt.Removed("web/pom.xml", "com.sun:tools", "fixed", plugin="maven-antrun-plugin")]))

    # v2.1z-i: the bundled-jar wiring lines (system placeholder / system with pom.properties coordinates / compile, with
    # the loop's ⚠) and the webapp-move follow-up for files left under WEB-INF (jars + classes, jars only, no jars)
    from sbmig.core.models import JarCoordinate
    from sbmig.restructure.system_jars import WiredJar, bundled_jar_followup, webinf_left_followup
    seed = JarCoordinate(path="src/main/webapp/WEB-INF/lib/acme-seed-1.0.jar", provides=["com.acme.seed"])
    lines.append("⚠ " + bundled_jar_followup(WiredJar(jar=seed, module_pom="shop-back/pom.xml", group_id="com.example",
                                                      artifact_id="acme-seed", version="1.0", scope="system",
                                                      placeholder=True)))
    real = seed.model_copy(update={"group_id": "com.acme", "artifact_id": "seed", "version": "2.3",
                                   "source": "pom_properties"})
    lines.append(bundled_jar_followup(WiredJar(jar=real, module_pom="shop-back/pom.xml", group_id="com.acme",
                                               artifact_id="seed", version="2.3", scope="system")))
    lines.append(bundled_jar_followup(WiredJar(jar=real, module_pom="shop-back/pom.xml", group_id="com.acme",
                                               artifact_id="seed", version="2.3", scope="compile")))
    # a jar found in the repository by its file name, and one found and not taken (every reason)
    from tests.analyze.test_jar_name_search import LINES as NAME_SEARCH_LINES
    lines += NAME_SEARCH_LINES
    lines.append(webinf_left_followup(["w/WEB-INF/lib/a.jar", "w/WEB-INF/classes/A.class"], "shop-back/src/main/webapp"))
    lines.append(webinf_left_followup(["w/WEB-INF/lib/a.jar"], "shop-back/src/main/webapp"))
    lines.append(webinf_left_followup(["w/META-INF/x.txt"], "shop-back/src/main/webapp"))
    # v2.1z-j: the unused bundled jar line (restructure)
    from sbmig.restructure.bundled_jars import unused_jar_followup
    lines.append(unused_jar_followup("unused-tool-1.0.jar"))

    # v2.1z-ag: the as-is parent lines (transform alignment, fix-loop alignment, rewrite without recipes)
    from sbmig.core.models import GAV as _GAV
    from sbmig.restructure.asis_parent import ParentMiss, aligned_followup, loop_aligned_followup, skipped_followup
    pm = ParentMiss(gav=_GAV.parse("com.c:base-parent:1.0.0-SNAPSHOT"), kind="asis-version",
                    target=_GAV.parse("com.c:base-parent:4.0.0"), spec_name="artifacts.parent")
    lines.append(aligned_followup(pm, ["pom.xml", "a/pom.xml"]))
    lines.append(loop_aligned_followup(pm, ["pom.xml"]))
    lines.append(skipped_followup(ParentMiss(gav=_GAV.parse("com.acme:acme-parent:9.9"), kind="foreign")))
    # v2.1z-ah: the Maven HTTP blocker line (one repository / several)
    from sbmig.build.env_errors import http_blocked_followup, http_blocker_hit

    from ..build.test_http_blocker import DEP_LOG, PARENT_LOG
    lines += [http_blocked_followup(http_blocker_hit(t), cfg) for t in (DEP_LOG, PARENT_LOG)]

    # v2.1z-aj: the Ant refusal's detail line (full flow / remediation flow)
    from sbmig.loop.orchestrator import ant_refusal_detail
    lines += [ant_refusal_detail("build.xml"), ant_refusal_detail("app/build.xml", "remediation")]
    # v2.1z-aj: the abort reasons of intake / the remediation flow's start (tests/report/test_abort_reasons_ko.py)
    from .test_abort_reasons_ko import CASES as ABORT_CASES
    lines += [reason for reason, _ in ABORT_CASES]

    # v2.1z-ak: the framework project's blocked suggestions (tests/report/test_framework_scope.py)
    from .test_framework_scope import SUGGESTIONS as FW_SUGGESTIONS
    lines += [en for en, _ in FW_SUGGESTIONS]
    from .test_framework_scope import KO_SAMPLES as FW_KO_SAMPLES
    lines += [en for en, _ in FW_KO_SAMPLES]
    lines += _suggestion_lines(cfg)
    lines += _more_abort_lines(tmp_path / "abort")
    lines += _loop_followup_lines()
    # v2.1z-co: the generated root's line for every reason variant of sbmig.analyze.aggregator
    lines += [line for line, _ in _aggregator_lines(tmp_path / "agg")]
    # v2.1z-bf: the hand-over lines of a split single-module Spring Boot app (sbmig.restructure.restructurer)
    lines += _boot_split_lines(tmp_path, cfg)
    # the files a merge leaves in place and the main classes among them (sbmig.restructure.restructurer)
    from tests.restructure.test_merge_keeps_files import left_in_place_lines
    lines += left_in_place_lines(tmp_path / "left", cfg)
    # war webResources carried to the classpath and the web.xml contexts the tree does not hold (restructure)
    from tests.restructure.test_classpath_web_resources import carry_lines
    lines += carry_lines(tmp_path / "carry", cfg)
    # the servlet / Spring / JSP hand-over lines of the restructure (web.xml, XML contexts, JSPs, JSTL, encodings)
    from tests.report.test_restructure_lines_ko import lines as restructure_lines
    lines += restructure_lines(tmp_path / "web", cfg)
    # a module built from folders outside itself, normalised or not (sbmig.restructure.normalize)
    from tests.report.test_normalize_lines_ko import normalize_lines
    lines += normalize_lines()
    # a web.xml registration left commented out in the generated class (sbmig.loop.webxml_disabled)
    from tests.loop.test_webxml_disabled import disabled_lines
    lines += disabled_lines()
    # the generated bean that keeps the response open after a forward (sbmig.restructure.restructurer)
    from sbmig.restructure.restructurer import context_xml_generated_tail, keep_open_followup
    lines += [keep_open_followup(["sitemesh"], "com.x.KeepResponseOpenAfterForward", war=True),
              keep_open_followup(["a", "b", "c", "d"], "com.x.K", war=True,
                                 own_context="x-boot/src/main/webapp/META-INF/context.xml"),
              keep_open_followup(["a"], "com.x.K", war=False),
              keep_open_followup(["a"], "", war=False, package="com.x"),
              keep_open_followup(["a", "b"], "", war=True, package="com.x"),
              ("META-INF/context.xml (x-back/src/main/webapp/META-INF/context.xml) is Tomcat configuration and is not "
               "read by the embedded Tomcat (java -jar) — its <Resource> / <Environment> entries are listed under "
               "'Properties to set'" + context_xml_generated_tail("x-boot/src/main/webapp/META-INF/context.xml"))]
    # the JSPs a copied library file names keep their web path (the restructure; the exact string is asserted from the
    # real code in tests/restructure/test_nonstandard_web_root.py)
    lines.append("2 JSP(s) under `/WEB-INF/decorators`, `/WEB-INF/views` keep their web path in ndirs-front: the library "
                 "configuration `/WEB-INF/decorators.xml` names a path there, so the whole folder stays where it was (the "
                 "file was copied to its web path unchanged)")
    # v2.1z-eb: a library the framework runs on stays (sbmig.analyze.framework_libs), with the project's adapter files
    from sbmig.analyze.framework_libs import LIBRARIES, AdapterUse, kept_line
    lib = LIBRARIES["ehcache2"]
    lines += [kept_line(lib, "Example"), kept_line(lib, ""),
              kept_line(lib, "Example", AdapterUse(java=["src/main/java/a/CacheConfig.java"])),
              kept_line(lib, "Example", AdapterUse(java=[f"src/A{i}.java" for i in range(6)], xml=["ctx.xml"])),
              kept_line(lib, "Example", AdapterUse(incomplete="file-cap")),
              kept_line(lib, "Example", AdapterUse(xml=["ctx.xml"], incomplete="too-large")),
              kept_line(lib, "Example", AdapterUse(incomplete="upgrade-stopped,file-cap"))]
    # v2.1z-ef: a top pom alone in its folder, left out of a tree without a root pom (Orchestrator._note_pom_only)
    from sbmig.analyze.pom_only import POM_ONLY_CONVERT_LINE, POM_ONLY_LINE
    lines += [POM_ONLY_LINE.format(pom="APP/BATCH/pom.xml"), POM_ONLY_CONVERT_LINE.format(pom="APP/BATCH/pom.xml")]
    # v2.1z-eo: a pom that cannot be read as XML and that no parsed pom lists or names as parent
    from sbmig.analyze.pom_only import UNREADABLE_LINE
    lines += [UNREADABLE_LINE.format(pom="APP/BATCH/pom.xml")]
    # v2.1z-gl: jars inside the project that do not support Jakarta
    from .test_javax_only_jars_report import all_lines
    lines += all_lines()
    return lines


def _suggestion_lines(cfg) -> list[str]:
    """The blocked-table suggestions of `compose_suggestion` (every reason, the javax ladder) from the real code."""
    from sbmig.core.models import GAV, JavaxApiJar
    from sbmig.loop.blocked_registry import compose_suggestion

    def item(reason, **kw):
        return BlockedItem(id="b", reason=reason, phase=Phase.VERIFY, cluster_id="c", **kw)

    lib, api = GAV.parse("com.vendor:grid:1.0.6"), "javax.servlet.ServletRequest"
    out = [compose_suggestion(item(BlockReason.EXTERNAL_JAVAX_API, artifact=lib, owner_class="com.vendor.Grid",
                                   required_type=api), cfg),
           compose_suggestion(item(BlockReason.EXTERNAL_API_INCOMPATIBLE, artifact=lib), cfg),
           compose_suggestion(item(BlockReason.EXTERNAL_JAVAX_API, artifact=GAV.parse("javax.servlet:servlet-api:2.5"),
                                   required_type=api), cfg),
           compose_suggestion(item(BlockReason.EXTERNAL_JAVAX_API, owner_class="com.vendor.Grid", required_type=api), cfg),
           compose_suggestion(item(BlockReason.EXTERNAL_JAVAX_API, found_type="jakarta.servlet.ServletRequest"), cfg),
           compose_suggestion(item(BlockReason.ARTIFACT_NOT_FOUND, artifact=GAV.parse("com.example:gone:2.1")), cfg),
           compose_suggestion(item(BlockReason.ARTIFACT_NOT_FOUND, artifact=GAV.parse("com.example:gone:2.1")), cfg,
                              repositories=["https://repo.example.com/maven2"]),
           compose_suggestion(item(BlockReason.PARENT_NOT_FOUND, artifact=GAV.parse("com.example:base-parent:4.0.0")), cfg,
                              settings_file="/data/.m2/settings.xml"),
           compose_suggestion(item(BlockReason.PLUGIN_INCOMPATIBLE), cfg, extra="maven-antrun-plugin"),
           compose_suggestion(item(BlockReason.LLM_UNAVAILABLE), cfg, extra="HTTP 503"),
           compose_suggestion(item(BlockReason.REPEATED_FAILURE, attempts=20), cfg)]
    out += [compose_suggestion(item(r), cfg) for r in (BlockReason.UNSUPPORTED_SOURCE, BlockReason.ENCODING,
                                                       BlockReason.BUDGET_EXHAUSTED, BlockReason.OSCILLATION)]
    jar = JavaxApiJar(artifact=GAV.parse("javax.persistence:javax.persistence-api:2.2"), module="shop-back")
    for via in ("org.qlrm:qlrm:2.1.1", "ch.simas.qlrm:qlrm:1.7.1", "org.vendor:mailer:2.0"):
        out.append(compose_suggestion(item(BlockReason.EXTERNAL_JAVAX_API, via_direct=GAV.parse(via)), cfg, javax_jar=jar))
    c = cfg.model_copy(deep=True)
    c.artifacts.optional = [*c.artifacts.optional, c.artifacts.optional[0].model_copy(
        update={"group_id": "com.example.inhouse", "artifact_id": "legacy-dao", "version": "4.0.0"})] \
        if c.artifacts.optional else c.artifacts.optional
    if c.artifacts.optional:
        out.append(compose_suggestion(item(BlockReason.EXTERNAL_JAVAX_API,
                                           via_direct=GAV.parse("com.example.inhouse:legacy-dao:1.4.0")), c, javax_jar=jar))
        out.append(compose_suggestion(item(BlockReason.EXTERNAL_JAVAX_API,
                                           artifact=GAV.parse("com.example.inhouse:legacy-dao:1.4.0")), c))
    out.append(compose_suggestion(item(BlockReason.EXTERNAL_JAVAX_API),
                                  cfg, javax_jar=jar.model_copy(update={"declared": True})))
    out += ["needs a human",
            "iBATIS 2 has no Spring 7 support; the owning team must choose MyBatis or plain JDBC — 소유팀 결정 필요",
            "a person pinned case 1a2b3c4d5e to `block`: handle it by hand (see `sbmig kb cases show 1a2b3c4d5e`)",
            ("build extension `org.apache.maven.wagon:wagon-webdav-jackrabbit:3.5.3` declared by the company parent "
             "`com.example:base-parent:4.0.0` cannot be downloaded: make the repository serve its pom, jar, parent poms and "
             "dependencies, or drop the extension from the parent (a deploy transport is not needed for packaging); nothing "
             "in the project can change an inherited extension"),
            "EOL: Netflix Hystrix is discontinued — replacement: org.springframework.cloud:spring-cloud-starter-circuitbreaker-resilience4j"]
    return out


def _more_abort_lines(root: Path) -> list[str]:
    """Abort reasons of the analyze step, the parent checks and the HTTP blocker (beyond tests/report/test_abort_reasons_ko)."""
    from sbmig.analyze.adf import adf_abort_reason
    from sbmig.analyze.aggregator import no_root_pom_reason
    from sbmig.analyze.analyzer import PathView
    from sbmig.build.env_errors import http_blocked_reason, http_blocker_hit

    from ..build.test_http_blocker import DEP_LOG
    for rel, aid in (("APP/pom.xml", "app"), ("BATCH/pom.xml", "batch")):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(f'<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>g</groupId>'
                                f"<artifactId>{aid}</artifactId><version>1</version></project>", encoding="utf-8")
    hit = http_blocker_hit(DEP_LOG)
    return [no_root_pom_reason(PathView(root), True), no_root_pom_reason(PathView(root), False),
            adf_abort_reason("stop"), "build tool 'gradle' is not supported (Maven only)", "no pom.xml found in the project",
            http_blocked_reason(hit), f"{http_blocked_reason(hit)} — run aborted: fix the Maven settings (see the Handover)",
            ("Maven cannot resolve the parent com.example:base-parent:4.0.0, which is the configured version "
             "(artifacts.parent = com.example:base-parent:4.0.0) — the repository does not serve it (settings: default); fix "
             "the repository / settings, or the version in artifacts.parent, and rerun"),
            ("Maven cannot resolve the as-is parent com.example:base-parent:1.0.0-SNAPSHOT; the configured version is "
             "com.example:base-parent:4.0.0 (artifacts.parent) — the run stops because openrewrite.unresolvable_asis_parent "
             "is abort (settings: default); set it to align to use the configured version instead"),
            ("the company parent com.example:base-parent:4.0.0 declares the build extension "
             "org.apache.maven.wagon:wagon-webdav-jackrabbit:3.5.3, which Maven cannot download from the repository "
             "(settings: default) — every Maven call fails before any goal; make Nexus serve its pom, jar, parent poms and "
             "dependencies (or drop the extension from the parent: a deploy transport is not needed for packaging) and rerun")]


def _loop_followup_lines() -> list[str]:
    """Follow-ups of the fix loop / orchestrator / resources filtering, review notes and the default price note, written
    the way the code writes them (f-strings of sbmig/loop/fixloop.py, orchestrator.py, restructure/resources_filtering.py,
    review/reviewer.py and config/default.yml `llm.pricing_note`)."""
    return [
        ("bundled jar `vendor-crypto.jar` provides package `com.vendor.crypto` needed by `shop-back/pom.xml` but is not in "
         "the repository and intake.unknown_jar is skip — declare it as a Maven dependency (publish it to Nexus first)"),
        ("the LLM is not configured — no LLM fix script could be written in this run; the cases that needed one are "
         "blocked (llm_unavailable)"),
        ("the LLM was unavailable during this run (HTTP 503 twice); cases that needed it are listed as blocked "
         "(llm_unavailable) — proven stored fix scripts were still reused"),
        ("the LLM gateway rejected 3 different prompts with the same HTTP 400 (unknown field (x)) — a configuration error "
         "(model name / payload fields in .env or llm.*), not the prompts; LLM calls stopped for this run, fix the setting "
         "and rerun"),
        "test sources do not compile (build passes only with -Dmaven.test.skip=true): src/test/java/A.java:3 cannot find symbol",
        ("test fails at runtime (packaged with -DskipTests): OrderServiceTest — Connection refused — likely an externalized "
         "setting (see Handover 'Properties to set') or infrastructure not reachable at build time"),
        ("sibling poms without a root pom: the aggregator pom could not be written (OSError: read-only) — add a root pom.xml "
         "listing APP, BATCH"),
        ("no aggregator pom: sbmig generated pom.xml (shop-aggregator, modules APP, BATCH) — sibling poms depend on each "
         "other; the as-is build of each module stays as it was"),
        ("no aggregator pom: sbmig generated pom.xml (shop-aggregator, modules APP) — one aggregator below the root; the "
         "as-is build of each module stays as it was; not linked to them and left out: OLD/pom.xml"),
        # the generated root pom of a single top, removed again by a run that keeps the structure (v2.1z-co)
        ("no pom.xml at the project root: sbmig used a temporary root pom listing APP for this run and removed it "
         "again; the result keeps the project's own structure, build it from APP as before"),
        # the poms no root lists, while the generated root stays and after it was removed (v2.1z-co)
        LEFT_OUT_KEPT, LEFT_OUT_REMOVED,
        # v2.1z-fl: poms joined through their <parent>, and the poms a root pom.xml does not list
        *(en for en, _ in FL_LINES),
        # a generated root kept because its module list changed during the run (v2.1z-co)
        ROOT_KEPT_CHANGED,
        # v2.1z-em: the removed root that also listed profile modules, the final tree's profile hazard, skipped poms
        *EM_LINES,
        "'mvn' is not runnable (exit 127): install Maven or set build.mvn; every build below will fail",
        "artifacts.parent is not configured: pass the company artifacts yml with --config",
        ("optional artifact bump step restructure.optional failed: KeyError: 'x' — bump the in-house optional artifacts "
         "by hand"),
        ("restructure step restructure.apply (layout) failed: OSError: busy — the tree keeps the as-is layout / parents; "
         "the final build ran on it, so BUILD SUCCESS here does not mean the migration is complete"),
        ("binary file without an extension under a filtered resource dir: src/main/resources/data/seed — exclude it from "
         "filtering (a second <resource> with <filtering>false</filtering>) or rename it"),
        ("… and 4 more binary file(s) without an extension under filtered resource dirs (see the structure review "
         "facts)"),
        "review.enabled is off", "no LLM client for this run (dry run or LLM off)", "no pom.xml in the workspace",
        "review error: LLMError: 503",
        ("OpenAI list prices as of 2026-10-22 (developers.openai.com model pages); the company gateway may bill "
         "differently"),
        # the whole-code review of 2026-11-18: a stop that made the fix loop leave, the framework check that could not
        # look, a repository that did not answer, and a ZIP over an unpacking limit
        "stopped by user (stop.request) — the fix loop was left early; the last build shows the tree as it was left",
        ("framework check could not run (the parent pom and the dependency tree could not be read): if this project uses "
         "the in-house framework it must not be migrated in full — confirm before using the result"),
        # v2.1z-aw: a framework project built once without the fix loop (sbmig.analyze.framework.no_fix_loop_followup)
        no_fix_loop_followup(3), no_fix_loop_followup(0),
        # the same line, the parent abort reason and the blocked suggestion of an upgraded framework run
        # (tests/analyze/test_framework_upgrade_followup.py)
        *_upgraded_scope_lines(),
        ("`com.example:lib:1.0` could not be downloaded: the repository did not answer (https://nexus.invalid/repo) "
         "(timeout, refused connection or server error) — not a project problem: check the repository and the network, "
         "then rerun"),
        ("bundled jar `vendor-sso.jar` provides package `com.vendor.sso` needed by `shop-back/pom.xml`, but the repository "
         "did not answer whether it has `com.vendor:vendor-sso:2.1` (timeout) — not wired and not called missing; not a "
         "project problem: check the repository and the network, then rerun"),
        ("the project's .mvn/ folder was not used for the builds of this run (maven.config: -s .mvn/settings.nexus.xml, "
         "-Drevision=1.2.3, -Pci; jvm.config: -XX:MaxPermSize=256m; Maven wrapper; other files: settings.nexus.xml); carried "
         "over to the command line: -Drevision=1.2.3 -Pci; the folder is delivered unchanged — check it against JDK 21 and "
         "the Maven version in use before building with it"),
        ("the project's .mvn/maven.config points Maven at its own settings (-gs .mvn/settings.nexus.xml): ignored here — "
         "every build of this run used the server's settings"),
        "ZIP refused: it unpacks to 5,120 MiB, over the limit of 4,096 MiB (intake.max_unpacked_mb) — nothing was unpacked",
        ("ZIP refused: the entry app/big.bin unpacks to 2,048 MiB, over the limit of 1,024 MiB (intake.max_entry_mb) — "
         "nothing was unpacked"),
        ("ZIP refused: the entry app/big.bin is compressed 1026:1, over the limit of 200:1 (intake.max_compression_ratio) "
         "— nothing was unpacked"),
        ("ZIP refused while unpacking: the entry app/big.bin wrote more than 1,024 MiB (intake.max_entry_mb) — the ZIP's "
         "directory understates its sizes"),
        ("ZIP refused while unpacking: more than 4,096 MiB written (intake.max_unpacked_mb) — the ZIP's directory "
         "understates its sizes"),
        ("ZIP refused while unpacking: the entry app/big.bin expanded more than 200:1 (intake.max_compression_ratio) — the "
         "ZIP's directory understates its sizes"),
        # the conversion into a generated Spring Boot project refused or failed at intake (Orchestrator._intake_convert)
        *_convert_abort_lines(),
        # the conversion step's hand-over lines: nothing to convert, duplicate request mappings (sbmig/loop/convert.py)
        *_system_jar_lines(), *_convert_followup_lines(),
        # the two lines about the project's own code the conversion carried or left (sbmig.fwconvert.carry)
        *_carry_lines(),
        # v2.1z-dv: the one hand-over line of the XML bean definitions rewritten as Java configuration
        *_bean_java_lines(),
        # the framework upgrade's abort reasons and hand-over line (sbmig/loop/upgrade.py, Orchestrator._intake_upgrade)
        *_upgrade_lines(),
        # v2.1z-ax: libraries whose repository has the jar but no pom (sbmig.build.pomless.handover_line)
        handover_line(["com.example:pomless:1.0", "com.example:other:2.0"]),
        # v2.1z-ay: poms whose bytes did not match their declaration (sbmig.restructure.pom_charset), the error-list
        # entry of each, and a failed conversion (sbmig.rewrite.failure)
        *_pom_charset_lines(),
        *_rewrite_tried_lines(),
    ]


def _upgraded_scope_lines() -> list[str]:
    from tests.analyze.test_framework_upgrade_followup import UNCONVERTED_LINES, UPGRADED_LINES
    return [*UPGRADED_LINES, *UNCONVERTED_LINES]


def _boot_split_lines(tmp_path, cfg) -> list[str]:
    from sbmig.restructure import Restructurer
    from tests.restructure.helpers import java, make_ws
    from tests.restructure.test_restructurer import boot2_files, boot2_profile
    c = cfg.model_copy(deep=True)
    c.layout.module_dir, c.layout.boot_as_is = "", "in-place"
    c.layout.boot_module, c.layout.comp_module, c.layout.front_module = "{name}-boot", "{name}-back", "{name}-front"
    files = boot2_files()
    files["src/main/java/com/acme/shop/support/Banner.java"] = java(
        "com.acme.shop.support", "Banner", body="    Class<?> c = com.acme.shop.ShopApplication.class;")
    files["src/main/java/com/other/lib/Helper.java"] = java("com.other.lib", "Helper", "@Component")
    files["src/main/java/com/acme/shop/web/Download.java"] = java(
        "com.acme.shop.web", "Download", body="    String p(jakarta.servlet.ServletContext x) "
                                             "{ return x.getRealPath(\"/files/a.xlsx\"); }")
    ws = make_ws(tmp_path / "boot-split", files, "boot-split")
    res = Restructurer(commit=False).apply(ws, boot2_profile(ws), c, mode="boot_pom")
    assert res.ok, res.error
    out = [x for x in res.manual_followups if x.startswith("boot split: ")]
    assert len(out) == 3, res.manual_followups
    return out


def _convert_abort_lines() -> list[str]:
    from tests.report.test_convert_abort_reasons_ko import CASES
    return [reason for reason, _ in CASES]


def _carry_lines() -> list[str]:
    from tests.report.test_convert_carry_report import handover_lines as carry_handover_lines
    return carry_handover_lines()


def _convert_followup_lines() -> list[str]:
    from tests.report.test_convert_followups_ko import lines
    return lines()


def _system_jar_lines() -> list[str]:
    """The line of a system-scope jar replaced by a repository build (tests/loop/test_gb_system_scope_jakarta.py runs it)."""
    tail = (" is no longer on the build path: `app-back/pom.xml` takes `com.example.sso:ex-sso-client:2.0.0` from the "
            "repository instead of the javax-era file. The file is still in the tree, and when the build packages its "
            "folder, two builds of one library ship together: remove the file")
    web = "`app/src/main/webapp/WEB-INF/lib/ex-sso-client-1.0.0.jar`"
    return [f"jar file {web}{tail}", f"jar file `app-back/lib/ex-sso-client-1.0.0.jar`, {web}{tail}"]


def _bean_java_lines() -> list[str]:
    from tests.report.test_bean_java_report import handover_lines as bean_java_handover_lines
    return bean_java_handover_lines()


def _upgrade_lines() -> list[str]:
    from tests.report.test_upgrade_followups_ko import lines
    return lines()


def _pom_charset_lines() -> list[str]:
    from sbmig.restructure.pom_charset import PomCharsetFix
    from sbmig.restructure.pom_charset import handover_line as charset_line
    from sbmig.rewrite.failure import rewrite_failed_followup
    fixes = [PomCharsetFix("pom.xml", "UTF-8", "EUC-KR", "declaration", "EUC-KR"),
             PomCharsetFix("web/pom.xml", "none", "MS949", "utf-8", "UTF-8")]
    return [charset_line(fixes), *(f.note() for f in fixes),
            rewrite_failed_followup(["jdk21", "jakarta"], "Failed to parse pom: Invalid UTF-8 middle byte 0xce (at char "
                                                          "#421, byte #37)")]


def test_pom_charset_and_rewrite_failed_lines_in_korean():
    """v2.1z-ay: the samples a reader sees, read top to bottom."""
    line, decl, utf8, failed = (tr_line("ko", x) for x in _pom_charset_lines())
    assert line == ("자동 변환 전에 pom 파일의 글자 인코딩을 바로잡았습니다. `pom.xml`(선언은 UTF-8, 실제 저장은 EUC-KR, "
                    "선언을 EUC-KR 값으로 변경); `web/pom.xml`(선언 없음, 실제 저장은 MS949, 파일을 UTF-8로 다시 저장). 이 "
                    "파일들은 XML 선언에 적힌 인코딩과 한글이 실제로 저장된 인코딩이 달라 OpenRewrite가 읽지 못합니다. "
                    "한글 내용은 바뀌지 않았습니다.")
    assert decl == "pom의 글자 인코딩을 바로잡았습니다(선언은 UTF-8, 실제 저장은 EUC-KR, 선언을 EUC-KR 값으로 변경)"
    assert utf8 == "pom의 글자 인코딩을 바로잡았습니다(선언 없음, 실제 저장은 MS949, 파일을 UTF-8로 다시 저장)"
    assert failed == ("자동 변환(OpenRewrite)이 실패해 다음 변환을 적용하지 못했습니다: jdk21, jakarta. 원인: Failed to "
                      "parse pom: Invalid UTF-8 middle byte 0xce (at char #421, byte #37). 파일은 변환되지 않았고, "
                      "빌드는 변환하지 않은 상태로 실행했습니다. 원인을 해결한 뒤 마이그레이션을 다시 실행해 주세요.")


REWRITE_TRIED_REASON = "dependency_resolution: Could not transfer artifact com.example:domain:jar:1.0-SNAPSHOT"


def _rewrite_tried_lines() -> list[str]:
    """The failed-conversion line with the clause of the ways tried (every rung word once) and with two of them."""
    from sbmig.loop.orchestrator import REWRITE_RUNG_WORDS
    from sbmig.rewrite.failure import rewrite_failed_followup
    every = "; tried: " + ", ".join(REWRITE_RUNG_WORDS.values())
    two = "; tried: " + ", ".join([REWRITE_RUNG_WORDS["forked"], REWRITE_RUNG_WORDS["nofork"]])
    return [rewrite_failed_followup(["jdk21", "jakarta"], REWRITE_TRIED_REASON + every),
            rewrite_failed_followup(["jdk21"], REWRITE_TRIED_REASON + two)]


def test_rewrite_failed_line_names_the_ways_tried_in_korean():
    every, two = (tr_line("ko", x) for x in _rewrite_tried_lines())
    tail = ("파일은 변환되지 않았고, 빌드는 변환하지 않은 상태로 실행했습니다. 원인을 해결한 뒤 마이그레이션을 다시 "
            "실행해 주세요.")
    assert every == ("자동 변환(OpenRewrite)이 실패해 다음 변환을 적용하지 못했습니다: jdk21, jakarta. 원인: "
                     + REWRITE_TRIED_REASON + ". 다음 방법으로 실행해 보았습니다: 일반 실행, 컴파일 오류를 넘기고 실행, "
                     "실패한 플러그인을 건너뛰고 실행, 컴파일 없이 실행, 프로젝트의 모듈을 임시 저장소에 넣고 컴파일 없이 "
                     "실행. " + tail)
    assert two == ("자동 변환(OpenRewrite)이 실패해 다음 변환을 적용하지 못했습니다: jdk21. 원인: " + REWRITE_TRIED_REASON
                   + ". 다음 방법으로 실행해 보았습니다: 일반 실행, 컴파일 없이 실행. " + tail)
    assert "tried" not in every and "runNoFork" not in every


def test_every_rung_word_has_its_korean_name():
    from sbmig.loop.orchestrator import REWRITE_RUNG_WORDS
    from sbmig.report.i18n import REWRITE_RUNG_KO
    assert set(REWRITE_RUNG_WORDS.values()) == set(REWRITE_RUNG_KO)


def test_rewrite_failed_line_without_the_clause_is_unchanged():
    from sbmig.rewrite.failure import rewrite_failed_followup
    assert tr_line("ko", rewrite_failed_followup(["jdk21"], "Failed to parse pom: x")) == (
        "자동 변환(OpenRewrite)이 실패해 다음 변환을 적용하지 못했습니다: jdk21. 원인: Failed to parse pom: x. 파일은 "
        "변환되지 않았고, 빌드는 변환하지 않은 상태로 실행했습니다. 원인을 해결한 뒤 마이그레이션을 다시 실행해 주세요.")


def test_every_handover_pattern_matches_a_real_handover_line(tmp_path, cfg):
    """Lines produced by handover.py → each `PATTERNS` entry is exercised and every templated line is translated."""
    lines = handover_lines(tmp_path, cfg)
    translated = {x: tr_line("ko", x) for x in lines}
    for rx, _ in PATTERNS["ko"]:
        assert any(rx.match(x) for x in lines), f"pattern never matched a handover line: {rx.pattern}"
    untranslated = [x for x, k in translated.items() if k == x]
    allowed = ("web.xml not migrated", "follow-up ", "Hystrix is discontinued", "Springfox is discontinued",
               "final poms: ")
    assert all(x.startswith(allowed) for x in untranslated), untranslated
    assert all(tr_line("en", x) == x for x in lines)


# ---------------------------------------------------------------- wording of the Korean side (v2.1z-as)
# A sentence ends in 합니다체; the plain 한다체, "~할 것" and "~함 / ~됨" endings are the machine-translated tells the
# company reader named. Table headers and short labels stay noun phrases (not checked by these patterns).
PLAIN_ENDING = re.compile(r"(?<![니마보])다(?=$|[.,;:)\]」—]|\s+—)")     # 마다 / 보다 are not endings
WILL_DO = re.compile(r"[가-힣] 것(?=$|[\s.,;:)\]」—])")
NOMINAL_ENDING = re.compile(r"[가-힣](?<!포)(함|됨)(?=$|[\s.,;:)\]」—])")
BANNED = ("사유", "관리됨", "as-is 버전으로 고정", "케이스", "시도", "라운드", "인수인계", "차단", "후속 조치",
          "다스리", "닿", "들어오", "들어옵", "들어온", "들어옴", " 길", "자리")
ALLOWED = ("차단 미러",)                  # Maven's own term (maven-default-http-blocker), not the blocked-item concept
GUIDE_SECTIONS = ("전환 내용", "확인해 주세요", "코드 수정 내역", "해결하지 못한 오류", "진행하지 않은 항목", "참고",
                  "운영자 확인 필요", "Ant 프로젝트의 pom.xml 생성", "ADF 규모", "프로젝트에 포함된 jar",
                  "클래스패스에 남은 javax API jar", "실행 전에 설정할 프로퍼티", "사내 프레임워크 프로젝트",
                  "옮기지 않은 web.xml 설정", "원본에서 옮긴 코드와 설정", "옮기지 않은 원본 코드와 설정",
                  "LLM 사용량과 비용", "변환 뒤 남은 빌드 오류", "프레임워크를 쓰던 클래스를 옮겨 쓴 결과", "남은 빌드 오류", "Struts 1 규모", "모듈 밖 폴더 정리",
                  "XML 빈 설정을 Java 설정으로 옮겼습니다")
# named groups whose value a rule rewrites on purpose (a location phrase, a fixed English list, a path joined with ">")
# "poms" is a comma-separated list the rule backticks path by path (test_left_out_poms_read_in_korean)
REWRITTEN_GROUPS = {"w", "pom", "r", "why", "abort", "jk", "tail", "path", "poms", "gen", "mods", "tried", "files", "state", "items", "skipped", "prop",
                    "sfams", "sev", "shead", "sreason", "sunread",   # Struts 1: family words and the policy head in Korean
                    # the layout normalisation's lists of folders, Ant tasks, compiler settings and execution labels
                    "places", "tasks", "gone", "carried", "label", "did", "unknown",
                    "kinds",                                        # web.xml declarations: kind words in Korean
                    "elements", "checks", "made",                   # XML elements moved by rule: tags, clauses, backticked classes
                    "what", "at", "traced",         # v2.1z-gl: the clause and the error places of a javax-only jar
                    "conv"}                                         # v2.1z-ef: the conversion's clause as a Korean sentence
# the pom path of a source-encoding correction: the line is printed after "`<pom>`:" already
LEFT_OUT = {("^source encoding written: ", "p"),
            # a library the framework runs on: the framework word, the role and the file list are rewritten in Korean
            ("^(?P<label>[^`]+?)(?: \\(`", "fw"), ("^(?P<label>[^`]+?)(?: \\(`", "role"),
            ("^(?P<label>[^`]+?)(?: \\(`", "parts"), ("^(?P<label>[^`]+?)(?: \\(`", "notall"),
            ("^(?P<label>[^`]+?)(?: \\(`", "stopped"),
            # a registration left commented out: the kind becomes a Korean noun, the two fixed clauses Korean sentences
            ("^web\\.xml (?P<kind>", "kind"), ("^web\\.xml (?P<kind>", "none"), ("^web\\.xml (?P<kind>", "unknown"),
            ("^web\\.xml (?P<kind>", "again"), ("^web\\.xml (?P<kind>", "major"),
            ("^the embedded Tomcat is told", "f"), ("^the embedded Tomcat is told", "ext"),
            ("^web\\.xml (?P<kind>", "what"), ("^META-INF/context", "g"), ("^(?:the embedded Tomcat is told", "f"),
            ("^(?:the embedded Tomcat is told", "f2"), ("^(?:the embedded Tomcat is told", "ext"),
            ("^(?:the embedded Tomcat is told", "cls"), ("^(?:the embedded Tomcat is told", "pkg"),
            # the JSPs kept under WEB-INF: each English reason becomes a Korean sentence with the same paths
            ("^(?P<n>\\d+) JSP\\(s\\) under /WEB-INF/ keep", "rest"),
            # the framework floor's abort reason: the requester's Korean names the version, not where it was read
            ("^the project uses the (?P<name>", "where"),
            # the same reason that names the artifact: the word before the pom's path becomes Korean
            ("^the project uses (?P<art>", "where"),
            # "in-house" (no framework name) becomes 사내: the abort reasons of tests/report/test_abort_reasons_ko.py
            # (taken into handover_lines) hold one such reason
            ("^the project uses the (?P<name>", "name")}


def _wording_problems(text: str) -> list[str]:
    plain = text
    for ok in ALLOWED:
        plain = plain.replace(ok, "")
    out = [f"banned word {w!r}" for w in BANNED if w in plain]
    for rx, what in ((PLAIN_ENDING, "plain style"), (WILL_DO, "'~할 것'"), (NOMINAL_ENDING, "'~함 / ~됨' ending")):
        m = rx.search(plain)
        if m:
            out.append(f"{what} at …{plain[max(0, m.start() - 12):m.end() + 2]}…")
    out += [f"unknown section 「{s}」" for s in re.findall(r"「([^」]+)」", text) if s not in GUIDE_SECTIONS]
    return out


def _korean_rule_outputs(tmp_path, cfg) -> dict[str, str]:
    return {x: tr_line("ko", x) for x in handover_lines(tmp_path, cfg)}


def test_korean_values_are_polite_sentences_without_code_vocabulary():
    bad = {en: p for en, ko in KO.items() if (p := _wording_problems(ko))}
    assert not bad, bad


def test_korean_rule_outputs_are_polite_sentences_without_code_vocabulary(tmp_path, cfg):
    bad = {en: p for en, ko in _korean_rule_outputs(tmp_path, cfg).items()
           if ko != en and (p := _wording_problems(ko))}
    assert not bad, bad


def test_every_rule_keeps_its_captured_values(tmp_path, cfg):
    """Identifiers, coordinates, paths, keys and commands a rule captures reach the Korean sentence unchanged."""
    seen: set[str] = set()
    lost: list[tuple[str, str, str]] = []
    for line, ko in _korean_rule_outputs(tmp_path, cfg).items():
        rx = next((rx for rx, _ in PATTERNS["ko"] if rx.match(line)), None)
        if rx is None:
            continue
        seen.add(rx.pattern)
        for name, value in rx.match(line).groupdict().items():
            if value and value.strip() and name not in REWRITTEN_GROUPS \
                    and not any(rx.pattern.startswith(p) and name == g for p, g in LEFT_OUT):
                if value.strip() not in ko:
                    lost.append((rx.pattern[:60], name, value))
        if rx.match(line).groupdict().get("path"):
            for hop in rx.match(line).group("path").split("→"):
                assert hop.strip() in ko, (line, hop, ko)
    assert not lost, lost
    assert len(seen) == len(PATTERNS["ko"])


def test_rule_keeps_the_location_and_repositories_it_rewrites():
    via = ("`javax.persistence:javax.persistence-api:2.2` comes through `org.vendor:mailer:2.0` (direct dependency of "
           "module `shop-back`), which is still compiled against javax: upgrade it to a Jakarta release (check its "
           "changelog) or replace it; left unchanged on purpose")
    assert "모듈 `shop-back`의 직접 의존성" in tr_line("ko", via)
    nf = ("`com.example:gone:2.1` is not in any repository: proxy it in Nexus or fix the coordinates (checked "
          "repositories: https://repo.example.com/maven2); the LLM is never asked to invent versions")
    assert "(확인한 저장소: https://repo.example.com/maven2)" in tr_line("ko", nf)


def test_price_note_and_review_note_are_translated_through_the_line_rules():
    note = ("OpenAI list prices as of 2026-10-22 (developers.openai.com model pages); the company gateway may bill "
            "differently")
    assert tr("ko", "Prices: {note}.", note=note).startswith("단가 기준: OpenAI 공개 가격(2026-10-22 기준")
    assert tr("en", "Prices: {note}.", note=note) == f"Prices: {note}."
    assert tr("ko", "skipped ({note})", note="review.enabled is off") == "실행하지 않음 (review.enabled 설정이 꺼져 있습니다)"
    assert tr("ko", "skipped ({note})", note="a free note") == "실행하지 않음 (a free note)"


def test_removed_root_pom_line_reads_in_korean():
    """The hand-over line of a generated root pom removed again (v2.1z-co) and the flag's explanation."""
    line = ("no pom.xml at the project root: sbmig used a temporary root pom listing APP for this run and removed it "
            "again; the result keeps the project's own structure, build it from APP as before")
    assert tr_line("ko", line) == ("프로젝트 루트에 pom.xml이 없어 실행하는 동안에만 임시 루트 pom을 만들어 썼고 결과에는 "
                                   "넣지 않았습니다. 빌드는 예전처럼 `APP`에서 하시면 됩니다.")
    assert tr_line("en", line) == line
    assert markdown_mod.flag_help("aggregator-removed", "ko").startswith("sbmig가 만든 루트 pom은 실행하는 동안에만")


FL_LINKED = ("poms no <modules> lists whose parent is in the application ({}): they were changed and built together with it "
             "— if one of them is no longer used, remove its folder and run sbmig again")
FL_LINKED_KO = (" 어느 `<modules>`에도 없지만 부모 pom이 이 애플리케이션 안에 있어서 함께 바꾸고 빌드했습니다. 더 쓰지 않는 "
                "모듈이면 그 폴더를 지운 뒤 다시 요청해 주세요.")
FL_UNLISTED = ("poms the root pom.xml does not list ({}): no <modules> entry leads to them, so they and the modules they list "
               "were not changed and not built in this run — if they belong to the application, add them to the <modules> "
               "of pom.xml and run sbmig again")
FL_UNLISTED_KO = (" 루트 `pom.xml`의 `<modules>`로 이어져 있지 않아서 바꾸지 않았고 빌드하지도 않았습니다. 그 폴더의 소스도 "
                  "받은 그대로입니다. ")
FL_ADVICE_KO = "애플리케이션에 필요한 모듈이면 루트 `pom.xml`의 `<modules>`에 추가한 뒤 다시 요청해 주세요."
FL_LINES = [
    (FL_LINKED.format("APP/BATCH/pom.xml (parent APP/pom.xml)"),
     "`APP/BATCH/pom.xml`(부모 `APP/pom.xml`) 파일은" + FL_LINKED_KO),
    (FL_LINKED.format("A/pom.xml (parent P/pom.xml), B/pom.xml (parent P/pom.xml) and 2 more"),
     "`A/pom.xml`(부모 `P/pom.xml`), `B/pom.xml`(부모 `P/pom.xml`) 파일과 그 밖의 2개 pom은" + FL_LINKED_KO),
    (FL_UNLISTED.format("A/pom.xml, B/pom.xml"), "`A/pom.xml`, `B/pom.xml` 파일은" + FL_UNLISTED_KO + FL_ADVICE_KO),
    (FL_UNLISTED.format("A/pom.xml and 1 more"), "`A/pom.xml` 파일과 그 밖의 1개 pom은" + FL_UNLISTED_KO + FL_ADVICE_KO),
    (FL_UNLISTED.format("batch/pom.xml (parent pom.xml)")
     + "; a pom that inherits from a pom this run changed will not build as it is",
     "`batch/pom.xml`(부모 `pom.xml`) 파일은" + FL_UNLISTED_KO
     + "부모 pom이 이번에 바뀐 pom은 지금 상태로는 빌드되지 않습니다. " + FL_ADVICE_KO),
    (("no pom.xml at the project root: sbmig used a temporary root pom listing APP, APP/BATCH for this run and removed it "
      "again; the result keeps the project's own structure, build it from APP, APP/BATCH as before"),
     ("프로젝트 루트에 pom.xml이 없어 실행하는 동안에만 임시 루트 pom을 만들어 썼고 결과에는 넣지 않았습니다. 빌드는 "
      "예전처럼 `APP`, `APP/BATCH`에서 하시면 됩니다.")),
]


def test_poms_no_modules_list_reaches_read_in_korean():
    for en, ko in FL_LINES:
        assert tr_line("ko", en) == ko
        assert not _wording_problems(ko), (ko, _wording_problems(ko))


LEFT_OUT_KEPT = ("poms left out of the generated root (OLD/pom.xml, TOOLS/pom.xml): no aggregator lists them and no module "
                 "depends on them — if they belong to the application, add them to the <modules> of APP/pom.xml (or the "
                 "generated root pom.xml) and run sbmig again; they were not migrated")
LEFT_OUT_REMOVED = ("poms left out of the run (OLD/pom.xml): no aggregator lists them and no module depends on them — if "
                    "they belong to the application, add them to the <modules> of APP/pom.xml and run sbmig again; they "
                    "were not migrated")


def test_left_out_poms_read_in_korean():
    """The hand-over line about poms no root lists, in both forms (v2.1z-co)."""
    assert tr_line("ko", LEFT_OUT_KEPT) == (
        "`OLD/pom.xml`, `TOOLS/pom.xml` 파일은 어느 pom에도 나열되어 있지 않고 여기에 의존하는 모듈도 없어서 이관하지 "
        "않았습니다. 애플리케이션에 필요한 pom이면 `APP/pom.xml`이나 sbmig가 만든 루트 pom의 `<modules>`에 추가한 뒤 "
        "마이그레이션을 다시 요청해 주세요.")
    assert tr_line("ko", LEFT_OUT_REMOVED) == (
        "`OLD/pom.xml` 파일은 어느 pom에도 나열되어 있지 않고 여기에 의존하는 모듈도 없어서 이관하지 않았습니다. "
        "애플리케이션에 필요한 pom이면 `APP/pom.xml`의 `<modules>`에 추가한 뒤 마이그레이션을 다시 요청해 주세요.")
    assert tr_line("en", LEFT_OUT_KEPT) == LEFT_OUT_KEPT


def _agg_pom(root: Path, rel: str, aid: str, modules=(), deps=()) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    mods = "".join(f"<module>{m}</module>" for m in modules)
    dep = "".join(f"<dependency><groupId>g</groupId><artifactId>{x}</artifactId><version>1</version></dependency>"
                  for x in deps)
    p.write_text(f'<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
                 f"<groupId>g</groupId><artifactId>{aid}</artifactId><version>1</version>"
                 f"<packaging>{'pom' if modules else 'jar'}</packaging>"
                 + (f"<modules>{mods}</modules>" if mods else "") + (f"<dependencies>{dep}</dependencies>" if dep else "")
                 + "</project>", encoding="utf-8")


# the Korean reason sentence of each tree shape (the line's head and tail are the same for all)
AGG_KO = {
    "top": ("프로젝트 루트에 pom.xml이 없고 프로젝트 전체를 묶는 pom은 `APP/pom.xml`입니다(pom 4개, 옆에 있는 `DEV` 포함). "
            "루트 집계 pom에 `APP` 모듈을 나열해 Maven을 프로젝트 루트에서 실행할 수 있게 했습니다."),
    "lone": ("프로젝트 루트에 pom.xml이 없고 최상위 pom은 `APP/pom.xml` 하나입니다. 루트 집계 pom에 `APP` 모듈을 나열해 "
             "Maven을 프로젝트 루트에서 실행할 수 있게 했습니다."),
    "one": ("프로젝트 루트에 pom.xml이 없고 집계 pom은 `APP/pom.xml` 하나입니다(pom 2개). `WEB` 모듈이 이 pom에 "
            "의존합니다(의존 관계: `WEB → APP`). 루트 집계 pom에 `APP`, `WEB` 모듈을 나열해 Maven을 프로젝트 루트에서 실행할 "
            "수 있게 했습니다. 이 pom이 나열하지 않았고 연결되지도 않은 pom(`OLD/pom.xml`)은 넣지 않았습니다. 애플리케이션에 "
            "필요한 pom이면 `<modules>`에 추가해 주세요."),
    "sib": ("프로젝트 루트에 pom.xml이 없고 서로 의존하는 pom 2개(의존 관계: `APP → BATCH`)를 하나씩 따로 빌드하고 "
            "있었습니다. 루트 집계 pom으로 이 pom들을 한 reactor로 함께 빌드합니다."),
    # v2.1z-ef: APP/BATCH/pom.xml holds only its pom and is left out; DEV is the one top pom left
    "pomonly": ("프로젝트 루트에 pom.xml이 없고 빌드할 것이 있는 최상위 pom은 `DEV/pom.xml` 하나입니다(`APP/BATCH/pom.xml`: "
                "이 pom이 있는 폴더에는 pom 파일만 있습니다). 루트 집계 pom에 `DEV` 모듈을 나열해 Maven을 프로젝트 루트에서 "
                "실행할 수 있게 했습니다."),
}


# v2.1z-fl: the same head when a pom joined through its <parent>, beside a pom left out and between two plain poms
AGG_PARENT_KO = {
    "linked": ("프로젝트 루트에 pom.xml이 없고 집계 pom은 `APP/pom.xml` 하나입니다(pom 2개). 루트 집계 pom에 `APP`, "
               "`APP/BATCH` 모듈을 나열해 Maven을 프로젝트 루트에서 실행할 수 있게 했습니다. `APP/BATCH/pom.xml`(부모 "
               "`APP/pom.xml`) 파일은 다른 pom이 나열하지 않지만 `<parent>`로 이어져 있어 함께 넣었습니다. 이 pom이 "
               "나열하지 않았고 연결되지도 않은 pom(`OLD/pom.xml`)은 넣지 않았습니다. 애플리케이션에 필요한 pom이면 "
               "`<modules>`에 추가해 주세요."),
    "pair": ("프로젝트 루트에 pom.xml이 없고 의존성이나 `<parent>`로 이어진 pom 2개(연결 관계: `APP/BATCH → APP`)를 하나씩 "
             "따로 빌드하고 있었습니다. 루트 집계 pom으로 이 pom들을 한 reactor로 함께 빌드합니다."),
}


def test_the_reason_of_a_pom_joined_through_its_parent_reads_in_korean(tmp_path):
    from sbmig.analyze.aggregator import plan_aggregator
    from sbmig.analyze.analyzer import PathView
    for name, why in AGG_PARENT_KO.items():
        root = tmp_path / name
        _agg_pom(root, "APP/pom.xml", "app", ["A"] if name == "linked" else [])
        if name == "linked":
            _agg_pom(root, "APP/A/pom.xml", "a")
            _agg_pom(root, "OLD/pom.xml", "old")
        _agg_pom(root, "APP/BATCH/pom.xml", "batch")
        p = root / "APP/BATCH/pom.xml"
        p.write_text(p.read_text(encoding="utf-8").replace("</modelVersion>", "</modelVersion><parent><groupId>g</groupId>"
                     "<artifactId>app</artifactId><version>1</version></parent>"), encoding="utf-8")
        (root / "APP/BATCH/Job.java").write_text("class Job {}\n", encoding="utf-8")
        ko = tr_line("ko", _agg_line(plan_aggregator(PathView(root))))
        assert f"). {why} 각 모듈의 기존 빌드 설정은 그대로 두었습니다." in ko, ko
        assert not _wording_problems(ko), (ko, _wording_problems(ko))


def _aggregator_lines(root: Path) -> list[tuple[str, str]]:
    """The generated root's hand-over line for each reason variant, written the way Orchestrator._intake_aggregator
    writes it from the real plan (sbmig/analyze/aggregator.py), with the Korean reason sentence it must read as."""
    from sbmig.analyze.aggregator import plan_aggregator
    from sbmig.analyze.analyzer import PathView
    trees = {
        "top": [("APP/pom.xml", "app", ["BATCH", "WEB", "../DEV"], []), ("APP/BATCH/pom.xml", "batch", [], []),
                ("APP/WEB/pom.xml", "web", [], []), ("DEV/pom.xml", "dev", [], [])],
        "lone": [("APP/pom.xml", "app", [], [])],
        "one": [("APP/pom.xml", "app", ["A"], []), ("APP/A/pom.xml", "a", [], []), ("WEB/pom.xml", "web", [], ["a"]),
                ("OLD/pom.xml", "old", [], [])],
        "sib": [("APP/pom.xml", "app", [], ["batch"]), ("BATCH/pom.xml", "batch", [], [])],
        "pomonly": [("DEV/pom.xml", "dev", [], []), ("APP/BATCH/pom.xml", "batch", [], [])],
    }
    out = []
    for name, poms in trees.items():
        for rel, aid, mods, deps in poms:
            _agg_pom(root / name, rel, aid, mods, deps)
        if name == "pomonly":                  # DEV builds something; APP/BATCH holds only its pom
            (root / name / "DEV/src").mkdir(parents=True, exist_ok=True)
            (root / name / "DEV/src/Example.java").write_text("class Example {}\n", encoding="utf-8")
        plan = plan_aggregator(PathView(root / name))
        msg = (f"no aggregator pom: sbmig generated pom.xml ({plan.artifact_id}, modules {', '.join(plan.modules)}) — "
               f"{plan.reason}; the as-is build of each module stays as it was")
        if plan.excluded and "left out" not in plan.reason:
            msg += f"; not linked to them and left out: {', '.join(plan.excluded)}"
        out.append((msg, AGG_KO[name]))
    return out


def test_aggregator_reasons_read_in_korean(tmp_path):
    """Every reason variant of the generated root's line is Korean after the head; an unknown reason stays as written."""
    for line, why in _aggregator_lines(tmp_path):
        ko = tr_line("ko", line)
        assert ko.startswith("집계 pom이 없어 sbmig가 pom.xml 파일을 만들었습니다(") and "이유:" not in ko, ko
        assert f"). {why} 각 모듈의 기존 빌드 설정은 그대로 두었습니다." in ko, ko
        assert not _wording_problems(ko), (ko, _wording_problems(ko))
    # the reason with the new wording (no restructure claim) reads the same
    new = ("no aggregator pom: sbmig generated pom.xml (app-aggregator, modules APP) — no pom.xml at the project root; "
           "APP/pom.xml is the only top-level pom — a root aggregator pom listing APP lets Maven run from the project root; "
           "the as-is build of each module stays as it was")
    assert AGG_KO["lone"] in tr_line("ko", new)
    plain = ("no aggregator pom: sbmig generated pom.xml (app-aggregator, modules APP) — no pom.xml at the project root; "
             "APP/pom.xml aggregates the project (3 poms) — a root aggregator pom listing APP lets Maven run from the "
             "project root; the as-is build of each module stays as it was")
    assert ("프로젝트 전체를 묶는 pom은 `APP/pom.xml`입니다(pom 3개). 루트 집계 pom에 `APP` 모듈을 나열해 Maven을 프로젝트 "
            "루트에서 실행할 수 있게 했습니다.") in tr_line("ko", plain)
    odd = ("no aggregator pom: sbmig generated pom.xml (shop-aggregator, modules APP) — one aggregator below the root; "
           "the as-is build of each module stays as it was")
    assert "이유: one aggregator below the root." in tr_line("ko", odd)


AGG_PROFILES_KO = (
    "프로젝트 루트에 pom.xml이 없고 프로젝트 전체를 묶는 pom은 `APP/pom.xml`입니다(pom 4개, 옆에 있는 `DEV` 포함). 루트 "
    "집계 pom에 `APP` 모듈을 나열해 Maven을 프로젝트 루트에서 실행할 수 있게 했습니다. 프로필 안에서만 나열된 모듈도 루트 "
    "pom에 함께 넣었습니다: `APP/pom.xml`(프로필 dev, prod): `DEV`, `APP/COMMON`, `APP/BATCH`. 실행하는 동안 그 프로필의 "
    "모듈 목록은 치워 두어, 어떤 프로필이 켜져도 모듈이 한 번씩만 빌드됩니다.")


def _agg_line(plan) -> str:
    from sbmig.loop.orchestrator import generated_root_line
    return generated_root_line("pom.xml", plan)


def test_aggregator_reason_with_profile_modules_reads_in_korean(tmp_path):
    """v2.1z-em: the tail naming the modules only profiles list (their lists are set aside for the run),
    and the poms not listed (equal coordinates), is rendered whole, with no word of the English sentence left;
    profile ids holding `; `, `, ` or parentheses do not make the line fall back to English."""
    import shutil

    from sbmig.analyze.aggregator import plan_aggregator
    from sbmig.analyze.analyzer import PathView
    shutil.copytree(Path(__file__).resolve().parents[2] / "fixtures/projects/rootless-profile-modules", tmp_path / "p")
    plan = plan_aggregator(PathView(tmp_path / "p"))
    line = _agg_line(plan)
    ko = tr_line("ko", line)
    assert ko == (f"집계 pom이 없어 sbmig가 pom.xml 파일을 만들었습니다({plan.artifact_id}, 모듈 APP, DEV, APP/COMMON, "
                  f"APP/BATCH). {AGG_PROFILES_KO}")                        # no closing clause
    english = set(re.findall(r"[A-Za-z']+", plan.reason.split("; listed only inside profiles: ")[1])) - {
        "APP", "pom", "xml", "dev", "prod", "DEV", "BATCH", "COMMON"}
    body = ko.split("). ", 1)[1]
    assert not [w for w in re.findall(r"[A-Za-z']+", body) if w in english], body
    assert not _wording_problems(ko), _wording_problems(ko)
    # several poms, two skipped poms, odd profile ids; the base sentence of another form
    many = ("no aggregator pom: sbmig generated pom.xml (app, modules APP, A, A/X) — no pom.xml at the project root; "
            "APP/pom.xml is the only aggregator pom (2 poms) — a root aggregator pom listing APP lets Maven run from "
            "the project root; listed only inside profiles: APP/pom.xml (dev; x, (p)): A; A/pom.xml (#2): A/X — the "
            "root aggregator pom lists them too, and while sbmig runs those profile lists are set aside, so each "
            "module is built once whatever profile is active; not listed: B/pom.xml (same coordinates as A/pom.xml), "
            "C/pom.xml (same coordinates as A/X/pom.xml); the as-is build of each module stays as it was")
    ko = tr_line("ko", many)
    assert ("프로필 안에서만 나열된 모듈도 루트 pom에 함께 넣었습니다: `APP/pom.xml`(프로필 dev; x, (p)): `A`; "
            "`A/pom.xml`(프로필 #2): `A/X`. 실행하는 동안 그 프로필의 모듈 목록은 치워 두어, 어떤 프로필이 켜져도 "
            "모듈이 한 번씩만 빌드됩니다.") in ko, ko
    assert ko.endswith("루트 pom에 넣지 않은 pom: `B/pom.xml`(`A/pom.xml` 파일과 좌표가 같음), `C/pom.xml`(`A/X/pom.xml` "
                       "파일과 좌표가 같음). 각 모듈의 기존 빌드 설정은 그대로 두었습니다."), ko
    assert "이유:" not in ko and not _wording_problems(ko)
    only_skipped = ("no aggregator pom: sbmig generated pom.xml (app, modules APP) — no pom.xml at the project root; "
                    "APP/pom.xml is the only top-level pom — a root aggregator pom listing APP lets Maven run from the "
                    "project root; not listed: B/pom.xml (same coordinates as A/pom.xml); the as-is build of each "
                    "module stays as it was")
    assert ("최상위 pom은 `APP/pom.xml` 하나입니다. 루트 집계 pom에 `APP` 모듈을 나열해 Maven을 프로젝트 루트에서 실행할 "
            "수 있게 했습니다. 루트 pom에 넣지 않은 pom: `B/pom.xml`(`A/pom.xml` 파일과 좌표가 같음). 각 모듈의") in \
        tr_line("ko", only_skipped)
    # an id holding "): " still reads in Korean, the id as written
    odd = many.replace("(dev; x, (p)): A; A/pom.xml (#2): A/X", "(a): b): A")
    assert "`APP/pom.xml`(프로필 a): b): `A`. 실행하는 동안" in tr_line("ko", odd), tr_line("ko", odd)
    assert tr_line("en", line) == line


def _em_lines() -> list[str]:
    from sbmig.loop.orchestrator import (PROFILE_LISTS_MOVED_LINE, PROFILE_LISTS_MOVED_NO_ROOT_LINE,
                                         PROFILE_LISTS_MOVED_NOWHERE, PROFILE_LISTS_MOVED_SAME,
                                         PROFILE_NOT_RESTORED_LINE, PROFILE_NOT_SET_ASIDE_LINE, PROFILE_SKIPPED_LINE,
                                         PROFILE_TWICE_DEFAULT, PROFILE_TWICE_LINE, ROOT_POM_REMOVED_EARLY_BACK,
                                         ROOT_POM_REMOVED_EARLY_LINE, ROOT_POM_REMOVED_PROFILES_LINE)
    return [ROOT_POM_REMOVED_PROFILES_LINE.format(module="APP", dirs="APP/BATCH, APP/WEB", ids="dev, prod"),
            PROFILE_TWICE_LINE.format(dirs="DEV, APP/BATCH", pom="APP/pom.xml", ids="dev, prod", module="APP"),
            PROFILE_TWICE_LINE.format(dirs="APP/BATCH", pom="APP/pom.xml", ids="dev, prod", module="APP")
            + PROFILE_TWICE_DEFAULT.format(ids="dev", module="APP"),
            PROFILE_SKIPPED_LINE.format(poms="APP/WEB-prod/pom.xml, APP/WEB-test/pom.xml",
                                        why="same coordinates as APP/WEB-dev/pom.xml"),
            PROFILE_NOT_SET_ASIDE_LINE.format(why="APP/pom.xml: the module entry ${env}/WEB of profile dev cannot be "
                                                  "followed"),
            PROFILE_NOT_SET_ASIDE_LINE.format(why="APP/pom.xml: the profile's <modules> element cannot be set aside "
                                                  "safely"),
            PROFILE_NOT_RESTORED_LINE.format(poms="APP/pom.xml, APP/DEPLOY/pom.xml"),
            PROFILE_LISTS_MOVED_LINE.format(dirs="APP/BATCH, APP/WEB", pom="APP/pom.xml", ids="dev, prod",
                                            module="APP"),
            PROFILE_LISTS_MOVED_LINE.format(dirs="APP/BATCH", pom="APP/pom.xml", ids="dev, prod", module="APP")
            + PROFILE_LISTS_MOVED_NOWHERE.format(nowhere="APP/WEB-prod, APP/EAR"),
            PROFILE_LISTS_MOVED_NO_ROOT_LINE.format(pom="APP/pom.xml", ids="dev", module="APP")
            + PROFILE_LISTS_MOVED_NOWHERE.format(nowhere="APP/EAR"),
            PROFILE_LISTS_MOVED_LINE.format(dirs="APP/WEB", pom="APP/pom.xml", ids="dev, prod", module="APP")
            + PROFILE_LISTS_MOVED_NOWHERE.format(nowhere="APP/EAR")
            + PROFILE_LISTS_MOVED_SAME.format(dir="APP/WEB-prod", other="APP/WEB", lister="the root pom.xml")
            + PROFILE_LISTS_MOVED_SAME.format(dir="APP/X2", other="APP/X", lister="APP/DEPLOY/pom.xml"),
            ROOT_POM_REMOVED_EARLY_LINE.format(modules="APP", why="the run ended before it changed the project",
                                               end=ROOT_POM_REMOVED_EARLY_BACK),
            ROOT_POM_REMOVED_EARLY_LINE.format(modules="APP, TOOLS", why="a dry run applies nothing",
                                               end=ROOT_POM_REMOVED_EARLY_BACK),
            ROOT_POM_REMOVED_EARLY_LINE.format(modules="APP", why="the run ended before it changed the project",
                                               end="")]


EM_LINES = _em_lines()
EM_KO = [
    ("프로젝트 루트에 pom.xml이 없어 실행하는 동안에만 임시 루트 pom을 만들어 썼고 결과에는 넣지 않았습니다. 프로필 안에서만 "
     "나열된 모듈(`APP/BATCH`, `APP/WEB`)도 그 pom에 넣어 함께 빌드했고, 그동안 치워 둔 프로필의 모듈 목록은 원래대로 "
     "되돌렸습니다. 빌드는 예전처럼 `APP`에서, 그 모듈을 나열한 프로필(dev, prod) 가운데 쓰시던 것을 지정해 하시면 됩니다."),
    ("루트 pom.xml이 나열한 모듈(`DEV`, `APP/BATCH`)은 `APP/pom.xml` 파일의 프로필(dev, prod)에도 있습니다. 루트에서는 "
     "프로필 없이 빌드하거나, 예전처럼 `APP`에서 프로필을 지정해 빌드해 주세요. 루트에서 그 프로필을 지정하면 같은 모듈이 두 "
     "번 나열되어 Maven이 멈춥니다."),
    ("루트 pom.xml이 나열한 모듈(`APP/BATCH`)은 `APP/pom.xml` 파일의 프로필(dev, prod)에도 있습니다. 루트에서는 프로필 "
     "없이 빌드하거나, 예전처럼 `APP`에서 프로필을 지정해 빌드해 주세요. 루트에서 그 프로필을 지정하면 같은 모듈이 두 번 "
     "나열되어 Maven이 멈춥니다. 프로필(dev)은 기본으로 켜지므로 루트에서 프로필 없이 빌드해도 두 번 나열됩니다. 예전처럼 "
     "`APP`에서 빌드하거나 루트 pom.xml에서 그 모듈을 빼 주세요."),
    ("루트 pom에 넣지 않은 pom이 있습니다(`APP/WEB-prod/pom.xml`, `APP/WEB-test/pom.xml`). `APP/WEB-dev/pom.xml` 파일과 "
     "좌표가 같음. 이 pom은 이번 실행에서 빌드하지 않았습니다."),
    ("프로필 안에서만 나열된 모듈은 따라가지 않았습니다(`APP/pom.xml` 파일의 프로필 dev에 있는 모듈 항목(`${env}/WEB`)은 "
     "따라갈 수 없음). 트리는 예전처럼 읽었고, 프로필만 나열한 pom은 아무 pom도 나열하지 않은 pom으로 다뤘습니다."),
    ("프로필 안에서만 나열된 모듈은 따라가지 않았습니다(`APP/pom.xml` 파일의 프로필 모듈 목록을 안전하게 치울 수 없음). "
     "트리는 예전처럼 읽었고, 프로필만 나열한 pom은 아무 pom도 나열하지 않은 pom으로 다뤘습니다."),
    ("sbmig가 실행하는 동안 치워 둔 프로필의 모듈 목록을 `APP/pom.xml`, `APP/DEPLOY/pom.xml` 파일에 되돌리지 못했습니다. "
     "빌드하기 전에 logs/profile-modules.json에 기록된 요소를 각 프로필에 다시 넣어 주세요."),
    ("같은 모듈이 두 번 나열되면 Maven이 빌드를 멈추기 때문에 `APP/pom.xml` 파일의 프로필(dev, prod)에서 모듈 목록을 "
     "뺐습니다. 그 모듈(`APP/BATCH`, `APP/WEB`)은 이제 루트 pom.xml에서 직접 나열합니다. 빌드는 프로젝트 루트에서 하시면 "
     "됩니다. `APP`에서 그 프로필로 빌드하면 이 모듈들은 함께 빌드되지 않습니다."),
    ("같은 모듈이 두 번 나열되면 Maven이 빌드를 멈추기 때문에 `APP/pom.xml` 파일의 프로필(dev, prod)에서 모듈 목록을 "
     "뺐습니다. 그 모듈(`APP/BATCH`)은 이제 루트 pom.xml에서 직접 나열합니다. 빌드는 프로젝트 루트에서 하시면 됩니다. "
     "`APP`에서 그 프로필로 빌드하면 이 모듈들은 함께 빌드되지 않습니다. 이제 어느 pom도 나열하지 않는 "
     "모듈(`APP/WEB-prod`, `APP/EAR`)이 있습니다. 빌드해야 하는 모듈은 루트 pom.xml에 추가해 주세요."),
    ("같은 모듈이 두 번 나열되면 Maven이 빌드를 멈추기 때문에 `APP/pom.xml` 파일의 프로필(dev)에서 모듈 목록을 뺐습니다. "
     "`APP`에서 그 프로필로 빌드하면 이 모듈들은 함께 빌드되지 않습니다. 이제 어느 pom도 나열하지 않는 모듈(`APP/EAR`)이 "
     "있습니다. 빌드해야 하는 모듈은 루트 pom.xml에 추가해 주세요."),
    ("같은 모듈이 두 번 나열되면 Maven이 빌드를 멈추기 때문에 `APP/pom.xml` 파일의 프로필(dev, prod)에서 모듈 목록을 "
     "뺐습니다. 그 모듈(`APP/WEB`)은 이제 루트 pom.xml에서 직접 나열합니다. 빌드는 프로젝트 루트에서 하시면 됩니다. "
     "`APP`에서 그 프로필로 빌드하면 이 모듈들은 함께 빌드되지 않습니다. 이제 어느 pom도 나열하지 않는 모듈(`APP/EAR`)이 "
     "있습니다. 빌드해야 하는 모듈은 루트 pom.xml에 추가해 주세요. `APP/WEB-prod` 모듈은 `APP/WEB` 모듈과 좌표가 같아 한 "
     "빌드에는 둘 가운데 하나만 넣을 수 있습니다. 이번 실행은 `APP/WEB` 모듈만 빌드해서 확인했습니다. `APP/WEB-prod` 모듈은 "
     "빌드하지 않았으므로 이관 뒤에 빌드되는지는 확인하지 못했습니다. 이제 `APP/WEB-prod` 모듈을 고르는 프로필은 없습니다. "
     "나열하려면 루트 pom.xml 파일에서 `APP/WEB` 대신 넣어야 하며, 함께 나열하면 Maven이 멈춥니다. `APP/X2` 모듈은 `APP/X` "
     "모듈과 좌표가 같아 한 빌드에는 둘 가운데 하나만 넣을 수 있습니다. 이번 실행은 `APP/X` 모듈만 빌드해서 확인했습니다. "
     "`APP/X2` 모듈은 빌드하지 않았으므로 이관 뒤에 빌드되는지는 확인하지 못했습니다. 이제 `APP/X2` 모듈을 고르는 프로필은 "
     "없습니다. 나열하려면 `APP/DEPLOY/pom.xml` 파일에서 `APP/X` 대신 넣어야 하며, 함께 나열하면 Maven이 멈춥니다."),
    ("프로젝트 루트에 pom.xml이 없어 sbmig가 최상위 pom(`APP`)을 나열하는 임시 루트 pom을 만들고 프로필의 모듈 목록을 치워 "
     "두었습니다. 실행이 프로젝트를 바꾸기 전에 끝났으므로 루트 pom을 지웠고 그 목록도 원래대로 되돌렸습니다."),
    ("프로젝트 루트에 pom.xml이 없어 sbmig가 최상위 pom(`APP`, `TOOLS`)을 나열하는 임시 루트 pom을 만들고 프로필의 모듈 "
     "목록을 치워 두었습니다. dry run은 아무것도 적용하지 않으므로 루트 pom을 지웠고 그 목록도 원래대로 되돌렸습니다."),
    ("프로젝트 루트에 pom.xml이 없어 sbmig가 최상위 pom(`APP`)을 나열하는 임시 루트 pom을 만들고 프로필의 모듈 목록을 치워 "
     "두었습니다. 실행이 프로젝트를 바꾸기 전에 끝났으므로 루트 pom을 지웠습니다."),
]


def test_v21z_em_end_of_run_lines_read_in_korean():
    """v2.1z-em: the new hand-over lines render whole, as a colleague writes them."""
    assert len(EM_LINES) == len(EM_KO)
    for line, ko in zip(EM_LINES, EM_KO):
        assert tr_line("ko", line) == ko
        assert not _wording_problems(ko), _wording_problems(ko)
        assert tr_line("en", line) == line
    # the line without profiles still reads as before (the profiles form is matched first)
    plain = ("no pom.xml at the project root: sbmig used a temporary root pom listing APP for this run and removed it "
             "again; the result keeps the project's own structure, build it from APP as before")
    assert "프로필" not in tr_line("ko", plain)


ROOT_KEPT_CHANGED = "the generated root pom.xml was changed during the run and now lists APP, TOOL: it stays in the result"


def test_root_kept_after_a_changed_module_list_reads_in_korean():
    """The hand-over line of a generated root kept because its <modules> changed during the run (v2.1z-co)."""
    assert tr_line("ko", ROOT_KEPT_CHANGED) == ("sbmig가 만든 루트 pom.xml이 실행 중에 바뀌어 지금은 `APP`, `TOOL` 모듈을 "
                                                "나열합니다. 그래서 결과에 그대로 두었습니다.")
    assert tr_line("en", ROOT_KEPT_CHANGED) == ROOT_KEPT_CHANGED


def test_an_ignored_file_that_was_not_put_back_reads_in_korean():
    from sbmig.core.workspace import unrestorable_note
    assert tr_line("ko", unrestorable_note("config/application-local.yml", False)) == (
        "되돌리지 못한 파일: `config/application-local.yml`. 프로젝트의 .gitignore가 숨기는 파일인데 이번 실행의 자동 수정이 "
        "이 파일을 바꿨고, 결과에는 바뀐 내용이 남아 있습니다. sbmig가 크기나 개수 제한 때문에 복사본을 두지 않은 파일이라 "
        "되돌릴 수 없었습니다. 처음 올린 프로젝트의 파일과 비교해 주세요.")
    assert "이 파일을 지웠고, 결과에는 이 파일이 없습니다." in tr_line("ko", unrestorable_note("data/big.bin", True))


HEDGED_PARTICLES = ("은(는)", "는(은)", "이(가)", "가(이)", "을(를)", "를(을)", "와(과)", "과(와)", "(으)로", "(이)")


def test_no_rule_output_hedges_a_particle_after_a_value(tmp_path, cfg):
    """A particle written both ways after a value (`…xml`은(는)`) reads machine-made: the sentence is rephrased instead
    (the value in brackets or before a noun). Every line the report tests feed, the restructure's included."""
    bad = {en: ko for en, ko in _korean_rule_outputs(tmp_path, cfg).items() if any(h in ko for h in HEDGED_PARTICLES)}
    assert not bad, bad
    assert not [v for v in KO.values() if any(h in v for h in HEDGED_PARTICLES)]


# A particle whose form depends on the last sound (은/는, 이/가, 을/를, 로/으로, 와/과) glued to a VALUE reads wrong for
# half of the values (「.action로」, 「/app/*는」): the Korean puts the value in brackets or before a noun instead.
SOUND_PARTICLE = r"(?:은|는|이|가|을|를|으로|로|와|과)"
# expressions whose value is Korean text the code builds, so the particle after them is fixed (expression: reason)
KOREAN_VALUES = {
    "who": "a Korean noun phrase in every file that uses the name (「`a` 라이브러리」, 「… 프레임워크 프로젝트」, 「조치 전 빌드」, "
           "「다른 의존성」 / 「의존성(`g:a`)」)",
    "_fw_who(r)": "「<이름> 프레임워크 프로젝트」 or 「사내 프레임워크 프로젝트」 (guide_ko._fw_who)",
    "_upgrade_fw(r)": "「<이름> 프레임워크」 or 「사내 프레임워크」 (guide_ko._upgrade_fw)",
    "fw": "the same 「… 프레임워크」 phrase (guide_ko: _upgrade_fw / the conversion section)",
    "pinned": "「pom에 적힌 버전(…)」 (guide_ko, the packaging adjustment)",
    "built": "「빌드는 성공했지만, 」 or empty: the next 「이」 is the determiner of 「이 파일」, not a particle",
    "lead": "「남은 N건」 or 「남은 취약점」 (remediations.report)",
}
# the files whose Korean templates the check reads
PARTICLE_FILES = ("sbmig/report/i18n.py", "sbmig/report/guide_ko.py", "sbmig/remediations/i18n.py",
                  "sbmig/remediations/report.py")


def _glued_particles(source: str) -> list[str]:
    tree = ast.parse(source)
    lead = re.compile(r"^`?" + SOUND_PARTICLE + r"(?!지)")         # 「N가지」 is a counter, not a particle
    hits: list[str] = []

    def is_value(expr: ast.expr) -> bool:
        if isinstance(expr, (ast.Constant, ast.JoinedStr)):
            return False
        if isinstance(expr, ast.IfExp) and all(isinstance(x, ast.Constant) for x in (expr.body, expr.orelse)):
            return False                                           # one of two fixed words
        return ast.unparse(expr) not in KOREAN_VALUES

    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            for a, b in zip(node.values, node.values[1:]):
                if isinstance(a, ast.FormattedValue) and isinstance(b, ast.Constant) and lead.match(str(b.value)) \
                        and is_value(a.value):
                    hits.append(f"{node.lineno}: {{{ast.unparse(a.value)}}}{str(b.value)[:8]}")
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and isinstance(node.right, ast.Constant) \
                and isinstance(node.right.value, str) and lead.match(node.right.value):
            last = node.left.right if isinstance(node.left, ast.BinOp) else node.left
            if is_value(last):
                hits.append(f"{node.lineno}: {ast.unparse(last)} + {node.right.value[:8]!r}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(r"[가-힣]", node.value):
            refs = r"(?:\\g<\w+>|\{\w+\})"
            hits += [f"{node.lineno}: {m.group(0)}" for m in re.finditer(refs + "`?" + SOUND_PARTICLE, node.value)]
    return hits


def test_no_korean_template_glues_a_sound_dependent_particle_to_a_value():
    root = Path(__file__).resolve().parents[2]
    found = {f: hits for f in PARTICLE_FILES if (hits := _glued_particles((root / f).read_text(encoding="utf-8")))}
    assert not found, found


def test_the_particle_check_finds_what_it_is_for():
    bad = ('X = {"a": "\\\\g<e>로 끝나는"}\nY = r"\\g<p>는 경로"\ndef f(m):\n    return f"{m.group(\'x\')}`를 붙여"\n'
           'Z = "{ga}가 없음"\nW = "a " + m.group("f") + "가 없다"\n')
    assert len(_glued_particles(bad)) == 5, _glued_particles(bad)
    ok = ('A = r"\\g<n>개는 \\g<p> 파일이 (\\g<x>)는"\nB = f"{who}가"\nC = ("API" if x else "lib") + "가"\n'
          'D = "{n}건"\nE = f"형태 {len(w)}가지"\n')
    assert not _glued_particles(ok), _glued_particles(ok)
