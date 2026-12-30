# sbmig Architecture

Goal: take an as-is Maven project, as a zip or a directory, and produce a JDK 21 + Spring Boot 4.1.0 project in the
company layout that **builds** (`mvn clean package` → BUILD SUCCESS). OpenRewrite runs the mechanical migration once; every
build error that remains is fixed by an LLM-written Python fix script that the knowledge base stores per error case and reuses
on later projects. A run never ends without a final build and a report that lists what is still broken. Runtime behaviour and
tests are out of scope (every build runs with `-Dmaven.test.skip=true`).

Contracts (models, config keys, journal events) live in `docs/INTERFACES.md`; the Korean pack `agent-doc/` describes the same
code node by node (`agent-doc/02-flow-and-nodes.md`, `agent-doc/04-cases-scripts-kb.md`, `agent-doc/06-company-rules-restructure.md`).

## 1. Pipeline

```
intake ─► analyze ─► plan ─► transform ─► restructure ─► structure review ─► verify (+ script fix loop) ─► finalize ─► remediation
```

| Node | What runs | Stops the run when |
|---|---|---|
| intake | copy the input into `out/<run id>/project/`, `git init`, commit `sbmig: as-is snapshot`; preflight (Maven runs, `mvn -v` reports Java `build.require_java_major`, company parents set); build-tool check (an Ant project is refused with `intake.ant_message` "Maven 변환 후 신청 부탁드립니다."; with `intake.ant_to_maven: true` a pom.xml is synthesized by `sbmig/analyze/ant.py` instead); stray pom copies ignored, a root aggregator generated for a tree without a root pom, duplicate reactor listings removed, deploy transport extensions removed, the project's `.mvn/` folder noted (`project-mvn-ignored`, one Handover line, journal `project_mvn`, also in the remediation flow: every Maven call gets an empty `MAVEN_BASEDIR`, so Maven reads none of it; the `-D` / `-P` of its `maven.config` and `-Dmaven.multiModuleProjectDirectory=<root>` go on the command line; the folder is left as it is; `build.ignore_project_mvn: false` restores Maven's own reading and the settings note `project-maven-settings-ignored`, where `-s` + `-gs` keep a project's settings out); as-is effective dependencyManagement captured to `logs/effective-depmgmt.json` | an uploaded ZIP over the unpacking limits (`intake.max_unpacked_mb` / `max_entry_mb` / `max_compression_ratio`: nothing unpacked, `run aborted: ZIP refused: …`, before preflight), `mvn-not-found`, `jdk-not-21`, `unsupported-build-tool:<tool>` (Gradle, no build file, Ant), `ear-without-modules` (exit 3) |
| analyze | pom graph (`sbmig/analyze/pom_parser.py`, no Maven) + regex source scan → `ProjectProfile` (case type, versions, libraries, MSA services, bundled jars, externalized settings, warnings); EOL advisories matched (guide only) | Oracle ADF with two or more evidence families (`intake.adf_policy: stop`), no root pom (exit 3); a hollow reactor (judged with the build directories a module inherits from its parents inside the project) goes on but is never a success; a framework check that could read neither the parent pom nor the dependency tree flags `framework-unchecked` and goes on in full scope |
| plan | rules only (`sbmig/plan/planner.py`) → ordered `PlanStep`s: `transform.rewrite`, `restructure.apply` / `restructure.boot_pom` / `restructure.pom_only` / `restructure.msa_pom`, `restructure.review`, `verify.build` (MSA: per service); a framework project (scope `jdk-jakarta`, `agent-doc/13-framework-projects.md`) gets `transform.rewrite`, `transform.jsp_jakarta` and `verify.build` only | – |
| transform | first the poms whose bytes do not match their XML declaration are made consistent (`layout.legacy_context.correct_pom_encoding`, `sbmig/restructure/pom_charset.py`: strict EUC-KR bytes → declaration `EUC-KR`, else saved as UTF-8; commit `transform: pom encodings corrected`, journal `pom_encodings`, flag `pom-encoding-corrected`; OpenRewrite cannot parse such a pom), then one OpenRewrite run of every planned recipe on the as-is classpath, no build (`sbmig/rewrite/runner.py`) | never (the build shows what is left); a failed recipe run is said: flag `rewrite-failed` (first attention code), journal `rewrite_failed`, the first hand-over line (`sbmig/rewrite/failure.py`) |
| restructure | the company layout and every pom cleanup, no LLM (§8) | never; a failed step resets the tree to the commit before it (journal `restructure_reset`), flags `restructure-failed` and the run is not a success |
| structure review | one LLM call checks the restructured poms against the company rules; critical findings are fixed by edits, warnings go to the report (`sbmig/review/reviewer.py`). An unreadable answer (only a fragment of the JSON decodes, or cut at the token limit) gets the one retry with a request for a shorter answer; two unreadable answers = verdict `failed` | never |
| verify | `mvn clean package -Dmaven.test.skip=true`; on failure the script fix loop (§3), then the final build again (MSA: `report.final_build` is the first failing final build). A framework project builds once and fixes nothing (no pre-try, stored script or LLM call; its errors are reported) with the default `framework.fix_loop: false`; with `true` it gets the same loop with its version facts from its own parent chain and the framework guard | a stop request (§7.7) |
| finalize | success verdict, advisories verified on the final tree, Handover, error list, KB records, code changes (`sbmig/report/changes.py`), `report.md` / `report.json`, then `changes.patch` / `result.zip` and the code-change record `codediff/` (`sbmig/report/codediff.py`: only paths the last commit has; none for a run that changed no file, journal `code_diff_skipped`) | – |
| remediation | only when `remediation.after_migration` is on and the final build succeeded — or, with `remediation.after_failed_build: framework` (default), a framework project whose final build was attempted and failed (with or without the fix loop): the vulnerability-remediation graph (§11) | – |

The run flow `remediation` (`sbmig run --flow remediation`, web `?flow=remediation`) uses only `intake → remediation → finalize`:
intake as far as it changes nothing in the project (workspace, preflight, the build-tool check with its refusals), then the
remediation of the project as uploaded (`chain.run_only`; its own baseline build is the build gate), then a short report. A tree without a `pom.xml` at its top builds the modules of the migration's
aggregator plan (`Orchestrator._remediation_scope`); the poms the plan leaves out are not built or touched. No
analyze / plan / transform / restructure / review / verify, no KB access; the LLM is called only by the build fix loop on a failed candidate (§11). Exit 0 = remediation `SUCCEEDED`, 2 = any
other saved status, 3 = not started (refusal, or `remediation:not-ready`). The default flow `full` is the table above.

Why the recipes run **before** the restructure: OpenRewrite needs type attribution against the as-is classpath (javax types,
Boot 2/3 classes). Swapping the parent first would resolve a Boot 4.1 classpath and leave old types unattributed, so many
`ChangeType`-style recipes would silently do nothing.

Recipe sets per case (`openrewrite.recipes`; every id must be in `knowledge/recipes/catalog.yml`, details in `docs/RECIPES.md`):
`jdk21` for everyone; `jakarta` for `spring_legacy`, `servlet_tomcat` and `pure_java` with Java EE javax imports;
`servlet_jakarta_10`; `spring_framework_7` for `spring_legacy`, plus `spring_security_7` when it uses spring-security;
`spring_batch_6` / `hibernate_7` when used; `spring_boot_4` (`UpgradeSpringBoot_4_0` + `SpringBootProperties_4_1`) for `spring_boot`;
`hystrix_resilience4j` (the in-house composite `com.company.migrate.HystrixToResilience4j`) for any project that uses Hystrix, before the Boot / Framework sets.

### Workspace and run directory

`Workspace` (`sbmig/core/workspace.py`) owns the run: the project copy is a git repository on branch `sbmig/<run id>` and every
change is a commit (`rewrite: …`, `restructure: …`, `review: …`, `fix(script:<case>:v<N> …)`), so any attempt can be reverted and
`changes.patch` is the diff from the as-is snapshot. Files are read and written in their detected encoding. The run directory:

```
out/<run id>/
  project/            the migrated tree (git)
  logs/               NNN-<label>.log per Maven / OpenRewrite call, effective-depmgmt*.json, bundled-jars.json, review-input.md
  journal.jsonl       one event per line
  sbmig.log           DEBUG log, a [stage] tag per line
  errors.jsonl / errors.md   the run's error list (§9)
  profile.json  plan.json  report.json  report.md  changes.patch  result.zip
  codediff/           index.json, summary.json, patch.bin: every final file against the as-is file it came from (the page's 코드 변경)
```

## 2. Package map

| Package | Role |
|---|---|
| `sbmig/core/` | shared contracts: `models.py`, `config.py` (`load_config`: `config/default.yml` → `--config` files → `SBMIG_*` env), `interfaces.py` (plugin protocols), `workspace.py` |
| `sbmig/analyze/` | intake helpers (build tool, Ant → pom, aggregator, stray poms, bundled jars, ADF, hollow reactor) and the profile |
| `sbmig/plan/` | the planner and the recipe catalog (`sbmig recipes …`) |
| `sbmig/rewrite/` | the single OpenRewrite run, composed `rewrite.yml`, recipe BOM 3.37.0 |
| `sbmig/restructure/` | company layout, lxml pom editor, bundled-jar wiring, resource filtering, JSP javax → jakarta, web.xml registrations, Spring XML context |
| `sbmig/review/` | structure review (inputs, prompt, `<review>` parser) |
| `sbmig/build/` | Maven runner, log parser, signatures, effective pom, parent-chain facts, repository lookups, jakarta discovery, dependency tree |
| `sbmig/triage/` | clustering per case, decisions, the script ladder, blocked classification |
| `sbmig/loop/` | `Orchestrator` (the run) and `BuildFixLoop` (the script fix loop), blocked registry, budgets |
| `sbmig/fix/` | `LLMFixer` (`propose_script`), prompt context, answer parser, LLM clients incl. the company gateway |
| `sbmig/llm/` | tier-1 adapter seam (`LLMAdapterLike`) |
| `sbmig/script/` | the fix-script runtime (§7.6) |
| `sbmig/errors/`, `sbmig/kb/` | run error list, case store, file KB, `sbmig kb …` |
| `sbmig/advisory/` | EOL library advisories (guide only, `docs/ADVISORIES.md`) |
| `sbmig/report/` | `report.md` (Korean guide `guide_ko.py`, English diagnostic layout `markdown.py`) / `report.json`, Handover, code changes (`changes.py`), `SBMIG-RESULT` line, Korean wording |
| `sbmig/graph/` | LangGraph engine (§7.7) |
| `sbmig/fleet/` | sequential multi-project runs (§7.5) |
| `sbmig/web/` | FastAPI web UI, run manager, Kubernetes Job dispatch, Main / Worker contract (§10) |
| `sbmig/remediations/` | vulnerability remediation (§11) |

Entry points: `sbmig/cli.py` (`sbmig run`, `serve`, `analyze`, `plan`, `inventory`, `build`, `parse-log`, `rewrite`, `llm-probe`,
`repo-probe`, sub-apps `kb`, `recipes`, `fleet`, `advisories`) and `sbmig.api.migrate(...)`.

## 3. Script fix loop

`BuildFixLoop` (`sbmig/loop/fixloop.py`) runs inside the verify node on `loop.phases.verify` (goal `package`, `max_iterations` 50).
The failed first verify build is round 1.

```
for round in 1..max_iterations:
    build                                  # always a real mvn run
    score the previous round's attempts    # rebuild decides; regressions reverted, KB credited
    BUILD SUCCESS → stop
    errors → cases (L2), root causes first; cases whose files / module pom this round already touched wait
    per case: pre-try (zero LLM) → reuse stored script → augment (LLM) → new (LLM) → BLOCKED
    commit each attempt
stop also when no case is left to try, only blocked cases remain, the time budget is spent, or a stop is requested
  (stop request and time budget: checked between builds and before each LLM request)
at loop end: each case's last applied attempt scored no_change / inconclusive is rolled back
```

Hard rules: the orchestrator owns the loop and the LLM never decides whether to build; an attempt counts only by what the next
build shows; every attempt is a commit; nothing that did not help is delivered (the last unhelpful try of a case is rolled back
at loop end, `script_rollback` with `where: "loop end"`); after the loop the final `mvn clean package` runs again — except
when the loop was left on a stop request and the tree is unchanged since its last build, which then stands as the final build.
A resolution error with a network cause is blocked `repository_unreachable` (no LLM, before stored-script reuse). Budgets:
`loop.max_llm_calls`, `loop.max_total_minutes`, the caps in `script.*` (per case, run and set of places). The ladder, the caps, the scoring outcomes and
the blocked policies are in `docs/ERROR-HANDLING.md`.

## 4. Triage

`sbmig/triage/cluster.py` groups the errors of a build into cases (one per L2 signature, `case:<case_id>`) and orders them:
PARENT_RESOLUTION < POM_INVALID < DEPENDENCY_RESOLUTION < PLUGIN_RESOLUTION < ENFORCER < REWRITE < COMPILE (reactor order) <
TEST_COMPILE < PLUGIN_EXECUTION < TEST_FAILURE; inside one priority the root cause first (`package … does not exist` before
`cannot find symbol` before type mismatches before override errors). At most `loop.max_clusters_per_iteration` cases per round.
`sbmig/triage/decide.py` gives each case `SCRIPT`, `BLOCKED`, `SKIP` (wait for the rebuild) or `ESCALATE`;
`sbmig/triage/scripts.py` picks the ladder step; `sbmig/triage/blocked.py` classifies cases the project cannot fix.

## 5. Signatures

`sbmig/build/signatures.py` fills two signatures on every `BuildError` the log parser makes:

* **L1 (specific)** `kind|normalized message|symbol|location` — project-owned packages and types masked as `*`.
* **L2 (generic)** `kind|message class|key` — e.g. `compile|cannot_find_symbol|WebSecurityConfigurerAdapter`,
  `compile|package_does_not_exist|javax.xml.bind`, `dependency_resolution|g:a`, `pom_invalid|missing_version`,
  `plugin_execution|war:war|<normalized cause>`. A coarse `build` / `other` L2 is refined from the first meaningful javac line.
  A missing member (method, field) of a library type carries the type: `compile|cannot_find_symbol|org.springframework.http.HttpHeaders.keySet`,
  so the same method name on two types is two cases; a missing class keeps its simple name, so its import line and its usages are one case.
* Paths, line numbers, URLs, versions and numbers are stripped; reactor artifactIds are masked as `<module>`.
* **case id** = `sha1(L2)[:10]`. The same L2 on another project is the same case, which is what makes a stored script reusable.
  The id hashes the whole L2 (matching is exact on the text); a stored case whose L2 is not the one asked for is never used.
* **Rule version**: `SIGNATURE_VERSION` names the rules; every stored record carries the version that signed it. After a rule change
  `sbmig kb reindex` (and a run, by itself, before its first KB lookup) re-signs the records of the changed error classes and moves
  their cases and scripts to the new ids; the old ids stay as `aliases` (`docs/INTERFACES.md` "v2.1z-ai").

## 6. LLM seam and fix protocol

The fix prompt (`sbmig/fix/prompts/script_system_v1.md`, `script_user_v1.md.j2`, packed by `sbmig/fix/context.py`) carries the
case's errors, the files around them, pom excerpts, layout facts after the restructure, migration notes chosen from
`knowledge/notes/`, advisory hints, repository facts (jakarta builds found, bundled jars) and the earlier attempts on the case.
The answer (`sbmig/fix/script_protocol.py`) has `<analysis>`, optional `<edits>` (direct literal edits) and a `<script>` with
`def fix(p)`; `<no_script>` + `<edits>` is a project-only edit that is never stored; `<blocked>` declines with a reason; the
model may ask for more files first (bounded context rounds).

Two replaceable units (`docs/ADAPTERS.md`): tier 1 `LLMClientLike` / `LLMAdapterLike` (`llm.provider: plugin` + `llm.plugin`,
`complete(LLMRequest) -> LLMResponse`, recording and budgets still apply) and tier 2 `FixerLike.propose_script` (`fix.plugin`, an
in-house agent that returns a `ScriptProposal`). Built-in providers: `company` (default; `sbmig/fix/company.py`, URL / key / model
from the environment or `.env`, `llm.gateway: legacy | agent`), `anthropic`, `openai_compatible`, `fake` (replay of
`llm-NNN.json` files for offline fixtures). `llm.escalation_model` takes over on the third ask of a case or on a stall;
`llm.case_thread` (off by default) continues a gateway session per case. Details: `agent-doc/05-llm-gateway-and-prompts.md`.

## 7. Knowledge base (file-based)

```
kb-v2/                                  kb.dir
  errors.jsonl                          every run's error entries (the source of truth; appended at the end of a run)
  cases.md                              human table: case, projects, seen / resolved, script versions, pin, last result
  cases/<case_id>/case.json             CaseInfo: l2, name, projects, counts, scripts[] (status, successes, failures, lineage, runs)
  cases/<case_id>/fix_v<N>.py           stored fix scripts (same code stored once)
  cases/<case_id>/errors/<run>-<id>.json   one readable file per error entry
  libraries.yml, jar_names.yml          company tables edited without a redeploy
  .lock                                 cross-process write lock
```

`CaseStore` (`sbmig/errors/cases.py`) and `FileKnowledgeBase` (`sbmig/kb/store.py`) own it. A script is stored `unverified`,
becomes `proven` when it fixes the case on a project other than the one that made it, and `retired` by a person
(`sbmig kb cases retire`). Reuse picks the newest proven version, else the newest unverified one; non-idempotent scripts are
never reused, and neither is a version that has only failed (no run on record helped, at least one did not). When a stored
version that has never helped fails, the LLM is asked for a new fix instead of an extension of it. Every write runs under `<kb>/.lock` (re-read + atomic replace inside), so the web server, a fleet, several build
pods and `sbmig kb …` share one folder; secret values are masked before anything is stored (`sbmig/kb/redact.py`,
`knowledge/kb/redact.yml`). No database: files are the source of truth. Commands: `agent-doc/04-cases-scripts-kb.md` §8.

## 7.5 Fleet mode (one agent, sequential)

`sbmig fleet run <manifest>` (`sbmig/fleet`) migrates projects strictly one after another with one shared KB, so project N+1
reuses the scripts stored by 1..N. `fleet/state.json` is rewritten after every project (resumable); `summary.{md,csv,json}` and
`learning.md` (the KB cases these projects met) are regenerated each time. The fleet also runs the infrastructure preflight, a
breaker that defers projects ending with `infra:<kind>`, a disk check and `fleet.cleanup`. See `docs/FLEET.md`.

## 7.6 Script runtime

Fix scripts run only through `sbmig/script/` (`ScriptRunner`): a static check (`check.py`: one module-level `def fix(p)`, an import
whitelist, no `open` / `exec` / `eval` / dunder access, `script.max_code_chars`), then `python -I -X utf8` in a child process in
a temporary directory outside the project, its own process group, `script.timeout_seconds` with a process-tree kill, secrets
removed from the environment. The helper API `p` (`api.py`: `errors`, `files`, `read`, `write`, `replace`, `sub`, `create`,
`delete`, `move`, `pom(path)`, `log`) refuses paths outside the project, `.git/` and `target/`. With `script.idempotency_check` a
script that changes the tree again on a second run is marked non-idempotent. `<edits>` are compiled into a literal `def fix(p)`
and run the same way (`edits.py`). This guards against mistakes; it is not a sandbox against a hostile author.

## 7.7 Graph engine (LangGraph)

The company deploys agents on LangGraph, so a `StateGraph` drives the run (`sbmig/graph/engine.py`, `loop.engine: graph`, the
default). Nodes `intake → analyze → plan → phase (once per phase group) → finalize → remediation → END`; each node calls one
`Orchestrator.step_*` method, so `loop.engine: inline` (`Orchestrator._run`, no LangGraph) produces the same report, flags,
exit code and journal (asserted by `tests/graph/test_engine.py`). The node `finalize` only settles a stop; the report, the
KB records, `changes.patch` and `result.zip` are written by the run guard (`Orchestrator._finalize`) after the graph has
ended — after the chained remediation, whose summary is a section of the migration report.

- The graph state holds small JSON values (`run_id`, remaining phase groups, `aborted`, `stopped`, a summary); the `RunReport`,
  the plan and the `BuildFixLoop` stay on the orchestrator.
- Nodes never catch. Exceptions leave the graph and reach the orchestrator's run guard, which finalizes the report for both
  engines; after an internal error the planned final build still runs (`_final_build_after_abort`), and an aborted run or a
  missing final build is never a success, nor is a conversion-only (framework) run whose conversion failed
  (`Orchestrator.build_succeeded`: `exit=2 build=ok … attn=rewrite-failed`, head cell 「❌ 변환 실패 (빌드는 통과)」).
- `run_graph` (CLI) and `stream_graph` (web UI: `(node, state update)` pairs); each node start writes journal `graph_node`.
- `--stop-after intake|analyze|plan|transform|restructure|verify` and `--dry-run` behave the same in both engines.
- A stop request (`stop.request`) is checked between nodes; after the last phase group `Orchestrator.late_stop` (both engines)
  aborts when a planned final build has no result or the fix loop was left because of the request, and otherwise ignores the
  request (journal `stop_request {node: finalize, ignored | after}`); a chained remediation still skips itself.

## 8. Restructure (company layout)

`Restructurer.apply(ws, profile, cfg, mode=…)` (`sbmig/restructure/restructurer.py`), no LLM. `{name}` = `layout.project_name` or
the root artifactId; module paths come from `layout.module_dir` / `boot_module` / `comp_module` / `front_module`. Company rules
in detail: `agent-doc/06-company-rules-restructure.md`.

**Modes.**

* `layout` (pure Java, servlet, Spring Framework; Boot only with `layout.boot_as_is: layout`): the root becomes an aggregator on
  `artifacts.parent` declaring the mandatory dependencies (`artifacts.mandatory_target: root`); `{name}-back` (every as-is source,
  parent `artifacts.comp_parent`), `{name}-boot` (generated `Application`, Boot configuration, parent `artifacts.boot_parent`,
  spring-boot-maven-plugin) and, only when web resources exist, `{name}-front` (static files under `src/main/resources/static`,
  JSPs under `src/main/resources/META-INF/resources/WEB-INF/jsp`). JSPs make the boot module an executable WAR
  (`layout.jsp_boot_packaging: war`: `SpringBootServletInitializer`, Tomcat + Jasper, JSTL managed by the Boot BOM). Spring XML
  bean files go to `legacy-config/` (`@ImportResource`), `web.xml` and other `WEB-INF` files to `asis-webinf/`.
  Multi-module as-is projects are merged into the back module (`layout.multi_module_policy: merge`; collisions
  `layout.merge_collision: first-wins`, differing copies saved under `<run dir>/merge-conflicts/`, `META-INF/services` /
  `spring.factories` / `*.imports` merged as a union); `wrap` keeps the modules and adds a boot module.
* `boot_pom` (Spring Boot as-is, `layout.boot_as_is: in-place`, also MSA services): directories stay, poms only — root →
  `artifacts.parent`, modules matching `layout.boot_module_pattern` whose pom is a Boot app → `boot_parent`, every other module →
  `comp_parent`, explicit coordinates and `<relativePath/>`. Several-module Boot projects and MSA services only.
* A single-module Boot app (the root pom is the app: no `<modules>`, sources present) is split like a non-Boot project when
  `layout.boot_single_module: split` (default): the planner (`boot_single_split`) plans `restructure.apply` with
  `{"mode": "layout", "starter": "auto", "boot_single": True}` instead of `restructure.boot_pom`. `{name}-boot` gets the
  `@SpringBootApplication` class, the sources that name it and the Boot configuration (`layout.boot_resources_glob`); the back
  module every other source and the dependencies; the front module (only when such files exist) Boot's static / template
  locations (`static`, `public`, `resources`, `META-INF/resources`, `templates`) and the `src/main/webapp` web root, JSPs keeping
  their web path under the front jar's `META-INF/resources` so the app's own view prefix stays valid (JSPs → executable WAR).
  Tests needing the application context go to the boot module; three `boot split: …` hand-over lines (classes moved with the
  application class, a component scan that does not reach the back module's packages, web files read by a file path).
  `wrap` keeps everything in `{name}-boot`. Rules and limits: `agent-doc/14-boot-single-module-split.md`.
* `msa_pom`: per service root the same parents / mandatory / optional artifacts, structure untouched; library roots →
  `comp_parent`, the top aggregator → `artifacts.parent`.
* `optional_bump`: only the optional in-house artifact versions.

Role parents make the root a pure aggregator the modules do not inherit, so what used to flow through inheritance (dependency
and plugin management, repositories, referenced properties) is copied into the module poms. Old role-parent versions are moved
to the configured ones. Every parent set is listed in `RestructureResult.parents_set`. A second run changes nothing.

**Optional artifacts.** An optional in-house artifact is aligned when the project already declares it; one with `when_present`
is added when a matching dependency is declared (`replaces: true` removes the matched declarations).

**Pom cleanup** (every mode, in this order): `nonFilteredFileExtensions` for binary files under filtered resources
(`resources_filtering.py`) → as-is managed versions pinned from `logs/effective-depmgmt.json` (`versions_pinned`, ⚠ in the
report's dependency versions) → explicit versions the new parent chain manages dropped (`layout.drop_managed_versions: gte`;
`managed_versions_dropped`) → a version written into each version-less `<path>` of maven-compiler-plugin's
`<annotationProcessorPaths>` (managed: left; else the pom's own dependency, the dependency step's version, the one literal
version of the project's other poms; else left with a note; `versions_pinned`) → version properties that override the chain dropped (`layout.drop_bom_property_overrides`) →
orphan version properties dropped → bundled jars wired (`layout.wire_bundled_jars`, `bundled_jars.py`: known coordinates the
repository has → dependency, else copied to `<module>/lib/` with `system` scope; superseded / container-API / unreferenced jars
untouched) → JSP / tag files renamed javax → jakarta (`layout.jsp_jakarta_rename`). The managed versions come from
`help:effective-pom` of the restructured tree, or, when that capture fails, from the company parents' own poms read from the
repository (`sbmig/build/parent_chain.py`), kept per company parent (`ParentChainFacts.root_managed` / `addon_managed`,
`managed_for(parent, *, own=False)`): without the capture each pom is judged against the parent it has (the root pom → the base
parent, a module → its role parent) — the fallback capture, the Spring Cloud BOM import, the as-is pin, own management entries
and the fix loop's `VersionResolver` alike. Orphan and dead version properties stay when a non-pom text file of the project uses
`${name}` / `@name@`. A pom is saved in its declared encoding when that can hold the text, else in the encoding it was read with.
The bundled-jar repository lookup answers present / absent / unreadable; an unreadable repository leaves the jar alone ("repository
unreadable …"). Versions are never guessed.

**web.xml → `WebXmlRegistrations`** (`layout.web_xml_registrations: generate`): Boot never reads web.xml, so the restructure
parses it (`sbmig/analyze/webxml.py`) and generates one `ServletRegistrationBean` / `FilterRegistrationBean` /
`ServletListenerRegistrationBean` per entry plus an `ErrorPageRegistrar` in the boot module; entries Boot already provides
(`knowledge/config/web_xml_rules.yml`) become follow-ups, annotated classes stay with `@ServletComponentScan`, whose
`basePackages` name the packages of annotated classes outside the application's (`servlet_scan.py`). Flag `web-xml-registered`.

**Spring XML contexts** (`layout.legacy_context`, `legacy_context.py` / `legacy_apply.py`, rules
`knowledge/config/legacy_context_rules.yml`) and **externalized settings** (`externalized.*`: keys the as-is code reads but no
packaged file defines get `key=__SET_ME__` lines in the boot module's `externalized.placeholder_file`, per service in MSA) are
also written here.

## 9. Outputs

* `report.md` — rendered by `render_markdown` in the language of `report.language`. `ko` (the company setting) is a guide
  for the person who asked for the migration, written in Korean by `sbmig/report/guide_ko.py`: head table (결과,
  `SBMIG-RESULT`, 전환 후, 실행 ID, 시작 / 종료, 플래그) → 전환 내용 → 확인해 주세요 (advisories, hand-over items, follow-ups
  in one numbered list) → 코드 수정 내역 (자동 변환; 직접 수정한 파일 with one net diff per file) → 해결하지 못한 오류 (open
  entries only; 변환 뒤 남은 빌드 오류 for a framework run without the fix loop) → 진행하지 않은 항목 (blocked) → the special sections when they apply (운영자 확인, pom 합성 (Ant), ADF, 포함된
  jar, javax API jar, 외부 설정 값, 취약점 조치) → 참고 (collapsed: 실행 정보 with the structure review's verdict and the
  flags explained, LLM 사용량과 비용, 산출물, 진단용 기록 = the plan / phase notes). Resolved errors are not listed in it.
  `en` keeps the diagnostic layout of `sbmig/report/markdown.py`: header table, **Handover** (operator checks → Ant pom
  synthesis → versions replaced (⚠ carried over) → libraries needing attention → "From here on, your team"), Error list,
  Fixes by case, Structure review, Bundled jars, Blocked, javax API jars, Manual follow-ups, Flags, What we changed, LLM
  usage and cost, Notes, Outputs.
* Code changes — `RunReport.code_changes` / `code_changes_total` / `code_changes_base`, built at finalize by
  `sbmig/report/changes.py` (`collect_code_changes`) from the workspace's git history: the net change per file between the
  commit right after the automatic conversion (journal `code_changes_base`: after OpenRewrite and the restructure, before
  the structure review's fix and the first fix try) and the final tree, one entry per file, `.java` first; diff text for
  the first 30 files, 80 lines per file, 500 files listed. Empty when the run never reached the fix loop.
* `report.json` — the serialized `RunReport` (`sbmig/core/models.py`), always English.
* `errors.jsonl` / `errors.md` — every error of the run with every try (cause, solution, diff); `errors.jsonl` is appended to
  `<kb>/errors.jsonl` at the end.
* One ASCII line `SBMIG-RESULT run=… exit=… build=… unresolved=… blocked=… llm=… attn=… review=…` (`sbmig/report/result_line.py`;
  `llm=` adds the remediation's fix-loop calls to the migration's); exit 0 success, 2 finished with blocked / unresolved /
  attention, 3 aborted.

## 10. Web app and Job mode

`sbmig serve` (uvicorn `sbmig.web.app:app`) serves one HTML page (`sbmig/web/static/agent.html`, no CDN) and streams `status`,
`node`, `journal`, `log`, `report` events over SSE. The config files every upload runs with are the server's choice
(`sbmig serve --config` / `SBMIG_WEB_CONFIGS`). Stop takes effect between graph nodes. The token guard refuses with 403 any
request other than GET / HEAD / OPTIONS that carries `Sec-Fetch-Site: cross-site` or an `Origin` whose host is not the request's
own, before the token and open-mode checks. An upload is refused with 507 below `fleet.min_free_gb` free on the output volume,
before the body is read. `RunManager` (`sbmig/web/runs.py`) has three modes (`SBMIG_WEB_MODE`):

* `in-process` — the web process runs one migration at a time in a worker thread through `stream_graph`; further uploads queue.
* `k8s-job` — the web pod (**Main**) writes the upload to the shared volume and creates a Kubernetes Job from the template
  (`deploy/k8s/81-web-job.template.yaml`, read from the image's own copy at startup; `SBMIG_JOB_TEMPLATE` points
  at another file, e.g. a ConfigMap mount); the Job pod (**Worker**, `python -m sbmig.web.worker`)
  runs `sbmig run` into the same run directory and Main tails its journal and log. `sbmig/web/k8s.py` is a requests-based client
  (in-cluster service account or `KUBECONFIG`).
* `local-job` — the same dispatch with local processes (dev PCs).

Every upload carries a project name and its run flow (`POST /api/runs?name=<file>&project=<project>&flow=full|remediation`,
the page's 프로젝트명 field and 전체 진행 / 취약점 해결 choice): the flow is pinned in `request.json`, passed to the Job as
`SBMIG_FLOW`, same queue and slots. The page previews the two reports separately (「마이그레이션 보고서 미리보기」, and
「조치 결과 보고서 미리보기」 = `remediation/report.md` inside the remediation block) and shows neither 고급 설정 nor a list of
other run files (the admin page serves logs); the start request sends none of the hidden 고급 설정 values. A remediation-only run's report titles carry the entered project name
(`contract.display_project`, display only). The project name must match `runs.PROJECT_RE` (`^[A-Za-z0-9][A-Za-z0-9_-]{0,29}$`), checked
before the body is read (400 otherwise; rule and sentences in `deploy/README.md` §2), and is kept in `control/request.json`,
`web-status.json` and the journal's `web_run`. A run directory is named `<project>-YYYYmmdd-HHMMSS-<6 hex>`; `job_name` cuts the
front of a long id and keeps the timestamp tail (also for `…-rem<attempt>`). Older folders (`run-…`, `web-…`, file-name slugs) keep working.

The page renders the reports itself (`MdView` in `agent.html`: DOM nodes only, links only `http(s)` and files of the run,
images never loaded) in the result card and a large dialog, with the raw text one click away. A person receives
`migration-report.md` / `.json` and `remediation-report.md` / `.json` (`runs.DOWNLOAD_NAMES`, the remediation files
route's `?download=1`); inside the run directory the files keep their names (`report.md`, `report.json`,
`remediation/report.md`). LLM usage rows are named by the name a call asked with (the agent gateway's role), the
gateway's real model names kept beside it as `served` (`LLMUsage.served`); prices are looked up by the asked name first.

The Main / Worker file contract (`sbmig/web/contract.py`): only Main writes `<run dir>/control/` — `request.json` pins the zip
sha256, config digests and sbmig version at intake; `state.json` is the control state (queued → creating → created → running →
finished | stopped | lost | failed), written atomically with the intent recorded before the Job is created, plus — recorded with
the `creating` transition by the Main that creates the Job — `config_digests`, `sbmig_version` and `env_pins` (fingerprints of the
environment values the config reads). `sbmig_version()` is `<package version>+<12 hex>`, a digest of `sbmig/**/*.py`,
`config/*.yml` and `knowledge/**` (`sbmig version` prints it). The Worker verifies the zip against `request.json` and the digests
and version against `state.json` (an older state without them: `request.json`); a mismatch refuses the run (exit 3,
`worker_refused`, "… the web pod and the build pod run different builds of sbmig: build and push the web image and the build image
from the same checkout, then restart the web pod (and upload the project again)"). The Worker verifies the pins before running anything
(`SBMIG_JOB_ENV_PIN = refuse | warn | off`), writes the outputs and `job-status.json` for its attempt, and redacts secrets
from every line (`SBMIG_REDACT_OUTPUT`; in `.json` only inside string values, `.jsonl` line by line, a value shorter than 6
characters only as a whole token). Main owns only Jobs carrying both its `sbmig-owner` and run labels, adopts an existing Job
after a restart, and never reports an unverified result as success.

Slots: `SBMIG_JOB_MAX_PARALLEL` build Jobs at a time (FIFO, `_FifoTurns`); each gets a slot number (`SBMIG_JOB_SLOT`), and
slot k ≥ 2 uses its own Maven local repository `<base>-slot<k>`; the rest wait with their place in line. The KB stays one shared
folder under `<kb>/.lock`. Operator text: `deploy/README.md`; contract detail: `docs/INTERFACES.md` (sections v2.1z-ac … v2.1z-af);
`agent-doc/09-deploy-and-ops.md`.

## 11. Remediation (vulnerabilities)

`sbmig/remediations/` is a separate LangGraph (`graph.py`) that scans a project with the company's IVAS service, applies
Maven version-text fixes and managed-version overrides, rebuilds, rescans and delivers a report + `result.zip`. It runs in the
build pod as the migration graph's last node when `remediation.after_migration` is on and the migration ended BUILD SUCCESS
or, with `remediation.after_failed_build: framework`, was a framework project whose final build failed (with or without its fix loop)
(`sbmig/remediations/chain.py`; it then tolerates the failing baseline build, accepts a candidate build that fails only with the
baseline's errors (`maven.compare_with_baseline`) and ends `INCOMPLETE` `baseline_build_failed` when it changed versions, as an
ordinary remediation when it changed nothing or the candidate build passed), or alone as the run flow `remediation` (§1); its outcome never changes the migration's verdict (`SBMIG-RESULT … remediation=<status>`). The web
pod serves status and files under `/api/remediations/…`, and resumes a stopped remediation in a new build pod. Every
proposal of a plan is applied without asking anybody, so a chained remediation normally ends in the build pod that ran the migration.
When a round's candidate build fails after versions were raised and the baseline build passed, the migration's
`BuildFixLoop` runs on a work copy of the candidate (`sbmig/remediations/fixer.py`, `remediation.fix_loop`, default true;
time `min(fix_loop_max_minutes, time left − reserve)`) under an `edit_guard`: existing editable source files only (no
pom, no dot path, no script or archive), no file created or deleted, no stored script, nothing learned into the KB.
Changed files are found by comparing bytes; the fixed bytes go to `rounds/<r>/fixloop/fixed/`, the state is saved, and
the graph overlays them on the candidate (the only way the loop changes it), then confirming build, verify, commit,
`rounds/<r>/fix.patch` (all committed fixed rounds combined in `remediation/fix.patch`); not fixed → the candidate is
untouched and the round fails `candidate_build_failed` as before. A candidate is built only with the proof that its
applied files were stored completely (`rounds/<r>/applied/`, then `rounds/<r>/expected.json` = size, sha256 and exec bit per
manifest path, then the marker `candidate.ready.json` carrying that file's sha256; `_Holder.vouch_problem`); without it
(a kill during apply, a run folder of an older version) the build node sends the round back through `apply`. After
every candidate build, and again right before commit and before a failed candidate is frozen,
`intake.sync_tree_table` brings the candidate back to `accepted/` + the applied poms + the reported fix by that table
(each candidate file read at most once, `accepted/` not re-read), so nothing a build changed reaches a delivery
unreported (`RoundState.build_changed`); a path it cannot put back (`intake.SyncFailed`) ends the run FAILED
`internal_error` without committing or delivering that round. A stop keeps a fix and a loop stopped on request may run
again on resume; a killed loop is kept as `fixloop-interrupted-<n>/` with its LLM usage counted once, at the next
build or report node, after which its work copy `tree/` is removed (`fixer.fix_usage`, read by the result line, the
run status and the admin page; after an exception inside the loop the usage comes from the loop's journal; a killed
loop's journal with a line that cannot be parsed makes its usage unknown (a missing journal means no call: zero) —
`usage_unknown`, what was read kept — and calls without token counts get a row of their own, `tokens_unknown`, never
priced, beside the known row of the same model; no reader shows an unknown count as exact, and the admin page's run
cost is the sum of the priced rows with 「일부 알 수 없음」, 「알 수 없음」 only when nothing is priced).
Every result ZIP goes through one swap (`_Holder.install_delivery`): frozen to `delivery/.result.next.zip`, a marker
`.result.next.json`, an earlier verified ZIP copied aside, `os.replace` onto `result.zip`, then `state.delivery` and
everything else the node sets, `delivery.json`, the state saved, the marker removed. A freeze that fails leaves the
previous delivery and ends FAILED `internal_error`; once the replace happened the swap is rolled forward, and records that
cannot be written leave the marker (`DeliveryRecordNotWritten`, FAILED `internal_error`). `recover_delivery` completes or
rolls back a swap on every entry that sees the run folder again (`run_remediation`, `graph.repair_final`). No mid-node save
lets a re-entry do what the uninterrupted run would not: a stored complete baseline scan of the same bytes is reused, never
uploaded again, and the loop is skipped at the build node's entry only when the discarded result is marked as the one
that ended the round (`FixResult.ended_round`), never by the reason text of the last record. A final state whose report or swap record is pending is repaired on the next entry, and by the web service
in every mode once its owner is gone (`RemediationManager.repair_final`). When the intake left uploaded build output out, the baseline scan uploads and a
no-change run delivers `original/scan-source.zip` (a deterministic ZIP of `accepted/`, sha256 recorded in the state), so
both scans compare like with like; otherwise the upload itself is scanned and delivered.
The planner keeps a wrong version out and leaves a residual for a person instead: a version property several artifacts share
(target missing for one of them), a jump to another major no scanner hint names, a date-stamped current version (first number
over 9999), a current version that already meets every hint, a declaration only inside a profile not active by default, a g:a
declared twice in one `<dependencies>` block. "Fixed" means gone from a complete final scan. Every remediation writes
`remediation/remediation.log`. Settings `remediation.*`. Contract: `docs/INTERFACES.md` section "remediations"; Korean: `agent-doc/11-remediations.md`.
