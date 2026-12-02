# rootless-unlisted-module — no root pom, a lone aggregator beside an unlisted pom (2026-11-02)

The `sibling-aggregator-dup` tree plus **`APP/TOOLS/pom.xml`** (`com.example.dup:dup-tools`, jar, `Tool`): a pom that no
aggregator lists and no module depends on. Modelled on a company project of 2026-11-02 whose root held only `.gitignore`,
whose `APP/pom.xml` aggregated `./WEB` / `./EAR`, and which stopped at analyze with `no-root-pom` ("the top-level poms …
do not form one application") because a second top-level pom sat beside the aggregator.

Rule since then (`sbmig/analyze/aggregator.py`): among several top-level poms, the **only aggregator** is the application
root — the generated root lists it (plus any top linked to it by a dependency) and names the others as left out:
journal `aggregator_generated` with `excluded: [APP/TOOLS/pom.xml]`, Handover lines `no aggregator pom: … is the only
aggregator pom (4 poms) … not listed by it and not linked: APP/TOOLS/pom.xml` and `poms left out of the generated root
(APP/TOOLS/pom.xml): … add them to the <modules> of APP/pom.xml … not migrated`. `APP/TOOLS` is not migrated and not built.
The restructure merges `APP` and keeps `APP/TOOLS` where it is (pom and `Tool.java`), outside the migrated build: flag
`files-left-in-place` (an attention flag), Handover `files kept in APP, outside the migrated build: 2 files, e.g.
APP/TOOLS/pom.xml, APP/TOOLS/src/main/java/com/example/dup/tools/Tool.java`; only `APP/pom.xml`, `APP/BATCH` and
`APP/EAR` are gone.

Everything else (migration result, checks) is the `sibling-aggregator-dup` scenario:

---


Modelled on a company project: the upload root holds `APP/`, `DEV/`, `STATIC/` and `DB/` and **no pom.xml**.
`APP/pom.xml` (packaging `pom`, `com.example.dup:dup-app`) is the aggregator the owners built from:
`<modules>../DEV</module>`, `./EAR`, `./BATCH`. `DEV/` sits **beside** APP, not below it:

* `DEV/pom.xml` — the WAR (`com.example.dup:dup`), `<parent>` = APP (`<relativePath>../APP/pom.xml</relativePath>`),
  `HelloServlet` on `javax.servlet` (mapped in web.xml), `maven-war-plugin` `<warSourceDirectory>../STATIC</…>`;
* `STATIC/` — the web root: `WEB-INF/web.xml` (3.1: servlet `hello` on `/hello`) and `index.jsp`;
* `APP/EAR` (`dup-ear`, packaging `ear`: packages the `dup` WAR at context root `/dup` and the batch jar),
  `APP/BATCH` (`dup-batch`, jar: `Job`);
* `DB/schema.sql` — SQL, referenced by no pom.

What went wrong before v2.1k: the intake's aggregator planner saw a single top pom (APP — DEV is reached through
`../DEV`) and generated **no** root pom. The analyzer then took `APP/pom.xml` as the root, every Maven call
(effective pom, OpenRewrite, compile, build) ran in the project root without a pom ("there is no POM in this
directory") and the restructure built the layout under `APP/`; with a DEV that does not inherit APP the analyzer
found no root at all and the restructure failed with `root pom not found: pom.xml`. An older variant of the same
tree (`../DEV` invisible to the planner) generated a root listing `DEV` *and* `APP`, and Maven refused the reactor:
`Project 'com.example.dup:dup:1.0.0-SNAPSHOT' is duplicated in the reactor` (the intake's `dedupe_reactor` now
removes such listings; unit tests cover it).

Migration (company layout; `sbmig.e2e.yml` as in `ear-sibling-poms`):

* intake writes a root aggregator `pom.xml` listing **only `APP`** (`dup-aggregator`, property
  `sbmig.project-name = dup` — the EAR's artifactId without its `-ear` suffix): flag `aggregator-generated`;
* one OpenRewrite run from the project root (`HelloServlet` → `jakarta.servlet`);
* the restructure merges APP's reactor into the company layout at the root (`{name}` = `dup`, the root renamed `dup`
  once the EAR is gone): `dup-back` (HelloServlet, Job), `dup-front` (`index.jsp` under `META-INF/resources`),
  `dup-boot` WAR with the generated `WebXmlRegistrations` (`/hello`) and web.xml stashed under `asis-webinf/`;
  `DEV/` and `STATIC/` are gone (of `APP/` only `APP/TOOLS` stays, above), `DB/` stays; flag `ear-module-dropped` + the context-root follow-up.

Expected (v2, `expected.json` → `expect`): BUILD SUCCESS, exit 0, **1 LLM call** (the structure review, verdict ok),
no fix script.

As-is build (JDK 8, from the aggregator the owners used):

```bash
cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package
```
