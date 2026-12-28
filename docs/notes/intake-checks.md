# Intake refusals and bundled jars

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### A Struts 1 project is refused at intake (2026-12-03, v2.1z-cz).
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

### A bundled jar with a hand-made file name is found in the repository by its name, and taken only when it is the same jar (2026-12-03, v2.1z-de).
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
- **Follow-up 2026-12-23 (v2.1z-ex): the jar FILE goes when the build takes the library from the repository.**
  The user: what Maven can bring is used from the repository and its file is deleted, what it cannot find is
  imported as it is; files that stay are packaged beside the upgraded library and reach the vulnerability scan.
  No flow deleted a bundled file before. The rule is not written per verdict or per pom form: after the final
  build passed, `sbmig/loop/jar_cleanup_step.py` asks Maven what each module resolves, removes the files with the
  same `groupId:artifactId`, rebuilds, and reads the rebuilt artifacts (the library once, in `WEB-INF/lib` or
  `BOOT-INF/lib`); what is not confirmed goes back, and a put-back that fails is the only case that changes the
  run's success. A pom that declares such a library `provided` did so because the file carried it: the scope goes
  with the file, or an external Tomcat loses the library (`lib-provided`). This entry's "only when every entry is
  equal" still decides which COORDINATES a hand-named jar gets. The review (a new agent that ran it) found what
  the contract had not thought of: Ctrl+C during the confirming build delivered the tree without the files as a
  success (the step caught `Exception` only); a classifier jar saved under another name went as the plain
  artifact and took its native library with it; a scope edit in a shared management entry changed another
  module's WAR. So: every interruption puts back first; a name is no proof (bytes are compared with the local
  repository's jar of the file's own version, and without that only the usual name counts); a scope is edited
  only in the declaring module's pom, and artifacts no removed file needed must keep their library lists.
  Before changing it: a file a pom names, a file served from the web root, a file whose put-back is impossible
  and a library resolved only for tests never go. `docs/INTERFACES.md` "v2.1z-ex".
  **The review of the same evening (2026-12-23, v2.1z-fg)** ran it on projects that use a jar in another way and
  lost three: a jar the program loads by path (`src/main/resources/…`, a `WEB-INF` folder other than `lib`), a jar
  in an EAR's `lib/`, a jar a distribution ZIP or a start script takes. The step had asked "does the build resolve
  this library?" and never "what was this file for?", and its guard compared deployables only. Now a file is a
  candidate only as a library of a web application (`packaged-elsewhere`, `not-packaged` keep the others, before
  any build), and the guard compares every artifact. Before changing it: a step that deletes asks what the file
  was for, and its check reads everything the build made, not only the artifact the step is about.
  The regression reviewer then built the delivered tree with a local repository that had never seen the
  artifacts, and two more files were gone: a jar in a `file://${project.basedir}/repo` folder, and a vendor jar
  installed by hand. "The repository has it" had been read from the local repository, which the run itself had
  filled from those very files, so the confirming build proved nothing. Now the origin is read from Maven's
  `_remote.repositories`, and without a remote origin the remote repositories are asked (`only-copy`,
  `project-repository`, `repository-not-asked` keep the file). Before changing it: a build on the machine that
  ran sbmig is no proof for another machine; prove a deletion with a local repository that never saw the file.

### A project whose web.xml runs Struts 1 is refused also without Struts code of its own (2026-12-15, v2.1z-ee).
- **A project whose web.xml runs Struts 1 is refused also without Struts code of its own (2026-12-15,
  v2.1z-ee).** A company project's `web.xml` registered `ActionServlet` with a `struts-config` init-param and its
  struts-config files mapped 162 actions, but no class or JSP of the project used Struts 1 (the mapped classes
  came from a library); the rule of v2.1z-cz called it traces and the run went on, although its Struts requests
  cannot work after the migration. The user: "스트럿츠 프로젝트는 실제 쓰이면 거절이 맞지". Now a tree is a Struts 1
  project also when a `web.xml` registers the Struts 1 servlet AND the struts-config files THAT servlet reads
  (its `config` / `config/<module>` init-params or the default file, under that `web.xml`'s web root) hold at
  least one action mapping (`Struts1Inventory.by_registration`, basis `registration`; the first way is basis `code`).
  Contract `docs/INTERFACES.md` "v2.1z-ee", fixture `struts1-wired`. Rules that are easy to break:
  (1) **A registration alone or mappings alone stay traces**, and so do mappings only in files no registering
  servlet reads (a backup `web.xml` does not link the live configuration), a named file missing from the tree (the
  sizing names it), test sources and a build dependency only.
  (2) **"Cannot tell" is never "traces"**: a file a registering servlet names that exists but cannot be read
  (over the read limit, an `OSError`), with no linked mapping, is `struts1-check-incomplete` naming the file; an
  unread file no registering servlet names changes nothing.
  (2a) **A `servlet-class` in CDATA is read** (entities are not resolved), and **no file is read through a link**:
  the walk skips linked files and folders, a named path is checked component by component.
  (3) **Every sentence about WHY it is a project is true for both ways** (hand-over line, sizing verdict, flag
  description, `en` and `ko`); the `code` way and every traces run keep their bytes. The record names the way
  (`Struts1Summary.basis`, journal `basis`), so no reader has to infer it.
  Tests: `tests/analyze/test_struts1.py`, `tests/loop/test_struts1_project.py`, `tests/report/test_report_i18n.py`,
  the fixture rows in `tests/fixtures/test_fixture_projects.py`.
  **Lessons:** "used by the project's code" was the wrong test for "in use": a framework can run a project from
  its configuration alone, with every class it calls in a library. And the review: a verdict that refuses a
  project must rest on the files the running thing reads, not on everything the tree holds (a backup `web.xml`,
  mappings in an unread file and a file behind a link had refused projects).

### The JDK's own `tools.jar` declared as a system-scope dependency is removed before the first Maven call (2026-12-24, v2.1z-fi).
- **The JDK's own `tools.jar` declared as a system-scope dependency is removed before the first Maven call (2026-12-24, v2.1z-fi).**
  The user, from a company report: "…systemPath for jdk.tools:jdk.tools:jar must specify an absolute path but is
  (a developer PC's JDK folder)/lib/tools.jar … 이거 버그인가?". Not a defect of sbmig's edits (the line is the
  project's own), but sbmig had no rule and its advice ("install the jar into Nexus") was wrong for a file of the JDK.
  Contract: `docs/INTERFACES.md` "v2.1z-fi"; hand-over `agent-doc/33-jdk-tools-jar.md`.
  **What it is.** `sbmig/analyze/jdk_tools_jar.py`: at intake, before the first Maven call that reads a pom, every
  system-scope `<dependency>` (the project's own or a plugin's) whose path ends in `tools.jar`, lies outside the project and names the JDK is cut from
  its pom by text span and committed; the copy built on `build.asis_java_home` gets it back as
  `${java.home}/../lib/tools.jar` when that JDK has the file; flag `jdk-tools-jar-removed`, journal `jdk_tools_jar`,
  one hand-over line.
  **Rules.** (1) **Measure which Maven call comes first and on which JDK before placing a pom fix**: the first call
  of a migrating run (the effective-pom capture) already runs on JDK 21 and already refuses the pom, so "make the path
  portable now, remove it before the transform" would have left that call broken. (2) **A path that is absolute on
  one OS is a model error on another**: Windows shows a warning for a missing system file, Linux refuses the whole
  pom; a reproduction on the Mac behaves like Linux. (3) **Edit a pom by text span when one element goes**:
  `PomEditor` changed unrelated bytes in 784 of 4174 poms tried; a pom that does not round-trip is not touched. (4)
  The as-uploaded build must still see what it was written for: the removal is undone only in that build's own copy.
  (5) Nothing is said about installing a JDK file into Nexus; what the JDK no longer has shows up as compile errors.
  (6) A plugin's own `<dependencies>` are a second place for the same declaration (antrun with `<javac>`): Maven
  refuses the fixed path there too, and there the put-back is NEEDED, since `<javac>` fails on JDK 8 without the jar.
  **Left.** Remediation-only runs (they edit nothing at intake); a declaration that arrives from a library's pom.

### A project file that sbmig only appends to is read as bytes, never as strict UTF-8 (2026-12-24, v2.1z-fk).
- **A project file that sbmig only appends to is read as bytes, never as strict UTF-8 (2026-12-24, v2.1z-fk).**
  A company run ended 2.5 seconds after its start: "내부 오류로 멈췄습니다: UnicodeDecodeError: 'utf-8' codec can't
  decode byte 0x9b in position 0", project type `unknown`. `Workspace.git_init` read the project's `.gitignore` with
  `read_text(encoding="utf-8")` to add its own lines (`target/` and the others); that upload's file was not UTF-8.
  **Rule.** (1) A file of the upload is never read with a strict codec on a path that has no `except`: what an
  upload holds is not ours to assume (cp949 text, UTF-16 from a Windows tool, a file a document security tool
  encrypted). (2) When sbmig only appends, it works on bytes: the original bytes stay, the lines are compared and
  written as bytes with the line end the file already uses (`Workspace._append_gitignore_bytes`). (3) The UTF-8 path
  was left exactly as it was, so the result of every project that worked before is unchanged.
  (4) The message of such a failure names no file: "position 0" and a start within seconds point at a file read at
  the very start of a run; `script.md` check 16 prints the last frames of the traceback from the run's log.
  **Left.** Other strict UTF-8 reads were not swept; the ones found on the start path read sbmig's own files.

### A pom the run changes the parent of is part of the run, and a pom the run does not touch is said so (2026-12-24, v2.1z-fl).
- **A pom the run changes the parent of is part of the run, and a pom the run does not touch is said so (2026-12-24, v2.1z-fl).**
  The user asked whether a batch folder with its own pom and sources, in no `<modules>` list, is skipped, then:
  "parent로 app/pom.xml의 아티팩트를 잡고있긴해! 얘도 별도로 마이그레이션을 해주긴 해야할거같은데!" and "아마 별도로
  도는 배치 어플리케이션이겠지!". The earlier decision to ignore an unlisted pom came from a batch pom that was
  commented out; a child of the aggregator is another case: the run rewrites its parent.
  **Rule.** (1) "Linked" between top poms is a dependency OR a `<parent>` that is a pom FILE of the tree (the
  relativePath Maven reads, equal groupId and artifactId, no contradicting version); doubt = not linked. (2) The plan
  by dependencies is made first and the parent links are added to it, so a tree without such a pom plans exactly as
  before; `intake.parent_linked_poms: leave` is the way back. (3) A joined pom never names the project. (4) A run
  that keeps the structure delivers no generated root, so its line must name every folder that builds on its own.
  (5) A tree with a top pom is not edited to list a module: there the unlisted pom is only named, and a child of a
  changed pom is told that it will not build as it is. (6) A report sentence is checked against the flow it appears
  in: a conversion carries such a folder's classes, so "not changed" would be false there and the line is not written.
  (7) Silence about a folder the run did not touch reads as "converted": measure what a run leaves untouched and say it.
  (8) Adding a module to a run can take away what the run could do before: a joined pom that compiled from
  `../../DEV/batch` became the second module building from outside folders, the normalisation takes one, and the
  framework run stopped (exit 3) where it had passed. Found by running a copy of the outside-sources fixture before
  the push, not by the tests. Such a pom is not joined (pom text: a `..` segment or a property defined with one,
  used by the child or by an inherited `<build>`), and a joined folder is never a normalisation candidate. Before
  widening what a run takes in, run the widest existing shape (outside sources, profiles) with the new module in it.
  (9) Maven 3.9 does not take a parent from the reactor when the relativePath does not point at it (measured:
  "Non-resolvable parent POM" offline), so a parent by coordinates alone is not the tree's file.
  **Left.** Joining in a tree with a top pom; a parent-linked pom that builds from folders outside itself; a dead batch whose parent is the aggregator now shows its build errors
  in the run (the line says to remove the folder, the setting switches the rule off).

### A doubt that is safe for one question is unsafe for the next one that reuses it (2026-12-28, v2.1z-fm).
  `is_pom_only` answers False on any doubt, which is right for rule 1 of v2.1z-ef (the pom stays in the count, today's
  behaviour). v2.1z-fl reused the answer to decide the join through a `<parent>`, where False means "build it": an
  aggregator that only defines a `..` property made every pom-only child (a dead batch, an EAR) part of the build.
  (1) The join asks with `paths=False`: a build folder element or a `..` segment is no doubt there, since
  `_reads_outside` already keeps a pom that builds from outside its folder out of the join. (2) Rule 1 keeps the
  strict question. (3) When no plan remains without the child, the strict question decides (the root is not taken
  away from a project that has one). When an answer is reused, check which side its doubt falls on in the new place.
  **Left.** The fallback shape; a pom-only pom naming `project.parent.basedir`; a script-only folder still joins; an
  EAR that depends on the WAR is linked by the dependency as before.
