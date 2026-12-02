# boot2-multi-nocompile fixture (v2.1z-cr: the recipe run of a reactor that does not compile on JDK 21 as uploaded)

The company's case of 2026-12-01 with stand-in names: a Spring Boot 2.7 reactor whose recipe run used to fail
completely (`rewrite-failed`, "Could not find artifact <sibling>:jar:1.0-SNAPSHOT" after the `runNoFork` retry), so
Springfox, Hystrix and half of Jackson were left to the fix loop.

* root `com.example.billing:billing-parent:1.0-SNAPSHOT` (pom): parent `spring-boot-starter-parent` **2.7.18**,
  `java.version` 1.8, `spring-cloud-dependencies` **2021.0.9** imported, modules `domain`, `api`, `web`
* `domain` (`billing-domain`, jar): `Invoice` with Jackson 2 annotations (`jackson-databind` declared, version from
  the Boot parent) and `InvoiceToken`, which uses **`sun.misc.BASE64Encoder`** (gone since JDK 9): the module every
  other module depends on does not compile on JDK 11 or 21
* `api` (`billing-api`, jar, depends on `domain`): `InvoiceService` with one `@HystrixCommand(fallbackMethod = …)`
  (`spring-cloud-starter-netflix-hystrix` **2.2.10.RELEASE**) and Jackson `ObjectMapper` / `JsonProcessingException`
* `web` (`billing-web`, the Boot application, depends on `domain` and `api`): `springfox-boot-starter` **3.0.0**
  (`SwaggerConfig` with a `Docket` bean + `@EnableSwagger2`, `@Api` / `@ApiOperation` on the controller),
  `spring-cloud-sleuth-zipkin` (version from the train), `spring.sleuth.*` / `spring.zipkin.base-url` in
  `application.yml`

## Expected sbmig outcome (v2, asserted by `scripts/e2e.py`, see `expected.json` → `expect`)

The forked recipe run fails in the compiler (`domain`); the ladder (`openrewrite.ladder`, default on) runs it again
with `-Dmaven.compiler.failOnError=false` and it succeeds: journal `rewrite` with `rung: tolerant`, `tolerated:
[maven.compiler.failOnError=false]`, `tried: [forked: compile: cannot find symbol]`, 8 files changed, no
`rewrite-failed`. The one run holds, in this order: `UpgradeToJava21`, `HystrixToResilience4j`,
`SpringfoxUiToSpringdoc`, the Boot umbrella (`UpgradeSpringBoot_4_0`, `SpringBootProperties_4_1`), then the finishing
sets `Resilience4jAspectjStarter`, `SleuthToMicrometerTracing`, `SpringdocStarter` and `StarterLoggingExclusion`.
The versions those recipes write are resolved by sbmig before the run (the target Boot version for Boot starters, the
repository's newest stable release for springdoc and the Resilience4j starter). What the recipes convert:

* Hystrix: starter → `spring-cloud-starter-circuitbreaker-resilience4j` (no version, the Spring Cloud BOM manages
  it), `@HystrixCommand` → `@CircuitBreaker(name = "default", fallbackMethod = "ledgerFallback")`,
  `spring-boot-starter-aspectj` (no version) added to `api/pom.xml`. Left for the completion step: the fallback
  `ledgerFallback(Invoice)` has no trailing `Throwable` parameter (rule `hystrix.fallback-throwable`).
* Springfox: `springfox-boot-starter` removed, the annotations moved to `io.swagger.v3.oas.annotations` (`@Tag`,
  `@Operation`), the `Docket` bean removed (an empty `@Configuration` class `SwaggerConfig` stays) and its selection
  moved to `springdoc.*` properties; `springdoc-openapi-starter-webmvc-ui` is added to `web/pom.xml` with the
  repository's newest stable release as a literal version (the expectation asserts a literal version, not which one, and that no pom holds an `io.springfox` artifact).
* Sleuth: `spring-cloud-sleuth-zipkin` → `spring-boot-starter-zipkin` (no version) in `web/pom.xml`,
  `spring.sleuth.sampler.probability` → `management.tracing.sampling.probability`, `spring.zipkin.base-url` →
  `management.tracing.export.zipkin.endpoint` with `/api/v2/spans` appended to the value. Left: the
  `<dependencyManagement>` entry `spring-cloud-sleuth-zipkin` 3.1.10 that the restructure copied into every module pom.
* Jackson: `jackson-databind` → `tools.jackson.core:jackson-databind` (domain), `ObjectMapper` from
  `tools.jackson.databind`, `new ObjectMapper()` → `new JsonMapper()`, `JsonProcessingException` dropped from the
  `throws` clauses; the `com.fasterxml.jackson.annotation` imports stay (Jackson 3 keeps that package). The boot jar
  carries Jackson 3 and, through springdoc, Jackson 2 too.

The fix loop: `sun.misc.BASE64Encoder` → `java.util.Base64` (replay `llm-002.json`, case `26271fddc9`, one new
script, the build passes). `llm-003.json` (springdoc for the OpenAPI 3 annotation cases) is no longer served, because
the recipe adds springdoc; it stays as a net that `expect.scripts` would catch.

After the final build passed, the completion step finishes what the recipes left:

* Sleuth: sbmig removes the three stale `spring-cloud-sleuth-zipkin` management entries itself (no LLM, one
  build-gated try, journal `library_completion_stale` and `library_completion_try` with `source:
  sbmig:stale-management`); record `finished`, `by: [sbmig:stale-management]`. Nothing is left for a script or the
  LLM, so no `library_completion_start` is journalled for Sleuth.
* Hystrix: one completion case `eol-hystrix-8b1a1cf41b` (L2 `eol|hystrix|usage:hystrix.fallback-throwable`); the
  replayed answer `llm-004.json` appends `Throwable t` to `ledgerFallback` (nothing else calls it), the rebuild passes
  and the leftover is gone: record `finished`, `by: [script:eol-hystrix-8b1a1cf41b:v1]`, stored in the fixture's KB.
* Springfox: nothing left, no record.

All five advisories end `replaced`. Success, exit 0, 3 LLM calls (review, the Base64 fix, the Hystrix completion).
The company layout of `versions-tidy` (directories kept, poms only) is set in `sbmig.e2e.yml`.

With `openrewrite.ladder: false` the old path is still reached: the forked run fails, `runNoFork` cannot resolve
`billing-domain:jar:1.0-SNAPSHOT`, flag `rewrite-failed`, first hand-over line "the automatic conversion
(OpenRewrite) failed … tried: the forked run, runNoFork".

## Build as-is

```bash
JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-1.8.0_362/Contents/Home \
  mvn -q -DskipTests package
```
