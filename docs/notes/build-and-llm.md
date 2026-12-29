# Maven, OpenRewrite and the LLM client

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### A project's own Maven settings are ignored (2026-11-18).
- **A project's own Maven settings are ignored (2026-11-18).** A company project carried `.mvn/settings.nexus.xml` and a
  `.mvn/maven.config` pointing at it; the builds asked only the Nexus `maven-central` repository and the remediation
  refused the project. The user: "우리도 프로젝트 안에 있는 주소는 무시하도록 하면 안될까? 굳이 해당 설정에 막히는건 좀
  아닌거 같은데". Measured with real Maven 3.9.10 before deciding anything: a `-s` in `.mvn/maven.config` loses to our
  `-s`; a `-gs` there is read as the global settings and merged with ours (the hole); a `-D` there loses to ours. So
  every Maven command passes `-gs <maven home>/conf/settings.xml` beside `-s` (`build.ignore_project_settings`, default
  true), the migration notes it once (flag `project-maven-settings-ignored`, one hand-over line), and
  `remediation.project_maven_config` defaults to `ignore`. The project's file is never edited. **The same evening the
  whole folder went out of the way** (the user: "프로젝트에 .mvn이 있으면 복사파일에는 없앨까? 운영 빌드 되도록만
  맞춰주면 될거같은데 나중에 압축할때 동봉만 해주면 될거같고"): measured first — a JDK 8 `.mvn/jvm.config` stops the
  JVM on JDK 21, a 3.8-style `maven.config` stops Maven 3.9, and `MAVEN_BASEDIR` pointing at an empty folder makes
  Maven read none of it — so nothing is deleted or put back: every Maven child gets `MAVEN_BASEDIR=<empty folder>`
  (`build.ignore_project_mvn`, default true), the `-D` / `-P` options of the project's `maven.config` and
  `-Dmaven.multiModuleProjectDirectory=<project root>` go onto the command line (`with_project_mvn`), flag
  `project-mvn-ignored` and one hand-over line, and `result.zip` holds `.mvn/` byte for byte. Not checked: `mvn.cmd` on
  the company's Windows PC, a temp path with a non-ASCII user name. Lesson worth keeping: before designing around a
  tool's behaviour, run the tool (three five-line experiments decided this design, and one of them overturned the plan
  to "set the folder aside and put it back").

### An LLM answer cannot write under `.mvn/`, and it is told why (2026-12-22, v2.1z-ep).
- **An LLM answer cannot write under `.mvn/`, and it is told why (2026-12-22, v2.1z-ep).** A company run "only kept modifying `.mvn/settings.nexus.xml` and then ended". The builds never read the
  project's `.mvn/` (first entry of this file), but the fix loop's LLM was not told, and the script API refused only
  `.git/` and build output. So for an artifact the repositories do not serve, the LLM edited the project's settings
  file, the build did not change, the attempt was rolled back and the LLM was asked again, up to the per-case cap.
  Now a write to a path with a `.mvn` segment (any depth, any case) is refused for every LLM answer: the script API
  (`script/api.py` `under_mvn`, `MVN_WRITE_REFUSAL`; also deleting or moving a folder that holds one), `<edits>`
  answers and the structure review's edits (they share the check). Reads stay. The API rules sentence of every fix
  request and the review prompt say that the builds read neither `.mvn/` nor any Maven settings file of the
  project, so an artifact the repositories do not serve cannot be fixed there. A refused attempt is `apply_failed`
  and its reason is in the next request, for a refused `<edits>` answer too (it was not, also for `.git/`). The
  port and bean-Java answers cannot reach `.mvn/` (a Java package path; the application class's folder). Shown by a
  real run on the `missing-artifact` fixture with a replayed script that edits the settings file: refused, the file
  byte-identical, the next request carries the reason, the case ends `artifact_not_found`. **Rule: "the build
  ignores this file" and "the fix may edit this file" are two walls; when the first is built, build the second and
  tell the LLM.** Known, not fixed: a Maven settings file outside `.mvn/` can still be edited (the prompt says it
  is not read); the reason is cut at 300 characters in the next request.

- **Follow-up the same day (v2.1z-eq): the same wall for a pom the run left out.** The company's debug log showed
  `depchanges: BATCH/pom.xml does not parse` in the fix loop. `depchanges` reads only poms an attempt changed, so
  the line was evidence that an LLM script had rewritten every `**/pom.xml`, the commented-out one included: an
  edit that cannot change the build, in a file the run promised to leave alone. Such an attempt is now refused
  whole through the fix loop's `edit_guard` (`fixloop.left_out_pom_guard`), the request names the left-out poms
  in "Scope of this run", and every edit-guard refusal shows its sentence in the next request (`run: rejected`).
  The user had asked whether to delete the file: no, the build never read it. **Rule: a debug line of a reader
  that looks only at changed files is evidence of a change; ask who changed the file before silencing the line.**

### Real-LLM runs
- Real-LLM runs: provider `company` is the default (`config/default.yml`): `requests.post(LLM_BASE_URL,
  headers={Authorization: Bearer LLM_API_KEY}, json={model, messages, need_origin}, timeout)` in
  `sbmig/fix/company.py`; URL / key / model / `LLM_RESPONSE_PATH` / `LLM_RECORD_DIR` come from `.env` (git-ignored; read
  from the package folder and the cwd up to the git root, nearest first — the company keeps sbmig under `src/migration-agent/`,
  read by `load_config`, shell variables win) — no yml profile, no LangChain, no httpx knobs (the user asked for
  this after 503s on the gateway; keep it this simple). `sbmig llm-probe` (and `--bare`) prints the exact request,
  proxies and response. `config/llm-anthropic.yml` remains for Anthropic validation runs. Keys never go into yml.
  **v2.1z-m (2026-11-04)**: the company's GPT agent gateway is `llm.gateway: agent` (`LLM_GATEWAY`): the payload is
  `{model: <LLM_ASSET_ID>, messages, stream: false, async: false, params: {role: <LLM_MODEL / LLM_ESCALATION_MODEL>},
  trace_id, max_tokens, temperature; session_id only to continue a session}` — the role names (`build_error_fixer`, `escalation_fixer`) are what the
  gateway maps to its models (gpt-5.5 / gpt-5.6-sol); `LLM_TOKEN_URL` + `LLM_APP_TOKEN` (else `LLM_API_KEY`) drive the
  token exchange (`TokenManager`: refreshed 5 min before expiry, once more after a 401). No `thread_id` until confirmed;
  no `session_id` is sent either (v2.1z-n) — the gateway creates one and returns it (`LLMResponse.session_id`). An EOL-library
  replacement by project code (Spring Mobile) is a `<no_script>` + `<edits>` answer capped by `script.max_edit_tries_per_case` (4),
  recorded as edits, never a stored script; obsolete Spring artifacts (spring-dao …) are removed, never version-pinned.
  **v2.1z-o:** `thread_id` is deprecated (never sent); a call that passes `metadata["session_id"]` continues that gateway session,
  one without it opens a new one — the case-thread increment's transport (`FixAttempt.llm_session_id` keeps the id; the mode
  itself waits for the company's answers on delta-vs-history, TTL and billing). **v2.1z-p (same night):** the session
  remembers the system prompt and earlier turns → `llm.case_thread: true` makes a case's augments continue the base attempt's
  session with the delta only (`LLMFixer.build_thread_turn`), context / feedback rounds send one message in the session, a
  rejected continuation falls back to the full prompt; every turn logs `sent chars → prompt_tokens` (billing is undocumented —
  measure it). Default off; the replay fixtures run stateless as before. **v2.1z-x (2026-11-05):** an open session cannot
  change its model (user) → the model a session runs on travels with its id (`ScriptProposal.session_model` →
  `FixAttempt.llm_session_model` → `ScriptBase.session_model`) and an augment continues the base session only on the same
  model; the escalation rung (third ask / stall) and the way back open a new session with the full prompt.

### An as-is version of the company parent that the repository does not have (v2.1z-ag, company run 2026-11-11)
- **An as-is version of the company parent that the repository does not have (v2.1z-ag, company run 2026-11-11)**: the
  transform runs OpenRewrite on the AS-IS poms; a project that already uses the company parent's g:a (or an alias) at another
  version Nexus lacks (`…:1.0.0-SNAPSHOT`) used to abort `aborted:parent-not-found` because the checks compared only g:a
  (`_check_parent_in_rewrite`, `BuildFixLoop._parent_abort`). Now `sbmig/restructure/asis_parent.py` sorts the missing parent:
  configured version → abort (the message names both facts); another version / alias → set the configured coordinates in the
  `<parent>` (text-preserving), commit, journal `asis_parent_aligned`, flag `asis-parent-aligned`, one Handover line, OpenRewrite
  once more — and the zero-LLM pre-try `sbmig-parent` in the build loop; a foreign parent → continue with flag
  `rewrite-skipped-asis-parent`. Switch `openrewrite.unresolvable_asis_parent: align | continue | abort` (default align).
  Fixture `boot-asis-parent-unpublished`.

### Maven's HTTP repository blocker and the company settings.xml (v2.1z-ah; the settings shape corrected 2026-11-12 from the user's reading of the file)
- **Maven's HTTP repository blocker and the company settings.xml (v2.1z-ah; the settings shape corrected 2026-11-12 from the
  user's reading of the file)**: Maven ≥ 3.8.1 ships the blocked mirror `maven-default-http-blocker` (`external:http:*`,
  `http://0.0.0.0/`) in `<maven home>/conf/settings.xml`. The company settings.xml REDEFINES that id as an ordinary mirror
  (`external:http:*`, the release repository's URL, `<blocked>false</blocked>`; a second entry with another id and a `mirrorOf`
  that matches nothing is inert; `central` is mirrored to Maven Central). Nothing is blocked there, but every `http://`
  repository that `mirrorOf` covers is answered by the release repository: the snapshots / public repositories of the
  `<repositories>` block were never asked, so the as-is parent SNAPSHOT was missing — even the copy in `.m2`, because Maven ties
  a cached file to the repository id it came from. A mirror's `<url>` is where requests go, not an allow list; Maven takes the
  first matching mirror (exact id, then patterns in order). The user's fix, which made the run pass on the company PC with the
  code from before v2.1z-ag: `,!<repository id>` for the other repositories in that mirror's `mirrorOf` (PC settings.xml AND
  the pods' `/data/.m2/settings.xml`, whose source is ConfigMap `sbmig-config`). **The id `maven-default-http-blocker` in a Maven message is therefore
  no evidence of blocking** (`Could not find artifact … in maven-default-http-blocker (<real URL>)` is an ordinary miss with
  such settings): `http_blocker_hit` needs `Blocked mirror for repositories` or the blocker address `http://0.0.0.0`. sbmig
  never edits settings; it passes `-s` only when `build.settings_file` is set. A real `Blocked mirror for repositories` is its
  own environment abort: `attn=infra:http-blocked,aborted:http-blocked`, journal `maven_http_blocked`, a
  Handover line naming the repository, the settings file and the fix; no parent alignment / pre-try / retry / LLM runs for it; a
  preflight WARNING `maven_http_blocker_active` when the settings already route an http repository to a blocking mirror.

### The recipe run survives a project that does not build on JDK 21 as uploaded (2026-12-01, v2.1z-cr).
- **The recipe run survives a project that does not build on JDK 21 as uploaded (2026-12-01, v2.1z-cr).** A company
  multi-module Boot project kept Springfox, Hystrix and half of Jackson because the whole OpenRewrite run had
  failed twice ("RunNoFork까지 실패했어"): `rewrite:run` forks the lifecycle and fails in compile, and
  `runNoFork` cannot resolve a SIBLING MODULE that was never built. That hit every multi-module project that
  does not compile on JDK 21 as uploaded (a removed JDK API, old Lombok, `<source>1.5</source>`), silently
  turning the migration into fix-loop handwork. Now a ladder (`sbmig/rewrite/runner.py`, `ladder.py`,
  `openrewrite.ladder`): `forked` → `tolerant` (`-Dmaven.compiler.failOnError=false`) → `skipped` (the failing
  plugin's skip property, table `knowledge/rewrite/skip_properties.yml`, 15 plugins each verified by a run) →
  `nofork` (plain, as before) → `nofork-stubs` (reactor modules the local repository lacks, staged in
  `<run dir>/rewrite-repo` with `-Dmaven.repo.local.tail`, Maven 3.9+). Rules that are easy to break: (1) the
  properties belong to the RECIPE run only: never to a build, the fix loop, the tidy or the remediation; (2) the
  shared local repository is never written; (3) the last rung never does worse than the old code: the plain
  `runNoFork` runs first and a module the repository holds is never staged (the review found an empty stub hiding
  a sibling's real jar); (4) the failing plugin is read from Maven's `Failed to execute goal` line, never from a
  word in an error text. `RewriteResult.rung / tolerated / tried`; operators: `agent-doc/17-recipe-run-ladder.md`.
  Fixtures `boot2-multi-nocompile` (new), `msa-shared-lib` and `enforcer-java8-werror` (converted now). Beside
  it: `mvn.local_repo_path` had read the commented example path out of Maven's stock settings. **Measured facts
  worth keeping:** `failOnError=false` also gets past `Source option 5 is no longer supported` but not past a
  javac crash (old Lombok) or `release 5`; `maven.antrun.skip` works on antrun 1.7, 1.8 and 3.1; Maven 3.8
  ignores the tail property and downloads everything into the private folder; OpenRewrite changes NOTHING in a
  project that an enclosing git repository ignores (a scratch copy under `out/` needs its own `git init`).
  **Next, with its input known from the new fixture:** after a full recipe run Hystrix is `@CircuitBreaker`
  without the AOP starter and without a `Throwable` in the fallback, `spring-cloud-sleuth-zipkin` stays as a
  management entry with no tracing bridge (target `spring-boot-starter-zipkin`), and a reactor gets no springdoc
  dependency: the user wants these finished by the fix loop too ("레시피로만 판단말고 LLM에서도 변환을 시도해야"),
  and two advisory sentences are false for such a run.

### The project as uploaded is built with the JDK it was written for, and "it compiled" is read from the build's own output (2026-12-03, v2.1z-dc).
- **The project as uploaded is built with the JDK it was written for, and "it compiled" is read from the
  build's own output (2026-12-03, v2.1z-dc).** The JDK 21 compiler refuses source 6 and 7, so the two steps
  that build the project AS UPLOADED (the packaging check's listing, v2.1z-cv; the proof of the layout
  normalisation, v2.1z-da) compiled nothing for such projects: the comparison held no class and said `ok`,
  and the project was never normalised. The user: "JDK 8을 넣는건 될텐데". Now `build.asis_java_home`
  (default null; `/opt/java8`, Corretto 8, in the image and switched on in manifests 40, 80 and 81) names a
  JDK used ONLY for those two builds; every other Maven call stays on the migration's JDK. Contract
  `docs/INTERFACES.md` "v2.1z-dc", code `sbmig/build/asis_jdk.py`, `normalize_step.compile_verdict`,
  `normalize.compile_facts`. Rules that are easy to break:
  (1) **With the setting null every output is the one of before** (seven fixtures in each review pass), except
  what rule 3 corrects on purpose. The extra JDK never reaches another Maven call (checked with a recording
  `mvn` wrapper, also for a second run in the same process).
  (2) **The as-is JDK's build is taken only when it compiled, and that is read from facts, not from wording.**
  The build runs with the tolerant compiler flag, so Maven's exit code says nothing. A module with Java
  sources whose own OUTPUT FOLDER (the effective pom's, every compile execution's) holds no class file did
  not compile; a compile error anywhere in the build log (read whole, as a stream: a 500 MB log takes two
  seconds) says so too. Not taken = the copy is made again and the builds on the migration's JDK follow, a
  WARNING and one English report line name it.
  (3) **A check that compared nothing is never `ok`** (the rule of v2.1z-cv, broken since then for a build that
  compiled nothing): an empty listing is `unknown`; when the build did not compile, the classes are not
  compared and both reports say that, with both JDKs when both failed and the first error of the as-is JDK
  ("Source option 6 is no longer supported" from JDK 21 tells an owner nothing).
  (4) **Three facts are kept apart, each with a sentence of its own:** a compile error in the log; no class
  file in a module's output folder; classes that were compiled but are not in the artifacts the listing
  reads (a WAR with `packagingExcludes` and `attachClasses`). The third is a fact about packaging, never
  "did not compile", and none of them is printed as a "first error".
  (5) A requester's guide never names a setting (`build.asis_java_home` is the operator's); a failed proof
  build is told in a fixed sentence (the plugin and goal, capped), never Maven's line or a server path.
  (6) The manifests carry the setting in all three files or in none (the env pins refuse a Job otherwise).
  For the company: the Corretto mirror needs `java-1.8.0-amazon-corretto-jdk_8.514.01-1_amd64.deb` under
  `8.514.01.1/`, then rebuild the image and re-apply 40. Not built on purpose: raising `source` / `target`
  in the copy when no JDK 8 is configured.
  **Lessons:** the decision "did the original build compile" was written four times. Maven's exit code (the
  tolerant flag makes it 0); the wording of the log (a 4 MB head missed an error at line 60,057, and
  `-Werror` has other words); the classes in the artifacts (a WAR that attaches its classes, a jar inside
  an EAR and a module no aggregator lists were all told "did not compile", in the requester's guide); and
  at last the class files where the compiler writes them. Each proxy was wrong in BOTH directions before
  the fact itself was read. A partial read must never mean "no error", and a reviewer asked for the
  opposite failure of the one just fixed finds it.

- Follow-up 2026-12-22 (v2.1z-eu): when the as-is JDK's build made the artifact but did not compile, its listing
  is put aside only for a build of the migration's JDK that compiled. If that one fails or does not compile either,
  the as-is JDK's listing is the one used (the project's own plugin versions, no adjustment), and the proof build
  on that JDK is taken although it does not compile. A listing made by a second or later build in the same copy is
  checked for the war plugin's `deleting outdated resource` line and marked `outdated_deleted`.

### First real cluster projects, 2026-11-19 (v2.1z-ax / ay / az)
- **First real cluster projects, 2026-11-19 (v2.1z-ax / ay / az)** — three things the fixtures never had.
  (1) **A library uploaded without its pom** (an in-house jar in the releases repository): Maven asks every repository
  for the pom; "not found" everywhere is a warning, but ONE repository answering with an error (the Central proxy of a
  closed network gives 502 for a path it never cached) stops the build with `Failed to read artifact descriptor` /
  `Could not transfer artifact G:A:pom:V from/to …`, intermittently (Maven re-asks about a missing pom about once a
  day, and does not cache a transfer error). A pom file in the local repository ends it. `sbmig/build/pomless.py`
  (`build.pomless_stub`, default on): proof first (jar obtainable, pom obtainable nowhere: `RepositoryLookup.file_answers`),
  then a minimal pom with a marker comment in the pod's own local repository (slots have separate ones), the same
  command again; wrapped around every Maven call that resolves dependencies; a later run that builds on such a file is
  told too (`pomless_stub_used`). The user's alternative, a system-scoped jar in the project pom, was rejected: not
  packaged into the WAR, and it changes the project. (2) **A pom whose Korean text is MS949 under a UTF-8 header (or
  none)**: Maven builds it without a warning; lxml raises `OSError` (the remediation refused the project with 「읽을 수
  없는 pom」); OpenRewrite cannot parse it and the whole recipe run fails — which the run used to pass over in silence
  (`exit=0 build=ok`, nothing converted). Now: the remediation reads poms with the migration's one decoding rule
  (`pom_encoding`) and edits byte-true; before the first OpenRewrite run such a pom is made consistent
  (`sbmig/restructure/pom_charset.py`: declaration → `EUC-KR` when the bytes are strict EUC-KR, else saved as UTF-8,
  because the plugin writes replacement characters over MS949-only syllables; `layout.legacy_context.correct_pom_encoding`);
  a failed conversion sets `rewrite-failed`, is the first hand-over line, and a conversion-only (framework) run whose
  conversion failed is not a success even when its build passes (`exit=2 build=ok`). The standard library's XML parser
  refuses a multi-byte declaration on bytes: decode with `pom_encoding` first, everywhere. (3) **Page**: a run a person
  stopped is orange (`user_stop`; "너무 빨가니까 문제 투성이 에이전트 같아"), 「지난 실행」 lists three days with the line
  「최근 3일 내에 등록한 프로젝트만 보입니다.」 and 「이전 실행 보기」 for older results (`GET /api/runs?days=`).
  Lessons: (a) "the tool I wrapped tolerates X" must be measured for EVERY tool in the chain — Maven, the rewrite
  plugin, lxml and the standard parser disagreed about one pom in four different ways; (b) a step that fails and lets
  the run go on must own a flag and a first line in the report on the day it is written, not when a user finds it;
  (c) an operator command I hand out (the manual stub pom) must be checked against the deployment's layout: there are
  three local repositories, my first instructions named one. Contracts: `docs/INTERFACES.md` "v2.1z-ax", "v2.1z-ay",
  "v2.1z-az".

### A missing package in a framework run is answered from the framework's jars (2026-12-28, v2.1z-fp).
- **A missing package in a framework run is answered from the framework's jars (2026-12-28, v2.1z-fp).** A company
  upgrade run ended `blocked:needs_owner` on `package <p> does not exist` although the class is in the framework's core
  jar. The prompt line `managed artifacts under <group>` listed the artifacts of the group id that is a prefix of the
  package name; one of them is managed by a pom and in no repository, the LLM added it, and every attempt was reverted.
  The user: the framework's libraries are few, read their classes and map them. Now `BuildFixLoop._family_index` reads
  the class name lists of the framework's jars (`sbmig/build/fwindex.py`) and `_package_facts` names the artifact that
  holds the package, or says that none does and where the class is now. **Rule: a coordinate offered to the LLM is read
  from a jar, not derived from a name.** What not to do: (1) do not bring the guessed line back beside a fact; a list
  with one wrong artifact is what the LLM picks from. (2) Do not key a candidate on the group id or the artifactId
  alone: the company repository holds one artifactId under many group ids. (3) Do not say "do not add a dependency" for
  a package the project itself or a bundled jar holds. (4) In an upgraded run the as-is version of a framework artifact
  is the OLD line: the version filled for one comes from the jar that was read (`_family_version`), never from the
  resolver's as-is step. (5) A jar's common package counts as the framework's namespace only with three or more
  segments (`ROOT_MIN_SEGMENTS`): a two-segment prefix is the company's and would tell the LLM not to add the
  company's other libraries. (6) After an upgrade the index answers for the upgraded line: a jar of the same
  artifactId under another group id is not offered once the official one was read (`docs/INTERFACES.md` "v2.1z-fr").
  The guess is still what every other package and every other run gets.

### The artifact that holds a missing framework package is added by sbmig, in every run (2026-12-29, v2.1z-fz).
- **The artifact that holds a missing framework package is added by sbmig, in every run (2026-12-29, v2.1z-fz).** After
  v2.1z-fp the user saw the LLM still add a framework artifact made up from the package name. Which run it was is not
  known; the code had two holes: the index existed only in a framework run, and the LLM still wrote the edit. Now the
  pre-try `sbmig-framework-artifact` writes it, and a full or converted run reads the jars of `upgrade.group_id`.
  Contract: `docs/INTERFACES.md` "v2.1z-fz". **Rule: what sbmig has read from a jar it writes itself; a fact in a prompt
  is the second choice.** What not to do: (1) do not say "no framework jar holds package" outside a framework run: there
  the index knows the official group id only. (2) Do not build the index before a case misses a package: it may
  download jars. (3) Do not pair a name with another group id than the official one in such a run: the old versions are
  under the others. (4) What the repository did not have is remembered only for a dependency an attempt of this run added
  and only when the repository answered; a timeout says nothing about the artifact.

### A stored fix script that has only failed is not run again and not extended (2026-12-29, v2.1z-ga).
- **A stored fix script that has only failed is not run again and not extended (2026-12-29, v2.1z-ga).** A company
  project kept getting a dependency the repository does not have, in every run, until the user emptied the KB folder.
  The pick was the newest `unverified` version whatever its record, its failure was handed to the LLM as the script to
  extend, and each extension became the next run's newest version. Now `is_spent` (`sbmig/errors/cases.py`: no run on
  record helped, at least one did not, in any scope) keeps such a version out of every pick, and `plan_script_step`
  asks for a new fix when a reuse that has never helped fails. Contract: `docs/INTERFACES.md` "v2.1z-ga". **Rule: a KB
  shared by many projects cannot be emptied at a deployment, so a bad record is made harmless when it is read, never by
  an edit of the KB.** What not to do: (1) do not read only `successes` / `failures`: they count the version's own
  scope, the other scopes are in `runs`. (2) Do not call a version with nothing on record spent: it has not had its
  try. (3) A version can become spent in the middle of a run; the next one in rank is then the NEXT stored version
  (`script.reuse_versions`), not a first pick (`_ran_ahead`). (4) `sbmig kb cases activate` does not bring a spent
  version back: its record still says that it only failed. (5) The case's `last_solution` is written when a script is
  stored, before it runs: `FileKnowledgeBase.match` gives no such hint while the newest version that is not retired is
  spent, or the prompt of the new fix would describe the failed one.
