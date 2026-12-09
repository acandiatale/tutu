# sbmig — working notes for Claude (read this first)

In-house **JDK 21 + Spring Boot 4.1.0 migration agent** for company Maven projects. Python 3.10+, CLI `sbmig`.
This branch (`flow-v2`) is **v2**: one OpenRewrite run, the company restructure, an LLM structure review, then
`mvn clean package`, and every build error fixed by an **LLM-written Python fix script** stored per error case and
reused on later projects. The v1 flow (deterministic handlers, KB recipes, SEARCH/REPLACE patches) is the git tag
**`company-v1`** on `main`; its code is deleted here (PLAN-v2 step 4).
Read in this order: `README.md` → `docs/v2/PLAN-v2.md` (the business request, the decisions, the step table) →
`docs/migration-agent/README.md` (the design in one place: Mermaid per flow / node, Korean; `migration-agent.pptx`
beside it, rebuilt by `scripts/handbook/build_migration_agent_deck.js`) → `docs/INTERFACES.md` (contracts of the deployed
system: a topic → section map on top, "Base contracts" = what v2 still runs from before, then one section per increment) → `docs/PLAN.md` (one "Status" table
per round, newest at the bottom) → the doc for the area you touch (`ARCHITECTURE`, `ERROR-HANDLING`, `FLEET`,
`ADAPTERS`, `RECIPES`, `ADVISORIES`, `RUNBOOK`).
**Docs describe the deployed flow-v2 system only (user, 2026-11-11: "v1 시절거는 문서 필요 없어! 현행 버전만 중요해!")**: the
v1-era handbook (`docs/handbook/`, its xlsx / pptx, scripts and test) and the dated review snapshots under `docs/v2/` were
deleted, every `docs/*.md` was cut to present behaviour (v1 history = git tag `company-v1`). State what the code does now;
no "round N / formerly" narratives, no dated change notes appended to a doc. `docs/PROGRESS.md` is the Korean checklist of
what is done (validation level per area, open items): keep it current when a larger piece of work lands.
`scripts/handbook/` builds only the flow deck and the KB map. The KB data map for the business
team is `docs/kb-map/` (`kb-map.html` source, `index.html` single file, `kb-map.md`; `scripts/handbook/build_kb_map.py`).
**`agent-doc/` (2026-11-04)** is the Korean document pack the company feeds to its in-house LLMs (Sonnet / Haiku / GPT
class) so other engineers can diagnose runs and change the code with them: README = index + rules for the LLM, 00…11 one
topic each, ≤ 350 lines / 30 KB per file, no version tags or dates except in 10; `tests/docs/test_agent_doc.py` checks
paths / config keys / CLI names / links / sizes. Update it with the code. The comments of `config/*.yml`
are Korean explanations for a human deciding a value (not technical notes, no version tags); keys / values are the contract.
Record operator-visible changes (CLI, config keys, report sections, log lines) in `docs/PLAN.md` / `docs/INTERFACES.md`
and keep `tests/docs` green.

## Why this exists
- The user takes this code into their company to test it there. Company source code is **not** reachable from here.
- The previous in-house agent failed for two reasons we must not repeat: the fix LLM "finished" without running
  the build, and recipe selection by a small LLM was weak. Hence: deterministic planning, build-gated runs.
- v2 (business team, 2026-10-26): "레시피가 무엇을 바꿀지 모르니 넣지 않는다" — only the Java 21 / jakarta / Boot 4
  recipes run; everything else is a build error the LLM fixes with a script that the KB keeps and reuses.

## Company constraints (stated by the user; not derivable from the code)
- Four project cases: pure Java, Spring 4/5 + Boot 2/3, Tomcat servlet-only, MSA (several deployable services).
- Company layout (stated 2026-10-21, round 9c): the root pom inherits the in-house **`base-parent`** (`artifacts.parent`)
  and is an aggregator; the **2 mandatory** dependencies are declared in every root pom (`artifacts.mandatory_target:
  root`); the **8 optional** in-house artifacts are bumped only when already used; all in-house artifacts are on one
  version line (4.0.0). Non-Boot projects (Spring Framework, servlet, pure Java) are split into modules directly
  under the root: `{name}-boot` (Boot configuration only; parent **`boot-jar`** = `artifacts.boot_parent`),
  `{name}-back` (every source incl. controllers; parent **`comp-jar`** = `artifacts.comp_parent`) and, only when
  web resources exist, `{name}-front` (static files under `src/main/resources/static`, JSPs under
  `src/main/resources/META-INF/resources/WEB-INF/jsp` per Servlet 3; parent `comp-jar`); JSPs make the boot
  module an executable WAR (`java -jar` runs the embedded Tomcat — the migration's target; the same file also deploys to an
  external Tomcat; JSPs cannot be served from an executable jar), otherwise it is an executable jar. `{name}` = the root artifactId. Spring Boot
  as-is projects (incl. MSA, incl. projects migrated by the earlier in-house tool) keep their directories: poms
  only — root → base-parent, `*-boot` modules whose pom is a Boot app → boot-jar, every other module → comp-jar;
  a single-module Boot app is wrapped into `{name}-boot`. The pre-9c layout (`module/boot-jar` + `module/comp-jar`,
  Boot projects split) stays available through `layout.*` and is pinned by `config/artifacts.local-e2e.yml` for
  the older fixtures.
- Maven projects only. **Ant projects are refused since 2026-11-12** (company decision, the user: "ant -> maven 변경하는거
  안하기로 했어 … 삭제는 하지말고 끊어놨다가 나중에 또 하자고 하면 살리기만"): `intake.ant_to_maven` is `false` by default and
  the abort reason is `intake.ant_message` ("Maven 변환 후 신청 부탁드립니다.", exit 3, flag `unsupported-build-tool:ant`).
  The v2.1j code is KEPT and runs with `intake.ant_to_maven: true` (the `ant-webapp` fixture sets it; do not delete it): a tree
  with `build.xml` and no pom.xml then gets a pom.xml synthesized at intake (`sbmig/analyze/ant.py`: layout from build.xml, jar coordinates from the jar's pom.properties →
  `knowledge/libraries/jar_names.yml` + `<kb>/jar_names.yml` → sha1 repository lookup; unknown-but-used jars as `system`
  scope at their as-is path, listed in the Handover with `install-file` commands; `intake.*` keys) and then runs like
  any Maven project. Gradle is still rejected (exit 3), and so are trees **without pom.xml or build.xml** (company
  decision 2026-10-23: no pom synthesis for exploded Tomcat JSP + Java directories); `sbmig inventory <dir>` (read-only)
  stays as the tool that describes such a tree for the rejection note to the owners; it changes nothing.
  A Maven tree **without a root pom** (sibling poms, or one `APP/pom.xml` aggregating `../DEV` — the company shape) gets a
  generated root aggregator at intake (v2.1k: also for a single top; 2026-11-02: a lone aggregator pom is the root even when other,
  unlinked poms sit beside it — those are left out and named in the Handover); a module reached twice in the reactor is de-duplicated
  there (`reactor-duplicate-removed`). A reactor whose modules compile nothing while the tree holds the sources elsewhere (company shape:
  `APP/WEB/pom.xml` packaging a JDeveloper workspace in `DEV/`, static files in `STATIC/`) is flagged **`hollow-reactor`** at analyze
  (2026-11-02, `sbmig/analyze/hollow.py`): the run goes on but is not a success (exit 2, `attn=hollow-reactor`, Handover first line) —
  mapping those sources into the modules is the tree-profile increment. **Oracle ADF (JDeveloper) projects are not converted**
  (business decision 2026-11-02): `sbmig/analyze/adf.py` looks for four evidence families (BC4J XML, `oracle.jbo|adf|binding` imports,
  ADF Model bindings, ADF Faces / task flows) and the run stops at analyze with "ADF 프로젝트라 변환이 불가능합니다" only when **two or
  more** are present (`intake.adf_policy: stop`: exit 3, flag `adf-project`, "ADF sizing" + evidence in the report, no Maven / LLM
  call; one family = flag `adf-traces` + a note, the run goes on; `.jpr` names / `adf-config.xml` alone mean nothing).
  **Stray pom copies** (company run 2026-11-03, v2.1z-h): an IDE output / backup folder holding a whole copy of a module
  (`boot/bin/`: src, .project, pom.xml with the module's coordinates) is NOT a module — `sbmig/analyze/pom_parser.py
  stray_pom_copies` drops an unlisted pom whose g:a duplicates another's (nested under it or beside a reactor-reachable one)
  from every parse, the intake prunes its directory from every scan (`Workspace.ignored_dirs`), flag `stray-pom-ignored` +
  Handover line, and the structure review's invariant check restores an edit that lists such a copy (the LLM had
  registered `boot/bin` as an "unlisted module" → Maven `duplicated in the reactor`).
  A module reached twice in the reactor is de-duplicated
  there (`reactor-duplicate-removed`), and `duplicated in the reactor` never goes to the LLM (`reactor_duplicate`, 0 tries).
  **Bundled jars** (company run 2026-11-04, v2.1z-i): a jar in the tree that no pom declares (vendor crypto / SSO jars in
  `WEB-INF/lib`, no pom.properties — the IDE build saw them, Maven never did) is wired, not called missing:
  `sbmig/analyze/bundled_jars.py` scans every such `*.jar` at analyze (content-based, no folder rule; `intake.bundled_jars`) →
  flag `bundled-jars`, journal `bundled_jars`, `logs/bundled-jars.json`; when a build error needs one, the zero-LLM pre-try
  `sbmig-bundled` wires it (`sbmig/restructure/system_jars.py wire_bundled_jar`): a plain dependency when its own pom.properties
  coordinates are in the repository set, else copied to `<module>/lib/<name>` and declared `system` scope at
  `${project.basedir}/lib/<name>` (placeholder coordinates, never guessed) + `includeSystemScope` on the boot module's
  spring-boot-maven-plugin; the Handover asks the owners to publish the jar to Nexus and replace the entry. A bundled jar whose g:a the target
  parent chain manages (an old spring-webmvc 4.x in WEB-INF/lib) is **superseded**: never wired, the LLM is told not to
  re-add it (user, 2026-11-04: wiring every jar found would be an anti-pattern). **v2.1z-j (same day, the user's direction):**
  the restructure wires the bundled jars BEFORE the first build (`layout.wire_bundled_jars`, `sbmig/restructure/bundled_jars.py`:
  the Ant-intake rule — known coordinates the repository has → compile dependency, else lib + system scope; superseded /
  container-API / unreferenced / already-declared jars untouched and named), because runtime-only jars (drivers, filters,
  taglibs) never cause a compile error; the pre-try is the safety net. **v2.1z-k:** an as-is version property no pom
  references (`java-version=1.8`, `org.springSecurity-version=4.2.7.RELEASE` — spellings the name rules miss) is removed by
  value (`orphan_version_properties`, only with chain facts); a blocked javax item names its EOL advisory + replacement, and
  a library that arrived as a bundled jar matches advisories too (spring-mobile: `knowledge/notes/spring-mobile.md` tells the
  LLM to write the compat replacement — never a bytecode transform). **v2.1z-l:** an as-is `<dependencyManagement>` entry
  copied into a role-parent module shadows the imported Boot BOM (own entries win) — `spring-security-*:4.2.7` over 7.x —
  so the version cleanup removes own management entries the chain / imported BOM manages at an equal or newer line, and the
  review calls a Spring-family pin on another line critical. The LLM is told
  the fact ("the project bundles `<jar>` which provides package `<p>`") and a coordinates / missing-library decline while a
  bundled jar provides the package is rejected (the company run had ended BLOCKED `needs_owner`). Fixture `webapp-bundled-jar`.
- MSA: same parent / mandatory / optional per service, directory structure untouched (pom-only mode).
- Scope = packaging + build passing (`mvn clean package` → BUILD SUCCESS). Runtime errors belong to the as-is owners.
  Tests are out of scope entirely (user, 2026-10-22: "테스트는 다 스킵"): every build runs with
  `-Dmaven.test.skip=true` (`build.skip_test_compile: true` is the v2 default; flag `tests-not-compiled`, Handover
  follow-up for the owning team).
- Real in-house coordinates are unknown here → placeholders in `config/artifacts.example.yml`; public stand-ins in
  `config/artifacts.local-e2e.yml` for local e2e. Never invent "real" company coordinates.
- The company has its own LLM API gateway and its own agent-building framework. They plug in through the adapter
  seams (`llm.plugin` tier 1, `fix.plugin` tier 2 = `propose_script`, see `docs/ADAPTERS.md`), not through new HTTP clients.
- Operating model: **one agent migrates ~500 projects strictly sequentially**. Every fix script is recorded per
  error case (L2 signature) so later projects reuse it without an LLM call: `sbmig fleet`, `kb-v2/cases/<case_id>/`,
  `sbmig kb cases list` / `sbmig kb cases show <case_id>`.
- EOL / unmanaged libraries (springfox, hystrix, sleuth, old Spring Cloud trains, …): **no `block` policy, ever**
  (user: "정책상 빌드로 보지 않는건 없을거야" — 500 projects cannot all be perfect). Advisories are guide-only in v2:
  hints in the script prompt + the report **Handover** section first.
- v2 decisions (user, 2026-10-26, `docs/v2/PLAN-v2.md` §2): recipes = `UpgradeToJava21`, `JavaxMigrationToJakarta`
  (when the case needs it), Boot projects `UpgradeSpringBoot_4_0` + `SpringBootProperties_4_1` (that umbrella already runs
  Spring Cloud 2025.1 / Security 7 / Framework 7), and since v2.1l (2026-10-30, "security 는 쓰는 경우만") the Spring Security
  chain `UpgradeSpringSecurity_6_0 … 6_5, 7_0` for a `spring_legacy` project whose analyzer found `spring-security`, and since
  v2.1o `UpgradeSpringFramework_7_0` for every `spring_legacy` project (the Boot 4.1 BOM brings Spring 7 / Jackson 3 anyway); no intermediate
  builds; the 32 deterministic handlers are out; the structure review fixes only critical findings by script; fix
  scripts get a restricted API in a separate process; advisories = hints + Handover; KB in `kb-v2/`.
- LLM keys come only from the environment (`LLM_API_KEY`). Never write a key into the repo, a config file, or a log.
  The user knowingly keeps using a free Anthropic test key; do not remind them to rotate it.

## Invariants (do not break)
1. **Build gate**: a run never ends without a final `mvn clean package` attempt and a report that lists unresolved
   errors; the script fix loop scores every attempt by a rebuild and rolls back what did not help.
2. Company specifics live in config / knowledge YAML, not in Python code.
3. The knowledge base is **file-based** (no database allowed).
4. Plugin seams stay stable: `LLMRequest` / `LLMResponse` (tier 1), `FixerLike.propose_script` (tier 2),
   `sbmig.api.migrate(...)`.
5. `knowledge/recipes/catalog.yml` is the single source of recipe ids; `sbmig recipes check` and a snapshot test
   guard drift (a company config that re-fills an empty set must re-list the ids in the catalog's `sets:`). Recipe BOM
   pinned to **3.37.0** (3.38.0 is inconsistent on Maven Central), which resolves rewrite-spring 6.37.0.
6. Test and demo runs write under `out/` only, never into the repo's `kb-v2/` (local e2e KBs are `out/e2e/kb-*`).
7. Fix scripts run through `sbmig.script` only: static check, `python -I` child process, helper API `p` limited to
   the project folder, timeout + process-tree kill. A guard against mistakes, not a sandbox against a hostile author.

## The v2 flow (what the code does; details in `docs/v2/PLAN-v2.md` and `docs/INTERFACES.md`)
intake (Maven only, aggregator for sibling poms, preflight) → analyze (profile, advisories as findings) → plan
(`transform.rewrite`, `restructure.*`, `restructure.review`, `verify.build`) → **transform** (one OpenRewrite run, no build; v2.1's `transform.compile` only with
`plan.compile_after_rewrite: true`, off since v2.1o) → **restructure** (company layout exactly as v1, optional bump inside) → **structure review** (LLM checks
poms / dependencies / modules / source encodings / binary resources under filtering against the company rules;
critical → edits (`review.ask_script: false`; a script only when true), committed `review: …`; warnings → report + error list;
`review.record` / `reviews.jsonl` are dead) → **verify**
(`mvn clean package -Dmaven.test.skip=true`); on failure the **script fix loop** (`loop.phases.verify.max_iterations`, 50 rounds cap):
errors grouped per **case** (L2 signature; coarse `build` / `other` keys refined from the javac line), root causes
first, cases whose files / module pom a script already touched this round wait for the rebuild; per case
**reuse** the best stored script (no LLM) → **augment** this run's last script (LLM, ≤ `script.max_augments_per_case` 15)
→ augments used up: a fresh **new** (LLM) → BLOCKED `repeated_failure` at `script.max_llm_tries_per_case` 20 asks (v2.1z); every attempt is committed, scored by the rebuild (round-10 rules: improved / partial
/ no_change / regressed → reverted / inconclusive), rolled back before the case's next try unless it improved, and
credited to the stored version (`kb-v2/cases/<case_id>/fix_v<N>.py` + `case.json`: lineage, successes / failures / projects).
Then the final build again, the report (`report.language: en`: the diagnostic layout — Handover first, "Structure
review", fix attempts as `script:<case>:v<N>`; `ko`, the company setting: the requester's guide of v2.1z-as, below),
`errors.md` / `errors.jsonl` in the run dir and the KB (`errors.jsonl`, `cases.md`, `cases/<case_id>/`; the v1-era
`error_cases.*` / `fix_attempts.jsonl` / catalog / audit / quarantine files are no longer written). `SBMIG-RESULT … review=<verdict>` is the line operators retype.

## Status — 2026-10-27 (`flow-v2`)
- v1 history (rounds 1–10, 2026-10-18 … 10-26, all on `main` / tag `company-v1`): pipeline + fixtures, blocked-cluster
  triage, adapter seams, recipe catalog, fleet + learning ledger, library advisories + Handover, `ChangeMethodName`
  harvest, LangGraph engine + FastAPI web UI, Hystrix → Resilience4j, multi-module `merge`, externalized config
  placeholders, Java 1.6/1.7 projects, role parents, the company layout (9c), pom-less webapp inventory, web.xml
  registrations, error cases + case catalog, a 5-role review (round 10). `docs/PLAN.md` has one table per round.
- v2 step 0 (contracts) `55d776e`, step 1 (six agents: script runtime, script KB, script prompts, structure review +
  report, v2 planner, script fix loop + orchestrator) `cb9a3b1`, root-cause ordering + deferral `50e9a49`, step 2
  (e2e: every fixture on the v2 flow with replayed LLM scripts; reuse pure-java → java6-legacy, augment
  boot2-fix-failures) `43d8b36`, step 4 (v1 code deleted; pom-change deferral; refined case keys) — this commit.
  Offline tests: **2,032** passed (42 integration deselected); real-Maven e2e `scripts/e2e.sh` **32/32**
  (29 build, 3 intended BLOCKED: boot2-javax-lib, missing-artifact, legacy-ibatis).
- Step 5 (company trial vs `company-v1`) is the user's: real projects, LLM calls / time / success rate.

## Known follow-ups (the user decides)
- **Dependency versions (v2.1l, 2026-10-30)**: the versions an as-is parent managed are pinned from the as-is effective pom
  (`logs/effective-depmgmt.json`) inside the restructure, before the first build (`RestructureResult.versions_pinned`, Handover ⚠
  "carried over"); the fix loop fills a version-less dependency the LLM added (as-is build → newest repository release) and
  tries a `missing_version` case first without the LLM (`sbmig-version`); rule 14 tells the LLM to leave unknown versions
  `null`. v1's `carry-over-managed-version` handler had been deleted with the other handlers in v2 step 4 — that gap was the
  company's "정책상 버전을 추정하여 추가할 수 없습니다" loops. Contract: `docs/INTERFACES.md` "v2.1l".
- **Binary files under Maven resource filtering (v2.1m, 2026-10-30)**: the restructure writes maven-resources-plugin
  `nonFilteredFileExtensions` (the extensions of the binary files the analyzer's scan finds under filtered resources — known
  table OR binary content, so a company `.dmdb` needs no configuration; `build.non_filtered_extensions` is only for formats that
  decode as text) into the pom that declares the filtering, before the first
  build (`sbmig/restructure/resources_filtering.py`; v1 handler E12 restored as a rule); the loop tries a
  `MalformedInputException` / `Input length = 1` case first without the LLM (`sbmig-resources`). Contract: `docs/INTERFACES.md` "v2.1m".
- **Optional artifacts by trigger (v2.1n, 2026-10-30)**: an optional in-house artifact with `when_present` (g:a keys / globs) is
  ADDED to a pom that declares one of those dependencies (`replaces: true` removes the matched declarations — the curated
  company artifact stands in for the raw library, e.g. `hibernate-core` → the company JPA starter); without `when_present` an
  optional is still only aligned when already used (S6). Contract: `docs/INTERFACES.md` "v2.1n".
- **No build before the restructure; parent-chain facts (v2.1o / v2.1p, 2026-10-30)**: `plan.compile_after_rewrite: false` is the
  default (recipes run on the as-is classpath, the restructure cleans what they leave in the poms); when the post-restructure
  `help:effective-pom` capture fails, the managed versions and the property names come from the configured company parents' own
  poms read from the repository (`sbmig/build/parent_chain.py`, their `<parent>` chain and BOM imports — the Boot BOM included); as-is
  version properties that override the chain's (`spring-boot.version=2.5.15` …) are removed, dead properties and recipe-raised
  versions dropped. `layout.parent_property_names` is an escape hatch only (default empty). Contract: `docs/INTERFACES.md` "v2.1o" / "v2.1p".
- **MSA with non-Boot WAR services** (2026-10-30): `restructure.msa_pom` gives such a service the boot parent but no Boot app /
  layout split; the user checks the real projects first ("비-boot war는 일단 그대로 두자").
- **JSP `javax` → `jakarta` (decided 2026-10-28, v2.1h)**: OpenRewrite never parses JSPs, so the restructure renames
  the javax EE names of the analyzer's table inside every JSP / tag file's code regions after the files reached their
  final place, in every mode (`layout.jsp_jakarta_rename`, default true; `sbmig/restructure/jsp_jakarta.py`). Off →
  Handover follow-up only. Taglib URIs stay (JSTL 3 serves the `java.sun.com` URIs).
- Guide advisories (ribbon, zuul, …) leave compiling code as it is; the report lists them. **Hystrix is replaced again
  (2026-11-18, v2.1z-at)**: the user had found Hystrix and a Sleuth artifact "pinned at the as-is version" in a company
  report while Springfox was replaced, and after hearing why (the round-6 in-house recipe was deleted with the v1 flow;
  the as-is version is carried over, so the old jar compiles and the build is green although Hystrix does not work on
  Boot 4) decided: "이게 동작하지 않는건 되살려서 동작하도록 해주는건 맞는거 같아!" Recipe set `hystrix_resilience4j`
  (`knowledge/recipes/base/hystrix-to-resilience4j.yml`, composite `com.company.migrate.HystrixToResilience4j`), planned
  when the analyzer finds `hystrix`, before the Boot / Framework sets in the one OpenRewrite run; the swap carries
  the version sbmig resolved before the run and the pom keeps none where the Spring Cloud BOM manages the starter
  (v2.1z-cs; it used to strip the version, which left poms unloadable); code it cannot port (`extends HystrixCommand`)
  reaches the fix loop with the `## fix-loop: hystrix` note; advisory `hystrix` ends `replaced`. Proven on the real
  pipeline with `boot2-cloud-legacy` and `boot2-hystrix-command`. Springfox and `spring-cloud-starter-sleuth` are
  replaced by the Boot 4 umbrella; other Sleuth-family artifacts are not (the company report's artifact name is still
  unknown). My reading of the principle, to confirm before widening it: a library that cannot work on the target and
  has a mechanical replacement should be replaced, not carried over.
- javax-era libraries (v2.1z-e, 2026-11-02): sbmig looks for the jakarta build itself — the repository SET (explicit
  `build.repository_url` first, then every settings mirror by Maven's `mirrorOf` rules, pom repositories unless mirrored,
  the global settings, Central), the same coordinates' higher line (`2.0.5-jakarta`, verified by the version qualifier /
  pom / a bounded jar scan), the table's `jakarta_key`, Nexus search by stem, sibling-name probes — and the zero-LLM
  pre-try `sbmig-jakarta` swaps the declaration before any LLM call (a higher major is the one justified major change,
  ⚠ for the operator). `sbmig repo-probe g:a:v` shows the URLs asked and what each answered; `journal.jsonl` has
  `library_lookup` / `library_unmapped`. Unreadable remotes are said so (`remote repositories unreadable: …`).
  **v2.1z-aa (2026-11-06, company run spring-mobile)**: a library whose `knowledge/notes` note carries `replacement: true` (sbmig knows the
  fix is project code) is never blocked as `external_javax_api` / `external_api_incompatible`, and the LLM's decline on it is rejected and
  re-asked; a rejected decline that still carries edits is applied, not discarded. The note is matched against the javac text plus the
  import lines of the errors' files (`note_text`).
- Ladder caps (v2.1z, 2026-11-02, "여유롭게 잡고 … 점차 줄여가는 방식"): ≤ 20 LLM asks per case and run
  (`script.max_llm_tries_per_case`), of which ≤ 15 augments (`script.max_augments_per_case`); to be lowered once the
  company runs show what a case needs. A case the LLM declines (legacy-ibatis) blocks after `script.max_declines_per_case`
  (1 call). `loop.blocked_policy` gives javax libraries / missing artifacts / plugins 2 script attempts (a stored
  script is reused regardless). The v2.1i switches (`fix.mode: edits`, `--no-kb`) were removed in v2.1z.
- KB case identity (v2.1z-ai, 2026-11-12, the user: "정확도를 올려놔야 나중에 머리 안 아플 것" — the KB goes into a DB later):
  the case id stays `sha1(L2)[:10]` (a hash of the WHOLE L2, so a longer id would not match better). `SIGNATURE_VERSION` (2)
  names the signature rules; a rule change that alters a produced L2 raises it and lists its error classes in
  `SIGNATURE_CHANGES`; replay fixtures keyed `case: <id>` and `expected.json` ids move with it. Rules 2: a missing MEMBER
  (method / field / constructor) of a library-owned type carries the type (`…|cannot_find_symbol|org.springframework.http.
  HttpHeaders.keySet`, `…|no_suitable_method|<T>.<name>` from the candidate line); class symbols keep the bare name (import
  line + usages = one case). Every entry stores its signature facts (`sig`, `l1`, `symbol`, `location`, `artifact`, `goal`).
  The KB re-signs records of older rules (`sbmig/errors/resign.py`, `CaseStore.resign`: only the changed classes are
  recomputed; cases and scripts move, old ids stay in `aliases` / `was`; `<kb>/kb.json`) — by `sbmig kb reindex
  [--dry-run]`, on a process's first `kb.match` when `kb.json` is older, and inside `record_run` when an older-image pod
  wrote later. Exact-key guard: a stored case whose L2 is not the L2 asked for is never reused or written. Still merged by
  name / phrase only (to decide from real company cases): members of project-owned types (`…|cannot_find_symbol|save`),
  syntax errors (`';' expected`), `unreported exception <type>`. Reactor artifactIds are masked as `<module>` in L1 / L2.
  Scopes (v2.1z-ap, three-pods review): a version and each credited run record their scope (`full` / `jdk-jakarta`, `""` =
  full); reuse ranks (same scope, proven, version) with at most one other-scope version per case and run, counters / status
  count only the version's own scope, a framework-guard rollback of another scope's version is `out_of_scope` (not a
  failure), and `credit` / `add_script` on an id a re-sign moved follow the `aliases` (INTERFACES "v2.1z-ap", **KB.**).
- `script.python` must have pydantic and lxml installed (else the run reports `ModuleNotFoundError`); Windows paths
  over 260 characters are not handled specially.
- Items to validate in the company environment: `docs/RUNBOOK.md` §0; the first v2 runs should be compared with
  `company-v1` on the same projects.
- Multi-module `merge` (unchanged from v1): a same-FQCN class differing across modules is first-wins (the dropped
  copy reaches the script prompt as read-only reference); `pluginManagement` of a merged pom-packaging module is not
  folded into the root; a kept boot module whose @SpringBootApplication scans only its own package will not see the
  merged beans (runtime, reported as a note). Properties: relaxed-binding spellings of one key stay separate findings;
  `ibatis2` is detected from the pom + imports only.

## How to work here
- **Working mode the user asked for**: Claude plans and acts as PM in the main session. Write shared contracts
  first (`sbmig/core/{models,config,interfaces}.py`, docs), then fan implementation out to parallel `model: opus`
  subagents on **disjoint directories** with explicit briefs. Subagents never commit. Integration, test runs and
  commits happen in the main session. Per round: append a "Status" table to `docs/PLAN.md`, update
  `docs/INTERFACES.md` on contract changes, add a fixture + `expected.json` (+ `replay/`) for every new scenario.
- Setup: `uv venv && source .venv/bin/activate && uv pip install -e ".[dev]"` (plain `pip install -e ".[dev]"` works too).
- Fast check (Python only): `python -m pytest` → ≈ 6,230 passed, 62 deselected, **about 2 minutes** (2026-11-18). It runs
  in parallel by default (pytest-xdist: `addopts = "-n auto --dist load -m 'not integration'"`, at most 8 workers — the
  root `conftest.py` caps `auto`); `-n 0` is the serial run (≈ 10 min), `-m integration` replaces the marker filter. After
  pulling, `pip install -e ".[dev]"` once more: without pytest-xdist pytest refuses the `-n` option. Do NOT pass
  `-o addopts=""` any more (it switches the parallel run and the marker filter off). The serial run took 16 minutes
  until 2026-11-18; an audit found that the time was git, not slow tests: 26,000 git processes per run, and macOS's
  `/usr/bin/git` is the Xcode `xcrun` shim, three times slower per call than the binary behind it. The root conftest
  now puts a private folder holding only a symlink to the real git first on `PATH` (the header's `git:` line says
  which git is used), and a workspace's git calls switch automatic maintenance off (`maintenance.auto=false`,
  `gc.auto=0` in `Workspace.GIT_CONFIG`, also in production). The same audit removed 66 tests that another test
  covers or that checked code that no longer exists, and repaired tests that could not fail; a test that pins a bug
  from a company run or a review stays even when it looks redundant. Until 2026-11-12 `tests/build` (381 tests) was silently
  left out of every root-level run — pytest skips a directory named `build` by default; `norecursedirs` in pyproject now
  keeps it in. When a total does not grow by the number of tests added, compare per-file counts (`--collect-only -q`).
  `ruff check sbmig tests` has pre-existing style findings (mostly `UP045`); lint is not a gate here, so fix only what
  you touch and never run a repo-wide `ruff --fix` inside a feature round.
- **The Korean report.md is a guide for the requester (2026-11-18, v2.1z-as).** The user, after reading a company
  report: "너무 기계적으로 리포트가 나왔다"; its purpose is "마이그레이션을 요청한 담당자한테 우리 이렇게 마이그레이션 했고
  이런거 확인해주세요~ 라고 가이드"; no error lists, no per-round fix tables ("굳이 fix r1,r2 이렇게 보여주지 않아도
  되구"), the modified files with their final diff; head table = 결과, SBMIG-RESULT, 전환 후, 실행 ID, 시작 / 종료, 플래그
  only; the words 사유, 관리됨 and "as-is 버전으로 고정했다" were named as odd. So `report.language: ko` renders
  `sbmig/report/guide_ko.py` (Korean written directly: 전환 내용 → 확인해 주세요 → 코드 수정 내역 → 해결하지 못한 오류 →
  진행하지 않은 항목 → special sections → 참고), `en` keeps `markdown.py`'s diagnostic layout byte for byte
  (`tests/report/golden/`). `RunReport.code_changes` (`sbmig/report/changes.py`) = the NET diff per file between the
  commit right after the automatic conversion and the final tree. Advisories carry `*_ko` texts
  (`knowledge/libraries/advisories.yml`); the fix / review prompts ask for their explanations in the description
  language. When Korean text for a reader is added anywhere: write it as a Korean colleague would (합니다체, no
  word-for-word code vocabulary), render a sample and read it top to bottom before shipping. A new report section
  must be added to BOTH renderers. Contract: `docs/INTERFACES.md` "v2.1z-as".
- **The code-change view (2026-11-18, v2.1z-au).** Relayed by the user: a GitHub / Bitbucket style view of the
  changed source in the result card ("지금 승인쪽 빠졌으니까 거기에 섹션하나 잡고 … 나중에 모달로 분리하기 쉽게"), for
  restructured projects shown by the converted tree with where each file came from ("어디 있던 java 파일이 이 주소로
  왔다도 표시"), with lines above and below a change ("수정분만 보여주지 말고 위 아래 코드들도 좀 보이도록"). Three
  parts: `sbmig/report/codediff.py` writes `<run dir>/codediff/` at finalize (every final file at its final path
  against its ORIGIN in the as-is tree: same path → same name and identical bytes → same name and half of the lines
  shared; no git rename detection, a base tree with the origins' blobs at the final paths and one `git diff`);
  `sbmig/web/codediff.py` serves it and reads more lines of the final file out of `result.zip` (the web pod runs no
  git); the page block 「코드 변경」 is the component `CodeDiff` (`mount(host, runId)` / `unmount()`, styles under
  `.cdiff`) so that a dialog can host it later. Not in the view: the chained remediation's pom changes; no block for
  a remediation-only run; no side-by-side view. Contract: `docs/INTERFACES.md` "v2.1z-au".
- **Image pulls (2026-11-18).** The company pushes the same image tag every time; with `IfNotPresent` each node kept
  the build it had pulled first (the approval list of v2.1z-ar "came back" because the build pods ran old code). The
  manifests now say `imagePullPolicy: Always`; after a push the operator restarts the web pod, build pods pull at
  start. When a deployed change "does not arrive", ask which image the BUILD pod runs before anything else.
- **The whole-code review (2026-11-18, v2.1z-av).** The user asked for an inspection of everything ("문제될 사항들이
  보이는지 비어있는곳이 있는지"). Seven read-only reviewers by area plus one for what nobody had reached; 51 findings,
  each reproduced before it was reported, fixed test first on disjoint files (`docs/INTERFACES.md` "v2.1z-av" lists
  every changed behaviour). What to carry forward:
  - Rules that changed and are easy to get wrong again: at the end of the fix loop the last try that did not help
    (`no_change` / `inconclusive`) is rolled back, a partial one stays; a stop request is ignored once every planned
    final build has a result; a transfer failure is `repository_unreachable` (never "not found", never an LLM try);
    managed versions are judged per company parent (`ParentChainFacts.managed_for`), not on the merged set; the
    remediation planner never jumps to a major the scanner did not name, never bumps a version that already meets
    the hint, never changes a property several artifacts share unless the target exists for all of them.
  - Main and Worker: `sbmig_version()` carries a digest of the running code, and the configuration digests and the
    version are pinned when the Job is CREATED (not at upload). After pushing an image the web pod must be
    restarted; a run uploaded in between is refused with a sentence that says so.
  - Where the gaps were: borders between two people's code (a field written on one side and never read on the
    other, a flow or mode a change forgot, a report sentence naming a file nobody writes, a config key documented
    for a path that does not read it). When a feature spans parts, check both ends of each border before calling
    it done, and render what the reader will see.
  - Left to the user: a second web pod is not detected (`replicas: 1` + `Recreate` in 40 are the control, the user
    manages it by yaml); retention of old run folders ("회의 나눠보기로 해서 아직 안나왔구"); build leftovers outside
    `target/` in `result.zip`.
- **A project's own Maven settings are ignored (2026-11-18).** A company project carried `.mvn/settings.nexus.xml` and a
  `.mvn/maven.config` pointing at it; the builds asked only the Nexus `maven-central` repository and the remediation
  refused the project. The user: "우리도 프로젝트 안에 있는 주소는 무시하도록 하면 안될까? 굳이 해당 설정에 막히는건 좀
  아닌거 같은데". Measured with real Maven 3.9.10 before deciding anything: a `-s` in `.mvn/maven.config` loses to our
  `-s`; a `-gs` there is read as the global settings and merged with ours (the hole); a `-D` there loses to ours. So
  every Maven command passes `-gs <maven home>/conf/settings.xml` beside `-s` (`build.ignore_project_settings`, default
  true), the migration notes it once (flag `project-maven-settings-ignored`, one hand-over line), and
  `remediation.project_maven_config` defaults to `ignore`. The project's file is never edited. **The same evening the
  whole folder went out of the way** (the user: "프로젝트에 .mvn이 있으면 복사파일에는 없앨까? 운영 빌드 되도록만
  맞춰주면 될거같은데 나중에 압축할때 동봉만 해주면 될거같고"): measured first — a JDK 8 `.mvn/jvm.config` stops the
  JVM on JDK 21, a 3.8-style `maven.config` stops Maven 3.9, and `MAVEN_BASEDIR` pointing at an empty folder makes
  Maven read none of it — so nothing is deleted or put back: every Maven child gets `MAVEN_BASEDIR=<empty folder>`
  (`build.ignore_project_mvn`, default true), the `-D` / `-P` options of the project's `maven.config` and
  `-Dmaven.multiModuleProjectDirectory=<project root>` go onto the command line (`with_project_mvn`), flag
  `project-mvn-ignored` and one hand-over line, and `result.zip` holds `.mvn/` byte for byte. Not checked: `mvn.cmd` on
  the company's Windows PC, a temp path with a non-ASCII user name. Lesson worth keeping: before designing around a
  tool's behaviour, run the tool (three five-line experiments decided this design, and one of them overturned the plan
  to "set the folder aside and put it back").
- **Disk walls for test runs (2026-11-17)**: a review subagent's scratch test (a writer thread with no size or time
  limit) wrote one 118 GB file and filled the developer's disk. A rule in a brief is a promise; these are the walls.
  The root `conftest.py` gives every pytest run whose tests are under the repository a per-file size cap
  (`RLIMIT_FSIZE`, 1024 MiB: the writer gets `OSError: File too large`), a free-space floor (5120 MiB) and a cap on
  the run's own basetemp (4096 MiB); the last two end the run with exit 125 and `bounded: STOPPED: <reason>`. Env
  `BOUNDED_FILE_MB` / `BOUNDED_FLOOR_MB` / `BOUNDED_GROWTH_MB`, `0` = off. The run's header prints a `bounded:` line;
  **a pytest run without that line has no wall** (its tests are outside the repository), so scratch tests live under
  `out/scratch/<topic>/` (ignored by git), never in a session scratchpad or `/tmp`. Everything else (a scratch
  script, a demo run, a test that must live outside) runs through
  `.venv/bin/python scripts/bounded.py [--file-mb N] [--seconds N] [--tmp-mb N] -- <command>`: the same caps plus a
  wall-clock cap (default 1800 s), the whole process group is killed, the command's `TMPDIR` is a folder the wrapper
  measures and removes; exit 124 = time, 125 = disk, 126 = refused to start. The walls bound the amount, not the
  judgment: a scratch run that timed out or was stopped is never started again before looking at what it wrote, and
  every brief still says so.
- **Korean handover comments (2026-10-28, the business team's request; rewritten 2026-11-12 after the same team said
  the Korean "너무 ai티 난다"; tightened 2026-11-25 after reviewers called the comments 지저분하다; polished 2026-11-27,
  the user: "보자마자 알기 쉽게 … 파일 최상단에 붙이는 주석은 그냥 어떤 일을 하는지만 간략하게")**: every module
  under `sbmig/` starts its docstring with a Korean block and every public top-level class / function has Korean first in
  its docstring; a blank line; then, only where it helps, an English part. **A module's Korean block is one or two
  lines that say what the file does**: no list, no callers, no rules (those live in the English note; the one
  exception is the package map in `sbmig/__init__.py`). **Every Korean line reads at a glance** (section 3.1 of the
  convention): one fact per sentence, the case first and then what happens ("pom이 있으면 Maven으로 본다."), the
  meaning instead of the mechanism ("NaN과 무한대", not "유한하지 않은 float"), the core only. **The reviewers read only the Korean** (the
  user: "한글만 읽으실거라"), so the Korean is what must be clean: written like a Korean developer's own comment, the
  first line says what the function does, then the few short lines a reader needs (what comes back when something is
  missing, what is raised, the condition that changes the behaviour; "1줄 고집 안해도 돼 … 알아야 할 정보는 들어있어야지"),
  never a long-winded paragraph; "~한다." endings, particles attached (`KB에`), identifiers verbatim, and never an em
  dash, arrow, bold, version tag (`v2.1…`), date, review / round label or the story of how a bug was found. Inline
  comments are Korean, one line, which case this is and what is done about it (the reason as a second short sentence
  when the code does not show it); no English twin of a Korean comment; section banners carry a short Korean title. **The English part is the working note for whoever changes the code** ("영어는 너가 작업에 유리한 방향으로"):
  rules, invariants, failure behaviour, couplings, measured tool facts and the contract pointer
  (`docs/INTERFACES.md "v2.1z-…"`) stay there; history, dates and restatements of the Korean go (they belong to the
  commit message and `docs/INTERFACES.md`). Verbs 호출한다 / 실행한다 / 기록한다 / 예외를 던진다, not 부른다 / 돈다 /
  적는다 / 올린다. Convention, glossary and examples: `docs/v2/CODE-COMMENTS-KO.md`;
  `tests/docs/test_korean_comments.py` fails for a new module or public definition without Korean, for a module
  header with more than two Korean lines and for a Korean comment line with one of those tells (English lines are not
  checked). A comment-only change is proved by comparing
  the syntax tree without docstrings with HEAD's. The page's comments and `config/*.yml` comments follow the same
  wording; `deploy/` comments were left as they are (the company keeps hand-filled copies of the manifests). Prompt
  `.md` files, tests and `coding/` stay English.
- e2e needs **JDK 21** (`JAVA21_HOME`), Maven and network to Maven Central: `scripts/e2e.sh` → `out/e2e/summary.md`
  (`--only boot2,msa` for a subset; the reuse scenario needs pure-java before java6-legacy — `kb.after` in
  `expected.json`); KB demo `scripts/demo-kb/run.sh` (run 2 reuses run 1's script); fleet `scripts/fleet-demo.sh`.
  Integration tests: `python -m pytest -q -m integration`.
- Offline LLM: `llm.provider: fake` + `llm.base_url: replay:<dir>` replays `<dir>/llm-NNN.json` (`match: "case:
  <case_id>"`, `replay_role: fix | structure_review`); the fixtures' `sbmig.e2e.yml` do this.
- Real-LLM runs: provider `company` is the default (`config/default.yml`): `requests.post(LLM_BASE_URL,
  headers={Authorization: Bearer LLM_API_KEY}, json={model, messages, need_origin}, timeout)` in
  `sbmig/fix/company.py`; URL / key / model / `LLM_RESPONSE_PATH` / `LLM_RECORD_DIR` come from `.env` (git-ignored; read
  from the package folder and the cwd up to the git root, nearest first — the company keeps sbmig under `src/migration-agent/`,
  read by `load_config`, shell variables win) — no yml profile, no LangChain, no httpx knobs (the user asked for
  this after 503s on the gateway; keep it this simple). `sbmig llm-probe` (and `--bare`) prints the exact request,
  proxies and response. `config/llm-anthropic.yml` remains for Anthropic validation runs. Keys never go into yml.
  **v2.1z-m (2026-11-04)**: the company's GPT agent gateway is `llm.gateway: agent` (`LLM_GATEWAY`): the payload is
  `{model: <LLM_ASSET_ID>, messages, stream: false, async: false, params: {role: <LLM_MODEL / LLM_ESCALATION_MODEL>},
  trace_id, max_tokens, temperature; session_id only to continue a session}` — the role names (`build_error_fixer`, `escalation_fixer`) are what the
  gateway maps to its models (gpt-5.5 / gpt-5.6-sol); `LLM_TOKEN_URL` + `LLM_APP_TOKEN` (else `LLM_API_KEY`) drive the
  token exchange (`TokenManager`: refreshed 5 min before expiry, once more after a 401). No `thread_id` until confirmed;
  no `session_id` is sent either (v2.1z-n) — the gateway creates one and returns it (`LLMResponse.session_id`). An EOL-library
  replacement by project code (Spring Mobile) is a `<no_script>` + `<edits>` answer capped by `script.max_edit_tries_per_case` (4),
  recorded as edits, never a stored script; obsolete Spring artifacts (spring-dao …) are removed, never version-pinned.
  **v2.1z-o:** `thread_id` is deprecated (never sent); a call that passes `metadata["session_id"]` continues that gateway session,
  one without it opens a new one — the case-thread increment's transport (`FixAttempt.llm_session_id` keeps the id; the mode
  itself waits for the company's answers on delta-vs-history, TTL and billing). **v2.1z-p (same night):** the session
  remembers the system prompt and earlier turns → `llm.case_thread: true` makes a case's augments continue the base attempt's
  session with the delta only (`LLMFixer.build_thread_turn`), context / feedback rounds send one message in the session, a
  rejected continuation falls back to the full prompt; every turn logs `sent chars → prompt_tokens` (billing is undocumented —
  measure it). Default off; the replay fixtures run stateless as before. **v2.1z-x (2026-11-05):** an open session cannot
  change its model (user) → the model a session runs on travels with its id (`ScriptProposal.session_model` →
  `FixAttempt.llm_session_model` → `ScriptBase.session_model`) and an augment continues the base session only on the same
  model; the escalation rung (third ask / stall) and the way back open a new session with the full prompt.
- Logs: every `sbmig run` writes `<run dir>/sbmig.log` (DEBUG), fleets `fleet/sbmig.log`, any command takes
  `--log-file`; LLM request/response records go to `llm.record_dir`. The user shares these files to report problems;
  on the company's Windows PC without copy-paste, ask for specific lines (`SBMIG-RESULT`, `preflight: FAIL`, `cause=`).
- `coding/` is a standalone coding agent over the same gateway contract (`coding/README.md`), not part of `sbmig`.
- **Containers / Kubernetes (2026-11-04)**: `deploy/` — one image (`deploy/docker/Dockerfile`: Python + JDK 21 + Maven, code at
  `/app` on `PYTHONPATH`, never `pip install`ed into site-packages because `config/` / `knowledge/` sit beside `sbmig/`), k8s
  manifests for two operating shapes — the web-UI agent (PVCs, ConfigMap with the company yml using container paths, Secret =
  `.env`, Deployment with 1 replica) and the infra team's one-Job-per-request model (`deploy/docker/run-job.sh` runs the whole
  migration in the Job pod on an emptyDir and pushes the project branch `sbmig/<run id>`, the report and the git-hosted KB out
  before exiting; `80-build-job.template.yaml`, `submit-job.sh`). The exec-into-a-builder layout was removed (history: INTERFACES
  v2.1z-r/s); `build.setup_command` / `teardown_command` remain generic hooks. **2026-11-05: the web pod can dispatch Jobs itself** (`sbmig serve --mode k8s-job` /
  `SBMIG_WEB_MODE=k8s-job`): upload → `/data/out/<run id>/source.zip` on the shared RWX PVC → Job from `81-web-job.template.yaml` →
  the pod runs `sbmig run --run-id` into the same run dir, the web tails its journal / log (engine `graph_node_end` lines → UI `node`
  events, a '파드' step first), `stop.request` stops it between nodes; `sbmig/web/k8s.py` is a requests-based in-cluster client
  (no `kubernetes` wheel). Up to `SBMIG_JOB_MAX_PARALLEL` Jobs at a time since v2.1z-ae (below); the remediation-style `/api/migrations` is next. Comments in `deploy/` are Korean (the company's
  reviewers asked). `deploy/README.md` is the operator text. **2026-11-09 (the infra team's agent model, their temporary manifest)**: `K8sClient.connect()`
  uses the kubeconfig named by `KUBECONFIG` when present (the infra team mounts a kubeconfig Secret at `/etc/kube/config`; token / client-certificate
  users, `exec` refused) else the in-cluster service account; an explicit `KUBECONFIG` also keeps `k8s-job` from degrading to `local-job` on a dev PC.
  The web pod reads the Job template from ITS OWN IMAGE (`/app/deploy/k8s/81-web-job.template.yaml`, the code's default; since 2026-11-18 —
  the user had edited 81 and rebuilt, and the build pods kept the old setting because 40 pointed at a ConfigMap `sbmig-job-template` that has
  to be re-created by hand: "우리 이미지안에 내용을 읽게 하려고 81번 Dockerfile 만들때 복사 뜨는거 아니었어?"). The company builds from a checkout in
  which 81 is filled; a template that still carries `CHANGE_ME` stops the web pod at startup (`MIGRATION_TEMPLATE_INVALID`). The ConfigMap
  route (`SBMIG_JOB_TEMPLATE` + a mount) is the commented alternative in 40. `.dockerignore` drops only the filled `30-secret.yaml`. Company values in the manifests: namespace `agent`,
  `nfs-csi` ReadWriteMany, the image name from the infra team's registry (per push). Real company hostnames / IPs never go into the repo — placeholders. **v2.1z-ac (2026-11-09, the deployment team's spec built here — their own
  AI-written Main/Worker stays parked on a company branch, unverified)**: `sbmig/web/contract.py` is the Main ↔ Worker file contract (`control/request.json`
  pins zip sha256 / config digests / sbmig version at intake, `control/state.json` is Main's atomic control state with intent-before-create and an
  owner token, `job-status.json` carries run id + attempt); `sbmig/web/worker.py` (`python -m sbmig.web.worker`, the Job command) verifies the pins, runs
  `sbmig run`, redacts secrets (`sbmig/web/redact.py`), turns raw LLM records off unless `SBMIG_WORKER_LLM_RECORDS=1`; `RunManager` validates the template and
  its RBAC at startup (`validate_worker_template`, `can_i`), adopts an existing Job on 409 / transport errors, recovers queued / running runs after a restart,
  deletes only Jobs carrying its own `sbmig-owner` label and waits for them to vanish, and never reports an unverified result as success. **2026-11-10 (user: "일단 굽자!")**:
  the company `config/artifacts.yml` is **baked into the image** (the Dockerfile copies `config/`; the company build adds
  `--build-arg REQUIRE_CONFIG=artifacts.yml`, which stops the build when the git-ignored file is missing), ConfigMap `sbmig-config` carries
  `settings.xml` only (since v2.1z-al the source of the plain file `/data/.m2/settings.xml`: mounted at `/etc/sbmig/settings.xml` in 40 and copied once by the operator; 80 mounts it at `/data/.m2/settings.xml`), and the machine paths of a PC-tested yml are overridden by literal `SBMIG_<SECTION>__<KEY>` env lines in each manifest
  (`SBMIG_BUILD__SETTINGS_FILE` / `JAVA_HOME` / `MVN` / `LOCAL_REPO`, `SBMIG_SCRIPT__PYTHON` in 40 / 80 / 81; `SBMIG_KB__DIR` and
  `SBMIG_LLM__RECORD_DIR=${LLM_RECORD_DIR:-}` in 40 only — never in `sbmig-env`, which 80 reads by `envFrom`). The 81 template has one
  `configMapKeyRef` per `sbmig-env` key (no `envFrom` there): a new key in the ConfigMap needs its line in 81, `tests/deploy/test_manifests.py`
  pins this. `contract.is_secret_name` exempts config overrides (`…__MAX_OUTPUT_TOKENS` is not a secret); the Worker drops the record-dir
  variables from the child unless `SBMIG_WORKER_LLM_RECORDS=1`. No secret goes into the baked file. **v2.1z-ad (2026-11-10, a review of the Job
  dispatch code — four findings, all real)**: (1) `_watch_job` returns only once the Job is confirmed ended: a Kubernetes API outage never
  fails the run or frees its slot (journal `job_api_unavailable` / `job_api_back`; `SBMIG_JOB_API_GRACE_S` is a notice only), a pod
  lingering after its `job-status.json` is deleted after `SBMIG_JOB_EXIT_GRACE_S` (120); (2) a Job is ours only with BOTH the `sbmig-owner`
  and the run label — an unlabelled same-name Job is neither adopted nor deleted; (3) **env pins**: the Main that creates the Job writes
  `env_pins` (`sha256[:16]` per name: every `${VAR}` placeholder of the run's config files + every `SBMIG_<SECTION>__<KEY>` override and whole-section `SBMIG_<SECTION>`;
  secret-looking names and the record dir never; `SBMIG_KB__DIR` ↔ `SBMIG_KB_DIR` alias) and `env_pin_policy` into `control/state.json`
  with the `creating` transition, and the Worker compares its own environment (plus `SBMIG_CONFIG` / `SBMIG_STOP_AFTER` /
  `SBMIG_LLM_PROVIDER` against `request.json`) before it runs anything — `SBMIG_JOB_ENV_PIN = refuse | warn | off` on the web pod
  (default refuse in `k8s-job`, off elsewhere; refuse = exit 3 `worker_refused` naming the keys, warn = journal `worker_env_differs`).
  **Operator rule: image only → restart the web pod; `sbmig-env` (20) → apply 20, restart the web pod; 40 → apply 40; the Job
  template (81) → build and push the image, restart the web pod.** (4) redaction at write time: `SBMIG_REDACT_OUTPUT=1` (literal in 40 / 80, forced by the Worker on its child)
  hooks `sbmig/core/scrub.py` into every log / journal line (`sbmig.web.redact.install_output_redaction`; fail closed — a line that cannot
  be cleaned is withheld, the CLI exits 3 when the hook cannot be installed), the Worker redacts the child's pipe line by line, and result
  files other than `sbmig.log` / `journal.jsonl` answer HTTP 409 until the final pass is over. A `local-job` Worker takes only
  `contract.RUN_ENV` values from the template (container paths had leaked into the local run). An override value must never be left
  empty (`SBMIG_X__Y: ""` is YAML null and wipes the yml value). `LLM_RECIPE_MODEL` is forwarded by 81 like the other LLM keys.
  **Shipped defaults (2026-11-10, the user twice: "내가 다 줬는데 안채워놨엉")**: the manifests go out with what the company runs with
  switched on — `SBMIG_WEB_MODE: "k8s-job"` and `SBMIG_K8S_NAMESPACE: "agent"` in `sbmig-env`, the kubeconfig model in 40 (env
  `KUBECONFIG=/etc/kube/config`, the `/etc/kube` mount, Secret volume `agent-kubeconfig`); `45-web-rbac.yaml` + the commented
  `serviceAccountName` line are the alternative for a cluster without a kubeconfig Secret. A value or mode the user has given is
  never left as a commented "later" line; only hosts, IPs and secrets stay placeholders, and the reply lists them (file + key).
  **v2.1z-ae (2026-11-10, the user: "초반엔 무서우니까 3명까지는 빌드파드가 돌아가는 구조 … 나머지는 대기하라고 알림")**: `SBMIG_JOB_MAX_PARALLEL`
  (web pod, read at startup; code default 1, shipped `"3"` in `sbmig-env`; `in-process` is always 1 — process-global LLM counter, per-thread log)
  is the number of build Jobs at a time; `runs._FifoTurns(slots)` keeps upload order and hands out slot numbers (lowest free, from 1):
  `ControlState.slot`, Job env `SBMIG_JOB_SLOT`, re-occupied as recorded after a web-pod restart (`occupy`, over the limit allowed). The
  Worker gives slot k ≥ 2 its own Maven local repository `<base>-slot<k>` (inside `/data/.m2`; `SBMIG_BUILD__LOCAL_REPO` in the child's
  environment only, after the env-pin check; never fails a run; journal `worker_slot`) — one repository written by several Maven
  processes is the thing avoided. `status()` carries `parallel {slots, running, waiting}` and, for a waiting run, `queue {position, ahead}`;
  the page shows the place in line and a notice on the upload card when every slot is busy. The shared file KB stays one folder: every
  write goes through `<kb>/.lock` (re-read + atomic replace inside), hardened for several pods (exclusive creates for a new case and for
  `fix_v<N>.py`, lock age on the KB file system's clock, exclusive LLM record files). Not in the 81 template, not an env pin; the 80 model (`run-job.sh`, git KB) stays
  sequential. Contract: `docs/INTERFACES.md` "v2.1z-ae"; operator text: `deploy/README.md` §3 "동시에 여러 건". Not measured on the
  company cluster / NFS yet; the gateway's concurrency limit for one app token is the company's to confirm.
  **v2.1z-al (2026-11-17, the user: "/data/.m2에 뒀으면 좋겠어 일관되게")**: the Maven local repository is `/data/.m2/repository` on PVC
  `sbmig-data` (`SBMIG_BUILD__LOCAL_REPO` literal in 40 / 80 / 81, slots `repository-slot<k>` beside it); no `sbmig-m2` PVC, no `m2`
  volume in 40 / 81 (a mount nested in the NFS volume can fail under root squash), 80 mounts its own `m2` volume at `/data/.m2`.
  Right after ("Settings도 저기로 옮겨가야하지않아!?"): `SBMIG_BUILD__SETTINGS_FILE=/data/.m2/settings.xml` in 40 / 80 / 81; then
  ("configmap 에 설정되어있으면 파드 배포할때 자동으로 나가는게 아니야?", "어차피 … 웹 파드 재배포 하면 복사 필요 없는거 아냐? 만들어지는거
  아니야?"): a ConfigMap mount nested in `/data` was tried; it needed a mount point, and the initContainer that made it failed on a file
  owned by another user (`touch: … Permission denied`). Final (the user: "어차피 /data 볼륨 마운트를 하는데 … 하나 마운트 된곳에다가
  다같이 쓰면 안되는거야?", "어차피 settings.xml은 바뀔일이 거의 없잖아? 일반 파일로 두고 가는것도 좋을거 같은데!"): `/data/.m2/settings.xml`
  is a PLAIN FILE on the data volume; nothing is mounted inside `/data` in 40 / 81, no initContainer; ConfigMap `sbmig-config` is the
  reviewed source, mounted read-only at `/etc/sbmig/settings.xml` in 40, and the operator copies it once (`kubectl -n agent exec
  deploy/sbmig -- sh -c "mkdir -p /data/.m2 && cp /etc/sbmig/settings.xml /data/.m2/settings.xml"`, as the pod's user; again after
  each change + web-pod restart); no copy code in sbmig. 80 (no data PVC) keeps the ConfigMap mount at `/data/.m2/settings.xml` in its
  emptyDir. A set but missing or EMPTY `build.settings_file` aborts at intake before any Maven call (flag `settings-not-found`, exit
  3, both flows; both messages point at the copy); the web pod warns once at startup. Operator steps: `deploy/README.md` §3 "Maven 설정과 로컬 저장소".
  **v2.1z-af (same day, the user: "코드 검토 동시성 이슈 될만한거 … 찾아봐줘", five read-only reviews, every finding reproduced first)**:
  a Job run's terminal `control/state.json` is written while its slot is still held; recovery keeps the recorded slot number even when
  two runs recorded the same one (a new run only gets a number nobody holds); any failing API poll is "API unavailable"; a `Failed`
  Job whose pod is still terminating has not ended; **a stop on a waiting Job run leaves the line at once** (`_FifoTurns.withdraw`).
  The Worker handles SIGTERM (stops the child's whole process tree, Maven included, writes `job-status.json` with the reason) and
  falls back to a pod-local Maven repository (`pod_local: true`), not the shared one. KB: `_confirm_new` never overwrites a
  `case.json` the server says exists (`CaseUnreadable`, waits up to 75 s for the NFS cache), stale-lock breaking is serialized by
  `<kb>/.lock.breaker`, `kb.lock.keep_alive` refreshes the lock in long sections, `_claim_script` never replaces. LLM client:
  `llm.busy_wait_seconds` (600: a 429 / 5xx with Retry-After queues instead of failing) and `llm.auth_retries` (2: a 401 right after
  an exchange). The page re-attaches by itself after a web-pod restart. Contract: `docs/INTERFACES.md` "v2.1z-af". To ask the gateway
  team: the concurrency limit per app token, and whether a new token exchange revokes earlier tokens.
  **v2.1z-aq (2026-11-17, company cluster: a second build pod sat in `ContainerCreating` for 28 minutes)**: a stop while the Job is
  `Creating` / `Pending` deletes our Job at once (`_owned` rule, waits until gone, STOPPED, journal `job_deleted_before_start`; a
  running pod keeps the grace, a running remediation resume is never deleted). Past `SBMIG_JOB_PENDING_NOTICE_S` (300 since 2026-11-18, the user: "5분 넘게 생성 안되면 띄우도록 하자" — a healthy pod needs over 3 minutes there; 0 = off)
  Main tells the page why the pod does not start (waiting reason, `PodScheduled=False`, pod events via `K8sClient.pod_events`;
  `status().job.pending`, journal `job_pod_pending`) and never acts on it; contract `docs/INTERFACES.md` "v2.1z-aq".
- **Vulnerability remediation (2026-11-11, `sbmig/remediations/`, `/api/remediations`)**: a LangGraph flow SEPARATE from the migration
  graph. **Where it runs (user, same day: "웹파드는 안돼고 빌드 파드로 … 마이그레이션이 build 성공인 경우는 해당 취약점 노드를 타면")**: in
  the BUILD POD, chained after a migration that ended BUILD SUCCESS — the migration graph's last node `remediation` (after `finalize`)
  calls `sbmig/remediations/chain.py` when `remediation.after_migration` is on (code default false, shipped `"true"` in `sbmig-env` +
  its 81 line) and `Orchestrator.build_succeeded(report)`; files under `<run dir>/remediation/`, state id = the migration run id; the
  migration's exit code / verdict never change (`SBMIG-RESULT … remediation=<STATUS|skipped>`, one report section); skipped with a
  journal line when the IVAS values are missing; 81 reads the three IVAS keys from the Secret (optional). The web pod never builds in
  Job modes: it serves status / proposals / approvals / files for chained runs (`kind: chained`), the page shows a `취약점 조치` stage
  and a result block with 승인 / 거절 buttons; the standalone ZIP upload (`POST /api/remediations`, worker thread, own Maven repository
  `<build.local_repo>-remediation`, needs `trusted_projects`) works in `in-process` mode only (409 `not_available` in Job modes).
  A build pod cannot wait for a human: it saves `AWAITING_APPROVAL` (only when approval is switched on, v2.1z-ar) / `AWAITING_CONFIRMATION` (or `STOPPED` reason `chain_budget` after
  `remediation.chain_budget_minutes`, 150 since 2026-12-03, 90 before) and ends. **Resume = a NEW build pod** (same evening): `RunManager.resume_remediation` records
  the attempt in its own `control/remediation-resume.json` (action `remediation-resume`, intent before create, env pins, slot), takes a
  turn in the same FIFO line / slots as uploads, creates Job `<migration job>-rem<attempt>` with `SBMIG_WORKER_ACTION`; the Worker runs
  `sbmig remediation-resume --run-dir` (→ `chain.resume`), writes `remediation-job-status.json`, and never touches the migration's own
  files / verdict. The state on the shared volume carries the IVAS projectId / analysisId (no re-upload); an
  `AWAITING_CONFIRMATION` answer (`reupload` or `receipt` + ids) is written into state.json by the web pod before the Job exists.
  Page (user: "체크박스로 선택해서 승인 … 승인자는 필요 없고"): a checkbox list (grouped per library) + ONE apply button reading `선택한 N건 적용` → one
  `POST …/approvals` with every pending proposal (checked = approved, unchecked = rejected, `"resume": true`, no `by`) → the new pod
  continues; the word "재개" does not appear. A chained approval is checked against the policy hash the build pod recorded.
  IVAS `actionDivCd` (company document): NE 조치 필요 / NP 조치계획 미등록 / PL 조치예정 / OT 조치일 경과 / PC 패치 완료 / IG 조치 예외 —
  `remediation.ignore_actions` (default EMPTY since the user relayed that the older implementation does not filter PC / IG) lists codes
  that are reported but neither planned nor counted as remaining (part of the policy hash). `remediation.ivas_summary_check: exact`
  (default): `summary.components.total` must equal the number of DISTINCT library vulnerabilities over all pages, else the
  scan is incomplete (`nonzero` relaxes it). IVAS lists a library vulnerability once per place it was found and counts it
  once in the summary (a company run, 2026-12-02: 54 rows on one page, 26 keys twice, summary 28), so rows with the same
  key (`kind|id|identifier|version`) are MERGED into one finding with every row's locations (v2.1z-cu); before that the
  second row was dropped as `duplicate_result` and a complete scan ended `INCOMPLETE`. The rows read must still equal
  `totalElements`; IVAS builds the uploaded source itself (locations name jars inside `target/…jar`, which sbmig never sends).
  A matched-files component id may contain `|` (`11560|934982`), sent as one encoded path segment. Flow: source ZIP → `baseline_build → baseline_scan → inventory → plan →
  apply → build → freeze_delivery → rescan → evaluate → report` with the company's scanner **IVAS** (LabradorLabs; env
  `IVAS_BASE_URL` / `IVAS_USER_ID` / `IVAS_PASSWORD`, Secret only). Hard rules: only Maven **version text** changes in existing
  poms (to a version the policy or an approved repository names), plus ONE exception — a `managed_override` proposal inserts one fixed-shape `<dependency>` entry into the
  `<dependencyManagement>` of the root pom or, for a module that does not inherit from it, of that module's own pom
  (`remediation.module_overrides`, default true) for a transitive / parent- / BOM-managed library (applied on its own like every other proposal unless approval is switched
  on, v2.1z-ar); no source / structure change; plugin, vendored, unmapped → residual / manual review; original ZIP + manifest +
  `accepted/` kept apart, changes on an isolated candidate first; a failed baseline build never reaches the scan; an uncertain IVAS
  upload is never re-sent (`AWAITING_CONFIRMATION`), an incomplete scan is never "0 findings"; the frozen delivery ZIP's exact bytes are
  rescanned; approvals bind proposal hash + source tree hash + policy hash + diff (`AWAITING_APPROVAL` → approvals → resume); a restart
  turns running jobs into `INTERRUPTED` (explicit resume only). One process drives a run folder (v2.1z-ap, three-pods review):
  `remediation/claim.json` (`chain.RunClaim`, refreshed every 30 s, taken over after 600 s without refresh, a second driver
  gets `StateConflict` and touches nothing, the web pod only reads it), and a step that rewrites the candidate saves its
  decision with `next_node=apply` first (completeness marker `rounds/<n>/candidate.ready.json` guards build / freeze). `remediation.trusted_projects` (default false) must be set true by the
  operator before anything is accepted (Maven runs the project's plugins; not a sandbox); `remediation.require_approval` default false
  and `remediation.always_approve` default `[]`: nothing waits for approval (v2.1z-ar). No version is chosen without an IVAS patched-version hint AND evidence from the policy or an
  approved repository host. Contract: `sbmig/remediations/models.py` + `interfaces.py`, `docs/INTERFACES.md` "remediations"; operators:
  `agent-doc/11-remediations.md`, `deploy/README.md` §6. Tests use fakes only (`tests/remediations/`, no IVAS / Nexus / mvn). Not run
  against the real IVAS yet; no UI page. **User decisions 2026-11-11** (after comparing with the company's older implementation —
  `pipeline.py` / `self_ivas.py`, not in this repo): a candidate whose build failed IS delivered (`failed_candidate: include`:
  result.zip = the failing change set, `delivery.build_ok=false`, status FAILED, not rescanned, an earlier verified delivery kept as
  `result-verified.zip`); risky classes always need approval (the old code applied them automatically with `require_approval=false`) —
  superseded on 2026-11-18, v2.1z-ar below;
  override entries for transitives as above; upload limit 1024 MiB, analysis wait 1,800 s, poll 15 s. IVAS facts confirmed by that
  code: multipart file field `file`, analysis id `lbrdrAnlId` else `analysisId`; the user tested 2026-11-11: three separate logins →
  three tokens → three uploads at once all accepted (a new login does not revoke earlier tokens; one login per pod is fine). Still open with IVAS: token lifetime, how to check an
  uncertain upload, `patchedVersion` shape, `actionDivCd` values, what `components.total` counts.
- **An as-is version of the company parent that the repository does not have (v2.1z-ag, company run 2026-11-11)**: the
  transform runs OpenRewrite on the AS-IS poms; a project that already uses the company parent's g:a (or an alias) at another
  version Nexus lacks (`…:1.0.0-SNAPSHOT`) used to abort `aborted:parent-not-found` because the checks compared only g:a
  (`_check_parent_in_rewrite`, `BuildFixLoop._parent_abort`). Now `sbmig/restructure/asis_parent.py` sorts the missing parent:
  configured version → abort (the message names both facts); another version / alias → set the configured coordinates in the
  `<parent>` (text-preserving), commit, journal `asis_parent_aligned`, flag `asis-parent-aligned`, one Handover line, OpenRewrite
  once more — and the zero-LLM pre-try `sbmig-parent` in the build loop; a foreign parent → continue with flag
  `rewrite-skipped-asis-parent`. Switch `openrewrite.unresolvable_asis_parent: align | continue | abort` (default align).
  Fixture `boot-asis-parent-unpublished`.
- **Maven's HTTP repository blocker and the company settings.xml (v2.1z-ah; the settings shape corrected 2026-11-12 from the
  user's reading of the file)**: Maven ≥ 3.8.1 ships the blocked mirror `maven-default-http-blocker` (`external:http:*`,
  `http://0.0.0.0/`) in `<maven home>/conf/settings.xml`. The company settings.xml REDEFINES that id as an ordinary mirror
  (`external:http:*`, the release repository's URL, `<blocked>false</blocked>`; a second entry with another id and a `mirrorOf`
  that matches nothing is inert; `central` is mirrored to Maven Central). Nothing is blocked there, but every `http://`
  repository that `mirrorOf` covers is answered by the release repository: the snapshots / public repositories of the
  `<repositories>` block were never asked, so the as-is parent SNAPSHOT was missing — even the copy in `.m2`, because Maven ties
  a cached file to the repository id it came from. A mirror's `<url>` is where requests go, not an allow list; Maven takes the
  first matching mirror (exact id, then patterns in order). The user's fix, which made the run pass on the company PC with the
  code from before v2.1z-ag: `,!<repository id>` for the other repositories in that mirror's `mirrorOf` (PC settings.xml AND
  the pods' `/data/.m2/settings.xml`, whose source is ConfigMap `sbmig-config`). **The id `maven-default-http-blocker` in a Maven message is therefore
  no evidence of blocking** (`Could not find artifact … in maven-default-http-blocker (<real URL>)` is an ordinary miss with
  such settings): `http_blocker_hit` needs `Blocked mirror for repositories` or the blocker address `http://0.0.0.0`. sbmig
  never edits settings; it passes `-s` only when `build.settings_file` is set. A real `Blocked mirror for repositories` is its
  own environment abort: `attn=infra:http-blocked,aborted:http-blocked`, journal `maven_http_blocked`, a
  Handover line naming the repository, the settings file and the fix; no parent alignment / pre-try / retry / LLM runs for it; a
  preflight WARNING `maven_http_blocker_active` when the settings already route an http repository to a blocking mirror.
- **Remediation, first real-Maven runs (2026-11-11, ~15 chained runs on fixtures with a fake IVAS server)**: the remediation now
  builds the migration's own verify targets (`RemediationState.build_targets`; per-service MSA trees without a root pom are
  accepted), refuses insecure-TLS / `-s` / `-f` arguments in `build.extra_args` as a readiness problem instead of dropping them,
  retries a cached resolution failure once with `-U`, logs every `remediation mvn …` call, and explains a baseline failure that
  follows a successful migration build. Known gap: a project using git-commit-id fails the baseline (the build copy has no `.git`).
- **Remediation, first run against the real IVAS (company PC, Windows, 2026-11-12)**: on a PC the chained remediation needs
  `build.settings_file` (`SBMIG_BUILD__SETTINGS_FILE=~/.m2/settings.xml` in `.env`): the migration falls back to Maven's default
  settings, the remediation says `skipped (not ready): server settings.xml not configured` (the cluster manifests already set it).
  With it the IVAS side worked end to end: login, upload of the migrated tree's source ZIP, status polling, summary, both
  vulnerability pages, plan (1 proposal, 56 residuals), candidate build. It ended `FAILED resolution_mismatch`: one version text
  (log4j-api in one module's pom) had been planned as if it governed every module resolving that version, and three modules kept
  the old one. The next run passed the candidate build, the resolution check and the round commit and failed in
  `freeze_delivery` with `OSError: [Errno 9] Bad file descriptor`: the finished ZIP was re-opened read-only for `os.fsync`,
  which Windows refuses (fixed `115d537`: `"r+b"`; `tests/remediations/test_intake.py` has a fixture applying Windows' fsync
  rule — use it for any new write path). **Proposal scope** since then: `InventoryItem.also_modules`, `Proposal.modules` / `also_modules` (outside
  `proposal_hash`); `verify_resolution` requires from → to in the governed modules and their artifacts only, an also-module left
  behind is an `info:` memo and the next round's business (round commits, delivery exists, INCOMPLETE instead of FAILED); the
  `chained remediation <id>: <status> <reason> — <message>` line of `sbmig.log` carries the reason sentence. In the company
  layout the modules inherit the role parents, not the project root, so a root-pom `<dependencyManagement>` override reaches
  none of them. **Decided (2026-11-17, v2.1z-an)**: "일단 본인들이 선택하도록 만들자. 취약점 해결이니까 선택해서 박을지 아니면
  검토 후에 진행할지는 본인들 선택으로 할 수 있도록 해야할것 같아!" — the tool proposes the entry in each such module's own pom
  (one proposal per pom and management key); with approval switched on the owners check what to apply now, an unchecked one
  is reported as "선택하지 않아 적용하지 않은 변경" with the pom, the entry and the path (not proposed again in that run, a later
  run proposes again). `remediation.module_overrides: false` restores the residual (plan byte-identical; in `policy_hash` only
  when false). Contract: `docs/INTERFACES.md` "v2.1z-an".
  **Decided (2026-11-18, v2.1z-ar)**, relayed from the project teams: "취약점진단 승인 없애고 그냥 쭉 다 일괄 승인해서 진행해서
  결과만 알려 달래! 여기 빌드파드 제한이 3개니까 이쪽까지 승인까지 하긴 힘들다고!" — `remediation.always_approve` defaults to `[]`
  and the planner's fixed rule "an override entry always waits" is gone: `requires_approval = require_approval or (risks ∩
  always_approve)`. With the shipped configuration every proposal (major, parent, BOM, override entries in the root or a
  module pom) is applied on its own, no run saves `AWAITING_APPROVAL`, and a chained remediation ends in the migration's
  build pod. Approval is an opt-in: `SBMIG_REMEDIATION__REQUIRE_APPROVAL: "true"` in `sbmig-env` (all), or
  `remediation.always_approve` in the company yml (single classes; no env key, the Job template passes none). A change set
  that breaks the candidate build fails as a whole (`candidate_build_failed`; nothing is retried without single proposals).
  The report marks what was applied unreviewed: 조치 완료 gets the column 「주의」, 해야 할 일 the step 「자동으로 적용한 변경
  확인하기 (N건)」. A run an earlier version left waiting continues after one press of the page's apply button (the resume
  plans again under the new policy hash; unchecked proposals stay rejected). Contract: `docs/INTERFACES.md` "v2.1z-ar".
- **Remediation: in-house artifacts and the Korean report (user, 2026-11-12: "규격을 받아왔어")**: a vulnerable library that
  comes from the company's own artifacts is NOT the project's to fix — "해당 사내 라이브러리 아키텍처 담당자가 pom 을 수정해줘야
  반영 가능". In-house = the artifacts yml groups named by `remediation.inhouse_groups` (shipped `[mandatory, optional, parents]`;
  the user on parents: "parent, boot-jar, comp-jar 에서 파생된 것도 우리 아키텍처팀에 문의해야 고쳐지는거니"): a mandatory / optional
  g:a (aliases too) that is the library itself or on its `dependency:tree` path; for a module inheriting a company parent, a
  version the parent chain manages (unambiguous provenance only) or a transitive under a dependency no project pom declares.
  Such an item is a residual with reason `inhouse_artifact` (never a proposal or override; exception: a `policy.pins` entry for
  the parent still yields the parent-version proposal), `counts.residual_inhouse`, the in-house keys are in the policy hash, the
  run stays `INCOMPLETE`. The report prints `remediation.inhouse_message` ("해당 아티팩트는 예외처리가 가능합니다. 담당자에게 연락
  부탁드립니다.") over a section grouped by in-house artifact. **`report.md` is Korean** — rewritten the same day after the
  user read the first real one ("기계번역처럼 되어서 보는 것도 힘들고 읽는 것도 힘들다"): workplace Korean, not the code vocabulary
  word for word (glossary in `agent-doc/12-remediation-report.md`; particles attached, none after a data value unless
  invariant; `tests/remediations/test_report.py` rejects the old words and stand-alone particles). Sections, empty ones left
  out: result block → 요약 → 해야 할 일 → 조치 완료 → 승인 대기 → 사내 라이브러리에서 발생한 취약점 → 직접 확인이 필요한 취약점
  (grouped by reason, the explanation once per group) → 조치 대상에서 제외한 항목 → 변경하지 않은 것 → 처리 기록 (collapsed;
  the only place with status / reason codes). Stored data / API keep codes and English sentences;
  `sbmig/remediations/i18n.py` translates for display (`ko_text` rules, unknown text unchanged; a new English sentence in the
  remediation code needs a rule + a sample in `tests/remediations/test_i18n.py`). Operator doc: `agent-doc/12-remediation-report.md`.
  Severity marks (user, same day: "취약점 옆에 위험도 빨강 주황 노랑 … 눈이 가게"): 🔴 / 🟠 / 🟡 by `remediation.severity_red` /
  `severity_orange` / `severity_yellow` (9.0 / 7.0 / 4.0 on the IVAS score, nothing below yellow), a 위험도 column first in every
  library table with the worst rows on top, per-level counts (before / after) in 요약. Emoji because Markdown has no colour — whether the
  company PC's Windows renders 🟠 / 🟡 is to be checked there.
  Still the user's to decide: transitives under a dependency the project itself declares, in modules outside the root's reach.
- **Remediation: where a library comes from (v2.1z-am, 2026-11-17, after the user read a real report from the cluster)**:
  "루트 pom을 상속하지 않는 모듈이라는게 뭔지 모르겠어", "일부 모듈은 사내 라이브러리에서 가져옴. 이것도 결국 사내 라이브러리에
  속해야 하는거 아니야?", "얘도 좀 어디서 발생 되었는지 알아야 조치를 할거 같아!", "IVAS에서는 2.2.0.release의 버전을 보고했는데
  메이븐은 2.2.0.RELEASE를 사용해서 남겨뒀다는데 이건 upper건 lower건 적용하게 해줘야", "classifier가 붙은 의존성은 뭐야?". Now: IVAS
  ↔ Maven matching ignores case (Maven's spelling in `ga` / `version`, the IVAS one in `reported_*`); an item is split by module —
  only the modules that get the library through an in-house artifact become the `inhouse_artifact` residual, the rest is planned on
  its own facts (`Residual.inhouse` only on in-house residuals; the note is gone); every item / residual carries one `ModuleSource`
  per module (`how`, `via`, `declared`, `manager`, `inhouse`, `variant`); a classifier / non-jar dependency gets an override entry
  with the same `<type>` / `<classifier>` (plain-jar entries unchanged byte for byte). `report.md` prints "들어온 경로:" under the
  사내 / 직접 확인 tables (once per row when the modules share it, else per module group), "(IVAS 표기: …)" in the version cell,
  and the group `not_inheriting_root` is "모듈 pom에 직접 지정해야 하는 버전" in owner words (no "상속"). Module-level override
  entries came with v2.1z-an (below in "Remediation, first run against the real IVAS"). Contract:
  `docs/INTERFACES.md` "v2.1z-am"; report rules: `agent-doc/12-remediation-report.md`.
- **Run flows and the page (v2.1z-aj, 2026-11-12)**: a run is `full` (the migration, then the chained remediation) or
  `remediation` (no migration — the user: already-migrated projects are checked against IVAS again later, "이때는 마이그레이션을
  안타고 remediation만"): `sbmig run --flow remediation`, `POST /api/runs?flow=remediation`, on the page 전체 진행 (default) /
  취약점 해결. The remediation flow runs intake without any edit (preflight + build-tool check only) → `chain.run_only` on the
  uploaded ZIP's own bytes → a short report; graph nodes `intake → remediation → finalize`; no LLM, no KB; neither
  `remediation.after_migration` nor `trusted_projects` is asked; files under `<run dir>/remediation/` like a chained run, so
  status / approvals / resume are the chained ones. Result: `… flow=remediation remediation=<STATUS>`, exit 0 SUCCEEDED / 2
  any other saved status / 3 not started (`remediation:not-ready`), `build=` = what was built (FAIL only for a failed or
  missing build). A full run's result line is unchanged. Web: the flow is a run value like `stop_after`
  (`RequestRecord.flow`, Job env `SBMIG_FLOW` set by Main, nothing in the 81 template). Page: name `panacea-remediating-oss`
  (temporary, the user's), no description, no footer; a web run's id is `<slug of the uploaded file name>-YYYYMMDD-HHMMSS-<hex>`
  (24 characters, `[a-z0-9-]`, `web` when no letter is left — the id is the Kubernetes Job name) and the list shows the file
  name as uploaded ("어떤 프로젝트가 올라간지 모르겠어"; SSO with per-account lists comes later). Abort reasons reach the page in
  Korean through `sbmig.report.i18n.tr_line` (`abort_reason_ko`): a new `_abort(...)` reason at intake needs a pattern
  (`tests/report/test_abort_reasons_ko.py`). Limits: a ZIP nested two or more folders deep is not accepted by the remediation
  flow; not run in the cluster or against the real IVAS yet. The user announced one more feature after this.
- **Framework projects (v2.1z-ak, 2026-11-15)**: the user — a project that has the in-house framework's core artifact
  among its dependencies gets "jdk, jakarta 업그레이드만 하고 빌드하고 취약점 점검만 하는 방식"; the artifact may be declared
  directly or sit in a parent pom; decisions the same day: the fix loop runs ("jakarta 때문에 수정루프는 돌아야할거야"), the
  framework's own version is kept ("그대로 두자"), a transitive-only presence is checked too (the user was unsure whether
  it exists; it is treated like a declared one and can be switched to `note`). The real artifact name is a company
  coordinate: never in the repo — the company writes `framework: {artifacts: ["<artifactId>"]}` into its
  `config/artifacts.yml` (baked into the image → rebuild). Empty list = check off. `sbmig/analyze/framework.py` looks in
  four places (direct declaration in a project pom; inherited from a parent pom outside the project, read from the as-is
  effective pom of intake; a bundled jar no pom declares; `dependency:tree`, one more Maven call, only when the first
  three found nothing) → `ProjectProfile.framework` (`FrameworkUse`: evidence, `unchecked`, `scope`), flag
  `framework-project`, journal `framework_project` / `framework_check`, a Korean Handover line. Scope `jdk-jakarta`
  (`MigrationPlan.scope`): plan = `transform.rewrite` (the jdk21 + jakarta sets only) → `transform.jsp_jakarta` (the JSP
  rename, run by the orchestrator, not the restructurer) → `verify.build` + fix loop → the chained remediation; no
  restructure, no structure review, the parent pom is never aligned or replaced (an unresolvable parent aborts
  `aborted:parent-not-found`). The fix loop of such a run takes its version facts from the project's own chain (the
  as-is capture stands for the "parent chain"; never the company chain or the target Boot BOM), never touches a framework
  artifact's version (protected keys, pre-tries skip it, `_framework_guard` rolls back an attempt that changes it or a
  `<parent>`), blocks a javax-era library that is the framework itself (owner must ship a jakarta build), and the prompt
  has a reduced-scope system text + the section "Scope of this run". Remediation: in-house group `framework`
  (`remediation.inhouse_groups`, patterns via `InhouseKeys`) — the framework and what it brings are never proposed.
  `SBMIG-RESULT … scope=jdk-jakarta`; report block 사내 프레임워크 프로젝트; the page labels the run and shows 재구성 /
  구조 검토 as 하지 않음. Switches: `framework.scope: jdk-jakarta | full`, `framework.transitive: apply | note | off`,
  `framework.recipe_sets` (default `[jdk21, jakarta]`: the standard jakarta recipe ends on Jakarta EE 9 / servlet 5.0;
  `servlet_jakarta_10` adds the Servlet 6 removals — the company's call, depends on the Tomcat line).
  **What the real-Maven e2e found (the unit tests had not)**: a reduced run has no restructure, so the two corrections
  the restructure makes for what the UPGRADE itself breaks were missing — (1) the jakarta recipe turns
  `javax.servlet-api provided` into `jakarta.servlet-api compile` (servlet API inside the WAR) → the as-is `provided`
  scopes are restored after the rewrite (`sbmig/restructure/scope_restore.py`); (2) javac's default source encoding is
  UTF-8 since JDK 18 and OpenRewrite skips a file it cannot decode (an MS949 file kept its javax imports) →
  `project.build.sourceEncoding` is written BEFORE OpenRewrite (`sbmig/restructure/source_encoding.py`; the full flow
  still writes it after the rewrite — same skip there, not changed in this round); and the report claimed "Spring Boot
  4.1.0" for a non-Boot project (target fallback). Commit order of a reduced run: `transform: source encodings written`
  → `rewrite: transform.rewrite` → `transform: as-is provided scopes restored` → `transform: JSP javax → jakarta`; the
  corrections are error-list entries with `seen = transform`. Lesson: when a flow skips a stage, list what that stage
  repairs and sort it by cause (the upgrade vs the parent swap) before calling the flow done.
  Fixtures `fw-direct` (MS949 source), `fw-parent`, `fw-transitive` (`servlet_jakarta_10` listed),
  `fw-transitive-note` + stand-in libs `fixtures/libs/example-fw`.
  Open risk told to the user: with the framework version fixed, a framework still compiled against javax cannot work
  with jakarta project code — such runs end BLOCKED naming the framework. Contract: `docs/INTERFACES.md` "v2.1z-ak".
- **Framework projects, changed 2026-11-19 (v2.1z-aw)** — the user: "사내 프레임워크는 llm도 돌리지 말고 그냥 jdk - jakarta까지만
  하고 파일을 내려주도록 하자. llm이 이걸 해결해주기 쉽지 않을거 같아. 사내 라이브러리쪽도 개입이 많으니까!", "<이름> 프레임워크라도
  명시 할 수 있어? 사람들이 모를거 같아서. 이거 좀 강조를 해야 할 것 같아서", and "취약점은 빌드가 실패해도 이어가도록! 어차피
  오픈소스 라이브러리 검사라!". This replaced the fix-loop decision of the bullet above (everything there about the fix
  loop applies only with `framework.fix_loop: true`); the default was `true` for a few hours on 2026-11-20 (v2.1z-bi) and
  is **`false` again** (same day, below), so conversion-only is the default. A reduced run = conversion + ONE build: `Orchestrator.no_fix_loop`
  gates `_verify_fix_loop` and the plan advisor (no pre-try, stored script, LLM; `llm=0` is literal), the entries stay
  open with a note, journal `verify_loop_skipped`, one hand-over line, exit 2 on a failed build, the converted tree is
  delivered. The framework is named everywhere a person meets the run: `framework.name` or
  `FrameworkConfig.display_name` (artifact found → patterns; role words like `core` cut; `example-fw-core` → `Example`;
  the real name is a company name: never in the repo) → `FrameworkUse.name`; the sentence
  「<이름> 프레임워크는 JDK 21, Jakarta만 적용합니다.」 heads the report block (now directly under the head table) and is
  a highlighted notice on the upload card (`GET /api/configs` → `framework`), the run card and the result card
  (`GET /api/runs/{id}` → `framework`). The Korean guide of a failed conversion-only run has 「변환 뒤 남은 빌드 오류」
  instead of 「해결하지 못한 오류」 and never implies a fix was tried. **Remediation after a failed build**
  (`remediation.after_failed_build: framework | never`): `_chain_remediation` chains a conversion-only framework run
  whose final build was attempted and failed with `baseline_may_fail=True`; ordinary failed runs and the
  remediation-only flow are unchanged (my scoping; the user was told; since v2.1z-bi framework runs with the loop on chain too). In the remediation
  (`RemediationState.baseline_tolerated`) the failing baseline build is recorded and the flow goes on; a candidate build
  may fail only with the baseline's errors (`maven.compare_with_baseline`: same target, same failing module, every
  error key among the baseline's) → the round is committed, delivered (`DeliveryInfo.build_tolerated`) and rescanned;
  a new error = `candidate_build_failed`. Changed versions that no build confirmed never end `SUCCEEDED`
  (`INCOMPLETE baseline_build_failed`). Measured with Maven 3.9.10: `dependency:tree` resolves a sibling module from the
  reactor without packaging it, so the inventory works on an unbuilt two-module tree. Lessons: (1) a mode that
  "tolerates a failure" needs its own words at every place that words the failure (status chip, list line, ZIP badge,
  report head): the first cut said 일부만 조치됨 for a project with nothing left to fix; (2) the page's flag for a
  ZIP must come from the delivery (`build_tolerated`), not from the run's mode — a change set that ADDED an error is
  still a failed build. Fixture `fw-build-error` (a call removed after Java 8: builds on 8, fails on 21). Contract:
  `docs/INTERFACES.md` "v2.1z-aw".
- **A framework run whose conversion is done reads as done (2026-11-26, v2.1z-ck)** — the user, after the first
  framework project got through the conversion on the cluster: "사내 프레임워크는 이정도면 완료니까 미완료로 하지말고 사내
  프레임워크 java 21, jakarta 변환 완료면 완료로 화면에 표시되도록 해줘! 빌드가 안되더라도 프로세스상으로는 완료니까!" One
  rule, `sbmig.report.result_line.conversion_complete` (a reduced-scope migration, not aborted, no `rewrite-failed` /
  `hollow-reactor`, a real OpenRewrite result for every planned conversion step and all of them ok, a final build
  result), read by every place
  that words the outcome: the run status (`conversion_complete: true`), the page (title in the success colour, 「완료」
  in 「지난 실행」, the build step in the warning colour instead of a red cross), the admin page (result word
  `converted`, 「변환 완료」) and the head of both reports. **Unchanged**: `success`, exit 2, `SBMIG-RESULT … build=FAIL`,
  the fleet's `incomplete`, the error sections: the build did fail, only the name of the outcome changed. The rule is
  derived from what a report already stores, so runs that ended before it existed are shown the new way. My choice,
  told to the user: it also holds with `framework.fix_loop` on. Four review rounds shaped it: an MSA plan with one
  service step skipped for the time budget, a pod that died after `report.json` was written (the label is given
  only for exit code 0, 2 or none) and files OpenRewrite could not read (a reduced run now names them in
  「확인해 주세요」) all read as done at first. Lesson: a label that says "done" needs a test that drives the real
  engine into every way of not being done; reports built by hand in a test only show the rule agreeing with itself.
  Contract: `docs/INTERFACES.md` "v2.1z-ck".
- **Framework projects get a second way: conversion into a generated Spring Boot project (started 2026-11-27,
  v2.1z-cl: the converters; wired into a run by v2.1z-cm, next bullet).** The user showed the company's guide to an
  earlier in-house tool that generates a new project from a framework project (service XML, SQL files, JSPs) and
  said that framework projects will be handled in two ways from now on: "프레임워크만 업그레이드 하는 방법이랑 사내
  프레임워크로 적용하는 방법 … 디렉토리는 명시되어있는대로 쪼개주면 될거 같구". My reading: way one = the framework
  stays and is upgraded (its document was promised, nothing designed before it arrives; today's reduced run of the
  bullets above is the closest thing); way two = the guide's conversion, with the module directories the guide
  names (parent + `{p}-boot` / `-domain` / `-service` / `-store`). The guide is the specification (that tool's source
  is not here): its rules live in **`docs/FW-CONVERT.md`**, the code in `sbmig/fwconvert/` (`rules.py` +
  `knowledge/fwconvert/rules.yml`, `model.py`, `naming.py`, `identity.py`, `inventory.py`, `sqlmap.py`,
  `servicexml.py`, `resources.py`, `javagen.py`, `frontcopy.py`, `apimap.py`, `ajax.py`), tests in
  `tests/fwconvert/` (`test_chain.py` runs the modules one after another; `test_javagen_spring.py`, integration,
  compiles the generated classes against the Spring 7 / MyBatis jars of `~/.m2` and sends requests through MockMvc
  and H2). Rules that hold here: (1) the framework's name and company class names never enter the repository —
  rules carry the token `{Fw}` / `{fw}`, filled from the framework's display name; company values (package root,
  domain codes, company activity classes, external-call words) arrive through an overlay, later the company config;
  tests use `Example` / `com.example`. (2) No version from the guide (Java 17, Boot 3.5.13, pinned libraries) is
  written into a generated pom: sbmig's target, the parent chain and the repository decide. (3) Project files are
  untrusted input: no entity resolution, every scan linear or capped, no path leaves its root, a bad file is an
  error entry or a hand-over item, never an exception. (4) Where the guide records a defect of the earlier tool, or
  is silent, the rule made here is marked *sbmig* in the document. Mine, not confirmed by the user: the target line
  (JDK 21 / Boot 4.1.0 instead of the guide's), the company names staying out of the repository (it costs the user
  hand-typed values in the company config), everything marked *sbmig*. Not built: skeleton and poms, datasource
  step, carried-over classes, the gate, the pipeline, the run scope and the page's choice between the two ways, the
  report section, the real-Maven run. Lessons of the five review rounds (21, 8, 6, 3, 3 reproduced defects):
  (a) a generator is only checked by running what it generates — a body-less POST answered 500, every count
  returned 0 and camelCase page links answered 404 while 630 unit tests on the generated text were green;
  (b) a fix written quickly is new code, and a hand-written scanner over untrusted text is where it shows: the
  script scanner of `apimap.py` hung on a new shape in four rounds running, until it got a work budget per file
  (every step charged by the distance it examines) instead of one more shape fix; (c) a border between two
  implementers' modules needs its own check that the pipeline calls (`ajax_targets_without_controller`,
  `duplicate_mappings`), because each side was right by its own tests.
- **The conversion is part of a run (2026-11-27, v2.1z-cm; the bullet above describes the converters).** The user's
  answers the same evening: the generated project is structured by the company rule sbmig already has ("우리 parent랑
  mandatory인 boot-jar, comp-jar로 구조화 하는 로직이라 이 규정으로 가면 돼"), "구조화 후 수정 루프로 넘기면 되구",
  "화면에서 선택 가능하게"; the package and project name come from the uploaded project's root pom ("루트 pom 보면
  프로젝트 이름이 있잖아?! 그걸로 쓰면"); and a table of class names in the company config cannot work because every
  project has its own activity classes ("프로젝트가 한두가지가 아닐텐데 이게 문제네?"). So: per-upload value
  `framework_mode` (`reduced` | `convert`, a twin of `flow`; server default `framework.mode`; config section
  `convert`); in mode `convert` INTAKE runs `sbmig.fwconvert.pipeline.convert_project`, replaces the working tree by
  the generated project and commits `convert: generated Spring Boot project`; the one analysis then sees a
  multi-module Spring Boot project and the ordinary flow follows (`restructure.boot_pom`: company parent, mandatory
  artifacts, role parents; review; build + fix loop; remediation). A company sets NOTHING for it: names from the root
  pom, a project's own activity class judged from what it extends and from the SQL statement its key reaches, one
  hand-over item `[CUSTOM_ACTIVITY]` per such class. Contract `docs/INTERFACES.md` "v2.1z-cm", operators
  `agent-doc/15-framework-conversion.md`, fixture `fixtures/projects/fw-convert-basic` (a whole real-Maven run:
  exit 0, WAR built). Rules that are easy to break: (1) `pipeline.has_convertible` decides by CONTENT whether there
  is anything to convert, before any refusal and before the tree is touched: a plain Spring project with a
  `context-service.xml` was once converted into an empty project and lost its code; nothing to convert = the run
  goes on untouched. (2) No credential of the source project is written anywhere: the password is a placeholder
  (`${SPRING_DATASOURCE_PASSWORD:}`), credentials inside the JDBC URL are stripped and a final wall withholds any URL
  that could still hold one (`datasource.may_carry_credentials`); two review rounds found a new URL form that leaked
  until the rule became "write only what cannot hold a secret". (3) The tree swap deletes nothing before the
  conversion commit exists: the as-is entries are moved to `<run dir>/convert/asis/` and moved back on any failure,
  and the abort reason says "put back" only after the folder is seen empty. (4) Excerpts of source files exist only
  in `<run dir>/convert/queue.json` and are scrubbed before they are written. (5) A method that will fail when
  called is never silent: `[AMBIGUOUS_SQL_KEY]`, `[UNKNOWN_SQL_KEY]`, `[NO_SQL_KEY]`, `no address:` lines. (6) The
  reports' sentence about what happened after the conversion lists only the stages that ran. Not built: carried-over
  classes (the project's own utilities and entities are not in the result), the upgrade way (waits for its
  document). Not checked: a real framework project, the company's parents (the generated poms rely on the role
  parents managing what `spring-boot-starter-parent` manages), Job mode with the new value.
- **Framework projects get a third way: the framework upgraded in place (2026-11-29, v2.1z-cn).** The user sent the
  vendor's upgrade guides and decided: go to the framework's Spring Boot line ("6까지 가자"), JDK 21, the way takes
  the place of 「JDK 21, Jakarta만 적용」 on the page, the company parents are NOT applied here, a JSP project stays
  a war, beans a project wrote into XML stay there and are imported ("임포트 리소스는 하고 가이드에 명시해서
  확인하라구 해야지뭐!"), only the datasource options the guide maps move to Hikari. `framework_mode: upgrade`
  (`sbmig/fwupgrade/`, `sbmig/loop/upgrade.py`, config section `upgrade`); rules `docs/FW-UPGRADE.md`, contract
  `docs/INTERFACES.md` "v2.1z-cn", operators `agent-doc/16-framework-upgrade.md`, fixtures `fw-upgrade-basic` and
  `fw-upgrade-reactor`, stand-in of the framework's Boot line `fixtures/libs/example-fw/*/v2.0.0`
  (`tests/fwupgrade/standin.py` builds and STARTS an upgraded project). The way exists only on a server whose
  config sets `upgrade.min_version` (the first version of the framework's Boot line, a company value like
  `upgrade.xmlns_base`): without it nothing changes. Order of a run: intake decides and gathers facts, the recipes
  run on the tree as uploaded, the plan step `transform.framework_upgrade` raises the framework and makes the
  project a Spring Boot application (commit `upgrade: framework on Spring Boot`), then build, fix loop
  (`upgrade.fix_loop`, default on: my choice) and remediation. Rules that are easy to break:
  (1) The upgrade runs AFTER the recipes (raised first, `javax` sources do not compile against the framework's
  jakarta line and the forked recipe run fails). A step that is skipped (`nothing to change`, `recipes did not
  run`) makes the run a `reduced` run for what FOLLOWS, and its line names the recipes that already ran.
  (2) On incomplete evidence the project's own definition stays and an item names it; nothing a `web.xml` or a
  context file declares disappears silently; a location is imported as written when it cannot be resolved here.
  (3) An application that imports XML keeps classic bean overriding
  (`spring.main.allow-bean-definition-overriding=true`).
  (4) **A dispatcher file that is not one of the framework's shapes is "carried": merged into the one application
  context, and equivalence with the classic layout is not promised.** Every hazard that can be seen is named in
  its item (`dispatcher.DISPATCHER_CARRIED_REASONS`); the alternative (its own servlet with a child context) was
  measured and is not exact either. Read section 5.1 before "fixing" one more difference of that merge.
  (5) **An edit that is not needed is not made.** The connection pool class and `MappingJackson2JsonView` are never
  renamed and no fix renames a property, although the vendor's guide does: three review rounds each found another
  application that the rename stopped (a child bean, `getMaxActive`, `#{pool.maxActive}`, a
  `PropertyOverrideConfigurer`, a file the survey did not see), and every one started with the bean left alone.
  The library of a kept class stays on the classpath instead (`boot.kept_class_libraries`). Only classes that no
  longer exist on the target line are renamed. Spring's classes are matched by full name. A core bean is removed
  and the datasource moved only with every Spring XML file of the tree in view (`contextxml.TreeFacts`), and the
  datasource only when every bean that takes it is a Spring or framework class. A Boot-style module's
  `application.properties` is never edited. What the tree builds itself is the project's, whatever its name: an
  artifact a pom of the tree builds is never a framework artifact, and a class the tree holds a source or class
  file for is never a framework class (`TreeFacts.own_classes`), in every place that recognises a framework
  class by its simple name. **When the fix of an automatic edit needs one more condition, ask
  first whether the edit is needed at all.**
  (6) **Addresses are named, not solved.** Several classic dispatchers answered only their own url-patterns; one
  dispatcher on `/` answers everything. Every web module that is made a Spring Boot application gets the standing
  item `single-dispatcher`, with `root-files-open`, `annotated-controllers`, `addresses-may-open` and
  `shape-may-open` where more is known. Do not try to detect every way an address can open.
  (7) No value that can be a secret is written: a literal datasource password keeps the bean in the XML, item
  texts hold names only.
  (8) A file the upgrade creates is in its commit even under a path the project's ignore rules hide; an existing
  ignored file is never force-added; the step stops before writing when it would have to change such a file.
  (9) Every sentence about the upgrade is built from what the run did (`markdown.upgrade_kind`, the module rows'
  `boot_style` / `changed`), and a setting is named only when it governed.
  (10) The fix loop's guard (`fixloop._upgrade_guard_unsafe`) protects the upgrade's own list of XML
  (`UpgradeInfo.xml_files`), every definition with an id and every alias. It is a net for mistakes, not a wall.
  Framework and vendor names never enter the repository (tokens `{Fw}` / `{fw}`). Not built: XML beans to Java
  configuration by the LLM (the user asked whether it would cause errors; I recommended against it as a default
  because start-up-only errors pass the build gate; not decided). Not checked: the real framework, the company
  repository and cluster, Job mode, MSA. Seven review rounds; the last three were narrow and still found serious
  defects, all of two kinds (an edit of ours in a kept XML file stops an application; an address opens unnamed),
  and each was answered by doing less. I then closed the reviewing with a round that only verified the fixes
  (every reproduction of rounds 5 to 7 clean; two defects in what round 7 itself had added, fixed):
  equivalence for arbitrary classic applications cannot be proven on a stand-in, and the next thing that tells
  more is a real framework project at the company. Lessons: when a feature MERGES things that were separate
  (contexts, dispatchers), list what each side could see of the other before building, measure the alternative
  that keeps them apart, and write the boundary into the specification on day one; a classic application is only
  compared honestly by running it beside the upgraded one (the round-3 reviewer did, in an embedded Tomcat, and
  found eight differences that 12,000 green tests had not); an automatic edit that follows a vendor guide is still
  ours to justify case by case.
- **A generated root pom is not delivered when the run keeps the project's structure (2026-11-30, v2.1z-co).**
  Company framework projects are often `APP` / `DB` / `STATIC` / `DEV` at the top with `APP/pom.xml` aggregating
  `APP/BATCH`, `APP/EAR`, `APP/WEB` and no root pom. The user saw the root pom intake generates (v2.1k) in an
  upgrade's result and asked whether the guide or Spring Boot wants it. Neither does (it exists because Maven and
  sbmig's readers start at the upload root and a full migration's company layout needs one), so: "업그레이드 같은
  경우는 결과물에 안넣는게 좋겠어!" The rule (`docs/INTERFACES.md` "v2.1z-co"): a root pom generated for a SINGLE
  top pom is used while the run works and removed before anything is delivered, when the plan's scope is
  `jdk-jakarta` (modes `reduced` and `upgrade`: my reading of "업그레이드 같은 경우", told to the user). A full
  migration, mode `convert`, a dry run, a tree with several top poms, a run stopped before a plan exists keep it;
  so does a root that a pom names as `<parent>` or whose `<modules>` were changed during the run
  (`aggregator_kept`). Commit `finalize: generated root pom removed (<dir>)`, flag `aggregator-removed`, journal
  `aggregator_removed`; the report's name becomes the top pom's artifactId. Rules that are easy to break:
  (1) the removal happens at the end of the last phase step, because the chained remediation runs BEFORE
  `_finalize` in the graph engine; (2) nothing may start Maven at the root afterwards: the javax inventory is
  taken just before the file goes (the first cut lost `javax-api-on-classpath` in every removed run), and a new
  Maven call or root-pom reader in `_finalize` must be checked against a run that keeps the file; (3) what the
  report lists and counts after a removal is the project's own (profile poms, recipe results, operator checks,
  code changes, the error list's name), while `profile.json` and the journal stay as recorded; (4) the upgrade is
  told through `UpgradeOptions.generated_root` and then never edits, lists or names that pom: the project's top
  pom stands in. With it came: module rows carry `edited` beside `changed` (a module changed only through its
  parent pom is worded as such), an EAR module's `NOT_WEB` item says that its WAR is now a Spring Boot application
  on Jakarta Servlet 6 (`ear-packaging`; no application server was tried). Fixture
  `fixtures/projects/fw-upgrade-rootless`. **Open, do not design before the user's facts arrive:** the vendor's
  guides describe one standard project and say nothing about layouts (seven files searched: no modules, antrun,
  packaging). At the company `WEB` sometimes has no pom, some projects copy `DEV`'s content into `WEB` with
  antrun at build time, some list `DEV` as a module (with a `web.xml` of its own), `APP/pom.xml` may list only
  `WEB` or only `DEV`. Today a web module is one whose own folder holds `web.xml` under `src/main/webapp`,
  `WebContent` or `webapp`: an antrun project gets its versions raised only, and two modules with a `web.xml`
  are both made applications (a jar `DEV` would become a war). The user will send the directory layouts in one
  go. Lessons: when a step removes or renames something at the end of a run, list every reader and every tool
  call that comes after it before writing the step (one independent reviewer found the lost inventory by
  running the same tree with the file kept); a fixture's report read top to bottom by its author found five
  false lines that 13,000 green tests had not.
- **`build=` of `SBMIG-RESULT` says what the final build did (2026-12-01, v2.1z-cp).** A company run ended with
  BUILD SUCCESS in the log and `exit=2 build=FAIL attn=rewrite-failed,tests-not-compiled,hollow-reactor`; the user:
  "이건 무슨 버그야". The token had mirrored `success` on purpose since v2.1z-c; that was wrong for a reader. Now
  `RunReport.build_passed` (every planned final build ran and passed) is stored at finalize and
  `result_line.report_build_ok` is the ONE rule for the token (an aborted run, the remediation-only flow and a
  report without the field keep their old answers); `exit=`, `attn=`, `success` and the fleet's status did not
  move. `result_line.passed_build_veto` names why a run with passing builds is not a success (`hollow-reactor`,
  `restructure-failed`; a conversion-only run whose conversion failed comes first), and every place that words
  the outcome reads it: both reports' head, the console summary, the page's card / stage rail / list line, the
  admin page. Do not read `not report.success` as "the build failed" anywhere new. The same run showed what a
  hollow reactor costs when it runs to the end: the recipes failed, the restructure split a module that holds
  nothing, a moved module's relative antrun path pointed outside the project, and the fix loop switched the
  project's own assembly step off to get a green build of modules that compile nothing. I recommended stopping
  such a run at analysis (as ADF projects are); the user has not decided. The layouts themselves (sources in a
  workspace folder beside the modules) are the same open question as the framework projects' `DEV` folder.
- **After the build passes, versions the parent chain manages are not written (2026-12-01, v2.1z-cq).** The user,
  after company runs: "빌드 성공 이후 각 페어런트들이랑 spring boot나 dependency management에서 버전 관리하는 애들은
  version 명시 안하도록 변경가능하지?", "라이브러리 변경은 전부 boot 호환 안정화 버전으로 변경하도록 하자", and on
  the remediation's deliberate versions "이런 강제버전 붙는거 안좋아하는데 필요는 할거 같고" (they stay). The
  restructure's clean-up before the first build stays (`layout.drop_managed_versions: gte`); a second one runs
  after the migration's last build (`layout.final_version_tidy: any`, `sbmig/restructure/version_tidy.py`,
  `Orchestrator._version_tidy`, record `RunReport.version_tidy`; a full migration and an applied upgrade, not a
  reduced run). Rules that are easy to break: (1) **the build decides**: rows are `same` / `older` / `newer` /
  `unknown`; all removed and built; then the newer ones put back and built; then the older ones too; then
  everything put back without a build. Always `clean package` (the compiler plugin does not recompile for a
  changed classpath). A failed tidy build leaves no error entry, attempt or KB record. (2) **An edit the tidy
  cannot fully account for, or that no build of the run can confirm, is not made**: profiles, plugin versions, a
  management entry with a scope or exclusions, own management of a pom chain that imports a BOM, a dependency a
  plugin of the same pom names with a version. (3) **The record is measured, not predicted**: after the
  confirming build the effective versions are captured again and the rows are written from what Maven says;
  the reviewer twice found rows whose "now uses" version was a wrong prediction, and fixing the formula case by
  case would have found a third. (4) When the poms cannot be put back the run is NOT a success (`unconfirmed`,
  exit 2): the one case where the tidy changes a verdict. Fixture `fixtures/projects/versions-tidy` ends
  `partial` by a real failed build. What I explained to the user about Jackson: Boot 4 manages both lines,
  `jackson-annotations` stays `com.fasterxml` by design, a library that only takes Jackson 2 keeps it; the
  defect was the explicit version, not the group id. **Next, known and reproduced:** a multi-module project that
  does not compile on JDK 21 as uploaded loses its WHOLE recipe run (the `runNoFork` retry cannot resolve a
  sibling module that was never built), which is why Springfox, Hystrix and half of Jackson stayed unconverted
  in a company run; measured ways around it are in the scratch brief `out/scratch/rewriteladder/BRIEF.md`
  (compile errors tolerated in the forked run; the failing plugin skipped; sibling stubs in a run-private local
  repository in front of the shared one). After that: Hystrix, `spring-cloud-sleuth-zipkin` and Springfox are
  replaced by the fix loop too when they are still in the project after the recipes (the user: "레시피로만
  판단말고 LLM에서도 변환을 시도해야"). A measurement that cost time: OpenRewrite skips files an enclosing git
  repository ignores, so a copy of a project under `out/` without its own `.git` shows a recipe that "passes and
  changes nothing".
- **The recipe run survives a project that does not build on JDK 21 as uploaded (2026-12-01, v2.1z-cr).** A company
  multi-module Boot project kept Springfox, Hystrix and half of Jackson because the whole OpenRewrite run had
  failed twice ("RunNoFork까지 실패했어"): `rewrite:run` forks the lifecycle and fails in compile, and
  `runNoFork` cannot resolve a SIBLING MODULE that was never built. That hit every multi-module project that
  does not compile on JDK 21 as uploaded (a removed JDK API, old Lombok, `<source>1.5</source>`), silently
  turning the migration into fix-loop handwork. Now a ladder (`sbmig/rewrite/runner.py`, `ladder.py`,
  `openrewrite.ladder`): `forked` → `tolerant` (`-Dmaven.compiler.failOnError=false`) → `skipped` (the failing
  plugin's skip property, table `knowledge/rewrite/skip_properties.yml`, 15 plugins each verified by a run) →
  `nofork` (plain, as before) → `nofork-stubs` (reactor modules the local repository lacks, staged in
  `<run dir>/rewrite-repo` with `-Dmaven.repo.local.tail`, Maven 3.9+). Rules that are easy to break: (1) the
  properties belong to the RECIPE run only: never to a build, the fix loop, the tidy or the remediation; (2) the
  shared local repository is never written; (3) the last rung never does worse than the old code: the plain
  `runNoFork` runs first and a module the repository holds is never staged (the review found an empty stub hiding
  a sibling's real jar); (4) the failing plugin is read from Maven's `Failed to execute goal` line, never from a
  word in an error text. `RewriteResult.rung / tolerated / tried`; operators: `agent-doc/17-recipe-run-ladder.md`.
  Fixtures `boot2-multi-nocompile` (new), `msa-shared-lib` and `enforcer-java8-werror` (converted now). Beside
  it: `mvn.local_repo_path` had read the commented example path out of Maven's stock settings. **Measured facts
  worth keeping:** `failOnError=false` also gets past `Source option 5 is no longer supported` but not past a
  javac crash (old Lombok) or `release 5`; `maven.antrun.skip` works on antrun 1.7, 1.8 and 3.1; Maven 3.8
  ignores the tail property and downloads everything into the private folder; OpenRewrite changes NOTHING in a
  project that an enclosing git repository ignores (a scratch copy under `out/` needs its own `git init`).
  **Next, with its input known from the new fixture:** after a full recipe run Hystrix is `@CircuitBreaker`
  without the AOP starter and without a `Throwable` in the fallback, `spring-cloud-sleuth-zipkin` stays as a
  management entry with no tracing bridge (target `spring-boot-starter-zipkin`), and a reactor gets no springdoc
  dependency: the user wants these finished by the fix loop too ("레시피로만 판단말고 LLM에서도 변환을 시도해야"),
  and two advisory sentences are false for such a run.
- **An end-of-life library is finished, not only listed (2026-12-02, v2.1z-cs).** The user: "hystrix, sleuth는
  레시피로만 판단말고 LLM에서도 변환을 시도해야 할거 같은데"; Springfox in a Boot project had the same shape. Three
  layers for `hystrix`, `sleuth`, `springfox`: (A) recipe sets planned by detected library (`springfox_ui`,
  `hystrix_aspectj`, `sleuth_micrometer`, `springfox_legacy`, `springfox_springdoc`, `starter_logging_exclusion`,
  beside the older `hystrix_resilience4j`); (B) a completion step after the last build passed and before the
  version tidy (`sbmig/loop/completion.py`, detectors `sbmig/analyze/leftovers.py`, rules
  `knowledge/libraries/completion.yml`, settings `completion`): stale management entries removed without the LLM,
  then the stored script, then at most `max_llm_tries` asks, each followed by the planned final builds and the
  detectors, kept only when the build passes and the leftovers are a strict subset; (C) the report built from the
  record `RunReport.library_completions` and the final tree (`sbmig/report/eol.py`). Contract
  `docs/INTERFACES.md` "v2.1z-cs", recipes `docs/RECIPES.md`, operators `agent-doc/17-recipe-run-ladder.md`.
  Rules that are easy to break:
  (1) **A recipe run leaves every pom loadable.** An MSA plan runs the recipes once per service and Maven reads
  every module's pom each time. No composite removes a `<version>`; none holds `latest.release` (it takes release
  candidates, and Boot 4.2.0 in a project without a Boot parent).
  (2) **sbmig resolves every version a composite writes, before the run** (catalog `versions`: `target-boot` or
  `repository-release`), and the values travel with the plan step. Nothing is cached in the process: `sbmig fleet`
  and the web server run many projects in one process, and a remembered failed lookup switched the library
  recipes off for every later project. Unresolvable = the library's sets are left out, with a plan note, and the
  completion step does not ask about that library either.
  (3) **No composite touches a `<dependencyManagement>` entry of the old libraries or the value of a project
  property.** Both are shared by poms a per-service run cannot see. The upstream
  `ChangeDependencyGroupIdAndArtifactId` rewrites a version property (`${springfox.version}`, in the parent pom
  too), after which the next service asked for `springfox-boot-starter:3.2.1`: a swap is therefore an XML edit of
  the ONE declared entry (own groupId and artifactId, no classifier, the literal version) under a model
  precondition (`DependencyInsight`, `onlyDirect`) that holds only for poms of the run's selection.
  (4) **An undeclared management entry is removed, by sbmig or by any try, only when a COMPLETE dependency tree
  of the final builds shows that nothing resolves its artifact.** It may pin a transitive dependency. Complete =
  every module any pom names (profile modules too) is printed; the tree is read without `-Dincludes`, because
  with it a module without a match prints nothing. A resolving entry is held, one behind an unknown tree is left
  (`held-management:` / `unchecked-management:` in `why`); neither is asked about and a try that removes one is
  rolled back, a stored script included.
  (5) **A completion try may change, and is sent, only poms and `.java` / `.kt` / `.groovy`.** Setting files are
  never edited and never put into its prompt; setting keys are report-only (`property` rows).
  (6) **Never a verdict, with one exception**: a tree that cannot be put back is `unconfirmed`
  (`library-completion-unconfirmed`, `exit=2 build=FAIL`), like the version tidy's.
  (7) **A scan that did not finish is "unknown", not "nothing left".** Detectors read only what git tracks.
  (8) **Framework runs plan none of the library-driven sets** and run no completion step (no restructure and no
  Spring Cloud BOM to carry a swapped starter). The commit before planned the Hystrix set for `upgrade`; that
  run blocked. If the user wants it there, import the Spring Cloud BOM in that way first.
  (9) **Every sentence about these libraries comes from the record and the final tree**; "applied" only when a
  final pom declares the replacement; a held or unchecked entry never stands under "change the rest".
  Found in shared machinery and fixed for EVERY fix loop: a roll-back deleted files the project's ignore rules
  hide (now `Workspace.shield_ignored()` and a restore inside `revert_to`; a change is attributed to a try's own
  write window with `shield_mark()`, because my first rule blamed a try for what the build wrote); fix prompts
  carried credentials (`sbmig/fix/prompt_mask.py`; a try that would write the mask token into the tree is
  rejected). Known and not fixed: a reactor with a shared root planned per service (the UPSTREAM Boot recipes
  still change the root; the fix is one recipe run for a shared root), the structure review's unmasked poms, and
  the list in section 5 of the contract. Nine fix rounds after two independent reviewers. **Lessons:** I
  reversed my own decisions four times on the reviewers' evidence (twice the version rule, the unknown-tree
  rule, the `-Dincludes` call), each time because I had decided from how a tool reads instead of running the
  shape that hurts (per-service runs; a repository that lists pre-releases; a module that prints nothing): run
  the hostile shape before deciding. "Nothing uses X" is a claim about the BUILD: ask the build system, check
  that its answer is complete, and protect X when it is not; three rounds went into learning that for one
  automatic removal. What is shared across modules (a management entry, a property, a root pom) is not a
  recipe's to change in a per-service plan. An agent's LAST message is the only one the PM receives, and even
  the completion notice can be lost (twice the work stood still for hours while a finished report lay in the
  transcript): the brief says "your last message is your own report", and while agents run the PM keeps a
  background watcher on their transcripts and reads a transcript instead of waiting. Five agents with
  `pytest -n auto` and Maven each took the machine to a load of 100: `-n 4` and one Maven pipeline per agent.
  **Next, approved:** facts first from Maven on the final build, then an LLM judgement of pom consistency as
  report items; the folder layouts (`../DEV` as the WAR module, the Eclipse layout, antrun) join it: the LLM
  reads the build files, Maven resolves the paths, and one check compares what the as-is build packaged with
  what the result packages (memories `sbmig-versions-and-eol-libraries`, `company-layout-photos-2026-12-02`).
- **The restructure deletes only what it accounts for, and what it keeps is outside the migrated build
  (2026-12-02, v2.1z-ct; part 1 of the work on projects without a root pom).** The user's company layouts
  (`APP` / `DB` / `DEV` / `STATIC`, no root pom) were rebuilt with made-up names in two shapes and run in the
  three ways (`out/scratch/layout/`): one of six results behaves as before. Shape A: `APP/pom.xml` lists
  `../DEV`, and `DEV` IS the WAR module (Eclipse layout: `src` with resources inside, `WebContent`, antrun
  picking one `applicationContext<Variant>.xml`). Shape B: `APP/WEB/pom.xml` compiles `../../DEV/src` through a
  custom compiler execution and copies DEV's pages and settings with antrun. Found on the way and fixed first:
  the merge removed a merged module's folder WHOLE, with a sub-folder whose pom no aggregator lists, and the
  report said its main class was "kept". Rules that are easy to break:
  (1) A file leaves its place only when it was moved, merged into a written file, lost a `first-wins`
  collision (saved under the run folder), or is a by-product directly under a merged module
  (`sbmig/restructure/file_accounting.py`); the rest stays byte-identical; a removal without a reason is put
  back from the start commit.
  (2) **"Stays where it is" is only half a rule.** Every later step saw the kept files as part of the
  application: a kept bean XML was imported by the generated application (build ok, start-up failed, where the
  commit before had started), the structure review edited a kept pom, Maven was started on it. The other half:
  ONE predicate `Workspace.is_outside_build` (persisted in `<run dir>/outside-build.json`); `Workspace.glob`
  hides kept files from every finder, `walk()` / `zip_result` do not; the fix loop and the completion loop
  refuse an edit to one. A new reader of project files goes through the workspace's finders, not `os.walk`.
  (3) Sentences are written from where the files are after the merge, never from the analysis.
  Flag `files-left-in-place` (attention code). **Measured, for the parts still open:** the full migration of
  shape A builds and does not start (resources of `src` and the pages of `WebContent` are in no artifact, every
  context variant is imported); all three ways fail on shape B (the recipes never read `DEV/src`); the upgrade
  stops on a non-standard web root; a project that does not compile still yields a complete as-is war with
  `-Dmaven.compiler.failOnError=false`, so "what was packaged before" can be OBSERVED instead of derived from
  plugin settings (the generic check the user asked for: "일단 범용적으로 가는게 제일 좋아보이는데"). The user also
  showed that an LLM reads such build files well (it found the hidden `DIR_DEV` link a person had missed) and
  wants it used for the structure; agreed division: the LLM reads, Maven's effective pom resolves the paths,
  the disk and the build confirm. **Lessons:** before telling the user that sbmig lacks something, grep for it
  (I said "no ADF check"; `sbmig/analyze/adf.py` has refused ADF projects since v2.1z-d); a fixture can hold a
  defect as its expectation (`rootless-unlisted-module` asserted the deletion): when a rule changes, read what
  the old expectations asserted; a reviewer who runs the commit before beside the change finds regressions
  that 13,000 green tests do not.
- **What the as-is build packaged is in what the result packages: a check (2026-12-02, v2.1z-cv; part 2 of the
  work on projects without a root pom).** A full migration of the company layout builds and cannot start: the
  as-is WAR held 9 classpath resources and 6 web files through the war plugin's `webResources` /
  `warSourceDirectory`, the result's artifacts hold one. The user on the method: "그랭 저방식이 맞겠다 언제 빌드
  플러그인 분석 파악하고 난리부르스 치는것보다 이렇게 결과물 맞추는게 맞겠다": the ARTIFACTS are compared, plugin
  settings are not interpreted. At the end of planning the project is copied into the run folder and packaged
  once (tests skipped, compile errors tolerated), the artifacts are listed (`logs/asis-artifacts.json`), the
  copy is deleted; after the last passing build the result's artifacts are listed and every as-is entry that
  no result artifact holds is reported: `RunReport.packaging`, flag `packaged-content-missing`, the Korean
  guide's FIRST item 「결과물에 빠진 파일」, the English section "Packaged content". Nothing is carried yet (the
  next part). Code `sbmig/analyze/packaged.py`, `Orchestrator._packaging_observe` / `_packaging_compare`,
  settings `packaging_check`; contract `docs/INTERFACES.md` "v2.1z-cv", operators
  `agent-doc/18-packaging-check.md`, fixture `rootless-eclipse-war`. Rules that are easy to break:
  (1) **Never a verdict.** Exit code, `build=`, the result ZIP, the error list and the KB are identical with the
  check off; the as-is side takes at most `budget_share` of the run's time left (it once used all of it and a
  passing run ended `time-budget-exhausted`).
  (2) **"Missing" is said only about an entry that was really compared.** An entry that could not be read
  (size, ratio, read budget, time) and that no rule finds is `uncompared`; nothing missing and something
  uncompared is `unknown`, never `ok`.
  (3) **An entry is found by FOLLOWING THE FILE, not by comparing names and bytes**: same path; else the final
  file its `source` became (the code-change view's origin map, `codediff.compute_origins`) packaged where Maven
  maps it or with its content; else same content. One result entry credits one as-is entry. My first rules
  (same path, `legacy-config/<same name>`, the same sha256 anywhere) reported a JSP as missing that the run had
  moved AND converted to jakarta, in the first item of the guide, and called unrelated files found.
  (4) **The project is never built or edited for this**; adjustments (`unpinned`: the failing version's pin of
  a default-lifecycle plugin removed in the COPY; `skipped`: the recipe ladder's skip property) touch the copy
  and that one Maven call, and are recorded only when the next build no longer fails there.
  (5) The as-is build writes no `build` journal event (the page lists those as the run's builds), and a SIGTERM
  during it removes the copy and is then delivered again, so the run ends as at any other moment.
  (6) The archive reader is bounded by what it reads, not by what an archive claims (the central directory is
  counted before `zipfile` sees it).
  **Measured facts worth keeping:** `maven-war-plugin` 2.2 cannot load its mojo on JDK 21 (no WAR), and with
  the `<version>` removed Maven uses the version of its own bindings and the WAR is complete; an old Lombok
  crashes javac 21 even with `failOnError=false`, and `-Dmaven.main.skip=true` then fails in
  `spring-boot-maven-plugin:repackage` (no main class): such projects end `unknown`; a standard-layout project
  is `skipped` in `auto`, so this costs nothing there. Found by the check on an ordinary fixture and left for
  the next part: `src/main/webapp/META-INF/context.xml` is in no artifact after a full migration. Seen and not
  in scope: five restructure follow-up sentences have no Korean form and appear in English in the Korean guide.
  **Lessons:** three review passes (12, 6, 1 reproduced findings), and the worst one was the PM's contract, not
  the implementation: a rule that compares what two things LOOK like (name, bytes) fails as soon as the run
  changes both, which is what a migration does; ask "what did this file become" instead. A patch rule added to
  silence one false alarm (`legacy-config/<same name>`) made a false silence. "Observe at intake" made a
  refused project pay for a build: put a costly step after the last cheap refusal. The reviewer found the time
  budget defect by running the same project with the feature on and off; that comparison belongs in every
  brief for a feature that "changes nothing".
- **What the war plugin copied into the classes is still copied, and a declared context is imported only when
  the result is known to have it (2026-12-02, v2.1z-cw; part 3 of the work on projects without a root pom).**
  The packaging check was run on the made-up company project with the COMPANY module layout (`{name}-boot` /
  `-back` / `-front`): web files 6 of 6 (the front module), classpath resources 0 of 9, root Spring context
  not loaded. The as-is WAR module puts its resources on the classpath through `<webResources>` (target
  `WEB-INF/classes`), one of them a file an antrun execution makes at build time, and `web.xml` names that
  build-made file. Now: `sbmig/restructure/web_resources.py` turns each unfiltered classpath-bound webResource
  into ONE `maven-resources-plugin:copy-resources` execution of the module that keeps the folder, and
  `sbmig/restructure/legacy_apply.py` resolves a declared context that the tree does not hold through this
  run's copy steps and the as-is listing of v2.1z-cv. Contract `docs/INTERFACES.md` "v2.1z-cw", operators
  `agent-doc/18-packaging-check.md`, fixtures `company-eclipse-war` (new, the company layout: packaging `ok`,
  starts with the root context) and `rootless-eclipse-war`. Rules that are easy to break:
  (1) **The translation is the literal one: a copy at build time.** `<build><resources>` is never written
  (declaring it replaces what a parent pom declares), nothing that exists in a pom is moved (a moved
  `maven-resources-plugin` entry failed a passing build), and web content is decided exactly as before (a
  folder-prefix rule made a standard WAR lose its front module: `/index.jsp` 200 to 404).
  (2) **What cannot be translated faithfully is named, not approximated**: a filtered webResource, one inside
  a profile, an unresolved path, a `prepare-package` copy whose plugin entry is not the last, a module whose
  resources plugin has a plugin-level configuration.
  (3) **A declared context is imported only when sbmig KNOWS the result provides it** (the tree after
  substituting a `web.xml` context-param; a file on a folder this run's copy step copies; the listing names
  its source; a build-directory copy step selects the name; a pattern), and every import INSIDE such a context
  must be known too. Else it is not imported, as before, with the flag `legacy-context-not-found` and a line
  that claims no more than is known. **"Not checked" is never "resolved"** (a skipped `classpath:` import and
  a 50-file limit both returned "resolved" once).
  (4) **This increment may never turn an application that started into one that does not.** A context found
  in the tree's usual places keeps the earlier behaviour byte for byte; the 51 fixtures with a root pom
  restructure identically.
  **Measured facts worth keeping:** with the code before, an Eclipse-layout WAR whose context is the real file
  `src/spring/context-main.xml`, declared `classpath:spring/context-main.xml`, started WITHOUT that context
  and without a line; Maven runs the executions of one phase in pom order, so a copy at `prepare-package`
  runs after the antrun that makes the file only when its plugin entry comes later; a plugin-level
  `<configuration>` of a plugin merges into every execution of it. Seen then and fixed the same night (v2.1z-cx): JSTL 1.2 (the `javax`
  taglib jar) stayed declared after a full migration and a JSP that uses it answered 500 at run time; five
  restructure follow-up sentences had no Korean form. **Lessons:** I measured the gap first on the older
  local layout (`config/artifacts.local-e2e.yml`: `module/boot-jar` + `module/comp-jar`, no front module) and
  told the user numbers twice as bad as the company's layout gives: measure on the layout the company runs.
  My first rule translated the war plugin's settings into the "idiomatic" Maven form and needed condition
  after condition; the literal translation of what the plugin DID needed none. My fix for a silent gap
  ("import what `web.xml` names as written") made three applications fail at start-up: when replacing a
  silent omission, the safe replacement is "the same omission, said aloud", and anything more needs proof
  that it works. Every regression was found by building and STARTING the same tree with the code before
  beside the change; the fixtures showed none of them.
- **A full migration replaces the javax-era JSTL in place, and the restructure's hand-over lines read in
  Korean (2026-12-02 night, v2.1z-cx).** After a full migration a JSP that uses JSTL answered 500 at run time
  (`ClassNotFoundException: javax.servlet.jsp.tagext.TagLibraryValidator`) while the build was green: the
  restructure adds the Jakarta JSTL to the boot module and the as-is `javax.servlet:jstl` stayed in the back
  module. Now a javax-era JSTL declaration (ONE list for the full migration and the framework upgrade:
  `knowledge/libraries/jstl.yml`, `sbmig/core/jstl.py`) is replaced IN THE SAME POM by
  `jakarta.servlet.jsp.jstl:jakarta.servlet.jsp.jstl-api` and `org.glassfish.web:jakarta.servlet.jsp.jstl`
  (`Restructurer._drop_javax_jstl`; no version, the removed entry's scope; modes `layout`, `boot_pom`,
  `msa_pom`), only when that pom's parent chain manages both versions; else it is left and a line says so.
  Contract `docs/INTERFACES.md` "v2.1z-cx". Rules that are easy to break:
  (1) **The rule is local.** The first version removed the javax jar from every pom when SOME pom of the pass
  declared the Jakarta one: an MSA service lost its only JSTL because another service had it, and a module
  whose Java code calls `org.apache.taglibs.standard.functions.Functions` stopped compiling. Replace where it
  is declared; never decide for one pom on evidence from another.
  (2) No version is written; when the chain does not manage the pair, nothing is replaced.
  (3) A javax-era JSTL that arrives only transitively is not handled (the javax inventory names the library).
  **The Korean lines:** every hand-over line the restructure can write has a Korean pattern in
  `sbmig/report/i18n.py` (a census found 124 lines, 31 with a Korean form before). A new English hand-over
  line needs its pattern and a line in `tests/report/test_restructure_lines_ko.py`; the patterns depend on
  the exact English wording. **No particle whose form depends on the last sound (은/는, 이/가, 을/를, 로/으로,
  와/과) follows a value**: put the value in brackets or before a noun (「라이브러리(`g:a`)가」, 「`/app` 값을」);
  a guard test reads `i18n.py`, `guide_ko.py`, `sbmig/remediations/i18n.py` and `report.py` and has an allow
  list for Korean noun phrases the code builds.
  **Running a night unattended** (the user: "서브에이전트 대기하다가 끝났는데도 못받고 멈추는 경우 없이"):
  a `CronCreate` heartbeat that fires while the session is idle, a ledger on disk
  (`out/scratch/<run>/STATE.md`: rules, a task table with the next step, a log), and a status script that
  reads the END of each agent's transcript. Agents cannot write report files (the harness refuses: "Subagents
  should return findings as text"); a `SendMessage` to a RUNNING agent moves its current tool call to the
  background; `Agent(isolation: "worktree")` makes the worktree from the repository's default branch
  (`main`), not from the current one: make worktrees by hand (`git worktree add --detach <dir> HEAD`). Times
  in a ledger are read from the clock in the same command, never estimated.
- **A Struts 1 project is refused at intake (2026-12-03, v2.1z-cz).** The user had seen Struts projects at the
  company ("Struts쓰는곳도 잇더라구!"); measured first: Struts 1 is compiled against `javax.servlet`, Apache
  published no Jakarta build, and both made-up Struts 1 projects ended `exit=2 build=FAIL` with every error
  blocked after the recipes and the restructure had run; Struts 2 has a Jakarta line (7.x) and is a different
  framework. The user: "1은 거절하자 일단!" (Struts 2 is NOT decided: no rule set is built for it.) Now
  `sbmig/analyze/struts1.py` reads the tree as uploaded for three evidence families (`code`: the project's own
  Java imports and JSP taglibs; `wiring`: `ActionServlet` in `web.xml`, any XML whose root element is
  `struts-config`; `build`: dependencies, jar names, `spring-struts`), and `Orchestrator._check_struts1` stops
  a project that has `code` plus one of the other two: exit 3, flag `struts1-project`, the sentence
  `intake.struts1_message` (「Struts 1 프로젝트는 변환할 수 없습니다. Spring MVC로 전환한 뒤 신청 부탁드립니다.」),
  a section "Struts 1 sizing" with the counts and example files the owners need to estimate the rewrite
  (`intake.struts1_policy: stop | continue`). Less than that is `struts1-traces` and a note; a scan that could
  not finish is `struts1-check-incomplete`, never "traces". Contract `docs/INTERFACES.md` "v2.1z-cz", fixture
  `struts1-webapp`. Rules that are easy to break:
  (1) **The check runs at INTAKE, before the first Maven call on the project and before mode `convert`
  replaces the tree** (the effective-pom capture of intake is a Maven call; an ADF refusal still happens at
  analysis). A refused project costs about three seconds; before, 36 s and a failed build.
  (2) **Evidence is content, not names**: a configuration is recognised by its root element whatever the file
  is called (a servlet subclass from a jar with `config=/WEB-INF/conf/actions.xml` got through as a trace),
  an import counts only as a real import (not in a comment, a string or a text block, not after the first type
  declaration), test sources (`src/test/java/`, `src/test/resources/`: what Maven calls one, not any path with
  `src/test/`) are never evidence, and a stray IDE copy the intake ignores is left out.
  (3) **Every scanner does linear work on any input, each part of the scan is confined, and a path that comes
  from the tree's text is checked before the file system is asked.** A lazy `<!--.*?-->` took 23 s on a
  crafted 160 KB `web.xml` (about an hour at the read cap); one 300-character init-param value raised in
  `is_file()` and turned a refused project into a trace.
  (4) **When two refusals apply the reader learns of both**, and the abort reason is the one that stands
  first: Oracle ADF, then the build tool, then Struts 1 (an ADF plus Struts project was told to move to
  Spring MVC, and would then have been refused as ADF).
  (5) What a requester reads never holds an exception text or an absolute path of the server.
  Known limits are listed in the contract (UTF-16, a `.java` file in a documentation folder still counts, the
  community fork below 2). Shared with every aborted run and left as it is: the lead that speaks of running
  again, the English "NOT BUILDING (final `mvn clean package`)", the empty "Versions replaced" block, the
  artifacts block that offers `project/` and a result ZIP for a project nothing was done to.
  **Lessons:** the implementer moved the check from analysis (my contract: "exactly like ADF") to intake
  because the journal showed Maven calls before analysis; a contract that says "like X" should be checked
  against what X really does. Each fix round of a hand-written scanner over untrusted text brought a new
  defect of the same family (a quadratic expression, then a raise on a long path, then memory): bound the
  work, confine each part and count while reading from the first version on.
- **A module that builds from folders outside itself is normalised before the migration, and the artifact
  proves it (2026-12-03, v2.1z-da; part 4 of the work on projects without a root pom).** One company layout
  failed in every way sbmig has, and in a real company run: `APP/WEB/pom.xml` holds no sources, a compiler
  execution compiles `../../DEV/src`, an antrun execution copies DEV's pages, settings and `web.xml` into the
  WAR; the recipes never read `DEV/src`, the restructure moves the module so that `../../DEV` points outside
  the project, the run ends `exit=2 build=FAIL` with `hollow-reactor`. Measured first by hand: moving every
  source of the as-is listing (v2.1z-cv) into the module's standard Maven folders and making the pom standard
  gives the same WAR, and the ORDINARY migration of that tree builds, starts and serves its pages. So a full
  migration now does that itself (`sbmig/restructure/normalize.py`, `sbmig/loop/normalize_step.py`, setting
  `normalize.mode: auto | off`): at the end of planning it moves the files the listing names, removes from the
  module's pom what read from outside, builds the original artifact once more and compares; passed = flag
  `layout-normalized`, analysis and planning are repeated once on the new tree and the run goes on as usual;
  not passed = everything is put back, flag `layout-not-normalized`, the run goes on exactly as before.
  Contract `docs/INTERFACES.md` "v2.1z-da", operators `agent-doc/18-packaging-check.md`, fixtures
  `company-outside-sources` (normalised: packaging `ok`, starts) and `company-outside-sources-undone`. Rules
  that are easy to break:
  (1) **The proof is two-way and compares content.** Nothing lost, nothing CHANGED (classes by their bytes
  too), nothing ADDED. The first version only checked "nothing lost": an old controller lying in the module's
  own `src/main/java` joined the build when the switched-off default compile came back, and the delivered
  application did not start; a backup copy of a class elsewhere in the tree was moved instead of the real
  source and the result served old code.
  (2) **Nothing is removed from a pom unless the listing accounts for what it compiled.** A project at
  `source` 1.6 compiles nothing in the as-is build on JDK 21 (tolerated), both listings hold no class, the
  proof passes, and the compile execution would be removed with the sources still outside. Every `.java`
  under a root the removal stops compiling must be the source of a class entry (files the execution's own
  `<excludes>` leave out aside); else the step is refused before anything moves, with a sentence that is true
  for the case (a compile error in the as-is log, no class from the folder at all, or a file without a class
  of its own name).
  (3) **The source of a class is the file the module's build compiled** (the roots of the effective pom, for
  a nested reactor jar the roots of that jar's module); several candidates and no decision = refused. This
  also corrected the pushed packaging check's listing, which named a stray IDE copy as a class's source.
  (4) **Only what reads from outside is removed, and only what belongs to the build as a whole is carried.**
  An antrun execution that only WRITES outside (a deploy copy) stays; a removed compile execution's own
  settings go to the plugin level (a different value there = refused), but never its `<includes>` /
  `<excludes>`: carried, the pattern travelled with the pom and the restructure's merge applied it to another
  module's sources.
  (5) **Every path a reader sees is a path of the upload or of the result** (the lines are written at the
  end of the run from the record and the final tree), nothing is cut (the section lists every removed task,
  every left file), and no line holds a path of the server.
  (6) Manifest and `META-INF/maven/**` never take part in a comparison (old archivers write a timestamp into
  `pom.properties`).
  Known limits, recorded for the user: a project whose sources do not compile on JDK 21 as uploaded is not
  normalised (most old source levels; a way would be to raise `source` / `target` in the COPY for the
  observation, which would also give the packaging check its classes); a packaged file with a build-time
  value (a filtered timestamp) keeps a project from being normalised; a write-only antrun execution breaks
  the migrated build after the restructure moved its module (the same with the code before); the framework
  ways and `STATIC/`-like folders no pom names are not covered.
  **Lessons:** a proof that passes proves only what it compares: ask of every proof "what would it say if
  the thing were absent on both sides" (no classes on either side passed twice here). Every fix round found
  its defect in what the round before had ADDED (the one-way proof, then the dropped compiler settings, then
  the accounting rule's false refusals, then the carried excludes): four rounds, each answered by comparing
  more or by doing less. The reviewer who built and STARTED each variant found what 14,000 green tests did
  not; "nothing lost" and "identical" were both wrong as first definitions of "the same artifact".
- **The Spring Boot version of a run is the one its parent chain manages, and the Spring Cloud train follows
  it (2026-12-03, v2.1z-cy).** The user: the company's top parent was raised to Spring Boot 4.2.0 ("최근 boot
  4.2.0 이 나와서 4.2.0으로 올렸거든"), and later the same night: "클라우드도 따로 부모에 버전 들어있어!
  프로퍼티스에!". sbmig already wrote no Boot version when the chain manages Boot, so the BUILD followed the
  parent; but `target.spring_boot_version` (4.1.0) was still used as a fact in four places, and nobody at the
  company would know to raise it. Now ONE function (`sbmig/build/target_boot.py`) answers "which Spring Boot
  does this run migrate to": the version a role parent's own chain manages (boot parent, then parent, then
  comp parent), otherwise the setting; computed once per run. Its answer feeds the versions the library
  recipes write, the report's "after" value, the prompts' target text (Boot, and the Framework version of
  the same chain), and the Spring Cloud train lookup. Contract `docs/INTERFACES.md` "v2.1z-cy". Rules that
  are easy to break:
  (1) **With a chain at the setting's version every output is byte-identical** (six fixtures, each review
  pass). When they differ: one plan note, one journal event `target_boot`, one WARNING at plan time; no flag,
  no verdict; nothing at intake (the remediation-only flow and framework runs make no chain read for this).
  (2) **The plan step's title names what the recipes do** ("Spring Boot 4.1"), not the answer. A chain on
  ANOTHER MAJOR than the recipes (a parent still at 3.x, or already at 5.x) is a problem of its own: a note,
  a WARNING and the first hand-over line, and the recipe versions and the Cloud lookup then keep the setting
  (following the chain there wrote `5.0.0` into a pom).
  (3) **A green build is not a running application: the Cloud train must belong to the Boot line.** With the
  parent at 4.2.0 a Boot project that uses Spring Cloud built and did not start: the upstream recipe writes
  `spring-cloud-dependencies` 2025.1.x into the project's pom and the restructure returned on "the project
  manages it". Now one pass over the final poms (`Restructurer._cloud_trains`) judges every Cloud BOM import
  a project pom holds, by that pom's own chain: the parent manages or imports Spring Cloud: the project's
  import is removed; the parent defines the version property: the import becomes `${name}`; neither: the
  table row for the run's Boot line (`knowledge/config/spring_cloud_bom.yml`; 4.2 pairs with 2026.0.0, read
  from Maven Central; a train on another line is set to the row's, also downwards: 2026.0.0 does not start
  on Boot 4.1.0; never lowered within a line).
  (4) **When the parent decides the train, no project pom under it may define a property the train is read
  through** (the known names and the names the chain's own import is written with): Maven fills the
  INHERITED `${spring-cloud.version}` of the parent's import from the child's property, so a kept project
  property silently brought the old train back. Every such definition is removed whatever references it, a
  coordinate outside Spring Cloud that used it keeps the value that was in effect in its own pom (written
  literally and named), the poms are read again, and "the parent decides" is claimed only when none is left
  (a profile is named, never edited).
  (5) A chain that only IMPORTS the Cloud BOM manages Spring Cloud (`ParentChainFacts.root_imports`): the
  2026.0.0 BOM itself only imports other BOMs, and the reader saw nothing managed.
  For the company: with a parent that imports the Cloud BOM nothing has to be configured, whatever the
  property is called; with a parent that only defines the property, its name must be one of
  `layout.bom_version_properties.spring_cloud` (the user brings the name).
  **Lessons:** every finding of the three review passes came from STARTING the result, not from the build:
  a migration tool's "target version" has more consumers than its author lists (four were in the contract,
  the Cloud train and the Framework text were found by the reviewer). And a property is not local to the pom
  that defines it: Maven interpolates a parent's expressions with the child's values, so "remove what the
  project does not need" must look at who reads the name upstream.
- **What sbmig says about a library is what it found and what it did (2026-12-03, v2.1z-db).** The Struts
  measurement of that night showed four defects that are not about Struts. Contract `docs/INTERFACES.md`
  "v2.1z-db". Rules that are easy to break:
  (1) **A pom is Jakarta evidence only by an API version that carries the `jakarta.*` packages.** The lookup
  of a library's Jakarta build trusted any `jakarta.*` API dependency, also `jakarta.servlet-api` 4.0.x (the
  Jakarta EE 8 release with `javax.servlet` classes), and the zero-LLM pre-try `sbmig-jakarta` swapped
  declarations on that. Measured on real libraries with the code before: cxf 3.5.5 "found" 3.6.13,
  hibernate-validator 6.2.0 "found" 6.2.6, jersey 2.35 "found" 2.48, primefaces 8.0 "found" 10.0.30: all
  javax jars. Now `knowledge/libraries/jakarta_api_floors.yml` gives per API artifact the first version with
  `jakarta.*` classes (`null` = no such version); every row was written from two jars opened on Maven
  Central, and the file says so. A version the lookup cannot resolve from the pom, its parents and imported
  BOMs is NO evidence, and a dotted `jakarta.<api>` artifactId that the table does not know is no evidence
  either (`org.glassfish.hk2.external:jakarta.inject` 2.6.1 holds `javax.inject`): the jar scan decides.
  A new row is never written from memory.
  (2) **A sentence about a library's version is written from the final tree** (`sbmig/report/libversion.py`,
  from the report's versions table): `kept`, `changed` (from, to, by what), `managed` (the explicit version
  was removed and the parent or a BOM decides: never "kept"), `mixed` (the outcomes differ by module:
  `VersionChange.elsewhere`), `gone`. The guide had said 「기존 버전(2.5.33)을 그대로 두었습니다」 over a pom
  that a pre-try had raised to 7.5.1, and "kept" beside a table row that said the parent decides. A BOM that
  a final pom imports counts as a declared replacement.
  (3) **"The build passed" is said only when it did**: every such sentence reads
  `result_line.report_build_ok` and has a wording for the failed case.
  (4) **No advisory text calls a version the newest from memory.** "The last release is X, none since" is
  allowed as a dated fact read from Maven Central's metadata (`docs/ADVISORIES.md`); a recommended version
  in `replacement_version` stays a recommendation, and the item shows the run's own version when the run
  verified or applied one.
  (5) The `web.xml` version in the registration line and in the generated class is the as-is file's, or
  none: never the header a recipe wrote.
  Left as it is, the user's to decide: the pre-try raises `struts2-core` to 7.x, whose package rename leaves
  20 compile errors nobody fixes automatically (no Struts 2 rule set is built); the reports now say so.
  **Lessons:** a rule that trusts a NAME (`jakarta` in a coordinate) is wrong on the day the name outlives
  its meaning; the fix is a fact per coordinate that somebody looked at, and "unknown" as an allowed answer.
  The reviewer found the same defect a third time in a coordinate the first two tables missed: after fixing
  one instance, grep what the OLD rule still matches. And a report sentence written at one step of a run
  ("kept the version") is false as soon as a later step changes the thing: write it at the end, from what
  is there.
- **The library behind a `web.xml` registration is found, and the migrated application must serve its pages
  in every container the artifact claims to run in (2026-12-03, v2.1z-dd).** A company run ended
  `attn=blocked:external_javax_api`, and the user saw the SiteMesh filter commented out as a "javax-only
  library": "엥 sitemesh 2.6.0버전 있는데!". The compile error stood at sbmig's own generated registration line
  (`cannot access javax.servlet.Filter`) and named no library, so the Jakarta lookup and the zero-LLM pre-try
  (v2.1z-e) never ran, and a note told the LLM to comment the bean out. Contract `docs/INTERFACES.md`
  "v2.1z-dd"; code `sbmig/build/class_provider.py`, `sbmig/loop/webxml_disabled.py`,
  `Restructurer.kept_top` / `_write_keep_open`; fixture `servlet-sitemesh`. Rules that are easy to break:
  (1) **The owner of a javax error is decided by evidence, not by a name.** The classes on the error line are
  looked up in the declared dependencies' jars, the bundled-jar inventory and at most ONE classpath
  resolution per run (a failure is remembered too); the owner is the class whose class file, or a
  superclass in the same jar, refers to the missing `javax` package. Skipping `com.sun.` and
  `org.springframework.` by prefix had hidden Jersey 1's servlet and the JAX-WS listener. An unreadable jar
  is skipped, never an exception (a bad CRC brought the original defect back).
  (2) **A `web.xml` registration that is not in the result is never silent, whatever the LLM wrote.** Do not
  look for a marker; compare the generator's record with the live code of the final class, per bean method
  (deleted, commented, `return null`, `setEnabled(false)`); say "could not be confirmed" when the code does
  not let sbmig decide, and never "NOT registered" about a live bean. The reason in the line is what the
  RUN knows (no Jakarta build found), not "register it again" (that brings the compile error back).
  (3) **A file a library reads by its web path stays at that path, and so does what it names.** A `WEB-INF`
  XML that is no Spring bean file is also copied to the front module's web path; a top folder under
  `WEB-INF` that such a file names keeps its JSPs where they were, and ONE function answers "does this web
  path stay" for the file plan, the view prefix, `jsp-file` servlets and error pages. Two functions gave a
  kept JSP and a rewritten `spring.mvc.view.prefix`: every controller page 404 in a green run.
  (4) **Tomcat 11 finishes the response when a forward returns** (`suspendWrappedResponseAfterForward` is
  initialised to true in `tomcat-embed-core` 11.0.x, false in 10.1 and 9: read from the jars). A filter that
  writes after the chain (SiteMesh, any hand-written decorator) then sends `200` with an empty body for
  every Spring MVC view. When `web.xml` registers a filter the result gets a generated class
  `KeepResponseOpenAfterForward` (`@ConditionalOnClass` by NAME on the Boot Tomcat type) and, as a WAR,
  `META-INF/context.xml` with the same attribute.
  (5) **Generated code must load in both containers.** The bean first stood in the shared registration
  class; its type is in `spring-boot-tomcat`, which a WAR holds only in `WEB-INF/lib-provided`, and on an
  external Tomcat the application did not start while the report said "an external Tomcat works too".
  (6) A library that `web.xml` registers and whose version the run changed is named to the owners (SiteMesh
  3.0.1 to 3.3.0 is the same major and serves other pages); "which server the result embeds" is read from
  the pom model, not from pom text (a commented-out Jetty starter switched the safeguard off).
  Not covered, recorded: the framework upgrade's own registration class (follow-up), a filter that reaches
  a result without `web.xml`, a JAX-WS listener whose library the recipe raises with scope `provided`.
  **Lessons:** four times a green build did not serve its page (500, 404, an empty body, no start on the
  other container), and each was found only by STARTING the result, twice in a container nobody had asked
  about. The first fix of each symptom broke the next thing because it was written for the case in front of
  it; a rule about paths or containers has to be stated once and asked by everyone. And when a result is
  wrong in a way no log shows (`200`, `Content-Length: 0`), read what the platform changed: one default in
  a jar explained it.
- **The project as uploaded is built with the JDK it was written for, and "it compiled" is read from the
  build's own output (2026-12-03, v2.1z-dc).** The JDK 21 compiler refuses source 6 and 7, so the two steps
  that build the project AS UPLOADED (the packaging check's listing, v2.1z-cv; the proof of the layout
  normalisation, v2.1z-da) compiled nothing for such projects: the comparison held no class and said `ok`,
  and the project was never normalised. The user: "JDK 8을 넣는건 될텐데". Now `build.asis_java_home`
  (default null; `/opt/java8`, Corretto 8, in the image and switched on in manifests 40, 80 and 81) names a
  JDK used ONLY for those two builds; every other Maven call stays on the migration's JDK. Contract
  `docs/INTERFACES.md` "v2.1z-dc", code `sbmig/build/asis_jdk.py`, `normalize_step.compile_verdict`,
  `normalize.compile_facts`. Rules that are easy to break:
  (1) **With the setting null every output is the one of before** (seven fixtures in each review pass), except
  what rule 3 corrects on purpose. The extra JDK never reaches another Maven call (checked with a recording
  `mvn` wrapper, also for a second run in the same process).
  (2) **The as-is JDK's build is taken only when it compiled, and that is read from facts, not from wording.**
  The build runs with the tolerant compiler flag, so Maven's exit code says nothing. A module with Java
  sources whose own OUTPUT FOLDER (the effective pom's, every compile execution's) holds no class file did
  not compile; a compile error anywhere in the build log (read whole, as a stream: a 500 MB log takes two
  seconds) says so too. Not taken = the copy is made again and the builds on the migration's JDK follow, a
  WARNING and one English report line name it.
  (3) **A check that compared nothing is never `ok`** (the rule of v2.1z-cv, broken since then for a build that
  compiled nothing): an empty listing is `unknown`; when the build did not compile, the classes are not
  compared and both reports say that, with both JDKs when both failed and the first error of the as-is JDK
  ("Source option 6 is no longer supported" from JDK 21 tells an owner nothing).
  (4) **Three facts are kept apart, each with a sentence of its own:** a compile error in the log; no class
  file in a module's output folder; classes that were compiled but are not in the artifacts the listing
  reads (a WAR with `packagingExcludes` and `attachClasses`). The third is a fact about packaging, never
  "did not compile", and none of them is printed as a "first error".
  (5) A requester's guide never names a setting (`build.asis_java_home` is the operator's); a failed proof
  build is told in a fixed sentence (the plugin and goal, capped), never Maven's line or a server path.
  (6) The manifests carry the setting in all three files or in none (the env pins refuse a Job otherwise).
  For the company: the Corretto mirror needs `java-1.8.0-amazon-corretto-jdk_8.514.01-1_amd64.deb` under
  `8.514.01.1/`, then rebuild the image and re-apply 40. Not built on purpose: raising `source` / `target`
  in the copy when no JDK 8 is configured.
  **Lessons:** the decision "did the original build compile" was written four times. Maven's exit code (the
  tolerant flag makes it 0); the wording of the log (a 4 MB head missed an error at line 60,057, and
  `-Werror` has other words); the classes in the artifacts (a WAR that attaches its classes, a jar inside
  an EAR and a module no aggregator lists were all told "did not compile", in the requester's guide); and
  at last the class files where the compiler writes them. Each proxy was wrong in BOTH directions before
  the fact itself was read. A partial read must never mean "no error", and a reviewer asked for the
  opposite failure of the one just fixed finds it.
- **A bundled jar with a hand-made file name is found in the repository by its name, and taken only when it
  is the same jar (2026-12-03, v2.1z-de).** The user, from company projects: jars in `WEB-INF/lib` are renamed
  by hand (a name, a dot or an underscore, a version, extra words); "그걸로 아티팩트 검색해서 가져오는 방법으로
  가면 안되나? 이거 잘못써서 못쓰는경우까진 우리가 잡아줄 필요는 없고". A jar no pom declares already got
  coordinates from its own `pom.properties`, the name table or a sha1 search (so a renamed jar with the SAME
  bytes was always found); there was no search by name. Now `sbmig/analyze/jar_coords.py` reads more file
  names and asks the repository by name as a last step. Contract `docs/INTERFACES.md` "v2.1z-de". Rules that
  are easy to break:
  (1) **A file name that has a version today keeps today's answer byte for byte.** The first new splitter cut
  dotted tails everywhere and turned `itext-2.1.7.js6.jar` into version `2.1.7`, another real version of the
  same library: a list of "version words" is never complete. The committed logic runs first and unchanged;
  the `.` boundary is tried only for a name in which it finds no version. Checked against the committed
  function on every jar name of a local Maven repository (3,658) and 44,117 generated names: 0 changed.
  (2) **A jar from the repository replaces the bundled one only when the content is the same, both ways, the
  manifest's bytes included.** Exactly one `groupId:artifactId` with that name (both spellings asked) and
  that version; then every entry equal. Class NAMES alone (the first contract) would have silently replaced
  a vendor jar the owners patched and let a look-alike be picked by its name. A manifest comparison with a
  parser and a list of "harmless" attributes was built and removed again: the JVM reads a manifest
  differently from any parser (a last line without a newline, a continuation in a value), and
  `Implementation-Version` is read by code. Not taken = exactly the behaviour of before, and when something
  was found the jar's hand-over line says why (several artifacts, no such version, content differs).
  (3) **The name table gives a dotted name coordinates only on the terms a dashed name gets them**: nothing
  but version words after the version. `log4j.1.2.17.patched.jar` got the trusted `log4j:log4j:1.2.17`
  through the table, past the content rule that had just been written.
  (4) **A project's jar NAMES are not sent to a public service unless the operator asks**
  (`intake.jar_name_lookup: auto | on | off`, default `auto`: no name search on Maven Central; until now only
  an opaque sha1 left the machine). At the company the repository is a Nexus, so nothing has to be set.
  (5) **Values from outside are checked before anything uses them**: a groupId, artifactId or version from the
  search answer, from a bundled jar's own `pom.properties` or from the sha1 answer that is not made of
  coordinate characters is not used (a `</groupId>` went into the pom, a control character raised in the pom
  writer).
  (6) **No log line, note or record holds a repository URL's user info** (`sbmig/core/urls.py`), and the
  helper cuts the user info by its text and changes nothing else: its first version re-built the URL and
  lower-cased hosts, masked queries and changed recorded sources of URLs that held no secret.
  Known limits are in the contract (a real Nexus 3 was not asked: the client filters by name and version
  again and an answer cut by the page limit counts as "several"; on Maven Central a common name is rarely
  unique; an Ant project gets no reason sentence; a hand-made dotted name can be read wrongly).
  **Lessons:** three review passes, and every one found its defect in what the pass before had ADDED (the
  name-table branch, the manifest parser, the URL re-build); the last answer was to remove code. A rule
  that decides whether to replace somebody's binary must fail towards "leave it as it is". And the PM's own
  rule "a letter directly before the dot" made `commons-lang3.3.12.0.jar` unreadable: run a rule over real
  names before writing it into a fix list.
- **A remediation-only run keeps the project as uploaded: the JDK that builds it, and what its fix loop is
  told (2026-12-03, v2.1z-df).** The user ran "취약점 조치만" on a Java 8 project: `baseline_build_failed`,
  an old Lombok's `IllegalAccessError` on JDK 21 ("Java 8버전 프로젝트다!"); the full flow had succeeded because
  the migration raises Lombok. Now such a run chooses ONE JDK at its start (`sbmig/remediations/jdk.py`: the
  JDK of `build.asis_java_home`, v2.1z-dc, when usable and wanted for the project's level, else the
  server's), stores it in the remediation's state, and every Maven call of the run uses it. Contract
  `docs/INTERFACES.md` "v2.1z-df", operators `agent-doc/18-packaging-check.md`. Rules that are easy to break:
  (1) **A baseline and its candidate are never built on different JDKs.** A resume uses the stored JDK and
  ends `not_ready` when it is gone; nothing switches silently. With the setting null and for the chained
  remediation after a migration every output is identical to the code before.
  (2) **The second attempt (the server's JDK) is made only after a build that ENDED and failed.** A timeout
  says nothing about the JDK: the slow project then failed on JDK 21 for the old Lombok and the run said
  "failed on both JDKs". Each attempt is recorded as what it was, keeps a log of its own, and every
  sentence about two attempts is made from the two kinds.
  (3) **The fix loop of this flow has a scope of its own.** It had told the model that the project is being
  migrated to JDK 21, Spring Boot 4 and Jakarta (`<release>21</release>`, "Lombok >= 1.18.30") while the
  run keeps a Java 8 project on JDK 8. The remediation-only prompt says what the run does and offers only
  what this loop's guard accepts; the full, reduced and upgrade prompts are pinned by hash and were
  compared byte for byte on real requests.
  (4) **What kind of run it is lives in the remediation's own state** (`flow`): the run's `report.json` is
  written at the END of a run, so a build pod killed during the remediation left none and the resumed run
  got the migration's prompt.
  (5) No setting name and no server path in a report, the guide, the status or a served file; a recorded
  error is masked by the server's known folders as literal prefixes (a pattern alone missed `C:/Users/…`,
  `file:` and a folder name with a space), only at a path start (a URL that contains such a folder keeps
  its path).
  Known limits are in the contract (the standalone upload, an image rollback while such a run waits, the
  run's log and journal).
  **Lessons:** the first review found the JDK of every Maven call RIGHT and eight defects in what the run
  says, records and tells the model: for a change of "which tool runs", review what is said about it as
  hard as the choice itself. "A fix loop that really fixes" was first run in the THIRD pass: two
  implementers and the reviewer had only used a fake LLM that declines; ask for the success path by name.
  The implementer was stopped by accident in the middle of a fix list: a hand-over file for a NEW agent
  ("read `git diff`, find per item what is done, half done, not started; do not trust half-written code")
  finished it without loss.
- **The JSPs under `WEB-INF` are relocated all together or not at all (2026-12-03, v2.1z-dg).** A company
  project built, started and answered 404 on every page: a servlet of the WAR reads
  `"/WEB-INF/<folder>" + path`, the restructure had moved the JSPs to `WEB-INF/jsp/<folder>`, and nobody
  rewrites such a string. Now ONE decision per front module (`Restructurer._webinf_keep`,
  `sbmig/restructure/webinf_refs.py`): as soon as there is one reason, no JSP under `WEB-INF` is relocated,
  and every consumer asks the one decision function. Contract `docs/INTERFACES.md` "v2.1z-dg", fixture
  `servlet-forward-pages`. Rules that are easy to break:
  (1) **Never keep one folder and move another.** The first version did: in a two-folder Spring MVC project
  it fixed one request and broke four that had answered 200 (a prefix `/WEB-INF/` over both folders was
  still rewritten; relative includes across a kept and a moved folder answer 500). The v2.1z-dd rule for a
  folder that a library file names had the same split and was brought under this rule.
  (2) **Evidence is taken widely, never narrowed.** Under this rule a file that is wrongly taken as evidence
  costs only the layout (the JSPs keep their place), a file that is wrongly skipped breaks pages. The PM's
  own condition "only sources the build compiles" read each module's pom, missed a `sourceDirectory` set
  in a parent pom and brought the 404 back; it was removed. Every `.java` file outside test sources
  counts, and so does a literal that ends at `WEB-INF/` (a path built at run time) and a JSP file directly
  under `WEB-INF`.
  (3) Without a reason everything moves as before: byte-identical results (compared on real Maven).
  (4) The scan is one bounded forward pass per file and reads nothing when no JSP would move.
  Known limits are in the contract (`.properties` values, Kotlin / Groovy, the same directory in two
  `webResources` entries inside a module).
  **Lessons:** a bulk move keeps references valid because everything moves together; an exception for part
  of it splits what the move kept together, so the safe exception is "do not move at all". "When the fix
  of an automatic edit needs one more condition, ask first whether the edit is needed at all" applied twice
  here, the second time against the PM's own added condition. And the PM's check of the last fix first
  showed a different layout because the reviewer's script was run without its configuration argument: run
  a reproduction exactly as its author did (read the wrapper).
- **A registration that returns without an error is not a mapping: a project servlet on `*.jsp` (2026-12-03,
  v2.1z-dh).** Measured with the same company shape: `new ServletRegistrationBean<>(servlet, "*.jsp")`
  registers nothing under `java -jar`. Spring Boot's embedded Tomcat maps `*.jsp` / `*.jspx` to its own
  `jsp` wrapper first, that wrapper is not overridable, Tomcat's `addMapping` RETURNS the conflict and maps
  nothing, and Spring Boot drops the returned set; the start log still prints `urls=[*.jsp]`. On a plain
  Tomcat the container's mapping is overridable and the application's wins. The user: fix it, the company
  runs executable WARs on the embedded Tomcat. Now, when the result registers a project servlet for
  `*.jsp` or `*.jspx`, the restructure writes `JspServletMappingForProject` into the boot module (a
  `TomcatContextCustomizer` that marks the `jsp` wrapper overridable; conditional on the Boot Tomcat class
  by NAME like `KeepResponseOpenAfterForward`; its bean method's name differs from the class's own bean
  name, else the result does not start) and one line. Contract `docs/INTERFACES.md` "v2.1z-dh", fixture
  `servlet-jsp-mapping`. **For the company: `java -jar` is the main way a result runs; a result that works
  on an external Tomcat and not under `java -jar` is a defect, not a limit.**
  **Lessons:** the defect was found only because the implementer was told to START the exact real shape and
  to report, not to fix; the reviewer then tried the remedy by hand in a copy of a result before anything
  was built into sbmig, and that trial found the bean-name trap. One project with the WHOLE real shape
  (not the parts in separate fixtures) was the run that showed the user's page answering 200; it also
  showed that two other symptoms of the real project (`/` and css) are not caused by this shape.
- **The framework upgrade flow has the two Tomcat safeguards, through one implementation, and a generated
  safeguard is judged by its bytes (2026-12-08, v2.1z-di).** The upgrade writes its registration class from
  a template of its own, so `KeepResponseOpenAfterForward` (v2.1z-dd) and `JspServletMappingForProject`
  (v2.1z-dh) never reached it: an upgraded project with a page decorator filter answered `200` with
  `Content-Length: 0`. The user after the demo: "이거 작업 시작하자!!". Now both flows call
  `sbmig/restructure/tomcat_safeguards.py`. Contract `docs/INTERFACES.md` "v2.1z-di", fixture
  `fw-upgrade-decorated`. Rules that are easy to break:
  (1) **The condition is the ordinary flow's and is not narrowed**: the registration class registers ANY
  filter from `web.xml` (whether a filter writes after the chain cannot be read from `web.xml`), so nearly
  every upgraded framework project gets the class and `context.xml`.
  (2) **"Another server" is a declared Jetty or Undertow, nothing else.** The clause "the Tomcat starter is
  excluded" was wrong in BOTH flows (the result still runs on Tomcat and the page came back empty); it was
  removed, not given one more condition. A class written for a result that is not on Tomcat is harmless
  (`@ConditionalOnClass` by name).
  (3) **A generated safeguard is not the fix loop's to change.** Both flows record a digest of each
  safeguard file when it is written; the end-of-run check of both flows says a file that is not
  byte-identical (flag `tomcat-safeguard-changed`, the "in place" sentence withdrawn); in an upgrade run the
  guard rolls back any attempt that changes one. The first version judged "live" by looking for the `@Bean`
  method and was bypassed four ways (a no-op body, the attribute set to `true`, `@Configuration` removed,
  the call commented out), each ending `exit=0` with an empty page. There is no "harmless edit" rule: do
  not teach the check Java.
  (4) `META-INF/context.xml` is written only into a web root the build packages, and a project's own file
  is never touched or recorded.
  Known limits are in the contract (a sibling module's Jetty, the application class's scan, the upgrade's
  own registration template). Measured and left to the user: the convention conversion flow reads no
  `web.xml`, so a filter of the source project silently is in no result of that flow.
  **Lessons:** "bring feature X to flow B" was written as "ONE implementation for both": cutting the shared
  code out showed two defects of the ORDINARY flow that had been pushed five days earlier (the exclusion
  clause; only one of the three files was checked at the end). The implementer found a contradiction in
  the contract on its first day (every upgrade fixture has a filter) and went on with the right reading
  after saying so: a brief should invite that. And on the developer's Mac: the lid was closed, the machine
  slept 41 times that morning and work moved only in the wake-ups; `pmset -g log` shows it, `caffeinate`
  does not prevent lid-closed sleep.
- **A framework project is upgraded by default, and the upload card asks first (2026-12-08, v2.1z-dj).** The
  user after the demo: "선택 안하고 그냥 접수하면 default 동작으로는 프레임워크 업그레이드로 돌면 되고", with a
  예 / 아니오 question under the project name and the picker only after 예. `framework.mode` defaults to
  `upgrade`; the fallback to `reduced` on a server without the upgrade way is untouched. On the page
  (`sbmig/web/static/index.html`: `#fwask`, `#fwpick`) 아니요 or no answer sends NO `framework_mode`: the
  answer is a gate for the picker, not a statement the server acts on (the server finds the framework by
  itself). Contract `docs/INTERFACES.md` "v2.1z-dj". Rules that are easy to break: answering 예 alone must
  give the server's default way (the picker always holds that way and pre-selects it); until 예 the notice
  at the top speaks conditionally (「… 프레임워크를 쓰는 프로젝트는 …」); the answer word is 「아니요」. For the
  company: switch `upgrade.enabled` / `convert.enabled` on again after the demo and drop the hand-edited
  `hidden`. **Lesson:** the page was checked by the PM in a real browser (Playwright) and by a reviewer with
  one; the node-run page tests alone had passed with the "예 sends another way than the default" defect in.
- **The remediation: the newest release when the scanner names no patched version, one lookup over every
  approved repository, and a report that counts libraries (2026-12-08, v2.1z-dk).** The user after the demo:
  "IVAS에 패치 버전 정보 없으면, nexus에서 최신 버전 적용 하도록", "적용해야 할 버전중에 제일 높은버전으로",
  "저장소에 있는데 저장소에 없다고 표시되는 버그가 있는거 같은데", "취약점 구분도 라이브버리 기준으로만 표시하자.
  보는 나도 햇갈려", and about the owners' section "필요한 버전 보다 높고 패치 버전이상. 이런게 뭘 말하는지
  모르겠어". Contract `docs/INTERFACES.md` "v2.1z-dk", operators `agent-doc/20-remediation-versions.md`.
  Rules that are easy to break:
  (1) **"Not in the repository" is said only after it was looked for.** The bug was real: the lookup took
  the version list of the FIRST repository that answered. Now `planner.RepositoryVersionSource` joins the
  lists of every APPROVED host, asks for the pom of a version a list lacks (`RepositoryLookup.probe`,
  bounded per plan), and has its own sentences for a repository that could not be read, a set without any
  approved host, and a library past the check limit. The migration's callers of `RepositoryLookup._lookup`
  are untouched.
  (2) **A version only an unapproved host lists is never a candidate**, not even to be "confirmed" by an
  approved one afterwards.
  (3) **A version chosen without a hint is a guess and is treated as one**
  (`remediation.policy.no_hint_target: same_major | latest | off`, default `same_major`, in the policy
  hash): the same flavour only (`planner._qualifier`), never a pre-release, never a property another
  artifact shares, never the reason a hinted sibling moves; risk `no_hint` and a marked row in the report.
  (4) **A guess that breaks the candidate build is put back before anything else**
  (`graph._take_back_no_hint`: after the first failed candidate build, before the fix loop, no LLM; all
  no-hint proposals of the round together; one more build; never proposed again in the run). Before this
  one breaking guess sank a round that held a 9.1 fix. Nothing that was put back is recorded as applied,
  and such a run never ends `SUCCEEDED`.
  (5) **Several findings: the highest hint; when nothing meets all, the version that meets the most, then
  the lowest**, marked `partial` with the findings it does not cover.
  (6) **One partition of the libraries** (`sbmig/remediations/libcount.py` `split`) feeds the summary, the
  ONE section a library stands in, the headings, the head sentence, the steps, the migration report's block,
  `state.counts.*_libraries` and the page's two chips. In this order: `fixed` (changed by this run AND
  nothing reported by a complete rescan), `inhouse`, `raised` (changed, still reported), `manual` (not
  changed, something left for the owners), `other`; they add up to `baseline_libraries`. A library nothing
  was changed for is never 조치 완료, also when the rescan no longer reports it.
  (7) **"Not in the repository" has three neighbours with their own sentences**: no approved host in the
  repository set, the check limit of the run reached, a newer release that is not eligible (the cause is
  named: another major, another flavour, a pre-release, a date-stamped number, a denied version).
  (8) **A reader never meets a proposal id or the same reason twice.** Ids live in the collapsed record;
  a raised library with something for the owners shows their three lines and no 「남은 까닭」 line.
  Known limits: the guesses of a round are put back together (the report says the culprit was not
  identified and tells the owners to raise them one by one); with approval switched on an approved guess
  is put back like any other; a library whose CURRENT version looks like a pre-release is never raised
  without a hint; a library counted in-house for some modules and changed for others still shows its
  applied change in the raised section; the group `other` has a summary row and no section; no real Nexus
  was asked; the union may choose a lower version than the first repository alone would have.
  **Lessons:** the user's "it is there and you say it is not" was a one-line cause (`_lookup` returns at
  the first answering repository) that three weeks of remediation reviews had not found, because every test
  repository was a single one: a fake with ONE of something cannot show a rule about several. The review's
  most valuable finding was not in the new code but in what the new feature meets (a guess inside a change
  set that fails as a whole): when a feature adds a less certain kind of change, decide what happens when
  it is wrong before shipping it. And three counts all called 조치 완료 (changed, resolved findings, clean
  libraries) had lived side by side: a word a reader counts with needs one definition and one function.
- **The remediation: a version chosen without a patched version that breaks the build goes to the fix loop
  first (2026-12-08, v2.1z-dl).** The user, hours after v2.1z-dk: "버전업 했을때 깨지는건 llm 수정 루프로 보내서
  수정하도록 하는게 좋지 않을까? 빌드 실패한 서명은 남을테니, 그것 기준으로 수정해 나가기엔 너무 방대해지나?" The
  loop existed (v2.1z-bi: at most 10 rounds and 30 minutes, existing source files only, never a pom); dk had
  put the take-back BEFORE it, which was my choice. Now `graph._run_build` runs the loop on the whole candidate
  first; fixed and confirmed = every proposal stays (`no_hint_kept_by_fix`); any other end = the loop's result
  is set aside (`fix_discarded`, folder `fixloop-before-take-back/`), the versions are taken back and built
  once, and the loop may run once more on what is left. Switch `remediation.no_hint_fix_loop` (default true;
  false = dk's order). Contract `docs/INTERFACES.md` "v2.1z-dl". Rules that are easy to break:
  (1) **A round without such a version, and any run with the switch off, are identical to dk** (stored
  state, journal events, `report.md`): prove it by running the same inputs on both codes. A new stored field
  counts: the fixer set `source_built` on every loop's result, so it is kept on the first loop's result only.
  (2) **The take-back is never skipped**: not for time, not because a loop ran; it is what keeps the hinted
  fixes of the round deliverable.
  (3) **The first loop's folder is never removed**: a second loop does not start when it cannot be moved aside.
  (4) **The report says only what happened.** Which version broke the build is unknown when the round applied
  several proposals, and the kept-version line then says so; "tried to fix the source" is said only when a
  source file was changed and built; a first loop that never started is not a discarded fix (no record, no
  count, no line).
  (5) **The first loop never takes time from what follows the take-back**: with a time limit its allowance is
  what is left after the reserve, one more candidate build and a whole loop; too little = no first loop. The
  first cut gave it everything, and a run with a tight limit ended `FAILED` where dk had delivered the fixes.
  Known: one version the loop cannot fix takes every such version of the round back, the fixable ones too.
  **Lesson:** a step put IN FRONT of an existing one is paid for by that one: ask what the old order could
  still do when the new step uses its whole allowance and fails, and run that input on both codes.
- **A conversion tells what the source `web.xml` declared and the generated project does not have
  (2026-12-08, v2.1z-dm).** A reviewer's real run had shown that a `web.xml` filter and its class are silently
  absent from the generated project while the build passes; the user asked "web.xml의 필터를 안옮겨줘도 빌드가
  돼?" and decided: "일단은 web.xml은 일단 알리기만으로 가고". So nothing is carried, registered or generated
  (do not build carrying unasked). At intake, before the tree is replaced, `sbmig/fwconvert/webxml_left.py` reads
  every `WEB-INF/web.xml` of the as-is tree with the existing reader and makes one row per declaration
  (`ConversionInfo.web_xml` / `web_xml_total`); the Korean guide gets the section 「옮기지 않은 web.xml 설정」 and
  the first conversion item of 「확인해 주세요」, the English report its twin, plus one hand-over line, the flag
  `webxml-not-carried` (not an attention code) and the journal event `convert_web_xml`. Contract
  `docs/INTERFACES.md` "v2.1z-dm", fixture `fw-convert-webxml`. Rules that are easy to break:
  (1) **No VALUE of an init-param or a context-param is stored, logged or printed**, names only (a value can be
  a secret); the parser's warnings are not stored either, they may quote the file.
  (2) **Never a verdict**, and a conversion whose `web.xml` declares nothing renders the same `report.md` as
  before.
  (3) **A row states what the source declared and that the result lacks it**; it never says an entry is
  unnecessary. The one note is a plain fact for Spring's own `DispatcherServlet` / `ContextLoaderListener`
  (full names): Spring Boot starts its own. No table of framework classes exists (they are company names).
  (4) A file that cannot be read is a row saying so, never "nothing declared".
  (5) The rows are taken BEFORE the swap: afterwards the as-is tree exists only in git history.
  Known and told to the user, not built: beans of a Spring context file other than the datasource are not in the
  generated project either, and nothing says so; elements the reader does not read (`env-entry`, `jsp-config`)
  are not rows.
- **A framework project below the supported framework version is refused (2026-12-08, v2.1z-dn).** The user:
  "우리 <이름> 프레임워크 적용이 4미만은 오류를 뱉도록 되어있지!? 우리 4미만 버전은 지원 안해줄거라!" Nothing
  refused such a project (`upgrade.min_version` gates only the upgrade's target). Now
  `framework.min_supported_version` (a company value in `config/artifacts.yml`, `"4"` in quotes; empty = no check)
  refuses it: exit 3, flags `aborted` + `framework-version-unsupported`, journal `framework_floor`. Code
  `sbmig/analyze/framework_floor.py` (rule, items, sentences), `sbmig/loop/framework_floor_step.py`; contract
  `docs/INTERFACES.md` "v2.1z-dn"; fixtures `fw-floor-refused`, `fw-floor-refused-convert`,
  `fw-floor-refused-profile`. Rules that are easy to break:
  (1) **With the setting empty every output is byte-identical**, and the number lives in the company file only.
  A version setting is text: in yml an unquoted decimal fails the load (YAML reads `4.10` as 4.1), an
  environment override of the three version keys is taken as written, a value that is not digits and dots fails
  the load (a typo must not switch the check off).
  (2) **The project is judged while the tree is still the upload**: mode `convert` at intake, before the
  conversion replaces it; every other run of the full flow at analysis, before it is marked a framework run. A
  refused run is not a framework run for the reader (no block, no scope, no notice on the page).
  (3) **The pom text may only refuse; only Maven lets a project through.** A version that a profile or the
  project's `.mvn/maven.config` can change is not read from the text, and when the text does not refuse the
  as-is effective pom is captured once (its own file, never `logs/effective-depmgmt.json`). Maven failing never
  refuses and never raises out of the check.
  (4) **Only the artifacts of `framework.artifacts` are items**: never the framework's whole group (the upgrade's
  own evidence carries the lowest version of the group), never an artifact the tree builds.
  (5) **A jar in the tree decides only for a module in which Maven knows no framework item**; a jar outside every
  module of the build is judged only when Maven knows none at all. A refusal that rests on a jar has its own
  sentence (the poms may all show a supported version).
  (6) **"Cannot tell" never refuses** and its line names what could not be read and why.
  (7) What a requester reads holds no setting name and no path of the server; the abort reason has a Korean
  pattern (`tests/report/test_abort_reasons_ko.py`).
  Known limits: a below-floor jar in a module that declares no framework itself refuses the project also when
  that module gets a supported version through another module's dependency (no dependency tree is read for
  this); no dependency tree at intake, so a framework that arrives only transitively is not found in mode
  `convert`; the text refusal can differ from Maven when something outside the tree changes the version. Asked
  of the user, not answered: the remediation-only flow is not judged; the upgrade way refuses too (the floor
  judges the version as uploaded), with a WARNING when the floor is not below `upgrade.min_version`. Not run: the
  real framework, the Job worker. **Lessons:** the first rule trusted the pom text in both directions, and every
  way round it that the reviewer found was something outside that text deciding the version (a profile, a `-D`
  of `maven.config`, a parent outside the tree, a jar no pom declares); the answer was not one more reader but
  the one-way rule: text may refuse, the build system passes. An environment value for a version went through
  YAML and `4.10` became 4.1 without a word: a version is never a number. A sentence that tells the requester
  what to do must be true for the evidence that decided ("raise the framework" was wrong for a leftover jar).
- **The conversion carries the project's own classes, libraries and context beans, and names the rest
  (2026-12-08, v2.1z-do; part 1 of the answer to the user's request).** The user: "XML빈은 LLM을 이용해서 만들건 해서
  만들어 줘야하는거 아냐? 기본 로직이 bean인데??" Measured first: the project a conversion generated held none of the
  project's own classes, none of its XML beans (only the datasource), no properties file and no library of its pom.
  Part 1, no LLM: what is not entangled with the old framework is carried as written, everything else is a row with
  its reason. Part 2 (the LLM ports the classes that use the framework, the build decides, their beans come back) is
  next. Switch `convert.carry_own` (default true; false = the result of before, byte for byte); code
  `sbmig/fwconvert/carry.py` (records, closed code lists), `owncarry.py` (framework types, classes, libraries, jars),
  `ctxcarry.py` (bean definition and properties files), facts and guard in `sbmig/loop/fixloop.py`; contract
  `docs/INTERFACES.md` "v2.1z-do", rules `docs/FW-CONVERT.md` 3.8 / 4.2; fixture `fw-convert-beans`. Rules that are
  easy to break:
  (1) **Carried means unchanged.** A class is written with its text as it is into the boot module under its own
  package, a properties file byte for byte (masking a value handed the literal `${…}` to everything that is not
  Spring's placeholder machinery). Nothing about a carried class is rewritten by the conversion.
  (2) **When unsure, leave and name.** A reference that might point at a left class is assumed; a framework type is
  any package of the framework's jars, of what the framework's poms and their PARENTS bring, and of every jar of the
  tree the jar rule calls a framework jar. A wrongly left class is a row, a wrongly carried one is a build that the
  fix loop may not repair (it may neither declare the framework nor delete a carried class).
  (3) **The result has exactly one datasource.** `application.yml` configured: the chosen definition is `replaced`.
  Not configured: a primary that is not a JNDI lookup is carried as written and connects; a JNDI lookup is never
  kept (the embedded Tomcat has no JNDI, and while it is there Spring Boot creates no datasource); every other
  datasource definition is `other-datasource` and the cascade removes what refers to it. Spring Boot builds the
  transaction manager and MyBatis only on exactly one `DataSource` bean.
  (4) **No value in anything sbmig writes about the carry** (a row, a log line, a journal event, `carry.json`, an
  error line): names only. A carried file is the project's own and keeps its values, so no sentence may say a
  value was "not carried" when a carried file holds it.
  (5) **A sentence about starting is true for the run it stands in.** "Does not start without `spring.datasource`"
  is false once an embedded database is among the carried libraries (it starts on an empty one); the two-case
  sentence is used only when libraries were carried, and a run without the carry renders as before.
  (6) **Never a verdict.** The one consequence, told to the user: a carried class that does not compile is an
  ordinary build error, so a conversion that built with the class absent can now fail; `carry_own: false` is the
  way back.
  (7) The guard (`_conversion_guard_unsafe`) is a net for mistakes: a framework artifact declared, a carried class
  or bean file gone, a bean id or alias removed from a carried file. An emptied class and a definition changed in
  place pass.
  (8) **A carried bean must not need what was left.** Beside its class, a definition is removed (and named) when
  a value in it names a framework type or a left class (the whole value is type names: a sentence that mentions
  a type is not one), and when it refers to a bean that no definition declares and that only a left class
  registered by annotation (`OwnCarry.left_beans`: the default name and the name its stereotype is given; never
  for a class without an annotation, never a name a carried class registers or the result provides itself).
  Both stop the start-up otherwise, and the build notices neither. A component-scan filter that names a
  framework annotation is left alone (a warning only). Both rules are assumptions about what a name means, so
  the group sentences say "appears to" and tell the owner when to put the definition back.
  Known limits are in the contract; the ones a company run will meet first: an own class that is itself a
  `DataSource` (a routing datasource) beside a replaced definition stops the start-up also after
  `spring.datasource` was filled (said in the `replaced` group; exact detection needs the built classes, part 2);
  a kept JNDI lookup that is not a datasource stops the embedded Tomcat; a `${…}` key of a kept definition gets the
  temporary value `__SET_ME__`, which is applied before a properties file on the server (the shared
  externalized-settings step, not changed here); a framework jar that shades third-party packages leaves the
  classes that use the real library. Start-up is not tried by the run. Not checked: a real framework project, the
  company's parents and repository, Job mode. Mine, told to the user: the boot module as the place of carried
  classes, and "JNDI never kept" (it follows "실행가능한 war … 내장톰캣을 주로 쓰게").
  **Lessons:** three review rounds on real Maven with the results STARTED found 12, then 4, then 2 real defects,
  and almost every one was a border with a step that already existed (the datasource step, the bundled-jar step,
  the externalized-settings step, Spring Boot's own auto-configuration): a carry changes what those steps see.
  The last finding was answered by a sentence, not a rule: recognising a wrapper datasource by its property name
  would have removed a working bean of the reviewer's own passing project, and the exact answer (what the class
  extends) is in the built classes. Ask of every detection rule which correct project it would break before
  asking which broken one it would catch.
  The commit was ready (suite green, three review rounds) when the measurement for part 2 converted a project
  with the WHOLE real shape (the framework's own stereotypes and injection annotation, a vendor jar, a DAO base
  class) and it did not start, twice: the review projects had each been built to probe one rule. Before a push,
  run one project that has everything at once. And the fixture `fw-convert-webxml`, written the same afternoon,
  asserted that the project's own filter class is absent: the whole suite does not run fixtures, so a new
  feature is checked against the expectations of the older ones only by the whole fixture check.
  The review of the two rules then asked for the opposite failure in ONE project (every definition that must
  survive, built and started beside the code before): it found two working beans removed, and both rules were
  narrowed, not extended.
- **The classes a conversion left for using the framework are rewritten by the LLM, and their beans come back
  (2026-12-09, v2.1z-dp; part 2 of the answer to the user's request).** After the run's last build passed, one
  step (`Orchestrator._convert_port` in `step_finish`, before the library completion and the version tidy;
  `sbmig/loop/port_step.py`) asks the LLM to rewrite each class the carry left as `uses-framework` without the
  framework (`sbmig/port/`: prompt, answer format, mask), puts the answers into the kept as-is tree
  (`<run dir>/convert/asis/`), computes the carry AGAIN with the conversion's own code (`pipeline.recarry`;
  `sbmig/fwconvert/port.py`: candidates, view, checks, plan, apply, blame), commits what became carriable (the
  rewritten classes, the classes that only waited for them, their bean definitions in the carried context
  files, helper files) as ONE commit and runs the planned final builds. Passed = kept; anything else = the tree
  of before. Switch `convert.port` (default true; off = the run of v2.1z-do), `convert.port_max_classes` (30),
  `convert.port_max_source_kb` (64). Contract `docs/INTERFACES.md` "v2.1z-dp", rules `docs/FW-CONVERT.md` 3.9,
  operators `agent-doc/21-framework-port.md`, fixture `fw-convert-port`. Rules that are easy to break:
  (1) **Only a whole passing build keeps anything.** A class is asked at most twice. A failed port build is put
  down to the step's classes only when every error names a file the step wrote (`port.blame`); else the whole
  step is rolled back (`build-unclear`), and so is a third failed build (`build-failed`). The step runs no fix
  loop, stores no script and writes no KB record or error entry.
  (2) **Never a verdict**, with one exception: a tree that cannot be put back is `unconfirmed`
  (`convert-port-unconfirmed`, `exit=2 build=FAIL`), like the library completion's.
  (3) **There is no second implementation of the carry.** What comes back is the difference between two runs
  of the conversion's own carry on the as-is tree (as uploaded, and with the rewritten sources in place), and
  the step refuses when the first of them does not equal the stored record (`view-differs`).
  (4) **An answer is checked before it is believed**: its format; its placement (a helper file declares exactly
  one top-level type, the class file exactly the top-level types of its as-is file, every path inside the
  view); no framework type and no left class any more (`port.still_uses`); and every member its bean
  definitions need is still DECLARED with its shape (`port.bean_mismatch`). A call of a name is not a
  declaration; a member may be inherited from a superclass that is a source file of the view (a helper of
  the answer, a class of the project); under a library superclass a missing member is a finding only when the
  as-is class had it within the view (what the as-is took from the framework cannot be judged); the as-is
  side is read from the files as they were before the step put any answer in. Every candidate
  keeps the public setters of its as-is file (the definition of a subclass that only waited is restored as
  it stands and may set an inherited property; no build sees that), a class that is a bean also its
  constructor parameter counts, except one whose parameter is a framework type. **The check asks only for what Spring needs**: every rule beyond that
  refused a correct answer (a setter moved to a new base class, a framework-injected setter removed).
  (5) **A source that holds a value the prompt mask hides is never sent** (`not-asked-masked`, no LLM call): a
  rewrite made without the value would lose it silently.
  (6) **The application is not started.** So every class the step brings is listed in both reports as "check
  its behaviour" with what the LLM said it assumed; an interceptor or a scheduler is rewritten but not
  registered, and named; and an applied port is never silent (a record that could not be written in full
  still leaves a hand-over line naming the commit).
  (7) **A status other than `applied` holds no commit and no row of a rewritten class**, and every class the
  step had brought in or was about to (rewritten or not) is `rolled-back`, also when the step ended before
  anything was applied: the reports say "not kept", never "put in and taken out".
  (8) **A rewritten class is shown against its original.** The `ported` rows carry `source` (the path in the
  upload) and the code-change list and view compare with the first commit's file; "new file, +80" for a class
  with one changed import told the reader nothing.
  (9) **The generated application scans its own package.** A carried class with a registering annotation under
  it IS registered: no `not-scanned` row (this corrects v2.1z-do, also with the port off), and none for a
  class that a kept bean definition defines, wherever it lies. When a kept
  definition of a carried context file defines such a class under another bean name, the class is a bean
  twice and an injection by type stops the start-up: the row `registered-twice` names it with the two ways
  out. The scan's name is known only from ONE plain string literal (or the default name): a constant, a
  concatenation or two registering annotations is "not known" and gives no row, and an `abstract`
  or `factory-bean` definition is no bean of the class. Named, not prevented: keeping XML-defined classes out of the generated
  application's scan was put to the user as the next piece of work.
  Known limits are in the contract; the ones a company run will meet first: OpenRewrite renames a `javax`
  class name inside a carried context file, the file then differs from the conversion commit's and NONE of
  its beans is restored (`not-restored`); a framework type named only inside a built string or with a unicode
  escape passes the checks; `target/` of a rolled-back step is stale when the base build could not run. Not
  checked: a real LLM (every run here replays answers), a real framework project, Job mode, the chained
  remediation after a roll-back. Mine, told to the user and not answered yet: every rewritten class is
  「동작 확인 필요」, a helper type may stand in for a public framework type, interceptors and schedulers are
  not registered, 30 classes and two asks per class, and no start check inside the run (theirs to switch on).
  **Lessons:** the reviewer who STARTED a project with the whole real shape found the one start failure, and
  its cause lay in part 1: the carry forgot the scan that the GENERATED application does by itself. When a
  step adds something that registers, scans or imports, list first what the generated side already does on
  its own. Each check on an LLM answer that a fix round made stricter refused correct answers in the next
  pass: after tightening such a check, ask the reviewer for the correct answers it now refuses. A rule that
  reads source text knows only the plain shape (one string literal); everything else is "not known", and not
  known writes no row. Every "confirm it and pin it by a test" item of a fix list found a real defect (a
  roll-back list that missed the classes which only came in, a `factory-bean` definition asked for a static
  method). The last findings were sentences, found by reading the rendered reports of runs that ended early:
  a sentence about a roll-back must be true when nothing was ever applied. A fix list sent while a reviewer
  measures makes part of its report about older code: send it, and weigh the report by the time of the
  change. A fixture change broke five tests in three other owners' files, and a README sentence was changed
  by the very mask it described: a brief that changes a fixture names every test that reads it. A rule
  "not judged when X cannot be read" must ask who decides X: my first rule let an ANSWER switch the setter
  check off by naming any library superclass, and the side a check compares against was read from a tree the
  step itself had already changed (a rewritten superclass). Judge against the as-is, and read the as-is from
  what it was. The last gap came from asking who else depends on what an answer may change: a class that is
  NOT rewritten inherits from one that is, and its bean definition comes back as it stands.
- **A chosen conversion converts a framework project that has none of the framework's files, and a project
  without a root pom (2026-12-09, v2.1z-dq).** A company sample project ended `hollow-reactor` although 「사내
  규정으로 전환」 had been picked, and the user: "모든 <이름> 프로젝트가 위 내용들을 다 가지고 있는건 아니니까. 자기들
  입맛대로 쓰는곳도 있잖아? <이름>인 경우는 일단 변환 진행이 되어야하는데", and "왜 다른 프로젝트들 돌리는데 다 root
  pom이 없다고 에러를 뱉지? … APP, DB,DEV,STATIC 구성에 APP 안에 pom.xml 루트pom도 존재하는데". Two gaps of mode
  `convert`: a tree with no service XML and no SQL file was left as uploaded (rule 1 of v2.1z-cm), and the
  names were read only from `<upload root>/pom.xml` while the conversion runs BEFORE intake generates the root
  pom, so every project in the company layout stopped `aborted:convert-unavailable`. Now: `convert.force:
  chosen | always | never` (default `chosen`: forced when the way was picked for THIS run; a server default of
  `convert` still leaves a plain project untouched), `ConvertOptions.force`, `ConvertResult.forced`, flag
  `convert-forced`; `sbmig.loop.convert.read_names` takes the top pom (`aggregator.top_poms`) when there is no
  root pom; the carry finds sources, pages, `web.xml` and context files outside the folders the poms name.
  Contract `docs/INTERFACES.md` "v2.1z-dq", rules `docs/FW-CONVERT.md`, operators
  `agent-doc/15-framework-conversion.md`, fixtures `fw-convert-outside` (forced, the company layout) and
  `fw-convert-rootless`. Rules that are easy to break:
  (1) **Nothing changes for a run that did not choose the way, and nothing for an ordinary tree.** Without
  `force` every pipeline result is byte-identical to the one before. A forced conversion needs
  `convert.carry_own` (else the result would hold the pages only): such a tree is left as uploaded, and so is a
  tree with nothing to carry; a chosen run that was left as uploaded says so FIRST in the hand-over, with the
  reason.
  (2) **Every search outside the folders the build names is a FALLBACK, switched on by what the build does not
  say.** Sources are inferred from `package` lines only when no application pom compiles sources; a web root is
  detected only when no listed root holds a copyable file; a `web.xml` outside `WEB-INF` is read only when no
  regular one declares anything AND the rules of before find no root context on their own. A tree whose build
  says where things are gets the conversion of before, whatever else lies in it.
  (3) **A found thing is exact, and a backup loses in EVERY fallback.** A detected web root is a folder PATH,
  never a name, and a `WEB-INF` inside a detected root makes no second root (the outermost decides). Among
  inferred source folders and detected web roots a folder with a backup-like name (`files.backup_words`, a
  numbered copy such as `bak2`, a date) comes after the others whatever its size; a `web.xml` outside `WEB-INF` in such a folder is not read
  when another one that DECLARES something exists (a stub beside it does not count).
  (4) **One decision, one function, on every border**: `ctxcarry.loose_web_xmls_allowed` for the carry and for
  `webxml_left.collect`; `pipeline.nothing_to_carry` for the dry run and the real run; `frontcopy.root_index`
  for the copy, `recarry` and the JSP path fix.
  (5) **The forced head of both reports says what the record shows and no more**, and it says the unwelcome
  part: the project's own controllers are carried but NOT registered when their component scan stood in the
  dispatcher's context file (not carried since v2.1z-do), so their addresses answer 404 in the result.
  (6) A forced project without a database gets no JDBC / MyBatis starter (with them and no URL it stops at
  start-up).
  Not built, the user decides: registering a forced conversion's own controllers (the dispatcher's component
  scan and its view paths). Known limits: files under `STATIC/` land by file name, `DB/` is not read, several
  unlinked top poms still need `convert.package_root`, a WAR module with even one `.java` of its own keeps the
  carry inside the declared folders, the backup rule knows names only (an old copy under an unknown name is
  not recognised, and a live folder called `old` or `temp1` comes after it). Older than this increment and found by
  its review, in every conversion: a JSP under no web root lands at the top by file name, and the generated page
  controller of that name then renders IT instead of the page under the web root (a `webapp_bak` copy answers
  at the page address).
  **Lessons:** my first contract said "find it wherever it lies", and on ordinary trees a backup folder then put
  an old `@Controller` into the result, imported a backup context and replaced a real page; each search had to
  become a fallback. When a search is widened for one layout, write down for which trees it runs and prove
  every other tree identical beside the code before. A fallback's condition is "what the code before would
  have found", not "what looks absent": my first `web.xml` condition switched the feature off for the company
  shape (a stub module file), the second let a backup replace the application's real context. Finding by NAME
  moved an ordinary project's pages (a stray `WEB-INF` under a documentation folder made `demo` a root name);
  "most files first" let an old copy of the sources win every class. And a forced result built, started and
  served its generated pages while every address of the project's own controllers answered 404: start the
  result and request the PROJECT'S addresses, not the ones the tool generated. The backup rule was written for
  the sources, and the next review pass found the same hole in the web roots, and the one after in the loose
  `web.xml` files: a guard added to one of several sibling searches belongs on all of them in the same round.
  And the guard itself was wrong in its first form ("another file exists"): a stub with nothing in it made the
  rule skip the application's only real `web.xml`. A rule that lets one file win over another must ask what
  the winner HOLDS, as the fallback condition for a regular `web.xml` already did.
- **The framework upgrade keeps the XML's transaction declaration when several transaction managers exist
  (2026-12-09, v2.1z-dt).** A side finding of the measurement of LLM rewrites of kept XML beans (measured only,
  not decided, nothing built); the user: "엣지케이스가 나왔으면 해결해야지!" Measured on Spring Boot 4.1.0 with
  started applications: Boot's `TransactionAutoConfiguration` registers its advisor under the bean name
  `<tx:annotation-driven>` uses and replaces it under classic overriding, and its interceptor asks for the one
  `TransactionManager` by type. Two managers = every `@Transactional` call fails
  (`NoUniqueBeanDefinitionException`, the application starts) or runs silently on the `primary` one. Now
  (`sbmig/fwupgrade/transactions.py` `survey` / `decide`, `pipeline._transaction_props`; rules
  `docs/FW-UPGRADE.md` 6.4, contract `docs/INTERFACES.md` "v2.1z-dt", operators
  `agent-doc/25-framework-upgrade-transactions.md`, fixture `fw-upgrade-txmanagers`): per web module the upgrade
  makes an application, two or more seen managers and a declaration = `spring.autoconfigure.exclude` with
  `boot.tx_declared_excludes` in the generated `application.properties` plus ONE item `TX_MANAGERS`; nothing
  when the one `primary` manager is the one every declaration names; the item only when there is no declaration
  or the line cannot be written. Rules that are easy to break:
  (1) **No XML edit, no `primary`, no generated class.** Switching the auto-configuration off gives the classic
  behaviour back, so a miscount of managers cannot make anything worse than before the rule.
  (2) One `spring.autoconfigure.exclude` key, shared with the "no datasource" exclusion; a key the project
  already sets is never edited.
  (3) An overlay's list is ADDED to the shipped one (`fwconvert.rules._merge`): the rule is switched off with
  `null`, not `[]`.
  (4) **The hazard needs the auto-configuration on the classpath** (`spring-boot-jdbc`: the JDBC starter, which
  the upgrade adds only when it MOVES the datasource, or JPA). With the datasources kept in the XML the upgrade
  adds `spring-jdbc` only and the declaration is in force without the line (measured; start test (vii)). The
  line is written all the same: whether the real framework's Boot line or a MyBatis / JPA starter brings
  `spring-boot-jdbc` is not known here, and excluding an absent class is accepted by Boot.
  Not built, told to the user: one manager and NO declaration makes `@Transactional` active on Boot where the
  classic application ignored it. **Lesson:** I told the user "two managers = an exception at every call" from
  a hand-built reproduction that had the JDBC starter in its pom; the project the upgrade produces for two
  datasources does not have it. Measure on what the tool produces, not on a project built for the measurement.
- **First real cluster projects, 2026-11-19 (v2.1z-ax / ay / az)** — three things the fixtures never had.
  (1) **A library uploaded without its pom** (an in-house jar in the releases repository): Maven asks every repository
  for the pom; "not found" everywhere is a warning, but ONE repository answering with an error (the Central proxy of a
  closed network gives 502 for a path it never cached) stops the build with `Failed to read artifact descriptor` /
  `Could not transfer artifact G:A:pom:V from/to …`, intermittently (Maven re-asks about a missing pom about once a
  day, and does not cache a transfer error). A pom file in the local repository ends it. `sbmig/build/pomless.py`
  (`build.pomless_stub`, default on): proof first (jar obtainable, pom obtainable nowhere: `RepositoryLookup.file_answers`),
  then a minimal pom with a marker comment in the pod's own local repository (slots have separate ones), the same
  command again; wrapped around every Maven call that resolves dependencies; a later run that builds on such a file is
  told too (`pomless_stub_used`). The user's alternative, a system-scoped jar in the project pom, was rejected: not
  packaged into the WAR, and it changes the project. (2) **A pom whose Korean text is MS949 under a UTF-8 header (or
  none)**: Maven builds it without a warning; lxml raises `OSError` (the remediation refused the project with 「읽을 수
  없는 pom」); OpenRewrite cannot parse it and the whole recipe run fails — which the run used to pass over in silence
  (`exit=0 build=ok`, nothing converted). Now: the remediation reads poms with the migration's one decoding rule
  (`pom_encoding`) and edits byte-true; before the first OpenRewrite run such a pom is made consistent
  (`sbmig/restructure/pom_charset.py`: declaration → `EUC-KR` when the bytes are strict EUC-KR, else saved as UTF-8,
  because the plugin writes replacement characters over MS949-only syllables; `layout.legacy_context.correct_pom_encoding`);
  a failed conversion sets `rewrite-failed`, is the first hand-over line, and a conversion-only (framework) run whose
  conversion failed is not a success even when its build passes (`exit=2 build=ok`). The standard library's XML parser
  refuses a multi-byte declaration on bytes: decode with `pom_encoding` first, everywhere. (3) **Page**: a run a person
  stopped is orange (`user_stop`; "너무 빨가니까 문제 투성이 에이전트 같아"), 「지난 실행」 lists three days with the line
  「최근 3일 내에 등록한 프로젝트만 보입니다.」 and 「이전 실행 보기」 for older results (`GET /api/runs?days=`).
  Lessons: (a) "the tool I wrapped tolerates X" must be measured for EVERY tool in the chain — Maven, the rewrite
  plugin, lxml and the standard parser disagreed about one pom in four different ways; (b) a step that fails and lets
  the run go on must own a flag and a first line in the report on the day it is written, not when a user finds it;
  (c) an operator command I hand out (the manual stub pom) must be checked against the deployment's layout: there are
  three local repositories, my first instructions named one. Contracts: `docs/INTERFACES.md` "v2.1z-ax", "v2.1z-ay",
  "v2.1z-az".
- **The remediation has no approval step (removed 2026-11-19, v2.1z-ba)** — the user: "우리 approval awaiting 기능 아예
  빼버리자. 이렇게 안쓸거래. 환경변수도 없애고 기능도 없애고 화면에 보여주는것도 없애버리게! … 그냥 코드도 없애버려".
  Every older note in this file that speaks of `AWAITING_APPROVAL`, `require_approval`, `always_approve`, the approval
  list or `POST …/approvals` describes something that no longer exists. Gone: the settings and
  `SBMIG_REMEDIATION__REQUIRE_APPROVAL` (ignored with a WARNING when still present, `config._warn_removed_keys`; in
  `contract.ENV_PIN_SKIP`), the state, the decisions `pending` / `approved` / `rejected`, the reasons, the service's
  and API's `approvals` / `proposals`, the page's list (neither page contains 승인; a test holds it). Kept:
  `AWAITING_CONFIRMATION` and resume ("그건 일단 내버려 두자"). Old states are read and shown as ended WITHOUT the word
  (`models.LEGACY_AWAITING_APPROVAL`, 「조치 미완료」): the feature came back to the user as a question from colleagues
  when a release began to label and to pin old approval-waiting runs in 「지난 실행」. Lessons: (1) when a list starts to
  show a state it did not show before, look at what is already stored in that state on the cluster; (2) "keep it
  listed while it waits for a person" pins a run forever when nobody will ever answer. The word 승인 elsewhere
  (approved repository hosts, libraries a person approved) is another thing and stays.
- **IVAS file components (2026-11-19, v2.1z-bc)**: the matched-files address was wrong (`filecomponent` for
  `filecomponents`) and had never met the real IVAS: the fake server of the integration tests answered an empty page to
  ANY unknown address, so a misspelt path looked like "no files". It answers 404 now; when a fake stands in for an
  outside service, an address it does not know must fail. The user's policy since then: only libraries are remediated
  and judged ("우리 백엔드로직만 라이브러리 검사하고 프론트는 검사 안하려고"); findings IVAS makes in files of the project
  are reported in a section of their own and never hold the verdict (`remediation.file_components: report`, default;
  `count` = the earlier rule). A failure in the file part of a scan is a note; the library part goes on. An id with `|`
  (the form the company calls ossId) is accepted by that path: confirmed by the user on the real IVAS; the client still
  reads it from `fileComponent.id` first (whether that can differ from `ossId` is not known). A jar lying in the project outside
  the pom is a file component too: told to the user. Also from that evening: a stopped background agent cannot be
  resumed, and an agent reused for a second task still shows the FIRST task's name to the user — the user stopped the
  IVAS work thinking it was a leftover; give a reused agent's new task a new agent when the name would mislead.
- **An upload names its project (2026-11-19, v2.1z-be)**: `POST /api/runs?…&project=<name>` is required, checked on the
  page and on the server before the body is read (`runs.PROJECT_RE` = `^[A-Za-z0-9][A-Za-z0-9_-]{0,29}$`; the user:
  "영어랑 _, - 로만 … 리눅스에서 쉘 접속 했을때 치기 귀찮아서! 공백도 비허용!"). A web run's id, and so its folder under the
  output root, is `<project>-YYYYmmdd-HHMMSS-<hex6>`; older notes in this file that say `run-…` or "a slug of the file
  name" describe older folders, which keep working. Two things the new prefix exposed: the Job name cut the TAIL of a
  long id (the unique part) and `sbmig clean`'s upload pattern knew lower-case letters only. When an identifier gets a
  new alphabet or length, grep every pattern and every truncation that reads it, in every package, before shipping.
- **A single-module Spring Boot app is split (2026-11-19, v2.1z-bf)** — the user: "parent가 spring boot로 시작하는
  프로젝트가 xxx-boot만 생성되었는데 여기 정적자원이랑 다 있거든!? … 이 케이스를 생각을 못했네!" The sentence in "Company
  constraints" above ("a single-module Boot app is wrapped into `{name}-boot`") now holds only for
  `layout.boot_single_module: wrap`; the default `split` sends such a project through the layout split of non-Boot
  projects (plan step `restructure.apply`, mode `layout`, `boot_single`; `planner.boot_single_split`,
  `Restructurer._boot_single_split`): application class + Boot configuration in `{name}-boot`, every other source in
  the source module, static folders / web root / JSPs (at their web path) / templates in the front module. Projects
  with several modules and MSA keep their directories. The module NAMES come from `layout.comp_module` /
  `front_module` (the user first wrote `xxx-comp-jar` / `xxx-front-jar` and corrected it the same day: `xxx-boot` /
  `xxx-back` / `xxx-front`, which is what the settings give). Fixtures:
  `company-boot-single` (split; its built jar is started in the check), `company-boot-wrap`. Contract and limits:
  `docs/INTERFACES.md` "v2.1z-bf".
- **Report view, report names, model names (2026-11-20, v2.1z-bg)** — the user: "보고서 미리보기 md파일 viewer로 …
  migration-report와 remediation-report로 … role에 들어가는 escalation_fixer나 build_error_fixer 이름이 나왔으면". The page
  draws reports with its own `MdView` (DOM nodes only, links only `http(s)` and files of the run, images never loaded):
  never pass report text to `innerHTML`, it comes from project files and build output. Downloads are named
  `migration-report.*` / `remediation-report.*` (`runs.DOWNLOAD_NAMES`, the remediation files route's `?download=1`);
  files in the run directory keep `report.md` / `report.json` (the web, admin, cleanup and old runs depend on them).
  The result ZIPs too since v2.1z-bt (2026-11-23, the user: "둘다 result.zip은 좀 아닌거 같아"): `<project>-migration.zip`
  and `<project>-remediation.zip` (`contract.zip_download_name`, the run id when no project was entered; `zip_name` in
  both statuses is what the page shows); the files in the run folder stay `result.zip` / `delivery/result.zip`.
  `LLMResponse.model` / `LLMUsage.model` = the name ASKED with (the role on the agent gateway); the gateway's real model
  names go to `served` (log line ` served=…` after `finish=`). `llm.pricing` is looked up by the asked name first, then
  the served names. Old rows named `unknown` / `?` / empty show as 「이름 없음」. Contract: `docs/INTERFACES.md` "v2.1z-bg".
- **Uploaded build output stays out of the remediation's file list (2026-11-20, v2.1z-bh)** — a remediation-only ZIP
  carried `<module>/target/`; the files were in `original/manifest.json`, the candidate's `mvn clean package` failed,
  and freezing the failed candidate ended the run `internal_error` (`file listed in the manifest is missing`) instead
  of `candidate_build_failed`. `intake.build_output_paths`: `target/` beside a `pom.xml` is validated but left out of
  `accepted/` and the manifest (`IntakeResult.build_output_files`, one note, one report line); `source.zip` keeps it.
  Anything `mvn clean` removes must never be a manifest path. Contract: `docs/INTERFACES.md` "v2.1z-bh".
- **Build errors are fixed in two more places (2026-11-20, v2.1z-bi)** — the user: "remediation 쪽도 버전 올라갔을때 에러가 나올 수
  있으니 llm 수정기능 붙여달라고 한다. 사내 프레임워크 … 도 llm로 빌드 수정 기능 넣어달래. javax -> jakarta만 변경하는거니까 그정도는
  해주라는데..". (A) `framework.fix_loop: true` runs the loop on framework projects (pre-tries without the company parent, stored scripts,
  LLM; `_framework_guard` as before). It was the default for a few hours; the same day the user turned it off again ("사내
  프레임워크는 … 일단 다시 disable 시키고 진행하자"), so the default is `false` = the conversion-only run of v2.1z-aw. A framework run whose final build still
  fails chains the remediation whether or not the loop ran (`remediation_after_failed_build`, `remediation_always`), and
  the migration report says the remediation followed a build that failed after the automatic fix. (B) The remediation's
  candidate build failing after versions were raised (baseline passed) runs `BuildFixLoop` on a WORK COPY of the candidate
  (`sbmig/remediations/fixer.py`, `remediation.fix_loop` default true, `fix_loop_max_iterations` 10) through the new
  `edit_guard` hook: existing manifest source files only, no `pom.xml`, nothing created or deleted, `NullKnowledgeBase`.
  Fixed → the fixed bytes are copied over the candidate, confirming build, verify, commit, `fix.patch`, report section
  「빌드 오류 수정」, page chip; not fixed → the candidate was never touched, `candidate_build_failed` with
  ` | automatic build fix: <reason>`. So the older notes' "no source change" and "the remediation-only flow calls no LLM"
  no longer hold: the fix loop is the one exception for both. Its LLM calls count in `SBMIG-RESULT llm=`, the run status
  and the admin page (v2.1z-bl). Limits: no pom edits, no loop after a failed baseline, not run on the company cluster.
  Contract: `docs/INTERFACES.md` "v2.1z-bi", amended by "v2.1z-bj" / "v2.1z-bk" (next note).
- **Rules of the remediation's fix loop (2026-11-20, v2.1z-bj/bk/bm/bn/bo/bp)** — five review rounds and two verifications the same day (the user: "아 이거
  오늘 금요일이라 안급해~ 고칠 수 있는거 꼼꼼히 고치고 가자!"), every finding reproduced first, then a page round ("보고서는
  migration, remediation 각각 따로 보여질 수 있도록!"). Rules a contributor must not break:
  - The candidate is changed by the fix loop ONLY through the graph's overlay (`graph._overlay_fix`) of the bytes kept in
    `rounds/<r>/fixloop/fixed/`. The loop itself (git, scripts, builds, a crash, a kill) runs in the work copy
    `fixloop/tree/` without any `.git` path of the upload, and changed files are found by comparing bytes, not by git.
  - After EVERY build of the candidate (`graph._package`), and again right before commit and before a failed candidate
    is frozen, the tree is synchronised with what the remediation decided: `accepted/` + the applied poms in
    `rounds/<r>/applied/` + the reported fix, compared against the stored table `rounds/<r>/expected.json`
    (`intake.sync_tree_table`: each candidate file read at most once, `accepted/` never re-read).
  - A candidate is built only with the complete-apply proof: `applied/`, then `expected.json`, then the marker
    `candidate.ready.json` carrying that file's sha256 (`_Holder.vouch_problem`). Without it the round goes back
    through `apply` (journal `candidate_rebuilt` with `why`), so a run folder an older version left is re-applied,
    never "synchronised" back to `accepted/` (which had reverted its pom edits as build changes).
  - A candidate that cannot be put back to its expected state is never committed or delivered: the sync tries every
    path (read-only folders made writable once), then `intake.SyncFailed` → `CandidateNotRestored` → FAILED
    `internal_error`, nothing of that round delivered, an earlier verified delivery kept. Never swallow a sync failure.
  - State is saved BEFORE any file is deleted (fixed bytes, patches, folders), and right after the loop returns,
    before the candidate is touched.
  - A stop never discards a fix: a stop before or during the confirming build halts STOPPED with the fix kept and a
    resume confirms again; a loop that ended `stop requested` is not a verdict (a resume may run it again); a killed
    loop's folder is kept as `fixloop-interrupted-<n>/` and its LLM usage is recorded and saved before the rename, at
    the next build or report node, exactly once.
  - Anything `mvn clean` or a build plugin can change (`target/`, a formatter, sortpom) must never reach a delivery
    unreported: never a manifest path (`intake.build_output_paths`), put back after each build, named in the report.
  - The two reports are previewed separately on the page (the remediation preview shows exactly
    `remediation/report.md`); never fold one into the other. The page also no longer shows 고급 설정 or the other run
    files ("관리자에서 로그 파일들 받을 수 있으니까 그 밖의 파일 영역은 빼달래! 고급설정 영역이 빼줘!"); the start request
    sends none of the hidden 고급 설정 values (a browser restores form values).
  - A loop that ran and did not fix is worded 「시도한 소스 수정은 결과에 넣지 않았습니다.」, never "reverted": the
    candidate was never touched; a loop that made no attempt is 「빌드 오류 자동 수정을 하지 못했습니다(<사유>).」.
  - (v2.1z-bn) Every result ZIP goes through the one delivery swap (`graph._Holder.install_delivery`: frozen to
    `delivery/.result.next.zip`, marker, verified ZIP COPIED, `os.replace`, `delivery.json`, state; `recover_delivery` on
    the next entry). Never write or delete `result.zip` anywhere else; a freeze that fails leaves the previous delivery.
  - (v2.1z-bn) A final state always gets its report: a kill during the report node is repaired on the next entry
    (`graph.write_pending_report`). (v2.1z-bo) Once the replace happened the swap is rolled FORWARD (records that cannot
    be written → `DeliveryRecordNotWritten`, the marker stays); every entry that sees a run folder again runs
    `recover_delivery` / `graph.repair_final`, and the web service repairs a final state whose owner is gone in every
    mode (`RemediationManager.repair_final`), never changing its status, reasons or message.
  - (v2.1z-bo) Nothing a node sets may be missing when a mid-node save happens (`install_delivery(after=…)` sets it
    before the swap's save), so a re-entry after a kill never does what the uninterrupted run would not — in particular
    never a second IVAS upload (`_stored_baseline` reuses a complete baseline scan of the same sha256). When you add a
    save inside a node, write down what a kill right after it does (INTERFACES "v2.1z-bo" has the table).
  - (v2.1z-bo) Unknown usage is never shown as a number: `FixResult.usage_unknown` / `tokens_unknown` → 「알 수 없음」 on
    the admin page, `…_usage_unknown` in the APIs, a sentence in the report, never priced.
  - (v2.1z-bo) The fix loop (`BuildFixLoop`, the migration's too) checks the stop request and the time budget before
    every LLM request, not only between builds (`_halt_before_ask`, journal `llm_ask_skipped`).
  - (v2.1z-bn) When the intake left build output out, the baseline scan and a no-change delivery use the scan source
    `original/scan-source.zip` (a deterministic ZIP of `accepted/`), never the upload; every check that the scanned
    bytes are the bytes held compares against it. `expected.json` rows carry the exec bit (schema 2).
  - (v2.1z-bp) A decision at a node's entry rests on a marker written for that purpose, never on the reason text of
    the last record: the verification of v2.1z-bo found `_run_build` skipping the loop by the reason `discarded: the
    stored fix is not usable`, which two different situations write; now `FixResult.ended_round`, set in the same
    save only when the fix the loop had just returned was unusable.
  Open, the user's question to the business side on Monday 2026-11-23: should an upload that carries `target/` keep
  being accepted with the folder left out, or be refused? Until then the behaviour stays.
  Not checked: the company cluster, a real LLM, real IVAS, large projects and real build times, Windows (the
  permission and read retry); a project whose build needs its own `.git` (git-commit-id: the work copy has none, so its
  loop ends not fixed); the web service's repair and Job mode; the admin page. Four real-Maven smoke passes (Maven
  3.9.10 + JDK 21, fake IVAS, scripted LLM; the third also a real migration run of `pure-java`) passed; the fourth
  and fifth reviewers signed "a delivered ZIP never contains or lacks a change the report does not account for". Still
  open after v2.1z-bp: a stored fix whose files vanish between the save and a kill runs the loop once more; `fixed/` and
  `fix.patch` can stay unreferenced after a kill between the confirm-failed save and the removal; the upload page's chip
  lacks the unknown-usage marker; a killed pod's fresh claim delays the web repair up to 600 s; a call in flight when a
  pod is killed is never counted; (closed by v2.1z-bq: the "partly unknown"
  note now reaches the admin page's project / overall / model sums, and a loop killed before its first journal line is
  a known zero). Contract and as-coded notes: `docs/INTERFACES.md` "v2.1z-bj",
  "v2.1z-bk", "v2.1z-bl", "v2.1z-bm", "v2.1z-bn", "v2.1z-bo", "v2.1z-bp", "v2.1z-bq".
- **The safe sweep (2026-11-22, v2.1z-br)**: small defects, unused code, repeated reads, what enters the image
  (`docs/INTERFACES.md` "v2.1z-br" is the list a reviewer checks it against). Two things to keep: (1) `GET /api/runs` has a
  per-row net: an unexpected error while one row is built logs one WARNING (`run list: the row of run <id> could not be
  built …`) and lists that run as unreadable, so one damaged run folder never makes the list answer 500 (the single-run
  status has no net on purpose); (2) the retry-on-`TypeError` shims around builder calls are gone:
  `sbmig/loop/callee.py::takes_keyword` decides from the callee's signature, once, whether to pass a newer keyword, so a
  `TypeError` raised inside a build is never answered by a second build. Use it for any new optional keyword.
  **Same day, v2.1z-bs:** `sbmig/web/jsonsafe.py` is the place for answers and events that carry a file's content
  (a `NaN` / `Infinity` in a run file goes out as `null`, never as a 500 or a bare `NaN`).
- **Company convention (2026-10-20): agents run on LangGraph under uvicorn.** `loop.engine: graph` (default) drives
  the phases from a LangGraph `StateGraph` (`sbmig/graph/`, nodes intake → analyze → plan → phase×N → finalize;
  `inline` is the old loop, reports are identical by test); the web UI is FastAPI (`uvicorn sbmig.web.app:app` or
  `sbmig serve`), runs migrations in-process through `stream_graph` (one worker thread per run, per-run `sbmig.log`
  by thread filter) and streams `node` / `journal` / `log` / `report` events over SSE to `sbmig/web/static/index.html`
  (one file, vanilla HTML / CSS / JS, no web font or CDN — the company network is offline; redesigned 2026-11-05 in the
  company's blue: drop zone → stage rail → 진행 기록 / 로그 tabs → two download buttons report.md / result.zip; the log
  pane keeps a ring buffer and renders ≤ 1,500 lines, the fix for the browser lag). The config files every upload runs with
  are the server's choice (`sbmig serve --config` / `SBMIG_WEB_CONFIGS`, else `artifacts.yml` / `artifacts.local-e2e.yml`;
  `GET /api/configs` → `default`); the page no longer shows 고급 설정 or the list of other run files (hidden / removed 2026-11-20; logs and other files come from the admin page). Stop takes effect between graph nodes
  only. In-process: one migration at a time, further uploads are `queued`; Job mode: `SBMIG_JOB_MAX_PARALLEL` at a time (v2.1z-ae).
- **Admin page (v2.1z-ao, 2026-11-17)**, the user: "현재까지 프로젝트 별로 사용된 토큰량 볼 수 있는 페이지가 필요한데, 하드코딩으로
  [a fixed password]으로 접속 할 수 있는 url하나 fastapi에 붙여서 해당 비밀번호로 접속해서 볼 수 있도록 하나 하자. 그리고 총 로그들
  다운로드 받을 수 있도록도 하고!" → `GET /admin` (`static/admin.html`, not linked from the main page) + `/admin/api/*`
  (`sbmig/web/admin.py`). The password contains a company name, so it is built in as a salted PBKDF2 hash
  (`admin.ADMIN_PASSWORD_PBKDF2`); **the plain password never goes into the repo** (code, tests, docs, commit text) — tests
  monkeypatch the hash with a test password; a non-empty `SBMIG_ADMIN_PASSWORD` (Secret, web pod only, a secret name, dropped
  from a `local-job` child) replaces it. Session = random token in process memory, cookie `sbmig_admin` (HttpOnly, SameSite=Strict,
  Path=/admin, 12 h; a restart logs out); 5 failures per client address in 10 min → 429. Usage is read from the run folders on
  disk at every request (report.json's `llm_usage` / `llm_usage_by_model` / `llm_cost`; a run without a report counts the
  `llm call … in=… out=…` lines of its sbmig.log), grouped by the entered project name (the uploaded file name for runs without one); a cost sum is null when any run in it is
  unpriced. Log ZIPs (`sbmig.log`, `journal.jsonl`, `control/request.json`; `remediation/remediation.log` only when nothing
  can still write it — the remediation API's own withholding rule, an active resume pod included) are built in the web pod's
  LOCAL temp dir, never on `/data`: one build at a time (409 `busy`), 2 GiB total cap (413), 1 GiB free-space floor (507), a
  single file over 512 MiB is left out and listed in `SKIPPED.txt`, a growing log is copied up to its size at the start; the
  page asks `…/logs/check` first and says why in Korean. The site token guard still applies in front. Contract:
  `docs/INTERFACES.md` "v2.1z-ao" / "v2.1z-ap".
- Cloud sessions may lack JDK / Maven (the 2026-10-18 cloud image had JDK 21 at `/usr/lib/jvm/java-21-openjdk-amd64`
  and Maven at `/opt/maven`); without JDK 8/11 run `fixtures/libs/install.sh` with `JAVA8_HOME=$JAVA21_HOME` (JDK 21
  compiles the 1.8-target lib with a warning) and skip the `-m integration` as-is builds. Commit and push to a
  `claude/...` branch; the user merges locally.
