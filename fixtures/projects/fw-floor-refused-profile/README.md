# fw-floor-refused-profile fixture (framework project below the supported framework version; refused at intake after one Maven call)

* the `fw-floor-refused-convert` project (artifactId `fwfloorprof`): the same sources, JSP, service XML and SQL file
* `pom.xml` declares `com.example.fw:example-fw-core` at `${fw.version}` with `<fw.version>1.0.0</fw.version>`; the
  profile `next-framework` sets `fw.version` to 2.0.0 and is activated only by `-DuseNextFramework`, which no build
  passes
* `sbmig.e2e.yml`: `framework.artifacts: ["example-fw-core"]`, `framework.mode: convert` and
  `framework.min_supported_version: "2"`

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core into the local repository
JAVA_HOME=<a JDK 8 home> \
  mvn -q -DskipTests package
```

## Expected sbmig outcome (asserted by `scripts/e2e.py`, see `expected.json` → `expect`)

The pom text cannot refuse (a profile can change the version), so the intake captures the as-is effective pom once into
its own file (journal `effective_depmgmt_floor`, `logs/effective-depmgmt-floor.json`), sees 1.0.0 and refuses before the
conversion replaces the tree: exit 3, flags `framework-version-unsupported` and `aborted`, journal `framework_floor` with
result `below`, checked `intake` and `capture: true`, then `abort`. The found line and the abort reason name the
place as `direct: pom.xml, resolved by Maven` (the pom shows `${fw.version}`, Maven resolved 1.0.0). No `framework_converted`, no ordinary
`effective_depmgmt`, no `analyze`, no build, 0 LLM calls; the tree is delivered as uploaded.
