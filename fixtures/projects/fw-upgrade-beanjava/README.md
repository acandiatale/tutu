# fw-upgrade-beanjava — the upgrade way, then the XML bean definitions as Java configuration (`beanjava`)

A classic war on the framework stand-in's classic line (as `fw-upgrade-basic`, smaller), handled the default way
(`framework.mode: upgrade`). After the run's last passing build the step "bean definitions as Java configuration"
(docs/INTERFACES.md "v2.1z-dv", `beanjava.enabled`, on by default) asks the replayed LLM to rewrite the bean
definitions of the XML file the upgrade's generated application class imports. Made-up names only.

As-is tree:

* `pom.xml`: `com.example.ledger:ledger-web:1.0.0`, `war`, Java 8, no parent; `example-fw-core` 1.0.0
  (`fixtures/libs/example-fw`, installed by `fixtures/libs/install.sh`), `spring-webmvc` / `spring-jdbc` 5.3.39,
  `javax.servlet-api` 3.1.0 `provided`, `commons-dbcp` 1.4, `h2` 1.4.200 `runtime`.
* `src/main/webapp/WEB-INF/web.xml` with the dispatcher `action` on `*.mvc` and `action-servlet.xml` (the mvc shape
  of `fw-upgrade-basic`).
* `src/main/resources/applicationContext.xml`: the standard placeholder configurer, `<context:annotation-config/>`,
  the default core beans, the pool `ledgerDataSource` (`${db.*}` placeholders), the project's DAO `ledgerDao`
  (`dataSource` = the pool, `tableName`), `entryFormatter` (constructor argument, setter, `init-method`) and Spring's
  `ledgerSequence` incrementer on the pool.
* Java: `dao/LedgerDao` (setters), `support/EntryFormatter` (uses the stand-in's `FwStrings`).

## What a correct run does (expected.json, measured on real Maven)

The upgrade runs as in `fw-upgrade-basic`: it removes `web.xml`, the dispatcher file, the placeholder configurer and
the core beans `cacheManager`, `serviceLoader`, `serviceManager`; the pool stays because a project class takes it
(item `DATASOURCE_KEPT`, reason "referenced by name elsewhere"), so `queryLoader` / `queryManager` stay too (items
`CORE_BEAN_KEPT`). The generated `com.example.ledger.LedgerWebApplication` imports
`classpath:applicationContext.xml`; the build passes (no LLM call so far: no structure review, no fix).

Then the step surveys that file: `context:annotation-config` goes by rule, without the LLM (the Boot context has
the processors it switches on, so no Java is written for it); `queryLoader`,
`queryManager` and `ledgerDataSource` stay (`kept-by-run`: the beans the upgrade's items name are pinned); `ledgerDao`,
`entryFormatter` and `ledgerSequence` are offered.

| ask | replay entry | what happens |
|---|---|---|
| 1 | `llm-001` (`match` `^beanjava: src/main/resources/applicationContext\.xml$`) | moves `ledgerDao` only, keeps `ledgerSequence` with `<keep-xml>`: `entryFormatter` is missing, refused by the checks (`bean-missing`, `class-missing`) |
| 2 | `llm-002` (same `match`, served second) | `ledgerDao` and `entryFormatter` (constructor, setter, `initMethod`) in `ApplicationContextBeanConfig`, `ledgerSequence` kept: taken |

One build (`beanjava1`) passes, one commit `beanjava: XML bean definitions as Java configuration`; `bean_java`
status `applied` (files 1, moved 1, xml_reduced 1, java_files 1, beans_java 2, beans_xml 4, elements_rule 1, beans_model_kept 1);
flag `bean-java-applied`; the file stays with four elements; the upgrade's `DATASOURCE_KEPT` and `CORE_BEAN_KEPT`
items are unchanged, its `XML_BEANS_KEPT` item lists what is left (`queryLoader, queryManager, ledgerDataSource,
ledgerSequence`). Success, exit 0, 2 LLM calls.

Started (the stand-in helper of `tests/fwupgrade/standin.py`, `db.*` pointed at an in-memory H2) the result and the
same tree before the step hold the same beans with the same classes, aliases, references and values (`ledgerDao` →
`ledgerDataSource`, `tableName` `TB_LEDGER`; `entryFormatter` prefix `LDG-`, width 8, init method run); the only new
bean is the configuration class itself.

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core 1.0.0 / 2.0.0 into the local repository
JAVA_HOME="$JAVA8_HOME" \
  mvn -q -DskipTests package
```
