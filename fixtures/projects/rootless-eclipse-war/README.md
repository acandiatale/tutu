# rootless-eclipse-war — the as-is WAR packaged files the result's artifacts do not hold

No root pom: `APP/pom.xml` (`com.example.ledger:ledger-all`, packaging `pom`) aggregates `../DEV`, `./EAR` and `./BATCH`.
`DEV/` sits beside `APP/` and IS the WAR module, in the Eclipse layout:

* `DEV/pom.xml` — `ledger-web`, packaging `war`, `<finalName>ledger-web</finalName>`, `<sourceDirectory>src</sourceDirectory>`;
  `maven-war-plugin` with `warSourceDirectory` `WebContent` and two `webResources` that copy every file of `src` (the
  classpath resources live beside the Java sources) and one `applicationContext.xml` into `WEB-INF/classes`;
  `maven-antrun-plugin` picks `applicationContextWeb.xml` as `applicationContext.xml` and builds `target/ledger-ext.jar`
  (the `ext` and `common` classes plus `applicationContextExt.xml` renamed).
* `DEV/WebContent/` — `index.jsp`, `css/`, `js/`, `images/`, `WEB-INF/web.xml`, `WEB-INF/config/action-servlet.xml`,
  `WEB-INF/jsp/order/list.jsp`.
* `APP/EAR` packages the WAR, `APP/BATCH` is a plain jar.

What the scenario holds (the older local layout `module/boot-jar` + `module/comp-jar`; `company-eclipse-war` is the
same project on the company layout): the full migration builds (`exit=0 build=ok`). `module/comp-jar` copies what the war
plugin copied into `WEB-INF/classes`: one `maven-resources-plugin:copy-resources` execution per webResource, `src` at
`process-resources` (same excludes plus `**/*.java`: it is the source folder) and `${project.build.directory}` at
`prepare-package` after the antrun plugin; `<build><resources>` is not written (one hand-over line). `web.xml` names `/WEB-INF/classes/applicationContext.xml` as the root
context, a file only the build makes: the as-is artifact listing says the WAR packaged `DEV/src/applicationContextWeb.xml`
there, so that file is copied to `legacy-config/applicationContext.xml` and imported (one hand-over line). The packaging
check (mode `auto`: a module outside its aggregator's folder, a non-standard source and web root, war plugin
`webResources`, antrun) finds all 9 classpath resources, the 6 classes, `web.xml` (turned into generated registrations)
and `ledger-ext.jar`; 5 of the 6 web files stay in no result artifact (this layout has no front module):
`packaging.state: missing`, flag `packaged-content-missing` (an attention code; exit code and `build=` unchanged).
`WEB-INF/config/action-servlet.xml` is found (carried to `legacy-config/`). Each missing entry names the project file
it came from (`DEV/WebContent/…`).

As-is build (JDK 8 or 21; `-Dmaven.compiler.failOnError=false` is what sbmig adds for the as-is side):

```
cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package
```

Forward safeguard (v2.1z-dd): the generated registrations register a filter from `web.xml`, so the result also gets the generated `module/boot-jar/…/KeepResponseOpenAfterForward.java` (a `TomcatContextCustomizer` bean under `@ConditionalOnClass(name = …)`: Tomcat 11 would otherwise finish the response after a forward) and one hand-over line. The result is an executable JAR: no `context.xml` is written and the line says nothing about an external Tomcat.
