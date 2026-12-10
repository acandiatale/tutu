# spring-xml-beanjava — the full migration, then the XML bean definitions as Java configuration (`beanjava`)

An ordinary Spring 5 web project without Boot, wired with XML, taken through the full migration. After the run's last
passing build the step "bean definitions as Java configuration" (docs/INTERFACES.md "v2.1z-dv", `beanjava.enabled`,
on by default) asks the replayed LLM to rewrite the bean definitions the generated `Application` imports. Every
definition moves, so the whole imported XML goes. Made-up names only.

As-is tree:

* `pom.xml`: `com.example:book-catalog:1.0.0-SNAPSHOT`, `war`, Java 8, Spring 5.3.31 (`spring-context`, `spring-web`,
  `spring-jdbc`), `javax.servlet-api` 3.1.0 `provided`, `h2` 1.4.200 `runtime`; `maven-war-plugin` with
  `warSourceDirectory` `WebContent` (a non-standard layout, so the packaging check compares the as-is war with the
  result).
* `WebContent/WEB-INF/web.xml`: `ContextLoaderListener` with `/WEB-INF/applicationContext.xml`, the project's servlet
  `CatalogServlet` on `/catalog` (it reads the root context's `catalogService`).
* `WebContent/WEB-INF/applicationContext.xml` only imports `services.xml` and `repositories.xml` (relative).
* `services.xml`: `bookService` (second name `books`, constructor argument, a setter with `${catalog.pageSize:20}`,
  a reference) with the alias `catalogService`, and `isbnFormatter`.
* `repositories.xml`: a `PropertySourcesPlaceholderConfigurer` with an id, a plain `DriverManagerDataSource` on an
  in-memory H2 (`${catalog.db.url:jdbc:h2:mem:catalog}`), `bookRepository` (constructor argument, setter,
  `init-method`).
* Java: `repository/BookRepository`, `service/BookService`, `support/IsbnFormatter`, `web/CatalogServlet`.

## What a correct run does (expected.json, measured on real Maven)

The restructure builds `module/boot-jar` + `module/comp-jar` (the local e2e layout), copies the root context and the
two files it imports to `module/boot-jar/src/main/resources/legacy-config/` and the generated
`com.example.library.Application` imports `classpath:legacy-config/applicationContext.xml`; the structure review
(`llm-001`, verdict ok) and the build pass.

The step: the root is `nothing-offered` (an import-only file); every element of the two other files is offered.

| file | replay entry (`match` `^beanjava: <path>$`) | what happens |
|---|---|---|
| `legacy-config/services.xml` | `llm-002` | `ServicesBeanConfig`: `bookService` under all three names, `@Value("${catalog.pageSize:20}")`, `isbnFormatter`; taken |
| `legacy-config/repositories.xml` | `llm-003` | `RepositoriesBeanConfig`: a static configurer method, the datasource, `bookRepository` with `initMethod`; taken |

Both files are emptied and deleted, the root loses both `<import>` lines and is deleted too, and the application
class loses its `@ImportResource` and that import line. One build (`beanjava1`) passes, one commit; `bean_java`
status `applied` (files 3, moved 2, unchanged 1, xml_deleted 3, java_files 2, beans_java 6); flag
`bean-java-applied`. Success, exit 0, 3 LLM calls. The packaging check counts the three deleted copies as
accounted, never missing (docs/INTERFACES.md "v2.1z-dv", decision 16): the expectation forbids
`packaged-content-missing` and wants the check `ok`.

Started (the stand-in helper's probe on the boot module's classes) the result and the same tree before the step hold
the same beans with the same classes, aliases (`bookService`: `books`, `catalogService`), references and values
(`pageSize` 20, `tableName` `BOOK`, init method run); `GET /catalog` answers 200 with the same body in both.

## Build as-is

```bash
JAVA_HOME="$JAVA8_HOME" \
  mvn -q -DskipTests package
```
