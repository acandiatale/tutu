# rootless-profile-modules — no root pom, modules listed only inside profiles (v2.1z-em)

Modelled on the company shape where the upload root holds `APP/`, `DEV/` and `DB/` and **no pom.xml**, and
`APP/pom.xml` lists its modules only inside one profile per environment:

* `APP/pom.xml` — `com.example.profmods:profmods-app`, packaging `pom`, **no main `<modules>`**; profiles `dev` and
  `prod` (neither active by default) each list `../DEV`, `COMMON` and `BATCH`; it is also the `<parent>` of the three
  modules and holds their compiler settings (1.8);
* `DEV/pom.xml` — the WAR `profmods-web` (`<relativePath>../APP/pom.xml</relativePath>`): `Greeting`, a `web.xml`
  that declares nothing but a display name, and `index.html`;
* `APP/COMMON` — jar `profmods-common` (`Names`);
* `APP/BATCH` — jar `profmods-batch` (`Job`, a main class that uses `Names`: it depends on `profmods-common`);
* `DB/schema.sql` — SQL, referenced by no pom.

Before v2.1z-em the intake did not read a profile `<modules>`: `APP/pom.xml` aggregated nothing, every module pom
was a top pom of its own and (BATCH → COMMON being the only link) the generated root listed only `APP/BATCH` and
`APP/COMMON`, leaving `APP` and `DEV` out.

Migration (company layout; `sbmig.e2e.yml` as in `rootless-unlisted-module`):

* intake: `APP/pom.xml` is the only top pom (reach 4); for the run its two profile `<modules>` elements are set
  aside (each replaced by a comment holding it, journal `aggregator_generated` `set_aside`, record
  `logs/profile-modules.json`) and the generated root (`profmods-web-aggregator`, `{name}` `profmods-web` from the
  WAR) lists `APP`, `DEV`, `APP/COMMON`, `APP/BATCH`, so every module is built once whatever profile is active; both
  are in the one intake commit; the Handover line `… listed only inside profiles: APP/pom.xml (dev, prod): DEV,
  APP/COMMON, APP/BATCH — the root aggregator pom lists them too, and while sbmig runs those profile lists are set
  aside, so each module is built once whatever profile is active`; no reactor de-duplication and no note about the profiles;
* the packaging check reads the poms as uploaded (the set-aside lists put back in memory): evidence
  `APP/pom.xml: <module> ../DEV leaves its folder`, 3 as-is artifacts compared, `ok`;
* one OpenRewrite run; the restructure merges everything into `profmods-web-back` (the three classes),
  `profmods-web-front` (`index.html` under `static/`) and `profmods-web-boot` (executable jar, `web.xml` stashed under
  `asis-webinf/`); `APP/` and `DEV/` are gone with their profiles; the generated root stays (it is the
  restructured root), so nothing is put back and the ending finds `APP/pom.xml` gone (journal
  `profile_modules_moved` `gone`); no pom of the result holds a `<profile>` or the set-aside marker, and no line
  warns about profiles at the end; `DB/` stays.

Expected (v2, `expected.json` → `expect`): BUILD SUCCESS, exit 0, **1 LLM call** (the structure review, verdict ok),
no fix script.

As-is build (JDK 8, from the aggregator the owners used, with one of its profiles):

```bash
cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package -Pdev
```
