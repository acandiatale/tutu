---
title: Spring Cloud Netflix / Sleuth / springfox on Boot 4 (library advisories)
keywords:
  - "com\\.netflix\\.(hystrix|loadbalancer|client|zuul|feign|ribbon)"
  - "HystrixCommand|EnableHystrix|EnableCircuitBreaker|HystrixProperty|hystrix"
  - "org\\.springframework\\.cloud\\.netflix|spring-cloud-starter-netflix|spring-cloud-netflix"
  - "Ribbon|RibbonClient|IRule|IPing|ILoadBalancer|LoadBalanced"
  - "Zuul|ZuulFilter|EnableZuulProxy|zuul"
  - "spring-cloud-starter-feign|EnableFeignClients|FeignClient|openfeign"
  - "org\\.springframework\\.cloud\\.sleuth|Sleuth|spring-cloud-sleuth|micrometer-tracing|brave"
  - "spring-cloud-dependencies|spring-cloud-starter-parent|spring-cloud\\.version|Hoxton|Greenwich|Finchley"
  - "springfox|springdoc|GroupedOpenApi|io\\.swagger\\.v3"
cases: [spring_boot, spring_legacy, msa]
phases: [spring, restructure]
---
# Spring Cloud Netflix, Sleuth, springfox on Boot 4 (see docs/ADVISORIES.md)

These libraries are EOL. The run never blocks on them: the build goes as far as it can and the report's
Handover section tells the owning team what to replace. In the fix loop, make the code COMPILE with the
smallest change; do NOT start a library migration the advisory says the team owns (ribbon/zuul).

## Release train
- Spring Cloud 2025.1.x is the Boot 4.0 train (`UpgradeSpringCloud_2025_1`, part of the Boot 4.0 umbrella,
  bumps `spring-cloud-dependencies` / `spring-cloud.version` and org.springframework.cloud:* to 5.0.x).
- Trains older than 2020.0 (Hoxton, Greenwich …) still managed Netflix modules; 2020.0+ do not. A Netflix
  starter without an explicit version then fails with "dependencies.dependency.version is missing".
  Minimal fix: `version: null` on that dependency (sbmig fills the as-is version; the Handover lists it).

## Hystrix → Resilience4j
- A recipe replaces Hystrix: `com.company.migrate.HystrixToResilience4j` (`knowledge/recipes/base/hystrix-to-resilience4j.yml`,
  recipe set `openrewrite.recipes.hystrix_resilience4j`) runs in the one OpenRewrite run whenever the analyzer found
  `hystrix`, before the Boot / Framework sets. What it cannot port reaches the fix loop with the section below.
- What it does: `spring-cloud-starter-netflix-hystrix` / `-starter-hystrix` → `spring-cloud-starter-circuitbreaker-resilience4j`
  WITHOUT a version (the as-is Hystrix version is removed before the swap; the Spring Cloud BOM manages the new starter —
  the restructure imports the BOM when nothing else manages Spring Cloud), `hystrix-javanica` / `hystrix-core` / the
  dashboard starter removed, `@HystrixCommand` → `@CircuitBreaker` (io.github.resilience4j.circuitbreaker.annotation),
  `commandKey` → `name`, otherwise `name = "default"`, `fallbackMethod` kept, Hystrix-only attributes and nested
  `@HystrixProperty` removed, `@EnableHystrix` / `@EnableCircuitBreaker` / `@EnableHystrixDashboard` deleted.
  `@CircuitBreaker` comes from `resilience4j-annotations` (the starter → spring-cloud-circuitbreaker-resilience4j →
  resilience4j-spring-boot3 → resilience4j-spring6).
- Not ported by the recipe: `extends HystrixCommand` / `HystrixObservableCommand`, `HystrixRequestContext`,
  `org.springframework.cloud.netflix.hystrix.*` configuration, dashboards. With the Hystrix artifacts gone they do not
  compile; the errors (`package com.netflix.hystrix does not exist`, a caller's `cannot find symbol execute()`) come
  to the fix loop.

## fix-loop: hystrix
Rewrite, do not re-add: the recipe replaced the Hystrix starter with `spring-cloud-starter-circuitbreaker-resilience4j`
and removed `hystrix-core` on purpose; never put `com.netflix.hystrix:*` back into the pom. Keep every public signature
so callers still compile (a caller's `cannot find symbol execute()` is fixed by porting the command class it calls).
- `class X extends HystrixCommand<T>` (`run()` / `getFallback()`, called with `.execute()` / `.queue()`): turn it into
  a plain class that keeps the public entry point (`public T execute()`), runs the former `run()` body through a
  Resilience4j circuit breaker — `io.github.resilience4j.circuitbreaker.CircuitBreaker` (on the classpath via
  `spring-cloud-starter-circuitbreaker-resilience4j`), `CircuitBreaker.ofDefaults("<commandKey or class name>")`
  (or a registry bean when one exists) and `circuitBreaker.executeCallable(...)` / `decorateSupplier(...)` — and
  returns the former `getFallback()` value from a `catch (Exception e)` around that call. Drop the
  `super(HystrixCommandGroupKey.Factory.asKey(...))` constructor call. `.queue()` → wrap in `CompletableFuture`.
- `HystrixObservableCommand`: same shape with `Observable.fromCallable` → a `Supplier`/`Callable` through the
  circuit breaker; `HystrixRequestContext` and `HystrixRuntimeException` have no equivalent — remove them and let the
  original exception propagate into the fallback catch.
- `org.springframework.cloud.netflix.hystrix.*` (dashboard, `HystrixCommands` for WebFlux): delete the dead
  configuration; dashboards/Turbine are replaced by Micrometer/Actuator metrics (team work, see Handover).
- `cannot find symbol CircuitBreaker` means the new starter is missing from the module that uses the annotation
  (a project that declared only `hystrix-javanica`, which the recipe removes without a replacement): add
  `org.springframework.cloud:spring-cloud-starter-circuitbreaker-resilience4j` without a version.
- Mark every hand-ported class with a `// MIGRATION-TODO: review Resilience4j config (instance name, timeouts)`
  comment so the owning team finds it; the Handover points at the file as well.

- Runtime work for the team (not the loop): `resilience4j.circuitbreaker.instances.<name>` / `configs.default`,
  `hystrix.command.*.execution.isolation.thread.timeoutInMilliseconds` → `resilience4j.timelimiter.*`,
  a trailing `Throwable` parameter on every fallback method, `spring-boot-starter-aspectj` for the annotation
  aspect, and no more thread-pool isolation (use a Resilience4j bulkhead if needed).

## completion: hystrix
The build passes; finish the Hystrix → Resilience4j replacement. Finished means, per leftover kind:
- dependency / management: no `com.netflix.hystrix:*` and no `org.springframework.cloud:spring-cloud-starter-netflix-hystrix*`,
  `spring-cloud-starter-hystrix*`, `spring-cloud-netflix-hystrix*` entry in any pom (`<dependencies>` and
  `<dependencyManagement>`). The replacement is `org.springframework.cloud:spring-cloud-starter-circuitbreaker-resilience4j`
  WITHOUT a version (the Spring Cloud BOM manages it). Never touch `spring-cloud-starter-netflix-eureka-client`: it is
  not end-of-life.
- import: no `com.netflix.hystrix.*` / `org.springframework.cloud.netflix.hystrix.*` import is left: port the class as in
  `## fix-loop: hystrix` (a class that `extends HystrixCommand` becomes a plain class running its body through
  `io.github.resilience4j.circuitbreaker.CircuitBreaker`), delete dead dashboard configuration.
- usage `hystrix.fallback-throwable` (the listed source file): every method of that file named by
  `fallbackMethod = "x"` of a Resilience4j annotation has the annotated method's parameters PLUS a trailing
  `Throwable` parameter (`public T x(<same params>, Throwable t)`), same return type. Add the parameter (or an
  overload with it); keep the old signature when other code calls it.
- usage `hystrix.aspect-starter` (the listed pom): that pom's `<dependencies>` declares
  `org.springframework.boot:spring-boot-starter-aspectj` WITHOUT a version (the Boot BOM manages it; there is no
  `spring-boot-starter-aop` on Boot 4). A `<dependencyManagement>` entry is not enough. Without it the annotations
  do nothing at run time.
- Setting files (`application*` / `bootstrap*`) are never edited by this task and are not shown to you: `hystrix.*`
  keys that are left are listed for the owners.

## completion: sleuth
The build passes; finish Sleuth → Micrometer Tracing. Finished means, per leftover kind:
- dependency / management: no `org.springframework.cloud:spring-cloud-sleuth-*` / `spring-cloud-starter-sleuth`
  entry in any pom, in `<dependencies>` AND `<dependencyManagement>` (also a copy of the entry in a module pom). A
  project that used a Zipkin variant gets `org.springframework.boot:spring-boot-starter-zipkin` WITHOUT a version (it
  brings `spring-boot-micrometer-tracing-brave`, `spring-boot-zipkin`, `micrometer-tracing-bridge-brave`).
- import: no `org.springframework.cloud.sleuth.*` import: `Tracer` / `Span` → `io.micrometer.tracing.*`.
- usage `sleuth.tracing-bridge` (the listed pom): its `<dependencies>` declares
  `org.springframework.boot:spring-boot-starter-zipkin` (Zipkin) or `spring-boot-starter-opentelemetry`, or
  `spring-boot-micrometer-tracing-brave` with a bridge; a bare `micrometer-tracing-bridge-brave` alone does NOT
  trace on Boot 4.
- Setting files are never edited by this task and are not shown to you. The keys the recipes could not move
  (`spring.sleuth.*`, `spring.zipkin.*`) and the Zipkin endpoint value (`management.tracing.export.zipkin.endpoint` =
  the old base URL + `spring.zipkin.api-path`, default `/api/v2/spans`) are listed for the owners.

## completion: springfox
The build passes; finish Springfox → springdoc-openapi. Finished means, per leftover kind:
- dependency / management: no `io.springfox:*` and no `io.swagger:swagger-annotations` entry in any pom (the
  OpenAPI 3 annotations come from `io.swagger.core.v3:swagger-annotations-jakarta` or springdoc).
- import: no `springfox.documentation.*` / `io.swagger.annotations.*` import: `@Api` → `@Tag`, `@ApiOperation` →
  `@Operation`, `@ApiParam` → `@Parameter`, `@ApiModel` / `@ApiModelProperty` → `@Schema`
  (`io.swagger.v3.oas.annotations.*`); a `Docket` bean → a `org.springdoc.core.models.GroupedOpenApi` bean (group,
  `packagesToScan`, `pathsToMatch`); `ApiInfo` → `io.swagger.v3.oas.models.info.Info` on an `OpenAPI` bean; dead
  helper code is deleted.
  With two or more `Docket` beans in the reactor the recipe converts none of them: port each one to its own
  `GroupedOpenApi` bean (one group per Docket).
- usage `springfox.springdoc-dependency` (the listed pom): its `<dependencies>` declares
  `org.springdoc:springdoc-openapi-starter-webmvc-ui` because sources of the module use `org.springdoc.*` types
  (a WebFlux module, one with `spring-boot-starter-webflux` and no `spring-boot-starter-web` / `-webmvc`, takes
  `org.springdoc:springdoc-openapi-starter-webflux-ui` instead).
  When you add it, leave the version `null`: springdoc is not managed by the Boot BOM, and sbmig writes the
  repository's newest release.
- usage `springfox.openapi-annotations-dependency` (the listed pom): its `<dependencies>` declares either that
  starter or `io.swagger.core.v3:swagger-annotations-jakarta` (a module that only carries the annotations, e.g.
  DTOs, needs no springdoc starter). A `<dependencyManagement>` entry is not enough.
- Setting files are never edited by this task and are not shown to you: `springfox.*` keys are listed for the owners.

## Ribbon / Zuul
- `org.springframework.cloud.netflix.ribbon.*` / `.zuul.*` are gone from every current train. If code does not
  compile, keep the as-is starter (`version: null` → sbmig fills the as-is version); the team moves to Spring Cloud LoadBalancer
  (`@LoadBalanced` stays valid) / Spring Cloud Gateway server-webmvc.

## Feign
- `spring-cloud-starter-feign` → `spring-cloud-starter-openfeign` (renamed by the umbrella);
  `org.springframework.cloud.netflix.feign.*` → `org.springframework.cloud.openfeign.*`
  (`@FeignClient`, `@EnableFeignClients`). `com.netflix.feign.*` (8.x) → `feign.*` (io.github.openfeign).

## Sleuth → Micrometer Tracing
- `MigrateCloudSleuthToMicrometerTracing` (in the Boot 3.0 chain): `spring-cloud-starter-sleuth` →
  `io.micrometer:micrometer-tracing-bridge-brave` (Boot-managed — drop any explicit 1.0.x version it pinned),
  `org.springframework.cloud.sleuth.Tracer` → `io.micrometer.tracing.Tracer`, `spring.sleuth.*` →
  `management.tracing.*`, log pattern `%X{traceId}/%X{spanId}`.

## springfox → springdoc
- `SpringFoxToSpringDoc` (in the Boot 2.6 chain) removes io.springfox, converts `io.swagger.annotations` to
  `io.swagger.v3.oas.annotations` (`@Api` → `@Tag`, `@ApiOperation` → `@Operation`, `@ApiParam` → `@Parameter`,
  `@ApiModelProperty` → `@Schema`) and the Docket bean to `GroupedOpenApi` or springdoc.* properties;
  `UpgradeSpringDoc_3_0` then renames `springdoc-openapi-ui` → `springdoc-openapi-starter-webmvc-ui` 3.0.x.
- Leftover `springfox.documentation.*` imports after the recipe: delete the dead helper code (or replace
  `ApiInfo` with `io.swagger.v3.oas.models.info.Info`); never re-add springfox.
