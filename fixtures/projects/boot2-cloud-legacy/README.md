# boot2-cloud-legacy fixture (library advisories: springfox + sleuth + hystrix + old Spring Cloud train)

* `spring-boot-starter-parent` **2.7.18**, `java.version` 11, jar
* `spring-cloud-dependencies` **2021.0.9** imported in `dependencyManagement`
* `spring-cloud-starter-sleuth` — **no version in the pom** (managed by the 2021.0.x train). Sleuth is discontinued;
  Boot 3+/4 use Micrometer Tracing (`io.micrometer:micrometer-tracing-bridge-brave`)
* `spring-cloud-starter-netflix-hystrix` **2.2.10.RELEASE**: the version is explicit because no train after Hoxton
  manages it. Hystrix is EOL; the replacement is Resilience4j (`spring-cloud-starter-circuitbreaker-resilience4j`,
  `@CircuitBreaker`). The Hystrix code has two annotation shapes:
  * `InventoryClient.stockFor` uses a plain `@HystrixCommand(fallbackMethod=…)` (no `commandKey`, so the circuit
    breaker is named `default`).
  * `InventoryClient.reserve` has `commandKey`, `groupKey`, `threadPoolKey`, `commandProperties` with a nested
    `@HystrixProperty` timeout, and `ignoreExceptions`.
  * `OrderApiApplication` carries `@EnableCircuitBreaker`.
* `springfox-boot-starter` **3.0.0** — springfox (Swagger 2) is EOL; `SwaggerConfig` declares a `Docket` bean +
  `@EnableSwagger2`, `OrderController` uses `io.swagger.annotations.@Api/@ApiOperation/@ApiParam`. The replacement is
  springdoc-openapi (`org.springdoc:springdoc-openapi-starter-webmvc-ui` 3.x on Boot 4)
* `net.sf.ehcache:ehcache` — **no version in the pom**, managed by the Boot 2.7 parent and by nothing after the
  migration. There is deliberately no advisory entry for it: the generic path (the as-is 2.10.x stays pinned, the
  Handover lists it with ⚠ "carried over") must cover libraries nobody catalogued
* a plain JUnit 5 unit test (no Spring context)

## Expected sbmig outcome (v2, asserted by `scripts/e2e.py`, see `expected.json` → `expect`)

This is the **reference run** for library advisories and the Handover section (`docs/ADVISORIES.md`) and for the
Hystrix recipe (`docs/RECIPES.md`, "Hystrix → Resilience4j"). Success, exit 0, **2 LLM calls**: the replayed
structure review (verdict `issues`, one warning on ehcache 2 pinned in the root's dependencyManagement) and one
completion ask for Hystrix. No fix script: the build passes after the one OpenRewrite run and the restructure. The
restructure uses the split layout that `config/artifacts.local-e2e.yml` pins (`layout.boot_as_is: layout`):
`module/comp-jar` holds the sources and dependencies, `module/boot-jar` is the Boot application.

In the OpenRewrite run `com.company.migrate.HystrixToResilience4j` (recipe set `hystrix_resilience4j`, before the
Boot set) swaps the starter for `spring-cloud-starter-circuitbreaker-resilience4j`, which ends **without a version**
in `module/comp-jar/pom.xml` (the Spring Cloud BOM, moved to the 2025.1 train by the umbrella, manages it), turns
`stockFor` into `@CircuitBreaker(name = "default", fallbackMethod = "stockFallback")` and `reserve` into
`@CircuitBreaker(name = "inventoryReserve", fallbackMethod = "reserveFallback")` (the Hystrix-only attributes and the
nested `@HystrixProperty` go) and deletes `@EnableCircuitBreaker`; `Resilience4jAspectjStarter` adds
`spring-boot-starter-aspectj` (no version). `SpringfoxUiToSpringdoc` swaps `springfox-boot-starter` for
`springdoc-openapi-starter-webmvc-ui` in place, with the repository's newest stable release written as a literal
version on that one entry (no recipe changes a project property; the as-is `springfox.version` property is then
referenced by nothing and the restructure removes it; the expectation asserts a literal version, not which one, and
that no pom holds `springfox.version` or an `io.springfox` artifact); the Boot umbrella converts the springfox code. Sleuth: the umbrella turns
`spring-cloud-starter-sleuth` into `micrometer-tracing-bridge-brave`, and `SleuthToMicrometerTracing` adds the Boot
tracing module for that bridge, `spring-boot-micrometer-tracing-brave` (no version).

After the final build passed, the completion step finds one leftover: the two fallbacks of `InventoryClient` have
no trailing `Throwable` parameter (rule `hystrix.fallback-throwable`), so Resilience4j would not find them. One
completion case `eol-hystrix-8b1a1cf41b` (L2 `eol|hystrix|usage:hystrix.fallback-throwable`, the same case as in
`boot2-multi-nocompile`); the replayed answer `llm-002.json` sees that the unit test calls the fallbacks directly and
therefore keeps the old signatures and adds an overload `stockFallback(String, Throwable)` /
`reserveFallback(String, int, Throwable)` that delegates to them. The rebuild (`eol1`) passes and nothing is left:
journal `library_completion` with `state: finished`, `by: [script:eol-hystrix-8b1a1cf41b:v1]`. Sleuth and Springfox
have no leftover and no record.

Advisories `hystrix`, `springfox`, `sleuth`, `spring-cloud-bom` end `replaced`; no Hystrix, Springfox or Sleuth
artifact is left in a pom or in the boot jar. The Handover names the Resilience4j runtime review, ehcache pinned at its
as-is 2.10.x (carried over) and the owners' other follow-ups (swagger UI path, tracing configuration).

## Build as-is

```bash
JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/azul-11.0.18/Contents/Home \
  mvn -q -DskipTests package
```
