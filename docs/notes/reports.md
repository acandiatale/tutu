# Reports

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### The Korean report.md is a guide for the requester (2026-11-18, v2.1z-as).
- **The Korean report.md is a guide for the requester (2026-11-18, v2.1z-as).** The user, after reading a company
  report: "너무 기계적으로 리포트가 나왔다"; its purpose is "마이그레이션을 요청한 담당자한테 우리 이렇게 마이그레이션 했고
  이런거 확인해주세요~ 라고 가이드"; no error lists, no per-round fix tables ("굳이 fix r1,r2 이렇게 보여주지 않아도
  되구"), the modified files with their final diff; head table = 결과, SBMIG-RESULT, 전환 후, 실행 ID, 시작 / 종료, 플래그
  only; the words 사유, 관리됨 and "as-is 버전으로 고정했다" were named as odd. So `report.language: ko` renders
  `sbmig/report/guide_ko.py` (Korean written directly: 전환 내용 → 확인해 주세요 → 코드 수정 내역 → 해결하지 못한 오류 →
  진행하지 않은 항목 → special sections → 참고), `en` keeps `markdown.py`'s diagnostic layout byte for byte
  (`tests/report/golden/`). `RunReport.code_changes` (`sbmig/report/changes.py`) = the NET diff per file between the
  commit right after the automatic conversion and the final tree. Advisories carry `*_ko` texts
  (`knowledge/libraries/advisories.yml`); the fix / review prompts ask for their explanations in the description
  language. When Korean text for a reader is added anywhere: write it as a Korean colleague would (합니다체, no
  word-for-word code vocabulary), render a sample and read it top to bottom before shipping. A new report section
  must be added to BOTH renderers. Contract: `docs/INTERFACES.md` "v2.1z-as".

### The code-change view (2026-11-18, v2.1z-au).
- **The code-change view (2026-11-18, v2.1z-au).** Relayed by the user: a GitHub / Bitbucket style view of the
  changed source in the result card ("지금 승인쪽 빠졌으니까 거기에 섹션하나 잡고 … 나중에 모달로 분리하기 쉽게"), for
  restructured projects shown by the converted tree with where each file came from ("어디 있던 java 파일이 이 주소로
  왔다도 표시"), with lines above and below a change ("수정분만 보여주지 말고 위 아래 코드들도 좀 보이도록"). Three
  parts: `sbmig/report/codediff.py` writes `<run dir>/codediff/` at finalize (every final file at its final path
  against its ORIGIN in the as-is tree: same path → same name and identical bytes → same name and half of the lines
  shared; no git rename detection, a base tree with the origins' blobs at the final paths and one `git diff`);
  `sbmig/web/codediff.py` serves it and reads more lines of the final file out of `result.zip` (the web pod runs no
  git); the page block 「코드 변경」 is the component `CodeDiff` (`mount(host, runId)` / `unmount()`, styles under
  `.cdiff`) so that a dialog can host it later. Not in the view: the chained remediation's pom changes; no block for
  a remediation-only run; no side-by-side view. Contract: `docs/INTERFACES.md` "v2.1z-au".

### `build=` of `SBMIG-RESULT` says what the final build did (2026-12-01, v2.1z-cp).
- **`build=` of `SBMIG-RESULT` says what the final build did (2026-12-01, v2.1z-cp).** A company run ended with
  BUILD SUCCESS in the log and `exit=2 build=FAIL attn=rewrite-failed,tests-not-compiled,hollow-reactor`; the user:
  "이건 무슨 버그야". The token had mirrored `success` on purpose since v2.1z-c; that was wrong for a reader. Now
  `RunReport.build_passed` (every planned final build ran and passed) is stored at finalize and
  `result_line.report_build_ok` is the ONE rule for the token (an aborted run, the remediation-only flow and a
  report without the field keep their old answers); `exit=`, `attn=`, `success` and the fleet's status did not
  move. `result_line.passed_build_veto` names why a run with passing builds is not a success (`hollow-reactor`,
  `restructure-failed`; a conversion-only run whose conversion failed comes first), and every place that words
  the outcome reads it: both reports' head, the console summary, the page's card / stage rail / list line, the
  admin page. Do not read `not report.success` as "the build failed" anywhere new. The same run showed what a
  hollow reactor costs when it runs to the end: the recipes failed, the restructure split a module that holds
  nothing, a moved module's relative antrun path pointed outside the project, and the fix loop switched the
  project's own assembly step off to get a green build of modules that compile nothing. I recommended stopping
  such a run at analysis (as ADF projects are); the user has not decided. The layouts themselves (sources in a
  workspace folder beside the modules) are the same open question as the framework projects' `DEV` folder.

### Report view, report names, model names (2026-11-20, v2.1z-bg)
- **Report view, report names, model names (2026-11-20, v2.1z-bg)** — the user: "보고서 미리보기 md파일 viewer로 …
  migration-report와 remediation-report로 … role에 들어가는 escalation_fixer나 build_error_fixer 이름이 나왔으면". The page
  draws reports with its own `MdView` (DOM nodes only, links only `http(s)` and files of the run, images never loaded):
  never pass report text to `innerHTML`, it comes from project files and build output. Downloads are named
  `migration-report.*` / `remediation-report.*` (`runs.DOWNLOAD_NAMES`, the remediation files route's `?download=1`);
  files in the run directory keep `report.md` / `report.json` (the web, admin, cleanup and old runs depend on them).
  The result ZIPs too since v2.1z-bt (2026-11-23, the user: "둘다 result.zip은 좀 아닌거 같아"): `<project>-migration.zip`
  and `<project>-remediation.zip` (`contract.zip_download_name`, the run id when no project was entered; `zip_name` in
  both statuses is what the page shows); the files in the run folder stay `result.zip` / `delivery/result.zip`.
  `LLMResponse.model` / `LLMUsage.model` = the name ASKED with (the role on the agent gateway); the gateway's real model
  names go to `served` (log line ` served=…` after `finish=`). `llm.pricing` is looked up by the asked name first, then
  the served names. Old rows named `unknown` / `?` / empty show as 「이름 없음」. Contract: `docs/INTERFACES.md` "v2.1z-bg".

### A report states a result of a check only when the check ran to its end (2026-12-22, v2.1z-ev)
- **A report states a result of a check only when the check ran to its end (2026-12-22, v2.1z-ev).** `deleted_keys`
  computed "as-is keys that are not in `left`"; an unfinished scan empties `left`, so every listed key read as removed
  and the Korean guide said so. Found by reading while the comments were rewritten, then reproduced. The lesson: a
  list built as "what is absent from X" needs to know that X was really collected; an empty X is not evidence. The
  answer now needs the note a finished fit leaves. The same pass found two more of the same family: an empty string
  on both sides of a comparison (an allowed-origins entry with no host matched an unreadable `Origin`), and a
  duplicate filter keyed without the thing the notice is about (the pom). Contract: `docs/INTERFACES.md` "v2.1z-ev".

### The report names the jar that does not support Jakarta (2026-12-30, v2.1z-gl)
- **The report names the jar that does not support Jakarta (2026-12-30, v2.1z-gl).** An upgrade run failed because of a
  jar in `lib`; the user: the report never said WHICH jar. `sbmig/analyze/javax_jars.py` reads the class references of the
  jars the final poms declare as `system` and of the jars in `WEB-INF/lib` (the bundled-jar inventory alone is not enough:
  it drops `system` jars) and writes `RunReport.javax_only_jars`. A jar is named as the cause only when a remaining error
  uses one of its classes and that class (or a supertype in the jar) refers to a moved package; without such an error only
  when a class of it extends or implements a moved type. `package … does not exist` and `cannot find symbol` are never
  tied to a jar: they have other causes. The moved packages are an own strict list (`sbmig/core/ee_packages.py`), because
  the wider lists of the other checks also match `javax.transaction.xa`, JSR-305 and shaded copies. A jar that could not
  be read completely is recorded with the reason and not mentioned. Contract: `docs/INTERFACES.md` "v2.1z-gl".
