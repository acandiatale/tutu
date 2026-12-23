# fw-upgrade-bundled-libs fixture (framework project, the upgrade way: `framework.mode: upgrade`)

A small classic war that brings its libraries as files in `src/main/webapp/WEB-INF/lib`. The run removes a file when the
result's build takes the same library from the repository, and keeps every other file (v2.1z-ex).

* `pom.xml`: `com.example.desk:desk-web:1.0.0`, `war`, Java 8, no `<parent>`; the core stand-in
  `com.example.fw:example-fw-core:1.0.0` (`fixtures/libs/example-fw`, installed by `fixtures/libs/install.sh`),
  `spring-webmvc` 5.3.39, `javax.servlet-api` 3.1.0 `provided`, `commons-cli` 1.4 `provided`
* `web.xml`: one DispatcherServlet `action` on `*.mvc`; `applicationContext.xml` with the project's `importService`
* Java: `ImportOptions` (commons-cli), `ImportService` (commons-csv, example-stamp)

| file in `WEB-INF/lib` | what it is | pom | expected |
|---|---|---|---|
| `commons-cli-1.2.jar` | public (Apache License 2.0), its `pom.properties` inside | declares 1.4, `provided` | file removed, `provided` removed, the WAR holds 1.4 in `WEB-INF/lib` |
| `commons-csv-1.8.jar` | public (Apache License 2.0), its `pom.properties` inside | nothing | declared by `sbmig-bundled` (`compile`), then the file removed, 1.8 in `WEB-INF/lib` once |
| `example-stamp-1.0.jar` | made up, no coordinates (the file of `company-outside-uncompiled`) | nothing | as before: the file stays, a copy in `lib/` is declared `system` |
| `servlet-api-2.5.jar` | made up: a servlet API copy (the file of `webapp-bundled-jar`) | nothing | as before: the file stays |

A comment of `pom.xml` writes the name `commons-cli-1.2.jar` on purpose: a file a pom names is kept (`named-in-pom`), but
an XML comment does not count.

The two public files are the ones of Maven Central, byte for byte (sha1 `2bf96b7aa8b611c177d329452af1dc933e14501c` and
`037ca9a9aa2d4be2599e55506a6d3170dd7a3df4`). Spring Boot 4.1.0 manages neither library, so the version in the result is
the declared one.

## What a correct run does (expected.json)

As `fw-upgrade-basic`: the recipes, then `transform.framework_upgrade`. The first build fails, because two packages come
from jars no pom declares; the pre-try `sbmig-bundled` declares both (two fix attempts, no LLM call) and the build passes.
Then the two public files are removed with the `provided` of commons-cli in one commit and the project is built again.
`logs/removed-jars.json` and both reports name them; flags `bundled-jars`, `bundled-jars-removed`.

Without the removal the WAR held `WEB-INF/lib/commons-cli-1.2.jar` (the old file) beside
`WEB-INF/lib-provided/commons-cli-1.4.jar`, which an external Tomcat does not read.

## Build as-is

**Fails by design** (`package org.apache.commons.csv does not exist`: the IDE build saw the files, Maven does not).

```bash
fixtures/libs/install.sh            # once: example-fw-core 1.0.0 / 2.0.0 into the local repository
JAVA_HOME=<JDK 8 home> \
  mvn -q -DskipTests package
```
