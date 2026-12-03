# company-eclipse-war — the as-is WAR's classpath resources and build-made root context, carried on the company layout

The `rootless-eclipse-war` project under made-up names (`com.example.tally`), run on the COMPANY module layout
(`{name}-boot` / `-back` / `-front`, role parents; `sbmig.e2e.yml`). No root pom: `APP/pom.xml` (`tally-all`, packaging
`pom`) aggregates `../DEV`, `./EAR` and `./BATCH`. `DEV/` IS the WAR module, in the Eclipse layout:

* `DEV/pom.xml` — `tally-web`, packaging `war`, `<sourceDirectory>src</sourceDirectory>`; `maven-war-plugin` with
  `warSourceDirectory` `WebContent` and two `<webResource>` entries targeting `WEB-INF/classes`: `src` (every
  classpath file beside the Java sources, `applicationContext.xml` excluded) and `${project.build.directory}`
  (`applicationContext.xml` included); `maven-antrun-plugin` copies `applicationContextWeb.xml` to
  `target/applicationContext.xml` at `prepare-package` and builds `target/tally-ext.jar` at `package`.
* `DEV/WebContent/WEB-INF/web.xml` — root context `contextConfigLocation = /WEB-INF/classes/applicationContext.xml`
  (the build-made file), DispatcherServlet `action` on `/WEB-INF/config/action-servlet.xml`.
* `DEV/src/applicationContextWeb.xml` — component scan + a `PropertiesFactoryBean` reading
  `classpath:config/tally.properties`; nothing needs a database.

What the scenario holds: the full migration builds (`exit=0 build=ok`, 1 LLM call = the replayed structure review).

* The restructure makes `tally-back` copy what the war plugin copied into the classes: two
  `maven-resources-plugin:copy-resources` executions, `src` at `process-resources` (same excludes plus `**/*.java`,
  since `src` is the source folder) and `${project.build.directory}` at `prepare-package` (the antrun-made
  `applicationContext.xml`; the new plugin entry is the last plugin, after antrun), no version, `<build><resources>`
  not written; one hand-over line.
* The root context is found through the as-is artifact listing (`logs/asis-artifacts.json`: the WAR's
  `applicationContext.xml` came from `DEV/src/applicationContextWeb.xml`): `tally-boot` gets
  `legacy-config/applicationContext.xml` with that file's bytes, the generated `Application` imports it before
  `legacy-config/action-servlet.xml`; one hand-over line.
* The packaging check is `ok`: classes 6 of 6, resources 9 of 9 (in the `tally-comp` jar), pages 6 of 6 (in
  `tally-front`), `web.xml` and `tally-ext.jar` found. No `packaged-content-missing`, no `legacy-context-not-found`.
* The javax-era JSTL is replaced in place: `tally-back/pom.xml` declares `jakarta.servlet.jsp.jstl:jakarta.servlet.jsp.jstl-api` and `org.glassfish.web:jakarta.servlet.jsp.jstl` (no version: the
  parent chain manages both) where `javax.servlet:jstl` 1.2 was (journal `jstl_superseded`, the hand-over line
  ``javax-era JSTL replaced in `tally-back/pom.xml`: `javax.servlet:jstl` by `jakarta.servlet.jsp.jstl:jakarta.servlet.jsp.jstl-api` and `org.glassfish.web:jakarta.servlet.jsp.jstl` ``); `tally-boot`
  keeps the pair it gets for the JSPs; the WAR holds no `jstl-1.2.jar`, no `javax-api-on-classpath`.
* `scripts/e2e.py` has no start check; started by hand on 2026-12-02 (`java -jar tally-boot/target/tally-boot-1.0.0-SNAPSHOT.war`):
  `Started Application`, `Loaded 1 bean definitions from class path resource [legacy-config/applicationContext.xml]`,
  the bean `tallyProperties` created; `/order/hello.do`, `/index.jsp` and `/order/list.do` (a JSP that uses the
  JSTL core taglib) answer 200, the last one with `<html><body>order list /WEB-INF/jsp/order/list.jsp</body></html>`.
  With both JSTL jars in the WAR (the code before) `/order/list.do` answered 500
  (`ClassNotFoundException: javax.servlet.jsp.tagext.TagLibraryValidator`).

As-is build (JDK 8 or 21; `-Dmaven.compiler.failOnError=false` is what sbmig adds for the as-is side):

```
cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package
```

Forward safeguard (v2.1z-dd): the generated registrations register a filter from `web.xml`, so the result also gets the generated `tally-boot/…/KeepResponseOpenAfterForward.java` (a `TomcatContextCustomizer` bean under `@ConditionalOnClass(name = …)`: Tomcat 11 would otherwise finish the response after a forward) and one hand-over line. The result is a WAR: `tally-boot/src/main/webapp/META-INF/context.xml` sets `suspendWrappedResponseAfterForward="false"` for an external Tomcat 11, and the line says so.
