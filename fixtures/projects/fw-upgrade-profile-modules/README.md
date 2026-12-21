# fw-upgrade-profile-modules — the upgrade way on a tree whose modules are listed only inside profiles (v2.1z-em)

The `fw-upgrade-rootless` project with one change: `APP/pom.xml` (`com.example.ledger:ledger-app`, pom, no parent)
has **no main `<modules>`**; its profiles `dev` and `prod` (neither active by default) each list `BATCH`, `WEB` and
`EAR`. It is still the parent of the three modules. No `pom.xml` at the project root; `DB/`, `STATIC/`, `DEV/`
without a pom. The owners build from `APP/` with `-Pdev` or `-Pprod`.

Run (`framework.mode: upgrade`, reduced scope): intake sets the two profile `<modules>` elements of `APP/pom.xml`
aside for the run (each replaced by a comment holding it; journal `aggregator_generated` `set_aside`) and generates a
temporary root aggregator listing `APP` and the modules only the profiles list (`APP/BATCH`, `APP/WEB`, `APP/EAR`;
`profile_modules`), both in the one intake commit, so every module is built once whatever profile is active. One top
pom: the root is temporary, as in `fw-upgrade-rootless`. The upgrade takes its names from `APP/pom.xml` (the first pom
the root lists): the starter parent 4.1.0, `example-fw.version` 2.0.0 and `java.version` 21 go into `APP/pom.xml`;
`LedgerWebApplication` is generated in `com.example.ledger.boot` (the group of `APP/pom.xml`, not the EAR's
`com.example.ledger.deploy`). Neither the recipe run nor the upgrade changes the set-aside comments. One build passes;
no LLM call. Then the root is removed (commit `finalize: generated root pom removed (APP)`, journal
`aggregator_removed` with the whole list, flag `aggregator-removed`) and, the root being gone, the profile lists are
put back (commit `finalize: profile module lists put back (APP/pom.xml)`, journal `profile_modules_put_back`); the
hand-over line is `no pom.xml at the
project root: sbmig used a temporary root pom listing APP and the modules listed only inside profiles (APP/BATCH,
APP/WEB, APP/EAR) for this run, then removed it and put those profile lists back as they were; the result keeps the
project's own structure, build it from APP as before, with the profile or profiles that list those modules (dev,
prod)`. No root `pom.xml` is delivered; `APP/pom.xml` keeps both profiles with their `<module>` lines as uploaded.

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core 1.0.0 / 2.0.0 into the local repository
cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package -Pdev
```
