# XML bean definitions as Java configuration

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### XML bean definitions are rewritten as Java configuration by the LLM (2026-12-10, v2.1z-dv).
- **XML bean definitions are rewritten as Java configuration by the LLM (2026-12-10, v2.1z-dv).** The user,
  2026-12-10: "우리 xml을 자바 코드로 변경해주는걸 현업이 요청했다!! 어쩔 수 없이 해야겠다!!". Asked what exactly, the
  user chose: the Spring bean configuration XML (not `web.xml`, not mapper XML); all three ways a run generates an
  application class that imports XML (the framework upgraded in place, the full migration of an ordinary Spring
  project, the framework conversion); always on (a server setting, `beanjava.enabled`, nothing on the upload
  page). The design is mine. Contract: `docs/INTERFACES.md` "v2.1z-dv"; hand-over reading: `agent-doc/26-xml-beans-to-java.md`.
  **What decided the design** was the measurement of 2026-12-09 (27 one-shot rewrites of real-shaped contexts, each
  result started and compared bean by bean): the strong model was equivalent 18 of 18 times and left 19 of 112
  beans in the XML on its own judgement; the smaller model was right at the first try 4 of 9 times, 4 answers
  did not build and all 4 were repaired by ONE round that showed it the compile errors, and 1 answer built and was
  wrong without a sign (a FactoryBean referenced as `&name` rewritten as a call of its `@Bean` method). A check of
  the definitions by text found nothing real and raised 6 false alarms in 31. Hence: the build is the judge, the
  checks ask the text only what the text decides, a `&` reference stays in the XML by rule, and what a rule cannot
  decide is left where it is.
  **What it is.** One step, `Orchestrator._bean_java`, in `step_finish` directly after the port step and before
  the library completion, only when the last build passed. It takes the application classes THIS RUN generated
  from the flows' own records (never a search by name), surveys the XML files their `@ImportResource` literals
  name (`sbmig/beanjava/survey.py`: literal `classpath:` locations under the class's own module, `<import>`
  followed), asks the LLM once per file for ONE `@Configuration` class plus `<keep-xml>` tags (never XML), checks
  the answer, cuts the moved elements out of the ORIGINAL bytes by spans (`plan_edits`), builds, re-asks a file
  the compiler blamed with its errors, takes a still-blamed file back alone, and commits once
  (`beanjava: XML bean definitions as Java configuration`) or puts everything back. Record `report.bean_java`,
  `<run dir>/beanjava/record.json`, flags `bean-java-applied` / `bean-java-unconfirmed`, LLM role `beanjava`.
  **Rules that are easy to break:** (1) **only a whole passing build keeps the result, and the application is NOT
  started**: every sentence to a reader says "the build passed, start it and check these classes", never
  "verified"; the user was told this before choosing "always on". (2) A gate reason of the "no trace" kind
  (`switch-off`, `not-a-migration`, `no-application`) leaves every output of the run as it was, apart from
  `"bean_java": null` in `report.json` and one journal event; a new early return must keep that. (3) **A bean an
  earlier step told the reader it kept in the XML stays there** (`kept-by-run`, `upgrade.bean_java_pinned`: the
  upgrade's `DATASOURCE_KEPT`, `CORE_BEAN_KEPT`, `PLACEHOLDER_KEPT`, `TX_MANAGERS` items): a new item code that
  names a bean as kept must be added to the pinned codes, or its sentence becomes false after the step. (4) **The
  flows' records are corrected in ONE place**, at the end of the step (`after_bean_java` in `sbmig/loop/upgrade.py`,
  `convert.py`, `layout_facts.py`); the renderers read them and recompute nothing. Only `XML_BEANS_KEPT` items go
  with a deleted file; every other item stays and the reports word its place as the original file. (5) The
  packaging check counts a file the step deleted as `accounted` (`moved-to-java`), never as missing; the origin
  is taken BEFORE the delete. A step that deletes project files must tell every later check that follows files.
  (6) A file that was not asked is never edited, with one exception: a file that only imports (`nothing-offered`)
  loses the `<import>` of a deleted file and goes itself when nothing is left; without it the commonest shape (a
  root of imports) would keep a row of empty files. (7) No value of a project file and no text the model wrote in
  a record, a log line above DEBUG, a flag or a journal event; an XML whose masked form differs from its text in
  a way the pieces cannot account for is never sent (`not-checked-for-secrets`). (8) A correct answer must never
  be refused for style: every new check needs the correct answers in several styles as tests beside it.
  (9) Existing fixtures pin `beanjava.enabled: false` (they show the run without the step); the step is shown by
  its own three fixtures. **Process lessons:** three implementers stopped minutes after their start were woken
  again by a message another agent addressed to their old names, and one overwrote a file of its replacement:
  a brief names the agent's teammates, and replaced agents are told to answer nothing. The implementers were
  told to ask the code graph before reading files (`out/scratch/codegraph/q.sh`): whole-file reads fell to almost
  none, while half of their searches were still `grep` for definitions the graph answers.
  **Rules added by the reviews and the real-model runs (same day):** (10) **A sentence of the system prompt is
  behaviour.** Rule 2 once said of destroy methods "(none where the XML has none)", and the smaller model wrote
  `destroyMethod = ""` on a bean whose class implements `AutoCloseable`: Spring closes such an XML bean without
  any `destroy-method`, `@Bean` infers a public `close()` / `shutdown()` on its own, and `destroyMethod = ""`
  stops both (`tests/beanjava/test_integration_start.py` starts AND stops original and result and compares the
  calls; a start-up comparison alone never sees this). The first correction ended "when it cannot be told, keep
  the bean", and the same model then kept every bean of a class from a jar, the framework's DAO and transaction
  manager it had moved before. A change of the prompt is measured with a real model, on files that hold library
  classes, before it is believed. (11) **The checks guard against mistakes; they are no sandbox**, and a correct
  answer refused costs a call and can end the file `answer-rejected`: names are read from declarations
  (`bean-extra`, `bean-missing`; a constant of the answer is resolved), `attribute-lost` is a mention check,
  `destroy-lost` fires only for a class whose own source implements `AutoCloseable` / `Closeable`. What the text
  cannot decide is a documented limit (`docs/INTERFACES.md` "v2.1z-dv" part 8), not a looser check. (12) **The
  shared prompt mask was widened for this step** (`sbmig/fix/prompt_mask.py`: `<prop>` values, `K=V` lines,
  `;`-separated parts, a literal whose property name contains a secret word, a property named `key`), which also
  changes what the fix loop and the port send; this step sends no comment text at all. An unnamed literal
  `<constructor-arg value>` cannot be judged. (13) **A reason is a sentence to a reader**: `nothing-to-ask`
  (nobody was asked) is not `nothing-accepted`; `answer-rejected` and `build-blamed` give no count of tries;
  after `unconfirmed` every touched row is `unknown` / `rollback-failed` and nothing says "taken back"; a count an
  earlier step recorded (`beans_kept`) stays as recorded and is labelled "before the move", an approximation is
  never shown; a note an earlier step wrote is qualified when the report is rendered, never rewritten. (14)
  **What the model is not told, it keeps or guesses.** Project classes are looked for in each module's source
  folder as its pom names it (`build/sourceDirectory`, else `src/main/java`; v2.1z-ea: the literal alone gave
  "none found" on a pom that sets `sourceDirectory`), and a location the step could not resolve is named when it
  is a plain name (English report always, Korean when `applied`; anything else is only counted,
  `unresolved_unnamed`; v2.1z-ea). Signatures are given for project classes only
  (constructors, setters, `extends` / `implements`, a public `close()` / `shutdown()`, factory methods also of
  inner beans, the facts of the type a factory method produces). A bean of a class from a jar is moved without a
  `destroyMethod`, or kept when a setter's parameter type is needed (2 of 4 asks kept the framework's DAO, the
  other 2 moved it through an untyped lookup). Signatures read from jars are not built; the user decides after
  real projects. (15) A path one accepted answer writes is told to the next ask and a collision is asked once
  more (`path-taken`); the plan's guard is only a backstop.
  **Verification (2026-12-10).** The three fixtures on real Maven (`scripts/e2e.py`), all `applied`:
  `fw-upgrade-beanjava` `exit=0 build=ok unresolved=0 blocked=0 open=0 resolved=0 llm=2 attn=tests-not-compiled
  scope=jdk-jakarta`, `fw-convert-beanjava` `exit=0 build=ok … resolved=7 llm=4 … review=ok`,
  `spring-xml-beanjava` `exit=0 build=ok … resolved=12 llm=3 … review=ok` (packaging check: page as-is 3,
  missing 0, accounted 3). The tree before the step and the result were started for each: 180 and 181, 223 and
  225, 285 and 287 beans, the only new ones the generated configuration classes, every other bean with the same
  class, aliases, references and values. Seven older fixtures reach the step with the switch on and keep their
  expectations: two `skipped` (`build-not-passed`), three `not-applied` (`nothing-to-ask`), two without a trace;
  fourteen pin the switch off, three of them shown unchanged on real Maven. Two offline reviews by one agent who
  ran the real modules with a scripted LLM and build (14 findings, then 6): fixed, or limits. **Real models, 47
  calls** (36 to the smaller, 11 to the stronger one) through a tier-1 adapter under `out/`: 28 first asks, every
  answer accepted at once, no finding, no false refusal, the three fixtures and nine sample files started with
  equal beans, and the one shutdown difference of rule 10; 27 answers stored the day before went through the
  checks: 17 refused, each rightly (they moved namespace elements and imports the survey keeps); four answers
  damaged on purpose were each named correctly and repaired at the second ask; after the prompt corrections the
  lifecycle beans, the library-class beans and the `factory-method` beans were moved with equal start-up and
  shutdown. A call took 12 to 14 s (median), about 2,800 tokens in and 1,500 out.
  **More process lessons:** an implementer who picks tests with `q.sh tests --diff --only <own files>` cannot see
  a test that reads `fixtures/` as text (the jar-name table): one miss here, caught by the PM's whole suite.
  `tests/web/test_worker_review_fixes.py::test_sigterm…` waits 30 s for a child process and fails when the suite
  runs beside Maven runs: the last suite of an increment runs alone.

### XML elements with an exact Java form move by rule, and one staying line keeps a whole file (2026-12-24, v2.1z-fj).
- **XML elements with an exact Java form move by rule, and one staying line keeps a whole file (2026-12-24, v2.1z-fj).**
  The user: "importResource를 최대한 없애는 방향으로 추가 진행 가능할까?". Contract: `docs/INTERFACES.md` "v2.1z-fj";
  hand-over `agent-doc/34-xml-elements-by-rule.md`.
  **What it is.** `sbmig/beanjava/elements.py`: an `<alias>` whose target lies outside its file,
  `context:annotation-config`, `context:component-scan` and `aop:aspectj-autoproxy` get a Java form by rule (an
  aliases class that is an `ImportBeanDefinitionRegistrar`, nothing, `@ComponentScan`, `@EnableAspectJAutoProxy`) on
  the file's one configuration class; the model, the prompt and the answer checks do not know.
  **Rules.** (1) **Ask what really stays before designing**: I expected `component-scan` to be what kept the files;
  the user's check (`script.md` 15) on a real run showed three beans moved and ONE `<alias>` left, written by the
  upgrade itself. The design changed order the same hour. A count of stay reasons from a real run is worth more than
  a guess about typical XML. (2) **One staying element keeps the file and its `@ImportResource`**: a step that
  reduces files is measured by files deleted, not by beans moved. (3) **A rule moves only what has the same meaning
  attribute by attribute**: anything unlisted (attribute, child, placeholder, padded value, a class whose literal may
  not compile) means "stays"; a rule never guesses. (4) **An alias is registered while definitions load**
  (`ImportBeanDefinitionRegistrar`), not by a `@Bean` method (a second bean of the type) and not by a factory
  post-processor (too late for other post-processors). (5) Rule elements keep `offered=False`: a change of what the
  model is shown is behaviour and needs a real-model measurement, a change beside it does not. (6) A shortened XML
  copied from another path must be handed to the packaging check with its origin, or it reads as missing content.
  (7) `tx:annotation-driven` is NOT in the set: the XML finds the manager by name, the annotation by type.
  **Verification.** START tests in original and result for every row; five bean fixtures on real Maven; the
  upgrade's alias on real Maven on a scratch copy only; a loop test with a scripted build pins it.

### Scheduled jobs in the XML move by rule, as the objects the parser builds (2026-12-29, v2.1z-gc).
- **Scheduled jobs in the XML move by rule, as the objects the parser builds (2026-12-29, v2.1z-gc).** The user, after a
  company upgrade left an XML with only `task:` elements: "스케쥴러 기능은 구현하자". Contract: `docs/INTERFACES.md` "v2.1z-gc".
  **What it is.** `task:scheduler` and `task:scheduled-tasks` become `@Bean` methods of a class `<Target>Scheduling` beside
  the configuration class (`elements.scheduling_source`).
  **Rules.** (1) **Read the parser in the target's jar, not the documentation**: the bytecode showed what no guide says, both
  interval kinds are a plain `IntervalTask`, the registrar is never lazy, the scheduler has the infrastructure role.
  `@EnableScheduling` / `@Scheduled` would be another mechanism, not the same objects. (2) **`@Bean` methods never go into the
  configuration class**: it can be the model's text, where only annotation lines are inserted. The scan finds the class
  beside it, so no `@Import` is needed. (3) **An XML reference is `getBean(name)` plus `registerDependentBean`**: a parameter
  with `@Qualifier` resolves by type and qualifier, and without the dependency the shutdown order is luck. (4) **An XML
  definition wins over a Java one of the same name**, so a scheduler whose name a second element defines stays. (5) One job
  that cannot move keeps its whole list: a list split over XML and Java would be two registrars.
  **Verification.** START tests in original and result for cron, fixed-delay and fixed-rate, with and without a scheduler,
  comparing the registrar's tasks and the thread a job runs on; loop tests with a scripted build. No fixture project.
