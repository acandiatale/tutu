# company-jar-exploded — an exploded WAR built by a `jar` module whose sources do not compile here

`company-outside-exploded` (made-up names, `com.example.shop`; no root pom, `APP/pom.xml` aggregates `WEB` and `EAR`,
`APP/BATCH/pom.xml` is commented out whole) with the differences one company pom has:

* `APP/WEB/pom.xml` has packaging `jar` and `<finalName>shop-app</finalName>`: the lifecycle writes an empty
  jar of that name to `target/` beside the WAR that the war plugin's own execution `pack-exploded` writes to
  `target/ear/shop.war`; there is no `default-war` to switch off;
* the compile execution `compile-exploded` names its source folder as text, `<compileSourceRoots>${EX_SRC}</compileSourceRoots>`
  (Maven takes it like the child form), its level is `${EX_JAVA_VERSION}` = 1.7, and its first `<include>` is
  commented out, so `com/example/shop/legacy/OldReport.java` is not compiled;
* `APP/EAR/pom.xml` declares no dependency on `WEB`; its own execution packs the folder `WEB/target/ear`;
* `OrderService` imports `com.example.stamp.Stamp`, a class of `DEV/lib/example-stamp-1.0.jar`. No pom declares that
  jar and the build does not package it: the build server put it on the classpath.

So the original build never compiles here: on JDK 8 the package is missing, on JDK 21 level 7 is refused.

What the scenario holds (a full migration, the structure review replayed, no fix script needed):

* the compiler setting is read from its text form, so the normalisation moves the four sources the includes compile to
  `APP/WEB/src/main/java` and only `OldReport.java` goes to `src/main/resources` with the other files of `DEV/src`;
* the module's classes stay out of the proof, the 13 other entries of `shop.war` are the same; one hand-over line says
  the project did not compile here, with the first error;
* the restructure wires the bundled jar (`system` scope) and the final build passes: `exit=0 build=ok`, flag
  `layout-normalized`, no `hollow-reactor`, `packaging.state: unknown` (the classes were not compared).

The result is the same with a JDK 8 for the original build (`build.asis_java_home`) and with JDK 21 alone (the
packaging check unpins `maven-war-plugin` 2.2, which does not start on JDK 16+); only the first error differs.

As-is build, fails by design: `cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package`
(`package com.example.stamp does not exist`).
