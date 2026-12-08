# fw-convert-beans — the conversion carries the project's own code (`convert.carry_own`)

`fw-convert-basic` plus what a real framework project holds beside its service XML and SQL files: its own classes,
the beans its Spring XML defines, properties files and libraries. Intake converts it as in `fw-convert-basic` and
carries what is not entangled with the framework into `shopApp-boot` (docs/FW-CONVERT.md 3.8, docs/INTERFACES.md
"v2.1z-do"). Made-up names only. Its `sbmig.e2e.yml` sets `convert: {port: false}`: the fixture stays the comparison
without the LLM step that rewrites the classes left for using the framework (`fw-convert-port` runs that step).

As-is tree, beyond `fw-convert-basic`:

* `src/main/java/com/example/shop/`: plain classes (`util`, `vo`, most of `support`), a `@Service` found by the XML
  component-scan (`service/GreetingService`), a servlet filter and an MVC interceptor (`web/`), a base class and its
  subclass, classes that use the framework (`support/MaskingService`, `support/FwAwareReporter`: `uses-framework`), a
  class that only refers to one of them without an import (`support/ReportPrinter`: `refers-to-left`), an annotated
  class no scan covers (`extra/AuditTrail`: carried, `not-scanned`), an annotated class inside the package the generated application
  scans that `applicationContext.xml` also defines as bean `clock` (`shopApp/support/ShopClock`: carried,
  `registered-twice`) and the bean class of the second context
  (`batch/BatchSettings`).
* `src/main/resources/applicationContext.xml` (placeholder, component-scan, the datasource, a framework bean, beans
  of every shape: values, `p:`, list / map / props, constructor-args, an alias, an inner bean, `depends-on`,
  factory / init / destroy methods, prototype, lazy, `util:properties`, an import) and `context-shop.xml` (parent /
  abstract pair, `default-autowire="byName"`), with `shop.properties`, `features.properties`, `messages.properties`,
  `jdbc.properties` (a password).
* `WebContent/WEB-INF/web.xml`: `contextConfigLocation` names `classpath:applicationContext.xml` and the second root
  context `/WEB-INF/context-batch.xml`, whose placeholder reads `/WEB-INF/config/batch.properties`; the dispatcher's
  `/WEB-INF/dispatcher-servlet.xml` (MVC namespace, interceptor, view resolver) is a web context.
* `WebContent/WEB-INF/lib/example-seal-1.0.jar`: a vendor jar no pom declares (877 bytes, no `pom.properties`,
  `jar tf` = the folders and `com/example/vendor/seal/Sealer.class`, class file major 52). The own class
  `vendor/SealService` uses it and is the bean `sealService` of `applicationContext.xml`, so start-up needs the jar.
  Built with JDK 21 from

  ```java
  package com.example.vendor.seal;

  public final class Sealer {
      public String seal(String s) {
          return "[" + s + "]";
      }
  }
  ```

  by `javac --release 8 -g:none -d classes Sealer.java` and
  `jar --create --no-manifest --date=2026-11-04T00:00:00Z --file example-seal-1.0.jar -C classes com`.
* `pom.xml`: beside the framework and the servlet API, `spring-webmvc` 5.3.39 (the generated project declares it),
  `spring-context-support` 4.3.30.RELEASE (an old Spring artifact: carried without a fit for the target, it must end
  on the target's line), `commons-lang3`, `commons-dbcp2`, `h2`.

The as-is tree does not build here (the stand-in framework has no activity classes), as for `fw-convert-basic`; the
conversion never builds the as-is tree. The command a framework owner would use:

```bash
fixtures/libs/install.sh            # once: example-fw-core into the local repository
JAVA_HOME=<a JDK 8 home> mvn -q -DskipTests package
```

## Expected sbmig outcome (asserted by `scripts/e2e.py`, see `expected.json` → `expect`)

As `fw-convert-basic`, plus: flags `own-code-carried` and `own-code-left`, the rows `class:not-scanned` (AuditTrail) and
`class:registered-twice` (ShopClock, the result still starts: both beans of the class are created), journal `convert_carry` (22 classes, 3
libraries, 1 jar, module `shopApp-boot`); the vendor jar is copied to `shopApp-boot/lib/example-seal-1.0.jar` and the
restructure wires it (`system` scope, the WAR holds it under `WEB-INF/lib-provided/`); the carried classes in the WAR and the framework users not; `spring-context-support`
in the WAR on the target's line (7.x, the restructure drops the explicit version the recipes raised), never 4.x.
