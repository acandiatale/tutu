# sbmig — working notes for Claude (read this first)

This file is the SHORT form of the working notes; it is read on every request, so it stays small. The long form is
`docs/notes/` (one file per area of code, listed in `docs/notes/README.md`). The rule: **before touching an area, read
its notes file; before changing behaviour described by an entry, read that entry.** Every index line below starts with
the entry's bold title, and the same text is a `###` heading in the notes file, so one search finds it. Start with
`README.md`, `docs/v2/PLAN-v2.md` and `docs/INTERFACES.md` (reading order: docs/notes/working-rules.md).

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
  external Tomcat), otherwise it is an executable jar. `{name}` = the root artifactId. Spring Boot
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
  stray_pom_copies` drops an unlisted pom whose g:a duplicates another's (nested under it or beside a reactor-reachable one; never
  an aggregator whose module it duplicates)
  from every parse, the intake prunes its directory from every scan (`Workspace.ignored_dirs`), flag `stray-pom-ignored` +
  Handover line, and the structure review's invariant check restores an edit that lists such a copy.
  `duplicated in the reactor` never goes to the LLM (`reactor_duplicate`, 0 tries).
  **Bundled jars** (company run 2026-11-04, v2.1z-i): a jar in the tree that no pom declares (vendor crypto / SSO jars in
  `WEB-INF/lib`, no pom.properties) is wired, not called missing:
  `sbmig/analyze/bundled_jars.py` scans every such `*.jar` at analyze (content-based, no folder rule; `intake.bundled_jars`) →
  flag `bundled-jars`, journal `bundled_jars`, `logs/bundled-jars.json`; when a build error needs one, the zero-LLM pre-try
  `sbmig-bundled` wires it (`sbmig/restructure/system_jars.py wire_bundled_jar`): a plain dependency when its own pom.properties
  coordinates are in the repository set, else copied to `<module>/lib/<name>` and declared `system` scope at
  `${project.basedir}/lib/<name>` (placeholder coordinates, never guessed) + `includeSystemScope` on the boot module's
  spring-boot-maven-plugin; the Handover asks the owners to publish the jar to Nexus and replace the entry. A bundled jar whose g:a the target
  parent chain manages (an old spring-webmvc 4.x in WEB-INF/lib) is **superseded**: never wired, the LLM is told not to
  re-add it. **v2.1z-j:**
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
  bundled jar provides the package is rejected. Fixture `webapp-bundled-jar`.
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
→ augments used up: a fresh **new** (LLM) → BLOCKED `repeated_failure` at `script.max_llm_tries_per_case` 20 asks; every attempt is committed, scored by the rebuild (round-10 rules: improved / partial
/ no_change / regressed → reverted / inconclusive), rolled back before the case's next try unless it improved, and
credited to the stored version (`kb-v2/cases/<case_id>/fix_v<N>.py` + `case.json`: lineage, successes / failures / projects).
Then the final build again, the report (`report.language: en`: the diagnostic layout — Handover first, "Structure
review", fix attempts as `script:<case>:v<N>`; `ko`, the company setting: the requester's guide of v2.1z-as, below),
`errors.md` / `errors.jsonl` in the run dir and the KB (`errors.jsonl`, `cases.md`, `cases/<case_id>/`). `SBMIG-RESULT … review=<verdict>` is the line operators retype.

## Status and known follow-ups
The status of 2026-10-27 (v2 steps 0 to 5) and the follow-ups the user decides are in
docs/notes/status-and-follow-ups.md.

## How to work here
### Rules that apply to every task: read docs/notes/working-rules.md first
- **Reading order and document rules**: docs state what the deployed code does now, undated (`docs/notes/` excepted); `agent-doc/` ≤ 350 lines / 30 KB per file; record operator-visible changes in `docs/PLAN.md` / `docs/INTERFACES.md`
- **Working mode the user asked for**: Claude is PM: contracts first, parallel subagents on disjoint directories, subagents never commit; per round a `docs/PLAN.md` Status table, INTERFACES on contract changes, a fixture per new scenario
- Setup: `uv venv && source .venv/bin/activate && uv pip install -e ".[dev]"`.
- **Fast check (Python only)**: `python -m pytest` runs in parallel (xdist); never pass `-o addopts=""`; never a repo-wide `ruff --fix`
- **The whole-code review (2026-11-18, v2.1z-av).**: when a feature spans parts, check both ends of each border, and render what the reader sees
- **Disk walls for test runs (2026-11-17)**: scratch tests live under `out/scratch/<topic>/`; anything else runs through `scripts/bounded.py`; read what a stopped run wrote before a restart
- **Korean handover comments (2026-10-28, the business team's request; rewritten 2026-11-12 after the same team said the Korean "너무 ai티 난다"; tightened 2026-11-25 after reviewers called the comments 지저분하다; polished 2026-11-27, the user: "보자마자 알기 쉽게 … 파일 최상단에 붙이는 주석은 그냥 어떤 일을 하는지만 간략하게")**: Korean first in every `sbmig/` docstring, module header ≤ 2 Korean lines, no dash, arrow, bold, version tag or date in Korean lines
- e2e needs **JDK 21** (`JAVA21_HOME`), Maven and network to Maven Central: `scripts/e2e.sh` → `out/e2e/summary.md`
  (`--only boot2,msa` for a subset; the reuse scenario needs pure-java before java6-legacy — `kb.after` in
  `expected.json`); KB demo `scripts/demo-kb/run.sh`; fleet `scripts/fleet-demo.sh`.
  Integration tests: `python -m pytest -q -m integration`.
- Offline LLM: `llm.provider: fake` + `llm.base_url: replay:<dir>` replays `<dir>/llm-NNN.json` (`match: "case:
  <case_id>"`, `replay_role: fix | structure_review`); the fixtures' `sbmig.e2e.yml` do this.
- Logs: every `sbmig run` writes `<run dir>/sbmig.log` (DEBUG), fleets `fleet/sbmig.log`, any command takes
  `--log-file`; LLM request/response records go to `llm.record_dir`. The user shares these files to report problems;
  on the company's Windows PC ask for specific lines (`SBMIG-RESULT`, `preflight: FAIL`, `cause=`).
- `coding/` is a standalone coding agent over the same gateway contract (`coding/README.md`), not part of `sbmig`.
- Cloud sessions may lack JDK / Maven; without JDK 8/11 run `fixtures/libs/install.sh` with `JAVA8_HOME=$JAVA21_HOME` and skip the `-m integration` as-is builds. Commit and push to a
  `claude/...` branch; the user merges locally.

### Deploy and image (`deploy/**`, `sbmig/web/k8s.py`, `sbmig/web/worker.py`, `sbmig/web/contract.py`, `sbmig/web/runs.py`): read docs/notes/deploy.md first
- **Image pulls (2026-11-18).**: one tag is pushed every time: `imagePullPolicy: Always`, restart the web pod after a push; a change that "does not arrive": ask which image the BUILD pod runs
- **Containers / Kubernetes (2026-11-04)**: 81 is read from the image and needs one `configMapKeyRef` per `sbmig-env` key; never leave an override empty; follow the restart rule per manifest
- **Two images, and PostgreSQL inside the web pod (2026-12-16, v2.1z-ej)**: both images from one checkout, same `ENV` names; the database is a container of the web pod, loopback only; never add a pod or raise a CPU request unasked

### Web UI and admin page (`sbmig/web/**`, `sbmig/web/static/**`, `sbmig/graph/**`): read docs/notes/web-ui.md first
- **Run flows and the page (v2.1z-aj, 2026-11-12)**: flow `remediation` edits nothing at intake and calls no LLM / KB; a new intake `_abort` reason needs a Korean pattern
- **An upload names its project (2026-11-19, v2.1z-be)**: an upload must name its project (`runs.PROJECT_RE`); a new id alphabet or length: grep every pattern and truncation that reads it
- **The safe sweep (2026-11-22, v2.1z-br)**: `GET /api/runs` keeps its per-row net; a new optional keyword goes through `callee.takes_keyword`, never a retry on `TypeError`
- **Company convention (2026-10-20): agents run on LangGraph under uvicorn.**: the page is one offline file (no CDN, no web font); stop works only between graph nodes
- **Admin page (v2.1z-ao, 2026-11-17)**: the plain admin password never enters the repo (hash only); log ZIPs are built in local temp with caps, never on `/data`
- **Company SSO sign-on, and the signed-on person's fields in the log (2026-12-09 v2.1z-ds, 2026-12-10 v2.1z-du)**: every SSO value is a setting (none in code, tests, docs); the session value is never written; `sso user:` shows answer items by number
- **A stopped run says why once, first, and in Korean (2026-12-15, v2.1z-ed)**: the rail line shows the server's Korean reason; a step that did not run is never drawn done; a stop reason is item 1 of 「확인해 주세요」
- **A signed-on person sees only the runs they registered (2026-12-16, v2.1z-ei)**: one path guard refuses every run address but the registrant's; registry down = 503, never the whole list; for a new route ask whose runs it shows
- **A chat-style page at `/temp` beside the current page (2026-12-23, v2.1z-fe).**: its status wording copies `index.html`'s (change both); poms parsed in the web pod are bounded; the name goes only to that person

### Reports (`sbmig/report/**`): read docs/notes/reports.md first
- **The Korean report.md is a guide for the requester (2026-11-18, v2.1z-as).**: a new report section goes into BOTH renderers; the `en` layout stays byte for byte; Korean for a reader is written as a colleague would
- **The code-change view (2026-11-18, v2.1z-au).**: each final file is compared with its ORIGIN (no git rename detection); the web pod runs no git
- **`build=` of `SBMIG-RESULT` says what the final build did (2026-12-01, v2.1z-cp).**: `result_line.report_build_ok` is the one rule for `build=`; never read `not report.success` as "the build failed"
- **Report view, report names, model names (2026-11-20, v2.1z-bg)**: never pass report text to `innerHTML` (`MdView`); run-folder files keep `report.md` / `result.zip`, only downloads are renamed

### Maven, OpenRewrite and the LLM client (`sbmig/build/**`, `sbmig/rewrite/**`, `sbmig/fix/**`, `knowledge/rewrite/**`): read docs/notes/build-and-llm.md first
- **A project's own Maven settings are ignored (2026-11-18).**: every Maven call passes `-gs` and an empty `MAVEN_BASEDIR`; the project's `.mvn/` is never edited and ships byte for byte; run the tool before designing around it
- **An LLM answer cannot write under `.mvn/`, and it is told why (2026-12-22, v2.1z-ep).**: what the build ignores, an LLM answer may not edit, and the prompt says so
- **Real-LLM runs**: one plain `requests.post`, URL / key / model from `.env`, keys never in yml; a gateway session continues only on the same model
- **An as-is version of the company parent that the repository does not have (v2.1z-ag, company run 2026-11-11)**: an as-is company parent at a version the repository lacks is aligned, not aborted; the configured version missing still aborts
- **Maven's HTTP repository blocker and the company settings.xml (v2.1z-ah; the settings shape corrected 2026-11-12 from the user's reading of the file)**: `maven-default-http-blocker` in a message is no evidence of blocking; sbmig never edits settings; a real `Blocked mirror` aborts with no LLM call
- **The recipe run survives a project that does not build on JDK 21 as uploaded (2026-12-01, v2.1z-cr).**: ladder properties belong to the recipe run only; the shared local repository is never written
- **The project as uploaded is built with the JDK it was written for, and "it compiled" is read from the build's own output (2026-12-03, v2.1z-dc).**: `build.asis_java_home` serves only the two as-is builds; "it compiled" = class files in output folders; an empty comparison is `unknown`, never `ok`
- **First real cluster projects, 2026-11-19 (v2.1z-ax / ay / az)**: a step that fails and lets the run go on owns a flag and a first report line; decode a pom with `pom_encoding` before any XML parser

### Intake refusals and bundled jars (`sbmig/analyze/struts1.py`, `sbmig/analyze/jar_coords.py`, `sbmig/core/urls.py`): read docs/notes/intake-checks.md first
- **A Struts 1 project is refused at intake (2026-12-03, v2.1z-cz).**: the check runs before any Maven call; evidence is content, not names; scanners stay linear and confined; order ADF, build tool, Struts 1
- **A bundled jar with a hand-made file name is found in the repository by its name, and taken only when it is the same jar (2026-12-03, v2.1z-de).**: a repository jar replaces a bundled one only when every entry is equal; no jar name goes to a public service; a jar file goes only after a rebuild holds its library
- **A project whose web.xml runs Struts 1 is refused also without Struts code of its own (2026-12-15, v2.1z-ee).**: a registration or mappings alone stay traces; "cannot tell" is never traces; each why-sentence fits both ways

### Libraries, versions and the Boot target (`sbmig/loop/completion.py`, `sbmig/restructure/version_tidy.py`, `sbmig/build/target_boot.py`, `sbmig/report/libversion.py`, `knowledge/libraries/**`): read docs/notes/libraries-and-versions.md first
- **After the build passes, versions the parent chain manages are not written (2026-12-01, v2.1z-cq).**: the build decides every removal; an unconfirmable edit is not made; rows are measured after the build; poms not put back = `unconfirmed`
- **An end-of-life library is finished, not only listed (2026-12-02, v2.1z-cs).**: no composite removes a `<version>` or touches shared management / properties; a management entry goes only on a COMPLETE tree; framework runs plan none of it
- **A full migration replaces the javax-era JSTL in place, and the restructure's hand-over lines read in Korean (2026-12-02 night, v2.1z-cx).**: replace javax JSTL only in the pom that declares it; a new English hand-over line needs its Korean pattern; no sound-dependent particle after a value
- **The Spring Boot version of a run is the one its parent chain manages, and the Spring Cloud train follows it (2026-12-03, v2.1z-cy).**: one function answers the Boot target, same version = byte-identical output; no project property may shadow the parent's train
- **What sbmig says about a library is what it found and what it did (2026-12-03, v2.1z-db).**: Jakarta evidence only from `jakarta_api_floors.yml` rows read from jars; library sentences come from the final tree; never call a version newest from memory
- **A library notice says which case the project is in, read from its files (2026-12-15, v2.1z-eg).**: say the case read, or that it cannot be told; prove a claim about another product from its jar
- **A library uploaded under many group ids finds its Jakarta build (2026-12-23, v2.1z-fd).**: order candidates by evidence before any cut; the table is read only through `match_library`
- **A javax library behind a generated registration is recognised by its class, not by the compiler's words (2026-12-23, v2.1z-ff).**: a trigger never reads message text alone; what the LLM is told to write must be true of that run

### Restructure, layouts and packaging (`sbmig/restructure/**`, `sbmig/analyze/packaged.py`, `sbmig/analyze/aggregator.py`, `sbmig/loop/normalize_step.py`, `sbmig/build/class_provider.py`): read docs/notes/restructure.md first
- **The restructure deletes only what it accounts for, and what it keeps is outside the migrated build (2026-12-02, v2.1z-ct; part 1 of the work on projects without a root pom).**: a file leaves its place only with a recorded reason; kept files are outside the build; new readers use the workspace finders
- **What the as-is build packaged is in what the result packages: a check (2026-12-02, v2.1z-cv; part 2 of the work on projects without a root pom).**: never a verdict; "missing" only for an entry really compared, else `unknown`; the project is never built or edited for it
- **What the war plugin copied into the classes is still copied, and a declared context is imported only when the result is known to have it (2026-12-02, v2.1z-cw; part 3 of the work on projects without a root pom).**: translate webResources literally, never write `<build><resources>`; import a context only when the result has it
- **A module that builds from folders outside itself is normalised before the migration, and the artifact proves it (2026-12-03, v2.1z-da; part 4 of the work on projects without a root pom).**: the proof is two-way and compares content; nothing leaves a pom unless the listing accounts for it; a few non-class differences stay, named; else the run stops
- **The library behind a `web.xml` registration is found, and the migrated application must serve its pages in every container the artifact claims to run in (2026-12-03, v2.1z-dd).**: a javax error's owner is found by class evidence, not a name; a missing `web.xml` registration is never silent; generated code must load in both containers
- **The JSPs under `WEB-INF` are relocated all together or not at all (2026-12-03, v2.1z-dg).**: never keep one `WEB-INF` folder and move another; evidence is taken widely, never narrowed; no reason = everything moves as before
- **A registration that returns without an error is not a mapping: a project servlet on `*.jsp` (2026-12-03, v2.1z-dh).**: `java -jar` is the main way a result runs: working only on an external Tomcat is a defect; the bean method's name differs from the class's bean name
- **A single-module Spring Boot app is split (2026-11-19, v2.1z-bf)**: `layout.boot_single_module: split` (default) splits it like other apps; module names come from the settings
- **A top pom whose folder holds only its pom is left out of a rootless tree, and named (2026-12-15, v2.1z-ef).**: only where the tree is refused today; doubt = not pom-only; the file is never touched
- **Modules a tree without a root pom lists only inside profiles are built: the profile lists are set aside for the run (2026-12-21, v2.1z-em).**: never predict which profiles are on; all or nothing; a run leaves the root with the lists out, or no root with the lists back
- **A pom Maven never reads does not matter, and an aggregator is no copy of its module (2026-12-22, v2.1z-eo).**: what reaches a pom decides; a rule hiding a folder asks what else is in it

### Framework projects: detection, reduced scope, floor (`sbmig/analyze/framework.py`, `sbmig/analyze/framework_floor.py`, `sbmig/loop/framework_floor_step.py`): read docs/notes/framework-projects.md first
- **Framework projects (v2.1z-ak, 2026-11-15)**: the framework's real name and coordinates never enter the repo; a reduced run never touches a framework artifact's version or the parent
- **Framework projects, changed 2026-11-19 (v2.1z-aw)**: `framework.fix_loop` defaults to false (conversion + one build); the framework is named wherever a person meets the run
- **A framework run whose conversion is done reads as done (2026-11-26, v2.1z-ck)**: `conversion_complete` is the one rule for the "done" label; `success`, exit code and `build=` do not change
- **A framework project below the supported framework version is refused (2026-12-08, v2.1z-dn).**: empty setting = byte-identical; a version is text, never a number; pom text may only refuse, only Maven lets a project through; "cannot tell" never refuses
- **A framework run never tells a requester to remove what the framework runs on (2026-12-14, v2.1z-eb).**: a general library notice is checked against what the framework ships before a framework run shows it; it never says to remove what the framework needs

### Framework upgrade (`sbmig/fwupgrade/**`, `sbmig/loop/upgrade.py`, `sbmig/restructure/tomcat_safeguards.py`): read docs/notes/fw-upgrade.md first
- **Framework projects get a third way: the framework upgraded in place (2026-11-29, v2.1z-cn).**: the upgrade runs after the recipes; an edit that is not needed is not made; addresses are named, not solved; read `docs/FW-UPGRADE.md` 5.1 before touching the merge
- **A generated root pom is not delivered when the run keeps the project's structure (2026-11-30, v2.1z-co).**: a generated root pom goes only at the end of the last phase step; nothing may start Maven at the root after it
- **The framework upgrade flow has the two Tomcat safeguards, through one implementation, and a generated safeguard is judged by its bytes (2026-12-08, v2.1z-di).**: one safeguard implementation for both flows; "another server" = a declared Jetty or Undertow only; a changed safeguard is flagged
- **A framework project is upgraded by default, and the upload card asks first (2026-12-08, v2.1z-dj).**: answering 예 alone gives the server's default way; 아니요 or no answer sends no `framework_mode`
- **The framework upgrade keeps the XML's transaction declaration when several transaction managers exist (2026-12-09, v2.1z-dt).**: no XML edit, no `primary`, no generated class, only `spring.autoconfigure.exclude`; an overlay list is switched off with `null`, not `[]`
- **The wall between the upgrade's parts asks the parts where an imported file is (2026-12-14, v2.1z-dz).**: the wall takes a fact from the result record, never from a folder rule; try every upgrade feature on a pom that sets `sourceDirectory`
- **A step after the upgrade reads the layout from the pom or the upgrade's record (2026-12-14, v2.1z-ea).**: no default folder name decides where files are
- **A framework `<classifier>` stays only when the new version has that jar (2026-12-22, v2.1z-eo).**: Maven manages by g:a:type:classifier; absent = every repository answered
- **A framework declared under another group id moves to the framework's own (2026-12-22, v2.1z-ep).**: lookup key and pom text move together

### Framework conversion (`sbmig/fwconvert/**`, `sbmig/port/**`, `sbmig/loop/port_step.py`, `knowledge/fwconvert/**`): read docs/notes/fw-convert.md first
- **Framework projects get a second way: conversion into a generated Spring Boot project (started 2026-11-27, v2.1z-cl: the converters; wired into a run by v2.1z-cm, next bullet).**: names stay out (`{Fw}` / `{fw}`); no version from the guide; project files are untrusted; check a generator by running its output
- **The conversion is part of a run (2026-11-27, v2.1z-cm; the bullet above describes the converters).**: `has_convertible` decides by content before the tree is touched; no source credential is written; the swap deletes nothing before the conversion commit
- **A conversion tells what the source `web.xml` declared and the generated project does not have (2026-12-08, v2.1z-dm).**: `web.xml` declarations are told, never carried; no init-param or context-param VALUE is stored
- **The conversion carries the project's own classes, libraries and context beans, and names the rest (2026-12-08, v2.1z-do; part 1 of the answer to the user's request).**: carried means unchanged; when unsure, leave and name; exactly one datasource; no value in what sbmig writes about the carry
- **The classes a conversion left for using the framework are rewritten by the LLM, and their beans come back (2026-12-09, v2.1z-dp; part 2 of the answer to the user's request).**: only a whole passing build keeps a port; an answer is checked before it is believed; a masked source is never sent
- **A chosen conversion converts a framework project that has none of the framework's files, and a project without a root pom (2026-12-09, v2.1z-dq).**: nothing changes for a run that did not choose the way; every search outside the build's folders is a fallback
- **The port shows the LLM what the framework members a class uses hold and do (2026-12-11, v2.1z-dw).**: a wrong fact shown is worse than "not shown"; jars and source are hostile input
- **The conversion carries the classpath files nothing names, or names them with a reason (2026-12-14, v2.1z-ec).**: no classpath file is silent; carrying "the rest" takes what other parts took from those parts; no private file becomes served

### XML beans as Java configuration (`sbmig/beanjava/**`, `sbmig/loop/beanjava_step.py`, `sbmig/report/beanjava.py`): read docs/notes/bean-java.md first
- **XML bean definitions are rewritten as Java configuration by the LLM (2026-12-10, v2.1z-dv).**: only a whole passing build keeps it and the application is not started; a bean an earlier step said it kept in XML is pinned; a prompt sentence is behaviour: measure a change with a real model

### Remediation: flow, IVAS, report (`sbmig/remediations/**`, `/api/remediations`): read docs/notes/remediation.md first
- **Vulnerability remediation (2026-11-11, `sbmig/remediations/`, `/api/remediations`)**: only Maven version text changes, plus one `managed_override` entry; an uncertain upload is never re-sent; an incomplete scan is never "0 findings"
- **Remediation, first real-Maven runs (2026-11-11, ~15 chained runs on fixtures with a fake IVAS server)**: unusable `build.extra_args` are a readiness problem, never dropped
- **Remediation, first run against the real IVAS (company PC, Windows, 2026-11-12)**: a proposal governs only its modules; a new write path needs the Windows fsync fixture
- **Remediation: in-house artifacts and the Korean report (user, 2026-11-12: "규격을 받아왔어")**: in-house libraries are residuals, never proposals; a new English sentence needs its `i18n.py` rule and sample test
- **Remediation: where a library comes from (v2.1z-am, 2026-11-17, after the user read a real report from the cluster)**: IVAS and Maven versions match ignoring case; items split by module; a classifier dependency's override keeps its `<type>` / `<classifier>`
- **The remediation has no approval step (removed 2026-11-19, v2.1z-ba)**: notes naming an approval step are stale; `AWAITING_CONFIRMATION` and resume stay
- **IVAS file components (2026-11-19, v2.1z-bc)**: a fake of an outside service fails on an unknown address; file components never hold the verdict
- **Uploaded build output stays out of the remediation's file list (2026-11-20, v2.1z-bh)**: anything `mvn clean` removes is never a manifest path
- **An IVAS summary category sbmig does not read is reported (2026-12-21, v2.1z-en)**: a completeness check covers only what the verdict reads

### Remediation: fix loop, versions, JDK (`sbmig/remediations/graph.py`, `sbmig/remediations/fixer.py`, `sbmig/remediations/planner.py`, `sbmig/remediations/jdk.py`, `sbmig/remediations/libcount.py`): read docs/notes/remediation-fix-and-versions.md first
- **A remediation-only run keeps the project as uploaded: the JDK that builds it, and what its fix loop is told (2026-12-03, v2.1z-df).**: a baseline and its candidate never build on different JDKs; the second JDK only after a build that ended and failed; the flow is kept in the state
- **The remediation: the newest release when the scanner names no patched version, one lookup over every approved repository, and a report that counts libraries (2026-12-08, v2.1z-dk).**: "not in the repository" only after every approved host was asked; a no-hint version is a guess
- **The remediation: a version chosen without a patched version that breaks the build goes to the fix loop first (2026-12-08, v2.1z-dl).**: with no no-hint version or the switch off, everything equals v2.1z-dk; the take-back is never skipped
- **Build errors are fixed in two more places (2026-11-20, v2.1z-bi)**: the fix loop edits existing manifest sources only (no pom, nothing created or deleted), in a work copy
- **Rules of the remediation's fix loop (2026-11-20, v2.1z-bj/bk/bm/bn/bo/bp)**: the candidate changes only through the overlay; an unrestorable candidate is never committed; state is saved before any delete; `result.zip` only via `install_delivery`
- **The remediation on a tree without a top pom, and a raise that strands another artifact (2026-12-16, v2.1z-el).**: targets as the migration's; overrides go in the build target's top pom; only a build failure naming the artifact puts a raise back, only a rebuild that stops naming it keeps it back

## Keeping this file short
A new increment's note goes into its topic file under `docs/notes/` (under `### <bold title>`, a new file only for a
new area, listed in `docs/notes/README.md`); this file gets at most ONE index line for it, in the subsection of that
file. The size limit (40,000 bytes) and the index are checked by
`tests/docs/test_claude_notes.py`; when the limit is reached, shorten older index lines, never raise the limit.
A brief for an implementer names the notes file of the area it touches.
