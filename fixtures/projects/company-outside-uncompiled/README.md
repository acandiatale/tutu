# company-outside-uncompiled — a module built from folders outside itself whose sources do not compile here

A small copy of the shape of `company-outside-exploded` (made-up names, `com.example.desk`): `APP/pom.xml`
(`desk-all`, packaging `pom`) aggregates `WEB`; there is no root pom. `APP/WEB/pom.xml` (`desk-web`, `war`) has no
sources of its own and builds an exploded WAR from the workspace in `../../DEV`:

* `maven-antrun-plugin` 3.0.0, execution `prepare-exploded` at `initialize`: a `mkdir`, then copies of
  `DEV/public_html/WEB-INF/web.xml`, of `DEV/lib/*.jar` into `WEB-INF/lib`, of everything under `DEV/src` (the
  `.java` files too) into `WEB-INF/classes`, and of the root `*.jsp`;
* `maven-compiler-plugin` 3.3 with `default-compile` off (`<phase>none</phase>`) and its own execution
  `compile-exploded` that compiles `${EX_SRC}` (`source` / `target` `${EX_JAVA_VERSION}` = 1.8, `encoding`) into the
  exploded `WEB-INF/classes`;
* `maven-war-plugin` 3.2.3 with `default-war` off and its own execution `pack-exploded` (`warName` `desk`,
  `webappDirectory` the exploded folder). The war plugin from 3.3.0 on removes from `WEB-INF/lib` every file it did
  not put there itself (`outdatedCheckPath`), which would drop the jar the antrun copied; 3.2.3 keeps it and starts
  on JDK 21.

`DEV/src/com/example/desk/web/StampServlet.java` imports `com.example.stamp.Stamp`, a class of the bundled jar
`DEV/lib/example-stamp-1.0.jar` that no pom declares (the build server's setup put it on the compiler's classpath, the
pom does not). So the as-is build here makes the WAR (the as-is build runs with the tolerant compiler flag) but
compiles nothing: first error `package com.example.stamp does not exist`, no class in the WAR, the two `.java` files
sit in the WAR beside where the classes would be.

What the scenario holds (a full migration, the structure review replayed):

* the normalisation does not refuse the project because it did not compile here (`normalize.uncompiled: true`, the
  default): the two sources the compiler execution did not compile move by the compiler's source folder
  (`DEV/src/<rel>` to `APP/WEB/src/main/java/<rel>`), their `.java` copies in the WAR are not resources and are no
  "source copies" either (no class was compiled from them), the jar moves to `src/main/webapp/WEB-INF/lib`, the
  page, `web.xml` and `desk.properties` to their standard folders; the rebuilt `desk.war` holds the same 4 entries
  (no class of the module is compared, in either direction);
* the journal's `layout_normalized` has `uncompiled: 2` and the first error; the report's section "Layout
  normalisation" and one hand-over line say that the classes were not compared and that the 2 `.java` copies are
  not packaged any more;
* the migration then wires the bundled jar (`system` scope in `desk-web-back`) before the first build, and ends
  `exit=0 build=ok`, flag `layout-normalized`, no `hollow-reactor`; the packaging check is `unknown` (the as-is
  build compiled nothing, so the classes were not compared).

With `build.asis_java_home` set to a JDK 8 the as-is JDK's build does not compile either; the migration JDK's build
does not compile, so the as-is JDK's listing is taken (its own war plugin, no adjustment) and the proof runs on it.

With `normalize.uncompiled: false` the run refuses the normalisation with the sentence of before ("the original
build did not compile 2 source file(s) ...") and ends `hollow-reactor`.

The jar (768 bytes, committed as-is; `jar tf` = `META-INF/`, `META-INF/MANIFEST.MF`, `com/example/stamp/Stamp.class`,
class file major 52). Rebuild it with JDK 21:

```java
// com/example/stamp/Stamp.java
package com.example.stamp;

public final class Stamp {
    public static String seal(String s) {
        return "[" + s + "]";
    }
}
```

```bash
$JAVA21_HOME/bin/javac --release 8 -d classes com/example/stamp/Stamp.java
$JAVA21_HOME/bin/jar --create --file example-stamp-1.0.jar --date=2026-12-22T00:00:00Z -C classes com/example/stamp/Stamp.class
```

As-is build (JDK 8) — **fails by design** (the jar is undeclared, `package com.example.stamp does not exist`):

```bash
cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package
```
