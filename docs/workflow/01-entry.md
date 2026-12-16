# 01. 실행의 입구와 출구: 웹 화면, 웹 파드, 빌드 파드, 실행 폴더

이 문서는 실행 하나가 웹에서 어떻게 시작되고, 누가 그 실행을 끌고 가고, 어떻게 끝나는지를 오케스트레이터 바깥에서 본다.
웹 서버(업로드, 실행 목록, 대기열, k8s Job과 로컬 Job), 빌드 파드의 Worker와 그 자식 프로세스, 그래프 엔진
(`sbmig/graph/engine.py`), 작업 공간과 실행 폴더가 이 문서의 범위다. 이 문서는 웹 경로만 따라간다. 사람이 직접 치는
`sbmig` 명령은 저장소의 README.md와 docs/RUNBOOK.md에 있다.

- 언제 읽는가: 실행이 시작되지 않을 때, 웹 화면과 빌드 파드 사이에서 무엇이 오가는지 볼 때, 결과 파일이 어디서
  생기는지 찾을 때, 중지나 웹 파드 재시작이 실행에 어떤 영향을 주는지 볼 때 읽는다.
- 다음 문서: 오케스트레이터 안의 단계(접수부터 마무리까지)는 [02-migration.md](02-migration.md)가 다룬다.
  빌드 수정 루프는 [02b-migration-fix-loop.md](02b-migration-fix-loop.md)가 다룬다.
  사내 프레임워크 프로젝트의 차이는 [03-migration-framework.md](03-migration-framework.md), 취약점 조치의 노드는
  [04-remediation.md](04-remediation.md)가 다룬다.
- 함수 이름은 코드에 있는 그대로 쓴다. 다른 함수 안에 정의된 함수(웹 라우트, 그래프 노드)는 감싸는 함수 이름으로 쓴다.
  예를 들어 `POST /api/runs` 라우트는 `create_app` 안에 있어서 표에는 `create_app`으로 적는다.
- `sbmig/cli.py`의 함수 가운데 웹 경로가 실제로 실행하는 것만 표에 있다. 웹 컨테이너가 시작하는 `serve_cmd`, 빌드 파드의
  Worker가 자식 프로세스로 띄우는 `run`과 `remediation_resume`, 그 자식마다 먼저 도는 `_main`과
  `install_redaction_if_requested`, 자식 `run`이 부르는 `_load`, `refuse_intake`, `final_redaction`, 그리고 자식 `run`과
  in-process 작업 스레드가 함께 쓰는 `attach_file_log`와 `run_exit_code`다.

## 한눈에 보는 흐름

```text
[웹 컨테이너]  python -m sbmig.cli serve → serve_cmd → create_app → RunManager

[업로드]  POST /api/runs?name=&project=&flow=&framework_mode=[&stop_after=&llm_provider=&configs=]
  ├─ 문: SsoGuard (SSO 설정이 있을 때) 또는 TokenGuard, RegistrantGuard (등록자 기록이 켜졌을 때)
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

웹 서버는 세 가지 모드로 돈다(`SBMIG_WEB_MODE`).
- `in-process`(코드 기본값): 업로드를 웹 프로세스 안의 스레드에서 실행한다. 한 번에 하나만 돌고 나머지는 대기열에 선다.
  저장소의 배포 매니페스트(`deploy/k8s/20-configmap.yaml`)는 `SBMIG_WEB_MODE`를 `k8s-job`으로 둔다.
- `k8s-job`: 업로드마다 쿠버네티스 Job 하나를 만든다. zip, 결과, KB는 공유 볼륨으로 주고받는다. 동시 Job 수는
  `SBMIG_JOB_MAX_PARALLEL`이다. 코드 기본값은 1이고, 저장소의 배포 매니페스트(`deploy/k8s/20-configmap.yaml`)는 3으로 둔다.
- `local-job`: Job 대신 로컬 자식 프로세스로 같은 흐름을 돈다(개발용). 클러스터 밖에서 `k8s-job`을 고르면 이 모드로 돈다.

웹 파드와 빌드 파드는 서로 다른 두 이미지지만 같은 체크아웃에서 만들어야 한다. 두 쪽이 같은 빌드인지는 1.5의
버전 확인이 본다.

### 1.1 서버 시작

언제 도는지: 웹 컨테이너가 시작할 때 한 번 돈다. 이미지의 시작 명령은 `python -m sbmig.cli serve --host 0.0.0.0 --port 8765
--out /data/out --graceful-timeout 30`이고(`deploy/docker/Dockerfile.web`), 이 명령이 `serve_cmd`를 부른다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_main` | `sbmig/cli.py` | `serve_cmd` 앞에서 콘솔 스트림을 고치고, 출력 마스킹을 요청받았으면 설치하고, 로그를 설정한다. |
| 2 | `serve_cmd` | `sbmig/cli.py` | `.env`를 읽고 접근 방식(SSO, 토큰, 열린 모드)을 정한다. SSO 설정이 틀리거나, 등록자 기록을 SSO 없이 켰거나, 루프백이 아닌 주소에 토큰도 열린 모드도 없으면 exit 2로 시작을 거부한다. `<out>/sbmig-web.log`를 붙이고 uvicorn을 띄운다. |
| 2.1 | `SsoSettings.from_env` | `sbmig/web/sso.py` | SSO 설정을 환경 변수에서 읽는다. 하나도 없으면 None(SSO 꺼짐), 일부만 있거나 틀리면 `SsoConfigError`다. |
| 2.2 | `RegistrantSettings.from_env` | `sbmig/web/registrants.py` | 등록자 기록(웹 파드 안의 PostgreSQL) 설정을 읽는다. 없으면 None이다. |
| 3 | `create_app` | `sbmig/web/app.py` | 실행 관리자, 조치 관리자, 업로드 상한, 미들웨어, 라우트, 정적 파일, 시작과 종료 처리(lifespan)를 구성한다. |
| 3.1 | `RunManager.__init__` | `sbmig/web/runs.py` | 실행 모드와 실제 모드(`effective_mode`)를 정한다. 모드 값이 틀리거나, 클러스터 안인데 서비스 계정도 kubeconfig도 없으면 ValueError로 앱이 뜨지 않는다. 동시 실행 수(`_resolve_max_parallel`)와 대기 줄(`_FifoTurns`)을 만든다. |
| 3.1.1 | `RunManager._startup_k8s` | `sbmig/web/runs.py` | `k8s-job`이면 시작할 때 API 접속(`K8sClient.connect`), Worker 템플릿 검사(`validate_worker_template`), 권한 검사(`_check_permissions`)를 한다. 하나라도 실패하면 ValueError로 앱이 뜨지 않는다. |
| 3.1.2 | `RunManager.recover` | `sbmig/web/runs.py` | Job 모드(`k8s-job`, `local-job`)면 끝나지 않은 실행을 이어받는다. 1.8에서 본다. |
| 3.1.3 | `RunManager._warn_missing_settings_file` | `sbmig/web/runs.py` | 기본 설정의 `build.settings_file` 파일이 없거나 비었으면 WARNING 한 줄을 남긴다. 시작은 막지 않는다. `local-job`에서는 하지 않는다. |
| 3.2 | `warn_without_git` | `sbmig/web/app.py` | 웹 프로세스가 이관을 직접 돌리는 모드인데 git이 없으면 경고한다. |
| 3.3 | `RemediationManager.__init__` | `sbmig/remediations/service.py` | `/api/remediations`의 조치 관리자를 만든다. 이관과 같은 기본 설정과 모드를 쓴다. |
| 3.4 | `RunManager.default_configs` | `sbmig/web/runs.py` | 업로드가 쓸 설정 파일 이름을 정한다. 서버 시작 값(`--config`)이나 `SBMIG_WEB_CONFIGS`로 이름을 주었으면 그중 지금 있는 파일만 쓴다(하나도 없으면 빈 목록이고, 없는 이름은 한 번 경고한다). 이름을 주지 않았으면 `artifacts.yml`, 그다음 `artifacts.local-e2e.yml` 중 처음 있는 파일이다. 화면은 이 목록을 바꾸지 않는다. |

읽는 것 / 쓰는 것: `.env`, `SBMIG_WEB_*`, `SBMIG_JOB_*`, SSO와 등록자 기록 설정(값은 문서에 쓰지 않는다), Job 템플릿
(`deploy/k8s/81-web-job.template.yaml`이 기본, `SBMIG_JOB_TEMPLATE`로 바꾼다). 쓰는 것: `<out>/sbmig-web.log`.

멈추거나 실패하는 경우: SSO 설정, 등록자 기록 설정, 토큰 없는 비루프백 주소는 `serve_cmd`가 exit 2로 거부한다. 실행 모드
값, 클러스터 계정, k8s 시작 검사(3.1, 3.1.1)가 실패하면 `ValueError`가 그대로 올라와 traceback과 함께 exit 1로 끝난다.
프로세스가 끝나면 쿠버네티스가 웹 Deployment(`deploy/k8s/40-deployment.yaml`, 기본 재시작 정책)의 컨테이너를 다시 시작한다. 등록자 기록
데이터베이스가 시작 때 닿지 않으면 서버는 뜨고, 그 기록이 필요한 요청만 503으로 거부한다.

### 1.2 문: 누가 들어오고 누가 어느 실행을 보는가

언제 도는지: 모든 HTTP 요청에서 돈다. 미들웨어는 나중에 붙인 것이 바깥에 놓인다. SSO가 켜져 있으면 `SsoGuard`가
가장 바깥이고, 그 안에 `RegistrantGuard`(등록자 기록이 켜졌을 때), 그 안에 `TokenGuard`(다른 사이트 요청 거부만)가 있다.
SSO가 꺼져 있으면 `TokenGuard`가 토큰과 루프백 규칙으로 문을 지킨다. SSO 확인에 쓰는 주소, 쿠키, 답의 항목은 모두
설정이다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `SsoGuard.__call__` | `sbmig/web/sso.py` | SSO가 켜져 있으면 모든 요청의 로그인을 확인한다. 로그인이 없으면 페이지 요청은 로그인 주소로 보내고 API 요청은 401로 거부한다. SSO 서버가 답하지 않으면 503이다. 등록자 기록이 켜졌으면 로그인한 사람의 id를 요청 scope(`PERSON_SCOPE_KEY`)에 넣는다. |
| 1.1 | `SsoChecker.check` | `sbmig/web/sso.py` | 세션 값으로 SSO 서버에 확인을 묻고 판정과 사람 id를 반환한다. 판정은 잠시 기억한다. 세션 값은 로그에 쓰지 않는다. |
| 2 | `TokenGuard.__call__` | `sbmig/web/app.py` | SSO가 꺼져 있으면 토큰(`SBMIG_WEB_TOKEN`, 쿠키나 `Authorization: Bearer`)을 확인한다. 토큰이 틀리면 401이다. 토큰이 없으면 루프백 클라이언트만 받고 원격은 403이다(열린 모드 `SBMIG_WEB_OPEN=1`이면 모두 받는다). 다른 사이트에서 온 상태 변경 요청(`cross_site_request`)은 언제나 403이다. |
| 3 | `RegistrantGuard.__call__` | `sbmig/web/registrant_guard.py` | `/api/runs/<id>…`와 `/api/remediations/<id>…` 주소를 그 실행의 등록자에게만 넘긴다. 남의 실행과 없는 실행은 같은 404, 사람 id가 없으면 403, 기록을 물을 수 없으면 503이다. |
| 3.1 | `guarded_id` | `sbmig/web/registrant_guard.py` | 경로에서 접두사와 실행 id를 꺼낸다. 목록 주소와 `/api/remediations/readiness`는 지키지 않는다. |
| 3.2 | `Registrants.is_registrant` | `sbmig/web/registrants.py` | 이 사람이 이 실행 키의 등록자인지 데이터베이스에 묻는다. |
| 4 | `create_app` | `sbmig/web/app.py` | `GET /api/runs` 라우트: 등록자 기록이 켜졌으면 `Registrants.keys_of`로 그 사람의 실행 id만 골라 `RunManager.list_recent(only=…)`에 넘긴다. 꺼져 있으면 모든 실행을 보낸다. |
| 5 | `RunManager.list_recent` | `sbmig/web/runs.py` | 최근 며칠 안의 실행 목록을 만든다. 대기나 진행 중인 실행, 진행 중인 조치, 화면이 열고 있는 실행(`keep`)은 기간과 상관없이 넣는다. |
| 5.1 | `RunManager.list_runs` | `sbmig/web/runs.py` | 실행마다 `status`를 만든다. 한 줄을 만들지 못하면 WARNING을 남기고 읽지 못한 실행(`_unreadable_row`)으로 넣는다. |

읽는 것 / 쓰는 것: 요청 scope의 사람 id, 등록자 기록 테이블. 화면에는 실행 폴더 경로를 보내지 않는다.

멈추거나 실패하는 경우: 401 / 403(문 거부, 사람 id 없음), 404(남의 실행), 503(SSO 서버나 등록자 기록이 답하지 않음).
`GET /api/threads`는 등록자 기록이 켜져 있으면 403이다(스레드 이름에 모든 실행 id가 있다).

### 1.3 업로드에서 대기열의 실행까지

언제 도는지: 화면이 `POST /api/runs?name=&project=&flow=&framework_mode=`로 zip 본문을 보낼 때.
본문을 받기 전에 값부터 검사한다. 잘못된 값으로 큰 본문을 다 받은 뒤 거절하지 않기 위해서다.

같은 요청은 `stop_after`(여기까지만 실행할 이관 단계), `llm_provider`, `configs`도 받는다. 화면에는 이 세 값을 고르는
「고급 설정」 칸(`#adv`)이 있지만 숨겨져 있고, 화면은 그 칸이 보일 때만 이 값을 보낸다. 그래서 화면에서 올린 실행에는 이
값이 없고, `POST /api/runs`를 직접 부르는 요청만 붙일 수 있다. 웹 실행은 dry-run을 켜지 않는다. 어떤 웹 경로도
`dry_run`을 넘기지 않아서 언제나 거짓이다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `create_app` | `sbmig/web/app.py` | `POST /api/runs` 라우트(`start`)다. 실행 방식, 프로젝트명, 처리 방법, 등록자 기록, 크기, 여유 공간을 차례로 확인한 뒤 본문을 `_uploads/.incoming-<hex>.part`에 조각마다 쓴다. 첫 두 바이트가 `PK`가 아니면 400이다. `configs`가 없으면 서버 기본 설정(1.1의 `default_configs`)을 쓴다. |
| 1.1 | `check_flow` | `sbmig/web/runs.py` | 실행 방식을 검사한다. 비었으면 `full`이고 모르는 값이면 400이다. |
| 1.2 | `check_project` | `sbmig/web/runs.py` | 프로젝트명을 `PROJECT_RE`(영문, 숫자, `_`, `-`, 30자 이하)로 검사한다. 거절 문장(`message_ko`)은 화면이 입력란 옆에 보여 준다. |
| 1.3 | `RunManager.framework_mode_problem` | `sbmig/web/runs.py` | 고른 처리 방법을 이 서버 설정으로 쓸 수 있는지 미리 본다(3절). |
| 1.4 | `Registrants.ping` | `sbmig/web/registrants.py` | 등록자 기록이 켜졌으면 데이터베이스가 답하는지 본다. 답하지 않으면 503이다. |
| 1.5 | `RunManager.free_space_problem` | `sbmig/web/runs.py` | 출력 볼륨의 여유 공간이 `fleet.min_free_gb`보다 작으면 507로 거절한다. |
| 1.6 | `RunManager.incoming_path` | `sbmig/web/runs.py` | 받는 중인 본문을 쓸 임시 파일 경로를 만든다. |
| 2 | `RunManager.start_file` | `sbmig/web/runs.py` | 설정 이름을 검사하고(`config/` 밖 파일 금지), `stop_after`와 실행 방식을 검사하고, 설정을 읽고, 처리 방법을 다시 검사한다. `remediation` 실행에 `stop_after`가 붙으면 거절한다. 실행 id를 잡고 등록자를 적은 뒤 모드에 따라 in-process로 시작하거나 `_start_job`으로 넘긴다. 실행 id를 반환한다. |
| 2.1 | `parse_stop_after` | `sbmig/loop/orchestrator.py` | `stop_after` 값을 단계로 바꾼다. `report` 앞 단계만 받고, 모르는 값이면 ValueError(400)다. |
| 2.2 | `load_config` | `sbmig/core/config.py` | 업로드의 설정을 겹친다(2.1). 요청에 `llm_provider`가 있으면 그 값만 덮어쓴다. 설정 검증 오류도 400이다. |
| 2.3 | `check_framework_mode` | `sbmig/web/runs.py` | 처리 방법 값을 검사한다. `remediation` 실행이면 빈 값을 돌려준다. |
| 2.4 | `mode_unavailable` | `sbmig/web/runs.py` | `convert`나 `upgrade`를 골랐는데 설정이 받지 않으면 거절할 예외를 만든다. |
| 2.5 | `RunManager._claim_run_id` | `sbmig/web/runs.py` | 실행 id `<프로젝트명>-YYYYmmdd-HHMMSS-<hex6>`를 만들고 `<out>/<id>` 폴더를 배타적으로 만든다. |
| 2.6 | `Registrants.record` | `sbmig/web/registrants.py` | `on_claim`으로 불린다. 실행 id와 로그인한 사람을 기록한다. 실패하면 잡은 폴더를 지우고 업로드를 503으로 거절한다. |
| 3 | `Workspace.from_input` | `sbmig/core/workspace.py` | in-process: zip을 `_uploads/<run id>-<이름>`으로 옮긴 뒤 작업 공간을 만든다(2.2). 풀기 한도를 넘으면 폴더와 zip을 지우고 400으로 답한다. |
| 4 | `RunManager.start_file` | `sbmig/web/runs.py` | in-process: `Orchestrator(cfg, ws)`를 만들고 저널에 `web_run`(설정, `stop_after`, `llm_provider`, 실행 방식, 처리 방법, 업로드 이름, 프로젝트명)을 쓴 뒤 작업 스레드를 시작하고 대기 줄에 세운다. |
| 5 | `RunManager._worker` | `sbmig/web/runs.py` | 작업 스레드 본체다. 차례가 올 때까지 기다렸다가 in-process면 `sbmig.cli`에서 `attach_file_log`와 `run_exit_code`를 가져와 이 스레드 전용 `sbmig.log`를 붙이고 `_run_thread_body`를 부른다. 끝나면 `run_exit_code`로 종료 코드를 정하고 `SBMIG-RESULT` 줄을 그 로그에 남긴 뒤 `finished` 이벤트와 `web-status.json`을 쓴다. |
| 5.1 | `_FifoTurns.turn` | `sbmig/web/runs.py` | 업로드 순서대로 `max_parallel`개까지 들여보낸다. Job 모드는 받은 슬롯 번호를 실행에 둔다. |
| 5.2 | `attach_file_log` | `sbmig/cli.py` | 이 스레드와 이 스레드가 물려준 LangGraph 실행기 스레드의 로그만 그 실행의 `sbmig.log`에 쓰도록 스레드 필터를 건다. |
| 6 | `RunManager._run_thread_body` | `sbmig/web/runs.py` | `stream_graph`로 이관을 돌린다(2.3). `stop_after`, 기본값이 아닌 실행 방식, 고른 처리 방법을 넘긴다. 노드마다 `node` 이벤트를 쌓고 중지 요청을 본다(1.7). LangGraph를 불러올 수 없으면 `Orchestrator.run`으로 넘긴다. inline 엔진으로 도는 것은 `loop.engine: inline`일 때뿐이다. 최종 보고서를 반환한다. |
| 7 | `_write_web_status` | `sbmig/web/runs.py` | 끝난 실행의 종료 코드, 오류, 중지 요청, 마지막 노드, 성공 여부를 `web-status.json`에 쓴다. 메모리에서 빠진 실행은 이 파일로 답한다. |

읽는 것 / 쓰는 것: `_uploads/`의 zip, `<run dir>/journal.jsonl`의 `web_run`, 실행별 `sbmig.log`, `web-status.json`.

멈추거나 실패하는 경우: 400(값, 설정 이름, 설정 검증, zip이 아님, 풀기 한도), 403(등록자 기록이 켜졌는데 사람 id 없음),
413(크기), 503(등록자 기록), 507(여유 공간). 작업 스레드 안에서 예상하지 못한 예외가 나면 `_record_crash`가 실행을 exit 3으로
기록하고 화면에 `error` 이벤트를 보낸다.

### 1.4 Job 모드: 실행이 k8s Job(또는 로컬 Job)이 되기까지

언제 도는지: `effective_mode`가 `k8s-job`이나 `local-job`일 때. 웹 파드(Main)는 이관을 직접 돌리지 않는다.
Main은 `<run dir>/control/`만 쓰고 나머지 실행 폴더는 Worker가 쓴다. 상태는 `queued`, `creating`, `created`, `running`을
거쳐 `finished`, `stopped`, `lost`, `failed` 중 하나로 끝난다(`RunState`).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `RunManager._start_job` | `sbmig/web/runs.py` | zip을 `<run dir>/source.zip`으로 옮기고 `control/request.json`(접수 때 고정한 값)과 `control/state.json`(`queued`)을 작업 스레드보다 먼저 쓴다. 저널에 `web_run`(모드 포함)을 쓰고 대기 줄에 세운다. |
| 1.1 | `sha256_file` | `sbmig/web/contract.py` | 업로드 zip의 sha256을 계산해 `request.json`에 고정한다. |
| 1.2 | `config_digests` | `sbmig/web/contract.py` | `default.yml`과 고른 설정 파일의 sha256을 이름별로 계산해 고정한다. |
| 1.3 | `sbmig_version` | `sbmig/web/contract.py` | `<버전>+<코드 해시>`를 계산해 고정한다. 코드 해시는 `build_digest`가 `sbmig/**/*.py`, `config/*.yml`, `knowledge/**`의 내용으로 만든다. |
| 1.4 | `RequestRecord.write` | `sbmig/web/contract.py` | `control/request.json`을 원자적으로 쓴다. 이 파일은 그 뒤로 바뀌지 않는다. |
| 2 | `RunManager._worker` | `sbmig/web/runs.py` | 차례가 오면 슬롯 번호를 받고 `_run_job`을 부른다. 끝나면 슬롯을 가진 채로 종료 상태를 기록한다(`_close_job_run`). |
| 3 | `RunManager._run_job` | `sbmig/web/runs.py` | 대기 중에 중지나 서버 종료가 왔으면 Job을 만들지 않는다. 아니면 Job을 만들거나(재시작 뒤면 이어받거나) `_watch_job`으로 감시한다. 실패해도 우리 Job이 끝난 것을 API로 확인한 뒤에만 차례를 넘긴다. |
| 3.1 | `RunManager._job_client_or_fail` | `sbmig/web/runs.py` | 처음 한 번 클라이언트를 만든다. `local-job`이면 `LocalJobClient`, 아니면 `K8sClient.connect`다. |
| 4 | `RunManager._create_job` | `sbmig/web/runs.py` | Job을 만드는 유일한 곳이다. 템플릿에 값을 채우고, `creating` 상태에 Job 이름, 환경 변수 해시, 설정 해시, sbmig 버전, 슬롯을 먼저 쓴 뒤 만든다. 응답이 불확실하면(409, 전송 오류) 같은 이름의 Job을 찾아 우리 것이면 이어받는다. 성공하면 `created`와 저널 `job_created`를 쓴다. |
| 4.1 | `RunManager._job_env` | `sbmig/web/runs.py` | Job에 넣을 실행별 환경 변수를 만든다: `SBMIG_SOURCE_ZIP`, `SBMIG_OUT`, `SBMIG_RUN_ID`, `SBMIG_CONFIG`(서버가 고른 설정 파일 경로), `SBMIG_FLOW`(항상), `SBMIG_JOB_ATTEMPT`, 있을 때만 `SBMIG_STOP_AFTER`, `SBMIG_LLM_PROVIDER`, `SBMIG_JOB_SLOT`, `SBMIG_WORKER_ACTION`, `SBMIG_FRAMEWORK_MODE`. |
| 4.2 | `RunManager._env_pins` | `sbmig/web/runs.py` | 설정이 읽는 환경 변수의 해시(`env_pins`)를 만든다. 비밀로 보이는 이름은 넣지 않는다. 정책(`SBMIG_JOB_ENV_PIN`)이 `off`면 만들지 않는다. 기본은 `k8s-job`에서 `refuse`, `local-job`에서 `off`다. |
| 4.3 | `RunManager._image_pins` | `sbmig/web/runs.py` | 지금 Job을 만드는 Main의 설정 해시와 sbmig 버전을 만든다. 대기 중에 웹 파드가 새 이미지로 바뀌어도 지금 두 파드가 같으면 통과하게 한다. |
| 4.4 | `render_job` | `sbmig/web/k8s.py` | 템플릿에 Job 이름(`job_name`: `sbmig-<run id>`, 63자 안), 라벨 `sbmig-run-id`와 `sbmig-owner`(요청마다 난수), 환경 변수를 채운 매니페스트를 만든다. |
| 4.5 | `K8sClient.create_job` | `sbmig/web/k8s.py` | 쿠버네티스 API로 Job을 만든다. |
| 4.6 | `LocalJobClient.create_job` | `sbmig/web/localjob.py` | `local-job`: 매니페스트의 실행별 환경 변수만 골라(`_env_of`) `python -m sbmig.web.worker`를 새 프로세스 그룹으로 띄운다. 출력은 `job-local.log`와 서버 콘솔(`[job <run id>]`)로 간다. |
| 5 | `RunManager._watch_job` | `sbmig/web/runs.py` | Job이 끝날 때까지 `job_poll_s`(기본 2초)마다 본다. 파드가 Running이면 `running`으로 바꾸고, `job-status.json`이 이 실행과 이 시도의 것이면 그 종료 코드를 실행의 종료 코드로 쓴다. 파일이 없으면 컨테이너 종료 코드를 확인되지 않은 결과로 쓴다. Job이 사라졌으면 `lost`다. |
| 5.1 | `RunManager._poll_job` | `sbmig/web/runs.py` | Job 상태를 한 번 묻는다. API가 `SBMIG_JOB_API_GRACE_S`(기본 300초) 넘게 답하지 않으면 저널 `job_api_unavailable`과 화면 알림을 한 번 남기고 슬롯을 잡은 채 계속 묻는다. |
| 5.2 | `RunManager._note_pod_waiting` | `sbmig/web/runs.py` | 파드가 오래 시작하지 못하면(Pending 등) 쿠버네티스 이벤트에서 이유를 찾아 화면과 저널(`job_pod_pending`)에 알린다. |
| 5.3 | `RunManager._accept_status` | `sbmig/web/runs.py` | `job-status.json`의 run id와 시도 번호가 맞을 때만 결과로 받는다. 다른 시도의 파일은 한 번 경고하고 무시한다. |
| 5.4 | `RunManager._hold_until_ended` | `sbmig/web/runs.py` | 결과를 받은 뒤에도 파드가 실제로 끝날 때까지 슬롯을 잡는다. `SBMIG_JOB_EXIT_GRACE_S`(기본 120초)가 지나면 우리 라벨의 Job만 지우고 사라질 때까지 기다린다. |
| 6 | `RunManager._settle_job_run` | `sbmig/web/runs.py` | 결과를 확정하고 `control/state.json`을 종료 상태로 쓴다. 성공 여부는 `report.json`의 `success`에서 읽는다. 결과를 믿을 수 없으면 오류에 `result not verified`가 붙는다. |

읽는 것 / 쓰는 것: 쓰는 것은 `source.zip`, `control/request.json`, `control/state.json`, 저널 `web_run`, `job_created`,
`job_adopted`, `job_api_unavailable`, `job_api_back`, `job_pod_pending`, `job_deleted`. 읽는 것은 `job-status.json`,
`report.json`, Job과 파드 상태, 쿠버네티스 이벤트(권한이 있을 때).

멈추거나 실패하는 경우:
- 템플릿이 없거나 Job이 아니면 `K8sError`로 실행이 `failed`, exit 3이다.
- 같은 이름의 Job이 있는데 라벨이 다르면 이어받지도 지우지도 않고 실패로 끝낸다.
- 결과 파일 없이 파드가 죽으면(메모리 부족 등) `lost`, exit 3이고 화면에는 결과를 확인하지 못했다고 나온다.

### 1.5 빌드 파드의 Worker

언제 도는지: Job의 컨테이너가 `python -m sbmig.web.worker`를 실행할 때(`local-job`은 자식 프로세스). 옵션은 없고 모든
값이 환경 변수로 온다. Worker는 `control/`을 읽기만 한다.

Worker와 그 자식의 약속: Worker는 자식 `python -m sbmig.cli run`에 다음만 넘긴다. 업로드 zip 경로(`SBMIG_SOURCE_ZIP`),
서버가 고른 설정 파일마다 `--config`, 마지막 `--config`로 `worker-paths.yml`, `--out`(`SBMIG_OUT`), `--run-id`, 업로드에
`stop_after`가 있었을 때만 `--stop-after`, `llm_provider`가 있었을 때만 `--llm-provider`, 실행 방식이 `remediation`일 때만
`--flow remediation`, 실행 방식이 `full`이고 처리 방법을 골랐을 때만 `--framework-mode`. 실행 방식과 처리 방법은
`request.json`의 값으로 정하고, 나머지는 Main이 넣은 환경 변수에서 온다. 자식은 이 값으로 2절의 길을 간다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `main` | `sbmig/web/worker.py` | 필수 환경 변수, 할 일(`SBMIG_WORKER_ACTION`), `request.json`, 고정 값, 환경 변수를 차례로 확인한다. 하나라도 실패하면 거절하고 exit 3이다. 통과하면 저널 `worker_started`를 쓰고 종료 신호 처리기를 건 뒤 `_run`으로 넘긴다. |
| 1.1 | `RequestRecord.read` | `sbmig/web/contract.py` | `control/request.json`을 읽는다. 없으면 Main이 접수하지 않은 요청이라 거절한다. |
| 1.2 | `record_value_problems` | `sbmig/web/worker.py` | `request.json`의 실행 방식과 처리 방법이 아는 값인지 본다. |
| 1.3 | `verify_request` | `sbmig/web/contract.py` | 두 이미지 사이의 버전 확인이다. zip sha256과 run id는 `request.json`과, 설정 해시와 sbmig 버전은 이 Job을 만든 Main이 `state.json`에 쓴 값과 비교한다. 다르면 문장 목록과 `IMAGE_DIFFERS_HINT`를 돌려준다. |
| 1.4 | `check_environment` | `sbmig/web/worker.py` | Main이 고정한 환경 변수 해시와 이 파드의 해시를 비교한다. `SBMIG_CONFIG`, `SBMIG_STOP_AFTER`, `SBMIG_LLM_PROVIDER`, `SBMIG_FLOW`, `SBMIG_FRAMEWORK_MODE`도 `request.json`과 비교한다. 결과에는 변수 이름만 담는다. |
| 1.5 | `_refuse` | `sbmig/web/worker.py` | 거절 사유를 파드 로그(`REFUSED: …`), 저널 `worker_refused`, `job-status.json`(exit 3)에 쓴다. |
| 1.6 | `install_stop_signals` | `sbmig/web/worker.py` | 파드의 PID 1은 처리기가 없으면 SIGTERM을 무시한다. 처리기를 건다. |
| 2 | `_run` | `sbmig/web/worker.py` | 자식 명령을 만들고 실행한다. 여기부터는 무슨 일이 있어도 결과 파일을 남긴다. |
| 2.1 | `write_paths_yml` | `sbmig/web/worker.py` | 자식이 마지막 `--config`로 읽을 `worker-paths.yml`을 쓴다. `SBMIG_KB_DIR`이 있으면 `kb.dir`을 넣고, `SBMIG_WORKER_LLM_RECORDS=1`이 아니면 LLM 원문 기록을 끈다. |
| 2.2 | `resolve_configs` | `sbmig/web/worker.py` | `SBMIG_CONFIG`가 있으면 그 값을, 없으면 `request.json`의 설정 이름을 `<repo>/config/` 경로로 바꾼다. |
| 2.3 | `build_command` | `sbmig/web/worker.py` | 위 약속대로 `python -m sbmig.cli run <zip> --config … --config worker-paths.yml --out <out> --run-id <id> [--stop-after] [--llm-provider] [--flow remediation] [--framework-mode …]`를 만든다. 실행 방식이 `remediation`이면 `--framework-mode`는 붙이지 않는다. |
| 2.4 | `child_environ` | `sbmig/web/worker.py` | 자식 환경 변수를 만든다. `SBMIG_REDACT_OUTPUT=1`을 항상 넣고, 기록을 켜지 않았으면 LLM 기록 폴더 변수를 뺀다. |
| 2.5 | `apply_slot_repo` | `sbmig/web/worker.py` | 슬롯 2번부터는 Maven 로컬 저장소를 `<저장소>-slot<k>`로 나눠 자식 환경에만 넣는다. 만들 수 없으면 파드 안 임시 저장소를 쓴다. 저널 `worker_slot`을 쓴다. |
| 2.6 | `default_run_child` | `sbmig/web/worker.py` | 자식을 실행하고 출력을 줄마다 마스킹해서 파드 로그로 보낸다. 자식의 종료 코드를 반환한다. 종료 신호나 예외가 나면 자식 트리를 끝낸 뒤 다시 던진다. |
| 3 | `redact_run_dir` | `sbmig/web/redact.py` | 끝난 실행 폴더의 텍스트 파일을 비밀 값으로 마스킹한다. Main은 이 마스킹이 끝나기 전까지 결과 파일을 내주지 않는다. |
| 4 | `last_result_line` | `sbmig/web/worker.py` | 자식이 `sbmig.log`에 남긴 마지막 `SBMIG-RESULT` 줄을 찾아 파드 로그에 다시 출력한다. |
| 5 | `JobStatus.write` | `sbmig/web/contract.py` | `job-status.json`(자식의 종료 코드, run id, 시도 번호, sbmig 버전, 오류)을 원자적으로 쓴다. Main은 이 파일로 결과를 받는다. |
| 6 | `stop_process_tree` | `sbmig/web/worker.py` | 자식 실행 중에 SIGTERM이 오면 자식 트리 전체(따로 세션을 연 Maven 포함)에 신호를 보내고 `TERM_GRACE_S` 뒤 남은 것을 SIGKILL한다. |
| 6.1 | `_finish_terminated` | `sbmig/web/worker.py` | 신호로 끊긴 실행을 마스킹하고 exit 3과 `the Worker was terminated by …` 오류를 `job-status.json`에 쓴다. 이관이 이미 끝났으면 그 결과 줄을 오류 문장에 붙인다. |

읽는 것 / 쓰는 것: 읽는 것은 `control/request.json`, `control/state.json`, `source.zip`, 환경 변수. 쓰는 것은
`worker-paths.yml`, 저널 `worker_started`, `worker_slot`, `worker_env_differs`, `worker_refused`, `worker_finished`,
`job-status.json`. 자식 `run`은 2절의 파일을 모두 쓴다.

멈추거나 실패하는 경우:
- 버전이나 설정 해시가 다르면 거절하고 exit 3이다. 화면에는 「웹 파드와 빌드 파드의 프로그램 버전이 서로 달라 진행하지
  않았습니다.」로 시작하는 문장(`IMAGE_DIFFERS_KO`)이 나온다. 두 이미지를 함께 다시 만들어 올리고 웹 파드를 재시작한다.
- 환경 변수 차이는 정책 `refuse`면 거절, `warn`이면 저널에 이름만 남기고 계속한다.
- Worker 종료 코드는 3(중단), 2(빌드 실패이고 `SBMIG_FAIL_JOB_ON_BUILD_FAIL=1`일 때만), 그 밖은 0이다. 그래서 빌드가
  실패한 실행도 Job은 보통 Succeeded이고, 결과는 `job-status.json`의 종료 코드가 말한다.

### 1.6 화면이 진행 상황을 아는 방식

언제 도는지: 화면이 실행을 열면 `GET /api/runs/{id}`로 상태를 한 번 받고 `GET /api/runs/{id}/events`(SSE)를 연다.
화면(`sbmig/web/static/index.html`)은 CDN이나 웹 폰트 없는 파일 하나다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `create_app` | `sbmig/web/app.py` | `GET /api/runs/{run_id}`와 `/events` 라우트다. id를 `RUN_ID_RE`로 검사하고(`_check_id`), SSE 응답에는 `X-Accel-Buffering: no`를 붙여 앞단 프록시가 모아 보내지 않게 한다. |
| 2 | `RunManager.status` | `sbmig/web/runs.py` | 실행 상태 dict를 만든다. 메모리에 있으면 그 값을, 없으면 `control/state.json`, `web-status.json`, `job-status.json`, 저널의 `job_created`, 폴더 순으로 본다. `report.json`이 있으면 성공 여부, 차단, 미해결, LLM 호출, 오류 수, 중단 사유(한국어 `abort_reason_ko`), 조치 요약, 내려받을 파일 목록을 담는다. |
| 3 | `RunManager.events` | `sbmig/web/runs.py` | SSE 생성기다. 처음에 `status`를 보내고, 메모리의 `node` / `error` 이벤트와 `journal.jsonl`, `sbmig.log`의 새 줄을 시각순으로 섞어 보낸다. 상태나 대기 순번이 바뀌면 `status`를 다시 보내고, 15초 동안 보낼 것이 없으면 `ping`을 보낸다. 끝나면 `report`(report.md 본문), `status`, `end`를 보낸다. |
| 3.1 | `_new_lines` | `sbmig/web/runs.py` | 파일에 새로 붙은 완성된 줄만 읽는다. 반쪽 줄은 다음으로 미룬다. |
| 3.2 | `RunManager._push` | `sbmig/web/runs.py` | in-process 실행의 이벤트를 메모리 기록에 쌓고 기다리는 SSE를 깨운다. 출력 마스킹이 켜져 있으면 이벤트도 마스킹한다. |
| 4 | `RunManager.events` | `sbmig/web/runs.py` | Job 모드나 지난 실행은 빌드 파드가 쓴 저널의 `graph_node_end` 줄을 화면의 `node` 이벤트로 바꾼다. 조치를 시작하지 않은 remediation 노드는 `not_started`로 표시해 화면이 완료로 그리지 않게 한다. |
| 5 | `_jsonable` | `sbmig/web/runs.py` | 그래프 상태 갱신을 JSON으로 바꾼다. 2만 자를 넘으면 키 이름만 보낸다. |

읽는 것 / 쓰는 것: 읽기만 한다. `journal.jsonl`, `sbmig.log`, `report.json`, `report.md`, 제어 파일들.

멈추거나 실패하는 경우: 모르는 실행은 404다. 서버가 종료되면 `end`에 `reason: server shutdown`을 담아 연결을 놓는다.
브라우저는 나중에 다시 연결한다.

### 1.7 중지

언제 도는지: 화면이 `POST /api/runs/{id}/stop`을 보낼 때. 중지는 그래프 노드 사이(또는 수정 루프의 빌드 라운드 사이)에서만
적용된다. 진행 중인 Maven 빌드나 LLM 호출은 끊지 않는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `RunManager.stop` | `sbmig/web/runs.py` | 실행의 `cancel`을 세운다. Job 모드에서 아직 대기 중이면 바로 줄에서 빠지고 Job 없이 `stopped`로 끝난다. 모르는 실행이거나 이미 끝났으면 False다. |
| 2 | `RunManager._run_thread_body` | `sbmig/web/runs.py` | in-process: 노드 하나가 끝날 때마다 `cancel`을 본다. 최종 빌드(verify 묶음), finalize, remediation 노드 뒤의 요청은 무시하고 정상으로 끝낸다. 그 전이면 멈춘다. |
| 2.1 | `_mark_stopped` | `sbmig/web/runs.py` | 마감 전 보고서에 `stopped by user (web UI) …` 사유로 `_abort`를 기록한다. 종료 코드는 3이 된다. |
| 2.2 | `_finalize_stopped` | `sbmig/web/runs.py` | 엔진이 닫힐 때 보고서를 마감하지 않았으면 `_finalize`를 불러 report.md와 report.json을 쓴다. |
| 3 | `RunManager._watch_job` | `sbmig/web/runs.py` | Job 모드: `<run dir>/stop.request`를 쓰고 저널 `stop_request_sent`를 남긴다. 파드가 아직 시작하지 않았으면 바로 지우고(`_delete_before_start`), 시작했으면 `SBMIG_JOB_STOP_GRACE_S`(기본 2700초) 동안 Worker가 스스로 멈추기를 기다린 뒤 우리 라벨의 Job만 지운다. |
| 4 | `stop_requested` | `sbmig/graph/engine.py` | 빌드 파드의 그래프 엔진이 노드 사이에서 `stop.request`를 본다. 처리는 2.4의 `_user_stop_fn`과 `Orchestrator.late_stop`이 한다. |
| 5 | `Orchestrator._stop_file_abort` | `sbmig/loop/orchestrator.py` | inline 엔진이 단계 묶음 사이에서 같은 파일을 보고 같은 방식으로 멈춘다. |

읽는 것 / 쓰는 것: `stop.request`(Main이 쓰고 Worker 쪽 엔진이 읽는다), 저널 `stop_request_sent`, `stop_request`,
`job_deleted_before_start`, `job_deleted`.

멈추거나 실패하는 경우: 멈춘 실행은 최종 빌드가 없고 플래그 `aborted`, exit 3이다. 화면은 실패가 아니라 주의 색으로
보여 준다(`status`의 `user_stop`). 파드가 시작하기 전에 지운 실행은 `stop_reason_ko`를 한 줄 보여 준다.

### 1.8 웹 파드 재시작과 실행 이어받기

언제 도는지: Job 모드의 `RunManager`가 만들어질 때 한 번. in-process 실행은 서버와 함께 끝나서 이어받을 것이 없다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `RunManager.recover` | `sbmig/web/runs.py` | `<out>/*/control/state.json`과 `remediation-resume.json`을 읽는다. 끝나지 않은 상태만 모으고, Job이 있을 수 있는 실행(슬롯을 가졌던 실행)을 먼저, `queued` 실행을 그 뒤에 접수 시각 순으로 처리한다. |
| 1.1 | `ControlState.read` | `sbmig/web/contract.py` | 제어 상태 파일을 읽는다. 깨졌으면 로그만 남기고 건너뛴다. |
| 2 | `RunManager._resume` | `sbmig/web/runs.py` | 실행을 메모리에 다시 등록하고 작업 스레드를 시작한다. `queued`는 줄 끝에 서고, `creating`은 같은 이름의 Job이 있으면 이어받고(`probe`), `created` / `running`은 이어받아 감시만 한다(`adopt`). 기록된 슬롯을 한도와 상관없이 다시 잡는다. |
| 3 | `RunManager._job_exists` | `sbmig/web/runs.py` | 같은 이름의 Job이 있는지 API가 답할 때까지 묻는다. 라벨이 이 요청의 것이 아니면 이어받지 않는다. |
| 4 | `RunManager._adopt` | `sbmig/web/runs.py` | Job을 이어받았다고 저널 `job_adopted`에 쓰고 상태를 `created`로 맞춘다. 그 뒤로는 1.4의 `_watch_job`이 같다. |
| 5 | `RunManager.shutdown` | `sbmig/web/runs.py` | 서버가 내려갈 때 열린 SSE를 끝내고 in-process 실행에 중지를 요청하고 남은 Maven 프로세스를 끈다. Job은 클러스터에서 계속 돌고, 감시 스레드는 상태 파일을 그대로 두고 빠진다(`keep_state`). |

읽는 것 / 쓰는 것: `control/state.json`, `control/request.json`, `control/remediation-resume.json`.

멈추거나 실패하는 경우: `local-job`의 끝나지 않은 실행은 자식 프로세스가 서버와 함께 끝나서 `lost`(`LOCAL_LOST`)로
기록된다. Job이 밖에서 지워졌으면 `lost`, 중지 요청 뒤에 사라졌으면 `stopped`다.

### 1.9 결과와 보고서 내려받기

언제 도는지: 화면이 결과 칸의 단추를 누를 때. 관리자 페이지(`/admin`)와 코드 변경 화면도 같은 실행 폴더를 읽는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `create_app` | `sbmig/web/app.py` | `GET /api/runs/{run_id}/files/{name}` 라우트다. `SERVED_FILES`(report.md, report.json, result.zip, sbmig.log, journal.jsonl, changes.patch, plan.json, profile.json, errors.md, errors.jsonl)에 있는 이름만 내준다. zip, csv, jsonl과 `?download`가 붙은 요청은 첨부 파일이고 그 밖은 바로 보여 준다. 첨부할 때 `report.md` / `report.json`은 `migration-report.md` / `migration-report.json`(`DOWNLOAD_NAMES`) 이름으로 내려간다. |
| 2 | `RunManager.file_withheld` | `sbmig/web/runs.py` | 마지막 마스킹이 아직 남은 실행이면 `sbmig.log`와 `journal.jsonl` 말고는 내주지 않는다(409). 두 파일은 기록할 때 이미 마스킹된다. |
| 3 | `RunManager.project_name` | `sbmig/web/runs.py` | 업로드 때 입력한 프로젝트명을 찾는다. |
| 3.1 | `zip_download_name` | `sbmig/web/contract.py` | `result.zip`을 `<프로젝트명>-migration.zip` 같은 이름으로 내려받게 한다. 실행 폴더 안의 이름은 그대로다. |
| 4 | `create_codediff_router` | `sbmig/web/codediff.py` | 「코드 변경」 화면의 `/api/runs/{run_id}/codediff…` 라우트를 만든다. 빌드 파드가 남긴 `codediff/`와 `result.zip`만 읽는다. 웹 파드는 git을 돌리지 않는다. |
| 5 | `create_admin_router` | `sbmig/web/admin.py` | 관리자 페이지의 라우트(프로젝트별 토큰 사용량, 로그 ZIP)를 만든다. 사이트 문 뒤에서 자기 로그인을 한 번 더 요구한다. |

읽는 것 / 쓰는 것: 실행 폴더의 결과 파일(5절 표). 멈추거나 실패하는 경우: 모르는 이름이나 없는 파일은 404, 마스킹 전이면
409다.

## 2. 실행 프로세스 안에서 오케스트레이터까지

이관을 실제로 돌리는 프로세스는 모드마다 다르다.
- Job 모드(`k8s-job`, `local-job`): 빌드 파드의 Worker가 띄운 자식 `python -m sbmig.cli run`(1.5)이다. 자식은 `_main`을
  거쳐 `run`으로 들어가고, `Orchestrator.run`이 엔진 설정 `loop.engine`에 따라 그래프나 inline 엔진을 고른다.
- in-process: 웹 프로세스 자신이다. `RunManager.start_file`(1.3)이 설정과 작업 공간과 오케스트레이터를 만들고, 작업
  스레드의 `_run_thread_body`가 `stream_graph`로 그래프를 직접 돌린다. 이 경로는 `loop.engine` 값과 상관없이 그래프 엔진을
  쓴다. LangGraph를 불러올 수 없으면 `Orchestrator.run`으로 넘기는데, 그때도 `loop.engine`이 `inline`일 때만 inline 엔진으로
  돌고 기본값 `graph`면 `internal error`로 중단된다(exit 3).

### 2.1 실행 값 정리와 설정 겹치기

언제 도는지: 업로드를 받을 때 `RunManager.start_file`이 모든 모드에서 한 번 돌고(웹 파드의 환경), Job 모드는 자식 `run`이
시작할 때 빌드 파드의 환경으로 한 번 더 돈다.
설정은 이 순서로 겹친다. 이미지 안의 `config/default.yml`, 서버가 고른 설정 파일(웹 파드의 기본 설정 이름, Job 모드는
`SBMIG_CONFIG`로 넘어간 경로), Job 모드에서는 마지막으로 `worker-paths.yml`, 그다음 ConfigMap 등에서 온
`SBMIG_<절>__<키>` 환경 변수, 그다음 실행별 값(업로드의 `llm_provider`), 마지막으로 `${VAR}` 치환이다. 환경 변수가 yml보다
위라서 `worker-paths.yml`의 값도 환경 변수가 이긴다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_main` | `sbmig/cli.py` | Job 모드: 자식 `run` 앞에서 먼저 돈다. 콘솔 스트림을 고치고, 출력 마스킹을 설치하고, 로그를 설정한다. Worker가 자식 환경에 `SBMIG_REDACT_OUTPUT=1`을 늘 넣으므로 자식은 언제나 마스킹을 켠 채로 돈다. 마스킹을 설치하지 못하면 자식은 exit 3으로 끝난다. |
| 1.1 | `install_redaction_if_requested` | `sbmig/cli.py` | `SBMIG_REDACT_OUTPUT=1`이면 로그와 콘솔에 비밀 값 마스킹 필터를 건다. |
| 2 | `run` | `sbmig/cli.py` | Job 모드: Worker가 넘긴 값을 받는다. `--llm-provider`는 설정 덮어쓰기 값 `llm.provider`가 된다. 그 밖의 설정 덮어쓰기 값은 Worker가 넘기지 않는다. |
| 2.1 | `parse_stop_after` | `sbmig/loop/orchestrator.py` | `--stop-after`(업로드의 `stop_after`)를 단계(`Phase`)로 바꾼다. `report` 앞 단계만 받는다. 웹은 업로드 때 같은 함수로 이미 검사했다. |
| 2.2 | `check_flow` | `sbmig/loop/orchestrator.py` | `--flow` 값을 `full` / `remediation`으로 정리한다(`parse_flow`). `remediation`에 `stop_after`가 붙으면 ValueError를 던진다. |
| 2.3 | `parse_framework_mode` | `sbmig/loop/convert.py` | `--framework-mode`를 `reduced` / `convert` / `upgrade` 중 하나로 정리한다. 빈 값은 고르지 않은 것과 같다. |
| 2.4 | `_load` | `sbmig/cli.py` | 설정을 읽는다. 검증 오류면 문제를 파드 로그에 쓰고 exit 2로 끝낸다. |
| 3 | `RunManager.start_file` | `sbmig/web/runs.py` | 모든 모드: 업로드 때 웹 프로세스 안에서 같은 검사를 한다. Job 모드로 넘기기 전에 돈다. `parse_stop_after`와 웹 쪽 `check_flow`로 값을 검사하고, `config/` 아래 서버 설정 파일과 `llm_provider` 덮어쓰기로 `load_config`를 부른다. |
| 4 | `load_config` | `sbmig/core/config.py` | 위 순서대로 설정을 겹친다. 그 전에 `.env`가 있으면 환경 변수로 읽는다(`load_dotenv_files`). |
| 4.1 | `deep_merge` | `sbmig/core/config.py` | yml 파일을 안쪽 키까지 합친다. 뒤 파일의 값이 이긴다. |
| 4.2 | `_apply_env_overrides` | `sbmig/core/config.py` | `SBMIG_<절>__<키>` 환경 변수를 설정 키로 바꿔 덮어쓴다. 쿠버네티스 ConfigMap 값이 이 경로로 들어온다. |
| 4.3 | `merge_explicit` | `sbmig/core/config.py` | 실행별 값(`llm.provider`)을 환경 변수보다 위에 합친다. 환경 변수 값을 덮어쓰면 INFO 한 줄을 남긴다. |
| 4.4 | `_warn_unknown_keys` | `sbmig/core/config.py` | yml과 `SBMIG_*__*` 환경 변수 이름의 오타를 경고로 모은다. 경고는 `cfg._config_warnings`에 남고 접수 단계가 실행 로그에 다시 쓴다. |

읽는 것 / 쓰는 것: `config/default.yml`, 서버가 고른 `config/*.yml`, `worker-paths.yml`(Job 모드), `SBMIG_*` 환경 변수.

멈추거나 실패하는 경우:
- 모든 모드: 업로드 때 값이나 설정이 틀리면 업로드가 400으로 거절되고 실행 폴더가 남지 않는다.
- Job 모드: 값과 설정은 웹이 업로드 때 이미 검사했고 Worker가 `request.json`과 다시 비교한다. 빌드 파드의 환경 변수나
  `worker-paths.yml` 때문에 설정 검증이 실패하면 자식이 exit 2로 끝나고 보고서가 없다. 그 종료 코드가 `job-status.json`을 거쳐 실행의 종료 코드가 된다.

### 2.2 작업 공간과 git 스냅샷

언제 도는지: 설정을 읽은 직후 한 번 돈다. Job 모드는 자식 `run`이 `source.zip`으로, in-process는 `RunManager.start_file`이
`_uploads/`의 zip으로 부른다. git 스냅샷은 오케스트레이터의 접수 단계 첫 줄에서 찍힌다(`full` 실행만). `remediation`
실행은 프로젝트를 바꾸지 않아서 git을 만들지 않는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `ZipLimits.from_config` | `sbmig/core/workspace.py` | 설정의 `intake.*`에서 zip 풀기 한도(전체 크기, 항목 크기, 압축률)를 만든다. |
| 2 | `Workspace.from_input` | `sbmig/core/workspace.py` | 업로드 zip을 풀어 `<out>/<run id>/project`를 만든다. `.git`, `.idea`, `*.iml`, `__MACOSX` 등은 빼고 복사한다. |
| 2.1 | `_safe_extract` | `sbmig/core/workspace.py` | zip을 임시 폴더에 푼다. 폴더 밖으로 나가는 경로와 한도를 넘는 항목을 막는다. 한도를 넘으면 `ZipRefused`를 던진다. |
| 2.2 | `_detect_project_root` | `sbmig/core/workspace.py` | 푼 폴더에서 프로젝트 루트를 찾는다. 최상위 폴더가 하나뿐이면 그 안으로 들어가고, 빌드 파일(pom.xml, Gradle, build.xml)이 보이면 멈춘다. |
| 2.3 | `Workspace.journal` | `sbmig/core/workspace.py` | `journal.jsonl`에 `intake`(원본 경로, 프로젝트 폴더) 한 줄을 쓴다. 한도 초과면 `intake_refused`를 쓰고 빈 `project/`와 `intake_refusal` 사유를 가진 작업 공간을 반환한다. |
| 3 | `attach_file_log` | `sbmig/cli.py` | Job 모드: 자식 `run`이 실행 폴더의 `sbmig.log`에 DEBUG 로그를 붙인다. in-process는 작업 스레드가 같은 함수로 붙인다(1.3). 사람이 문제를 보고할 때 보내는 파일이다. |
| 4 | `Orchestrator.__init__` | `sbmig/loop/orchestrator.py` | 설정과 작업 공간을 받는다. 분석기, Maven, LLM, KB 같은 협력 객체는 처음 쓸 때 만든다. Job 모드의 자식은 `source`(업로드 zip)도 넘긴다. `remediation` 실행이 조치에 넘길 원본이다. |
| 5 | `refuse_intake` | `sbmig/cli.py` | Job 모드: `ws.intake_refusal`이 있으면 run guard를 열고 `_abort`만 기록한다. Maven과 LLM은 부르지 않고 보고서만 남긴다. in-process는 이 경우 업로드를 400으로 거절한다. |
| 6 | `Workspace.git_init` | `sbmig/core/workspace.py` | 접수 단계(`Orchestrator._step_intake`)가 맨 먼저 부른다. 프로젝트를 브랜치 `sbmig/<run id>`의 git 저장소로 만들고 `.gitignore`와 `.git/info/attributes`를 맞춘 뒤 `sbmig: as-is snapshot` 커밋을 만든다. |
| 6.1 | `Workspace._gitignore_lines` | `sbmig/core/workspace.py` | pom 옆의 `target/`, `*.class`, `.sbmig/`, 빌드가 만드는 파일을 무시 목록에 넣는다. 소스 패키지 안의 `target` 폴더는 무시하지 않는다. |
| 6.2 | `Workspace.commit` | `sbmig/core/workspace.py` | 지금 상태를 커밋하고 HEAD를 반환한다. 무시 규칙에 걸린 jar도 빌드 산출물 밖이면 강제로 넣는다(`_force_add_ignored_jars`). |
| 6.3 | `Workspace._git_bytes` | `sbmig/core/workspace.py` | git 명령 하나를 실행한다. 프롬프트, 서명, 훅을 끄고 작성자를 `sbmig`로 고정하고 `GIT_TIMEOUT_S`(600초) 타임아웃을 건다. |

읽는 것 / 쓰는 것:
- 쓰는 것: `<run dir>/project/`(복사본, `.git` 포함), `<run dir>/logs/`(빈 폴더), `journal.jsonl`의 `intake` 또는
  `intake_refused`, `sbmig.log`.
- 실행 폴더에 `dump-threads` 파일이 생기면 스레드 덤프를 남기도록 `Workspace.__init__`이 감시를 건다.

멈추거나 실패하는 경우:
- `project/` 폴더가 이미 있으면 `FileExistsError`가 나고 보고서가 없다.
- Job 모드에서 zip이 한도를 넘으면 보고서에 `run aborted: <사유>`와 플래그 `aborted`가 남고 exit 3이다.
- git이 막히면(백신 잠금, 전역 훅) `GitError`가 나고 run guard가 `internal error`로 중단을 기록한다.

### 2.3 엔진 고르기와 run guard

언제 도는지: 실행마다 한 번. Job 모드의 자식은 `Orchestrator.run`으로 들어가고, 엔진은 설정 `loop.engine`(기본 `graph`)이
고른다. in-process는 `stream_graph`가 `_check`와 `_guard`로 같은 run guard를 직접 연다. `inline`은 LangGraph 없이 같은
`step_*` 메서드를 같은 순서로 부른다. 두 엔진의 보고서, 저널, 종료 코드는 같다(그래프 엔진은 `graph_node` 저널 줄을 더
쓴다).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.run` | `sbmig/loop/orchestrator.py` | Job 모드의 자식이 부른다(in-process는 LangGraph를 불러올 수 없을 때만). 실행 방식과 처리 방법을 검사한 뒤 run guard 안에서 엔진을 고른다. 보고서(`RunReport`)를 반환한다. |
| 1.1 | `check_flow` | `sbmig/loop/orchestrator.py` | 실행 방식과 `stop_after`의 조합을 다시 검사한다. |
| 1.2 | `Orchestrator.check_framework_mode` | `sbmig/loop/orchestrator.py` | 처리 방법을 검사한다. 비어 있으면 설정 `framework.mode`를 쓴다. |
| 2 | `_check` | `sbmig/graph/engine.py` | in-process: `stream_graph`가 실행 방식을 검사한다. 이미 `Orchestrator.run` 안이면 그 실행의 방식을 쓴다. |
| 3 | `_guard` | `sbmig/graph/engine.py` | in-process: run guard가 아직 열려 있지 않으면 `_run_guard`를 연다. 처리 방법은 고른 경우에만 넘긴다. |
| 4 | `Orchestrator._run_guard` | `sbmig/loop/orchestrator.py` | 새 `RunReport`를 만들고 실행별 상태를 비운다. 무슨 일이 있어도 `_finalize`를 부른다. 3절에서 보는 처리 방법의 대체 규칙도 여기 있다. |
| 4.1 | `begin_run` | `sbmig/build/target_boot.py` | 이 실행의 목표 Spring Boot 답을 한 번만 정하도록 실행 범위를 연다. 끝에서 `end_run`이 닫는다. |
| 4.2 | `Workspace.journal` | `sbmig/core/workspace.py` | `full`이면 `framework_mode` 줄(`framework_mode`, `chosen`, 대체했으면 `fallback`)을, `remediation`이면 `flow` 줄을 쓴다. |
| 4.3 | `Orchestrator._web_project_name` | `sbmig/loop/orchestrator.py` | `remediation` 실행은 분석 단계가 없어서, 웹에서 입력한 프로젝트명을 보고서 제목으로 쓴다(`display_project`). |
| 5 | `Orchestrator.refused_at_intake` | `sbmig/loop/orchestrator.py` | 작업 공간이 접수에서 거절되었으면 그 사유로 `_abort`하고 아무 단계도 돌리지 않는다. |
| 6 | `run_graph` | `sbmig/graph/engine.py` | Job 모드, `loop.engine: graph`일 때 그래프를 만들어 `invoke`한다. run guard가 이미 열려 있으면 다시 열지 않는다. |
| 7 | `Orchestrator._run` | `sbmig/loop/orchestrator.py` | `loop.engine: inline`, 실행 방식 `full`: `step_intake`, `step_analyze`, `step_plan`, 단계 묶음마다 `step_phase`, `late_stop`, `step_finish`를 차례로 부른다. 묶음 사이마다 `stop.request`를 본다(`_stop_file_abort`). |
| 7.1 | `Orchestrator._note_inline_remediation` | `sbmig/loop/orchestrator.py` | inline 엔진은 이관 뒤 조치를 이어 가지 않는다. 그래프였다면 이어 갔을 실행에만 `remediation_skipped`(`inline_engine`)를 남긴다. |
| 8 | `Orchestrator._run_remediation_flow` | `sbmig/loop/orchestrator.py` | `loop.engine: inline`, 실행 방식 `remediation`: `step_intake` 뒤 `step_remediation`만 부른다. |
| 9 | `Orchestrator._abort` | `sbmig/loop/orchestrator.py` | 중단을 기록한다. 플래그 `aborted`, 후속 조치 `run aborted: <사유>`, ERROR 로그 `run aborted: …`, 저널 `abort`를 남긴다. |
| 10 | `Orchestrator._final_build_after_abort` | `sbmig/loop/orchestrator.py` | 계획을 세운 뒤 내부 오류나 빠진 패키지로 중단된 실행도 결과가 없는 최종 `mvn clean package`를 한 번 돌린다(빌드 게이트). `loop.always_final_verify`가 켜져 있을 때만 돈다. 수정 루프는 돌리지 않는다. |
| 11 | `Orchestrator._finalize` | `sbmig/loop/orchestrator.py` | 보고서, 오류 목록, KB, `changes.patch`, `result.zip`, 코드 변경 기록을 쓴다. 성공 판단(`build_succeeded`)도 여기서 한다. 내용은 [02-migration.md](02-migration.md)의 마무리 절이 다룬다. |
| 11.1 | `Orchestrator._finalize_remediation` | `sbmig/loop/orchestrator.py` | 실행 방식 `remediation`의 마무리다. 조치 상태가 `SUCCEEDED`이고 중단이 아니면 성공이다. 짧은 보고서만 쓰고 오류 목록, KB, patch, `result.zip`은 만들지 않는다. |
| 12 | `Orchestrator._run_hook` | `sbmig/loop/orchestrator.py` | 보고서를 쓴 뒤 `build.teardown_command`를 한 번 실행한다. 시작할 때의 `build.setup_command`는 `step_intake`가 같은 함수로 부른다. |

읽는 것 / 쓰는 것: 저널 `flow`, `framework_mode`, `abort`, `build_hook`, `report`; 실행 폴더의 보고서 파일들(5절 표).

멈추거나 실패하는 경우:
- 단계 안에서 `_RunAborted`가 나면 조용히 끝나고, `MissingComponentError`나 다른 예외는 `missing component: …` /
  `internal error: <클래스>: <메시지>`로 중단을 기록한 뒤 최종 빌드를 한 번 시도한다. 어느 경우든 보고서는 남는다.
- 같은 오케스트레이터로 run guard를 두 번 열면 `RuntimeError`다.

### 2.4 그래프 엔진이 단계를 끌고 가는 방식

언제 도는지: Job 모드의 자식은 `run_graph`, in-process는 `stream_graph`로 들어온다. 노드마다 오케스트레이터의 `step_*` 하나를
부른다. 노드는 오류를 처리하지 않고 run guard로 넘긴다. 중지 요청은 노드 사이에서만 적용된다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `build_graph` | `sbmig/graph/engine.py` | 실행 방식 `full`이면 intake, analyze, plan, phase, finalize, remediation 노드를 만든다. `remediation`이면 `_build_remediation_graph`로 넘긴다. 무거운 객체(보고서, 단계 묶음, 수정 루프)는 오케스트레이터와 노드가 함께 보는 holder에 두고 그래프 상태에는 작은 JSON만 둔다. |
| 1.1 | `_staged` | `sbmig/graph/engine.py` | 노드 함수를 로그 단계(`intake`, `analyze`, `plan`, 단계 묶음 이름, `report`) 안에서 실행한다. 노드가 어떻게 끝나든 `graph_node_end` 저널 줄을 남긴다. 다만 조치가 꺼진 `full` 실행의 remediation 노드는 쓰지 않는다. Job 모드 화면이 이 줄로 진행을 그린다. |
| 1.2 | `_user_stop_fn` | `sbmig/graph/engine.py` | 노드 시작 전에 `stop.request`를 확인하는 함수를 만든다. 파일이 있으면 `stop_request` 저널 줄을 쓰고 `_abort`(사유 `STOP_REQUEST_REASON`)한 뒤 finalize로 건너뛴다. |
| 2 | `build_graph` | `sbmig/graph/engine.py` | intake 노드: `Orchestrator.step_intake`를 부른다. 실패하거나 `stop_after`가 intake면 finalize로 간다(`after_step`). |
| 3 | `build_graph` | `sbmig/graph/engine.py` | analyze 노드: `Orchestrator.step_analyze`를 부른다. 같은 규칙으로 finalize로 갈 수 있다. |
| 4 | `build_graph` | `sbmig/graph/engine.py` | plan 노드: `Orchestrator.step_plan`이 반환한 단계 묶음을 holder에 담는다. 묶음이 없거나 plan에서 멈추면 finalize로 간다(`after_plan`). |
| 5 | `build_graph` | `sbmig/graph/engine.py` | phase 노드: 묶음 하나를 꺼내 `Orchestrator.step_phase`를 부른다. 묶음이 남아 있으면 자기 자신으로 돌아온다(`after_phase`). MSA는 서비스마다 묶음이 반복되어 `RECURSION_LIMIT`을 1000으로 둔다. |
| 6 | `build_graph` | `sbmig/graph/engine.py` | finalize 노드: 마지막 묶음 중에 들어온 중지 요청을 `Orchestrator.late_stop`으로 처리한 뒤, plan까지 왔고 사용자 중지가 없으면 `Orchestrator.step_finish`를 부른다. 보고서 파일은 이 뒤 run guard의 `_finalize`가 쓴다. |
| 7 | `build_graph` | `sbmig/graph/engine.py` | remediation 노드: `_chain_remediation`을 부른다(4절). 예외가 나도 이관 결과를 바꾸지 않는다. 조치가 켜져 있는데 시작하지 않았으면 `not_started`를 돌려준다. |
| 8 | `_build_remediation_graph` | `sbmig/graph/engine.py` | 실행 방식 `remediation`의 그래프다. intake(`step_intake`, 프로젝트를 바꾸지 않음), remediation(`Orchestrator.step_remediation`), finalize(상태 표시만) 순서다. |
| 9 | `Orchestrator.late_stop` | `sbmig/loop/orchestrator.py` | finalize 직전의 `stop.request`를 처리한다. 결과가 없는 최종 빌드가 남았거나 수정 루프가 요청으로 멈췄으면 중단(`aborted`)이고, 최종 빌드가 모두 끝났으면 요청을 무시한다(`ignored`). |
| 10 | `stream_graph` | `sbmig/graph/engine.py` | in-process 경로다. `graph.stream(stream_mode="updates")`로 노드마다 (노드 이름, 상태 갱신)을 내보낸다. 조치가 꺼진 `full` 실행의 remediation 노드는 내보내지 않는다. 반복이 일찍 닫혀도 guard가 보고서를 마감한다. |

읽는 것 / 쓰는 것: 저널 `graph_node`(노드 시작), `graph_node_end`(노드 끝: `phase`, `phases`, `aborted`, `stopped`,
`not_started`), `stop_request`. 그래프 상태(`MigrationState`)의 `aborted`, `stopped`, `phases`, `summary`, `remediation`.

멈추거나 실패하는 경우:
- 노드 안의 예외는 run guard로 그대로 간다. 노드 끝 줄에는 `aborted`에 예외 문장이 앞 300자까지 남는다.
- `stop.request`로 멈춘 실행은 최종 빌드를 하지 않고 플래그 `aborted`, exit 3으로 끝난다.

### 2.5 결과 줄과 종료 코드

언제 도는지: 보고서가 마감된 뒤 한 번. 웹은 실행의 종료 코드와 `SBMIG-RESULT` 줄을 이렇게 받는다.
- Job 모드: 자식 `run`이 종료 코드를 정하고 결과 줄을 파드 로그와 `sbmig.log`에 쓴 뒤 그 코드로 끝난다. Worker가 결과 줄을
  파드 로그에 다시 내고(`last_result_line`) 자식의 종료 코드를 `job-status.json`에 쓴다. Main이 그 파일을 받아 실행의 종료
  코드와 `control/state.json`의 종료 상태를 정한다(1.4, 1.5).
- in-process: 작업 스레드 `RunManager._worker`가 `run_exit_code`로 종료 코드를 정하고 결과 줄을 `sbmig.log`에 쓴다(1.3).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `final_redaction` | `sbmig/cli.py` | Job 모드의 자식이 실행 폴더의 파일을 마지막으로 한 번 더 마스킹한다. 자식은 언제나 출력 마스킹을 켠 채로 돈다(2.1). |
| 2 | `console_summary` | `sbmig/report/writer.py` | 자식이 짧은 요약을 출력한다. Worker가 그 출력을 마스킹해서 파드 로그로 보낸다. |
| 3 | `run_exit_code` | `sbmig/cli.py` | 보고서를 종료 코드로 바꾼다. Job 모드의 자식과 in-process 작업 스레드가 함께 쓴다. 내부에서 `report_exit_code`를 부른다. |
| 3.1 | `report_exit_code` | `sbmig/report/result_line.py` | 플래그 `aborted`(`aborted:` 포함)나 `mvn-not-found`면 3, `report.success`가 참이고 차단이 없으면 0, 그 밖은 2다. |
| 4 | `report_result_line` | `sbmig/report/result_line.py` | `SBMIG-RESULT run=… exit=… build=ok|FAIL unresolved=… blocked=… [open= resolved=] llm=… attn=… [review=] [major=] [scope=] [flow=] [remediation=]` 한 줄을 만든다. 운영자가 옮겨 적거나 grep하는 줄이다. |
| 4.1 | `report_build_ok` | `sbmig/report/result_line.py` | `build=` 값을 정한다. 최종 빌드가 실제로 어땠는지를 말하며, 성공 판단과는 따로다. |
| 5 | `result_line` | `sbmig/report/result_line.py` | Job 모드의 자식이 예상하지 못한 예외로 죽으면 `exit=1 build=FAIL attn=crash` 줄을 출력하고 예외를 다시 던진다. 자식은 1로 끝나고 그 값이 `job-status.json`에 들어간다. |

읽는 것 / 쓰는 것: `sbmig.log`와 파드 로그의 `SBMIG-RESULT` 줄, `job-status.json`(Job 모드), `web-status.json`(in-process).

멈추거나 실패하는 경우: 실행의 종료 코드는 0(최종 `mvn clean package`가 통과하고 차단 없음), 2(끝났지만 차단이나 미해결
오류), 3(중단: Maven 없음, Maven 프로젝트 아님, 설정한 부모 pom을 못 찾음, 거절, 사용자 중지, 내부 오류)이다. 화면은
`status`의 `exit_code`로 이 값을 본다. 실행 방식 `remediation`은 조치가 `SUCCEEDED`면 0, 다른 저장 상태면 2, 시작하지
못했으면(`remediation:not-ready`) 3이다. Job 모드의 자식이 예상하지 못한 예외로 죽으면 실행의 종료 코드는 1이다(위 표의 5).

## 3. 실행 방식과 처리 방법이 오케스트레이터까지 가는 길

실행 방식(flow)은 `full`(이관, 켜져 있으면 이어서 조치)과 `remediation`(이관 없이 올린 그대로 조치) 둘이다.
처리 방법(framework mode)은 사내 프레임워크 프로젝트에만 의미가 있고 `reduced`, `convert`, `upgrade` 셋이다.

경로는 다음과 같다.
- 화면: 업로드 카드의 「전체 진행」 / 「취약점 해결」이 `flow`가 된다. 사내 프레임워크 프로젝트인지 묻는 질문은 「전체 진행」이고 서버
  설정에 사내 프레임워크가 있으며(`RunManager.framework_info`의 `configured`) 업그레이드나 전환을 쓸 수 있을 때만 보인다. 「예」를
  고르면 처리 방법 선택지가 보이고, 고른 값(처음에는 서버 기본값이 골라져 있다)이 `framework_mode`로 간다. 「아니요」나
  무응답이면 `framework_mode`를 보내지 않는다. 그때도 프레임워크 프로젝트로 확인되면 엔진이 서버 기본값으로 처리한다.
  둘 다 `POST /api/runs`의 쿼리 값이다.
- 웹 in-process: `RunManager.start_file`이 값을 검사해 `Run`에 두고 저널 `web_run`에 쓴다. `_run_thread_body`가
  `stream_graph(flow=…, framework_mode=…)`로 넘긴다. 기본값이면 넘기지 않는다.
- Job 모드: `request.json`의 `flow`, `framework_mode`에 고정되고 Job 환경 변수 `SBMIG_FLOW`, `SBMIG_FRAMEWORK_MODE`로도 간다.
  Worker는 자식 명령을 `request.json`의 값으로 만들고(`build_command`), 환경 변수는 비교에만 쓴다.

언제 도는지: 실행마다 한 번, run guard가 열릴 때 값이 확정된다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `check_flow` | `sbmig/web/runs.py` | 웹 쪽 실행 방식 검사다. 비었으면 `full`이다. |
| 2 | `check_framework_mode` | `sbmig/web/runs.py` | 웹 쪽 처리 방법 검사다. 비었으면 빈 문자열(고르지 않음)이고, `remediation` 실행이면 값을 버린다. 모르는 값은 실행 방식과 상관없이 거절한다. |
| 3 | `accepted_modes` | `sbmig/web/runs.py` | 거절 문장에 넣을 값 목록이다. `upgrade`는 이 서버가 쓸 수 있을 때만 넣는다. |
| 4 | `convert_available` | `sbmig/web/runs.py` | `convert.available()`이 참이고 프레임워크 이름을 알 수 있으면 전환을 받는다. |
| 5 | `upgrade_available` | `sbmig/web/runs.py` | `upgrade.available()`이 참이고 프레임워크 이름을 알 수 있으면 업그레이드를 받는다. |
| 6 | `effective_default_mode` | `sbmig/web/runs.py` | 고르지 않은 업로드에 실제로 쓰일 값을 계산한다. 서버 기본값을 쓸 수 없으면 `reduced`다. 화면 안내(`RunManager.framework_info`)가 이 값을 쓴다. |
| 7 | `record_value_problems` | `sbmig/web/worker.py` | 빌드 파드에서 `request.json`의 두 값이 아는 값인지 다시 본다. |
| 8 | `build_command` | `sbmig/web/worker.py` | `flow`가 `remediation`이면 `--flow remediation`만, `full`이고 처리 방법을 골랐으면 `--framework-mode`만 붙인다. |
| 9 | `Orchestrator._run_guard` | `sbmig/loop/orchestrator.py` | 값을 확정한다. 처리 방법을 고르지 않았으면 설정 `framework.mode`(기본값 `upgrade`)를 쓰되, 그 기본값이 `convert`인데 전환을 쓸 수 없거나 `upgrade`인데 업그레이드를 쓸 수 없으면 `reduced`로 돈다(저널 `framework_mode`의 `fallback`). 직접 고른 값은 그대로 둔다. `remediation` 실행의 처리 방법은 빈 문자열이다. |
| 10 | `Orchestrator.convert_available` | `sbmig/loop/orchestrator.py` | 엔진 쪽의 전환 가능 여부다. |
| 11 | `Orchestrator.upgrade_available` | `sbmig/loop/orchestrator.py` | 엔진 쪽의 업그레이드 가능 여부다. |
| 12 | `build_graph` | `sbmig/graph/engine.py` | 실행 방식이 그래프 모양을 고른다. `full`은 6노드 그래프, `remediation`은 3노드 그래프다. |
| 13 | `Orchestrator._step_intake` | `sbmig/loop/orchestrator.py` | `remediation`이면 `edits=False`로 접수한다. git 스냅샷, 프로젝트 수정, Maven 호출 없이 설정 경고, 사전 점검, 빌드 도구 확인만 한다. |
| 14 | `Orchestrator._intake_convert` | `sbmig/loop/orchestrator.py` | `full`이고 처리 방법이 `convert`일 때만 전환을 준비한다. |
| 15 | `Orchestrator._intake_upgrade` | `sbmig/loop/orchestrator.py` | `full`이고 처리 방법이 `upgrade`일 때만 프레임워크 업그레이드를 준비한다. |

각 값이 고르는 것:
- `full`: 이관 전체. 끝나고 조건이 맞으면 같은 프로세스에서 조치를 이어 간다(4절). 결과 줄에 `flow=`가 붙지 않는다.
- `remediation`: 접수(수정 없음), 조치(`chain.run_only`), 짧은 보고서. LLM과 KB를 부르지 않는다. 결과 줄에 `flow=remediation
  remediation=<상태>`가 붙는다.
- `reduced`: 사내 프레임워크를 그대로 두고 JDK 21과 jakarta만 올린다(계획의 범위 `jdk-jakarta`).
- `convert`: 생성한 Spring Boot 프로젝트로 전환한 뒤 이관한다.
- `upgrade`: 사내 프레임워크를 Spring Boot 라인으로 올려 그 자리에서 Boot 프로젝트로 바꾼다.
- 세 처리 방법의 단계 내용은 [03-migration-framework.md](03-migration-framework.md)가 다룬다. 프레임워크 프로젝트가 아니면
  처리 방법은 보고서에 남을 뿐 흐름을 바꾸지 않는다.

읽는 것 / 쓰는 것: 저널 `web_run`의 `flow` / `framework_mode`, 실행 시작의 `flow` 또는 `framework_mode` 줄,
`control/request.json`, `report.json`의 `flow`와 `framework_mode`.

멈추거나 실패하는 경우: 화면에서 고른 `convert` / `upgrade`를 서버가 받지 못하면 400과 한국어 문장(`message_ko`)으로
업로드 전에 거절한다. 빌드 파드에서 모르는 값이면 Worker가 exit 3으로 거절한다.

## 4. 이관 뒤 조치로 넘어가기, 단독 조치의 입구

조치 그래프의 노드(접수, 인벤토리, IVAS 업로드와 조회, 계획, 적용, 빌드, 수정 루프, 전달, 보고서)는
[04-remediation.md](04-remediation.md)가 다룬다. 여기서는 어디서 들어가는지만 본다.

### 4.1 같은 파드에서 이어지는 조치

언제 도는지: 그래프 엔진의 `full` 실행에서 finalize 노드 다음 remediation 노드가 돈다. 다음 조건이 모두 맞을 때만 조치를
시작한다: 설정 `remediation.after_migration`이 켜짐(코드 기본값은 꺼짐. 저장소의 배포 매니페스트(`deploy/k8s/20-configmap.yaml`)는
`SBMIG_REMEDIATION__AFTER_MIGRATION: "true"`로 켠다), 업로드에 `stop_after` 없음, plan까지 진행, 사용자 중지와 중단 없음,
이관 성공. 이관이 실패했어도 `remediation.after_failed_build: framework`(기본)이고 계획 범위가 `jdk-jakarta`인 사내 프레임워크
실행이 최종 빌드나 OpenRewrite 변환(`rewrite-failed`)에 실패했으면 이어 간다. inline 엔진은 이어 가지 않는다(2.3).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `build_graph` | `sbmig/graph/engine.py` | remediation 노드가 `_chain_remediation`을 부른다. 예외는 로그만 남기고 이관 결과를 바꾸지 않는다. |
| 2 | `_chain_remediation` | `sbmig/graph/engine.py` | 위 조건을 본다. `stop.request`가 있으면 시작하지 않고 `remediation_skipped`(`stop_requested`)만 쓴다. 조치의 요약을 `report.remediation`에 둔다. |
| 2.1 | `remediation_enabled` | `sbmig/graph/engine.py` | `remediation.after_migration` 값을 읽는다. |
| 2.2 | `Orchestrator.build_succeeded` | `sbmig/loop/orchestrator.py` | 이관이 성공했는지 본다. |
| 2.3 | `Orchestrator.remediation_after_failed_build` | `sbmig/loop/orchestrator.py` | 이관이 실패했어도 이어 갈지 본다. `remediation.after_failed_build`가 `framework`이고 계획 범위가 `jdk-jakarta`인 사내 프레임워크 실행에서, 최종 빌드가 실패했거나 OpenRewrite 변환이 실패했으면(`rewrite-failed`, `conversion_failed`) 참이다. 처리 방법 `convert`와는 상관없다. |
| 2.4 | `migration_build_targets` | `sbmig/graph/engine.py` | 이관의 최종 빌드가 빌드한 폴더 목록을 넘긴다. 조치도 같은 대상을 빌드한다. |
| 3 | `run_after_migration` | `sbmig/remediations/chain.py` | 조치를 한 번 실행하고 마지막 상태를 반환한다. 예외를 던지지 않는다. 기능이 꺼졌거나 준비가 안 됐으면(IVAS 환경 변수 등) `remediation_skipped`와 WARNING을 남기고 None이다. 상태가 이미 있으면 새로 시작하지 않는다. |
| 3.1 | `readiness` | `sbmig/remediations/chain.py` | 조치에 필요한 설정과 Maven 준비가 되어 있는지 보고 빠진 이름 목록을 반환한다. 값은 담지 않는다. |
| 3.2 | `source_zip` | `sbmig/remediations/chain.py` | 이관한 프로젝트 폴더를 조치의 입력 zip으로 묶는다. 빌드 산출물과 접수에서 뺀 폴더는 넣지 않는다. |
| 3.3 | `run_remediation` | `sbmig/remediations/graph.py` | 조치 그래프를 돌린다(04의 범위). |
| 4 | `summary` | `sbmig/remediations/chain.py` | 이관 보고서에 넣을 짧은 요약(상태, 사유, 개수, 결과 파일 경로)을 만든다. |

읽는 것 / 쓰는 것: `<run dir>/remediation/`(조치의 상태, 보고서, 결과), 저널 `graph_node`(remediation), `remediation_start`,
`remediation_skipped`, `remediation_exists`. 이관의 `report.md`에 조치 절이 들어가고 결과 줄에 `remediation=<상태>`가 붙는다.
이 노드는 run guard의 `_finalize`보다 먼저 돌아서 보고서가 요약을 담는다.

멈추거나 실패하는 경우: 조치의 결과와 예외는 이관의 성공 판단과 종료 코드를 바꾸지 않는다. 조치가 켜져 있는데 시작하지
않으면 화면은 그 단계를 「하지 않음」으로 그린다(`not_started`).

### 4.2 실행 방식 `remediation`의 조치

언제 도는지: 화면의 「취약점 해결」(`flow=remediation`)로 올린 실행. 이관 없이 올린 zip의 바이트를 그대로 조치에 넣는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.step_remediation` | `sbmig/loop/orchestrator.py` | `chain.run_only`를 부르고 요약을 `report.remediation`에 둔다. 상태가 `SUCCEEDED`면 성공이다. 준비가 안 됐으면 플래그 `remediation:not-ready`와 빠진 이름으로 중단한다(exit 3). |
| 1.1 | `Orchestrator._remediation_source` | `sbmig/loop/orchestrator.py` | 조치에 넘길 원본을 고른다. 오케스트레이터에 넘긴 zip(Job 모드)이 있으면 그것을, 없으면 저널 `intake` 줄의 경로(in-process)를, 그것도 아니면 프로젝트 폴더를 쓴다. |
| 1.2 | `Orchestrator._remediation_scope` | `sbmig/loop/orchestrator.py` | 루트 pom이 없는 트리면 이관이 만들 루트 pom 계획대로 빌드할 폴더와 뺄 pom을 정한다. 루트 pom이 있으면 둘 다 빈 목록이다. |
| 1.3 | `Orchestrator._remediation_stop` | `sbmig/loop/orchestrator.py` | 조치 중에 `stop.request`가 있으면 멈추라고 답한다. |
| 2 | `run_only` | `sbmig/remediations/chain.py` | 조치만 한 번 실행한다. 준비가 안 됐을 때만 `RemediationNotReady`를 던지고, 나머지 실패는 FAILED 상태로 저장한다. |

읽는 것 / 쓰는 것: `<run dir>/remediation/`, 짧은 `report.md` / `report.json`. 오류 목록, KB, patch, `result.zip`(이관의 것)은
만들지 않는다.

멈추거나 실패하는 경우: 실행의 종료 코드는 0(SUCCEEDED), 2(다른 저장 상태), 3(시작하지 못함, 접수 거절, 사용자 중지)이다.

### 4.3 `/api/remediations`와 조치 재개

언제 도는지: 화면의 조치 화면이 조치 목록, 상태, 재개, 중지를 부를 때. 단독 업로드(`POST /api/remediations`)는
in-process 모드에서만 받는다. Job 모드에서는 이관에 이어 한 조치만 재개할 수 있고, 재개는 새 빌드 파드에서 돈다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `create_router` | `sbmig/remediations/api.py` | `/api/remediations` 라우터를 만든다. 업로드, 목록, 준비 상태(`/readiness`), 상태, 결과, 재개, 중지, 파일, 삭제 라우트가 있다. Job 모드의 업로드는 본문을 받기 전에 `NotAvailable`로 거절한다. |
| 2 | `RemediationManager.submit` | `sbmig/remediations/service.py` | 단독 업로드를 접수한다. 준비 확인, zip 검사(`accept_zip`), 첫 상태 저장 뒤 대기열에 넣는다. 등록자 기록이 켜졌으면 `rem:` 접두사 키로 등록자를 적는다. |
| 3 | `RemediationManager._execute` | `sbmig/remediations/service.py` | 대기열에서 하나씩 꺼내 작업 폴더를 점유하고 `run_remediation`을 돌린다. 서버 종료로 멈춘 작업은 `INTERRUPTED`로 기록한다. |
| 4 | `RemediationManager.resume` | `sbmig/remediations/service.py` | 사람이 요청한 재개를 받는다. IVAS 확인 대기 상태면 `confirm`(`reupload` 또는 `receipt`)이 필요하다. in-process에서 이어 한 조치는 작업 스레드가 `chain.resume`으로 잇고(`_execute_chained`), Job 모드에서는 `_dispatch_chained`로 넘긴다. |
| 4.1 | `RemediationManager._dispatch_chained` | `sbmig/remediations/service.py` | 확인 응답을 `state.json`에 저장하고 `RunManager.resume_remediation`을 부른다. 거절되면 `state.json`을 되돌리고 `resume_refused`를 남긴다. |
| 5 | `RunManager.resume_remediation` | `sbmig/web/runs.py` | 이관이 `finished`인 Job 모드 실행만 받는다. 남은 `stop.request`와 이전 재개 결과를 지우고, `control/remediation-resume.json`에 `queued`를 쓴 뒤 업로드와 같은 대기 줄에 세운다. Job 이름은 `<이관 Job>-rem<시도 번호>`다(`resume_job_name`). |
| 6 | `main` | `sbmig/web/worker.py` | 할 일이 `remediation-resume`이면 `remediation-resume.json`과 `remediation/state.json`을 확인하고, 설정 해시와 버전을 재개 Job을 만든 Main의 값과 비교한다(zip 해시는 보지 않는다). |
| 6.1 | `build_resume_command` | `sbmig/web/worker.py` | 자식 `python -m sbmig.cli remediation-resume --run-dir <run dir> --config … --config worker-paths.yml`을 만든다. |
| 7 | `remediation_resume` | `sbmig/cli.py` | 재개 Job의 자식이다. 실행 폴더의 `sbmig.log`와 `journal.jsonl`에 덧붙이며 `chain.resume`을 부른다. 끝에 `SBMIG-REMEDIATION run=… status=… reason=…` 줄을 파드 로그에 낸다. 조치가 어떤 상태로든 끝나면 0, 이어 갈 수 없으면 3으로 끝난다. 이관의 보고서와 결과 줄은 건드리지 않는다. |
| 8 | `resume` | `sbmig/remediations/chain.py` | 저장된 상태의 `next_node`부터 조치 그래프를 다시 돌린다. 재개할 수 없거나 다른 프로세스가 점유 중이면 `StateConflict`다. |
| 9 | `RunManager.stop_remediation` | `sbmig/web/runs.py` | 재개 시도를 멈춘다. 대기 중이면 줄에서 빼고, Job이 있으면 `stop.request`를 쓴다. 실행 중인 재개 파드는 지우지 않고 다음 단계 경계에서 멈추게 한다. |

읽는 것 / 쓰는 것: `<out>/<rem id>/`(단독 조치), `<run dir>/remediation/`(이어 한 조치), `control/remediation-resume.json`,
`remediation-job-status.json`, 저널 `remediation_resume_queued`, `remediation_resume`, `resume`, `resume_refused`.

멈추거나 실패하는 경우: Job 모드의 단독 업로드와 단독 재개는 `NotAvailable`, 이관이 아직 끝나지 않았거나 재개가 이미 대기
중이면 `StateConflict`다. 재개 Worker의 결과는 `remediation-job-status.json`에만 쓰여 이관의 `job-status.json`과 섞이지 않는다.

## 5. 실행 폴더: 어느 코드가 어느 파일을 쓰는가

실행 폴더는 `<out>/<run id>/`다. 웹의 `<out>`은 서버 시작 값이고 이미지의 시작 명령은 `/data/out`(공유 볼륨)을 쓴다.
웹 실행 id는 `<프로젝트명>-YYYYmmdd-HHMMSS-<hex6>`이다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Workspace.from_input` | `sbmig/core/workspace.py` | `project/`: 올린 프로젝트의 복사본. 단계들이 이 폴더를 고친다. |
| 2 | `Workspace.git_init` | `sbmig/core/workspace.py` | `project/.git`, `project/.gitignore`: 브랜치 `sbmig/<run id>`와 첫 커밋 `sbmig: as-is snapshot`. 단계마다 `Workspace.commit`이 커밋을 더한다. |
| 3 | `Workspace.journal` | `sbmig/core/workspace.py` | `journal.jsonl`: 실행의 사건 기록(한 줄에 JSON 하나, `ts`와 `run_id` 포함). 웹 화면과 사후 분석이 읽는다. 출력 마스킹이 켜졌으면 값 단위로 마스킹해서 쓴다. 재개 Job의 자식 `remediation_resume`은 자기 `journal` 함수로 같은 형식(`ts`, `run_id`)의 줄을 직접 덧붙인다. |
| 4 | `_append_journal` | `sbmig/web/runs.py` | 같은 `journal.jsonl`에 웹 쪽 줄을 쓴다: `web_run`, `job_created`, `job_adopted`, `stop_request_sent`, `job_deleted` 등. |
| 5 | `_journal` | `sbmig/web/worker.py` | 같은 `journal.jsonl`에 Worker 줄을 쓴다: `worker_started`, `worker_slot`, `worker_env_differs`, `worker_refused`, `worker_finished`. |
| 6 | `attach_file_log` | `sbmig/cli.py` | `sbmig.log`: DEBUG 로그. Job 모드의 자식 `run`, in-process 작업 스레드(스레드 필터), 재개 Job의 자식 `remediation_resume`이 붙인다. |
| 7 | `Workspace.new_log_path` | `sbmig/core/workspace.py` | `logs/NNN-<label>.log`: Maven, OpenRewrite 같은 외부 실행마다 번호가 붙은 로그. 단계가 쓰는 다른 기록(`asis-artifacts.json`, `bundled-jars.json` 등)도 `logs/` 아래에 있다. |
| 8 | `Workspace.save_model` | `sbmig/core/workspace.py` | `profile.json`(분석 단계), `plan.json`(계획 단계). |
| 9 | `write_report` | `sbmig/report/writer.py` | `report.json`, `report.md`. `_finalize`(또는 `_finalize_remediation`)가 부른다. `report.md`의 언어는 `report.language`다. |
| 10 | `Orchestrator._finalize_errors` | `sbmig/loop/orchestrator.py` | `errors.jsonl`, `errors.md`: 이 실행의 오류 목록(시도, LLM 답, 적용한 diff). 같은 자리에서 KB에도 기록한다. |
| 11 | `Workspace.write_patch` | `sbmig/core/workspace.py` | `changes.patch`: 기준 커밋부터 지금까지의 전체 변경. `report.include_diff`가 켜져 있고 `.git`이 있을 때만. |
| 12 | `Workspace.zip_result` | `sbmig/core/workspace.py` | `result.zip`: 이관한 프로젝트(`.git`과 빌드 산출물 제외). `report.zip_result`가 켜져 있을 때만. |
| 13 | `write_code_diff` | `sbmig/report/codediff.py` | `codediff/`: 「코드 변경」 화면의 기록. `_finalize_code_diff`가 부른다. |
| 14 | `Workspace.set_outside_build` | `sbmig/core/workspace.py` | `outside-build.json`: 재구성이 합친 모듈 폴더에 그대로 둔, 이관한 빌드 밖의 파일 목록. |
| 15 | `Workspace._take_shield` | `sbmig/core/workspace.py` | `ignored-shield/`: 프로젝트의 무시 규칙에 걸린 파일의 복사본. 수정 시도가 그런 파일을 바꾸면 되돌릴 때 쓴다. |
| 16 | `run_after_migration` | `sbmig/remediations/chain.py` | `remediation/`: 이어 한 조치의 상태(`state.json`), 보고서, 결과. 실행 방식 `remediation`은 `run_only`가 같은 폴더를 쓴다. 내용은 04가 다룬다. |
| 17 | `RunManager.start_file` | `sbmig/web/runs.py` | in-process 업로드 zip: `<out>/_uploads/<run id>-<이름>`(실행 폴더 밖). 받는 중인 본문은 `_uploads/.incoming-<hex>.part`다. |
| 18 | `_write_web_status` | `sbmig/web/runs.py` | `web-status.json`: 웹 작업 스레드의 마지막 상태(종료 코드, 오류, 중지 요청, 마지막 노드, 성공). |
| 19 | `RunManager._start_job` | `sbmig/web/runs.py` | Job 모드: `source.zip`, `control/request.json`, 첫 `control/state.json`(`queued`). |
| 20 | `RunManager._transition` | `sbmig/web/runs.py` | `control/state.json`의 상태 변경(`creating`, `created`, `running`, 종료 상태). 원자적으로 다시 쓴다. |
| 21 | `RunManager.resume_remediation` | `sbmig/web/runs.py` | `control/remediation-resume.json`: 조치 재개 시도의 제어 상태. |
| 22 | `RunManager._watch_job` | `sbmig/web/runs.py` | `stop.request`: Job 모드의 중지 요청. `RunManager.stop_remediation`도 쓴다. 빌드 파드의 엔진이 `Workspace.stop_requested`로 읽는다. |
| 23 | `write_paths_yml` | `sbmig/web/worker.py` | `worker-paths.yml`: 자식 `run`이 마지막 `--config`로 읽는 설정(KB 위치, LLM 원문 기록 끄기). |
| 24 | `JobStatus.write` | `sbmig/web/contract.py` | `job-status.json`(이관), `remediation-job-status.json`(조치 재개): Worker의 결과. Worker의 `_run`, `_refuse`, `_finish_terminated`가 부른다. |
| 25 | `LocalJobClient.job_state` | `sbmig/web/localjob.py` | `local-job`에서 Worker가 결과 파일 없이 끝났으면 종료 코드만 담은 `job-status.json`을 대신 쓴다. `job-local.log`는 `LocalJobClient._pump`가 쓴다. |

멈추거나 실패하는 경우:
- 실행 폴더는 저절로 지워지지 않는다. 볼륨의 여유 공간이 `fleet.min_free_gb`보다 작아지면 업로드가 507로 거절된다(1.3).
- 출력 마스킹이 켜진 실행(빌드 파드의 자식은 언제나 켜져 있다)은 마지막 마스킹이 끝나기 전까지 웹이 `sbmig.log`와
  `journal.jsonl`만 내준다.
