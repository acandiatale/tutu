# fw-convert-rootless — the conversion way on the company shape without a root pom

A framework project in the company shape (`docs/INTERFACES.md` "v2.1z-dq", part 2), handled the conversion way
(`framework.mode: convert`). Made-up names only (`com.example.parcel`, stand-in framework `Example`).

As-is tree (the upload root holds `APP/`, `DB/`, `DEV/`, `STATIC/` and **no `pom.xml`**; the owners build from
`APP/`):

* `APP/pom.xml`: `com.example.parcel:parcel-app:1.0.0`, `pom`, Java 8, module `WEB`; `<dependencyManagement>`
  declares the core stand-in `com.example.fw:example-fw-core` at `${example-fw.version}` (1.0.0) and `spring-webmvc`
  5.3.39. It is the project's top pom: the generated project takes its names from it (project `parcelApp`, package
  `com.example.parcel.parcelApp`).
* `APP/WEB`: `parcel-web`, war, standard Maven folders:
  * `src/main/resources/service/parcel-service.xml`: a service with a router (`find` / `save` →
    `/api/parcel/{transition}`), and `sql/parcel.example_sql`, its SQL file;
  * `src/main/resources/applicationContext.xml`: a placeholder over `jdbc.properties` and `parcel.properties`, an H2
    datasource bean (moved to `application.yml` by the conversion) and two beans of own classes;
    `jdbc.properties` holds the made-up password `parcel-example-only`: nothing the conversion generates or records
    (`application.yml`, the generated code and poms, the reports, the journal, `sbmig.log`, `convert/*.json`) may hold
    it; the properties file the carry copies is the project's own file and keeps it byte for byte, and the hand-over
    item `[DATASOURCE_PASSWORD]` says so;
  * own classes without any framework type (`support/TrackingFormatter`, `support/ParcelSettings`,
    `support/CodeTable`, `support/RuleBook`, `util/WeightUtil`, `vo/ParcelVO`): carried; nothing for the port step
    to ask;
  * classpath files no bean definition names (`docs/INTERFACES.md` "v2.1z-ec"): `ehcache.xml` (a cache configuration
    read by a library's convention), `logback.xml` (a logging configuration with the marker `EXAMPLE-LOGBACK`),
    `codes.properties` (read by `CodeTable` itself) and `rules/parcel-rules.xml` (loaded by name by `RuleBook`): all
    four are carried byte for byte to the same classpath path of `parcelApp-boot` and are in the war;
    `application.properties` is the one `resource:excluded` row (Spring Boot would read it beside the generated
    `application.yml`);
  * `src/main/webapp`: `WEB-INF/web.xml` (root context `classpath:applicationContext.xml`, the dispatcher `action`
    on `*.mvc` with `/WEB-INF/action-servlet.xml`), two JSPs, `css/parcel.css`, `js/parcel.js` with a
    `commonAjax.json` call.
* `DB/` (a schema file), `DEV/` (notes), `STATIC/` (a page and a stylesheet of the web server): no pom, read by no
  build.

The as-is tree builds with JDK 21 (`maven.compiler.source` 1.8 is still accepted, with a warning):

```bash
fixtures/libs/install.sh            # once: example-fw-core into the local repository
cd APP && JAVA_HOME=<a JDK 21 home> mvn -q -DskipTests package
```

## Expected sbmig outcome (`expected.json` → `expect`; measured with real Maven)

The conversion runs at intake before a root pom would be generated, finds no `<upload root>/pom.xml` and takes the
names from the top pom: journal `framework_converted` with `forced: false`, `names_from` = `top pom APP/pom.xml`,
project `parcelApp`, modules `parcelApp-boot` / `-domain` / `-service` / `-store`, 1 service, 1 mapper, 2 statements,
1 script rewritten, datasource `configured:h2`; both reports say where the names came from. The generated project has
a root pom of its own: no `aggregator-generated`. The carry brings the four own classes, `commons-dbcp2`, the context
XML (2 beans) and both properties files into `parcelApp-boot` (`own-code-carried`; `own-code-left` for the replaced
datasource bean, the dispatcher's file, the framework and the servlet API); the port step has nothing to ask (no
`convert_port` event). `web.xml` gives 3 rows (`webxml-not-carried`). Then the ordinary flow: recipes on the `forked`
rung, `restructure.boot_pom`, the replayed structure review (one LLM call, verdict `ok`), one passing build:
`SBMIG-RESULT … exit=0 build=ok … llm=1`. `STATIC/css/common.css` is a static file outside every web root: it lands at
the top of the static folder and no resource handler serves it; `DB/`, `DEV/` and `STATIC/index.html` are not in the
result. `parcelApp-boot/target/parcelApp.war` was started by hand: `/PC1/PC1A10/parcel-list.mvc`, `/css/parcel.css`
and `/js/parcel.js` answer 200; `/api/parcel/find` and `/api/parcel/save` reach MyBatis and answer 500 because the
embedded H2 database holds no `TB_PARCEL` table.
