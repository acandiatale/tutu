# 02. 일반 프로젝트의 이관 흐름 (접수부터 보고서까지)

이 문서는 사내 프레임워크를 쓰지 않는 Maven 프로젝트를 JDK 21과 Spring Boot로 옮길 때, 실행 한 번이 어떤 함수를 어떤 순서로 부르는지 설명합니다.
`Orchestrator.step_intake`에서 시작해 `Orchestrator._finalize`에서 끝납니다.
단계마다 부르는 함수를 표에 적었습니다. 표에 적힌 파일을 열어 두고 함께 읽으세요.

- 먼저 읽을 문서는 [01-entry.md](01-entry.md)입니다. 웹 서버, 빌드 파드, 작업 폴더, 그래프 엔진이 `Orchestrator`를 어떻게 부르는지 설명합니다.
- 빌드가 실패했을 때 도는 수정 루프는 분량이 많아 [02b-migration-fix-loop.md](02b-migration-fix-loop.md)에 따로 적었습니다.
- 사내 프레임워크 프로젝트가 이 흐름과 다르게 가는 곳은 [03-migration-framework.md](03-migration-framework.md)에 있습니다.
- 이관이 끝난 뒤 이어지는 취약점 조치는 [04-remediation.md](04-remediation.md)에서 다룹니다.

표의 `파일`은 저장소 안의 경로입니다. `순서`가 `2.1`이면 2번 함수가 안에서 부르는 함수라는 뜻입니다.
작은 도우미 함수와 설정만 읽는 함수는 표에 넣지 않았습니다.

이 문서에 자주 나오는 말은 다음과 같습니다.
- as-is: 올린 그대로의 원래 프로젝트입니다.
- 저널: 실행 폴더의 `journal.jsonl`입니다. 단계마다 일어난 일을 한 줄씩 적습니다. 아래에서 "저널 `이름`"은 그 줄의 `event`입니다.
- 플래그: 보고서의 `flags`에 들어가는 짧은 표시입니다(예: `jdk-not-21`).
- 인수인계: 보고서에서 프로젝트 담당 팀에게 알리는 줄입니다.
- reactor: Maven이 한 번에 빌드하는 모듈 묶음입니다. aggregator는 `<modules>`로 그 모듈을 나열하는 pom입니다.
- 부모 체인: 사내 부모 pom과 그 pom이 `<parent>`로 이어 가는 pom들입니다. BOM은 라이브러리 버전 목록만 담은 pom입니다.
- 케이스: 원인이 같은 빌드 오류의 묶음입니다. KB는 케이스마다 고친 스크립트를 저장하는 `kb-v2/` 폴더입니다.
- 차단 목록: 수정 루프가 고치기를 그만둔 오류의 목록입니다.

## 흐름 한눈에 보기

```text
Orchestrator.run                         (sbmig/loop/orchestrator.py)
 └ _run_guard                            새 RunReport, 무슨 일이 있어도 끝에 _finalize
    refused_at_intake                    ZIP 풀기 한도 초과면 여기서 끝 (exit 3)
    loop.engine = graph(기본) → sbmig.graph.run_graph 가 아래 step_* 를 노드로 부른다
    loop.engine = inline      → Orchestrator._run 이 같은 순서로 부른다

 1  step_intake          setup 훅, git 스냅샷, 사전 점검, Struts 1 검사,
                         [framework: 버전 하한, convert]  빌드 도구, 루트 pom,
                         [framework: upgrade 결정]  as-is effective pom 캡처
 2  step_analyze         analyze_project → ADF → 속 빈 reactor → 동봉 jar
                         → [framework 검사] → 권고 → 루트 pom 확인
 3  step_plan            build_plan → 오류 목록 열기 → BuildFixLoop 생성
                         → 변환 전 산출물 기록(_packaging_observe)
                         → [모듈 밖 폴더면 정규화 후 2, 3 다시]
 4  step_phase(transform)    transform.rewrite  (+ transform.compile: plan.compile_after_rewrite)
 5  step_phase(restructure)  restructure.apply | boot_pom | pom_only | msa_pom
                             → restructure.review (review.enabled)
 6  step_phase(verify)       verify.build: mvn clean package
                             실패 → 수정 루프(02b) → 최종 빌드 한 번 더
 7  step_finish          [framework: port, XML 빈] → 라이브러리 마무리 → 버전 지우기
                         → 저장소에서 받는 jar 파일 지우기 → 산출물 비교 → 임시 루트 pom 제거
 8  _finalize            성공 여부, 차단 목록, 인수인계, 오류 목록과 KB,
                         report.json / report.md, changes.patch, result.zip
```

단계 묶음(phase)은 `step_plan`이 만듭니다. 계획에서 phase가 같은 단계가 이어져 있으면 하나로 묶습니다.
MSA는 변환 단계가 서비스마다 `transform.rewrite@<서비스>`로 생깁니다(`layout.msa_parent_policy: top-aggregator`이고 루트 pom이 모든 서비스를 나열하면 한 번입니다). 루트 pom이 모듈을 나열하지 않으면 검증 빌드도 `verify.build@<서비스>`로 나뉩니다.

## 0. 실행의 시작과 끝: `run`과 `_run_guard`

언제 도는지: 모든 실행에서 돕니다. 다만 `flow`가 `remediation`이면 이 문서가 아니라 [04-remediation.md](04-remediation.md)의 흐름을 따릅니다.
Job 모드의 자식 프로세스는 `Orchestrator.run`으로 들어옵니다. 웹 서버 프로세스 안에서 도는(in-process) 실행은 `stream_graph`가 같은 `_run_guard`를 직접 부릅니다([01-entry.md](01-entry.md)의 2.3). 그 뒤에 도는 단계는 둘이 같습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.run` | `sbmig/loop/orchestrator.py` | 이관 한 번을 처음부터 끝까지 실행하고 보고서를 돌려줍니다. 먼저 실행 방식과 프레임워크 처리 방법이 올바른 값인지 검사하고, `_run_guard` 안에서 어느 엔진으로 돌릴지 고릅니다. |
| 1.1 | `Orchestrator._run_guard` | `sbmig/loop/orchestrator.py` | 실행의 앞뒤를 맡아, 실행이 어떻게 끝나든 보고서를 남깁니다. 시작할 때 앞 실행이 남긴 필드를 비우고 새 `RunReport`를 만듭니다. 예외가 나면 중단으로 기록하고, 계획을 세운 뒤였으면 최종 빌드까지 시도합니다. 마지막에는 반드시 `_finalize`를 부릅니다. |
| 1.2 | `begin_run` | `sbmig/build/target_boot.py` | 이 실행의 목표 Spring Boot 버전을 저장할 빈 변수를 만듭니다. `target_boot`(3절)가 처음 정한 버전을 여기에 넣고, 실행이 끝날 때까지 그 버전을 다시 씁니다. 실행이 끝나면 `end_run`이 비웁니다. |
| 1.3 | `Orchestrator.refused_at_intake` | `sbmig/loop/orchestrator.py` | 올린 ZIP이 접수에서 이미 거절됐는지 봅니다. `ws.intake_refusal`이 있으면(ZIP을 푸는 한도를 넘은 경우) 그 사유로 중단하고 어떤 단계도 돌리지 않습니다. |
| 1.4 | `run_graph` | `sbmig/graph/engine.py` | 기본 엔진으로, 이관 단계를 그래프의 노드로 실행합니다. intake, analyze, plan, phase, finalize 노드가 아래에 나오는 `step_*` 메서드를 부릅니다. 자세한 내용은 01-entry.md에 있습니다. |
| 1.5 | `Orchestrator._run` | `sbmig/loop/orchestrator.py` | 그래프 없이 같은 단계를 같은 순서로 부르는 엔진입니다. `loop.engine: inline`일 때 씁니다. 묶음 하나가 끝날 때마다 멈춤 요청인 `stop.request`가 있는지 확인합니다. |
| 1.6 | `Orchestrator._final_build_after_abort` | `sbmig/loop/orchestrator.py` | 계획을 세운 뒤 내부 오류로 중단된 실행에서도 최종 빌드를 한 번 돌립니다. 아직 결과가 없는 최종 빌드만 돌리고, 실패해도 수정 루프는 부르지 않습니다. |
| 1.7 | `Orchestrator._abort` | `sbmig/loop/orchestrator.py` | 실행이 중단됐다는 기록을 남깁니다. 플래그 `aborted`, 후속 조치 `run aborted: <사유>`, ERROR 로그 한 줄, 저널 `abort`가 남습니다. |
| 1.8 | `Orchestrator.late_stop` | `sbmig/loop/orchestrator.py` | 마무리 직전에 멈춤 요청(`stop.request`)이 와 있는지 봅니다. 최종 빌드가 남았거나 수정 루프가 멈춤 요청으로 끝났으면 중단하고, 최종 빌드가 모두 끝났으면 요청을 무시합니다. |

읽는 것 / 쓰는 것: 저널 첫 줄에 프레임워크 처리 방법(`framework_mode`)을 남깁니다. 요청자가 고른 방법이면 `chosen`, 기본 방법을 쓸 수 없어 `reduced`로 바꿨으면 `fallback`이 함께 적힙니다. `Orchestrator` 객체에서는 `report`와 `abort_reason` 필드에 씁니다.

멈추거나 실패하는 경우: `MissingComponentError`가 나면 `missing component: …`로, 그 밖의 예외는 `internal error: …`로 중단합니다.
둘 다 보고서는 남고 종료 코드는 3입니다. 종료 코드를 정하는 규칙은 10절 끝에 있습니다.

실행의 인자 가운데 `stop_after`와 `dry_run`은 아래 절의 조건에 자주 나옵니다. `stop_after`는 `POST /api/runs`가 받는 값으로, 여기에 적힌 단계까지만 돌고 끝냅니다.
화면에는 이 값을 고르는 칸이 숨겨져 있어서, 화면에서 시작한 실행에는 이 값이 없습니다. `dry_run`은 아무것도 바꾸지 않는 미리 보기 실행이고, 웹으로 시작한 실행에서는 켜지지 않습니다.
그래서 아래에 dry-run이라고 적힌 경우는 웹 실행에서는 일어나지 않습니다.

## 1. 접수: `step_intake`

언제 도는지: 모든 실행에서 돕니다. `flow: remediation`이면 `edits=False`로 돌아서, 프로젝트 파일을 바꾸는 함수를 모두 건너뜁니다.
미리 보기 실행(dry-run)에서는 setup 훅을 부르지 않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.step_intake` | `sbmig/loop/orchestrator.py` | 접수 단계를 시작하는 함수입니다. 먼저 운영자가 설정한 준비 명령(`build.setup_command` 훅)을 돌리고, 이 명령이 실패하면 실행을 끝냅니다. 성공하면 `_step_intake`를 부릅니다. |
| 1.1 | `Orchestrator._run_hook` | `sbmig/loop/orchestrator.py` | 실행 앞뒤에 돌리도록 설정한 명령(setup / teardown)을 셸 없이 한 번 실행합니다. setup이 실패하면 실행을 중단하고, teardown이 실패하면 경고만 남깁니다. |
| 2 | `Orchestrator._step_intake` | `sbmig/loop/orchestrator.py` | 접수의 함수들을 이 표의 순서대로 부릅니다. 어느 함수가 프로젝트를 거절하거나 실행을 중단하면 나머지는 부르지 않습니다. |
| 2.1 | `Workspace.git_init` | `sbmig/core/workspace.py` | 작업 사본을 git 저장소로 만들고 올린 상태 그대로를 첫 커밋으로 남깁니다. `changes.patch`와 코드 변경 화면이 이 커밋(as-is 스냅샷)과 결과를 비교합니다. `convert`로 전환한 실행만 전환 커밋과 비교합니다. |
| 3 | `Orchestrator._preflight` | `sbmig/loop/orchestrator.py` | Maven이 실행되는지, 그 Java가 21인지, 사내 부모 pom이 설정돼 있는지 봅니다. 결과는 저널 `preflight` 한 줄로 남깁니다. `artifacts.parent`가 비었거나 예시 문구(`CHANGE…`) 그대로면 후속 조치 `artifacts.parent is not configured`를 남깁니다. |
| 3.1 | `Orchestrator._settings_file_problem` | `sbmig/loop/orchestrator.py` | Maven 설정 파일(`build.settings_file`)이 제대로 있는지 봅니다. 파일이 없거나 비어 있으면 Maven을 부르기 전에 플래그 `settings-not-found`를 붙입니다. |
| 3.2 | `maven_available` | `sbmig/build/mvn.py` | `mvn -v`를 돌려 Maven이 실행되는지 확인하고 출력의 버전 문구를 돌려줍니다. 실행되지 않으면 `_preflight`가 그 문구를 보고 JAVA_HOME이 잘못된 것인지, Maven이 없는 것인지 나눠 알립니다. |
| 3.3 | `Orchestrator._check_java_major` | `sbmig/loop/orchestrator.py` | Maven이 쓰는 Java 버전이 맞는지 봅니다. `build.require_java_major`(21)가 아니면 플래그 `jdk-not-21`을 붙입니다. |
| 3.4 | `check` | `sbmig/build/asis_jdk.py` | 원래 프로젝트를 빌드할 때만 쓰는 JDK(`build.asis_java_home`)의 폴더와 `bin/javac`가 있고 그 JDK로 Maven이 시작되는지 봅니다. 쓸 수 없어도 경고만 남기고 계속합니다. |
| 3.5 | `active_http_blockers` | `sbmig/build/env_errors.py` | settings에 있는 HTTP 차단 미러가 `http://` 저장소를 가로막는지 봅니다. 가로막아도 경고와 저널 `maven_http_blocker_active`만 남깁니다. |
| 4 | `Orchestrator._check_struts1` | `sbmig/loop/orchestrator.py` | 올린 프로젝트가 Struts 1 프로젝트인지 확인합니다. Struts 1 프로젝트로 판정되면 기본 설정인 `intake.struts1_policy: stop`에서는 거절합니다. |
| 4.1 | `detect_struts1` | `sbmig/analyze/struts1.py` | Java 소스, JSP, web.xml과 Struts 설정 파일, pom, jar에서 Struts 1을 쓴 곳을 찾습니다. 소스, JSP, XML은 내용을 보고, jar는 `struts-1.*.jar` 같은 파일 이름을 봅니다. jar나 pom 의존성만으로는 Struts 1 프로젝트로 판정하지 않습니다. |
| 4.2 | `Orchestrator._intake_jdk_tools_jar` | `sbmig/loop/orchestrator.py` | Struts 1 확인을 지난 실행에서 이어서 부릅니다. pom이 JDK의 `tools.jar`를 `system` scope 의존성으로 선언하고 있으면 Maven을 처음 부르기 전에 그 선언을 지우고 커밋합니다. 지웠으면 플래그 `jdk-tools-jar-removed`와 인수인계 줄을 남깁니다. |
| 4.3 | `strip` | `sbmig/analyze/jdk_tools_jar.py` | 모든 pom에서 JDK의 `tools.jar`를 가리키는 선언을 찾아 그 요소만 잘라 냅니다. 프로젝트 폴더 안의 jar를 가리키는 선언은 건드리지 않습니다. 올린 그대로 빌드할 때는 `put_back`이 그 빌드의 복사본에만 선언을 다시 넣습니다. |
| 5 | `check_intake` | `sbmig/loop/framework_floor_step.py` | 사내 프레임워크 버전이 지원하는 하한보다 낮은지 봅니다. 일반 프로젝트는 그냥 지나갑니다. 자세한 내용은 03 문서에 있습니다. |
| 6 | `Orchestrator._intake_convert` | `sbmig/loop/orchestrator.py` | 처리 방법이 `convert`인 실행에서만 사내 프레임워크 프로젝트를 Spring Boot 프로젝트로 전환합니다. 일반 프로젝트는 바꿀 것이 없어 그대로 지나갑니다. 03 문서에서 설명합니다. |
| 7 | `Orchestrator._check_build_tool` | `sbmig/loop/orchestrator.py` | Maven 프로젝트인지 확인하고, 아니면 받지 않습니다. Gradle이거나 빌드 파일이 없으면 중단합니다. Ant 프로젝트는 `_refuse_ant`가 거절하거나 `synthesize_pom`이 pom.xml을 만들어 줍니다. |
| 7.1 | `detect_build_tool` | `sbmig/analyze/build_tool.py` | 프로젝트의 파일을 보고 빌드 도구가 무엇인지(maven, ant, gradle, none) 정하고, 그 이유를 함께 돌려줍니다. |
| 7.2 | `Orchestrator._refuse_ant` | `sbmig/loop/orchestrator.py` | Ant 프로젝트를 거절합니다. 기본 설정(`intake.ant_to_maven: false`)이면 이 함수가 불립니다. 중단 사유로 `intake.ant_message`의 문구를 그대로 쓰고, 플래그 `unsupported-build-tool:ant`를 붙입니다. |
| 7.3 | `synthesize_pom` | `sbmig/analyze/ant.py` | Ant의 build.xml을 읽어 pom.xml을 만들어 줍니다. `intake.ant_to_maven: true`일 때만 쓰고, 결과는 `intake: pom.xml synthesized from build.xml`로 커밋합니다. |
| 8 | `Orchestrator._intake_layout` | `sbmig/loop/orchestrator.py` | Maven을 처음 부르기 전에 복사된 pom을 빼고, 없는 루트 pom을 만들고, 중복된 `<module>` 줄과 배포용 확장을 지웁니다. 아래 8.1부터 8.5까지를 이 순서로 부릅니다. |
| 8.1 | `find_stray_pom_copies` | `sbmig/analyze/pom_parser.py` | IDE 출력 폴더나 백업 폴더에 복사된 pom을 찾아 이후 검사에서 빠지게 합니다. 자기 폴더 아래에 있는 pom과 좌표가 같다고 해서 그 복사본으로 보지는 않습니다. 프로필 안의 `<module>`에 적힌 pom도 모듈로 나열된 것으로 셉니다. 폴더 안의 pom이 모두 그 복사본에 속할 때만 폴더를 `Workspace.ignored_dirs`에 넣습니다. |
| 8.1.1 | `Orchestrator._intake_unreadable_poms` | `sbmig/loop/orchestrator.py` | XML로 읽을 수 없는 pom을 이번 실행에서 뺍니다. 읽을 수 있는 pom 가운데 어느 것도 그 pom을 모듈이나 부모로 가리키지 않을 때만 뺍니다. pom마다 인수인계 줄 하나를 쓰고, 플래그 `pom-unreadable-left-out`과 저널 `pom_unreadable_left_out`을 남깁니다. 파일 자체는 건드리지 않습니다. |
| 8.2 | `ear_without_modules` | `sbmig/analyze/aggregator.py` | 루트가 EAR인데 EAR이 묶는 모듈이 프로젝트 안에 없으면 그 사유를 돌려줍니다. 그러면 플래그 `ear-without-modules`를 붙이고 중단합니다. |
| 8.3 | `Orchestrator._intake_aggregator` | `sbmig/loop/orchestrator.py` | 루트 pom이 없는 프로젝트에 이번 실행이 쓸 루트 pom을 만들고 커밋합니다. 무엇을 묶었고 무엇을 뺐는지 인수인계 줄과 저널 `aggregator_generated`에 남깁니다. 만들 수 없으면 아무것도 바꾸지 않고, 분석이 루트 pom이 있는지 다시 봅니다. |
| 8.3.1 | `plan_aggregator` | `sbmig/analyze/aggregator.py` | 새로 만들 루트 pom이 어떤 모듈을 묶을지 정합니다. 최상위 pom이 하나면 그것을, 여럿이면 서로 의존하는 한 묶음을 고릅니다. 프로필 안에서만 나열된 모듈도 묶습니다. 서로 연결되지 않은 pom은 빼고 그 이름을 남깁니다. |
| 8.3.1.1 | `_leave_out_pom_only` | `sbmig/analyze/aggregator.py` | 폴더에 pom만 있는 최상위 pom 때문에 루트 pom을 계획하지 못하면 그 pom을 뺍니다. 빼고 나서 계획이 나올 때만 뺍니다. 뺀 pom은 파일을 건드리지 않고 플래그 `pom-only-left-out`과 인수인계 줄로 알립니다. |
| 8.3.1.1.1 | `pom_only_tops` | `sbmig/analyze/pom_only.py` | 최상위 pom 가운데 폴더에 pom 말고는 빌드할 것이 없는 pom을 골라냅니다. 최상위 pom이 모두 그런 pom이면 아무것도 고르지 않습니다. |
| 8.3.1.1.1.1 | `is_pom_only` | `sbmig/analyze/pom_only.py` | 폴더에 pom만 있고 다른 파일이 없으면 True를 돌려줍니다. IDE 설정 파일, 빌드가 만든 파일, 빈 폴더는 세지 않습니다. 모듈을 나열하거나, 다른 pom이 가리키거나, 확실하지 않으면 False를 돌려줍니다. |
| 8.3.1.2 | `_join_parent_linked` | `sbmig/analyze/aggregator.py` | 어느 `<modules>`에도 없지만 `<parent>`가 애플리케이션 안의 pom을 가리키는 pom을 계획에 더합니다. 이관이 부모 pom을 바꾸기 때문에, 자식을 빼 두면 그 자식은 더 빌드되지 않습니다. `intake.parent_linked_poms`가 `join`(기본)일 때만 하고, `leave`면 빼고 이름만 남깁니다. |
| 8.3.1.2.1 | `_parent_links` | `sbmig/analyze/aggregator.py` | `<parent>`로 이어진 최상위 pom과 그 부모 pom의 쌍을 찾습니다. 경로가 가리키는 pom의 좌표가 `<parent>`에 적힌 값과 맞아야 합니다. 폴더에 pom만 있으면 넣지 않습니다. |
| 8.3.2 | `set_aside_profile_modules` | `sbmig/analyze/aggregator.py` | 프로필 안에 있는 `<modules>` 요소를 실행하는 동안 주석으로 바꿉니다(이 문서에서 "치워 둔다"고 하는 일입니다). pom 하나라도 읽거나 쓸 수 없으면 이미 바꾼 pom도 되돌리고, 프로필 안의 모듈은 빼고 계획합니다. |
| 8.3.3 | `write_aggregator` | `sbmig/analyze/aggregator.py` | 앞에서 정한 모듈을 묶는 루트 pom(aggregator)을 만들어 씁니다. `intake: generated root aggregator pom (…)`으로 커밋하고 플래그 `aggregator-generated`를 붙입니다. |
| 8.4 | `dedupe_reactor` | `sbmig/analyze/aggregator.py` | Maven이 함께 빌드하는 모듈 묶음(reactor)에 같은 모듈이 두 번 들어가면 중복된 `<module>` 줄을 지웁니다. 지웠으면 플래그 `reactor-duplicate-removed`를 붙입니다. |
| 8.5 | `strip_deploy_extensions` | `sbmig/analyze/build_extensions.py` | 배포 파일을 서버로 보낼 때만 필요한 build extension(Maven 확장 jar)을 pom에서 지웁니다. 지울 확장의 이름은 `knowledge/libraries/build_extensions.yml`에 적혀 있고, 지웠으면 플래그 `deploy-extensions-removed`를 붙입니다. |
| 9 | `Orchestrator._intake_upgrade` | `sbmig/loop/orchestrator.py` | 사내 프레임워크를 업그레이드할지 정합니다. 일반 프로젝트는 그냥 지나갑니다. 03 문서에서 설명합니다. |
| 10 | `check_parent_build_extensions` | `sbmig/build/parent_extensions.py` | 사내 부모 pom들이 선언한 build extension을 저장소에서 받을 수 있는지 하나씩 확인합니다. `Orchestrator._intake_parent_extensions`가 부릅니다. 전에 받지 못했다고 남은 `*.lastUpdated` 표식은 지웁니다. 받을 수 없으면 플래그 `parent-extension-unresolvable`과 인수인계 한 줄을 남기고 계속합니다. |
| 11 | `Orchestrator._intake_project_settings` | `sbmig/loop/orchestrator.py` | 프로젝트에 `.mvn` 폴더나 자기만의 settings 지정이 있으면 안내 한 줄을 남깁니다. 파일은 바꾸지 않습니다. |
| 11.1 | `project_mvn_folders` | `sbmig/build/mvn.py` | `.mvn` 폴더마다 무엇이 들어 있는지 읽고, 명령줄로 옮겨 줄 `-D`와 `-P` 옵션을 골라냅니다. 이런 폴더가 있으면 플래그 `project-mvn-ignored`가 붙습니다. |
| 12 | `Orchestrator._capture_effective` | `sbmig/loop/orchestrator.py` | 아무것도 바꾸기 전에, 원래 프로젝트가 실제로 쓰는 의존성 버전 목록(effective dependencyManagement, 부모 pom과 BOM까지 합친 결과)을 저장합니다. 이 실행에서 처음으로 Maven을 부르는 작업입니다. |
| 12.1 | `capture_effective_depmgmt` | `sbmig/build/effective.py` | `help:effective-pom`을 돌려 그 버전 목록을 `logs/effective-depmgmt.json`에 씁니다. 재구성이 의존성에 원래 버전을 적을 때와 인수인계를 쓸 때 이 파일을 읽습니다. |

읽는 것 / 쓰는 것:
- 설정 `build.settings_file`, `build.mvn`, `build.java_home`, `build.asis_java_home`, `build.require_java_major`, `artifacts.parent`,
  `intake.ant_to_maven`, `intake.ant_message`, `intake.struts1_policy`, `intake.drop_jdk_tools_jar`, `intake.strip_deploy_extensions`, `intake.parent_linked_poms`, `layout.generate_aggregator`.
- 저널 `build_hook`, `preflight`, `struts1_project` / `struts1_traces` / `struts1_check_incomplete`, `jdk_tools_jar`, `build_tool`, `pom_synthesized`,
  `stray_pom_ignored`, `ear_without_modules`, `aggregator_generated`, `reactor_dedupe`, `build_extensions`, `parent_build_extensions`,
  `project_mvn` / `project_maven_settings`, `effective_depmgmt`.
- `Orchestrator` 객체의 필드 `_generated_root`(접수가 만든 루트 pom의 기록, 9.4절에서 지울지 정할 때 읽습니다), `_asis_jdk`, `_migration_java_major`에 씁니다.

멈추거나 실패하는 경우 (모두 exit 3이고, 보고서의 첫 줄이 그 사유입니다):
- `settings-not-found`, `mvn-not-found`, `jdk-not-21`: Maven을 돌릴 수 없습니다. 고칠 설정의 이름이 사유에 나옵니다.
- `struts1-project`: Struts 1 프로젝트입니다. 사유는 `intake.struts1_message`의 문구를 씁니다. ADF 프로젝트이기도 하면 ADF 문구로 끝납니다.
- `unsupported-build-tool:<도구>`: Gradle이거나, 빌드 파일이 없거나, 기본 설정에서 올린 Ant 프로젝트입니다.
- `ear-without-modules`: EAR 루트가 가리키는 모듈이 프로젝트 안에 없습니다.
- 표의 8.1, 8.3 이후, 10, 11번 함수는 실패해도 경고만 남기고 계속합니다.

## 2. 분석: `step_analyze`

언제 도는지: 접수가 True를 돌려준 뒤에 돕니다. 프로젝트를 읽기만 하고, 보통은 Maven도 부르지 않습니다.
예외는 프레임워크 검사입니다. 이 검사가 의존성 트리를 봐야 할 때만 Maven을 부릅니다. 보통 한 번이고, 루트가 모든 서비스를 묶지 않는 MSA는 서비스마다 부릅니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_analyze` | `sbmig/loop/orchestrator.py` | 분석 단계의 함수들을 이 표의 순서대로 부릅니다. 정규화(모듈 밖 폴더의 파일을 모듈 안으로 옮기는 일, 3절의 11번)를 하면 분석을 다시 하므로, 첫 분석 전의 보고서를 복사해 둡니다. |
| 2 | `analyze_project` | `sbmig/analyze/analyzer.py` | 프로젝트를 읽어 분석 결과인 `ProjectProfile`을 만듭니다. 프로젝트 파일은 바꾸지 않습니다. |
| 2.1 | `parse_poms` | `sbmig/analyze/pom_parser.py` | 프로젝트의 모든 pom을 읽습니다. 복사본으로 판정된 pom은 뺍니다. 글자가 깨지지 않도록 `pom_encoding`으로 인코딩을 먼저 정하고 읽습니다. |
| 2.2 | `module_order` | `sbmig/analyze/pom_parser.py` | pom을 Maven이 빌드하는 순서(reactor 순서)로 정렬합니다. |
| 2.3 | `scan_sources` | `sbmig/analyze/source_scanner.py` | Java 소스, import, JSP, 정적 파일, web.xml이 몇 개인지 셉니다. |
| 2.4 | `detect_libraries` | `sbmig/analyze/libraries.py` | 프로젝트가 쓰는 라이브러리(spring-security, hystrix 등)를 pom과 import에서 찾습니다. 어떤 레시피와 권고를 쓸지 이 결과로 정합니다. |
| 2.5 | `classify` | `sbmig/analyze/classifier.py` | 프로젝트의 유형을 `pure_java`, `spring_legacy`, `spring_boot`, `servlet_tomcat`, `msa` 가운데 하나로 정합니다. |
| 2.6 | `boot_module_findings` | `sbmig/analyze/classifier.py` | 이미 있는 boot 모듈을 찾습니다. 이름이 `layout.boot_module_pattern`에 맞는 모듈을 고르고, pom을 읽어 정말 Boot 앱인지 확인합니다. |
| 2.7 | `detect_adf` | `sbmig/analyze/adf.py` | Oracle ADF를 쓴 파일을 네 계열(BC4J XML, ADF import, Model 바인딩, Faces / task flow)로 나눠 셉니다. |
| 2.8 | `scan_bundled_jars` | `sbmig/analyze/bundled_jars.py` | 프로젝트 안에 있지만 어느 pom에도 선언되지 않은 jar를 찾습니다. jar를 열어 좌표와 패키지 목록을 읽습니다. `intake.bundled_jars`로 켜고 끕니다. |
| 2.9 | `detect_framework` | `sbmig/analyze/framework.py` | 사내 프레임워크를 쓰는 프로젝트인지 봅니다. 쓰고 있으면 이관 범위가 달라집니다. 03 문서에서 설명합니다. |
| 2.10 | `scan_properties` | `sbmig/analyze/properties.py` | 외부 컨테이너가 주던 설정(JNDI, context-param, `-D`)을 코드가 읽고 있는지 찾습니다. `externalized.enabled`로 켜고 끕니다. |
| 3 | `Workspace.save_model` | `sbmig/core/workspace.py` | 분석 결과를 실행 폴더에 `profile.json`으로 저장합니다. |
| 4 | `Orchestrator._check_adf` | `sbmig/loop/orchestrator.py` | Oracle ADF 프로젝트인지 판정합니다. `detect_adf`가 센 계열이 둘 이상이면 플래그 `adf-project`와 인수인계 첫 줄을 남기고, `intake.adf_policy: stop`이면 중단합니다. 하나뿐이면 `adf-traces` 메모만 남기고 계속합니다. |
| 5 | `Orchestrator._check_hollow` | `sbmig/loop/orchestrator.py` | 모듈은 아무 소스도 컴파일하지 않는데 소스는 다른 폴더에 따로 있는 프로젝트인지 확인합니다. |
| 5.1 | `detect_hollow` | `sbmig/analyze/hollow.py` | Java, JSP, 웹 파일이 모듈 안과 밖에 각각 몇 개인지 셉니다. 모듈 안에 Java가 없고 밖에만 있거나, WAR인데 모듈 안에 JSP와 웹 파일이 없고 밖에 JSP가 있으면 플래그 `hollow-reactor`가 붙고, 실행은 계속하지만 성공으로 치지 않습니다. 모듈 안에도 Java가 있지만 밖에 더 많으면 `sources-outside-reactor`가 붙습니다. |
| 6 | `Orchestrator._note_unlisted_poms` | `sbmig/loop/orchestrator.py` | 루트 pom.xml이 모듈로 나열하지 않은 pom을 인수인계 한 줄로 알립니다. 그 pom은 이번 실행이 바꾸지도 빌드하지도 않습니다. 접수가 루트 pom을 만든 프로젝트는 접수가 이미 알렸으므로 여기서는 보지 않습니다. 저널은 `unlisted_poms`입니다. |
| 6.1 | `unlisted_tops` | `sbmig/analyze/unlisted.py` | 루트 pom에서 `<modules>`를 따라가도 닿지 않는 최상위 pom을 찾습니다. 프로필 안의 모듈까지 따라갑니다. 읽지 못한 pom이 있거나 모듈 이름에 `${…}`가 있어 범위를 알 수 없으면 아무 이름도 대지 않습니다. |
| 7 | `Orchestrator._note_bundled_jars` | `sbmig/loop/orchestrator.py` | 찾은 동봉 jar(프로젝트 안에 직접 넣어 둔 jar)를 기록합니다. 플래그 `bundled-jars`, 저널, `logs/bundled-jars.json`이 남습니다. pom에 연결하는 일은 재구성과 수정 루프가 합니다. |
| 8 | `Orchestrator._check_framework` | `sbmig/loop/orchestrator.py` | 프레임워크 검사 결과를 기록합니다. 일반 프로젝트는 저널 `framework_check`만 남습니다. 03 문서에서 설명합니다. |
| 9 | `Orchestrator._evaluate_advisories` | `sbmig/loop/orchestrator.py` | 지원이 끝난 라이브러리를 쓰고 있으면 그 라이브러리의 권고(무엇으로 바꾸라는 안내)를 `report.advisories`에 넣습니다. 권고 때문에 실행을 막지는 않습니다. |
| 9.1 | `evaluate_advisories` | `sbmig/advisory/evaluate.py` | `knowledge/libraries/advisories.yml`에 적힌 권고 가운데 이 프로젝트의 라이브러리 좌표와 버전에 맞는 것을 고릅니다. |
| 10 | `Orchestrator._root_pom_present` | `sbmig/loop/orchestrator.py` | 프로젝트 루트에 pom.xml이 있는지 확인합니다. 없으면 중단하고, 서비스마다 따로 빌드하는 MSA만 예외로 둡니다. |
| 10.1 | `no_root_pom_reason` | `sbmig/analyze/aggregator.py` | 루트 pom을 왜 만들지 못했는지 설명하는 사유 문장을 만듭니다. |

읽는 것 / 쓰는 것: 파일은 `profile.json`과 `logs/bundled-jars.json`입니다. 저널은 `analyze`, `adf_project` / `adf_traces`, `hollow_reactor` /
`sources_outside_reactor`, `unlisted_poms`, `bundled_jars`, `framework_check` / `framework_project`, `advisories`, `no_root_pom`이 남습니다.
`report.case_type`과 `report.project_name`(루트 pom의 artifactId)도 여기서 정해집니다.

멈추거나 실패하는 경우:
- `adf-project`이고 `intake.adf_policy: stop`이면 "ADF 프로젝트라 변환이 불가능합니다"로 멈춥니다. exit 3이고, Maven과 LLM은 부르지 않습니다.
- `profile.build_tool`이 maven이 아니거나 pom.xml이 하나도 없으면 exit 3으로 끝납니다.
- `no-root-pom`: 루트 pom이 없고 MSA도 아닌 경우이며 exit 3입니다.
- 프레임워크 버전이 하한보다 낮으면 여기서 거절합니다(03 문서).
- `hollow-reactor`만으로는 실행을 멈추지 않습니다. 끝까지 돌지만 exit 2이고, 인수인계의 첫 줄에 나옵니다. 다만 모듈 밖 폴더의 파일을 모듈 안으로 옮기지 못하면 계획 단계 끝에서 멈춥니다(3절의 10번, exit 3).

## 3. 계획: `step_plan`

언제 도는지: 분석이 끝나면 모든 실행에서 돕니다. 계획은 정해진 규칙으로 세우고, LLM은 `plan.advisor: llm`일 때만 부릅니다(기본값은 `none`).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_plan` | `sbmig/loop/orchestrator.py` | 계획(`plan.json`)을 만들고, 돌릴 단계 묶음(phase)의 목록을 돌려줍니다. 오류 목록과 수정 루프 객체도 여기서 만듭니다. |
| 2 | `Orchestrator._plan_with_advisories` | `sbmig/loop/orchestrator.py` | 분석에서 찾은 라이브러리 권고를 넘기면서 계획 함수를 부릅니다. 저널 `advisories_planned`를 남깁니다. |
| 2.1 | `build_plan` | `sbmig/plan/planner.py` | 프로젝트 유형에 맞는 단계 목록을 만듭니다. 권고는 하나마다 계획 노트 한 줄이 될 뿐, 권고 때문에 레시피가 늘지는 않습니다. |
| 2.2 | `_target_boot` | `sbmig/plan/planner.py` | `target_boot`가 준 Spring Boot 버전을 돌려줍니다. 그 버전이 설정이나 레시피와 다르면 계획 노트에 적습니다. |
| 2.3 | `target_boot` | `sbmig/build/target_boot.py` | 이 실행이 옮겨 갈 Spring Boot 버전을 알려 줍니다. 사내 부모 pom들이 관리하는 Boot 버전이며, 부모 pom을 읽지 못하면 설정에 적힌 버전입니다. 실행마다 한 번만 계산합니다. Spring Cloud 버전 묶음(트레인)도 이 버전을 따라갑니다. |
| 2.4 | `_single_steps` | `sbmig/plan/planner.py` | 단일 프로젝트의 단계를 순서대로 만듭니다. `transform.rewrite`, `restructure.apply` 또는 `restructure.boot_pom`, `restructure.review`, `verify.build` 순서입니다. 소스가 없는 프로젝트는 `restructure.pom_only`를 씁니다. |
| 2.5 | `_msa_steps` | `sbmig/plan/planner.py` | MSA의 단계를 순서대로 만듭니다. 공유 라이브러리 루트를 먼저 두고, 서비스별 변환, `restructure.msa_pom`, 검토가 이어집니다. 마지막 검증 빌드는 루트 pom이 aggregator면 루트에서 한 번, 아니면 서비스마다 합니다. |
| 2.6 | `_transform_step` | `sbmig/plan/planner.py` | 필요한 레시피를 OpenRewrite 한 번에 모두 돌리는 변환 단계를 만듭니다. 돌릴 레시피가 없으면 단계를 빼고 노트만 남깁니다. |
| 2.7 | `_case_buckets` | `sbmig/plan/planner.py` | 프로젝트 유형에 맞는 레시피 세트를 고릅니다. jdk21은 늘 넣습니다. jakarta는 `spring_legacy`와 `servlet_tomcat`에 넣고, `pure_java`에는 EE javax import가 있을 때만 넣습니다. Spring Framework 7은 `spring_legacy`에, Boot 4는 `spring_boot`에 넣습니다. Security, Batch, Hibernate 세트는 프로젝트가 그 라이브러리를 쓸 때만 넣습니다. |
| 2.8 | `_version_gate` | `sbmig/plan/planner.py` | 지원이 끝난 라이브러리를 바꾸는 레시피 세트에서, 비워 둔 버전(자리표시자)에 넣을 버전을 정합니다. 버전을 정하지 못하면 그 세트가 속한 그룹을 통째로 빼고 노트를 남깁니다. |
| 2.9 | `resolve` | `sbmig/rewrite/recipe_versions.py` | 자리표시자에 넣을 버전을 저장소와 목표 Boot BOM에서 찾습니다. 찾은 버전은 단계의 `params.recipe_versions`로 넘어갑니다. |
| 2.10 | `_review_step` | `sbmig/plan/planner.py` | LLM이 pom과 모듈 구조를 검토하는 `restructure.review` 단계를 계획에 넣습니다. `review.enabled`가 켜져 있을 때만 넣습니다. |
| 3 | `Orchestrator._advise_plan` | `sbmig/loop/orchestrator.py` | 규칙으로 세운 계획에 더할 레시피가 있는지 `llm.recipe_model`에 적힌 모델에게 묻습니다(비어 있으면 `llm.model`). `plan.advisor: llm`일 때만 묻고, 실패하면 원래 계획을 그대로 씁니다. |
| 3.1 | `advise_plan` | `sbmig/plan/planner.py` | 계획을 LLM에 보내 의견을 받습니다. `_advisor_prompt`로 프롬프트를 만들고 `llm_client()`가 준 클라이언트로 보냅니다. LLM은 레시피를 더할 수만 있고 뺄 수는 없습니다. |
| 4 | `repository_notes` | `sbmig/build/mvn.py` | pom에 직접 선언된 저장소가 있으면 알려 줍니다. settings에 미러가 없어 Maven이 직접 접속할 저장소는 후속 조치로 올립니다. |
| 5 | `Workspace.save_model` | `sbmig/core/workspace.py` | 완성된 계획을 `plan.json`으로 저장합니다. |
| 6 | `Orchestrator._target_boot_lines` | `sbmig/loop/orchestrator.py` | 목표 Boot 버전이 설정이나 레시피와 다르면 알립니다. 설정한 버전과 다르면 경고와 저널 `target_boot`를 남깁니다. 레시피와 메이저 버전이 다르면 경고와 인수인계 한 줄을 남깁니다. |
| 7 | `Orchestrator._start_error_list` | `sbmig/loop/orchestrator.py` | 이번 실행의 오류 목록을 엽니다. 이후에 나오는 빌드 오류, pom 수정, 검토 결과, 수정 시도가 모두 이 목록에 쌓입니다. |
| 7.1 | `RunErrors.create` | `sbmig/loop/entries.py` | 오류 목록 `ErrorList`(`sbmig/errors/entries.py`)를 감싼 객체를 만듭니다. 오류 목록에 문제가 생겨도 실행은 멈추지 않습니다. |
| 8 | `BuildFixLoop.__init__` | `sbmig/loop/fixloop.py` | 빌드가 실패했을 때 쓸 수정 루프 객체를 미리 만들어 둡니다. 빌드 실행기, 오류를 케이스로 나누는 triage, LLM에 수정을 묻는 fixer, KB, 스크립트 실행기, 차단 목록을 받습니다. |
| 9 | `Orchestrator._wall_left_out_poms` | `sbmig/loop/orchestrator.py` | 접수가 읽을 수 없어 이번 실행에서 뺀 pom을 수정 루프에 알려 줍니다. 수정 루프는 그 pom을 바꾸려는 시도를 거부하고, LLM 요청에도 그 사실을 한 줄로 적습니다. |
| 10 | `Orchestrator._packaging_observe` | `sbmig/loop/orchestrator.py` | 변환하기 전의 프로젝트를 복사해 빌드하고, `target/`의 jar·war·ear에 어떤 파일이 들었는지 기록합니다. 프로젝트를 바꾸는 첫 단계보다 먼저 돕니다. 4절에서 따로 설명합니다. |
| 11 | `Orchestrator._normalize_layout` | `sbmig/loop/orchestrator.py` | 모듈 밖 폴더의 파일을 모듈의 표준 폴더(`src/main/…`)로 옮겨 봅니다. 옮긴 뒤 만든 산출물이 원래와 같거나 조금만 다르면(`normalize.keep_differences`) 분석과 계획을 한 번 더 합니다(`_after_normalize`). 옮기지 못했으면 실행을 여기서 멈춥니다(`_stop_not_normalized`). 폴더 구조를 그대로 두는 일반 실행은 멈추지 않고 계속합니다. 보통 프로젝트의 전체 범위 실행에서 돌고, 처리 방법이 `upgrade`나 `reduced`인 프레임워크 실행에서도 `normalize.framework`가 켜져 있으면 돕니다. 어느 쪽이든 `normalize.mode: auto`이고 4절의 변환 전 목록이 있어야 합니다. 처리 방법이 `convert`인 실행은 하지 않습니다. 자세한 내용은 [03 문서 7절](03-migration-framework.md#7-정규화-모듈-밖-폴더에서-빌드하는-모듈)에 있습니다. |

계획에 들어가는 단계의 id는 다음과 같습니다(MSA가 아닐 때).

| 단계 id | phase | 들어가는 조건 |
|---|---|---|
| `transform.rewrite` | transform | Java 소스가 있고 돌릴 레시피가 하나라도 있을 때 들어갑니다 |
| `transform.compile` | transform | `plan.compile_after_rewrite: true`일 때만 들어갑니다(기본값은 false) |
| `restructure.apply` | restructure | Boot가 아닌 유형이거나, 모듈이 하나인 Boot 앱을 나눌 때(`layout.boot_single_module: split`) 들어갑니다. 모드는 `layout`입니다 |
| `restructure.boot_pom` | restructure | `spring_boot` 유형이고 `layout.boot_as_is: in-place`일 때 들어갑니다. 모드는 `boot_pom`입니다 |
| `restructure.pom_only` | restructure | Java 소스 없이 pom만 있는 프로젝트일 때 들어갑니다. 모드는 `msa_pom`입니다 |
| `restructure.review` | restructure | `review.enabled`가 켜져 있을 때 들어갑니다(기본값은 true) |
| `verify.build` | verify | 늘 들어갑니다. 계획에 없어도 `loop.always_final_verify`가 덧붙입니다 |

읽는 것 / 쓰는 것: `plan.json`을 쓰고, 저널 `plan`(단계 id, 노트, 범위), `plan_advice`, `target_boot`를 남깁니다.
`followup:`으로 시작하는 노트는 `report.manual_followups`로 옮겨집니다.

멈추거나 실패하는 경우: `stop_after`가 plan이면 플래그 `stopped-after-plan`을 붙이고 여기서 끝납니다.
계획을 세우다 실패해서 멈추는 경우는 하나입니다. 모듈 밖 폴더의 파일을 모듈 안으로 옮기지 못했고 그대로 진행하면 그 파일이 결과에서 빠지는 실행(프레임워크 실행, 모듈에 소스가 없는 프로젝트, 재구성이 소스를 옮기는 실행)은 `Orchestrator._stop_not_normalized`가 여기서 멈춥니다(exit 3). 폴더 구조를 그대로 두는 일반 실행은 계속합니다. 버전을 찾지 못한 레시피 세트는 계획에서 빠지고, 노트 `recipe set <세트> left out: …`가 남습니다.

## 4. 변환 전 산출물 기록: `_packaging_observe`

언제 도는지: `step_plan` 안에서, 첫 단계 묶음이 돌기 전에 돕니다. 전체 흐름(`flow: full`)이고 실제 Maven을 쓰는 실행이어야 하며, `stop_after`가 있거나 미리 보기 실행(dry-run)이면 돌지 않습니다.
`packaging_check.mode`가 `off`면 건너뜁니다. `auto`면 분석 플래그 `hollow-reactor`나 `sources-outside-reactor`가 있거나, pom이 표준이 아닌 폴더를 쓸 때만 합니다. `<sourceDirectory>`, `<resource>`, war 플러그인의 `webResources` 같은 설정을 봅니다(전체 목록은 `sbmig/analyze/packaged.py`의 `pom_evidence`).
이 문서에서 산출물은 빌드가 `target/`에 만든 jar, war, ear 같은 파일입니다. Ant에서 만들어 낸 pom이나 `convert` 실행은 건너뜁니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._packaging_observe` | `sbmig/loop/orchestrator.py` | 변환 전 프로젝트의 산출물 목록을 만들지 정하고 시작합니다. 건너뛸 이유가 있으면 건너뛰고, 쓸 수 있는 시간이 1분도 안 되면 결과를 `unknown`으로 둡니다. |
| 1.1 | `layout_evidence` | `sbmig/analyze/packaged.py` | 위의 두 플래그와 pom의 폴더 설정을 찾아 목록으로 돌려줍니다. `packaging_check.mode`가 `auto`일 때 목록이 비면 비교를 건너뜁니다. |
| 1.2 | `Orchestrator._packaging_time_limit` | `sbmig/loop/orchestrator.py` | 이 작업에 쓸 수 있는 시간을 정합니다. `packaging_check.timeout_minutes`와 실행 시간 예산의 `budget_share` 가운데 작은 쪽을 씁니다. |
| 2 | `Orchestrator._packaging_observe_run` | `sbmig/loop/orchestrator.py` | 프로젝트를 `<실행 폴더>/packaging-asis/tree`로 복사해 빌드하고, 나온 산출물의 목록을 만듭니다. 복사본은 끝나면 지웁니다. |
| 2.1 | `Orchestrator._asis_jdk_choice` | `sbmig/loop/orchestrator.py` | 원래 프로젝트를 어떤 JDK로 빌드할지 정합니다. 프로젝트의 Java 수준이 `build.asis_java_home`의 JDK와 같거나 낮으면 그 JDK로 먼저 빌드합니다. |
| 2.2 | `Orchestrator._asis_jdk_build` | `sbmig/loop/orchestrator.py` | 그 JDK로 `package`를 한 번 돌립니다. 컴파일이 됐는지는 `_compile_verdict`가 출력 폴더의 클래스 파일과 빌드 로그를 보고 정합니다. |
| 2.3 | `Orchestrator._asis_package` | `sbmig/loop/orchestrator.py` | 복사본에서 Maven `package`를 테스트 없이 한 번 돌립니다. 이 빌드는 실행의 빌드 횟수로 세지 않습니다. |
| 2.4 | `Orchestrator._packaging_ladder` | `sbmig/loop/orchestrator.py` | 이관에 쓰는 JDK로 복사본을 빌드하고, 실패하면 방식을 바꿔 다시 빌드합니다. 실패한 플러그인의 고정된 버전을 풀거나(unpinned) 그 플러그인을 건너뜁니다(skipped). 이렇게 해도 컴파일하지 못했는데 앞서 설정한 JDK의 빌드가 산출물을 만들었으면 그 JDK의 목록을 씁니다. |
| 2.4.1 | `outdated_deleted_in` | `sbmig/loop/normalize_step.py` | war 플러그인이 빌드 중에 지운 파일을 로그에서 찾습니다. 같은 복사본에서 두 번째 이후로 돈 빌드의 로그만 봅니다. 지운 파일이 있으면 목록에 `outdated_deleted`로 남깁니다. |
| 2.5 | `lifecycle_failure` | `sbmig/rewrite/ladder.py` | 어느 모듈에서 어떤 플러그인이 실패했는지 로그에서 읽습니다. Maven의 `Failed to execute goal … on project …` 줄만 봅니다. |
| 2.6 | `unpin_plugin` | `sbmig/analyze/packaged.py` | 실패한 플러그인의 버전을 고정해 둔 pom 항목을 지웁니다. 복사본에서만 지우고 원본 프로젝트는 건드리지 않습니다. |
| 2.7 | `Orchestrator._asis_listing` | `sbmig/loop/orchestrator.py` | 복사본의 `target/`에 생긴 산출물을 읽어 목록을 만듭니다. |
| 2.8 | `list_asis` | `sbmig/analyze/packaged.py` | jar / war 안의 항목마다 어느 원본 파일에서 왔는지 짝을 지어 목록으로 돌려줍니다. 이 목록이 `logs/asis-artifacts.json`에 저장됩니다. |
| 2.9 | `Orchestrator._compile_verdict` | `sbmig/loop/orchestrator.py` | 목록을 만든 빌드가 소스를 실제로 컴파일했는지 정합니다. 컴파일하지 못했으면 클래스 파일은 비교하지 않습니다. |

읽는 것 / 쓰는 것: `logs/asis-artifacts.json`과 저널 `packaging_check`(`side: asis`)를 쓰고, `Orchestrator`의 필드 `_packaging`과 `_packaging_asis`에 결과를 둡니다.
실제 비교는 빌드가 통과한 뒤 9.3절에서 합니다.

멈추거나 실패하는 경우: 실행을 멈추지 않습니다. 빌드하거나 읽다가 실패하면 비교 결과만 `unknown`이 되고 실행은 그대로 이어집니다.
이 구간에서 종료 신호(SIGTERM)를 받으면 복사본을 지운 뒤 같은 신호를 다시 보내서 평소처럼 끝납니다.

## 5. 변환: `step_phase(transform)`의 `transform.rewrite`

언제 도는지: 계획에 `transform.rewrite`(MSA는 `@서비스`가 붙음)가 있을 때 돕니다. 시간 예산을 이미 다 썼으면 건너뛰고 플래그 `time-budget-exhausted`를 붙입니다.
계획이 정한 레시피만 돌리고, 변환 직후에는 빌드하지 않습니다. 레시피는 원래 프로젝트의 classpath(as-is classpath)에서 돌아야 타입 정보를 쓸 수 있어서, 구조를 바꾸기 전에 돕니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.step_phase` | `sbmig/loop/orchestrator.py` | 단계 묶음 하나를 돌리고 그 결과인 `PhaseResult`를 `report.phases`에 넣습니다. 시작과 끝에 저널 `phase_start` / `phase_end`를 남깁니다. |
| 1.1 | `Orchestrator._run_phase` | `sbmig/loop/orchestrator.py` | 묶음 안의 단계를 차례로 돌립니다. 앞 단계가 묶음을 중단시키면 나머지 단계는 건너뜁니다. |
| 1.2 | `Orchestrator._run_step` | `sbmig/loop/orchestrator.py` | 단계의 종류(`step.kind`)에 따라 `_step_rewrite`, `_step_restructure`, `_step_review`, `_step_compile`, `_step_verify` 가운데 하나를 부릅니다. 레시피 id를 찾을 수 없거나 재구성이 실패하면 묶음을 중단시킵니다. |
| 2 | `Orchestrator._step_rewrite` | `sbmig/loop/orchestrator.py` | 계획된 레시피를 한 번에 모두 돌리고 `rewrite: <단계 id>`로 커밋합니다. 실패해도 기록만 남기고 다음으로 갑니다. |
| 2.1 | `Orchestrator._correct_pom_encodings` | `sbmig/loop/orchestrator.py` | pom의 XML 선언에 적힌 인코딩과 실제 바이트가 다르면 레시피를 돌리기 전에 맞춥니다. 하나라도 어긋나 있으면 OpenRewrite 전체가 실패하기 때문입니다. |
| 2.2 | `correct_pom_encodings` | `sbmig/restructure/pom_charset.py` | 인코딩이 어긋난 pom을 찾아 고치고, 고친 pom을 돌려줍니다. 이 수정은 `transform: pom encodings corrected`로 커밋되고 플래그 `pom-encoding-corrected`가 붙습니다. |
| 2.3 | `Orchestrator._run_rewrite_once` | `sbmig/loop/orchestrator.py` | 변환할 모듈과 Maven의 `-pl` 인자를 정해 `OpenRewriteRunner.run`을 한 번 부릅니다. |
| 2.4 | `build_target_args` | `sbmig/loop/fixloop.py` | 빌드할 모듈에 맞는 Maven 인자를 만듭니다. MSA 서비스면 aggregator 루트에서 `-pl <모듈> -am`으로 돌도록 만듭니다. |
| 3 | `OpenRewriteRunner.run` | `sbmig/rewrite/runner.py` | OpenRewrite를 실행하고, 실패하면 원인에 따라 힙을 늘리거나, `-U`를 붙이거나, 실패한 플러그인을 건너뛰고 다시 돌립니다. HTTP 차단에 막힌 경우에는 다시 시도하지 않습니다. |
| 3.1 | `OpenRewriteRunner._run_once` | `sbmig/rewrite/runner.py` | OpenRewrite를 딱 한 번 실행합니다. rewrite.yml을 만들고, 레시피 아티팩트의 버전을 정한 뒤 Maven을 돌립니다. exit 0이고 `BUILD SUCCESS`가 나오며 레시피 검증 문제도 없어야 성공입니다. |
| 3.2 | `compose_rewrite_yaml` | `sbmig/rewrite/compose.py` | 카탈로그에 있는 레시피 문서를 합쳐 이번 실행에 쓸 rewrite.yml을 만듭니다. |
| 3.3 | `resolve_recipe_artifact_versions` | `sbmig/rewrite/versions.py` | 레시피 아티팩트의 버전을 정합니다. `openrewrite.recipe_bom_version`의 BOM에서 읽고, 따로 지정한 버전이 있으면 그것을 먼저 씁니다. 정하지 못하면 실패 결과를 돌려줍니다. |
| 3.4 | `with_project_mvn` | `sbmig/build/mvn.py` | 프로젝트의 `.mvn/maven.config`에 적힌 옵션 가운데 `-D`와 `-P`만 명령줄로 옮깁니다. Maven은 프로젝트의 `.mvn`을 직접 읽지 않습니다. |
| 3.5 | `openrewrite_settings` | `sbmig/rewrite/settings_translate.py` | OpenRewrite가 Maven과 같은 미러를 고르도록 settings의 복사본을 만듭니다. 복사본은 이 호출이 도는 동안만 있습니다. |
| 3.6 | `run_logged_with_stubs` | `sbmig/build/pomless.py` | Maven을 돌립니다. 저장소에 pom이 없는 라이브러리 때문에 실패하면, 최소한의 pom을 만들어 두고 다시 돌립니다. |
| 3.7 | `OpenRewriteRunner._oom_retry` | `sbmig/rewrite/runner.py` | 메모리(힙)가 부족해 실패했으면 `openrewrite.oom_retry_jvm_args`로 힙을 늘려 한 번 더 돌립니다. 다운로드 같은 전송 실패는 `_download_retry`가 기다렸다가 다시 돌립니다. |
| 3.8 | `OpenRewriteRunner._force_update_retry` | `sbmig/rewrite/runner.py` | 저장소에서 받지 못했다는 기록이 로컬에 캐시되어 실패했으면 `-U`를 붙여 한 번 더 돌립니다. |
| 3.9 | `OpenRewriteRunner._ladder` | `sbmig/rewrite/runner.py` | 레시피를 돌리기 전에 함께 도는 빌드 단계(fork된 생명주기)의 플러그인이 실패하면, 방식을 바꿔 가며 다시 돌립니다. 컴파일에서 실패했으면 컴파일 오류를 허용하고(`tolerant`), 다른 플러그인이면 그 플러그인을 건너뜁니다(`skipped`). 건너뛰기는 최대 `openrewrite.skip_retries`번까지 합니다. |
| 3.10 | `skip_defines` | `sbmig/rewrite/ladder.py` | 실패한 플러그인을 건너뛰게 하는 속성을 표와 `openrewrite.skip_properties`에서 찾습니다. 이 속성은 레시피를 돌릴 때만 붙이고 실제 빌드에는 쓰지 않습니다. |
| 3.11 | `OpenRewriteRunner._nofork_rung` | `sbmig/rewrite/runner.py` | 마지막으로 시도하는 방식인 runNoFork로 레시피를 돌립니다. 이것이 reactor 모듈을 찾지 못해 실패했고 Maven이 3.9 이상이면 한 번 더 돌립니다. 이때 `_nofork_stubs`가 로컬 저장소에 없는 그 모듈만 실행 폴더의 임시 저장소에 넣어 둡니다. `openrewrite.ladder: false`면 fork된 compile이 실패했을 때만 runNoFork를 한 번 돌립니다. |
| 4 | `Orchestrator._unresolved_versions` | `sbmig/loop/orchestrator.py` | 레시피가 pom에 `4.0.x`나 `latest.release` 같은 정해지지 않은 버전을 남겼는지 확인합니다. `openrewrite.download_retry`가 0보다 크고 실행 전에 커밋되지 않은 변경이 없었으면, 변경을 되돌리고 `openrewrite.download_retry_wait_s`(30초)만큼 기다렸다가 한 번 더 돌립니다. 그래도 남으면 플래그 `rewrite-unresolved-versions`와 인수인계 줄을 남깁니다. |
| 5 | `Orchestrator._align_asis_parent_and_retry` | `sbmig/loop/orchestrator.py` | 프로젝트가 쓰던 사내 부모 버전이 저장소에 없어서 실패했으면, 설정된 버전으로 맞추고 다시 한 번 돌립니다. LLM은 쓰지 않습니다. |
| 6 | `Workspace.commit` | `sbmig/core/workspace.py` | 바뀐 파일이 있으면 `rewrite: <단계 id>`로 커밋합니다. |
| 7 | `Orchestrator._report_parse_problems` | `sbmig/loop/orchestrator.py` | OpenRewrite가 읽지 못한 소스 파일을 메모와 오류 목록에 남깁니다. |
| 8 | `BuildFixLoop.http_blocked_abort` | `sbmig/loop/fixloop.py` | Maven이 HTTP 차단 미러에 실제로 막혔는지 보고, 막혔으면 실행을 중단합니다(`aborted:http-blocked`). |
| 9 | `Orchestrator._note_rewrite_failed` | `sbmig/loop/orchestrator.py` | 그 밖의 이유로 변환이 실패했다는 기록을 남깁니다. 플래그 `rewrite-failed`와 저널 `rewrite_failed`만 남기고 실행은 계속합니다. 실제로 무엇이 문제인지는 뒤의 빌드에서 드러납니다. |
| 10 | `Orchestrator._step_compile` | `sbmig/loop/orchestrator.py` | 변환 뒤에 `mvn clean compile`을 한 번 돌려 어떤 오류가 나는지 봅니다. 계획에 `transform.compile`이 있을 때(`plan.compile_after_rewrite: true`)만 돕니다. 나온 오류는 오류 목록에 `seen=compile`로 넣기만 하고 고치지는 않습니다. |

읽는 것 / 쓰는 것: 설정 `openrewrite.*`과 `knowledge/recipes/catalog.yml`을 읽습니다. 레시피 id는 이 카탈로그에만 적습니다. 로그는 `logs/NNN-rewrite-<단계>.log`에 남습니다.
저널은 `pom_encodings`, `rewrite`(`rung`, `tolerated`, `tried`), `rewrite_unresolved_versions`, `rewrite_failed`이고, 커밋은 `rewrite: …`입니다.
적용한 레시피는 `Orchestrator`의 `_recipes_applied`에, 실패는 `_rewrite_failures`에 둡니다.

멈추거나 실패하는 경우:
- 레시피 id를 카탈로그에서 찾지 못한 경우입니다. 설정이 잘못된 것이라 묶음은 중단되지만, 최종 빌드는 돕니다.
- HTTP 차단에 막히면 `aborted:http-blocked`로 끝납니다. exit 3이고, 수정 루프와 LLM은 돌지 않습니다.
- 사내 부모를 받지 못해 레시피가 실패한 경우입니다. `_check_parent_in_rewrite`가 다음 세 경우에 수정 루프와 같은 방식으로 중단합니다(`aborted:parent-not-found`, exit 3).
  첫째는 설정한 부모 버전이 저장소에 없을 때입니다. 메시지에서 버전을 읽지 못해도 사내 부모의 g:a가 보이면 같게 봅니다. 둘째는 as-is 부모 버전이 없는데 `openrewrite.unresolvable_asis_parent`가 `abort`일 때입니다.
  셋째는 사내 부모 체인이 선언한 build extension을 그 g:a:v 그대로 받지 못할 때입니다.
  as-is 부모 버전만 없고 `openrewrite.unresolvable_asis_parent`가 `align`(기본값)이면 표의 5번 행처럼 버전을 맞추고 계속합니다.
  `continue`면 레시피를 건너뛰었다는 사실만 남깁니다.
- 그 밖의 이유로 레시피가 실패하면 `rewrite-failed`가 붙고 인수인계 앞쪽에 한 줄이 들어갑니다. 실행은 계속합니다.

## 6. 재구성: `step_phase(restructure)`의 `restructure.*`

언제 도는지: 계획에 재구성 단계가 있을 때 돕니다. 미리 보기 실행(dry-run)이면 실제로 적용하지 않습니다.
회사 레이아웃 규칙은 CLAUDE.md의 "Company layout"과 `docs/notes/restructure.md`에 있습니다.
모드는 네 가지입니다. `layout`은 회사 모듈 구조로 나누고, `boot_pom`은 원래 Boot인 프로젝트의 pom만 고칩니다. `msa_pom`은 MSA와 pom 전용 프로젝트의 pom만 고치고, `optional_bump`는 선택 아티팩트의 버전을 올립니다.

번호 읽는 법: `2.1`은 2번 함수가 안에서 부르는 함수입니다. 표는 세 단계(`1.1.1`)까지만 내려갑니다. 더 깊은 호출도 세 번째 단계에 호출 순서대로 두고, 하는 일 칸 맨 앞에 그것을 부르는 함수를 적었습니다(예: "`_layout` 안에서:").

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_restructure` | `sbmig/loop/orchestrator.py` | 프로젝트를 회사 모듈 구조로 바꾸고, 바뀐 것이 있으면 `restructure: <단계 id>`로 커밋합니다. 실패하면 `_reset_restructure`가 단계 전 커밋으로 되돌립니다(저널 `restructure_reset`). 모드가 `jsp_jakarta`나 `framework_upgrade`면 재구성을 하지 않고 [03 문서](03-migration-framework.md) 8.2절, 8.3절의 함수로 넘깁니다. |
| 1.1 | `Orchestrator._call_restructurer` | `sbmig/loop/orchestrator.py` | `Restructurer.apply`에 넘길 `params`를 채워 부릅니다. 접수 때 저장한 버전 목록을 읽는 `asis_effective`와 재구성 뒤의 버전 목록을 읽는 `effective_pom`, 두 함수를 넣습니다. |
| 1.1.1 | `Restructurer.apply` | `sbmig/restructure/restructurer.py` | 모드에 따라 `_layout`, `_boot_pom`, `_msa` 같은 함수를 불러 재구성합니다. 실패해도 예외를 던지지 않고 `ok=False`를 돌려주며, `_undo_failed`가 시작할 때의 커밋으로 되돌립니다. |
| 1.1.2 | `Restructurer._layout` | `sbmig/restructure/restructurer.py` | `apply` 안에서: `layout` 모드일 때 Boot가 아닌 프로젝트를 회사 모듈 구조로 바꿉니다. 이미 재구성된 프로젝트면 폴더는 두고 부모 버전과 pom만 고칩니다. 아니면 모듈 수와 `layout.multi_module_policy`를 보고 `_single`, `_merge`, `_wrap` 가운데 하나로 갑니다. |
| 1.1.3 | `Restructurer._single` | `sbmig/restructure/restructurer.py` | `_layout` 안에서: 모듈이 하나인 프로젝트를 회사 모듈 구조로 나눕니다. 소스를 `{name}-back`으로 옮기고 front 모듈, comp(back) 모듈의 pom, boot 모듈 순서로 만든 다음 루트를 aggregator로 바꿉니다. |
| 1.1.4 | `Restructurer._merge` | `sbmig/restructure/restructurer.py` | `_layout` 안에서: 모듈이 여럿인 프로젝트를 back 모듈 하나로 합칩니다. 기본 설정인 `layout.multi_module_policy: merge`일 때 쓰며, 모든 모듈과 루트의 `src/`를 합칩니다. 같은 경로의 파일이 겹치면 `layout.merge_collision`을 따릅니다. `first-wins`(기본값)면 먼저 나온 파일을 남기고, `fail`이면 재구성이 실패합니다. |
| 1.1.5 | `Restructurer._wrap` | `sbmig/restructure/restructurer.py` | `_layout` 안에서: 원래 모듈은 그대로 두고, 그 jar 모듈들에 의존하는 boot 모듈을 하나 더합니다. `layout.multi_module_policy: wrap`일 때 씁니다. `layout.module_dir`가 있으면 모듈을 그 폴더 아래로 옮깁니다. |
| 1.1.6 | `Restructurer._populate_front` | `sbmig/restructure/restructurer.py` | `_single`, `_merge` 안에서: 웹 리소스가 있으면 `{name}-front` 모듈을 만들어 옮깁니다. JSP는 `META-INF/resources/WEB-INF/jsp`로, 정적 파일은 `static`으로 갑니다. JSP가 있으면 boot 모듈은 실행형 WAR가 됩니다. |
| 1.1.7 | `Restructurer._write_comp_pom` | `sbmig/restructure/restructurer.py` | `_single`, `_merge` 안에서: back 모듈의 pom을 만듭니다. 부모를 `artifacts.comp_parent`로 두고, 원래 pom의 의존성과 build 설정을 옮겨 담습니다. |
| 1.1.8 | `Restructurer._populate_boot` | `sbmig/restructure/restructurer.py` | `_single`, `_merge`, `_wrap` 안에서: Boot 앱에 필요한 파일을 boot 모듈로 옮깁니다. `@SpringBootApplication` 클래스, `SpringBootServletInitializer` 하위 클래스, `layout.boot_resources_glob`에 맞는 리소스, `@SpringBootTest` 테스트를 옮깁니다. |
| 1.1.9 | `Restructurer._write_boot` | `sbmig/restructure/restructurer.py` | `_single`, `_merge`, `_wrap` 안에서: boot 모듈의 pom을 쓰고 내용을 채웁니다. 부모는 `artifacts.boot_parent`입니다. 옮겨 온 @SpringBootApplication이 없을 때만 Application 클래스를 새로 만들고, web.xml에 있던 등록도 만듭니다. |
| 1.1.10 | `Restructurer._generate_application` | `sbmig/restructure/restructurer.py` | `_write_boot` 안에서: `templates/Application.java.j2`로 Application 클래스를 만듭니다. `layout.import_xml_bean_configs`가 켜져 있으면, web.xml이 가리키는 시작 XML만 `legacy-config/`에 복사하고 `@ImportResource`로 불러옵니다. |
| 1.1.11 | `Restructurer._web_xml_registrations` | `sbmig/restructure/restructurer.py` | `_write_boot` 안에서: web.xml에 있던 servlet, filter, listener, error page 등록을 Java 클래스 `WebXmlRegistrations`로 옮깁니다. `layout.web_xml_registrations: generate`일 때만 하고, 무엇을 옮길지는 `plan_registrations`가 정합니다. 플래그 `web-xml-registered`와 저널 `web_xml_registrations`를 남깁니다. |
| 1.1.12 | `Restructurer._write_keep_open` | `sbmig/restructure/restructurer.py` | `_web_xml_registrations` 안에서: forward 뒤에도 응답을 열어 두는 설정 클래스와 WAR용 `context.xml`을 만듭니다(첫 번째 Tomcat 보완 파일). 파일의 내용은 `sbmig/restructure/tomcat_safeguards.py`가 만듭니다. web.xml 필터를 하나 이상 등록했고, 내장 서버가 Tomcat이며, 이번 실행의 Boot 메이저가 4일 때만 만듭니다(`_keep_response_open`). |
| 1.1.13 | `Restructurer._write_jsp_mapping` | `sbmig/restructure/restructurer.py` | `_web_xml_registrations` 안에서: 프로젝트의 서블릿이 `*.jsp`를 직접 받을 수 있게 하는 설정 클래스를 만듭니다(두 번째 Tomcat 보완 파일). 이 클래스는 내장 Tomcat이 `*.jsp`에 걸어 둔 JSP 서블릿을 바꿀 수 있게 합니다. Boot 4가 아니거나 내장 서버가 Tomcat이 아니면 만들지 않고 인수인계 줄만 남깁니다. 저널은 `jsp_pattern_servlet`입니다. |
| 1.1.14 | `Restructurer._rewrite_root` | `sbmig/restructure/restructurer.py` | `_single`, `_merge`, `_wrap` 안에서: 루트 pom을 모듈만 묶는 aggregator로 바꿉니다. 부모는 `artifacts.parent`, packaging은 pom이 되고 회사 모듈 목록이 들어갑니다. 필수 아티팩트도 넣습니다(`_add_mandatory`, `artifacts.mandatory_target: root`). |
| 1.1.15 | `Restructurer._boot_pom` | `sbmig/restructure/restructurer.py` | `apply` 안에서: `boot_pom` 모드일 때 폴더는 그대로 두고 pom만 고칩니다. 부모는 루트가 `artifacts.parent`, boot 모듈이 `artifacts.boot_parent`, 나머지 모듈이 `artifacts.comp_parent`입니다. 뒤의 두 설정 가운데 하나라도 비어 있으면, 루트를 상속하던 모듈은 계속 루트 pom을 상속합니다. 모듈 없이 루트 pom이 곧 앱인 프로젝트는 `layout.boot_single_module`에 따라 다릅니다. split(기본값)이면 `apply`가 이 모드 대신 `_layout`으로 나누고, wrap일 때만 여기서 `{name}-boot`로 감쌉니다. |
| 1.1.16 | `Restructurer._msa` | `sbmig/restructure/restructurer.py` | `apply` 안에서: `msa_pom` 모드일 때 폴더는 그대로 두고 서비스의 루트 pom마다 사내 부모와 필수 아티팩트를 넣습니다. 공유 라이브러리 루트에는 필수 아티팩트를 넣지 않습니다. |
| 1.1.17 | `Restructurer._align_role_parents` | `sbmig/restructure/restructurer.py` | `_layout`, `_msa` 안에서: 부모가 `artifacts.boot_parent`나 `artifacts.comp_parent`인 pom의 `<parent>`를 설정된 버전과 `<relativePath/>`로 바꿉니다. |
| 1.1.18 | `Restructurer._all_poms_pass` | `sbmig/restructure/restructurer.py` | 세 모드 함수(`_layout`, `_boot_pom`, `_msa`) 안에서: 모든 pom에서 `artifacts.remove_when_present`에 적힌 아티팩트를 지웁니다. 이어서 javax 시절의 JSTL을 바꾸고(`_drop_javax_jstl`), 조건에 맞는 선택 아티팩트를 더하고, 선택 아티팩트의 버전을 맞춥니다(`_bump_optionals`). 아래 1.1.19부터 1.1.26까지도 세 모드 함수가 이 순서로 부릅니다. |
| 1.1.19 | `Restructurer._non_filtered_extensions` | `sbmig/restructure/restructurer.py` | 세 모드 함수 안에서: 리소스 필터링이 바이너리 파일을 망가뜨리지 않도록 그 확장자를 `<nonFilteredFileExtensions>`에 넣습니다. 필터링되는 리소스 폴더 아래의 바이너리만 봅니다. 저널은 `non_filtered_extensions`입니다. |
| 1.1.20 | `Restructurer._pin_asis_versions` | `sbmig/restructure/restructurer.py` | 세 모드 함수 안에서: 부모가 바뀌면서 버전이 없어진 의존성에 원래 빌드가 쓰던 버전을 적어 줍니다. 원래 버전도 알 수 없으면 저장소의 최신 릴리스를 씁니다. |
| 1.1.21 | `Restructurer._drop_managed_versions` | `sbmig/restructure/restructurer.py` | 세 모드 함수 안에서: 새 부모 체인이 이미 버전을 관리하는 의존성에서 버전 표기를 지웁니다. 어디까지 지울지는 `layout.drop_managed_versions`(gte / any / off)로 정합니다. |
| 1.1.22 | `Restructurer._processor_path_versions` | `sbmig/restructure/restructurer.py` | 세 모드 함수 안에서: maven-compiler-plugin의 annotation processor path 가운데 버전이 없는 것에 버전을 넣습니다. 부모 체인이 이미 버전을 정하는 g:a(`groupId:artifactId`)는 그대로 둡니다. |
| 1.1.23 | `Restructurer._cloud_trains` | `sbmig/restructure/restructurer.py` | 세 모드 함수 안에서: Spring Cloud 버전 묶음(트레인)을 이 실행의 Boot 버전에 맞춥니다. 부모 체인이 트레인을 정해 주면 프로젝트에 있던 속성은 지웁니다. |
| 1.1.24 | `Restructurer._drop_bom_property_overrides` | `sbmig/restructure/restructurer.py` | 세 모드 함수 안에서: 부모 체인과 Boot BOM이 정의한 버전 속성과 이름이 같은 프로젝트 속성을 지웁니다. 프로젝트에 남은 옛 값이 부모의 값을 덮어쓰지 않게 하기 위해서입니다. 어느 pom이 `${이름}`을 아직 쓰고 있으면 지우지 않고 노트를 남깁니다. `layout.drop_bom_property_overrides`로 끌 수 있습니다. |
| 1.1.25 | `Restructurer._drop_orphan_version_properties` | `sbmig/restructure/restructurer.py` | 세 모드 함수 안에서: 값이 버전처럼 생겼는데 어느 pom도 쓰지 않는 속성을 이름과 상관없이 지웁니다. 부모 체인 정보를 읽었을 때만 돕니다. |
| 1.1.26 | `Restructurer._wire_bundled_jars` | `sbmig/restructure/restructurer.py` | 세 모드 함수 안에서: 프로젝트에 동봉된 jar를 첫 빌드 전에 pom에 연결합니다. `layout.wire_bundled_jars`가 켜져 있을 때 합니다. 연결할지는 `plan_bundled_jars`가 정하고, pom은 `apply_bundled_jars`(`sbmig/restructure/bundled_jars.py`)가 고칩니다. |
| 1.1.27 | `LegacyContextMixin._lc_after_mode` | `sbmig/restructure/legacy_apply.py` | `apply` 안에서: 모드별 작업이 끝난 뒤 원래 `provided`였던 scope를 되살리고 소스 인코딩을 pom에 적습니다(`write_source_encodings`). 저널은 `legacy_context`입니다. |
| 1.1.28 | `Restructurer._jsp_jakarta` | `sbmig/restructure/restructurer.py` | `apply` 안에서: JSP와 태그 파일에 있는 javax 이름을 jakarta로 바꿉니다(`rename_jsp_files`). OpenRewrite가 JSP를 읽지 못해서, 파일을 모두 옮긴 뒤에 여기서 따로 합니다. |
| 1.1.29 | `Restructurer._account_files` | `sbmig/restructure/restructurer.py` | `apply` 안에서: 재구성 중에 이유 없이 없어진 파일이 있는지 확인합니다. 사라진 파일마다 옮겼거나 합쳤거나 일부러 지운 기록이 있는지 보고, 기록이 없는 파일은 `_put_back`이 시작 커밋에서 되살립니다. 저널은 `restructure_files`입니다. |
| 1.2 | `Orchestrator._reset_restructure` | `sbmig/loop/orchestrator.py` | 재구성이 실패했을 때 프로젝트를 단계 전 커밋으로 되돌립니다. 그 단계가 남긴 커밋과 변경은 버립니다. 저널은 `restructure_reset`입니다. |
| 1.3 | `Orchestrator._follow_moves` | `sbmig/loop/orchestrator.py` | 재구성이 옮긴 파일의 새 경로를 차단 목록에 알려 줍니다. 파일이 옮겨진 뒤에도 같은 오류를 같은 케이스로 알아보기 위해서입니다. 저널은 `restructure_moves`입니다. |
| 1.4 | `Orchestrator._pom_verify_entries` | `sbmig/loop/orchestrator.py` | 재구성이 고친 pom마다 오류 목록에 `pom-verify` 항목을 만들어 둡니다. 다음 빌드가 그 pom에서 오류를 내지 않으면 해결로 닫습니다. |
| 1.5 | `Orchestrator._journal_restructure_jars` | `sbmig/loop/orchestrator.py` | 동봉 jar를 어떻게 연결했는지 저널 `bundled_jar_wired` / `bundled_jars_skipped`에 남기고, 보고서 표에도 메모를 붙입니다. |
| 1.6 | `Orchestrator._restructure_failed` | `sbmig/loop/orchestrator.py` | 재구성이 실패했다는 사실을 기록합니다(저널 `restructure_failed`). 프로젝트는 원래 폴더 구조로 남고 최종 빌드는 돕니다. `optional_bump`가 실패했을 때는 후속 조치 한 줄만 남깁니다. |

읽는 것 / 쓰는 것:
- 설정 `layout.*`, `artifacts.parent` / `boot_parent` / `comp_parent` / `mandatory` / `optional` / `remove_when_present`, `knowledge/libraries/*`.
- 커밋은 단계 안에서 여러 개가 생깁니다: `restructure: move as-is sources to comp-jar`, `restructure: comp-jar / boot-jar layout`,
  `restructure: optional artifact versions / cleanup`, `restructure: optional artifact versions / cleanup (already restructured)`,
  `restructure: boot_pom parents / mandatory / optional (directories kept)`, `restructure: msa pom-only parent/mandatory/optional`,
  `restructure: legacy context (as-is provided scopes / source encodings)`, `restructure: JSP javax -> jakarta`, `restructure: files put back`.
  마지막에 `restructure: <단계 id>`가 붙습니다.
- 저널 `restructure`, `restructure_files`, `restructure_moves`, `restructure_reset`, `restructure_failed`, `legacy_context`, `placeholders`,
  `jstl_superseded`, `bundled_jar_wired`, `bundled_jars_skipped`, `web_xml_registrations`, `jsp_pattern_servlet`, `non_filtered_extensions`.
- 플래그 `web-xml-registered`.
- 외부에서 받던 설정은 boot 모듈의 `application.properties`에 `__SET_ME__`라는 자리표시자 값으로 적어 둡니다.
- 결과인 `RestructureResult`는 `_restructure_results`에 모이고, 구조 검토와 수정 루프의 프롬프트가 읽습니다.

멈추거나 실패하는 경우: 재구성이 실패하면(`RestructureError`, `PomEditError`, `OSError`, 프로젝트 밖으로 나가는 모듈) 플래그 `restructure-failed`가 붙습니다.
프로젝트는 단계 전 커밋으로 돌아가고, 같은 묶음의 나머지 단계는 구조 검토까지 모두 건너뜁니다. 최종 빌드는 돌지만, 통과해도 성공이 아닙니다(exit 2).
선택 아티팩트 버전 올리기(`optional_bump`)가 실패했을 때만 예외입니다. 플래그 없이 인수인계 한 줄만 남기고 묶음을 계속합니다.

## 7. 구조 검토: `restructure.review`

언제 도는지: 계획에 이 단계가 있을 때(`review.enabled`) 돕니다. 같은 묶음의 재구성이 실패했으면 돌지 않고, 미리 보기 실행(dry-run)이면 결과가 `skipped`입니다.
LLM 예산이 없거나 클라이언트를 만들 수 없으면 `skipped` 또는 `failed`가 됩니다.
critical로 판정된 문제만 고칩니다(`review.fix_critical`). warning은 보고서와 오류 목록에 메모로 남깁니다. 이 단계 때문에 실행이 멈추지는 않습니다.

번호 읽는 법은 6절과 같습니다. `1.3.x` 행은 `StructureReviewer.review` 안에서 이 순서로 불립니다. 더 깊은 호출은 하는 일 칸 맨 앞에 부르는 함수를 적었습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_review` | `sbmig/loop/orchestrator.py` | LLM에게 재구성된 프로젝트의 구조를 검토하게 하고, 고친 파일을 커밋하고 결과를 `report.structure_review`에 적습니다. 검토가 실패해도 늘 True를 돌려줍니다. |
| 1.1 | `Orchestrator._mark_change_base` | `sbmig/loop/orchestrator.py` | 지금 커밋을 보고서 "코드 수정 내역"의 시작점으로 기억해 둡니다. 자동 변환이 끝난 시점이라, 이후의 변경만 수정 내역에 나옵니다. 저널은 `code_changes_base`입니다. |
| 1.2 | `Orchestrator._make_reviewer` | `sbmig/loop/orchestrator.py` | LLM에 구조 검토를 요청하는 `StructureReviewer` 객체를 만듭니다. LLM 호출 횟수가 실행 예산에 잡히도록 `_BudgetedLLM`을 넘깁니다. |
| 1.3 | `StructureReviewer.review` | `sbmig/review/reviewer.py` | 검토를 한 번 하고 결과를 늘 `StructureReview`로 돌려줍니다. 도중에 내부 오류가 나면 이미 적용한 수정을 되돌립니다. |
| 1.3.1 | `StructureReviewer._review` | `sbmig/review/reviewer.py` | 자료를 모아 LLM에 묻고, 답을 검토 결과에 옮기고, critical 이슈를 고칩니다. 고친 것을 되돌려야 했으면(`_fix`가 "retry"를 돌려주면) 한 번 더 시도합니다. |
| 1.3.2 | `collect_review_input` | `sbmig/review/inputs.py` | `_review` 안에서: LLM에 보여 줄 내용을 프로젝트에서 읽어 모읍니다. pom 원문, 모듈 구조, 회사 규칙, 확인된 버전 정보, 모듈별 소스 인코딩, 필터링되는 바이너리가 들어갑니다. |
| 1.3.3 | `system_prompt` | `sbmig/review/reviewer.py` | `_review` 안에서: LLM에 줄 지시문(system 메시지)을 `sbmig/review/prompts/review_v1.md`로 만듭니다. 자료가 담기는 user 메시지는 `ReviewInput.render`가 만듭니다. |
| 1.3.4 | `StructureReviewer._ask` | `sbmig/review/reviewer.py` | `_review` 안에서: LLM에 검토를 요청하고 답을 받습니다. 답에 검토 JSON이 없거나 critical의 edits를 읽을 수 없으면 한 번 더 묻습니다. |
| 1.3.5 | `StructureReviewer._call` | `sbmig/review/reviewer.py` | `_ask` 안에서: `llm.complete`를 role `structure_review`로 한 번 부릅니다. 실패하면 예외 대신 `llm-error: …` 문자열을 돌려줍니다. |
| 1.3.6 | `parse_review_answer` | `sbmig/review/parse.py` | `_ask` 안에서: LLM의 답에서 이슈 목록, 분석, edits, 스크립트를 골라 읽습니다. |
| 1.3.7 | `StructureReviewer._take` | `sbmig/review/reviewer.py` | `_review` 안에서: 읽은 답을 검토 결과에 옮깁니다. 자료에 없는 버전이나 속성을 말한 이슈는 표시만 해 둡니다(`mark_unsupported`). LLM이 놓친 인코딩 불일치는 sbmig가 critical로 더합니다. |
| 1.3.8 | `StructureReviewer._fix` | `sbmig/review/reviewer.py` | `_review` 안에서: critical 이슈를 고칩니다. 답에 edits가 있으면 edits를, 없으면 스크립트를 적용합니다. 고칠 critical이 없거나, `review.fix_critical`이 꺼져 있거나, 커밋되지 않은 변경이 있으면 아무것도 적용하지 않습니다. 자료에 없는 것을 말한 이슈는 고칠 critical로 세지 않습니다. |
| 1.3.9 | `StructureReviewer._apply` | `sbmig/review/reviewer.py` | `_fix` 안에서: LLM이 준 편집을 `apply_edits`로 적용하고, 바뀐 pom을 읽을 수 있는지와 재구성 규칙을 지켰는지 확인합니다. 자료에 없는 버전이나 속성을 담은 편집은 빼고, 빌드 밖에 남겨 둔 파일의 변경은 되돌립니다. 소스를 건드렸으면 되돌리고 다시 묻지 않습니다. 적용이 실패하거나, pom을 XML로 읽을 수 없거나, 재구성 규칙을 어기면 되돌리고 "retry"를 돌려줍니다. |
| 1.3.10 | `apply_edits` | `sbmig/script/edits.py` | `_apply` 안에서: 구조화된 edits를 프로젝트 파일에 적용합니다. 수정 스크립트를 돌리는 실행기로 돌리며, 프로젝트 폴더 안의 파일만 바꿉니다. |
| 1.3.11 | `invariant_violations` | `sbmig/review/inputs.py` | `_apply` 안에서(`_invariants`를 거쳐): 편집이 pom의 회사 규칙을 새로 어기지 않았는지 검사합니다. 부모 체인이 정의한 버전 속성을 새로 쓰거나 바꾼 경우, 관리되는 아티팩트에 버전을 직접 적은 경우, 필수 의존성을 지운 경우가 걸립니다. 사내 부모도 프로젝트 pom도 아닌 `<parent>`를 넣거나 IDE가 복사한 pom을 모듈로 등록해도 걸립니다. `review.invariant_check`로 끌 수 있습니다. |
| 1.3.12 | `StructureReviewer._run_script` | `sbmig/review/reviewer.py` | `_fix` 안에서: edits 없이 스크립트만 온 답을 스크립트 실행기로 돌립니다. `review.ask_script: true`일 때 이런 답이 옵니다. |
| 1.3.13 | `StructureReviewer._apply_retry` | `sbmig/review/reviewer.py` | `_review` 안에서: `_fix`가 "retry"를 돌려주면 실패한 이유를 LLM에 알려 주고, 고쳐 온 edits를 한 번만 다시 적용합니다. 세 번째 시도는 없습니다. |
| 1.4 | `Orchestrator._commit_review` | `sbmig/loop/orchestrator.py` | 검토가 고친 내용을 `review: fix critical structure issues (<n>)`로 커밋합니다. 수정이 실패했는데 바뀐 파일이 남아 있으면 그 변경을 버립니다. |
| 1.5 | `Orchestrator._review_major_upgrades` | `sbmig/loop/orchestrator.py` | 검토가 라이브러리의 메이저 버전을 올렸거나 다른 라이브러리로 바꿨으면 `major_upgrades`에 적습니다. 보고서의 "운영자 확인 필요"에 나옵니다. 저널은 `major_upgrade`입니다. |
| 1.6 | `Orchestrator._review_entries` | `sbmig/loop/orchestrator.py` | 검토 결과를 오류 목록에 남깁니다. warning과 고치지 못한 critical은 `note`로, 고친 critical은 해결된 항목으로 들어갑니다. critical이 있고 답에 스크립트가 있으면 KB 케이스 `review|structure`에 저장합니다(저널 `review_script_stored`). |

LLM 호출: 프롬프트는 `collect_review_input`과 `system_prompt`가 만듭니다. `StructureReviewer._call`이 이것을 `_BudgetedLLM.complete`를 거쳐
`make_llm_client`(`sbmig/fix/client.py`)가 만든 클라이언트로 보냅니다.

읽는 것 / 쓰는 것: 설정 `review.enabled`, `review.fix_critical`, `review.ask_script`, `review.invariant_check`, `review.save_input`을 읽습니다.
`review.save_input`이 켜져 있으면 프롬프트를 `logs/review-input.md`에 씁니다.
결과는 `report.structure_review`(verdict `ok` / `issues` / `skipped` / `failed`)에 들어가고, 저널 `structure_review`, `code_changes_base`, `major_upgrade`,
`review_script_stored`와 커밋 `review: …`가 남습니다. `SBMIG-RESULT` 줄의 `review=`가 이 verdict입니다.

멈추거나 실패하는 경우: 실행을 멈추지 않습니다. 검토가 실패하면 프로젝트를 받은 그대로 두고 빌드로 넘어갑니다.

## 8. 검증 빌드: `step_phase(verify)`의 `verify.build`

언제 도는지: 거의 모든 실행에서 돕니다. 앞 묶음이 실패했고 `loop.always_final_verify: false`일 때만 건너뛰는데, 기본값이 true라서 보통은 돕니다.
MSA는 루트 pom이 aggregator면 루트에서 한 번, 아니면 서비스마다 한 번씩 돕니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_verify` | `sbmig/loop/orchestrator.py` | 이관한 프로젝트가 실제로 빌드되는지 최종 빌드로 확인합니다. 실패하면 수정 루프를 돌린 뒤 한 번 더 빌드하고, 이 마지막 빌드를 결과로 삼습니다. |
| 1.1 | `Orchestrator._mark_change_base` | `sbmig/loop/orchestrator.py` | 구조 검토가 없던 실행이면 여기서 지금 커밋을 코드 수정 내역의 시작점으로 잡습니다. |
| 2 | `Orchestrator._verify_builder` | `sbmig/loop/orchestrator.py` | 검증 빌드를 돌릴 함수를 만듭니다. goal(`clean package`), 대상 모듈, 테스트를 건너뛸지를 함께 정합니다. 라이브러리 마무리(9.1절)와 버전 지우기(9.2절)도 같은 함수로 다시 빌드하기 때문에 명령이 늘 같습니다. |
| 2.1 | `MavenRunner.run` | `sbmig/build/runner.py` | Maven 빌드를 돌리고 결과를 돌려줍니다. 프로젝트의 자체 Maven 설정이 끼어들지 않도록 `-gs`와 빈 `MAVEN_BASEDIR`를 줍니다. `build.skip_test_compile`이 켜져 있으면 `-Dmaven.test.skip=true`를 붙입니다. HTTP 차단에 막혔으면 다시 시도하지 않습니다. |
| 2.2 | `MavenRunner._retry_file_lock` | `sbmig/build/runner.py` | Windows에서 파일이 잠겨 빌드가 실패했으면 잠시 기다렸다가 같은 빌드를 다시 돌립니다. 그다음에는 `_retry_pomless`가 저장소에 pom이 없는 라이브러리에 최소한의 pom을 만들어 두고 다시 돌립니다. |
| 2.3 | `negative_cache_hits` | `sbmig/build/runner.py` | 전에 받지 못했다는 기록이 로컬에 캐시되어 빌드가 실패했는지 로그에서 찾습니다. 그런 아티팩트가 있으면 아티팩트마다 한 번씩 `-U`를 붙여 다시 돌립니다(`build.retry_negative_cache`). |
| 2.4 | `run_logged` | `sbmig/build/mvn.py` | Maven 프로세스를 띄우고 출력을 `logs/NNN-<label>.log`에 씁니다. 시간 한도를 넘기면 자식 프로세스까지 모두 종료합니다. |
| 2.5 | `parse_maven_log` | `sbmig/build/log_parser.py` | 실패한 빌드의 로그를 읽어 오류 목록(`BuildError`)을 만듭니다. 오류마다 종류, 파일, 줄, 그리고 같은 오류를 알아보는 데 쓰는 서명을 담습니다. |
| 2.6 | `refine_build` | `sbmig/loop/fixloop.py` | 오류 서명 가운데 `build` / `other`로만 된 L2 키(케이스를 나누는 키)를 javac가 낸 줄을 보고 더 잘게 나눕니다. 오류 목록, 케이스, 차단 목록이 모두 같은 서명을 보게 하기 위해서입니다. |
| 3 | `Orchestrator._observe_build` | `sbmig/loop/orchestrator.py` | 이번 빌드의 오류를 오류 목록에 넣습니다. 새 오류는 더하고, 더 이상 보이지 않는 항목은 해결된 것으로 닫습니다. 시간을 넘겼거나, 실패했는데 오류를 읽지 못한 빌드라면 아무 항목도 닫지 않습니다. |
| 3.1 | `RunErrors.add_build` | `sbmig/loop/entries.py` | 이 빌드의 오류를 `ErrorList.add_build`에 넘겨 목록에 넣습니다. 어디서 본 오류인지 나타내는 `seen` 값은 `build`입니다. |
| 3.2 | `RunErrors.verify_poms` | `sbmig/loop/entries.py` | 재구성이 만들어 둔 `pom-verify` 항목을 이번 빌드 결과로 확인합니다. |
| 4 | `BuildFixLoop.http_blocked_abort` | `sbmig/loop/fixloop.py` | 빌드가 HTTP 차단 미러에 막혔는지 보고, 막혔으면 수정 루프로 가지 않고 실행을 중단합니다. |
| 5 | `Orchestrator._verify_fix_loop` | `sbmig/loop/orchestrator.py` | 빌드가 실패했을 때 수정 루프를 돌립니다. [02b-migration-fix-loop.md](02b-migration-fix-loop.md)에서 설명합니다. |
| 6 | `Orchestrator._verify_builder` | `sbmig/loop/orchestrator.py` | 수정 루프가 끝나면 같은 명령으로 최종 빌드를 한 번 더 합니다. 멈춤 요청으로 루프를 나왔고 그 뒤로 바뀐 파일이 없으면, 다시 빌드하지 않고 루프의 마지막 빌드를 그대로 씁니다. |

읽는 것 / 쓰는 것: 빌드 결과는 `Orchestrator`의 `_verify_results`와 `report.final_build`에 담습니다. `build_succeeded`(10절)가 `_verify_results`를 읽어 성공인지 정합니다. 로그는 `logs/NNN-verify*.log`, 저널은 `verify`와 `step_start` / `step_end`입니다.

멈추거나 실패하는 경우: 빌드가 실패했다고 실행이 멈추지는 않습니다. 남은 오류는 `report.unresolved`로 가고 exit 2로 끝납니다.
HTTP 차단에 막혔거나 사내 부모를 받지 못한 경우는 중단(exit 3)합니다.

## 9. 빌드가 통과한 뒤: `step_finish`

언제 도는지: 모든 묶음이 끝난 뒤에 돕니다. 그래프 엔진에서는 finalize 노드가 `late_stop` 다음에 부릅니다.
`stop_after`가 verify가 아닌 단계로 정해진 실행이면 `stopped-after-*` 플래그를 남깁니다. 아래 표에서는 9번 함수만 일합니다. 나머지는 프로젝트를 바꾸지 않고 돌아오며, 3번, 4번, 5번은 하지 않았다는 저널 한 줄을 남길 수 있습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.step_finish` | `sbmig/loop/orchestrator.py` | 빌드가 통과한 뒤의 작업을 아래 순서대로 부릅니다. 이 작업들은 예외를 밖으로 던지지 않습니다. |
| 2 | `run` | `sbmig/loop/webxml_javax.py` | 빌드는 통과했지만 실행하면 실패하는 web.xml 등록을 찾아 고칩니다. 재구성이 만든 등록 클래스가 라이브러리의 필터, 서블릿, 리스너를 등록하는데 그 클래스가 아직 `javax.servlet` 타입이면, classpath에 `javax.servlet-api`가 있을 때 컴파일은 되지만 애플리케이션은 시작하지 못합니다. 그런 등록이 있으면 Jakarta 빌드를 찾아 LLM 없이 라이브러리를 바꾸고 다시 빌드합니다. Jakarta 빌드가 없거나 바꾼 뒤에도 고쳐지지 않으면 그 등록을 빼고 다시 빌드한 뒤 「확인해 주세요」에 알립니다(`webxml-registration-disabled`). 라이브러리가 등록한 클래스가 없는 실행에서는 Maven을 부르지 않습니다. |
| 3 | `Orchestrator._convert_port` | `sbmig/loop/orchestrator.py` | 프레임워크를 쓰던 클래스를 LLM으로 옮겨 씁니다. `convert`로 전환한 프레임워크 실행에서만 돕니다. [03 문서 11절](03-migration-framework.md#11-마무리-1-프레임워크-클래스-옮겨-쓰기-convert)에서 설명합니다. |
| 4 | `Orchestrator._bean_java` | `sbmig/loop/orchestrator.py` | XML로 적힌 빈 정의를 Java 설정 클래스로 옮깁니다. 보통 이관에서도 돌지만 조건이 있습니다. `beanjava.enabled`(기본값 true)가 켜진 `full` 실행이어야 하고, dry-run이거나 `stop_after`가 있거나 중단된 실행이면 돌지 않습니다. 재구성이 만든 Application 클래스가 `@ImportResource`로 XML을 부르고, 빌드가 통과했고, LLM을 쓸 수 있어야 합니다. 자세한 내용은 [03 문서 12절](03-migration-framework.md#12-마무리-2-xml-빈-정의를-java-설정으로-옮기기)에 있습니다. |
| 5 | `Orchestrator._library_completion` | `sbmig/loop/orchestrator.py` | 지원이 끝난 라이브러리의 남은 의존성과 import를 고칩니다. 9.1절에서 설명합니다. |
| 6 | `Orchestrator._version_tidy` | `sbmig/loop/orchestrator.py` | 부모 체인이 관리하는 버전 표기를 pom에서 지웁니다. 9.2절에서 설명합니다. |
| 7 | `run` | `sbmig/loop/jar_cleanup_step.py` | 저장소에서 받는 라이브러리와 겹치는 jar 파일을 지웁니다. 9.5절에서 설명합니다. |
| 8 | `Orchestrator._packaging_compare` | `sbmig/loop/orchestrator.py` | 변환 전과 후의 산출물을 비교합니다. 9.3절에서 설명합니다. |
| 9 | `Orchestrator._end_generated_root` | `sbmig/loop/orchestrator.py` | 접수가 만든 임시 루트 pom을 지울지 정하고, 치워 둔 프로필의 모듈 목록을 되돌리거나 그대로 둡니다. 9.4절에서 설명합니다. |

### 9.1 지원이 끝난 라이브러리의 남은 사용 고치기: `_library_completion`

언제 도는지: 전체 이관(`flow: full`, 범위 `full`)이 끝까지 가서 최종 빌드가 통과했을 때(`build_succeeded`가 True)만 돕니다. 미리 보기 실행(dry-run), `stop_after`로 멈춘 실행, 중단된 실행에서는 돌지 않습니다.
분석이 권고로 찾은 라이브러리 가운데 `completion.libraries`에 적힌 것만 다룹니다. `completion.enabled: false`면 아무것도 하지 않고 `skipped disabled`라고 기록만 합니다.

번호 읽는 법은 6절과 같습니다. 세 단계보다 깊은 호출은 하는 일 칸 맨 앞에 부르는 함수를 적었습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._library_completion` | `sbmig/loop/orchestrator.py` | 남은 라이브러리 사용을 이 실행에서 고칠지 정하고, 고치기로 했으면 `_library_completion_run`을 부릅니다. 아래에서는 이 작업을 마무리라고 부릅니다. 예외는 던지지 않습니다. |
| 1.1 | `Orchestrator._completion_not_for` | `sbmig/loop/orchestrator.py` | 이 실행에서 마무리를 하지 않아야 하면 그 이유를 돌려줍니다. `stop_after`가 있을 때만 저널 `library_completion {ran: false}`를 남깁니다. |
| 1.2 | `Orchestrator._completion_libraries` | `sbmig/loop/orchestrator.py` | 마무리할 라이브러리를 설정에 적힌 순서대로 고릅니다. 분석이 권고로 찾은 라이브러리만 들어갑니다. |
| 1.3 | `Orchestrator._library_completion_run` | `sbmig/loop/orchestrator.py` | 라이브러리마다 남은 흔적(의존성, `<dependencyManagement>`의 관리 항목, import, 규칙이 찾은 그 밖의 사용, 설정 키)을 찾고, 설정 키를 뺀 나머지를 고칩니다. 되돌리지 못한 시도가 있으면 다음 라이브러리로 가지 않고 멈춥니다. |
| 1.3.1 | `scan_leftovers` | `sbmig/analyze/leftovers.py` | 이관이 끝난 프로젝트에 그 라이브러리를 쓰던 흔적이 남았는지 찾습니다. 검사를 끝까지 하지 못하면 `scan-incomplete`로 두고 아무것도 고치지 않습니다. |
| 1.3.2 | `actionable` | `sbmig/analyze/leftovers.py` | 찾은 흔적 가운데 자동으로 고칠 수 있는 것만 남깁니다. 설정 키는 고치지 않고 보고만 합니다. |
| 1.3.3 | `Orchestrator._completion_unavailable` | `sbmig/loop/orchestrator.py` | 고치는 데 필요한 아티팩트가 저장소에 없는지 확인합니다. 계획 단계에서 버전을 찾지 못해 뺀 아티팩트가 필요하면 LLM에 묻지 않습니다. |
| 1.3.4 | `Orchestrator._completion_engine` | `sbmig/loop/orchestrator.py` | 마무리에 쓸 수정 루프(`CompletionLoop`)를 만듭니다. 오류 목록과 차단 목록은 실행의 것과 따로 두고, LLM 예산은 함께 씁니다. |
| 1.3.5 | `CompletionLoop.complete` | `sbmig/loop/completion.py` | 라이브러리 하나의 흔적을 저장된 스크립트로 먼저, 그다음 LLM으로 고쳐 봅니다. 빌드가 통과하고 흔적이 줄어든 시도만 남기고 나머지는 되돌립니다. 실제 작업은 `_complete`가 합니다. |
| 1.3.6 | `CompletionLoop._stale_management` | `sbmig/loop/completion.py` | `_complete` 안에서: 이제 어느 pom도 쓰지 않는 관리 항목을 LLM 없이 먼저 지웁니다. 지운 뒤 빌드로 확인합니다. |
| 1.3.7 | `plan_script_step` | `sbmig/triage/scripts.py` | `_complete` 안에서: 다음에 무엇을 시도할지 정합니다. 수정 루프와 같은 순서(reuse, augment, new)를 따르고, 케이스 id는 `eol-…`로 시작합니다. |
| 1.3.8 | `CompletionLoop._one_try` | `sbmig/loop/completion.py` | `_complete` 안에서: 정해진 시도 하나를 실행합니다. 수정 루프의 `BuildFixLoop._run_script`나 `BuildFixLoop._llm_try`를 그대로 씁니다. LLM에 묻는 횟수는 `completion.max_llm_tries`(2)까지입니다. |
| 1.3.9 | `Orchestrator._completion_build` | `sbmig/loop/orchestrator.py` | `_complete` 안에서(`rebuild`로 넘겨받아): 시도할 때마다 계획된 최종 빌드를 모두 다시 돌립니다(label `eol<n>`). 이 빌드의 결과는 오류 목록, 수정 루프, KB 오류 기록에 넣지 않습니다. |
| 1.3.10 | `CompletionLoop._roll_back` | `sbmig/loop/completion.py` | `_complete` 안에서: 남기지 않기로 한 시도를 되돌립니다. 되돌리지 못하면 상태가 `unconfirmed`가 됩니다. |
| 1.3.11 | `Orchestrator._completion_settle` | `sbmig/loop/orchestrator.py` | 라이브러리 하나를 마칠 때마다 프로젝트가 마지막으로 빌드가 통과한 커밋에 깨끗하게 있는지 확인합니다. 아니면 그 커밋으로 되돌립니다. |
| 1.3.12 | `Orchestrator._completion_unconfirm` | `sbmig/loop/orchestrator.py` | 되돌리지 못한 시도가 있다는 기록을 남깁니다. 플래그 `library-completion-unconfirmed`와 인수인계 줄이 남고, 이 실행은 성공이 아닌 것이 됩니다. |
| 1.3.13 | `Orchestrator._completion_record` | `sbmig/loop/orchestrator.py` | 라이브러리 하나의 마무리 결과를 `report.library_completions`와 저널 `library_completion`에 남깁니다. |

쓰는 것: 저널 `library_completion`, `library_completion_scan`, `library_completion_build`를 남깁니다. 시도를 남겼으면 그 시도가 통과한 빌드가 `_verify_results`를 대신합니다.
KB의 `eol-…` 케이스에는 스크립트와, 그 스크립트가 성공하고 실패한 횟수가 쌓입니다.

### 9.2 부모 체인이 관리하는 버전 표기 지우기: `_version_tidy`

언제 도는지: `layout.final_version_tidy`가 `any`(기본값) 또는 `gte`이고, 9.1과 같은 조건이 맞을 때 돕니다. 전체 이관이 성공한 실행과, 업그레이드를 적용하고 성공한 프레임워크 실행에서 돕니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._tidy_not_for` | `sbmig/loop/orchestrator.py` | 이 실행에서 버전 표기를 지우지 않아야 하면 그 이유를 돌려줍니다. |
| 2 | `Orchestrator._version_tidy_run` | `sbmig/loop/orchestrator.py` | 버전 표기를 pom에서 지우고 빌드로 확인합니다. 빌드가 실패하면 지운 행 가운데 newer와 unknown을 되살려 다시 빌드하고, 그래도 실패하면 older까지 되살려 한 번 더 빌드합니다. 끝내 통과하지 못하면 `_tidy_revert`로 모두 되돌립니다. 도중에 예외가 나면 바깥에서, 확인되지 않은 pom을 되돌립니다. |
| 2.1 | `has_tidy_candidates` | `sbmig/restructure/version_tidy.py` | pom만 읽어 지울 후보가 있는지 봅니다. 후보가 없으면 Maven을 부르지 않고 상태 `nothing`으로 끝납니다. |
| 2.2 | `Orchestrator._tidy_capture` | `sbmig/loop/orchestrator.py` | 이관이 끝난 프로젝트가 실제로 쓰는 버전 목록(effective dependencyManagement)을 빌드 대상마다 받아 둡니다. `logs/effective-depmgmt-final.json`에 저장합니다. |
| 2.3 | `plan_version_tidy` | `sbmig/restructure/version_tidy.py` | 의존성, 관리 항목, 속성 가운데 어떤 버전 표기를 지울지 정합니다. 지울 행마다 적힌 버전이 부모가 관리하는 버전과 어떤 관계인지(older / newer / same / unknown)도 적어 둡니다. |
| 2.4 | `apply_version_tidy` | `sbmig/restructure/version_tidy.py` | 계획한 행을 pom에서 지웁니다. 커밋은 `_tidy_commit`이 따로 합니다. |
| 2.5 | `Orchestrator._tidy_build` | `sbmig/loop/orchestrator.py` | 버전 표기를 지운 뒤에도 빌드가 통과하는지, 계획된 최종 빌드를 같은 명령으로 다시 돌려 확인합니다(label `tidy<n>`). 많아야 세 번입니다. |
| 2.6 | `Orchestrator._tidy_put_back` | `sbmig/loop/orchestrator.py` | 지우기 전에 읽어 둔 바이트로 pom을 원래대로 되돌리고, 바이트까지 같은지 확인합니다. 되돌리지 못하면 `unconfirmed`가 됩니다. |
| 2.7 | `Orchestrator._tidy_confirm` | `sbmig/loop/orchestrator.py` | 버전을 지운 뒤 통과한 빌드를 `report.final_build`와 `_verify_results`에 넣어 이 실행의 최종 빌드로 삼습니다. |
| 3 | `Orchestrator._tidy_measure` | `sbmig/loop/orchestrator.py` | 버전 목록을 다시 받아, 지운 행에 적어 둔 관리 버전을 실제 값으로 고칩니다. 확인 빌드가 통과한 뒤에 받습니다. |
| 4 | `Orchestrator._tidy_record` | `sbmig/loop/orchestrator.py` | 지운 버전과 결과를 `report.version_tidy`와 저널 `version_tidy`에 남깁니다. 상태는 `applied` / `partial` / `reverted` / `nothing` / `skipped` / `unconfirmed` 가운데 하나입니다. |
| 5 | `Orchestrator._tidy_unconfirm` | `sbmig/loop/orchestrator.py` | pom을 되돌리지 못했으면 플래그 `version-tidy-unconfirmed`를 붙입니다. 버전 지우기 때문에 실행이 성공이 아니게 되는 것은 이 경우뿐입니다. |

쓰는 것: 저널 `version_tidy`, `version_tidy_build`, `version_tidy_notes`, 파일 `logs/effective-depmgmt-final.json`, 그리고 커밋(`TIDY_COMMIT` 등)입니다.

### 9.3 산출물 비교: `_packaging_compare`

언제 도는지: 4절에서 변환 전 목록을 만들어 둔 실행에서 돕니다. 최종 빌드가 모두 통과하지 않았으면 비교하지 않고 `skipped build-failed`로 기록합니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._packaging_compare` | `sbmig/loop/orchestrator.py` | 이관 결과의 산출물을 읽어 변환 전 목록과 비교합니다. 9절의 함수가 돌린 마지막 확인 빌드가 실패했거나, 변경을 되돌린 뒤 다시 빌드하지 않아 `target/`이 결과와 다를 수 있으면, 비교하지 않고 `unknown`으로 둡니다. |
| 1.1 | `index_result` | `sbmig/analyze/packaged.py` | 모듈마다 `target/`에 있는 산출물을 읽습니다. 마지막 빌드를 시작한 시각보다 오래된 파일은 무시합니다. |
| 1.2 | `Orchestrator._packaging_final_files` | `sbmig/loop/orchestrator.py` | 원래 파일마다 결과 프로젝트의 어느 파일이 되었는지 찾습니다. 그 파일의 sha256과, Maven이 산출물 안에 넣는 경로도 함께 구합니다. |
| 1.3 | `compute_origins` | `sbmig/report/codediff.py` | 결과 파일이 원래 어느 파일에서 왔는지 찾습니다. 코드 변경 화면과 같은 규칙을 쓰며, 이름이 같은지만 보지 않고 옮긴 파일도 새 경로에서 찾습니다. |
| 1.4 | `compare` | `sbmig/analyze/packaged.py` | 변환 전 목록에 있던 항목이 결과에도 있는지 하나씩 봅니다. 실제로 비교해 본 항목만 빠졌다고("missing") 말합니다. |
| 2 | `Orchestrator._packaging_record` | `sbmig/loop/orchestrator.py` | 비교 결과를 `report.packaging`과 저널 `packaging_check {side: result}`에 남깁니다. 빠진 것이 있으면 플래그 `packaged-content-missing`을 붙이지만, 실행의 성공 판정은 바꾸지 않습니다. |

쓰는 것: `logs/result-artifacts.json`을 씁니다.

### 9.4 임시 루트 pom 제거: `_end_generated_root`

`_end_generated_root`는 두 가지 일을 합니다. 먼저 `_remove_generated_root`를 불러 임시 루트 pom을 지울지 정합니다. 이어서 `_end_profile_modules`를 불러, 접수가 주석으로 바꿔 둔 프로필의 모듈 목록을 되돌리거나 그대로 둡니다.

루트 pom은 다음 조건이 모두 맞을 때 지웁니다. 접수가 루트 pom을 만들었고, 그 pom이 최상위 pom 하나만 나열하며(프로필 안에서만 나열된 모듈과 `<parent>`로만 이어져 더 넣은 모듈은 세지 않습니다), 프로젝트 구조를 유지하는 실행(범위가 `jdk-jakarta`이고 `convert`가 아님)이어야 합니다.
일반 프로젝트의 전체 이관에서는 루트 pom이 결과의 일부라서 지우지 않습니다. 중단된 실행은 `_finalize`의 앞부분에서 `_end_generated_root`를 부릅니다.

프로필의 모듈 목록을 되돌릴지는 루트 pom을 지웠는지에 따라 다릅니다. 루트 pom을 지웠으면 목록을 올린 글자 그대로 되돌립니다(커밋 `finalize: profile module lists put back (…)`).
목록을 치워 둔 실행이 계획의 단계를 하나도 시작하지 않았거나 미리 보기이면, `_remove_root_early`가 접수가 만든 루트 pom도 Maven을 부르지 않고 지운 뒤 목록을 되돌립니다. 그래서 결과에 임시 루트 pom이 남지 않습니다.
루트 pom이 남으면 목록을 되돌리지 않습니다. 그 모듈은 루트 pom이 계속 나열하고, 인수인계에는 pom마다 한 줄을 남깁니다(커밋 `finalize: profile module lists stay out, the root pom lists those modules (…)`).
되돌리지 못한 pom이 있으면 플래그 `profile-modules-not-restored`와 인수인계 첫 줄을 남깁니다.
프레임워크 실행에서 루트 pom을 지우는 것이 무엇을 뜻하는지는 [03 문서 13.1절](03-migration-framework.md#131-접수가-만든-루트-pom-지우기)에 있습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.generated_root_will_go` | `sbmig/loop/orchestrator.py` | 접수가 만든 루트 pom을 지울 실행인지 위의 조건으로 정합니다. |
| 2 | `Orchestrator._root_keep_reason` | `sbmig/loop/orchestrator.py` | 루트 pom을 지우면 안 되는 이유가 있으면 돌려줍니다. 다른 pom이 그 루트를 부모로 쓰거나 모듈 목록이 바뀌었을 때입니다(저널 `aggregator_kept`). |
| 3 | `Orchestrator._prefetch_before_removal` | `sbmig/loop/orchestrator.py` | 루트에서만 돌릴 수 있는 Maven 조회를 루트 pom을 지우기 전에 미리 해 둡니다. javax jar 목록을 구하는 조회입니다. |
| 4 | `Workspace.delete` | `sbmig/core/workspace.py` | 루트의 pom.xml을 지우고 `finalize: generated root pom removed (<모듈>)`로 커밋합니다. 실패하면 파일을 되살립니다. |
| 5 | `Orchestrator._rename_after_removal` | `sbmig/loop/orchestrator.py` | 보고서에 나오는 프로젝트 이름을 남은 최상위 pom의 artifactId로 바꿉니다. 지운 루트 pom의 이름이 보고서에 남지 않게 하기 위해서입니다. 저널은 `project_renamed`입니다. |
| 6 | `Orchestrator._end_profile_modules` | `sbmig/loop/orchestrator.py` | 접수가 치워 둔 프로필의 모듈 목록을 위에서 설명한 규칙대로 되돌리거나 주석으로 둡니다. |
| 6.1 | `Orchestrator._remove_root_early` | `sbmig/loop/orchestrator.py` | 프로필의 모듈 목록을 치워 둔 실행이 계획의 단계를 하나도 시작하지 않았거나 미리 보기이면, 목록을 되돌리기 전에 루트 pom을 지우고 커밋합니다. 치워 둔 목록이 없는 실행에서는 부르지 않습니다. 이번 실행이 만들었다고 기록된 루트 pom만 지웁니다. 저널 `aggregator_removed`에 이유가 `why`로 붙습니다. |
| 6.2 | `Orchestrator._put_back_profile_modules` | `sbmig/loop/orchestrator.py` | 루트 pom이 결과에 없을 때 치워 둔 프로필의 `<modules>`를 올린 글자 그대로 되돌리고 커밋합니다. 되돌리지 못한 pom이 있으면 플래그 `profile-modules-not-restored`와 인수인계 첫 줄을 남깁니다. |
| 6.3 | `Orchestrator._early_root_line` | `sbmig/loop/orchestrator.py` | 접수가 남긴 인수인계 줄을 「루트 pom을 지웠고 목록을 원래대로 되돌렸다」는 내용으로 바꿉니다. |
| 6.4 | `Orchestrator._move_profile_modules` | `sbmig/loop/orchestrator.py` | 루트 pom이 결과에 남을 때 치워 둔 프로필의 모듈 목록을 되돌리지 않고 주석으로 남깁니다. 되돌리면 그 모듈이 두 번 나열되기 때문입니다. pom마다 인수인계 한 줄을 남기고, 저널은 `profile_modules_moved`입니다. |

### 9.5 저장소에서 받는 라이브러리의 jar 파일 지우기: `jar_cleanup_step.run`

언제 도는지: `layout.remove_bundled_jars`가 true(기본값)이고, 분석이 프로젝트 안에서 jar 파일을 찾았고, 최종 빌드가 통과했을 때 돕니다. 레시피만 적용하는 프레임워크 실행에서도 돌고, 취약점 조치만 하는 실행에서는 돌지 않습니다.
하는 일: 빌드가 저장소에서 받는 라이브러리와 `groupId:artifactId`가 같은 jar 파일을 프로젝트에서 지웁니다. 그런 다음 다시 빌드해서 결과 산출물에 그 라이브러리가 들어 있는지 확인합니다. 확인하지 못한 것은 되돌립니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `not_for` | `sbmig/loop/jar_cleanup_step.py` | 이 실행에서 jar 지우기를 하지 않아야 하는지 봅니다. `layout.remove_bundled_jars`, 분석이 찾은 jar, 최종 빌드 결과를 봅니다. 하지 않는 실행에는 기록도 남기지 않습니다. |
| 2 | `find_files` | `sbmig/restructure/jar_cleanup.py` | 분석 때 찾은 jar의 지금 경로를 파일 내용으로 찾습니다. 재구성이 파일을 옮겼을 수 있기 때문입니다. |
| 3 | `never_reason` | `sbmig/restructure/jar_cleanup.py` | 지우면 안 되는 jar인지 보고 그 이유를 정합니다. 좌표를 모르거나, system 의존성이 가리키거나, pom에 파일 이름이 적힌 jar는 남깁니다(pom의 주석에 적힌 것은 세지 않습니다). 웹 루트에서 `WEB-INF` 밖에 있거나 시작 커밋에 없는 jar도 남깁니다. 로컬 저장소의 같은 버전 jar와 내용이 다르거나, 내용을 확인할 수 없는데 이름이 표준이 아닌 파일도 마찬가지입니다. |
| 4 | `module_libs` | `sbmig/restructure/jar_cleanup.py` | Maven이 모듈마다 어떤 라이브러리를 받는지, 그 버전과 scope를 의존성 트리에서 읽습니다. 읽지 못하면 상태가 `skipped`가 됩니다. |
| 5 | `plan` | `sbmig/restructure/jar_cleanup.py` | 어느 jar 파일을 지우고 어느 `provided` scope를 풀지 정합니다. |
| 6 | `apply_scope_edits` | `sbmig/restructure/jar_cleanup.py` | 라이브러리가 산출물에 들어가도록 pom의 `provided` 표시를 풉니다. 그 라이브러리를 선언한 모듈의 pom만 고치고, 부모 pom, 관리 항목, 컨테이너 API는 건드리지 않습니다. |
| 7 | `failed` | `sbmig/restructure/jar_cleanup.py` | 다시 빌드한 산출물을 보고 되돌려야 할 파일을 고릅니다. `WEB-INF/lib`나 `BOOT-INF/lib`에 라이브러리가 들어 있지 않으면 고릅니다. 상관없는 산출물의 라이브러리 목록이 달라졌으면, 거기서 빠진 파일과 scope를 고친 파일도 고릅니다. 고른 파일만 되돌리고 한 번 더 빌드합니다. |
| 8 | `record` | `sbmig/restructure/jar_cleanup.py` | `report.removed_jars`와 `logs/removed-jars.json`에 남길 기록을 만듭니다. 상태는 `done` / `nothing` / `unconfirmed` / `skipped` / `not-restored` 가운데 하나입니다. |
| 9 | `drop_lines` | `sbmig/loop/jar_cleanup_step.py` | 앞 단계가 남긴 안내 줄에서 이미 지운 파일의 이름을 뺍니다. |

쓰는 것: 저널 `bundled_jars_cleanup_remove`, `bundled_jars_cleanup`, `bundled_jars_cleanup_build`와 플래그 `bundled-jars-removed`, `bundled-jars-unconfirmed`, `bundled-jars-not-restored`입니다. 되돌리지 못한 파일이 있을 때(`not-restored`)만 실행이 성공이 아닌 것이 됩니다.
확인하는 빌드는 두 번까지 합니다(label `jars1`, `jars2`). 모두 되돌렸으면 한 번 더 빌드해서(label `jars-base`) 마지막 빌드가 결과 프로젝트의 빌드가 되게 합니다. 도중에 실행이 끊겨도 먼저 모두 되돌립니다.

## 10. 마무리: `_finalize`

언제 도는지: 모든 실행에서 돕니다. `_run_guard`의 `finally`에서 부르기 때문에, 중단된 실행이나 접수에서 거절된 실행도 여기를 지납니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._finalize` | `sbmig/loop/orchestrator.py` | 실행이 끝날 때 `report.md`, `report.json`, `changes.patch`, `result.zip`을 씁니다. 먼저 중단된 실행의 임시 루트 pom을 지울지 정하고, LLM 사용량과 비용을 더하고, 수정 루프의 플래그를 보고서로 옮깁니다. 이어서 성공인지 정하고 미해결 오류, 차단 항목, infra 플래그, 운영자 확인, 권고와 인수인계를 보고서에 채웁니다. 끝으로 오류 목록과 KB, 보고서, patch와 zip 순서로 씁니다. |
| 1.1 | `Orchestrator._finalize_normalization` | `sbmig/loop/orchestrator.py` | 정규화를 한 실행이면 그 기록으로 인수인계의 맨 앞 줄을 씁니다([03 문서 7절](03-migration-framework.md#7-정규화-모듈-밖-폴더에서-빌드하는-모듈)). |
| 2 | `compute_llm_cost` | `sbmig/report/cost.py` | 이 실행에서 LLM을 쓴 비용을 계산합니다. 수정 시도, 검토, 마무리, 계획 조언에서 쓴 양을 모델별로 셉니다. |
| 3 | `Orchestrator._classify_bundled_jars` | `sbmig/loop/orchestrator.py` | 동봉 jar 가운데 목표 부모 체인이 이미 관리하는 라이브러리(g:a가 같은 것)에 `superseded: …` 메모를 붙입니다. |
| 4 | `Orchestrator.build_succeeded` | `sbmig/loop/orchestrator.py` | 이관이 성공했는지 정해 `report.success`에 넣을 값을 돌려줍니다. 최종 빌드가 모두 통과해야 하고, `restructure-failed`, `hollow-reactor`, 중단이 없어야 합니다. 버전 지우기, 라이브러리 마무리, 프레임워크 클래스 옮겨 쓰기, XML 빈 옮기기 가운데 되돌리지 못한 것이 있어도 성공이 아닙니다. 줄인 범위의 실행은 레시피가 실패했으면 성공이 아닙니다. |
| 5 | `Orchestrator.final_builds_passed` | `sbmig/loop/orchestrator.py` | 최종 빌드가 모두 통과했는지만 알려 주며, 이 값이 `report.build_passed`입니다. 플래그나 중단 여부는 따지지 않습니다. 결과 줄의 `build=` 토큰이 이 값을 읽습니다. |
| 6 | `Orchestrator._finalize_javax_inventory` | `sbmig/loop/orchestrator.py` | 아직도 javax API를 끌어오는 jar가 무엇인지 목록을 만듭니다. 이 목록으로 차단 항목에 어떤 의존성 때문에 들어왔는지를 채웁니다. |
| 7 | `Orchestrator._finalize_blocked` | `sbmig/loop/orchestrator.py` | 실행 전체의 차단 항목을 보고서에 모읍니다. 최종 빌드가 통과했으면 더 이상 보이지 않는 항목은 뺍니다(저널 `blocked_resolved`). |
| 7.1 | `Orchestrator._finalize_webxml_disabled` | `sbmig/loop/orchestrator.py` | 재구성이 web.xml에서 옮겨 만든 등록과 Tomcat 보완 파일이 결과 코드에 그대로 있는지 확인합니다. 없어진 등록이 있으면 등록마다 인수인계 줄을 쓰고 플래그 `webxml-registration-disabled`를 붙입니다. 보완 파일이 바뀌었으면 `tomcat-safeguard-changed`를 붙입니다. |
| 8 | `Orchestrator._rewrite_failed_followup` | `sbmig/loop/orchestrator.py` | 변환이 실패한 실행이면 그 사실을 인수인계 앞쪽에 넣습니다. ADF, Struts 1, 속 빈 reactor(`hollow-reactor`)를 알리는 줄 바로 다음입니다. |
| 9 | `Orchestrator._finalize_pomless` | `sbmig/loop/orchestrator.py` | 저장소에 pom이 없어서 최소한의 pom을 만들어 빌드한 라이브러리가 있으면 알립니다. 플래그 `pomless-library`와 인수인계 줄을 남깁니다. |
| 10 | `Orchestrator._infra_flags` | `sbmig/loop/orchestrator.py` | 프로젝트가 아니라 환경 문제로 실패한 실행에 플래그를 붙입니다. 종류는 `infra:llm`, `infra:maven`, `infra:jdk`, `infra:http-blocked`, `infra:repository`, `infra:disk`, `infra:file-lock`입니다. 프로젝트를 잇달아 돌리는 `sbmig fleet`은 이 플래그를 보고 멈춥니다. |
| 11 | `Orchestrator._finalize_operator_checks` | `sbmig/loop/orchestrator.py` | 결과에 남아 있는 메이저 업그레이드와 라이브러리 교체를 보고서의 "운영자 확인 필요"로 모읍니다. 하나라도 있으면 플래그 `major-upgrade`를 붙입니다. |
| 12 | `Orchestrator._finalize_advisories` | `sbmig/loop/orchestrator.py` | 라이브러리 권고가 이관이 끝난 프로젝트에도 여전히 맞는지 다시 확인합니다(`verify_advisories`). 그 결과로 후속 조치(`followups_for`)와 인수인계를 만듭니다. |
| 12.1 | `build_handover` | `sbmig/report/handover.py` | 보고서의 인수인계 절을 만듭니다. 바뀐 버전, 원래 그대로 둔 버전, "이제부터 담당팀이 할 일"이 들어갑니다. |
| 13 | `Orchestrator._finalize_errors` | `sbmig/loop/orchestrator.py` | 오류 목록에서 아직 열려 있는 항목을 unresolved로 닫습니다. 이어서 `errors.jsonl`과 `errors.md`를 쓰고 KB에 기록합니다. |
| 13.1 | `RunErrors.end_of_run` | `sbmig/loop/entries.py` | 열린 항목을 닫고 상태별로 몇 개인지 돌려줍니다. 이어서 `RunErrors.write`가 파일을 씁니다. |
| 13.2 | `FileKnowledgeBase.record_run` | `sbmig/kb/store.py` | 이번 실행의 오류를 KB에 쌓아 다음 실행이 참고하게 합니다. `kb-v2/errors.jsonl`, `cases.md`, `cases/<case_id>/`에 기록합니다. 이전 규칙으로 서명된 줄이 있으면 지금 규칙으로 다시 서명합니다. |
| 13.3 | `CaseStore.record_run` | `sbmig/errors/cases.py` | 케이스마다 어느 프로젝트에서 나왔는지, 해결됐는지, 마지막으로 어떻게 해결했는지를 쌓습니다. |
| 14 | `collect_code_changes` | `sbmig/report/changes.py` | 7절이나 8절에서 잡은 시작점 이후에 고친 파일의 목록을 만들어 `report.code_changes`에 넣습니다. |
| 15 | `upload_paths` | `sbmig/loop/normalize_step.py` | 정규화가 파일을 옮긴 실행이면 보고서에 적힌 경로를 올린 프로젝트의 경로로 바꿉니다. 요청자가 올린 프로젝트에서 그 파일을 찾을 수 있게 하기 위해서입니다. |
| 16 | `write_report` | `sbmig/report/writer.py` | 보고서를 `report.json`과 `report.md` 두 파일로 씁니다. |
| 16.1 | `render_markdown` | `sbmig/report/markdown.py` | 보고서의 본문을 만듭니다. `report.language: en`이면 진단 보고서이고, `ko`(회사 설정)면 `render_guide_ko`(`sbmig/report/guide_ko.py`)가 만드는 요청자용 안내서입니다. |
| 17 | `Workspace.write_patch` | `sbmig/core/workspace.py` | 올린 상태의 스냅샷(`convert`로 전환한 실행은 전환 커밋)과 결과가 어떻게 다른지 `changes.patch`로 씁니다(`report.include_diff`). |
| 18 | `Workspace.zip_result` | `sbmig/core/workspace.py` | 이관이 끝난 프로젝트를 `result.zip`으로 묶습니다(`report.zip_result`). 묶지 못하면 보고서를 한 번 더 써서 zip 경로를 뺍니다. |
| 19 | `write_code_diff` | `sbmig/report/codediff.py` | 웹 화면의 「코드 변경」에서 보여 줄 기록을 `codediff/`에 씁니다. |

쓰는 것: 실행 폴더 바로 아래에 `report.md`, `report.json`, `errors.md`, `errors.jsonl`, `changes.patch`, `result.zip`, `codediff/`가 생깁니다.
저널의 마지막 줄은 `report`이고 `success`, `build_passed`, `flags`, `unresolved`, `blocked`, `llm_calls`, `outputs`가 담깁니다.

종료 코드와 결과 줄은 실행 프로세스가 보고서를 보고 정합니다(`report_exit_code`, `report_result_line`, 둘 다 `sbmig/report/result_line.py`). 웹 서버가 종료 코드와 결과 줄을 읽어 화면에 보일 실행 결과를 정하는 과정은 01 문서에 있습니다.
- 3: 중단됐거나 거절된 실행입니다(`aborted`, `aborted:…`, `mvn-not-found`).
- 0: `report.success`이고 차단 항목이 없는 실행입니다.
- 2: 그 밖의 실행입니다. 빌드가 실패했거나, 차단 항목이 있거나, `hollow-reactor`, `restructure-failed`가 붙었거나, 9절의 함수가 되돌리지 못한 변경을 남겼거나, 줄인 범위의 실행에 `rewrite-failed`가 남은 경우입니다. `stop_after`나 dry-run 때문에 최종 빌드를 하지 않은 실행도 2입니다.
- 운영자가 옮겨 적는 줄은 `SBMIG-RESULT … build=… review=<verdict> …`입니다. `build=`의 값은 `report_build_ok`가 정합니다.

멈추거나 실패하는 경우: `_finalize`의 오류 때문에 실행이 실패하지는 않습니다. 보고서를 쓰지 못하면 플래그 `report-failed: …`, 오류 목록을 쓰지 못하면 `errors-failed: …`가 붙습니다.
이관이 끝난 뒤 취약점 조치가 이어지는 조건과 넘겨받는 방식은 01 문서와 04 문서에 있습니다.

## 11. LLM을 부르는 곳

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `make_llm_client` | `sbmig/fix/client.py` | 설정에 맞는 LLM 클라이언트를 만듭니다. `llm.provider`에는 company(기본값), openai_compatible, anthropic, fake, plugin을 쓸 수 있습니다. 키는 환경 변수에서만 읽습니다. |
| 2 | `CompanyClient.complete` | `sbmig/fix/company.py` | 회사 게이트웨이로 LLM 요청을 보냅니다. `requests.post`를 한 번 부르는 방식이고, 재시도와 세션 이어 쓰기도 여기서 합니다. |
| 3 | `_BudgetedLLM.complete` | `sbmig/loop/orchestrator.py` | LLM을 부르기 전에 실행 예산(`loop.max_llm_calls`)에서 한 번을 셉니다. 구조 검토, 옮겨 쓰기(03 문서 11절), XML 빈 옮기기가 이 함수를 거칩니다. 실패한 호출도 셉니다. |
| 4 | `advise_plan` | `sbmig/plan/planner.py` | 계획에 더할 레시피가 있는지 LLM에 묻습니다. `plan.advisor: llm`일 때만 부르고, 프롬프트는 `_advisor_prompt`가 만듭니다. |
| 5 | `StructureReviewer._call` | `sbmig/review/reviewer.py` | 재구성된 프로젝트의 pom과 모듈 구조를 검토해 달라고 LLM에 요청합니다. 프롬프트는 `collect_review_input`과 `system_prompt`가 만들고, role은 `structure_review`입니다. |
| 6 | `LLMFixer.propose_script` | `sbmig/fix/fixer.py` | 빌드 오류를 어떻게 고칠지 LLM에 묻습니다. 수정 루프와 라이브러리 마무리가 씁니다. 프롬프트는 `ContextPacker.pack_script`와 `LLMFixer.build_script_messages`가 만들고 `LLMFixer._call`이 보냅니다. 02b 문서에서 설명합니다. |
| 7 | `LLMFixer.verify_guide` | `sbmig/fix/fixer.py` | 운영자가 확인할 내용을 LLM에 물어 받습니다. 수정이 라이브러리의 메이저 버전을 올렸거나 라이브러리를 바꿨는데 LLM의 답에 `<verify>`가 없을 때 부릅니다. |
| 8 | `ask` | `sbmig/beanjava/ask.py` | XML 빈 정의를 Java 설정으로 옮겨 달라고 XML 파일 하나씩 묻습니다. 보통 이관에서도 돕니다. [03 문서 12절](03-migration-framework.md#12-마무리-2-xml-빈-정의를-java-설정으로-옮기기)에서 설명합니다. |
| 9 | `ask` | `sbmig/port/ask.py` | convert 실행에서 프레임워크를 쓰는 클래스를 다시 써 달라고 묻습니다. [03 문서 11절](03-migration-framework.md#11-마무리-1-프레임워크-클래스-옮겨-쓰기-convert)에서 설명합니다. |

`fix.plugin`을 설정하면 6번 함수 대신 사내 코딩 에이전트 플러그인이 `propose_script`를 맡습니다(`resolve_fixer_plugin`, `sbmig/llm/registry.py`).
네트워크 없이 시험할 때는 `llm.provider: fake`와 `llm.base_url: replay:<dir>`로 저장된 기록을 재생합니다.
