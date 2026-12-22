# fw-upgrade-outside-sources — a framework project whose WAR module builds from folders outside itself, normalised and upgraded

The layout of `company-outside-sources` (which the layout normalisation handles in a full migration) as a framework
project on the core stand-in `com.example.fw:example-fw-core` (made-up names, `com.example.claims`). No `pom.xml` at
the upload root:

* `APP/pom.xml`: `com.example.claims:claims-app:1.0.0`, `pom`, Java 8, modules `WEB` and `EAR`;
  `<dependencyManagement>` declares `example-fw-core` at `${example-fw.version}` (1.0.0) and `spring-webmvc` at
  `${spring.version}` (5.3.39)
* `APP/WEB/pom.xml`: `claims-web`, war, `finalName` `claims`, no sources of its own:
  * a `maven-compiler-plugin` execution `compile-dev` compiles `${basedir}/../../DEV/src` (through the chained
    properties `DIR_DEV` / `DIR_SRC`) into `target/dev-classes`; `default-compile` is switched off
    (`<phase>none</phase>`);
  * a `maven-antrun-plugin` execution `assemble-dev` copies `DEV/public_html` into the WAR's work folder,
    `DEV/config/web` (`web.xml`, the dispatcher files `action-servlet.xml` / `json-servlet.xml`) into `WEB-INF`,
    `DEV/config` (`applicationContext.xml` with the framework's core beans, `logback.xml`, `service/`, `query/`)
    into `WEB-INF/classes`, and jars the compiled classes into `WEB-INF/lib/claims-dev.jar`
* `APP/EAR/pom.xml`: `claims-ear`, packages the `claims-web` war at `/claims`
* `APP/BATCH/pom.xml`: a pom no aggregator lists (left out of the run and named)
* `DEV/` (sources, configuration, pages; `NOTES.txt` is in no artifact), `STATIC/`, `DB/`: no pom
* `sbmig.e2e.yml`: `framework.mode: upgrade`, `upgrade.min_version: "2.0.0"`, `upgrade.xmlns_base`

## What a correct run does (expected.json)

The as-is build lists 13 entries of `claims.war` with a project file outside `APP/WEB`, so the upgrade way normalises
`APP/WEB` (`normalize.framework`, default true): the 13 files move into `src/main/java`, `src/main/resources` and
`src/main/webapp`, the pom loses both executions, the `default-compile` switch, the properties only they used and the
two plugin entries left empty; the as-is WAR rebuilt from that tree holds the same 13 entries. The run then analyses
and plans once more on the normalised tree (same framework decision: way `upgrade`, 1.0.0 to 2.0.0 on Boot 4.1.0),
the recipes rewrite the moved sources (`jakarta.servlet` in `APP/WEB/src/main/java`), the upgrade makes `APP/WEB` a
Spring Boot application (`ClaimsWebApplication`, `web.xml` and the dispatcher files become Boot configuration), one
build passes: `exit=0 build=ok`, flags `layout-normalized` and `framework-upgraded`, no `hollow-reactor`. The
generated root pom is removed at the end (`aggregator-removed`); the hand-over says the result keeps the project's
own modules (not "structure": files moved). With `normalize.framework: false` the run is the one before v2.1z-es:
`exit=2 build=FAIL`, `hollow-reactor` (the sources in `DEV/src` were never converted).

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core 1.0.0 / 2.0.0 into the local repository
cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package
```
