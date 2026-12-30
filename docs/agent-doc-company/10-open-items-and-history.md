# 열린 과제와 역사

> 다루는 것: sbmig가 어디까지 왔는지(v1 → v2 → v2.1 증분을 주제별로), 회사 실행에서 나온 진단 사례(증상 → 원인 → 만든 것), 사용자가 결정할 열린 과제, `docs/PLAN.md` / `docs/INTERFACES.md` 읽는 법. 이 팩에서 날짜와 버전 태그가 허용되는 유일한 파일이다.
> 언제 읽나: "왜 이렇게 만들어졌나", "이 기능은 언제 왜 들어왔나", "다음에 무엇을 하기로 했나"가 궁금할 때.
> 함께 읽을 파일: [08](08-dev-conventions-and-tests.md), [09](09-deploy-and-ops.md), [docs/PLAN.md](../PLAN.md), [docs/INTERFACES.md](../INTERFACES.md)

## 1. 큰 줄기

| 시기 | 이름 | 무엇이었나 |
|---|---|---|
| 2026-10-18 … 10-26 | v1 (git 태그 `company-v1`, `main`) | 결정적 핸들러 32개, KB 레시피, SEARCH/REPLACE 패치로 고치는 LLM, 라운드 1~10 (어댑터 경계, 레시피 카탈로그, 플릿, 라이브러리 권고 + 인수인계, LangGraph 엔진 + 웹 UI, 회사 레이아웃, 오류 케이스 카탈로그) |
| 2026-10-26 … 10-27 | v2 (브랜치 `flow-v2`) | 현업 요청 "레시피가 무엇을 바꿀지 모르니 넣지 않는다": OpenRewrite 1회(Java 21 / jakarta / Boot 4 레시피만), 회사 재구성, LLM 구조 검토, `mvn clean package`, 빌드 오류마다 LLM이 쓴 Python 수정 스크립트, 오류 케이스(L2 서명)별로 KB에 저장해 다음 프로젝트가 재사용. v1 코드 삭제 |
| 2026-10-27 … 11-04 | v2.1d … v2.1z-u | 회사 실행에서 나온 문제를 하나씩 막은 증분들(아래 2절) |

v1이 실패한 이전 사내 에이전트의 두 원인(빌드를 돌리지 않고 "끝났다"고 한 LLM, 작은 LLM의 약한 레시피 선택)을 피하려고 만든 원칙
(결정적 계획, 빌드로 판정하는 실행)은 v2에서도 그대로다. 설계 결정의 원문은 `docs/v2/PLAN-v2.md`, v2.1의 계획은 `docs/v2/PLAN-v2.1.md`.

## 2. v2.1 증분을 주제별로

각 행의 "읽을 곳"은 `docs/INTERFACES.md`의 절 제목(같은 이름의 Status 표가 `docs/PLAN.md`에도 있다).

| 주제 | 무엇을 바꿨나 (지금 동작) | 읽을 곳 |
|---|---|---|
| 버전 정책 | LLM이 스스로 메이저를 올리거나 라이브러리를 바꾸지 않는다. as-is 부모가 관리하던 버전은 as-is 유효 pom에서 옮겨 고정, 버전 없는 의존성은 LLM 없이 채움(`sbmig-version`), 모르면 `null`. 재구성 전 빌드 없음, 회사 부모 체인의 사실은 그 pom들에서 읽음(Boot BOM 포함), 체인이 관리하지 않는 버전은 목표 Boot BOM을 따름, as-is 버전 속성·고아 속성·체인을 가리는 관리 항목 제거 | v2.1d, v2.1l, v2.1o, v2.1p, v2.1s, v2.1t, v2.1z-k, v2.1z-l |
| 리소스·JSP·레거시 컨텍스트 | 필터링되는 바이너리는 `nonFilteredFileExtensions`(내용 기반), JSP의 javax를 jakarta로, 선택 사내 아티팩트의 트리거(`when_present`), 레거시 Spring 컨텍스트 스위치 | v2.1h, v2.1m, v2.1n, v2.1u … v2.1y |
| 동봉 jar | pom이 선언하지 않은 트리 안의 jar(WEB-INF/lib의 벤더 jar)를 첫 빌드 전에 연결, 목표 체인이 관리하는 g:a는 연결 안 함, 사전 시도 `sbmig-bundled`는 안전망([06](06-company-rules-restructure.md) 6절) | v2.1z-i, v2.1z-j |
| javax / jakarta 라이브러리 | sbmig가 jakarta 빌드를 저장소 집합에서 직접 찾아 LLM 없이 교체(`sbmig-jakarta`), 진단 명령 `sbmig repo-probe`([06](06-company-rules-restructure.md) 7절) | v2.1z-e |
| 접수 규칙 | Ant 프로젝트는 받지 않고 안내 문구 "Maven 변환 후 신청 부탁드립니다."를 보인다(2026-11-12 회사 결정, v2.1z-aj; v2.1j의 pom 합성은 `intake.ant_to_maven: true`로 남음); 루트 pom 없는 트리는 집계 pom 생성, 리액터 중복 제거(v2.1k, 외톨이 집계 pom은 2026-11-02); 소스가 모듈 밖에 있는 속 빈 리액터는 성공이 아님(v2.1z-c); Oracle ADF는 증거 2종 이상이면 변환 불가로 멈춤(v2.1z-d); IDE 출력·백업 폴더의 떠도는 pom 복사본은 모듈이 아님(v2.1z-h) | v2.1j, v2.1k, v2.1z-c, v2.1z-d, v2.1z-h, v2.1z-aj |
| 수정 사다리 | 재사용, 보강, 신규 순, 케이스당 LLM 20회 / 보강 15회(넉넉히 잡고 줄여 갈 값), 거절 1회면 `needs_owner`, 직접 편집 4회, 비교용 스위치(`fix.mode`, `--no-kb`) 삭제, 리액터 artifactId를 케이스 키에서 `<module>`로 가림, 진동 상한 설정화 | v2.1i(삭제된 것), v2.1z |
| LLM 게이트웨이 | legacy 모양 `{model, messages, need_origin}`, 사내 GPT agent 게이트웨이(`llm.gateway: agent`: asset id, `params.role`, 토큰 교환), 게이트웨이가 돌려준 `session_id`를 다시 보내 세션을 잇는 배관(`thread_id` 폐기), 케이스 스레드(`llm.case_thread`, 기본 꺼짐: 케이스의 보강은 같은 세션에 변화분만), URL 안의 asset id, 세션은 모델을 못 바꾸므로 모델이 바뀌는 요청은 새 세션 | v2.1z-m, v2.1z-n, v2.1z-o, v2.1z-p, v2.1z-q, v2.1z-x |
| 배포 | 이미지 둘(`Dockerfile.web` + DB, `.build`), 웹 UI Deployment, 인프라 가이드의 요청별 Job(`deploy/docker/run-job.sh`, `deploy/k8s/80-build-job.template.yaml`), 실행 전후 훅. 빌더 파드에 exec 하던 레이아웃은 Job 모델이 나오며 삭제, `deploy/` 주석 한국어 | v2.1z-r, v2.1z-s, v2.1z-t, v2.1z-u |
| Job 디스패치 검토 (2026-11-10) | 배포팀 명세를 옮긴 Main / Worker 코드(v2.1z-ac) 리뷰의 네 지적과 회귀 하나: ① 다음 실행은 앞 Job이 끝난 것을 API로 확인한 뒤 ② 라벨 없는 Job은 남의 것 ③ Worker가 자기 환경 변수를 그 Job을 만든 Main의 것과 대조 ④ 비밀 값은 쓰는 순간 지운다(넷 모두 지금 규칙은 [09](09-deploy-and-ops.md) 5절 "Job 모드가 지키는 넷"). 회귀: local-job이 Job 틀의 컨테이너 경로를 PC 실행에 넘기던 것, 이제 실행별 값만 | v2.1z-ac, v2.1z-ad |
| 동시 Job (2026-11-10) | 웹 파드가 Job을 `SBMIG_JOB_MAX_PARALLEL` 건까지 돌린다(코드 기본 1, 매니페스트 3). 올린 순서, 자리 번호(`control/state.json`의 `slot`, Job env `SBMIG_JOB_SLOT`), 2번 자리부터 Maven 저장소 `repository-slot<k>`(저널 `worker_slot`). 화면에 순번(`queue.position`). KB는 폴더 하나, 쓰기는 모두 `<kb>/.lock` 안, 새 파일은 "없을 때만 만들기". 회사 NFS는 아직 안 잼 | v2.1z-ae |
| 동시 Job 검토 (2026-11-10) | 다섯 갈래 검토, 재현된 것만 고침: 끝 상태를 적은 뒤에 자리를 비움, 복구는 적힌 자리 번호를 지킴, 이상한 API 응답은 "API 불가", 끝나는 중인 `Failed` Job은 끝난 것이 아님, 대기 중 멈춤은 바로 줄에서 빠짐; Worker는 SIGTERM에 Maven까지 멈춤; KB는 있다는 `case.json`을 덮어쓰지 않음(`CaseUnreadable`), `.lock.breaker`, `keep_alive`; 게이트웨이 429는 `llm.busy_wait_seconds`까지 대기, 새 토큰의 401은 `llm.auth_retries`번 | v2.1z-af |
| 못 뜨는 빌드 파드 (2026-11-17) | 회사 클러스터에서 한 파드가 28분 동안 `ContainerCreating`. 멈춤: Job이 `Creating` / `Pending`이면 유예 없이 우리 라벨의 Job을 지우고 사라질 때까지 기다려 `stopped`(저널 `job_deleted_before_start`); 실행 중인 파드는 `SBMIG_JOB_STOP_GRACE_S`, 조치 재개 파드는 지우지 않는다. `SBMIG_JOB_PENDING_NOTICE_S`(300초, 0 = 끔) 넘게 못 뜨면 웹 파드가 이유를 찾아(대기 이유, `PodScheduled=False`, 파드 Events 순) 화면에 「빌드 파드가 아직 시작되지 못했습니다(N분째).」와 이유, `status()`의 `job.pending`, 저널 `job_pod_pending`. 알림만 한다. 운영자 표: `deploy/README.md` §3 | v2.1z-aq |
| 실행 방식과 화면 (2026-11-12) | 실행 방식 두 가지: `full`(이관, 성공하면 취약점 조치) / `remediation`(이관 없이 올린 프로젝트를 그대로 조치, 이미 이관된 프로젝트를 다시 점검할 때). `sbmig run --flow`, `POST /api/runs?flow=`, 화면의 전체 진행 / 취약점 해결, Job env `SBMIG_FLOW`. 화면 머리 이름 `panacea-remediating-oss`(임시), 접수 거절 사유를 문장으로 | v2.1z-aj |
| 사내 프레임워크 프로젝트 (2026-11-15) | 사내 프레임워크 아티팩트를 쓰는 프로젝트는 범위 `jdk-jakarta`: `framework.recipe_sets`의 레시피, as-is `provided` scope 되돌리기, JSP 이름 바꾸기, 빌드, 이어지는 조치. 재구성·구조 검토 없음, 부모 pom·프레임워크 버전 유지. 찾는 곳은 직접 선언, 부모 pom 상속, 동봉 jar, 간접 의존성(`dependency:tree` 1회). 결과 줄 `scope=jdk-jakarta`, 조치의 사내 그룹 `framework` | v2.1z-ak |
| 사내 프레임워크 프로젝트: 변환만, 이름 표시 (2026-11-19) | 사용자: "사내 프레임워크는 llm도 돌리지 말고 그냥 jdk - jakarta까지만 하고 파일을 내려주도록 하자." 변환 뒤 빌드 1회, 오류는 고치지 않는다(지금의 기본, 다음 날 잠깐 바뀌었다 돌아옴: 아래 두 행). 같은 날 사용자: "취약점은 빌드가 실패해도 이어가도록! 어차피 오픈소스 라이브러리 검사라!" 조치는 빌드가 실패해도 이어서 돈다(11의 1.1). 이름을 넣은 문장 "<이름> 프레임워크는 JDK 21, Jakarta만 적용합니다."를 보고서와 화면에 강조 | v2.1z-aw |
| pom 없는 라이브러리 (2026-11-19) | 회사 클러스터: jar만 있는 사내 라이브러리의 pom을 Central 프록시가 502로 답해 빌드가 멈춤(전송 오류 하나면 Maven이 멈춤; Maven 3.9.10으로 잼). 사용자: "… 이거는 해결 방법이 없어?" 증명된 경우만 로컬 저장소에 최소 pom을 쓰고 한 번 더(`build.pomless_stub`, [07](07-config-and-knowledge.md)). system scope jar 안은 버림(WAR에 안 들어감) | v2.1z-ax |
| 선언과 바이트가 다른 pom, 실패한 변환 (2026-11-19) | 회사 클러스터: UTF-8 선언 아래 MS949 한글인 pom을 조치가 「읽을 수 없는 pom」으로 거절, OpenRewrite도 실패했는데 실행은 `exit=0 build=ok`. 조치는 Maven이 읽는 pom을 모두 읽고, 변환 전에 pom 인코딩을 맞추며([07](07-config-and-knowledge.md)), 실패한 변환은 `rewrite-failed`, 변환만 하는 실행은 성공이 아니다([00](00-what-sbmig-is.md)) | v2.1z-ay |
| 화면: 멈춘 실행은 주황, 지난 실행 3일 (2026-11-19) | 사용자: "중단 요청은 … 주황색으로 바꿔줘 ㅠ 너무 빨가니까 문제 투성이 에이전트 같아 ㅠㅠ 지난 실행은 3일치만 …" `user_stop`은 주의 색, `GET /api/runs?days=3`과 문구 「최근 3일 내에 등록한 프로젝트만 보입니다.」, 「이전 실행 보기」([09](09-deploy-and-ops.md)) | v2.1z-az |
| 조치의 승인 단계 없앰 (2026-11-19) | 사용자: "우리 approval awaiting 기능 아예 빼버리자. 이렇게 안쓸거래. 환경변수도 없애고 기능도 없애고 화면에 보여주는것도 없애버리게!" 상태·설정·환경 변수·API·화면을 없애고 모든 제안을 적용한다. 옛 설정은 WARNING으로 무시([11](11-remediations.md) 3절) | v2.1z-ba |
| IVAS 파일 컴포넌트 (2026-11-19) | matchedfiles 주소 오타 `filecomponent`(404)를 `filecomponents`로, ID는 ossId이고 `|`도 받는다(사용자 확인). 사용자: "우리 백엔드로직만 라이브러리 검사하고 프론트는 검사 안하려고 하는데 … 이건 적용은 하지말고 리포트만 보내도록 할까?" 파일 발견은 보고서에만(`remediation.file_components: report`, [11](11-remediations.md) 2절) | v2.1z-bc |
| 업로드에 프로젝트명 필수 (2026-11-19) | 사용자: "우리 접수 받을때 파일 올리고 프로젝트명 안적으면 거절당하게 … 프론트, 백엔드 둘 다 체크 하도록!", 이어서 "영어랑 _, - 로만 허용 … 리눅스에서 쉘 접속 했을때 치기 귀찮아서! 공백도 비허용!" 숫자도 허용(사용자에게 알림). 이름이 없거나 안 맞으면 화면·서버가 거절, 실행 폴더는 `<프로젝트명>-…`([09](09-deploy-and-ops.md) 1절) | v2.1z-be |
| 모듈 하나인 Boot 앱 나누기 (2026-11-19) | 사용자: "parent가 spring boot로 시작하는 프로젝트가 xxx-boot만 생성되었는데 여기 정적자원이랑 다 있거든!? … 이 케이스를 생각을 못했네!" 루트 pom이 곧 앱인 Boot 프로젝트를 `{name}-boot`로 감싸던 것을 boot / 소스 / front 세 모듈로 나눈다(`layout.boot_single_module: split`, 예전 처리는 `wrap`). 모듈 이름은 레이아웃 설정에서 온다(사용자에게 알림). [14](14-boot-single-module-split.md) | v2.1z-bf |
| 보고서 보기, 받는 이름, 모델 이름 (2026-11-20) | md 뷰어, 보고서 이름 구분, 모델 이름은 role. [01](01-repo-map.md), [05](05-llm-gateway-and-prompts.md) 9.1. 한계: Edge 미확인, `unknown`은 추정 | v2.1z-bg |
| 올린 ZIP의 산출물 (2026-11-20) | `target/`이 든 ZIP이 빌드 실패 뒤 `internal_error`. 접수가 뺌([11](11-remediations.md)) | v2.1z-bh |
| 빌드 오류 수정: 프레임워크와 조치 (2026-11-20) | 사용자: "remediation 쪽도 버전 올라갔을때 에러가 나올 수 있으니 llm 수정기능 붙여달라고 한다. 사내 프레임워크 … 도 llm로 빌드 수정 기능 넣어달래. …" `framework.fix_loop` 기본 true는 같은 날 다시 false(다음 행; 스위치와 "빌드가 실패해도 조치"는 남음, [13](13-framework-projects.md) 5절). 조치의 후보 빌드가 실패하면 수정 루프(`remediation.fix_loop`, 소스만, [11](11-remediations.md) 2절). 클러스터 미확인 | v2.1z-bi |
| 조치 수정 루프 검토 다섯 번, 검증 두 번, 실제 Maven 시험 네 번(이관 실행 하나 포함) (2026-11-20) | 사용자: "고칠 수 있는거 꼼꼼히 고치고 가자! 사내 프레임워크는 … 일단 다시 disable", `framework.fix_loop` 기본 false. 재현한 것만 고침: 작업 복사본, 덮어쓰기로만 바뀌는 후보, 멈춰도 고침 유지, 빌드마다 맞춤, `fix.patch` 하나; 셋째 완성 증명; 넷째 결과 ZIP 교체 한 번, 끝 상태 보고서, 검사용 ZIP; 다섯째 교체 기록, 다시 올리지 않는 재진입, 웹 파드의 끝 상태 복구, 모르는 사용량, LLM 요청 앞 중지·시간 확인(이관 루프도); 검증·시험: 재개 때 루프 건너뜀(사유 글자 대신 표식 `ended_round`), 망가진 저널 = 알 수 없음, 한도 1분도 시작, 실패한 호출은 따로 한 행([11](11-remediations.md) 2절). 네 시험 모두 예상대로 | v2.1z-bj, v2.1z-bk, v2.1z-bm, v2.1z-bn, v2.1z-bo, v2.1z-bp |
| 화면: 보고서 둘, 줄인 영역, 조치 보고서 제목 (2026-11-20) | 사용자: "보고서는 migration, remediation 각각 따로 보여질 수 있도록!", "관리자에서 로그 파일들 받을 수 있으니까 그 밖의 파일 영역은 빼달래! 고급설정 영역이 빼줘!" 미리보기 둘(조치는 `remediation/report.md` 그대로), 「보고서 보기」 단추 없음, 고급 설정 숨김, 그 밖의 파일 목록 없음, 조치만 한 실행의 두 보고서 제목은 입력한 프로젝트명([09](09-deploy-and-ops.md), [12](12-remediation-report.md)) | v2.1z-bl |
| 안전한 정리 (2026-11-22) | 실행 목록은 실행 하나 때문에 500을 내지 않음([09](09-deploy-and-ops.md)), 프레임워크 가드는 검사를 끝내지 못한 시도를 되돌림([13](13-framework-projects.md) 5절), `TypeError` 뒤 빌드를 다시 돌리지 않음, 안 쓰는 코드·키 삭제, 이미지에서 문서·캐시 제외 | v2.1z-br |
| 파일 내용을 담는 답의 NaN (2026-11-22) | 실행 상태·업로드·코드 변경·관리자 사용량의 답과 이벤트 `status`는 NaN·무한대를 null로([09](09-deploy-and-ops.md)), `intake.sync_tree` 삭제. pom 오류뿐이면 수정 루프를 건너뛰는 규칙은 검토 뒤 뺌 | v2.1z-bs |
| 한국어 보고서 = 요청자용 안내서 (2026-11-18) | 현업: 보고서가 기계 출력 같다, 요청한 담당자에게 "이렇게 바꿨고 이것을 확인해 달라"고 주는 글이어야 한다. `report.language: ko`의 report.md는 `sbmig/report/guide_ko.py`가 한국어로 직접 쓴다(절 순서는 [03](03-run-debug-and-logs.md) 3.1, 순변경 diff는 `sbmig/report/changes.py`). 해결된 오류·시도·라운드는 보고서에 없고 `errors.md` / `errors.jsonl`에 있다. 권고의 한국어 문구(`title_ko` …), 수정·구조 검토 프롬프트의 설명도 보고서 언어로. `en`은 진단용 배치 그대로 | v2.1z-as |
| 전체 코드 검토 (2026-11-18) | 사용자: "전체 코드 검사 한번 해보자! 문제될 사항들이 보이는지 비어있는곳이 있는지!" 검토 일곱 갈래 + 남은 모듈, 재현한 뒤 시험부터 고침. 실행([02](02-flow-and-nodes.md), [03](03-run-debug-and-logs.md)): 늦은 멈춤 요청, 루프 끝의 되돌림(`no_change` / `inconclusive`), 답 없는 저장소 = `repository_unreachable`, 실패한 재구성 되돌림, `framework-unchecked`. 프로젝트 쪽: 회사 부모마다 따로 관리 버전, 저장소 조회의 세 답, 물려받은 빌드 디렉토리로 속 빈 리액터 판정, pom 밖에서 쓰는 속성은 남김, 인코딩 표본 몫. LLM: 못 읽거나 잘린 구조 검토 답은 재시도, 토큰 교환 실패는 LLM 장애, 잘린 스크립트는 쓰지 않음, `case.json`의 모르는 필드 유지. 조치: "해결" = 재검사에서 사라짐, 잘못된 버전을 막는 계획 규칙 여섯, 모든 조치에 `remediation.log`. 웹: 다른 사이트 요청 403, 빌드 식별값과 Job 생성 때의 고정값, ZIP 풀기 한도, 업로드 전 여유 공간(507), JSON 정제, 명시 값이 환경 값을 이김, `sbmig clean`의 업로드 인식 | v2.1z-av |
| Job 틀은 이미지 안의 사본, 못 뜨는 파드 알림 5분 (2026-11-18) | 81을 고쳐 이미지를 올렸는데 빌드 파드가 옛 값으로 떴다(40이 손으로 만드는 ConfigMap을 읽었다). 이제 웹 파드는 이미지 안의 틀을 읽는다(ConfigMap은 40의 주석 대안, 바꾼 뒤 할 일·시작 검증은 [09](09-deploy-and-ops.md)). 정상 파드도 3분 넘게 걸려 `SBMIG_JOB_PENDING_NOTICE_S` 기본을 300초로 | - |
| KB 학습 기록 | 시도가 왜 실패했는지, 수정 전·후 코드, 시도 없이 해결된 오류의 해결자 | v2.1e, v2.1f |

## 3. 회사 실행에서 배운 것 — 진단의 실제 예

회사 PC는 복사·붙여넣기가 안 돼서 진단은 사용자가 옮겨 적은 몇 줄(`SBMIG-RESULT`, Handover 첫 줄, 저널 이벤트, `[ERROR]` 줄, 실행 디렉토리의
git 기록)로 했다. 실제 벤더 좌표는 안 적는다.

(a) 사내 암호화 jar: 동봉 jar (2026-11-04)
- 증상: `spring_legacy` WAR이 `package com….crypto.seed does not exist`로 실패, 수정 LLM이 "좌표를 모른다"며 거절, BLOCKED `needs_owner` 8건.
- 원인: 사내 암호화·SSO jar가 `src/main/webapp/WEB-INF/lib/`에 있었고(pom.properties 없음) 어떤 pom도 선언하지 않았다. IDE 빌드만 보았고
  Maven은 몰랐다. 재구성이 그 폴더를 back 모듈로 옮겼고, LLM은 jar가 있다는 사실을 몰랐다.
- 만든 것: 동봉 jar 스캔, 재구성 때 연결(`layout.wire_bundled_jars`), 사전 시도([06](06-company-rules-restructure.md) 6절), 프롬프트에 "프로젝트가 이 패키지를 제공하는 jar를 동봉한다"는 사실, 그 상황의 좌표 거절은
  받아들이지 않음. 픽스처 `webapp-bundled-jar`. 같은 날 사용자 지적: 찾은 jar를 전부 연결하는 것은 안티패턴, 대체됨(목표 체인이 관리하는 옛
  Spring jar 등)·컨테이너 API·참조 없는 jar는 건드리지 않고 이름만 적는다.

(b) 남은 버전 속성: 고아 속성 + 관리 항목 정리 (2026-11-04)
- 증상: 재실행 뒤 boot pom에 as-is `java-version=1.8`, Spring Security 4.2.x를 가리키는 속성이 남고, Security가 7.x가 아니라 4.2.x로 해석.
- 원인: 이름 규칙 정리가 as-is의 독특한 철자를 놓쳤다. 또 역할 부모 모듈이 받은 as-is `<dependencyManagement>` 항목이 가져온 Boot BOM보다
  우선해(자기 항목이 이김) 옛 버전이 살아남았다.
- 만든 것: 값 기반 고아 속성 제거, 체인·Boot BOM이 관리하는 자기 관리 항목 제거, 다른 라인의 Spring 계열 고정은 구조 검토의 critical([06](06-company-rules-restructure.md) 5절). (`docs/INTERFACES.md` v2.1z-k, v2.1z-l)

(c) Spring Mobile: 직접 편집 + 노트 (2026-11-04)
- 증상: `org.springframework.mobile`이 "jakarta 빌드 없음"으로만 차단, 한 케이스가 스크립트, 보강, 되돌리기로 LLM 20회를 썼다.
- 원인: EOL 라이브러리이고 대체는 프로젝트 코드(작은 장치 판별기)를 쓰는 일이라 재사용할 스크립트가 아님.
- 만든 것: 차단 줄이 EOL 권고와 대체품을 말함, 동봉 jar로 들어온 라이브러리도 권고와 맞춤, `knowledge/notes/spring-mobile.md`(바이트코드 변환 금지,
  호환 대체 작성), 답은 `<no_script>` + `<edits>`로 받고 `script.max_edit_tries_per_case`(4)로 제한.

(d) spring-dao 같은 없어진 아티팩트: 제거 노트 (2026-11-04)
- 증상: 목표 라인에 없는 옛 Spring 아티팩트에 버전을 박으려 했다.
- 만든 것: `knowledge/notes/spring-removed-artifacts.md`(지우고 옮길 것), 관리되지 않는 그런 아티팩트에 버전을 고정하지 않음.

(e) `parent-chain-no-boot-bom` (2026-10-30)
- 증상: 저널 `parent_chain_facts … boot_bom_added: true`, 이관된 pom에 서로 다른 명시적 Boot 버전이 섞여 남음.
- 원인: 회사 base-parent 체인이 `spring-boot.version` 속성만 선언하고 Boot BOM을 import 하지 않아 Boot 아티팩트를 관리하는 것이 없었다.
- 만든 것: 경고 플래그 `parent-chain-no-boot-bom`(Handover 첫 후속 과제, `attn=`), 사용자가 base-parent를 고칠 수 없어서 `auto` 모드가 역할 모듈
  pom에 `spring-boot-dependencies:${spring-boot.version}` import를 더함(v2.1s, v2.1t). 근본 해결은 4절.

(f) 떠도는 pom 복사본 (2026-11-03): `Project '…-boot:…' is duplicated in the reactor`로 0회 시도 종료. 입력 zip에 boot 모듈의 통째 복사
(`boot/bin/`)가 있었고, 구조 검토 LLM이 그것을 "목록에 없는 모듈"로 등록했다. 진단은 `git log -S "<module>…" -- pom.xml`로 그 줄을 쓴 커밋
(`review: …`)을 찾아서 했다. 만든 것: `stray_pom_copies`, 접수 단계 무시, 검토의 불변조건 재검사.

## 4. 열린 과제 (사용자가 결정)

| 과제 | 상태 |
|---|---|
| 케이스 스레드 측정 | 있고 기본 꺼짐. 세션의 이전 턴이 어떻게 과금되는지 문서가 없어 턴마다 `sent N chars → prompt_tokens=K`를 로그로 남겨 측정 중. 켤지는 회사 실행의 수치를 보고 |
| KB 케이스 키의 남은 뭉침 | 서명 규칙 버전과 재서명, 라이브러리 타입 멤버의 주인 타입 키, 정확 일치 보호는 있다(`04` 9절). 남은 것: 프로젝트 소유 타입의 멤버(`…|cannot_find_symbol|save`), 문법 오류(`';' expected`), `unreported exception <타입>`은 이름·문구만으로 묶인다. 회사 KB에서 실제로 잘못 재사용된 사례를 보고 다음 규칙 버전을 정한다 |
| 웹 UI의 Job 디스패치 모드 | 있음(2026-11-05, 2절 "Job 디스패치 검토", "동시 Job"). 남은 것: 회사 클러스터·NFS 실측(RWX·이미지·권한, 세 파드 동시 실행, KB 잠금), 게이트웨이의 동시 호출 한도 확인, 외부 접수 API(`docs/v2/API-MIGRATIONS-KO.md`) |
| Job 모드의 알려진 한계 (2026-11-10 검토 뒤) | (1) 끊긴 생성 요청이 확인 질의(`CREATE_CONFIRM_POLLS`) 뒤 늦게 닿으면 Main이 실패로 끝내고 차례를 넘긴 뒤 Job이 생길 수 있다 (2) 영구히 닿지 않는 쿠버네티스 API는 Main의 접근을 고칠 때까지 큐를 멈춘다 (3) 콘솔에서 접혀 두 줄에 걸친 비밀 값은 줄 단위 정제가 놓친다(Worker는 자식에 넓은 `COLUMNS`) (4) 자식 안에서 생긴 토큰은 Worker의 파이프 정제기가 모른다(로그 줄은 자식의 훅이 지운다) (5) 6자 미만 비밀은 안 지운다(`IVAS_USER_ID`만 4자부터, 낱말 하나일 때만) (6) `logs/`의 Maven 출력은 마지막 단계에서만 지운다 (7) uvicorn 접근 로그와 (8) `deploy/docker/run-job.sh` 자신의 셸 출력은 정제하지 않는다 (9) 환경 대조는 비밀로 보이는 이름(`LLM_TOKEN_URL` 포함, 그 값은 출력에서 `***`)과 프록시 변수를 비교하지 않는다 |
| LLM에게 as-is 보기 | 첫 커밋(as-is 스냅샷)의 파일을 `asis:<path>`로 보여 주고 오류 파일의 as-is → 지금 diff를 자동으로 주는 아이디어, 케이스 스레드 증분에 포함 예정 |
| 소스 채택(트리 프로필) | 속 빈 리액터처럼 소스가 모듈 밖(`DEV/`, `STATIC/`)에 있는 트리를 모듈에 매핑. 다음 증분으로 합의됨 |
| MSA의 비-Boot WAR 서비스 | boot 부모만 주고 Boot 앱·레이아웃 분할은 안 함. "비-boot war는 일단 그대로"; 실제 프로젝트를 먼저 본다 |
| 사다리 상한 낮추기 | LLM 20 / 보강 15는 넉넉한 값. 회사 실행에서 케이스마다 필요한 수를 보고 줄인다 |
| pom 없는 라이브러리의 진짜 pom | 서버에 쓴 최소 pom은 의존성이 없어 그 라이브러리가 끌고 오는 것을 Maven이 모른다. 오래 갈 해결은 라이브러리 담당자가 저장소에 pom을 올리는 것이고, 그 뒤 서버의 최소 pom을 지운다(`deploy/README.md` §3) |
| 최소 pom과 변환 실패의 남은 자리 | 취약점 해결만 하는 실행은 최소 pom을 쓰고도 저널과 로그에만 남긴다(보고서·플래그 없음). 플릿 요약(`sbmig/fleet/runner.py`)은 `report.success`로 칸을 정해, 빌드는 통과했지만 변환이 실패한 프레임워크 실행을 빌드 실패로 적는다 |
| 회사 환경에서 확인할 것 | `docs/RUNBOOK.md` §0(JDK 21, Maven 3.9, Nexus가 프록시해야 할 것: OpenRewrite 플러그인·레시피 BOM 3.37.0, Boot 4.1.0, jakarta.*); 첫 v2 실행은 같은 프로젝트로 `company-v1`과 비교 |
| base-parent의 Boot BOM | 회사(부모 소유자)가 base-parent에 import를 더한다. 그 전까지 `artifacts.parent_manages_spring_boot: false` |
| 그대로 두기로 한 것 (2026-11-18 검토, 사용자 결정) | (1) 두 번째 웹 파드는 감지하지 않는다: Deployment의 `replicas: 1`과 `strategy: Recreate`가 하나로 지킨다(바꾸지 않는다; 둘이면 자리 번호가 겹쳐 한 Maven 저장소를 둘이 쓴다) (2) 오래된 실행 폴더(`/data/out/<run id>`)를 지우는 것이 없다(`sbmig clean`은 손으로, 프로젝트 사본·업로드만), 볼륨이 차면 업로드는 507 (3) 최종 빌드가 `target/` 밖에 남긴 추적 안 되는 파일(`node/`, `node_modules/`, shade의 `dependency-reduced-pom.xml`)은 `result.zip`과 조치의 소스 ZIP에 들어간다(코드 변경 화면에는 없음) (4) 열린 모드의 관리자 비밀번호는 모아 보기만 막는다 |
| 모듈 하나인 Boot 앱 나누기의 한계 | 계획 노트와 다른 front 판정, 테스트의 classpath 읽기, `@Import` 스캔, `front_module: null` + WAR, `boot_as_is: layout`의 정적 파일([14](14-boot-single-module-split.md) 5절) |
| `target/`이 든 업로드 | 빼고 받을지 거절할지 사용자가 2026-11-23(월) 현업에 묻는다. 그때까지 지금대로 |
| 조치 수정 루프의 남은 한계 | 고침 파일이 사라지면 루프 한 번 더; 확인 실패 저장 뒤 끝나면 `fixed/`·`fix.patch` 남음; 업로드 칩에 모르는 사용량 표시 없음; 웹 복구 최대 600초 대기; 죽을 때 LLM 호출은 안 셈; 가격 없는 아는 행이면 비용 비어 있음; 루프 저널은 시간 초과를 중지 요청으로 적음 |
| 검토 뒤 남은 작은 한계 | `errors.jsonl`의 `ErrorEntry` / `FixTry`는 안쪽 모르는 키를 다시 쓸 때 잃는다(`case.json`은 지킨다); 프레임워크 가드는 g:a가 패턴에 맞지 않는 BOM import를 프레임워크 관리로 알아보지 못한다 |

## 5. `docs/PLAN.md`와 `docs/INTERFACES.md` 읽는 법

- `docs/PLAN.md`는 라운드마다 "Status — <날짜>, <라운드>" 표 하나다. 최신이 맨 아래. 각 행은 증분 / 산출물 / 어디(파일) / 상태이고,
  표 아래에 열린 과제가 붙는다. v2 이후는 "Status — 2026-10-27, v2" 부터.
- `docs/INTERFACES.md`는 계약(모델 필드, 설정 키, CLI, 보고서, 저널 이벤트)이다. 맨 위 주제별 절 지도, "Base contracts"(v2 전에 정해져
  지금도 쓰는 것), "v2 — flow-v2", 그 뒤 증분마다 한 절. 같은 주제가 여러 절에 나오면 뒤의 절이 이긴다(예: v2.1i의 `fix.mode`는 v2.1z에서 삭제).
- 둘 다 수천 줄이다. 절 제목으로 찾는다: `grep -n "^## " docs/INTERFACES.md`.
- 불변조건은 [00-what-sbmig-is.md](00-what-sbmig-is.md) 4절에, 현황·후속 과제는 `docs/notes/`에 있다. 문서와 코드가 다르면 코드가 사실이다.

## 확인하는 법

```bash
git tag | grep company-v1
grep -n "^## Status" docs/PLAN.md | tail -15
grep -n "^## v2" docs/INTERFACES.md
grep -n "PARENT_NO_BOOT_BOM_FLAG\s*=" sbmig/restructure/restructurer.py
grep -n "def stray_pom_copies" sbmig/analyze/pom_parser.py
grep -n "case_thread\|thread_fallback_full" sbmig/core/config.py
grep -n "CREATE_CONFIRM_POLLS\|API_REMIND_S\|HOLD_WARN_S" sbmig/web/runs.py; grep -n "ENV_PIN_POLICY_ENV" sbmig/web/contract.py
grep -n "as-is view for the LLM" docs/INTERFACES.md
grep -n "Open items" -A12 docs/PLAN.md | tail -14
ls knowledge/notes/spring-mobile.md knowledge/notes/spring-removed-artifacts.md fixtures/projects/webapp-bundled-jar
```
