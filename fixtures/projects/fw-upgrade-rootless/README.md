# fw-upgrade-rootless fixture (framework project, the upgrade way, the company shape without a root pom)

The shape of the company's projects (`docs/INTERFACES.md` "v2.1z-co"): the upload root holds `APP/`, `DB/`,
`STATIC/` and `DEV/` and **no `pom.xml`**; the owners build from `APP/`.

* `APP/pom.xml`: `com.example.ledger:ledger-app:1.0.0`, `pom`, Java 8, **no `<parent>`**, modules `BATCH`, `WEB`,
  `EAR`; `<dependencyManagement>` declares the core stand-in `com.example.fw:example-fw-core` at
  `${example-fw.version}` (1.0.0), `ledger-batch` at `${project.version}` and `spring-webmvc` at `${spring.version}`
  (5.3.39)
* `APP/BATCH`: `ledger-batch`, a plain jar (no `web.xml`); `LedgerBatchMain` (the nightly batch, `Main-Class` of
  the jar manifest) and `LedgerCodeFormatter`, both on the stand-in's `FwStrings`; the web module uses
  `LedgerCodeFormatter` as a bean
* `APP/WEB`: `ledger-web`, war, depends on `ledger-batch`; `javax.servlet-api` 3.1.0 `provided`, `javax.servlet:jstl`
  1.2, `maven-war-plugin` 2.6; `WEB-INF/web.xml` with the framework's encoding filter, the project's
  `RequestLogFilter` (`*.mvc`) and `AppStartupListener`, the DispatcherServlets `action` (`*.mvc`, mvc shape) and
  `json` (`*.json`, json shape); `applicationContext.xml` with the default core beans and the project bean
  `ledgerCodeFormatter`; a service XML and a `.example_sql` without a namespace; a JSTL JSP; `css/ledger.css`
  (the sources of `fw-upgrade-basic` without its datasource)
* `APP/EAR`: `ledger-ear`, packaging `ear` (`maven-ear-plugin` 3.3.0, application.xml version 7), packages the
  `ledger-web` war at context root `/ledger`; it carries its own groupId `com.example.ledger.deploy`, so the root
  pom intake generates takes that group (EAR first), while the application class must take `com.example.ledger`
  from `APP/pom.xml`
* `DB/` (two `.sql` files), `STATIC/` (a page and a stylesheet of the web server), `DEV/` (notes and a shell
  script with the executable bit): no pom, never read by a build
* `sbmig.e2e.yml`: `framework.artifacts: ["example-fw-core"]`, `framework.mode: upgrade`,
  `upgrade.min_version: "2.0.0"`, `upgrade.xmlns_base: http://www.example.invalid/examplefw`

## What a correct run does (expected.json)

Intake generates a root aggregator listing only `APP` (commit `intake: generated root aggregator pom (APP)`, flag
`aggregator-generated`); the recipes run from the root; `transform.framework_upgrade` reads that pom only to find
`APP` and treats `APP/pom.xml` as the root: the starter parent 4.1.0, `example-fw.version` 2.0.0 and
`java.version` 21 go there; module rows `APP`, `APP/BATCH`, `APP/WEB`, `APP/EAR` (no row `.`), all `changed`
(the in-tree parent changed); `APP/WEB` becomes a Spring Boot application, `LedgerWebApplication` in
`com.example.ledger.boot` (the group of `APP/pom.xml`, not the generated root's `com.example.ledger.deploy`).
One build passes; no LLM call. Then the generated root is removed (commit `finalize: generated root pom removed
(APP)`, journal `aggregator_removed`, flag `aggregator-removed`) and the hand-over line is
`no pom.xml at the project root: sbmig used a temporary root pom listing APP for this run and removed
it again; the result keeps the project's own structure, build it from APP as before`. Neither the project folder nor
`result.zip`, `changes.patch` or `codediff/` holds a root `pom.xml`; `DB/`, `STATIC/` and `DEV/` are
byte-identical.

The result builds from `APP/` alone (`mvn -f APP/pom.xml clean package -Dmaven.test.skip=true`): the batch jar, the
Boot war (`java -jar APP/WEB/target/ledger-web.war`: `/ledger/list.mvc`, `/ledger/find.json`, `/css/ledger.css`
answer 200) and the ear, which packages that repackaged war unchanged.

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core 1.0.0 / 2.0.0 into the local repository
cd APP && JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-1.8.0_362/Contents/Home \
  mvn -q -DskipTests package
```
