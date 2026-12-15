# Framework conversion

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### Framework projects get a second way: conversion into a generated Spring Boot project (started 2026-11-27, v2.1z-cl: the converters; wired into a run by v2.1z-cm, next bullet).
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

### The conversion is part of a run (2026-11-27, v2.1z-cm; the bullet above describes the converters).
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

### A conversion tells what the source `web.xml` declared and the generated project does not have (2026-12-08, v2.1z-dm).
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

### The conversion carries the project's own classes, libraries and context beans, and names the rest (2026-12-08, v2.1z-do; part 1 of the answer to the user's request).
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

### The classes a conversion left for using the framework are rewritten by the LLM, and their beans come back (2026-12-09, v2.1z-dp; part 2 of the answer to the user's request).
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

### A chosen conversion converts a framework project that has none of the framework's files, and a project without a root pom (2026-12-09, v2.1z-dq).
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

### The port shows the LLM what the framework members a class uses hold and do (2026-12-11, v2.1z-dw).
- **The port shows the LLM what the framework members a class uses hold and do (2026-12-11, v2.1z-dw).** The user, reading the files of a converted company project: a framework util's separator constant
  decompiles to `"|"`, and the class the LLM rewrote tokenises with `","` ("이건 <이름>쪽 프로젝트면 해당 class 파일을
  던져주고 decompile해서 보라고 알려줘야하나?"). The port's LLM has no tools, and the prompt held only `javap
  -public` signatures: no constant value, no body. The rewrite compiled, so nothing caught it. Now sbmig reads
  the framework's class files itself: constants with their values in the signatures (`javap -public
  -constants`), the bodies of the framework members the class uses as `javap -c` bytecode
  (`sbmig/port/members.py` `used_members`), rule 6 of the prompt (shown facts are reproduced exactly; one
  assumption line per used member that is not shown), the labels of the members that could not be shown in the
  record (`members_not_shown`) and one line for them in both reports. Settings `convert.port_bodies` (true) and
  `convert.port_bodies_max_kb` (24); no company setting changes. Contract `docs/INTERFACES.md` "v2.1z-dw",
  rules `docs/FW-CONVERT.md` 3.9, operators `agent-doc/21-framework-port.md`. Measured with real models on a
  made-up framework (answers compiled WITHOUT the framework jar and run against the original; `docs/PLAN.md`
  Status 2026-12-11): the prompt before 3 of 8 behaviours (every run wrote `","`), a stricter rule alone 2 to 3,
  constant values 4 to 5, values and bytecode 8 of 8; with the built modules on a harder sample 11 of 11 in
  all eight runs against 1 to 2 of 11. Rules that are easy to break:
  (1) **A wrong fact shown as a fact is worse than an honest "not shown".** A member is shown whole or named
  after `Not shown:`: never cut, never shown from text that cannot be proven. Whoever adds a case decides which
  of the two it is; "show what we have" is the wrong default.
  (2) **A string's value comes from the class file, never from what `javap` prints.** `javap` trims trailing
  blanks from every line (`""` and `" "` print the same), escapes differently from version to version (JDK 8
  prints a backslash raw, so a JDK 8 `javap` is not asked for constant values at all), and under `LC_ALL=C`
  prints Korean as `?` without the three options of `UTF8_OPTIONS`. The value is the constant-pool entry at the
  index `javap` names. The rendering is ours (one Java literal form; a character that looks like a blank or
  like nothing is `\uXXXX`).
  (2b) **A class is shown from proven text or not at all, and it is checked BEFORE `javap` sees it.** `javap`
  prints the SourceFile name and member names raw, so a class file can put lines of its own into the output
  (a second checksum line, a made-up method). The class file is read first and must hold no control character
  in text `javap` prints raw; a child's output is believed only when every class in it carries the checked
  bytes' checksum at its fixed place in the header and the class file's members in order; a member's NAME
  comes from the class file, the printed header is display text. Anything else is one label `Simple.*`. Never
  parse a tool's output of untrusted bytes and then look for the proof inside that same output. It is a guard
  against accidents and known tricks, not a proof against a determined author of a class file.
  (3) **The jars and the source are uploaded input.** One deadline for the whole call, checked in every phase;
  scans linear in what they read; caps on jar size, entry count, child output and children; no exception out
  of the module; an exception or an empty result in the step means "no section", and the class is asked all
  the same.
  (4) **Nothing changes where nothing is shown.** `members == ""` and mode `adapt` give the user message of
  v2.1z-dp byte for byte (pinned by hash); the report line and the record key exist only with labels (every
  golden unchanged); `convert.port_bodies: false` calls nothing and logs nothing. The port's settings live
  under `convert:`, not `framework:`.
  (5) **This is not a behaviour check.** The rewritten class is not run against the original; the bodies make a
  faithful rewrite likely, not proven. No decompiler, no bodies in mode `adapt`, the fix loop or the bean-java
  step; a framework jar that exists only as bytes from the repository gives neither signatures nor bodies.
  **Lessons:** the measurement BEFORE building chose the design: constants alone and a stricter rule alone did
  not reach half, so the bytecode was built. The first build proved "same string" by emulating `javap`'s
  escaping and fell back to `javap`'s text for the whole class on one mismatch; the reviewer who STARTED it
  showed that an apostrophe or an emoji anywhere in a class turned `"| "` into `"|"` in every method of it,
  all counted as shown: the increment's own defect, one level down. Do not emulate another tool's output to
  prove equality: prove identity (a checksum) and read the value at its source. A fallback that keeps showing
  is the dangerous kind. Two facts of my contract were wrong and were found by the implementers measuring
  instead of believing: "a blank prints as a blank" (`javap` trims it) and the settings' section. The same
  review found the source scan quadratic (57 s against a 2 s deadline on a 200 KB hostile source) although
  the contract said linear: a bound that is stated is not a bound until a hostile input is timed against it.
  The second pass then forged the checksum line through a SourceFile name with line breaks: the proof was
  read from text the class controls. And the fix of THAT (a class-file pre-check) held a quadratic scan the
  PM found by timing a hostile class (131 s, then 0.18 s): every round's worst defect sat in what the round
  before had added, so a fix that adds a parser gets its own hostile timing before it goes back to the
  reviewer. The third pass moved a body under another method's name through a `Signature` (the header line
  is built from it) and showed that the byte-pair shortcut for unknown attributes hid an honest class of 120
  annotated methods: after three such rounds the answer was to stop reading facts from the printed text at
  all (names by position from the class file) and to parse the annotation structures instead of guessing. A defence against hostile input also costs honest input: measure on real jars how many classes
  the check now refuses (here 6 of 10,215 classes of four plain Java libraries) before accepting it.
  And even the prompt before told the truth in its own way: the models wrote an assumption line for the
  separator they guessed. The report already carried the warning; nobody had been pointed at it.
  **Corrected the same day (v2.1z-dx): the readers were right and nothing reached them.** The user sent the
  report of the real conversion: the LLM had guessed even return types. Three silent facts of the code: the
  framework jar was looked for in the local repository only as `<a>-<v>.jar`, and the company's poms declare
  the framework's modules with a `<classifier>` (a fact that stood in my own notes since 2026-11-26); the step
  read `build.java_home` only, although Maven falls back to `JAVA_HOME`; and no log line, record key or report
  line said that the port had asked without any fact of the framework. Rules: (6) a jar the local repository
  holds under the classifier a pom declares is a FILE THE PORT MAY READ (`FrameworkTypes.classifier_jars`),
  never evidence for which packages are the framework's (a classifier jar is a variant: tests, sources);
  nothing about the carry changes. (7) Coordinates from a pom are untrusted when they become a path: a
  groupId that starts with a dot made `local_repo / g.replace(".", "/")` an absolute path (review found it in
  the new lookup AND in the plain-jar lookup that had fed `javap` since v2.1z-dp). (8) A run that read nothing
  says so in three places: `framework port: framework jars on disk=<n> javap=<found|missing>`, `facts_unread`
  in the record, one line at the top of the port section of both reports; a run that read the jar keeps every
  byte. (9) A requested type that no jar holds is NAMED (`Simple.*`), like a type that cannot be shown: the
  reviewer followed one such class to the end and found the prompt saying "not available" and both reports
  saying nothing, the very silence this increment was for, one case over. Still silent, and written as a
  limit: a `javap` failure or timeout for a class, and labels with `convert.port_bodies` off. (10) What the
  readers are asked for must be CLASS names: the carry's scan hands over imports as written, and a static
  import (`Type.MEMBER`, `Type.*`) or a package wildcard is no class; `resolve_types` turns it into classes
  of the jars ONLY on evidence in the source's own import lines, and a doubt means the name is not taken. Its
  first build decided by the jars' class lists alone and the reviewer showed three wrong facts within
  minutes (an absent nested type became its outer class; a wildcard took a framework class where the source
  meant the project's own class of that name, or a field of that name): a fix for "nothing shown" is where a
  wrong fact gets in, so rule (1) is checked again on every such fix. The carry's scan stays as it is. Not built:
  downloading a jar no file holds, guessing a version the tree cannot resolve.
  **Lesson:** v2.1z-dw was measured on a made-up framework whose jar lay where the code looked, reviewed three
  times for hostile class files, and shipped without one question: does the company's jar reach the reader?
  When a feature reads something from the user's environment, trace the path from that environment's known
  shape (my notes had it) to the reader's input before building the reader, and make "nothing was read" loud
  from the first version. The border test of this increment starts at a pom, not at a jar path.

### A framework jar that no file holds is fetched from the build's repositories into the run folder (2026-12-14, v2.1z-dy).
- **A framework jar that no file holds is fetched from the build's repositories into the run folder (2026-12-14, v2.1z-dy).**
  The report that led to it: in the real environment the project declares every framework module with a
  `<classifier>` and a version held in the tree, the repository holds only `<a>-<v>-<classifier>.jar` (no pom, no
  plain jar), and the converting machine's local Maven repository does not hold that version at all. A conversion
  never builds the original project, so its local repository holds the framework only by accident: v2.1z-dx's
  classifier lookup found nothing there, the run said `framework jars on disk=0` / `facts_unread: no-jar`, and
  every rewrite rested on the source alone. The fact that decided the shape: the repository lookup the conversion
  already used (`RepositoryLookup.jar_bytes`, the build's repositories through the settings' mirrors) ALREADY took
  a classifier, and nobody passed one; it also kept no file, and the port's readers read only files. So: no Maven
  call (`dependency:get`) and no resolution of the original's whole dependency set, which would make the
  conversion depend on an old tree resolving; only the framework's own jars, the plain one and the ones under a
  classifier a pom declares, asked through that lookup (`ConvertOptions.jar_file`, `framework_types(...,
  jar_file=)`, the closure of `sbmig/loop/orchestrator.py` `_carry_options`), on whenever `convert.port` is on.
  Contract `docs/INTERFACES.md` "v2.1z-dy", rules `docs/FW-CONVERT.md` 3.8 ("The framework's jar files"),
  operators `agent-doc/21-framework-port.md` 3. Rules for later work: (1) a jar fetched only so that sbmig can
  READ it lives in the run folder (`<run dir>/convert/fwjars/<g>/<a>-<v>[-<classifier>].jar`), never in the local
  Maven repository, which belongs to the builds; (2) a fetch is logged whether it worked or not, one INFO line
  per jar (`framework conversion: <file> fetched from the repository for the port (<n> bytes)` / `… not fetched
  for the port (<why>)`), never with user info or a credential; (3) bytes from a repository count as a jar only
  when they are a zip (a repository manager may answer an HTML page with status 200); (4) coordinates and
  classifiers from a pom are checked again where they become a path, inside the run folder (ASCII coordinate
  characters only, the group's first segment no Windows device name, no link followed, reuse only under the exact name); (5) count ASKS, not
  only writes: per run `FW_FETCH_MAX_ASKS` 120 lookup calls, `FW_FETCH_MAX_SECONDS` 180 s inside them, at most 8
  declared classifiers per `g:a`, `FW_FETCH_MAX_FILES` 60, `FW_FETCH_MAX_TOTAL_BYTES` 256 MB (review: 300 declared
  classifiers made 903 requests); (6) a name the local repository holds in any form is never fetched: the lookup's
  own local fallback follows links, and the review had a linked local jar come back "fetched from the repository". Still not done: a
  version the tree cannot resolve, a checksum check, the framework's packages from a classifier jar. Measured by
  the border test with the real lookup and the real settings shape (mirror `external:http:*,!some-id`, two
  `http://` profile repositories): both repositories collapse into the mirror, and Central (`https`) is outside
  the mirror and asked directly. `jar_bytes` skips an address that the version and pom lookups already marked
  dead for the run, but a jar download that times out never marks one, so where Central does not answer every
  jar request to it waits `build.repository_timeout_seconds` (per read: a slow server holds one request longer).
  The time cap covers only the fetcher's own lookup calls, not the carry's plain-jar request (as before this
  increment); one slow request is bounded only by the per-read timeout. Check this on the company PC first. The
  cap of eight classifiers and its note apply only when a fetch is possible (`jar_file` given), so the carry
  without it stays HEAD's value for value. Known gaps: the time budget is spent in artifact order (later jars get
  `out of time`), and a writer inside the run folder can swap the group folder at the open (no `dir_fd` form on
  Windows).

### The conversion carries the classpath files nothing names, or names them with a reason (2026-12-14, v2.1z-ec).
- **The conversion carries the classpath files nothing names, or names them with a reason (2026-12-14, v2.1z-ec).**
  A measurement started the result's war: the cache configuration, the logging configuration, a properties file a
  class reads itself and an XML a class loads by name were in neither the result nor the war, and the reports only
  said "a file a carried class reads by itself was not carried". The application ran without its named caches and
  in Boot's log format; the four files added by hand to the same war were all read. Code
  `sbmig/fwconvert/rescarry.py` (called by the context carry after the bean and properties files), knowledge section
  `resources` and four `limits` of `knowledge/fwconvert/context_beans.yml`, contract `docs/INTERFACES.md` "v2.1z-ec",
  rules `docs/FW-CONVERT.md` 3.8 "Other classpath files", operators `agent-doc/15-framework-conversion.md` 7, fixture
  `fw-convert-rootless`. Rules to keep:
  (1) **Every regular file of the project's classpath folders is carried, accounted for by another part, or named
  with a reason: none is silent.** Nine reasons (`resource:<why>`); a row cap per reason never hides the exact
  number; a folder skipped by its name inside a classpath folder is a row too. What Maven's resource copying never
  packages (its default excludes) is not a classpath file: neither carried nor named. The lists are the ones read
  from the jar of the library that copying uses, never written from memory (the first list held names Maven packages).
  (2) **A step that carries "everything else" must list what the other parts already took**, and take that list from
  the parts themselves (`pipeline.accounted_files`, the context carry's reached files, the datasource step's files),
  not from folder names. The datasource step's password file was the one the first prototype carried: its values had
  already gone to the generated settings. **A path another part took is taken at every folder that maps to it**
  (review: the password file's build-output copy reached the war). The datasource scan may name a stale twin, so
  the step holds back what looks like the password file, not only the named one: the same bytes, a key the
  settings took a secret from, the same path in another folder. A properties file a bean names is still carried,
  password included, by the properties carry.
  (3) **A "carry everything" step must not make a private classpath file a served one, nor give Boot a second
  configuration**: Boot's public folders (`static/`, `public/`, `resources/`, `META-INF/resources/`), the
  `application*` / `bootstrap*` names and the `META-INF` registrations are `excluded` rows. What stands at a target
  stays: never an overwrite or a merge, case folded, a file / folder clash included. **The classpath of a module is
  its resources and its classes**: a file at a class's package folder broke the build in review.
  (4) **The content of a carried file goes nowhere but the file**: rows, journal, logs and reports hold paths and
  counts; the values sentence of the reports covers these files.
  (5) **Measure a conversion's result by starting what it built.** The build passed before and after; only
  `java -jar` on the war showed what was missing, and a control (the files added by hand) showed it was only that.
  Still not done: a source folder named other than `src`, the pom's `<build><resources>`, a packaging check for the
  conversion, rewriting a carried logging or cache configuration for the target line.
