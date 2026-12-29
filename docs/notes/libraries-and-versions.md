# Libraries, versions and the Boot target

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### After the build passes, versions the parent chain manages are not written (2026-12-01, v2.1z-cq).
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

### An end-of-life library is finished, not only listed (2026-12-02, v2.1z-cs).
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

### A full migration replaces the javax-era JSTL in place, and the restructure's hand-over lines read in Korean (2026-12-02 night, v2.1z-cx).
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

### The Spring Boot version of a run is the one its parent chain manages, and the Spring Cloud train follows it (2026-12-03, v2.1z-cy).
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

### What sbmig says about a library is what it found and what it did (2026-12-03, v2.1z-db).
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

### A library notice says which case the project is in, read from its files (2026-12-15, v2.1z-eg).
- **A library notice says which case the project is in, read from its files (2026-12-15, v2.1z-eg).** A requester
  asked whether Ehcache 2 has to be replaced. The general `ehcache2` notice told every project that declares or names
  it to replace `EhCacheCacheManager` and drop `net.sf.ehcache`: one text for three different situations. Only a
  project that names Spring's removed adapter (`org.springframework.cache.ehcache`) must change; a project that uses
  `net.sf.ehcache` directly is not forced to change by the migration (replacing an end-of-life library is a
  recommendation); a project that only declares it has nothing of its own code to change. v2.1z-eb had made the cut
  for framework runs only. Contract `docs/INTERFACES.md` "v2.1z-eg". Rules for whoever touches this next:
  (1) **A notice says the case it read, from the tree the report describes.** The case is read once at the end of
  the run with the one precise scanner (`framework_libs.adapter_uses`, Java files and Spring XML bean definitions),
  stored in `AdvisoryFinding.usage`, and the renderers read only the record; a tree that cannot be read gets no case
  sentence at all. The sentences `direct` and `declared` name what was read ("No Java file and no Spring XML bean
  definition …"), never "no file". The review added one coarse pass of the advisory's own (`usage.mention_scan`,
  never `*.java`, never inside `adapter_uses`): the adapter's name in other `*.xml` text outside comments or in a
  `*.kt` / `*.groovy` / `spring.factories` file is DOUBT (`unknown` with a sentence that names the files), not
  absence; its cap hit that found nothing changes no sentence.
  (2) **Doubt is said.** `direct` and `declared` need a COMPLETE adapter scan; an incomplete scan that found nothing
  is `unknown` and never says "no file names it"; one that found something adds that not every file was checked. A
  wrong fact shown is worse than none. No sentence says the code runs, works or compiles on the target.
  (3) **A claim about another product is proven from its jar.** "Spring Boot 2 builds the Ehcache 2 cache manager
  from `ehcache.xml` by itself, Boot 3 and later do not" was read with `javap` from `spring-boot-autoconfigure`
  2.3.12 / 2.5.5 / 2.7.18 / 3.3.13 / 4.1.0 in the local repository; the proof added two conditions the draft lacked
  (caching enabled, no `CacheManager` bean), and `spring.cache.type` was left out because its NAME does not say
  Ehcache and values are never read. The Boot 4 cache module's jar (`spring-boot-cache`) was not local, and
  nothing was said that rested on it; the user then asked for it to be fetched and read, and 4.0.0, 4.1.0 and
  4.2.0 hold no Ehcache configuration class and no `spring.cache.ehcache` key. The knowledge comment names only
  jars that were read. The review found the claim also needs the version the
  project was uploaded with: a project uploaded on Spring Boot 3 or later never gets the Boot 2 sentence; a version
  that cannot be read (a `${…}` expression) counts as below 3, so doubt never reads "nothing to change".
  (4) **Sentences live in the knowledge file** (`usage:` block, `_ko` twins, validated by the catalog); the Python
  code knows only "an advisory may carry usage cases". The fix loop's hint was left as it is: a prompt sentence is
  behaviour and needs a real-model measurement (open row in `docs/PLAN.md`).
  (5) **A cut must not drop the doubt.** An item with a record has one length cap (`USAGE_TEXT_MAX`) in every
  renderer, sized so the to-do, the doubt and the stop clause are never cut; a capped list says "and more" without a
  number. Files in test folders count like any other (seen and left: the item errs toward the warning).
  **Lesson:** a notice that is true for one case is false for the others; before telling a requester what to change,
  read which case the project is in, and say so when it cannot be told. A sentence names what was read; a name found
  where the scanner cannot read it is doubt, not absence; a claim about a version line is checked against the version
  the project was uploaded with.

### A library uploaded under many group ids finds its Jakarta build (2026-12-23, v2.1z-fd).
- A company framework-upgrade run was blocked (`external_javax_api`, two LLM tries, `only_blocked`) on an in-house SSO
  client jar that takes `javax.servlet` types. The repository HAD its Jakarta build. The user, reading the journal with
  us: the Jakarta build is at another groupId with a pom that declares `jakarta.servlet-api`; "여기 라이브러리 관리가
  개판이라 아티팩트는 이대로인데 그룹아이디가 다른게 40개씩 생기는경우도 있어"; "어차피 다 뒤져서 찾아보는게 맞을거
  같긴한데"; "2개는 좀 너무 작지 않을까?". The discovery's Nexus search kept the first 10 (group, name) pairs in the
  order Nexus answered and opened 2 jars; both numbers were chosen for a vendor library with a handful of candidates.
- Now (`sbmig/build/jakarta_discovery.py`, `sbmig/core/jakarta_libraries.py`, contract `docs/INTERFACES.md`
  "v2.1z-fd", operators `agent-doc/32-javax-library-table.md`): every copy the search finds is checked (same
  artifactId first, then highest version; caps 200 copies, 20 pages, 60 s per library), 20 jar scans, and the table
  takes `key: "*:<artifactId>"` so that one row serves every groupId. Rules that are easy to break:
  (1) **Order by evidence, then cap.** A cut before the ordering loses the right candidate without a trace. The cheap
  check (pom) runs for all, the expensive one (jar download) is capped and follows the order.
  (2) **One matching function.** `match_library` answers for the table; a reader that looks the table up by `key`
  itself gives a different answer for a wildcard row than the pre-try.
  (3) **What a person or the LLM reads is bounded, the journal is not** (`search_found` holds every coordinate).
  (4) **Company coordinates stay out of this repository**: the real row lives in `<kb>/libraries.yml` or in the
  company's copy of the shipped table; the repository holds a made-up example.
  **Lesson:** when the user says "it exists and was not applied", look for a cut or a cap placed before a ranking;
  ask of every lookup what happens when forty copies of the artifactId exist.
- **The review of the same evening (v2.1z-fg)** started the search against a made-up server with real Maven and
  found two ways it harmed a project. (a) "Verified" meant "a Jakarta build", not "a Jakarta build of THIS
  library": a build with another artifactId that only starts the same was swapped in and stayed in the pom while
  the right copy was never tried. A swap now needs the class the project uses inside the jar (`_jakarta_pick`); with
  the class unknown only the same artifactId, judged by the rebuild and rolled back. (b) Every query started with
  `*`, which a newer Nexus refuses with HTTP 400, and the refusal read as "no other artifact". The exact name is
  asked first, and a refused pattern is written as refused. **Lessons:** a ranking decides the order, evidence
  about THIS project decides the swap; "nothing found" may only be said when every question was answered; the
  first query of a search is the one every server version answers.

### A javax library behind a generated registration is recognised by its class, not by the compiler's words (2026-12-23, v2.1z-ff).
- **What happened**: a company framework-upgrade run commented a filter bean of the generated `WebXmlRegistrations`
  out with "no jakarta build found in the repositories sbmig asked"; the journal had no `library_lookup`,
  `library_hints` or `jakarta_try`. The library's next version at the same coordinates was a Jakarta build.
- **Why**: every step for a javax library (`_case_libraries`, the pre-try, the registration facts) was gated on the
  text `javax.` in the error. javac's wording depends on the classpath: without `javax.servlet-api` it says `cannot
  access javax.servlet.Filter`; WITH it (the company project) it says only `cannot infer type arguments for
  FilterRegistrationBean<>`. The tests of v2.1z-dd had only the first shape. The LLM then followed the note's
  "no build is named" branch and wrote a sentence about a search that never ran.
- **Rules**: (1) **A trigger never reads message text alone**: `_javax_case` also takes class evidence (an error in
  the generated registrations file, a library class on the failing line whose class file refers to `javax/servlet/`).
  (2) **What the LLM is told to write must be true of that run**: the marker's reason comes only from the Dependency
  versions section; no line there = "the library behind this class was not identified". (3) **Older shapes are a
  wall**: prompts, journal and tries of nine older shapes are compared before and after.
- **Known**: a javax listener compiles when `javax.servlet-api` is on the classpath, so the fix loop never sees it;
  one case maps one library; the older path still says "(no repository lookup)" inside "asked" when the lookup is off.
  **Lesson:** when a check command prints nothing, that is the finding; and reproduce a compiler message with the
  project's own classpath shape before trusting a rule keyed on its words.
- **The review of the same evening (v2.1z-fg)** ran whole runs of both flows and STARTED the results. The rule
  held for the company shape; four older defects showed. (a) The swap removed the `<version>` of a managed library:
  with the javax version in the project's own `<dependencyManagement>` the pom broke. The version is now written
  where the project writes it (`sbmig/loop/jakarta_place.py`). (b) A library that only another dependency brings
  was never swapped: it is now declared directly in the failing module. (c) A stored script was reused although a
  Jakarta build was verified, and its marker claimed a search of another run: no stored script for these cases
  (`script_reuse_skipped`). (d) A javax listener, and a library filter extending a Spring filter class, compile with
  `javax.servlet-api` on the classpath: green build, no start, or 500 on every request. `sbmig/loop/webxml_javax.py`
  reads every library-owned registration from the final classpath after the build passes, swaps or takes the
  registration out, and builds again. **Lessons:** a green build is not a running application, so a generated
  registration is checked by its class after the build, not only when the compiler complains; a stored script's
  reason is a statement about one run; an edit that removes text (a `<version>`) needs to know who then supplies it.
  Still open: a supertype in another jar; a declaration inside a `<profile>`; the flag text says "commented out"
  for a registration that had to stay.

### An in-house artifact declared under another group id is recognised by its classes (2026-12-28, v2.1z-fv).
- The restructure knew the configured in-house artifacts (`artifacts.mandatory`, `optional`, `aliases`) by exact `g:a`
  only, while the company repository holds one artifactId under about forty group ids. A team's `lib-auth:1.0` stayed
  at 1.0 with no line, and a team's `company-core:1.0` stayed in the module while the root got the official one.
- Now `sbmig/restructure/other_group.py` runs before any file moves: at least half of the declared jar's classes in the
  official jar = the declaration is renamed in the as-is poms, and every later step sees an ordinary official one.
  Contract `docs/INTERFACES.md` "v2.1z-fv". Rules that are easy to break:
  (1) **Never by name alone**: a jar that cannot be read, or a version that is not known, leaves the declaration and
  writes one hand-over line. (2) **A renamed declaration never keeps a version the official group id may not have**: a
  mandatory one gets its configured version at once (a nested MSA module is aligned by no later step), and an optional
  one newer than the configured version is left, because the `floor` policy would keep that version.
  (3) **Rename first, decide nothing twice**: no later step has a second rule for other group ids. (4) The project's own
  modules are not candidates, also when a module is called like an in-house artifact.
- Known: a `<classifier>` stays on the bumped artifact; an alias and the official name both declared give the same
  `g:a` twice; a mandatory artifact's `aliases` are still not read by the restructure.

### A library a pom reads from a jar file is replaced by a repository dependency, not by a new version (2026-12-29, v2.1z-gb).
- The user's report said the Jakarta build was found and the dependency was not changed. With `<scope>system</scope>` Maven
  reads the file at `<systemPath>` and ignores the version. The swap changed the coordinates only, the same error came
  back, the try was rolled back, and the LLM then edited the version in two poms for nothing.
- Now the swap removes `<scope>` and `<systemPath>` too (`sbmig/loop/jakarta_place.py`). Contract `docs/INTERFACES.md`
  "v2.1z-gb". Rules that are easy to break: (1) a declaration is matched to a jar by path or content, never by a similar
  name; (2) the file is never deleted or moved, so the hand-over names every copy of it; (3) a line or a fact about a swap
  is made from the poms as they are now, because a swap can be rolled back.
- The form of the user's pom was not known when this was written; system scope was the most likely one.
- The locator gives no coordinates for a jar inside the project, and made-up coordinates may share no word with the
  class's package. Then the class itself is looked for in the files those declarations read; two files with the class =
  not mapped, never a guess.
