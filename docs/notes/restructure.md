# Restructure, layouts and packaging

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### The restructure deletes only what it accounts for, and what it keeps is outside the migrated build (2026-12-02, v2.1z-ct; part 1 of the work on projects without a root pom).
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

### What the as-is build packaged is in what the result packages: a check (2026-12-02, v2.1z-cv; part 2 of the work on projects without a root pom).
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
  moved AND converted to jakarta, in the first item of the guide, and called unrelated files found. The same
  for a file the run removed and replaced (v2.1z-ea): a `descriptor` entry whose source is the `web.xml` this
  run's framework upgrade removed and replaced is not missing; the upgrade's record names the file, never a
  run-wide switch.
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

### What the war plugin copied into the classes is still copied, and a declared context is imported only when the result is known to have it (2026-12-02, v2.1z-cw; part 3 of the work on projects without a root pom).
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

### A module that builds from folders outside itself is normalised before the migration, and the artifact proves it (2026-12-03, v2.1z-da; part 4 of the work on projects without a root pom).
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
  the migrated build after the restructure moved its module (the same with the code before); `STATIC/`-like
  folders no pom names are not covered (the framework ways: the follow-up below).
  **Lessons:** a proof that passes proves only what it compares: ask of every proof "what would it say if
  the thing were absent on both sides" (no classes on either side passed twice here). Every fix round found
  its defect in what the round before had ADDED (the one-way proof, then the dropped compiler settings, then
  the accounting rule's false refusals, then the carried excludes): four rounds, each answered by comparing
  more or by doing less. The reviewer who built and STARTED each variant found what 14,000 green tests did
  not; "nothing lost" and "identical" were both wrong as first definitions of "the same artifact".
- **Follow-up 2026-12-22 (v2.1z-es): the framework ways normalise too, and the step met a real company pom.**
  A company framework-upgrade run ended `hollow-reactor`: `wanted()` kept every reduced-scope run out, on the
  idea that a framework run keeps the project's structure. The user: the ordinary flow moves the files, do the
  same here, every project builds differently. Letting the ways `upgrade` and `reduced` in took ONE condition
  (`normalize.framework`) and no change in the analysis, the plan or the upgrade; the work was every sentence
  that said the structure was kept (reports, hand-over lines, the page). The pom of that project (photos)
  showed shapes the step had never met: the WAR written outside `target/` by the war plugin's own execution
  (the listing credited every entry to the EAR, and the step refused the wrong module), a compiler level set
  at two places, `default-resources` switched off, an antrun that copies all of `DEV/src` into the classes
  folder (`.java` files ride in the artifact) and feeds two files to the EAR's folder. Contract
  `docs/INTERFACES.md` "v2.1z-es", fixtures `fw-upgrade-outside-sources`, `company-outside-exploded`.
  **Rules:** (1) a rule that keeps a way out of a step is checked against what that way then cannot do: the
  upgrade "kept the structure" of a project whose sources it never read. (2) Before letting a step into a new
  way, grep every sentence that states the old promise. (3) What the listing does not read (an EAR's own
  entries, `.java` files) is outside the proof: name it in a line, never count it as proven. (4) The review ran
  the photo's exact shape under the company's settings and the build failed where both fixtures passed: the
  execution's level was `${property}`, the normalisation copied the reference, the recipes rewrote the element
  and left the property. A value the normalisation writes into a pom is written resolved; and a fixture of a
  real shape keeps the shape's indirections (a literal where the pom had a property proved nothing). (5) A jar
  the as-is build copied from the upload is a file, not a library: the listing tells them apart by bytes.
  (6) The first company run (v2.1z-et, the same day) sat in the planning for twenty minutes: a comprehension
  called `tracked(...)` per source and each call started git. A call that starts a process is made once, outside
  the loop, and a step is tried with some hundred files before it goes to the company (a process start costs far
  more on Windows). A `dump-threads` file in the run folder gave the line within minutes. Decision of the user
  the same day: results run on the embedded Tomcat, the EAR is not deployed, so the fed files are not placed.
  (7) v2.1z-eu, the same day: the upload did not compile on the company PC with either JDK, and requiring every
  original to compile here is not wanted (the user: every project builds in its own way). With a compile error in
  the as-is log (`normalize.uncompiled`, default true) the unaccounted sources move by the compiler's source folder
  and NO class of the module is compared: javac with errors writes a partial class set that depends on file order,
  so a per-file exemption undid a real run. The rule "nothing leaves a pom unless the listing accounts for it"
  now has this one exception, and it is said in the report. Found on the way, and worse: a listing made by a second
  build in the same copy under an unpinned war plugin (3.3.0 and later) has lost the jars an Ant copy put into
  `WEB-INF/lib`, and a project normalised from it lost them from the result without a word. Such a listing now
  carries `outdated_deleted` and moves nothing. A reference artifact is only as good as the build that made it:
  before trusting a listing, ask which plugin versions built it and what was already in that copy.
  (8) v2.1z-ew, the next day: the run still ended `hollow-reactor`. The fixture of v2.1z-es had the compile
  execution in the child-element form and packaging `war`; the pom has the source root as text and packaging `jar`
  (its WAR comes from a war-goal execution), so the example passed and the project did not: transcribe a photo
  element by element. The user: every project writes its pom differently, reading one more form has no end. Since
  then a fact is taken from what the build did where it can be (the WARs below `target/`, Maven's `Compiling N
  source files to <dir>` line against the class files there); a pom is read only to edit it, and a pom that is not
  understood is a refusal with a reason, never a guess (before, 157 `.java` files would have gone to
  `src/main/resources`). The reviewer who ran it found both new facts too wide: one logged folder without classes
  says nothing about a module whose classes are in the listing, and a WAR found by a walk may be another project's
  or no archive at all. A fact read from the build needs the same question as one read from a pom: what else writes
  there.
  (9) v2.1z-ey, 2026-12-23: another project's normalisation was put back by one page with a Korean name. Its WAR
  came from `maven-war-plugin` 2.x, which writes entry names as UTF-8 without the ZIP flag; `zipfile` reads such a
  name as cp437, the plan took the file's place from that name, and the rebuilt WAR held the page under a third
  name (one entry lost, one added). The upload path had restored such names all along (`fix_zip_name`); the
  artifact readers had not. A name read from an archive is restored where the archive is opened, by the one rule.
  When a proof fails on one lost and one added entry, compare their bytes before suspecting the project.
  (10) v2.1z-fb, 2026-12-23: **a few differing files no longer undo the move.** The user, after a company run was
  put back over one entry and then failed its build: "파일 복사는 덜되도 빌드는 되도록 만드는게 목표인데 목표에
  벗어났어". The move is kept when every class is the same and the other differing entries (lost + changed + added)
  are at most `max(1, int(normalize.keep_differences × compared))` (default 0.1; `0` = the old rule); they are named
  (flag `layout-differs`, hand-over line, report section, journal). Rule (1) above still holds for CLASSES: the
  first cut of this increment did not count `added` at all, which would have let an old class join the build again
  (the implementer caught it against rule (1)); any class difference still puts everything back. "Not passed =
  everything is put back" in the head of this entry now reads "a class differs, too much differs, or the artifact
  could not be rebuilt = everything is put back". The flag and line are added at the END of the run
  (`finalize_lines` → `_tell_differences`) because the replan resets the report. The final packaging comparison
  reads the proof's listing and so does not name the lost entry. Fixture `company-outside-sources-undone` pins `0`.
  (11) v2.1z-fc, 2026-12-23: **a put-back or a refusal STOPS the run** (`normalize.on_failure: stop`; `continue` =
  before). The user: "복사가 되야하는게 전재는 맞아 … 복사가 안되면 빌드를 안하고 멈추는게 맞나?". "The run goes on"
  in this entry is now true only for `continue`, for a refusal without a module, and for a run with nothing to move
  (journal `layout_normalize_none`). The stop is RAISED (`_RunAborted`): returning None from the plan step reads as
  "stopped after the plan" on the page. The Korean reason is ONE sentence because the page's rail shows the first
  sentence only. Open: a project whose as-is build packaged nothing from outside has no outside entry and still goes
  on hollow.
  (12) v2.1z-fg, the review of that evening: the listing kept ONE row per path, so a file two modules packaged had
  one owner, the other module lost it under an "all equal" report, and a bundled jar's entries counted as the
  bundler's. Rows are per module now and a nested jar's entries belong to the module that built it. (10) no longer
  keeps a move that loses a descriptor or a file `web.xml` names, and counts per kind; (11) stops only where going
  on would lose the files (`folders_keep_working`). Before changing it: ask who ELSE packaged the file.

### The library behind a `web.xml` registration is found, and the migrated application must serve its pages in every container the artifact claims to run in (2026-12-03, v2.1z-dd).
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

### The JSPs under `WEB-INF` are relocated all together or not at all (2026-12-03, v2.1z-dg).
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

### A registration that returns without an error is not a mapping: a project servlet on `*.jsp` (2026-12-03, v2.1z-dh).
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

### A single-module Spring Boot app is split (2026-11-19, v2.1z-bf)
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

### A top pom whose folder holds only its pom is left out of a rootless tree, and named (2026-12-15, v2.1z-ef).
- **A top pom whose folder holds only its pom is left out of a rootless tree, and named (2026-12-15, v2.1z-ef).**
  The company's standard layout puts a `BATCH` folder with a `pom.xml` into every project, often with nothing
  else in it. A company run with `DEV/pom.xml` and `APP/BATCH/pom.xml` and no root pom was refused by the
  conversion ("2 separate top poms"); the other ways stop on the same tree (no aggregator plan). The user: "소스
  없이 pom만 있으면 그냥 지우고 진행하도록 할까?". PM decision: left out and named, not deleted (the folder belongs
  to the company layout; leaving it out has the same effect; sbmig deletes only what it accounts for). Now
  `sbmig/analyze/pom_only.py` tells such a pom and `sbmig/analyze/aggregator.py` leaves it out of `top_poms` and
  `plan_aggregator`. Contract `docs/INTERFACES.md` "v2.1z-ef", fixture `fw-convert-pom-only`. Rules that are easy
  to break:
  (1) **Narrow reading**: a pom-only top pom is left out ONLY when the tree is refused today and leaving it out
  gives a plan. Every other tree keeps its top poms, plan and sentences byte for byte (an unlinked pom beside a
  lone aggregator stays in `excluded` with today's line).
  (2) **When in doubt it is not pom-only**: a link, an unreadable folder, the scan cap, an error, a `..` path or a
  build folder in it or its in-tree parents (not `<parent><relativePath>`), a pom another pom refers to; after
  the review also an `artifactId` equal to it anywhere in another pom (profiles, plugin dependencies, extensions,
  exclusions; a pom that cannot be read leaves nothing out), a file in `.settings/` that is not an IDE by-product,
  and a property that points at another folder (`maven.multiModuleProjectDirectory`, `session.executionRootDirectory`,
  `project.parent.basedir`, `user.dir`); after the second pass a pom the parser skipped, an artifactId that is an
  expression. The
  files that do not count come from lists that already exist (the walks' ignore lists, Maven's default excludes
  from the conversion knowledge) plus the two markers in `knowledge/config/pom_only.yml`; never a new list in
  Python.
  (3) **The file is never touched**, and later steps treat it like today's `excluded` pom (no new mechanism).
  (4) **Every sentence stays true**: the remaining pom is not "the only top-level pom" but "the only top-level pom
  with something to build"; the plain run's line does not mention the root pom (it is removed later in the
  upgrade and the reduced scope); the Korean value is a FILE path, so no sentence calls it a folder; the Korean
  guide shows it once among the things to know, never as an item to act on.
  Tests: `tests/analyze/test_pom_only.py`, `tests/loop/test_pom_only_run.py`, `tests/report/test_pom_only_report.py`.
  **Lessons:** a rule that turns a refusal into a run must be read as narrowly as the case that asked for it; the
  broad reading would have changed the plan and the sentences of trees that already ran. And the review: a rule
  that leaves a file out of a build asks every place that could name it, and doubt keeps it in.

### Modules a tree without a root pom lists only inside profiles are built: the profile lists are set aside for the run (2026-12-21, v2.1z-em).
- **Modules a tree without a root pom lists only inside profiles are built: the profile lists are set aside for the run (2026-12-21, v2.1z-em).**
  The user asked whether intake reads `<modules>` inside the `<profiles>` of the company's `APP/pom.xml`. It did
  not: sbmig's builds name no profile, so the poms such a profile lists were "poms nothing lists" and the tree
  was refused or built without them. The user: "이것도 읽을 수 있도록 만드는게 맞아." Contract `docs/INTERFACES.md`
  "v2.1z-em"; fixtures `rootless-profile-modules`, `rootless-profile-active`, `fw-upgrade-profile-modules`. What
  it does: in a tree without a root pom a `<module>` in any profile is a listing; intake replaces every profile
  `<modules>` element of the poms involved by a comment that holds it (`sbmig/analyze/profile_modules.py`) and
  the generated root lists the tops and every module; `Orchestrator._end_generated_root` ends it. Rules that are
  easy to break:
  (1) **Never predict which profiles are on.** Maven switches an `activeByDefault` profile off when any other
  profile of the pom is active, ignores a `!` on a property name that has a value, and takes activations from
  the settings file, `.mvn/maven.config`, the JDK and files. The pom text cannot tell, and asking Maven needs
  comparable coordinates and an answer. The run changes the input instead, so Maven and sbmig's text readers see
  the same thing.
  (2) **All or nothing.** One entry that cannot be followed or one pom that cannot be edited safely means no edit
  at all and the reading of the code before this increment, with a line.
  (3) **The ending acts on what happened, not on a decision, and never leaves the root next to the lists.**
  First the root's removal, then the lists: root gone = put back exactly; a run that started no plan step, or
  a dry run = the generated root is removed too (no Maven call) and the lists are put back as they were; root still there = the lists stay out, because put back next to a root that lists those modules they
  would be listed twice whenever a profile is on by itself, and the delivered tree must be the tree the run
  built. Only a root that the run's record or journal calls generated, and that still holds the mark, is ever
  deleted. A new way for a run to end must be checked against this table.
  (4) **Nothing starts Maven at the root after the ending**, and what needs the root (the javax inventory) runs
  before the removal, while the lists are still set aside.
  (5) **A reader that shows or judges "the pom as uploaded" reads the lists put back in memory**
  (`packaged.layout_evidence`, `report.changes.collect_code_changes`); a new reader of that kind must too.
  (6) **Sentences come from the final tree, and an advice in one must work when it is followed**: the moved
  line reads the final root file and names an entry no pom lists any more; an entry with the coordinates of a
  pom the root reaches is told apart, because "add it to the root pom" stops Maven there.
  (7) A tree with a root pom, and a tree without profile `<modules>`, stay byte for byte.
  Tests: `tests/analyze/test_profile_modules.py`, `tests/analyze/test_aggregator_profiles.py`,
  `tests/loop/test_em_profile_modules.py` (the real-Maven shapes are `-m integration`).
  **Lessons:** three designs that tried to tell the active profiles (the pom text; one question to Maven; a
  loop of questions) each passed their tests and each lost a module silently in a reviewer's real run. The
  design that held removed the question. When a fact can only be guessed, change the input so that the fact no
  longer matters. And an edit made "for the run" owes an ending for every way a run can end: the fourth review
  found the delivered tree wrong when the root's delete failed after the put-back, which no decision taken
  beforehand could have covered. The fifth review then built what the hand-over told the owner to do, and what
  an early ending delivered: one advice stopped Maven, and "lists back, root kept" was a tree that no run had
  built. The sixth followed the corrected advice on a migrated tree and the build failed again: the module the
  sentence sent the owner to had never been in the run's reactor. A hand-over sentence states what the run did
  and saw; an advice goes in only after it was followed with the real tool on a real result.

### A pom Maven never reads does not matter, and an aggregator is no copy of its module (2026-12-22, v2.1z-eo).
- **A pom Maven never reads does not matter, and an aggregator is no copy of its module (2026-12-22, v2.1z-eo).** Two company upgrade runs. (a) The owners of a project had put the WHOLE content of
  `APP/BATCH/pom.xml` inside an XML comment so that it is not used; no pom lists it. The upgrade ran, but the
  report told the requester to convert that pom by hand, and the remediation chained after it stopped with
  `FAILED execution_boundary_refused` (「pom 파일을 읽지 못해 작업을 중단했습니다」). The user: "제외 하고 돌릴거면
  이게 잘못 만들어진 xml과는 상관이 없으니까!". (b) A project with `APP/pom.xml` and its modules was refused with
  「지원하지 않는 빌드 도구입니다(none)」; the log held `pom 복사본 1개 무시 — APP/pom.xml (= APP/EAR/pom.xml, …)`.
  The stray-copy rule (v2.1z-h) had called the aggregator a copy of its own module, because both have one
  groupId:artifactId, hidden the folder `APP`, and with it every pom of the tree. Contract `docs/INTERFACES.md`
  "v2.1z-eo". Rules:
  (1) **Whether a pom is part of the run is decided by what reaches it, not by its folder.** A pom the parser
  cannot read is left out when no readable pom lists it as a module (main or profile lists) and none names it as
  parent (`relativePath`, or the default `../pom.xml`). Doubt keeps today's behaviour: a `${` in a module or
  parent path, the root `pom.xml`, a tree where no pom parsed, a broken link, and a reference that differs from
  the pom's path only in case (`<module>batch</module>` for `APP/BATCH`: Windows and macOS read it).
  (2) **It is named once and nothing else speaks of it**: one hand-over line (it also says that what the pom
  would build was neither converted nor built), flag `pom-unreadable-left-out`,
  journal `pom_unreadable_left_out`. `parse_poms` gives no warning for it, so the plan notes, the hand-over's
  technical notes and rule Z1 of v2.1z-ef do not see it, and the list of files OpenRewrite could not read drops
  it. The file is never touched and ships byte for byte.
  (3) **The remediation's boundary check follows the build**: `check_boundary` starts at the build targets (else
  the top pom) and follows modules and parents; an unparsable pom it never reaches is `ignore` with a note in
  「빌드 설정 점검」, one it reaches refuses as before.
  (4) **Stray copies**: a pom is never a copy of a pom under its own folder; a listing by the candidate itself or
  from inside its folder does not make the original reachable; a `<module>` inside a profile is a listing; a
  folder is hidden only when every pom under it belongs to the copy (named a copy, or referred to only from
  inside the folder). The intake applies the same test before it fills `ws.ignored_dirs`.
  (5) **The profile-module rule of v2.1z-em compares the version too**: a profile module is "same coordinates"
  only when groupId, artifactId and version are equal, as in Maven's reactor; a version that cannot be read
  counts as equal.
  What the work showed: the refusal named a cause that was not there ("no pom") because a rule made for one pom
  hid a folder. **A rule that hides a folder must ask what else is in the folder.** The first fix of the copy
  rule made the reverse mistake (an EAR listed only in a profile became a copy of its aggregator), and only the
  end-to-end runs of all four variants showed it. **When the company names a shape, run every variant of it
  (main list or profile, same or another version), end to end.** The review found the case defect by running a
  tree: both reports said "not read by the build" above Maven's `Non-readable POM`. **A check that says what
  Maven reads compares paths the way the company's file system does.** Known, not fixed: a tree Maven itself refuses
  (aggregator and module with one groupId:artifactId:version in the main list) ends a full migration `build=ok`
  with 「자동 변환 실패」 first, because the restructure merges the EAR away; the WARNING lines of other readers
  (build extensions, dependency tree, the rewrite runner) still name the left-out pom; a ZIP whose entry names
  use `\` is refused at intake with the no-pom sentence (reproduced, not known to be a company case).

### A file the ignore rules hide is copied, not refused (2026-12-28, v2.1z-fo).
- The intake force-adds only ignored jars; any other hidden file of the upload is untracked. The normalisation
  copies such a source (its undo is a git reset: a moved untracked file would be lost) and accepts a hidden target.
  One odd file never stops the step.
