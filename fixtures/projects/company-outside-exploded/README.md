# company-outside-exploded — an exploded-WAR module built from folders outside itself, normalised before the migration

A company layout without a root pom (made-up names, `com.example.shop`): `APP/pom.xml` (`shop-all`, packaging `pom`)
aggregates `WEB` and `EAR`; `APP/BATCH/pom.xml` is commented out whole (left out). `APP/WEB/pom.xml` (`shop-web`,
`war`) has no sources of its own and builds an exploded WAR from the JDeveloper-style workspace in `../../DEV`:

* `maven-antrun-plugin` 3.0.0, execution `prepare-exploded` at `initialize` (with an `<?m2e …?>` processing
  instruction): `echo` and `mkdir` tasks, then copies of `DEV/public_html/WEB-INF` (named files and `lib/**`,
  `springmvc/**`), of everything under `DEV/src` (the `.java` files too) into `WEB-INF/classes`, of the root `*.html` /
  `*.jsp`, of `style/` and `style2/`, and two copies into `${EX_EAR}/META-INF` (`applicationContext.xml` from
  `DEV/src`, `jboss-deployment-structure.xml` from `DEV/public_html/WEB-INF`) for the EAR;
* `maven-compiler-plugin` 3.3 with plugin-level `source` / `target` 1.7, `compilerArgs`, `fork`; `default-compile` and
  `default-testCompile` off (`<phase>none</phase>`); execution `compile-exploded` compiles `${EX_SRC}` with
  `source` / `target` `${EX_JAVA_VERSION}` (1.8), `encoding`, `basedir`, `outputFileName` and `<includes>` that leave
  the package `com/example/shop/legacy` out;
* `maven-jarsigner-plugin` with empty executions; `maven-war-plugin` 2.2 with `default-war` off and its own
  execution `pack-exploded` (`warName` `shop`, `outputDirectory` `${EX_EAR}`, `workDirectory` / `webappDirectory`
  `${EX_WEB}`); `maven-resources-plugin` 2.6 with `default-resources` and `default-testResources` off;
* two `http://nexus.example.invalid/...` repositories.

`EX_TARGET` is `${project.build.directory}`, so the WAR is `APP/WEB/target/ear/shop.war`; `APP/EAR/pom.xml` packages
that folder (`earSourceDirectory` `${basedir}/../WEB/target/ear`) and declares the WAR as its web module.

What the scenario holds (a full migration, the structure review replayed):

* the as-is listing reads `shop.war` where the war execution wrote it, so its 16 entries belong to `APP/WEB` (not
  to the EAR); the four `.java` copies beside their classes are source copies, `OldReport.java` (no class) is an
  ordinary resource entry;
* the normalisation moves 17 files (`OldReport.java` to `src/main/resources`), removes both executions, the three
  switches (`default-compile`, `default-testCompile`, `default-resources`; `default-testResources` stays), sets the
  plugin-level `source` / `target` to the removed execution's `${EX_JAVA_VERSION}`, drops `basedir`; the war
  execution stays as written; the rebuilt `shop.war` holds the same 17 entries, the classes byte for byte;
* hand-over lines name the two files the removed antrun no longer copies into the EAR's folder, and the four source
  copies the normalised WAR no longer carries;
* the migration then ends `exit=0 build=ok`, flag `layout-normalized`, no `hollow-reactor`, packaging `ok`.

The as-is build works with a JDK 8 (`build.asis_java_home`) and with JDK 21 alone (the packaging check unpins
`maven-war-plugin` 2.2, which does not start on JDK 16+).

As-is build: `cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package`.
