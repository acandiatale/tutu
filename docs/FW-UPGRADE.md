# Framework upgrade — rules and module contract (`sbmig/fwupgrade/`)

Keeps the in-house framework and moves a project written on it to the framework's Spring Boot line, in place: the
framework's version is raised, `web.xml` and the dispatcher XML files become Spring Boot configuration, the
application context XML stays and is imported. This is the third way a framework project is handled:

| way | value of `framework_mode` | what the project is afterwards |
|---|---|---|
| JDK 21 and jakarta only | `reduced` | the same project, framework version kept (`agent-doc/13`) |
| company rule | `convert` | a generated Spring Boot project without the framework (`docs/FW-CONVERT.md`) |
| framework upgrade | `upgrade` | the same project on the framework's Boot line (this document) |

`upgrade` is available only on a server that has set `upgrade.min_version` (the first version of the framework's
Spring Boot line), with `upgrade.enabled` on (the default) and a framework configured (`framework.artifacts` or
`framework.name`). There the page offers it in the place of `reduced` (after the requester answered 예 to the card's question
whether the project is a framework project), and it is the default way of a run that chose none (`framework.mode`,
default `upgrade`, `docs/INTERFACES.md` "v2.1z-dj"); `reduced` stays a valid value for a server default and for old
records, and is what a run falls back to when there is nothing to upgrade or the upgrade is not available. A server without
that value looks and behaves as before this way existed. What differs there is listed in `docs/INTERFACES.md`
"v2.1z-cn" ("Other things this increment changed"): a request that names `upgrade` is refused with its own
sentence instead of "unknown value", and a few fields that are empty for such a server appear in answers and in
`report.json`.

**State of the code.** Section 14.

**Where the rules come from.** Three sources, none of which is in this repository: (1) the vendor's guide from the
framework's older lines to its first jakarta version, (2) the vendor's guide from there to the Spring Boot line, with
five module guides, (3) the vendor's public javadoc of the auto-configuration classes and its public sample projects
(four in Boot style, the others in the classic style). Rules marked *sbmig* are choices made here where the guides
are silent, or where a guide's sample differs from what the real samples do.

## 1. Names that never appear in this repository

`{Fw}` and `{fw}` are the tokens of `docs/FW-CONVERT.md` section 1 (`framework.name`, else the name made from the
artifact; lower case). The framework's packages, its group id and its XML namespaces are company values too. None of
them is needed in the repository:

| needed value | where it comes from |
|---|---|
| framework classes | recognised by the **simple** class name (`{Fw}ServiceManagerImpl`), never by package |
| the framework's group id | the uploaded project's own pom (the dependency that matches `framework.artifacts`). With `upgrade.group_id` (a company value: the framework's own group id; empty = not used) a family artifact declared under any other group id is recognised, releases are looked up only under the configured one, and the plan moves the declarations there (rule P2g of section 4) |
| the framework family | artifact ids that start with the core artifact's name without its role word (`{fw}-`) |
| property keys | `{fw}.cache.type`, `{fw}.web.mvc.url-pattern`, … (lower-case token) |
| XML namespaces | `upgrade.xmlns_base` + `/service`, `/query` — a company value; empty = nothing is added |
| the first version of the Boot line | `upgrade.min_version` — a company value, **required**: without it the way is not available. Otherwise a project would be raised to whatever release the repository has and made a Spring Boot application on a line that does not support it |

The generated Java (application class, registrations) imports only Spring and JDK types.

## 2. The framework's lines (facts)

| line | built on | style it supports |
|---|---|---|
| older lines | Spring Framework 3 to 5, `javax` | classic |
| first jakarta version | Spring Framework 6.2, Jakarta EE 10 | classic |
| Boot line (next major) | Spring Framework 7, Spring Boot 4.1, Jakarta EE 11 | classic **and** Boot |

*Classic style*: a war with `WEB-INF/web.xml` (one `DispatcherServlet` per URL family, each with its own
`<name>-servlet.xml`), and `applicationContext.xml` at the classpath root, which the framework loads itself (the
samples have no `ContextLoaderListener`). *Boot style*: `@SpringBootApplication`, `application.properties`.

Since the first jakarta version a project that keeps an older framework version cannot compile once its sources are
on `jakarta`: that is why `reduced` alone rarely builds, and what `upgrade` removes.

### 2.1 What the Boot line configures by itself

Bean names are fixed; **each bean is registered only when no bean of that name exists** (so a definition that stays
in the imported XML wins, and nothing collides).

| bean name | class (simple name) | condition / property |
|---|---|---|
| `cacheManager` | `{Fw}EhCacheManager` or `{Fw}JCSCacheManager` | `{fw}.cache.type` = `ehcache` (default) \| `jcs` |
| `serviceLoader` | `{Fw}ServiceLoader` or `{Fw}ServiceDBLoader` | `{fw}.service.loader` = `xml` (default) \| `db`; `{fw}.service.root-path` (default `service`), `{fw}.service.extra-files` |
| `serviceManager` | `{Fw}ServiceManagerImpl` | `{fw}.service.preloading` (default false) |
| `queryLoader`, `queryManager`, `columnManager` | `{Fw}QueryLoader`, `{Fw}QueryManagerImpl`, … | only when a `DataSource` bean exists; `{fw}.query.root-path` (default `query`), `{fw}.query.extra-files` |

`{Fw}EhCacheManager` runs on Ehcache 2 (`net.sf.ehcache`) and reads an Ehcache 2 `ehcache.xml`: a framework run
never tells the requester to replace that library or rewrite that file, and names only the project files that use
Spring's removed adapter `org.springframework.cache.ehcache` (`docs/INTERFACES.md` "v2.1z-eb").

Web (only in a web application): one handler mapping for the framework's controllers, driven by
`{fw}.web.mvc.enabled` / `{fw}.web.mvc.url-pattern` (default `*.mvc`, class `{Fw}SimpleController`, JSP views through
`spring.mvc.view.prefix` / `.suffix`), `{fw}.web.json.enabled` / `{fw}.web.json.url-pattern` (default `*.json`, class
`{Fw}JsonController`), `{fw}.web.restful.enabled` (default off), `{fw}.web.filter.lazy-tx.enabled`,
`{fw}.web.http-receiver.*` (`enabled`, `url-pattern`, `sc-success`, `sc-resend`, `sc-failure`, `tc-length`,
`debug-enabled`), `{fw}.web.cache-clear.*` (`enabled`, `url-pattern`, `success-code`, `failure-code`),
`{fw}.web.web-socket.enabled`. Both `mvc` and `json` are **on by default**.

Other facts: the framework's property file `{fw}.properties` under the config path (`-DCONFIG_PATH`, or
`{fw}.config.path`) is loaded into the Spring Environment (encrypted values decrypted), so `${…}` placeholders that
came from that file keep resolving; the licence file lives in the same folder, and without it the framework runs in
its education mode; DAO beans, transaction manager beans and every module bean (MyBatis, Redis, MongoDB, scheduler,
UI adaptor, EAI manager) are **not** auto-configured, because their names and number belong to the project and the
service XML refers to them by name; the Boot samples add `org.jboss:jboss-vfs` (runtime), which the service loader
refers to; JSP views need Jasper on the classpath.

## 3. What is upgraded (decided by content, before anything is touched)

`pipeline.upgradable_summary(root, rules)` reads the tree and answers without changing it:

| finding | result |
|---|---|
| no pom declares the core artifact or a family member under `<dependencies>` (a profile counts) and no pom has a family artifact as its `<parent>` | nothing is planned. An entry under `<dependencyManagement>` alone is not a declaration (the analyzer says the same). When the analysis then finds the framework another way (a bundled jar, a parent pom outside the project, a transitive dependency) the run is done the way `reduced` and says why: journal `framework_upgrade_skipped` with reason `not declared in a pom`, or `no root pom` for a tree without one, and one hand-over line. Otherwise it is an ordinary run |
| a pom does, no module has a `web.xml`, a module is in Boot style, and the family's version is not below `upgrade.min_version` (or a pinned `upgrade.version`) | nothing to upgrade: the run continues as `reduced`. A project with a `web.xml` is always looked at, also when it already has a Spring Boot application class (below) |
| a pom does | upgraded. A Boot-style project below the target gets the pom rules only |

Per Maven module: a **web module** has a `web.xml` under its webapp root (`src/main/webapp`, `WebContent`); it is
made a Boot application (sections 5 to 7). Any other module gets the pom rules and the XML fixes only: the Boot line
still supports the classic style, and a standalone job has its own `main`. (*sbmig*.) One hand-over item says so.

"Boot style" = a class annotated with one of `files.boot_annotations` (`@SpringBootApplication`,
`@EnableAutoConfiguration`) in the module's main sources. The framework family never includes an artifact that a
pom of the tree builds itself, whatever its group and name, and a version is resolved where Maven resolves it (a
management entry is matched with its type and classifier; a property is read in the module that uses the
dependency, so a child's override counts, and P2 raises the property where that value is defined).

**What the tree builds itself is the project's, whatever its name.** An artifact that a pom of the tree builds is
never a framework artifact, and a class for which the tree holds a source or class file is never a framework
class (`contextxml.TreeFacts.own_classes`: the bean classes of the tree's Spring XML and the filter, servlet and
listener classes of its `web.xml` files for which the survey's walk found `<package as folders>/<Outer>.java`,
`.kt`, `.groovy` or `.class` in any folder of the tree). The second half matters wherever a framework class is
recognised by its simple name in order to edit something: a bean that takes the datasource (6.3), a core bean
(6.1), the framework's placeholder configurer (6.2), the controller class of a dispatcher shape (5.1), a filter
or servlet of the framework in `web.xml` (5.2). An own class there keeps the definition, with the reason the
place already has (`referenced-otherwise`, `other-class`, `project-configurer`, the file is carried, the filter
or servlet is registered like any other of the project).

A web module that already
has one gets no second application class: its `web.xml` stays, and item `WEB_FOLLOWUP` (`boot-app-present`, in
the not-converted group) says that Spring Boot does not read it, so its filters, servlets and addresses do not
exist when the application runs and have to be moved by hand.

A module is a **web application** (`Module.web_app`) when it has a `web.xml`, war packaging, a webapp folder or a
JSP, or when its pom or a parent pom in the tree declares one of `files.web_app_artifacts`; in doubt it is one.

**A shape is switched off only where the project says it was never served** (the switch-offs of 5.1). On the
framework's Boot line both shapes are on by default, so:

| module | what happens |
|---|---|
| a classic web module that is converted (its `web.xml` and dispatcher files say exactly what it served) | the shapes it does not have are switched off in `application.properties` |
| a Boot-style module (it has a Spring Boot application class; with or without a `web.xml`, web application or not) whose OWN framework version before the upgrade is below `upgrade.min_version`, unknown, or not declared in its own pom | **nothing is edited.** Item `WEB_FOLLOWUP` (`shape-may-open`) on the module's pom says that the new framework version serves `*.mvc` / `*.json` by default and names the key that switches each off |
| a Boot-style module whose own version is known and not below `upgrade.min_version` | nothing: it already serves the shapes |

(Writing the switch-offs into a Boot-style module took the pages of one that served them; making that
conditional missed modules three ways. A module that is not edited cannot be broken by a wrong condition.)

**Versions are per module.** `Module.family_version` is the lowest resolved version among the family
dependencies of the module's own pom (profiles included; a version only profile properties define is the lowest
value any profile gives). The project's "from" version (`Summary.current_version`, `UpgradeResult.from_version`)
is the lowest of the tree: a tree with one module below the target is upgradable, and the reports show each
module's own version when they differ.

Folders the working tree ignores (`files.ignored_paths`, filled by the run: a stray copy of a module an IDE left)
are neither read nor edited.

## 4. pom

Edits go through `sbmig.restructure.pom_editor.PomEditor` (formatting kept).

| rule | what |
|---|---|
| P1 target version | `upgrade.version`, else the newest release of the core artifact in the repository (`sbmig.loop.convert.newest_release`). Nothing found, not published (listed by the lookup, or its pom or jar present in the local repository), or below `upgrade.min_version`: the run stops (`aborted:upgrade-unavailable`), naming the artifact. A project already above the target is not lowered |
| P2 family version | every dependency and dependency-management entry with the framework's group id and a family artifact id gets the target version (also inside `<profiles>`, and a framework parent pom outside the tree). A version held in a property of the project is changed in the property when every use of that property is a family version being raised; otherwise the literal goes on the dependency. A version is **never lowered**; versions are compared in Maven's order (`sbmig.build.repo_versions.parse_version`: `-RELEASE` equals the plain release, a snapshot sorts below it). A family dependency **without a version in the tree** (it comes from a parent or BOM outside) gets an entry under the root pom's `<dependencyManagement>` at the target version, written with the dependency's own `<type>` and `<classifier>` (Maven manages a dependency by that key), and its earlier version reads `unknown`. A family artifact that has **no release at the target version** keeps its version and becomes item `REMOVED_MODULE` |
| P2c family classifier | a family dependency or management entry that has a `<classifier>` (type jar) and ends at the target version is checked against the repositories (`RepositoryLookup.jar_state`: the local repository, then one HEAD per repository, a first-byte GET where HEAD is not allowed; no jar is downloaded; at most `pomplan.MAX_CLASSIFIER_CHECKS` 40 distinct `groupId:artifactId:classifier`). A classifier listed in `upgrade.drop_classifiers` (a company value, compared ignoring case; empty = not used) is removed without any repository request and named `configured: …` (`pomplan.CLASSIFIER_REMOVED_REASONS`): the teams' own uploads carry such a classifier and the official new version has none. The classifier jar exists at the target: kept, no item. No repository has it, every repository answered, the local repository has no such file, and the jar without classifier exists: the `<classifier>` element is removed (item `CLASSIFIER_REMOVED`); when the same list already holds the plain `groupId:artifactId` and the two differ only in version and classifier, the element with the classifier is deleted whole. Anything else: kept and named (item `CLASSIFIER_KEPT`) with the file the build will ask for, `<artifactId>-<target>-<classifier>.jar`, and the reason: `not-checked` (a repository did not answer, there was no lookup, or the limit was reached), `no-plain-jar` (neither jar exists), `unresolved` (the classifier holds a property the tree does not define; nothing is asked). A dependency without a version is decided with what gives it the target version: a management entry of its chain with the same key (the classifier leaves both), or the framework's own parent pom outside the tree when that parent ends at the target. Not looked at: a pin above the target that P2 keeps, a version that equals the target only in Maven's order and is spelled differently, an artifact without a release at the target (`REMOVED_MODULE`), a `<type>` other than jar. A coordinate with a character outside `A-Z a-z 0-9 . _ -` is never sent to a repository (`not-checked`) |
| P2g family group id | only with `upgrade.group_id`, for a family element declared under another group id (a team's own upload of the framework): a dependency, a management entry, the framework parent. The group id the core is declared under, and any other group id when `<configured>:<artifactId>` is published at the target | The target version, the floor check and every "published at the target" answer (also rule P2c's jar lookup and the entry P2 writes for a dependency without a version) use the configured group id. When `<configured>:<artifactId>` is published at the target, the element's `<groupId>` becomes the configured one in the same plan that raises its version; a dependency without a version moves together with what gives it its version. A group id written as a property: the property changes when every use of it moves, otherwise the literal is written on the element. When the move leaves two declarations of one list equal in group id, artifact id, type and classifier, the one the other covers is deleted (covers: the same or a wider scope, not optional unless the other is, no exclusion the other lacks); when neither covers the other, both stay and are named. Items `GROUP_CHANGED` (what `<old group id>:<artifactId>`, `merged: …` for a deleted duplicate, `duplicate: …` for two that were kept; one per pom and name), count `groups_changed` per element. Not moved: an artifact not published under the configured group id at the target (under the core's declared group id it gets the treatment of P2 for an artifact without a release, under any other group id it is not family), an element pinned above the target. An `<exclusion>` is never edited: it names what the excluded dependency's own pom declares |
| P2h old build under another name | only with `upgrade.group_id`, for a dependency or management entry (profiles included; type jar, scope not `system` / `import`) under another group id whose artifact id looks like the framework's (a family prefix, or that prefix without its last separator, alone or followed by `-`, `_` or `.`), is not the project's own artifact and is not published under the configured group id at the target, and whose version the project's poms say | The class names of the old jar are compared with those of the official jars at the target (the core, the family artifacts of the local repository, the declared ones that are published). When at least half (`pomplan.OLD_BUILD_MIN_SHARE`) are there, every declaration of that artifact becomes the official artifact with the most of them (a tie goes to the core): group id, artifact id and the target version; the classifier goes; scope, optional and exclusions stay. A declaration without a version stays without one when a management entry of its chain in the project gave it its version, else it gets the target version. When the list already declares that official artifact, the old declaration is deleted, and the kept one takes its scope when that is wider. This is the plan's last step. Item `GROUP_CHANGED` (`replaced: <old group id>:<artifactId>, <configured>:<new artifactId>`, one per pom and artifact), count `groups_changed` per element. A jar that cannot be read, or whose classes are mostly elsewhere, stays as rule P2 leaves it; without the core's classes nothing is replaced. An `<exclusion>` is never edited |
| P3 Boot management | every pom whose parent is not in the tree. Without a parent: parent `org.springframework.boot:spring-boot-starter-parent` at `target.spring_boot_version`, empty `relativePath`. With a parent outside the tree: the parent stays; `spring-boot-dependencies` is imported in dependency management, the Boot plugin gets that version, the compiler gets `parameters=true` and release `target.java_version` |
| P4 versions Boot manages | an explicit `<version>` of a dependency that the Boot BOM manages (`sbmig.build.boot_bom.load_boot_bom_facts`) is removed; a project property that overrides one of the BOM's version properties is removed, and so is a version property that was referenced **only** by versions this plan removed (a leftover `spring.version` would otherwise be read as the project's Spring line). A property that a plugin configuration, another dependency or a file Maven can filter still refers to stays. **A pin of the project stays**: a version or property override above the BOM's that the **uploaded** pom already had at that place (often a security pin) is kept; a higher value this run's recipes wrote is not a pin (`PomFacts.asis_poms`). **Under a parent outside the tree** nothing is removed: an explicit version of an artifact the BOM manages is set to the BOM's version (removed, the parent's older management would win over the imported BOM), and item `PARENT_KEPT` names the parent. **An own import of a BOM that the Boot BOM itself imports** (`spring-framework-bom`, `jackson-bom`, …: `PomFacts.bom_imports`, read from the Boot BOM; when that list cannot be read, a BOM whose group the Boot BOM manages) is treated like an explicit version: removed, kept as a pin when the uploaded pom had it above Spring Boot's, set to Spring Boot's under a kept outside parent. The same for an own import of `spring-boot-dependencies` itself (a pin of it above the target stays and is item `BOM_PIN_KEPT`). The estimate used when the list cannot be read counts only a BOM whose group id equals a group the Boot BOM manages. Left in place, the project's own management wins over the parent's and the war gets the old Spring under the new Spring Boot. Counted for the report |
| P5 web module | starter for Spring MVC (the one sbmig uses for a web application on the target line); `spring-boot-starter-jdbc` when a datasource moved to `spring.datasource.*` (6.3); with JSPs: `tomcat-embed-jasper`, and the two jakarta JSTL artifacts when a JSP uses a JSTL taglib — then the javax-era JSTL artifacts of the shared list `knowledge/libraries/jstl.yml` (the full migration reads it too; a company overlay's `boot.jstl_superseded` adds to it) are **removed** from the module's pom and its parents in the tree (left in place they win the tag library descriptor and the page fails at run time, while the build is green); the runtime artifacts of `boot.runtime_dependencies` in the rules file (versions: `upgrade.versions`, else looked up; not found = item `RUNTIME_DEPENDENCY`, not a stop); `spring-boot-maven-plugin` |
| P7 what a kept definition needs | the libraries of kept XML classes (section 7, `boot.kept_class_libraries`, `PomFacts.kept_libraries`): added to the module's pom when no pom of its chain in the tree declares them; a declared one is left alone, its version too. A web module whose datasource stays in the XML gets `boot.jdbc_library` (plain `spring-jdbc`, not the JDBC starter, which would switch on Boot's own datasource configuration). A pom that filters resources and gets the starter parent gets `useDefaultDelimiters=true` on the resources plugin, so `${…}` tokens are still replaced |
| P6 packaging | a web module is `war` (it already is in the classic style; a different packaging is changed to `war`). `spring-boot-starter-tomcat` is `provided`. `maven-war-plugin`: an explicit version is removed under the starter parent, and `failOnMissingWebXml` is `false` (old plugin versions stop without a `web.xml`) |

Not done here: `javax` API artifacts, compiler source / target, test libraries. The recipes of the transform step do
those, as for any project. The company parents and mandatory artifacts are **not** applied in this way.

## 5. `web.xml` and dispatcher XML (web module)

Parsed with `sbmig.analyze.webxml.parse_web_xml`. After the conversion `web.xml` and every dispatcher file that was
fully understood are removed from the tree; a carried dispatcher file is **moved** (it is listed under the moved
files, not the removed ones). A `web.xml` that cannot be read or parsed stops the upgrade
(`aborted:upgrade-failed`, tree untouched): half a web module is worse than none. So does a dispatcher file that
exists and cannot be read: its addresses cannot be kept blind.

### 5.1 Dispatcher servlets

The context file of a `DispatcherServlet` is its `contextConfigLocation`, else `/WEB-INF/<servlet-name>-servlet.xml`.

| shape of the file | result |
|---|---|
| **mvc**: a `SimpleUrlHandlerMapping` with one mapping to a bean of class `{Fw}SimpleController`, an `InternalResourceViewResolver` with `prefix` / `suffix` | `{fw}.web.mvc.url-pattern` (the mapping without its leading `/`), `spring.mvc.view.prefix`, `spring.mvc.view.suffix` |
| **json**: a mapping to a bean of class `{Fw}JsonController`, a `BeanNameViewResolver`, a Jackson JSON view bean | `{fw}.web.json.url-pattern` |
| a bean of the framework's REST controller class | `{fw}.web.restful.enabled=true` |
| anything else in the file | **carried**: the file is written to `src/main/resources/<servlet-name>-servlet.xml` without the recognised beans and imported after the root context; item `DISPATCHER_CARRIED` lists the bean ids and, for a file that almost matched a shape, why it did not. A bean id that already exists in an imported file: the file is not imported, item `DISPATCHER_NOT_CARRIED` |

A carried handler mapping (`dispatcher.carried_mapping_classes`) that sets no `order` answers 404 on Spring Boot,
whose static-resource mapping for `/**` comes before a mapping without an order. So it gets
`dispatcher.carried_mapping_order`, but only under the conditions of the table below (an order on a mapping
with a catch-all key would make it answer static files and unknown addresses).

**A carried file used to be a context of its own; now it is part of the one application context, and equivalence
is not promised.** The alternative was measured: the dispatcher kept as its own `DispatcherServlet` with a child
context finds Spring Boot's MVC beans through its ancestors, so its own unordered mapping loses to Boot's resource
mapping and Boot's view resolvers come before its own; isolating that takes generated code nobody here can check
against the real framework. So the contract of a carried file is:

1. it is merged, and the report says once, in plain words, that its addresses have to be started and looked at;
2. every hazard class that can be seen in the file is named in its item with what to do (table below);
3. an edit of ours is made only when it is exact and small, and never when it can make things worse than no edit.

| in the carried file | result | reason in the item |
|---|---|---|
| a handler mapping (`dispatcher.carried_mapping_classes`) without `order` whose every key lies inside the dispatcher's own addresses (extension patterns and keys that end with the extension; the one prefix-mapped dispatcher of 5.2; a dispatcher on `/` and keys that are literal paths without a wildcard), that has no default or root handler, is not `abstract`, has no `parent` and is no other bean's `parent` | gets `dispatcher.carried_mapping_order` | `order-set` |
| any other such mapping without `order` (a key such as `/**`, a default handler, a prefix-mapped dispatcher that is not the one with the servlet path, a bean other beans inherit from: the order would be inherited by a child nobody judged) | **no order**: with it the mapping would answer static files and unknown addresses. Its addresses do not answer until the owner narrows the keys and sets an order; the item says so | `order-not-set` |
| a `BeanNameUrlHandlerMapping` | untouched and not named: Spring Boot has its own, so the addresses answer | |
| a bare `<mvc:annotation-driven/>` or `<mvc:default-servlet-handler/>` (`dispatcher.removable_mvc`) | removed: Spring Boot does the same job. A removed default-servlet-handler writes `server.servlet.register-default-servlet=true` | `mvc-removed` |
| any other `mvc:` element | stays | `mvc-namespace` |
| a plain entry of `<mvc:interceptors>` (a `<bean>` or `<ref>`) | wrapped into `<mvc:interceptor>` with one `<mvc:mapping>` per url-pattern of the dispatcher (`*.x` → `/**/*.x`, `/x/*` → `/x/**`), so it still runs on that dispatcher's addresses only. Not wrapped when a pattern has another form | `interceptors-scoped` |
| an interceptor that could not be scoped, an `<mvc:interceptor>` entry, a bean whose class name ends with one of `dispatcher.widening_class_suffixes`, an element of `dispatcher.widening_mvc_elements`, a proxying element (`dispatcher.proxying_elements`: `aop:aspectj-autoproxy`, `aop:config`, `tx:annotation-driven`) | stays, and now applies to **every** address or bean of the application | `application-wide` |
| a view resolver that answers every view name (`dispatcher.jsp_view_resolver_classes`), unless its prefix and suffix are literally those written for the converted mvc shape and it has no other property than the ones the mvc shape ignores and a standard `viewClass` | stays. Spring Boot's own resolver steps back when another exists, so the written `spring.mvc.view.prefix` has no effect and the framework's pages are looked up through this one | `view-resolver-conflict` |
| a placeholder configurer | stays (a legacy class is renamed, 6.2). It now also processes the root context's beans; two strict ones stop the start on each other's keys | `placeholder-configurer` |
| a bean with the class of a top-level bean in a kept root context file of the module (a file a pattern matched included; an inner bean is no injection candidate and does not count) | stays. Injection by type that found one bean now finds two | `same-class-in-root` |
| a `context:component-scan`, an `mvc:annotation-driven` (also a bare one that was removed) or beans named like an address, in a file of a dispatcher whose patterns are not `/` or `/*` | stays. The classic dispatcher served them only under its own patterns; Spring Boot serves annotated controllers and address-named beans at their own addresses | `addresses-may-open` |
| a `ContentNegotiatingViewResolver` (`dispatcher.conflicting_view_resolver_classes`) | stays. Spring Boot defines its own; the carried one's default views stop answering | `view-resolver-conflict` |
| (in a kept root context file) a proxying element | its advice now reaches the carried beans | `root-proxying-applies` |
| a bean whose project class implements `ServletConfigAware` | no longer gets the old servlet's configuration | `servlet-config-aware` |

The patterns are those the dispatcher has on Spring Boot (`webplan.boot_patterns`, used for the file and for the
item alike): with the one prefix-mapped dispatcher of 5.2 every request is that dispatcher's and lookups are
relative to the servlet path, so its interceptors are scoped to `/**`, never to `/x/**`. The facts about the rest
of the application that these checks need travel in `model.MergeFacts`. A near-miss of a shape is written in the
item as `<code>: <bean ids>` (`DispatcherFile.problem_ids`: the mapping, controller or view resolver the code is
about), with the servlet's name where no bean can be named. A handler mapping's keys are read from `mappings` /
`urlMap` of a `SimpleUrlHandlerMapping` only (`props`, `map`, the `key=value` text form, a `p:` attribute); any
other class or form counts as "cannot be read", which means no `order`.

A shape is recognised all or nothing: its beans may carry only the properties the rules file names (a view
resolver: `prefix`, `suffix`, `order`, and a `viewClass` that is one of `view_standard_classes`), and their ids and
names may occur **nowhere else in the file**, attribute values and element text alike. A shape the project does **not** have is switched off (`{fw}.web.json.enabled=false`, `{fw}.web.mvc.enabled=false`):
the upgrade never opens an address of a framework shape the project did not serve. (*sbmig*.) Addresses that the
merge of a carried file may open are named (`addresses-may-open`), not closed. A second dispatcher of a shape already
taken is carried as the whole file. A written value must be a single placeholder or pass the credential check and
hold no line break; anything else is named in an item, never written.

### 5.2 Everything else in `web.xml`

Goes through `sbmig.restructure.webxml_registrations.plan_registrations` with the skip table of
`knowledge/config/web_xml_rules.yml` **plus** the framework rows of the rules file:

| declaration | result |
|---|---|
| `{Fw}CharacterEncodingFilter` | the encoding keys the skip table uses for Spring's own filter |
| `{Fw}LazyTransactionReleaseFilter` | `{fw}.web.filter.lazy-tx.enabled=true` |
| `{Fw}HttpReceiverAdapter` servlet | `{fw}.web.http-receiver.enabled=true`, `.url-pattern`; an init-param whose name equals a key when letters and digits are compared without case becomes that key, any other init-param is item `WEB_INIT_PARAM` |
| `{Fw}CacheClearServlet` | `{fw}.web.cache-clear.*`, same rule |
| `ContextLoaderListener` + `contextConfigLocation` | the named files join the root context files (6) |
| other filters, servlets, listeners, error pages | registration beans in a generated class, as in a restructure |
| a filter the generated class registers; a project servlet it registers for `*.jsp` / `*.jspx` | the Tomcat safeguards of the ordinary flow, from the same code (`sbmig/restructure/tomcat_safeguards.py`, decided after the pom plan): `KeepResponseOpenAfterForward` when the Boot major is 4 and the web module's pom chain, as the edits leave it, runs the embedded Tomcat (no Jetty / Undertow declared; an excluded Tomcat starter alone does not count, the pom plan adds it back), plus `META-INF/context.xml` in the web root when the build packages it (`src/main/webapp` or the war plugin's `warSourceDirectory`; an existing one is not changed); `JspServletMappingForProject` for the servlet. Items `keep-open-written`, `context-xml-written` (`context-xml-written-alone` without the class), `jsp-mapping-written` and, when a class is missing, `keep-open-names-taken`, `context-xml-extend`, `jsp-mapping-names-taken`, `jsp-mapping-not-tomcat`, `jsp-mapping-not-boot-4` (docs/INTERFACES.md "v2.1z-di") |
| a filter mapped by `<servlet-name>` to a servlet nobody registers afterwards (a `DispatcherServlet`, a servlet Spring Boot or the framework replaces) | mapped to that servlet's url-patterns as `web.xml` wrote them: a mapping by servlet name applies to the requests the servlet got. Its own url-patterns and dispatcher types stay. **A dispatcher on `/`**: the filter is mapped by servlet name to Spring Boot's own dispatcher (`web.boot_dispatcher_name`), because for a filter the pattern `/` matches the root address only; when other dispatchers were merged into that servlet, item `filter-scope-wider` says the filter now also sees their requests. When the named servlet has no url-pattern and nothing else is left, the filter is not registered (without a mapping it would run for every address) and item `WEB_FOLLOWUP` says `filter-on-replaced-servlet` |
| several `<filter-mapping>`s of one filter with different dispatcher types | one registration with the **union** of the patterns and of the dispatcher types (a mapping without types counts as `REQUEST`), read from the raw `web.xml`: the filter never runs on fewer requests than before; item `filter-dispatcher-types` says it may run on more. (The shared parser merges the mappings and keeps one set of types; the restructure's generator is unchanged) |
| the order of the filters | as the servlet specification runs them: filters matched by url-pattern first, then those matched by servlet name. A filter that had only servlet-name mappings and is now mapped by url-pattern is ordered after every filter with a url-pattern mapping of its own. A filter that has both kinds keeps its place (one registration has one place, a second would be a second filter instance); when a url-pattern filter is declared after it, item `filter-order-differs` says that for the requests it matched only by servlet name it now runs earlier |
| a pattern copied from a servlet-name mapping that another registered servlet's path pattern overlaps (`*.do` and a servlet on `/e/*`) | the filter now also runs on that servlet's requests: `filter-scope-wider` |
| a filter declared without any `<filter-mapping>` | not registered (without a mapping Spring Boot would run it on every request): `filter-without-mapping` |
| the dispatchers' own url-patterns | **One standing item for every web module that is made a Spring Boot application** (`WEB_FOLLOWUP` `single-dispatcher`, on its `application.properties`): each classic dispatcher answered only its own url-patterns; now one dispatcher on `/` (or the servlet path) answers everything, so the static files of the webapp root and of the classpath, every annotated controller that is a bean (whatever dispatcher it belonged to) and JSPs outside `WEB-INF` answer at their own addresses whether or not the old patterns covered them. The ways this can open an address are too many to detect one by one, so the fact is always stated; three refinements say more where it is known: `root-files-open` (a classic dispatcher was mapped to `/` or `/*` and took every request: files of the webapp root were not served before), `annotated-controllers` (the main sources of some module hold a class annotated with one of `web.controller_annotations`, however it becomes a bean; `annotated-controllers-unchecked` when the sources are too many to look at), and `addresses-may-open` on a carried file (5.1) |
| welcome files | Spring Boot opens only `index.html` of the webapp root for `/`. Per folder, the file the container served is the first name of the list (the declared list, else `web.welcome_defaults`) that exists there; when that is anything but the root's `index.html` it is named: `welcome-file-not-served` |
| session timeout, cookie settings, tracking mode | `server.servlet.session.timeout`, `web.session_cookie`, `web.session_tracking_key` |
| `context-param` | the key of `web.context_params.keys` (`spring.profiles.active`, …), else `server.servlet.context-parameters[<name>]` (the bracket form keeps a name with dots or upper case as it is) |
| `DispatcherServlet` init-params | the key of `web.dispatcher_params`, else an item |
| one `DispatcherServlet` mapped to a path prefix (`/x/*`) | `spring.mvc.servlet.path=/x`, so the addresses stay, and `server.servlet.register-default-servlet=true`, so the static files of the webapp root keep theirs; any other prefix or exact-path mapping is an item |
| an init-param whose name looks secret or whose value fails the check | not written as a literal: the registration reads it from the Environment under `web.init.<bean>.<param>`, and item `WEB_INIT_PARAM` (`secret-from-property: <bean>, <parameter>, <key>`) names the key. **The application does not start without that key.** A name is judged after dropping everything but letters and digits and lower-casing: it is withheld when it contains a word of `web.secret_words` or equals one of `web.secret_exact`. A harmless name that is caught only means its value is read from a property; a secret that gets through is a defect |
| every other top-level element (`env-entry`, `resource-ref`, `jsp-config`, `security-constraint`, …) | an item with the element's name as its reason |

**Nothing `web.xml` declares disappears silently**: a test feeds a file with every top-level element of the
servlet schema and names where each one went. Follow-up sentences of `plan_registrations` are not passed on; the
items are rebuilt from the plan's fields as reason codes (`webplan.WEB_REASONS`, split into
`NOT_CONVERTED_REASONS` and `CHECK_REASONS`, which are the two groups the reports show). Something that was fully
carried (a session timeout written as a property) is not an item.

## 6. Application context XML

Root context files: `applicationContext.xml` at a resource root, files named by `contextConfigLocation`, and what
they `<import>`. A file under `WEB-INF` is moved to `src/main/resources/` keeping its path below `WEB-INF` (a taken
name gets the prefix `webinf-`); an `<import resource>` the move would break is rewritten to a `classpath:`
location. The application class imports with `@ImportResource("classpath:…")` the root files that no other file
of the set imports.

**Classic overriding is kept.** An application that imports XML gets the properties of `boot.xml_import_props`
(`spring.main.allow-bean-definition-overriding=true`). Classic Spring let a later definition of the same name win,
so a file imported by two files (a diamond), or an `mvc:` element whose infrastructure beans Spring Boot also
defines, started there and stops a Spring Boot context without the property.

**A location is never narrowed, and what cannot be read is not dropped.**

| location | result |
|---|---|
| a `classpath:` / `classpath*:` location with a pattern | goes into `@ImportResource` **as written** (it can match files of other modules and jars); the matches inside the module are read and edited in place and are not imported a second time by name; item `WEB_FOLLOWUP` (`pattern-as-written`) |
| a `classpath:` location that is not in the module | imported as written (`outside-module`) |
| a location with a `${…}` placeholder | imported as written after the credential check (Spring resolves it from the Environment, as the classic loader did); item `WEB_FOLLOWUP` (`placeholder-location`) names the parameter, not the value |
| a root context file that cannot be read (too large, not well-formed, an odd encoding) | imported as written, moved as bytes when it lies under `WEB-INF`; items `UNREADABLE` and `WEB_FOLLOWUP` (`imported-as-written`) |
| any other location that cannot be resolved | an item (`not-resolved`), never a guess |

Whenever a part of the context cannot be seen (a pattern, a location with a placeholder, a root file imported as
written, an unresolved location), the context is **not complete**: the datasource does not move and the query beans stay (6.1, 6.3,
reason `context-not-complete`). A plain `classpath:` import of a file in another module does not make it
incomplete; it only keeps the "no datasource" exclusion from being written.

**Nothing of the project's own is rewritten into Java.** (*sbmig*; the guide registers DAO and transaction beans in
a `@Configuration` class. Left in the imported XML they are the same definitions, with every property, serializer
and destroy method they had; the real samples carry more than the guide's examples do. Item `XML_BEANS_KEPT` lists
the files and bean counts for the owners to check.) The upgrade itself writes no `@Configuration` class; after the
run's last build passed, the step of section 11 "Bean definitions as Java configuration" may move the definitions
it can check into one, and the beans this section's items name stay in the XML.

Edits are **span edits on the original text** (the bytes of one element are cut or replaced); nothing is
re-serialised, comments and layout stay (also a comment above a removed bean). A declaration inside a nested
`<beans>` (a profile) counts for ids and for the datasource count but is never removed. A file is deleted only when
nothing is left in it and every `<import>` of the set could be resolved; imports that pointed at it go with it.

### 6.1 Core beans

| bean id | removed when | kept when |
|---|---|---|
| `serviceManager` | its properties are only `cacheManager`, `serviceLoader` (refs to those ids) and `preloading` | anything else (other property, constructor argument, init / destroy method, parent, other class) |
| `serviceLoader`, `cacheManager` | no property, constructor argument, init / destroy method | anything else |
| `queryLoader`, `queryManager` | default-shaped as above **and the datasource moved** (6.3) | anything else: with a datasource that stays in the XML (a JNDI lookup, a proxy, a kept pool) or a context that is not complete, the framework's condition cannot be relied on to see it, so the query beans stay too |

A core bean that another declaration names as its `parent` stays (a child cannot inherit from an auto-configured
bean): in any Spring XML file of the tree, not only in the root files (`contextxml.TreeFacts.parents_named`,
built once by the pipeline's survey). No core bean is removed when the tree holds a `PropertyOverrideConfigurer`
or `<context:property-override>` (it sets bean properties by bean name: reason `property-override`) or when the
survey of the tree is not complete.

A removed bean leaves its setting behind: `{fw}.cache.type=jcs` for the JCS class, `{fw}.service.loader=db` for the
DB loader class, `{fw}.service.preloading=true` (a `false` writes nothing, a placeholder is carried as it is). A
core class under another id is kept. A kept core bean is item `CORE_BEAN_KEPT` (it wins over the
auto-configuration, so the `{fw}.*` key for it has no effect). `lazy-init` is ignored for this decision, and so is
an attribute that only states its default (`core_beans.default_attrs`).

### 6.2 Placeholder configurer

A `PropertySourcesPlaceholderConfigurer` / `PropertyPlaceholderConfigurer` bean (or
`<context:property-placeholder>`) whose only location is `{fw}.properties` under `${CONFIG_PATH}` is removed: the
Boot line loads that file itself. Spring's classes are recognised by their full name
(`placeholder.spring_classes`), the framework's by simple name; a project class that only has the same simple
name (often a subclass that decodes values) is never removed or renamed: it is kept and named
(`project-configurer`), and it blocks the datasource move like any kept non-standard configurer. Any other one is kept, item `PLACEHOLDER_KEPT`; so is one on the standard
location that sets `placeholder.lenient_props` (Spring Boot's own configurer stops on a `${…}` it cannot resolve).
A kept configurer of a legacy class is renamed (`placeholder.legacy_classes`): next to the old class Spring Boot
registers its own strict one and the start stops. The renamed bean also gets `localOverride` set to `true` when
it does not set it (reason `local-override-set`): the old class let the values of its own file win over system
properties, the new one asks the Environment first, and without this a key such as `home`, or `DB_URL` in a pod,
would silently change its value. A kept **standard** configurer does not block the datasource
move; any other kept one does.

### 6.3 Datasource

A bean of class `BasicDataSource` (commons-dbcp or dbcp2) moves to `spring.datasource.*` **only when all hold**:
it is the only `DataSource` bean of the context **and every reference to its id is a `dataSource` property of
another bean** (a proxy that wraps it, an alias, a constructor argument: it stays); no non-standard placeholder
configurer was kept (6.2); its password
is absent, empty or a `${…}` placeholder (a literal password is never written anywhere: the bean stays where it is);
its URL is a placeholder or passes `sbmig.fwconvert.datasource.may_carry_credentials`; every value is a literal or a
single placeholder (a placeholder with a literal default counts as a literal: a password default keeps the bean
where it is); the context is complete (section 6) and every one of its files could be read; its id, names or
alias occur in no other Spring XML file of the tree (a carried dispatcher file, another module's file: a
`#{shopDataSource.url}`, a `targetObject` or a `parent` there breaks on the new pool); the tree holds no
`PropertyOverrideConfigurer`; the survey of the tree is complete; **and every bean that refers to it through a
property is a Spring class of `datasource.plain_users` (a JDBC template, a transaction manager) or a framework
class**: the type a project class's setter takes cannot be judged from XML (one typed to the old pool class
broke on the new pool), so a project DAO keeps the datasource in the XML. A framework class here is a class
outside `org.springframework.` whose simple name starts with the framework's name and which is not one of the
tree's own classes (section 3).

"A `DataSource` bean" is a class whose simple name ends with one of `datasource.other_datasource_words`, or
one of `datasource.namespace_elements`.

| bean property | key |
|---|---|
| `driverClassName` | `spring.datasource.driver-class-name` |
| `url` | `spring.datasource.url` |
| `username` | `spring.datasource.username` (a placeholder, or a plain name) |
| `password` | `spring.datasource.password` (placeholder only) |
| `minIdle` | `spring.datasource.hikari.minimum-idle` |
| `maxTotal`, `maxActive` | `spring.datasource.hikari.maximum-pool-size` (a value below 1 is not written) |
| `defaultAutoCommit` | `spring.datasource.hikari.auto-commit` |

Every other property is **not carried**. Every moved datasource gets `DATASOURCE_OPTIONS` items: the names not
carried, and a reason code for each default that now differs (`pool-size-default`, `min-idle-default`,
`pool-unlimited`). The bean is removed; when its id
is not `dataSource`, `<alias name="dataSource" alias="<id>"/>` takes its place so that the kept DAO and transaction
beans still find it. A datasource that does not move stays in the XML (item `DATASOURCE_KEPT` with the reason as a
code, never a value) and gets the XML fixes of section 7. No datasource bean at all: the datasource
auto-configuration is excluded in `application.properties`.

### 6.4 Transaction managers

*sbmig* (the guides are silent). An upgraded application imports its XML under classic overriding (section 6).
Spring Boot's `TransactionAutoConfiguration` then applies `@EnableTransactionManagement`, whose advisor has the
bean name that `<tx:annotation-driven>` registers (`org.springframework.transaction.config.internalTransactionAdvisor`)
and replaces it. Boot's interceptor names no manager: it asks the context for the one `TransactionManager` by type.
Measured on Spring Boot 4.1.0 (a started application, a `@Transactional` call, the manager that began the
transaction):

| XML | without a rule, the auto-configuration on the classpath | with `TransactionAutoConfiguration` excluded |
|---|---|---|
| one manager, the declaration names it | Boot's advisor, that manager | the XML's advisor, that manager |
| two managers, none `primary`, the declaration names one | `NoUniqueBeanDefinitionException` on every call (the application starts); with overriding switched off the context does not start | the named manager |
| two managers, the OTHER one `primary` | the other manager, silently | the named manager |
| two managers, the named one `primary` | the named manager | the named manager |
| two managers, no declaration | `NoUniqueBeanDefinitionException` (the classic application ignored the annotation) | not transactional, as the classic application |

The auto-configuration is only on the classpath when the war has `spring-boot-jdbc` (the JDBC starter, section
6.3) or JPA; excluding a class that is not there is accepted by Boot. Measured on an upgraded project
whose two datasources stayed in the XML (the upgrade then adds `spring-jdbc` only, section 6.3): the
auto-configuration is absent and the XML's declaration is in force without the line, also with the other
manager `primary`. The line is written all the same: what else brings `spring-boot-jdbc` (the framework's
Boot line, a MyBatis or JPA starter) is not known at the upgrade.

**Scope.** Every web module the upgrade makes a Spring Boot application. A module that already was one is not
looked at. **Seen files** are the Spring XML files that end up in that application's one context and that the
upgrade read, in their final content: the kept root files with what they import inside the module, and the carried
dispatcher files. A file imported as written without being read (unreadable, outside the module, a pattern) is not
seen; the decision is made on what is seen.

**A seen transaction manager** is a named bean definition (top level or inside a nested `<beans>` profile; not an
inner bean, not `abstract="true"`) for which (a) the simple name of its class ends with an entry of
`transactions.manager_class_suffixes` (`TransactionManager`), or (b) a `tx:annotation-driven` or `tx:advice` names it
in `transaction-manager` (absent = `transactionManager`), or (c) another bean refers to it through a property of
`transactions.manager_ref_properties` (`transactionManager`; `<property ref>`, `<ref bean>`, `p:…-ref`). An `<alias>`
and the `name` attribute are the same manager. What a bean of `transactions.jta_wrappers` (`JtaTransactionManager`,
matched at the end of the simple name) takes as `transactionManager`, `userTransaction` or by constructor is the JTA
provider's object, not a Spring manager (the classic Atomikos shape counts one manager). A name (b) or (c) gives
that no seen file defines counts (a manager defined elsewhere). `<tx:jta-transaction-manager/>` defines
`transactionManager`. `tx:` is decided by the namespace URI, never by the prefix. A name holding `${` or `#{` is
not followed. A name defined twice: the later definition decides, as under classic overriding. Nothing is read
outside what `contextxml.parse_xml` parsed (the XML limits of section 6 apply).

**A declaration** is a `tx:annotation-driven` element of a seen file, with the manager it names.

| managers (M), declarations (D) | result |
|---|---|
| M < 2 | nothing: no property, no item; the result is byte-identical to the upgrade without this rule |
| M >= 2, D >= 1, exactly one manager `primary="true"` and every declaration names it | nothing (Boot's choice by type is the declaration's) |
| M >= 2, D >= 1, otherwise | `spring.autoconfigure.exclude` with the classes of `boot.tx_declared_excludes` (the full name of `TransactionAutoConfiguration`) in `application.properties`; item `TX_MANAGERS` `declaration-kept: <managers>`, plus `declarations-differ: <names>` when the declarations name different managers (one context: the declaration read first decides) |
| the same, but the line cannot be written | item `declaration-replaced: <managers>`: the rules list is empty (`boot.tx_declared_excludes: null` in an overlay; an empty list does not switch it off, because the overlay adds list entries), or the project's `application.properties` (or an earlier part of the upgrade) already sets the key with a value that lacks a class of ours, which section 9 leaves alone; a value that already holds every class keeps the declaration (`declaration-kept`) |
| M >= 2, D = 0 | no property; item `no-declaration: <managers>` |

`spring.autoconfigure.exclude` is one key: when the "no datasource" exclusion of section 6.3 applies too, the
result is one property whose value holds both lists (the datasource classes first) under one comment that is true
for both. The item points at the file of the first declaration (or of the first manager).

**Why the exclusion, not an edit.** No XML file is edited for this, no bean gets `primary` and no Java class is
generated. An edit of a kept XML file is the change that stops applications where the survey does not see
everything (section 7: an edit that is not needed is not made); a generated `TransactionManagementConfigurer` fails
when the framework or the project already has one. With the exclusion the XML's own declaration works as in the classic
application, so a false "two managers" costs nothing that the classic application did not have; a miss leaves the
behaviour of the table's middle column.

Doubtful shapes, decided: a bean with a `parent` and no class is not a manager by (a); a manager wired only through
a constructor argument of a non-JTA bean is not counted by (c); `mode="aspectj"` is a declaration like any other; a
declaration inside a profile counts; a `ChainedTransactionManager` counts with its members.

## 7. Fixes in kept XML and in logging configuration

Applied to every Spring XML file that stays (root context, carried dispatcher files, files they import, the
Spring XML of other modules) as span edits. Class names are matched as full names of public libraries.

**An edit that is not needed is not made.** A class is renamed only when the old class no longer exists on the
target line, so that the rename cannot make a start worse:

| what | from | to |
|---|---|---|
| JSON view of Jackson 1 | `…view.json.MappingJacksonJsonView` | `…view.json.JacksonJsonView`, only for a bean without property, `p:` / `c:` attribute or constructor argument; named in the file's item (`json-view-replaced`: the JSON it writes can differ, dates for example). A bean that sets something keeps its class and is named (`json-view-kept`: the class is gone, the owner replaces it) |
| scheduler beans | `…quartz.CronTriggerBean`, `SimpleTriggerBean`, `JobDetailBean` | `…FactoryBean` of the same name |
| local reference | `<ref local="x"/>`, `<idref local="x"/>` | `<ref bean="x"/>`, `<idref bean="x"/>` |
| MongoDB factory | attribute `mongo-ref` of `mongo:db-factory` | `mongo-client-ref` |

**Not renamed: the connection pool class (`org.apache.commons.dbcp.BasicDataSource`) and
`MappingJackson2JsonView`.** Both still work on the target line, and no fix renames a property. The vendor's
guide renames the pool class to its dbcp2 successor with `maxActive` → `maxTotal` and `maxWait` →
`maxWaitMillis`; three review rounds showed that this cannot be done safely from the XML alone: another bean
inherits from the pool bean, calls `getMaxActive`, reads `#{pool.maxActive}`, a `PropertyOverrideConfigurer`
sets the old property name, a file the survey does not see holds a child. In every one of those cases the
application starts when the bean is left alone. **Instead the library of a kept class stays on the classpath**
(`boot.kept_class_libraries`): when a kept Spring XML file of a module uses such a class (top-level or inner
bean, `contextxml.kept_classes`) and no pom of the module's chain declares the library, the pom plan adds it (an
older framework version may have brought it, the new one does not): without a version when the Boot BOM manages
it, else with the one from `upgrade.versions` or the newest release in the repository; none found = item
`RUNTIME_DEPENDENCY`. The library advisory of the report tells the owners that the old pool is still in use and
how to replace it.

Logback (`logback.xml`, `logback-test.xml`, `logback-spring.xml`): a `<logger>` whose only child is
`<level value="x"/>` becomes `<logger … level="x"/>`.

## 8. XML namespaces of the framework's own files

With `upgrade.xmlns_base` set: a file whose root element is `service` (name ends with the service suffix of the
rules file) or `queryMap` (the framework's SQL file) and has no default namespace gets
`xmlns="<base>/service"` / `"<base>/query"` on its root element (text insert, nothing else changes). Without the
value: nothing is added, one item `XMLNS` with the counts.

## 9. Generated files (web module)

| file | content |
|---|---|
| `<root package>/<Name>Application.java` | `@SpringBootApplication(scanBasePackages = "<package>")`, `@ImportResource` of the kept files, `extends SpringBootServletInitializer`. The class sits in the root package of the project, as Spring Boot's convention has it: the group id's package when every package of the project's main Java sources is under it (or there is none), else the longest package they share when it has two segments or more, else the group id's package. `<package>` = the root pom's group id + `.boot` (numbered while it is or contains a package of the project): the generated classes below live there, and `scanBasePackages` names it, so that the class scans **nothing** the classic context did not load (*sbmig*). `<Name>` = the artifact id in camel case, `Boot<Name>` when the project already has that class in the root package. Boot's auto-configuration package is the root package: an auto-configuration that looks for the project's classes there (the mappers, repositories or entities of a Boot starter the project declares itself) finds them |
| `<package>/WebXmlRegistrations.java` | only when 5.2 left something to register |
| `<package>/KeepResponseOpenAfterForward.java`, `<webapp>/META-INF/context.xml` | only when the registrations register a filter and the result runs the embedded Tomcat of Spring Boot 4 (5.2); the class name gets `Sbmig` in front when it is taken, no class when both are taken; `context.xml` only in a web root the build packages (`src/main/webapp` or the war plugin's `warSourceDirectory`), an existing one stays as it is |
| `<package>/JspServletMappingForProject.java` | only when the registrations register a project servlet for `*.jsp` / `*.jspx` (5.2); same name rule |
| `src/main/resources/application.properties` | the keys of sections 5 and 6, escaped as `java.util.Properties` writes them; an existing file keeps every line it has, new keys are appended, and a key it already defines with another value becomes item `WEB_FOLLOWUP` (the existing line wins) |

`{fw}.config.path` is **not** written (it belongs to the environment, and `-DCONFIG_PATH` keeps working): item
`CONFIG_PATH` also names the licence file.

## 10. Hand-over items

`{code, file, what}`; `what` never holds a line or a value of the project, only names (bean ids, property names,
file paths). Its form is `<reason>`, `<reason>: <names>` or names, parts joined by `"; "`; a reason is a code from
a tuple the producing module exports (`*_REASONS`), and the two report renderers turn every code into a sentence
(a test fails when a module exports a code the tables lack). A name from a project file is written only when it
consists of name characters and is short. Codes: `XML_BEANS_KEPT`, `CORE_BEAN_KEPT`, `PLACEHOLDER_KEPT`, `DATASOURCE_KEPT`, `DATASOURCE_OPTIONS`,
`DISPATCHER_CARRIED`, `DISPATCHER_NOT_CARRIED`, `WEB_INIT_PARAM`, `WEB_FOLLOWUP`, `REMOVED_MODULE`,
`RUNTIME_DEPENDENCY`, `XMLNS`, `CONFIG_PATH`, `NOT_WEB`, `MONGO_OPTIONAL` (a service XML uses the framework's MongoDB
find activity: its result is an `Optional` from the first jakarta version on, which no build shows),
`UNREADABLE` (a file that could not be parsed and was left alone), `PARENT_KEPT` (a parent pom outside the tree
may manage versions older than Spring Boot's), `TX_MANAGERS` (several transaction managers, section 6.4; reasons
`transactions.TX_REASONS`), `CLASSIFIER_REMOVED` and `CLASSIFIER_KEPT` (rule P2c of section 4; reasons
`pomplan.CLASSIFIER_REASONS`), `GROUP_CHANGED` (rules P2g and P2h of section 4; reason `pomplan.GROUP_REASONS`).
The pom plan keeps one item per artifact (`code` and `what`), whatever the number of poms that hold it; for the
codes whose subject is the pom itself (`pomplan.PER_POM_CODES`: `UNREADABLE`, `PARENT_KEPT`, `BOM_PIN_KEPT`) it
keeps one item per pom.

**An item's text never stops a run and is never read as something else.** `pipeline.check_result` repairs an item
whose text breaks the form (it keeps the reason code and drops the names) and goes on; only a structural problem
of the plan stops the upgrade (two edits for one file, a file written and deleted, an import of a file that will
not exist). For the item codes of `model.ITEM_NAMES_FIRST` a part without a colon is names: a bean called
`missing` or `encoding` is never turned into a reason. The renderers read a reason only before the first `": "` of
a part; a part that is neither a known reason nor names reads "see the file". A part names at most
`report.max_names` names (20); the rest is one last name `+<n>`, rendered "and <n> more". An item with more than
two parts is rendered as one sub-bullet per part.

## 11. The run

**The upgrade is applied after the recipes.** With the framework raised first, a project whose sources are still on
`javax` does not compile against the jakarta line, OpenRewrite's forked run fails, and a reactor ends
`rewrite-failed`. So the recipes run on the tree as uploaded, which compiles, as in the way `reduced`:

1. **Intake** (`Orchestrator._intake_upgrade`, after the step that makes sure a root pom exists; a root pom that
   intake generated for a single top pom such as `APP/pom.xml` is only read for its modules and removed again
   after the run's last build, `docs/INTERFACES.md` "v2.1z-co"; the modules that top pom lists only inside
   profiles are listed by the generated root too and do not count as top poms, "v2.1z-em"): availability,
   rules, `pipeline.upgradable_summary`, the facts (target version). No edit, also in a dry run, which plans like
   a real run. Journal `framework_upgrade_planned`, or `framework_upgrade_skipped` /
   `framework_upgrade_unavailable`.
2. **Analysis and plan** of the uploaded tree. `_mark_upgraded` gives the profile `way = "upgrade"`,
   `fix_loop = upgrade.fix_loop` and the reduced scope, whatever `framework.scope` says: an upgraded run never
   gets a restructure. A module whose as-is build draws its content from folders outside it is normalised at the
   end of this planning (`normalize.framework`, `docs/INTERFACES.md` "v2.1z-es"); the analysis and the plan are
   then repeated on the normalised tree. Plan: `transform.rewrite` → `transform.jsp_jakarta` → **`transform.framework_upgrade`** →
   `verify.build`; the recipe buckets are those of a full run of the project's case unless `upgrade.recipe_sets`
   names others.
3. **The step** runs `pipeline.upgrade_project` on the tree the recipes left, `check_result`, applies the edits and
   commits `upgrade: framework on Spring Boot`; then the effective-pom capture and the fix loop's version facts are
   read again from the upgraded tree. A failure stops the run (`aborted:upgrade-failed`); the tree is then as the
   recipes left it. Nothing to change: journal `framework_upgrade_skipped`, the run goes on as `reduced`.
   **The step needs the recipes**: when `transform.rewrite` was skipped (time budget, stop) or failed, the step is
   skipped (`recipes did not run`): the framework's jakarta line over `javax` sources is worse than the reduced
   result. A dry run skips the step with reason `dry_run`.

Every end of a chosen upgrade has its own reason in the journal event `framework_upgrade_skipped`:
`nothing to upgrade`, `not declared in a pom`, `no root pom`, `nothing to change`, `recipes did not run`, each
with one hand-over line (`upgrade.skipped_line`, read back by `upgrade.skip_reason_of`), and `dry_run`, which
writes no hand-over line (the report says that it was a dry run). The three reasons decided at intake state the
way the run is handled (never what it "did": the line is written before the run has done anything). The two
decided at the step **name what ran**: a planned upgrade uses the recipe sets of a full run of the project's
case, so when the step finds nothing to change those recipes have already run, and the line lists them (or says
that no recipe ran); the label "JDK 21 and Jakarta only" would be false there. A run whose upgrade was planned and that ended before the step (a stop, an abort in the recipes,
`--stop-after`, a process that died) has none of these: the page and the reports say that the run ended before
the upgrade step. A run stopped during intake or analysis, before the framework was looked at, has no framework
text at all. After a skip at the step the run is a `reduced` run in everything that follows
(`Orchestrator._upgrade_back_to_reduced`: the profile, the planner's scope note, the fix loop's setting
`framework.fix_loop`, the KB scope, the guard); it does not rewrite what the recipes already did.
`upgrade.fix_loop` governs only a run whose upgrade is planned or applied.

The profile and the reports' "before" stay the analysis of the uploaded tree; the code-change base stays the as-is
snapshot (unlike `convert`), so `changes.patch` and the code-change view show the upgrade's edits. Contract:
`docs/INTERFACES.md` "v2.1z-cn".

**Nothing is deleted before the commit.** Every file the upgrade changes or removes is first copied to
`<run dir>/upgrade/asis/`, with a marker `apply.json`; a failure (also an interrupt) puts the copies back, removes
what the edits created and resets git to the as-is commit. Both are removed after the commit and after a complete
roll-back, and stay only when the roll-back was incomplete. An edit whose path leaves the tree, is a symlink or
passes through a symlinked directory is refused before anything is written. A SIGTERM during the apply takes the
same path as an interrupt.

**Every file the upgrade writes is in the tree every later reset returns to.** A file the upgrade **creates** is
added to the upgrade commit even when the project's ignore rules hide its path: its content is the upgrade's, and
left untracked it would be deleted by the roll-back of a later fix attempt that touched it (measured: a green
build without its `application.properties`). A file that **existed** is never force-added: the as-is snapshot
does not hold it, so every line of it would be an added line of the code-change diff. And because such a file
could not be restored by a later roll-back either, **the upgrade stops before writing anything when it would have
to change, move or remove an existing file that the project's ignore rules hide** (`aborted:upgrade-failed`; the
reason names the paths and says to take them out of the ignore rules and upload again).

**The fix loop knows.** Once the step has applied the upgrade, the fix prompt says that the run raised the
framework to `<version>` on Spring Boot `<version>` after the recipes and made the project a Spring Boot
application that imports its XML bean definitions; the version a fix may use for a family artifact is the new one; a fix may change sources and dependencies as in any Spring Boot project; it must not change the
framework's version or a `<parent>`, move modules, bring `web.xml` back, or replace the imported XML by Java
configuration. The framework guard enforces the part that can be checked: an attempt is rolled back, and its
stored script retired (journal `script_retired`) so that no later run reuses it, when it changes the
`@ImportResource` list of a generated application class (read from the code with comments and literals removed: a
commented-out annotation is a removed one), deletes or moves a protected XML file, leaves a protected file with
fewer bean definitions or fewer `<import>` elements than before (no build error is fixed by removing a bean
definition: Maven does not read Spring XML) or with a changed `resource` of an `<import>`, or creates a file at
a path the upgrade removed. Protected is the upgrade's own list of the Spring XML files the upgraded application
can load from the tree (`UpgradeInfo.xml_files`): each web module's context set, the carried dispatcher files,
and every file under any module's resource roots (or the webapp root) that a location or an `<import resource>`
of those files names, patterns and `${…}` read as `*`. A stray Spring XML that nothing names is not protected. A
definition with an id (a `<bean>`, a `<util:list>`, …), a named bean or an `<alias>` may not disappear; beans
without a name are counted. The XML that a Boot-style module loads through the `@ImportResource` of its own
application class is in the list too. An attempt that changes more
protected files than the guard can check is rolled back. A run that is not upgraded gets the same prompt bytes as before. A fix script learned in an applied
upgrade is stored under the KB scope `fw-upgrade` (`sbmig.errors.cases.SCOPE_UPGRADED`), apart from the scripts of
reduced runs (`jdk-jakarta`) and of full runs: the project it was written for is a Spring Boot application on
another framework version.

**What a requester sees.** Flags `framework-upgraded` (not an attention flag), `aborted:upgrade-unavailable`,
`aborted:upgrade-failed`; journal `framework_upgrade_planned`, `framework_upgraded`, `framework_upgrade_facts`,
`framework_upgrade_skipped`, `framework_upgrade_unavailable`, `framework_upgrade_failed`; `<run dir>/upgrade/summary.json` and `items.json` (all items; the report holds at most
`report.max_items`). The reports get the section "Framework upgraded" /
「<이름> 프레임워크를 업그레이드했습니다」. A run whose conversion is done is worded as done even when the build
does not pass (`result_line.conversion_complete`, as for every framework run).

**Bean definitions as Java configuration** (`docs/INTERFACES.md` "v2.1z-dv"; `beanjava.enabled`, default on). After
the run's last build passed, the step `Orchestrator._bean_java` (in `step_finish`, before the library completion)
asks the LLM per XML file that the upgrade's generated application class imports (a `classpath:` location inside
the web module's `src/main/resources`, and what it imports there) to rewrite the definitions it may move as one
`@Configuration` class beside the application class (`<Stem>BeanConfig`), cuts them out of the XML, and keeps the
result only when the final build passes again (one commit `beanjava: XML bean definitions as Java configuration`).
**What stays in the XML and why**: every bean the upgrade's own items say it kept is pinned (stay reason
`kept-by-run`: the items `DATASOURCE_KEPT`, `CORE_BEAN_KEPT`, `PLACEHOLDER_KEPT` and `TX_MANAGERS`, read by
`upgrade.bean_java_pinned`), so the datasource, the framework's core beans, the placeholder configurer and the
transaction managers of section 6 stay where the upgrade's reasoning put them; namespace elements (`tx:`,
`context:`, the framework's), anonymous, parent / child and FactoryBean-reference definitions are never offered;
the model may keep more. A file reached through a pattern or a placeholder location, a file the application class
of a Boot-style module imports, and a file with file-wide defaults stay whole. An emptied file is deleted and its
literal leaves the generated `@ImportResource` list (the annotation goes with the last one). After an applied
step the upgrade record follows the final tree (`upgrade.after_bean_java`): `kept_xml` and `xml_files` (the fix-loop
guard list) lose what went, an `XML_BEANS_KEPT` item loses the moved names, and any other item whose file was
deleted is kept and shown with the original file as its place. A reader sees the upgrade section's sentence that the
LLM moved `<n>` bean definitions, the section "Bean definitions as Java configuration" / 「XML 빈 설정을 Java 설정으로
옮겼습니다」 (per file: XML file, Java class, beans moved, beans left; the beans left with a reason), and one hand-over
item: the build passed, the application was not started, start it and check the listed classes. A run where nothing
was moved reads 「XML 빈 설정」 with one line: the XML is imported as before.

**A sentence about the upgrade is built from what the upgrade did** (`markdown.upgrade_kind`: `application` when
a web module was made a Spring Boot application, `versions` when only the framework's version, poms and XML fixes
changed; whether the version moved; in a reactor, which modules became applications), in the upgrade section, the
flag text, the settled hand-over line and on the page, and a setting is named only when it governed the run.
A stop the requester has to act on (ignore rules, an unreadable file, not available on this server) is shown on
the run card with its Korean reason in full.

**Every moment has its own true sentence**, on the page, in the Korean guide and in the English report: chosen,
planned, applied, skipped with its reason, stopped at the step, ended before the step, built, not built. No text
describes a later moment than the one the run reached ("will be raised" on a finished run, "one build" when none
ran, "remaining build errors" when no build ran). In Korean, "as uploaded" is 「업로드한 그대로」 in this feature
(「올리다」 is the word for raising the framework).

## 12. Not done, not checked

- Java sources are not touched by this package. API changes between the framework's lines, between the Spring and
  library versions underneath (POI, HttpClient, Jackson), and `Optional` results are left to the recipes, the fix
  loop and the owners.
- WebSocket dispatcher files are carried, not converted to the Boot line's WebSocket switch.
- Removed framework modules are named, not replaced.
- Nothing here has run against the real framework: the local checks use a stand-in with the same bean names,
  conditions and keys (`fixtures/libs/example-fw`, version 2.0.0). The stand-in does not model the framework's
  property file, the config path, the licence file, or the REST, receiver, cache-clear and WebSocket switches.
- A family version written as a property that is defined outside the project cannot be resolved; it gets the
  target version as a literal.
- How the real framework matches `{fw}.web.*.url-pattern` below the first path segment is unknown; the value is
  written as the project had it.
- A `commons-dbcp` dependency stays in the pom after its datasource moved to `spring.datasource.*`: project code
  may still use it.
- The order of the framework's own Boot filter relative to the project's filters is the framework's.
- MSA layouts, an external servlet container, and Job mode with this value were not run end to end.
- The Tomcat safeguards (5.2) are sbmig's, not the fix loop's: the run records the digest of each file it writes,
  the fix loop's guard rolls back any attempt after which one is not byte for byte as written, and the end-of-run
  check of the ordinary flow reports one that is no longer as written (`keep-open-removed`, `jsp-mapping-removed`,
  `context-xml-removed` in the group "Generated Tomcat files no longer as written", flag `tomcat-safeguard-changed`).
  A fix that changes the generated application class so that a safeguard is no longer scanned is not seen. A web module that gets Jetty or Undertow only
  through a sibling module still gets the keep-open class (harmless). The registrations class comes from a
  template of its own that lacks parts of the ordinary flow's. A filter the framework registers without `web.xml`
  and `@WebServlet("*.jsp")` are not seen.
- **Merging a carried dispatcher's context into the application's is not equivalent to the classic layout**
  (5.1). Named, not solved: view resolvers of two dispatchers with different JSP folders, two strict placeholder
  configurers, beans of one class in the root and in a dispatcher, addresses that Spring Boot's own handler
  mappings open, advice that reaches beans of another context, a carried mapping with a catch-all key (its
  addresses do not answer until the owner narrows it). Not even named: a dispatcher bean that shadowed a root bean
  of the same id on purpose (the carried file is then not imported, item `DISPATCHER_NOT_CARRIED`), per-dispatcher
  multipart and locale resolvers at run time, `BeanPostProcessor`s that used to see one context, the start order
  of the contexts, a project subclass of a class these checks know by name, a root bean that injects by type and
  now also sees the carried beans, two carried dispatchers with beans of one class, a carried
  `BeanNameUrlHandlerMapping` with properties of its own (interceptors).
- The shared `web.xml` parser merges several `<filter-mapping>`s of one filter and keeps one set of dispatcher
  types. This way works around it (union of the types, an item); the restructure of an ordinary project still
  registers such a filter with the last mapping's types only.
- A carried handler mapping with a catch-all key could be narrowed mechanically to the dispatcher's extension;
  that rewrite is not made.
- The old connection pool class stays in kept XML (section 7); replacing it is the owners' (the library
  advisory says how). Measured on JDK 21 with commons-dbcp 1.4: connections, validation and transactions work;
  the JDBC 4.1 methods it never implemented (`Connection.getSchema`, `getNetworkTimeout`,
  `DataSource.getParentLogger`) throw `AbstractMethodError`, as they did before the upgrade. A library of the
  new line that calls one of them fails at run time, which no build shows.
- The library advisory about the old pool is written at analysis: for a project whose only pool bean moved to
  `spring.datasource.*` it still asks to rename the class in XML, where nothing names it any more.
- The datasource moves to `spring.datasource.*` only in the plain arrangement of 6.3; a project DAO class that
  takes the datasource keeps it in the XML.
- The module rows of the record carry `boot_style`, `changed` and `edited`. A row is "edited" when an edit
  changes bytes in that module, and "changed" also when a pom of its parent chain inside the tree is edited or
  when its framework version is raised by the run, wherever the version text lives (a property of the root pom,
  a managed version). A module that is changed and not edited is worded as such (its files are untouched, its
  parent pom's changes apply).
- An EAR module is not converted: it packages the WAR, which is now a Spring Boot application on Jakarta
  Servlet 6, and its `application.xml` keeps its version. Its `NOT_WEB` item (`ear-packaging`) asks the owners to
  check the deployment server; no application server was tried.
- A web module is found only where its own folder holds `web.xml` under one of `files.webapp_roots`. A project
  whose web content is brought into the module at build time (an antrun copy from another top folder), or whose
  `web.xml` exists in two modules, is not handled: in the first case only versions are raised, in the second both
  modules are made applications. The vendor's guides describe one standard project and say nothing about such
  layouts; rules for them need the facts of real projects.
- A class that comes from a jar which is not the framework's and whose simple name starts with the framework's
  name is taken for a framework class (a project that keeps its own classes only as a jar inside the tree is the
  same case): the tree's own classes are known from its files, a jar's are not looked at.
- When the walk over a very large tree stops at its entry budget, the guard's list holds the files seen until
  then (the journal says that the list is partial).
- The Korean and English sentence of `shape-may-open` names the framework's keys as the shipped rules spell them;
  a company overlay that renames them is not visible to the report.
- **The fix loop's guard is a net for mistakes, not a wall.** It checks what section 11 lists. An attempt that
  undoes the upgrade another way passes and its script is stored: beans wrapped into a profile that is never
  active, a bean's class changed, `abstract="true"` added, keys removed from `application.properties`, the
  registrations class emptied, the application class's annotation replaced. The prompt forbids these; nothing
  enforces it.
- A comment above a removed bean stays in the file.
- Rule P2g edits the project's own declarations only. A library that itself depends on the framework under the
  old group id (a team library built against the team's upload) still brings the old jar, and the artifact then
  holds both: nothing detects or reports that. The list of library changes shows a moved declaration as one
  added and one removed dependency. The conversion and the reduced ways do not read `upgrade.group_id` (neither looks up a
  framework release).
- Rule P2h compares class names with their packages: a jar whose packages were renamed between generations does not
  match and stays. A declaration without a version that only a pom outside the project manages does not start the
  rule. One official artifact is declared per old jar, even when its classes are in several. A project in which the
  framework is not detected never reaches the rule. A version property only the replaced declaration used stays.
- A `<classifier>` inside plugin configuration (an `artifactItem` of the dependency plugin) is not looked at by rule
  P2c. The rule has not run against a real repository manager: how a server answers HEAD and a first-byte GET for
  a jar is tested with a stand-in status function only.
- A dependency without a version whose chain pins the plain `groupId:artifactId` above the target: when its
  classifier is removed, the entry P2 wrote for it goes too and the dependency follows that pin, while the
  repositories were asked about the target version.

## 13. Acceptance scenarios

| id | given | then |
|---|---|---|
| U1 | classic war: mvc + json dispatchers, default core beans, one dbcp datasource with placeholders, a DAO and a transaction bean | no `web.xml`, no dispatcher files, the context XML holds the DAO, the transaction bean and an alias; the properties file has the datasource, both URL patterns and the view prefix; builds; the context starts with the stand-in |
| U2 | only an mvc dispatcher | `{fw}.web.json.enabled=false` |
| U3 | a datasource with a literal password | the bean is unchanged apart from section 7, no `spring.datasource.*`, item `DATASOURCE_KEPT`; the password appears in no file the upgrade wrote, no report, no journal |
| U4 | a core bean with an extra property | kept, item `CORE_BEAN_KEPT`; the context starts |
| U5 | a dispatcher file with an interceptor and a second controller | carried and imported, item lists the ids |
| U6 | a custom filter and a listener in `web.xml` | `WebXmlRegistrations` registers both in the same order |
| U7 | a module without `web.xml` | version and XML fixes only, item `NOT_WEB` |
| U8 | a family artifact without a release at the target version | version kept, item `REMOVED_MODULE` |
| U9 | no release of the core artifact, or below `upgrade.min_version`; `upgrade.min_version` empty and the way chosen | the run stops before the tree is touched |
| U16 | a reactor: a jar module and a war module with a project filter and listener | the forked recipe run succeeds, the run builds, the war starts (fixture `fw-upgrade-reactor`) |
| U17 | a datasource behind a proxy bean; a JNDI datasource; a child of a core bean; a lenient configurer; a controller named in element text | each stays where it is, an item names it, the application starts |
| U18 | `web.xml` with a profile context-param, cookie settings, a secret init-param, a prefix-mapped dispatcher | the profile is active, the cookie keeps its name, the secret is read from a property, the addresses stay |
| U19 | a carried handler mapping without an order | it answers after the upgrade |
| U20 | a version pinned above the Boot BOM in the uploaded pom; a higher version the recipes wrote | the first stays, the second goes to the BOM |
| U21 | a context location with a `classpath*:` pattern that matches a file in the war module and one in a jar module | imported as written; the bean defined only in the jar module exists in the started application; the datasource stays (`context-not-complete`) |
| U22 | two context files that import the same third file | the application starts (it would not with overriding forbidden) |
| U23 | a carried dispatcher file with `<mvc:annotation-driven/>` and a plain interceptor | the element is removed, the interceptor runs on that dispatcher's addresses and on no other |
| U24 | the recipes did not run; a dry run; a framework found only through a parent outside the project | the step is skipped with its own reason; nothing is changed |
| U25 | an init-param named like a secret | read from `web.init.<bean>.<param>`; the value is in no file the upgrade wrote |
| U26 | a carried handler mapping with the key `/**`, or a default handler | no order is set, static files and unknown addresses answer as before, the item says `order-not-set` |
| U27 | a carried file with its own JSP view resolver, a placeholder configurer, a bean of a class the root also defines, a component-scan beside a declared mapping | each is named in the item with its reason |
| U28 | a filter mapped by servlet name to a dispatcher | it runs on that dispatcher's addresses and on no other |
| U29 | the project's ignore rules hide the path of a file the upgrade creates; of an existing file it would change | the created file is in the upgrade commit and survives a rolled-back fix attempt; the second case stops before anything is written |
| U30 | a fix attempt that strips `@ImportResource` from the generated class | rolled back, not stored |
| U31 | an applied upgrade of a project that already had its Spring Boot application class, or of a plain jar | the reports and the page do not say that `web.xml` was converted or that the project became a Spring Boot application |
| U32 | a pom that imports `spring-framework-bom` of an older line | the import is removed; one Spring Framework version in the war; the application starts |
| U33 | a filter mapped by servlet name to the dispatcher on `/`; a filter with a `REQUEST` and a `FORWARD` mapping; a servlet-name filter declared before a url-pattern filter | the first runs on the dispatcher's requests again, the second keeps its `REQUEST` mapping, the third runs after the url-pattern filter, as in the classic container |
| U34 | `index.jsp` in the webapp root and `sub/index.html` | both are named as welcome files Spring Boot does not open |
| U35 | a project class annotated `@Controller` in any module, registered by a scan, a `@ComponentScan` class or a `<bean>` | the item `annotated-controllers`; without such a class no item |
| U36 | a fix attempt that comments out `@ImportResource`, deletes a file the imported context imports, or removes a bean definition from it | rolled back, the script retired |
| U37 | the step finds nothing to change after the recipes of the upgrade plan ran | the hand-over line names the recipes that ran; the run continues with `framework.fix_loop` |
| U38 | a pool bean of the old class, alone, with children, read by `getMaxActive` or `#{pool.maxActive}`, set by a `PropertyOverrideConfigurer`, in a root file, a carried file or another module | never renamed; the application starts with the old class; a module whose pom does not declare the old pool library gets it |
| U44 | a `MappingJackson2JsonView` bean; a Jackson 1 view without properties; one that sets `prettyPrint` | the first is untouched; the second is renamed and named; the third keeps its class and is named |
| U48 | a project class named `PropertyPlaceholderConfigurer` that decodes values | kept as it is, named; the decoded value reaches the beans |
| U49 | a core bean or the datasource used as `parent` in another module's file; a `PropertyOverrideConfigurer` in the tree | the bean stays in the XML; the application starts |
| U51 | a project class whose simple name starts with the framework's name takes the datasource through a setter typed to the old pool class; a project class named like a core bean's class; a project filter in `web.xml` named like one of the framework's (it is registered, no framework property is written) | the datasource and the bean stay in the XML; the application starts |
| U52 | a module whose framework version rises through the root's version property and that has no edit of its own; a module already on the target | the first row says the version was raised, the second "not changed" |
| U50 | any classic war | the standing item `single-dispatcher`; with a dispatcher on `/` also `root-files-open`; with a `@Controller` class in any module also `annotated-controllers` |
| U45 | a carried dispatcher file that reads `#{dataSource.url}` | the datasource stays in the XML |
| U39 | a kept legacy placeholder configurer whose file sets a key the environment also has | the file's value still wins |
| U40 | a pom that imports `spring-boot-dependencies` of an old line | removed; the war is managed by the target's Spring Boot |
| U41 | an upgraded project uploaded again; a Boot-style module on the Boot line raised to a newer version | nothing is switched off, no item; the framework's pages still answer |
| U46 | a reactor with a Boot-style module on a version below the Boot line beside a module on it; a Boot-style module with only an `application.yml` | the properties are untouched; the module below the line gets `shape-may-open`; the report's "from" is the lower version and the module table shows both |
| U47 | an application class with `@EnableAutoConfiguration` and no `@SpringBootApplication`; a project module in the framework's group; a child pom that overrides the version property of its parent's management entry | Boot style; not a family artifact; the child's version is read and raised |
| U42 | a fix attempt that empties a file the application class imports through a pattern, or one in another module | rolled back, the script retired |
| U10 | not a framework project, mode `upgrade` | untouched, ordinary run |
| U11 | already Boot style on the target version | untouched, continues as `reduced` |
| U12 | a write fails half way | the tree equals the snapshot, ignored files included |
| U13 | service XML without a namespace, `upgrade.xmlns_base` set | root element gets the namespace; nothing else in the file changes |
| U14 | a dbcp (not dbcp2) datasource that stays | its class and properties are untouched; the old pool library is on the classpath |
| U15 | hostile XML (entities, huge file, symlink, FIFO) | refused or skipped within a time budget, the run goes on |
| U53 | two transaction managers and a `<tx:annotation-driven>` that names one (none, or the other, `primary`); the named one `primary`; one manager; two and no declaration; two with no datasource bean | the exclusion line and `declaration-kept`, and a `@Transactional` call begins on the named manager in the started application (without the line it fails, or runs on the other one); nothing written; nothing written; the item `no-declaration` only and the application starts; one `spring.autoconfigure.exclude` key holding both lists (fixture `fw-upgrade-txmanagers`, `tests/fwupgrade/test_pipeline_boot_tx.py`) |
| U54 | a family dependency with a `<classifier>` whose target version is published only without it: an explicit version, a version property, a management entry with a version-less dependency in a module, a version-less dependency under a parent outside the tree, and under the framework's own parent | the `<classifier>` is removed and named; Maven resolves the tree after the removal and names the classifier jar as missing without it |
| U55 | the same dependency when the classifier jar exists at the target; when a repository does not answer or there is no lookup; when neither jar exists; a tree without a family classifier | kept without an item; kept and named with the file the build will ask for; kept and named; no lookup is made and the plan is byte-identical |
| U56 | `upgrade.group_id` set and the core declared under another group id whose newest release is below `upgrade.min_version`: an explicit version, a version property, a management entry with version-less dependencies, a tree mixing group ids (either way round), a group id property, a classifier element, an exclusion of the old coordinates, the same artifact declared under both group ids | the target is the newest release under the configured group id; the declarations get that group id with the version; the exclusion is unchanged; a covered duplicate is deleted, an uncovered one is kept and named; Maven resolves the tree; group `GROUP_CHANGED` in both reports |
| U58 | a family dependency whose `<classifier>` is listed in `upgrade.drop_classifiers`, while the repository would answer that the classifier jar exists, would not answer, or is never asked; an unlisted classifier; a non-family dependency with a listed classifier | removed without a repository request and named as removed by the setting; decided by the repositories as before; untouched |
| U59 | a project without a root pom whose web module compiles and copies `../../DEV` (fixture `fw-upgrade-outside-sources`); the same with `normalize.framework: false`; the same when the proof fails | the files are moved into the module first, the recipes and the upgrade run on that tree, `layout-normalized`, exit 0; as before (`hollow-reactor`, exit 2); everything back and as before, the reason in the report |
| U60 | the same project when the upload does not compile here because a source uses a class of a bundled jar no pom declares (all sources, or only some); the same with `normalize.uncompiled: false`; the same built without an as-is JDK when the unpinned war plugin removed the jars an Ant copy had put into `WEB-INF/lib` | the sources are moved by the compiler's source folder, the classes are not compared, the build after the upgrade meets the missing package, the bundled jar is wired without an LLM call, exit 0, and the report says the upload did not compile here; refused with the first error as before (`hollow-reactor`, exit 2); refused with the reason that the as-is artifact is not the one the project's own build makes, nothing moved |
| U57 | the same project with `upgrade.group_id` empty; `upgrade.group_id` equal to the declared group id; a project without a family under another group id | the run stops before the first edit and the sentence names the declared coordinates and the setting; byte-identical to a run without the setting |
| U61 | a project that bundles jar files under `WEB-INF/lib` (fixture `fw-upgrade-bundled-libs`): a library the pom declares `provided` with an older file, an undeclared library the repository has, a made-up jar, a servlet API copy; the same with `layout.remove_bundled_jars: false`; the same when the rebuild fails without the files | the two files whose library the build takes from the repository are removed after the final build and the `provided` scope goes, the WAR holds each library once in `WEB-INF/lib`, the other two files stay, flag `bundled-jars-removed`, exit 0; no file is touched; every file is back, flag `bundled-jars-unconfirmed`, the run ends as without the step |

## 14. Modules and state

| module | does | sections |
|---|---|---|
| `sbmig/fwupgrade/model.py`, `rules.py` | the records every module exchanges; the rules loader (`knowledge/fwupgrade/rules.yml`) | 1 |
| `modules.py` | walks the tree, finds modules and family dependencies, `upgradable_summary` | 3 |
| `pomplan.py` | `plan_poms`: P2 to P6 | 4 |
| `contextxml.py`, `datasource.py` | reads Spring XML with byte offsets, `plan_context`: core beans, placeholder configurer, datasource | 6 |
| `transactions.py` | `survey` / `decide`: transaction managers and declarations of the seen files, the exclusion and item `TX_MANAGERS` | 6.4 |
| `dispatcher.py` | `read_dispatcher`: the shapes of a dispatcher file | 5.1 |
| `xmlfix.py`, `xmlns.py` | the fixes in kept XML and logback files; the framework's namespaces | 7, 8 |
| `webplan.py` | `plan_web`: `web.xml` to properties, registrations, carried files | 5 |
| `skeleton.py` | application class, registrations class, `application.properties` | 9 |
| `pipeline.py` | `upgrade_project` (all of the above, no writes), `check_result` (the border check) | 3 to 10 |
| `sbmig/loop/upgrade.py` | facts from the repository and the Boot BOM, `apply_edits` with the put-back, the report record | 11 |

The intake decision is `Orchestrator._intake_upgrade`, the step `Orchestrator._step_framework_upgrade`; the plan of an upgraded run is in `sbmig/plan/planner.py`
(`upgraded_profile`). The stand-in for the framework's Boot line and the helper that builds and starts an upgraded
project are `fixtures/libs/example-fw/*/v2.0.0` and `tests/fwupgrade/standin.py`; the end-to-end fixtures are
`fixtures/projects/fw-upgrade-basic` (U1), `fixtures/projects/fw-upgrade-reactor` (U16, U21 to U23) and
`fixtures/projects/fw-upgrade-txmanagers` (U53).
