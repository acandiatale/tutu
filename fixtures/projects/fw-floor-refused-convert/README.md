# fw-floor-refused-convert fixture (framework project below the supported framework version; refused at intake)

* the `fw-floor-refused` project (artifactId `fwfloorconv`) plus a service XML
  (`src/main/resources/service/order-service.xml`) and an SQL file (`src/main/resources/sql/order.example_sql`)
  copied from `fw-convert-basic`, so the conversion would have work to do
* `sbmig.e2e.yml`: `framework.artifacts: ["example-fw-core"]`, `framework.mode: convert` and
  `framework.min_supported_version: "2"`

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core into the local repository
JAVA_HOME=<a JDK 8 home> \
  mvn -q -DskipTests package
```

## Expected sbmig outcome (asserted by `scripts/e2e.py`, see `expected.json` → `expect`)

Refused at intake, before the conversion replaces the tree and before any Maven call on the project: exit 3, flags
`framework-version-unsupported` and `aborted`, journal `framework_floor` with result `below` and checked `intake`,
then `abort` with the same sentence as `fw-floor-refused`. No `framework_converted` / `framework_convert_skipped`, no
`build_tool`, no `effective_depmgmt`, no `analyze`, no build, 0 LLM calls; the tree is delivered as uploaded (the
service XML still in place, no generated module).
