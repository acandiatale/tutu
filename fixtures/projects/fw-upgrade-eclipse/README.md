# fw-upgrade-eclipse — the upgrade way on the company shape in the Eclipse layout, then the XML beans as Java

The company shape of `fw-upgrade-rootless` with the war module in the Eclipse layout (the shape a real run stopped
on, `docs/notes/fw-upgrade.md` "v2.1z-dz"), handled the default way (`framework.mode: upgrade`), with the step "bean
definitions as Java configuration" on (`beanjava.enabled`, the default). Made-up names only.

As-is tree (no `pom.xml` at the project root):

* `APP/pom.xml`: `com.example.ledger:ledger-app:1.0.0`, `pom`, aggregator only: `<module>../DEV</module>`.
* `DEV/pom.xml`: `ledger-web`, `war`, Java 8, no parent; `example-fw-core` 1.0.0, `spring-webmvc` / `spring-jdbc`
  5.3.39, `javax.servlet-api` 3.1.0 `provided`, `javax.servlet:jstl` 1.2, `commons-dbcp` 1.4, `h2` 1.4.200 `runtime`;
  `<sourceDirectory>src</sourceDirectory>`, `<testSourceDirectory>test</testSourceDirectory>`, `maven-war-plugin`
  3.3.2 with `warSourceDirectory` `${project.basedir}/WebContent` and one `<webResources>` entry copying `src` to
  `WEB-INF/classes` (`**/*.java` excluded).
* `DEV/src/<package path>`: `dao/LedgerDao` (setters), `support/EntryFormatter` (constructor argument, setter, init
  method; uses the stand-in's `FwStrings`), `support/LedgerClock` (static factory method), `web/AuthInterceptor`
  (a `HandlerInterceptor`), `web/RequestLogFilter` (a `web.xml` filter). Beside them: `config/ledger.properties`,
  `mapper/LedgerMapper.xml` and `context-extra.xml` (a `PropertiesFactoryBean` on `classpath:config/ledger.properties`
  and `ledgerClock` by `factory-method`).
* `DEV/WebContent/WEB-INF/web.xml`: root context `/WEB-INF/applicationContext.xml, classpath:context-extra.xml`,
  `RequestLogFilter` on `*.mvc`, the DispatcherServlet `action` on `*.mvc` (default `action-servlet.xml`).
* `DEV/WebContent/WEB-INF/applicationContext.xml`: the standard placeholder configurer, `<context:annotation-config/>`,
  the default core beans, the pool `ledgerDataSource`, `transactionManager` with `<tx:annotation-driven/>`, `ledgerDao`,
  `entryFormatter`. `action-servlet.xml`: the mvc shape plus `<mvc:interceptors>` with `AuthInterceptor`.
* `DEV/WebContent/WEB-INF/jsp/ledger/list.jsp` (JSTL), `DEV/WebContent/css/ledger.css`; `DB/`, `STATIC/` (no pom).

## What the run does (offline Maven, replayed LLM)

`SBMIG-RESULT … exit=0 build=ok unresolved=0 blocked=0 open=0 resolved=1 llm=1 attn=tests-not-compiled
scope=jdk-jakarta`, about 40 s.

* Intake generates a root pom listing `APP`; the recipes run; the upgrade writes
  `DEV/src/com/example/ledger/boot/LedgerWebApplication.java` (the pom's source folder), `WebXmlRegistrations`,
  `KeepResponseOpenAfterForward`, `DEV/WebContent/META-INF/context.xml`; moves `applicationContext.xml` and
  `action-servlet.xml` to `DEV/src/main/resources` (recorded as pairs in `report.upgrade.moves`); removes
  `web.xml`; the class imports `classpath:applicationContext.xml`, `classpath:context-extra.xml`,
  `classpath:action-servlet.xml`. `context-extra.xml` is `outside-module`, so the context is "not complete":
  `ledgerDataSource`, `queryLoader`, `queryManager` stay in the XML.
* One build passes; the bean step reads the project's classes from `DEV/src` (the pom's `sourceDirectory`), so the
  prompt carries the signatures of `LedgerDao` and `EntryFormatter`; it asks once for
  `DEV/src/main/resources/applicationContext.xml` (replay `llm-001`) and moves `transactionManager`, `ledgerDao`,
  `entryFormatter` into `DEV/src/com/example/ledger/boot/ApplicationContextBeanConfig.java`; `action-servlet.xml`
  `nothing-offered`; `context-extra.xml` is not surveyed and is named in both reports as an unresolved location.
  `expected.json` does not pin the source-folder half: the replayed answer is chosen by the XML path alone and no
  file the expectations can read holds the request; that half is pinned by `tests/beanjava/test_source_folders.py`
  and `tests/loop/test_beanjava_source_dirs.py` only.
* The packaging check runs (the layout is its evidence): the `web.xml` the upgrade removed and replaced is found
  (`registered`), state `ok`, no `packaged-content-missing`.
* The hand-over's "properties to set" rows name the moved context file where it is now
  (`DEV/src/main/resources/applicationContext.xml:23` for `db.driver`); a key that left the moved file keeps the old
  path with the marker "(before the upgrade)".
* The result builds from `APP/` (`mvn -f APP/pom.xml clean package -Dmaven.test.skip=true`); `java -jar
  DEV/target/ledger-web.war` with `-DCONFIG_PATH=<folder>` and `db.*` on an in-memory H2 starts;
  `/ledger/list.mvc` answers 200 through the dispatcher (headers of the interceptor and the filter present) and
  `/css/ledger.css` answers 200 (checked by hand).

Known open item, not asserted: the moved context files and `application.properties` are in the war twice
(`WEB-INF/classes/` and `WEB-INF/classes/main/resources/`), because `webResources` copies `src`. Harmless at start
here.

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core 1.0.0 / 2.0.0 into the local repository
cd APP && JAVA_HOME="$JAVA8_HOME" mvn -q -DskipTests package
```
