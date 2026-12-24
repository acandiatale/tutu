# spring-xml-beanjava-scan — component scans, aspects and an alias move to Java by rule (`beanjava`)

An ordinary Spring 5 web project without Boot, taken through the full migration (as `spring-xml-beanjava`). Its
classes are found by component scans, so its XML holds namespace elements beside one `<bean>`. After the last passing
build the step "bean definitions as Java configuration" asks the replayed LLM for that one bean and moves the other
elements itself, by rule (docs/INTERFACES.md "v2.1z-fj"). Made-up names only.

As-is tree:

* `pom.xml`: `com.example:museum-guide:1.0.0-SNAPSHOT`, `war`, Java 8, Spring 5.3.31 (`spring-webmvc`, `spring-aop`),
  `aspectjweaver`, `javax.servlet-api` 3.1.0 `provided`; `warSourceDirectory` `WebContent`.
* `web.xml`: `ContextLoaderListener` with `/WEB-INF/applicationContext.xml /WEB-INF/names.xml`, the dispatcher `museum`
  on `/` (`museum-servlet.xml`).
* `applicationContext.xml`: `context:annotation-config`, a `context:component-scan` that leaves out `@Controller` and,
  by a regex, `DraftPrinter`; `aop:aspectj-autoproxy`; the bean `labelPrinter`.
* `names.xml`: only an `<alias>` of the scanned bean `exhibitRepository`.
* `museum-servlet.xml`: a scan with `use-default-filters="false"` that takes controllers only, `mvc:annotation-driven`.

## What a correct run does (expected.json, measured on real Maven)

| file | who moves it | result |
|---|---|---|
| `applicationContext.xml` | the LLM the bean (`llm-002`), the rules the other three elements | `ApplicationContextBeanConfig` with `@ComponentScan` and `@EnableAspectJAutoProxy`; the file deleted |
| `names.xml` | the rules, no LLM call | `NamesBeanConfig` importing `NamesBeanConfigAliases`; the file deleted |
| `museum-servlet.xml` | the rules, no LLM call | `MuseumServletBeanConfig` with `@ComponentScan`; `mvc:annotation-driven` stays, so the file stays |

`Application` keeps one `@ImportResource` location, `museum-servlet.xml`. Success, exit 0, 2 LLM calls (review + 1 ask).
The packaging check counts the three XML files as accounted. It ends `missing` for `WEB-INF/web.xml` alone, with the
step or without it: the project registers nothing there that the migration carries over.

Started, `GET /label` answers `*Exhibit 7* (checked)`: the scan, the alias, the bean and the aspect all took part.

## Build as-is

```bash
JAVA_HOME="$JAVA8_HOME" \
  mvn -q -DskipTests package
```
