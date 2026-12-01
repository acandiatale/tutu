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
`rewrite-failed`. The tolerant run changes exactly the files a forked run of the same tree changes once it compiles
(measured: byte-identical patch). What the recipes convert and what they leave:

* Hystrix: starter → `spring-cloud-starter-circuitbreaker-resilience4j` (no version), `@HystrixCommand` →
  `@CircuitBreaker(name = "default", fallbackMethod = "ledgerFallback")`; the fallback keeps its signature (no
  `Throwable` parameter) and no `spring-boot-starter-aspectj` is added (owner's follow-up). Advisory `replaced`.
* Springfox: `springfox-boot-starter` removed, the annotations moved to `io.swagger.v3.oas.annotations`
  (`@Tag`, `@Operation`), the `Docket` bean removed (an empty `@Configuration` class `SwaggerConfig` stays) and its
  selection moved to `springdoc.*` properties; but **no springdoc dependency is added in this reactor** (the
  single-module `boot2-cloud-legacy` gets one from the recipe): the fix loop adds
  `springdoc-openapi-starter-webmvc-ui` 3.0.3 to `web/pom.xml` (replay `llm-003.json`). Advisory `replaced`.
* Sleuth: `spring-cloud-sleuth-zipkin` → `io.zipkin.reporter2:zipkin-reporter-brave`, `spring.sleuth.sampler.probability`
  → `management.tracing.sampling.probability`; left: a `<dependencyManagement>` entry `spring-cloud-sleuth-zipkin`
  3.1.10 that the recipe writes into the root and the restructure copies into every module pom, the
  `spring.zipkin.base-url` key, and no Micrometer Tracing bridge. Advisory `still-present`.
* Jackson: `jackson-databind` → `tools.jackson.core:jackson-databind` (domain), `ObjectMapper` from
  `tools.jackson.databind`, `new ObjectMapper()` → `new JsonMapper()`, `JsonProcessingException` dropped from the
  `throws` clauses; the `com.fasterxml.jackson.annotation` imports stay (Jackson 3 keeps that package). The boot jar
  carries Jackson 3 and, through springdoc, Jackson 2 too.

The fix loop: `sun.misc.BASE64Encoder` → `java.util.Base64` (replay `llm-002.json`, case `26271fddc9`), then the
springdoc dependency (case `05b22444ec` and its three siblings). Success, exit 0, 3 LLM calls (review + 2 fixes).
The company layout of `versions-tidy` (directories kept, poms only) is set in `sbmig.e2e.yml`.

With `openrewrite.ladder: false` the old path is still reached: the forked run fails, `runNoFork` cannot resolve
`billing-domain:jar:1.0-SNAPSHOT`, flag `rewrite-failed`, first hand-over line "the automatic conversion
(OpenRewrite) failed … tried: the forked run, runNoFork".

## Build as-is

```bash
JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-1.8.0_362/Contents/Home \
  mvn -q -DskipTests package
```
