# Web UI and admin page

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### Run flows and the page (v2.1z-aj, 2026-11-12)
- **Run flows and the page (v2.1z-aj, 2026-11-12)**: a run is `full` (the migration, then the chained remediation) or
  `remediation` (no migration — the user: already-migrated projects are checked against IVAS again later, "이때는 마이그레이션을
  안타고 remediation만"): `sbmig run --flow remediation`, `POST /api/runs?flow=remediation`, on the page 전체 진행 (default) /
  취약점 해결. The remediation flow runs intake without any edit (preflight + build-tool check only) → `chain.run_only` on the
  uploaded ZIP's own bytes → a short report; graph nodes `intake → remediation → finalize`; no LLM, no KB; neither
  `remediation.after_migration` nor `trusted_projects` is asked; files under `<run dir>/remediation/` like a chained run, so
  status / approvals / resume are the chained ones. Result: `… flow=remediation remediation=<STATUS>`, exit 0 SUCCEEDED / 2
  any other saved status / 3 not started (`remediation:not-ready`), `build=` = what was built (FAIL only for a failed or
  missing build). A full run's result line is unchanged. Web: the flow is a run value like `stop_after`
  (`RequestRecord.flow`, Job env `SBMIG_FLOW` set by Main, nothing in the 81 template). Page: name `panacea-remediating-oss`
  (temporary, the user's), no description, no footer; a web run's id is `<slug of the uploaded file name>-YYYYMMDD-HHMMSS-<hex>`
  (24 characters, `[a-z0-9-]`, `web` when no letter is left — the id is the Kubernetes Job name) and the list shows the file
  name as uploaded ("어떤 프로젝트가 올라간지 모르겠어"; SSO with per-account lists comes later). Abort reasons reach the page in
  Korean through `sbmig.report.i18n.tr_line` (`abort_reason_ko`): a new `_abort(...)` reason at intake needs a pattern
  (`tests/report/test_abort_reasons_ko.py`). Limits: a ZIP nested two or more folders deep is not accepted by the remediation
  flow; not run in the cluster or against the real IVAS yet. The user announced one more feature after this.

### An upload names its project (2026-11-19, v2.1z-be)
- **An upload names its project (2026-11-19, v2.1z-be)**: `POST /api/runs?…&project=<name>` is required, checked on the
  page and on the server before the body is read (`runs.PROJECT_RE` = `^[A-Za-z0-9][A-Za-z0-9_-]{0,29}$`; the user:
  "영어랑 _, - 로만 … 리눅스에서 쉘 접속 했을때 치기 귀찮아서! 공백도 비허용!"). A web run's id, and so its folder under the
  output root, is `<project>-YYYYmmdd-HHMMSS-<hex6>`; older notes in this file that say `run-…` or "a slug of the file
  name" describe older folders, which keep working. Two things the new prefix exposed: the Job name cut the TAIL of a
  long id (the unique part) and `sbmig clean`'s upload pattern knew lower-case letters only. When an identifier gets a
  new alphabet or length, grep every pattern and every truncation that reads it, in every package, before shipping.

### The safe sweep (2026-11-22, v2.1z-br)
- **The safe sweep (2026-11-22, v2.1z-br)**: small defects, unused code, repeated reads, what enters the image
  (`docs/INTERFACES.md` "v2.1z-br" is the list a reviewer checks it against). Two things to keep: (1) `GET /api/runs` has a
  per-row net: an unexpected error while one row is built logs one WARNING (`run list: the row of run <id> could not be
  built …`) and lists that run as unreadable, so one damaged run folder never makes the list answer 500 (the single-run
  status has no net on purpose); (2) the retry-on-`TypeError` shims around builder calls are gone:
  `sbmig/loop/callee.py::takes_keyword` decides from the callee's signature, once, whether to pass a newer keyword, so a
  `TypeError` raised inside a build is never answered by a second build. Use it for any new optional keyword.
  **Same day, v2.1z-bs:** `sbmig/web/jsonsafe.py` is the place for answers and events that carry a file's content
  (a `NaN` / `Infinity` in a run file goes out as `null`, never as a 500 or a bare `NaN`).

### Company convention (2026-10-20): agents run on LangGraph under uvicorn.
- **Company convention (2026-10-20): agents run on LangGraph under uvicorn.** `loop.engine: graph` (default) drives
  the phases from a LangGraph `StateGraph` (`sbmig/graph/`, nodes intake → analyze → plan → phase×N → finalize;
  `inline` is the old loop, reports are identical by test); the web UI is FastAPI (`uvicorn sbmig.web.app:app` or
  `sbmig serve`), runs migrations in-process through `stream_graph` (one worker thread per run, per-run `sbmig.log`
  by thread filter) and streams `node` / `journal` / `log` / `report` events over SSE to the page
  (one file, vanilla HTML / CSS / JS, no web font or CDN — the company network is offline; redesigned 2026-11-05 in the
  company's blue: drop zone → stage rail → 진행 기록 / 로그 tabs → two download buttons report.md / result.zip; the log
  pane keeps a ring buffer and renders ≤ 1,500 lines, the fix for the browser lag). The config files every upload runs with
  are the server's choice (`sbmig serve --config` / `SBMIG_WEB_CONFIGS`, else `artifacts.yml` / `artifacts.local-e2e.yml`;
  `GET /api/configs` → `default`); the page no longer shows 고급 설정 or the list of other run files (hidden / removed 2026-11-20; logs and other files come from the admin page). Stop takes effect between graph nodes
  only. In-process: one migration at a time, further uploads are `queued`; Job mode: `SBMIG_JOB_MAX_PARALLEL` at a time (v2.1z-ae).

### Admin page (v2.1z-ao, 2026-11-17)
- **Admin page (v2.1z-ao, 2026-11-17)**, the user: "현재까지 프로젝트 별로 사용된 토큰량 볼 수 있는 페이지가 필요한데, 하드코딩으로
  [a fixed password]으로 접속 할 수 있는 url하나 fastapi에 붙여서 해당 비밀번호로 접속해서 볼 수 있도록 하나 하자. 그리고 총 로그들
  다운로드 받을 수 있도록도 하고!" → `GET /admin` (`static/admin.html`, not linked from the main page) + `/admin/api/*`
  (`sbmig/web/admin.py`). The password contains a company name, so it is built in as a salted PBKDF2 hash
  (`admin.ADMIN_PASSWORD_PBKDF2`); **the plain password never goes into the repo** (code, tests, docs, commit text) — tests
  monkeypatch the hash with a test password; a non-empty `SBMIG_ADMIN_PASSWORD` (Secret, web pod only, a secret name, dropped
  from a `local-job` child) replaces it. Session = random token in process memory, cookie `sbmig_admin` (HttpOnly, SameSite=Strict,
  Path=/admin, 12 h; a restart logs out); 5 failures per client address in 10 min → 429. Usage is read from the run folders on
  disk at every request (report.json's `llm_usage` / `llm_usage_by_model` / `llm_cost`; a run without a report counts the
  `llm call … in=… out=…` lines of its sbmig.log), grouped by the entered project name (the uploaded file name for runs without one); a cost sum is null when any run in it is
  unpriced. Log ZIPs (`sbmig.log`, `journal.jsonl`, `control/request.json`; `remediation/remediation.log` only when nothing
  can still write it — the remediation API's own withholding rule, an active resume pod included) are built in the web pod's
  LOCAL temp dir, never on `/data`: one build at a time (409 `busy`), 2 GiB total cap (413), 1 GiB free-space floor (507), a
  single file over 512 MiB is left out and listed in `SKIPPED.txt`, a growing log is copied up to its size at the start; the
  page asks `…/logs/check` first and says why in Korean. The site token guard still applies in front. Contract:
  `docs/INTERFACES.md` "v2.1z-ao" / "v2.1z-ap".

**The admin page shows the running work live (v2.1z-fa, 2026-12-23).** The user: "어드민은 각 프로젝트 올라온거 로그도
같이 실시간으로 … 모니터링처럼", and the upload's choices on each card. `GET /admin/api/live` (waiting, running, ended
within 30 minutes; 50 at most; `choices` = what the upload sent, `applied` = what the run did) and
`GET /admin/api/runs/{id}/log` (new bytes since an offset, whole lines, 65,536 a call); the page polls every 3 s
while the tab is visible. Rules that came out of it: (1) polling, not a stream: no pod, no CPU, nothing held open;
(2) the log route never walks the output folder (one `lstat` of the run's own folder), and `live` rescans folders
only every 30 s; (3) no person's id in either answer; (4) the remediation log is withheld until its final redaction
pass exactly as the log ZIP withholds it, so in Job mode it cannot be followed live (`sbmig.log` can); (5) the words
on a card are the upload card's words (a test compares the value words with the page's); 아니요 and no answer to
the framework question cannot be told apart, because the upload sends nothing for either; (6) time on a card is
since the upload (the server knows no other start), so it includes waiting. Not verified in Job mode on a cluster.
The review of the same evening (v2.1z-fg) found four cards saying what was not so: a remediation that never
started read as carried on, a restart of the web process reset 「올린 지」, a resumed remediation that succeeded
read 「조치 멈춤」 and left after two seconds, and with more than 50 waiting the running run was cut. So: (7) a
card's state is read from the thing's own record (the remediation's state file, the recorded acceptance time),
never from a default the process fills in or a report written earlier; (8) a cap keeps running work first and says
how many it left out.

### Company SSO sign-on, and the signed-on person's fields in the log (2026-12-09 v2.1z-ds, 2026-12-10 v2.1z-du)
- **Company SSO sign-on, and the signed-on person's fields in the log (2026-12-09 v2.1z-ds, 2026-12-10 v2.1z-du)**, the
  user: "SSO 처리를 하자" and, after the first tries at the company, "valid path로 인증조회를 하면 사용자 정보를 주네 … 이거
  추출해서 로그로 좀 보여지게 해줘". `sbmig/web/sso.py` is the whole feature (settings `SBMIG_SSO_*`, `SsoClient`, `judge`,
  `SsoChecker`, `SsoGuard`, `sbmig sso-probe`); contract `docs/INTERFACES.md` "v2.1z-ds" / "v2.1z-du", operators
  `agent-doc/22-web-sso.md`. Rules: (1) **every company value is a setting**: the SSO host, the paths, the cookie key,
  the form field that carries the session, and which answer item is what (`SBMIG_SSO_USER_FIELDS=<index>=<label>,…`,
  the labels are the operator's words). The code, the tests and the docs hold none of them (tests use
  `EXAMPLE-SESSION-ID`, `exToken`, `*.example.invalid`, labels like `user_id`). (2) **The session value appears in no
  log line, exception text, page, redirect or body.** The answer items after the verdict are logged once per session
  value per process, cleaned to one line: by their NUMBER when the key is unset, by the operator's labels when the
  key lists items, not at all with `off`; an echoed session value reads `(session value)`. (3) SSO on is the only door and fails closed: a missing key or a
  `CHANGE_ME` left refuses the start, and a positive verdict is trusted only after validcheck refused a random value.
  (4) Text from the SSO server is read as UTF-8 first, then by a declared charset that is not a container default,
  then as CP949: a declared single-byte charset decodes any bytes without an error and would turn Korean into
  noise before a fallback is reached. The real answer carried its Korean values percent-encoded (`cn=%ED…`): an
  item is decoded only when every `%` is well-formed, once, BEFORE the cleaning (an encoded line break must still
  end as `?`) and with the session value masked before and after the decoding. (5) `user_info` and its log line are all there is of identity: nothing is
  stored, shown on the page or attached to a run (per-account run lists are not built: not asked). Seen at the
  company: the session came back to `/valid` as a form field, not as a browser cookie, and the `sso return:` line
  (names and counts only) is what told us. **Lesson:** for an outside system nobody here can call, ship the log
  line that shows the SHAPE of what arrived with the first version; each company try then answers the next
  question without a new build, and the operator's next request (these fields) came from reading one. The first
  version of the user line was opt-in behind the setting; the user: "이거 로그 찍는건데 그냥 설정값이 굳이 필요해!? 찍다가
  나중에 지우면 되지!". A diagnostic line the operator asked for is ON without a setting (numbers instead of the
  company's names keep the code free of company values); the setting only narrows or silences it.

### A stopped run says why once, first, and in Korean (2026-12-15, v2.1z-ed)
- **A stopped run says why once, first, and in Korean (2026-12-15, v2.1z-ed).** A company run of the conversion was
  refused (no root pom, two top poms). The requester saw three things and misread each: under the step bar the
  engine's English reason, below it the box 「사유」 with the same reason in Korean (read as two errors); a check
  mark on 「취약점 조치」 although nothing ran after intake; and in the Korean guide a Struts 1 traces note as item 1
  of 「확인해 주세요」 with the stop reason as item 2 (read as the reason), the note saying 「변환은 계속했습니다」.
  Contract `docs/INTERFACES.md` "v2.1z-ed". Rules that are easy to break:
  (1) **The line under the step bar shows the server's Korean reason whenever there is one**, for every kind of
  run (`abortKoFirstSentence`; the engine's text only without a Korean sentence), in every order of arrival of the
  status and the node event, after a reload and for a run opened from the list, and in a live run only the
  stop label until a status that is not `running` / `queued` (normally the finished one) brings the Korean sentence (never the English text first:
  `settleAbortNote`); the first sentence ends at 「다.」 only before whitespace or the end (a path may hold 「다.」);
  a line another note replaced is not overwritten; text only through `textContent`.
  (2) **A step that did not run is never drawn as done.** The engine says so on the node itself (`not_started` on
  the `remediation` node's update and its `graph_node_end` line, only when the remediation is on and did not
  start); the server copies it into the rebuilt `node` event and reads an older journal by the absence of the
  remediation's start lines; the page uses the existing 「하지 않음」 look. A node that does nothing must still
  say what it did not do, or the page's "every end without `aborted` is done" rule draws it as done. Left as is:
  an exception in the remediation chain before its first journal line is drawn as done in-process and as
  「하지 않음」 from the journal.
  (3) **In a stopped run the stop reason is item 1 of 「확인해 주세요」**, every other item keeps its order, and a
  sentence that points at a position (「첫 항목」, 「아래 항목」) is true after the move; the `en` report, the hand-over record
  and `report.json` keep their bytes and order.
  (4) A Korean sentence about a finding that did not stop the run says 「이 검사에서는 멈추지 않았습니다」, never that
  the run or the conversion went on, and 「진행하지 않은 항목」 of a stopped run never says that the rest of the conversion went on: another
  check may stop the run later, and the sentence then stands under the stop reason.
  Tests: `tests/web/test_v21zed_page_stop_reason.py`, `tests/web/test_v21zed_page_remediation_not_run.py`,
  `tests/web/test_v21zed_remediation_not_run.py`, `tests/graph/test_v21zed_remediation_not_started.py`,
  `tests/report/test_v21zed_stop_reason_first.py`.
  **Lesson:** each fault was true in its own part (the engine's text, the node's end, the guide's item order);
  only the page and the report as a whole, read by a requester, were wrong. Look at what the requester sees after
  a refusal, not only at the run's record.

### A signed-on person sees only the runs they registered (2026-12-16, v2.1z-ei)
- **A signed-on person sees only the runs they registered (2026-12-16, v2.1z-ei).** The user: "Sso 연동으로 각
  사용자가 등록한 자기 프로젝트만 화면에 표현해줄 생각인데!", then three decisions: the person is the user id of
  the SSO answer; the admin page sees everything; runs registered before are deleted, not migrated. Who registered
  which run is one table in the PostgreSQL pod (`sbmig/web/registrants.py`, driver `pg8000`), the switch is
  `SBMIG_WEBDB_HOST`. Contract `docs/INTERFACES.md` "v2.1z-ei". Rules that are easy to break:
  (1) **Hiding a row of the list is not the feature.** Every address of a run (status, events, files, ZIP, code
  changes, stop, the remediation) is refused for anybody but its registrant, by ONE middleware that reads the
  path (`sbmig/web/registrant_guard.py`), not by a check per route. A new route under `/api/runs/<id>` or
  `/api/remediations/<id>` is guarded by its address; a new route with a path parameter ANYWHERE ELSE fails
  `tests/web/test_registrant_routes.py` until it is guarded or put on the allow-list with a reason. A new route
  without a path parameter that tells something about runs (a list, a dump: `/api/threads` named every running
  run and is refused while the registry is on) is not caught by that test: ask "whose runs does this answer
  show" for every new route.
  (2) **Fail closed, and one answer.** The registry not reachable is 503 for whatever needs it, never the whole
  list. Another person's run, a run without a registrant and a run that does not exist get the same 404 body and
  the handler is not reached; do not add a friendlier "this is someone else's run" answer. The page says both
  possibilities in one sentence.
  (3) **Off is byte-identical**: no `SBMIG_WEBDB_HOST`, nothing changes (the user runs SSO on a PC without a
  database). On without SSO refuses the start.
  (4) **The person is a number in the settings and personal data everywhere else.** `SBMIG_SSO_PERSON_ITEM`
  (default 1) names the item; no attribute name of an SSO product enters the repository. The id is in the
  registry table, on the person's own page and on the admin page; the registry and the guard write it to no
  log line, run folder, journal, report or `request.json` (the operator's `sso user:` line of v2.1z-du still
  shows the answer's items, the id among them, until it is set to `off`). It is never cut or case-folded (two
  texts = two persons) and reaches SQL only as a bound parameter of a module-level constant statement.
  (5) **The registrant is recorded when the run id is claimed, before anything starts** (`start_file(on_claim=…)`
  on both branches); a failure removes the claimed folder. A run that exists without a row is on nobody's list,
  so a step that creates run ids some other way must record too, or its runs vanish from every page but the
  admin's.
  (6) **The admin page is the one place that sees everything** (its own login, `/admin/api/*`, a 등록자 column).
  On the main page an administrator sees only their own runs: the user's words were "관리자 페이지는 … 전체".
  (7) **"Same answer" includes the time and the failure.** The first version remembered who registered a run
  and gave that answer to whoever asked: the reviewer measured 0.6 ms for another person's run against 2 ms
  for a missing one, after the attacker's own first request, and with the database down the two differed as
  404 and 503. Now memory serves only the registrant asking for their own run (`is_registrant`); everything
  else is one database question. A cache in front of an access check must be keyed by who asks.
  (8) Accepted and known: a row deleted by hand keeps working for its registrant until the web pod restarts;
  the id is used exactly as the SSO sends it (not percent-decoded, so an id that arrives encoded is shown
  encoded); a stand-alone remediation is not a row of the admin page's usage, so it shows no registrant there;
  runs made before the separation are deleted by the operator with the README's command, never by code; a row
  is forgotten only when its folder is gone (a failed upload), never for a folder that exists.
  Not built: assigning old runs to a person; an administrator's view of everything on the main page; sharing a
  run with a colleague; removing registry rows when run folders are deleted.

### The page is a workspace (2026-12-30, v2.1z-gh).
- Asked: the front-end design the company confirmed, as the main page. `/` and `/index.html` serve
  `sbmig/web/static/agent.html`; with `/admin` it is all the server serves. The trial chat-style page (v2.1z-fe) is gone; its
  rules live on here (contract `docs/INTERFACES.md` "v2.1z-gh"). The page before it is not served either (v2.1z-gk): what
  only that page offered has no page now, namely the form resuming a remediation that waits for confirmation or was stopped
  (the API stays), `result-verified.zip`, `fix.patch` and the log view.
- Rules that are easy to break:
  (1) **The wording of a run has a reference copy.** The functions that word a run, `CodeDiff`, `MdView`, `mdInto`, `cdChips`
  and their styles came from the page before; `tests/web/test_agent_page.py` compares them with `tests/web/pages/classic.html`,
  which many page tests read. It is not in the package: a change here is made there too.
  (2) **Four steps are drawn from the engine's steps, never from time.** `stepItems` says what each engine step came to,
  `fourSteps` groups them: job and intake; analyze and plan; the phases before `verify`; `verify` and the remediation.
  A remediation-only run has the remediation third and `finalize` fourth. A step that did not run is never drawn done.
  (3) **An outcome is worded from its own state**: "done" only for the one state that means done, an unknown state shown
  as unknown. The page once said 「취약점 조치 완료」 for a remediation that was skipped.
  (4) **A choice is sent only when the person made it.** The first card and "취약점 조치만" send no `framework_mode`.
  Reading back is harder: a finished run reports `framework_mode` also when nobody chose one (the report holds the
  server's default), so `wayOf` takes a value equal to the default as a choice only with a record of the framework.
  (5) **No server log line for a requester.** The page does not read the `log` and `console` events; the admin
  page shows the log.
  (6) **The ZIP check before the run is a hint.** The page reads the poms out of the ZIP in the browser and asks
  `POST /api/inspect`; the answer is one line under the input and stops nothing. The check answers `true` only for what
  the run itself counts (a matching `<parent>` alone is `null`). A pom the browser could not read is "cannot tell".
  (7) **A project pom parsed inside the web pod is hostile input**: bounded body, counts and property expansion (the run's
  `build_pom_infos` took 271 MB on one small made-up pom, and one pom with an unclosed `${` repeated held the server for
  half a minute). Text from an upload is read once, in bounded pieces, before any pattern or the run's parser sees it.
  (8) **The person's name goes only to that person** (`GET /api/me`): memory only, no log line, no registry, no run folder;
  `sso user:` is the one existing line that may show it. Which answer item holds it is a setting.
  (9) **The product's name is two constants of the page** (`BRAND`, `BRAND_SUB`, near the top of the script), no setting; the
  texts stand nowhere else, and a test reads them from those lines. The framework's name comes from the server's framework
  setting and is not written in the page, a test or a doc.
  (10) **The two parts' results are separate records.** `outsOf` reads the run's files for 「업그레이드」 and the
  remediation's files for 「취약점 조치」; a button is `disabled` until its own file exists. Only a
  remediation-only run whose remediation wrote no report (a refused one) opens the run's own report there.
  (11) **The hint of a run that waits to start does not say where it executes**: a sentence about a pod or a cluster
  (`hint_ko`) is replaced by a general one. A stop or abort reason is never replaced: "컨테이너"
  or "job" in it may be the project's own word, and the requester would read a false cause.
  (12) **The round mark of a sidebar row** comes from `markOf` only: blue = going on, green = succeeded, orange = ended
  midway (also a whole run whose remediation did not finish), red = left nothing (a refusal, an error). It is decoration: the
  row's text says the state, and the wording functions keep their own tone (a refusal is `warn` there).
