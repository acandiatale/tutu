# sbmig 쿠버네티스 환경 변수 목록 (인프라팀 전달용)

작성 2026-11-05, 고침 2026-11-10(회사 설정을 이미지에 굽는다; Job 모드의 환경 변수 대조·Job 종료 확인·출력 정제). 기준 매니페스트: `deploy/k8s/20-configmap.yaml`(ConfigMap `sbmig-config` =
`settings.xml`, ConfigMap `sbmig-env` = 환경 변수), `deploy/k8s/30-secret.example.yaml`(Secret `sbmig-llm`, `sbmig-git`),
`deploy/k8s/40-deployment.yaml`(웹 UI 에이전트), `deploy/k8s/81-web-job.template.yaml`(웹 파드가 업로드마다 만드는 Job 의 틀),
`deploy/k8s/80-build-job.template.yaml`(git 으로 받는 요청별 빌드 Job). 자세한 운영 설명은 `deploy/README.md`.

## 1. 원칙

설정은 세 층으로 읽힌다. 뒤가 앞을 이긴다.

1. `config/default.yml` — 이미지 안. 모든 키의 기본값.
2. `artifacts.yml` — 이미지 안 `/app/config/artifacts.yml`. 이관팀이 PC 에서 시험한 파일을 이미지에 굽는다(README §1). 회사 사실(부모·필수·선택
   아티팩트, 레이아웃, Nexus 주소).
3. **환경 변수** — 매니페스트의 `env`(컨테이너 경로, §6) + ConfigMap `sbmig-env` + Secret. 가장 뒤에 적용된다.

환경 변수 `SBMIG_<섹션>__<키>` 는 어떤 설정 키든 덮어쓴다. 밑줄 두 개(`__`)가 한 단계 아래를 뜻하고, 값은 YAML 로 읽는다
(`"20"` → 숫자, `"true"` → 참, `'["-Xmx4g"]'` → 목록). 예: `SBMIG_LOOP__PHASES__VERIFY__MAX_ITERATIONS=50` = `loop.phases.verify.max_iterations: 50`.
`artifacts.yml` 안에서도 `${VAR}` / `${VAR:-기본값}` 으로 환경 변수를 참조할 수 있다. **비밀은 어느 파일에도 적지 않는다**: 이미지에 굽는
`artifacts.yml` 은 이미지를 받는 누구나 읽고, ConfigMap 도 평문이다. 토큰·비밀번호는 Secret 으로만 오고 `settings.xml` 은 `${env.…}` 로 참조만 한다.

나누는 기준: **구조적인 회사 사실은 `artifacts.yml`, 시험 운영 중 자주 손대는 숫자·스위치는 env, 토큰·비밀번호는 Secret.**

- `sbmig-env` 를 바꾼 뒤에는 **웹 파드를 재시작한다**(`kubectl -n agent rollout restart deploy/sbmig`). 웹 파드는 시작할 때 한 번 읽고 Job 파드는
  만들어질 때 읽는다 — Job 모드에서는 Worker 가 자기 환경을 그 Job 을 만든 웹 파드의 것과 대조해, 다르면 몇 초 만에 다른 키 이름을 적고
  멈춘다(기본; §2 `SBMIG_JOB_ENV_PIN`, README §3 "환경 변수 대조"). 81 틀은 이미지 안의 사본을 읽으므로 81 을 새로 받거나 고쳤으면
  이미지를 빌드 · push 한 뒤 재시작한다(웹 파드는 시작할 때 틀을 읽어 둔다; README §1 "무엇을 바꾸면 무엇을 하나").
- 대조하는 이름에는 설정 파일이 쓰는 `${이름}` 도 들어간다. 그래서 웹 이미지는 JDK 가 없어도 `JAVA_HOME`, `JAVA21_HOME`, `JAVA8_HOME` 을 빌드 이미지와
  같은 값으로 둔다. 한 파드에만 있는 이름은 모든 실행을 거절한다(`environment differs from the web pod's: set in the Job pod only: …`). 한 Dockerfile 에
  `ENV` 를 더하면 다른 Dockerfile 에도 같이 더한다.
- **값을 비워 두지 않는다.** `SBMIG_<섹션>__<키>: ""` 는 YAML null 로 읽혀 구운 yml 의 값을 "없음" 으로 덮는다(기본값으로 돌아가지 않고,
  키에 따라 실행이 시작부터 실패한다). 안 쓸 키는 값을 지우지 말고 줄째 주석으로 둔다.
- 키 이름이 틀리면(철자, 들여쓰기) 시작 로그에 `config: … is not a known key and is ignored` 로 뜬다. env 이름이 틀려도 같은 줄이
  `config: env override SBMIG_*__*: …` 로 뜬다. 이 줄이 없으면 이름은 모두 맞은 것이다.
- 웹 파드(40)와 80 의 Job 은 `envFrom: [configMapRef sbmig-env, secretRef sbmig-llm]` 순서로 읽는다. 같은 이름이 양쪽에 있으면 Secret 이 이기고,
  매니페스트의 `env` 에 직접 적힌 이름은 둘 다 이긴다.
- **웹 파드가 만드는 Job(81 틀)은 `envFrom` 을 쓰지 않는다**(Main 이 시작할 때 틀을 검증하고 거절한다). 변수마다 `configMapKeyRef` / `secretKeyRef` 한 줄이며,
  §3 의 LLM 값과 §5 의 키는 전부 틀에 들어 있다. `sbmig-env` 에 표에 없는 새 키를 더하면 81 틀에도 한 줄 더해야 Job 파드에 닿는다 — 설정 키
  (`SBMIG_<섹션>__<키>`, 설정 파일이 읽는 LLM 값)라면 그 줄 없이는 대조가 "웹 파드에만 있음" 으로 Job 을 멈춘다.

## 2. ConfigMap `sbmig-env` — 웹 파드 동작

| 변수 | 값 | 언제 바꾸나 |
|---|---|---|
| `SBMIG_WEB_CONFIGS` | `artifacts.yml` | 모든 업로드가 이 설정으로 돈다(= `sbmig serve --config`). 이미지 `/app/config/` 아래 파일 이름, 쉼표로 여러 개 |
| `SBMIG_WEB_OPEN` | `1` | 사내망 전용 페이지라 토큰 없이 연다. 토큰 보호를 켜려면 이 변수를 지우고 Secret 의 `SBMIG_WEB_TOKEN` 을 채운다. SSO(`SBMIG_SSO_BASE_URL` 아래)를 켜면 이 값과 토큰은 접근에 쓰이지 않는다 |
| `SBMIG_MAX_UPLOAD_MB` | `1024` | 업로드 zip 상한(MB). 기본 512, `0` = 없음 |
| `SBMIG_WEB_BRAND` | `sbmig` | 화면 왼쪽 위에 쓰는 제품 이름. 첫 글자는 이름 옆 네모 안에 소문자로 보인다. 줄을 지우거나 비우면 `sbmig` |
| `SBMIG_WEB_BRAND_SUB` | `Migration Agent` | 화면에서 제품 이름 아래의 작은 글자. 줄을 지우거나 비우면 `Migration Agent` |
| `SBMIG_SSO_BASE_URL` | `http://CHANGE_ME_SSO_HOST` (자리표시) | 회사 SSO 서버 기본 주소(http/https). 웹 파드가 세션을 확인할 때 이 뒤에 경로를 붙여 POST 한다. **`SBMIG_SSO_` 줄이 하나라도 값이 있으면 SSO 가 켜지고 SSO 로그인이 유일한 출입구가 된다**(화면·API 모두, 이 PC 도 예외 아님; `SBMIG_WEB_OPEN` / `SBMIG_WEB_TOKEN` 은 접근에 쓰이지 않는다). `CHANGE_ME` 가 남았거나 필수 값이 빠졌거나 http/https 가 아니면 웹 파드가 `SSO_CONFIG_INVALID` 로 뜨지 않는다. 끄려면 `SBMIG_SSO_` 줄을 모두 지우고 재시작. 웹 파드만 읽는다(81 틀 · 대조 대상 아님). 확인: `python -m sbmig.cli sso-probe` (README §2 "SSO 로그인") |
| `SBMIG_SSO_VALID_PATH` | `CHANGE_ME_SSO_VALID_PATH` (자리표시) | 세션 확인(validcheck) 경로. 기본 주소 뒤에 붙는다. 필수 |
| `SBMIG_SSO_LOGIN_PATH` | `CHANGE_ME_SSO_LOGIN_PATH` (자리표시) | 브라우저를 보낼 로그인 경로. 경로만 적는다: 기본 주소 뒤에 붙고, 그 뒤의 `?redir_url=<돌아올 주소>` 는 sbmig 가 붙인다. logincheck(`sso-probe --login`)도 이 경로다. `SBMIG_SSO_REDIRECT_URL` 을 적지 않으면 필수 |
| `SBMIG_SSO_REDIRECT_URL` | (없음) → 기본 주소 + `SBMIG_SSO_LOGIN_PATH` | 로그인 화면이 그 주소가 아닐 때만 적는 전체 주소. 뒤에 `?redir_url=<돌아올 주소>`(이미 `?` 가 있으면 `&`)가 붙는다 |
| `SBMIG_SSO_COOKIE` | `CHANGE_ME_SSO_COOKIE` (자리표시) | SSO 세션 쿠키 이름(회사 값, 코드에 기본값 없음). 필수 |
| `SBMIG_SSO_RETURN_URL` | `http://CHANGE_ME_HOST/valid` (자리표시) | 로그인 뒤 돌아올 이 화면의 `/valid` 주소(브라우저 주소창의 호스트). 줄을 지우면 요청의 Host 로 만든다(호스트에 이상한 문자가 있으면 400 안내). `https` 면 우리 쿠키 `sbmig_sso` 에 `Secure` 가 붙는다 |
| `SBMIG_SSO_TOKEN_FIELD` | `CHANGE_ME_SSO_TOKEN_FIELD` (자리표시) | 줄을 지우면 `SBMIG_SSO_COOKIE` 의 값을 이름으로 쓴다. SSO 가 로그인 뒤 `/valid` 로 돌려보내는 POST 폼(`application/x-www-form-urlencoded`)에서 세션 값을 싣는 필드 이름. 같은 이름의 쿼리 파라미터도 읽는다. 찾는 순서는 브라우저의 SSO 쿠키, 이 이름의 폼 필드(같은 이름이 여러 번이면 처음 값), 이 이름의 쿼리. `[A-Za-z0-9_.-]` 1~64 자가 아니면 웹 파드가 뜨지 않는다 |
| `SBMIG_SSO_REDIR_PARAM` | (없음) → `redir_url` | 로그인 주소에 돌아올 주소를 싣는 파라미터 이름 |
| `SBMIG_SSO_REJECT_WORD` | (없음) → `Unauthenticated` | validcheck 답의 첫 쉼표 항목이 이 단어면(대소문자 무시) 로그인하지 않은 세션이다 |
| `SBMIG_SSO_RECHECK_SECONDS` | (없음) → `60` | 통과한 세션을 다시 묻기까지의 초. 거절은 최대 10 초 기억한다 |
| `SBMIG_SSO_SELF_CHECK` | (없음) → 켬 | `0` = 처음 한 번 임의 세션 값으로 하는 대조 확인을 끈다(권하지 않는다: 그 확인이 무엇에든 200 을 주는 잘못된 경로를 잡는다) |
| `SBMIG_SSO_USER_FIELDS` | (없음) → 모든 항목 | 로그인이 확인된 세션마다 한 번 validcheck 답의 항목을 웹 파드 로그에 `sso user: …` 한 줄로 남긴다. 줄이 없으면 첫 항목 뒤의 모든 항목을 번호로 남긴다(`sso user: 1=…, 2=… (answer items: n)`, 32 개까지). `<번호>=<이름>` 을 쉼표로 나열하면(예 `1=user_id,2=dept_name`. 번호는 답의 쉼표 항목 순서이고 0 은 판정 항목이라 안 된다) 그 항목만 그 이름으로 남긴다(번호 1~99, 이름 `[A-Za-z0-9_.-]` 1~40 자, 같은 번호나 이름 두 번 안 됨, 32 개까지). `off` 면 줄을 남기지 않는다. 그 밖의 값이면 웹 파드가 `SSO_CONFIG_INVALID` 로 뜨지 않는다. 값은 로그인한 사람의 개인정보다: 이 줄을 원하지 않으면 `off` 로 둔다 |
| `SBMIG_SSO_CA_FILE` | (없음) | https SSO 서버의 사내 CA 묶음 파일. 없으면 `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`, `SSL_CERT_FILE` 순, 그것도 없으면 기본 CA. 적었는데 파일이 없으면 웹 파드가 뜨지 않는다 |
| `SBMIG_WEB_ALLOWED_ORIGINS` | (없음) | 다른 호스트의 화면에서 이 페이지의 API 를 써야 할 때만: `호스트` 또는 `호스트:포트` 를 쉼표로 나열. 업로드가 `cross-site request refused` (403) 로 막히는데 주소는 맞다면(앞단 프록시가 Host 를 바꾸는 경우) 브라우저 주소창의 호스트를 적는다. `*` 는 검사를 끈다. 호스트가 없는 값(`https://` 등)은 무시한다 |
| `HTTP_PROXY` / `HTTPS_PROXY` | `http://<프록시 호스트>:<포트>` | 클러스터에서 프록시로 나가야 할 때만(웹 파드와 Job 파드가 같이 읽는다) |
| `NO_PROXY` | `<게이트웨이 호스트>,<nexus 호스트>,localhost,127.0.0.1` | 프록시를 켰을 때 사내 주소를 빼는 목록 |
| `SBMIG_WEB_MODE` | `k8s-job` (매니페스트 값) / `in-process` (변수가 없을 때) / `local-job` | `k8s-job` = 업로드마다 Job 하나(공유 PVC). 켜진 채로 나가므로 권한(회사: kubeconfig Secret, 없는 클러스터: 45)이 웹 파드보다 먼저 있어야 하고, 이미지 안의 81 틀이 채워져 있어야 한다(README §3 "켜는 법"); 줄을 주석 처리하면 웹 파드가 직접 돌린다. 개발 PC 에서는 `k8s-job` 이 자동으로 `local-job`(파드 자리에 로컬 서브프로세스)으로 내려간다 |
| `SBMIG_K8S_NAMESPACE` | `agent` (매니페스트 값) | Job 을 만드는 namespace. 줄이 없으면 kubeconfig 방식은 그 context 의 namespace, 그것도 없으면 `default`(PVC `sbmig-data` 를 못 찾는다); 서비스 계정 방식은 파드의 namespace |
| `SBMIG_JOB_TEMPLATE` | (없음) → 이미지 안의 `/app/deploy/k8s/81-web-job.template.yaml` | Job 틀 파일. 매니페스트는 이 변수를 두지 않는다: 이미지를 빌드하는 체크아웃에서 81 을 채우고, 81 을 바꾸면 이미지를 빌드 · push 하고 웹 파드를 재시작한다. `CHANGE_ME` 가 남은 틀이면 웹 파드가 `MIGRATION_TEMPLATE_INVALID` 로 시작하지 않는다. 대안: 이미지 없이 틀을 바꿔야 하는 클러스터는 채운 틀을 ConfigMap `sbmig-job-template` 으로 `/templates` 에 마운트하고 이 변수를 `/templates/81-web-job.template.yaml` 로 둔다(40 의 주석 세 자리, README §3 "켜는 법" 4) |
| `SBMIG_WORKER_LLM_RECORDS` | (없음) / `"1"` (Job 틀의 env) | Worker 가 LLM 원문 기록을 허용할지. 기본은 끈다(원본 프롬프트 = 소스 코드가 공유 볼륨에 더 남지 않게). 진단 때만 틀의 두 줄을 같이 푼다: 이 스위치 + `SBMIG_LLM__RECORD_DIR: "/data/llm-records"`. 스위치 없이 폴더만 주면 Worker 가 그 변수를 넘기지 않는다 |
| `KUBECONFIG` | `/etc/kube/config` (Deployment 의 env, 매니페스트 값) | 회사 방식: 인프라팀이 준 kubeconfig Secret(`agent-kubeconfig`, 키 `config`)을 `/etc/kube` 에 마운트한다. 파일이 있으면 서비스 계정 토큰 대신 이것으로 쿠버네티스 API 를 부른다(token / 클라이언트 인증서 사용자; `exec` 는 거절). 개발 PC 에서 `k8s-job` 이 `local-job` 으로 내려가지 않게도 한다 |
| `SBMIG_JOB_MAX_PARALLEL` | `3` (매니페스트 값) / `1` (변수가 없을 때) | 동시에 도는 빌드 파드(Job) 수. 넘는 업로드는 올린 순서대로 `queued` 로 기다리고 화면에 대기 순번이 보인다. 자리(1 · 2 · 3)마다 Maven 로컬 저장소를 따로 쓴다(`/data/.m2` 안의 `repository`, `repository-slot2`, `repository-slot3`). 웹 파드가 시작할 때 읽는다(바꾸면 재시작). `in-process` 모드는 언제나 1. 1 이상의 정수가 아니면 경고를 찍고 1. 81 틀에는 줄이 필요 없다(README §3 "동시에 여러 건") |
| `SBMIG_JOB_SLOT` | (웹 파드가 Job 마다 넣는다) | 그 Job 의 자리 번호(1 부터). 손으로 넣지 않는다 — Worker 가 2 번 자리부터 `SBMIG_BUILD__LOCAL_REPO` 를 그 자리의 저장소로 바꿔 `sbmig run` 에 넘긴다(저널 `worker_slot`) |
| `SBMIG_FLOW` | (웹 파드가 Job 마다 넣는다) | 그 실행의 진행 방식 `full`(전체 진행) / `remediation`(취약점 해결). 손으로 넣지 않는다 — 화면에서 고른 값이 `request.json` 에 고정되고 Worker 가 대조한 뒤 `sbmig run --flow` 로 넘긴다. 81 틀에 줄이 필요 없다 |
| `SBMIG_FRAMEWORK_MODE` | (웹 파드가 Job 마다 넣는다, 화면에서 「프레임워크 프로젝트인가요?」에 예를 고르고 처리 방법을 고른 경우만. 없으면 `framework.mode`, 기본 `upgrade`) | 사내 프레임워크 프로젝트의 처리 방법 `reduced`(JDK 21, Jakarta만 적용) / `convert`(사내 규정으로 전환) / `upgrade`(프레임워크 업그레이드). 손으로 넣지 않는다 — 화면에서 고른 값이 `request.json` 에 고정되고 Worker 가 대조한 뒤 `sbmig run --framework-mode` 로 넘긴다. 81 틀에 줄이 필요 없다 |
| `SBMIG_SOURCE_ZIP` / `SBMIG_OUT` / `SBMIG_RUN_ID` / `SBMIG_CONFIG` / `SBMIG_JOB_ATTEMPT` / `SBMIG_WORKER_ACTION` / `SBMIG_STOP_AFTER` / `SBMIG_LLM_PROVIDER` | (웹 파드가 Job 마다 넣는다) | 그 실행의 업로드 파일 위치, 출력 폴더, 실행 ID, 설정 파일(`/app/config/<이름>`), 이 Job 이 맡은 시도 번호. `SBMIG_WORKER_ACTION` 은 이관이 아닌 일을 맡길 때만 들어간다(취약점 조치를 새 파드에서 이어 갈 때 `remediation-resume`). `SBMIG_STOP_AFTER` / `SBMIG_LLM_PROVIDER` 는 실행을 시작한 요청에 멈출 단계(`stop_after`)나 LLM 방식(`llm_provider`)이 들어 있었을 때만 들어간다. 81 틀의 주석에는 이름만 있고, 값은 웹 파드가 Job 을 만들면서 채워 넣는다. 손으로 넣지 않는다. 비밀이 아니다 |
| `SBMIG_JOB_POLL_S` | `2` | Job 상태 조회 간격(초) |
| `SBMIG_JOB_STOP_GRACE_S` | `2700` | 멈춤 요청(stop.request) 뒤 Job 을 지우기까지 기다리는 시간(초) — Maven 빌드 + OpenRewrite 한 번보다 길게. 파드가 아직 시작하지 않았으면(`ContainerCreating` 등) 기다리지 않고 바로 지운다 |
| `SBMIG_JOB_PENDING_NOTICE_S` | `300` | 빌드 파드가 이 초 동안 시작하지 못하면 웹 파드가 이유(컨테이너 대기 이유, 스케줄 실패, 파드 Events)를 찾아 화면의 파드 단계 아래에 알리고 로그 WARNING · 저널 `job_pod_pending` 에 남긴다. 정상 파드도 볼륨 마운트 · 이미지 받기에 3분 넘게 걸릴 수 있어 기본이 5분이다. `0` = 알리지 않는다. 알림만 하며 실행을 끝내거나 Job 을 지우지 않는다. 웹 파드만 읽는다(81 틀 · 대조 대상 아님, 바꾸면 재시작). 매니페스트에 없으면 기본값 |
| `SBMIG_JOB_EXIT_GRACE_S` | `120` | Worker 가 결과(`job-status.json`)를 쓴 뒤에도 파드가 남아 있으면 이 초 뒤에 그 Job(우리 라벨인 것만)을 지우고 사라질 때까지 기다린다. 그 자리는 Job 이 끝난 것을 확인한 뒤에 다음 업로드로 넘어간다 |
| `SBMIG_JOB_API_GRACE_S` | `300` | **알림만**(2026-11-10 부터): 쿠버네티스 API 가 이 초 동안 답하지 않으면 로그 ERROR 한 줄·저널 `job_api_unavailable`·화면 안내로 한 번 알리고 그 뒤 10분마다 로그에 다시 남긴다. 실행을 실패로 끝내지도, 자리를 넘기지도 않는다 — API 가 다시 답해(`job_api_back`) Job 이 끝난 것을 확인할 때까지 그 자리는 비지 않는다(자리가 다 찼으면 다음 업로드는 `queued`) |
| `SBMIG_JOB_ENV_PIN` | `refuse` (k8s-job 기본) / `warn` / `off` (local-job 기본) | Job 파드의 환경 변수(설정 파일의 `${…}` 변수, `SBMIG_<섹션>__<키>`)가 그 Job 을 만든 웹 파드와 다를 때: `refuse` = 그 Job 은 돌지 않고 다른 키 이름을 적고 끝난다, `warn` = 저널 `worker_env_differs` 에 적고 Job 파드의 값으로 돈다, `off` = 대조하지 않는다. 웹 파드가 시작할 때 읽는다(바꾸면 재시작). 81 틀에는 줄이 필요 없다 — Worker 는 웹 파드가 `control/state.json` 에 적은 정책을 따른다. `warn` 은 개발 PC 가 `KUBECONFIG` 로 클러스터에 Job 을 만들 때처럼 두 환경이 원래 다른 경우에만 |
| `SBMIG_JOB_STATUS_GRACE_S` | `90` | Job 이 끝난 뒤 Worker 의 `job-status.json` 이 보일 때까지 기다리는 초. NFS 의 속성 캐시(기본 최대 60초)보다 길어야 끝난 결과를 "검증 안 됨" 으로 잘못 적지 않는다 |
| `SBMIG_LOCAL_JOB_ECHO` | `1` | 개발 PC 의 `local-job` 에서 서브프로세스 출력을 서버 콘솔에도 `[job <run id>]` 로 흘릴지. `0` = 파일(job-local.log)에만 |
| `SBMIG_LOCAL_JOB_COLUMNS` | `160` | `local-job` 서브프로세스의 콘솔 줄 폭(파이프라 기본 80칸으로 접힌다). 자식은 항상 UTF-8 로 쓴다 |

## 3. ConfigMap `sbmig-env` — LLM 게이트웨이 (비밀이 아닌 것)

| 변수 | 값 | 뜻 |
|---|---|---|
| `LLM_GATEWAY` | `agent` | 사내 GPT 에이전트 게이트웨이 페이로드. 옛 모양의 게이트웨이면 변수를 지운다 |
| `LLM_BASE_URL` | `https://<게이트웨이 호스트>/api/serv/v1/agents/{asset_id}/chat/completions` | 호출 URL. `{asset_id}` 자리는 아래 값으로 채워진다 |
| `LLM_ASSET_ID` | `<에셋 id>` | 게이트웨이 에셋 |
| `LLM_TOKEN_URL` | `https://<게이트웨이 호스트>/<토큰 발급 경로>` | 앱 토큰 → 접근 토큰 교환 주소 |
| `LLM_MODEL` | `build_error_fixer` | `params.role` — 수정 1~2회차와 구조 리뷰. 게이트웨이가 모델에 매핑. 보고서와 관리자 페이지의 사용량도 이 이름(아래 줄도 같음)으로 적고, 게이트웨이가 알려 준 실제 모델은 옆에 붙인다 |
| `LLM_ESCALATION_MODEL` | `escalation_fixer` | `params.role` — 케이스 3회차부터 / 정체 뒤. 비우면 상위 모델 없음 |
| `LLM_RECIPE_MODEL` | (주석) | 계획 검토(`plan.advisor: llm`)의 값싼 모델. 비우면 `LLM_MODEL`; 기본 흐름은 쓰지 않는다. 81 틀에 키 줄이 있다(두 파드의 값을 대조하므로) |
| `LLM_RECORD_DIR` | (비움) | 요청·응답 기록(비밀 없음, 프로젝트 소스가 들어간다). 웹 파드 안에서 돌리는 in-process 진단 때만 `/data/llm-records`. Job 틀에는 넣을 수 없다(위 `SBMIG_WORKER_LLM_RECORDS` 줄) |
| `LLM_RESPONSE_PATH` | (비움) | `sbmig llm-probe` 가 응답 본문을 못 찾을 때만 |

## 4. Secret — 여기에만 둔다 (ConfigMap·이미지·로그 금지)

| 변수 | Secret | 뜻 |
|---|---|---|
| `LLM_APP_TOKEN` | `sbmig-llm` | 토큰 교환에 쓰는 앱 토큰. 교환이 없는 게이트웨이면 대신 `LLM_API_KEY` 에 Bearer 값 |
| `NEXUS_USER` / `NEXUS_PASSWORD` | `sbmig-llm` | Nexus 그룹이 로그인을 요구할 때만. `settings.xml` 의 `<server>` 가 `${env.NEXUS_USER}` / `${env.NEXUS_PASSWORD}` 로 읽는다 |
| `SBMIG_WEB_TOKEN` | `sbmig-llm` (선택) | 웹 토큰 보호를 켤 때만. 켜면 브라우저는 `http://<host>:8765/?token=<값>` 으로 한 번 연다 |
| `SBMIG_ADMIN_PASSWORD` | `sbmig-llm` (선택) | 관리자 페이지 `http://<host>:8765/admin` 의 비밀번호를 바꿀 때만. 없거나 비어 있으면 이미지에 내장된 비밀번호를 쓴다(설정할 것 없음). 웹 파드(40, `envFrom`)만 읽는다 — 81 Job 틀에는 넣지 않는다. 80 모델은 `sbmig-llm` 을 통째로 받지만 쓰지 않고, 이름에 PASSWORD 가 있어 로그에서 지워진다. 바꾼 뒤 웹 파드 재시작 |
| `IVAS_BASE_URL` / `IVAS_USER_ID` / `IVAS_PASSWORD` | `sbmig-llm` (선택) | 취약점 조치(README §6). 이관이 BUILD SUCCESS 로 끝난 **빌드 파드**가 이어서 쓴다 — 81 Job 틀이 `secretKeyRef`(optional) 세 줄로, 80 이 `envFrom` 으로 받는다(웹 파드도 envFrom 으로 받지만 Job 모드에서는 쓰지 않는다). 없으면 조치만 건너뛴다(저널 `remediation_skipped`). `sbmig-env` 에는 넣지 않는다. 로그·보고서에서 `IVAS_USER_ID` 도 비밀로 지운다. 주소는 `https://CHANGE_ME_IVAS_HOST[:port]/<base path>` 모양(https, 끝의 `/` 없이) |
| `GIT_TOKEN` (+ `GIT_USER`) | `sbmig-git` | 요청별 Job 모델만: 소스 clone, 결과·KB push |

## 5. ConfigMap `sbmig-env` — 자주 조정하는 설정 키 (선택, 기본값을 적어 둠)

20-configmap.yaml 에 주석으로 들어 있다. 필요한 줄의 주석을 풀면 구운 `artifacts.yml` 보다 우선한다. 웹 파드와 Job 파드(81 틀이 같은 키를 읽는다) 양쪽에 적용된다.

| 변수 | 기본 | 뜻 |
|---|---|---|
| `SBMIG_SCRIPT__MAX_LLM_TRIES_PER_CASE` | `20` | 케이스당 LLM 요청 상한(넘으면 BLOCKED). 회사 실행 결과를 보며 줄인다 |
| `SBMIG_SCRIPT__MAX_AUGMENTS_PER_CASE` | `15` | 그중 보강(augment) 상한 |
| `SBMIG_SCRIPT__MAX_DECLINES_PER_CASE` | `1` | LLM 거절 몇 번에 소유자에게 넘기나 |
| `SBMIG_LOOP__STALL_LIMIT` | `2` | 같은 오류 묶음이 이 횟수 반복되면 상위 모델 |
| `SBMIG_LOOP__PHASES__VERIFY__MAX_ITERATIONS` | `50` | 빌드-수정 라운드 상한 |
| `SBMIG_LOOP__MAX_TOTAL_MINUTES` | `240` | 실행 하나의 시간 상한(분) |
| `SBMIG_LOOP__MAX_LLM_CALLS` | `0` | 프로젝트당 LLM 총 호출. `0` 없음, `-1` 저장 스크립트만 |
| `SBMIG_LOOP__TRADE_BACK` | `observe` | 다른 케이스의 수정을 되돌리는 수정. `observe` 저널에 남기고 실행은 그대로 두되 KB의 두 저장 스크립트는 `round_trip`으로 표시해 LLM 없이 재사용하지 않음, `revert` 되돌리고 반복되면(`loop.oscillation_limit`) 그 케이스를 막음(먼저 한 수정이 틀렸어도 그쪽을 남김), `off` 보지 않음 |
| `SBMIG_LLM__CASE_THREAD` | `false` | 케이스 스레드(게이트웨이 세션 이어 쓰기). 첫 측정 실행 뒤 `true` |
| `SBMIG_LLM__TIMEOUT_SECONDS` | `180` | 게이트웨이 응답 대기 |
| `SBMIG_LLM__MAX_OUTPUT_TOKENS` | `8000` | 응답 길이 상한 |
| `SBMIG_LLM__TEMPERATURE` | `0.0` | |
| `SBMIG_BUILD__TIMEOUT_MINUTES` | `30` | `mvn clean package` 한 번의 상한 |
| `SBMIG_BUILD__REPOSITORY_URL` | 구운 `artifacts.yml` 값 | 클러스터에서 쓸 Nexus 그룹 URL 이 PC 와 다를 때 |
| `SBMIG_BUILD__REPOSITORY_TIMEOUT_SECONDS` | `10` | sbmig 의 Nexus 조회(메타데이터 / pom) 대기 |
| `SBMIG_OPENREWRITE__TIMEOUT_MINUTES` | `40` | 레시피 실행 상한 |
| `SBMIG_OPENREWRITE__TRANSLATE_SETTINGS` | `true` | 자동 변환을 실행할 때 OpenRewrite 가 Maven 과 같은 미러를 고르도록 settings 사본을 넘긴다. `false` 면 원본 그대로 넘긴다 |
| `SBMIG_OPENREWRITE__JVM_ARGS` | `'["-Xmx4g"]'` | 레시피 Maven 의 힙. 파드 memory limit 보다 2 GiB 이상 작게 |
| `SBMIG_INTAKE__ADF_POLICY` | `stop` | ADF(JDeveloper) 프로젝트: `stop` 변환 불가로 끝 / `warn` 경고만 |
| `SBMIG_LAYOUT__WIRE_BUNDLED_JARS` | `true` | WEB-INF/lib 의 선언 없는 jar 를 재구성 때 연결 |
| `SBMIG_LIBRARIES__NEXUS_SEARCH` | `true` | jakarta 빌드 탐색에 Nexus 검색 API 사용 |
| `SBMIG_LIBRARIES__INCLUDE_PRERELEASE` | `false` | 프리릴리스 버전도 후보로 |
| `SBMIG_REVIEW__FIX_CRITICAL` | `true` | 구조 리뷰의 critical 을 자동 수정 |
| `SBMIG_FLEET__MIN_FREE_GB` | `5` | 데이터 볼륨 여유 공간 하한(GB). 웹 파드가 업로드를 받기 전에 확인하고, 모자라면 HTTP 507 로 거절한다(화면: "서버의 저장 공간이 부족해 시작하지 못했습니다"). `0` = 확인 안 함. 오래된 실행 폴더는 저절로 지워지지 않는다 |
| `SBMIG_REMEDIATION__AFTER_MIGRATION` | **`true` (켜진 채 나감)**, 코드 기본 `false` | BUILD SUCCESS 뒤 같은 빌드 파드에서 취약점 조치를 이어 돈다(README §6). 웹 파드와 Job 파드가 같은 값을 받도록 `sbmig-env` 에 둔다 — 한쪽에만 있으면 환경 대조로 Job 이 멈춘다 |
| `SBMIG_REMEDIATION__MODULE_OVERRIDES` | `true` | `false` = 모듈 pom에 버전 지정을 넣는 제안을 만들지 않는다(직접 확인 항목으로 남긴다). 81 틀에도 줄이 있어야 빌드 파드에 닿는다 |
| `SBMIG_REMEDIATION__FAILED_CANDIDATE` | `include` | 빌드가 실패한 수정본도 `result.zip` 으로 낸다 / `discard` |
| `SBMIG_REMEDIATION__FILE_COMPONENTS` | `report` | IVAS가 프로젝트 안의 파일(정적 파일 등)에서 찾은 취약점은 보고서에만 싣고 결과 판정에 넣지 않는다. `count` = 직접 확인 항목으로 남기고 판정에 넣는다. 81 틀에도 줄이 있어야 빌드 파드에 닿는다 |
| `SBMIG_REMEDIATION__AFTER_FAILED_BUILD` | `framework` | 사내 프레임워크 프로젝트(기본은 빌드 오류를 고치지 않는 실행, `framework.fix_loop: true`면 수정 루프를 돈 실행도)는 빌드가 실패해도 취약점 조치를 이어 돈다. `never` = 빌드가 통과한 실행만 조치한다. 81 틀에도 줄이 있어야 빌드 파드에 닿는다 |
| `SBMIG_REMEDIATION__IVAS_ANALYSIS_TIMEOUT_MINUTES` | `120` | IVAS 분석 한 번의 대기 한도(넘으면 검사 미완료 — 0건이 아니다) |
| `SBMIG_REMEDIATION__CHAIN_BUDGET_MINUTES` | `150` | 빌드 파드에서 이관에 이어 돈 조치의 시간 한도(분, 0 = 없음). 넘으면 다음 경계에서 `STOPPED` `chain_budget` — 재개하면 새 빌드 파드가 이어 간다. 수정본 빌드 오류의 자동 수정도 남은 시간에서 확인 빌드 몫을 뺀 시간과 `remediation.fix_loop_max_minutes`(30분) 가운데 짧은 쪽만 돈다(1분이 안 되면 시작하지 않는다) |
| `SBMIG_REMEDIATION__IGNORE_ACTIONS` | 비어 있음(예 `'["PC","IG"]'`) | 계획에서 뺄 IVAS 조치 구분 코드. 기본은 비어 있음 = 모든 조치 구분을 고칠 대상(기존 사내 구현과 같다). 보안팀 예외(PC 패치 완료, IG 조치 예외)를 빼려면 적는다. 뺀 항목은 보고서 표에 남는다. 바꾸면 열린 제안은 다시 만들어진다 |
| `SBMIG_REMEDIATION__IVAS_SUMMARY_CHECK` | `exact` | `exact` = IVAS 요약의 components 건수와 상세 목록의 서로 다른 라이브러리 취약점 수가 같아야 검사 완료(같은 취약점의 여러 행은 하나로 센다) / `nonzero` = 0 인지 아닌지만 — 실제 건수 뜻이 다르면 바꾼다 |
| `SBMIG_REMEDIATION__UNHANDLED_CATEGORIES` | `report` | `report` = IVAS 요약에 건수가 있지만 sbmig 가 상세 목록을 읽지 않는 범주(`codeSnippets`, `file`, `functionComponents`, `ospkgComponents`, `binaryComponents`)는 보고서에 건수만 알리고 검사는 완료로 본다 / `incomplete` = 그런 건수가 하나라도 있으면 검사 미완료로 멈춘다 |
| `SBMIG_REMEDIATION__IVAS_PROJECT_NAME` | `{project}-{date}` | IVAS 에 올릴 때 쓰는 프로젝트 이름의 틀. 기본은 입력한 프로젝트명과 날짜(`myproj-20261221`)라서 조치 전 검사, 다시 검사, 같은 날의 다른 실행이 같은 이름으로 올라간다. 자리 표시자 `{project}` `{date}` `{time}` `{label}` `{id}` `{prefix}`, 그 사이에는 영문자·숫자·`_` `.` `-` 만. 예전 이름 = `{prefix}-{id}-{label}`. 값은 적은 그대로 읽는다 |

## 6. 매니페스트에 고정된 컨테이너 경로 (채울 것 없음)

이미지에 구운 `artifacts.yml` 은 PC 에서 시험한 파일이라 PC 경로가 들어 있을 수 있다. 아래 줄이 매니페스트의 `env` 에 들어 있어 컨테이너 값으로 덮어쓴다.
`sbmig-env` 에는 넣지 않는다(80 의 Job 은 KB 폴더와 기록 폴더를 `run-job.sh` 가 정한다).
JDK 와 Maven 의 세 줄(`/opt/java21`, `/opt/java8`, `mvn`)은 빌드 이미지 안의 것이다. 웹 이미지에는 없다. 그래도 40 의 `agent` 에는 81 과 같은 값으로
둔다(웹 파드와 Job 파드의 환경 변수 대조, README §3).

| 변수 | 값 | 들어 있는 매니페스트 |
|---|---|---|
| `SBMIG_KB__DIR` | `/data/kb-v2` | 40 (81 은 `SBMIG_KB_DIR`, 80 은 `run-job.sh`) |
| `SBMIG_BUILD__SETTINGS_FILE` | `/data/.m2/settings.xml` (40 · 81 은 데이터 볼륨의 일반 파일, 80 은 ConfigMap 마운트) | 40 · 81 · 80 |
| `SBMIG_BUILD__JAVA_HOME` | `/opt/java21` | 40 · 81 · 80 |
| `SBMIG_BUILD__ASIS_JAVA_HOME` | `/opt/java8` (올린 그대로의 프로젝트를 빌드할 때만 쓰는 JDK 8, README §2 "원래 빌드용 JDK 8". 끄려면 세 곳에서 줄을 지운다) | 40 · 81 · 80 |
| `SBMIG_BUILD__MVN` | `mvn` | 40 · 81 · 80 |
| `SBMIG_BUILD__LOCAL_REPO` | `/data/.m2/repository` (데이터 볼륨의 `.m2` 폴더, 80 은 `/data/.m2` 의 `m2` 볼륨) | 40 · 81 · 80 |
| `SBMIG_SCRIPT__PYTHON` | `null` (이미지의 python) | 40 · 81 · 80 |
| `SBMIG_LLM__RECORD_DIR` | `${LLM_RECORD_DIR:-}` | 40 — `LLM_RECORD_DIR` 가 있을 때만 기록한다 |
| `SBMIG_REDACT_OUTPUT` | `1` | 40 · 80 (81 은 없음 — Worker 가 자식 `sbmig run` 에 언제나 켠다) |

`SBMIG_REDACT_OUTPUT` 은 경로가 아니라 스위치다(2026-11-10). `1` 이면 sbmig 가 로그 줄·저널 줄·예외 traceback·화면 이벤트에서 비밀 값
(이름에 TOKEN / PASSWORD / SECRET / API_KEY 가 든 환경 변수의 값, 실행 중에 교환해 받은 게이트웨이 토큰, URL 의 `user:pass@`)을 **쓰는 순간**
`***` 로 바꾼다 — 파드 로그와 화면의 로그 탭에도 값이 나가지 않는다. 실행이 끝날 때 실행 폴더(보고서, `logs/` 의 Maven 출력)를 한 번 더 훑으므로
실행 중에는 `sbmig.log` / `journal.jsonl` 만 내려받을 수 있다(나머지는 HTTP 409). 실패하면 닫힌다: 정제기를 걸 수 없으면 `sbmig` 은 exit 3, 웹 서버는
뜨지 않고, 한 줄을 지우다 실패하면 그 줄 대신 `line withheld` 가 든 고정 문구가 나간다. 끄지 않는다.

## 7. 환경 변수가 아닌 것

| 항목 | 어디에 | 비고 |
|---|---|---|
| `artifacts.yml` | 이미지 안 `/app/config/artifacts.yml` | 회사 아티팩트·레이아웃·Nexus 주소. 이관팀이 빌드 때 굽는다(`--build-arg REQUIRE_CONFIG=artifacts.yml`). 바꾸려면 이미지를 다시 만든다. 틀은 `config/artifacts.example.yml` |
| `settings.xml` | 데이터 볼륨의 일반 파일 `/data/.m2/settings.xml`. 원본은 ConfigMap `sbmig-config`(40 이 `/etc/sbmig/settings.xml` 에 마운트) — 한 번 복사한다: `kubectl -n agent exec deploy/sbmig -- sh -c "mkdir -p /data/.m2 && cp /etc/sbmig/settings.xml /data/.m2/settings.xml"`. 80 은 그 ConfigMap 을 같은 경로에 마운트 | Maven 미러(`mirrorOf *` 또는 `external:*`) → Nexus 그룹. 로그인은 `${env.NEXUS_USER}`. 없거나 비어 있으면 이관이 접수 단계에서 멈춘다(`settings-not-found`, README §3 "Maven 설정과 로컬 저장소") |
| `<kb.dir>/jar_names.yml` | KB 볼륨 `/data/kb-v2` | jar 파일 이름 → Nexus 좌표(이관팀이 채움). 이미지와 무관 |
| `<kb.dir>/libraries.yml` | KB 볼륨 `/data/kb-v2` | 사람이 승인한 라이브러리 표(javax → jakarta 좌표 등) |
| `knowledge/` (노트·자문·레시피 카탈로그) | 이미지 안 `/app/knowledge` | 바꾸려면 이미지를 다시 만든다 |
| `SBMIG_IMAGE_VERSION` (화면 맨 아래의 「버전」) | 이미지 안 환경 변수. 빌드할 때 `--build-arg SBMIG_IMAGE_VERSION=<표시할 값>` 으로 넣는다 | ConfigMap 에 적지 않는다(적으면 이미지가 바뀌어도 값이 그대로라 확인에 쓸 수 없다). 설정 키가 아니어서 두 파드의 대조에 들어가지 않는다. 쓰는 법은 README §1 |

## 8. 적용과 확인

매니페스트마다 `namespace: agent` 가 들어 있어 `apply` 에는 `-n` 이 필요 없다.

```bash
kubectl apply -f deploy/k8s/20-configmap.yaml                 # sbmig-config(settings.xml) + sbmig-env (<…> 자리를 채운 뒤)
cp deploy/k8s/30-secret.example.yaml deploy/k8s/30-secret.yaml && $EDITOR deploy/k8s/30-secret.yaml
kubectl apply -f deploy/k8s/30-secret.yaml
kubectl -n agent rollout restart deploy/sbmig && kubectl -n agent rollout status deploy/sbmig   # sbmig-env / sbmig-config 를 바꾼 뒤, 새 이미지(81 틀 포함)를 올린 뒤에는 언제나
kubectl -n agent logs deploy/sbmig | grep -E "config: |sbmig web UI ready|open to the network"   # 틀린 키 이름 / 시작 상태
kubectl -n agent exec deploy/sbmig -- ls /app/config/artifacts.yml                               # 회사 설정이 이미지에 들어 있는지
kubectl -n agent exec deploy/sbmig -- python -m sbmig.cli llm-probe                              # 게이트웨이 토큰 교환 … HTTP 200
```

## 9. git 으로 받는 요청별 빌드 Job(80 틀)의 값

`80-build-job.template.yaml` 의 `env` 에 직접 적힌 값이다. 요청마다 Agent(`submit-job.sh`)가 넘긴 `SBMIG_*` 값만 바꿔 넣고(보통 소스 주소와
브랜치), 나머지는 틀에 적힌 값을 그대로 쓴다.
`run-job.sh` 가 읽는다. 모두 비밀이 아니므로 틀에 둔다. git 토큰은 여기 적지 않고 Secret `sbmig-git` 의 `GIT_TOKEN` 으로 받는다(§4). 주소에
`user:token@` 을 넣지 않는다.

| 변수 | 틀의 값 | 뜻 |
|---|---|---|
| `SBMIG_SOURCE_GIT_URL` | `CHANGE_ME_https://<git 호스트>/<group>/<project>.git` | 이관할 프로젝트의 저장소. 요청마다 바뀐다 |
| `SBMIG_SOURCE_GIT_REF` | `main` | 받을 브랜치나 태그. 비우면 저장소의 기본 브랜치 |
| `SBMIG_SOURCE_ZIP_URL` | (주석) | git 대신 zip 을 내려받을 때의 주소. `run-job.sh` 는 `SBMIG_SOURCE_GIT_URL` 이 있으면 git 으로 먼저 받는데, 틀에는 그 줄이 늘 들어 있다. zip 으로 받으려면 이 줄의 주석을 풀고 `SBMIG_SOURCE_GIT_URL` 줄을 지운다 |
| `SBMIG_RESULT_BRANCH_PREFIX` | `sbmig/` | 이관된 프로젝트를 소스 저장소에 올릴 때 쓰는 브랜치 이름의 앞부분. 브랜치 이름은 `<앞부분><실행 ID>` 가 된다. 소스를 git 으로 받았을 때만 쓴다 |
| `SBMIG_RESULT_GIT_URL` | 빈 값(`""`) | 보고서와 로그를 모아 둘 저장소. 실행마다 실행 ID 를 이름으로 한 브랜치에 올린다. 비워 두면 `RESULT_PUSH_CMD` 가 있을 때 그 명령을 실행하고, 그것도 없으면 `report.md` 앞부분을 파드 로그에 출력한다. 이때는 파드 로그가 유일한 사본이다 |
| `SBMIG_KB_GIT_URL` | `CHANGE_ME_https://<git 호스트>/<group>/sbmig-kb.git` | 파일 KB 를 담는 저장소. 실행 전에 받고 끝나면 push 한다. 비우면 그 실행에서 배운 것이 남지 않는다. 동시에 두 Job 이 push 하면 충돌하므로 이 모델은 한 번에 하나씩 돌린다 |
| `SBMIG_CONFIG` | `/app/config/artifacts.yml` | `sbmig run` 에 넘길 설정 파일. 이미지에 구운 회사 파일이며, 여러 개면 빈칸으로 나눈다 |
| `SBMIG_FAIL_JOB_ON_BUILD_FAIL` | `0` | `1` 이면 마지막 빌드가 실패한 실행도 Job 을 실패(종료 코드 2)로 끝낸다. `0` 이면 빌드가 실패해도 결과를 올리다 실패하지 않은 한 Job 은 성공으로 끝난다. 81 틀에도 같은 줄이 있다(Worker 가 읽는다) |
| `GIT_AUTHOR_NAME` / `GIT_AUTHOR_EMAIL` / `GIT_COMMITTER_NAME` / `GIT_COMMITTER_EMAIL` | `sbmig` / `sbmig@company.example` | 이 Job 이 만드는 커밋에 작성자로 남는 이름과 메일. git 서버에 커밋 작성자로 쓸 이름이나 메일이 정해져 있으면 그 값으로 바꾼다 |

## 10. PostgreSQL — 웹 파드(40)의 `db` 컨테이너의 값

40 의 컨테이너 `db` 의 `env` 에 적힌 값이다. sbmig 이 아니라 그 컨테이너의 시작 스크립트 `/app/deploy/docker/run-postgres.sh`(웹 이미지 안)가 읽는다.
이 DB 에는 같은 파드의 웹 화면(`agent`)만 웹 전용 계정으로 접속한다(§11). `db` 에는 아래 표의 값 말고는 아무것도 없다: `envFrom`(`sbmig-env`, `sbmig-llm`),
kubeconfig 를 받지 않고, 데이터 볼륨은 그 안의 폴더 `pgdata` 하나만 `/pgdata` 에 마운트한다(`subPath`). `sbmig-env` 와 80, 81 틀에는 DB 값이 없다. 올리는 법과 운영은 README §8.

| 변수 | 40 의 값 | 뜻 |
|---|---|---|
| `POSTGRES_USER` | `sbmig` | 데이터 폴더를 처음 만들 때 만드는 관리자 계정. 운영자가 `kubectl exec … -c db` 로만 쓴다 |
| `POSTGRES_DB` | `sbmig` | 그때 만드는 DB |
| `POSTGRES_PASSWORD` | Secret `sbmig-db` 의 `POSTGRES_PASSWORD` | 관리자 계정의 비밀번호. 처음 한 번만 적용된다(README §8 "비밀번호 바꾸기"). ConfigMap 이나 이미지에 두지 않는다 |
| `PGDATA` | `/pgdata/main` | 데이터 폴더. 데이터 볼륨(PVC `sbmig-data`)의 폴더 `pgdata` 하나가 `db` 컨테이너의 `/pgdata` 자리에 마운트되고, 그 안의 하위 폴더(`main`)를 쓴다. 볼륨 전체를 `/data` 에 마운트한 컨테이너에서는 `/data/pgdata/main` 경로다. 그 폴더는 init 컨테이너 `db-dir` 하나가 먼저 만든다(README §8 "처음 띄우기"). 고치지 않는다 |
| `SBMIG_WEBDB_PASSWORD` | Secret `sbmig-web-db` 의 `PASSWORD` | 웹 계정 `sbmig_web` 의 비밀번호. 데이터 폴더를 처음 만들 때 이 값으로 계정과 그 계정의 스키마 `sbmig_web` 을 만든다. 그 뒤에는 읽지 않는다(README §9 "웹 계정의 비밀번호 바꾸기") |
| `SBMIG_POD_UID` | 쿠버네티스가 넣는 파드의 uid(`fieldRef` `metadata.uid`) | 채우거나 고치지 않는다. 시작 스크립트는 남은 `postmaster.pid` 가 이 파드의 것인지(파드 안에서 컨테이너가 다시 뜸: 기다리지 않는다) 다른 파드의 것인지(75 초까지 기다린다) 이 값으로 가린다. 없거나 uid 모양이 아니면 깨끗하게 끝나지 않은 뒤의 시작마다 75 초까지 기다린다(README §8 "데이터 폴더 하나에 엔진 하나") |
| `SBMIG_WEBDB_USER` | (없음) | 웹 계정의 이름. 없으면 `sbmig_web`. `agent` 의 같은 이름(§11)과 같아야 하므로 둘 다 적지 않는다 |

비밀번호는 두 값 모두 TCP 접속에만 쓰인다(`127.0.0.1` 에서 와도 묻는다). `db` 컨테이너 안에서 소켓으로 치는 운영자 명령(`psql -U sbmig -d sbmig`, `pg_dump`)은
묻지 않는다. 값이 빠졌거나 틀리면 `db` 가 변수 이름과 규칙을 말하는 한 줄을 남기고 뜨지 않는다(값은 찍지 않는다).

엔진은 `127.0.0.1` 에서만 받는다. 같은 파드의 `agent` 만 닿고 다른 파드는 접속할 수 없다. DB 를 위한 Service 와 포트 선언은 없다.

## 11. 등록자 기록 — 웹 파드(40)의 DB 접속

SSO 로 로그인한 사람마다 자기가 올린 실행만 보이게 하는 값이다(README §9). **웹 파드만 읽는다**: 40 의 `env` 에 직접 적고, ConfigMap `sbmig-env`
와 80, 81 틀에는 넣지 않는다. 환경 변수 대조(README §3)의 대상도 아니다. `SBMIG_WEBDB_HOST` 에 값이 있으면 켜지고, 켜면 SSO 로그인(§2 의 `SBMIG_SSO_` 줄)이
켜져 있어야 한다. 값이 틀리면 웹 파드가 `WEBDB_CONFIG_INVALID: …` 로 뜨지 않는다(문장에는 변수 이름과 규칙만 있고 값은 없다).
끄려면 40 에서 `SBMIG_WEBDB_HOST` 와 `SBMIG_WEBDB_PASSWORD` 두 항목을 지우고 apply 한다.
이 기능이 없는 옛 이미지는 이 값들을 읽지 않는다(구분이 꺼진 채로 돈다). 켠 뒤에는 웹 파드 로그의 `registrants:` 줄을 꼭 확인한다(README §9).
웹 화면은 시작할 때마다 DB 가 답하기를 45 초까지 기다리고(같은 파드의 `db` 가 함께 뜨기 때문이다), 그 뒤에야 요청을 받는다. DB 가 늦으면 그동안
(최대 48 초쯤) 화면이 열리지 않는다. 그 뒤로는 화면이 열리고, DB 가 답할 때까지 등록자 기록이 필요한 요청만 503 으로 거절된다.

| 변수 | 40 의 값 | 기본값 | 뜻 |
|---|---|---|---|
| `SBMIG_WEBDB_HOST` | `127.0.0.1` | (없음) → 꺼짐 | DB 주소. 같은 파드의 `db` 컨테이너다(§10). 이 주소로 들어와도 비밀번호를 묻는다 |
| `SBMIG_WEBDB_PORT` | (없음) | `5432` | 1~65535 |
| `SBMIG_WEBDB_NAME` | (없음) | `sbmig` | DB 이름. `[A-Za-z0-9_]` 1~63 자 |
| `SBMIG_WEBDB_USER` | (없음) | `sbmig_web` | 접속 계정. `[A-Za-z0-9_]` 1~63 자. 관리자 계정 `sbmig` 을 적지 않는다(README §9 "필요한 것") |
| `SBMIG_WEBDB_PASSWORD` | Secret `sbmig-web-db` 의 `PASSWORD` | (없음) | 접속 계정의 비밀번호. 켜면 꼭 있어야 한다. ConfigMap 이나 이미지에 두지 않는다. 바꾸는 법은 README §9 "웹 계정의 비밀번호 바꾸기" |
| `SBMIG_SSO_PERSON_ITEM` | (주석) | `1` | SSO 답(validcheck)에서 로그인한 사람의 사용자 ID 가 몇 번째 항목인지. 판정 항목 다음부터 센다(1~99). 다를 때만 40 의 주석을 풀고 번호를 적는다. 몇 번째인지는 로그의 `sso user:` 줄(§2 `SBMIG_SSO_USER_FIELDS`)에서 본다 |
| `SBMIG_SSO_NAME_ITEM` | (주석) | (없음) → 이름을 보이지 않음 | SSO 답(validcheck)에서 로그인한 사람의 이름이 몇 번째 항목인지. 판정 항목 다음부터 센다(1~99). 화면 왼쪽 아래의 이름 자리에만 쓰고 본인에게만 보인다. 쓰려면 40 의 주석을 풀고 번호를 적는다. 값이 틀려도 웹 파드는 뜨고 이름만 나오지 않는다. 등록자 기록을 끄고 SSO 만 켜도 쓸 수 있다. 몇 번째인지는 로그의 `sso user:` 줄(§2 `SBMIG_SSO_USER_FIELDS`)에서 본다 |

| Secret | 키 | 뜻 |
|---|---|---|
| `sbmig-web-db` | `PASSWORD` | 웹 계정 `sbmig_web` 의 비밀번호. `agent` 가 접속할 때 쓰고, `db` 가 데이터 폴더를 처음 만들 때 그 계정을 이 값으로 만든다. 계정의 비밀번호와 같아야 한다. 없으면 웹 파드가 `CreateContainerConfigError` 로 뜨지 않는다 |

`SBMIG_DB_` 로 시작하는 이름은 쓰지 않는다. 이름이 `sbmig-db` 인 Service 가 namespace 에 있으면 쿠버네티스가 그 모양의 변수를 파드마다 넣는다
(PostgreSQL 이 따로 뜨던 클러스터의 옛 Service. README §8 "따로 뜨던 DB 파드에서 옮기기" 에서 지운다).
