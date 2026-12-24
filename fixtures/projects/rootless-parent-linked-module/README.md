# rootless-parent-linked-module: no root pom, an unlisted pom whose parent is the aggregator

The `rootless-unlisted-module` tree with one difference: **`APP/TOOLS/pom.xml`** (`dup-tools`, jar) names
`APP/pom.xml` as its `<parent>` (no `<relativePath>`: Maven's default `../pom.xml`), and its class `Tool` uses
`javax.servlet.http.HttpServletRequest`. No `<modules>` lists the pom and no module depends on it. It has the shape of
a batch program that is built and run on its own beside the application.

The run changes `APP/pom.xml`, so a child left as uploaded would no longer build. Rule
(`sbmig/analyze/aggregator.py`, `_parent_links`): a top pom whose `<parent>` is a pom file in another top's subtree is
linked to that top like a dependency link. `intake.parent_linked_poms: leave` leaves it out and names it instead.

What a correct run does (`expected.json`):

* intake generates a root pom listing `APP` and `APP/TOOLS` (`dup-aggregator`; the joined pom does not change the
  project's name): journal `aggregator_generated` with `excluded: []` and
  `parent_linked: [[APP/TOOLS/pom.xml, APP/pom.xml]]`
* Handover: `poms no <modules> lists whose parent is in the application (APP/TOOLS/pom.xml (parent APP/pom.xml)): they
  were changed and built together with it …`; no `poms left out of the generated root` line, no flag
  `files-left-in-place`
* the restructure merges `APP/TOOLS` into `dup-back` with the other jars; `Tool` is on `jakarta.servlet`; nothing of
  `APP/` is left
* everything else is the `sibling-aggregator-dup` scenario: BUILD SUCCESS, exit 0, 1 LLM call (the structure review,
  verdict ok), no fix script

As-is build (JDK 8): the application from the aggregator, the tool from its own folder:

```bash
cd APP && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package
cd TOOLS && JAVA_HOME=$JAVA8_HOME mvn -q -DskipTests package
```
