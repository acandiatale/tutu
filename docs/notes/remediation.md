# Remediation: flow, IVAS, report

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### Vulnerability remediation (2026-11-11, `sbmig/remediations/`, `/api/remediations`)
- **Vulnerability remediation (2026-11-11, `sbmig/remediations/`, `/api/remediations`)**: a LangGraph flow SEPARATE from the migration
  graph. **Where it runs (user, same day: "웹파드는 안돼고 빌드 파드로 … 마이그레이션이 build 성공인 경우는 해당 취약점 노드를 타면")**: in
  the BUILD POD, chained after a migration that ended BUILD SUCCESS — the migration graph's last node `remediation` (after `finalize`)
  calls `sbmig/remediations/chain.py` when `remediation.after_migration` is on (code default false, shipped `"true"` in `sbmig-env` +
  its 81 line) and `Orchestrator.build_succeeded(report)`; files under `<run dir>/remediation/`, state id = the migration run id; the
  migration's exit code / verdict never change (`SBMIG-RESULT … remediation=<STATUS|skipped>`, one report section); skipped with a
  journal line when the IVAS values are missing; 81 reads the three IVAS keys from the Secret (optional). The web pod never builds in
  Job modes: it serves status / proposals / approvals / files for chained runs (`kind: chained`), the page shows a `취약점 조치` stage
  and a result block with 승인 / 거절 buttons; the standalone ZIP upload (`POST /api/remediations`, worker thread, own Maven repository
  `<build.local_repo>-remediation`, needs `trusted_projects`) works in `in-process` mode only (409 `not_available` in Job modes).
  A build pod cannot wait for a human: it saves `AWAITING_APPROVAL` (only when approval is switched on, v2.1z-ar) / `AWAITING_CONFIRMATION` (or `STOPPED` reason `chain_budget` after
  `remediation.chain_budget_minutes`, 150 since 2026-12-03, 90 before) and ends. **Resume = a NEW build pod** (same evening): `RunManager.resume_remediation` records
  the attempt in its own `control/remediation-resume.json` (action `remediation-resume`, intent before create, env pins, slot), takes a
  turn in the same FIFO line / slots as uploads, creates Job `<migration job>-rem<attempt>` with `SBMIG_WORKER_ACTION`; the Worker runs
  `sbmig remediation-resume --run-dir` (→ `chain.resume`), writes `remediation-job-status.json`, and never touches the migration's own
  files / verdict. The state on the shared volume carries the IVAS projectId / analysisId (no re-upload); an
  `AWAITING_CONFIRMATION` answer (`reupload` or `receipt` + ids) is written into state.json by the web pod before the Job exists.
  Page (user: "체크박스로 선택해서 승인 … 승인자는 필요 없고"): a checkbox list (grouped per library) + ONE apply button reading `선택한 N건 적용` → one
  `POST …/approvals` with every pending proposal (checked = approved, unchecked = rejected, `"resume": true`, no `by`) → the new pod
  continues; the word "재개" does not appear. A chained approval is checked against the policy hash the build pod recorded.
  IVAS `actionDivCd` (company document): NE 조치 필요 / NP 조치계획 미등록 / PL 조치예정 / OT 조치일 경과 / PC 패치 완료 / IG 조치 예외 —
  `remediation.ignore_actions` (default EMPTY since the user relayed that the older implementation does not filter PC / IG) lists codes
  that are reported but neither planned nor counted as remaining (part of the policy hash). `remediation.ivas_summary_check: exact`
  (default): `summary.components.total` must equal the number of DISTINCT library vulnerabilities over all pages, else the
  scan is incomplete (`nonzero` relaxes it). IVAS lists a library vulnerability once per place it was found and counts it
  once in the summary (a company run, 2026-12-02: 54 rows on one page, 26 keys twice, summary 28), so rows with the same
  key (`kind|id|identifier|version`) are MERGED into one finding with every row's locations (v2.1z-cu); before that the
  second row was dropped as `duplicate_result` and a complete scan ended `INCOMPLETE`. The rows read must still equal
  `totalElements`; IVAS builds the uploaded source itself (locations name jars inside `target/…jar`, which sbmig never sends).
  A matched-files component id may contain `|` (`11560|934982`), sent as one encoded path segment. Flow: source ZIP → `baseline_build → baseline_scan → inventory → plan →
  apply → build → freeze_delivery → rescan → evaluate → report` with the company's scanner **IVAS** (LabradorLabs; env
  `IVAS_BASE_URL` / `IVAS_USER_ID` / `IVAS_PASSWORD`, Secret only). Hard rules: only Maven **version text** changes in existing
  poms (to a version the policy or an approved repository names), plus ONE exception — a `managed_override` proposal inserts one fixed-shape `<dependency>` entry into the
  `<dependencyManagement>` of the root pom or, for a module that does not inherit from it, of that module's own pom
  (`remediation.module_overrides`, default true) for a transitive / parent- / BOM-managed library (applied on its own like every other proposal unless approval is switched
  on, v2.1z-ar); no source / structure change; plugin, vendored, unmapped → residual / manual review; original ZIP + manifest +
  `accepted/` kept apart, changes on an isolated candidate first; a failed baseline build never reaches the scan; an uncertain IVAS
  upload is never re-sent (`AWAITING_CONFIRMATION`), an incomplete scan is never "0 findings"; the frozen delivery ZIP's exact bytes are
  rescanned; approvals bind proposal hash + source tree hash + policy hash + diff (`AWAITING_APPROVAL` → approvals → resume); a restart
  turns running jobs into `INTERRUPTED` (explicit resume only). One process drives a run folder (v2.1z-ap, three-pods review):
  `remediation/claim.json` (`chain.RunClaim`, refreshed every 30 s, taken over after 600 s without refresh, a second driver
  gets `StateConflict` and touches nothing, the web pod only reads it), and a step that rewrites the candidate saves its
  decision with `next_node=apply` first (completeness marker `rounds/<n>/candidate.ready.json` guards build / freeze). `remediation.trusted_projects` (default false) must be set true by the
  operator before anything is accepted (Maven runs the project's plugins; not a sandbox); `remediation.require_approval` default false
  and `remediation.always_approve` default `[]`: nothing waits for approval (v2.1z-ar). No version is chosen without an IVAS patched-version hint AND evidence from the policy or an
  approved repository host. Contract: `sbmig/remediations/models.py` + `interfaces.py`, `docs/INTERFACES.md` "remediations"; operators:
  `agent-doc/11-remediations.md`, `deploy/README.md` §6. Tests use fakes only (`tests/remediations/`, no IVAS / Nexus / mvn). Not run
  against the real IVAS yet; no UI page. **User decisions 2026-11-11** (after comparing with the company's older implementation —
  `pipeline.py` / `self_ivas.py`, not in this repo): a candidate whose build failed IS delivered (`failed_candidate: include`:
  result.zip = the failing change set, `delivery.build_ok=false`, status FAILED, not rescanned, an earlier verified delivery kept as
  `result-verified.zip`); risky classes always need approval (the old code applied them automatically with `require_approval=false`) —
  superseded on 2026-11-18, v2.1z-ar below;
  override entries for transitives as above; upload limit 1024 MiB, analysis wait 1,800 s, poll 15 s. IVAS facts confirmed by that
  code: multipart file field `file`, analysis id `lbrdrAnlId` else `analysisId`; the user tested 2026-11-11: three separate logins →
  three tokens → three uploads at once all accepted (a new login does not revoke earlier tokens; one login per pod is fine). Still open with IVAS: token lifetime, how to check an
  uncertain upload, `patchedVersion` shape, `actionDivCd` values, what `components.total` counts.

### Remediation, first real-Maven runs (2026-11-11, ~15 chained runs on fixtures with a fake IVAS server)
- **Remediation, first real-Maven runs (2026-11-11, ~15 chained runs on fixtures with a fake IVAS server)**: the remediation now
  builds the migration's own verify targets (`RemediationState.build_targets`; per-service MSA trees without a root pom are
  accepted), refuses insecure-TLS / `-s` / `-f` arguments in `build.extra_args` as a readiness problem instead of dropping them,
  retries a cached resolution failure once with `-U`, logs every `remediation mvn …` call, and explains a baseline failure that
  follows a successful migration build. Known gap: a project using git-commit-id fails the baseline (the build copy has no `.git`).

### Remediation, first run against the real IVAS (company PC, Windows, 2026-11-12)
- **Remediation, first run against the real IVAS (company PC, Windows, 2026-11-12)**: on a PC the chained remediation needs
  `build.settings_file` (`SBMIG_BUILD__SETTINGS_FILE=~/.m2/settings.xml` in `.env`): the migration falls back to Maven's default
  settings, the remediation says `skipped (not ready): server settings.xml not configured` (the cluster manifests already set it).
  With it the IVAS side worked end to end: login, upload of the migrated tree's source ZIP, status polling, summary, both
  vulnerability pages, plan (1 proposal, 56 residuals), candidate build. It ended `FAILED resolution_mismatch`: one version text
  (log4j-api in one module's pom) had been planned as if it governed every module resolving that version, and three modules kept
  the old one. The next run passed the candidate build, the resolution check and the round commit and failed in
  `freeze_delivery` with `OSError: [Errno 9] Bad file descriptor`: the finished ZIP was re-opened read-only for `os.fsync`,
  which Windows refuses (fixed `115d537`: `"r+b"`; `tests/remediations/test_intake.py` has a fixture applying Windows' fsync
  rule — use it for any new write path). **Proposal scope** since then: `InventoryItem.also_modules`, `Proposal.modules` / `also_modules` (outside
  `proposal_hash`); `verify_resolution` requires from → to in the governed modules and their artifacts only, an also-module left
  behind is an `info:` memo and the next round's business (round commits, delivery exists, INCOMPLETE instead of FAILED); the
  `chained remediation <id>: <status> <reason> — <message>` line of `sbmig.log` carries the reason sentence. In the company
  layout the modules inherit the role parents, not the project root, so a root-pom `<dependencyManagement>` override reaches
  none of them. **Decided (2026-11-17, v2.1z-an)**: "일단 본인들이 선택하도록 만들자. 취약점 해결이니까 선택해서 박을지 아니면
  검토 후에 진행할지는 본인들 선택으로 할 수 있도록 해야할것 같아!" — the tool proposes the entry in each such module's own pom
  (one proposal per pom and management key); with approval switched on the owners check what to apply now, an unchecked one
  is reported as "선택하지 않아 적용하지 않은 변경" with the pom, the entry and the path (not proposed again in that run, a later
  run proposes again). `remediation.module_overrides: false` restores the residual (plan byte-identical; in `policy_hash` only
  when false). Contract: `docs/INTERFACES.md` "v2.1z-an".
  **Decided (2026-11-18, v2.1z-ar)**, relayed from the project teams: "취약점진단 승인 없애고 그냥 쭉 다 일괄 승인해서 진행해서
  결과만 알려 달래! 여기 빌드파드 제한이 3개니까 이쪽까지 승인까지 하긴 힘들다고!" — `remediation.always_approve` defaults to `[]`
  and the planner's fixed rule "an override entry always waits" is gone: `requires_approval = require_approval or (risks ∩
  always_approve)`. With the shipped configuration every proposal (major, parent, BOM, override entries in the root or a
  module pom) is applied on its own, no run saves `AWAITING_APPROVAL`, and a chained remediation ends in the migration's
  build pod. Approval is an opt-in: `SBMIG_REMEDIATION__REQUIRE_APPROVAL: "true"` in `sbmig-env` (all), or
  `remediation.always_approve` in the company yml (single classes; no env key, the Job template passes none). A change set
  that breaks the candidate build fails as a whole (`candidate_build_failed`; nothing is retried without single proposals).
  The report marks what was applied unreviewed: 조치 완료 gets the column 「주의」, 해야 할 일 the step 「자동으로 적용한 변경
  확인하기 (N건)」. A run an earlier version left waiting continues after one press of the page's apply button (the resume
  plans again under the new policy hash; unchecked proposals stay rejected). Contract: `docs/INTERFACES.md` "v2.1z-ar".

### Remediation: in-house artifacts and the Korean report (user, 2026-11-12: "규격을 받아왔어")
- **Remediation: in-house artifacts and the Korean report (user, 2026-11-12: "규격을 받아왔어")**: a vulnerable library that
  comes from the company's own artifacts is NOT the project's to fix — "해당 사내 라이브러리 아키텍처 담당자가 pom 을 수정해줘야
  반영 가능". In-house = the artifacts yml groups named by `remediation.inhouse_groups` (shipped `[mandatory, optional, parents]`;
  the user on parents: "parent, boot-jar, comp-jar 에서 파생된 것도 우리 아키텍처팀에 문의해야 고쳐지는거니"): a mandatory / optional
  g:a (aliases too) that is the library itself or on its `dependency:tree` path; for a module inheriting a company parent, a
  version the parent chain manages (unambiguous provenance only) or a transitive under a dependency no project pom declares.
  Such an item is a residual with reason `inhouse_artifact` (never a proposal or override; exception: a `policy.pins` entry for
  the parent still yields the parent-version proposal), `counts.residual_inhouse`, the in-house keys are in the policy hash, the
  run stays `INCOMPLETE`. The report prints `remediation.inhouse_message` ("해당 아티팩트는 예외처리가 가능합니다. 담당자에게 연락
  부탁드립니다.") over a section grouped by in-house artifact. **`report.md` is Korean** — rewritten the same day after the
  user read the first real one ("기계번역처럼 되어서 보는 것도 힘들고 읽는 것도 힘들다"): workplace Korean, not the code vocabulary
  word for word (glossary in `agent-doc/12-remediation-report.md`; particles attached, none after a data value unless
  invariant; `tests/remediations/test_report.py` rejects the old words and stand-alone particles). Sections, empty ones left
  out: result block → 요약 → 해야 할 일 → 조치 완료 → 승인 대기 → 사내 라이브러리에서 발생한 취약점 → 직접 확인이 필요한 취약점
  (grouped by reason, the explanation once per group) → 조치 대상에서 제외한 항목 → 변경하지 않은 것 → 처리 기록 (collapsed;
  the only place with status / reason codes). Stored data / API keep codes and English sentences;
  `sbmig/remediations/i18n.py` translates for display (`ko_text` rules, unknown text unchanged; a new English sentence in the
  remediation code needs a rule + a sample in `tests/remediations/test_i18n.py`). Operator doc: `agent-doc/12-remediation-report.md`.
  Severity marks (user, same day: "취약점 옆에 위험도 빨강 주황 노랑 … 눈이 가게"): 🔴 / 🟠 / 🟡 by `remediation.severity_red` /
  `severity_orange` / `severity_yellow` (9.0 / 7.0 / 4.0 on the IVAS score, nothing below yellow), a 위험도 column first in every
  library table with the worst rows on top, per-level counts (before / after) in 요약. Emoji because Markdown has no colour — whether the
  company PC's Windows renders 🟠 / 🟡 is to be checked there.
  Still the user's to decide: transitives under a dependency the project itself declares, in modules outside the root's reach.

### Remediation: where a library comes from (v2.1z-am, 2026-11-17, after the user read a real report from the cluster)
- **Remediation: where a library comes from (v2.1z-am, 2026-11-17, after the user read a real report from the cluster)**:
  "루트 pom을 상속하지 않는 모듈이라는게 뭔지 모르겠어", "일부 모듈은 사내 라이브러리에서 가져옴. 이것도 결국 사내 라이브러리에
  속해야 하는거 아니야?", "얘도 좀 어디서 발생 되었는지 알아야 조치를 할거 같아!", "IVAS에서는 2.2.0.release의 버전을 보고했는데
  메이븐은 2.2.0.RELEASE를 사용해서 남겨뒀다는데 이건 upper건 lower건 적용하게 해줘야", "classifier가 붙은 의존성은 뭐야?". Now: IVAS
  ↔ Maven matching ignores case (Maven's spelling in `ga` / `version`, the IVAS one in `reported_*`); an item is split by module —
  only the modules that get the library through an in-house artifact become the `inhouse_artifact` residual, the rest is planned on
  its own facts (`Residual.inhouse` only on in-house residuals; the note is gone); every item / residual carries one `ModuleSource`
  per module (`how`, `via`, `declared`, `manager`, `inhouse`, `variant`); a classifier / non-jar dependency gets an override entry
  with the same `<type>` / `<classifier>` (plain-jar entries unchanged byte for byte). `report.md` prints "들어온 경로:" under the
  사내 / 직접 확인 tables (once per row when the modules share it, else per module group), "(IVAS 표기: …)" in the version cell,
  and the group `not_inheriting_root` is "모듈 pom에 직접 지정해야 하는 버전" in owner words (no "상속"). Module-level override
  entries came with v2.1z-an (below in "Remediation, first run against the real IVAS"). Contract:
  `docs/INTERFACES.md` "v2.1z-am"; report rules: `agent-doc/12-remediation-report.md`.

### The remediation has no approval step (removed 2026-11-19, v2.1z-ba)
- **The remediation has no approval step (removed 2026-11-19, v2.1z-ba)** — the user: "우리 approval awaiting 기능 아예
  빼버리자. 이렇게 안쓸거래. 환경변수도 없애고 기능도 없애고 화면에 보여주는것도 없애버리게! … 그냥 코드도 없애버려".
  Every older note in this file that speaks of `AWAITING_APPROVAL`, `require_approval`, `always_approve`, the approval
  list or `POST …/approvals` describes something that no longer exists. Gone: the settings and
  `SBMIG_REMEDIATION__REQUIRE_APPROVAL` (ignored with a WARNING when still present, `config._warn_removed_keys`; in
  `contract.ENV_PIN_SKIP`), the state, the decisions `pending` / `approved` / `rejected`, the reasons, the service's
  and API's `approvals` / `proposals`, the page's list (neither page contains 승인; a test holds it). Kept:
  `AWAITING_CONFIRMATION` and resume ("그건 일단 내버려 두자"). Old states are read and shown as ended WITHOUT the word
  (`models.LEGACY_AWAITING_APPROVAL`, 「조치 미완료」): the feature came back to the user as a question from colleagues
  when a release began to label and to pin old approval-waiting runs in 「지난 실행」. Lessons: (1) when a list starts to
  show a state it did not show before, look at what is already stored in that state on the cluster; (2) "keep it
  listed while it waits for a person" pins a run forever when nobody will ever answer. The word 승인 elsewhere
  (approved repository hosts, libraries a person approved) is another thing and stays.

### IVAS file components (2026-11-19, v2.1z-bc)
- **IVAS file components (2026-11-19, v2.1z-bc)**: the matched-files address was wrong (`filecomponent` for
  `filecomponents`) and had never met the real IVAS: the fake server of the integration tests answered an empty page to
  ANY unknown address, so a misspelt path looked like "no files". It answers 404 now; when a fake stands in for an
  outside service, an address it does not know must fail. The user's policy since then: only libraries are remediated
  and judged ("우리 백엔드로직만 라이브러리 검사하고 프론트는 검사 안하려고"); findings IVAS makes in files of the project
  are reported in a section of their own and never hold the verdict (`remediation.file_components: report`, default;
  `count` = the earlier rule). A failure in the file part of a scan is a note; the library part goes on. An id with `|`
  (the form the company calls ossId) is accepted by that path: confirmed by the user on the real IVAS; the client still
  reads it from `fileComponent.id` first (whether that can differ from `ossId` is not known). A jar lying in the project outside
  the pom is a file component too: told to the user. Also from that evening: a stopped background agent cannot be
  resumed, and an agent reused for a second task still shows the FIRST task's name to the user — the user stopped the
  IVAS work thinking it was a leftover; give a reused agent's new task a new agent when the name would mislead.

### Uploaded build output stays out of the remediation's file list (2026-11-20, v2.1z-bh)
- **Uploaded build output stays out of the remediation's file list (2026-11-20, v2.1z-bh)** — a remediation-only ZIP
  carried `<module>/target/`; the files were in `original/manifest.json`, the candidate's `mvn clean package` failed,
  and freezing the failed candidate ended the run `internal_error` (`file listed in the manifest is missing`) instead
  of `candidate_build_failed`. `intake.build_output_paths`: `target/` beside a `pom.xml` is validated but left out of
  `accepted/` and the manifest (`IntakeResult.build_output_files`, one note, one report line); `source.zip` keeps it.
  Anything `mvn clean` removes must never be a manifest path. Contract: `docs/INTERFACES.md` "v2.1z-bh".

### An IVAS summary category sbmig does not read is reported (2026-12-21, v2.1z-en)
- **An IVAS summary category sbmig does not read is reported (2026-12-21, v2.1z-en)**: a remediation on the cluster ended `scan_incomplete` / `summary_mismatch` because the scan summary held
  `codeSnippets.total=1`. The rule "a summary category without a detail route must be 0" came with the completeness
  check, on the thought that whatever IVAS counts and sbmig does not read is a hole in the scan. It is not: the verdict
  reads the library list only, and that list had reconciled. The user saw it at once ("코드 취약점을 하는데 우리가 왜
  소스검사를해? 나오는대로 수정해야하는거 아냐?"). Rules since then: (1) a completeness check covers what the verdict
  reads and nothing else; a category the tool neither reads nor fixes is told to the requester with its count (the
  precedent is `file_components: report`) and never stops the run; (2) the earlier rule stays behind
  `remediation.unhandled_categories: incomplete`; (3) a sentence in a log must not contradict the behaviour beside it:
  the summary-check note said "must be 0", so its tail now follows the setting; (4) an unknown status code is polled,
  never failed (`ANALYZING` was unknown, and the run went on with a note); add a code to `ivas.IN_PROGRESS` when the
  company's IVAS shows a new one. How the first answer to the user went wrong: it listed the three ways
  `summary_mismatch` is raised and asked for the numbers, while the line that decides it was already in the `notes` of
  `scans/baseline.json`; ask for those lines first. Operators' diagnosis by reason:
  `agent-doc/28-ivas-scan-incomplete.md`. Same day, same increment: the company's IVAS side asked for uploads named
  without `sbmig-` ("입력한 프로젝트 이름이랑 날짜까지만"). The name is a template now (`remediation.ivas_project_name`,
  default `{project}-{date}`); with that default the baseline upload, the rescans and a same-day rerun share one
  name, and nobody here knows whether the real IVAS accepts a repeated name, which is why the format is a setting an
  operator changes without a new image and not a constant. An env override is parsed as YAML by the loader, so a
  value that starts with `{` needs the plain-text list in `config.py` (`_VERSION_TEXT_KEYS`); any future setting whose
  value can start with `{`, `[` or look like a number needs the same. What the two reviews found, as rules: a sentence
  shown beside a stop reason is read as its cause, so the sentence about unread categories speaks only for a complete
  scan; a category's reader name must not be a word the report already uses for something else (`file` is 「파일
  범주」, not 「파일」); a value a person entered goes into a name unchanged (stripping the ends made `abc_` and `abc`
  one name); a default name every run shares (`source.zip`, the service's upload default) is no name. Left as it is
  and written in `docs/PLAN.md`: with one name for every upload an operator confirming an uncertain upload finds the
  analysis by its time, and a wrong pick is not noticed.
