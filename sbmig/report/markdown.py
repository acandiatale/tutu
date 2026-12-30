"""영어 진단용 report.md를 만드는 모듈. 에이전트가 고치지 못한 것을 이어받는 as-is 담당 팀이 읽는다.
``report.language``가 ``ko``면 요청 담당자용 한국어 안내서(``guide_ko.py``)를 대신 반환한다.

`write_report` in writer.py calls `render_markdown` at the report stage. Section order: head table (with the
`SBMIG-RESULT` line) -> framework conversion -> framework upgrade -> in-house framework -> Handover -> Version tidy -> Packaged content -> Error list -> Fixes by case ->
Structure review -> Bundled jars -> vulnerability remediation -> Blocked -> javax API jars -> Manual follow-ups ->
Flags -> What we changed -> LLM usage and cost -> Notes -> Outputs. The Handover comes early because the owning team reads
only that section.

Every sentence goes through `tr` / `tr_line`: the English source text is the key of the table in i18n.py, so
a changed sentence needs the same change there. A remediation-only run (`remediation`) gets the short report
of `render_remediation_flow`. A run that refused an Ant project puts the company notice right under the
title (`intake_notice_lines`). An in-house framework project gets no restructure and no structure review:
those sections are absent and the framework block says so once. A new section goes into the Korean guide
(`guide_ko.py`) too.

The English output is pinned byte for byte by `tests/report/golden/`."""
from __future__ import annotations

import re
from collections import Counter, OrderedDict
from datetime import datetime
from typing import Any, Iterable, Optional

from sbmig.analyze import packaged
from sbmig.core.models import AdvisoryFinding, BlockedItem, BuildError, RunReport, StructureReview, USAGE_TEXT_MAX
from sbmig.errors.entries import resolved_text
from sbmig.fwconvert.carry import IN_RESULT as IN_RESULT_KEYS
from sbmig.fwconvert.carry import NOT_SCANNED, REGISTERED_TWICE

from .eol import LIBRARIES as EOL_LIBRARIES
from .eol import (advisory_state, completion_for, deleted_keys, is_value_check, no_try, removed_not_replaced,
                  rows_left, scan_incomplete, settings_rows, to_replace, touched, unavailable_artifact)
from .errors import (
    case_rows,
    counts_text,
    entries_of,
    entry_text,
    notes_text,
    review_changes,
    seen_groups,
    stats_text,
    status_counts,
    tries_text,
    where,
)
from .handover import (
    HTTP_BLOCKED_PREFIX,
    is_jsp_jakarta_note,
    jsp_jakarta_counts,
    pom_synthesis_counts,
    tr_reason,
    unknown_jar_commands,
    unknown_jars_system,
)
from .i18n import normalize, tr, tr_line
from .libversion import MAX_OUTCOMES_NAMED, Outcome, by_text, library_version, replacement_with_run_version, run_version
from .libversion import same_coordinates
from .result_line import (
    FLOOR_FLAG,
    conversion_complete,
    conversion_only_failed,
    passed_build_veto,
    report_build_ok,
    report_result_line,
    run_scope,
)

# 최종 빌드가 통과하지 않은 보고서에서 쓰는 설명. FLAG_HELP의 같은 플래그가 "빌드는 통과한다"고 말하는 경우만 있다
FLAG_HELP_NOT_BUILT = {
    "major-upgrade": "a fix raised a dependency across its major version or replaced a library, and the final build "
                     "did not pass: check it together with the remaining errors, then the runtime behaviour — see "
                     "\"Operator checks\" in the Handover",
    "jar-coordinates-unknown": "jars of the Ant project have no Maven coordinates (no pom.properties inside, not in "
                               "jar_names.yml, not found by sha1 in the repository): declared with `system` scope "
                               "(intake.unknown_jar) they are not packaged into the WAR — install them into Nexus "
                               "and replace the pom entries (commands in the Handover)",
}
# 보고서 "Flags" 섹션에 쓸 플래그별 설명. 값이 i18n.py STRINGS의 키이기도 하다. 바꾸면 번역도 함께 바꾼다
FLAG_HELP = {
    "test-compile-skipped": "main code builds, but test sources only compile with `-Dmaven.test.skip=true` "
                            "(see follow-ups) — fix the tests before relying on CI",
    "tests-skipped": "main code compiles and packages, but some tests fail at runtime: the jar was built with "
                     "`-DskipTests` (failing tests listed in follow-ups / unresolved)",
    "tests-not-compiled": "every build ran with `-Dmaven.test.skip=true` (build.skip_test_compile): test sources were "
                          "neither compiled nor run — the owning team compiles and fixes them",
    "time-budget-exhausted": "the run hit `loop.max_total_minutes`; remaining loops were skipped, verify still ran",
    "llm-budget-exhausted": "the run used all `loop.max_llm_calls`; remaining clusters were escalated",
    "dry-run": "dry run: decisions were computed but nothing was applied",
    "aborted": "the run stopped early (see follow-ups for the reason)",
    "mvn-not-found": "Maven was not runnable on this machine",
    "llm-unavailable": "the LLM failed twice in a row (transport/config); the cases still needing a fix script are "
                       "listed as blocked (llm_unavailable) — stored scripts and the final build still ran",
    "aborted:parent-not-found": "the configured in-house parent POM (or a build extension it declares) is not resolvable — nothing can build until it is "
                                "(see Blocked)",
    # Maven의 HTTP 차단 미러가 저장소를 거부한 경우. 프로젝트나 sbmig가 아니라 Maven settings를 고쳐야 한다
    "aborted:http-blocked": "Maven (3.8.1+) refused an HTTP repository through its blocker mirror (maven-default-http-blocker): "
                            "the project and sbmig are not the cause — fix the Maven settings (see the Handover's first line)",
    # 사내 부모의 as-is 버전이 저장소에 없는 경우. 설정의 버전으로 맞춰 레시피를 다시 실행했거나, 레시피 없이 계속했다
    "asis-parent-aligned": "the project's own version of the company parent was not in the repository: sbmig set the "
                           "configured version in those poms (openrewrite.unresolvable_asis_parent: align) — the recipes "
                           "ran on the target parent's classpath, not the as-is one (see the Handover)",
    "rewrite-skipped-asis-parent": "OpenRewrite did not run because an as-is parent pom is not in the repository: no "
                                   "recipe changed the code, the restructure replaced the parent and the fix loop did "
                                   "the rest (see the Handover)",
    "rewrite-parse-problems": "OpenRewrite could not parse some source files (see the phase notes / rewrite log): "
                              "recipes that need type information skipped them; what that leaves shows up in the "
                              "build",
    "javax-api-on-classpath": "javax EE API jars are still on the resolved classpath after the migration (section "
                              "\"javax API jars still on the classpath\"): the direct dependencies that drag them in "
                              "are compiled against javax and need Jakarta builds",
    "web-xml-registered": "web.xml servlets / filters / listeners / error pages were turned into a generated "
                          "WebXmlRegistrations @Configuration in the boot module (web.xml itself is not read by "
                          "Spring Boot) — verify the mappings in the Handover",
    "aggregator-generated": "the project had no pom.xml at its root but sibling poms that depend on each other (e.g. APP/BATCH, APP/WEB, APP/EAR) or one aggregator below the root (e.g. APP/pom.xml listing ../DEV): sbmig generated a root aggregator pom so they build in one reactor (layout.generate_aggregator); in a full migration the restructure then merges them into the company layout",
    "pom-only-left-out": "a top pom whose folder holds nothing but the pom was left out of this project without a root "
                         "pom (nothing to build); the file is left as it is",
    "pom-unreadable-left-out": "an unreadable pom.xml that no pom lists as a module or names as its parent was left "
                               "out of this run and named once; what it would build was neither converted nor built, "
                               "and the file is left as it is",
    "aggregator-removed": "the generated root pom was used only while the run worked and is not in the result; build from the top pom's folder as before",
    "profile-modules-not-restored": "sbmig set the <modules> of profiles aside for this run and could not put every one of them back: put the elements recorded in logs/profile-modules.json back before you build",
    "ear-without-modules": "the input was an EAR pom whose modules are not in the directory (e.g. APP/EAR alone): run sbmig on the directory that contains every module",
    "ear-module-dropped": "an EAR module (application-server packaging) was dropped: its modules were merged and the boot module is deployed instead; descriptors are kept under asis-ear/ and the context root is a follow-up",
    "war-overlay-moved": "a WAR dependency (maven-war-plugin overlay) was moved from the jar modules to the boot WAR — the overlay WAR must be resolvable from your repositories",
    "files-left-in-place": "files under the folder of a merged module that the restructure did not move were left in place — they are not part of the migrated build; see the Handover line per folder",
    "web-content-left": "web content that no pom references (e.g. a STATIC/ folder with JSPs / downloads) was left in place — serve it as before or move it into the front module",
    "jdk-not-21": "`mvn -v` reported another Java version than `build.require_java_major`: set build.java_home / "
                  "JAVA_HOME to a JDK 21 and run again",
    "llm-config-error": "the LLM is not configured (LLM_BASE_URL / LLM_API_KEY / LLM_MODEL in .env, or the "
                        "gateway rejected the key / model): LLM fixes were skipped — check with `sbmig llm-probe`",
    "major-upgrade": "a fix raised a dependency across its major version or replaced a library (the build passes): "
                     "the operator verifies the runtime behaviour — see \"Operator checks\" in the Handover",
    # Ant 프로젝트의 pom.xml을 합성한 경우와 좌표를 모르는 jar가 있는 경우.
    # 후자는 SBMIG-RESULT의 attn=에도 나온다
    "pom-synthesized": "the project had an Ant build.xml and no pom.xml: sbmig synthesized a pom.xml from build.xml "
                       "and the directories at intake (intake.ant_to_maven) and migrated it as a Maven project — see "
                       "\"Ant project: pom.xml synthesized\" in the Handover",
    "jar-coordinates-unknown": "jars of the Ant project have no Maven coordinates (no pom.properties inside, not in "
                               "jar_names.yml, not found by sha1 in the repository): declared with `system` scope "
                               "(intake.unknown_jar) the build passes, but they are not packaged into the WAR — "
                               "install them into Nexus and replace the pom entries (commands in the Handover)",
    # reactor에 두 번 나열된 모듈의 중복 <module> 줄을 접수에서 지운 경우. 되돌리는 방법은 후속 조치에 있다
    "reactor-duplicate-removed": "a module was listed twice in the reactor (e.g. by the root pom and as `../DEV` by a "
                                 "nested aggregator), which Maven refuses (\"is duplicated in the reactor\"): the "
                                 "nested aggregator's listing was removed at intake so the build runs — see Manual "
                                 "follow-ups",
    # boot/bin/pom.xml 같은 모듈 복사본 pom을 접수에서 무시한 경우. 후속 조치에 한 줄씩 남긴다
    "stray-pom-ignored": "a pom.xml with the same coordinates as a module that no pom lists (a stray copy in an IDE output / "
                         "backup folder such as `boot/bin/pom.xml`): ignored at intake — not built, not migrated, not shown "
                         "to the structure review; see Manual follow-ups",
    # JDK의 tools.jar를 가리키던 system scope 선언을 접수에서 지운 경우. 후속 조치에 한 줄 남긴다
    "jdk-tools-jar-removed": "the JDK's own `tools.jar` was declared as a system-scope dependency; JDK 9 and later have "
                             "no such file, so the declaration was removed at intake — see Manual follow-ups",
    # 선언과 다른 인코딩으로 저장된 pom을 변환 전에 맞춘 경우. 후속 조치에 한 줄 남긴다
    "pom-encoding-corrected": "a pom's XML declaration named another encoding than the one its Korean text was saved in "
                              "(OpenRewrite cannot read such a pom): sbmig made it consistent before the automatic "
                              "conversion, the Korean text unchanged — see Manual follow-ups",
    # 자동 변환이 실패했는데 실행은 이어 간 경우. 후속 조치 첫 줄에 적용하지 못한 레시피 세트와 원인을 남긴다
    "rewrite-failed": "the automatic conversion (OpenRewrite) failed and its recipe sets were not applied — see the first "
                      "line of Manual follow-ups",
    # 변환 전 산출물에 있던 파일이 결과 산출물에 없는 경우. 판정은 바꾸지 않는다
    "packaged-content-missing": "files the as-is build put into its artifacts (classes, classpath resources, web files, "
                                "web.xml, other archives) are not in the result's artifacts: the application may build "
                                "and still not start — see \"Packaged content\" and the Handover; exit code and "
                                "`build=` are unchanged",
    # web.xml이 선언한 컨텍스트 파일을 트리에서도, 기존 빌드 산출물 목록에서도 찾지 못한 경우. 판정은 바꾸지 않는다
    "legacy-context-not-found": "a Spring context file that web.xml declares is no file of the migrated project and "
                                "the as-is artifacts did not tell which project file it is: it is not imported, and "
                                "the application starts without it until it is provided — see the Handover; exit code "
                                "and `build=` are unchanged",
    # 생성한 등록 클래스에서 web.xml 등록이 주석 처리된 채 결과에 남은 경우. 판정은 바꾸지 않는다
    # 생성한 내장 Tomcat 보완 파일이 실행이 쓴 그대로가 아닌 경우(두 흐름 모두). 판정은 바꾸지 않는다
    "tomcat-safeguard-changed": "a class or `META-INF/context.xml` that sbmig generated so that the embedded or an "
                                "external Tomcat 11 serves the pages as before is no longer as the run wrote it "
                                "(changed or removed): pages may come back empty or a servlet may not be called — "
                                "see the Handover line (in a framework upgrade, the upgrade's check items)",
    "webxml-registration-disabled": "a filter, servlet or listener that web.xml declares is commented out in the "
                                    "generated WebXmlRegistrations: the delivered application does not register it "
                                    "— see the Handover line per registration",
    # 모듈 밖 폴더에서 산출물을 만들던 모듈의 파일을 표준 폴더로 옮기고, 원래 산출물이 같음을 확인한 경우
    "layout-normalized": "a module built its artifact from folders outside itself: sbmig moved those files into the "
                         "module's standard Maven folders, removed from its pom what reached outside, rebuilt the "
                         "as-is artifact from the new layout and found it the same, and migrated that tree — the "
                         "owners' folders were reorganised, see the Handover",
    # 옮긴 채로 이관했지만 다시 만든 원래 산출물에 다른 항목이 있는 경우
    "layout-differs": "the as-is artifact rebuilt after the files were moved into the module is not the same as the "
                      "original in a few entries; the files stayed moved and the run went on — the entries are named in "
                      "the Handover, check them in the result",
    # 옮겨 보았지만 원래 산출물이 같지 않아 모두 되돌린 경우. 실행은 올린 배치 그대로 이어 간다
    "layout-not-normalized": "a module builds its artifact from folders outside itself; moving those files into the "
                             "module was tried and undone because the rebuilt as-is artifact was not the same (or "
                             "could not be built): the run went on with the layout as uploaded — see the Handover",
    # 빌드 뒤 버전 정리의 빌드가 실패한 뒤 pom을 되돌리지 못한 경우. 결과는 어느 빌드로도 확인되지 않았다
    "version-tidy-unconfirmed": "the version tidy after the final build could not put the poms back after a failed "
                                "build: the delivered poms were not confirmed by any build — see \"Version tidy\"",
    # 지원 종료 라이브러리 마무리의 실패한 시도를 되돌리지 못한 경우. 결과는 어느 빌드로도 확인되지 않았다
    "library-completion-unconfirmed": "the end-of-life library completion could not put the project back after a try "
                                      "(a try whose build failed, or an ignored file a try changed): the delivered tree "
                                      "was not confirmed by any build — see \"End-of-life libraries\" and Manual "
                                      "follow-ups",
    # 저장소에 jar만 있고 pom이 없는 라이브러리를 sbmig가 만든 최소 pom으로 빌드한 경우. 후속 조치에 한 줄 남긴다
    "pomless-library": "a library's repository has its jar but no pom: the build used a minimal pom that sbmig wrote into "
                       "the server's local Maven repository, so Maven does not know that library's own dependencies — "
                       "see Manual follow-ups",
    # 어느 pom도 선언하지 않은 jar가 프로젝트 안에 있는 경우.
    # 빌드 오류가 그 jar를 필요로 하면 수정 루프가 연결한다
    "bundled-jars": "jars sit in the tree (e.g. WEB-INF/lib) that no pom declares — the as-is IDE build compiled against "
                    "them, Maven does not: when a build error needs one, sbmig wires it into the module pom (`sbmig-bundled`: "
                    "a normal dependency when the repository has its coordinates, else system scope + includeSystemScope) — "
                    "see \"Bundled jars (declared by no pom)\" and the Handover",
    # 최종 빌드 뒤에 저장소의 라이브러리로 바꾸고 jar 파일을 지운 경우와, 확인하지 못해 되돌린 경우
    "bundled-jars-removed": "jar files of the project were removed after the final build passed, because the build takes "
                            "the same libraries from the repository; a rebuild confirmed the result — see \"Bundled jars "
                            "(declared by no pom)\" and the Handover",
    "bundled-jars-unconfirmed": "jar files whose libraries the repository has were removed after the final build passed, "
                                "but a rebuild did not confirm the result: everything was put back and no jar file was "
                                "removed — see the Handover",
    "bundled-jars-not-restored": "jar files whose libraries the repository has were removed after the final build "
                                 "passed, the result was not confirmed and some files could not be put back: no build "
                                 "confirmed the delivered result, so the run is not a success — see the Handover",
    "no-root-pom": "the project has no pom.xml at its root and sbmig could not generate one (the top-level poms are "
                   "not one application and not MSA services): the run stopped before any Maven call — add a root "
                   "pom.xml or run sbmig on each application's directory",
    # 소스가 모듈의 소스 루트가 아니라 프로젝트의 다른 곳에 있는 경우. 소스가 이관되지 않았으니 성공이 아니다
    "hollow-reactor": "the Maven reactor compiles no sources: the java / JSP files lie outside its modules' source and "
                      "web roots and were not migrated (the as-is build only packaged files produced elsewhere) — the "
                      "run is not a success; map the sources into the modules first (see the Handover's first line)",
    "sources-outside-reactor": "more java files lie outside the modules' source roots than inside them: they are "
                               "neither built nor migrated — check whether they belong to the application",
    # Oracle ADF 프로젝트는 변환하지 않는다.
    # 근거가 두 계열 이상이면 분석에서 멈춘다. 한 계열이면 흔적으로만 남긴다
    "adf-project": "an Oracle ADF (JDeveloper) project (two or more evidence families: BC4J XML, oracle.jbo / oracle.adf "
                   "imports, ADF Model bindings, ADF Faces / task flows): conversion is not possible — ADF 프로젝트라 변환이 "
                   "불가능합니다; the run stopped at analyze (intake.adf_policy: stop) — see \"ADF sizing\" and the Handover's "
                   "first line",
    "adf-traces": "ADF evidence of one family only (not rejected): the conversion went on — check whether this is an ADF "
                  "project (ADF 흔적: 변환은 계속하되 확인 필요; see \"ADF sizing\")",
    # Struts 1 프로젝트는 변환하지 않는다. 코드가 쓰고 설정이나 빌드가 가져오면 접수에서 멈춘다
    # 서블릿 등록과 action 매핑으로 정한 프로젝트는 STRUTS1_REGISTRATION_HELP를 쓴다
    "struts1-project": "the project uses Struts 1: its own code uses it, and web.xml / a struts-config file wires it or "
                       "the build brings it; Struts 1 is built on javax.servlet only and has no Jakarta release. By "
                       "default (intake.struts1_policy: stop) the run stops at intake before any Maven call — see "
                       "\"Struts 1 sizing\" and the Struts 1 line of the Handover",
    "struts1-traces": "Struts 1 evidence that does not make a Struts 1 project (no code of the project uses it, or "
                      "nothing wires or brings it): not refused, the conversion went on — check whether Struts 1 is "
                      "still used (see \"Struts 1 sizing\")",
    "struts1-check-incomplete": "the Struts 1 check could not read every part of the tree, and what it found does not "
                                "make a Struts 1 project: the run went on — check whether the project uses Struts 1 "
                                "(see \"Struts 1 sizing\")",
    # 회사가 지원하는 버전보다 낮은 사내 프레임워크를 쓰는 프로젝트는 변환하지 않는다
    "framework-version-unsupported": "the project uses the in-house framework at a version below the lowest one the "
                                     "company supports (framework.min_supported_version): the run was refused before "
                                     "any conversion — see the framework line of the Handover",
    # parent_manages_spring_boot가 true인데 사내 부모 체인이 Boot BOM을 import하지 않는 경우
    "parent-chain-no-boot-bom": "artifacts.parent_manages_spring_boot is true but the in-house parent chain does not "
                                "import the Spring Boot BOM: the versions it does not manage were pinned from the "
                                "target Boot BOM — import spring-boot-dependencies in base-parent (see the Handover's "
                                "first line)",
    # 사내 프레임워크 아티팩트를 찾은 실행. 범위(JDK와 jakarta만 또는 전체 이관)는 보고서 맨 위 절에 있다
    "framework-project": "the project uses an in-house framework artifact (framework.artifacts) — see the framework "
                         "block at the top of the report for where it was found and what this run did",
    "framework-converted": "the in-house framework project was converted at intake into a generated Spring Boot "
                           "project — see \"Framework conversion\" at the top of the report",
    # 원본 web.xml의 선언이 전환 결과에 없는 경우. 옮기지 않고 알리기만 한다
    "webxml-not-carried": "the source web.xml declared filters, servlets, listeners or settings that the generated "
                          "project does not have — see \"web.xml declarations not carried\" under \"Framework "
                          "conversion\"",
    # 전환이 원본의 클래스, 라이브러리, 빈 설정을 옮긴 경우와 옮기지 않은 것이 있는 경우. 둘 다 주의 코드가 아니다
    "own-code-carried": "the conversion carried the project's own classes, libraries, Spring bean files or "
                        "properties files into the generated project; start-up was not tried — see \"Own code "
                        "carried over\" under \"Framework conversion\"",
    # 서비스 XML과 SQL 파일이 없는 프로젝트를 전환한 경우. 주의 코드가 아니다
    "convert-forced": "the project has no service XML and no SQL file of the framework: the conversion generated no "
                      "code from service definitions and carried the project's classes, libraries, bean settings "
                      "and pages — see \"Framework conversion\" at the top of the report",
    "own-code-left": "some of the project's own classes, libraries, bean definitions or settings were not carried "
                     "over — see \"Framework conversion\" for the list by reason",
    # 프레임워크를 쓰던 클래스를 LLM이 옮겨 써서 결과에 넣은 경우. 주의 코드가 아니다
    "own-code-ported": "after the build passed, the LLM rewrote classes that used the framework and they came into "
                       "the result with their beans; start-up was not tried — see \"Classes rewritten from the "
                       "framework\" under \"Framework conversion\"",
    # 옮겨 쓴 클래스를 되돌린 뒤 프로젝트를 원래대로 되돌리지 못한 경우. 결과는 어느 빌드로도 확인되지 않았다
    "convert-port-unconfirmed": "the LLM rewrite of the framework classes was rolled back and the tree could not be "
                                "put back to the commit before it: the delivered tree was not confirmed by any build "
                                "— see Manual follow-ups",
    # XML 빈 정의를 LLM이 Java 설정 클래스로 옮긴 경우. 주의 코드가 아니다
    "bean-java-applied": "after the build passed, definitions of the imported Spring XML were moved to Java "
                         "configuration classes, by the LLM or by a fixed rule; start-up was not tried — see \"Bean definitions as Java "
                         "configuration\"",
    # 옮긴 것을 되돌린 뒤 프로젝트를 원래대로 되돌리지 못한 경우. 결과는 어느 빌드로도 확인되지 않았다
    "bean-java-unconfirmed": "the step that rewrote the XML bean definitions as Java configuration could not put the "
                             "tree back to the commit before it: the delivered tree may hold part of the rewrite and "
                             "was not confirmed by any build — see Manual follow-ups",
    # 업그레이드의 종류(upgrade_kind)와 상관없이 맞는 말만 쓴다. 무엇을 했는지는 업그레이드 절이 말한다
    "framework-upgraded": "the in-house framework upgrade was applied after the recipes — what it changed is in "
                          "\"Framework upgraded\" at the top of the report",
}
FLAG_PREFIX_HELP = {
    "stopped-after-": "the run was stopped on purpose after this phase (--stop-after)",
    "aborted:": "the run stopped early (see Blocked / follow-ups)",
    "infra:": "the run ended for an infrastructure reason (LLM gateway, Maven, JDK, repository / Nexus, disk), not "
              "because of the project: fix the environment and run it again (a fleet re-queues the project)",
}
BLOCKED_TITLE = "Blocked — needs human / library action"
HANDOVER_TITLE = "Handover — what we replaced, what is yours"
PROPERTIES_TITLE = "Properties to set before running"
JAVAX_JARS_TITLE = "javax API jars still on the classpath"
FRAMEWORK_TITLE = "In-house framework project"     # JDK 21과 jakarta만 적용한 실행
FRAMEWORK_FULL_TITLE = "In-house framework"         # 프레임워크를 찾았지만 전체 이관을 실행한 경우
ADF_TITLE = "ADF sizing"                       # Oracle ADF 프로젝트를 다시 만들지 판단할 수치
REVIEW_TITLE = "Structure review"
BUNDLED_TITLE = "Bundled jars (declared by no pom)"
UNSUPPORTED_MARK = "(sbmig check) not in the material: "   # sbmig.review.parse.UNSUPPORTED_MARK와 같은 값
REVIEW_MAX_ROWS = 30
REVIEW_FILES_SHOWN = 8


# 프로젝트 코드는 Struts 1을 쓰지 않지만 web.xml의 서블릿 등록과 action 매핑으로 Struts 1 프로젝트로 정한 경우의 플래그 설명
STRUTS1_REGISTRATION_HELP = (
    "the project runs Struts 1: web.xml registers the Struts 1 servlet and the struts-config files it reads map actions "
    "to it, though no code of the project uses Struts 1; Struts 1 is built on javax.servlet only and has no Jakarta "
    "release. "
    "By default (intake.struts1_policy: stop) the run stops at intake before any Maven call — see \"Struts 1 sizing\" "
    "and the Struts 1 line of the Handover")


# 다시 만든 산출물에 다른 항목이 있는데 옮긴 채로 둔 실행의 ``layout-normalized`` 설명. 똑같음을 확인했다고 쓰지 않는다
NORMALIZED_DIFFERS_HELP = (
    "a module built its artifact from folders outside itself: sbmig moved those files into the module's standard Maven "
    "folders, removed from its pom what reached outside, and migrated that tree — the owners' folders were "
    "reorganised, see the Handover")


# 옮긴 파일을 되돌리고 멈춘 실행의 ``layout-not-normalized`` 설명. 올린 구조로 이관했다고 쓰지 않는다
NOT_NORMALIZED_STOPPED_HELP = (
    "a module builds its artifact from folders outside itself; moving those files into the "
    "module was tried and undone because the rebuilt as-is artifact was not the same (or could not be built): the run "
    "stopped there, before the migration — see the Handover")


def _stopped_not_normalized(report: Any) -> bool:
    """모듈 밖의 파일을 모듈 안으로 옮기지 못해 멈춘 실행이면 True를 반환한다. 중단 사유 줄로 안다."""
    from sbmig.restructure.normalize import STOP_CAUSE
    return any(str(m).startswith(ABORT_PREFIX) and STOP_CAUSE in str(m)
               for m in getattr(report, "manual_followups", None) or [])


def _struts1_basis(report: Any) -> str:
    """이 프로젝트를 무엇을 보고 Struts 1 프로젝트로 정했는지를 반환한다. 보고서가 경우에 맞는 설명을 고를 때 쓴다.
    ``code``는 프로젝트 코드가 Struts를 쓰는 경우, ``registration``은 코드 없이 서블릿 등록과 action 매핑으로 정한 경우다.
    빈 문자열이면 Struts 1 검사 기록이 없거나 그렇게 정한 프로젝트가 아니다."""
    s = getattr(report, "struts1", None)
    if s is None:
        return ""
    from sbmig.analyze.struts1 import project_basis
    return project_basis(s)


def flag_help(flag: str, lang: str = "en", report: Any = None) -> Optional[str]:
    """플래그 하나의 설명을 반환한다. 정확한 이름을 먼저 찾고, 없으면 ``infra:`` 같은 접두어의 설명을 쓴다.
    모르는 플래그이면 None을 반환한다. 최종 빌드가 통과하지 않은 보고서에는 빌드가 통과한다고 쓰지 않는 설명을 쓴다.
    서블릿 등록으로 정한 Struts 1 프로젝트와, 다른 항목이 있는데 옮긴 채로 둔 실행, 옮기지 못해 멈춘 실행에는
    그 경우의 설명을 쓴다."""
    if report is not None and flag in FLAG_HELP_NOT_BUILT and not report_build_ok(report):
        return tr(lang, FLAG_HELP_NOT_BUILT[flag])
    if flag == "struts1-project" and report is not None and _struts1_basis(report) == "registration":
        return tr(lang, STRUTS1_REGISTRATION_HELP)
    if flag == "layout-normalized" and getattr(getattr(report, "layout_normalization", None), "difference_counts", None):
        return tr(lang, NORMALIZED_DIFFERS_HELP)
    if flag == "layout-not-normalized" and report is not None and _stopped_not_normalized(report):
        return tr(lang, NOT_NORMALIZED_STOPPED_HELP)
    if flag in FLAG_HELP:
        return tr(lang, FLAG_HELP[flag])
    h = next((h for p, h in FLAG_PREFIX_HELP.items() if flag.startswith(p)), None)
    return tr(lang, h) if h is not None else None


def blocked_count_line(items: list[BlockedItem], lang: str = "en") -> str:
    """차단 항목을 ``N item(s) - <차단 이유> <개수>, …`` 형태의 한 줄로 요약한다. 많은 이유가 앞에 온다."""
    reasons = Counter(b.reason.value for b in items)
    return tr(lang, "{n} item(s) — ", n=len(items)) + ", ".join(f"{k} {v}" for k, v in reasons.most_common())


def _blocked_who(b: BlockedItem, lang: str = "en") -> str:
    """차단 표의 "artifact / owner class" 칸 값을 만든다. 아티팩트가 없으면 소유 클래스를 쓴다."""
    if b.artifact is not None:
        who = f"`{b.artifact.coordinates}`"
        if b.via_direct is not None:            # dependency:tree로 찾은, javax API jar를 가져오는 라이브러리
            who += f" ← `{b.via_direct.coordinates}`"
        elif len(b.via) == 2:
            who += tr(lang, " ← declared in the pom")
        return who + (tr(lang, " (class `{owner}`)", owner=b.owner_class) if b.owner_class else "")
    if b.owner_class:
        return tr(lang, "class `{owner}`", owner=b.owner_class)
    return "-"


def _blocked_types(b: BlockedItem) -> str:
    if b.required_type or b.found_type:
        return f"`{b.required_type or '?'}` → `{b.found_type or '?'}`"
    return "-"


def blocked_rows(items: list[BlockedItem], lang: str = "en") -> list[str]:
    """"Blocked" 섹션의 표 줄을 만든다.
    한 줄에 이유, 아티팩트, 타입, 파일, 시도 수, 제안을 담는다. 사람이나 라이브러리 담당자가 할 일이 한 줄에 보인다."""
    rows = [tr(lang, "| reason | artifact / owner class | required → found | files | attempts | suggestion |"),
            "|---|---|---|---|---|---|"]
    for b in items:
        files = ", ".join(f"`{f}`" for f in b.files[:5]) + (f" (+{len(b.files) - 5})" if len(b.files) > 5 else "")
        rows.append(f"| `{b.reason.value}` ({b.phase.value}) | {_cell(_blocked_who(b, lang), 160)} | "
                    f"{_cell(_blocked_types(b), 200)} | {_cell(files or '-', 400)} | {b.attempts} | "
                    f"{_cell(tr_line(lang, b.suggestion), 500)} |")
    return rows


def _in_house_groups(r: RunReport, cfg: Any = None) -> list[str]:
    """사내 groupId 목록을 반환한다. 사내 라이브러리에 Jakarta 빌드를 요청하라고 안내할지 정할 때 쓴다.
    설정의 parent, 필수, 선택 아티팩트 그룹과 인수인계에 있는 최종 parent의 그룹을 합친다.
    Spring 그룹은 넣지 않는다."""
    out: list[str] = []
    arts = getattr(cfg, "artifacts", None) if cfg is not None else None
    if arts is not None:
        try:
            out += [s.group_id for s in [*arts.parent_specs(), *arts.mandatory, *arts.optional]]
        except Exception:  # pragma: no cover
            pass
    h = r.handover
    if h is not None and h.parent_after:
        out += [c.strip().split(":", 1)[0] for c in h.parent_after.split(",") if ":" in c]
    return [g for g in dict.fromkeys(out) if g and not g.startswith("org.springframework")]


def _javax_what_to_do(j: Any, groups: list[str], lang: str = "en", cfg: Any = None) -> str:
    """javax jar 줄의 "what to do" 칸 값을 만든다.
    - ``via`` 라이브러리가 jakarta 라이브러리 표에 있으면 그 버전(좌표가 바뀌었으면 새 좌표)을 안내한다
    - 사내 그룹이면 사내 Jakarta 빌드를 요청하라고 안내한다
    - ``via`` 없이 pom에 직접 선언됐으면 선언을 지우라고 안내한다
    - 그 밖에는 업그레이드나 교체를 안내한다"""
    via = j.via
    if via is not None:
        try:
            from sbmig.core.jakarta_libraries import company_libraries_file, jakarta_library_for
            lib = jakarta_library_for(via.key, company_path=company_libraries_file(cfg) if cfg is not None else None)
        except Exception:  # pragma: no cover - 지식 표를 읽지 못한 경우
            lib = None
        if lib is not None:
            if via.key != lib.key:                       # 예전 좌표인 경우. 예: ch.simas.qlrm, org.qlrm
                txt = tr(lang, "coordinates changed: relocate to `{key}:{version}` (jakarta.* since {since})",
                         key=lib.key, version=lib.version, since=lib.jakarta_since)
            else:
                txt = tr(lang, "raise to {version} (jakarta.* since {since})", version=lib.version,
                         since=lib.jakarta_since)
            if lib.requires_java:
                txt += tr(lang, ", requires Java {java}", java=lib.requires_java)
            return txt + (f" — {lib.note}" if lib.note else "")
        if any(via.group_id == g or via.group_id.startswith(g + ".") for g in groups):
            return tr(lang, "in-house → Jakarta build")
        return tr(lang, "upgrade / replace")
    if j.declared:
        return tr(lang, "remove the declaration from the pom")
    return tr(lang, "upgrade / replace")


def javax_api_lines(r: RunReport, lang: str = "en", cfg: Any = None) -> list[str]:
    """``## javax API jars still on the classpath`` 섹션을 만든다. 없으면 빈 목록을 반환한다.
    javax 기반 라이브러리가 남아 있으면 빌드가 통과해도 jakarta 타입을 넘기는 코드가 실행 시 실패한다.
    그래서 따로 보여 준다.

    Data: `report.javax_api_inventory` (`RunReport.javax_api_jars`)."""
    jars = list(r.javax_api_jars or [])
    if not jars:
        return []
    groups = _in_house_groups(r, cfg)
    L = [f"## {tr(lang, JAVAX_JARS_TITLE)}", "",
         tr(lang, "{n} javax EE API jar(s) are still on the resolved classpath after the migration "
                  "(`mvn dependency:tree`). The library in \"via\" is compiled against javax: code that passes "
                  "jakarta.* types to it does not compile, and it fails at runtime.", n=len(jars)), "",
         tr(lang, "| artifact | module | scope | via (direct dependency) | declared in pom | what to do |"),
         "|---|---|---|---|---|---|"]
    for j in jars:
        via = f"`{j.via.coordinates}`" if j.via is not None else "-"
        L.append(f"| `{_cell(j.artifact.coordinates, 120)}` | {_cell(j.module or tr(lang, '(root)'), 60)} | "
                 f"{j.scope or '-'} | {_cell(via, 120)} | {tr(lang, 'yes') if j.declared else tr(lang, 'no')} | "
                 f"{_cell(_javax_what_to_do(j, groups, lang, cfg), 400)} |")
    L.append("")
    return L


def _evidence_line(e: Any, lang: str) -> str:
    """프레임워크 근거 하나를 보고서 한 줄로 만든다. 값 뒤에는 받침과 관계없는 조사만 쓴다."""
    head = f"`{_cell(e.artifact, 160)}`" + (f" {_cell(e.version, 40)}" if e.version else "")
    where_ = _cell(e.where or "-", 200)
    if e.source == "direct":
        return tr(lang, "{artifact}: declared directly in `{where}`", artifact=head, where=where_)
    if e.source == "parent":
        if e.parent:
            return tr(lang, "{artifact}: inherited from the parent pom `{parent}` (module `{where}`)", artifact=head,
                      parent=_cell(e.parent, 200), where=where_)
        return tr(lang, "{artifact}: inherited from a parent pom (module `{where}`)", artifact=head, where=where_)
    if e.source == "bundled":
        return tr(lang, "{artifact}: jar in the tree (`{where}`)", artifact=head, where=where_)
    if e.via:
        return tr(lang, "{artifact}: brought by another library, path `{via}` (module `{where}`)", artifact=head,
                  via=_cell(" > ".join(e.via), 400), where=where_)
    return tr(lang, "{artifact}: brought by another library (module `{where}`)", artifact=head, where=where_)


def _remediation_ran(r: RunReport) -> bool:
    """이관 뒤 취약점 조치를 실제로 실행했는지 확인한다. 건너뛴 조치는 실행하지 않은 것으로 본다."""
    rem = getattr(r, "remediation", None)
    return isinstance(rem, dict) and str(rem.get("status") or "") not in ("", "skipped")


def no_fix_loop(r: RunReport) -> bool:
    """프레임워크 프로젝트를 변환과 빌드 1회로 끝낸 실행(수정 루프 없음)인지 확인한다.
    분석에 ``framework.fix_loop: false``가 기록됐고, 수정 시도가 하나도 없으면 True다.

    Contract: docs/INTERFACES.md "v2.1z-aw"."""
    use = getattr(getattr(r, "profile", None), "framework", None)
    if run_scope(r) is None or use is None or bool(getattr(use, "fix_loop", False)):
        return False
    return not any(pr.attempts for pr in r.phases or [])


def converted_nothing(r: RunReport) -> bool:
    """변환만 하는 실행에서 빌드는 통과했지만 자동 변환이 실패했는지 확인한다.
    이런 실행은 바뀐 것이 없다. 그래서 성공이 아니다.

    "The build passed" is the `build=` token's rule (`report_build_ok`): `build_passed` when the report has it,
    else the final build. Contract: docs/INTERFACES.md "v2.1z-ay"."""
    return conversion_only_failed(r) and report_build_ok(r)


def result_label(r: RunReport, lang: str = "en") -> str:
    """머리 표의 결과 칸을 만든다. 빌드는 통과했지만 변환이 실패한 실행은 그렇다고 쓴다.
    사내 프레임워크 실행이 변환을 마쳤으면 빌드가 실패해도 변환 완료로 쓴다.

    최종 빌드는 통과했지만 소스 없는 reactor나 재구성 실패로 성공이 아닌 실행은 빌드 실패로 쓰지 않는다.

    Order: NOT CONVERTED first, then BUILD SUCCESS, then CONVERTED when `conversion_complete` holds, then SOURCES
    NOT MIGRATED / RESTRUCTURE FAILED when `passed_build_veto` names the flag, else NOT BUILDING. Only the label
    moves; the error sections, `SBMIG-RESULT` and the exit code stay.
    Contract: docs/INTERFACES.md "v2.1z-ck", "v2.1z-cp"."""
    # tr의 원문은 리터럴로 쓴다. tests/report/test_report_i18n.py가 번역 표와 대조하기 때문이다
    if converted_nothing(r):
        return tr(lang, "❌ NOT CONVERTED (the build passed)")
    if r.success:
        return tr(lang, "✅ BUILD SUCCESS")
    if conversion_complete(r) and upgraded(r):
        return tr(lang, "✅ UPGRADED AND CONVERTED (the build does not pass)")
    if conversion_complete(r):
        return tr(lang, "✅ CONVERTED (the build does not pass)")
    veto = passed_build_veto(r)
    if veto == "hollow-reactor":
        return tr(lang, "❌ SOURCES NOT MIGRATED (the build passed)")
    if veto == "restructure-failed":
        return tr(lang, "❌ RESTRUCTURE FAILED (the build passed)")
    return tr(lang, "❌ NOT BUILDING")


def fix_loop_setting(use: Any) -> str:
    """이 실행의 수정 루프를 정한 설정 이름을 반환한다. 분석이 업그레이드 방식으로 적은 실행은 ``upgrade.fix_loop``다.
    그 밖은 ``framework.fix_loop``다(업그레이드를 접수나 분석에서 건너뛴 실행도 그렇다).

    The analysis module's helper decides when it exists (`sbmig.analyze.framework.fix_loop_key`); otherwise the
    profile's `way` (written by `Orchestrator._mark_upgraded` together with `fix_loop = upgrade.fix_loop`)."""
    try:
        from sbmig.analyze import framework as fw
        helper = getattr(fw, "fix_loop_key", None)
        if callable(helper):
            return str(helper(use))
    except Exception:  # noqa: BLE001 - 도우미가 없으면 프로필로 정한다
        pass
    return "upgrade.fix_loop" if getattr(use, "way", "") == "upgrade" else "framework.fix_loop"


# 업그레이드 방식 줄의 지난 문장 가운데 고쳐 쓰는 것. 분석 모듈이 같은 말로 바꾸면 아무것도 하지 않는다
_LOOP_PAST_OLD = "빌드 오류 자동 수정은 설정(upgrade.fix_loop)에 따라 켜 두었습니다."
_LOOP_PAST_NEW = "빌드 오류는 자동으로 고치도록 했습니다."
_REASON_ELSEWHERE = " 그 이유는 다른 항목에 있습니다."


# 모듈 밖 폴더의 파일을 모듈로 옮긴 실행에서 맞지 않는 문장과 그 대신 쓰는 문장
NOT_RESTRUCTURED_KO = "프로젝트 구조는 바꾸지 않았습니다."
NORMALIZED_STRUCTURE_KO = "모듈 밖 폴더의 파일을 모듈로 옮긴 것 말고는 프로젝트 구조를 바꾸지 않았습니다."


# 모듈 밖 폴더 정리를 한 실행의 프레임워크 인수인계 줄에서 바꿔 쓰는 말. 하지 않은 재구성이 무엇인지 분명히 쓴다
NORMALIZED_WORDS_KO = ((NOT_RESTRUCTURED_KO, NORMALIZED_STRUCTURE_KO),
                       ("구조 정리, 사내 부모 pom 적용, 구조 검토는", "회사 표준 구조로 바꾸는 재구성, 사내 부모 pom 적용, 구조 검토는"),
                       ("JDK 21과 Jakarta만 적용했고 구조 정리와 구조 검토는 하지 않았습니다.",
                        "모듈 밖 폴더의 파일을 모듈로 옮긴 뒤 JDK 21과 Jakarta만 적용했고, 회사 표준 구조로 바꾸는 재구성과 구조 "
                        "검토는 하지 않았습니다."))
# 프레임워크 절의 "하지 않은 일" 줄(영어, 한국어)
NOT_DONE_NORMALIZED = {"en": ("Not done: restructure, ", "Not done: restructure into the company layout, "),
                       "ko": ("하지 않은 일: 구조 정리, ", "하지 않은 일: 회사 표준 구조로 바꾸는 재구성, ")}


def normalized_words(line: str) -> str:
    """모듈 밖 폴더 정리를 한 실행의 프레임워크 인수인계 줄을 맞는 말로 바꾼다. 해당하는 말이 없으면 그대로 반환한다."""
    text = str(line)
    for old, new in NORMALIZED_WORDS_KO:
        text = text.replace(old, new)
    return text


def fed_elsewhere(r: Any) -> list[dict[str, Any]]:
    """원래 빌드가 다른 모듈의 폴더에 넣어 주던 파일 가운데, 이제 넣지 않게 된 것의 기록을 반환한다.
    이관 전에 모듈 밖 폴더를 정리하면서 그 복사 작업을 지운 경우다. 산출물 비교가 이 파일을 세지 않으므로 보고서에 따로 알린다.
    빈 목록이면 그런 정리를 하지 않았거나 영향을 받은 다른 모듈이 없다."""
    if not layout_normalized(r):
        return []
    from sbmig.restructure.normalize import FED_ELSEWHERE
    return [x for x in (getattr(r.layout_normalization, "removals", None) or [])
            if isinstance(x, dict) and str(x.get("kind") or "") == FED_ELSEWHERE]


def layout_normalized(r: Any) -> bool:
    """이관 전에 모듈 밖 폴더의 파일을 모듈로 옮긴 실행이면 True를 반환한다. 기록의 상태가 normalized일 때다."""
    return getattr(getattr(r, "layout_normalization", None), "state", "") == "normalized"


def _settled_words(line: str, built: bool, normalized: bool = False) -> str:
    """결과를 안 뒤의 업그레이드 방식 줄을 다듬는다. 빌드를 하지 않은 실행이면 수정 루프 문장을 뺀다.
    어디인지 말하지 않는 「그 이유는 다른 항목에 있습니다」는 뺀다(이유 줄은 같은 목록에 따로 있다).
    모듈 밖 폴더의 파일을 모듈로 옮긴 실행이면 구조를 바꾸지 않았다는 문장을 맞는 문장으로 바꾼다."""
    text = str(line)
    if _LOOP_PAST_OLD in text:
        text = text.replace((" " + _LOOP_PAST_OLD) if not built else _LOOP_PAST_OLD,
                            "" if not built else _LOOP_PAST_NEW)
    if normalized:
        text = normalized_words(text)
    return text.replace(_REASON_ELSEWHERE, "")


def upgrade_end(r: RunReport) -> str:
    """업그레이드 방식 실행이 어떻게 끝났는지 반환한다. 업그레이드 방식이 아니면 빈 문자열이다.
    ``applied``(올림), ``reason``(건너뛴 이유나 멈춘 이유가 인수인계에 있음), ``dry-run``, ``before-step``(단계 전에 끝남)이다."""
    use = getattr(getattr(r, "profile", None), "framework", None)
    if getattr(use, "way", "") != "upgrade" and getattr(r, "framework_mode", "") != "upgrade":
        return ""
    if upgraded(r):
        return "applied"
    from sbmig.loop import upgrade as up
    lines = list(r.manual_followups or []) + list(getattr(r.handover, "from_here", None) or [])
    prefixes = (ABORT_PREFIX + up.FAILED_PREFIX, ABORT_PREFIX + up.UNAVAILABLE_PREFIX, up.FAILED_PREFIX,
                up.UNAVAILABLE_PREFIX)
    if "dry-run" in (r.flags or []):
        return "dry-run"
    # 건너뛴 기록이 있으면 엔진이 그 이유 줄도 남긴다
    # 건너뛴 줄은 지금 모양(레시피 꼬리 포함)과 저장된 예전 모양 모두 skip_reason_of가 알아본다
    if getattr(r, "upgrade", None) is not None or any(up.skip_reason_of(str(x)) or str(x).startswith(prefixes)
                                                       for x in lines):
        return "reason"
    return "before-step"


def upgrade_ran_build(r: RunReport) -> bool:
    """실행이 최종 빌드까지 갔으면 True를 반환한다. 보고서가 한 일에 빌드를 넣을지 정할 때 쓴다. 성공 여부는 보지 않는다."""
    return r.final_build is not None


def conversion_ran(r: RunReport) -> bool:
    """자동 변환(OpenRewrite)이 실제로 돌아 성공했으면 True를 반환한다. dry run 결과는 세지 않는다.
    결과가 없으면(시간 예산으로 건너뜀, 단계 전에 끝남) False다. 결과가 하나라도 실패면 False다.

    A final build alone is no evidence that the recipes ran (docs/FW-UPGRADE.md section 11)."""
    results = [rw for pr in r.phases or [] for rw in pr.rewrite_results or [] if not getattr(rw, "dry_run", False)]
    return bool(results) and all(getattr(rw, "ok", False) for rw in results)


_conversion_ran = conversion_ran


def conversion_chosen_skipped(r: RunReport) -> str:
    """사내 규정 전환을 고르고도 전환하지 않은 실행이면 그 인수인계 줄을 반환한다. 아니면 빈 문자열을 반환한다.
    전환한 실행이면 늘 빈 문자열이다.

    Read from the hand-over line `sbmig.loop.convert.chosen_skipped_line` writes (docs/INTERFACES.md "v2.1z-dq"
    part 4), so a stored report needs no new field."""
    from sbmig.loop.convert import CHOSEN_SKIPPED_HEAD
    if getattr(getattr(r, "conversion", None), "converted", False):
        return ""
    for x in r.manual_followups or []:
        line = " ".join(str(x or "").split())
        if line.startswith(CHOSEN_SKIPPED_HEAD):
            return line
    return ""


def framework_lines(r: RunReport, lang: str = "en") -> list[str]:
    """사내 프레임워크 아티팩트를 찾은 실행의 절을 만든다. 찾지 못했으면 빈 목록을 반환한다.
    머리 표 바로 아래에 둔다. 담는 내용은 아래와 같다.
    - 프레임워크 이름이 든 제목. 변환만 한 실행이면 적용 범위 문장을 굵게 쓴다
    - 찾은 근거마다 한 줄
    - 변환만 한 실행이면 한 일과 하지 않은 일, 전체 이관을 했으면 그 이유
    - 확인하지 못한 곳

    "Done": the conversion (omitted when it failed), one build or the build error fixes, the remediation when
    it ran. "Not done": restructure, structure review, plus automatic fixes when `no_fix_loop`.
    Contract: docs/INTERFACES.md "v2.1z-ak"."""
    use = getattr(getattr(r, "profile", None), "framework", None)
    if use is None or not list(getattr(use, "evidence", None) or []):
        return []
    # 지원하지 않는 프레임워크 버전으로 거절한 실행에는 이 절을 쓰지 않는다. 한 일이 없다
    if FLOOR_FLAG in (r.flags or []):
        return []
    # 사내 규정으로 전환한 실행은 전환 절이 프레임워크 이야기를 한다
    if getattr(getattr(r, "conversion", None), "converted", False):
        return []
    reduced = run_scope(r) is not None
    name = str(getattr(use, "name", "") or "").strip()
    # tr의 원문은 리터럴로 쓴다. tests/report/test_report_i18n.py가 번역 표와 대조하기 때문이다
    if reduced:
        title = tr(lang, "{name} framework project", name=name) if name else tr(lang, "In-house framework project")
    else:
        title = tr(lang, "{name} framework", name=name) if name else tr(lang, "In-house framework")
    L = [f"## {title}", ""]
    # 프레임워크를 업그레이드한 실행은 "JDK 21, Jakarta만 적용"이나 "프레임워크 버전은 그대로"라고 쓰지 않는다
    up = reduced and upgraded(r)
    # 모듈 밖 폴더의 파일을 모듈로 옮긴 실행은 구조를 바꾸지 않았다고 쓰지 않는다
    norm = layout_normalized(r)
    # 업그레이드를 고른 실행인데 그 단계까지 가지 못했거나 바꿀 것이 없었다. 그 사실을 먼저 쓴다
    planned = reduced and not up and (getattr(use, "way", "") == "upgrade" or r.framework_mode == "upgrade")
    end = upgrade_end(r) if planned else ""
    if end == "dry-run":
        L += [tr(lang, "**The {name} framework upgrade was chosen but not applied: this run was a dry run.**",
                 name=name) if name else
              tr(lang, "**The in-house framework upgrade was chosen but not applied: this run was a dry run.**"), ""]
    elif end == "before-step":
        L += [tr(lang, "**The {name} framework upgrade was chosen but not applied: the run ended before the upgrade "
                       "step.**", name=name) if name else
              tr(lang, "**The in-house framework upgrade was chosen but not applied: the run ended before the upgrade "
                       "step.**"), ""]
    elif planned:
        L += [tr(lang, "**The {name} framework upgrade was chosen but not applied in this run (see Manual "
                       "follow-ups).**", name=name) if name else
              tr(lang, "**The in-house framework upgrade was chosen but not applied in this run (see Manual "
                       "follow-ups).**"), ""]
    elif up and upgrade_kind(r.upgrade) == "versions" and version_kept(r.upgrade) and not norm:
        L += [tr(lang, "**The {name} framework was already on its Spring Boot line and kept its version; the project's "
                       "structure was not changed. JDK 21 and Jakarta were applied.**", name=name) if name else
              tr(lang, "**The in-house framework was already on its Spring Boot line and kept its version; the "
                       "project's structure was not changed. JDK 21 and Jakarta were applied.**"), ""]
    elif up and upgrade_kind(r.upgrade) == "versions" and not norm:
        L += [tr(lang, "**The {name} framework was raised to its Spring Boot line; the project's structure was not "
                       "changed. JDK 21 and Jakarta were applied.**", name=name) if name else
              tr(lang, "**The in-house framework was raised to its Spring Boot line; the project's structure was not "
                       "changed. JDK 21 and Jakarta were applied.**"), ""]
    elif up and upgrade_kind(r.upgrade) == "versions" and version_kept(r.upgrade):
        L += [tr(lang, "**The {name} framework was already on its Spring Boot line and kept its version; JDK 21 and "
                       "Jakarta were applied.**", name=name) if name else
              tr(lang, "**The in-house framework was already on its Spring Boot line and kept its version; JDK 21 and "
                       "Jakarta were applied.**"), ""]
    elif up and version_kept(r.upgrade) and not whole_project_made(r.upgrade):
        L += [tr(lang, "**The {name} framework was already on its Spring Boot line and kept its version; its web "
                       "modules became Spring Boot applications and JDK 21 and Jakarta were applied.**", name=name)
              if name else
              tr(lang, "**The in-house framework was already on its Spring Boot line and kept its version; its web "
                       "modules became Spring Boot applications and JDK 21 and Jakarta were applied.**"), ""]
    elif up and version_kept(r.upgrade):
        L += [tr(lang, "**The {name} framework was already on its Spring Boot line and kept its version; the project "
                       "became a Spring Boot application and JDK 21 and Jakarta were applied.**", name=name) if name else
              tr(lang, "**The in-house framework was already on its Spring Boot line and kept its version; the project "
                       "became a Spring Boot application and JDK 21 and Jakarta were applied.**"), ""]
    elif up:
        L += [tr(lang, "**The {name} framework was upgraded to its Spring Boot line; JDK 21 and Jakarta were applied.**",
                 name=name) if name else
              tr(lang, "**The in-house framework was upgraded to its Spring Boot line; JDK 21 and Jakarta were "
                       "applied.**"), ""]
    elif reduced and conversion_chosen_skipped(r):
        # 사내 규정 전환을 고르고도 하지 않은 실행이다. 적용 범위 문장 대신 고른 길을 하지 않았다고 쓴다
        if lang == "en":
            L += [tr(lang, "**The conversion to a generated Spring Boot project was chosen for this run but not done: "
                           "the project was left as uploaded and got JDK 21 and Jakarta only (the reason is in Manual "
                           "follow-ups).**"), ""]
        else:
            L += [f"**{tr_line(lang, conversion_chosen_skipped(r))}**", ""]
    elif reduced:
        L += [tr(lang, "**{name} framework projects get JDK 21 and Jakarta only.**", name=name) if name else
              tr(lang, "**In-house framework projects get JDK 21 and Jakarta only.**"), ""]
    L += [f"- {_evidence_line(e, lang)}" for e in use.evidence]
    L.append("")
    if reduced:
        looped = any(pr.attempts for pr in r.phases or [])
        # 변환이 실패했으면 한 일에 변환을 쓰지 않고 실패했다고 따로 쓴다
        failed = conversion_only_failed(r)
        # 실제로 한 일만 쓴다. 변환이나 빌드 전에 끝난 실행에 빌드 1회라고 쓰지 않는다
        did = [tr(lang, "JDK 21 and Jakarta conversion")] if not failed and _conversion_ran(r) else []
        if norm:
            did.insert(0, tr(lang, "layout normalisation"))
        if up:
            did.append(tr(lang, "framework upgrade"))
        # 수정 루프가 시도한 것이 있을 때만 빌드 오류 수정을 한 일로 쓴다
        if looped:
            did.append(tr(lang, "build error fixes"))
        elif upgrade_ran_build(r):
            did.append(tr(lang, "one build"))
        if _remediation_ran(r):
            did.append(tr(lang, "vulnerability remediation"))
        if failed:
            L.append(tr(lang, "**The JDK 21 and Jakarta conversion failed: nothing was converted** (the reason is the "
                              "first line of Manual follow-ups)."))
            L.append("")
        L.append(tr(lang, "Done in this run: {what}", what=", ".join(did)) if did else
                 tr(lang, "Done in this run: nothing yet (the run ended before the conversion)."))
        L.append("")
        if up and no_fix_loop(r):
            L.append(tr(lang, "Not done: restructure, structure review, automatic build error fixes "
                              "(upgrade.fix_loop: false). The company parent pom and mandatory artifacts are not "
                              "applied."))
        elif up:
            L.append(tr(lang, "Not done: restructure, structure review. The company parent pom and mandatory "
                              "artifacts are not applied."))
        elif planned and no_fix_loop(r) and fix_loop_setting(use) == "upgrade.fix_loop":
            L.append(tr(lang, "Not done: restructure, structure review, automatic build error fixes "
                              "(upgrade.fix_loop: false). The parent pom and the framework version stay as they are."))
        elif no_fix_loop(r):
            L.append(tr(lang, "Not done: restructure, structure review, automatic build error fixes "
                              "(framework.fix_loop: false). The parent pom and the framework version stay as they are."))
        else:
            L.append(tr(lang, "Not done: restructure, structure review. The parent pom and the framework version stay "
                              "as they are."))
        if norm:
            # 모듈 밖 폴더 정리를 한 실행이다. 하지 않은 것은 회사 표준 구조로 바꾸는 재구성이라고 분명히 쓴다
            L[-1] = L[-1].replace(*NOT_DONE_NORMALIZED[lang if lang in NOT_DONE_NORMALIZED else "en"], 1)
    else:
        reason = str(getattr(use, "reason", "") or "")
        if "framework.scope=full" in reason:
            L.append(tr(lang, "The full migration ran because the configuration says so (framework.scope: full)."))
        else:
            setting = "note"
            if "framework.transitive=" in reason:
                setting = reason.split("framework.transitive=", 1)[1].split()[0] or setting
            L.append(tr(lang, "The artifact arrives only through another library: the full migration ran because the "
                              "configuration says so (framework.transitive: {setting}).", setting=setting))
    unchecked = [str(u) for u in (getattr(use, "unchecked", None) or []) if str(u).strip()]
    if unchecked:
        L += ["", tr(lang, "Not checked: {where}", where=_cell("; ".join(unchecked), 600))]
    L.append("")
    return L


CONVERSION_TITLE = "Framework conversion"
CONVERSION_GROUP_MAX = 20                     # 이유 꼬리표마다 보여 줄 최대 확인 항목 수
CONVERSION_LIST_MAX = 20                      # 노출하지 않은 주소, 읽지 않은 파일, 남은 오류의 최대 줄 수
CONVERSION_NO_ADDRESS_MAX = 30                # 주소가 없는 서비스 메서드의 최대 줄 수
NO_ADDRESS_PREFIX = "no address: "            # 주소를 받지 못한 서비스 메서드 줄의 머리(resources.unexposed_endpoints)
PLACED_TITLE = "Files placed without a declared location"   # 선언된 자리 없이 둘 곳을 정한 파일 목록의 제목
TOP_POM_PREFIX = "top pom "                   # ConversionInfo.names_from이 최상위 pom일 때의 머리
TOP_POMS_PREFIX = "top poms "                 # 최상위 pom 여러 개로 만들 집계 pom의 계획에서 이름을 가져왔을 때의 머리
# 전환이 자리를 짐작해 다룬 파일의 줄(ConvertResult.skipped). 읽지 않은 파일과 따로 보여 준다
_PLACED_RES = (re.compile(r"^.+?: \d+ Java source\(s\) outside the Maven source folders were treated as the "
                          r"project's sources$"),
               re.compile(r"^.+?: taken for .+ by its path; no classpath or web folder of the tree holds it$"),
               re.compile(r"^.+?: lands at the top of the static folder; no resource handler serves it$"))
CONTROLLER_STEREOTYPES = ("Controller", "RestController")   # 주소를 받는 클래스의 어노테이션(단순 이름)


def _carry_rows_of(r: RunReport, key: str) -> list[dict[str, str]]:
    """전환이 남긴 기록에서 묶음 키(종류:이유)가 ``key``인 행만 모은다."""
    return [row for k, _, rows in carry_groups(r) if k == key for row in rows]


def forced_controllers_left(r: RunReport) -> int:
    """서비스 정의 없이 전환한 실행에서 옮겼지만 Bean으로 등록되지 않는 컨트롤러 수를 반환한다. 그런 실행이 아니면 0이다.
    어노테이션은 단순 이름으로 본다. ``@``와 패키지는 있어도 없어도 된다."""
    if not getattr(getattr(r, "conversion", None), "forced", False):
        return 0
    n = 0
    for row in _carry_rows_of(r, "class:not-scanned"):
        names = {x.strip().lstrip("@").rsplit(".", 1)[-1] for x in str(row.get("ref") or "").split(",")}
        if names & set(CONTROLLER_STEREOTYPES):
            n += 1
    return n


def forced_screen_counts(r: RunReport) -> tuple[int, int]:
    """(복사한 화면 파일 수, ajax 주소를 고친 스크립트 수)를 전환 기록에서 읽는다.
    두 보고서가 서비스 정의 없이 전환한 프로젝트의 첫 문단을 쓸 때 사용한다. 기록에 없는 수는 0이다."""
    counts = dict(getattr(getattr(r, "conversion", None), "counts", None) or {})

    def num(key: str) -> int:
        v = counts.get(key)
        return v if type(v) is int and v > 0 else 0
    return num("jsp") + num("static"), num("js_rewritten")


def web_layer_left(r: RunReport) -> bool:
    """서블릿이 읽던 화면 처리용 Bean 설정 파일을 옮기지 않았으면 True를 반환한다.
    컨트롤러를 찾는 설정은 보통 이 파일에 있다. 그래서 컨트롤러가 등록되지 않은 까닭을 설명할 때 확인한다."""
    return any(k == "context:web-layer" and n > 0 for k, n, _ in carry_groups(r))


def split_skipped(rows: Iterable[Any]) -> tuple[list[str], list[str]]:
    """전환의 ``skipped`` 줄을 자리를 짐작해 다룬 파일과 읽지 않은 파일로 나눈다. 순서는 그대로 둔다."""
    placed: list[str] = []
    rest: list[str] = []
    for x in rows or []:
        s = str(x)
        (placed if any(rx.match(" ".join(s.split())) for rx in _PLACED_RES) else rest).append(s)
    return placed, rest


def conversion_counts(r: RunReport) -> dict[str, int]:
    """전환 절에 보여 줄 개수를 반환한다. 서비스 정의 없이 전환한 실행은 0인 개수를 빼서 실패처럼 읽히지 않게 한다."""
    c = getattr(r, "conversion", None)
    counts = dict(getattr(c, "counts", None) or {})
    if getattr(c, "forced", False):
        return {k: v for k, v in counts.items() if int(v or 0)}
    return counts


def names_top_pom(c: Any) -> str:
    """전환한 프로젝트의 패키지와 이름을 루트가 아닌 최상위 pom에서 가져왔으면 그 pom의 경로를 반환한다.
    안내서가 이름의 출처를 알려 줄 때 쓴다. 다른 곳에서 가져왔거나 출처의 기록이 없으면 빈 문자열이다."""
    src = str(getattr(c, "names_from", "") or "").strip()
    return src[len(TOP_POM_PREFIX):].strip() if src.startswith(TOP_POM_PREFIX) else ""


def _forced_controllers_en(r: RunReport) -> str:
    """옮겼지만 Bean으로 등록되지 않아 주소가 응답하지 않는 컨트롤러가 있다고 알리는 영어 문장을 만든다.
    프레임워크의 서비스 정의 없이 전환한 실행의 첫 문단 끝에 붙인다. 그런 컨트롤러가 없으면 빈 문자열이다."""
    n = forced_controllers_left(r)
    if not n:
        return ""
    out = (f" {n} controller class(es) of the project were carried but are not registered as beans, so the addresses "
           "they served do not answer in the result.")
    if web_layer_left(r):
        out += " The dispatcher's context file that scanned them is not carried (rows `context:web-layer`)."
    return out


def _names_from_en(src: str) -> str:
    """``names_from`` 값을 영어 보고서의 한 구절로 만든다. 경로와 설정 이름은 코드 표기로 쓴다."""
    if src.startswith(TOP_POM_PREFIX):
        return f"the top pom {md_span(src[len(TOP_POM_PREFIX):].strip(), 200)} (the project has no root pom)"
    if src.startswith(TOP_POMS_PREFIX):
        return f"the top poms {md_span(src[len(TOP_POMS_PREFIX):].strip(), 200)} (the project has no root pom)"
    if src == "root pom":
        return "the root pom"
    if src == "convert.package_root":
        return "the setting `convert.package_root` (no pom of the project gave usable names)"
    return md_span(src, 200)
_CONVERSION_TAG_RE = re.compile(r"^(\[[^\]\s]+\]|risk_score>=\S+|[A-Z][A-Z_]+\b)")
_MD_SPECIAL_RE = re.compile(r"([\\`*_\[\]<>|#~!])")
_MD_BLOCK_START_RE = re.compile(r"^[-+=>]")
_MD_ORDERED_RE = re.compile(r"^(\d+)([.)])")


def _visible(text: str) -> str:
    """서식 문자(폭 없는 문자, BOM, 글자 방향 표시)와 제어 문자를 지운다. 공백은 먼저 한 칸으로 줄인 뒤다."""
    import unicodedata
    return "".join(ch for ch in " ".join(text.split()) if unicodedata.category(ch) not in ("Cf", "Cc"))
# 전환 뒤 단계: (키, 영어 이름). 계획 단계 id의 앞부분으로 무엇을 실행했는지 판단한다
CONVERSION_STAGES = (("rewrite", "OpenRewrite"), ("restructure", "company restructure (parent pom, mandatory artifacts)"),
                     ("review", "structure review"), ("build", "build and fix loop"))


def md_span(text: object, limit: int = 300) -> str:
    """프로젝트에서 온 값을 깨지지 않는 코드 구간으로 만든다. 백틱은 지우고 줄바꿈과 공백은 한 칸으로 줄인다.
    서식 문자와 제어 문자도 지운다."""
    s = _visible(str(text if text is not None else "")).replace("`", "")
    if len(s) > limit:
        s = s[: limit - 1] + "…"
    return f"`{s}`" if s else "`-`"


def md_cell_span(text: object, limit: int = 300) -> str:
    """프로젝트에서 온 값을 표 칸 안의 코드 구간으로 만든다. ``md_span``에 더해 ``|``를 이스케이프한다.
    GFM 표는 코드 구간 안의 ``\\|``를 ``|``로 보여 준다."""
    return md_span(text, limit).replace("|", "\\|")


def md_text(text: object, limit: int = 400) -> str:
    """프로젝트에서 온 문장을 본문에 그대로 보이게 만든다. Markdown과 HTML 기호를 이스케이프하고 한 줄로 줄인다.
    줄 첫머리에서 목록, 인용, 제목이 되는 글자도 이스케이프한다. 서식 문자와 제어 문자는 지운다."""
    s = _visible(str(text if text is not None else ""))
    if len(s) > limit:
        s = s[: limit - 1] + "…"
    s = _MD_SPECIAL_RE.sub(r"\\\1", s)
    s = _MD_ORDERED_RE.sub(r"\1\\\2", s, count=1)          # 1. 이나 1) 로 시작하면 번호 목록이 된다
    return ("\\" + s) if _MD_BLOCK_START_RE.match(s) else (s or "-")


def _aborted_run(r: RunReport) -> bool:
    """실행이 중간에 멈췄으면 True를 반환한다. 중단 플래그나 후속 작업의 ``run aborted: …`` 줄로 안다."""
    flags = list(r.flags or [])
    return "aborted" in flags or any(f.startswith("aborted:") for f in flags) \
        or any(str(m).startswith(ABORT_PREFIX) for m in r.manual_followups or [])


def conversion_stages(r: RunReport) -> tuple[list[str], bool]:
    """전환 뒤에 실행한 단계의 키 목록과, 실행이 최종 빌드까지 갔는지를 반환한다.
    최종 빌드 결과가 있고 중단되지 않았으면 끝까지 간 것이다. 그렇지 않으면 실행한 계획 단계로 판단한다.

    Stage of a step id (an MSA `@svc` suffix ignored): `transform.rewrite` -> rewrite, `restructure.review` ->
    review, other `restructure.*` -> restructure, `verify.*` -> build; a final build result counts as build."""
    ran: set[str] = set()
    for pr in r.phases or []:
        for sid in pr.step_ids or []:
            base = str(sid).split("@", 1)[0]
            if base == "transform.rewrite":
                ran.add("rewrite")
            elif base == "restructure.review":
                ran.add("review")
            elif base.startswith("restructure."):
                ran.add("restructure")
            elif base.startswith("verify."):
                ran.add("build")
    if r.final_build is not None:
        ran.add("build")
    complete = r.final_build is not None and not _aborted_run(r)
    out = [k for k, _ in CONVERSION_STAGES if k in ran]
    # 옮겨 쓰기 단계는 빌드가 성공한 뒤에 실행한다. 실행했을 때에만 빌드 뒤에 둔다
    if port_ran(r):
        out.append("port")
    return out, complete


PORT_STAGE_EN = "the LLM rewrite of the framework classes (`convert.port`)"


def fix_loop_ran(r: RunReport) -> bool:
    """빌드 오류 수정 루프가 시도를 하나라도 남겼으면 True를 반환한다. 옮겨 쓰기 단계의 빌드와 LLM 호출은 세지 않는다.

    The port step writes no attempt, error entry or fix-loop record (docs/INTERFACES.md "v2.1z-dp" part 2), so a
    phase's `attempts` are the fix loop's alone."""
    return any(pr.attempts for pr in r.phases or [])


def stage_names_en(r: RunReport) -> dict[str, str]:
    """전환 뒤 단계의 영어 이름을 반환한다. 빌드 오류 수정을 시도하지 않은 실행은 빌드 단계를 the build라고만 쓴다.

    The stage sentence lists only what ran (docs/INTERFACES.md "v2.1z-cm" rule 6), so "build and fix loop" needs a
    fix-loop attempt (`fix_loop_ran`)."""
    names = dict(CONVERSION_STAGES)
    if port_ran(r):
        names["port"] = PORT_STAGE_EN
    if not fix_loop_ran(r):
        names["build"] = "the build"
    return names


def _conversion_tag(reason: str) -> str:
    """전환 뒤 확인할 항목의 이유에서 맨 앞의 분류 태그를 꺼낸다. 같은 태그끼리 묶어 보여 주는 데 쓴다. 없으면 "(other)"다."""
    m = _CONVERSION_TAG_RE.match(str(reason or "").strip())
    return m.group(1) if m else "(other)"


def _capped(rows: list[str], limit: int, render: Any = md_text) -> list[str]:
    out = [f"- {render(x)}" for x in rows[:limit]]
    if len(rows) > limit:
        out.append(f"- (+{len(rows) - limit} more)")
    return out


def _then_line(r: RunReport) -> str:
    """영어 전환 절에서 전환 뒤에 어떤 단계가 이어서 실행되었는지 말하는 줄을 만든다.
    끝까지 갔는지, 중간에 끝났는지, 전환 뒤로 아무 단계도 실행하지 못했는지에 따라 문장이 다르다."""
    ran, complete = conversion_stages(r)
    names = stage_names_en(r)
    if complete:
        done = ", ".join(names[k] for k in ran)
        if r.final_build is not None and not r.final_build.ok:
            # 최종 빌드가 실패했다. 한 단계만 쓰고 결과는 머리 표에 맡긴다
            return f"- Then: {done} ran (the outcome is in Result at the top)"
        return f"- Then: {done}, as for any multi-module Spring Boot project"
    if not ran:
        return "- Then: the run ended before any later stage ran (see Result at the top)"
    # 하지 않은 단계는 원래 이름으로 쓴다
    left = [label for k, label in CONVERSION_STAGES if k not in ran]
    tail = f"; the run ended before {', '.join(left)}" if left else "; the run ended early"
    return f"- Then: {', '.join(names[k] for k in ran)} ran{tail} (see Result at the top)"


def _own_classes_en(r: RunReport) -> str:
    """영어 전환 절 첫 문단에 넣을, 원본 프로젝트의 Java 클래스를 몇 개 옮기고 몇 개 남겼는지 말하는 구절을 만든다.
    자세한 목록이 있는 소제목도 함께 가리킨다. 옮기는 기능의 기록이 없는 실행이면 옮기지 않았다고 쓴다."""
    if not carry_recorded(r):
        return "the project's own Java classes (utilities, entities) were not carried over"
    carried, left = carry_class_state(r)
    kinds = carried_class_kinds(r)
    if kinds is not None and carried:
        return (f"the result holds {carried} Java classes ({class_kinds_en(kinds)})"
                + (f" and {left} of the project's own {'class is' if left == 1 else 'classes are'} not in it"
                   if left else "")
                + f" (see \"{CARRIED_TITLE}\"" + (f", \"{LEFT_TITLE}\"" if left else "")
                + f" and \"{PORT_TITLE}\")")
    if carried and left:
        return (f"{carried} of the project's own Java classes were carried over as written and {left} were not "
                f"(see \"{CARRIED_TITLE}\" and \"{LEFT_TITLE}\")")
    if carried:
        return f"the project's own Java classes ({carried}) were carried over as written (see \"{CARRIED_TITLE}\")"
    if left:
        return f"none of the project's own Java classes could be carried over ({left}, see \"{LEFT_TITLE}\")"
    return "the project had no own Java class to carry over"


def _webxml_own_class_en() -> str:
    """web.xml 표에 나온 프로젝트 자체 클래스를 담당자가 어떻게 해야 하는지 안내하는 영어 문장이다."""
    return ("A class with a source path is the project's own: it is in the result when it is not listed under "
            f"\"{LEFT_TITLE}\" (carried classes are not registered: register what you need); a listed one is not in "
            "the result: bring it over from the source project and move it to the `jakarta.servlet` names.")


def framework_conversion_lines(r: RunReport) -> list[str]:
    """사내 규정으로 전환한 실행의 영어 절을 만든다. 전환하지 않은 실행이면 빈 목록을 반환한다.
    머리 표 바로 아래에 둔다. 한국어 안내서의 전환 절과 같은 사실을 짧게 쓴다.

    English only (no `tr`): the Korean guide renders its own block (`guide_ko.framework_conversion_lines`). Data:
    `RunReport.conversion` (`sbmig/loop/convert.py conversion_info`). Hand-over items are grouped by the reason's
    leading tag, at most CONVERSION_GROUP_MAX each; the full list with excerpts is `convert/queue.json`. Every value
    from the project goes through `md_span` (identifiers, paths, endpoint lines) or `md_text` (sentences), so no
    project text can end a code span or start a block."""
    c = getattr(r, "conversion", None)
    if c is None or not c.converted:
        return []
    fw = f"the {md_text(c.framework, 80)} framework" if c.framework else "the in-house framework"
    L = [f"## {CONVERSION_TITLE}", ""]
    if getattr(c, "forced", False):
        # 서비스 XML과 SQL 파일이 없는 프로젝트를 전환했다. 서비스 정의로 만든 것이 없다고 쓴다
        screens, scripts = forced_screen_counts(r)
        L.append(f"The project on {fw} was converted at intake into a generated Spring Boot project; the rest of this "
                 "report is about the generated project. The project has no service XML and no SQL file of the "
                 "framework, so nothing was generated from service definitions: the project's classes, libraries, bean "
                 + ("settings and pages were carried over" if screens else "settings were carried over")
                 + (f"; {_own_classes_en(r)}" if carry_recorded(r) else "")
                 + (("; the screen files were copied" + (f" and the ajax addresses of {scripts} script file(s) were "
                                                         "rewritten" if scripts else "") + ".") if screens else ".")
                 + _forced_controllers_en(r))
    else:
        L.append(f"The project on {fw} was converted at intake into a generated Spring Boot project; the rest of this "
                 "report is about the generated project. Services, stores and controllers were generated from the "
                 f"service XML and the SQL files; {_own_classes_en(r)}; the "
                 "screen files were copied with their ajax addresses and JSP paths rewritten.")
    L.append("")
    if c.project:
        L.append(f"- Project: {md_span(c.project, 200)}" + (f", package {md_span(c.package, 200)}" if c.package else ""))
    names_from = str(getattr(c, "names_from", "") or "").strip()
    if names_from:
        L.append(f"- Names taken from: {_names_from_en(names_from)}")
    pom_only = [str(p) for p in getattr(c, "pom_only", None) or [] if str(p)]
    if pom_only:
        # pom 파일만 있어 뺀 최상위 pom. 없으면 줄을 쓰지 않아 예전 보고서와 같다
        L.append(f"- Left out (holds only its pom): {', '.join(md_span(p, 200) for p in pom_only)} — not in the "
                 "generated project")
    if c.modules:
        L.append(f"- Modules: {', '.join(md_span(m, 200) for m in c.modules)}")
    if c.commit:
        L.append(f"- Commit: {md_span(c.commit[:12])} (base of the code changes)")
    counts = conversion_counts(r)
    if counts:
        L.append("- Counts: " + ", ".join(f"{md_text(k, 40)} {int(v)}" for k, v in counts.items()))
    ds = str(c.datasource or "")
    if ds.startswith("configured:"):
        if settings_carried(r):
            L.append(f"- Datasource: {md_text(ds.split(':', 1)[1] or 'unknown vendor', 40)}; the password is not "
                     "written into `application.yml` (it reads `${SPRING_DATASOURCE_PASSWORD:}`)")
        else:
            L.append(f"- Datasource: {md_text(ds.split(':', 1)[1] or 'unknown vendor', 40)}; the password is not "
                     "carried over (`application.yml` reads `${SPRING_DATASOURCE_PASSWORD:}`)")
    elif ds:
        kept = getattr(c, "datasource_kept", None) or {}
        if isinstance(kept, dict) and kept:
            name, file = str(kept.get("name") or "").strip(), str(kept.get("file") or "").strip()
            what = " ".join(x for x in ((md_span(name, 200) if name else ""), (f"({md_span(file, 200)})" if file else ""))
                            if x)
            L.append(f"- Datasource: not configured ({md_text(ds, 40)}); `application.yml` has no `spring.datasource` "
                     f"keys; the project's own datasource definition {what + ' ' if what else ''}was carried as written "
                     "and the application connects with it; `spring.datasource` values are not used while it is there; "
                     + ("values it takes through `${…}` that the project's own files do not define stand in "
                        "`application.properties` with the temporary value `__SET_ME__` (see \"Properties to set before "
                        "running\"), which is applied before a properties file on the server, so the server file alone "
                        "is not enough: set the real values by environment variable or `-D`, or delete those lines to "
                        "use the server file's values" if kept_placeholders(r) else
                        "the values it uses must exist where the application runs"))
        elif carried_counts(r)["libraries"]:
            # 옮긴 라이브러리에 내장 DB가 있으면 빈 내장 DB로 시작할 수 있다. 두 경우를 함께 쓴다
            L.append(f"- Datasource: not configured ({md_text(ds, 40)}); `application.yml` has no `spring.datasource` "
                     "keys: without them the application does not start, or, when an embedded database (H2, HSQLDB, "
                     "Derby) is among the carried libraries, it starts on an empty embedded database and the first "
                     "query fails; fill them either way")
        else:
            L.append(f"- Datasource: not configured ({md_text(ds, 40)}); `application.yml` has no `spring.datasource` "
                     "keys and the application does not start without them")
    L.append(_then_line(r))
    L.append("")
    L += carry_lines(r)
    L += port_lines(r)
    L += web_xml_left_lines(r)
    queue =[q for q in (c.queue or []) if isinstance(q, dict)]
    total = max(int(c.queue_total or 0), len(queue))
    if queue:
        shown = "" if total == len(queue) else f", {len(queue)} in this report"
        L += [f"### Conversion hand-over items ({total}{shown})", "",
              "Full list with source excerpts: `convert/queue.json` in the run directory.", ""]
        groups: dict[str, list[dict]] = {}
        for q in queue:
            groups.setdefault(_conversion_tag(q.get("reason", "")), []).append(q)
        for tag in sorted(groups, key=lambda t: (t == "(other)", t)):
            items = groups[tag]
            L.append(f"- {md_span(tag, 80)} ({len(items)})")
            for q in items[:CONVERSION_GROUP_MAX]:
                src = str(q.get("source_path", "") or "")
                L.append(f"  - {md_span(q.get('component', ''), 200)}" + (f" ({md_span(src)})" if src.strip() else "")
                         + f": {md_text(q.get('reason', ''), 300)}")
            if len(items) > CONVERSION_GROUP_MAX:
                L.append(f"  - (+{len(items) - CONVERSION_GROUP_MAX} more)")
        L.append("")
    unexposed = [u for u in (c.unexposed or []) if not str(u).strip().startswith(NO_ADDRESS_PREFIX)]
    no_address = [u for u in (c.unexposed or []) if str(u).strip().startswith(NO_ADDRESS_PREFIX)]
    placed, not_read = split_skipped(c.skipped)
    for title, rows, limit, render in (
            ("Endpoints not exposed (no screen calls them)", unexposed, CONVERSION_LIST_MAX, md_span),
            ("Service methods without an address", no_address, CONVERSION_NO_ADDRESS_MAX, md_span),
            (PLACED_TITLE, placed, CONVERSION_LIST_MAX, md_text),
            ("Files not read", not_read, CONVERSION_LIST_MAX, md_text),
            ("Conversion errors", list(c.errors or []), CONVERSION_LIST_MAX, md_text)):
        if rows:
            L += [f"### {title} ({len(rows)})", ""] + _capped(rows, limit, render) + [""]
    return L


# 옮기지 않은 web.xml 선언의 종류(sbmig.fwconvert.webxml_left.KINDS와 같은 순서)
WEB_XML_KINDS = ("filter", "servlet", "listener", "error-page", "session-timeout", "welcome-file", "context-param",
                 "security", "resource-ref", "mime-mapping", "unreadable")
WEB_XML_LEFT_TITLE = "web.xml declarations not carried"   # sbmig.loop.convert.WEBXML_SECTION과 같은 제목


def _web_xml_row(row: dict) -> str:
    """원본 web.xml에 있었지만 전환이 옮기지 않은 선언 하나를 영어 표의 한 줄로 만든다.
    초기화 파라미터는 이름만 쓴다."""
    kind = str(row.get("kind", "") or "")
    name = str(row.get("name", "") or "")
    if kind == "session-timeout" and name:
        name_cell = f"{_cell(name, 20)} minutes"
    elif kind == "security":
        name_cell = f"{_cell(name or '0', 20)} security-constraint(s)"
    else:
        name_cell = md_cell_span(name, 200) if name else "-"
    note = str(row.get("note", "") or "")
    cells = [md_text(kind, 40), name_cell,
             md_cell_span(row.get("cls"), 200) if row.get("cls") else "-",
             md_cell_span(row.get("mapping"), 300) if row.get("mapping") else "-",
             md_cell_span(row.get("params"), 300) if row.get("params") else "-",
             md_cell_span(row.get("file"), 200) if row.get("file") else "-",
             md_cell_span(row.get("source"), 200) if row.get("source") else "-",
             _cell(md_text(note, 200), 240) if note else "-"]
    return "| " + " | ".join(cells) + " |"


def web_xml_left_lines(r: RunReport) -> list[str]:
    """원본 web.xml이 선언했지만 전환한 프로젝트에는 없는 서블릿, 필터, 오류 페이지 등을 표로 알리는 영어 절을 만든다.
    이것들이 없어도 빌드는 통과하고 실행할 때만 차이가 드러난다. 그래서 담당자에게 목록으로 알린다.
    옮기지 않은 선언의 기록이 없으면 빈 목록이고 절이 빠진다.

    Data: `ConversionInfo.web_xml` / `web_xml_total` (`sbmig.fwconvert.webxml_left`): names only, never a value.
    The Korean twin is `guide_ko.web_xml_left_lines`. Contract: docs/INTERFACES.md "v2.1z-dm"."""
    c = getattr(r, "conversion", None)
    rows = [x for x in (getattr(c, "web_xml", None) or []) if isinstance(x, dict)] if c is not None else []
    if not rows:
        return []
    total = max(int(getattr(c, "web_xml_total", 0) or 0), len(rows))
    shown = "" if total == len(rows) else f", {len(rows)} in this report; the rest is in the source web.xml"
    L = [f"### {WEB_XML_LEFT_TITLE} ({total}{shown})", "",
         "The generated project has no `web.xml`. The source project declared what follows and the result does not "
         "have it: nothing was carried, registered or generated for it. The build passes without it; the difference "
         "shows only when the application runs. Init-parameter values are not shown (names only).", "",
         "| Kind | Name | Class | Mapping | Init-param names | File | Source | Note |",
         "|---|---|---|---|---|---|---|---|"]
    L += [_web_xml_row(x) for x in rows]
    kinds = ", ".join(k for k in WEB_XML_KINDS if k != "unreadable")
    L += ["", "Addresses and paths in the table are those of the source project: the conversion moved the pages, so a "
          "setting that names a path (an error page) needs the result's path. The table holds these kinds of "
          f"declaration only: {kinds}; any other declaration of the file was not read: check it in the source file. "
          "In Spring Boot they are registered with `FilterRegistrationBean`, `ServletRegistrationBean`, "
          "`ServletListenerRegistrationBean` and `ErrorPageRegistrar`; the session timeout is a setting of the "
          "application. " + (_webxml_own_class_en() if carry_recorded(r) else
                             "A class with a source path is the project's own: bring it over from the source project "
                             "and move it to the `jakarta.servlet` names.")]
    return L + [""]


# ---- 원본 코드를 옮긴 결과(사내 규정 전환) -------------------------------------------------------
CARRY_FILE = "convert/carry.json"             # 실행 폴더 안의 옮기지 않은 것 전체 목록
CARRY_LIBRARIES_MAX = 30                      # 옮긴 라이브러리를 이름으로 보여 줄 최대 개수
CARRY_NAME_MAX = 200                          # 행의 이름 한 칸의 최대 글자 수
WITHHELD_NAME = "(name withheld)"             # 인증 정보가 있을 수 있어 이름 대신 쓴 문구(sbmig.fwconvert.ctxcarry)
CARRIED_TITLE = "Own code carried over"
LEFT_TITLE = "Own code not carried over"
# 이유 묶음 키마다 영어 한 문장. 보고서는 이 순서(carry.KINDS, carry.WHY 순서)대로 묶는다
CARRY_WHY_EN = {
    "class:uses-framework": "refers to a type of the old framework, so it does not compile in the result",
    "class:refers-to-left": "refers to an own class that was left out (the closure)",
    "class:duplicate": "another file declares the same fully qualified type; only the file named under ref was carried",
    "class:collision": "a generated file stands at the same path; the generated file was kept",
    "class:unreadable": "the file could not be read, or no package and type could be found in it",
    "class:converted": "an activity class the conversion turned into generated service code (see the hand-over items)",
    "class:not-scanned": "carried, but no carried component scan covers its package: it is not registered as a bean "
                         "(file = its place in the result)",
    "class:registered-twice": "carried and registered twice: the generated application's component scan registers "
                              "it and a carried bean definition defines the same class under another name (ref = the "
                              "definition's names; a definition inside a `<beans profile>` element makes the second "
                              "bean only while that profile is active): an injection by type finds two beans and can "
                              "stop the start-up: "
                              "remove the annotation from the class, or the definition",
    "class:port-failed": "became carriable after the LLM rewrote another class, but did not pass the port build; not in "
                         "the result",
    "bean:replaced": "the generated project provides this bean itself; removed from the copy",
    "bean:other-datasource": "a second datasource: the result keeps exactly one (with two, Spring Boot builds no "
                             "transaction manager or MyBatis setup); removed, set a second connection up by hand",
    "bean:web-layer": "web infrastructure (view resolver, handler mapping / adapter, multipart resolver); removed",
    "bean:framework-class": "its class, or a class one of its values names, belongs to the old framework; removed",
    "bean:class-left": "its class, or a class one of its values names, was left out; removed",
    "bean:refers-to-left": "refers to a bean that is not in the result (a removed definition, or a name that a "
                           "left-out class appears to have registered by annotation); removed too",
    "bean:not-restored": "its class is in the result now (rewritten by the LLM or carried with it), but its bean file "
                         "was changed after the conversion, so the definition was not put back: add it by hand",
    "element:not-carried": "an element the copy does not keep (tx, aop, task, mvc, other namespaces); removed",
    "context:web-layer": "a servlet's context or an MVC infrastructure file; not carried",
    "context:not-declared": "a Spring bean file no declared location reaches; not carried",
    "context:unresolved": "a declared location that names no file here, or holds a pattern / `${…}` that cannot be "
                          "resolved; not imported",
    "context:unreadable": "the file could not be parsed; not carried",
    "context:collision": "a generated file stands at the target path; not carried",
    "library:framework": "an artifact of the old framework",
    "library:container": "a container API (servlet, JSP, EL); the embedded server provides it",
    "library:test": "scope test",
    "library:system": "scope system (a file path)",
    "library:unreadable": "the pom (or a jar of the project) could not be read",
    "library:collision": "a jar of the project whose name is already taken in the result's lib folder; not copied",
    "property:file-missing": "a bean file names this properties file and the tree does not hold it",
    "property:collision": "a generated file stands at the target path; not carried",
    "resource:excluded": "a classpath file whose name the result must not take from the original (Spring Boot would "
                         "read it beside the generated configuration, it registers classes, or it would be served as "
                         "web content); not carried",
    "resource:collision": "another file or a folder stands at the same classpath path in the result, or a folder of "
                          "this path is a file there (a generated file, a carried file or class, or a file of another "
                          "classpath folder with other bytes); the file under ref was kept, this one was not carried",
    "resource:too-large": "larger than the carry's limit for one file; not carried",
    "resource:limit": "the carry's limit on the number or the total size of these files was reached; not carried",
    "resource:unreadable": "a link, not a regular file, or a file that could not be read; not carried",
    "resource:backup": "a classpath folder in a backup-like folder beside the project's own classpath folders; none "
                       "of its files was read (ref: how many files it holds)",
    "resource:mapper": "a SQL mapper file or its configuration that no converter read; not converted and not "
                       "carried: a class that loads it needs it added by hand",
    "resource:datasource-copy": "looks like a file the database connection settings were taken from: it holds the "
                                "same bytes, it defines a key the password came from, or it stands at that file's "
                                "classpath path in another folder; not carried, so that a password is not copied "
                                "into the result",
    "resource:skipped-folder": "a folder inside a classpath folder that is not read because of its name (the name of "
                               "a build output or tool folder); none of its files was read",
    "build-copy:not-on-classpath": "the project's own build copies this file into the classes from a folder that is "
                                   "not a classpath folder (ref: the pom that does it); not carried, so the result "
                                   "does not have it on its classpath",
}
# 그 밖의 classpath 파일을 이름으로 보여 줄 최대 개수
CARRY_RESOURCES_MAX = 30


def _int(v: object) -> int:
    """기록에서 읽은 개수를 0 이상의 정수로 바꾼다. 숫자로 읽을 수 없는 값은 0으로 본다."""
    try:
        return max(int(v), 0)                              # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def carry_recorded(r: RunReport) -> bool:
    """전환 기록에 원본 코드를 옮긴 결과가 있으면 True를 반환한다. 없으면 보고서는 전과 같은 문장을 쓴다.

    False for `carry_own: false` and for a run where nothing was carried and nothing left (all fields at their
    defaults): the reports then render byte for byte as before the carry existed."""
    c = getattr(r, "conversion", None)
    if c is None:
        return False
    carried = getattr(c, "carried", None) or {}
    return (any(_int(v) for v in carried.values()) if isinstance(carried, dict) else False) \
        or bool(getattr(c, "own_left", None)) or _int(getattr(c, "own_left_total", 0)) > 0 \
        or bool(getattr(c, "own_left_counts", None)) or bool(getattr(c, "carried_libraries", None)) \
        or bool(getattr(c, "context_imports", None)) or bool(getattr(c, "carried_jars", None))


def resource_paths(r: RunReport) -> tuple[list[str], list[str]]:
    """옮긴 그 밖의 classpath 파일과 로그 설정 파일의 classpath 경로를 반환한다. 결과 모듈의 리소스 폴더를 뗀다."""
    c = getattr(r, "conversion", None)

    def cp(x: object) -> str:
        return str(x).split("src/main/resources/", 1)[-1]

    files = [cp(x) for x in (getattr(c, "carried_resources", None) or []) if str(x).strip()]
    logging = [str(x) for x in (getattr(c, "carried_logging", None) or []) if str(x).strip()]
    return files, logging


def carried_counts(r: RunReport) -> dict[str, int]:
    """옮긴 것의 개수를 키마다 정수로 반환한다. 없는 키는 0이다."""
    from sbmig.fwconvert import carry as fwcarry
    raw = getattr(getattr(r, "conversion", None), "carried", None) or {}
    raw = raw if isinstance(raw, dict) else {}
    return {k: _int(raw.get(k)) for k in (*fwcarry.CARRIED_KEYS, "aliases", "jars")}


def kept_placeholders(r: RunReport) -> bool:
    """이 실행이 `application.properties`에 임시 값을 넣은 키가 있으면 True를 반환한다. 표준 데이터 소스 키는 세지 않는다.

    `RunReport.properties.placeholders_written` (the same record the "Properties to set" section is built from). The
    `spring.datasource.*` keys are left out: they are not values a kept definition reads through `${…}`."""
    inv = getattr(r, "properties", None)
    keys = [str(k) for k in (getattr(inv, "placeholders_written", None) or [])]
    return any(not k.startswith("spring.datasource.") for k in keys)


def settings_carried(r: RunReport) -> bool:
    """Bean 설정 파일이나 properties 파일을 하나라도 옮겼으면 True를 반환한다.
    그러면 그 파일에 적힌 값(비밀번호도)이 결과에 그대로 있다.

    Decides the wording of the three password sentences: False keeps them byte for byte as before."""
    if not carry_recorded(r):
        return False
    n = carried_counts(r)
    return n["context_files"] > 0 or n["properties"] > 0


def carry_rows(r: RunReport) -> list[dict[str, str]]:
    """보고서에 담긴 옮기지 않은 행을 문자열 사전으로 반환한다. 모양이 맞지 않는 행은 뺀다."""
    c = getattr(r, "conversion", None)
    out = []
    for x in (getattr(c, "own_left", None) or []) if c is not None else []:
        if isinstance(x, dict):
            out.append({k: str(x.get(k) or "").strip() for k in ("kind", "name", "why", "cls", "file", "ref")})
    return out


def carry_key(row: dict[str, str]) -> str:
    """옮기지 않은 원본 파일의 행을 묶는 키(종류:이유)를 만든다. 보고서의 설명도 이 키로 찾는다. 예: ``class:uses-framework``"""
    return f"{row.get('kind', '')}:{row.get('why', '')}"


def carry_groups(r: RunReport) -> list[tuple[str, int, list[dict[str, str]]]]:
    """옮기지 않은 행을 이유별로 묶어 (키, 전체 개수, 보고서의 행)의 목록으로 반환한다.
    아는 키는 정해진 순서로, 모르는 키는 그 뒤에 이름순으로 둔다. 개수는 줄이기 전의 개수다.

    A group is listed when the uncapped counts name it or a row carries it, so a reason the cap cut entirely still
    shows its number. A group's number is never smaller than its rows."""
    from sbmig.fwconvert import carry as fwcarry
    c = getattr(r, "conversion", None)
    counts_raw = getattr(c, "own_left_counts", None) or {}
    counts = {str(k): _int(v) for k, v in counts_raw.items()} if isinstance(counts_raw, dict) else {}
    rows = carry_rows(r)
    by_key: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        by_key.setdefault(carry_key(row), []).append(row)
    known = [f"{k}:{w}" for k in fwcarry.KINDS for w in fwcarry.WHY.get(k, ())]
    keys = [k for k in known if k in by_key or counts.get(k)]
    keys += sorted(k for k in set(by_key) | {k for k, v in counts.items() if v} if k not in known)
    return [(k, max(counts.get(k, 0), len(by_key.get(k, []))), by_key.get(k, [])) for k in keys]


def carry_left_total(r: RunReport) -> int:
    """결과에 없는 것의 전체 개수를 반환한다. 옮겼지만 등록되지 않는 클래스는 세지 않는다.

    The same number as `carry.left_line` / `carry.left_count` for a consistent record."""
    from sbmig.fwconvert import carry as fwcarry
    c = getattr(r, "conversion", None)
    groups = carry_groups(r)
    total = max(_int(getattr(c, "own_left_total", 0)), sum(n for _, n, _ in groups))
    return fwcarry.left_count(total, {k: n for k, n, _ in groups})


def carry_class_state(r: RunReport) -> tuple[int, int]:
    """(옮긴 클래스 수, 옮기지 않은 클래스 수)를 반환한다. 등록되지 않는 클래스는 옮긴 쪽이다."""
    left = sum(n for k, n, _ in carry_groups(r) if k.startswith("class:") and k not in IN_RESULT_KEYS)
    return carried_counts(r)["classes"], left


def _carry_row_en(row: dict[str, str]) -> str:
    """원본 파일이나 Bean 하나를 영어 목록 한 줄로 쓴다. 이름과 다를 때만 클래스, 파일, 관련 대상을 덧붙인다."""
    parts = []
    if row.get("cls"):
        parts.append(f"class {md_span(row['cls'], CARRY_NAME_MAX)}")
    if row.get("file") and row["file"] != row.get("name"):
        parts.append(f"file {md_span(row['file'], CARRY_NAME_MAX)}")
    if row.get("ref") and row["ref"] not in (row.get("cls"), row.get("name")):
        parts.append(f"ref {md_span(row['ref'], CARRY_NAME_MAX)}")
    # 이름 대신 쓴 문구는 경로처럼 보이지 않도록 코드 구간으로 쓰지 않는다
    name = WITHHELD_NAME if row.get("name") == WITHHELD_NAME else md_span(row.get("name"), CARRY_NAME_MAX)
    return f"  - {name}" + (f" ({', '.join(parts)})" if parts else "")


JNDI_STAND_IN = "spring.datasource"           # JNDI로 찾던 데이터 소스 Bean 행의 ref(sbmig.fwconvert.ctxcarry)
# 데이터 소스 Bean을 대신하는 것의 이름. application.yml은 context_beans.yml의 데이터 소스 묶음만 쓴다
DATASOURCE_STAND_INS = ("application.yml", JNDI_STAND_IN)
OWN_DATASOURCE_EN = ("if the carried bean files still hold a bean whose class is the project's own datasource class (a "
                     "routing datasource that picks one of several databases, for example), Spring Boot creates no "
                     "datasource from `spring.datasource` and start-up stops with an error that names the bean "
                     "`dataSource`: define the datasource that bean wrapped in the project by hand, or remove the "
                     "wrapper bean when it wrapped only one")


def _carry_group_en(key: str, n: int, rows: list[dict[str, str]], port_ran_for_groups: bool = False,
                    listed: int = 0) -> list[str]:
    """원본 파일을 같은 이유끼리 묶은 한 묶음을 영어로 쓴다. 이유 설명 한 줄 뒤에 파일 목록이 온다.
    ``n``은 전체 건수이고 ``rows``는 보여 줄 행이다. 나머지는 개수와 전체 목록 파일의 이름으로 알린다.
    ``listed``는 그 파일에 일부만 있을 때 거기에 기록된 건수다."""
    why = CARRY_WHY_EN.get(key)
    if key == "bean:replaced" and any(x.get("ref") == JNDI_STAND_IN for x in rows):
        why = (why or "") + (f"; a row whose stand-in is `{JNDI_STAND_IN}` looked the datasource up in the server's "
                             "JNDI and the embedded Tomcat has no JNDI, so it was not carried: fill "
                             f"`{JNDI_STAND_IN}` (see the Datasource line); on a server that has JNDI, "
                             "`spring.datasource.jndi-name` takes the original JNDI name")
    if key == "bean:replaced" and any(x.get("ref") in DATASOURCE_STAND_INS for x in rows):
        why = (why or "") + "; " + OWN_DATASOURCE_EN
    if key == "class:uses-framework" and port_ran_for_groups:
        why = (why or "") + (f"; the LLM rewrite step ran after the build and did not bring these classes in: the reason "
                             f"for each is under \"{PORT_TITLE}\"")
    L = [f"- {md_span(key, 80)} ({n})" + (f": {why}" if why else "")]
    L += [_carry_row_en(x) for x in rows]
    if n > len(rows) and 0 < listed < n:
        L.append(f"  - (+{n - len(rows)} more; `{CARRY_FILE}` lists the first {listed})")
    elif n > len(rows):
        L.append(f"  - (+{n - len(rows)} more, in `{CARRY_FILE}`)")
    return L


def carry_lines(r: RunReport) -> list[str]:
    """전환이 원본 프로젝트에서 그대로 옮긴 것과 옮기지 않은 것(클래스, 라이브러리, Bean 설정, 리소스)을 영어 절 두 개로 만든다.
    옮기지 않은 것은 이유별로 묶어서, 담당자가 직접 가져올 것을 찾을 수 있게 한다.
    옮기는 기능의 기록이 없는 실행이면 빈 목록이고 두 절이 모두 빠진다.

    Data: `ConversionInfo.carried`, `carried_libraries`, `context_imports`, `own_module`, `own_left` (capped rows),
    `own_left_total`, `own_left_counts` (uncapped). Names only, never a value. The Korean twin is
    `guide_ko.carry_lines`. Contract: docs/INTERFACES.md "v2.1z-do"."""
    if not carry_recorded(r):
        return []
    c = r.conversion
    n = carried_counts(r)
    module = md_span(c.own_module, 200) if str(c.own_module or "").strip() else "the boot module"
    groups = carry_groups(r)
    scanned = [g for g in groups if g[0] in IN_RESULT_KEYS]
    left = [g for g in groups if g[0] not in IN_RESULT_KEYS]
    L: list[str] = []
    if any(n.values()) or scanned:
        kinds = carried_class_kinds(r)
        if kinds is None:
            L += [f"### {CARRIED_TITLE}", "",
                  "Carried as written (no rewrite at carry time; later stages treat them like any other file of the "
                  "result). `convert.carry_own: false` turns this off.", "",
                  f"- Classes: {n['classes']}, into {module} under `src/main/java`, in their original packages"]
        else:
            # 옮겨 쓰기를 반영했으면 그대로 옮긴 것만 "as written"이다. 나머지는 옮겨 쓰기 절을 가리킨다
            L += [f"### {CARRIED_TITLE}", "",
                  "Carried as written at the conversion (no rewrite at carry time; later stages treat them like any "
                  "other file of the result); after the build the LLM rewrite step brought more classes in, listed under "
                  f"\"{PORT_TITLE}\". `convert.carry_own: false` turns this off.", "",
                  f"- Classes: {n['classes']} ({class_kinds_en(kinds)}), into {module} under `src/main/java`, in the "
                  "package of each class"]
        libs = [str(x) for x in (c.carried_libraries or []) if str(x).strip()]
        line = f"- Libraries: {n['libraries']}, into the pom of {module}"
        if libs:
            line += ": " + ", ".join(md_span(x, 200) for x in libs[:CARRY_LIBRARIES_MAX])
            if len(libs) > CARRY_LIBRARIES_MAX:
                line += f" (+{len(libs) - CARRY_LIBRARIES_MAX} more)"
        L.append(line)
        from .beanjava import carried_tail_en
        L.append(f"- Spring bean files: {n['context_files']} with {n['beans']} beans, on the classpath of {module}"
                 + carried_tail_en(r))
        imports = [str(x) for x in (c.context_imports or []) if str(x).strip()]
        if imports:
            L.append("- Imported by the application class (`@ImportResource`): "
                     + ", ".join(md_span(x, 300) for x in imports)
                     + "; `spring.main.allow-bean-definition-overriding: true` is set as in a classic XML context")
        if n["aliases"]:
            L.append(f"- Aliases written for removed beans: {n['aliases']}")
        if n["properties"]:
            L.append(f"- Properties files: {n['properties']}")
        res_files, res_logging = resource_paths(r)
        if n["resources"]:
            line = (f"- Other classpath files: {n['resources']}, files of the project's classpath folders that no bean "
                    f"definition file names, copied byte for byte to the same classpath path of {module}")
            if res_files:
                line += ": " + ", ".join(md_span(x, 200) for x in res_files[:CARRY_RESOURCES_MAX])
                if n["resources"] > min(len(res_files), CARRY_RESOURCES_MAX):
                    line += f" (+{n['resources'] - min(len(res_files), CARRY_RESOURCES_MAX)} more)"
            L.append(line)
        jars = [str(x) for x in (getattr(c, "carried_jars", None) or []) if str(x).strip()]
        if n["jars"] or jars:
            line = (f"- Project jars: {max(n['jars'], len(jars))}, jars the project kept in its own folders with no pom "
                    f"declaring them, copied byte for byte into the `lib` folder of {module}")
            if jars:
                line += ": " + ", ".join(md_span(x, 200) for x in jars[:CARRY_LIBRARIES_MAX])
                if len(jars) > CARRY_LIBRARIES_MAX:
                    line += f" (+{len(jars) - CARRY_LIBRARIES_MAX} more)"
            from .removed_jars import unused_rows
            rest = "were removed after the final build" if unused_rows(r) else "lie there unused"
            line += (f"; the build connects only those a class of the result needs, the rest {rest} (the "
                     "Handover's bundled-jar lines name the connected ones)")
            L.append(line)
        if res_logging:
            names = ", ".join(md_span(x, 200) for x in res_logging)
            many = len(res_logging) > 1
            L += ["", f"The logging configuration{'s' if many else ''} {names} {'were' if many else 'was'} carried as "
                  f"written. A class or a path {'they name' if many else 'it names'} may not exist in the result (an "
                  "appender of a library the result does not have, a folder of the old server), and start-up was not "
                  "tried: check where the log goes when the application first starts."]
        if n["resources"]:
            L += ["", "Values written in the carried bean definition, properties and other classpath files, passwords "
                  "included, are in the result as they were in the upload: handle the result like the upload."]
            if scanned:
                L.append("")
        elif settings_carried(r):
            L += ["", "Values written in the carried bean definition and properties files, passwords included, are "
                  "in the result as they were in the upload: handle the result like the upload."]
            if scanned:
                L.append("")
        for g in scanned:
            L += _carry_group_en(*g)
        if n["classes"]:
            L += ["", "A file a carried class reads from a folder that is not one of the project's classpath folders, or "
                  "by a path on the server, was not carried and is in no list; it is in the original project."]
        L += ["", "Start-up was not tried. When a bean fails at start, the usual causes are a library missing from "
              "the result, a class that no longer exists on the target line, a value the application used to get "
              "from its server (JNDI, a system property, a file outside the project)"
              + (", and a carried class that takes (`@Autowired`, `@Qualifier`, `@Resource`) a bean listed below."
                 if left else "."), ""]
    if left:
        total = carry_left_total(r)
        shown = sum(len(rows) for _, _, rows in left)
        cap = "" if shown >= total else f", {shown} in this report"
        L += [f"### {LEFT_TITLE} ({total}{cap})", "",
              f"Grouped by `kind:why`; names only, never a value. The full list is `{CARRY_FILE}` in the run "
              "directory.", ""]
        listed = getattr(c, "own_left_listed", None) or {}
        for g in left:
            L += _carry_group_en(*g, port_ran_for_groups=port_ran(r), listed=_int(listed.get(g[0], 0)))
        L.append("")
    return L


# ---- 프레임워크를 쓰던 클래스를 LLM으로 옮겨 쓴 결과 ---------------------------------------------------
PORT_TITLE = "Classes rewritten from the framework"
PORT_LIST_MAX = 20                            # 함께 만든 파일과 되살린 Bean을 한 클래스에 보여 줄 최대 개수
PORT_ASSUMPTIONS_MAX = 8                      # 한 클래스에 보여 줄 LLM의 가정 최대 개수
PORT_TEXT_MAX = 300                           # LLM이 쓴 문장 하나의 최대 글자 수
# 프레임워크 jar에서 아무것도 읽지 못한 실행의 한 줄과 그 이유
PORT_FACTS_UNREAD_EN = ("- sbmig could not read the framework's class files ({why}): the LLM was shown neither the "
                        "signatures nor the contents of the framework's members and rewrote from the source alone")
PORT_FACTS_UNREAD_WHY_EN = {"no-jar": "no framework jar on disk", "no-javap": "no javap found for the build's JDK"}
PORT_MEMBERS_MAX = 10                         # 내용을 보여 주지 못한 프레임워크 멤버를 한 클래스에 보여 줄 최대 개수
PORT_COUNT_KEYS = ("candidates", "asked", "ported", "unlocked", "left", "builds", "llm_calls", "beans",
                   "context_files", "helpers", "renamed", "adapted")
PORT_RAN = ("applied", "nothing", "rolled-back", "unconfirmed")   # 옮겨 쓰기 단계를 실제로 실행한 상태
# 옮겨 쓰지 못한 이유 코드. 보고서는 이 순서로 묶는다
PORT_LEFT_WHY_EN = {
    "rolled-back": "rewritten by the step, or due to come in with a rewritten class, and not kept: the step was rolled "
                   "back or ended before it was applied (see the reason above)",
    "blocked": "the LLM answered that the class cannot be rewritten without the framework (its reason per class)",
    "no-answer": "no usable response from the LLM",
    "invalid-answer": "the answer could not be used (format or file placement), also after the second ask",
    "still-uses-framework": "the rewritten code still referred to a framework type or a class that stays out",
    "bean-mismatch": ("the rewritten class lacked a member its bean definitions name or a public setter of its "
                      "original"),
    "needs-left-class": "refers to a class that was not ported (note = that class), so it was not asked or dropped",
    "build-failed": "did not compile in the port build, with no ask left",
    "collision": "a file already stands at its result path",
    "not-asked-cap": "not asked: beyond `convert.port_max_classes`",
    "not-asked-size": "not asked: the source is larger than `convert.port_max_source_kb`",
    "not-asked-unreadable": "not asked: the source could not be decoded",
    "not-asked-masked": "not asked: the source holds a value sbmig never sends to an LLM (a password inside an "
                        "address, for example), and a rewrite without it would lose it silently: rewrite the class by "
                        "hand and move the value out of the source",
    "not-asked-budget": "not asked: the LLM budget allowed no further call",
    "not-asked-time": "not asked: the time budget or a stop request ended the asking",
}
# 되돌리지 못한 실행(unconfirmed)의 rolled-back 묶음 설명. 클래스가 넘겨준 파일에 남아 있을 수 있다
ROLLED_BACK_UNCONFIRMED_EN = ("rewritten by the step, or due to come in with a rewritten class; the step meant to take "
                              "them out, but the tree could not be put back: the delivered files may still hold them "
                              "(see above)")
# 하지 않았거나 되돌린 이유 코드
PORT_REASON_EN = {
    "no-llm": "the LLM was not available (switched off, unavailable, misconfigured, or no call left in the budget)",
    "no-view": "the as-is view (`convert/asis/`) or the kept conversion inputs were missing",
    "view-differs": "the carry recomputed on the as-is view differed from `convert/carry.json`",
    "layout-changed": "a carried class or context file is no longer at its result path",
    "tree-dirty": "the tree had uncommitted changes",
    "recarry-failed": "recomputing the carry raised errors",
    "build-not-passed": "the run's build did not pass",
    "stopped": "the run was stopped (`--stop-after`, an abort or a stop request)",
    "time-budget": "the time budget ran out",
    "build-failed": "the port build still failed at the third try, or could not run",
    "build-unclear": "the port build failed with an error that cannot be put down to one of the rewritten classes (an "
                     "error in a file the step did not write, or one that names no file)",
    "apply-failed": "writing the rewritten classes into the tree failed",
    "commit-failed": "the port commit failed",
    "rollback-failed": "the roll-back could not restore the tree",
}
# 결과에 넣은 방법
PORT_HOW_EN = {
    "ported": "rewritten by the LLM",
    "unchanged": "as it was",
    "renamed": "only the javax names were renamed",
    "adapted": "edited by the LLM because it did not compile once it came in: check its behaviour too",
}


def _count_en(n: int, noun: str, plural: str = "") -> str:
    """개수와 명사를 수에 맞춰 붙인다. 1이면 단수, 아니면 복수다."""
    return f"{n} {noun if n == 1 else (plural or noun + 's')}"


def port_recorded(r: RunReport) -> bool:
    """전환 기록에 옮겨 쓰기 결과가 있으면 True를 반환한다. 없으면 두 보고서 모두 이 절을 쓰지 않는다."""
    return bool(str(getattr(getattr(r, "conversion", None), "port_status", "") or "").strip())


def port_status(r: RunReport) -> str:
    """프레임워크를 쓰던 클래스를 LLM이 다시 작성하는 단계가 어떻게 끝났는지를 반환한다. ``applied``면 결과에 들어갔다.
    빈 문자열이면 전환하지 않았거나 이 단계의 기록이 없는 실행이다."""
    return str(getattr(getattr(r, "conversion", None), "port_status", "") or "").strip()


def port_ran(r: RunReport) -> bool:
    """옮겨 쓰기 단계를 실제로 실행했으면 True를 반환한다. 하지 않은 실행(skipped)과 기록이 없는 실행은 False다."""
    return port_status(r) in PORT_RAN


def carried_class_kinds(r: RunReport) -> Optional[list[tuple[str, int]]]:
    """옮겨 쓰기를 반영한 실행에서 결과에 둔 원본 클래스를 종류별 개수로 반환한다. 반영하지 않았으면 None이다.
    종류는 written(그대로), ported(다시 작성), renamed(javax 이름만), adapted(넣은 뒤 고침), helpers(새 파일)이고
    개수가 0인 종류는 뺀다.

    `carried.classes` counts every own class of the final tree; the as-written ones are what is left after the port's
    kinds (docs/INTERFACES.md "v2.1z-dp" part 5)."""
    if port_status(r) != "applied":
        return None
    n = port_counts(r)
    total = carried_counts(r)["classes"]
    written = max(total - n["ported"] - n["helpers"] - n["renamed"] - n["adapted"], 0)
    kinds = (("written", written), ("ported", n["ported"]), ("renamed", n["renamed"]), ("adapted", n["adapted"]),
             ("helpers", n["helpers"]))
    return [(k, v) for k, v in kinds if v]


CLASS_KIND_EN = {"written": ("carried over as written", "carried over as written"),
                 "ported": ("rewritten by the LLM", "rewritten by the LLM"),
                 "renamed": ("brought in with only the javax names changed",
                             "brought in with only the javax names changed"),
                 "adapted": ("brought in and edited by the LLM", "brought in and edited by the LLM"),
                 "helpers": ("new file the LLM created", "new files the LLM created")}


def class_kinds_en(kinds: list[tuple[str, int]]) -> str:
    """종류별 개수를 영어 목록 한 줄로 만든다."""
    return ", ".join(f"{v} {CLASS_KIND_EN[k][0 if v == 1 else 1]}" for k, v in kinds)


_CARRIED_CLASSES_RE = re.compile(r"^(own code carried over: )(\d+)( classes, )")


def settled_port_report(r: RunReport) -> RunReport:
    """옮겨 쓰기를 반영한 실행이면 원본 코드를 옮긴 인계 줄의 클래스 수를 그대로 옮긴 클래스 수로 바꾼 사본을 반환한다.
    그 밖의 실행은 그대로 반환한다.

    The step's own line counts the rewritten classes; the carry line must not count them again."""
    kinds = carried_class_kinds(r)
    if kinds is None:
        return r
    written = dict(kinds).get("written", 0)

    def fix(lines: list[str]) -> list[str]:
        return [_CARRIED_CLASSES_RE.sub(lambda m: f"{m.group(1)}{written}{m.group(3)}", str(x), count=1)
                for x in lines]

    upd: dict[str, Any] = {"manual_followups": fix(list(r.manual_followups or []))}
    if r.handover is not None:
        upd["handover"] = r.handover.model_copy(update={"from_here": fix(list(r.handover.from_here or []))})
    return r.model_copy(update=upd)


def port_counts(r: RunReport) -> dict[str, int]:
    """옮겨 쓰기 개수를 키마다 정수로 반환한다. 없는 키는 0이다."""
    raw = getattr(getattr(r, "conversion", None), "port", None) or {}
    raw = raw if isinstance(raw, dict) else {}
    return {k: _int(raw.get(k)) for k in PORT_COUNT_KEYS}


def port_facts_unread(r: RunReport) -> str:
    """LLM에 보여 줄 프레임워크 클래스의 내용을 하나도 읽지 못했으면 그 이유(no-jar, no-javap)를 반환한다.
    이때 LLM은 프레임워크의 동작을 모른 채 클래스를 다시 작성했으므로 보고서가 그렇다고 알린다.
    빈 문자열이면 읽었거나 모르는 값이고, 보고서는 아무 말도 하지 않는다."""
    value = getattr(getattr(r, "conversion", None), "port_facts_unread", "")
    return value if isinstance(value, str) and value in PORT_FACTS_UNREAD_WHY_EN else ""


def _texts(v: object) -> list[str]:
    """목록이거나 문자열인 값을 비지 않은 문자열 목록으로 만든다."""
    items = v if isinstance(v, (list, tuple)) else ([v] if v else [])
    return [s for s in (str(x).strip() for x in items if x is not None) if s]


def port_rows(r: RunReport) -> list[dict[str, Any]]:
    """결과에 새로 넣은 클래스 행을 정리해 반환한다. 모양이 맞지 않는 행은 뺀다."""
    c = getattr(r, "conversion", None)
    out: list[dict[str, Any]] = []
    for x in (getattr(c, "ported", None) or []) if c is not None else []:
        if not isinstance(x, dict) or not str(x.get("name") or "").strip():
            continue
        out.append({"name": str(x.get("name")).strip(), "file": str(x.get("file") or "").strip(),
                    "how": str(x.get("how") or "").strip(), "helpers": _texts(x.get("helpers")),
                    "assumptions": _texts(x.get("assumptions")),
                    "registration": " ".join(_texts(x.get("registration"))), "beans": _texts(x.get("beans")),
                    "members_not_shown": _texts(x.get("members_not_shown"))})
    return out


def port_left_groups(r: RunReport) -> list[tuple[str, list[dict[str, str]]]]:
    """옮겨 쓰지 못한 클래스를 이유별로 묶어 (이유, 행)의 목록으로 반환한다.
    아는 이유는 정해진 순서로, 모르는 이유는 그 뒤에 이름순으로 둔다."""
    c = getattr(r, "conversion", None)
    by: dict[str, list[dict[str, str]]] = {}
    for x in (getattr(c, "port_left", None) or []) if c is not None else []:
        if isinstance(x, dict) and str(x.get("name") or "").strip():
            row = {k: str(x.get(k) or "").strip() for k in ("name", "why", "note")}
            by.setdefault(row["why"], []).append(row)
    keys = [k for k in PORT_LEFT_WHY_EN if k in by] + sorted(k for k in by if k not in PORT_LEFT_WHY_EN)
    return [(k, by[k]) for k in keys]


def port_shown_totals(r: RunReport) -> tuple[int, int, int, int]:
    """LLM이 다시 작성한 클래스 목록이 보고서에서 잘렸는지 알려 줄 수 있게 행 수를 센다.
    (보고서에 있는 넣은 클래스, 전체 넣은 클래스, 보고서에 있는 못 넣은 클래스, 전체 못 넣은 클래스)를 반환한다."""
    c = r.conversion
    rows = len(port_rows(r))
    left = sum(len(x) for _, x in port_left_groups(r))
    return rows, max(_int(getattr(c, "ported_total", 0)), rows), left, \
        max(_int(getattr(c, "port_left_total", 0)), left)


def not_restored_count(r: RunReport) -> int:
    """LLM이 다시 작성한 클래스는 결과에 들어갔지만 Bean 정의는 되살리지 못한 건수를 반환한다.
    그 Bean을 정의하던 설정 파일이 전환 뒤에 바뀐 경우다. 0보다 크면 보고서가 직접 등록해 달라고 안내한다."""
    raw = getattr(getattr(r, "conversion", None), "own_left_counts", None) or {}
    return _int(raw.get("bean:not-restored")) if isinstance(raw, dict) else 0


# 자동 링크가 되는 주소와 메일 주소. GitHub는 이런 글자를 감싸지 않아도 링크로 바꾼다
_AUTOLINK_RE = re.compile(r"(?:https?://|ftp://|www\.)[^\s`<>]+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
_LINK_TAIL = ".,;:!?)]}'\""                      # 주소 끝에 붙어도 주소가 아닌 글자


def llm_text(text: object, limit: int = 300) -> str:
    """LLM이 쓴 문장을 본문에 그대로 보이게 만든다. ``md_text``처럼 이스케이프하고, 주소는 코드 구간으로 감싸 링크가 되지 않게 한다.

    GitHub-style auto-linking turns a bare `http://…`, `https://…`, `www.…` or a mail address into a link even
    after `md_text`; inside a code span it stays text. The rest of the text gets `md_text`'s escapes."""
    s = _visible(str(text if text is not None else ""))
    if len(s) > limit:
        s = s[: limit - 1] + "…"
    parts: list[str] = []
    at = 0
    for m in _AUTOLINK_RE.finditer(s):
        url = m.group(0).rstrip(_LINK_TAIL)
        if not url or (url.lower().startswith(("http", "ftp", "www")) and len(url) < 5):
            continue
        parts.append(_MD_SPECIAL_RE.sub(r"\\\1", s[at:m.start()]))
        parts.append(f"`{url}`")
        at = m.start() + len(url)
    parts.append(_MD_SPECIAL_RE.sub(r"\\\1", s[at:]))
    out = "".join(parts)
    out = _MD_ORDERED_RE.sub(r"\1\\\2", out, count=1)          # 1. 이나 1) 로 시작하면 번호 목록이 된다
    return ("\\" + out) if _MD_BLOCK_START_RE.match(out) else (out or "-")


def _names(values: list[str]) -> str:
    shown = ", ".join(md_span(x, CARRY_NAME_MAX) for x in values[:PORT_LIST_MAX])
    return shown + (f" (+{len(values) - PORT_LIST_MAX} more)" if len(values) > PORT_LIST_MAX else "")


def _port_row_en(row: dict[str, Any]) -> list[str]:
    """LLM이 다시 작성해 결과에 넣은 클래스 하나를 영어 목록으로 쓴다.
    함께 만든 파일, 되살린 Bean, 등록되지 않은 부분, LLM이 스스로 밝힌 가정을 하위 줄로 붙인다.
    가정과 등록 설명은 sbmig가 확인하지 않은 LLM의 말이라고 표시한다."""
    how = PORT_HOW_EN.get(row["how"]) or f"how {md_span(row['how'] or '-', 40)}"
    head = f"- {md_span(row['name'], CARRY_NAME_MAX)}"
    head += f": {md_span(row['file'], CARRY_NAME_MAX)}" if row["file"] else ""
    L = [head + ("" if row["how"] == "ported" else f", {how}")]
    if row["helpers"]:
        L.append(f"  - helper files: {_names(row['helpers'])}")
    if row["beans"]:
        L.append(f"  - beans put back: {_names(row['beans'])}")
    if row["registration"]:
        # LLM이 쓴 문장은 Markdown이나 HTML이 되지 않도록 이스케이프한다
        L.append("  - not registered (the LLM's note on what the framework called and nobody calls now; the class is "
                 f"rewritten, not registered): {llm_text(row['registration'], PORT_TEXT_MAX)}")
    if row["assumptions"]:
        L.append("  - assumptions (the LLM's own statements, not checked by sbmig):")
        L += [f"    - {llm_text(a, PORT_TEXT_MAX)}" for a in row["assumptions"][:PORT_ASSUMPTIONS_MAX]]
        if len(row["assumptions"]) > PORT_ASSUMPTIONS_MAX:
            L.append(f"    - (+{len(row['assumptions']) - PORT_ASSUMPTIONS_MAX} more)")
    elif row["how"] == "ported":
        L.append("  - assumptions: none stated by the LLM")
    if row.get("members_not_shown"):
        # 라벨은 올라온 jar에서 온 이름이라 코드 구간으로만 쓴다. 목록이 비면 줄이 없다
        L.append("  - framework members whose content sbmig could not show to the LLM (their behaviour may be "
                 f"guessed): {port_members(row['members_not_shown'])}")
    return L


def port_members(values: list[str], more: str = " (+{n} more)") -> str:
    """보여 주지 못한 프레임워크 멤버 라벨을 코드 구간으로 이어 반환한다. 10개를 넘으면 나머지는 개수로 쓴다."""
    shown = ", ".join(md_span(x, CARRY_NAME_MAX) for x in values[:PORT_MEMBERS_MAX])
    return shown + (more.format(n=len(values) - PORT_MEMBERS_MAX) if len(values) > PORT_MEMBERS_MAX else "")


def _port_left_note_en(why: str, note: str) -> str:
    """결과에 넣지 못한 클래스 이름 뒤에 붙일 설명이다. 먼저 필요한 클래스나 LLM이 밝힌 이유를 쓰고, 없으면 붙이지 않는다."""
    if not note:
        return ""
    if why == "needs-left-class":
        return f": needs {md_span(note, CARRY_NAME_MAX)}"
    label = "the LLM's reason" if why == "blocked" else "note"
    return f": {label}: {llm_text(note, PORT_TEXT_MAX)}"


def port_lines(r: RunReport) -> list[str]:
    """프레임워크를 쓰던 클래스를 LLM이 다시 작성한 결과를 영어 절 하나로 만든다.
    결과에 넣었으면 클래스마다 확인할 것을, 넣지 못했으면 이유별로 묶은 클래스를 쓴다.
    이 단계의 기록이 없는 실행이면 빈 목록이고 절이 빠진다.

    Data: `ConversionInfo.port_status`, `port_reason`, `port` (counts for sentences), `ported` / `port_left` (capped
    rows for lists), `ported_total`, `port_left_total`, `port_commit`. The LLM's text (assumptions, registration, a
    blocked reason) is escaped by `md_text`. The Korean twin is `guide_ko.port_lines`. Contract:
    docs/INTERFACES.md "v2.1z-dp" part 5."""
    if not port_recorded(r):
        return []
    c = r.conversion
    status = str(c.port_status).strip()
    code = str(c.port_reason or "").strip()
    reason = PORT_REASON_EN.get(code) or (f"reason {md_span(code, 60)}" if code else "")
    n = port_counts(r)
    module = md_span(c.own_module, 200) if str(c.own_module or "").strip() else "the boot module"
    rows = port_rows(r)
    shown, total, left_shown, left_total = port_shown_totals(r)
    L = [f"### {PORT_TITLE}", ""]
    unread = port_facts_unread(r)
    if unread:
        L += [PORT_FACTS_UNREAD_EN.format(why=PORT_FACTS_UNREAD_WHY_EN[unread]), ""]
    if status == "applied":
        sha = str(c.port_commit or "").strip()
        L += [f"`convert.port`: the LLM rewrote {n['ported']} of the {_count_en(n['candidates'], 'class', 'classes')} "
              f"left for using the framework ({n['asked']} asked, {_count_en(n['llm_calls'], 'LLM call')})"
              + (f" and {n['unlocked']} more {'class' if n['unlocked'] == 1 else 'classes'} came into {module} with "
                 "them; " if n["unlocked"] else f", into {module}; ")
              + f"{_count_en(n['beans'], 'bean definition')} {'was' if n['beans'] == 1 else 'were'} put back "
              f"({_count_en(n['context_files'], 'bean file')} written). The planned final builds passed on this tree "
              f"({_count_en(n['builds'], 'port build')}"
              + (f", commit {md_span(sha[:12], 60)}" if sha else "") + ").", "",
              "**The application was not started.** Check the behaviour of every class listed here: a passing build "
              "shows that a class compiles and keeps the members its bean definitions name, not that it behaves like "
              "the framework-backed class. The assumptions are the LLM's own statements, not findings of sbmig.", ""]
        ported = [x for x in rows if x["how"] == "ported"]
        brought = [x for x in rows if x["how"] != "ported"]
        if ported:
            L += [f"Rewritten by the LLM ({len(ported)} in this report):", ""]
            for x in ported:
                L += _port_row_en(x)
            L.append("")
        if brought:
            L += ["Came in with them: classes that did not use the framework themselves but were left out with the "
                  f"classes above and could come in once those were rewritten ({len(brought)} in this report):", ""]
            for x in brought:
                L += _port_row_en(x)
            L.append("")
        if total > shown:
            L += [f"Showing {shown} of the {_count_en(total, 'class', 'classes')} brought in; the full list is the "
                  "`port` key of "
                  f"`{CARRY_FILE}`.", ""]
        if not_restored_count(r):
            k = not_restored_count(r)
            L += [f"{_count_en(k, 'bean definition')} of classes now in the result {'was' if k == 1 else 'were'} not "
                  "put back because the bean file changed after the conversion (`bean:not-restored` under \"Own code "
                  "not carried over\").", ""]
    else:
        what = {"skipped": "the step did not run",
                "nothing": "no class could be rewritten and brought into the result",
                "rolled-back": "none of the rewritten classes was kept",
                "unconfirmed": "the step tried to take the rewritten classes out, but the tree could not be put back to the "
                               "commit before the step: no build confirmed the delivered tree (flag "
                               "`convert-port-unconfirmed`, see Manual follow-ups)"}.get(status)
        head = f"`convert.port` status {md_span(status, 40)}" + (f", reason {md_span(code, 60)}" if code else "")
        text = head + ": " + (what or "status not known to this report")
        if reason:
            text += f"; {reason}"
        text += (". The delivered tree may still hold part of the rewrite: compare it with the commit named in "
                 "Manual follow-ups. The other sections (own code carried and not carried) describe the project "
                 "before the rewrite, while the delivered files may still hold the rewritten classes."
                 if status == "unconfirmed" else
                 ". The result is the conversion without the classes that use the framework; they are listed under "
                 "\"Own code not carried over\".")
        L += [text, ""]
    groups = port_left_groups(r)
    if groups:
        cap = "" if left_shown >= left_total else f", {left_shown} in this report"
        L += [f"Not ported ({left_total}{cap}), by `why`:", ""]
        for why, items in groups:
            text = PORT_LEFT_WHY_EN.get(why)
            if why == "rolled-back" and status == "unconfirmed":
                text = ROLLED_BACK_UNCONFIRMED_EN
            L.append(f"- {md_span(why or '-', 60)} ({len(items)})" + (f": {text}" if text else ""))
            L += [f"  - {md_span(x['name'], CARRY_NAME_MAX)}{_port_left_note_en(why, x['note'])}" for x in items]
        if left_total > left_shown:
            L.append(f"- (+{left_total - left_shown} more, in the `port` key of `{CARRY_FILE}`)")
        L.append("")
    return L


UPGRADE_TITLE = "Framework upgraded"
WEB_CHECK = "WEB_CHECK"                       # WEB_FOLLOWUP 가운데 옮기지 않은 선언이 아니라 확인할 것만 모은 묶음
WEB_SAFEGUARD = "WEB_SAFEGUARD"               # WEB_FOLLOWUP 가운데 쓴 그대로가 아닌 생성 보완 파일을 모은 묶음


# 파이프라인 사유 코드(pipeline.PIPELINE_REASONS)가 들어갈 묶음. "not-converted"는 옮기지 않은 선언, "check"는 확인할 설정이다
PIPELINE_GROUPS: dict[str, str] = {
    "not-resolved": "check", "outside-module": "check", "two-values": "check", "already-set": "check",
    "kept-as-context": "check", "yaml-overridden": "check", "missing": "check", "entry-limit": "check",
    "pattern-as-written": "check", "imported-as-written": "check", "placeholder-location": "check",
    "annotated-controllers": "check", "annotated-controllers-unchecked": "check", "single-dispatcher": "check",
    "shape-may-open": "check",
    # Spring Boot가 그 모듈의 web.xml을 읽지 않으니 선언이 하나도 옮겨지지 않은 것과 같다
    "boot-app-present": "not-converted",
    # 내장 Tomcat 보완 클래스. 만든 것은 확인할 것이고, 만들지 못한 것은 담당자가 손으로 할 일이다
    "keep-open-written": "check", "context-xml-written": "check", "context-xml-extend": "check",
    "context-xml-written-alone": "check", "context-xml-class-changed": "check",
    "keep-open-removed": "safeguard", "jsp-mapping-removed": "safeguard", "context-xml-removed": "safeguard",
    "jsp-mapping-written": "check",
    "keep-open-names-taken": "not-converted", "jsp-mapping-names-taken": "not-converted",
    "jsp-mapping-not-tomcat": "not-converted", "jsp-mapping-not-boot-4": "not-converted",
}
# 보완 클래스를 만들었다는 사유. 업그레이드 절의 첫 문단이 생성한 파일로 함께 말한다
SAFEGUARD_WRITTEN = ("keep-open-written", "jsp-mapping-written")


def _web_not_converted() -> frozenset[str]:
    """선언을 옮기지 않았다는 뜻의 사유 코드를 반환한다. web.xml 사유는 웹 계획(webplan.NOT_CONVERTED_REASONS)이,
    파이프라인 사유는 ``PIPELINE_GROUPS``가 정한다."""
    from sbmig.fwupgrade.webplan import NOT_CONVERTED_REASONS
    return frozenset(NOT_CONVERTED_REASONS) | {c for c, g in PIPELINE_GROUPS.items() if g == "not-converted"}
UPGRADE_GROUP_MAX = 20                        # 확인 항목 코드마다 보여 줄 최대 항목 수
UPGRADE_LIST_MAX = 20                         # 불러오는 XML, 없앤 파일, 남은 오류의 최대 줄 수
UPGRADE_ITEMS_FILE = "upgrade/items.json"     # 실행 폴더 안의 전체 확인 항목 파일
# 확인 항목 코드마다 (영어 제목, 할 일 한 문장). 이 순서대로 보여 준다(docs/FW-UPGRADE.md 10절)
UPGRADE_GROUPS_EN = (
    ("CONFIG_PATH", "Configuration path and licence",
     "The application needs the framework's configuration folder at start (`-DCONFIG_PATH`) and the licence file in "
     "that folder (without it the framework runs in its education mode): provide both in every environment."),
    ("REMOVED_MODULE", "Framework modules without a release on the new line",
     "These framework modules have no release at the target version and kept their old version: ask the framework "
     "owners what replaces them."),
    ("PARENT_KEPT", "Parents outside the project kept",
     "These poms keep their parent from outside the project and import the Spring Boot BOM instead: check with the "
     "parent's owners that it does not pin older Spring or library versions."),
    ("BOM_PIN_KEPT", "Spring Boot BOM versions kept",
     "These poms import Spring Boot's own BOM at a version above the target; the import was kept while the parent is "
     "now the target version: check that this is intended."),
    ("CLASSIFIER_KEPT", "Framework classifiers to check",
     "These framework dependencies keep their `<classifier>` at the new version, and the jar the build will ask for was "
     "not found in the repositories or could not be confirmed there (the reason is given per item): check that the "
     "named file exists; if it does not, remove the `<classifier>` element or publish the file."),
    ("CLASSIFIER_REMOVED", "Framework classifiers removed",
     "The `<classifier>` element of these framework dependencies was removed, so the build asks for the plain jar of "
     "the new version: check that the plain jar is the one the project needs. Unless a line says otherwise the "
     "repositories were asked (none has the classifier jar at the new version, the plain jar is there)."),
    ("GROUP_CHANGED", "Framework dependencies moved to the framework's group id",
     "This project declared the framework under another group id. The new version is published under the "
     "framework's own group id, so the `<groupId>` of these elements was changed together with the version: if the "
     "jar under the old group id was the project's own modified build, its changes are not in the new version; "
     "check with the owners."),
    ("DATASOURCE_KEPT", "Datasource left in the XML",
     "The datasource bean could not move to `spring.datasource.*` (the reason is given per item) and stays in the XML: check "
     "that the connection still works."),
    ("DATASOURCE_OPTIONS", "Datasource options to check",
     "The datasource moved to `spring.datasource.*`, but these options were not carried or fall back to the pool's "
     "default: set the ones you need as `spring.datasource.hikari.*` keys."),
    ("TX_MANAGERS", "Several transaction managers",
     "The kept XML defines more than one transaction manager, and Spring Boot's transaction auto-configuration can "
     "take the place of its `<tx:annotation-driven>` declaration: check, per item, that `@Transactional` methods run "
     "on the same manager as before."),
    ("XML_BEANS_KEPT", "Beans kept in the XML",
     "These XML files stay as they were and the application class imports them: check that their beans still work."),
    ("CORE_BEAN_KEPT", "Framework beans kept in the XML",
     "The framework registers these beans by itself, but the XML definition is not the plain one (the reason is "
     "given per item) and wins over it (the framework's own keys have no effect on it): check whether it is still "
     "needed."),
    ("PLACEHOLDER_KEPT", "Placeholder configurers kept",
     "These placeholder configurers are not the plain one that reads only the framework's properties file (the "
     "reason is given per item) and were kept: check that the files they read exist where the application runs."),
    ("DISPATCHER_CARRIED", "Dispatcher files carried over",
     "These dispatcher files hold beans that have no Spring Boot setting (interceptors, other controllers): they were "
     "moved to `src/main/resources` and are imported. The dispatcher's beans used to be managed on their own and are "
     "now managed together with the application's other beans, so more than the items name may behave differently: "
     "start the application and open the dispatcher's addresses."),
    ("DISPATCHER_NOT_CARRIED", "Dispatcher files not imported",
     "These dispatcher files are not imported (the reason is given per item): resolve the clash and import the file "
     "if it is needed."),
    ("WEB_INIT_PARAM", "Servlet init parameters not carried",
     "These init parameters or values of `web.xml` were not written as they were (the reason is given per item): "
     "supply each value as the item says (a secret value is required, the application does not start without it)."),
    ("WEB_FOLLOWUP", "web.xml declarations not converted",
     "These `web.xml` declarations did not become Spring Boot configuration or a registration: decide whether each is "
     "still needed and, if so, move it by hand."),
    (WEB_SAFEGUARD, "Generated Tomcat files no longer as written",
     "sbmig generated these files so that the application serves its pages as before; at the end of the run they "
     "were no longer as the upgrade wrote them (changed or removed): put each back as the upgrade wrote it."),
    (WEB_CHECK, "web.xml and dispatcher settings to check",
     "These settings changed or were left as they are during the upgrade (the reason is given per item): check that "
     "they still behave as before."),
    ("RUNTIME_DEPENDENCY", "Runtime libraries not added",
     "The application needs these libraries at run time (the library of a class a kept XML file uses included), but no "
     "version was found in the repository: add them to the pom."),
    ("NOT_WEB", "Modules that are not web applications",
     "These modules have no `web.xml`: they were not made Spring Boot applications and the way they are started was "
     "left as it is; check that it (batch, own `main`) still works on the new version."),
    ("MONGO_OPTIONAL", "MongoDB find results",
     "The framework's MongoDB find activity returns an `Optional` on the new line, which no build shows: check the "
     "code that uses its result."),
    ("XMLNS", "Framework files without a namespace",
     "These service and SQL files got no namespace (`upgrade.xmlns_base` is empty, or the file declares a DOCTYPE or a "
     "schema): ask the operators to set the value, or change the files by hand."),
    ("UNREADABLE", "Files not read",
     "These files could not be read or were not looked at, and were left as they were (the reason is given per item): "
     "check whether they need a change for the upgrade."),
    ("(other)", "Other items", "These items fit no group above: check each one as written."),
)
# 개수 키(sbmig.fwupgrade.model.COUNT_KEYS)의 영어 이름. 이 순서대로 보여 준다
UPGRADE_COUNTS_EN = (
    ("poms", "poms changed"), ("family_versions", "framework versions raised"),
    ("managed_versions", "versions left to the Boot BOM"), ("context_files", "context XML files"),
    ("beans_removed", "beans removed (configured by the framework)"), ("beans_kept", "beans kept in the XML"),
    ("dispatcher_files", "dispatcher files"), ("dispatcher_carried", "dispatcher files carried over"),
    ("registrations", "filters / servlets / listeners registered"), ("properties", "properties written"),
    ("xml_fixes", "fixes in kept XML"), ("namespaces", "namespaces added"), ("logback_fixes", "logback fixes"),
    ("files_written", "files written"), ("files_removed", "files removed"),
    ("newer_pins_kept", "pins above the Boot BOM kept"), ("mapping_orders", "handler mappings given an order"),
    ("classifiers_removed", "framework classifiers removed"), ("classifiers_kept", "framework classifiers to check"),
    ("groups_changed", "framework group ids changed"),
)


def upgraded(r: RunReport) -> bool:
    """이 실행이 접수에서 사내 프레임워크를 Spring Boot를 지원하는 버전으로 올렸으면 True를 반환한다.
    건너뛴 업그레이드(``upgraded=False``)는 False다."""
    u = getattr(r, "upgrade", None)
    return u is not None and bool(getattr(u, "upgraded", False))


def upgrade_groups(u: Any) -> dict[str, list[dict]]:
    """확인 항목을 코드별로 묶어 반환한다. 모르는 코드는 ``(other)``로 묶는다."""
    known = {k for k, _, _ in UPGRADE_GROUPS_EN} - {"(other)", WEB_CHECK, WEB_SAFEGUARD}
    out: dict[str, list[dict]] = {}
    for it in getattr(u, "items", None) or []:
        if not isinstance(it, dict):
            continue
        code = str(it.get("code", "") or "")
        key = code if code in known else "(other)"
        if code == "WEB_FOLLOWUP":
            # 선언을 옮기지 않은 항목과 확인만 하면 되는 항목은 할 일이 달라서 묶음을 나눈다
            reasons = [c for c, _ in upgrade_item_parts(str(it.get("what", "") or "")) if c]
            if reasons and PIPELINE_GROUPS.get(reasons[0]) == "safeguard":
                key = WEB_SAFEGUARD
            elif not reasons or reasons[0] not in _web_not_converted():
                key = WEB_CHECK
        out.setdefault(key, []).append(it)
    return out


# 확인 항목의 사유 코드(sbmig/fwupgrade의 *_REASONS)를 보고서에 쓸 말. 모르는 코드는 원문을 코드 구간으로 둔다
UNREADABLE_PART = "?"                         # 사유도 이름도 아닌 부분의 표시. 보고서는 "파일을 보라"는 말로 쓴다
SECRET_TEMPLATE = "secret-from-property/template"   # 이름 셋(Bean, 매개변수, 설정 키)이 있을 때의 문장 열쇠
# 이름 목록의 마지막 "+<n>"(엔진이 줄인 이름 수)과, 이름 자리에 오는 고정된 말. 두 보고서의 사유 표에 같은 키로 둔다
MORE_KEY = "+<n>"
FIXED_NAMES = ("component-scan", "address-named-beans")
_MORE = re.compile(r"^\+(?P<n>\d+)$")


NEAR_TEMPLATE = "near-miss/template"         # 옮긴 dispatcher 안의 바꾸지 못한 모양 문장 열쇠(이유, 이름)
# 프록시 설정을 이름으로 쓰는 사유. 그 이름은 tx:, aop: 접두어를 붙여 mvc: 설정과 헷갈리지 않게 한다
PROXY_REASONS = ("root-proxying-applies", "application-wide")
_PROXY_PREFIX = {"annotation-driven": "tx:annotation-driven", "config": "aop:config",
                 "aspectj-autoproxy": "aop:aspectj-autoproxy"}
_HANGUL = re.compile(r"[\uac00-\ud7a3]")


UPGRADE_REASONS_EN: dict[str, str] = {
    MORE_KEY: "and {n} more",
    # 그대로 둔 계열 의존성의 classifier(pomplan.CLASSIFIER_REASONS)
    "not-checked": ("file not confirmed in the repositories (a repository refused the request or did not answer, "
                    "there was no lookup, or the check limit was reached)"),
    "no-plain-jar": "file not found at the new version, nor the jar without the classifier",
    "unresolved": "dependency whose classifier holds a property the project does not define",
    # 저장소에 묻지 않고 지운 계열 의존성의 classifier(pomplan.CLASSIFIER_REMOVED_REASONS)
    "configured": "removed by the server's setting upgrade.drop_classifiers, the repository was not asked",
    # 공식 groupId로 옮긴 선언(pomplan.GROUP_REASONS)
    "merged": "declared twice after the change: only the declaration that covers the other was kept",
    "duplicate": ("declared twice after the change with different scope, optional flag or exclusions: both "
                  "declarations were kept; remove one"),
    "replaced": ("an old build of the framework under another name: its classes are in the new framework's jar, so the "
                 "declaration now names that artifact (old, new)"),
    NEAR_TEMPLATE: "not turned into Spring Boot settings because of {why} ({names}); the file is carried as it is.",
    "near:several-mappings": "several handler mappings",
    "near:mapping-property": "a handler mapping setting Spring Boot cannot take",
    "near:controller-property": "a controller setting Spring Boot cannot take",
    "near:pattern-value": "an url pattern the settings cannot hold",
    "near:no-view-resolver": "no view resolver",
    "near:several-view-resolvers": "several view resolvers",
    "near:view-property": "a view resolver setting Spring Boot cannot take",
    "near:view-class": "a view resolver of another kind",
    "near:view-value": "a view path the settings cannot hold",
    "near:no-json-view": "no JSON view bean",
    "near:referenced-elsewhere": "other beans referencing it",
    "filter-scope-wider": "a filter mapped by servlet name to the dispatcher on `/` is now mapped to Spring Boot's "
                          "dispatcher, which also serves the other dispatchers' addresses: the filter runs on more "
                          "requests. Check that it behaves right on them.",
    "filter-dispatcher-types": "the filter's mappings had different dispatcher types and were registered as one with "
                               "all of them: it may run on more requests than before. Check it.",
    "welcome-file-not-served": "welcome files the container opened for a folder address that Spring Boot does not "
                               "open: they no longer answer `/` or their folder. Add a redirect or a controller where "
                               "needed.",
    "welcome-files-not-listed": "more welcome files Spring Boot does not open than could be listed. Look for welcome "
                                "files other than index.html in the web folder.",
    "name:component-scan": "component scan",
    "name:address-named-beans": "beans named after addresses",
    UNREADABLE_PART: "see the file",
    SECRET_TEMPLATE: "secret value, not written into the sources: the application does not start without {key}; set "
                     "it where the application runs ({bean} {param})",
    # web.xml과 dispatcher(webplan.WEB_REASONS)
    "dispatcher-file-missing": "dispatcher file not found", "second-dispatcher": "second dispatcher of the same shape "
    "(carried as a file)", "id-clash": "bean id already defined in an imported file",
    "dispatcher-init-param": "dispatcher init-param", "dispatcher-config-class": "dispatcher context class",
    "dispatcher-multipart": "dispatcher multipart-config", "dispatcher-prefix": "dispatcher path prefix "
    "(spring.mvc.servlet.path)", "dispatcher-extension": "this dispatcher is not one of the framework's shapes, "
    "so its file was carried as it is. Check that requests with its extension are handled as before.",
    "dispatcher-path": "dispatcher mapped to another path", "no-key": "no matching Spring Boot key",
    "unsafe-value": "value that cannot be written as it is", "secret-from-property": "secret value, not carried",
    "extra-url-pattern": "further url-patterns (only the first is written)",
    "context-location-refused": "contextConfigLocation that cannot be read",
    "context-location-unused": "contextConfigLocation without a ContextLoaderListener",
    "not-registered": "declaration not registered", "boot-setting-needed": "declaration that needs a Spring Boot "
    "setting", "jsp-file-servlet": "servlet that names a JSP file", "invalid-class": "not a valid Java class name",
    "filter-on-replaced-servlet": "filter not registered, or that lost the servlet it was mapped to (Spring Boot "
                                  "replaces that servlet)",
    "error-page-status": "error page not generated (status)", "error-page-exception": "error page not generated "
    "(exception)", "error-page-location": "error page not generated (location)",
    "session-no-expiry": "session timeout without expiry (not written)", "session-config": "session settings not "
    "carried", "welcome-file": "welcome files (Spring Boot serves a static index.html only)",
    "mime-mapping": "mime mappings", "security-constraint": "security constraints", "login-config": "login config",
    "security-role": "security roles", "deny-uncovered-http-methods": "deny-uncovered-http-methods",
    "distributable": "distributable (session replication)", "resource-ref": "JNDI resource-ref",
    "resource-env-ref": "JNDI resource-env-ref", "env-entry": "JNDI env-entry", "ejb-ref": "EJB reference",
    "ejb-local-ref": "EJB local reference", "service-ref": "web service reference",
    "message-destination-ref": "message destination reference", "message-destination": "message destination",
    "persistence-context-ref": "JPA persistence-context-ref", "persistence-unit-ref": "JPA persistence-unit-ref",
    "data-source": "data-source declared in web.xml", "jms-connection-factory": "JMS connection factory",
    "jms-destination": "JMS destination", "mail-session": "mail session", "connection-factory": "connection factory",
    "administered-object": "administered object", "post-construct": "post-construct declaration",
    "pre-destroy": "pre-destroy declaration", "jsp-config": "jsp-config", "taglib": "taglib declaration",
    "locale-encoding-mapping-list": "locale encoding mappings", "request-character-encoding": "request character "
    "encoding", "response-character-encoding": "response character encoding", "absolute-ordering": "absolute-ordering "
    "of web fragments", "module-name": "module-name", "unknown-element": "unknown web.xml element",
    "parse-warning": "part of web.xml not understood", "not-scanned": "rest of web.xml not looked at",
    "too-large": "file too large", "unparsed": "file not parsed",
    # dispatcher 파일(dispatcher.DISPATCHER_REASONS, DISPATCHER_CARRIED_REASONS)
    "several-mappings": "a mapping not turned into settings because there are several handler mappings",
    "mapping-property": "a handler mapping with a setting Spring Boot cannot take",
    "controller-property": "a controller with a setting Spring Boot cannot take",
    "pattern-value": "a mapping with an url pattern Spring Boot settings cannot hold",
    "no-view-resolver": "a dispatcher without a view resolver",
    "several-view-resolvers": "a view resolver not turned into settings because there are several",
    "view-property": "a view resolver with a setting Spring Boot cannot take",
    "view-class": "a view resolver of a kind Spring Boot settings cannot hold",
    "view-value": "a view resolver with a view path Spring Boot settings cannot hold",
    "no-json-view": "a dispatcher without a JSON view bean",
    "referenced-elsewhere": "a bean not turned into settings because other beans reference it", "order-set": "handler mappings given an order",
    "interceptors-scoped": "interceptors limited to the dispatcher's addresses",
    "application-wide": "beans or settings that applied only to this dispatcher's addresses now apply to every "
                        "address and bean of the application. Check that they behave right elsewhere too.",
    "single-dispatcher": "before, each dispatcher servlet answered only its own url-patterns; now one dispatcher on "
                         "`/` answers everything. The static files of the webapp root and of the classpath, every "
                         "annotated controller that is a bean and JSPs outside `WEB-INF` answer at their own addresses "
                         "whether or not the old patterns covered them. Check that nothing answers that had to stay "
                         "closed.",
    "root-files-open": "this dispatcher was mapped to `/` or `/*` and took every request, so the files of the webapp "
                       "root (with `/*` also JSPs outside `WEB-INF`) were not served before; now they are. Check that "
                       "none of them had to stay closed.",
    "annotated-controllers": "the project has classes annotated `@Controller` or `@RestController`; every one that "
                             "is registered as a bean now answers at its own mapping. Check that none opens an "
                             "address that did not exist before.",
    "annotated-controllers-unchecked": "the sources were too many to look for classes annotated `@Controller` or "
                                       "`@RestController`; such a class that is registered as a bean now answers at "
                                       "its own mapping. Check that no address opens that did not exist before.",
    "json-view-replaced": "the Jackson 1 JSON view class no longer exists, so the bean now uses the current JSON "
                          "view; the JSON it writes can differ (dates, for example). Check the answers.",
    "json-view-kept": "a Jackson 1 JSON view that sets properties was left as it is; its class no longer exists, so "
                      "the application does not start until the bean is changed. Replace it with the current JSON "
                      "view.",
    "project-configurer": "a placeholder configurer of a project class was left as it is; Spring Boot may register "
                          "its own beside it. Check that the application starts.",
    "property-override": "kept in the XML because the project has a PropertyOverrideConfigurer, which changes bean "
                         "properties by bean name. Check that this bean's values are as before.",
    "filter-order-differs": "a filter with both a url-pattern and a servlet-name mapping keeps its place; for "
                            "requests it matched only by servlet name it now runs before filters it used to run "
                            "after. Check the order where it matters.",
    "filter-without-mapping": "a filter declared without any filter-mapping was not registered: it ran on no "
                              "request before either, but its init no longer runs. Check code that relies on it.",
    "local-override-set": "the configurer's class was replaced by the current one and `localOverride` set to true, "
                          "so the values of its own file still win over system properties and environment "
                          "variables, as before.",
    "shape-may-open": "the new framework version serves the framework's `*.mvc` and `*.json` addresses by default. "
                      "If this application should not serve them, switch each off in its configuration: {keys}",
    "context-not-complete": "kept because not every context file could be seen",
    "mvc-removed": "mvc: elements removed (Spring Boot does their work)",
    "order-not-set": "a pattern reaches beyond this dispatcher's addresses, so no order was set. As it is, this "
                     "mapping's addresses do not answer: narrow the patterns to the dispatcher's addresses and set an "
                     "order.",
    "view-resolver-conflict": "the carried JSP view resolver overlaps Spring Boot's: `spring.mvc.view.prefix` and "
                              "`.suffix`, written for the framework's pages, have no effect and those pages are found "
                              "through this resolver. Check that the framework's pages open as before.",
    "placeholder-configurer": "the carried ${…} configurer now applies to every bean of the application; a key it "
                              "cannot find stops the start. Start the application and check.",
    "same-class-in-root": "a root context bean has the same class, so injection by type now finds two beans. If the "
                          "start stops, name the bean where it is injected.",
    "addresses-may-open": "the classic dispatcher served only its declared mapping; Spring Boot also serves annotated "
                          "controllers and beans named after addresses. Check that no address opens that did not exist before.",
    "root-proxying-applies": "the root context's proxying (AOP, transactions) now reaches the carried beans too. "
                             "Check how they behave.",
    "servlet-config-aware": "a ServletConfigAware bean no longer gets the old servlet's config. Check the code that "
                            "relied on it.",
    "placeholder-location": "a context location with a ${…} value, imported as written. Set that value where the "
                            "application runs.", "mvc-namespace": "mvc: elements kept (next "
    "to Spring Boot's MVC configuration)",
    # 읽지 못한 XML(contextxml.UNREADABLE_REASONS)
    "empty": "empty file", "encoding": "unknown encoding", "not-well-formed": "not well-formed XML",
    "structure": "XML structure not understood", "not-beans-root": "not a Spring beans file",
    "not-regular-file": "not a regular file", "cannot-read": "cannot be read",
    # 웹 애플리케이션이 아닌 모듈(pomplan.NOT_WEB_REASONS)
    "ear-packaging": "the WAR this EAR packages is now a Spring Boot application (Jakarta Servlet 6): check that the "
                     "server the EAR is deployed to supports that line and whether the version of `application.xml` "
                     "has to be raised.",
    # 남긴 기본 Bean과 설정값 치환 Bean(contextxml.CORE_KEPT_REASONS, PLACEHOLDER_REASONS)
    "attribute": "other attribute", "constructor-arg": "constructor argument", "child-element": "other child element",
    "property": "other property", "property-twice": "property set twice", "other-class": "other class",
    "other-id": "other id", "inside-profile": "inside a profile", "parent-of-bean": "parent of another bean",
    "datasource-not-moved": "kept because no datasource was moved to `spring.datasource.*`",
    "lenient": "ignores missing values", "other-location": "reads another file", "several-locations": "reads several "
    "files", "other-property": "other property", "legacy-class": "legacy class (replaced by "
    "PropertySourcesPlaceholderConfigurer)",
    # 데이터소스(datasource.DATASOURCE_KEPT_REASONS, DATASOURCE_OPTION_REASONS)
    "unreadable-file": "file not readable", "placeholder-configurer-kept": "a placeholder configurer was kept",
    "bean-attributes": "bean attributes", "constructor-arguments": "constructor arguments",
    "child-elements": "child elements", "no-id": "no bean id", "name-taken": "name already taken",
    "password-form": "password not a value or placeholder", "password-literal": "literal password",
    "no-url": "no URL", "url-credentials": "URL may carry credentials", "value-form": "value form cannot be moved",
    "jndi-lookup": "JNDI lookup", "not-dbcp": "not a dbcp pool", "not-only-datasource": "more than one datasource",
    "referenced-otherwise": "referenced by name elsewhere", "not-carried": "options not carried",
    "pool-size-default": "pool size left to the default", "pool-unlimited": "unlimited pool size",
    "min-idle-default": "minimum idle left to the default",
    # 트랜잭션 관리자(transactions.TX_REASONS)
    "declaration-kept": "Spring Boot's transaction auto-configuration was switched off "
                        "(`spring.autoconfigure.exclude` in `application.properties`) so that the manager the "
                        "`<tx:annotation-driven>` declaration names is used as before. Check that `@Transactional` "
                        "methods run on the same manager as before.",
    "declaration-replaced": "Spring Boot's transaction auto-configuration could not be switched off. When the result "
                            "has Spring Boot's JDBC starter or JPA, it takes the place of the "
                            "`<tx:annotation-driven>` declaration, so a `@Transactional` call fails or runs on the "
                            "manager marked `primary`. Add Spring Boot's transaction auto-configuration class "
                            "(`TransactionAutoConfiguration`) to `spring.autoconfigure.exclude`.",
    "declarations-differ": "The `<tx:annotation-driven>` declarations name different managers. The upgraded "
                           "application has one context, so only the declaration read first applies: check which "
                           "one does.",
    "no-declaration": "No `<tx:annotation-driven>` declaration. When the result has Spring Boot's JDBC starter or "
                      "JPA, `@Transactional` annotations, which the classic application ignored, apply, and a call "
                      "fails when no single manager can be chosen. Where code uses `@Transactional`, name the "
                      "manager.",
    # pom과 모듈(modules.UNREADABLE_REASONS)
    "missing": "file missing", "symbolic-link": "symbolic link", "not-regular": "not a regular file",
    "not-parsed": "not parsed", "outside-project": "outside the project",
    "placeholder": "module named by a property (not followed)",
    "placeholder-default": "placeholder with a default value (not moved)",
    # 네임스페이스(xmlns.XMLNS_REASONS)
    "doctype": "files with a DOCTYPE", "no-namespace-schema": "files with a no-namespace schema",
    # 파이프라인(pipeline.PIPELINE_REASONS)
    "not-resolved": "location not found in the module", "outside-module": "classpath location outside the module",
    "two-values": "key given two values (the first is written)", "already-set": "key the project already sets",
    "kept-as-context": "dispatcher file kept as a context file", "yaml-overridden": "application.yml in the same "
    "folder (the generated properties win)", "entry-limit": "files past the entry limit not looked at",
    "pattern-as-written": "classpath pattern imported as written", "imported-as-written": "unreadable context file "
    "imported unchanged",
    # 내장 Tomcat 보완 클래스(pipeline._safeguards)
    "keep-open-written": "Tomcat 11 finishes the response when a forward returns, so a filter that writes after the "
                         "chain (a page decorator) would send an empty page under `java -jar`. This generated class "
                         "keeps the response open, as the old container did. Check the pages these filters write to.",
    "keep-open-names-taken": "the class that keeps the response open after a forward was not generated: the names "
                             "`KeepResponseOpenAfterForward` and `SbmigKeepResponseOpenAfterForward` are both taken in "
                             "the application's package. Tomcat 11 finishes the response when a forward returns, so "
                             "these filters send an empty page if they write after the chain. Add a "
                             "`TomcatContextCustomizer` bean that calls `setSuspendWrappedResponseAfterForward(false)`.",
    "context-xml-written": "generated for an external Tomcat 11: it keeps the response open after a forward, as the "
                           "generated class does under `java -jar`. A server whose host ignores the application's "
                           "`context.xml` needs the same setting in its own context configuration.",
    "context-xml-written-alone": "generated for an external Tomcat 11: it keeps the response open after a "
                                 "forward. The class that would do the same under `java -jar` was not generated "
                                 "because its names are taken: see the item on the registrations class.",
    "context-xml-class-changed": "generated for an external Tomcat 11: it keeps the response open after a forward. "
                                 "The class that does the same under `java -jar` is not as generated (changed or "
                                 "removed): see its own item.",
    "keep-open-removed": "the generated class that keeps the response open after a forward is no longer as the "
                         "upgrade wrote it (changed or removed). Under `java -jar` a filter that writes after the "
                         "chain may send an empty page: put the class back as the upgrade wrote it.",
    "jsp-mapping-removed": "the generated class that lets the project's servlet take its JSP addresses is no longer "
                           "as the upgrade wrote it (changed or removed). Under `java -jar` the project's servlet may "
                           "not be called for `*.jsp` / `*.jspx`: put the class back as the upgrade wrote it.",
    "context-xml-removed": "the generated `context.xml` is no longer as the upgrade wrote it (changed or removed). On "
                           "an external Tomcat 11 a filter that writes after the chain may send an empty page: put "
                           "the file back as the upgrade wrote it.",
    "context-xml-extend": "the project's own `context.xml` was left as it is. Add "
                          "`suspendWrappedResponseAfterForward=\"false\"` to its `<Context>`: without it an external "
                          "Tomcat 11 sends an empty page where a filter writes after the chain.",
    "jsp-mapping-written": "Spring Boot's embedded Tomcat keeps `*.jsp` and `*.jspx` for its own JSP servlet and "
                           "ignores a project servlet mapped there without a warning. This generated class lets the "
                           "project's servlet take its patterns under `java -jar`, as on the old server; the "
                           "embedded JSP engine then compiles no page reached through those patterns, forwards "
                           "included, as on the old server. Check the servlet and its addresses.",
    "jsp-mapping-names-taken": "Spring Boot's embedded Tomcat keeps `*.jsp` and `*.jspx` for its own JSP servlet "
                               "and ignores the project servlet's mapping without a warning. The class that lets the "
                               "servlet take them was not generated: the names `JspServletMappingForProject` and "
                               "`SbmigJspServletMappingForProject` are both taken in the application's package. Mark "
                               "the embedded `jsp` servlet replaceable (`setOverridable(true)` in a "
                               "`TomcatContextCustomizer` bean) or run the WAR on an external Tomcat.",
    "jsp-mapping-not-tomcat": "the embedded server is not Tomcat, so no class was generated to let the project's "
                              "servlet take its JSP patterns. Check under `java -jar` that the servlet answers them "
                              "and not the server's own JSP handling.",
    "jsp-mapping-not-boot-4": "the result is not on Spring Boot 4, so no class was generated to let the project's "
                              "servlet take its JSP patterns. Check under `java -jar` that the servlet answers them "
                              "and not the server's own JSP servlet.",
    "boot-app-present": "this module is already a Spring Boot application, so Spring "
    "Boot does not read its web.xml: the filters, servlets and addresses of that web.xml do not exist when the "
    "application runs. Move them to Spring Boot configuration by hand.",
}


def _names_first() -> tuple[str, ...]:
    """업그레이드 확인 항목 가운데 내용에 이유보다 대상 이름을 먼저 쓰는 항목 코드의 목록이다."""
    from sbmig.fwupgrade.model import ITEM_NAMES_FIRST
    return tuple(ITEM_NAMES_FIRST)


def _own_bare_reasons(code: str) -> tuple[str, ...]:
    """이름을 먼저 쓰는 항목 코드가 이름 없이 이유만 쓸 때 나올 수 있는 이유 목록을 반환한다.
    이 목록으로 항목의 내용이 이유인지 대상 이름인지 구분한다.
    ``XML_BEANS_KEPT``와 ``CLASSIFIER_REMOVED``에만 있다. 다른 코드면 빈 튜플이고, 내용을 모두 이름으로 본다."""
    if code == "CLASSIFIER_REMOVED":
        try:
            from sbmig.fwupgrade.pomplan import CLASSIFIER_REMOVED_REASONS
            return tuple(CLASSIFIER_REMOVED_REASONS)
        except ImportError:
            return ()
    if code != "XML_BEANS_KEPT":
        return ()
    try:
        from sbmig.fwupgrade.contextxml import XML_BEANS_KEPT_REASONS
        return tuple(XML_BEANS_KEPT_REASONS)
    except ImportError:
        return ()


def upgrade_item_parts(what: str, known: Any = None, code: str = "") -> list[tuple[str, str]]:
    """확인 항목의 ``what``을 (사유 코드, 이름) 목록으로 나눈다. 이름만 있는 부분은 사유 코드가 빈 문자열이다.
    사유는 부분의 첫 ``": "`` 앞에서만 읽고 이름에서는 읽지 않는다. 사유도 이름도 아닌 부분은 ``("?", "")``이다.

    Form (``sbmig/fwupgrade/model.py``): ``<reason>``, ``<reason>: <names>`` or names, parts joined by ``"; "``
    (``webplan.ITEM_SEPARATOR``). For the item codes of ``model.ITEM_NAMES_FIRST`` a part without ``": "`` is names
    (never looked up as a reason, docs/FW-UPGRADE.md section 10); for the other codes it must be a known reason. ``code`` empty =
    the item code is not known: a colon-less part that is a known reason is a reason, else names."""
    known = UPGRADE_REASONS_EN if known is None else known
    names_first = code in _names_first()
    out: list[tuple[str, str]] = []
    for part in [p.strip() for p in " ".join(str(what or "").split()).split("; ") if p.strip()]:
        head, sep, rest = part.partition(": ")
        if sep:
            out.append((head, rest.strip()) if head in known else (UNREADABLE_PART, ""))
        elif names_first and part in _own_bare_reasons(code):
            # 이 항목 코드가 이름 없이 쓰는 자기 사유다(이름이 안전하지 않아 뺀 경우)
            out.append((part, ""))
        elif names_first:
            out.append(("", part))
        elif part in known:
            out.append((part, ""))
        elif not code:
            out.append(("", part))
        else:
            out.append((UNREADABLE_PART, ""))
    return out


# 사유 없이 이름만 담은 항목에 붙일 말(항목 코드별). 이름이 무엇인지 알려 준다
UPGRADE_NAMES_EN = {
    "XML_BEANS_KEPT": "beans kept", "CORE_BEAN_KEPT": "bean", "PLACEHOLDER_KEPT": "bean",
    "DATASOURCE_KEPT": "datasource bean", "DATASOURCE_OPTIONS": "datasource bean", "DISPATCHER_CARRIED": "beans carried",
    "DISPATCHER_NOT_CARRIED": "beans", "WEB_INIT_PARAM": "names", "WEB_FOLLOWUP": "names", "REMOVED_MODULE": "module",
    "PARENT_KEPT": "parent", "BOM_PIN_KEPT": "BOM", "RUNTIME_DEPENDENCY": "library", "XMLNS": "files", "CONFIG_PATH": "properties file",
    "NOT_WEB": "module", "MONGO_OPTIONAL": "activity", "UNREADABLE": "detail", "TX_MANAGERS": "transaction managers",
    "CLASSIFIER_REMOVED": "artifact and classifier", "CLASSIFIER_KEPT": "file",
    "GROUP_CHANGED": "declared before as",
}
# 네임스페이스 항목의 파일 종류(rules의 xmlns.kinds 값)
XMLNS_KINDS_EN = {"service": "service XML files", "query": "SQL files"}
_COUNT_PART = re.compile(r"^(?P<k>[a-z][a-z0-9-]{0,40}): (?P<n>\d+)$")


def item_line(it: dict, reasons: dict[str, str], names_words: dict[str, str], kinds: dict[str, str], *,
              text: Any = None, span: Any = None, with_code: bool = False, sub_indent: str = "  ",
              fw: str = "") -> str:
    """확인 항목 한 줄을 ``reasons``(사유 코드의 말)와 ``names_words``(이름 앞의 말)로 만든다. 두 보고서가 같이 쓴다.
    사유가 있으면 사유의 말 뒤에 이름을, 이름뿐이면 이름 앞에 그 이름이 무엇인지를 쓴다. 네임스페이스 항목은 종류별 개수를 쓴다.
    부분이 셋 이상이면 첫 줄에 파일을 쓰고 부분마다 ``sub_indent``로 들여 쓴 하위 목록 줄을 붙인다(줄바꿈으로 잇는다)."""
    # 사유의 말은 우리 문장이라 백틱(코드 구간)을 그대로 둔다. 프로젝트에서 온 이름만 span으로 정리한다
    text = text or (lambda t, _n=0: t)
    span = span or md_span
    code = str(it.get("code", "") or "")
    f = str(it.get("file", "") or "").strip()
    what = " ".join(str(it.get("what", "") or "").split())
    parts: list[str] = []
    if code == "XMLNS" and what:
        for piece in what.split(", "):
            m = _COUNT_PART.match(piece.strip())
            if m and (m.group("k") in reasons or m.group("k") in kinds):
                word = reasons.get(m.group("k")) or kinds[m.group("k")]
                parts.append(f"{text(word, 200)} {m.group('n')}")
            else:
                parts.append(span(piece, 200))
    else:
        for reason, names in upgrade_item_parts(what, reasons, code):
            if reason == UNREADABLE_PART:
                parts.append(text(reasons[UNREADABLE_PART], 200))
            elif reason == "secret-from-property" and len([n for n in names.split(", ") if n]) == 3:
                bean, param, key = names.split(", ")
                parts.append(reasons[SECRET_TEMPLATE].format(key=span(key, 200), bean=span(bean, 200),
                                                             param=span(param, 200)))
            elif reason and names and code == "DISPATCHER_CARRIED" and f"near:{reason}" in reasons:
                # 바꾸지 못한 모양: 이유와 대상, 그리고 그래서 어떻게 했는지
                parts.append(reasons[NEAR_TEMPLATE].format(why=text(reasons[f"near:{reason}"], 200),
                                                           names=name_list(names, reasons, span)))
            elif reason and _is_sentence(reasons[reason]):
                # 할 일까지 적은 문장이면 대상 이름은 문장 끝 괄호에 쓰고 마침표로 끝낸다
                names = _proxy_names(names) if reason in PROXY_REASONS else names
                phrase = reasons[reason]
                if "{keys}" in phrase:
                    # 끄는 설정 줄이 모양 이름을 말하므로 이름은 따로 쓰지 않는다
                    phrase, names = phrase.replace("{keys}", shape_switch_keys(fw, names)), ""
                parts.append(sentence_with_names(text(phrase, 400),
                                                 name_list(names, reasons, span) if names else ""))
            elif reason:
                parts.append(text(reasons[reason], 400) + (f" — {name_list(names, reasons, span)}" if names else ""))
            elif names:
                word = names_words.get(code, "")
                parts.append((f"{word} " if word else "") + name_list(names, reasons, span))
    tag = f"{span(code, 40)} " if with_code else ""
    if len(parts) > 2:
        head = f"{tag}{span(f, 200)}:" if f else f"{tag}".rstrip() or "-"
        return "\n".join([head] + [f"{sub_indent}- {p}" for p in parts])
    body = "; ".join(parts)
    line = f"{span(f, 200)}: {body}" if f and body else (body or span(f, 300))
    return f"{tag}{line}"


def shape_switch_keys(fw: str, names: str) -> str:
    """이름 붙은 모양(``mvc``, ``json``)마다 그 모양을 끄는 설정 줄을 코드 구간으로 이어 반환한다.
    키는 규칙 파일의 ``dispatcher.shapes.<모양>.enabled_key``에서 프레임워크 이름을 채워 읽는다. 이름이 없거나
    규칙을 읽지 못하면 ``<framework>`` 자리 표시로 쓴다.

    The company overlay (`upgrade.rules`) is not at hand in the renderer: the keys are the shipped rules' keys."""
    shapes = [n.strip() for n in str(names or "").split(", ") if n.strip() in ("mvc", "json")] or ["mvc", "json"]
    keys = []
    rules = None
    if fw:
        try:
            from sbmig.fwupgrade.rules import load_rules
            rules = load_rules(fw)
        except Exception:  # noqa: BLE001 - 규칙을 읽지 못하면 자리 표시로 쓴다
            rules = None
    for sh in shapes:
        key = (rules.text(f"dispatcher.shapes.{sh}.enabled_key") if rules is not None else "") or \
            f"<framework>.web.{sh}.enabled"
        keys.append(f"`{key}=false`")
    return ", ".join(keys)


def _proxy_names(names: str) -> str:
    """프록시 설정 이름에 tx:, aop: 접두어를 붙인다. 이름이 같은 mvc: 설정과 헷갈리지 않게 한다."""
    return ", ".join(_PROXY_PREFIX.get(n.strip(), n.strip()) for n in names.split(", "))


def sentence_with_names(phrase: str, names: str) -> str:
    """할 일까지 적은 문장 끝에 대상 이름을 괄호로 붙이고 마침표로 끝낸다.
    한국어 문장은 괄호 앞에 띄어 쓰지 않는다(「…확인해 주세요(`x`).」)."""
    body = phrase.rstrip().rstrip(".")
    if not names:
        return body + "."
    return f"{body}({names})." if _HANGUL.search(body[-3:] or "") else f"{body} ({names})."


def name_list(names: str, words: dict[str, str], span: Any = None) -> str:
    """이름 목록(쉼표로 이은 것)을 쓴다. 이름은 코드 구간으로, 고정된 말(``FIXED_NAMES``)은 그 말로 쓴다.
    마지막의 ``+<n>``은 줄인 이름 수라 ``words[MORE_KEY]``의 말로 쓴다(이름으로 쓰지 않는다)."""
    span = span or md_span
    items = [n.strip() for n in str(names).split(", ") if n.strip()]
    more = ""
    if items and _MORE.match(items[-1]):
        more = words[MORE_KEY].format(n=_MORE.match(items.pop()).group("n"))
    fixed = [words[f"name:{n}"] for n in items if f"name:{n}" in words]
    plain = [n for n in items if f"name:{n}" not in words]
    out = ", ".join(x for x in ([span(", ".join(plain), 300)] if plain else []) + fixed)
    return f"{out} {more}".strip() if more else out


def _is_sentence(phrase: str) -> bool:
    """이유 설명이 짧은 구절이 아니라 할 일까지 쓴 문장이면 True를 반환한다. 이때는 대상 이름을 문장 끝 괄호에 넣는다."""
    p = phrase.rstrip()
    return p.endswith(("주세요", "니다", ".")) or ". " in p


def upgrade_item(it: dict, with_code: bool = False, fw: str = "") -> str:
    """확인 항목 한 줄(파일과 내용)을 영어로 만든다. 사유 코드는 말로 바꾸고 이름은 코드 구간으로 둔다.
    ``with_code``면 항목 코드를 앞에 붙인다. ``fw``는 설정 키를 채울 프레임워크 이름이다."""
    return item_line(it, UPGRADE_REASONS_EN, UPGRADE_NAMES_EN, XMLNS_KINDS_EN, with_code=with_code, fw=fw)


def _upgrade_then(r: RunReport) -> str:
    """영어 업그레이드 절에서 업그레이드 뒤에 빌드를 했는지 말하는 줄을 만든다. 빌드 전에 끝났으면 그렇다고 쓴다."""
    if r.final_build is not None and r.final_build.ok:
        return "- Then: the build"
    if r.final_build is not None:
        return "- Then: the build ran (the outcome is in Result at the top)"
    if _aborted_run(r):
        return "- Then: the run ended before the build (the reason is in Manual follow-ups)"
    return "- Then: the run ended before the build"


def upgrade_kind(info: Any) -> str:
    """업그레이드가 무엇을 했는지 반환한다. 웹 모듈 하나라도 Spring Boot 애플리케이션으로 바꿨으면 ``application``이다.
    그 표시는 없앤 파일 가운데 ``web.xml``이 있는 것이다. 그 밖은 ``versions``(프레임워크 버전, pom, XML 고침만)다.

    Contract: docs/FW-UPGRADE.md section 11; the run status (`upgrade.kind`) uses it too."""
    removed = [str(x) for x in (getattr(info, "removed", None) or [])]
    return "application" if any(x.replace("\\", "/").rsplit("/", 1)[-1] == "web.xml" for x in removed) else "versions"


def module_made_application(info: Any, module: dict) -> bool:
    """그 모듈을 Spring Boot 애플리케이션으로 바꿨으면 True를 반환한다. 그 모듈의 ``web.xml``을 없앴으면 바꾼 것이다.
    없앤 파일은 경로가 가장 길게 맞는 모듈의 것으로 본다."""
    def norm(path: Any) -> str:
        x = str(path or "").replace("\\", "/").strip("/")
        return "" if x in ("", ".") else x
    paths = [norm(m.get("path")) for m in getattr(info, "modules", None) or [] if isinstance(m, dict)]
    me = norm(module.get("path"))
    for x in getattr(info, "removed", None) or []:
        p = str(x).replace("\\", "/")
        if p.rsplit("/", 1)[-1] != "web.xml":
            continue
        owners = [m for m in paths if not m or p.startswith(m + "/")]
        if owners and max(owners, key=len) == me:
            return True
    return False


def row_flag(row: dict, key: str) -> Optional[bool]:
    """모듈 행의 참/거짓 칸(``"true"`` / ``"false"``)을 읽는다. 없거나 다른 값이면 None이다."""
    v = str(row.get(key, "") or "").strip().lower()
    return True if v == "true" else False if v == "false" else None


def made_applications(info: Any) -> list[str]:
    """프레임워크 업그레이드가 Spring Boot 애플리케이션으로 바꾼 모듈의 경로를 반환한다.
    보고서와 화면이 프로젝트 전체를 바꿨는지, 일부 모듈만 바꿨는지를 이 목록으로 말한다. 빈 목록이면 바꾼 모듈이 없다."""
    mods = [m for m in getattr(info, "modules", None) or [] if isinstance(m, dict)]
    return [str(m.get("path") or ".") for m in mods if module_made_application(info, m)]


def whole_project_made(info: Any) -> bool:
    """모든 모듈을 Spring Boot 애플리케이션으로 바꿨으면 True를 반환한다. 모듈 목록이 없으면 종류로 정한다."""
    mods = [m for m in getattr(info, "modules", None) or [] if isinstance(m, dict)]
    if not mods:
        return upgrade_kind(info) == "application"
    return len(made_applications(info)) == len(mods)


def module_versions(u: Any) -> dict[str, str]:
    """모듈마다 업그레이드 전 프레임워크 버전을 반환한다. 계열 아티팩트를 직접 선언하지 않은 모듈은 뺀다."""
    out: dict[str, str] = {}
    for m in getattr(u, "modules", None) or []:
        if isinstance(m, dict) and str(m.get("from_version", "") or "").strip():
            out[str(m.get("path") or ".")] = str(m.get("from_version")).strip()
    return out


def versions_differ(u: Any) -> bool:
    """업그레이드 전에 모듈마다 프레임워크 버전이 달랐으면 True를 반환한다.
    이때 보고서는 이전 버전을 하나로 말하지 않고 모듈별로 쓴다."""
    return len(set(module_versions(u).values())) >= 2


def version_kept(u: Any) -> bool:
    """업그레이드에서 프레임워크 버전이 바뀌지 않았으면 True를 반환한다. 전 버전을 읽지 못했으면 False다.
    전 버전은 트리에서 가장 낮은 버전이다. 모듈 하나라도 대상 버전보다 아래였으면 바뀐 것이다."""
    from sbmig.fwupgrade.modules import UNKNOWN_VERSION
    before, after = str(getattr(u, "from_version", "") or ""), str(getattr(u, "to_version", "") or "")
    if any(v != after for v in module_versions(u).values()):
        return False
    # 모듈별 버전이 없는 예전 기록이라도 올린 버전 개수가 있으면 바뀐 것이다
    if int((getattr(u, "counts", None) or {}).get("family_versions") or 0) > 0:
        return False
    return bool(before and after and before != UNKNOWN_VERSION and before == after)


def version_unknown(u: Any) -> bool:
    """업그레이드 전 프레임워크 버전을 읽지 못했으면 True를 반환한다. 이때 보고서는 이전 버전을 읽지 못했다고 쓴다."""
    from sbmig.fwupgrade.modules import UNKNOWN_VERSION
    return str(getattr(u, "from_version", "") or "") in ("", UNKNOWN_VERSION)


def safeguards_written(u: Any) -> list[str]:
    """업그레이드가 만든 내장 Tomcat 보완 클래스의 사유 코드를 ``SAFEGUARD_WRITTEN`` 순서로 반환한다. 없으면 빈 목록이다.
    확인 항목에서 읽는다. 첫 부분의 사유가 그 코드인 ``WEB_FOLLOWUP`` 항목이 있으면 만든 것이다."""
    seen: set[str] = set()
    for it in getattr(u, "items", None) or []:
        if isinstance(it, dict) and it.get("code") == "WEB_FOLLOWUP":
            head = str(it.get("what", "") or "").split("; ", 1)[0].split(": ", 1)[0].strip()
            if head in SAFEGUARD_WRITTEN:
                seen.add(head)
    return [c for c in SAFEGUARD_WRITTEN if c in seen]


# 업그레이드 절 첫 문단에서 생성한 보완 클래스를 부르는 말
SAFEGUARD_FILES_EN = {"keep-open-written": "a class that keeps the response open after a forward",
                      "jsp-mapping-written": "a class that lets the project's servlet take its JSP addresses"}


def upgrade_paragraph_en(u: Any, fw: str, normalized: bool = False) -> str:
    """업그레이드 절의 첫 문단을 영어로 만든다. 업그레이드 기록이 말하는 일만 쓴다.
    ``normalized``면 모듈 밖 폴더의 파일을 모듈로 옮긴 실행이라 구조를 바꾸지 않았다고 쓰지 않는다."""
    kept = version_kept(u)
    if upgrade_kind(u) == "application":
        raised = ("was already on its Spring Boot line and kept its version, and" if kept else
                  "was raised to its Spring Boot line and")
        dispatchers = " and the dispatcher XML" if int((u.counts or {}).get("dispatcher_files") or 0) else ""
        made = made_applications(u)
        who = ("the project became a Spring Boot application" if whole_project_made(u) else
               ("the web module " if len(made) == 1 else "the web modules ") + md_span(", ".join(made), 200)
               + (" became a Spring Boot application" if len(made) == 1 else " became Spring Boot applications"))
        generated = "".join(f", {SAFEGUARD_FILES_EN[c]}" for c in safeguards_written(u))
        text = (f"The project keeps {fw}: after the recipes (OpenRewrite) the framework {raised} {who} in place. "
                f"`web.xml`{dispatchers} became Spring Boot configuration "
                f"(`application.properties`, a generated application class{generated})")
        text += ("; the application context XML stays and is imported." if u.kept_xml else ".")
    else:
        fixes = int((u.counts or {}).get("xml_fixes") or 0) + int((u.counts or {}).get("logback_fixes") or 0)
        what = "the poms" + (" and the XML files" if fixes else "") + " were adjusted"
        raised = "was already on its Spring Boot line and kept its version" if kept else \
            "version was raised to its Spring Boot line"
        text = (f"The project keeps {fw}: after the recipes (OpenRewrite) the framework {raised}, {what}; "
                + ("apart from the files the layout normalisation moved into the module, the project's structure "
                   "was not changed." if normalized else "the project's structure was not changed."))
    return text + " The company parents and mandatory artifacts are not applied."


def framework_upgrade_lines(r: RunReport) -> list[str]:
    """사내 프레임워크를 업그레이드한 실행의 영어 절을 만든다. 업그레이드하지 않은 실행이면 빈 목록을 반환한다.
    머리 표 바로 아래, 사내 프레임워크 절 앞에 둔다. 한국어 안내서의 업그레이드 절과 같은 사실을 쓴다.

    English only (no `tr`): the Korean guide renders its own block (`guide_ko.framework_upgrade_lines`). Data:
    `RunReport.upgrade` (`sbmig.core.models.UpgradeInfo`). Items are grouped by code in the order of
    UPGRADE_GROUPS_EN, at most UPGRADE_GROUP_MAX each; the full list is `upgrade/items.json`. Every value from the
    project goes through `md_span` / `md_text`. Contract: docs/FW-UPGRADE.md sections 10, 11."""
    if not upgraded(r):
        return []
    u = r.upgrade
    fw = f"the {md_text(u.framework, 80)} framework" if str(u.framework or "").strip() else "the in-house framework"
    L = [f"## {UPGRADE_TITLE}", ""]
    from .beanjava import GONE_PLACE_EN, kept_group_tail_en, upgrade_tail_en
    from .beanjava import gone_item as bean_java_gone_item
    from .beanjava import gone_line as bean_java_gone_line
    L.append(upgrade_paragraph_en(u, fw, layout_normalized(r)) + upgrade_tail_en(r))
    L.append("")
    if u.to_version and version_kept(u):
        L.append(f"- Framework version: {md_span(u.to_version, 60)} (unchanged)")
    elif u.to_version and version_unknown(u):
        L.append(f"- Framework version: {md_span(u.to_version, 60)} (the earlier version could not be read)")
    elif u.to_version and versions_differ(u):
        L.append(f"- Framework version: {md_span(u.from_version, 60)} → {md_span(u.to_version, 60)} (the lowest of "
                 "the modules' versions; each module's is in the list below)")
    elif u.to_version and u.from_version == u.to_version:
        L.append(f"- Framework version: {md_span(u.to_version, 60)} (some modules were raised to it)")
    elif u.to_version:
        L.append(f"- Framework version: {md_span(u.from_version, 60)} → {md_span(u.to_version, 60)}")
    if u.boot_version:
        L.append(f"- Spring Boot: {md_span(u.boot_version, 60)}")
    mods = [m for m in (u.modules or []) if isinstance(m, dict)]
    if mods:
        parts = []
        own = module_versions(u) if versions_differ(u) else {}
        for m in mods[:UPGRADE_LIST_MAX]:
            kind = ("not changed" if row_flag(m, "changed") is False else
                    "made a Spring Boot application" if module_made_application(u, m) else
                    "Spring Boot style module (framework version raised)" if row_flag(m, "boot_style") is True else
                    "files untouched, the parent pom's changes apply"
                    if row_flag(m, "changed") is True and row_flag(m, "edited") is False else
                    "web, versions and XML settings adjusted where needed" if str(m.get("web", "")).lower() == "true" else "not web")
            pk = str(m.get("packaging", "") or "").strip()
            # 모듈마다 버전이 다르면 그 모듈이 올리기 전 쓰던 버전을 함께 쓴다
            ver = own.get(str(m.get("path") or "."), "")
            ver = f", from {md_span(ver, 40)}" if ver else ""
            parts.append(f"{md_span(m.get('path', '') or '.', 200)} ({kind}{', ' + md_text(pk, 20) if pk else ''}{ver})")
        more = f", +{len(mods) - UPGRADE_LIST_MAX} more" if len(mods) > UPGRADE_LIST_MAX else ""
        L.append(f"- Modules: {', '.join(parts)}{more}")
    if u.commit:
        L.append(f"- Upgrade commit: {md_span(u.commit[:12])}")
    counts = dict(u.counts or {})
    from .beanjava import count_label_en
    shown = [(count_label_en(r, k, label), counts[k]) for k, label in UPGRADE_COUNTS_EN if int(counts.get(k) or 0)]
    if shown:
        L.append("- Counts: " + ", ".join(f"{label} {int(v)}" for label, v in shown))
    L.append(_upgrade_then(r))
    L.append("")
    for title, rows in (("Imported XML files", list(u.kept_xml or [])), ("Moved files", list(u.moved or [])),
                        ("Removed files", list(u.removed or []))):
        if rows:
            L += [f"### {title} ({len(rows)})", ""] + _capped(rows, UPGRADE_LIST_MAX, md_span) + [""]
    groups = upgrade_groups(u)
    if groups:
        listed = sum(len(v) for v in groups.values())
        total = max(int(u.items_total or 0), listed)
        tail = "" if total == listed else f", {listed} in this report"
        L += [f"### Upgrade check items ({total}{tail})", "",
              f"Full list: `{UPGRADE_ITEMS_FILE}` in the run directory.", ""]
        for code, title, sentence in UPGRADE_GROUPS_EN:
            items = groups.get(code)
            if not items:
                continue
            tail = kept_group_tail_en(r) if code == "XML_BEANS_KEPT" else ""
            L.append(f"- {md_span(code, 40)} {title} ({len(items)}): {sentence}{tail}")
            for it in items[:UPGRADE_GROUP_MAX]:
                # 옮긴 단계가 지운 파일을 가리키는 항목은 원래 파일이라고 밝힌다. 그 밖의 항목은 그대로다
                shown, gone = bean_java_gone_item(r, it)
                line = item_line(shown, UPGRADE_REASONS_EN, UPGRADE_NAMES_EN, XMLNS_KINDS_EN,
                                 with_code=code == "(other)", sub_indent="    ", fw=str(u.framework or ""))
                if gone:
                    line = bean_java_gone_line(GONE_PLACE_EN.format(path=md_span(gone, 200)), line)
                L.append("  - " + line)
            if len(items) > UPGRADE_GROUP_MAX:
                L.append(f"  - (+{len(items) - UPGRADE_GROUP_MAX} more)")
        L.append("")
    errors = [e for e in (u.errors or []) if str(e).strip()]
    if errors:
        L += [f"### Upgrade errors ({len(errors)})", ""] + _capped(errors, UPGRADE_LIST_MAX, md_text) + [""]
    return L


def adf_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## ADF sizing`` 섹션을 만든다.
    프로필에 ADF 근거(``profile.adf``)가 있을 때만 만들고, 없으면 빈 목록을 반환한다.
    결과 한 줄, 개수 표, 계열별 근거 경로, 참고 파일을 담는다."""
    s = getattr(getattr(r, "profile", None), "adf", None) or getattr(r, "adf", None)
    if s is None or not getattr(s, "families", None):
        return []
    if s.is_adf:
        verdict = tr(lang, "Verdict: **ADF project — conversion is not possible** ({n} evidence families: {fams}). "
                           "ADF 프로젝트라 변환이 불가능합니다.", n=len(s.families), fams=", ".join(s.families))
    else:
        verdict = tr(lang, "Verdict: **ADF traces only** (one evidence family: {fams}) — not rejected; the conversion went on, "
                           "check whether this is an ADF project.", fams=", ".join(s.families))
    L = [f"## {tr(lang, ADF_TITLE)}", "", verdict, "",
         tr(lang, "| Item | Count |"), "|---|---|",
         f"| {tr(lang, 'entities (BC4J) / tables')} | {s.entities} / {s.tables_total} |",
         f"| {tr(lang, 'view objects')} | {s.view_objects} |",
         f"| {tr(lang, 'application modules')} | {s.app_modules} |",
         f"| {tr(lang, 'page definitions (bindings)')} | {s.page_defs} |",
         f"| {tr(lang, 'task flows / views')} | {s.task_flows} / {s.flow_views} |",
         f"| {tr(lang, 'ADF pages (jspx / jsff)')} | {s.pages} |",
         f"| {tr(lang, 'java files / using oracle.adf, oracle.jbo, oracle.binding')} | {s.java_total} / {s.java_adf} |", ""]
    if s.tables:
        more = tr(lang, " … and {n} more", n=s.tables_total - len(s.tables)) if s.tables_total > len(s.tables) else ""
        L += [tr(lang, "Tables: {tables}", tables=", ".join(f"`{t}`" for t in s.tables) + more), ""]
    L += [f"### {tr(lang, 'Evidence')}", ""]
    for fam in s.families:
        paths = (s.evidence or {}).get(fam) or []
        total = (s.evidence_counts or {}).get(fam, len(paths))
        shown = ", ".join(f"`{_cell(p, 120)}`" for p in paths)
        L.append(f"- **{fam}** ({total}): {shown}" + (tr(lang, " … and {n} more", n=total - len(paths)) if total > len(paths) else ""))
    if s.hints:
        L.append("- " + tr(lang, "hints (not evidence): {files}", files=", ".join(f"`{_cell(h, 120)}`" for h in s.hints)))
    L.append("")
    return L


def _span(text: object) -> str:
    """경로를 마크다운 코드 스팬으로 감싼다. 안의 백틱보다 긴 구분자를 쓴다(``sbmig.analyze.struts1.code_span``과 같다)."""
    s = " ".join(str(text if text is not None else "").split())
    longest = run = 0
    for ch in s:
        run = run + 1 if ch == "`" else 0
        longest = max(longest, run)
    fence = "`" * (longest + 1)
    pad = " " if s.startswith("`") or s.endswith("`") else ""
    return f"{fence}{pad}{s}{pad}{fence}"


# 읽지 못한 검사 부분의 이름(sbmig.analyze.struts1.PART_WORDS와 같다)
STRUTS1_PART_WORDS = {"java": "java sources", "jsp": "JSP and tag files", "descriptors": "web.xml and Struts "
                      "configurations", "poms": "pom files", "jars": "jar names", "walk": "files after the first 200,000"}


def struts1_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## Struts 1 sizing`` 섹션을 만든다.
    접수가 Struts 1 근거(``report.struts1``)를 찾았을 때만 만들고, 없으면 빈 목록을 반환한다.
    판정, 설명, 개수 표, 가져오는 라이브러리, 계열마다 예시 파일 다섯 개까지를 담는다.
    판정은 거부한 프로젝트, 설정에 따라 계속한 프로젝트, 흔적 세 가지로 쓴다."""
    s = getattr(r, "struts1", None)
    if s is None or not (getattr(s, "families", None) or getattr(s, "test_files", 0) or getattr(s, "incomplete", None)):
        return []
    labels = {"code": tr(lang, "struts1:code"), "wiring": tr(lang, "struts1:wiring"),
              "build": tr(lang, "struts1:build")} if lang != "en" else {}
    fams = ", ".join(labels.get(f, f) for f in s.families) or "-"
    part_words = {"java": tr(lang, "struts1-part:java"), "jsp": tr(lang, "struts1-part:jsp"),
                  "descriptors": tr(lang, "struts1-part:descriptors"), "poms": tr(lang, "struts1-part:poms"),
                  "jars": tr(lang, "struts1-part:jars"), "walk": tr(lang, "struts1-part:walk")} \
        if lang != "en" else STRUTS1_PART_WORDS
    parts = ", ".join(part_words.get(p, p) for p in (getattr(s, "incomplete", None) or []))
    from sbmig.analyze.struts1 import linked_count
    registered = _struts1_basis(r) == "registration"
    # 서블릿 등록으로 정한 프로젝트는 등록한 서블릿 클래스와 action 매핑 수를 쓴다
    servlet = _span(s.servlets[0].rsplit(": ", 1)[-1]) if registered and s.servlets else ""
    if registered and getattr(s, "policy", "") == "continue":
        verdict = tr(lang, "Verdict: **Struts 1 project** (web.xml registers {servlet}, {n} action mappings; no code of "
                           "the project uses Struts 1) — intake.struts1_policy is continue, so this check did not stop "
                           "the run.", servlet=servlet, n=linked_count(s))
    elif registered:
        verdict = tr(lang, "Verdict: **Struts 1 project — not converted** (web.xml registers {servlet}, {n} action "
                           "mappings; no code of the project uses Struts 1).", servlet=servlet, n=linked_count(s))
    elif s.is_project and getattr(s, "policy", "") == "continue":
        verdict = tr(lang, "Verdict: **Struts 1 project** (evidence: {fams}) — intake.struts1_policy is continue, so "
                           "this check did not stop the run.", fams=fams)
    elif s.is_project:
        verdict = tr(lang, "Verdict: **Struts 1 project — not converted** (evidence: {fams}).", fams=fams)
    elif getattr(s, "incomplete", None):
        verdict = tr(lang, "Verdict: **the Struts 1 check did not finish** (not read: {parts}; evidence found so far: "
                           "{fams}) — no Struts 1 verdict, the run went on.", parts=parts, fams=fams)
    else:
        verdict = tr(lang, "Verdict: **Struts 1 traces only** (evidence: {fams}) — not refused; the conversion went on, "
                           "check whether Struts 1 is still used.", fams=fams)
    if s.is_project:
        why = tr(lang, "Struts 1 is built on javax.servlet only and has no Jakarta release; moving to Spring MVC is a "
                       "rewrite. The numbers below help the owners estimate it.")
    elif getattr(s, "incomplete", None):
        why = tr(lang, "This is what was found before the check stopped. The part listed under \"not read\" could not "
                       "be read, so this check gives no Struts 1 verdict and the run went on.")
    else:
        why = tr(lang, "This is what was found. It does not make a Struts 1 project (no code of the project uses it, or "
                       "nothing wires or brings it), so the run went on.")
    L = [f"## {tr(lang, 'Struts 1 sizing')}", "", verdict, "", why, "",
         tr(lang, "| Item | Count |"), "|---|---|",
         f"| {tr(lang, 'action classes (extending Action)')} | {s.action_classes} |",
         f"| {tr(lang, 'form classes (extending ActionForm)')} | {s.form_classes} |",
         f"| {tr(lang, 'action mappings / form beans in struts-config')} | {s.action_mappings} / {s.form_beans} |",
         f"| {tr(lang, 'struts-config files')} | {s.config_files} |",
         f"| {tr(lang, 'JSP and tag files / using Struts tags')} | {s.jsp_total} / {s.jsp_struts} |",
         f"| {tr(lang, 'java files / using Struts 1')} | {s.java_total} / {s.java_struts} |", ""]
    if s.servlets:
        L += [tr(lang, "Servlet registrations: {items}", items=", ".join(_span(x) for x in s.servlets)), ""]
    # 흔적일 때 등록한 서블릿이 가리키지만 트리에 없는 설정 파일을 알린다
    if not s.is_project and getattr(s, "missing_configs", None):
        L += [tr(lang, "Configuration files the registered Struts 1 servlet names that are not in the tree: {items}",
                 items=", ".join(_span(x) for x in s.missing_configs)), ""]
    if s.artifacts:
        L += [tr(lang, "Brought by the build: {items}", items=", ".join(_span(x) for x in s.artifacts)), ""]
    L += [f"### {tr(lang, 'Evidence')}", ""]
    groups = [(labels.get(f, f), (s.evidence or {}).get(f) or [], (s.evidence_counts or {}).get(f, 0))
              for f in s.families]
    if getattr(s, "test_files", 0):
        groups.append((tr(lang, "test sources (not evidence)"), list(s.test_examples or []), s.test_files))
    for name, paths, total in groups:
        total = max(total, len(paths))
        shown = paths[:5]
        L.append(f"- **{name}** ({total}): " + ", ".join(_span(p) for p in shown)
                 + (tr(lang, " … and {n} more", n=total - len(shown)) if total > len(shown) else ""))
    if getattr(s, "incomplete", None):
        files = list(getattr(s, "unread_files", None) or [])
        total = max(getattr(s, "unread_total", 0) or 0, len(files))
        shown = ", ".join(_span(f) for f in files[:5])
        more = tr(lang, " … and {n} more", n=total - min(len(files), 5)) if total > min(len(files), 5) else ""
        L.append("- " + (tr(lang, "**not read**: {parts}; files: {files}", parts=parts, files=shown + more) if files
                         else tr(lang, "**not read**: {parts}", parts=parts)))
    L.append("")
    return L


def _cell(text: object, limit: int = 160) -> str:
    """markdown 표 칸 값을 만든다.
    공백을 정리하고 ``limit``자로 자른 뒤 ``|``를 이스케이프한다. 빈 값은 ``-``로 쓴다."""
    s = " ".join(str(text if text is not None else "").split())
    if len(s) > limit:
        s = s[: limit - 1] + "…"
    return s.replace("|", "\\|") or "-"


def _dt(d: Optional[datetime]) -> str:
    return d.strftime("%Y-%m-%d %H:%M:%S UTC") if d else "-"


def _duration(r: RunReport, lang: str = "en") -> str:
    if "total" in r.timings_s:
        secs = r.timings_s["total"]
    elif r.finished_at:
        secs = (r.finished_at - r.started_at).total_seconds()
    else:
        return "-"
    m, s = divmod(int(secs), 60)
    return tr(lang, "{m}m {s}s", m=m, s=f"{s:02d}") if m else tr(lang, "{secs}s", secs=f"{secs:.1f}")


def group_by_file(errors: Iterable[BuildError], lang: str = "en") -> "OrderedDict[str, list[BuildError]]":
    """빌드 오류를 파일별로 묶는다. 파일이 없으면 모듈, 그것도 없으면 아티팩트로 묶는다.
    오류 목록이 없는 실행의 대체 표에 쓴다."""
    groups: "OrderedDict[str, list[BuildError]]" = OrderedDict()
    for e in errors:
        key = e.file or (tr(lang, "module {module}", module=e.module) if e.module else
                         (tr(lang, "artifact {coords}", coords=e.artifact.coordinates) if e.artifact
                          else tr(lang, "(no file)")))
        groups.setdefault(key, []).append(e)
    return groups


def _v(v: Optional[str]) -> str:
    return f"`{v}`" if v else "-"


def _in_eol_section(r: Optional[RunReport], f: AdvisoryFinding) -> bool:
    """이 라이브러리가 지원 종료 라이브러리 절에 나오면 True를 반환한다. 권고 표가 그 절을 가리킬지 정할 때도 쓴다.
    마무리 단계의 기록, 남은 흔적, 지운 설정 키 중 하나라도 있으면 나온다. 최종 프로젝트의 흔적 검사를 끝내지 못했을 때도
    나온다. 그 절이 검사를 끝내지 못했다고 알리기 때문이다."""
    return r is not None and (completion_for(r, f) is not None or scan_incomplete(r, f) or bool(rows_left(r, f))
                              or bool(deleted_keys(f)))


def _what_we_did(f: AdvisoryFinding, lang: str = "en", r: Optional[RunReport] = None) -> str:
    """권고 표의 "what we did" 칸 값을 만든다. 보고서가 있으면 지원 종료 라이브러리의 상태(``eol.advisory_state``)로
    일부만 교체했는지, 빌드 뒤에 끝까지 바꾸려 했는지까지 쓴다. 표, 항목, 마무리 절은 같은 상태를 읽는다."""
    state = advisory_state(r, f) if r is not None else ("replaced" if f.outcome == "replaced" else "kept")
    see = _in_eol_section(r, f)
    if state not in ("unconfirmed", "partly", "not-finished", "skipped") and _version_moved_en(f, r):
        # 권고 라이브러리 자신의 버전이 바뀐 경우다. 지웠다거나 교체했다고 쓰지 않는다
        return _kept_what_we_did(f, lang, r)
    if r is not None and state not in ("unconfirmed",) and removed_not_replaced(r, f):
        return tr(lang, "removed during the run; the replacement is not declared in any final pom (see End-of-life "
                        "libraries)") if see else tr(lang, "removed during the run; the replacement is not declared in "
                                                         "any final pom")
    if state == "finished":
        return tr(lang, "replaced during the run; finished after the build (see End-of-life libraries)")
    if state == "unconfirmed":
        return tr(lang, "partly replaced; a try after the build could not be put back, so no build confirmed the "
                        "delivered tree (see End-of-life libraries)")
    if state == "partly":
        return tr(lang, "partly replaced during the run (see End-of-life libraries)") if see \
            else tr(lang, "partly replaced during the run")
    c = completion_for(r, f) if r is not None else None
    if state in ("partly", "not-finished", "skipped") and r is not None and not touched(r, f) \
            and not (c is not None and c.by):
        # 이번 실행이 이 라이브러리를 바꾼 흔적이 없다. 기록이 있다는 것만으로 일부 교체라고 쓰지 않는다
        missing = unavailable_artifact(c)
        if missing:
            return tr(lang, "not replaced: the replacement {ga} is not in the repository sbmig builds from",
                      ga=_cell(missing, 120))
        return tr(lang, "not replaced (see End-of-life libraries)") if see else tr(lang, "not replaced")
    if state == "not-finished" and not no_try(c):
        return tr(lang, "partly replaced; finishing it after the build did not succeed (see End-of-life libraries)")
    if state in ("skipped", "not-finished"):
        return tr(lang, "partly replaced; not finished after the build (see End-of-life libraries)")
    if f.outcome == "replaced":
        return tr(lang, "replaced during the run (see End-of-life libraries)") if see \
            else tr(lang, "replaced during the run")
    return _kept_what_we_did(f, lang, r)


def _outcome_en(o: Outcome, lang: str) -> str:
    """라이브러리 버전이 pom 하나에서 어떻게 되었는지를 표 칸에 넣을 짧은 말로 쓴다.
    모듈마다 결과가 다른 라이브러리를 pom별로 나열할 때 쓴다."""
    if o.state == "changed":
        return tr(lang, "{pom}: {v}", pom=o.pom or "-", v=o.after)
    if o.state == "managed":
        return tr(lang, "{pom}: managed by the parent / BOM", pom=o.pom or "-")
    if o.state == "gone":
        return tr(lang, "{pom}: removed", pom=o.pom or "-")
    return tr(lang, "{pom}: as-is version kept", pom=o.pom or "-")


def _kept_what_we_did(f: AdvisoryFinding, lang: str, r: Optional[RunReport]) -> str:
    """권고 라이브러리의 버전에 대해 이번 실행이 한 일을 "what we did" 칸에 결과물의 버전으로 쓴다.
    바뀌었으면 무엇이 어느 버전으로 바꿨는지, 부모나 BOM이 정하게 되었으면 그렇게, pom마다 다르면 각각 쓴다.
    최종 빌드가 실패했으면 그렇다고 덧붙인다.

    Without a report (or a versions table) the cell keeps its wording. docs/INTERFACES.md "v2.1z-db"."""
    fact = library_version(r, f) if r is not None else None
    built = r is None or report_build_ok(r)
    state = fact.state if fact is not None else "kept"
    who = by_text(fact.by, lang) if fact is not None else ""
    if state == "changed":
        text = (tr(lang, "version changed from {before} to {after} by {who}", before=fact.before or "-",
                   after=fact.after, who=who) if who else
                tr(lang, "version changed from {before} to {after} during the run", before=fact.before or "-",
                   after=fact.after))
    elif state == "managed":
        text = tr(lang, "explicit version {before} removed; the parent / imported BOM decides it now",
                  before=fact.before or "-")
        if fact.after:
            text += tr(lang, " (the build used {v})", v=fact.after)
        if who:
            text += tr(lang, " — by {who}", who=who)
    elif state == "mixed":
        named = [_outcome_en(o, lang) for o in fact.outcomes[:MAX_OUTCOMES_NAMED]]
        more = len(fact.outcomes) - len(named)
        text = tr(lang, "the outcome differs by module (as-is {before}): ", before=fact.before or "-") + "; ".join(named)
        if more:
            text += tr(lang, "; {n} more module(s) differ", n=more)
    elif state == "gone":
        return tr(lang, "removed from the final poms")
    else:
        return (tr(lang, "built with the as-is version pinned") if built
                else tr(lang, "as-is version kept; the final build did not pass"))
    return text if built else text + tr(lang, "; the final build did not pass")


def _version_moved_en(f: AdvisoryFinding, r: Optional[RunReport]) -> bool:
    """다른 라이브러리로 바꾸지 않고 버전만 올리는 권고이고, 결과물에서 그 버전이 달라졌으면 True를 반환한다.
    이때 표는 교체했다고 쓰지 않고 버전이 어떻게 되었는지를 쓴다."""
    if r is None or not same_coordinates(f):
        return False
    fact = library_version(r, f)
    return fact is not None and fact.state in ("changed", "managed", "mixed")


def _why_en(why: str, lang: str) -> str:
    """완료 단계의 사유를 운영자가 읽을 말로 바꾼다. "; "로 이어진 사유는 하나씩 바꿔 잇는다."""
    parts = [p for p in str(why or "").split("; ") if p]
    return "; ".join(_why_one_en(p, lang) for p in parts) if len(parts) > 1 else _why_one_en(str(why or ""), lang)


def _why_one_en(why: str, lang: str) -> str:
    """완료 단계의 사유 하나를 운영자가 읽을 말로 바꾼다. 원래 사유 낱말을 뒤에 붙인다."""
    w = str(why or "")
    if w.startswith("stale-management:"):
        return tr(lang, "removing the unused `<dependencyManagement>` entries was undone ({reason})",
                  reason=_cell(w.partition(":")[2].strip(), 60))
    words = {"disabled": tr(lang, "switched off by the setting completion.enabled"),
             "no-llm": tr(lang, "no LLM available and no stored script"),
             "llm-budget": tr(lang, "the run's LLM allowance (loop.max_llm_calls) was used up"),
             "max-llm-tries": tr(lang, "completion.max_llm_tries is 0"),
             "stopped": tr(lang, "a stop was requested"),
             "time-budget": tr(lang, "the run's time budget ran out"),
             "scan-incomplete": tr(lang, "the leftover scan did not finish"),
             "build-failed": tr(lang, "the build failed after the try"),
             "no-improvement": tr(lang, "no try left fewer leftovers"),
             "apply-failed": tr(lang, "the try's change could not be applied"),
             "ignored-file-changed": tr(lang, "a try changed a file the project's ignore rules hide and it could not "
                                              "be put back"),
             "held-entry-removed": tr(lang, "a try removed a `<dependencyManagement>` entry that had to stay (it still "
                                            "pins a version Maven resolves, or the dependency tree could not be "
                                            "read completely), so it was rolled back")}
    if w in words:
        return f"{words[w]} (`{w}`)"
    if w.startswith("held-management:"):
        ga, _, via = w.partition(":")[2].strip().partition(" via ")
        return tr(lang, "the `<dependencyManagement>` entry {ga} stays: no pom declares it, but it still arrives "
                        "through {via} and pins the version Maven resolves; replace or exclude what brings it",
                  ga=_cell(ga.strip(), 200), via=_cell(via.strip() or "?", 200))
    if w.startswith("unchecked-management:"):
        return tr(lang, "the `<dependencyManagement>` entry {ga} stays: no pom declares it, but the dependency tree "
                        "could not be read completely, so sbmig could not tell whether something still brings the "
                        "library; if nothing does, the entry can be removed by hand",
                  ga=_cell(w.partition(":")[2].strip(), 200))
    if w.startswith("artifact-unavailable"):
        return tr(lang, "nothing was tried: the replacement {ga} is not in the repository sbmig builds from; have it "
                        "added there, then run the migration again", ga=_cell(w.partition(":")[2].strip(), 200))
    if w.startswith("nothing-to-change"):
        return tr(lang, "the LLM found nothing to change: {reason}", reason=_cell(w.partition(":")[2].strip() or "-", 200))
    if w.startswith("error:"):
        return tr(lang, "internal error: {detail}", detail=_cell(w.partition(":")[2].strip(), 200))
    return _cell(w, 200)


def _by_en(by: str, lang: str) -> str:
    """완료 기록의 `by` 값 하나를 운영자가 읽을 말로 만든다. sbmig가 직접 한 일은 설명을 붙인다."""
    if by == "sbmig:stale-management":
        return f"`{by}` " + tr(lang, "(sbmig removed the old library's `<dependencyManagement>` entries that no pom "
                                     "declares and no build resolves any more; no LLM, confirmed by a build)")
    return f"`{_cell(by, 80)}`"


def _leftover_en(x: Any, lang: str) -> str:
    """남은 흔적 한 줄을 만든다. 종류, 무엇, 파일 순이다. 설정 키는 더 이상 읽지 않는 키인지 값을 확인할 키인지 붙인다."""
    kinds = {"dependency": tr(lang, "dependency"), "management": tr(lang, "dependencyManagement entry"),
             "import": tr(lang, "import"), "property": tr(lang, "setting key"), "usage": tr(lang, "usage rule")}
    line = tr(lang, "{kind} `{what}` in `{file}`", kind=kinds.get(x.kind, x.kind), what=_cell(x.what or "?", 200),
              file=_cell(x.file or "?", 200))
    if x.kind == "property":
        line += " " + (tr(lang, "(check the value)") if is_value_check(x) else tr(lang, "(no longer read)"))
        hints = {"management.tracing.export.enabled": tr(lang, "moved from spring.sleuth.enabled: false switches off "
                                                               "exporting and propagating traces only, the tracer "
                                                               "stays on; Spring Boot 4.1 has no key that switches all "
                                                               "tracing off"),
                 "management.tracing.propagation.type": tr(lang, "moved from the Sleuth setting: the new key takes W3C, "
                                                                 "B3 (single header) or B3_MULTI (multiple headers); "
                                                                 "check it matches what the services exchange"),
                 "spring.zipkin.encoding": tr(lang, "not moved: management.tracing.export.zipkin.encoding takes JSON "
                                                    "or PROTO3 only (no THRIFT); move the value if it is one of them, "
                                                    "else choose a format the Zipkin server accepts"),
                 "spring.sleuth.propagation.type": tr(lang, "not moved: management.tracing.propagation.type takes "
                                                            "W3C, B3 (single header) or B3_MULTI (multiple headers); "
                                                            "choose the one the services exchange")}
        if x.what in hints:
            line += f": {hints[x.what]}"
    return line


def _rows_lines(rows: list, lang: str) -> list[str]:
    """남은 라이브러리 흔적을 하위 목록으로 쓴다. ``COMPLETION_ROWS_MAX``를 넘으면 나머지는 개수만 쓴다."""
    out = [f"    - {_leftover_en(x, lang)}" for x in rows[:COMPLETION_ROWS_MAX]]
    if len(rows) > COMPLETION_ROWS_MAX:
        out.append("    - " + tr(lang, "… and {n} more", n=len(rows) - COMPLETION_ROWS_MAX))
    return out


def completion_lines(r: RunReport, lang: str = "en") -> list[str]:
    """지원이 끝난 라이브러리를 어디까지 교체했는지 알리는 절을 운영자용으로 만든다.
    빌드가 통과한 뒤 남은 부분을 마저 교체하려 한 결과와, 파일별로 남은 흔적과 설정 키를 라이브러리마다 쓴다.
    마무리 단계의 기록도, 남은 흔적도, 지운 설정 키도 없으면 빈 목록이고 절이 빠진다.

    One item per library that has a `RunReport.library_completions` row or final-tree rows (`AdvisoryFinding.left`):
    the state the table uses (`eol.advisory_state`; a record that disagrees is named beside it), why, by, tries,
    then what is left to replace by file and the setting keys (report only: sbmig never edits a settings file).
    A scan that did not finish says so and lists nothing."""
    records = {c.library: c for c in getattr(r, "library_completions", None) or []}
    found = {f.advisory_id: f for f in r.advisories or [] if f.advisory_id in EOL_LIBRARIES}
    libs = list(records) + [k for k, f in found.items() if k not in records and _in_eol_section(r, f)]
    if not libs:
        return []
    L = [tr(lang, "### End-of-life libraries: finishing the replacement"), ""]
    if records:
        L += [tr(lang, "After the build passed, sbmig looked for what the recipes left of these libraries and tried to "
                       "finish the replacement. The run's result does not depend on it, except when a try could not "
                       "be put back (state `unconfirmed`)."), ""]
    for lib in libs:
        c, f = records.get(lib), found.get(lib)
        state = advisory_state(r, f) if f is not None else (c.state if c is not None else "-")
        head = tr(lang, "**{library}**: {state}", library=_cell(lib, 60), state=state)
        if c is not None and c.state != state:
            head += tr(lang, " (the record says {state}; the final check of the tree decides)", state=c.state)
        if c is not None:
            if c.why:
                head += tr(lang, " ({why})", why=_why_en(c.why, lang))
            if c.by:
                head += tr(lang, "; by {by}", by=", ".join(_by_en(b, lang) for b in c.by[:5]))
            head += tr(lang, "; LLM tries: {n}", n=c.tries)
        L.append(f"- {head}")
        if f is not None and scan_incomplete(r, f):
            L.append("  - " + tr(lang, "the leftover scan of the final tree did not finish: nothing is said about what "
                                       "is left, and the advisory's whole follow-up is printed"))
            continue
        if c is not None:
            L.append("  - " + tr(lang, "before: {n} item(s)", n=len(c.before)))
        rows = rows_left(r, f) if f is not None else list(c.after if c is not None else [])
        rep, keys = to_replace(rows), settings_rows(rows)
        if rep:
            L.append("  - " + tr(lang, "left after the run:"))
            L += _rows_lines(rep, lang)
        elif c is not None and state in ("finished", "replaced"):
            L.append("  - " + tr(lang, "nothing of the library is left"))
        elif c is not None and state in ("not-finished", "skipped", "unconfirmed"):
            L.append("  - " + tr(lang, "left after the run: the tree is as it was before the tries"))
        if keys:
            L.append("  - " + tr(lang, "setting keys (report only; sbmig does not edit settings files):"))
            L += _rows_lines(keys, lang)
        gone = deleted_keys(f) if f is not None else []
        if gone:
            L.append("  - " + tr(lang, "setting keys the conversion removed (the as-is project had them):"))
            L += [f"    - `{key}`: {en}" for key, en, _ko in gone]
    L.append("")
    return L


def upgraded_location(where: str, lang: str = "en") -> str:
    """인수인계가 업그레이드 표시를 붙인 참조 위치(``handover.mark_upgraded_refs``)를 그 말로 바꾼다.
    표시가 없는 위치는 그대로 반환한다. 여러 위치는 쉼표로 나눠 하나씩 본다."""
    from sbmig.report.handover import BEFORE_UPGRADE, NOW_IN_PROPERTIES
    out = []
    for part in [p.strip() for p in str(where or "").split(", ")]:
        if NOW_IN_PROPERTIES in part:
            f, _, rest = part.partition(NOW_IN_PROPERTIES)
            part = tr(lang, "{file} (before the upgrade; now read from application.properties)", file=f) + rest
        elif BEFORE_UPGRADE in part:
            f, _, rest = part.partition(BEFORE_UPGRADE)
            part = tr(lang, "{file} (before the upgrade)", file=f) + rest
        out.append(part)
    return ", ".join(x for x in out if x)


def properties_lines(h: Any, r: RunReport, lang: str = "en") -> list[str]:
    """인수인계의 "Properties to set before running" 블록을 만든다.
    외부 설정 키 표, 값을 넣는 방법, 플레이스홀더 파일을 담는다."""
    from .handover import PROPERTY_COLUMNS, split_property_row

    L = [f"### {tr(lang, PROPERTIES_TITLE)}", "",
         tr(lang, "The code reads these settings but no packaged resource defines them (the external container "
                  "supplied them before). Set each one before the first start."), ""]
    # 업그레이드한 프레임워크는 설정 폴더의 프레임워크 설정 파일을 스스로 읽는다(docs/FW-UPGRADE.md 2.1절)
    from .handover import BEFORE_UPGRADE, NOW_IN_PROPERTIES, UPGRADE_JNDI_GUIDE, upgraded_property_view
    rows, guide = list(h.properties_to_set or []), list(h.properties_guide or [])
    if upgraded(r):
        # 업그레이드한 실행에는 재구성 사본이 없고, 불러오는 컨텍스트 XML은 업그레이드 절에 있다
        rows, guide = upgraded_property_view(rows, guide, r)
        if not rows:
            return []
    marked = upgraded(r) and any(m in row for row in rows for m in (BEFORE_UPGRADE, NOW_IN_PROPERTIES))
    if upgraded(r):
        L += [tr(lang, "The upgraded framework reads its own properties file from the configuration folder "
                       "(`-DCONFIG_PATH`) at start: a value that file defines needs nothing more; set only the others."),
              ""]
    if marked:
        L += [tr(lang, "A place marked \"before the upgrade\" is in a file the upgrade changed, so its line number is "
                       "left out; where it says the key is now read from `application.properties`, the upgrade moved "
                       "that definition there."), ""]
    L.append("| " + " | ".join(tr(lang, c) for c in PROPERTY_COLUMNS) + " |")
    L.append("|" + "---|" * len(PROPERTY_COLUMNS))
    for row in rows:
        c = list(split_property_row(row))
        if marked:
            c[2] = upgraded_location(c[2], lang)
        L.append(f"| `{_cell(c[0], 120)}` | {_cell(c[1], 40)} | {_cell(c[2], 300)} | {_cell(c[3], 300)} | "
                 f"{_cell(c[4], 120)} |")
    L.append("")
    if guide:
        jndi = tr(lang, "A JNDI DataSource is not found in the embedded Tomcat: the upgrade kept the XML definition "
                        "with the JNDI lookup (see \"Datasource left in the XML\" in the upgrade section); replace it "
                        "with spring.datasource.url / username / password / driver-class-name.")
        L += [tr(lang, "How to supply them:"), ""]
        L += [f"- {_cell(jndi if g == UPGRADE_JNDI_GUIDE else g, 500)}" for g in guide]
        L.append("")
    files = list(getattr(r.properties, "placeholder_files", None) or []) if r.properties is not None else []
    if files:
        L.append(tr(lang, "Packaged placeholders: {files} (grep `__SET_ME__`)",
                    files=", ".join(f"`{f}`" for f in files)))
        L.append("")
    return L


OPERATOR_GUIDE_LINES = 20                    # report.md에 쓰는 확인 항목당 가이드 줄 수. report.json에는 모두 남는다


def _guide_items(guide: str) -> list[str]:
    """운영자 가이드 글을 항목 목록으로 바꾼다. 줄 앞의 ``-``, ``*``, ``•``를 떼고 빈 줄은 뺀다."""
    return [x for x in (re.sub(r"^\s*[-*•]\s+", "", ln).strip() for ln in (guide or "").splitlines()) if x]


def operator_check_lines(r: RunReport, lang: str = "en") -> list[str]:
    """인수인계 맨 위의 "Operator checks (N major upgrades)" 블록을 만든다. 확인할 것이 없으면 빈 목록을 반환한다.
    메이저 업그레이드는 막지 않는다. 그래서 사람이 실행 동작을 꼭 확인해야 한다.
    항목마다 좌표, pom, 케이스, 커밋, 운영자 가이드와 가이드를 쓴 쪽을 담는다.

    One item per major upgrade / library replacement still in the final tree (`report.operator_checks`)."""
    checks = list(getattr(r, "operator_checks", None) or [])
    if not checks:
        return []
    # 최종 빌드가 통과하지 않은 실행에서는 빌드가 통과한다고 쓰지 않는다(result_line.report_build_ok)
    lead = (tr(lang, "The build passes, but these changes cross a major version line or replace a library: check the "
                     "runtime behaviour (configuration, registrations, renamed packages) before you ship.")
            if report_build_ok(r) else
            tr(lang, "These changes cross a major version line or replace a library, and the final build did not "
                     "pass: check them together with the errors below, then the runtime behaviour (configuration, "
                     "registrations, renamed packages) before you ship."))
    L = [tr(lang, "### Operator checks ({n} major upgrades)", n=len(checks)), "", lead, ""]
    for c in checks:
        ch = c.change
        where = [f"`{_cell(ch.path, 160)}` ({ch.section})"]
        if c.case_id:
            where.append(tr(lang, "case `{case}`", case=c.case_id))
        if c.source:
            where.append(tr(lang, "structure review") if c.source == "review" else c.source)
        if c.commit:
            where.append(tr(lang, "commit `{sha}`", sha=c.commit[:7]))
        line = f"- **{_cell(ch.text, 200)}** — " + ", ".join(where)
        if ch.approved:                          # depchanges.apply_table이 라이브러리 표를 근거로 승인한 변경
            src = "jakarta_libraries.yml" if "shipped table" in (ch.note or "") else "libraries.yml"
            line += tr(lang, " — approved ({src})", src=src)
        L.append(line)
        items = _guide_items(c.guide)
        L += [f"  - {_cell(x, 500)}" for x in items[:OPERATOR_GUIDE_LINES]]
        if len(items) > OPERATOR_GUIDE_LINES:
            L.append("  - " + tr(lang, "… {n} more (report.json)", n=len(items) - OPERATOR_GUIDE_LINES))
        if not items:
            L.append("  - " + tr(lang, "(no guide recorded)"))
        L.append("  - " + (tr(lang, "guide source: LLM") if c.guide_source == "llm"
                           else tr(lang, "guide source: sbmig (synthesized)")))
    L.append("")
    return L


POM_SYNTH_LIST_MAX = 50                 # install-file 명령 등 목록마다 보여 줄 개수. report.json에는 모두 남는다


def _code_list(items: Iterable[str], limit: int, lang: str) -> str:
    """``a``, ``b`` … 형태의 목록 문자열을 만든다. 넘치면 "… N more (report.json)"를 붙인다."""
    items = list(items)
    out = ", ".join(f"`{_cell(x, 200)}`" for x in items[:limit]) or "-"
    if len(items) > limit:
        out += " " + tr(lang, "… {n} more (report.json)", n=len(items) - limit)
    return out


def pom_synthesis_lines(r: RunReport, lang: str = "en", cfg: Any = None) -> list[str]:
    """인수인계의 "Ant project: pom.xml synthesized" 블록을 만든다. 합성하지 않은 실행은 빈 목록을 반환한다.
    좌표, 패키징, 디렉토리 구성, 출처별 jar 수, 빠진 jar, 옮기지 못한 build.xml 단계를 담는다.
    좌표를 모르는 jar마다 ``mvn install:install-file`` 명령을 넣는다.
    system scope jar는 WAR에 들어가지 않아서 실행 시 실패한다. 그래서 Nexus에 설치하라고 안내한다."""
    ps = getattr(r, "pom_synthesis", None)
    if ps is None or not getattr(ps, "ok", False):
        return []
    gav = ":".join(x for x in (ps.group_id, ps.artifact_id, ps.version) if x) or "-"
    n = pom_synthesis_counts(ps)
    L = [tr(lang, "### Ant project: pom.xml synthesized"), "",
         tr(lang, "The project had an Ant `{build}` and no pom.xml: sbmig wrote `{pom}` at intake from build.xml and "
                  "the directories (commit `intake: pom.xml synthesized from build.xml`); build.xml itself is left as "
                  "it was.", build=ps.build_file, pom=ps.pom_path), "",
         tr(lang, "- pom: `{gav}` ({packaging}), Java {java}, encoding {enc}", gav=gav, packaging=ps.packaging,
            java=ps.java_source or "-", enc=ps.encoding or "-"),
         tr(lang, "- layout: sources {src}, web root {web}, resources {res}, lib {lib}",
            src=_code_list(ps.source_dirs, 10, lang), web=f"`{ps.web_root}`" if ps.web_root else "-",
            res=_code_list(ps.resource_dirs, 10, lang), lib=_code_list(ps.lib_dirs, 10, lang)),
         tr(lang, "- jars: {n} — {a} pom.properties, {b} name table, {c} repository lookup, {d} unknown",
            n=n["jars"], a=n["pom_properties"], b=n["name_table"], c=n["sha1_lookup"], d=n["unknown"]), ""]
    cmds = unknown_jar_commands(ps, cfg)
    if cmds:
        if unknown_jars_system(ps, cfg):
            if report_build_ok(r):
                L.append(tr(lang, "**{n} jar(s) without Maven coordinates** — declared with `system` scope "
                                  "(`<systemPath>`): the build passes, but system-scope jars are not packaged into the "
                                  "WAR / boot jar, so the application fails at runtime until each one is installed "
                                  "into Nexus and its pom entry is replaced by a normal dependency (drop "
                                  "`<scope>system</scope>` and `<systemPath>`):", n=len(cmds)))
            else:
                # 최종 빌드가 통과하지 않은 실행에서는 빌드가 통과한다고 쓰지 않는다
                L.append(tr(lang, "**{n} jar(s) without Maven coordinates** — declared with `system` scope "
                                  "(`<systemPath>`): system-scope jars are not packaged into the WAR / boot jar, so "
                                  "the application fails at runtime until each one is installed into Nexus and its "
                                  "pom entry is replaced by a normal dependency (drop `<scope>system</scope>` and "
                                  "`<systemPath>`):", n=len(cmds)))
        else:
            L.append(tr(lang, "**{n} jar(s) without Maven coordinates** — not declared (`intake.unknown_jar: skip`): "
                              "the build shows which ones the code needs; install each into Nexus and add it to the "
                              "pom as a dependency:", n=len(cmds)))
        L += ["", "```", *cmds[:POM_SYNTH_LIST_MAX], "```"]
        if len(cmds) > POM_SYNTH_LIST_MAX:
            L.append(tr(lang, "… {n} more (report.json)", n=len(cmds) - POM_SYNTH_LIST_MAX))
        L += [tr(lang, "(`-Dfile` paths are those of the as-is tree; publishing to Nexus is `mvn deploy:deploy-file` "
                       "with the same coordinates plus `-Durl` / `-DrepositoryId`.)"), ""]
    if ps.dropped_jars:
        L += [tr(lang, "Left out (no coordinates and no source imports their packages): {jars} — add one back if the "
                       "build or the runtime needs it.", jars=_code_list(ps.dropped_jars, POM_SYNTH_LIST_MAX, lang)),
              ""]
    if ps.build_xml_notes:
        L += [tr(lang, "build.xml steps not translated to Maven — check whether the build still needs them:")]
        L += [f"- {_cell(x, 300)}" for x in ps.build_xml_notes[:POM_SYNTH_LIST_MAX]]
        if len(ps.build_xml_notes) > POM_SYNTH_LIST_MAX:
            L.append("- " + tr(lang, "… {n} more (report.json)", n=len(ps.build_xml_notes) - POM_SYNTH_LIST_MAX))
        L.append("")
    if ps.warnings:
        L += [tr(lang, "Synthesis warnings:")]
        L += [f"- {_cell(x, 300)}" for x in ps.warnings[:POM_SYNTH_LIST_MAX]]
        L.append("")
    return L


def pom_synthesis_changed_lines(r: RunReport, lang: str = "en") -> list[str]:
    """Ant 프로젝트의 build.xml로 pom.xml을 만들어 냈다는 한 줄을 "What we changed" 절에 넣는다.
    lib 폴더의 jar 좌표를 어떤 방법으로 몇 개씩 알아냈는지도 쓴다. pom을 만들지 않았거나 만들지 못한 실행이면 빈 목록이다."""
    ps = getattr(r, "pom_synthesis", None)
    if ps is None or not getattr(ps, "ok", False):
        return []
    n = pom_synthesis_counts(ps)
    return [tr(lang, "pom.xml synthesized from build.xml ({n} jars: {a} pom.properties, {b} table, {c} lookup, "
                     "{d} unknown)", n=n["jars"], a=n["pom_properties"], b=n["name_table"], c=n["sha1_lookup"],
               d=n["unknown"]), ""]


def _same_version(before: Optional[str], after: Optional[str]) -> bool:
    """이전 값과 이후 값이 같은 버전인지 확인한다. 둘 중 하나라도 없으면 다른 것으로 본다."""
    return bool(before) and bool(after) and str(before).strip() == str(after).strip()


def _same_change(c: Any) -> bool:
    """버전 변경 표의 한 줄이 실제로는 바뀌지 않은 줄인지 확인한다."""
    return _same_version(c.before, c.after) and c.before_source == c.after_source


def tidy_removed_keys(r: Any) -> set[tuple[str, str]]:
    """빌드 뒤 버전 정리가 결과에서 실제로 지운 의존성 버전 표기를 (pom, g:a)로 반환한다. 프로퍼티는 넣지 않는다."""
    t = getattr(r, "version_tidy", None)
    if t is None or t.state not in ("applied", "partial"):
        return set()
    return {(x.pom, x.key) for x in t.removed or [] if x.kind != "property"}


def tidied_change(c: Any, tidied: set[tuple[str, str]]) -> bool:
    """빌드가 통과한 뒤의 버전 정리 때문에 버전 표기가 없어지고 부모 pom이 정하게 된 의존성이면 True를 반환한다.
    두 보고서의 버전 변경 표가 이유 칸에 버전 정리라고 쓸지 정할 때 확인한다."""
    return (c.kind == "dependency" and c.after_source == "managed" and not c.after
            and (c.pom, c.key) in tidied)


def _versions_replaced_lines(h: Any, tops: list[tuple[str, Optional[str], Optional[str]]], changes: list[Any],
                             lang: str, tidied: Optional[set[tuple[str, str]]] = None) -> list[str]:
    """인수인계의 ``### Versions replaced`` 절을 만든다.
    parent, java, boot 줄과 변경 표를 담는다. 이전과 이후가 같은 줄은 호출하는 쪽에서 미리 뺀다.
    빌드 뒤 버전 정리가 지운 줄(``tidied``)은 이유 칸에 그 정리를 쓴다."""
    tidied = tidied or set()
    L = [tr(lang, "### Versions replaced"), ""]
    for label, b, a in tops:
        if label == "parent":
            L.append(tr(lang, "- parent: {before} → {after}", before=_v(b), after=_v(a)))
        elif label == "java":
            L.append(tr(lang, "- java: {before} → {after}", before=_v(b), after=_v(a)))
        else:
            L.append(tr(lang, "- spring boot: {before} → {after}", before=_v(b), after=_v(a)))
    L.append("")
    if changes:
        L += [tr(lang, "| what | before | after | why |"), "|---|---|---|---|"]
        managed = tr(lang, "managed")
        for c in changes:
            warn = "⚠ " if c.carried_over or c.boot_bom_pin else ""
            before = c.before or (managed if c.before_source == "managed" else "-")
            if c.before_source == "managed" and c.before:
                before += tr(lang, " (managed)")
            after = c.after or (managed if c.after_source == "managed" else "-")
            why = (tr(lang, "version tidy after the final build") if tidied_change(c, tidied)
                   else tr_reason(lang, c.reason))
            L.append(f"| {warn}{_kind_label(c.kind, lang)} `{_cell(c.key, 120)}` | {_cell(before, 120)} | {_cell(after, 80)} | "
                     f"{_cell(why, 80)} |")
        L.append("")
        if h.carried_over:
            if len(h.carried_over) == 1:
                L.append(tr(lang, "⚠ 1 dependency pinned at the as-is version: the new parent / Boot BOM no "
                                  "longer manages it."))
            else:
                L.append(tr(lang, "⚠ {n} dependencies pinned at the as-is version: the new parent / Boot BOM "
                                  "no longer manages them.", n=len(h.carried_over)))
            L.append("")
    if h.added:
        L.append(tr(lang, "Added: {items}", items=", ".join(f"`{x}`" for x in h.added)))
        L.append("")
    if h.removed:
        L.append(tr(lang, "Removed: {items}", items=", ".join(f"`{x}`" for x in h.removed)))
        L.append("")
    if not changes and not h.added and not h.removed:
        L.append(tr(lang, "No dependency versions changed."))
        L.append("")
    return L


def _pom_correction(e: Any) -> bool:
    """오류 목록의 항목이 빌드 오류가 아니라 sbmig가 고친 pom인지 확인한다.
    상태가 pom-verify이거나 다음 빌드로 확인되어 resolved인 항목이다."""
    if getattr(e, "case_id", "") or getattr(e, "l2", "") or getattr(e, "raw", ""):
        return False
    return getattr(e, "seen", "") in ("transform", "restructure") and getattr(e, "status", "") in ("pom-verify", "resolved")


def _kind_label(kind: str, lang: str) -> str:
    """버전 변경 표의 종류(parent, dependency, bom, plugin, property)를 보고서 언어로 바꾼다."""
    # tr의 원문은 리터럴로 쓴다. tests/report/test_report_i18n.py가 번역 표와 대조하기 때문이다
    labels = {"parent": tr(lang, "parent"), "dependency": tr(lang, "dependency"), "bom": tr(lang, "bom"),
              "plugin": tr(lang, "plugin"), "property": tr(lang, "property")}
    return labels.get(kind, kind)


def pom_correction_lines(r: RunReport, lang: str = "en") -> list[str]:
    """인수인계에 넣을 sbmig의 pom 정정 목록을 만든다. 프레임워크 프로젝트만 만들고, 없으면 빈 목록을 반환한다.
    변환 단계에서 sbmig가 직접 고친 pom 항목(as-is provided scope 복원, 소스 인코딩 기록)이다.
    전체 이관에서는 재구성의 정정이 오류 목록에 남는다. 그래서 여기서 만들지 않는다."""
    if run_scope(r) is None:
        return []
    fixes = [e for e in entries_of(r) if _pom_correction(e)]
    if not fixes:
        return []
    L = [tr(lang, "### pom corrections by sbmig"), "",
         tr(lang, "sbmig changed these poms itself in the transform step."),
         ""]
    for e in fixes:
        state = tr(lang, "verified") if e.status == "resolved" else tr(lang, "not verified yet")
        L.append(f"- `{_cell(e.file or 'pom.xml', 200)}`: {_cell(tr_line(lang, e.message), 300)} ({state})")
    L.append("")
    return L


def handover_lines(r: RunReport, lang: str = "en", cfg: Any = None) -> list[str]:
    """report.md의 첫 섹션인 인수인계를 만든다.
    운영자 확인, pom 합성, 교체된 버전, pom 정정, 주의 라이브러리, merge 충돌, 외부 설정, 할 일 목록 순이다.
    데이터 줄은 영어로 저장되어 있다. 그래서 ``tr_line``으로 번역한다.

    `cfg` gives the `intake.*` policy of the install-file lines."""
    lang = normalize(lang)
    L = [f"## {tr(lang, HANDOVER_TITLE)}", ""]
    L += operator_check_lines(r, lang)
    L += pom_synthesis_lines(r, lang, cfg)
    h = r.handover
    findings = list(r.advisories or [])
    has_versions = h is not None and bool(h.changes or h.added or h.removed or h.parent_before or h.parent_after)
    if not findings and not has_versions and not (h and (h.from_here or h.merge_conflicts or h.properties_to_set)):
        L.append(tr(lang, "No version changes and no library advisories recorded for this run.")
                 + (f" ({'; '.join(tr_line(lang, n) for n in h.notes)})" if h and h.notes else ""))
        L.append("")
        return L + pom_correction_lines(r, lang)
    if h is not None:
        # 이전과 이후가 같은 줄은 교체가 아니므로 뺀다(부모 pom을 그대로 두는 프레임워크 프로젝트 등)
        tops = [(label, b, a) for label, b, a in (("parent", h.parent_before, h.parent_after),
                                                   ("java", h.java_before, h.java_after),
                                                   ("spring boot", h.spring_boot_before, h.spring_boot_after))
                if (b or a) and not _same_version(b, a)]
        changes = [c for c in h.changes if not _same_change(c)]
        dropped = len(tops) < sum(1 for b, a in ((h.parent_before, h.parent_after), (h.java_before, h.java_after),
                                                 (h.spring_boot_before, h.spring_boot_after)) if b or a) \
            or len(changes) < len(h.changes)
        if not (dropped and not tops and not changes and not h.added and not h.removed):
            L += _versions_replaced_lines(h, tops, changes, lang, tidy_removed_keys(r))
        for n in h.notes:
            L.append(tr(lang, "_note: {note}_", note=_cell(tr_line(lang, n), 300)))
        if h.notes:
            L.append("")
    L += pom_correction_lines(r, lang)
    if findings:
        L += [tr(lang, "### Libraries needing your attention"), ""]
        L += [tr(lang, "| library | as-is | status | what we did | outcome | what you do next | docs |"),
              "|---|---|---|---|---|---|---|"]
        outcomes = {"replaced": tr(lang, "✅ replaced"), "still-present": tr(lang, "⚠ still present")}
        for f in findings:
            nxt = f.followup or f.summary
            u = f.usage                             # 사용 방식을 읽은 권고는 그 문장을 앞에 둔다
            if u is not None and u.text:
                nxt = f"{u.text} {nxt}".strip() if u.follow_shown else u.text
            if f.replacement and (u is None or u.case != "declared"):
                # 이번 실행이 적용한 버전이 있으면 권고 문장의 버전 대신 그 버전을 보여 준다
                applied = run_version(r, f)
                rep_v = (f.replacement_version or "") if not applied else \
                    replacement_with_run_version(f.replacement_version or "", f, applied)
                rep = replacement_with_run_version(f.replacement, f, applied)
                nxt = (nxt + " " if nxt else "") + f"→ `{rep}`" + (f" {rep_v}" if rep_v else "")
            docs = ", ".join(f"[{i}]({d})" for i, d in enumerate(f.docs[:3], 1)) or "-"
            outcome = outcomes.get(f.outcome, f.outcome)
            L.append(f"| **{_cell(f.library, 60)}** | {_cell(f.detected_version or '-', 40)} | {f.status} | "
                     f"{_cell(_what_we_did(f, lang, r), 300)} | {outcome} | {_cell(nxt, 400 if u is None else USAGE_TEXT_MAX)} | {docs} |")
        L.append("")
        L += completion_lines(r, lang)
    if h is not None and h.merge_conflicts:
        L += [tr(lang, "**Merge conflicts** (multi-module merge: first module in `<modules>` order wins)"), ""]
        L += [f"- {_cell(tr_line(lang, x), 500)}" for x in h.merge_conflicts]
        L.append("")
    if h is not None and h.properties_to_set:
        L += properties_lines(h, r, lang)
    L += [tr(lang, "### From here on, your team"), ""]
    items = h.from_here if h is not None else [f"{f.title}: {f.followup}".rstrip(": ") for f in findings
                                               if f.outcome != "replaced"]
    if h is None and r.operator_checks:
        from .handover import operator_checks_item
        items = [operator_checks_item(len(r.operator_checks)), *items]
    if items:
        # HTTP 차단 줄은 짧게 자르지 않는다. 운영자가 settings 경로 두 개를 보고 다시 입력한다
        # 사용 방식 기록이 있는 권고 줄은 할 일과 의심 문장이 잘리지 않게 길게 둔다
        heads = tuple(f"{f.title}: " for f in findings if f.usage is not None)

        from .handover import javax_jar_lines
        from .removed_jars import CLEANUP_PREFIX, LINE_MAX, MOVED_CLAUSE
        jar_lines = {x for group in javax_jar_lines(r) for x in group}

        def cap(x: str) -> int:
            if x.startswith(HTTP_BLOCKED_PREFIX):
                return 1000
            if x in jar_lines:                    # 경로와 할 일이 잘리지 않게 한다
                return 1000
            if x.startswith(CLEANUP_PREFIX) or MOVED_CLAUSE in x:     # 파일 이름이나 끝의 수가 잘리지 않게 한다
                return LINE_MAX
            return USAGE_TEXT_MAX if heads and x.startswith(heads) else 500
        L += [f"{i}. {_cell(tr_line(lang, x), cap(x))}" for i, x in enumerate(items, 1)]
    else:
        L.append(tr(lang, "Nothing beyond the usual review — the migrated project builds with the versions above."))
    L.append("")
    return L


# ---- 빌드 뒤 버전 정리
COMPLETION_ROWS_MAX = 30                     # 완료 기록마다 보여 줄 남은 흔적 수. 전체는 report.json에 있다
VERSION_TIDY_ROWS_MAX = 60                   # 표의 최대 줄 수. 전체 목록은 report.json의 version_tidy에 있다


def tidy_why_code(why: object) -> str:
    """버전 정리 기록의 ``why``에서 앞의 코드만 떼어 반환한다. ``error: …``의 설명은 버린다."""
    return str(why or "").split(":", 1)[0].strip()


def _tidy_why(why: str, lang: str) -> str:
    """버전 정리의 ``why`` 코드를 보고서 언어의 짧은 말로 바꾼다. 모르는 코드는 그대로 보여 준다."""
    code, _, detail = str(why or "").partition(":")
    code = code.strip()
    words = {"no-capture": tr(lang, "the managed versions could not be read (no effective-pom capture)"),
             "time-budget": tr(lang, "the time budget was used up"),
             "stopped": tr(lang, "a stop was requested"),
             "build-failed": tr(lang, "the rebuild failed"),
             "error": tr(lang, "an unexpected error")}
    text = words.get(code, md_span(why, 200))
    if code in words and detail.strip():
        text += f" ({md_span(detail.strip(), 200)})"
    return text


def version_tidy_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## Version tidy``를 만든다. 빌드가 성공한 뒤 부모 pom이 관리하는 버전 표기를 지운 결과다.
    기록이 없으면 빈 목록을 반환한다.

    One section for the operator: state, mode, extra builds, commit, and every row (removed / put back).
    Contract: docs/INTERFACES.md "v2.1z-cq"."""
    t = getattr(r, "version_tidy", None)
    if t is None:
        return []
    lang = normalize(lang)
    state = str(t.state or "")
    L = [tr(lang, "## Version tidy"), ""]
    L.append(tr(lang, "Explicit versions the parent chain manages, tidied after the final build passed: state "
                      "{state}, mode {mode}, {n} extra build(s){commit}.", state=md_span(state, 40),
                mode=md_span(t.mode, 20), n=int(t.builds or 0),
                commit=(tr(lang, ", last tidy commit {sha}", sha=md_span(t.commit[:12], 20)) if t.commit else "")))
    L.append("")
    why = _tidy_why(t.why, lang) if t.why else ""
    if state == "applied":
        L.append(tr(lang, "Every planned version was removed and the rebuild passed."))
    elif state == "partial" and any(x.relation == "older" for x in t.kept):
        L.append(tr(lang, "The rebuild failed with every planned version removed and again with the newer and not "
                          "comparable ones put back; the older ones were put back too and the build passed without "
                          "the others."))
    elif state == "partial":
        L.append(tr(lang, "The rebuild failed with every planned version removed; the versions that were newer than "
                          "the managed ones (or not comparable) were put back and the build passed without the "
                          "others."))
    elif state == "reverted":
        L.append(tr(lang, "Everything was put back ({why}); the delivered poms are those of the last passed build.",
                    why=why or "-"))
    elif state == "unconfirmed":
        L.append(tr(lang, "A tidy build failed and the poms could not be put back: the delivered poms were not "
                          "confirmed by any build, so the run is not a success (flag `version-tidy-unconfirmed`). "
                          "Build the result and check it before use.{why}",
                    why=(f" ({why})" if why else "")))
    elif state == "nothing":
        L.append(tr(lang, "Nothing to remove: no explicit version the parent chain manages was left."))
    else:
        L.append(tr(lang, "Not tidied ({why}); the delivered poms are those of the last passed build.",
                    why=why or md_span(state, 40)))
    L.append("")
    rows = [(x, tr(lang, "removed")) for x in t.removed] + [(x, tr(lang, "put back")) for x in t.kept]
    h = getattr(r, "handover", None)
    if rows and h is not None and any(not _same_change(c) for c in h.changes if c.kind != "parent"):
        L += [tr(lang, "\"written\" is the version in the pom when the final build passed; the \"before\" column of "
                       "\"Versions replaced\" shows the as-is version, so the two can differ."), ""]
    if rows:
        kinds = {"dependency": tr(lang, "dependency"), "management": tr(lang, "dependencyManagement entry"),
                 "property": tr(lang, "property")}
        L += [tr(lang, "| pom | what | written | managed | relation | result |"), "|---|---|---|---|---|---|"]
        for x, what in rows[:VERSION_TIDY_ROWS_MAX]:
            L.append(f"| `{_cell(x.pom or '-', 200)}` | {kinds.get(x.kind, _cell(x.kind, 40))} `{_cell(x.key, 160)}` | "
                     f"{_cell(x.version or '-', 60)} | {_cell(x.managed or '-', 60)} | "
                     f"{_cell(x.relation or '-', 20)} | {what} |")
        L.append("")
        if len(rows) > VERSION_TIDY_ROWS_MAX:
            L += [tr(lang, "{n} more row(s) in `report.json` (`version_tidy`).", n=len(rows) - VERSION_TIDY_ROWS_MAX),
                  ""]
    measured = getattr(t, "measured", "")
    if measured == "planned":
        L += [tr(lang, "The managed versions of the removed rows are the planned ones: they were not read back from "
                       "Maven after the tidy."), ""]
    elif measured == "measured" and int(getattr(t, "corrected", 0) or 0):
        L += [tr(lang, "The managed versions of the removed rows were read back from Maven after the tidy; {n} row(s) "
                       "differed from the plan and show the measured value.", n=int(t.corrected)), ""]
    return L


# ---- 변환 전 산출물과 결과 산출물의 비교
PACKAGING_ROWS_MAX = 60                      # 빠진 항목 표의 최대 줄 수. 기록의 목록은 report.json의 packaging에 있다


def normalization_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## Layout normalisation``을 만든다. 모듈 밖 폴더의 파일을 모듈로 옮긴 실행에만 있다.
    pom에서 지운 실행마다 작업을 빠짐없이 적는다. 인수인계 줄은 길이 때문에 줄인 목록이다.

    Built from `RunReport.layout_normalization` (state `normalized`); undone and refused runs are told by their
    hand-over line only. Contract: docs/INTERFACES.md "v2.1z-da"."""
    rec = getattr(r, "layout_normalization", None)
    if rec is None or getattr(rec, "state", "") != "normalized":
        return []
    from sbmig.restructure.normalize import (FED_ELSEWHERE, SOURCE_COPIES, SYSTEM_PATHS, UNCOMPILED, cs,
                                             uncompiled_text)
    from .i18n import uncompiled_text_ko
    ko = normalize(lang) == "ko"
    total = sum(int(v.get("asis", 0)) for v in (rec.proof or {}).values())
    tops = ", ".join(f"{cs(x)}" for x in rec.tops or [])
    pom = rec.pom or f"{rec.module}/pom.xml"
    # 원래 빌드가 컴파일하지 못한 실행은 클래스를 비교하지 않았다. 소개 문단도 그렇게 쓴다
    uncompiled = any(isinstance(x, dict) and str(x.get("kind") or "") == UNCOMPILED for x in rec.removals or [])
    differs = dict(getattr(rec, "difference_counts", None) or {})
    same = sum(int(v.get("found", 0)) for v in (rec.proof or {}).values())
    if ko:
        from .i18n import norm_did_ko, norm_task_ko
        L = ["## 모듈 밖 폴더 정리", "",
             f"{cs(rec.module)} 모듈은 올린 프로젝트의 모듈 밖 폴더({tops})에서 파일을 가져와 산출물을 만들고 있었습니다. "
             f"이관 전에 파일 {len(rec.moved)}개를 모듈의 표준 폴더로 가져왔고, 그 구조로 원래 산출물을 다시 만들어 항목 "
             f"{total}개가 같음을 확인했습니다"
             + ("(새로 들어간 파일은 없습니다)." if uncompiled else "(클래스는 내용까지 비교했고, 새로 들어간 파일은 없습니다)."),
             "",
             f"올린 프로젝트의 {cs(pom)}에서 지운 것:", ""]
    else:
        L = ["## Layout normalisation", "",
             f"{cs(rec.module)} built its artifact from folders of the upload outside the module ({tops}). Before the "
             f"migration {len(rec.moved)} file(s) were taken into the module's standard folders, and the original "
             f"artifact rebuilt from that layout held the same {total} entries "
             + ("(nothing added)." if uncompiled else "(classes compared by their bytes, nothing added)."), "",
             f"Removed from the upload's {cs(pom)}:", ""]
    if differs:
        # 다른 항목이 있는데 옮긴 채로 둔 실행은 소개 문단을 바꾸고 다른 항목을 바로 뒤에 적는다
        more = sum(differs.values()) - len(rec.differences)
        if ko:
            from .i18n import norm_difference_ko
            L[2] = (f"{cs(rec.module)} 모듈은 올린 프로젝트의 모듈 밖 폴더({tops})에서 파일을 가져와 산출물을 만들고 있었습니다. "
                    f"이관 전에 파일 {len(rec.moved)}개를 모듈의 표준 폴더로 가져왔고, 그 구조로 원래 산출물을 다시 만들어 "
                    f"비교하니 항목 {total}개 중 {same}개가 같았습니다.")
            L[4:4] = ["원래 산출물과 다른 항목(결과에 이 파일들이 맞게 들어 있는지 확인해 주세요):", ""] + [
                f"- {norm_difference_ko(d)}" for d in rec.differences] + ([f"- 그 밖에 {more}개"] if more > 0 else []) + [""]
        else:
            L[2] = (f"{cs(rec.module)} built its artifact from folders of the upload outside the module ({tops}). Before "
                    f"the migration {len(rec.moved)} file(s) were taken into the module's standard folders, and the "
                    f"original artifact rebuilt from that layout held the same {same} of {total} entries.")
            L[4:4] = ["Entries that differ from the original artifact (check these files in the result):", ""] + [
                f"- {d}" for d in rec.differences] + ([f"- {more} more"] if more > 0 else []) + [""]
    for rm in rec.removals or []:
        if isinstance(rm, dict) and str(rm.get("kind") or "") == UNCOMPILED:
            # 원래 빌드가 컴파일하지 못한 실행은 소개 문단 바로 뒤에 그 사실을 한 문단으로 쓴다
            L[4:4] = [uncompiled_text_ko(rm) if ko else uncompiled_text(rm), ""]
            break
    froms: dict[str, int] = {}
    for m in rec.moved or []:
        froms[str(m.get("source_root") or "")] = froms.get(str(m.get("source_root") or ""), 0) + 1
    if froms:
        at = len(L) - 2
        L[at:at] = (["올린 프로젝트에서 가져온 파일의 원래 폴더:" if ko else "Where the files came from in the upload:", ""]
                    + [f"- {cs(p)}: {n}{'개' if ko else ''}" for p, n in sorted(froms.items())] + [""])
    places = dict(getattr(rec, "result_places", None) or {})
    if places:
        head = "결과에서 옮긴 파일이 있는 폴더:" if ko else "Where the moved files are in the result:"
        at = len(L) - 2
        L[at:at] = [head, ""] + [f"- {cs(p)}: {n}{'개' if ko else ''}" for p, n in sorted(places.items())] + [""]
    later: list[dict[str, Any]] = []          # pom에서 지운 것이 아닌 기록(소스 사본, 다른 모듈 폴더에 넣던 파일)
    for rm in rec.removals or []:
        label = str(rm.get("label") or rm.get("what") or "")
        kind = str(rm.get("kind") or "")
        if kind in (UNCOMPILED, SYSTEM_PATHS):
            continue                          # 소개 문단이나 인수인계 줄에 이미 썼다
        if kind in (SOURCE_COPIES, FED_ELSEWHERE):
            later.append(rm)
            continue
        if kind == "property":
            names = ", ".join(rm.get("gone") or [])
            L.append(f"- {'지운 설정만 쓰던 속성' if ko else 'properties only the removed parts used'}: {names}")
            continue
        if kind == "plugin":
            m = re.match(r"^the (`[^`]+`) entry, empty now$", label)
            L.append(f"- 비게 된 플러그인 항목({m.group(1)})" if ko and m else f"- {label}")
            continue
        L.append(f"- {_ko_label(label) if ko else label}")
        if kind == "switch":
            L.append(f"  - {'Maven 기본 컴파일을 끄던 설정입니다' if ko else 'it had switched the standard compile step off'}")
        if kind == "switch-resources":
            L.append("  - " + ("Maven 기본 리소스 복사(`src/main/resources`)를 끄던 설정입니다" if ko else
                               "it had switched the standard copy of `src/main/resources` off"))
        is_ant = "maven-antrun-plugin" in label
        for x in rm.get("taken") or []:
            if is_ant:
                L.append(f"  - {'이제 Maven 표준 빌드가 모듈의 표준 폴더에서 하는 일' if ko else 'now done by the standard build from the module standard folders'}: "
                         f"{norm_task_ko(x) if ko else x}")
            else:
                L.append(f"  - {'하던 일' if ko else 'what it did'}: {norm_did_ko(x) if ko else x}")
        for x in rm.get("gone") or []:
            L.append(f"  - {'더는 실행하지 않는 작업' if ko else 'no longer run'}: {norm_task_ko(x) if ko else x}")
        # 플러그인 수준에 쓴 값이 기록에 있으면 이름 뒤에 그 값을 붙인다(속성 참조가 아니라 풀린 값이다)
        vals = dict(rm.get("values") or {}) if isinstance(rm.get("values"), dict) else {}

        def _named(cs_: list[Any]) -> str:
            return ", ".join(f"`<{c}>`" + (f" (`{vals[c]}`)" if vals.get(c) else "") for c in cs_)
        if rm.get("carried"):
            names = _named(list(rm.get("carried") or []))
            L.append(f"  - {'컴파일러 플러그인 설정으로 옮긴 설정' if ko else 'settings carried to the compiler plugin own configuration'}: {names}")
        if rm.get("overridden"):
            names = _named(list(rm.get("overridden") or []))
            L.append(f"  - {'이 실행의 값으로 바꾼 컴파일러 플러그인 설정' if ko else 'compiler plugin settings that now hold this execution values'}: {names}")
        if rm.get("dropped"):
            names = ", ".join(f"`<{c}>`" for c in rm.get("dropped") or [])
            L.append(f"  - {'옮기지 않고 버린 파일 거르기 설정(그 실행이 컴파일하던 폴더에만 걸렸고, 빼던 파일은 원래 자리에 있습니다)' if ko else 'file filters dropped, not carried (they only applied to the folders it compiled; the files they left out stay where they are)'}: {names}")
    L.append("")
    for rm in later:
        if str(rm.get("kind") or "") == SOURCE_COPIES:
            files = list(rm.get("files") or [])
            n = int(rm.get("count") or len(files))
            shown = ", ".join(f"{cs(f)}" for f in files)
            more = n - len(files)
            tail = (f" 외 {more}개" if ko else f" (+{more} more)") if more > 0 else ""
            L += [(f"옮기지 않은 소스 사본: 원래 산출물이 컴파일한 클래스 옆에 함께 넣던 `.java` 파일 {n}개: {shown}{tail}" if ko
                   else f"Source copies not carried: {n} `.java` file(s) the as-is artifact held beside the classes "
                        f"compiled from them: {shown}{tail}"), ""]
        else:
            # 다른 모듈이 묶는 폴더에 넣던 파일은 기록의 항목을 빠짐없이 하나씩 쓴다(인수인계 줄은 줄인 목록이다)
            entries = [e for e in (rm.get("entries") or []) if isinstance(e, dict)]
            n = int(rm.get("count") or len(entries))
            mod, folder = cs(str(rm.get("module") or ".")), cs(str(rm.get("folder") or "."))
            label = str(rm.get("label") or "")
            if ko:
                L += [f"지운 {_ko_label(label)}의 다른 일: 올린 프로젝트의 파일 {n}개를 {mod} 모듈이 산출물로 묶는 "
                      f"폴더 {folder}에 복사했습니다. 이관한 빌드는 이 "
                      f"파일을 그 폴더에 넣지 않아, 결과의 {mod} 산출물에는 아래 파일이 없습니다. 필요하면 그 모듈에 넣어 "
                      "주세요. 원래 산출물과 결과를 비교하는 점검은 그 모듈 산출물에 직접 든 파일은 비교하지 않으므로, 이 "
                      "파일은 그 점검의 빠진 파일에 들어 있지 않습니다.", ""]
                L += [f"- {cs(e.get('entry'))}(올린 파일 {cs(e.get('source'))})" for e in entries]
                if n > len(entries):
                    L.append(f"- 그 밖의 {n - len(entries)}개는 실행 기록(`journal.jsonl`)에 있습니다")
            else:
                L += [f"The removed {label} also copied {n} file(s) of the upload into {folder}, a folder that the "
                      f"module {mod} packages; the result's build does not put them there, so the result's {mod} "
                      "artifact no longer contains them (add them to that module where they are needed):", ""]
                L += [f"- {cs(e.get('entry'))} (upload file {cs(e.get('source'))})" for e in entries]
                if n > len(entries):
                    L.append(f"- {n - len(entries)} more in the run's `journal.jsonl`")
            L.append("")
    left = dict(getattr(rec, "left", None) or {})
    if left:
        L += ["올린 프로젝트의 원래 폴더에 그대로 있는 파일(결과에도 같은 경로에 있습니다):" if ko else
              "Files of the upload that stay where they were (in the result at the same path):", ""]
        for top, files in sorted(left.items()):
            shown = ", ".join(f"{cs(f)}" for f in files[:200])
            more = (f" 외 {len(files) - 200}개" if ko else f" (+{len(files) - 200} more)") if len(files) > 200 else ""
            L.append(f"- {cs(top)} ({len(files)}{'개' if ko else ''}): {shown}{more}")
        L.append("")
    replaced = list(getattr(rec, "replaced", None) or [])
    if replaced:
        L += ["바꾼 파일:" if ko else "Replaced files:", ""]
        for r in replaced:
            if ko:
                L.append(f"- {cs(r.get('target'))}: 원래 산출물에 들어 있던 {cs(r.get('source'))} 파일로 바꿨습니다. 바꾸기 전 "
                         f"파일은 실행 폴더의 {cs(r.get('saved'))}에 있습니다")
            else:
                L.append(f"- {cs(r.get('target'))}, replaced by {cs(r.get('source'))}; the earlier file is saved in the run "
                         f"folder as {cs(r.get('saved'))}")
        L.append("")
    ant = dict(getattr(rec, "ant_files", None) or {})
    if ant:
        L += ["옮긴 경로를 가리키는 Ant 파일(이제 동작하지 않습니다):" if ko else
              "Ant files whose paths no longer exist (they no longer work):", ""]
        for f, hits in sorted(ant.items()):
            L.append(f"- {cs(f)}: " + ", ".join(f"{cs(h)}" for h in hits))
        L.append("")
    return L


def _ko_label(label: str) -> str:
    """지운 플러그인 실행의 이름표를 한국어로 바꾼다. 아는 모양이 아니면 그대로 반환한다."""
    from .i18n import _norm_label_ko
    out = _norm_label_ko(label)
    return f"실행 {out}" if out != label else label


def packaging_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## Packaged content``를 만든다. 변환 전 산출물에 있던 파일이 결과 산출물에도 있는지 비교한 결과다.
    기록이 없으면 빈 목록을 반환한다. 일치하거나 비교하지 않았으면 한 문장만 쓴다.

    Built from `RunReport.packaging` only; never words the run as failed (the check is not a verdict).
    Contract: docs/INTERFACES.md "v2.1z-cv"."""
    from .handover import PACKAGING_FLAG, asis_jdk_other, no_class_fact, packaged_kinds, packaged_missing_counts
    pc = getattr(r, "packaging", None)
    if pc is None:
        return []
    lang = normalize(lang)
    other = asis_jdk_other(pc)
    # 목록을 build.asis_java_home의 JDK로 만들었을 때만 어느 JDK였는지 한 줄을 쓴다
    jdk: list[str] = []
    if other is not None and other[1] is not None:
        jdk = ["- " + tr(lang, "The as-is build ran on JDK {n} (`build.asis_java_home`); the migration's builds run on "
                               "JDK {m}.", n=other[0], m=other[1]), ""]
    elif other is not None:
        jdk = ["- " + tr(lang, "The as-is build ran on JDK {n} (`build.asis_java_home`).", n=other[0]), ""]
    classes = packaged.classes_uncompared(str(pc.why or ""))
    no_class = no_class_fact(str(pc.why or ""))
    elsewhere = packaged.classes_elsewhere(str(pc.why or ""))
    cls: list[str] = []
    if no_class is not None:
        # 출력 폴더에 class 파일이 없다. 그 사실을 그대로 쓴다(오류 문장으로 쓰지 않는다)
        jdks = [j.strip() for j in no_class["jdk"].split(",")]
        on = (tr(lang, "on JDK {a} nor on JDK {b}", a=jdks[0], b=jdks[1]) if len(jdks) == 2
              else tr(lang, "on JDK {n}", n=jdks[0]))
        mod = (tr(lang, "module {m}", m=md_span(no_class["module"], 160)) if no_class["module"]
               else tr(lang, "the project root module"))
        cls = [tr(lang, "The classes were not compared: {m}: the original build produced no class file from its {k} "
                        "Java source(s) {on}.", m=mod, k=no_class["sources"], on=on)
               + (" " + tr(lang, "{n} more module(s) likewise.", n=no_class["more"]) if no_class["more"] else "")]
    elif classes is not None:
        # 목록을 만든 빌드가 컴파일하지 못했다. 클래스는 비교하지 않았다고 말한다
        jdks = [j.strip() for j in classes[0].split(",")]
        if len(jdks) == 2:
            err = tr(lang, " (first error on JDK {j}: {e})", j=jdks[0], e=md_span(classes[1], 220)) if classes[1] else ""
            cls = [tr(lang, "The classes were not compared: the original build compiled neither on JDK {a} nor on "
                            "JDK {b}{err}, so its artifacts may lack classes.", a=jdks[0], b=jdks[1], err=err)]
        else:
            err = tr(lang, " (first error: {e})", e=md_span(classes[1], 220)) if classes[1] else ""
            cls = [tr(lang, "The classes were not compared: the original build did not compile on JDK {n}{err}, so "
                            "its artifacts may lack classes.", n=classes[0], err=err)]
    elif elsewhere is not None:
        mod = (tr(lang, "module {m}", m=md_span(elsewhere["module"], 160)) if elsewhere["module"]
               else tr(lang, "the project root module"))
        cls = [tr(lang, "The classes of {m} were not compared: the original build compiled them, but the "
                        "artifacts it packaged hold none of them (they are packaged elsewhere, for example in an "
                        "attached jar).", m=mod)
               + (" " + tr(lang, "{n} more module(s) likewise.", n=elsewhere["more"]) if elsewhere["more"] else "")]
    if cls and elsewhere is None:
        setting = str(getattr(pc, "asis_setting", "") or "")
        if setting == "unusable":
            cls[0] += " " + tr(lang, "`build.asis_java_home` is set but not usable (see the preflight WARNING in "
                                     "`sbmig.log`).")
        elif not setting:
            cls[0] += " " + tr(lang, "A JDK the project was written for can be set in `build.asis_java_home`; the "
                                     "original is then built on it.")
    if cls:
        cls.append("")
    # 설정한 JDK의 빌드를 쓰지 않았으면 왜인지 한 줄을 쓴다(한국어 안내에는 쓰지 않는다)
    failed = dict(getattr(pc, "asis_jdk_failed", None) or {})
    if failed and getattr(pc, "asis_from", "") == "migration" and getattr(pc, "asis_home_jdk", None) is not None:
        kind, detail = failed.get("kind", ""), str(failed.get("detail", "") or "")
        what = (tr(lang, "the build did not compile ({e})", e=md_span(detail, 220)) if kind == "compile" and detail
                else tr(lang, "the build stopped in {p}", p=md_span(detail, 120)) if kind == "stopped" and detail
                else tr(lang, "the build failed"))
        jdk = ["- " + tr(lang, "`build.asis_java_home` (JDK {n}): {what}; the listing is from JDK {m}.",
                         n=pc.asis_home_jdk, what=what, m=pc.asis_jdk if pc.asis_jdk is not None else "?"), ""] + jdk
    state = str(pc.state or "")
    why = md_span(pc.why, 300) if pc.why else ""
    if str(pc.why or "").strip() == packaged.UNKNOWN_TRIAL_BUILD.strip():
        # 시험 빌드의 대상이 비어 있으면 프로젝트 루트다. 끝이 콜론으로 끝나지 않게 그렇게 쓴다
        why = md_span(packaged.UNKNOWN_TRIAL_BUILD + "the project root", 300)
    elif str(pc.why or "").startswith(packaged.UNKNOWN_PARTIAL) and str(pc.why)[len(packaged.UNKNOWN_PARTIAL):].isdigit():
        # 뒤에는 개수만 붙는다. 무엇의 개수인지 붙여 쓴다
        why = md_span(f"{pc.why} entry(ies) not read", 300)
    L = [tr(lang, "## Packaged content"), ""]
    # 모듈 밖 폴더 정리가 다른 모듈의 폴더에 더는 넣지 않는 파일. 그 모듈 산출물의 자기 항목은 비교하지 않으므로 따로 쓴다
    fed = []
    for x in fed_elsewhere(r):
        n = int(x.get("count") or len(x.get("entries") or []))
        fed.append(tr(lang, "{n} file(s) the as-is build put into the folder that module {m} packages are not put "
                            "there by the result's build (listed in \"Layout normalisation\"); this check does not "
                            "compare that module's own entries, so they are not counted here.",
                      n=n, m=md_span(str(x.get("module") or "."), 160)))
    fed = [" ".join(fed), ""] if fed else []
    if state == "ok" and fed:
        return L + [tr(lang, "Every compared entry of the as-is artifacts is in the result's artifacts (state `ok`, "
                            "mode {mode}, {a} as-is and {b} result artifact(s) compared).",
                       mode=md_span(pc.mode or "-", 20), a=len(pc.asis_artifacts), b=len(pc.result_artifacts)),
                    ""] + fed + jdk
    if state == "ok":
        return L + [tr(lang, "Everything the as-is build packaged is in the result's artifacts (state `ok`, mode {mode}, "
                            "{a} as-is and {b} result artifact(s) compared).", mode=md_span(pc.mode or "-", 20),
                       a=len(pc.asis_artifacts), b=len(pc.result_artifacts)), ""] + jdk
    L += fed
    if state == "skipped":
        return L + [tr(lang, "Not compared (state `skipped`, mode {mode}: {why}).", mode=md_span(pc.mode or "-", 20),
                       why=why or "-"), ""]
    if state == "unknown" and (classes is not None or elsewhere is not None):
        others = sum(int(c.get("asis", 0) or 0) for k, c in (pc.counts or {}).items() if k != "class"
                     and isinstance(c, dict))
        L += cls + [tr(lang, "Everything else the as-is build packaged is in the result's artifacts. The verdict of "
                             "the run is that of its builds.") if others else
                    tr(lang, "The as-is artifacts held nothing else to compare. The verdict of the run is that of its "
                             "builds."), ""]
    elif state == "unknown" and str(pc.why or "").strip() == packaged.UNKNOWN_EMPTY:
        L += [tr(lang, "The as-is artifacts held nothing to compare, so nothing is said about what the result "
                       "packages. The verdict of the run is that of its builds."), ""]
    elif state == "unknown" and str(pc.why or "").startswith(packaged.UNKNOWN_PARTIAL.strip()):
        # 일부만 읽은 경우: 읽은 부분은 비교했다. 읽지 못한 부분만 비교 밖이다
        L += [tr(lang, "The comparison is not complete ({why}): the entries that were not read are not covered by it. "
                       "The verdict of the run is that of its builds.", why=why or "-"), ""]
    elif state == "unknown":
        L += [tr(lang, "The as-is artifacts and the result's could not be compared ({why}); nothing is said about "
                       "what the result packages. The verdict of the run is that of its builds.", why=why or "-"), ""]
    elif state == "missing":
        counts = packaged_missing_counts(pc)
        total = sum(counts.values()) or len(pc.missing)
        L += [tr(lang, "{n} file(s) the as-is build put into its artifacts are not in the result's artifacts (flag "
                       "{flag}, mode {mode}). The application may build and still not start without them. The "
                       "verdict of the run is that of its builds.", n=total, flag=f"`{PACKAGING_FLAG}`",
                 mode=md_span(pc.mode or "-", 20)), ""] + cls
    else:
        L += [tr(lang, "State {state}{why}.", state=md_span(state, 40), why=f" ({why})" if why else ""), ""]
    L += jdk
    if pc.counts:
        # 크기나 시간 상한 때문에 읽지 못한 항목이 있는 종류가 있을 때만 그 칸을 둔다
        unread = any(isinstance(c, dict) and int(c.get("uncompared", 0) or 0) > 0 for c in pc.counts.values())
        # XML 빈 설정을 Java로 옮기며 지운 파일의 항목(accounted)이 있을 때만 그 칸을 둔다. 있음도 없음도 아니다
        moved = any(isinstance(c, dict) and int(c.get("accounted", 0) or 0) > 0 for c in pc.counts.values())
        if moved and unread:
            L += [tr(lang, "| kind | as-is | found | missing | moved to Java configuration | not compared |"),
                  "|---|---|---|---|---|---|"]
        elif moved:
            L += [tr(lang, "| kind | as-is | found | missing | moved to Java configuration |"), "|---|---|---|---|---|"]
        else:
            L += ([tr(lang, "| kind | as-is | found | missing | not compared |"), "|---|---|---|---|---|"] if unread
                  else [tr(lang, "| kind | as-is | found | missing |"), "|---|---|---|---|"])
        for k in packaged_kinds(pc):
            c = pc.counts.get(k)
            if not isinstance(c, dict):
                continue
            L.append(f"| {_cell(k, 40)} | {int(c.get('asis', 0) or 0)} | {int(c.get('found', 0) or 0)} | "
                     f"{int(c.get('missing', 0) or 0)} |"
                     + (f" {int(c.get('accounted', 0) or 0)} |" if moved else "")
                     + (f" {int(c.get('uncompared', 0) or 0)} |" if unread else ""))
        L.append("")
    def arts(names: list[str]) -> str:
        return ", ".join(md_span(a, 200) for a in names[:20]) + (f" (+{len(names) - 20})" if len(names) > 20 else "")
    evidence = list(getattr(pc, "evidence", None) or [])
    if evidence:
        L.append("- " + tr(lang, "Compared because of: {list}", list="; ".join(md_span(e, 200) for e in evidence[:10])
                           + (f" (+{len(evidence) - 10})" if len(evidence) > 10 else "")))
    if pc.asis_artifacts:
        L.append("- " + tr(lang, "As-is artifacts: {list}", list=arts(pc.asis_artifacts)))
    if pc.result_artifacts:
        L.append("- " + tr(lang, "Result artifacts: {list}", list=arts(pc.result_artifacts)))
    if evidence or pc.asis_artifacts or pc.result_artifacts:
        L.append("")
    rows = list(pc.missing or [])
    if rows:
        L += [tr(lang, "| kind | path | as-is artifact | as-is module | project file |"), "|---|---|---|---|---|"]
        for x in rows[:PACKAGING_ROWS_MAX]:
            L.append(f"| {_cell(x.kind, 40)} | {md_cell_span(x.path, 200)} | "
                     f"{md_cell_span(x.artifact or '-', 120)} | {md_cell_span(x.module or '.', 120)} | "
                     + (md_cell_span(x.source, 200) if x.source else "-") + " |")
        L.append("")
        total = sum(packaged_missing_counts(pc).values())
        more = max(total, len(rows)) - min(len(rows), PACKAGING_ROWS_MAX)
        if more > 0:
            L += [tr(lang, "{n} more missing file(s) not listed here (`report.json` holds up to "
                           "`packaging_check.max_missing_listed`).", n=more), ""]
    adjusted = [a for a in (getattr(pc, "asis_adjustments", None) or []) if isinstance(a, dict)]
    for a in adjusted:
        plugin, version = md_span(a.get("plugin") or "-", 160), str(a.get("version") or "").strip()
        if a.get("kind") == "unpinned":
            L.append("- " + tr(lang, "The as-is build ran with {plugin} at Maven's default version instead of "
                                     "{version}.", plugin=plugin,
                               version=md_span(version, 60) if version else tr(lang, "the pinned one")))
        elif a.get("kind") == "skipped":
            L.append("- " + tr(lang, "The as-is build ran with {plugin} skipped: what it packages is not in this "
                                     "comparison.", plugin=plugin))
        else:
            L.append("- " + tr(lang, "As-is build adjustment: {what}", what=md_span(a, 300)))
    if adjusted:
        L.append("")
    if pc.notes:
        L.append(tr(lang, "Notes:"))
        L += [f"- {md_text(n, 400)}" for n in pc.notes]
        L.append("")
    return L


# ---- 오류 목록과 케이스별 수정
# 오류 목록은 오류를 처음 본 단계별로 묶어 한 줄씩 보여 준다.
# 케이스별 수정은 LLM이 쓴 원인과 해결, 적용한 변경, 저장한 스크립트를 담는다
ERROR_LIST_TITLE = "Error list"
FIXES_TITLE = "Fixes by case"
ERROR_LIST_MAX_ROWS = 50                     # `seen` 묶음마다의 상한. 실행 폴더의 errors.md에는 모두 있다
FIXES_MAX_ROWS = 40
SEEN_TITLES = {
    "compile": "compile — `mvn compile` after OpenRewrite",
    "transform": "transform — pom corrections by sbmig, verified by the next build",
    "restructure": "restructure — pom corrections, verified by the next build",
    "review": "review — structure review",
    "build": "build — first `mvn clean package`, new errors only",
}
SEEN_FIX_TITLE = "{seen} — new errors of round {n}'s build"


def _short(text: object, limit: int) -> str:
    """``_cell``처럼 공백을 정리하고 자르되 ``|``는 이스케이프하지 않는다.
    호출하는 쪽이 칸 전체에 ``_cell``을 적용한다."""
    s = " ".join(str(text if text is not None else "").split())
    return s[: limit - 1] + "…" if len(s) > limit else s


def _seen_title(seen: str, n: int, lang: str = "en") -> str:
    """Error list의 단계별 소제목과 개수를 만든다. ``fix rN``은 "N 라운드 빌드의 새 오류"로 쓴다."""
    if seen in SEEN_TITLES:
        title = tr(lang, SEEN_TITLES[seen])
    else:
        m = re.match(r"^fix r(\d+)$", seen)
        title = tr(lang, SEEN_FIX_TITLE, seen=seen, n=m.group(1)) if m else seen
    return f"{title} ({n})"


def _entry_message(e: Any, lang: str) -> str:
    """오류 목록 표의 메시지 칸을 만든다. sbmig가 고친 pom 항목만 번역하고 빌드 오류 메시지는 그대로 둔다."""
    text = entry_text(e)
    return tr_line(lang, text) if _pom_correction(e) else text

def error_list_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## Error list`` 섹션을 만든다. 개수, ``seen`` 단계별 표, 마지막 빌드 로그 경로를 담는다.
    표는 묶음마다 ``ERROR_LIST_MAX_ROWS``줄까지 쓴다. 전체는 실행 디렉토리의 errors.md에 있다.
    오류 목록이 없으면 마지막 빌드의 미해결 오류를 파일별로 보여 준다.

    Groups follow `sbmig.report.errors.ordered` (the stage where each error was first seen).
    No entries happens for runs that stopped before the error list was kept."""
    entries = entries_of(r)
    L = [f"## {tr(lang, ERROR_LIST_TITLE)}", ""]
    # 프레임워크 프로젝트는 머리 표와 같이 sbmig가 고친 pom을 빌드 오류와 따로 센다
    fixes = [e for e in entries if _pom_correction(e)] if run_scope(r) is not None else []
    errs = [e for e in entries if e not in fixes]
    if fixes and not errs:
        waiting = sum(1 for e in fixes if e.status != "resolved")
        L += [tr(lang, "No build error in this run. {m} pom correction(s) by sbmig, {k} of them not verified yet.",
                 m=len(fixes), k=waiting) if waiting else
              tr(lang, "No build error in this run. {m} pom correction(s) by sbmig, verified by the build.",
                 m=len(fixes)), ""]
    elif fixes:
        L += [tr(lang, "{n} build error(s) in this run, one line each (all of them with every try and diff: `errors.md` "
                       "/ `errors.jsonl` in the run directory): {counts}. Besides, {m} pom correction(s) by sbmig.",
                 n=len(errs), counts=counts_text(status_counts(errs)), m=len(fixes)), ""]
    elif entries:
        L += [tr(lang, "{n} error(s) in this run, one line each (all of them with every try and diff: `errors.md` / "
                       "`errors.jsonl` in the run directory): {counts}.", n=len(entries),
                 counts=counts_text(status_counts(entries))), ""]
    if entries:
        for seen, rows in seen_groups(entries).items():
            L += [f"### {_seen_title(seen, len(rows), lang)}", "",
                  tr(lang, "| # | case | file:line | message | status | tries | resolved |"),
                  "|---|---|---|---|---|---|---|"]
            for i, e in rows[:ERROR_LIST_MAX_ROWS]:
                loc = where(e)
                L.append(f"| {i} | {('`' + e.case_id[:12] + '`') if e.case_id else '-'} | "
                         f"{('`' + _cell(loc, 140) + '`') if loc else '-'} | {_cell(_entry_message(e, lang), 200)} | "
                         f"{e.status} | {_cell(tries_text(e.tries) or '-', 300)} | {_cell(resolved_text(e) or '-', 60)} |")
            if len(rows) > ERROR_LIST_MAX_ROWS:
                L += ["", tr(lang, "… {n} more in this group — see `errors.md`", n=len(rows) - ERROR_LIST_MAX_ROWS)]
            L.append("")
    elif r.unresolved:
        L += [tr(lang, "No error list was kept for this run; {n} error(s) were left after the last build, grouped by "
                       "file:", n=len(r.unresolved)), ""]
        for key, errs in group_by_file(r.unresolved, lang).items():
            L.append(f"### `{key}`")
            for e in errs:
                loc = f"L{e.line}: " if e.line else ""
                extra = tr(lang, " — symbol: `{symbol}`", symbol=e.symbol) if e.symbol else ""
                at = tr(lang, " — location: {location}", location=e.location) if e.location else ""
                L.append(f"- [{e.kind.value}] {loc}{_cell(e.message, 300)}{extra}{at}")
            L.append("")
    else:
        # 빌드는 통과했지만 플래그 때문에 성공이 아닌 실행도 최종 빌드가 통과했다고 쓴다
        L += [tr(lang, "None. The final build passed.") if r.success or converted_nothing(r) or passed_build_veto(r)
              else tr(lang, "None. No structured errors were captured; check the last build log."), ""]
    if r.final_build is not None and r.final_build.log_path:
        L += [tr(lang, "Last build log: `{path}`", path=r.final_build.log_path), ""]
    return L


def _case_script_cell(row: Any, lang: str = "en") -> str:
    """Fixes by case의 script 칸 값을 만든다. 저장된 스크립트가 없으면 스크립트를 만들지 못한 이유를 쓴다."""
    if row.script:
        return f"v{row.script_version} `{_cell(row.script, 120)}`" if row.script_version else f"`{_cell(row.script, 120)}`"
    if row.no_script_reason:
        return tr(lang, "no script: {reason}", reason=_cell(row.no_script_reason, 200))
    return "-"


def fixes_by_case_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## Fixes by case`` 섹션을 만든다.
    시도한 케이스마다 원인과 해결 방법, 바뀐 파일, 수정 기록, 저장된 스크립트를 한 줄로 담는다.
    메이저 업그레이드가 있으면 ⚠를 붙인다. 시도한 케이스가 없으면 빈 목록을 반환한다.

    Cause / solution come from the deciding try; changed files from the kept tries."""
    rows = case_rows(entries_of(r))
    if not rows:
        return []
    L = [f"## {tr(lang, FIXES_TITLE)}", "",
         tr(lang, "| case | errors | cause | solution | changes (files, +/−) | edits | script |"),
         "|---|---|---|---|---|---|---|"]
    for row in rows[:FIXES_MAX_ROWS]:
        solution = row.solution or (tr(lang, "(no solution text) {reason}", reason=row.no_script_reason)
                                    if row.no_script_reason else "")
        major = (" " + tr(lang, "⚠ major ({n}, see Operator checks)", n=row.major_upgrades)) if row.major_upgrades \
            else ""
        L.append(f"| `{row.case_id}`{major} {_cell(_short(row.name, 100), 120)} | "
                 f"{tr(lang, '{resolved}/{n} resolved', resolved=row.resolved, n=row.entries)} | "
                 f"{_cell(row.analysis or '-', 400)} | {_cell(solution or '-', 400)} | "
                 f"{_cell(stats_text(row.changes) or '-', 300)} | {_cell(notes_text(row.edits) or '-', 700)} | "
                 f"{_case_script_cell(row, lang)} |")
    if len(rows) > FIXES_MAX_ROWS:
        L += ["", tr(lang, "… {n} more case(s) — see `errors.md`", n=len(rows) - FIXES_MAX_ROWS)]
    L += ["", "_" + tr(lang, "Stored scripts live in the KB (`<kb>/cases/<case>/fix_vN.py`); every try with its diff "
                             "is in `errors.md`, the whole change set in `changes.patch`.") + "_", ""]
    return L


# ---- 구조 검토. 첫 빌드 전에 LLM이 pom, 의존성, 모듈 구성을 검사한 결과
def _review_fix_pending(rv: StructureReview) -> bool:
    """구조 검토가 수정(edits 또는 스크립트)을 내놓았는지 확인한다. 실행 결과가 없을 때 호출한다."""
    a = getattr(rv, "answer", None)
    return bool(rv.script) or (a is not None and bool(a.edits or a.code))


def _review_script_state(rv: StructureReview, lang: str = "en") -> str:
    """구조 검토에서 찾은 심각한 문제를 자동으로 고쳤는지를 한 구절로 말한다. 구조 검토 절의 요약 줄에 들어간다.
    고쳤는지, 되돌렸는지, 적용하지 못했는지, 고치려 하지 않았는지를 구분한다.
    심각한 문제도 수정한 기록도 없으면 빈 문자열이다.

    The fix is direct edits and / or a script; `script_result` holds the outcome either way."""
    r = rv.script_result
    if r is not None:
        if rv.reverted:
            return tr(lang, "fix {status}, changes restored", status=r.status)
        if rv.commit:
            return tr(lang, "fix {status}, {n} file(s) changed (commit `{commit}`)", status=r.status,
                      n=len(r.changed_files), commit=rv.commit[:8])
        return tr(lang, "fix {status}, {n} file(s) changed", status=r.status, n=len(r.changed_files))
    if _review_fix_pending(rv):
        return tr(lang, "fix not applied")
    if rv.critical:
        return tr(lang, "no fix")
    return ""


def review_summary(rv: StructureReview, lang: str = "en") -> str:
    """머리 표와 콘솔에 쓸 구조 검토 요약 한 줄을 만든다.
    결과, 이슈 수, 수정이 한 일을 담는다.
    검토는 빌드를 막지 않는다. 그래서 failed여도 빌드를 진행했다고 쓴다."""
    if rv.verdict == "skipped":
        return tr(lang, "skipped ({note})", note=_short(rv.note or "-", 160))
    if rv.verdict == "failed":
        return tr(lang, "failed — no usable answer, the build went ahead ({note})", note=_short(rv.note or "-", 160))
    if not rv.issues:
        return tr(lang, "ok — no issues")
    crit = len(rv.critical)
    txt = tr(lang, "{c} critical, {w} warning(s)", c=crit, w=len(rv.issues) - crit)
    state = _review_script_state(rv, lang)
    return f"{txt}; {state}" if state else txt


def _review_script_lines(rv: StructureReview, lang: str = "en") -> list[str]:
    """구조 검토 섹션의 수정 결과 줄을 만든다. 상태, 바뀐 파일, 커밋, 되돌림, 오류, 로그를 담는다."""
    r = rv.script_result
    L: list[str] = []
    if r is not None:
        files = ", ".join(f"`{f}`" for f in r.changed_files[:REVIEW_FILES_SHOWN])
        if len(r.changed_files) > REVIEW_FILES_SHOWN:
            files += f" (+{len(r.changed_files) - REVIEW_FILES_SHOWN})"
        L.append(tr(lang, "- fix (edits / script): `{status}`, {n} file(s) changed{files}", status=r.status,
                    n=len(r.changed_files), files=f": {files}" if files else ""))
        if rv.commit:
            L.append(tr(lang, "- commit: `{commit}` (revert it to undo the review's changes)", commit=rv.commit[:12]))
        if rv.reverted:
            L.append(tr(lang, "- the fix's changes were restored: they are not in the result"))
        if r.error:
            L.append(tr(lang, "- fix error: {error}", error=_cell(r.error, 300)))
        if r.log:
            L.append(tr(lang, "- fix log: {lines}", lines=_cell("; ".join(r.log[:6]), 400)))
    elif _review_fix_pending(rv):
        L.append(tr(lang, "- fix (edits / script): not applied"))
    elif rv.critical:
        L.append(tr(lang, "- no fix for the critical issue(s): they are handed over"))
    if rv.note:
        L.append(tr(lang, "- note: {note}", note=_cell(rv.note, 400)))
    return L


def _review_answer_lines(r: RunReport, rv: StructureReview, lang: str = "en") -> list[str]:
    """구조 검토의 답변과 남은 검토 시도가 바꾼 파일을 줄로 만든다.
    답변 줄에는 해결 방법, 직접 수정 개수, KB용 스크립트가 있는지가 들어간다."""
    L: list[str] = []
    a = getattr(rv, "answer", None)
    if a is not None:
        if a.solution:
            L.append(tr(lang, "- solution: {solution}", solution=_cell(a.solution, 600)))
        if a.edits:
            L.append(tr(lang, "- direct edits in the answer: {n}", n=len(a.edits)))
        if a.code:
            L.append(tr(lang, "- script for the KB: yes"))
        elif a.no_script_reason:
            L.append(tr(lang, "- script for the KB: none — {reason}", reason=_cell(a.no_script_reason, 300)))
    changes = review_changes(entries_of(r))
    if changes:
        L.append(tr(lang, "- changed: {files}", files=_cell(stats_text(changes, limit=REVIEW_FILES_SHOWN), 600)))
    return L


def structure_review_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## Structure review`` 섹션을 만든다.
    결과, 이슈 표(critical 먼저), 검토가 바꾼 것이나 바꾸지 못한 이유, LLM 분석을 담는다.
    검토가 없었으면 빈 목록을 반환한다."""
    rv = r.structure_review
    if rv is None:
        return []
    L = [f"## {tr(lang, REVIEW_TITLE)}", "",
         tr(lang, "After the restructure and before the first build, the LLM checked the poms, dependencies and "
                  "module layout against the company rules. It fixes critical issues itself (committed, revertible) "
                  "and leaves a script for the KB; warnings are only recorded."), "",
         tr(lang, "- verdict: `{verdict}` — {summary}", verdict=rv.verdict, summary=review_summary(rv, lang))]
    if rv.model or rv.llm_usage.calls:
        L.append(tr(lang, "- model: `{model}`, {calls} LLM call(s)", model=rv.model or "-", calls=rv.llm_usage.calls))
    if rv.issues:
        issues = sorted(rv.issues, key=lambda i: i.severity != "critical")
        L += ["", tr(lang, "| severity | file | problem | fix hint |"), "|---|---|---|---|"]
        for i in issues[:REVIEW_MAX_ROWS]:
            sev = f"**{tr(lang, 'critical')}**" if i.severity == "critical" else tr(lang, "warning")
            where = f"`{_cell(i.file, 120)}`" if i.file else tr(lang, "(project)")
            problem = i.problem
            # 입력 자료에 없는 내용을 말한 이슈는 표시만 해서 남긴다. 적용하지도 인수인계에 넣지도 않는다
            if getattr(i, "unsupported", False) and not problem.startswith(UNSUPPORTED_MARK):
                problem = UNSUPPORTED_MARK + problem
            L.append(f"| {sev} | {where} | {_cell(problem, 400)} | {_cell(i.fix_hint or '-', 300)} |")
        if len(issues) > REVIEW_MAX_ROWS:
            L += ["", tr(lang, "… {n} more issue(s) — see `structure_review` in report.json",
                         n=len(issues) - REVIEW_MAX_ROWS)]
        L.append("")
    L += _review_script_lines(rv, lang)
    L += _review_answer_lines(r, rv, lang)
    analysis = rv.analysis or (rv.answer.analysis if getattr(rv, "answer", None) is not None else "")
    if analysis:
        L += ["", tr(lang, "Analysis: {analysis}", analysis=_cell(analysis, 800))]
    L.append("")
    return L


# 수정 루프가 남긴 인수인계 줄(system_jars.bundled_jar_followup)에서 jar별 연결 scope를 읽는다. 앞의 ⚠는 허용한다
_BUNDLED_WIRED_RE = re.compile(r"^(?:⚠\s*)?bundled jar `(?P<name>[^`]+)` .*? as a (?P<scope>system|compile) dependency `")


# 재구성이 연결한 jar에 오케스트레이터가 붙이는 note를 찾는다
_RESTRUCTURE_WIRED_RE = re.compile(r"restructure: wired \((?P<scope>\w+)\)")


def _bundled_wired(r: RunReport) -> dict[str, str]:
    """인수인계 후속 조치 줄을 읽어 jar 파일 이름별로 연결된 scope("system" / "compile")를 반환한다."""
    lines = list(r.manual_followups or [])
    h = getattr(r, "handover", None)
    if h is not None:
        lines += list(getattr(h, "from_here", None) or [])
    out: dict[str, str] = {}
    for x in lines:
        m = _BUNDLED_WIRED_RE.match(str(x))
        if m:
            out.setdefault(m.group("name"), m.group("scope"))
    return out


# 웹 애플리케이션의 라이브러리로 쓰이지 않아 남긴 jar의 이유 코드. sbmig/restructure/jar_cleanup.py의 값과 같다
_KEPT_ELSEWHERE, _KEPT_UNPACKAGED = "packaged-elsewhere", "not-packaged"
_KEPT_ONLY_COPY, _KEPT_PROJECT_REPO, _KEPT_NOT_ASKED = "only-copy", "project-repository", "repository-not-asked"


def bundled_jars_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## Bundled jars (declared by no pom)`` 섹션을 만든다.
    ``profile.bundled_jars``의 jar마다 경로, 좌표, 패키지 수, 코드에서 쓰는지, 연결 scope를 한 줄로 담는다.
    최종 빌드 뒤에 지운 jar는 상태 칸에 지웠다는 것과 대신 쓰는 라이브러리를 적는다.
    라이브러리가 아닌 용도로 쓰일 수 있어 남긴 jar는 상태 칸에 그 이유를 적는다.
    없으면 빈 목록을 반환한다."""
    from .removed_jars import coordinates, is_unused, removed_rows, row_for, unused_rows
    jars = list(getattr(getattr(r, "profile", None), "bundled_jars", None) or [])
    if not jars:
        return []
    gone = removed_rows(r)
    # 지운 파일이 없는 실행("nothing")의 기록에도 남긴 이유가 있어서 기록을 바로 읽는다
    cleanup = getattr(r, "removed_jars", None)
    kept = [x for x in (cleanup.get("kept") if isinstance(cleanup, dict) else None) or []
            if isinstance(x, dict) and x.get("why") in (_KEPT_ELSEWHERE, _KEPT_UNPACKAGED, _KEPT_ONLY_COPY,
                                                                _KEPT_PROJECT_REPO, _KEPT_NOT_ASKED)]
    wired = _bundled_wired(r)
    # 프레임워크 프로젝트는 부모 체인을 바꾸지 않는다. 그래서 "목표" 체인이 아니라 프로젝트의 부모 체인이라고 쓴다
    reduced = run_scope(r) is not None
    managed_line = (tr(lang, "A jar whose coordinates the project's parent chain manages (an old Spring jar, say) is "
                             "superseded by the managed version and is never wired.") if reduced else
                    tr(lang, "A jar whose coordinates the target parent chain manages (an old Spring jar, say) is "
                             "superseded by the managed version and is never wired."))
    superseded = (tr(lang, "superseded (the parent chain manages it)") if reduced
                  else tr(lang, "superseded (the target chain manages it)"))
    L = [f"## {tr(lang, BUNDLED_TITLE)}", "",
         tr(lang, "Jars in the tree that no pom declares: the as-is IDE build compiled against them, Maven does not. "
                  "When a build error needs one, sbmig wires it into the module pom (`sbmig-bundled`, no LLM call)."), "",
         managed_line, "",
         *([tr(lang, "The restructure wired every referenced jar before the first build (layout.wire_bundled_jars): "
                     "known coordinates the repository has as a plain dependency, the others as system scope; container "
                     "API copies, superseded and unreferenced jars are left out."), ""]
           if any("restructure:" in (j.note or "") for j in jars) else []),
         *([tr(lang, "A jar marked as removed is no longer in the result: after the final build passed, sbmig removed "
                     "the files whose libraries the build takes from the repository, and a rebuild confirmed it."), ""]
           if gone and not unused_rows(r) else
           [tr(lang, "A jar marked as removed is no longer in the result: sbmig removed the file after the final build "
                     "passed, and a rebuild confirmed it. The status says why."), ""] if gone else []),
         tr(lang, "| jar | coordinates | packages | used | wired | status |"), "|---|---|---|---|---|---|"]
    for j in jars:
        coords = (f"`{j.group_id}:{j.artifact_id}:{j.version}`" if j.group_id and j.artifact_id and j.version
                  else tr(lang, "unknown"))
        note = j.note or ""
        name = j.path.replace("\\", "/").rsplit("/", 1)[-1]
        # 오케스트레이터가 재구성 결과로 붙인 note("restructure: wired (<scope>)" / "restructure: <결과>: …")를 읽는다
        m = _RESTRUCTURE_WIRED_RE.search(note)
        unused = "restructure: unused" in note or (j.used is False and "restructure:" not in note)
        used_flag = False if "restructure: unused" in note else True if m else j.used
        used = "—" if used_flag is None else tr(lang, "yes") if used_flag else tr(lang, "no")
        if m:
            wired_cell = f"{m.group('scope')} ({tr(lang, 'restructure')})"
        elif name in wired:
            # 재구성이 이 jar를 검사했는데 연결하지 않았다면 연결한 것은 수정 루프다
            wired_cell = f"{wired[name]} ({tr(lang, 'loop')})" if "restructure:" in note else wired[name]
        else:
            wired_cell = "—"
        known = bool(j.group_id and j.artifact_id and j.version)
        status = (superseded if "superseded:" in note
                  else tr(lang, "container API") if (j.scope or "") == "provided" or "restructure: container" in note
                  else tr(lang, "unused") if unused and not m and name not in wired
                  else tr(lang, "coordinates known") if known else tr(lang, "coordinates unknown"))
        row = row_for(gone, j.path)
        if row is not None and is_unused(row):
            status = tr(lang, "removed, no pom of the result uses it")
        elif row is not None:
            status = tr(lang, "removed, now {lib} from the repository", lib=md_cell_span(coordinates(row), 200))
        elif (stays := row_for(kept, j.path)) is not None:
            status = (tr(lang, "kept, the result packages it outside the library folder") if stays["why"] == _KEPT_ELSEWHERE
                      else tr(lang, "kept, no repository other machines can reach has it") if stays["why"] == _KEPT_ONLY_COPY
                      else tr(lang, "kept, part of a Maven repository folder inside the project")
                      if stays["why"] == _KEPT_PROJECT_REPO
                      else tr(lang, "kept, the repositories could not be asked whether they have it")
                      if stays["why"] == _KEPT_NOT_ASKED
                      else tr(lang, "kept, not part of the packaged result"))
        L.append(f"| `{_cell(j.path, 200)}` | {coords} | {len(j.provides or [])} | {used} | {wired_cell} | {status} |")
    L.append("")
    return L


def _tolerated_line(rem: dict, lang: str) -> str:
    """취약점 조치 전부터 빌드가 실패하던 프로젝트를 그대로 조치했다고 알리는 한 줄을 만든다.
    바꾼 버전을 재검사만 하고 빌드로 확인하지 못했는지, 바꾼 버전이 없었는지를 나눠서 쓴다.
    조치 전 빌드 실패를 받아들이고 진행한 기록이 없으면 빈 문자열이고 이 줄을 넣지 않는다.

    Cases, in order: remediated but not confirmed by a build (`build_unconfirmed`); INCOMPLETE with
    `baseline_build_failed` (changed and rescanned, other reasons left); SUCCEEDED / INCOMPLETE otherwise
    (nothing changed, nothing to confirm); else only that the project did not build before."""
    from sbmig.remediations.report import build_unconfirmed
    if not rem.get("baseline_tolerated"):
        return ""
    status = str(rem.get("status"))
    reasons = [str(x) for x in (rem.get("reasons") or ([rem["reason"]] if rem.get("reason") else []))]
    if build_unconfirmed(rem):
        return tr(lang, "- Remediated, but not confirmed by a build: the project did not build before the remediation "
                        "either, and the changed versions were only scanned again.")
    if status == "INCOMPLETE" and "baseline_build_failed" in reasons:
        return tr(lang, "- The project did not build before the remediation either: the changed versions were scanned "
                        "again, but no build confirmed them.")
    if status in ("SUCCEEDED", "INCOMPLETE"):
        return tr(lang, "- The project did not build before the remediation either; no version was changed, so there "
                        "was nothing for a build to confirm.")
    return tr(lang, "- The project did not build before the remediation either.")


def _shown_message(rem: dict) -> str:
    """취약점 조치 요약에 담긴 상세 메시지 가운데 보고서에 보여 줄 것을 반환한다.
    조치 전부터 빌드가 실패했다는 메시지는 위의 줄이 이미 말하므로 뺀다. 뺐거나 메시지가 없으면 빈 문자열이고 상세 줄을 넣지 않는다."""
    from sbmig.remediations.graph import TOLERATED_HEAD
    msg = str(rem.get("message") or "")
    return "" if rem.get("baseline_tolerated") and msg.startswith(TOLERATED_HEAD) else msg


def remediation_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## Vulnerability remediation`` 섹션을 만든다.
    조치의 상태, 이유, 개수, 결과 파일 또는 건너뛴 이유를 담는다.
    조치가 없으면 빈 목록을 반환한다. 이관 결과는 바뀌지 않는다는 문장을 함께 넣는다.
    ``lang``이 ``ko``면 ``_remediation_lines_ko``가 만든다. 파일 경로는 실행 폴더 기준이다.

    The "chained after" sentence of a report with `build_passed` follows two facts, a skipped chain included:
    success -> BUILD SUCCESS; the build did not pass (`report_build_ok`) -> "although its final build failed";
    the build passed, not a success -> "although it is not a success". A report without `build_passed` keeps
    the earlier rule. Contract: docs/INTERFACES.md "v2.1z-cp"."""
    rem = getattr(r, "remediation", None)
    if not isinstance(rem, dict) or not rem.get("status"):
        return []
    chained = getattr(r, "flow", "full") != "remediation"     # 조치만 한 실행에는 "이관 뒤에 이어서" 문장을 쓰지 않는다
    # 문장은 성공 여부와 빌드 통과 여부로 고른다. 성공, 빌드 실패, 빌드는 통과했지만 성공이 아님의 세 경우다
    if isinstance(getattr(r, "build_passed", None), bool):
        not_success = chained and not getattr(r, "success", True)
        passed_not_success = not_success and report_build_ok(r)
        after_failure = not_success and not passed_not_success
    else:
        # build_passed가 없는 예전 보고서는 예전 규칙 그대로 쓴다
        passed_not_success = False
        after_failure = chained and not getattr(r, "success", True) and str(rem.get("status")) != "skipped"
    # 수정 루프를 실행했는데도 빌드가 실패한 경우는 루프를 끈 경우와 문장을 달리한다
    fb = getattr(r, "final_build", None)
    after_loop = (after_failure and fb is not None and not fb.ok and run_scope(r) is not None
                  and not no_fix_loop(r))
    if normalize(lang) == "ko":
        return _remediation_lines_ko(rem, chained=chained, after_failure=after_failure, after_loop=after_loop,
                                     passed_not_success=passed_not_success)
    L = [f"## {tr(lang, 'Vulnerability remediation')}", ""]
    if after_loop:
        L += [tr(lang, "Chained after the migration although its final build still failed after the automatic build "
                       "fix (a framework project: remediation.after_failed_build); it does not change the migration "
                       "result above."), ""]
    elif after_failure:
        L += [tr(lang, "Chained after the migration although its final build failed (a framework project: "
                       "remediation.after_failed_build); it does not change the migration result above."), ""]
    elif passed_not_success:
        L += [tr(lang, "Chained after the migration although it is not a success (its build passed; a framework "
                       "project: remediation.after_failed_build); it does not change the migration result above."), ""]
    elif chained:
        L += [tr(lang, "Chained after the migration's BUILD SUCCESS (remediation.after_migration); it does not change the "
                       "migration result above."), ""]
    status = str(rem.get("status"))
    if status == "skipped":
        L.append(tr(lang, "- Not run: `{reason}`", reason=_cell(rem.get("reason") or "-", 80)))
        for m in list(rem.get("missing") or [])[:10]:
            L.append(f"  - {_cell(m, 200)}")
        L.append("")
        return L
    reason = rem.get("reason") or ""
    L.append(tr(lang, "- Status: `{status}`{reason}", status=_cell(status, 40),
                reason=f" (`{_cell(reason, 80)}`)" if reason else ""))
    tolerated = _tolerated_line(rem, lang)
    if tolerated:
        L.append(tolerated)
    jdk = remediation_jdk_line_en(rem)
    if jdk:
        L.append(jdk)
    counts = rem.get("counts") or {}
    if counts:
        L.append(tr(lang, "- Counts: {counts}", counts=", ".join(f"{k} {v}" for k, v in sorted(counts.items()))))
    n_files = _file_findings(counts)
    if n_files:
        L.append(tr(lang, "- File findings listed apart in the remediation report, not counted above: {n}", n=n_files))
    # 사내 아티팩트에서 온 취약점은 그 담당자가 고쳐야 한다. 개수 목록에 묻히지 않게 한 줄을 따로 둔다
    n_inhouse = counts.get("residual_inhouse") if isinstance(counts, dict) else 0
    if isinstance(n_inhouse, int) and n_inhouse > 0:
        L.append(tr(lang, "- In-house artifacts (exception possible, contact their owners): {n}", n=n_inhouse))
    unhandled = _unhandled_sentence(rem)
    if unhandled:
        # 조치가 읽지도 고치지도 않는 범주에 IVAS가 보고한 항목이다. 개수에 넣지 않고 한 번만 알린다
        L.append(f"- {unhandled}")
    if _shown_message(rem):
        L.append(f"- {_cell(_shown_message(rem), 300)}")
    left_out = [str(p) for p in (rem.get("left_out") or []) if str(p)]
    if left_out:
        # 루트 pom이 없는 프로젝트에서 이관처럼 뺀 pom이다. 할 일이 아니라 알아 두실 사실이다
        L.append("- Left out as the migration leaves them out (no pom.xml at the project top): "
                 + ", ".join(f"`{_cell(p, 120)}`" for p in left_out)
                 + " (not built, their dependencies not resolved, the files left as they are)")
        declares = [d for d in (rem.get("left_out_declares") or []) if isinstance(d, dict) and d.get("pom")]
        if declares:
            # 빠진 pom에도 선언된 라이브러리다. 그 파일은 바꾸지 않았으니 쓰고 있다면 담당자가 버전을 올린다
            L.append("- Reported libraries a left-out pom also declares (this run did not change those files; raise the "
                     "version there if the file is used): "
                     + "; ".join(f"`{_cell(d['pom'], 120)}` {_cell(d.get('ga', ''), 120)}"
                                 + (f" {_cell(d['version'], 40)}" if d.get("version") else "") for d in declares))
    files = rem.get("files") or {}
    if files:
        L.append(tr(lang, "- Files: {files}", files=", ".join(f"`{_cell(v, 120)}`" for v in files.values())))
    L.append("")
    return L


def _jdk_view(rem: dict) -> dict | None:
    """취약점 조치 요약에서 빌드에 쓴 JDK 기록을 꺼낸다. None이면 기록이 없는 실행이고, 보고서는 JDK를 말하지 않는다."""
    j = rem.get("jdk") if isinstance(rem, dict) else None
    return j if isinstance(j, dict) else None


def remediation_jdk_line_en(rem: dict) -> str:
    """영어 보고서에 넣을, 조치만 하는 실행이 빌드에 쓴 JDK 한 줄을 만든다. JDK 정보가 없으면 빈 문자열을 반환한다.
    설정 이름과 JDK 폴더 경로는 쓰지 않는다. 보고서는 화면에서 내려받을 수 있다.

    From `chain.jdk_summary` (`rem["jdk"]`, `jdk.public_view`); present only in a remediation-only run with
    `build.asis_java_home` set (docs/INTERFACES.md "v2.1z-df")."""
    j = _jdk_view(rem)
    if j is None:
        return ""
    tried = [t for t in (j.get("tried") or []) if t is not None]
    oks = list(j.get("tried_ok") or [])
    ended = list(j.get("tried_ended") or [True] * len(tried))
    if j.get("reason") == "fallback" and tried:
        first = f"the baseline build was tried first on Java {tried[0]} (the JDK for projects as uploaded) and failed"
        if len(tried) > 1 and ended[-1:] == [False]:
            return f"- JDK: {first}; the build on the server's Java {tried[-1]} did not finish (timed out)"
        if len(tried) > 1 and oks[-1:] == [True]:
            return (f"- JDK: {first}; it passed on the server's Java {tried[-1]}, and every build from then on used "
                    f"Java {tried[-1]}")
        if len(tried) > 1:
            return f"- JDK: {first}; it failed on the server's Java {tried[-1]} too"
        return f"- JDK: {first}; the next builds use the server's Java {j.get('server')}"
    level = j.get("level")
    level_text = f"project Java level {level}" if level is not None else "no Java level declared in the poms"
    if rem.get("reason") == "not_ready":
        # 빌드하지 않고 끝난 작업이다. 모든 빌드가 그 JDK였다고 쓰지 않는다
        return (f"- JDK: this run builds with Java {j.get('major')} ({level_text}); it ended before a further build, "
                "see the status line")
    if j.get("source") == "asis":
        return (f"- JDK: every build used Java {j.get('major')}, the JDK for projects as uploaded ({level_text}), not "
                f"the server's Java {j.get('server')}")
    if j.get("reason") == "level_above":
        return (f"- JDK: every build used the server's Java {j.get('major')} (the project's Java level {level} is above "
                f"Java {j.get('asis')} of the JDK for projects as uploaded)")
    return (f"- JDK: every build used the server's Java {j.get('major')} (the JDK for projects as uploaded could not "
            "be used: see the WARNING in sbmig.log)")


def remediation_jdk_line_ko(rem: dict) -> str:
    """한국어 보고서에 넣을, 프로젝트를 빌드한 JDK 한 문장을 만든다.
    서버 JDK로 빌드했으면 빈 문자열을 반환한다. 조치 전 빌드가 두 JDK 모두에서 실패했으면 두 버전을 함께 쓴다."""
    j = _jdk_view(rem)
    # 저장된 JDK를 쓸 수 없어 빌드 없이 끝난 작업이면 빌드한 JDK를 말하지 않는다
    if j is None or rem.get("reason") == "not_ready":
        return ""
    tried = [t for t in (j.get("tried") or []) if t is not None]
    oks = list(j.get("tried_ok") or [])
    ended = list(j.get("tried_ended") or [True] * len(tried))
    if len(tried) > 1 and not any(oks) and ended[-1:] == [False]:
        # 두 번째 시도는 실패가 아니라 시간 안에 끝나지 않았다. 둘 다 실패했다고 쓰지 않는다
        return (f"JDK(버전 {tried[0]})로 한 빌드는 실패했고, JDK(버전 {tried[-1]})로 다시 한 빌드는 제한 시간 안에 "
                "끝나지 않았습니다.")
    if len(tried) > 1 and not any(oks):
        return f"JDK(버전 {tried[0]})와 JDK(버전 {tried[-1]})로 각각 빌드해 보았지만 모두 실패했습니다."
    if tried and not any(oks) and j.get("source") == "asis":
        # 그 JDK로 한 빌드가 결론 없이 끝났다(시간 초과). 상태 문장이 그 JDK를 말한다. 빌드했다고 쓰지 않는다
        return ""
    if j.get("source") == "asis" and j.get("major") is not None:
        if j.get("level") is None:
            return f"이 프로젝트는 pom에 Java 버전이 적혀 있지 않아 JDK(버전 {j['major']})로 빌드했습니다."
        return f"이 프로젝트는 작성된 Java 버전에 맞춰 JDK(버전 {j['major']})로 빌드했습니다."
    return ""


def _unhandled_sentence(rem: dict) -> str:
    """취약점 검사 결과에 sbmig가 읽지 않는 분류의 항목이 있다고 알리는 영어 문장을 만든다.
    조치가 다루지 않은 항목이 있는데도 없는 것처럼 보이지 않게 한다.
    조치 요약에 그런 분류(``unhandled_categories``)의 기록이 없거나 알릴 항목이 없으면 빈 문자열이고 줄을 넣지 않는다.

    `chain.summary` writes the key only when the scan the remediation report shows as the final one has such
    items; the sentence is `remediations.report.UNHANDLED_SENTENCE` (Korean through its `i18n` rule)."""
    from sbmig.remediations.report import unhandled_sentence
    raw = rem.get("unhandled_categories") if isinstance(rem, dict) else None
    if not isinstance(raw, dict):
        return ""
    text = unhandled_sentence({str(k): v for k, v in raw.items()})
    return _cell(text, 600) if text else ""


def _file_findings(counts: object) -> int:
    """조치가 따로 나열한 프로젝트 파일 취약점 수를 반환한다. 조치 후 개수를 먼저 쓰고, 없으면 조치 전 개수를 쓴다.
    둘 다 없으면 0을 반환한다.

    Listed apart only with `remediation.file_components: report`; `count` mode and older states have
    neither."""
    if not isinstance(counts, dict):
        return 0
    for key in ("final_file_findings", "baseline_file_findings"):
        n = counts.get(key)
        if isinstance(n, int) and not isinstance(n, bool):
            return n
    return 0


def _remediation_lines_ko(rem: dict, *, chained: bool = True, after_failure: bool = False,
                          after_loop: bool = False, passed_not_success: bool = False) -> list[str]:
    """한국어 이관 보고서의 ``## 취약점 조치`` 절을 만든다.
    결과 문장, 취약점 개수, 사내 라이브러리, 상태 메시지, 결과 파일을 담는다.
    집계 키 이름은 보고서에 쓰지 않는다."""
    # sbmig.remediations는 필요할 때 import한다. 순환 import를 막기 위해서다
    from sbmig.remediations.i18n import REASON_KO, ko_display, label
    from sbmig.remediations.report import _VERDICT, UNCONFIRMED_VERDICT_KO, build_unconfirmed
    L = [f"## {tr('ko', 'Vulnerability remediation')}", ""]
    if after_loop:
        L += [tr("ko", "Chained after the migration although its final build still failed after the automatic build "
                       "fix (a framework project: remediation.after_failed_build); it does not change the migration "
                       "result above."), ""]
    elif after_failure:
        L += [tr("ko", "Chained after the migration although its final build failed (a framework project: "
                       "remediation.after_failed_build); it does not change the migration result above."), ""]
    elif passed_not_success:
        L += [tr("ko", "Chained after the migration although it is not a success (its build passed; a framework "
                       "project: remediation.after_failed_build); it does not change the migration result above."), ""]
    elif chained:
        L += [tr("ko", "Chained after the migration's BUILD SUCCESS (remediation.after_migration); it does not change the "
                       "migration result above."), ""]
    status = str(rem.get("status"))
    if status == "skipped":
        reason = str(rem.get("reason") or "-")
        L.append(f"- 실행하지 않았습니다(사유: `{_cell(reason, 80)}`).")
        for m in list(rem.get("missing") or [])[:10]:
            L.append(f"  - {_cell(ko_display(str(m)) or m, 200)}")
        L.append("")
        return L
    verdict = _VERDICT.get(status, "")
    verdict = verdict.split(" ", 1)[1].replace("**", "") if verdict else status
    if build_unconfirmed(rem):
        # 남은 일이 빌드 확인뿐이면 일부만 조치됐다고 하지 않는다
        verdict = UNCONFIRMED_VERDICT_KO + "."
    reasons = [str(x) for x in (rem.get("reasons") or ([rem["reason"]] if rem.get("reason") else []))]
    why = f" (사유: {', '.join(label(REASON_KO, x) for x in reasons)})" if reasons else ""
    L.append(f"- 결과: {verdict} `{_cell(status, 40)}`{why}")
    tolerated = _tolerated_line(rem, "ko")
    if tolerated:
        L.append(tolerated)
    jdk = remediation_jdk_line_ko(rem)
    # 두 JDK 모두 실패한 경우는 아래 「상세」 줄이 같은 말을 한다. 한 번만 쓴다
    if jdk and not (_shown_message(rem) and status == "FAILED" and "baseline_build_failed" in str(rem.get("reason"))):
        L.append(f"- {jdk}")
    counts = rem.get("counts") or {}
    counts = counts if isinstance(counts, dict) else {}
    libs = _remediation_libraries_ko(counts)
    if libs:
        # 조치 보고서와 같은 라이브러리 수로 쓴다. 취약점 수는 괄호 안에 함께 쓴다
        L.append(libs)
    else:
        parts = [f"{name} {counts[key]:,}건" for key, name in (("baseline_findings", "조치 전"), ("fixed", "조치 완료"),
                                                             ("final_findings", "조치 후 남은 취약점"))
                 if isinstance(counts.get(key), int)]
        if parts:
            L.append("- 취약점: " + ", ".join(parts))
    n_files = _file_findings(counts)
    if n_files:
        # 파일에서 찾은 취약점은 조치 대상이 아니다. 위 개수와 섞지 않고 한 줄로만 알린다
        L.append(f"- 프로젝트 파일에서 찾은 취약점 {n_files:,}건은 위 개수에 넣지 않고 자세한 결과에 따로 적었습니다.")
    n_inhouse = counts.get("inhouse_libraries", counts.get("residual_inhouse"))
    if isinstance(n_inhouse, int) and n_inhouse > 0:
        L.append(tr("ko", "- In-house artifacts (exception possible, contact their owners): {n}", n=n_inhouse))
    unhandled = _unhandled_sentence(rem)
    if unhandled:
        # 조치가 읽지도 고치지도 않는 범주에 IVAS가 보고한 항목이다. 개수에 넣지 않고 한 번만 알린다
        L.append(f"- {ko_display(unhandled)}")
    if _shown_message(rem):
        L.append(f"- 상세: {_cell(ko_display(_shown_message(rem)), 400)}")
    files = rem.get("files") or {}
    if isinstance(files, dict) and files:
        report_md = files.get("report_md")
        # 보고서는 화면에서 받는 이름으로 쓴다. 나머지는 실행 폴더 경로다
        if report_md:
            L.append(f"- 자세한 결과: `{_cell(received_name(report_md), 120)}`")
        others = [v for k, v in files.items() if k != "report_md"]
        if others:
            L.append("- 다른 파일: " + ", ".join(f"`{_cell(received_name(v), 120)}`" for v in others))
    L.append("")
    return L


def _remediation_libraries_ko(counts: dict) -> str:
    """취약한 라이브러리가 조치 전에 몇 개였고, 몇 개를 조치했고, 몇 개가 남았는지를 한국어 한 줄로 쓴다.
    조치 결과가 아직 없으면 조치 전 수만 쓴다. 라이브러리 수를 세지 않은 이전 기록이면 빈 문자열이고 줄을 넣지 않는다."""
    def n(key: str) -> int | None:
        v = counts.get(key)
        return v if isinstance(v, int) else None
    before = n("baseline_libraries")
    if before is None:
        return ""
    parts = [f"조치 전 {before:,}개" + (f"(취약점 {n('baseline_findings'):,}건)" if n("baseline_findings") is not None
                                        else "")]
    if n("fixed_libraries") is not None:
        parts.append(f"조치 완료 {n('fixed_libraries'):,}개")
        left = n("final_libraries") or 0
        parts.append(f"조치 후 남은 라이브러리 {left:,}개"
                     + (f"(취약점 {n('final_findings'):,}건)" if n("final_findings") is not None else ""))
    return "- 라이브러리: " + ", ".join(parts)


ANT_FLAG = "unsupported-build-tool:ant"
ABORT_PREFIX = "run aborted: "                 # Orchestrator._abort가 후속 조치 앞에 붙이는 문구
ANT_DETAIL_PREFIX = "Ant build file "          # Orchestrator._refuse_ant가 남기는 상세 줄의 앞부분


def _abort_reason(r: RunReport) -> str:
    """실행이 멈춘 이유를 후속 작업의 첫 ``run aborted: …`` 줄에서 꺼낸다. 보고서 머리 부분이 멈춘 이유를 말할 때 쓴다.
    빈 문자열이면 멈춘 이유를 기록한 줄이 없다."""
    return next((f[len(ABORT_PREFIX):] for f in r.manual_followups if f.startswith(ABORT_PREFIX)), "")


def intake_notice_lines(r: RunReport, lang: str = "en") -> list[str]:
    """접수에서 Ant 프로젝트를 거부한 실행의 머리 안내를 만든다. Ant 거부가 아니면 빈 목록을 반환한다.
    첫 줄은 중단 사유(``intake.ant_message`` 그대로)다. 둘째 줄은 확인한 build.xml이다."""
    if ANT_FLAG not in (r.flags or []):
        return []
    why = _abort_reason(r)
    if not why:
        return []
    L = [f"**{why}**", ""]
    detail = next((f for f in r.manual_followups if f.startswith(ANT_DETAIL_PREFIX)), "")
    if detail:
        L += [f"_{tr_line(lang, detail)}_", ""]
    return L


# 실행 폴더 안의 조치 보고서를 사람이 받는 이름으로 바꿔 쓴다. 한국어 안내서에서만 쓴다.
# 영어판은 운영자용이라 폴더 경로를 그대로 둔다
RECEIVED_NAMES = {"remediation/report.md": "remediation-report.md",
                  "remediation/report.json": "remediation-report.json"}


def received_name(path: object) -> str:
    """실행 폴더 경로를 화면에서 내려받을 때의 이름으로 바꾼다. 목록에 없는 경로는 그대로 반환한다.

    Contract: docs/INTERFACES.md "v2.1z-bg"."""
    return RECEIVED_NAMES.get(str(path), str(path))


def render_remediation_flow(report: RunReport, language: str = "en") -> str:
    """이관 없이 취약점 조치만 한 실행(``remediation``)의 짧은 report.md를 만든다.
    제목, 시작하지 못한 사유, 이관을 실행하지 않았다는 한 줄, ``SBMIG-RESULT`` 줄, 취약점 조치 절,
    ``remediation/report.md`` 경로를 담는다. 경로는 조치 절에 이미 나왔으면 다시 쓰지 않는다."""
    lang = normalize(language)
    r = report
    L = [tr(lang, "# Vulnerability remediation report — {name}", name=r.project_name), ""]
    notice = intake_notice_lines(r, lang)
    rem = r.remediation if isinstance(r.remediation, dict) else {}
    if not notice and not rem and "aborted" in (r.flags or []):
        why = _abort_reason(r)
        if why:
            notice = [tr(lang, "**Not started:** {why}", why=_cell(tr_line(lang, why), 400)), ""]
    L += notice
    L += [tr(lang, "The migration was not run: only the vulnerability remediation was requested."), ""]
    L += [f"`{report_result_line(r)}`", ""]
    section = remediation_lines(r, lang)
    L += section
    # 조치 보고서는 조치가 끝나야 생긴다. 그래서 파일이 있을 때만 경로를 쓴다
    has_report = "report_md" in (rem.get("files") or {}) if isinstance(rem, dict) else False
    path = received_name("remediation/report.md") if lang == "ko" else "remediation/report.md"
    if rem and rem.get("status") != "skipped" and has_report and not any(path in ln for ln in section):
        L += [tr(lang, "Full remediation report: `{path}`", path=path), ""]
    return "\n".join(L).rstrip() + "\n"


def _cost_summary(c: Any, lang: str = "en") -> str:
    """머리 표의 LLM 비용 칸 값을 만든다. 합계와 함께 단가 없는 모델과 토큰 수 누락을 표시한다."""
    from .cost import fmt_money
    txt = fmt_money(c.total, c.currency)
    if c.unpriced_models:
        txt += " " + tr(lang, "(+ unpriced: {models})", models=", ".join(c.unpriced_models))
    if c.usage_missing:
        txt += " " + tr(lang, "(token counts missing for some calls)")
    return txt


def _served_tail(m: Any) -> str:
    # 응답이 알려 준 모델 이름을 " (a, b)" 형태로 만든다. 모르면 빈 문자열이다
    served = [s for s in (getattr(m, "served", None) or []) if s]
    return f" ({', '.join(served)})" if served else ""


def model_cell(m: Any) -> str:
    """비용 표의 모델 칸을 만든다. 요청한 이름 뒤에 응답이 알려 준 모델을 괄호로 붙인다.
    예: `` `build_error_fixer` (gpt-5.5) ``"""
    return f"`{m.model}`{_served_tail(m)}"


def cost_lines(r: RunReport, lang: str = "en") -> list[str]:
    """``## LLM usage and cost`` 섹션을 만든다. 모델마다 한 줄이고, 단가는 ``llm.pricing``의 정가를 쓴다.
    LLM 호출이 없으면 빈 목록을 반환한다."""
    from .cost import fmt_money
    c = r.llm_cost
    if c is None or not (c.by_model or r.llm_usage.calls):
        return []
    L = [tr(lang, "## LLM usage and cost"), ""]
    L.append(tr(lang, "| Model | Calls | Input tokens | Output tokens | Price in / out (per 1M) | Cost |"))
    L.append("|---|---|---|---|---|---|")
    for m in c.by_model:
        price = (f"{fmt_money(m.input_per_mtok, c.currency)} / {fmt_money(m.output_per_mtok, c.currency)}"
                 if m.cost is not None else tr(lang, "no price configured"))
        L.append(f"| {model_cell(m)} | {m.calls} | {m.input_tokens:,} | {m.output_tokens:,} | {price} | "
                 f"{fmt_money(m.cost, c.currency) if m.cost is not None else '-'} |")
    if not c.by_model:
        L.append(tr(lang, "| (no per-model usage recorded) | {calls} | {inp:,} | {out:,} | - | - |",
                    calls=r.llm_usage.calls, inp=r.llm_usage.input_tokens, out=r.llm_usage.output_tokens))
    L.append(tr(lang, "| **Total** | | | | | **{total}** |", total=fmt_money(c.total, c.currency)))
    L.append("")
    notes = []
    if c.note:
        notes.append(tr(lang, "Prices: {note}.", note=c.note))
    if c.unpriced_models:
        notes.append(tr(lang, "No price for {models} in `llm.pricing` — not included in the total.",
                        models=", ".join(f"`{m}`" for m in c.unpriced_models)))
    if c.usage_missing:
        notes.append(tr(lang, "Some calls came back without token counts (the gateway did not report `usage`); "
                              "their cost is not included."))
    notes.append(tr(lang, "Cost = input tokens × input price + output tokens × output price, per 1M tokens, in "
                          "{currency}; cached-input discounts are not visible to sbmig.", currency=c.currency))
    L += [f"_{n}_" for n in notes]
    L.append("")
    return L


def _to_be(r: RunReport) -> Optional[str]:
    """머리 표의 To-be 칸 값(java, spring boot, parent의 이후 값)을 만든다.
    인수인계 데이터가 없으면 None을 반환한다."""
    h = r.handover
    if h is None or not (h.java_after or h.spring_boot_after or h.parent_after):
        return None
    parts = []
    if h.java_after:
        parts.append(f"java {h.java_after}")
    if h.spring_boot_after:
        parts.append(f"spring boot {h.spring_boot_after}")
    if h.parent_after:
        parts.append(f"parent `{_cell(h.parent_after, 160)}`")
    return ", ".join(parts)


def jsp_jakarta_lines(r: RunReport, lang: str = "en") -> list[str]:
    """"What we changed"에 넣을 JSP 변환 한 줄을 만든다.
    JSP의 javax EE 이름을 하나도 바꾸지 않았으면 빈 목록을 반환한다. 남은 것은 인수인계 후속 조치에 나온다."""
    files, refs = jsp_jakarta_counts(r)
    if not files:
        return []
    # tr의 원문은 리터럴로 쓴다. tests/report/test_report_i18n.py가 번역 표와 대조하기 때문이다
    fw = tr(lang, "{n} file", n=files) if files == 1 else tr(lang, "{n} files", n=files)
    rw = tr(lang, "{n} reference", n=refs) if refs == 1 else tr(lang, "{n} references", n=refs)
    what = tr(lang, "JSP javax → jakarta: {files}, {refs}", files=fw, refs=rw)
    # 프레임워크 프로젝트는 재구성 없이 transform.jsp_jakarta 단계가 바꾼다
    if run_scope(r) is not None:
        return [what + tr(lang, " — renamed by sbmig in JSP / tag files (page imports, useBean, scriptlets); "
                                "OpenRewrite does not parse JSPs"), ""]
    return [what + tr(lang, " — renamed by the restructure in JSP / tag files (page imports, useBean, scriptlets); "
                            "OpenRewrite does not parse JSPs"), ""]


def settled_upgrade_report(r: RunReport) -> RunReport:
    """업그레이드 방식 실행이면 분석 때 쓴 예정 문장을 결과에 맞는 지난 문장으로 바꾼 보고서 복사본을 반환한다.
    업그레이드 방식이 아니면 받은 보고서를 그대로 반환한다. 보고서를 만들 때 실행은 이미 끝났다."""
    use = getattr(getattr(r, "profile", None), "framework", None)
    if use is not None and not upgrade_end(r) and layout_normalized(r):
        # 업그레이드 방식이 아닌 프레임워크 실행(reduced)도 모듈 밖 폴더 정리를 했으면 프레임워크 줄을 맞는 말로 바꾼다
        upd0: dict[str, Any] = {"manual_followups": [normalized_words(x) for x in r.manual_followups or []]}
        if r.handover is not None:
            upd0["handover"] = r.handover.model_copy(update={
                "from_here": [normalized_words(x) for x in r.handover.from_here or []]})
        return r.model_copy(update=upd0)
    if use is None or not upgrade_end(r):
        return r
    import inspect

    from sbmig.analyze.framework import settle_upgrade_line
    applied = upgraded(r)
    # 결과를 아는 것은 보고서다. 빌드가 있었는지와 이유 줄이 있는지를 넘긴다(받는 함수가 받을 때만)
    params = inspect.signature(settle_upgrade_line).parameters
    u = r.upgrade
    known = (("built", r.final_build is not None), ("reason", upgrade_end(r) == "reason"),
             # 업그레이드의 종류, 버전이 움직였는지, 프로젝트 전체를 바꿨는지
             ("kind", upgrade_kind(u) if u is not None else "application"),
             ("raised", not version_kept(u) if u is not None else True),
             ("whole", whole_project_made(u) if u is not None else True),
             ("converted", conversion_ran(r)))
    facts = {k: v for k, v in known if k in params}

    built = r.final_build is not None
    norm = layout_normalized(r)

    def settle(lines: list[str]) -> list[str]:
        return [_settled_words(x, built, norm) for x in settle_upgrade_line(lines, use, applied, **facts)]

    upd: dict[str, Any] = {"manual_followups": settle(list(r.manual_followups or []))}
    if r.handover is not None:
        upd["handover"] = r.handover.model_copy(update={"from_here": settle(list(r.handover.from_here or []))})
    return r.model_copy(update=upd)


def render_markdown(report: RunReport, language: str = "en", cfg: Any = None) -> str:
    """report.md 전체를 ``language``로 만든다. "ko"면 한국어 안내서를, 그 밖에는 영어 진단 보고서를 반환한다.
    ``remediation`` 실행은 ``render_remediation_flow``의 짧은 보고서를 반환한다. 섹션 순서는 모듈 docstring에 있다.
    ``cfg``는 사내 그룹 판단과 pom 합성 안내에 쓴다. 없어도 된다.

    "What we changed" order: the intake's pom synthesis, plan steps, OpenRewrite runs, the JSP rename."""
    lang = normalize(language)
    from .beanjava import note_text as bean_java_note
    r = settled_port_report(settled_upgrade_report(report))
    if getattr(r, "flow", "full") == "remediation":
        return render_remediation_flow(r, lang)
    # 한국어 보고서는 줄마다 번역하지 않고 요청 담당자용 안내서(guide_ko)를 따로 만든다
    if lang == "ko":
        from .guide_ko import render_guide_ko
        return render_guide_ko(r, cfg)
    L: list[str] = []
    ok = result_label(r, lang)
    L.append(tr(lang, "# Migration report — {name}", name=r.project_name))
    L.append("")
    L += intake_notice_lines(r, lang)       # Ant 거부이면 회사 안내 문구를 보고서 첫 줄에 둔다
    L.append("| | |")
    L.append("|---|---|")
    if not r.success and (conversion_complete(r) or passed_build_veto(r)):
        # 결과 칸에 이미 빌드 이야기가 괄호로 들어 있다. 최종 빌드 괄호는 덧붙이지 않는다
        L.append(tr(lang, "| **Result** | {ok} |", ok=ok))
    else:
        L.append(tr(lang, "| **Result** | {ok} (final `mvn clean package`) |", ok=ok))
    # 콘솔 마지막 줄과 같은 SBMIG-RESULT 줄을 머리 표에도 둔다. 운영자가 보고서만 보고 옮겨 쓸 수 있다
    L.append(f"| SBMIG-RESULT | `{report_result_line(r)}` |")
    entries = entries_of(r)
    # 프레임워크 프로젝트에서는 sbmig가 고친 pom 항목을 빌드 오류와 따로 센다
    fixes = [e for e in entries if _pom_correction(e)] if run_scope(r) is not None else []
    errs = [e for e in entries if e not in fixes]
    if fixes and not errs:
        L.append(tr(lang, "| **Error list** | {m} pom correction(s) by sbmig ({counts}); no build error (see \"Error "
                          "list\") |", m=len(fixes), counts=counts_text(status_counts(fixes))))
    elif fixes:
        L.append(tr(lang, "| **Error list** | {n} error(s): {counts}; {m} pom correction(s) by sbmig (see \"Error "
                          "list\") |", n=len(errs), counts=counts_text(status_counts(errs)), m=len(fixes)))
    elif entries:
        L.append(tr(lang, "| **Error list** | {n} error(s): {counts} (see \"Error list\") |", n=len(entries),
                    counts=counts_text(status_counts(entries))))
    L.append(tr(lang, "| Case | `{case}` |", case=r.case_type.value))
    if r.profile is not None and getattr(getattr(r, "conversion", None), "converted", False):
        # 전환한 실행의 분석 결과는 생성한 프로젝트의 것이다. 올린 트리의 분석은 없다
        p = r.profile
        L.append(f"| Generated project | java {p.java_version or '?'}, spring boot {p.spring_boot_version or '-'}, "
                 f"spring {p.spring_version or '-'}, {len(p.poms)} pom(s) (analysed after the conversion) |")
    elif r.profile is not None:
        p = r.profile
        L.append(tr(lang, "| As-is | java {java}, spring boot {boot}, spring {spring}, {poms} pom(s) |",
                    java=p.java_version or '?', boot=p.spring_boot_version or '-', spring=p.spring_version or '-',
                    poms=len(p.poms)))
    if run_scope(r) is not None and upgraded(r):
        L.append(tr(lang, "| Scope | framework upgrade, JDK 21 and jakarta (in-house framework project) |"))
    elif run_scope(r) is not None:
        L.append(tr(lang, "| Scope | JDK 21 and jakarta only (in-house framework project) |"))
    to_be = _to_be(r)
    if to_be:
        L.append(tr(lang, "| To-be | {versions} |", versions=to_be))
    L.append(tr(lang, "| Run id | `{run_id}` |", run_id=r.run_id))
    L.append(tr(lang, "| Started / finished | {started} / {finished} ({duration}) |", started=_dt(r.started_at),
                finished=_dt(r.finished_at), duration=_duration(r, lang)))
    u = r.llm_usage
    L.append(tr(lang, "| LLM | {calls} call(s), {inp} in / {out} out tokens{model} |", calls=u.calls,
                inp=u.input_tokens, out=u.output_tokens,
                model=f" ({u.model}{_served_tail(u)})" if u.model else ""))
    c = r.llm_cost
    if c is not None and (c.by_model or u.calls):
        L.append(tr(lang, "| LLM cost | {cost} (see \"LLM usage and cost\") |",
                    cost=_cost_summary(c, lang)))
    if r.flags:
        L.append(tr(lang, "| Flags | {flags} |", flags=", ".join(f"`{f}`" for f in r.flags)))
    if r.blocked:
        L.append(tr(lang, "| **Blocked** | {line} (see below) |", line=blocked_count_line(r.blocked, lang)))
    if r.javax_api_jars:
        L.append(tr(lang, "| javax API jars | {n} |", n=len(r.javax_api_jars)))
    if r.structure_review is not None:
        L.append(tr(lang, "| Structure review | {summary} |", summary=_cell(review_summary(r.structure_review, lang),
                                                                          300)))
    L.append("")
    # 사내 규정 전환 절과 사내 프레임워크 절은 머리 표 바로 뒤에 둔다. 무엇을 했는지 알아야 결과를 읽을 수 있다
    L += framework_conversion_lines(r)
    L += framework_upgrade_lines(r)
    L += framework_lines(r, lang)
    # XML 빈 정의를 Java 설정으로 옮긴 단계. 기록이 없는 실행에는 아무것도 쓰지 않는다
    from .beanjava import lines_en as bean_java_lines_en
    L += bean_java_lines_en(r)

    # ---- 인수인계. 담당 팀은 보고서에서 이 섹션만 읽는다. 그래서 앞에 둔다
    L += handover_lines(r, lang, cfg)
    # 빌드 뒤 버전 정리는 바꾼 버전 바로 뒤에 둔다. 버전 이야기를 한곳에서 읽는다
    L += version_tidy_lines(r, lang)
    # 산출물 비교는 버전 정리 바로 뒤에 둔다. 둘 다 최종 빌드가 성공한 뒤의 일이다
    L += packaging_lines(r, lang)
    # 모듈 밖 폴더를 모듈로 옮긴 내용은 산출물 비교 바로 뒤에 둔다. 그 비교가 옮긴 구조를 확인한 것이다
    L += normalization_lines(r, lang)
    # ADF 규모는 인수인계 바로 뒤에 둔다. 프로젝트를 새로 만들지 판단하는 자료다
    L += adf_lines(r, lang)
    L += struts1_lines(r, lang)

    # ---- 실행의 모든 오류와 케이스별 수정
    L += error_list_lines(r, lang)
    L += fixes_by_case_lines(r, lang)

    # ---- 구조 검토. 첫 빌드 전에 실행했고 그 항목은 오류 목록에도 있다
    L += structure_review_lines(r, lang)
    # 어느 pom도 선언하지 않은 프로젝트 안의 jar를 구조 검토 바로 뒤에 보여 준다
    L += bundled_jars_lines(r, lang)
    # 이관 뒤 이어서 실행한 취약점 조치를 짧은 절로 보여 준다. 자세한 내용은 remediation/report.md에 있다
    L += remediation_lines(r, lang)

    # ---- 차단 항목. 라이브러리, 저장소, 환경처럼 프로젝트 밖의 문제라 일부러 손대지 않은 것이다
    if r.blocked:
        L.append(f"## {tr(lang, BLOCKED_TITLE)}")
        L.append("")
        L.append(tr(lang, "{n} cluster(s) were deliberately left unchanged because the fix is outside this project (a "
                          "library, a repository, the environment) or the agent gave up on them. The rest of the "
                          "migration continued.", n=len(r.blocked)))
        L.append("")
        L += blocked_rows(r.blocked, lang)
        L.append("")
        for b in r.blocked:
            if not b.errors:
                continue
            L.append(tr(lang, "<details><summary><code>{id}</code> — {n} error(s)</summary>", id=b.id,
                        n=len(b.errors)))
            L.append("")
            for e in b.errors[:10]:
                loc = f"{e.file}:{e.line}" if e.file and e.line else (e.file or (e.artifact.coordinates if e.artifact
                                                                                  else e.module or "-"))
                L.append(f"- `{_cell(loc, 200)}` {_cell(e.message, 300)}")
            L.append("")
            L.append("</details>")
            L.append("")

    # ---- classpath에 남은 javax API jar. 차단 항목이 가리키는 라이브러리다
    L += javax_api_lines(r, lang, cfg)

    if r.manual_followups:
        L.append(tr(lang, "## Manual follow-ups"))
        L.append("")
        L += [f"- {tr_line(lang, f)}" for f in r.manual_followups]
        L.append("")

    if r.flags:
        L.append(tr(lang, "## Flags"))
        L.append("")
        for f in r.flags:
            h = flag_help(f, lang, r)
            L.append(f"- `{f}`" + (f": {h}" if h else ""))
        L.append("")

    # ---- 바꾼 내용. 수정 자체는 "Fixes by case"에, diff는 changes.patch에 있다
    titles = {s.id: s.title for s in (r.plan.steps if r.plan else [])}
    executed = [sid for pr in r.phases for sid in pr.step_ids]
    rw = [(pr.phase.value, x) for pr in r.phases for x in pr.rewrite_results]
    jsp = jsp_jakarta_lines(r, lang)
    ant = pom_synthesis_changed_lines(r, lang)          # 접수 때 한 일이라 맨 앞에 둔다
    if executed or rw or jsp or ant:
        L.append(tr(lang, "## What we changed"))
        L.append("")
    L += ant
    if executed:
        L.append(tr(lang, "Plan steps executed:"))
        L += [f"1. `{sid}` — {titles.get(sid, '')}" for sid in executed]
        L.append("")
    if rw:
        L.append(tr(lang, "OpenRewrite runs:"))
        L.append("")
        L.append(tr(lang, "| phase | recipes | changed files | ok |"))
        L.append("|---|---|---|---|")
        for ph, x in rw:
            L.append(f"| {ph} | {_cell(', '.join(x.recipes), 200)} | {len(x.changed_files)} | "
                     f"{tr(lang, 'yes') if x.ok else tr(lang, 'no: {error}', error=_cell(x.error, 80))} |")
        L.append("")
    L += jsp

    # ---- LLM 사용량과 비용. 회사가 프로젝트별 API 비용을 본다
    L += cost_lines(r, lang)

    # JSP 이름 변경 메모는 "What we changed"에 이미 나온다. 여기서는 뺀다
    notes = [(pr.phase.value, n) for pr in r.phases for n in pr.notes if not is_jsp_jakarta_note(n)]
    if notes or (r.plan and r.plan.notes):
        L.append(tr(lang, "## Notes"))
        L.append("")
        for n in (r.plan.notes if r.plan else []):
            L.append(tr(lang, "- plan: {note}", note=_cell(bean_java_note(r, n), 400)))
        for ph, n in notes:
            L.append(f"- {ph}: {_cell(bean_java_note(r, n), 400)}")
        L.append("")

    if r.outputs:
        L.append(tr(lang, "## Outputs"))
        L.append("")
        L += [f"- {k}: `{v}`" for k, v in r.outputs.items()]
        L.append("")
    return "\n".join(L).rstrip() + "\n"
