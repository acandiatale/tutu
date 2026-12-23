# 02. 일반 프로젝트의 이관 흐름 (접수부터 보고서까지)

이 문서는 사내 프레임워크를 쓰지 않는 Maven 프로젝트를 JDK 21과 Spring Boot로 옮기는 실행 한 번을 코드가 도는 순서대로 따라간다.
`Orchestrator.step_intake`에서 시작해 `Orchestrator._finalize`에서 끝난다.
단계마다 호출하는 함수를 표로 적었다. 코드를 옆에 열어 두고 읽으면 된다.

- 먼저 읽을 문서: [01-entry.md](01-entry.md). 웹 서버, 빌드 파드, 작업 폴더, 그래프 엔진이 `Orchestrator`를 어떻게 부르는지 설명한다.
- 수정 루프는 분량이 많아 따로 뺐다: [02b-migration-fix-loop.md](02b-migration-fix-loop.md).
- 사내 프레임워크 프로젝트가 다르게 가는 곳: [03-migration-framework.md](03-migration-framework.md).
- 이관 뒤에 이어지는 취약점 조치: [04-remediation.md](04-remediation.md).

표의 `파일`은 저장소 경로다. `순서`의 `2.1`은 2번 호출 안에서 부르는 함수라는 뜻이다.
작은 도우미 함수와 값만 읽는 함수는 뺐다.

## 흐름 한눈에 보기

```text
Orchestrator.run                         (sbmig/loop/orchestrator.py)
 └ _run_guard                            새 RunReport, 무슨 일이 있어도 끝에 _finalize
    refused_at_intake                    ZIP 풀기 한도 초과면 여기서 끝 (exit 3)
    loop.engine = graph(기본) → sbmig.graph.run_graph 가 아래 step_* 를 노드로 부른다
    loop.engine = inline      → Orchestrator._run 이 같은 순서로 부른다

 1  step_intake          setup 훅, git 스냅샷, 사전 점검, Struts 1 검사,
                         [framework: 버전 하한, convert]  빌드 도구, pom 정리,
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
 7  step_finish          [framework: port, XML 빈] → 라이브러리 마무리 → 버전 정리
                         → 산출물 비교 → 임시 루트 pom 제거
 8  _finalize            성공 판단, 차단 목록, 인수인계, 오류 목록과 KB,
                         report.json / report.md, changes.patch, result.zip
```

단계 묶음(phase)은 `step_plan`이 같은 phase의 단계를 이어 붙여 만든다.
MSA는 서비스마다 `transform.rewrite@<서비스>`와 `verify.build@<서비스>`가 생기므로 같은 phase가 여러 번 나올 수 있다.

## 0. 실행 틀: `run`과 `_run_guard`

언제 도는지: 매 실행. `flow`가 `remediation`이면 이 문서가 아니라 [04-remediation.md](04-remediation.md)의 흐름이다.
Job 모드의 자식 프로세스는 `Orchestrator.run`으로 들어오고, in-process 웹 실행은 `stream_graph`가 같은 `_run_guard`를 직접 연다([01-entry.md](01-entry.md)의 2.3). 그 아래 단계는 같다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.run` | `sbmig/loop/orchestrator.py` | 실행 방식과 프레임워크 처리 방법을 검사하고 `_run_guard` 안에서 엔진을 고른다. 보고서를 반환한다. |
| 1.1 | `Orchestrator._run_guard` | `sbmig/loop/orchestrator.py` | 실행별 상태를 비우고 새 `RunReport`를 만든다. 예외가 나면 중단으로 기록하고, 계획 뒤였으면 최종 빌드를 시도한 뒤 반드시 `_finalize`를 부른다. |
| 1.2 | `begin_run` | `sbmig/build/target_boot.py` | 이 실행의 목표 Boot 답을 한 번만 정하도록 상자를 연다. 끝에서 `end_run`이 닫는다. |
| 1.3 | `Orchestrator.refused_at_intake` | `sbmig/loop/orchestrator.py` | `ws.intake_refusal`(ZIP 풀기 한도 초과)이 있으면 그 사유로 중단하고 아무 단계도 돌리지 않는다. |
| 1.4 | `run_graph` | `sbmig/graph/engine.py` | 기본 엔진이다. intake, analyze, plan, phase, finalize 노드가 아래 `step_*` 메서드를 부른다. 자세한 것은 01-entry.md에 있다. |
| 1.5 | `Orchestrator._run` | `sbmig/loop/orchestrator.py` | `loop.engine: inline`일 때 같은 단계를 같은 순서로 부른다. 묶음 사이마다 `stop.request`를 확인한다. |
| 1.6 | `Orchestrator._final_build_after_abort` | `sbmig/loop/orchestrator.py` | 계획 뒤 내부 오류로 끝난 실행도 아직 결과가 없는 최종 빌드를 수정 루프 없이 한 번 돌린다. |
| 1.7 | `Orchestrator._abort` | `sbmig/loop/orchestrator.py` | 플래그 `aborted`, 후속 조치 `run aborted: <사유>`, ERROR 로그 한 줄, 저널 `abort`를 남긴다. |
| 1.8 | `Orchestrator.late_stop` | `sbmig/loop/orchestrator.py` | 마무리 직전에 `stop.request`를 본다. 최종 빌드가 덜 끝났으면 중단, 다 끝났으면 무시한다. |

읽는 것 / 쓰는 것: 저널 첫 줄 `framework_mode`(`chosen`, 기본값을 못 써서 바꿨으면 `fallback`). 상태 필드 `report`, `abort_reason`.

멈추거나 실패하는 경우: `MissingComponentError`는 `missing component: …`, 그 밖의 예외는 `internal error: …`로 중단한다.
둘 다 보고서는 남고 종료 코드는 3이다. 종료 코드 규칙은 10절 끝에 있다.

실행이 받는 값 가운데 `stop_after`와 `dry_run`이 아래 절의 조건에 자주 나온다. `stop_after`는 `POST /api/runs`가 받는 값이고, 적힌 단계까지만 돌고 끝낸다.
화면에는 이 값을 고르는 칸이 숨겨져 있어서 화면에서 시작한 실행에는 이 값이 없다. `dry_run`은 웹으로 시작한 실행에서는 켜지지 않는다.
그래서 웹 실행은 아래에 적힌 dry-run의 경우에 들지 않는다.

## 1. 접수: `step_intake`

언제 도는지: 매 실행. `flow: remediation`이면 `edits=False`로 돌아 프로젝트를 바꾸는 일은 모두 건너뛴다.
dry-run이면 setup 훅을 부르지 않는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.step_intake` | `sbmig/loop/orchestrator.py` | `build.setup_command` 훅을 먼저 돌리고, 실패하면 실행을 끝낸다. 그다음 `_step_intake`를 부른다. |
| 1.1 | `Orchestrator._run_hook` | `sbmig/loop/orchestrator.py` | setup / teardown 명령을 셸 없이 한 번 실행한다. setup 실패는 중단, teardown 실패는 경고다. |
| 2 | `Orchestrator._step_intake` | `sbmig/loop/orchestrator.py` | 접수 본문이다. 아래 순서를 지키고 어느 하나가 False면 거기서 멈춘다. |
| 2.1 | `Workspace.git_init` | `sbmig/core/workspace.py` | 작업 사본을 git 저장소로 만든다. as-is 스냅샷이 모든 변경 비교의 기준이다. |
| 3 | `Orchestrator._preflight` | `sbmig/loop/orchestrator.py` | 사전 점검이다. 결과를 저널 `preflight` 한 줄로 남긴다. `artifacts.parent`가 비었거나 자리표시자면 후속 조치 `artifacts.parent is not configured`를 남긴다. |
| 3.1 | `Orchestrator._settings_file_problem` | `sbmig/loop/orchestrator.py` | `build.settings_file`이 없거나 비었으면 Maven을 부르기 전에 플래그 `settings-not-found`를 붙인다. |
| 3.2 | `maven_available` | `sbmig/build/mvn.py` | `mvn -v`를 돌려 Maven이 실행되는지 본다. JAVA_HOME 문제와 Maven 부재를 구분한다. |
| 3.3 | `Orchestrator._check_java_major` | `sbmig/loop/orchestrator.py` | Maven의 Java가 `build.require_java_major`(21)가 아니면 플래그 `jdk-not-21`을 붙인다. |
| 3.4 | `check` | `sbmig/build/asis_jdk.py` | `build.asis_java_home`을 쓸 수 있는지 본다. 원래 프로젝트를 빌드할 때만 쓰는 JDK다. 못 쓰면 경고만 남긴다. |
| 3.5 | `active_http_blockers` | `sbmig/build/env_errors.py` | settings의 HTTP 차단 미러가 `http://` 저장소를 덮는지 본다. 경고와 저널 `maven_http_blocker_active`만 남긴다. |
| 4 | `Orchestrator._check_struts1` | `sbmig/loop/orchestrator.py` | Struts 1 근거를 올린 트리에서 찾는다. 프로젝트로 판정되면 `intake.struts1_policy: stop`(기본)에서 거절한다. |
| 4.1 | `detect_struts1` | `sbmig/analyze/struts1.py` | 소스, 설정, web.xml 내용을 근거로 찾는다. 이름만으로는 판정하지 않는다. |
| 5 | `check_intake` | `sbmig/loop/framework_floor_step.py` | 사내 프레임워크 버전 하한을 본다. 일반 프로젝트는 그냥 지나간다. 자세한 것은 03 문서. |
| 6 | `Orchestrator._intake_convert` | `sbmig/loop/orchestrator.py` | 처리 방법이 `convert`일 때만 일한다. 일반 프로젝트는 바꿀 것이 없어 그대로 지나간다. 03 문서. |
| 7 | `Orchestrator._check_build_tool` | `sbmig/loop/orchestrator.py` | Maven 프로젝트만 받는다. Gradle이나 빌드 파일 없음은 중단, Ant는 아래 두 줄로 간다. |
| 7.1 | `detect_build_tool` | `sbmig/analyze/build_tool.py` | 트리를 보고 빌드 도구(maven, ant, gradle, none)와 이유를 정한다. |
| 7.2 | `Orchestrator._refuse_ant` | `sbmig/loop/orchestrator.py` | 기본 경로다. 중단 사유는 `intake.ant_message` 그대로, 플래그 `unsupported-build-tool:ant`. |
| 7.3 | `synthesize_pom` | `sbmig/analyze/ant.py` | `intake.ant_to_maven: true`일 때만 build.xml로 pom.xml을 만든다. 커밋 `intake: pom.xml synthesized from build.xml`. |
| 8 | `Orchestrator._intake_layout` | `sbmig/loop/orchestrator.py` | pom 구성을 첫 Maven 호출 전에 정리한다. 아래 8.1부터 8.6까지 이 순서로 돈다. |
| 8.1 | `find_stray_pom_copies` | `sbmig/analyze/pom_parser.py` | IDE 출력이나 백업 폴더에 복사된 pom을 찾는다. 자기 폴더 아래에 있는 pom의 복사본으로는 보지 않고, 프로필 안의 `<module>`도 나열로 센다. 폴더 안의 pom이 모두 그 복사본에 속할 때만 그 폴더가 `Workspace.ignored_dirs`에 들어가 이후 모든 검사에서 빠진다. |
| 8.1.1 | `Orchestrator._intake_unreadable_poms` | `sbmig/loop/orchestrator.py` | XML로 읽을 수 없는데 읽을 수 있는 어느 pom도 모듈이나 부모로 가리키지 않는 pom을 실행에서 뺀다. pom마다 인수인계 줄 하나, 플래그 `pom-unreadable-left-out`, 저널 `pom_unreadable_left_out`을 남긴다. 파일은 건드리지 않는다. |
| 8.2 | `ear_without_modules` | `sbmig/analyze/aggregator.py` | 모듈이 트리에 없는 EAR 루트면 사유를 돌려준다. 그러면 플래그 `ear-without-modules`로 중단한다. |
| 8.3 | `plan_aggregator` | `sbmig/analyze/aggregator.py` | 루트 pom 없이 형제 pom만 있으면 어떤 모듈을 묶을지 정한다. 연결되지 않은 pom은 빼고 이름을 남긴다. 프로필 안에서만 나열된 모듈도 묶는다. |
| 8.3.1 | `set_aside_profile_modules` | `sbmig/analyze/aggregator.py` | 프로필 안의 `<modules>` 요소를 실행하는 동안 주석으로 치워 둔다. 하나라도 안전하게 치울 수 없으면 아무것도 치우지 않고 예전처럼 읽는다. |
| 8.4 | `write_aggregator` | `sbmig/analyze/aggregator.py` | 생성한 루트 aggregator pom을 쓴다. 커밋 `intake: generated root aggregator pom (…)`, 플래그 `aggregator-generated`. |
| 8.5 | `dedupe_reactor` | `sbmig/analyze/aggregator.py` | reactor에 두 번 닿는 모듈의 중복 `<module>` 줄을 지운다. 플래그 `reactor-duplicate-removed`. |
| 8.6 | `strip_deploy_extensions` | `sbmig/analyze/build_extensions.py` | 배포 전송 전용 build extension을 지운다. 목록은 `knowledge/libraries/build_extensions.yml`. 플래그 `deploy-extensions-removed`. |
| 9 | `Orchestrator._intake_upgrade` | `sbmig/loop/orchestrator.py` | 프레임워크 업그레이드를 할지 정한다. 일반 프로젝트는 지나간다. 03 문서. |
| 10 | `check_parent_build_extensions` | `sbmig/build/parent_extensions.py` | 사내 부모 체인이 선언한 build extension을 받을 수 있는지 본다. `Orchestrator._intake_parent_extensions`가 부른다. 묵은 `*.lastUpdated` 표식은 지운다. 받을 수 없으면 플래그 `parent-extension-unresolvable`과 인수인계 한 줄을 남기고 계속한다. |
| 11 | `Orchestrator._intake_project_settings` | `sbmig/loop/orchestrator.py` | 프로젝트의 `.mvn` 폴더와 자기 settings 지정을 찾아 안내 한 줄을 남긴다. 파일은 바꾸지 않는다. |
| 11.1 | `project_mvn_folders` | `sbmig/build/mvn.py` | `.mvn` 폴더마다 담긴 것과 명령줄로 옮길 `-D`, `-P`를 읽는다. 플래그 `project-mvn-ignored`. |
| 12 | `Orchestrator._capture_effective` | `sbmig/loop/orchestrator.py` | 아무것도 바꾸기 전의 effective dependencyManagement를 캡처한다. 이 실행의 첫 Maven 호출이다. |
| 12.1 | `capture_effective_depmgmt` | `sbmig/build/effective.py` | `help:effective-pom`을 돌려 `logs/effective-depmgmt.json`을 쓴다. 재구성의 버전 이어받기와 인수인계가 읽는다. |

읽는 것 / 쓰는 것:
- 설정 `build.settings_file`, `build.mvn`, `build.java_home`, `build.asis_java_home`, `build.require_java_major`, `artifacts.parent`,
  `intake.ant_to_maven`, `intake.ant_message`, `intake.struts1_policy`, `intake.strip_deploy_extensions`, `layout.generate_aggregator`.
- 저널 `build_hook`, `preflight`, `struts1_project` / `struts1_traces` / `struts1_check_incomplete`, `build_tool`, `pom_synthesized`,
  `stray_pom_ignored`, `ear_without_modules`, `aggregator_generated`, `reactor_dedupe`, `build_extensions`, `parent_build_extensions`,
  `project_mvn` / `project_maven_settings`, `effective_depmgmt`.
- 상태 필드 `_generated_root`(임시 루트 pom을 나중에 지울지 판단), `_asis_jdk`, `_migration_java_major`.

멈추거나 실패하는 경우 (모두 exit 3, 보고서의 첫 줄이 사유다):
- `settings-not-found`, `mvn-not-found`, `jdk-not-21`: Maven을 돌릴 수 없다. 사유에 고칠 설정 이름이 들어 있다.
- `struts1-project`: Struts 1 프로젝트다. 사유는 `intake.struts1_message`. ADF이기도 하면 ADF 문구로 끝난다.
- `unsupported-build-tool:<도구>`: Gradle, 빌드 파일 없음, 또는 Ant(기본 설정).
- `ear-without-modules`: EAR 루트가 가리키는 모듈이 트리에 없다.
- 그 밖의 정리 단계(8.1, 8.3 이후, 10, 11)는 실패해도 경고만 남기고 계속한다.

## 2. 분석: `step_analyze`

언제 도는지: 접수가 True를 돌려준 뒤. Maven 호출이 없는 읽기 전용 단계다.
프레임워크 검사가 의존성 트리를 볼 때만 Maven을 부른다(보통 한 번, 루트가 모든 서비스를 묶지 않는 MSA는 서비스마다).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_analyze` | `sbmig/loop/orchestrator.py` | 정규화 뒤 다시 분석할 때 쓰려고 첫 분석 전 보고서를 복사해 둔다. 아래를 차례로 부른다. |
| 2 | `analyze_project` | `sbmig/analyze/analyzer.py` | `ProjectProfile`을 만든다. 프로젝트 파일은 바꾸지 않는다. |
| 2.1 | `parse_poms` | `sbmig/analyze/pom_parser.py` | 모든 pom을 읽는다. 복사본 pom은 뺀다. 인코딩은 `pom_encoding`으로 먼저 정한다. |
| 2.2 | `module_order` | `sbmig/analyze/pom_parser.py` | pom을 reactor 순서로 정렬한다. |
| 2.3 | `scan_sources` | `sbmig/analyze/source_scanner.py` | Java 소스, import, JSP, 정적 파일, web.xml 수를 센다. |
| 2.4 | `detect_libraries` | `sbmig/analyze/libraries.py` | pom과 import로 쓰는 라이브러리(spring-security, hystrix 등)를 찾는다. 레시피 선택과 권고가 이 값을 쓴다. |
| 2.5 | `classify` | `sbmig/analyze/classifier.py` | 유형을 정한다: `pure_java`, `spring_legacy`, `spring_boot`, `servlet_tomcat`, `msa`. |
| 2.6 | `boot_module_findings` | `sbmig/analyze/classifier.py` | `layout.boot_module_pattern`으로 boot 모듈을 찾고 pom으로 확인한다. |
| 2.7 | `detect_adf` | `sbmig/analyze/adf.py` | Oracle ADF 근거 계열(BC4J XML, ADF import, Model 바인딩, Faces / task flow)을 센다. |
| 2.8 | `scan_bundled_jars` | `sbmig/analyze/bundled_jars.py` | 트리에 있지만 어느 pom도 선언하지 않은 jar를 내용으로 찾는다(`intake.bundled_jars`). |
| 2.9 | `detect_framework` | `sbmig/analyze/framework.py` | 사내 프레임워크 사용 여부를 본다. 찾으면 범위가 바뀐다. 03 문서. |
| 2.10 | `scan_properties` | `sbmig/analyze/properties.py` | 외부 컨테이너가 주던 설정(JNDI, context-param, `-D`)을 코드가 읽는지 찾는다(`externalized.enabled`). |
| 3 | `Workspace.save_model` | `sbmig/core/workspace.py` | `profile.json`을 실행 폴더에 쓴다. |
| 4 | `Orchestrator._check_adf` | `sbmig/loop/orchestrator.py` | 근거 계열이 둘 이상이면 플래그 `adf-project`와 인수인계 첫 줄을 남긴다. `intake.adf_policy: stop`이면 중단한다. 하나뿐이면 `adf-traces` 메모만 남긴다. |
| 5 | `Orchestrator._check_hollow` | `sbmig/loop/orchestrator.py` | 모듈이 아무 소스도 컴파일하지 않고 소스는 다른 곳에 있는지 본다. |
| 5.1 | `detect_hollow` | `sbmig/analyze/hollow.py` | 맞으면 플래그 `hollow-reactor`(실행은 계속하지만 성공이 아님), 바깥에 소스가 더 많기만 하면 `sources-outside-reactor`. |
| 6 | `Orchestrator._note_bundled_jars` | `sbmig/loop/orchestrator.py` | 동봉 jar가 있으면 플래그 `bundled-jars`, 저널, `logs/bundled-jars.json`을 남긴다. 연결은 재구성과 수정 루프가 한다. |
| 7 | `Orchestrator._check_framework` | `sbmig/loop/orchestrator.py` | 프레임워크 검사 결과를 기록한다. 일반 프로젝트는 저널 `framework_check`만 남긴다. 03 문서. |
| 8 | `Orchestrator._evaluate_advisories` | `sbmig/loop/orchestrator.py` | 지원 종료 라이브러리 권고를 찾아 `report.advisories`에 넣는다. 차단은 없다. |
| 8.1 | `evaluate_advisories` | `sbmig/advisory/evaluate.py` | `knowledge/libraries/advisories.yml`의 항목을 프로필의 좌표와 버전에 맞춘다. |
| 9 | `Orchestrator._root_pom_present` | `sbmig/loop/orchestrator.py` | 루트 pom.xml이 없고 MSA도 아니면 중단한다. |
| 9.1 | `no_root_pom_reason` | `sbmig/analyze/aggregator.py` | 왜 루트 pom을 만들지 못했는지 사유 문장을 만든다. |

읽는 것 / 쓰는 것: `profile.json`, `logs/bundled-jars.json`. 저널 `analyze`, `adf_project` / `adf_traces`, `hollow_reactor` /
`sources_outside_reactor`, `bundled_jars`, `framework_check` / `framework_project`, `advisories`, `no_root_pom`.
`report.case_type`, `report.project_name`(루트 pom의 artifactId)이 여기서 정해진다.

멈추거나 실패하는 경우:
- `adf-project` + `intake.adf_policy: stop`: "ADF 프로젝트라 변환이 불가능합니다", exit 3, Maven과 LLM 호출 없음.
- `profile.build_tool`이 maven이 아님, pom.xml이 하나도 없음: exit 3.
- `no-root-pom`: 루트 pom이 없고 MSA가 아님, exit 3.
- 프레임워크 버전이 하한보다 낮으면 여기서 거절된다(03 문서).
- `hollow-reactor`는 멈추지 않는다. 끝까지 돌지만 exit 2이고 인수인계 첫 줄이 된다.

## 3. 계획: `step_plan`

언제 도는지: 분석 뒤 매 실행. 규칙 기반이고 LLM은 `plan.advisor: llm`일 때만 부른다(기본 `none`).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_plan` | `sbmig/loop/orchestrator.py` | 계획을 세우고 수정 루프 객체를 만든 뒤 phase 묶음 목록을 돌려준다. |
| 2 | `Orchestrator._plan_with_advisories` | `sbmig/loop/orchestrator.py` | 계획기에 권고를 넘긴다. 저널 `advisories_planned`. |
| 2.1 | `build_plan` | `sbmig/plan/planner.py` | 유형별 단계를 만든다. 권고 하나는 계획 노트 한 줄이 되고 레시피를 더하지 않는다. |
| 2.2 | `_target_boot` | `sbmig/plan/planner.py` | 목표 Spring Boot 버전을 정하고 그 근거를 노트로 남긴다. |
| 2.3 | `target_boot` | `sbmig/build/target_boot.py` | 부모 체인이 관리하는 Boot 버전이 이 실행의 목표다. 실행당 한 번만 계산한다. Cloud 트레인도 이 줄을 따른다. |
| 2.4 | `_single_steps` | `sbmig/plan/planner.py` | 단일 프로젝트의 단계는 `transform.rewrite`, `restructure.apply` 또는 `restructure.boot_pom`, `restructure.review`, `verify.build` 순서다. 소스가 없으면 `restructure.pom_only`. |
| 2.5 | `_msa_steps` | `sbmig/plan/planner.py` | MSA 단계: 공유 라이브러리 루트 먼저, 서비스별 변환, `restructure.msa_pom`, 검토, 루트 또는 서비스별 검증 빌드. |
| 2.6 | `_transform_step` | `sbmig/plan/planner.py` | 레시피를 OpenRewrite 한 번에 모두 돌리는 단계를 만든다. 레시피가 없으면 단계를 빼고 노트만 남긴다. |
| 2.7 | `_case_buckets` | `sbmig/plan/planner.py` | 유형별 레시피 세트를 고른다. jdk21은 늘, jakarta는 유형에 따라, Spring Framework 7은 `spring_legacy`에, Boot 4는 `spring_boot`에 넣는다. Security, Batch, Hibernate 세트는 라이브러리가 보일 때만. |
| 2.8 | `_version_gate` | `sbmig/plan/planner.py` | 지원 종료 라이브러리용 세트의 버전 자리표시자를 정한다. 정하지 못한 세트 그룹은 통째로 빼고 노트를 남긴다. |
| 2.9 | `resolve` | `sbmig/rewrite/recipe_versions.py` | 그 자리표시자 값을 저장소와 목표 Boot BOM에서 찾는다. 결과는 단계의 `params.recipe_versions`로 간다. |
| 2.10 | `_review_step` | `sbmig/plan/planner.py` | `review.enabled`면 `restructure.review` 단계를 넣는다. |
| 3 | `Orchestrator._advise_plan` | `sbmig/loop/orchestrator.py` | `plan.advisor: llm`일 때만 싼 모델에게 레시피 추가를 묻는다. 실패하면 원래 계획을 쓴다. |
| 3.1 | `advise_plan` | `sbmig/plan/planner.py` | `_advisor_prompt`로 프롬프트를 만들고 `llm_client()`가 준 클라이언트로 보낸다. 추가만 할 수 있다. |
| 4 | `repository_notes` | `sbmig/build/mvn.py` | pom에 선언된 저장소를 알린다. settings 미러가 덮지 않는 저장소는 후속 조치가 된다. |
| 5 | `Workspace.save_model` | `sbmig/core/workspace.py` | `plan.json`을 쓴다. |
| 6 | `Orchestrator._target_boot_lines` | `sbmig/loop/orchestrator.py` | 목표 Boot가 설정과 다르거나 레시피와 메이저가 다르면 경고와 저널 `target_boot`, 필요하면 인수인계 한 줄을 남긴다. |
| 7 | `Orchestrator._start_error_list` | `sbmig/loop/orchestrator.py` | 실행의 오류 목록을 연다. 이후 빌드 오류, pom 수정, 검토 결과, 수정 시도가 모두 여기 쌓인다. |
| 7.1 | `RunErrors.create` | `sbmig/loop/entries.py` | `ErrorList`(`sbmig/errors/entries.py`)를 감싼 객체를 만든다. 오류 목록이 실패해도 실행은 멈추지 않는다. |
| 8 | `BuildFixLoop.__init__` | `sbmig/loop/fixloop.py` | 수정 루프 객체를 만든다. 빌드 실행기, triage, fixer, KB, 스크립트 실행기, 차단 목록을 받는다. |
| 9 | `Orchestrator._packaging_observe` | `sbmig/loop/orchestrator.py` | 변환 전 산출물을 기록한다. 트리를 바꾸는 첫 단계 전이다. 4절에서 따로 설명한다. |
| 10 | `Orchestrator._normalize_layout` | `sbmig/loop/orchestrator.py` | 모듈 밖 폴더에서 산출물을 만드는 배치면 표준 폴더로 옮겨 보고, 산출물이 같으면 분석과 계획을 한 번 더 한다(`_after_normalize`). 보통 프로젝트의 전체 범위 실행과 프레임워크 실행(처리 방법 `upgrade`, `reduced`. `normalize.framework`가 켜져 있을 때)에서 돈다(`normalize.mode: auto`, 4절의 변환 전 목록이 있을 때). 처리 방법이 `convert`인 실행은 하지 않는다. [03 문서 7절](03-migration-framework.md#7-정규화-모듈-밖-폴더에서-빌드하는-모듈). |

계획의 단계 id (MSA가 아닐 때):

| 단계 id | phase | 들어가는 조건 |
|---|---|---|
| `transform.rewrite` | transform | Java 소스가 있고 레시피가 하나라도 있을 때 |
| `transform.compile` | transform | `plan.compile_after_rewrite: true`일 때만(기본 false) |
| `restructure.apply` | restructure | Boot가 아닌 유형, 또는 모듈 하나인 Boot 앱을 나눌 때(`layout.boot_single_module: split`). 모드 `layout` |
| `restructure.boot_pom` | restructure | `spring_boot` + `layout.boot_as_is: in-place`. 모드 `boot_pom` |
| `restructure.pom_only` | restructure | Java 소스가 없는 pom 전용 프로젝트. 모드 `msa_pom` |
| `restructure.review` | restructure | `review.enabled`(기본 true) |
| `verify.build` | verify | 늘. 계획에 없어도 `loop.always_final_verify`가 덧붙인다 |

읽는 것 / 쓰는 것: `plan.json`, 저널 `plan`(단계 id, 노트, 범위), `plan_advice`, `target_boot`.
`followup:`으로 시작하는 노트는 `report.manual_followups`로 옮겨진다.

멈추거나 실패하는 경우: `stop_after`가 plan이면 플래그 `stopped-after-plan`으로 여기서 끝난다.
계획 자체가 실패하는 경로는 없다. 레시피 버전을 못 찾은 세트는 빠지고 노트 `recipe set <세트> left out: …`가 남는다.

## 4. 변환 전 산출물 기록: `_packaging_observe`

언제 도는지: `step_plan` 안, 첫 단계 묶음 전. `flow: full`, 실제 Maven, `stop_after`가 없고 dry-run이 아닐 때다.
`packaging_check.mode`가 `off`면 건너뛴다. `auto`면 근거(분석 플래그 `hollow-reactor` / `sources-outside-reactor` 또는 pom의 웹 리소스
설정)가 있을 때만 한다. Ant에서 합성한 pom이나 `convert` 실행은 건너뛴다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._packaging_observe` | `sbmig/loop/orchestrator.py` | 건너뛸 이유를 정하고, 시간 한도가 1분 미만이면 `unknown`으로 둔다. |
| 1.1 | `layout_evidence` | `sbmig/analyze/packaged.py` | `auto` 방식에서 비교를 하게 만드는 근거를 pom과 플래그에서 찾는다. |
| 1.2 | `Orchestrator._packaging_time_limit` | `sbmig/loop/orchestrator.py` | `packaging_check.timeout_minutes`와 실행 시간 예산의 `budget_share` 중 작은 값을 쓴다. |
| 2 | `Orchestrator._packaging_observe_run` | `sbmig/loop/orchestrator.py` | 프로젝트를 `<실행 폴더>/packaging-asis/tree`로 복사해 빌드하고 산출물 목록을 만든다. 복사본은 끝에 지운다. |
| 2.1 | `Orchestrator._asis_jdk_choice` | `sbmig/loop/orchestrator.py` | 프로젝트의 Java 수준이 `build.asis_java_home` JDK 이하면 그 JDK로 먼저 빌드한다. |
| 2.2 | `Orchestrator._asis_jdk_build` | `sbmig/loop/orchestrator.py` | 그 JDK로 `package`를 한 번 돌린다. 컴파일했는지는 목록을 만든 뒤 클래스 파일로 판단한다. |
| 2.3 | `Orchestrator._asis_package` | `sbmig/loop/orchestrator.py` | 복사본에서 Maven `package`를 테스트 없이 한 번 돌린다. 실행의 빌드로 세지 않는다. |
| 2.4 | `Orchestrator._packaging_ladder` | `sbmig/loop/orchestrator.py` | 이관 JDK로 빌드하고, 실패한 플러그인을 고정 버전 해제(unpinned) 또는 건너뛰기(skipped)로 바꿔 다시 돈다. 이 빌드도 컴파일하지 못했고 설정한 JDK의 빌드가 산출물을 만들었으면 그 JDK의 목록을 쓴다. |
| 2.4.1 | `outdated_deleted_in` | `sbmig/loop/normalize_step.py` | 같은 복사본에서 두 번째 이후로 돈 빌드의 로그에서 war 플러그인이 지운 파일 줄을 찾는다. 있으면 목록에 `outdated_deleted`로 남긴다. |
| 2.5 | `lifecycle_failure` | `sbmig/rewrite/ladder.py` | 실패한 플러그인과 모듈을 Maven의 `Failed to execute goal … on project …` 줄에서만 읽는다. |
| 2.6 | `unpin_plugin` | `sbmig/analyze/packaged.py` | 실패한 버전으로 고정한 pom 항목을 복사본에서만 지운다. 원본 트리는 건드리지 않는다. |
| 2.7 | `Orchestrator._asis_listing` | `sbmig/loop/orchestrator.py` | 복사본의 `target/` 산출물을 읽어 목록을 만든다. |
| 2.8 | `list_asis` | `sbmig/analyze/packaged.py` | jar / war 항목과 원본 파일의 대응을 만든다. `logs/asis-artifacts.json`으로 쓰인다. |
| 2.9 | `Orchestrator._compile_verdict` | `sbmig/loop/orchestrator.py` | 목록을 만든 빌드가 실제로 소스를 컴파일했는지 정한다. 못 했으면 클래스는 비교하지 않는다. |

읽는 것 / 쓰는 것: `logs/asis-artifacts.json`, 저널 `packaging_check`(`side: asis`), 상태 `_packaging`, `_packaging_asis`.
비교는 빌드가 통과한 뒤 9.3절에서 한다.

멈추거나 실패하는 경우: 멈추지 않는다. 빌드나 읽기가 실패하면 비교 결과가 `unknown`이 되고 실행은 그대로 간다.
이 구간에서 SIGTERM을 받으면 복사본을 지우고 같은 신호를 다시 보내 평소처럼 끝난다.

## 5. 변환: `step_phase(transform)`의 `transform.rewrite`

언제 도는지: 계획에 `transform.rewrite`(또는 `@서비스`)가 있을 때. 시간 예산을 다 썼으면 건너뛰고 플래그 `time-budget-exhausted`.
레시피는 계획이 정한 것만 돈다. 변환 뒤에는 빌드하지 않는다. 레시피는 as-is classpath에서 돌아야 타입 정보를 쓴다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.step_phase` | `sbmig/loop/orchestrator.py` | 묶음 하나를 돌리고 `PhaseResult`를 `report.phases`에 넣는다. 저널 `phase_start` / `phase_end`. |
| 1.1 | `Orchestrator._run_phase` | `sbmig/loop/orchestrator.py` | 묶음 안 단계를 차례로 돌린다. 앞 단계가 묶음을 중단시키면 나머지를 건너뛴다. |
| 1.2 | `Orchestrator._run_step` | `sbmig/loop/orchestrator.py` | 단계 종류에 맞는 메서드를 고른다. 레시피 id가 없거나 재구성이 실패하면 묶음을 중단한다. |
| 2 | `Orchestrator._step_rewrite` | `sbmig/loop/orchestrator.py` | 레시피를 한 번에 돌리고 `rewrite: <단계 id>`로 커밋한다. 실패해도 기록하고 계속한다. |
| 2.1 | `Orchestrator._correct_pom_encodings` | `sbmig/loop/orchestrator.py` | XML 선언과 실제 바이트가 다른 pom을 먼저 맞춘다. 하나라도 틀리면 OpenRewrite 전체가 실패하기 때문이다. |
| 2.2 | `correct_pom_encodings` | `sbmig/restructure/pom_charset.py` | 맞춘 pom을 돌려준다. 커밋 `transform: pom encodings corrected`, 플래그 `pom-encoding-corrected`. |
| 2.3 | `Orchestrator._run_rewrite_once` | `sbmig/loop/orchestrator.py` | 대상 모듈과 reactor 인자를 만들어 실행기를 부른다. |
| 2.4 | `build_target_args` | `sbmig/loop/fixloop.py` | MSA 서비스면 aggregator 루트에서 `-pl <모듈> -am`으로 돌게 인자를 만든다. |
| 3 | `OpenRewriteRunner.run` | `sbmig/rewrite/runner.py` | 재시도를 포함해 변환을 한 번 한다. HTTP 차단이면 재시도하지 않는다. |
| 3.1 | `OpenRewriteRunner._run_once` | `sbmig/rewrite/runner.py` | rewrite.yml 생성, 레시피 아티팩트 버전 결정, Maven 실행을 한다. exit 0, `BUILD SUCCESS`, 레시피 검증 문제 없음이어야 성공이다. |
| 3.2 | `compose_rewrite_yaml` | `sbmig/rewrite/compose.py` | 카탈로그의 레시피 문서를 합쳐 이번 실행의 rewrite.yml을 만든다. |
| 3.3 | `resolve_recipe_artifact_versions` | `sbmig/rewrite/versions.py` | 레시피 아티팩트 버전을 `openrewrite.recipe_bom_version`의 BOM에서 읽는다. 개별 지정이 우선이고, 정하지 못하면 실패 결과를 돌려준다. |
| 3.4 | `with_project_mvn` | `sbmig/build/mvn.py` | 프로젝트 `.mvn/maven.config`의 `-D`, `-P`만 명령줄로 옮긴다. `.mvn` 자체는 읽지 않는다. |
| 3.5 | `openrewrite_settings` | `sbmig/rewrite/settings_translate.py` | OpenRewrite가 Maven과 같은 미러를 고르도록 settings 복사본을 이 호출 동안만 만든다. |
| 3.6 | `run_logged_with_stubs` | `sbmig/build/pomless.py` | Maven을 돌리고, pom 없는 라이브러리 때문에 실패하면 최소 pom을 두고 다시 돌린다. |
| 3.7 | `OpenRewriteRunner._oom_retry` | `sbmig/rewrite/runner.py` | 힙 부족이면 `openrewrite.oom_retry_jvm_args`로 한 번 더 돈다. 전송 실패면 `_download_retry`가 기다렸다 다시 돈다. |
| 3.8 | `OpenRewriteRunner._force_update_retry` | `sbmig/rewrite/runner.py` | 캐시된 해결 실패면 `-U`를 붙여 한 번 더 돈다. |
| 3.9 | `OpenRewriteRunner._ladder` | `sbmig/rewrite/runner.py` | fork된 생명주기의 플러그인에서 실패하면 사다리로 간다: 컴파일 오류 허용(`tolerant`), 그 플러그인 건너뛰기(`skipped`, 최대 `openrewrite.skip_retries`). |
| 3.10 | `skip_defines` | `sbmig/rewrite/ladder.py` | 실패한 플러그인의 건너뛰기 속성을 표와 `openrewrite.skip_properties`에서 찾는다. 이 속성은 레시피 실행에만 붙는다. |
| 3.11 | `OpenRewriteRunner._nofork_rung` | `sbmig/rewrite/runner.py` | 마지막 방식이다. 먼저 runNoFork로 그대로 돈다. 그것이 reactor 모듈을 해결하지 못해 실패했고 Maven이 3.9 이상이면, `_nofork_stubs`가 로컬 저장소에 없는 그 모듈만 실행 폴더의 임시 저장소에 두고 한 번 더 돈다. `openrewrite.ladder: false`면 fork된 compile 실패에만 runNoFork를 한 번 돈다. |
| 4 | `Orchestrator._unresolved_versions` | `sbmig/loop/orchestrator.py` | 레시피가 `4.0.x`, `latest.release` 같은 버전 문자열을 남겼으면, `openrewrite.download_retry`가 0보다 크고 실행 전 트리가 깨끗할 때 되돌리고 `openrewrite.download_retry_wait_s`(30초)만큼 기다렸다 한 번 더 돈다. 그래도 남으면 플래그 `rewrite-unresolved-versions`와 인수인계 줄을 남긴다. |
| 5 | `Orchestrator._align_asis_parent_and_retry` | `sbmig/loop/orchestrator.py` | 사내 부모의 as-is 버전이 저장소에 없어 실패했으면 설정 버전으로 맞추고 LLM 없이 한 번 더 돈다. |
| 6 | `Workspace.commit` | `sbmig/core/workspace.py` | 바뀐 것이 있으면 `rewrite: <단계 id>`로 커밋한다. |
| 7 | `Orchestrator._report_parse_problems` | `sbmig/loop/orchestrator.py` | OpenRewrite가 읽지 못한 파일을 메모와 오류 목록에 남긴다. |
| 8 | `BuildFixLoop.http_blocked_abort` | `sbmig/loop/fixloop.py` | HTTP 차단 미러에 실제로 막혔으면 실행을 중단한다(`aborted:http-blocked`). |
| 9 | `Orchestrator._note_rewrite_failed` | `sbmig/loop/orchestrator.py` | 그 밖의 실패는 플래그 `rewrite-failed`와 저널 `rewrite_failed`만 남기고 계속한다. 실제 문제는 빌드가 보여 준다. |

`transform.compile`이 계획에 있으면(`plan.compile_after_rewrite: true`) `Orchestrator._step_compile`이 `mvn clean compile`을 한 번 돌리고
오류를 오류 목록에 `seen=compile`로 넣기만 한다. 고치지 않는다.

읽는 것 / 쓰는 것: 설정 `openrewrite.*`, `knowledge/recipes/catalog.yml`(레시피 id의 유일한 출처). 로그 `logs/NNN-rewrite-<단계>.log`.
저널 `pom_encodings`, `rewrite`(`rung`, `tolerated`, `tried`), `rewrite_unresolved_versions`, `rewrite_failed`. 커밋 `rewrite: …`.
상태 `_recipes_applied`, `_rewrite_failures`.

멈추거나 실패하는 경우:
- 레시피 id를 카탈로그에서 못 찾음: 설정 오류다. 묶음이 중단되지만 최종 빌드는 돈다.
- HTTP 차단: `aborted:http-blocked`, exit 3, 수정 루프와 LLM 없음.
- 사내 부모를 받지 못해 레시피가 실패함: 설정한 부모 버전이 저장소에 없거나(메시지에서 버전을 읽지 못해도 사내 부모 g:a가
  보이면 같다), as-is 부모 버전이 없는데 `openrewrite.unresolvable_asis_parent`가 `abort`이거나, 사내 부모 체인이 선언한
  build extension(그 g:a:v 그대로)을 받지 못하면 `_check_parent_in_rewrite`가 수정 루프와 같은 방식으로 중단한다
  (`aborted:parent-not-found`, exit 3). as-is 부모 버전만 없고 정책이 `align`(기본)이면 5번 행처럼 맞추고 계속한다.
  정책이 `continue`면 레시피를 건너뛴 사실만 남긴다.
- 그 밖의 레시피 실패: `rewrite-failed`가 붙고 인수인계 줄이 앞쪽에 들어간다. 실행은 계속한다.

## 6. 재구성: `step_phase(restructure)`의 `restructure.*`

언제 도는지: 계획에 재구성 단계가 있을 때. dry-run이면 적용하지 않는다.
회사 레이아웃 규칙은 CLAUDE.md의 "Company layout"과 `docs/notes/restructure.md`에 있다.
모드: `layout`(나누기), `boot_pom`(Boot as-is, pom만), `msa_pom`(MSA와 pom 전용, pom만), `optional_bump`.

번호 읽는 법: `2.1`은 2번 호출 안에서 부르는 함수다. 표는 세 단계(`1.1.1`)까지만 내려간다. 더 깊은 호출은 세 번째 단계에 호출 순서대로 두고, 하는 일 칸 맨 앞에 그것을 부르는 함수를 적었다(예: "`_layout` 안에서:").

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_restructure` | `sbmig/loop/orchestrator.py` | 재구성을 부르고 바뀐 것이 있으면 `restructure: <단계 id>`로 커밋한다. 실패하면 `_reset_restructure`가 단계 전 커밋으로 되돌린다(저널 `restructure_reset`). 모드가 `jsp_jakarta`나 `framework_upgrade`면 재구성 대신 [03 문서](03-migration-framework.md) 8.2절, 8.3절의 함수로 넘긴다. |
| 1.1 | `Orchestrator._call_restructurer` | `sbmig/loop/orchestrator.py` | `params`에 `asis_effective`(접수 캡처)와 `effective_pom`(재구성 뒤 캡처) 함수를 넣어 넘긴다. |
| 1.1.1 | `Restructurer.apply` | `sbmig/restructure/restructurer.py` | 모드에 맞는 본체를 돌린다. 예외는 던지지 않고 `ok=False`를 돌려준다. 실패하면 `_undo_failed`가 시작 커밋으로 되돌린다. |
| 1.1.2 | `Restructurer._layout` | `sbmig/restructure/restructurer.py` | `apply` 안에서: `layout` 모드. 이미 재구성된 트리면 부모 버전과 pom 정리만 한다. 아니면 모듈 수와 `layout.multi_module_policy`에 따라 `_single`, `_merge`, `_wrap`으로 간다. |
| 1.1.3 | `Restructurer._single` | `sbmig/restructure/restructurer.py` | `_layout` 안에서: 모듈 하나. 소스를 `{name}-back`으로 옮기고 front, comp pom, boot 모듈 순으로 만든 뒤 루트를 aggregator로 바꾼다. |
| 1.1.4 | `Restructurer._merge` | `sbmig/restructure/restructurer.py` | `_layout` 안에서: 여러 모듈, `layout.multi_module_policy: merge`(기본). 모든 모듈과 루트 `src/`를 back 모듈 하나로 합친다. 겹치는 파일은 `layout.merge_collision`. |
| 1.1.5 | `Restructurer._wrap` | `sbmig/restructure/restructurer.py` | `_layout` 안에서: `layout.multi_module_policy: wrap`. as-is 모듈은 그대로 두고 그 jar 모듈에 의존하는 boot 모듈을 하나 더한다. `layout.module_dir`가 있으면 모듈을 그 아래로 옮긴다. |
| 1.1.6 | `Restructurer._populate_front` | `sbmig/restructure/restructurer.py` | `_single`, `_merge` 안에서: 웹 리소스가 있으면 `{name}-front`를 만든다. JSP는 `META-INF/resources/WEB-INF/jsp`, 정적 파일은 `static`. JSP가 있으면 boot 모듈은 실행형 WAR. |
| 1.1.7 | `Restructurer._write_comp_pom` | `sbmig/restructure/restructurer.py` | `_single`, `_merge` 안에서: back 모듈 pom을 만든다. 부모는 `artifacts.comp_parent`, as-is 의존성과 build 설정을 옮긴다. |
| 1.1.8 | `Restructurer._populate_boot` | `sbmig/restructure/restructurer.py` | `_single`, `_merge`, `_wrap` 안에서: `@SpringBootApplication` 클래스, boot 리소스, Boot 테스트를 boot 모듈로 옮긴다. |
| 1.1.9 | `Restructurer._write_boot` | `sbmig/restructure/restructurer.py` | `_single`, `_merge`, `_wrap` 안에서: boot 모듈 pom(부모 `artifacts.boot_parent`)을 쓴다. 옮긴 @SpringBootApplication이 없을 때만 Application 클래스를 만들고, web.xml 등록을 만든다. |
| 1.1.10 | `Restructurer._generate_application` | `sbmig/restructure/restructurer.py` | `_write_boot` 안에서: `templates/Application.java.j2`로 Application을 만든다. `layout.import_xml_bean_configs`가 켜져 있을 때 web.xml이 가리키는 시작 XML만 `legacy-config/`에 복사해 `@ImportResource`로 가져온다. |
| 1.1.11 | `Restructurer._web_xml_registrations` | `sbmig/restructure/restructurer.py` | `_write_boot` 안에서: `layout.web_xml_registrations: generate`면 web.xml의 servlet, filter, listener, error page를 `WebXmlRegistrations`로 옮긴다. 계획은 `plan_registrations`가 세운다. 플래그 `web-xml-registered`, 저널 `web_xml_registrations`. |
| 1.1.12 | `Restructurer._write_keep_open` | `sbmig/restructure/restructurer.py` | `_web_xml_registrations` 안에서: Tomcat 안전장치 1. forward 뒤 응답을 열어 두는 설정 클래스와 WAR용 `context.xml`을 만든다. 본문은 `sbmig/restructure/tomcat_safeguards.py`가 만든다. web.xml 필터를 하나 이상 등록하고, 내장 서버가 Tomcat이며, 이번 실행의 Boot 메이저가 4일 때만 만든다(`_keep_response_open`). |
| 1.1.13 | `Restructurer._write_jsp_mapping` | `sbmig/restructure/restructurer.py` | `_web_xml_registrations` 안에서: Tomcat 안전장치 2. 프로젝트 서블릿이 `*.jsp`를 받는 경우 내장 Tomcat의 JSP 서블릿을 바꿀 수 있게 한다. Boot 4와 내장 Tomcat이 아니면 만들지 않고 인수인계 줄만 남긴다. 저널 `jsp_pattern_servlet`. |
| 1.1.14 | `Restructurer._rewrite_root` | `sbmig/restructure/restructurer.py` | `_single`, `_merge`, `_wrap` 안에서: 루트를 aggregator(부모 `artifacts.parent`, packaging pom, 회사 모듈 목록)로 바꾸고 필수 아티팩트를 넣는다(`_add_mandatory`, `artifacts.mandatory_target: root`). |
| 1.1.15 | `Restructurer._boot_pom` | `sbmig/restructure/restructurer.py` | `apply` 안에서: `boot_pom` 모드. 디렉토리는 두고 루트, `*-boot` 모듈, 나머지 모듈의 부모만 바꾼다. 루트 pom이 곧 앱(모듈 없음, 소스 있음)이면 `layout.boot_single_module`이 split(기본)일 때 `apply`가 이 모드 대신 `_layout`으로 나누고, wrap일 때만 `{name}-boot`로 감싼다. |
| 1.1.16 | `Restructurer._msa` | `sbmig/restructure/restructurer.py` | `apply` 안에서: `msa_pom` 모드. 서비스 루트마다 부모와 필수 아티팩트를 맞춘다. 공유 라이브러리 루트에는 필수 아티팩트를 넣지 않는다. |
| 1.1.17 | `Restructurer._align_role_parents` | `sbmig/restructure/restructurer.py` | `_layout`, `_msa` 안에서: boot / comp 역할 부모를 설정된 GAV와 `<relativePath/>`로 맞춘다. |
| 1.1.18 | `Restructurer._all_poms_pass` | `sbmig/restructure/restructurer.py` | 세 모드 본체(`_layout`, `_boot_pom`, `_msa`) 안에서: 모든 pom에 `remove_when_present`, javax JSTL 교체(`_drop_javax_jstl`), 조건부 선택 아티팩트 추가, 선택 아티팩트 버전 맞춤(`_bump_optionals`)을 한다. 아래 1.1.19부터 1.1.26까지도 세 모드 본체가 이 순서로 부른다. |
| 1.1.19 | `Restructurer._non_filtered_extensions` | `sbmig/restructure/restructurer.py` | 모드 본체 안에서: 필터링되는 리소스 아래 바이너리 확장자를 `<nonFilteredFileExtensions>`에 넣는다. 저널 `non_filtered_extensions`. |
| 1.1.20 | `Restructurer._pin_asis_versions` | `sbmig/restructure/restructurer.py` | 모드 본체 안에서: 새 부모로 바꾸며 버전이 빠진 의존성에 as-is 빌드의 버전을 적는다. 모르면 저장소의 최신 릴리스. |
| 1.1.21 | `Restructurer._drop_managed_versions` | `sbmig/restructure/restructurer.py` | 모드 본체 안에서: 새 부모 체인이 관리하는 버전 표기를 지운다(`layout.drop_managed_versions`, gte / any / off). |
| 1.1.22 | `Restructurer._processor_path_versions` | `sbmig/restructure/restructurer.py` | 모드 본체 안에서: maven-compiler-plugin의 annotation processor path 가운데 버전이 없는 것에 버전을 넣는다. 관리되는 g:a는 그대로 둔다. |
| 1.1.23 | `Restructurer._cloud_trains` | `sbmig/restructure/restructurer.py` | 모드 본체 안에서: Spring Cloud 트레인을 이 실행의 Boot 줄에 맞춘다. 체인이 트레인을 정하면 프로젝트 속성을 지운다. |
| 1.1.24 | `Restructurer._drop_bom_property_overrides` | `sbmig/restructure/restructurer.py` | 모드 본체 안에서: 체인과 Boot BOM이 정의한 버전 속성과 같은 이름의 프로젝트 속성을 지운다. 옛 값이 부모 값을 이기지 않게 한다. 어느 pom이 `${이름}`을 아직 참조하면 지우지 않고 노트를 남긴다. `layout.drop_bom_property_overrides`로 끈다. |
| 1.1.25 | `Restructurer._drop_orphan_version_properties` | `sbmig/restructure/restructurer.py` | 모드 본체 안에서: 어느 pom도 참조하지 않는 버전 모양 속성을 이름과 상관없이 지운다. 부모 체인 정보를 읽었을 때만 돈다. |
| 1.1.26 | `Restructurer._wire_bundled_jars` | `sbmig/restructure/restructurer.py` | 모드 본체 안에서: `layout.wire_bundled_jars`면 동봉 jar를 첫 빌드 전에 연결한다. 판단은 `plan_bundled_jars`, pom 수정은 `apply_bundled_jars`(`sbmig/restructure/bundled_jars.py`). |
| 1.1.27 | `LegacyContextMixin._lc_after_mode` | `sbmig/restructure/legacy_apply.py` | `apply` 안에서: 모드 뒤 마무리. as-is `provided` scope 복원, 소스 인코딩 기록(`write_source_encodings`), 저널 `legacy_context`. |
| 1.1.28 | `Restructurer._jsp_jakarta` | `sbmig/restructure/restructurer.py` | `apply` 안에서: 파일이 최종 자리에 간 뒤 JSP와 태그 파일의 javax 이름을 jakarta로 바꾼다(`rename_jsp_files`). OpenRewrite는 JSP를 읽지 못한다. |
| 1.1.29 | `Restructurer._account_files` | `sbmig/restructure/restructurer.py` | `apply` 안에서: 사라진 파일마다 사유를 따진다. 사유 없이 사라진 파일은 `_put_back`이 시작 커밋에서 되살린다. 저널 `restructure_files`. |
| 1.2 | `Orchestrator._reset_restructure` | `sbmig/loop/orchestrator.py` | 재구성이 실패했으면 단계가 남긴 커밋과 변경을 버리고 단계 전 커밋으로 되돌린다. 저널 `restructure_reset`. |
| 1.3 | `Orchestrator._follow_moves` | `sbmig/loop/orchestrator.py` | 옮긴 파일 경로를 차단 목록에 알린다. 이후 같은 오류를 같은 케이스로 본다. 저널 `restructure_moves`. |
| 1.4 | `Orchestrator._pom_verify_entries` | `sbmig/loop/orchestrator.py` | 재구성이 고친 pom마다 `pom-verify` 항목을 오류 목록에 만든다. 다음 빌드가 확인한다. |
| 1.5 | `Orchestrator._journal_restructure_jars` | `sbmig/loop/orchestrator.py` | 동봉 jar 연결 결과를 저널 `bundled_jar_wired` / `bundled_jars_skipped`와 보고서 표 메모로 남긴다. |
| 1.6 | `Orchestrator._restructure_failed` | `sbmig/loop/orchestrator.py` | 실패한 재구성을 기록한다(저널 `restructure_failed`). 트리는 as-is 배치로 남고 최종 빌드는 그대로 돈다. `optional_bump`의 실패는 후속 조치 한 줄만 남긴다. |

읽는 것 / 쓰는 것:
- 설정 `layout.*`, `artifacts.parent` / `boot_parent` / `comp_parent` / `mandatory` / `optional` / `remove_when_present`, `knowledge/libraries/*`.
- 커밋은 단계 안에서 여러 개다: `restructure: move as-is sources to comp-jar`, `restructure: comp-jar / boot-jar layout`,
  `restructure: optional artifact versions / cleanup`, `restructure: optional artifact versions / cleanup (already restructured)`,
  `restructure: boot_pom parents / mandatory / optional (directories kept)`, `restructure: msa pom-only parent/mandatory/optional`,
  `restructure: legacy context (as-is provided scopes / source encodings)`, `restructure: JSP javax -> jakarta`, `restructure: files put back`.
  끝에 `restructure: <단계 id>`가 붙는다.
- 저널 `restructure`, `restructure_files`, `restructure_moves`, `restructure_reset`, `restructure_failed`, `legacy_context`, `placeholders`,
  `jstl_superseded`, `bundled_jar_wired`, `bundled_jars_skipped`, `web_xml_registrations`, `jsp_pattern_servlet`, `non_filtered_extensions`.
- 플래그 `web-xml-registered`.
- 외부 설정 자리표시자는 boot 모듈의 `application.properties`에 `__SET_ME__` 값으로 쓰인다.
- 결과 `RestructureResult`는 `_restructure_results`로 모여 검토와 수정 루프 프롬프트가 읽는다.

멈추거나 실패하는 경우: 재구성 실패(`RestructureError`, `PomEditError`, `OSError`, 프로젝트 밖으로 나가는 모듈)는 플래그 `restructure-failed`다.
트리는 단계 전 커밋으로 돌아가고, 같은 묶음의 나머지 단계(구조 검토 포함)는 건너뛰며, 최종 빌드는 돈다. 빌드가 통과해도 성공이 아니다(exit 2).
선택 아티팩트 버전 올리기(`optional_bump`)의 실패만은 예외다. 플래그 없이 인수인계 한 줄만 남기고 묶음을 계속한다.

## 7. 구조 검토: `restructure.review`

언제 도는지: 계획에 있을 때(`review.enabled`). 같은 묶음의 재구성이 실패했으면 돌지 않는다. dry-run이면 `skipped`.
LLM 예산이 없거나 클라이언트를 만들 수 없으면 `skipped` 또는 `failed`.
critical만 고친다(`review.fix_critical`). warning은 보고서와 오류 목록의 메모가 된다. 이 단계는 실행을 멈추지 않는다.

번호 읽는 법은 6절과 같다. `1.3.x` 행은 `StructureReviewer.review` 안에서 이 순서로 불리고, 더 깊은 호출은 하는 일 칸 맨 앞에 부르는 함수를 적었다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_review` | `sbmig/loop/orchestrator.py` | 검토기를 만들어 부르고, 결과를 커밋하고 기록한다. 늘 True를 돌려준다. |
| 1.1 | `Orchestrator._mark_change_base` | `sbmig/loop/orchestrator.py` | 자동 변환이 끝난 지금의 커밋을 보고서 "코드 수정 내역"의 시작점으로 기억한다. 저널 `code_changes_base`. |
| 1.2 | `Orchestrator._make_reviewer` | `sbmig/loop/orchestrator.py` | 예산이 걸린 LLM(`_BudgetedLLM`)으로 `StructureReviewer`를 만든다. |
| 1.3 | `StructureReviewer.review` | `sbmig/review/reviewer.py` | 검토를 한 번 하고 늘 `StructureReview`를 돌려준다. 내부 오류면 적용한 수정을 되돌린다. |
| 1.3.1 | `StructureReviewer._review` | `sbmig/review/reviewer.py` | 검토 본체다. 입력 수집, 질문, 답 반영, critical 수정, 재시도 순서로 아래를 부른다. |
| 1.3.2 | `collect_review_input` | `sbmig/review/inputs.py` | `_review` 안에서: pom 원문, 모듈 구조, 회사 규칙 줄, 버전 사실, 모듈별 소스 인코딩, 필터링되는 바이너리를 모은다. |
| 1.3.3 | `system_prompt` | `sbmig/review/reviewer.py` | `_review` 안에서: `sbmig/review/prompts/review_v1.md`로 system 메시지를 만든다. user 메시지는 `ReviewInput.render`. |
| 1.3.4 | `StructureReviewer._ask` | `sbmig/review/reviewer.py` | `_review` 안에서: LLM에 묻는다. 검토 JSON이 없거나 critical의 edits를 못 읽으면 한 번 더 묻는다. |
| 1.3.5 | `StructureReviewer._call` | `sbmig/review/reviewer.py` | `_ask` 안에서: `llm.complete`를 role `structure_review`로 한 번 부른다. 실패는 `llm-error: …` 문자열로 돌려준다. |
| 1.3.6 | `parse_review_answer` | `sbmig/review/parse.py` | `_ask` 안에서: 답에서 이슈 목록, 분석, edits, 스크립트를 읽는다. |
| 1.3.7 | `StructureReviewer._take` | `sbmig/review/reviewer.py` | `_review` 안에서: 자료에 없는 버전이나 속성을 말한 이슈는 표시만 한다(`mark_unsupported`). LLM이 놓친 인코딩 불일치는 sbmig가 critical로 더한다. |
| 1.3.8 | `StructureReviewer._fix` | `sbmig/review/reviewer.py` | `_review` 안에서: 고칠 critical(자료에 없는 것을 말한 이슈는 빼고)이 없거나 `review.fix_critical`이 꺼졌거나 커밋되지 않은 변경이 있으면 아무것도 적용하지 않는다. 답에 edits가 있으면 edits를, 없으면 스크립트를 적용한다. |
| 1.3.9 | `StructureReviewer._apply` | `sbmig/review/reviewer.py` | `_fix` 안에서: `apply_edits`로 적용한다. 자료에 없는 버전이나 속성을 담은 편집은 빼고, 빌드 밖에 남겨 둔 파일의 변경은 되돌린다. 소스를 건드리면 되돌리고 다시 묻지 않는다. 적용이 실패하거나, pom이 깨지거나, 재구성 규칙을 어기면 되돌리고 "retry"를 돌려준다. |
| 1.3.10 | `apply_edits` | `sbmig/script/edits.py` | `_apply` 안에서: 구조화된 edits를 스크립트와 같은 안전장치로 적용한다. 프로젝트 폴더 안만 바꾼다. |
| 1.3.11 | `invariant_violations` | `sbmig/review/inputs.py` | `_apply` 안에서(`_invariants`를 거쳐): 재구성 결정을 뒤집었는지 본다. 부모 체인이 정의한 버전 속성을 새로 쓰거나 바꿈, 관리되는 아티팩트에 명시 버전 추가, 사내 부모도 프로젝트 pom도 아닌 `<parent>`, 필수 의존성 삭제, IDE 복사본 pom을 모듈로 등록. `review.invariant_check`로 끈다. |
| 1.3.12 | `StructureReviewer._run_script` | `sbmig/review/reviewer.py` | `_fix` 안에서: edits 없이 스크립트만 온 답(`review.ask_script: true`일 때)을 스크립트 실행기로 돌린다. |
| 1.3.13 | `StructureReviewer._apply_retry` | `sbmig/review/reviewer.py` | `_review` 안에서: `_fix`가 "retry"를 돌려주면 실패 이유를 알려 주고 고친 edits를 한 번만 다시 적용한다. 세 번째는 없다. |
| 1.4 | `Orchestrator._commit_review` | `sbmig/loop/orchestrator.py` | 수정이 성공했으면 `review: fix critical structure issues (<n>)`로 커밋한다. 실패했는데 바뀐 것이 있으면 버린다. |
| 1.5 | `Orchestrator._review_major_upgrades` | `sbmig/loop/orchestrator.py` | 검토 커밋의 메이저 업그레이드와 라이브러리 교체를 운영자 확인 항목으로 모은다. 저널 `major_upgrade`. |
| 1.6 | `Orchestrator._review_entries` | `sbmig/loop/orchestrator.py` | warning과 고치지 못한 critical을 오류 목록의 `note`로, 고친 critical은 해결 항목으로 남긴다. critical이 있고 답에 스크립트가 있으면 KB 케이스 `review|structure`에 저장한다(저널 `review_script_stored`). |

LLM 호출: 프롬프트는 `collect_review_input`과 `system_prompt`가 만들고, `StructureReviewer._call`이 `_BudgetedLLM.complete`를 거쳐
`make_llm_client`(`sbmig/fix/client.py`)가 만든 클라이언트로 보낸다.

읽는 것 / 쓰는 것: 설정 `review.enabled`, `review.fix_critical`, `review.ask_script`, `review.invariant_check`, `review.save_input`.
`review.save_input`이 켜져 있으면 프롬프트를 `logs/review-input.md`에 쓴다.
`report.structure_review`(verdict `ok` / `issues` / `skipped` / `failed`), 저널 `structure_review`, `code_changes_base`, `major_upgrade`,
`review_script_stored`, 커밋 `review: …`. `SBMIG-RESULT` 줄의 `review=`가 이 verdict다.

멈추거나 실패하는 경우: 멈추지 않는다. 실패한 검토는 트리를 받은 그대로 두고 빌드로 넘어간다.

## 8. 검증 빌드: `step_phase(verify)`의 `verify.build`

언제 도는지: 늘. 앞 묶음이 실패했고 `loop.always_final_verify: false`면 건너뛴다(기본 true라서 보통 돈다).
MSA는 서비스마다 한 번씩 돈다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._step_verify` | `sbmig/loop/orchestrator.py` | 최종 빌드를 돌리고, 실패하면 수정 루프를 돌린 뒤 한 번 더 빌드한다. 이 마지막 빌드가 결과다. |
| 1.1 | `Orchestrator._mark_change_base` | `sbmig/loop/orchestrator.py` | 검토가 없던 실행이면 여기서 코드 수정 내역의 시작점을 잡는다. |
| 2 | `Orchestrator._verify_builder` | `sbmig/loop/orchestrator.py` | goal(`clean package`), 대상 모듈, 테스트 건너뛰기 판단, 빌드 함수를 만든다. 라이브러리 마무리와 버전 정리도 같은 함수로 다시 빌드한다. |
| 2.1 | `MavenRunner.run` | `sbmig/build/runner.py` | `-gs`와 빈 `MAVEN_BASEDIR`로 Maven을 돌린다. `build.skip_test_compile`이면 `-Dmaven.test.skip=true`. HTTP 차단이면 재시도하지 않는다. |
| 2.2 | `MavenRunner._retry_file_lock` | `sbmig/build/runner.py` | Windows 파일 잠금이면 기다렸다 같은 빌드를 다시 돈다. 그다음 `_retry_pomless`가 pom 없는 라이브러리에 최소 pom을 두고 다시 돈다. |
| 2.3 | `negative_cache_hits` | `sbmig/build/runner.py` | 캐시된 해결 실패면 아티팩트당 한 번 `-U`로 다시 돈다(`build.retry_negative_cache`). |
| 2.4 | `run_logged` | `sbmig/build/mvn.py` | 프로세스를 띄워 로그를 `logs/NNN-<label>.log`에 쓰고 타임아웃이면 프로세스 트리를 죽인다. |
| 2.5 | `parse_maven_log` | `sbmig/build/log_parser.py` | 실패한 빌드의 로그에서 `BuildError` 목록(종류, 파일, 줄, 서명)을 만든다. |
| 2.6 | `refine_build` | `sbmig/loop/fixloop.py` | 거친 L2 키(`build` / `other`)를 javac 줄로 세분화한다. 오류 목록, 케이스, 차단이 같은 서명을 보게 한다. |
| 3 | `Orchestrator._observe_build` | `sbmig/loop/orchestrator.py` | 결과를 오류 목록에 반영한다. 새 오류는 더하고, 더 안 보이는 항목은 해결로 닫는다. 오류를 못 읽은 실패는 아무것도 닫지 않는다. |
| 3.1 | `RunErrors.add_build` | `sbmig/loop/entries.py` | `ErrorList.add_build`에 넘긴다. `seen` 값은 `build`. |
| 3.2 | `RunErrors.verify_poms` | `sbmig/loop/entries.py` | 재구성이 만든 `pom-verify` 항목을 이 빌드로 확인한다. |
| 4 | `BuildFixLoop.http_blocked_abort` | `sbmig/loop/fixloop.py` | HTTP 차단 미러에 막힌 빌드면 수정 루프 없이 중단한다. |
| 5 | `Orchestrator._verify_fix_loop` | `sbmig/loop/orchestrator.py` | 빌드가 실패했으면 수정 루프를 돈다. [02b-migration-fix-loop.md](02b-migration-fix-loop.md). |
| 6 | `Orchestrator._verify_builder` | `sbmig/loop/orchestrator.py` | 루프가 끝나면 같은 명령으로 최종 빌드를 한 번 더 한다. 멈춤 요청으로 나왔고 그 뒤 바뀐 파일이 없으면 루프의 마지막 빌드를 그대로 쓴다. |

읽는 것 / 쓰는 것: `_verify_results`(성공 판단의 재료), `report.final_build`, 로그 `logs/NNN-verify*.log`, 저널 `verify`, `step_start` / `step_end`.

멈추거나 실패하는 경우: 빌드 실패 자체는 실행을 멈추지 않는다. 남은 오류는 `report.unresolved`로 가고 exit 2다.
HTTP 차단과 사내 부모 없음은 중단(exit 3)이다.

## 9. 빌드가 통과한 뒤: `step_finish`

언제 도는지: 모든 묶음이 끝난 뒤. 그래프 엔진에서는 finalize 노드가 `late_stop` 다음에 부른다.
`stop_after`가 verify가 아닌 단계면 `stopped-after-*` 플래그만 남기고 아래 작업은 각자 조건에서 빠진다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.step_finish` | `sbmig/loop/orchestrator.py` | 아래 순서를 지킨다. 모두 예외를 던지지 않는다. |
| 2 | `Orchestrator._convert_port` | `sbmig/loop/orchestrator.py` | `convert`로 전환한 프레임워크 실행만 일한다. [03 문서 11절](03-migration-framework.md#11-마무리-1-프레임워크-클래스-옮겨-쓰기-convert). |
| 3 | `Orchestrator._bean_java` | `sbmig/loop/orchestrator.py` | XML 빈 정의를 Java 설정으로 옮긴다. 보통 이관에서도 돈다: `beanjava.enabled`(기본 true), flow `full`, dry-run과 `stop_after`와 중단이 아님, 재구성이 만든 Application 클래스가 `@ImportResource`로 XML을 부를 때, 빌드가 통과했고 LLM을 쓸 수 있을 때다. 자세한 것은 [03 문서 12절](03-migration-framework.md#12-마무리-2-xml-빈-정의를-java-설정으로-옮기기). |
| 4 | `Orchestrator._library_completion` | `sbmig/loop/orchestrator.py` | 9.1절. |
| 5 | `Orchestrator._version_tidy` | `sbmig/loop/orchestrator.py` | 9.2절. |
| 6 | `run` | `sbmig/loop/jar_cleanup_step.py` | 9.5절. |
| 7 | `Orchestrator._packaging_compare` | `sbmig/loop/orchestrator.py` | 9.3절. |
| 8 | `Orchestrator._end_generated_root` | `sbmig/loop/orchestrator.py` | 9.4절. |

### 9.1 지원 종료 라이브러리 마무리: `_library_completion`

언제 도는지: `flow: full`, 범위 `full`, dry-run 아님, `stop_after` 없음, 중단 아님, 그리고 `build_succeeded`가 True일 때.
분석이 권고로 찾은 라이브러리 가운데 `completion.libraries`에 있는 것만 다룬다. `completion.enabled: false`면 `skipped disabled`로 기록만 한다.

번호 읽는 법은 6절과 같다. 세 단계보다 깊은 호출은 하는 일 칸 맨 앞에 부르는 함수를 적었다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._library_completion` | `sbmig/loop/orchestrator.py` | 할지 정하고 `_library_completion_run`을 부른다. 예외를 던지지 않는다. |
| 1.1 | `Orchestrator._completion_not_for` | `sbmig/loop/orchestrator.py` | 하지 않을 이유를 돌려준다. `stop_after`가 있을 때만 저널 `library_completion {ran: false}`를 남긴다. |
| 1.2 | `Orchestrator._completion_libraries` | `sbmig/loop/orchestrator.py` | 설정 순서대로, 권고가 찾은 라이브러리만 고른다. |
| 1.3 | `Orchestrator._library_completion_run` | `sbmig/loop/orchestrator.py` | 라이브러리마다 흔적을 찾고 마무리 루프를 돌린다. 확인되지 않은 트리가 생기면 거기서 멈춘다. |
| 1.3.1 | `scan_leftovers` | `sbmig/analyze/leftovers.py` | 최종 트리에서 그 라이브러리의 흔적(의존성, 관리 항목, import, 설정 키)을 찾는다. 끝까지 못 찾으면 `scan-incomplete`로 아무것도 하지 않는다. |
| 1.3.2 | `actionable` | `sbmig/analyze/leftovers.py` | 고칠 수 있는 행만 남긴다. 설정 키 행은 보고만 한다. |
| 1.3.3 | `Orchestrator._completion_unavailable` | `sbmig/loop/orchestrator.py` | 계획이 저장소에서 버전을 못 찾아 뺀 아티팩트가 필요하면 LLM에 묻지 않게 한다. |
| 1.3.4 | `Orchestrator._completion_engine` | `sbmig/loop/orchestrator.py` | 오류 목록과 차단 목록을 따로 둔 `CompletionLoop`을 만든다. LLM 예산은 실행과 같이 쓴다. |
| 1.3.5 | `CompletionLoop.complete` | `sbmig/loop/completion.py` | 저장 스크립트, LLM 순서로 고쳐 본다. 빌드가 통과하고 흔적이 줄어든 시도만 남기고 나머지는 되돌린다. 본체는 `_complete`다. |
| 1.3.6 | `CompletionLoop._stale_management` | `sbmig/loop/completion.py` | `_complete` 안에서: LLM 없이 먼저, 어느 pom도 더 선언하지 않는 관리 항목을 지우고 빌드로 확인한다. |
| 1.3.7 | `plan_script_step` | `sbmig/triage/scripts.py` | `_complete` 안에서: 수정 루프와 같은 사다리(reuse, augment, new)로 다음 시도를 정한다. 케이스 id는 `eol-…`로 시작한다. |
| 1.3.8 | `CompletionLoop._one_try` | `sbmig/loop/completion.py` | `_complete` 안에서: 시도 하나를 수정 루프의 `BuildFixLoop._run_script` 또는 `BuildFixLoop._llm_try`로 실행한다. LLM 횟수 한도는 `completion.max_llm_tries`(2). |
| 1.3.9 | `Orchestrator._completion_build` | `sbmig/loop/orchestrator.py` | `_complete` 안에서(`rebuild`로 넘겨받아): 시도마다 계획한 최종 빌드를 모두 다시 돈다(label `eol<n>`). 오류 목록, 수정 루프, KB 오류 기록에는 넣지 않는다. |
| 1.3.10 | `CompletionLoop._roll_back` | `sbmig/loop/completion.py` | `_complete` 안에서: 남기지 않을 시도를 되돌린다. 되돌리지 못하면 상태가 `unconfirmed`다. |
| 1.3.11 | `Orchestrator._completion_settle` | `sbmig/loop/orchestrator.py` | 라이브러리 하나를 마치면 트리가 마지막으로 통과한 커밋에 깨끗이 있는지 확인하고, 아니면 되돌린다. |
| 1.3.12 | `Orchestrator._completion_unconfirm` | `sbmig/loop/orchestrator.py` | 되돌리지 못했으면 플래그 `library-completion-unconfirmed`와 인수인계 줄을 남긴다. 실행은 성공이 아니게 된다. |
| 1.3.13 | `Orchestrator._completion_record` | `sbmig/loop/orchestrator.py` | 결과를 `report.library_completions`와 저널 `library_completion`에 남긴다. |

쓰는 것: 저널 `library_completion`, `library_completion_scan`, `library_completion_build`. 남긴 시도의 통과 빌드가 `_verify_results`를 대신한다.
KB에는 `eol-…` 케이스로 스크립트와 실적이 쌓인다.

### 9.2 부모 체인이 관리하는 버전 표기 정리: `_version_tidy`

언제 도는지: `layout.final_version_tidy`가 `any`(기본) 또는 `gte`이고, 9.1과 같은 조건(성공한 전체 이관, 업그레이드를 적용한 프레임워크 실행 포함)일 때.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._tidy_not_for` | `sbmig/loop/orchestrator.py` | 하지 않을 이유를 돌려준다. |
| 2 | `Orchestrator._version_tidy_run` | `sbmig/loop/orchestrator.py` | 정리 본체다. 예외가 나면 바깥에서 확인되지 않은 pom을 되돌린다. 빌드가 깨지면 newer와 unknown 행을 되살려 다시, 그다음 older도 되살려 다시 빌드한다. 끝까지 깨지면 `_tidy_revert`로 전부 되돌린다. |
| 2.1 | `has_tidy_candidates` | `sbmig/restructure/version_tidy.py` | pom만 보고 지울 후보가 없으면 Maven 캡처 없이 `nothing`. |
| 2.2 | `Orchestrator._tidy_capture` | `sbmig/loop/orchestrator.py` | 최종 트리의 effective dependencyManagement를 빌드 대상마다 캡처한다(`logs/effective-depmgmt-final.json`). |
| 2.3 | `plan_version_tidy` | `sbmig/restructure/version_tidy.py` | 지울 버전 행(의존성, 관리 항목, 속성)과 관계(older / newer / same / unknown)를 정한다. |
| 2.4 | `apply_version_tidy` | `sbmig/restructure/version_tidy.py` | 행을 지운다. 커밋은 `_tidy_commit`이 한다. |
| 2.5 | `Orchestrator._tidy_build` | `sbmig/loop/orchestrator.py` | 계획한 최종 빌드를 같은 명령으로 다시 돈다(label `tidy<n>`). 최대 세 번. |
| 2.6 | `Orchestrator._tidy_put_back` | `sbmig/loop/orchestrator.py` | 받아 둔 바이트로 pom을 되돌리고 바이트가 같은지 확인한다. 되돌리지 못하면 `unconfirmed`가 된다. |
| 2.7 | `Orchestrator._tidy_confirm` | `sbmig/loop/orchestrator.py` | 통과한 정리 빌드를 결과 트리의 빌드로 삼는다. |
| 3 | `Orchestrator._tidy_measure` | `sbmig/loop/orchestrator.py` | 통과한 트리를 다시 캡처해 지운 행의 관리 버전을 실제 값으로 고친다. |
| 4 | `Orchestrator._tidy_record` | `sbmig/loop/orchestrator.py` | `report.version_tidy`와 저널 `version_tidy`를 남긴다. 상태는 `applied` / `partial` / `reverted` / `nothing` / `skipped` / `unconfirmed`. |
| 5 | `Orchestrator._tidy_unconfirm` | `sbmig/loop/orchestrator.py` | pom을 되돌리지 못했으면 플래그 `version-tidy-unconfirmed`. 이 단계가 성공 판정을 바꾸는 유일한 경우다. |

쓰는 것: 저널 `version_tidy`, `version_tidy_build`, `version_tidy_notes`, `logs/effective-depmgmt-final.json`, 커밋(`TIDY_COMMIT` 등).

### 9.3 산출물 비교: `_packaging_compare`

언제 도는지: 4절에서 변환 전 목록을 만들었을 때. 최종 빌드가 모두 통과하지 않았으면 `skipped build-failed`.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._packaging_compare` | `sbmig/loop/orchestrator.py` | 대상의 마지막 빌드가 시험 빌드(마무리, 정리)였고 실패했으면 `unknown`. 아니면 결과 산출물을 읽어 비교한다. |
| 1.1 | `index_result` | `sbmig/analyze/packaged.py` | 모듈마다 `target/`의 산출물을 읽는다. 마지막 빌드 시작보다 오래된 파일은 무시한다. |
| 1.2 | `Orchestrator._packaging_final_files` | `sbmig/loop/orchestrator.py` | 원래 파일마다 결과 트리에서 온 파일, sha256, Maven이 넣는 자리를 정한다. |
| 1.3 | `compute_origins` | `sbmig/report/codediff.py` | 코드 변경 화면과 같은 규칙으로 결과 파일의 원래 파일을 찾는다. 이름이 아니라 파일을 따라간다. |
| 1.4 | `compare` | `sbmig/analyze/packaged.py` | 변환 전 목록의 항목이 결과에 있는지 본다. 실제로 비교한 항목만 "missing"이다. |
| 2 | `Orchestrator._packaging_record` | `sbmig/loop/orchestrator.py` | `report.packaging`과 저널 `packaging_check {side: result}`. missing이면 플래그 `packaged-content-missing`. 판정을 바꾸지 않는다. |

쓰는 것: `logs/result-artifacts.json`.

### 9.4 임시 루트 pom 제거: `_end_generated_root`

`_end_generated_root`는 `_remove_generated_root`를 부르고, 이어서 접수가 치워 둔 프로필의 모듈 목록을 `_end_profile_modules`로 마무리한다.

루트 pom을 지우는 때: 접수가 루트 pom을 만들었고 그 pom이 최상위 pom 하나를 나열하며(프로필 안에서만 나열된 모듈은 세지 않는다), 구조를 유지하는 실행(범위 `jdk-jakarta`, `convert` 아님)일 때.
일반 프로젝트의 전체 이관은 루트 pom이 결과의 일부라서 지우지 않는다. 중단된 실행은 `_finalize` 첫머리에서 같은 판단을 한다.

프로필의 모듈 목록: 루트 pom을 지웠으면 올린 글자 그대로 되돌린다(커밋 `finalize: profile module lists put back (…)`).
계획 단계를 하나도 시작하지 않았거나 미리 보기 실행이면 `_remove_root_early`가 접수가 만든 루트 pom도 Maven 호출 없이 지우고 목록을 되돌린다. 결과에 임시 루트 pom이 없다.
루트 pom이 남으면 되돌리지 않고 루트 pom이 그 모듈을 계속 나열하며, 인수인계에 pom마다 한 줄을 남긴다(커밋 `finalize: profile module lists stay out, the root pom lists those modules (…)`).
되돌리지 못한 pom이 있으면 플래그 `profile-modules-not-restored`와 인수인계 첫 줄을 남긴다.
프레임워크 실행에서 이 제거가 무엇을 뜻하는지는 [03 문서 13.1절](03-migration-framework.md#131-접수가-만든-루트-pom-지우기)에 있다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.generated_root_will_go` | `sbmig/loop/orchestrator.py` | 위 조건을 본다. |
| 2 | `Orchestrator._root_keep_reason` | `sbmig/loop/orchestrator.py` | 다른 pom이 그 루트를 부모로 쓰거나 모듈 목록이 바뀌었으면 남길 이유를 돌려준다(저널 `aggregator_kept`). |
| 3 | `Orchestrator._prefetch_before_removal` | `sbmig/loop/orchestrator.py` | 루트에서 돌아야 하는 javax jar 목록 조회를 지우기 전에 받아 둔다. |
| 4 | `Workspace.delete` | `sbmig/core/workspace.py` | pom.xml을 지우고 `finalize: generated root pom removed (<모듈>)`로 커밋한다. 실패하면 파일을 되살린다. |
| 5 | `Orchestrator._rename_after_removal` | `sbmig/loop/orchestrator.py` | 보고서의 프로젝트 이름을 남은 최상위 pom의 artifactId로 바꾼다. 저널 `project_renamed`. |
| 6 | `Orchestrator._end_profile_modules` | `sbmig/loop/orchestrator.py` | 치워 둔 프로필의 모듈 목록을 위 규칙대로 마무리한다. |
| 6.1 | `Orchestrator._remove_root_early` | `sbmig/loop/orchestrator.py` | 계획 전에 끝난 실행과 미리 보기 실행에서, 이번 실행이 만들었다고 기록한 루트 pom을 지우고 커밋한다. 저널 `aggregator_removed`에 `why`가 붙는다. |
| 6.2 | `Orchestrator._early_root_line` | `sbmig/loop/orchestrator.py` | 접수의 인수인계 줄을 「루트 pom을 지웠고 목록을 원래대로 되돌렸다」로 바꾼다. |

### 9.5 저장소에서 받는 라이브러리의 jar 파일 지우기: `jar_cleanup_step.run`

언제 도는지: `layout.remove_bundled_jars`가 true(기본)이고, 분석이 프로젝트 안의 jar 파일을 찾았고, 최종 빌드가 통과했을 때. 레시피만 적용하는 프레임워크 실행에서도 돈다. 취약점 조치만 하는 실행에서는 돌지 않는다.
하는 일: 빌드가 저장소에서 받는 라이브러리와 `groupId:artifactId`가 같은 jar 파일을 지우고 다시 빌드해, 결과 산출물에 그 라이브러리가 들어 있는지 확인한다. 확인하지 못한 것은 되돌린다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `not_for` | `sbmig/loop/jar_cleanup_step.py` | 하지 않을 실행인지 본다. 그런 실행에는 기록을 남기지 않는다. |
| 2 | `find_files` | `sbmig/restructure/jar_cleanup.py` | 분석이 찾은 jar를 지금 트리의 자리에서 찾는다. |
| 3 | `never_reason` | `sbmig/restructure/jar_cleanup.py` | 후보가 아닌 이유를 정한다. 좌표를 모른다, system 의존성이 가리킨다, pom이 파일 이름을 적었다(주석은 세지 않는다), 웹 루트의 `WEB-INF` 밖에 있다, 시작 커밋에 없다. 로컬 저장소의 같은 버전 jar와 내용이 다르거나, 내용을 확인할 수 없는데 이름이 표준이 아닌 파일도 남긴다. |
| 4 | `module_libs` | `sbmig/restructure/jar_cleanup.py` | Maven이 모듈마다 받는 라이브러리의 버전과 scope를 의존성 트리에서 읽는다. 읽지 못하면 상태가 `skipped`다. |
| 5 | `plan` | `sbmig/restructure/jar_cleanup.py` | 지울 파일과 지울 `provided` scope를 정한다. |
| 6 | `apply_scope_edits` | `sbmig/restructure/jar_cleanup.py` | 라이브러리를 선언한 모듈의 pom에서만 `provided`를 해제한다. 부모 pom, 관리 항목, 컨테이너 API는 건드리지 않는다. |
| 7 | `failed` | `sbmig/restructure/jar_cleanup.py` | 다시 빌드한 산출물의 `WEB-INF/lib`나 `BOOT-INF/lib`에 라이브러리가 없는 파일을 고른다. 상관없는 산출물의 라이브러리 목록이 달라졌으면 거기서 빠진 파일과 scope를 고친 파일도 고른다. 고른 파일만 되돌리고 한 번 더 빌드한다. |
| 8 | `record` | `sbmig/restructure/jar_cleanup.py` | `report.removed_jars`와 `logs/removed-jars.json`에 남길 기록을 만든다. 상태는 `done` / `nothing` / `unconfirmed` / `skipped` / `not-restored`. |
| 9 | `drop_lines` | `sbmig/loop/jar_cleanup_step.py` | 앞 단계가 남긴 안내 줄에서 지운 파일의 이름을 뺀다. |

쓰는 것: 저널 `bundled_jars_cleanup_remove`, `bundled_jars_cleanup`, `bundled_jars_cleanup_build`, 플래그 `bundled-jars-removed`, `bundled-jars-unconfirmed`, `bundled-jars-not-restored`. 되돌리지 못한 파일이 있을 때(`not-restored`)만 실행이 성공이 아니다.
확인 빌드는 두 번까지다(label `jars1`, `jars2`). 모두 되돌렸으면 한 번 더 빌드해(label `jars-base`) 마지막 빌드가 결과 트리의 빌드가 되게 한다. 도중에 실행이 끊겨도 먼저 모두 되돌린다.

## 10. 마무리: `_finalize`

언제 도는지: 늘. `_run_guard`의 `finally`에서 부른다. 중단된 실행, 접수에서 거절된 실행도 여기를 지난다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._finalize` | `sbmig/loop/orchestrator.py` | 순서: 임시 루트 pom과 산출물 비교 기록, 정규화 줄, 사용량과 비용, 루프 플래그, 성공 판단, 미해결과 차단, infra 플래그, 운영자 확인, 권고와 인수인계, 오류 목록과 KB, 보고서, patch와 zip. |
| 1.1 | `Orchestrator._finalize_normalization` | `sbmig/loop/orchestrator.py` | 정규화를 한 실행이면 그 기록으로 인수인계 맨 앞 줄을 쓴다([03 문서 7절](03-migration-framework.md#7-정규화-모듈-밖-폴더에서-빌드하는-모듈)). |
| 2 | `compute_llm_cost` | `sbmig/report/cost.py` | 모델별 사용량(수정 시도, 검토, 마무리, 계획 조언)으로 비용을 계산한다. |
| 3 | `Orchestrator._classify_bundled_jars` | `sbmig/loop/orchestrator.py` | 목표 부모 체인이 관리하는 g:a의 동봉 jar에 `superseded: …` 메모를 붙인다. |
| 4 | `Orchestrator.build_succeeded` | `sbmig/loop/orchestrator.py` | `report.success`다. 최종 빌드가 모두 통과하고 `restructure-failed`, `hollow-reactor`, 중단이 없으며, 버전 정리, 라이브러리 마무리, 옮겨 쓰기, XML 빈 옮기기 가운데 되돌리지 못한 것이 없어야 한다. 줄인 범위는 레시피가 실패했으면 성공이 아니다. |
| 5 | `Orchestrator.final_builds_passed` | `sbmig/loop/orchestrator.py` | `report.build_passed`다. 거부권 없이 빌드 사실만 본다. `build=` 토큰이 읽는다. |
| 6 | `Orchestrator._finalize_javax_inventory` | `sbmig/loop/orchestrator.py` | javax API를 가져오는 jar 목록을 만들어 차단 항목의 경로를 채운다. |
| 7 | `Orchestrator._finalize_blocked` | `sbmig/loop/orchestrator.py` | 실행의 차단 항목을 모은다. 최종 빌드가 통과했으면 더 안 보이는 항목은 뺀다(저널 `blocked_resolved`). |
| 7.1 | `Orchestrator._finalize_webxml_disabled` | `sbmig/loop/orchestrator.py` | 재구성이 web.xml에서 만든 등록과 Tomcat 안전장치가 결과 코드에 살아 있는지 본다. 없으면 등록마다 인수인계 줄과 플래그 `webxml-registration-disabled`, 바뀐 안전장치는 `tomcat-safeguard-changed`. |
| 8 | `Orchestrator._rewrite_failed_followup` | `sbmig/loop/orchestrator.py` | 변환 실패 줄을 인수인계 앞쪽(ADF, Struts 1, 속 빈 reactor 줄 다음)에 넣는다. |
| 9 | `Orchestrator._finalize_pomless` | `sbmig/loop/orchestrator.py` | 최소 pom으로 빌드한 라이브러리가 있으면 플래그 `pomless-library`와 인수인계 줄. |
| 10 | `Orchestrator._infra_flags` | `sbmig/loop/orchestrator.py` | `infra:llm`, `infra:maven`, `infra:jdk`, `infra:http-blocked`, `infra:repository`, `infra:disk`, `infra:file-lock`. 플릿이 이 플래그로 멈춘다. |
| 11 | `Orchestrator._finalize_operator_checks` | `sbmig/loop/orchestrator.py` | 결과에 남은 메이저 업그레이드와 라이브러리 교체를 "운영자 확인 필요"로 모은다. 플래그 `major-upgrade`. |
| 12 | `Orchestrator._finalize_advisories` | `sbmig/loop/orchestrator.py` | 권고를 최종 트리에서 다시 확인(`verify_advisories`)하고 후속 조치(`followups_for`)와 인수인계를 만든다. |
| 12.1 | `build_handover` | `sbmig/report/handover.py` | 인수인계 절: 바뀐 버전, 이어받은 버전, "이제부터 담당팀이 할 일". |
| 13 | `Orchestrator._finalize_errors` | `sbmig/loop/orchestrator.py` | 열린 항목을 unresolved로 닫고 `errors.jsonl` / `errors.md`를 쓰고 KB에 기록한다. |
| 13.1 | `RunErrors.end_of_run` | `sbmig/loop/entries.py` | 오류 목록을 닫고 상태별 수를 돌려준다. 이어서 `RunErrors.write`가 파일을 쓴다. |
| 13.2 | `FileKnowledgeBase.record_run` | `sbmig/kb/store.py` | 실행의 오류 항목을 `kb-v2/errors.jsonl`, `cases.md`, `cases/<case_id>/`에 기록한다. 옛 서명 줄은 다시 서명한다. |
| 13.3 | `CaseStore.record_run` | `sbmig/errors/cases.py` | 케이스마다 본 프로젝트, 해결 여부, 마지막 해결 내용을 쌓는다. |
| 14 | `collect_code_changes` | `sbmig/report/changes.py` | 7절이나 8절에서 잡은 시작점 이후에 고친 파일 목록(`report.code_changes`)을 만든다. |
| 15 | `write_report` | `sbmig/report/writer.py` | `report.json`과 `report.md`를 쓴다. |
| 15.1 | `render_markdown` | `sbmig/report/markdown.py` | `report.language: en`이면 진단 보고서, `ko`(회사 설정)면 `render_guide_ko`(`sbmig/report/guide_ko.py`)의 요청자용 안내서다. |
| 16 | `Workspace.write_patch` | `sbmig/core/workspace.py` | as-is 스냅샷과 마지막 커밋의 차이를 `changes.patch`로 쓴다(`report.include_diff`). |
| 17 | `Workspace.zip_result` | `sbmig/core/workspace.py` | 결과 트리를 `result.zip`으로 묶는다(`report.zip_result`). 실패하면 보고서를 한 번 더 써서 경로를 뺀다. |
| 18 | `write_code_diff` | `sbmig/report/codediff.py` | 웹 화면의 「코드 변경」 기록(`codediff/`)을 쓴다. |

쓰는 것: 실행 폴더 바로 아래 `report.md`, `report.json`, `errors.md`, `errors.jsonl`, `changes.patch`, `result.zip`, `codediff/`.
저널 마지막 줄 `report`(`success`, `build_passed`, `flags`, `unresolved`, `blocked`, `llm_calls`, `outputs`).

종료 코드와 결과 줄: 실행 프로세스가 보고서로 정한다(`report_exit_code`, `report_result_line`, 둘 다 `sbmig/report/result_line.py`). 웹이 이 값을 읽어 실행의 끝 상태를 정하는 길은 01 문서에 있다.
- 3: 중단이나 거절(`aborted`, `aborted:…`, `mvn-not-found`).
- 0: `report.success`이고 차단 항목이 없다.
- 2: 그 밖. 빌드 실패, 차단 항목, `hollow-reactor`, `restructure-failed`, `rewrite-failed`가 남은 축소 실행 등.
- 운영자가 옮겨 적는 줄은 `SBMIG-RESULT … build=… review=<verdict> …`이다. `build=`는 `report_build_ok`가 정한다.

멈추거나 실패하는 경우: 마무리는 실패하지 않는다. 보고서 쓰기가 실패하면 플래그 `report-failed: …`, 오류 목록이 실패하면 `errors-failed: …`가 붙는다.
이관이 끝나고 취약점 조치가 이어지는 조건과 넘김은 01 문서와 04 문서에 있다.

## 11. LLM을 부르는 곳 정리

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `make_llm_client` | `sbmig/fix/client.py` | `llm.provider`(company 기본, openai_compatible, anthropic, fake, plugin)에 맞는 클라이언트를 만든다. 키는 환경 변수에서만 읽는다. |
| 2 | `CompanyClient.complete` | `sbmig/fix/company.py` | 회사 게이트웨이로 `requests.post`를 한 번 보낸다. 재시도와 세션 이어 쓰기를 여기서 한다. |
| 3 | `_BudgetedLLM.complete` | `sbmig/loop/orchestrator.py` | 구조 검토, 옮겨 쓰기(03 문서 11절), XML 빈 옮기기의 호출을 호출 전에 실행 예산(`loop.max_llm_calls`)에 하나씩 센다. 실패한 호출도 센다. |
| 4 | `advise_plan` | `sbmig/plan/planner.py` | 계획 조언. `plan.advisor: llm`일 때만. 프롬프트는 `_advisor_prompt`. |
| 5 | `StructureReviewer._call` | `sbmig/review/reviewer.py` | 구조 검토. 프롬프트는 `collect_review_input` + `system_prompt`. role `structure_review`. |
| 6 | `LLMFixer.propose_script` | `sbmig/fix/fixer.py` | 수정 루프와 라이브러리 마무리의 수정 답. 프롬프트는 `ContextPacker.pack_script` + `LLMFixer.build_script_messages`, 전송은 `LLMFixer._call`. 02b 문서. |
| 7 | `LLMFixer.verify_guide` | `sbmig/fix/fixer.py` | 메이저 업그레이드가 들어간 수정 뒤 운영자 확인 안내를 받는다. |
| 8 | `ask` | `sbmig/beanjava/ask.py` | XML 빈 정의를 Java 설정으로 옮겨 달라고 XML 파일 하나씩 묻는다. 보통 이관에서도 돈다. [03 문서 12절](03-migration-framework.md#12-마무리-2-xml-빈-정의를-java-설정으로-옮기기). |
| 9 | `ask` | `sbmig/port/ask.py` | convert 실행에서 프레임워크를 쓰는 클래스를 다시 써 달라고 묻는다. [03 문서 11절](03-migration-framework.md#11-마무리-1-프레임워크-클래스-옮겨-쓰기-convert). |

`fix.plugin`이 설정되면 6번 대신 사내 코딩 에이전트 플러그인이 `propose_script`를 구현한다(`resolve_fixer_plugin`, `sbmig/llm/registry.py`).
오프라인 시험에서는 `llm.provider: fake`와 `llm.base_url: replay:<dir>`가 기록을 재생한다.
