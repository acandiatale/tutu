# rootless-profile-active — no root pom, a default profile Maven switches off (v2.1z-em)

The `rootless-profile-modules` tree with one change in `APP/pom.xml`: profile `dev` (which lists `../DEV`, `COMMON`
and `BATCH`) is `activeByDefault`, `prod` lists the same modules without activation, and a third profile `always`
(`<activation><file><exists>pom.xml</exists></file></activation>`, only a property, no modules) is switched on by
Maven on every JDK. Maven switches a pom's default profiles off when another profile of that pom is active, so in a
build with no `-P` nothing reaches the modules through `APP/pom.xml`.

sbmig needs no prediction of that: for the run the profile `<modules>` elements of `APP/pom.xml` are set aside (each
replaced by a comment holding it) and the generated root lists `APP`, `DEV`, `APP/COMMON`, `APP/BATCH` (journal
`aggregator_generated` with `profile_modules` and `set_aside`), so every module is built once whatever profile is
active. The hand-over line names the profiles (`listed only inside profiles: APP/pom.xml (dev, prod): DEV,
APP/COMMON, APP/BATCH — the root aggregator pom lists them too, and while sbmig runs those profile lists are set
aside, so each module is built once whatever profile is active`). The rest is the `rootless-profile-modules` run: the restructure
merges the modules (the root stays, nothing is put back, `APP/pom.xml` is gone), the final build compiles
them all, no pom of the result holds the set-aside marker; the packaging check reads the poms as uploaded and
is `ok`.

Expected (v2, `expected.json` → `expect`): BUILD SUCCESS, exit 0, **1 LLM call** (the structure review), no fix
script.

As-is build (JDK 8, from the aggregator the owners used, with one of its profiles):

```bash
cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package -Pdev
```
