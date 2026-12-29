# Framework projects: detection, reduced scope, floor

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### Framework projects (v2.1z-ak, 2026-11-15)
- **Framework projects (v2.1z-ak, 2026-11-15)**: the user — a project that has the in-house framework's core artifact
  among its dependencies gets "jdk, jakarta 업그레이드만 하고 빌드하고 취약점 점검만 하는 방식"; the artifact may be declared
  directly or sit in a parent pom; decisions the same day: the fix loop runs ("jakarta 때문에 수정루프는 돌아야할거야"), the
  framework's own version is kept ("그대로 두자"), a transitive-only presence is checked too (the user was unsure whether
  it exists; it is treated like a declared one and can be switched to `note`). The real artifact name is a company
  coordinate: never in the repo — the company writes `framework: {artifacts: ["<artifactId>"]}` into its
  `config/artifacts.yml` (baked into the image → rebuild). Empty list = check off. `sbmig/analyze/framework.py` looks in
  four places (direct declaration in a project pom; inherited from a parent pom outside the project, read from the as-is
  effective pom of intake; a bundled jar no pom declares; `dependency:tree`, one more Maven call, only when the first
  three found nothing) → `ProjectProfile.framework` (`FrameworkUse`: evidence, `unchecked`, `scope`), flag
  `framework-project`, journal `framework_project` / `framework_check`, a Korean Handover line. Scope `jdk-jakarta`
  (`MigrationPlan.scope`): plan = `transform.rewrite` (the jdk21 + jakarta sets only) → `transform.jsp_jakarta` (the JSP
  rename, run by the orchestrator, not the restructurer) → `verify.build` + fix loop → the chained remediation; no
  restructure, no structure review, the parent pom is never aligned or replaced (an unresolvable parent aborts
  `aborted:parent-not-found`). The fix loop of such a run takes its version facts from the project's own chain (the
  as-is capture stands for the "parent chain"; never the company chain or the target Boot BOM), never touches a framework
  artifact's version (protected keys, pre-tries skip it, `_framework_guard` rolls back an attempt that changes it or a
  `<parent>`), blocks a javax-era library that is the framework itself (owner must ship a jakarta build), and the prompt
  has a reduced-scope system text + the section "Scope of this run". Remediation: in-house group `framework`
  (`remediation.inhouse_groups`, patterns via `InhouseKeys`) — the framework and what it brings are never proposed.
  `SBMIG-RESULT … scope=jdk-jakarta`; report block 사내 프레임워크 프로젝트; the page labels the run and shows 재구성 /
  구조 검토 as 하지 않음. Switches: `framework.scope: jdk-jakarta | full`, `framework.transitive: apply | note | off`,
  `framework.recipe_sets` (default `[jdk21, jakarta]`: the standard jakarta recipe ends on Jakarta EE 9 / servlet 5.0;
  `servlet_jakarta_10` adds the Servlet 6 removals — the company's call, depends on the Tomcat line).
  **What the real-Maven e2e found (the unit tests had not)**: a reduced run has no restructure, so the two corrections
  the restructure makes for what the UPGRADE itself breaks were missing — (1) the jakarta recipe turns
  `javax.servlet-api provided` into `jakarta.servlet-api compile` (servlet API inside the WAR) → the as-is `provided`
  scopes are restored after the rewrite (`sbmig/restructure/scope_restore.py`); (2) javac's default source encoding is
  UTF-8 since JDK 18 and OpenRewrite skips a file it cannot decode (an MS949 file kept its javax imports) →
  `project.build.sourceEncoding` is written BEFORE OpenRewrite (`sbmig/restructure/source_encoding.py`; the full flow
  still writes it after the rewrite — same skip there, not changed in this round); and the report claimed "Spring Boot
  4.1.0" for a non-Boot project (target fallback). Commit order of a reduced run: `transform: source encodings written`
  → `rewrite: transform.rewrite` → `transform: as-is provided scopes restored` → `transform: JSP javax → jakarta`; the
  corrections are error-list entries with `seen = transform`. Lesson: when a flow skips a stage, list what that stage
  repairs and sort it by cause (the upgrade vs the parent swap) before calling the flow done.
  Fixtures `fw-direct` (MS949 source), `fw-parent`, `fw-transitive` (`servlet_jakarta_10` listed),
  `fw-transitive-note` + stand-in libs `fixtures/libs/example-fw`.
  Open risk told to the user: with the framework version fixed, a framework still compiled against javax cannot work
  with jakarta project code — such runs end BLOCKED naming the framework. Contract: `docs/INTERFACES.md` "v2.1z-ak".

### Framework projects, changed 2026-11-19 (v2.1z-aw)
- **Framework projects, changed 2026-11-19 (v2.1z-aw)** — the user: "사내 프레임워크는 llm도 돌리지 말고 그냥 jdk - jakarta까지만
  하고 파일을 내려주도록 하자. llm이 이걸 해결해주기 쉽지 않을거 같아. 사내 라이브러리쪽도 개입이 많으니까!", "<이름> 프레임워크라도
  명시 할 수 있어? 사람들이 모를거 같아서. 이거 좀 강조를 해야 할 것 같아서", and "취약점은 빌드가 실패해도 이어가도록! 어차피
  오픈소스 라이브러리 검사라!". This replaced the fix-loop decision of the bullet above (everything there about the fix
  loop applies only with `framework.fix_loop: true`); the default was `true` for a few hours on 2026-11-20 (v2.1z-bi) and
  is **`false` again** (same day, below), so conversion-only is the default. A reduced run = conversion + ONE build: `Orchestrator.no_fix_loop`
  gates `_verify_fix_loop` and the plan advisor (no pre-try, stored script, LLM; `llm=0` is literal), the entries stay
  open with a note, journal `verify_loop_skipped`, one hand-over line, exit 2 on a failed build, the converted tree is
  delivered. The framework is named everywhere a person meets the run: `framework.name` or
  `FrameworkConfig.display_name` (artifact found → patterns; role words like `core` cut; `example-fw-core` → `Example`;
  the real name is a company name: never in the repo) → `FrameworkUse.name`; the sentence
  「<이름> 프레임워크는 JDK 21, Jakarta만 적용합니다.」 heads the report block (now directly under the head table) and is
  a highlighted notice on the upload card (`GET /api/configs` → `framework`), the run card and the result card
  (`GET /api/runs/{id}` → `framework`). The Korean guide of a failed conversion-only run has 「변환 뒤 남은 빌드 오류」
  instead of 「해결하지 못한 오류」 and never implies a fix was tried. **Remediation after a failed build**
  (`remediation.after_failed_build: framework | never`): `_chain_remediation` chains a conversion-only framework run
  whose final build was attempted and failed with `baseline_may_fail=True`; ordinary failed runs and the
  remediation-only flow are unchanged (my scoping; the user was told; since v2.1z-bi framework runs with the loop on chain too). In the remediation
  (`RemediationState.baseline_tolerated`) the failing baseline build is recorded and the flow goes on; a candidate build
  may fail only with the baseline's errors (`maven.compare_with_baseline`: same target, same failing module, every
  error key among the baseline's) → the round is committed, delivered (`DeliveryInfo.build_tolerated`) and rescanned;
  a new error = `candidate_build_failed`. Changed versions that no build confirmed never end `SUCCEEDED`
  (`INCOMPLETE baseline_build_failed`). Measured with Maven 3.9.10: `dependency:tree` resolves a sibling module from the
  reactor without packaging it, so the inventory works on an unbuilt two-module tree. Lessons: (1) a mode that
  "tolerates a failure" needs its own words at every place that words the failure (status chip, list line, ZIP badge,
  report head): the first cut said 일부만 조치됨 for a project with nothing left to fix; (2) the page's flag for a
  ZIP must come from the delivery (`build_tolerated`), not from the run's mode — a change set that ADDED an error is
  still a failed build. Fixture `fw-build-error` (a call removed after Java 8: builds on 8, fails on 21). Contract:
  `docs/INTERFACES.md` "v2.1z-aw".

### A framework run whose conversion is done reads as done (2026-11-26, v2.1z-ck)
- **A framework run whose conversion is done reads as done (2026-11-26, v2.1z-ck)** — the user, after the first
  framework project got through the conversion on the cluster: "사내 프레임워크는 이정도면 완료니까 미완료로 하지말고 사내
  프레임워크 java 21, jakarta 변환 완료면 완료로 화면에 표시되도록 해줘! 빌드가 안되더라도 프로세스상으로는 완료니까!" One
  rule, `sbmig.report.result_line.conversion_complete` (a reduced-scope migration, not aborted, no `rewrite-failed` /
  `hollow-reactor`, a real OpenRewrite result for every planned conversion step and all of them ok, a final build
  result), read by every place
  that words the outcome: the run status (`conversion_complete: true`), the page (title in the success colour, 「완료」
  in 「지난 실행」, the build step in the warning colour instead of a red cross), the admin page (result word
  `converted`, 「변환 완료」) and the head of both reports. **Unchanged**: `success`, exit 2, `SBMIG-RESULT … build=FAIL`,
  the fleet's `incomplete`, the error sections: the build did fail, only the name of the outcome changed. The rule is
  derived from what a report already stores, so runs that ended before it existed are shown the new way. My choice,
  told to the user: it also holds with `framework.fix_loop` on. Four review rounds shaped it: an MSA plan with one
  service step skipped for the time budget, a pod that died after `report.json` was written (the label is given
  only for exit code 0, 2 or none) and files OpenRewrite could not read (a reduced run now names them in
  「확인해 주세요」) all read as done at first. Lesson: a label that says "done" needs a test that drives the real
  engine into every way of not being done; reports built by hand in a test only show the rule agreeing with itself.
  Contract: `docs/INTERFACES.md` "v2.1z-ck".

### A framework project below the supported framework version is refused (2026-12-08, v2.1z-dn).
- **A framework project below the supported framework version is refused (2026-12-08, v2.1z-dn).** The user:
  "우리 <이름> 프레임워크 적용이 4미만은 오류를 뱉도록 되어있지!? 우리 4미만 버전은 지원 안해줄거라!" Nothing
  refused such a project (`upgrade.min_version` gates only the upgrade's target). Now
  `framework.min_supported_version` (a company value in `config/artifacts.yml`, `"4"` in quotes; empty = no check)
  refuses it: exit 3, flags `aborted` + `framework-version-unsupported`, journal `framework_floor`. Code
  `sbmig/analyze/framework_floor.py` (rule, items, sentences), `sbmig/loop/framework_floor_step.py`; contract
  `docs/INTERFACES.md` "v2.1z-dn"; fixtures `fw-floor-refused`, `fw-floor-refused-convert`,
  `fw-floor-refused-profile`. Rules that are easy to break:
  (1) **With the setting empty every output is byte-identical**, and the number lives in the company file only.
  A version setting is text: in yml an unquoted decimal fails the load (YAML reads `4.10` as 4.1), an
  environment override of the three version keys is taken as written, a value that is not digits and dots fails
  the load (a typo must not switch the check off).
  (2) **The project is judged while the tree is still the upload**: mode `convert` at intake, before the
  conversion replaces it; every other run of the full flow at analysis, before it is marked a framework run. A
  refused run is not a framework run for the reader (no block, no scope, no notice on the page).
  (3) **The pom text may only refuse; only Maven lets a project through.** A version that a profile or the
  project's `.mvn/maven.config` can change is not read from the text, and when the text does not refuse the
  as-is effective pom is captured once (its own file, never `logs/effective-depmgmt.json`). Maven failing never
  refuses and never raises out of the check.
  (4) **Only the artifacts of `framework.artifacts` are items**: never the framework's whole group (the upgrade's
  own evidence carries the lowest version of the group), never an artifact the tree builds. Widened by v2.1z-gd
  (its entry below) for a project these artifacts give no answer for.
  (5) **A jar in the tree decides only for a module in which Maven knows no framework item**; a jar outside every
  module of the build is judged only when Maven knows none at all. A refusal that rests on a jar has its own
  sentence (the poms may all show a supported version).
  (6) **"Cannot tell" never refuses** and its line names what could not be read and why.
  (7) What a requester reads holds no setting name and no path of the server; the abort reason has a Korean
  pattern (`tests/report/test_abort_reasons_ko.py`).
  Known limits: a below-floor jar in a module that declares no framework itself refuses the project also when
  that module gets a supported version through another module's dependency (no dependency tree is read for
  this); no dependency tree at intake, so a framework that arrives only transitively is not found in mode
  `convert`; the text refusal can differ from Maven when something outside the tree changes the version. Asked
  of the user, not answered: the remediation-only flow is not judged; the upgrade way refuses too (the floor
  judges the version as uploaded), with a WARNING when the floor is not below `upgrade.min_version`. Not run: the
  real framework, the Job worker. **Lessons:** the first rule trusted the pom text in both directions, and every
  way round it that the reviewer found was something outside that text deciding the version (a profile, a `-D`
  of `maven.config`, a parent outside the tree, a jar no pom declares); the answer was not one more reader but
  the one-way rule: text may refuse, the build system passes. An environment value for a version went through
  YAML and `4.10` became 4.1 without a word: a version is never a number. A sentence that tells the requester
  what to do must be true for the evidence that decided ("raise the framework" was wrong for a leftover jar).

### The framework version floor judges what the upgrade is about to raise (2026-12-29, v2.1z-gd).
- **The framework version floor judges what the upgrade is about to raise (2026-12-29, v2.1z-gd).** A company run
  upgraded a project from framework 1.0 although versions below 4 are not supported. Three ways past the check of
  v2.1z-dn were reproduced (which one that run took, or whether the setting was empty there, is not known): the
  framework's artifact declared under another group id; a family artifact no pattern names; and a crash. In the
  first two the upgrade knew the version (it finds the framework wider than the analyzer) while the floor said
  "could not be read" and let the run go on. Contract `docs/INTERFACES.md` "v2.1z-gd". Rule 4 of v2.1z-dn now reads:
  (1) **The artifacts of `framework.artifacts` answer first, and an `ok` or `below` they give is final.** Wider
  evidence is read only when they answer `unknown` or `not-found`.
  (2) **First the same artifact name under another group id** (journal `source` `direct-other-group`), in every way
  of handling and at intake in mode `convert`. A pattern whose artifact part is only `*` names nothing here.
  (3) **Then, only with no item at all and an upgrade planned, the declarations the upgrade raises**
  (`upgrade-family`, `upgrade-family-parent` for a parent pom outside the tree), found by the upgrade's own finders.
  With one item, even an unreadable one, the family is not judged: a member may be on another version line.
  (4) **Detection does not change**: these items exist only inside the floor check. Rules 3 and 6 of v2.1z-dn hold
  for them: a profile makes a version unreadable, and "cannot tell" never refuses.
  (5) The refusal names the artifact, because it is not the configured one.
  Known limits: a module on the configured artifact at a supported version hides another module's 1.0 under another
  group id (rule 1); an artifact of another product that has the same artifactId as a pattern is judged as the
  framework; a framework under another group id that arrives only through a parent pom's dependencies or
  transitively is not seen.
  **Lessons:** two parts that answer "which framework version is this" with different finders disagree exactly where
  it matters, so the check must also ask the part that acts. The crash (a variable reused inside a loop, reached with
  two declarations whose versions Maven gives) sat behind "an exception never refuses": a net that turns a bug into a
  pass needs a test that the check really answered, not only that nothing was refused.

### A framework run never tells a requester to remove what the framework runs on (2026-12-14, v2.1z-eb).
- **A framework run never tells a requester to remove what the framework runs on (2026-12-14, v2.1z-eb).** A
  company run of a framework project (the upgrade way) showed the general Ehcache 2 notice of
  `knowledge/libraries/advisories.yml` (id `ehcache2`): replace the library, rewrite `ehcache.xml`, drop
  `net.sf.ehcache`. The framework's cache manager (`{Fw}EhCacheManager`, the default of `{fw}.cache.type`) runs on
  Ehcache 2 on every version line of the framework and reads an Ehcache 2 `ehcache.xml`. Now a framework run (the reduced scope and the
  upgrade; not the conversion, whose result holds no framework artifact) says once that the library stays, and names only what is really broken: a project file that uses Spring's
  removed adapter package `org.springframework.cache.ehcache` (Java import or Spring XML bean class). Contract
  `docs/INTERFACES.md` "v2.1z-eb". Rules to keep:
  (1) **A library notice written for a general Spring project is checked against what the framework itself ships
  before a framework run shows it.** A notice whose advice contradicts the framework is not shown to its requester as
  advice.
  (2) **What a framework run tells a requester to remove is never something the framework needs.** What stays true
  (here: Spring's own adapter is gone) is still said, precisely, with the files.
  (3) **The fact "the framework runs on this library" is knowledge, not Python**: `framework.runs_on`
  (`config/default.yml`), library names only (an unknown name changes nothing and is logged), default `[ehcache2]`; `[]` or `null` = today's behaviour byte for byte. Code
  `sbmig/analyze/framework_libs.py`; the notice is taken out at analysis, so no reader can show it. A run that is not a framework
  run is byte for byte as before.
  (4) **A line about files says how much was checked.** A scan that could not check every file says so; an
  upgrade that stopped midway says the files were checked as it left them; a file over the size cap is searched as
  bytes and is unchecked only when it holds the package name. `sbmig analyze` cuts like the run, and keeps the
  notice when the configured way is the conversion.
  Known limit: a folder below the project's root that the workspace's listing cannot list is not seen and nothing
  says so (`unreadable-tree` is the root only).
  **Lessons:** the notice fired from a declared dependency alone (no build error, no adapter used), and its advice
  would have broken the framework's cache. A notice for a general project is a claim about that project; for a
  framework project it must first be compared with what the framework ships.
