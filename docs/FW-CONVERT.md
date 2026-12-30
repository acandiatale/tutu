# Framework conversion — rules and module contract (`sbmig/fwconvert/`)

Turns a project written on the in-house framework into a generated Spring Boot project: a parent pom and four modules
(boot / domain / service / store). The framework is gone from the result. This is the second of the two ways a
framework project is handled; the first (the framework stays, JDK 21 and jakarta only) is `agent-doc/13`.

**State of the code.** `sbmig/fwconvert/` holds the converters and `pipeline.convert_project`, which runs them in
order and writes the generated project. A run uses it in mode `convert` (`docs/INTERFACES.md` "v2.1z-cm"): intake
replaces the uploaded tree by the generated project, and the run goes on as an ordinary migration of a multi-module
Spring Boot project. Which trees are converted is section 2.7. What is still missing is in section 9.

**Where the rules come from.** The company's guide to an earlier in-house tool that does this conversion (Java 17,
Spring Boot 3.5.13). The guide is the specification; that tool's source is not available here. Rules marked
*sbmig* are choices made here where the guide is silent or records a defect of the earlier tool.

## 1. Names that never appear in this repository

The framework's name is a company name. Every rule that needs it uses a token:

| token | value | example with the stand-in name |
|---|---|---|
| `{Fw}` | `framework.name`, else the name made from the artifact (`FrameworkConfig.display_name`) | `Example` |
| `{fw}` | the same, lower case | `example` |

So `@{Fw}Service` is the framework's service annotation and `*.{fw}_sql` its SQL file. The vocabulary lives in
`knowledge/fwconvert/rules.yml`; `sbmig.fwconvert.rules.load_rules(name, overlay)` expands the tokens. Company values
that are not derived from the name come in through the overlay (`ConvertConfig.overlay()`: the `convert` section of
the config). **A company has to set none of them**: the package and the project name come from the uploaded project's
root pom or, without one, its top pom (3.2), and a project's own activity classes are handled from evidence inside the project (2.2). The overlay keys
stay as refinements. Tests and fixtures use `Example`, `com.example`.

## 2. Input

### 2.1 File kinds

| kind | recognised by | what happens |
|---|---|---|
| `java` | `*.java` | classified (2.4); DAO / service / controller code is regenerated from the service XML and the mappers, not converted; with `convert.carry_own` every other class under the carry's source folders is carried as it is or named (3.8) |
| `jsp` | `*.jsp` | copied unchanged |
| `static` | `.css .js .png .jpg .jpeg .gif .ico .svg .bmp .webp .woff .woff2 .ttf .otf .eot .map` | copied; a non-JSP file inside `WEB-INF` is refused and listed |
| `sql` | `*.{fw}_sql` (root element `queryMap`) | converted into a MyBatis mapper (4.1) |
| `mapper` | path contains `mybatis`, extension `.xml` or `.mapper`, text has `<mapper namespace=` | copied, file name ends `.xml` |
| `service_xml` | `*-service.xml` | decomposed (2.2) |
| `db_config` | `applicationContext.xml`, `*-context.xml`, an xml whose name contains `datasource`, `*.properties` | read by the datasource step (2.6) |
| `ignored` | `web.xml` | not needed by Spring Boot |

### 2.2 Service XML

The activity dialect is the one converted:

```xml
<service name="order-service">
  <activity name="getList" class="...{Fw}MyBatisSearch">
    <property name="sql-key" value="order.select"/>
    <property name="result-key" value="rows"/>
    <transition name="..." value="..."/>
  </activity>
  <activity name="router" class="...{Fw}DefaultRouter">
    <transition name="find" value="getList"/>   <!-- transition name = URL part, value = activity name -->
  </activity>
</service>
```

The bean dialect (`<service id=… class=…>` with `<property ref=…>`, `<transaction>`, `<security>`) is not converted.
*sbmig*: such a file is reported as a hand-over item `[BEAN_DIALECT]`, never skipped in silence.

Activity kind, by class-name suffix, case ignored:

| suffix | kind | returns | meaning |
|---|---|---|---|
| `{Fw}MyBatisSearch`, `{Fw}JdbcSearch` | `search` | list | select |
| `{Fw}MyBatisUpdate`, `{Fw}JdbcUpdate` | `update` | int | mutate |
| classes a company lists (overlay `activities.kinds`; none by default) | `upsert` / `delete` / `sortsearch` / `pagesearch` | int / int / list / list | mutate / mutate / select / select |
| class name contains `router` | `router` | no method | defines the transitions |
| company classes (overlay `activities.user_suffixes`) | `user` | no method | session handling |
| anything else | `other` | int when the `sql-key` contains `insert` / `update` / `delete` / `upsert` / `save`, else list | user code |

"list" is `List<Map<String,Object>>`.

*sbmig*, the user's point: every project has its own activity classes, so a table of class names cannot cover them
(the four non-framework classes of the guide's table were its sample project's own). A class that is not in the
table is judged from the project: (1) what it extends: its `extends` chain is followed through the project's
sources, at most five levels, and the first ancestor the table knows gives the kind; (2) its return type and call
come from the SQL statement its `sql-key` reaches (select → list, insert / update / delete → int); (3) the source
steps of 2.3. Such a class becomes a plain statement call, and each one gets ONE hand-over item `[CUSTOM_ACTIVITY]`
(its own parameter handling, loops and validation were not carried over). The special bodies of `upsert`, `delete`,
`sortsearch`, `pagesearch` are generated only for a class a company lists.

### 2.3 Whether an activity uses the database (first match wins)

| step | condition | `db_backed` | `confidence` | `pass_hit` |
|---|---|---|---|---|
| 0 | class name contains `router` | no | `not_db` | `router` |
| 0 | a `user` activity | no | `not_db` | `user` |
| 0 | class name contains a word of overlay `activities.external_calls.<tag>` | no | `external_call` | the tag |
| 1a | a built-in DB activity of the framework (class simple name starts with `{Fw}`, kind `search` / `update`) | yes | `certain` | `1a` |
| 1b | a DB activity whose class simple name starts with a prefix of overlay `activities.extra_db_prefixes` | yes | `certain` | `1b` |
| 1c | any other class with a `sql-key` | yes | `strong` | `1c` |
| 2a | the class's Java source calls `dao.X("ns.id", …)` | yes | `strong` | `2a` |
| 2b | the source only shows a DB API | yes, no statement id | `strong` | `2b` |
| — | source found, no trace of a database | no | `not_db` | `java_only` |
| 3 | source not found | no | `ambiguous` | `3` |

- Step 0 compares the lower-cased fully qualified class name by substring, so a name that merely contains the word
  matches (known weakness of the rule, kept).
- 2a: methods `find`, `findOne`, `findList`, `findOneItem`, `select*`, `update`, `insert`, `delete`, `execute`,
  `count`, `batchUpdate`, `exec*` called with a string literal `"ns.id"` as first argument; only an id with a `.`.
- 2b markers: `SqlSession`, `{Fw}Dao`, `{Fw}MyBatis`, `JdbcTemplate`, `NamedParameterJdbcTemplate`,
  `PreparedStatement`, `getDao(`, `executeQuery`, `executeUpdate`, `@Mapper`.
- Two or more different mapper references in one class: `db_backed` no, `ambiguous`, `pass_hit` `3`.
- Hand-over items are written for the external-call tags, `2b` and `3`. *sbmig*: also for `java_only` (the earlier
  tool left a stub and said nothing, so business code vanished without a trace).

### 2.4 Java components

Kind, first match from the top:

| # | kind | regular expressions over the source text |
|---|---|---|
| 1 | `batch` | `{Fw}ChunkProcessor`, `{Fw}BatchContext`, overlay `components.batch_markers`, `package .+\.batch` |
| 2 | `controller` | `{Fw}Controller`, `{Fw}Action`, `package .+\.controller` |
| 3 | `service` | `{Fw}Service`, `{Fw}Transaction`, `package .+\.service`, `class \w+ServiceImpl` |
| 4 | `dao` | `{Fw}Repository`, `{Fw}BaseDao`, `{Fw}MyBatisDao`, `{Fw}QueryExecutor`, `package .+\.dao`, `extends.*Dao`, `class \w+Dao\b` |
| 5 | `domain` | `package .+\.(domain\|model\|vo\|dto)` |
| — | `unknown` | none of the above |

Risk score, summed and capped at 1.0: `{Fw}ChunkProcessor` 0.25, `{Fw}FileWriter` 0.15, `{Fw}BatchContext` 0.15,
`Class.forName` 0.2, `Method.invoke` 0.2, `Thread.` 0.15, `synchronized` 0.1, `.getInstance()` 0.1, plus overlay
`components.risk` (the earlier tool gave its legacy job runner class 0.4). A score of `components.risk_threshold`
(0.7) or more is a hand-over item `risk_score>=0.7`.

Order: `domain → dao → service → controller → batch → unknown`; inside one kind a topological order by imports
(Kahn; what is left of a cycle is appended as it stands).

### 2.5 Front end

Ajax calls the transformer knows (`t` is a JavaScript expression, usually a variable):

| pattern | source | result |
|---|---|---|
| A | `"…commonAjax.json?ServiceName=X-service&"+t+"=1&rest"` | `"/api/X/"+t+"?rest"` |
| B | `…?ServiceName="+sn+"-service&"+t+"=1…` | `"/api/"+sn+"/"+t+"?…"` |
| C | `…commonAjax.json?"+t+"=1…` (the service name comes from a form field) | `"/api/{inferred}/"+t+"?…"` |
| D | `…commonAjax.json?isPage=1&"+t+"=1"` | `"/api/{inferred}/"+t+"?isPage=1"` |
| E, F | A and B with single quotes | as A and B |

- The service of C / D is inferred, in this order: `doc.ServiceName.value="x-service"` in the file, then
  `var serviceName="x"`, then the JS file's own name (not for files named `common*`).
- When the endpoint name is still in the file afterwards, or the inference fails: the file keeps its original text
  and a hand-over item `js_ajax::{file}` `[AJAX_UNMATCHED]` is written.
- A result never ends in a dangling `?`. *sbmig*: when the query's tail is empty and the expression goes on with
  something that is not a string literal (`… + "=1" + qs`), a `"?"` is put in between (`"/api/x/" + t + "?" + qs`);
  the earlier tool appended the variable straight to the path.
- *sbmig*: the same rewrite runs on inline scripts of the copied JSPs, with the same all-or-nothing rule per file.
  A JSP that still called the old endpoint would reach no controller.

Page routes and REST calls (`FrontendApiMap`):

- A `.mvc` URL gives a page route: lower-case kebab (a name without a lower-case letter is only lower-cased);
  `error` is left out. *sbmig*: every occurrence counts (`href`, a form's `action`, `location.href`, `window.open`
  … in JSPs and JS files), not only `href`, and `page_urls` keeps each route's URLs as they are written, because
  the JSPs are copied unchanged and their links must still reach a controller. An absolute URL is kept as a full
  path; a relative one (`x.mvc`, `../AB1C20/x.mvc`) as written, resolved against `mvc_url_prefix` by the generator.
  URLs inside comments (JS, JSP, HTML) are not read.
- `mvc_url_prefix` = the most frequent prefix of all absolute `.mvc` URLs in JSPs and in JS files up to 512 KB (for
  example `/AB1/AB1C10`).
- REST calls in JS: `api.get/post/put/del(...)`, `fetch(...)`, `$.ajax({url, type})`. A dynamic path
  `'/api/x/'+id` is normalised to `/api/x/{id}`. In a JSP the script blocks and the event-handler attributes
  (`onclick="api.post(…)"`) are read too: a call that is not seen costs its endpoint (3.4, the exposure rule).

### 2.6 SQL file and datasource

```xml
<queryMap desc="..." xmlns="...">
  <query id="selectUserById" isNamed="false"><![CDATA[ SELECT USER_ID FROM TB_USER WHERE USER_ID = ? ]]></query>
</queryMap>
```

Parameters are positional `?`, or `:name` with `isNamed="true"`. The namespace URI is not checked (it carries a
company host name). *sbmig*: in a query with `isNamed="true"` only `:name` is a parameter and a `?` stays (it is
never numbered); in every other query both are replaced, as section 3.5 says. A named query that keeps a bare
`?` gets an error note: the database driver will read it as a parameter marker.

Datasource (next increment): a `<bean class="…DataSource">` with `url|jdbcUrl`, `driverClassName|driverClass|driver`,
`username|user`, `password`, any namespace; `${placeholder}` resolved from the project's `*.properties`, at most five
rounds; vendors `oracle`, `mysql`, `mariadb`, `postgresql`, `sqlserver`, `tibero`, `h2`. A JNDI lookup
(`jee:jndi-lookup`), no datasource or an unknown vendor changes nothing and gives `configured=false`.

### 2.7 Which trees are converted

*sbmig*. Contracts: docs/INTERFACES.md "v2.1z-cm" (the mode) and "v2.1z-dq" (trees without framework files). The
conversion runs at intake, before the first Maven call and before intake would generate a root pom, in mode
`convert` only. Mode `convert` is **chosen** for a run when the run was given it (the page's pick,
`sbmig run --framework-mode convert`); a run that has it only as the server's default (`framework.mode`) is not.

**Framework files.** `pipeline.convertible_summary` reads the tree by content before anything is touched: a SQL file
of the framework (first element `queryMap` with a `query` after it) or a service XML (`service` with an `activity`
after it) makes the tree convertible; a Spring file named like a service XML does not. It also counts the files that
are named like framework files (`candidates`).

**Folders that are not read.** A folder that holds a copy of a module (an IDE output folder with the module's own pom
and old sources) is not a module for the conversion: the folders the shared intake leaves out of a run
(`find_stray_pom_copies`, then `guard_stray_copies`) are found before anything is read and passed as
`ConvertOptions.ignored_dirs`. Every walk of the conversion goes through `inventory.tree_walk`, which does not enter
them; the check above, the list of bundled jars, the reading of the source `web.xml` and the LLM step of 3.9 leave out
the same folders. Each one is one `skipped` line. Contract: docs/INTERFACES.md "v2.1z-fy".

**A tree with framework files** is converted. **A tree without them** depends on `convert.force`:

| `convert.force` | chosen run | run with the server's default |
|---|---|---|
| `chosen` (default) | converted | left as uploaded |
| `always` | converted | converted |
| `never` | left as uploaded | left as uploaded |

Any other value is refused when the configuration is read. Such a conversion is **forced**, and it needs the carry:
with `convert.carry_own: false` the result would hold the pages only and the project's code would be gone, so the
tree is left as uploaded (reason `carry off`). A forced tree that holds no Java source and no JSP or static file
either is left as uploaded too (`nothing to carry`); a dry run decides this the same way, read-only
(`pipeline.nothing_to_carry`), and never reports a forced conversion the real run would skip. A tree left as uploaded
goes on like a `reduced` run (JDK 21 and Jakarta only).

**What a forced result holds** (`ConvertResult.forced`: converted, and no activity service and no converted SQL
statement): the skeleton and the four modules, the pages and static files, the MyBatis mappers the project already
had, and everything the carry brings (3.8); no generated service, mapper or REST address. The port step (3.9) runs as
for any conversion. Flag `convert-forced` (not an attention code), `ConversionInfo.forced`, journal
`framework_converted` with `forced: true`, and the hand-over line right after the conversion's first line says that
nothing was generated from service definitions. When files named like framework files could not be read as one, the
hand-over also names how many. The forced head of both reports names the screen files and the ajax rewrite only when the
counts show them, and says how many of the project's own controllers were carried but are not registered, so that
their addresses do not answer in the result; the Korean 「확인해 주세요」 gives those controllers an item of their own.
The placements of 3.6 and 3.8 (an inferred source folder, a file taken by
its path, a static file outside every web root) are listed under "Files placed without a declared location" /
「둘 곳을 짐작해 정한 파일」.

**A chosen run left as uploaded** is told first in the hand-over (「사내 규정으로 전환을 선택했지만 전환하지
않았습니다.」 with the reason), and the journal event `framework_convert_skipped` carries `chosen` and `reason`
(`nothing to convert`, `nothing readable`: both only with `convert.force: never`; `carry off`; `nothing to carry`;
`dry_run`). A run that was not chosen keeps its line at the end of the hand-over. Nothing here changes a verdict,
an exit code or `SBMIG-RESULT`.

## 3. Output

### 3.1 Layout

```
<root>/
├─ pom.xml                (parent, packaging pom)
├─ {p}-boot/     (war)   application class, config/, interceptor/, application.yml,
│                         resources/mybatis/mapper/, webapp/WEB-INF/static/{p}/
├─ {p}-domain/   (jar)   domain/{entity, logic, proxy, spec, store, util}     no Spring dependency
├─ {p}-service/  (jar)   logic/(*SpringLogic), rest/(*Controller, *PageController)
└─ {p}-store/    (jar)   store/(*MybatisStore)
```

Dependencies: `boot → service, store, domain`; `service → domain`; `store → domain`; `domain` → the Jakarta annotation
API only. *sbmig*: what is carried from the source (3.8) goes into `{p}-boot` only, the module that depends on every
other one and already has Spring MVC, the servlet API, JDBC and transactions: the project's own classes at
`src/main/java/<their own package>/`, the carried bean definition and properties files under `src/main/resources/`,
the carried libraries at the end of its pom. Never in the result: a `javax.*` EE import, a class of the framework, a
changed public signature of code that was carried over. JSP / JS / CSS / images are copied, never given to an LLM.

### 3.2 Names

| what | rule |
|---|---|
| project name `{p}` | *sbmig*, the user's rule: the artifactId of the project's pom (below) in camelCase (`shop-app` → `shopApp`). Only a project whose root pom and top pom give no names falls back to the guide's rule: the name without extension; one prefix of `naming.name_prefixes` and one suffix of `naming.name_suffixes` removed; kebab → camelCase; `Project` appended |
| domain | not used when the names come from a pom. Fallback: one of `naming.domains`, else `naming.default_domain` |
| package `{pkg}` | the groupId of the project's pom (its parent's when it has none; `${…}` filled from its own properties) + `.{p}`. Fallback: `{naming.package_root}.{domain}.{p}` (`convert.package_root`; empty = the run stops, `aborted:convert-unavailable`) |
| interfaces | `{X}Service` in `{pkg}.domain.spec`, `{X}Store` in `{pkg}.domain.store` |
| implementations | `{X}Logic` (plain class, `{pkg}.domain.logic`), `{X}SpringLogic` (`{pkg}.logic`, service module), `{X}MybatisStore` (`{pkg}.store`, store module) |
| controllers | `{X}Controller` (REST), `{X}PageController` (`.mvc`), both in `{pkg}.rest` |
| `{X}` | the service name without `-service`, split at `-` and `_`, each part's first letter upper-cased, the rest kept (`ab1234` → `Ab1234`, `itemLOV` → `ItemLOV`) |
| mapper namespace | `{pkg}.store.{X}Store` (not the interface's real name `{pkg}.domain.store.{X}Store`; calls go by string, so it works; open decision D12) |
| mapper file | `{kebab}-mapper.xml` |
| statement id | with a `.` in it only the last part is used; the original id stays as a comment |
| router URL | `/api/{service name without -service, as written}/{transition}` |

**The project's pom** (`sbmig.loop.convert.read_names`, docs/INTERFACES.md "v2.1z-dq", part 2): `<upload root>/pom.xml`
when it is a regular file (the root pom). Otherwise the project's top pom: the poms no other pom lists as a module (in a tree without a root pom a `<module>` inside a profile is a listing too),
stray IDE copies left out, ordered by depth then path (`sbmig.analyze.aggregator.top_poms`); one top pom is that one,
several give the one that aggregates other poms when exactly one of them does (the rule intake's generated root pom
follows). When that gives none, a top pom whose folder holds nothing but the pom is left out if that decides it
(docs/INTERFACES.md "v2.1z-ef"): the file stays as uploaded, is not in the generated project, and is named by a
hand-over line, the flag `pom-only-left-out` and `ConversionInfo.pom_only`. The company layout (`APP` / `DB` / `DEV` / `STATIC`, no root pom) takes its names from `APP/pom.xml`. The
groupId must be usable as a package and the artifactId as a project name; otherwise the sentence of the problem names
the pom (`the top pom APP/pom.xml has no groupId`, …) and the fallback of the table applies. Where the names came from
is the journal's `names_from` (`root pom`, `top pom <path>` or `top poms <paths>`) and, for a top pom, one sentence of
both reports. Several top poms of which not exactly one aggregates others, without `convert.package_root`: the names
come from the plan of the root pom intake would generate for the tree (`plan_aggregator`: its group id and its project
name; read only, nothing is written), and the source is `top poms <paths>`. A tree that plan refuses is refused. The
generated project has a root pom of its own, so intake generates none afterwards (no `aggregator-generated` for a
converted run).

### 3.3 Methods of a resource

A resource is one `{X}`: a service, a mapper, or both under the same name.

- Every method has the signature `(Map<String,Object> params)`.
- From a service: with a router only the activities a router transition points at become methods; without one every
  activity that is not `router` / `user`. Method name: the mapper statement's id (last part, first letter lower case)
  when the `sql-key` resolves, else the `sql-key`'s last part, else the activity name. The same name twice is one
  method when it is the same statement; *sbmig*: another statement under a taken name gets `{name}2`, `{name}3`, …
  (the earlier tool let two transitions call one statement).
- *sbmig*: a `sql-key` `a.b` is resolved against every mapper (file stem or original id prefix `a`, statement `b`),
  and the store calls the statement in the mapper where it was found. The earlier tool looked only in the mapper
  named like the service and threw `UnsupportedOperationException` otherwise.
- From a mapper: every statement that has no method yet is appended. Returns: select → list, except a name with
  `count` / `total` / `size` / `exists` → int; insert / update / delete → int. Words are whole words of the name
  (`countAll`, `getTotal`; not `selectAccountList`). Several mappers with the same `{X}` (a converted SQL file and
  a copied mapper) all give their statements to the one resource, each method calling its own mapper's namespace.
- Two resources whose `{X}` differ only in case: the later one is renamed `{X}2`, … (class names only), so that
  the files do not overwrite each other on a case-insensitive disk. Every resource also gets a `rest_base`, the
  name after `/api/` in its controller's address: a resource with a router keeps its name as written and reserves
  it (compared exactly, as Spring compares paths); every other resource gets `kebab(resource)`, unique ignoring
  case among those and different from every reserved router name (a clash is numbered `-2`, …).
- `{X}Service` has every method, `{X}Store` only the `db_backed` ones, `{X}Logic` every method (a method that is not
  `db_backed` throws `UnsupportedOperationException` under a comment `TODO[<pass_hit>]` with the reason).

`{X}Logic` bodies by kind:

| kind | body |
|---|---|
| `upsert` | `params.get("rows")` as a list; `store.x(row)` per row, the sum is returned (no list: 0) |
| `delete` | `ids` a list: `store.x({id})` per item, summed; else `store.x(params)` |
| `pagesearch` | `page` defaults to 1 and `rows` to 10, then `store.x(params)` |
| `sortsearch`, other DB methods | `store.x(params)` |

### 3.4 Generated classes

- `{X}MybatisStore`: `@Repository`, `@Autowired SqlSession`; a method calls `"{namespace}.{id}"`; without a statement
  it throws `UnsupportedOperationException`. An `int` method on `selectOne` takes a number as it is and, because
  every converted select has `resultType="java.util.Map"`, the single value of a one-entry map.
- `{X}SpringLogic`: `@Service`; every method `@Transactional` (`readOnly = true` for a select); the body delegates to
  `new {X}Logic(store)`; `log.debug` on entry.
- `{X}Controller` from a mapper: `@RestController @RequestMapping("/api/{rest_base}")` (the resource in kebab); answer
  `{ok: true, data: …}`. *sbmig* (the guide does not say how parameters arrive): GET and DELETE take the request
  parameters; a POST endpoint has a form handler (`consumes` form / multipart) and a JSON handler (`consumes` JSON,
  optional body merged over the parameters) so that a form post, a JSON post and a POST without a body each reach
  exactly one of them; a `{name}` in the path is put into the parameters.
- `{X}Controller` of a service with a router replaces the mapper one: per transition
  `@RequestMapping(value = "/{t}", method = {GET, POST})` with `@RequestParam Map<String,Object> params`; answer
  `{ok: true, rows: result, [params.ResultName]: result}`; a transition name that is a Java keyword gets a `_` suffix
  as method name.
- A service with a router of which no method reaches a statement gets a stub `{X}SpringLogic` (every method throws
  `UnsupportedOperationException`), no `{X}MybatisStore`, and a hand-over item `{service}::SpringLogic`
  `[STUB_SPRING_LOGIC]`. The result must still compile.
- `{X}PageController`: `GET|POST {mvc_url_prefix}/{kebab}.mvc` returns the view name, the path under the static
  folder without `.jsp` (for example `springmvc/ab1c000010`); no model attributes. With no page routes from the front
  end the copied JSPs are scanned: folders `common, fragment, fragments, include, tiles, layout` and routes
  `error, dashboard, main, index, home` are left out; the same file name in two folders: the shortest path wins.
  *sbmig*: a page controller serves every URL the source writes for its route (`page_urls`) besides the kebab
  form, and in the scan mode the file's own spelling; a file whose extension is not exactly `.jsp` gets none.

Which statement becomes which REST endpoint (mapper controller):

| statement | endpoint |
|---|---|
| select, id starts with `lov` | none (the list-of-values controller, open decision D13) |
| select, id `getsummary` or ending `summary` | `GET /summary` |
| select, id one of `getlist find list selectall selectlist getlistpaged` | `GET ""` |
| select, other | `GET /{kebab(id)}` |
| insert / update, id one of `upsert save insert update merge` | `POST ""` |
| insert / update, other | `POST /{kebab(id)}` |
| delete, id `delete` | `DELETE /{id}` |
| delete, other | `DELETE /{kebab(id)}` |

Ids are compared in lower case. When the front end's REST calls (2.5) match at least one endpoint of this
resource, only the endpoints it calls are exposed; when none matches, all are. A call names a resource by its first
path part after `/api` (compared in kebab form); `{…}` matches any one path part; the query string is ignored.
An endpoint removed this way stays on its method as `unexposed` and `resources.unexposed_endpoints` lists them, so
that a 404 can be traced to the rule.
*sbmig*: two statements that land on the same verb and path: the first keeps it, the next gets `/{kebab(id)}`.

Which `SqlSession` call a method makes:

| returns | condition | call |
|---|---|---|
| list | — | `selectList` |
| int | the SQL is a select and the name has `count total size exists` | `selectOne` |
| int | the SQL verb is insert / update / delete | that verb |
| int | verb unknown, name has `delete remove` | `delete` |
| int | verb unknown, name has `insert save create add` | `insert` |
| int | verb unknown, name has `update modify upsert merge` | `update` |
| int | anything else | `update` |
| map | — | `selectOne` |

The verb is the first SQL keyword of the statement's body, not the XML tag (mappers with a wrong tag exist). `MERGE`
counts as insert.

### 3.5 SQL file → mapper

- Element by the first SQL keyword: `SELECT` / `WITH` → select, `INSERT`, `UPDATE`, `DELETE` → their own, anything
  else → select.
- `:name` → `#{name}` unless the character before it is `:` or a word character (`x::int` stays); every `?` left →
  `#{param1}` … `#{paramN}`.
- One parameter or more: `parameterType="map"`; a select: `resultType="java.util.Map"`.
- An insert whose column list has no `id`: `useGeneratedKeys="true" keyProperty="id"`.
- The body always sits in `<![CDATA[ … ]]>`. A file that cannot be parsed gives an empty mapper with a comment that
  says why, and an error entry.

### 3.6 Front-end copy

- The path after a web root; a leading `WEB-INF` and a following `jsp/` are dropped
  (`WEB-INF/jsp/p/z.jsp` → `static/{p}/p/z.jsp`). The listed web roots are the folders named in
  `files.webapp_roots` (`WebContent`, `webapp`), by name. *sbmig*, a fallback: only when no listed root holds a file
  the copy would copy (`pipeline.listed_front`), every folder that holds a `WEB-INF` child (name compared without
  case; not the tree root, not under a skipped folder such as `target`, not a listed root) is a detected root for the
  whole conversion: `DEV/public_html` of the company layout. A detected root is a folder PATH
  (`files.webapp_root_paths`, only in the rules a run derives): a file is under it only when its path starts with that
  folder's path; a folder with a `WEB-INF` child inside another detected root is no root (the outermost one decides,
  and the inner folder's files keep their paths under it). One helper (`frontcopy.root_index`) answers
  for the front-end copy, the copy plan of the port step and the JSP path fix; the page controllers are built from the
  copied targets. When two files have the same target, a detected root without a backup-like path segment (the word
  list of 3.8) comes before one with, then the root with more files, then the path order; the loser is an error entry
  naming the winner. Outside every web root only the file name is kept (two files may collide; the second is an error
  entry, not an overwrite — *sbmig*): static files of a folder like `STATIC/` land at the top of the static folder,
  where no resource handler serves them.
- Target: `{p}-boot/src/main/webapp/WEB-INF/static/{p}/`. Bytes are copied unchanged; a file the ajax transformer
  rewrites keeps its encoding. A file reached through a symbolic link that leaves the source root is not copied.
- *sbmig*: after the copy, an absolute path in `<%@ include file>`, `<jsp:include page>`, `<jsp:forward page>` and
  `<c:import url>` that names a file the copy moved (`/WEB-INF/jsp/common/header.jsp`) is rewritten to where it went
  (`/WEB-INF/static/{p}/common/header.jsp`); a path whose file was not copied is a hand-over item `[JSP_PATH]`.
  Relative paths and dynamic values are left alone. The earlier tool left these pages broken.

### 3.7 Skeleton, datasource, gate, build

**What sbmig generates** (`skeleton.py`, `datasource.py`): a root pom (packaging pom, parent
`spring-boot-starter-parent` at the target Boot version, the four modules; the restructure replaces this parent by the
company parent afterwards), the module poms (domain: Jakarta annotation API only; store: domain, the MyBatis starter,
Spring context; service: domain, Spring Web MVC, Spring TX, slf4j; boot, a war: the three modules,
`spring-boot-starter-webmvc`, the JDBC starter, the MyBatis starter, embedded Jasper and JSTL without a second servlet
API jar, the vendor's JDBC driver when the datasource was found, `spring-boot-maven-plugin`), the application class,
one Web MVC configuration class (view prefix and suffix, one resource handler per top folder of the copied static
files, never serving a `.jsp` as text) and `application.yml` (`spring.servlet.encoding`, the MyBatis mapper location,
and the datasource URL / driver / user name when found). A version is written only for what the Boot parent does not
manage (the MyBatis starter: `convert.versions`, an empty value = the newest release the repository has). The password
is NEVER written into `application.yml`: it holds `${SPRING_DATASOURCE_PASSWORD:}` and a hand-over item
`[DATASOURCE_PASSWORD]` names the file it was in. When the conversion carried bean definition or properties files
(3.8), those files keep their values as written, and the item says so instead of "not carried over". The rule for
everything else of the datasource is "write only what cannot hold a secret": credentials inside the JDBC URL are
stripped (`user/pw@`, `//user:pw@host`, password parameters, for every vendor and wrapper prefix), then a wall judges
a normalised copy of the URL (percent-decoded, NFKC, case-folded) and withholds the whole URL when it still shows a
password-like word, a token / key word, an `@` other than the first one of an Oracle scheme, a `user` key with a value
that is not a plain name, whitespace, or a parameter name that was encoded (`datasource.may_carry_credentials`); a
user name is written only when it is a plain name, a driver class only when it looks like one. A withheld URL appears
nowhere. No datasource found, or the URL withheld = no datasource keys and `[DATASOURCE]`; a vendor without a driver
coordinate (`convert.jdbc_drivers`) = `[DATASOURCE_DRIVER]`. Not generated: the Gson converter, OpenAPI, the method
filter, the interceptors, the exception handler, any H2 demo configuration. The guide's gate is not ported as such:
the screen check is part of the pipeline (`FRONTEND_MISSING`), the build and the LLM check are sbmig's own build gate,
fix loop and structure review on the generated project.

**The earlier tool's rules, for reference:**

- `config/`: exception handler, method filter (allowed HTTP methods), Gson message converter, OpenAPI, persistence
  (`@EnableTransactionManagement`), Web MVC (view prefix `/WEB-INF/static/{p}/`, suffix `.jsp`; resource handlers
  `/{p}/**`, `/include/**`, `/springmvc/**`, `/css/**`, `/js/**`, `/images/**`). `interceptor/`: authentication
  (everyone passes as guest), request log. Application class: `@SpringBootApplication(scanBasePackages = …)`,
  `@EnableScheduling`, `@MapperScan("…store")`, extends `SpringBootServletInitializer`. `application.yml`: UTF-8
  forced, whitelabel page off, `mybatis.mapper-locations: classpath:mybatis/mapper/*.xml`,
  `map-underscore-to-camel-case: true`, springdoc on, DEBUG for the company package.
- Poms of the earlier tool: parent `spring-boot-starter-parent` 3.5.13, Java 17, version `1.0.0`; domain: Jakarta
  annotation API; store: domain, `spring-context`, `mybatis-spring-boot-starter` 3.0.5; service: domain,
  `spring-boot-starter-web`, `spring-boot-starter-aop`, `spring-tx`; boot (war, `finalName` `{p}`): service, store,
  starter-web, starter-jdbc, the MyBatis starter, `tomcat-embed-jasper`, `jakarta.servlet.jsp.jstl` 3.0.1, Gson
  2.10.1, `springdoc-openapi-starter-webmvc-ui` 2.8.6, H2 (runtime), `spring-boot-maven-plugin`. **sbmig writes no
  version from this list**: the target line, the parent chain and the repository decide (open decision T1).
- Datasource found (`configured=true`): the real `spring.datasource.*` and the vendor's JDBC driver, no H2. Not
  found: the earlier tool packaged an H2 demo configuration and rewrote SQL for H2 (open decision D3; the rewrite
  changes what queries mean and is not ported).
- Gate, three parts, all must pass: (1) an LLM check of the result (score ≥ 70 and no component judged `fail`; a model
  other than the converting one; input caps 6,000 characters per file, 30 files per part, 140,000 in all; order
  `store, mapper, logic, service, rest, controller, dao, domain, proxy, entity, util`; the skeleton is left out; the
  prompt carries an inventory of the result so that "not shown" is not read as "missing"), (2) the Maven build,
  (3) no source `.jsp` / `.js` / `.css` missing under `static/{p}/`. The gate is never relaxed.
- Build of the earlier tool: `mvn -q -DskipTests -f <parent pom> package`, 600 s. sbmig builds with its own runner.

### 3.8 Carried own code (`convert.carry_own`, default on)

*sbmig* (the guide carries nothing of this; the user: "the beans are the basic logic, they must be made, not only
told"). Contract: docs/INTERFACES.md "v2.1z-do". `owncarry.py` decides, `ctxcarry.py` carries the context files,
`pipeline.py` writes, `skeleton.py` wires. `carry_own: false` = the generated tree of a run before this rule existed,
byte for byte. No LLM; nothing about a carried class is rewritten here (the recipes and the fix loop come later).

**Framework types.** The framework's artifacts are the source poms' dependencies (and management entries) that
`framework.artifacts` matches, plus every artifact under the framework's official group id (`upgrade.group_id`), every
artifact with a family name under any group id (the prefix of the core artifact's name: `example-fw-core` gives
`example-fw-`; and the prefixes made from `framework.artifacts`) and every old build found as below; an artifact a pom
of the tree builds is never one. A team's group id under which the framework was published again therefore does not
make the team's other libraries framework artifacts: they are carried. With `upgrade.group_id` empty no group id is
official. The artifacts these rules accept among what the framework's own poms in the local Maven repository bring are
added, the poms' parents included (no network, at most 50, 5 levels; a version nobody names: every version the local
repository holds, at most 20). Their jars are read from the tree (a bundled `*.jar`, by file name or by its
`pom.properties`), else from the Maven local repository as a file, else through sbmig's repository client (20 MB per
jar); the packages of their `.class` entries are the framework's packages (50,000 entries and 64 MB per jar), and
`convert.framework_packages` adds prefixes. Every jar of the tree that is a framework jar by its `pom.properties` or
its name adds its packages as well, before any class is judged (the same rule names its `library:framework` row). Only
when no jar could be read and nothing is configured, the framework's name decides (a package segment equal to the
lower-case name, or a class name that starts with the name) and one `skipped` line says so; with no name either, no
class is set aside for the framework and the line says that.

**An old build of the framework** (`sbmig/fwconvert/family.py`). A dependency (not scope `test`, type jar) that none of
those rules accepts but that is named like the framework in the wide sense (`example-fw`, `example-fw_tag`) is compared
by its jar: the names of its top-level classes against those of the framework jars the project declares, each at its
declared version, read from the project (a `system` dependency's file), the local Maven repository, else sbmig's
repository client. With at least half of its classes there it is an old build: a `library:framework` row whose `ref`
is `old build of <g>:<a>`, and its packages are framework packages. Below half it is carried like any library. When a
jar that decides could not be read it is carried and one `skipped` line names it: `framework library: <g>:<a>: looks
like the framework, not confirmed (<why>); carried as it is`. At most 20 jars and 60 seconds per run, the port's later
carries included. Without such a dependency no jar is read for this.

**The framework's jar files.** The port's readers (3.9) read only jar FILES, never bytes held in memory. For each
framework artifact with a version (`<g>:<a>:<v>`) they are looked for in this order: a jar bundled in the project;
the local Maven repository (a regular file only); the repositories of the build (`sbmig.build.repo_versions`
`repository_urls()`: the settings' active-profile repositories, the project poms' repositories, Central, each
through the settings' mirrors), fetched into the run folder. This order holds for the plain jar `<a>-<v>.jar` and,
when no plain jar was read at all, for every classifier a pom of the tree declares for `g:a` (in name order, at most
eight when a fetch is possible; more give the note `<g>:<a>: <n> more declared classifiers not looked at`; with the
port off neither the bound nor the note applies), `<a>-<v>-<classifier>.jar`. A name the local repository holds in any form (a link, a folder) is never
fetched (`the local repository holds that name as a link, not used`, or as a folder, a file, a special file). A jar fetched from a repository is written to
`<run dir>/convert/fwjars/<g>/<a>-<v>[-<classifier>].jar` (never into the local Maven repository) and reused by a
later carry of the same run, only under its exact name (a name that differs only by case is `name taken`). The values
are ASCII Maven-coordinate characters only (no `..`; the group id's first segment is no Windows device name), and no write follows a link. A
repository's answer is taken only when it is a zip (`not a jar`) of at most 20 MB (the lookup's cap; over 64 MB the
fetcher says `too large`). Per run at most 120 lookup calls, 180 seconds spent inside them, 60 files written and
256 MB. Every fetch leaves one INFO line in the log:
`framework conversion: <file name> fetched from the repository for the port (<n> bytes)` or
`framework conversion: <file name> not fetched for the port (<why>)` (`no repository lookup`, `the local repository
holds that name as <form>, not used`, `name taken`, `not in the repositories` with the repository's answer or `(lookup failed: <type>)`,
`not a jar`, `too large`, `too many requests`, `out of time`, `too many files`, `too large in total`, `write failed:
<type>`, `write failed: outside the folder`; every key a cap stops gets its own line; refused values:
`<g>:<a> not fetched for the port (coordinates refused)`, or `a framework jar …` when even those two are refused). A miss is not asked again in the same run. Central
is asked directly when no mirror covers it. The lookup skips an address that its version and pom lookups already
found dead in the run, but a jar download that times out marks none: where Central does not answer, every jar
request to it waits `build.repository_timeout_seconds`, a timeout per read (a server that answers a little at a time
holds one request longer). The 180 seconds cover only the fetcher's own lookup calls, not the carry's request for
the plain jar; one request is bounded by that timeout and the 20 MB cap, not by a deadline, and once the seconds are
used up later jars are not asked (`out of time`). Only the framework's own jars are fetched: no Maven call and no other dependency of the original project.
The fetch is on whenever `convert.port` is on (and off with it); there is no setting of its own. A fetched or
local classifier jar is given to the readers only: the framework's packages above never come from a classifier
jar. A dependency whose version the tree cannot resolve is not looked up (`no version to look it up by` in
`framework.notes`), and the fetched bytes are not checked against a checksum file. The fetched files stay in the
run folder and are in no download.

**Own classes.** Candidates are the `.java` files under the carry's source folders, in this order (docs/INTERFACES.md
"v2.1z-dq", part 3):
1. the folders the poms of the tree declare: `<build><sourceDirectory>` (else `src/main/java`), the
   `compileSourceRoots` of a `maven-compiler-plugin` configuration or execution and the `<sources>` of
   `build-helper-maven-plugin:add-source` (`compileSourceRoots` also as plain text, the folders separated by commas
   or line breaks), resolved with the properties of the pom and its parents inside the tree (a
   value that leaves the tree, is absolute or keeps a `${…}` is skipped);
2. inferred folders, only when no application pom compiles a `.java` file through the folders of 1 (the application
   poms are the `war` poms, else every pom of the tree): for every `.java` file that lies under no declared test
   folder (`<testSourceDirectory>`, else `src/test/java`; any `/src/test/` path) and outside the skipped folders, the
   folder its `package` line puts it in (its path minus the package folders: `src/com/example/x/A.java` in package
   `com.example.x` → `src`). A file whose path does not end with its package's folders is its own `unreadable` row,
   never guessed. Inferred folders are ordered: a folder without a backup-like path segment first, then by the number
   of `.java` files they hold (most first), then by path. Backup-like (`naming.backup_like`): a segment of the folder's
   path above the package folders that, lower-cased and split at every character that is no letter or digit, has a
   token of the rules' `files.backup_words` (`old`, `bak`, `backup`, `backups`, `copy`, `archive`, `archived`,
   `orig`, `tmp`, `temp`, 백업, 복사본, 이전, 구버전; an overlay appends), such a word followed only by digits
   (`bak2`, `backup01`) or a token of six or more digits
   (`old_src`, `src.bak`, `src_20240101` match; `oldsrc` does not). A folder the carry took a class from is named once
   in `ConvertResult.skipped`: `<folder>: <n> Java source(s) outside the Maven source folders were treated as the
   project's sources`; a folder whose files all lost as `duplicate` gets no line.

When an application pom does compile `.java` files (the compiler execution of `DEV/src` in the company layout counts),
nothing outside the declared folders is read: a backup or example copy elsewhere in the tree (`DEV/backup/src`) is
neither carried nor listed, and the sources an IDE compiled from another folder of a WAR module that holds even one
`.java` file of its own are not found either. Among the folders that are read, a class found in an earlier folder wins and a later
copy is a `duplicate` row naming the winner. The walk is bounded as the declared one (file cap, links never followed,
regular files only, one read of a file's head for the
package line). Build output, links and the folders the inventory skips are out. Package and types are read from the
code with comments, strings, text blocks and character literals removed. An activity class a service XML names is the conversion's own business: not carried, no row,
but left for the closure. A candidate is left, one row each, when it
- cannot be read, is larger than 4 MB, is not text in UTF-8, MS949 or Latin-1 (`encoding`), has no package
  declaration or no type (`unreadable`); a `package-info.java` is judged like a class of its package;
- declares a fully qualified type an earlier file (by path) declares, or lands on the same target path ignoring case
  (`duplicate`);
- lands where a generated file stands (`collision`; the generated file wins);
- refers to a framework type through any import form or a fully qualified name in the code (`uses-framework`);
- refers to a left own class (`refers-to-left`): imports of own types, fully qualified own names, and simple names of
  own classes of its own package or of an own package it imports on demand, found as words in the code (a name the
  file declares itself, nested types included, does not count). When unsure the reference is assumed: a wrongly left
  class is named, a wrongly carried one is a build error.

Everything else is written to `{p}-boot/src/main/java/<package>/<file name>` with its text unchanged (a file in a
legacy encoding is written as UTF-8, a UTF-8 BOM dropped; both counted). A carried class with a Spring stereotype
(`@Component`, `@Service`, `@Repository`, `@Controller`, `@RestController`, `@Configuration`, `@ControllerAdvice`,
`@RestControllerAdvice`, only when imported from Spring or written fully qualified) is registered by the generated
application's own scan when it lies in the generated application class's package or below it (`@SpringBootApplication`;
the package is read from the skeleton's facts). Elsewhere, when no carried `context:component-scan` covers it either,
the context carry gives it a row (`not-scanned`): nothing scans it. No such row when a kept bean definition of a carried
context file defines the class (an `abstract` definition and one with `factory-bean` aside): it is a bean through
that definition. A class that only the generated application's scan
registers and that a kept bean definition of a carried context file also defines under another bean name than the scan
gives it is a bean twice in the result: row `registered-twice` (`ref` = the definition's names, `file` = the class's
result path); nothing is changed for it, and an injection by type then finds two beans and can stop the start-up
(remove the annotation or the definition). Both rows name classes that ARE in the result; the Korean guide puts the
`registered-twice` group first among the carried-code items to check. The name the scan gives a class is known only
when the registering annotation's own value is ONE plain string literal (no value: the default name, the simple name
decapitalised); a constant, a concatenation or two registering annotations on the class mean "not known" and no row. A
definition under the same name as the scan's is no row (the imported definition overrides the scanned one); an
`abstract` definition makes no bean and is not counted, nor is one with `factory-bean`; a definition inside a `<beans profile>` is counted whatever the
active profiles. Only the registering annotations the carry knows by name are seen (an own annotation that is itself
annotated with one is not). These rules hold with the port step off too: such a run differs from a run before them by
the missing `not-scanned` rows and by the `registered-twice` rows.

**Libraries.** The `<dependencies>` of every source pom (not management, not profiles), first declaration of a g:a
wins, are appended to the boot pom as declared (scope, classifier, type, optional, exclusions). Not carried and no
row: a module of the tree, a g:a a generated pom already declares. Not carried, one row each: the framework's
artifacts (`framework`; an old build says so in `ref`), servlet / JSP / EL / Java EE APIs (`container`, `knowledge/fwconvert/carry.yml`), scope `test`
and `system`, a pom that cannot be read or a coordinate that cannot be resolved (`unreadable`). The version is the
literal, a `${…}` resolved through the properties of the pom and its parent chain inside the tree, or the version that
chain's `<dependencyManagement>` gives; otherwise none is written (the ordinary flow fills or manages it). A groupId
of `unversioned_groups` never gets one; the list is empty because the ordinary flow already brings an old Spring
artifact onto the target line (measured: `spring-context-support` 4.3.30 → raised by the recipes → explicit version
dropped by the restructure → 7.0.8 managed).

**Jars of the upload.** A `*.jar` of the upload that no pom declares (the analysis' rule for bundled jars), and the
jar of a `system` dependency whose `<systemPath>` resolves inside the tree, is copied byte for byte to
`{p}-boot/lib/<name>` and declared nowhere: the ordinary analysis finds it after the conversion and the restructure
(`layout.wire_bundled_jars`) or the fix loop's `sbmig-bundled` wires it when the build needs it. After the final build
passed, the jar clean-up removes every copied file no pom of the result names (docs/INTERFACES.md "v2.1z-gf"). A framework jar, a
container API jar and a second jar of the same name are rows instead; an unresolved `system` jar stays the row
`library:system`; a `system` dependency on a framework artifact is one `library:framework` row.

**Context files** (`ctxcarry.py`). The declared root bean definition files that are not web contexts (a servlet's
file, an `mvc` element, a view resolver / handler mapping / handler adapter; a multipart resolver alone does not
count) are carried to the boot module's classpath with the files their `<import>` reaches. A copy differs from its
source only by removed spans (the datasource the conversion moved, beans of classes the generated project provides
itself, web infrastructure, framework classes, left own classes, a bean with a value that names such a class,
everything that refers to a removed name or to a bean that only a left class registered by annotation), the
`dataSource` aliases written in their place and the locations the move breaks rewritten to `classpath:`. A JNDI lookup
is a datasource only with evidence. Properties files the carried files name come with them byte for byte (nothing is
masked). A file with nothing left in it is not carried. `ContextCarry.imports` (`classpath:<path>`, in declaration
order) becomes one `@ImportResource({...})` on the application class and
`spring.main.allow-bean-definition-overriding: true` in `application.yml`; no import = neither. The full rules are in
docs/INTERFACES.md "v2.1z-do", part 3.

*sbmig*, where the files lie (docs/INTERFACES.md "v2.1z-dq", part 3): a file named `web.xml` whose root element is
`web-app` outside every `WEB-INF` folder (a project that assembles its WAR with antrun keeps it in `DEV/config/web/`)
is read, by the context carry and by the `web.xml` rows of 4.1, only when both hold: no regular `web.xml` (one under a
`WEB-INF` folder) counts, where one counts when it declares a `servlet`, `filter`, `listener` or `context-param` or
cannot be read; and the rules of before find no root context on their own (the datasource step's bean file, an
`applicationContext.xml` at a classpath root or in `WEB-INF`). One function decides for both
(`ctxcarry.loose_web_xmls_allowed`). Among the loose files a backup loses to a file that declares something: when at least one loose `web.xml` in a
folder without a backup-like path segment (the word list of the Java sources) declares a servlet, filter, listener or
context-param, one in a folder with such a segment is
not read by either module and is named once in `skipped`: `<file>: a web.xml outside WEB-INF in a backup-like
folder, not read` (listed under "Files not read" / 「읽지 않은 파일」); when every loose `web.xml` lies in such a
folder, or the ones outside declare nothing (a stub), they are all read. A declared location the usual rules (classpath folders, the web
root) resolve to no file is looked up once more by its path alone: the files of the tree whose path ends with the
location's path (`classpath:a/b.xml` → `…/a/b.xml`; `/WEB-INF/a/b.xml`, or a location of a `web.xml` that lies in
no web root, → the same without the leading `WEB-INF/`; `/WEB-INF/classes/` read as the classpath). **Exactly one**
such file is the file, carried to the place its location names; none or several stay `unresolved`. A location with a
pattern (`*`, `?`) or a `${…}` is not looked up this way, and the lookup never changes a location the usual rules
resolve, nor takes a file that lies inside a classpath or web folder. Every file found this way and carried is named
once in `skipped`: `<file>: taken for <location> by its path; no classpath or web folder of the tree holds it`.

**Other classpath files** (`rescarry.py`, called by the context carry after the bean definition files and the
properties files a bean names; docs/INTERFACES.md "v2.1z-ec"). Every regular file of the project's classpath
folders is carried, accounted for by another part of the conversion, or named by one `resource` row: none is
silent. A carried file is copied byte for byte (`CarriedBytes`) to the same classpath path under
`{p}-boot/src/main/resources`: a cache configuration, a logging configuration, a properties file or an XML a class
loads by name, any binary file. The classpath folders of this step are the three shapes the context carry knows
(`…/src/main/resources`, a `WEB-INF/classes` folder matched as whole path segments, a folder named `src` without a
`main` folder below it), found from every regular file of the walk and from the folders the walk did not enter; a
`src` folder counts only when it is a Java source folder of the class carry (`OwnCarry.source_roots`, the folders of
"Own classes" above; when that plan is not at hand, a folder that holds a `.java` file), so the `src` folder of a
front-end build is never one. Test folders (`src/test/`) are not walked. When a folder that is not backup-like
exists, a backup-like one (the word list of the Java sources) is not read (one row each, with the number of regular
files it holds); when only backup-like ones exist, they are read.

**Order of placement.** Every file of a folder that holds no `.class` file is placed before any file of a folder
that does (build output, `WEB-INF/classes` beside compiled classes); inside each group shallow classpath paths come
first, then by path. So a build-output copy never wins a clash with a source file, and when a cap is reached the
deepest files are the ones left out.

**Accounted for elsewhere, no row**: a file already carried (a bean definition file, a properties file a bean
names, a properties file the properties carry named with a row), a bean definition file the context carry reached
(carried or left with its own row) or did not reach (its `context:not-declared` row), an input of the converters or
the page copy (service XML, SQL, SQL mapper, JSP: `pipeline.accounted_files`), the files the datasource step names
(the file it took the settings from, the bean file and the password files; another properties file the scan read
is not among them), a `web.xml`, any `.class` or `.jar` file, and a `.java` file the class carry carried or named
(`OwnCarry.java_sources`). The classpath path of such a file is taken at EVERY classpath folder: a file of another
folder at the same path is never carried. With the same bytes it gets no row; with other bytes at the path of a
file the datasource step names it is a `datasource-copy` row, otherwise it gets no row. A `.java` file outside the
class carry's source folders is a file like any other and is carried; one inside them is a `limit` row only when
the class carry reached its candidate cap and so did not judge it (also when a source folder is the project's root
itself). What Maven's resource copying never packages is not a classpath file, so it is neither carried nor
named. The two lists are exactly the default excludes of the library that resource copying uses, as read from its
jar (the knowledge comment names the library and its version): a FILE whose name matches a pattern of
`resources.maven_excluded_names` is out (`.DS_Store`, `*~`, `#*#`, `._*`, `CVS`, `.svn`, `.git`, …), and every file
below a FOLDER named in `resources.maven_excluded_folders` is out (`CVS`, `.svn`, `.git`, `.hg`, `RCS`, `SCCS`, …).
A folder named like a name pattern only (`.DS_Store/`, `dir~/`) keeps its files. Other version-control files such
as `.gitignore` or `.gitattributes` are not on the lists and are classpath files like any other.

Named instead, one row `resource:<why>` (`name` = the classpath path, `file` = the source path, never content), in
the order of decision:
- `unreadable`: a link (never followed), a file that is not a regular file, a name that is not UTF-8 (written with
  escapes), a file that cannot be read;
- `datasource-copy`: a file that looks like the datasource's password file, in three cases: the same bytes as a
  password file the datasource step names, whatever its name or path; any file that, read as a properties file,
  defines a key the datasource settings took a secret from (`DatasourceScan.secret_keys`: the password's key, and
  a URL or user key that carried credentials), whatever its name, folder or value, because the step may have taken
  the value from a stale twin with another name (this check comes last, on the bytes about to be carried; a file
  under 1 MB is always read as properties text, so a key written with an escape or a line continuation is found;
  over 1 MB only a key written plainly is); a file
  with other bytes at the classpath path of a file the datasource step names, in another folder. The datasource
  step's own choice of file and the generated settings do not change.
  This step carries none of these files. It does not hold back a properties file a bean definition names: the
  properties carry carries that file with its values, passwords included, and the reports' values sentence says
  so;
- `mapper`: a SQL mapper file or mapper configuration recognised by content (root element `mapper`, `sqlMap`,
  `sqlMapConfig`, or a DOCTYPE with `mybatis` / `ibatis`, files `.xml` / `.mapper`) that no converter read: not
  converted and not carried; a class that loads it needs it added by hand;
- `excluded`: a name of the table's `resources.excluded` (`ref` = the pattern): Boot's own configuration names
  (`application*` and `bootstrap*` `.properties` / `.yml` / `.yaml`, at a root or under `config/`), jar metadata and
  class registrations (`META-INF/MANIFEST.MF`, `META-INF/maven/**`, `META-INF/spring.factories`,
  `META-INF/spring/**`, `META-INF/services/**`) and Boot's public folders (`META-INF/resources/**`, `static/**`,
  `public/**`, `resources/**`: a file that was private in `WEB-INF/classes` never becomes a served one);
- `too-large`: over the per-file cap;
- `collision`: the target path is taken, case ignored. The module's classpath is its resources AND its classes: a
  generated or carried file, a file placed before from another classpath folder with other bytes, a folder of the
  result where the file would stand, a file of the result where a folder of its path would be, a package folder or
  a class file of a Java file of the module. What is there stays (`ref`), never an overwrite or a merge; the same
  bytes twice are one carry and no row;
- `limit`: the count or the total-bytes cap is reached (that file and every later one);
- `backup`: a backup-like classpath folder that was not read (`name` = the folder, `ref` = its regular files);
- `skipped-folder`: a folder inside a classpath folder that the walk does not enter because of its name and that is
  not one of Maven's default exclude folders (build output or tool folders such as `target`, `build`, `.settings`,
  `node_modules`); one row per folder, `ref` empty, its files neither walked nor counted.

A file the project's own build copies into the classes from a folder that is none of these classpath folders is not
carried and is a row of its own kind, `build-copy:not-on-classpath` (`name` = the classpath path the build gives it,
`file` = its place in the tree, `ref` = the pom). `buildcopy.py` reads, in each pom's own `<build>`: `<resources>`, an
antrun `copy` / `move` / `sync`, `maven-resources-plugin:copy-resources` and the war plugin's `webResources`, when the
target is the module's output folder or a `WEB-INF/classes`. No row for a file another part handled or named, a
`.java` / `.class` / `.jar` file, a test source, or a name Maven's resource copying leaves out. Not read: a profile, a
build a module inherits from its parent pom, an archive a task unpacks.

The caps and lists are knowledge (`knowledge/fwconvert/context_beans.yml`): `limits.max_resource_kb` (8192),
`limits.max_resources` (5000 files), `limits.max_resources_mb` (64), `limits.max_resource_rows` (1000 rows per reason;
the exact number per reason is counted apart), and the section `resources` (`excluded`, `logging`, `mapper_roots`,
`mapper_doctype_words`, `mapper_extensions`, `maven_excluded_names`, `maven_excluded_folders`). A table without the
section, or without a key of it, takes the shipped value; a key given, even `[]`, is used as given. A carried file
whose name matches `resources.logging` (logback and log4j names) is carried like any other and named once in the
reports: it was carried as written and a class or a path it names may not exist in the result. Nothing is rewritten
for the target line. The reports' sentence on values and passwords covers these files whenever one was carried. Not
carried and in no list: a file a class reads from a folder that is not one of these classpath folders and that no
build setting above copies (a source folder the pom names with another name than `src`, a path on the server), and a
folder skipped by its name inside a source folder that is not a classpath folder of this step (the class carry says
nothing of it either). In a file over 1 MB, a key the datasource settings took a secret from is found only when it is
written plainly (not with an escape or a line continuation). The pom's `<build><resources>` decides no carry: it is
read only for the `build-copy` rows, and its filtering is not. A name with a back-tick or a line break is shown in the reports without it. The
packaging check stays skipped for a conversion.

**The record.** `ConvertResult.own` / `.context` / `.framework_types`; the run fills `ConversionInfo.carried`
(`resources` = the other classpath files carried), `carried_libraries`, `context_imports`, `carried_resources` (result
paths, at most 200), `carried_logging`, `own_module`, `own_left` (at most 200 rows, every kind before any is cut),
`own_left_total`, `own_left_counts` (exact numbers, also past the row cap), `own_left_listed`, writes every row to
`<run dir>/convert/carry.json` (with the carried jars and `resources`: every carried file with its source, the
logging files, the exact counts), and
adds the flags `own-code-carried` / `own-code-left`, one hand-over line each (4.2) and the journal event
`convert_carry`. "Not carried" counts only what is not in the result: a `not-scanned` or `registered-twice` class
is in it. A row holds
names only, never a value. In the fix loop that follows, a converted run gets four facts in its prompt and a guard
that rolls back a try which declares a framework artifact, deletes a carried class, deletes a carried bean definition
file or removes a bean id or alias from one (INTERFACES "v2.1z-do", part 4). A carry that raises is one error line and
the conversion goes on without it.

**Not done here:** porting a class that uses the framework (the LLM step of 3.9 does that after the build passed),
a library the project only got through the framework (a carried class that needs it reaches the fix loop as a
missing package). Known limits of the carry (INTERFACES "v2.1z-do"): a scanned carried class that injects a bean the
carry did not keep, and a carried bean whose class no longer exists on the target line, stop the start-up; a
file a carried class reads from a folder that is not a classpath folder of this step (or by a path on the server)
is not carried and, unless the build copies it into the classes, is in no list; a `system` jar outside the tree is not carried; a
carried class that needs something left out cannot be repaired by the fix loop, and `convert.carry_own: false` gives
the conversion without the carry; a shaded framework jar makes its third-party packages count as the framework's,
and a project jar named like the framework is taken for it; a JNDI datasource is not carried, so an embedded database
on the classpath is started instead until `spring.datasource` is filled.

### 3.9 Classes rewritten from the framework (`convert.port`, default on)

*sbmig* (the guide's tool generates new classes and carries nothing; the carry of 3.8 names a class that uses the
framework and leaves it out with everything that refers to it). Contract: docs/INTERFACES.md "v2.1z-dp". Code:
`sbmig/fwconvert/port.py` (pure: folders and bytes), `pipeline.recarry`, `sbmig/port/ask.py` and
`sbmig/port/signatures.py` (asking), `sbmig/loop/port_step.py` (the step), `sbmig/loop/convert.py` (`apply_port`,
`port_record`). The LLM rewrites; everything it is given, everything that is checked and everything that is put back is
decided by the conversion's own rules.

**When.** In `Orchestrator.step_finish`, after the run's last passing build and before the library completion, the
version tidy and the packaging comparison (they see the final sources). Settings: `convert.port` (default `true`),
`convert.port_max_classes` (30 classes asked per run), `convert.port_max_source_kb` (64: a larger source is not asked);
both are at least 1 (a smaller value is refused when the configuration is loaded; `convert.port: false` is the switch);
`convert.port_bodies` (default `true`: the bodies of the framework members a class uses go into the prompt) and
`convert.port_bodies_max_kb` (24, from 1 to 256).
With `convert.port: false` or `convert.carry_own: false` a run is the run of 3.8 byte for byte (3.8 includes the
scan rows: no `not-scanned` row for a class the generated application registers or a kept bean definition defines,
and the `registered-twice` row). The step needs the
as-is view: the tree swap keeps the as-is entries in `<run dir>/convert/asis/` when both switches are on, the flow is
`full`, the run is not a dry run and the carry left at least one class `uses-framework`; the step removes the folder
on every exit (the run's end removes it when it still exists).

**Gate** (`orchestrator.PORT_GATE_REASONS`). Without a trace (no journal event, every port field empty): `off`
(`convert.port` or `convert.carry_own` false), `flow` (not `full`), `dry-run`, `not-converted` (no conversion
record), `nothing-left` (no `class:uses-framework` row). Skipped with a trace (`port_status: skipped`, `port_reason`,
journal `convert_port`): `stopped` (a `--stop-after`, an aborted run or a stop request), `build-not-passed`,
`no-view` (the as-is folder or the kept conversion inputs are missing), `no-llm` (`loop.max_llm_calls` is -1, the LLM
is unavailable or misconfigured, or the budget allows no call), `time-budget`. The port and the library completion
share the run's LLM budget and the port asks first.

**Reasons of a step that applied nothing** (`port_step.REASONS`, `port_reason` beside status `skipped`, `rolled-back`
or `unconfirmed`): `tree-dirty` (the tree was not clean when the step began), `no-llm`, `view-differs` (the carry
recomputed on the view is not the stored `convert/carry.json`), `layout-changed` (a carried class or context file is
no longer in the tree), `recarry-failed` (a recompute failed, or the plan has `problems`: a class without text, a
file of the first carry the recomputed carry no longer holds at the same path), `stopped`, `time-budget`,
`build-failed` (a third failed port build, or a port build that could not run), `build-unclear` (a failed build with an
error in a file the step did not write or in no file, which cannot be put down to one of its classes),
`apply-failed` (the plan could not be written, or the view could not be put back), `commit-failed`,
`rollback-failed` (the tree was not clean after the roll-back: status `unconfirmed`). Status `nothing` (no class
taken, no build) carries `stopped` or `time-budget` as its reason when a stop reason ended the asking.

**Candidates.** Every class row `uses-framework` of the first carry, in ask order: a candidate that another
candidate's source refers to comes first, ties and cycles by name. Not asked: beyond `port_max_classes`
(`not-asked-cap`), a source over `port_max_source_kb` (`not-asked-size`), a source that cannot be decoded or that the
mask could not check (`not-asked-unreadable`), a source the prompt mask changes (`not-asked-masked`: it holds a value
that is never sent, such as a password inside an address, and a rewrite without it would lose it silently); for both
nothing is sent, it is no ask and no LLM call. Measured in a `.java` file, the mask changes a password in an address's
user info, a secret-named parameter of an address (`?password=`, `;password=`) and the password of an Oracle thin
address; it does not change a string literal assigned to a secret-looking name. Masked values in the other sources and
in a previous answer are sent masked. Before each ask, a stop reason (`not-asked-time` for this and every later one) or a
budget without calls (`not-asked-budget`); a candidate whose as-is source refers to a candidate that already ended
not ported is `needs-left-class` and is not asked.

**What the LLM is given** (`sbmig/port/ask.py`, role `port`, the user message starts with `port: <FQN>`): the class
source and its package path; the public signatures of the framework types it refers to, constants with their
values (`javap -public -constants` on the framework's jar files, found as "The framework's jar files" in 3.8 says,
with the build's JDK (`build.java_home`, else `JAVA_HOME`), at most 40
types and 12,000 characters; a framework type the class reaches through `import static` or a wildcard import is
asked by the class name the jars hold, when the source's own import lines say which; no values from a JDK 8
`javap`; none when no jar file exists: the prompt says so, and the
log, the record (`facts_unread`) and one line of both reports say that nothing of the framework was read); the bodies of the framework
members the class uses, as `javap -c` bytecode (`sbmig/port/members.py`: the methods the source calls, the
constructors of a type it extends or creates, the static initializer behind a static without a constant value, what
those bodies call in the framework's own classes, superclasses and superinterfaces included; a string operand is
written from the class file's own constant, quoted, with its blanks kept, and only when the class file is proven to
be the one `javap` read; at most `convert.port_bodies_max_kb` KB; a member that does not fit, or whose strings cannot
be proven, or a type that none of the jars holds, is named after `Not shown:` instead of being cut or guessed); its bean definitions as names and counts only (properties,
constructor-args, init / destroy / factory methods; never a value); an annotation mapping only when the rules carry
one under `annotation_mapping` (the shipped `knowledge/fwconvert/rules.yml` holds none, so no mapping is sent today);
at most 8 other sources it refers to (classes taken in this run first, then carried classes; 48,000
characters in all); the target (Java 21, the run's Spring Boot line, `jakarta.*`); the report language for the
assumptions. Source, context and previous answer go through `sbmig.fix.prompt_mask.mask_file_text` first,
problems, signatures, member bodies and mapping through `mask_text`; in a `.java` file the mask covers passwords inside URLs, not a
string literal assigned to a secret-looking name. The rules of the prompt: keep the public members other classes and the bean definitions use; no pom, XML or settings change;
no registration code; a behaviour that cannot be kept without the framework is an assumption line or `<blocked>`;
a shown constant value or body is reproduced exactly (separators, limits, defaults, null handling, trimming), and a
framework member the class uses whose value or body is not shown is never guessed silently: it gets an assumption line.

**The answer.** `<file path="<package path>.java">` once for the class and once per helper type (at most 8 helpers),
`<assumptions>` (at most 8 lines of 300 characters: what the rewrite assumes about behaviour the framework provided),
optionally one `<registration>` line (what the framework itself called and nobody calls now: an interceptor, a job, a
listener, a filter), or only `<blocked>reason</blocked>`. Every path relative, POSIX, `.java`, without `..`; a file at
most 256 KiB, all files at most 1 MiB; one code fence around a file is removed; an answer holding the mask token is
invalid. Status `ported`, `blocked`, `invalid`, `no-answer` or `llm-error`.

**Two asks per class.** An answer is taken when, in this order, its format is valid, its files can be put into the
view (the class file keeps its name and package; a helper is a NEW file at the package path of the type it declares,
in the class's source root, not in the generated package root, not in a package the framework owns, not at a result
path the first carry or a generated file holds; all or nothing), the class and its helpers no longer refer to a
framework type or to a left class (the carry's own reference scan), and the class still shows every member its bean
definitions name (`set<Name>(` for a property, enough constructor parameters, the init / destroy / factory method;
a member the as-is text did not declare either is not asked for when the `extends` clause is unchanged). Only an
invalid answer or a failed check leads to the second ask, which carries the as-is source again, the problems (whole
sentences that say what to change) and the files of the refused answer; without an ask left the class is not ported (`invalid-answer`,
`still-uses-framework`, `bean-mismatch`) and its as-is bytes go back into the view. `<blocked>` ends the class at
once (`blocked`, the LLM's reason as note), and so does a response without a usable answer or a client error
(`no-answer`). A class is asked at most twice in the whole step, compile errors included. Each ask is one journal row
`convert_port_try` {name, n, mode, status, why}: status `taken` (the answer passed every check and is in the view),
`refused` (a rewrite that failed a check; why `invalid-answer`, `still-uses-framework` or `bean-mismatch`), else the
answer's own status (`blocked`, `invalid`, `no-answer`, `llm-error`). A candidate that still waits for its ask does not
count as a left class in the reference check, so candidates that refer to each other can both be ported; the
recompute leaves out whatever still refers to a class that ended not ported. The bean check reads declarations: per
property a `public`, non-`static` setter with exactly one parameter (Spring writes a property only through a public
setter); for N constructor arguments a non-`private` constructor with N parameters (a varargs constructor passes) whose
parameter names include the names the definition gives; parameterless init and destroy methods; a `static` factory
method (a definition with `factory-bean` asks for neither constructor nor factory method); lookup and replaced method
names. A member other than a constructor may be inherited: a superclass that is a source file of the view (a helper
file of the answer, a class of the project; found from the `extends` clause by full name or as Java resolves a simple name
there: another top-level type of the file, single-type import, own package, on-demand import; at most 8 levels) is read,
and under a superclass that is not such a file (a library class) a member the read files lack is a finding only when
the as-is class had it within the view (in its own file or a superclass read the same way, each file as it was
before the step put an answer in its place): what the as-is took from
the framework or a library cannot be judged. Every candidate keeps every `public` one-parameter setter its as-is
file declares (the definition of a subclass that only waited is restored as it stands and may set an inherited
property), and a candidate that is a bean (its own definition or a nested type's) also every constructor parameter
count, except a setter or constructor with a parameter of a framework type; a parameter's type may change. A constructor no definition calls
stays too: an answer that replaces it by a static factory is refused. A helper file declares exactly one top-level type, and
the class file the top-level types its as-is file declared.

**Recompute, apply, build.** With the rewritten sources in the view the carry is recomputed by the conversion's own
code (`pipeline.recarry`, the same result `convert_project` gives on that tree). The difference to the first carry is
the plan: every class the recomputed carry holds and the first did not (`ported`; `unchanged`: as-is bytes;
`renamed`: as-is text with the javax EE names of the analyzer's Jakarta table renamed, because such a class missed the
recipe run; `adapted`: a non-candidate the LLM changed after a compile error), every context or properties file whose
bytes differ, and the `@ImportResource` list. A ported class the recomputed carry still leaves is dropped
(`needs-left-class` or `still-uses-framework`) and the carry is recomputed again. A plan with `problems` is not
applied (roll back, `recarry-failed`). `port.apply` only CREATES `.java` files; an existing path skips the class
(`collision`): the tree goes back, the class is withheld as `collision` and the plan is computed again, without a
build. **The context part is written whole or not at all**: one context file whose bytes are no longer those of the
conversion commit (or whose baseline is unknown), a new file whose path exists, an application class or
`application.yml` that is not in the generated shape (needed only when the import list changes), or one skipped
class, and no context file and no skeleton edit is written; every bean the plan would have put back is then a
`bean:not-restored` row while the classes are still created. One commit `port: classes rewritten from the
framework`, then every planned final build (`mvn clean package`, labels `port1`, `port2`, `port3`). A failed build
whose errors all lie in files the step wrote blames those classes: a candidate with an ask left is asked once more in
mode `port` with its as-is source, the files of the answer that did not compile and its compiler errors; a class
that only became carriable is asked in mode `adapt` with its own text and its errors; a class without an ask left is
dropped (`build-failed`; one that only became carriable is withheld as class row `port-failed`). The tree goes back
to the commit before and the next round starts. An error in another file, no file, a third failed build or a stop
reason = roll back.

**Roll back.** `ws.revert_to` the commit before the step, then the tree must be clean there. When a port build had run
and no stop reason holds, the planned final builds run once more (`port-base`) so that the artifacts on disk are
those of the delivered tree. Files the step created under a path the project's ignore rules hide are removed by
the step itself (git does not). Status `rolled-back`; every class that had been taken is `rolled-back`. A tree that is
not clean after two tries is status `unconfirmed`, flag `convert-port-unconfirmed`, `exit=2 build=FAIL` and a first
hand-over line naming the commit: the one case in which the step changes a verdict. The step runs no fix loop, stores
no script and writes no KB record.

**Applied.** The port's passing build results replace the verify results; the same `ConversionInfo` is updated in
place (`carried*`, `own_left*`, `context_imports` describe the final tree, so the completion step's facts and guard
protect the ported classes), `convert/carry.json` and `convert/summary.json` are rewritten with the key `port`. Flag
`own-code-ported` (not an attention code); hand-over line `framework conversion: <n> class(es) that used the framework
were rewritten by the LLM and <m> more were brought into <module>; the application was not started: check each class
listed under "Classes rewritten from the framework"` (with nothing brought in beside the rewritten classes: `… were
rewritten by the LLM and brought into <module>; …`). `port_status`, the commit, the flag and that line are written
first, each on its own; when the rest of the record cannot be written one more line says that the record of the
rewrite is incomplete and names the commit. A status other than `applied` holds no commit and no `ported` row; every
class the step had brought in is then a `rolled-back` row.

**Record and journal.** `ConversionInfo.port_status` (`applied`, `nothing`, `rolled-back`, `skipped`, `unconfirmed`),
`port_reason`, `port` (twelve counts: `candidates`, `asked`, `ported`, `unlocked` (every class brought in without a
rewrite), `left`, `builds`, `llm_calls`, `beans`, `context_files`, `helpers` (files the LLM created beside a class),
`renamed`, `adapted`), `ported` (`name`, `file`, `source` = the class's file in the uploaded tree, `how`, `helpers`,
`assumptions`, `registration`, `beans`, and `members_not_shown` only when the bodies of some framework members the
class uses could not be shown to the LLM: their labels, at most 40), `port_left`
(`name`, `why`, `note`), `port_commit`. The left whys (`port_step.LEFT_WHYS`): `blocked`, `no-answer`,
`invalid-answer`, `still-uses-framework`, `bean-mismatch`, `needs-left-class` (it refers to a candidate that was not
ported; note: that class), `build-failed`, `collision`, `not-asked-cap`, `not-asked-size`, `not-asked-unreadable`,
`not-asked-masked`, `not-asked-budget`, `not-asked-time`, `rolled-back`. The LLM's text is scrubbed and capped before it is recorded; nothing else of an
answer is kept. Journal `convert_port` {status, reason, counts, seconds, commit}, `convert_port_try` {name, n, mode,
status, why}, `convert_port_build` {label, step, target, ok, errors, log}: names, codes and counts only.

**Reports.** Both renderers, after the carry sections, only when `port_status` is set: "Classes rewritten from the
framework" / 「프레임워크를 쓰던 클래스를 옮겨 쓴 결과」. Applied: one sentence with the counts, that the
application was not started and that each class needs its behaviour checked; per rewritten class its result path, the
LLM's assumptions (marked as the LLM's own statements), the framework members whose content could not be shown to the
LLM (only when there are some: their behaviour may be guessed), the registration note, the helper files and the beans put
back; the classes brought in without a rewrite with their beans; the classes not ported, grouped by why. Other
statuses: one paragraph (the result is the conversion without those classes), then the not-ported groups. The LLM's
text is rendered escaped. After an applied port the carry sentences count the classes of the final tree by kind (as
written, rewritten, renamed, adapted, helper files) and never call the whole number "as written". The files of the port
commit are listed apart from the files the review and the fix loop changed, and the sentence about what ran after the
conversion names the rewrite step. A rewritten class whose `source` the run's first commit holds is compared with that
original file (the code-change list and the code-change view show it like a file the restructure moved); helper files
and context files are compared with the commit after the automatic conversion.

**Checking a run** (the fixture `fw-convert-port`, measured): journal `convert_port_try` rows MaskingService 1
`taken`; AuditBridge 1 `blocked` / `blocked`; InvoiceNumberer 1 `taken`; StatusReporter 1 `refused` /
`still-uses-framework`, StatusReporter 2 `taken`; LoginCheckHook 1 `taken`; `convert_port_build` `port1` failed (1
error, the rewritten InvoiceNumberer); InvoiceNumberer 2 `taken`; `port2` passed; no row for FileDropClient (its
source holds a password inside an address: `not-asked-masked`); `convert_port` {status `applied`, counts candidates
6, asked 5, ported 4, unlocked 1, left 2, builds 2, llm_calls 7, beans 5, context_files 1, helpers 1, renamed 1,
adapted 0}. `convert/carry.json` holds the same under the key `port` with the `ported` rows (each with `source`) and
the `left` rows; no `convert/port` or `convert/asis` folder stays; `SBMIG-RESULT … exit=0 build=ok … llm=8` (the
structure review and seven port asks). `fw-convert-beans` (port off) holds one `not-scanned` and one
`registered-twice` class.

**Known limits** (INTERFACES "v2.1z-dp"): the result is not started, a restored bean or a newly carried class can stop
a start-up that worked without them; a context file that changed after the conversion commit is not rewritten (its
beans `not-restored`); a class that became carriable gets only the javax rename and one ask; a source with a value the
mask hides (a password inside a URL) is never sent (`not-asked-masked`), and a string literal assigned to a secret-looking name in a
`.java` file is sent as the fix loop sends it; the port asks before the library completion and can use up the
run's LLM budget; a class the framework called is rewritten and not registered; signatures only
from jar files on disk; a cycle with one member not ported loses the others; after a rolled-back port whose
confirming build did not pass, the artifacts on disk are those of the last port build; a pod killed between the
conversion commit and the end of the run leaves `convert/asis/`; generated stubs, a file a class reads from outside
the project's classpath folders (3.8, "Other classpath files") and `web.xml` registrations are not handled; the bean check compares names and parameter counts (not types,
not a member the as-is class itself took from a library superclass, not SpEL or annotation-driven wiring, not an init,
destroy or lookup method that the definition of a class that is not rewritten takes from a rewritten superclass); a helper type whose simple name hides a
type another class of its package uses through an on-demand import (or a `java.lang` type) fails the build in a file
the step did not write, and the whole step is rolled back (`build-unclear`); a string literal that is exactly a dotted
name with a capitalised last segment under a framework package is refused as a framework type even when no such type
exists. Fixture `fixtures/projects/fw-convert-port`.

**After the port: bean definitions as Java configuration** (`docs/INTERFACES.md` "v2.1z-dv"; `beanjava.enabled`,
default on). The next step of `step_finish` (`Orchestrator._bean_java`, after `_convert_port`) reads the generated
application class's one-line `@ImportResource({...})` list (the carried context files of 3.8 under the boot module's
`src/main/resources`, and what they import there), asks the LLM per file to rewrite the definitions it may move as one
`@Configuration` class beside the application class (`<Stem>BeanConfig`), cuts them out of the carried copy, and
keeps the result only when the final build passes again (one commit `beanjava: XML bean definitions as Java
configuration`). Never offered, so they stay in the XML: namespace elements, anonymous beans, parent / child
definitions, a definition that refers to a FactoryBean itself (`&name`), one with a value the prompt mask withholds,
a name defined twice; the model may keep more. The kept datasource bean of 3.7 (`datasource_kept`) is pinned in
every carried context file (stay reason `kept-by-run`). A carried file left empty is deleted
and its literal leaves the list (`skeleton.import_resource_edit`; with the last one the annotation goes);
`ConversionInfo.context_imports` follows the final tree (`convert.after_bean_java`), while the carried counts and
`convert/carry.json` keep what the conversion carried. A reader sees the section "Bean definitions as Java
configuration" / 「XML 빈 설정을 Java 설정으로 옮겼습니다」 beside the conversion section (per file: XML file, Java class,
beans moved, beans left, with a reason per bean left) and one hand-over item: the build passed, the application was
not started, start it and check the listed classes. A run where nothing was moved reads 「XML 빈 설정」 with one line:
the context files are imported as before.

## 4. Hand-over items

One record per thing a person must look at: `component`, `reason`, `source_path`, `last_error`, `excerpt` (at most
2,000 characters of the source). A `reason` is written in the converter's own words (a line number, never the line):
reports show it. `last_error` and `excerpt` may hold project text; they are scrubbed and written only to the run's
`convert/queue.json`. A method that will fail when called is never silent: it has an item or a `no address:` line.

| reason | component | written by |
|---|---|---|
| `risk_score>=0.7` | the class | component classification |
| `[<tag>]`, `[2b]`, `[3]`, `[java_only]` + the evidence | `{service}::{activity}` | service decomposition |
| `[BEAN_DIALECT]` | the file | service decomposition |
| `[CUSTOM_ACTIVITY]` | the project's own activity class (one item per class) | service decomposition |
| `[AMBIGUOUS_SQL_KEY]`, `[UNKNOWN_SQL_KEY]`, `[NO_SQL_KEY]` | `{service}::{activity}`: the key is defined by two SQL files / by none / the DB activity names no key; the method has nothing to call and fails when called | service decomposition |
| `[STUB_SPRING_LOGIC]` | `{service}::SpringLogic` | controller generation |
| `[ENDPOINT_DUPLICATE]`, `[ENDPOINT_VERB]` | the resource's controller | controller generation |
| `[AJAX_UNMATCHED]` | `js_ajax::{file}` (JS and JSP files) | ajax transformer |
| `[AJAX_NO_CONTROLLER]` | `js_ajax::{file}` | the check of rewritten calls against the router controllers (`resources.ajax_targets_without_controller`): the service named was not converted, has no router, or is spelt in another case |
| `[JSP_PATH]` | `jsp_path::{file}` | front-end copy |
| `[DATASOURCE]`, `[DATASOURCE_PASSWORD]`, `[DATASOURCE_DRIVER]` | `datasource` | datasource step |
| `FRONTEND_MISSING` | `frontend::{file}` | the pipeline's screen check |

### 4.1 The source `web.xml` is told, not carried

*sbmig* (the guide is silent; the user decided "tell only"): the generated project has no `web.xml`, and nothing the
source descriptors declared (filters, servlets, listeners, error pages, a session timeout, welcome files,
context-params, security constraints, resource references, MIME mappings) is carried, registered or generated. The
run reads every `web.xml` of the as-is tree whose root element is `web-app`, inside a `WEB-INF` folder or not
(`DEV/config/web/web.xml`), before the tree is swapped (`webxml_left.collect`, the analysis's parser, stray IDE
copies left out; `source` is the file's path) and records one row per declaration in `ConversionInfo.web_xml`: kind,
name, class, mapping, init-param NAMES, the file, the class's source file when the tree holds one, a note. A VALUE of
an init-param or a context-param is never stored, logged or printed. A row says what the source declared and that the
result does not have it; the one note is the plain fact that Spring Boot starts its own `DispatcherServlet` /
`ContextLoaderListener` (full Spring names only) and did not read the settings the declaration names. A file that
cannot be read is a row of its own, never "nothing declared". Both reports show the rows (「옮기지 않은 web.xml 설정」,
"web.xml declarations not carried"), with a hand-over line, the flag `webxml-not-carried` and the journal event
`convert_web_xml`; nothing of the run's verdict changes. Contract: docs/INTERFACES.md "v2.1z-dm".

### 4.2 What was carried and what was not

Not queue items: the rows of 3.8 (`kind`, `name`, `why`, `cls`, `file`, `ref`) stand in the conversion section of
both reports. The two hand-over lines are built only by `carry.carried_line` ("own code carried over: N classes, …
(module {p}-boot)") and `carry.left_line` ("own code not carried over: N items (…); the conversion section lists
them"); the Korean patterns are written against these two functions.

### 4.3 A carried library that still brings the framework

The analysis after the conversion looks for the framework again, on the generated project (`dependency:tree`
included). Whatever it finds, the run stays a full migration: the full plan, the restructure, the structure review and
the fix loop; `framework.scope` and `framework.transitive` lower the scope only of a run that was not converted. The
run is not marked as a framework project (no flag `framework-project`), and the general library notices are shown.
One hand-over line names the library, the framework artifact it reaches, and that the owners must replace or upgrade
that library (`convert.still_reached_followup`). Maven names one path per artifact and module, so a second library
that brings the same artifact can show up only after the first is replaced. When the dependency tree cannot be read,
the log and the journal event `framework_check` say so and the run goes on in full.
Contract: docs/INTERFACES.md "v2.1z-ft".

## 5. Not ported from the earlier tool

Starting / stopping the application, port checks, opening a browser; its demo paths; Windows-only process handling;
the H2 schema / data injection and the H2 SQL rewrite; the list-of-values controller's demo columns (the company's
code table decides, D13); its single-dispatcher controller generator; its demo UI and slide script; the in-place
mapper `resultType` correction at build time (generation and build stay apart).

## 6. Known limits carried over, to decide with the company

| id | what | today |
|---|---|---|
| T1 | target line of the generated project | *sbmig*: sbmig's target (JDK 21, Boot 4.1.0), versions never written from the guide |
| D2 | packaging | executable WAR, embedded Tomcat not `provided` |
| D3 | no datasource found | not decided; nothing of the H2 demo is ported |
| D4 | database password | plain text in `application.yml` in the earlier tool |
| D6 | activities with Java code only | stub + hand-over item (*sbmig*) |
| D7 | authentication | everyone is a guest |
| D8 | external calls | stub + hand-over item |
| D9 | batch classes | hand-over item |
| D10 | JSON answer shape | two shapes (`{ok,data}`, `{ok,rows,…}`), Gson |
| D11 | injection style | field `@Autowired` |
| D12 | mapper namespace | `{pkg}.store.{X}Store` |
| D13 | list-of-values controller | not generated |
| D14 | screen gate | compares file names only in the earlier tool; relative paths planned |
| D16 | error text and OpenAPI exposure | exposed in the earlier tool |
| — | resource handlers | six fixed paths; another top folder of the source is not served |
| — | positional parameters | `?` becomes `#{param1}` …; the caller must send keys of those names, the guide does not say who does |
| — | web files that are not copied | `.jspf`, tag files, static files inside `WEB-INF`: listed, a JSP that needs one gets `[JSP_PATH]` |
| — | context path | a context path written inside an ajax string literal is dropped with the rest of the literal's start |
| — | POST content types | a mapper controller's POST takes form, multipart, JSON or no body; another content type (`text/plain`) answers 415 |
| — | services without a router | get no address of their own; a rewritten call that names one is handed over (`[AJAX_NO_CONTROLLER]`) |
| — | mapper detection | an existing mapper outside a path that contains `mybatis` is not recognised |
| — | memory | the work budget bounds time, not memory: a hostile 4 MB script file (brackets or quotes only) peaks near 450 MiB while it is scanned |
| — | router controllers take `@RequestParam` only | an upsert's `rows` never arrives as a list from a form post |
| — | static files outside a web root | a folder such as `STATIC/` (the web server's files): its files land at the top of the static folder by file name (3.6) |
| — | folders no rule reads | `DB/` and the like are in the run's first commit only, not in the result |
| — | own controllers of a forced conversion | carried but not registered when their component scan stood in the dispatcher's context file (rows `class:not-scanned`, `context:web-layer`): their addresses answer 404 in the result; the forced head of both reports says so |
| — | a kept bean whose class exists nowhere | a bean definition of a carried context file whose class neither the sources nor a library provides stops the start (`ClassNotFoundException`); the build passes and no row names it |
| — | backup copies by name only | a backup of the sources, of the web root or of the configuration folder is told from the live folder by `files.backup_words`; under another name (`src_prev`) the folder with more files wins and every loose `web.xml` is read; a live folder whose own name is backup-like (`temp1`, `old`) comes after such a copy, however small |
| — | a JSP under no web root (older than this increment, every conversion) | it lands at the top of the static folder by file name; when a page under a web root has the same file name, the generated page controller of that name renders the top-level copy |

## 7. Acceptance scenarios

| # | input | expected |
|---|---|---|
| A1 | SQL file with `WHERE A=? AND B=?` | `#{param1}`, `#{param2}`, `parameterType="map"`, body in CDATA |
| A2 | `:name` and `x::int` together | only `#{name}` replaced, `::int` kept |
| A3 | INSERT without an `id` column | `useGeneratedKeys="true" keyProperty="id"` |
| A4 | id `order-item.getList` | id `getList`, the original id as a comment |
| A5 | `<`, `>`, `&` in the SQL body | a mapper, no parse error |
| A6 | service XML: router + an upsert + a delete activity | spec has all, store the DB methods, Logic the upsert and delete loops |
| A7 | an external-call activity | not in the store, Logic stub, hand-over `[<tag>]` |
| A8 | a user activity whose source calls two mappers | `ambiguous`, hand-over `[3]` |
| A9 | JS with one call of each pattern A to F | all rewritten to `/api/...`; what cannot be resolved is `AJAX_UNMATCHED` |
| A10 | a router service without anything to call | stub SpringLogic, `[STUB_SPRING_LOGIC]`, compiles |
| A11 | one JSP missing in the result | screen part fails, gate fails, `FRONTEND_MISSING` |
| A12 | `WEB-INF/jsp/p/z.jsp` | `static/{p}/p/z.jsp` |
| A13 | file `sample-shop-clean.zip`, domain `d1` | project `shopProject`, package `{root}.d1.shopProject` |
| A14 | all of it with real Maven | the four-module reactor builds, `{p}-boot/target/{p}.war` exists |
| A15 | one gate part fails | gate fails, hand-over items and the check report exist |

A1 to A13 are unit tests of `tests/fwconvert/` (A13 holds for a project whose root pom and top pom give no
names; otherwise the names come from that pom, 3.2). A14: `tests/fwconvert/test_pipeline_maven.py` (integration) and the fixture
`fixtures/projects/fw-convert-basic`, a whole run with real Maven. The company layout without a root pom:
`fixtures/projects/fw-convert-rootless` (framework files, names from `APP/pom.xml`) and
`fixtures/projects/fw-convert-outside` (no service XML and no SQL file, sources in `DEV/src` compiled by a custom
compiler execution, settings in `DEV/config`, pages in `DEV/public_html`, a forced conversion with the port step).
Both are whole runs with real Maven (exit 0, one passing build each, the port step's build passing in the second),
and both WARs were started by hand: in the first the page, its css and js answer 200 and the generated REST
addresses reach MyBatis (500: the embedded H2 database holds no table); in the second the two generated page
controllers and the css and js answer 200, while the addresses of the project's own controllers answer 404
(they are carried but not registered, row `not-scanned`), and so does `/index.jsp`. A15 as the guide states it does not apply: there
is no three-part gate, a failed build is the run's own failure.

## 8. Modules (`sbmig/fwconvert/`)

| file | what | entry points |
|---|---|---|
| `model.py` | shared records | `ProjectIdentity`, `Layout`, `Statement`, `MapperFile`, `MapperIndex`, `Activity`, `DbVerdict`, `ServiceDef`, `Method`, `Endpoint`, `Resource`, `RestCall`, `FrontendApiMap`, `QueueItem`, `GeneratedFile` |
| `rules.py` | the vocabulary with the name filled in | `load_rules`, `ConvertRules` |
| `naming.py` | name rules of 3.2 | `kebab`, `camel`, `pascal`, `x_name`, `lower_first`, `java_safe`, `last_token` |
| `identity.py` | project name, domain, package | `derive_identity` |
| `inventory.py` | file kinds, component kind / risk / order | `scan_tree`, `classify_component`, `conversion_order`, `risk_queue` |
| `sqlmap.py` | SQL file → mapper, mapper copy | `convert_sql_text`, `read_mapper`, `convert_mappers` |
| `servicexml.py` | service XML, activity kinds, DB classifier | `parse_services`, `parse_service_xml`, `classify_activity`, `decompose_services` |
| `resources.py` | services + mappers → resources with methods and endpoints | `build_resources`, `ajax_targets_without_controller`, `unexposed_endpoints`, `unreachable_methods` |
| `javagen.py` | every generated Java class | `generate_resource`, `generate_page_controllers`, `duplicate_mappings`, `write_generated` |
| `frontcopy.py`, `apimap.py`, `ajax.py` | front-end copy and JSP path fix-up, page routes and REST calls, ajax rewrite | `copy_frontend`, `fix_jsp_paths`, `extract_api_map`, `scan_skipped`, `transform_ajax` |
| `datasource.py`, `skeleton.py` | the datasource of the source project, the poms and the three skeleton files | `read_datasource`, `scan_datasource`, `generate_skeleton` |
| `pipeline.py` | the steps in order, the border checks, the screen check; whether the tree holds framework files (2.7) | `convert_project`, `has_convertible`, `convertible_summary` |
| `webxml_left.py` | what the source `web.xml` declared and the result does not have (4.1), read by the run before the swap | `collect`, `rows_of`, `capped` |
| `carry.py` | the shared records and closed code lists of the carry (3.8), the flags and the two hand-over lines | `LeftRow`, `FrameworkTypes`, `OwnCarry`, `LibraryDep`, `ContextCarry`, `cap_rows`, `carried_line`, `left_line` |
| `owncarry.py` | framework types, own classes, libraries (3.8) | `carry_own`, `framework_types`, `carry_classes`, `carry_libraries`, `read_poms`, `strip_java` |
| `family.py` | which declared libraries are the framework's: official group id, family name, old build (3.8) | `FamilyMatch`, `family_of`, `find_old_builds` |
| `ctxcarry.py` | the bean definition and properties files (3.8) | `carry_context` |
| `buildcopy.py` | the files the project's build copies into the classes from outside the classpath folders (3.8) | `copied_into_classes` |
| `port.py` | the pure part of the LLM step (3.9): candidates, the view the answers are put into, the checks, the plan, applying it, blame | `candidates`, `View`, `still_uses`, `bean_mismatch`, `plan`, `apply`, `blame`, `final_result`, `framework_jars` |

Generators return `GeneratedFile` records (path under the output root + text) and write nothing themselves, except
the front-end copy, the JSP path fix-up and the ajax rewrite, which work on files. Project files are untrusted
input: XML is parsed without entity resolution, DTD loading or network access, every scan is linear or bounded
by a size cap, and no path may leave its root. The script scanner of `apimap.py` also has a work budget per file
(a small multiple of the file's length): a file that uses it up gives no calls and no page URLs and is named by
`apimap.scan_skipped`, whatever shape made it slow; so is a file whose scan raises. Only regular files are read:
`scan_tree` leaves out anything else (a named pipe would block a reader for ever) and every later step takes its
file lists from it.

## 9. Not built yet

A class that uses the framework is rewritten only by the LLM step of 3.9, after the build passed; whether it behaves
like the framework-backed one is not checked (the result is not started). A library the project only got through a framework artifact is not declared in the result (an own class that
needs it does not compile and the fix loop gets the case). Start-up of the result is not tried by the run. The source
`web.xml` declarations are told, not carried (4.1). Static files outside a web root and folders no rule reads are
not placed (section 6). `convert/queue.json` (every hand-over item with its source excerpt) is in
the run folder only, not in a download. Not run: a real framework project, the company cluster.
