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

What the scenario holds: the full migration builds (`exit=0 build=ok`) and the packaging check (mode `auto`: a module
outside its aggregator's folder, a non-standard source and web root, war plugin `webResources`, antrun) finds that the
as-is WAR held 9 classpath resources and 5 of its 6 web files that no result artifact holds: `packaging.state: missing`, flag
`packaged-content-missing` (an attention code; exit code and `build=` unchanged). `WEB-INF/config/action-servlet.xml`
is found (the restructure carries it to `legacy-config/`). The 6 classes, `web.xml` (turned into
generated registrations) and `ledger-ext.jar` are found. Each missing entry names the project file it came from
(`DEV/src/…`, `DEV/WebContent/…`).

As-is build (JDK 8 or 21; `-Dmaven.compiler.failOnError=false` is what sbmig adds for the as-is side):

```
cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package
```
