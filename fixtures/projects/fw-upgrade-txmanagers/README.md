# fw-upgrade-txmanagers fixture (framework project, the upgrade way: `framework.mode: upgrade`)

The smallest classic war whose context holds two transaction managers and a `<tx:annotation-driven>` that names one
of them (`docs/FW-UPGRADE.md` section 6.4, scenario U53 of section 13):

* `pom.xml`: `com.example.ledger:ledger-web:1.0.0`, `war`, Java 8, no `<parent>`; the core stand-in
  `com.example.fw:example-fw-core:1.0.0` (`fixtures/libs/example-fw`, installed by `fixtures/libs/install.sh`),
  `spring-webmvc` / `spring-jdbc` 5.3.39, `javax.servlet-api` 3.1.0 `provided`, `commons-dbcp` 1.4, `h2` `runtime`
* `web.xml`: one DispatcherServlet `action` on `*.mvc` (default context file `/WEB-INF/action-servlet.xml`, the mvc
  shape of section 5.1)
* `applicationContext.xml` (spring-beans and spring-tx 3.0 schemas): the standard placeholder configurer, the pool
  `ledgerDataSource` (every connection value a `${db.*}` placeholder), the framework's
  `transactionManager` and Spring's `DataSourceTransactionManager` `auditTransactionManager` on it, neither
  `primary`, `<tx:annotation-driven transaction-manager="transactionManager"/>`, the project's `ledgerService`
* Java: `LedgerService` with one `@Transactional` method

## What a correct run does (expected.json)

As `fw-upgrade-basic`: the recipes, then `transform.framework_upgrade`, then one build that passes; no LLM call. The
pool moves to `spring.datasource.*` (both managers are classes the datasource move accepts), so the war gets the JDBC
starter and with it Spring Boot's transaction auto-configuration. Because the context has two managers and a
declaration, `application.properties` gets
`spring.autoconfigure.exclude=org.springframework.boot.transaction.autoconfigure.TransactionAutoConfiguration` and
the report one item `TX_MANAGERS` (`declaration-kept: transactionManager, auditTransactionManager`); the XML keeps
both managers and the declaration as they were (no `primary`, no edit). Without the line, Spring Boot's advisor
would replace the declaration's and every `@Transactional` call would fail with `NoUniqueBeanDefinitionException`
(measured; `tests/fwupgrade/test_pipeline_boot_tx.py` starts such projects and checks which manager began the
transaction). Started with `java -jar target/ledger-web.war` and `--db.*` for H2, the application starts.

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core 1.0.0 / 2.0.0 into the local repository
JAVA_HOME=<JDK 8 home> \
  mvn -q -DskipTests package
```
