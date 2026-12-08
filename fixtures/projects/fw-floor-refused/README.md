# fw-floor-refused fixture (framework project below the supported framework version; refused at analysis)

* `packaging` war, Java 8, no `<parent>`; declares the framework core stand-in `com.example.fw:example-fw-core:1.0.0`
  (`fixtures/libs/example-fw`, installed by `fixtures/libs/install.sh`) and `javax.servlet:javax.servlet-api` 3.1.0
  `provided`
* the same sources and JSP as `fw-parent`
* `sbmig.e2e.yml`: `framework.artifacts: ["example-fw-core"]` and `framework.min_supported_version: "2"` (the
  stand-ins are `1.0.0` and `2.0.0`); the framework mode is left as configured (on the local e2e server without
  `upgrade.min_version` the run is `reduced`)

## Build as-is

```bash
fixtures/libs/install.sh            # once: example-fw-core into the local repository
JAVA_HOME=<a JDK 8 home> \
  mvn -q -DskipTests package
```

## Expected sbmig outcome (asserted by `scripts/e2e.py`, see `expected.json` → `expect`)

Refused at analysis, after the framework evidence is complete: exit 3, flags `framework-version-unsupported` and
`aborted`, journal `framework_floor` with result `below`, checked `analysis`, lowest `1.0.0` and the item
`com.example.fw:example-fw-core 1.0.0 (direct: pom.xml)`, then `abort` with the sentence that names the framework
(`Example`), the version found and the supported version. The Handover's first line lists the item. The run
is not marked a framework run: no `framework-project` flag, no `framework_project` event, no framework block, no
`scope=`. 0 LLM calls, no
plan, no recipe run, no build; the project is delivered as uploaded (the framework still at 1.0.0, the sources on
javax). The counterpart refused at intake in mode `convert` is `fw-floor-refused-convert`.
