# fw-convert-beanjava — the conversion way, then the XML bean definitions as Java configuration (`beanjava`)

A small framework project handled the conversion way (`framework.mode: convert`). The conversion carries the
project's own classes and its three context files into `tripApp-boot` (docs/FW-CONVERT.md 3.8) and the generated
application class imports the root with `@ImportResource`. After the run's last passing build the step "bean
definitions as Java configuration" (docs/INTERFACES.md "v2.1z-dv", `beanjava.enabled`, on by default) asks the
replayed LLM to rewrite their bean definitions. No own class uses the framework, so the port step has nothing to ask.
Made-up names only.

As-is tree:

* `pom.xml`: `com.example.travel:trip-app` (project `tripApp`, package `com.example.travel.tripApp`), `war`, Java 8,
  `example-fw-core` 1.0.0, `spring-context` 5.3.39, `javax.servlet-api` provided, `warSourceDirectory` `WebContent`.
* `src/main/resources/service/trip-service.xml`, `sql/trip.example_sql`: one service with a router and one SQL file
  (as `fw-convert-port`).
* `src/main/resources/applicationContext.xml`: the H2 datasource (moved to `application.yml` by the conversion) and
  two `<import>`s: after the carry the root only imports.
* `context-common.xml`: `fareCalculator` (constructor argument `${trip.currency:KRW}`, setter) and `routeFormatter`.
* `context-booking.xml`: an abstract `baseNotifier` and its child `mailNotifier`, a bean without a name, the
  FactoryBean `seatPool`, `seatChecker` that takes the factory itself (`ref="&amp;seatPool"`), a `util:list`
  `cabinClasses` and `bookingService` (refers to `mailNotifier`, `fareCalculator`, `cabinClasses`, `seatPool`).
* Java: eight plain classes under `com.example.travel.support`.

## What a correct run does (expected.json, measured on real Maven)

The conversion carries 8 classes and the 3 context files with 8 beans (`convert_carry`), the structure review
(`llm-001`, verdict ok) and the build pass. The step: the root is `nothing-offered`; in `context-booking.xml`
`baseNotifier` / `mailNotifier` stay (`parent-child`), the nameless bean stays (`no-name`), `seatChecker` stays
(`factory-reference`); everything else is offered.

| ask | replay entry (`match` `^beanjava: <path>$`) | what happens |
|---|---|---|
| `context-common.xml` 1 | `llm-003` | writes the literal `KRW`: refused (`placeholder-lost`) |
| `context-common.xml` 2 | `llm-004` (same `match`, served second) | `@Value("${trip.currency:KRW}")`: taken |
| `context-booking.xml` 1 | `llm-002` | `seatPool` (the FactoryBean), `cabinClasses`, `bookingService` taking `seatPool`'s product by name: taken |

`context-common.xml` is deleted and its `<import>` cut from the root; `context-booking.xml` keeps its four staying
elements; the application class keeps `@ImportResource({"classpath:applicationContext.xml"})`. One build
(`beanjava1`) passes, one commit; `bean_java` status `applied` (files 3, moved 2, unchanged 1, xml_deleted 1,
xml_reduced 2, java_files 2, beans_java 5, beans_xml 4); flag `bean-java-applied`. Success, exit 0, 4 LLM calls.

Started (the stand-in helper's probe on `tripApp-boot`) the result and the same tree before the step hold the same
beans with the same classes, references and values (`seatPool` is the `SeatPool`, `seatChecker` still gets the
`SeatPoolFactoryBean`, `bookingService.seatPool` → `seatPool`, `cabinClasses` `[economy, business]`, `currency`
`KRW`); the only new beans are the two configuration classes.

## Building the as-is project

The as-is tree does not build here (the stand-in framework has no activity classes), as for `fw-convert-basic`; the
conversion never builds the as-is tree. The command a framework owner would use:

```bash
fixtures/libs/install.sh            # once: example-fw-core into the local repository
JAVA_HOME=<a JDK 8 home> mvn -q -DskipTests package
```
