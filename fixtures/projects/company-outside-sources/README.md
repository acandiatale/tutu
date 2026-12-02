# company-outside-sources — a WAR module that builds from folders outside itself, normalised before the migration

A company layout without a root pom (made-up names, `com.example.billing`): `APP/pom.xml` (`billing-all`, packaging
`pom`) aggregates `WEB` and `EAR`; `APP/BATCH` has a pom no aggregator lists. `APP/WEB/pom.xml` (`billing-web`, `war`)
has no sources of its own:

* a custom `maven-compiler-plugin` execution `compile-dev` compiles `${basedir}/../../DEV/src` (through the chained
  properties `DIR_DEV` / `DIR_SRC`), Maven's own `default-compile` is switched off with `<phase>none</phase>`;
* an antrun execution `assemble-dev` copies `DEV/public_html`, `DEV/config/web` and the settings of `DEV/config` into
  the WAR's work folder and jars the compiled classes into `WEB-INF/lib/billing-dev.jar`;
* `APP/WEB/src/main/webapp/WEB-INF/web.xml` is a module copy that is NOT the `web.xml` of the WAR
  (`DEV/config/web/web.xml` is).

`DEV/build.xml` (an Ant file Maven never calls) and `DEV/billing.jws` are in no artifact.

What the scenario holds (`sbmig.e2e.yml`: the company module layout, the structure review replayed):

* the as-is listing names a project file outside `APP/WEB` for all 16 WAR entries, so the run normalises `APP/WEB`:
  16 files move into `src/main/java`, `src/main/resources` and `src/main/webapp` (the class sources are the files
  under the folder `compile-dev` compiled), the module copy of `web.xml` is replaced (and saved under
  `<run dir>/normalize/replaced/`), the pom loses both executions, the switch that turned `default-compile` off, the
  properties only they used and the two plugin entries left empty (commit `normalize: APP/WEB builds from its own
  folders`);
* the as-is WAR rebuilt from that tree holds the same 16 entries, the classes byte for byte (now in
  `WEB-INF/classes`), and nothing more, so the run analyses and plans once more and migrates the normalised tree:
  `exit=0 build=ok`, flag `layout-normalized`, no `hollow-reactor`, packaging `ok` (16 of 16); the hand-over lines
  name the upload folders the files came from and the result folders they are in, one line per removed execution
  (what the standard build now does, which tasks no longer run), the replaced file, the two files left in `DEV/`
  and the Ant file that names the moved folders; both reports carry the section "Layout normalisation".

The built WAR was started by hand: `/invoice/hello.do`, the JSTL page `/invoice/list.do`, `/index.jsp` and the static
files answer 200.

As-is build: `cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package`.
