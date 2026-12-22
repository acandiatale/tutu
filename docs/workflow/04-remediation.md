# 04. 취약점 조치 흐름

이 문서는 취약점 조치(remediation)가 어디서 시작해서 어떤 노드를 어떤 순서로 지나고, 노드마다 어떤 파이썬 함수가 무슨 일을 하는지
적는다. 코드는 `sbmig/remediations/` 아래에 있고, 이관 그래프(`sbmig/graph/engine.py`)와는 따로 도는 LangGraph 그래프다.

- 언제 읽나: 조치가 왜 그렇게 끝났는지 볼 때, 조치 규칙이나 IVAS 연동을 고칠 때, 상태 파일을 읽고 재개할지 정할 때.
- 앞 문서: [01-entry.md](01-entry.md)(웹 업로드, 실행 큐, 빌드 파드, 이관이 끝난 뒤 조치로 넘기는 부분).
  이관에 이어 도는 조치는 [02-migration.md](02-migration.md)의 마지막 단계 뒤에 온다. 사내 프레임워크 프로젝트가 빌드에 실패해도
  조치로 넘어가는 경우는 [03-migration-framework.md](03-migration-framework.md)에 있다.
- 뒤 문서: 없다. 이 문서가 마지막이다.

용어. "수정본"은 버전을 바꿔 본 사본(`rounds/<r>/candidate/`)이다. "확정"은 빌드와 검증을 통과한 수정본을 `accepted/`로 옮기는
일이다. "잔여"는 자동으로 고치지 못하고 보고서에 남기는 항목(`Residual`)이다. "제안"은 pom 한 곳의 버전 글자를 바꾸는 계획
하나(`Proposal`)다. "결과 ZIP"은 `delivery/result.zip`이다.

조치가 바꾸는 것은 기존 pom 안의 버전 글자뿐이다. 예외는 두 가지다. `managed_override` 제안은 pom의 `<dependencyManagement>`에
항목 하나를 넣는다. 빌드 오류 수정 루프는 이미 있는 소스 파일만 고친다(pom은 못 고친다).

## 한눈에 보는 흐름

```text
[시작점 셋]
 A 이관에 이어서        engine._chain_remediation → chain.run_after_migration → chain._start
 B flow remediation     Orchestrator.step_remediation → chain.run_only → chain._start_only (+ chain._choose_jdk)
 C POST /api/remediations   RemediationManager.submit → RemediationManager._execute
        접수 intake.accept_zip, 첫 상태 graph.new_state (next_node = baseline_build, round = 1)
        ▼
 graph.run_remediation ── recover_delivery, 끝 상태면 repair_final 만, 저장된 JDK 확인 _stored_jdk_unusable
 route                  state.next_node 로 바로 감 (끝 상태면 END)
 baseline_build   _baseline_build    준비 안 됨 → FAILED not_ready / 경계 거부 → FAILED execution_boundary_refused
                                     빌드 실패 → (as-is JDK면 서버 JDK로 한 번 더) → FAILED baseline_build_failed
                                     baseline_tolerated 실행은 실패를 기록하고 baseline_scan 으로
 baseline_scan    _baseline_scan     업로드 결과 모름 → AWAITING_CONFIRMATION / 미완료 → INCOMPLETE scan_incomplete
                                     조치 대상 0건 → 원본을 결과 ZIP으로 → evaluate / 그 밖 → inventory
 inventory        _inventory         해석·인벤토리 불완전 → INCOMPLETE manual_review / scan_incomplete
 plan             _plan              적용할 제안 없음 → (결과 ZIP 없으면 원본 전달) evaluate / 있으면 apply
 apply            _apply             적용된 것 없음 → evaluate / 글자 밖 변경 → FAILED text_only_violation / → build
 build            _build → _build_round
                     완성 증명 없음 → apply
                     _run_build: 첫 빌드 → 통과 또는 견딤 비교 통과 → 검증으로
                                 다른 아티팩트를 남긴 올림 → _strand_passes (되돌리고 다시 빌드)
                                 힌트 없는 버전 → 수정 루프 먼저 → 못 고치면 _take_back_no_hint
                                 수정 루프 _run_fix → 확인 빌드 _confirm_fix
                                 끝내 실패 → _fix_not_applied → _build_failed → FAILED candidate_build_failed
                     _verify 문제 → 효과 없는 override만이면 _drop_ineffective / 아니면 FAILED resolution_mismatch
                     _commit_round → freeze_delivery
 freeze_delivery  _freeze_delivery   결과 ZIP 교체 _Holder.install_delivery → rescan
 rescan           _rescan            sha 다름 → FAILED zip_hash_mismatch / 미완료 → INCOMPLETE / → evaluate
 evaluate         _evaluate          남은 취약점 ∧ 이번 라운드 확정 ∧ round < max_rounds → round+1, inventory
                                     아니면 SUCCEEDED / INCOMPLETE 를 정하고 report
 report           _report            report.json, report.md, fix.patch → END
 (어느 노드든 예외 → FAILED internal_error → report, 대기 상태(STOPPED, AWAITING_CONFIRMATION) → END)
```

## 1. 시작점 A: 이관에 이어서 도는 조치

언제 도는지: 이관 그래프가 끝난 뒤 `remediation` 노드에서 돈다. `remediation.after_migration`이 참이고(코드 기본값은 거짓이다. 저장소의
배포 매니페스트(`deploy/k8s/20-configmap.yaml`)가 참으로 켠다), dry-run이나 `stop_after`가 아니고, 사용자 중지가 없고, 이관이
성공했을 때다. 이관이 성공하지 않아도 `remediation.after_failed_build: framework`(기본)이고, 계획 범위가 `jdk-jakarta`인 사내
프레임워크 실행이 최종 빌드나 OpenRewrite 변환에 실패했으면 이어 간다. 최종 빌드가 실제로 실패했을 때만
`baseline_may_fail=True`가 넘어가서 `RemediationState.baseline_tolerated`가 참이 된다. 이관 쪽 조건은 [01-entry.md](01-entry.md)에 있고, 여기서는 호출 하나만 적는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_chain_remediation` | `sbmig/graph/engine.py` | 이어 돌 조건을 보고 `chain.run_after_migration`을 부른다. `stop.request`가 있으면 `remediation_skipped`만 남긴다. |
| 1.1 | `migration_build_targets` | `sbmig/graph/engine.py` | 이관의 최종 빌드 단계가 빌드한 폴더 목록을 돌려준다. 조치도 같은 대상을 빌드한다. |
| 1.2 | `Orchestrator.remediation_after_failed_build` | `sbmig/loop/orchestrator.py` | `remediation.after_failed_build`가 `framework`이고 계획 범위가 `jdk-jakarta`인 사내 프레임워크 실행에서, 최종 빌드가 실패했거나 OpenRewrite 변환이 실패했으면(`rewrite-failed`) 참이다. |
| 2 | `run_after_migration` | `sbmig/remediations/chain.py` | 기능 스위치, 기존 상태, 준비, 점유를 차례로 보고 `_start`를 부른다. 예외를 밖으로 던지지 않는다. |
| 2.1 | `load_state` | `sbmig/remediations/chain.py` | `<이관 실행 폴더>/remediation/state.json`이 있으면 새로 시작하지 않고 그 상태를 돌려준다(`remediation_exists`). |
| 2.2 | `_repair_report` | `sbmig/remediations/chain.py` | 기존 상태가 보고서나 결과 ZIP 교체 도중에 끝났으면 정리만 한다. |
| 2.3 | `default_components` | `sbmig/remediations/graph.py` | IVAS 클라이언트, Maven 게이트웨이, 저장소 버전 조회, 접수, 인벤토리, 계획, 적용, 수정 루프를 묶는다. |
| 2.4 | `readiness` | `sbmig/remediations/chain.py` | IVAS 접속 설정 세 값과 Maven, JDK, settings.xml 문제를 이름만 모은다. 비어 있지 않으면 `remediation_skipped`를 남기고 None을 돌려준다. |
| 2.5 | `RunClaim.acquire` | `sbmig/remediations/chain.py` | `remediation/claim.json`을 만들어 이 폴더를 한 프로세스만 진행하게 한다. 30초마다 갱신하고, 600초 지난 점유는 넘겨받는다. |
| 2.6 | `remediation_log` | `sbmig/remediations/chain.py` | 조치 동안 `remediation/remediation.log`에 DEBUG 로그를 덧붙인다. 비밀 값과 실행 폴더 절대 경로는 지운다. |
| 3 | `_start` | `sbmig/remediations/chain.py` | 이관이 끝난 트리를 ZIP으로 묶어 접수하고 첫 상태를 저장한 뒤 `_drive`를 부른다. |
| 3.1 | `clean_targets` | `sbmig/remediations/chain.py` | 빌드 대상을 프로젝트 기준 경로로 정리한다. 루트 하나뿐이면 빈 목록(루트에서 한 번 빌드)이다. |
| 3.2 | `source_zip` | `sbmig/remediations/chain.py` | `.git/`, `.sbmig/`, 빌드 산출물 `target/`, 무시 폴더를 빼고 같은 바이트가 나오는 ZIP을 만든다. 링크는 빼고 `remediation_symlink_skipped`를 남긴다. |
| 3.3 | `accept_zip` | `sbmig/remediations/intake.py` | 2절의 접수를 한다. 거부되면 FAILED(사유 = 거부 코드)로 저장하고 끝난다. |
| 3.4 | `new_state` | `sbmig/remediations/graph.py` | `QUEUED`, 라운드 1, `next_node=baseline_build`, 정책 해시를 담은 첫 상태를 만든다. |
| 4 | `_drive` | `sbmig/remediations/chain.py` | `run_remediation`을 부르고, 끝나면 `_baseline_outcome`, `_budget_outcome`, `_ended`를 차례로 부른다. |
| 4.1 | `_Budget.wrap` | `sbmig/remediations/chain.py` | 중지 확인 함수에 `remediation.chain_budget_minutes` 한도를 더하고 `time_left`를 붙인다. 수정 루프가 남은 시간을 여기서 읽는다. |
| 4.2 | `_baseline_outcome` | `sbmig/remediations/chain.py` | 이관 최종 빌드는 통과했는데 조치 전 빌드가 실패했으면 그 사실과 비교할 두 로그를 메시지 앞에 붙인다(`remediation_baseline_differs`). |
| 4.3 | `_budget_outcome` | `sbmig/remediations/chain.py` | 시간 한도 때문에 STOPPED가 됐으면 사유를 `chain_budget`으로 바꾸고 보고서를 다시 쓴다. |
| 4.4 | `_ended` | `sbmig/remediations/chain.py` | `remediation_end`와 상태, 사유, 메시지를 `sbmig.log` 한 줄로 남긴다. |

읽는 것 / 쓰는 것: 이관 실행 폴더의 `remediation/` 아래 전부(조치 id = 이관 run id). 이관 저널에는 `"scope": "remediation"`이
붙은 줄(`remediation_start`, `remediation_build_targets`, `remediation_skipped`, `remediation_end` 등)이 남는다.
`<이관 실행 폴더>/outside-build.json`은 수정 루프가 읽는다(13절).

멈추거나 실패하는 경우: 조치 결과는 이관의 판정과 종료 코드를 바꾸지 않는다. 준비가 안 됐으면 조치는 없고 저널에
`remediation_skipped`(빠진 이름만)가 남는다. 예외는 `_error`가 FAILED `internal_error`로 저장하고 `remediation_error`를 남긴다.

## 2. 시작점 B: 실행 방식 `remediation`(취약점 조치만)

언제 도는지: 웹의 「취약점 해결」 업로드다. 엔진은 intake, remediation, finalize 세 노드만
돈다(엔진 쪽은 [01-entry.md](01-entry.md)). 접수는 프로젝트를 고치지 않고, 이관 단계와 KB도 없다. `remediation.after_migration`과
`remediation.trusted_projects`는 보지 않는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.step_remediation` | `sbmig/loop/orchestrator.py` | 빌드 대상과 뺄 pom을 정하고 `chain.run_only`를 부른다. 상태가 `SUCCEEDED`일 때만 실행이 성공이다. |
| 1.1 | `Orchestrator._remediation_scope` | `sbmig/loop/orchestrator.py` | 맨 위 `pom.xml`이 있으면 빈 목록 둘(루트에서 한 번)을 돌려준다. 없으면 이관과 같은 답을 쓴다. |
| 1.1.1 | `plan_aggregator` | `sbmig/analyze/aggregator.py` | 이관이 만들 루트 pom의 계획이다. `modules`가 빌드 대상, `pom_only`와 `excluded`가 뺄 pom이다. 프로필 안에서만 나열된 모듈도 `modules`에 들어 있고, 좌표가 같아 넣지 않은 pom(`profile_skipped`)의 폴더도 빌드 대상이다. |
| 1.1.2 | `Orchestrator._remediation_unlisted` | `sbmig/loop/orchestrator.py` | 계획이 없으면(따로 사는 서비스들) 어떤 `<modules>`에도 없는 pom의 폴더를 대상으로 한다. |
| 1.2 | `Orchestrator._remediation_source` | `sbmig/loop/orchestrator.py` | 올린 ZIP을 그대로 넘긴다. ZIP이 아니면 프로젝트 폴더를 넘긴다. |
| 2 | `run_only` | `sbmig/remediations/chain.py` | 기존 상태, 준비, 점유를 보고 `_start_only`를 부른다. 준비가 안 됐으면 `RemediationNotReady`를 던진다. 던지는 예외는 이것뿐이다. |
| 2.1 | `readiness` | `sbmig/remediations/chain.py` | 1절과 같다. |
| 2.2 | `RunClaim.acquire` | `sbmig/remediations/chain.py` | 1절과 같다. 다른 프로세스가 가졌으면 저장하지 않은 FAILED 상태를 돌려준다. |
| 3 | `_start_only` | `sbmig/remediations/chain.py` | 접수하고 `flow`, `left_out`, `jdk`를 담은 첫 상태를 저장한 뒤 `_drive(chained=False)`를 부른다. |
| 3.1 | `zip_targets` | `sbmig/remediations/chain.py` | ZIP이 프로젝트를 폴더 하나로 감쌌으면 빌드 대상에 그 앞부분을 붙인다. |
| 3.2 | `_with_zip_prefix` | `sbmig/remediations/chain.py` | 같은 앞부분을 뺄 pom 경로에도 붙인다. |
| 3.3 | `accept_zip` | `sbmig/remediations/intake.py` | 올린 ZIP 바이트를 그대로 접수한다(3절). |
| 3.4 | `_choose_jdk` | `sbmig/remediations/chain.py` | 4절의 JDK를 한 번 고르고 `remediation_jdk`를 남긴다. |
| 3.5 | `_drive` | `sbmig/remediations/chain.py` | 1절과 같다. `remediation_only=True`로 그래프를 돌려 수정 루프가 이 실행의 범위를 LLM에 알린다. |
| 4 | `Orchestrator._finalize_remediation` | `sbmig/loop/orchestrator.py` | 짧은 이관 보고서와 출력 경로를 남긴다. 오류 목록, KB, `changes.patch`는 만들지 않는다. |

읽는 것 / 쓰는 것: `state.flow = "remediation"`, `state.left_out`(뺀 pom), `state.jdk`, 저널 `remediation_build_targets`
(`left_out`은 비어 있지 않을 때만).

멈추거나 실패하는 경우: 준비가 안 되면 시작하지 않는다(플래그 `remediation:not-ready`, 종료 코드 3). 올린 그대로 빌드되지 않으면
검사 전에 FAILED `baseline_build_failed`다. 결과 줄은 `SBMIG-RESULT … flow=remediation … remediation=<상태>`이고, 종료 코드는
SUCCEEDED면 0, 그 밖의 저장된 상태면 2다.

## 3. 시작점 C: `POST /api/remediations`와 접수

언제 도는지: 웹 서버가 `in-process` 모드일 때 ZIP 하나를 따로 올린 경우다. Job 모드에서는 409 `not_available`이다. 웹 쪽
경로와 화면은 [01-entry.md](01-entry.md)가 다룬다. 이 시작점은 빌드 대상을 넘기지 않으므로 맨 위에 pom이 없는 ZIP은 접수에서
`no_pom`으로 거절된다. 접수 단계(`accept_zip`)는 세 시작점이 모두 같이 쓴다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `create_router` | `sbmig/remediations/api.py` | `/api/remediations` 경로들을 만든다. POST는 크기를 보고 `RemediationManager.submit`을 부른다. |
| 2 | `RemediationManager.submit` | `sbmig/remediations/service.py` | 설정, 준비, ZIP 검사, 첫 상태 저장, 대기열 순으로 접수한다. 실패하면 작업 폴더를 지운다. |
| 2.1 | `RemediationManager.readiness` | `sbmig/remediations/service.py` | 준비 문제를 이름만 돌려준다. `remediation.trusted_projects`가 참이 아니면(기본 거짓) 그것이 첫 문제다. 있으면 `NotReady`(503)다. |
| 2.2 | `accept_zip` | `sbmig/remediations/intake.py` | ZIP 항목 이름, 개수, 크기, 압축률, 충돌, 링크를 풀기 전에 모두 검사한다. 통과하면 `original/source.zip`(읽기 전용), `original/manifest.json`, `accepted/`를 만든다. |
| 2.2.1 | `_validate` | `sbmig/remediations/intake.py` | 모든 항목을 검사하고 프로젝트 루트(`project_root`)를 정한다. 루트 pom이 없고 빌드 대상도 없으면 `no_pom`으로 거부한다. |
| 2.2.2 | `build_output_paths` | `sbmig/remediations/intake.py` | pom 옆 `target/` 같은 빌드 산출물 경로를 골라 manifest에서 뺀다. 개수는 `IntakeResult.build_output_files`다. |
| 2.2.3 | `_extract` | `sbmig/remediations/intake.py` | 검사를 통과한 항목을 일반 파일로만 푼다. |
| 2.3 | `policy_hash` | `sbmig/remediations/planner.py` | 정책, `failed_candidate`, `ignore_actions`, 사내 키(프레임워크 패턴 포함)로 해시를 만든다. |
| 2.4 | `new_state` | `sbmig/remediations/graph.py` | 첫 상태(`QUEUED`, 라운드 1)를 만든다. |
| 3 | `RemediationManager._dispatch` | `sbmig/remediations/service.py` | 대기열에서 하나씩 꺼내 실행한다. 한 프로세스 안의 Maven끼리 겹치지 않게 한다. |
| 4 | `RemediationManager._execute` | `sbmig/remediations/service.py` | 점유를 잡고 구성 요소를 만든 뒤 `run_remediation`을 부른다. 서버 종료로 멈췄으면 `INTERRUPTED`로 저장한다. |
| 4.1 | `RunClaim.acquire` | `sbmig/remediations/chain.py` | 1절과 같다. |

읽는 것 / 쓰는 것: `<웹 out>/_remediations/<id>/`, 저널 `remediation_submitted`. 이 시작점은 `chain._Budget`이 없어 남은 시간이
없다(수정 루프는 자기 상한만 쓴다).

멈추거나 실패하는 경우: 접수 거부는 HTTP 400과 거부 코드, 크기 초과는 413, 준비 안 됨은 503 `not_ready`다. 작업 폴더는 남지 않는다.

## 4. JDK 고르기(조치만 하는 실행)

언제 도는지: 시작점 B에서 `build.asis_java_home`이 설정되어 있을 때만 돈다. 시작점 A와 C는 서버 JDK로 빌드하고 `state.jdk`는
None이다. 고른 JDK는 상태에 저장되고, 조치 전 빌드와 모든 수정본 빌드가 같은 JDK를 쓴다. 조치 전 빌드가 올린 그대로의 JDK에서
끝까지 돌고 실패했을 때만 서버 JDK로 한 번 더 빌드한다(5절).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `choose` | `sbmig/remediations/jdk.py` | 설정한 JDK를 쓸 수 없거나 프로젝트 Java 수준이 그 JDK보다 높으면 서버 JDK, 아니면 설정한 JDK를 고른다. 예외를 던지지 않는다. |
| 1.1 | `project_level` | `sbmig/remediations/jdk.py` | 올린 pom에서 Java 수준(메이저)을 읽는다. 선언이 없으면 None이다. |
| 1.2 | `server_major` | `sbmig/remediations/jdk.py` | 서버 JDK의 메이저 버전을 돌려준다. |
| 2 | `_Holder.apply_jdk` | `sbmig/remediations/graph.py` | 그래프가 시작할 때 저장된 JDK 폴더를 Maven 게이트웨이에 알린다. |
| 2.1 | `ServerMaven.use_java_home` | `sbmig/remediations/maven.py` | 이후 모든 Maven 호출이 쓸 JDK 폴더를 정한다. 빈 값이면 서버 JDK다. |
| 3 | `_stored_jdk_unusable` | `sbmig/remediations/graph.py` | 재개할 때 저장된 JDK를 다시 확인한다. 못 쓰면 다른 JDK로 바꾸지 않고 FAILED `not_ready`로 끝내고 보고서를 쓴다. |
| 3.1 | `record_problem` | `sbmig/remediations/jdk.py` | 저장된 JDK 기록의 모양이 맞는지 본다. |
| 3.2 | `recheck` | `sbmig/remediations/jdk.py` | 저장된 기록의 폴더가 없으면(서버 JDK) 통과다. 있으면 그 폴더와 `bin/javac`(Windows는 `javac.exe`)가 있고, 메이저를 읽을 수 있으면 저장된 값과 같고, 그 JDK로 Maven이 시작되는지 본다. |
| 4 | `build_cfg` | `sbmig/remediations/jdk.py` | 수정 루프가 쓸 설정을 이 실행의 JDK로 바꾼 사본을 돌려준다. |
| 5 | `remediation_scope_facts` | `sbmig/remediations/jdk.py` | 수정 루프 프롬프트의 "Scope of this run" 줄(Java 수준, 빌드 JDK, 올린 버전, 고쳐도 되는 것)을 만든다. |

읽는 것 / 쓰는 것: `state.jdk`(`BuildJdk`: `major`, `home`, `source`, `level`, `server_major`, `asis_major`, `why`, `tried`),
저널 `remediation_jdk`, `remediation_jdk_fallback`, `remediation_jdk_fallback_done`, `remediation_jdk_no_verdict`,
`remediation_jdk_unusable`.

멈추거나 실패하는 경우: 재개 때 JDK를 못 쓰면 FAILED `not_ready`(메시지 "the JDK this run builds with … can no longer be used").
보고서와 화면에는 JDK 폴더 경로와 설정 이름이 나가지 않는다(`public_view`).

## 5. 그래프 실행과 노드 경계

언제 도는지: 세 시작점 모두 `run_remediation`으로 그래프를 돈다. 재개도 같은 함수로 `state.next_node`부터 다시 돈다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `run_remediation` | `sbmig/remediations/graph.py` | 결과 ZIP 교체 흔적을 먼저 맞추고, 끝 상태면 정리만 하고, 아니면 그래프를 만들어 돈다. 재귀 한도는 100 + 20 × `max_rounds`다. |
| 1.1 | `recover_delivery` | `sbmig/remediations/graph.py` | `delivery/.result.next.json`이 남았으면 교체를 마저 끝내거나(새 ZIP이 이미 자리에 있음) 되돌린다. 임시 파일을 지운다. |
| 1.2 | `repair_final` | `sbmig/remediations/graph.py` | 끝 상태면 `recover_delivery`와 `write_pending_report`만 한다. 상태, 사유, 메시지는 그대로다. |
| 1.3 | `_recover_accepted` | `sbmig/remediations/graph.py` | `accepted/` 교체(이름 바꾸기 두 번) 사이에 끊겼으면 `accepted.new`나 `accepted.old`로 되살린다. |
| 1.4 | `_stored_jdk_unusable` | `sbmig/remediations/graph.py` | 4절. |
| 2 | `build_graph` | `sbmig/remediations/graph.py` | `START → route`, `route`에서 조건부로 아무 노드, 노드마다 조건부로 아무 노드나 END로 가는 그래프를 만든다. 다음 노드는 노드 함수가 돌려준 이름이다. |
| 2.1 | `build_graph` | `sbmig/remediations/graph.py` | 안쪽 `route`는 `state.next_node`가 알려진 노드면 그리로, 모르는 값이면 `baseline_build`로, 끝 상태면 END로 보낸다. |
| 3 | `_wrap` | `sbmig/remediations/graph.py` | 모든 노드를 감싼다. 중지 확인, RUNNING 저장과 `node_start`, 노드 실행, `node_end`와 `next_node` 저장 순이다. |
| 3.1 | `_Holder.halt` | `sbmig/remediations/graph.py` | 중지 요청이면 STOPPED `stop_requested`로 멈춘다(`stopped`). 보고서는 쓰지 않는다. |
| 3.2 | `_Holder.finish` | `sbmig/remediations/graph.py` | 끝 상태를 정하고 `report`를 다음 노드로 돌려준다. 조치 전 빌드 실패를 견딘 실행은 사유를 다시 고른다(19절). |
| 3.3 | `scrub_message` | `sbmig/remediations/graph.py` | 예외 문장에서 비밀 값, URL 계정 정보, 실행 폴더 절대 경로를 지운다. |
| 3.4 | `_Holder.save` | `sbmig/remediations/graph.py` | `updated`를 찍고 `state.json`을 통째로 바꿔 쓴다. |

노드 사이의 간선(코드 그대로): 노드 함수가 다음 노드 이름을 돌려주면 `_wrap`이 `state.next_node`에 넣고 저장한 뒤 그 노드로 간다.
노드 함수가 None을 돌려주면(대기 상태로 멈춤) END로 간다. 예외가 나면 `NotReady`는 그 코드로, `DeliveryNotWritten`과
`DeliveryRecordNotWritten`은 `internal_error`로, `ScanSourceChanged`는 `zip_hash_mismatch`로, 그 밖은 `internal_error`로
FAILED를 정하고 `report`로 간다. `report` 노드는 실패해도 다시 `report`로 가지 않고 늘 END로 간다.

읽는 것 / 쓰는 것: `state.json`(노드 경계마다), `journal.jsonl`의 `node_start`, `node_end`, `stopped`.

멈추거나 실패하는 경우: 중지는 노드 사이, 빌드 직전, IVAS 조회 중, 수정 루프의 시도 사이(LLM 요청 앞)에서 본다. Maven 빌드 도중에는 끊지 않는다.

## 6. `baseline_build`: 조치 전 빌드

언제 도는지: 늘 첫 노드다. 재개하면 `next_node`가 이 노드일 때만 다시 돈다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_baseline_build` | `sbmig/remediations/graph.py` | 준비, 실행 경계, 복사, 빌드를 차례로 한다. 통과하면 `baseline_scan`이다. |
| 1.1 | `ServerMaven.readiness` | `sbmig/remediations/maven.py` | `build.mvn`이 `mvnw`가 아닌지, Maven이 도는지, JDK가 `build.require_java_major`(기본 21)인지, 쓸 수 없는 `build.extra_args`가 없는지, settings.xml이 있고 읽히는지, 승인된 저장소 호스트가 있는지 본다. 문제가 있으면 FAILED `not_ready`다. |
| 1.2 | `check_boundary` | `sbmig/remediations/intake.py` | 실행하지 않고 `.mvn/` 설정, `mvnw`, 승인 안 된 저장소, 링크, 읽을 수 없는 pom을 찾는다. 빌드 대상에서 모듈이나 부모로 닿지 않는 읽을 수 없는 pom은 `ignore`로 적고 넘어간다. `refuse`가 하나라도 있으면 FAILED `execution_boundary_refused`다. |
| 1.3 | `copy_tree` | `sbmig/remediations/intake.py` | `accepted/`의 manifest 파일만 `baseline/tree/`로 복사한다. `accepted/`에 `target/`이 생기지 않게 하려는 것이다. |
| 1.4 | `ServerMaven.package` | `sbmig/remediations/maven.py` | 빌드 대상마다 `mvn clean package -Dmaven.test.skip=true`를 돈다. 종료 코드 0과 BUILD SUCCESS가 함께 있어야 통과다. 첫 실패에서 멈춘다. |
| 1.4.1 | `ServerMaven.target_runs` | `sbmig/remediations/maven.py` | 대상이 없으면 루트에서 한 번, 루트 `<modules>`에 있으면 `-pl <대상> -am`, 그 밖은 그 폴더에서 돈다. 이관과 같은 규칙이다. |
| 1.4.2 | `ServerMaven._run_with_update_retry` | `sbmig/remediations/maven.py` | 캐시된 다운로드 실패면 `-U`를 붙여 한 번 더 돈다(`remediation_negative_cache_retry`). |
| 1.4.3 | `ServerMaven._check_project_mvn` | `sbmig/remediations/maven.py` | 프로젝트에 `.mvn` 설정이 있으면 `maven_project_config`를 남긴다. |
| 1.5 | `_Holder.build_outcome` | `sbmig/remediations/graph.py` | 로그 경로를 실행 폴더 기준으로 바꾸고 요약에서 비밀 값과 서버 경로를 가린다. |
| 1.6 | `_asis_without_verdict` | `sbmig/remediations/graph.py` | 올린 그대로의 JDK 빌드가 결론 없이(시간 초과 등) 끝났으면 다른 JDK를 시도하지 않고 FAILED로 끝낸다. |
| 1.7 | `_record_asis_attempt` | `sbmig/remediations/graph.py` | 그 JDK 빌드가 끝까지 돌고 실패했으면 시도를 기록하고 서버 JDK로 바꿔 바로 저장한다. |
| 1.8 | `_baseline_on_server_jdk` | `sbmig/remediations/graph.py` | 서버 JDK로 한 번 더 빌드한다. 로그는 `baseline/build-jdk<N>.log`다. 재개해서 올린 그대로의 JDK 시도가 이미 기록돼 있으면 첫 빌드 없이 이 빌드만 한다(복사본을 새로 만들지 않는다). |
| 1.9 | `build_errors` | `sbmig/remediations/maven.py` | 실패를 견디는 실행이면 실패한 로그의 서로 다른 오류 수를 세어 `remediation_baseline_failed`에 남긴다. |
| 1.10 | `_both_jdks_failed` | `sbmig/remediations/graph.py` | 두 JDK 모두 실패했을 때 JDK마다 첫 오류를 붙인 메시지를 만든다. |

읽는 것 / 쓰는 것: `accepted/`, `baseline/tree/`, `baseline/build.log`(대상이 여럿이면 `build-<대상>.log`), `state.boundary`,
`state.baseline_build`, `state.jdk.tried`.

멈추거나 실패하는 경우: FAILED `not_ready`, FAILED `execution_boundary_refused`(`unparsable_pom`이면 경로 뒤에 이유가 붙는다), FAILED
`baseline_build_failed`, 빌드 중 중지면 STOPPED. `state.baseline_tolerated`(시작점 A의 사내 프레임워크 실행)이면 끝까지 돌고 실패한
빌드만 기록하고 `baseline_scan`으로 간다. 시간 초과나 실행 실패는 비교할 로그가 없어 견디지 않는다. 시작점 A에서 이관 빌드는
통과했는데 여기서 실패하면 `_baseline_outcome`이 메시지 앞에 두 로그를 비교하라는 문장을 붙인다.

## 7. `baseline_scan`: 조치 전 IVAS 검사

언제 도는지: 조치 전 빌드가 통과했거나 실패를 견딘 뒤다. 올릴 ZIP은 접수가 빌드 산출물을 뺐으면 `accepted/`를 묶은
`original/scan-source.zip`, 아니면 올린 원본 `original/source.zip`이다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_baseline_scan` | `sbmig/remediations/graph.py` | 올릴 ZIP의 sha256을 확인하고 검사해서 조치 대상이 있으면 `inventory`, 없으면 원본을 결과 ZIP으로 두고 `evaluate`로 간다. |
| 1.1 | `_Holder.scan_source` | `sbmig/remediations/graph.py` | 올릴 ZIP과 sha256을 정한다. 검사용 ZIP을 처음 만들면 sha256을 `state.scan_source_sha256`에 저장하고 `scan_source_made`를 남긴다. 다시 만든 ZIP의 sha256이 다르면 `ScanSourceChanged`다. |
| 1.1.1 | `freeze_delivery` | `sbmig/remediations/intake.py` | manifest 파일만 정렬, 고정 시각, 고정 권한으로 묶는다. 같은 입력이면 같은 바이트다. |
| 1.2 | `_stored_baseline` | `sbmig/remediations/graph.py` | 같은 sha256의 완전한 검사가 이미 저장돼 있으면 다시 올리지 않는다(`baseline_scan_reused`). |
| 1.3 | `_Holder.scan` | `sbmig/remediations/graph.py` | 업로드 안전 규칙을 지키며 검사 한 번을 돈다. 올리기 전 `pending_upload`, 접수되면 `pending_receipt`를 저장하고 끝나면 둘 다 지운다. |
| 1.3.1 | `run_scan` | `sbmig/remediations/ivas.py` | 업로드, 상태 조회, 요약, 모든 페이지, 요약 대조 순으로 검사한다. `IvasUploadUncertain`만 밖으로 던지고 다른 실패는 미완료 결과로 돌려준다. |
| 1.3.1.1 | `IvasHttpClient.upload` | `sbmig/remediations/ivas.py` | ZIP을 한 번만 올린다. 재시도하지 않는다. 결과를 모르면 `IvasUploadUncertain`이다. |
| 1.3.1.2 | `IvasHttpClient.status` | `sbmig/remediations/ivas.py` | 분석 상태 코드를 그대로 돌려준다. `ivas_poll_seconds`마다 `ivas_analysis_timeout_minutes`까지 조회한다. |
| 1.3.1.3 | `IvasHttpClient.summary` | `sbmig/remediations/ivas.py` | 검사 요약의 범주별 개수를 읽는다. |
| 1.3.1.4 | `_all_pages` | `sbmig/remediations/ivas.py` | 라이브러리, SW, 파일 컴포넌트, 매칭 파일 목록을 마지막 쪽까지 읽는다. |
| 1.3.1.5 | `_library_findings` | `sbmig/remediations/ivas.py` | 같은 키로 여러 번 온 라이브러리 행을 취약점 하나로 합친다. |
| 1.3.1.6 | `_reconcile` | `sbmig/remediations/ivas.py` | 요약 개수와 상세 페이지를 대조한다(`ivas_summary_check`: `exact` 또는 `nonzero`). 다르면 `summary_mismatch`다. 상세 목록을 읽지 않는 범주의 건수는 `unhandled_categories`가 `report`면 `ScanResult.unhandled`에 담고 메모만 남긴다. `incomplete`면 `summary_mismatch`다. |
| 1.3.2 | `count_view` | `sbmig/remediations/ivas.py` | 저장한 검사를 지금 `file_components` 설정으로 본다. `count`면 파일 목록을 다 못 읽은 검사를 미완료로 본다. |
| 1.4 | `_Holder.split` | `sbmig/remediations/graph.py` | 검사 결과를 조치 대상과 `ignore_actions` 제외 항목으로 나눈다. `report` 모드의 파일 컴포넌트는 둘 다에서 빠진다. 모르는 조치 코드는 조치 대상이고 `ivas_action_unknown`을 남긴다. |
| 1.5 | `_Holder.deliver_original` | `sbmig/remediations/graph.py` | 조치 대상이 없으면 검사한 ZIP 그대로를 라운드 0의 결과 ZIP으로 두고 `final_scan`을 조치 전 검사로 정한다. |
| 1.5.1 | `_Holder.install_delivery` | `sbmig/remediations/graph.py` | 결과 ZIP 교체의 유일한 길이다(17절). |

읽는 것 / 쓰는 것: `scans/baseline.json`, `state.baseline_scan`, `state.pending_upload`, `state.pending_receipt`, 저널
`scan_receipt`, `scan_resume`, `upload_uncertain`, `scan_stopped`, `scan_done`, `file_findings_reported`, `ivas_upload`,
`ivas_status`, `ivas_pages`, `ivas_unhandled_categories`, `ivas_scan_done`. IVAS 프로젝트 이름은 `ivas_project_name` 틀로 만든다(`graph.py`의 `ivas_project_name`, `ivas.py`의 `project_name`). 기본값은 입력한 프로젝트명과 날짜이고, 조치 전 검사와 다시 검사가 같은 이름으로 올라간다.

멈추거나 실패하는 경우:
- 업로드를 보냈는데 결과를 모르면 AWAITING_CONFIRMATION `upload_uncertain`이다. 자동으로 다시 올리지 않는다(21.2절, 21.3절).
- 검사 중 중지는 STOPPED다. 원격 분석은 취소하지 않고, 접수 정보가 있으면 재개 때 다시 올리지 않고 이어서 조회한다.
- 끝나지 않은 검사는 0건이 아니다. INCOMPLETE `scan_incomplete`(사유는 `incomplete_reasons`: `analysis_failed`,
  `analysis_timeout`, `page_missing`, `total_mismatch`, `duplicate_result`, `summary_mismatch`, `unsupported_sw`, `http_error`,
  `id_mismatch` 등).
- 원본이나 검사한 ZIP의 sha256이 다르면 FAILED `zip_hash_mismatch`다.

## 8. `inventory`: 어떤 pom이 그 버전을 정하나

언제 도는지: 라운드마다 처음 도는 노드다. 첫 라운드는 조치 전 검사로, 다음 라운드는 앞 라운드의 재검사로 계획한다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_inventory` | `sbmig/remediations/graph.py` | 해석, 검사 읽기, 인벤토리를 만들고 `plan`으로 간다. |
| 1.1 | `_Holder.before_tree` | `sbmig/remediations/graph.py` | 비교 기준 트리를 고른다. 앞에서 확정한 마지막 수정본, 없으면 `baseline/tree/`다. |
| 1.2 | `ServerMaven.resolve` | `sbmig/remediations/maven.py` | 대상마다 `dependency:tree`로 모듈별 실제 의존성과 선언된 플러그인을 읽는다. 못 읽은 모듈이 있으면 `complete=False`다. |
| 1.3 | `_Holder.load_scan` | `sbmig/remediations/graph.py` | 계획할 검사(`final_scan`, 없으면 `baseline_scan`)를 읽는다. |
| 1.4 | `_Holder.split` | `sbmig/remediations/graph.py` | 조치 대상만 넘긴다. |
| 1.5 | `inhouse_keys` | `sbmig/remediations/inhouse.py` | 설정의 사내 아티팩트 g:a와 그 묶음(`mandatory`, `optional`, `parents`, `framework`)을 만든다. |
| 1.6 | `build_inventory` | `sbmig/remediations/inventory.py` | 취약점마다 해석 결과와 g:a, 버전을 맞추고 모듈마다 출처를 정한다. 항목은 Maven 표기를 쓰고 IVAS 표기가 다르면 `reported_*`에 남긴다. 라이브러리가 아닌 항목과 g:a가 아닌 식별자는 트리 안 파일이면 `vendored`, 아니면 `unmapped`, 파일 컴포넌트(`count` 모드)는 `vendored`다. |
| 1.6.1 | `_matching_gas` | `sbmig/remediations/inventory.py` | IVAS 표기에 맞는 Maven g:a를 찾는다. 정확히 같은 것을 먼저, 없을 때만 대소문자를 무시한다. |
| 1.6.2 | `_classify` | `sbmig/remediations/inventory.py` | 모듈 하나의 출처를 정한다: `direct_literal`, `direct_property`, `own_management`, `parent_managed`, `bom_managed`, `transitive`. 선언을 고쳐도 Maven이 쓰는 버전이 바뀐다고 할 수 없으면(꺼진 프로필에만 있음, 한 `<dependencies>`에 두 번 선언, 버전 글자를 한 줄에서 찾지 못함, 해석과 다른 값, 식이나 내장 property) `unmapped`다. 버전이 프로젝트 밖에서 정해지면 `_external`이 정한다. |
| 1.6.2.1 | `_external` | `sbmig/remediations/inventory.py` | 프로젝트 밖에서 관리되는 버전이 외부 부모인지, import한 BOM인지, 알 수 없는지(`unmapped`) 정한다. |
| 1.6.4 | `inhouse_on_path` | `sbmig/remediations/inhouse.py` | 의존 경로에 사내 아티팩트가 있는지 본다. |
| 1.6.5 | `_split_inhouse` | `sbmig/remediations/inventory.py` | 사내 아티팩트를 거친 모듈과 아닌 모듈을 다른 항목으로 나눈다. |
| 1.6.6 | `_unresolved` | `sbmig/remediations/inventory.py` | 해석 결과에 없는 라이브러리를 `plugin`, `vendored`, `unmapped` 순으로 분류한다. |
| 1.6.7 | `split_patched_versions` | `sbmig/remediations/inventory.py` | IVAS 패치 버전 글자("2.12.7.1, 2.13.4.2")를 대안 목록으로 나눈다. 취약점끼리는 AND, 한 취약점 안은 OR다. |
| 1.7 | `_Holder.round_state` | `sbmig/remediations/graph.py` | 라운드 기록(`RoundState`)을 만든다. |

읽는 것 / 쓰는 것: `rounds/<r>/before.json`(해석 결과), `rounds/<r>/inventory.json`(항목별 `origin`, `location`, `reason`,
`sources`, `roots`). 맨 위 pom이 없는 트리는 해석 결과의 `roots`(빌드 대상)를 인벤토리와 계획이 같이 쓴다.

멈추거나 실패하는 경우: 해석이 불완전하면 INCOMPLETE `manual_review`("Maven resolution incomplete"), 검사가 없거나 미완료면
INCOMPLETE `scan_incomplete`, 인벤토리가 불완전하면 INCOMPLETE `manual_review`("inventory incomplete")다.

## 9. `plan`: 제안과 잔여 만들기

언제 도는지: `inventory` 다음이다. 같은 라운드의 계획이 있고 트리 해시와 정책 해시가 같으면 다시 만들지 않는다(`plan_reused`).

### 9.1 계획 노드

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_plan` | `sbmig/remediations/graph.py` | 해시를 비교해 계획을 다시 쓸지 정하고, 계획을 쓰고, 잔여를 상태에 합친다. 적용할 제안이 없으면 `evaluate`, 있으면 `apply`다. |
| 1.1 | `tree_hash` | `sbmig/remediations/intake.py` | `accepted/`의 manifest 파일만으로 트리 해시를 만든다. |
| 1.2 | `_current_policy_hash` | `sbmig/remediations/graph.py` | 지금 정책 해시를 구한다. 상태의 값과 다르면 `policy_changed`를 남기고 새 계획을 만든다. |
| 1.3 | `_ineffective_key` | `sbmig/remediations/graph.py` | 앞 라운드에서 효과가 없어 뺀 override를 (g:a, 목표, 변종, pom) 키로 바꿔 `rejected`에 넣는다. |
| 1.4 | `planner_taken_back` | `sbmig/remediations/graph.py` | 앞 라운드에서 빌드를 깨뜨려 되돌린 힌트 없는 버전을 `rejected`에 넣는 키의 첫 값이다. |
| 1.5 | `plan_round` | `sbmig/remediations/planner.py` | 9.2절. 낡은 계획은 `rounds/<r>/plan.stale.json`으로 두고 새로 만든다(`plan_stale`). |
| 1.6 | `_not_again` | `sbmig/remediations/graph.py` | 앞 라운드에서 다른 아티팩트를 남겨 되돌린 (g:a, 목표)의 제안을 `strands_artifact_skipped`로 바꾸고 앞의 잔여를 같은 항목으로 다시 넣는다(`strands_artifact_not_again`). 앞 잔여는 `facts.put_back`(제안 id)으로 찾는다. |
| 1.7 | `_merge_residuals` | `sbmig/remediations/graph.py` | 잔여를 (g:a, 버전, 사유, `put_back`)마다 하나로 합친다. 모듈, 사내 아티팩트, 출처를 합친다. |
| 1.8 | `_Holder.deliver_original` | `sbmig/remediations/graph.py` | 적용할 것이 없고 결과 ZIP도 아직 없으면 원본을 결과 ZIP으로 둔다. |

### 9.2 항목마다 제안 만들기

`plan_round`는 인벤토리 항목마다 `_change_for`를 부르고, 같은 pom 줄의 변경과 같은 관리 키의 override를 합친 뒤 제안을 만든다.
제안은 모두 decision `auto`이고 id는 `p-<round>-<n>`이다. 입력이 같으면 결과도 같다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `plan_round` | `sbmig/remediations/planner.py` | 인벤토리가 불완전하면 아무것도 제안하지 않고 모두 `inventory_incomplete` 잔여로 둔다. 앞 라운드에서 빌드를 깨뜨려 되돌린 힌트 없는 버전은 `manual_review` 잔여(`no_hint_broke_build`)로 둔다. |
| 1.1 | `RepositoryVersionSource.begin_plan` | `sbmig/remediations/planner.py` | 계획마다 저장소 직접 확인 횟수를 다시 센다(라이브러리마다 3번, 계획마다 30번). |
| 2 | `_change_for_one` | `sbmig/remediations/planner.py` | 항목 하나를 변경이나 잔여로 바꾼다. `plugin`, `vendored`, `unmapped`는 `manual_review`, `policy.deny`는 `policy_denied`다. |
| 2.1 | `_inhouse_residual` | `sbmig/remediations/planner.py` | 사내 아티팩트 자체이거나 그것을 거쳐 들어왔으면 `inhouse_artifact` 잔여다. 사내 아티팩트는 제안하지 않는다. |
| 2.2 | `_managed_change` | `sbmig/remediations/planner.py` | 부모나 BOM이 관리하는 버전은 그 부모나 BOM이 `policy.pins`에 있을 때만 `parent_version` / `bom_version` 제안을 만든다. pin이 없으면 None이고 override로 간다. |
| 2.3 | `_stale` | `sbmig/remediations/planner.py` | 인벤토리가 가리킨 줄에 그 버전 글자가 정확히 한 번 있는지 본다. 아니면 `stale_location`이다. |
| 2.4 | `_choose_target` | `sbmig/remediations/planner.py` | 9.3절. 고르지 못하면 그 사유의 잔여다. |
| 2.5 | `_property_others` | `sbmig/remediations/planner.py` | 힌트 없이 고른 버전이면, 그 버전 property를 다른 아티팩트도 쓸 때 바꾸지 않는다(`no_hint_shared`, 잔여 사유 `manual_review`). |
| 2.6 | `_shared_property_problem` | `sbmig/remediations/planner.py` | property를 같이 쓰는 다른 아티팩트에 목표 버전이 저장소나 pin에 없으면 바꾸지 않는다(잔여 사유 `manual_review`). |
| 2.6.1 | `_property_users` | `sbmig/remediations/planner.py` | 그 property를 버전으로 쓰는 dependency, plugin, extension을 찾는다. property로 정의된 다른 property도 몇 단계든 따라간다. |
| 3 | `_override_change` | `sbmig/remediations/planner.py` | `transitive`와 pin 없는 부모 / BOM 관리 버전을 `<dependencyManagement>` 항목으로 고친다. 관리 키(형식, classifier)마다 제안 하나다. |
| 3.1 | `_override_keys` | `sbmig/remediations/planner.py` | 항목의 관리 키 목록을 만든다. 일반 jar는 빈 글자다. |
| 3.2 | `_override_places` | `sbmig/remediations/planner.py` | 넣을 기준 pom을 정한다. 맨 위 pom이 있으면 그 하나, 없으면 빌드 대상마다 그 대상의 최상위 pom이다. |
| 3.2.1 | `_place_target` | `sbmig/remediations/planner.py` | 모듈이 여러 대상에 닿으면 모듈의 부모 체인에 있는 대상을 먼저 고른다. |
| 3.3 | `_override_ready` | `sbmig/remediations/planner.py` | 기준 pom을 상속하지 않는 모듈은 자기 pom에 넣는다(`remediation.module_overrides`). 버전과 함께 직접 선언된 모듈은 잔여다. |
| 3.3.1 | `_module_targets` | `sbmig/remediations/planner.py` | 모듈을 기준 pom 상속, 기준 밖(대상 pom 목록), pom 못 읽음으로 나눈다. |
| 3.3.2 | `_existing_entry_change` | `sbmig/remediations/planner.py` | 그 pom에 같은 관리 키의 항목이 이미 있으면 새로 넣지 않고 그 항목의 버전 글자를 바꾼다. 아니면 잔여다. |
| 3.4 | `locate_override` | `sbmig/remediations/apply.py` | 넣을 줄을 찾는다. `</dependencies>` 앞, 절이 없으면 최상위 `<dependencies>`, `<build>`, `</project>` 중 처음 줄 앞에 절 전체다. |
| 4 | `_merge` | `sbmig/remediations/planner.py` | 같은 pom 줄의 변경을 합친다. 목표는 가장 높은 힌트 기반 목표이고, 힌트 없이 고른 목표는 그 선택에 끼지 않는다. |
| 5 | `_was_ineffective` | `sbmig/remediations/planner.py` | 이 실행에서 효과가 없었던 같은 override면 다시 제안하지 않고 잔여로 둔다. |
| 6 | `render_diff` | `sbmig/remediations/apply.py` | 제안 하나의 통합 diff를 만든다. 실패하면 `stale_location` 잔여다. |
| 7 | `Proposal.compute_hash` | `sbmig/remediations/models.py` | g:a, 버전, 종류, 위험 표시, edit, diff로 제안 해시를 만든다. decision과 모듈은 넣지 않는다. |

제안 종류(`kind`): `direct_version`, `property_version`, `own_management_version`, `managed_override`, `parent_version`,
`bom_version`. 위험 표시(`risks`)는 판단에 쓰지 않고 보고서의 「주의」 칸과 할 일에만 쓴다: `major`, `parent`, `bom`,
`managed_override`, `partial`(모든 힌트를 만족하지 못함), `no_hint`(힌트 없이 고름).

### 9.3 목표 버전 고르기

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_choose_target` | `sbmig/remediations/planner.py` | 순서는 다음과 같다. pin, 모든 힌트를 만족하는 가장 낮은 버전(같은 메이저 먼저, 더 높은 메이저는 `allow_major`이고 힌트가 그 메이저를 가리킬 때만), 가장 많은 취약점을 고치는 가장 낮은 버전, 힌트가 없을 때의 최신 릴리스. |
| 1.1 | `RepositoryVersionSource.versions` | `sbmig/remediations/planner.py` | 승인된 모든 저장소 호스트의 버전 목록을 합친다. 승인 안 된 호스트에만 있는 버전은 후보가 아니다. |
| 1.2 | `_probe_hints` | `sbmig/remediations/planner.py` | 목록에 없는 힌트 버전은 "저장소에 없다"고 하기 전에 직접 확인한다. |
| 1.2.1 | `RepositoryVersionSource.confirm` | `sbmig/remediations/planner.py` | 승인된 저장소마다 그 버전의 pom을 받아 본다. |
| 1.3 | `_usable` | `sbmig/remediations/planner.py` | 현재 이하, 현재 버전이 날짜형이 아닐 때의 날짜형 번호, `deny_versions`, 사전 릴리스(`allow_prerelease` 거짓)를 뺀다. |
| 1.4 | `_fixes` | `sbmig/remediations/planner.py` | 후보가 취약점 하나의 힌트 묶음을 만족하는지 본다(가장 높은 대안 이상, 또는 그 대안의 major.minor 줄에서 그 대안 이상). |
| 1.5 | `_first_with_evidence` | `sbmig/remediations/planner.py` | 근거가 있는 첫 후보를 고른다. 근거는 `policy:pins`나 `repository:<호스트>`뿐이다. |
| 1.5.1 | `RepositoryVersionSource.evidence` | `sbmig/remediations/planner.py` | 그 버전을 준 승인된 호스트를 근거 글자로 돌려준다. |
| 1.6 | `_cover` | `sbmig/remediations/planner.py` | 모두를 만족하는 버전이 없을 때 버전마다 고치는 취약점 수를 센다. 고른 제안은 `partial`과 `uncovered`를 가진다. |
| 1.7 | `_no_hint_choice` | `sbmig/remediations/planner.py` | 힌트가 없거나 버전 글자가 아니면 `policy.no_hint_target`(`same_major` 기본, `latest`, `off`)대로 최신 릴리스를 고른다. `latest`는 `policy.allow_major`일 때만 전체에서, 아니면 지금 메이저에서 고른다. 한정어(`-jre` 등)가 같은 버전만 본다. 위험 `no_hint`가 붙는다. |
| 1.7.1 | `_qualifier` | `sbmig/remediations/planner.py` | 버전의 한정어를 읽는다. 빌드 번호와 사전 릴리스 표시는 한정어가 아니다. |
| 1.7.2 | `_not_eligible` | `sbmig/remediations/planner.py` | 새 릴리스를 고르지 못한 까닭(다른 메이저, 다른 한정어, 사전 릴리스, 날짜형, deny)을 쓴다. |
| 1.8 | `_missing_words` | `sbmig/remediations/planner.py` | 힌트 버전이 목록에 없을 때 문장을 만든다. 저장소를 하나라도 못 읽었으면 "없다"가 아니라 "확인하지 못했다"고 쓴다. |
| 1.9 | `_newest_release` | `sbmig/remediations/planner.py` | 저장소 목록의 가장 새 릴리스를 구한다(사전 릴리스와 날짜형 제외). 잔여의 `facts.newest`에 쓴다. |

고르지 못한 잔여의 `facts.why`: `pin`, `no_hint_off`, `hint_not_plain`, `dated`, `meets_hint`(지금 버전이 이미 힌트를 만족:
`manual_review`), `only_major`, `major_not_hinted`, `no_evidence`, `no_approved_host`, `repo_short`, `no_hint_not_eligible`,
`no_hint_nothing_newer`. 사유 코드는 `meets_hint`만 `manual_review`이고 나머지는 `no_candidate_version`이다.

읽는 것 / 쓰는 것: `rounds/<r>/plan.json`(제안과 잔여), `rounds/<r>/plan.stale.json`, `state.residuals`, `RoundState.plan`, 저널
`plan_written`, `plan_reused`, `plan_stale`, `policy_changed`, `policy_hash_differs`, `strands_artifact_not_again`.

멈추거나 실패하는 경우: 이 노드는 실패로 끝내지 않는다. 적용할 제안이 없으면 `evaluate`로 가고, 거기서 잔여가 사유가 된다.

## 10. `apply`: 수정본 만들기

언제 도는지: 계획에 적용할 제안이 있을 때, 그리고 `build` 노드가 수정본을 다시 만들라고 돌려보낼 때다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_apply` | `sbmig/remediations/graph.py` | 수정본을 `accepted/`에서 새로 복사해 제안을 적용하고 검사한 뒤 완성 증명을 쓰고 `build`로 간다. |
| 1.1 | `_reconcile_trials` | `sbmig/remediations/graph.py` | 되돌려 보던 중에 멈춘 라운드면 계획의 decision을 저장된 상태에 맞춘다(11절). |
| 1.2 | `_Holder.unmark_candidate` | `sbmig/remediations/graph.py` | 수정본을 지우기 전에 완성 표시 `candidate.ready.json`을 지운다. |
| 1.3 | `copy_tree` | `sbmig/remediations/intake.py` | `accepted/`의 manifest 파일을 `rounds/<r>/candidate/`로 복사한다. |
| 1.4 | `apply_proposals` | `sbmig/remediations/apply.py` | 제안을 id 순으로 시험 적용해 보고 문제 있는 제안은 통째로 건너뛴다(`skipped`). 한 pom의 변경은 원래 줄 번호 기준으로 한 번에 쓰고 인코딩, BOM, 줄 끝을 그대로 둔다. |
| 1.5 | `_inventory_items` | `sbmig/remediations/graph.py` | 건너뛴 제안을 `manual_review` 잔여로 만들 때 출처와 IVAS 표기를 인벤토리에서 가져온다. |
| 1.6 | `verify_text_only` | `sbmig/remediations/apply.py` | 계획한 만큼만 바뀌었는지 본다. 다른 파일은 바이트가 같고, 바뀐 pom은 원본에 계획한 변경을 적용한 바이트와 같고, XML 구조는 넣은 override 요소만큼만 는다. |
| 1.7 | `_store_applied` | `sbmig/remediations/graph.py` | 제안이 고친 파일의 적용 직후 바이트를 `rounds/<r>/applied/`에 둔다. |
| 1.8 | `_write_expected` | `sbmig/remediations/graph.py` | `rounds/<r>/expected.json`(manifest 경로마다 크기, sha256, 실행 비트)을 쓴다. |
| 1.8.1 | `_accepted_table` | `sbmig/remediations/graph.py` | `accepted/`의 표를 앞 라운드의 표나 manifest에서 다시 쓰고, 맞는 것이 없을 때만 `accepted/`를 한 번 해시한다. |
| 1.9 | `_Holder.mark_candidate` | `sbmig/remediations/graph.py` | 완성 표시에 적용한 제안 id와 `expected.json`의 sha256을 쓴다. |

읽는 것 / 쓰는 것: `rounds/<r>/candidate/`, `candidate.patch`, `apply.json`, `applied/`, `expected.json`, `candidate.ready.json`,
`RoundState.applied`.

멈추거나 실패하는 경우: 적용된 제안이 하나도 없으면 결과 ZIP이 아직 없을 때 원본을 결과 ZIP으로 두고 `evaluate`로 간다. 글자 밖 변경이나 프로젝트 폴더 밖 파일 차이는 FAILED
`text_only_violation`이고, 이 수정본은 어떤 설정에서도 결과 ZIP에 넣지 않는다(`_Holder.discard_candidate`).

## 11. `build` 노드 입구와 첫 수정본 빌드

언제 도는지: `apply` 다음이다. 재개하면 여기서 앞선 진입이 남긴 흔적(끊긴 수정 루프, 되돌려 보던 제안, 완성 증명)을 먼저 본다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_build` | `sbmig/remediations/graph.py` | `_build_round`를 부르고, 수정본을 기대한 상태로 되돌리지 못하면(`CandidateNotRestored`) FAILED `internal_error`로 끝낸다. |
| 2 | `_build_round` | `sbmig/remediations/graph.py` | 입구 정리, 빌드(`_run_build`), 해석 검증, 확정 순이다. |
| 2.1 | `_settle_leftover_loop` | `sbmig/remediations/graph.py` | 끊긴 수정 루프 폴더가 남았으면 그 LLM 사용량을 먼저 기록한다(13절). |
| 2.2 | `_reconcile_trials` | `sbmig/remediations/graph.py` | 되돌려 보던 제안에 기록이 없으면 도움이 됐다고 보지 않고 다시 적용하도록 `apply`로 돌려보낸다. |
| 2.2.1 | `_count_restarts` | `sbmig/remediations/graph.py` | 그렇게 다시 적용한 것을 시도 기록에 센다. 같은 제안이 두 번이면 모두 함께 되돌리는 쪽으로 바꾼다(`strands_artifact_tries_over`). |
| 2.3 | `_Holder.vouch_problem` | `sbmig/remediations/graph.py` | 완성 표시, 같은 적용 목록, 수정본 폴더, `expected.json`의 sha256, `applied/` 파일이 모두 맞는지 본다. 하나라도 어긋나면 `candidate_rebuilt`(`why`)를 남기고 `apply`로 간다. |
| 3 | `_run_build` | `sbmig/remediations/graph.py` | 첫 빌드부터 되돌리기, 수정 루프, 확인 빌드까지 실패한 빌드를 다루는 순서 전체다. 라운드를 이어 가면 (빌드 결과, None), 여기서 끝내면 (None, 다음 노드)를 돌려준다. |
| 3.1 | `_package` | `sbmig/remediations/graph.py` | 수정본을 빌드하는 유일한 곳이다. 결과를 라운드에 먼저 기록하고 수정본을 기대한 바이트로 맞춘다. |
| 3.1.1 | `ServerMaven.package` | `sbmig/remediations/maven.py` | 6절과 같은 빌드다. |
| 3.1.2 | `_first_build_log` | `sbmig/remediations/graph.py` | 로그 이름을 정한다. 보통 `build.log`, 힌트 없는 버전을 되돌린 라운드는 `build-without-newest.log`, 다른 아티팩트 때문에 되돌린 라운드는 `build-put-back.log`다. |
| 3.1.3 | `_sync_candidate` | `sbmig/remediations/graph.py` | `expected.json`과 비교해 빌드가 지우거나 바꾼 manifest 파일을 되돌린다(`build_side_changes`, `manifest_files_restored`). 못 되돌리면 `candidate_sync_failed`를 남기고 `CandidateNotRestored`를 던진다. |
| 3.1.3.1 | `sync_tree_table` | `sbmig/remediations/intake.py` | 파일마다 크기와 sha256으로 비교하고 다른 것만 기대한 바이트로 덮어쓴다. 실행 비트도 맞춘다. |
| 3.2 | `_baseline_errors_only` | `sbmig/remediations/graph.py` | 조치 전 빌드 실패를 견디는 실행이면 실패한 수정본 빌드를 조치 전 빌드와 비교한다. 새 오류가 없으면 라운드를 이어 간다. |
| 3.2.1 | `compare_with_baseline` | `sbmig/remediations/maven.py` | 두 로그를 같은 파서로 읽고 (종류, 모듈, goal, 파일, 줄, L1) 키로 비교한다. 같은 대상, 같은 실패 모듈, 새 키 없음일 때만 같다. |
| 3.3 | `_settle_trial` | `sbmig/remediations/graph.py` | 첫 빌드가 통과하면 되돌려 보던 제안을 확정한다(12절). |

읽는 것 / 쓰는 것: `rounds/<r>/build.log`, `RoundState.build`, `build_changed`, `build_compare`, `build_tolerated`, 저널
`candidate_rebuilt`, `build_side_changes`, `manifest_files_restored`, `remediation_candidate_compared`.

멈추거나 실패하는 경우: 첫 빌드가 통과하거나 견딤 비교가 같다고 하면 15절로 간다. 실패하면 12절부터 차례로 다룬다. 수정본을 기대한
상태로 되돌리지 못하면 FAILED `internal_error`이고 이 라운드는 확정도 전달도 하지 않는다(앞 라운드의 검증된 결과 ZIP은 남는다).

## 12. 다른 아티팩트를 남긴 올림 되돌리기

언제 도는지: 첫 수정본 빌드가 실패했고, 실패한 빌드 대상의 로그가 Maven이 어떤 아티팩트를 찾지 못했다고 말할 때다. 수정 루프와
힌트 없는 버전 되돌리기보다 먼저 돈다. 예를 들어 Spring 속성을 따르는 `spring-jcl`을 7 버전으로 올리면 저장소에 그런 버전이
없어 빌드가 실패한다. 소스를 고쳐도 소용이 없으므로 그 올림을 되돌린다. 힌트 기반, pin, 힌트 없는 버전 모두 같다.

판정 규칙:
- 경우 `not_found`: 로그에 `Could not find artifact X:V`, `Failure to find X:V`, 캐시된 실패 `X:V was not found in …`가 있고, X는
  적용한 제안의 g:a가 아니고, V가 실패한 대상 안 제안 하나 이상의 목표 버전과 같을 때다. 전송 오류, 형식 `pom`인 아티팩트,
  제안 자기 아티팩트의 descriptor 실패, 풀리지 않는 부모 POM은 이 규칙이 아니다.
- 경우 `unmanaged`: 그런 것이 없고, 라운드가 그 대상에서 부모나 BOM을 올렸는데 로그에
  `'dependencies.dependency.version' for G:A is missing`이 있을 때다.
- 되돌릴 후보는 X와 groupId가 같은 제안(`same`)과 나머지(`rest`)다. 단계 1은 `same`만 되돌려 본다. 다시 빌드한 로그가 X:V를 더
  찾지 않으면 그것을 확정한다. 아니면 단계 2로 `same`을 다시 적용하고 `rest`를 되돌려 본다. 그래도 아니면 단계 3으로 둘 다 함께
  되돌린다. 한쪽만 있거나 시간이 모자라면 바로 마지막 단계다.
- 마지막 단계로 되돌린 아티팩트는 `open`에 남는다. 다음 빌드가 아직 그 아티팩트를 찾으면 되돌림이 아무것도 설명하지 못한 것이다.
  그때는 모두 다시 적용하고 그 아티팩트를 이 라운드에서 닫는다(`closed`). 그 뒤는 이 규칙이 없을 때처럼 실패한 수정본으로 간다.
- 상한: 아티팩트마다 결과를 본 시도 3번, 라운드의 아티팩트 수는 제안 수까지, 라운드의 단계 수는 4 × 제안 수 + 4, 제안마다 기록
  없는 재시작 1번, 호출 한 번의 반복 수도 4 × 제안 수 + 4다. 상한에 닿으면 `strands_artifact_bound`를 남긴다. 아티팩트마다의 시도 상한이고 그 아티팩트를 아직 마지막 단계로
  되돌리지 않았으면, 그것을 찾게 한 제안을 모두 함께 되돌리는 마지막 단계를 한 번 한다. 그 밖의 상한이면 바로 실패한 수정본으로 간다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_stranded` | `sbmig/remediations/graph.py` | 실패한 로그에서 첫 번째로 남은 아티팩트와 되돌릴 후보(`_Hit`)를 찾는다. 해당하지 않으면 None이다. |
| 1.1 | `_failed_target` | `sbmig/remediations/graph.py` | 대상이 여럿이면 요약의 "build target <t>:"에서 실패한 대상을 읽는다. 모르면 아무것도 되돌리지 않는다. |
| 1.2 | `_in_target` | `sbmig/remediations/graph.py` | 제안의 pom이나 모듈이 그 대상 폴더 안에 있는지 본다. |
| 1.3 | `parse_maven_log` | `sbmig/build/log_parser.py` | 이관의 Maven 로그 파서다. 오류마다 종류와 아티팩트 좌표를 준다. |
| 1.4 | `_not_found` | `sbmig/remediations/graph.py` | 로그가 그 좌표를 "찾지 못했다"고 말하는지 세 가지 모양으로 본다. |
| 1.5 | `_own_descriptor_failed` | `sbmig/remediations/graph.py` | 제안 자기 아티팩트의 descriptor를 못 읽은 실패는 빼낸다. |
| 2 | `_strand_passes` | `sbmig/remediations/graph.py` | 남은 아티팩트가 있는 동안 단계를 고르고 되돌리고 다시 빌드한다. 단계마다 상태를 저장한 뒤에만 기록에 센다. |
| 2.1 | `_judge_settled` | `sbmig/remediations/graph.py` | `open`의 아티팩트를 다음 빌드로 판단한다. 아직 찾으면 다시 적용하고 닫는다(`strands_artifact_explained_nothing`). |
| 2.2 | `_settle_counted` | `sbmig/remediations/graph.py` | 되돌려 본 시도를 확정하고 결과를 본 시도로 센다. |
| 2.3 | `_bound_reached` | `sbmig/remediations/graph.py` | 위의 상한 중 닿은 것의 이름을 돌려준다. |
| 2.4 | `_time_for_try` | `sbmig/remediations/graph.py` | 남은 시간이 예비 300초와 빌드 두 번보다 적으면 따로 시도하지 않고 함께 되돌린다. |
| 2.5 | `_end_tries` | `sbmig/remediations/graph.py` | 상한에 닿았다. 되돌려 보던 것을 확정하고 실패한 수정본으로 넘긴다. |
| 2.6 | `_put_back_stranding` | `sbmig/remediations/graph.py` | 고른 제안을 `manual_review` 잔여(`facts.why=strands_artifact`, `target`, `stranded`, `newest`, `error`, `put_back`, 시험 중이면 `trial`)로 만들고 수정본을 다시 만들어 빌드한다. 부모나 BOM을 올린 제안이면 잔여는 그 뒤의 취약한 라이브러리이고 `via`에 부모나 BOM을 쓴다. |
| 2.6.1 | `_undo_trial` | `sbmig/remediations/graph.py` | 되돌려 봤던 제안의 시험 잔여를 지운다. |
| 2.6.2 | `_keep_try_log` | `sbmig/remediations/graph.py` | 도움이 안 된 시도의 로그를 `build-put-back-try<k>.log`로 남긴다. |
| 2.6.3 | `_newest_listed` | `sbmig/remediations/graph.py` | 남은 아티팩트의 저장소 최신 릴리스를 문장 괄호에 넣으려고 구한다. |
| 2.6.4 | `_items_behind` | `sbmig/remediations/graph.py` | 부모나 BOM 제안이 고치려던 인벤토리 항목을 같은 취약점 id로 찾는다. |
| 2.6.5 | `_strand_detail` | `sbmig/remediations/graph.py` | 잔여의 영어 문장(`STRANDS_*`)을 만든다. 보고서는 `i18n`이 한국어로 바꾼다. |
| 2.6.6 | `_remake_without` | `sbmig/remediations/graph.py` | "이 제안들을 빼고 다시 빌드"의 유일한 구현이다. 계획 decision을 먼저 쓰고 상태를 저장한 뒤, 수정본을 `accepted/`에서 다시 만들어 한 번 빌드한다(`build-put-back.log`). |
| 2.7 | `_reconcile_trials` | `sbmig/remediations/graph.py` | 재개 때 계획을 저장된 잔여에 맞춘다. 시험 잔여면 `strands_artifact_trial`, 보통 잔여면 `strands_artifact`, 둘 다 없으면 `auto`(다시 적용)다. |
| 2.8 | `_apply_again` | `sbmig/remediations/graph.py` | 다시 적용하기로 한 제안을 넣어 수정본을 다시 만들고 빌드한다. |
| 2.9 | `_commit_book` | `sbmig/remediations/graph.py` | 시도 기록 `rounds/<r>/strands.json`을 읽고 고쳐 쓴다. 상태를 저장한 뒤에만 부른다. |

읽는 것 / 쓰는 것: `rounds/<r>/strands.json`(`steps`, `tries`, `artifacts`, `restarts`, `together`, `open`, `closed`, `finals`),
`build-put-back.log`, `build-put-back-try<k>.log`, 계획의 decision `strands_artifact_trial` / `strands_artifact`, 잔여의
`facts`, 저널 `strands_artifact_put_back`, `strands_artifact_rebuilt`, `strands_artifact_applied_again`,
`strands_artifact_explained_nothing`, `strands_artifact_tries_over`, `strands_artifact_bound`.

멈추거나 실패하는 경우: 되돌린 뒤 빌드가 통과하면 15절로 간다. 아직 실패하면 13절로 간다. 남은 제안이 없으면 적용할 것이 없던
라운드처럼 `evaluate`로 간다. 다시 만든 수정본이 적용되지 않으면 FAILED `candidate_build_failed`, 글자 밖 변경이면 FAILED
`text_only_violation`이다. 중지면 STOPPED이고 재개는 기록이 가리키는 단계부터 이어 간다. 조치는 의존성을 지우지 않는다. "그 버전에
그 아티팩트가 없다"는 보고서의 할 일로만 쓴다.

## 13. 힌트 없는 버전의 순서와 빌드 오류 수정 루프

언제 도는지: 12절 뒤에도 수정본 빌드가 실패할 때다. 루프는 `remediation.fix_loop`가 참이고, 조치 전 빌드가 통과했고(견딘 실행은
안 돈다), 적용한 제안이 있을 때만 돈다(`_fix_wanted`).

힌트 없이 고른 버전(`no_hint`)이 적용된 라운드의 순서는 `remediation.no_hint_fix_loop`가 정한다.
- 참(기본): 그 버전을 둔 채 루프를 먼저 돈다. 고치고 확인 빌드가 통과하면 모든 제안이 남는다(`no_hint_kept_by_fix`). 아니면 그 루프
  결과를 따로 두고(`fixloop-before-take-back/`), 그 버전들을 함께 되돌려 한 번 빌드한다. 그래도 실패하면 남은 것에 루프를 한 번 더 돌 수 있다.
  첫 루프의 시간은 되돌린 뒤의 빌드와 다음 루프가 쓸 시간을 먼저 남기고 계산한다.
- 거짓: 루프 없이 바로 되돌린다. LLM을 부르지 않는다.
- 어느 쪽이든 되돌리기는 건너뛰지 않는다. 되돌린 버전은 이 실행에서 다시 제안하지 않는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_no_hint_applied` | `sbmig/remediations/graph.py` | 이 라운드에 적용한 제안 중 위험 `no_hint`인 것을 돌려준다. |
| 2 | `_no_hint_loop_first` | `sbmig/remediations/graph.py` | `remediation.no_hint_fix_loop` 값을 읽는다. |
| 3 | `_fix_wanted` | `sbmig/remediations/graph.py` | 루프를 돌 조건을 본다. |
| 4 | `_run_fix` | `sbmig/remediations/graph.py` | 루프를 돌리고 결과를 `rs.fix`에 넣어 바로 저장한다. 수정본은 건드리지 않는다. |
| 4.1 | `first_loop_seconds` | `sbmig/remediations/graph.py` | 힌트 없는 버전을 둔 첫 루프의 시간이다. 60초 미만이면 시작하지 않고 바로 되돌린다. |
| 4.2 | `fix_loop_seconds` | `sbmig/remediations/graph.py` | 보통 루프의 시간이다. `fix_loop_max_minutes`와 남은 시간에서 예비(300초, 첫 빌드 두 번, 조치 전 빌드 두 번 중 큰 것)를 뺀 것 중 짧은 쪽이다. |
| 4.3 | `_settle_old_loop` | `sbmig/remediations/graph.py` | 앞 루프 폴더를 정리한다. 기록에 없는 루프면 사용량을 `rs.fix_discarded`에 넣고 저장한 뒤 `fixloop-interrupted-<n>/`으로 이름을 바꾼다(`remediation_fix_interrupted`). |
| 4.3.1 | `interrupted_result` | `sbmig/remediations/fixer.py` | 끊긴 루프의 저널에서 LLM 사용량을 읽는다. 못 읽으면 `usage_unknown`이다. |
| 4.4 | `RemediationFixer.run` | `sbmig/remediations/fixer.py` | 그래프가 부르는 구현이다. `run_fix_loop`를 그대로 부른다. |
| 4.4.1 | `run_fix_loop` | `sbmig/remediations/fixer.py` | 수정본의 프로젝트 루트를 `rounds/<r>/fixloop/tree/`로 복사해 그 안에서만 루프를 돈다. 고친 파일은 `fixloop/fixed/`와 `rounds/<r>/fix.patch`에 둔다. |
| 4.4.2 | `loop_paths` | `sbmig/remediations/fixer.py` | 작업 복사본에 넣을 manifest 경로를 고른다. 경로 중간에 `.git`이 있는 것은 뺀다. |
| 4.4.3 | `is_editable` | `sbmig/remediations/fixer.py` | 고쳐도 되는 경로인지 본다. pom(다른 이름의 pom 포함), `.`으로 시작하는 경로, `mvnw`와 스크립트, jar / war / class / zip은 안 된다. 이관이 빌드 밖에 남긴 파일도 안 된다. |
| 4.4.4 | `make_edit_guard` | `sbmig/remediations/fixer.py` | 시도마다 바뀐 경로를 `check_paths`로 확인하는 `edit_guard`를 만든다. 목록 밖, 생성, 삭제도 거절한다. |
| 4.4.5 | `BuildFixLoop.run` | `sbmig/loop/fixloop.py` | 이관의 스크립트 수정 루프를 `NullKnowledgeBase`로 돌린다(KB 없음). 대상마다 `fix_loop_max_iterations`까지 돈다. 자세한 것은 [02b-migration-fix-loop.md](02b-migration-fix-loop.md). |
| 4.4.6 | `plan_notes` | `sbmig/remediations/fixer.py` | 프롬프트에 올린 버전과 지켜야 할 규칙을 넣는다. 조치만 하는 실행이면 `fix_scope`(4절)도 넘긴다. |
| 4.4.7 | `compare_trees` | `sbmig/remediations/fixer.py` | 원래 수정본과 작업 복사본의 바이트를 비교해 바뀐 경로를 찾는다. git이 아니라 바이트로 본다. |
| 4.4.8 | `unified_patch` | `sbmig/remediations/fixer.py` | 바뀐 파일의 diff를 만든다. |
| 4.5 | `_fix_tree_hash` | `sbmig/remediations/graph.py` | 고친 파일을 넣었을 때의 수정본 해시를 `expected.json`에서 계산해 함께 저장한다. 재개 때 같은 수정본인지 이것으로 본다. |
| 5 | `_set_aside_first_loop` | `sbmig/remediations/graph.py` | 첫 루프 결과를 사유 `versions chosen without a patched version were taken back`으로 따로 두고 저장한다. |
| 5.1 | `_keep_first_loop` | `sbmig/remediations/graph.py` | 그 루프 폴더를 `fixloop-before-take-back/`으로 옮긴다. 옮기지 못하면 두 번째 루프를 시작하지 않는다. |
| 6 | `_take_back_no_hint` | `sbmig/remediations/graph.py` | 힌트 없는 제안을 모두 `manual_review` 잔여(`facts.why=no_hint_broke_build`)로 만들고, decision `taken_back`으로 빼고 다시 빌드한다(`build-without-newest.log`). |
| 6.1 | `_remake_without` | `sbmig/remediations/graph.py` | 12절과 같은 구현이다. 여기서는 상태를 먼저 저장하고 계획을 쓴다. |
| 7 | `_kept_by_fix` | `sbmig/remediations/graph.py` | 루프가 고쳐서 통과했으면 힌트 없는 제안마다 `no_hint_kept_by_fix`를 남긴다. |

읽는 것 / 쓰는 것: `rounds/<r>/fixloop/`(`loop.json`, `journal.jsonl`, `logs/`, `tree/`, `fixed/`), `fix.patch`,
`fixloop-interrupted-<n>/`, `fixloop-before-take-back/`, `build-without-newest.log`, `RoundState.fix`, `fix_first_build`,
`fix_discarded`, 저널 `remediation_fix_loop`(`phase`: `not_started`, `start`, `end`), `remediation_fix_discarded`,
`remediation_fix_interrupted`, `no_hint_taken_back`, `no_hint_rebuilt`, 루프 폴더 저널의 `remediation_fix_loop_start`,
`remediation_fix_rejected`, `remediation_fix_build_side`, `remediation_fix_llm_unavailable`.

멈추거나 실패하는 경우: 루프 결과의 사유는 `stop requested`, `time budget used up`, `not fixed: <n> error(s) left`,
`rejected: <위반>`, `llm unavailable`, `error: <예외>`다. 시작하지 못하면 `attempted: false`다. 루프 도중 중지는 STOPPED
`stop requested during the round <r> build fix`이고, 재개하면 그 루프는 결과로 보지 않고 다시 돌 수 있다. 루프가 고치지 못하면
수정본은 건드리지 않은 그대로 16절로 간다.

## 14. 확인 빌드

언제 도는지: 루프가 고쳤다고 돌려준 뒤, 또는 재개했을 때 저장된 고침이 있을 때다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_confirm_fix` | `sbmig/remediations/graph.py` | 고친 바이트를 수정본에 덮어쓰고 확인 빌드를 돈다. 통과하면 라운드를 이어 간다. |
| 1.1 | `_overlay_fix` | `sbmig/remediations/graph.py` | 수정본을 바꾸는 유일한 길이다. `fixloop/fixed/`의 파일을 같은 경로에 덮어쓴다. 여러 번 불러도 결과가 같다. |
| 1.1.1 | `_fix_paths` | `sbmig/remediations/graph.py` | 덮어쓸 경로가 모두 manifest의 기존 파일이고 고쳐도 되는 경로인지 다시 본다. 아니면 쓸 수 없는 고침이다. |
| 1.1.2 | `_copy_over` | `sbmig/remediations/graph.py` | 내용만 바꾸고 권한은 그대로 둔다. |
| 1.2 | `_sync_candidate` | `sbmig/remediations/graph.py` | 재개면 고침을 덮어쓴 뒤 수정본을 기대한 바이트(고침 포함)로 맞추고 `_fix_tree_hash`를 비교한다. 다르면 고침을 버리고(`discarded: the stored fix is not usable`) 루프가 없었던 것처럼 `_run_build`로 다시 빌드한다. |
| 1.3 | `_package` | `sbmig/remediations/graph.py` | 확인 빌드다. 로그는 `rounds/<r>/build-fixed.log`다. |
| 1.4 | `_discard_fix` | `sbmig/remediations/graph.py` | 쓸 수 없는 고침을 `rs.fix_discarded`로 옮기고 상태를 저장한 뒤에만 `fixed/`와 `fix.patch`를 지운다. |
| 1.5 | `_drop_fix_files` | `sbmig/remediations/graph.py` | 버린 고침의 파일을 지운다. |
| 2 | `_fix_not_applied` | `sbmig/remediations/graph.py` | 루프가 고치지 못한 실패를 끝낸다. 메시지 끝에 `automatic build fix: <사유>`, `automatic build fix made no attempt: …`, `automatic build fix not started: …` 중 하나를 붙인다. |

멈추거나 실패하는 경우: 확인 빌드 직전이나 도중의 중지는 고침을 버리지 않는다. STOPPED이고 재개하면 다시 확인한다. 확인 빌드가
실패하면 덮어쓴 파일을 먼저 되돌리고 상태를 저장한 뒤 고침 파일을 지운다(사유 `error: confirming build failed`). 그다음은 16절이다.
힌트 없는 버전을 둔 루프였으면 실패 대신 13절의 되돌리기로 간다.

## 15. 해석 검증과 확정

언제 도는지: 수정본 빌드가 통과했거나(첫 빌드, 되돌린 뒤 빌드, 확인 빌드) 견딤 비교가 같다고 할 때다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_verify` | `sbmig/remediations/graph.py` | 수정본을 다시 해석하고 산출물 안 jar를 읽어 계획대로 바뀌었는지 본다. |
| 1.1 | `ServerMaven.resolve` | `sbmig/remediations/maven.py` | 수정본의 의존성을 다시 읽는다(`rounds/<r>/resolved.json`). |
| 1.2 | `ServerMaven.packaged` | `sbmig/remediations/maven.py` | war나 실행 jar의 `WEB-INF/lib`, `BOOT-INF/lib` 안 jar를 안쪽 `pom.properties`로만 읽는다. |
| 1.3 | `verify_resolution` | `sbmig/remediations/apply.py` | 제안이 정한 모듈에서 from 버전이 to 버전으로 바뀌었는지, 상관없는 직접 의존성 버전이 바뀌지 않았는지, 산출물에 옛 jar가 남지 않았는지 본다. "직접 선언"은 모듈마다 본다. `info:` 줄은 참고용이다. |
| 2 | `split_ineffective` | `sbmig/remediations/apply.py` | 문제가 모두 "넣은 override가 효과 없음"인지 가려낸다. |
| 3 | `_drop_ineffective` | `sbmig/remediations/graph.py` | 효과 없는 override를 decision `ineffective`와 `manual_review` 잔여로 바꾸고(`override_ineffective`), 나머지만으로 수정본을 다시 만들어 한 번 더 빌드하고 검증한다. |
| 4 | `_commit_round` | `sbmig/remediations/graph.py` | 수정본을 기대한 바이트로 한 번 더 맞추고 `accepted/`로 확정한다(`round_committed`). 다음은 `freeze_delivery`다. |
| 4.1 | `_commit` | `sbmig/remediations/graph.py` | 수정본을 `accepted.new`로 복사한 뒤 이름을 두 번 바꿔 `accepted/`를 교체한다. |
| 4.1.1 | `replace` | `sbmig/remediations/fsops.py` | 파일이나 폴더 이름을 바꾼다. Windows에서 다른 프로그램이 잡고 있으면 기다린 뒤 다시 한다. |

멈추거나 실패하는 경우: 효과 없는 override 말고 다른 문제가 있거나, 뺀 뒤 다시 검증해도 문제가 있으면 FAILED
`resolution_mismatch`다. 이 수정본은 어떤 설정에서도 결과 ZIP에 넣지 않는다. 뺀 뒤 남은 제안이 없으면 `evaluate`로 간다.

## 16. 실패한 수정본 처리

언제 도는지: 12절부터 14절까지 지나고도 수정본 빌드가 실패할 때다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_candidate_failed` | `sbmig/remediations/graph.py` | `_build_failed`를 부르고, 견딤 비교에서 새 오류가 있었으면 그 문장을 메시지 앞에 붙인다. |
| 1.1 | `_new_errors_text` | `sbmig/remediations/graph.py` | 새 오류 몇 개를 영어 문장으로 만든다. |
| 2 | `_build_failed` | `sbmig/remediations/graph.py` | `remediation.failed_candidate`대로 끝낸다. `include`(기본)면 실패한 수정본을 결과 ZIP으로, `discard`면 넣지 않는다. |
| 2.1 | `_Holder.deliver_failed_candidate` | `sbmig/remediations/graph.py` | 완성 증명이 있을 때만 실패한 수정본을 결과 ZIP으로 얼린다(`build_ok=false`, `scanned=false`, 재검사 없음). 앞 라운드의 검증된 ZIP은 `result-r<k>-verified.zip`으로 복사해 둔다(`verified_delivery_kept`, `failed_candidate_delivered`). |
| 2.2 | `_Holder.verified_earlier` | `sbmig/remediations/graph.py` | 지금 결과 ZIP이 앞 라운드에서 빌드, 확정, 재검사를 마친 것인지 본다. |
| 2.3 | `_Holder.discard_candidate` | `sbmig/remediations/graph.py` | 앞 라운드의 검증된 결과 ZIP이 있으면 그대로 두고(`earlier_delivery_kept`), 없으면 결과 ZIP을 지운다. |

멈추거나 실패하는 경우: FAILED `candidate_build_failed`다. `include`면 `report.md`는 "빌드가 실패한 수정본" 경고로 시작하고,
`delivery.json`의 `build_ok`가 false인 결과 ZIP은 배포하면 안 된다. 완성 증명이 없는 수정본은 일부만 복사됐을 수 있어 결과 ZIP에
넣지 않는다(`candidate_not_vouched`).

## 17. `freeze_delivery`: 결과 ZIP 만들기

언제 도는지: 라운드를 확정한 뒤다. 바꾼 것이 없는 라운드 0의 결과 ZIP과 실패한 수정본도 같은 교체 함수를 쓴다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_freeze_delivery` | `sbmig/remediations/graph.py` | 확정한 `accepted/`로 결과 ZIP을 만든다. 견딘 빌드로 확정한 라운드가 있으면 `build_ok=false`, `build_tolerated=true`다. 다음은 `rescan`이다. |
| 1.1 | `_Holder.install_delivery` | `sbmig/remediations/graph.py` | 순서가 정해진 교체다. 임시 이름에 얼리기, 표식 `.result.next.json`, 검증된 ZIP 복사, `os.replace`, `state.delivery`, `delivery.json`, 상태 저장, 표식 삭제 순이다. |
| 1.1.1 | `freeze_delivery` | `sbmig/remediations/intake.py` | manifest 파일만 정렬, 고정 시각(1980-01-01), 고정 권한으로 묶는다. |
| 1.1.2 | `_copy_atomic` | `sbmig/remediations/graph.py` | 검증된 ZIP을 임시 이름으로 복사한 뒤 바꾼다. |
| 2 | `recover_delivery` | `sbmig/remediations/graph.py` | 교체 중간에 끝났으면 다음 진입이 마저 맞춘다(5절). |

읽는 것 / 쓰는 것: `delivery/result.zip`, `delivery/delivery.json`, `delivery/result-r<k>-verified.zip`(+ `.json`), 교체 중에만
`delivery/.result.next.zip`과 `.result.next.json`. `result.zip`은 이 함수 말고 어디서도 쓰거나 지우지 않는다.

멈추거나 실패하는 경우: 얼리기가 실패하면 앞 결과 ZIP이 그대로 남고 FAILED `internal_error`(`delivery_not_written`)다. 교체 뒤 기록을
못 쓰면 새 ZIP을 유지하고 표식을 남긴 채 FAILED `internal_error`(`delivery_record_not_written`)이고, 다음 진입이 기록을 마저 쓴다.

## 18. `rescan`: 결과 ZIP 재검사

언제 도는지: `freeze_delivery` 다음이다. 라벨은 `final-r<r>`이다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_rescan` | `sbmig/remediations/graph.py` | 결과 ZIP의 sha256이 얼린 값과 같은지 보고, 같은 바이트를 검사하고, `delivery.scanned`를 정한다. 다음은 `evaluate`다. |
| 1.1 | `sha256_file` | `sbmig/remediations/models.py` | 결과 ZIP의 sha256을 다시 계산한다. |
| 1.2 | `_Holder.scan` | `sbmig/remediations/graph.py` | 7절과 같은 업로드 안전 규칙으로 검사한다. |
| 1.3 | `_Holder.mark_scanned` | `sbmig/remediations/graph.py` | 결과 ZIP이 빌드(또는 견딤)를 거쳤고, 재검사가 완료됐고, 검사한 sha256이 결과 ZIP과 같을 때만 `scanned`를 켠다. 실패한 수정본은 `scanned`가 되지 않는다. |

읽는 것 / 쓰는 것: `scans/final-r<r>.json`, `state.final_scan`, `RoundState.scan_label`, `delivery/delivery.json`.

멈추거나 실패하는 경우: 결과 ZIP이 없거나 바뀌었거나 IVAS가 다른 sha256을 검사했으면 FAILED `zip_hash_mismatch`, 미완료면
INCOMPLETE `scan_incomplete`, 업로드 결과를 모르면 AWAITING_CONFIRMATION, 중지면 STOPPED다.

## 19. `evaluate`: 다음 라운드인가, 끝인가

언제 도는지: `rescan` 다음, 그리고 바꿀 것이 없어 앞 노드들이 바로 보낸 경우다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_evaluate` | `sbmig/remediations/graph.py` | 마지막 검사가 완전하고, 조치 대상이 남았고, 이번 라운드를 확정했고, 라운드가 `remediation.max_rounds`(기본 3)보다 작으면 라운드를 하나 올리고 `inventory`로 간다(`next_round`). 아니면 사유를 모아 끝낸다. |
| 1.1 | `_Holder.split` | `sbmig/remediations/graph.py` | 남은 취약점은 조치 대상만 센다. |
| 1.2 | `is_file_residual` | `sbmig/remediations/inventory.py` | `report` 모드면 파일 컴포넌트에서 온 잔여를 뺀다(`file_residuals_dropped`). |
| 1.3 | `tolerated_message` | `sbmig/remediations/graph.py` | 조치 전 빌드 실패를 견딘 실행의 결과 문장을 만든다. |
| 1.4 | `_Holder.finish` | `sbmig/remediations/graph.py` | SUCCEEDED나 INCOMPLETE를 정한다. 견딘 실행에서 빌드로 확인하지 못한 변경이 있으면 INCOMPLETE이고 첫 사유는 `baseline_build_failed`다. |
| 1.4.1 | `_Holder.fill_counts` | `sbmig/remediations/graph.py` | `state.counts`를 채운다(취약점 수, 고친 수, 잔여 행, 제안, 라이브러리 묶음 수). |
| 1.4.2 | `split` | `sbmig/remediations/libcount.py` | 조치 전 라이브러리를 `fixed`, `inhouse`, `raised`, `manual`, `other` 중 하나에만 넣는다. 바꾸지 않은 라이브러리는 재검사에 없어도 `fixed`가 아니다. |
| 1.4.3 | `counts` | `sbmig/remediations/libcount.py` | 묶음을 `*_libraries` 수로 바꾼다. |

SUCCEEDED 조건(모두): 조치 전 빌드 통과(견딘 실행은 확인하지 못한 변경이 없을 때), 적용한 라운드는 모두 빌드(또는 견딤)되고
확정됨, 마지막 검사 완전, 결과 ZIP sha256 = 마지막 검사 sha256, `delivery.build_ok`(또는 `build_tolerated`)와 `scanned` 참, 잔여 없음,
마지막 검사에 조치 대상 없음. 사유의 순서는 `baseline_build_failed`, `scan_incomplete`, `zip_hash_mismatch`,
`candidate_build_failed`, `residual_findings`, `manual_review`, `no_candidate_version`, `inhouse_artifact`, 그 밖(이름순),
`rounds_exhausted`이고 `state.reason`은 첫 사유다.

## 20. `report`: 보고서 쓰기

언제 도는지: 끝 상태에서만 돈다. 이 노드가 끊겼으면 다음 진입(`write_pending_report`)이나 웹 서버(`RemediationManager.repair_final`,
`remediation_final_repair`)가 한 번 더 쓴다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_wrap` | `sbmig/remediations/graph.py` | 보고서 노드 분기다. 시각과 노드를 먼저 정하고 `_report`를 부른다. 실패해도 끝 상태를 바꾸지 않고, `report not written` 문장은 한 번만 붙인다. |
| 1.1 | `_without_report_note` | `sbmig/remediations/graph.py` | `_wrap`이 보고서를 쓰기 전에 앞 진입이 붙인 `report not written` 문장을 뗀다. |
| 1.2 | `_report` | `sbmig/remediations/graph.py` | 끊긴 루프 사용량을 정리하고 `write_report`를 부른다. 위험도 경계값, 사내 안내 문장, 사내 키를 넘긴다. |
| 1.2.1 | `write_report` | `sbmig/remediations/report.py` | `fix.patch`, `report.json`, `report.md`를 원자적으로 쓴다. |
| 1.2.1.1 | `write_fix_patch` | `sbmig/remediations/report.py` | 확정한 수정 루프 라운드의 `rounds/<r>/fix.patch`를 `# round <r>` 줄과 함께 하나로 모은다. |
| 1.2.1.2 | `build_report_json` | `sbmig/remediations/report.py` | 상태 전체, 검사 요약, 라운드별 계획 요약, 결과 ZIP이 검사한 ZIP과 같은지, 제외 항목, 사내 묶음을 담는다. 번역은 넣지 않는다. |
| 1.2.1.3 | `build_report_md` | `sbmig/remediations/report.py` | 한국어 보고서다. 절 순서는 아래 행들과 같고 빈 절은 쓰지 않는다. |
| 1.2.1.3.1 | `_result_lines` | `sbmig/remediations/report.py` | 제목 아래 결과 블록(상태, 견딘 빌드, 새 오류, JDK 한 줄)을 쓴다. |
| 1.2.1.3.2 | `_failed_delivery_block` | `sbmig/remediations/report.py` | 결과 ZIP이 빌드에 실패한 수정본이면 경고 블록을 쓴다. |
| 1.2.1.3.3 | `_unfixed_line` | `sbmig/remediations/report.py` | 자동 수정을 못 했으면 그 결과를 한 줄로 쓴다(`i18n.fix_failed_ko` 등). |
| 1.2.1.3.4 | `_summary_section` | `sbmig/remediations/report.py` | 「요약」 표를 라이브러리 묶음 수로 쓴다. 마지막 검사에 읽지 않는 요약 범주의 건수가 있으면 한 문장으로 알린다(`unhandled_categories`, `unhandled_sentence`). |
| 1.2.1.3.5 | `_next_steps` | `sbmig/remediations/report.py` | 「해야 할 일」 번호 목록을 쓴다. |
| 1.2.1.3.6 | `_proposal_section` | `sbmig/remediations/report.py` | 「조치 완료」와 「버전을 올렸지만 취약점이 남은 라이브러리」의 변경 표를 쓴다. |
| 1.2.1.3.7 | `_fix_section` | `sbmig/remediations/report.py` | 「빌드 오류 수정」 절이다. |
| 1.2.1.3.8 | `_inhouse_section` | `sbmig/remediations/report.py` | 사내 아티팩트별 묶음과 `remediation.inhouse_message`를 쓴다. 사내 프레임워크 묶음은 제목에 표시한다. |
| 1.2.1.3.9 | `_manual_section` | `sbmig/remediations/report.py` | 「직접 확인이 필요한 취약점」을 설명별로 묶어 쓴다. 이유와 할 일은 `_why_todo`, 되돌린 올림은 `_strands_todo`가 만든다. |
| 1.2.1.3.10 | `_excluded_section` | `sbmig/remediations/report.py` | `ignore_actions`로 뺀 항목이다. |
| 1.2.1.3.11 | `_files_section` | `sbmig/remediations/report.py` | `report` 모드의 파일 컴포넌트 절이다. |
| 1.2.1.3.12 | `_unchanged_section` | `sbmig/remediations/report.py` | 「변경하지 않은 것」과 이관처럼 뺀 pom 한 줄(`left_out_line`)이다. |
| 1.2.1.3.13 | `_record_section` | `sbmig/remediations/report.py` | 접힌 처리 기록이다. 상태, 사유 코드, 제안 id는 여기에만 나온다. |
| 1.2.1.4 | `ko_display` | `sbmig/remediations/i18n.py` | 저장된 영어 문장을 조각마다 한국어로 바꾼다. 규칙에 없는 조각은 "원문: `…`"으로 붙인다. 새 영어 문장에는 `i18n.py` 규칙이 필요하다. |
| 1.2.1.5 | `split` | `sbmig/remediations/libcount.py` | 보고서도 19절과 같은 묶음 하나로 센다. |
| 2 | `write_pending_report` | `sbmig/remediations/graph.py` | 끝 상태인데 그 상태로 쓴 보고서가 없으면(`report_pending`) 보고서 노드만 한 번 돈다(`report_rewritten`). |
| 2.1 | `report_written` | `sbmig/remediations/graph.py` | `report.md`가 있고 `report.json`의 `state.updated`가 지금 상태와 같으면 이 상태의 보고서다. |

읽는 것 / 쓰는 것: `report.md`, `report.json`, `fix.patch`(실행 폴더 맨 위). 이관에 이어 돈 조치는 `chain.summary`가 이관 보고서의
조치 요약(`RunReport.remediation`)을 만든다.

멈추거나 실패하는 경우: 보고서 노드가 실패해도 끝 상태는 바뀌지 않는다. 메시지 끝에 `report not written: …`이 한 번만 붙는다.

## 21. 상태, 사유, 재개

### 21.1 `RemediationState`의 주요 필드(`state.json`)

| 필드 | 뜻 |
|---|---|
| `id`, `name` | 조치 id(이어 돈 조치는 이관 run id), 업로드한 파일 이름(웹 실행은 입력한 프로젝트명, 보고서 제목에 쓴다) |
| `created`, `updated` | 만든 시각, 마지막 저장 시각(보고서가 이 상태의 것인지 `report_written`이 이 값으로 본다) |
| `status`, `reason`, `reasons`, `message` | 상태, 첫 사유, 모든 사유, 운영자용 영어 문장 |
| `node`, `next_node` | 마지막으로 돈 노드, 재개할 때 시작할 노드 |
| `round` | 지금 라운드(1부터) |
| `stop_requested`, `owner` | 중지 요청 표시, 진행 중인 프로세스 표식 |
| `policy_hash`, `configs` | 정책 해시(바뀌면 열린 계획을 다시 만든다), 쓴 설정 파일 |
| `intake` | 접수 결과(`zip_sha256`, `files`, `tree_hash`, `project_root`, `build_output_files`) |
| `boundary` | 실행 경계 검사 결과(`code`, `path`, `action`, `detail`) |
| `baseline_build`, `baseline_tolerated` | 조치 전 빌드 결과, 그 실패를 견디는 실행인지 |
| `baseline_scan`, `final_scan`, `scan_source_sha256` | 조치 전 검사 파일, 마지막 재검사 파일, 검사용 ZIP sha256 |
| `pending_upload`, `pending_receipt` | 결과를 모르는 업로드(라벨별 sha256), 접수된 분석(라벨별 프로젝트·분석 ID) |
| `rounds` | 라운드별 기록(`RoundState`: `plan`, `applied`, `build`, `verify_problems`, `committed`, `build_compare`, `build_tolerated`, `fix`, `fix_first_build`, `fix_discarded`, `build_changed`, `scan_label`) |
| `delivery` | 지금 결과 ZIP(`sha256`, `size`, `round`, `build_ok`, `build_tolerated`, `scanned`) |
| `residuals` | 잔여 목록(`ga`, `version`, `origin`, `reason`, `detail`, `modules`, `via`, `inhouse`, `sources`, `facts`) |
| `counts` | 집계(`baseline_findings`, `final_findings`, `fixed`, `residual`, `proposals_applied`, `*_libraries` 등) |
| `build_targets`, `left_out` | 빌드 대상 폴더, 이관처럼 빼고 빌드한 pom |
| `jdk`, `flow` | 조치만 하는 실행의 JDK, 실행 종류(`remediation`이면 조치만) |

### 21.2 상태와 운영자가 할 일

| 상태 | 뜻 | 운영자가 할 일 |
|---|---|---|
| `QUEUED` / `RUNNING` | 대기 / 실행 중 | 기다리거나 stop |
| `AWAITING_CONFIRMATION` | IVAS 업로드 결과를 모른다(`upload_uncertain`) | IVAS에 `<접두어>-<조치 id>-<라벨>` 분석이 있는지 본다. 없으면 resume `{"confirm": "reupload"}`, 있으면 `{"confirm": "receipt", "label", "project_id", "analysis_id"}` |
| `STOPPED` | 중지 요청을 경계에서 처리했다. 원격 분석은 취소하지 않는다. 이어 돈 조치의 시간 한도면 사유 `chain_budget` | resume |
| `INTERRUPTED` | 실행 중 서버나 파드가 내려갔다 | 상태를 보고 resume. 자동 재개는 없다 |
| `SUCCEEDED` | 19절의 조건을 모두 만족 | `result.zip` 전달 |
| `INCOMPLETE` | 끝났지만 성공이 아니다 | 보고서의 잔여 표와 할 일을 담당 팀에 전달 |
| `FAILED` | 빌드, 검증, 경계 거부, 준비 안 됨, 내부 오류 | 아래 사유 표대로 한다. `delivery.build_ok`가 false인 `result.zip`은 배포하지 않는다 |
| `AWAITING_APPROVAL` | 승인 단계가 있던 옛 버전이 남긴 상태 | 재개할 수 없다(409). 다시 올린다 |

| 사유 | 어디서 | 운영자가 할 일 |
|---|---|---|
| `not_ready` | 3절, 4절, 6절 | readiness의 `missing`(IVAS 설정 세 값, JDK, Maven, settings.xml, 승인된 저장소 호스트, 시작점 C는 `remediation.trusted_projects`도)을 채운다 |
| `execution_boundary_refused` | 6절 | `state.boundary`의 `code`를 보고 프로젝트를 고치거나 설정을 바꾼다 |
| `baseline_build_failed` | 6절 | `baseline/build.log`를 본다. 조치는 올린 그대로 빌드되는 프로젝트만 고친다 |
| `scan_incomplete` | 7절, 8절, 18절 | `scans/<라벨>.json`의 `incomplete_reasons`를 보고 다시 돌린다 |
| `upload_uncertain` | 7절, 18절 | AWAITING_CONFIRMATION 처리 |
| `zip_hash_mismatch` | 7절, 18절, 19절 | 다시 올린다 |
| `manual_review` | 8절, 9절, 10절, 12절, 13절, 15절 | 잔여의 `detail`과 보고서의 할 일을 본다 |
| `no_candidate_version` | 9절 | 잔여의 `detail`(저장소 버전 목록, 제외 이유)을 보고 버전을 정하거나 `policy.pins`에 넣는다 |
| `policy_denied`, `inhouse_artifact`, `unknown_provenance`, `stale_location`, `inventory_incomplete` | 9절 | 담당 팀이나 사내 아티팩트 담당자에게 전달한다 |
| `text_only_violation` | 10절, 12절, 15절 | 버그다. `rounds/<r>/apply.json`과 `verify_problems`를 개발자에게 넘긴다 |
| `candidate_build_failed` | 12절, 16절 | `rounds/<r>/build.log`, 메시지 끝의 `automatic build fix: …`, `rounds/<r>/fixloop/journal.jsonl`을 본다 |
| `resolution_mismatch` | 15절 | 제안이 정한 모듈이 계획 버전으로 해석되지 않았다. `rounds/<r>/resolved.json`을 본다 |
| `residual_findings`, `rounds_exhausted` | 19절 | 재검사에 조치 대상이 남았다. 라운드를 다 썼으면 `rounds_exhausted`가 붙는다 |
| `stop_requested` | 5절 | resume |
| `internal_error` | 5절, 11절, 16절, 17절 | 메시지를 본다. `could not be put back`이면 `rounds/<r>/candidate/` 권한, `could not be written`이면 디스크와 권한이다 |
| `chain_budget` | 1절 | resume(새 파드에서 시간을 다시 잰다) |

### 21.3 재개

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `RemediationManager.resume` | `sbmig/remediations/service.py` | 사람이 요청한 재개다. 확인 대기면 `confirm`을 반영한다(`reupload`면 `pending_upload`를 지우고, `receipt`면 `pending_receipt`로 옮긴다). |
| 1.1 | `approval_removed` | `sbmig/remediations/graph.py` | 옛 승인 대기 상태면 409로 거절한다. |
| 1.2 | `can_resume` | `sbmig/remediations/graph.py` | `AWAITING_CONFIRMATION`, `STOPPED`, `INTERRUPTED`이고 `next_node`가 알려진 노드일 때만 참이다. |
| 1.3 | `RemediationManager._dispatch_chained` | `sbmig/remediations/service.py` | Job 모드에서 이어 돈 조치는 확인 응답을 `state.json`에 쓰고 새 빌드 파드를 큐에 넣는다. 거절되면 `state.json`을 되돌린다. |
| 1.4 | `RemediationManager._execute_chained` | `sbmig/remediations/service.py` | in-process 모드에서 이어 돈 조치를 `chain.resume`으로 다시 돌린다. |
| 2 | `resume` | `sbmig/remediations/chain.py` | 빌드 파드의 `remediation-resume` 작업이 부른다. 정리만 남은 끝 상태면 정리만 하고, 아니면 점유를 잡고 상태를 다시 읽은 뒤 `_drive`를 부른다. 시간 한도는 다시 잰다. |
| 2.1 | `final_repair_needed` | `sbmig/remediations/graph.py` | 끝 상태인데 결과 ZIP 교체나 보고서가 남았는지 본다. |
| 2.2 | `_remediation_only` | `sbmig/remediations/chain.py` | 상태의 `flow`를 먼저 보고 조치만 하는 실행인지 정한다. 수정 루프 범위와 조치 전 빌드 문장이 이것을 따른다. |
| 3 | `RemediationManager._recover` | `sbmig/remediations/service.py` | 웹 서버가 시작할 때 다른 프로세스가 남긴 `QUEUED` / `RUNNING`을 `INTERRUPTED`로 바꾼다. 자동으로 재개하지 않는다. |
| 4 | `RemediationManager.stop` | `sbmig/remediations/service.py` | 중지를 요청한다. 이어 돈 조치는 이관 실행 폴더에 `stop.request`를 쓴다. |

재개 때 노드별로 이어지는 방식:
- 검사 노드: `pending_receipt`가 있으면 다시 올리지 않고 그 분석을 조회한다. `pending_upload`만 있으면 확인 없이는 멈춘다.
  같은 sha256의 완전한 조치 전 검사가 저장돼 있으면 다시 올리지 않는다.
- `build` 노드: 끊긴 루프 폴더는 사용량을 한 번만 세고 `fixloop-interrupted-<n>/`으로 남긴다. 저장된 고침은 수정본 해시가 같을 때만
  다시 확인 빌드한다. 되돌려 보던 제안은 계획을 저장된 잔여에 맞춘 뒤 이어 간다. 완성 증명이 없으면 `apply`로 돌아간다.
- 결과 ZIP 교체 도중이면 `recover_delivery`가 마저 맞춘다. `accepted/` 교체 도중이면 `_recover_accepted`가 되살린다.
- 조치만 하는 실행은 저장된 JDK로만 이어 가고, 그 JDK가 없으면 `not_ready`로 끝낸다.

## 22. 표: 제안이 끝날 수 있는 decision 값

| decision | 함수 | 파일 | 뜻 |
|---|---|---|---|
| `auto` | `plan_round` | `sbmig/remediations/planner.py` | 계획의 모든 제안이 이 값으로 태어나고 모두 적용된다. |
| `auto` | `_remake_without` | `sbmig/remediations/graph.py` | 되돌렸던 제안을 다시 적용할 때(`restore`) 이 값으로 돌아간다. |
| `auto` | `_reconcile_trials` | `sbmig/remediations/graph.py` | 재개 때 기록 없는 되돌림을 다시 적용한다. |
| `ineffective` | `_drop_ineffective` | `sbmig/remediations/graph.py` | 넣은 override가 해석 버전을 바꾸지 못해 다시 뺐다. 같은 실행에서 다시 제안하지 않는다. |
| `taken_back` | `_take_back_no_hint` | `sbmig/remediations/graph.py` | 힌트 없이 고른 버전이 빌드를 깨뜨려 되돌렸다(값은 `_remake_without`가 쓴다). |
| `strands_artifact_trial` | `_put_back_stranding` | `sbmig/remediations/graph.py` | 다른 아티팩트를 남긴 실패 때문에 되돌려 보는 중이다. 적용으로 끝나는 제안에는 남지 않는다(값은 `_remake_without`가 쓴다). |
| `strands_artifact_trial` | `_reconcile_trials` | `sbmig/remediations/graph.py` | 재개 때 시험 잔여가 있는 제안을 이 값으로 맞춘다. |
| `strands_artifact` | `_put_back_stranding` | `sbmig/remediations/graph.py` | 마지막 단계로 되돌렸다(값은 `_remake_without`가 쓴다). |
| `strands_artifact` | `_settle_trial` | `sbmig/remediations/graph.py` | 되돌려 본 빌드가 그 아티팩트를 더 찾지 않아 확정했다. |
| `strands_artifact` | `_reconcile_trials` | `sbmig/remediations/graph.py` | 재개 때 보통 잔여가 있는 제안을 이 값으로 맞춘다. |
| `strands_artifact_skipped` | `_not_again` | `sbmig/remediations/graph.py` | 앞 라운드에서 그렇게 되돌린 (g:a, 목표)라 이 라운드에서 적용하지 않았다. |
| `approved` | `RoundPlan.to_apply` | `sbmig/remediations/models.py` | 승인 단계가 있던 옛 버전의 계획에만 있다. 지금 코드는 쓰지 않고, 읽을 때 적용 대상으로 센다. |

## 23. 표: 조치의 저널 이벤트와 쓰는 함수

조치 폴더의 `journal.jsonl`에 쓰인다. 이어 돈 조치의 `chain.py` 이벤트는 이관 저널에도 `"scope": "remediation"`과 함께 남는다.
수정 루프 안의 이벤트(`remediation_fix_loop_start` 등)는 `rounds/<r>/fixloop/journal.jsonl`에 쓰인다.

| 이벤트 | 함수 | 파일 |
|---|---|---|
| `remediation_start` | `_start` | `sbmig/remediations/chain.py` |
| `remediation_start` | `_start_only` | `sbmig/remediations/chain.py` |
| `remediation_build_targets` | `_start` | `sbmig/remediations/chain.py` |
| `remediation_build_targets` | `_start_only` | `sbmig/remediations/chain.py` |
| `remediation_intake_rejected` | `_start` | `sbmig/remediations/chain.py` |
| `remediation_intake_rejected` | `_start_only` | `sbmig/remediations/chain.py` |
| `remediation_skipped` | `run_after_migration` | `sbmig/remediations/chain.py` |
| `remediation_skipped` | `run_only` | `sbmig/remediations/chain.py` |
| `remediation_skipped` | `_chain_remediation` | `sbmig/graph/engine.py` |
| `remediation_skipped` | `Orchestrator._note_inline_remediation` | `sbmig/loop/orchestrator.py` |
| `remediation_exists` | `run_after_migration` | `sbmig/remediations/chain.py` |
| `remediation_exists` | `run_only` | `sbmig/remediations/chain.py` |
| `remediation_symlink_skipped` | `source_zip` | `sbmig/remediations/chain.py` |
| `remediation_claim_taken_over` | `RunClaim._take_over` | `sbmig/remediations/chain.py` |
| `remediation_jdk` | `_choose_jdk` | `sbmig/remediations/chain.py` |
| `remediation_budget` | `_Budget.over` | `sbmig/remediations/chain.py` |
| `remediation_baseline_differs` | `_baseline_outcome` | `sbmig/remediations/chain.py` |
| `remediation_end` | `_ended` | `sbmig/remediations/chain.py` |
| `remediation_error` | `_error` | `sbmig/remediations/chain.py` |
| `remediation_resume` | `resume` | `sbmig/remediations/chain.py` |
| `remediation_report_repair` | `resume` | `sbmig/remediations/chain.py` |
| `remediation_submitted` | `RemediationManager.submit` | `sbmig/remediations/service.py` |
| `resume` | `RemediationManager.resume` | `sbmig/remediations/service.py` |
| `resume_refused` | `RemediationManager._dispatch_chained` | `sbmig/remediations/service.py` |
| `resume_failed` | `RemediationManager._execute_chained` | `sbmig/remediations/service.py` |
| `stop_requested` | `RemediationManager.stop` | `sbmig/remediations/service.py` |
| `stop_requested` | `RemediationManager._stop_chained` | `sbmig/remediations/service.py` |
| `interrupted` | `RemediationManager._recover` | `sbmig/remediations/service.py` |
| `remediation_final_repair` | `RemediationManager.repair_final` | `sbmig/remediations/service.py` |
| `node_start` | `_wrap` | `sbmig/remediations/graph.py` |
| `node_end` | `_wrap` | `sbmig/remediations/graph.py` |
| `stopped` | `_wrap` | `sbmig/remediations/graph.py` |
| `remediation_jdk_unusable` | `_stored_jdk_unusable` | `sbmig/remediations/graph.py` |
| `remediation_jdk_no_verdict` | `_asis_without_verdict` | `sbmig/remediations/graph.py` |
| `remediation_jdk_fallback` | `_record_asis_attempt` | `sbmig/remediations/graph.py` |
| `remediation_jdk_fallback_done` | `_baseline_on_server_jdk` | `sbmig/remediations/graph.py` |
| `remediation_baseline_failed` | `_baseline_build` | `sbmig/remediations/graph.py` |
| `maven_project_config` | `ServerMaven._check_project_mvn` | `sbmig/remediations/maven.py` |
| `remediation_negative_cache_retry` | `ServerMaven._run_with_update_retry` | `sbmig/remediations/maven.py` |
| `scan_source_made` | `_Holder.scan_source` | `sbmig/remediations/graph.py` |
| `baseline_scan_reused` | `_baseline_scan` | `sbmig/remediations/graph.py` |
| `scan_resume` | `_Holder.scan` | `sbmig/remediations/graph.py` |
| `scan_receipt` | `_Holder.scan` | `sbmig/remediations/graph.py` |
| `upload_uncertain` | `_Holder.scan` | `sbmig/remediations/graph.py` |
| `scan_stopped` | `_Holder.scan` | `sbmig/remediations/graph.py` |
| `scan_done` | `_Holder.scan` | `sbmig/remediations/graph.py` |
| `file_findings_reported` | `_Holder.scan` | `sbmig/remediations/graph.py` |
| `ivas_upload` | `run_scan` | `sbmig/remediations/ivas.py` |
| `ivas_status` | `run_scan` | `sbmig/remediations/ivas.py` |
| `ivas_pages` | `run_scan` | `sbmig/remediations/ivas.py` |
| `ivas_scan_done` | `run_scan` | `sbmig/remediations/ivas.py` |
| `ivas_action_unknown` | `_Holder.split` | `sbmig/remediations/graph.py` |
| `policy_changed` | `_plan` | `sbmig/remediations/graph.py` |
| `plan_reused` | `_plan` | `sbmig/remediations/graph.py` |
| `plan_stale` | `_plan` | `sbmig/remediations/graph.py` |
| `policy_hash_differs` | `_plan` | `sbmig/remediations/graph.py` |
| `plan_written` | `_plan` | `sbmig/remediations/graph.py` |
| `strands_artifact_not_again` | `_not_again` | `sbmig/remediations/graph.py` |
| `candidate_rebuilt` | `_build_round` | `sbmig/remediations/graph.py` |
| `build_side_changes` | `_sync_candidate` | `sbmig/remediations/graph.py` |
| `manifest_files_restored` | `_sync_candidate` | `sbmig/remediations/graph.py` |
| `candidate_sync_failed` | `_sync_candidate` | `sbmig/remediations/graph.py` |
| `candidate_not_restored` | `_build` | `sbmig/remediations/graph.py` |
| `remediation_candidate_compared` | `_baseline_errors_only` | `sbmig/remediations/graph.py` |
| `strands_artifact_put_back` | `_put_back_stranding` | `sbmig/remediations/graph.py` |
| `strands_artifact_rebuilt` | `_put_back_stranding` | `sbmig/remediations/graph.py` |
| `strands_artifact_applied_again` | `_put_back_stranding` | `sbmig/remediations/graph.py` |
| `strands_artifact_applied_again` | `_reconcile_trials` | `sbmig/remediations/graph.py` |
| `strands_artifact_explained_nothing` | `_judge_settled` | `sbmig/remediations/graph.py` |
| `strands_artifact_tries_over` | `_count_restarts` | `sbmig/remediations/graph.py` |
| `strands_artifact_bound` | `_strand_passes` | `sbmig/remediations/graph.py` |
| `strands_artifact_bound` | `_end_tries` | `sbmig/remediations/graph.py` |
| `remediation_fix_loop` | `_run_fix` | `sbmig/remediations/graph.py` |
| `remediation_fix_loop` | `_fix_journal_end` | `sbmig/remediations/graph.py` |
| `remediation_fix_discarded` | `_run_build` | `sbmig/remediations/graph.py` |
| `remediation_fix_discarded` | `_discard_fix` | `sbmig/remediations/graph.py` |
| `remediation_fix_discarded` | `_set_aside_first_loop` | `sbmig/remediations/graph.py` |
| `remediation_fix_interrupted` | `_settle_old_loop` | `sbmig/remediations/graph.py` |
| `remediation_fix_loop_start` | `run_fix_loop` | `sbmig/remediations/fixer.py` |
| `remediation_fix_rejected` | `run_fix_loop` | `sbmig/remediations/fixer.py` |
| `remediation_fix_build_side` | `run_fix_loop` | `sbmig/remediations/fixer.py` |
| `remediation_fix_llm_unavailable` | `run_fix_loop` | `sbmig/remediations/fixer.py` |
| `no_hint_taken_back` | `_take_back_no_hint` | `sbmig/remediations/graph.py` |
| `no_hint_rebuilt` | `_take_back_no_hint` | `sbmig/remediations/graph.py` |
| `no_hint_kept_by_fix` | `_kept_by_fix` | `sbmig/remediations/graph.py` |
| `override_ineffective` | `_drop_ineffective` | `sbmig/remediations/graph.py` |
| `round_committed` | `_commit_round` | `sbmig/remediations/graph.py` |
| `earlier_delivery_kept` | `_Holder.discard_candidate` | `sbmig/remediations/graph.py` |
| `candidate_not_vouched` | `_Holder.deliver_failed_candidate` | `sbmig/remediations/graph.py` |
| `verified_delivery_kept` | `_Holder.deliver_failed_candidate` | `sbmig/remediations/graph.py` |
| `failed_candidate_delivered` | `_Holder.deliver_failed_candidate` | `sbmig/remediations/graph.py` |
| `delivery_not_written` | `_Holder.install_delivery` | `sbmig/remediations/graph.py` |
| `delivery_record_not_written` | `_Holder.install_delivery` | `sbmig/remediations/graph.py` |
| `delivery_recovered` | `repair_final` | `sbmig/remediations/graph.py` |
| `next_round` | `_evaluate` | `sbmig/remediations/graph.py` |
| `file_residuals_dropped` | `_evaluate` | `sbmig/remediations/graph.py` |
| `report_rewritten` | `write_pending_report` | `sbmig/remediations/graph.py` |
