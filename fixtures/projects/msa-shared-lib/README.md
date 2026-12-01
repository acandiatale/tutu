# msa-shared-lib fixture (scenario S1: MSA with a shared library module)

`msa` plus a **`common/` library module** (`com.example.shop:shop-common:1.0.0-SNAPSHOT`): its own root pom (no
parent), no Spring Boot, no boot plugin, Java 8 source level, `javax.servlet-api` 3.1.0 (provided) and
`javax.annotation-api` 1.3.2. It is used by both services:

| module | Boot | Java | uses from `common` |
|---|---|---|---|
| `common` | — | 1.8 | `web/TraceIdFilter implements javax.servlet.Filter` with a `@javax.annotation.PostConstruct` init, `TraceIds` util |
| `order-service` | 2.7.18 | 11 | registers `TraceIdFilter` as a `@Bean`, `TraceIds.newId` for order ids; javax.validation, lombok 1.18.24 (`@Value`/`@Builder`/`@Data`/`@Slf4j`), `RestTemplate` |
| `user-service` | 3.3.13 | 17 | `TraceIds.newId` only (servlet-free part); jakarta JPA entity + `JpaRepository` |

The root `pom.xml` is a pure aggregator (`modules common, order-service, user-service`), not a parent. Tests were
dropped to keep the fixture at 10 Java files (the `msa` fixture keeps them).

## Build as-is

Services resolve `shop-common` from the reactor, so build from the root. The reactor needs a JDK in **17..18**
(user-service targets 17, lombok 1.18.24 breaks on ≥ 21):

```bash
JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-18.0.2/Contents/Home \
  mvn -q -DskipTests package
```

## Expected sbmig outcome (v2, asserted by `scripts/e2e.py`, see `expected.json` → `expect`)

* planner treats `common` as a migration target (every in-repo root pom), MSA pom-only restructure; `common` ends on
  **jakarta** (`TraceIdFilter` → `jakarta.servlet.*` / `jakarta.annotation.PostConstruct`) and gets the in-house parent
  (local-e2e: `org.springframework.boot:spring-boot-starter-parent:4.1.0`) but **none** of the mandatory dependencies
* order-service: lombok 1.18.24 crashes javac 21 (`NoSuchFieldError … JCTree$JCImport`), so its forked recipe run and
  the run with compile errors tolerated both fail; the recipes then run through `runNoFork` with the reactor's own
  `shop-common` staged in a run-private local repository (rung `nofork-stubs`, v2.1z-cr) and convert the
  `javax.validation` imports and `RestTemplateBuilder` (→ `org.springframework.boot.restclient` +
  `spring-boot-starter-restclient`) themselves; before the ladder that run failed on the unbuilt sibling
  (`rewrite-failed`) and the fix loop wrote 3 scripts for the same changes (`replay/llm-002 … 004.json`, kept: they
  answer those cases when the ladder is switched off)
* `success = true`, exit 0, **1 LLM call** (the review with its warnings), no fix script, no `rewrite-failed`
