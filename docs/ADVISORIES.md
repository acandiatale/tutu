# Library advisories

Some libraries are end of life or no longer version-managed by the company parent or the Boot 4 BOM, yet they
**still compile** (springfox, Sleuth, old Spring Cloud trains, iBATIS 2, …). Without advisories such a run
looks green. Advisories make them visible.

Advisories are **guide-only**: they never add a recipe, never fail a run and never change the exit code. There is no
`block` policy and there will not be one (user: "정책상 빌드로 보지 않는건 없을거야" — 500 projects cannot all be
perfect). The build goes as far as it can; the owning team gets a compressed Handover ("from here on, your team
replaces X with Y").

Files:

- `knowledge/libraries/advisories.yml` — the curated list (67 entries).
- `sbmig/advisory/` — `catalog.py` (load + merge), `evaluate.py` (match + follow-ups), `hints.py` (script-prompt
  hints), `verify.py` (final outcome), `usage.py` (how the project uses the library, for an entry with `usage:`),
  `cli.py` (`sbmig advisories`).
- `knowledge/notes/*.md` — migration notes; an advisory's `notes:` points at one.

## File format (version 1)

```yaml
version: 1
advisories:
  - id: springfox                      # unique; later files override by id
    library: springfox                 # analyzer rule name (sbmig/analyze/libraries.py LIBRARY_NAMES)
    artifacts: ["io.swagger:swagger-annotations"]   # extra group:artifact-glob patterns
    status: eol                        # eol | unmanaged | incompatible | superseded
    title: Springfox (Swagger 2) is discontinued
    summary: one paragraph for the report
    replacement: org.springdoc:springdoc-openapi-starter-webmvc-ui
    replacement_version: "3.x (Boot 4)"
    followup: the "from here on, your team …" sentence (concrete, short)
    docs: [https://springdoc.org/#migrating-from-springfox]
    applies_to: []                     # case types (empty = all)
    applies_when_version_below: null   # e.g. "2025.1"; unparsable versions (Hoxton.SR12) count as below
    resolved_min_version: null         # still present but at least this version → outcome "replaced"
    notes: knowledge/notes/spring-cloud.md
    title_ko: "Springfox(Swagger 2)는 개발이 중단되었습니다"   # Korean texts of the report (default "")
    summary_ko: 무엇이 문제이고 무엇으로 바꾸는지, 두세 문장
    followup_ko: 담당 팀이 할 일과 확인할 것을 문장으로
    replacement_ko: ""                 # only when `replacement` is free text, not a plain coordinate
    usage:                             # optional: say which case the project is in (today only ehcache2)
      adapter_package: org.springframework.cache.ehcache   # Spring's own package for the library
      library_package: net.sf.ehcache                      # the library's package
      config_files: [ehcache.xml]      # file names in a classpath folder that let Spring Boot build the adapter
      auto_settings: [spring.cache.ehcache.]   # setting key names (a name ending in "." is a prefix)
      mention_globs: ["*.kt", "*.groovy", spring.factories]   # files the coarse pass reads (never *.java)
      adapter: one sentence per case …  # + adapter_java, adapter_xml, adapter_todo, direct, declared, auto,
                                        #   unknown, unknown_files, mention, partial, as_left; each with a *_ko twin
```

The model is `LibraryAdvisory` in `sbmig/core/models.py`; a `policy` / `recipes` key left in a file is ignored. An
entry needs `library` or `artifacts` (artifact globs such as `com.company:legacy-*` work without an analyzer rule).
A broken entry is skipped and reported by `sbmig advisories check`; a missing file means no findings.

`title_ko`, `summary_ko`, `followup_ko` and `replacement_ko` are the texts the Korean `report.md` shows; each
finding carries them from its entry (`AdvisoryFinding`, also for entries from `advisories.extra_files`). Every shipped
entry has the first three, and `replacement_ko` where `replacement` is free text. An entry without them loads with
empty strings and the report shows the English text. They are written for the owning team in polite workplace Korean
(합니다체, "~해 주세요" for actions); coordinates, annotations, property keys, class / method names, URLs and versions
stay exactly as in the English text. The script-prompt hints keep using the English fields.

**`usage:`** (model `AdvisoryUsageSpec`) lets an item say how the project uses the library, read from the files of the
tree the run leaves (`sbmig/advisory/usage.py`, through the scanner `sbmig/analyze/framework_libs.py adapter_uses`
for Java files and Spring XML bean definitions, and a coarse pass of its own over the other `*.xml` text outside
comments and the `mention_globs` files): `adapter` (a Java file or a Spring XML bean names `adapter_package`),
`direct` (none does, the scan was complete, a file names `library_package`), `declared` (neither, both scans
complete) or `unknown` (the coarse pass found the adapter's name where the precise scan cannot read it: the
`mention` sentence; or the adapter scan was incomplete and found nothing, or nothing was found by a scan that was
incomplete). The texts are `adapter`, `adapter_java`, `adapter_xml`, `adapter_todo`, `direct`, `declared`, `auto`,
`unknown`, `unknown_files`, `mention`, `partial`, `as_left` and their `_ko` twins `adapter_ko` … `as_left_ko` (an
empty `_ko` falls back to English). `{files}` is the only placeholder: required in `adapter_java`, `adapter_xml`,
`direct`, `auto`, `unknown_files`, `mention`, refused elsewhere; it becomes at most 5 paths as code spans, then "and N
more" / 「외 N개」, or " and more" / 「 등」 without a number when that list's scan hit a cap. A `mention_globs` glob
that ends in `.java` or holds `/` is refused. The `auto` sentence is for a project that was a Spring Boot application
below Spring Boot 3 (or on a version that cannot be read) as uploaded and holds a `config_files` file in a
classpath folder or a settings file with an `auto_settings` key (key names only, a value is never kept): it replaces
`declared` and follows `direct`. A block that does not validate (a missing text, an unknown key, a bad package name, a
misplaced placeholder) is named in the catalog's load problems and dropped alone; the entry stays and renders as an
entry without the block. `sbmig advisories check` also names a text without its Korean twin. Every sentence lives
here; the Python code knows only the mechanism. Contract: `docs/INTERFACES.md` "v2.1z-eg".

**No text claims a release's currency from memory.** A sentence never names a version as the newest or current
release (it stops being true the day the library publishes again): it names the line ("the 7.x line",
`replacement_version: 7.x`) or a property of a release. "No release after X" stays where it tells the owner that
upgrading the same library fixes nothing, written as a dated fact read from Maven Central ("3.0.8 (2017) is the
last release, with none since (Maven Central, checked 2026-12)"; Korean 「2017년에 나온 3.0.8 버전이 마지막
릴리스이고, 그 뒤로 새 버전이 없습니다(Maven Central, 2026년 12월 확인)」). In the Korean texts no particle whose
form depends on the last sound follows a version, a year in brackets or a coordinate: a noun stands between
(「`net.sf.dozer:dozer` 라이브러리는」). A `replacement_version` that names a recommended version is a
recommendation, not a claim.
When the run itself put the replacement coordinates into the result, the report shows the run's version
(`docs/INTERFACES.md` "v2.1z-db").

## From advisory to finding, hint and Handover line

1. **Evaluate (analyze).** `evaluate_advisories(profile, cfg)` matches an entry when the analyzer found its
   `library`, or an `artifacts` glob matches a dependency, a dependencyManagement entry or a parent of any pom — or a
   **bundled jar** (a jar in the tree no pom declares) with those coordinates. Then `applies_to`,
   `applies_when_version_below` (only concrete versions count, `${…}` is ignored) and the off switch. Each match is an
   `AdvisoryFinding` (`policy: guide`, outcome `unknown`), ordered eol → incompatible → unmanaged → superseded. Findings
   go to `report.json` (`advisories`), the journal (`advisories`) and one plan note each
   (`advisory: <id> → guide (LLM hints + Handover)`).
2. **Script-prompt hint (fix loop).** For each case, `hints_for(errors, findings, profile)` picks the findings whose
   library the errors mention: an import package of the library rule (segment boundary, e.g. `com.netflix.hystrix`),
   an as-is artifact `g:a`, or the replacement artifact. One line per finding (≤ 500 chars):
   `<library> (<status>): replace with <replacement> (<replacement_version>). <followup>`, plus an excerpt (≤ 600 chars)
   of the note's `## fix-loop: <library>` section (else the first heading naming the library). The prompt shows them
   as "Library migration guidance (what to migrate TO)"; system-prompt rule 10 tells the LLM those libraries were
   removed on purpose — port the code to the replacement instead of re-adding the library. The attempt records
   `advisory_ids`.
3. **Blocked items.** When a javax-era artifact is blocked (no jakarta build found), the suggestion names its EOL
   advisory and the replacement.
4. **Verify (finalize).** `verify_advisories(findings, ws, cfg)` re-detects the libraries on the final tree:
   `replaced` (gone, or at / above `resolved_min_version`), `still-present`, or `unknown` (re-scan failed).
5. **Attribute.** Successful applied LLM scripts whose prompt carried the hint fill the finding's
   `llm_fixed_files` / `llm_fix_notes`.
6. **Handover.** `followups_for(findings)` gives one sentence per finding, not-replaced first: "<title>:
   <followup>" plus the replacement, or, for a finding with a usage record (`AdvisoryFinding.usage`, read once at the
   end of the run; journal `advisory_usage`), "<title>: <case sentence>" followed by the follow-up only for `adapter`
   and `unknown`, by the replacement as the recommendation's target for `direct`, and by nothing for `declared`. The
   English table cell and "From here on" use the same rule. The report's Handover
   section lists them first in "from here on", then the files the LLM rewrote for each library (review them), the
   versions carried over from the as-is build (`advisories.report_carried_over`), and the other follow-ups, capped at
   `advisories.max_from_here` lines. In the Korean report (`report.language: ko`, the requester's guide) each finding
   is one item at the top of 「확인해 주세요」, built from the finding itself: the Korean title sentence, what the run
   did, then 대체할 라이브러리 / 설명 / 사용 현황 / 할 일 / 수정한 파일 / 문서 (`title_ko`, `summary_ko`, `followup_ko`,
   `replacement_ko`; the English texts when a Korean one is empty). 사용 현황 is the usage record's Korean text, shown
   only with a record; for `direct` and `declared` the follow-up is not shown as 할 일, `direct` labels the replacement
   권장하는 대체 라이브러리 and `declared` shows none. What the run did is read from the final poms (the versions
   table): "kept at the as-is version" only when they still hold it; a version a pre-try, a fix, the review or the
   version tidy changed is named with both versions and who changed it, a version the parent / a BOM decides now
   is said so, outcomes that differ by module are each named, and a failed final build is said
   (`sbmig/report/libversion.py`). An advisory that names its own coordinates as the replacement (a BOM train) is
   worded as a version change.

## `knowledge/notes` and `replacement: true`

Notes are Markdown with a front-matter (`title`, `keywords` regexes, `cases`, `phases`, `always`, optionally
`replacement`), indexed in `knowledge/notes/index.yml` (`tests/fix/test_fix_notes.py` keeps the two in sync).
`sbmig/fix/context.py` (`ContextPacker`) selects the notes whose keywords match a case's errors and puts them in the
script prompt; a `## fix-loop: <library>` section is guidance written for the LLM.

`replacement: true` (today `spring-mobile.md`) means sbmig knows the fix is **project code**: the library has no
jakarta build and must be replaced, not carried. For a case whose javac text or whose files' import lines
(`sbmig.triage.blocked.note_text`) match such a note:

- the triage never blocks it as `external_javax_api` / `external_api_incompatible`;
- an LLM decline is rejected and re-asked with the note's title as the contradicting fact; a rejected decline that
  still carries edits is applied;
- the answer is usually `<no_script>` + `<edits>` (new classes are not reusable by another project), capped by
  `script.max_edit_tries_per_case`.

## Configuration

```yaml
advisories:
  enabled: true
  file: knowledge/libraries/advisories.yml
  extra_files: [/etc/sbmig/company-advisories.yml]   # same schema, merged by id, later file wins
  policy_overrides: {zuul: off}                      # only "off" has an effect (switches the entry off)
  report_carried_over: true
  max_from_here: 40
```

Use extra files for in-house EOL libraries or to rewrite a follow-up sentence for the company's teams.

## What the list covers

`sbmig advisories list` prints every entry (id, library, status, state, replacement, notes). By status:

- **eol** — springfox, sleuth, hystrix, ribbon, zuul, netflix-feign, spring-security-oauth2-legacy, log4j1,
  commons-lang2, tiles, jersey1, spring-portlet, spring-mobile, struts1, shiro-legacy, hibernate-ehcache, ehcache2,
  commons-dbcp1, bitronix, commons-collections3, orika, elasticsearch-rest-high-level, solr-legacy, jackson1 /
  jackson1-direct, json-lib, jdom1, axis1, commons-configuration1, cglib, commons-httpclient3, jexcelapi, powermock.
- **incompatible** — undertow, jdk-removed-apis (`sun.misc` …), ibatis2, jdk-generified-apis (`javax.swing.tree`),
  hibernate-commons-annotations, velocity, commons-fileupload, jasperreports6, struts2, egovframe, hibernate-template,
  hibernate-search-legacy, querydsl-hibernate-native, hazelcast-legacy, druid, xstream, commons-email1, jjwt-legacy,
  jxls1, slf4j-1-pin.
- **superseded** — spring-cloud-bom (below 2025.1), httpclient4 / httpclient4-direct, thymeleaf-legacy,
  spring-hateoas-legacy, webjars-locator-core, hibernate-entitymanager, hypersistence-utils, dozer, poi-legacy,
  mockito-legacy.
- **unmanaged** — commons-chain, jasypt-spring-boot, atomikos.

Several of these libraries are migrated by recipes the plan already runs (springfox, Sleuth, the Spring Cloud train,
HttpClient 5, Jackson 1 → 2 inside the Boot umbrella / Framework 7, Hystrix by the recipe set `hystrix_resilience4j` —
see [RECIPES.md](RECIPES.md)); the advisory then ends `replaced` and the Handover says to review the result. For
Hystrix the recipe set is planned because the analyzer found the library, not because of the advisory: the
annotations and starters are converted by `com.company.migrate.HystrixToResilience4j`, a `HystrixCommand` subclass is
ported by the fix loop (`## fix-loop: hystrix`), and `hystrix` ends `replaced` once no Hystrix artifact or import is
left. Its follow-up names the runtime review: instance names, `hystrix.command.*` timeouts →
`resilience4j.timelimiter.*`, the `Throwable` parameter of fallback methods, `spring-boot-starter-aspectj`, no
thread-pool isolation, dashboards / Turbine by hand. Libraries with a `## fix-loop:` section (ibatis2,
jdk-removed-apis, jdk-generified-apis, hibernate-commons-annotations, the era libraries in
`knowledge/notes/era-libraries.md`, …) get a porting guide in the script prompt.

## CLI

```
sbmig advisories list [--json] [-c cfg.yml]
sbmig advisories show <id> [--json]
sbmig advisories check      # unknown library, bad artifact pattern, missing notes file, duplicate id, bad applies_to; exit 1
```
