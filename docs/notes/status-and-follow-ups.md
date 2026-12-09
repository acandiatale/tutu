# Status and known follow-ups

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

## Status — 2026-10-27 (`flow-v2`)

### v1 history
- v1 history (rounds 1–10, 2026-10-18 … 10-26, all on `main` / tag `company-v1`): pipeline + fixtures, blocked-cluster
  triage, adapter seams, recipe catalog, fleet + learning ledger, library advisories + Handover, `ChangeMethodName`
  harvest, LangGraph engine + FastAPI web UI, Hystrix → Resilience4j, multi-module `merge`, externalized config
  placeholders, Java 1.6/1.7 projects, role parents, the company layout (9c), pom-less webapp inventory, web.xml
  registrations, error cases + case catalog, a 5-role review (round 10). `docs/PLAN.md` has one table per round.

### v2 steps 0 to 4
- v2 step 0 (contracts) `55d776e`, step 1 (six agents: script runtime, script KB, script prompts, structure review +
  report, v2 planner, script fix loop + orchestrator) `cb9a3b1`, root-cause ordering + deferral `50e9a49`, step 2
  (e2e: every fixture on the v2 flow with replayed LLM scripts; reuse pure-java → java6-legacy, augment
  boot2-fix-failures) `43d8b36`, step 4 (v1 code deleted; pom-change deferral; refined case keys) — this commit.
  Offline tests: **2,032** passed (42 integration deselected); real-Maven e2e `scripts/e2e.sh` **32/32**
  (29 build, 3 intended BLOCKED: boot2-javax-lib, missing-artifact, legacy-ibatis).

### Step 5, the company trial
- Step 5 (company trial vs `company-v1`) is the user's: real projects, LLM calls / time / success rate.

## Known follow-ups (the user decides)

### Dependency versions (v2.1l, 2026-10-30)
- **Dependency versions (v2.1l, 2026-10-30)**: the versions an as-is parent managed are pinned from the as-is effective pom
  (`logs/effective-depmgmt.json`) inside the restructure, before the first build (`RestructureResult.versions_pinned`, Handover ⚠
  "carried over"); the fix loop fills a version-less dependency the LLM added (as-is build → newest repository release) and
  tries a `missing_version` case first without the LLM (`sbmig-version`); rule 14 tells the LLM to leave unknown versions
  `null`. v1's `carry-over-managed-version` handler had been deleted with the other handlers in v2 step 4 — that gap was the
  company's "정책상 버전을 추정하여 추가할 수 없습니다" loops. Contract: `docs/INTERFACES.md` "v2.1l".

### Binary files under Maven resource filtering (v2.1m, 2026-10-30)
- **Binary files under Maven resource filtering (v2.1m, 2026-10-30)**: the restructure writes maven-resources-plugin
  `nonFilteredFileExtensions` (the extensions of the binary files the analyzer's scan finds under filtered resources — known
  table OR binary content, so a company `.dmdb` needs no configuration; `build.non_filtered_extensions` is only for formats that
  decode as text) into the pom that declares the filtering, before the first
  build (`sbmig/restructure/resources_filtering.py`; v1 handler E12 restored as a rule); the loop tries a
  `MalformedInputException` / `Input length = 1` case first without the LLM (`sbmig-resources`). Contract: `docs/INTERFACES.md` "v2.1m".

### Optional artifacts by trigger (v2.1n, 2026-10-30)
- **Optional artifacts by trigger (v2.1n, 2026-10-30)**: an optional in-house artifact with `when_present` (g:a keys / globs) is
  ADDED to a pom that declares one of those dependencies (`replaces: true` removes the matched declarations — the curated
  company artifact stands in for the raw library, e.g. `hibernate-core` → the company JPA starter); without `when_present` an
  optional is still only aligned when already used (S6). Contract: `docs/INTERFACES.md` "v2.1n".

### No build before the restructure; parent-chain facts (v2.1o / v2.1p, 2026-10-30)
- **No build before the restructure; parent-chain facts (v2.1o / v2.1p, 2026-10-30)**: `plan.compile_after_rewrite: false` is the
  default (recipes run on the as-is classpath, the restructure cleans what they leave in the poms); when the post-restructure
  `help:effective-pom` capture fails, the managed versions and the property names come from the configured company parents' own
  poms read from the repository (`sbmig/build/parent_chain.py`, their `<parent>` chain and BOM imports — the Boot BOM included); as-is
  version properties that override the chain's (`spring-boot.version=2.5.15` …) are removed, dead properties and recipe-raised
  versions dropped. `layout.parent_property_names` is an escape hatch only (default empty). Contract: `docs/INTERFACES.md` "v2.1o" / "v2.1p".

### MSA with non-Boot WAR services
- **MSA with non-Boot WAR services** (2026-10-30): `restructure.msa_pom` gives such a service the boot parent but no Boot app /
  layout split; the user checks the real projects first ("비-boot war는 일단 그대로 두자").

### JSP `javax` → `jakarta` (decided 2026-10-28, v2.1h)
- **JSP `javax` → `jakarta` (decided 2026-10-28, v2.1h)**: OpenRewrite never parses JSPs, so the restructure renames
  the javax EE names of the analyzer's table inside every JSP / tag file's code regions after the files reached their
  final place, in every mode (`layout.jsp_jakarta_rename`, default true; `sbmig/restructure/jsp_jakarta.py`). Off →
  Handover follow-up only. Taglib URIs stay (JSTL 3 serves the `java.sun.com` URIs).

### Guide advisories and Hystrix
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

### javax-era libraries (v2.1z-e, 2026-11-02)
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

### Ladder caps (v2.1z, 2026-11-02)
- Ladder caps (v2.1z, 2026-11-02, "여유롭게 잡고 … 점차 줄여가는 방식"): ≤ 20 LLM asks per case and run
  (`script.max_llm_tries_per_case`), of which ≤ 15 augments (`script.max_augments_per_case`); to be lowered once the
  company runs show what a case needs. A case the LLM declines (legacy-ibatis) blocks after `script.max_declines_per_case`
  (1 call). `loop.blocked_policy` gives javax libraries / missing artifacts / plugins 2 script attempts (a stored
  script is reused regardless). The v2.1i switches (`fix.mode: edits`, `--no-kb`) were removed in v2.1z.

### KB case identity (v2.1z-ai, 2026-11-12)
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

### `script.python` needs pydantic and lxml
- `script.python` must have pydantic and lxml installed (else the run reports `ModuleNotFoundError`); Windows paths
  over 260 characters are not handled specially.

### Items to validate in the company environment
- Items to validate in the company environment: `docs/RUNBOOK.md` §0; the first v2 runs should be compared with
  `company-v1` on the same projects.

### Multi-module `merge` (unchanged from v1)
- Multi-module `merge` (unchanged from v1): a same-FQCN class differing across modules is first-wins (the dropped
  copy reaches the script prompt as read-only reference); `pluginManagement` of a merged pom-packaging module is not
  folded into the root; a kept boot module whose @SpringBootApplication scans only its own package will not see the
  merged beans (runtime, reported as a note). Properties: relaxed-binding spellings of one key stay separate findings;
  `ibatis2` is detected from the pom + imports only.
