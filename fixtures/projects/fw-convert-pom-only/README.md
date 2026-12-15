# fw-convert-pom-only — the conversion way on a tree whose BATCH folder holds only its pom

A framework project in the company shape without a root pom (`docs/INTERFACES.md` "v2.1z-ef"), handled the
conversion way (`framework.mode: convert`, `convert.force: always`: the tree has no service XML and no SQL file).
Made-up names only (`com.example.memo`, stand-in framework `Example`).

As-is tree (the upload root holds `APP/` and `DEV/` and **no `pom.xml`**):

* `DEV/pom.xml`: `com.example.memo:memo-web:1.0.0`, `war`, Java 8, `<sourceDirectory>src</sourceDirectory>`, the core
  stand-in `com.example.fw:example-fw-core` 1.0.0 and `spring-webmvc` 5.3.39; one controller
  `DEV/src/com/example/memo/web/MemoController.java`.
* `APP/BATCH/pom.xml`: `com.example.memo:memo-batch:1.0.0`, `jar`, nothing else; beside it only an Eclipse `.project`
  and an empty `src/main/java` holding a `.gitkeep`. It lists no module, no pom depends on it or names it as parent,
  and it names no build folder: it holds only its pom.

What the run does: `APP/BATCH/pom.xml` is left out of the top poms (two unlinked top poms would refuse the
conversion: "the project has no root pom and 2 separate top poms"), so the generated project takes its names from
`DEV/pom.xml` (project `memoWeb`, package `com.example.memo.memoWeb`). The run names the left-out pom once: flag
`pom-only-left-out`, journal `pom_only_left_out` (way `convert`), the Handover line "APP/BATCH/pom.xml holds only its
pom: nothing to build; not part of this run (the file is left as it is; the generated project does not contain it)"
and the line "Left out (holds only its pom)" in the "Framework conversion" section. The file is never edited.

The as-is tree builds with JDK 8: `cd DEV && JAVA_HOME=<a JDK 8 home> mvn -q -DskipTests package` (after
`fixtures/libs/install.sh`) makes `DEV/target/memo-web-1.0.0.war`; `APP/BATCH` is no part of that build.
