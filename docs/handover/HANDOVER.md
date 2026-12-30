# sbmig 인수인계

sbmig를 처음 맡는 개발자가 가장 먼저 읽는 문서입니다.

## 1. 이 문서를 읽는 법
단계마다의 자세한 규칙은 각 절 끝에 링크한 문서에 있습니다.

> **먼저** 2절부터 5절까지 읽고, 14절(주의할 곳)을 읽은 뒤 코드를 여세요. 나머지는 그 일을 할 때 읽습니다.

- [handover.html](handover.html), [handover.pptx](handover.pptx): 이 문서의 웹 페이지와 발표용 슬라이드입니다. 웹 페이지에는 옆 목록과 찾기 칸이 있습니다.
- [codemap.html](../workflow/codemap.html): 코드맵입니다. 함수가 불리는 순서를 함수 이름으로 찾습니다.
- [agent-doc 목차](../../agent-doc/README.md): 하려는 일마다 읽을 파일이 있습니다.

### 자주 나오는 말

| 말 | 뜻 |
|---|---|
| 실행 | 프로젝트 하나를 올려서 결과가 나올 때까지의 한 번. 로그와 결과가 든 폴더 하나(실행 폴더)가 남습니다 |
| 이관 | 프로젝트를 JDK 21과 Spring Boot로 옮기는 일 |
| 조치 | 취약한 라이브러리의 버전을 올리는 일 |
| Job | 쿠버네티스가 파드를 한 번 돌리고 끝내는 방식. 업로드마다 하나 만듭니다 |
| 레시피 | OpenRewrite(소스를 규칙으로 바꾸는 도구)가 적용하는 변환 규칙 하나 |
| 케이스 | 같은 종류의 빌드 오류 묶음. 고친 스크립트가 케이스마다 저장됩니다 |
| KB | 케이스와 수정 스크립트를 모아 둔 폴더(knowledge base) |
| 차단 | sbmig가 더 고치지 않기로 한 오류. 보고서에 사유와 함께 남습니다 |
| 저널 | 실행이 한 일과 그 이유를 한 줄씩 적은 `journal.jsonl` |
| 플래그 | 보고서에 남기는 짧은 표시. 예: `rewrite-failed` |
| 픽스처 | 테스트에 쓰는 작은 예제 프로젝트. `fixtures/projects/`에 있습니다 |
| 호출 표 | 함수가 불리는 순서를 적은 `docs/workflow/`의 표. 코드맵을 이 표로 만듭니다 |
| 계약 | 함수, 설정 키, 파일 형식이 지켜야 하는 규칙. `docs/INTERFACES.md`에 있습니다 |

## 2. sbmig가 하는 일
sbmig는 사내 Maven 프로젝트를 받아 두 가지 일을 합니다.

- **이관**: 프로젝트를 JDK 21과 Spring Boot로 옮기고, 회사 표준 모듈 구조로 바꾸고, 빌드가 통과하게 만듭니다.
- **취약점 조치**: 취약점 검사 서버(IVAS)로 검사해서 취약한 라이브러리의 버전을 올리고, 다시 빌드하고, 다시 검사합니다.

### 받는 프로젝트와 받지 않는 프로젝트
Maven 프로젝트만 받습니다. 순수 Java, Spring(4, 5), Spring Boot(2, 3), Tomcat 서블릿, 서비스마다 pom이 따로 있는 묶음 프로젝트(MSA)입니다. 아래 프로젝트는 보고서에 이유를 적고 종료 코드 3으로 끝냅니다.

- Ant, Gradle 프로젝트와 pom이 없는 폴더
- Struts 1(오래된 Java 웹 프레임워크) 프로젝트, Oracle ADF(JDeveloper로 만드는 화면 프레임워크) 프로젝트
- 풀었을 때 크기 한도를 넘는 ZIP
- 회사가 정한 최소 버전보다 낮은 사내 프레임워크를 쓰는 프로젝트

### 쓰는 사람과 받는 파일
**요청자**는 웹 화면(`/`)에 ZIP을 올립니다. **관리자**는 관리자 페이지(`/admin`)에서 진행 상황, 토큰 사용량, 로그를 봅니다. **운영 담당**은 이미지, 설정, KB를 고쳐 올리고 오래된 실행 폴더를 지웁니다.

요청자가 받는 파일은 바뀐 프로젝트 ZIP(`result.zip`), 보고서(`report.md`), 조치를 했을 때의 조치 보고서(`remediation/report.md`)입니다.

### 설계 원칙 다섯 가지
1. Java와 Spring 버전을 올리는 변환은 OpenRewrite를 **한 번** 돌려서 합니다. 어떤 레시피를 쓸지는 LLM이 아니라 `sbmig/plan/planner.py`가 정합니다.
2. 남은 빌드 오류는 LLM이 쓴 Python 수정 스크립트로 고칩니다. 스크립트는 케이스별로 KB에 저장하고, 다음 프로젝트에서 같은 케이스가 나오면 LLM을 부르지 않고 다시 씁니다.
3. KB는 데이터베이스가 아니라 파일로 저장합니다.
4. 회사 규칙은 Python 코드가 아니라 YAML(`config/`, `knowledge/`)에 적습니다.
5. 실행의 목표는 빌드 통과입니다. 파일 하나를 바꾸지 못해도 그 단계를 계속하고, 바꾸지 못한 것은 보고서에 문장으로 적고, `restructure-failed` 같은 짧은 표시(플래그)도 남깁니다.

sbmig는 애플리케이션을 띄워 보지 않고, 테스트도 컴파일하지 않습니다. 띄웠을 때 나는 오류는 프로젝트 담당 팀이 고치고, 그 팀이 확인할 일은 보고서에 적습니다.

## 3. 웹 파드, 빌드 파드, 개발자 PC
### 클러스터에서
| 부분 | 하는 일 | 코드나 파일 |
|---|---|---|
| 웹 파드 `agent` 컨테이너 | 화면을 보여 주고, ZIP을 받고, 차례대로 빌드 Job을 만들고, 진행 상황을 화면에 보냅니다 | `sbmig/web/app.py`, `sbmig/web/runs.py` |
| 웹 파드 `db` 컨테이너 | PostgreSQL. 누가 어떤 실행을 올렸는지(등록자 기록)만 저장합니다 | `sbmig/web/registrants.py` |
| 빌드 파드 | 업로드마다 하나씩 Job으로 생깁니다. `sbmig run`으로 이관과 조치를 합니다 | `sbmig/web/worker.py` |
| 공유 볼륨 `/data` | 실행 폴더, KB, Maven 로컬 저장소, 데이터베이스 파일이 있습니다 | `deploy/k8s/10-storage.yaml` |
| LLM 게이트웨이 | sbmig가 보낸 프롬프트에 답합니다(수정 스크립트, 구조 검토 결과) | `sbmig/fix/client.py`, `sbmig/fix/company.py` |
| 회사 Maven 저장소 | Maven이 라이브러리와 레시피를 내려받고, sbmig가 어떤 버전이 있는지 조회합니다 | `sbmig/build/repo_versions.py` |
| IVAS | sbmig가 올린 ZIP의 취약점을 검사합니다 | `sbmig/remediations/ivas.py` |
| SSO | 화면에 들어온 사람을 확인합니다 | `sbmig/web/sso.py` |

웹 파드와 빌드 파드는 서로 직접 호출하지 않습니다. 요청과 결과는 공유 볼륨의 파일로 주고받고, 웹 파드는 Job의 상태를 쿠버네티스 API로 확인합니다. 웹 파드가 실행 폴더의 `control/request.json`에 요청을 쓰면 빌드 파드가 읽습니다. 빌드 파드가 쓴 로그(`sbmig.log`)와 저널(`journal.jsonl`)은 웹 파드가 읽어 화면에 보냅니다.

### 개발자 PC에서
PC에서는 `sbmig serve`가 웹 화면을 띄우고, 같은 프로세스 안에서 한 번에 한 건씩 실행합니다. 실행 방식은 환경 변수 `SBMIG_WEB_MODE`로 정합니다.

- `in-process`: 코드 기본값입니다. 위에 적은 PC 방식입니다.
- `k8s-job`: 배포 매니페스트의 값입니다. 업로드마다 Job을 만들고, 동시에 도는 수는 `SBMIG_JOB_MAX_PARALLEL`로 정합니다.
- `local-job`: PC에서 Job 방식을 시험할 때 씁니다. Job 대신 자식 프로세스를 띄웁니다.

## 4. 실행 하나가 시작해서 끝날 때까지
클러스터에서의 순서입니다.

```flow
업로드 | 요청자가 진행 방식, 프로젝트명, ZIP을 보냅니다(POST /api/runs) | sbmig/web/app.py
확인 | 웹 파드가 로그인, 프로젝트명, 디스크 여유를 확인합니다 | sbmig/web/app.py
등록 | 웹 파드가 실행 id를 만들고, 등록자 기록을 켰으면 데이터베이스에 등록자를 적습니다 | sbmig/web/runs.py start_file
대기 | 웹 파드가 control/에 request.json과 state.json을 쓰고 차례를 기다립니다 | sbmig/web/runs.py _start_job
Job 생성 | 웹 파드가 틀 파일(81-web-job.template.yaml)의 빈칸을 채워 빌드 Job을 만듭니다 | sbmig/web/runs.py _create_job
비교 | 빌드 파드가 ZIP, 설정, sbmig 버전, 환경 변수가 웹 파드와 같은지 비교합니다 | sbmig/web/worker.py
실행 | 빌드 파드가 sbmig run으로 이관과 조치를 합니다 | sbmig/graph/engine.py
비밀값 가리기 | 빌드 파드가 로그와 보고서에서 비밀값을 가리고 job-status.json을 씁니다 | sbmig/web/redact.py
표시 | 웹 파드가 진행 상황과 결과를 화면에 보냅니다 | sbmig/web/runs.py events
내려받기 | 요청자가 결과 ZIP과 보고서를 받습니다 | sbmig/web/app.py
```

실행 id는 `<프로젝트명>-YYYYmmdd-HHMMSS-<6자>`이고, 실행 폴더의 이름도 같습니다. 단계의 순서는 `sbmig/graph/engine.py`에 있습니다. LangGraph(단계를 이어서 실행하는 Python 라이브러리)를 씁니다. 「전체 진행」은 접수, 분석, 계획, 계획에 적힌 단계들, 마무리, 조치, 보고서 순서입니다. 이관 보고서와 결과 ZIP은 조치까지 끝난 뒤 맨 마지막에 쓰므로, 조치가 도는 동안에는 아직 없습니다. 화면에서 「취약점 해결」을 고르면 접수, 조치, 보고서만 합니다.

### 중단, 재시작, 예외, 화면
- **중단**: 「중단」을 눌러도 바로 멈추지 않고, 접수, 분석, 계획 같은 단계가 하나 끝났을 때, 수정 루프에서 빌드가 하나 끝났을 때, LLM에 요청하기 전에만 멈춥니다. 도는 중인 빌드는 끝까지 돕니다. 마지막 빌드가 끝난 뒤에 누르면 이관 결과는 그대로이고, 조치만 시작하지 않거나 멈춥니다.
- **웹 파드 재시작**: 빌드 파드는 계속 돕니다. 웹 파드가 다시 뜨면 `control/state.json`을 읽고 그 Job을 다시 지켜봅니다(`RunManager.recover`).
- **예외**: 실행 중에 예외가 나도 `Orchestrator._run_guard`가 보고서를 씁니다.
- **요청자 화면**: 단계 막대, 진행 기록, 로그, 보고서 미리보기, 내려받기 버튼이 있습니다. SSO와 등록자 기록을 켰으면 자기가 올린 실행만 보입니다.
- **관리자 화면**: 도는 실행의 로그를 보고, 로그 ZIP과 올린 원본을 받습니다. 실행을 멈추는 버튼은 없습니다.

더 읽기: [함수가 불리는 순서](../workflow/01-entry.md)

## 5. 이관 단계
`sbmig/graph/engine.py`가 `sbmig/loop/orchestrator.py`의 `step_*` 함수를 순서대로 부릅니다. 파일을 바꾼 단계는 `project/`의 git 저장소에 커밋합니다. 무엇이 언제 바뀌었는지는 그 폴더에서 `git log`로 봅니다.

| 단계 | 하는 일 | 코드 위치 | 남기는 것 | 실패하면 |
|---|---|---|---|---|
| 접수 | ZIP을 풀고 첫 커밋을 만듭니다. JDK와 Maven을 확인하고, 받을 수 있는 프로젝트인지 봅니다. 맨 위 폴더에 pom이 없으면, 아래 모듈을 한 번에 빌드하려고 임시 루트 pom을 만듭니다 | `sbmig/loop/orchestrator.py`의 `step_intake`, `sbmig/analyze/aggregator.py` | `project/`의 첫 커밋, `logs/effective-depmgmt.json` | 이유를 적고 중단(3) |
| 분석 | pom과 소스에서 프로젝트 종류, Java 버전, 라이브러리, 프로젝트에 든 jar를 읽습니다 | `sbmig/analyze/analyzer.py` | `profile.json` | ADF면 중단(3) |
| 계획 | 돌릴 레시피와 단계를 규칙으로 정합니다. 모듈이 자기 폴더 밖의 소스로 빌드되면 그 소스를 모듈 안으로 옮기고, 다시 빌드해 war, jar의 내용이 같은지 봅니다 | `sbmig/plan/planner.py`, `sbmig/loop/normalize_step.py` | `plan.json` | 옮기지 못했거나, 클래스나 `web.xml`이 하나라도 다르거나, 다른 파일의 차이가 `normalize.keep_differences`(10%)를 넘으면 되돌리고 중단(3)합니다. 폴더를 그대로 두는 일반 프로젝트(Boot 등)는 계속하고, 사내 프레임워크 프로젝트는 중단합니다 |
| 자동 변환 | OpenRewrite로 정한 레시피를 한 번에 적용합니다. 빌드는 하지 않습니다 | `sbmig/rewrite/runner.py` | 커밋, `logs/`의 레시피 로그 | `rewrite-failed`를 남기고 계속 |
| 재구성 | 소스를 `{이름}-boot`(Boot 설정), `{이름}-back`(소스), `{이름}-front`(화면 파일) 모듈로 나누고, pom의 부모를 회사 부모 pom으로 바꿉니다. 모듈이 여러 개인 Spring Boot 프로젝트와 MSA는 폴더를 그대로 두고 pom만 바꿉니다 | `sbmig/restructure/restructurer.py` | 커밋, 파일 이동 기록 | 되돌리고 `restructure-failed`. 빌드가 통과해도 성공이 아닙니다 |
| 구조 검토 | LLM이 pom, 의존성, 모듈 구조가 회사 규칙에 맞는지 한 번 봅니다. `critical`로 답한 문제만 고칩니다 | `sbmig/review/reviewer.py` | 보고서의 검토 판정 | 계속 |
| 빌드 확인 | `mvn clean package`를 테스트 없이 돌립니다 | `sbmig/build/runner.py` | `logs/`의 빌드 로그 | 수정 루프로 |
| 수정 루프 | 오류를 케이스로 묶어 고치고 다시 빌드합니다 | `sbmig/loop/fixloop.py` | 시도마다 커밋, `errors.md` | 남은 오류를 적고 계속 |
| 마무리 | 빌드가 통과한 프로젝트를 아래 여덟 단계로 더 고치고 확인합니다 | `sbmig/loop/orchestrator.py`의 `step_finish` | 커밋, 플래그 | 그 단계만 되돌림 |
| 보고서 | KB, 보고서, 결과 ZIP을 씁니다 | `sbmig/loop/orchestrator.py`의 `_finalize`, `sbmig/report/writer.py` | `report.md`, `result.zip` | 항상 실행 |

마무리의 순서입니다. 뒤 단계가 앞 단계에서 고친 소스를 읽으므로 순서를 바꾸지 않습니다.

```flow
web.xml 등록 | 컴파일은 되지만 애플리케이션을 띄우면 실패하는 javax용 필터와 리스너 등록을 고치거나 뺍니다 | sbmig/loop/webxml_javax.py
프레임워크 클래스 | 사내 프레임워크를 써서 결과에 넣지 못한 클래스를 LLM이 다시 씁니다(7절의 전환 실행만) | sbmig/loop/port_step.py
XML 빈 | Spring XML의 빈 정의를 Java 설정 클래스로 옮깁니다 | sbmig/loop/beanjava_step.py
지원 종료 라이브러리 | pom과 소스에 남은 hystrix, sleuth, springfox 의존성과 코드를 저장된 스크립트나 LLM으로 고칩니다. 남은 설정 키는 보고서에만 적습니다 | sbmig/loop/completion.py
버전 표기 지우기 | 부모 pom이 버전을 정해 주는 의존성에서 version 줄을 지웁니다 | sbmig/restructure/version_tidy.py
jar 지우기 | Maven이 저장소에서 받는 라이브러리와 같은 jar 파일을 프로젝트에서 지웁니다 | sbmig/loop/jar_cleanup_step.py
산출물 비교 | 원래 war, jar에 들어 있던 파일이 새 war, jar에도 있는지 봅니다 | sbmig/loop/orchestrator.py
임시 루트 pom | 폴더 구조를 유지하는 실행이면 접수에서 만든 루트 pom을 지웁니다 | sbmig/loop/orchestrator.py
```

더 읽기: [단계마다의 규칙](../../agent-doc/02-flow-and-nodes.md), [함수가 불리는 순서](../workflow/02-migration.md), [재구성 규칙](../../agent-doc/06-company-rules-restructure.md), [자동 변환이 실패했을 때의 재시도](../../agent-doc/17-recipe-run-ladder.md), [산출물 비교](../../agent-doc/18-packaging-check.md)

## 6. 수정 루프와 KB
### 케이스
sbmig는 Maven 로그의 오류마다 오류 종류와 패키지나 클래스 이름을 이어 L2 서명을 만듭니다(예: `compile|package_does_not_exist|...`). L2 서명이 같은 오류가 케이스 하나이고, 서명의 해시 앞 10자가 케이스 id입니다. 서명은 `sbmig/build/signatures.py`가 만들고, `sbmig/triage/cluster.py`가 오류를 묶습니다.

### 한 케이스를 고치는 순서
```flow
사전 시도 | LLM 없이 코드에 정해 둔 방법으로 고칩니다. 예: javax용 라이브러리를 Jakarta 빌드로 바꾸기 | sbmig/loop/fixloop.py
재사용 | LLM 없이 KB에 저장된 스크립트를 돌립니다 | sbmig/triage/scripts.py
보강 | 앞에서 돌린 스크립트로 오류가 다 없어지지 않으면 LLM이 그 스크립트를 고쳐 씁니다 | sbmig/fix/fixer.py
새로 쓰기 | 고쳐 쓸 스크립트가 없거나 보강 횟수를 다 쓰면 LLM이 처음부터 씁니다 | sbmig/fix/fixer.py
차단 | LLM 횟수를 다 썼거나 프로젝트 안에서 고칠 수 없는 오류면 사유를 적고 더 고치지 않습니다 | sbmig/triage/blocked.py
```

케이스들을 고치고 한 번 다시 빌드하는 것을 라운드라고 합니다. 라운드마다 다른 오류의 원인이 되는 케이스부터 고치고, 고친 것마다 커밋합니다. 예를 들어 부모 pom이나 의존성을 받지 못한 오류를 컴파일 오류보다 먼저 고칩니다. 그다음 다시 빌드해서 오류 목록을 앞 빌드와 비교합니다. 고치려던 오류가 줄었으면 커밋을 남깁니다. 고친 파일에 새 오류가 생기는 식으로 나빠졌거나 달라진 것이 없으면 되돌립니다.

라운드 수는 `loop.phases.verify.max_iterations`, 시간은 `loop.max_total_minutes`, 케이스마다 LLM을 부르는 횟수는 `script.max_llm_tries_per_case`를 넘지 않습니다. 루프가 끝나면 마지막 빌드를 한 번 더 합니다. 루프가 실행을 중단시켰거나, 중단 요청으로 끝났고 바뀐 것이 없으면 하지 않습니다.

### KB에 저장하는 파일
기본 폴더는 `kb-v2/`이고 `kb.dir`로 바꿉니다.

| 파일 | 내용 |
|---|---|
| `errors.jsonl` | 오류와 시도 기록 |
| `cases.md` | 사람이 읽는 케이스 목록 표 |
| `cases/<case_id>/case.json` | 스크립트 버전마다 성공과 실패 횟수, 쓰인 프로젝트 |
| `cases/<case_id>/fix_v<N>.py` | 수정 스크립트 |

`sbmig kb cases list`로 케이스 목록을, `sbmig kb cases show <case_id>`로 스크립트를 봅니다. 잘못된 스크립트는 `sbmig kb cases retire <case_id> <버전 번호>`로 다시 쓰이지 않게 합니다. `sbmig kb validate`는 KB 파일의 형식을 검사합니다.

### LLM을 부르는 곳과 답을 검사하는 순서
sbmig는 수정 스크립트, 구조 검토, 프레임워크 클래스 다시 쓰기, XML 빈 옮기기, 지원 종료 라이브러리 고치기, 메이저 버전을 올린 뒤 운영자가 확인할 일 쓰기에서 LLM을 부릅니다. 받은 수정 스크립트는 아래 순서로 검사합니다.

1. 답을 `<analysis>`, `<edits>` 같은 태그별로 나눠 읽습니다(`sbmig/fix/script_protocol.py`).
2. 스크립트를 돌리기 전에 코드를 검사합니다. 허용하지 않은 import나 `open`, `exec`, `eval`이 있으면 돌리지 않습니다(`sbmig/script/check.py`).
3. 별도 프로세스에서 돌립니다. 파일은 `sbmig/script/api.py`의 함수로만 고칩니다. 프로젝트 폴더 밖, `.git/`, `target/`, `.mvn/`에는 쓰지 못합니다(`sbmig/script/harness.py`).
4. 다시 빌드해서 오류가 줄었는지 봅니다.

LLM의 실수를 막는 검사이고, 일부러 만든 악성 코드는 막지 못합니다.

더 읽기: [케이스, 스크립트, KB](../../agent-doc/04-cases-scripts-kb.md), [LLM 연결과 프롬프트](../../agent-doc/05-llm-gateway-and-prompts.md), [함수가 불리는 순서](../workflow/02b-migration-fix-loop.md)

## 7. 사내 프레임워크 프로젝트
사내 프레임워크로 만든 프로젝트는 아래 세 방법 가운데 하나로 이관합니다.

| 방법 | 값 | 결과 | 5절의 단계와 다른 점 | 문서 |
|---|---|---|---|---|
| 줄인 범위 | `reduced` | 폴더 구조와 프레임워크 버전은 그대로 두고, JDK 21과 jakarta 레시피만 적용 | 빌드를 한 번만 합니다. 재구성, 구조 검토, 수정 루프가 없습니다 | [13](../../agent-doc/13-framework-projects.md) |
| 전환 | `convert` | 사내 프레임워크가 빠진 새 Spring Boot 프로젝트 | 접수에서 새 프로젝트를 만들고, 그 뒤는 5절과 같습니다 | [15](../../agent-doc/15-framework-conversion.md), [21](../../agent-doc/21-framework-port.md) |
| 업그레이드 | `upgrade` | 같은 프로젝트에서 사내 프레임워크를 Spring Boot용 버전으로 올림 | 자동 변환 뒤에 프레임워크 버전을 올리는 단계가 있습니다. 재구성과 구조 검토는 없고 수정 루프는 있습니다 | [16](../../agent-doc/16-framework-upgrade.md) |

요청자가 화면에서 방법을 고르고, 명령에서는 `--framework-mode`로 줍니다. 고르지 않으면 서버 설정 `framework.mode`를 따르고, 기본값은 `upgrade`입니다. 고르지 않은 실행은 `upgrade.enabled`가 꺼져 있거나, `upgrade.min_version`이 비어 있거나, 프레임워크 이름을 알 수 없으면 줄인 범위로 돕니다. 이름은 `framework.name`에서 읽고, 비어 있으면 `framework.artifacts`에서 만듭니다.

> **주의** 줄인 범위와 업그레이드 실행은 변환이 끝났으면 빌드가 실패해도 화면에 「완료」로 나옵니다. 빌드가 통과했는지는 결과 줄(9절)의 종료 코드와 `build=`에서 확인하세요.

| 업그레이드에서 자주 고치는 주제 | sbmig가 하는 일이나 프로젝트의 모양 | 문서 |
|---|---|---|
| 레이아웃 정규화 | 모듈 폴더 밖에 있는 소스를 이관 전에 모듈 안으로 옮깁니다 | [워크플로 03](../workflow/03-migration-framework.md) |
| 묶이지 않은 pom | 어느 `<modules>`에도 없는 배치 모듈을 함께 바꿀지 `intake.parent_linked_poms`로 정합니다 | [35](../../agent-doc/35-unlisted-poms.md) |
| 프로필 안의 모듈 | 모듈 목록이 pom의 `<profiles>` 안에만 있는 프로젝트입니다 | [27](../../agent-doc/27-profile-modules.md) |
| classifier와 groupId | 프레임워크 새 버전에 그 classifier의 jar가 없거나, 같은 프레임워크를 다른 groupId로 선언한 프로젝트입니다 | [29](../../agent-doc/29-classifier-unread-pom-copies.md), [30](../../agent-doc/30-framework-group-id-mvn-guard.md) |
| javax 라이브러리 표 | 라이브러리의 Jakarta 빌드를 찾거나 회사 표에 적습니다 | [32](../../agent-doc/32-javax-library-table.md) |
| XML 빈을 Java로 | Java 형태가 정해진 요소는 규칙으로, 나머지 빈은 LLM으로 옮깁니다 | [26](../../agent-doc/26-xml-beans-to-java.md), [34](../../agent-doc/34-xml-elements-by-rule.md) |
| 트랜잭션 | 트랜잭션 매니저가 둘 이상이면 XML의 트랜잭션 선언을 고치지 않습니다 | [25](../../agent-doc/25-framework-upgrade-transactions.md) |
| web.xml과 JSP | 필터와 리스너 등록, JSP 폴더를 Spring Boot에서 쓰이게 옮깁니다 | [19](../../agent-doc/19-web-registrations-and-jsp.md) |

업그레이드 코드는 `sbmig/fwupgrade/pipeline.py`와 `sbmig/loop/upgrade.py`, 전환 코드는 `sbmig/fwconvert/pipeline.py`와 `sbmig/loop/convert.py`에 있습니다. 저장소의 테스트는 진짜 프레임워크 대신, 그것을 흉내 낸 작은 라이브러리(대역 라이브러리, `fixtures/libs/`)를 씁니다.

## 8. 취약점 조치
조치는 pom에서 라이브러리 버전만 바꿉니다. 다른 라이브러리가 끌고 온 라이브러리는 `<dependencyManagement>`에 버전을 적습니다. 올린 버전 때문에 빌드가 실패하면 수정 루프가 작업 복사본에서 소스를 고칩니다. 시작하는 방법은 세 가지입니다.

| 시작 | 언제 | 코드 |
|---|---|---|
| 이관 뒤 | `remediation.after_migration`이 켜져 있고 이관이 성공했을 때. 줄인 범위와 업그레이드 실행은 빌드가 실패해도 합니다. 코드 기본값은 꺼짐, 배포 매니페스트는 켜짐입니다. IVAS 접속 값이 없으면 건너뜁니다 | `sbmig/remediations/chain.py`의 `run_after_migration` |
| 취약점 해결만 | 화면이나 `--flow remediation`으로 골랐을 때 | `sbmig/remediations/chain.py`의 `run_only` |
| API | `POST /api/remediations`를 불렀을 때. 웹 프로세스가 직접 실행합니다. `in-process` 방식이고 `remediation.trusted_projects`를 켰을 때만 됩니다. 클러스터의 `k8s-job` 방식에서는 거절합니다 | `sbmig/remediations/api.py` |

```flow
기준 빌드 | 고치기 전 프로젝트가 빌드되는지 봅니다 | sbmig/remediations/graph.py
기준 검사 | 고치기 전 프로젝트의 ZIP을 IVAS에 보내 취약점 목록을 받습니다. 이관 뒤의 조치면 이관이 끝난 프로젝트입니다 | sbmig/remediations/ivas.py
라이브러리 목록 | 취약한 라이브러리마다 어느 pom의 어느 줄이 버전을 정하는지 찾습니다 | sbmig/remediations/inventory.py
계획 | 올릴 버전과 고칠 pom을 정합니다 | sbmig/remediations/planner.py
적용 | 계획대로 pom의 버전을 바꿉니다 | sbmig/remediations/apply.py
빌드 | 다시 빌드하고, 실패하면 수정 루프를 돌립니다 | sbmig/remediations/fixer.py
결과 ZIP 만들기 | 고친 프로젝트를 delivery/result.zip으로 묶습니다 | sbmig/remediations/graph.py
재검사 | 그 ZIP을 IVAS에 올려 다시 검사합니다 | sbmig/remediations/ivas.py
평가 | 취약점이 남았으면 라이브러리 목록부터 다시 합니다(횟수 한도 remediation.max_rounds) | sbmig/remediations/graph.py
보고서 | 고친 라이브러리와 남은 취약점을 적습니다 | sbmig/remediations/report.py
```

### 끝난 상태와 다시 시작하는 법
조치의 상태는 `remediation/state.json`에 있습니다. `SUCCEEDED`(완료), `INCOMPLETE`(일부만 조치), `FAILED`(실패)는 끝난 것입니다. `STOPPED`와 `INTERRUPTED`는 중간에 멈춘 것입니다. `AWAITING_CONFIRMATION`은 ZIP이 IVAS에 올라갔는지 알 수 없어 멈춘 것이니, IVAS에 분석이 있는지 먼저 확인합니다. 멈춘 조치는 자동으로 이어지지 않고, 화면에도 이어서 하는 버튼이 없습니다. 운영 담당이 `POST /api/remediations/{id}/resume`를 부르면 `state.json`에 적힌 다음 단계부터 돕니다. `AWAITING_CONFIRMATION`이면 본문에 값을 넣어야 합니다. IVAS에 분석이 없으면 `{"confirm": "reupload"}`를, 있으면 `{"confirm": "receipt", "project_id": "...", "analysis_id": "..."}`를 보냅니다.

### 버전을 고르는 법
IVAS가 알려 준 안전한 버전을 모두 만족하는 것 가운데, 승인된 저장소에 실제로 있는 가장 낮은 버전을 씁니다. 메이저가 같은 버전이 먼저입니다. 모두 만족하는 버전이 없으면 취약점을 가장 많이 해결하는 버전을 쓰고 남는 취약점을 보고서에 적습니다. IVAS가 버전을 알려 주지 않으면 `remediation.policy.no_hint_target`을 따릅니다. 기본값 `same_major`는 메이저가 같은 버전으로만 올립니다. 사내 라이브러리는 올리지 않고, 담당자가 확인할 항목으로 보고서에 적습니다.

> **주의** `scan_incomplete`는 검사 결과를 다 받지 못했다는 뜻입니다. 취약점 0건으로 읽지 마세요.

이관 뒤의 조치는 이관의 성공 여부와 종료 코드를 바꾸지 않습니다. 취약점 해결만 한 실행은 조치 결과로 종료 코드를 정합니다.

더 읽기: [조치 전체](../../agent-doc/11-remediations.md), [조치 보고서](../../agent-doc/12-remediation-report.md), [버전 고르기](../../agent-doc/20-remediation-versions.md), [`scan_incomplete`](../../agent-doc/28-ivas-scan-incomplete.md), [함수가 불리는 순서](../workflow/04-remediation.md)

## 9. 실행 결과를 읽는 법
### 결과 줄
실행이 끝날 때 `sbmig.log` 끝에 아래 한 줄을 씁니다. 문제를 전달받을 때 이 줄부터 달라고 하세요.

```text
SBMIG-RESULT run=... exit=2 build=FAIL unresolved=0 blocked=10 open=0 resolved=8 llm=4 attn=... review=...
```

| 종료 코드 | 뜻 |
|---|---|
| 0 | 마지막 빌드가 통과했고 차단된 것이 없습니다 |
| 2 | 끝까지 돌았지만 오류나 차단이 남았습니다. 빌드는 통과했어도 재구성이 실패했으면 2입니다. 결과 줄이 없으면 명령 인자가 틀렸거나 회사 설정 파일이 빠진 것입니다 |
| 3 | 받지 않는 프로젝트이거나, 환경 문제(Maven, JDK, 저장소), 중단 요청, 실행 중 예외로 멈췄습니다 |
| 1 | 예외를 잡아 보고서를 쓰는 `Orchestrator._run_guard` 밖에서 예외가 났습니다 |

`unresolved`에는 차단된 오류가 들어 있지 않으니 `blocked`와 함께 봅니다. `attn=`에는 먼저 볼 것을 중요한 순서로 적습니다. `infra:`로 시작하면 코드보다 LLM, Maven, 저장소 연결을 먼저 봅니다. 줄인 범위와 업그레이드 실행에는 `scope=`, 「취약점 해결」 실행에는 `flow=`, 조치를 했거나 건너뛴 실행에는 `remediation=`이 줄 끝에 붙습니다. 이관이 실패해 조치까지 가지 않은 실행에는 `remediation=`이 없습니다.

### 실행 폴더
PC의 웹 실행은 `out/web/<실행 id>/`, 명령으로 돌린 실행은 `out/<실행 id>/`, 클러스터는 `/data/out/<실행 id>/`에 있습니다.

| 파일 | 언제 보나 |
|---|---|
| `report.md`, `report.json` | 항상 먼저. 「확인해 주세요」부터 읽습니다 |
| `errors.md`, `errors.jsonl` | 오류마다 무엇을 시도했는지 볼 때 |
| `sbmig.log` | sbmig가 한 일을 시간 순서로 볼 때 |
| `journal.jsonl` | sbmig가 왜 그 스크립트나 단계를 골랐는지 볼 때 |
| `logs/` | Maven과 OpenRewrite의 출력을 볼 때. 파일 이름의 번호가 돌린 순서입니다 |
| `profile.json`, `plan.json` | 프로젝트를 잘못 분류한 것 같을 때 |
| `project/` | sbmig가 고친 프로젝트를 볼 때. git 저장소입니다 |
| `changes.patch`, `result.zip` | 원본과 달라진 줄을 볼 때, 요청자에게 줄 ZIP이 필요할 때 |
| `remediation/` | 조치의 `state.json`, 로그, 보고서를 볼 때 |
| `llm-NNNN.json` | LLM 요청과 답. `llm.record_dir`(환경 변수 `LLM_RECORD_DIR`)을 설정했을 때만, 실행 폴더가 아니라 그 폴더에 남습니다 |

### 진단하는 순서
1. 결과 줄의 `exit`, `build`, `attn`을 봅니다.
2. `report.md`의 「확인해 주세요」, 「해결하지 못한 오류」, 「진행하지 않은 항목」을 읽습니다(`report.language: ko`의 제목). 기본값 `en`이면 영어 진단용 보고서가 나오고 제목은 `Handover`, `Error list`, `Blocked`입니다.
3. `errors.md`에서 그 오류의 시도 목록을 봅니다.
4. `journal.jsonl`에서 `decision`, `attempt_scored`, `revert` 이벤트를 찾습니다.
5. `logs/`에서 번호가 가장 큰 빌드 로그의 `[ERROR]` 줄을 읽습니다.
6. `project/`에서 `git log --oneline`으로 어떤 시도가 남았고 어떤 시도를 되돌렸는지 봅니다.
7. LLM 기록(`llm-NNNN.json`)에서 오류를 고치는 데 필요한 소스와 라이브러리 정보가 프롬프트에 있었는지 봅니다.
8. 원인을 넷 중 하나로 정합니다. 프롬프트에 정보가 빠졌다, LLM이 같은 답을 되풀이했다, 프로젝트 안에서 고칠 수 없다, sbmig의 버그다.

### 멈춘 것처럼 보일 때
Maven 빌드나 LLM 요청이 오래 걸리면 sbmig가 로그에 `still running`, `still in flight` 줄을 되풀이해서 씁니다. 그 줄도 없으면 실행 폴더에 `dump-threads`라는 빈 파일을 만드세요. 몇 초 안에 스레드마다 실행 중인 코드 위치를 적은 `threads-` 파일이 생깁니다.

### script.md
저장소 루트의 `script.md`에는 실행 폴더의 내용을 확인하는 PowerShell 명령이 있습니다. 명령은 uvicorn을 실행하는 폴더에서 치고, `<실행 폴더>` 자리에 실행 폴더 이름을 넣습니다. 회사 PC의 로그 파일은 옮기기 어려워 이 출력만 받습니다. 수정 루프가 일찍 끝난 이유는 11번, Java로 옮기지 못한 XML 빈은 15번, 「내부 오류로 멈췄습니다」는 16번, 오래 걸린 자동 변환은 17번입니다.

더 읽기: [저널 이벤트, 플래그, 차단 사유 전체](../../agent-doc/03-run-debug-and-logs.md)

## 10. 코드에서 어디를 먼저 볼지
### 패키지
| 폴더 | 하는 일 |
|---|---|
| `sbmig/graph/`, `sbmig/loop/` | 단계를 순서대로 부르기, 각 단계의 본문(`orchestrator.py`)과 수정 루프(`fixloop.py`) |
| `sbmig/analyze/` | 접수와 분석에서 pom, 소스, web.xml, 프로젝트에 든 jar 읽기 |
| `sbmig/plan/`, `sbmig/rewrite/` | 단계와 레시피 정하기, OpenRewrite 실행과 재시도 |
| `sbmig/restructure/`, `sbmig/review/` | 회사 모듈 구조로 바꾸기, 레이아웃 정규화, 버전 표기 지우기, LLM 구조 검토 |
| `sbmig/build/`, `sbmig/triage/` | Maven 실행, 로그 읽기, 저장소 버전 조회, 오류 묶기와 다음 시도 정하기 |
| `sbmig/fix/`, `sbmig/llm/`, `sbmig/script/` | LLM 연결, 프롬프트, 답 읽기, 수정 스크립트 검사와 실행 |
| `sbmig/errors/`, `sbmig/kb/` | 케이스와 오류 기록을 KB 파일에 읽고 쓰기 |
| `sbmig/fwconvert/`, `sbmig/port/`, `sbmig/fwupgrade/` | 사내 프레임워크 전환(앞의 둘)과 업그레이드 |
| `sbmig/beanjava/` | XML 빈을 Java 설정 클래스로 옮기기 |
| `sbmig/remediations/`, `sbmig/advisory/` | 취약점 조치, 지원이 끝난 라이브러리를 찾아 보고서에 안내하기 |
| `sbmig/report/` | 보고서, 보고서의 한국어 문장, 결과 줄 쓰기 |
| `sbmig/web/` | 웹 화면, Job 만들기, 관리자 페이지, SSO |
| `sbmig/fleet/` | 여러 프로젝트를 차례로 돌리는 `sbmig fleet` 명령 |
| `sbmig/core/` | 함께 쓰는 데이터 클래스, 설정 읽기, 실행 폴더 만들기 |

### 매우 큰 파일
아래 파일은 [코드맵](../workflow/codemap.html)이나 호출 표에서 함수를 찾아 그 함수만 읽습니다.

- 9,000줄 이상: `sbmig/loop/orchestrator.py`(약 9,700), `sbmig/loop/fixloop.py`(약 9,500)
- 5,000줄 이상: `sbmig/restructure/restructurer.py`(약 7,500), `sbmig/report/markdown.py`(약 5,300), `sbmig/report/i18n.py`(약 5,200)
- 3,500줄 이상: `sbmig/remediations/graph.py`(약 4,300), `sbmig/report/guide_ko.py`(약 4,000), `sbmig/web/runs.py`(약 3,700)

### 먼저 읽을 파일 열 개
1. `sbmig/graph/engine.py`: 단계를 부르는 순서가 있습니다. 약 500줄로 짧습니다.
2. `sbmig/core/models.py`: 보고서, 오류, 시도, 계획을 담는 클래스가 있습니다.
3. `sbmig/loop/orchestrator.py`: 「전체 진행」은 `step_intake`, `step_analyze`, `step_plan`, `step_phase`, `step_finish`를 순서대로 부릅니다. `step_remediation`은 「취약점 해결」 실행만 부릅니다. `step_phase` 안의 단계는 `_step_rewrite`, `_step_restructure`, `_step_review`, `_step_verify`, `_step_framework_upgrade`입니다. 이 함수들과 `_finalize`만 읽습니다.
4. `sbmig/plan/planner.py`: 프로젝트 종류마다 어떤 단계와 레시피를 넣는지 정합니다.
5. `sbmig/triage/scripts.py`: 재사용, 보강, 새로 쓰기를 고르는 규칙입니다.
6. `sbmig/loop/fixloop.py`: `_fix_round`(라운드 하나), `_handle_case`(케이스 하나), `_score`(빌드 결과로 시도를 평가)만 읽습니다.
7. `sbmig/script/api.py`: LLM이 쓴 스크립트가 부를 수 있는 함수가 모두 있습니다.
8. `sbmig/web/runs.py`: `start_file`, `_create_job`, `_watch_job`, `recover`를 읽습니다. 업로드를 받아 Job을 만들고 지켜보는 함수입니다.
9. `sbmig/remediations/chain.py`: 이관이 끝난 뒤 조치를 시작합니다. 조치 코드는 여기서부터 읽습니다.
10. `config/default.yml`: 모든 설정 키와 한국어 설명이 있습니다.

### 하려는 일마다 볼 파일
| 하려는 일 | 파일 |
|---|---|
| 받지 않을 프로젝트의 조건 바꾸기 | `sbmig/loop/orchestrator.py`의 `_check_build_tool`, `sbmig/analyze/struts1.py`, `sbmig/analyze/adf.py` |
| 레시피 더하거나 빼기 | `knowledge/recipes/catalog.yml`, `sbmig/plan/planner.py` |
| 모듈 구조 규칙 바꾸기 | `sbmig/restructure/restructurer.py`, 설정 `layout` |
| 빌드 오류를 잘못 묶을 때 | `sbmig/build/log_parser.py`, `sbmig/build/signatures.py` |
| LLM 프롬프트와 LLM 연결 바꾸기 | `sbmig/fix/prompts/script_system_v1.md`, `sbmig/fix/prompts/script_user_v1.md.j2`, `sbmig/fix/company.py` |
| 라이브러리의 Jakarta 빌드 찾기 | `sbmig/build/jakarta_discovery.py`, `knowledge/libraries/jakarta_libraries.yml` |
| 요청자 보고서 문장 바꾸기 | `sbmig/report/guide_ko.py`, `sbmig/report/i18n.py` |
| 결과 줄과 종료 코드 바꾸기 | `sbmig/report/result_line.py` |
| 화면과 관리자 페이지 바꾸기 | `sbmig/web/static/agent.html`(메인 화면), `sbmig/web/app.py`, `sbmig/web/static/admin.html`, `sbmig/web/admin.py` |
| Job이 뜨지 않을 때 | `sbmig/web/k8s.py`, `sbmig/web/worker.py`, `deploy/k8s/81-web-job.template.yaml` |
| 올릴 버전 고르는 규칙 | `sbmig/remediations/planner.py` |

더 읽기: [폴더와 파일 표](../../agent-doc/01-repo-map.md)

## 11. 설정과 지식 데이터
### 설정을 읽는 순서
`sbmig/core/config.py`가 아래 순서로 읽고, 같은 키가 있으면 나중에 읽은 값을 씁니다.

1. `config/default.yml`
2. `--config`로 준 파일(회사 설정)
3. 환경 변수 `SBMIG_<섹션>__<키>`
4. 명령 인자(예: `--java-home`)

목록은 합치지 않고 통째로 바꾸므로, 회사 파일에 목록을 적을 때는 기본 항목도 다시 적습니다. `sbmig serve --config`에는 `config/` 안의 파일 이름만, `sbmig run --config`에는 경로를 씁니다. 없는 파일은 건너뜁니다. `serve`는 로그에 경고를 남기지만 `run`은 알려 주지 않습니다. 회사 설정 파일을 빠뜨린 `run`은 `artifacts: Field required`라는 오류로 멈춥니다.

회사 설정 파일 `artifacts.yml`은 `config/artifacts.example.yml`을 같은 폴더에 복사해서 만듭니다. 부모 pom, 필수 라이브러리, 사내 프레임워크의 좌표를 적으므로 git에 올리지 않고, 배포할 때 이미지 안에 넣습니다.

### `knowledge/` 폴더의 규칙과 표
| 폴더 | 내용 |
|---|---|
| `knowledge/recipes/` | 쓰는 레시피의 목록. 레시피 id는 여기에만 적습니다 |
| `knowledge/libraries/` | 라이브러리 안내, Jakarta 빌드 표, jar 이름 표 |
| `knowledge/notes/` | LLM 프롬프트에 붙이는 주제별 설명 |
| `knowledge/config/` | web.xml, 외부 설정, 빌드 환경 오류를 알아보는 규칙 |
| `knowledge/fwconvert/`, `knowledge/fwupgrade/` | 사내 프레임워크 전환과 업그레이드 규칙 |
| `knowledge/kb/`, `knowledge/rewrite/` | KB에 쓰기 전에 가릴 값, 자동 변환 때 건너뛸 플러그인 속성 |

회사 라이브러리의 Jakarta 버전은 KB 폴더의 `libraries.yml`에, jar 파일 이름은 `jar_names.yml`에 한 줄씩 더합니다. 이미지를 다시 만들지 않아도 다음 실행부터 읽습니다([쓰는 법](../../agent-doc/32-javax-library-table.md)).

### 자주 바꾸는 설정 키
| 키 | 무엇을 정하나 |
|---|---|
| `artifacts.parent`, `artifacts.mandatory`, `artifacts.optional` | 회사 부모 pom과 사내 라이브러리 |
| `layout` 섹션 | 모듈 이름과 나누는 방식 |
| `framework.artifacts`, `framework.name`, `framework.mode` | 사내 프레임워크를 알아보는 아티팩트 아이디, 화면에 보일 이름, 기본 처리 방법 |
| `upgrade.version`, `upgrade.min_version`, `upgrade.group_id` | 올릴 프레임워크 버전(비우면 저장소의 최신 릴리스), Spring Boot를 지원하기 시작한 첫 버전, 공식 groupId |
| `framework.min_supported_version` | 이보다 낮은 프레임워크 버전의 프로젝트는 받지 않습니다 |
| `build.java_home`, `build.asis_java_home`, `build.settings_file` | JDK와 Maven 설정 |
| `llm` 섹션 | LLM 종류, 시간 한도, 기록 폴더 |
| `loop.max_total_minutes`, `script.max_llm_tries_per_case` | 수정 루프의 한도 |
| `remediation` 섹션 | 조치를 켤지, 몇 번 반복할지, 승인되지 않은 저장소를 선언한 프로젝트를 거절할지 |
| `kb.dir` | KB 폴더 |

> **참고** 사내 프레임워크의 실제 이름과 버전은 `artifacts.yml`에만 있습니다. 저장소에는 `example-fw-core` 같은 자리표시자만 있습니다.

더 읽기: [설정 키 설명](../../agent-doc/07-config-and-knowledge.md), `config/default.yml`의 주석

## 12. 개발하는 법
### 준비
Python 3.10 이상, JDK 21, Maven 3.9, git을 설치합니다. e2e(실제 Maven으로 픽스처를 끝까지 돌리는 시험)에는 JDK 8도 필요합니다.

```bash
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
cp config/artifacts.example.yml config/artifacts.yml
cp .env.example .env
```

복사한 `artifacts.yml`에는 자리표시자만 있어서 이대로는 회사 프로젝트가 빌드되지 않습니다. 실제 파일을 받는 곳은 17절에 있습니다. Windows에서는 `source .venv/bin/activate` 대신 `.venv\Scripts\Activate.ps1`을 씁니다. `.env`에는 LLM 주소와 키를 적고, 이 파일은 커밋하지 않습니다. `sbmig llm-probe`로 LLM에, `sbmig repo-probe`로 Maven 저장소에 연결되는지 확인합니다.

### 테스트
```bash
python -m pytest tests/web -q        # 고친 코드의 테스트 폴더만
python -m pytest tests/docs -q       # 문서를 고쳤을 때
python -m pytest tests/fixtures -q   # 픽스처를 고쳤을 때
python -m pytest -q -n 4             # 전체. 올리기 전에 한 번
# e2e로 픽스처 몇 개
JAVA21_HOME=<JDK 21 폴더> JAVA8_HOME=<JDK 8 폴더> scripts/e2e.sh --only pure-java,boot3
```

e2e 명령에는 JDK 폴더를 꼭 함께 줍니다. 주지 않으면 스크립트에 적힌 다른 PC의 경로를 씁니다. 그러면 JDK가 아니라 Maven 문제처럼 보이는 오류(예: `'mvn' is not runnable`)로 멈춥니다. `.env`에 적은 JDK 폴더는 이 스크립트가 쓰지 않습니다.

전체 테스트는 2만 2천여 개이고 병렬 4로 13분쯤 걸립니다. 개발 장비에서 잰 값입니다. e2e 전체는 픽스처 90여 개를 돌리고 네트워크가 필요합니다. e2e는 실제 LLM 대신 픽스처에 녹화된 답을 쓰고, 결과를 `out/e2e/summary.md`에 씁니다. 로컬 e2e와 17절 2일차 실행의 KB도 `out/e2e/` 아래에 있습니다(기본은 `out/e2e/kb`). `out/`을 지우면 그 KB와 PC의 실행 폴더도 지워집니다.

### 코드 하나를 고칠 때의 순서
```flow
함수 찾기 | 코드맵이나 호출 표에서 고칠 함수를 찾습니다 | docs/workflow
계약 읽기 | 기능 이름이나 설정 키로 검색해 그 기능이 지켜야 하는 규칙을 읽습니다 | docs/INTERFACES.md
픽스처 | 지금 픽스처에 없는 프로젝트 모양이면 새 픽스처를 만듭니다 | fixtures/projects
코드 | 코드를 고칩니다. 새 설정 키는 두 파일에 함께 넣습니다 | sbmig/core/config.py, config/default.yml
테스트 | 단위 테스트를 더하고 그 테스트 폴더를 돌립니다 | tests
문서 | 바뀐 동작을 문서에 적습니다 | agent-doc, docs/workflow
코드맵 | 호출 표를 고쳤으면 코드맵을 다시 만듭니다 | scripts/codemap/build_codemap.py
전체 확인 | 전체 테스트를 한 번 돌리고 올립니다 | tests
```

### 코드와 문서를 고칠 때 지킬 규칙
- `sbmig/`의 설명 주석은 한국어로 먼저 씁니다(`docs/v2/CODE-COMMENTS-KO.md`). 테스트가 검사합니다.
- `ruff check`는 고친 파일에만 돌립니다. 저장소 전체를 자동 수정하지 않습니다.
- 테스트와 데모는 `out/` 아래에만 쓰고, 저장소의 `kb-v2/`에는 쓰지 않습니다.
- 계약을 바꾸면 `docs/INTERFACES.md`에, 끝낸 일과 남은 일은 `docs/PLAN.md`에 적습니다.
- 작업 브랜치는 `flow-v2`입니다.
- 새 픽스처에는 `README.md`, `expected.json`, `sbmig.e2e.yml`이 있어야 하고, `fixtures/projects/README.md`와 `tests/fixtures/test_fixture_projects.py`에도 더합니다.

더 읽기: [개발 규칙과 테스트](../../agent-doc/08-dev-conventions-and-tests.md)

## 13. 배포와 운영
### 이미지는 두 개이고 항상 같이 올립니다
| 이미지 | 만드는 파일 | 들어 있는 것 |
|---|---|---|
| 웹 | `deploy/docker/Dockerfile.web` | Python, 앱 코드, PostgreSQL |
| 빌드 | `deploy/docker/Dockerfile.build` | Python, 앱 코드, JDK 21, JDK 8, Maven, git |

```flow
틀 채우기 | 빌드 Job 틀의 CHANGE_ME 값을 먼저 채웁니다. 웹 파드가 이미지 안의 이 파일을 읽습니다 | deploy/k8s/81-web-job.template.yaml
이미지 만들기 | 같은 체크아웃, 같은 인자로 두 이미지를 만듭니다 | deploy/docker
버전 비교 | 두 이미지에서 sbmig version을 돌려 같은 값인지 봅니다 | deploy/README.md
올리기 | 두 이미지를 모두 이미지 저장소에 올립니다 | deploy/README.md
웹 파드 재시작 | 웹 파드를 다시 시작해 새 이미지를 받게 합니다 | deploy/k8s/40-deployment.yaml
확인 | 화면 맨 아래의 버전 줄을 봅니다 | sbmig/web/contract.py
```

명령은 `deploy/README.md` 1절에 있습니다. 재시작은 `kubectl -n agent rollout restart deploy/sbmig`입니다.

두 이미지의 버전이 다르면 올리지 마세요. 빌드 파드가 웹 파드와 버전을 비교해서, 다르면 모든 실행을 종료 코드 3으로 끝냅니다. 코드가 회사 저장소의 하위 폴더에 있을 때 더 줄 빌드 인자도 같은 절에 있습니다.

### 바꾼 파일마다 할 일
| 바꾼 것 | 할 일 |
|---|---|
| `sbmig/`, `knowledge/`, `config/`, 회사 설정 파일 | 두 이미지를 다시 만들어 올리고 웹 파드 재시작 |
| `deploy/k8s/20-configmap.yaml`, Secret 값 | `kubectl apply` 뒤 웹 파드 재시작 |
| `deploy/k8s/40-deployment.yaml` | `kubectl apply` |
| `deploy/k8s/81-web-job.template.yaml` | 이미지를 다시 만들어 올리고 웹 파드 재시작 |
| KB의 `libraries.yml`, `jar_names.yml` | 파일만 고칩니다. 다음 실행이 읽습니다 |

ConfigMap에 새로 넣은 환경 변수는 `81-web-job.template.yaml`에도 한 줄을 더해야 빌드 파드가 받습니다. 비밀값의 예시는 `deploy/k8s/30-secret.example.yaml`, 환경 변수 전체 표는 `deploy/ENV.md`입니다.

### 운영하면서 할 일
- **PC에 설치한 sbmig**: `git pull`을 하고 `sbmig serve`를 다시 시작합니다. 의존성이 바뀌었으면 설치 명령도 돌립니다.
- **디스크**: sbmig는 오래된 실행 폴더를 자동으로 지우지 않습니다. 남은 공간이 `fleet.min_free_gb`보다 적으면 업로드를 HTTP 507로 거절합니다. `sbmig clean --out <실행 폴더들이 있는 폴더>`는 끝난 실행의 프로젝트 복사본, PC 웹 실행의 업로드, LLM 기록을 지웁니다. 끝난 실행 전부에서 지우니 `--older-than <일수>`를 주고, `--dry-run`으로 지울 것을 먼저 봅니다.

처음 배포할 때는 `deploy/CHECKLIST.md`를 위에서부터 따라 합니다.

더 읽기: [증상마다 확인할 것](../../agent-doc/09-deploy-and-ops.md), [SSO 설정과 문제 확인](../../agent-doc/22-web-sso.md)

## 14. 주의할 곳
1. **회사 값은 코드에 쓰지 않습니다.** 좌표, 호스트, 프레임워크 이름은 `artifacts.yml`, ConfigMap, KB 폴더의 회사 표(`libraries.yml`, `jar_names.yml`)에만 둡니다. 예시에는 `com.example`과 `CHANGE_ME_*`를 씁니다. 비밀값은 Secret에만 두고 LLM 키는 환경 변수에서만 읽습니다.
2. **`sbmig/`를 바꾸면 이미지 두 개를 모두 올리고 웹 파드를 다시 시작합니다.** 이유는 13절에 있습니다.
3. **파드를 늘리거나 CPU 요청, 한도를 올리기 전에 인프라 담당과 이야기합니다.** vCPU 수만큼 라이선스 비용이 붙습니다. 가능하면 이미 있는 파드에 컨테이너를 더합니다.
4. **빌드 파드가 데이터베이스를 쓰게 만들지 않습니다.** 데이터베이스는 웹 파드 안에서만 접속할 수 있습니다.
5. **파일 하나를 바꾸지 못했다고 단계 전체를 되돌리게 만들지 않습니다.** 변환이 끝난 실행을 보고서에 실패처럼 쓰지도 않습니다. 그렇게 하면 요청자가 쓸 수 있는 결과까지 버리게 됩니다.
6. **라이브러리를 groupId로 찾지 않습니다.** 회사 저장소에는 같은 artifactId가 수십 개의 groupId 아래 있습니다. 검색 결과는 순위를 매긴 다음에 개수를 줄입니다. 먼저 줄이면 맞는 후보가 빠집니다.
7. **버전을 추측하거나 코드에 직접 적지 않습니다.** 저장소 조회, 올린 프로젝트의 effective pom(부모에게 물려받은 값까지 합친 최종 pom), `knowledge/` 표에서 읽습니다. 저장소에 없는 버전을 쓰면 빌드가 실패합니다.
8. **`sbmig/loop/orchestrator.py`에서 단계 순서를 바꿀 때 조심합니다.** 단계 순서를 바꾸면 저널에 적히는 순서와 보고서의 내용도 달라집니다. 코드맵에서 그 함수의 앞뒤 호출을 먼저 봅니다.
9. **문서를 고치면 `tests/docs`를 돌립니다.** 문서에 적은 경로가 저장소에 있는지 검사합니다. `agent-doc/` 파일은 하나에 350줄, 30KB를 넘으면 테스트가 실패합니다.
10. **전체 테스트에서 떨어진 파일은 한 번 더 따로 돌려 봅니다.** 장비가 바쁘면 가끔 떨어지는 테스트가 있습니다. 다시 돌려도 떨어지면 그때 원인을 찾습니다.
11. **픽스처를 고치면 그 픽스처의 `expected.json`을 맞추고 `tests/fixtures`를 돌립니다.** 여러 테스트가 같은 픽스처를 쓰므로, 새 시나리오에는 새 픽스처를 만듭니다.
12. **LLM이 쓴 스크립트를 거절하는 규칙(`sbmig/script/check.py`, `sbmig/script/api.py`)은 생긴 이유를 `docs/PLAN.md`에서 확인하기 전에는 없애지 않습니다.**
13. **현업이 정한 기본값은 현업에 확인하고 바꿉니다.** `remediation.after_failed_build`, `remediation.foreign_repository`, `intake.parent_linked_poms`입니다. 이유는 `docs/PLAN.md`와 `docs/INTERFACES.md`에서 키 이름으로 찾습니다.
14. **코드는 Windows PC와 리눅스 파드에서 모두 돌아야 합니다.** 경로 구분자(`\`와 `/`)와 파일 인코딩을 확인합니다. 올라오는 JSP, pom, `.gitignore`는 UTF-8이 아닐 수 있고, UTF-8로만 읽던 코드에서 실행이 멈춘 적이 있습니다.
15. **개인 정보를 남기지 않습니다.** 사번, 이름, SSO 토큰은 여러 사람이 내려받는 실행 폴더, 로그, 저널, 보고서에 쓰지 않습니다.
16. **요청자가 보는 문장에 설정 이름과 서버 경로를 쓰지 않습니다.** 요청자는 그것을 고칠 수 없습니다. 보고서에 영어 문장을 새로 만들면 `sbmig/report/i18n.py`에 한국어 문장도 넣습니다. 빠뜨리면 영어 문장이 그대로 나갑니다.
17. **화면 스크립트에서 서버나 보고서의 글자를 `innerHTML`에 넣지 않습니다.** 올린 프로젝트의 글자가 보고서에 섞여 있어서, `<img onerror=...>` 같은 글자가 있으면 그 안의 스크립트가 브라우저에서 실행됩니다.

## 15. 알려진 한계와 미뤄 둔 결정
| 무엇 | 지금 상태 | 적힌 곳 |
|---|---|---|
| 애플리케이션을 띄웠을 때의 오류 | 띄워 보지 않으므로 빌드 통과까지만 확인합니다 | [00](../../agent-doc/00-what-sbmig-is.md) |
| 진짜 사내 프레임워크로 시험 | 저장소의 테스트는 7절의 대역 라이브러리만 씁니다 | [16](../../agent-doc/16-framework-upgrade.md) |
| 원인이 다른 오류가 한 케이스가 됨 | 프로젝트 자체 클래스의 메서드나 변수를 못 찾는 오류와 문법 오류는 이름과 오류 문구만으로 묶습니다 | [10](../../agent-doc/10-open-items-and-history.md) 4절 |
| 케이스마다 LLM 세션 이어 쓰기 | `llm.case_thread`는 꺼져 있습니다. 회사 실행에서 토큰 비용을 재고 켤지 정합니다 | 위 10번 문서 4절 |
| 웹 파드 수 | 웹 파드가 둘 떠도 sbmig가 알아채지 못합니다. `replicas: 1`을 바꾸지 마세요 | 위 10번 문서 4절 |
| 쿠버네티스 API가 끊김 | 웹 파드가 API에 다시 연결할 때까지 대기 중인 실행이 시작되지 않습니다 | 위 10번 문서 4절 |
| MSA의 Boot가 아닌 WAR | 부모 pom만 바꾸고 모듈은 나누지 않습니다 | 위 10번 문서 4절 |
| 루트 pom이 있는데 어느 `<modules>`에도 없는 pom | 바꾸지 않고 보고서에 이름만 적습니다 | [35](../../agent-doc/35-unlisted-poms.md) |
| 모듈 하나인 Boot 앱 나누기 | `@Import`나 `spring.factories`로 하는 빈 스캔은 읽지 않습니다. 이 밖에도 있습니다 | [14](../../agent-doc/14-boot-single-module-split.md) 5절 |
| 전환 뒤 클래스 다시 쓰기 | 빌드 통과만 확인합니다. 동작이 같은지는 프로젝트 담당 팀이 확인합니다 | [21](../../agent-doc/21-framework-port.md) 10절 |
| SSO 실패 횟수 | 웹 파드 메모리에만 있어 재시작하면 지워집니다 | [22](../../agent-doc/22-web-sso.md) 9절 |
| Java로 옮기지 않는 XML 요소 | `tx:annotation-driven`, `context:property-placeholder`, `aop:config` 등입니다 | [34](../../agent-doc/34-xml-elements-by-rule.md) |
| Apache POI 3.x / 4.x를 5로 올리기 | 하지 않습니다. 빌드를 막지 않아 버전은 두고 보고서에 안내만 합니다. 레시피 `UpgradeApachePoi_5`는 지금 쓰는 레시피 묶음에 있지만 켜지 않았습니다. pom에 정식 의존성으로 선언된 POI에만 쓸 수 있습니다. `lib` 폴더의 jar를 `system` 범위로 선언한 프로젝트는 소스만 바뀌고 jar는 그대로라 빌드가 실패합니다. jar를 저장소 의존성으로 바꾸고 함께 있던 옛 jar(예: `xmlbeans`)를 지우는 단계가 먼저 필요합니다 | 이 문서 |
| 만들지 않기로 했거나 미룬 것 | EAR 파일은 만들지 않습니다(내장 톰캣으로 배포). 레이아웃 정규화에서 LLM 부르기, 다른 파드에서 데이터베이스에 접속하기는 미뤘습니다 | 이 문서 |

## 16. 인수 시점에 열려 있던 일
이 절만 특정 시점의 상태를 적었습니다. 하나씩 확인하고, 끝난 것은 지우세요.

### 회사 프로젝트로 다시 돌려 확인할 것
- 어느 `<modules>`에도 없지만 `<parent>`가 프로젝트 안의 pom인 배치 모듈이 함께 이관되는지(`intake.parent_linked_poms`), pom만 있는 폴더가 빠지는지.
- UTF-8이 아닌 `.gitignore`가 있어도 끝까지 도는지.
- XML 요소를 규칙으로 Java로 옮긴 결과가 맞는지. `script.md` 15번 명령으로 봅니다.
- 자동 변환이 10분쯤 걸린 실행의 원인. `script.md` 17번 명령으로 재시도한 줄이 있는지 봅니다.

### 결정이 필요한 것
- 업그레이드가 만드는 시작 클래스의 `scanBasePackages` 값을 바꿀지. 지금은 sbmig가 만든 클래스들의 패키지입니다.
- `AWAITING_CONFIRMATION`으로 멈춘 조치를 다시 시작하는 버튼을 메인 화면에 넣을지.
- 모듈 폴더 밖의 파일을 모듈 안으로 옮기지 못하면 실행을 멈추는 것(`normalize.on_failure: stop`)이 현업이 원하는 동작인지.
- 스크립트만 있는 배치 폴더와 WAR에 의존하는 EAR을 실행에서 뺄지. 지금은 함께 빌드합니다.
- `remediation.foreign_repository`를 회사 설정에서 `refuse`(승인되지 않은 저장소를 선언한 프로젝트의 조치를 거절)와 `ignore` 중 무엇으로 둘지.
- `SBMIG_WEB_ALLOWED_ORIGINS`의 `https://*`를 거절할지. 지금은 `*`처럼 출처 검사를 끕니다.
- 아무 코드도 부르지 않는 함수를 지울지.

### 다른 팀의 답을 기다리는 것
- **인프라**: 스토리지 클래스에 관한 답, 데이터베이스 볼륨이 기대한 경로로 붙는지, PVC를 누가 쓰는지.
- **IVAS 담당**: 같은 프로젝트 이름을 다시 등록할 수 있는지.
- **SSO 담당**: SSO 응답의 몇 번째 항목이 이름인지. 답을 받으면 `SBMIG_SSO_NAME_ITEM`에 넣습니다.
- **저장소 담당**: 회사 Maven 저장소의 제품과 버전. 이름 검색은 Nexus 3에서만 되고, 새 버전은 `*`로 시작하는 검색어를 거절합니다.

## 17. 첫 주에 읽고 해 볼 것
### 시작하기 전에 받아 둘 것
- **회사 설정 파일**: `artifacts.yml`. git에 없으니 인계자에게 받습니다.
- **`.env`에 넣을 값**: LLM 게이트웨이 주소와 키(`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`), IVAS 접속 값(`IVAS_BASE_URL`, `IVAS_USER_ID`, `IVAS_PASSWORD`).
- **클러스터 권한**: 네임스페이스 접근 권한과 이미지 저장소에 올릴 권한.
- **Maven**: 회사 Maven 저장소 접근 권한과 `settings.xml`.
- **관리자 페이지 비밀번호**: 운영 담당에게 받습니다.
- **KB**: PC와 클러스터의 KB 폴더 위치, 회사 표(`libraries.yml`, `jar_names.yml`)에 지금 들어 있는 내용.
- **배포 절차**: 코드를 회사 저장소에 올리는 브랜치, 검토 방법, 배포 승인.

### 1일차: 문서 읽기와 설치
1. 이 문서의 2~5절과 14절, [sbmig 소개](../../agent-doc/00-what-sbmig-is.md), `README.md`를 읽습니다.
2. 12절대로 설치하고 `sbmig version`과 `python -m pytest tests/docs -q`가 도는지 봅니다.
3. [codemap.html](../workflow/codemap.html)을 열고 `step_intake`를 찾아봅니다.

### 2일차: PC에서 한 번 돌려 보기
`fixtures/projects/pure-java`를 ZIP으로 만들어 화면에 올립니다. JDK 21, Maven, Maven Central에 연결되는 네트워크가 필요합니다.

```powershell
New-Item -ItemType Directory -Force out | Out-Null
Compress-Archive -Force -Path fixtures\projects\pure-java -DestinationPath out\pure-java.zip
$env:JAVA21_HOME = "<JDK 21 폴더>"
$env:SBMIG_REPORT__LANGUAGE = "ko"
sbmig serve --port 8765 --out out/web --config artifacts.local-e2e.yml
```

macOS나 리눅스에서는 마지막 줄만 같고 그 앞을 이렇게 바꿉니다.

```bash
mkdir -p out
(cd fixtures/projects && zip -r ../../out/pure-java.zip pure-java)
export JAVA21_HOME=<JDK 21 폴더>
export SBMIG_REPORT__LANGUAGE=ko
```

1. 브라우저에서 `http://127.0.0.1:8765`를 엽니다.
2. 「전체 진행」을 고르고 프로젝트명에 `first-run`을 적고 ZIP을 올립니다.
3. 단계 막대와 로그에 나오는 단계를 5절의 표에서 찾아봅니다.
4. 끝나면 `out/web/` 아래 `first-run`으로 시작하는 폴더를 9절의 순서로 읽습니다.

> **참고** 이 설정은 진짜 LLM 대신 항상 「고칠 수 없음」이라고 답하는 가짜를 씁니다. 그래서 LLM이 고쳐야 하는 오류가 남고 종료 코드 2로 끝나는 것이 정상입니다. 남은 오류는 모두 차단으로 세므로 결과 줄에 `unresolved=0`, `blocked=10`으로 나오고, 보고서의 「진행하지 않은 항목」에 있습니다. 이 오류들이 보고서, `errors.md`, 저널에 각각 어떻게 적히는지 비교해 보세요. `SBMIG_REPORT__LANGUAGE`를 `ko`로 주지 않으면 보고서가 영어로 나옵니다.

### 3일차: 수정 루프와 KB
1. [케이스, 스크립트, KB](../../agent-doc/04-cases-scripts-kb.md)를 읽습니다.
2. 아래 명령으로 같은 프로젝트를 다시 돌립니다. 이번에는 가짜 LLM이 `fixtures/projects/pure-java/replay/`에 녹화된 답을 주므로 빌드가 통과해야 합니다. Bash가 없는 Windows에서는 녹화된 답만 읽습니다. `JAVA21_HOME`은 새 터미널마다 다시 줘야 해서 명령에 적었습니다.
3. `out/e2e/summary.md`를 보고, `out/e2e/kb-jaxb` 폴더에서 저장된 케이스와 스크립트를 엽니다.
4. 결과를 `fixtures/projects/pure-java/expected.json`의 기대값, 2일차 실행의 저널과 비교합니다.

```bash
JAVA21_HOME=<JDK 21 폴더> scripts/e2e.sh --skip-libs --only pure-java
```

### 4일차: 사내 프레임워크와 조치
1. [프레임워크 업그레이드](../../agent-doc/16-framework-upgrade.md)와 [조치](../../agent-doc/11-remediations.md) 문서를 읽습니다.
2. `fixtures/projects/fw-upgrade-basic/README.md`를 읽고 업그레이드가 무엇을 바꾸는지 봅니다. JDK 8도 있으면 앞의 e2e 명령에서 `--skip-libs`를 빼고, 대역 라이브러리를 설치할 `JAVA8_HOME`도 주고, 이름을 `fw-upgrade-basic`으로 바꿔 돌립니다.
3. `sbmig/remediations/chain.py`부터 조치 코드를 읽습니다.
4. 관리자 페이지에서 끝난 회사 실행 하나의 「로그와 보고서」를 받아 9절의 순서로 읽습니다.

### 5일차: 문장 하나 고치기와 배포 문서 읽기
1. 요청자 보고서의 문장 하나를 `sbmig/report/guide_ko.py`에서 고칩니다. `python -m pytest tests/report -q`로 어떤 테스트가 실패하는지 보고, 고친 문장을 되돌립니다.
2. `deploy/CHECKLIST.md`를 읽고 13절의 순서와 비교합니다.
3. 운영 담당과 함께 지금 배포된 버전을 화면 맨 아래에서 확인합니다.
4. 16절을 다시 읽고 먼저 할 일을 정합니다.

## 18. 어떤 문서를 언제 보는지
| 문서 | 언제 보나 |
|---|---|
| `docs/handover/` | 처음 이어받을 때. 이 문서와 웹 페이지, 발표 자료입니다 |
| `agent-doc/` | 오류 원인을 찾거나 기능을 고칠 때 가장 먼저. 주제마다 파일 하나입니다. 사내 LLM에 붙여 넣어 물어볼 때도 씁니다 |
| `docs/agent-doc-company/` | `agent-doc/`의 사내 보관용 사본입니다. 외부 LLM 제품의 이름과 그 설정 설명만 뺐고 나머지는 같습니다. `agent-doc/`을 고쳐도 사본은 바뀌지 않으므로 함께 고칩니다 |
| `docs/workflow/` | 고칠 함수를 찾을 때. 함수가 불리는 순서가 있습니다 |
| `docs/migration-agent/` | 이관 설계 전체를 볼 때, 담당자에게 발표할 때 |
| `docs/INTERFACES.md` | 계약을 찾을 때. 매우 길어서 파일 맨 위의 주제 표에서 절 이름을 찾아 검색합니다. 두 절이 다르면 뒤에 나오는 절이 맞습니다 |
| `docs/PLAN.md` | 왜 이렇게 만들었는지 찾을 때. 작업마다 결정과 끝난 일이 있습니다 |
| `docs/PROGRESS.md` | 현업에 설명할 때. 만든 기능과 아직 안 된 일을 한 줄씩 적은 한국어 체크리스트입니다 |
| `docs/notes/` | 코드를 고치기 전에. 배포, 재구성, 조치처럼 주제마다 결정한 것과 지킬 점을 적은 메모입니다 |
| `docs/RUNBOOK.md` | 명령, 설정, 증상마다 할 일을 찾을 때 |
| `docs/FW-UPGRADE.md`, `docs/FW-CONVERT.md` | 사내 프레임워크 업그레이드와 전환의 전체 규칙을 찾을 때 |
| `docs/ARCHITECTURE.md`, `docs/ERROR-HANDLING.md`, `docs/ADAPTERS.md` | 구조와 오류 처리의 개요, 다른 LLM이나 사내 에이전트를 붙이는 법 |
| `docs/RECIPES.md`, `docs/ADVISORIES.md`, `docs/FLEET.md` | 레시피, 라이브러리 안내, 여러 프로젝트 차례로 돌리기 |
| `docs/v2/`, `docs/kb-map/` | 지금 흐름을 정한 요청과 결정, 주석 규칙, KB 구조 그림 |
| `deploy/README.md`, `deploy/CHECKLIST.md`, `deploy/ENV.md` | 배포할 때. 배포 설명, 따라 하는 순서, 환경 변수 표 |
| `fixtures/projects/README.md` | 픽스처 목록과 각각이 시험하는 것 |
| `script.md` | 회사 PC에서 실행 폴더를 확인하는 명령 |
| `CLAUDE.md` | AI 코딩 도구에게 주는 작업 규칙입니다. 사람도 이 규칙을 지켜야 합니다 |

모르는 것이 있으면 이 순서로 찾습니다. 코드맵에서 함수를 찾고, `agent-doc/`에서 주제를 읽고, 이유가 궁금하면 `docs/PLAN.md`를 검색합니다.
