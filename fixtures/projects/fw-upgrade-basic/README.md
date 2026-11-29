# fw-upgrade-basic fixture (framework project, the upgrade way: `framework.mode: upgrade`)

A classic war on the framework stand-in's classic line (`docs/FW-UPGRADE.md` section 2, scenario U1 of section 13):

* `pom.xml`: `com.example.shop:order-web:1.0.0`, `war`, Java 8, **no `<parent>`**; declares the core stand-in
  `com.example.fw:example-fw-core:1.0.0` with a literal version (`fixtures/libs/example-fw`, installed by
  `fixtures/libs/install.sh`), `spring-webmvc` / `spring-jdbc` 5.3.39 (`${spring.version}`), `javax.servlet-api`
  3.1.0 `provided`, `javax.servlet:jstl` 1.2, the pool `commons-dbcp` 1.4 and the driver `h2` 1.4.200 `runtime`;
  `maven-war-plugin` 2.6 (an old version that stops without `web.xml`)
* `src/main/webapp/WEB-INF/web.xml`: the framework's encoding filter (`ExampleCharacterEncodingFilter`, init-param
  `encoding`), the project's `RequestLogFilter` on `*.mvc` and `AppStartupListener`, the DispatcherServlet `action`
  on `*.mvc` (default context file `/WEB-INF/action-servlet.xml`) and `json` on `*.json` (`contextConfigLocation`
  `/WEB-INF/json-servlet.xml`), session timeout 30
* `action-servlet.xml`: the mvc shape of section 5.1 (`SimpleUrlHandlerMapping` `/*.mvc` → `ExampleSimpleController`,
  `InternalResourceViewResolver` `/WEB-INF/jsp/` + `.jsp`); `json-servlet.xml`: the json shape (`/*.json` →
  `ExampleJsonController`, `BeanNameViewResolver`, `MappingJackson2JsonView`)
* `src/main/resources/applicationContext.xml` (spring-beans 3.0 schema): the standard placeholder configurer
  (`file:${CONFIG_PATH}/example.properties`), the default core beans (`cacheManager`, `serviceLoader`,
  `serviceManager`, `queryLoader`, `queryManager`), the pool `shopDataSource` (`org.apache.commons.dbcp.BasicDataSource`,
  every connection value a `${db.*}` placeholder, `maxActive` 20, `validationQuery`), the DAO `shopDao`
  (`ExampleJdbcDao`) and `transactionManager` (`ExampleDataSourceTransactionManager`, through `<ref local>`) that refer
  to it, the project's own `orderCodeFormatter`
* `service/order-service.xml` (root `service`) and `query/order.example_sql` (root `queryMap`), both without a
  namespace; `logback.xml` with two `<logger>` elements whose only child is `<level value>`
* `WEB-INF/jsp/order/list.jsp` uses the JSTL core taglib (`c:url`, `c:set`, `c:out`); `css/shop.css`
* Java: `RequestLogFilter` / `AppStartupListener` on `javax.servlet`, `OrderCodeFormatter` uses the stand-in's
  `FwStrings`
* `sbmig.e2e.yml`: `framework.artifacts: ["example-fw-core"]`, `framework.mode: upgrade`,
  `upgrade.min_version: "2.0.0"` (required for the upgrade to be available), `upgrade.xmlns_base:
  http://www.example.invalid/examplefw`; nothing else is pinned (the target version and the `jboss-vfs` version are
  looked up)

The framework classes the XML names (`ExampleServiceManagerImpl`, …) exist only in the stand-in's Boot line 2.0.0:
the as-is war compiles and packages, but its context would not start on 1.0.0 (the real classic line has them; the
stand-in's classic line models only what the reduced fixtures need).

## What a correct run does (expected.json)

Intake only plans the upgrade (`framework_upgrade_planned`); the recipes of a full `spring_legacy` run
(`UpgradeToJava21`, `JavaxMigrationToJakarta`, `UpgradeSpringFramework_7_0`) run on the tree as uploaded, which
compiles, so OpenRewrite's forked run succeeds; then `transform.framework_upgrade` raises the core to 2.0.0, sets the
parent `spring-boot-starter-parent` 4.1.0, removes `web.xml` and both dispatcher files, writes
`application.properties` (`spring.datasource.*` placeholders, both URL patterns, the view, the display name, the
encoding, the session timeout), `OrderWebApplication` and `WebXmlRegistrations`, puts the alias `dataSource` →
`shopDataSource` in place of the pool, removes the standard placeholder configurer (the `${db.*}` values then come
from the Spring environment: started with `--db.*` for H2 the datasource binds), replaces the javax `jstl` by the
jakarta pair and adds the namespaces; one build passes; no LLM call (so no `replay/` answer). Started with
`java -jar target/order-web.war`, `/order/list.mvc` (the JSTL page), `/order/find.json` and `css/shop.css` answer
200.

Pinned (fixed since fix round 1): the Spring versions the recipe raised (`spring.version`
7.0.11) must not survive the upgrade as "pins above the Boot BOM" (`pom_dependency_unversioned` spring-webmvc /
spring-jdbc, `pom.xml` without `<spring.version>`, `counts.newer_pins_kept` 0): kept, they put spring-webmvc and
spring-jdbc 7.0.11 next to the rest of Spring at the BOM's 7.0.8.

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core 1.0.0 / 2.0.0 into the local repository
JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-1.8.0_362/Contents/Home \
  mvn -q -DskipTests package
```
