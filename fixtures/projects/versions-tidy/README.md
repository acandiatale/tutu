# versions-tidy — the version tidy after the build (three classes, the build decides)

Spring Boot 2.7.18 / Java 11, `notes{notes-core, notes-boot}`: the root inherits `spring-boot-starter-parent` 2.7.18
and aggregates both modules; both modules inherit the root.

* `notes-core` declares `commons-codec:commons-codec` **1.23.0**, newer than the Boot 4.1.0 BOM's 1.21.0: its
  `NoteIds` uses `org.apache.commons.codec.binary.Base58`, a class that exists only from commons-codec 1.23.0 on
  (checked with `javap` on both jars). `NoteArchiveClient` builds a `RestTemplate` with `RestTemplateBuilder`.
* `notes-boot` is the Boot application (`NotesApplication`, `NoteController` on `spring-boot-starter-web`). It declares
  commons-codec 1.23.0 too (without it the parent's BOM lowers the transitive codec in the boot jar, and `Base58`
  is missing at run time; measured on the as-is build: `commons-codec-1.15.jar`), and pins the report database's
  pool and driver above the Boot 4.1.0 BOM: `HikariCP` **7.1.0** (BOM 7.0.2), `h2` **2.5.252** (runtime, BOM 2.4.240).
  `ReportDataSources` uses `org.springframework.boot.jdbc.DataSourceBuilder`.

None of these libraries is a configured artifact of `config/artifacts.local-e2e.yml` (mandatory / optional /
parents): the tidy may touch every one of them.

Migration (`sbmig.e2e.yml`: the company layout keys as in `legacy-role-parents`, `boot_as_is: in-place`, role parents
= `spring-boot-starter-parent` 4.1.0): a Spring Boot as-is project keeps its directories; root → company parent,
`notes-boot` → boot parent, `notes-core` → comp parent. The restructure keeps the four newer pins (`gte`). The
recipes move `RestTemplateBuilder` to `org.springframework.boot.restclient` and add `spring-boot-starter-restclient`.
The build fails in `notes-boot` with `package org.springframework.boot.jdbc does not exist` (Boot 4 moved
`DataSourceBuilder` into `spring-boot-jdbc`; case `97fadc4b57`). The replayed fix (`replay/llm-002.json`) adds
`spring-boot-jdbc` WITH `4.1.0` (the fix loop removes that version at once, journal `version_filled` `removed`: a
version an attempt ADDS is never kept when the chain manages it) and CHANGES the two pins: HikariCP `7.1.0 → 7.0.2`
(= the BOM) and h2 `2.5.252 → 2.3.232` (below the BOM). A version an attempt changes on an existing declaration stays,
so these are the versions the fix loop wrote. The build passes.

Then the version tidy (`docs/INTERFACES.md` "v2.1z-cq", `layout.final_version_tidy: any`) plans four rows: HikariCP
`same`, h2 `older`, commons-codec `newer` in both poms. Tidy build 1 (all removed) fails in `notes-core`
(`Base58` does not exist in 1.21.0); the `newer` rows are put back (commit `tidy: newer versions put back`); tidy
build 2 passes: state `partial`, removed = HikariCP and h2, kept = both commons-codec lines. The boot jar carries
`commons-codec-1.23.0`, `HikariCP-7.0.2`, `h2-2.4.240`.

Expected (v2, `expected.json` → `expect`): BUILD SUCCESS, exit 0, 2 LLM calls (the review, the DataSourceBuilder
script), the `version_tidy` / `version_tidy_build` journal events as above, no third tidy build, the final poms (no
version on HikariCP, h2, spring-boot-jdbc; commons-codec 1.23.0 in both) and the boot jar's libraries.

As-is build (JDK 11):

```bash
JAVA_HOME=$JAVA11_HOME mvn -q -DskipTests package
```
