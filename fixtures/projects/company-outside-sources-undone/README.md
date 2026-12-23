# company-outside-sources-undone — the normalisation is tried and undone, and the run stops

`company-outside-sources` with one more antrun task: `<jar destfile="${project.build.directory}/billing-config.jar"
basedir="${DIR_CONFIG}"/>` builds a second archive next to the WAR. The normalised tree has no such task, so the as-is
build of that tree leaves no `billing-config.jar`: the proof fails (`lost: deliverable billing-config.jar`), the tree goes back to the commit
before, the first as-is listing is put back, and the run stops there (`exit=3`, flags `layout-not-normalized` and
`aborted`, no recipe, no build of the migration, no LLM call); the abort reason names `APP/WEB` and the lost jar. The fixture pins `normalize.keep_differences: 0` in `sbmig.e2e.yml`: with the default
the one lost jar (no class differs) would be kept and named instead. With `normalize.on_failure: continue` the run goes on with the layout as uploaded (`exit=2 build=FAIL`,
`hollow-reactor`): the replay answers the structure review of that run only, the fix step for the antrun error gets no answer.

As-is build: `cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package`.
