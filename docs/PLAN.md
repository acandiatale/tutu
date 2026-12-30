# Work log — sbmig flow-v2 (PM view)

This file has one **Status** table per work round of the deployed system — branch `flow-v2` (v2: one OpenRewrite run, the
company restructure, an LLM structure review, `mvn clean package`, build errors fixed by stored LLM-written scripts) and,
since 2026-11-11, the vulnerability remediation (IVAS) beside it. Newest round at the bottom. Rows describe what is true
today: things a later round removed have been taken out of the earlier tables.

- Checklist view (Korean, for the business team): `docs/PROGRESS.md`.
- The business request and the v2 decisions: `docs/v2/PLAN-v2.md`. Contracts per round: `docs/INTERFACES.md`.
- The v1 flow and its rounds (2026-10-18 … 10-26) live in git only: tag `company-v1`.

## Status — 2026-10-27, v2 (branch `flow-v2`: "변환 먼저, 고치는 건 LLM 스크립트로")

User (2026-10-26, the business team's request): intake → analyze → recipe selection → ONE OpenRewrite run without a
build → the company restructure as before → the LLM checks poms / dependencies / modules → `mvn clean package`; on
failure an error list fixed one by one, "고치는 건 무조건 LLM", the LLM answers with a **Python code bundle** that is
stored per case and run first the next time the case appears (augmented when it fails); regressions roll back; tests
skipped. Decisions: recipes = Java 21 / jakarta / Boot 4 only ("레시피가 무엇을 바꿀지 모르니"), all 32 handlers out,
critical review findings only, restricted script API, advisories guide-only, the flow replaced on a branch (v1 = tag
`company-v1`). Plan and status table: `docs/v2/PLAN-v2.md`.

| Deliverable | Where | Status |
|---|---|---|
| Step 0 — contracts: `Phase.TRANSFORM`, `StepKind.REVIEW`, `DecisionKind.SCRIPT`, `ScriptMeta` / `ScriptRunResult` / `ScriptProposal` / `StructureReview`, script fields on attempts and KB records (schema 3), `ScriptRunnerLike` / `ScriptStoreLike` / `FixerLike.propose_script` / `StructureReviewerLike`, config `script.*` / `review.*`, v2 defaults | `55d776e`; `docs/INTERFACES.md` "v2 — flow-v2" | done |
| Step 1 — S script runtime (`sbmig/script`: static check, `python -I` harness, helper API `p`, timeout + tree kill); K script KB (the script KB module of that step — replaced by `sbmig/errors/cases.py`, catalog action `script`, `sbmig kb scripts …`, `reviews.jsonl`); F `LLMFixer.propose_script` + prompts + request-matched replay; R `sbmig/review` + report "Structure review"; P v2 planner; L case clusters (L2), ladder reuse → augment → new, rollback before the next try, scoring + credit, tracker fields | `cb9a3b1` | done |
| Root causes first + file-overlap deferral (a missing dependency no longer costs one LLM call per symbol) | `50e9a49` | done |
| Step 2 — every fixture on the v2 flow with replayed scripts; reuse (pure-java → java6-legacy, shared KB) and augment (boot2-fix-failures) scenarios; review scripts fix MS949 encoding, binary resources under filtering, a wrong BOM; e2e keys `structure_review` / `scripts` / `kb.after` | `43d8b36` | done — real Maven **32/32** (29 build, 3 intended BLOCKED) |
| Step 4 — v1 code deleted (handlers, recipe rules, pre-emptive planning, library / project / KB recipes, harvest, ledger, symbols, patch replay, SEARCH/REPLACE fixer, advisory recipe policy, v1 config keys / models / CLI commands); pom-change deferral; refined case keys for coarse `build` / `other` errors; notes reach script prompts again; example adapter ported | this commit | done — offline tests **2,032** |
| Step 3 — docs: design doc + deck, ARCHITECTURE / ERROR-HANDLING / RECIPES / ADVISORIES / FLEET / ADAPTERS / RUNBOOK / INTERFACES, KB map, README, demos (`scripts/demo-kb`, `scripts/fleet-demo.sh`), fixture READMEs | next commits | done |
| Step 5 — company trial vs `company-v1` (LLM calls, time, success rate on real projects) | — | the user |

## Status — 2026-10-27, v2.1d (dependency version policy: "메이저를 올리지 마라")

Company run: SiteMesh 2 (`opensymphony:sitemesh`, javax) made the LLM add `org.sitemesh:sitemesh:3.2.1` and port the
filter to `ConfigurableSiteMeshFilter`; the build passed, the runtime (decorators.xml, JSP decorator tags) is unverified
— the 3.2.1 jar has no `com.opensymphony.*` class. User decisions: the LLM never raises a major version or swaps a
library on its own (same-major jakarta release first — SiteMesh 2.6.0 is one); library knowledge is **injected by
people** in `<kb>/libraries.yml`, no redeploy per library; a major upgrade is **not blocked** (the build must pass) but
leaves an operator guide ("이런이런 거 바꿨으니 운영자가 꼭 확인"). Contract: `docs/INTERFACES.md` "v2.1d".

| Deliverable | Where | Status |
|---|---|---|
| Contracts: `DependencyChange` / `VersionCandidate` / `RepositoryVersions` / `OperatorCheck`, `ScriptProposal.verify`, `FixTry` / `FixAttempt` / `StructureReview` / `RunReport` fields, `FixContext.library_hints`, `VerifyGuideLike`, `libraries.*` + `build.repository_url` / `repository_timeout_seconds`, `JakartaLibrary.allow_major` / `source` | `f363222`, `tests/core/test_v21d_contracts.py` | done |
| V — `sbmig/build/repo_versions.py` (settings mirror / `build.repository_url` / Central → `maven-metadata.xml`, candidate poms → jakarta ✓ / javax, min Java; local repository fallback; two failures in a row → no more calls this run), `sbmig/build/depchanges.py` (pom diff → major / minor / added / removed / replaced incl. `<parent>` and plugins, property-resolved; `apply_table`, `still_applied`, `synthesized_guide` ko / en), `jakarta_libraries.py` company merge (`<kb>/libraries.yml`, mtime-aware), `Workspace.file_at`, `knowledge/libraries/libraries.company.example.yml` | this commit | done |
| P — prompt rule 14 + `<verify>` (`script_system_v1.md`, user template, `verify_system_v1.md`), parser `ParsedScript.verify`, "Dependency versions" section from `ctx.library_hints`, `LLMFixer.verify_guide` (one call, `last_verify_usage`), review prompt policy + `<verify>` | this commit | done |
| L — `_library_hints` (errors' artifacts / owner classes → table + repository facts → prompt + INFO `의존성 버전 조회:`), read-back after every applied try and the review commit (`major_upgrades`, guide = `<verify>` → `verify_guide` → synthesized; WARNING `메이저 업그레이드: … — 운영자 확인 필요`), error list (`메이저 변경:` / `운영자 확인:`, `⚠ 메이저 업그레이드 N`), `report.operator_checks` (kept changes only), Handover block "운영자 확인 필요 (메이저 업그레이드 N건)" first, `SBMIG-RESULT … major=<n>`, flag `major-upgrade` (attention) | this commit | done |
| PM — `LazyFixer` forwards `verify_guide` / usage, `FixTry.verify_source`, root offline guard for the repository lookup in tests | this commit | done |
| Pending (the user) | — | `DB/` SQL directories: stay at the root (default) or move into `{name}-back/src/main/resources` — decided with the business team; the company KB's SiteMesh 3.2.1 case folder: delete + `sbmig kb reindex` |

## Status — 2026-10-28, v2.1e (KB learning records: why a script failed, as-is / to-be code)

User (2026-10-27): "비슷한 케이스는 스크립트로 고치고 실패하면 개선 버전을 만드는데 **왜 실패했는지 이유도 json 에**, 성공 카운트도;
코드 수정은 코드화 가망이 희박하지만 **as-is / to-be 코드**가 있으면 나중에 써먹는다; 사람이 같이 개선하는 에이전트" — snippets
whole, not capped ("사람이 보는 거면 40줄 고정 안 해도"). Contract: `docs/INTERFACES.md` "v2.1e".

| Deliverable | Where | Status |
|---|---|---|
| Contracts: `EditHunk` / `EditNote.hunks`, `ScriptRun` / `CaseScript.parent` / `reason` / `last_failure` / `runs`, `errors.snippet_lines` 0 / `errors.script_runs` 30 | `fa19ae6`, `tests/core/test_v21e_contracts.py` | done |
| N — `sbmig/script/notes.py` hunks from the diff (`hunks_from_diff`, `attach_hunks`, notes carry as-is / to-be), `ErrorList` keeps + masks them (report copies without), `note_block` for `kb errors show` / `cases show`, review notes too | this commit | done |
| K — `CaseStore.add_script(parent, reason)` / `credit(reason, round, n, errors_*, files)` → `ScriptRun` history + `last_failure`, loop reasons (`_run_reason`), `kb reindex` rebuilds runs + backfills hunks from `errors.jsonl`, `cases show` / `cases.md` views, KB import merges lineage | this commit | done |
| PM — adapter `**optional` pass-through, package exports, blocked-flow test (v2.1d call order) | this commit | done |
| v2.1f (2026-10-28) — an error resolved by `build` without a try names the same-round try that changed its file / its module's pom (`ErrorEntry.resolved_by`, `build ← <case> r<round> try <n>` in errors.md / report / cases.md / `kb cases show`); `kb reindex` backfills old records | this commit | done |
| v2.1g (2026-10-28) — static resources all reach the front module: files of a `<resource>` dir inside the web root stay on the comp classpath AND are copied to `front_static_dir` at their web path (`layout.front_copy_resource_dirs`); non-config WEB-INF files keep their path under the front jar's `META-INF/resources/WEB-INF/` | this commit | done |

## Status — 2026-10-28, 한국어 주석 (handover comments for the business team)

User (2026-10-28): "현업이 코드에다가 한국어 주석들을 좀 달아달래 — 인수인계 받으면 다음 사람도 보면서 해야 하니까". Every
module under `sbmig/` (121 files) now opens with a Korean block (summary, place in the flow, entry points, invariants),
every public class / function and the public methods carry Korean first in their docstring, and inline Korean comments
say *why*; the English originals are kept verbatim (checked per docstring against the previous commit). Convention +
terminology: `docs/v2/CODE-COMMENTS-KO.md`; package map: `sbmig/__init__.py`; findings from reading every file:
the handover findings list of 2026-10-28 (in git history) (26 suspected bugs / policy questions, dead config keys, stale English text).

| Deliverable | Where | Status |
|---|---|---|
| Convention (Korean first, English kept, "why" comments, terminology table) + exemplar | `docs/v2/CODE-COMMENTS-KO.md`, `sbmig/kb/store.py` | done |
| Korean comments in all 121 modules (+5,547 Korean lines; code identical by AST, only four redundant `pass` lines dropped) | `sbmig/**` | done |
| `--help` of every Typer command shows the Korean summary (`sbmig`, `kb`, `fleet`, `advisories`, `recipes`) | `sbmig/cli.py`, `*/cli.py`, `plan/catalog_cli.py` | done |
| Drift test: module docstring starts in Korean, every public top-level definition has Korean | `tests/docs/test_korean_comments.py` | done |
| Findings for the user to decide (A1 EUC-KR pom skipped — reproduced; A2 highest-major verdict; A3 review call limit 2 vs 3; …) | the handover findings list of 2026-10-28 (in git history) | pending (the user) |
| Not covered: prompt `.md` files, YAML (`config/`, `knowledge/`), tests, `coding/`, `web/static/index.html` | — | by request |

## Status — 2026-10-28, v2.1h (JSP javax → jakarta + the fixes from the handover read)

User decisions on the handover findings list of 2026-10-28 (in git history): "A1 은 고쳐야겠고, A2 는 일단 이대로, A3 구조 검토는 3회로 맞추자,
A4 는 뭐가 문제인지 잘 모르겠어(설명 후 결정), A5 JSP 도 javax → jakarta 로 변경, 버그가 있는 것들은 일단 고치자".
Contract: `docs/INTERFACES.md` "v2.1h".

| Deliverable | Where | Status |
|---|---|---|
| Contracts: `layout.jsp_jakarta_rename`, `RestructureResult.jsp_jakarta_files / _refs / _renamed`, `LLMRole` + `verify_guide`, `GAV.parse` long form (A26), `llm.provider` class default `company` (A6) | `sbmig/core/{config,interfaces,models}.py`, `config/default.yml` | done |
| A5 — `sbmig/restructure/jsp_jakarta.py` (`rename_jsp_javax`, `rename_jsp_files`: the analyzer's code regions + package table, strings / comments / taglib URIs untouched, own encoding + line ends kept, idempotent) hooked at the end of `Restructurer.apply` in every mode (note `JSP javax → jakarta: N files, M references`, commit `restructure: JSP javax -> jakarta`; off → follow-up `JSP javax references not renamed (layout.jsp_jakarta_rename: false): N files`); A24 `jsp_moved` counts moved JSPs only; `PomEditor` decodes with `pom_parser.pom_encoding`, parses without the declaration, saves with `xml_codec(declared)` (MS949 / x-windows-949 / EUC-KR + 똠 round-trip) | `sbmig/restructure/`, `tests/restructure/test_jsp_jakarta.py`, `test_pom_editor_encodings.py`, e2e post-check `servlet-nonstandard-dirs` (`report.jsp` → `jakarta.servlet.http.HttpSession`) | done |
| A1 — `pom_parser.pom_encoding / xml_codec / xml_without_declaration / read_pom_text` (BOM → strict UTF-8 → declared encoding incl. Java names `x-windows-949` → workspace candidates; EUC-KR family → cp949), `parse_pom_text` strips the declaration (also bytes), `edges.system_dependencies` / `source_scanner._xml_root` / `webxml._parse_root` share it; A25 unique service names | `sbmig/analyze/`, `tests/analyze/` | done |
| A7 (nested-pom project folders listed; a folder with no pom logged `left out`), A8 (missing input → `skipped` for every row this run would start; success rows kept), A9 (`llm_calls` / tokens / cost add up every attempt, other per-run numbers cleared per attempt; progress line `(all attempts N)`), A10 (`_FifoTurns`: uploads start in order), A11 (`::ffff:127.x` loopback) | `sbmig/fleet/`, `sbmig/web/`, `docs/FLEET.md` | done |
| A12 / A13 (`write_report` passes `cfg`; placeholder files from the same inventory), A14 (`script.reuse_versions` honoured: `stored_next` — next stored version only when every reuse of this run failed; improved / partial → augment), A20 (target from `cfg.target`: "Spring Boot 4.1.0"), A21 (role `verify_guide` typed; replay `replay_role: verify_guide`), A23 (the review's LLM calls on the first fixed critical issue only), A5 report side (step note `restructure.apply: JSP javax → jakarta: …` → "What we changed"; Handover `JSP javax references remain (N files)` unless a follow-up already says so; i18n), A3 docs (review calls 2 → 3: review + format retry + apply-failure retry; also `docs/kb-map/*`) | `sbmig/report/`, `sbmig/triage/`, `sbmig/fix/`, `sbmig/llm/`, `sbmig/loop/orchestrator.py`, `docs/ADAPTERS.md`, KB-AND-FLOW (removed; `agent-doc/04-cases-scripts-kb.md` covers it) | done |
| A15 / A16 (`_backfill_entries` → `(hunks, fixers)`, reset per `recount`, attribution independent of the hunk import; `kb reindex` prints `… H entr(ies) given as-is/to-be hunks, F build-resolved entr(ies) given a probable fixer`), A17 (`_next_version` shared by `add_script` / `merge_from`, unlisted `fix_v*.py` never overwritten), A18 (`activate` falls back to the run id like `credit`), A19 (`cases pin`: exact id or unique 4+ prefix, unknown id → exit 1 unless `--create`), A22 (`_Guarded` drops unsupported keywords by signature before the one call; a TypeError inside the callee is never retried) | `sbmig/errors/`, `sbmig/kb/`, `sbmig/loop/entries.py` | done |
| A4 — user: "C로 가자" → documented shape `fn(ws, edits, *, cfg, errors=None)` + `fixloop.call_edit_applier` passes `errors` only when the signature takes it | `sbmig/loop/fixloop.py`, `docs/ADAPTERS.md`, `tests/loop/test_v21h_edit_applier.py` | done |
| Pending (the user) | — | §B dead code / unread keys; `fixloop.py` `try_notes` / `verify_guide` still use the old TypeError-retry pattern (same shape as A22, not in scope) |

## Status — 2026-10-29, flow deck for the business contact

(The `fix.mode: script | edits` switch built in the same round, v2.1i, was removed in v2.1z — see that table.)

| Deliverable | Where | Status |
|---|---|---|
| Deck for the business contact (user, 2026-10-29: "사람이 읽는다고 생각하고… 전체 workflow 흐름도 하나랑 각 스텝별로 어떤식으로 돌아가는지와 루프 설명정도만"): 10 slides — the whole flow in one picture (titled boxes: bold title + short description), intake / analysis, plan / transform, why errors come in waves, restructure / review, the fix loop round, how one error gets fixed, the build is the judge, the KB reuse; no versions, keys, CLI, report or config slides; the four flow pictures are native PowerPoint shapes (user: "도형으로 만들어서 내가 수정 가능하게" — `node` / `seg` / `route` helpers in the build script), no image files; the unused `diagrams/v2-*` and `flow-*` sources were removed, the 37-slide design variant stays in history (`a4c3827`) | `docs/migration-agent/migration-agent.pptx`, `scripts/handbook/build_migration_agent_deck.js` | done |

## Status — 2026-10-29, v2.1j (Ant projects: pom.xml synthesized at intake)

User: "우리 ant 프로젝트도 maven 으로 변경 후 마이그레이션이 되도록 요청하시는데 … 앤트도 메이븐으로 변경하고 진행 할 수 있도록
수정하자". Contract: `docs/INTERFACES.md` "v2.1j". Trees with neither pom.xml nor build.xml stay rejected (2026-10-23).

| Deliverable | Where | Status |
|---|---|---|
| Contracts: `IntakeConfig` (`intake.*`), `JarCoordinate`, `PomSynthesis`, `RunReport.pom_synthesis` | `sbmig/core/`, `config/default.yml` | done |
| Analyzer: `describe_ant` (build.xml with properties, javac / war / jar tasks, classpaths, notes for untranslatable tasks), `resolve_jar` ladder (pom.properties → name table + `<kb>/jar_names.yml` → sha1 Nexus 3 / Central), `mark_used`, `synthesize_pom` (war / jar pom, source roots + build-helper, resources, war plugin 3.4.0 + `warSourceExcludes`, provided container APIs, system-scope unknown jars copied to `<root>/lib/` with `${maven.multiModuleProjectDirectory}`), `BuildToolDetection.ant_build_file`; a real `mvn clean package` of the synthesized pom passes | `sbmig/analyze/ant.py`, `jar_coords.py`, `build_tool.py`, `edges.py`, `tests/analyze/test_ant_synthesis.py` (19), `test_jar_coords.py` (27) | done |
| Intake wiring + report: `_synthesize_ant_pom` after the snapshot commit, commit `intake: pom.xml synthesized from build.xml`, journal, flags `pom-synthesized` / `jar-coordinates-unknown` (attention), INFO line, Handover block with `install-file` commands, "What we changed" line, i18n, `inventory --help` wording | `sbmig/loop/orchestrator.py`, `sbmig/report/{handover,markdown,i18n,result_line}.py`, `sbmig/cli.py`, `tests/loop/test_v21j_ant_intake.py`, `tests/report/test_v21j_ant_report.py` | done |
| Docs: CLAUDE.md company constraints, KB-AND-FLOW §1 note, RUNBOOK "Ant 프로젝트", deck ① 접수 wording | — | done |
| e2e fixture `ant-webapp` (build.xml + WebContent + stub jars + a real compiled unknown jar) through the whole flow | `fixtures/projects/ant-webapp/` | see the row below |

## Status — 2026-10-29, v2.1k (rootless trees: single-top aggregator, reactor de-duplication)

User: a company project (no root pom; `APP/pom.xml` aggregating `../DEV`, `./EAR`, `./BATCH`; `DEV` WAR on `../STATIC`; `DB/`)
ended with `Project … is duplicated in the reactor` after 3 LLM script augments; "루트 디렉토리 아래에 APP 디렉토리 하나만 있는
경우도 성공 못했어 — 루트에 pom 생성조차 안 되었고". Contract: `docs/INTERFACES.md` "v2.1k".

| Deliverable | Where | Status |
|---|---|---|
| Planner: aggregator also for a single top, `..\DEV` normalised, `{name}` from the listed poms + modules, unrelated groups → exit 3 `no-root-pom` at analyze (MSA excepted) | `sbmig/analyze/aggregator.py`, `sbmig/loop/orchestrator.py`, `tests/analyze/test_aggregator.py` | done |
| Reactor de-duplication at intake (`reactor_duplicates` / `dedupe_reactor`, non-root listings removed, commit + flag `reactor-duplicate-removed` + follow-up) | `sbmig/analyze/aggregator.py`, `sbmig/loop/orchestrator.py`, `tests/analyze/test_reactor_duplicates.py`, `tests/loop/test_v21k_reactor_dedupe.py` | done |
| Safety net: `BlockReason.REACTOR_DUPLICATE`, policy 0 → BLOCKED without an LLM call, suggestion in Korean | `sbmig/core/models.py`, `config/default.yml`, `sbmig/triage/blocked.py`, `sbmig/loop/blocked_registry.py`, `tests/triage/test_v21k_reactor_duplicate.py` | done |
| e2e `sibling-aggregator-dup` (company shape) + `servlet-nonstandard-dirs` PASS on real Maven; full offline suite 2,464 | `fixtures/projects/sibling-aggregator-dup/` | done |
| Pending (the user) | — | the company PC's commit (the APP+DEV aggregator seen there does not reproduce on HEAD — an older build or a path difference); delete the useless stored case for the reactor error in the company KB + `sbmig kb reindex` |


## Status — 2026-10-30, v2.1l (dependency versions: carried over from the as-is build, never guessed; gated Security chain)

User: Boot / MSA company runs and a Spring Framework 6.2.12 run ended after rounds of "add a dependency" answers, the last ones
"정책상 버전을 추정하여 추가할 수 없습니다"; "기존 pom.xml 에 쓰고 있는 것들은 전부 가져와서 넣어 주고 버전을 맞춰야 할 텐데".
Root cause: v1's `carry-over-managed-version` / `missing-dependency-version` handlers (infrastructure, not error fixes) were deleted with
the 32 handlers in v2 step 4 (`748fd0f`) and nothing took their job; rule 14 forbade the LLM to guess. Decisions (user): fix it; the LLM
structure review keeps checking the result against the company rules; Security recipes only for projects that use Spring Security
("쓰는 경우만"); Spring Cloud needs nothing (inside the Boot umbrella); MSA non-Boot WAR services stay pom-only until real projects are
checked. Contract + as-built: `docs/INTERFACES.md` "v2.1l".

| Deliverable | Where | Status |
|---|---|---|
| Restructure pins the as-is versions (`_pin_asis_versions` before `_drop_managed_versions`, four call sites; kept only when the new chain's effective pom could be captured; `versions_pinned` / `versions_unknown`, Error-list row, journal `versions_pinned`, review material) | `sbmig/restructure/restructurer.py`, `sbmig/loop/orchestrator.py` (`asis_effective` param, pom-verify row), `sbmig/core/interfaces.py`, `sbmig/review/inputs.py`, `tests/restructure/test_v21l_pin_versions.py`, `tests/loop/test_v21l_restructure_versions.py` | done (agent, 22 tests) |
| Fix loop: `VersionResolver` (managed → as-is → repository → unknown), `_fill_versions` after every applied try, zero-LLM `sbmig-version` try for `missing_version` cases, prompt facts `as-is build:` / `new parent chain:`, rule 14 "leave unknown versions null" | `sbmig/loop/fixloop.py`, `sbmig/core/models.py` (`TrySource`), `sbmig/fix/prompts/script_system_v1.md`, `tests/loop/test_v21l_versions.py` | done (agent, 20 tests) |
| Spring Security chain `6_0 … 6_5, 7_0` as the default `spring_security_7` set (planner gate: analyzer library `spring-security`, `spring_legacy` only) | `sbmig/core/config.py`, `config/default.yml`, `knowledge/recipes/catalog.yml` (`sets:` of the 7 existing entries), `docs/RECIPES.md`, tests `test_v2_contracts` / `test_planner` / `test_advisor` | done |
| e2e fixture `legacy-external-parent` (as-is parent = local stand-in `fixtures/libs/legacy-parent` managing commons-text / commons-csv) | `fixtures/projects/legacy-external-parent/`, `fixtures/libs/legacy-parent/`, `fixtures/libs/install.sh`, `tests/fixtures/test_fixture_projects.py` | PASS on real Maven: both versions pinned, BUILD SUCCESS, 1 LLM call (review), Handover ⚠ carried over |
| e2e regression: `spring5-security-batch` (the Security chain now converts `WebSecurityConfig` itself → 8 scripts instead of 9, 9 LLM calls; expected.json / README updated), `sibling-aggregator-dup`, `legacy-role-parents` (boot_pom), `boot2`, `msa` | `out/e2e/summary.md` | all PASS |
| Docs: CLAUDE.md, ERROR-HANDLING X8, KB-AND-FLOW §7.1 (Korean), RECIPES, INTERFACES as-built | — | done |
| `/code-review medium` on the diff: 10 findings → 7 fixed (unknown entries resolved from the repository before the AFTER capture so one unknown no longer undoes every pin; managed-before-direct as-is lookup; no capture when nothing pinned; kept-newer pins reported as pins; zero-LLM try after the deferral + `_version_deferral`; `_version_tried` only after a successful apply, cap 3 failed applies; planner docstring), 3 recorded as follow-ups (newest-any-major for added deps = policy, duplicated helpers, raw-byte idempotency check) | `docs/INTERFACES.md` "v2.1l" → As built | done |
| Offline suite | `python -m pytest -m "not integration"` | **2,525 passed**, 45 deselected (after the review fixes; was 2,464 before v2.1l) |
| Open (the user) | — | company data for the Boot / MSA failures and for the Spring Framework 6.2.12 project that kept `DEV/pom.xml` (report.md `\| Case \|` + `plan: restructure:` note); retest from an empty KB; MSA non-Boot WAR services; the known limit of `_fill_versions` without the post-restructure capture (INTERFACES "As built") |

## Status — 2026-10-30, v2.1m (binary files under resource filtering: `nonFilteredFileExtensions` written by sbmig)

User: with an empty KB a project whose filtered resources hold `.dmdb` files (and webfonts etc.) failed in maven-resources-plugin's
copy; the LLM wrote three different scripts for the same error and hit the cap ("3회로는 너무 부족", now 15 at the company). v1's
handler E12 had fixed this pre-emptively; v2 step 4 deleted it. Contract + as-built: `docs/INTERFACES.md` "v2.1m".

| Deliverable | Where | Status |
|---|---|---|
| Shared rule: plan (analyzer scan: known extensions + binary content, includes / excludes) + apply through `PomEditor` + reactive targets | `sbmig/restructure/resources_filtering.py`, `tests/restructure/test_v21m_resources_filtering.py` | done (agent, 19 tests) |
| Restructure: `_non_filtered_extensions` before `_pin_asis_versions` in layout / boot_pom / msa, `RestructureResult.non_filtered_extensions`, pom-verify row, journal `non_filtered_extensions`, `build.non_filtered_extensions` | `sbmig/restructure/restructurer.py`, `sbmig/core/{config,interfaces}.py`, `config/default.yml`, `sbmig/loop/orchestrator.py` | done (agent, 19 tests) |
| Fix loop: zero-LLM try `sbmig-resources` for the plugin error (after the deferral, like `sbmig-version`) | `sbmig/loop/fixloop.py`, `sbmig/core/models.py` | done (agent, 6 tests; `_pre_tries()` registry shared with `sbmig-version`) |
| e2e fixture `filtered-binary-resources` (filtered `src/main/resources` with `fonts/app.woff2` + `data/items.dmdb`; as-is pins resources plugin 3.1.0, which copies the binaries silently corrupted) | `fixtures/projects/filtered-binary-resources/` | PASS on real Maven: `dmdb, woff2` written into `binres-back/pom.xml`, both binaries byte-identical, `catalog.version` filtered, BUILD SUCCESS, 1 LLM call |
| Docs: CLAUDE.md, ERROR-HANDLING E12, KB-AND-FLOW restructure row, INTERFACES contract | — | done |

## Status — 2026-10-30, v2.1n (optional in-house artifacts applied when a trigger dependency is present)

User: "옵셔널 artifacts.yml 의 의존성에 해당하는 의존성이 pom.xml 에 있으면 그 옵셔널을 적용하는 완화책" (e.g. `hibernate-core` → the
company's JPA starter), next to the existing "used → aligned to the 4.0.0 line". Contract + as-built: `docs/INTERFACES.md` "v2.1n".

| Deliverable | Where | Status |
|---|---|---|
| `ArtifactSpec.when_present` (g:a keys / globs) + `replaces` (default true); `_apply_optional_triggers` before `_bump_optionals` in `_all_poms_pass` (every mode, MSA library roots too); `RestructureResult.optional_added` / `optional_replaced`, pom-verify row, journal `optional_triggers`, Handover reason `optional (trigger: …)`, review lines | `sbmig/core/config.py`, `sbmig/restructure/restructurer.py`, `sbmig/core/interfaces.py`, `sbmig/loop/orchestrator.py`, `sbmig/report/handover.py`, `sbmig/review/inputs.py`, `tests/restructure/test_v21n_optional_triggers.py` | done (agent, 21 tests) |
| Company example (`when_present` / `replaces` documented) | `config/artifacts.example.yml` | done |
| e2e: `legacy-external-parent` gains the trigger scenario (commons-lang3 added next to commons-text, `replaces: false`) | `fixtures/projects/legacy-external-parent/{sbmig.e2e.yml,expected.json}` | PASS on real Maven (commons-lang3 3.17.0 added to `extparent-back/pom.xml`, journal `optional_triggers`, Handover "optional (trigger: commons-text)"); 10-fixture e2e subset all PASS |
| Note | — | `optional_version_policy: floor` keeps an as-is version newer than the configured one; `pin` forces the configured version (the user decides per company yml) |
| Offline suite after v2.1m + v2.1n | `python -m pytest -m "not integration"` | **2,578 passed**, 45 deselected (was 2,525 after v2.1l) |

## Status — 2026-10-30, v2.1o (no build before the restructure; Boot BOM facts without Maven; as-is version properties)

User: migrated poms showed Boot `4.0.9` (OpenRewrite's `4.0.x`) or the as-is `2.5.15` although the company parent carries 4.1.0 /
Spring 7.0.8 — "Boot 레시피 실행 다 하고 구조화를 다 한 후에 빌드를 시작해야 맞을 거 같다". Contract + as-built: `docs/INTERFACES.md` "v2.1o".

| Deliverable | Where | Status |
|---|---|---|
| `plan.compile_after_rewrite` (default **false**: rewrite → restructure → review → verify.build, no compile on the half-migrated tree; `true` = the v2.1 step); plan note either way; existing plan tests keep the v2.1 order through an autouse fixture, one test for the default | `sbmig/core/config.py`, `config/default.yml`, `sbmig/plan/planner.py`, `tests/plan/conftest.py`, `tests/plan/test_planner.py` | done |
| `sbmig/build/boot_bom.py` — `BootBomFacts` from `spring-boot-dependencies:<target>` (+ its imported BOMs, one level) via the local repo / repository; `as_capture()` | `sbmig/build/boot_bom.py`, `tests/build/test_boot_bom.py` | done (agent, 7 tests) |
| Restructure: BOM facts as the fallback managed source for `_drop_managed_versions` and the v2.1l pins when the capture is missing (no undo then); `_drop_bom_property_overrides` removes as-is `<properties>` that override the parent chain's Boot BOM properties (`spring-boot.version=2.5.15` …), kept when still referenced; `layout.drop_bom_property_overrides`; `RestructureResult.bom_properties_removed`; pom-verify rows; journal `bom_property_overrides` | `sbmig/restructure/restructurer.py`, `sbmig/core/{config,interfaces}.py`, `sbmig/loop/orchestrator.py`, `tests/restructure/test_v21o_bom_facts.py` | done (agent, 9 tests; property names from the BOM facts; + `version_properties_removed` for properties left unused by the version drop) |
| Docs: KB-AND-FLOW (`transform.compile` row), BREAKPOINTS, CLAUDE.md flow line, INTERFACES contract | — | done |
| `openrewrite.recipes.spring_framework_7` = `UpgradeSpringFramework_7_0` as a default set for `spring_legacy` (user: "넣는 게 좋을 것 같아"); catalog `sets`; plan / advisor / contract tests updated | `sbmig/core/config.py`, `config/default.yml`, `knowledge/recipes/catalog.yml`, `docs/RECIPES.md`, `tests/plan/*`, `tests/core/test_v2_contracts.py` | done |
| e2e: full fixture set on the new default (no compile step) + `spring5-security-batch` expectations (the property overrides now removed by the restructure, review critical 0) | `out/e2e/summary.md` | full e2e (36 fixtures) on the new defaults: 32 PASS at once, 4 expectations updated to the new behaviour (`spring5-xml` 0 scripts / 1 LLM — the Framework 7 recipe converts the adapters; `servlet-nonstandard-dirs` and `spring5-security-batch` no review critical / no script — the restructure writes the extensions and removes the overriding properties; `boot2-qlrm-javax` replay gained the `<verify>` block) and the `legacy-external-parent` recipe-raised 7.0.10 fixed in code; rerun of the 10 affected fixtures all PASS |
| Offline suite after v2.1o | `python -m pytest -m "not integration"` | **2,596 passed**, 46 deselected (was 2,578 after v2.1n) |

## Status — 2026-10-30, v2.1p (the company parent chain's facts come from its poms)

User: "layout 을 parent pom 파일에서 읽어 와서 세팅해야 하는 거 아냐? … 고정으로 박으면 이상하지 않아?" / "dmdb 도 하드코딩은 꼼수잖아?"
Contract + as-built: `docs/INTERFACES.md` "v2.1p". The `.dmdb` detection is content-based already (NUL bytes / not decodable), so the
config list stays empty; `optional_version_policy` is moot when the optionals carry `version: null` (the parent manages them).

| Deliverable | Where | Status |
|---|---|---|
| `sbmig/build/parent_chain.py`: facts of the configured parents (`artifacts.parent`, `boot_parent`, `comp_parent`) through their `<parent>` chain and BOM imports — property names (child wins) + managed keys (first definition wins); the Boot BOM added when the chain misses it; `as_capture()` | `sbmig/build/parent_chain.py`, `sbmig/build/boot_bom.py` (shared helpers), `tests/build/test_parent_chain.py` | done (agent; 4 + 16 tests) |
| Restructure uses the chain facts for the fallback managed source and the override names; `layout.parent_property_names` default `[]` (escape hatch); journal `parent_chain_facts`; pom-verify row names the defining pom | `sbmig/restructure/restructurer.py`, `sbmig/core/config.py`, `config/default.yml`, `sbmig/loop/orchestrator.py`, `tests/restructure/test_v21o_bom_facts.py` | done (agent; 4 + 16 tests) |
| Docs: CLAUDE.md, INTERFACES | — | done |
| Verification | offline suite + e2e subset | e2e 8 fixtures (legacy-external-parent, spring5-security-batch, boot2, legacy-role-parents, msa, filtered-binary-resources, company-boot-single, boot2-qlrm-javax) all PASS; offline suite **2,598 passed**, 46 deselected |

## Status — 2026-10-30, v2.1q (embedded Tomcat wording; LLM-pinned managed versions removed)

| Deliverable | Where | Status |
|---|---|---|
| Executable-WAR wording (embedded Tomcat first, external as the alternative) in the restructure follow-ups + CLAUDE.md; verified by running the e2e WAR with `java -jar` (servlet + JSP 200) | `sbmig/restructure/restructurer.py`, `tests/restructure/test_{ear_sibling_poms,merge_internal_overlays,company_layout}.py`, `CLAUDE.md` | done |
| `_fill_versions` removes an explicit version the LLM wrote on an ADDED dependency the chain manages (spring-webmvc 7.0.0 → managed) | `sbmig/loop/fixloop.py`, `tests/loop/test_v21l_versions.py` | done (agent, 4 tests; the parent-chain facts are also the loop's step-1 fallback when the post-restructure capture is missing) |
| Verification | offline suite + e2e subset | e2e 7 fixtures (sibling-aggregator-dup, ear-sibling-poms, servlet-war-overlay, company-servlet-jsp, boot2-qlrm-javax, legacy-external-parent, boot2-fix-failures) all PASS; offline suite **2,608 passed**, 46 deselected |

## Status — 2026-10-30, v2.1r (Windows file locks on `target/`: retry the build, never ask the LLM)

User: a company run showed `Error assembling WAR … FileSystemException … 다른 프로세스가 파일을 사용 중` build after build, the loop asked the
LLM 15 times (한도 도달 → BLOCKED), and the final build passed once the lock was gone. Contract + as-built: `docs/INTERFACES.md` "v2.1r".

| Deliverable | Where | Status |
|---|---|---|
| Maven runner: file-lock patterns (`knowledge/config/build_env_errors.yml` + built-in) → wait `build.file_lock_retry_wait_s`, rerun up to `build.file_lock_retries`, journal `build_file_lock_retry` | `sbmig/build/runner.py`, `sbmig/core/config.py`, `config/default.yml`, `tests/build/test_runner_file_lock.py` | done (agent; 4 + 4 + 1 tests; `error_stage()` None for a lock so no false regression) |
| Triage: `BlockReason.FILE_LOCK`, `loop.blocked_policy.file_lock: 0`, Korean suggestion, `attn=infra:file-lock` | `sbmig/triage/blocked.py`, `sbmig/core/models.py`, `sbmig/report/{result_line,i18n}.py`, `tests/triage/test_v21r_file_lock.py` | done (agent; 4 + 4 + 1 tests; `error_stage()` None for a lock so no false regression) |
| Verification | offline suite + e2e subset | same run as v2.1q: e2e 7 fixtures PASS; offline suite **2,608 passed**, 46 deselected |

## Status — 2026-10-30, v2.1s (a version the new chain does not manage follows the TARGET Boot BOM; warning when the parent chain has no Boot BOM)

Company journal (78c2f2c): `parent_chain_facts … poms: 5, managed: 1872, properties: 206, boot_bom_added: true, unreadable: []` — the
company parent chain (xxx-parent → boot-jar / comp-jar) imports no Spring Boot BOM, so `spring-boot.version` is a property without effect
and the migrated poms keep mixed explicit Boot versions; a pin row read `jakarta.servlet-api 4.0.3 ← as-is managed by …` where the to-be
line (Boot 4.1, Servlet 6.1) should win ("as-is 를 보면 안 되고 to-be 를 봐야 해"). Contract + as-built: `docs/INTERFACES.md` "v2.1s".

| Deliverable | Where | Status |
|---|---|---|
| Resolution order: chain-managed → target Boot BOM (`boot-bom`, as-is kept when newer) → as-is → repository → unknown, in the restructure pins and in the loop's `VersionResolver`; rows / journal name the BOM | `sbmig/restructure/restructurer.py`, `sbmig/build/parent_chain.py` (`managed_by_chain`), `sbmig/loop/fixloop.py`, tests | done (agents; 7 restructure/report tests + 3 loop tests) |
| Warning `parent-chain-no-boot-bom` (flag, note, journal, Handover's first follow-up in Korean, `attn=`) when `parent_manages_spring_boot` is true but the chain carries no Boot BOM | `sbmig/restructure/restructurer.py`, `sbmig/report/{handover,result_line,i18n}.py` | done (agents; 7 restructure/report tests + 3 loop tests) |
| Company decision (the user / the parent's owners): add `spring-boot-dependencies:${spring-boot.version}` (import) to base-parent, or set `parent_manages_spring_boot: false` until then | company artifacts yml / base-parent | open |
| Verification | offline suite + e2e subset | e2e 8 fixtures (legacy-external-parent, spring5-security-batch, boot2, legacy-role-parents, msa, company-boot-single, boot2-qlrm-javax, filtered-binary-resources) all PASS; offline suite **2,617 passed**, 46 deselected (the one failure was the loop's `chain_own_managed` field-name test, fixed right after — `tests/loop` rerun green) |

## Status — 2026-10-30, v2.1t (BOM imports and in-house versions reference the parent chain's own properties)

User (no rights on base-parent; property names confirmed: `spring-boot.version`, `spring-framework.version`, `spring-cloud.version`,
`spring-data.version`): "어차피 에이전트 기동할 때 pom.xml 리드 가능하잖아? 그걸 불러와서 세팅하면 더 유연하지 않을까 … 사내 라이브러리 버전은 네이밍이랑
변할 수 있으니까 … 안 되면 spring 쪽만". Contract: `docs/INTERFACES.md` "v2.1t".

| Deliverable | Where | Status |
|---|---|---|
| `artifacts.parent_manages_spring_boot: auto` (chain facts decide), Boot BOM import with `${spring-boot.version}` (chain property, literal only as the last resort), Spring Cloud BOM import when used (`${spring-cloud.version}` / `knowledge/config/spring_cloud_bom.yml` pairing), in-house mandatory / optional versions as `${<artifact>.version}` when the chain defines it | `sbmig/restructure/restructurer.py`, `sbmig/core/config.py`, `config/{default,artifacts.example}.yml`, `knowledge/config/spring_cloud_bom.yml`, `fixtures/libs/legacy-parent`, `tests/restructure/test_v21t_bom_imports.py` | done (agent, 13 tests; Cloud pairing verified 4.1 → 2025.1.4) |
| Loop: chain `*.version` properties as prompt facts, rule 14 "`${property}` instead of a literal", `_fill_versions` writes `${prop}` for added in-house dependencies | `sbmig/loop/fixloop.py`, `sbmig/fix/prompts/*.md`, tests | done (agent, 4 tests) |
| Verification | offline suite + e2e subset | e2e: first run caught `boot2` writing `${lombok.version}` from the Boot BOM's properties → rule narrowed to company-defined properties; rerun of boot2, legacy-external-parent, msa-shared-lib, company-boot-single, boot2-cloud-legacy, spring5-security-batch all PASS; offline suite **2,640 passed**, 46 deselected |

## Status — 2026-10-31, v2.1u … v2.1y (the prompt-review follow-through, one weekend round)

User: "쭉 일자로 진행하자! 주말에 해서 월요일에 가서 돌려보면 되니까!" after the review the prompt review of 2026-10-31 (in git history) (commit `0051132`).
The seven §7 decisions were taken as PM defaults, each a config switch or a documented rule (table at the top of
`docs/INTERFACES.md` "v2.1u … v2.1y"). Six parallel opus agents on disjoint directories; the PM wrote the shared fields first and
integrated. Contract + "As built": `docs/INTERFACES.md` "v2.1u … v2.1y".

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| v2.1u text | Fix prompts: `{{ target }}` rendered (no version literal in any prompt file, test), rule 8 → `jackson-2-3.md`, rule 10 note `fix-loop:` sections, rule 14 rewritten (2,130 → 1,397 chars, fact order chain → target BOM → as-is → `null`), `<blocked>` instead of the free `<analysis>`-only exit, B-L2 deletions (script prompt 16,978 → 15,918 chars), header `as-is (before sbmig):`, plan-note prefix filter | `sbmig/fix/prompts/*`, `sbmig/fix/fixer.py`, `sbmig/fix/context.py`, `tests/fix/test_v21u_prompts.py` (27) | done (agent P1; tests/fix 217) |
| v2.1u text | Review prompt: executable-WAR packaging rule, MSA rule as the code applies it, mandatory `→ <dependencies>` / `→ <dependencyManagement>` per spec, optional wording v2.1n/t, "version decisions are final", starter line, user prompt asks `<analysis>/<solution>/<edits>` | `sbmig/review/prompts/review_v1.md`, `sbmig/review/inputs.py` | done (agent R) |
| v2.1u text | Notes: W1–W12 + O2–O16 corrected against the local jars, `servlet-to-boot.md` rewritten (executable WAR, A-B1 / A-B2), `boot4-packages.md` split out for every case, `fix-policy.md` deleted, v1 handler wording purged (test), literal versions → `version: null` / Dependency versions, keyword gaps + false positives | `knowledge/notes/**`, `knowledge/libraries/advisories.yml`, `tests/fix/test_v21u_knowledge.py` | done (agent N; `advisories check` OK 67) |
| v2.1v facts | `FixContext.layout_facts` → section "Project after the restructure" (never truncated); `_verdict_line` no `<no_script>`; repository verdicts only for `javax.` cases; chain-/BOM-managed libraries get one line; version / chain-property facts also for located classpath GAVs; `managed artifacts under <group>` for missing packages; other-errors cut at a line; `introduced by script:…` hint; note scoring 3 / 1 and truncation order | `sbmig/loop/layout_facts.py` (new), `sbmig/loop/fixloop.py`, `sbmig/build/repo_versions.py`, `sbmig/fix/context.py`, `tests/loop/test_v21v_y_prompt_facts.py` (19) | done (agents P2 + P1) |
| v2.1v facts | Review: `version_fact_lines` (chain properties, explicit managed versions, Boot artifacts on another line / shadowing properties = critical, container API `compile`, repackaged module as a dependency), Boot rule from the effective value, every new `RestructureResult` field rendered, run notes de-duplicated, `logs/review-input.md`, offline render test | `sbmig/review/inputs.py`, `sbmig/review/reviewer.py`, `tests/review/test_v21v_inputs.py` | done (agent R) |
| v2.1w notes + recipes | `jackson-2-3.md` (rules A–D), `spring-batch-6.md`, Spring 7 removals, Spring Data 1.x → 2+, Security 3/4 encoding, commons-lang 2 / log4j 1 sections; recipe sets `spring_batch_6` / `hibernate_7` (used-only, like Security) and `servlet_jakarta_10` (every `servlet_tomcat`), catalog `sets:` + gates, `recipes check --jars` OK | `knowledge/notes/**`, `sbmig/plan/planner.py`, `sbmig/plan/catalog.py`, `knowledge/recipes/catalog.yml`, `tests/plan/test_v21w_recipe_sets.py` (14), `docs/RECIPES.md` | done (agents N + K; spring5-security-batch 9 → 7 LLM calls) |
| v2.1x conversion | `layout.legacy_context.*` (14 switches): entry XML only + no test XML (D2), overriding / circular properties (D1), byte copy of EUC-KR XML (D3), skipped-filter init-params → Boot properties and `requires` / `otherwise` rows (D4 / D11), JNDI `MIGRATION-TODO` + sentence (D5), `/WEB-INF/…` locations → `classpath:asis-webinf/…` and WEB-INF property files count as definitions (D6), `${profile}` globs when exactly one file matches (D7), default servlet (D8), XML `CommonsMultipartResolver` → `spring.servlet.multipart.*` (D9), `@EnableWebMvc` / `<mvc:resources>` (D10), Handover sentences (D12), as-is `provided` scopes restored (E-M6), webmvc starter by web evidence (E-M9), `project.build.sourceEncoding` written by the restructure (D-M7), stale "external Tomcat" wording | `sbmig/restructure/legacy_context.py` + `legacy_apply.py` (new), `restructurer.py`, `webxml_registrations.py`, templates, `knowledge/config/{web_xml_rules,legacy_context_rules,externalized}.yml`, `sbmig/analyze/properties.py`, `tests/restructure/test_v21x_legacy_context.py` (23), `tests/analyze/test_v21x_properties.py` (4) | done (agent X; tests/restructure + analyze 704) |
| v2.1x fixture | `spring5-legacy-startup` (every pattern of the contract; as-is JDK 8 `-Dfile.encoding=MS949`); `euckr-legacy` now gets its encoding from the restructure (review `ok`) | `fixtures/projects/spring5-legacy-startup/**`, `fixtures/projects/euckr-legacy/**`, `fixtures/projects/README.md` | done (e2e `exit=0 build=ok llm=1 review=ok`, 29 post-checks) |
| v2.1y policy | Declined answers → BLOCKED after `script.max_declines_per_case` (classifier's reason kept, else `needs_owner`; siblings "same cause as …" without a call); idempotency second run → `non_idempotent` versions never reused; review invariant check after the edits (restore + one retry); encoding check per in-project chain; unsupported review issues marked, never applied, never in the Handover; edits-only review (`review.ask_script: false`, prompt 12,403 → 11,431 chars); `issues_not_contain` in `expected.json`; attn code `owner-decision` | `sbmig/loop/fixloop.py`, `sbmig/errors/cases.py`, `sbmig/review/{reviewer,parse,inputs}.py`, `sbmig/report/*`, `scripts/e2e.py`, 9 fixtures' review replays, `tests/loop/test_v21v_y_prompt_facts.py`, `tests/review/test_v21y_review_policy.py`, `tests/report/test_v21y_*.py` | done (agents P2 + R; legacy-ibatis 10 → 2 LLM calls, boot2-javax-lib 5 → 3, missing-artifact 3 → 2) |
| Verification | offline suite + real-Maven e2e (all fixtures) | `scripts/e2e.sh`, `out/e2e/summary.md` | offline **2,786 passed**, 47 deselected; e2e **37/37 PASS** (34 build, 3 intended BLOCKED: boot2-javax-lib / missing-artifact / legacy-ibatis — now 3 / 2 / 2 LLM calls); `recipes check --jars` OK (43), `advisories check` OK (67) |

Integration notes: the PM applied the agents' requests in shared files (`CaseScript.non_idempotent`, `issues_not_contain` in the fixture
schema, the orchestrator's unsupported-issue note and the two new pom-verify rows, the new fixture in the fixture lists, the synthetic
blocked-scenario report of `tests/fixtures/test_e2e_script.py` aligned with the declined flow). Known limits: no fixture calls a removed
Servlet 6 API or native Hibernate (the two new recipe sets are covered by unit tests only); the e2e corpus still lacks Sitemesh / Tiles and
a `WebApplicationInitializer` fixture beyond the sentences `spring5-legacy-startup` asserts.

## Status — 2026-11-02, v2.1z (the v2.1i switches removed, generous ladder caps, reactor artifactIds masked in case keys)

User (2026-11-02): the token-comparison switches go (`fix.mode: edits`, `--no-kb`); the ladder caps are set generously and lowered
later ("여유롭게 잡고 진행하다가 점차 줄여가는 방식"); a case key must not carry a project's module name. Four parallel agents on disjoint
directories (A ladder, B switches, C docs, D case keys); the PM integrates. Contract + "As built": `docs/INTERFACES.md` "v2.1z".

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| Switches removed | `fix.mode` / `fix.edits_max_asks_per_case` deleted (`fix:` keeps `plugin` / `plugin_options`), `FixContext.fix_mode` / `RunReport.fix_mode` deleted, edits-mode ladder (`plan_edits_step`, `edits_llm_limit`, `edits:<case>#<n>` labels) gone; `migrate(kb=False)` and `NullKnowledgeBase` stay, the script ladder's `llm-edit` (answer without a script) stays | `sbmig/core/`, `sbmig/triage/`, `sbmig/loop/fixloop.py`, `sbmig/fix/`, `sbmig/report/` | done |
| Switches removed (operators) | `sbmig run --fix-mode` / `--no-kb`, `sbmig fleet run --fix-mode` / `--no-kb`, `fleet-config.json` `overrides.fix.mode` / `no_kb`, the fleet `settings:` note / summary header, web `POST /api/runs?fix_mode=&no_kb=` + the two checkboxes + the run-row fields, the report's `fix mode` line, ` fix=<mode>` in `SBMIG-RESULT` | `sbmig/cli.py`, `sbmig/fleet/`, `sbmig/web/`, `sbmig/report/result_line.py` | done |
| Ladder caps | `script.max_augments_per_case` 3 → **15** and augment steps only; new `script.max_llm_tries_per_case` **20** (new + augment, then BLOCKED `repeated_failure`); used-up augments → a fresh `new`; both plain caps (0 = never); `ScriptStep.augment_limit`; log lines `(3/20, 보강 2/15, v2 기준)` / `보강 한도(15) 소진 → … (17/20)` / `한도 도달 (저장본 1 + LLM 20회)` | `sbmig/core/config.py`, `config/default.yml`, `sbmig/triage/{scripts,decide}.py`, `sbmig/loop/fixloop.py` | done |
| Reactor masking | every reactor artifactId of the log (`< g:a >` headers, `@ <artifactId>` mojo markers, `on project <a>`) masked as `<module>` in L1 / L2 (`set_reactor_modules`, replaced per parse, seeded from the pom tree via `reactor_artifact_ids_from_poms`; the error's own module always, other names only when artifactId-like — separator / digit / uppercase —, ≥ 3 chars and not in the stoplist of ordinary words; longest first); `enforcer\|requirejavaversion: pricing-core must be built with` → `… <module> must be built with` | `sbmig/build/signatures.py`, `sbmig/build/log_parser.py`, `sbmig/build/runner.py` | done |
| Review follow-ups (same day) | two read-only opus reviews of `7674d61` (state / records / compatibility; loop logic / masking): no script-mode path cut, old run files load; fixed — `FixContext.fix_mode` / `previous_edits` read-only compat properties, `load_config` warnings for the removed keys and the changed `max_augments_per_case` meaning, `fleet resume` names dropped switches, own module always masked + artifactId-like rule + pom-tree seeding, escalation from the third ask (fresh `new`s after the augments too), cap-0 wording, restored rule-14 / usage-section test guards, stale comments; contract: INTERFACES "Review follow-ups (v2.1z)" | `sbmig/core/{interfaces,config}.py`, `sbmig/fleet/cli.py`, `sbmig/build/{signatures,log_parser,runner}.py`, `sbmig/rewrite/runner.py`, `sbmig/cli.py`, `sbmig/loop/fixloop.py`, `sbmig/triage/scripts.py`, tests | done |
| Docs | INTERFACES "v2.1z" (+ "removed in v2.1z" note on v2.1i, v2 ladder rows annotated), this table, CLAUDE.md ladder / follow-ups, README, CASE-AND-STATE-KO §A.4 / A.8 / A.9 / A.11 / A.12 / A.14 / B, KB-AND-FLOW §2 (KB matching findings) / §5 / §6, RUNBOOK §0.5, FLEET, PLAN-v2.1 limits row | `docs/**`, `CLAUDE.md`, `README.md` | done (agent C) |
| Rootless tree, lone aggregator (user bug, same day) | `APP/pom.xml` aggregating `./WEB` / `./EAR` beside an unlisted, unlinked pom (`APP/BATCH`, `DEV/…`) aborted `no-root-pom` ("top-level poms not linked"); now the only aggregator among the top poms is the root — linked tops join it, the rest are left out and named in the Handover (`poms left out of the generated root (…)`); ≥ 2 unlinked aggregators still stop with a reason naming them; fixture `rootless-unlisted-module` | `sbmig/analyze/aggregator.py`, `sbmig/loop/orchestrator.py` (`_intake_aggregator`), `tests/analyze/test_aggregator.py`, `fixtures/projects/rootless-unlisted-module/` | done |
| Hollow reactor (user bug, same day, v2.1z-c) | a WAR / jar reactor whose declared source · resource · web roots hold no sources while the tree holds them elsewhere (`APP/WEB/pom.xml` packaging a JDeveloper workspace in `DEV/`, static files in `STATIC/`) used to end as `success` with pom.xml / web.xml moved and nothing migrated; `sbmig/analyze/hollow.py` counts java / JSP / web files inside the poms' roots (defaults + `<sourceDirectory>` / `<resources>` / `warSourceDirectory` / `<webResources>`, `${…}` from the in-repo parent chain, unresolved expressions recorded, test roots and build output ignored, no directory name interpreted) vs outside; `hollow` → flag `hollow-reactor`, journal `hollow_reactor`, Handover first line (`the Maven reactor compiles no sources: …`, Korean via PATTERNS), success false, exit 2, `attn=hollow-reactor`; `sources_outside` (more java outside than inside) → `sources-outside-reactor` + follow-up only; fixture `hollow-reactor` | `sbmig/analyze/hollow.py`, `sbmig/loop/orchestrator.py` (`_check_hollow`, success rule), `sbmig/report/{result_line,markdown,handover,i18n}.py`, `tests/analyze/test_hollow.py`, `tests/loop/test_hollow_reactor.py`, `fixtures/projects/hollow-reactor/` | done |
| ADF projects are not converted (business decision, same day, v2.1z-d) | about ten of the company's first fifty are Oracle JDeveloper / ADF (`DEV/s10` with 1,546 java, `s10.jpr`, `adfm.xml`); such a run must end with **"ADF 프로젝트라 변환이 불가능합니다"** and nothing else is planned. Strict, auditable decision (`sbmig/analyze/adf.py`): four evidence families — `bc4j` (BC4J XML in the `bc4j` namespace), `java` (`oracle.jbo|adf|binding` imports), `model` (`adfm.xml` / `DataBindings.cpx` / `*PageDef.xml`), `faces` (ADF Faces pages with the `adf/faces` namespace, `adfc-config.xml`, bounded flows in the controller namespace) — **two or more present → rejected** (`is_adf`), one → `adf-traces` (note, the run goes on), `.jpr` names / `adf-config.xml` are hints only; `target/`, VCS / IDE dirs ignored, archives never opened. `ProjectProfile.adf` (`AdfSummary`: families, evidence paths per family (capped), counts: entities + tables, VOs, AMs, pageDefs, task flows / views, ADF pages, java total / on ADF, by directory). `intake.adf_policy: stop` (default) ends the run at analyze (exit 3, flag `adf-project`, journal `adf_project` with the evidence, Handover first line, `## ADF sizing` / `## ADF 규모` with "판정 근거 / evidence", `attn=adf-project`, no Maven / LLM call); `continue` = report only, the run goes on (not recommended); `sbmig inventory` prints the same block; fixture `adf-jdev` (all four families) | `sbmig/analyze/adf.py`, `sbmig/core/{models,config}.py`, `sbmig/analyze/{analyzer,webapp_inventory}.py`, `sbmig/loop/orchestrator.py`, `sbmig/report/{markdown,handover,i18n,result_line,inventory}.py`, `sbmig/cli.py`, tests, `fixtures/projects/adf-jdev/` | done |
| jakarta build discovery (v2.1z-e, user, same day) | a commercial javax library the LLM declared "no jakarta build" for had `2.0.5-jakarta` in Nexus under the same coordinates — the run's lookup had fallen back to `~/.m2` silently and asked one mirror only. Now: the repository SET (explicit `build.repository_url` first; then the settings mirrors by Maven's `mirrorOf` rules, active-profile / pom repositories unless mirrored, the global settings, Central), per-URL outcomes (`urls_tried`, `remote repositories unreadable: …` in hints / Handover), discovery of jakarta builds (same coordinates incl. higher majors verified by a `-jakarta` qualifier / pom / bounded jar scan, table `jakarta_key`, Nexus search by stem, sibling-name probes `grid8-jakarta` / `grid9` / `com.example.grid9:grid9`), owner-class → dependency fallbacks (package tokens, local jars) with `library_mapped` / `library_unmapped` / `library_lookup` journal events, the zero-LLM pre-try **`sbmig-jakarta`** (a higher major applied as the one justified major change, ⚠ operator line with sbmig's guide), a "no jakarta build" decline rejected when a build was found, the search record on the blocked item, `sbmig repo-probe`; `libraries.discover_jakarta_builds: false` is the kill switch (v2.1d behaviour); fixture `servlet-javax-grid` + libs `grid8` — `boot2-javax-lib` pins the switch off in its `sbmig.e2e.yml` (its local libs hold jakarta builds 2.0.0 / 3.0.0 that the pre-try would otherwise apply; it keeps the decline → BLOCKED path under test) | `sbmig/build/{jakarta_discovery,repo_versions}.py`, `sbmig/loop/fixloop.py`, `sbmig/core/{config,models,jakarta_libraries}.py`, `sbmig/cli.py`, `sbmig/report/i18n.py`, `knowledge/`, `fixtures/libs/grid8`, `fixtures/projects/servlet-javax-grid`, tests | done |
| Ranked javax owners (first diagnosis card) | the blocked suggestion / dependency mapping used the FIRST javax hit's owner (`org.slf4j.Logger`), not the vendor class that requires javax (`DEXT5Handler`-like); hits are ranked (javax-requiring first, neutral logging / JDK / Spring last), `BlockedCandidate.owner_classes` carries all, the loop maps through them in order | `sbmig/triage/blocked.py`, `sbmig/loop/fixloop.py`, `tests/triage/test_blocked.py` | done |
| Oscillation limit (user, same day) | the A↔B toggle guard blocked a `FilterConfig` case after 2 toggles while the ladder allows 20 asks; the threshold (hard-coded 2) is now `loop.oscillation_limit` (default 2; the company raises it in its yml — `oscillation_window` is the comparison range, not the limit) | `sbmig/core/config.py`, `config/default.yml`, `sbmig/loop/fixloop.py`, `tests/loop/test_blocked_flow.py` | done |
| Stray pom copies (user bug, 2026-11-03, v2.1z-h) | the first error after a good run of company projects: the input zip held `boot/bin/` — a whole copy of the boot module (src, .project, pom.xml, same coordinates); the pom scan read it as a project pom, the structure review registered it as an "unlisted module" (`review: fix critical structure issue (1)`) and Maven refused the reactor (`Project 'xxx-boot:1.0.0-SNAPSHOT' is duplicated in the reactor` → `reactor_duplicate`, 0 LLM tries, run over). Three layers: `stray_pom_copies` (an UNLISTED pom whose g:a equals another pom's, nested under it or beside a reactor-reachable one) is dropped from `parse_poms` with a `pom ignored (stray copy)` warning, so analysis / aggregator / review / restructure / Handover agree; the intake (`_intake_stray_poms`, first in `_intake_layout`) puts the copy's directory into `Workspace.ignored_dirs` (walk / glob / PathView / hollow / ADF scans prune it like `target/`), flag `stray-pom-ignored`, journal `stray_pom_ignored`, one Handover line `pom copy ignored: …` (Korean pattern); the review's invariant check gains rule (e) `reactor_duplicate_lines` — an edit that lists a copy puts two reactor poms on one g:a → the edit is restored and the LLM told why. Nothing is deleted or committed. | `sbmig/analyze/pom_parser.py` (`StrayPom`, `stray_pom_copies`, `find_stray_pom_copies`, `_read_raw_poms`, `find_pom_files` honours `ws.is_ignored`), `sbmig/core/workspace.py` + `sbmig/analyze/analyzer.py` (`ignored_dirs`, `is_ignored`), `sbmig/analyze/hollow.py`, `sbmig/analyze/adf.py`, `sbmig/loop/orchestrator.py` (`_intake_stray_poms`, `stray_pom_followup`, `STRAY_POM_TAIL`), `sbmig/review/inputs.py` (`reactor_duplicate_lines`), `sbmig/report/markdown.py` + `i18n.py`; fixture `boot-stray-pom-copy`; tests `tests/analyze/test_stray_pom_copies.py`, `tests/loop/test_stray_pom_copy.py` | done |
| Bundled jars (company card 2026-11-04, v2.1z-i) | the in-house LLM's diagnosis card, class (d) sbmig bug: a `spring_legacy` WAR kept vendor crypto / SSO jars in `src/main/webapp/WEB-INF/lib/` (no pom.properties, declared by no pom); the IDE build saw them, Maven never did; the restructure moved the folder into the back module, the build failed with `package com….crypto.seed does not exist`, and the fix LLM — never told the jars exist — declined for lack of coordinates → BLOCKED `needs_owner` (8 items) although the classes sat in the project. Now: analyze scans every `*.jar` in the tree that no pom declares as `system` (content-based, no folder rule; `intake.bundled_jars`) → `profile.bundled_jars`, flag `bundled-jars`, journal `bundled_jars`, `logs/bundled-jars.json`, report section "Bundled jars (declared by no pom)"; the fix loop's zero-LLM pre-try `sbmig-bundled` (before `sbmig-jakarta`) wires a jar a `package … does not exist` / `cannot find symbol` case needs — a plain dependency when the jar's own pom.properties coordinates are in the repository set, else copied to `<module>/lib/<name>`, `system` scope at `${project.basedir}/lib/<name>` with placeholder coordinates (never guessed) and `includeSystemScope` on the boot module's spring-boot-maven-plugin (journal `bundled_jar_wired`, Handover "bundled jar `<name>` … publish it to Nexus and replace the entry"); the LLM is told the fact ("the project bundles `<jar>` which provides package `<p>`") and a coordinates / missing-library decline while a bundled jar provides the package is rejected. | `sbmig/analyze/bundled_jars.py`, `sbmig/restructure/system_jars.py` (`wire_bundled_jar`, `ensure_include_system_scope`, `bundled_jar_followup`), `sbmig/loop/fixloop.py` (`SBMIG_BUNDLED_SOURCE`, `_bundled_targets`, `_bundled_attempt`, `_package_facts`, `_decline_contradiction`), `sbmig/loop/orchestrator.py`, `sbmig/report/markdown.py` + `i18n.py`, `sbmig/core/{models,config}.py`; fixture `webapp-bundled-jar` (`company-spring5-web` renamed `vault` + `WEB-INF/lib/acme-seed-1.0.jar`; the as-is Maven build fails by design, BUILD_MATRIX `needs=fails`) | built (offline suite green; real-Maven e2e PASS: webapp-bundled-jar, company-spring5-web, ant-webapp, company-servlet-jsp, servlet-nonstandard-dirs) |
| Bundled jars wired at the restructure (user review 2026-11-04, v2.1z-j) | the user's direction: "lib 안의 jar 는 메타데이터 / pom 으로 g:a:v 를 읽어 Nexus 에 물어보고 있으면 import, 없으면 jar 추가" — the v2.1z-i pre-try moves only on a compile error, so runtime-only jars (JDBC drivers, a sitemesh filter in web.xml, taglibs) that the as-is WAR packaged would vanish with the moved web root; now the restructure applies the Ant-intake rule to every `profile.bundled_jars` entry before the first build (`sbmig/restructure/bundled_jars.py`, `layout.wire_bundled_jars`): superseded (the target chain manages the g:a — an old spring-webmvc 4.x is never pinned or wired) / container-API copy / unreferenced (`mark_used`) / already declared → untouched and named; known coordinates the repository has → compile dependency; else `<module>/lib` + system scope + the boot pom's same dependency + `includeSystemScope` + Handover ⚠; `RestructureResult.jars_wired` / `jars_skipped`, journal `bundled_jar_wired` (`stage: restructure` | `loop`) + `bundled_jars_skipped`; the pre-try stays as the safety net and skips a g:a the pom already declares | built (see INTERFACES v2.1z-j As built) |
| Orphan version properties + EOL advisories on blocked items (company re-run 2026-11-04, v2.1z-k) | the boot pom kept as-is `java-version=1.8` / `org.springSecurity-version=4.2.7.RELEASE` (name-based cleanups miss as-is spellings) → value-based orphan rule (`VERSION_LIKE_RE`, unreferenced, chain facts read, switch on); `org.springframework.mobile` blocked with "no jakarta build" only → the blocked line names the EOL advisory + replacement, advisories also match bundled jars, `knowledge/notes/spring-mobile.md` guides the LLM to write the compat-package replacement (no bytecode transform, no old jar) | built (see INTERFACES v2.1z-k) |
| As-is dependencyManagement entries shadowing the chain / imported BOM (company re-run 2026-11-04, v2.1z-l) | role-parent modules receive the as-is root's `<dependencyManagement>`; an own entry wins over the imported Boot BOM, so `spring-security-*:${org.springSecurity-version}` (4.2.7) shadowed 7.x and kept its properties alive; the version cleanup now removes own management entries the chain / imported BOM manages at an equal or newer line (same gte rule; BOM imports, newer pins, protected, system untouched); the review's Company rules name the Spring families' chain properties and call a pin on another line critical | built (see INTERFACES v2.1z-l) |
| In-house GPT agent gateway (user, 2026-11-04, v2.1z-m) | `llm.gateway: agent` sends `{model: <LLM_ASSET_ID>, messages, stream: false, async: false, params: {role: <LLM_MODEL / LLM_ESCALATION_MODEL = build_error_fixer / escalation_fixer>}, session_id, trace_id, max_tokens, temperature}` (no thread_id yet); `TokenManager` exchanges the app token (`LLM_TOKEN_URL`, `LLM_APP_TOKEN` else `LLM_API_KEY`) for an access token, refreshed 5 min before expiry or after a 401; `sbmig llm-probe` shows the exchange; legacy gateway unchanged | built (see INTERFACES v2.1z-m) |
| Session id from the gateway, EOL replacements as direct edits, obsolete Spring artifacts (user, 2026-11-04, v2.1z-n) | no `session_id` sent — the gateway's one is read into `LLMResponse.session_id`; a Spring-Mobile-like replacement is project code → prompt rule 12 / the note ask for `<no_script>` + `<edits>` (recorded as edits in the report / case history, no script), capped by `script.max_edit_tries_per_case` (4) instead of 20 asks; `knowledge/notes/spring-removed-artifacts.md` (spring-dao & co. do not exist on the target line: remove, migrate) and `VersionResolver` never pins an unmanaged `org.springframework*` artifact from the repository | built (see INTERFACES v2.1z-n) |
| Gateway sessions: thread_id deprecated, continuation = the returned session_id sent back (user, 2026-11-04, v2.1z-o) | plumbing only: `CompanyClient.payload` sends `session_id` when the caller passes `metadata["session_id"]` (the case thread will), the answer's id is kept on `LLMResponse` / the `llm-NNNN.json` record / the fixer transcript / `ScriptProposal.session_id` / `FixAttempt.llm_session_id`; the thread mode itself waits for three answers (delta vs whole history in a continued session, session TTL, billing of earlier turns) | built (plumbing; design open — INTERFACES v2.1z-o) |
| Case thread (agreed 2026-11-02/03, built 2026-11-04, v2.1z-p) | `llm.case_thread` (default off; agent gateway): the first ask of a case opens a gateway session with the full prompt, every augment of the case continues it with the DELTA only (the base script's result, the errors now, their sources, poms, version facts — no system prompt / header / rules / base code), context and feedback rounds send one message in the session, a fresh new / another case / a stored base = a new session; a rejected continuation (4xx) falls back to the full prompt (`llm.thread_fallback_full`); every turn logs `sent chars vs prompt_tokens` so the company can see whether the history is re-billed | built (see INTERFACES v2.1z-p); to be switched on after the company's first measured run |
| Containers / Kubernetes (teammate's draft reviewed, 2026-11-04, v2.1z-r) | `deploy/`: ONE image (Python 3.11 + JDK 21 + Maven + git, deps read from pyproject.toml, code at /app with PYTHONPATH, UID 1000, `sbmig serve` = uvicorn one worker), PVCs for /data and ~/.m2, ConfigMap (company.yml with container paths: kb.dir /data/kb-v2, settings.xml), Secret (.env equivalent incl. SBMIG_WEB_TOKEN), Deployment (1 replica, Recreate, tcp probes, 6–8 GiB for -Xmx4g), Service, a Job example; the draft's WEB_API_TOKEN / image-local KB / duplicated dependency list / python-multipart corrected | built (image built and smoke-tested locally) |
| Per-run build hooks (user, 2026-11-04, v2.1z-s) | `build.setup_command` / `build.teardown_command` run once around a run with SBMIG_RUN_ID / SBMIG_RUN_DIR / SBMIG_PROJECT_DIR (a failing setup aborts, a failing teardown warns; journal `build_hook`) — generic hooks; the exec-into-a-builder layout they were made for was removed in v2.1z-u | built |
| Infra team's one-Job-per-request model (guide 2026-11-05, v2.1z-t) | sbmig as the Job pod's program: `deploy/docker/run-job.sh` (source in by git / zip / mount, KB in from its git repo, `sbmig run`, results out: project branch `sbmig/<run id>` pushed to the source repo, report / logs to a result repo or RESULT_PUSH_CMD, KB pushed back; exit 0 when a report exists), `deploy/k8s/80-build-job.template.yaml` (their CHANGE_ME points, emptyDir workspace, 4 h deadline), `deploy/k8s/submit-job.sh` (agent side: can-i, dry-run=server, create, logs -f, SBMIG-RESULT); README §6 names the three gaps — KB persistence (git repo or PVC), ~/.m2 per Job, the Agent role (CLI model now, web dispatch later) | built; entrypoint dry-run locally on a fixture |
| deploy/ trimmed + Korean comments (user, 2026-11-04, v2.1z-u) | the exec-into-a-builder layout files removed (superseded by the Job model); two shapes remain — web-UI agent (10–50) and one Job per request (20, 30, 80 + run-job.sh + submit-job.sh); all comments in deploy/ Korean; README rewritten around the two shapes with the three decisions for the 11-05 meeting | built |
| Korean config comments + `agent-doc/` pack (user, 2026-11-04, v2.1z-v) | comments of config/default.yml, artifacts.example.yml, artifacts.local-e2e.yml, llm-anthropic.yml, llm-plugin.example.yml, settings.nexus.example.xml rewritten as Korean explanations (what the value decides / who changes it when / what happens; no version tags; keys and values byte-identical by yaml equality); `agent-doc/` = 12 Korean files for the in-house LLMs (README index + rules, 00 overview, 01 repo map, 02 flow, 03 run/debug/logs, 04 cases/scripts/KB, 05 LLM gateway/prompts, 06 company rules, 07 config/knowledge, 08 conventions/tests, 09 deploy/ops, 10 history/open items) guarded by tests/docs/test_agent_doc.py; the operating model corrected (project owners upload a zip in the web UI — never the CLI) and the target Kubernetes design written up for the 11-05 infra meeting: `sbmig serve` gets an execution mode (in-process | k8s Job), the web pod is the guide's Agent, one build Job per upload runs run-job.sh, zip by one-time download URL, results POSTed back, `deploy/k8s/45-web-rbac.yaml` = the web pod's minimum permissions (deploy/README.md §3: diagram, two-pod table, exists / to-build table, six decisions, 발언용 요약) — the dispatch mode itself was built on 2026-11-05 (`sbmig serve --mode k8s-job`) | built |
| dead key `build.pom_repositories` named (user's artifacts.yml still had `keep`, 2026-11-04) | the v1 X9 key (`keep | remove`, strip handler) was silently ignored since v2 step 4 — `_warn_removed_keys` now logs `config: build.pom_repositories=… is ignored since v2` pointing at the settings.xml catch-all mirror; RUNBOOK §0.1 paragraph replaced; test | built |
| Web UI redesigned for the project owners (user, 2026-11-05, v2.1z-w) | "프론트부분 클로드 디자인 사용해서 … 파란색이 회사 메인 컬러라 블루 계열로 깔끔하게 html css js로만 … 아티팩트야 어차피 하나 고정일거니까 표시 안해줘도 … 파일 업로드 할 수 있는 창이랑 드래그앤드롭 … 리포트 파일이랑 압축된 변환 파일을 받을 수 있는 버튼 … 로그 … 너무 쌓이니까 사이트가 엄청 버벅이더라": `sbmig/web/static/index.html` rewritten (one file, HTML + CSS + JS, company blue, no web font / CDN): the drop zone is the page, `마이그레이션 시작`, the run card with a stage rail (intake → analyze → plan → one dot per planned phase → finalize; a phase that ends `ok=false` shows ✗) and 진행 기록 / 로그 tabs, the result card with `보고서 받기` (report.md) / `변환된 프로젝트 받기` (result.zip) buttons + the other files as links + 보고서 미리보기, 지난 실행 collapsed; the config files are the server's choice (`sbmig serve --config` / `SBMIG_WEB_CONFIGS` / `artifacts.yml` / `artifacts.local-e2e.yml`; `GET /api/configs.default`, `POST /api/runs` without `configs`), the list + LLM / stop_after only under 고급 설정. The log lag: lines go into a ring buffer (20,000), ≤ 1,500 rendered per animation frame and only while the tab is visible, DEBUG hidden by default, the full file by link. Verified in a browser (Playwright): landing, file chosen, a real pure-java run under JDK 21 with the fake LLM (rail, tabs, result buttons, 10 blocked shown), the JDK-25 preflight abort | `sbmig/web/static/index.html`, `sbmig/web/{app,runs}.py`, `sbmig/cli.py` (`serve --config`), `deploy/k8s/40-deployment.yaml` (`SBMIG_WEB_CONFIGS=company.yml`), `deploy/README.md` §2, `agent-doc/03-run-debug-and-logs.md`, `agent-doc/09-deploy-and-ops.md`, `tests/web/test_app.py` (+2) | done |
| Case thread: a gateway session keeps its model (user, 2026-11-05, v2.1z-x) | the company's gateway cannot change the model inside an open session; the ladder's escalation (third ask / stall) switched `params.role` while `llm.case_thread` continued the base session → the model a session runs on travels with its id (`ScriptProposal.session_model` → `FixAttempt.llm_session_model` → `ScriptBase.session_model`) and `propose_script` continues a session only on the same model, else the full prompt opens a new one (INFO line `case thread for …: the model changes`); no escalation model configured = same model = same session | done (INTERFACES v2.1z-x; `tests/fix/test_fix_thread.py` +4) |
| Inherited POM problems name the parent pom (company run, 2026-11-05, v2.1z-y) | `spring-dao … is missing` came back after 24 script versions: the version-less dependency sat in the root pom, Maven reports the inherited problem per child module with `@ <parent gav>, <parent pom>, line N`, and the parser filed the error under the child pom → the script edited the wrong pom; now `_pom_location` takes the file (when the tail has a path) and the line / column from the tail for every POM problem; signatures unchanged | done (INTERFACES v2.1z-y; parser tests +3). Open: per-artifact L2 for missing-version cases (KB impact) |
| A pom fix that uncovers the next stage is not a regression; global settings behind `build.mvn` (company run, 2026-11-05, v2.1z-z) | the real cause of the 24 spring-dao versions: the script removed the stage-0 pom problem, the build advanced to dependency resolution and showed the SSO jar's `Could not find artifact` for the first time, and the structural-regression rule reverted the fix every round → `_uncovered_stage` (targets all gone + new structural errors all of a later stage = uncovered, scored normally, one note); the repository lookup now reads `<build.mvn installation>/conf/settings.xml` (the company PC keeps Maven off PATH; `repo-probe` had shown no Nexus) | done (INTERFACES v2.1z-z; loop tests +2, repo tests +1) |
| Verification | offline suite + real-Maven e2e | `scripts/e2e.sh`, `out/e2e/summary.md` | offline **2,735 passed**, 47 deselected (after the review follow-ups; 2,729 at `7674d61`, 2,786 before v2.1z — the v2.1i tests are gone); e2e **37/37 PASS** twice (at `7674d61` and again after the review follow-ups; 34 build, 3 intended BLOCKED: boot2-javax-lib, missing-artifact, legacy-ibatis) — the only expectation that moved: `enforcer-java8-werror`'s replay / `expected.json` re-keyed from case `630b997bc5` to `8b30df5c0c` (`pricing-core` → `<module>`), exactly the id change the masking contract predicts |

Open items (the PM's KB-matching review, 2026-11-02 — proposed, not built):
(a) **Rule changes orphan stored cases.** The case id is a hash of the L2 string, so every change of `sbmig/build/signatures.py` /
`sbmig/triage/cluster.py` (6 commits since `company-v1`, last 2026-10-27; v2.1z is the 7th) orphans the stored cases of the old rule;
`sbmig kb reindex` only recounts the stored `l2` and never re-derives it. Proposed: `sbmig kb reindex --resign` — re-derive the L2 from
each record's stored `raw`, move the case folder to the new id, keep an alias of the old id.
(b) **The opposite risk — one key, different problems.** `compile|cannot_find_symbol|<simple name>` merges different problems that share a
common method name (`save`, `keySet`, `findAll` seen in the e2e KB). Changing that key needs (a) first, or every such case is orphaned.
(c) **Verified fine.** The id formula is identical in `sbmig.errors.common` / `sbmig.triage.cluster` / the store; coarse keys are refined
once per build (`refine_build`) before the error list, the clusters, the scoring and the blocked registry; e2e evidence: 59 case
folders, 455 KB entries, 450 run reports, zero id inconsistencies. javac messages stay English on Korean Windows (OpenJDK localises
javac only for ja / zh); OS-text differences (Windows `\` paths masked from one backslash, posix from two) only matter when a KB from
macOS is merged into the company's.

## Status — 2026-11-06, v2.1z-aa (replacement notes: no library block, no accepted decline — company run spring-mobile)

User (2026-11-06): "spring device 쪽 파일 만들고 유틸 클래스까지만 만들고 호출부에 적용을 안 한 뒤, 다시 에러가 나니까 이미 blocked 라고 skip" —
the log: two LLM answers, the second a decline (`declined 1/1`), then `blocked (external_javax_api) … the LLM declined` and
`blocked (needs_owner): same cause as …` for the neighbours; the compat classes had been written under
`org.springframework.mobile.device` itself. Contract + "As built": `docs/INTERFACES.md` "v2.1z-aa".

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| Replacement notes | `NoteEntry.replacement` (`replacement: true` in front matter / `index.yml`), `replacement_notes()`, `note_text()` = errors + the files' import lines | `sbmig/fix/context.py`, `sbmig/triage/blocked.py`, `knowledge/notes/spring-mobile.md` + `index.yml` | done |
| No library block for a noted library | X1 / X2 candidate + matching note → `loop.blocked_policy` not applied (rationale names the note); `Triager.attach_run(notes=…)`, `BuildFixLoop._knowledge_notes()` | `sbmig/triage/decide.py`, `sbmig/triage/triager.py`, `sbmig/loop/fixloop.py` | done |
| Decline rejected, edits applied | `_note_contradiction` first in `_decline_contradiction`; a rejected decline that carries edits / a script is applied as an ordinary answer (`decline_rejected.applied`) | `sbmig/loop/fixloop.py` | done |
| The note's three new rules | never `<blocked>`; compat classes under the project's package, never `org.springframework.mobile.*`; one answer = files + imports + pom | `knowledge/notes/spring-mobile.md`, `config/default.yml` comments | done |
| Tests | `tests/triage/test_blocked.py`, `tests/loop/test_v21z_jakarta.py` (2), `tests/fix/test_fix_notes.py`; loop + triage + fix + docs + kb + report 1,266 passed | — | done |

## Status — 2026-11-09, deploy: the company cluster's values in the manifests

User (2026-11-09): the namespace is `agent`, the StorageClass is `nfs-csi` (NFS CSI driver → ReadWriteMany), and the infra team will push the
image to their own registry after all (2026-11-06 we had heard there was none). Manifests only — no contract change.

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| Namespace | `namespace: agent` on every resource (PVCs, ConfigMaps, Secrets, Deployment, Service, RBAC, both Job templates) — `kubectl apply -f` without `-n`, the later commands with `-n agent` | `deploy/k8s/*.yaml`, `deploy/README.md` §2 | done |
| Storage | both PVCs `ReadWriteMany` + `storageClassName: nfs-csi`; NFS notes (uid 1000 squash, `actimeo=1` for the UI tail, `.m2` slow on NFS) | `deploy/k8s/10-storage.yaml`, README §3 | done |
| Registry again | `image: CHANGE_ME_REGISTRY/sbmig:CHANGE_ME_TAG` + `imagePullPolicy: IfNotPresent` in the Deployment and both Job templates; `imagePullSecrets` comment on all three; §1.1 (node import) kept as the alternative; `save-image.sh` prints both paths | `deploy/k8s/40-*`, `80-*`, `81-*`, `deploy/docker/save-image.sh`, README §1 | done |
| Still to fill | the pushed image's full name (both files, same value) and whether pull needs a Secret | — | waiting for the infra team |
| Docs | `agent-doc/09-deploy-and-ops.md` §4 paragraph | — | done |
| kubeconfig access (v2.1z-ab) | the infra team's temporary manifest mounts a kubeconfig Secret at `/etc/kube/config` instead of a ServiceAccount → `K8sClient.from_kubeconfig` / `connect()` (`KUBECONFIG` first, else in-cluster); `k8s-job` degrades to `local-job` only without both | `sbmig/web/k8s.py`, `sbmig/web/runs.py`, tests | done |
| Job template as a ConfigMap | the image's template keeps its placeholders → `sbmig-job-template` ConfigMap at `/templates`, `SBMIG_JOB_TEMPLATE`; a missing file is a readable run failure; `.dockerignore` keeps `deploy/k8s/` (only the filled Secret out) | `deploy/k8s/40-deployment.yaml`, `.dockerignore`, README §3 | done |
| hostAliases placeholders | the manifest pinned the gateway host the cluster DNS cannot resolve — commented `CHANGE_ME_IP` / `CHANGE_ME_GATEWAY_HOST` in the Deployment and the Job template | `deploy/k8s/40-*`, `81-*` | done |
| One config file | the company edits only `artifacts.yml` (user) → ConfigMap key / mount / `SBMIG_WEB_CONFIGS` / Job `SBMIG_CONFIG` all say `artifacts.yml` (was `company.yml`) | `deploy/k8s/20-*`, `40-*`, `80-*`, README, ENV.md, agent-doc 03/06/07/09 | done |
| Windows / closed-network build | `.gitattributes` pins `*.sh` / Dockerfile / yaml to LF; the Dockerfile strips CR and chmods `deploy/docker/*.sh` after COPY; `APT_MIRROR` build arg beside `PYTHON_IMAGE` / `PIP_INDEX_URL`; README §1 PowerShell lines + build-arg table. Verified: amd64 image rebuilt from the changed Dockerfile (JDK 21.0.13, Maven 3.9.9, script LF + 755, template present), tar 651 MB | `.gitattributes`, `deploy/docker/Dockerfile`, `deploy/README.md` | done |
| Company Worker contract (photos of `worker_contract.py`, 2026-11-09) | the colleague's Worker rejects shared config with raw LLM recording, unresolved `${VAR}`, secret interpolation or credential values, and requires `loop.engine: graph`, basename config names, kb.dir outside the request dir, Maven settings that reference credentials → `llm.record_dir` / `LLM_RECORD_DIR` commented out in the ConfigMap, ENV.md / README qualified, `automountServiceAccountToken: false` on both Job templates. Their k8s.py has no KUBECONFIG handling → v2.1z-ab stands (expect a merge conflict in k8s.py / runs.py) | `deploy/k8s/20-*`, `80-*`, `81-*`, `deploy/ENV.md`, `deploy/README.md` | done |
| Worker template contract (photos of `worker_template` / `worker_secret_bindings`) | `81-web-job.template.yaml`: no `envFrom` — explicit `valueFrom` per variable (ConfigMap keys optional, secrets via `secretKeyRef`), no `LLM_RECORD_DIR` / `SBMIG_WEB_TOKEN`, header lists the rules; Secret example `immutable: true` | `deploy/k8s/81-*`, `30-secret.example.yaml`, README §3 | done |

## Status — 2026-11-09 (evening), v2.1z-ac: the deployment team's spec built in flow-v2

User: the company's deployment engineer had an AI write a Main/Worker hardening (persistent queue, ownership, hash pinning, result
verification, secret scrubbing) and left on holiday; it is unverified, the closed network cannot export it, and deployment matters more
than whose code it is → "저분이 했던 프롬프트대로만 우리가 작업해서 push, 배포 잡고". Contract + "As built": `docs/INTERFACES.md` "v2.1z-ac".

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| File contract | `RequestRecord` / `ControlState` / `JobStatus`, atomic writes, digests, secret names, `verify_request` | `sbmig/web/contract.py`, `tests/web/test_contract.py` | done |
| Python Worker | `python -m sbmig.web.worker`: pinned-input verification (refuses with exit 3), `sbmig run`, redaction, attempt-aware `job-status.json`, raw LLM records off by default | `sbmig/web/worker.py`, `sbmig/web/redact.py`, `tests/web/test_worker.py`, `test_redact.py` | done |
| Main hardening | intent-before-create + adoption on 409 / transport errors, control states on disk, restart recovery (`recover()`), owner labels + refuse foreign deletes + wait for Missing, verified results only, startup validation of template + RBAC (`validate_worker_template`, `can_i`), NFS grace for a late status file | `sbmig/web/runs.py`, `sbmig/web/k8s.py`, `sbmig/web/localjob.py`, `tests/web/test_jobmode_hardening.py` (+ adjusted job-mode tests) | done |
| Manifests / docs | template command → Worker, no revision annotation, immutable Secret, ENV rows, README §3 "Main 이 지키는 것", run-state contract doc, agent-doc 09, CLAUDE.md | `deploy/`, `docs/v2/JOB-RUN-STATE-CONTRACT-KO.md`, `agent-doc/09-*` | done |
| Not built (the colleague's extras we chose not to adopt) | refusing configs with `llm.plugin` / `fix.plugin` / `build.setup_command` (those are our adapter seams), the Secret revision-file mechanism (Secrets are immutable + versioned by name instead), a separate remediation API | — | decided |
| Verification | full offline suite 3,121 passed; `tests/web` + `tests/deploy` + `tests/docs` with the new tests; amd64 image `sbmig:2026-11-09-2` (tar 651 MB) smoke-tested (`sbmig.web.worker` import + readable no-env error); **kind end-to-end** (real apiserver, RBAC, Job, PVC, the image's Worker) — its first run found the import-time app bug above, fixed and re-run | `out/images/`, scratchpad `kind-e2e/` | done |

## Status — 2026-11-10, deploy: the company config is baked into the image

User: "Configmap에 artifacts.yml을 넣어야해? 이거 어차피 도커 빌드 할 때 파일로 복사 되지 않아?" → "일단 굽자!". The Dockerfile already copies
`config/` into `/app/config`, so the ConfigMap copy was a second, hand-kept twin of the file the migration team tests on the PC.
Contract: `docs/INTERFACES.md` "deploy — the company config is baked into the image".

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| Baked config | ConfigMap `sbmig-config` = `settings.xml` only; the `artifacts.yml` key and its mounts are commented alternatives; `SBMIG_CONFIG=/app/config/artifacts.yml` in 80 | `deploy/k8s/20-*`, `40-*`, `80-*`, `81-*` | done |
| Container paths | literal env overrides per manifest (`SBMIG_BUILD__SETTINGS_FILE` / `JAVA_HOME` / `MVN` / `LOCAL_REPO`, `SBMIG_SCRIPT__PYTHON` in 40 / 80 / 81; `SBMIG_KB__DIR`, `SBMIG_LLM__RECORD_DIR=${LLM_RECORD_DIR:-}` in 40) — a PC-tested yml keeps its Windows paths, env beats yml | `deploy/k8s/40-*`, `80-*`, `81-*` | done |
| `sbmig-env` reaches the Job pod | 81 has no `envFrom` → one `configMapKeyRef {optional: true}` per documented key (LLM values, proxies, the tuning keys); the new test found `HTTP_PROXY` / `HTTPS_PROXY` forwarded but undocumented → documented in the ConfigMap | `deploy/k8s/81-*`, `20-*` | done |
| Build guard | `--build-arg REQUIRE_CONFIG=artifacts.yml`: the build stops when the git-ignored file is not in the context (ASCII message, ARG declared after the app COPY) | `deploy/docker/Dockerfile`, `save-image.sh` | done |
| Secret names | `contract.is_secret_name`: `SBMIG_<A>__<B>` overrides are not secrets (template validator + redaction) — `…__MAX_OUTPUT_TOKENS` was refused as a literal and its value redacted | `sbmig/web/contract.py`, `k8s.py` | done |
| Worker records | `worker.child_environ`: without `SBMIG_WORKER_LLM_RECORDS=1` the record-dir variables do not reach the child `sbmig run` | `sbmig/web/worker.py` | done |
| Docs | README §1 (build + the baked-config block) / §2 (path table, who reads `sbmig-env`) / §3, ENV.md (§6 new, stale `CONFIG_INVALID` paragraph removed), agent-doc 07 / 09, run-state contract §3 / §10, CLAUDE.md | `deploy/`, `agent-doc/`, `docs/` | done |
| Verification | offline suite **3,137 passed** (53 deselected); `tests/deploy` + `tests/web` + `tests/docs` 390 passed; docker (amd64, a scratch context shaped like the company repo — `src/migration-agent/` + `deploy/` + root `.dockerignore`): without `config/artifacts.yml` the build stops with the guard's message; with a PC-style `artifacts.yml` (Windows paths in all seven keys) the image builds, and inside it the config resolves to the container values under the 40 env and under the 81 env + the Worker's `worker-paths.yml` (`llm.record_dir` empty unless the switch is on) | — | done |
| pip behind TLS inspection (first company build, same day) | the company PC's `docker build` stopped at the `pip install` layer with `SSLError` while pip on the PC works (the inspection CA is in the Windows store, not in the build container); `PIP_TRUSTED_HOST` now takes several hosts separated by blanks, one `--trusted-host` each (`--build-arg "PIP_TRUSTED_HOST=pypi.org files.pythonhosted.org"`); README §1 names the symptom. Checked here: pip 24.0 in the base image against a self-signed host (fails without, passes with the flag), a full local build with and without the argument, `tests/deploy` + `tests/docs` 273 passed — not on the company network | `deploy/docker/Dockerfile`, `deploy/README.md` §1 | done |

## Status — 2026-11-10, v2.1z-ad: review of the Job dispatch code (four findings)

A review of the Main / Worker Job dispatch (`sbmig/web/`) listed four findings, all judged real: the next run could start before the
previous Job had ended, a Job without labels counted as ours, a difference between the web pod's and the Job pod's environment went
unnoticed, and secrets were visible in the live outputs before the post-run redaction. Testing found a local-job regression on top.
Contract + "As built": `docs/INTERFACES.md` "v2.1z-ad".

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| 1 Job end confirmation | `_watch_job` returns only once the API confirmed the Job ended / gone (`_hold_until_ended`; exceptions: server shutdown → state kept for the next Main, a Job that is not ours); a pod lingering after its `job-status.json` is deleted after `SBMIG_JOB_EXIT_GRACE_S` (new, 120 s); the wait after a stop delete has no deadline; an API outage never fails the run nor frees the slot (journal `job_api_unavailable` / `job_api_back`, `SBMIG_JOB_API_GRACE_S` = notice only, `status().job.note`, UI `api-unavailable` / `api-back` / `ending`); uncertain create asks until the API answers (`CREATE_CONFIRM_POLLS`); `_transition_soft` once the Job exists; a Job gone after a stop request is `stopped`; tests: `test_jobmode_hardening.py` (54 in the file, rows 1 and 2 together), `test_job_mode.py` (17) | `sbmig/web/runs.py`, `sbmig/web/k8s.py`, `sbmig/web/static/index.html`, `tests/web/test_jobmode_hardening.py`, `test_job_mode.py` | done |
| 2 Ownership labels | `_owned`: `sbmig-owner` **and** `sbmig-run-id` must match; `JobState.labels` `None` only from label-less clients (local subprocess, fakes), `{}` is not ours; an unlabelled same-name Job is neither adopted (409, restart probe / adopt) nor deleted; tests in `test_jobmode_hardening.py` (counted in row 1) | `sbmig/web/runs.py`, `sbmig/web/k8s.py`, `tests/web/test_jobmode_hardening.py` | done |
| 3 Environment pins | the Main that creates the Job writes `env_pins` (name → sha256[:16] of the values the config reads; never a secret-looking name, `ENV_PIN_SKIP`, proxies) + `env_pin_policy` into `control/state.json` with `creating`; the Worker recomputes and compares, and checks `SBMIG_CONFIG` / `SBMIG_STOP_AFTER` / `SBMIG_LLM_PROVIDER` against `request.json`; `SBMIG_JOB_ENV_PIN` refuse (k8s-job default: exit 3, `worker_refused` naming the keys) / warn (`worker_env_differs`) / off (local-job default); KB-dir alias `SBMIG_KB__DIR` ↔ `SBMIG_KB_DIR`; operator rule: after changing `sbmig-env` restart the web pod, after changing the template re-create `sbmig-job-template` (and restart); tests: `test_env_pins.py` 41, `test_env_pin_main.py` 12, `test_worker_env_pin.py` 36, `tests/deploy/test_manifests.py` 24 (the shipped 20 / 40 / 81 against their own check); a whole-section override `SBMIG_<SECTION>` is pinned too | `sbmig/web/contract.py`, `sbmig/web/runs.py`, `sbmig/web/worker.py`, `sbmig/core/config.py` (`placeholder_names`), `tests/web/` | done |
| 4 Write-time redaction | `SBMIG_REDACT_OUTPUT=1` installs the core hook `sbmig/core/scrub.py` (log formatter, `Workspace.journal`, Main's journal lines and SSE events, uncaught tracebacks); fail closed (`WITHHELD` line, CLI exit 3 when the hook cannot be installed); `expand_values` spellings, `note_secret` for the exchanged token; the Worker forces the switch on its child and redacts the pipe line by line; non-live run files answer HTTP 409 until the final pass; `SBMIG_REDACT_OUTPUT=1` in 40 / 80; tests: `test_scrub.py` 12, `test_cli_redaction.py` 7, `test_output_redaction.py` 7, `test_redact.py` 16, `test_worker.py` 18 | `sbmig/core/scrub.py` (new), `sbmig/core/{stage,workspace,config}.py`, `sbmig/cli.py`, `sbmig/fix/company.py`, `sbmig/web/{redact,worker,runs,app}.py`, `deploy/k8s/40-*`, `80-*`, `tests/core/test_scrub.py`, `test_cli_redaction.py`, `tests/web/test_output_redaction.py`, `test_redact.py`, `test_worker.py` | done |
| local-job regression | `LocalJobClient` passed every `SBMIG_*` env of the Job template to the local Worker — since f727fb7 the container paths (`/data/kb-v2`, `/opt/java21`, `/etc/sbmig/settings.xml`) and the `configMapKeyRef` entries as `""`; now only the literal `contract.RUN_ENV` values on top of the PC's environment, `SBMIG_APP_DIR` = this Main's repo root; tests: `test_local_job_mode.py` 6 | `sbmig/web/localjob.py`, `sbmig/web/contract.py` (`RUN_ENV`), `tests/web/test_local_job_mode.py` | done |
| Docs / manifests | `20-configmap.yaml` (`SBMIG_JOB_EXIT_GRACE_S` / `SBMIG_JOB_API_GRACE_S` / `SBMIG_JOB_ENV_PIN` rows, the restart rule, "never leave an override empty", `LLM_RECIPE_MODEL`) and its 81 line; INTERFACES "v2.1z-ad" (+ pointers in the v2.1z-ac text), `docs/v2/JOB-RUN-STATE-CONTRACT-KO.md` §1–§3 / §5–§10; operator text `deploy/README.md` (the 2026-11-10 review subsection, the restart rule, stop grace 2700) and `deploy/ENV.md` (§1 / §2 / §3 / §6 / §8); `agent-doc/09-deploy-and-ops.md` (the four Job-mode guarantees + checks) and `agent-doc/10-open-items-and-history.md` (history row, known limits); `CLAUDE.md` | `deploy/`, `docs/`, `agent-doc/` | done |
| Not changed (decided) | `_apply_env_overrides` keeps reading an empty value as YAML null (documented: leave unused keys commented); no `_URL` exemption in the secret-name rule (`LLM_TOKEN_URL` stays masked and unpinned); the uvicorn access log is not scrubbed | — | decided |
| Verification | offline suite **3,298 passed** (53 deselected, 9 min 52 s); `tests/web` + `tests/core` + `tests/deploy` + `tests/docs` 674 passed | — | done |

## Status — 2026-11-10, deploy: Job mode on in the shipped ConfigMap

The user's first web pod at the company came up running migrations itself: `SBMIG_WEB_MODE: "k8s-job"` was a commented
"switch on later" line in `20-configmap.yaml`, although the company's operating model (one Job per upload) and its values
(namespace, storage class) had been given. Rule from here on: what the company runs with is switched on in the manifests.

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| Shipped default | `sbmig-env` carries `SBMIG_WEB_MODE: "k8s-job"` as an active key (comment: the web pod checks the 45 permissions and ConfigMap `sbmig-job-template` at startup and does not start without them; comment the line out for the in-process mode) | `deploy/k8s/20-configmap.yaml` | done |
| Apply order | README §2 applies `45-web-rbac.yaml` and creates ConfigMap `sbmig-job-template` before 40; the header and §3 "켜는 법" 7 say the mode ships on and how a cluster applied from the older file switches (uncomment, apply 20, `rollout restart`); the 40 comment on the optional template volume no longer says the pod starts without it; ENV.md row; agent-doc 09 §5 | `deploy/README.md`, `deploy/ENV.md`, `deploy/k8s/40-deployment.yaml`, `agent-doc/09-deploy-and-ops.md` | done |
| Test | `test_the_shipped_configmap_runs_the_company_operating_mode` (active key, never a commented one, service account + template mount / path on the Deployment); the mode stays unpinned | `tests/deploy/test_manifests.py` | done |
| Verification | `tests/deploy` + `tests/docs` + `tests/web` **533 passed** | — | done |
| Kubernetes access (same day, the user: "우리 환경이 kubeconfig 라고 했었는데 이거 주석처리 되어있는데") | The infra team's kubeconfig model is the shipped one: env `KUBECONFIG`, the `/etc/kube` mount and the Secret volume `agent-kubeconfig` are active in the Deployment, `serviceAccountName: sbmig-web` is the commented alternative (45 only for a cluster without a kubeconfig Secret); `SBMIG_K8S_NAMESPACE: "agent"` is an active key (a kubeconfig context without a namespace means `default`, where PVC `sbmig-data` does not exist); README §2 checks the Secret instead of applying 45, §3 "켜는 법" 2 / 7, ENV.md rows, the 45 header, agent-doc 09; the test asserts the three places, the namespace key and that the Job template carries no kubeconfig | `deploy/k8s/{20-configmap,40-deployment,45-web-rbac}.yaml`, `deploy/README.md`, `deploy/ENV.md`, `agent-doc/09-deploy-and-ops.md`, `tests/deploy/test_manifests.py`, `docs/INTERFACES.md` | done |
| Finished Jobs (same day, the user: "50개정도 돌아갈건데 빌드 파드가 안지워지고 50개가 살아있어도 괜찮은거야?") | `ttlSecondsAfterFinished` of the web Job template 86400 → **3600**: nobody issues a delete at the end of a run (the pod just exits and stays listed, stopped, until the TTL controller removes the Job and its pod), so with tens of runs a day a day-long retention keeps tens of finished pods in the namespace listing; results and `sbmig.log` are on the volume, one hour is enough for `kubectl logs` after a failure. README §3 gained "빌드 파드는 언제 사라지나" (one pod at a time, ended ≠ deleted, the TTL, the three cases in which the web pod deletes its own Job); the contract doc's situation table has the row. The 80 template (the infra team's Job) keeps its day | `deploy/k8s/81-web-job.template.yaml`, `deploy/README.md`, `docs/v2/JOB-RUN-STATE-CONTRACT-KO.md`, `agent-doc/09-deploy-and-ops.md`, `docs/INTERFACES.md` | done |
| Pod step (same day, the user: "adf 프로젝트라 reject 하면 파드부분도 x 표시되는데 … 이거 버그다!") | A run sbmig stops with exit 3 (ADF reject) makes the Worker exit 3, so Kubernetes marks the Job `Failed`; `_watch_job` pushed that raw phase and the page drew the pod step as failed and replaced the abort reason with `파드 실패`. Now `node: job` gets `completed` once this run / attempt's `job-status.json` is accepted without `error` (either order), and `failed` only when the pod died without a verified result within the grace or the Worker itself refused / could not start sbmig (`_close_pod_step`, one closing event per watch; log line `Failed is the Worker's exit code N … not a pod failure`). Page: `completed` ticks the step, engine node events tick it too, the abort reason is sticky, a late `running` no longer moves the marker back. Run result, exit code, `verified`, control states unchanged. Known edge: a `local-job` Worker that crashes without a file still shows `completed` (the client writes the status) | `sbmig/web/runs.py`, `sbmig/web/static/index.html`, `tests/web/test_job_pod_step.py` (10), `tests/web/test_app.py`, `tests/web/test_local_job_mode.py`; `tests/web` + `tests/docs` + `tests/deploy` **544 passed** | done |

## Status — 2026-11-10, v2.1z-ae: up to three build pods at a time, the rest wait with a notice

The user: "병렬 구성을 좀 하려고 하는데 초반엔 무서우니까 3명까지는 빌드파드가 돌아가는 구조가 되었으면 하는데 나머지는 대기하라고 알림
띠우고 / 이거 3명이 동시에 시작하면 kb-v2 리드는 괜찮은데 코드 쓰기나 케이스 쓰기 파일 락 생기지 않을까?" The web pod ran one Job at a
time (v2.1z-ad). Now a configured number run side by side, the others keep their place in line and the page says so; the
shared file KB was audited for several writers and its three weak spots closed. Contract: `docs/INTERFACES.md` "v2.1z-ae".

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| Contract + shipped value | `SBMIG_JOB_MAX_PARALLEL` (web pod, read at startup; code default 1; integer ≥ 1 else 1 + WARNING; `in-process` always 1), `ControlState.slot`, `SBMIG_JOB_SLOT` in `contract.RUN_ENV`; ConfigMap `sbmig-env` ships `SBMIG_JOB_MAX_PARALLEL: "3"` as an active key (the user's number); not in the 81 template, not an env pin; test `test_the_shipped_configmap_runs_three_build_pods_at_a_time` (`tests/deploy/test_manifests.py` 26) | `sbmig/web/contract.py`, `deploy/k8s/20-configmap.yaml`, `deploy/k8s/40-deployment.yaml` (comment), `deploy/docker/Dockerfile` (comment), `docs/INTERFACES.md` | done |
| Slots in the web pod | `_FifoTurns(slots)`: upload order kept, `turn()` hands out the lowest free slot number (from 1), `occupy()` re-takes the recorded slot after a web-pod restart (holding runs first, then queued, each in `accepted_at` order; over the limit allowed); the slot is written with the `creating` transition, travels as Job env `SBMIG_JOB_SLOT` and in journal `job_created`; a slot is handed on only after its Job is confirmed ended (v2.1z-ad (1) per slot); `status()` gains `parallel {slots, running, waiting}`, `queue {position, ahead}`, `slot`; `GET /api/runs` → `{runs, parallel}`, `GET /api/configs` adds `max_parallel`; SSE re-sends `status` when `(state, queue position)` changes; the Kubernetes client is built once under the manager's lock and uses one `requests.Session` per thread; tests: `test_parallel_jobs.py` 25 | `sbmig/web/runs.py`, `sbmig/web/k8s.py`, `sbmig/web/app.py`, `sbmig/web/__init__.py`, `sbmig/cli.py`, `tests/web/test_parallel_jobs.py`, `tests/web/test_app.py` | done |
| One Maven local repository per slot | the Worker gives slot k ≥ 2 the sibling `<base>-slot<k>` (base = its own `SBMIG_BUILD__LOCAL_REPO`, else `local_repo_path(load_config(…))`: `build.local_repo` → settings.xml → `~/.m2/repository`) by setting `SBMIG_BUILD__LOCAL_REPO` in the child's environment only, after the env-pin check; slot 1 / no slot: byte-identical to before; never fails a run (falls back to the shared repository and says so); journal `worker_slot`; tests: `test_worker_slot.py` 56 | `sbmig/web/worker.py`, `tests/web/test_worker_slot.py` | done |
| The page | upload toast for a waiting run (how many are running, how many are ahead), title `대기 중 — 다음 차례입니다` / `대기 중 — 앞에 N건이 기다립니다`, rail note `동시에 N건까지 이관합니다. …`, a notice on the upload card while every slot is taken (from `/api/runs`, every 15 s), run list `대기 N번`; idempotent `setStatus` (the repeated SSE `status`); checked in a browser at 1280 / 390 px (58 scripted checks, screenshot); tests: `test_page_queue.py` 4 | `sbmig/web/static/index.html`, `tests/web/test_page_queue.py` | done |
| KB with several writers | audit of every write into the KB directory (all under `<kb>/.lock`, re-read inside, temp + replace; `errors.jsonl` appends in place under the lock). Closed: (a) a new case met by two pods — `_confirm_new`: exclusive `mkdir` of the case folder, then an `O_EXCL` probe of `case.json`, read again instead of overwriting; (b) lock age on the KB file system's clock (probe file beside the lock, offset cached 60 s, waiter only), the deadline edge (a lock turning stale within 2 s of the deadline is waited for), `_break` re-reads the token; (c) `_Recorder` creates `llm-NNNN.json` exclusively; (d) `fix_v<N>.py` claimed by hard link (never replaced; atomic replace without hard links). Tests: `test_kb_parallel_writers.py` 15 (4 real processes × 20 rounds on one KB: no lost credit, contiguous versions, no torn file, no leftover, no WARNING; the simulated stale "missing"; skewed clocks), `test_recorder_exclusive.py` 4; control: 14 of 18 comparable tests fail on the HEAD versions (the old recorder lost 46 of 100 records with 4 threads) | `sbmig/kb/lock.py`, `sbmig/errors/cases.py`, `sbmig/fix/client.py`, `tests/kb/test_kb_parallel_writers.py`, `tests/fix/test_recorder_exclusive.py` | done |
| Docs | `deploy/README.md` §3 "동시에 여러 건" (order, slot numbers, repositories, KB, restart, stop, what to ask the infra team and the gateway team, how to go back to 1) + the reworded one-at-a-time passages; `deploy/ENV.md` rows; `docs/v2/JOB-RUN-STATE-CONTRACT-KO.md` §8; `docs/v2/API-MIGRATIONS-KO.md`; `docs/migration-agent/README.md`; `agent-doc/09-deploy-and-ops.md`, `agent-doc/04-cases-scripts-kb.md`; `CLAUDE.md` | `deploy/`, `docs/`, `agent-doc/` | done |
| Not changed (decided) | two runs meeting the same new case in the same minute both ask the LLM (v1 / v2 side by side); a stop on a waiting run takes effect at its turn; the 80 model (`run-job.sh`, git KB) and `sbmig fleet` stay sequential; `in-process` stays 1; `sbmig kb import --replace` must not run while Jobs run (documented, not enforced) | — | decided |
| Not verified here | a real cluster with three pods; the company's NFS (the lock relies on close-to-open consistency — no `nocto` — and on server-side atomic `mkdir` / `O_EXCL` / `link` / `rename`); the LLM gateway's concurrency limit for one app token; node capacity / ResourceQuota for 3 × (CPU 2, 6Gi) | — | the company's |
| Verification | offline suite **3,415 passed** (53 deselected, 10 min); `tests/web` + `tests/deploy` + `tests/docs` 630 passed | — | done |

## Status — 2026-11-10, v2.1z-af: review of the parallel round (five reviews, every finding reproduced, fixed)

The user, right after v2.1z-ae: "서브에이전트 돌리면서 코드 검토 동시성 이슈 될만한거나 로직에서 문제 생길법한거 찾아봐줘!" Five read-only
reviewers on disjoint areas, each told to prove a finding with a script; the PM re-ran the reproductions, then five fix agents
on disjoint files. Nothing critical; the list below is what was real. Contract: `docs/INTERFACES.md` "v2.1z-af".

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| Slots (Main) | terminal `control/state.json` written while the slot is held (`_close_job_run`); recovery honours the recorded slot even when two runs recorded it (WARNING; a new run only gets a number nobody holds); any failing API poll = "API unavailable" (`K8sClient._body` → `K8sError`, `_poll_job` catches everything); a terminal Job with a pod still running / terminating has not ended (`JobState.active_pods`); a stop on a waiting Job run leaves the line at once (`_FifoTurns.withdraw`, `_LeftLine`); shutdown does not wait for a result file; tests: `test_slot_review_fixes.py` 23 (21 fail on the previous code) | `sbmig/web/runs.py`, `sbmig/web/k8s.py`, `tests/web/test_slot_review_fixes.py`, `tests/web/test_parallel_jobs.py` | done |
| Worker | SIGTERM / SIGINT stop the child's whole process tree (Maven runs in its own session: found from the process table; 5 s, then SIGKILL, 3 s), `job-status.json` exit 3 with the reason, journal `worker_finished.terminated`; slot repository fallback = pod-local `<tempdir>/sbmig-m2-slot<k>` (`pod_local: true`) before the shared one, the sibling write-tested; tests: `test_worker_review_fixes.py` 18 (real processes incl. a grandchild that ignores SIGTERM) | `sbmig/web/worker.py`, `tests/web/test_worker_review_fixes.py`, `tests/web/test_worker_slot.py` | done |
| KB | `_confirm_new` never overwrites a `case.json` the server says exists (folder listed + opened directly for up to 75 s, `CaseUnreadable`, the mutation skipped); stale-lock breaking serialized by `.lock.breaker` with identity check and exclusive put-back (two holders were possible); no spin on an unmovable stale lock; `_claim_script` never replaces (fallback only when hard links are unsupported, exclusive create); `_release` only on our token; `keep_alive` heartbeat in long sections; non-positive `kb.lock_timeout_seconds` = 300; slow clock probe discarded; an unwritable LLM record is a WARNING; a failed `import --replace` swap restores the KB; tests: `test_kb_review_fixes.py` 33, `test_recorder_exclusive.py` 7 | `sbmig/kb/lock.py`, `sbmig/errors/cases.py`, `sbmig/kb/store.py`, `sbmig/fix/client.py`, `tests/kb/`, `tests/fix/` | done |
| LLM gateway shared by the pods | `llm.busy_wait_seconds` 600 (429 / 5xx with `Retry-After` = busy: the call queues with backoff + jitter instead of failing after 7 s), `llm.auth_retries` 2 (a 401 right after a fresh exchange: pause, exchange again; WARNING once), compare-and-invalidate of the held token, jitter on the other retry sleeps; wired in `make_llm_client`; tests: `test_company_busy.py` 14 | `sbmig/fix/company.py`, `sbmig/fix/client.py`, `sbmig/core/config.py`, `config/default.yml`, `tests/fix/test_company_busy.py` | done |
| The page | re-attaches by itself after a web-pod restart / dropped stream (2 … 30 s backoff, truthful titles, three 404s = unknown run); a stop is bound to its run and reads `stopped`; `/api/runs` answers in order, calls coalesced (300 ms); proven with a jsdom harness before / after; tests: `test_page_queue.py` 7 | `sbmig/web/static/index.html`, `tests/web/test_page_queue.py` | done |
| Reviewed, clean | every Maven call / local-repository reader follows the slot repository (end-to-end repro); no other fixed-name shared file outside the run dir; per-pod caches; XSS / path traversal | — | checked |
| Known, not changed | `journal.jsonl` appended by Main and Worker from two hosts; parent-chain facts on a slot's first runs come from the remote lookup only; six HTTP/1.1 connections per browser host; the token endpoint answering 429 | — | noted |
| To ask the gateway team | the concurrency limit per app token; whether a new token exchange revokes earlier tokens | — | the company's |
| Docs | INTERFACES "v2.1z-af"; `deploy/README.md` §3 (stop on a waiting run, pod-local fallback, `.lock.breaker`, gateway keys, restart behaviour); `docs/v2/JOB-RUN-STATE-CONTRACT-KO.md` §6; `agent-doc` 04 / 05 / 10; `CLAUDE.md` | `docs/`, `deploy/`, `agent-doc/` | done |
| Verification | offline suite **3,509 passed** (53 deselected, 10 min 41 s); not run on a real cluster, NFS or Linux `/proc` (the process-tree tests ran on macOS) | — | done |

## Status — 2026-11-11, remediations: /api/remediations, IVAS

The company asked for a second feature beside the migration: take an uploaded Maven project, scan it with IVAS, raise only the
**version text** of the vulnerable libraries the project's own poms declare (transitive / parent- / BOM-managed ones: one
approved `<dependencyManagement>` override entry in the root pom, the single exception), rebuild, rescan the same bytes and hand back the ZIP
with a report — sources and structure untouched, every risky change approved on its exact diff. Built as an independent
LangGraph flow in `sbmig/remediations/`, served by the existing web app. Contract: `docs/INTERFACES.md` "remediations (취약점 조치)".

| Increment | Deliverable | Where | Status |
|---|---|---|---|
| Contract | statuses, reason codes, dataclasses (`RemediationState`, `Proposal`, `ScanResult` …), hash rules, `RunPaths`; Protocols + `Components` bundle; `RemediationConfig` / `RemediationPolicyConfig`, `remediation:` in `config/default.yml` (Korean comments) | `sbmig/remediations/models.py`, `sbmig/remediations/interfaces.py`, `sbmig/core/config.py`, `config/default.yml` | done |
| Intake | ZIP validated before extraction (traversal, absolute paths, links, special files, encryption, duplicates / normalized collisions, entry count, sizes, ratio), original kept read-only, manifest, `accepted/`, boundary check (`.mvn` config / extensions, wrapper, links, foreign repositories, unparsable poms), deterministic delivery ZIP | `sbmig/remediations/intake.py` | done |
| IVAS | requests client on the company's contract (login → `X-API-KEY`, multipart upload streamed once, status, summary, paged library / sw / file-component / matched-file routes), completeness rules, uncertain upload never re-sent, token never logged, TLS never off | `sbmig/remediations/ivas.py` | done |
| Maven | server Maven + JDK 21 + required server settings.xml, insecure / override args stripped, tests skipped, `package`, `dependency:tree` per module, jars inside the built war / jar | `sbmig/remediations/maven.py` | done |
| Inventory / plan / apply | findings linked to resolved dependencies and the exact pom line; target only from `policy.pins` or the approved repository; approval classes; three hashes; line-level text edits, text-only and resolution verification; managed-version override (one `op="insert"` `<dependency>` entry in the root pom's `<dependencyManagement>`, fixed shape, always approved — residual for variants, non-inheriting modules, own declared versions, no safe line; an existing root entry → replace route) | `sbmig/remediations/inventory.py`, `sbmig/remediations/planner.py`, `sbmig/remediations/apply.py` | done |
| Graph + report | ten nodes, waiting states (`AWAITING_APPROVAL`, `AWAITING_CONFIRMATION`, `STOPPED`), rounds up to `remediation.max_rounds`, success decision (incl. `delivery.build_ok` / `scanned`), failed candidate `include` (frozen as `result.zip`, `build_ok=false`, not rescanned, earlier verified ZIP kept as `result-r<k>-verified.zip` → `result-verified.zip`) or `discard`; Korean `report.md` (warning first when `result.zip` is a failed candidate; proposal notes under the proposals table) + `report.json` (`delivery`, `verified_delivery`) | `sbmig/remediations/graph.py`, `sbmig/remediations/report.py` | done |
| Service + API | job manager (worker thread, `state.json`, approvals / resume / stop / delete, restart → `INTERRUPTED`) and the `/api/remediations` router behind the TokenGuard | service.py, api.py in `sbmig/remediations/` | done |
| Tests | fakes for IVAS / Maven / repository, synthetic ZIPs, `tmp_path` only — no network, no `mvn` | `tests/remediations/` | 428 passed (incl. the end-to-end tests over the real modules with fake IVAS / Maven / repository) |
| Deploy | `IVAS_BASE_URL` / `IVAS_USER_ID` / `IVAS_PASSWORD` in Secret `sbmig-llm` (web pod only: not `sbmig-env`, not the 81 Job template); `deploy/README.md` §6 | `deploy/k8s/30-secret.example.yaml`, `deploy/README.md` | done |
| Docs | INTERFACES "remediations (취약점 조치)"; `agent-doc/11-remediations.md` + README index | `docs/INTERFACES.md`, `agent-doc/` | done |
| Decided | (user, after comparing with the company's older implementation) `remediation.failed_candidate: include` default — a candidate whose build failed is delivered as `result.zip` with `build_ok=false`, `FAILED candidate_build_failed`, not rescanned, Korean warning first in `report.md`, original and `accepted/` untouched; `discard` keeps the old behaviour; text-only / resolution failures are never delivered. Managed-version override for `transitive` / `parent_managed` / `bom_managed` (hint required, approved evidence, same-major preferred), ALWAYS waiting for approval regardless of `require_approval` / `always_approve`; the note warns that later parent / BOM / direct upgrades no longer move the version. `ivas_analysis_timeout_minutes` default 30. Plans saved before the change no longer match their proposal hash (`op` / `anchor` / `override` are hashed). `require_approval` default **false** (same-major own-pom changes apply on their own; `major` / `parent` / `bom` / `managed_override` always wait; production that wants every change approved sets `SBMIG_REMEDIATION__REQUIRE_APPROVAL=true`); `.mvn` refused at intake (cannot be disabled on Maven 3.9) | — | decided |
| Not built yet | plugin / vendored / unmapped findings stay manual; not run against the real IVAS or Nexus | — | open |
| To ask the company | IVAS: the full `anlStatusDivCd` list, what summary totals count, SW item fields, file-component name field, how to check an uncertain upload, token lifetime / rate limits, internal CA; which repository is "approved"; who owns `remediation.policy`; `require_approval` in production; whether two approved overrides may share one newly created `<dependencyManagement>` section in one round (today they do) and whether the inserted indentation (copied from sibling entries) is acceptable; retention of ZIPs / scans (answered: failed-candidate policy, approval classes, multipart field `file`, analysis id `lbrdrAnlId` else `analysisId`) | — | the company's |
| Decided (later the same day) | the remediation runs in the BUILD POD, chained after a migration that ended BUILD SUCCESS (migration graph node `remediation` after `finalize` → the separate remediation graph, sbmig/remediations/chain.py), files under `<run dir>/remediation/`, id = the migration run id; the migration verdict / exit code never change; skipped (journal `remediation_skipped`) when IVAS values / Maven are missing; `SBMIG-RESULT … remediation=<STATUS\|skipped>`; the pod ends at `AWAITING_APPROVAL` / `AWAITING_CONFIRMATION` (resume in a new build pod = next increment, 409 `not_available` until then); web pod = status / proposals / approvals / files, standalone upload only in `in-process` mode; `remediation.trusted_projects` gates the standalone path only | — | decided |
| Deploy: build-pod environment | `SBMIG_REMEDIATION__AFTER_MIGRATION: "true"` shipped in ConfigMap `sbmig-env` group 3 (one source for 40 / 81 / 80, so the env-pin check sees the same value on both sides; a literal in 40 only would stop every Job) + its `configMapKeyRef` line in 81; commented `…__REQUIRE_APPROVAL` / `…__FAILED_CANDIDATE` / `…__IVAS_ANALYSIS_TIMEOUT_MINUTES` with 81 lines; `IVAS_BASE_URL` / `IVAS_USER_ID` / `IVAS_PASSWORD` by `secretKeyRef` (optional) from `sbmig-llm` in 81, `envFrom` in 80; `run-job.sh` copies the remediation's text summary into the result repository (no ZIPs in git); `activeDeadlineSeconds` kept 14400 (typical +20–75 min, worst case of the caps ≈ 8 h — README §6 "시간") | `deploy/k8s/20-configmap.yaml`, `81-web-job.template.yaml`, `80-build-job.template.yaml`, `40-deployment.yaml`, `30-secret.example.yaml`, `deploy/docker/run-job.sh`, `deploy/README.md` §6 (+ operator checklist), `deploy/ENV.md` | done |
| Worker / redaction | the Worker's child receives `IVAS_*` unchanged; `IVAS_USER_ID` is a secret name (`contract.SECRET_NAMES`, redacted from 4 characters, never pinned, refused as a literal in the Worker template); no `IVAS_*` value is env-pinned; the final redaction pass walks `remediation/` text files (+ `.patch`, atomic replace) and skips `accepted/`, `rounds/<n>/candidate/`, `original/` (read-only `source.zip`, hash-bound manifest), ZIPs and symlinks; a stop signal during the chained remediation keeps the migration's `SBMIG-RESULT` line in the Worker's error text | `sbmig/web/contract.py`, `sbmig/web/redact.py`, `sbmig/web/worker.py`, `tests/web/test_worker_remediation.py`, `tests/deploy/test_manifests.py` | done |
| Open (deploy) | in the 80 model the delivery ZIP dies with the emptyDir unless `RESULT_PUSH_CMD` exports the run dir, and there is no approval page | — | open |
| Wave 4 (evening): IVAS action codes | `actionDivCd` meanings from the company's document (NE 조치 필요 / NP 조치계획 미등록 / PL 조치예정 / OT 조치일 경과 / PC 패치 완료 / IG 조치 예외; one table `ivas.ACTION_MEANINGS`); `remediation.ignore_actions` (default `[PC, IG]` in this wave — empty since the "existing implementation facts" row below; trimmed, case-insensitive): such findings stay in `scans/*.json` and in the report's own table "조치 대상에서 뺀 항목" (+ `report.json` `ignored_findings`) but are not inventoried / planned and do not count for SUCCEEDED, the next round or `counts` (`*_findings` = actionable, new `baseline_ignored` / `final_ignored`); an empty / unknown code stays actionable, journal `ivas_action_unknown` once; `ignore_actions` is in the policy hash — **plans saved before this change are stale once** (re-made at the next resume, open proposals must be decided again) | `sbmig/remediations/ivas.py`, `graph.py`, `planner.py`, `report.py`, tests | done |
| Wave 4: chain time budget | `remediation.chain_budget_minutes` (90, 0 = none): `chain.run_after_migration` / `chain.resume` wrap `stop` so it also turns true after that much wall time in this invocation → `STOPPED` at the next boundary, reason `chain_budget` (`chain.R_CHAIN_BUDGET`; a real stop request keeps `stop_requested`), journal `remediation_budget` once; a scan in flight keeps its receipt, so the resume polls the same IVAS analysis. Keeps a chained remediation inside the Job deadline | `sbmig/remediations/chain.py`, `report.py`, `tests/remediations/test_chain.py` | done |
| Wave 4: matched-files id | a file component id may contain `\|` (`11560\|934982`, "ossId" in the company's words): pinned by tests to travel as one encoded path segment (`11560%7C934982`) and unchanged into `Finding.component_id`; `fileComponent.id` stays the source, `fileComponent.ossId` / top-level `ossId` only when it is missing (scan note) | `sbmig/remediations/ivas.py`, `tests/remediations/test_ivas.py` | done |
| Wave 4: resume in a new build pod + approval page (web layer, parallel agents) | Job-mode resume of a chained remediation dispatches a NEW Job (Worker action `remediation-resume` → `chain.resume`), one slot in the upload FIFO line, state on the shared volume (`pending_receipt` → no re-upload; for `AWAITING_CONFIRMATION` the web pod writes the confirmation into `state.json` before the Job exists); `POST …/approvals` takes `"resume": true` → `resumed` / `resume_error`, `by` optional; the page: checkbox list + one button `선택한 항목 적용` (checked = approved, unchecked = rejected, then resume; rejected proposals are not proposed again in that job). Docs updated here; the standalone upload in Job modes still answers 409 `not_available` | `docs/INTERFACES.md`, `agent-doc/11-remediations.md`, `deploy/README.md` §6, `deploy/ENV.md` | docs done |
| To ask the company (updated) | answered: action-code meanings, several logins at once. Open: which field is the matched-files id (`fileComponent.id` vs `ossId`), token lifetime, how to check an uncertain upload, the `patchedVersion` shape, what `components.total` counts (assumed = library vulnerability rows, as the older implementation compares; relax with `ivas_summary_check: nonzero` if wrong); PC / IG answered (not ignored by default, row below) | — | the company's |
| Existing implementation facts (user, 2026-11-11) | the company's existing IVAS client (a) does not filter PC / IG findings and (b) reconciles the full result rows against the summary (`components.total` vs the number of `libraryvulnerabilities` rows). → `remediation.ignore_actions` default is the EMPTY list (every code actionable; `[PC, IG]` to leave out what the security team closed; still in the policy hash, so a stored plan made under the old default is stale once); new `remediation.ivas_summary_check: exact` (default) \| `nonzero`: exact = `components.total` must equal the library rows returned over all pages (counted before de-duplication; not compared when the library pages already failed) else `summary_mismatch` with both numbers; `swComponents` / `fileComponents` stay zero / non-zero (mapping not confirmed, said in the scan note); not in the policy hash; commented `SBMIG_REMEDIATION__IVAS_SUMMARY_CHECK` in `sbmig-env` + its 81 line | `sbmig/remediations/ivas.py`, `sbmig/core/config.py`, `config/default.yml`, `deploy/k8s/20,81`, tests, docs | done |

## Status — 2026-11-11, v2.1z-ag: an as-is version of the company parent that the repository does not have

Company run: `SBMIG-RESULT … exit=3 attn=infra:repository,aborted:parent-not-found,blocked:parent_not_found` at the transform
step — the project already inherited the in-house parent g:a at `1.0.0-SNAPSHOT`, which Nexus does not serve. OpenRewrite runs
on the as-is poms; `_check_parent_in_rewrite` and `BuildFixLoop._parent_abort` compared only the g:a with
`artifacts.parent_keys()`, never the version, so a missing as-is version aborted as "configured parent not resolvable".
Contract: `docs/INTERFACES.md` "v2.1z-ag".

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Parsing | `parent_coordinates_in(text)`: the four Maven shapes after `Non-resolvable parent POM` (`Could not find artifact`, `The following artifacts could not be resolved`, `Failed to read artifact descriptor for`, `Could not transfer artifact`), relativePath tail or not; `_artifacts_in` reads the descriptor shape too | `sbmig/build/log_parser.py` | done |
| Classification + alignment | `classify_parent_misses` / `classify_gav` → configured / asis-version / foreign; `align_asis_parent` (version only, alias → all three coordinates, `${prop}` defined in the project and used only by parent versions → at the property, else the literal); `PomEditor.set_parent_version` | `sbmig/restructure/asis_parent.py`, `sbmig/restructure/pom_editor.py` | done |
| Switch | `openrewrite.unresolvable_asis_parent: align \| continue \| abort` (default align, Korean comment) | `sbmig/core/config.py`, `config/default.yml` | done |
| Transform | case a (configured coordinates) aborts with the new wording; case b aligns, commits `transform: as-is parent …`, journal `asis_parent_aligned`, flag `asis-parent-aligned`, Handover line, OpenRewrite once more (retry failing on the configured version → abort); case c / `continue`: flag `rewrite-skipped-asis-parent`, journal `rewrite_skipped_asis_parent`, Handover line | `sbmig/loop/orchestrator.py` | done |
| Fix loop | `_parent_abort` version-aware; zero-LLM pre-try `sbmig-parent` (first pre-try, also for a triage block `parent_not_found`) | `sbmig/loop/fixloop.py`, `sbmig/core/models.py` (`TrySource`) | done |
| Neighbours | intake `help:effective-pom` reason `the parent <g:a:v> is not in the repository` (non-fatal); `infra:repository` unchanged (aborts / failed final builds only); triage unchanged; `repo-probe` unchanged; flag help + Korean texts | `sbmig/build/effective.py`, `sbmig/report/markdown.py`, `sbmig/report/i18n.py` | done |
| Tests + fixture | `tests/loop/test_asis_parent.py` (20); fixture `boot-asis-parent-unpublished` (stand-in parent at `2.7.18-NOT-PUBLISHED`), real-Maven e2e PASS | `tests/`, `fixtures/projects/` | done |
| Docs | ERROR-HANDLING §2 / §5 / §6 / §7, INTERFACES "v2.1z-ag", agent-doc 02 / 03, PROGRESS | `docs/`, `agent-doc/` | done |

## Status — 2026-11-11, v2.1z-ah: Maven's HTTP repository blocker is an environment abort of its own

Company run: `exit=3 attn=infra:repository,aborted:parent-not-found,blocked:parent_not_found`, "configured parent … is not
resolvable". The real cause was Maven's built-in blocked mirror `maven-default-http-blocker` (Maven ≥ 3.8.1, global settings)
refusing the company repository's `http://` URL; sbmig's message pointed at the parent. Contract: `docs/INTERFACES.md` "v2.1z-ah".

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Classifier | `http_blocker_hit` (mirror id + blocked repositories from `Blocked mirror for repositories: [...]`, credentials removed; evidence = that phrase or the blocker address `http://0.0.0.0/` in Maven's own message shapes — the id `maven-default-http-blocker` alone is not a hit, a settings file may redefine it as an ordinary mirror), `http_blocked_reason`, `http_blocked_followup`; the exact Maven 3.9.10 texts (parent wrapper, dependency descriptor) pinned in the tests | `sbmig/build/env_errors.py` | done |
| Precedence | `BuildFixLoop.http_blocked_abort` before as-is parent alignment / `_check_parent_in_rewrite` (transform), before the fix loop (final build), before `_parent_abort` / pre-tries / LLM (loop); no file-lock / `-U` retry in `MavenRunner`, no OOM / download / `-U` / runNoFork retry in `OpenRewriteRunner` | `sbmig/loop/fixloop.py`, `sbmig/loop/orchestrator.py`, `sbmig/build/runner.py`, `sbmig/rewrite/runner.py` | done |
| Outcome | flag `aborted:http-blocked` (exit 3), `infra:http-blocked` instead of `infra:repository`, journal `maven_http_blocked`, one Handover line first (Korean in i18n), flag help | `sbmig/loop/orchestrator.py`, `sbmig/report/handover.py`, `markdown.py`, `i18n.py`, `result_line.py` | done |
| Preflight | `active_http_blockers` (user + global settings merged and mirrors selected like Maven; settings and pom `http://` repositories) → WARNING + journal `maven_http_blocker_active`, never an abort | `sbmig/build/env_errors.py`, `Orchestrator._check_http_blocker` | done |
| Repository lookup | `RepositoryLookup` merges mirrors like Maven too: a global mirror whose id the user settings redefine is dropped, so repositories excluded by `,!<id>` keep their own URLs | `sbmig/build/repo_versions.py` | done |
| Remediation | the same sentence first in `BuildOutcome.summary` / `ResolvedModel.notes`; no `-U` retry, no package-assisted deptree retry | `sbmig/remediations/maven.py` | done |
| Tests | `tests/build/test_http_blocker.py`, `tests/loop/test_http_blocker_flow.py`, pins in `test_result_line.py` / `test_report_i18n.py` | `tests/` | done |
| Not done | e2e fixture: `scripts/e2e.sh` passes no per-fixture settings file (a blocked run needs one, or a global-settings blocker on the e2e host) | — | open |
| Docs | ERROR-HANDLING §6 / §7, INTERFACES "v2.1z-ah", RUNBOOK §0, agent-doc 03, deploy README, PROGRESS | `docs/`, `agent-doc/`, `deploy/` | done |

## Status — 2026-11-12, remediations: first run against the real IVAS (company PC), proposal scope

The chained remediation ran on the company PC: readiness (needs `build.settings_file`), baseline build, login, upload, analysis
polling, every result page, inventory, plan (1 proposal, 56 residuals), candidate build — and ended `FAILED resolution_mismatch`.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Proposal scope | `InventoryItem.also_modules`, `Proposal.modules` / `also_modules` (outside `proposal_hash`): a version text is answerable only for the modules it governs | `sbmig/remediations/models.py`, `inventory.py`, `planner.py` | done |
| Verification | `verify_resolution` requires from → to in the governed modules and their artifacts; an also-module left at `from_version` is an `info:` line, the round commits, the next round plans the rest | `sbmig/remediations/apply.py` | done |
| Operator text | the governed / also modules in `report.md` and `report.json`; `chained remediation <id>: <status> <reason> — <message>` in `sbmig.log` (scrubbed, one line, 600 characters) | `sbmig/remediations/report.py`, `chain.py` | done |
| Tests | inventory / planner / apply units, the flow with the real inventory + planner + verify over fake Maven and IVAS (round 1 commits, round 2 residual, INCOMPLETE not FAILED), old plan JSON without the fields | `tests/remediations/` | done |
| Open | company layout: modules inherit the company role parents, not the project root, so a root `<dependencyManagement>` override reaches no module and every transitive finding is `manual_review` (the reason on all but one of the residual rows read out from that run) — where the entry goes is the company's decision | — | open |
| Not yet seen with the real IVAS | commit + frozen delivery ZIP rescan, approval → resume in a new build pod, the uncertain-upload path | — | open |

## Status — 2026-11-12, remediations: in-house artifacts go to their owners, the report in Korean

The company's rule (user): a vulnerability that comes from the company's own artifacts — the mandatory / optional libraries of
the artifacts yml and what derives from the parent poms — is not the project's to fix; the report says so with the company's
sentence. And the report must be Korean and easy to scan (the first real report repeated one English sentence on 55 rows).

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Contract | reason `inhouse_artifact`; `InventoryItem.inhouse` / `inhouse_modules`; `Residual.modules` / `via` / `inhouse`; `remediation.inhouse_groups` (`[mandatory, optional, parents]`), `remediation.inhouse_message` | `sbmig/remediations/models.py`, `sbmig/core/config.py`, `config/default.yml` | done |
| Attribution | `inhouse_keys`, `inhouse_on_path`; parent-derived results (`parent_managed` with a clear provenance, or a transitive under a dependency no project pom declares) for modules inheriting a company parent | `sbmig/remediations/inhouse.py`, `inventory.py` | done |
| Planning | `inhouse_artifact` residual instead of a proposal / override when the library is in-house or every module gets it through one; a `policy.pins` entry for the parent still gives the parent-version proposal; in-house keys in the policy hash; `counts.residual_inhouse` | `sbmig/remediations/planner.py`, `graph.py` | done |
| Report | Korean `report.md` in a new order (result line, 한눈에 보기, 다음에 할 일, 고친 것, 승인 대기, 사내 라이브러리, 사람이 확인할 것 grouped by reason and kind of detail, 진행 기록); `report.json` + `inhouse`; one more line in the migration report's remediation section | `sbmig/remediations/report.py`, `sbmig/report/markdown.py`, `i18n.py` | done |
| Severity marks | 🔴 / 🟠 / 🟡 by `remediation.severity_red` / `severity_orange` / `severity_yellow` (9.0 / 7.0 / 4.0) next to every CVE, a 위험도 column first in every library table (rows sorted by it), per-level counts in 한눈에 보기, `report.json` `severity` | `sbmig/remediations/report.py`, `i18n.py`, `sbmig/core/config.py` | done |
| Korean presentation | label tables, `ko_text` pattern rules (unknown text unchanged), `detail_group`; `note_ko` / `detail_ko` / `origin_ko` / `reason_ko` in `GET …/proposals`; the approval card shows the Korean note | `sbmig/remediations/i18n.py`, `service.py`, `sbmig/web/static/index.html` | done |
| Tests | `test_inhouse.py`, `test_i18n.py` (one sample sentence per rule), inventory / planner / graph / report / service additions | `tests/remediations/` | done |
| Docs | INTERFACES "remediations", agent-doc 12 (new) + 11, PROGRESS | `docs/`, `agent-doc/` | done |
| Open | transitive findings under a dependency the project itself declares, in modules that do not inherit the project root, stay `manual_review` — where an override entry would go is the company's decision | — | open |
| Not measured | how the real project's 56 residuals split between in-house and manual review (next company run) | — | open |

## Status — 2026-11-12, KB case identity: rule versions, member-symbol keys, re-sign, the exact-key guard (v2.1z-ai)

The user asked whether a longer case id (50 characters instead of 10) would match better, because the KB goes into a database
later. It would not: the id hashes the whole L2. What decides accuracy is the signature rule and whether stored cases survive
a rule change, so those were built (contract: `docs/INTERFACES.md` "v2.1z-ai").

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Rule version | `SIGNATURE_VERSION` (2), `SIGNATURE_CHANGES`, `classes_changed_since` | `sbmig/build/signatures.py` | done |
| Rules 2 | a missing member (method / field / constructor) of a library-owned type carries the type in the L2 (`cannot_find_symbol`, `no_suitable_method`); class symbols and project-owned receivers keep their key, so no other id moves | `sbmig/build/signatures.py` | done |
| Stored facts | `ErrorEntry.sig` / `l1` / `symbol` / `location` / `artifact` / `goal` / `was`; `CaseInfo.sig` / `aliases` | `sbmig/core/models.py`, `sbmig/errors/entries.py` | done |
| Re-sign | records of the changed classes recomputed, cases and scripts moved (whole move, merge, split), old ids kept as aliases; streaming, crash-convergent (`resign-pending.json`, `kb.json`); automatic on the first lookup and after `record_run`, explicit by `sbmig kb reindex [--dry-run]`, inside `kb import` | `sbmig/errors/resign.py`, `sbmig/errors/cases.py`, `sbmig/kb/store.py`, `sbmig/kb/cli.py` | done |
| Exact-key guard | a stored case whose L2 is not the L2 asked for is neither reused nor written (`same_case`, `CaseKeyMismatch`); `kb validate` findings | `sbmig/errors/cases.py`, `sbmig/kb/store.py` | done |
| Independent review | a read-only review reproduced seven defects in the first build of the re-sign (an alias-only merge that moved a live case's script into another case; triggers that never converged for skipped cases and glued lines; a CLI re-sign blind to the in-house prefixes; cut facts; `retire` through an alias hitting a renumbered script; 1 GB peak memory on a 100 MB file) — all fixed, each with a regression test that failed first | `tests/errors/test_resign_review.py` | done |
| Fixtures | replay files re-keyed for the five cases that move: `spring5-security-batch` (4), `boot2-rewrite-excluded` (1) | `fixtures/projects/*/replay/` | done |
| Test collection | `tests/build` (381 tests) had never been part of a run started at the repository root: pytest skips a directory named `build` by default. `norecursedirs` now leaves it in | `pyproject.toml` | done |
| Rehearsal | copies of two stored KBs written by rules 1: five cases moved, every script file byte-identical, untouched lines byte-identical, `kb validate` clean; an older-rules KB re-signs on its first lookup and the HttpHeaders case is found under the new id | scratch | done |
| Docs | INTERFACES "v2.1z-ai", ARCHITECTURE §5, agent-doc 04 / 10, kb-map (md, html, index.html), PROGRESS | `docs/`, `agent-doc/` | done |
| Still merged by name or phrase | members of project-owned types (`…|cannot_find_symbol|save`), syntax errors (`';' expected`), `unreported exception <type>` — to decide from real company cases | — | open |
| Not measured | the re-sign on the company KB and on NFS with three pods; a mixed old / new image roll-out | — | open |

Also this day: the chained remediation ran to its report on the company PC against the real IVAS after one more Windows fix —
`freeze_delivery` re-opened the finished ZIP read-only for `os.fsync`, which Windows refuses with EBADF (`115d537`).

## Status — 2026-11-12, remediations: the report rewritten in workplace Korean

After the first complete run against the real IVAS the user read the Korean `report.md` built earlier the same day: "기계번역처럼
되어서 보는 것도 힘들고 읽는 것도 힘들다". It was a word-for-word rendering of the code vocabulary (govern → 다스리다, path → 들어온
길, version text → 버전 글자, residual → 남긴 항목) with the step log and the codes on the first screen.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Wording | every label, rule output and report sentence rewritten with a glossary (조치 완료, 승인 대기, 직접 확인 필요, 사내 라이브러리 담당자 요청, 조치 전 / 조치 후, 수정본, 결과 ZIP, 적용 범위, 의존 경로, 버전 표기); particles attached to the word before them, none after a data value unless its form never changes | `sbmig/remediations/i18n.py`, `report.py` | done |
| Layout | result block (one verdict per status) → 요약 (two small tables) → 해야 할 일 → 조치 완료 → 승인 대기 → 사내 라이브러리에서 발생한 취약점 → 직접 확인이 필요한 취약점 → 변경하지 않은 것 → 처리 기록 (collapsed; the only place with codes); empty sections left out; the module list once above a table; 의존 경로 as artifactIds; sizes in MB | `sbmig/remediations/report.py` | done |
| Rule coverage | rules for the sentences that still came out in English (Maven readiness, resolution notes, build-setting check details, incomplete-scan reasons); a sentence without a rule is printed as `원문: …` | `sbmig/remediations/i18n.py` | done |
| Page and migration report | `message_ko` / `status_ko` in the status payload, shown by the page; the migration report's remediation section in Korean lines instead of raw count keys | `sbmig/remediations/service.py`, `sbmig/web/static/index.html`, `sbmig/report/markdown.py` | done |
| Guards | tests reject the old words, infrastructure words before the collapsed record, and stand-alone particles — over three sample states, the status × reason matrix and every rule sample | `tests/remediations/test_report.py`, `test_i18n.py`, `tests/report/test_remediation_section_ko.py` | done |
| Docs | INTERFACES "remediations" (presentation), agent-doc 12 (glossary, sections), PROGRESS | `docs/`, `agent-doc/` | done |
| Not aligned yet | the operator chapters still use the earlier coinages (기준 빌드, 후보 빌드, 전달 ZIP, 버전 글자): agent-doc 11, deploy/README §6 — after the user's feedback on the wording | — | open |
| Waiting | the user's read of the new samples; photos of the real report's hardest parts | — | open |

Also this day: pod sizes as the company set them (CPU 2 / 8Gi for the web pod and each of three build pods, `a56116f`).

## Status — 2026-11-12, run flows (full | remediation), Ant refused with a notice, the page (v2.1z-aj)

The user, after the first complete run: already-migrated projects will be checked against IVAS again and again, and
then only the remediation should run — a choice on the page, 전체 진행 / 취약점 해결. Ant → Maven conversion is no longer
wanted ("Maven 변환 후 신청 부탁드립니다." only; keep the code for later). The page gets a temporary name, loses its
description and footer, and runs must be recognisable by the uploaded file's name (everyone sees every run until SSO).

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Contract | `RUN_FLOWS`, `RunReport.flow`; `intake.ant_to_maven: false`, `intake.ant_message`; INTERFACES "v2.1z-aj" | `sbmig/core/models.py`, `config.py`, `config/default.yml`, `docs/INTERFACES.md` | done |
| Remediation flow | `sbmig run --flow remediation`, `Orchestrator.run(flow=)`, both engines: intake without any edit → `chain.run_only` on the uploaded ZIP's own bytes → a short report; no migration step, no LLM, no KB; exit 0 / 2 / 3, `flow=remediation` in the result line, `build=` says what was built; flag `remediation:not-ready` | `sbmig/cli.py`, `sbmig/api.py`, `sbmig/loop/orchestrator.py`, `sbmig/graph/engine.py`, `sbmig/remediations/chain.py`, `sbmig/report/` | done |
| Ant | refused at intake by default with the company's sentence as the reason (both flows); the synthesis kept behind the switch, the `ant-webapp` fixture switches it on | `sbmig/loop/orchestrator.py`, `fixtures/projects/ant-webapp/sbmig.e2e.yml` | done |
| Web | `POST /api/runs?flow=`, `RequestRecord.flow`, Job env `SBMIG_FLOW` checked by the Worker, in-process pass-through; run id `<slug of the file name>-…` (24 characters, `web` without a letter), `upload_name`, `abort_reason` / `abort_reason_ko` | `sbmig/web/` | done |
| Page | header `panacea-remediating-oss`, no description, no footer; 전체 진행 / 취약점 해결; the stage rail and the result follow the flow; file names in the run list; the refusal reason as a sentence | `sbmig/web/static/index.html` | done |
| Korean abort reasons | a pattern for every abort reason reachable at intake and at the start of the remediation flow | `sbmig/report/i18n.py` | done |
| Docs | README, ARCHITECTURE, RUNBOOK, PROGRESS, design README, agent-doc 00 / 02 / 03 / 06 / 07 / 09 / 10 / 11, deploy README / ENV | `docs/`, `agent-doc/`, `deploy/` | done |
| Real Maven | the remediation flow on a migrated result ZIP against the local fake IVAS (`exit=2 build=ok … flow=remediation remediation=AWAITING_APPROVAL`, the uploaded bytes unchanged, `llm=0`); `ant-webapp` with the switch on PASS; the same project refused by default in both flows | scratch, `scripts/e2e.sh --only ant-webapp` | done |
| Known limits | a ZIP whose project sits two or more folders deep is not accepted by the remediation flow; without a root pom the reactor roots are built one by one (no generated aggregator) | — | open |
| Not seen yet | the remediation flow in the cluster (Job mode) and against the real IVAS | — | open |

## Status — 2026-11-12, Korean comments rewritten as hand-written comments

The business team read the Korean docstrings / comments and said they look AI-written ("주석들 너무 ai티 난다"). The user:
keep the English (the working record), rewrite only the Korean "개발자들이 남기는 주석처럼". After a first sample
("경로에서 src/… 이후 부분만 남긴다. 등록부 키로는 쓰지 않는다.") the user added: a comment must say what the function does,
in words a newcomer knows ("등록부 키가 뭔지를 모르겠는데 … 이런 기능을 하는 함수 … 아직 부드럽지가 않네"), and approved the
second sample ("파일 경로에서 ``src/`` 이후 부분만 잘라서 반환한다."). No code changed in this round.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Convention | reader = a developer new to the project; the first sentence says what the code does; length table; plain words instead of project-only words; no em dash / arrow / bold / version tag / date / detached particle in Korean; examples | `docs/v2/CODE-COMMENTS-KO.md` | done |
| Python comments | every Korean docstring part and `#` comment of `sbmig/**/*.py` rewritten (5,286 items in 164 files): a first pass for length and notation, a second for plain purpose-first sentences, a last pass over the lines the worklists did not reach | `sbmig/` | done |
| How it was applied | worklists extracted per file, new Korean returned as JSON, applied by a script from git HEAD: the code is identical (AST without docstrings), English docstring lines and English comments are kept | — | done |
| Page | the HTML / CSS / JS comments of the single-file page (104 comments); nothing the page shows changed | `sbmig/web/static/index.html` | done |
| Config comments | the operator explanations of the five yml files in the same wording (keys, values and commented-out examples untouched) | `config/*.yml` | done |
| Guard | Korean parts of docstrings and comments may not carry an em dash, arrow, bold, `v2.x` tag, ISO date or a detached particle; English parts (also an English sentence quoting Korean) are not checked | `tests/docs/test_korean_comments.py` | done |
| Docs | CLAUDE.md working note, agent-doc 01 / 08, PROGRESS | `CLAUDE.md`, `agent-doc/`, `docs/PROGRESS.md` | done |
| Tests | offline suite 5,061 passed, 58 deselected (one test added for the guard, one for its classifier); the AST without docstrings of all 164 changed Python files equals the commit before | — | done |
| Not changed on purpose | `deploy/` comments: the company keeps hand-filled copies of the manifests, comment churn there would make their manual merge harder | `deploy/` | open (ask first) |

## Status — 2026-11-15, framework projects run in the reduced scope `jdk-jakarta` (v2.1z-ak)

The user: a project that has the in-house framework's core artifact among its dependencies gets "jdk, jakarta 업그레이드만
하고 빌드하고 취약점 점검만 하는 방식" — the artifact may be declared directly or sit in a parent pom. Decisions the same
day: the fix loop runs ("jakarta 때문에 수정루프는 돌아야할거야"), the framework's own version stays ("그대로 두자"), a
presence through another library is checked too (the user was not sure such projects exist). The real artifact name is a
company coordinate and is not in the repository: the company lists it in its `config/artifacts.yml`.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Contract | `framework.artifacts` / `scope` / `transitive` / `recipe_sets`, `FrameworkEvidence` / `FrameworkUse`, `ProjectProfile.framework`, `MigrationPlan.scope`, `FixContext.scope` / `scope_facts`, in-house group `framework` | `sbmig/core/`, `config/default.yml`, `config/artifacts.example.yml`, `docs/INTERFACES.md` "v2.1z-ak" | done |
| Detection | four places: a project pom's `<dependencies>`; inherited from a parent pom outside the project (the as-is effective pom of intake); a bundled jar no pom declares; `dependency:tree` (one more Maven call, only when the first three found nothing). Sources that could not be read are named (`unchecked`) | `sbmig/analyze/framework.py`, `sbmig/build/deptree.py` (`dependency_tree_status`), `Orchestrator._check_framework` | done |
| Plan | scope `jdk-jakarta`: `transform.rewrite` (the sets of `framework.recipe_sets`, default jdk21 + jakarta) → `transform.jsp_jakarta` → `verify.build`; no restructure, no structure review, no `transform.compile`; a full plan is byte-identical | `sbmig/plan/planner.py` | done |
| Run | the JSP rename run by the orchestrator; the parent pom never aligned or replaced (an unresolvable parent aborts); BUILD SUCCESS → success → the chained remediation | `sbmig/loop/orchestrator.py` | done |
| Corrections the restructure used to make | found by the real-Maven e2e: `project.build.sourceEncoding` written BEFORE OpenRewrite (javac's default is UTF-8 since JDK 18; OpenRewrite skipped an MS949 file and left its javax import), the as-is `provided` scopes restored after the rewrite (the jakarta recipe had put the servlet API into the WAR) | `sbmig/restructure/source_encoding.py`, `scope_restore.py`, `Orchestrator._write_encodings_reduced` / `_restore_scopes_reduced`, `ErrorList.add_pom_verify(seen=)` | done |
| Fix loop | version facts from the project's own chain (never the company chain / the target Boot BOM); the framework artifact's version protected (pre-tries skip it, `_framework_guard` rolls back an attempt that changes it or a `<parent>`); a javax-era framework blocked at once naming its owner; any unresolvable parent aborts without the LLM | `sbmig/loop/fixloop.py` | done |
| Prompt | reduced-scope introduction and rules 3 / 8 / 14 in the system prompt (the full rendering is byte-identical), the section "Scope of this run", the verify guide's target | `sbmig/fix/` | done |
| Remediation | group `framework`: the framework and what it brings are residual `inhouse_artifact` (never a proposal or an override); patterns in the policy hash only when present | `sbmig/remediations/inhouse.py` (`InhouseKeys`), `planner.py`, `report.py` | done |
| Report / result line / page | `scope=jdk-jakarta`; the block 사내 프레임워크 프로젝트; no target Boot value for a project that was not converted; sbmig's pom corrections counted apart from build errors; unchanged `X → X` rows left out; Korean rules for the new sentences; the page's label and the stages shown as 하지 않음 | `sbmig/report/`, `sbmig/web/static/index.html` | done |
| Fixtures | stand-in framework `fixtures/libs/example-fw` (core, web, parent); `fw-direct` (MS949 source with a javax import), `fw-parent`, `fw-transitive` (`servlet_jakarta_10` listed), `fw-transitive-note` (full migration by `framework.transitive: note`); new e2e checks (`journal_sequence`, `journal_events_absent`, `archive_entries`, dotted journal keys) | `fixtures/`, `scripts/e2e.py`, `tests/fixtures/` | done |
| Real-Maven e2e | the four fixtures: 4/4 PASS. The three reduced runs: plan `transform.rewrite`, `transform.jsp_jakarta`, `verify.build`, BUILD SUCCESS, 0 LLM calls, 13–15 s each; the WAR holds no servlet API jar; the MS949 file's javax import is converted and its Korean bytes are intact. `fw-transitive-note`: the full migration, 1 LLM call (the structure review) | `out/e2e/summary.md` | done |
| Real-Maven e2e, every fixture | 48 fixtures: 46 PASS in the full run; `boot2-method-rename` and `boot2-fix-failures` failed because their replay answers were still keyed by the case id of signature rules 1 (`8bb4fd4a4a`; rules 2 give `21175ead2d` — the member symbol carries its owner type since v2.1z-ai, whose round had not re-run the real-Maven e2e): replay keys, `expected.json` and the fixture test moved, both re-run PASS. No other fixture asks for an answer that is missing | `fixtures/projects/boot2-method-rename`, `boot2-fix-failures`, `tests/fixtures/test_fixture_projects.py` | done |
| Docs | `agent-doc/13-framework-projects.md` (new) and the lines in 00–07, 10–12; README; design README §3 / §4.9; RUNBOOK §0.3; `deploy/README.md` §7; PROGRESS; CLAUDE.md | `agent-doc/`, `docs/`, `deploy/README.md` | done |
| Tests | offline suite 5,356 passed, 62 deselected (295 tests added: detection, the reduced plan, the orchestrator steps, the fix loop guard and facts, the prompt variants, the remediation group, the report, the fixture checks) | — | done |
| The company's part | two lines in the company `config/artifacts.yml` (`framework:` / `artifacts: ["<artifactId>"]`), then the image rebuilt (the file is baked in) | company side | open |
| Known limits | a framework still compiled against javax cannot work with jakarta project code while its version is kept: such a run ends BLOCKED naming the framework. The standard jakarta recipe ends on Jakarta EE 9 (servlet 5.0); `servlet_jakarta_10` is the company's choice. The full flow still writes the source encoding after OpenRewrite (the same MS949 skip exists there). A parent outside the project that sets only the compiler plugin's `<encoding>` is not seen | — | open |
| Not seen yet | a real company framework project; the chained remediation on one against the real IVAS; the page in Job mode | — | open |

## Status — 2026-11-17, Maven's `.m2` (settings.xml and the local repository) lives at `/data/.m2` (v2.1z-al)

The user, about the pods: "우리 이거 파드에 두면 안되서 pvc에 두는건데 /data/.m2에 뒀으면 좋겠어 일관되게!", then
"Settings도 저기로 옮겨가야하지않아!?" — `/data/.m2` is to the pods what `~/.m2` is on a PC. Before: the local
repository on a second PVC (`sbmig-m2` at `/home/sbmig/.m2`, `SBMIG_BUILD__LOCAL_REPO: "null"`), settings.xml a
ConfigMap file at `/etc/sbmig/settings.xml`.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Local repository | `SBMIG_BUILD__LOCAL_REPO` = `/data/.m2/repository` in 40 / 80 / 81 (slots: `repository-slot2`, `-slot3`); the `m2` volume and PVC `sbmig-m2` removed from 40 / 81 / 10 — one PVC (`sbmig-data`); 80 mounts its `m2` volume at `/data/.m2` | `deploy/k8s/` | done |
| settings.xml | a real file on the data volume, `/data/.m2/settings.xml` (`SBMIG_BUILD__SETTINGS_FILE` in 40 / 81); the operator copies it there; ConfigMap `sbmig-config` is the template (80 still mounts it at the same path, inside its emptyDir). Not a ConfigMap mount nested in the NFS volume: the runtime would have to create the mount point on NFS as root, which a root-squashing export refuses | `deploy/k8s/`, `deploy/README.md` §3 | done |
| A missing settings file fails early | preflight: `build.settings_file` set and not a readable file → flags `settings-not-found`, `infra:maven`, abort at intake (exit 3) before any Maven call, in both run flows; Korean reason on the page; one WARNING at web-pod start | `sbmig/loop/orchestrator.py`, `sbmig/report/i18n.py`, `sbmig/web/runs.py` | done |
| Image / worker | `VOLUME ["/data"]`; the worker's pod-local fallback message names the volume that holds `build.local_repo` | `deploy/docker/Dockerfile`, `sbmig/web/worker.py` | done |
| Docs | the operator list for an existing deployment (copy the file first, then the manifest lines, `sbmig-job-template`, restart), `deploy/ENV.md`, INTERFACES "v2.1z-al", RUNBOOK, agent-doc 02 / 09, CLAUDE.md | `deploy/README.md`, `docs/`, `agent-doc/` | done |
| Tests | offline suite 5,375 passed, 62 deselected (19 added: the manifest invariants, the preflight check in both flows and both engines, the startup warning, the Korean reason, no path leak into a local-job run) | — | done |
| The company's part | copy the settings file while the old ConfigMap mount is still there, change the lines in the hand-filled 40 / 81, re-create ConfigMap `sbmig-job-template`, restart the web pod; the first build per slot downloads its dependencies again; PVC `sbmig-m2` may be deleted once the new location works | company side | open |
| Not seen yet | the new layout on the company cluster (NFS) | — | open |

## Status — 2026-11-17, the remediation says where a library comes from (v2.1z-am)

The user read a real report from the company cluster: 조치 완료 and 사내 라이브러리에서 발생한 취약점 came out well; four
things did not. "루트 pom을 상속하지 않는 모듈이라는게 뭔지 모르겠어." "일부 모듈은 사내 라이브러리에서 가져옴. 이것도
결국 사내 라이브러리에 속해야 하는거 아니야?" "얘도 좀 어디서 발생 되었는지 알아야 조치를 할거 같아!" "IVAS에서는
2.2.0.release … 메이븐은 2.2.0.RELEASE … upper건 lower건 적용하게 해줘야" "classifier가 붙은 의존성은 뭐야?"

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Contract | `ModuleSource` (how one module gets the library); `InventoryItem.sources` / `reported_ga` / `reported_version` / `variants`; `Residual.sources` / `reported_version`; all default empty, an older `state.json` loads and renders as before | `sbmig/remediations/models.py`, `docs/INTERFACES.md` "v2.1z-am" | done |
| Matching ignores case | one helper (`version_key`, `ga_key`, `same_version`, `same_ga`): exact g:a first, case-insensitive only when no exact g:a resolves; findings differing only by case are one group; items carry Maven's spelling, the IVAS spelling goes to `reported_*`; the resolution check, the rejected bookkeeping, the counts and the residual merge use it | `sbmig/remediations/matching.py`, `inventory.py`, `apply.py`, `planner.py`, `graph.py` | done |
| In-house split by module | the modules that get a library through an in-house artifact form their own item (residual `inhouse_artifact`); the other modules are planned by their own facts. An editable version text is never split (it is the project's own). `Residual.inhouse` only on in-house residuals; the note "일부 모듈은 …" is gone | `inventory.py`, `planner.py` | done |
| Provenance | one `ModuleSource` per module (origin, path, declaration line, manager, in-house artifacts, variant) on every item and residual | `inventory.py`, `planner.py`, `graph.py` | done |
| Variant overrides | the override entry carries the dependency's `<type>` / `<classifier>`; one proposal per management key, each approved on its own; the plain-jar entry text and its `proposal_hash` unchanged; existing-entry, declared-version and resolution checks compare the full key; `locate_override(…, type_, classifier, pom)` works for any project pom (only the root is used) | `apply.py`, `planner.py` | done |
| Report | 들어온 경로 under the 직접 확인 tables (per module when sources differ) and, where the 의존 경로 column does not already say it, under the 사내 라이브러리 tables; `not_inheriting_root` retitled 모듈 pom에 직접 지정해야 하는 버전 and explained without inheritance words; a classifier explained in one sentence; `2.2.0.RELEASE (IVAS 표기: 2.2.0.release)`; Korean rules for the new sentences and for three structure-check messages that used to print as 원문 | `sbmig/remediations/report.py`, `i18n.py` | done |
| Docs | agent-doc 11 / 12 (the per-module in-house rule, the count semantics, 들어온 경로), INTERFACES, CLAUDE.md | `agent-doc/`, `docs/`, `CLAUDE.md` | done |
| Tests | offline suite 5,470 passed, 62 deselected (95 added: the matching helper, the split and the sources in the inventory, variant overrides incl. byte identity of the plain entry, the in-house planner cases, a fake flow with lower-cased IVAS versions, the report sources and wording, the i18n samples) | — | done |
| Open, the user's decision | override proposals in the module's own pom for modules that do not inherit the project root (asked 2026-11-17 with a recommendation; the user asked which cases it covers). Until then such libraries stay under 직접 확인 with their paths | — | open |
| Known gap | an existing root entry for a classifier changed by version text is verified at g:a level | `apply.verify_resolution` | open |
| Not seen yet | the changed report on a real company run | — | open |

## Status — 2026-11-17, override proposals in a module's own pom, chosen by the owners; settings.xml seeded from the ConfigMap (v2.1z-an)

The user, after asking which cases a module-level entry covers and whether it still works when a parent brings a
version: "일단 본인들이 선택하도록 만들자. 취약점 해결이니까 선택해서 박을지 아니면 검토 후에 진행할지는 본인들 선택으로
할 수 있도록 해야할것 같아!" And, reading the deployment steps of v2.1z-al: "configmap 에 설정되어있으면 파드 배포할때
자동으로 나가는게 아니야?" — the hand copy of settings.xml was an out-of-band step.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Module-level proposals | a library that reaches a module transitively (or through a parent / BOM outside the project that is not in-house) and whose module does not inherit the project root: one `managed_override` proposal per (module pom, management key) inserting the entry into that module's own pom; modules that inherit the root keep the root entry; existing-entry, declared-version and placement checks per target pom. Switch `remediation.module_overrides` (default true; in the policy hash only when false) | `sbmig/remediations/planner.py`, `apply.py`, `graph.py`, `sbmig/core/config.py`, `config/default.yml` | done |
| Always the owners' choice | every such proposal waits for approval whatever `require_approval` says; the run stays `AWAITING_APPROVAL` until they decide (at once or after their review); checked = applied, unchecked = reported as their choice with the pom, the entry and the path | unchanged rule, `report.py` | done |
| An entry without effect | an inserted entry that does not change the resolved version (a dependency declared with a version wins) is removed again, the candidate is rebuilt once and the rest of the round is kept: `decision: "ineffective"`, one residual per library naming the poms, journal `override_ineffective`. A version TEXT change without effect, any other verification problem, a second failure or no time left keep `FAILED resolution_mismatch` | `apply.split_ineffective`, `graph.py` | done |
| Approval screen | proposals grouped by library (+ type / classifier) with a group checkbox; each row says which pom is edited and how the library arrives; 전체 선택 / 전체 해제; the button reads 선택한 N건 적용; a notice that nothing is applied until then; the selection survives the status refresh; verified in a browser against a fake server (12 proposals, 390 px and wide, keyboard) | `sbmig/web/static/index.html` | done |
| Report | 승인 대기 grouped by library, one line per pom (pom, entry, 들어온 경로); new section 선택하지 않아 적용하지 않은 변경; group 버전 지정을 넣어도 바뀌지 않는 버전; the top of the report tells the owner to choose on the page; Korean rules for every new sentence | `sbmig/remediations/report.py`, `i18n.py` | done |
| settings.xml from the ConfigMap | ConfigMap `sbmig-config` is the source again: the web pod mounts it at `/etc/sbmig/settings.xml` and, at start, copies it to `/data/.m2/settings.xml` (`SBMIG_SETTINGS_SEED`, atomic replace, no write when equal, a WARNING when it cannot); Job pods read the file on the shared volume; the hand copy is gone from every document. `SBMIG_REMEDIATION__MODULE_OVERRIDES` line in `sbmig-env` (commented) and 81 | `sbmig/web/runs.py`, `contract.py`, `localjob.py`, `deploy/k8s/20`, `40`, `81`, `deploy/README.md`, `deploy/ENV.md` | done |
| Docs | INTERFACES "v2.1z-an" and the seed in "v2.1z-al", agent-doc 09 / 11 / 12, RUNBOOK, PROGRESS, CLAUDE.md | `docs/`, `agent-doc/` | done |
| Tests | offline suite 5,552 passed, 62 deselected (82 added: module-level proposals incl. approve-one-reject-other, existing entries, variants, a DTD pom, hash and plan pins; the drop-and-rebuild path; the report sections and Korean rules; the page; the settings seed and the manifest invariants) | — | done |
| Known gaps | a dropped entry's residual merges into an existing `manual_review` residual of the same library and version, whose earlier detail then stands; an existing root entry for a classifier changed by version text is verified at g:a level | `graph._merge_residuals`, `apply.verify_resolution` | open |
| Not seen yet | module-level proposals and the new approval screen on a real company run; the seeded settings file on the company cluster (NFS) | — | open |

## Status — 2026-11-17, settings.xml is the ConfigMap mounted at `/data/.m2/settings.xml`; the copy is gone

The user, on the seed copy of v2.1z-an: "40번 SBMIG_SETTINGS_SEED는 필요없는내용 아니야?" … "어차피 보내서 웹 파드 재배포
하면 복사 필요 없는거 아냐? 만들어지는거 아니야? 저 복사로직이 필요한 이유가 뭐야?" After the explanation (a ConfigMap
file attached inside the NFS volume needs its attachment point to exist there; the runtime would create it as root,
which a root-squashing export refuses): "내가 쉘로 붙어서 .m2파일을 만들어 두면 될까!?" → "지금 만들어 두었어!"

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Delivery | settings.xml reaches every pod that runs Maven only through the ConfigMap mount: 40 and 81 mount `sbmig-config`'s `settings.xml` at `/data/.m2/settings.xml` (inside the `/data` PVC mount), 80 inside its emptyDir; `SBMIG_BUILD__SETTINGS_FILE` unchanged | `deploy/k8s/40`, `81`, `80`, `20` | done |
| Copy removed | `seed_settings_file`, `SBMIG_SETTINGS_SEED`, their constants, tests and every sentence about seeding | `sbmig/web/runs.py`, `contract.py`, `localjob.py`, docs | done |
| Mount point on a fresh volume | 40 has an initContainer (same image and user, mounts only `data`) that runs `mkdir -p /data/.m2 && touch /data/.m2/settings.xml`, so the attachment point is created by the pod's own user and nothing has to be created on NFS as root; optional where it was created by hand (the company cluster) | `deploy/k8s/40-deployment.yaml` | done |
| An empty settings file | a zero-byte file at `build.settings_file` (the mount is missing) aborts at intake like a missing one (`settings-not-found`), with its own reason in English and Korean; the web pod's startup WARNING covers it | `sbmig/loop/orchestrator.py`, `sbmig/report/i18n.py`, `sbmig/web/runs.py` | done |
| Docs | why the mount point must exist, what a failure looks like (`describe pod` Events) and the fallback to `/etc/sbmig/settings.xml`; the operator's line list | `deploy/README.md`, `deploy/ENV.md`, INTERFACES "v2.1z-al", RUNBOOK, agent-doc 02 / 09, CLAUDE.md | done |
| Tests | offline suite 5,546 passed, 62 deselected (the manifest invariants for the nested mount and the initContainer, the empty-file preflight case in both flows, its Korean reason, the startup warning; the seed tests removed) | — | done |
| Not seen yet | the nested mount and the initContainer on a cluster — not run here (no local cluster was up) nor on the company's NFS; the fallback is one path change | — | open |

## Status — 2026-11-17, settings.xml is a plain file on the data volume

The nested ConfigMap mount of the round above was deployed on the company cluster and stopped at its first step: the
initContainer failed with `touch: cannot touch '/data/.m2/settings.xml': Permission denied` (the mount point the user had
made by hand belongs to another user than the pod's). The user then asked the simpler question — "어차피 /data 볼륨
마운트를 하는데 /data/.m2를 마운트를 별도로 해야해? 하나 마운트 된곳에다가 다같이 쓰면 안되는거야?" — and decided: "어차피
settings.xml은 바뀔일이 거의 없잖아? 일반 파일로 두고 가는것도 좋을거 같은데!"

| Item | Deliverable | Where | Status |
|---|---|---|---|
| The file | `/data/.m2/settings.xml` is a plain file on PVC `sbmig-data`, like `~/.m2/settings.xml` on a PC; `SBMIG_BUILD__SETTINGS_FILE` unchanged in 40 / 80 / 81 | `deploy/k8s/40`, `81`, `80` | done |
| Nothing mounted inside `/data` | 40 and 81 mount only `data` at `/data`; the initContainer is gone; 81 has no `config` volume (it stays as commented lines for `artifacts.yml` by ConfigMap) | `deploy/k8s/40`, `81`, `tests/deploy/test_manifests.py` | done |
| Source and copy | ConfigMap `sbmig-config` stays the reviewed source: 40 mounts it read-only at `/etc/sbmig/settings.xml`, the operator copies it once as the pod's user (`mkdir -p /data/.m2 && cp /etc/sbmig/settings.xml /data/.m2/settings.xml`), again after each change; no copy code in sbmig | `deploy/README.md` §3, `20-configmap.yaml` | done |
| 80 | no data PVC, so it keeps the ConfigMap file mounted at `/data/.m2/settings.xml` inside its emptyDir | `80-build-job.template.yaml` | done |
| Messages | the missing-file and empty-file abort (`settings-not-found`) and the web pod's startup WARNING point at the copy, in English and Korean | `sbmig/loop/orchestrator.py`, `sbmig/web/runs.py`, `sbmig/report/i18n.py` | done |
| Folder owner | `/data/.m2` must be writable by the pod's user (uid 1000); the check and the remedy for a folder made by another user are in the operator text | `deploy/README.md` §3 | done |
| Image | `VOLUME ["/data"]` only since the `.m2` move; a hand-kept Dockerfile with `/home/sbmig/.m2` in that line can drop it (no effect in Kubernetes) | `deploy/docker/Dockerfile` | done |
| Not seen yet | the copy and the first build on the company cluster (the user is deploying) | — | open |

## Status — 2026-11-17, the admin page: token usage per project and log download (v2.1z-ao)

The user, while waiting for the deployment: "현재까지 프로젝트 별로 사용된 토큰량 볼 수 있는 페이지가 필요한데, 하드코딩으로
[a fixed password]으로 접속 할 수 있는 url하나 fastapi에 붙여서 해당 비밀번호로 접속해서 볼 수 있도록 하나 하자. 그리고 총
로그들 다운로드 받을 수 있도록도 하고!"

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Page and routes | `GET /admin` (one static file, not linked from the main page) and `/admin/api/login`, `logout`, `session`, `usage`, `logs.zip`, `runs/{run_id}/logs.zip` (+ the `…/check` preflights of the review round) | `sbmig/web/admin.py`, `sbmig/web/static/admin.html`, `sbmig/web/app.py` | done |
| Password | built in as a salted PBKDF2 hash (the plain text holds a company name and never enters the repository); a non-empty `SBMIG_ADMIN_PASSWORD` replaces it (web pod only, a secret name, dropped from a `local-job` child); session token in process memory, cookie `sbmig_admin` for 12 h; 5 failures per address in 10 minutes → 429 | `sbmig/web/admin.py`, `sbmig/web/localjob.py` | done |
| Usage | read from the run folders at each request, grouped by the uploaded file name: `report.json` (`llm_usage`, `llm_usage_by_model`, `llm_cost`), else the `llm call … in=… out=…` lines of `sbmig.log`; a cost sum is null when any run in it is unpriced | `sbmig/web/admin.py` | done |
| Logs | a ZIP per run or for all runs: `sbmig.log`, `journal.jsonl`, `control/request.json`, and `remediation/remediation.log` once nothing writes it any more | `sbmig/web/admin.py` | done |
| Docs | contract, operator text, repo map | INTERFACES "v2.1z-ao", `deploy/README.md`, `deploy/ENV.md`, agent-doc 01 / 09, `CLAUDE.md`, PROGRESS | done |
| Not seen yet | the page on the company cluster (it arrives with the next image) | — | open |

## Status — 2026-11-17, what the three-pods review found (v2.1z-ap)

The user, after the admin page: "그거 작업 끝나면 3개 병렬실행에 문제될만한 기능이 있을지 검토한번만 해줘!" Four read-only
reviewers went through everything added since the last concurrency round (v2.1z-ag … v2.1z-ao) and reproduced each
finding with a scratch test before reporting it. One of those scratch tests (a log appended without a limit while it was
zipped) filled the developer's disk; briefs now require a size cap and a time cap for any test that writes in a loop.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Maven and build environment | reviewed, nothing found for three pods (each slot its own repository, settings read-only); in-process mode only: a resumed chained remediation now uses the chained run's own repository, the standalone upload keeps `<repo>-remediation` | `sbmig/remediations/service.py` | done |
| KB: scripts of two scopes in one case | `CaseScript.scope` / `ScriptRun.scope` (`""` = `full`); reuse ranks (same scope, proven, version), a version of the other scope is tried only after the run's own and once per case and run; counters, `last_failure` and proven status count own-scope runs only; a framework-guard rollback of an other-scope version is the run result `out_of_scope`, not a failure; the hint line labels a solution from the other scope; `kb cases show` and `cases.md` print the scope | `sbmig/core/models.py`, `sbmig/errors/cases.py`, `sbmig/kb/store.py`, `sbmig/kb/cli.py`, `sbmig/triage/scripts.py`, `sbmig/loop/fixloop.py` | done |
| KB: a case id moved by a re-sign while a pod held it | `credit` follows the moved case's aliases (by the code that ran), else one WARNING; an augment is stored in the moved case when the L2 matches; a `parent` the case does not have is dropped | `sbmig/errors/cases.py` | done |
| Remediation: one driver per run folder | `<run>/remediation/claim.json` created exclusively by whatever drives the state, released on every end, refreshed every 30 s, stale after 600 s or a dead pid on the same host (journal `remediation_claim_taken_over`); a second process refuses and changes nothing; the web pod's approval write answers 409 while a live claim exists | `sbmig/remediations/chain.py`, `service.py` | done |
| Remediation: a kill during drop-and-rebuild | state (`applied`, the residual, `next_node=apply`) is saved before the candidate is removed; marker `rounds/<n>/candidate.ready.json` — no build and no delivery of a candidate without it | `sbmig/remediations/graph.py` | done |
| Remediation: proposals that come back after a policy change | `state.message` says why (English + Korean), journal `approvals_dropped` | `sbmig/remediations/graph.py`, `i18n.py` | done |
| Admin log ZIP: a log still being written | `remediation/remediation.log` follows the remediation API's own withholding rule (an active or recovered resume included) | `sbmig/web/admin.py` | done |
| Admin log ZIP: disk use | built in the pod's local temp dir, one at a time (409), 2 GiB cap (413), 1 GiB free floor (507), files over 512 MiB skipped and listed, members copied up to their size at the start, preflight routes and Korean messages on the page; the hour-old sweep is gone | `sbmig/web/admin.py`, `sbmig/web/static/admin.html` | done |
| Checked, nothing found | double resume on the Job side, slots and the FIFO line, approvals validation, env pins, the usage scan skipping `_admin` (by code reading; part of the web review's own tests never ran because of the disk incident) | — | done |
| Docs | INTERFACES "v2.1z-ap" (+ "v2.1z-ao" log rules), agent-doc 04 / 11 / 12, `deploy/README.md`, `CLAUDE.md`, PROGRESS | — | done |
| Tests | offline suite 5,639 passed, 62 deselected (this round and the two rounds above: admin page, plain settings file) | — | done |
| Known gaps | a kill between moving an earlier verified ZIP aside and freezing a failed candidate leaves the verified ZIP on disk without a pointer in the state (older than this round); the refused second resume's sentence is in `sbmig.log` only, not in `remediation-job-status.json`; the web pod's local temp dir is node disk without an `ephemeral-storage` limit in the manifests | — | open |
| Not seen yet | three pods on the company cluster / NFS | — | open |

## Status — 2026-11-17, a build pod that does not start (v2.1z-aq)

The first two uploads at once on the company cluster: one build pod ran, the other stayed in `ContainerCreating` for
28 minutes — "이거 죽이는 방법좀 알려줘 이거 왜 둘이 동시에 넣으니까 하나는 생성만 계속 시도하지?" The pods had landed on
different nodes and the second node could not mount the NFS volume (`FailedMount`, `mount.nfs: rpc.statd is not running
but is required for remote locking`): a node setup problem, the infra team's to fix. Two gaps on our side showed: the
stop button waited the whole 45-minute grace for a pod that had no Worker to read the stop file, and nothing on the
page said why the pod did not start.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Stop before the pod started | a stop while the Job is `Creating` / `Pending` deletes our Job at once (both labels, as before), ends STOPPED, frees the slot; journal `job_deleted_before_start`; a running pod keeps the grace; a running remediation resume is never deleted | `sbmig/web/runs.py`, `sbmig/web/k8s.py` | done |
| Why the pod does not start | after `SBMIG_JOB_PENDING_NOTICE_S` (120) the web pod reads the container's waiting reason, the scheduling condition and the pod's events and shows a Korean sentence by reason family plus the raw line under the pod step; `status()` carries `job.pending`; journal `job_pod_pending`, one WARNING per reason; never fails the run or frees the slot | `sbmig/web/runs.py`, `sbmig/web/k8s.py`, `sbmig/web/static/index.html` | done |
| Events permission | `list events` asked once at startup (denied = one info line, the page then points at `kubectl describe pod`); added to the service-account RBAC manifest | `sbmig/web/runs.py`, `deploy/k8s/45-web-rbac.yaml` | done |
| Operator text | what `ContainerCreating` for minutes means, the Events lines and what to do (the `rpc.statd` case of this run included: start statd on the node or mount with `nfsvers=4.1` / `nolock`; sbmig's own locks are exclusive creates and need no NFS lock service; `nodeSelector` in the 81 template as a stopgap), how to end such a run | `deploy/README.md` §3, `deploy/ENV.md`, INTERFACES "v2.1z-aq", agent-doc 03 / 09 / 10 | done |
| Tests | offline suite 5,672 passed, 62 deselected | — | done |
| Not seen yet | the notice and the immediate stop on the company cluster; whether the kubeconfig account may list events | — | open |
| Maven repository shared by the build pods | asked by the business team, decided the same day: the per-slot repositories stay ("일단!! 이걸로 가고! 나중에 얘기나오면 공용으로 해결봐야할거같아!"). If it comes back: slot 1's repository as a read-only tail for slots 2 / 3 (`maven.repo.local.tail`, Maven ≥ 3.9.0) behind a switch; one repository with Maven's `file-lock` named locks needs NFS locks that work across nodes (NFSv4.1 or statd everywhere, never `nolock`) | — | open |

## Status — 2026-11-17, disk walls for test runs

A review subagent's scratch test reproduced "zip a log while it is being appended" with a writer thread that had no
size limit and no time limit; two runs wrote one 118 GB file into pytest's temp folder and filled the developer's
disk, and every other session on the machine started failing. The briefs already got a written rule that day. The user
asked to tighten it ("응 한번 조여줘봐!"): limits that hold when a brief forgets them.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Walls on every pytest run under the repository | per-file size cap (`RLIMIT_FSIZE`, 1024 MiB: the writer fails with `File too large`), free-space floor (5120 MiB, checked before the run and every second), cap on the run's own basetemp (4096 MiB, walked at most ~5 % of the time); a trip prints `bounded: STOPPED: <reason>` past pytest's capture and exits 125; the header's `bounded:` line shows the limits in force; env `BOUNDED_FILE_MB` / `BOUNDED_FLOOR_MB` / `BOUNDED_GROWTH_MB`, `0` = off | `conftest.py` (root) | done |
| Wrapper for everything else | `scripts/bounded.py [--file-mb N] [--seconds N] [--tmp-mb N] [--floor-mb N] [--tmp DIR] [--keep] -- <command>`: the same caps in the child, a wall-clock cap (the whole process group is stopped), the command's `TMPDIR` is a folder the wrapper measures and removes, nothing is left running after the command; exit 124 time, 125 disk, 126 refused, 127 not started | `scripts/bounded.py` | done |
| Working rules | scratch tests live under `out/scratch/<topic>/` so the root conftest applies; a pytest run without the `bounded:` header line has no wall; anything else goes through the wrapper; a run that timed out or was stopped is not started again before looking at what it wrote | `CLAUDE.md` "How to work here" | done |
| Tests | `tests/devtools` (41: the wrapper end to end with small caps, the decision logic with fakes, the suite guard in a throwaway project); offline suite 5,713 passed, 62 deselected (its basetemp held about 360 MB) | `tests/devtools/` | done |
| Known limits | a test outside the repository run without the wrapper has no wall; the basetemp is read through pytest's private `_tmp_path_factory._basetemp` (a rename would be caught by `test_growth_cap_stops_the_process_with_125`); no per-test time cap inside pytest (the wrapper's `--seconds` covers a whole run); the file-size cap does not exist on Windows (the header says so) | — | open |

## Status — 2026-11-18, no proposal waits for approval (v2.1z-ar)

Relayed from the project teams: "취약점진단 승인 없애고 그냥 쭉 다 일괄 승인해서 진행해서 결과만 알려 달래! 여기 빌드파드
제한이 3개니까 이쪽까지 승인까지 하긴 힘들다고!" An approval ended the build pod and its resume took a second pod out of
three. The shipped configuration now applies every proposal on its own; approval stays in the code as an opt-in.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Defaults and the one rule | `remediation.always_approve` defaults to `[]`; `requires_approval = require_approval or (risks ∩ always_approve)`; the planner's fixed rule "an override entry always waits" and its note sentence are gone | `sbmig/core/config.py`, `config/default.yml`, `sbmig/remediations/planner.py` | done |
| One pod | with the shipped configuration no run saves `AWAITING_APPROVAL`; a chained remediation ends in the migration's build pod (a further pod only after a stop, `chain_budget` or `AWAITING_CONFIRMATION`) | `tests/remediations/test_no_approval.py` | done |
| Runs left waiting by an earlier version | one press of the page's apply button: the resume plans again under the new policy hash, unchecked proposals stay rejected, the rest is applied, no second wait | `tests/remediations/test_no_approval.py` | done |
| Report | 조치 완료 gets the column 「주의」 when an applied change carries a risk flag (unchanged bytes without one); 해야 할 일 gets 「자동으로 적용한 변경 확인하기 (N건)」 for changes applied with decision `auto` and a flag; the list under a grouped library reads "수정한 pom" there | `sbmig/remediations/report.py` | done |
| Page | the rail note no longer speaks of approved changes; the approval screen is unchanged and appears only with approval switched on | `sbmig/web/static/index.html` | done |
| Switching approval on | `SBMIG_REMEDIATION__REQUIRE_APPROVAL: "true"` in `sbmig-env` (every proposal) or `remediation.always_approve` in the company yml (single classes; no env key, the Job template passes none) | `deploy/README.md` §6, `deploy/ENV.md`, `agent-doc/11-remediations.md` | done |
| Operator text | the approval rule, how to read 「주의」 and the new step, the passage for an existing installation | `agent-doc/11-remediations.md`, `agent-doc/12-remediation-report.md`, `deploy/README.md`, `docs/RUNBOOK.md`, `docs/ARCHITECTURE.md` | done |
| Disk walls: a faked `shutil.disk_usage` | a product test fakes `shutil.disk_usage` ("disk full"); the watch thread of the same pytest run could read the fake and stop the run with exit 125. The probe is bound when `scripts/bounded.py` is loaded | `scripts/bounded.py`, `tests/devtools/test_bounded.py` | done |
| A timing race in a test | the pod-pending test read the journal right after the status it polled for; it waits for the journal line now | `tests/web/test_pod_not_started.py` | done |
| Tests | offline suite 5,736 passed, 62 deselected | — | done |
| Known limits | a change set that breaks the candidate build fails as a whole (`candidate_build_failed`; the failed candidate is delivered and marked): nothing is retried without single proposals, so one breaking major change costs the safe changes of that round too. A deployment whose `sbmig-env` has `SBMIG_REMEDIATION__REQUIRE_APPROVAL: "true"` keeps approval on | — | open |
| Not seen yet | an unattended remediation on the company cluster (how often a major change breaks the build, whether the teams read 「주의」) | — | open |

## Status — 2026-11-18, the Korean report.md is a guide for the requester (v2.1z-as)

The user read a company report and found it hard to read: "너무 기계적으로 리포트가 나왔다". Its purpose in their words:
a guide for the person who asked for the migration ("우리 이렇게 마이그레이션 했고 이런거 확인해주세요~"); no error lists,
no per-round fix tables, the modified files with their final diff; the head table reduced to six rows; the words 사유,
관리됨 and "as-is 버전으로 고정했다" named as odd.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Two renderers | `report.language: ko` renders the guide, written in Korean directly: head table (결과, SBMIG-RESULT, 전환 후, 실행 ID, 시작 / 종료, 플래그) → 전환 내용 → 확인해 주세요 → 코드 수정 내역 → 해결하지 못한 오류 → 진행하지 않은 항목 → special sections → 참고; `en` keeps the diagnostic layout byte for byte | `sbmig/report/guide_ko.py`, `sbmig/report/markdown.py` (hook), `tests/report/test_guide_ko.py`, `tests/report/golden/` | done |
| One net diff per modified file | `RunReport.code_changes` / `code_changes_total` / `code_changes_base`: the change of each file between the commit right after the automatic conversion and the final tree, with the LLM's change sentences and the cause; caps 30 files with diff / 80 lines / 500 listed; mode-only changes left out | `sbmig/report/changes.py`, `sbmig/loop/orchestrator.py`, `sbmig/core/workspace.py`, `tests/report/test_code_changes.py`, `tests/loop/test_code_changes_flow.py` | done |
| Library advisories in Korean | `title_ko` / `summary_ko` / `followup_ko` / `replacement_ko` for all 67 entries; an item of 확인해 주세요 = the title sentence, what the run did, then 대체할 라이브러리 / 설명 / 할 일 / 수정한 파일 / 문서 | `knowledge/libraries/advisories.yml`, `sbmig/advisory/evaluate.py`, `tests/advisory/test_korean_texts.py` | done |
| The remaining translated lines | 204 of 344 phrase values and 58 of 80 line rules reworded (polite 합니다체, no word-for-word code vocabulary), 52 rules added for texts that used to stay English; tests forbid the plain style, "~할 것" endings and the banned words | `sbmig/report/i18n.py`, `tests/report/test_report_i18n.py` | done |
| Explanations of the LLM | the fix prompt asks for `<analysis>` / `<solution>`, the review prompt for its problem / hint / analysis, in the language of the change descriptions (Korean with `report.language: ko`) | `sbmig/fix/prompts/script_user_v1.md.j2`, `sbmig/review/prompts/review_v1.md` | done |
| Operator and design text | the report chapter of the design README, the agent-doc pack, RUNBOOK, ARCHITECTURE, config comments | `docs/migration-agent/README.md`, `agent-doc/`, `docs/` | done |
| Known limits | texts the LLM stored in the KB earlier stay in their language; a few follow-up families are still English (the web.xml registration lines, the operator-check guide line generated in code); the 구분 column of 진행하지 않은 항목 shows the reason code; the Korean report's remediation section and the remediation report keep their own vocabulary (라운드, 사유) | — | open |
| Not seen yet | a company run's report in the new form | — | open |

## Status — 2026-11-18, Hystrix is replaced with Resilience4j by a recipe again (v2.1z-at)

In the same report the user saw Hystrix and a Sleuth artifact kept at their as-is versions while Springfox was
replaced, and remembered an automatic replacement. It had existed (round 6, an in-house recipe) and was deleted with
the v1 flow; since then the as-is version was carried over, the old jar compiled and the build was green although
Hystrix does not work on Boot 4. Decision: "이게 동작하지 않는건 되살려서 동작하도록 해주는건 맞는거 같아!"

| Item | Deliverable | Where | Status |
|---|---|---|---|
| The recipe | composite `com.company.migrate.HystrixToResilience4j`: `@HystrixCommand` → `@CircuitBreaker`, the starters swapped, the Hystrix artifacts and enable-annotations removed; it writes no version | `knowledge/recipes/base/hystrix-to-resilience4j.yml`, `knowledge/recipes/catalog.yml` | done |
| When it runs | set `openrewrite.recipes.hystrix_resilience4j` (`[]` = off), planned when the analyzer finds `hystrix`, after Java 21 / jakarta and before the Framework / Boot sets in the one OpenRewrite run; in the framework scope only when `framework.recipe_sets` names it | `config/default.yml`, `sbmig/plan/planner.py`, `sbmig/plan/catalog.py`, `sbmig/rewrite/runner.py` | done |
| Versions | the new starter leaves the recipe without a version: the upgraded Spring Cloud BOM manages it (the Boot umbrella adds the BOM when a Boot project has none; the restructure imports it for a non-Boot Spring project); otherwise the existing repository lookup | — | done |
| Code the recipe cannot port | `extends HystrixCommand` no longer compiles and is ported by the fix loop with the `## fix-loop: hystrix` note | `knowledge/notes/spring-cloud.md`, `fixtures/projects/boot2-hystrix-command/replay/` | done |
| Advisory | `hystrix` ends `replaced`; its English and Korean texts say what was replaced and what to review at runtime | `knowledge/libraries/advisories.yml` | done |
| Real pipeline | `scripts/e2e.py` (Maven + OpenRewrite): `boot2-cloud-legacy` PASS (hystrix / sleuth / springfox / spring-cloud-bom `replaced`), `boot2-hystrix-command` PASS (the command class ported), four fixtures without Hystrix unchanged | `fixtures/projects/` | done |
| Known limits | a project that declares only `hystrix-javanica` gets the annotations swapped but no Resilience4j dependency (the fix loop adds it; not run for real); Sleuth-family artifacts other than `spring-cloud-starter-sleuth` are still carried over (the artifact in the company report is not known yet) | — | open |

## Status — 2026-11-18, the flow deck is brought up to date and written for users

The user asked for the deck's latest state and, while it was being redone: "사용자들한테 나갈거라 기계적 문구 말고 한국인
사용자를 대상을 고려해서 내용을 써줘!" The deck goes to the developers who upload projects and read the results.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| 20 slides | overview of 12 steps (⑪ 취약점 조치 before ⑫ 마무리, as the code runs them), 프로젝트에 따라 길이 달라집니다 (the two run flows, the framework road, what is not accepted), the nine step slides plus ⑪ 취약점 조치, the four fix-loop slides, 보고서는 이렇게 읽습니다, 취약점 조치 결과는 이렇게 봅니다, the knowledge base | `docs/migration-agent/migration-agent.pptx`, `scripts/handbook/build_migration_agent_deck.js`, `scripts/handbook/steps/` | done |
| Facts | every slide checked against the code (Ant projects are refused with a notice; three pods; the reduced scope of framework projects; no approval in the remediation; the report sections; Hystrix / Springfox / Sleuth replacements; 50 rounds, 8 groups a round, 20 LLM asks) | — | done |
| Wording | for the user: what happens to my project, what I see, what I do; no setting keys, file / function names, flags or exit codes in slides; speaker notes as what a presenter says | — | done |
| Checks | `validate.py` passes; all 20 slides rendered to images and read | `scripts/handbook/README.md` (build and check commands) | done |
| Found on the way | the report, the KB records and `result.zip` are written after the chained remediation (the graph node `finalize` only settles a stop) — design README, ARCHITECTURE and agent-doc 02 corrected; the web page's stage rail shows 보고서 before 취약점 조치 although report.md is ready only after it | `docs/migration-agent/README.md`, `docs/ARCHITECTURE.md`, `agent-doc/02-flow-and-nodes.md` | page order open |
| Tests | offline suite 5,846 passed, 62 deselected | — | done |

## Status — 2026-11-18, the code-change view of the result card (v2.1z-au)

Relayed by the user: "마이그레이션 완료하면 github나 bitbucket처럼 소스코드 수정 화면으로 볼 수 있게 … 나중에 모달로 분리하기
쉽게. 부트쪽은 표현이 편할텐데, 스프링이나 논프레임워크 같은 경우 변환기준으로 보여주고 어디 있던 java 파일이 이 주소로 왔다도
표시 … 수정분만 보여주지 말고 위 아래 코드들도 좀 보이도록!" The place: the room the approval list left in the result card.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| The record | at finalize the build side writes `<run dir>/codediff/` (`index.json`, `summary.json`, `patch.bin`): every file of the final tree at its FINAL path against its origin in the as-is tree; statuses modified / added / deleted / moved (+ whether the content changed), the folder moves grouped (`moves`), 10 context lines (`report.code_diff`, `report.code_diff_context`) | `sbmig/report/codediff.py`, `Orchestrator._finalize_code_diff`, `sbmig/core/config.py`, `config/default.yml` | done |
| Origins without rename detection | same path → same name and identical bytes → same name and at least half of the lines shared, candidates by the longest shared trailing path; a base tree holding each origin's blob at the final path makes ONE `git diff` show every file where it ended up; about twenty git calls whatever the size of the tree (1,500 moved files: under 3 s) | `sbmig/report/codediff.py`, `Workspace.snapshot_tree` / `tree_entries` / `make_tree` | done |
| Web API | `GET /api/runs/{id}/codediff`, `…/files/{n}` (parsed hunks with both line numbers), `…/files/{n}/lines` (more lines of the final file out of `result.zip`); the web pod runs no git; `code_diff` in the run status; 409 until the results are released, damaged data is a 404 with a reason, never a 500 | `sbmig/web/codediff.py`, `sbmig/web/app.py`, `sbmig/web/runs.py` | done |
| The page | block 「코드 변경」 after 「취약점 조치」: summary chips, 「폴더 구조가 바뀌었습니다」 (원래 위치 → 옮긴 위치, 파일 수), filters and path search, a file tree by final path, the files one under the other with 「원래 위치」, both line numbers, the differing part of a changed line marked, more lines above / below / between and 「파일 전체 보기」; files only moved are listed from the start when there are at most 200 of them, else behind a checkbox; drawn 30 files at a time, a file's changes fetched when it nears the viewport | `sbmig/web/static/index.html` | done |
| A modal later | the block is the component `CodeDiff` (`mount(host, runId)` / `unmount()`, its own state, DOM inside `host`, styles under `.cdiff`): a dialog calls `mount` with its body | `sbmig/web/static/index.html` | done |
| Found on the way | the temporary index of the snapshot must keep the real index's timestamp, else a same-size edit made in the index's own second is missed (git's racy-clean check) — reproduced by a test | `sbmig/core/workspace.py`, `tests/core/test_workspace_trees.py` | done |
| Real pipeline | `scripts/e2e.py` on `company-servlet-jsp`, `company-spring5-web`, `boot2`: all PASS, each wrote the record in 0.27 s; the page was opened on those run folders in a browser (open / close, moves table, moved files with their old place, more lines) | `out/e2e-codediff/` | done |
| Tests | 67 new (writer 25, workspace trees 8, API 21, page 13); offline suite 5,915 passed, 62 deselected | `tests/report/test_codediff.py`, `tests/core/test_workspace_trees.py`, `tests/web/test_codediff_api.py`, `tests/web/test_page_code_diff.py` | done |
| Not covered | the chained remediation's pom changes are not part of this view (it compares the migration's as-is and final tree); a remediation-only run has no block; a side-by-side view; a real project of thousands of files in the browser; Windows / Edge; the company cluster | — | open |

## Status — 2026-11-18, images are pulled at every pod start

The company cluster kept showing the approval list after the image with v2.1z-ar was pushed. Cause: the company pushes
the SAME tag every time (the user: "우리 태그는 계속 동일 태그 올리고있는데!") and the manifests said
`imagePullPolicy: IfNotPresent`, so a node that already had the tag never asked the registry again; each node ran
the build it had pulled first, and the web pod and a build pod could run different code.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Manifests | `imagePullPolicy: Always` in the Deployment and both Job templates: a pod start checks the registry and pulls only a changed image | `deploy/k8s/40-deployment.yaml`, `80-build-job.template.yaml`, `81-web-job.template.yaml` | done |
| Operator text | after a push: restart the web pod (`kubectl -n agent rollout restart deploy/sbmig`), build pods pull by themselves; `IfNotPresent` needs a new tag per build; `Always` needs the registry at pod start | `deploy/README.md` §1, `agent-doc/09-deploy-and-ops.md`, `docs/INTERFACES.md` | done |
| On the cluster | the company's filled copies of 40 / 81 have to be changed there and the template ConfigMap re-created | — | open (the user's) |

## Status — 2026-11-18, a review of the whole code base and its fixes (v2.1z-av)

The user, after the latest feature rounds: "전체 코드 검사 한번 해보자! 문제될 사항들이 보이는지 비어있는곳이 있는지! 그리고
테스트 케이스도 필요 없는거 있는지도 걸러내자!" Seven read-only reviews by area plus one pass over the modules nobody
had reached; every finding reproduced before it was reported (51 in all), fixed test first by five engineers on
disjoint files, then integrated. The test-suite audit is the next section.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| The run | a stop request around the final build no longer turns a passed build into "the final build did not run", and a stop in the loop does not cost a second build; the last try of a case that did not help (`no_change`, `inconclusive`) is rolled back before the final build, a partial one stays; `final_build` of an MSA run is the failing one; a fixer plugin returning nothing fails the attempt, not the run | `sbmig/loop/`, `sbmig/graph/engine.py` | done |
| Framework projects | the version guard resolves properties through the project's parent chain (a root property can no longer move the framework version); a check that could not look says so (flag `framework-unchecked`, a Handover line) | `sbmig/loop/fixloop.py`, `sbmig/loop/orchestrator.py` | done |
| A repository that did not answer | blocked reason `repository_unreachable` (no LLM try, nothing credited) for transfer failures and for the `sbmig-bundled` pre-try; a bundled jar is not declared "not in the repository" on a time-out | `sbmig/triage/`, `sbmig/loop/`, `sbmig/restructure/bundled_jars.py` | done |
| The project side | the encoding sample no longer crashes on large multi-module trees (it had left every module without its source encoding); a failed restructure resets the tree; hollow-reactor detection reads inherited build directories; the optional bump edits the property the module inherits; orphan properties referenced outside the poms stay; pom text survives a wrong encoding declaration; managed versions are judged per company parent | `sbmig/review/inputs.py`, `sbmig/restructure/`, `sbmig/analyze/`, `sbmig/build/parent_chain.py` | done |
| LLM answers and the KB | a review answer that is cut or not whole JSON is retried, never reduced to its first issue; a failed token exchange is an LLM outage (retry, cool-down), not an answer; a script cut at the token limit is neither used nor stored; unknown fields of `case.json` survive a re-save; `kb import` cannot write outside the KB | `sbmig/review/parse.py`, `sbmig/fix/`, `sbmig/errors/cases.py` | done |
| Remediation | "fixed" = gone from the rescan (report and counts agree); no change of a version property that several artifacts share unless the target exists for each; no jump to a major the scanner did not name, no date-stamped build as an upgrade, no bump of a version that already meets the hint; profile-only and twice-declared dependencies are not edited; `remediation/remediation.log` exists for every remediation | `sbmig/remediations/` | done |
| Web and Job mode | requests from another web site are refused (403); a build identity (`sbmig version` = version + digest of the running code) and pins taken when the Job is created: an image update no longer strands waiting runs and remediation resumes, and a web pod / build pod split is refused with a sentence that says what to do; unpacking limits for an uploaded ZIP; a free-space floor for uploads; redaction that keeps JSON intact; `SBMIG_MAX_UPLOAD_MB` from the ConfigMap takes effect; command-line values win over environment values; `sbmig clean` recognises today's uploads | `sbmig/web/`, `sbmig/core/workspace.py`, `sbmig/core/config.py`, `sbmig/cli.py`, `sbmig/fleet/`, `deploy/` | done |
| Reports and the code-change view | the guide's head for an aborted run that built; the http-blocked abort reason on the page; build leftovers are not "added" files; no empty block for a run that changed nothing | `sbmig/report/`, `sbmig/web/runs.py` | done |
| Korean for the new sentences | the stop reason, the framework notice, the unreachable repository, the ZIP refusals, the remediation's new residual groups and structure sentences | `sbmig/report/i18n.py`, `sbmig/remediations/i18n.py` | done |
| Checks | offline suite 6,285 passed (5,915 before; about 370 regression tests added, each seen failing first); `scripts/e2e.py` on all 48 fixtures with real Maven: 48 PASS | `out/e2e-av/summary.md` | done |
| Left to the owner | no protection against a second web pod (`replicas: 1` + `Recreate` are the control); no retention of old run folders (to be decided in a meeting); leftovers of the final build outside `target/` are in `result.zip` and the remediation's ZIP; the admin password in open mode guards the aggregated views only | `docs/INTERFACES.md` "v2.1z-av" | open |
| Not reached by the review | `analyze/jar_coords.py`, `build/deptree.py`, `build/classpath.py`, `plan/planner.py` insides, `plan/jarcheck.py`, `rewrite/compose.py`, parts of `fleet/`, the rest of `fix/context.py`, renderer-by-renderer section parity of the two migration reports | — | open |

## Status — 2026-11-18, the test suite: two minutes instead of sixteen, and what was not needed is gone

The user in the same request as the code review: "테스트 케이스도 필요 없는거 있는지도 걸러내자! 테스트가 너무 오래도는데,
이정도면 회귀문제 걱정해서 저번에 대화했던 수학적으로 검증하는 스킬을 도입하는게 좋나 아직은 테스트코드로 진행하는게
좋나?" Answer given: stay with tests. The two "proof" skills looked at earlier do not check this code base (one proves
mathematics, the other compares a migrated project with its original); the problem was the run time, and that had a
plain cause.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Where the time went | an audit with per-test timings and a trace of every child process: 26,473 git processes per run (about 70 per orchestrator-level test), and on macOS `/usr/bin/git` is the Xcode `xcrun` shim, about three times slower per call than the binary it dispatches to | `out/scratch/test-audit/` (not in git) | done |
| Parallel by default | `addopts = "-n auto --dist load -m 'not integration'"`, pytest-xdist in the `dev` extras, `auto` capped at 8 workers; `-n 0` = serial; no shared state between tests was found (no fixed port, no path under the repository, environment only through monkeypatch) | `pyproject.toml`, `conftest.py` | done |
| The real git on macOS | the first process of a run puts a private folder with one symlink to the real git first on `PATH` (workers and children inherit it; nothing else of the Xcode tool folder is shadowed); the header prints a `git:` line | `conftest.py` | done |
| No automatic maintenance in a workspace | `maintenance.auto=false`, `gc.auto=0` on every workspace git call: no maintenance process per commit, no repack in the middle of a run on the NFS volume (product change) | `sbmig/core/workspace.py` | done |
| Tests that were not needed | 66 removed, each with a named test that asserts the same (the inline-engine copies whose parity `tests/graph/test_engine.py` proves, duplicates between a round's file and a later round's, tests of events and switches that no longer exist); assertions moved into the covering test where it lacked one; 13 audit candidates kept because nothing else covers them fully or because they pin a decision or a review finding | `tests/` | done |
| Tests that could not fail | an assertion ending in `or True`, a test whose failure the code under test swallowed, a test that set the value it then checked, a test of a state that cannot occur: repaired and shown to fail; a race that only load exposed (`test_slot_review_fixes`) fixed | `tests/loop/`, `tests/graph/`, `tests/review/`, `tests/web/` | done |
| Offline means offline | two tests ran the host's real Maven (one needed the network): they use a fake runner / the preflight directly | `tests/graph/test_engine.py`, `tests/loop/test_orchestrator.py` | done |
| The walls under parallel runs | every worker has its own file cap, the controller's cap on the run's temp folder holds for the sum of all workers; two `-n 2` cases added | `tests/devtools/test_suite_guard.py` | done |
| Measured | five default runs in a row green: 105, 106, 106, 124, 123 s; serial 621 s (976 s before); 6,228 tests (6,288 before) | `out/scratch/test-speed/` (not in git) | done |
| Not done | the audit's medium-risk ideas (shorter sleeps in timing tests, restructure tests without commits, one shared orchestrator run per module); `tests/remediations`, `analyze`, `core`, `errors`, `fix`, `fleet`, `plan`, `triage` were not read for unneeded tests | — | open |

## Status — 2026-11-18, the Job template comes from the image; the "pod does not start" notice after five minutes

From the company cluster the same day. The approval list kept appearing after the new image was pushed: the cluster's
ConfigMap `sbmig-job-template` still said `imagePullPolicy: IfNotPresent`. The user had edited 81 and rebuilt the image,
expecting the web pod to read the template from the image ("우리 이미지안에 내용을 읽게 하려고 81번 Dockerfile 만들때 복사
뜨는거 아니었어?"); the Deployment pointed at the ConfigMap instead, which is re-created by a command of its own.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Template from the image | the shipped Deployment sets no `SBMIG_JOB_TEMPLATE` and mounts no template: the web pod reads `/app/deploy/k8s/81-web-job.template.yaml`; the ConfigMap route stays as a commented alternative | `deploy/k8s/40-deployment.yaml`, `deploy/k8s/81-web-job.template.yaml`, `deploy/k8s/20-configmap.yaml` | done |
| An unfilled template stops the web pod | `validate_worker_template` refuses a value that still contains `CHANGE_ME` (cluster mode only; commented lines do not count) with what to do | `sbmig/web/k8s.py`, `sbmig/web/runs.py` | done |
| Operator text | one table "what you changed → what you do": image → restart the web pod; 20 → apply, restart; 40 → apply; 81 → build, push, restart | `deploy/README.md` §1, `deploy/ENV.md`, `agent-doc/09-deploy-and-ops.md`, `docs/RUNBOOK.md` | done |
| Notice after five minutes | `SBMIG_JOB_PENDING_NOTICE_S` defaults to 300 (the user: "5분 넘게 생성 안되면 띄우도록 하자"; a healthy pod needs over three minutes on that cluster, which the Kubernetes team is looking into) | `sbmig/web/runs.py`, `deploy/ENV.md` | done |
| On the cluster | the user removed the `SBMIG_JOB_TEMPLATE` line from their 40 and the pod came up; the result of that run (no approval list) is not reported yet | — | open (the user's) |

## Status — 2026-11-18, a project's own Maven settings are ignored

A company project carried `.mvn/settings.nexus.xml` and a `.mvn/maven.config` pointing at it. The user: "우리도 프로젝트
안에 있는 주소는 무시하도록 하면 안될까? 굳이 해당 설정에 막히는건 좀 아닌거 같은데".

| Item | Deliverable | Where | Status |
|---|---|---|---|
| What Maven does | measured with Maven 3.9.10: a `-s` in the project's `.mvn/maven.config` loses to the command line; a `-gs` there is read as the global settings and merged with the server's; a `-D` there loses to the command line | `tests/build/test_project_settings_maven.py` (integration) | done |
| The server's settings always win | every Maven command passes `-gs <maven home>/conf/settings.xml` beside `-s` (`build.ignore_project_settings`, default true); the Maven home comes from the preflight's `mvn -v`, else from the installation beside the executable; not found → no `-gs`, one WARNING | `sbmig/build/mvn.py`, `sbmig/core/config.py`, `config/default.yml` | done |
| Said once | journal `project_maven_settings`, flag `project-maven-settings-ignored`, one hand-over line (Korean rule added); the project's file is delivered unchanged | `sbmig/loop/orchestrator.py`, `sbmig/report/i18n.py` | done |
| The remediation does not refuse | `remediation.project_maven_config` defaults to `ignore`; the Korean report prints one line in 처리 기록, nothing under 해야 할 일 | `sbmig/remediations/`, `agent-doc/11-remediations.md` | done |
| Open | Maven 3.9 reads one argument per line of `maven.config`: a file written for 3.8 can stop Maven before the build starts (rewriting it would change the project: the user's decision); `.mvn/extensions.xml` and `.mvn/jvm.config` still act on the build; the note is written in the full flow only | — | open |

## Status — 2026-11-18, a project's `.mvn/` folder is not read by our builds

The user, after the settings change of the section above: "프로젝트에 .mvn이 있으면 복사파일에는 없앨까? 운영 빌드 되도록만
맞춰주면 될거같은데 나중에 압축할때 동봉만 해주면 될거같고".

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Why the whole folder | measured with Maven 3.9.10 on JDK 21: `.mvn/jvm.config` with JDK 8 options (`-XX:MaxPermSize`) stops the JVM before Maven starts; a `maven.config` written for 3.8 (`-gs path` on one line) stops Maven 3.9 | `tests/build/test_project_settings_maven.py` (integration) | done |
| Nothing is deleted | `MAVEN_BASEDIR=<an empty folder of this process>` in every Maven child's environment makes Maven read no `.mvn/` of the project (`build.ignore_project_mvn`, default true); the files stay where they are, so the delivered tree and `result.zip` hold them unchanged | `sbmig/build/mvn.py` (`mvn_env`, `maven_basedir`) | done |
| What a build needs is carried over | the `-D` properties and `-P` profiles of the project's `maven.config` go onto the command line (sbmig's own options win), and `-Dmaven.multiModuleProjectDirectory=<project root>` so that poms using that property still see the project (measured: it does not make Maven read `.mvn/` again) | `sbmig/build/mvn.py` (`with_project_mvn`), the build runner, OpenRewrite, deptree, effective-pom, classpath, the remediation's Maven runner | done |
| Said once | journal `project_mvn`, flag `project-mvn-ignored`, one hand-over line with what the folder holds and what was carried over (Korean rule added); the remediation's record says the folder was not used | `sbmig/loop/orchestrator.py`, `sbmig/report/i18n.py`, `sbmig/remediations/` | done |
| Tests | offline suite 6,318 passed; the integration test with the real Maven: switch off → the JVM does not start, switch on → exit 0 with `-Drevision` carried and `.mvn/` byte-identical | — | done |
| Real pipeline | `scripts/e2e.py` on pure-java, boot2, company-spring5-web, msa, fw-direct: 5 PASS; a copy of pure-java with a JDK 8 `jvm.config`, a 3.8-style `maven.config` (`-gs` at an unreachable mirror, one `-D`) and a private settings file: BUILD ok, the `-D` carried over, the Korean line in the report, `.mvn/` in `result.zip` byte-identical | — | done |
| Not checked | `mvn.cmd` on the company's Windows PC; a temp folder path with non-ASCII characters; a `.mvn/` deeper than three levels is ignored by Maven but not described in the line | — | open |

## Status — 2026-11-19, framework projects: conversion only, named, remediated even when the build fails (v2.1z-aw)

The user: "사내 프레임워크는 llm도 돌리지 말고 그냥 jdk - jakarta까지만 하고 파일을 내려주도록 하자. llm이 이걸 해결해주기 쉽지
않을거 같아. 사내 라이브러리쪽도 개입이 많으니까! 그리고 프레임워크 프로젝트로 나오는데 <이름> 프레임워크라도 명시 할 수
있어? 사람들이 모를거 같아서. 이거 좀 강조를 해야 할 것 같아서." and, told that the remediation would need a passing build:
"취약점은 빌드가 실패해도 이어가도록! 어차피 오픈소스 라이브러리 검사라!"

| Item | Deliverable | Where | Status |
|---|---|---|---|
| No fix loop | a reduced run converts and builds once; no pre-try, stored script, plan advisor or LLM call (`framework.fix_loop: false`, default; `true` brings the loop back); the errors stay open with a note, one hand-over line, exit 2, the converted tree is delivered | `sbmig/loop/orchestrator.py`, `sbmig/loop/entries.py`, `sbmig/analyze/framework.py` | done |
| The framework has a name | `framework.name` or a name derived from the artifact (`FrameworkConfig.display_name`: `example-fw-core` → `Example`); `FrameworkUse.name` / `fix_loop`; journal `framework_project` / `plan` carry both | `sbmig/core/config.py`, `sbmig/core/models.py` | done |
| The sentence | 「<이름> 프레임워크는 JDK 21, Jakarta만 적용합니다.」: report block directly under the head table (both languages), a highlighted notice on the upload card, the run card and the result card; the Korean guide of a failed run speaks of 「변환 뒤 남은 빌드 오류」, never of fixes that were tried | `sbmig/report/`, `sbmig/web/static/index.html`, `sbmig/web/runs.py` | done |
| Remediation after a failed build | `remediation.after_failed_build: framework` (default) / `never`; the graph chains a conversion-only framework run whose final build was attempted and failed (`baseline_may_fail=True`); ordinary failed runs and the remediation-only flow are unchanged (my scoping, told to the user) | `sbmig/graph/engine.py`, `sbmig/core/config.py` | done |
| The remediation on a tree that does not build | the failing baseline build is recorded and tolerated; a candidate build may fail only with the baseline's errors (same target, same module, every error key known), else `candidate_build_failed`; changed versions end `INCOMPLETE baseline_build_failed`, never a success, and read 「조치함 · 빌드 미확인」 when nothing else is left; a run that changed nothing ends as an ordinary one; the report's head says what was and was not confirmed, 해야 할 일 = fix the build errors, then build once | `sbmig/remediations/` | done |
| The page for such a run | the failure is the headline, the remediation's outcome follows it (run card, 「지난 실행」); the block's note and the ZIP badge 빌드 미확인 only for a delivery that stopped at the baseline's errors; a leftover 「취약점 조치 중」 line after a finished remediation is gone (it affected every chained run) | `sbmig/web/` | done |
| Documents and the deck | agent-doc 00, 02, 03, 04, 05, 07, 10, 11, 13, RUNBOOK, ARCHITECTURE, README files, `deploy/README.md`; deck slides 3 and 7 and seven notes | `agent-doc/`, `docs/`, `scripts/handbook/` | done |
| Tests | offline suite passes (figure in the commit); real Maven: `fw-direct`, `fw-parent`, `fw-transitive` exit 0 with 0 LLM calls, `fw-transitive-note` exit 0 (full migration, 1 review call), new `fw-build-error` exit 2 with 0 LLM calls; the remediation against the real Maven and a fake IVAS: single module and two modules (`core` fails, `web` depends on it) end `INCOMPLETE baseline_build_failed` with the bumped version delivered and rescanned, a version that does not exist ends `FAILED candidate_build_failed` | `tests/`, `fixtures/projects/fw-build-error/` | done |
| Not checked | a real framework project on the cluster; the remediation after a failed build against the real IVAS; the notice in Edge; whether the derived name is the one people use (the company sets `framework.name` if not) | — | open (the user's) |

## Status — 2026-11-19, a library without a pom, poms in Korean encodings, a failed conversion, two page changes

All from the user's first runs of real projects on the cluster that day (v2.1z-ax, v2.1z-ay, v2.1z-az).

| Item | Deliverable | Where | Status |
|---|---|---|---|
| A library uploaded without its pom (v2.1z-ax) | the user: an in-house jar in the releases repository, `Could not transfer artifact …:pom:… from/to maven-central`, 502; "자체 라이브러리라 요청이 될지 모르겠네. 이거는 해결 방법이 없어?" Measured with Maven 3.9.10: one repository answering the pom request with an error stops the build although the jar is there; a pom in the local repository ends it. sbmig proves "jar obtainable, pom obtainable nowhere", writes a minimal pom into the pod's local repository and runs the same command again (`build.pomless_stub`, default on); every Maven call site; a later run that builds on such a file is told too | `sbmig/build/pomless.py`, `sbmig/build/repo_versions.py`, the Maven callers, `sbmig/loop/orchestrator.py` | done |
| Why not a system-scoped jar in the project pom | the user's alternative: such a jar is not packaged into the WAR, and the project would change | — | decided |
| The remediation reads every pom Maven reads (v2.1z-ay) | the user: 「읽을 수 없는 pom」 `OSError`. A pom whose Korean text is MS949 under a UTF-8 header (or none) was refused; now read with the migration's decoding rule, edited byte-true, and a pom that really cannot be read is refused with the file and the reason in words | `sbmig/remediations/apply.py`, `intake.py`, `inventory.py`, `i18n.py`, `report.py` | done |
| Such a pom is corrected before the conversion | found on the way: OpenRewrite cannot parse it, the recipes were silently not applied. Only the declaration is changed (to `EUC-KR`) when the bytes allow, else the file is saved as UTF-8; recorded like the source-encoding correction (`layout.legacy_context.correct_pom_encoding`) | `sbmig/restructure/pom_charset.py`, `sbmig/loop/orchestrator.py` | done |
| A failed conversion is said | flag `rewrite-failed`, first hand-over line, the Korean guide's lead, attention code; a conversion-only (framework) run whose conversion failed is not a success even when its build passes (exit 2, `build=ok`) | `sbmig/rewrite/failure.py`, `sbmig/loop/orchestrator.py`, `sbmig/report/` | done |
| A stop a person asked for is orange (v2.1z-az) | the user: "너무 빨가니까 문제 투성이 에이전트 같아". `user_stop` in the run status; title, rail (a pause mark), note, list line, button, toasts in the caution colour; real failures stay red | `sbmig/web/runs.py`, `sbmig/web/static/index.html` | done |
| 「지난 실행」 shows three days | `GET /api/runs?days=`; the standing line 「최근 3일 내에 등록한 프로젝트만 보입니다.」 (the user's sentence); running and waiting runs always listed; 「이전 실행 보기」 keeps older results reachable (my addition, told to the user) | `sbmig/web/app.py`, `sbmig/web/runs.py`, `sbmig/web/static/index.html` | done |
| Tests | offline suite and the real-Maven runs: figures in the commit. Real Maven with two loopback repositories (one serves the jar and 404 for the pom, one answers 502): off → the build stops, on → stub, rerun, pass; pom served somewhere → no stub; jar nowhere → no stub. Remediation on an MS949 pom with the real Maven and a fake IVAS: bumped, Korean bytes unchanged. New fixture `fw-pom-ms949` | `tests/`, `fixtures/projects/fw-pom-ms949/` | done |
| Not checked | a real Nexus answering 502; hard links on the cluster's NFS (a rename fallback exists); the live stop's button and toast in a browser; the user's own projects after the new image | — | open (the user's) |
| Open | the remediation-only flow writes a stub and says so only in the journal and the log; a library reached only transitively can be missed by "a later run is told" when no full dependency tree was captured; the fleet summary names a conversion-only failure "build failed" | — | open |

## Status — 2026-11-19, the approval step of the remediation is removed (v2.1z-ba)

The user: "우리 approval awaiting 기능 아예 빼버리자. 이렇게 안쓸거래. 환경변수도 없애고 기능도 없애고 화면에 보여주는것도
없애버리게! … 그냥 코드도 없애버려 나중에 본인들이 구축하겠지 사용자한테 승인받는건". What set it off: after a deployment
people saw 승인 대기 on the page again and asked why ("내가 스트레스 받아서 없애버릴라고"). My reading of the cause (not
confirmed on the cluster): runs of the 2026-11-18 incident still stored as `AWAITING_APPROVAL`, which the release of
that day had started to label in 「지난 실행」 and to keep listed whatever their age.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| Settings and environment | `remediation.require_approval`, `remediation.always_approve` and `SBMIG_REMEDIATION__REQUIRE_APPROVAL` are gone (model, default yml, 20, 81, ENV.md); a value left in a yml or a ConfigMap is ignored with one WARNING, never an error; the variable is left out of the pods' environment comparison | `sbmig/core/config.py`, `config/default.yml`, `deploy/k8s/`, `sbmig/web/contract.py` | done |
| The mechanism | the state, the three decisions, the two reasons, the planner's and the graph's waiting, the service's and the API's approval and proposal operations, the report's sections; a default configuration plans and applies exactly what it did (pinned plan) | `sbmig/remediations/`, `sbmig/report/` | done |
| The page | the approval list and every word for it (about 370 lines); neither page contains 승인 any more (a test holds it) | `sbmig/web/static/` | done |
| Old runs | a state an earlier version left waiting is read, shown as ended without the word 승인 (「조치 미완료」, nothing in the list, no always-listed rule), its files stay, a resume is refused with 409 | `sbmig/remediations/service.py`, `graph.py`, `sbmig/web/` | done |
| Stays | `AWAITING_CONFIRMATION` (an IVAS upload whose outcome is unknown) and the resume of a stopped remediation: the user, asked the same evening: "그건 일단 내버려 두자" | — | decided |
| Documents and the deck | every description of approval removed; one place per audience says the step is gone and how to clean a cluster | `agent-doc/`, `docs/`, `deploy/README.md`, `scripts/handbook/` | done |
| The cluster | delete the key from ConfigMap `sbmig-env` if present, delete the forward line from the cluster's own 81, rebuild the image; the order does not matter | — | open (the user's) |

## Status — 2026-11-19, the admin page hands out the uploaded original (v2.1z-bb)

The user: "우리 어드민에 원본 소스 받을 수 있는 기능 하나만 만들어주라. 이거 scp를 2번을 땡겨와야해서 너무 불편해서 웹 기능으로
만들게!"

| Item | Deliverable | Where | Status |
|---|---|---|---|
| The download | `GET /admin/api/runs/{id}/source` (+ `/source/check`): the uploaded bytes as a stream, named `<run id>-<upload name>` (Korean names intact), admin session required, confined to the output root, no symbolic link | `sbmig/web/admin.py` | done |
| The page | a column 「원본」 with 「원본 받기」 and the size; faded with 「원본 파일이 서버에 없습니다」 when the file is gone; nothing on the public page | `sbmig/web/static/admin.html` | done |
| Where uploads live | Job modes: the run folder's `source.zip`; in-process: the upload folder; the remediation-only flow's own copy only for that flow | `admin.find_source` | done |
| Checked | 14 tests; in a browser the downloaded files' sha256 equals the uploads' (a 3 MB Job upload, an upload with a Korean name) | `tests/web/test_admin_source.py` | done |
| Not checked | a real upload of several hundred MiB through the cluster's ingress (its timeout and body limits apply to downloads too) | — | open (the user's) |

## Status — 2026-11-19, IVAS file components: the right address, and report only (v2.1z-bc)

The user's cluster: one project ended `INCOMPLETE scan_incomplete — baseline scan incomplete: http_error, page_missing`
after a 200 on the upload. The user found the 404 and its cause ("원래는 filecomponents 여야 하는데 filecomponent로 요청을
보냈네!"), confirmed on the real IVAS that the id of that path is the ossId and accepts `|`, and set the policy: "우리
백엔드로직만 라이브러리 검사하고 프론트는 검사 안하려고 하는데 … 이건 적용은 하지말고 리포트만 보내도록 할까?"

| Item | Deliverable | Where | Status |
|---|---|---|---|
| The address | matched files are read from `…/result/filecomponents/{id}/matchedfiles`; the other addresses compared with the call table: no other slip | `sbmig/remediations/ivas.py` | done |
| Why it went unnoticed | the fake IVAS of the integration tests answered every unknown address with an empty page; it answers 404 now | `tests/remediations/test_integration.py` | done |
| Report only (`remediation.file_components: report`, default) | file findings reach neither the inventory nor the plan nor the verdict; counts of their own; a failure in the file part of a scan is a note, the library part is planned and applied; `count` keeps the earlier rule and never trusts a scan whose file part was skipped | `sbmig/remediations/graph.py`, `ivas.py`, `inventory.py` | done |
| The report | a line under the summary and a section 「프로젝트 파일에서 찾은 취약점」 with the files; one line in the migration report | `sbmig/remediations/report.py`, `i18n.py`, `sbmig/report/markdown.py` | done |
| Deployment | `SBMIG_REMEDIATION__FILE_COMPONENTS` forwarded by 81, listed in 20 and ENV.md | `deploy/` | done |
| Checked | offline suite and 11 integration tests with the real Maven and the fake IVAS (figures in the commit): library + `.js` finding → `SUCCEEDED` under `report`, `INCOMPLETE` under `count`; matched files 404 and file lists 500 → still `SUCCEEDED` with the note | `tests/remediations/test_file_components*.py` | done |
| Caveat told to the user | a jar that lies in the project outside the pom is a file component too and leaves the verdict under `report`; the section shows the paths | — | told |
| Not checked | a whole scan of sbmig through the corrected call on the cluster; the stuck project needs a new run (an `INCOMPLETE` baseline scan cannot be resumed) | — | open (the user's) |
| An interruption | the implementer was stopped by accident half-way (the task still carried the name of an earlier job, "Remove approval …"); a stopped agent cannot be resumed, so a new one finished from the partial work in the tree | — | note |

## Status — 2026-11-19, the page: 「완료」, and the code changes in a large dialog (v2.1z-bd)

The user: "우리 웹페이지에 성공, 취약점 일부만 조치 이부분 그냥 완료 로만 나오게 해줘!"; "소스 변경사항 보여주는거 크게 모달로
변경 가능해? 안에 내용 그대로 때서 모달로 만들 수 있지?"; "선택한 파일만 볼 수 있도록 해줘! 정적자원들은 위치 이동 표시만
하고 컨텐츠 내용은 없어도 돼!"

| Item | Deliverable | Where | Status |
|---|---|---|---|
| 「완료」 | a successful run reads 「완료」 in 「지난 실행」; the remediation's short form follows only for the states a person must act on (실패, 확인 필요, 멈춤, 중단, 대기, 진행 중), in its own colour (my rule, told to the user) | `sbmig/web/static/index.html` | done |
| The dialog | the result card keeps one row with the summary and 「코드 변경 보기」; the view opens in a native `<dialog>` (96 % × 92 % of the screen, full screen on a phone), closed by the button, Esc or the backdrop; nothing is fetched before it opens | same | done |
| Room for the code | the summary and the folder-structure box take at most 28 % of the dialog (the box folds); the file list and the pane take the rest: 56–71 % of the dialog's height at 1440 × 900 | same | done |
| One file at a time | the pane shows the file selected in the list; previous / next controls; the list by keyboard; drawing 30 files at a time is gone | same | done |
| Static files | by extension: never fetched, shown with their move and status only; JSP, Java, XML, properties, YAML, SQL and unknown extensions show their content | same | done |
| Checked | in a browser with records of 50 files (3 and 15 move groups) at 1440, 1024 and 400 px; no patch request for a static file; console clean; the offline suite (figure in the commit) | `tests/web/test_page_code_dialog.py`, `test_page_code_diff.py` | done |
| Not checked | Edge; a real project of thousands of files in the dialog | — | open (the user's) |

## Status — 2026-11-19, an upload needs a project name, and the run folder starts with it (v2.1z-be)

The user: "우리 접수 받을때 파일 올리고 프로젝트명 안적으면 거절당하게 해줄 수 있어!? 프론트, 백엔드 둘 다 체크 하도록!" and
"영어랑 _, - 로만 허용 가능하도록 해줄래! 리눅스에서 쉘 접속 했을때 치기 귀찮아서! 공백도 비허용!"

| Item | Deliverable | Where | Status |
|---|---|---|---|
| The rule | `^[A-Za-z0-9][A-Za-z0-9_-]{0,29}$`: letters, digits (my addition, told), `_`, `-`; no space; never trimmed. One pattern on the server (`runs.PROJECT_RE`), the same on the page | `sbmig/web/runs.py`, `static/index.html` | done |
| The server refuses before the body | 400 with `message_ko` for a missing name and for a mismatch; tests call the app with a counting `receive()`: 0 reads | `sbmig/web/app.py` | done |
| The page | the required field 「프로젝트명」 with its hint; the start button needs a file and a valid name; a wrong character is said at once; the run card and 「지난 실행」 show the name first | `static/index.html` | done |
| The run folder | `<project>-YYYYmmdd-HHMMSS-<hex6>` (my reading of "쉘에서 치기 귀찮아서": the name is what a person types to find the folder; told); older folders keep working | `sbmig/web/runs.py` | done |
| Job names | a long id is cut at the front, the timestamp and the random tail always stay (the earlier rule could cut the tail: two runs of one project in one second could collide) | `sbmig/web/k8s.py`, `runs.py` | done |
| `sbmig clean` | ties an upload to its run when the id has upper-case letters or `_` (it could have planned the upload of a running run for deletion) | `sbmig/fleet/cleanup.py` | done |
| The admin page | grouped by the entered name | `sbmig/web/admin.py` | done |
| Checked | 94 new tests; a real start of `order-admin` in a browser: the id and the folder carry the name | `tests/web/test_project_name.py` | done |
| Not checked | a Job started under a 30-character upper-case name on the cluster | — | open (the user's) |

## Status — 2026-11-19, a single-module Spring Boot app is split into the company's modules (v2.1z-bf)

The user: "parent가 spring boot로 시작하는 프로젝트가 xxx-boot만 생성되었는데 여기 정적자원이랑 다 있거든!? 이거 xxx-comp-jar,
xxx-front-jar 로도 변환을 해줘야해! 이 케이스를 생각을 못했네!" Since round 9c such a project was wrapped into
`{name}-boot` as a whole.

| Item | Deliverable | Where | Status |
|---|---|---|---|
| The switch | `layout.boot_single_module: split` (default) / `wrap`; several-module Boot projects and MSA keep their directories | `sbmig/core/config.py`, `config/default.yml` | done |
| The split | no second splitter: the planner sends such a project to the existing layout split (`restructure.apply`, mode `layout`, `boot_single`), which gets the Boot-only placements | `sbmig/plan/planner.py`, `sbmig/restructure/restructurer.py` | done |
| Placement | boot: the application class, what names it, the Boot configuration; source module: every other source and resource; front module: static folders, a web root, JSPs at their web path, templates; tests follow their class, context and slice tests go to boot | same | done |
| What a person must check | three hand-over lines (classes moved with the application class; packages outside the scan; file-path reads of web files) with Korean rules | `sbmig/restructure/restructurer.py`, `sbmig/report/i18n.py` | done |
| The review's inputs | describe this case as the boot / back / front layout | `sbmig/review/inputs.py` | done |
| Fixtures | `company-boot-single` pins the split (controller, template, static file, tests), `company-boot-wrap` pins `wrap`, `boot-asis-parent-unpublished` is split too | `fixtures/projects/` | done |
| Checked | the offline suite and every fixture with the real Maven (figures in the commit); the split fixture's jars unpacked and the app started with `java -jar`: the template, the CSS and the API answer | — | done |
| Module names | the user wrote `xxx-comp-jar` / `xxx-front-jar` and corrected it the same day: `xxx-boot` / `xxx-back` / `xxx-front`, what the layout settings give | — | settled |
| Limits | see INTERFACES "v2.1z-bf" (the plan's front note, test reads of moved files, scans through `@Import`, `front_module: null` with a WAR) | — | open |

## Status — 2026-11-20, a rendered report view, report names a person can tell apart, model names by role (v2.1z-bg)

The user: "우리 보고서 미리보기 md파일 viewer로 만들 수 있어? 추가로 report 이름이 동일한데, migration-report와
remediation-report로 만들 수 있도록 해줄래! 아 그리고 관리자에 모델 이름이 unknown이랑 ? 2개로 나오는데 … 우리 role에 들어가는
escalation_fixer나 build_error_fixer 이름이 나왔으면 좋겠는데..."

| Item | What | Verification | State |
|---|---|---|---|
| Report view | the migration report drawn as Markdown in the result card, 「보기」 / 「원문」, 「크게 보기」 dialog; 「보고서 보기」 opens the remediation report in the same dialog; own renderer `MdView` (DOM nodes only, links only `http(s)` and files of the run, images never loaded, HTML as text except `<details>` / `<summary>`) | `tests/web/test_page_report_view.py` (real reports, hostile text, a long report, toggle and dialog) | done |
| Download names | `migration-report.md` / `.json`, `remediation-report.md` / `.json` (`runs.DOWNLOAD_NAMES`, the remediation files route's `?download=1`); run-directory files, addresses and ZIPs unchanged; `run-job.sh`'s result branch keeps `report.md` | `tests/web/test_error_list_files.py`, `tests/remediations/test_api.py` | done |
| Names in the Korean report | sentences that point the reader at a report name `remediation-report.md` / `migration-report.json`; the English layout keeps run-directory paths | `tests/report/test_guide_ko.py`, `test_remediation_section_ko.py`; the English golden files unchanged | done |
| Model names | a usage row is named by the asked name (the agent gateway's role); the gateway's real names kept as `served` (report JSON, journal `llm_script` / `llm_verify_guide`, the `llm call` log line, `sbmig llm-probe`); price by asked name, then served names | `tests/fix/test_model_names.py`, `tests/loop/test_model_names_report.py` | done |
| Admin page | asked name with served beside it, a 모델 column per run, old nameless rows under one label 「이름 없음」; old runs' names recovered from `params.role=` log lines only on an exact match | `tests/web/test_admin_model_names.py` | done |
| Project-name hint | 「6자리 체인코드가 포함된 레포지토리 이름으로 작성해 주세요.」 + the character rule, placeholder 「레포지토리 이름」 | `tests/web/test_project_name.py` | done |
| Checked | the offline suite (figure in the commit) | — | done |
| Not checked | Edge; a dark theme (the page has no dark token set); the agent gateway's `model: unknown` answer (inferred, no recorded answer in the repo); tokens of one row are not split per served model | — | open |

## Status — 2026-11-20, build output in an uploaded ZIP is left out of the remediation's file list (v2.1z-bh)

The user, from the company cluster: a remediation-only run ended 「내부 오류」 right after the IVAS upload
(`RemediationError: file listed in the manifest is missing: …/target/classes/….class`).

| Item | What | Verification | State |
|---|---|---|---|
| Cause | the upload carried `<module>/target/`; the files were manifest paths; the candidate's `mvn clean package` failed, so freezing the failed candidate met a listed file that no longer existed | the user's screenshot of the traceback | found |
| Intake | `intake.build_output_paths`: `target/` beside a `pom.xml` is validated, then left out of `accepted/` and `original/manifest.json`; `original/source.zip` keeps it; `IntakeResult.build_output_files`, one note, one INFO line | `tests/remediations/test_intake_build_output.py` | done |
| Report | one line under 「변경하지 않은 것」; the two sentences that said the result ZIP's file list equals the original's are worded for the case | same file, `tests/remediations/test_i18n.py` | done |
| Outcome of the failing case | a failing candidate build ends `FAILED candidate_build_failed` with the frozen delivery | graph-level test with an emulator that removes `target/` on `clean`; a companion test shows the old error with the rule off | done |
| Not checked | the company cluster (new image needed); why that run's candidate build failed (a separate matter, visible once the run ends with its report); a custom `<directory>` build folder is not recognised | — | open |

## Status — 2026-11-20, build errors fixed for framework projects and for a remediation's failed candidate (v2.1z-bi)

The user: "remediation 쪽도 버전 올라갔을때 에러가 나올 수 있으니 llm 수정기능 붙여달라고 한다. 사내 프레임워크 … 도 llm로
빌드 수정 기능 넣어달래. javax -> jakarta만 변경하는거니까 그정도는 해주라는데..".

| Item | What | Verification | State |
|---|---|---|---|
| Framework default | `framework.fix_loop` defaulted to `true` (code and `config/default.yml`): pre-tries without the company parent, stored scripts, LLM, `_framework_guard`; `false` = the conversion-only run. **Turned back the same day (`039f1b9`): the default is `false` again**, the switch and the chain rule stay (status section below) | `tests/analyze/test_framework.py`, `tests/web/test_framework_scope.py` | superseded |
| Chain after a failed framework build | `Orchestrator.remediation_after_failed_build` chains whether or not the loop ran; `remediation_always` no longer reads `fix_loop`; the migration report's remediation section has its own sentence when the loop ran | `tests/loop/test_framework_no_loop.py`, `tests/web/test_framework_scope.py` | done |
| Loop hook | `BuildFixLoop(edit_guard=…)`: asked before every commit of an attempt (pre-tries included) with the touched paths; a rejection is handled like a framework-guard rejection (journal `edit_guard`); `None` = unchanged | `tests/loop/test_fixloop_edit_guard.py` | done |
| Remediation fix loop | `sbmig/remediations/fixer.py` (`run_fix_loop`, `RemediationFixer`), `graph._fix_wanted` / `_fix_candidate`: source only, no `pom.xml`, no file created or deleted, `NullKnowledgeBase`; `remediation.fix_loop` (true), `remediation.fix_loop_max_iterations` (10, 1–50) | `tests/remediations/test_fixer.py`, `tests/remediations/test_graph_fix_loop.py` | done |
| Outcome | fixed → `rounds/<r>/build-fixed.log`, verify, commit, `rounds/<r>/fix.patch` (served as `fix.patch`), `rounds[].fix`, status `fix`, journal `remediation_fix_loop`; not fixed → sources reset, `candidate_build_failed` + ` \| automatic build fix: <reason>` | same files | done |
| Report and page | section 「빌드 오류 수정」, first to-do item, 「변경하지 않은 것」 wording, the not-fixed / not-started lines, reasons in Korean; chip 「소스 <n>개 수정」, LLM count in the run header, `fix.patch` link | `tests/remediations/test_report_fix_loop.py`, `tests/remediations/test_i18n.py`, `tests/web/test_page_remediation_fix.py` | done |
| Fixtures | the `fw-*` fixtures state their `framework.fix_loop` explicitly | `tests/fixtures/test_fixture_projects.py` | done |
| Not checked | the company cluster and the real IVAS; real-Maven e2e of a remediation whose candidate the loop fixes; pom edits by the loop (an upgrade needing an exclusion or a new artifact stays a failed candidate); no loop after a failed baseline build or on the second build after an ineffective override is dropped; `SBMIG-RESULT llm=` leaves out the remediation's calls (the page adds them) | — | open |

## Status — 2026-11-20, review rounds of the remediation's fix loop; page previews; framework loop off again; the scan source; swap records, no re-upload, unknown usage, stop before an LLM request; verification and two more real-Maven passes (v2.1z-bj, v2.1z-bk, v2.1z-bl, v2.1z-bm, v2.1z-bn, v2.1z-bo, v2.1z-bp, v2.1z-bq)

The user, the same afternoon: "아 이거 오늘 금요일이라 안급해~ 고칠 수 있는거 꼼꼼히 고치고 가자! 사내 프레임워크는 … 일단 다시
disable 시키고 진행하자"; then "관리자에서 로그 파일들 받을 수 있으니까 그 밖의 파일 영역은 빼달래! 고급설정 영역이 빼줘!" and
"보고서는 migration, remediation 각각 따로 보여질 수 있도록!". Three read-only reviews of v2.1z-bh / v2.1z-bi and their fixes; every finding
reproduced first and turned into a regression test; then a fourth review and the first real-Maven smoke run (v2.1z-bn),
a fifth review and the second real-Maven smoke run (v2.1z-bo), a verification review of `4600c02`, a third and a fourth
real-Maven pass (the third also with a real migration run) and the fix of what they found (v2.1z-bp, `d85f7a4`).
Contracts and as-coded notes: `docs/INTERFACES.md` "v2.1z-bj", "v2.1z-bk", "v2.1z-bl", "v2.1z-bm", "v2.1z-bn", "v2.1z-bo", "v2.1z-bp".

| Item | What | Verification | State |
|---|---|---|---|
| Framework loop off again (`039f1b9`) | `framework.fix_loop` defaults to `false` (code and `config/default.yml`); with `true` the loop runs; with `remediation.after_failed_build: framework` a framework run whose final build fails chains the remediation whether or not the loop ran | `tests/analyze/test_framework.py`, `tests/web/test_framework_scope.py` | done |
| Work copy and overlay (v2.1z-bj) | the fix loop runs in `rounds/<r>/fixloop/tree/` (no `.git` path), changed files by byte comparison, fixed bytes in `fixloop/fixed/`, state saved, then `graph._overlay_fix` is the only change to the candidate; editable paths (no pom, also under another name; no dot path, script, archive); time `min(fix_loop_max_minutes (30), time left − reserve)`; `retry_passed`; not-started wording; a fix discarded for a remade candidate; `build_output_paths` keeps `target` under `src/`; `fix.patch` only for committed fixed rounds | `tests/remediations/test_fix_loop_review.py`, `test_fixer.py`, `test_graph_fix_loop.py`, `test_fix_patch_route.py`, `test_intake_build_output.py`, `test_report_fix_loop.py`, `test_i18n.py` | done |
| Stop, kill windows, build-side changes, one patch (v2.1z-bk) | a stop before / during the confirming build keeps the fix; state saved before files are deleted; a raising fixer still delivers the failed candidate; `rounds/<r>/applied/` and `intake.sync_tree` after every candidate build (`build_changed`, journal `build_side_changes`); a killed loop kept as `fixloop-interrupted-<n>/` with its usage recovered; cp949 sources shown as UTF-8; one combined `remediation/fix.patch` | `tests/remediations/test_fix_loop_review2.py`, `test_fix_patch_route.py`, `test_report_fix_loop.py`, `test_intake_build_output.py` | done |
| LLM usage totals (`4054960`) | `FixResult.usage` per model, priced; `fixer.fix_usage` is the one reader; `SBMIG-RESULT llm=`, `GET /api/runs/{id}` (`llm_calls`, `remediation_llm_calls`), the admin page (「조치 N회 포함」, per model, priced) and the upload page count each call once | `tests/remediations/test_fix_usage.py`, `tests/web/test_admin_model_names.py`, `tests/web/test_page_remediation_fix.py` | done |
| Two report previews (`796eec2`) | 「마이그레이션 보고서 미리보기」 at the end of the result card; 「조치 결과 보고서 미리보기」 inside the remediation card showing exactly `remediation/report.md`; a remediation-only run shows its short run report (「보고서 미리보기」) only until a remediation report exists; the 「보고서 보기」 button is gone | `tests/web/test_page_remediation_preview.py`, `tests/web/test_page_report_view.py` | done |
| Trimmed page areas (`63cece1`) | 고급 설정 hidden (defaults sent), no list of other run files (the admin page serves them) | `tests/web/test_page_trimmed_areas.py` | done |
| Complete-apply proof (v2.1z-bm, `51d3809`) | `apply` writes `rounds/<r>/applied/`, then `rounds/<r>/expected.json` (`{schema, round, applied, applied_files, files: {path: [size, sha256]}}`; schema 2 with the exec bit since v2.1z-bn), then `candidate.ready.json` with that file's sha256; `_Holder.vouch_problem` → a candidate without the proof (a kill during apply, a run folder of the previous version) goes back through `apply`, journal `candidate_rebuilt` with `why`; the previous version's run folders no longer lose their pom edits as "build changes" | `tests/remediations/test_fix_loop_review3.py` (old-version folder, every kill point, write order) | done |
| Sync by table, before commit and freeze; a failed sync fails the round (v2.1z-bm) | `intake.sync_tree_table` against `expected.json` + the fix's files (each candidate file read at most once, `accepted/` not re-read; the table is built from `original/manifest.json` or the last committed round's table when the plan's tree hash matches, else one read); runs after every build and right before commit and before a failed candidate is frozen; every path tried, read-only folders / files made writable once; `intake.SyncFailed` → journal `candidate_sync_failed`, `candidate_not_restored`, FAILED `internal_error` with nothing of the round delivered, an earlier verified delivery kept; `_fix_tree_hash` reads no tree | `tests/remediations/test_fix_loop_review3.py`, `test_intake_build_output.py` | done |
| Stop, killed loops, page, wording (v2.1z-bm) | a loop result `stop requested` moves to `fix_discarded` on re-entry and the loop may run again (`time budget used up` stays final); a leftover `fixloop/` is settled at the start of the build node, `_run_build` and the report node, saved before the rename, counted once; the start request ignores the hidden 고급 설정 controls (`advShown()`, `startQuery`, `autocomplete="off"`); `i18n.fix_failed_ko` ends 「시도한 소스 수정은 결과에 넣지 않았습니다.」 | `tests/remediations/test_fix_loop_review3.py`, `tests/web/test_page_trimmed_areas.py`, `test_i18n.py`, `test_report_fix_loop.py` | done |
| Project name in the remediation titles (`f107cd1`) | a remediation-only run's two report titles carry the entered project name (`contract.entered_project` / `display_project`, from `control/request.json` or the `web_run` journal line, display only); a chained remediation uses the entered name or keeps `source.zip`; a direct CLI run unchanged | `tests/web/test_display_project.py`, `tests/remediations/test_chain_project_name.py`, `tests/loop/test_remediation_flow_project_name.py` | done |
| Fourth review (v2.1z-bn, `9dc249f`) | one delivery swap for every result ZIP (`_Holder.install_delivery`: `delivery/.result.next.zip` → marker `.result.next.json` → verified ZIP COPIED → `os.replace` → `delivery.json` → state; `recover_delivery` first in `run_remediation`), a freeze that fails leaves the previous delivery and ends FAILED `internal_error` (`the result ZIP of round <r> could not be written …`, journal `delivery_not_written`); the build outcome recorded before the sync can raise; 「결과 파일 — 없음」 sentence per reason (`report._no_delivery_why`); a failing fix-loop folder setup is a not-started loop; usage after an exception read from the loop's journal (`tokens_unknown`, no cost); `expected.json` schema 2 with the exec bit, the sync restores the bit and makes an unreadable file readable once; ` \| automatic build fix made no attempt: <reason>` / 「빌드 오류 자동 수정을 하지 못했습니다(<사유>).」; a final state whose report was not written gets it on the next entry (`write_pending_report`: `run_remediation`, `chain.run_after_migration` / `run_only` / `resume`, in-process service start); `file_table` records non-regular paths | `tests/remediations/test_fix_loop_review4.py`, `test_i18n.py` (7,137 passed) | done |
| Scan source (v2.1z-bn, `9dc249f`) | found by the real-Maven smoke run: with left-out build output the baseline scan uploaded `original/source.zip` (still holding `target/`) and a no-change run delivered it. Now `original/scan-source.zip` (a deterministic ZIP of `accepted/`, `state.scan_source_sha256`, journal `scan_source_made`) is scanned at baseline and is the no-change delivery; a scan source that cannot be made again → FAILED `zip_hash_mismatch`; without left-out output nothing changes; a run the deployed version started keeps the original; the files route still serves the upload as `source.zip`; the report's left-out note and round-0 sentence follow what was scanned and delivered | `tests/remediations/test_scan_source.py` | done |
| Real Maven (first smoke run) | Maven 3.9.10 + JDK 21 on a developer Mac; a one-module project on `org.yaml:snakeyaml` 1.33 → 2.0 with a stale `target/` and an MS949 source; seven runs (fixed; two give-up variants; pom edit rejected; SIGKILL before the confirming build + resume; stop + resume; loop off) all ended as expected with every scripted file check passing. Fake scanner and fake LLM; builds of about 2 s, so nothing about speed | scripted checks under `out/scratch/` | done |
| Fifth review (v2.1z-bo, `4600c02`) | the swap is rolled FORWARD once `result.zip` was replaced: `install_delivery(after=…)` sets `st.delivery` and what the node sets, then `delivery.json`, then the save; records that cannot be written keep the marker, `DeliveryRecordNotWritten` → FAILED `internal_error` (`delivery/result.zip is now the result ZIP of round <r>, but … could not be written (…); the record is completed the next time this run is opened`, journal `delivery_record_not_written`); `recover_delivery` at every entry (`run_remediation`, `graph.repair_final` from `chain.resume` / `_repair_report` / `run_after_migration` / `run_only`, the service; journal `delivery_recovered`; a leftover `.result-r*-verified.zip.copy-tmp` removed); no re-upload after a kill (`_stored_baseline`, journal `baseline_scan_reused`), only a loop not started by a stop or the time budget is forgotten, no second loop after an unusable stored fix (`_run_build(rerun_ok=…)`); the web service repairs a final state with a pending report or swap whose owner is gone in every mode (`RemediationManager.repair_final`, at the top of `status` / `result` / `file_path`, at startup for standalone folders, `RunClaim(purpose="service")`, once, retried at most every 60 s, journal `remediation_final_repair`); unknown usage (`FixResult.usage_unknown`, `fix_usage()` `calls_unknown` / `tokens_unknown` / `usage_unknown`, `chain.summary.fix_usage_unknown`, `remediation_llm_usage_unknown`, `fix.llm_usage_unknown`, admin `usage_partly_unknown` + `cost: null`, report 「LLM 사용량 일부는 알 수 없음」; never priced); `_baseline_outcome` writes the report again; " \| report not written: …" once; `ScanSourceChanged` keeps `zip_hash_mismatch`; the unconfirmed kept ZIP worded 「재검사한 결과 ZIP(빌드로는 확인하지 못함)」 | `tests/remediations/test_fix_loop_review5.py`, `test_fix_usage.py`, `test_i18n.py` (7,176 passed) | done |
| Second smoke run's findings (v2.1z-bo, `4600c02`) | the fix loop (migration and remediation) checks the stop request and the time budget before every LLM request (`BuildFixLoop._halt_before_ask`, journal `llm_ask_skipped`), ending the way a check between builds does; a stop during the build fix halts STOPPED `stop requested during the round <r> build fix` (「라운드 <r>의 빌드 오류 자동 수정 중에 중지 요청을 받았습니다.」); the fix section's call sentence gives the round total (「…LLM을 M회 호출했습니다(버린 시도까지 모두 T회).」); the round-0 step says 「검사를 마친 `delivery/result.zip`…」; an interrupted loop's `tree/` is removed once its usage is recorded | `tests/loop/test_fixloop_ask_halt.py`, `tests/remediations/test_fix_loop_review5.py` | done |
| Real Maven (second smoke run, on `9dc249f`) | same Mac, Maven 3.9.10 + JDK 21, fake scanner and scripted LLM: the seven scenarios of the first run again (delivered ZIPs identical per file to the first run's) plus scan source with and without `target/` in the upload, no actionable finding, exec bit kept (also on the file the loop rewrites), a build plugin that edits a tracked file (not delivered, named in `build_changed`), SIGKILL inside the loop + resume (interrupted folder, usage 1 + 1), stop inside the loop + resume, a two-module reactor inside one top folder; all ended as expected with every scripted check passing | scripted checks under `out/scratch/` | done |
| Review verdicts | the fourth and fifth reviewers signed "a delivered ZIP never contains or lacks a change the report does not account for"; the fifth found no defect blocking a non-production deploy | — | done |
| Documents | every document brought in line (this status section, INTERFACES as-coded notes, RUNBOOK, ARCHITECTURE, PROGRESS, READMEs, deploy, agent-doc, CLAUDE.md) | `tests/docs`, `tests/deploy` | done |
| Verification of `4600c02` | one defect, "not yet safe to push": `_run_build` skipped the fix loop whenever the round's last discarded fix had the reason `discarded: the stored fix is not usable`, so a resume whose stored fix was found unusable, cut short by a stop or a kill before the loop restarted, ended FAILED `candidate_build_failed` on its next entry; confirmed that the change in `sbmig/loop/fixloop.py` leaves the migration loop unchanged when no stop is requested and the time budget has not passed | reproduced in `tests/remediations/test_fix_loop_review6.py` | done |
| Fix (v2.1z-bp, `d85f7a4`) | `FixResult.ended_round` (left out when false) set by `graph._discard_fix(…, ends_round=True)` only when a fresh loop's fix is unusable, read by `_run_build` instead of the reason; calls the budget counted beyond the attempts get their own unpriced row (`tokens_unknown`), known rows keep their price, `fix_usage_rows` keys by (name, unknown); admin run `cost` = the sum of the priced rows with `usage_partly_unknown` and 「일부 알 수 없음」 beside calls and cost, `null` / 「알 수 없음」 only when nothing is priced; strict journal reading (`admin.journal_usage_checked(strict=True)`, `fixer.journal_usage` → `(rows, currency, known)`: a damaged line is unknown with what was read kept; a missing journal is a known zero since v2.1z-bq); `MIN_LOOP_SECONDS` checked only in `graph._run_fix` (`fix_loop_max_minutes: 1` starts the loop); `chain._report_again` for `_budget_outcome` and `_baseline_outcome`; 「(버린 시도까지 알려진 것만 T회)」; `graph._without_report_note`; `REPAIR_SEEN_MAX` = 2000 | `tests/remediations/test_fix_loop_review6.py`, `test_fix_loop_review5.py`, `test_fixer.py` (7,203 passed) | done |
| Real Maven (third pass, on `4600c02`) | the 15 scenarios of the second pass again, delivered ZIPs identical per file, with the differences `4600c02` explains (no LLM ask after a stop: 0 instead of 8; the STOPPED wording; the round total; the interrupted loop's `tree/` removed; 「검사를 마친」); new: a kill right after the no-change delivery was installed → exactly one upload over run and resume (`baseline_scan_reused`); time budget 2 minutes with slow answers → no ask after the deadline, FAILED `candidate_build_failed`, sources identical to the upload; a killed loop whose journal was made unreadable → usage unknown. It found the strict-reading and one-minimum defects fixed above. A real migration run (fixture `pure-java`, its replay LLM, real Maven): a normal run `exit=0 build=ok` with the verify fix loop running one round; a stop between two LLM asks `exit=3` (aborted) with `llm_ask_skipped`, no further ask, a clean workspace, nothing half-applied | scripted checks under `out/scratch/` | done |
| Real Maven (fourth pass, on `d85f7a4`, by the coordinator) | 17 scenarios (happy, wrong, pom, noloop, kill + resume, stop + resume, notarget, nofinding, exec2, buildwrite, killloop, stoploop, reactor, nofinding-kill, killloop with a garbage journal, killloop with a deleted journal, time budget at the 1-minute minimum) ended in the expected state and passed their file checklists, except two false alarms of the checklist itself (a build duration differing by seconds between two reports; the loop's own journal labels a time-out as a stop request while the state and the report say time budget); `fix_loop_max_minutes: 1` starts the loop (2 LLM calls, `time budget used up`); a garbage or deleted journal of a killed loop → `interrupted: the run ended during the loop (usage unknown)` and 「알려진 것만」 in the report | scripted checks under `out/scratch/` | done |
| Verification of `d85f7a4` and the last fix (v2.1z-bq, `020b11f`) | the reviewer: "safe to push for a non-production deploy: yes", no change for a healthy run; two small regressions fixed: a loop killed during its setup (a `loop.json` without a journal) is a known zero again, and the 「일부 알 수 없음」 note reaches the admin page's project / overall / model sums | `tests/remediations/test_fix_loop_review6.py`, `tests/web/test_admin_partly_unknown.py`; full suite 7,211 passed; the diff read by the coordinator, no further review round | done |
| Not checked | not exercised by any pass: the company cluster; a real LLM; the real IVAS; large projects and real build times; Windows (also the permission and read retry of the sync); the web service's repair and Job mode; the admin page; the migration loop's time-budget check before an LLM request; also Edge and a project whose build needs its own `.git` (git-commit-id: the work copy has none, so its loop ends not fixed). Still open: a stored fix whose files vanish between the save and a kill runs the loop once more; after a kill between the confirm-failed save and the file removal `fixed/` and `fix.patch` stay on disk unreferenced; the upload page's chip does not show the unknown-usage marker; a killed pod's fresh claim keeps the web repair waiting up to 600 s; a call in flight when a pod is killed is never counted; the admin page's project and overall cost carry no "partly unknown" note; a loop killed between `loop.json` and its first journal line is reported as unknown although it made no call; known rows without a configured price still make a run's cost null; the loop's own journal labels a time-out as a stop request. Open with the business side (the user, Monday 2026-11-23): keep accepting an upload that carries `target/` with the folder left out, or refuse it | — | open |

## Status — 2026-11-22, the safe sweep: three small defects, unused code, repeated reads, what enters the image (v2.1z-br)

A read-only review of the whole tool listed a few small defects older than the remediation work and changes that alter
nothing a run, a report or a reader depends on. Contract (the list a reviewer checks the round against):
`docs/INTERFACES.md` "v2.1z-br". Commits `9541e2b`, `b9f4d5c`, `51f9a3c`, `d1b423e`, `05402e9`.

| Item | What | Verification | State |
|---|---|---|---|
| Run list | `GET /api/runs` never answers 500 because of one run: a `report.json` that is JSON but not an object is read like an unreadable one (also in the single-run status), a report field that should be a list and is not counts as absent, a journal line that is not an object is skipped; an unexpected error while one row is built logs one WARNING `run list: the row of run <id> could not be built (<type>); listed as unreadable` and lists the run like one whose files cannot be read (a folder the server cannot enter: state `unknown`; an entry that cannot be examined is left out); the single-run status has no net | `tests/web/test_v21zbr_server_status.py` | done |
| Framework guard | `BuildFixLoop._framework_guard` fails closed: a pom that cannot be read (`OSError`) or does not parse is left to the build; any other exception rejects the attempt like a guard finding (the sentence says the check could not be completed, the tree is restored, one WARNING with the exception type) | `tests/loop/test_v21zbr_framework_guard.py` | done |
| No second build after `TypeError` | the three call sites that retried without a keyword decide once from the callee's signature (`sbmig/loop/callee.py::takes_keyword`); every shipped builder and runner gets the call it got before; an injected component that hides a runner without the keyword behind `**kwargs` now sees the `TypeError` | `tests/loop/test_v21zbr_builder_keywords.py` | done |
| Page | `MdView`'s inline part linear in a line's length (a crafted 195 KB line from a minute to milliseconds; nested image / link labels as before); the run list's 15-second refresh skips a hidden tab and runs once when it becomes visible | `tests/web/test_v21zbr_page_inline.py`, `test_v21zbr_page_runs_poll.py` | done |
| Status JSON | no `run_dir` (no page read it); `out_dir` of `GET /api/configs` stays | `tests/web/test_v21zbr_server_status.py` | done |
| Image context | `.dockerignore` and `deploy/docker/root.dockerignore.example` leave out `agent-doc/`, `CLAUDE.md`, `scripts/handbook/`, Python and tool caches, coverage files, `out/` (the example at any depth); the Dockerfile unchanged; a company repository that copied an older example builds as before until it copies the new one | `tests/deploy/test_v21zbr_image_context.py` (every path the Dockerfile copies survives both ignore files); image builds tried locally in both layouts | done |
| Without a visible effect | unused code removed from `sbmig/remediations/` (`rerun_ok`, `intake.restore_missing`, `models.versions_of`, `planner._root_entries`, `_Holder.nothing_changed`, five constants, the `sync_tree` fallback, the `_fix_tree_hash` branch for a tree without a table); `openrewrite.fail_on_dry_run_results` leaves the config model (a file or env override that sets it gets the removed-key sentence); `compare_trees` reads only what an attempt changed; `freeze_delivery` hashes while it writes (identical ZIP bytes); "tests were skipped" from the typed state; `RunManager.status` reads its two control files once; `_fw_scans` and the admin page's `_failures` drop entries that are expired or can be computed again; `config/default.yml` lists every settable key with a Korean comment, `deploy/ENV.md` every variable the manifests set | `tests/remediations/test_fixer.py`, `test_intake.py`, `tests/core/test_v21zbr_default_config.py`, `tests/deploy/test_v21zbr_env_doc.py` | done |
| Pinned, not changed | when the raised version cannot be resolved, the candidate build fails before compilation and reaches the fix loop once: 2 LLM requests, 3 builds, then FAILED `candidate_build_failed`; the numbers decide a later round | `tests/remediations/test_v21zbr_pins.py` | recorded |
| Checked | unit tests (full suite 7,387 passed) and two independent reviews on a developer Mac; the image build tried locally in both repository layouts | — | done |
| Left out on purpose | a hard link for the delivered original (with the disk measurements on the cluster); the image's pip layer (the company build cannot be tried here); the KB credit read from note text (needs a typed failure); bounding `_run_locks` | — | open |
| Not checked | the company cluster (needs a new image), a company repository with the new ignore example | — | open |

## Status — 2026-11-22, answers that carry a file's content never fail on a non-finite number; `intake.sync_tree` removed (v2.1z-bs)

Two small leftovers of v2.1z-br; a third item was implemented and withdrawn in review. Contract: `docs/INTERFACES.md`
"v2.1z-bs". Commits `67ad5bf`, `0a45d0a`.

| Item | What | Verification | State |
|---|---|---|---|
| Non-finite numbers | `GET /api/runs/{id}`, the answer of `POST /api/runs`, the code-change routes, the admin usage answer and the `status` event of the run's event stream send a `NaN` / `Infinity` / `-Infinity` read from a run file as `null` (before: a 500, or the bare word `NaN` in the event that a browser cannot parse); `sbmig/web/jsonsafe.py` is the one place; a payload without such a value is sent with the same bytes as before | `tests/web/test_v21zbs_server_status.py` | done |
| `status()` reads once | `RunManager.status` reads `report.json` once per call | same file | done |
| `intake.sync_tree` | removed with its interface entry, its fake and the tests that covered only it (nothing called it); what they proved about the code it shared with `sync_tree_table` is tested on `sync_tree_table` | `tests/remediations/test_intake_build_output.py` | done |
| Loop skip withdrawn | skipping the remediation's fix loop when every parsed error of the failed candidate build is one only a pom or the repository can fix was implemented, reviewed and taken out: a repository that fails for a moment is parsed as a resolution error, so the skip also dropped the loop's first rebuild, which then passes and ends the round as fixed; and the recorded decision survived a resume that builds the candidate again, so the report explained one build's failure with another build's errors. The loop starts exactly as before and the pin of v2.1z-br stays; what a later round must keep true is the contract paragraph "Not changed" | `tests/remediations/test_v21zbr_pins.py` | withdrawn |
| v2.1z-br with real Maven | verified today on a developer Mac with the fake LLM: the integration-marked tests gave 72 passed and 7 skipped on both `61ff9a0` and its parent `c1ebe82` with JDK 21 (with `JAVA_HOME` unset one test fails on both, because Maven then runs on Java 25); real migration runs of the `pure-java` fixture and of a variant with a failing unit test, and four real remediation scenarios (snakeyaml 1.33 to 2.0, the candidate fails to compile: good fix, bad fix, tests compiled, tests compiled and run) launched the same Maven processes with identical command lines on both commits, every build ran once, and both `skip_tests` call sites were reached and sent `-DskipTests` as before. Not covered: a runner without the keyword (none is shipped), the company cluster | real Maven, fake LLM | done |
| Checked | unit tests (full suite 7,413 passed) on a developer Mac | — | done |
| Not checked | the company cluster | — | open |

## Status — 2026-11-23, result ZIPs received under the project name (v2.1z-bt)

The user: "변환된 프로젝트 받기랑 결과 ZIP 받기도 프로젝트 명으로 다운 받을 수 있도록 하자! 둘다 result.zip은 좀 아닌거 같아!
프로젝트명-migration.zip, 프로젝트명-remediation.zip으로!" Contract: `docs/INTERFACES.md` "v2.1z-bt".

| Item | What | Verification | State |
|---|---|---|---|
| One rule | `contract.zip_download_name(run_id, kind, project)`: `<project>-migration.zip` / `<project>-remediation.zip`, the run id when no usable project name was entered, `result.zip` only when neither fits | `tests/web/test_zip_download_name.py` | done |
| Migration download | `GET /api/runs/{id}/files/result.zip` attaches as `<project>-migration.zip` (project from memory, `request.json`, `web-status.json` or the journal's `web_run` line); every other file keeps its name; the status, the run list rows and the event stream carry `zip_name` without an extra file read | `tests/web/test_v21zbt_zip_names.py` | done |
| Remediation download | `GET /api/remediations/{id}/files/result.zip` attaches as `<project>-remediation.zip` (chained and remediation-flow runs: the migration run's entered project; standalone: its id); the status carries `zip_name`; `result-verified.zip`, the reports and the rest keep their names | `tests/remediations/test_v21zbt_zip_names.py` | done |
| Page | 「변환된 프로젝트 받기」 and 「결과 ZIP 받기」 show and save the status's `zip_name`; the code-change view's sentence no longer names `result.zip` (nor `changes.patch`, which a page user cannot get) | `tests/web/test_v21zbt_zip_names.py`, page tests | done |
| Remediation wording | the report's steps, its summary line and its failed-delivery warning, and the Korean status messages shown on the page and in 「상세:」, say 「결과 ZIP」 instead of the run-folder path `delivery/result.zip`; the collapsed processing record keeps the path | `tests/remediations/test_v21zbt_zip_names.py`, `test_report.py`, `test_i18n.py` | done |
| Review | one independent review against the contract: no break found; a flaky byte comparison in a new test and the status-message wording were fixed | — | done |
| Checked | unit tests (full suite 7,468 passed) on a developer Mac | — | done |
| Not checked | a real browser on the company PC, Job mode on the cluster | — | open |

## Status — 2026-11-23, Jackson 3 WebFlux codecs in the fix notes (v2.1z-bu)

A company run ended with a WebFlux module unfixed, blocked as `oscillation`. Read from the run and reproduced here.
Contract: `docs/INTERFACES.md` "v2.1z-bu".

| Item | What | Verification | State |
|---|---|---|---|
| Cause in the run | the recipe moved the module's code to Jackson 3 and left Spring's codec classes on Jackson 2; that module's spring-web was older than 7.0 (`cannot find symbol class JacksonJsonDecoder`), so the LLM went between `Jackson2JsonDecoder` and `JacksonJsonDecoder`, neither of which can work there | the user's log lines; `javap` on spring-web 6.1 / 6.2 / 7.0 | read |
| Note | `knowledge/notes/jackson-2-3.md` Rule A: the WebFlux codecs (`JacksonJsonDecoder` / `JacksonJsonEncoder`, Smile, CBOR) take `JsonMapper`; register with `jacksonJsonDecoder` / `jacksonJsonEncoder`; never back to Jackson 2; `cannot find symbol class JacksonJsonDecoder` means an older spring-web: remove the pin. Keywords for the codec names in the note and `index.yml` | `tests/fix/test_v21zbu_jackson_codecs.py` | done |
| Reproduction | real Maven, nine shapes: Jackson 3 goes missing only in a module that gets Jackson 2 through a non-Jackson library (the recipe rewrites declared Jackson artifacts only); every shape had spring-web 7.0.x | `out/scratch/webflux-jackson/` | done |
| Open | what kept the company module's spring-web below 7.0 (asked of the user); a deterministic repair of the transitive-Jackson shape | — | open |
| Checked | unit tests (full suite 7,474 passed) on a developer Mac | — | done |
| Not checked | a real LLM with the new note, the company project | — | open |

## Status — 2026-11-23, Jackson 3 exceptions in catch clauses (v2.1z-bv)

The user's local rerun of the same company project on `2a13d5c` was blocked as `oscillation` on exceptions after the
move to Jackson 3. Contract: `docs/INTERFACES.md` "v2.1z-bv".

| Item | What | Verification | State |
|---|---|---|---|
| Note | `jackson-2-3.md` Rule A: a catch with its own handling is kept; `exception JacksonException has already been caught` → move the Jackson block above the broader `RuntimeException` / `Exception` catch, delete neither, no multi-catch; `IOException is never thrown` around Jackson 3 calls → catch `JacksonException` instead, or drop the dead block when one exists; both messages in "Typical errors"; keyword for the `has already been caught` message of the four Jackson 3 exception classes | `tests/fix/test_v21zbv_jackson_catch.py`; messages and hierarchy checked with `javac` / `javap` on jackson 3.1.8 | done |
| Checked | unit tests (full suite 7,479 passed) on a developer Mac | — | done |
| Not checked | a real LLM with the new note, the company project | — | open |

## Status — 2026-11-24, Jackson 2 → 3 in the fix notes: one direction, Redis, Kafka, Jackson's own API (v2.1z-bw)

After the two oscillations of v2.1z-bu / v2.1z-bv the user asked which other libraries can go the same way, said the
company projects use Kafka and Redis a lot, and that a run of 2026-11-23 had oscillated on Redis too. Contract:
`docs/INTERFACES.md` "v2.1z-bw".

| Item | What | Verification | State |
|---|---|---|---|
| Survey | what `UpgradeJackson_2_3` and the Spring recipes leave: Jackson's own API, the Spring portfolio, third-party libraries; 141 compiler errors collected. The note `jackson-2-3.md` was already selected for 113 of them: the gap was its content | jars, `javap`, recipe yml, `javac` on Jackson 3.1.4 / Boot 4.1.0 under `out/scratch/jackson-libs/` (git-ignored); the real selector | done |
| Rule | `jackson-2-3.md` "Which rule applies" and system prompt rule 8: code on `tools.jackson` is never moved back, a missing line is added as a dependency; the rule is chosen by the class the failing call talks to (Rule C module, Spring class, Jackson 3's own API, another library); Rule B no longer moves a file back (fully qualified Jackson 2 types at the library's boundary); `class file … not found` no longer reads as "add Jackson 2"; `package tools.jackson.… does not exist` adds Jackson 3 | `tests/fix/test_v21zbw_jackson_rules.py`, `test_v21u_prompts.py`, `test_prompt_scope.py` | done |
| Redis, Kafka | Rule A of `jackson-2-3.md` carries the Spring Data Redis and Spring Kafka counterparts itself (three of the five Redis messages name no Redis class, so only that note reaches their prompt); `jackson-3-spring.md` (new): Redis and Kafka in full, one line per other Spring module | `tests/fix/test_v21zbw_jackson_spring.py` (every Redis message reaches a note that names the counterpart) | done |
| Jackson's own API | `jackson-3-api.md` (new): the immutable mapper, default typing, moved and removed features, the built-in modules, custom serializers / deserializers, the recipe's rewrites that do not exist in 3.1 | `tests/fix/test_v21zbw_jackson_api.py` | done |
| Review | four independent rounds with their own compiles (JDK 21) and runs on Jackson 2.21.4 / 3.1.4 and spring-data-redis 4.1.0: replacements that compiled and changed the output or the stored data format; loops and dead ends of the rule text with a stand-in in-house jar; facts; keywords. What they found and what was changed: the contract's "Review" and "Not covered" paragraphs | reviewers' reproductions under `out/scratch/jackson-libs/review-*` | done |
| Checked | unit tests (full suite 7,522 passed) on a developer Mac | — | done |
| Not checked | a real LLM with the new notes; the company projects; Maven's wording of these errors (the survey used `javac`); the full recipe chain of a run; run-time behaviour beyond the serializer and mapper runs | — | open |
| Not done | no code change: scoring, what a case's prompt says about another case's attempt, a deterministic repair of the recipe's wrong rewrites, the case identity of messages that need different rules | — | open |

## Status — 2026-11-24, Boot 4 renamed the Redis auto-configuration classes (v2.1z-bx)

The Redis oscillation of the run of 2026-11-23, as the user read it out, was about `RedisConnectionDetails`, not about
the serializers of v2.1z-bw. Contract: `docs/INTERFACES.md` "v2.1z-bx".

| Item | What | Verification | State |
|---|---|---|---|
| Cause | Boot 4 moved `RedisConnectionDetails` / `RedisProperties` to `org.springframework.boot.data.redis.autoconfigure` and renamed them `DataRedis…`; the note's "moved to `<tech>.autoconfigure`" gave a name that does not exist, the LLM took it for removed and ported the code to a type whose old name is gone too | the user's lines; jar listings and `javap` of Boot 3.3.13 and 4.1.0 | read |
| Note | `boot4-packages.md`: the Redis renames, Kafka (moved only), the JPA / Hibernate auto-configuration classes; "a moved name that is not found was renamed, not removed: never port the code to another type"; a keyword for the old and new names | `tests/fix/test_v21zbx_boot_redis_names.py` | done |
| Checked | unit tests (full suite 7,527 passed) on a developer Mac | — | done |
| Not checked | a real LLM with the note, the company project; other Boot modules with renamed classes | — | open |

## Status — 2026-11-24, what a case is told about the earlier fix its errors come from (v2.1z-by)

The first half of handling oscillation in the loop itself (the user: for something called an agent, solving the
oscillation is the better way; "일단 진동이슈부터 해결"). Contract: `docs/INTERFACES.md` "v2.1z-by".

| Item | What | Verification | State |
|---|---|---|---|
| Read in the code | case Y, left behind by a kept fix of case X, got one hint line naming that attempt: not what it was fixing, not what it changed; X is no longer in the build, so nothing told the model that undoing the fix brings X back. When X was back, its own `improved` attempt was listed under "they did NOT resolve it" | `sbmig/loop/fixloop.py`, `sbmig/fix/context.py` | read |
| Prompt | section "Earlier fix these errors come from (it is in the tree)" directly after the case's errors, never truncated: the attempt, the errors it was fixing, its diff lines in this case's files, "undoing it brings them back, leave both sets resolved"; only for an attempt that resolved its own case and is still in the tree, else the old hint line. Section "These errors were resolved before and are back" for the case's own attempt whose errors (file and signature) returned. Rule 13 says both | `tests/loop/test_v21zby_earlier_fix_context.py`, `tests/fix/test_prompt_scope.py` | done |
| Bookkeeping | `_introduced` names the latest attempt that brought an error into a file and forgets an error that is no longer in a build; a zero-LLM pre-try of the same case is not "another case" | same test file | done |
| Review | one independent review with failing scratch tests: an attempt that had NOT resolved its case was described as a fix not to undo; "resolved before and are back" was said for the same case in a file the build had not reached; a stale entry named the wrong attempt; a test that could not fail; the split by object identity. All fixed and ported as regression tests | `out/scratch/earlier-fix-review/` | done |
| Checked | unit tests (full suite 7,554 passed) on a developer Mac | — | done |
| Not checked | whether a real LLM then finds a fix that leaves both sets resolved; the fixes of the review were not reviewed again | — | open |
| Not done | scoring: a fix that undoes another one is still `improved` when its own errors disappear (next round) | — | open |

## Status — 2026-11-24, a fix that undoes another case's fix: the trade-back rule, observed first (v2.1z-bz)

The second half of handling oscillation in the loop itself. Contract: `docs/INTERFACES.md` "v2.1z-bz".

| Item | What | Verification | State |
|---|---|---|---|
| Read in the code | `_score` says `regressed` only when an attempt's own errors remain; a fix that makes its errors disappear by undoing another case's fix is `improved`, both scripts are credited as successes, and the run ends at the build-level oscillation check | `sbmig/loop/fixloop.py` | read |
| Rule | a trade-back needs all four: an error that an earlier kept fix of another case had resolved is back; that fix had changed the error's line; one hunk of the attempt's own diff puts those lines back; the error is reported on them again. An error without a line, an unreadable diff or a build that cannot tell gives no verdict | `tests/loop/test_v21zbz_trade_back.py` (53 tests) | done |
| Modes | `loop.trade_back`: `observe` (default) records the verdict in the journal (`trade_back`, `mode: observe`) and on the attempt, and changes nothing else; `revert` scores the attempt `regressed`, reverts it, credits the script as a failure and blocks the case that keeps undoing at `loop.oscillation_limit`; `off` computes nothing. State is per run of the loop | same test file; the loop, report, core and remediation test folders pass with each value in the environment | done |
| Deployment | `SBMIG_LOOP__TRADE_BACK` as an optional key of `sbmig-env` (commented in 20), its line in the 81 template, rows in `deploy/README.md` and `deploy/ENV.md` | `tests/deploy/test_manifests.py` | done |
| Real Maven | a small project with a scripted LLM (fix X leaving Y, fix Y by restoring the old lines, fix Y properly): `revert` ends BUILD SUCCESS with 4 LLM calls; `observe` and `off` end BLOCKED after 37, `observe` with the `trade_back` event | `out/scratch/trade-back/run.sh` (run by the implementer and again by the PM) | done |
| Review | two independent rounds with reproductions. The first: the (file, signature) pair alone reverted a correct fix that caused a new error of the same kind, blamed an attempt after a build that had stopped early, and carried a queued block into the next run. The second: javac hides flow errors behind attribution errors, so a correct fix that restored an import was reverted; the attempt's hunks were pooled. The rule was narrowed each time | `out/scratch/trade-back-review/`, `out/scratch/trade-back-review2/` | done |
| Why `observe` is the default | each review found a legitimate run that the rule, as it then stood, turned into a blocked case; its last form was not reviewed again. What the rule would do is read from real runs' journals first | — | decided by the PM, told to the user |
| Checked | unit tests (full suite 7,610 passed) on a developer Mac | — | done |
| Not checked | a real LLM, the company projects, multi-module and MSA projects with real Maven, the remediation's loop and framework runs, how often a real undo restores the old lines exactly | — | open |

## Status — 2026-11-24, a stored script that took part in a round trip is not a success and is not reused on its own (v2.1z-ca)

The KB side of the trade-back rule. Reproduced with real Maven before the change (`out/scratch/kb-replay/`): after the
`observe` run of `out/scratch/trade-back/`, both stored versions of the round trip read `successes 1, failures 0`, and a
second run on that KB reused both without an LLM call and made the round trip again. Contract: `docs/INTERFACES.md` "v2.1z-ca".

| Item | What | Verification | State |
|---|---|---|---|
| Credit | an attempt with a trade-back verdict that ran a stored version is credited `round_trip` (a failure), never `improved`; in `revert` it is `round_trip` instead of `reverted`. The resolver whose fix was undone gets `round_trip` too, replacing the credit of its own try, when the undo stays in the tree (`observe`, a failed revert, `loop.revert_on_regression: false`). Journal `script_credit` with `"credited": "round_trip"`, a note on each attempt | `tests/loop/test_v21zca_round_trip_credit.py` | done |
| Store | `round_trip` is in `FAILURE_RESULTS`; `CaseScript.round_trip` (default false); a success already recorded for the same try (`run_id`, `round`, `n`) and the version's own scope is taken back (`successes` −1, `projects`, `proven` → `unverified` unless resolved elsewhere); other-scope runs only in `runs[]`; a KB import keeps the mark when either side has it | `tests/errors/test_v21zca_round_trip.py` | done |
| Reuse | `CaseStore.best`, `stored_best` and `stored_next` never select a marked version (as `non_idempotent`); `latest` (the augment base) unchanged; `scripts_text` shows ` round-trip` | `tests/triage/test_v21zca_round_trip_reuse.py` | done |
| Clearing | a later success of the version's own scope (only an LLM answer with the same code can give it) or `sbmig kb cases activate <case> <version>` | same test files | done |
| `observe` | the run is unchanged (no revert, no block, the outcomes of "v2.1z-bz"); the KB credit of the two versions is the one difference. `off`: byte for byte as before | same test files | done |
| Docs | `agent-doc/04-cases-scripts-kb.md` (reuse order, the trade-back paragraph under scoring, the field, `activate`), `docs/kb-map/`, `docs/migration-agent/README.md`, `docs/PROGRESS.md`; the comment of `loop.trade_back` in `config/default.yml`, its line in `deploy/k8s/20-configmap.yaml` and its rows in `deploy/README.md` / `deploy/ENV.md` now say that `observe` marks the stored scripts | `tests/docs`, `tests/deploy` | done |
| Checked | full suite 7,671 passed on a developer Mac; real Maven 3.9.10 / JDK 21, two runs in a row on one KB with `observe` (`out/scratch/round-trip-kb/`): both versions marked after run 1 (`successes 0`), run 2 reuses neither and asks the LLM; on the KB an oscillating run had left before the change, the first run replays both once and marks them, the second reuses neither | — | done |
| Review of the change | one independent review with reproductions (`out/scratch/round-trip-review/`): a version of the other scope was not marked, a success of a reuse cleared the mark, a `kb import` of an earlier export brought the taken-back success back. All three fixed with regression tests (`credit(..., reused=)`, the mark in every scope, the take-backs a merge can see); a verification of those fixes (`out/scratch/round-trip-verify/`) confirmed the first two, found that the first form of the import fix (a recount from the capped run history) dropped the successes of a widely reused version, and that a mark set from a run of the other scope could not be cleared by an LLM answer: both fixed with regression tests, the verifier's reproductions pass | — | done |
| Review of the rule | a third independent review of the trade-back rule (`out/scratch/trade-back-review3/`, fakes and real Maven): `revert` is not fit to be the default (it always keeps the earlier fix; when that one was wrong, the correct restore is reverted and blocked). `observe` stays the default; recorded in `docs/INTERFACES.md` "v2.1z-bz" | — | done |
| Limits | a KB written before this change may hold such pairs as successes: they are marked the first time a run replays them and reaches the verdict (that run still makes the round trip once; `sbmig kb cases retire` or a new KB folder avoids it); an undo that rewrites the lines instead of restoring them gives no verdict and so no mark; a build pod on an older image does not honour the mark (it reuses such a version) but keeps the field when it rewrites the `case.json` | — | known |
| Not checked | a real LLM, the company projects, the company KB that already holds such pairs | — | open |

## Status — 2026-11-24, the same error in another module is another error (v2.1z-cb)

A company run on a multi-module company project ended blocked as oscillation after nine builds while it was fixing
the same maven-compiler-plugin error (`Cannot find version for annotation processor path
'org.projectlombok:lombok.jar'`) one module per build: Maven stops at the first failing module, the error has no
file, and the stall / oscillation checks, the scoring and the error list could not tell module 1's error from
module 2's. Contract: `docs/INTERFACES.md` "v2.1z-cb".

| Item | What | Verification | State |
|---|---|---|---|
| Place | the place of an error is its file, else `@<module>` for an error without a file, else `''` (`_place` in `sbmig/loop/fixloop.py`) | `tests/loop/test_v21zcb_module_place.py` | done |
| Scoring | `_pair` returns (place, signature): what is left of an attempt's targets, what is new, `introduced`, the resolved pairs of the trade-back rule | same test file | done |
| Stall / oscillation | the multiset compared between builds is the count per (place, signature); the same kind of error in another file or module is another error set. `IterationRecord.signatures` (the report) stays `signature_multiset()` | same test file | done |
| Error list | `_match` pairs a file-less error only with an entry of the same module; an occurrence in another module is a new entry carrying its module; two modules failing in one build are two entries | `tests/errors/test_v21zcb_module_entries.py` | done |
| Not changed | errors with a file; case ids and L1 / L2 signatures (the module stays masked, the KB reuses a case across modules and projects) | — | — |
| Checked | real Maven 3.9.10 / JDK 21, a three-module project whose modules each list a processor path without a version, scripted LLM (`out/scratch/module-place/`): with answers that differ per module the three poms are fixed one after the other, no `stall` and no `oscillation` event, one list entry per module, the build passes. Before the change the unit test of the same sequence gave two oscillation events, and the direct case scored the first fix `no_change` and rolled it back | — | done |
| Review | one independent round on a copy of the commit (`out/scratch/module-place-review/`): the checks lost nothing that costs LLM calls (50 rounds per sequence: an error alternating between two places is blocked as OSCILLATION after 3 calls where it ran to the cap of 20; an error that never repeats a place ends at the same cap in both). One defect, older for errors with a file and now reachable: after a rollback the next try's baseline counted every targeted error absent from the build as restored, also those the build could not show, so identical builds read `partial` and the change stayed. Fixed: only errors the build could have shown (`_visible_in`) count as restored | `tests/loop/test_v21zcb_restored_visible.py` | done |
| Left open | the ladder still read the occurrence in the next module as the same case going on: closed by v2.1z-cd | — | closed |
| Not checked | a real LLM, the company projects | — | open |

## Status — 2026-11-24, an annotation processor path without a version gets one in the restructure (v2.1z-cc)

The cause of the error in v2.1z-cb: the module poms list Lombok under maven-compiler-plugin's
`<annotationProcessorPaths>` without a `<version>`, the as-is parent's dependency management supplied it, and the
target chain does not manage `org.projectlombok:lombok`. The version step wrote the `<dependencies>` entry, the
processor `<path>` stayed empty, and every module cost the fix loop an LLM ask and two builds. Contract:
`docs/INTERFACES.md` "v2.1z-cc".

| Item | What | Verification | State |
|---|---|---|---|
| Rule | in every restructure mode that runs the version step, right after `_drop_managed_versions`: each `<path>` under a maven-compiler-plugin `<annotationProcessorPaths>` (build plugins and plugin management) with groupId and artifactId, no `<version>` and no `${…}` gets the first that applies: (1) managed in the pom's own chain inside the project or the company parent chain: left; (2) the pom's own dependency of the same g:a, classifier and type: the same text; (3) what the dependency step would write; (4) the one literal version of the project's other poms; (5) left with a note naming the path and the pom. Never the repository's newest release; steps 3 and 4 skipped for a classifier or a non-jar type; protected keys untouched | `tests/restructure/test_v21zcc_processor_paths.py` | done |
| Recorded | each version written is a line of `RestructureResult.versions_pinned` (`<g:a>: <version> ← <source> (annotationProcessorPaths, <pom>)`), one restructure note with the count, journal `versions_pinned` with `"section": "annotationProcessorPaths"`, error-list rows `annotation processor path version written: <g:a> <v> (<source>)` | `tests/loop/test_v21zcc_processor_path_rows.py` | done |
| Not changed | runs without a restructure (a framework run keeps its parent); paths with a version, also when it differs from the dependency's; the fix loop's handling of the message when it still appears | — | — |
| Maybe managed | without the effective pom of the new chain, a pom whose chain imports a BOM inside the project or has a `<dependencyManagement>` in a profile gets no version from steps 2 to 4 (one note per path): writing one could override what Maven would have resolved from that management | `tests/restructure/test_v21zcc_processor_paths.py` | done |
| Checked | 27 unit tests; real Maven 3.9.10 / JDK 21 with the real pipeline on a three-module project whose as-is parent managed the path's artifact (`out/scratch/processor-paths/`): with the step switched off the first builds stop with the message for one module after the other, with it three versions are written and the run ends `build=ok` | — | done |
| Review | one independent round on a copy of the commit (`out/scratch/processor-path-review/`, sbmig probes and real Maven): the refactoring of the dependency step's version choice is behaviour-preserving (72-case differential), MS949 / CRLF poms are edited byte-true. Found and fixed: an imported BOM not seen without the effective pom (measured: a Lombok path left empty builds through the BOM, the same path with the as-is 1.18.12 written fails on JDK 21), a repository-guessed version reaching paths, a classifier path left empty because the plain g:a was managed, a Boot BOM version written without an as-is capture. The fixes were not reviewed again | — | done |
| Limits | maven-compiler-plugin resolves a version-less path from the dependency management from 3.12.0 on: under an older plugin a managed path that the step leaves empty still fails; the requester's Korean report shows a written version only in the pom's diff | — | — |
| Not checked | a real LLM, the company projects, `msa_pom` mode by a test, the e2e fixtures (none has a version-less path) | — | open |

## Status — 2026-11-24, a case that shows up at a new place starts with the script that resolved it elsewhere in this run (v2.1z-cd)

The rest of the run of v2.1z-cb: the tries of a case were counted per case and run, wherever its errors were, so the
same module-level error in module 2 read as "the case is still not resolved" and the LLM was asked to augment the
script that had just resolved module 1. The real-Maven reproduction (`out/scratch/module-place/`, answers with the
same code for every module) ended blocked `repeated_failure` after 37 LLM calls. Contract: `docs/INTERFACES.md`
"v2.1z-cd".

| Item | What | Verification | State |
|---|---|---|---|
| Places | an earlier attempt of the case was made here when one of the places of the errors it targeted is a place of the case's errors in the current build, elsewhere otherwise (files through the registry's canonical-file mapping) | `tests/triage/test_v21zcd_new_place.py` | done |
| Ladder | `BuildFixLoop._previous(ladder=True)` holds the attempts made here only, so `script.max_llm_tries_per_case`, `max_augments_per_case`, `max_edit_tries_per_case`, `max_declines_per_case` and `reuse_versions` hold per case, run and set of places; the prompt's "Previous attempts on this case" keeps every attempt | `tests/loop/test_v21zcd_ladder_per_place.py` | done |
| First rung at a new place | with nothing made here, the stored version whose run resolved the case elsewhere in this run (`improved` / `build_ok`, the script ran) runs again first: a reuse, no LLM call, source `kb-script`, log line `KB 탐색: 이번 실행의 v<N> (<attempt>, <place>에서 해결) → <place>에 다시 실행`; not with `script.reuse: false`, a `retired` / `non_idempotent` / `round_trip` version or missing code. It counts as the stored-version step of the new place; if it does not help, augment, then new | same test files | done |
| Identical code | "the LLM answered with v<N> again (identical code)" is refused only for the places it ran on | same test files | done |
| Checked | real Maven 3.9.10 / JDK 21, the three-module project of v2.1z-cb, scripted LLM (`out/scratch/ladder-per-place/`): answers with the same code for every module end `build=ok` with 3 LLM calls (the structure review and one per case) where the run had ended blocked after 37; answers that differ per module: 3 calls instead of 6; full suite 7,764 passed on a developer Mac (after v2.1z-cd and the review fixes of the day) | — | done |
| Bound across places | the LLM asks of a case in one run, over every place, are capped at twice `script.max_llm_tries_per_case` (40 with the default): then the case is blocked `repeated_failure` whatever place it shows at; reruns are not LLM asks and do not count | `tests/triage/test_v21zcd_new_place.py`, `tests/loop/test_v21zcd_ladder_per_place.py` | done |
| Review | one independent round on copies of the commit and its parent (`out/scratch/ladder-review/`): no path that runs a wrong script (reruns go through the same script runner and guards, another MSA target's attempts are no candidates, a `non_idempotent` version is never rerun). Found and fixed: a case cycling through five places (more than `loop.oscillation_window`) used 45 LLM calls where the parent commit blocked after 20 (the bound across places: the same ring now ends blocked after exactly twice the cap); a rerun candidate was checked against the store's `round_trip` mark only (an attempt the loop recorded in `_round_trips` is no candidate either). The fixes were not reviewed again | — | done |
| Limits | with `script.reuse: false` there is no rerun; a rerun that changes nothing at the new place is credited `apply_failed`; the caps hold per set of places, so a case can use more LLM calls in total than `script.max_llm_tries_per_case`, up to the bound across places; a script that resolves one place and breaks a new one every time is rerun without an LLM call until the rounds end (builds only); an answer applied as edits leaves no rerun candidate | — | known |
| Not checked | a real LLM, the company projects | — | open |

## Status — 2026-11-24, a rename or a removal that Windows refuses while another program has a file open is waited for (v2.1z-ce)

The company PC run of the evening (Windows, local web run, on the head of v2.1z-cd): the migration ended BUILD
SUCCESS, 101 entries in the error list, 100 resolved. The module-level annotation processor case of v2.1z-cb was
resolved in four modules by reruns of one stored script, without an LLM call, so v2.1z-cb and v2.1z-cd hold on a
company project; the step of v2.1z-cc did not keep that error out of the first build there (the reason is in a log
line not yet read). The chained remediation then ended `FAILED internal_error` 27 seconds after its start:
`PermissionError: [WinError 5]` at the rename of `remediation/.accepted.partial` to `accepted`. The same rename had
passed on that PC on 2026-11-12 with the same code. Contract: `docs/INTERFACES.md` "v2.1z-ce".

| Item | What | Verification | State |
|---|---|---|---|
| `fsops` | `sbmig/remediations/fsops.py`: `replace`, `rename`, `unlink`, `rmtree` wait for Windows errors 5 and 32 (`rmtree` also 145) for up to 60 s, pauses from 0.05 s doubling to 2 s; a read-only entry is made writable and removed; anything else is raised at once, so Linux is unchanged | `tests/remediations/test_v21zce_fsops.py` | done |
| Call sites | every rename, replace and tree removal of `sbmig/remediations/` goes through it (the intake's rename first); left alone: the stale-claim takeover, the cleanup that ignores errors, the service's job-folder removal; a syntax-tree test keeps new bare forms out | same file | done |
| Callers that go on | an exception raised after a full wait is marked (`fsops.waited_out`): `intake._write_back` does not repair and try again for it; inside `fsops.one_wait()` (`intake.sync_tree_table`, `fixer._remove_leftovers`) later refusals wait 2 s after one give-up | same file | done |
| Log lines | `remediation: <op> of <name> refused (WinError <n>) … waiting up to <s> s`, `… went through after <t> s (<k> tries)`, WARNING `… still refused after <t> s …`; the RUNBOOK symptom table and `agent-doc/11` name them | — | done |
| Review | three rounds by one independent reviewer, every finding reproduced first: a double wait in `_write_back` (120 s per held file), a claim takeover acting on an old judgment, a process-wide give-up memory that took the wait from unrelated calls, three full waits at the end of a fix loop, test gaps; Linux compared call by call on Python 3.12 and 3.13 (450 cases, no difference) | `out/scratch/fsops-review/` | done |
| Checked | full suite 7,807 passed on a developer Mac | — | done |
| Limits | a program that keeps a file open for more than 60 s still fails the step; a refusal that can never go away and reports error 5 is waited for too; a stop request is not looked at while a call waits | — | known |
| Not checked | Windows itself (the tests raise the Windows errors from patched calls); Python 3.10, 3.11, 3.14; which program held the file on the company PC | — | open |


## Status — 2026-11-25, a refusal that lasts names the programs that have the file open (v2.1z-cf)

The company PC retest of v2.1z-ce (Windows, local web run): the intake's rename passed, the remediation reached its
second round and failed in `freeze_delivery`: `replace of .result.next.zip still refused after 60.0 s (36 tries,
WinError 5)`, the destination being round 1's `delivery/result.zip`. Minutes later the file could be renamed by
hand, so the holder lasted more than a minute and not for good. Which program it was is not known. Contract:
`docs/INTERFACES.md` "v2.1z-cf".

| Item | What | Verification | State |
|---|---|---|---|
| Holder names | `fsops.holders(paths)`: the programs that have a file open, through the Windows Restart Manager (`ctypes`, standard library); `this process` marked; base names only | `tests/remediations/test_v21zcf_holders.py` (callbacks with the documented signatures, structure layout) | done |
| When | one lookup, when the 60 s are up, in a daemon thread waited 5 s at most; none while the call is retried, none inside a `one_wait()` block after a give-up, none while an earlier one has not returned | fake clock and real clock tests | done |
| Log line | WARNING `… still refused after <t> s (…): open in <names>`; when nothing is found, the lookup failed or did not return, the old sentence with the reason in brackets; the "refused" and "went through" lines are unchanged | exact-text tests; RUNBOOK symptom row | done |
| Own descriptors | a test guard that fails when this process holds a descriptor on a path it replaces, renames or removes (POSIX never notices): two-round delivery swap, intake, fix loop, resume, the IVAS upload | `tests/remediations/test_v21zcf_own_handles.py`, proved on a reader that never closes | done: nothing of ours is held |
| Review | four rounds by one independent reviewer; round 2 led to the cut to one lookup (a lookup during the retries was itself a handle under the directory); round 3 found nothing in the production code and a guard test that failed at random (the test run's disk watch); round 4 found nothing | every finding reproduced | done |
| Checked | full suite 7,915 passed on a developer Mac | — | done |
| Not done | the delivery still replaces `result.zip` in place: a holder that lasts still fails the round on Windows (on Linux an open file can be replaced). Whether to deliver under per-round names is decided when the holder is known | — | open |
| Not checked | Windows itself (the `ctypes` part never ran there); which program held the file | — | open |

## Status — 2026-11-25, the image's JDK is Amazon Corretto 21 at a pinned version (v2.1z-cg)

Relayed by the user: a named JDK 21 build in which Java4Shell (CVE-2026-114938) is fixed, fetched directly at that
version. The change log of Corretto 21 lists the CVE under `21.0.13.1.2` (2026-11-17). Contract:
`docs/INTERFACES.md` "v2.1z-cg".

| Item | What | Verification | State |
|---|---|---|---|
| Dockerfile | Debian's `openjdk-21-jdk-headless` is gone; the Corretto package of `CORRETTO_VERSION` is downloaded from `CORRETTO_BASE_URL`, its SHA-256 compared with the argument of the architecture, installed before `maven`; the build stops on a wrong checksum, on an OpenJDK package of Debian in the image, and when `java -version` is not the pinned build; `/opt/java21` links to the Corretto folder | real builds for arm64 and amd64 (emulated), a local mirror, a wrong checksum; `tests/deploy/test_v21zcg_image_jdk.py` | done |
| Closed network | `CORRETTO_BASE_URL` for an internal mirror with the `<version>/<file>` layout; `CORRETTO_TLS_VERIFY=0` for a network that inspects HTTPS (the checksum is still compared) | the mirror build; the switch only against the public address | done |
| Operator text | `deploy/README.md`: the argument table and one paragraph (which JDK, the mirror, the certificate error, moving to a newer build) | read | done |
| Not checked | a proxy, HTTPS inspection, the company's registry and cluster | — | open |

## Status — 2026-11-25, the admin page's log ZIP of one run carries the run's diagnostic files (v2.1z-ch)

The user, reading a failed cluster run: the admin download was too thin for analysis; the name of the pom an
OpenRewrite run could not read was in `logs/`, reachable only with kubectl. Contract: `docs/INTERFACES.md` "v2.1z-ch".

| Item | What | Verification | State |
|---|---|---|---|
| Members | `GET /admin/api/runs/{id}/logs.zip`: the text files under `logs/`, `errors.md` / `errors.jsonl`, the reports, the status files, the remediation's state, journal, reports, scans and build output; never `project/`, the remediation's trees, ZIPs, jars, patches, hidden files, LLM records; the archive of all runs is unchanged byte for byte | `tests/web/test_v21zch_admin_run_logs.py`; both archives built from one fixture with HEAD's code and the new code | done |
| Redaction | every added member is redacted while it is copied (a member up to 8 MiB as a whole with the end-of-run pass's own functions, a larger one line by line), and left out with its reason in `SKIPPED.txt` when that is not possible; added members stay out while the run's pass is pending | the two ways the pass can fail, a folder without a control state, a secret split across reads, URL userinfo with no secret set | done |
| Files | planning opens no file; a member is a regular file with one name inside the run folder and must be the planned file when copied (device and inode); cut at its planned size | a folder swapped for a link, a hard link, a FIFO, growth during the copy | done |
| Caps | 2,000 members, 2 GiB (members left out in a stated order instead of a 413), 20,000 listed entries with half for `logs/`; every folder not listed gets a line | cap tests; 200 MiB log in 4 s, 2,000 files of 1 MiB in 42 s on a laptop | done |
| Review | three rounds by one independent reviewer: 7 findings, 3, none; every finding reproduced | — | done |
| Found on the way | the userinfo pattern of `redact.py` is quadratic on a long run of letters and digits (0.4 s for 16,000 characters); the archive leaves such a member out, the pattern itself is unchanged | measured | open |
| Not checked | the cluster, NFS, Windows, real 500 MiB logs | — | open |

## Status — 2026-11-25, OpenRewrite gets a settings file it reads the way Maven does (v2.1z-ci)

A cluster run (a framework project): `transform.rewrite` failed twice with `Failed to parse or resolve the Maven POM
file or one of its dependencies` while `mvn clean package` of the same tree passed; the mirrors of the settings had
been changed that day. A first diagnosis (jars uploaded without a pom) was wrong and was caught by reproducing
before coding: OpenRewrite tolerates such a library, and the `Failed to download` lines of the log are printed on
passing runs too. Measured instead: OpenRewrite applies the settings mirrors with its own code and differently
from Maven. Which pom failed on the cluster is not confirmed yet. Contract: `docs/INTERFACES.md` "v2.1z-ci".

| Item | What | Verification | State |
|---|---|---|---|
| Measurement | rewrite-maven-plugin 6.46.1: `external:http:*` matches nothing (the original url is asked), `<blocked>` is ignored, the first matching mirror in file order wins; a pom in the local repository counts only with its jar beside it; `Unable to download POM` is the fatal line | real runs against local servers with access logs (`out/scratch/rewrite-settings/`) | done |
| Shadow mirrors | the OpenRewrite call gets `-s <copy>`: the original text plus, at the front of `<mirrors>`, one `<mirrorOf>sbmig:<id></mirrorOf>` mirror per repository id whose mirror OpenRewrite would choose differently, with the url (and a `<server>` copy) of Maven's choice; `openrewrite.translate_settings`, default true | property tests (1,782 Maven cases, 330 OpenRewrite cases); an integration test with the real plugin | done |
| Maven unaffected | a shadow matches no repository in Maven; nothing existing is moved or edited | real Maven 3.9.10: identical exit codes, requests, auth headers and warnings for original and copy in every compared shape | done |
| Secrets | the copy (it holds the `<servers>`) is written 0600 into a private temporary folder and removed when the call returns; any error passes the original file | tests of modes, removal, failure paths | done |
| Failure text | `not reachable: <repository> (<reason>); Unable to download POM: <g>:<a>:<v>; tried <repository>: HTTP <code>` in `sbmig.log`, the journal and the first hand-over line | real logs as fixtures | done |
| Retry | `openrewrite.download_retry` starts for a transfer problem only (429 / 5xx, reset, timeout, unknown host), never for OpenRewrite's download warnings or a 404 | the real-log table | done |
| Review | six rounds by one independent reviewer; the first design (moving exact-id mirrors, expanding `external:http:*` to an id list) changed Maven's own choice in edge cases (reproduced with real Maven) and was replaced by the shadows; later rounds closed the property filling (a url written as `${…}` is filled only when nothing can outrank the pom) | every finding reproduced | done |
| Operator text | the rule for mirrors (`*`, `external:*`, explicit ids, `!id`; no `external:http:*`, no `<blocked>`) in `deploy/README.md`; RUNBOOK symptom row | read | done |
| Not covered | repositories declared in poms of dependencies or in a parent outside the project; settings profiles activated by a property, a file or the OS; Central without a mirror when it is not reachable | — | known |
| Not checked | the company cluster and its settings; Windows; a plugin newer than 6.46.1 (the integration test fails when its parsing changes) | — | open |

## Status — 2026-11-25, the comments of `sbmig/` rewritten for readers of Korean

Reviewers at the company called the comments cluttered. They read only the Korean; the English part is the working
note for whoever changes the code. The rule: `docs/v2/CODE-COMMENTS-KO.md` (the Korean part first and written as a
Korean developer writes by hand; the first line says what the thing does, then the few lines a reader needs; rules a
maintainer must keep stay in the Korean as short list lines; inline comments Korean, one line, no English twin; no
version tag, date or review story in a Korean line; the English part keeps rules, invariants, couplings and the
contract pointer and loses history).

| Item | What | Verification | State |
|---|---|---|---|
| Sweep | every module under `sbmig/` (180 files): docstrings and comments rewritten by workers with a Korean-developer persona, a pilot of five files first | per file `scripts/check_comments_only.py` (the syntax tree without docstrings equals the commit before) | done |
| Code unchanged | of the 180 files, 177 have a syntax tree identical to the commit before the sweep; the three that differ are the files of the two feature increments of the same day (`web/admin.py`, `rewrite/runner.py`, `core/config.py`) | one whole-tree comparison at the end; full suite 10,199 passed | done |
| Size | `sbmig/` 113,164 lines to 108,612; docstring lines 20,776 to 15,647; comment lines 7,826 to 6,916; English-only docstring lines 7,568 to 4,289; Korean lines carrying a version tag or a date 45 to 0 | counted by script | done |
| Left alone | docstrings shown to people at run time (the help texts of the CLI commands: `sbmig --help` prints the same text) and every string literal (prompts, report text, the helper API table the LLM sees) | compared output | done |
| Corrected on the way | Korean or English notes that said something the code does not do (a dozen places: where an underscore is put, what is returned when nothing is found, the order in which settings sources are merged, "sources are never modified" in the remediation, which store implements an interface) now say what the code does | read against the code by each worker | done |
| Not done | the comments of the page (HTML / JS), of `config/*.yml` and of `deploy/`; whether the reviewers accept the result | — | open |

## Status — 2026-11-26, a library that has only a jar with a classifier, and no pom, no longer stops the conversion (v2.1z-cj)

The cluster's failed conversion of a framework project (2026-11-25) was not the mirror difference of v2.1z-ci. The
facts of 2026-11-26: every tried repository answered `HTTP 404` and none was unreachable; the project declares each
framework module with a `<classifier>`, and the repository holds only `<a>-<v>-<classifier>.jar` for that version.
OpenRewrite accepts a missing pom only with a main jar `<a>-<v>.jar`; Maven only warns. Every framework project on the
cluster is hit, on every run. Contract: `docs/INTERFACES.md` "v2.1z-cj".

| Item | What | Verification | State |
|---|---|---|---|
| Cause | reproduced with rewrite-maven-plugin 6.46.1 and Maven 3.9.10: the recipe run fails on an empty local repository and again after the jar was downloaded; a minimal pom with `packaging` jar does not help; one with `packaging` pom makes the run pass, and Maven still builds | real runs, scratch `out/scratch/classifier-pom/` | done |
| The stub loop's second form | `sbmig/build/pomless.py`: the sentence `Unable to download POM: G:A:V. Tried repositories:`; proof (not a snapshot, no pom and no main jar in the local folder, a regular non-empty `<a>-<v>-<classifier>.jar` there, no repository returns the pom or the main jar); a minimal pom with `packaging` pom; the same call again | `tests/build/test_v21zcj_classified_pomless.py` (43 tests); the real loop through `run_logged_with_stubs`: round 0 fails, two stubs, round 1 BUILD SUCCESS with changed files, then `clean package` passes | done |
| One rerun per log | OpenRewrite names only the first failing module's libraries; the libraries of Maven's `The POM for G:A:jar:C:V is missing` warnings in the same log are handled in the same round, only when a library of the sentence got its stub | real two-module project: three recipe runs before, two after; a refused snapshot beside healthy libraries: one run, no stub | done |
| Cap | `build.pomless_stub_max` 20 to 60 (a framework has more than twenty modules) | defaults test | done |
| A later run is told | `known_coordinates` keeps jar dependencies with a classifier | unit test | done |
| Review | three rounds by one independent reviewer with real Maven runs: round one found the snapshot case and the rerun per module, round two the useless rerun behind a refused library, round three nothing. Measured with a stub in place: a dependency on the same coordinate without a classifier, with another classifier or another type fails as before; `dependency:tree` prints the same line | reviewer's runs | done |
| Whole suite | 10,242 passed | `pytest` | done |
| Documents | `agent-doc/07` (both cases, within its size limit), `deploy/README.md`, `docs/migration-agent/README.md`, RUNBOOK symptom row | `tests/docs` | done |
| Not covered | a transfer error on the pom of such a library stops Maven itself (v2.1z-ax reads only the form without a classifier); snapshots; a zero-length main jar; a plugin's own dependency in such a log gets an unnecessary stub; nothing removes a stub when the real pom is uploaded | — | known |
| Not checked | the company cluster (the user's hand-made poms of the same form are the first check there) | — | open |

## Status — 2026-11-26, a framework project whose conversion is done is shown as done (v2.1z-ck)

The first framework project that got through the conversion on the company cluster ended with a failed build, as
designed, and the page called it 「미완료」. The user: "사내 프레임워크는 이정도면 완료니까 미완료로 하지말고 사내
프레임워크 java 21, jakarta 변환 완료면 완료로 화면에 표시되도록 해줘! 빌드가 안되더라도 프로세스상으로는 완료니까!"
Contract: `docs/INTERFACES.md` "v2.1z-ck".

| Item | What | Verification | State |
|---|---|---|---|
| The rule | `result_line.conversion_complete(report)` (object or `report.json` dict): a reduced-scope migration, no abort flag, no `rewrite-failed` / `hollow-reactor`, a result for every planned conversion step and none failed, a final build result. Derived from stored report data, so earlier runs are shown the new way | unit tests on both forms; engine-driven tests with the real orchestrator and the fakes (build fails, conversion fails, a second service skipped for the time budget, stop request, http blocker, build passes) | done |
| Unchanged on purpose | `success`, exit code 2, `SBMIG-RESULT … build=FAIL`, the fleet's `incomplete`, the error sections | tests | done |
| Run status | `conversion_complete: true` (exit code 0, 2 or not recorded; never for a remediation-flow run or a pod that ended with another code) | `tests/web/test_v21zck_status_admin.py` | done |
| The page | title in the success colour 「JDK 21, Jakarta 변환을 마쳤습니다. 변환 뒤 빌드는 통과하지 않았습니다」, 「완료」 in 「지난 실행」, the build step with an exclamation mark in the warning colour instead of a red cross, the note under the rail | page functions run under node; a real browser on a stored framework run and on a copy with `rewrite-failed` (list, card, rail, 420 px, switching runs) | done |
| The admin page | result word `converted`, 「변환 완료」 | tests | done |
| The reports | head cell 「✅ JDK 21, Jakarta 변환 완료 (변환 뒤 빌드는 실패)」 / `✅ CONVERTED (the build does not pass)`, the paragraph under it starts with the conversion being done; console `CONVERTED (the build does not pass)` | tests; rendered guides read top to bottom; goldens unchanged | done |
| What the label must not hide | a reduced-scope run names the files OpenRewrite could not read in 「확인해 주세요」 (「변환되지 않은 파일」; without names: the rewrite log); three sentences that were untrue for a run without the fix loop or with a failed build were corrected (flag text, JSP line, a line shown in English) | engine-driven tests | done |
| Review | four rounds by one independent reviewer. Round one: a skipped service step in an MSA plan read as done, a pod that died after the report read as done, weak evidence for the final build, operator guidance cut from `agent-doc/13`. Round two: unparsed files reached no place a reader looks, the page and the server disagreed about exit code 0. Round three: the plugin's nameless summary was counted as one file. Round four: nothing | every finding reproduced first | done |
| Whole suite | 10,353 passed | `pytest` | done |
| Documents | `agent-doc/00` §7 (the rule and where it shows), `agent-doc/13` (pointer), `deploy/README.md`, `docs/RUNBOOK.md` §0.3, `docs/migration-agent/README.md` §4.9 | `tests/docs` | done |
| The PM's choices | the rule also holds with `framework.fix_loop` on; unparsed files and JSP leftovers do not undo the label; 「JDK 21, Jakarta」 names the scope also when the plan left the jakarta set out | told to the user | open |
| Not checked | the company cluster and Job mode (the exit-code paths are read from the code); the real plugin printing only its summary line; an MSA plan made by the real planner, end to end | — | open |

## Status — 2026-11-27, the Korean comments read at a glance (comment polish)

After the sweep of 2026-11-25 / 26 the user asked for one more pass: "너가 나한테 대답해주듯이 그런 말투와 핵심내용만
전달하게! build_tool.py에 detect_build_tool 안에 if _has_any 위로 붙은 주석처럼 보자마자 알기 쉽게!! 파일 최상단에 붙이는
주석은 그냥 어떤 일을 하는지만 간략하게 적어도 돼!" The comment held up as the model:
`# pom이 있으면 Maven으로 본다. 함께 있는 Gradle, Ant 파일은 무시하고 reason에 "ignored"만 남긴다`.
The rule: `docs/v2/CODE-COMMENTS-KO.md` section 2 (lengths) and the new section 3.1. No behaviour changes.

| Item | What | Verification | State |
|---|---|---|---|
| The rule | a module header's Korean is one or two lines that say what the file does (callers and rules live in the English note); every Korean line: one fact per sentence, the case first and then what happens, the meaning instead of the mechanism, the core only; an inline comment says which case this is and what is done about it | `docs/v2/CODE-COMMENTS-KO.md` | done |
| Pilot | `sbmig/analyze/build_tool.py`, `sbmig/web/jsonsafe.py`, `sbmig/core/stage.py`, `sbmig/kb/store.py`, written by the PM as the worked example | read by the PM | done |
| The pass | all 181 files of `sbmig/`, 19 work sets, one worker per set with the pilot and the rule as its brief | per set: syntax tree without docstrings and the code token stream equal to before, header length, added lines within 110 characters, a sample of the diff read by the PM | done |
| Size | module header Korean lines 1,371 to 266 (179 modules had more than two); Korean comment and docstring lines 16,078 to 15,180, of them 4,968 new or reworded | counted with one script on the base commit and the result | done |
| The package map | `sbmig/__init__.py` keeps its Korean list (one line per package): it is the one header whose content is the list | the PM's decision, written into the rule | done |
| Claims put right on the way | Korean lines that said something the code does not do, found while rewording: the remediation chain also runs after a failed build of a framework project, the planner's LLM advisor, the unknown-key warning descending into dict / list fields, `finish` of the remediation graph, the boot WAR conditions of the restructurer, `plan_iteration` keeping its order, the cut of a long Job name | each read against the code by the PM | done |
| Test | `tests/docs/test_korean_comments.py::test_module_header_korean_is_at_most_two_lines` | `tests/docs` | done |
| Review | four rounds by independent reviewers, 13 passes, 79 findings (41 Korean lines that said something the code does not do, 36 unclear sentences, 2 headers, no lost fact). Round one: every file once (5 wrong lines). Rounds two and three: the largest and most subtle files line by line against the code (24 wrong lines, most of them imprecise before the polish too: a list that named only some of the cases, one of two conditions). Round four: the fixes themselves (8 of 36 places still left out a rule) and an old-against-new comparison of the remaining 139 files (4, two of them in the PM's own pilot files) | each finding read against the code by the PM before the fix; `scripts/check_comments_only.py` after every fix | done |
| Whole suite | 10,354 passed (10,353 before, plus the header-length test) | `pytest` | done |
| Lesson | a comment that lists cases claims the list is complete. Where the full rule is long the Korean now states the core and names the function that holds the rule, and the first fix of such a line was wrong again in 8 of 36 places: a fix of a comment is reviewed like a fix of code | — | noted |
| Not checked | files outside the line-by-line passes had their reworded lines compared with the old text and checked against the code only where the two differed; Korean lines the polish did not touch were not read against the code at all | — | open |
| Not in this pass | the page's HTML / CSS / JS comments, `config/*.yml` comments, `deploy/` comments | — | open |

## Status — 2026-11-27, a framework project converted into a generated Spring Boot project: the converters (v2.1z-cl)

The user showed the company's guide to an earlier in-house tool that generates a new Spring Boot project from a
framework project and said that framework projects are handled in two ways from now on: the framework only
upgraded (its document is still to come), or converted ("디렉토리는 명시되어있는대로 쪼개주면 될거 같구"). This round
builds the converters of the second way. **Nothing is wired into a run: the deployed behaviour is unchanged.**
Rules, records and module table: `docs/FW-CONVERT.md`; contract stub: `docs/INTERFACES.md` "v2.1z-cl".

| Item | What | Verification | State |
|---|---|---|---|
| The specification | the guide's rules written into `docs/FW-CONVERT.md` with the framework's name as a token (`{Fw}` / `{fw}`); what the guide records as a defect of the earlier tool, or leaves open, is decided there and marked *sbmig* | read against the guide by the PM | done |
| Shared contract | `sbmig/fwconvert/model.py` (records), `rules.py` + `knowledge/fwconvert/rules.yml` (vocabulary, token expansion, overlay for company values), `naming.py` | `tests/fwconvert/test_contract.py` | done |
| Names and inventory | project name / domain / package (A13), file kinds, component kind / risk / order, risk hand-over items | unit tests | done |
| SQL file → mapper | statement element by the first SQL keyword, `:name` / `?` parameters (string literals, comments, casts, Oracle q-quotes left alone; `isNamed`), generated keys, cut ids, CDATA, a tolerant read of broken XML, existing mappers copied (A1 to A5) | unit tests; every mapper validated against the MyBatis DTD | done |
| Service XML → resources | activity dialect, activity kinds, the DB classifier (A7, A8), methods, the `SqlSession` call table, REST endpoints with the exposure rule, router transitions, the stub rule (A10), several mappers and several services per name / file | unit tests | done |
| Java generation | `{X}Service`, `{X}Store`, `{X}Logic`, `{X}MybatisStore`, `{X}SpringLogic`, mapper and router controllers, page controllers (A6, A10) | unit tests with a structural checker; integration: every generated class compiled with `-Xlint:all -Werror` against Spring 7.0.10 / MyBatis, requests through MockMvc, counts and writes against H2 | done |
| Front end | copy into `WEB-INF/static/{p}/` (A12), absolute JSP include paths rewritten to where the copy went, page routes and REST calls, the ajax rewrite of the six call shapes in JS files and inline scripts (A9) | unit tests, byte-exact checks for MS949 / CRLF files | done |
| Borders | `tests/fwconvert/test_chain.py`: the modules run one after another on a small project; a store's statement exists in a mapper, a rewritten script's address is served, a page link reaches a page controller, an include still finds its file, an endpoint the exposure rule removed can be traced, the same input gives the same bytes; the two border checks `ajax_targets_without_controller` and `duplicate_mappings` | 8 tests | done |
| Review | independent reviewers, five rounds: 21 reproduced defects (round one, input side 8 and output side 13), then 8, 6, 3 and 3 in the fixes of the round before (41 in all). Found by running what is generated: a POST without a body answered 500, every count returned 0, camelCase page links answered 404, two resources differing only in case made Spring refuse to start. Found by timing: regular expressions and a hand-written script scanner that took minutes to hours on hostile or minified input, in four rounds running in that one scanner; it now has a work budget per file besides the shape fixes, and round five read every loop of it and found none the budget does not charge. The three defects of round five (an exception on an absurd character reference, a named pipe read as a file, an escaped expression in an attribute) were fixed and checked by the PM with the reviewer's reproductions, not by a sixth round | every finding reproduced before the fix, the reviewers' proofs rerun after it | done |
| Whole suite | 10,914 passed (10,354 before; `tests/fwconvert`: 554 tests, 7 of them integration and run apart) | `pytest` | done |
| Not built | skeleton and poms, datasource step, carried-over classes with the annotation mapping, the gate, the pipeline, the run scope and the page's choice between the two ways, the report section, a fixture project and the real-Maven run (A11, A14, A15) | — | open |
| The PM's choices | the target line is sbmig's (JDK 21, Boot 4.1.0) and no version of the guide is written; the framework's name and company class names stay out of the repository (company values through an overlay, later the company config); everything marked *sbmig* in `docs/FW-CONVERT.md` | told to the user | open |
| To decide with the user | who chooses between the two ways (the requester on the page, or the server's configuration); whether the generated project gets the company parents and mandatory artifacts; the open decisions of `docs/FW-CONVERT.md` section 6 | — | open |
| Not checked | a real framework project (every rule comes from the guide's text, the earlier tool's source and a real project were not available here); the generated project as a whole (no pom yet, so no Maven build); Windows | — | open |

## Status — 2026-11-27, a framework project is converted during intake and then migrated like any Spring Boot project (v2.1z-cm)

The user, after the converters of v2.1z-cl: "업그레이드 말고 사내 규정은 우리 parent랑 mandatory인 boot-jar, comp-jar로
구조화 하는 로직이라 이 규정으로 가면 돼! … 구조화 후 수정 루프로 넘기면 되구! 화면에서 선택 가능하게 하도록 하면
되겠어!", then "앞부분이야 들어온 프로젝트의 루트 pom 보면 프로젝트 이름이 있잖아?! 그걸로 쓰면 될거같고" and, on a
table of class names to type into the company config, "클래스 매핑으로 적으면 … 프로젝트가 한두가지가 아닐텐데 이게
문제네?". Contract: `docs/INTERFACES.md` "v2.1z-cm"; rules: `docs/FW-CONVERT.md`; operators:
`agent-doc/15-framework-conversion.md`.

| Item | What | Verification | State |
|---|---|---|---|
| The two ways | `framework_mode`: `reduced` (unchanged) or `convert`; chosen on the upload page, server default `framework.mode`; a twin of `flow` through HTTP, the request record, the Job environment (`SBMIG_FRAMEWORK_MODE`), the Worker and the CLI (`--framework-mode`) | `tests/web/test_framework_mode.py`, `tests/loop/test_intake_convert.py` | done |
| The conversion step | intake, after the as-is snapshot: `pipeline.convert_project` generates the project, the working tree is replaced and committed (`convert: generated Spring Boot project`); the one analysis then sees a multi-module Spring Boot project and the ordinary flow follows (OpenRewrite, `restructure.boot_pom` with the company parent, mandatory artifacts and role parents, structure review, build and fix loop, remediation) | the real converter through the orchestrator (`tests/loop/test_intake_convert_real.py`) | done |
| Names without company values | package and project name from the uploaded project's root pom (groupId, artifactId); `convert.package_root` only for a project without one | tests | done |
| Kinds without a class table | a project's own activity class is judged from what it extends, then from the SQL statement its key reaches; it becomes a plain statement call with one hand-over item `[CUSTOM_ACTIVITY]` per class | tests | done |
| Skeleton and datasource | root pom on `spring-boot-starter-parent` at the target version (replaced by the company parent in the restructure), four module poms, application class, Web MVC configuration, `application.yml`; artifact names checked against the real Boot 4.1.0 BOM; the MyBatis starter's version from `convert.versions` or the repository's newest release; the password never carried over (`${SPRING_DATASOURCE_PASSWORD:}` + a hand-over item) | `tests/fwconvert/test_pipeline_maven.py` (integration): the four-module reactor builds, the WAR exists | done |
| A whole run | fixture `fixtures/projects/fw-convert-basic` (two services, three SQL files / mappers, a project-own activity class, an inline ajax call, a camelCase page link, an H2 datasource): `exit=0 build=ok`, the company parents and role parents applied by the existing restructure without hand edits, the boot module's WAR built; the WAR started by hand answered pages, static files and REST calls | `scripts/e2e.py --only fw-convert-basic`, about 30 s | done |
| Reports | the section in both renderers (Korean guide: what was made, counts, the datasource line, 「직접 확인해 주세요」 grouped by reason with one sentence each, 노출하지 않은 주소, 주소가 없는 서비스 기능); the sentence about what happened next lists only the stages that ran | `tests/report/test_framework_conversion_report.py`; the Korean report of the real run read top to bottom | done |
| Page | the choice 「<이름> 프레임워크 프로젝트 처리 방법」 on the upload card, the notice following it, the cards of a converted run | seen in a browser by the implementer and by a reviewer | done |
| Review | independent reviewers, three rounds on this increment: 15 reproduced defects (engine 10, web and reports 5), then 8 in the fixes, then 5 in the walls (a percent-encoded password key, a source line carried into a hand-over reason and so into the report, a Dubbo-style file passing as a service file, a roll back that could raise or be interrupted); the fixes of the third round were checked by the PM with that reviewer's reproductions, not by a fourth round. The serious ones: a project that is NOT on the framework was converted and lost its code (a Spring `context-service.xml` passed as a service file; now `pipeline.has_convertible` decides before anything else, by content); a DB password inside the JDBC URL reached `application.yml` in two rounds running (now: strip, then a wall that withholds any URL that could still hold a credential); a failed tree swap lost ignored files while the reason said the project was intact (now the as-is tree is moved aside and moved back, and the reason is checked against the folder); the report claimed stages that had not run | every finding reproduced before its fix, the reviewers' proofs rerun | done |
| Whole suite | 11,247 passed (10,914 before); `tests/fwconvert`: 694 tests, 8 of them integration and run apart | `pytest` | done |
| The PM's choices | the guide's module directories stay (boot / domain / service / store) with the company's parents; the guide's LLM gate is replaced by sbmig's structure review and build gate; the password placeholder; no H2 demo; of the guide's skeleton only what the generated code needs (no Gson converter, OpenAPI, method filter, interceptors, exception handler); framework names stay out of the repository | told to the user | open |
| Not built | carried-over classes with the annotation mapping (the project's own utilities and entities are not in the result; both reports say so); the other way (the framework upgraded in place) waits for its document; `convert/queue.json` is in the run folder only | — | open |
| Not checked | a real framework project; the company's parents (the generated poms rely on the role parents managing what `spring-boot-starter-parent` manages: the Boot plugin's repackage, the JSTL and Jasper versions); the company cluster and Job mode with this value; Windows | — | open |

## Status — 2026-11-29, a framework project is upgraded in place: the framework on its Spring Boot line, the project a Spring Boot application (v2.1z-cn)

The user sent the vendor's upgrade guides (seven PDFs: to the framework's first jakarta version, then to its Spring
Boot line, five module guides) and decided, after a reading and a list of unclear points: go to the Boot line
("6까지 가자"), JDK 21 is the target ("우린 21이 무조건 목표야"), the way takes the place of 「JDK 21, Jakarta만 적용」,
the company parents are not applied ("3은 업그레이드만 진행"), a JSP project stays a war ("Jsp는 war로 가야지!"), beans
a project wrote into XML stay there and are imported, and the guide tells the owners to check ("임포트 리소스는 하고
가이드에 명시해서 확인하라구 해야지뭐!"), setting keys are read from the uploaded project, only the datasource options
the guide maps move to Hikari and the rest is a check item, Redis and the EAI module keep their XML settings.
Contract: `docs/INTERFACES.md` "v2.1z-cn"; rules: `docs/FW-UPGRADE.md`; operators:
`agent-doc/16-framework-upgrade.md`.

| Item | What | Verification | State |
|---|---|---|---|
| The third way | `framework_mode: upgrade` (HTTP, request record, Job env, Worker, CLI); on the page 「프레임워크 업그레이드」 in the place of 「JDK 21, Jakarta만 적용」. Available only with `upgrade.min_version` (the first version of the framework's Spring Boot line) set: without it a server looks and answers as before | `tests/web/test_framework_mode_upgrade.py`, the page and the API compared with the code of `HEAD` | done |
| The order of a run | intake decides and gathers facts (target version from the repository, the Boot BOM); the recipes run on the tree as uploaded; the plan step `transform.framework_upgrade` then raises the framework and makes the project a Spring Boot application in place (commit `upgrade: framework on Spring Boot`); build and fix loop (`upgrade.fix_loop`, default on); the remediation chain. Raised before the recipes, sources on `javax` do not compile against the framework's jakarta line and the forked recipe run fails | `tests/loop/test_intake_upgrade.py`, `tests/plan/test_upgrade_plan.py` | done |
| What a project becomes | poms (family versions, Boot parent or BOM, versions Boot manages, web starter, JSP and JSTL artifacts, war kept); `web.xml` and the framework's dispatcher shapes to `application.properties` and a registrations class; the application context XML kept and imported; the datasource to `spring.datasource.*` only in the plain arrangement (every bean that takes it is a Spring or framework class, nothing else in the tree names it); in kept XML only the classes that no longer exist on the target line are renamed, and the library of a kept class (the old connection pool) stays on the classpath; logback; the framework's XML namespaces | `tests/fwupgrade` (unit tests, a chain test, integration tests that build and start small projects against a stand-in of the framework's Boot line, `fixtures/libs/example-fw/*/v2.0.0`) | done |
| Whole runs | fixtures `fw-upgrade-basic` and `fw-upgrade-reactor` (a jar and a war module, a `classpath*:` pattern across modules, a file imported twice, a `${…}` context location, a carried dispatcher with `mvc:annotation-driven` and an interceptor, a filter mapped by servlet name, a literal datasource password, an old-pool bean that stays): `exit=0 build=ok`, no LLM call; the wars started: pages, json and static files 200, missing addresses and `WEB-INF` 404, the interceptor and the filter on their own dispatcher's addresses only, one version of every Spring jar, the basic fixture's datasource on Hikari and the reactor's on its old pool class, the password in no file the run wrote | `scripts/e2e.py --only fw-upgrade-basic,fw-upgrade-reactor` | done |
| Reports and page | the section in both renderers, built from what the upgrade did (kind `application` or `versions`), items as reason codes with one sentence each in both languages, a notice with its reason when the way was chosen and not applied, the module table from what the run changed, the run card at every moment | `tests/report/test_framework_upgrade_report.py`, `test_upgrade_followups_ko.py`; the Korean guide of the real runs read top to bottom; the page in a browser at 1280 and 390 px | done |
| Fix loop and KB | the prompt of an applied upgrade; the framework guard also protects the import list, the upgrade's own list of XML (every definition with an id, every alias) and the removed `web.xml`; scripts learned in an applied upgrade are stored under the scope `fw-upgrade` | `tests/fix/test_upgrade_scope_prompt.py`, replayed fix scripts | done |
| Review | independent reviewers, seven rounds and a last one that only verified: 37 reproduced defects in the first, about forty in the second, about forty-five in the third and fourth, about twenty in the fifth, then two narrow rounds with 11 and 12 serious ones; the verifying round found every reproduction of rounds 5 to 7 clean and two defects in what round 7 itself had added (a project class named with the framework's prefix counted as a framework class and let the datasource move; a module whose version rose through its parent pom read "not changed"), both fixed and checked again. What they taught: (1) the first design raised the framework at intake; the first reactor run failed in the forked recipe run, so the upgrade became a plan step after the recipes; (2) a classic application allows what one Spring Boot context forbids (a bean defined twice, a file imported twice), so an application that imports XML keeps classic overriding; (3) **merging a carried dispatcher's context into the application's is not equivalent to the classic layout** (a catch-all mapping answered static files, two view resolvers, two strict placeholder configurers, advice reaching other beans); the alternative, the dispatcher as its own servlet with a child context, was measured and is no exact replacement either (the child sees Spring Boot's MVC beans through its ancestors); so the merge got a written boundary: recognised shapes are exact, a carried file is merged without a promise of equivalence, every hazard class that can be seen is named in the item with what to do, and an edit of ours is never allowed to make things worse; (4) a file the upgrade creates under a path the project's ignore rules hide was deleted by the roll-back of a later fix attempt (green build, page 404): created files are committed, and the step stops before writing when it would have to change an existing file those rules hide; (5) **an edit that is not needed is not made**: rounds 5 to 7 each stopped a classic application with one of our own edits in a kept Spring XML file (the pool class renamed with its properties while a child bean, a `getMaxActive` call, a SpEL expression or a `PropertyOverrideConfigurer` still used the old ones; a project class taken for Spring's by its simple name; a bean removed that another module's file inherits from), each condition added to an edit was broken by the next round, and every application started with the bean left alone: the pool class and `MappingJackson2JsonView` are no longer renamed (the vendor's guide renames them; the owners are told how), the two removals that remain are decided with every Spring XML file of the tree in view, a Boot-style module's properties are never edited, and what the tree builds itself (an artifact, a class) is never taken for the framework's, whatever its name; (6) **which addresses answer cannot be detected case by case**: one dispatcher on `/` serves what several dispatchers on their own patterns did not, so every converted web module gets one standing item that says so, with refinements where more is known | every finding reproduced before its fix, the reviewers' proofs rerun after it | done |
| Whole suite | 12,991 passed (11,247 before) | `pytest` | done |
| The PM's choices | the fix loop is on for this way (`upgrade.fix_loop: true`); `upgrade.min_version` is required; the upgrade runs after the recipes; classic bean overriding is kept for an application that imports XML; the code-change base stays the as-is snapshot; a carried dispatcher file is merged and its hazards are named, not solved; the stop for existing files hidden by ignore rules; the vendor guide's pool-class rename is not made and the old pool library stays; the datasource moves only in the plain arrangement; the standing item about the single dispatcher; **the reviewing was closed after round 7 with a round that only verifies the fixes** (three narrow rounds still found serious defects of the same two kinds, equivalence for arbitrary classic applications cannot be proven on a stand-in, and the next thing that tells more is a real framework project); framework and vendor names stay out of the repository (tokens `{Fw}` / `{fw}`, company values `upgrade.min_version` and `upgrade.xmlns_base`) | told to the user | open |
| To ask at the company | whether the framework's Boot-line artifacts (core and modules) are in the repository; the UI vendor's jakarta library and its coordinates; whether projects use modules the Boot line dropped; whether the Boot line (built on Spring Boot 4.1.1) may be built with 4.1.0 | the user | open |
| Not built | converting a project's XML beans to Java configuration (asked by the user, not decided); WebSocket dispatcher files to the Boot line's switch; a mechanical narrowing of a carried catch-all mapping; the replacement of the old connection pool (the report's library advisory tells the owners how) | — | open |
| Found and left as it is | the shared `web.xml` reader keeps only the last `<filter-mapping>`'s dispatcher types of a filter mapped several times (the upgrade works around it and names it; the restructure of ordinary projects still has it); comments of removed beans and of a removed `<dependencyManagement>` stay in the file; the old-pool advisory is written at analysis and still asks to rename the class in XML for a project whose only pool bean moved to `spring.datasource.*`; commons-dbcp 1.4 on JDK 21 hands out working connections (measured) but never implemented the JDBC 4.1 methods (`Connection.getSchema`, `getNetworkTimeout`, `DataSource.getParentLogger` throw `AbstractMethodError`, as before the upgrade); the run cards of the two older ways speak in the present tense after a run ended | told to the user | open |
| Not checked | the real framework (the stand-in follows the vendor's public javadoc and samples; it does not model the framework's property file, config path, licence file or the REST, receiver, cache-clear and WebSocket switches); the company repository, cluster and Job mode with this value; MSA layouts and an external servlet container; a real LLM in the fix loop of an upgraded run; Windows | — | open |

## Status — 2026-11-30, a generated root pom is not delivered when the run keeps the project's structure (v2.1z-co)

Company framework projects are often `APP` / `DB` / `STATIC` / `DEV` at the top with `APP/pom.xml` aggregating
`APP/BATCH`, `APP/EAR`, `APP/WEB` and no `pom.xml` at the root. The user saw the root pom sbmig generates for such
a tree in the result of an upgrade and asked why it is there ("굳이 루트 pom을 안쓰는 프로젝트인데 root pom을
만들라고 가이드에 적혀있어? 아니면 스프링 부트는 루트 pom을 만들어야하는거야?"). Neither: intake generates it
because Maven and sbmig's readers start at the upload root and the company layout of a full migration needs one.
Decision: "업그레이드 같은 경우는 결과물에 안넣는게 좋겠어!" Contract: `docs/INTERFACES.md` "v2.1z-co".

| Item | What | Verification | State |
|---|---|---|---|
| The rule | a root pom intake generated for a single top pom is used while the run works and removed before anything is delivered, when the plan's scope is `jdk-jakarta` (framework modes `reduced` and `upgrade`); a full migration, mode `convert`, a dry run and a tree with several top poms keep it; it also stays when a pom names it as `<parent>` or the listed module's pom is gone (journal `aggregator_kept`) | `tests/loop/test_generated_root.py` drives the real orchestrator through each case | done |
| When | at the end of the last phase step (the chained remediation runs before finalize in the graph engine) and again at the top of finalize for aborted or stopped runs; commit `finalize: generated root pom removed (<dir>)`, journal `aggregator_removed`, flag `aggregator-removed`; a failed final build does not keep the file; an exception leaves it and never fails the run. Nothing may start Maven at the root afterwards: the javax inventory is taken just before the file goes. A root whose module list was changed during the run is kept and described as delivered | the same tests; real Maven runs in both modes | done |
| What a reader sees | no root `pom.xml` in the project folder, `result.zip`, `changes.patch`, the code-diff view or the code-change summary; one hand-over line that says the project builds from its own top folder as before (Korean pattern); the report's name is the top pom's artifactId, in `errors.md` and the KB record too; the "As-is" row counts the project's own poms; the explanation of `aggregator-generated` no longer claims a merge only a full migration does | the Korean guide of the fixture's run read top to bottom | done |
| The remediation | after a removal the final-build steps carry the top pom's folder as their target, so the chained remediation builds from it and scans a source without the root pom | the chain spy of `tests/graph`, the real `chain.source_zip` and `intake.accept_zip` | done |
| The upgrade | `UpgradeOptions.generated_root`: the generated pom is read only for its `<modules>`, never edited, has no row, item or count; the project's top pom gets what a root gets and gives the application class its package | `tests/fwupgrade/test_generated_root.py`; an integration test builds the upgraded project from `APP/` with the root pom deleted and starts it | done |
| Rows and words found by the fixture's run | module rows carry `edited` beside `changed` (a module changed only through its parent pom is worded as such); the `NOT_WEB` item of an EAR module says that the WAR it packages is now a Spring Boot application on Jakarta Servlet 6 (`ear-packaging`); the reason `datasource-not-moved` is true without a datasource | `tests/report/test_framework_upgrade_report.py` | done |
| Fixture | `fixtures/projects/fw-upgrade-rootless`: `APP/pom.xml` with a batch jar, a war and an EAR, `DB` / `STATIC` / `DEV` beside it, no root pom: `exit=0 build=ok`, the result builds from `APP/` alone (jar, war, ear), the war answers its addresses, the other top folders are byte-identical | `scripts/e2e.py --only fw-upgrade-rootless` | done |
| Review | one independent reviewer after the implementers: two serious findings (the javax inventory ran Maven at the root after the file was gone and came back empty in every removed run; a generated root whose module list was changed during the run was removed anyway), two minor ones in the words, one more in the fix; all fixed and confirmed with the reviewer's own reproductions. The fixture's real run had found five more in what a reader sees (the name in `errors.md`, two counts that included the removed pom, the label of a module changed only through its parent, a reason false without a datasource) | every finding reproduced before its fix | done |
| Whole suite | 13,062 passed (12,991 before) | `pytest` | done |
| The PM's choices | the rule covers both ways that keep the structure (the user said "업그레이드 같은 경우"), only a generated root that lists ONE top pom; the report's name follows the top pom; the row fact `edited`; the EAR item | told to the user | open |
| Open: layouts the vendor's guides do not describe | the guides (seven files searched) describe one standard project and say nothing about modules, antrun copies or packaging. The user: `WEB` sometimes has no pom; some projects copy `DEV`'s content into `WEB` with antrun at build time; some list `DEV` as a module, and `DEV` may hold a `web.xml` of its own; `APP/pom.xml` may list only `WEB` or only `DEV`. Today a web module is one whose own folder holds `web.xml` under `src/main/webapp`, `WebContent` or `webapp`: an antrun project gets its versions raised only, and two modules with a `web.xml` are both made applications (a jar `DEV` would become a war). Rules need the facts of real projects (asked: the `<modules>` of `APP/pom.xml`, the antrun part and packaging of `WEB/pom.xml`, packaging and build part of `DEV/pom.xml`, where `DEV`'s `web.xml` lies) | the user | open |
| Not checked | the company cluster and Job mode; a real IVAS run after a removal; an application server with the EAR | — | open |

## Status — 2026-12-01, `build=` of the result line says what the final build did (v2.1z-cp)

A company run of a non-framework project (the agent deployed on 2026-11-27): the fix loop got the last build to
BUILD SUCCESS, the log said `build clean package: OK`, and the line said `SBMIG-RESULT … exit=2 build=FAIL
attn=rewrite-failed,tests-not-compiled,hollow-reactor`. The user: "이건 무슨 버그야". The token had mirrored
`success` on purpose since v2.1z-c ("mvn passed, the deliverable did not"); for a reader it is called `build` and
contradicted the log beside it. Contract: `docs/INTERFACES.md` "v2.1z-cp".

| Item | What | Verification | State |
|---|---|---|---|
| The token | `RunReport.build_passed` = every planned final build ran and passed, set at finalize; `result_line.report_build_ok` is the one rule for `build=` (the remediation-only flow and an aborted run keep their rules; a report without the field is computed as before); the fleet's own line uses it. `exit=`, `attn=`, `success`, the fleet's status and all counters are unchanged | `tests/loop/test_build_token.py` drives the real orchestrator into each end (hollow reactor and failed restructure with passing builds, an ordinary failed build, MSA with a failed or missing service build, an aborted run, both framework cases, the remediation-only flow, an old report); a real Maven run of the fixture `hollow-reactor`: `exit=2 build=ok … attn=tests-not-compiled,hollow-reactor` | done |
| The reports and the console | where the builds passed and the run is not a success because of `hollow-reactor` or `restructure-failed`, the head says "❌ SOURCES NOT MIGRATED (the build passed)" / "❌ RESTRUCTURE FAILED (the build passed)" (Korean in the guide), no section claims a failed build, the console summary uses the same labels; the sentence that says why a remediation was chained has a third form for "the build passed and the run is not a success" | `tests/report/test_v21zcp_build_passed_words.py` on reports of the real engine; both languages read top to bottom; no golden report changed | done |
| The page | status `build_passed` and `build_veto {flag, reason, reason_ko}`; the run card's title, the build step of the stage rail, 「지난 실행」 and the admin page's result word say that the build passed and why the run is not a success; a conversion-only run whose conversion failed with a passing build is named first (it had read 「빌드가 끝까지 가지 못했습니다」) | `tests/web/test_v21zcp_*`; a headless browser at 1280 px on run folders of the real engine, beside a server on the code before the change | done |
| Old data | a run folder without `build_passed` reads exactly as before everywhere | 61 older `report.json` files re-rendered with both versions: identical | done |
| Review | one independent reviewer: nothing serious; three minor (the chained-remediation sentence, the page's order of names against the reports', one runbook sentence), fixed | every finding reproduced | done |
| Whole suite | 13,125 passed (13,062 before) | `pytest` | done |
| What the company run showed besides the token | the project keeps its sources outside its Maven modules (a workspace folder that an antrun step copies from): the recipes failed, the restructure split a module that holds nothing, the moved module's relative antrun path pointed outside the project, and the fix loop switched the antrun step off to get a green build of modules that compile nothing. sbmig cannot migrate that layout today (`hollow-reactor` only marks it). Recommended to the user: stop such a run at analysis, as ADF projects are stopped, until rules for these layouts exist; the user will send the directory layouts | the user decides | open |
| Asked of the user | the `sbmig.log` lines `the automatic conversion failed` and `hollow reactor:` of that run; whether the WAR holds the web content | the user | open |

## Status — 2026-12-01, after the build passes, versions the parent chain manages are not written (v2.1z-cq)

The user, after running company projects on 2026-11-30: "빌드 성공 이후 각 페어런트들이랑 spring boot나 dependency
management에서 버전 관리하는 애들은 version 명시 안하도록 변경가능하지?" and "라이브러리 변경은 전부 boot 호환
안정화 버전으로 변경하도록 하자"; on when to do it: "llm이 박 버전 강제로 넣는거 생각하면 마지막 빌드 다 끝나고
돌리는게 좋을거 같긴한데"; on the versions the remediation writes on purpose: "이런 강제버전 붙는거 안좋아하는데
필요는 할거 같고" (they stay). Contract: `docs/INTERFACES.md` "v2.1z-cq".

| Item | What | Verification | State |
|---|---|---|---|
| The tidy | after the migration's last build passed (a full migration, an applied framework upgrade; not a reduced run): every explicit version that the company parents, the Spring Boot BOM or the project's own `<dependencyManagement>` manages is removed, also a newer one; own management entries that only shadow the parent chain; version properties that override the chain's. `layout.final_version_tidy: any` | `tests/restructure/test_version_tidy.py`; with real Maven `test_version_tidy_maven.py` (15 cases, each compared with `dependency:list` after the tidy) | done |
| The build decides | rows are `same`, `older`, `newer`, `unknown`; all removed, build; fails: `newer` / `unknown` put back, build; fails: `older` put back too, build; fails: everything put back, no build. A failed tidy build leaves no error entry, attempt or KB record; the verdict is that of the last build that confirmed the delivered tree | `tests/loop/test_version_tidy_step.py` (62, the real orchestrator into every state, stops, the time budget, MSA rounds) | done |
| Measured, not predicted | after the confirming build the effective versions are captured again and every removed row's "now used" version is written from what Maven says (`measured`, `corrected`) | the same tests with a planner stand-in that predicts wrongly | done |
| What is never edited | in-house artifacts, own modules, `system` scope, classifier / non-jar type, plugins, profiles, a management entry with a scope or exclusions, own management of a pom chain that imports a BOM, a dependency a plugin of the same pom names with a version: an edit the tidy cannot fully account for, or that no build of the run can confirm, is not made | the reviewer's probes as tests | done |
| When the poms cannot be put back | atomic replace and a byte check after every putting back; if it cannot be reached: state `unconfirmed`, flag `version-tidy-unconfirmed`, exit 2, first item of 「확인해 주세요」 | the real orchestrator with a read-only project folder | done |
| Reports | Korean guide: 「빌드 뒤 버전 표기 정리」 (count, table, ⚠ where a version went down) and one item per kind of kept version; English "Version tidy"; the older table of replaced versions credits the tidy | `tests/report/test_version_tidy_report.py`; the guide of the real `partial` run read against its poms | done |
| Whole runs | fixture `versions-tidy` ends `partial` by a real failed build (a class that exists only in the newer release); a company-layout project and MSA with and without a root pom end `applied`; all 55 older fixtures: nothing to tidy, no expectation changed | `scripts/e2e.py` (whole set once, the changed ones again) | done |
| Review | one independent reviewer with real Maven probes: five serious (a management entry removed with its scope and exclusions; the project's own BOM import ignored; an override property making a row false; the wrong management entry removed beside a test-jar twin; an unconfirmed tree delivered as `reverted`), four minor; the re-check found two more false rows in the fixes, which led to measuring the record instead of predicting it | every finding reproduced, fixed, re-checked with the reviewer's probes | done |
| Whole suite | 13,273 passed (13,125 before) | `pytest` | done |
| The PM's choices | three classes instead of two stages (an older pin at the end is most likely one the fix wrote on purpose); profiles and plugin versions are not tidied; classes are put back whole; the remediation's own versions stay; the one verdict change (`unconfirmed`) | told to the user | open |
| Found on the way, next | a multi-module project that does not compile on JDK 21 as uploaded loses its whole recipe run (the `runNoFork` retry cannot resolve a sibling module): reproduced, three ways around it measured with real Maven; brief `v2.1z-cr` ready. Then: Hystrix, Sleuth (`spring-cloud-sleuth-zipkin` to `spring-boot-starter-zipkin`), Springfox replaced by the fix loop too when they are still there after the recipes | the user knows | open |

## Status — 2026-12-01, the recipe run survives a project that does not build on JDK 21 as uploaded (v2.1z-cr)

The user's company run of a multi-module Spring Boot project kept Springfox, Hystrix and half of Jackson; the
log said `the automatic conversion failed: dependency_resolution: could not transfer artifact <a sibling
module>:jar:1.0-SNAPSHOT` after both tries ("RunNoFork까지 실패했어 … 모듈로 관리되는 프로젝트인데 … 못가져와서
실패"). Reproduced here in ten minutes: the forked run fails in compile, and `runNoFork` cannot resolve a
sibling module that was never built, so the WHOLE conversion is lost for every multi-module project that does
not compile on JDK 21 as uploaded. Contract: `docs/INTERFACES.md` "v2.1z-cr".

| Item | What | Verification | State |
|---|---|---|---|
| The ladder | `forked` → `tolerant` (`-Dmaven.compiler.failOnError=false` when the compiler failed) → `skipped` (the failing plugin's skip property from `knowledge/rewrite/skip_properties.yml`, at most `openrewrite.skip_retries` plugins) → `nofork` (plain, as before) → `nofork-stubs` (the reactor modules the local repository does not hold, staged in a run-private repository in front of it; Maven 3.9+). The failing plugin is read from Maven's `Failed to execute goal` line, not from the word "compile" in an error text. `openrewrite.ladder: false` = the old behaviour | `tests/rewrite/test_ladder.py`: unit tests of every decision and 10 integration tests with real Maven and the real plugin, each asserting on the files the recipes changed | done |
| Only the recipe run | no skip property, no `failOnError=false`, no private repository reaches a later Maven call; the shared local repository is never written | the review read the command line of every Maven call of three whole runs and compared repository listings before and after, also with two runs at once | done |
| The record | `RewriteResult.rung`, `tolerated`, `tried`; the journal's `rewrite` event; a success on a later rung is a full conversion (one INFO line, no flag); a failure on every rung names the last reason and `; tried: …` (Korean pattern) | `tests/loop/test_v21zcr_rewrite_ladder.py` with the real orchestrator; `tests/report/test_report_i18n.py` | done |
| Whole runs | the whole e2e: 53 fixtures unchanged; `msa-shared-lib` (the company's shape: a service that depends on a sibling library) and `enforcer-java8-werror` went from `rewrite-failed` to converted, the first with 1 LLM call where it had needed 4; new fixture `boot2-multi-nocompile` (three modules, builds on JDK 8 only): `tolerant`, 8 files, a recipe patch byte-identical to the forked run on the same tree with its one line fixed | `scripts/e2e.py` (whole set, the changed ones again after the review's fix) | done |
| A defect found beside it | `mvn.local_repo_path` and `pomless._settings_local_repo` read `/path/to/local/repo` out of the COMMENT in Maven's stock settings when the user settings named no local repository; now only a real root element counts (`mvn.settings_local_repository`) | `tests/build/test_settings_local_repository.py`, the real stock file of this machine | done |
| Review | one independent reviewer with real Maven: one serious finding (an empty stub in the private repository hid a sibling's REAL jar that the shared repository held, so recipes needing the project's own types skipped places the old code converted), three minor. Fix: the plain `runNoFork` runs first and only modules the local repository lacks are staged: the last rung never does worse than the old code | the reviewer's project as an integration test | done |
| Whole suite | 13,374 passed (13,273 before) | `pytest` | done |
| What the new fixture shows about the three libraries, after a FULL recipe run | Springfox: annotations and properties converted, but a reactor gets no springdoc dependency from the recipe (the fix loop added it); Hystrix: `@CircuitBreaker`, but no AOP starter and no `Throwable` in the fallback, so it does not act at run time; Sleuth: `spring-cloud-sleuth-zipkin` 3.1.10 stays as a management entry and there is no tracing bridge. Two report sentences are false for it (Sleuth "not replaced", a Springfox to-do about a bean that was not made) | the fixture's final tree and its Korean guide read line by line | next increment |
| Not verified | Maven older than 3.9 with real Maven; a code generator whose output is missing under tolerated errors; the company cluster | — | open |

## Status — 2026-12-01, the page for a demo: the report preview under its download buttons

The user, before a demo: framework projects are not a demo target yet, so only the existing way (JDK 21,
Jakarta) may show ("옵션 끄고 프론트에서 hidden으로 … 기존 java, jakarta로만 연결되도록! 옵션값 넣으면 되면 그걸로
내가 넣고"), and "화면에 마이그레이션 보고서 미리보기는 마이그레이션 보고서 받기, 프로젝트 받기 아래에 펼칠 수
있도록 위치 이동도 좀 부탁해!"

| Item | What | Verification | State |
|---|---|---|---|
| The framework choices | no code change: `convert.enabled: false` and `upgrade.enabled: false` in the company config hide the choice block, the start request sends no `framework_mode`, and the server refuses `convert` / `upgrade` with 400 before the body is read; the note that framework projects get JDK 21 and Jakarta only stays | a server with a framework configured and both ways off: `/api/configs`, the visible text of the upload card, the two refused requests (a 5 MB upload with `Expect: 100-continue` got no `100 Continue`) | done |
| The migration report preview | `<details id="preview">` sits right under the two download buttons (after the note about a missing ZIP), closed until opened; the remediation's preview stays under the remediation's downloads; in a remediation-only run it follows the remediation block as before; an empty note no longer leaves a double gap | `tests/web/test_page_preview_place.py`; a headless browser at 1280 and 390 px on eight states, beside the page of the commit before | done |
| Whole suite | 13,378 passed (13,374 before) | `pytest` | done |

## Status — 2026-12-02, an end-of-life library is finished, not only listed (v2.1z-cs)

The user, after company runs in which Hystrix and Sleuth only got a warning: "hystrix, sleuth는 레시피로만
판단말고 LLM에서도 변환을 시도해야 할거 같은데 … openrewrite로 반드시 성공한다는 보장이 없는거 같아서", and on
Springfox in a Spring Boot project: "같은 결인가?" (it was). The LLM had only ever been called for a build error,
and a carried-over old jar compiles. Contract: `docs/INTERFACES.md` "v2.1z-cs"; recipes: `docs/RECIPES.md`.

| Item | What | Verification | State |
|---|---|---|---|
| Recipes | six new sets planned by detected library: `springfox_ui` (the UI / Boot-integration artifacts swapped in place, so a module without one Swagger annotation keeps its documentation), `hystrix_aspectj`, `sleuth_micrometer`, `springfox_legacy`, `springfox_springdoc` (exactly one starter per module that uses Swagger types, webmvc or webflux by the module's resolved model), `starter_logging_exclusion` (the added starters keep Logback out where the module resolves a Log4j SLF4J binding) | `tests/plan/test_eol_finish_sets.py`; `tests/rewrite/test_eol_recipes_real.py` (36 tests with the real plugin on single modules, reactors and MSA shapes, each run twice) | done |
| Versions | sbmig resolves every version a composite writes before the run (tokens declared per catalog entry; `target-boot` or `repository-release` = newest stable release), the values travel with the plan step; a version that cannot be resolved leaves the library's sets out with a plan note, and the library is then not asked about either | `tests/rewrite/test_recipe_versions.py`; a repository proxy that injects pre-releases and hides artifacts; two plans in one process with the repository down, then up | done |
| What a composite never touches | a `<dependencyManagement>` entry of the old libraries and the value of a project property: both are shared by poms a per-service run cannot see. Measured: the upstream `ChangeDependencyGroupIdAndArtifactId` rewrote `${springfox.version}` in the root, and the second service's recipe run failed on `springfox-boot-starter:3.2.1`. A swap is now an edit of the one declared entry (own groupId and artifactId, no classifier, the literal resolved version) under a model precondition that holds only for poms of the run's selection | a root property read by two services, as one run and per service; a pom outside the selection stays byte-identical; tests that fail when a recipe file sets a property or touches management | done |
| The completion step | after the last build passed and before the version tidy: detectors (`sbmig/analyze/leftovers.py`, rules `knowledge/libraries/completion.yml`) → one KB case per library (scope `eol-completion`) → stale management entries without the LLM, the stored script, then at most `completion.max_llm_tries` asks; every step is followed by the planned final builds and the detectors; kept only when the build passes and the leftovers are a strict subset. A try may change and is sent only poms and `.java` / `.kt` / `.groovy`; setting files are never edited or sent | `tests/loop/test_library_completion.py`, `tests/analyze/test_leftovers.py` on the real orchestrator | done |
| Stale management entries | one rule for sbmig and for every try: an entry no pom declares is removed only when a COMPLETE dependency tree of the final builds shows that nothing resolves its artifact (every module any pom names, profile modules included, must be printed). An entry that still arrives is held (`held-management: <g:a> via <dependency>`), an entry behind an unreadable or incomplete tree is left (`unchecked-management: <g:a>`); neither is asked about, and a try that removes one is rolled back | the reviewer's projects (a pin of a transitive dependency, a module that redirects or skips the tree, a profile-only module, a replayed answer that deletes the pin) as tests and as real runs | done |
| Never a verdict, one exception | a failed completion leaves the run as it was; only a tree that cannot be put back is `unconfirmed`: flag `library-completion-unconfirmed`, `exit=2 build=FAIL`, a hand-over line with the files and the commit | the same tests | done |
| What a reader is told | every sentence about the three libraries comes from the record and the final tree (`sbmig/report/eol.py`): replaced, partly (what is left, by file), not finished, not tried and why, setting keys by name, held and unchecked management entries on lines of their own (never under "change the rest"); "applied" only when a final pom declares the replacement; a repository-resolved version is asked to be confirmed once, as a number | `tests/report/test_library_completion_report.py`; the Korean guide and the English report of real runs read line by line | done |
| Found in shared machinery | (1) a roll-back deleted files the project's ignore rules hide (`git add -f`, then `reset --hard`): now shielded and restored, a change attributed only to a try's own write window; (2) fix prompts carried credentials (pom repository URLs, values of secret-named setting keys): now masked, a try that would write the mask into the tree is rejected; (3) `sbmig kb validate` failed on the new case ids | `tests/core/test_workspace_ignored_shield.py`, `tests/loop/test_fixloop_ignored_shield.py`, `tests/fix/test_prompt_mask.py`, `tests/loop/test_prompt_credentials.py`, `tests/kb/test_cli.py` | done |
| Framework runs | plan none of the library-driven sets, also not `hystrix_resilience4j` (the commit before planned it for `upgrade`: that run ended with a version-less starter and a blocked build); no completion step; advisories stay guide-only | `tests/plan`, the four `fw-*` fixtures | done |
| Fixtures | `boot2-cloud-legacy` and `boot2-multi-nocompile` follow the decided behaviour (all advisories `replaced`; Hystrix `finished` by a recorded script that gives the fallback its `Throwable`; Sleuth `finished` by `sbmig:stale-management` without an ask; springdoc at a literal version, no `springfox.version` left); the whole e2e: 52 of 57 fixtures reach a successful final build (the other five are the intended failure scenarios) and 57 of 57 meet their expectations | `scripts/e2e.py` on the final tree | done |
| Review | two independent reviewers with real Maven and the real plugin, each resumed to verify the fixes of its own findings; nine fix rounds. Engine side: 12 findings, then 5, then 1, then none. Recipe side: 9, 5, 4, 2; the verification rounds then found one thing each in what a fix had added (a pin removed, an incomplete tree, the LLM path, a profile-only module, a swap matching by artifactId only), and the last pass (re-runs of the reproductions only) found nothing | every finding reproduced before its fix | done |
| Whole suite | 13,765 passed, 1 skipped (13,378 before) | `pytest` on the final tree | done |
| The PM's decisions that were reversed on evidence | versions: "the composite strips the version and the restructure fills it" (per-service runs could not load the poms), then "`latest.release`" (release candidates, and Boot 4.2.0 in a project without a Boot parent), then the rule above; the in-place swap first also rewrote the root's management entry, and later a root property; "with an unknown tree the LLM path stays as before" (the same silent version change); "read the tree with `-Dincludes`" (a module without a match prints nothing) | told to the user | done |
| Known, not fixed | a reactor with a shared root that is planned per service (the upstream Boot recipes change the root; plan one recipe run for a shared root); the umbrella's own over-adding of springdoc under the top-aggregator policy; Springfox inside a Maven profile; an old artifact only in an inactive profile or in `provided` scope is not swapped; a management-only exclusion dropped by the upstream Boot recipes; the structure review still sends poms unmasked; `3.0.0.SR1` counts as a pre-release | `docs/INTERFACES.md` "v2.1z-cs" section 5 | open |
| Not checked | the company repository and cluster, Job mode; a real model on the completion cases (the fixtures replay recorded answers); whether `dependency:tree` runs at the company (if not, stale management entries are reported, not removed) | — | open |
| Found beside it on the user's layout photos, not built | a project whose WAR module is `../DEV` with the Eclipse layout (`src`, `WebContent`, resources inside `src`, antrun picking one context file of several): the full migration of a made-up project of that shape ends `exit=0 build=ok` but drops the non-Java files of `src` and the JSPs from the artifacts, imports every context variant, and registers from a `web.xml` of a folder outside the build. Oracle ADF projects are not a target (the user: "Adf는 다 거절이지!"), which sbmig already enforces at analysis (`sbmig/analyze/adf.py`, flag `adf-project`; an earlier wording of this row said there was no check, which was wrong) | `out/scratch/layout-facts/` (two real runs) | open |
| Next, approved by the user | "사실뽑기부터 해서 pom.xml 파일 정합성 맞추는 작업도 진행하자": facts first from Maven on the final build, then the LLM judges. For the folder layouts the user's direction: generic first, the LLM READS the build files (it found a link a person had missed), Maven resolves the paths, one check "what the as-is build packaged is in what the result packages" | — | open |

## Status — 2026-12-02, IVAS lists a library vulnerability once per place it was found (v2.1z-cu)

The user's remediation of a four-module project ended `INCOMPLETE scan_incomplete - baseline scan incomplete:
duplicate_result, summary_mismatch` ("예전에 돌렸을때는 정상 적용됐었는데"). The remediation code had not changed
since 2026-11-22. From the run's records, photographed: 54 library rows on one page (`total` 54), 26 keys
listed twice, `summary components.total=28`: 54 − 26 = 28. Contract: `docs/INTERFACES.md` "v2.1z-cu".

| Item | What | Verification | State |
|---|---|---|---|
| The reading | the detail endpoint lists a library vulnerability once per place found, the summary counts it once; the assumption of 2026-11-11 ("`components.total` = the number of rows", relayed from the older implementation) does not hold for a project with repeats. IVAS builds the uploaded source itself: a finding's locations name jars inside `target/<name>.jar`, which sbmig's scan ZIP never holds | the three numbers of the run; `chain.source_zip` and the intake manifest leave `target/` out | done |
| The rule | library rows with the same key (`kind\|id\|identifier\|version`) are one finding with every row's locations and every row's action code (`Finding.actions`); in `exact` mode `components.total` is compared with the number of DISTINCT keys; the rows read must still equal `totalElements`; `sw` and file results keep their rules | `tests/remediations/test_ivas.py` (the photographed shape: 54 rows, 28 findings, complete) | done |
| Scope of a merged finding | out of scope only when EVERY row's code is in `remediation.ignore_actions`, decided when the stored scan is read (`ivas.is_ignored`); independent of row order | a table of row pairs and settings, both orders; `tests/remediations/test_report.py` | done |
| Review | one independent reviewer: no way found to turn an untrustworthy scan into a complete one in either mode; one real finding (the merged action was chosen with the setting of the scan's day, so a later setting could drop a row that needs action) and three small ones (an unbounded note, a NaN score winning, stale documents), all fixed and re-checked; the re-check then showed that a single stored code cannot represent rows that disagree, which led to `Finding.actions` | the reviewer's reproductions | done |
| Accepted gap | in `exact` mode a paging fault that repeats a row on two pages while the row it displaced was only another place of a vulnerability that still arrives: no vulnerability is lost, one location is | `docs/INTERFACES.md` | open |
| Tests | every test folder that uses the remediation code: 4,260 passed | `pytest tests/remediations tests/web tests/graph tests/deploy tests/build tests/docs` | done |
| Not checked | a real IVAS (the user runs the project again after updating); whether real rows of one vulnerability ever disagree on action, score or patched version; why this project had passed before (the module layout and the version declarations of the result changed in recent versions; the dropped second rows are not in the record) | — | open |

## Status — 2026-12-02, the restructure deletes only what it accounts for (v2.1z-ct, part 1 of the layout work)

The user confirmed the next work: "루트폼 없이 디렉토리 구조로 되어있는 프로젝트들 이상 없이 도는지에 대한
작업이지!?" and sent photos of real poms with the `APP` / `DEV` layout (names are company data and are in no
file). Two shapes were rebuilt with made-up names and run in the three ways (`out/scratch/layout/`, six real
runs): only ONE of six gives a result that behaves as before. Contract of this part: `docs/INTERFACES.md`
"v2.1z-ct".

| Item | What | Verification | State |
|---|---|---|---|
| The measurement | shape A (`APP/pom.xml` lists `../DEV`; `DEV` is the WAR module with the Eclipse layout `src` / `WebContent`, resources inside `src` reach the classpath only through the war plugin's `webResources`, antrun picks one context file of several): full migration builds and does not start (8 of 9 classpath resources and all 6 pages are in no artifact, both context variants imported, registrations from a folder outside the build); `reduced` is fine; `upgrade` stops before any build (a non-standard web root). Shape B (`WEB` compiles `../../DEV/src` through a custom compiler execution): all three ways fail to build, the recipes never read `DEV/src` (`hollow-reactor`) | six runs, the as-is war's entries against the result's artifacts | done |
| Data loss found by it | the merge removed a merged module's folder whole: `APP/BATCH` (a pom no aggregator lists) and its source were in neither the result tree nor `result.zip`, and the report said its main class was "kept in comp-jar". The fixture `rootless-unlisted-module` had the same deletion in its expectation | verified in the run folder; a first whole-e2e run with accounting only | done |
| The rule | a file leaves its place only when it was moved, merged into a written file, lost a `first-wins` collision (saved in the run folder, as before) or is a build / IDE by-product directly under a merged module; everything else stays byte-identical; a removal without a reason is put back with git | `tests/restructure/test_merge_keeps_files.py`, `tests/loop/test_restructure_keeps_files.py` | done |
| Kept files are outside the migrated build | ONE predicate `Workspace.is_outside_build`, persisted in `<run dir>/outside-build.json`; the file finders skip kept files, the delivery does not; the legacy-context imports, the structure review, the Maven callers, the leftover detectors and advisories, the fix loop's lookup and its edit guard follow it | `tests/review/test_review_outside_build.py`; the reviewer's five projects run again | done |
| What a reader is told | flag `files-left-in-place` (attention code), one line per top folder with the count, examples and how many the recipe run had already changed; main-class, web.xml and JSP sentences written from where the files are | `tests/report/test_report_i18n.py` | done |
| Review | one independent reviewer with real runs beside the commit before: the first version REGRESSED (a bean XML in a kept folder was imported by the generated application: build ok, start-up failed, where the commit before started) and eleven more findings, all from "a kept file is still seen by every later step"; fixed with the predicate; a second pass found four defects in what the fixes had added (one review edit to a kept file threw the review's real fix away; the verdict was not recomputed; the predicate matched the spelling, not the file; the list was cleared after a failed step on a dirty tree) and one the reviewer could only read, which a test proved real (the remediation's fix loop could edit a kept source); the last pass found nothing real, two low points under injected failures are recorded | the reviewer's projects and probes | done |
| Whole suite and e2e | 13,863 passed, 1 skipped on the final tree (13,765 before). The whole real-Maven e2e after the first fix round: 57 of 57 expectations met; one expectation changed (`rootless-unlisted-module`: the unlisted folder stays). After the second fix round no whole e2e was run (the machine was overloaded; that round only acts when files were kept): the three fixtures the change goes through, one at a time, and the reviewer's replays | `pytest -n 4`; `scripts/e2e.py` | done |
| The PM's mistakes | told the user "sbmig has no ADF check" without looking (it exists since v2.1z-d: `sbmig/analyze/adf.py`, flag `adf-project`); the first brief said "stays where it is" and did not say that later steps must not see what stays | corrected with the user the same day; the fix round | done |
| Still open of the layout work | (2) a check "what the as-is build packaged is in what the result packages" (measured: a project that does not compile still yields a complete war with `-Dmaven.compiler.failOnError=false`, so the as-is artifact can be OBSERVED); (3) carry what is missing (resources of `src`, `WebContent`, the right context variant); (4) sources outside the modules for all three ways; (5) the upgrade and a non-standard web root | — | open |

## Status — 2026-12-02, what the as-is build packaged is in what the result packages (v2.1z-cv, part 2 of the layout work)

Part 1 (v2.1z-ct) stopped the restructure from deleting files. This part makes the silent case visible: a full
migration of the company layout without a root pom ends `exit=0 build=ok` while the resources and pages that
the as-is WAR held are in no artifact of the result. The user on the method ("그랭 저방식이 맞겠다 언제 빌드
플러그인 분석 파악하고 난리부르스 치는것보다 이렇게 결과물 맞추는게 맞겠다"): compare artifacts, do not interpret
plugin settings. Nothing is carried yet. Contract: `docs/INTERFACES.md` "v2.1z-cv"; operators:
`agent-doc/18-packaging-check.md`.

| Item | What | Verification | State |
|---|---|---|---|
| The as-is side | at the end of planning the project is copied into the run folder and packaged once (tests skipped, compile errors tolerated), the artifacts are listed (`logs/asis-artifacts.json`), the copy is deleted; a project refused at analysis pays nothing | `tests/loop/test_packaging_check.py`; fixture `adf-jdev` (no as-is build) | done |
| Two more rungs for the as-is build | measured: `maven-war-plugin` 2.2 cannot load its mojo on JDK 21, so legacy projects would all end `unknown`; the failing version's pin is removed in the COPY (Maven then uses its default-binding version) or the failing plugin is skipped by the recipe ladder's table; recorded only when it helped | a real run of the fixture with the 2.2 pin: build 1 fails, build 2 passes, the record says `unpinned` | done |
| The comparison | after the last passing build; `class` by class path; every other entry by FOLLOWING THE FILE (same path, else the final file its `source` became, through the code-change view's origin map, packaged at a place of its kind; else same content, credited once); `logs/result-artifacts.json` says how each entry was found | `tests/analyze/test_packaged.py`; the fixtures below | done |
| Never a verdict | `RunReport.packaging` (`ok` / `missing` / `unknown` / `skipped`), flag `packaged-content-missing` (attention code); exit code, `build=`, result ZIP, error list and KB identical with the check off | the reviewer's on / off runs of the same project | done |
| What a reader is told | Korean guide: first item of 「확인해 주세요」, 「결과물에 빠진 파일」 (counts per kind, examples per original folder, adjustments of the as-is build); English section "Packaged content"; `unknown` one calm line with a Korean sentence per reason | `tests/report/test_packaging_report.py`; both languages rendered from real records and read | done |
| `auto` | only projects whose poms show a non-standard layout are observed (evidence in the record); a standard layout is `skipped` | fixture `pure-java`; `boot3` with `mode: always` | done |
| Fixtures | `rootless-eclipse-war` (new, the measured layout: 14 missing, as measured by hand); `servlet-nonstandard-dirs`, `rootless-unlisted-module`, `sibling-aggregator-dup`, `hollow-reactor` end `ok` | one real-Maven run each | done |
| Review | one independent reviewer with real runs: 12 reproduced findings. The serious one was the PM's own rule: a JSP that the run MOVED and whose bytes the jakarta rename CHANGED was reported missing (neither the path rule nor the sha256 rule sees it), in the first item of the guide; fixed by following the file. Also: the as-is side could use the run's whole time budget (a run that passed with the check off ended `time-budget-exhausted`) and was always `unknown` without a time limit; `unpinned` removed an unrelated pin and the record said it had helped; the archive reader trusted the entry count the archive claims; a SIGTERM left the copy; the as-is build showed as a red build row on the page. A second pass confirmed the twelve and found six narrower points in what the fixes had added (an entry that could not be read within the limits was called missing; a SIGTERM during the as-is build made the run write a "NOT BUILDING" report and a result ZIP for a build that was never tried; a path tail matched an unrelated file; three smaller ones), which led to the rule that "missing" is said only about an entry that was compared (`uncompared`, `UNKNOWN_PARTIAL`). A third pass found one low case (a result file matched by the same path was credited a second time), fixed and held by the reviewer's own test | the reviewer's reproductions before and after | done |
| The PM's mistakes | the first contract's found-rules compared names and bytes (the `legacy-config/<same name>` rule was added to patch one false alarm and made a false silence); "observe at intake" made a refused ADF project pay for a build; six reason sentences on one side of a border, two translations on the other | fix lists 1 and 2 | done |
| Whole suite | 13,978 passed, 1 skipped on the final tree (13,863 before) | `pytest -n 4` | done |
| Not checked | no whole real-Maven e2e (the machine was overloaded that day): the fixtures the change goes through, one at a time; a real project where a plugin is skipped; Windows; the company cluster; Job mode; MSA with several build targets reaching the comparison | — | open |
| Known limits | a project whose javac crashes on JDK 21 (an old Lombok) or whose packaging needs another JDK ends `unknown`; deliverables by name only; a jar of resources only is treated as third-party | — | open |
| Next of the layout work | (3) carry what the check finds missing (resources inside the source folder, the pages of a non-standard web root, `META-INF/context.xml`, the right context variant); (4) sources outside the modules for all three ways; (5) the upgrade and a non-standard web root | — | open |

## Status — 2026-12-02, classpath resources of the war plugin and declared contexts (v2.1z-cw, part 3 of the layout work)

The packaging check of the part before was run on the made-up company project with the COMPANY module layout
(`{name}-boot` / `-back` / `-front`). The morning's numbers ("8 of 9 resources and all 6 web files missing")
had been taken on the older local layout that the company does not use; on the company layout the web files
are carried by the front module and the gap is narrower: 9 of 9 classpath resources in no artifact, and the
root Spring context not loaded. Contract: `docs/INTERFACES.md` "v2.1z-cw".

| Item | What | Verification | State |
|---|---|---|---|
| The measurement on the company layout | pages 6 of 6 found, resources 0 of 9; `web.xml` names `/WEB-INF/classes/applicationContext.xml`, a file an antrun execution makes at build time, and the generated application imported only the servlet's context, without a line | one real run with the layout block of `servlet-nonstandard-dirs`; the result tree and poms read | done |
| Classpath-bound webResources | each unfiltered `<webResource>` that targets `WEB-INF/classes` becomes one `maven-resources-plugin:copy-resources` execution in the module that keeps the folder (`process-resources` for a source folder, `prepare-package` for a build-directory folder); `<build><resources>` is never written, nothing existing is moved, web content is decided as before; filtered / profile / unresolved / conflicting ones are named, not carried | `tests/restructure/test_classpath_web_resources.py`; the fixture's back jar holds the 9 resources and no `.java` | done |
| A declared context | imported only when the result is KNOWN to provide it: found after substituting a `web.xml` context-param; a file in a folder this run's copy step copies; the as-is listing names its source and every import inside resolves; a build-directory copy step selects the name; a pattern. Else not imported (as before), flag `legacy-context-not-found`, a line that claims no more than is known | the same test file; the reviewer's trees built and STARTED against the committed code | done |
| Fixtures | `company-eclipse-war` (new, the company layout): packaging `ok`, the Web variant imported as `legacy-config/applicationContext.xml`, started by hand with the root context loaded; `rootless-eclipse-war` (the older layout): the 9 resources found, 5 web files still missing; the 51 fixtures with a root pom restructure exactly as before | one real run each; the reviewer's tree comparison | done |
| Review | one independent reviewer, four passes with real Maven builds and started applications beside the committed code. Pass 1: ten findings, two REGRESSIONS (a standard WAR with a broad classes webResource lost its front module, `/index.jsp` 200 to 404; an existing `maven-resources-plugin` entry was moved and a passing build failed), a filtered webResource packaged unfiltered, false alarms of the new flag. Pass 2: the PM's fix rule "import as written" made three applications that started fail at start-up. Pass 3: an unchecked `classpath:` import and the 50-file limit counted as resolved; the common Eclipse shape not found without a listing. Pass 4: one defect, a context found on a copy root skipped that same import check; fixed and held by the reviewer's own tree, built and started by the implementer | the reviewer's trees and scripts | done |
| The PM's mistakes | the morning's measurement was on a layout the company does not use; the first contract translated webResources into `<resources>` (replaces what a parent declares, needed "already declared" reasoning) where the literal translation of what the war plugin DID, a copy at build time, needs none; "import as written" traded a silent gap for start-up failures: the rule became "only when known", and "not checked" is never "resolved" | fix lists 1 to 3 | done |
| Found on the way | with the committed code an Eclipse-layout WAR whose context is `src/spring/context-main.xml`, declared `classpath:spring/context-main.xml`, starts without that context, silently (fixed by this increment); JSTL 1.2 stays declared after a full migration, so a JSP that uses it answers 500 at run time (not in scope); five restructure follow-up sentences have no Korean form | the reviewer's table; the started fixture | open (the last two) |
| Whole suite | 14,037 passed, 1 skipped on the final tree (13,978 before) | `pytest -n 4` | done |
| Not checked | no whole real-Maven e2e (the fixtures the change goes through, one at a time); a real company project; a parent pom outside the tree that configures the resources plugin; the role parent's own `prepare-package` executions; Windows; Job mode | — | open |
| Next of the layout work | web content a pom takes from outside the module (`../../STATIC`) and `META-INF/context.xml`; sources outside the modules for all three ways; the upgrade and a non-standard web root | — | open |

## Status — 2026-12-02 night, the javax-era JSTL and the Korean hand-over lines (v2.1z-cx)

Found while starting the fixture of the part before: after a full migration a JSP that uses JSTL answers 500
(`ClassNotFoundException: javax.servlet.jsp.tagext.TagLibraryValidator`). The build is green; most company
projects are JSP projects. And the Korean guide showed English sentences between Korean ones: the hand-over
lines of the restructure had no Korean form. The user offered the night for it ("지금부터 내일 아침 8시까진
돌린다고 한다면 어디까지 적용하는게 좋을까?"). Contract: `docs/INTERFACES.md` "v2.1z-cx".

| Item | What | Verification | State |
|---|---|---|---|
| The cause | the restructure adds the Jakarta JSTL to the boot module and the as-is `javax.servlet:jstl` stays declared in the back module: both jars in the WAR, the javax one wins the TLD | `company-eclipse-war` migrated, built and started with the committed code: `/order/list.do` 500 | done |
| The rule | a javax-era JSTL declaration (one list, `knowledge/libraries/jstl.yml`, shared with the framework upgrade) is REPLACED IN THE SAME POM by the Jakarta pair, no version, the removed entry's scope, in every mode of a full migration, only when that pom's parent chain manages both versions; else left, with a line | `tests/restructure/test_javax_jstl_replaced.py`; three fixtures and the reviewer's projects built and started: 200 | done |
| Korean hand-over lines | a census of every line the restructure can write (124): 31 had a Korean form, now all; the `skipped:` reasons of the web.xml summary from one table; no form-dependent particle after a value (a guard over `sbmig/report/i18n.py`, `guide_ko.py`, `sbmig/remediations/i18n.py`, `report.py`) | `tests/report/test_restructure_lines_ko.py`, `test_report_i18n.py`; guides rendered from real records and read | done |
| Review | one independent reviewer, two passes, each project migrated with the committed code and with the change, built and STARTED. Pass 1: the first rule (remove the javax jar where SOME pom declares the Jakarta one) took a service's only JSTL in an MSA run and named another service's pom, and broke the build of a module whose Java code calls the JSTL classes; EAR and batch lines still English; particles glued to values. Pass 2 (the five again, plus new probes: `provided` scope, a parent pom's `<dependencies>`, `<optional>` and `<exclusions>`, the "managed" decision on company-style role parents, compile-time needs): nothing real left | the reviewer's projects and renders | done |
| The PM's mistakes | "remove here on evidence from there" again (the lesson of v2.1z-cw the same day): the rule became local; the ledger's first times were estimates, not clock readings; `Agent(isolation: "worktree")` made a worktree from `main`, 331 commits behind | corrected the same hour | done |
| The night's setup | a heartbeat (`CronCreate`, every 15 minutes while idle), a ledger on disk, a status script that reads the end of each agent's transcript; agents cannot write report files (the harness refuses) | no stall that night up to this commit | done |
| Whole suite | 14,060 passed, 2 failed, 1 skipped: the two failures were the parse golden of the two structure-review replays that were regenerated on purpose (`tests/fix/data/replay_parse_golden.json`: `issues` 1 to 0); corrected, that file then 90 passed (14,037 before) | `pytest -n 4` | done |
| Not checked | a real company parent chain (does it manage the Jakarta JSTL's versions? else the line "left in"); a javax-era JSTL that arrives only transitively; no whole real-Maven e2e | — | open |
| Measured the same night, no code yet | Spring Boot 4.2.0: eight fixtures identical to 4.1.0, three started (`out/scratch/night/boot42/`); Struts 1 and 2: none builds after a migration, Struts 1 has no Jakarta build (the user: "1은 거절하자 일단!"); sources outside the modules: a hand normalisation from the as-is listing gives the same WAR and a result that builds and starts | notes under `out/scratch/night/` | next increments |

## Status — 2026-12-02 night, a Struts 1 project is refused (v2.1z-cz)

| Item | What | Verification | State |
|---|---|---|---|
| The decision | the user, after the measurement (both Struts 1 projects ended `exit=2 build=FAIL`, every error blocked; Struts 1 has no Jakarta build): "1은 거절하자 일단!". Struts 2 is not refused | — | done |
| Evidence | `sbmig/analyze/struts1.py`: code (Struts 1 imports outside comments and literals, before the first type, outside `src/test/`; Struts 1 taglibs), wiring (`ActionServlet` or a project subclass in `web.xml`; any XML whose root element is `struts-config`; the files a servlet's `config` init-param names), build (Struts 1 / `spring-struts` / weblegacy < 2 dependencies, Struts 1 jar files); a project = code plus wiring or build, anything else a trace; linear scanners, no XML parser, never raises | `tests/analyze/test_struts1.py` | done |
| Where | `Orchestrator._check_struts1` at intake, before mode `convert` replaces the tree and before the effective-pom capture: a refused project costs no Maven call on the project; the stray pom copies the intake ignores are left out of the scan | `tests/loop/test_struts1_project.py` | done |
| Refusal | flag `struts1-project` (attention code), exit 3, abort reason `intake.struts1_message`, the hand-over first line with the size, journal `struts1_project`, "Struts 1 sizing" / 「Struts 1 규모」 with example files; `continue` reports and runs on; traces: `struts1-traces` + a note that says why it is a trace. With a refused build tool its sentence stays the abort reason; with an ADF project the ADF sentence is, and both are named | the fixture `struts1-webapp` on the real pipeline: `exit=3 … llm=0 attn=aborted,struts1-project`, no `effective_pom` / `analyze` / `build` event | done |
| The measured projects | `struts1-plain` and `struts1-spring` (copies): both refused at intake, 2 actions, 2 forms, 3 of 4 JSPs, 2 mappings each; `struts2-plain` to analysis: not touched | real runs | done |
| A check that did not finish | each part of the scan (java, jsp, descriptors, poms, jars) is confined, a bad path from the tree's text is skipped, configurations are counted when read; a non-project with an unfinished part gets `struts1-check-incomplete`, never "traces" | `tests/analyze/test_struts1.py` | done |
| Known limits | UTF-16 sources and configurations, CR-only line ends, an import after 64 KiB, a configuration root after 8 KiB, Kotlin / Groovy, a fully qualified name outside the class header, the community fork below 2 (its 1.5.0 RCs are on Jakarta), a `.java` file in a documentation folder (INTERFACES "v2.1z-cz") | — | open |
| Not checked | a real company Struts 1 project; the web page in Job mode with the new abort reason | — | open |
| Review and suite | one independent reviewer, three passes, every finding reproduced by a real run before it was reported: pass 1 (a renamed configuration behind a servlet subclass from a jar got through; a quadratic expression; a stray IDE copy, a commented import and test sources refused projects; false sentences; two refusals told as one), pass 2 (a long init-param value ended the scan and turned a refusal into a trace; memory grew with the configurations; `src/test/` matched an Eclipse package), pass 3 (nothing real left; one wording item, fixed and read by the PM in a rendered run). Non-Struts fixtures (`pure-java`, `adf-jdev`, `company-eclipse-war`) identical to the code before in report, flags, journal events and result ZIP in every pass | whole suite 14,135 passed, 1 skipped | done |

## Status — 2026-12-02, a module that builds from folders outside itself is normalised first (v2.1z-da, part 4 of the layout work)

The company shape `APP/WEB/pom.xml` without sources of its own, a custom compiler execution on `../../DEV/src` and
an antrun copy of DEV's pages and settings failed in all three ways. Moving the sources by the as-is listing and
making the pom standard gives the same as-is WAR, and the ordinary full migration then builds and starts. An
independent review reproduced two severe defects of the first version (an old class in the module joined the build
and the result did not start; a backup copy of a class was moved instead of the compiled source) and eight smaller
ones; all are answered below. Contract: `docs/INTERFACES.md` "v2.1z-da".

| Item | What | Verification | State |
|---|---|---|---|
| When | a full migration with an as-is listing, `normalize.mode: auto`, a module whose entries come from project files outside it; once per run, after the listing, before any step changes the tree; a stopped run gets a plan note instead | `tests/loop/test_normalize_layout.py` | done |
| The source of a class | the file under a source folder the module's original build compiles (`compiled_source_roots`); the listing names it, an undecided class refuses | real Maven: a backup copy stays, the compiled source moves, the started result serves the real code | done |
| The moves | by the listing into `src/main/java|resources|webapp`; refusals as one line (also a symlink, letter-case twins, `module-info.java`, a BOM handled) | `tests/restructure/test_normalize.py`, `test_normalize_rules.py` | done |
| The pom | what READS from outside: compiler (own settings carried to the plugin level, a conflict refuses), antrun (removed when a task reads outside; write-only executions stay), build-helper, `sourceDirectory`, `resources`, war settings; the switched-off default compile; properties only they used; empty plugin entries | unit tests; real runs v3 / v3c / v5 | done |
| The proof | two-way and by content: nothing lost, no class or file changed (classes by their bytes), nothing added; interrupts and failures put the tree back | real Maven: an extra class undone (`added`), default-compile settings from `pluginManagement` undone (`changed`), the deliverable fixture undone (`lost`) | done |
| The run of the normalised tree | report restored, analysis and planning once more, the proof's listing for the packaging comparison | journal order `layout_normalized`, `replan`, `analyze`, `plan` | done |
| What a reader is told | lines written at the end from the record and the final tree (upload folders, result folders), one line per removed execution, the section "Layout normalisation" / 「모듈 밖 폴더 정리」 uncut; second-analysis paths mapped back to the upload; the hollow-reactor line promises nothing | `tests/report/test_normalize_lines_ko.py`, `test_report_i18n.py`; no `APP/WEB/src/main` left in either rendered report of the fixture except the upload's own `web.xml` | done |
| Fixtures | `company-outside-sources` (`exit=0 build=ok`, started: the controller, the JSTL page and the static files 200); `company-outside-sources-undone`; `hollow-reactor`, `company-eclipse-war` as before | real runs | done |
| What the listing must account for | sources under a compile root the removal stops compiling must each be the source of a class entry, else refused with the build's first error (a `source` 1.6 project on JDK 21); a file the step did not touch that differs between the two builds is named as such; an added entry by its project file; antrun reads named exactly (also `antfile`, `<property file>`, `srcfile`, `classpath`, `path`); a class in a nested reactor jar decided by that jar's own module | real runs v7 (refused, result tree and ZIP equal to the committed code's), v6 (undone with the build-time sentence); `tests/restructure/test_normalize_accounting.py` | done |
| Refusals that say what is true | files the removed execution excludes are not counted; "did not compile on this JDK" only with a compile error in the as-is log (shown relative to the project, no server path; `source` / `target` advice only for a source-level error); otherwise a neutral sentence; the section lists the files left, the replaced files and the Ant files | real runs v9 (normalised, started: the pages 200), v10 (refused, neutral), v11 (refused, relative error), v12 (27 left files all in the section) | done |
| Not checked | a real company project; Windows; a module whose sources are partly inside; compiler settings in a parent pom; the framework ways | — | open |
| Review and suite | one independent reviewer, four passes, every finding reproduced by a real run (the variants built and started): pass 1 (the proof only checked that nothing was lost: an old class joined the build and the result did not start; a backup copy moved instead of the compiled source; settings dropped unseen), pass 2 (a `source` 1.6 project: nothing compiled on either side, the proof passed, the compile step was removed with the sources still outside), pass 3 (two fine projects refused with a false sentence; a server path in a refusal), pass 4 (a carried `<excludes>` applied to another module after the merge; nothing else left: that fix, which only removes behaviour, was checked by the PM with the real-Maven tests). Fixtures of other layouts (`company-eclipse-war`, `rootless-eclipse-war`, `ear-sibling-poms`, `hollow-reactor`) identical to the code before in every pass, apart from the reworded hollow-reactor sentence | whole suite 14,205 passed, 1 skipped (rebased onto v2.1z-cz) | done |

## Status — 2026-12-03, the Spring Boot version of a run is the one its parent chain manages (v2.1z-cy)

The company raised its top parent to Spring Boot 4.2.0 and holds the Spring Cloud version in that parent's
properties. The build already followed the parent; `target.spring_boot_version` (4.1.0) was still used as a fact in
four places. Contract: `docs/INTERFACES.md` "v2.1z-cy".

| Item | What | Verification | State |
|---|---|---|---|
| One answer per run | `sbmig/build/target_boot.py`: the version a role parent's own chain manages (boot parent, parent, comp parent), else the setting; computed once per run; nothing read at intake | tests with real chain facts from a private repository; an unreadable chain is read once per run (4 to 11 times before) | done |
| Its uses | the versions the library recipes write, the report's "after" value, the prompts' Boot and Framework text, the Spring Cloud train lookup | real run with the parent at 4.2.0 and the setting untouched: recipe file, boot jar, report and prompts all 4.2.0 (Framework 7.1.0) | done |
| When chain and setting differ | one plan note, journal `target_boot`, one WARNING at plan time; the plan step's title keeps naming the recipe line; another MAJOR than the recipes: note, WARNING, first hand-over line, and the recipe versions and Cloud lookup keep the setting | a parent at 3.3.13 and at 5.0.0 | done |
| The Spring Cloud train | one pass over the final poms (`Restructurer._cloud_trains`): the parent manages or imports Spring Cloud: the project's import removed; the parent defines the version property: `${name}`; neither: the table row for the run's Boot line (4.2 pairs with 2026.0.0, from Maven Central) | four real runs with the parent at 4.2.0, each result STARTED; 2026.0.0 does not start on Boot 4.1.0, the row's train does | done |
| No project property overrides the parent's train | every project definition of a name the train is read through is removed (known names and the names the chain's import is written with); a coordinate outside Spring Cloud keeps the value of its own pom as a literal; the poms are re-read before "the parent decides" is claimed; profiles are named, not edited | the override case: `spring-cloud-commons` 5.0.5 and no start before, 5.1.0 and started after; `help:effective-pom` | done |
| Identity | with a chain at the setting's version six fixtures are byte-identical to the code before (report, plan, journal event names, prompts, result ZIP) in every review pass | real Maven | done |
| Review and suite | one independent reviewer, three passes, each finding from a result that was built and STARTED: pass 1 (a Boot project with Spring Cloud did not start on 4.2.0; the title named a line no recipe migrates to; Framework 7.0.x in the prompts; a chain read and a warning at intake), pass 2 (a kept project property brought the old train back through the parent's own import), pass 3 (nothing high or medium; three narrow points, fixed and checked by the PM with the tests) | whole suite 14,253 passed, 1 skipped (rebased onto v2.1z-da) | done |
| Not checked | a real company chain; Job mode; MSA and a non-Boot Spring project with Cloud on a 4.2 chain in a real run; `upgrade` / `convert` | — | open |
| For the company | a parent that imports the Cloud BOM needs no setting; a parent that only defines the version property under a name outside `layout.bom_version_properties.spring_cloud` needs that name in the company yml | the user reads the parent pom | open |

## Status — 2026-12-03, what sbmig says about a library is what it found and did (v2.1z-db)

Four defects that the Struts measurement showed and that are not about Struts. Contract: `docs/INTERFACES.md`
"v2.1z-db".

| Item | What | Verification | State |
|---|---|---|---|
| Jakarta evidence of a pom | `knowledge/libraries/jakarta_api_floors.yml`: per API artifact the first version with `jakarta.*` classes (48 rows, each from two jars opened on Maven Central; `null` = none). Below the row a declaration is javax evidence; a version the lookup cannot resolve, and a dotted `jakarta.<api>` artifactId without a row, are no evidence: the jar scan decides | thirteen real libraries, the code before beside the change: every changed answer was a false "Jakarta build" before (cxf 3.5.5 3.6.13 to 4.2.4, hibernate-validator 6.2.6 to 7.0.7, jersey 2.48 to 3.1.12, primefaces 10.0.30 to 16.0.4; jars opened); none lost true evidence; the pre-try fixture as before | done |
| A library's version sentence | `sbmig/report/libversion.py`, from the report's versions table: kept, changed (from, to, by what), managed (the explicit version removed, the parent or a BOM decides), mixed (by module: `VersionChange.elsewhere`), gone; a BOM a final pom imports counts as a declared replacement | real runs: the pre-try case (2.5.33 to 7.5.1, "the final build did not pass"), two libraries whose version went to the BOM, the `spring-cloud-bom` item | done |
| "The build passed" | every such sentence reads `result_line.report_build_ok` and has a wording for the failed case (the major-upgrade item and section, two flag texts, the Ant jars sentence, the JSP javax line) | a passing, a failed, a hollow-reactor, a framework and an aborted run rendered in both languages | done |
| Advisory texts | 34 entries: no sentence calls a version the newest from memory; "the last release is X, none since" only as a dated fact read from Maven Central's metadata; Korean without a particle after a value | `sbmig advisories check`; a guide with eight of them read top to bottom | done |
| The descriptor's version | the registration line and the generated class name the as-is `web.xml` version, or none | `servlet-javax-grid` (5.0 to 3.1), `company-eclipse-war` (no version) | done |
| Review and suite | one independent reviewer, two passes: pass 1 (a version that went to the BOM still "kept"; the Cloud item still false; only the first of several rows; the advisories' Korean), pass 2 (Jersey 2.x still "Jakarta" through a dotted artifactId without a row: the rule now covers the whole shape; three small points); the last fixes checked by the PM with four lookups | whole suite 14,306 passed, 1 skipped (rebased onto v2.1z-cy) | done |
| Not changed, the user's to decide | the zero-LLM pre-try raises `struts2-core` to 7.x, whose package rename leaves compile errors nobody fixes; recommended versions in `replacement_version` will age | — | open |

## Status — 2026-12-03, the vulnerability scan waits longer for a large project

A company run of a 900 MB project: the IVAS upload was answered and the analysis was still running after 30
minutes (IVAS unpacks and builds the source itself). The user: defaults in `config/default.yml`, to be adjusted
later ("기본값으로 이렇게 쓰고 나중에 필요하면 수정"), not a ConfigMap line.

| Item | What | Verification | State |
|---|---|---|---|
| `remediation.ivas_analysis_timeout_minutes` | 30 to 120 (past it the scan is incomplete, which is final) | `tests/remediations`, `tests/core`, `tests/deploy`, `tests/docs` | done |
| `remediation.chain_budget_minutes` | 90 to 150: the chained remediation's time in one build pod; past it `STOPPED` `chain_budget`, and a resume in a new pod goes on polling the SAME analysis. With the Job's 240-minute deadline this leaves 90 minutes for the migration | the same | done |
| Not measured | how long IVAS needs for a project of that size; whether the Job deadline is met when a long migration is followed by two long analyses (then the pod ends by the deadline, the migration's report stays, the remediation is resumed) | the company cluster | open |

## Status — 2026-12-03, a bundled jar with a hand-made file name is found in the repository by its name (v2.1z-de)

The user, from the company's projects: jars in `WEB-INF/lib` are often renamed by hand (a name, a dot or an
underscore, a version, extra words), and proposed to cut the file name and look the artifact up by its name;
a wrongly named jar that cannot be found needs no rescue. Until now a jar no pom declares got coordinates
from its own `pom.properties`, the name table or a sha1 search; there was no search by name.
Contract `docs/INTERFACES.md` "v2.1z-de".

| Item | What | Verification | State |
|---|---|---|---|
| File-name splitter | A name with a version today keeps today's answer byte for byte; only a name without one is also cut at a `.` (optionally `v`) followed by a digit (`AcmeFilter.1.8.object.info.jar`: `AcmeFilter`, `1.8`; `commons-lang3.3.12.0.jar`: `commons-lang3`, `3.12.0`); a `jdk<n>` segment is no boundary | committed splitter beside the new one: 3,658 jar names of a local Maven repository and 44,117 generated names, 0 changed where today finds a version; `tests/analyze/jar_name_splits.json` | done |
| Search by name (last step) | Taken only when exactly one `groupId:artifactId` has that name (both spellings asked) and that version, and the repository's jar has the SAME CONTENT both ways, the manifest's bytes included (not compared: directory entries, `META-INF/INDEX.LIST`, `META-INF/maven/**`, signature files directly in `META-INF/`). Taken = a plain dependency with the real coordinates; not taken = as before, and when something was found the jar's hand-over line says why | real runs against Maven Central: a re-zipped renamed jar taken; one class replaced, a manifest attribute removed, 27 groups with the name: not taken; reviewer's probes | done |
| `intake.jar_name_lookup: auto \| on \| off` | Default `auto`: no name search on the public Maven Central (a project's jar names can be in-house or vendor product names); a repository manager the operator configured is searched | request counts per setting and repository kind; `auto` on Central is byte-identical to the code before on four fixture trees and on `webapp-bundled-jar` (report, flags, journal, result ZIP) | done |
| Name table | A dotted name hits the table only when nothing but version words follows the version (`log4j.1.2.17.patched.jar` stays unknown, as `log4j-1.2.17-patched.jar` always did) | reviewer's probe, a real run with `commons-io.2.4.fixed.jar` (stays `system`) | done |
| Coordinates from outside | A groupId, artifactId or version that is not made of coordinate characters is not used, from the name search, a jar's own `pom.properties` and the sha1 answer alike | hostile values through the real planner path; 2,121 real `pom.properties` and 5,693 real coordinates all pass | done |
| Repository URLs in logs | No log line, note or record of the repository lookup holds a URL's user info (`sbmig/core/urls.py`: the text up to the last `@` of the authority is cut, nothing else changes) | the real fetch with a password in the URL; committed module beside the new one: identical records for URLs without user info | done |
| Not measured | A real Nexus 3: whether its `name` search is exact and ignores case, whether it honours `version`, its page size (the client filters by name and version again, and an answer cut by the page limit counts as "several") | the company cluster | open |
| Known limits | On Maven Central a common name is rarely unique (27 groups publish `commons-io`); a jar repacked by a tool that rewrites the manifest is not taken; an Ant project gets no reason sentence; a hand-made dotted name can be read wrongly (`Tomcat8.5`), which only shapes placeholder coordinates | `docs/INTERFACES.md` "v2.1z-de" | recorded |

## Status — 2026-12-03, the project as uploaded is built with the JDK it was written for (v2.1z-dc)

The JDK 21 compiler does not compile source 6 or 7 ("Source option 6 is no longer supported. Use 8 or
later."), so the two steps that build the project AS UPLOADED (the packaging check's listing, v2.1z-cv, and
the proof of the layout normalisation, v2.1z-da) compiled nothing for such projects: no class took part in
the comparison, and the project was not normalised. The user: a JDK 8 can be put into the image ("JDK 8을
넣는건 될텐데"). Contract `docs/INTERFACES.md` "v2.1z-dc", operators `agent-doc/18-packaging-check.md`.

| Item | What | Verification | State |
|---|---|---|---|
| `build.asis_java_home` (default null) | A JDK used ONLY to build the project as uploaded; every other Maven call stays on the migration's JDK. With the setting null every output is as before | a recording `mvn` wrapper on four runs: JDK 8 only for the preflight `mvn -v` and the as-is `package`; seven fixtures identical with null, each review pass | done |
| When the JDK's build is taken | Only when it compiled: no module with Java sources whose own output folder holds no class file, and no compile error anywhere in the build log (read whole, as a stream). Otherwise the copy is made again and the builds on the migration's JDK follow; a WARNING and one line in the English report say so | a 7 MB log with a late error, a `-Werror` build, a 500 MB log in 1.9 s; a Java 6 WAR with JDK 8: class 6/6 compared | done |
| A check that compared nothing is never `ok` | (existed before) An empty listing is `unknown`; a build that did not compile: the classes are not compared and both reports say so (both JDKs named when both failed, the first error of the as-is JDK); classes that the build compiled but packaged elsewhere (an attached jar) have a sentence of their own | `java6-legacy` and a Java 6 WAR with the setting null; a WAR with `packagingExcludes` and `attachClasses` | done |
| Words | A requester's guide names no setting; the hint is in the English report and RUNBOOK; a failed proof build is told in a fixed sentence (plugin and goal, capped), never Maven's line or a server path; both JDK majors are read from the run | rendered reports of every case, both languages | done |
| Image and manifests | Corretto 8 at `/opt/java8` (version and SHA-256 per architecture as build arguments), `SBMIG_BUILD__ASIS_JAVA_HOME=/opt/java8` in 40, 80 and 81 (all three or none: the env pins) | image built on the Mac, `javac 1.8.0_514` there, a real `package` of a Java 6 project inside the container; `tests/deploy` | done |
| For the company | The mirror needs `java-1.8.0-amazon-corretto-jdk_8.514.01-1_amd64.deb` under `8.514.01.1/`; rebuild the image, re-apply 40 | the company cluster | open |
| Not checked | An amd64 image, Windows, Job mode in a cluster; `maven.main.skip`, AspectJ or Groovy compilers that write elsewhere; the image after the last code changes (the Dockerfile did not change) | | open |
| Known limits | A source level set only on a compiler execution or in a profile is not seen (the JDK is tried first and the usual builds follow); one module's compile error stops the class comparison for every module; a module whose jar is only inside an EAR has its classes not compared, as before | `docs/INTERFACES.md` "v2.1z-dc" | recorded |

## Status — 2026-12-03, the library behind a `web.xml` registration is found, and the result serves its pages (v2.1z-dd)

A company run of a servlet project ended `attn=blocked:external_javax_api`, and the user saw the SiteMesh
filter commented out as a "javax-only library" although SiteMesh 2.6.0 is a Jakarta build ("엥 sitemesh
2.6.0버전 있는데!"). Reproduced: the compile error stands at sbmig's own generated line
(`new FilterRegistrationBean<>(new …PageFilter())`: `cannot access javax.servlet.Filter`) and names no
library, so the Jakarta lookup and the zero-LLM pre-try never ran. Starting the fixed result then showed
three more defects, each a green build that did not serve its pages. Contract `docs/INTERFACES.md`
"v2.1z-dd", operators `agent-doc/19-web-registrations-and-jsp.md`, fixture `servlet-sitemesh`.

| Item | What | Verification | State |
|---|---|---|---|
| The library of a class on the error line | `sbmig/build/class_provider.py`: declared dependencies' jars, the bundled-jar inventory, then ONE classpath resolution per run whatever its outcome; the owner is the class whose class file (or a superclass in the same jar) refers to the missing `javax` package; only `java.`, `javax.`, `jakarta.` are skipped by name | SiteMesh 2.4.2 to 2.6.0 and URL-rewrite 4.0.3 to 5.1.3 without an LLM call; Jersey 1's servlet ends blocked with the right artifact; corrupt jars skipped | done |
| No Jakarta build | The prompt and the comment say what is known ("no jakarta build of `g:a` found in the repositories sbmig asked"), never "javax-only" | a stand-in library `fixtures/libs/trace-filter`; rendered reports | done |
| A registration that is not in the result is never silent | The generator's record of registrations is compared with the live code of the final class, per bean method (deleted, commented, `return null`, `setEnabled(false)`); "could not be confirmed" when the code does not let sbmig decide; flag `webxml-registration-disabled` (attention) | a replayed answer that deletes the bean; 23 shapes through the real end-of-run step; seven fixtures without a false flag | done |
| Library files under `WEB-INF` | An XML that is no Spring bean file and not `web.xml` is also copied to its web path; a top folder under `WEB-INF` that such a file names keeps its web paths, and ONE function decides that for files, the view prefix and the generated registrations | decorator under `/WEB-INF/decorators/` and among the views (`defaultdir="/WEB-INF/views"`): started, 200, decorated; no copied file can be fetched (404) | done |
| A changed library that `web.xml` registers | One hand-over line: the registration, the library from and to, check its configuration and pages | the fixture's line (2.4.2 to 2.6.0); SiteMesh 3.0.1 to 3.3.0 | done |
| Tomcat 11 finishes the response after a forward | `StandardContext.suspendWrappedResponseAfterForward` is initialised to true in `tomcat-embed-core` 11.0.27 and 11.0.22, to false in 10.1.42, not at all in 9.0.83 (read from the jars): a filter that writes after the chain (a page decorator) sends `200` with an empty body after a Spring MVC forward. When `web.xml` registers a filter, the embedded server is Tomcat and the target Boot major is 4: a generated class of its own (`KeepResponseOpenAfterForward`, conditional on the Boot Tomcat class by NAME) and, for a WAR, `META-INF/context.xml` with the same attribute | the same WAR started with `java -jar` and on an external Tomcat 11.0.22: started, 200, decorated; without the bean: `Content-Length: 0`; with the bean in the shared class the external Tomcat did not start | done |
| Not covered | The framework upgrade writes its registration class by its own template and gets no safeguard (follow-up); a filter that reaches a result without `web.xml` (a Boot project's own bean); a JAX-WS listener whose library the recipe raises with scope `provided` ends blocked (as before); a Host with `deployXML="false"`; the LLM removing the `context.xml` | `docs/INTERFACES.md` "v2.1z-dd" | open |

## Status — 2026-12-03, a remediation-only run builds with the JDK the project was written for (v2.1z-df)

The user ran the flow "vulnerability remediation only" on a Java 8 project: `FAILED baseline_build_failed`,
`java.lang.IllegalAccessError: class lombok.javac.apt.LombokProcessor … cannot access class
com.sun.tools.javac.processing.JavacProcessingEnvironment` ("원본 프로젝트를 취약점 조치만 하니까 이렇게
실패나오네!", "Java 8버전 프로젝트다!"). The full flow on the same project had succeeded, because the migration
raises Lombok; the remediation-only flow keeps the project as uploaded and built it on the server's JDK 21.
Contract `docs/INTERFACES.md` "v2.1z-df", operators `agent-doc/18-packaging-check.md`.

| Item | What | Evidence | State |
|---|---|---|---|
| One JDK per remediation-only run | `sbmig/remediations/jdk.py` chooses once at the start: the JDK of `build.asis_java_home` (v2.1z-dc) when it is usable and wanted for the project's Java level, else the server's; the choice is stored in the remediation's state and EVERY Maven call of the run uses it (baseline, tree queries, candidate, fix loop, confirmation). The chained remediation after a migration never chooses | real Maven, Java 8 project with Lombok 1.18.12: setting null = `baseline_build_failed` with the IllegalAccessError; setting = JDK 8 = SUCCEEDED, every call on 1.8.0_362; chained on `boot3` = every call on 21.0.1; with the setting null and for the chained flow every output identical to the code before | done |
| A second attempt, only after a verdict | A baseline that ENDED and failed on the as-is JDK is tried once on the server's JDK (a log of its own, `baseline/build-jdk<N>.log`; the first attempt's log is never written again). A build that did not end (a timeout) is no reason to change the JDK. Each attempt is recorded as what it was (ended or not, its first error) | fallback: 8 fails, 21 passes, SUCCEEDED, every later call on 21; as-is timeout: one build, 「JDK(버전 8)로 한 조치 전 빌드가 제한 시간 N분 안에 끝나지 않았습니다.」; the server attempt timing out: "failed on Java 8, and the build on Java 21 did not finish within N minutes" | done |
| Resume | The stored JDK is used; a stored JDK that is gone ends `not_ready` without a Maven call (never a silent change of JDK between baseline and candidate); the kind of run is in the remediation's own state (`flow`), because the run's `report.json` is written only at the end of a run | a new process resumed with the stored JDK; the folder renamed: `not_ready`, the wrapper recorded no call; a killed run resumed without `report.json` keeps its scope | done |
| The fix loop of a remediation-only run | It had told the model "A Maven project is being migrated automatically to JDK 21, Spring Boot 4.1.0", "Target stack: `jakarta.*`", with the JDK 21 note. Now a scope of its own: the project stays as uploaded, only the listed library versions were raised, port the calling code; the prompt offers only what this loop's guard accepts (`replace` / `write` of existing files; no pom, no new file, no `<verify>`, no knowledge base). The full, reduced and upgrade prompts are pinned by hash | real Maven, JDK 8 project, Guava 20.0 raised to 32.1.3-jre: the answer in the prompt's format applied, rebuilt on JDK 8, SUCCEEDED, the fixed file in the change set and the report; the other scopes' real requests byte-identical | done |
| What a reader is told | Korean: 「이 프로젝트는 작성된 Java 버전에 맞춰 JDK(버전 8)로 빌드했습니다.」, with its own sentences for "no Java version in the pom", the fallback, both attempts, a JDK that is gone. The first error is a real error line (a javac position, the goal line, an unresolvable dependency's coordinate). No setting name and no server path in the reports, the guide, the status or the served report file: the known folders of the server are masked whatever the path looks like (a Windows path with forward slashes, a `file:` address, a name with a space) | every served file of five cases searched for the JDK folder and the setting; the masking on crafted lines and on a real run | done |
| Not covered | The standalone upload (`POST /api/remediations`, in-process only, not used by the page) chooses no JDK and keeps the migration's prompt; an image rollback while such a run waits (the older code does not know the stored JDK: let such runs finish first); a state written before `flow` existed and resumed without a report; the run's log and journal name the JDK folder and the setting | `docs/INTERFACES.md` "v2.1z-df" known limits | open |

## Status — 2026-12-03, the JSPs under `WEB-INF` stay where the project's own code looks for them (v2.1z-dg)

A company project built (`exit=0 build=ok`), started, served `/index.html`, and every page link answered 404:
a servlet of the WAR reads its pages by a path it holds as a string (`"/WEB-INF/<folder>" + path`), and the
restructure had moved the JSPs to `WEB-INF/jsp/<folder>/…` (the company layout). Nobody rewrites such a
string. Contract `docs/INTERFACES.md` "v2.1z-dg", operators `agent-doc/19-web-registrations-and-jsp.md`,
fixture `servlet-forward-pages`.

| Item | What | Evidence | State |
|---|---|---|---|
| All or nothing per front module | One decision: either every JSP under `WEB-INF` outside `WEB-INF/jsp` is relocated as before, or NONE is. "None" as soon as there is one reason. Every consumer asks the one decision function (the file plan, the JSP web path, the view prefix in properties and in the legacy XML copies, `jsp-file` servlets, error pages), so a prefix and the JSPs it resolves cannot be split | the first version kept only the named folder: in a two-folder Spring MVC project four requests that answered 200 on the code before answered 404 or 500 (a prefix `/WEB-INF/` still rewritten; relative includes across a kept and a moved folder); with the rule all six answer 200, started | done |
| The reasons | A copied library configuration file names a `WEB-INF` path (the v2.1z-dd rule, which kept one folder: it now keeps everything too); a Java string literal, an absolute path in a JSP or tag file, or a `web.xml` param-value points into a top folder that would move or at a JSP file directly under `WEB-INF`; a Java literal ends at `WEB-INF/` (a path built at run time). Not a reason: `WEB-INF/jsp`, `classes`, `lib`, a prefix sbmig itself rewrites, test sources | started on both sides: a literal without a trailing slash, a constant, a read with `getResourceAsStream`, a file literal, a split constant, a Java `@Configuration` view resolver (404 before, 200 now), a non-standard source root, a source folder set in the parent pom, sources moved by the normalisation, two WARs merged | done |
| What is read | Every `.java` file of the upload outside Maven's test sources, the JSP and tag files of the web roots, `web.xml`; one forward pass each, bounded (file size, file count, total), never raises; nothing is read when no JSP would move | 2 MiB of quotes 0.11 s, 50,001 files 3.2 s with "incomplete"; the Struts 1 check that shares the Java scanner unchanged | done |
| What the reader is told | One hand-over line and one note per front module: the JSPs (count) keep the web paths they had and were not moved, each reason once with at most three upload paths | rendered English and Korean from real runs | done |
| Without a reason | Everything moves as before | real Maven on both sides for four fixtures: trees, reports and guides identical | done |
| Not covered | A value in a `.properties` file or another project file that code reads; Kotlin and Groovy sources; a text in an exception or a log message and a `.java` file the build does not compile also count (their only effect: the JSPs keep their place); a module that lists the SAME directory in two `webResources` entries inside the module is read with the first entry only (older gap: the JSPs then land at the web root); a non-Boot project's own `application.properties` view prefix is not rewritten when its JSPs move (older) | `docs/INTERFACES.md` "v2.1z-dg" known limits | open |

## Status — 2026-12-03, a project servlet mapped to `*.jsp` answers under the embedded Tomcat (v2.1z-dh)

Measured while reviewing v2.1z-dg, with the company project's exact shape (a `web.xml` that maps ONE servlet to
`*.jsp`): the generated registration `new ServletRegistrationBean<>(new <Servlet>(), "*.jsp")` registers
nothing under `java -jar`. Spring Boot's embedded Tomcat adds its own `jsp` servlet for `*.jsp` / `*.jspx`
first and that wrapper is not overridable; Tomcat's `addMapping` returns the pattern as a conflict and maps
nothing; Spring Boot drops the returned set. No warning; the start log even prints the mapping. On a plain
Tomcat the container's mapping comes from the global `web.xml` and is overridable, so the as-is application
works. The user decided to fix it: the company moves to executable WARs on the embedded Tomcat ("실행가능한
war로 가서 내장톰캣을 주로 쓰게"). Contract `docs/INTERFACES.md` "v2.1z-dh", operators
`agent-doc/19-web-registrations-and-jsp.md`, fixture `servlet-jsp-mapping`.

| Item | What | Evidence | State |
|---|---|---|---|
| The generated class | When the result registers a project servlet for `*.jsp` or `*.jspx` (Spring Boot 4, embedded Tomcat): `JspServletMappingForProject` in the boot module, a `TomcatContextCustomizer` that marks the context's `jsp` wrapper overridable; conditional on the Boot Tomcat class by NAME (an external Tomcat starts as before); the container's JSP servlet stays registered | started three times: `/home.jsp` 200 from the project's servlet, its own 404 for a missing page, `/` and `/index.html` 200; the code before: 404; with `server.servlet.jsp.registered=false` it starts without an exception; side by side with `KeepResponseOpenAfterForward` both work | done |
| The bean's name | The bean method's name differs from the class's own bean name: with the same name the result does not start (`BeanDefinitionOverrideException`) | found by the reviewer's hand-made trial; a test asserts it | done |
| What the reader is told | One line and one note: `web.xml` maps the servlet to the pattern, the embedded Tomcat would silently ignore it, sbmig added the class; from now on the embedded JSP engine compiles no page reached through that pattern, forwards included, as on the as-is server. Without the class (another server, Spring Boot 3, the name taken): the line says the mapping is ignored under `java -jar` and what to do | rendered English and Korean, singular and plural | done |
| The whole real shape | One project with three `webResources` entries from two folders outside the module, one servlet on `*.jsp` that reads `"/WEB-INF/pages" + path`, a welcome file `index.html`, css at the WAR root and under `static/` | started on both sides: the page 404 before, 200 now; `/`, `/index.html`, both css and the js 200 on BOTH sides | done |
| Not covered | A `@WebServlet("*.jsp")` (no annotation reader); Jetty and Undertow; the framework flows' own registration classes; an external Tomcat was not run (read from Tomcat's code); the user's two other symptoms on the real project (`/` does not open, css does not load) were NOT reproduced by this shape | `docs/INTERFACES.md` "v2.1z-dh" known limits | open |

## Status — 2026-12-08, the framework upgrade flow gets the two Tomcat safeguards, and a generated safeguard is checked by its bytes (v2.1z-di)

The ordinary migration got two generated classes on 2026-12-03 (v2.1z-dd, v2.1z-dh); the framework upgrade
flow writes its registration class from a template of its own and got neither. The user, after the demo:
"이거 작업 시작하자!!". Contract `docs/INTERFACES.md` "v2.1z-di", rules `docs/FW-UPGRADE.md`, operators
`agent-doc/19-web-registrations-and-jsp.md`, fixture `fw-upgrade-decorated`.

| Item | What | Evidence | State |
|---|---|---|---|
| One implementation for both flows | `sbmig/restructure/tomcat_safeguards.py` holds the decisions, the class sources, the `context.xml` text and the lines; the restructure and the upgrade both call it | the ordinary flow on real Maven for five fixtures: result trees (the generated classes with their date line) and reports byte-identical to the code before | done |
| The upgrade writes them | Under the ordinary flow's conditions (the registration class registers a filter from `web.xml`, Tomcat, Spring Boot 4; a project servlet on `*.jsp` / `*.jspx`): the classes beside the upgrade's registration class, `META-INF/context.xml` only in a web root the build packages; the reader is told through the upgrade's own items | an upgraded project started with `java -jar`: the code before `200` with `Content-Length: 0` and a `404`; now the decorated page and the project servlet's answer, three starts; an upgrade without such a filter or servlet byte-identical; the three older upgrade fixtures differ only by the additions | done |
| "Another server" | Only a declared Jetty or Undertow counts. The clause "the Tomcat starter is excluded" is gone from the shared rule: the upgrade adds the starter itself, and the ordinary flow had the same empty page for such a project | started on both sides: an excluded starter, upgrade and ordinary (WAR and jar layout): empty page before, served now | done |
| A generated safeguard is the run's, not a fix's | When a safeguard file is written both flows record a digest of its bytes; at the end of the run a file that is not byte-identical is said (its own line or item in both languages, flag `tomcat-safeguard-changed`, the "in place" sentence withdrawn; the build verdict unchanged). In an upgrade run the fix loop's guard rolls back ANY attempt that changes such a file | the reviewer's 17 ways to switch a safeguard off: 16 rolled back (the 17th edits the application class: a written limit); two real runs of "emptied, not deleted": rolled back, the page served; seven clean runs in both flows without the flag; with the guard switched off for a test the end-of-run check says it in both flows | done |
| Not covered | A web module that gets Jetty only through a sibling module still gets the class (harmless); a fix that changes the generated application class so that the safeguard is not scanned; an external Tomcat 11 was not run; the convention conversion flow reads no `web.xml` at all: a filter of the source project is in no result of that flow and the reader is not told (measured; the user decides) | `docs/INTERFACES.md` "v2.1z-di" known limits | open |

## Status — 2026-12-08, a framework project is upgraded by default, and the upload card asks first (v2.1z-dj)

The user after the demo: the framework migration is to run by itself; on the upload card, under 진행 방식 and
the project name, a 예 / 아니오 question whether this is a framework project; only with 예 the picker of the
way appears; "선택 안하고 그냥 접수하면 default 동작으로는 프레임워크 업그레이드로 돌면 되고". Contract
`docs/INTERFACES.md` "v2.1z-dj".

| Item | What | Evidence | State |
|---|---|---|---|
| The default way | `framework.mode` defaults to `upgrade` (it was `reduced`). The fallback is untouched: on a server where the upgrade way is not available, nothing chosen is read as `reduced` | a reduced fixture on real Maven identical to the code before (only a journal field and one log line differ); `fw-upgrade-basic` without a mode is upgraded; an explicit `framework.mode` in a company configuration still wins | done |
| The upload card | Order: 진행 방식, the project name, the question 「<이름> 프레임워크 프로젝트인가요?」 with 예 / 아니요 (none checked at load), then the picker only after 예. 아니요 or no answer sends no `framework_mode`: the server finds out by itself and uses its default; a line under the question says which way that is; the notice at the top speaks conditionally until 예 | a real browser: every state and what would be sent in each, keyboard only, a phone's width, reload and back, servers that offer no choice / no name / another default | done |
| 예 alone | The picker always holds the server's default and pre-selects it (on a server whose default is `reduced` with the upgrade available, 예 alone had sent `upgrade`) | a browser on such a server: 「JDK 21, Jakarta만 적용」 shown and checked | done |
| For the operator | A company configuration that switched the upgrade or the conversion off for the demo switches them on again; a hand-edited `hidden` on the picker is not needed any more | `docs/RUNBOOK.md`, `deploy/README.md` | done |
| Not covered | A value by which a requester says "treat this as NOT a framework project although the artifact is found" (아니요 does not do that); the answer is not remembered | `docs/INTERFACES.md` "v2.1z-dj" | open |


## Status — 2026-12-08, the remediation: the newest release without a patched version, one lookup over every repository, a report by library (v2.1z-dk)

The user after the demo: "IVAS에 패치 버전 정보 없으면, nexus에서 최신 버전 적용 하도록", "적용해야 할 버전중에 제일
높은버전으로", "저장소에 있는데 저장소에 없다고 표시되는 버그가 있는거 같은데", "취약점 구분도 라이브버리 기준으로만
표시하자. 보는 나도 햇갈려", "필요한 버전 보다 높고 패치 버전이상. 이런게 뭘 말하는지 모르겠어". Contract
`docs/INTERFACES.md` "v2.1z-dk", operators `agent-doc/20-remediation-versions.md`.

| Item | What | Evidence | State |
|---|---|---|---|
| "Not in the repository" although it is there | The lookup took the version list of the FIRST repository of the set that answered (a stale list, a second repository, an unreadable remote all read as "not there"). Now the lists of every APPROVED repository are joined, a version a list lacks is asked for by its pom before it is called missing, and an unreadable repository is said to be unreadable | the three ways reproduced on local HTTP repositories with the code before, fixed after; a hanging repository: 60 libraries in 4.1 s (361 s before bounding the check) | done |
| No patched version from the scanner | `remediation.policy.no_hint_target: same_major | latest | off` (default `same_major`): the newest release of the line in use that an approved repository holds, of the same flavour (`-jre` stays `-jre`), never a pre-release; risk `no_hint`, marked in the report; never changes a property other artifacts share | real Maven with a fake scanner | done |
| A guess that breaks the build | The no-hint versions of the round are put back and the candidate is built once more BEFORE the fix loop and without the LLM; the round goes on with what the scanner did name | the reviewer's project: before, the whole round was lost with a 9.1 fix in it; now the fix is delivered, `INCOMPLETE`, no LLM call; chained flow; a kill inside the step, then a resume | done |
| Several findings on one library | The highest version among the hints; when no repository version meets all of them, the one that meets the most (then the lowest), marked `partial` with what is not covered | the reviewer's tables | done |
| The report counts libraries | One partition (`sbmig/remediations/libcount.py`) for the summary, the one section a library stands in, the headings, the head sentence, the migration report's block and `state.counts.*_libraries`: 조치 완료 (changed by this run AND nothing reported after the rescan) / 사내 라이브러리 담당자 요청 / 버전을 올렸지만 취약점이 남음 / 직접 확인 필요 / 그 밖의 라이브러리; the groups add up to the libraries found before. The owners' blocks say 필요한 조치, 조치하지 못한 이유, 해야 할 일 | two real runs' reports rendered again after each fix round and read top to bottom (5 + 1 + 1 = 7, 3 + 4 = 7) | done |
| "Not found" says which kind | Three sentences that used to read as "not in the repository": no approved host in the repository set; the check limit of the run reached; a newer release exists but is not eligible (another major, another flavour, a pre-release, a date-stamped number, a denied version) | unit tests per cause; no "None.x" for a version without a readable major | done |
| The page | The two count chips of the remediation block count libraries (「취약 라이브러리 7개 → 2개」, 「조치 완료 5개」; 「버전 변경 N개」 before a complete rescan); a state saved by an older version keeps the old chips | the page's code under node, four shapes; the status of a chained and a remediation-only run carries the fields | done |
| Not covered | All no-hint versions of a round are put back together (the report says the culprit was not identified and tells the owners to raise them one by one); with approval switched on an approved no-hint proposal is put back like any other; a library whose CURRENT version looks like a pre-release is never raised without a hint; a real Nexus and the real IVAS | contract, known limits | open |

## Status — 2026-12-08, a conversion tells what the source `web.xml` declared and the generated project does not have (v2.1z-dm)

A reviewer had shown by a real run that a filter of the source `web.xml` and its class are silently absent from
the project the conversion generates, and that the build passes. The user: "web.xml의 필터를 안옮겨줘도 빌드가
돼?", then: "일단은 web.xml은 일단 알리기만으로 가고". Contract `docs/INTERFACES.md` "v2.1z-dm", rule
`docs/FW-CONVERT.md` 4.1, operators `agent-doc/15-framework-conversion.md`.

| Item | What | Evidence | State |
|---|---|---|---|
| Tell only | Nothing is carried, registered or generated. At intake, before the tree is replaced, every `WEB-INF/web.xml` of the as-is tree is read by the existing reader (`sbmig/fwconvert/webxml_left.py`); one row per declaration: filter (chain order), servlet, listener, error page, session timeout, welcome files, context-param, security constraints and login method, resource-ref, MIME mapping | `tests/fwconvert/test_webxml_left.py`, `tests/loop/test_convert_webxml.py` (the real pipeline) | done |
| No value that can be a secret | Init-param and context-param VALUES are never stored, logged or printed: names only; the parser's warnings are never stored | a marker value in an init-param and a context-param appears in no file of the run folder (unit test over every file; the PM's own grep of the real run folder and of `result.zip`) | done |
| A file that cannot be read is said so | Too large, unreadable, no `<web-app>`: one row naming the file; read only leniently: its rows plus "may be incomplete"; a search that did not finish: "unknown". Never "nothing declared" | unit tests per cause | done |
| Where the reader meets it | Korean guide: section 「옮기지 않은 web.xml 설정」 in the conversion block (what the table is, the table, where such a thing is registered in a Spring Boot application, that a project class named in the table is not in the result and must be brought over on the `jakarta.servlet` names, which kinds the table covers, whose paths these are) and the first conversion item of 「확인해 주세요」 with the counts by kind; English section "web.xml declarations not carried"; one hand-over line with its Korean pattern; flag `webxml-not-carried` (not an attention code); journal `convert_web_xml` (counts only) | `tests/report/test_convert_webxml_report.py`, `test_convert_followups_ko.py`; the rendered guide of the fixture run read top to bottom | done |
| Never a verdict | Exit code, `build=`, `success`, the result ZIP and the KB do not move; a conversion whose `web.xml` declares nothing, or without one, renders the same `report.md` as before (in `report.json` only the two new empty fields); modes `reduced`, `upgrade` and the ordinary migration are untouched | the same inputs on both codes: reports, flags, lines identical after masking times and ids | done |
| Bounded | 200 rows (filters, servlets, listeners and unreadable files are kept first, the total is kept and said), 20 items per list in a row | a `web.xml` with 300 filters: 200 rows in chain order, 「전체 300건 가운데 …」; one filter with 300 mappings: one row, 20 patterns and `(+280)` | done |
| Fixture | `fixtures/projects/fw-convert-webxml` (a copy of `fw-convert-basic` plus declarations: a library filter, a project filter with an init-param, a project servlet, a listener, an error page, a session timeout, two context-params; two marker values) | real Maven: exit 0, `build=ok`, flags `framework-converted, webxml-not-carried` | done |
| Not covered | Elements the reader does not read (`env-entry`, `jsp-config`, …) are not rows (the section says so); the location of an error page is the source's (the conversion moves JSPs); the 100 rows cut from a 300-filter file are named nowhere; beans of a Spring context file other than the datasource are not in the generated project either and nothing says so (measured on the fixture's shape; told to the user, not built) | | recorded |

## Status — 2026-12-08, the remediation: a version chosen without a patched version that breaks the build goes to the fix loop first (v2.1z-dl)

The user, the afternoon v2.1z-dk was pushed: "버전업 했을때 깨지는건 llm 수정 루프로 보내서 수정하도록 하는게 좋지
않을까? 빌드 실패한 서명은 남을테니, 그것 기준으로 수정해 나가기엔 너무 방대해지나?" It does not get too large: the
remediation already has a build fix loop for a failed candidate build (at most `fix_loop_max_iterations` 10
rounds and `fix_loop_max_minutes` 30 minutes, existing source files only, never a pom); v2.1z-dk took the
versions chosen without a patched version back BEFORE that loop. This increment changes the order. Contract
`docs/INTERFACES.md` "v2.1z-dl", operators `agent-doc/20-remediation-versions.md`.

| Item | What | Evidence | State |
|---|---|---|---|
| The order | A failed first candidate build with such versions applied: the fix loop runs on the WHOLE candidate first. Fixed and the confirming build passes: every proposal stays (journal `no_hint_kept_by_fix` per such proposal). Any other end (not fixed, no time for the loop, the fix cannot be applied, the confirming build fails): the versions are taken back and the round is built once more, as in v2.1z-dk; still failing, the loop may run once more on what is left | `tests/remediations/test_no_hint_fix_first.py`; real-Maven runs with a fake IVAS (kept: one file changed, 1 LLM call; taken back after a loop; a second loop after the take-back) | done |
| Nothing moves where no such version is involved | A round without such a version, and any run with the switch off, behave as in v2.1z-dk | the same inputs on both codes, twice by an independent reviewer: journal events and both reports identical, `state.json` differing only in `created`, `owner`, `updated` | done |
| The switch | `remediation.no_hint_fix_loop` (default true; false = the order of v2.1z-dk). Not in the policy hash, no env line in `deploy/` | `tests/remediations`, `tests/core` | done |
| The time limit | With a limit, the first loop uses only time the order of v2.1z-dk could not have used: its allowance is what is left after the reserve, one more candidate build and a whole loop for what follows the take-back (`graph.first_loop_seconds`); below one minute it does not start and the versions are taken back at once. With the shipped values (150 minutes, 30 per loop) an ordinary run gives the first loop its full 30 minutes | a guess and a named raise that both break the build, with room for one loop: the first cut ended `FAILED candidate_build_failed` where v2.1z-dk delivered the fixes; now both codes end the same (real runs; fake-clock tests for one loop's room, both loops' room and in between) | done |
| The records | A first loop that ran and did not fix goes to `fix_discarded` with its own reason and its usage still counted; its folder stays readable as `rounds/<r>/fixloop-before-take-back/`. A first loop that never started leaves no record: the round's stored `fix` / `fix_discarded` and `report.md` are those of the order of v2.1z-dk, only the journal says `not_started` with the reason. `no_hint_taken_back.after_fix_loop` (only with the switch on); residual fact `fix_tried` only when the loop changed a source file and built with it (`FixResult.source_built`, stored on the first loop's result only); after a recorded take-back the round's build writes `build-without-newest.log`, also after a kill and a resume, and the first failure's `build.log` stays (both switch settings) | the same tests; real SIGKILL and resume with both switch settings | done |
| What the reader sees | A kept version: 「빌드: 이 버전을 넣은 수정본의 빌드가 실패해, 소스 파일을 자동으로 고쳐 빌드를 통과시켰습니다. 어느 버전이 빌드를 깨뜨렸는지는 나누어 확인하지 않았습니다. 이 버전은 그대로 두었습니다. 고친 파일은 「빌드 오류 수정」에 있습니다.」 (the second sentence only when the round applied more than one proposal); a version taken back after a loop that really changed a source file and built with it: one more sentence, 「되돌리기 전에 소스를 자동으로 고쳐 보았지만 빌드가 통과하지 않았습니다.」 (a loop whose every edit was refused adds nothing) | the rendered reports read top to bottom | done |
| Kill and resume | A kill at every point of the new order ends as the uninterrupted run does; a stop during the first loop is STOPPED with nothing delivered, and a resume runs the loop again | the re-entry rows of `_run_build`'s docstring, each tested; real SIGKILL at three moments and a real stop | done |
| Not covered | The loop works on the whole candidate: one version it cannot fix takes every such version of the round back, the fixable ones too (no per-library tries); the worst case costs one more loop (up to `fix_loop_max_minutes`) once per run; source files are changed for a version the scanner did not name (said in the report with the files); in a round with both a take-back and a dropped ineffective override entry the rebuild writes `build.log` as before, so the log of the failure with the versions in is not kept (its first error is in the residual and the journal); the page and the API over HTTP, a real failing confirming build and the tolerated-baseline mode were not run on real Maven | | recorded |

## Status — 2026-12-08, a framework project below the supported framework version is refused (v2.1z-dn)

The user: "우리 <이름> 프레임워크 적용이 4미만은 오류를 뱉도록 되어있지!? 우리 4미만 버전은 지원 안해줄거라!" It was
not: `upgrade.min_version` only gates the TARGET of the upgrade way, and a project on an older framework ran in every
way. Now one company value, `framework.min_supported_version`, refuses such a project before anything is converted
(exit 3, flag `framework-version-unsupported`). Contract `docs/INTERFACES.md` "v2.1z-dn", operators
`agent-doc/00-what-sbmig-is.md` and `docs/RUNBOOK.md`, code `sbmig/analyze/framework_floor.py` and
`sbmig/loop/framework_floor_step.py`. For the company: one line in `config/artifacts.yml` under `framework:`
(`min_supported_version: "4"`, in quotes), then the image is rebuilt and the web pod restarted.

| Item | What | Evidence | State |
|---|---|---|---|
| The setting | `framework.min_supported_version`, default empty = no check; never a number in code. In a yml file an integer without quotes is read as its text and an unquoted decimal fails the load naming the key (YAML has already read `4.10` as 4.1); an environment override of this key, `upgrade.min_version` and `upgrade.version` is taken as written; anything that is not digits and dots fails the load, so a typo cannot switch the check off | `tests/core/test_framework_floor_config.py`; nine spellings of the environment value on the real loader | done |
| "Below" | The leading numeric parts of both versions, as many as the floor names, compared as numbers; a qualifier never makes a version below (`4.0.0-SNAPSHOT` is not below `4`); a property left open, a range, `LATEST` = cannot tell | `tests/analyze/test_framework_floor.py` | done |
| When | Mode `convert`: at intake, before the conversion replaces the tree. The pom text may only REFUSE; when it does not, Maven is asked once (the as-is effective pom, its own file) and decides. Every other run of the full flow: at analysis, after the framework evidence is complete and before the run is marked a framework run | fixtures `fw-floor-refused` (analysis), `fw-floor-refused-convert` (intake, no Maven call), `fw-floor-refused-profile` (intake, after the one capture) on real Maven; `tests/loop/test_framework_floor_*.py` | done |
| What decides | Only the artifacts of `framework.artifacts`, never the framework's whole group, never what the tree builds itself. The lowest deciding item below the floor refuses (one module is enough). A version that a profile or the project's `.mvn/maven.config` can change is not read from the text. A jar in the tree decides only for a module in which Maven knows no framework item. A test-scope declaration is no item | an independent reviewer's hostile projects over three rounds: all eight ways round the check found in round 2 are refused in mode `convert` (the jar case also in the default way), a stale jar outside the build passes, undefined properties and ranges are `unknown` | done |
| A refusal | 「이 프로젝트가 쓰는 … 프레임워크 버전(…)은 지원하지 않습니다. … 버전부터 지원합니다. 프레임워크를 … 버전 이상으로 올린 뒤 다시 신청해 주세요.」 on the page and in the report, one found line that names where (at most five places); a refusal that rests on a jar no pom declares has its own sentence naming the jar. A refused run is not a framework run for the reader: no framework block, no scope, no notice | the rendered Korean reports read top to bottom; `tests/report/test_abort_reasons_ko.py`, `tests/web/test_framework_floor_page.py` | done |
| Cannot tell | The run goes on and one hand-over line names what could not be read and why; Maven failing never refuses | `tests/loop/test_framework_floor_capture.py`; four real failing captures (unresolvable parent, malformed module pom, unresolvable extension, offline with an empty repository) end as with the setting empty | done |
| Nothing moves when unset | With the setting empty nothing is judged and no output changes; with it set and the project at or above it: the `framework_floor` journal event and one log line more, and in mode `convert` one more Maven call at intake when the text cannot refuse (its own journal events and log file; about 1.4 s on `fw-convert-basic`) | the reviewer's whole runs with the setting on and off: identical result trees outside `target/`, the report differing only in one log file's number when the intake capture ran; with the setting empty against the code before: identical result lines, flags, hand-over lines and journal event names on three fixtures | done |
| Not covered | The remediation-only flow is never judged. The upgrade way refuses too (the floor judges the version as uploaded; a WARNING when the floor is not below `upgrade.min_version`): asked of the user. A framework jar below the floor in a module that declares no framework itself refuses the project also when that module gets a supported version through another module (the dependency tree is not read for this; the sentence names the jar). No dependency tree at intake: a framework that arrives only transitively is not found in mode `convert`. Not run: the real framework, the Job worker, a slow repository host | | recorded |

## Status — 2026-12-08, the conversion carries the project's own classes, libraries and context beans, and names the rest (v2.1z-do)

The user: "XML빈은 LLM을 이용해서 만들건 해서 만들어 줘야하는거 아냐? 기본 로직이 bean인데??" Measured first on a
made-up framework project: the project a conversion generated held none of the project's own 20 classes, none of the
beans its Spring XML defines (only the datasource had moved to `application.yml`), no properties file and no library
of its pom, and the reports named one bean; carried by hand, 9 of 12 own beans started and behaved as defined. This is
part 1 of the answer, without the LLM: what is not entangled with the old framework is carried as written, and every
class, bean and library that is not carried is named with its reason. Part 2 (the LLM ports the classes that use the
framework, the build decides, their beans come back) is the next increment. Contract `docs/INTERFACES.md` "v2.1z-do",
rules `docs/FW-CONVERT.md` 3.8 / 4.2, operators `agent-doc/15-framework-conversion.md`, code
`sbmig/fwconvert/carry.py`, `owncarry.py`, `ctxcarry.py`, facts and guard of the fix loop in `sbmig/loop/fixloop.py`.

| Item | What | Evidence | State |
|---|---|---|---|
| The switch | `convert.carry_own` (default `true`); `false` = the generated tree, the reports and `report.json` (run ids and times aside) of a run before this increment, byte for byte. `convert.framework_packages` adds package prefixes for a framework jar that cannot be read | `tests/fwconvert/data/carry_off_trees.json` pins the trees of two fixtures; the reviewer compared whole runs with the switch off against the commit before | done |
| Own classes | Every `.java` of the tree's main source roots that neither uses a framework type nor refers to a class that is left is written unchanged into the boot module under its own package. Framework types = the packages of the framework's jars (the tree, the local repository, the repository), of what the framework's own poms and their parents bring, and of every jar of the tree the jar rule calls a framework jar. Left with a row: `uses-framework`, `refers-to-left`, `unreadable`, `duplicate`, `collision`. When unsure a reference is assumed: a wrongly left class is named, a wrongly carried one is a build error | `tests/fwconvert/test_owncarry.py`, `test_owncarry_pipeline.py`; the reviewer's projects with a framework jar no pom declares and a framework pom that inherits its web package from a parent: the class is `uses-framework`, the build passes | done |
| Libraries and jars | The as-is poms' dependencies are appended to the boot pom as declared, except the framework's, container APIs, `test`, an unresolved `system` path, a module of the tree and any g:a a generated pom declares. A jar no pom declares and the jar of a resolved `system` dependency are copied byte for byte to `<boot module>/lib/` and wired by the ordinary bundled-jar step | `fw-convert-beans`: the vendor jar is wired as `system` scope, the executable WAR holds it under `WEB-INF/lib-provided/`, its bean is created at start-up | done |
| Context beans | The root bean definition files that are not web contexts, and what they import, are carried into the boot module's resources and imported with `@ImportResource` (classic bean overriding on). Removed with a row each: what the generated project provides itself (`replaced`, with an `<alias>` where the stand-in's name is certain), web-layer beans, beans of framework classes, beans of left classes, a bean with a value that names a framework type or a left class, and by cascade whatever refers to a removed name or to a bean that only a left class registered by annotation. The properties files a carried file reads are carried byte for byte | `tests/fwconvert/test_ctxcarry.py`, `test_ctxcarry_datasource.py`, `test_ctxcarry_values.py`; started results in the review rounds | done |
| What the measurement for part 2 found before the push | A made-up project with the whole real shape (a vendor jar beside the framework, the framework's own stereotype and injection annotations, a DAO base class, an interceptor, a scheduler) converted, built and did NOT start, twice: a carried Spring post-processor whose property value names the framework's injection annotation (`Could not find class`), then a carried bean that refers to a bean which only the component scan of a class that uses the framework had registered (`Cannot resolve reference to bean`). Neither was a row. Both definitions are now removed and named (`bean:framework-class` with the type, `bean:refers-to-left` with the name); a component-scan type filter that names a framework annotation stays as written (Spring ignores it with a warning). An independent review then built ONE project holding every definition that must survive and started it beside the code before: two working beans had been removed (a sentence that mentions a framework type; a reference to a name that a left class without any annotation shares with an `@Bean` of a carried class), and both rules were narrowed: a value counts only when every token of it is a type name, and a left class without an annotation registers no name | the same project converted again: `Started ShopAppApplication`, both definitions are rows; the review's project: every definition that must survive is created at start-up; `convert.carry_own: false` gives the same tree as before | done |
| Exactly one datasource | `application.yml` holds the connection: the chosen definition is `replaced`. It holds none: a primary definition that is not a JNDI lookup is carried as written and is what the application connects with (`ConversionInfo.datasource_kept`); a JNDI lookup is never kept (the embedded Tomcat has no JNDI): `replaced`, `ref` = `spring.datasource`, the requester fills it. Every other datasource definition is `other-datasource` and what refers to it goes with it; the transaction-manager and MyBatis families are always `replaced` | with the values given, Spring Boot built `sqlSessionFactory`, `sqlSessionTemplate` and `transactionManager` on the kept XML datasource and the query answered; a JNDI project started and answered after `spring.datasource` was filled | done |
| No value in what sbmig writes about the carry | A row, a log line, a journal event, `carry.json` and an error line hold names only; a location that looks like it holds credentials is `(name withheld)`. A CARRIED file is the project's own and keeps its values, so no sentence says a value was "not carried" when a carried file holds it | marker values planted in three projects appear nowhere outside `project/` and `convert/asis` | done |
| The fix loop in a converted run | Four facts in the prompt (the framework must not be declared or used; carried classes are never emptied or deleted; the carried bean files and the import list are never changed in their definitions; the classes not carried because of the framework, `<blocked>` naming one when code needs it). The guard rolls back a try that declares a framework artifact, deletes a carried class or a carried bean file, or removes a bean id or alias from one | `tests/loop/test_fixloop_conversion.py`, `tests/errors/test_conversion_guard_runs.py`; a replayed run: three tries rolled back, the final XML still holds the datasource bean | done |
| Where the reader meets it | Flags `own-code-carried` and `own-code-left` (not attention codes), one hand-over line each, journal `convert_carry`, `<run dir>/convert/carry.json` (everything, uncapped). Korean guide: 「원본에서 옮긴 코드와 설정」 with counts and the start-up paragraph (start-up was not tried; the usual causes), 「옮기지 않은 원본 코드와 설정」 grouped by reason with what to do about each, the DB paragraph for a kept, a replaced and an unfilled datasource. English report: "Own code carried over" / "Own code not carried over". At most 200 rows shown, drawn in turns over the groups, the rows of every class a `web.xml` row names always kept | `tests/report/test_convert_carry_report.py`, goldens `convert_carry_{ko,en}.md`; a 267-row project: 200 visible, the rest counted per group | done |
| Never a verdict, one consequence | Exit code, `build=` and `success` do not move because of the record. A carried class that does not compile is an ordinary build error of the fix loop: a project whose conversion built with the class absent can now end with a failed build, and `convert.carry_own: false` is the way back | the reviewer's `p6src` (failed in round 1, builds since the `system` jars are carried) | done |
| Fixture | `fixtures/projects/fw-convert-beans`: exit 0, WAR built; 21 classes, 3 libraries, 3 context files with 14 beans, 5 properties files and 1 jar carried, 11 rows. `fw-convert-basic` carries nothing and converts to the same tree as before. `fw-convert-webxml` (the conversion that tells what `web.xml` declared) now holds the project's own filter and servlet in the boot module, on `jakarta.servlet` and registered nowhere: its expectations had asserted their absence | whole fixture check | done |
| Not covered | Start-up is not tried by the run. An own class that is itself a `DataSource` (a routing datasource) beside a replaced definition is not recognised: Spring Boot then creates no datasource and the start-up stops also after `spring.datasource` was filled (said in the `replaced` group; the type is known from the built classes, part 2). A kept JNDI lookup that is not a datasource stops the embedded Tomcat. A key that the kept datasource reads through `${…}` gets the temporary value `__SET_ME__`, which is applied before a properties file on the server (the shared externalized-settings step, not changed here). A framework jar that shades a third-party package leaves the classes that use the real library; a project jar whose name a wildcard pattern matches is taken as the framework. A carried bean of a class that no longer exists on the target line (Velocity) and a scanned carried class that injects a removed bean stop the start-up. A properties file that only a class reads is not carried. A reference to a bean that nothing in view declares and no left class would have registered (a bean of the framework's own files) stays and stops the start-up when nothing registers it; a value that names a framework type only as text (a logger name, a map key) removes its bean like a class-typed value does. An emptied class and a definition changed in place are not detected by the guard. Not checked: a real framework project, the company's parents and repository, Job mode | `docs/INTERFACES.md` "v2.1z-do", Known limits | open |

## Status — 2026-12-09, the classes a conversion left for using the framework are rewritten by the LLM, and their beans come back (v2.1z-dp)

Part 2 of the answer to "XML빈은 LLM을 이용해서 만들건 해서 만들어 줘야하는거 아냐? 기본 로직이 bean인데??". After
v2.1z-do a class that uses the old framework, every class that refers to it and every bean definition of those classes
stayed out of the generated project and were named. Now, after the run's last build passed, one step asks the LLM to
rewrite each such class for the target without the framework, recomputes the carry with the conversion's own code on
the as-is tree with the rewritten sources in place, brings the classes and the bean definitions that became carriable
into the result, and keeps all of it only when the planned final builds pass. The application is not started by the
run: both reports list every class the step brought in as something to check, with what the LLM said it assumed.
Defaults chosen here and told to the user, not confirmed: the step is on, 30 classes per run, 64 KB per source, two
asks per class, no start check. Contract `docs/INTERFACES.md` "v2.1z-dp", rules `docs/FW-CONVERT.md` 3.9, operators
`agent-doc/21-framework-port.md`, code `sbmig/fwconvert/port.py`, `sbmig/port/`, `sbmig/loop/port_step.py`,
`Orchestrator._convert_port`.

| Item | What | Evidence | State |
|---|---|---|---|
| The switch | `convert.port` (default `true`), `convert.port_max_classes` (30), `convert.port_max_source_kb` (64), both at least 1. With `convert.port: false` or `convert.carry_own: false` a run is the run of v2.1z-do apart from run ids, times, the eight empty `port*` fields of the conversion record and the corrected scan rows (no `not-scanned` row for a class the generated application registers; the row `registered-twice`); the as-is copy is not kept | compared with the commit before, step off: on fixture `fw-convert-port` the report, `carry.json`, `errors.jsonl`, `changes.patch`, the code-change index, the journal, both rendered reports, the final tree and the git log differ only in the eight empty keys (`report.json`, `convert/summary.json`) and in times; on a tree made for the scan rows, also 14 `not-scanned` rows became 1 and the `registered-twice` rows appeared, with the tree, the log, `changes.patch` and `errors.jsonl` identical | done |
| When the step runs | In mode `convert`, flow `full`, not a dry run, when the carry left at least one class for using the framework and every planned final build passed; before the library completion, the version tidy and the packaging comparison. Not run, with a reason in the record: a stop request, a build that did not pass, the as-is copy missing, no LLM, no time left | `tests/loop/test_port_step_orch.py` | done |
| What is asked | Each left class with why `uses-framework`, a class another one refers to first; at most two asks per class in the whole step. The prompt holds the class's source, the public signatures of the framework types it uses (read from the framework's jars), the facts of its bean definitions (names and counts), the annotation mapping of the guide and the carried classes it refers to. Never sent: a class beyond the cap, a source over the size cap, a source that cannot be decoded, and a class whose own source holds a value the prompt mask hides (`not-asked-masked`: a rewrite without the value would lose it silently) | `tests/port`, `tests/loop/test_port_step.py` | done |
| What an answer must pass before any build | The format (files, assumptions, a registration note, or `<blocked>` with a reason); the placement (the class keeps its name, package and top-level types; a helper file is new, declares one top-level type and lies in the class's own package tree); no reference to a framework type or to a class that stays left, a framework type's full name in a string included; every member its bean definitions need still declared (setter, constructor with the same number of parameters, init / destroy / factory / lookup method) and every setter and constructor parameter count of the as-is class kept. A failed check is the second ask with the reasons; then the class stays left | 27 hostile answers of the independent review all refused or dropped with the as-is copy byte-identical; `tests/fwconvert/test_port*.py` | done |
| The build decides | The carry is recomputed, what became carriable is written in ONE commit (`port: classes rewritten from the framework`), the planned final builds run. A failed build is traced to the classes its errors name: such a class is asked once more or taken out, and the build repeats, three builds at most; an error that cannot be put down to one of the step's classes (a file the step did not write, or no file: `build-unclear`), a third failed build (`build-failed`) or anything unexpected = everything back to the commit before the step and one confirming build. A passing run never becomes a failing one through this step; the one exception is a tree that cannot be put back (`unconfirmed`, flag `convert-port-unconfirmed`, exit 2, first hand-over line) | injected stops and exceptions at every point of the step in the independent review: always rolled back or nothing, tree clean, the run still a success | done |
| What comes back | Rewritten classes; classes that only waited for them (as written, or with the javax EE names renamed, or after one LLM ask when they do not compile on the target); the bean definitions of all of them in the carried context files; helper files the LLM created. A class the framework called (an interceptor, a job, a listener) is rewritten and NOT registered: the registration note names it | fixture `fw-convert-port` on real Maven: 6 candidates, 5 asked, 4 rewritten (one with a helper file), 1 class that only waited brought in with its javax names renamed, 5 bean definitions back in 1 context file; 7 asks and 2 builds (the first failed with one error, the class it named was asked again); 2 left (the LLM declined one, one was never sent). The WAR starts and creates the five beans; the two left classes have no bean | done |
| The record | `ConversionInfo.port_status` / `port_reason` / `port` (twelve counts) / `ported` (each row with `source`, the class's path in the uploaded tree) / `port_left` / `port_commit`; `convert/carry.json` key `port`; journal `convert_port`, `convert_port_try` (what the step did with each answer), `convert_port_build`; flag `own-code-ported` (not an attention code); `CodeChange.by = "port"` for the files of the step's commit and `CodeChange.origin` for a class compared with its original. Names, codes and counts only: no source text, no value, no compiler text; the LLM's own sentences are scrubbed and capped | the independent review planted markers in sources, answers and passwords and found none outside the project tree | done |
| Where the reader meets it | Both reports: the section 「프레임워크를 쓰던 클래스를 옮겨 쓴 결과」 / "Classes rewritten from the framework" (every class with how it came in, the LLM's assumptions and the registration note; the classes still left, grouped by reason with what to do), the carry sentences counted by kind after an applied step, the files of the step's commit listed apart from the files changed to fix the build, each rewritten class compared with its ORIGINAL file of the upload (the code-change list and the code-change view; a helper file is a new file), the sentence about what ran after the conversion naming the step | `tests/report/test_convert_port_report.py`; both reports of the fixture run read top to bottom | done |
| The LLM budget | The step and the library completion share `loop.max_llm_calls`; the step asks first. A run in which the step made a call is not flagged `llm-budget-exhausted` for the calls the step spent | the independent review's budget table (1 / 2 / 3 / 4 / 8 allowed gives 1 / 2 / 3 / 4 / 6 calls) | done |
| A class that is a bean twice | Found by starting a result: the generated application scans its own package, so a carried class with a registering annotation there IS registered; the carry of v2.1z-do called it `not-scanned` ("not registered as a bean"), and when a carried bean definition defines the same class under another name the class is a bean twice and an injection by type stops the start-up. Now the scan rows say what is known, with the step off too: no `not-scanned` row for a class the generated application registers or a kept bean definition defines, and the double registration is one row `class:registered-twice` with the two ways out, written only when the scan's name is known (one plain string literal, or the default name) and the definition is neither `abstract` nor one with `factory-bean`. Named, not prevented: keeping such a class out of the generated application's scan is the user's to decide | real Maven, results started: on a project whose class is injected by type the result stops with "required a single bean, but 2 were found", and the row names exactly the two beans of that exception; each of the two ways out, applied to a copy of the result and rebuilt, starts. A matrix of shapes started with a census of the bean names per class: no row for the same name, an alias, an inner bean, a class under a carried component-scan; a row for another name and for `lazy-init`. The first pass of that matrix found a row for an `abstract` and for a profile-bound definition (one bean each) and a `not-scanned` row for two classes that an XML definition makes beans: the `abstract` and the `not-scanned` cases were corrected, a profile-bound definition is counted and the row's sentence says so | done |
| Fixture | `fixtures/projects/fw-convert-port` (nine shapes: a rewrite with a helper file, an answer refused for still using the framework and taken at the second ask, a rewrite that fails the build and is asked again, a class the LLM declines, a class the framework called, a class that only waited, a class that stays left behind the declined one, plain carried classes, a class that is never sent for a masked value); `fw-convert-beans` runs with the step off and stays the comparison of v2.1z-do, with one class that is a bean twice and one that is not scanned | real Maven: `fw-convert-port` `exit=0 build=ok llm=8`, `fw-convert-beans` `exit=0 build=ok llm=1` with `class:registered-twice` 1 and `class:not-scanned` 1 and no port event; both results start (the second with both beans of the twice-registered class created); the made-up password of the never-sent class is in no report, journal, record or log of the run | done |
| Review | Two independent reviewers (offline on the real modules with a scripted LLM and a fake build; real Maven with the application started) | offline, six passes: the first reproduced 16 findings (5 medium, 11 small); the second (11 fixed, 5 changed by decision) found 5 correct answers that the tightened checks refused and 5 new findings; the third (4 fixed, 6 as decided) found 7 in what the fixes had added, the worst an answer that switched the setter check off by naming a library superclass; the fourth (7 fixed) found 1 (a superclass that is itself rewritten was read after its answer); the fifth (15 reproductions as expected) measured 1 gap behind a class that is not rewritten (the bean definition of a subclass that only waited sets a property the rewritten superclass dropped); the sixth (4 as expected) found nothing, and the three correct answers it tried against the widened rule are taken. Worst time per candidate on hostile input 0.25 s. Real Maven with the results started, two passes: the first found 6 (the start failure of a class that is a bean twice, 2 false statements in the reports, 3 small); the second (5 fixed, 1 as decided) found 3 false sentences; `fw-convert-port` and `fw-convert-beans` met their expectations | done |
| Not covered | The result is not started by the run (the user decides whether a start check is built). A restored bean definition or a newly scanned class can stop the start-up of a result that started without the step; the one shape the carry can see (the generated application's scan plus a carried definition under another name) is named, not prevented. OpenRewrite renames a `javax` class name inside a carried context file, and then none of that file's beans is restored. A context file a recipe or the fix loop edited after the conversion is not rewritten (its beans stay out). The mask is the fix loop's: in a `.java` file it covers a password inside an address, not a string literal assigned to a secret-looking name. A framework type named only inside a built string is not seen. The bean check compares names and parameter counts, not types, and reads only rewritten classes: an init, destroy or lookup method that the definition of a class which only waited takes from a rewritten superclass is not checked (its setters are kept by rule). Candidates that refer to each other lose each other when one of them is not ported. Stubs for a left class's callers, classpath resources a class reads by itself and `web.xml` registrations are not handled. Not checked: a real framework project, the company's LLM gateway with this prompt, the company's parents and repository, Job mode | `docs/INTERFACES.md` "v2.1z-dp", Known limits | open |

## Status — 2026-12-09, a chosen conversion converts a framework project without service XML and SQL file, and a project without a root pom (v2.1z-dq)

Two company runs showed what mode `convert` did not cover: a framework project that keeps no service XML and no SQL
file of the framework was not converted at all (the run went on like a `reduced` run and ended `hollow-reactor`), and
every project in the company layout (`APP` / `DB` / `DEV` / `STATIC`, no pom at the upload root) that did have such
files stopped with "the project has no root pom to take the package from". The user: for a framework project the
conversion has to go on. Contract `docs/INTERFACES.md` "v2.1z-dq", rules `docs/FW-CONVERT.md` 2.7, 3.2, 3.6, 3.8, 4.1,
operators `agent-doc/15-framework-conversion.md`.

| Item | What | Evidence | State |
|---|---|---|---|
| `convert.force` | `chosen` (default): a tree without framework files is converted when the way was chosen for the run (the page, `--framework-mode convert`), left as uploaded when `convert` is only the server's default; `always`: converted in both cases; `never`: left as uploaded. A forced conversion needs the carry (`carry off` otherwise) and something to carry (`nothing to carry`). Flag `convert-forced`, `ConversionInfo.forced`, journal `framework_converted.forced`, `framework_convert_skipped {chosen, reason}` | real Maven, `fw-convert-outside`: `framework_converted.forced: true`, flag `convert-forced`, services / mappers / statements 0, 6 classes carried, the two framework classes rewritten by the replayed port step (2 asks, build `port1` passes), `exit=0 build=ok llm=3`; `fw-convert-rootless`: `forced: false` | done |
| Names without a root pom | The root pom, else the project's top pom (the one aggregating top pom when there are several): `sbmig.loop.convert.read_names`, `sbmig.analyze.aggregator.top_poms`; a problem names the pom; `convert.package_root` stays the fallback. Journal `framework_converted.names_from`; the Korean guide names the top pom. The generated project has its own root pom: no `aggregator-generated` | real Maven: both runs `names_from: top pom APP/pom.xml`, projects `parcelApp` / `rosterApp`, no `aggregator-generated` | done |
| The carry finds what lies outside the poms' folders | Source folders: declared, compiler `compileSourceRoots`, build-helper sources; folders inferred from the `package` line only when no WAR pom compiles a `.java` file (a backup-like folder by `files.backup_words` after the others, then most files first; a later copy is `duplicate`; a folder the carry took a class from gets one `skipped` line). Web roots by a `WEB-INF` child only when no listed root holds a screen file, and then by path (`files.webapp_root_paths`; the outermost decides). A `web.xml` outside `WEB-INF` only when no regular one declares something and the rules of before find no root context (`ctxcarry.loose_web_xmls_allowed`); one in a backup-like folder is not read while another loose one that declares something exists. Context and properties files by their declared path when exactly one file outside every classpath and web folder ends with it. A forced dry run with nothing to carry ends `nothing to carry` too | real Maven, `fw-convert-outside`: `${DIR_SRC}` resolves, `DEV/src` is a declared root, the backup copy in `DEV/backup/src` is not read (the carried `NameUtil` is the `DEV/src` one); three `taken for … by its path` lines (the context XML and two properties files); `DEV/public_html` pages copied; `web.xml` in `DEV/config/web` read (4 rows) | done |
| What a reader is told | The forced-conversion hand-over line after the conversion's first line; for a chosen run left as uploaded a line FIRST in the hand-over with one of four reasons; one sentence in both reports for a forced result; the page's notices. No verdict, exit code or `SBMIG-RESULT` changes | both reports of the fixture runs, the Korean one rendered from `report.json` and read top to bottom: the forced sentence, 「패키지와 프로젝트 이름은 `APP/pom.xml`에서 가져왔습니다.」, the head's sentence on the 2 carried but unregistered controllers, 「둘 곳을 짐작해 정한 파일」 with the `STATIC/` line in Korean, the `convert-forced` flag sentence, 「빌드」 without a fix loop, the 「확인해 주세요」 item 「등록되지 않은 컨트롤러」 (2, before 「옮긴 원본 코드」); the chosen-but-left line was not exercised by a fixture. Known reading problem, not changed by this increment (it comes from the carry of v2.1z-do): `javax.annotation:javax.annotation-api` appears under 「넣은 의존성」 in the conversion block and under 「제거한 의존성」 in the dependency section; both are true in sequence (carried, then removed after the recipes) | done |
| Fixtures | `fw-convert-rootless` (company layout with framework files, `APP/pom.xml` aggregating `APP/WEB`, `DB/`, `DEV/`, `STATIC/`); `fw-convert-outside` (no service XML, no SQL file; `APP/WEB/pom.xml` compiles `../../DEV/src` and assembles the WAR with antrun; two classes on the framework rewritten by the replayed port step; a backup copy of a class). Both as-is trees build with Maven on JDK 21 | as-is builds with JDK 21 from `APP/`: exit 0 for both; `scripts/e2e.py`: both PASS (`fw-convert-rootless` `exit=0 build=ok llm=1`, recipes `forked`; `fw-convert-outside` `exit=0 build=ok llm=3`, recipes `tolerant`); started by hand: rootless page, css, js 200, REST `/api/parcel/find` reaches MyBatis (500: no table in the embedded H2); outside generated page controllers, css, js 200, the project's own controllers' addresses and `/index.jsp` 404 (carried, not registered: row `not-scanned`); the made-up passwords only in the carried properties files and the build output made from them | done |
| Not handled | Static files of a folder that is no web root (`STATIC/`) land at the top of the static folder by name; folders no rule reads (`DB/`) are in the run's first commit only. Carried controllers whose scan was in a web context are not registered (their addresses answer 404; the forced head says so). A kept bean whose class exists nowhere stops the start. Backup copies are told by name only. Not checked: a real company project | `docs/FW-CONVERT.md` 6, started results | open |

## Status — 2026-12-09, a library whose IVAS version Maven does not resolve is worded as a question for the scanner's owners (v2.1z-dr)

A requester could not read the remediation report's row of a library that IVAS reported at a version the build does not
use: 지금 버전 was the scanner's value and the to-do said to raise the version in the pom. Contract `docs/INTERFACES.md`
"v2.1z-dr", operators `agent-doc/12-remediation-report.md` section 5.

| Item | What | Evidence | State |
|---|---|---|---|
| The three stored sentences read as data | `i18n.ivas_mismatch` / `IvasMismatch`, on the display rules' own patterns; a text of several pieces or with a version holding white space is not read | `tests/remediations/test_i18n.py` | done |
| The unit's cells and lines | 지금 버전 = the Maven versions with the scanner's value in brackets; 필요한 버전 = the hint or 「확인 필요」; 필요한 조치 and 해야 할 일 ask the scanner's owners; the line 「IVAS가 찾은 위치」 (relative paths, five at most) | `tests/remediations/test_report_ivas_mismatch.py` (other units asserted literally as before) | done |
| Not checked | The real scanner's location format (a leading `/` hides the line); why the scanner reports the version | the user asks the scanner's team | open |

## Status — 2026-12-09, company SSO sign-on for the web UI (v2.1z-ds)

The user asked for the company's SSO at the entry of the page: the browser is sent to a login address from the
environment with the return address in `redir_url`, the SSO posts the browser back to our `/valid`, and the session is
checked once more server to server (validcheck; first comma field `Unauthenticated` = not signed on). Contract
`docs/INTERFACES.md` "v2.1z-ds", operators `agent-doc/22-web-sso.md`, `deploy/README.md` §2, `deploy/ENV.md` §2.

| Item | What | Evidence | State |
|---|---|---|---|
| Settings and the switch | `SBMIG_SSO_*` (environment only, no company value in the code); on with a missing key or a `CHANGE_ME` left = the web server does not start; off = nothing changes | `tests/web/test_sso.py`, the existing `tests/web` unchanged | done |
| The guard | pages and API need a valid session; SSO on = the only door (token and open mode open nothing); `/valid` takes the session as cookie, form field or query parameter; page = redirect to the login, API = 401 with `sso: true`, SSO unreachable = 503 | `tests/web/test_sso.py` | done |
| A wrong path lets nobody in | negative control with a random value before a positive verdict is trusted; verdicts remembered 60 s; one remote call per value in flight | `tests/web/test_sso.py` | done |
| The session value stays out of every output | no log line, page, redirect address or response body holds it; the access log hides the query of `/valid` | `tests/web/test_sso.py` (log records and bodies searched) | done |
| Operator tools | `sbmig sso-probe [--login]` (set / unset, the answer's shape, exit 0 / 1 / 3); log lines `sso return: …` with the NAMES that arrived | `tests/web/test_sso.py` | done |
| Deploy | six `CHANGE_ME_*` keys in `sbmig-env` (20), optional ones commented; web pod only (no line in 81, no env pin) | `tests/deploy/test_manifests.py`, `tests/web/test_sso.py` | done |
| Not checked | the real SSO: the form field's name, the answer's fields, the HTTP method of validcheck, TLS trust and proxy from the pod, a real browser on the cross-site return | the first company attempt (`sbmig sso-probe`, the `sso return:` lines) | open |
| Not built | who signed on (per-account run lists); the admin page keeps its own password | not asked | open |

## Status — 2026-12-09, the framework upgrade keeps the XML's transaction declaration when several transaction managers exist (v2.1z-dt)

In `framework_mode: upgrade` Spring Boot's transaction auto-configuration replaced an imported
`<tx:annotation-driven>`; with two managers every `@Transactional` call failed or ran on the `primary` one (measured
on Spring Boot 4.1.0 with the JDBC starter on the classpath; with `spring-jdbc` only, nothing replaces the declaration). Rules `docs/FW-UPGRADE.md` section 6.4, contract `docs/INTERFACES.md` "v2.1z-dt", operators
`agent-doc/25-framework-upgrade-transactions.md`.

| Item | What | Evidence | State |
|---|---|---|---|
| Survey and decision | `sbmig/fwupgrade/transactions.py`: managers by class suffix, by `tx:annotation-driven` / `tx:advice`, by a `transactionManager` reference; aliases and names one manager; JTA provider objects not counted; `tx:` by namespace; on what `contextxml.parse_xml` read | `tests/fwupgrade/test_transactions.py` (31) | done |
| The line and the item | `spring.autoconfigure.exclude` = `boot.tx_declared_excludes` and `TX_MANAGERS` `declaration-kept`; `declaration-replaced` when the line cannot be written; `no-declaration` without a declaration; one key with the "no datasource" exclusion; fewer than two managers = the same edits as without the rule | `tests/fwupgrade/test_transactions_pipeline.py` (11) | done |
| Started applications | built and started, the manager that began a `@Transactional` call: the named one in (i), (ii), (iii), (iv), (vi); (v) starts with the item; switched off: (i) `NoUniqueBeanDefinitionException`, (ii) the other manager; (vii) without the JDBC starter the named one also when switched off | `tests/fwupgrade/test_pipeline_boot_tx.py` (9, integration) | done |
| Reports | group and four sentences in both renderers | `tests/report/test_upgrade_transactions_report.py` (7) | done |
| Fixture | `fw-upgrade-txmanagers` on the real pipeline (exit 0, 0 LLM, the line, the item, the war starts); `fw-upgrade-basic` unchanged | `scripts/e2e.py --only …` PASS both | done |
| Not checked | real framework projects (JPA, JTA, a project that already names its manager in `@Transactional`) | the first company runs | open |

## Status — 2026-12-10, the SSO answer's user fields in the operator log (v2.1z-du)

The user, after the first tries at the company: the validcheck answer of a signed-on session carries the person's
attributes after the verdict item, and chosen ones should be visible in the log ("이거 추출해서 로그로 좀 보여지게 해줘").
The first version wrote the line only behind a setting; the user: "이거 로그 찍는건데 그냥 설정값이 굳이 필요해!? 찍다가 나중에
지우면 되지!", so the line is written without any setting, every item by its number. Which item is what is the
company's layout and stays out of the code: a list in the setting names and chooses items. Contract
`docs/INTERFACES.md` "v2.1z-du", operators `agent-doc/22-web-sso.md` §1 / §6, `deploy/ENV.md`.

| Item | What | Evidence | State |
|---|---|---|---|
| Default | no setting: every item after the verdict (at most 32) by its number, `sso user: 1=…, 2=…, … (answer items: n)`; a verdict-only answer says so | `tests/web/test_sso.py`; the PM's run of the three modes | done |
| Setting | `SBMIG_SSO_USER_FIELDS`: `off` = no line; `<index>=<label>,…` (index 1 to 99, the operator's own labels, at most 32) = those items by name; a bad value refuses the start naming the key and the rule, never the value; alone it does not switch SSO on | `tests/web/test_sso.py` | done |
| Extraction | `user_info`: UTF-8 first, then a declared charset that is not a container default, then CP949; `(absent)` / `(empty)`; an item that names itself loses the name; one line stays one line (control and format characters `?`, 120 characters) | `tests/web/test_sso.py`; the PM's probes (17 declared charsets, 64 KiB bodies) | done |
| Percent-encoded items | the first real answer carried its Korean values as `%XX%XX…` (one behind a `cn=` prefix): a well-formed item is decoded once (UTF-8, else CP949, else as it arrived) before the cleaning, and the session value is masked before and after | `tests/web/test_sso.py`; the PM's run of the reported shape | done |
| The log line | one `sso user: …` line once per session value per process, only for a final valid verdict; a failure inside the extraction leaves the verdict valid | `tests/web/test_sso.py` | done |
| The session value | an echoed session value reads `(session value)`, also inside a longer item | `tests/web/test_sso.py` | done |
| Deploy and docs | a commented optional line in `sbmig-env` (20), `deploy/ENV.md`, `.env.example`, `agent-doc/22-web-sso.md` | `tests/deploy`, `tests/docs` | done |
| Not checked | the real answer: whether its items carry their names, its charset, whether an item echoes the session | the next company try (the `sso user:` line) | open |
| Not built | the person on the page, in a run or a report; per-account run lists | not asked | open |

## Status — 2026-12-10, XML bean definitions rewritten as Java configuration by the LLM (v2.1z-dv)

The user: "우리 xml을 자바 코드로 변경해주는걸 현업이 요청했다!!". Chosen by the user: the Spring bean configuration XML;
all three ways a run generates an application class that imports XML (the framework upgraded in place, the full
migration of an ordinary Spring project, the framework conversion); always on (`beanjava.enabled`, a server
setting). After the last passing build one step asks the LLM, per imported XML file, for one `@Configuration`
class; only a whole passing build keeps the result, and the application is not started: every report says so.
Contract `docs/INTERFACES.md` "v2.1z-dv", rules `docs/FW-UPGRADE.md` 6 / `docs/FW-CONVERT.md` 3.9, hand-over
`agent-doc/26-xml-beans-to-java.md`, notes `docs/notes/bean-java.md`.

| Item | What | Evidence | State |
|---|---|---|---|
| Gate | runs only for a migration whose last build passed, with an LLM, a clean tree and an application class this run generated; `switch-off`, `not-a-migration`, `no-application` leave no trace | `tests/loop/test_beanjava_step_orch.py`; the reviewer's four whole runs | done |
| Survey | the XML files the generated class imports (`classpath:` literals, `<import>` followed); per element: offered or stays, with a reason; hostile trees end inside a work budget | `tests/beanjava/test_survey.py`, `test_hostile.py` | done |
| Pinned beans | a bean an earlier step said it kept in the XML stays (`kept-by-run`): the upgrade's kept datasource, core beans, placeholder configurer and transaction managers, the conversion's carried datasource, the full migration's JNDI datasource | `tests/loop/test_beanjava_step_orch.py` (also on a real upgrade result); fixture `fw-upgrade-beanjava` | done |
| The ask and the checks | one class and `<keep-xml>` tags, never XML; checks decided by the text (names, classes, placeholders, added behaviour, lifecycle attributes, shutdown of a closeable class, escapes, paths another answer writes); one re-ask per finding | `tests/beanjava/test_answer.py`, `test_checks.py`, `test_ask.py` | done |
| Secrets | an element the prompt mask changes stays; no comment text is sent; compile errors are masked before a re-ask; the mask's wider key rules also serve the fix loop and the port | `tests/beanjava`, `tests/fix`; the reviewer's recorded messages | done |
| Edits and builds | moved elements are cut from the original bytes; an emptied file and an import-only file above it are deleted and their imports cut; a file the compiler blames is asked once more, then taken back alone; one commit, or everything put back; `unconfirmed` when the tree cannot be put back | `tests/beanjava/test_plan.py`, `tests/loop/test_beanjava_step.py`, `tests/beanjava/test_integration_start.py` (real Maven, started and stopped) | done |
| Records | `report.bean_java`, `<run dir>/beanjava/`, journal `bean_java`, flags `bean-java-applied` / `bean-java-unconfirmed`; the flows' records are corrected once; the packaging check counts a deleted XML as `accounted` | `tests/loop`, `tests/analyze/test_packaged_beanjava.py` | done |
| Reports | both renderings: what moved, what stayed and why, files edited along; one calm line when nothing moved; earlier sentences about the XML are qualified after a move | `tests/report/test_bean_java_report.py`; read on the real runs | done |
| Fixtures | `fw-upgrade-beanjava`, `fw-convert-beanjava`, `spring-xml-beanjava` on real Maven, before and after trees started with equal beans; older fixtures pin the switch off or pass through the quiet paths | `scripts/e2e.py`; `tests/fixtures`, `tests/fix/data/replay_parse_golden.json` | done |
| Real models | 47 calls to two models: every first answer accepted, no false refusal; the prompt's shutdown rule corrected twice from what the runs showed; damaged answers repaired at the second ask | the PM's runs under `out/` (`docs/notes/bean-java.md`) | done |
| Not checked by the run | the application is not started; swapped constructor arguments, a reference replaced by a new instance, shutdown of a class from a jar, an unnamed literal constructor argument | stated in both reports and in the contract's limits | open |
| Not built | signatures of classes that come from jars (beans of framework classes are moved without them, or stay in the XML) | to decide after real projects | open |

## Status — 2026-12-11, the port shows the LLM what the framework members a class uses hold and do (v2.1z-dw)

The user, reading the files of a converted company project: a framework util's separator constant decompiles to
`"|"`, and the class the LLM rewrote tokenises with `","` ("해당 class 파일을 던져주고 decompile해서 보라고
알려줘야하나?"). Cause: the port's prompt held only `javap -public` signatures (no constant value, no body), the
port's LLM has no tools, and the rewrite compiled. Now sbmig reads the framework's class files itself and puts the
constant values and the bytecode of the members the class uses into the question; what it cannot show it names, and
the prompt demands an assumption line for it. No decompiler, no new dependency, no company setting to change.
Contract `docs/INTERFACES.md` "v2.1z-dw", rules `docs/FW-CONVERT.md` 3.9, hand-over
`agent-doc/21-framework-port.md`, notes `docs/notes/fw-convert.md`.

Measured with real models on a made-up framework: every answer was compiled WITHOUT the framework jar and run
against the original's outputs; two models, two runs each per row.

| Measurement | What the prompt held | Behaviours equal to the original |
|---|---|---|
| 1, before building (8 behaviours of one util) | signatures only, the prompt before | 3 of 8 in all four runs; each wrote `","` |
| | the prompt before with a stricter rule | 2 to 3 of 8 |
| | constant values | 4 to 5 of 8 |
| | constant values and the bytecode of the called methods | 8 of 8 in all four runs |
| 2, the built modules (11 behaviours: a base class chain, a call into another framework type, a static table, Korean literals, one ending in a blank; class files of Java 8 and of Java 17) | the prompt before | 1 to 2 of 11 in four runs, three answers did not compile, one refused |
| | the built prompt | 11 of 11 in all eight runs |
| 2 again, after the first and after the third fix round | the built prompt | 11 of 11 in all eight runs, both times; the final code gives the same text byte for byte |

| Item | What | Evidence | State |
|---|---|---|---|
| Constant values | `public_signatures` asks `javap -public -constants`; a JDK 8 `javap` prints a backslash raw, so it is asked for signatures without values | `tests/port/test_signatures.py` (JDK 8 and 21) | done |
| Member bodies | `used_members`: the methods the source calls, constructors, the static initializer, what those bodies call (same type to depth 3, another framework type to depth 1), superclasses and superinterfaces to 3 levels; a member that does not fit the budget is named, never cut | `tests/port/test_members.py` (real `javap`, five JDKs under `LC_ALL=C`) | done |
| Strings | a value is the class file's constant-pool entry at the index `javap` names, never `javap`'s printed text (it trims trailing blanks and escapes differently per version); one literal rendering, look-alike blanks escaped | `tests/port/test_members.py`; the reviewer's jars re-run on JDK 8 and 21 | done |
| Proven text or nothing | a class file is read and checked before `javap` sees it (no control character in text `javap` prints raw, member names are identifiers, annotations parsed); a child's output is believed only when every class in it carries the checked bytes' checksum at its fixed place and the class file's members in order; a member's name comes from the class file; otherwise the type is named `Simple.*`, not shown | `tests/port/test_members.py` (hand-made class files: a checksum forged through SourceFile, a fake end record, a member name with line breaks, a `Signature` naming another method, hostile annotations) | done |
| Uploaded input | one deadline for the call in every phase, linear scans, caps on jar size, entries, children and output; a class with a multi-release twin and two types of one simple name are told apart | `tests/port/test_members.py`; the reviewer's hostile jars | done |
| Prompt | `PortRequest.members`, one section after the signatures, rule 6 (shown facts exactly; an assumption line per member not shown); without members the message is byte for byte the earlier one | `tests/port/test_ask_members.py` | done |
| Step, settings, record | `convert.port_bodies`, `convert.port_bodies_max_kb`; one call per class, reused by the second ask; an INFO line; `members_not_shown` in the row of a taken class | `tests/loop/test_port_step_members.py`, `tests/loop/test_port_members_border.py` | done |
| Reports | one line below a class's assumptions in both renderings, only when a member could not be shown | `tests/report/test_port_members_report.py` | done |
| Fixtures on real Maven | `fw-convert-port` and `fw-convert-outside` pass with the section in the prompt | `scripts/e2e.py --only fw-convert-port,fw-convert-outside` on the final code: both `exit=0 build=ok`; the logs hold `framework members shown=` for eight classes, none hidden | done |
| Review | pass 1: the first build quoted `javap`'s trimmed text as exact whenever one string of a class held an apostrophe or an emoji, and the source scan was quadratic; pass 2: the checksum proof could be forged by a class file's own text; the PM's probe: the new pre-check was quadratic (131 s, then 0.18 s); pass 3: a crafted `Signature` moved a body under another method's name, and an honest class of 120 annotated methods was hidden whole; the PM ran the reviewer's reproductions and its 22,667-case fuzz on the final code | the reviewer's reports under `out/` (`docs/notes/fw-convert.md`) | done |
| Not checked by the run | the rewritten class is not run against the original; the numbers above are for two public models, not for the company's model | stated in the contract's limits and in the reports' check list | open |
| Honest classes only named | the pre-check names instead of showing: 0 of 1,890 classes of three plain Java libraries, 6 of 8,325 of one large one, about 1 to 5 % of three jars with Kotlin classes (JDK 21 `javap`); on a JDK 8 `javap` nearly every class with a `"\n"` string | the PM's measurement on real jars | open |
| Not built | bodies in mode `adapt`, in the fix loop and in the bean-java step; a decompiler; anything for a framework jar that exists only as bytes read from the repository | to decide after real projects | open |

## Status — 2026-12-11, the port finds the framework jar under its declared classifier, and a run that read nothing says so (v2.1z-dx)

The user sent the report of the real conversion behind v2.1z-dw: the LLM had written that it assumed the separator's
value, and had guessed return types as well. Nothing of the framework had reached the question. The same project
shape, made up (`fw-convert-port` with the framework declared at a version that the local repository holds only as
`<a>-<v>-RELEASE.jar`, the JDK given only through `JAVA_HOME`), run on real Maven with both codes:

| Code | `framework.notes` of `convert/carry.json` | Log of the port step |
|---|---|---|
| v2.1z-dw (the commit before) | `no jar found under its artifact name or coordinates` | every class `framework members shown=0 not_shown=0 chars=0`, no other line |
| v2.1z-dx | `no plain jar found; the local repository holds …-RELEASE.jar (declared classifier), which the port reads for signatures` | `framework jars on disk=1 javap=found`; the six classes `shown=2 … 6`, the same counts and characters as the fixture with a plain jar |

| Item | What | Evidence | State |
|---|---|---|---|
| Classifier jar | a jar the local repository holds under the classifier a pom declares is handed to the port's readers; the carry's decisions do not change | `tests/fwconvert/test_owncarry.py`, `tests/fwconvert/test_port_plan.py`; `tests/port/test_classifier_jar_border.py` (real JDK: from the pom to the constant's value and the method's body) | done |
| Coordinates as a path | a groupId with an empty segment and an artifactId or version with a separator are not looked up in the local repository (review: `.some.folder` became an absolute path, also in the plain-jar lookup) | 21 cases with a jar planted where the unguarded path lands; 20 fail without the guard | done |
| The build's JDK | `build.java_home`, else `JAVA_HOME` of `build.env`, else of the environment | `tests/loop/test_port_step_unread.py`; the run above had only `JAVA_HOME` | done |
| A run that read nothing | log line, `facts_unread` in the record, `ConversionInfo.port_facts_unread`, one line at the top of the port section of both reports; byte for byte without it | `tests/loop/test_port_step_unread.py`, `tests/loop/test_port_members_border.py`, `tests/report/test_port_members_report.py` (goldens unchanged, a report.json without the field renders as before) | done |
| A type in none of the jars | a requested type that no given jar holds (counted as the framework's, living in another library) is named `Simple.*` after `Not shown:` and in the row; before, the class was asked without a word and its row looked complete | `tests/port/test_members.py` (beside a shown type, every type absent, one simple name in two packages, the caps); the reviewer's reproduction with a real JDK | done |
| Static and wildcard imports | the readers are asked for the class behind `import static Type.MEMBER` and `import static Type.*`, and for the classes of a plain `import pkg.*` that the source names, decided by the jars' class lists and only on evidence in the source's own import lines (`resolve_types`); a wildcard candidate is refused when the source means that simple name differently (imported by name from elsewhere, a project class of the same package, declared in the source, held by two wildcard packages); before, such a class was asked without a fact (present since v2.1z-dp) | `tests/port/test_members.py`, `tests/port/test_import_forms_border.py` (real JDK), `tests/loop/test_port_step_types.py`, `tests/fwconvert/test_port_plan.py` | done |
| Static and wildcard imports on real Maven | a copy of `fw-convert-port` whose classes reach the framework through `import static Type.*`, `import static Type.member` and `import pkg.*` | the commit before: those three classes `framework members shown=0 not_shown=0 chars=0`; now `shown=2` each with the characters of the plain-import fixture (1678, 849, 849), `exit=0 build=ok` | done |
| Fixtures on real Maven | `fw-convert-port` and `fw-convert-outside` unchanged by all of it | `scripts/e2e.py --only fw-convert-port,fw-convert-outside`: both PASS on the final code; `framework jars on disk=1 javap=found`, eight classes with the member counts and characters of v2.1z-dw | done |
| Review | pass 1: a part that starts with a Windows drive letter still left the repository (the plain lookup had no guard at all before); a NUL raised out of a function that promises not to; the report line said "every rewrite below" for a step that kept nothing; the note promised a read; and the case this increment had left silent, jar and `javap` present but the type in none of the jars; pass 2: the fixes hold, and a class that reaches the framework only through a static or a wildcard import was asked with nothing shown (the names handed to the readers were imports as written); pass 3, on the first build of `resolve_types`: three wrong facts (an absent nested type resolved to its outer class; a wildcard took a framework class where the source meant its own class or a field of that name) and an expansion without a bound; pass 4: the rewritten rules hold for those, and what the source's text cannot show is listed in the limits (an inherited member type, a type parameter, a lambda parameter, an array-form declarator, an enum constant) | fixed by the three implementers after each pass; the reviewer's scripts `r1` to `r15` under `out/scratch/portbody/dx-review/` | done |
| A jar that no file holds | not downloaded: the conversion's own build never asks Maven for the framework (the made-up classifier artifact of the run above was never requested), so the jar must be there from an earlier build | the run then says `facts_unread: no-jar` | open (the user's next run tells whether it is needed) |
| A version the tree cannot resolve | no lookup, no guess (`no version to look it up by`) | unchanged | open |
| Packages from a classifier jar | not taken: the project keeps recognising framework classes by configured packages or by name | stated in the contract | open (the user decides) |


## Status — 2026-12-14, a framework jar that no file holds is fetched from the build's repositories into the run folder (v2.1z-dy)

The real environment behind v2.1z-dx: the project declares the framework's modules with a `<classifier>`, the
repository holds only `<a>-<v>-<classifier>.jar`, and the converting machine's local Maven repository does not hold
that version at all (a conversion never builds the original project). v2.1z-dx then said
`framework jars on disk=0` and `facts_unread: no-jar`. The repository lookup the conversion already used took a
classifier and was never given one; it now is, and the jar it returns is kept as a file of the run folder.

| Item | What | Evidence | State |
|---|---|---|---|
| `framework_types` asks for a file | `ConvertOptions.jar_file` `(g, a, v, classifier)`; the plain jar read as bytes gets a file, a declared classifier with no local file is fetched; a returned path is accepted only as a regular file under the size cap; with `jar_file=None` the result is HEAD's | `tests/fwconvert/test_owncarry.py` | built |
| The closure writes the file | `<run dir>/convert/fwjars/<g>/<a>-<v>[-<classifier>].jar` through the existing `RepositoryLookup.jar_bytes`; only a zip; temporary name then `os.replace`; reused within the run; `FW_FETCH_MAX_FILES` 60, `FW_FETCH_MAX_TOTAL_BYTES` 256 MB; one INFO line per jar, fetched or not, with no credential; on only when `convert.port` and `convert.carry_own` are on | `tests/loop/test_fwfetch.py` | built |
| The chain | a pom with `<classifier>RELEASE</classifier>`, an empty local repository, a local HTTP server holding only the classifier jar, settings of the real shape (mirror `external:http:*,!some-id`, an active profile with two `http://` repositories), the real lookup: the constant's value and the method's body reach the readers; the file lies under `convert/fwjars/`; the local repository stays empty | `tests/port/test_fetched_jar_border.py` (real JDK) | built |
| No download of a run | the fetched files reach no archive a person downloads: the result ZIP walks only the project tree, the admin page's log ZIPs take fixed members, `logs/` and top-level text files, the file route serves `runs.SERVED_FILES` only | `tests/loop/test_fwfetch.py::test_the_fetched_jars_reach_no_downloaded_archive` | built |
| Central without a mirror | the real lookup reached the server with the real settings shape (both profile repositories collapse into the mirror); Central (`https`) is outside `external:http:*` and is asked directly; a jar download that times out marks no address dead (only the version and pom lookups do), so a dead Central costs `build.repository_timeout_seconds` per read of every jar request | `tests/port/test_fetched_jar_border.py` | open (measure on the company PC) |
| Bounds on asking (review round 1) | per run at most `FW_FETCH_MAX_ASKS` 120 lookup calls and `FW_FETCH_MAX_SECONDS` 180 s inside them (the fetcher's own calls only: the carry's plain-jar request to each repository, as before this increment, is not bounded by it); at most `CLASSIFIERS_MAX` 8 declared classifiers per `g:a` (note `<g>:<a>: <n> more declared classifiers not looked at`; the cap and the note apply only when `jar_file` is given, so `jar_file=None` stays HEAD's value for value); an answer over 64 MB is `too large`; before: 300 declared classifiers made 903 requests | `tests/loop/test_fwfetch.py` (asks cap, time cap with a fake clock, too large), `tests/fwconvert/test_owncarry.py` (10 and 8 classifiers) | built |
| The local repository first (review round 1) | a name the local repository holds in any form is never fetched (`the local repository holds that name as a link, not used`, or a folder, a file, a special file); before, a linked local jar came back through the lookup's local fallback as "fetched from the repository" | `tests/loop/test_fwfetch.py` (four forms; the reviewer's case through the real lookup) | built |
| Paths (review round 1) | values are ASCII coordinate characters only (no Unicode format character; the group id's first segment no Windows device name, review round 2); a refused value names `<g>:<a>` when both pass the character rule; every key a cap stops has its own log line (review round 2); reuse only under the exact name (`name taken` on a case-insensitive file system); no write follows a link, checked again after `os.replace` | `tests/loop/test_fwfetch.py` | built |
| The pipeline's border | `_carry_plan` passes `jar_file`, and the port step logs `framework jars on disk=1` (before, no test failed when the two pipeline lines were removed) | `tests/loop/test_fwfetch.py` | built |
| Central that never answers | the chain test parametrized: Central closed or silent (timeout 1 s) | `tests/port/test_fetched_jar_border.py` | built |
| One slow request | bounded by the per-read timeout and the 20 MB cap, not by a deadline; the 180 s budget is checked between requests | stated in the contract's limits | open |
| Time budget in artifact order (review round 2) | after many misses on a slow repository, later jars are not asked, each with its own `out of time` line | stated in the contract's limits | open |
| Last race window of the write (review round 2) | a party that can already write inside the run folder can swap the group folder at the open; no `dir_fd` code (no Windows form); the real path is checked again after `os.replace` | stated in the contract's limits | open |
| Real Maven run | the fixtures `fw-convert-port` and `fw-convert-rootless` (the jar in the local repository: no fetch) end as before, `framework jars on disk=1`; a whole run with the jar only in a repository | `scripts/e2e.py --only fw-convert-port,fw-convert-rootless`; the fetch itself only in `tests/port/test_fetched_jar_border.py` | built (fixtures); open (the user's run) |
| A version the tree cannot resolve | no lookup, no guess (`no version to look it up by`) | unchanged | open |
| Checksum | the fetched bytes are not checked against a checksum file; the readers treat every jar as hostile | stated in the contract's limits | open |
| Packages from a classifier jar | not taken, fetched or local | unchanged | open (the user decides) |

## Status — 2026-12-14, the wall between the upgrade's parts looks for an imported file where the pipeline put it (v2.1z-dz)

A real upgrade run on a project of the company shape (no root pom, a war module whose pom sets `sourceDirectory`,
web root `WebContent`) stopped before writing anything: the wall said the generated application class would import
context files that do not exist after the upgrade. The plan was right and the wall looked in the wrong folder.

| Item | What | Evidence | State |
|---|---|---|---|
| The stop, reproduced | a made-up project of that shape gives the same sentence, one problem per moved context file, with and without a generated root | `tests/fwupgrade/test_source_dir_layout.py` | built |
| The wall asks the pipeline | `UpgradeResult.app_resource_roots` records the resource folders of every application class written; `check_result` looks only there (a hand-made result: its module rows through `_resource_roots`) | the same file | built |
| Still a wall | a really missing import, a moved file another edit removes, a file only another module or the tree root holds: stopped | the same file | built |
| The record is believed only inside the class's module (review) | a recorded folder whose innermost module row is not the class's own module (a sibling, a nested child) is ignored and the module's own folders are used; a test pins that the record and the module rows agree on the pipeline's results | the same file | built |
| The result runs | `APP/` built offline with real Maven, `java -jar` on the war, the JSP answered through the dispatcher | the file's integration test | built |
| A pom that declares `<build><resources>` | the resource folders come from the rules only; with `<resources>` on `src` and no `webResources` the moved files are packaged at a sub-path and the application does not start (measured) | `docs/INTERFACES.md` v2.1z-dz Limits | open |
| A context file under `sourceDirectory` | called `outside-module`: the datasource and the core beans stay in the XML | measured | open |
| Moved files packaged twice | with `webResources` copying `src` | measured, harmless | open |
| The steps after the upgrade on this layout | `sbmig/beanjava/survey.py` and `sbmig/loop/layout_facts.py` name `src/main/java` / `src/main/resources` themselves | read, not run | open (measure next) |
| The real run | the user's run on the fixed code | not run yet | open (the user) |

## Status — 2026-12-14, the steps after the upgrade read the layout where the pom and the upgrade's record put it (v2.1z-ea)

After the wall fix the whole upgrade run was measured on a made-up project of the same shape (a war module whose pom
sets `sourceDirectory`, web root `WebContent`, `webResources` copying `src`). The run succeeded and the result
started, but the reader was told four wrong things, on this layout only: a missing `web.xml` the upgrade had removed
on purpose, a bean step that never saw the project's classes, an unresolved context file left unnamed, and
properties rows naming a moved file by its old path.

| Item | What | Evidence | State |
|---|---|---|---|
| The `web.xml` the upgrade replaced is not missing | the packaging check follows the file: a `descriptor` entry whose source the upgrade removed and replaced is not missing; a second module's `web.xml` is still compared; nothing changes outside an applied upgrade | `tests/analyze/test_packaged_upgrade.py`, `tests/loop/test_packaging_check.py`; measured: `descriptor` found 1, state `ok` | built |
| The bean step reads the pom's source folder | `build/sourceDirectory`, else `src/main/java`, through one rule (`sbmig/fwupgrade/modules.py` `source_dir`; the upgrade's two private copies removed); the signatures and the class checks see the project's classes | `tests/beanjava/test_source_folders.py`, `tests/loop/test_beanjava_source_dirs.py`; measured: the prompt holds `LedgerDao` and `EntryFormatter` instead of "none found" | built |
| Unresolved locations named | English always, Korean when the step is `applied` (sub-section 「찾지 못한 XML 위치」): 10 shown, then a count; `BeanJavaInfo.unresolved_locations` holds up to 50 plain names (at most 200 characters of path characters, the `classpath:` / `classpath*:` prefix optional: `ctx.xml` and `/WEB-INF/ctx.xml` too), masked; any other location is only counted (`unresolved_unnamed`), and the list's tail is that count plus the names past 10 | `tests/report/test_beanjava_unresolved.py` | built |
| Properties rows after a move | the row names the moved file's final path and a line of that file (or none); `UpgradeInfo.moves` holds the pairs; `application.properties` matched by the deepest module folder | `tests/report/test_handover_moved_properties.py`; measured: `db.*` rows at `DEV/src/main/resources/applicationContext.xml:23` to `:26` instead of the old path | built |
| Default layout unchanged | goldens, fixture expectations and tests of the default layout as before | the implementers' runs | built |
| The fixture | `fw-upgrade-eclipse`: the measured project, `expected.json` describing the fixed run | `scripts/e2e.py --only fw-upgrade-eclipse` | built |
| Whole suite | every test of the repository on the final tree | 17,472 passed, 2 failed, 1 skipped: the two failures were the new fixture's replay answer missing from the parse golden (`tests/fix/data/replay_parse_golden.json`); with the entry added that test file passes (120) | built |
| Real Maven | `fw-upgrade-basic`, `fw-upgrade-reactor`, `fw-upgrade-rootless`, `fw-upgrade-decorated`, `fw-upgrade-txmanagers`, `fw-upgrade-beanjava`, `fw-upgrade-eclipse`, `spring-xml-beanjava`, `fw-convert-beanjava` through `scripts/e2e.py` | all nine `expect=PASS` | built |
| `classpath:` files in folders the pom puts on the classpath, and where the upgrade moves context files on a pom with `<build><resources>` | today `outside-module` (datasource and core beans stay in the XML, the bean step skips the file) and a sub-path that does not start; one later increment decides both | `docs/INTERFACES.md` v2.1z-ea Limits | open |
| Moved files packaged twice | with `webResources` copying `src` | measured, harmless at start | open |
| The Korean heading of the bean step's files | listed under the files changed to fix build errors | read in the report | open |
| The real run | the user's run on the fixed code | not run yet | open (the user) |

## Status — 2026-12-14, what a framework run says about Ehcache 2 is true (v2.1z-eb)

A company run of a framework project showed the requester the general Ehcache 2 notice: replace the library, rewrite
`ehcache.xml`, drop `net.sf.ehcache`. The framework's cache manager runs on that library, so the advice would have
broken the framework's cache. The notice had fired from a declared dependency alone.

| Item | What | Evidence | State |
|---|---|---|---|
| The library stays | in a framework run (the reduced scope and the upgrade) the advisory `ehcache2` is taken out at analysis (`Orchestrator._framework_kept_out`, journal `framework_libraries_kept`), so no reader tells the requester to replace Ehcache 2, rewrite `ehcache.xml` or remove `net.sf.ehcache` and no end-of-life count includes it; one hand-over line, read from the final tree, says the framework's cache manager runs on it, right after the advisory items (Korean 「확인해 주세요」, English "From here on, your team" and "Manual follow-ups"); `sbmig analyze` makes the same cut, except when the configured way is the conversion | `tests/loop/test_framework_libs_step.py`, `tests/report/test_framework_libs_ko.py`, `tests/core/test_cli_analyze_framework_libs.py` | built |
| Spring's adapter named precisely | the files that reference `org.springframework.cache.ehcache` in Java or hold a Spring XML bean of that package (`sbmig/analyze/framework_libs.py` `adapter_uses`, XML read first through the upgrade's `sbmig/fwupgrade/contextxml.py`, then Java, each kind on its own budget of 4000 files / 64 MiB, 5 paths shown per kind; a file over 4 MiB is searched as bytes for the package name and is unchecked only when it holds it; a scan that could not check every file adds "Not every file of the project could be checked for that package"; an upgrade that stopped midway adds its own clause, "The upgrade stopped midway, so the files were checked as it left them"), what happens (Java: does not compile; XML: the application does not start) and what to do (replace the project's own beans of that package); none named, no sentence | `tests/analyze/test_framework_libs.py` (hostile XML, links, caps) | built |
| The fix-loop hint | for a framework run the note section `fix-loop: ehcache2` is replaced by its framework form (keep the library and every `ehcache.xml`; the smallest change that compiles for the adapter) and in other note lines only the clause naming `net.sf.ehcache` is dropped (`FixContext.framework_libraries`, `framework_note_body`); a known library without its own wording gets `generic_fix_note`; the knowledge files are unchanged | `tests/fix/test_framework_libs_prompt.py` | built |
| How it is known | `framework.runs_on` (`config/default.yml`), library names only, default `[ehcache2]`; `[]` or `null` = today's behaviour byte for byte; a name sbmig does not know (an advisory id included) changes nothing and is logged once as a WARNING; a known library without its own wording gets the generic line | `tests/analyze/test_framework_libs.py` | built |
| Not a framework run | every report, golden, fixture expectation and hint as before; the conversion keeps the general notice (its result holds no framework artifact) | whole runs before and after, `report.md` and `errors.md` equal after masking: `boot2-cloud-legacy` (`en`, `ko`), the unchanged `fw-upgrade-eclipse` (`ko`) | built |
| Measured | a scratch copy of `fw-upgrade-eclipse` declaring `net.sf.ehcache:ehcache` and holding one `EhCacheCacheManager` bean: the line names `DEV/src/main/resources/applicationContext.xml` (the path after the upgrade) as a Spring XML bean class with which the application does not start | the implementer's whole run | built |
| Whole suite | every test of the repository on the final tree, run alone | 17,532 passed, 1 skipped | built |
| Real Maven | `fw-direct`, `fw-parent`, `fw-transitive`, `fw-transitive-note`, `fw-build-error`, `fw-pom-ms949`, `fw-floor-refused`, `fw-upgrade-basic`, `fw-upgrade-reactor`, `fw-upgrade-rootless`, `fw-upgrade-decorated`, `fw-upgrade-txmanagers`, `fw-upgrade-beanjava`, `fw-upgrade-eclipse`, `fw-convert-basic`, `boot2-cloud-legacy` through `scripts/e2e.py` | all sixteen `expect=PASS` | built |
| A folder the workspace's listing cannot list | below the project's root it is not seen by the scan and nothing says so (`unreadable-tree` is the root only) | `docs/INTERFACES.md` v2.1z-eb Limits | open |
| An automatic replacement of Spring's adapter bean | not built, not asked | `docs/INTERFACES.md` v2.1z-eb Limits | open |
| The advisory `hibernate-ehcache` | it also tells a requester to change an Ehcache 2 `ehcache.xml`, and a framework run shows it unchanged | the review | open (not built, not asked) |
| Ehcache 2 outside a framework run | a conversion run and a project that is not a framework project got the general notice whatever the project uses (only Spring's adapter must change); the notice now says which case the project is in | `docs/INTERFACES.md` v2.1z-eg, the status section of v2.1z-eg below | built (v2.1z-eg) |
| The real run | the user's run on the fixed code | not run yet | open (the user) |

## Status — 2026-12-14, the conversion carries the classpath files nothing names (v2.1z-ec)

A measurement on a converted copy of a framework fixture: the cache configuration, the logging configuration, a
properties file a class reads itself and an XML a class loads by name were in neither the result nor its war, and no
report named them; the started application ran without its named caches and with Boot's log format. The four files
added by hand to the same war were all read. Contract `docs/INTERFACES.md` "v2.1z-ec", rules `docs/FW-CONVERT.md` 3.8
"Other classpath files".

| Item | What | Evidence | State |
|---|---|---|---|
| The carry | every regular file of the project's classpath folders (`…/src/main/resources`, `WEB-INF/classes`, a `src` folder that is a Java source folder of the class carry) is carried byte for byte to the same classpath path of the boot module, accounted for by another part (bean and properties files, the converters' inputs, the datasource step's files, `web.xml`, `.class` / `.jar`, a `.java` file the class carry judged) or named by one row; none is silent (`sbmig/fwconvert/rescarry.py`, called by the context carry) | `tests/fwconvert/test_ctxcarry_resources.py`, `tests/fwconvert/test_pipeline_resources.py` | built |
| The nine reasons | `resource:excluded`, `collision`, `too-large`, `limit`, `unreadable`, `backup`, `mapper`, `datasource-copy`, `skipped-folder`; at most 1,000 rows per reason, exact numbers in the record and the reports' group headers | the same tests (links, special files, a huge sparse file, ten thousand files, case-only clashes, a file / folder clash, a non-UTF-8 name) | built |
| Knowledge | caps `limits.max_resource_kb` 8192, `max_resources` 5000, `max_resources_mb` 64, `max_resource_rows` 1000; section `resources` (`excluded` with Boot's configuration names, `META-INF` registrations and Boot's public folders; `logging`; the mapper lists) in `knowledge/fwconvert/context_beans.yml`; a missing key takes the shipped value | `test_a_table_without_the_section_takes_the_shipped_one_and_an_empty_list_means_none` | built |
| Reports | both renderers: the count line with the names, the logging sentence once, the values sentence that covers these files, one group per reason, and one sentence in place of "reads by itself" for what is still not carried; the hand-over names the kind 「클래스패스 파일」 | `tests/report/test_convert_resources_report.py`, the carry report goldens (only the replaced sentence changed) | built |
| Record | `ConversionInfo.carried["resources"]`, `carried_resources` (200 paths), `carried_logging`, `own_left_listed`; exact `own_left_counts` / `own_left_total`; `convert/carry.json` `resources`; journal `convert_carry` `carried.resources` | `test_the_record_holds_paths_and_counts_and_no_value`, `test_capped_rows_keep_exact_counts_in_the_record` | built |
| No value | no content of a carried file in a row, the journal, a log line or a report | a marker-string test; the whole runs: no made-up password in `report.md`, the journal, `sbmig.log`, `carry.json` | built |
| Fixture | `fw-convert-rootless` gains a cache configuration, a logging configuration, a properties file and a `rules/` XML two carried classes read, and one `application.properties`; `expected.json` pins `carried.resources` 4, `counts.resource:excluded` 1, the four files in the war and `application.properties` absent | real Maven, `expect=PASS` | built |
| Started | whole runs in `ko` and `en` through real Maven; the war started with `java -jar` for 45 seconds read all four files (named caches, codes and rules loaded, every log line in the carried format) | the implementer's runs | built |
| Nothing else changes | a run that does not convert, `convert.carry_own: false`, and classpath folders with nothing else: the same project (the record gains `carried.resources: 0`); `fw-convert-basic`, `-beans`, `-webxml`, `-port`, `-beanjava`, `-outside` pass with their expectations unchanged | real Maven, `expect=PASS` | built |
| Review: the password file (blocker) | the build-output copy of the datasource step's password file (`WEB-INF/classes/jdbc.properties` beside a `.class`) was carried into the result and the war, and a renamed copy (`jdbc.properties.orig`) too. Now a classpath path another part accounted for is taken at every classpath folder (no row), and a file with the bytes of a password file is a `datasource-copy` row whatever its name | the reviewer's reproductions re-run: `PASSWORD IN RESULT: []` in every case; `test_a_build_output_copy_of_the_password_file_is_never_carried`, `test_an_accounted_path_is_taken_at_every_root`, `test_a_renamed_copy_of_the_password_file_is_a_datasource_copy_row`; the 16 new tests fail on the code before the fix | built |
| Review: nothing dropped silently | a folder skipped by its name inside a classpath folder is a `skipped-folder` row; a `.java` file outside the class carry's source folders is carried (one inside them it did not judge is a `limit` row); the `backup` count is regular files | `test_folders_pruned_by_name_inside_a_classpath_folder_are_rows`, `test_a_java_file_the_class_carry_did_not_judge_is_a_classpath_file`, `test_the_backup_row_counts_regular_files_only` | built |
| Review: placement and the module's classes | files of folders that are not build output first, shallow paths first (a build-output copy never wins a clash, the caps drop the deepest files); the module's classpath is its resources and its classes, so a file at a package folder of a class is a `collision` (a project with such a file failed its build before and builds now) | `test_a_build_output_file_never_wins_a_file_folder_clash`, `test_the_limit_drops_the_deepest_files_first`, `test_a_file_where_a_package_folder_or_a_class_of_the_module_is_is_a_collision`; the reviewer's package-clash project: `build=FAIL` before, `exit=0 build=ok` after | built |
| Review: sentences and small fixes | `collision` covers a file / folder clash in both languages; the Korean logging sentence no longer repeats that the application was not started; `WEB-INF/classes` matched as path segments; an unused report helper removed | `test_the_collision_sentences_cover_a_file_folder_clash_and_the_new_reasons_read_well`, `test_the_korean_logging_sentence_does_not_repeat_the_not_started_paragraph`, `test_a_folder_ending_in_webinf_classes_is_no_root_unless_it_is_that_folder` | built |
| Review 2: a file that looks like the password file (blocker) | the resource step never carries a file that looks like the datasource's password file: besides the files the datasource step names and their byte-equal copies, a properties file that DEFINES a key the datasource settings took a secret from is never carried, whatever its name, folder or value (the scan may have taken the value from a stale twin with another name); it is a `datasource-copy` row. The datasource step's own choice of file and the generated settings do not change | `tests/fwconvert/test_ctxcarry_resources.py::test_a_file_that_defines_the_password_key_is_never_carried` (under its own name and another), `tests/fwconvert/test_ctxcarry_resources.py::test_the_scan_names_the_secret_keys_and_never_their_values`, `tests/fwconvert/test_ctxcarry_resources.py::test_the_reviewers_blocker_tree` (the reviewer's tree, `tests/fwconvert/data/resources_blocker/`: no password in the output, the `datasource-copy` row); the reviewer's tree converted: `MARKER IN RESULT: []` (the real `jdbc.properties` had been carried while the scan named a stale `WEB-INF/classes/jdbc-old.properties`) | built |
| Review 2: `datasource-copy` at a datasource file's path | an other-bytes file at a datasource file's classpath path in another folder is a `datasource-copy` row (it was silent); an equal-bytes copy stays without a row; the reason's sentences cover the three cases (same bytes, the same password key, the same classpath path in another folder) and the Korean one no longer says 「한 번 더」 | `tests/fwconvert/test_ctxcarry_resources.py::test_a_build_output_copy_of_the_password_file_is_never_carried` (other bytes now a row), `tests/report/test_convert_resources_report.py::test_the_collision_sentences_cover_a_file_folder_clash_and_the_new_reasons_read_well` (the new sentences; the Korean title 「DB 접속 설정 파일로 보이는 파일」) | built |
| Review 2: Maven's default excludes | what Maven's resource copying never packages is not a classpath file: a file or folder named like one of Maven's default excludes (`.DS_Store`, `*~`, `CVS`, `.svn`, `.git`, …; the list is knowledge, in the `resources` section; exact since review 3) is neither carried nor named, and gets no `skipped-folder` row; `skipped-folder` rows remain for the other pruned names | `tests/fwconvert/test_ctxcarry_resources.py::test_maven_default_excludes_are_neither_carried_nor_named` (`.DS_Store`, `codes.properties~`, `#notes#`, `._x`, `SCCS/` and `CVS/` in 300 package folders: 0 rows; `node_modules` keeps its row), `tests/fwconvert/test_ctxcarry_resources.py::test_the_name_matcher_is_linear_and_exact`, `tests/fwconvert/test_ctxcarry_resources.py::test_folders_pruned_by_name_inside_a_classpath_folder_are_rows` (no `CVS` row) | built |
| Review 2: a source root that is the project root | a class-carry source root that is the project root itself (`""`) no longer turns every `.java` file into a `limit` row | `tests/fwconvert/test_ctxcarry_resources.py::test_a_source_root_at_the_project_root_does_not_turn_java_files_into_limit_rows`, `tests/fwconvert/test_ctxcarry_resources.py::test_a_java_file_the_class_carry_did_not_judge_is_a_classpath_file` (the `limit` row only past `owncarry.JAVA_CAP`) | built |
| Review 3: the URL and user keys | a file that defines the URL or user key a secret came from (a password in the URL, user information in the URL, a user value that is not a plain name) is never carried, like one that defines the password key | `tests/fwconvert/test_ctxcarry_resources.py::test_a_file_that_defines_the_url_or_user_key_a_secret_came_from_is_never_carried` (three routes, on the reviewer's tree shape; each fails when its branch of the scan is removed) | built |
| Review 3: keys written with an escape | a file under 1 MB is always read as properties text, so a password key continued over two lines, with an escaped dot or with a unicode escape is found; over 1 MB only a key written plainly is found (a limit) | `tests/fwconvert/test_ctxcarry_resources.py::test_a_password_key_written_with_an_escape_is_found` (three forms), `tests/fwconvert/test_ctxcarry_resources.py::test_over_one_megabyte_the_plain_key_name_is_still_required`; the reviewer's battery: the three forms give the `datasource-copy` row and no password in the result | built |
| Review 3: Maven's default excludes, exactly | the two lists are exactly the default excludes of the library Maven's resource copying uses, read from its jar: a FILE named like a name pattern and every file below a FOLDER of the folder list are neither carried nor named; a folder named like a name pattern keeps its files; `.gitignore`, `.gitattributes`, `.gitmodules`, `.hgignore`, `.make.state` and the like are classpath files again | `tests/fwconvert/test_ctxcarry_resources.py::test_the_default_excludes_are_exactly_plexus_utils_3_6`, `tests/fwconvert/test_ctxcarry_resources.py::test_maven_excludes_files_and_folders_as_plexus_does`, the adjusted `tests/fwconvert/test_ctxcarry_resources.py::test_maven_default_excludes_are_neither_carried_nor_named` | built |
| Whole suite | every test of the repository on the final tree (v2.1z-ec, -ed, -ee and -ef together), run alone | 17,777 passed, 2 skipped | built |
| Real Maven | `fw-convert-basic`, `fw-convert-beans`, `fw-convert-webxml`, `fw-convert-port`, `fw-convert-beanjava`, `fw-convert-outside`, `fw-convert-rootless`, `fw-convert-pom-only`, `struts1-wired`, `struts1-webapp`, `fw-upgrade-basic`, `fw-upgrade-rootless`, `fw-upgrade-eclipse`, `ear-sibling-poms`, `sibling-aggregator-dup`, `rootless-eclipse-war`, `rootless-unlisted-module`, `company-outside-sources`, `fw-floor-refused`, `fw-floor-refused-convert`, `adf-jdev` through `scripts/e2e.py`, on the same tree | all twenty-one `expect=PASS` | built |
| A source folder with another name | a source folder the pom names with another name than `src` (`JavaSource`) is not a classpath folder for the carry: its other files are neither carried nor named | `docs/INTERFACES.md` v2.1z-ec Limits | open |
| The pom's `<build><resources>` | not read (includes, excludes, `targetPath`, filtering); a folder it adds is not a classpath folder of the carry | `docs/INTERFACES.md` v2.1z-ec Limits | open |
| A properties file a bean names through a placeholder | carried with its values, passwords included, as before this increment; the reports' values sentence says so | `docs/INTERFACES.md` v2.1z-ec Limits | open |
| The datasource step in the `sourceDirectory=src` shape | finds nothing when the context file's name is not one of its configured names | seen in review, not examined | open |
| Classes in a package folder the walk skips by name | not seen by the class carry (a `build` or `target` package folder, for example); no row says so | seen in review, not examined | open |
| The datasource step's choice per key | it keeps the first file in path order for each key, so a build-output copy can win over the source file and the generated settings hold the copy's values | seen in review round 2, left | open |
| A packaging check for the conversion | what the as-is war held is not compared with the result's war | not built, not asked | open |
| Rewriting a carried logging or cache configuration for the target line | carried as written; the reports say so for a logging configuration | not built, not asked | open |
| The real run | the user's run on the fixed code | not run yet | open (the user) |

## Status — 2026-12-15, a stopped run says why once, first, and in Korean (v2.1z-ed)

A company run of the framework conversion was refused (no root pom, two top poms). The page showed the engine's
English reason under the step bar and the same reason in Korean in the box 「사유」; the step bar drew 「취약점 조치」
as done although it never started; the Korean guide listed a Struts 1 traces note as item 1 and the stop reason as
item 2, and the requester read the note as the reason. Contract `docs/INTERFACES.md` "v2.1z-ed".

| Item | What | Evidence | State |
|---|---|---|---|
| The line under the step bar | a stopped run's line reads 「처리 불가: / 오류: 」 plus the first sentence of the server's Korean reason (`abort_reason_ko`) for every kind of run; the engine's text only when there is no Korean sentence; the same in every order of arrival, after a reload and for a run opened from 「지난 실행」; the upgrade stop's line and the stop-request lines unchanged (`abortKoFirstSentence`, `abortNoteText` in `sbmig/web/static/index.html`) | `tests/web/test_v21zed_page_stop_reason.py` (`test_journal_event_first_then_status`, `test_status_first_then_journal_event`, `test_reload_and_a_run_opened_from_the_list`, `test_the_english_text_is_never_shown_when_a_korean_sentence_exists`, `test_upgrade_stop_line_is_unchanged`; 9 of its 12 tests fail on the page before) | built |
| 「하지 않음」 for a remediation that did not start | the engine's `remediation` node update and its `graph_node_end` line carry `not_started: true` when the remediation is on but did not start (refused, stopped, user stop, dry run, `stop_after`, failed build, the chain's own return); `stream_graph` yields that node; the server copies the field into the Job-mode and past-run `node` event and reads a journal written before the field by the absence of a remediation start line; the page draws the step with the existing `skipped` look; 「마무리」 keeps its check mark | `tests/graph/test_v21zed_remediation_not_started.py` (`test_refused_at_intake_the_remediation_node_says_not_started`, `test_every_way_of_not_starting_says_so`, `test_a_remediation_that_ran_has_no_new_field`), `tests/web/test_v21zed_remediation_not_run.py` (`test_past_run_of_a_refused_run`, `test_job_mode_node_event_of_a_refused_run`, `test_in_process_node_event_of_a_refused_run`), `tests/web/test_v21zed_page_remediation_not_run.py` | built |
| The stop reason first | in a run with the flag `aborted` the 「**실행 중단**」 item(s) come first in 「확인해 주세요」 and every other item keeps its order; a guide sentence pointing at 「확인해 주세요」의 첫 항목 is rewritten to the item's new place (`_first_item_shift`); the hand-over record keeps its order | `tests/report/test_v21zed_stop_reason_first.py` (`test_a_run_refused_at_intake_says_the_stop_first_and_the_finding_second` (ADF, Struts 1, framework version), `test_adf_flag_note_points_at_the_finding_where_it_now_is`, `test_a_failed_conversion_then_a_stop_keeps_every_other_item_in_order`, `test_the_http_blocker_note_points_at_the_hand_over_line`, `test_a_failed_upgrade_lists_the_stop_first`), the updated `tests/loop/test_framework_floor_runs.py::test_both_refusal_paths_read_the_same` | built |
| R3: no "went on" under a stop | the Korean sentences about ADF traces, Struts 1 traces and an unfinished Struts 1 check say 「이 검사에서는 멈추지 않았습니다」 instead of 「변환은 계속했습니다」 / 「실행은 계속했습니다」; the English stays | `tests/analyze/test_adf.py`, `tests/analyze/test_struts1.py` | built |
| Nothing else changes | the `en` report byte for byte, `report.json`, the hand-over record, the journal apart from `not_started`, the log, `SBMIG-RESULT`, the Korean report of a run that did not stop, the box 「사유」 | ten `en` renderings (ADF, Struts 1, floor, Ant, user stop, failed upgrade, failed rewrite then stop, HTTP blocker, a whole run) identical before and after; the made-up company shape as whole runs in `ko` and `en`: `exit=3 … attn=aborted:convert-unavailable`, the stop item first, the `en` report identical | built |
| Review: the upgrade's pointer (W1) | the framework line of a run stopped by a failed or unavailable upgrade said the reason was in 「아래 항목」; it now points at the first item of 「확인해 주세요」 (`_upgrade_stopped`, `UP_REASON_FIRST_KO`); a skipped upgrade keeps 「아래 항목」 | `tests/report/test_v21zed_stop_reason_first.py::test_a_failed_upgrade_points_at_the_first_item_not_below`, `tests/report/test_v21zed_stop_reason_first.py::test_an_upgrade_that_was_skipped_keeps_the_item_below`, `tests/report/test_v21zed_stop_reason_first.py::test_the_pointer_text_is_the_framework_sentence`, the updated `tests/report/test_framework_upgrade_report.py::test_the_analysis_line_of_the_upgrade_way_agrees_with_every_outcome` | built |
| Review: the first sentence (W2) | the line under the step bar ends the Korean sentence at 「다.」 only before whitespace or the end (`/^.*?다\.(?=\s\|$)/s`), so a path holding 「다.」 is not cut | `tests/web/test_v21zed_page_stop_reason.py::test_a_path_holding_the_sentence_end_is_not_cut`, `tests/web/test_v21zed_page_stop_reason.py::test_every_known_korean_reason_is_cut_at_a_sentence_end` (every Korean reason of `test_abort_reasons_ko`) | built |
| Review: no English first in a live run (W3) | a live run shows the stop label alone (「처리 불가」 / 「오류」) from the node event until the finished status, then the Korean first sentence or, without one, the engine's text (`abortWait`, `settleAbortNote`); a finished run opened later and a user stop are unchanged | `tests/web/test_v21zed_page_stop_reason.py::test_live_run_shows_the_label_until_the_finished_status`, `tests/web/test_v21zed_page_stop_reason.py::test_a_finished_run_opened_later_and_a_user_stop_are_unchanged` | built |
| Review: 「진행하지 않은 항목」 in a stopped run (W4) | no longer says 「나머지 전환은 그대로 진행했습니다」; a run that did not stop keeps it | `tests/report/test_v21zed_stop_reason_first.py::test_a_stopped_run_does_not_say_the_rest_went_on`, `tests/report/test_v21zed_stop_reason_first.py::test_a_run_that_did_not_stop_keeps_the_sentence` | built |
| Review: the wiring check (W5) | a call counts only when it starts a statement on a line that is not a comment | `tests/web/test_v21zed_page_stop_reason.py::test_the_wiring_check_fails_on_a_commented_out_call` | built |
| Review 2: a past run in state `unknown` (W8) | the line waits for the status only while the run is live (`liveState`: `running` / `queued`); any other status settles it, so a past run in state `unknown` (no `report.json`) shows its reason at once instead of the bare label for ever | `tests/web/test_v21zed_page_stop_reason.py::test_a_past_run_in_state_unknown_shows_its_reason` (fails on the code before), `tests/web/test_v21zed_page_stop_reason.py::test_a_live_run_still_waits_for_its_finished_status` (`queued`, `running`) | built |
| Whole suite | every test of the repository on the final tree (v2.1z-ec, -ed, -ee and -ef together), run alone | 17,777 passed, 2 skipped | built |
| Real Maven | `fw-convert-basic`, `fw-convert-beans`, `fw-convert-webxml`, `fw-convert-port`, `fw-convert-beanjava`, `fw-convert-outside`, `fw-convert-rootless`, `fw-convert-pom-only`, `struts1-wired`, `struts1-webapp`, `fw-upgrade-basic`, `fw-upgrade-rootless`, `fw-upgrade-eclipse`, `ear-sibling-poms`, `sibling-aggregator-dup`, `rootless-eclipse-war`, `rootless-unlisted-module`, `company-outside-sources`, `fw-floor-refused`, `fw-floor-refused-convert`, `adf-jdev` through `scripts/e2e.py`, on the same tree | all twenty-one `expect=PASS` | built |
| An exception in the remediation chain before its first journal line (W6) | drawn as done in-process and as 「하지 않음」 from the journal | `docs/INTERFACES.md` v2.1z-ed Limits | open (seen, left) |
| A lost connection before the finished status | the line keeps the stop label without a reason until the run is opened again | `docs/INTERFACES.md` v2.1z-ed Limits | open |
| The real run | the user's run on the fixed code | not run yet | open (the user) |

## Status — 2026-12-15, a project whose web.xml runs Struts 1 is a Struts 1 project, also without Struts code of its own (v2.1z-ee)

The same company project registers the Struts 1 servlet in `web.xml` and maps 162 actions in its struts-config files,
but no class of its own uses Struts 1; the check called it traces and the run went on. The user: a project whose
Struts 1 is really in use is refused. Contract `docs/INTERFACES.md` "v2.1z-ee".

| Item | What | Evidence | State |
|---|---|---|---|
| The second way | a tree is a Struts 1 project also when a `web.xml` registers the Struts 1 servlet and the struts-config files that servlet reads hold at least one action mapping (`Struts1Inventory.by_registration`, `linked_mappings`); a registration or mappings alone, test sources only and a build dependency only stay traces; what a project gets is unchanged (stop at intake by default, exit 3) | `tests/analyze/test_struts1.py` (`test_a_registered_servlet_with_action_mappings_is_a_project_without_code`, `test_a_registration_or_mappings_alone_stays_a_trace`, `test_a_registered_project_subclass_of_the_servlet_is_still_the_code_way`, `test_a_registration_in_test_sources_only_stays_a_trace`) | built |
| The record | `Struts1Summary.basis` (`code` / `registration` / `""`, additive) and `basis` in the journal events; an old `report.json` still loads | `test_the_summary_and_the_journal_name_the_basis`, `tests/loop/test_struts1_project.py::test_an_old_record_without_basis_still_loads` | built |
| Sentences | the hand-over first line, the sizing verdict and the flag description have a second form for the `registration` way in `en` and `ko` (Korean pattern for the new line); the `code` way and every traces sentence unchanged | `tests/loop/test_struts1_project.py` (`test_a_registered_servlet_project_is_refused_and_says_why_in_both_languages`, `test_a_registered_servlet_project_under_continue_gets_the_continue_verdict`, `test_the_code_way_keeps_its_flag_text_and_records_its_basis`), `tests/analyze/test_struts1.py::test_the_registration_line_does_not_say_the_project_code_uses_struts`, `tests/report/test_report_i18n.py` | built |
| P3: an oversized struts-config | a struts-config file a registering servlet names that cannot be read (over 2 MiB; since X2 also an `OSError`), with no linked mapping, is `struts1-check-incomplete` naming the file, not traces | `test_a_registered_servlet_with_only_an_oversize_config_is_incomplete_not_a_trace`, `test_an_oversize_config_without_a_registered_servlet_stays_a_trace`, `test_an_oversize_config_beside_a_counted_mapping_is_still_a_project` | built |
| Fixture | `struts1-wired` (two WARs, one `web.xml` with `DispatcherServlet` and `ActionServlet`, 4 mappings to a library class, no Struts code): exit 3, `struts1-project` + `aborted`, `basis: registration`; no replay file (`NO_REPLAY`) | `scripts/e2e.py --only struts1-wired,struts1-webapp` in `en` and `ko`: both `expect=PASS` | built |
| `struts1-webapp` unchanged | the `code` way's reports | `en` and `ko` re-rendered from the same `report.json` with the files before and after: identical | built |
| Review: the files the servlet reads (X1) | the registration way counts only the mappings of the files a registering servlet reads (`config` / `config/<module>`, or `/WEB-INF/struts-config.xml` without `config`), resolved under that `web.xml`'s web root, each file once (`linked_mappings`); mappings only in other files and a backup `web.xml` that names the live configuration's path stay traces; the hand-over line and the verdict say the linked count, the sizing keeps the tree-wide counts | `tests/analyze/test_struts1.py::test_x1_mappings_only_in_a_file_the_servlet_does_not_read_stay_a_trace`, `tests/analyze/test_struts1.py::test_x1_a_backup_web_xml_does_not_link_the_live_config`, `tests/analyze/test_struts1.py::test_x1_the_linked_count_is_what_the_line_says`, `tests/analyze/test_struts1.py::test_x1_the_default_config_and_a_module_config_are_read_each_file_once`, `tests/analyze/test_struts1.py::test_x1_a_path_that_leaves_the_project_is_not_asked`; the reviewer's trees re-run: the backup and unread-file cases now traces | built |
| Review: "cannot tell" only for a named file (X2) | a file a registering servlet names that exists and cannot be read (over 2 MiB, an `OSError`) with no linked mapping = incomplete; a named file missing from the tree = traces, named in a sizing line (`missing_configs`, en + ko); an unread file no registering servlet names changes nothing | `tests/analyze/test_struts1.py::test_x2_a_named_file_that_cannot_be_read_is_incomplete`, `tests/analyze/test_struts1.py::test_x2_an_unread_file_no_registering_servlet_names_changes_nothing`, `tests/loop/test_struts1_project.py::test_x2_a_named_config_missing_from_the_tree_is_a_trace_that_names_it` | built |
| Review: CDATA (X3) | a `servlet-class` written in a CDATA section is read; entities are left as they are | `tests/analyze/test_struts1.py::test_x3_a_servlet_class_in_cdata_is_read` | built |
| Review: no file through a link (X4) | the walk skips linked files and folders; a named path with a link in it is not read and not counted | `tests/analyze/test_struts1.py::test_x4_nothing_is_read_through_a_link` (a config, a `web.xml`, a folder, all linked outside the project) | built |
| Review: P3's mutants (X5) | the guard "not already a project" is pinned (a code-way project with an unread named configuration keeps its bytes); the guard on a registered servlet is now equivalent and kept | `tests/analyze/test_struts1.py::test_x5_a_code_way_project_with_an_unread_named_config_keeps_its_bytes`, `tests/analyze/test_struts1.py::test_x5_an_oversize_config_with_no_servlet_and_no_mapping_stays_a_trace` | built |
| Review 2: registering servlets first (X8) | what another servlet of the same `web.xml` names never keeps a registering servlet's files from being asked: registering servlets are asked first; at most 50 values per servlet, 2,000 values resolved and 102 new paths asked per `web.xml`; a path already asked is reused, also for linking | `tests/analyze/test_struts1.py::test_x8_a_servlet_before_it_naming_the_same_file_does_not_unlink_it`, `tests/analyze/test_struts1.py::test_x8_many_values_of_a_servlet_before_it_do_not_use_up_its_lookups` (both fail on the code before) | built |
| Review 2: test gaps (X9) | a servlet without `config` reads the default file; the files of a non-registering servlet are not linked (each kills its mutant) | `tests/analyze/test_struts1.py::test_x9_a_servlet_without_config_reads_the_default_file`, `tests/analyze/test_struts1.py::test_x9_the_files_of_a_non_registering_servlet_are_not_linked` | built |
| Whole suite | every test of the repository on the final tree (v2.1z-ec, -ed, -ee and -ef together), run alone | 17,777 passed, 2 skipped | built |
| Real Maven | `fw-convert-basic`, `fw-convert-beans`, `fw-convert-webxml`, `fw-convert-port`, `fw-convert-beanjava`, `fw-convert-outside`, `fw-convert-rootless`, `fw-convert-pom-only`, `struts1-wired`, `struts1-webapp`, `fw-upgrade-basic`, `fw-upgrade-rootless`, `fw-upgrade-eclipse`, `ear-sibling-poms`, `sibling-aggregator-dup`, `rootless-eclipse-war`, `rootless-unlisted-module`, `company-outside-sources`, `fw-floor-refused`, `fw-floor-refused-convert`, `adf-jdev` through `scripts/e2e.py`, on the same tree | all twenty-one `expect=PASS` | built |
| A self-consistent copy outside the build (X6) | a backup or sample folder with its own `web.xml` under `WEB-INF` and the struts-config it names is refused | `docs/INTERFACES.md` v2.1z-ee Limits | open (seen, left) |
| Letter case of a config name | follows the filesystem the check runs on (links on a case-insensitive one only) | `docs/INTERFACES.md` v2.1z-ee Limits | open (seen, left) |
| English counts in the singular | "map 1 actions" | `docs/INTERFACES.md` v2.1z-ee Limits | open (seen, left) |
| The 2,000-value budget per `web.xml` | can be used up by registering servlets of a `web.xml` built for it; a later registering servlet is then not resolved (traces) | `docs/INTERFACES.md` v2.1z-ee Limits | open (seen, left) |
| Reading the mapped classes from the jars; converting Struts 1 actions; Struts 2 | not built, not asked | `docs/INTERFACES.md` v2.1z-ee Limits | open |
| The real run | the user's run on the fixed code | not run yet | open (the user) |

## Status — 2026-12-15, a top pom whose folder holds only its pom is left out of a rootless tree, and named (v2.1z-ef)

The company layout puts a `BATCH` folder with a pom into every project, often with nothing else in it. A company run
of a tree with `DEV/pom.xml`, `APP/BATCH/pom.xml` and no root pom was refused by the conversion ("2 separate top
poms"). The user proposed deleting such a pom; it is left out and named instead (the folder belongs to the company
layout; sbmig deletes only what it accounts for). Contract `docs/INTERFACES.md` "v2.1z-ef".

| Item | What | Evidence | State |
|---|---|---|---|
| The test | a top pom whose folder holds nothing else that counts (the project's existing ignore lists, the markers `.gitkeep` / `.keep` from `knowledge/config/pom_only.yml`, Maven's default excludes from the conversion knowledge, empty folders), that lists no module, names no build folder and holds no `..` path (except in `<parent><relativePath>`), whose in-tree parents do neither, and that no pom refers to (after the review: no other pom names its artifactId anywhere, no non-IDE file in `.settings/`, no property of another folder; rows Y1, Y3, Y4 below); a link, an unreadable folder, the cap of 5,000 entries or any error = not pom-only (`sbmig/analyze/pom_only.py`) | `tests/analyze/test_pom_only.py` (`test_ide_metadata_and_empty_folders_do_not_count`, `test_a_pom_that_builds_from_elsewhere_is_not_pom_only`, `test_dotdot_in_the_parent_relative_path_does_not_count`, `test_an_empty_folder_marker_does_not_count`, `test_names_mavens_resource_copying_never_packages_do_not_count`, `test_a_folder_with_100000_files_stops_at_the_first_file`, `test_a_link_loop_is_not_pom_only`, `test_an_unreadable_folder_is_not_pom_only`) | built |
| Where it applies | only a tree without a root pom with several top poms that is refused today and gets a plan without the pom-only ones; the same list for the conversion's names (`top_poms`) and the generated root pom (`plan_aggregator`); every other tree byte for byte | `test_tree_a_leaves_the_batch_pom_out_everywhere`, `test_a_tree_with_a_root_pom_is_unchanged`, `test_a_tree_with_one_top_pom_is_unchanged`, `test_an_aggregating_app_pom_with_a_pom_only_batch_is_unchanged`, `test_a_lone_aggregator_beside_a_pom_only_pom_keeps_todays_plan`, `test_a_tree_still_refused_without_the_pom_only_pom_keeps_todays_results`, `test_every_top_pom_pom_only_leaves_nothing_out` | built |
| What the run says | one hand-over line per pom (a conversion form that adds "the generated project does not contain it"), flag `pom-only-left-out`, journal `pom_only_left_out {poms, reason, way}`, a log line; the generated root pom's reason calls the remaining pom "the only top-level pom with something to build"; `AggregatorPlan.pom_only`, `ConversionInfo.pom_only` (additive) and a line in the conversion section; Korean for all of them; the Korean guide names the pom once at the head of 「참고」, never as an item of 「확인해 주세요」 | `tests/loop/test_pom_only_run.py` (`test_full_migration_names_the_pom_and_leaves_it_alone`, `test_a_run_that_removes_the_generated_root_keeps_the_line`, `test_the_conversion_takes_the_names_from_dev_and_names_the_pom`, `test_a_conversion_from_a_single_top_pom_says_nothing`), `tests/report/test_pom_only_report.py` (`test_the_guide_names_the_pom_once_among_the_things_to_know`, `test_a_stopped_run_keeps_the_stop_reason_first`, `test_the_field_is_additive`), `tests/analyze/test_pom_only.py::test_the_reason_does_not_call_dev_the_only_top_pom` | built |
| The file stays | not deleted, edited, built or added to a reactor; later steps treat it like today's `excluded` pom (`version_tidy` notes it, the dependency tree makes two failing Maven calls, about 2 s, no report line) | whole runs of tree (a): plain `exit=0 build=ok`, conversion `exit=0 build=ok`, upgrade `exit=0 build=ok … scope=jdk-jakarta`; the pom's bytes as uploaded in each | built |
| Today's refusal kept | a `BATCH` folder with one class, a pom with `<sourceDirectory>../../DEV/src</sourceDirectory>`: refused as before | `test_a_batch_folder_with_a_class_keeps_todays_refusal`, `test_one_java_file_beside_the_pom_keeps_todays_results`, `test_a_pom_that_builds_from_elsewhere_is_not_pom_only` | built |
| Fixture | `fw-convert-pom-only` (tree (a), conversion): names from `DEV/pom.xml`, flag `pom-only-left-out`, the conversion line; rows in `tests/fixtures/test_fixture_projects.py`, the replay golden, `fixtures/projects/README.md` | `scripts/e2e.py --only fw-convert-pom-only,fw-convert-rootless,fw-convert-basic` in `en`: all `expect=PASS` | built |
| Nothing else changes | the `en` and `ko` reports of runs without a left-out pom | `fw-convert-rootless`, a root-pom fixture and today's `excluded` tree rendered before and after: identical | built |
| A file that counts only by its name beside the pom | a `README.txt` or a note beside a `BATCH` pom keeps today's refusal | `docs/INTERFACES.md` v2.1z-ef Limits | open |
| Review: another pom names it anywhere (Y1) | a pom whose artifactId any other pom names outside its own top level and its `<parent>` (a profile dependency, a plugin dependency, an extension, an exclusion) is not left out; a pom that cannot be read leaves nothing out; each pom read once per question | `tests/analyze/test_pom_only.py::test_y1_a_pom_another_pom_names_anywhere_is_not_left_out`, `tests/analyze/test_pom_only.py::test_y1_the_own_artifact_id_and_the_parent_of_another_pom_do_not_count`, `tests/analyze/test_pom_only.py::test_y1_a_pom_that_cannot_be_read_again_leaves_nothing_out`, `tests/analyze/test_pom_only.py::test_y1_each_pom_is_read_once_per_question`; the reviewer's profile-dependency and extension trees now not left out | built |
| Review: the surviving mutants (Y2) | one test per mutant that changes behaviour; all eight killed (`no-depmgmt-ref`, `no-plugin-ref`, `group-exact`, `no-attr-dotdot`, `no-parent-chain`, `pom.xml-anywhere`, `target-anywhere`, `orch-convert-any-source`) | `tests/analyze/test_pom_only.py::test_y2_no_depmgmt_ref_a_managed_entry_is_a_reference`, `tests/analyze/test_pom_only.py::test_y2_no_plugin_ref_a_plugin_is_a_reference`, `tests/analyze/test_pom_only.py::test_y2_group_exact_an_empty_or_unresolved_group_still_links`, `tests/analyze/test_pom_only.py::test_y2_no_attr_dotdot_a_dotdot_in_an_attribute_counts`, `tests/analyze/test_pom_only.py::test_y2_no_parent_chain_an_in_tree_parent_with_a_build_folder_counts`, `tests/analyze/test_pom_only.py::test_y2_pom_xml_anywhere_a_nested_pom_counts`, `tests/analyze/test_pom_only.py::test_y2_target_anywhere_only_the_target_beside_the_pom_is_build_output`, `tests/loop/test_pom_only_run.py::test_y2_orch_convert_any_source_only_a_top_pom_source_asks` | built |
| Review: `.settings/` (Y3) | the folder is entered; only IDE by-products there (`file_accounting.is_byproduct`) do not count | `tests/analyze/test_pom_only.py::test_y3_a_file_in_settings_that_is_not_an_ide_file_counts`, `tests/analyze/test_pom_only.py::test_y3_ide_files_in_settings_do_not_count` | built |
| Review: properties of another folder (Y4) | a pom or its in-tree parent naming `maven.multiModuleProjectDirectory`, `session.executionRootDirectory`, `project.parent.basedir` or `user.dir` (text or attribute) is not left out | `tests/analyze/test_pom_only.py::test_y4_a_pom_naming_a_property_of_another_folder_is_not_left_out`, `tests/analyze/test_pom_only.py::test_y4_a_property_of_another_folder_in_element_text_counts`, `tests/analyze/test_pom_only.py::test_y4_a_parent_naming_a_property_of_another_folder_counts` | built |
| Review: the Korean flag description (Y5) | in 합니다체: 「…최상위 pom은 빌드할 것이 없어 이번 실행에서 뺐습니다. 파일은 그대로 두었습니다.」 | `tests/report/test_pom_only_report.py::test_the_flag_has_its_help_in_both_languages` | built |
| Review: one line per pom in the conversion section (Y6) | the Korean guide's conversion section writes one bullet per left-out pom | `tests/report/test_pom_only_report.py::test_the_conversion_section_writes_one_line_per_left_out_pom` | built |
| Review 2: more doubt, less work (Z1–Z3) | a tree holding a pom the parser skipped (not well-formed, a link, unreadable; not a stray copy) leaves nothing out, the parser's "pom skipped" warning names it; a top pom whose own artifactId is empty or holds `${` is never pom-only; the by-product names are read once per question | `tests/analyze/test_pom_only.py::test_z1_a_pom_the_parser_skipped_leaves_nothing_out`, `tests/analyze/test_pom_only.py::test_z2_an_artifact_id_that_is_an_expression_is_not_pom_only`, `tests/analyze/test_pom_only.py::test_z3_the_byproduct_names_are_read_once_per_question` | built |
| Whole suite | every test of the repository on the final tree (v2.1z-ec, -ed, -ee and -ef together), run alone | 17,777 passed, 2 skipped | built |
| Real Maven | `fw-convert-basic`, `fw-convert-beans`, `fw-convert-webxml`, `fw-convert-port`, `fw-convert-beanjava`, `fw-convert-outside`, `fw-convert-rootless`, `fw-convert-pom-only`, `struts1-wired`, `struts1-webapp`, `fw-upgrade-basic`, `fw-upgrade-rootless`, `fw-upgrade-eclipse`, `ear-sibling-poms`, `sibling-aggregator-dup`, `rootless-eclipse-war`, `rootless-unlisted-module`, `company-outside-sources`, `fw-floor-refused`, `fw-floor-refused-convert`, `adf-jdev` through `scripts/e2e.py`, on the same tree | all twenty-one `expect=PASS` | built |
| The dependency tree on a left-out pom | two failing Maven calls per left-out pom (about 2 s, one WARNING line), as for an `excluded` pom | `docs/INTERFACES.md` v2.1z-ef Later steps | open (seen, left) |
| A lone `packaging pom` pom nothing references | left out like any other (a shared parent or BOM of other repositories included); the line is true for this run | `docs/INTERFACES.md` v2.1z-ef Limits | open (seen, left) |
| The structure review's input | lists a left-out pom among the poms no aggregator lists, with nothing saying it was left out on purpose (as for an `excluded` pom) | `docs/INTERFACES.md` v2.1z-ef Limits | open (seen, left) |
| The real run | the user's run on the fixed code | not run yet | open (the user) |

## Status — 2026-12-15, the general Ehcache 2 notice says which case the project is in (v2.1z-eg)

A requester asked whether Ehcache 2 must be replaced. The general `ehcache2` notice told every project that declares
or names it to replace `EhCacheCacheManager` and drop `net.sf.ehcache`, which is true only for a project that names
Spring's removed adapter. One text served three different situations. Contract `docs/INTERFACES.md` "v2.1z-eg".

| Item | What | Evidence | State |
|---|---|---|---|
| The rule | at the end of the run, from the tree the run leaves (a conversion: the generated project; a stopped run: the tree as it stopped, said in the item), the scanner `framework_libs.adapter_uses` is asked for `org.springframework.cache.ehcache` and for `net.sf.ehcache`: `adapter` / `direct` / `declared` / `unknown` (`sbmig/advisory/usage.py` `usage_case`); an incomplete scan that found the case adds "not every file could be checked"; an unreadable tree gives no record and no sentence; only for a not-replaced finding whose entry has a `usage:` block (today `ehcache2`) | `tests/advisory/test_usage_case.py` (`test_adapter_java_and_xml`, `test_direct`, `test_declared`, `test_many_files_and_more`, `test_as_left_sentence`, `test_real_caps_make_the_scan_incomplete`, `test_links_are_not_evidence`, `test_unreadable_tree_gives_no_record`, `test_scanner_error_gives_no_record`, `test_record_keeps_at_most_the_cap`) | built |
| H1: Spring Boot builds the cache manager itself | a project that was a Spring Boot application below Spring Boot 3 as uploaded, or on a version that cannot be read (`boot_app`: `spring_boot` with `ProjectProfile.spring_boot_version` passing `boot_below_3`, or `msa` with such a `spring_boot` service; a `${…}` version is stored as none and counts as unknown; never a conversion's source, a `spring_legacy` project or an upload on Boot 3 or later) with `ehcache.xml` in a classpath folder or a settings key under `spring.cache.ehcache.` (key names only) never reads "nothing to change": the `auto` sentence replaces `declared` and follows `direct`; its claims were read from `spring-boot-autoconfigure` 2.3.12 / 2.5.5 / 2.7.18 / 3.3.13 / 4.1.0 and `spring-context-support` 7.0.x jars | `test_boot_with_ehcache_xml_is_never_nothing_to_change`, `test_direct_and_boot_file_both_sentences`, `test_not_a_boot_application_gets_no_auto_sentence`, `test_ehcache_xml_outside_a_classpath_folder_is_no_evidence`, `test_boot_app_rule`, `test_settings_key_names_only_no_value_anywhere`, `test_a_key_outside_the_list_is_no_evidence`, `test_too_large_settings_file_under_spring_boot_is_unknown`, `test_settings_file_cap_under_spring_boot_is_unknown`, `test_settings_file_outside_a_classpath_folder_is_no_evidence`, `test_boot_version_rule`, `test_msa_service_under_the_same_rule`, `test_boot_line_as_uploaded_from_the_real_analysis`, `tests/loop/test_advisory_usage_step.py::test_conversion_gets_no_spring_boot_sentence` | built |
| H2: `direct` and `declared` need a complete adapter scan | an incomplete adapter scan that found nothing is `unknown` (the files naming `net.sf.ehcache` still listed); an incomplete library scan that found nothing is never `declared` | `test_adapter_scan_incomplete_with_library_hit_is_unknown_with_files`, `test_incomplete_and_nothing_found_is_unknown`, `test_library_scan_incomplete_never_declared`, `test_incomplete_and_found_adds_partial`, `test_direct_with_incomplete_library_scan_adds_partial` | built |
| Record and journal | `AdvisoryFinding.usage` (`AdvisoryUsage`: case, file lists ≤ 50 each, counts, `incomplete`, `as_left`, `text`, `text_ko`; omitted from `report.json` when absent, an old `report.json` loads), journal `advisory_usage` (counts only); the `usage:` block of the knowledge entry validated (a bad block dropped alone and named; `sbmig advisories check` names a missing Korean twin) | `tests/loop/test_advisory_usage_step.py` (`test_direct_case_recorded_and_journaled`, `test_replaced_finding_is_not_read`, `test_stopped_run_says_as_left`, `test_unreadable_tree_journals_why_and_records_nothing`, `test_kept_framework_run_has_no_finding_to_read`), `tests/advisory/test_usage_catalog.py` (six tests), `tests/report/test_advisory_usage_render.py::test_old_report_json_loads_and_dumps_unchanged`, `test_record_round_trips_in_report_json` | built |
| Reports | `en`: the case sentence in "From here on", the manual follow-ups and the table cell; the follow-up line replaced for `direct` (replacement kept as the recommendation's target) and `declared` (no replacement), kept after the sentence for `adapter` and `unknown`; `ko`: the sub 「사용 현황」 after 「설명」, no 「할 일」 for `direct` / `declared`, 「권장하는 대체 라이브러리」 for `direct`; `direct` and `declared` name what was read ("No Java file and no Spring XML bean definition …"); every other line byte for byte; a run without the finding and a kept framework run identical to renders of the code before | `tests/report/test_advisory_usage_render.py` (`test_renders_without_a_usage_record_are_those_of_the_code_before` against `tests/advisory/golden/eg_before.json`, `test_direct_en`, `test_adapter_en_keeps_the_follow_up`, `test_declared_en_has_no_follow_up_and_no_replacement`, `test_unknown_en_keeps_the_follow_up_after_its_sentence`, `test_other_lines_are_unchanged`, `test_direct_ko`, `test_adapter_ko_keeps_what_to_do`, `test_declared_ko`, `test_unknown_ko`, `test_guide_has_the_item_once_and_no_english_follow_up`, `test_declared_follow_up_never_carries_the_replacement`) | built |
| A name where the precise scan cannot read it is doubt | the coarse pass `mention_scan` (never `*.java`, never inside `adapter_uses`) reads the build's `*.xml` outside comments (a CDATA section is text: a `<!--` inside it starts no comment) and the `mention_globs` files (`*.kt`, `*.groovy`, `spring.factories`) when no adapter use was found; a file that names the adapter gives `unknown` with the `mention` sentence and the general follow-up, `incomplete` gets `adapter-mentioned`; own caps (4000 files, 64 MiB, 16 MiB per file), no link, linear on an unterminated comment, never raises, paths only; a cap hit that found nothing changes no sentence (`mention_incomplete`); record `mention_files`, journal `mention_files` / `mention_incomplete` / `capped` | `tests/advisory/test_usage_case.py` (`test_a_name_the_precise_scan_cannot_read_is_doubt`, `test_an_xml_comment_only_stays_as_read`, `test_a_java_file_is_never_read_by_the_coarse_pass`, `test_adapter_case_is_unchanged_by_the_pass`, `test_mention_cap_that_found_nothing_changes_nothing`, `test_mention_through_a_link_is_not_read`, `test_unterminated_comments_are_linear`, `test_the_pass_never_raises`, `test_mention_is_journaled_with_its_reason`), `tests/advisory/test_usage_catalog.py::test_mention_keys_validated` | built |
| A capped list says "and more" | a list whose scan hit `file-cap` / `byte-cap` ends " and more" / 「 등」 without a number (`AdvisoryUsage.capped`) | `test_capped_scan_says_and_more_without_a_number`, `test_capped_unknown_list` | built |
| No renderer cuts the action or the doubt | one constant `USAGE_TEXT_MAX` (4000) caps, for an item with a record only, the `en` from-here line (other lines 500), the `en` table cell (other items 400) and the `ko` 「사용 현황」 sub (other subs 1500); the manual follow-ups are not cut; with at most 5 files per kind and paths up to 120 characters the to-do, the end of `auto`, `mention`, `partial` and `as_left` stay whole in both languages | `tests/report/test_advisory_usage_render.py::test_no_renderer_cuts_the_action_or_the_doubt_at_the_bounds` | built |
| The jar proof | the knowledge comment and the documents name only jars that were read (`spring-context-support` 7.0.8, 4.3.30, 5.3.31; the Boot 4 cache module `spring-boot-cache` 4.0.0, 4.1.0, 4.2.0, fetched from Maven Central and checked against the published SHA-1: no Ehcache configuration class, no `spring.cache.ehcache` key; the 7.0.11 jar was not local) | `knowledge/libraries/advisories.yml` comment of `ehcache2.usage` | built |
| `sbmig analyze` | a line `case: <case> (adapter: n Java, n XML; library: n Java, n XML; Spring Boot evidence: n files[; not every file checked: …])` after the advisory, read from the uploaded tree | `tests/core/test_cli_analyze_usage.py` (`test_analyze_prints_the_case_after_the_advisory`, `test_analyze_declared`) | built |
| Fixture pin | `boot2-cloud-legacy` is the `direct` case (`LegacyOrderCache.java`); `expected.json` pins the record and the from-here sentence (`AdvisoryExpect.usage`) | `tests/fixtures/test_e2e_script.py::test_boot2_cloud_legacy_expectations_against_synthetic_report`; `scripts/e2e.py --only boot2-cloud-legacy`: `expect=PASS` | built |
| Whole suite | every test of the repository on the final tree, run alone | 17,884 passed, 2 skipped | built |
| Real Maven | `boot2-cloud-legacy`, `boot2`, `boot2-hystrix-command`, `boot3`, `msa`, `pure-java`, `java6-legacy`, `spring5-xml`, `servlet-tomcat`, `fw-direct`, `fw-upgrade-basic`, `fw-convert-basic` through `scripts/e2e.py`, on the same tree | all twelve `expect=PASS` | built |
| The fix loop's hint (H5) | the advisory hint and `knowledge/notes/era-libraries.md` still tell the LLM to replace Ehcache 2 for every case; a change of the prompt needs a real-model measurement | `docs/INTERFACES.md` v2.1z-eg "What does not change" | open |
| The structure review's own advice | the review may still advise a move to Ehcache 3 / JCache (the fixture's replayed warning does, in both reports); its prompt carries no advisory text | `docs/INTERFACES.md` v2.1z-eg Limits | open (seen, left) |
| Files in test folders | count like any other (a test XML does not start the application); the item errs toward the warning | `docs/INTERFACES.md` v2.1z-eg Limits | open (seen, left) |
| Seen and left | `sbmig analyze` passes no run flags to `boot_app` (counts only); a project uploaded on Spring Boot 1 gets the sentence that names Spring Boot 2; an MSA's evidence file is not tied to its Spring Boot service; a name in any XML text outside comments is doubt, so a logging configuration that names the package (a logger name) gives the mention doubt with the general follow-up; an XML in UTF-16 is not matched by the coarse pass; `mention_globs` is the knowledge file's choice (only `*.java` and paths are refused) | `docs/INTERFACES.md` v2.1z-eg Limits | open (seen, left) |
| Other libraries | `hibernate-ehcache` and the like still show their general notice | `docs/INTERFACES.md` v2.1z-eg Limits | open (not built, not asked) |
| The real run | the user's run on the fixed code | not run yet | open (the user) |

## Status — 2026-12-16, a PostgreSQL pod beside the agent, not yet used by it (v2.1z-eh)

The user asked for a PostgreSQL image with its data on a PVC, as the base for a page that shows each signed-on person
only their own projects. This increment is the deployment only: no `sbmig/` code connects to the database, and applying
the manifest changes nothing about a migration. Notes: `docs/notes/deploy.md`; operators: `deploy/README.md` §8.

| Item | What | Evidence | State |
|---|---|---|---|
| The pod | `deploy/k8s/60-postgres.yaml`: Service + StatefulSet `sbmig-db` (one replica, uid 1000 like the web pod, `PGDATA=/pgdata/db` on a mount of its own, password from the Secret `sbmig-db`, probes that name the account); the official image unchanged, image line a placeholder | `tests/deploy/test_postgres_manifest.py` (11 tests) | built |
| The data | the claim `sbmig-db` (`nfs-csi`, ReadWriteOnce) lives in `10-storage.yaml`, so taking 60 down leaves the data | `test_taking_the_database_manifest_down_does_not_delete_the_data` | built |
| Run for real, locally | Docker: `postgres:16-alpine` and `postgres:19` as uid 1000 (first start, restart on the same data, password from a second container); a throwaway k3s with the manifest applied (`local-path`, `postgres:17`): ready, two client pods at once through the Service, wrong password refused, pod deleted and the row kept, password change | this session's commands; nothing of it is kept in the repository | measured |
| The Service's injected variables | `SBMIG_DB_*` variables Kubernetes derives from the Service name do not enter the web pod / Job pod comparison | `test_the_variables_kubernetes_derives_from_the_service_name_are_not_compared_between_pods` | built |
| Documents | `deploy/README.md` §8 (values, apply and check commands, what to do when it does not start, password, backup, versions), `deploy/ENV.md` §10, `agent-doc/09-deploy-and-ops.md`, `docs/notes/deploy.md` | `tests/docs`, `tests/deploy` | built |
| NFS | PostgreSQL's manual requires a `hard` mount and strongly recommends a `sync` export; whether `nfs-csi` at the company gives both, and whether uid 1000 owns what it creates there, is not known | README §8, the claim's comment | open (the infrastructure team) |
| The page | recording who registered a project (from the SSO answer) and showing each person only their own; the database driver in the image; who sees everything; a role of its own for the web application (the account `sbmig` is this database's superuser) | not designed, not built | open (the user decides) |
| Review | one reviewer who did not write it: no blocker; six findings fixed in the documents and comments (a force-deleted pod lets a second engine open the data; the password change had no command for the Secret; an unquoted password on a command line; a major-version change without a checked backup; a half-finished first initialisation; the account is a superuser), ten minor ones decided | `docs/notes/deploy.md` | done |

## Status — 2026-12-16, a signed-on person sees only the runs they registered (v2.1z-ei)

The user's request behind the PostgreSQL pod of v2.1z-eh: with SSO sign-on, show each person only the projects they
registered. The user's three decisions: the person is the user id of the SSO answer; the admin page sees everything;
runs registered before are deleted, not migrated. Contract: `docs/INTERFACES.md` "v2.1z-ei"; notes:
`docs/notes/web-ui.md`, `docs/notes/deploy.md`; operators: `deploy/README.md` §9.

| Item | What | Evidence | State |
|---|---|---|---|
| The registry | `sbmig/web/registrants.py`: table run -> registrant in the schema of the role `sbmig_web`, driver `pg8000`, statements as constants with bound values, one connection, reconnect once, 5 s pause after a failure; `is_registrant` answers from memory only to the registrant | `tests/web/test_registrants.py`; PostgreSQL 16 in Docker with the role made as an operator makes it, also with `pg8000==1.31.0` | built |
| The person | item `SBMIG_SSO_PERSON_ITEM` (default 1) of the validcheck answer, kept with the cached verdict, put into the ASGI scope; a valid session without a usable id is refused (403, a Korean page) | `tests/web/test_sso_person.py` | built |
| The guard | `sbmig/web/registrant_guard.py`: every address under `/api/runs/<id>` and `/api/remediations/<id>` is refused for anybody but the registrant with the one 404, the handler not reached; registry down = 503 | `tests/web/test_registrant_guard.py`, `tests/web/test_registrant_routes.py` (walks every route of the real app) | built |
| Lists and uploads | the two lists hold only the person's items (`only=`), the registrant is recorded when the id is claimed (`on_claim=`, both branches), a row is forgotten when the start fails and the folder is gone; `/api/threads` refused while on | `tests/web/test_runs_registrant.py`, `tests/remediations/test_registrant_list.py` | built |
| The pages | the list says whose runs it shows; the refusals in Korean; another person's link is said once and the list opens; the admin page shows a 등록자 column | `tests/web/test_page_registrant.py`, `tests/web/test_admin_page_registrant.py`, `tests/web/test_admin_registrant.py`; rendered at 1280 and 390 px with canned answers | built |
| Off and wrong settings | no `SBMIG_WEBDB_HOST`: byte-identical, the driver not imported; on without SSO or a wrong value: exit 2 before the start banner | `tests/web/test_serve_registrants.py`, the route tests' off cases | built |
| Deploy | 40 carries the two entries (on as shipped), Secret `sbmig-web-db`; nothing in 20 / 80 / 81; README §9 (order: role, Secret, image, 40; the required log check; switching off; deleting the runs registered before; password; backup with roles), ENV §11, `agent-doc/22-web-sso.md` | `tests/deploy/test_registrant_manifest.py` (runs the README's delete lines on a tree; guards the restore order and the switch-on order) | built |
| Run for real | `sbmig serve` + a fake SSO server + PostgreSQL 16, two persons, in-process and local-job: lists, every address as the other person byte-identical to a missing run, the database stopped and started (recovers in about 5 s without a restart), no person / session value / password in a run folder | the implementer's chain and the reviewer's own requests | done |
| Review 1 (access) | a reviewer who did not write it attacked a started server: no way to read, download, stop or change another person's run. Found: timing told that a run exists (0.6 ms remembered against 2 ms), and with the database down 404 against 503; a row left after a failed upload; the spec said the id is percent-decoded. Fixed (`is_registrant`, forget when the folder is gone, the spec corrected) and measured again by the same reviewer: 1.93 ms against 1.96 ms, both 503 when down | second pass: nothing new | done |
| Review 2 (deploy) | a reviewer followed README §8 / §9 on a throwaway k3s and Docker: eight findings (the §8 restore block had no roles step and restored nothing into a new data folder; an image built before this increment leaves the separation off without a word; the delete line removed the web log; log lines described that do not exist; …), then four smaller ones (blocks that cannot be typed in PowerShell; which log line to read; the thread-dump command) | all closed on the second pass; the last four are sentence changes read by the PM | done |
| Not tried | the company cluster, NFS, the company registry and PyPI proxy, the real SSO answer (whether item 1 is the user id there and what characters it holds); the admin page's column with a real admin login (covered by tests with a patched password) | | open (the user) |
| Not built | assigning older runs to a person; an administrator's view of everything on the main page; sharing a run with a colleague; removing registry rows when run folders are deleted by hand | | not asked |

## Status — 2026-12-16, two images, and PostgreSQL inside the web pod (v2.1z-ej)

The company's cluster product is licensed per vCPU of the pods that are started. The company therefore asked for the
one image to be managed as a web image and a build image, and for PostgreSQL to be put into the web pod; the user
decided that the database is reached on loopback only until build pods need it. Contract: `docs/INTERFACES.md`
"v2.1z-ej"; notes: `docs/notes/deploy.md`; operators: `deploy/README.md` §1, §8, §9.

| Item | What | Evidence | State |
|---|---|---|---|
| The two images | `Dockerfile.web` (Python, sbmig, PostgreSQL 17 from the base image's Debian release; no JDK, Maven, git; the build image's `ENV` names) and `Dockerfile.build` (the former `Dockerfile`, renamed); `save-image.sh` builds both and compares `sbmig version`; local files (`.claude/`, `out-*.log`) stay out of both | `tests/deploy/test_web_image.py`, `test_v21zbr_image_context.py`; built for real on arm64: 614MB and 959MB, both and the tree print one build identity | built |
| The `db` container | `deploy/docker/run-postgres.sh`: first initialisation in `.init` on a socket of its own, both roles made once from the Secrets, the engine on 127.0.0.1 only, a password on every TCP address, a stop that is never lost, one engine per data folder (lock, a 75 s wait for another pod's pid file, the pod's uid in an owner file) | `tests/deploy/test_run_postgres_sh.py`; run for real: stops at 0 to 50 ms all ended, two containers on one volume in seven cases | built |
| Manifests | 40: containers `agent` (1500m / 7Gi) and `db` (500m / 1Gi), the pod's sum unchanged (CPU 2, 8Gi); `60-postgres.yaml` removed; 50 `publishNotReadyAddresses`; 80 / 81 name the build image | `tests/deploy/test_manifests.py`, `test_postgres_manifest.py`; k3s with stand-in pods: 3 of 3 requests refused without the Service setting, 6 of 6 served with it | built |
| Code | the web waits up to 45 s for the database at start (`Registrants.start(wait_s)`); the sentences about two builds (`contract.IMAGE_DIFFERS_*`); one WARNING when a server that runs uploads itself has no git; the console log is 200 columns without padding when the output is not a terminal | `tests/web/test_registrants.py`, `test_v21zej_no_git_warning.py`, `tests/core/test_v21zej_log_columns.py` | built |
| Documents | README §1 (two builds from one checkout), §8 (the `db` container: first start, passwords, backup and restore, a new major, moving from the separate pod, the guard), §9, `deploy/ENV.md`, `agent-doc/` 01, 09, 10, 18, 22 | `tests/deploy`, `tests/docs`; every command run as printed on the web image, a PostgreSQL 16 dump into 17 included | built |
| Review 1 (image and script, Docker) | nine findings: a stop lost in the engine's first milliseconds (7 of 15), reserved role and database names, the clean-up dying on an unbound variable, an unusable parent folder, a wrong README pointer, the temporary engine answering on the normal socket, apt's own error for a wrong major, an old manifest name in `save-image.sh`, local files in the images, tests that caught 2 of 8 breaks | a second pass by the same reviewer: all nine cured | fixed |
| Review 2 (cluster, from zero, one real upload through a Job) | two engines on one data folder after `kubectl delete pod` with a hung old engine; every upload refused by the environment comparison when a config uses `${JAVA21_HOME}`; a wrong readiness sentence; the log check cut at 80 columns | a second pass on a new cluster: all four cured; the registry row survived every way a pod was replaced | fixed |
| Review 3 (operator procedures as printed, two clusters) | documents said the page opens during the start wait (it does not), `apply` leaves 0 replicas (it does not), `28P01` means a wrong password (also a missing role); four small text points | the corrected commands run again on the web image | fixed |
| Second pass, script | two engines still possible with one host name in two containers on a volume without working locks (the data folder was destroyed in the test): "this pod" is now the pod's uid from the downward API; a stop during the removal of a left-over `.init` was lost; a bare shell error; six breaks no test caught | tests that run the script with stand-ins and look at the lock from outside | fixed |
| Third pass (the script on Docker; a cluster from zero) | all earlier findings cured: with one host name for every pod and the lock made unusable the engine count never passed 1 (22 samples), the registry row intact after every way a pod was replaced; `SBMIG_POD_UID` equals the pod's uid, stays over a container restart, differs in a new pod. Left and fixed: no log line when the variable is missing (75 s wait with no reason shown), a stop BETWEEN steps pinned only by text, 24 empty folders left in `/tmp` by test runs | stand-in tests that send the stop from inside a step's neighbour; a stand-in `mktemp`; breaks of the stop check fail 3 tests | fixed |
| Measured | one upload of a small fixture on a k3s node of this Mac (arm64), samples every 15 s, min / median / max: `agent` 1 / 5 / 874m and 149Mi at most, `db` 1 / 1 / 7m and 81Mi, the Job pod 504 / 840 / 1165m and 523Mi; pod start to page about 4 s; a plain `kubectl delete pod` 12 s without the page | the reviewers' reports | measured |
| Known, left as it is | the page does not open while the web waits for a late database (up to about 48 s per start; serving 503 during the wait was not built); a new pod waits up to 75 s after another pod's unclean end although it got the lock at once; on a volume without working locks an old engine that outlives the 75 s (a node that lost contact) is not kept apart; a QUIT in the same instant as a TERM gets the fast shutdown; `READY 2/2` does not say that the engine runs; the build pod's console log is still padded | | known |
| Not tried | the company cluster; `nfs-csi` (file locks across nodes, a slow first initialisation); the company apt mirror serving `postgresql-17`; the company Ingress with a not-ready endpoint; amd64; `save-image.sh` for real (a fake `docker` only); two web pods dispatching Jobs | | open |
| Not built | opening the database to other pods (a Service, the listen address); the web pod as a StatefulSet; a guard for a node that lost contact while its pod still runs on a volume without locks; taking `/app/kb` out of the web image | | not asked |

## Status — 2026-12-16, the database's data inside the data volume (v2.1z-ek)

The user, preparing the first deployment of v2.1z-ej: the PostgreSQL data must be stored inside `/data`, not on a
claim of its own ("/data 디렉토리 안에 쌓아야 하는데!"). No image is rebuilt for this change: neither image holds 10 or
40. Contract: `docs/INTERFACES.md` "v2.1z-ek"; notes: `docs/notes/deploy.md` (the bullet at the top of the v2.1z-ej
entry); operators: `deploy/CHECKLIST.md`, `deploy/README.md` §8.

| Item | What | Evidence | State |
|---|---|---|---|
| Storage | `10-storage.yaml` holds one claim, `sbmig-data`; the data folder is `/data/pgdata/main` (`/pgdata/main` inside `db`, which mounts only the folder `pgdata` by `subPath`); `PGDATA` and `run-postgres.sh` unchanged (comments only) | `tests/deploy/test_postgres_manifest.py`; k3s: first start, `rollout restart` (no second initialisation, the row still there), sign-on as `sbmig_web` from `agent` | done |
| The init container `db-dir` | makes `/data/pgdata` as uid 1000 (mode 0700) before `db` starts; always ends with status 0; 100m / 64Mi, requests = limits; the pod still asks for CPU 2 / 8Gi, QoS `Guaranteed`; no pod added | `tests/deploy/test_manifests.py`, `test_postgres_manifest.py` (the command run with a stand-in `mkdir`); k3s: `/data/pgdata` already a file gives `READY 1/2`, `agent` ready, `db` refusing | done |
| Documents | `deploy/CHECKLIST.md` (new: the page an operator follows while deploying; its line table is pinned by `tests/deploy/test_checklist.py`); README §1, §8 (first start, what to look at, a new major by moving the old folder aside, moving from the claim `sbmig-db`), §9; `deploy/ENV.md`; `agent-doc/09-deploy-and-ops.md` | `tests/deploy`, `tests/docs` | done |
| Known, left as it is | a build pod of 81 mounts the whole claim as uid 1000 and can read or damage `/data/pgdata` (40 carries a commented alternative: a claim of its own on block storage); the database is on the same NFS export as the run folders | README §8 | accepted |
| Review | a new reviewer followed `deploy/CHECKLIST.md` from its first line to its last on a throwaway k3s cluster: a first install, both older layouts (the separate StatefulSet, the claim `sbmig-db`), each moved and each given up, a new major, a pod shaped like a build pod, a file in the folder's place, a folder of another owner, the mount line removed, and 21 breaks of the manifests (every one caught by a test). No finding in the manifests. Findings in what an operator reads, all fixed: `rollout status` does not end as a success while `db` refuses (the checklist and the README type `--timeout=180s` and say what `timed out` means); `get pods` shows the same line for a restarting `agent` and a restarting `db` (checklist section 5 tells them apart first); the `Pending` row named only the storage (now also `Insufficient cpu` / `Insufficient memory`); a `--clean` dump that holds no table `run_registrant` is refused by a folder where the web already made that table (documented with a one-line check on the dump; such a database has nothing to move); `Init:ErrImagePull` instead of `ImagePullBackOff`; the unfilled-line check also for bash; a first install was sent to a section that never applied 10. The reviewer's second pass over the fixed sentences found four more (the dump check tested "no table at all" instead of "no `run_registrant`"; `ContainerCreating` named where this pod shows `PodInitializing`; "does not end" beside a command that ends at its timeout; the image-pull row without the plain form), fixed | the reviewer's runs; `tests/deploy`, `tests/docs` | done |
| Not tried | the company cluster; `nfs-csi` (uid 1000 making a folder at the export's top, the owner of a folder the kubelet made, locks across nodes) | | open |

## Status — 2026-12-16, the remediation on a tree without a top pom, and a raise that strands another artifact (v2.1z-el)

The user ran the vulnerability remediation on a company project (no pom at its top, `DEV/pom.xml` aggregating the
modules, a pom-only `APP/BATCH/pom.xml` no `<modules>` lists) and reported two things: the report said the root pom
could not be read although the migration leaves such a pom out ("루트pom을 읽을 수 없다고 나오는거 보니까 이부분도 같이
적용이 안된거 같은데"), and the candidate failed on `spring-jcl`, which has no 7.x release ("이게 아티팩트 찾을 수
없다고 에러났는데 이런건 어째야하냐"). Both were reproduced on the code as it was, then fixed. Contract:
`docs/INTERFACES.md` "v2.1z-el"; notes: `docs/notes/remediation-fix-and-versions.md`; operators:
`agent-doc/20-remediation-versions.md` §5, §6.

| Item | What | Evidence | State |
|---|---|---|---|
| Build targets | a remediation-only run builds what the migration builds (`Orchestrator._remediation_scope` asks `aggregator.plan_aggregator`); the poms left out are not built or resolved, are journalled (`remediation_build_targets` `left_out`) and named once in both report layouts | `tests/loop/test_remediation_rootless.py`; real Maven: targets `['DEV']`, left out `['APP/BATCH/pom.xml']`, `APP/BATCH` untouched in the result ZIP | done |
| Override entries | on a tree without a top pom an override entry goes into the top pom of the module's build target (`Inventory.roots`, `ProjectPoms.targets_of`, `planner._override_places`); the residual "the root pom.xml is not readable" no longer appears for a tree that has no top pom; separate services get their overrides too | `tests/remediations/test_planner_rootless.py`; real Maven: the override in `DEV/pom.xml`, the result builds | done |
| The shared-property guard | follows a property defined through the property, any depth (`_property_users`) | `tests/remediations/test_planner_property_chain.py` | done |
| A raise that strands another artifact | put back from Maven's own failure before the fix loop and the no-hint take-back (`graph._stranded`, `_put_back_stranding`): only proposals inside the build target whose log names the artifact, the stranded artifact's groupId first; a put-back is kept only when the rebuild without it no longer names the artifact (a try that did not help is applied again; when the build names it even with every candidate put back, nothing stays put back and the run ends as a failing candidate, as before; a stop or kill during the tries resumes to the same end; the tries are bounded, counted in `rounds/<n>/strands.json`); the residual is the vulnerable library (a BOM / parent raise is the fact `via`, named in the sentence and the to-do); a later round does not propose it again (`strands_artifact_skipped`) and keeps the library's one block; a missing `pom`-type artifact, a descriptor failure of the proposal's own artifact and a transfer error are the old flow | `tests/remediations/test_strands_artifact.py`; real Maven: `spring-core` 6.2.10 → 7.x put back with "the newest release of org.springframework:spring-jcl the repository lists is 6.2.19", no fix-loop call, `INCOMPLETE residual_findings`, the result ZIP builds | done |
| The resolution check | `apply.verify_resolution` reads "directly declared" per module (one set over every module ended a two-service run `FAILED resolution_mismatch` when one service kept its raise) | `tests/remediations/test_verify_direct_per_module.py`; real Maven, two services: one raise delivered, one put back, both build | done |
| What the requester reads | the newest release the repository lists, in the raw record and in the per-library reason (`facts.newest`); a left-out pom that declares a reported library is named in that library's block (「참고:」; not when it already declares a version that is new enough; when it declares exactly the reported version the block says to check that file); a put-back that covers only some modules names them | `tests/remediations/test_report_newest.py`, `test_i18n.py`, `tests/loop/test_remediation_rootless.py` | done |
| Unchanged | a tree with a pom at its top that meets none of these situations: plan, `inventory.json`, journal, both reports and the result ZIP byte for byte (compared on real runs by the implementers and by the reviewer); the standalone `/api/remediations` still refuses a ZIP without a top pom | `tests/remediations/test_top_pom_plan_unchanged.py` | done |
| Review | a fresh reviewer started what was built, with real Maven on a local repository, in eight passes. Pass 1 reproduced both reported symptoms on the code as it was and found five defects; pass 2 two more and one untrue document sentence; pass 3 a stop right after an undone try that lost the innocent raise; pass 4 a restart without end when a try's residual merged into an older one; pass 5 a kill during the final step's write that ended `FAILED`; pass 6 innocent raises kept put back with an untrue reason when the culprit targets another version number; pass 7 a later round after a parent / BOM put-back that wrote a sentence with `-` for the artifact and a block for the parent; pass 8 nothing to fix. Every finding was fixed and run again by the same reviewer; each planted break that no test caught got a test; the company-shaped case delivered the same result ZIP in every pass (sha256 `585cc379…`) and a tree with a top pom was byte for byte the old code's | the reviewer's runs | done |
| Known, not fixed | a raise whose new version needs an artifact at ANOTHER version number that the repository lacks is not put back (the run ends `candidate_build_failed` as before); many kills in a row in one gap of the tries can reach the steps bound and end the same way; after an artifact was closed a different stranded artifact named by the next build is not tried (the same end); when time is short both groups go back at once, so an innocent raise can stay put back (its sentence ends "together with"); the plan's note on a BOM / parent raise that serves several libraries names the BOM's own coordinates as "also covered" (older than this change); `agent-doc/20-remediation-versions.md` is at its size limit (older detail sentences were tightened to make room: split the file with the next change); a state saved before this change resumes with one stale residual sentence in its first round; a finding on an artifact the round removed still ends `no_candidate_version` and asks for a version that will never exist (older than this change); a library that reaches the scan only transitively through a left-out pom gets no 「참고:」 line; one edit in a parent shared by several build targets is put back for all of them; a broken pom the plan leaves out still refuses the upload (the boundary check); the shared-property to-do cannot be followed when no common version exists; the round row names only the rebuilt log; the line number in 「들어온 경로」 is the declaration's | the reviewer's runs | open |
| Not tried | the real IVAS, the company repository, a Windows run, a real LLM in the fix loop | | open |

## Status — 2026-12-21, a tree without a root pom whose aggregator lists its modules only inside profiles (v2.1z-em)

The user asked whether intake reads `<modules>` inside the `<profiles>` of the company's `APP/pom.xml` or refuses the
tree ("우리 app의 pom.xml에 profile 별로 modules 설정이 되어있으면 이거 읽어들여? 아니면 루트 pom 없다고 거절나?"). It did
not read them: sbmig's builds name no profile, so a pom that only a profile lists was a pom nothing lists, and such a
tree was refused for several unlinked top poms or built without those modules. The user: "이것도 읽을 수 있도록 만드는게
맞아." Contract: `docs/INTERFACES.md` "v2.1z-em"; notes: `docs/notes/restructure.md`; operators:
`agent-doc/27-profile-modules.md`. On the same day the user's guide deck got a page for the SSO sign-on and a page for
framework projects, the big picture only (`docs/migration-agent/migration-agent.pptx`, 22 slides, `scripts/handbook/`;
the user: "큰줄기로 워크플로우랑 올려주라 … 상세 내용은 추후에").

| Item | What | Evidence | State |
|---|---|---|---|
| Reading | in a tree without a root pom a `<module>` in any profile is a listing: the pom it names is no top pom and the generated root lists it after the top poms; a pom with the coordinates of one already reached is left out and named (`aggregator.plan_aggregator`, `AggregatorPlan.profile_modules`, `profile_skipped`) | `tests/analyze/test_aggregator_profiles.py`, `tests/analyze/test_aggregator.py` | done |
| For the run no profile lists modules | intake replaces every profile `<modules>` element that holds a module, in every pom involved, by one comment that holds the element (`sbmig/analyze/profile_modules.py`, `aggregator.set_aside_profile_modules`), in the intake commit; record `logs/profile-modules.json`. All or nothing: one entry that cannot be followed or one pom that cannot be edited safely means no edit and the old reading, with a line and journal `profile_modules_not_set_aside` | `tests/analyze/test_profile_modules.py` (text functions, 7,500 fuzzed poms by the reviewer keep every property; a 5.5 MB pom with 75,757 profiles in 2.19 s); real Maven on eleven activation shapes (default, default + always, `<jdk>` on and off, property, `.mvn/maven.config`, nested, a property in the artifactId, an aggregator inside a profile, a comment inside the element, equal coordinates): every module once at the root | done |
| The ending | `Orchestrator._end_generated_root`, once per run: first the root's removal, then the lists by what is true (`_end_profile_modules`). Root gone: the lists are put back byte for byte. A run that started no plan step, or a dry run: the generated root is removed too, without a Maven call, and the lists are put back as they were (`_remove_root_early`; only a root the run's record or journal calls generated and that still holds the mark). Root still there after a run that started a plan step: the lists stay out and the root lists those modules (`_move_profile_modules`). A pom that could not be restored: flag `profile-modules-not-restored` and the first hand-over line | `tests/loop/test_em_profile_modules.py`; the reviewer's endings on real runs (normal, failing final build, exceptions in transform and verify, stop requests, a refusal, a dry run, a delete that fails, an orchestrator rebuilt on the folder): no marker in any tree or `result.zip` | done |
| A run that keeps the structure | the top poms are counted without the profile modules, so `APP/pom.xml` plus profile modules is one top pom: the temporary root is removed at the end, the names come from `APP/pom.xml`, the profile lists come back byte for byte, and the hand-over says to build from `APP` with the profile as before (`generated_root_will_go`, `upgrade.generated_root_option`, `fwupgrade.modules.read_tree`) | fixture `fw-upgrade-profile-modules`; 22 variants on real runs: every final reactor held every module pom; owner builds from `APP` with `-Pdev` / `-Pprod` succeed with the upload's reactor | done |
| A run that keeps the root | a full migration, several top poms, a kept root, a removal that failed: the lists stay out, the root lists those modules, one hand-over line per pom read from the FINAL root file, naming an entry no pom lists any more; an entry with the coordinates of a pom the root reaches (a profile's variant of one module) is told apart: the run built only the other one, and the entry can be listed only in place of it | fixtures `rootless-profile-modules`, `rootless-profile-active` (`exit=0 build=ok … resolved=9 llm=1 review=ok` in both report languages, packaging `ok`); the root builds every module once with no profile, `-Pdev`, `-Pprod`, `-Palways` | done |
| Readers of a set-aside pom | the packaging check's layout evidence and the Korean report's list of edited files read the pom as uploaded (`packaged.layout_evidence`, `report.changes.collect_code_changes`); the reactor dedupe treats one pom's equal entries in several blocks as one listing (`aggregator.reactor_duplicates`, every tree) | `tests/analyze/test_aggregator_profiles.py`, `tests/loop/test_em_profile_modules.py`; Korean reports of both endings read by the reviewer | done |
| Remediation | a remediation-only run edits nothing and builds the plan's modules plus the folders of the left-out poms (`_remediation_scope`); after a temporary root with profile modules is removed, the chained remediation builds each folder of that list on its own (`graph.engine.migration_build_targets`) | `tests/loop/test_em_profile_modules.py` | done |
| Sentences | every new hand-over line has its Korean pattern; the flag `profile-modules-not-restored` has its glossary line in both layouts | `tests/report/test_report_i18n.py`; 130 rendered lines read by the reviewer: no English left, no sound-dependent particle after a value | done |
| Unchanged | a tree with a root pom, and a rootless tree without profile `<modules>`: journal, follow-ups, flags, commits, `effective-depmgmt.json`, the root pom and the full `en` report equal to the code before, on five fixtures; `sbmig/build/` and `sbmig/triage/` untouched | the reviewers' comparisons with a copy of the committed code | done |
| Review | six passes by fresh reviewers who started what was built, with real Maven. Pass 1: the generated root was delivered where the run keeps the structure. Pass 2: telling the active profiles from the pom text lost modules silently (Maven switches a default profile off when another is on; a `!` on a property with a value is ignored). Pass 3: asking Maven and settling in a loop ended with the root file and the run's record apart, `build=ok` with four modules never built; the design was replaced by setting the lists aside. Pass 4: nine things on the new design (a failed delete after the put-back, the marker in the report's file list, a root edited during the run, an empty `<modules>` switching the feature off, early endings, a quadratic scan, a UTF-16 pom, two mutations that survived), all fixed. Pass 5: the nine fixes hold, 12 of 12 mutations caught; two more, both from building what was delivered: the advice for a module left out for equal coordinates ("add it to the root pom") stopped Maven when followed, and an early ending delivered the generated root next to the lists put back, a tree no run had built and that stops with `duplicated in the reactor` under a profile; such a run now removes the root too. Pass 6: the early endings hold on 13 real runs (no root, no marker, every pom byte for byte, result line and exit code equal to the code before), 5 of 6 mutations caught (the sixth got its test); two sentences said more than the run knew: following the new advice still ended in a failed build because the left-out module had never been migrated, and "the project is as uploaded" ignored the `.gitignore` lines sbmig adds to every tree; both now state only what the run did | `out/` scratch reports are not in the repository; the tests named in the rows above | done |
| Known, not fixed | the chained remediation and a remediation-only run build each folder on its own once the temporary root is gone, so modules that depend on each other fail their baseline build: building them in one reactor is the next increment; sbmig's builds name no profile, so a module that a profile lists is built without that profile's other settings; a comment that a step dropped is inserted again from the record, which restores the element but not the profile's exact bytes; a failed delete of the temporary root is said only in the log; a full migration whose restructure merges the as-is poms drops their profiles without a line (older); the upgrade commit writes an untouched empty `<modules></modules>` as `<modules/>` (older); two poms whose equal coordinates are written with `${…}` are both listed and the build stops with `duplicated in the reactor`, the run ending as a failed build (older); every delivered tree holds the `.gitignore` lines sbmig adds at intake (older, every run); an orchestrator rebuilt on a folder whose journal lost its `aggregator_generated` event leaves the root without a line; an uploaded root pom whose child lists modules only in profiles is out of scope; antrun ties between folders wait for the user's facts (v2.1z-co open item) | | open |
| Not tried | the company's projects, a Windows run (file locks: the failing delete was injected), the cluster, a real chained remediation on such a tree, an LLM prompt that shows a set-aside pom | | open |

## Status — 2026-12-21, IVAS: a summary category sbmig does not read is reported, and the project name without `sbmig-` (v2.1z-en)

The user ran a remediation on the cluster. It ended `INCOMPLETE scan_incomplete` (`baseline scan incomplete:
summary_mismatch`), and the notes of `scans/baseline.json` held `summary codeSnippets.total=1 but sbmig has no detail
endpoint for codeSnippets` and `unknown anlStatusDivCd 'ANALYZING': kept polling`. The user: "근데 코드 취약점을 하는데
우리가 왜 소스검사를해? 나오는대로 수정해야하는거 아냐?" and "요약이랑 상세페이지 수가 달른게 뭐가 문제인건지
모르겠는데..?". The library list had been read whole; the run stopped on a category the remediation neither reads nor
changes. While that was being fixed the user relayed a request of the company's IVAS side: "프로젝트명 올리는거
sbmig-빼고 … 입력한 프로젝트 이름이랑 날짜까지만 나오도록 해줘!". Contract: `docs/INTERFACES.md` "v2.1z-en"; notes:
`docs/notes/remediation.md`; operators: `agent-doc/28-ivas-scan-incomplete.md`.

| Part | State |
|---|---|
| Categories sbmig does not read | `remediation.unhandled_categories: report` (default) / `incomplete`. Under `report` a count above 0 in `codeSnippets`, `file`, `functionComponents`, `ospkgComponents`, `binaryComponents` leaves the scan complete: `ScanResult.unhandled`, one note per category, journal `ivas_unhandled_categories`. `incomplete` is the earlier rule (`summary_mismatch`). The items never hold the verdict or a count. |
| What the requester reads | One sentence (`report.UNHANDLED_SENTENCE`, Korean through `i18n.py`), in the remediation's `report.md` (「요약」), `report.json` (`unhandled_categories`), and one bullet in both layouts of the migration report. It speaks only for a complete scan, read as the report reads it: the complete rescan, else the complete baseline, else nothing. `file` is named 「파일 범주」. |
| The summary-check note | Its tail follows the setting: "are reported only, never compared" / "must be 0". |
| Status codes | `ANALYZING` is in progress. Another unknown code is still noted and polled. |
| The IVAS project name | `remediation.ivas_project_name`, a template, default `{project}-{date}` (`myproj-20261221`); placeholders `{project}` `{date}` `{time}` `{label}` `{id}` `{prefix}`; the earlier name is `{prefix}-{id}-{label}`. One stamp per remediation. Checked when the configuration loads; one builder; a stored receipt keeps its name; nothing reads the name back. An environment value is taken as plain text (`config._VERSION_TEXT_KEYS`). `{project}` is the entered project exactly; a generic remediation name (`source.zip`, the service's default) counts as no name. |
| Deploy | Two commented lines in `deploy/k8s/20-configmap.yaml`, two optional `configMapKeyRef` lines in `deploy/k8s/81-web-job.template.yaml`. The defaults need no manifest change. No pod, no CPU change. |
| Documents | New `agent-doc/28-ivas-scan-incomplete.md` (diagnosis by incomplete reason, the categories, the status codes, the project name, a refused upload). `agent-doc/11-remediations.md`, `deploy/ENV.md`, `deploy/README.md`, `docs/workflow/04-remediation.md` aligned; the statements that the summary check compares rows were corrected to distinct vulnerabilities. |
| Fixture | None: the scenarios are answers of the scanner, covered by the fake IVAS of `tests/remediations/` (`test_unhandled_categories.py`, `test_ivas_project_name.py`). |
| Review (two passes, new reviewers, real runs on the fake IVAS and with real Maven) | First pass: the result of a run with a snippet equals the run without it (state, counts, delivered bytes), resume across the old and new code held, 13 of 14 mutations caught. Fixed from it: 「파일(file)」 read as the report's file-component list; the sentence shown beside an incomplete scan made the snippet look like the cause; no test for an incomplete rescan; four inexact rows of the new document. Second pass (the name): every upload of a web run carries the entered project and one date, 36 refused templates, 20,000 random templates safe, 8 of 8 mutations caught. Fixed from it: ends of a value were stripped (`abc_` uploaded as `abc`); a run without web traces uploaded as `source-<date>`. |
| Tests | Whole suite on the final tree: 20,422 passed, 2 skipped. New files `tests/remediations/test_unhandled_categories.py` and `tests/remediations/test_ivas_project_name.py`; the fake IVAS of `tests/remediations/test_integration.py` answers any summary category and records the names it was sent. |
| Known, not fixed | With the default name the baseline upload, the rescans and a same-day rerun share one name: whether the company's IVAS accepts a repeated name is not known (a refusal ends the run `INCOMPLETE scan_incomplete` / `http_error`; the response body is only in the note of `scans/<label>.json`; the report still says to check IVAS and run again, which does not help for a name refusal). An operator confirming an uncertain upload cannot find the analysis by name with the default, and a wrong pick is not noticed (the missing check is older). A refused upload has no reason of its own in the report (「IVAS 응답 오류」). The report does not name the category of a `summary_mismatch` (it is in the scan's notes). `{date}` is the pod's local date, as in the run id. `ivas_project_prefix` is not checked for characters. |
| Not tried | The real IVAS (a repeated name, the real refusal body), the cluster (pod time zone, a real ConfigMap), the page in a browser. |

## Status — 2026-12-22, a framework `<classifier>` at the new version, a pom the build never reads, an aggregator that is no copy (v2.1z-eo)

The user reported three things from framework-upgrade runs at the company. (1) "오류가 default-http-blocker가 저장소 접근을
차단하여 … 나오는데 왜 2개를 찾지?": the final build asked for the framework's core artifact at the new version plus one
more word. The word is the as-is pom's `<classifier>`; the upgrade raised the version and kept it, and the new version
has no jar with it. (2) "우리 batch 안에 pom 소스 없으면 무시하기로 하지 않았어? 지금 프레임워크 업그레이드 인데 이거 not
readable 찍히는데": the `BATCH` pom's whole content is commented out by its owners ("애초에 안쓰려고 pom.xml을 다 주석처리
해놨어"), no pom lists it, and the remediation chained after the upgrade refused the project. The user's rule: "제외 하고
돌릴거면 이게 잘못 만들어진 xml과는 상관이 없으니까!". (3) "APP/안에 pom.xml있고 모듈 선언도 되어있고 … none, maven
프로젝트만 받습니다 뜨는데": the log held `pom 복사본 1개 무시 — APP/pom.xml (= APP/EAR/pom.xml, …)`; the stray-copy rule
had hidden the folder that holds every pom. Contract: `docs/INTERFACES.md` "v2.1z-eo"; notes: `docs/notes/fw-upgrade.md`,
`docs/notes/restructure.md`; operators: `agent-doc/29-classifier-unread-pom-copies.md`.

| Part | State |
|---|---|
| Reproduction first | An investigator reproduced (2) and (3) with real runs before any fix: the "not readable" words were the chained remediation's boundary check, which refused for any unparsable pom of the project; the "(none)" refusal was the stray-copy step pruning `APP`. It also showed that Maven builds a tree whose aggregator and module share groupId:artifactId with different versions, so a buildable project was being refused. |
| The classifier (`docs/FW-UPGRADE.md` P2c) | After the family versions are raised, a family dependency with a `<classifier>` that ends at the target is asked for in the repositories (`RepositoryLookup.jar_state`, HEAD, nothing downloaded). Classifier jar found: kept. Absent everywhere (all repositories answered) and the plain jar found: the `<classifier>` element is removed, item `CLASSIFIER_REMOVED`. Otherwise kept, item `CLASSIFIER_KEPT` naming the file the build will ask for (`not-checked`, `no-plain-jar`, `unresolved`). Two report groups in both layouts, two counts. |
| A defect found on the way | The management entry P2 writes for a family dependency without a version was plain and managed nothing for a dependency with a classifier (Maven's key includes type and classifier), so that dependency stayed on the outside parent's old version, silently. The implementer's real-Maven test showed it; P2 now writes the entry with the dependency's key. A dependency without a version under the framework's own parent is decided the same way. |
| A pom that is not part of the run | A pom the parser cannot read that no readable pom lists as a module (main or profile) or names as parent is left out: one hand-over line, flag `pom-unreadable-left-out`, journal `pom_unreadable_left_out`, no "convert it by hand" item, no parser warning, and it no longer switches the pom-only leave-out of v2.1z-ef off. The file is never touched. A skipped pom a module list names fails on Maven's own message, as before. |
| The remediation's boundary check | Follows the build from its targets (modules and parents). An unparsable pom the build never reaches is `ignore` with a note in 「빌드 설정 점검」; one it reaches refuses as before. The pom stays in the delivery byte for byte. |
| Stray copies | A pom is never a copy of a pom under its own folder; a listing from inside the candidate's folder does not make the original reachable; a `<module>` inside a profile is a listing; a folder is hidden only when every pom under it belongs to the copy. A real `boot/bin` copy and a backup of a whole aggregator stay ignored. |
| Profile modules (v2.1z-em) | "Same coordinates" now needs the same version too, as in Maven's reactor; an unreadable version counts as equal. Found by running the four variants of the company shape (EAR in the main list or only in a profile, same or another version) end to end; the first fix of the copy rule had made a profile-listed EAR a copy of its aggregator, also found by those runs and fixed. |
| Deploy | No setting, no manifest change, no pod, no CPU change. The company rebuilds and pushes both images and restarts the web pod. |
| Documents | `docs/FW-UPGRADE.md` (P2c, item codes, scenarios U54 and U55, not done), `docs/workflow/02-migration.md`, `03-migration-framework.md`, `04-remediation.md` and the regenerated code map, new `agent-doc/29-classifier-unread-pom-copies.md` with pointers in `agent-doc/16-framework-upgrade.md` and the index, `docs/PROGRESS.md`, notes entries and two index lines. |
| Fixture | None: every scenario is a pom shape that the tests build themselves (`tests/fwupgrade/test_pomplan_classifier.py` with the stand-in framework, `tests/analyze/test_unreadable_left_out.py`, `tests/loop/test_unreadable_pom_run.py`, `tests/remediations/test_unread_pom_boundary.py`, `tests/report/test_unreadable_pom_flag_help.py`); the e2e fixtures are unchanged. |
| Review | A new agent, given the contract and the code, started everything: the classifier removal and the kept case against fake repositories (401, 403, 500, refused, time-out, two that disagree); the broken-pom kinds (whole pom in a comment with and without an XML declaration, zero bytes, an unescaped `&`) with the chained remediation and a remediation-only run; the company shape in the upgrade way with the EAR in the main module list (another version: exit 0, build ok, upgrade applied; the same version: exit 2 on Maven's `duplicated in the reactor`) and, with the code before the change, the reported refusal; 22 small trees against the parser and the boundary check. No defect on the contract's main paths. One defect: a `<module>` spelled in another case than its folder counted as "not listed" while Maven reads the pom on Windows and macOS, so both reports contradicted the build: fixed in the parser and in the boundary check (a reference equal when case is ignored names the pom). Wording fixed: the left-out line says that what the pom would build was neither converted nor built; a repository that refuses is not called "did not answer"; the kept group no longer says "not confirmed" for a jar known to be absent. Hardening: a coordinate with a character outside `A-Z a-z 0-9 . _ -` is never sent to a repository or the local repository; a version equal to the target in another spelling is not a subject. Accepted as it is: a dependency without a version and with a `<type>` other than jar gets its management entry with that type. |
| Tests | The whole suite after the review fixes: 20591 passed, 2 skipped. New: `tests/fwupgrade/test_pomplan_classifier.py` (with five real-Maven tests: the tree resolves after a removal, and Maven names the classifier jar where it is kept), `tests/analyze/test_unreadable_left_out.py`, `tests/loop/test_unreadable_pom_run.py`, `tests/remediations/test_unread_pom_boundary.py`, `tests/report/test_unreadable_pom_flag_help.py`; the jar lookup and its coordinate check are tested in the first of these files. Real runs (fake LLM, JDK 21, real Maven) by the investigator, both implementers and the reviewer. |
| Known, not fixed | A tree Maven itself refuses (aggregator and module with one groupId:artifactId:version in the main module list): a run that keeps the structure ends on `duplicated in the reactor`; a full migration ends `build=ok` with 「자동 변환 실패」 first because the restructure merges the EAR away. `aggregator._same_coordinates` (the sentence about a profile entry after a run) still compares groupId:artifactId only. The WARNING lines of other readers (build extensions, dependency tree, the rewrite runner) and the `version_tidy_notes` journal entry still name a left-out pom. A classifier in plugin configuration (`artifactItem`) is not looked at. A dependency without a version whose chain pins the plain artifact above the target follows that pin after its classifier is removed. A ZIP whose entry names use `\` is refused at intake with the no-pom sentence (reproduced; not known to be a company case). |
| Not tried | A real repository manager (how it answers HEAD for a jar), the company's projects, the web upload, the cluster. |

## Status — 2026-12-22, a framework declared under another group id, and no LLM write under `.mvn/` (v2.1z-ep)

Two more reports from framework-upgrade runs at the company. (1) "이거 이상한 에러가 있는데 … upgrade.min_version … 보다
낮습니다. 라는 에러가 나오는데 이게 뭔소리여 … artifactid로 … 검색하면 … 버전이 있어. 이게 공식 버전이 맞는데 얠
못잡는건가? 아니면 버전 비교 에러가 있는건가?" Neither: the project declares the framework's core under a team's own
group id (the team re-uploaded the jar), sbmig read the framework's group id from the project's pom and asked the
repository for exactly that `groupId:artifactId`, under which only old versions exist. The user: "자체 groupid로 올려
쓰는 시스템도 여럿있어. 이거 오픈소스 라이브러리도 이렇게 쓰는 시스템들이 있는데 … 이게 범용적으로 가야 오류수정이
손이 덜가긴 하는데" (about 30 systems for the core alone), then, after asking the business owners: "관련 라이브러리들은
전부 … 그룹id에서 찾아오도록만 하자!" (the library under the framework's own group id is the official one, every other
group id is a system's upload). (2) "왜 .mvn 의 settings.nexus.xml을 수정만 하다가 끝나지? 우리 .mvn 무시 아니었나?"
The build ignores the project's `.mvn/`; the fix loop's LLM was not told, and the script API refused writes only under
`.git/` and build output. Asked about a framework artifact the repository does not serve, and forbidden to change the
framework's version or parent, the LLM edited the project's settings file; the build did not change, the attempt was
rolled back, and the case was asked again up to its cap. The user's follow-up, "일반 프로젝트들은 .Mvn 디렉토리를 왜
llm이 안건드리고 잘했지?": nothing protected them; their errors are compile errors, or artifacts a pom edit can
replace. Contract: `docs/INTERFACES.md` "v2.1z-ep"; rule P2g in `docs/FW-UPGRADE.md` section 4; notes:
`docs/notes/fw-upgrade.md`, `docs/notes/build-and-llm.md`; operators: `agent-doc/30-framework-group-id-mvn-guard.md`.

| Part | State |
|---|---|
| The framework's own group id | Done. Setting `upgrade.group_id` (empty = byte-identical). With it the family is recognised under the declared and the configured group id, the target version, the floor check and every "published at the target" answer (also rule P2c's jar lookup) use the configured one, and the pom plan moves the declarations there with the version: dependencies, management entries, the framework parent, the entry P2 writes for a version-less dependency; a group id property only when every use moves; a duplicate made by the move is deleted only when the other declaration covers it, and named. Item `GROUP_CHANGED`, count `groups_changed`, report group 「프레임워크 공식 groupId로 바꾼 의존성」 in both layouts |
| The refusal sentence | Done. Without the setting, "below upgrade.min_version" now names the coordinates the project declares and the setting to use when the framework is published under another group id (English and Korean) |
| Scope chosen | The framework family only, by one setting. A general rule for other libraries a team re-uploaded under its own group id (identity from the jar's own `pom.properties`, a same-jar check, coordinates changed at intake) was discussed and is NOT built: it waits for a failing run of such a project |
| The other ways | Read only: the conversion and the reduced ways look up no framework release and treat a project that declares another group id as before. Nothing changed there |
| `.mvn/` is off limits for an LLM answer | Done. Script API writes (`write`, `create`, `replace`, `sub`, `delete`, `move`, `pom().save()`) and `<edits>` answers under any `.mvn` folder are refused with the reason; reads stay; the helper API rules and the structure review prompt say that the builds read neither `.mvn/` nor a Maven settings file of the project |
| The reason reaches the next request | Done. A refused script already showed `run: error — PathRefused: …`; a refused `<edits>` answer now adds `run: rejected — <reason>` (every refused path, also `.git/`). An attempt without it renders byte for byte as before |
| Deploy | No manifest, pod or CPU change. The company writes the framework's own group id into `upgrade.group_id` of its configuration (a company value, not in the repository), rebuilds and pushes both images and restarts the web pod |
| Documents | `docs/FW-UPGRADE.md` (identity row, rule P2g, code `GROUP_CHANGED`, U56 / U57, not done), `docs/INTERFACES.md`, `docs/PROGRESS.md`, `docs/workflow/03-migration-framework.md` + the regenerated code map, `agent-doc/16-framework-upgrade.md`, new `agent-doc/30-framework-group-id-mvn-guard.md`, `agent-doc/04-cases-scripts-kb.md`, `docs/migration-agent/framework-kb-script-prompts.md`, two notes entries with their index lines |
| Fixture | None new. The group id tests build their trees from the stand-in framework (`tests/fwupgrade/standin.py`, the core re-published under `com.example.sys` in a private local repository); the `.mvn` run used a scratch copy of `fixtures/projects/missing-artifact` with a `.mvn/settings.nexus.xml` |
| Review | A new reviewer started what was built: real `sbmig run`s (JDK 21, real Maven, replayed LLM) against a private local repository with the framework family re-published under `com.example.sys`. The company shape (a tree without a root pom and a reactor; version property, group id property, management in the aggregator, version-less module dependencies, a `<classifier>`) ended exit 0 with the build passing and `com.example.fw` at the target in the final poms; with the setting empty or equal to the declared group id the project tree and the report equal the code before the change (the refusal sentence and the journal's `groups_changed: 0` apart); about 40 attempts to write under `.mvn/` (path tricks, case, links, moving or deleting a parent folder, `<edits>`) were refused and reads worked. Three defects, fixed: a family module under the team's group id beside a core already under the official one was not moved (the old core stayed in the WAR); a moved `<exclusion>` let the old jar back in, so exclusions are never edited; the deletion of a duplicate after a move kept a test-scoped declaration and dropped the compile one, so a declaration goes only when the other covers it and two that differ are kept and named. One more for the guard: a `.mvn.` or `.mvn ` segment (Windows trims the trailing dot or space) is refused |
| Known not fixed | A library that itself depends on the framework under the old group id (a team library built against the team's upload) still brings the old jar: the artifact holds both jars, the build passes and nothing reports it (the owners rebuild that library or add an exclusion). A group id property defined only inside a profile: the project is not recognised as a framework project (as before). An element pinned above the target stays under its old group id. With a `<classifier>` kept by rule P2c, a family module that depends on the plain jar brings both jars. The list of library changes shows a move as one added and one removed dependency. A Maven settings file outside `.mvn/` can still be edited by an answer. The refusal reason in the next request is cut at 300 characters |
| Not tried | The company's repository manager; a re-uploaded jar that differs from the official one; a `framework.artifacts` pattern that names group ids (the steps after the upgrade then need the official group id in the pattern); the guard on Windows |
| Tests | New `tests/fwupgrade/test_pomplan_group.py` (45 unit tests and 3 with real Maven: the planned tree resolves the official core, the refusal without the setting, a mixed tree with an excluding team library), `tests/script/test_script_mvn_guard.py`, `tests/loop/test_fixloop_mvn_guard.py` (the real fix loop and runner), `tests/fix/test_edits_refusal_shown.py`; report rows in both layouts; three prompt hashes re-pinned for the new rules sentence. Whole suite: 20728 passed, 2 skipped |

## Status — 2026-12-22, a listed framework classifier is removed without asking, and no LLM edit of a pom the run left out (v2.1z-eq)

Two follow-ups after the company ran v2.1z-ep. (1) The build still asked for the framework's jars with the as-is
`<classifier>` at the new version. Rule P2c removes a classifier only when every repository answers that the
classifier jar is absent and the plain jar is there, and at the company that answer does not come (the cause was
not seen from here; the rule keeps on doubt by design). The user: "classifier에 … 붙은 애들은 임의로 다 때도 되지
않나? 나중에 프로젝트들이 필요하면 붙이면 되니까". (2) "여전히 batch/pom.xml이 디버그로 sbmig.build.depchanges에서
does not parse가 나오는데 이거 그냥 지워버려도 되지 않나? … 로직에 이상 없으면 냅두고!" The build does not read that
pom, but `depchanges` reads only poms a fix attempt changed: an LLM script that rewrote every pom had edited it.
Contract: `docs/INTERFACES.md` "v2.1z-eq"; notes: the follow-up bullets in `docs/notes/fw-upgrade.md` and
`docs/notes/build-and-llm.md`; operators: `agent-doc/29-classifier-unread-pom-copies.md`.

| Part | State |
|---|---|
| `upgrade.drop_classifiers` | Done. A classifier the operators list is removed from the framework family (P2c's subjects) without a repository request, named in the removed group as removed by the setting. Empty setting = byte-identical |
| Other dependencies | NOT built, on purpose: where sbmig does not change the version, the classifier jar may be the only jar the repository has, and removing the classifier breaks a build that passes today. The plan for them is a zero-LLM try when the build cannot find `g:a:jar:<listed classifier>:v`; it waits for a failing run. Told to the user |
| The group's sentence | Reworded in both layouts: it said that no repository has the classifier jar, which is not true for an item removed by the setting |
| A pom the run left out | Done. An attempt (script or `<edits>`) of the migration's fix loops or the end-of-life completion that changed such a pom is refused whole through the fix loop's `edit_guard`; the structure review's edits likewise; the request names the left-out poms in "Scope of this run". The file ships as uploaded; it is not deleted |
| Edit-guard refusals | Every edit-guard refusal now shows its sentence in the next request (`run: rejected — …`), also the guards that existed before; a request without a refusal is byte-identical |
| Deploy | No manifest, pod or CPU change. The company adds its classifier value to `upgrade.drop_classifiers`, rebuilds and pushes both images and restarts the web pod |
| Documents | `docs/FW-UPGRADE.md` (P2c row, U58), `docs/INTERFACES.md`, `docs/PROGRESS.md`, `docs/workflow/03-migration-framework.md` + the code map, `agent-doc/16-framework-upgrade.md`, `agent-doc/29-classifier-unread-pom-copies.md`, two notes bullets (no new index line: they extend the entries of v2.1z-eo and v2.1z-ep) |
| Fixture | None new: `tests/fwupgrade/test_pomplan_drop_classifier.py` builds its trees; the guard's real run used a scratch copy of `fixtures/projects/missing-artifact` with a commented-out `BATCH/pom.xml` |
| Review | No separate reviewer for this small increment: each implementer ran a real `sbmig run` (the classifier removed, exit 0, build ok, the final pom without it; a script rewriting every pom refused, the left-out pom's sha1 equal in the input, the run folder and `result.zip`, the reason and the scope line in the requests), and the PM read the diffs |
| Known not fixed | The structure review's prompt does not name the left-out poms (its edits are discarded after the fact). The verify-guide request does not carry the line. The reduced and upgrade ways were not run for the guard (same loop object, read from the code). Why the company's repositories do not give the clean answer to P2c is not known |
| Tests | New `tests/fwupgrade/test_pomplan_drop_classifier.py` (27 unit tests and 1 with real Maven: after the plan Maven resolves the plain jar) and `tests/loop/test_left_out_pom_guard.py` (the real runner and `apply_edits`); report rows in both layouts; no pinned prompt hash moved. Whole suite: 20767 passed, 2 skipped |

## Status — 2026-12-22, the upgrade box of the page says the build passed when it did (v2.1z-er)

The user sent a photo of a finished framework-upgrade run and asked "이거 지금 소스 이관을 못한거야?". The run was a
hollow reactor (`hollow-reactor`: the modules hold no sources, the sources are in a folder no module compiles): the
title said 「빌드는 통과했지만 소스가 이관되지 않았습니다」 and the status carried `build_passed: true`, while the
framework box on the same page said 「빌드는 통과하지 않았고, 남은 빌드 오류는 보고서에 있습니다」. The box read
`success` as "the build passed".

| Part | State |
|---|---|
| The box | Done. `setFwEnd` keeps `build_passed` of the finished status, and the box says 「빌드가 통과했습니다.」 when the build passed although the run is not a success. A failed build reads as before |
| The question itself | Answered, not built: yes, the sources outside the modules were not converted. The step that moves such sources into the module and proves the as-is artifact equal (`normalize_step`) runs only in the full migration (`wanted`: not in a reduced-scope run, which the upgrade way is), so a framework project of this layout ends like this. Asked the user how the module's pom brings the outside folder in before designing it for the upgrade way |
| Tests | One more case in `tests/web/test_framework_mode_upgrade.py` (the page's script under Node) |

## Status — 2026-12-22, a framework project that builds from folders outside its modules is normalised too (v2.1z-es)

The same photo as v2.1z-er: a framework-upgrade run that ended 「빌드는 통과했지만 소스가 이관되지 않았습니다」
(`hollow-reactor`, exit 2). The modules under `APP/` hold no sources; the web module's pom compiles and copies
`../../DEV` (a compiler execution with its own source roots, an antrun execution at `initialize`), so the recipes
never read the sources. The user sent five photos of that pom and said: "다른 프로젝트에 앤트런으로 돌리는경우 빌드된걸
비교해서 최종빌드해서 맞추는 과정이 있듯이 맞추면 안되나? 얘도 각 프로젝트마다 어떻게 빌드할지는 다 다를테니", then "우리 기존
프로젝트도 파일들은 옮겨주지 않았나?", then "원래 이관되면 web디렉토리 아래에 다 들어가는게 맞아!!". A full migration has
had that step since v2.1z-da (build the upload, list the artifact, move the outside files into the module's standard
folders, take out of the pom what read outside, rebuild, compare both ways); `normalize_step.wanted` kept every
reduced-scope run out of it, on the idea that a framework run keeps the project's structure. Contract:
`docs/INTERFACES.md` "v2.1z-es"; notes: the follow-up bullet of the normalisation entry in
`docs/notes/restructure.md`; operators: `agent-doc/18-packaging-check.md`.

| Part | State |
|---|---|
| Framework ways | Done. The ways `upgrade` and `reduced` run the normalisation when `normalize.framework` is true (default); `convert`, the remediation and a dry run never. After it passed, the same framework run goes on on the normalised tree: the recipes rewrite the moved sources, the upgrade finds the web module. The analysis, the planning and the upgrade needed no change |
| Not passed | As before this increment: everything back, `hollow-reactor`, exit 2, the reason in both reports. `normalize.framework: false` gives the earlier reports and tree |
| Wording | A normalised run never says the project's structure was kept: reports, hand-over lines, the Korean guide and the page's framework box (planned, running, finished) say the files outside the module were moved and nothing else of the structure changed |
| The company pom's shapes | Done, in every way: the WAR is read where the war plugin's own execution writes it; the removed compiler execution's level goes to the plugin level, with its resolved value when it was a property; a switched-off `default-resources` is switched on when resources are placed; `.java` copies in the classes folder are named and not carried, a `.java` without a class is a resource; a bundled jar the build copied from the upload into `WEB-INF/lib` is moved and proved by bytes |
| Files fed to another module | Decision: the move goes on. The files a removed antrun task put into a folder another module (the EAR) packages are all listed in the report with their upload file, and the packaging section no longer reads as complete. Placing them in that module automatically is NOT built (the EAR pom was not seen; the user was told and asked whether the EAR is still deployed). Refused when what was written there cannot be named |
| Packaging check | A file the applied upgrade replaced (a dispatcher XML) counts as found; it was reported missing once the check had something to compare in an upgrade run |
| Fix-loop scope fact | After the upgrade moved the framework to `upgrade.group_id` (v2.1z-ep) the fact named a coordinate the pom no longer declares; it now names the declared one |
| Deploy | No manifest, pod or CPU change. Both images rebuilt and pushed, the web pod restarted. A Java 6 / 7 level project needs `build.asis_java_home` (shipped switched on, `/opt/java8` of the build image); without it the normalisation is refused and the run ends as before |
| Documents | `docs/INTERFACES.md`, `docs/PROGRESS.md`, `docs/FW-UPGRADE.md` (step 2, U59), `docs/workflow/02-migration.md`, `docs/workflow/03-migration-framework.md` + the code map, `agent-doc/18-packaging-check.md`, `docs/notes/restructure.md`, `docs/notes/fw-upgrade.md`, `fixtures/projects/README.md` |
| Fixtures | `fw-upgrade-outside-sources` (way `upgrade`: normalised, moved sources on jakarta, exit 0) and `company-outside-exploded` (the photo's shapes in a full migration, with a pom that is commented out whole: the registry's pom readers skip it by name) |
| Review | A separate reviewer built the photo's shape as a framework project under the company's settings (`upgrade.group_id`, `upgrade.drop_classifiers`, a commented-out BATCH pom) and ran it. First verdict: do not push. The contract's own shape failed the build (the execution's level was a property; the normalisation copied the reference and the recipes rewrote the element only); a bundled jar left the WAR; fed files went unseen when the build folder lay outside the module; one fed file was not named; a page sentence was false; 5,000 includes on 20,000 files ran past 900 s. All fixed by the implementers and rerun by the reviewer: exit 0, build ok, compiler level 21, the WAR starts with `java -jar` and six pages answer 200; four fixtures without outside folders equal HEAD in report, events and tree |
| Known not fixed | An EAR's own entries are not listed, so neither the proof nor the packaging check sees the fed files. A framework result has two WARs (the kept execution's plain one at the as-is place, the executable one under `target/`). A jar an antrun `jar` task built is outside the proof. In a full migration a moved bundled jar nothing references is not declared (the restructure's rule of v2.1z-j) and is not in the Boot WAR; the hand-over says so. A framework project that is not normalised and sets its compiler level through a property is still left to the fix loop. `outputFileName` is carried to the plugin level |
| Not tried | The real company project; Windows; a browser; a real LLM; `-m integration` as a whole; the way `reduced` on the photo's shape |
| Tests | New `tests/loop/test_es_normalize_framework.py`, `tests/report/test_es_normalized_framework_report.py`, `tests/web/test_es_page_normalized.py`, `tests/fix/test_es_scope_group_move.py`, `tests/analyze/test_packaged_outputs.py`, `tests/restructure/test_normalize_exploded.py`; extended `tests/restructure/test_normalize_rules.py`, `tests/loop/test_normalize_maven.py` (real Maven), `tests/report/test_normalize_lines_ko.py`, `tests/report/test_upgrade_followups_ko.py`, the fixture registry. Whole suite: 20893 passed, 2 skipped |

## Status — 2026-12-22, the normalisation asks git once about its sources (v2.1z-et)

The first company run of v2.1z-es (a Windows PC) wrote "packaging check: as-is side listed" and then nothing for
twenty minutes. The thread dump the user made (`dump-threads` in the run folder) showed the planner at
`missing = [s for s in srcs_l if s not in tracked(srcs_l)]`: the tracked question was asked again for every source,
and every question started `git ls-files` once per 200 paths. Some hundred files outside the module meant thousands
of git processes; a fixture with ten files never showed it. The line is as old as the step (v2.1z-da).

| Part | State |
|---|---|
| The planner | Done. `plan_normalization` asks `tracked` once for all sources |
| The git lookup | Done. `normalize_step._tracked` makes one `git ls-files -z` call for the tree and picks the names; no path goes on a command line |
| Decision on the EAR | The user: the result is deployed on the embedded Tomcat, the EAR is not deployed. Placing the files a removed antrun task fed to the EAR's folder is not built (the EAR pom, seen since, only packages the folder the web module's build fills) |
| Seen in the same log, not changed | The project as uploaded did not compile on that PC with either JDK (a package of a bundled jar no pom declares was not found), so its normalisation will be refused with that reason until the as-is build compiles there |
| Tests | `tests/restructure/test_normalize.py` (one question for 300 sources), new `tests/loop/test_normalize_tracked.py`. Run before the push: `tests/restructure`, the normalisation tests of `tests/loop`, `tests/docs` |

## Status — 2026-12-22, a module that builds from outside folders is normalised also when the upload does not compile here (v2.1z-eu)

After v2.1z-et the company project would have been refused: as uploaded it compiles with neither JDK on that PC (a
package of a bundled jar no pom declares; a compiler level the migration's JDK rejects). The user: every project
builds in its own way, so making each original compile here is not the answer; move, fix, and say that the upload did
not build ("빌드가 실패하면 일단 다 옮기고 수정 루프 돌린후 빌드 성공시킨다음 처음 빌드가 안되어서 이렇게 수정했다
안내"). The user's other idea, asking an LLM where an antrun copies files, is not needed for this: the places are read
from the artifact the as-is build made. It stays the answer for an upload whose build makes no artifact at all, which
moves nothing today; named, not ordered.

| Part | State |
|---|---|
| The setting | Done. `normalize.uncompiled` (default true); false gives the refusal of before |
| Uncompiled sources | Done. With a compile error in the as-is log the unaccounted java files move by the compiler's source folder to `src/main/java`; their `.java` copies in the artifact are copies of sources, not resources |
| The proof | Done. No class of the normalised module is compared in this case (javac with errors writes a partial class set that depends on file order: a per-file exemption undid a real run); everything else as before |
| What a run says | Done. Journal `uncompiled` / `compile_error`, record kind `uncompiled-sources`, a log line, one report paragraph and one hand-over line in both languages; the opening sentence claims no class comparison in this case; the kept listing carries the upload's own first error and both JDKs |
| Which as-is build is the reference | Done. When neither JDK compiles, the listing of the as-is JDK's build is used (the project's own plugin versions), and its proof build is taken although it does not compile. Found by the implementer: on the migration's JDK the unpinned war plugin removes the jars an Ant copy put into `WEB-INF/lib` from the artifact of a second build in the same copy |
| A listing that lost files | Done. Such a listing carries `outdated_deleted` (read from the war plugin's own log line) and moves nothing, compiled or not. Before, a project only the migration's JDK compiled lost its bundled jars from the result without a word (the same in the commit before) |
| Deploy | No manifest, image, pod or CPU change. The cluster and the PC already set the as-is JDK |
| Documents | `docs/INTERFACES.md` (section v2.1z-eu), `agent-doc/18-packaging-check.md`, `docs/workflow/02-migration.md` and `03-migration-framework.md` with the code map, `docs/FW-UPGRADE.md` (U60), `docs/notes/restructure.md`, `docs/notes/build-and-llm.md`, `docs/PROGRESS.md` |
| Fixture | `company-outside-uncompiled` (a source uses a class of a bundled jar no pom declares; war plugin 3.2.3) |
| Review | First verdict "do not push": the report said the classes were compared and, in the next paragraph, that they were not; without an as-is JDK the run ended exit 0 with the bundled jars missing and a false sentence. Both fixed, rechecked with real Maven by the same reviewer: "push". The company shape (as-is JDK 8, war plugin 2.2, an Ant copy of `lib/**`, neither JDK compiles, framework upgrade way): sources under the module, every jar in both result WARs, the missing package wired without an LLM call, exit 0. Outside the case equal to the commit before on `company-outside-exploded`, `fw-upgrade-outside-sources`, `fw-upgrade-basic`. Scale: 602 java files and 301 jars, 2.2 s from the first listing to the proof build |
| Known not fixed | The switch does not cover the choice of the reference build. A site without an as-is JDK whose project needs the war plugin unpinned and copies jars with another plugin is refused, and so is a project only the migration's JDK compiles whose listing lost files (a fresh copy for every ladder build, or the as-is JDK's listing through the new path, would let them through). The Korean refusal for it names no JDK and no next step. A wired bundled jar is in the executable WAR twice. An upload whose build makes no artifact moves nothing |
| Not tried | Windows, a tree of company size, a real LLM, nested source roots, war plugin 3.3.0 / 3.3.1 |
| Tests | New `tests/restructure/test_normalize_uncompiled.py`; extended `tests/loop/test_asis_jdk.py`, `test_asis_jdk_maven.py`, `test_normalize_layout.py`, `test_normalize_maven.py`, `tests/report/test_normalize_lines_ko.py`, `tests/fixtures/test_fixture_projects.py`. Whole suite: 20930 passed, 2 skipped |

## Status — 2026-12-22, comment pass for the hand-over: function docstrings say what the function is for

The user, before handing the code over: the comments are clean, but function descriptions with no purpose in them, or
that only say an empty list comes back, were shortened too far; rewrite them for a person who has just received the
code ("이제 막 인수인계 받는 사람이 읽는다 생각하고"). Only docstrings and `#` comments changed.

| Part | State |
|---|---|
| The rule | Done. `docs/v2/CODE-COMMENTS-KO.md` section 3.2: the first sentence says what the function does and what that is for (who calls it and when, as a role); an empty value / None is explained (which case it is, what the caller does); a trivial helper keeps one sentence; only what was read in the code is stated; a function only tests call gets no claimed use. Two before / after examples from this pass |
| Candidates | 1,799 of 8,176 functions under `sbmig/`, picked by rule: written since the last comment pass with no Korean docstring or one sentence (1,331), a body of 12+ lines with no Korean docstring (362), "빈 목록 / 빈 문자열" in two sentences or fewer (277), one sentence of 45 characters or fewer on a body of 8+ lines (107) |
| Rewritten | 1,617 docstrings in 183 files by five implementers on disjoint packages; 226 candidates left as they were (trivial helpers, plain constructors, already at the level, the CLI help texts). English-only prose comments in the touched files became one Korean line |
| The code did not change | Proven per file: the AST without docstrings equals the commit before, and the text of every code line is the same, spacing included. The second check was added after the review found 8 code lines that had lost a space (`x =value`) next to an edited docstring; the AST check cannot see that |
| Review | A new reviewer checked a random 130 of the rewritten docstrings against the code and the callers: "do not commit yet" (4 false sentences, 1 unverifiable, 2 that lost a fact, the 8 spaces). Nearly every false sentence gave ONE case of an empty / None / True result as if it were the only one. Each implementer then reread all of its docstrings against every `return` and the call sites and changed about 340 places. Recheck on a fresh 100: 99 right, one false sentence corrected, verdict "commit". The reviewer's estimate of false sentences left in the 1,617: about 15 (range 1 to 90; the sample is small), most likely in `sbmig/report/` and `sbmig/web/` |
| Found in the code, not fixed | (1) `deleted_keys` in `sbmig/report/eol.py`: when the final scan does not finish, the Korean guide can call settings the project still has "removed by the conversion" (the English section guards against it; reproduced). (2) `sbmig/web/app.py`: an allowed-origins value with no host lets a malformed `Origin` pass the cross-site check (needs a wrong setting; reproduced). (3) `_Ctx.item` in `sbmig/fwupgrade/pomplan.py` drops duplicates by code and text only, so the same notice for two poms is kept once (read, not reproduced). (4) About fifteen functions no code under `sbmig/` calls; an `if True:` wrapper in `sbmig/build/log_parser.py`. The older English note in `sbmig/errors/resign.py` that made a false claim was corrected with its Korean line |
| Tests | Whole suite: 20930 passed, 2 skipped. A run made while the implementers were still editing failed two worker tests: the test and the worker each hash the source tree for the version, and an edit between the two made them differ; they pass with nobody editing |

## Status — 2026-12-22, three defects found while the comments were rewritten (v2.1z-ev)

The user, after the comment pass listed what looked wrong in the code: "아까 주석 잡다가 에러있을거로 본거 수정하자!".

| Part | State |
|---|---|
| Removed settings | Done. `deleted_keys` answers only for a finding that was fitted and whose final scan finished. Reproduced: an unfinished scan, and a run with no project view, made both documents name a setting as removed by the conversion. Both documents now say once that the final project could not be checked to the end, and nothing about what is left or removed |
| Allowed origins | Done. An entry without a host is left out and an unreadable `Origin` never matches. Reproduced wider than first read: `https://`, `://`, `https://:8443`, `:8443` let a cross-site request through |
| Pom plan | Done. `UNREADABLE`, `PARENT_KEPT`, `BOM_PIN_KEPT` keep one item per pom; the other codes one per artifact. All three reproduced with trees (the unparsable case needs a pom whose bytes disagree with its encoding; a plainly malformed pom was already named) |
| Not done | The functions no code calls (about fifteen) and the `if True:` wrapper stay: not defects. `https://*` still reads as `*`. When the fit raises and a completion record says `not-finished`, the record's leftover is not shown (the unfinished-scan rule) |
| Deploy | No manifest, image, pod or CPU change. `deploy/ENV.md` says a host-less value is ignored |
| Documents | `docs/INTERFACES.md` (section v2.1z-ev), `docs/FW-UPGRADE.md`, `deploy/ENV.md`, `docs/notes/reports.md`, `docs/PROGRESS.md` |
| Review | A new reviewer rendered 1,176 findings in both languages against the commit before (a finished scan reads the same), judged 9,860 setting / request pairs (no well-formed setting differs; every change is from let through to refused), rebuilt the three pom cases and ran a changed copy of `fw-upgrade-rootless` to the end (exit 0, both poms named). Verdict "push"; the Korean line was reworded after it. The new tests fail on the source of the commit before |
| Not tried | A real run whose final scan does not finish, a real browser, full runs with `BOM_PIN_KEPT` or `UNREADABLE` items |
| Tests | New `tests/report/test_eol_deleted_keys_incomplete.py`, `tests/loop/test_tidied_pin_of_two_poms.py`; extended `tests/web/test_cross_site.py`, `tests/fwupgrade/test_pomplan.py`; two expectations changed (`tests/report/test_handover.py`: its tree is not a git tree, so its scan never finished; `tests/report/test_library_completion_report.py`: two hand-built findings carry the note a finished fit leaves). Whole suite: 21143 passed, 2 skipped |

## Status — 2026-12-22, code map: the search works, a description reads lead first

The user: "검색기능은 안되더라! 이건 수정 해야해!" and, for the descriptions, improve the readability only where it helps.

| Part | State |
|---|---|
| Search | Done. Cause: a filtered row got the `hidden` attribute, and the row's own `display:grid` showed it again; the hits also sat thousands of pixels below the unchanged overview, so typing changed nothing on screen. Now the attribute wins, the overview folds away while a search is on, hits are marked, a count is shown, table rows and section titles are searched, words are ANDed, Enter walks the hits, Esc clears and restores which sections were open |
| Descriptions | Done. The first sentence (what the function does) is in the text colour, the rest dimmed; a description over 180 characters with three or more sentences is laid out a sentence a line. An open section's title stays under the header; nested rows get guide lines |
| Checked | In a browser against the built page: 19 rows for `normalize` and every shown row holds the word; two words, Korean, a setting name, no hit, clearing (same open sections, no mark left, same text); a link to a row while a search is on |
| Not tried | Edge on the company PC; the dark colour scheme by eye |
| Tests | `tests/docs/test_codemap.py` (two new) |

## Status — 2026-12-23, the as-is side is read from what the build did (v2.1z-ew)

A company framework-upgrade run still ended `hollow-reactor` after v2.1z-es / et / eu. The user sent eight check outputs
and three pom photos, then: "이게 근데 이 로그들이 크게 의미가 있는거야? 프로젝트마다 설정들이 다 다를텐데??". The answer taken:
a fact is read from what the build did (the files it wrote, the lines Maven printed) wherever that is possible; a pom is
read only to edit it; where a pom must be read and is not understood, the step refuses with a reason.

| Part | State |
|---|---|
| Artifact | Done. A module whose packaging is not `war` / `ear` / `pom` has the WARs its build wrote below `target/` read first and credited to it (the company web module is packaging `jar`, its WAR is made by a war-goal execution into another folder; the listing took the empty lifecycle jar and credited the WAR's entries to the EAR) |
| Compiled or not | Done. `Compiling N source files to <dir>` in a compiler `compile` section with no class file in `<dir>` counts as "did not compile" when the listing holds no class of that module; `[ERROR] error: <text>` in such a section is a compile error whatever the text |
| Source folder | Done. `<compileSourceRoots>`, `<includes>`, `<excludes>` written as text are read like the child form |
| Never silent | Done. An uncompiled original whose classpath `.java` files lie under no source folder of a compiler setting the edit removes is refused with a reason naming the pom, the folder and the count; before, such files would have gone to `src/main/resources` |
| Fixture | `company-jar-exploded`: the photographed forms kept (packaging `jar`, text source root, plugin-level `fork`, the EAR without parent or dependency) |
| Review | A new reviewer ran the old and the new code on five existing fixtures (no difference), the new fixture with and without the as-is JDK, a forked javac that fails without a word, the compiled way, the upgrade way and the refusal. Two of its findings changed the rules: a logged folder without classes says nothing when the module's classes are in the listing (a build that jars and deletes a second output folder), and a WAR found by the walk never stops a listing or takes another project's entries |
| Known | The cause of the silent compile on the company PC is not known (the forked javac's output is not in the log). The upgrade's report shows the as-is packaging (`jar`) for a module it set to `war`. A WAR without a Maven descriptor that another build put below a jar module's `target/` is read as the module's. The raw log says "first error:" before the no-class fact |
| Tests | whole suite |

## Status — 2026-12-23, a jar file the build takes from the repository is removed (v2.1z-ex)

The user: "이거 안쓰는 jar들은 다 지우자. pom에 명시가 된것들은." and "메이븐에서 끌어올 수 있는건 가져오고 못가져왔을때 jar 임포트
쓰기로했자나! 파일은 안지우고! 이거 안지우니까 취약점 검토에 이 jar파일까지 끌려가서 … 못찾는건 그대로 임포트!!". No flow ever deleted
a bundled jar file: the file was packaged beside the upgraded library and travelled with the result into the scan.

| Part | State |
|---|---|
| Step | Done. After the final build passed, a jar file whose library the build resolves is removed, a rebuild confirms the result's artifacts hold the library where a container reads it, anything unconfirmed goes back. `layout.remove_bundled_jars` |
| `provided` | Done. A declaration that was `provided` only because the file carried the library loses the scope (in-tree poms only, never a container API) |
| Reports | Done. Both renderers, Korean patterns for every reason; a put-back that fails is its own state and attention flag |
| Also | The upgrade's reports show a module's packaging after the upgrade (`war` for the jar-shaped company module) |
| Fixture | `fw-upgrade-bundled-libs` |
| Not built | Remediation-only runs; a content comparison; jars no build resolves; the original of a system-scope jar; an EAR's `lib/` |
| Tests | whole suite |


## Status — 2026-12-23, a file name with Korean letters in an artifact is read as written (v2.1z-ey)

A company run put its normalisation back because of one page. The as-is WAR came from an old `maven-war-plugin`,
which stores entry names as UTF-8 without the ZIP flag that says so; the listing read the page's Korean name as
cp437, the normalisation created the file under that name, and the rebuilt WAR no longer held the entry.

| Part | State |
|---|---|
| Listing | Done. Every entry name `sbmig/analyze/packaged.py` reads from an archive is restored by the rule an upload is unpacked with (`fix_zip_name`: a name without the flag is read as UTF-8, then cp949, else kept) |
| Effect | The normalisation places such a file under its own name and the proof compares like with like; the as-is / result comparison no longer calls the file missing |
| Fixture | None. The unit tests build their archives; a fixture copy with such a page was run with real Maven before and after |
| Tests | whole suite |

## Status — 2026-12-23, the page says which build is running (v2.1z-ez)

The people who deploy are not the infrastructure team: one tag is pushed every time, and after a restart nothing on
the page said whether the new image had arrived.

| Part | State |
|---|---|
| Image | Done. Both Dockerfiles take `--build-arg SBMIG_IMAGE_VERSION=<free text>` and keep it as an environment variable of the image (last instruction before `CMD`; not given = empty) |
| Server | Done. `contract.image_version()` (the variable, cleaned and cut at 64; without it the checkout's commit read from `.git` files) and `contract.build_info()`; `GET /api/configs` carries `build` |
| Page | Done. The last line of the main page: 「버전 … · 코드 … · 서버 시작 …」, parts the server did not send are left out |
| Build pod | Done. Its first log line and the journal's `worker_started` name its image's value; the two pods' values are not compared |
| Docs | `deploy/README.md` §1, `deploy/CHECKLIST.md` §2, `deploy/ENV.md` §7 |
| Fixture | None: no run changes. Shown on a local server with and without the variable, desktop and 360 px |
| Tests | whole suite |

## Status — 2026-12-23, the admin page shows the running work live (v2.1z-fa)

An operator could only see a run's log after downloading it. The admin page now starts with what is running.

| Part | State |
|---|---|
| Live answer | Done. `GET /admin/api/live`: waiting and running runs and those ended in the last 30 minutes (newest first, 50 at most), each with state, step, queue position, what the upload chose and what the run applied, and which logs it has |
| Log parts | Done. `GET /admin/api/runs/{run_id}/log`: the new bytes of `sbmig.log` or the remediation log since an offset, 65,536 bytes a call, whole lines |
| Page | Done. Section 「실시간」 on top: a card per run with the last 12 log lines, 「크게 보기」 follows one log; polls every 3 s while the tab is visible |
| Privacy | The answers carry no person's id. The remediation log is withheld until its final redaction pass, as in the log ZIP |
| Docs | `deploy/README.md` "관리자 페이지" |
| Fixture | None: no run changes. Shown on a local server with two fake-LLM runs of `pure-java` |
| Not verified | Job mode on a cluster, a framework project, a remediation run (tests use hand-written folders) |
| Tests | whole suite |

## Status — 2026-12-23, a normalisation whose rebuilt artifact differs in a few files is kept (v2.1z-fb)

A company run moved a module's outside files in, found ONE entry of the rebuilt artifact different, put everything
back, failed its build and went on to the remediation. The user: "파일 복사는 덜되도 빌드는 되도록 만드는게 목표인데
목표에 벗어났어".

| Part | State |
|---|---|
| Rule | Done. The move is kept when every class is the same and the other entries that differ (lost, changed, added) are at most `max(1, int(normalize.keep_differences × compared entries))`; default `0.1`, `0` = any difference puts everything back as before |
| Still put back | A class lost, changed or added; more differences than the limit; the proof build failed or had no time; an exception; an interrupt |
| Told | Flag `layout-differs` (also in `attn=`), a hand-over line naming the files, the report's normalisation section, WARNING log line, `differences` / `difference_counts` in the record and in the journal's `layout_normalized` |
| Fixture | `company-outside-sources-undone` pins `normalize.keep_differences: 0` (it is the put-back's fixture). A copy of it with the default was run with real Maven: `exit=2 build=FAIL` before, `exit=0 build=ok` after |
| Known | The final packaging comparison reads the proof's listing, so it does not name the lost entries: the normalisation's line does |
| Tests | whole suite |

## Status — 2026-12-23, a library kept under many group ids finds its Jakarta build (v2.1z-fd)

A company run was blocked on an in-house library that takes `javax.servlet` types although the repository held its
Jakarta build: the same artifactId sits there under about forty group ids and the search kept the first ten copies.
The user: "아티팩트는 이대로인데 그룹아이디가 다른게 40개씩 생기는경우도 있어", "어차피 다 뒤져서 찾아보는게 맞을거 같긴한데",
"2개는 좀 너무 작지 않을까?".

| Part | State |
|---|---|
| Table | Done. `key: "*:<artifactId>"` matches any groupId; an exact entry wins; one matching function for every reader |
| Search | Done. Every copy found is checked, same artifactId first, then highest version; caps 200 copies, 20 pages, 60 s |
| Jar scans | Done. `libraries.max_jar_scans` 20 (was 2) |
| Operators | `agent-doc/32-javax-library-table.md`: what the block means, the search order, how to write the row, what the journal shows |
| Not verified | A real Nexus (answers in the tests are made up); a Maven build; a fixture run |
| Tests | whole suite |

## Status — 2026-12-23, a run stops where a module's outside files could not be brought into it (v2.1z-fc)

A company run went on after its files were not moved, failed its build after LLM calls and reached the remediation.
The user: "파일은 복사하지도 않고 그냥 이 상황 자체가 에러인데 성공처럼 넘어갔네", then "복사가 되야하는게 전재는 맞아 …
복사가 안되면 빌드를 안하고 멈추는게 맞나?".

| Part | State |
|---|---|
| Stop | Done. State `undone` / `refused` of a known module aborts the run at the end of planning; the reason is the first item of 「확인해 주세요」, said once |
| Setting | `normalize.on_failure: stop` (default) / `continue` (the old behaviour) |
| Why nothing was moved | Done. Journal `layout_normalize_none` (`no-outside-entry`, `nothing-to-move`) and one log line |
| Fixture | `company-outside-sources-undone` expects the stop; 18 fixtures with an outside-layout hint were run with real Maven and met their expectations (1 undone, 7 normalised, 10 `no-outside-entry`) |
| Known | A project whose as-is build packaged nothing from its outside folders still goes on hollow: its own increment |
| Tests | whole suite |

## Status — 2026-12-23, a chat-style page at `/temp` (v2.1z-fe)

The business team expected "a chat page like the chat services". The user: "왼쪽에 채팅 세션 … 본인이 업로드한 프로젝트
목록으로 보여주고 채팅쪽은 굳이 타이핑 없이 파일 업로드 할 수 있는 칸만", "굳이 llm 호출 없이 … 안녕하세요, xxx님",
"이거 /temp 로 작업해서 봐볼까?". A trial beside the current page; the user decides after looking.

| Part | State |
|---|---|
| Page | Done. `GET /temp` → `chat.html`: the person's projects left, the conversation right, an attach area and no text box; fixed sentences, no LLM |
| Framework question | Done. Asked only when `POST /api/inspect` finds the framework in the ZIP's poms (read in the browser, no second upload); cannot tell = today's question |
| Greeting | Done. `GET /api/me`, name from `SBMIG_SSO_NAME_ITEM` (unset = no name) |
| Looked at | A pure-java run, a framework run with the question, a stop, an old run reopened (real server, offline LLM); queued / refused / failed / narrow window on a stub |
| Not verified | The real SSO answer's name item; Job mode; a real remediation in the chat |
| Follow-up (named, not ordered) | A bound on nested pom properties in the run's own pom reader; coming back to `/temp` after the SSO login |
| Tests | `tests/web`, `tests/deploy`, `tests/docs`; the whole suite after the push |

## Status — 2026-12-23, a javax library behind a generated registration is recognised by its class (v2.1z-ff)

A company framework-upgrade run commented a filter bean out and wrote "no jakarta build found", and the check of its
journal printed nothing: it had searched no repository. The user: "빌드 돌리면 어느걸 참조하는지가 안나오겠지..?
`cannot infer type arguments for FilterRegistrationBean<>`만 나오네".

| Item | State |
|---|---|
| Cause | The javax handling started only on the text `javax.`; with `javax.servlet-api` on the classpath javac says only `cannot infer type arguments for FilterRegistrationBean<>` |
| Rule | Done. `_javax_case`: `javax.` in the text, or an error in the generated registrations file whose line creates a library class that refers to `javax/servlet/` |
| Result | Done. The same search and zero-LLM swap as a `javax.`-worded case; on real Maven 1.0 to 1.1 with 0 LLM calls, the bean stays, the rebuild passes |
| Note for the LLM | Done. The marker's reason is only what the Dependency versions section says; nothing about repositories when no search ran |
| Unchanged cases | Nine older shapes give identical prompts, journal and tries before and after |
| Fixture | None: the integration test builds its own two library jars |
| Not verified | A whole `sbmig run`; a real model reading the changed note; starting the migrated application |
| Follow-up (named, not ordered) | A javax listener that compiles and is never seen by the fix loop; the older path's "(no repository lookup)" wording; two javax libraries in one case |
| Tests | `tests/loop` (one timing test fails under machine load, also on the untouched tree), `tests/triage`, `tests/fix`, `tests/docs` |

## Status — 2026-12-23, the review of the day's work and its fixes (v2.1z-fg)

The user, leaving for the day: "저거 검토하고 재검수 검토 쭉 이어가자!! 결함있나없나!!". Seven reviewers started
what the day had built (v2.1z-ew to v2.1z-ff) on clean copies with real Maven; fixers repaired what can harm a
project; the rest is named as a limit.

| Area | Found | State |
|---|---|---|
| Outside files (ew, fb, fc) | 4 HIGH: a file two modules share moved into one; a library module's files moved into the application; ordinary Boot / MSA projects stopped; a kept move without its `web.xml` | Done. One listing row per module; refusal for shared files; `stop` only where files would be lost; per-kind share, wired files never tolerated |
| Jar clean-up (ex, ey) | 3 HIGH: a jar loaded by path, an EAR `lib/` jar, a ZIP / script jar removed | Done. A file used outside a library folder stays; every artifact compared |
| Library search (fd) | 2 HIGH: a wrong library swapped in and kept; every query refused by a newer Nexus | Done. Class check before a swap; exact name first; a refusal is said |
| javax registrations (ff) | 4 HIGH: managed version breaks the pom; stored script reused; javax listener and Spring-based filter build green and do not run | Done. Version written where the project writes it; direct declaration; check after the build, result started in ten runs |
| Admin live cards (ez, fa) | 4 MEDIUM: wrong state words, upload time reset, running run cut | Done |
| Chat page (fe) | 3 HIGH: a small ZIP freezes the web server; two outcomes worded as success | Done. Bounded pom check; the page says what happened |
| Ordinary projects against the day before | 87 fixtures meet their expectation on both commits, 85 with the same result line, tree and report; 3 HIGH in other shapes (a jar of a `file:` repository folder and a hand-installed vendor jar removed, an MSA project stopped) | Done. The MSA project ends exit 0 again; a file whose only other copy is the local repository or a project folder stays, proven with a local repository that never saw it |
| Fixture | None: the cases are unit and integration tests that build their own small projects; the reviewers' projects stay in scratch | - |
| Documents | RUNBOOK had no `layout-differs` row; workflow 02 said planning never stops | Done |
| Left as limits | Listed in `docs/INTERFACES.md` "v2.1z-fg" | Named, not ordered |
| Not verified | A real Nexus, the company's poms, cluster, SSO, Windows | Open |

## Status — 2026-12-24, the framework upgrade's start class sits in the root package (v2.1z-fh)

Feedback of real users of the result (2026-12-24): the `@SpringBootApplication` class belongs in the root package,
not in `<group id>.boot`.

| part | state |
|---|---|
| the start class in the root package (`skeleton.root_package`), the generated classes where they were | done |
| the scan unchanged (`scanBasePackages` names the generated package) | done; started before / after, bean sets equal |
| the bean step writes its configuration classes into the scanned package | done |
| docs (`docs/FW-UPGRADE.md` 9, `docs/INTERFACES.md` "v2.1z-fh", `agent-doc/16`, `agent-doc/23`) | done |
| Fixture | none new: the ten `fw-upgrade-*` fixtures pin the new place |
| Known | Boot's auto-configuration package moves to the root package (`docs/INTERFACES.md` "v2.1z-fh") |

## Status — 2026-12-24, the JDK's own `tools.jar` as a system-scope dependency (v2.1z-fi)

A company run could not read a module's pom: a `system`-scope dependency on the JDK's `tools.jar` at a fixed path
of a developer PC.

| part | state |
|---|---|
| the declaration is removed at intake, before the first Maven call (`sbmig/analyze/jdk_tools_jar.py`) | done |
| the as-uploaded build on `build.asis_java_home` gets it back in its own copy, in the portable form | done |
| flag `jdk-tools-jar-removed`, journal `jdk_tools_jar`, one hand-over line (EN + KO) | done |
| the same declaration inside a plugin's own `<dependencies>` (removed, and put back into the as-uploaded build's copy) | done |
| no "install into Nexus" advice for it; the restructure does not relocate it | done |
| docs (`docs/INTERFACES.md` "v2.1z-fi", `agent-doc/33`, `docs/workflow/02-migration.md`) | done |
| Fixture | `jdk-tools-jar` |
| Known | remediation-only runs; a declaration arriving from a library's pom (`docs/INTERFACES.md` "v2.1z-fi") |

## Status — 2026-12-24, XML elements with an exact Java form move by rule (v2.1z-fj)

The user asked to remove `@ImportResource` as far as possible; a real run showed one `<alias>` keeping a file.

| part | state |
|---|---|
| `<alias>` whose target lies outside its file: an aliases class beside the configuration class | done; started in original and result |
| `context:annotation-config`, `context:component-scan`, `aop:aspectj-autoproxy` | done; started in original and result |
| a run with nothing to ask applies and builds its rule elements; blame takes answer and rule elements back | done |
| record `by_rule` / `elements_rule`, both renderers, Korean patterns | done |
| docs (`docs/INTERFACES.md` "v2.1z-fj", `agent-doc/34`, `agent-doc/26`, `docs/workflow/03-migration-framework.md`) | done |
| Fixture | `spring-xml-beanjava-scan` (new); `fw-upgrade-beanjava` expects one element by rule |
| Known | registration order of scanned classes; the upgrade's alias case is pinned by a loop test, on real Maven only by a scratch run; `tx:annotation-driven` and the pinned beans are later steps |

## Status — 2026-12-24, a pom no `<modules>` lists: joined through its parent, or named (v2.1z-fl)

| Part | State |
|---|---|
| A tree without a top pom: an unlisted top whose `<parent>` is a pom file of the application joins the generated root (`intake.parent_linked_poms: join`) | done |
| Hand-over line `PARENT_LINKED_LINE`, the generated root's reason, journal `parent_linked` / `parent_only` | done |
| A tree with a top pom: `UNLISTED_LINE` names the poms the root does not reach; a child of a changed pom gets the closing clause | done |
| Fixture `rootless-parent-linked-module` | done |
| Joining an unlisted pom in a tree with a top pom | not in this step |

Contract: docs/INTERFACES.md "v2.1z-fl".

## Status — 2026-12-28, a pom-only folder does not join through its parent (v2.1z-fm)

| Part | State |
|---|---|
| The join asks the pom-only question without the build-folder and `..` doubts (`paths=False`) | done |
| Rule 1 of v2.1z-ef (`_leave_out_pom_only`) | unchanged |
| Fallback: no plan without the child, the strict question decides as before | done |
| A script-only folder, an EAR that depends on the WAR | not in this step |

Contract: docs/INTERFACES.md "v2.1z-fm".

## Status — 2026-12-28, the hand-over package and the code map brought up to date (v2.1z-fn)

| Part | State |
|---|---|
| `docs/handover/HANDOVER.md`: the entry document for the developer who takes the project over (18 sections, Korean) | done; reviewed against the code, its day 2 commands typed for real, the day 3 claim proved with an equivalent run |
| `docs/handover/handover.html`: one offline page generated from the md by `scripts/handbook/build_handover.py` | done |
| `docs/handover/handover.pptx`: the same content as slides with speaker notes, built by `scripts/handbook/build_handover_deck.js` | done; not opened in PowerPoint on Windows here |
| Code map: 24 rows added to the call tables of `docs/workflow/`, rows that no longer matched the code corrected, a guide block for a first-time reader and a key on the page | done, reviewed |
| `scripts/e2e.sh`, `scripts/e2e.py` and `fixtures/libs/install.sh` fall back to a JDK path of one developer PC when `JAVA21_HOME` / `JAVA8_HOME` is unset | not changed; the hand-over document tells the reader to pass both |
| The PowerShell block of the hand-over document's day 2 | read, not run |

Contract: docs/INTERFACES.md "v2.1z-fn".

## Status — 2026-12-28, a file the project's ignore rules hide no longer stops the layout normalisation (v2.1z-fo)

| Part | State |
|---|---|
| A source git does not track (hidden by the project's `.gitignore`; the intake force-adds only ignored jars) is copied into the module, its original stays | done |
| A target the project's ignore rules hide is accepted; the normalisation commit tracks it | done |
| Record and journal key `hidden`, one INFO line, one hand-over line in English and Korean | done |
| The undo removes copies made before the commit and puts back a hidden module file that was replaced | done |
| The report section "Layout normalisation" does not list these files (the hand-over line does) | not done |
| The plan's other refusals over one file (a symbolic link, two sources for one target, letter case, a path that cannot be placed) | unchanged: they still refuse the module |
| A whole run with such a file on the cluster; Windows | not verified here |

Contract: docs/INTERFACES.md "v2.1z-fo".

## Status — 2026-12-28, the framework's jars answer a missing package (v2.1z-fp)

| Part | State |
|---|---|
| `sbmig/build/fwindex.py`: class names of a jar from its name list, `FamilyIndex` (which jar holds a package, where a class is, which packages are the framework's) | done |
| `sbmig/loop/fixloop.py`: the index of a framework run (local repository first, repository lookup second, capped), the facts of `_package_facts` | done |
| `sbmig/loop/fixloop.py`: in an applied upgrade a framework artifact added without a version gets the version of the jar that was read | done |
| A try without the LLM; `cannot find symbol` in a framework package; rejecting a decline the index contradicts | not done |
| A real framework project; a measurement with a real model | not verified here |

Contract: docs/INTERFACES.md "v2.1z-fp".

## Status — 2026-12-28, the fix loop keeps the framework under its own group id (v2.1z-fq)

| Part | State |
|---|---|
| `sbmig/loop/fixloop.py`: a framework artifact an attempt adds under another group id is written under `upgrade.group_id` before the rebuild | done |
| `sbmig/loop/fixloop.py`, `sbmig/core/models.py`: pre-try `sbmig-framework-group` for a framework artifact Maven cannot find under another group id | done |
| The fact line when no pom of the project declares that artifact | done |
| A declaration that existed before the fix loop and builds; a pom outside the project; the `as-is build:` fact lines | unchanged on purpose |
| A real framework project; a measurement with a real model | not verified here |

Contract: docs/INTERFACES.md "v2.1z-fq".

## Status — 2026-12-28, the family index of an upgraded run names the official group id only (v2.1z-fr)

| Part | State |
|---|---|
| `sbmig/loop/fixloop.py`: the artifact under `upgrade.group_id` is a candidate before the one under another group id | done |
| `sbmig/loop/fixloop.py`: a jar under another group id is left out when the official one was read | done |
| `sbmig/loop/fixloop.py`: one "holds package" line per artifactId, in every framework run | done |
| A real framework project; a measurement with a real model | not verified here |

Contract: docs/INTERFACES.md "v2.1z-fr".

## Status — 2026-12-28, an old framework build under another name becomes the official artifact that holds its classes (v2.1z-fs)

| Part | State |
|---|---|
| `sbmig/fwupgrade/pomplan.py`: candidates by name, decision by the jars' class names, rewrite as the plan's last step | done |
| `sbmig/loop/upgrade.py`: `jar_classes` (local repository, then the lookup, capped) and `family_names` | done |
| Reason `replaced` in both reports; the fix loop's scope facts name the new coordinates | done |
| Renamed packages; a second official artifact for one old jar; a use managed only outside the project | not done, stated as limits |
| A real framework project; real Maven on a replaced declaration | not verified here |

Contract: docs/INTERFACES.md "v2.1z-fs".

## Status — 2026-12-28, a converted run stays a full migration when a carried library brings the framework (v2.1z-ft)

| Part | State |
|---|---|
| `sbmig/loop/orchestrator.py`: the framework check of a converted run never lowers the scope and does not mark the run as a framework project | done |
| `sbmig/loop/convert.py`, `sbmig/report/i18n.py`: one hand-over line with the library and the framework artifact it reaches, English and Korean | done |
| `sbmig/analyze/framework_libs.py`: a converted run gets the general library notices | done |
| Real Maven on a converted project with such a library; a real framework project | not verified here |

Contract: docs/INTERFACES.md "v2.1z-ft".

## Status — 2026-12-28, the conversion tells the framework's libraries by family and an old build by its jar (v2.1z-fu)

| Part | State |
|---|---|
| `sbmig/fwconvert/family.py`: one decision (official group id, pattern, family name, old build) for the whole carry | done |
| `sbmig/fwconvert/owncarry.py`, `pipeline.py`, `model.py`: the carry uses it; options `framework_group`, `family_prefixes`, `jar_reads` | done |
| `sbmig/loop/orchestrator.py` `_carry_options` fills the two options | wired by the PM |
| Korean sentences for the old-build `ref` and the "not confirmed" line | not done |
| A real framework project | not verified here |

Contract: docs/INTERFACES.md "v2.1z-fu".

## Status — 2026-12-28, three gaps of the general migration's restructure (v2.1z-fv)

| Part | State |
|---|---|
| B: the restructure reads a module's main sources from its `<sourceDirectory>` (`_java_dirs`, `_class_taken`) | done |
| C: `@ServletComponentScan(basePackages = …)` for annotated classes outside the application's package (`servlet_scan.py`) | done |
| A: an in-house artifact under another group id, decided by the classes of the two jars (`other_group.py`) | done |
| Korean for the three new hand-over lines | done |
| `<testSourceDirectory>`, a kept `<classifier>`, an alias and the official name both declared | not done, stated as limits |
| Real Maven on the results; a started application; a real company repository | not verified here |

Contract: docs/INTERFACES.md "v2.1z-fv".

## Status — 2026-12-28, the conversion reads the tree as the shared intake does (v2.1z-fy)

| Part | State |
|---|---|
| A: folders that hold a copy of a module are not read (`ConvertOptions.ignored_dirs`, one shared walker) | done |
| B: a rootless tree without an aggregator takes its names from the planned root pom instead of being refused | done |
| C: `<compileSourceRoots>` written as text is read | done |
| D: a file only the build copies into the classes gets a row (`build-copy:not-on-classpath`) | done |
| Carrying the files of D; an unlisted module mixed in; sources the compiler excludes | not done, stated as limits |
| Real Maven on the results; a real framework project | not verified here |

Contract: docs/INTERFACES.md "v2.1z-fy".

## Status — 2026-12-29, a missing framework package is answered from the framework's jars in every run (v2.1z-fz)

| Part | State |
|---|---|
| Pre-try `sbmig-framework-artifact`: the artifact whose jar holds the package is added without the LLM | done |
| The index in a run that is not a framework run, from the settings and the official group id alone | done |
| A dependency an attempt added and the repository does not have: a fact for later cases, a second attempt refused | done |
| Real Maven, a real framework project, a real LLM | not verified here |

Contract: docs/INTERFACES.md "v2.1z-fz".

## Status — 2026-12-29, a stored fix script that has only failed is not run again and not extended (v2.1z-ga)

| Part | State |
|---|---|
| Picks (`best`, `latest`, `stored_next`, `stored_best`) skip a version that has failed and has never helped | done |
| A failed reuse of a version that has never helped leads to a new fix, not to an augment | done |
| The KB search line names the unusable versions and their failure counts | done |
| A version that helped once and fails ever since; retiring spent versions by itself | not done, stated as limits |
| Real Maven, a real LLM, the company's KB | not verified here |

Contract: docs/INTERFACES.md "v2.1z-ga".

## Status — 2026-12-29, a javax-era library read from a jar file inside the project is replaced by the repository's Jakarta build (v2.1z-gb)

| Part | State |
|---|---|
| `sbmig-jakarta` turns a system-scope declaration into a repository dependency (as uploaded, or wired by sbmig) | done |
| The jar file stays; the hand-over names it and asks the owners to remove it | done |
| A replaced jar is not wired again in the run, and the LLM is told not to re-add it | done |
| The LLM is told that the version of a system-scope declaration changes nothing | done |
| A declaration whose coordinates share no word with the class's package is found by the class inside its jar file | done |
| Two jar files that hold the class; a jar given by compiler arguments or a plugin | not done, stated as limits |
| Real Maven, a real LLM, the company's project and repository | not verified here |

Contract: docs/INTERFACES.md "v2.1z-gb".

## Status — 2026-12-29, scheduled jobs in the Spring XML move to Java configuration by rule (v2.1z-gc)

| Part | State |
|---|---|
| `task:scheduler` and `task:scheduled-tasks` as `@Bean` methods of a generated class, without the LLM | done; started in original and result |
| An `<alias>` of a scheduler that moves goes with it | done |
| Hand-over and both reports name the jobs and the pool to check | done |
| `task:executor`, `task:annotation-driven`, `trigger`, placeholders and SpEL | not moved, stated as limits |
| A real model, the company's project | not verified here |

Contract: docs/INTERFACES.md "v2.1z-gc".

## Status — 2026-12-29, the framework version floor judges what the upgrade is about to raise (v2.1z-gd)

| Part | State |
|---|---|
| The configured artifact declared under another group id is judged, at analysis and at intake | done |
| With no item at all, the declarations a planned upgrade raises are judged | done |
| The check no longer fails on two declarations whose versions only Maven gives | done |
| The journal says where an item came from; the refusal names the artifact, also in Korean | done |
| An answer the configured artifacts already give, and every run with the setting empty | unchanged |
| Real Maven, the company's project; whether the setting is filled in on that PC | not verified here |

Contract: docs/INTERFACES.md "v2.1z-gd".

## Status — 2026-12-30, the layout normalisation keeps system-scope jars working (v2.1z-ge)

| Part | State |
|---|---|
| The failure reproduced with real Maven: a moved jar that a `<systemPath>` names stops the proof build | done |
| The module's own `<systemPath>` values follow the moved file | done; the proof passes with real Maven |
| A file another pom, a parent or a profile names is copied, not moved | done |
| Journal count, log line, one hand-over line in English and Korean | done |
| A project without such a declaration | unchanged, tested |
| The company's project | not verified here |

Contract: docs/INTERFACES.md "v2.1z-ge".

## Status — 2026-12-30, a conversion does not deliver the jar files its result does not use (v2.1z-gf)

| Part | State |
|---|---|
| The leftover jars reproduced with real Maven: unused, managed by the parent, no coordinates, outside `WEB-INF/lib` | done |
| At the end of a conversion only the copied jars a pom names stay; a rebuild confirms the removal | done |
| It also runs when the build's library list cannot be read or the analysis listed no jar | done |
| Record row with its own reason, one hand-over line in English and Korean, a section in the Korean guide | done |
| In-place runs and remediation | unchanged; one in-place fixture compared with the commit before, same tree and record |
| The company's project | not verified here |

Contract: docs/INTERFACES.md "v2.1z-gf".

## Status — 2026-12-30, a normalised module whose EAR can no longer be assembled goes on without the EAR (v2.1z-gg)

| Part | State |
|---|---|
| The failure reproduced with real Maven on a JDK 8: the EAR goal finds no `application.xml` after the move | done |
| The EAR executions are removed and the proof is built and compared once more | done; passes with real Maven |
| A second proof that fails puts everything back and says that the build without the EAR was tried | done |
| Record, journal, log line, one hand-over line in English and Korean, bullet in the report's section | done |
| A module whose first proof passes, a failure in another plugin, packaging `ear` | unchanged, tested |
| The company's project | not verified here |

Contract: docs/INTERFACES.md "v2.1z-gg".

## Status — 2026-12-30, the confirmed design is the main page (v2.1z-gh)

| Part | State |
|---|---|
| The new page at `/` and `/index.html`, the page before it at `/classic`, `/temp` and its file removed | done |
| Three ways to upgrade, 「추가 설정」 with 「진행 방식」, name and ZIP, the start button | done; tried in a browser on local runs |
| Progress in four steps and 「진행 기록」, no server log line, 「중지」 | done |
| Results in two areas, each button enabled only when its own result exists | done; a completed remediation drawn only from made-up answers |
| Two brand settings, the signed-on person at the sidebar's foot | done; no real sign-on here |
| Resuming a waiting remediation, 「JDK 21, Jakarta만 적용」 | not on the new page (`/classic` has the form) |
| A cluster, a run whose build passes | not verified here |

Contract: docs/INTERFACES.md "v2.1z-gh".

## Status — 2026-12-30, the main page carries its own name (v2.1z-gi)

| Part | State |
|---|---|
| Two constants of the page for the name and the small text under it | done |
| The two brand settings and the `brand` item of `GET /api/configs` removed | done |

Contract: docs/INTERFACES.md "v2.1z-gi".

## Status — 2026-12-30, a sidebar row's mark shows how the run ended (v2.1z-gj)

| Part | State |
|---|---|
| The round mark of a row: blue while running, green after success, orange after a partial end, red when nothing came out | done |
| A real sign-on, a cluster, browsers other than Chromium | not verified here |

Contract: docs/INTERFACES.md "v2.1z-gj".

## Status — 2026-12-30, the page before the workspace page is no longer served (v2.1z-gk)

| Part | State |
|---|---|
| `GET /classic` removed; the old page file is out of the package; `sbmig/web/static/` holds the main page and the admin page | done |
| Resuming a remediation that waits for confirmation from a page | not built: the API only |

Contract: docs/INTERFACES.md "v2.1z-gk".

## Status — 2026-12-30, the report names the jar that does not support Jakarta (v2.1z-gl)

| Part | State |
|---|---|
| A check at the end of a run reads the jars inside the project (also the ones a pom declares with `system` scope) and records the ones compiled against the moved `javax` API | done |
| A jar that a remaining build error uses is named in 「확인해 주세요」 right after the pointers to the remaining errors, and in the Handover | done |
| A jar with a class that extends or implements a moved type, with no error traced to it, is named too (also when the build passed) | done |
| A run without such a jar writes the same report, `report.json` and result line as before | done |
| A supertype in another jar, a type used by reflection, a jar that only refers to a moved package | not covered |
| The company's project | not verified |

Contract: docs/INTERFACES.md "v2.1z-gl".

## Status — 2026-12-30, the hand-over document and the code map name what happens (v2.1z-gm)

| Part | State |
|---|---|
| `docs/handover/HANDOVER.md`, the five files of `docs/workflow/`, its `README.md` and the text of the code map page: a sentence names the file, setting, value or action; figures of speech and words that only name a category are gone; a term is explained where a file first uses it | done |
| Each file was then read against the code by a second reader; the statements that were wrong, also ones that were wrong before, are corrected | done |
| The size limit of the hand-over document is 64,000 bytes | done |
| The hand-over deck: only the facts the document corrected are carried over (the line counts of the long files, what a missing `--config` file does, the time of the e2e run, one heading) | done |
| `agent-doc/` and the wording of the deck | not part of this pass |

No behaviour and no contract changed.

## Status — 2026-12-30, a copy of `agent-doc/` to keep at the company (v2.1z-gn)

| Part | State |
|---|---|
| `docs/agent-doc-company/`: the 38 files of `agent-doc/` as they are today, without the names of outside LLM products and without the rows that describe the settings for them; the working-notes file at the repository root is not named, its pointers lead to the same facts inside the pack (the invariants in `00`, the standing rules in `08`) | done |
| The links that leave the folder are rewritten for the new place; `tests/docs/test_agent_doc_company.py` checks the words, the links, the size of each file and that the index lists every file | done |
| The copy is not generated: an edit of `agent-doc/` does not reach it | as designed |
| It sits under `docs/`, which both `.dockerignore` files already leave out, so no image changes | done |

No behaviour and no contract changed.
