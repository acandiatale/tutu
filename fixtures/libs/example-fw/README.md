# example-fw — stand-in for the in-house framework

Placeholder coordinates only (the real framework's name never appears in this repository). Installed into the local
repository by `fixtures/libs/install.sh` (JDK 21, `--release 8`, so a JDK 8 as-is build can use them).

| artifact | packaging | what it is for |
|---|---|---|
| `com.example.fw:example-fw-core:1.0.0` | jar | the framework core: `FwStrings`, `FwResult`; plain Java, no javax / jakarta in its API |
| `com.example.fw:example-fw-web:1.0.0` | jar | depends on `example-fw-core` (the transitive scenario): `FwPaging` |
| `com.example.fw:example-fw-parent:1.0.0` | pom | declares `example-fw-core` in `<dependencies>` (children inherit it), manages `example-fw-web` and the compiler / war plugin versions |
| `com.example.fw:example-fw-core:2.0.0` | jar | the framework's Spring Boot line (`docs/FW-UPGRADE.md` 2.1), JDK 21, compiled against Spring Boot 4.1.0 (Spring `optional`, servlet API `provided`); the 1.0.0 classes plus the stubs and three auto-configurations below |
| `com.example.fw:example-fw-web:2.0.0` | jar | as 1.0.0 (`FwPaging`), depends on `example-fw-core:2.0.0`, JDK 21 |
| `com.example.fw:example-fw-parent:2.0.0` | pom | as 1.0.0, with `example-fw.version` = 2.0.0 |

Fixtures: `fw-direct` (declares the core), `fw-parent` (inherits it from the parent), `fw-transitive` /
`fw-transitive-note` (get it through `example-fw-web`).

## 2.0.0: what the auto-configuration registers

Written from the description in `docs/FW-UPGRADE.md` 2.1 only; nothing is taken from the real framework. Classes in
`com.example.fw.*` (simple names as the rules expect: `{Fw}` = `Example`, keys `example.*`). Every bean is
registered only when **no bean of that name** exists (`@ConditionalOnMissingBean(name=…)`), so a bean the project
keeps in its imported XML wins; collaborators are looked up by bean name, as the XML refers to them.

| auto-configuration | bean name | class | condition / keys |
|---|---|---|---|
| `ExampleCoreAutoConfiguration` | `cacheManager` | `ExampleEhCacheManager` / `ExampleJCSCacheManager` | `example.cache.type` = `ehcache` (default) \| `jcs` |
| | `serviceLoader` | `ExampleServiceLoader` / `ExampleServiceDBLoader` | `example.service.loader` = `xml` (default) \| `db`; `example.service.root-path` (default `service`), `example.service.extra-files` (list) |
| | `serviceManager` | `ExampleServiceManagerImpl` | `example.service.preloading` (default false) |
| `ExampleJdbcAutoConfiguration` | `queryLoader`, `queryManager`, `columnManager` | `ExampleQueryLoader`, `ExampleQueryManagerImpl`, `ExampleColumnManager` | only when a `DataSource` bean exists (after Boot's datasource auto-configuration); `example.query.root-path` (default `query`), `example.query.extra-files` |
| `ExampleWebAutoConfiguration` (servlet web application only) | `exampleHandlerMapping` | `SimpleUrlHandlerMapping` | maps `example.web.mvc.url-pattern` (default `*.mvc`) to `exampleSimpleController` and `example.web.json.url-pattern` (default `*.json`) to `exampleJsonController`; `example.web.mvc.enabled` / `example.web.json.enabled`, both on by default; no bean when both are off. An extension pattern `*.x` is registered as `/**/*.x` (any depth, like the servlet mapping it replaces) |
| | `exampleSimpleController`, `exampleJsonController` | `ExampleSimpleController`, `ExampleJsonController` | the same switches |
| | `exampleLazyTransactionReleaseFilter` | `ExampleLazyTransactionReleaseFilter` | `example.web.filter.lazy-tx.enabled=true` |

Never registered (the project's XML declares them): `ExampleJdbcDao` (`dataSource`, `queryManager`),
`ExampleDataSourceTransactionManager` (extends Spring's `DataSourceTransactionManager`). Not modelled: the restful,
http-receiver, cache-clear and web-socket switches, `example.properties` / `CONFIG_PATH` loading, the licence file.
The stubs keep values and references only (the loaders list matching files on the classpath; nothing parses them).

Proof: `tests/fwupgrade/test_standin_boot.py` (integration) builds two small war projects offline and starts their
contexts through `tests/fwupgrade/standin.py`, the helper later tests use to start an upgraded project.
