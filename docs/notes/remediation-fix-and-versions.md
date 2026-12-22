# Remediation: fix loop, versions, JDK

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### A remediation-only run keeps the project as uploaded: the JDK that builds it, and what its fix loop is told (2026-12-03, v2.1z-df).
- **A remediation-only run keeps the project as uploaded: the JDK that builds it, and what its fix loop is
  told (2026-12-03, v2.1z-df).** The user ran "취약점 조치만" on a Java 8 project: `baseline_build_failed`,
  an old Lombok's `IllegalAccessError` on JDK 21 ("Java 8버전 프로젝트다!"); the full flow had succeeded because
  the migration raises Lombok. Now such a run chooses ONE JDK at its start (`sbmig/remediations/jdk.py`: the
  JDK of `build.asis_java_home`, v2.1z-dc, when usable and wanted for the project's level, else the
  server's), stores it in the remediation's state, and every Maven call of the run uses it. Contract
  `docs/INTERFACES.md` "v2.1z-df", operators `agent-doc/18-packaging-check.md`. Rules that are easy to break:
  (1) **A baseline and its candidate are never built on different JDKs.** A resume uses the stored JDK and
  ends `not_ready` when it is gone; nothing switches silently. With the setting null and for the chained
  remediation after a migration every output is identical to the code before.
  (2) **The second attempt (the server's JDK) is made only after a build that ENDED and failed.** A timeout
  says nothing about the JDK: the slow project then failed on JDK 21 for the old Lombok and the run said
  "failed on both JDKs". Each attempt is recorded as what it was, keeps a log of its own, and every
  sentence about two attempts is made from the two kinds.
  (3) **The fix loop of this flow has a scope of its own.** It had told the model that the project is being
  migrated to JDK 21, Spring Boot 4 and Jakarta (`<release>21</release>`, "Lombok >= 1.18.30") while the
  run keeps a Java 8 project on JDK 8. The remediation-only prompt says what the run does and offers only
  what this loop's guard accepts; the full, reduced and upgrade prompts are pinned by hash and were
  compared byte for byte on real requests.
  (4) **What kind of run it is lives in the remediation's own state** (`flow`): the run's `report.json` is
  written at the END of a run, so a build pod killed during the remediation left none and the resumed run
  got the migration's prompt.
  (5) No setting name and no server path in a report, the guide, the status or a served file; a recorded
  error is masked by the server's known folders as literal prefixes (a pattern alone missed `C:/Users/…`,
  `file:` and a folder name with a space), only at a path start (a URL that contains such a folder keeps
  its path).
  Known limits are in the contract (the standalone upload, an image rollback while such a run waits, the
  run's log and journal).
  **Lessons:** the first review found the JDK of every Maven call RIGHT and eight defects in what the run
  says, records and tells the model: for a change of "which tool runs", review what is said about it as
  hard as the choice itself. "A fix loop that really fixes" was first run in the THIRD pass: two
  implementers and the reviewer had only used a fake LLM that declines; ask for the success path by name.
  The implementer was stopped by accident in the middle of a fix list: a hand-over file for a NEW agent
  ("read `git diff`, find per item what is done, half done, not started; do not trust half-written code")
  finished it without loss.

### The remediation: the newest release when the scanner names no patched version, one lookup over every approved repository, and a report that counts libraries (2026-12-08, v2.1z-dk).
- **The remediation: the newest release when the scanner names no patched version, one lookup over every
  approved repository, and a report that counts libraries (2026-12-08, v2.1z-dk).** The user after the demo:
  "IVAS에 패치 버전 정보 없으면, nexus에서 최신 버전 적용 하도록", "적용해야 할 버전중에 제일 높은버전으로",
  "저장소에 있는데 저장소에 없다고 표시되는 버그가 있는거 같은데", "취약점 구분도 라이브버리 기준으로만 표시하자.
  보는 나도 햇갈려", and about the owners' section "필요한 버전 보다 높고 패치 버전이상. 이런게 뭘 말하는지
  모르겠어". Contract `docs/INTERFACES.md` "v2.1z-dk", operators `agent-doc/20-remediation-versions.md`.
  Rules that are easy to break:
  (1) **"Not in the repository" is said only after it was looked for.** The bug was real: the lookup took
  the version list of the FIRST repository that answered. Now `planner.RepositoryVersionSource` joins the
  lists of every APPROVED host, asks for the pom of a version a list lacks (`RepositoryLookup.probe`,
  bounded per plan), and has its own sentences for a repository that could not be read, a set without any
  approved host, and a library past the check limit. The migration's callers of `RepositoryLookup._lookup`
  are untouched.
  (2) **A version only an unapproved host lists is never a candidate**, not even to be "confirmed" by an
  approved one afterwards.
  (3) **A version chosen without a hint is a guess and is treated as one**
  (`remediation.policy.no_hint_target: same_major | latest | off`, default `same_major`, in the policy
  hash): the same flavour only (`planner._qualifier`), never a pre-release, never a property another
  artifact shares, never the reason a hinted sibling moves; risk `no_hint` and a marked row in the report.
  (4) **A guess that breaks the candidate build is put back before anything else**
  (`graph._take_back_no_hint`: after the first failed candidate build, before the fix loop, no LLM; all
  no-hint proposals of the round together; one more build; never proposed again in the run). Before this
  one breaking guess sank a round that held a 9.1 fix. Nothing that was put back is recorded as applied,
  and such a run never ends `SUCCEEDED`.
  (5) **Several findings: the highest hint; when nothing meets all, the version that meets the most, then
  the lowest**, marked `partial` with the findings it does not cover.
  (6) **One partition of the libraries** (`sbmig/remediations/libcount.py` `split`) feeds the summary, the
  ONE section a library stands in, the headings, the head sentence, the steps, the migration report's block,
  `state.counts.*_libraries` and the page's two chips. In this order: `fixed` (changed by this run AND
  nothing reported by a complete rescan), `inhouse`, `raised` (changed, still reported), `manual` (not
  changed, something left for the owners), `other`; they add up to `baseline_libraries`. A library nothing
  was changed for is never 조치 완료, also when the rescan no longer reports it.
  (7) **"Not in the repository" has three neighbours with their own sentences**: no approved host in the
  repository set, the check limit of the run reached, a newer release that is not eligible (the cause is
  named: another major, another flavour, a pre-release, a date-stamped number, a denied version).
  (8) **A reader never meets a proposal id or the same reason twice.** Ids live in the collapsed record;
  a raised library with something for the owners shows their three lines and no 「남은 까닭」 line.
  Known limits: the guesses of a round are put back together (the report says the culprit was not
  identified and tells the owners to raise them one by one); with approval switched on an approved guess
  is put back like any other; a library whose CURRENT version looks like a pre-release is never raised
  without a hint; a library counted in-house for some modules and changed for others still shows its
  applied change in the raised section; the group `other` has a summary row and no section; no real Nexus
  was asked; the union may choose a lower version than the first repository alone would have.
  **Lessons:** the user's "it is there and you say it is not" was a one-line cause (`_lookup` returns at
  the first answering repository) that three weeks of remediation reviews had not found, because every test
  repository was a single one: a fake with ONE of something cannot show a rule about several. The review's
  most valuable finding was not in the new code but in what the new feature meets (a guess inside a change
  set that fails as a whole): when a feature adds a less certain kind of change, decide what happens when
  it is wrong before shipping it. And three counts all called 조치 완료 (changed, resolved findings, clean
  libraries) had lived side by side: a word a reader counts with needs one definition and one function.

### The remediation: a version chosen without a patched version that breaks the build goes to the fix loop first (2026-12-08, v2.1z-dl).
- **The remediation: a version chosen without a patched version that breaks the build goes to the fix loop
  first (2026-12-08, v2.1z-dl).** The user, hours after v2.1z-dk: "버전업 했을때 깨지는건 llm 수정 루프로 보내서
  수정하도록 하는게 좋지 않을까? 빌드 실패한 서명은 남을테니, 그것 기준으로 수정해 나가기엔 너무 방대해지나?" The
  loop existed (v2.1z-bi: at most 10 rounds and 30 minutes, existing source files only, never a pom); dk had
  put the take-back BEFORE it, which was my choice. Now `graph._run_build` runs the loop on the whole candidate
  first; fixed and confirmed = every proposal stays (`no_hint_kept_by_fix`); any other end = the loop's result
  is set aside (`fix_discarded`, folder `fixloop-before-take-back/`), the versions are taken back and built
  once, and the loop may run once more on what is left. Switch `remediation.no_hint_fix_loop` (default true;
  false = dk's order). Contract `docs/INTERFACES.md` "v2.1z-dl". Rules that are easy to break:
  (1) **A round without such a version, and any run with the switch off, are identical to dk** (stored
  state, journal events, `report.md`): prove it by running the same inputs on both codes. A new stored field
  counts: the fixer set `source_built` on every loop's result, so it is kept on the first loop's result only.
  (2) **The take-back is never skipped**: not for time, not because a loop ran; it is what keeps the hinted
  fixes of the round deliverable.
  (3) **The first loop's folder is never removed**: a second loop does not start when it cannot be moved aside.
  (4) **The report says only what happened.** Which version broke the build is unknown when the round applied
  several proposals, and the kept-version line then says so; "tried to fix the source" is said only when a
  source file was changed and built; a first loop that never started is not a discarded fix (no record, no
  count, no line).
  (5) **The first loop never takes time from what follows the take-back**: with a time limit its allowance is
  what is left after the reserve, one more candidate build and a whole loop; too little = no first loop. The
  first cut gave it everything, and a run with a tight limit ended `FAILED` where dk had delivered the fixes.
  Known: one version the loop cannot fix takes every such version of the round back, the fixable ones too.
  **Lesson:** a step put IN FRONT of an existing one is paid for by that one: ask what the old order could
  still do when the new step uses its whole allowance and fails, and run that input on both codes.

### Build errors are fixed in two more places (2026-11-20, v2.1z-bi)
- **Build errors are fixed in two more places (2026-11-20, v2.1z-bi)** — the user: "remediation 쪽도 버전 올라갔을때 에러가 나올 수
  있으니 llm 수정기능 붙여달라고 한다. 사내 프레임워크 … 도 llm로 빌드 수정 기능 넣어달래. javax -> jakarta만 변경하는거니까 그정도는
  해주라는데..". (A) `framework.fix_loop: true` runs the loop on framework projects (pre-tries without the company parent, stored scripts,
  LLM; `_framework_guard` as before). It was the default for a few hours; the same day the user turned it off again ("사내
  프레임워크는 … 일단 다시 disable 시키고 진행하자"), so the default is `false` = the conversion-only run of v2.1z-aw. A framework run whose final build still
  fails chains the remediation whether or not the loop ran (`remediation_after_failed_build`, `remediation_always`), and
  the migration report says the remediation followed a build that failed after the automatic fix. (B) The remediation's
  candidate build failing after versions were raised (baseline passed) runs `BuildFixLoop` on a WORK COPY of the candidate
  (`sbmig/remediations/fixer.py`, `remediation.fix_loop` default true, `fix_loop_max_iterations` 10) through the new
  `edit_guard` hook: existing manifest source files only, no `pom.xml`, nothing created or deleted, `NullKnowledgeBase`.
  Fixed → the fixed bytes are copied over the candidate, confirming build, verify, commit, `fix.patch`, report section
  「빌드 오류 수정」, page chip; not fixed → the candidate was never touched, `candidate_build_failed` with
  ` | automatic build fix: <reason>`. So the older notes' "no source change" and "the remediation-only flow calls no LLM"
  no longer hold: the fix loop is the one exception for both. Its LLM calls count in `SBMIG-RESULT llm=`, the run status
  and the admin page (v2.1z-bl). Limits: no pom edits, no loop after a failed baseline, not run on the company cluster.
  Contract: `docs/INTERFACES.md` "v2.1z-bi", amended by "v2.1z-bj" / "v2.1z-bk" (next note).

### Rules of the remediation's fix loop (2026-11-20, v2.1z-bj/bk/bm/bn/bo/bp)
- **Rules of the remediation's fix loop (2026-11-20, v2.1z-bj/bk/bm/bn/bo/bp)** — five review rounds and two verifications the same day (the user: "아 이거
  오늘 금요일이라 안급해~ 고칠 수 있는거 꼼꼼히 고치고 가자!"), every finding reproduced first, then a page round ("보고서는
  migration, remediation 각각 따로 보여질 수 있도록!"). Rules a contributor must not break:
  - The candidate is changed by the fix loop ONLY through the graph's overlay (`graph._overlay_fix`) of the bytes kept in
    `rounds/<r>/fixloop/fixed/`. The loop itself (git, scripts, builds, a crash, a kill) runs in the work copy
    `fixloop/tree/` without any `.git` path of the upload, and changed files are found by comparing bytes, not by git.
  - After EVERY build of the candidate (`graph._package`), and again right before commit and before a failed candidate
    is frozen, the tree is synchronised with what the remediation decided: `accepted/` + the applied poms in
    `rounds/<r>/applied/` + the reported fix, compared against the stored table `rounds/<r>/expected.json`
    (`intake.sync_tree_table`: each candidate file read at most once, `accepted/` never re-read).
  - A candidate is built only with the complete-apply proof: `applied/`, then `expected.json`, then the marker
    `candidate.ready.json` carrying that file's sha256 (`_Holder.vouch_problem`). Without it the round goes back
    through `apply` (journal `candidate_rebuilt` with `why`), so a run folder an older version left is re-applied,
    never "synchronised" back to `accepted/` (which had reverted its pom edits as build changes).
  - A candidate that cannot be put back to its expected state is never committed or delivered: the sync tries every
    path (read-only folders made writable once), then `intake.SyncFailed` → `CandidateNotRestored` → FAILED
    `internal_error`, nothing of that round delivered, an earlier verified delivery kept. Never swallow a sync failure.
  - State is saved BEFORE any file is deleted (fixed bytes, patches, folders), and right after the loop returns,
    before the candidate is touched.
  - A stop never discards a fix: a stop before or during the confirming build halts STOPPED with the fix kept and a
    resume confirms again; a loop that ended `stop requested` is not a verdict (a resume may run it again); a killed
    loop's folder is kept as `fixloop-interrupted-<n>/` and its LLM usage is recorded and saved before the rename, at
    the next build or report node, exactly once.
  - Anything `mvn clean` or a build plugin can change (`target/`, a formatter, sortpom) must never reach a delivery
    unreported: never a manifest path (`intake.build_output_paths`), put back after each build, named in the report.
  - The two reports are previewed separately on the page (the remediation preview shows exactly
    `remediation/report.md`); never fold one into the other. The page also no longer shows 고급 설정 or the other run
    files ("관리자에서 로그 파일들 받을 수 있으니까 그 밖의 파일 영역은 빼달래! 고급설정 영역이 빼줘!"); the start request
    sends none of the hidden 고급 설정 values (a browser restores form values).
  - A loop that ran and did not fix is worded 「시도한 소스 수정은 결과에 넣지 않았습니다.」, never "reverted": the
    candidate was never touched; a loop that made no attempt is 「빌드 오류 자동 수정을 하지 못했습니다(<사유>).」.
  - (v2.1z-bn) Every result ZIP goes through the one delivery swap (`graph._Holder.install_delivery`: frozen to
    `delivery/.result.next.zip`, marker, verified ZIP COPIED, `os.replace`, `delivery.json`, state; `recover_delivery` on
    the next entry). Never write or delete `result.zip` anywhere else; a freeze that fails leaves the previous delivery.
  - (v2.1z-bn) A final state always gets its report: a kill during the report node is repaired on the next entry
    (`graph.write_pending_report`). (v2.1z-bo) Once the replace happened the swap is rolled FORWARD (records that cannot
    be written → `DeliveryRecordNotWritten`, the marker stays); every entry that sees a run folder again runs
    `recover_delivery` / `graph.repair_final`, and the web service repairs a final state whose owner is gone in every
    mode (`RemediationManager.repair_final`), never changing its status, reasons or message.
  - (v2.1z-bo) Nothing a node sets may be missing when a mid-node save happens (`install_delivery(after=…)` sets it
    before the swap's save), so a re-entry after a kill never does what the uninterrupted run would not — in particular
    never a second IVAS upload (`_stored_baseline` reuses a complete baseline scan of the same sha256). When you add a
    save inside a node, write down what a kill right after it does (INTERFACES "v2.1z-bo" has the table).
  - (v2.1z-bo) Unknown usage is never shown as a number: `FixResult.usage_unknown` / `tokens_unknown` → 「알 수 없음」 on
    the admin page, `…_usage_unknown` in the APIs, a sentence in the report, never priced.
  - (v2.1z-bo) The fix loop (`BuildFixLoop`, the migration's too) checks the stop request and the time budget before
    every LLM request, not only between builds (`_halt_before_ask`, journal `llm_ask_skipped`).
  - (v2.1z-bn) When the intake left build output out, the baseline scan and a no-change delivery use the scan source
    `original/scan-source.zip` (a deterministic ZIP of `accepted/`), never the upload; every check that the scanned
    bytes are the bytes held compares against it. `expected.json` rows carry the exec bit (schema 2).
  - (v2.1z-bp) A decision at a node's entry rests on a marker written for that purpose, never on the reason text of
    the last record: the verification of v2.1z-bo found `_run_build` skipping the loop by the reason `discarded: the
    stored fix is not usable`, which two different situations write; now `FixResult.ended_round`, set in the same
    save only when the fix the loop had just returned was unusable.
  Open, the user's question to the business side on Monday 2026-11-23: should an upload that carries `target/` keep
  being accepted with the folder left out, or be refused? Until then the behaviour stays.
  Not checked: the company cluster, a real LLM, real IVAS, large projects and real build times, Windows (the
  permission and read retry); a project whose build needs its own `.git` (git-commit-id: the work copy has none, so its
  loop ends not fixed); the web service's repair and Job mode; the admin page. Four real-Maven smoke passes (Maven
  3.9.10 + JDK 21, fake IVAS, scripted LLM; the third also a real migration run of `pure-java`) passed; the fourth
  and fifth reviewers signed "a delivered ZIP never contains or lacks a change the report does not account for". Still
  open after v2.1z-bp: a stored fix whose files vanish between the save and a kill runs the loop once more; `fixed/` and
  `fix.patch` can stay unreferenced after a kill between the confirm-failed save and the removal; the upload page's chip
  lacks the unknown-usage marker; a killed pod's fresh claim delays the web repair up to 600 s; a call in flight when a
  pod is killed is never counted; (closed by v2.1z-bq: the "partly unknown"
  note now reaches the admin page's project / overall / model sums, and a loop killed before its first journal line is
  a known zero). Contract and as-coded notes: `docs/INTERFACES.md` "v2.1z-bj",
  "v2.1z-bk", "v2.1z-bl", "v2.1z-bm", "v2.1z-bn", "v2.1z-bo", "v2.1z-bp", "v2.1z-bq".

### The remediation on a tree without a top pom, and a raise that strands another artifact (2026-12-16, v2.1z-el).

The user ran the vulnerability remediation on a company project (no pom at its top; `DEV/pom.xml` aggregates the
modules; a pom-only `APP/BATCH/pom.xml` that no `<modules>` lists) and read "루트 pom을 읽을 수 없다", and a
candidate build that failed on `Could not find artifact org.springframework:spring-jcl:jar:7.x` ("spring-jcl은 7
버전대가 없네? 6.2.19가 끝이네?"). Two defects, both older than that run:

- **The remediation chose its own build targets** (every pom no `<modules>` lists), and its planner read the poms
  WITHOUT the inventory's roots, so on every tree without a top pom (the company shape, separate services, a
  reduced / upgrade migration after the generated root is removed) each override item ended as the residual "the
  root pom.xml is not readable". The migration had decided the same question differently (2026-11-02, v2.1z-ef).
- **A version raise that leaves another artifact without a release was never taken back.** Spring Framework 7 has
  no `spring-jcl`; a project that declares it with a version that follows the Spring property gets a candidate that
  cannot resolve, the fix loop cannot edit a pom, and the run ended `FAILED candidate_build_failed` with the failed
  candidate delivered. The existing guard (`_shared_property_problem`) saw only `<version>${prop}</version>` written
  literally in a project pom.

What the code does now (contract and review: `docs/INTERFACES.md` "v2.1z-el", `docs/PLAN.md`):

1. **Targets are the migration's answer.** `Orchestrator._remediation_scope` asks `aggregator.plan_aggregator`; the
   poms it leaves out are not built or resolved, are kept in `RemediationState.left_out`, are in the journal event
   `remediation_build_targets` (`left_out`, only when not empty) and are named once in both report layouts. Without
   a plan (separate services) the old rule answers.
2. **A build target's top pom plays the root pom.** `Inventory.roots`, `ProjectPoms.targets_of`,
   `planner._override_places`: an override entry goes into the top pom of the module's build target (the one in the
   module's own parent chain when several reach it). This also gives separate services their overrides.
3. **The shared-property guard follows a property defined through the property** (`_property_users`, any depth).
   It stays exact: no "same groupId and version" guess, because `spring-jcl` is transitive in every Spring 6
   project and a guess would refuse the ordinary raise to Spring 7.
4. **Maven's own failure puts a raise back** (`graph._stranded`, `_put_back_stranding`), before the fix loop and
   before the no-hint take-back, for hinted, pinned and no-hint versions alike. Rules that the review added:
   - only a failing build whose log names the artifact counts: `Could not find artifact X:V`, the cached form
     (`X:V was not found in <url> during a previous attempt`), or `'dependencies.dependency.version' for X is
     missing`. A transfer error, an artifact of type `pom`, a descriptor failure of the proposal's own artifact and
     an unresolvable parent POM are NOT this rule (today's flow);
   - **only proposals inside the build target whose own log names the artifact** are put back, those with the
     stranded artifact's groupId first; **a put-back is kept only when the rebuild without it no longer names the
     artifact**: a pass that did not help is applied again and the other proposals are tried, and only when
     neither part explains the failure everything goes back together; when the build still names the
     artifact even then, nothing is kept back and the run ends as a failing candidate, as it did before
     (`_judge_settled`: the candidates are only "the proposals that target the missing artifact's version",
     which can all be innocent). (The first version put back every proposal
     with the same target version: in separate services a raise that had built was put back with a false
     sentence. The second kept the groupId pass although the rebuild failed the same way: an innocent raise
     stayed put back.)
   - the residual is the vulnerable library behind the proposal, so the report counts and explains it like any
     other residual of a proposal; a BOM / parent raise is the fact `via` and the sentence and the to-do name it
     (the parent's version number is never the library's: "2.0 cannot be used" on a library that needs 1.6
     misled);
   - a later round does not propose it again (`strands_artifact_skipped`); it finds the earlier residual by
     `facts.put_back`, never by the proposal's g:a (a parent / BOM raise leaves its residual on the vulnerable
     library: looked up by g:a nothing was found and a sentence with `-` for the artifact reached the report);
   - while a try runs the proposal has the decision `strands_artifact_trial` and its residual a `trial` mark,
     so that a resume goes on where the run stopped; neither survives on a proposal that ends applied. The
     plan is written before the state and follows it on a resume (`_reconcile_trials`); a put-back residual
     never merges with another residual (`_residual_key` holds `put_back`); a step is counted in the book
     (`rounds/<n>/strands.json`) only after its state is saved; the tries are bounded (`_bound_reached`:
     three per artifact, then everything that names it goes back together once; one restart per proposal;
     a step count per round and a pass count per call) and a run at the other bounds takes the flow of a
     failing candidate. (Review passes 3 to 6 each found the newest fix's own hole: a stop right after an
     undone try lost the innocent raise; the repair of that restarted without end when the try's residual
     merged into an older one; the bound that ended it turned a kill during the last step into FAILED;
     the last step kept innocent raises put back when the culprit targets another version number.)
5. **`apply.verify_resolution` reads "directly declared" per module.** One set over every module called a normal
   transitive change a mismatch as soon as a sibling declared the library (found when rule 4 let one service keep
   its raise: `FAILED resolution_mismatch`).
6. **The requester reads where a version comes from**: the newest release the repository lists
   (`facts.newest`, also in the per-library reason), and a left-out pom that still declares a reported library
   (the scanner reads the whole upload; the 「참고:」 line, not written when that pom already declares a version
   that is new enough), and, when a put-back covers only some of the modules where the library was raised,
   which modules the reason is about (「조치하지 못한 이유(`svc-b` 모듈): …」).

Rules for later work:
- A remediation-only run and the migration answer "what is built" with ONE function. A new reader of a tree
  without a top pom takes the inventory's roots; `ProjectPoms(project)` without roots is a tree-with-a-top-pom
  reader only.
- A put-back needs a failing build that names the artifact, and it takes back only what can have caused it. A
  rule that widens it ("same version", "same family") must be tried on separate services and on two unrelated
  raises to one version number first.
- A loop that repairs state must be bounded by a count that does not depend on the repair being right, and
  every state that is saved between two steps is tried with a stop and a kill followed by a resume. A test
  checks every saved state (`PlanCheckRecorder`), not only the end.
- A sentence for a requester is never built with a placeholder for a name it lacks (`-`): nothing is written
  and the journal says what was not found. Every shape with a put-back is also run with a SECOND round and
  its whole report read (the first five review passes had no round 2 after a parent / BOM put-back).
- The remediation never deletes a dependency: "spring-jcl is gone in Spring 7" is a sentence for the owners, not
  an edit. Nothing in `sbmig/remediations/` reads `knowledge/**`.
- A tree with a pom at its top that meets none of these situations is byte for byte what it was (plan, inventory,
  journal, both reports, the result ZIP): compare real runs, not only tests.
- A scratch pytest file under `out/scratch/` imports the MAIN checkout's `sbmig` even with `PYTHONPATH` set to a
  worktree (pytest takes the main `pyproject.toml` as rootdir): pass `-c <wt>/pyproject.toml --rootdir=<wt>
  --confcutdir=<scratch>` and assert `sbmig.__file__`. Two agents lost a first "after" run to this.

Known, not fixed: a raise whose new version needs an artifact at ANOTHER version number that the repository
lacks is not put back (no proposal targets that number: the run ends `candidate_build_failed` as before);
many kills in a row in one gap of the tries can reach the steps bound and end the same way; after an artifact
was closed a different stranded artifact named by the next build is not tried (the same end); when time is
short both groups go back at once, so an innocent raise can stay put back (its sentence ends "together
with"); the plan's note on a BOM / parent raise that serves several libraries names the BOM's own
coordinates as "also covered" (older than this change); `agent-doc/20-remediation-versions.md` is at its
size limit (split it with its next change); a state saved before this change resumes with one stale
residual sentence in its first round;
a finding on an artifact the round removed from the build still ends `no_candidate_version` and tells the
requester to ask for a version that will never exist (older than this change); a library that reaches the scan
only transitively through a left-out pom gets no 「참고:」 line; one edit in a parent shared by several build
targets is put back for all of them; a broken pom that the plan leaves out still refuses the upload (the
boundary check; closed by v2.1z-eo, `restructure.md`: the check follows the build targets and ignores an unparsable
pom they never reach); the shared-property to-do "모두에 있는 버전을 담당 팀에서 정해 주세요" cannot be
followed when no common version exists; the round row names only the rebuilt log; the line number of a
management entry in 「들어온 경로」 is the declaration's.
