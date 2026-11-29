# fw-upgrade-reactor fixture (framework project, the upgrade way, a reactor; scenarios U1, U3, U5, U7)

A classic reactor on the framework stand-in's classic line (`docs/FW-UPGRADE.md` sections 3 to 7):

* `pom.xml`: `com.example.stock:stock-parent:1.0.0`, `pom`, Java 8, **no `<parent>`**, modules `stock-core` and
  `stock-web`; `<dependencyManagement>` declares the core stand-in `com.example.fw:example-fw-core` at
  `${example-fw.version}` (1.0.0), `stock-core` at `${project.version}`, `spring-webmvc` / `spring-jdbc` at
  `${spring.version}` (5.3.39)
* `stock-core`: a plain jar module without `web.xml` (U7: item `NOT_WEB`); `StockRule` uses the stand-in's `FwStrings`;
  `src/main/resources/context/stock-core-context.xml` defines `stockCatalog` (`StockCatalog`), the only bean of
  that file
* `stock-web`: war; its own `<dependencyManagement>` imports `org.springframework:spring-framework-bom` 5.3.39 (the
  line of the parent's `spring.version`); `javax.servlet-api` 3.1.0 `provided`, `commons-dbcp` 1.4, `h2` 1.4.200
  `runtime`, `maven-war-plugin` 2.6
  * `WEB-INF/web.xml`: `contextConfigLocation` = the pattern `classpath*:context/stock-*.xml` (it matches
    `context/stock-web-context.xml` of this module AND `context/stock-core-context.xml` of the jar module) and
    `classpath:context/profile/stock-${stock.profile}.xml` (the profile given at start: `-Dstock.profile=local`
    selects `context/profile/stock-local.xml`, bean `stockProfile`), with a `ContextLoaderListener`; the project's
    `AuditFilter` (`/*`), `MvcTraceFilter` mapped by `<servlet-name>action</servlet-name>`, `StockStartupListener`,
    the DispatcherServlets `action`
    (`*.mvc`, mvc shape), `json` (`*.json`, json shape) and `report` (`*.do`, `contextConfigLocation`
    `/WEB-INF/report-servlet.xml`)
  * `report-servlet.xml` is not a framework shape: a `SimpleUrlHandlerMapping` **without `order`**
    (`/stock/report.do` → `stockReportController`, the project's `StockReportController` on `javax.servlet`) — U5:
    carried to `src/main/resources/report-servlet.xml`, `order` inserted, imported by the application class; the
    file also has a bare `<mvc:annotation-driven/>` (removed) and `<mvc:interceptors>` with the project's
    `StockAuditInterceptor` (kept); `stockReportController` refers to `stockCatalog`, `stockUnits` and
    `stockProfile`
  * `src/main/resources/applicationContext.xml`: a `PropertyPlaceholderConfigurer` of the project
    (`classpath:stock.properties`, `ignoreUnresolvablePlaceholders`) that `stockRule`'s `${stock.code.prefix}`
    needs, the default core beans and the query beans, `<import resource="classpath:stock-dao.xml"/>` and
    `<import resource="classpath:stock-common.xml"/>`; `context/stock-web-context.xml` imports `stock-common.xml`
    too (a diamond: two root files, one imported file defining `stockUnits`)
  * `stock-dao.xml`: `stockDataSource` (`org.apache.commons.dbcp.BasicDataSource`, **literal values and a literal
    password**, `maxActive`, `maxWait`: U3), `stockDao` and `transactionManager` (through `<ref local>`)
  * `service/stock-service.xml` and `query/stock.example_sql` without a namespace; `WEB-INF/jsp/stock/list.jsp`
    (scriptlet reading the listener's attribute)
* `sbmig.e2e.yml`: `framework.artifacts: ["example-fw-core"]`, `framework.mode: upgrade`,
  `upgrade.min_version: "2.0.0"`, `upgrade.xmlns_base: http://www.example.invalid/examplefw`

The password `Stk-Lit-9Q2w7x` is a fixture value. After a run it may appear only in the project tree, `result.zip`
and as unchanged context lines of `changes.patch` / `codediff/patch.bin`.

## What a correct run does (expected.json)

The recipes run on the tree as uploaded (forked run ok); `transform.framework_upgrade`:

* gives the root the starter parent and `example-fw.version` 2.0.0; `stock-core` keeps its pom (item `NOT_WEB`)
* imports `classpath:applicationContext.xml`, the pattern `classpath*:context/stock-*.xml` **as written** (item
  `pattern-as-written`), `classpath:context/profile/stock-${stock.profile}.xml` as written (item
  `placeholder-location`) and the carried `classpath:report-servlet.xml`; both pattern matches and `stock-common.xml`
  stay byte-identical; `spring.main.allow-bean-definition-overriding=true` (measured: without it the start fails on
  the second registration of `stockUnits` from the diamond)
* keeps the pool in `stock-dao.xml` (`DATASOURCE_KEPT`: the pattern reaches beyond the module, the kept project
  configurer, the literal password; the bean keeps `org.apache.commons.dbcp.BasicDataSource`, `maxActive`,
  `maxWait`, and `commons-dbcp` 1.4 stays declared, so its class is on the classpath), keeps the
  query beans with it, keeps the project's configurer as `PropertySourcesPlaceholderConfigurer` with `localOverride`
  true (its own file still wins over system properties and environment variables, as with the old class),
  removes the other core beans
* reads every context file inside the module, the `${…}` location's match `context/profile/stock-local.xml`
  included (unchanged, nothing to fix); `xml_files` lists the seven Spring XML files of both modules
* carries `report-servlet.xml` (a move: `moved` 1) with `order` 10, without `<mvc:annotation-driven/>`, its
  interceptor wrapped into `<mvc:interceptor>` with `/**/*.do` (the report dispatcher's addresses only)
* registers `MvcTraceFilter` on `*.mvc`, the url-pattern of the dispatcher it was mapped to by name, ordered after the url-pattern
  filter (order 2 after `AuditFilter`'s 1), as the servlet specification runs servlet-name mappings
* removes `stock-web`'s own `spring-framework-bom` import (the recipes had raised it to 7.0.11; the Boot BOM imports
  that BOM itself) together with the `<dependencyManagement>` block it leaves empty: every Spring Framework jar in the
  war is the Boot BOM's 7.0.8

One build passes; no LLM call. Started with `java -jar stock-web/target/stock-web.war --stock.profile=local` (the
value the classic container got as `-Dstock.profile=local`; without it the start stops on the unresolved
placeholder, as the classic context did): `/stock/report.do` answers
`stock report: /stock/report.do; catalog=core-catalog; units=common-units; profile=profile-local` with header
`X-Stock-Interceptor: report` (the jar module's bean, the diamond's bean, the profile file's bean, the interceptor);
`/stock/list.mvc` has `X-Stock-Mvc: on` and no interceptor header; `/stock/find.json` has neither.

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core 1.0.0 / 2.0.0 into the local repository
JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-1.8.0_362/Contents/Home \
  mvn -q -DskipTests package
```
