# company-outside-sources-undone — the normalisation is tried and undone

`company-outside-sources` with one more antrun task: `<jar destfile="${project.build.directory}/billing-config.jar"
basedir="${DIR_CONFIG}"/>` builds a second archive next to the WAR. The normalised tree has no such task, so the as-is
build of that tree leaves no `billing-config.jar`: the proof fails (`lost: deliverable billing-config.jar`), the tree goes back to the commit
before, the first as-is listing is put back, and the run goes on exactly as it did before normalisation existed
(`exit=2 build=FAIL`, `hollow-reactor`, the restructure keeps the custom executions) with the flag
`layout-not-normalized` and one hand-over line. The fixture pins `normalize.keep_differences: 0` in `sbmig.e2e.yml`: with the default
the one lost jar (no class differs) would be kept and named instead. The replay answers the structure review only; the fix step for the antrun error gets no answer (blocked `needs_owner`, as without the normalisation).

As-is build: `cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package`.
