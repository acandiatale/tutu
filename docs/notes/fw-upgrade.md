# Framework upgrade

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### Framework projects get a third way: the framework upgraded in place (2026-11-29, v2.1z-cn).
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

### A generated root pom is not delivered when the run keeps the project's structure (2026-11-30, v2.1z-co).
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
  `aggregator_removed`; the report's name becomes the top pom's artifactId. Since v2.1z-em the top poms are counted without the
  modules only profiles list (`docs/notes/restructure.md`), so `APP/pom.xml` plus its profile modules is a
  single top pom; after the removal the profile lists that intake set aside are put back, and a tree with
  set-aside lists loses its generated root also at a dry run or a run that ended before its first plan step.
  Rules that are easy to break:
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
  are both made applications (a jar `DEV` would become a war). Since v2.1z-es (2026-12-22) the antrun shape is
  normalised before the upgrade (`docs/notes/restructure.md`, the follow-up of the normalisation entry); the
  other layouts stay open. The user will send the directory layouts in one
  go. Lessons: when a step removes or renames something at the end of a run, list every reader and every tool
  call that comes after it before writing the step (one independent reviewer found the lost inventory by
  running the same tree with the file kept); a fixture's report read top to bottom by its author found five
  false lines that 13,000 green tests had not.

### The framework upgrade flow has the two Tomcat safeguards, through one implementation, and a generated safeguard is judged by its bytes (2026-12-08, v2.1z-di).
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

### A framework project is upgraded by default, and the upload card asks first (2026-12-08, v2.1z-dj).
- **A framework project is upgraded by default, and the upload card asks first (2026-12-08, v2.1z-dj).** The
  user after the demo: "선택 안하고 그냥 접수하면 default 동작으로는 프레임워크 업그레이드로 돌면 되고", with a
  예 / 아니오 question under the project name and the picker only after 예. `framework.mode` defaults to
  `upgrade`; the fallback to `reduced` on a server without the upgrade way is untouched. On the page
  of that time (its three cards replaced the question: web-ui.md, "The page is a workspace") 아니요 or no answer sent NO `framework_mode`: the
  answer is a gate for the picker, not a statement the server acts on (the server finds the framework by
  itself). Contract `docs/INTERFACES.md` "v2.1z-dj". Rules that are easy to break: answering 예 alone must
  give the server's default way (the picker always holds that way and pre-selects it); until 예 the notice
  at the top speaks conditionally (「… 프레임워크를 쓰는 프로젝트는 …」); the answer word is 「아니요」. For the
  company: switch `upgrade.enabled` / `convert.enabled` on again after the demo and drop the hand-edited
  `hidden`. **Lesson:** the page was checked by the PM in a real browser (Playwright) and by a reviewer with
  one; the node-run page tests alone had passed with the "예 sends another way than the default" defect in.

### The framework upgrade keeps the XML's transaction declaration when several transaction managers exist (2026-12-09, v2.1z-dt).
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

### The wall between the upgrade's parts asks the parts where an imported file is (2026-12-14, v2.1z-dz).
- **The wall between the upgrade's parts asks the parts where an imported file is (2026-12-14, v2.1z-dz).** A real
  run on a framework project of the company shape (no root pom, `APP/pom.xml` aggregating `../DEV`; `DEV` a war
  with `<sourceDirectory>src</sourceDirectory>`, `warSourceDirectory` `WebContent`, `webResources` copying `src` to
  `WEB-INF/classes`) stopped before writing anything: `framework upgrade failed: the generated <Name>Application.java
  would import classpath:dispatcher-servlet.xml, which does not exist after the upgrade (+2 more)`. Reproduced on a
  made-up project of that shape, with and without `UpgradeOptions.generated_root`: one problem per moved context
  file. The plan was right (class under `DEV/src/...` from `_source_dir`, context files moved to
  `DEV/src/main/resources` from `_resource_roots`); `check_result` found the class's module by cutting its path at
  the text `/src/main/java/` (none: the tree root) and looked under the literal `src/main/resources` there. Now
  the pipeline records the resource roots of every application class it writes (`UpgradeResult.app_resource_roots`)
  and the wall looks there; the record is believed only when the innermost module row holding each recorded
  root is the class's own module (the innermost row holding the class, row paths normalised; a nested child's
  folder does not count), otherwise (or with no record) the
  wall takes that module's roots through the same `_resource_roots`. For a result the pipeline made, under the
  default rules, both answers are equal (a test pins it). Tests: `tests/fwupgrade/test_source_dir_layout.py` (the wall passes on
  the shape, a really missing import and a file only another module has still stop it; an integration test builds
  `APP/` offline, runs `java -jar` on the war and gets the JSP through the dispatcher). Rules for later work:
  (1) **The wall asks the parts, it never repeats their rules.** A fact the wall needs travels in the result record;
  a folder name or a second derivation in the wall drifts from the part the next time the part learns a layout.
  (2) **Every upgrade feature is tried on a module whose pom sets `sourceDirectory`** (and a `WebContent` web
  root), not only on the Maven default layout; until this run no `tests/fwupgrade` test did.
  Found and not built (decisions for the PM): `_resource_roots` follows the rules only, never the pom's
  `<build><resources>`, so on a pom that declares `<resources><directory>src</directory>` the moved files land
  in the war under `WEB-INF/classes/main/resources/`, the build passes and the application does not start
  (measured); a context file in `src` (reached at run time through `webResources` or `<resources>`) is called
  `outside-module`, which makes the context "not complete" and keeps the datasource and core beans in the XML;
  with `webResources` copying `src`, the moved files are packaged twice (`WEB-INF/classes/` and
  `WEB-INF/classes/main/resources/`).

### A step after the upgrade reads the layout from the pom or the upgrade's record (2026-12-14, v2.1z-ea).
- **A step after the upgrade reads the layout from the pom or the upgrade's record (2026-12-14, v2.1z-ea).** After
  the wall fix of v2.1z-dz the WHOLE upgrade run was measured on a made-up project of the shape a real run had
  stopped on (no root pom, `APP/pom.xml` aggregating `../DEV`; `DEV` a war with `sourceDirectory` `src`,
  `warSourceDirectory` `WebContent`, `webResources` copying `src` to `WEB-INF/classes`). The run ended `exit=0
  build=ok`, the result started with `java -jar` and answered through the dispatcher, and the reader was still
  told four wrong things: the packaging check called the `web.xml` the upgrade had removed on purpose missing
  (first item of the hand-over); the bean step looked for project classes under `src/main/java` only and asked the
  LLM with "(none found in the project's sources)"; a context location it could not resolve was a bare count in
  English and absent in Korean; the hand-over's properties rows named a moved context file by its old path and
  old line numbers. None of the four exists on the Maven default layout, which is why no test saw them. Fixed in
  three parts (contract `docs/INTERFACES.md` "v2.1z-ea"): the packaging check follows the file the upgrade removed
  and replaced; the bean step takes the module's source folder from the pom (`build/sourceDirectory`, else
  `src/main/java`) and names unresolved locations in both reports; the upgrade's record gains `moves` (from/to
  pairs) and the hand-over names the file where it is now. Fixture `fw-upgrade-eclipse` (the measured project;
  `expected.json` asserts the fixed run). Rules for later work:
  (1) **A step that runs after the upgrade reads the layout from the pom or from the upgrade's record, never from
  the default folder names.** `src/main/java`, `src/main/resources` and `src/main/webapp` are defaults of Maven,
  not facts of the project; a literal of them in a later step is a defect on the first project that sets
  `sourceDirectory` or `warSourceDirectory`. One resolver per fact, shared by every reader (the source folder:
  `sbmig/fwupgrade/modules.py` `source_dir`, which replaced the upgrade's two private copies).
  (2) **Every upgrade-way feature is run once, whole, on the fixture whose pom sets `sourceDirectory`**
  (`fw-upgrade-eclipse`), not only tested in its own part: the wall fix of v2.1z-dz was right and complete for the
  wall, and the four defects above were in the steps after it, visible only in the report of a whole run.
  Left open (one later increment): a `classpath:` file in a folder the pom puts on the classpath (`webResources`,
  `<build><resources>`) is `outside-module`, and on a pom with `<build><resources>` the moved context files land
  at a sub-path; the moved files are packaged twice with `webResources` copying `src`.

### A framework `<classifier>` stays only when the new version has that jar (2026-12-22, v2.1z-eo).
- **A framework `<classifier>` stays only when the new version has that jar (2026-12-22, v2.1z-eo).** A company upgrade run failed at the final build with Maven's HTTP-repository blocker naming the
  framework's core artifact at "the new version plus one more word". The word was the as-is pom's `<classifier>`:
  the company declares every framework module with a classifier, the as-is line is published only as classifier
  jars, and the new line only as jars without one. P2 raised `<version>` and never looked at `<classifier>`, so
  Maven asked for `<artifactId>-<new>-<classifier>.jar`, which no repository has, went on to the HTTP repository
  the pom names, and printed the blocker. The blocker was not the cause (build-and-llm.md, v2.1z-ah); the missing
  file was. Rule P2c (`pomplan._classifiers`, `docs/FW-UPGRADE.md` section 4, contract `docs/INTERFACES.md`
  "v2.1z-eo"): a family dependency with a classifier that ends at the target is asked for in the repositories
  (`RepositoryLookup.jar_state`: found / absent / unreadable, HEAD only, nothing downloaded). The classifier jar
  exists: kept. Absent in every repository that all answered, and the plain jar exists: the `<classifier>` element
  is removed and named (`CLASSIFIER_REMOVED`). Anything else: kept and named with the file the build will ask
  for (`CLASSIFIER_KEPT`, reasons `not-checked`, `no-plain-jar`, `unresolved`). What the work showed:
  (1) **Maven manages a dependency by groupId, artifactId, type and classifier.** The management entry P2 wrote
  for a family dependency without a version was plain, so for a dependency with a classifier it managed nothing
  and the dependency stayed on the outside parent's old version, silently. The real-Maven test of the new rule
  showed it; P2 now writes the entry with the dependency's own key. (2) "Absent" is said only when every
  repository answered; one that does not answer keeps the classifier and names the file, because removing it on a
  guess would break a project whose classifier jar does exist. (3) A dependency without a version is decided
  with what gives it the target version: the same-key management entry of its chain (both lose the classifier),
  or the framework's own parent outside the tree. Each shape has a real-Maven test: the tree resolves after the
  removal and Maven names the classifier jar without it. (4) From the review: the lookup builds a URL and a local
  path from pom values, so a coordinate with a character outside `A-Z a-z 0-9 . _ -` is never asked
  (`unreadable`); "already at the target" means the same version TEXT, because another spelling of an equal
  version asks for other file names; a repository that refuses (401, 403) has answered, and the wording says so. Not done: a classifier in plugin configuration
  (`artifactItem`); a real repository manager's answer to HEAD. **Rule: when an edit changes one coordinate of a
  dependency, ask what else is in the file name Maven will request (classifier, type) and by which key Maven
  manages it, and prove the result with Maven.** The classifier value is company data: tests use `legacy`.

- **Follow-up the same day (v2.1z-eq): a listed classifier is removed without asking.** After the push the
  company's poms still asked for the classifier jar: at the company the repositories do not give the clean
  "classifier jar absent, plain jar found" answer the rule waits for (the cause was not seen; the lookup keeps on
  doubt by design). The user: the classifier is a habit of the teams' uploads, "임의로 다 때도 되지 않나? 나중에
  프로젝트들이 필요하면 붙이면 되니까". Built for the framework family only: `upgrade.drop_classifiers` lists
  classifier texts that P2c removes without a repository request (`configured: …`). NOT built for other
  dependencies: where sbmig does not change the version, the classifier jar may be the only jar the repository
  has, and removing it breaks a build that passes today; the plan for those is a zero-LLM try when the build
  cannot find `g:a:jar:<listed classifier>:v` (wait for a failing run). **Rule: a rule that waits for a clean
  answer from an outside service needs an operator's switch for the case the service never gives it.**

### A framework declared under another group id moves to the framework's own (2026-12-22, v2.1z-ep).
- **A framework declared under another group id moves to the framework's own (2026-12-22, v2.1z-ep).** A company upgrade run stopped with "the newest release … is below upgrade.min_version". The project
  declares the framework's core under a team's own group id (the team re-uploaded the jar; the user: about 30
  systems do this, some also for open-source libraries), and sbmig read the framework's group id from the project
  and asked the repository for exactly that `g:a`. The business owners confirmed that the library under the
  framework's own group id is the official one and every other group id is a system's upload; the user's order:
  "관련 라이브러리들은 전부 … 그룹id에서 찾아오도록만 하자". Rule P2g (`docs/FW-UPGRADE.md` section 4, contract
  `docs/INTERFACES.md` "v2.1z-ep"): with `upgrade.group_id` the family is recognised under the declared and the
  configured group id, releases are looked up only under the configured one, and the plan moves the declarations
  there with the version (`pomplan._move_groups`, item `GROUP_CHANGED`, count `groups_changed`). Empty setting =
  byte-identical. What the work showed: (1) the lookup key and the pom text must move together: a target found
  under one group id and written under another asks Maven for a jar that does not exist; (2) everything that
  recognises the family by group id (P2c's jar lookup, the raised-modules count, the parent rule) had to learn the
  second group id, so the implementer listed every use of `fw.group_id` and `member(`; (3) the refusal sentence
  named a version comparison and not the cause, and the user asked what it meant: it now says which coordinates
  the project declares; (4) the review (real runs on mixed trees) found three defects of the first cut: a family
  module under the team's group id beside a core already under the official one was not family; a moved
  `<exclusion>` let the old jar back in, because an exclusion names what the OTHER pom declares, so it is never
  edited; deleting the "duplicate" after a move dropped a compile declaration and kept a test-scoped one, so a
  duplicate goes only when the other declaration covers it. Not done: a library that itself depends on the old coordinates still brings the old jar (both cores in the
  artifact, nothing reports it); a general rule for other libraries under a team's group id (the plan: identity
  from the jar's own `pom.properties`, a same-jar check, coordinates changed at intake; wait for a failing run);
  a `framework.artifacts` pattern that names group ids. **Rule: a
  version looked up for an artifact is only as good as the coordinates it was looked up under; say them in the
  sentence that refuses.** The group ids are company data: tests use `com.example.sys` and `com.example.fw`.

### The upgrade's start class sits in the root package and scans only the generated package (2026-12-24, v2.1z-fh).
- **The upgrade's start class sits in the root package and scans only the generated package (2026-12-24, v2.1z-fh).**
  Real users of the result, relayed by the user: "@SpringBootApplication이 src/main/java/com/xxx/아래로 만들어졌으면
  좋겠대 … 스프링부트 시작 클래스는 루트에 위치하는게 맞지". The class was in `<group id>.boot` on purpose (a package
  that neither is nor contains a package of the project, so that component scanning reads nothing the classic context
  did not load). Contract: `docs/INTERFACES.md` "v2.1z-fh", `docs/FW-UPGRADE.md` section 9.
  **What it is.** Two packages where there was one: the start class goes to the root package
  (`skeleton.root_package`: the group id's package when the project's packages are under it, else the longest package
  they share, else the group id's package), the generated classes (registrations, Tomcat safeguards, the bean step's
  configuration classes) stay in `<group id>.boot`, and the start class says
  `@SpringBootApplication(scanBasePackages = "<that package>")`. The bean step reads the scanned package from that
  literal and writes there.
  **Rules.** (1) **Where a generated class sits and what it scans are two decisions**: the first is for the reader
  (convention), the second is behaviour; a request about the first is met without touching the second, and the proof is
  the started application before and after (bean names, aliases, references, values, mappings), not the build. (2) **A
  configuration class in a package nobody scans builds and loads nothing**: whoever writes a class for the start class
  to find asks the start class where it looks (`AppClass.scan_package`), and does not write when that cannot be read.
  (3) Boot's auto-configuration package follows the class, not `scanBasePackages`: with a Boot starter that looks for
  the project's classes under it (measured: `mybatis-spring-boot-starter`, one `@Mapper` bean more) the bean set
  grows. It is named, not prevented: `@AutoConfigurationPackage` would be one more unusual line on a class the users
  want to look usual, and whether it replaces or adds is not measured. (4) The full migration and the conversion
  already used the project's base package: only the upgrade changed.
  **Verification.** Ten `fw-upgrade-*` fixtures on real Maven as expected; `fw-upgrade-basic` and
  `fw-upgrade-beanjava` built before and after and started: 225 / 225 and 181 / 181 beans, equal apart from the start
  class's own package.

### In an upgraded run the fix loop keeps the framework under its own group id (2026-12-28, v2.1z-fq).
- **In an upgraded run the fix loop keeps the framework under its own group id (2026-12-28, v2.1z-fq).** Company run,
  told by the user: the company repository holds the framework under many group ids (teams uploaded old versions under
  their own), and the upgraded version is published under one. The pom plan had moved the declarations; then an answer
  of the LLM named the core artifact under a team's group id at the upgraded version, Maven could not find it, and the
  LLM answered that the team must publish it. Contract: `docs/INTERFACES.md` "v2.1z-fq".
  **What it is.** `BuildFixLoop._official_groups` moves what an attempt added to `upgrade.group_id` before the rebuild;
  the pre-try `sbmig-framework-group` moves a declaration of the project that Maven could not find; when only a pom
  outside the project declares it, the LLM gets that as a fact.
  **Rules.** (1) **The group id the upgraded framework is published under is a setting; the LLM is never trusted to
  remember it**: what it writes is corrected, not explained to it in one more prompt sentence. (2) Move only what was
  confirmed: the same artifact id under the official group id at the upgraded version, from a jar that was read or a
  repository listing; a lookup that failed confirms nothing. (3) What the attempt did not write is not its business:
  an older declaration under another group id that builds stays.
  **What not to do.** Do not edit an `<exclusion>` (it names what another artifact brings, under the old group id), the
  property a groupId was written with (others may use it), or a pom outside the project. Do not run this without an
  applied upgrade: the old versions really are under the other group ids. Do not change how other missing artifacts
  are triaged.

### An old framework build under another name is recognised by its classes (2026-12-28, v2.1z-fs).
- **An old framework build under another name is recognised by its classes (2026-12-28, v2.1z-fs).** Teams uploaded old
  generations of the framework under their own group ids and under other artifact names (a bare `example-fw`,
  `example-fw-security`). The same-name rule needs `<official>:<same artifactId>`, so such a jar stayed, compiled
  against javax, and the run ended as an owner decision. The user refused a table of names per project ("then it is not
  an agent"). Rule P2h (`docs/FW-UPGRADE.md` section 4, contract `docs/INTERFACES.md` "v2.1z-fs"): the plan reads the
  class names of the old jar and of the official jars at the target, and declares the official artifact that holds most
  of them when at least half are there.
  **Rules.** (1) **The name only makes a jar a candidate; its classes decide.** (2) A jar that was not read decides
  nothing, and without the core's classes nothing is replaced. (3) A replaced key leaves the family for the rest of the
  plan (`Framework.replaced`, `member`): a new step that recognises the family must ask `member`, not `name_matches`.
  (4) What is written must resolve: a use only an outside pom manages gets the literal version, because that pom
  manages the old coordinates, and a removed duplicate passes its wider scope on.
  **What not to do.** Do not add a table of old names. Do not edit an `<exclusion>`. Do not lower the share to catch a
  jar whose packages were renamed: too few common classes is what another library looks like.
