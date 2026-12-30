# sbmig 인수인계

sbmig가 무엇을 하고, 어떤 순서로 돌고, 어디를 먼저 보고, 무엇을 조심해야 하는지 처음 맡는 개발자에게 설명합니다.

## 1. 이 문서를 읽는 법
sbmig를 처음 보는 개발자가 이 프로젝트를 이어받을 때 가장 먼저 읽는 문서입니다. 전체 그림과 순서를 여기서 잡고, 자세한 규칙은 링크한 문서에서 봅니다. 한 번 읽는 데 한 시간쯤 잡으면 됩니다.

> **먼저** 2절부터 5절까지 읽고, 14절(주의할 곳)을 읽은 뒤 코드를 여세요. 나머지 절은 그 일을 할 때 펼쳐도 늦지 않습니다.

함께 보는 자료입니다.

- [handover.html](handover.html): 이 문서를 브라우저에서 보는 페이지입니다. 옆 목록과 찾기 칸이 있습니다.
- [handover.pptx](handover.pptx): 설명하는 자리에서 쓰는 발표 자료입니다.
- [codemap.html](../workflow/codemap.html): 함수 단위 코드맵입니다. 어떤 함수가 어떤 순서로 불리는지 찾을 때 씁니다.
- 다음에 읽을 것: [agent-doc 목차](../../agent-doc/README.md). 하려는 일에 맞는 파일을 골라 주는 표가 있습니다.

자주 나오는 말은 먼저 풀어 둡니다.

| 말 | 뜻 |
|---|---|
| 실행 | 프로젝트 하나를 올려서 결과가 나올 때까지의 한 번. 폴더 하나(실행 폴더)가 남습니다 |
| 이관 | 프로젝트를 JDK 21과 Spring Boot로 옮기는 일 |
| 조치 | 취약한 라이브러리의 버전을 올리는 일 |
| 케이스 | 같은 종류의 빌드 오류 묶음. 고친 방법이 케이스마다 저장됩니다 |
| KB | 케이스와 수정 스크립트를 모아 둔 폴더(knowledge base) |
| 저널 | 실행이 내린 결정을 한 줄씩 적은 `journal.jsonl` |
| 플래그 | 보고서에 남기는 짧은 표시. 예: `rewrite-failed` |
| 픽스처 | 테스트에 쓰는 작은 예제 프로젝트. `fixtures/projects/`에 있습니다 |

## 2. sbmig 한 장 요약
sbmig는 사내 Maven 프로젝트를 받아 두 가지 일을 합니다.

- **이관**: 프로젝트를 JDK 21과 Spring Boot로 옮기고, 회사 표준 모듈 구조로 바꾸고, 빌드가 통과하게 만듭니다.
- **취약점 조치**: 취약점 검사 서버(IVAS)로 검사해서 취약한 라이브러리의 버전을 올리고, 다시 빌드하고, 다시 검사합니다.

### 받는 것과 받지 않는 것
Maven 프로젝트만 받습니다. 순수 Java, Spring(4, 5), Spring Boot(2, 3), Tomcat 서블릿, 여러 서비스가 든 MSA를 다룹니다. 아래는 이유를 알려 주고 끝냅니다(종료 코드 3).

- Ant, Gradle 프로젝트와 pom이 없는 폴더
- Struts 1 프로젝트, ADF(JDeveloper) 프로젝트
- 풀었을 때 크기 한도를 넘는 ZIP
- 회사가 정한 최소 버전보다 낮은 사내 프레임워크를 쓰는 프로젝트

### 쓰는 사람과 나오는 것
**요청자**는 웹 화면(`/`)에 ZIP을 올리고 결과를 받습니다. **관리자**는 관리자 페이지(`/admin`)에서 진행 상황, 토큰 사용량, 로그를 봅니다. **운영 담당**은 클러스터와 `sbmig` 명령으로 이미지, 설정, KB, 디스크를 돌봅니다.

결과물은 바뀐 프로젝트 ZIP(`result.zip`), 보고서(`report.md`), 그리고 조치를 했다면 조치 보고서(`remediation/report.md`)입니다.

### 설계 원칙 다섯 가지
1. 큰 변환은 OpenRewrite(소스를 규칙으로 바꾸는 도구)를 **한 번** 돌려서 합니다. 어떤 규칙을 쓸지는 LLM이 아니라 코드가 정합니다.
2. 남은 빌드 오류는 LLM이 쓴 Python 수정 스크립트로 고칩니다. 스크립트는 케이스별로 KB에 저장하고, 다음 프로젝트에서 같은 케이스가 나오면 LLM을 부르지 않고 다시 씁니다.
3. KB는 파일입니다. 데이터베이스에는 웹의 실행 등록 기록만 들어 있습니다.
4. 회사 규칙은 Python 코드가 아니라 YAML(`config/`, `knowledge/`)에 둡니다.
5. 실행의 목표는 빌드 통과입니다. 파일 하나가 안 맞아도 단계를 포기하지 않고, 다른 점을 플래그와 보고서에 적고 계속 갑니다.

애플리케이션을 띄워 보지는 않습니다. 테스트도 컴파일하지 않습니다. 실행할 때 나는 오류는 프로젝트 담당 팀의 몫이고, 보고서가 확인할 일을 알려 줍니다.

## 3. 어디서 어떻게 도는가
### 클러스터에서
| 부분 | 하는 일 | 코드나 파일 |
|---|---|---|
| 웹 파드 `agent` 컨테이너 | 화면, 업로드, 대기열, 빌드 Job 만들기, 진행 상황 전달 | `sbmig/web/app.py`, `sbmig/web/runs.py` |
| 웹 파드 `db` 컨테이너 | PostgreSQL. 누가 어떤 실행을 등록했는지만 담습니다 | `sbmig/web/registrants.py` |
| 빌드 파드 | 업로드마다 하나 생기는 쿠버네티스 Job. 실제 이관과 조치가 여기서 돕니다 | `sbmig/web/worker.py` |
| 공유 볼륨 `/data` | 실행 폴더, KB, Maven 로컬 저장소, 데이터베이스 파일 | `deploy/k8s/10-storage.yaml` |
| LLM 게이트웨이 | 수정 스크립트, 구조 검토 답을 줍니다 | `sbmig/fix/client.py`, `sbmig/fix/company.py` |
| 회사 Maven 저장소 | 라이브러리와 레시피를 받고, 있는 버전을 조회합니다 | `sbmig/build/repo_versions.py` |
| IVAS | 취약점을 검사합니다 | `sbmig/remediations/ivas.py` |
| SSO | 화면에 들어온 사람을 확인합니다 | `sbmig/web/sso.py` |

웹 파드와 빌드 파드는 서로 직접 호출하지 않고 공유 볼륨의 파일로 주고받습니다. 웹 파드가 실행 폴더에 요청을 쓰면 빌드 파드가 읽고, 빌드 파드가 쌓는 로그와 상태를 웹 파드가 읽어 화면에 보냅니다. 웹 이미지에는 JDK, Maven, git이 없습니다. 그래서 웹 파드는 이관을 직접 돌리지 못합니다.

### 개발자 PC에서
PC에서는 프로세스 하나로 돕니다. `sbmig serve`가 웹 화면을 띄우고 같은 프로세스 안에서 한 번에 한 건씩 실행합니다. 어느 방식으로 돌지는 환경 변수 `SBMIG_WEB_MODE`가 정합니다. 코드 기본값은 `in-process`(한 번에 한 건)이고, 배포 매니페스트는 `k8s-job`(업로드마다 Job 하나, 동시 수는 `SBMIG_JOB_MAX_PARALLEL`)을 씁니다. `local-job`은 PC에서 Job 방식을 자식 프로세스로 시험할 때 씁니다.

## 4. 실행 하나의 일생
클러스터에서 업로드가 결과가 되기까지의 순서입니다.

```flow
업로드 | 요청자가 진행 방식, 프로젝트명, ZIP을 보냅니다(POST /api/runs) | sbmig/web/app.py
확인 | 로그인, 디스크 여유, 프로젝트명을 확인합니다 | sbmig/web/app.py
등록 | 실행 id를 만들고 등록자를 기록합니다 | sbmig/web/runs.py start_file
대기 | 실행 폴더에 요청과 상태를 쓰고 차례를 기다립니다 | sbmig/web/runs.py _start_job
Job 생성 | 틀 파일을 채워 빌드 Job을 만듭니다 | sbmig/web/runs.py _create_job
대조 | 빌드 파드가 ZIP, 설정, sbmig 버전, 환경이 웹 파드와 같은지 봅니다 | sbmig/web/worker.py
실행 | sbmig run이 이관과 조치를 돌립니다 | sbmig/graph/engine.py
정리 | 비밀값을 가리고 최종 상태를 씁니다 | sbmig/web/redact.py
표시 | 웹 파드가 진행 상황과 끝난 결과를 화면에 보냅니다 | sbmig/web/runs.py events
내려받기 | 요청자가 결과 ZIP과 보고서를 받습니다 | sbmig/web/app.py
```

실행 id는 `<프로젝트명>-YYYYmmdd-HHMMSS-<6자>` 모양이고, 실행 폴더 이름이기도 합니다. 실행 안쪽은 LangGraph 그래프로 이어져 있습니다. 전체 진행은 접수, 분석, 계획, 단계들, 마무리, 조치, 보고서 순서입니다. 이관 보고서와 결과 ZIP은 조치까지 끝난 뒤에 만들어집니다. 화면에서 「취약점 해결」을 고르면 접수, 조치, 보고서만 돕니다.

### 알아 둘 동작
- **중단**: 「중단」은 바로 죽이지 않습니다. 그래프 단계 사이와, 수정 루프의 빌드 사이와 LLM 요청 전에 확인합니다. 빌드가 도는 중이면 그 빌드가 끝나야 멈춥니다. 마지막 빌드까지 끝난 뒤의 중단은 이관 결과를 바꾸지 않습니다. 이어지는 조치만 시작하지 않거나 멈춥니다.
- **웹 파드 재시작**: 빌드 파드는 계속 돕니다. 웹 파드가 다시 뜨면 `control/state.json`을 읽고 이어서 지켜봅니다(`RunManager.recover`).
- **예외**: 실행 중에 예외가 나도 보고서는 반드시 씁니다(`Orchestrator._run_guard`).
- **요청자 화면**: 단계 막대, 진행 기록, 로그, 보고서 미리보기, 내려받기를 보여 줍니다. SSO와 등록자 기록이 켜져 있으면 자기가 올린 실행만 보입니다.
- **관리자 화면**: 도는 실행의 로그를 실시간으로 봅니다. 로그 ZIP과 올린 원본도 받습니다. 여기서 실행을 멈출 수는 없습니다.

함수 단위 순서는 [01-entry.md](../workflow/01-entry.md)에 있습니다.

## 5. 이관 흐름
전체를 이끄는 파일은 `sbmig/loop/orchestrator.py`이고, 단계 순서는 `sbmig/graph/engine.py`가 부릅니다.

| 단계 | 하는 일 | 코드 위치 | 남기는 것 | 실패하면 |
|---|---|---|---|---|
| 접수 | ZIP을 풀고 첫 커밋을 만듭니다. JDK와 Maven을 확인하고, 받을 수 있는 프로젝트인지 봅니다. 루트 pom이 없으면 임시로 만듭니다 | `sbmig/loop/orchestrator.py`의 `step_intake`, `sbmig/analyze/aggregator.py` | `project/`의 첫 커밋, `logs/effective-depmgmt.json` | 이유를 적고 중단(3) |
| 분석 | 프로젝트 종류, Java 버전, 라이브러리, 동봉 jar를 읽습니다 | `sbmig/analyze/analyzer.py` | `profile.json` | ADF면 중단(3) |
| 계획 | 레시피와 단계 목록을 규칙으로 정합니다. 필요하면 모듈 밖 소스를 안으로 옮깁니다 | `sbmig/plan/planner.py`, `sbmig/loop/normalize_step.py` | `plan.json` | 옮긴 결과를 확인하지 못하면 중단 |
| 자동 변환 | OpenRewrite를 한 번 돌립니다. 빌드는 하지 않습니다 | `sbmig/rewrite/runner.py` | 커밋, `logs/`의 레시피 로그 | `rewrite-failed`를 남기고 계속 |
| 재구성 | 회사 모듈 구조와 부모 pom으로 바꿉니다 | `sbmig/restructure/restructurer.py` | 커밋, 파일 이동 기록 | 되돌리고 `restructure-failed`. 빌드가 통과해도 성공이 아닙니다 |
| 구조 검토 | LLM이 pom과 모듈을 한 번 봅니다. 치명적인 지적만 고칩니다 | `sbmig/review/reviewer.py` | 보고서의 검토 판정 | 계속 |
| 빌드 확인 | `mvn clean package`를 테스트 없이 돌립니다 | `sbmig/build/runner.py` | `logs/`의 빌드 로그 | 수정 루프로 |
| 수정 루프 | 오류를 케이스로 묶어 고치고 다시 빌드합니다 | `sbmig/loop/fixloop.py` | 시도마다 커밋, `errors.md` | 남은 오류를 적고 계속 |
| 마무리 | 빌드가 통과한 결과를 다듬습니다(아래 순서) | `sbmig/loop/orchestrator.py`의 `step_finish` | 커밋, 플래그 | 그 단계만 되돌림 |
| 보고서 | KB, 보고서, 결과 ZIP을 씁니다. 조치가 켜져 있으면 조치가 끝난 뒤입니다 | `sbmig/loop/orchestrator.py`의 `_finalize`, `sbmig/report/writer.py` | `report.md`, `result.zip` | 항상 실행 |

마무리 단계는 순서가 중요합니다. 앞 단계가 고친 소스를 뒤 단계가 보기 때문입니다.

```flow
web.xml 등록 | 실행하면 실패할 javax용 등록을 고칩니다 | sbmig/loop/webxml_javax.py
프레임워크 클래스 | 전환이 남긴 클래스를 LLM이 다시 씁니다(전환 실행만) | sbmig/loop/port_step.py
XML 빈 | 빈 정의를 Java 설정으로 옮깁니다 | sbmig/loop/beanjava_step.py
지원 종료 라이브러리 | 남은 흔적을 마저 정리합니다 | sbmig/loop/completion.py
버전 정리 | 부모가 관리하는 버전 표기를 지웁니다 | sbmig/restructure/version_tidy.py
jar 정리 | 저장소에서 받는 라이브러리의 jar 파일을 지웁니다 | sbmig/loop/jar_cleanup_step.py
산출물 비교 | 원래 산출물에 있던 파일이 결과에도 있는지 봅니다 | sbmig/loop/orchestrator.py
임시 루트 pom | 구조를 유지하는 실행이면 만든 pom을 지웁니다 | sbmig/loop/orchestrator.py
```

> **참고** 모든 단계가 `project/` 안의 git 저장소에 커밋을 남깁니다. 무엇이 언제 바뀌었는지는 `git log`가 가장 정확합니다.

단계별 규칙은 [02-flow-and-nodes.md](../../agent-doc/02-flow-and-nodes.md), 함수 순서는 [02-migration.md](../workflow/02-migration.md), 재구성 규칙은 [06-company-rules-restructure.md](../../agent-doc/06-company-rules-restructure.md)에 있습니다. 자동 변환이 실패했을 때의 재시도는 [17-recipe-run-ladder.md](../../agent-doc/17-recipe-run-ladder.md), 산출물 비교는 [18-packaging-check.md](../../agent-doc/18-packaging-check.md)를 봅니다.

## 6. 수정 루프와 KB
### 케이스
Maven 로그의 오류를 읽어 모양이 같은 것끼리 묶습니다. 묶음의 열쇠를 L2 서명이라 하고, 그 해시 앞 10자가 케이스 id입니다. 예를 들어 `compile|package_does_not_exist|...`처럼 종류와 대상으로 된 글자입니다. 서명은 `sbmig/build/signatures.py`, 묶기는 `sbmig/triage/cluster.py`가 합니다.

### 한 케이스를 고치는 순서
```flow
사전 시도 | 정해진 규칙으로 고칩니다. LLM을 부르지 않습니다 | sbmig/loop/fixloop.py
재사용 | KB에 저장된 스크립트를 먼저 돌립니다. LLM을 부르지 않습니다 | sbmig/triage/scripts.py
보강 | 듣지 않은 스크립트를 LLM이 고쳐 씁니다 | sbmig/fix/fixer.py
새로 쓰기 | LLM이 스크립트를 처음부터 씁니다 | sbmig/fix/fixer.py
차단 | 횟수를 다 쓰거나 프로젝트 밖의 일이면 사유를 남기고 넘깁니다 | sbmig/triage/blocked.py
```

고치고 다시 빌드하는 한 바퀴를 라운드라고 합니다. 한 라운드는 이렇게 돕니다. 원인이 되는 케이스부터 고치고, 고친 것마다 커밋하고, 다시 빌드해서 오류 목록을 비교합니다. 오류가 줄었으면 남기고, 나빠졌으면 되돌리고, 달라진 것이 없으면 다음 시도 전에 되돌립니다.

라운드와 시간에는 한도가 있습니다(`loop.phases.verify.max_iterations`, `loop.max_total_minutes`). 케이스마다 LLM을 부르는 횟수도 정해져 있습니다(`script.max_llm_tries_per_case`). 루프가 끝나면 마지막 빌드를 한 번 더 합니다. 다만 루프가 실행을 중단시켰거나, 중단 요청으로 나왔고 바뀐 것이 없으면 하지 않습니다.

### KB에 남는 것
기본 폴더는 `kb-v2/`이고 `kb.dir`로 바꿉니다.

| 파일 | 내용 |
|---|---|
| `errors.jsonl` | 오류와 시도 기록 |
| `cases.md` | 케이스 목록을 사람이 읽는 표 |
| `cases/<case_id>/case.json` | 스크립트 버전마다의 성공, 실패, 쓰인 프로젝트 |
| `cases/<case_id>/fix_v<N>.py` | 수정 스크립트 |

스크립트를 보거나 빼는 일은 명령으로 합니다. `sbmig kb cases list`로 목록을, `sbmig kb cases show <case_id>`로 내용을 봅니다. 잘못된 스크립트는 `sbmig kb cases retire <case_id> <버전 번호>`로 끄고, `sbmig kb validate`로 KB 파일을 점검합니다.

### LLM을 부르는 곳과 막는 장치
LLM은 수정 스크립트, 구조 검토, 프레임워크 클래스 다시 쓰기, XML 빈 옮기기에 씁니다. 답은 그대로 믿지 않습니다.

1. 답의 형식을 읽습니다(`sbmig/fix/script_protocol.py`).
2. 스크립트를 정적으로 검사합니다. 허용한 import만 쓸 수 있습니다(`sbmig/script/check.py`).
3. 별도 프로세스에서 제한된 API로 돌립니다. 프로젝트 폴더 밖, `.git/`, `target/`, `.mvn/`에는 쓰지 못합니다(`sbmig/script/harness.py`, `sbmig/script/api.py`).
4. 다시 빌드해서 채점합니다.

이 장치는 실수를 막는 것이지, 악의적인 코드를 가두는 보안 격리는 아닙니다.

자세한 규칙은 [04-cases-scripts-kb.md](../../agent-doc/04-cases-scripts-kb.md), LLM 연결과 프롬프트는 [05-llm-gateway-and-prompts.md](../../agent-doc/05-llm-gateway-and-prompts.md), 함수 순서는 [02b-migration-fix-loop.md](../workflow/02b-migration-fix-loop.md)에 있습니다.

## 7. 사내 프레임워크 프로젝트
사내 프레임워크 위에서 만든 프로젝트는 일반 이관과 다르게 다룹니다. 방법은 셋입니다.

| 방법 | 값 | 결과 | 흐름에서 달라지는 것 | 문서 |
|---|---|---|---|---|
| 줄인 범위 | `reduced` | 구조와 프레임워크 버전은 그대로, JDK 21과 jakarta만 적용 | 빌드는 한 번. 재구성, 검토, 수정 루프가 없습니다 | [13](../../agent-doc/13-framework-projects.md) |
| 전환 | `convert` | 사내 프레임워크가 빠진 새 Spring Boot 프로젝트 | 접수에서 프로젝트를 새로 만들고, 그 뒤는 일반 이관과 같습니다 | [15](../../agent-doc/15-framework-conversion.md), [21](../../agent-doc/21-framework-port.md) |
| 업그레이드 | `upgrade` | 같은 프로젝트에서 사내 프레임워크를 Spring Boot용 버전으로 올림 | 자동 변환 뒤에 업그레이드 단계가 들어가고, 재구성과 검토가 없습니다. 수정 루프는 돕니다 | [16](../../agent-doc/16-framework-upgrade.md) |

어느 방법으로 할지는 요청자가 화면에서 고르거나 `--framework-mode`로 정합니다. 고르지 않으면 서버 설정 `framework.mode`를 따르고, 기본값은 `upgrade`입니다. 업그레이드에 필요한 설정(`upgrade.min_version` 등)이 없으면 줄인 범위로 돕니다.

> **주의** 줄인 범위와 업그레이드 실행은 변환이 끝났으면 빌드가 실패해도 화면에 「완료」로 나옵니다. 종료 코드와 `build=` 값은 빌드 결과 그대로입니다. 빌드가 통과했는지는 결과 줄에서 확인하세요.

업그레이드에서 자주 손대는 주제입니다.

| 주제 | 무엇이 문제인가 | 문서 |
|---|---|---|
| 레이아웃 정규화 | 모듈 폴더 밖에 있는 소스를 이관 전에 모듈 안으로 옮기는 일입니다 | [워크플로 03](../workflow/03-migration-framework.md) |
| 묶이지 않은 pom | 어느 `<modules>`에도 없는 배치 모듈을 함께 바꿀지 정합니다 | [35](../../agent-doc/35-unlisted-poms.md) |
| 프로필 안의 모듈 | 모듈 목록이 프로필 안에만 있습니다 | [27](../../agent-doc/27-profile-modules.md) |
| classifier와 groupId | 새 버전에 그 구분자가 붙은 jar가 없거나, 시스템마다 다른 groupId로 올려 씁니다 | [29](../../agent-doc/29-classifier-unread-pom-copies.md), [30](../../agent-doc/30-framework-group-id-mvn-guard.md) |
| javax 라이브러리 표 | 라이브러리의 Jakarta 빌드를 찾거나 회사 표에 적습니다 | [32](../../agent-doc/32-javax-library-table.md) |
| XML 빈을 Java로 | 규칙으로 옮기는 것과 LLM이 옮기는 것이 나뉩니다 | [26](../../agent-doc/26-xml-beans-to-java.md), [34](../../agent-doc/34-xml-elements-by-rule.md) |
| 트랜잭션 | 트랜잭션 매니저가 여럿이면 XML 선언을 지킵니다 | [25](../../agent-doc/25-framework-upgrade-transactions.md) |
| web.xml과 JSP | 필터, 리스너, JSP 자리를 Spring Boot에 맞춥니다 | [19](../../agent-doc/19-web-registrations-and-jsp.md) |

코드는 업그레이드가 `sbmig/fwupgrade/pipeline.py`와 `sbmig/loop/upgrade.py`, 전환이 `sbmig/fwconvert/pipeline.py`와 `sbmig/loop/convert.py`에 있습니다. 규칙 전체는 `docs/FW-UPGRADE.md`와 `docs/FW-CONVERT.md`입니다. 저장소의 테스트는 진짜 프레임워크가 아니라 대역 라이브러리로 돕니다. 사내 프레임워크를 흉내 낸 작은 라이브러리이고 `fixtures/libs/`에 있습니다.

## 8. 취약점 조치
조치 계획은 pom의 라이브러리 버전 글자만 바꿉니다. 바꿀 자리가 없는 간접 의존성은 관리 항목 하나를 더해 버전을 정합니다. 올린 버전 때문에 빌드가 깨지면 수정 루프가 작업 복사본에서 소스를 고칩니다. 시작하는 길은 셋입니다.

| 시작 | 언제 | 코드 |
|---|---|---|
| 이관 뒤 | `remediation.after_migration`이 켜져 있고 이관이 성공했을 때. 구조를 유지하는 사내 프레임워크 실행(줄인 범위, 업그레이드)은 빌드가 실패해도 합니다. 코드 기본값은 꺼짐, 배포 매니페스트는 켜짐입니다. IVAS 접속 값이 없으면 건너뜁니다 | `sbmig/remediations/chain.py`의 `run_after_migration` |
| 취약점 해결만 | 화면이나 `--flow remediation`으로 골랐을 때 | `sbmig/remediations/chain.py`의 `run_only` |
| API | `POST /api/remediations`. 웹이 직접 실행하는 방식이고 `remediation.trusted_projects`를 켰을 때만 됩니다 | `sbmig/remediations/api.py` |

```flow
기준 빌드 | 고치기 전 프로젝트가 빌드되는지 봅니다 | sbmig/remediations/graph.py
기준 검사 | IVAS에 올려 취약점 목록을 받습니다 | sbmig/remediations/ivas.py
라이브러리 목록 | 각 라이브러리가 어디서 들어왔는지 찾습니다 | sbmig/remediations/inventory.py
계획 | 올릴 버전과 고칠 pom을 정합니다 | sbmig/remediations/planner.py
적용 | pom을 고칩니다 | sbmig/remediations/apply.py
빌드 | 다시 빌드하고, 실패하면 수정 루프를 돌립니다 | sbmig/remediations/fixer.py
산출물 고정 | 검사할 결과물을 확정합니다 | sbmig/remediations/graph.py
재검사 | 고친 프로젝트를 다시 검사합니다 | sbmig/remediations/ivas.py
평가 | 더 고칠 것이 있으면 라이브러리 목록부터 다시 합니다(횟수 한도 remediation.max_rounds) | sbmig/remediations/graph.py
보고서 | 고친 것과 남은 것을 적습니다 | sbmig/remediations/report.py
```

### 상태와 재개
끝난 상태는 `SUCCEEDED`(완료), `INCOMPLETE`(일부만), `FAILED`(실패)입니다. `STOPPED`와 `INTERRUPTED`는 중간에 멈춘 상태입니다. `AWAITING_CONFIRMATION`은 IVAS에 올라갔는지 알 수 없어 멈춘 상태입니다. IVAS에 분석이 있는지 먼저 확인하고 다시 시작합니다. 다음에 할 노드가 `state.json`에 있어서 이어서 돌릴 수 있지만 자동으로 이어지지는 않습니다. 화면이나 `POST /api/remediations/{id}/resume`로 다시 시작합니다.

### 버전을 고르는 법
IVAS가 알려 준 안전한 버전을 모두 만족하는 것 가운데, 승인된 저장소에 실제로 있는 가장 낮은 버전을 씁니다. 메이저가 같은 버전이 먼저입니다. 모두 만족하는 버전이 없으면 취약점을 가장 많이 해결하는 버전을 쓰고 남는 것을 적습니다. IVAS가 버전을 알려 주지 않으면 `remediation.policy.no_hint_target` 설정을 따릅니다. 사내 라이브러리는 올리지 않고 직접 확인할 항목으로 남깁니다.

> **주의** `scan_incomplete`는 검사 결과를 다 받지 못했다는 뜻입니다. 취약점 0건이 아닙니다. 두 가지를 섞으면 취약점이 없는 것으로 오해합니다.

이관 뒤의 조치 결과는 이관의 성공 여부와 종료 코드를 바꾸지 않습니다. 취약점 해결만 한 실행은 조치 결과가 종료 코드가 됩니다. 파일은 실행 폴더의 `remediation/`에 있습니다.

자세한 내용은 [11-remediations.md](../../agent-doc/11-remediations.md), 보고서는 [12-remediation-report.md](../../agent-doc/12-remediation-report.md), 버전 선택은 [20-remediation-versions.md](../../agent-doc/20-remediation-versions.md), 검사 미완료는 [28-ivas-scan-incomplete.md](../../agent-doc/28-ivas-scan-incomplete.md), 함수 순서는 [04-remediation.md](../workflow/04-remediation.md)에 있습니다.

## 9. 실행 결과를 읽는 법
### 결과 줄
실행마다 로그 끝에 한 줄이 남습니다. 문제를 전달받을 때 이 줄부터 달라고 하세요.

```text
SBMIG-RESULT run=... exit=2 build=FAIL unresolved=0 blocked=10 open=0 resolved=8 llm=4 attn=... review=...
```

| 종료 코드 | 뜻 |
|---|---|
| 0 | 마지막 빌드가 통과했고 차단된 것이 없습니다 |
| 2 | 끝까지 돌았지만 오류나 차단이 남았습니다. 빌드는 통과했어도 재구성이 실패했으면 2입니다. 결과 줄이 없으면 명령 인자가 틀렸거나 회사 설정 파일이 빠진 것입니다 |
| 3 | 받지 않는 프로젝트이거나, 환경 문제, 중단 요청, 실행 중 예외로 멈췄습니다 |
| 1 | 실행을 감싸는 보호 장치 밖에서 예외가 났습니다. 드뭅니다 |

`unresolved`에는 차단된 오류가 들어 있지 않으니 `blocked`와 함께 봅니다. 줄 끝에 `scope=`, `flow=`, `remediation=`이 붙기도 합니다. `attn=`은 먼저 볼 것을 중요한 순서로 적은 값입니다. `infra:`로 시작하면 코드보다 환경(LLM, Maven, 저장소)을 먼저 봅니다.

### 실행 폴더
PC의 웹 실행은 `out/web/<실행 id>/`, 명령으로 돌린 실행은 `out/<실행 id>/`, 클러스터는 `/data/out/<실행 id>/`에 있습니다.

| 파일 | 언제 보나 |
|---|---|
| `report.md`, `report.json` | 항상 먼저. 「확인해 주세요」부터 읽습니다 |
| `errors.md`, `errors.jsonl` | 오류마다 무엇을 시도했는지 볼 때 |
| `sbmig.log` | 시간 순서로 따라갈 때 |
| `journal.jsonl` | 왜 그렇게 결정했는지 볼 때 |
| `logs/` | Maven과 OpenRewrite의 실제 출력. 번호 순서입니다 |
| `profile.json`, `plan.json` | 프로젝트를 잘못 분류한 것 같을 때 |
| `project/` | 작업 복사본. git 저장소입니다 |
| `changes.patch`, `result.zip` | 원본과의 차이, 전달할 결과 |
| `remediation/` | 조치의 상태, 로그, 보고서 |
| `llm-NNNN.json` | LLM 요청과 답. `llm.record_dir`(환경 변수 `LLM_RECORD_DIR`)을 설정했을 때만, 실행 폴더가 아니라 그 폴더에 남습니다 |

### 진단하는 순서
1. 결과 줄의 `exit`, `build`, `attn`을 봅니다.
2. `report.md`의 「확인해 주세요」, 「해결하지 못한 오류」, 「진행하지 않은 항목」을 읽습니다. `report.language`가 `ko`일 때의 제목입니다. 기본값 `en`이면 영어로 된 진단용 보고서가 나오고 제목은 `Handover`, `Error list`, `Blocked`입니다.
3. `errors.md`에서 그 오류의 시도 목록을 봅니다.
4. `journal.jsonl`에서 `decision`, `attempt_scored`, `revert` 이벤트를 찾습니다.
5. `logs/`에서 번호가 가장 큰 빌드 로그의 `[ERROR]` 줄을 읽습니다.
6. `project/`에서 `git log --oneline`으로 시도와 되돌림을 맞춰 봅니다.
7. LLM 기록에서 프롬프트에 필요한 사실이 있었는지 봅니다.
8. 원인을 넷 중 하나로 정합니다. 프롬프트에 사실이 부족했다, LLM이 같은 답을 되풀이했다, 프로젝트 밖의 일이다, sbmig의 버그다.

### 멈춘 것처럼 보일 때
오래 걸리는 Maven 빌드와 LLM 요청은 `still running`, `still in flight` 줄을 주기적으로 남깁니다. 그 줄도 없으면 실행 폴더에 `dump-threads`라는 빈 파일을 만드세요. 몇 초 안에 어느 코드에 있는지 적힌 `threads-` 파일이 생깁니다.

### script.md
저장소 루트의 `script.md`에는 실행 폴더에서 바로 치는 PowerShell 명령이 상황별로 있습니다. 회사 PC에서는 파일을 통째로 옮기기 어려우니, 여기 명령의 짧은 출력을 받아서 봅니다. 수정 루프가 일찍 끝난 이유는 11번, XML 빈은 15번, 내부 오류는 16번, 오래 걸린 자동 변환은 17번입니다.

저널 이벤트, 플래그, 차단 사유 전체는 [03-run-debug-and-logs.md](../../agent-doc/03-run-debug-and-logs.md)에 있습니다.

## 10. 코드 지도: 어디를 먼저 볼지
### 패키지
| 폴더 | 맡은 일 |
|---|---|
| `sbmig/graph/`, `sbmig/loop/` | 단계를 잇는 얇은 층, 그리고 실행 전체를 이끄는 오케스트레이터와 수정 루프 |
| `sbmig/analyze/` | 접수와 분석. pom, 소스, web.xml, 동봉 jar를 읽습니다 |
| `sbmig/plan/`, `sbmig/rewrite/` | 단계와 레시피 정하기, OpenRewrite 실행과 재시도 |
| `sbmig/restructure/`, `sbmig/review/` | 회사 모듈 구조, 레이아웃 정규화, 버전 정리, LLM 구조 검토 |
| `sbmig/build/`, `sbmig/triage/` | Maven 실행, 로그 읽기, 저장소 버전 조회, 오류 묶기와 다음 시도 정하기 |
| `sbmig/fix/`, `sbmig/llm/`, `sbmig/script/` | LLM 연결, 프롬프트, 답 읽기, 수정 스크립트 검사와 실행 |
| `sbmig/errors/`, `sbmig/kb/` | 케이스 저장소와 KB 파일 |
| `sbmig/fwconvert/`, `sbmig/port/`, `sbmig/fwupgrade/` | 사내 프레임워크 전환(앞의 둘)과 업그레이드 |
| `sbmig/beanjava/` | XML 빈을 Java 설정으로 |
| `sbmig/remediations/`, `sbmig/advisory/` | 취약점 조치, 라이브러리 안내 |
| `sbmig/report/` | 보고서, 한국어 문장, 결과 줄 |
| `sbmig/web/` | 웹 화면, Job, 관리자 페이지, SSO |
| `sbmig/fleet/` | 여러 프로젝트를 차례로 돌리는 명령 |
| `sbmig/core/` | 모델, 설정, 작업 폴더 |

### 매우 큰 파일
아래 파일은 처음부터 끝까지 읽지 마세요. [코드맵](../workflow/codemap.html)이나 `docs/workflow/`의 호출 표에서 함수를 찾고 그 자리만 읽습니다.

- 8,000줄이 넘는 파일: `sbmig/loop/orchestrator.py`(약 9,600), `sbmig/loop/fixloop.py`(약 8,600)
- 5,000줄이 넘는 파일: `sbmig/restructure/restructurer.py`(약 7,400), `sbmig/report/markdown.py`(약 5,300), `sbmig/report/i18n.py`(약 5,100)
- 3,500줄이 넘는 파일: `sbmig/remediations/graph.py`(약 4,300), `sbmig/report/guide_ko.py`(약 4,000), `sbmig/web/runs.py`(약 3,700)

### 먼저 읽을 파일 열 개
1. `sbmig/graph/engine.py`: 짧습니다. 단계가 어떤 순서로 이어지는지 한눈에 보입니다.
2. `sbmig/core/models.py`: 보고서, 오류, 시도, 계획의 모양입니다. 다른 코드가 모두 이 이름을 씁니다.
3. `sbmig/loop/orchestrator.py`: 큰 순서는 `step_intake`, `step_analyze`, `step_plan`, `step_phase`, `step_finish`, `step_remediation`입니다. 단계 하나하나는 `_step_rewrite`, `_step_restructure`, `_step_review`, `_step_verify`, `_step_framework_upgrade`에 있습니다. 여기에 `_finalize`까지만 골라 읽습니다.
4. `sbmig/plan/planner.py`: 프로젝트 종류에 따라 단계가 어떻게 달라지는지 나옵니다.
5. `sbmig/triage/scripts.py`: 재사용, 보강, 새로 쓰기를 고르는 규칙입니다.
6. `sbmig/loop/fixloop.py`: `_fix_round`, `_handle_case`, `_score`만 읽습니다. 수정 루프의 뼈대입니다.
7. `sbmig/script/api.py`: LLM이 쓰는 스크립트가 할 수 있는 일의 전부입니다.
8. `sbmig/web/runs.py`: `start_file`, `_create_job`, `_watch_job`, `recover`를 읽습니다. 업로드와 Job이 만나는 곳입니다.
9. `sbmig/remediations/chain.py`: 이관과 조치를 잇는 곳입니다. 여기서 시작하면 조치 그래프가 쉽습니다.
10. `config/default.yml`: 모든 설정 키와 한국어 설명이 있습니다. 기능 목록처럼 읽을 수 있습니다.

### 이 일을 하려면 이 파일
| 하려는 일 | 파일 |
|---|---|
| 받지 않을 프로젝트의 조건 바꾸기 | `sbmig/loop/orchestrator.py`의 `_check_build_tool`, `sbmig/analyze/struts1.py`, `sbmig/analyze/adf.py` |
| 레시피 더하거나 빼기 | `knowledge/recipes/catalog.yml`, `sbmig/plan/planner.py` |
| 모듈 구조 규칙 바꾸기 | `sbmig/restructure/restructurer.py`, 설정 `layout` |
| 빌드 오류를 잘못 묶을 때 | `sbmig/build/log_parser.py`, `sbmig/build/signatures.py` |
| LLM에게 주는 말과 LLM 연결 | `sbmig/fix/prompts/script_system_v1.md`, `sbmig/fix/prompts/script_user_v1.md.j2`, `sbmig/fix/company.py` |
| 라이브러리의 Jakarta 빌드 찾기 | `sbmig/build/jakarta_discovery.py`, `knowledge/libraries/jakarta_libraries.yml` |
| 요청자 보고서 문장 바꾸기 | `sbmig/report/guide_ko.py`, `sbmig/report/i18n.py` |
| 결과 줄과 종료 코드 | `sbmig/report/result_line.py` |
| 화면과 관리자 페이지 | `sbmig/web/static/agent.html`(메인 화면), `sbmig/web/app.py`, `sbmig/web/static/admin.html`, `sbmig/web/admin.py` |
| Job이 뜨지 않을 때 | `sbmig/web/k8s.py`, `sbmig/web/worker.py`, `deploy/k8s/81-web-job.template.yaml` |
| 올릴 버전 고르는 규칙 | `sbmig/remediations/planner.py` |

더 자세한 표는 [01-repo-map.md](../../agent-doc/01-repo-map.md)에 있습니다.

## 11. 설정과 지식 데이터
### 설정이 겹치는 순서
뒤에 오는 것이 앞의 값을 덮습니다. `config/default.yml` → `--config`로 준 파일(회사 설정) → 환경 변수 `SBMIG_<섹션>__<키>` → 명령 인자(`--java-home` 등) 순서입니다. 읽는 코드는 `sbmig/core/config.py`입니다.

`sbmig serve --config`에는 `config/` 안의 파일 이름만, `sbmig run --config`에는 경로를 씁니다. 없는 파일을 주면 멈추지 않고 그 파일 없이 설정을 읽습니다. `serve`는 로그에 경고를 남기지만 `run`은 파일이 없다고 알려 주지 않습니다.

목록 값은 합쳐지지 않고 통째로 바뀝니다. 회사 파일에서 목록을 덮으면 기본 목록을 다시 적어야 합니다.

회사 설정 파일 `artifacts.yml`은 `config/artifacts.example.yml`을 같은 폴더에 복사해서 만듭니다. 부모 pom, 필수 라이브러리, 사내 프레임워크 좌표가 들어가므로 git에 올리지 않습니다. 배포할 때는 이미지 안에 넣습니다.

### 지식 데이터
| 폴더 | 내용 |
|---|---|
| `knowledge/recipes/` | 쓰는 레시피의 목록. 레시피 id는 여기에만 적습니다 |
| `knowledge/libraries/` | 라이브러리 안내, Jakarta 빌드 표, jar 이름 표 |
| `knowledge/notes/` | LLM 프롬프트에 붙이는 주제별 설명 |
| `knowledge/config/` | web.xml, 외부 설정, 빌드 환경 오류를 알아보는 규칙 |
| `knowledge/fwconvert/`, `knowledge/fwupgrade/` | 사내 프레임워크 전환과 업그레이드 규칙 |
| `knowledge/kb/`, `knowledge/rewrite/` | KB에 쓰기 전에 가릴 값, 자동 변환 때 건너뛸 플러그인 속성 |

회사 라이브러리는 KB 폴더의 `libraries.yml`과 `jar_names.yml`에 한 줄씩 더하면 됩니다. 이미지를 다시 만들지 않아도 다음 실행부터 적용됩니다. 쓰는 법은 [32-javax-library-table.md](../../agent-doc/32-javax-library-table.md)에 있습니다.

### 자주 만지는 키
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
| `remediation` 섹션 | 조치를 켤지, 몇 번 반복할지, 저장소 경계 |
| `kb.dir` | KB 폴더 |

> **참고** 사내 프레임워크의 실제 아티팩트 아이디, 이름, 버전 값은 저장소 어디에도 없습니다. 문서와 테스트에는 `example-fw-core` 같은 자리표시자만 씁니다. 실제 값은 회사 설정 파일 `artifacts.yml`의 `framework` 절과 `upgrade` 절에만 있습니다.

키 전체 설명은 `config/default.yml`의 주석과 [07-config-and-knowledge.md](../../agent-doc/07-config-and-knowledge.md)에 있습니다.

## 12. 개발하는 법
### 준비
Python 3.10 이상, JDK 21, Maven 3.9, git이 필요합니다. e2e에는 JDK 8도 필요합니다.

```bash
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
cp config/artifacts.example.yml config/artifacts.yml
cp .env.example .env
```

복사한 `artifacts.yml`에는 자리표시자만 있습니다. 실제 파일은 인계자에게 받습니다(17절 「시작하기 전에 받아 둘 것」).

Windows에서는 둘째 명령 대신 `.venv\Scripts\Activate.ps1`을 씁니다. `.env`에는 LLM 주소와 키를 채웁니다. 이 파일은 커밋하지 않습니다. 새 PC에서는 `sbmig llm-probe`로 LLM이, `sbmig repo-probe`로 저장소가 닿는지 먼저 확인합니다.

### 테스트
```bash
python -m pytest tests/web -q        # 만진 폴더만
python -m pytest tests/docs -q       # 문서를 고쳤을 때
python -m pytest tests/fixtures -q   # 픽스처를 고쳤을 때
python -m pytest -q -n 4             # 전체. 올리기 전에 한 번
# 실제 Maven으로 픽스처 몇 개
JAVA21_HOME=<JDK 21 폴더> JAVA8_HOME=<JDK 8 폴더> scripts/e2e.sh --only pure-java,boot3
```

e2e 명령에는 JDK 폴더를 꼭 함께 줍니다. 주지 않으면 스크립트에 적힌 다른 PC의 경로를 쓰고, JDK가 아니라 Maven 문제처럼 보이는 오류(예: `'mvn' is not runnable`)로 멈춥니다. `.env`에 적은 값은 이 스크립트에 적용되지 않습니다.

전체 테스트는 2만 2천여 개이고 병렬 4로 13분쯤 걸립니다. e2e 전체는 픽스처 90여 개에 40분쯤 걸리고 JDK 8, JDK 21, Maven, 네트워크가 필요합니다. 모두 개발 장비에서 잰 값입니다. e2e는 실제 LLM을 부르지 않고 픽스처에 녹화된 답을 씁니다. 결과는 `out/e2e/summary.md`에 나옵니다. `out/e2e/`에는 로컬 e2e와 17절 2일차 실행의 KB도 쌓입니다(기본은 `out/e2e/kb`). `out/`을 지우면 그 KB가 처음 상태로 돌아가고, PC의 실행 폴더도 함께 지워집니다.

### 변경 하나의 표준 순서
```flow
자리 찾기 | 코드맵이나 호출 표에서 고칠 함수를 찾습니다 | docs/workflow
계약 읽기 | 그 기능의 절을 찾아 왜 그렇게 되어 있는지 읽습니다 | docs/INTERFACES.md
픽스처 | 새 시나리오면 작은 예제 프로젝트를 만듭니다 | fixtures/projects
코드 | 고칩니다. 새 설정 키는 두 곳에 함께 넣습니다 | sbmig/core/config.py, config/default.yml
테스트 | 단위 테스트를 더하고 만진 폴더를 돌립니다 | tests
문서 | 바뀐 동작을 문서에 적습니다 | agent-doc, docs/workflow
코드맵 | 호출 표를 고쳤으면 다시 만듭니다 | scripts/codemap/build_codemap.py
전체 확인 | 전체 테스트를 한 번 돌리고 올립니다 | tests
```

### 약속
- `sbmig/`의 설명 주석은 한국어가 먼저입니다. 규칙은 `docs/v2/CODE-COMMENTS-KO.md`에 있고 테스트가 검사합니다.
- `ruff check`는 고친 파일에만 돌립니다. 저장소 전체에 자동 수정을 돌리지 않습니다.
- 테스트와 데모는 `out/` 아래에만 씁니다. 저장소의 `kb-v2/`에 쓰지 않습니다.
- 계약이 바뀌면 `docs/INTERFACES.md`, 작업 상태는 `docs/PLAN.md`에 적습니다.
- 작업 브랜치는 `flow-v2`입니다.
- 새 픽스처에는 `README.md`, `expected.json`, `sbmig.e2e.yml`이 있어야 하고, `fixtures/projects/README.md`와 `tests/fixtures/test_fixture_projects.py`에도 더합니다.

자세한 규칙은 [08-dev-conventions-and-tests.md](../../agent-doc/08-dev-conventions-and-tests.md)에 있습니다.

## 13. 배포와 운영
### 이미지는 둘, 언제나 함께
| 이미지 | 만드는 파일 | 든 것 |
|---|---|---|
| 웹 | `deploy/docker/Dockerfile.web` | Python, 앱 코드, PostgreSQL |
| 빌드 | `deploy/docker/Dockerfile.build` | Python, 앱 코드, JDK 21, JDK 8, Maven, git |

```flow
틀 채우기 | 빌드 Job 틀의 CHANGE_ME 값을 먼저 채웁니다. 웹 이미지 안의 파일을 읽기 때문입니다 | deploy/k8s/81-web-job.template.yaml
이미지 만들기 | 같은 체크아웃, 같은 인자로 두 이미지를 만듭니다 | deploy/docker
버전 비교 | 두 이미지에서 sbmig version을 돌려 같은 값인지 봅니다 | deploy/README.md
올리기 | 두 이미지를 모두 올립니다 | deploy/README.md
웹 파드 재시작 | 새 이미지를 받게 합니다 | deploy/k8s/40-deployment.yaml
확인 | 화면 맨 아래의 버전 줄을 봅니다 | sbmig/web/contract.py
```

명령은 `deploy/README.md` 1절에 그대로 있습니다. 재시작은 `kubectl -n agent rollout restart deploy/sbmig`입니다.

두 버전이 다르면 올리지 마세요. 빌드 파드가 웹 파드와 다른 코드인 것을 알아채고 모든 업로드를 거절합니다. 코드가 회사 저장소의 하위 폴더에 있으면 빌드 인자가 더 필요하니 같은 절을 따르세요.

### 무엇을 바꾸면 무엇을 하나
| 바꾼 것 | 할 일 |
|---|---|
| `sbmig/`, `knowledge/`, `config/`, 회사 설정 파일 | 두 이미지를 다시 만들어 올리고 웹 파드 재시작 |
| `deploy/k8s/20-configmap.yaml`, Secret 값 | 적용하고 웹 파드 재시작 |
| `deploy/k8s/40-deployment.yaml` | 적용 |
| `deploy/k8s/81-web-job.template.yaml` | 이미지를 다시 만들어 올리고 웹 파드 재시작 |
| KB의 회사 표 | 파일만 고칩니다. 다음 실행부터 적용됩니다 |

ConfigMap에 환경 변수를 새로 넣으면 81번 틀에도 한 줄을 더해야 빌드 파드까지 갑니다. 비밀값의 예시는 `deploy/k8s/30-secret.example.yaml`, 환경 변수 전체 표는 `deploy/ENV.md`입니다.

### 평소에 볼 것
- **PC 설치**: `git pull`을 하고 웹 서버를 다시 시작합니다. 의존성이 바뀌었으면 설치 명령도 다시 돌립니다.
- **디스크**: 오래된 실행 폴더를 자동으로 지우지 않습니다. 여유가 `fleet.min_free_gb`보다 적으면 업로드를 507로 거절합니다. `sbmig clean --out <실행 폴더들이 있는 폴더>`로 끝난 실행의 프로젝트 복사본, PC 웹 실행의 업로드, LLM 기록을 지웁니다. 기본은 끝난 실행 전부이니 `--older-than <일수>`를 주고, `--dry-run`으로 지울 것을 먼저 봅니다.
- **관리자 페이지**: `/admin`에서 진행 중인 실행과 토큰 사용량을 봅니다. 비밀번호는 운영 담당에게 따로 받습니다.
- **SSO**: 설정과 문제 확인은 [22-web-sso.md](../../agent-doc/22-web-sso.md)에 있습니다.

처음 배포할 때는 `deploy/CHECKLIST.md`를 위에서부터 따라가고, 이유가 궁금하면 `deploy/README.md`를 봅니다. 증상별 확인은 [09-deploy-and-ops.md](../../agent-doc/09-deploy-and-ops.md)에 있습니다.

## 14. 주의할 곳
1. **회사 값은 코드에 쓰지 않습니다.** 좌표, 호스트, 프레임워크 이름은 회사 설정 파일, ConfigMap, `knowledge/`의 회사 표에만 둡니다. 저장소의 예시는 `com.example`과 `CHANGE_ME_*`입니다. 비밀값은 Secret에만 두고 LLM 키는 환경 변수에서만 읽습니다. 로그, 보고서, 실행 폴더에 남으면 그대로 내려받을 수 있기 때문입니다.
2. **`sbmig/`를 바꾸면 이미지 두 개를 모두 올리고 웹 파드를 다시 시작합니다.** 한쪽만 올리면 두 파드의 코드가 달라 업로드가 거절됩니다. 화면 맨 아래 버전으로 확인합니다. PC는 `git pull` 뒤 uvicorn을 다시 시작합니다.
3. **파드를 늘리거나 CPU 요청, 한도를 올리기 전에 인프라 담당과 이야기합니다.** vCPU 수에 따라 라이선스 비용이 붙습니다. 가능하면 이미 있는 파드에 컨테이너를 더해서 풉니다.
4. **KB는 파일입니다.** 데이터베이스는 웹의 실행 등록 기록만 담고 웹 파드 안에서만 접속합니다. 빌드 파드가 데이터베이스를 쓰게 만들면 이 구조가 깨집니다.
5. **실행의 목표는 빌드 통과입니다.** 파일 하나 때문에 단계 전체를 포기하게 만들지 않고, 다른 점은 플래그와 보고서에 적습니다. 변환이 끝난 실행을 보고서에서 실패처럼 쓰지도 않습니다. 요청자가 쓸 수 있는 결과를 버리게 됩니다.
6. **groupId를 열쇠로 쓰지 않습니다.** 회사 저장소에는 같은 artifactId가 수십 개의 groupId 아래 있습니다. 검색 결과는 순위를 매긴 다음에 자릅니다. 먼저 자르면 맞는 후보가 사라집니다.
7. **버전을 추측하거나 코드에 박지 않습니다.** 저장소 조회, 올린 프로젝트의 effective pom(부모에게 물려받은 값까지 합친 최종 pom), `knowledge/` 표에서 가져옵니다. 저장소에 없는 버전을 쓰면 빌드가 멈춥니다.
8. **`sbmig/loop/orchestrator.py`는 자리를 찾고 나서 고칩니다.** `docs/workflow/`의 호출 표나 코드맵을 먼저 봅니다. 단계 순서를 바꾸면 저널, 보고서, 재개가 함께 달라집니다.
9. **문서와 코드는 `tests/docs`로 묶여 있습니다.** 문서를 고치면 이 테스트를 돌리고, `docs/workflow/`를 고치면 코드맵을 다시 만듭니다. `agent-doc/` 파일은 하나에 350줄, 30KB까지입니다. 넘으면 테스트가 실패합니다.
10. **전체 테스트는 올리기 전에 한 번 돌립니다.** 평소에는 만진 폴더만 돌립니다. 장비가 바쁘면 가끔 떨어지는 테스트가 있으니, 떨어진 파일만 다시 돌려 본 뒤에 원인을 찾습니다. e2e에는 JDK 8과 21이 모두 필요합니다.
11. **픽스처를 고치면 `expected.json`과 `tests/fixtures`를 함께 봅니다.** 여러 테스트가 같은 픽스처를 씁니다. 새 시나리오에는 새 픽스처를 만듭니다.
12. **LLM 답의 차단 규칙을 쉽게 풀지 않습니다.** 예를 들어 `.mvn/` 아래에는 쓰지 못합니다. 규칙마다 생긴 이유가 있으니 `docs/PLAN.md`에서 찾아 읽고 판단합니다.
13. **현업이 정한 기본값이 있습니다.** `remediation.after_failed_build`, `remediation.foreign_repository`, `intake.parent_linked_poms`가 그렇습니다. 바꾸기 전에 `docs/PLAN.md`와 `docs/INTERFACES.md`에서 키 이름을 검색해 이유를 읽고 현업에 확인합니다.
14. **Windows PC와 리눅스 파드에서 모두 돌아야 합니다.** 경로 구분자와 인코딩을 조심합니다. 올라오는 JSP, pom, `.gitignore`는 UTF-8이 아닐 수 있고, UTF-8로만 읽던 자리에서 실행이 멈춘 적이 있습니다.
15. **개인 정보를 남기지 않습니다.** 사번, 이름, SSO 토큰은 실행 폴더, 로그, 저널, 보고서에 쓰지 않습니다. 이 파일들은 여러 사람이 내려받습니다.
16. **요청자가 보는 문장에 설정 이름과 서버 경로를 쓰지 않습니다.** 요청자는 그것을 고칠 수 없습니다. 보고서에 영어 문장을 새로 만들면 `sbmig/report/i18n.py`에 한국어 규칙을 함께 넣습니다. 빠뜨리면 영어가 그대로 나갑니다.
17. **화면 스크립트에서 서버나 보고서의 글자를 `innerHTML`에 넣지 않습니다.** 올린 프로젝트의 글자가 보고서에 섞여 있어서 스크립트로 실행될 수 있습니다.

## 15. 알려진 한계와 미뤄 둔 결정
| 무엇 | 지금 상태 | 적힌 곳 |
|---|---|---|
| 실행 중 오류 | 애플리케이션을 띄우지 않으므로 빌드만 보장합니다 | [00](../../agent-doc/00-what-sbmig-is.md) |
| 진짜 사내 프레임워크 검증 | 저장소의 테스트는 대역 라이브러리로 돕니다 | [16](../../agent-doc/16-framework-upgrade.md) |
| 케이스 묶음이 거친 곳 | 프로젝트 자체 클래스의 멤버와 문법 오류는 이름과 문구만으로 묶여 다른 원인이 섞일 수 있습니다 | [10](../../agent-doc/10-open-items-and-history.md) 4절 |
| 케이스 대화 이어 가기 | `llm.case_thread`는 꺼져 있습니다. 비용을 재고 정합니다 | [10](../../agent-doc/10-open-items-and-history.md) 4절 |
| 실행 폴더와 웹 파드 수 | 오래된 폴더를 자동으로 지우지 않고, 두 번째 웹 파드를 감지하지 않습니다. 복제본 1을 지켜야 합니다 | [10](../../agent-doc/10-open-items-and-history.md) 4절 |
| Job 방식의 드문 경우 | 쿠버네티스 API가 오래 끊기면 대기열이 멈춥니다 | [10](../../agent-doc/10-open-items-and-history.md) 4절 |
| MSA의 Boot가 아닌 WAR | 부모 pom만 바꾸고 모듈은 나누지 않습니다 | [10](../../agent-doc/10-open-items-and-history.md) 4절 |
| 맨 위 pom이 있는데 묶이지 않은 pom | 바꾸지 않고 보고서에 이름만 적습니다 | [35](../../agent-doc/35-unlisted-poms.md) |
| 모듈 하나인 Boot 앱 나누기 | 일부 스캔 방식과 설정 조합은 다루지 않습니다 | [14](../../agent-doc/14-boot-single-module-split.md) 5절 |
| 전환 뒤 클래스 다시 쓰기 | 컴파일만 확인합니다. 동작이 같은지는 담당자가 봅니다 | [21](../../agent-doc/21-framework-port.md) 10절 |
| SSO 실패 횟수 | 웹 파드 메모리에만 있어 재시작하면 지워집니다 | [22](../../agent-doc/22-web-sso.md) 9절 |
| 나머지 XML 요소 | `tx:annotation-driven`, `context:property-placeholder`, `aop:config` 등은 Java로 옮기지 않습니다 | [34](../../agent-doc/34-xml-elements-by-rule.md) |
| Apache POI 3.x / 4.x를 5로 올리기 | 하지 않습니다. 빌드를 막지 않아 버전을 그대로 두고 보고서에 안내만 합니다. 레시피 `UpgradeApachePoi_5`는 지금 쓰는 레시피 묶음에 들어 있지만 켜지 않았습니다. pom에 정식 의존성으로 선언된 POI에만 쓸 수 있습니다. `lib` 폴더의 jar를 `system` 범위로 가져오는 프로젝트는 소스만 바뀌고 jar는 그대로라 빌드가 깨지므로, jar를 저장소 의존성으로 바꾸고 함께 있던 옛 jar(`xmlbeans` 등)를 정리하는 단계가 먼저 필요합니다 | 이 문서 |
| 만들지 않기로 했거나 미룬 것 | EAR 산출물은 만들지 않습니다(내장 톰캣으로 배포). 레이아웃 정규화에 LLM 붙이기, 데이터베이스를 다른 파드에 열기는 미뤘습니다 | 이 문서 |

## 16. 인수 시점에 열려 있던 일
이 절만 특정 시점의 상태입니다. 하나씩 확인하고, 끝난 것은 지우세요.

### 회사 프로젝트로 다시 돌려 확인할 것
- 부모 pom으로 이어진 배치 모듈이 함께 이관되는지, pom만 있는 폴더가 빠지는지 확인합니다. 관련 설정은 `intake.parent_linked_poms`입니다.
- UTF-8이 아닌 `.gitignore`가 든 프로젝트가 끝까지 도는지 확인합니다.
- XML 요소를 규칙으로 Java로 옮긴 결과를 확인합니다. `script.md` 15번 명령을 씁니다.
- 자동 변환 단계가 10분쯤 걸린 실행의 원인을 찾습니다. `script.md` 17번 명령으로 재시도한 줄이 있는지 봅니다.

### 결정이 필요한 것
- 업그레이드가 만드는 시작 클래스의 `scanBasePackages` 값을 바꿀지 정해야 합니다. 지금은 실행이 만든 클래스들의 패키지입니다.
- 확인을 기다리는 취약점 조치를 이어서 진행하는 입력을 메인 화면에 넣을지 정해야 합니다. 지금은 그 입력이 있는 화면이 없고 `POST /api/remediations/{id}/resume` 호출로만 이어 갈 수 있습니다.
- 프로젝트 밖 파일을 옮기지 못하면 멈추는 규칙이 원하는 동작인지 확인해야 합니다. 멈추는 조건은 좁혀 둔 상태입니다.
- 스크립트만 있는 배치 폴더와 WAR에 의존하는 EAR을 실행에서 뺄지 정해야 합니다. 지금은 함께 빌드합니다.
- 조치의 저장소 경계 점검 `remediation.foreign_repository`를 회사 설정에서 어떤 값으로 둘지 정해야 합니다.
- 허용 출처 설정에서 `https://*` 같은 값을 거절할지, 호출되지 않는 함수를 정리할지 정해야 합니다.

### 다른 팀의 답을 기다리는 것
- **인프라**: 스토리지 클래스에 관한 답, 데이터베이스 볼륨이 기대한 경로로 붙는지, PVC를 누가 쓰는지.
- **IVAS 담당**: 같은 프로젝트 이름을 다시 등록할 수 있는지.
- **SSO 담당**: 응답 항목 가운데 이름이 들어 있는 자리. 답을 받으면 `SBMIG_SSO_NAME_ITEM`에 넣습니다.
- **저장소 담당**: 회사 Maven 저장소의 제품과 버전. 이에 따라 라이브러리 검색 방식이 달라집니다.

## 17. 첫 주에 읽고 해 볼 것
### 시작하기 전에 받아 둘 것
- **회사 설정 파일**: `artifacts.yml`의 실제 값. git에 없으므로 인계자에게 파일로 받습니다. 예시 파일의 좌표는 자리표시자라서 그대로는 회사 프로젝트가 빌드되지 않습니다.
- **`.env`에 넣을 값**: LLM 게이트웨이 주소와 키(`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`), IVAS 접속 값(`IVAS_BASE_URL`, `IVAS_USER_ID`, `IVAS_PASSWORD`).
- **클러스터 권한**: 네임스페이스 접근 권한과 이미지 저장소에 올릴 권한.
- **Maven**: 회사 Maven 저장소 접근 권한과 `settings.xml`.
- **관리자 페이지 비밀번호**.
- **KB**: PC와 클러스터의 KB 폴더 위치, 회사 표(`libraries.yml`, `jar_names.yml`)에 지금 들어 있는 내용.
- **올리고 배포하는 절차**: 코드를 회사 저장소에 올리는 브랜치, 검토 방법, 배포 승인.

### 1일차: 그림 잡기와 설치
1. 이 문서의 2절부터 5절, 14절을 읽습니다.
2. [00-what-sbmig-is.md](../../agent-doc/00-what-sbmig-is.md)와 `README.md`를 읽습니다.
3. 12절대로 설치하고 `sbmig version`과 `python -m pytest tests/docs -q`가 도는지 봅니다.
4. [codemap.html](../workflow/codemap.html)을 열고 `step_intake`를 찾아봅니다.

### 2일차: PC에서 한 번 돌려 보기
`fixtures/projects/pure-java`를 ZIP으로 만들어 화면에 올립니다. JDK 21, Maven, Maven Central에 닿는 네트워크가 필요합니다. 아래 설정은 LLM을 부르지 않는 로컬용입니다.

```powershell
New-Item -ItemType Directory -Force out | Out-Null
Compress-Archive -Force -Path fixtures\projects\pure-java -DestinationPath out\pure-java.zip
$env:JAVA21_HOME = "<JDK 21 폴더>"
$env:SBMIG_REPORT__LANGUAGE = "ko"
sbmig serve --port 8765 --out out/web --config artifacts.local-e2e.yml
```

macOS나 리눅스에서는 마지막 줄 앞을 모두 이렇게 바꿉니다. 마지막 줄은 같습니다.

```bash
mkdir -p out
(cd fixtures/projects && zip -r ../../out/pure-java.zip pure-java)
export JAVA21_HOME=<JDK 21 폴더>
export SBMIG_REPORT__LANGUAGE=ko
```

1. 브라우저에서 `http://127.0.0.1:8765`를 엽니다.
2. 「전체 진행」을 고르고 프로젝트명에 `first-run`을 적고 ZIP을 올립니다.
3. 단계 막대와 로그를 보면서 5절의 표와 맞춰 봅니다.
4. 끝나면 `out/web/` 아래 `first-run`으로 시작하는 폴더를 9절의 순서로 읽습니다.

> **참고** 이 설정의 LLM은 항상 「고칠 수 없음」이라고 답하는 가짜입니다. 그래서 LLM이 고쳐야 하는 오류는 남고 종료 코드 2로 끝나는 것이 자연스럽습니다. 남은 오류가 보고서, `errors.md`, 저널에 어떻게 적히는지 보기에 좋습니다. 이 실행에서는 남은 오류가 모두 차단으로 세어져 결과 줄에 `unresolved=0`, `blocked=10`으로 나오고, 한국어 보고서에서는 「진행하지 않은 항목」에 있습니다. KB는 `out/e2e/kb`에 쌓입니다. `SBMIG_REPORT__LANGUAGE`를 `ko`로 주지 않으면 보고서가 영어로 나옵니다.

### 3일차: 수정 루프와 KB
1. [04-cases-scripts-kb.md](../../agent-doc/04-cases-scripts-kb.md)를 읽습니다.
2. 같은 프로젝트를 녹화된 답과 함께 아래 명령으로 돌립니다. 스크립트로 고쳐지고 빌드가 통과해야 합니다. Bash가 없는 Windows에서는 건너뛰고 `fixtures/projects/pure-java/replay/`의 녹화된 답을 읽습니다. `JAVA21_HOME`은 터미널을 새로 열 때마다 다시 줘야 해서 명령에 함께 적었습니다.
3. `out/e2e/summary.md`를 보고, `out/e2e/kb-jaxb` 폴더에서 저장된 케이스와 스크립트를 엽니다.
4. `fixtures/projects/pure-java/expected.json`의 기대값과 비교합니다. 2일차 실행과 무엇이 달라졌는지 저널로 설명해 보세요.

```bash
JAVA21_HOME=<JDK 21 폴더> scripts/e2e.sh --skip-libs --only pure-java
```

### 4일차: 사내 프레임워크와 조치
1. [16-framework-upgrade.md](../../agent-doc/16-framework-upgrade.md)와 [11-remediations.md](../../agent-doc/11-remediations.md)를 읽습니다.
2. `fixtures/projects/fw-upgrade-basic/README.md`를 읽고 업그레이드가 무엇을 바꾸는지 봅니다. JDK 8도 있으면 앞의 e2e 명령에서 `--skip-libs`를 빼고, `JAVA8_HOME`도 주고, 이름을 `fw-upgrade-basic`으로 바꿔 돌립니다. 대역 라이브러리를 먼저 설치하기 때문에 JDK 8이 필요합니다.
3. `sbmig/remediations/chain.py`에서 시작해 조치 그래프를 따라갑니다.
4. 회사의 끝난 실행 하나를 관리자 페이지에서 「로그와 보고서」로 받아 9절의 순서로 읽습니다.

### 5일차: 작은 변경과 배포 읽기
1. 요청자 보고서의 문장 하나를 `sbmig/report/guide_ko.py`에서 고쳐 봅니다. `python -m pytest tests/report -q`로 어떤 테스트가 걸리는지 봅니다. 연습이면 되돌립니다.
2. `deploy/CHECKLIST.md`를 읽고 13절의 순서와 맞춰 봅니다.
3. 운영 담당과 함께 지금 떠 있는 버전을 화면 맨 아래에서 확인합니다.
4. 16절을 다시 읽고 먼저 할 일을 정합니다.

## 18. 문서 지도
| 문서 | 언제 보나 |
|---|---|
| `docs/handover/` | 처음 이어받을 때. 이 문서와 페이지, 발표 자료 |
| `agent-doc/` | 주제별 설명. 진단하거나 기능을 고칠 때 가장 먼저. 사내 LLM에 붙여 넣는 용도로도 씁니다 |
| `docs/workflow/` | 함수가 불리는 순서. 코드에서 자리를 찾을 때 |
| `docs/migration-agent/` | 이관 설계 전체와 담당자에게 보여 주는 발표 자료 |
| `docs/INTERFACES.md` | 계약의 원본. 매우 깁니다. 위의 주제 표에서 절 이름을 찾아 검색합니다. 뒤에 나오는 절이 앞의 절보다 우선합니다 |
| `docs/PLAN.md` | 작업 묶음마다의 결정과 상태. 왜 이렇게 했는지 찾을 때 |
| `docs/PROGRESS.md` | 만든 기능의 한국어 체크리스트. 현업에 설명할 때 |
| `docs/notes/` | 영역별 작업 메모. 그 영역을 고치기 전에 읽습니다 |
| `docs/RUNBOOK.md` | 명령, 설정, 증상별 대응 |
| `docs/FW-UPGRADE.md`, `docs/FW-CONVERT.md` | 사내 프레임워크 업그레이드와 전환의 전체 규칙 |
| `docs/ARCHITECTURE.md`, `docs/ERROR-HANDLING.md`, `docs/ADAPTERS.md` | 구조와 오류 처리의 개요, 다른 LLM이나 사내 에이전트를 붙이는 법 |
| `docs/RECIPES.md`, `docs/ADVISORIES.md`, `docs/FLEET.md` | 레시피, 라이브러리 안내, 여러 프로젝트 차례로 돌리기 |
| `docs/v2/`, `docs/kb-map/` | 지금 흐름을 정한 요청과 결정, 주석 규칙, KB 구조 그림 |
| `deploy/README.md`, `deploy/CHECKLIST.md`, `deploy/ENV.md` | 배포 설명, 따라 하는 순서, 환경 변수 표 |
| `fixtures/projects/README.md` | 픽스처 목록과 각각이 시험하는 것 |
| `script.md` | 회사 PC에서 실행 폴더를 확인하는 명령 |
| `CLAUDE.md` | AI 코딩 도구에게 주는 작업 규칙. 사람에게는 깨면 안 되는 규칙의 목록입니다 |

모르는 것이 있으면 이 순서로 찾으면 됩니다. 코드맵에서 함수를 찾고, `agent-doc/`에서 주제를 읽고, 이유가 궁금하면 `docs/PLAN.md`를 검색합니다.
