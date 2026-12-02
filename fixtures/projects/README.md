# Fixture projects

Small but real Maven projects used as the sbmig test corpus (unit tests read them; integration tests and
`scripts/e2e.py` build and migrate them). Each fixture has a `README.md` (exact as-is build command), an
`expected.json` — what `sbmig analyze` should report **plus an `expect` block**, the asserted outcome of `sbmig run` —
and (v2, flow-v2) a `sbmig.e2e.yml` with a **replayed fake LLM** (`replay/llm-NNN.json`) and its **own KB dir** under
`out/`. Happy-path fixtures use only Maven Central; scenario fixtures may need the simulated in-house libraries in
`fixtures/libs/` (installed by `fixtures/libs/install.sh`).

> The `expect` blocks and this matrix describe the **v2 flow** (one OpenRewrite run → restructure → LLM structure
> review → build → script fix loop, docs/v2/PLAN-v2.md). The per-fixture READMEs describe the as-is project and the v2
> outcome (the v1 outcomes — handlers, KB recipes — are in tag `company-v1`); the `expect` block is what is asserted.

## Matrix (v2)

Catalog IDs are the fixtures' scenario labels (kept from the first error catalog; the IDs still cited by the code are in
`docs/ERROR-HANDLING.md`). "LLM" = `llm_usage.calls` of the run (the structure review is always
one of them); "scripts" = the fix-script attempts by mode (`new` = the LLM writes v1, `augment` = the LLM extends the
previous version, `reuse` = a stored version runs again without an LLM call). Measured on real Maven, 2026-10-27.

| fixture | case | catalog | as-is JDK | review (replayed) | scripts / cases | v2 outcome (`expect`) |
|---|---|---|---|---|---|---|
| `pure-java` | `pure_java` | — | 8 | ok | new 1: JAXB `jakarta.xml.bind` (adds `jakarta.xml.bind-api` + `jaxb-runtime`, unversioned) → build_ok; the other 9 JAXB cases of the module are deferred behind that pom change and vanish with the rebuild | success, 2 LLM; **fills the shared KB `out/e2e/kb-jaxb`** (reuse scenario) |
| `servlet-tomcat` | `servlet_tomcat` | — | 8 | warning (servlet-api scope) | — | success, 1 LLM, commons-io → 2.19.0 |
| `spring5-xml` | `spring_legacy` | — | 8 | 2 warnings | — (v2.1o: `UpgradeSpringFramework_7_0` converts `WebMvcConfigurerAdapter` / `HandlerInterceptorAdapter` itself; before: new 2) | success, 1 LLM, slf4j-api → 2.0.17 |
| `boot2` | `spring_boot` | — | 11 | warning (lombok.version) | — | success, 1 LLM, commons-lang3 → 3.17.0 |
| `boot3` | `spring_boot` | — | 21 | ok | new 1: `@JsonComponent` → Boot 4 `@JacksonComponent` | success, 2 LLM, guava → 33.4.8-jre |
| `msa` | `msa` | — | 11 / 21 | ok | — | success, 1 LLM; per-service properties as in round 9 |
| `boot2-javax-lib` | `spring_boot` | X1 | 11 (+ `install.sh`) | warning (javax in-house lib) | new 2 (2 cases × 1 request: the analysis-only answer is a v2.1y decline, no second ask) | **blocked** `external_javax_api` `com.company.legacy:legacy-web-lib` (×2 cases, the classifier's reason kept), exit **2**, 3 LLM; `libraries.discover_jakarta_builds: false` in its yml since v2.1z-e (the local libs hold jakarta builds 2.0.0 / 3.0.0 that the `sbmig-jakarta` pre-try would otherwise apply) |
| `boot2-javax-lib-optional` | `spring_boot` | X1 | 11 (+ `install.sh`) | ok | — | legacy-web-lib bumped `1.0.0→2.0.0`, success, 1 LLM |
| `euckr-legacy` | `pure_java` | E1 | 8 + `-Dfile.encoding=MS949` | ok — v2.1x D-M7: the restructure writes `project.build.sourceEncoding` MS949 into `module/comp-jar/pom.xml` itself (before: **critical** + a review script) | — | success, 1 LLM; `Greeting.java` / `NoticeFormatter.java` still cp949 with the Korean literals |
| `enforcer-java8-werror` | `pure_java` | E4, E5 | 8 | warning | new 2: requireJavaVersion `[1.8,9)` → `[21,)`; then `-Werror` dropped (JDK 21 `[removal]` lint; `-Xlint:all` kept, MIGRATION-TODO) | success, 3 LLM; recipe run at rung `tolerant` with `enforcer.skip` + `maven.compiler.failOnError=false` (v2.1z-cr; before: rewrite-failed) |
| `missing-artifact` | `pure_java` | X3 | 8 + ghost repo tail | warning (ghost-lib unmanaged) | new 1 (no script: the artifact does not exist — a v2.1y decline, no second ask) | **blocked** `artifact_not_found` `com.company.nonexistent:ghost-lib` (the classifier's reason kept), exit **2**, 2 LLM, ≤ 240 s |
| `msa-shared-lib` | `msa` | S1 | 18 | 2 warnings | — (v2.1z-cr: order-service's recipe run reaches rung `nofork-stubs`, `shop-common` staged in a run-private repository, and converts the `javax.validation` imports and `RestTemplateBuilder` itself; before: rewrite-failed + new 3, whose replays stay for `openrewrite.ladder: false`) | success, 1 LLM; `common` on jakarta without mandatory deps |
| `boot2-cloud-legacy` | `spring_boot` | advisories | 11 | 2 warnings (hystrix pin, springfox.version) | new 1: `@EnableCircuitBreaker` removed (MIGRATION-TODO) | success, 2 LLM; springfox / sleuth / cloud train replaced by the Boot 4 umbrella, **hystrix guide / still-present** (no advisory recipes in v2) |
| `boot2-method-rename` | `spring_boot` | X2 | 11 (+ `install.sh`) | ok | new 1: one case for both call sites (`clientIp(` → `remoteClientIp(` on the reported lines) | success, 2 LLM, legacy-web-lib `1.0.0→3.0.0`, script stored as v1 |
| `boot2-hystrix-command` | `spring_boot` | advisory | 11 | warning (hystrix pin) | — | success, 1 LLM: v2 keeps the Hystrix starter, `InventoryCommand` still compiles against it (hystrix still-present, handover) |
| `multi-module-merge` | `spring_boot` | layout `merge` | 11 | ok | — | success, 1 LLM; merge as in round 7b |
| `legacy-external-config` | `spring_legacy` | externalized config | 8 | warning (spring.version left) | — | success, 1 LLM; properties inventory + placeholders as in round 8 |
| `java6-legacy` | `pure_java` | S8 | 8 | 2 warnings (bootclasspath, surefire 2.4.3) | new 2 + **reuse 1**: `--boot-class-path` dropped; then the JAXB case **reuses pure-java's stored v1 without an LLM call** (improved — the Base64 case is still there); `sun.misc.BASE64*` → `java.util.Base64` | success, 3 LLM; **`kb.after: pure-java`** (reuse scenario) |
| `multi-module-conflict` | `spring_boot` | merge conflict | 11 | ok | new 1: `farewell(String)` from the dropped web copy (shown as reference) added to the kept `Shared.java` | success, 2 LLM |
| `legacy-ibatis` | `spring_legacy` | advisory `ibatis2` | 8 | warning (iBATIS 2) | new 1: the LLM declines a blind MyBatis port (no script) → v2.1y classifies the answer `declined`, the case is BLOCKED `needs_owner` and its two same-file cases with it, no further LLM call (before: 3 cases × 3–4 requests, `repeated_failure`) | **blocked** `needs_owner` ×3, exit **2**, 2 LLM, ibatis2 guide / still-present |
| `legacy-role-parents` | `spring_boot` | company rule | 11 | warning (`boot-jar` not `*-boot`) | — | success, 1 LLM; poms only (round 9b/9c) |
| `company-boot-single` | `spring_boot` | v2.1z-bf company layout: the single-module Boot app is split (`layout.boot_single_module: split`, the default) into `shop-back` (every source incl. the controllers, `ProductServiceTest`), `shop-front` (`static/css/shop.css`, `templates/home.html`) and `shop-boot` (`ShopApplication`, `application.properties`, the `@SpringBootTest`) | 11 | ok | — | success, 1 LLM; the final build packages the three modules and the boot jar carries the front and back jars |
| `company-boot-wrap` | `spring_boot` | v2.1z-bf the `company-boot-single` sources before the split, with `layout.boot_single_module: wrap`: everything wrapped into `shop-boot` (the earlier treatment) | 11 | ok | — | success, 1 LLM |
| `company-spring5-web` | `spring_legacy` | company layout | 11 | warning (spring.version) | — | success, 1 LLM |
| `webapp-bundled-jar` | `spring_legacy` | v2.1z-i `company-spring5-web` renamed `vault` + `WEB-INF/lib/acme-seed-1.0.jar` (vendor crypto jar, no pom.properties) that no pom declares; `CryptoUtil` imports `com.acme.seed.Seed` | 11 — **fails by design** (`package com.acme.seed does not exist`; the IDE build saw the jar, Maven never did) | ok | — | success, 1 LLM; analyze lists the jar (`bundled-jars`, journal `bundled_jars`, `logs/bundled-jars.json`); the zero-LLM pre-try `sbmig-bundled` copies it to `vault-back/lib/`, declares it `system` scope at `${project.basedir}/lib/acme-seed-1.0.jar` and sets `includeSystemScope` on `vault-boot`'s spring-boot-maven-plugin (journal `bundled_jar_wired`, Handover "bundled jar `acme-seed-1.0.jar` …"); the company run of 2026-11-04 had the fix LLM decline for lack of coordinates → BLOCKED `needs_owner` |
| `company-servlet-jsp` | `servlet_tomcat` | company layout: WAR | 8 | 2 warnings (javax jstl, servlet-api scope) | — | success, 1 LLM |
| `servlet-webxml-legacy` | `servlet_tomcat` | W1 | 8 | ok | — | success, 1 LLM; `WebXmlRegistrations`; JSPs keep `javax.servlet` (not compiled — see open points) |
| `servlet-nonstandard-dirs` | `servlet_tomcat` | E12, W1 | 8 | 1 warning (pinned maven-resources-plugin); v2.1m: the restructure writes `nonFilteredFileExtensions` xlsx / mp4 itself, so the review no longer finds a critical issue | — | success, 1 LLM; `sample.xlsx` / `intro.mp4` byte-identical in `target/classes` |
| `boot2-fix-failures` | `spring_boot` | X2, error cases | 11 (+ `install.sh`) | ok | **new 1 + augment 1**: v1 replaces only `clientIp(request)` (ClientIpFilter) → **partial**, rolled back; v2 (parent 1) renames on every reported line → build_ok | success, 3 LLM; **augment scenario** |
| `ear-sibling-poms` | `servlet_tomcat` | aggregator, EAR | 11 | warning (javax jstl) | — | success, 1 LLM |
| `servlet-war-overlay` | `servlet_tomcat` | war overlay | 11 (+ `install.sh`) | ok | — | success, 1 LLM |
| `boot2-rewrite-excluded` | `spring_boot` | E13, E14 | 11 | ok | new 2: `javax.persistence` FQNs in the excluded `vendor/` file; then `ListCrudRepository<Member, Long>` added to the excluded repository (save / findAll / deleteById) | success, 3 LLM |
| `boot2-qlrm-javax` | `spring_boot` | X1b | 11 | warning (QLRM 1.7.1) | new 1: `ch.simas.qlrm:qlrm` → `org.qlrm:qlrm:4.2.1` | success, 2 LLM |
| `spring5-security-batch` | `spring_legacy` | round 10 | 8 | 1 warning; v2.1o: the restructure removes the as-is `spring-batch.version` / `spring-security.version` (override the Boot BOM's properties) and the dead `spring.version` itself and drops the parent-managed explicit versions — before: 3 critical + a review script | new 6: `spring-security-access`, `PathPatternRequestMatcher`, Base64 (then the `catch (IOException)` it leaves, a new case), Spring 7 path-matching / `HttpHeaders` API — the `SecurityFilterChain` lambda DSL comes from the plan's Security chain since v2.1l, the Batch 6 packages and `JobBuilder` / `StepBuilder` from the plan's Spring Batch 6 set since v2.1w (`spring-batch` detected; before: new 8, 9 LLM) | success, 7 LLM |
| `ant-webapp` | `servlet_tomcat` | v2.1j Ant → pom, company layout: WAR | — (Ant, stub jars) | warning (system-scope in-house jar) | — | success, 1 LLM; pom.xml synthesized at intake (jars: pom.properties / name table / unknown → `system` / unused → dropped), root war pom → aggregator, Handover `install:install-file` line |
| `sibling-aggregator-dup` | `servlet_tomcat` | v2.1k no root pom, single top aggregator, EAR | 8 (from `APP/`) | ok | — | success, 1 LLM; intake generates a root pom listing only `APP` (`APP/pom.xml` aggregates `../DEV`, `./EAR`, `./BATCH`), OpenRewrite and the restructure run from the root (`dup-boot` WAR / `dup-back` / `dup-front`) |
| `rootless-unlisted-module` | `servlet_tomcat` | 2026-11-02 no root pom, lone aggregator beside an unlisted, unlinked pom (`APP/TOOLS`) | 8 (from `APP/`) | ok | — | success, 1 LLM; the only aggregator (`APP/pom.xml`) becomes the generated root, `APP/TOOLS` is left out and named in the Handover (`poms left out of the generated root …`); the company run of 2026-11-02 had aborted `no-root-pom` on this shape |
| `rootless-eclipse-war` | `spring_legacy` | no root pom, `APP` aggregates `../DEV`, an Eclipse-layout WAR (war plugin `webResources`, antrun); older local layout | 8 (from `APP/`) | ok | — | success, 1 LLM; `module/comp-jar` copies what the war plugin copied into `WEB-INF/classes` (`copy-resources` executions: `src` at `process-resources`, the antrun-made `applicationContext.xml` at `prepare-package`) and the root context `/WEB-INF/classes/applicationContext.xml` is imported from the file the as-is WAR packaged there (`DEV/src/applicationContextWeb.xml`); the packaging check still finds 5 web files of the as-is WAR in no result artifact (this layout has no front module): `packaging.state: missing`, resources 9 of 9 found |
| `company-eclipse-war` | `spring_legacy` | the `rootless-eclipse-war` project under made-up names (`tally`) on the company layout with role parents | 8 (from `APP/`) | ok | — | success, 1 LLM; `tally-back` copies the `WEB-INF/classes` webResources by `copy-resources` executions (resource 9 of 9), `tally-front` holds the pages: `packaging.state: ok`; the generated `Application` imports `legacy-config/applicationContext.xml` with the content of `applicationContextWeb.xml`; the built WAR was started by hand (`java -jar`): the root context loads |
| `hollow-reactor` | `servlet_tomcat` | v2.1z-c hollow reactor: the WAR pom's roots hold only web.xml; the java / JSP live in `DEV/s10`, the css in `STATIC/` | 8 | ok | — | build ok but **not a success** (exit 2, `attn=hollow-reactor`): flag `hollow-reactor`, journal `hollow_reactor`, Handover first line `the Maven reactor compiles no sources: 1 java, 1 jsp, 1 web files lie outside its modules (DEV: java 1, jsp 1; STATIC: web 1) …`; nothing is mapped yet (tree profile = next increment) |
| `servlet-javax-grid` | `servlet_tomcat` | v2.1z-e vendor grid library on javax (`com.example.grid8:grid8:1.0.6` from fixtures/libs); the repository also holds `1.1.15` (javax) and `2.0.5-jakarta` (jakarta, silent pom) | 8 | ok | — | success, 1 LLM; after the recipes the servlet hands jakarta types to the javax grid API → `external_javax_api`; the jakarta build discovery verifies `2.0.5-jakarta` by its version qualifier and the zero-LLM pre-try `sbmig-jakarta` swaps `gridapp-back/pom.xml` to it (⚠ major upgrade in the Handover) — no LLM fix call |
| `boot-stray-pom-copy` | `spring_boot` | v2.1z-h a Boot 2.7 aggregator + `shop-boot`, and `shop-boot/bin/` = a whole copy of the module (pom.xml with the same coordinates, .project, src) that nothing lists | 11 | ok | — | success, 1 LLM; the intake ignores the copy (`stray-pom-ignored`, journal `stray_pom_ignored`, Handover `pom copy ignored: …`), the root keeps `[shop-boot]`, the copy stays untouched; the company run of 2026-11-03 had the structure review list `boot/bin` → Maven `duplicated in the reactor` |
| `boot-asis-parent-unpublished` | `spring_boot` | v2.1z-ag the `company-boot-single` sources (so it is split into `shop-back` + `shop-boot` too since v2.1z-bf; it has no web files, hence no front module), but the parent is the company-parent stand-in g:a at `2.7.18-NOT-PUBLISHED` (in no repository) | 11 (fails by design: `Non-resolvable parent POM`) | ok | — | success, 1 LLM; the first OpenRewrite run fails on the parent, sbmig sets the configured `4.1.0` in `pom.xml` (commit `transform: as-is parent …`, journal `asis_parent_aligned`, flag `asis-parent-aligned`, Handover line) and the recipes run once more; no `aborted:parent-not-found`, no `infra:repository` |
| `adf-jdev` | `servlet_tomcat` | v2.1z-d Oracle ADF (JDeveloper) workspace in `DEV/s10` behind a packaging pom (`APP/WEB`) — all four evidence families | 8 (from `APP/`) | — | — | **rejected at analyze** (two or more ADF evidence families; `intake.adf_policy: stop`): "ADF 프로젝트라 변환이 불가능합니다", flag `adf-project`, exit 3, `attn=aborted,adf-project`, Handover first line + `## ADF sizing` with the evidence (1 entity / `EMP`, 1 VO, 1 AM, 1 pageDef, 1 task flow, 2 pages, 2 of 3 java on ADF); no Maven / LLM call, nothing moved |
| `legacy-external-parent` | `spring_legacy` | v2.1l as-is parent = OLD in-house parent (local stand-in `legacy-parent`) managing commons-text / commons-csv, declared without versions | 0 | ok | — | success, 1 LLM; the restructure pins both versions from the as-is effective pom (the Boot 4.1 BOM manages neither), `spring-context` 6.2.12 → managed, Handover ⚠ carried over; v2.1n trigger scenario: the local optional commons-lang3 (`when_present: commons-text`, `replaces: false`) is added next to commons-text |
| `spring5-legacy-startup` | `spring_legacy` | v2.1x legacy Spring context at conversion time (company layout: WAR) | 8 + `-Dfile.encoding=MS949` | ok | — | success, 1 LLM; only the `contextConfigLocation` entries imported (`src/test` XML skipped, `<import>`ed XML copied next to them), EUC-KR copy byte-identical, `spring.main.allow-*` + `spring.servlet.encoding.*` (EUC-KR) + `register-default-servlet` + multipart limits written, JNDI bean marked `MIGRATION-TODO`, `/WEB-INF` / `${env}` locations rewritten in the copies, CommonsMultipartResolver removed from the copy, xss `DelegatingFilterProxyRegistrationBean`, `jakarta.servlet-api` provided again, MS949 `sourceEncoding` on `shop-back`; 12 Handover sentences asserted |
| `filtered-binary-resources` | `spring_legacy` | v2.1m `<filtering>true</filtering>` resources holding `fonts/app.woff2` + an unknown `data/items.dmdb` (NUL bytes) | 0 | ok | — | success, 1 LLM; the restructure writes maven-resources-plugin `nonFilteredFileExtensions` `dmdb, woff2` into `binres-back/pom.xml` before the first build (v1 handler E12 restored as a restructure rule), both binaries byte-identical in `target/classes`, `application.properties` still filtered |
| `fw-direct` | `servlet_tomcat` | v2.1z-ak framework project: declares the framework core stand-in `com.example.fw:example-fw-core:1.0.0` (`fixtures/libs/example-fw`); javax servlet / filter, a JSP with a javax import + scriptlet | 8 (+ `install.sh`) | — (not planned) | — | reduced scope `jdk-jakarta`: flag `framework-project`, evidence `direct`, one MS949 source and no `sourceEncoding` (as-is: `-Dfile.encoding=MS949`) → sbmig writes `project.build.sourceEncoding` MS949, plan exactly `transform.rewrite` → `transform.jsp_jakarta` → `verify.build`, no restructure / review; success, **0 LLM**; war, no parent, no modules, core still 1.0.0, sources + JSP on jakarta |
| `fw-parent` | `servlet_tomcat` | v2.1z-ak the same sources; `<parent>` = `example-fw-parent:1.0.0`, which declares the core in its `<dependencies>`; the pom never declares it | 8 (+ `install.sh`) | — (not planned) | — | as `fw-direct` with evidence `parent` (as-is effective pom); the `<parent>` unchanged |
| `fw-transitive` | `servlet_tomcat` | v2.1z-ak declares only `example-fw-web:1.0.0`, which depends on the core | 8 (+ `install.sh`) | — (not planned) | — | as `fw-direct` with evidence `transitive` (`dependency:tree` at analyze, `via` web → core; `framework.transitive: apply` default); `framework.recipe_sets` adds `servlet_jakarta_10` (`RemovalsServletJakarta10`) |
| `fw-transitive-note` | `servlet_tomcat` | v2.1z-ak the `fw-transitive` tree with `framework.transitive: note` | 8 (+ `install.sh`) | ok | — | flag `framework-project`, scope **`full`**: the ordinary migration (restructure `module/comp-jar` + `module/boot-jar`, review), success, 1 LLM |
| `fw-build-error` | `pure_java` | v2.1z-aw framework project (direct core stand-in) whose `App.java` calls `System.runFinalizersOnExit`, removed in Java 11 | 8 (+ `install.sh`) | — (not planned) | — | reduced scope, `framework.fix_loop: false` (set in its yml): converted, built ONCE, the build fails; no fix loop (`verify_loop_skipped`), **0 LLM**, exit 2, the error unresolved with the note, the hand-over line first |
| `fw-pom-ms949` | `pure_java` | v2.1z-ay framework project (direct core stand-in) whose `pom.xml` declares UTF-8 but is saved as MS949 (Korean comment, `<name>`, `<description>`); `Greeting.java` uses `new Integer(5)` | 8 (+ `install.sh`) | — (not planned) | — | reduced scope: before the conversion the declaration becomes `EUC-KR` (commit `transform: pom encodings corrected`, journal `pom_encodings`, flag `pom-encoding-corrected`, one hand-over line), then `rewrite OK`, one passing build, exit 0, **0 LLM**; the delivered pom decodes as EUC-KR with its Korean text unchanged; Korean report |
| `fw-convert-basic` | `spring_legacy` | v2.1z-cl framework project handled the conversion way (`framework.mode: convert`): `com.example.shop:shop-app` (core stand-in `example-fw-core`), two service XMLs (one with a router, one without), two `.example_sql` files, a copied MyBatis mapper, a project-own activity class `extends ExampleMyBatisSearch` and one with Java code only, JSPs with an include, an inline ajax call and a camelCase page link, an H2 datasource bean | — (the stand-in has no activity classes; never built as-is) | ok | — | intake commits `convert: generated Spring Boot project` (root pom + `shopApp-boot` / `-domain` / `-service` / `-store`, package `com.example.shop.shopApp`), flag `framework-converted`, no `framework-project`; plan `transform.rewrite` → `restructure.boot_pom` → `restructure.review` → `verify.build`; company parent + mandatory starters in the root, role parents on the modules; success, **1 LLM**; `shopApp-boot/target/shopApp.war` carries the JSPs, mappers and module jars |
| `fw-upgrade-basic` | `spring_legacy` | v2.1z-cn framework project handled the upgrade way (`framework.mode: upgrade`, `upgrade.min_version: 2.0.0`, `docs/FW-UPGRADE.md` U1): `com.example.shop:order-web` war without a parent on the core stand-in `example-fw-core:1.0.0`; `web.xml` with an mvc (`*.mvc`) and a json (`*.json`, `contextConfigLocation`) DispatcherServlet, the framework's encoding filter, a project filter and listener, session timeout; `applicationContext.xml` with the default core beans, the standard placeholder configurer, a dbcp pool of `${db.*}` placeholders, a DAO and a transaction bean on it (one through `<ref local>`), a project bean; a service XML and a `.example_sql` without a namespace; a JSTL JSP; logback `<level value>`; javax servlet sources | 8 (+ `install.sh`) | — (not planned) | — | intake plans the upgrade (`framework_upgrade_planned`); plan `transform.rewrite` (the full `spring_legacy` sets, forked run ok) → `transform.jsp_jakarta` → `transform.framework_upgrade` (commit `upgrade: framework on Spring Boot`: core `1.0.0→2.0.0`, parent `spring-boot-starter-parent:4.1.0`, `web.xml` + both dispatcher files removed, `application.properties`, `OrderWebApplication` + `WebXmlRegistrations`, alias `dataSource`→`shopDataSource`, javax `jstl` → jakarta pair) → `verify.build`; success, **0 LLM**; `target/order-web.war` starts and the JSTL page answers 200; the recipe-raised Spring version does not survive the upgrade (one Spring line in the war) |
| `fw-upgrade-reactor` | `spring_legacy` | v2.1z-cn the upgrade way on a reactor: `com.example.stock:stock-parent` (pom, no parent, `example-fw.version` and `spring.version` in `<dependencyManagement>`), `stock-core` (jar, `FwStrings`, `context/stock-core-context.xml`) and `stock-web` (war): `web.xml` with `classpath*:context/stock-*.xml` (matches a file in each module), a project filter and listener, mvc and json dispatchers and a third one (`report`, `*.do`) whose file holds a `SimpleUrlHandlerMapping` without `order`, `<mvc:annotation-driven/>` and `<mvc:interceptors>`; a second filter mapped by `<servlet-name>` of the mvc dispatcher; a `${stock.profile}` context location; an own `spring-framework-bom` 5.3.39 import in the web module; `applicationContext.xml` with a project placeholder configurer and the core beans, importing `stock-dao.xml` (dbcp pool with a **literal password**, U3) and `stock-common.xml`, which the web module's context file imports too (diamond) | 8 (+ `install.sh`) | — (not planned) | — | as `fw-upgrade-basic`; the pattern is imported as written, `allow-bean-definition-overriding`, the pool (its dbcp class kept) and the query beans stay in the XML, `report-servlet.xml` moved with `order` 10, without `annotation-driven`, its interceptor scoped to `/**/*.do`; the servlet-name filter on `*.mvc`; the `${…}` location imported as written; the own Spring BOM import removed (one Spring line, the Boot BOM's, in the war); success, **0 LLM**; `/stock/report.do` shows the jar module's bean, the diamond's bean and the interceptor's header; the password is in no file the upgrade wrote, no report, no journal |
| `fw-upgrade-rootless` | `spring_legacy` | v2.1z-co the upgrade way on the company shape: NO `pom.xml` at the project root; `APP/pom.xml` (`com.example.ledger:ledger-app`, pom, no parent) is parent and aggregator of `APP/BATCH` (jar, batch main class on `FwStrings`, a class the war uses), `APP/WEB` (war: `web.xml`, mvc and json dispatchers, a JSTL JSP; the `fw-upgrade-basic` sources without the datasource) and `APP/EAR` (`maven-ear-plugin`, packages the war; own groupId `com.example.ledger.deploy`); `DB/`, `STATIC/`, `DEV/` without a pom | 8 (from `APP/`, + `install.sh`) | — (not planned) | — | intake generates a root listing `APP` (`aggregator-generated`), the upgrade treats `APP/pom.xml` as the root (Boot parent, rows `APP`, `APP/BATCH`, `APP/WEB`, `APP/EAR`, no row `.`, application class in `com.example.ledger.boot`); success, **0 LLM**; then `finalize: generated root pom removed (APP)` (`aggregator-removed`, the hand-over line `no pom.xml at the project root: …`): no root pom in the project, `result.zip`, `changes.patch`, `codediff/`; `DB/` / `STATIC/` / `DEV/` byte-identical; the jar, the Boot war and the ear (with that war) are built |
| `versions-tidy` | `spring_boot` | v2.1z-cq the version tidy after the build: a Boot 2.7 reactor (`notes-core`, `notes-boot`, directories kept) pinning commons-codec 1.23.0 (both modules; `Base58` exists only from 1.23.0), HikariCP 7.1.0 and h2 2.5.252 above the Boot 4.1.0 BOM; `DataSourceBuilder` moved to `spring-boot-jdbc` | 11 | ok | new 1: adds `spring-boot-jdbc` WITH 4.1.0 (the fix loop removes it at once) and changes HikariCP → 7.0.2 (= BOM) and h2 → 2.3.232 (below the BOM) | success, 2 LLM; tidy `partial`: build 1 without all four versions fails (`Base58`), the `newer` commons-codec lines put back, build 2 passes; HikariCP (`same`) and h2 (`older`) end without a version; the boot jar carries commons-codec 1.23.0, HikariCP 7.0.2, h2 2.4.240 |
| `boot2-multi-nocompile` | `spring_boot` | v2.1z-cr the company's case: a Boot 2.7 reactor (`domain`, `api` → `domain`, `web` → `domain`, `api`) whose `domain` uses `sun.misc.BASE64Encoder`, so nothing compiles on JDK 21 as uploaded; Springfox, one `@HystrixCommand`, `spring-cloud-sleuth-zipkin`, Jackson `ObjectMapper`; company layout (directories kept) | 8 | ok | new 2: `BASE64Encoder` → `java.util.Base64`; then `springdoc-openapi-starter-webmvc-ui` 3.0.3 added to `web/pom.xml` (the recipes moved the annotations to OpenAPI 3 but added no springdoc dependency in the reactor) | success, 3 LLM; recipe run at rung **`tolerant`** (`maven.compiler.failOnError=false`, `tried: forked: compile: …`), 8 files, no `rewrite-failed`; hystrix / springfox / spring-cloud-bom `replaced`, **sleuth `still-present`** (a `spring-cloud-sleuth-zipkin` 3.1.10 management entry in every module pom, `spring.zipkin.base-url`, no tracing bridge); Jackson databind on `tools.jackson`, `com.fasterxml.jackson.annotation` kept |

### Reuse and augment scenarios

* **Reuse** (`pure-java` → `java6-legacy`, shared KB `out/e2e/kb-jaxb`): both fixtures hit the L2 case
  `compile|package_does_not_exist|jakarta.xml.bind` (case id `7a52b1cea8`). pure-java's replay answers it (v1 stored,
  credited `build_ok`); java6-legacy's replay has **no answer** for it — its second round runs the stored v1 (`reuse`,
  0 LLM calls) and the meta ends with 2 successes in 2 projects (`expect.scripts.stored` / `reuse_without_llm`, error
  record `fix_method: script_reuse`). Run order: `scripts/e2e.py` runs pure-java first (`DEFAULT_ORDER`) and clears
  `out/e2e/kb-jaxb` before it; java6-legacy's `expect.kb.after: pure-java` keeps the dir and turns a run without
  pure-java into a precondition mismatch (`--only pure-java,java6-legacy` to run the pair alone).
* **Augment** (`boot2-fix-failures`, own KB): the case `compile|cannot_find_symbol|com.company.legacy.web.LegacyRequestHelper.clientIp` (`21175ead2d`) gets v1
  (too narrow → `partial`, rolled back before the next attempt) and then v2 with `parent: 1` (`augment`, `build_ok`);
  both versions stay in `<kb>/scripts/21175ead2d/` (v1 `partials: 1`, v2 `successes: 1`), both error records
  `resolved` by `script_augment` with the history `partial → build_ok`.

### Replay format (`replay/llm-NNN.json`)

```json
{"note": "why this answer exists", "replay_role": "structure_review", "response": "<review>{…}</review>\n<script>…</script>"}
{"note": "…", "replay_role": "fix", "match": "case: 21175ead2d", "response": "<analysis>…</analysis>\n<script>\ndef fix(p):\n    …\n</script>\n"}
```

`llm-001.json` answers the structure review (one call; `<review>` JSON as in `sbmig/review/prompts/review_v1.md`, a
`<script>` only for critical issues). Every other entry answers fix-script requests whose user prompt contains its
`match` regex — `case: <case_id>` with `case_id = sha1(L2 signature_generic)[:10]` (`sbmig.kb.catalog.case_id_for`),
or `case: (?:id1|id2)` for one answer to several cases. The first unused matching entry answers, the last matching one
repeats (so two entries for one case = v1 then the augment), no match = "no fix". An answer with only `<analysis>`
is a deliberate "no script" (blocked scenarios). `tests/fixtures/test_fixture_projects.py` parses every entry and runs
sbmig's static script check on every script; a few scripts are also run against the fixture sources.

Optional artifacts from `config/artifacts.local-e2e.yml` (exactly 8) used directly (→ "optional bump" path):

| artifact | fixtures |
|---|---|
| `org.apache.commons:commons-lang3` | pure-java, boot2, boot2-javax-lib*, boot2-method-rename, boot2-fix-failures, boot2-rewrite-excluded, boot2-qlrm-javax, euckr-legacy, enforcer-java8-werror, missing-artifact, multi-module-merge/core, java6-legacy |
| `com.google.guava:guava` | pure-java, boot3 |
| `org.projectlombok:lombok` | boot2, boot2-javax-lib*, boot2-method-rename, boot2-fix-failures, boot2-rewrite-excluded, boot2-qlrm-javax, msa/order-service, msa-shared-lib/order-service |
| `com.fasterxml.jackson.core:jackson-databind` | spring5-xml |
| `commons-io:commons-io` | servlet-tomcat |
| `org.slf4j:slf4j-api` | spring5-xml |
| `com.company.legacy:legacy-web-lib` 2.0.0 | boot2-javax-lib-optional only (its `sbmig.e2e.yml` swaps it in for slf4j-api, still 8 entries) |
| `com.company.legacy:legacy-web-lib` 3.0.0 | boot2-method-rename, boot2-fix-failures (same swap, version 3.0.0) |

## Simulated in-house libraries (`fixtures/libs/`)

* `legacy-web-lib/v1.0.0` (Java 8, `javax.servlet` API) and `legacy-web-lib/v2.0.0` (Java 17, `jakarta.servlet`):
  `com.company.legacy:legacy-web-lib`, `LegacyRequestHelper(HttpServletRequest)` + `static clientIp(HttpServletRequest)`.
  `legacy-web-lib/v3.0.0` is the 2.0.0 jakarta build with `clientIp` **renamed** to `remoteClientIp` (no alias).
  `fixtures/libs/install.sh [local-repo]` installs all three (idempotent; `~/.m2` by default, `-Dmaven.repo.local=$1`
  otherwise).
* `ghost-lib/` (`com.company.nonexistent:ghost-lib:1.2.3`) is **never installed**; `ghost-lib/make-repo.sh <dir>` lays it
  out in a throwaway repo only for the as-is build of `missing-artifact`. `scripts/e2e.py` refuses to run that fixture
  if the jar is in `~/.m2` (`requires_absent`).
* `example-fw/` (v2.1z-ak): the in-house framework stand-in under placeholder coordinates — `com.example.fw:example-fw-core`
  (jar), `example-fw-web` (jar, depends on the core) and `example-fw-parent` (pom, declares the core in `<dependencies>`),
  all 1.0.0, plain Java without javax / jakarta in their API (built with JDK 21 `--release 8`). Used by the `fw-*`
  fixtures; their `sbmig.e2e.yml` sets `framework.artifacts`. A packaging-pom artifact counts as installed for
  `requires_libs` when its `.pom` is in the local repository.

## Running the e2e

```bash
scripts/e2e.sh                                    # recipes + advisories check, installs fixtures/libs, runs all fixtures
scripts/e2e.sh --only boot2-javax-lib,missing-artifact
scripts/e2e.sh --skip-libs --only euckr-legacy    # do not (re)install fixtures/libs
scripts/e2e.sh --only pure-java,java6-legacy      # the reuse pair always runs together, pure-java first
python scripts/e2e.py --expect-only               # print each fixture's expectations, run nothing
python scripts/e2e.py --install-libs --out out/e2e-x --llm-provider fake
```

For each fixture `scripts/e2e.py` runs `python -m sbmig.cli run fixtures/projects/<name> --config
config/artifacts.local-e2e.yml [--config fixtures/projects/<name>/sbmig.e2e.yml] --out out/e2e`, loads the run's
`report.json` + `journal.jsonl`, evaluates `expect` and prints a table with an `expect` PASS/FAIL column and the first
mismatch; `out/e2e/summary.md|json` hold the details (all mismatches). The exit code is non-zero if any fixture
mismatches (fixtures without `expect` must reach a successful final build). Missing report fields count as empty,
so an engine that does not yet produce e.g. `blocked` shows up as a FAIL with a readable reason, not a crash.
The table's `review` column is the structure-review verdict, `scripts` the fix-script attempts by mode
(`new 2, aug 1, reuse 1`). Fixtures run in `DEFAULT_ORDER` (then alphabetically); every fixture's KB dir is cleared
before its run except a `kb.after` fixture's, so a full run starts each scenario clean without manual cleanup.

### `expect` keys

| key | meaning |
|---|---|
| `success` / `exit_code` | `RunReport.success` and the CLI exit code (0 ok, 2 blocked/unresolved, 3 aborted) |
| `max_llm_calls` | `llm_usage.calls` ≤ n (missing = 0) |
| `max_duration_s` | wall-clock of the `sbmig run` process ≤ n |
| `blocked` | the exact set of blocked items by match: every expected `{reason, artifact "g:a", owner_class?, phase?}` must match ≥ 1 `BlockedItem` (top-level `blocked` or `phases[].blocked`), and every actual item must match an expected one; `[]` = nothing may be blocked |
| `flags` / `forbidden_flags` | each entry must (not) be in `RunReport.flags`; `regex:<re>` = full match |
| `optional_bumped` | each entry (`"g:a old→new"` or `regex:`) must appear in the bumps the engine recorded: `report.optional_bumped`, journal events carrying `optional_bumped`, or phase notes `optional bumped: …` |
| `unresolved_max` | `len(unresolved)` ≤ n |
| `journal_events` | each dict must be a subset of some `journal.jsonl` event, e.g. `{"event": "restructure", "ok": true}`; a list value must be equal; a key with dots is a path into nested values (`"evidence.0.source": "parent"`, negative indices from the end: `"evidence.0.via.-1"`); a `regex:<re>` string value must fully match |
| `journal_events_absent` | no `journal.jsonl` event may match any of these dicts (same matching rules) |
| `phases` | `{"restructure": "ok"}` — last result of that phase (`ok`/`FAIL`/`skipped`), or `absent` = the run has no result of that phase |
| `advisories` | each `{id, policy?, outcome?, recipe_source?, status?, library?, replacement?}` must match a `report.advisories[]` entry by `advisory_id`, every given field equal; `advisories_exact: true` forbids unlisted findings; `advisories_absent: [id]` must not be reported |
| `handover` | on `report.handover`: `changes_min`, `carried_over_min`/`carried_over_max` (`len(carried_over)`), `parent_before`/`parent_after` (`g:a[:v]` prefix), `java_*`/`spring_boot_*` (exact), `from_here_contains` (entries of `from_here`), `removed_contains`/`added_contains` (`g:a[:v]`) |
| `followups_contains` | each entry must match some `manual_followups` line |
| `kb` | `{dir, after?, candidates_min?, harvest_candidates_min?, recipes?}` — `dir` (relative to the repo, must be under `out/`; `scripts/e2e.py` deletes it before the run unless `after` is set) is the fixture's own `kb.dir` from its `sbmig.e2e.yml`; `after: <fixture>` (v2 reuse scenario) = continue the KB that fixture filled earlier in the same e2e run (not cleared; precondition mismatch when it did not run before); `candidates_min` counts the recipe documents in `<dir>/recipes/candidates/*.yml`; `harvest_candidates_min` is on `len(report.harvest.candidates_created)`; each `recipes[]` `{recipe, options, name?}` must match a document in `recipes/{candidates,active}/*.yml` (`name` equal when given) with a `recipeList` entry `{<recipe>: {…}}` whose options are a superset of `options` |
| `properties` | on `report.properties` (else `profile.properties`), the externalized-config inventory: `external_min`, `external` (keys that must be `external` findings), `absent` (keys that must not be), `external_in` (`{service: [keys]}`, MSA: external findings whose `service` is that deployable), `written` (⊆ `placeholders_written`), `placeholder_file_contains` (substrings of `placeholder_files[0]`) |
| `structure_review` | v2, on `report.structure_review`: `verdict` (or a list), `critical` / `critical_min` / `critical_max`, `warnings_min` / `warnings_max`, `issues_contain` (over `"<severity> <file>: <problem> -> <fix_hint>"`, `*_contains` rules), `sbmig_check` (an issue sbmig added itself, `(sbmig check) …`), `script_status` (`ok`/`error`/`timeout`/`rejected`, `none` = no script ran), `committed`, `reverted`, `changed_files` (⊆ the script's changed files), `llm_calls_max` |
| `scripts` | v2, on the script attempts (`phases[].attempts` with a `script_mode`) and the KB (`dir`, default `kb.dir`): `attempts` / `attempts_min` / `attempts_max` (`{new, augment, reuse}` counts), `reuse_without_llm` (every reuse attempt made 0 LLM calls, and there is one), `cases[]` `{case \| l2, modes (exact sequence), outcomes (ordered subsequence), versions (exact), llm_calls (sum)}`, `stored[]` `{case \| l2, version, parent?, status?, successes_min/max?, failures_min/max?, partials_min?, success_projects_min?, last_outcome?, code_contains?}` on `<dir>/scripts/<case_id>/v<N>.meta.json` / `.py`, `versions` (`{case or L2: number of stored versions}`); `l2` is hashed like `sbmig.kb.catalog.case_id_for` |
| `post_checks` | checks on the migrated `project/` (paths may use `**` globs): `archive_entries {path, present, absent}` (entry names of a built jar / war, regex full match); `file_decodes_as`/`file_contains` `{path, encoding, contains, not_contains}` (strict decode), `pom_parent {path, group_id, artifact_id, version}`, `pom_dependency_absent`/`pom_dependency_present {path, artifacts: ["g:a"]}`, `pom_dependency_unversioned`/`pom_dependency_versioned {path, artifacts}` (each listed dependency declared without / with a `<version>` element — e.g. a version the parent manages was dropped; absent = fail; `pom_dependency_versioned` takes an optional `version` every declaration must carry); `pom_packaging {path, packaging}` (`jar`/`war`/`pom`, absent `<packaging>` = `jar`), `pom_module_list {path, modules, any_order?}` (the exact top-level `<modules>` list, in order unless `any_order: true`); `module/comp-jar/pom.xml` / `module/boot-jar/pom.xml` are the poms the pre-9c restructure creates for a single-jar Boot app (compile dependencies live in `comp-jar`); company-layout fixtures (round 9c) check `<name>-boot|back|front/…` instead |

`*_contains` entries: `regex:<re>` must fully match an entry (DOTALL), a plain string must be a substring of one.

Top-level helpers: `catalog` (IDs), `requires_libs` (`g:a:v` that must be in the local repo — run `install.sh`),
`requires_absent` (`g:a:v` that must not be there).

## Adding a scenario

1. Create `fixtures/projects/<name>/` (≤ 10 Java files, realistic usages), verify the as-is build with its JDK
   (`JAVA_HOME=… mvn -q -DskipTests package`, plus whatever the scenario needs) and record the command in its
   `README.md`.
2. Write `expected.json` with the analyze keys and an `expect` block; add the scenario label to `catalog`. If the scenario needs a different artifact policy, add a
   `sbmig.e2e.yml` override (lists replace — keep exactly 8 optional artifacts).
   Every fixture's `sbmig.e2e.yml` sets the replayed LLM (`llm.provider: fake`, `llm.base_url:
   "replay:fixtures/projects/<name>/replay"`) and its own `kb.dir: out/e2e/kb-<name>` (= `expect.kb.dir`); the replay
   holds the structure-review answer (`llm-001.json`) and one entry per case the build reports (format above). To find
   the case ids, run the fixture once with `SBMIG_LLM__RECORD_DIR=out/<dir>` and read the `case: …` header of the
   recorded fix-script prompts.
3. Add the fixture to `NAMES`/`SCENARIOS` and `BUILD_MATRIX` in `tests/fixtures/test_fixture_projects.py`, to
   `DEFAULT_ORDER` in `scripts/e2e.py`, and to the matrix above.
4. `python -m pytest tests/fixtures` (schema) and `python -m pytest tests/fixtures -m integration -k <name>` (as-is build).

Integration check: `python -m pytest tests/fixtures -m integration` builds every fixture with its documented JDK
(scenario libraries go into a throwaway repo via `maven.repo.local.tail`, so `~/.m2` is not modified).
