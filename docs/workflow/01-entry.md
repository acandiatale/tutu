# 01. 실행이 시작되고 끝날 때까지: 웹 화면, 웹 파드, 빌드 파드, 실행 폴더

이 문서는 웹 화면에 올린 ZIP 하나가 어떤 프로세스를 거쳐 실행되고, 결과 파일과 종료 코드가 어떻게 나오는지 설명합니다. 웹 서버(업로드, 실행 목록, 대기열, Job 만들기), 빌드 파드의 Worker와 그 자식
프로세스, 이관 단계를 차례로 부르는 그래프 엔진(`sbmig/graph/engine.py`), 실행 폴더에 생기는 파일을 다룹니다. 이관 단계를 담은 클래스 `Orchestrator`(`sbmig/loop/orchestrator.py`,
이 문서에서는 오케스트레이터)의 안쪽은 02 문서에 있습니다. 사람이 직접 치는 `sbmig` 명령은 저장소의 README.md와 docs/RUNBOOK.md에 있습니다.

- 언제 읽는가: 실행이 시작되지 않을 때, 웹 화면과 빌드 파드 사이에서 무엇이 오가는지 궁금할 때, 결과 파일이 어디서 생기는지 찾을 때, 중지를 누르거나 웹 파드가 재시작했을 때 실행이 어떻게 되는지 볼 때 읽습니다.
- 다음 문서: 오케스트레이터 안의 단계(접수부터 마무리까지)는 [02-migration.md](02-migration.md)에서 설명합니다. 빌드 수정 루프는
  [02b-migration-fix-loop.md](02b-migration-fix-loop.md)에 있습니다. 사내 프레임워크 프로젝트에서 달라지는 점은
  [03-migration-framework.md](03-migration-framework.md), 취약점 조치의 노드는 [04-remediation.md](04-remediation.md)에 있습니다.
- 프로세스를 가리키는 말: Job은 쿠버네티스가 파드를 한 번 돌리고 끝내는 작업입니다. Main은 웹 파드의 웹 서버이고, Worker는 빌드 파드에서 `python -m sbmig.web.worker`로 도는
  프로세스입니다. 슬롯은 동시에 도는 실행마다 하나씩 받는 자리 번호입니다.
- 엔진을 가리키는 말: 그래프 엔진은 LangGraph로 이관 단계를 노드로 이어 실행합니다. inline 엔진은 LangGraph 없이 같은 함수를 차례로 부릅니다. run guard는
  예외가 나도 보고서를 쓰게 하는 `Orchestrator._run_guard`입니다. 단계 묶음은 계획의 단계를 변환, 재구성, 최종 빌드(verify)처럼 함께 도는 것끼리 모은 것입니다.
- 기록을 가리키는 말: 저널은 실행 중에 일어난 일을 한 줄씩 적는 `journal.jsonl`입니다. 플래그는 `aborted`처럼 `report.json`에 남기는 짧은 표시입니다. KB는 빌드 오류를 고친 스크립트를
  모아 둔 폴더입니다. IVAS는 취약점 검사 서버입니다.
- 함수 이름은 코드에 있는 그대로 적었습니다. 다른 함수 안에 정의된 함수(웹 라우트, 그래프 노드)는 감싸는 함수의 이름으로 적었습니다. 예를 들어 `POST /api/runs` 라우트는
  `create_app` 안에 있어서 표에는 `create_app`으로 나옵니다.
- `sbmig/cli.py`의 함수는 웹에서 올린 실행이 실제로 쓰는 것만 표에 넣었습니다. 웹 컨테이너가 시작할 때 부르는 `serve_cmd`, 빌드 파드의 Worker가 자식 프로세스로 띄우는 `run`과
  `remediation_resume`, 그 자식마다 먼저 도는 `_main`과 `install_redaction_if_requested`가 있습니다. 자식 `run`이 부르는 `_load`,
  `refuse_intake`, `final_redaction`과, 자식 `run`과 웹 서버 안의 작업 스레드가 함께 쓰는 `attach_file_log`와 `run_exit_code`도 있습니다.

## 한눈에 보는 흐름

```text
[웹 컨테이너]  python -m sbmig.cli serve → serve_cmd → create_app → RunManager

[업로드]  POST /api/runs?name=&project=&flow=&framework_mode=[&stop_after=&llm_provider=&configs=]
  ├─ 로그인 확인: SsoGuard (SSO 설정이 있을 때) 또는 TokenGuard, RegistrantGuard (등록자 기록이 켜졌을 때)
  └─ RunManager.start_file (설정 겹치기 load_config, 실행 id, 등록자 기록)
       ├─ in-process: Workspace.from_input → Orchestrator(cfg, ws) → 작업 스레드 RunManager._worker
       │      → _run_thread_body → stream_graph → _guard(_run_guard) → build_graph → SSE node 이벤트
       │      → run_exit_code, SBMIG-RESULT 줄(sbmig.log), web-status.json
       └─ k8s-job / local-job: _start_job (source.zip, control/request.json, control/state.json=queued)
              → _worker → 차례(_FifoTurns.turn) → _run_job → _create_job (state=creating → created)
              → K8sClient.create_job | LocalJobClient.create_job
              → [빌드 파드] python -m sbmig.web.worker (worker.main)
                   ├─ request.json, 고정 값(zip sha256, 설정 해시, sbmig 버전), 환경 변수 비교 → 다르면 exit 3
                   ├─ 자식: python -m sbmig.cli run <source.zip> --config … --config worker-paths.yml --out --run-id …
                   │     → _main (출력 마스킹) → run → load_config → Workspace.from_input → Orchestrator.run
                   │     → run_graph → build_graph
                   │          full:        intake → analyze → plan → phase × N → finalize → remediation
                   │          remediation: intake → remediation → finalize
                   │     → SBMIG-RESULT 줄, 자식 종료 코드 0 | 2 | 3
                   └─ 마스킹 → SBMIG-RESULT 줄을 파드 로그에 → job-status.json
              → _watch_job (Running → state=running, job-status.json → 종료 코드 → state=finished)

[진행]    GET  /api/runs/{id}/events (SSE)  ← RunManager.events (메모리 이벤트, journal.jsonl, sbmig.log)
[중지]    POST /api/runs/{id}/stop          → RunManager.stop (in-process: 노드 사이에서 멈춤, Job: stop.request)
[결과]    GET  /api/runs/{id}/files/{name}  → report.md, result.zip 등 내려받기
[재시작]  웹 파드 재시작                     → RunManager.recover (control/state.json으로 Job 이어받기)

[이관 뒤 조치] graph remediation 노드 → _chain_remediation → chain.run_after_migration (같은 프로세스, 같은 파드)
[조치 재개]   POST /api/remediations/{id}/resume → RemediationManager.resume
                 Job 모드: _dispatch_chained → RunManager.resume_remediation → 새 빌드 파드
                 → 자식 python -m sbmig.cli remediation-resume → chain.resume
[단독 조치]   POST /api/remediations (in-process만) → RemediationManager.submit → _execute → run_remediation
```

## 1. 웹 서버

웹 서버가 업로드를 어디서 실행할지는 환경 변수 `SBMIG_WEB_MODE`로 정합니다. 값은 셋입니다.
- `in-process`(코드 기본값): 업로드를 웹 프로세스 안의 스레드에서 실행합니다. 한 번에 하나만 돌고 나머지는 대기열에서 기다립니다. 저장소의 배포
  매니페스트(`deploy/k8s/20-configmap.yaml`)는 `k8s-job`으로 둡니다.
- `k8s-job`: 업로드마다 쿠버네티스 Job을 하나 만듭니다. zip, 결과, KB는 공유 볼륨으로 주고받습니다. 동시에 돌릴 Job 수는 `SBMIG_JOB_MAX_PARALLEL`로 정합니다. 코드
  기본값은 1이고, 같은 매니페스트는 3으로 둡니다.
- `local-job`: 쿠버네티스 Job을 만드는 대신 웹 서버가 Worker를 자식 프로세스로 띄웁니다. 개발할 때 씁니다. 클러스터 밖에서 `k8s-job`을 고르면 이 모드로 돕니다.

웹 파드와 빌드 파드는 서로 다른 이미지를 쓰지만, 두 이미지는 같은 체크아웃에서 만들어야 합니다. 두 이미지의 sbmig 버전이나 설정 해시가 다르면 Worker가 실행을 거절합니다(1.5).

### 1.1 서버 시작

언제 도는지: 웹 컨테이너가 시작할 때 한 번 돕니다. 이미지의 시작 명령은
`python -m sbmig.cli serve --host 0.0.0.0 --port 8765
--out /data/out --graceful-timeout 30`이고(`deploy/docker/Dockerfile.web`),
이 명령이 `serve_cmd`를 부릅니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_main` | `sbmig/cli.py` | `serve_cmd`보다 먼저 돌면서 콘솔 출력과 로그를 설정합니다. 콘솔이 출력할 수 없는 글자는 `?`로 바꿔 내보냅니다. `SBMIG_REDACT_OUTPUT=1`이면 출력에서 비밀 값을 `***`로 가리는 마스킹을 켭니다. |
| 2 | `serve_cmd` | `sbmig/cli.py` | 웹 서버를 띄우는 명령입니다. `.env`를 읽고 접근 방식(SSO, 토큰, 열린 모드)을 정한 뒤 `<out>/sbmig-web.log`에 로그를 붙이고 uvicorn을 띄웁니다. 다음 가운데 하나면 서버를 띄우지 않고 exit 2로 끝냅니다. SSO 설정이 틀렸을 때, 등록자 기록 설정이 틀렸거나 SSO 없이 켰을 때, 루프백이 아닌 주소로 열면서 토큰도 열린 모드도 없을 때입니다. |
| 2.1 | `SsoSettings.from_env` | `sbmig/web/sso.py` | SSO 설정을 환경 변수에서 읽습니다. 서버 주소나 로그인 주소 변수가 하나도 없으면 SSO를 끈 것으로 보고 None을 돌려줍니다. 필요한 변수가 빠졌거나 값이 틀리면 `SsoConfigError`를 던집니다. |
| 2.2 | `RegistrantSettings.from_env` | `sbmig/web/registrants.py` | 누가 어떤 실행을 올렸는지 적는 등록자 기록(웹 파드 안의 PostgreSQL)의 설정을 읽습니다. 설정이 없으면 None을 돌려줍니다. |
| 3 | `create_app` | `sbmig/web/app.py` | 웹 앱 객체를 만듭니다. 업로드를 받아 실행하는 `RunManager`와 취약점 조치를 맡는 `RemediationManager`를 만들고, 업로드 크기 상한, 로그인 확인 미들웨어, 라우트, 정적 파일을 붙입니다. `RemediationManager`는 in-process에서만 조치를 직접 실행합니다. Job 모드에서는 빌드 파드가 한 조치의 결과를 보여 주고 재개 요청을 넘기며, 단독 업로드는 `NotAvailable`로 거절합니다. 서버가 시작하고 종료할 때 부를 함수(lifespan)도 등록합니다. |
| 3.1 | `RunManager.__init__` | `sbmig/web/runs.py` | `RunManager` 객체를 만들면서 실제로 쓸 실행 모드(`effective_mode`)를 정합니다. 동시 실행 수(`_resolve_max_parallel`)와 대기 줄(`_FifoTurns`)도 여기서 만듭니다. 모드 값이 틀리면 ValueError가 나고 앱이 뜨지 않습니다. 클러스터 안인데 서비스 계정도 kubeconfig도 없을 때도 같습니다. |
| 3.1.1 | `RunManager._startup_k8s` | `sbmig/web/runs.py` | `k8s-job` 모드로 Job을 만들 수 있는지 서버를 시작할 때 확인합니다. 쿠버네티스 API에 접속하고(`K8sClient.connect`), Job 템플릿이 규칙에 맞는지 보고(`validate_worker_template`), 웹 파드의 계정에 필요한 권한이 있는지 API에 묻습니다(`_check_permissions`). 하나라도 실패하면 ValueError가 나고 앱이 뜨지 않습니다. |
| 3.1.2 | `RunManager.recover` | `sbmig/web/runs.py` | 서버가 다시 떴을 때 끝나지 않은 실행을 이어받습니다. Job 모드(`k8s-job`, `local-job`)에서만 합니다. 1.8에서 설명합니다. |
| 3.1.3 | `RunManager._warn_missing_settings_file` | `sbmig/web/runs.py` | 기본 설정의 `build.settings_file`이 가리키는 파일이 없거나 비었으면 WARNING 한 줄로 알려 줍니다. 서버 시작은 막지 않습니다. `local-job`에서는 확인하지 않습니다. |
| 3.2 | `warn_without_git` | `sbmig/web/app.py` | `k8s-job`이 아닌 모드인데 이 컴퓨터에 git이 없으면 WARNING 한 줄을 남깁니다. 서버는 그대로 뜹니다. |
| 3.3 | `RemediationManager.__init__` | `sbmig/remediations/service.py` | 취약점 조치 요청(`/api/remediations`)을 받을 `RemediationManager` 객체를 만듭니다. 이관과 같은 기본 설정 파일과 실행 모드를 씁니다. |
| 3.4 | `RunManager.default_configs` | `sbmig/web/runs.py` | 업로드를 실행할 때 읽을 `config/` 아래 설정 파일의 이름을 정합니다. 서버 시작 값(`--config`)이나 `SBMIG_WEB_CONFIGS`로 이름을 주었으면 그중 지금 있는 파일만 씁니다. 없는 이름은 한 번 경고하고, 하나도 없으면 빈 목록이 됩니다. 이름을 주지 않았으면 `artifacts.yml`, `artifacts.local-e2e.yml` 순서로 찾아 처음 있는 파일을 씁니다. 화면에서는 이 목록을 바꿀 수 없습니다. |

읽는 것 / 쓰는 것: `.env`, `SBMIG_WEB_*`, `SBMIG_JOB_*`, SSO와 등록자 기록 설정(값은 문서에 쓰지 않습니다), Job 템플릿을 읽습니다. 템플릿은
`deploy/k8s/81-web-job.template.yaml`이 기본이고 `SBMIG_JOB_TEMPLATE`로 바꿀 수 있습니다. 쓰는 파일은 `<out>/sbmig-web.log`입니다.

멈추거나 실패하는 경우: SSO 설정이나 등록자 기록 설정이 틀렸거나, 루프백이 아닌 주소를 토큰 없이 열려고 하면 `serve_cmd`가 exit 2로 거부합니다. 실행 모드 값, 클러스터 계정, k8s 시작
검사(3.1, 3.1.1)에서 실패하면 `ValueError`가 그대로 올라와 traceback을 남기고 exit 1로 끝납니다. 프로세스가 끝나면 쿠버네티스가 웹
Deployment(`deploy/k8s/40-deployment.yaml`, 기본 재시작 정책)의 컨테이너를 다시 시작합니다. 등록자 기록 데이터베이스에 시작할 때 닿지 않아도 서버는 뜹니다. 이때는 그 기록이
필요한 요청만 503으로 거부합니다.

### 1.2 로그인 확인과 실행별 접근 권한

언제 도는지: 모든 HTTP 요청에서 돕니다. 라우트보다 먼저 미들웨어가 요청을 확인합니다. SSO가 켜져 있으면 `SsoGuard`, `RegistrantGuard`(등록자 기록이
켜졌을 때), `TokenGuard` 순서입니다. 이때 `TokenGuard`는 다른 사이트에서 온 요청을 거부하는 일만 합니다. SSO가 꺼져 있으면 `TokenGuard`가 토큰이 맞는지, 루프백
주소에서 온 요청인지 봅니다. SSO 서버의 주소, 세션 쿠키 이름, SSO 답에서 읽을 항목 번호는 모두 환경 변수로 정합니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `SsoGuard.__call__` | `sbmig/web/sso.py` | SSO가 켜져 있으면 `/valid`를 뺀 모든 요청에서 로그인했는지 확인합니다. 로그인하지 않았으면 페이지 요청은 로그인 주소로 보내고 API 요청은 401로 거부합니다. SSO 서버가 답하지 않으면 503을 돌려줍니다. 등록자 기록이 켜졌으면 로그인한 사람의 id를 요청 scope(`PERSON_SCOPE_KEY`)에 넣고, `RegistrantGuard`와 라우트가 읽습니다. |
| 1.1 | `SsoChecker.check` | `sbmig/web/sso.py` | 세션 값이 유효한지 SSO 서버에 묻고, 결과와 사람 id를 돌려줍니다. 유효하다는 답은 설정한 시간 동안, 거절은 그 시간과 10초 가운데 짧은 쪽만큼 메모리에 두고 다시 묻지 않습니다. SSO 서버가 답하지 않은 것은 기억하지 않습니다. 세션 값은 로그에 쓰지 않습니다. |
| 2 | `TokenGuard.__call__` | `sbmig/web/app.py` | SSO가 꺼져 있을 때 토큰(`SBMIG_WEB_TOKEN`, 쿠키나 `Authorization: Bearer`)을 확인합니다. 토큰이 틀리면 401로 거부합니다. 서버에 토큰을 정해 두지 않았으면 루프백 클라이언트만 받고 원격은 403으로 거부합니다. 다만 열린 모드(`SBMIG_WEB_OPEN=1`)면 모두 받습니다. 다른 사이트에서 온 상태 변경 요청(`cross_site_request`)은 언제나 403입니다. |
| 3 | `RegistrantGuard.__call__` | `sbmig/web/registrant_guard.py` | 실행 하나를 가리키는 주소(`/api/runs/<id>…`, `/api/remediations/<id>…`)를 그 실행을 등록한 사람에게만 열어 줍니다. 남의 실행과 없는 실행은 똑같이 404로 답합니다. 사람 id가 없으면 403, 등록자 기록을 물을 수 없으면 503입니다. |
| 3.1 | `guarded_id` | `sbmig/web/registrant_guard.py` | 요청 경로가 실행이나 조치 하나의 주소이면 접두사와 id를 돌려줍니다. 목록 주소와 `/api/remediations/readiness`는 None을 돌려주어 등록자를 확인하지 않습니다. |
| 3.2 | `Registrants.is_registrant` | `sbmig/web/registrants.py` | 이 사람이 이 실행 키의 등록자인지 데이터베이스에 묻습니다. |
| 4 | `create_app` | `sbmig/web/app.py` | 실행 목록을 보내는 `GET /api/runs` 라우트입니다. 등록자 기록이 켜졌으면 `Registrants.keys_of`로 그 사람의 실행 id만 골라 `RunManager.list_recent(only=…)`에 넘깁니다. 꺼져 있으면 모든 실행을 보냅니다. |
| 5 | `RunManager.list_recent` | `sbmig/web/runs.py` | 요청의 `days`일 안에 시작한 실행의 목록을 만듭니다. `days`가 0이면 모두 넣습니다. 대기나 진행 중인 실행, 조치가 진행 중이거나 IVAS 확인을 기다리는 실행, 화면이 열고 있는 실행(`keep`)은 오래되었어도 넣습니다. |
| 5.1 | `RunManager.list_runs` | `sbmig/web/runs.py` | 실행마다 `status`를 불러 목록의 줄을 만듭니다. 상태를 읽다가 오류가 나면 WARNING을 남기고, 그 실행을 읽지 못한 실행(`_unreadable_row`)으로 넣습니다. |

읽는 것 / 쓰는 것: 요청 scope의 사람 id와 등록자 기록 테이블을 읽습니다. 화면에는 실행 폴더 경로를 보내지 않습니다.

멈추거나 실패하는 경우: 로그인하지 않았거나 토큰이 틀리면 401, 허용되지 않은 원격 접속이거나 다른 사이트의 요청이거나 사람 id가 없으면 403, 남의 실행이면 404, SSO 서버나 등록자 기록이 답하지 않으면 503입니다. `GET /api/threads`는 등록자 기록이
켜져 있으면 403입니다. 스레드 이름에 모든 실행 id가 들어 있기 때문입니다.

### 1.3 업로드에서 대기열의 실행까지

언제 도는지: 화면이 `POST /api/runs?name=&project=&flow=&framework_mode=`로 zip 본문을 보낼 때 돕니다. 서버는 `flow`, `project`, `framework_mode` 값을 먼저 검사하고, 틀리면 zip을 받지 않고 거절합니다.

같은 요청으로 `stop_after`(여기까지만 실행할 이관 단계), `llm_provider`, `configs`도 받을 수 있습니다. 화면에는 이 세 값을 고르는 「고급 설정」 칸(`#adv`)이 있지만
숨겨져 있고, 화면은 그 칸이 보일 때만 세 값을 보냅니다. 그래서 화면에서 올린 실행에는 이 값이 없고, `POST /api/runs`를 직접 부르는 요청만 붙일 수 있습니다. 웹에서는 계획만 보는
실행(dry-run)을 할 수 없습니다. 어떤 웹 라우트도 `dry_run`을 넘기지 않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `create_app` | `sbmig/web/app.py` | 업로드를 받는 `POST /api/runs` 라우트(`start`)입니다. 실행 방식, 프로젝트명, 처리 방법, 등록자 기록, 크기, 여유 공간을 차례로 확인한 뒤 본문을 `_uploads/.incoming-<hex>.part`에 조각마다 씁니다. 첫 두 바이트가 `PK`가 아니면 zip이 아니므로 400으로 거절합니다. 요청에 `configs`가 없으면 서버 기본 설정(1.1의 `default_configs`)을 씁니다. |
| 1.1 | `check_flow` | `sbmig/web/runs.py` | 실행 방식 값을 검사합니다. 비었으면 `full`로 보고, 모르는 값이면 400으로 거절합니다. |
| 1.2 | `check_project` | `sbmig/web/runs.py` | 프로젝트명이 규칙에 맞는지 `PROJECT_RE`(영문, 숫자, `_`, `-`, 30자 이하)로 검사합니다. 맞지 않으면 거절 문장(`message_ko`)을 화면이 입력란 옆에 보여 줍니다. |
| 1.3 | `RunManager.framework_mode_problem` | `sbmig/web/runs.py` | 고른 처리 방법(`framework_mode`)을 이 서버 설정으로 쓸 수 있는지 본문을 받기 전에 봅니다(3절). 쓸 수 없으면 거절 문장을 돌려줍니다. |
| 1.4 | `Registrants.ping` | `sbmig/web/registrants.py` | 등록자 기록이 켜졌으면 데이터베이스가 답하는지 확인합니다. 답하지 않으면 업로드를 503으로 거절합니다. |
| 1.5 | `RunManager.free_space_problem` | `sbmig/web/runs.py` | 출력 볼륨에 여유 공간이 있는지 확인합니다. `fleet.min_free_gb`보다 작으면 507로 거절합니다. |
| 1.6 | `RunManager.incoming_path` | `sbmig/web/runs.py` | 받는 중인 본문을 쓸 임시 파일 경로를 만듭니다. |
| 2 | `RunManager.start_file` | `sbmig/web/runs.py` | 업로드된 zip으로 새 실행을 시작하고 실행 id를 돌려줍니다. 먼저 설정 이름(`config/` 밖의 파일은 금지), `stop_after`, 실행 방식을 검사하고, 설정을 읽은 뒤 처리 방법을 다시 검사합니다. `remediation` 실행에 `stop_after`가 붙으면 거절합니다. 그다음 실행 id를 잡고 등록자를 적습니다. 마지막으로 모드에 따라 in-process로 시작하거나 `_start_job`으로 넘깁니다. |
| 2.1 | `parse_stop_after` | `sbmig/loop/orchestrator.py` | `stop_after` 값을 이관 단계로 바꿉니다. `report` 앞 단계만 받고, 모르는 값이면 ValueError를 던져 400이 됩니다. |
| 2.2 | `load_config` | `sbmig/core/config.py` | 업로드에 쓸 설정 파일들을 겹쳐 하나로 만듭니다(2.1). 요청에 `llm_provider`가 있으면 그 값만 덮어씁니다. 설정 검증에서 오류가 나도 400입니다. |
| 2.3 | `check_framework_mode` | `sbmig/web/runs.py` | 처리 방법 값이 아는 값인지 검사합니다. `remediation` 실행은 처리 방법을 쓰지 않으므로 빈 값을 돌려줍니다. |
| 2.4 | `mode_unavailable` | `sbmig/web/runs.py` | 고른 `convert`나 `upgrade`를 이 설정으로 쓸 수 없으면 거절할 때 던질 예외를 만듭니다. |
| 2.5 | `RunManager._claim_run_id` | `sbmig/web/runs.py` | 실행 id `<프로젝트명>-YYYYmmdd-HHMMSS-<hex6>`를 만들고 `<out>/<id>` 폴더를 잡습니다. 이미 있는 폴더는 쓰지 않으므로 두 실행이 한 폴더를 쓰지 않습니다. |
| 2.6 | `Registrants.record` | `sbmig/web/registrants.py` | 실행 id와 로그인한 사람을 등록자 기록에 적습니다. 업로드를 접수하는 함수가 id를 잡은 직후 `on_claim`으로 부릅니다. 기록에 실패하면 잡은 폴더를 지우고 업로드를 503으로 거절합니다. |
| 3 | `Workspace.from_input` | `sbmig/core/workspace.py` | in-process에서 zip을 `_uploads/<run id>-<이름>`으로 옮긴 뒤 작업 공간을 만듭니다(2.2). 풀기 한도를 넘으면 폴더와 zip을 지우고 400으로 답합니다. |
| 4 | `RunManager.start_file` | `sbmig/web/runs.py` | in-process에서 오케스트레이터 객체와 작업 스레드를 만들어 대기 줄에 세웁니다. `Orchestrator(cfg, ws)`를 만들고, 저널에 `web_run`(설정, `stop_after`, `llm_provider`, 실행 방식, 처리 방법, 업로드 이름, 프로젝트명)을 쓴 뒤 작업 스레드를 시작합니다. |
| 5 | `RunManager._worker` | `sbmig/web/runs.py` | 실행 하나를 돌리고 종료 코드를 기록하는 작업 스레드입니다. 차례가 올 때까지 기다린 뒤, in-process면 이 스레드 전용 `sbmig.log`를 붙이고 `_run_thread_body`를 부릅니다. 끝나면 `run_exit_code`로 종료 코드를 정하고 그 로그에 `SBMIG-RESULT` 줄을 남깁니다. 마지막으로 `finished` 이벤트를 보내고 `web-status.json`을 씁니다. `attach_file_log`와 `run_exit_code`는 `sbmig.cli`에서 가져와 씁니다. |
| 5.1 | `_FifoTurns.turn` | `sbmig/web/runs.py` | 업로드한 순서대로, 동시에 `max_parallel`개까지만 실행을 시작하게 합니다. Job 모드에서는 이때 받은 슬롯 번호를 실행에 적어 둡니다. |
| 5.2 | `attach_file_log` | `sbmig/cli.py` | 이 실행의 로그만 그 실행의 `sbmig.log`에 쓰이도록 스레드 필터를 겁니다. 작업 스레드의 로그와, 그 스레드에서 시작된 LangGraph 스레드의 로그가 들어갑니다. |
| 6 | `RunManager._run_thread_body` | `sbmig/web/runs.py` | `stream_graph`로 이관을 돌리고 최종 보고서를 돌려줍니다(2.3). `stop_after`, 기본값이 아닌 실행 방식, 고른 처리 방법을 함께 넘깁니다. 노드가 끝날 때마다 `node` 이벤트를 쌓고 중지 요청이 있는지 봅니다(1.7). LangGraph를 불러올 수 없으면 `Orchestrator.run`으로 넘기는데, 그때 inline 엔진으로 도는 것은 `loop.engine: inline`일 때뿐입니다. |
| 7 | `_write_web_status` | `sbmig/web/runs.py` | 끝난 실행의 종료 코드, 오류, 중지 요청, 마지막 노드, 성공 여부를 `web-status.json`에 씁니다. 실행이 메모리에서 빠진 뒤에는 이 파일을 읽어 상태를 답합니다. |

읽는 것 / 쓰는 것: `_uploads/`의 zip, `<run dir>/journal.jsonl`의 `web_run`, 실행별 `sbmig.log`, `web-status.json`입니다.

멈추거나 실패하는 경우: 값, 설정 이름, 설정 검증이 틀렸거나 zip이 아니거나 풀기 한도를 넘으면 400입니다. 등록자 기록이 켜졌는데 사람 id가 없으면 403, 크기를 넘으면 413, 등록자 기록이 답하지
않으면 503, 여유 공간이 모자라면 507입니다. 작업 스레드 안에서 예상하지 못한 예외가 나면 `_record_crash`가 실행을 exit 3으로 기록하고 화면에 `error` 이벤트를 보냅니다.

### 1.4 Job 모드: 업로드가 k8s Job(또는 로컬 Job)이 되기까지

언제 도는지: `effective_mode`가 `k8s-job`이나 `local-job`일 때 돕니다. 이때 Main은 이관을 직접 돌리지 않습니다. Main은 실행 폴더에
`control/`, `source.zip`, `stop.request`, `web-status.json`과 저널 줄을 쓰고, 이관 결과는 빌드 파드의 Worker와 그 자식이 씁니다. 상태는 `queued`, `creating`, `created`, `running`을 거쳐 `finished`,
`stopped`, `lost`, `failed` 중 하나로 끝납니다(`RunState`).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `RunManager._start_job` | `sbmig/web/runs.py` | 업로드 zip과 요청 내용을 실행 폴더에 저장하고 실행을 대기 줄에 세웁니다. zip을 `<run dir>/source.zip`으로 옮기고, 실행 방식, 처리 방법, 설정 이름, 아래 해시를 담은 `control/request.json`과 첫 상태(`queued`)를 담은 `control/state.json`을 씁니다. 두 파일은 작업 스레드를 시작하기 전에 씁니다. 저널에는 모드를 포함한 `web_run`을 남깁니다. |
| 1.1 | `sha256_file` | `sbmig/web/contract.py` | 업로드 zip의 sha256을 계산합니다. 이 값을 `request.json`에 적어 두고, Worker가 자기가 읽은 zip의 sha256과 비교합니다. |
| 1.2 | `config_digests` | `sbmig/web/contract.py` | `default.yml`과 고른 설정 파일의 sha256을 이름별로 계산합니다. `request.json`에 적어 둡니다. |
| 1.3 | `sbmig_version` | `sbmig/web/contract.py` | 두 이미지가 같은 빌드인지 비교할 때 쓸 `<버전>+<코드 해시>`를 계산합니다. 코드 해시는 `build_digest`가 `sbmig/**/*.py`, `config/*.yml`, `knowledge/**`의 내용으로 만듭니다. |
| 1.4 | `RequestRecord.write` | `sbmig/web/contract.py` | 위 값을 `control/request.json`에 씁니다. 임시 파일에 다 쓴 뒤 이름을 바꿉니다. 이 파일은 그 뒤로 바뀌지 않습니다. |
| 2 | `RunManager._worker` | `sbmig/web/runs.py` | 차례를 기다렸다가 슬롯 번호를 받고 `_run_job`을 부릅니다. 끝나면 슬롯을 놓기 전에 종료 상태부터 기록합니다(`_close_job_run`). |
| 3 | `RunManager._run_job` | `sbmig/web/runs.py` | Job을 만들고, `_watch_job`을 불러 Job이 끝날 때까지 기다립니다. 웹 파드가 재시작한 뒤라면 이미 있는 Job을 이어받습니다. 대기하는 동안 중지 요청이나 서버 종료가 왔으면 Job을 만들지 않습니다. 실패하더라도 이 실행의 Job이 끝난 것을 API로 확인한 뒤에만 다음 실행에 차례를 넘깁니다. |
| 3.1 | `RunManager._job_client_or_fail` | `sbmig/web/runs.py` | Job을 만들고 조회할 클라이언트를 돌려줍니다. 처음 부를 때 한 번만 만듭니다. `local-job`이면 `LocalJobClient`, 아니면 `K8sClient.connect`로 만듭니다. |
| 4 | `RunManager._create_job` | `sbmig/web/runs.py` | 실행 하나의 Job을 만들고 `control/state.json`에 그 사실을 적습니다. Job은 이 함수만 만듭니다. 템플릿에 값을 채운 뒤 먼저 `creating` 상태를 적고 Job을 만듭니다. 이 상태에는 Job 이름, 환경 변수 해시, 설정 해시, sbmig 버전, 슬롯이 들어갑니다. 응답만으로 만들어졌는지 알 수 없으면(409, 전송 오류) 같은 이름의 Job을 찾아 이 요청의 것일 때 이어받습니다. 성공하면 상태를 `created`로 바꾸고 저널에 `job_created`를 씁니다. |
| 4.1 | `RunManager._job_env` | `sbmig/web/runs.py` | Job에 넣을 실행별 환경 변수를 만듭니다. 늘 넣는 것은 `SBMIG_SOURCE_ZIP`, `SBMIG_OUT`, `SBMIG_RUN_ID`, `SBMIG_CONFIG`(서버가 고른 설정 파일 경로), `SBMIG_FLOW`, `SBMIG_JOB_ATTEMPT`입니다. `SBMIG_STOP_AFTER`, `SBMIG_LLM_PROVIDER`, `SBMIG_JOB_SLOT`, `SBMIG_WORKER_ACTION`, `SBMIG_FRAMEWORK_MODE`는 값이 있을 때만 넣습니다. |
| 4.2 | `RunManager._env_pins` | `sbmig/web/runs.py` | 설정이 읽는 환경 변수의 해시(`env_pins`)를 만듭니다. Worker가 자기 환경과 비교할 때 씁니다. 비밀로 보이는 이름은 넣지 않습니다. 정책(`SBMIG_JOB_ENV_PIN`)이 `off`면 만들지 않습니다. 정책의 기본값은 `k8s-job`에서 `refuse`, `local-job`에서 `off`입니다. |
| 4.3 | `RunManager._image_pins` | `sbmig/web/runs.py` | Job을 만드는 시점에 Main의 설정 해시와 sbmig 버전을 다시 계산합니다. 대기하는 동안 웹 파드가 새 이미지로 바뀔 수 있어서, Worker는 업로드 때의 값이 아니라 이 값과 비교합니다. |
| 4.4 | `render_job` | `sbmig/web/k8s.py` | 템플릿에 이 실행의 값을 채워 Job 매니페스트를 만듭니다. 채우는 값은 Job 이름(`job_name`: `sbmig-<run id>`, 63자 안), 라벨 `sbmig-run-id`와 `sbmig-owner`(요청마다 난수), 환경 변수입니다. |
| 4.5 | `K8sClient.create_job` | `sbmig/web/k8s.py` | 쿠버네티스 API를 불러 Job을 만듭니다. |
| 4.6 | `LocalJobClient.create_job` | `sbmig/web/localjob.py` | `local-job`에서 Job 대신 `python -m sbmig.web.worker`를 새 프로세스 그룹으로 띄웁니다. 매니페스트에서 실행별 환경 변수만 골라(`_env_of`) 넘깁니다. 출력은 `job-local.log`와 서버 콘솔(`[job <run id>]`)에 나옵니다. |
| 5 | `RunManager._watch_job` | `sbmig/web/runs.py` | Job이 끝날 때까지 `job_poll_s`(기본 2초)마다 상태를 봅니다. 파드가 Running이면 실행 상태를 `running`으로 바꿉니다. `job-status.json`이 이 실행의 이번 시도가 쓴 것이면 그 안의 종료 코드를 실행의 종료 코드로 씁니다. 파일이 없으면 컨테이너 종료 코드를 씁니다. Job이 사라졌으면 `lost`로, 중지를 요청한 뒤였으면 `stopped`로 끝냅니다. |
| 5.1 | `RunManager._poll_job` | `sbmig/web/runs.py` | Job 상태를 한 번 묻습니다. API가 답하지 않아도 실행을 실패로 만들지 않습니다. `SBMIG_JOB_API_GRACE_S`(기본 300초) 넘게 답이 없으면 저널 `job_api_unavailable`과 화면 알림을 한 번 남기고, 슬롯을 잡은 채 계속 묻습니다. |
| 5.2 | `RunManager._note_pod_waiting` | `sbmig/web/runs.py` | 파드가 300초(기본값) 넘게 시작하지 못하면 그 이유를 화면과 저널(`job_pod_pending`)에 알립니다. 이유는 파드 상태와 쿠버네티스 이벤트에서 읽습니다. Job을 지우지는 않습니다. |
| 5.3 | `RunManager._accept_status` | `sbmig/web/runs.py` | `job-status.json`을 이 실행의 결과로 받아도 되는지 확인합니다. run id와 시도 번호가 모두 맞을 때만 받습니다. 다른 시도의 파일은 한 번 경고하고 무시합니다. |
| 5.4 | `RunManager._hold_until_ended` | `sbmig/web/runs.py` | 결과를 받은 뒤에도 파드가 실제로 끝날 때까지 슬롯을 놓지 않습니다. `SBMIG_JOB_EXIT_GRACE_S`(기본 120초)가 지나도 끝나지 않으면 이 요청의 라벨이 붙은 Job만 지우고 사라질 때까지 기다립니다. |
| 6 | `RunManager._settle_job_run` | `sbmig/web/runs.py` | 실행의 성공 여부를 정하고 `control/state.json`에 종료 상태를 씁니다. 성공 여부는 `report.json`의 `success`에서 읽습니다. 이번 시도의 `job-status.json`이 없고, 컨테이너 종료 코드와 `report.json`도 함께 있지 않으면 오류에 `result not verified`를 붙입니다. `stopped`나 `failed`로 끝난 실행과 서버 종료로 남겨 둔 Job에는 붙이지 않습니다. |

읽는 것 / 쓰는 것: `source.zip`, `control/request.json`, `control/state.json`과 저널 `web_run`, `job_created`, `job_adopted`,
`job_api_unavailable`, `job_api_back`, `job_pod_pending`, `job_deleted`를 씁니다. 읽는 것은 `job-status.json`, `report.json`,
Job과 파드 상태, 쿠버네티스 이벤트(권한이 있을 때)입니다.

멈추거나 실패하는 경우:
- 템플릿이 없거나 Job이 아니면 `K8sError`가 나고, 실행은 `failed`와 exit 3으로 끝납니다.
- 같은 이름의 Job이 있는데 라벨이 다르면 이 요청의 것이 아니므로 이어받지도 지우지도 않고 실패로 끝냅니다.
- 메모리 부족처럼 파드가 갑자기 죽어 `job-status.json`과 `report.json`이 모두 없으면 `lost`로 끝나고, 화면에는 결과를 확인하지 못했다고 나옵니다. 종료 코드는 컨테이너의 값이고, 그 값도 없으면 3입니다.

### 1.5 빌드 파드의 Worker

언제 도는지: Job의 컨테이너가 `python -m sbmig.web.worker`를 실행할 때 돕니다. `local-job`에서는 웹 서버의 자식 프로세스로 돕니다. 명령줄 옵션은 없고 모든 값을 환경 변수로
받습니다. Worker는 `control/`을 읽기만 합니다.

Worker가 자식에게 넘기는 값: Worker는 자식 `python -m sbmig.cli run`에 다음 값만 넘깁니다. 늘 넘기는 것은 업로드 zip 경로(`SBMIG_SOURCE_ZIP`), 서버가 고른 설정
파일마다 하나씩 붙는 `--config`, 마지막 `--config`인 `worker-paths.yml`, `--out`(`SBMIG_OUT`), `--run-id`입니다. `--stop-after`는 업로드에
`stop_after`가 있었을 때만, `--llm-provider`는 `llm_provider`가 있었을 때만 붙습니다. `--flow remediation`은 실행 방식이 `remediation`일 때만,
`--framework-mode`는 실행 방식이 `full`이고 처리 방법을 골랐을 때만 붙습니다. 실행 방식과 처리 방법은 `request.json`의 값으로 정하고, 나머지는 Main이 넣은 환경 변수에서
가져옵니다. 자식이 이 값으로 하는 일은 2절에 있습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `main` | `sbmig/web/worker.py` | 빌드 파드가 처음 실행하는 함수로, 요청을 확인한 뒤 실행을 시작합니다. 필수 환경 변수가 있는지, 할 일(`SBMIG_WORKER_ACTION`)이 아는 값인지, `request.json`이 있는지, zip과 설정의 해시와 버전이 맞는지, 환경 변수가 Main과 같은지를 차례로 봅니다. 맞지 않으면 거절하고 exit 3으로 끝냅니다. 환경 변수가 다를 때만 정책에 따라 계속하기도 합니다(아래). 모두 통과하면 저널에 `worker_started`를 쓰고 종료 신호 처리기를 건 뒤 `_run`으로 넘깁니다. |
| 1.1 | `RequestRecord.read` | `sbmig/web/contract.py` | Main이 업로드 때 쓴 `control/request.json`을 읽습니다. 파일이 없으면 Main이 받은 업로드가 아니므로 Worker가 거절합니다. |
| 1.2 | `record_value_problems` | `sbmig/web/worker.py` | `request.json`의 실행 방식과 처리 방법이 아는 값인지 봅니다. |
| 1.3 | `verify_request` | `sbmig/web/contract.py` | 웹 이미지와 빌드 이미지가 같은 버전인지, 받은 입력이 그대로인지 확인합니다. zip sha256과 run id는 `request.json`과 비교합니다. 설정 해시와 sbmig 버전은 이 Job을 만든 Main이 `state.json`에 쓴 값과 비교합니다. 다르면 다른 점을 적은 문장 목록과 `IMAGE_DIFFERS_HINT`를 돌려줍니다. |
| 1.4 | `check_environment` | `sbmig/web/worker.py` | Main과 이 파드의 환경 변수가 같은지 확인합니다. `state.json`의 환경 변수 해시(`env_pins`)를 이 파드에서 계산한 해시와 비교하고, `SBMIG_CONFIG`, `SBMIG_STOP_AFTER`, `SBMIG_LLM_PROVIDER`, `SBMIG_FLOW`, `SBMIG_FRAMEWORK_MODE`는 `request.json`과도 비교합니다. 결과에는 변수 이름만 담고 값은 담지 않습니다. |
| 1.5 | `_refuse` | `sbmig/web/worker.py` | 실행을 거절하고 그 사유를 남깁니다. 파드 로그(`REFUSED: …`), 저널 `worker_refused`, `job-status.json`(exit 3) 세 곳에 씁니다. |
| 1.6 | `install_stop_signals` | `sbmig/web/worker.py` | 종료 신호를 받을 처리기를 겁니다. 파드의 PID 1은 처리기가 없으면 SIGTERM을 무시하기 때문입니다. |
| 2 | `_run` | `sbmig/web/worker.py` | 자식 명령을 만들어 실행하고, 끝나면 `job-status.json`을 씁니다. 자식이 실패하거나 예외가 나도 이 파일을 씁니다. |
| 2.1 | `write_paths_yml` | `sbmig/web/worker.py` | 자식이 마지막 `--config`로 읽을 `worker-paths.yml`을 씁니다. `SBMIG_KB_DIR`이 있으면 KB 위치인 `kb.dir`을 넣습니다. `SBMIG_WORKER_LLM_RECORDS=1`이 아니면 LLM과 주고받은 원문을 기록하지 않게 합니다. |
| 2.2 | `resolve_configs` | `sbmig/web/worker.py` | 자식에게 넘길 설정 파일 경로를 정합니다. `SBMIG_CONFIG`가 있으면 그 값을 쓰고, 없으면 `request.json`의 설정 이름을 `<repo>/config/` 아래 경로로 바꿔 씁니다. |
| 2.3 | `build_command` | `sbmig/web/worker.py` | 위 「Worker가 자식에게 넘기는 값」대로 자식 명령을 만듭니다. 모양은 `python -m sbmig.cli run <zip> --config … --config worker-paths.yml --out <out> --run-id <id> [--stop-after] [--llm-provider] [--flow remediation] [--framework-mode …]`입니다. 실행 방식이 `remediation`이면 `--framework-mode`는 붙이지 않습니다. |
| 2.4 | `child_environ` | `sbmig/web/worker.py` | 자식에게 넘길 환경 변수를 만듭니다. 출력 마스킹을 켜는 `SBMIG_REDACT_OUTPUT=1`은 항상 넣습니다. `SBMIG_WORKER_LLM_RECORDS=1`이 아니면 LLM 원문을 쓸 폴더를 가리키는 변수를 뺍니다. |
| 2.5 | `apply_slot_repo` | `sbmig/web/worker.py` | 동시에 도는 실행이 Maven 로컬 저장소를 함께 쓰지 않도록 슬롯마다 나눕니다. 슬롯 2번부터 `<저장소>-slot<k>`를 쓰며, 이 경로는 자식 환경에만 넣습니다. 폴더를 만들 수 없으면 파드 안의 임시 저장소를 쓰고, 그것도 만들 수 없으면 1번 슬롯과 같은 저장소를 씁니다. 저널에는 `worker_slot`을 남깁니다. |
| 2.6 | `default_run_child` | `sbmig/web/worker.py` | 자식을 실행하고 자식의 종료 코드를 돌려줍니다. 자식의 출력은 한 줄씩 마스킹해서 파드 로그로 보냅니다. 종료 신호나 예외가 나면 자식과 그 아래 프로세스를 모두 끝낸 뒤 다시 던집니다. |
| 3 | `redact_run_dir` | `sbmig/web/redact.py` | 끝난 실행 폴더의 텍스트 파일에서 비밀 값을 가립니다. Main은 이 마스킹이 끝나기 전까지 결과 파일을 내주지 않습니다. |
| 4 | `last_result_line` | `sbmig/web/worker.py` | 자식이 `sbmig.log`에 남긴 마지막 `SBMIG-RESULT` 줄을 찾습니다. Worker는 이 줄을 파드 로그에 다시 출력합니다. |
| 5 | `JobStatus.write` | `sbmig/web/contract.py` | 실행 결과를 `job-status.json`에 씁니다. 임시 파일에 다 쓴 뒤 이름을 바꿉니다. 자식의 종료 코드, run id, 시도 번호, sbmig 버전, 오류가 들어갑니다. Main은 이 파일로 결과를 받습니다. |
| 6 | `stop_process_tree` | `sbmig/web/worker.py` | 자식이 도는 중에 SIGTERM이 오면 자식과 그 아래 프로세스를 모두 끝냅니다. 따로 세션을 연 Maven도 포함합니다. 먼저 신호를 보내고, `TERM_GRACE_S`가 지나도 남아 있으면 SIGKILL로 끝냅니다. |
| 6.1 | `_finish_terminated` | `sbmig/web/worker.py` | 종료 신호로 끊긴 실행의 결과 파일을 씁니다. 실행 폴더를 마스킹한 뒤 `job-status.json`에 exit 3과 `the Worker was terminated by …` 오류를 씁니다. 이관이 이미 끝난 뒤였으면 그 결과 줄을 오류 문장에 붙입니다. |

읽는 것 / 쓰는 것: `control/request.json`, `control/state.json`, `source.zip`, 환경 변수를 읽습니다. 쓰는 것은 `worker-paths.yml`,
`job-status.json`과 저널 `worker_started`, `worker_slot`, `worker_env_differs`, `worker_refused`, `worker_finished`입니다.
2절에 나오는 파일은 모두 자식 `run`이 씁니다.

멈추거나 실패하는 경우:
- 버전이나 설정 해시가 다르면 거절하고 exit 3으로 끝납니다. 화면에는 「웹 파드와 빌드 파드의 프로그램 버전이 서로 달라 진행하지 않았습니다.」로 시작하는 문장(`IMAGE_DIFFERS_KO`)이
  나옵니다. 이때는 두 이미지를 함께 다시 만들어 올리고 웹 파드를 재시작합니다.
- 환경 변수가 다를 때는 정책 `SBMIG_JOB_ENV_PIN`의 값에 따릅니다. `refuse`면 거절하고, `warn`이면 저널에 이름만 남기고 계속하고, `off`면 비교하지 않습니다.
- Worker의 종료 코드는 중단이면 3, 빌드 실패이고 `SBMIG_FAIL_JOB_ON_BUILD_FAIL=1`이면 2, 그 밖은 0입니다. 그래서 빌드가 실패한 실행도 Job은 보통 Succeeded로
  보입니다. 실제 결과는 `job-status.json`의 종료 코드를 봐야 합니다.

### 1.6 화면이 진행 상황을 받는 방법

언제 도는지: 화면이 실행을 열 때 돕니다. 먼저 `GET /api/runs/{id}`로 상태를 한 번 받고, 이어서 `GET /api/runs/{id}/events`를 열어 서버가 보내는 이벤트(SSE)를 계속
받습니다. 화면(`sbmig/web/static/agent.html`)은 CDN이나 웹 폰트를 쓰지 않는 파일 하나입니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `create_app` | `sbmig/web/app.py` | 실행 상태를 답하는 `GET /api/runs/{run_id}`와 이벤트를 보내는 `/events` 라우트입니다. id는 `RUN_ID_RE`로 검사합니다(`_check_id`). SSE 응답에는 `X-Accel-Buffering: no`를 붙여서, 앞단 프록시가 이벤트를 모아 두었다가 한꺼번에 보내지 않게 합니다. |
| 2 | `RunManager.status` | `sbmig/web/runs.py` | 화면에 보여 줄 실행 상태를 dict로 만듭니다. 실행이 메모리에 있으면 그 값을 쓰고, 없으면 `control/state.json`, `web-status.json`, `job-status.json`, 저널의 `job_created`, 폴더 순으로 찾아봅니다. `report.json`이 있으면 성공 여부, 차단 오류(sbmig가 더 고치지 않기로 한 오류)와 미해결 오류의 수, 남은 오류와 해결한 오류의 수, LLM 호출 수, 중단 사유(한국어 `abort_reason_ko`), 조치 요약, 내려받을 파일 목록도 담습니다. |
| 3 | `RunManager.events` | `sbmig/web/runs.py` | 화면에 보낼 이벤트를 차례로 만들어 내는 SSE 생성기입니다. 처음에 `status`를 보내고, 메모리의 `node` / `error` 이벤트와 `journal.jsonl`, `sbmig.log`의 새 줄을 시각순으로 섞어 보냅니다. 상태나 대기 순번이 바뀌면 `status`를 다시 보냅니다. 15초 동안 보낼 것이 없으면 `ping`을 보냅니다. 실행이 끝나면 `report`(report.md 본문), `status`, `end`를 보냅니다. |
| 3.1 | `_new_lines` | `sbmig/web/runs.py` | 파일에 새로 붙은 줄 가운데 끝까지 쓰인 줄만 읽습니다. 아직 줄바꿈이 없는 마지막 줄은 다음에 읽습니다. |
| 3.2 | `RunManager._push` | `sbmig/web/runs.py` | in-process 실행의 이벤트를 메모리에 쌓고, 기다리는 SSE를 깨워 바로 보내게 합니다. 출력 마스킹이 켜져 있으면 이벤트도 마스킹합니다. |
| 4 | `RunManager.events` | `sbmig/web/runs.py` | 빌드 파드가 쓴 저널의 `graph_node_end` 줄을 화면의 `node` 이벤트로 바꿔 보냅니다. Job 모드의 실행이나 지난 실행을 화면에 보여 줄 때 씁니다. 조치를 시작하지 않은 remediation 노드는 `not_started`로 표시해서 화면이 완료로 그리지 않게 합니다. |
| 5 | `_jsonable` | `sbmig/web/runs.py` | 노드가 돌려준 값(그래프 상태에서 바뀐 항목)을 JSON으로 보낼 수 있게 바꿉니다. 2만 자를 넘으면 키 이름만 보냅니다. |

읽는 것 / 쓰는 것: `journal.jsonl`, `sbmig.log`, `report.json`, `report.md`, `control/` 아래 파일을 읽기만 합니다.

멈추거나 실패하는 경우: 모르는 실행은 404입니다. 서버가 종료되면 `end`에 `reason: server shutdown`을 담아 보내고 연결을 끊습니다. 브라우저는 나중에 다시 연결합니다.

### 1.7 중지

언제 도는지: 화면이 `POST /api/runs/{id}/stop`을 보낼 때 돕니다. 실행은 그래프 노드 사이나 수정 루프의 빌드 라운드 사이에서만 멈춥니다. 진행 중인 Maven 빌드나 LLM 호출은 끊지
않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `RunManager.stop` | `sbmig/web/runs.py` | 실행에 중지 요청 표시(`cancel`)를 세웁니다. Job 모드에서 아직 대기 중이면 바로 줄에서 빠지고 Job 없이 `stopped`로 끝납니다. 모르는 실행이거나 이미 끝난 실행이면 False를 돌려줍니다. |
| 2 | `RunManager._run_thread_body` | `sbmig/web/runs.py` | in-process에서 노드가 하나 끝날 때마다 `cancel`을 보고 멈출지 정합니다. 최종 빌드(verify 묶음), finalize, remediation 노드가 끝난 뒤에 온 요청은 무시하고 정상으로 끝냅니다. 그 전에 온 요청이면 멈춥니다. |
| 2.1 | `_mark_stopped` | `sbmig/web/runs.py` | 사용자가 멈췄다는 사실을 아직 파일로 쓰지 않은 보고서 객체에 적습니다. `stopped by user (web UI) …` 사유로 `_abort`를 기록하며, 종료 코드는 3이 됩니다. |
| 2.2 | `_finalize_stopped` | `sbmig/web/runs.py` | 멈춘 실행의 보고서 파일을 씁니다. 그래프 엔진이 닫히면서 이미 썼으면 아무것도 하지 않습니다. |
| 3 | `RunManager._watch_job` | `sbmig/web/runs.py` | Job 모드에서 빌드 파드에 중지를 알립니다. `<run dir>/stop.request`를 쓰고 저널에 `stop_request_sent`를 남깁니다. 파드가 아직 시작하지 않았으면 Job을 바로 지웁니다(`_delete_before_start`). 이미 시작했으면 Worker가 스스로 멈추기를 `SBMIG_JOB_STOP_GRACE_S`(기본 2700초) 동안 기다린 뒤 이 요청의 라벨이 붙은 Job만 지웁니다. |
| 4 | `stop_requested` | `sbmig/graph/engine.py` | 빌드 파드의 그래프 엔진이 노드 사이에서 `stop.request` 파일이 있는지 봅니다. 파일이 있을 때 실행을 중단하는 일은 2.4의 `_user_stop_fn`과 `Orchestrator.late_stop`이 합니다. |
| 5 | `Orchestrator._stop_file_abort` | `sbmig/loop/orchestrator.py` | inline 엔진이 단계 묶음 사이에서 중지 요청 파일을 보고 실행을 멈춥니다. 보는 파일과 멈추는 방식은 그래프 엔진과 같습니다. |

읽는 것 / 쓰는 것: `stop.request`는 Main이 쓰고 Worker 쪽 엔진이 읽습니다. 저널에는 `stop_request_sent`, `stop_request`,
`job_deleted_before_start`, `job_deleted`를 남깁니다.

멈추거나 실패하는 경우: 멈춘 실행은 최종 빌드를 하지 않으며, 플래그 `aborted`가 붙고 exit 3으로 끝납니다. 화면은 이 실행을 실패 색이 아니라 주의 색으로 보여 줍니다(`status`의
`user_stop`). 파드가 시작하기 전에 지운 실행은 `stop_reason_ko`를 한 줄 보여 줍니다.

### 1.8 웹 파드 재시작과 실행 이어받기

언제 도는지: Job 모드의 `RunManager`가 만들어질 때 한 번 돕니다. in-process 실행은 서버와 함께 끝나므로 이어받을 것이 없습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `RunManager.recover` | `sbmig/web/runs.py` | 끝나지 않은 실행을 찾아 작업 스레드를 다시 시작합니다. `<out>/*/control/state.json`과 `remediation-resume.json`을 읽어 끝나지 않은 상태만 모읍니다. Job이 있을 수 있는 실행(슬롯을 가졌던 실행)을 먼저 `_resume`에 넘기고, `queued` 실행은 그 뒤에 업로드 시각 순으로 넘깁니다. |
| 1.1 | `ControlState.read` | `sbmig/web/contract.py` | `control/state.json`이나 `remediation-resume.json`을 읽습니다. 읽을 수 없으면 `recover`가 로그만 남기고 건너뜁니다. |
| 2 | `RunManager._resume` | `sbmig/web/runs.py` | 실행 하나를 메모리에 다시 등록하고 작업 스레드를 시작합니다. `queued`였으면 줄 끝에 섭니다. `creating`이었으면 같은 이름의 Job이 있는지 보고 있으면 이어받습니다(`probe`). `created` / `running`이었으면 새 Job을 만들지 않고 이미 있는 Job이 끝나기를 기다립니다(`adopt`). 기록된 슬롯은 동시 실행 한도와 상관없이 다시 잡습니다. |
| 3 | `RunManager._job_exists` | `sbmig/web/runs.py` | 같은 이름의 Job이 있는지 쿠버네티스 API에 묻고, 답이 올 때까지 다시 묻습니다. 라벨이 이 요청의 것이 아니면 이어받지 않습니다. |
| 4 | `RunManager._adopt` | `sbmig/web/runs.py` | 이미 있는 Job을 이 실행의 것으로 이어받습니다. 저널에 `job_adopted`를 쓰고 상태를 `created`로 맞춥니다. 그 뒤로는 1.4의 `_watch_job`과 똑같이 감시합니다. |
| 5 | `RunManager.shutdown` | `sbmig/web/runs.py` | 서버가 내려갈 때 열린 SSE 연결을 끝내고, in-process 실행에 중지를 요청하고, 남은 Maven 프로세스를 끕니다. Job은 클러스터에서 계속 돕니다. 그래서 Job을 지켜보던 스레드는 `control/state.json`을 고치지 않고 끝납니다(`keep_state`). |

읽는 것 / 쓰는 것: `control/state.json`, `control/request.json`, `control/remediation-resume.json`입니다.

멈추거나 실패하는 경우: `local-job`의 끝나지 않은 실행은 자식 프로세스가 서버와 함께 끝났으므로 `lost`(`LOCAL_LOST`)로 기록합니다. Job이 밖에서 지워졌으면 `lost`, 중지 요청
뒤에 사라졌으면 `stopped`가 됩니다.

### 1.9 결과와 보고서 내려받기

언제 도는지: 화면에서 결과 칸의 단추를 누를 때 돕니다. 관리자 페이지(`/admin`)와 코드 변경 화면도 같은 실행 폴더를 읽습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `create_app` | `sbmig/web/app.py` | 결과 파일을 내려 주는 `GET /api/runs/{run_id}/files/{name}` 라우트입니다. `SERVED_FILES`(report.md, report.json, result.zip, sbmig.log, journal.jsonl, changes.patch, plan.json, profile.json, errors.md, errors.jsonl)에 있는 이름만 내줍니다. zip, csv, jsonl과 `?download`가 붙은 요청은 첨부 파일로 보내고, 그 밖은 브라우저에서 바로 보여 줍니다. 첨부할 때 `report.md` / `report.json`은 `migration-report.md` / `migration-report.json`(`DOWNLOAD_NAMES`)이라는 이름으로 내려갑니다. |
| 2 | `RunManager.file_withheld` | `sbmig/web/runs.py` | 파일을 아직 내주면 안 되는지 확인합니다. 마지막 마스킹이 끝나지 않은 실행이면 `sbmig.log`와 `journal.jsonl`만 내주고 나머지는 409로 거절합니다. 두 파일은 기록할 때 이미 마스킹되어 있습니다. |
| 3 | `RunManager.project_name` | `sbmig/web/runs.py` | 업로드할 때 입력한 프로젝트명을 찾습니다. |
| 3.1 | `zip_download_name` | `sbmig/web/contract.py` | `result.zip`을 내려받을 때 쓸 이름을 `<프로젝트명>-migration.zip`처럼 만듭니다. 실행 폴더 안의 파일 이름은 바뀌지 않습니다. |
| 4 | `create_codediff_router` | `sbmig/web/codediff.py` | 「코드 변경」 화면이 쓰는 `/api/runs/{run_id}/codediff…` 라우트를 만듭니다. 빌드 파드가 남긴 `codediff/`와 `result.zip`만 읽습니다. 웹 파드는 git을 돌리지 않습니다. |
| 5 | `create_admin_router` | `sbmig/web/admin.py` | 관리자 페이지의 라우트(실시간 진행과 로그, 프로젝트별 토큰 사용량, 로그 ZIP, 올린 원본 ZIP)를 만듭니다. 사이트에 들어온 사람에게도 관리자 로그인을 한 번 더 요구합니다. |
| 5.1 | `LiveView.listing` | `sbmig/web/admin.py` | 관리자 화면의 실시간 목록에 보일 실행을 고릅니다. 진행 중이거나 대기 중인 실행과 최근에 끝난 실행을 최신순으로 돌려줍니다. 50건(`LIVE_MAX_RUNS`)을 넘으면 실행 중, 대기, 최근에 끝난 순서로 남기고, 뺀 건수를 함께 알려 줍니다. |
| 6 | `create_app` | `sbmig/web/app.py` | 메인 화면을 내주는 `GET /`, 왼쪽 아래에 보일 이름을 답하는 `GET /api/me`, 올리려는 ZIP이 사내 프레임워크 프로젝트인지 미리 답하는 `POST /api/inspect` 라우트입니다. 화면은 브라우저에서 ZIP의 pom.xml만 꺼내 보내므로 파일을 두 번 올리지 않습니다. 메인 화면과 관리자 페이지는 같은 로그인 확인을 지납니다. |
| 6.1 | `check_upload` | `sbmig/web/inspect.py` | 화면이 보낸 pom 내용과 jar 이름에서 사내 프레임워크를 찾습니다. 실행이 쓰는 `detect_framework`와 같은 규칙으로 봅니다. 확인하지 못했으면 `null`을 답하고, 화면이 요청자에게 묻습니다. 본문 크기, pom 수, 속성을 풀어 쓴 길이에 상한이 있습니다. |
| 6.2 | `name_of_answer` | `sbmig/web/sso.py` | SSO 답에서 `SBMIG_SSO_NAME_ITEM`번째 항목을 이름으로 꺼냅니다. 이름은 메모리에만 두고 본인 화면에만 보냅니다. |

읽는 것 / 쓰는 것: 실행 폴더의 결과 파일(5절 표)을 읽습니다. 멈추거나 실패하는 경우: 모르는 이름이나 없는 파일은 404, 마스킹이 끝나기 전이면 409입니다.

## 2. 이관을 돌리는 프로세스가 오케스트레이터를 부르기까지

이관을 실제로 돌리는 프로세스는 모드마다 다릅니다.
- Job 모드(`k8s-job`, `local-job`): 빌드 파드의 Worker가 띄운 자식 `python -m sbmig.cli run`(1.5)이 돌립니다. 자식은 `_main`을 거쳐 `run`으로
  들어가고, `Orchestrator.run`이 엔진 설정 `loop.engine`에 따라 그래프 엔진이나 inline 엔진을 고릅니다.
- in-process: 웹 프로세스가 직접 돌립니다. `RunManager.start_file`(1.3)이 설정, 작업 공간, 오케스트레이터를 만들고, 작업 스레드의 `_run_thread_body`가
  `stream_graph`로 그래프를 돌립니다. 이 경로는 `loop.engine` 값과 상관없이 그래프 엔진을 씁니다. LangGraph를 불러올 수 없으면 `Orchestrator.run`으로 넘깁니다.
  그때도 `loop.engine`이 `inline`일 때만 inline 엔진으로 돌고, 기본값 `graph`면 `internal error`로 중단됩니다(exit 3).

### 2.1 실행 값 검사와 설정 겹치기

언제 도는지: 업로드를 받을 때 `RunManager.start_file`이 웹 파드의 환경으로 한 번 돕니다. 이것은 모든 모드가 같습니다. Job 모드에서는 자식 `run`이 시작할 때 빌드 파드의 환경으로
한 번 더 돕니다. 설정은 아래 순서로 겹치고, 뒤에 오는 값이 앞의 값을 이깁니다. 먼저 이미지 안의 `config/default.yml`을 읽고, 그 위에 서버가 고른 설정 파일을 겹칩니다. 이 파일은 웹
파드의 기본 설정 이름이고, Job 모드에서는 `SBMIG_CONFIG`로 넘어간 경로입니다. Job 모드에서는 마지막 파일로 `worker-paths.yml`을 겹칩니다. 그다음이 쿠버네티스 ConfigMap이나 컨테이너 환경에서 온
`SBMIG_<절>__<키>` 환경 변수이고, 그다음이 실행별 값(업로드의 `llm_provider`)입니다. 마지막으로 `${VAR}`를 실제 값으로 바꿉니다. 환경 변수가 yml보다 위라서,
`worker-paths.yml`에 적힌 값도 같은 키의 환경 변수가 있으면 환경 변수가 이깁니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_main` | `sbmig/cli.py` | Job 모드에서 자식 `run`보다 먼저 돌면서 콘솔 출력, 마스킹, 로그를 설정합니다(1.1의 `_main`과 같은 함수). Worker가 자식 환경에 `SBMIG_REDACT_OUTPUT=1`을 늘 넣으므로 자식은 언제나 마스킹을 켠 채로 돕니다. 마스킹을 설치하지 못하면 자식은 exit 3으로 끝납니다. |
| 1.1 | `install_redaction_if_requested` | `sbmig/cli.py` | `SBMIG_REDACT_OUTPUT=1`이면 로그와 콘솔에 비밀 값을 가리는 마스킹 필터를 겁니다. |
| 2 | `run` | `sbmig/cli.py` | Job 모드의 자식이 이관을 시작하는 명령입니다. Worker가 넘긴 값을 받아 `--llm-provider`를 설정 덮어쓰기 값 `llm.provider`로 바꿉니다. Worker는 그 밖의 설정 덮어쓰기 값을 넘기지 않습니다. |
| 2.1 | `parse_stop_after` | `sbmig/loop/orchestrator.py` | `--stop-after`(업로드의 `stop_after`)를 단계(`Phase`)로 바꿉니다. `report` 앞 단계만 받습니다. 웹이 업로드 때 같은 함수로 이미 검사한 값입니다. |
| 2.2 | `check_flow` | `sbmig/loop/orchestrator.py` | `--flow` 값을 `full` / `remediation` 가운데 하나로 바꿉니다(`parse_flow`). `remediation`에 `stop_after`나 `dry_run`이 붙으면 ValueError를 던집니다. |
| 2.3 | `parse_framework_mode` | `sbmig/loop/convert.py` | `--framework-mode` 값을 `reduced` / `convert` / `upgrade` 가운데 하나로 바꿉니다. 빈 값이면 받은 기본값을 쓰고, 기본값도 없으면 `reduced`입니다. |
| 2.4 | `_load` | `sbmig/cli.py` | 설정을 읽습니다. 검증 오류가 있으면 무엇이 틀렸는지 파드 로그에 쓰고 exit 2로 끝냅니다. |
| 3 | `RunManager.start_file` | `sbmig/web/runs.py` | 업로드를 받을 때 웹 프로세스 안에서 같은 검사를 미리 합니다. 모든 모드에서 돌고, Job 모드에서도 Job으로 넘기기 전에 돕니다. `parse_stop_after`와 웹 쪽 `check_flow`로 값을 검사한 뒤, `config/` 아래의 서버 설정 파일과 `llm_provider` 덮어쓰기 값으로 `load_config`를 부릅니다. |
| 4 | `load_config` | `sbmig/core/config.py` | 위 순서대로 설정을 겹쳐 하나로 만듭니다. `.env`가 있으면 그 전에 환경 변수로 읽습니다(`load_dotenv_files`). |
| 4.1 | `deep_merge` | `sbmig/core/config.py` | yml 파일들을 안쪽 키까지 합칩니다. 같은 키가 있으면 뒤 파일의 값이 이깁니다. |
| 4.2 | `_apply_env_overrides` | `sbmig/core/config.py` | `SBMIG_<절>__<키>` 환경 변수를 설정 키로 바꿔 덮어씁니다. 쿠버네티스 ConfigMap의 설정이 이렇게 들어옵니다. |
| 4.3 | `merge_explicit` | `sbmig/core/config.py` | 실행별 값(`llm.provider`)을 환경 변수보다 위에 합칩니다. 환경 변수 값을 덮어쓰게 되면 INFO 한 줄을 남깁니다. |
| 4.4 | `_warn_unknown_keys` | `sbmig/core/config.py` | yml의 키와 `SBMIG_*__*` 환경 변수 이름에 오타가 있으면 경고로 모읍니다. 경고는 `cfg._config_warnings`에 남고, 접수 단계가 실행 로그에 다시 씁니다. |

읽는 것 / 쓰는 것: `config/default.yml`, 서버가 고른 `config/*.yml`, `worker-paths.yml`(Job 모드), `SBMIG_*` 환경 변수를 읽습니다.

멈추거나 실패하는 경우:
- 모든 모드: 업로드할 때 값이나 설정이 틀리면 400으로 거절하고 실행 폴더를 남기지 않습니다.
- Job 모드: 값과 설정은 웹이 업로드 때 이미 검사했고 Worker가 `request.json`과 다시 비교합니다. 그래도 빌드 파드의 환경 변수나 `worker-paths.yml` 때문에 설정 검증이
  실패할 수 있습니다. 그러면 자식이 exit 2로 끝나고 보고서가 없습니다. 그 종료 코드가 `job-status.json`을 거쳐 실행의 종료 코드가 됩니다.

### 2.2 작업 공간과 git 스냅샷

언제 도는지: 설정을 읽은 직후 한 번 돕니다. Job 모드에서는 자식 `run`이 `source.zip`으로, in-process에서는 `RunManager.start_file`이 `_uploads/`의
zip으로 부릅니다. git 스냅샷은 `full` 실행에서만, 오케스트레이터의 접수 단계가 맨 먼저 만듭니다. `remediation` 실행은 프로젝트를 바꾸지 않아서 git 저장소를 만들지 않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `ZipLimits.from_config` | `sbmig/core/workspace.py` | 설정의 `intake.*`에서 zip 풀기 한도(전체 크기, 항목 크기, 압축률)를 만듭니다. |
| 2 | `Workspace.from_input` | `sbmig/core/workspace.py` | 업로드 zip을 풀어 작업할 복사본 `<out>/<run id>/project`를 만듭니다. `.git`, `.idea`, `*.iml`, `.DS_Store`, `__MACOSX`와 빌드 출력인 `target/`은 빼고 복사합니다. |
| 2.1 | `_safe_extract` | `sbmig/core/workspace.py` | zip을 임시 폴더에 풉니다. 임시 폴더 밖을 가리키는 항목이 있으면 `ValueError`를, 한도를 넘으면 `ZipRefused`를 던집니다. |
| 2.2 | `_detect_project_root` | `sbmig/core/workspace.py` | 푼 폴더에서 프로젝트 루트를 찾습니다. 최상위 폴더가 하나뿐이면 그 안으로 들어가고, 빌드 파일(pom.xml, Gradle, build.xml)이 보이면 거기서 멈춥니다. |
| 2.3 | `Workspace.journal` | `sbmig/core/workspace.py` | `journal.jsonl`에 `intake`(원본 경로, 프로젝트 폴더) 한 줄을 씁니다. zip이 한도를 넘었으면 대신 `intake_refused`를 씁니다. 이때 만들어지는 작업 공간에는 빈 `project/`와 거절 사유 `intake_refusal`만 있습니다. |
| 3 | `attach_file_log` | `sbmig/cli.py` | 실행 폴더의 `sbmig.log`에 DEBUG 로그를 남기기 시작합니다. Job 모드에서는 자식 `run`이 부르고, in-process에서는 작업 스레드가 같은 함수를 부릅니다(1.3). 문제를 보고할 때 사람이 보내는 파일이 이 로그입니다. |
| 4 | `Orchestrator.__init__` | `sbmig/loop/orchestrator.py` | 설정과 작업 공간을 받아 오케스트레이터를 만듭니다. 분석기, Maven 실행기, LLM 클라이언트, KB 객체는 처음 쓸 때 만듭니다. Job 모드의 자식은 업로드 zip을 `source`로 함께 넘깁니다. `remediation` 실행이 조치에 넘길 원본입니다. |
| 5 | `refuse_intake` | `sbmig/cli.py` | Job 모드에서 zip이 풀기 한도를 넘은 실행(`ws.intake_refusal`)을 보고서만 쓰고 끝냅니다. run guard를 열고 `_abort`만 기록하며, Maven과 LLM은 부르지 않습니다. in-process에서는 이 경우 업로드를 400으로 거절합니다. |
| 6 | `Workspace.git_init` | `sbmig/core/workspace.py` | 올린 그대로의 프로젝트를 git 첫 커밋으로 남깁니다. 접수 단계(`Orchestrator._step_intake`)가 맨 먼저 부릅니다. 프로젝트를 브랜치 `sbmig/<run id>`의 git 저장소로 만들고, `.gitignore`와 `.git/info/attributes`를 맞춘 뒤 `sbmig: as-is snapshot` 커밋을 만듭니다. `.gitignore`가 UTF-8이면 없는 줄만 더해 다시 쓰고, UTF-8이 아니면 6.2의 함수에 맡깁니다. |
| 6.1 | `Workspace._gitignore_lines` | `sbmig/core/workspace.py` | 루트 `.gitignore`에 넣을 줄의 목록을 만듭니다. pom 옆의 `target/`, `*.class`, `.sbmig/`, 빌드가 만드는 파일(`GENERATED_IGNORES`)이 들어갑니다. 올린 프로젝트에 이미 있던 생성 파일은 뺍니다. 소스 패키지 안에 있는 `target` 폴더는 무시하지 않습니다. |
| 6.2 | `Workspace._append_gitignore_bytes` | `sbmig/core/workspace.py` | UTF-8로 읽을 수 없는 `.gitignore`의 끝에 필요한 줄만 바이트로 덧붙입니다. 원래 있던 바이트는 바꾸지 않고, 줄바꿈도 그 파일이 쓰던 것을 따릅니다. 실행은 멈추지 않고 경고 로그만 남습니다. |
| 6.3 | `Workspace.commit` | `sbmig/core/workspace.py` | `project/`의 바뀐 파일을 모두(`paths`를 주면 그 파일만) 커밋하고 HEAD의 해시를 돌려줍니다. `paths`가 없으면 `.gitignore`가 무시하는 jar도 `target/` 같은 빌드 출력 폴더 밖에 있으면 커밋에 넣습니다(`_force_add_ignored_jars`). |
| 6.4 | `Workspace._git_bytes` | `sbmig/core/workspace.py` | git 명령 하나를 실행합니다. 프롬프트, 서명, 훅은 끄고 작성자는 `sbmig`로 고정합니다. `GIT_TIMEOUT_S`(600초)가 지나면 타임아웃으로 끊습니다. |

읽는 것 / 쓰는 것:
- 쓰는 것은 `<run dir>/project/`(복사본, `.git` 포함), `<run dir>/logs/`(빈 폴더), `journal.jsonl`의 `intake` 또는 `intake_refused`,
  `sbmig.log`입니다.
- 실행 폴더에 `dump-threads` 파일이 생기면 스레드 덤프를 남깁니다. `Workspace.__init__`이 이 파일을 감시하게 해 둡니다.

멈추거나 실패하는 경우:
- `project/` 폴더가 이미 있으면 `FileExistsError`가 나고 보고서가 없습니다.
- Job 모드에서 zip이 한도를 넘으면 보고서에 `run aborted: <사유>`와 플래그 `aborted`를 남기고 exit 3으로 끝납니다.
- 백신 잠금이나 전역 훅 때문에 git이 막히면 `GitError`가 나고, run guard가 `internal error`로 중단을 기록합니다.

### 2.3 엔진 고르기와 run guard

언제 도는지: 실행마다 한 번 돕니다. run guard는 실행 전체를 감싸고, 정상으로 끝나든 예외로 끝나든 보고서를 쓰는 `_finalize`를 부릅니다. Job 모드의 자식은 `Orchestrator.run`으로 들어가고, 여기서 설정
`loop.engine`(기본 `graph`)에 따라 엔진을 고릅니다. in-process에서는 `stream_graph`가 `_check`와 `_guard`로 같은 run guard를 직접 엽니다.
`inline` 엔진은 LangGraph 없이 같은 `step_*` 메서드를 같은 순서로 부릅니다. 이관의 보고서와 종료 코드는 같습니다. 다른 점은 셋입니다. 그래프 엔진은 저널에 `graph_node` 줄을 더 쓰고, 접수, 분석, 계획 앞에서도 중지 요청을 보고,
이관 뒤 조치까지 이어서 합니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.run` | `sbmig/loop/orchestrator.py` | 이관을 한 번 실행하고 보고서(`RunReport`)를 돌려줍니다. 실행 방식과 처리 방법을 검사한 뒤 run guard 안에서 엔진을 고릅니다. Job 모드의 자식이 부르며, in-process에서는 LangGraph를 불러올 수 없을 때만 부릅니다. |
| 1.1 | `check_flow` | `sbmig/loop/orchestrator.py` | 실행 방식과 `stop_after`를 함께 쓸 수 있는지 다시 검사합니다. |
| 1.2 | `Orchestrator.check_framework_mode` | `sbmig/loop/orchestrator.py` | 처리 방법 값을 검사합니다. 비어 있으면 설정 `framework.mode`를 씁니다. |
| 2 | `_check` | `sbmig/graph/engine.py` | in-process에서 `stream_graph`가 실행 방식을 검사할 때 부릅니다. 이미 `Orchestrator.run` 안에서 돌고 있으면 그 실행의 방식을 씁니다. |
| 3 | `_guard` | `sbmig/graph/engine.py` | in-process에서 run guard가 아직 열려 있지 않으면 `_run_guard`를 엽니다. 처리 방법은 고른 경우에만 넘깁니다. |
| 4 | `Orchestrator._run_guard` | `sbmig/loop/orchestrator.py` | 실행이 예외로 끝나도 `_finalize`를 부릅니다. 시작할 때 새 `RunReport`를 만들고, 앞 실행의 빌드 결과와 오류 목록을 비웁니다. 고르지 않은 처리 방법을 쓸 수 없을 때 다른 값으로 바꾸는 규칙(3절)도 여기 있습니다. |
| 4.1 | `begin_run` | `sbmig/build/target_boot.py` | 이 실행에서 목표 Spring Boot 버전을 한 번만 정해 끝까지 쓰게 합니다. 실행이 끝나면 `end_run`이 그 버전을 지웁니다. |
| 4.2 | `Workspace.journal` | `sbmig/core/workspace.py` | 실행이 어떤 방식으로 시작했는지 저널에 남깁니다. `full`이면 `framework_mode` 줄(`framework_mode`, `chosen`, 대체했으면 `fallback`)을 쓰고, `remediation`이면 `flow` 줄을 씁니다. |
| 4.3 | `Orchestrator._web_project_name` | `sbmig/loop/orchestrator.py` | `remediation` 실행의 보고서 제목으로 쓸 프로젝트명을 찾습니다. 이 실행에는 분석 단계가 없어서 웹에서 입력한 이름을 씁니다(`display_project`). |
| 5 | `Orchestrator.refused_at_intake` | `sbmig/loop/orchestrator.py` | 작업 공간이 접수에서 거절되었으면 그 사유로 `_abort`하고 아무 단계도 돌리지 않습니다. |
| 6 | `run_graph` | `sbmig/graph/engine.py` | 그래프를 만들어 `invoke`로 끝까지 돌립니다. Job 모드에서 `loop.engine: graph`일 때 씁니다. run guard가 이미 열려 있으면 다시 열지 않습니다. |
| 7 | `Orchestrator._run` | `sbmig/loop/orchestrator.py` | LangGraph 없이 이관 단계를 차례로 부릅니다. `loop.engine: inline`이고 실행 방식이 `full`일 때 씁니다. `step_intake`, `step_analyze`, `step_plan`을 부르고, 단계 묶음마다 `step_phase`를 부른 뒤 `late_stop`, `step_finish`로 끝냅니다. 묶음 사이마다 `stop.request`가 있는지 봅니다(`_stop_file_abort`). |
| 7.1 | `Orchestrator._note_inline_remediation` | `sbmig/loop/orchestrator.py` | inline 엔진이라서 이관 뒤 조치를 하지 않았다는 사실을 남깁니다. 그래프 엔진이었다면 조치로 이어 갔을 실행에만 `remediation_skipped`(`inline_engine`)를 씁니다. |
| 8 | `Orchestrator._run_remediation_flow` | `sbmig/loop/orchestrator.py` | inline 엔진으로 취약점 조치만 하는 실행을 돌립니다. `loop.engine: inline`이고 실행 방식이 `remediation`일 때 쓰며, `step_intake` 뒤에 `step_remediation`만 부릅니다. |
| 9 | `Orchestrator._abort` | `sbmig/loop/orchestrator.py` | 실행이 중단되었다는 사실을 기록합니다. 플래그 `aborted`, 후속 조치 `run aborted: <사유>`, ERROR 로그 `run aborted: …`, 저널 `abort`를 남깁니다. |
| 10 | `Orchestrator._final_build_after_abort` | `sbmig/loop/orchestrator.py` | 중단된 실행도 마지막 빌드 결과를 남기도록 최종 `mvn clean package`를 한 번 돌립니다(빌드 게이트). 계획을 세운 뒤 예외나 빠진 Python 패키지(`MissingComponentError`)로 중단되었고, 최종 빌드의 결과가 아직 없을 때 돕니다. `loop.always_final_verify`가 켜져 있어야 합니다. 수정 루프는 돌리지 않습니다. |
| 11 | `Orchestrator._finalize` | `sbmig/loop/orchestrator.py` | 이관이 성공했는지 정하고(`build_succeeded`) `report.md`, `report.json`, `errors.md`, `errors.jsonl`, `changes.patch`, `result.zip`, `codediff/`를 씁니다. `changes.patch`, `result.zip`, `codediff/`는 각각 `report.include_diff`, `report.zip_result`, `report.code_diff`가 켜져 있을 때 만듭니다. 오류 목록은 KB에도 기록합니다. 자세한 내용은 [02-migration.md](02-migration.md)의 마무리 절에서 설명합니다. |
| 11.1 | `Orchestrator._finalize_remediation` | `sbmig/loop/orchestrator.py` | 실행 방식 `remediation`의 성공 여부를 정하고 짧은 보고서를 씁니다. 조치 상태가 `SUCCEEDED`이고 중단되지 않았으면 성공입니다. 오류 목록, KB, patch, `result.zip`은 만들지 않습니다. |
| 12 | `Orchestrator._run_hook` | `sbmig/loop/orchestrator.py` | 설정에 적어 둔 외부 명령을 한 번 실행합니다. 보고서를 쓴 뒤에는 `build.teardown_command`를 실행합니다. 시작할 때의 `build.setup_command`는 `step_intake`가 같은 함수로 실행합니다. |

읽는 것 / 쓰는 것: 저널 `flow`, `framework_mode`, `abort`, `build_hook`, `report`와 실행 폴더의 보고서 파일들(5절 표)을 씁니다.

멈추거나 실패하는 경우:
- 단계 안에서 `_RunAborted`가 나면 조용히 끝납니다. `MissingComponentError`나 다른 예외가 나면 `missing component: …` /
  `internal error: <클래스>: <메시지>`로 중단을 기록한 뒤 최종 빌드를 한 번 시도합니다. 어느 경우든 보고서는 남습니다.
- 같은 오케스트레이터로 run guard를 두 번 열면 `RuntimeError`가 납니다.

### 2.4 그래프 엔진이 이관 단계를 부르는 순서

언제 도는지: Job 모드의 자식은 `run_graph`로, in-process는 `stream_graph`로 들어옵니다. 노드마다 오케스트레이터의 `step_*`를 하나씩 부릅니다. 노드는 예외를 잡지
않고 run guard로 넘깁니다. `full` 실행의 remediation 노드만 예외를 잡아 로그에 남깁니다. 중지 요청이 언제 적용되는지는 1.7에 있습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `build_graph` | `sbmig/graph/engine.py` | 이관 단계를 노드로 이은 그래프를 만듭니다. 실행 방식이 `full`이면 intake, analyze, plan, phase, finalize, remediation 노드를 만들고, `remediation`이면 `_build_remediation_graph`로 넘깁니다. 단계 묶음은 노드들이 함께 보는 `holder`에, 보고서와 수정 루프 객체는 오케스트레이터에 둡니다. 노드 사이로 넘기는 그래프 상태(`MigrationState`)에는 작은 JSON만 둡니다. |
| 1.1 | `_staged` | `sbmig/graph/engine.py` | 노드 함수를 감싸서 로그에 어느 단계인지 표시하고, 노드가 끝난 것을 저널에 남깁니다. 단계 이름은 `intake`, `analyze`, `plan`, 단계 묶음 이름, `report`, `remediation`입니다. 노드가 어떻게 끝나든 `graph_node_end` 줄을 쓰며, Job 모드 화면이 이 줄로 진행을 그립니다. 다만 조치가 꺼진 `full` 실행의 remediation 노드는 쓰지 않습니다. |
| 1.2 | `_user_stop_fn` | `sbmig/graph/engine.py` | 노드를 시작하기 전에 `stop.request`가 있는지 확인하는 함수를 만듭니다. 파일이 있으면 저널에 `stop_request`를 쓰고 `_abort`(사유 `STOP_REQUEST_REASON`)를 기록한 뒤 finalize로 건너뜁니다. |
| 2 | `build_graph` | `sbmig/graph/engine.py` | 접수 단계인 `Orchestrator.step_intake`를 부르는 intake 노드입니다. 실패하거나 `stop_after`가 intake면 finalize로 갑니다(`after_step`). |
| 3 | `build_graph` | `sbmig/graph/engine.py` | 분석 단계인 `Orchestrator.step_analyze`를 부르는 analyze 노드입니다. intake 노드와 같은 규칙으로 finalize로 갈 수 있습니다. |
| 4 | `build_graph` | `sbmig/graph/engine.py` | 계획 단계인 `Orchestrator.step_plan`을 부르고 돌려받은 단계 묶음을 `holder`에 담는 plan 노드입니다. 묶음이 없거나 plan에서 멈추기로 했으면 finalize로 갑니다(`after_plan`). |
| 5 | `build_graph` | `sbmig/graph/engine.py` | 계획의 단계 묶음을 하나씩 실행하는 phase 노드입니다. 묶음 하나를 꺼내 `Orchestrator.step_phase`를 부르고, 묶음이 남아 있으면 자기 자신으로 돌아옵니다(`after_phase`). MSA는 서비스마다 묶음이 반복되므로 `RECURSION_LIMIT`을 1000으로 두었습니다. |
| 6 | `build_graph` | `sbmig/graph/engine.py` | 마지막 단계 묶음 뒤에 `Orchestrator.step_finish`를 부르는 finalize 노드입니다. `step_finish`는 지원이 끝난 라이브러리 바꾸기, 부모 pom이 이미 관리하는 버전 표기 지우기처럼 최종 빌드 뒤에 하는 일을 합니다. 그 전에 `stop.request`가 있는지 보고, 있으면 `Orchestrator.late_stop`으로 중단할지 무시할지 정합니다. plan까지 가지 못했거나 사용자가 중지했으면 `step_finish`를 부르지 않습니다. 보고서 파일은 그 뒤에 run guard의 `_finalize`가 씁니다. |
| 7 | `build_graph` | `sbmig/graph/engine.py` | 이관 뒤 취약점 조치로 넘어가는 remediation 노드입니다. `_chain_remediation`을 부릅니다(4절). 예외가 나도 이관 결과는 바뀌지 않습니다. 조치가 켜져 있는데 시작하지 않았으면 `not_started`를 돌려줍니다. |
| 8 | `_build_remediation_graph` | `sbmig/graph/engine.py` | 실행 방식 `remediation`에서 쓰는 그래프를 만듭니다. intake(`step_intake`, 프로젝트를 바꾸지 않음), remediation(`Orchestrator.step_remediation`), finalize(상태 표시만) 순서로 돕니다. |
| 9 | `Orchestrator.late_stop` | `sbmig/loop/orchestrator.py` | finalize 직전에 `stop.request`가 있으면 중단할지 무시할지 정합니다. 결과가 없는 최종 빌드가 남았거나 수정 루프가 이 요청으로 멈췄으면 중단(`aborted`)입니다. 최종 빌드가 모두 끝났으면 요청을 무시합니다(`ignored`). |
| 10 | `stream_graph` | `sbmig/graph/engine.py` | in-process에서 그래프를 돌리면서 노드가 끝날 때마다 (노드 이름, 상태 갱신)을 내보냅니다. `graph.stream(stream_mode="updates")`를 씁니다. 조치가 꺼진 `full` 실행의 remediation 노드는 내보내지 않습니다. 부르는 쪽이 반복을 일찍 닫아도 run guard가 보고서를 씁니다. |

읽는 것 / 쓰는 것: 저널에 `graph_node`(노드 시작), `graph_node_end`(노드 끝: `phase`, `phases`, `aborted`, `stopped`, `not_started`),
`stop_request`를 씁니다. 그래프 상태(`MigrationState`)에서는 `aborted`, `stopped`, `phases`, `summary`, `remediation`을 씁니다.

멈추거나 실패하는 경우:
- 노드 안에서 난 예외는 run guard로 그대로 갑니다. 노드가 끝났다는 저널 줄의 `aborted`에는 예외 문장이 앞 300자까지 남습니다.
- `stop.request`로 멈춘 실행은 최종 빌드를 하지 않고, 플래그 `aborted`와 exit 3으로 끝납니다.

### 2.5 결과 줄과 종료 코드

언제 도는지: `_finalize`가 보고서 파일을 쓴 뒤 한 번 돕니다. 웹은 실행의 종료 코드와 `SBMIG-RESULT` 줄을 다음과 같이 받습니다.
- Job 모드: 자식 `run`이 종료 코드를 정하고, 결과 줄을 파드 로그와 `sbmig.log`에 쓴 뒤 그 코드로 끝납니다. Worker는 결과 줄을 파드 로그에 다시
  내고(`last_result_line`) 자식의 종료 코드를 `job-status.json`에 씁니다. Main은 그 파일을 받아 실행의 종료 코드와 `control/state.json`의 종료 상태를
  정합니다(1.4, 1.5).
- in-process: 작업 스레드 `RunManager._worker`가 `run_exit_code`로 종료 코드를 정하고 결과 줄을 `sbmig.log`에 씁니다(1.3).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `final_redaction` | `sbmig/cli.py` | Job 모드의 자식이 실행 폴더의 파일을 마지막으로 한 번 더 마스킹합니다. 자식은 언제나 출력 마스킹을 켠 채로 돕니다(2.1). |
| 2 | `console_summary` | `sbmig/report/writer.py` | 자식이 실행 결과를 짧게 요약해 출력합니다. Worker가 그 출력을 마스킹해서 파드 로그로 보냅니다. |
| 3 | `run_exit_code` | `sbmig/cli.py` | 보고서를 보고 종료 코드를 정합니다. Job 모드의 자식과 in-process 작업 스레드가 함께 쓰며, 안에서 `report_exit_code`를 부릅니다. |
| 3.1 | `report_exit_code` | `sbmig/report/result_line.py` | 플래그와 `report.success`를 보고 종료 코드를 0, 2, 3 가운데 하나로 정합니다. 플래그 `aborted`(`aborted:`로 시작하는 것 포함)나 `mvn-not-found`가 있으면 3입니다. `report.success`가 참이고 차단이 없으면 0, 그 밖은 2입니다. |
| 4 | `report_result_line` | `sbmig/report/result_line.py` | 실행 결과를 한 줄로 만듭니다. 모양은 `SBMIG-RESULT run=… exit=… build=ok|FAIL unresolved=… blocked=… [open= resolved=] llm=… attn=… [review=] [major=] [scope=] [flow=] [remediation=]`입니다. 운영자가 옮겨 적거나 grep으로 찾는 줄입니다. |
| 4.1 | `report_build_ok` | `sbmig/report/result_line.py` | 결과 줄의 `build=` 값을 정합니다. 중단된 실행은 `FAIL`이고, 나머지는 최종 `mvn clean package`가 통과했으면 `ok`, 아니면 `FAIL`입니다. 그래서 `build=ok`여도 실행은 성공이 아닐 수 있습니다. 조치만 하는 실행은 `remediation_build_ok`로 정합니다. |
| 5 | `result_line` | `sbmig/report/result_line.py` | 받은 값으로 `SBMIG-RESULT` 줄을 만듭니다. 정상으로 끝날 때는 `report_result_line`이 부르고, 예상하지 못한 예외로 죽을 때도 씁니다. 예외로 죽을 때는 Job 모드의 자식이 `exit=1 build=FAIL attn=crash` 줄을 출력하고 예외를 다시 던집니다. 자식은 1로 끝나고 그 값이 `job-status.json`에 들어갑니다. |

읽는 것 / 쓰는 것: `sbmig.log`와 파드 로그의 `SBMIG-RESULT` 줄, `job-status.json`(Job 모드), `web-status.json`을 씁니다.

멈추거나 실패하는 경우: 최종 `mvn clean package`가 통과하고 차단이 없으면 종료 코드는 0입니다. 끝까지 갔지만 차단이나 미해결 오류가 남았으면 2입니다. 중단이면 3입니다. Maven이 없을
때, Maven 프로젝트가 아닐 때, 설정한 부모 pom을 찾지 못했을 때, 거절, 사용자 중지, 내부 오류가 중단에 들어갑니다. 화면은 `status`의 `exit_code`로 이 값을 봅니다. 실행 방식
`remediation`은 조치가 `SUCCEEDED`면 0, 다른 저장 상태면 2, 시작하지 못했으면(`remediation:not-ready`) 3입니다. Job 모드의 자식이 예상하지 못한 예외로 죽으면
실행의 종료 코드는 1입니다(위 표의 5).

## 3. 실행 방식과 처리 방법 값이 오케스트레이터까지 전달되는 순서

실행 방식(flow)은 두 가지입니다. `full`은 이관을 하고, 설정이 켜져 있으면 이어서 취약점 조치까지 합니다. `remediation`은 이관 없이 올린 그대로 조치만 합니다. 처리
방법(framework mode)은 사내 프레임워크 프로젝트를 어떻게 옮길지 정하는 값이고 `reduced`, `convert`, `upgrade` 셋입니다. 차이는 아래 표 다음에 있습니다.

두 값은 다음과 같이 전달됩니다.
- 화면: 업로드 카드의 「전체 진행」 / 「취약점 해결」이 `flow`가 됩니다. 사내 프레임워크 프로젝트인지 묻는 질문은 세 조건이 모두 맞을 때만 보입니다. 「전체 진행」을 골랐고, 서버 설정에 사내
  프레임워크가 있고(`RunManager.framework_info`의 `configured`), 업그레이드나 전환을 쓸 수 있어야 합니다. 「예」를 고르면 처리 방법 선택지가 보이고, 고른 값이
  `framework_mode`로 갑니다. 처음에는 서버 기본값이 골라져 있습니다. 「아니요」를 고르거나 답하지 않으면 `framework_mode`를 보내지 않습니다. 그때도 프레임워크 프로젝트로 확인되면
  오케스트레이터가 서버 기본값(`framework.mode`)을 씁니다. 두 값 모두 `POST /api/runs`의 쿼리 값입니다.
- 웹 in-process: `RunManager.start_file`이 값을 검사해 `Run`에 두고 저널 `web_run`에 씁니다. `_run_thread_body`는 이 값을
  `stream_graph(flow=…, framework_mode=…)`로 넘깁니다. 기본값이면 넘기지 않습니다.
- Job 모드: `request.json`의 `flow`, `framework_mode`에 고정하고, Job 환경 변수 `SBMIG_FLOW`, `SBMIG_FRAMEWORK_MODE`로도 넘깁니다.
  Worker는 `request.json`의 값으로 자식 명령을 만들고(`build_command`), 환경 변수는 비교할 때만 씁니다.

언제 도는지: 업로드 때 웹이 검사하고, Job 모드에서는 Worker가 다시 검사합니다. 실행에 쓸 값은 run guard가 열릴 때 한 번 정합니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `check_flow` | `sbmig/web/runs.py` | 업로드를 받을 때 웹에서 실행 방식을 검사합니다. 비었으면 `full`로 봅니다. |
| 2 | `check_framework_mode` | `sbmig/web/runs.py` | 업로드를 받을 때 웹에서 처리 방법을 검사합니다. 비었으면 고르지 않은 것으로 보고 빈 문자열을 돌려줍니다. `remediation` 실행이면 값을 버립니다. 모르는 값은 실행 방식과 상관없이 거절합니다. |
| 3 | `accepted_modes` | `sbmig/web/runs.py` | 거절 문장에 넣을, 이 서버가 받는 값의 목록을 만듭니다. `upgrade`는 이 서버가 쓸 수 있을 때만 넣습니다. |
| 4 | `convert_available` | `sbmig/web/runs.py` | 이 서버에서 전환을 고를 수 있는지 봅니다. `convert.available()`이 참이고 프레임워크 이름을 알 수 있어야 합니다. |
| 5 | `upgrade_available` | `sbmig/web/runs.py` | 이 서버에서 업그레이드를 고를 수 있는지 봅니다. `upgrade.available()`이 참이고 프레임워크 이름을 알 수 있어야 합니다. |
| 6 | `effective_default_mode` | `sbmig/web/runs.py` | 처리 방법을 고르지 않은 업로드에 실제로 쓰일 값을 계산합니다. 서버 기본값을 쓸 수 없으면 `reduced`가 됩니다. 화면 안내(`RunManager.framework_info`)가 이 값을 보여 줍니다. |
| 7 | `record_value_problems` | `sbmig/web/worker.py` | 빌드 파드에서 `request.json`의 실행 방식과 처리 방법이 아는 값인지 다시 봅니다. |
| 8 | `build_command` | `sbmig/web/worker.py` | 자식 명령에 두 값을 옵션으로 붙입니다. `flow`가 `remediation`이면 `--flow remediation`만, `full`이고 처리 방법을 골랐으면 `--framework-mode`만 붙입니다. |
| 9 | `Orchestrator._run_guard` | `sbmig/loop/orchestrator.py` | 이 실행에서 쓸 실행 방식과 처리 방법을 정합니다. 처리 방법을 고르지 않았으면 설정 `framework.mode`(기본값 `upgrade`)를 씁니다. 그 기본값이 `convert`인데 전환을 쓸 수 없거나, `upgrade`인데 업그레이드를 쓸 수 없으면 `reduced`로 돕니다(저널 `framework_mode`의 `fallback`). 직접 고른 값은 바꾸지 않습니다. `remediation` 실행의 처리 방법은 빈 문자열입니다. |
| 10 | `Orchestrator.convert_available` | `sbmig/loop/orchestrator.py` | 이관을 돌리는 프로세스의 설정으로 전환을 쓸 수 있는지 봅니다. `convert.enabled`가 켜져 있고 프레임워크 이름이 있어야 합니다. |
| 11 | `Orchestrator.upgrade_available` | `sbmig/loop/orchestrator.py` | 이관을 돌리는 프로세스의 설정으로 업그레이드를 쓸 수 있는지 봅니다. `upgrade.enabled`, `upgrade.min_version`, 프레임워크 이름이 모두 있어야 합니다. |
| 12 | `build_graph` | `sbmig/graph/engine.py` | 실행 방식에 따라 그래프 모양을 고릅니다. `full`은 노드가 6개, `remediation`은 노드가 3개인 그래프입니다. |
| 13 | `Orchestrator._step_intake` | `sbmig/loop/orchestrator.py` | `remediation`이면 프로젝트를 고치지 않는 접수(`edits=False`)를 합니다. git 스냅샷도 만들지 않습니다. 설정 경고를 로그에 쓰고, `settings.xml`, Maven, JDK 21이 있는지, Maven 프로젝트인지 봅니다. |
| 14 | `Orchestrator._intake_convert` | `sbmig/loop/orchestrator.py` | 사내 프레임워크 프로젝트를 새로 생성한 Spring Boot 프로젝트로 바꾸고 커밋합니다. 전환할 파일이 없는 프로젝트도 전환할지는 `convert.force`와 `convert.carry_own`으로 정합니다. `full`이고 처리 방법이 `convert`일 때만 돕니다. |
| 15 | `Orchestrator._intake_upgrade` | `sbmig/loop/orchestrator.py` | 사내 프레임워크를 올릴지와 올릴 버전을 정합니다. 버전은 `upgrade.version`이고, 비어 있으면 저장소의 최신 릴리스입니다. 프로젝트 파일은 변환 단계가 고칩니다. `full`이고 처리 방법이 `upgrade`일 때만 돕니다. |

각 값을 고르면 다음과 같이 돕니다.
- `full`: 이관 전체를 돌립니다. 끝난 뒤 조건이 맞으면 같은 프로세스에서 조치를 이어 갑니다(4절). 결과 줄에 `flow=`가 붙지 않습니다.
- `remediation`: 프로젝트를 고치지 않는 접수, 조치(`chain.run_only`), 짧은 보고서 순으로 돕니다. 이관 단계의 LLM과 KB는 쓰지 않습니다. `remediation.fix_loop`가 켜져 있으면(기본) 조치의 수정 루프가 LLM을 부를 수 있습니다. 결과 줄에
  `flow=remediation
  remediation=<상태>`가 붙습니다.
- `reduced`: 사내 프레임워크를 그대로 두고 JDK 21과 jakarta만 올립니다(계획의 범위 `jdk-jakarta`).
- `convert`: Spring Boot 프로젝트를 새로 생성해 그쪽으로 전환한 뒤 이관합니다.
- `upgrade`: 사내 프레임워크를 Spring Boot 기반 버전으로 올리고, 프로젝트를 그 자리에서 Boot 프로젝트로 바꿉니다.
- 세 처리 방법이 단계마다 하는 일은 [03-migration-framework.md](03-migration-framework.md)에서 설명합니다. 프레임워크 프로젝트가 아니면 처리 방법은 보고서에 적히기만
  하고, 도는 단계는 같습니다.

읽는 것 / 쓰는 것: 저널 `web_run`의 `flow` / `framework_mode`, 실행을 시작할 때 쓰는 저널의 `flow` 또는 `framework_mode` 줄,
`control/request.json`, `report.json`의 `flow`와 `framework_mode`입니다.

멈추거나 실패하는 경우: 화면에서 고른 `convert` / `upgrade`를 서버가 받지 못하면 업로드 전에 400과 한국어 문장(`message_ko`)으로 거절합니다. 빌드 파드에서 모르는 값이 나오면
Worker가 exit 3으로 거절합니다.

## 4. 취약점 조치가 시작되는 세 곳

조치 그래프의 노드(접수, 인벤토리, IVAS 업로드와 조회, 계획, 적용, 빌드, 수정 루프, 전달, 보고서)는 [04-remediation.md](04-remediation.md)에서 설명합니다. 여기서는
조치를 시작하는 함수와 조건만 봅니다.

### 4.1 같은 파드에서 이어지는 조치

언제 도는지: 그래프 엔진의 `full` 실행에서 finalize 노드 다음에 remediation 노드가 돕니다. 이 노드는 아래 조건이 모두 맞을 때만 조치를 시작합니다. 먼저 설정
`remediation.after_migration`이 켜져 있어야 합니다. 코드 기본값은 꺼짐이고, 저장소의 배포 매니페스트(`deploy/k8s/20-configmap.yaml`)는
`SBMIG_REMEDIATION__AFTER_MIGRATION: "true"`로 켭니다. 업로드에 `stop_after`가 없고, 실행이 plan까지 갔고, 사용자 중지나 중단이 없어야 합니다. 그리고 이관이
성공해야 합니다. 다만 이관이 실패했어도 이어 가는 경우가 하나 있습니다. `remediation.after_failed_build: framework`(기본)이고 계획 범위가 `jdk-jakarta`인 사내
프레임워크 실행이 최종 빌드나 OpenRewrite 변환(`rewrite-failed`)에 실패했을 때입니다. inline 엔진은 조치로 이어 가지 않습니다(2.3).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `build_graph` | `sbmig/graph/engine.py` | 이관이 끝난 뒤 조치를 시작하는 remediation 노드입니다. `_chain_remediation`을 부릅니다. 예외가 나면 로그만 남기고 이관 결과는 바꾸지 않습니다. |
| 2 | `_chain_remediation` | `sbmig/graph/engine.py` | 위 조건을 확인하고, 모두 맞으면 `run_after_migration`을 부릅니다. `stop.request`가 있으면 시작하지 않고 `remediation_skipped`(`stop_requested`)만 씁니다. 조치의 요약은 `report.remediation`에 둡니다. |
| 2.1 | `remediation_enabled` | `sbmig/graph/engine.py` | 이관 뒤 조치가 켜져 있는지 `remediation.after_migration` 값을 읽습니다. |
| 2.2 | `Orchestrator.build_succeeded` | `sbmig/loop/orchestrator.py` | 이관이 성공했는지 봅니다. 최종 빌드가 모두 통과했고, 중단이나 `restructure-failed` 같은 실패 플래그가 없어야 합니다. |
| 2.3 | `Orchestrator.remediation_after_failed_build` | `sbmig/loop/orchestrator.py` | 이관이 실패했어도 조치로 이어 갈지 봅니다. `remediation.after_failed_build`가 `framework`이고 계획 범위가 `jdk-jakarta`인 사내 프레임워크 실행만 봅니다. 최종 빌드를 돌린 실행에서 그 빌드가 실패했거나 OpenRewrite 변환이 실패했으면(`rewrite-failed`, `conversion_failed`) 참입니다. 처리 방법 `convert`와는 상관없습니다. |
| 2.4 | `migration_build_targets` | `sbmig/graph/engine.py` | 이관의 최종 빌드가 빌드한 폴더 목록을 돌려줍니다. 조치도 이 폴더들을 빌드합니다. |
| 3 | `run_after_migration` | `sbmig/remediations/chain.py` | 이관한 프로젝트로 조치를 한 번 실행하고 마지막 상태를 돌려줍니다. 예외를 던지지 않습니다. 기능이 꺼졌으면 None을 돌려줍니다. IVAS 환경 변수가 빠졌거나 Maven을 쓸 수 없을 때도 None이며, 이때는 `remediation_skipped`와 WARNING을 남깁니다. 조치 상태가 이미 있으면 새로 시작하지 않습니다. |
| 3.1 | `readiness` | `sbmig/remediations/chain.py` | 조치를 시작할 수 없게 하는 문제의 목록을 돌려줍니다. 빠진 IVAS 환경 변수의 이름과 Maven, JDK, `settings.xml`의 문제가 들어갑니다. 환경 변수의 값은 넣지 않습니다. |
| 3.2 | `source_zip` | `sbmig/remediations/chain.py` | 이관한 프로젝트 폴더를 조치에 넣을 zip으로 묶습니다. `.git/`, `.sbmig/`, Maven의 `target/`, 이관의 접수 단계가 뺀 폴더, 심볼릭 링크는 넣지 않습니다. |
| 3.3 | `run_remediation` | `sbmig/remediations/graph.py` | 조치 그래프의 노드를 차례로 돌립니다. |
| 4 | `summary` | `sbmig/remediations/chain.py` | 이관 보고서에 넣을 조치의 짧은 요약(상태, 사유, 개수, 결과 파일 경로)을 만듭니다. |

읽는 것 / 쓰는 것: `<run dir>/remediation/`에 조치의 상태, 보고서, 결과를 쓰고, 저널에 `graph_node`(remediation), `remediation_start`,
`remediation_skipped`, `remediation_exists`를 씁니다. 이관의 `report.md`에는 조치 절이 들어가고 결과 줄에는 `remediation=<상태>`가 붙습니다. 이 노드가
run guard의 `_finalize`보다 먼저 돌기 때문에 보고서에 요약을 담을 수 있습니다.

멈추거나 실패하는 경우: 조치가 실패하거나 예외가 나도 이관의 `report.success`와 종료 코드는 바뀌지 않습니다. 조치가 켜져 있는데 시작하지 않으면 화면은 그 단계를 「하지 않음」으로 그립니다(`not_started`).

### 4.2 실행 방식 `remediation`의 조치

언제 도는지: 화면의 「취약점 해결」(`flow=remediation`)로 올린 실행에서 돕니다. 이관은 하지 않고, 올린 zip의 바이트를 그대로 조치에 넣습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.step_remediation` | `sbmig/loop/orchestrator.py` | 취약점 조치만 하는 실행에서 `chain.run_only`를 부르고 요약을 `report.remediation`에 둡니다. 상태가 `SUCCEEDED`면 성공입니다. IVAS 환경 변수나 Maven 문제로 시작할 수 없으면 플래그 `remediation:not-ready`와 문제 목록을 남기고 중단합니다(exit 3). |
| 1.1 | `Orchestrator._remediation_source` | `sbmig/loop/orchestrator.py` | 조치에 넘길 원본을 고릅니다. Job 모드처럼 오케스트레이터에 넘긴 zip이 있으면 그것을 씁니다. 없으면 저널 `intake` 줄에 적힌 경로를 쓰고(in-process), 그것도 없으면 프로젝트 폴더를 씁니다. |
| 1.2 | `Orchestrator._remediation_scope` | `sbmig/loop/orchestrator.py` | 조치가 빌드할 폴더와 빼고 빌드할 pom을 정합니다. 루트 pom이 없는 프로젝트면, 이관이 루트 pom에 넣을 모듈 폴더와 좌표가 겹쳐 넣지 못한 모듈 폴더를 빌드하고, 이관이 뺄 pom은 뺍니다. 그 모듈 목록을 정하지 못하면 다른 pom의 `<modules>`에 없는 pom의 폴더를 빌드합니다. 루트 pom이 있으면 둘 다 빈 목록입니다. |
| 1.3 | `Orchestrator._remediation_stop` | `sbmig/loop/orchestrator.py` | 조치가 도는 동안 멈춰야 하는지 답합니다. `stop.request`가 있으면 멈추라고 합니다. |
| 2 | `run_only` | `sbmig/remediations/chain.py` | 이관 없이 조치만 한 번 실행합니다. `readiness`가 문제를 돌려주면 `RemediationNotReady`를 던집니다. 그 밖의 실패는 `remediation/state.json`에 FAILED로 저장합니다. |

읽는 것 / 쓰는 것: `<run dir>/remediation/`과 짧은 `report.md` / `report.json`을 씁니다. 이관이 만드는 오류 목록, KB, patch, `result.zip`은
만들지 않습니다.

멈추거나 실패하는 경우: 실행의 종료 코드는 조치가 SUCCEEDED면 0, 다른 상태로 저장되었으면 2입니다. 시작하지 못했거나 접수에서 거절되었거나 사용자가 중지했으면 3입니다.

### 4.3 `/api/remediations`와 조치 재개

언제 도는지: 조치 화면이 조치 목록과 상태를 보거나 재개, 중지를 부를 때 돕니다. 이관 실행 없이 조치만 하는 단독 업로드(`POST /api/remediations`)는 in-process 모드에서만 받습니다. Job 모드에서는 이관에
이어서 한 조치만 재개할 수 있고, 재개는 새 빌드 파드에서 돕니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `create_router` | `sbmig/remediations/api.py` | `/api/remediations` 라우터를 만듭니다. 업로드, 목록, 조치를 시작할 수 있는지 묻는 `/readiness`, 상태, 결과, 재개, 중지, 파일, 삭제 라우트가 있습니다. Job 모드의 업로드는 본문을 받기 전에 `NotAvailable`로 거절합니다. |
| 2 | `RemediationManager.submit` | `sbmig/remediations/service.py` | 단독 업로드를 받아 대기열에 넣습니다. 그 전에 `readiness`에 문제가 없는지 보고, zip을 검사하고(`accept_zip`), 첫 상태를 `state.json`에 저장합니다. 등록자 기록이 켜졌으면 `rem:` 접두사가 붙은 키로 등록자를 적습니다. |
| 3 | `RemediationManager._execute` | `sbmig/remediations/service.py` | 대기열에서 조치를 하나씩 꺼내 실행합니다. 다른 프로세스가 같은 작업 폴더를 쓰지 못하게 잠근 뒤 `run_remediation`을 돌립니다. 서버 종료로 멈춘 작업은 `INTERRUPTED`로 기록합니다. |
| 4 | `RemediationManager.resume` | `sbmig/remediations/service.py` | 사람이 요청한 재개를 받습니다. IVAS 확인을 기다리는 상태면 `confirm`(`reupload` 또는 `receipt`)이 필요합니다. 이관에 이어서 한 조치는 이렇게 재개합니다. in-process에서는 작업 스레드가 `chain.resume`으로 이어 가고(`_execute_chained`), Job 모드에서는 `_dispatch_chained`로 넘깁니다. |
| 4.1 | `RemediationManager._dispatch_chained` | `sbmig/remediations/service.py` | Job 모드의 재개를 새 빌드 파드로 넘깁니다. 확인 응답을 `state.json`에 저장하고 `RunManager.resume_remediation`을 부릅니다. 거절되면 `state.json`을 되돌리고 `resume_refused`를 남깁니다. |
| 5 | `RunManager.resume_remediation` | `sbmig/web/runs.py` | 조치를 재개할 Job을 대기 줄에 세웁니다. 이관이 `finished`인 Job 모드 실행만 받습니다. 남아 있는 `stop.request`와 이전 재개 결과를 지우고, `control/remediation-resume.json`에 `queued`를 쓴 뒤 업로드와 같은 줄에 섭니다. Job 이름은 `<이관 Job>-rem<시도 번호>`입니다(`resume_job_name`). |
| 6 | `main` | `sbmig/web/worker.py` | 할 일이 `remediation-resume`이면 재개해도 되는 요청인지 확인합니다. `remediation-resume.json`과 `remediation/state.json`을 확인하고, 설정 해시와 버전을 재개 Job을 만든 Main의 값과 비교합니다. zip 해시는 보지 않습니다. |
| 6.1 | `build_resume_command` | `sbmig/web/worker.py` | 재개를 맡을 자식 명령 `python -m sbmig.cli remediation-resume --run-dir <run dir> --config … --config worker-paths.yml`을 만듭니다. |
| 7 | `remediation_resume` | `sbmig/cli.py` | 재개 Job의 자식이 실행하는 명령으로, `chain.resume`을 불러 조치를 이어 갑니다. 로그와 저널은 실행 폴더의 `sbmig.log`와 `journal.jsonl`에 덧붙입니다. 끝나면 파드 로그에 `SBMIG-REMEDIATION run=… status=… reason=…` 줄을 냅니다. 조치가 어떤 상태로든 끝나면 0, 이어 갈 수 없으면 3으로 끝납니다. 이관의 보고서와 결과 줄은 바꾸지 않습니다. |
| 8 | `resume` | `sbmig/remediations/chain.py` | 저장된 상태의 `next_node`부터 조치 그래프를 다시 돌립니다. 재개할 수 없는 상태거나 다른 프로세스가 같은 작업 폴더를 쓰고 있으면 `StateConflict`를 던집니다. |
| 9 | `RunManager.stop_remediation` | `sbmig/web/runs.py` | 재개한 조치를 멈춥니다. 대기 중이면 줄에서 빼고, Job이 있으면 `stop.request`를 씁니다. 실행 중인 재개 파드는 지우지 않고 다음 단계로 넘어갈 때 멈추게 합니다. |

읽는 것 / 쓰는 것: `<out>/<rem id>/`(단독 조치), `<run dir>/remediation/`(이관에 이어서 한 조치), `control/remediation-resume.json`,
`remediation-job-status.json`과 저널 `remediation_resume_queued`, `remediation_resume`, `resume`, `resume_refused`입니다.

멈추거나 실패하는 경우: Job 모드에서 단독 업로드나 단독 조치의 재개를 요청하면 `NotAvailable`로 거절합니다. 이관이 아직 끝나지 않았거나 재개가 이미 대기 중이면
`StateConflict`입니다. 재개 Worker의 결과는 `remediation-job-status.json`에만 쓰므로 이관의 `job-status.json`과 섞이지 않습니다.

## 5. 실행 폴더: 어느 코드가 어느 파일을 쓰는가

실행 폴더는 `<out>/<run id>/`입니다. 웹의 `<out>`은 서버를 시작할 때 정하며, 이미지의 시작 명령은 공유 볼륨인 `/data/out`을 씁니다. 웹에서 올린 실행의 id는
`<프로젝트명>-YYYYmmdd-HHMMSS-<hex6>`입니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Workspace.from_input` | `sbmig/core/workspace.py` | 올린 프로젝트의 복사본인 `project/`를 만듭니다. 이관 단계들이 이 폴더를 고칩니다. |
| 2 | `Workspace.git_init` | `sbmig/core/workspace.py` | `project/.git`과 `project/.gitignore`를 만듭니다. 브랜치는 `sbmig/<run id>`이고 첫 커밋은 `sbmig: as-is snapshot`입니다. 그 뒤로는 단계마다 `Workspace.commit`이 커밋을 더합니다. |
| 3 | `Workspace.journal` | `sbmig/core/workspace.py` | 실행 중에 일어난 일을 `journal.jsonl`에 한 줄씩 남깁니다. 한 줄이 JSON 하나이고 `ts`와 `run_id`가 들어 있습니다. 웹 화면이 이 파일로 진행 상황을 그립니다. 실패한 원인을 찾을 때도 봅니다. 출력 마스킹이 켜졌으면 값마다 마스킹해서 씁니다. 재개 Job의 자식 `remediation_resume`은 자기 `journal` 함수로 같은 형식(`ts`, `run_id`)의 줄을 직접 덧붙입니다. |
| 4 | `_append_journal` | `sbmig/web/runs.py` | 웹 쪽에서 일어난 일을 같은 `journal.jsonl`에 씁니다. 이벤트 이름은 1.4, 1.7, 4.3에 있습니다. 이 요청의 것이 아니라서 Job을 지우지 않았을 때는 `job_delete_refused`를 씁니다. |
| 5 | `_journal` | `sbmig/web/worker.py` | Worker에서 일어난 일을 같은 `journal.jsonl`에 씁니다. `worker_started`, `worker_slot`, `worker_env_differs`, `worker_refused`, `worker_finished`가 있습니다. |
| 6 | `attach_file_log` | `sbmig/cli.py` | DEBUG 로그인 `sbmig.log`를 쓰기 시작합니다. Job 모드의 자식 `run`, in-process 작업 스레드(스레드 필터 사용), 재개 Job의 자식 `remediation_resume`이 부릅니다. |
| 7 | `Workspace.new_log_path` | `sbmig/core/workspace.py` | Maven, OpenRewrite 같은 외부 실행마다 번호가 붙은 로그 파일 `logs/NNN-<label>.log`의 경로를 만듭니다. 단계가 쓰는 다른 기록(`asis-artifacts.json`, `bundled-jars.json` 등)도 `logs/` 아래에 있습니다. |
| 8 | `Workspace.save_model` | `sbmig/core/workspace.py` | 분석 결과와 계획을 JSON 파일로 저장합니다. 분석 단계가 `profile.json`을, 계획 단계가 `plan.json`을 씁니다. |
| 9 | `write_report` | `sbmig/report/writer.py` | 보고서 `report.json`과 `report.md`를 씁니다. `_finalize`(또는 `_finalize_remediation`)가 부릅니다. `report.md`의 언어는 `report.language`로 정합니다. |
| 10 | `Orchestrator._finalize_errors` | `sbmig/loop/orchestrator.py` | 이 실행의 오류 목록(시도, LLM 답, 적용한 diff)을 `errors.jsonl`과 `errors.md`에 쓰고 KB에도 기록합니다. 해결되지 않은 오류는 `unresolved`로 적습니다. |
| 11 | `Workspace.write_patch` | `sbmig/core/workspace.py` | 기준 커밋부터 지금까지의 전체 변경을 `changes.patch`에 씁니다. `report.include_diff`가 켜져 있고 `.git`이 있을 때만 만듭니다. |
| 12 | `Workspace.zip_result` | `sbmig/core/workspace.py` | 이관한 프로젝트를 `result.zip`으로 묶습니다. `.git`과 `target/` 같은 빌드 출력 폴더는 뺍니다. `report.zip_result`가 켜져 있을 때만 만듭니다. |
| 13 | `write_code_diff` | `sbmig/report/codediff.py` | 「코드 변경」 화면이 읽을 기록을 `codediff/`에 씁니다. `_finalize_code_diff`가 부릅니다. |
| 14 | `Workspace.set_outside_build` | `sbmig/core/workspace.py` | 이관한 빌드에 들어가지 않는 파일의 목록을 `outside-build.json`에 씁니다. 회사 표준 모듈 구조로 바꾸는 재구성 단계가 옮기지 않고 원래 자리에 둔 파일들입니다. |
| 15 | `Workspace._take_shield` | `sbmig/core/workspace.py` | 프로젝트의 `.gitignore`가 무시하는 파일을 `ignored-shield/`에 복사해 둡니다. 수정 시도가 그런 파일을 바꾸면 git 대신 이 복사본으로 되돌립니다. 크기나 개수 한도를 넘는 파일은 복사하지 않습니다. |
| 16 | `run_after_migration` | `sbmig/remediations/chain.py` | 이관에 이어서 한 조치의 상태(`state.json`), 보고서, 결과를 `remediation/`에 남깁니다. 실행 방식 `remediation`에서는 `run_only`가 같은 폴더를 씁니다. |
| 17 | `RunManager.start_file` | `sbmig/web/runs.py` | in-process로 올린 zip을 `<out>/_uploads/<run id>-<이름>`에 둡니다. 실행 폴더 밖입니다. 받는 중인 본문은 `_uploads/.incoming-<hex>.part`에 있습니다. |
| 18 | `_write_web_status` | `sbmig/web/runs.py` | 웹 작업 스레드의 마지막 상태(종료 코드, 오류, 중지 요청, 마지막 노드, 성공)를 `web-status.json`에 씁니다. |
| 19 | `RunManager._start_job` | `sbmig/web/runs.py` | Job 모드에서 업로드를 받을 때 `source.zip`, `control/request.json`, 첫 `control/state.json`(`queued`)을 씁니다. |
| 20 | `RunManager._transition` | `sbmig/web/runs.py` | 상태가 바뀔 때마다(`creating`, `created`, `running`, 종료 상태) `control/state.json`을 다시 씁니다. 조치를 재개하는 Job이면 `control/remediation-resume.json`에 씁니다. |
| 21 | `RunManager.resume_remediation` | `sbmig/web/runs.py` | 조치를 재개하는 요청을 받으면 첫 상태(`queued`)를 `control/remediation-resume.json`에 씁니다. |
| 22 | `RunManager._watch_job` | `sbmig/web/runs.py` | Job 모드의 중지 요청 파일 `stop.request`를 씁니다. `RunManager.stop_remediation`도 같은 파일을 씁니다. 빌드 파드의 엔진이 `Workspace.stop_requested`로 읽습니다. |
| 23 | `write_paths_yml` | `sbmig/web/worker.py` | 자식 `run`이 마지막 `--config`로 읽는 설정 파일 `worker-paths.yml`을 씁니다. KB 위치와 LLM 원문 기록을 끄는 설정이 들어갑니다. |
| 24 | `JobStatus.write` | `sbmig/web/contract.py` | Worker의 결과를 파일로 남깁니다. 이관이면 `job-status.json`, 조치 재개면 `remediation-job-status.json`입니다. Worker의 `_run`, `_refuse`, `_finish_terminated`가 부릅니다. |
| 25 | `LocalJobClient.job_state` | `sbmig/web/localjob.py` | `local-job`에서 Worker가 결과 파일 없이 끝났으면 종료 코드, 끝난 시각, run id를 담은 `job-status.json`을 대신 씁니다. `job-local.log`는 `LocalJobClient._pump`가 씁니다. |

멈추거나 실패하는 경우:
- 끝난 이관의 실행 폴더는 자동으로 지워지지 않습니다. 볼륨의 여유 공간이 `fleet.min_free_gb`보다 작아지면 업로드를 507로 거절합니다(1.3).
- 출력 마스킹이 켜진 실행은 마지막 마스킹이 끝나기 전까지 웹이 `sbmig.log`와 `journal.jsonl`만 내줍니다. 빌드 파드의 자식은 언제나 마스킹을 켠 채로 돕니다.
