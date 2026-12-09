# fw-convert-outside — a framework project without service XML and SQL file, sources outside the module, converted

The hard company shape (`docs/INTERFACES.md` "v2.1z-dq", parts 1 to 3), handled the conversion way. A pom declares
the framework core stand-in (`com.example.fw:example-fw-core:1.0.0`), but the team uses the framework its own way:
the tree holds **no service XML and no SQL file of the framework**, only plain Spring MVC code. Made-up names only
(`com.example.roster`).

As-is tree (no `pom.xml` at the upload root; layout as `company-outside-sources`):

* `APP/pom.xml`: `com.example.roster:roster-app:1.0.0`, `pom`, module `WEB`: the top pom the names come from
  (project `rosterApp`, package `com.example.roster.rosterApp`).
* `APP/WEB/pom.xml`: `roster-web`, war, no sources of its own: a custom `maven-compiler-plugin` execution
  `compile-dev` compiles `${DIR_SRC}` = `${basedir}/../../DEV/src` (properties `DIR_DEV` / `DIR_SRC`; Maven's
  `default-compile` is switched off), an antrun execution `assemble-dev` copies `DEV/public_html`, `DEV/config/web`
  and the settings of `DEV/config` into the WAR and jars the classes into `WEB-INF/lib/roster-dev.jar`.
* `DEV/src/com/example/roster/`: two `@Controller` classes (`web/MemberController` with a `javax.servlet` import,
  `web/TeamController`), a `@Service` (`service/MemberService`), a utility (`util/NameUtil`), a value object
  (`vo/MemberVO`) and the bean class `support/RosterSettings`: six classes without a framework type, carried;
  `support/BadgePrinter` (`FwStrings`) and `support/HealthProbe` (`FwResult`) use the framework: left by the carry,
  then rewritten by the port step from `replay/llm-002.json` / `llm-003.json` (`replay_role port`, match
  `^port: <FQN>$`) and their beans put back.
* `DEV/backup/src/com/example/roster/util/NameUtil.java`: a backup copy with another body (`OLD-BACKUP`), outside
  the folder the compiler execution names. Because `APP/WEB/pom.xml` compiles `DEV/src`, the carry reads nothing
  outside the declared folders: the backup copy is not read because the pom names the source folder. What it proves
  is that the inference of source folders is a fallback: were it run, the backup would be a `duplicate` row; it is
  never looked at, no row, `convert/carry.json` and `report.json` do not name it, and the result's `NameUtil` is the
  `DEV/src` one (all pinned in `expected.json`).
* `DEV/config/applicationContext.xml`: a placeholder over `classpath:connection/db.properties` and
  `classpath:roster.properties`, a component-scan of the service package, the H2 datasource from
  `connection/db.properties` (made-up password `roster-example-only`: nothing the conversion generates or records may
  hold it; the carried copy `rosterApp-boot/src/main/resources/connection/db.properties` is the project's own file
  and keeps it byte for byte, as the hand-over item `[DATASOURCE_PASSWORD]` says), the
  beans `rosterSettings`, `badgePrinter`, `healthProbe`. `DEV/config/web/web.xml` (root context
  `classpath:applicationContext.xml`, dispatcher `roster` on `*.do` with `/WEB-INF/roster-servlet.xml`) and
  `DEV/config/web/roster-servlet.xml` (component-scan of the web package, view resolver) lie outside any `WEB-INF`.
  `DEV/config/web/web.xml` is the tree's ONLY `web.xml` (there is no `WEB-INF/web.xml` anywhere, and `APP/WEB` has
  no module copy): a `web.xml` outside every `WEB-INF` is read only when no regular one declares something and the
  rules of before find no root context (no `applicationContext.xml` at a classpath root or in `WEB-INF`), so it must
  stay the only one for the fixture to show that path.
* `DEV/public_html`: `index.jsp`, two JSPs under `WEB-INF/jsp/`, `css/roster.css`, `js/roster.js`: a web root by
  its `WEB-INF` child, found
  as a fallback because no listed web root (`WebContent`, `webapp`) holds a screen file; it is a root by its path.
* `DB/` (a schema file), `STATIC/` (a page and a stylesheet of the web server).

The as-is tree builds with JDK 21: `cd APP && JAVA_HOME=<a JDK 21 home> mvn -q -DskipTests package` (after `fixtures/libs/install.sh`) makes
`APP/WEB/target/roster.war` with the classes in `WEB-INF/lib/roster-dev.jar`.

## Expected sbmig outcome (`expected.json` → `expect`; measured with real Maven)

`sbmig.e2e.yml` sets `convert.force: always` (the fixture runner passes no `--framework-mode`, so the way is only the
server's default: journal `framework_mode` with `chosen: false`). Intake converts the tree anyway: journal
`framework_converted` with `forced: true`, `names_from` = `top pom APP/pom.xml`, project `rosterApp`, services /
mappers / statements 0, datasource `configured:h2`; flags `framework-converted`, `convert-forced`,
`own-code-carried`, `own-code-left`, `webxml-not-carried`, `own-code-ported`. `${DIR_SRC}` resolves, so `DEV/src` is
a declared source root: the carry takes its six plain classes (`convert_carry`: 6 classes, 2 libraries, 1 context
file, 2 properties files, `class:uses-framework` 2, `class:not-scanned` 2: the two controllers, whose scan was in
`roster-servlet.xml`, a web context that is not carried). The context XML and both properties files are found by
their declared paths (three `taken for … by its path` lines), `DEV/public_html` is a web root (3 JSPs, 3 static
files, 2 new page controllers), `DEV/config/web/web.xml` gives 4 `web.xml` rows; `STATIC/css/common.css` lands at the
top of the static folder (no resource handler serves it). The recipes fail in the forked run and pass on the
`tolerant` rung. After the one passing build the port step asks `BadgePrinter` and `HealthProbe` once each (replay
`llm-002` / `llm-003`), both are taken, build `port1` passes, both beans are put back (`convert_port` `applied`).
`SBMIG-RESULT … exit=0 build=ok … llm=3`. `rosterApp-boot/target/rosterApp.war` was started by hand: the generated
page controllers `/member-list.mvc` and `/team-list.mvc`, `/css/roster.css` and `/js/roster.js` answer 200; the
addresses of the project's own controllers (`/member/hello.do`, `/member/list.do`, `/team/list.do`) and
`/index.jsp` answer 404 (the controllers are carried and not registered; the report names them).
