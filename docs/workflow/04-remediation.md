# 04. 취약점 조치 흐름

취약점 조치(remediation)는 IVAS(사내 취약점 검사 서버)에 프로젝트 ZIP을 올려 취약한 라이브러리를 찾고, pom의 버전을 올린 뒤
다시 빌드하고 다시 검사합니다. 이 문서는 조치가 시작되는 세 곳, 노드가 도는 순서, 노드마다 부르는 파이썬 함수를 설명합니다. 코드는
`sbmig/remediations/` 아래에 있습니다. 이관 그래프(`sbmig/graph/engine.py`)와는 따로 도는 LangGraph
그래프입니다.

- 언제 읽나: 조치가 왜 그 상태로 끝났는지 찾을 때, 버전을 고르는 규칙이나 IVAS를 부르는 코드를 고칠 때, `state.json`을 보고
  재개할지 정할 때 읽습니다.
- 앞 문서: [01-entry.md](01-entry.md)는 웹 업로드, 실행 큐, 빌드 파드, 이관이 끝난 뒤 조치로 넘기는 부분을 설명합니다. 이관에 이어 도는
  조치는 [02-migration.md](02-migration.md)의 마지막 단계 뒤에 옵니다. 사내 프레임워크 프로젝트가 빌드에 실패해도 조치로 넘어가는 경우는
  [03-migration-framework.md](03-migration-framework.md)에 있습니다.
- 뒤 문서: 없습니다. 이 문서가 마지막입니다.

용어는 다음과 같습니다. 경로는 모두 조치 폴더(이관에 이어 돌면 `<이관 실행 폴더>/remediation/`) 기준입니다.
- 라운드: 계획, 적용, 빌드, 재검사를 한 번 도는 것입니다. 1부터 세고 `<r>`로 적습니다.
- 조치 전 빌드와 조치 전 검사(코드 이름 baseline): 버전을 바꾸기 전 프로젝트로 하는 빌드와 IVAS 검사입니다.
- 제안(`Proposal`): pom 한 곳의 버전 글자를 바꾸는 계획 하나입니다.
- override(`managed_override`): 라이브러리 버전을 지정하려고 `<dependencyManagement>`에 새로 넣는
  항목입니다.
- 힌트: IVAS가 알려 준 패치 버전입니다. "힌트 없는 버전"은 쓸 수 있는 힌트가 없어 저장소의 최신 릴리스(기본은 지금 메이저 안)로 고른
  버전입니다.
- 수정본(코드 이름 candidate): 제안을 적용한 프로젝트 사본(`rounds/<r>/candidate/`)입니다. 다 만들어지면 완성 표시
  `candidate.ready.json`이 생깁니다.
- 확정: 빌드(또는 11절의 오류 비교)와 검증을 통과한 수정본을 `accepted/`로 옮기는 일입니다.
- 잔여(`Residual`): 자동으로 고치지 못해 보고서에 남기는 항목입니다.
- 결과 ZIP: `delivery/result.zip`입니다.
- 실패를 허용한 실행: 조치 전 빌드가 끝까지 돌고 실패했는데도 이어 간 실행입니다. `state.json`의
  `baseline_tolerated`가 참이고 `baseline_build.ok`가 거짓입니다(6절).

조치는 기존 pom 안의 버전 글자만 바꿉니다. 예외는 두 가지입니다. `managed_override` 제안은 pom의
`<dependencyManagement>`에 항목 하나를 새로 넣습니다. 빌드가 실패하면 LLM이 고치는 빌드 오류 수정 루프(13절)는 이미
있는 소스 파일만 고치고, pom은 고치지 못합니다.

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
                     완성 표시 없음 → apply
                     _run_build: 첫 빌드 → 통과 또는 조치 전 빌드에 없던 오류 없음 → 검증으로
                                 올린 버전 때문에 다른 아티팩트를 못 찾음 → _strand_passes (되돌리고 다시 빌드)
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

언제 도는지: 이관 그래프가 끝난 뒤 `remediation` 노드에서 돕니다. `remediation.after_migration`이 참이고,
이관이 성공했고, 사용자가 중지하지 않았을 때입니다. 미리 보기 실행(dry-run)이나 `stop_after`로 멈춘 실행에서는 돌지 않습니다.
`remediation.after_migration`의 코드 기본값은 거짓이고, 저장소의 배포
매니페스트(`deploy/k8s/20-configmap.yaml`)가 참으로 켭니다. 이관이 성공하지 않아도 이어 가는 경우가 하나 있습니다.
`remediation.after_failed_build: framework`(기본)이고, 계획 범위가 `jdk-jakarta`인 사내 프레임워크
실행이 최종 빌드나 OpenRewrite 변환에 실패했을 때입니다. 이 가운데 최종 빌드가 실제로 실패했을 때만 엔진이
`baseline_may_fail=True`를 넘기고, 그러면 `RemediationState.baseline_tolerated`가 참이 됩니다.
이관이 조치를 부르는 조건은 [01-entry.md](01-entry.md)에 있습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_chain_remediation` | `sbmig/graph/engine.py` | `remediation.after_migration`이 참이고, 이관이 성공했거나 1.2의 함수가 참을 돌려주면 `chain.run_after_migration`을 부릅니다. 중지 요청 파일 `stop.request`가 있으면 조치를 시작하지 않고 저널에 `remediation_skipped`만 남깁니다. |
| 1.1 | `migration_build_targets` | `sbmig/graph/engine.py` | 이관의 최종 빌드 단계가 빌드한 폴더 목록을 돌려줍니다. 조치도 같은 폴더를 빌드하려고 이 목록을 받습니다. |
| 1.2 | `Orchestrator.remediation_after_failed_build` | `sbmig/loop/orchestrator.py` | 이관이 실패했어도 조치를 이어서 돌릴지 참이나 거짓으로 돌려줍니다. `remediation.after_failed_build`가 `framework`이고, 계획 범위가 `jdk-jakarta`인 사내 프레임워크 실행에서만 참이 될 수 있습니다. 그런 실행의 최종 빌드가 실패했거나 OpenRewrite 변환이 실패했으면(`rewrite-failed`) 참입니다. |
| 2 | `run_after_migration` | `sbmig/remediations/chain.py` | 이관에 이어 도는 조치의 시작 함수입니다. 설정이 켜져 있는지, `remediation/state.json`이 이미 있는지, `readiness`가 문제를 찾았는지, 다른 프로세스가 이 폴더를 쓰고 있는지 차례로 보고 `_start`를 부릅니다. 예외를 밖으로 던지지 않습니다. |
| 2.1 | `load_state` | `sbmig/remediations/chain.py` | 저장된 조치 상태를 읽습니다. `<이관 실행 폴더>/remediation/state.json`이 이미 있으면 조치를 새로 시작하지 않고 그 상태를 돌려줍니다(`remediation_exists`). |
| 2.2 | `_repair_report` | `sbmig/remediations/chain.py` | 앞선 조치가 결과 ZIP을 바꾸거나 보고서를 쓰던 도중에 끝났으면 `repair_final`을 불러 ZIP 기록을 맞추고 빠진 보고서를 씁니다. |
| 2.3 | `default_components` | `sbmig/remediations/graph.py` | 그래프의 노드들이 부를 객체와 함수를 `Components` 하나에 담아 만듭니다. IVAS 클라이언트, Maven 게이트웨이(조치 전 빌드, 수정본 빌드, `dependency:tree`를 돌리는 `ServerMaven`. 수정 루프 안의 빌드는 이관의 `MavenRunner`가 돌립니다), 저장소 버전 조회, 접수, 인벤토리, 계획, 적용, 수정 루프가 들어갑니다. |
| 2.4 | `readiness` | `sbmig/remediations/chain.py` | 조치를 시작하지 못하게 막는 문제를 모읍니다. IVAS 접속 설정 `IVAS_BASE_URL`, `IVAS_USER_ID`, `IVAS_PASSWORD`와 Maven, JDK, settings.xml을 봅니다. 돌려주는 목록에 설정값은 넣지 않습니다. 문제가 하나라도 있으면 부른 쪽이 `remediation_skipped`를 남기고 None을 돌려줍니다. |
| 2.5 | `RunClaim.acquire` | `sbmig/remediations/chain.py` | `remediation/claim.json`을 만들어 이 폴더의 조치를 한 프로세스만 돌리게 합니다. 돌리는 프로세스가 30초마다 이 파일의 시각을 갱신합니다. 파일을 만든 프로세스가 같은 호스트에서 이미 끝났거나 파일이 600초 넘게 갱신되지 않았으면 다른 프로세스가 넘겨받습니다. |
| 2.6 | `remediation_log` | `sbmig/remediations/chain.py` | 조치가 도는 동안 `remediation/remediation.log`에 DEBUG 로그를 덧붙입니다. 비밀 값과 실행 폴더의 절대 경로는 지우고 씁니다. |
| 3 | `_start` | `sbmig/remediations/chain.py` | 이관이 끝난 프로젝트로 조치를 처음 시작합니다. 프로젝트를 ZIP으로 묶어 접수하고, 첫 상태를 저장한 뒤 `_drive`를 부릅니다. |
| 3.1 | `clean_targets` | `sbmig/remediations/chain.py` | 이관이 넘긴 빌드 대상 폴더를 프로젝트 기준 상대 경로로 바꿉니다. 중복된 경로, 빈 값, 프로젝트 밖 경로는 뺍니다. 대상이 루트 하나뿐이면 빈 목록을 돌려주고, 이때는 루트에서 한 번 빌드합니다. |
| 3.2 | `source_zip` | `sbmig/remediations/chain.py` | 이관이 끝난 프로젝트를 조치에 넘길 ZIP으로 묶습니다. `.git/`, `.sbmig/`, 빌드가 만든 `target/`, 이관이 무시하기로 한 폴더는 뺍니다. 프로젝트 내용이 같으면 ZIP의 바이트도 같습니다. 링크는 넣지 않고 저널에 `remediation_symlink_skipped`를 남깁니다. |
| 3.3 | `accept_zip` | `sbmig/remediations/intake.py` | ZIP을 검사하고 풀어 조치의 작업 폴더를 만듭니다(3절). 접수가 거부되면 조치는 FAILED로 저장되고 끝납니다. 이때 사유는 거부 코드입니다. |
| 3.4 | `new_state` | `sbmig/remediations/graph.py` | 조치의 첫 상태를 만듭니다. 상태는 `QUEUED`, 라운드는 1, 시작할 노드는 `next_node=baseline_build`이고, 정책 해시(서버의 조치 설정으로 만든 해시)를 함께 담습니다. |
| 4 | `_drive` | `sbmig/remediations/chain.py` | 조치 그래프를 끝까지 돌리고 마지막 상태를 돌려줍니다. `run_remediation`을 부른 뒤 `_baseline_outcome`, `_budget_outcome`, `_ended`를 차례로 부릅니다. |
| 4.1 | `_Budget.wrap` | `sbmig/remediations/chain.py` | 중지 요청을 확인하는 함수를 감싸, 시간 한도를 넘겨도 참을 돌려주게 만듭니다. 한도는 `remediation.chain_budget_minutes`입니다. 남은 시간을 돌려주는 `time_left`도 붙입니다. 수정 루프는 이 함수로 쓸 수 있는 시간을 정합니다. |
| 4.2 | `_baseline_outcome` | `sbmig/remediations/chain.py` | 이관의 최종 빌드는 통과했는데 같은 프로젝트의 조치 전 빌드가 실패했으면 그 사실을 `state.json`의 `message` 앞에 적습니다. 비교해 볼 두 빌드 로그의 위치도 함께 적고, 저널에 `remediation_baseline_differs`를 남깁니다. |
| 4.3 | `_budget_outcome` | `sbmig/remediations/chain.py` | 시간 한도 때문에 STOPPED가 된 실행의 사유를 `chain_budget`으로 바꾸고 보고서를 다시 씁니다. |
| 4.4 | `_ended` | `sbmig/remediations/chain.py` | 저널에 `remediation_end`를 남기고, 상태, 사유, 메시지를 `sbmig.log`에 한 줄로 씁니다. |

읽는 것 / 쓰는 것: 이관 실행 폴더의 `remediation/` 아래를 모두 씁니다. 조치 id는 이관 run id와 같습니다. 이관
저널(`journal.jsonl`, 실행이 한 일을 한 줄씩 적는 파일)에는 `"scope": "remediation"`이 붙은 줄이 남습니다.
`remediation_start`, `remediation_skipped`, `remediation_end`가 대표적이고 전체 목록은 23절에
있습니다. `<이관 실행 폴더>/outside-build.json`은 수정 루프가 읽습니다(13절).

멈추거나 실패하는 경우: 조치가 실패해도 이관의 성공 여부와 종료 코드는 바뀌지 않습니다. `readiness`가 문제를 찾으면 조치는 돌지
않습니다. 저널에 `remediation_skipped`만 남고, 여기에는 빠진 설정의 이름만 들어갑니다. 예외가 나면 `_error`가 상태를
FAILED `internal_error`로 저장하고 `remediation_error`를 남깁니다.

## 2. 시작점 B: 실행 방식 `remediation`(취약점 조치만)

언제 도는지: 웹에서 「취약점 해결」로 업로드했을 때 돕니다. 이때 엔진은 intake, remediation, finalize 세 노드만
돌립니다([01-entry.md](01-entry.md)). intake 노드는 프로젝트를 고치지 않습니다. 이관 단계는 돌지 않고 KB(이관이
고친 방법을 저장하는 폴더)도 읽거나 쓰지 않습니다. `remediation.after_migration`과
`remediation.trusted_projects`는 보지 않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator.step_remediation` | `sbmig/loop/orchestrator.py` | 조치만 하는 실행에서 조치를 시작합니다. 빌드할 폴더와 빼고 빌드할 pom을 정하고 `chain.run_only`를 부릅니다. 조치 상태가 `SUCCEEDED`일 때만 실행이 성공입니다. |
| 1.1 | `Orchestrator._remediation_scope` | `sbmig/loop/orchestrator.py` | 어떤 폴더를 빌드하고 어떤 pom을 뺄지 정합니다. 맨 위에 `pom.xml`이 있으면 루트에서 한 번 빌드하면 되므로 빈 목록 둘을 돌려줍니다. 없으면 이관이 빌드하는 것과 같은 폴더를 씁니다. |
| 1.1.1 | `plan_aggregator` | `sbmig/analyze/aggregator.py` | 루트 pom이 없는 프로젝트에서 이관이 만들 루트 pom을 미리 계획합니다. 계획의 `modules`가 빌드 대상이 되고, `pom_only`와 `excluded`가 뺄 pom이 됩니다. 프로필 안에서만 나열된 모듈과 `<parent>`로만 이어진 pom의 폴더도 `modules`에 들어 있습니다. 좌표가 같아 루트 pom에 넣지 않은 pom(`profile_skipped`)의 폴더도 빌드 대상입니다. |
| 1.1.2 | `Orchestrator._remediation_unlisted` | `sbmig/loop/orchestrator.py` | `plan_aggregator`가 루트 pom 계획을 돌려주지 않은 프로젝트의 빌드 대상을 정합니다. 서로 묶이지 않은 서비스들이 한 ZIP에 든 프로젝트가 그렇습니다. 어떤 `<modules>`에도 들어 있지 않은 pom의 폴더를 하나씩 빌드합니다. |
| 1.2 | `Orchestrator._remediation_source` | `sbmig/loop/orchestrator.py` | 조치에 넘길 원본을 정합니다. 올린 ZIP을 그대로 넘기고, ZIP이 아니면 프로젝트 폴더를 넘깁니다. |
| 2 | `run_only` | `sbmig/remediations/chain.py` | 이관 없이 조치만 돌리는 시작 함수입니다. `state.json`이 이미 있는지, `readiness`가 문제를 찾았는지, 폴더를 점유할 수 있는지 차례로 보고 `_start_only`를 부릅니다. `readiness`가 문제를 찾았으면 `RemediationNotReady`를 던지고, 그 밖의 예외는 던지지 않습니다. |
| 2.1 | `readiness` | `sbmig/remediations/chain.py` | 1절과 같습니다. |
| 2.2 | `RunClaim.acquire` | `sbmig/remediations/chain.py` | 1절과 같습니다. 다른 프로세스가 이미 점유했으면 FAILED 상태를 돌려주되 저장하지는 않습니다. |
| 3 | `_start_only` | `sbmig/remediations/chain.py` | 조치만 하는 실행을 처음 시작합니다. 원본을 접수하고, `flow`, `left_out`, `jdk`를 담은 첫 상태를 저장한 뒤 `_drive(chained=False)`를 부릅니다. |
| 3.1 | `zip_targets` | `sbmig/remediations/chain.py` | 빌드 대상 경로를 ZIP 안의 경로에 맞춥니다. ZIP이 프로젝트를 폴더 하나로 감쌌으면 대상마다 그 폴더 이름을 앞에 붙입니다. |
| 3.2 | `_with_zip_prefix` | `sbmig/remediations/chain.py` | 뺄 pom의 경로에도 같은 앞부분을 붙입니다. |
| 3.3 | `accept_zip` | `sbmig/remediations/intake.py` | 올린 ZIP을 바이트 그대로 접수합니다(3절). |
| 3.4 | `_choose_jdk` | `sbmig/remediations/chain.py` | 이 실행이 빌드에 쓸 JDK를 한 번 고르고(4절) 저널에 `remediation_jdk`를 남깁니다. |
| 3.5 | `_drive` | `sbmig/remediations/chain.py` | 1절과 같습니다. 다만 `remediation_only=True`로 그래프를 돌립니다. 그래야 수정 루프가 LLM 프롬프트에 "이관은 하지 않는다"는 범위 설명(4절의 `remediation_scope_facts`)을 넣습니다. |
| 4 | `Orchestrator._finalize_remediation` | `sbmig/loop/orchestrator.py` | 조치만 한 실행이 끝날 때 실행 폴더에 짧은 보고서 `report.md`, `report.json`을 쓰고 출력 파일의 경로를 적습니다. 오류 목록, KB 기록, `changes.patch`는 만들지 않습니다. 결과 ZIP은 `remediation/` 아래의 것을 씁니다. |

읽는 것 / 쓰는 것: 상태에 `state.flow = "remediation"`, `state.left_out`(뺀 pom), `state.jdk`를 씁니다. 저널에는
`remediation_build_targets`를 남기고, `left_out`은 비어 있지 않을 때만 넣습니다.

멈추거나 실패하는 경우: `readiness`가 문제를 찾으면 시작하지 않습니다. 플래그(보고서에 붙는 표시)
`remediation:not-ready`가 붙고 종료 코드는 3입니다. 올린 그대로 빌드되지 않으면 검사하기 전에 FAILED
`baseline_build_failed`로 끝납니다. 결과 줄은
`SBMIG-RESULT … flow=remediation … remediation=<상태>`입니다. 종료 코드는 SUCCEEDED면 0, 그 밖의
저장된 상태면 2입니다.

## 3. 시작점 C: `POST /api/remediations`와 접수

언제 도는지: 웹 서버가 `in-process` 모드일 때 ZIP 하나를 따로 올리면 돕니다. Job 모드에서는 409
`not_available`로 거절합니다. Job 모드는 실행마다 쿠버네티스 Job(`k8s-job`)이나 자식 프로세스(`local-job`)를
따로 띄우는 방식입니다. HTTP 경로와 화면은 [01-entry.md](01-entry.md)가 설명합니다. 이 시작점은 빌드 대상을 넘기지
않으므로, 맨 위에 pom이 없는 ZIP은 접수에서 `no_pom`으로 거절됩니다. 접수 단계(`accept_zip`)는 세 시작점이 모두 함께
씁니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `create_router` | `sbmig/remediations/api.py` | 웹 서버에 `/api/remediations` 경로들을 만듭니다. POST 요청이 오면 크기를 확인하고 `RemediationManager.submit`을 부릅니다. |
| 2 | `RemediationManager.submit` | `sbmig/remediations/service.py` | 업로드 하나를 접수해 대기열에 넣습니다. 설정을 읽고, `readiness`를 부르고, ZIP을 검사하고, 첫 `state.json`을 저장한 뒤 대기열에 넣습니다. ZIP 검사나 상태 저장이 실패하면 작업 폴더를 지웁니다. |
| 2.1 | `RemediationManager.readiness` | `sbmig/remediations/service.py` | 조치를 시작하지 못하게 막는 문제를 이름만 모아 돌려줍니다. `remediation.trusted_projects`가 참이 아니면(기본은 거짓) 그것이 첫 문제로 들어갑니다. 문제가 하나라도 있으면 `NotReady`(503)로 거절합니다. |
| 2.2 | `accept_zip` | `sbmig/remediations/intake.py` | 올린 ZIP을 풀어도 되는지 검사하고 작업 폴더에 풉니다. 풀기 전에 항목의 이름, 개수, 크기, 압축률, 겹치는 이름, 심볼릭 링크를 봅니다. 통과하면 `original/source.zip`(읽기 전용), `original/manifest.json`, `accepted/`를 만듭니다. manifest는 조치가 다룰 파일의 목록입니다. |
| 2.2.1 | `_validate` | `sbmig/remediations/intake.py` | ZIP의 모든 항목을 검사하고 프로젝트 루트(`project_root`)를 정합니다. 루트 pom이 없고 빌드 대상도 받지 않았으면 `no_pom`으로 거부합니다. |
| 2.2.2 | `build_output_paths` | `sbmig/remediations/intake.py` | 올린 파일 가운데 `pom.xml` 옆의 `target/` 아래에 있는 것을 찾습니다. 경로 앞쪽에 `src`가 있으면 찾지 않습니다. `accept_zip`은 찾은 파일을 manifest에서 뺍니다. 뺀 개수는 `IntakeResult.build_output_files`에 남깁니다. |
| 2.2.3 | `_extract` | `sbmig/remediations/intake.py` | 검사를 통과한 항목을 작업 폴더에 풉니다. 모두 일반 파일로만 풉니다. |
| 2.3 | `policy_hash` | `sbmig/remediations/planner.py` | 제안을 바꿀 수 있는 서버 설정으로 해시를 만듭니다. `remediation.policy`, `failed_candidate`, `ignore_actions`, 사내 아티팩트의 g:a와 사내 프레임워크 패턴이 들어갑니다. `module_overrides`는 거짓일 때만 들어갑니다. |
| 2.4 | `new_state` | `sbmig/remediations/graph.py` | 첫 상태(`QUEUED`, 라운드 1)를 만듭니다. |
| 3 | `RemediationManager._dispatch` | `sbmig/remediations/service.py` | 대기열에서 조치를 하나씩 꺼내 실행합니다. 한 프로세스 안에서 Maven이 겹쳐 돌지 않게 하려는 것입니다. |
| 4 | `RemediationManager._execute` | `sbmig/remediations/service.py` | 꺼낸 조치 하나를 끝까지 돌립니다. 폴더를 점유하고 노드들이 쓸 객체 묶음(`Components`)을 만든 뒤 `run_remediation`을 부릅니다. 서버가 종료되어 멈췄으면 `INTERRUPTED`로 저장합니다. |
| 4.1 | `RunClaim.acquire` | `sbmig/remediations/chain.py` | 1절과 같습니다. |

읽는 것 / 쓰는 것: `<웹 out>/_remediations/<id>/`에 쓰고 저널에 `remediation_submitted`를 남깁니다.
이 시작점에는 `chain._Budget`이 없어 전체 시간 한도가 없습니다. 그래서 수정 루프는 자기 상한
`remediation.fix_loop_max_minutes`만 지킵니다.

멈추거나 실패하는 경우: 접수가 거부되면 HTTP 400과 거부 코드로, 크기를 넘기면 413으로, `readiness`가 문제를 찾으면 503
`not_ready`로 답합니다. 어느 경우에도 작업 폴더는 남지 않습니다.

## 4. JDK 고르기(조치만 하는 실행)

언제 도는지: 시작점 B에서 `build.asis_java_home`(올린 그대로의 프로젝트를 빌드할 JDK의 폴더)이 설정되어 있을 때만 돕니다.
시작점 A와 C는 서버 JDK로 빌드하고 `state.jdk`는 None입니다. 고른 JDK는 상태에 저장하고, 조치 전 빌드와 모든 수정본 빌드가
같은 JDK를 씁니다. 다만 올린 프로젝트에 맞춘 JDK로 조치 전 빌드가 끝까지 돌고 실패했을 때는 서버 JDK로 한 번 더 빌드합니다(6절).

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `choose` | `sbmig/remediations/jdk.py` | 이번 실행이 빌드에 쓸 JDK를 고릅니다. 보통은 `build.asis_java_home`의 JDK를 씁니다. 그 JDK를 쓸 수 없거나(폴더나 `bin/javac`가 없음, 버전을 읽지 못함, Maven이 시작되지 않음) 프로젝트의 Java 수준이 그 JDK보다 높으면 서버 JDK를 고릅니다. 예외를 던지지 않습니다. |
| 1.1 | `project_level` | `sbmig/remediations/jdk.py` | 올린 pom에서 프로젝트의 Java 수준(메이저 버전)을 읽습니다. 선언이 없으면 None을 돌려줍니다. |
| 1.2 | `server_major` | `sbmig/remediations/jdk.py` | 서버 JDK의 메이저 버전을 돌려줍니다. |
| 2 | `_Holder.apply_jdk` | `sbmig/remediations/graph.py` | 그래프가 시작할 때, 상태에 저장된 JDK 폴더를 Maven 게이트웨이에 알려 줍니다. |
| 2.1 | `ServerMaven.use_java_home` | `sbmig/remediations/maven.py` | 이후 `ServerMaven`의 빌드와 `dependency:tree`가 쓸 JDK 폴더를 정합니다. 빈 값을 주면 서버 JDK를 씁니다. `readiness`는 계속 서버 JDK를 점검합니다. |
| 3 | `_stored_jdk_unusable` | `sbmig/remediations/graph.py` | 재개할 때 저장된 JDK를 아직 쓸 수 있는지 다시 확인합니다. 쓸 수 없으면 다른 JDK로 바꾸지 않고 FAILED `not_ready`로 끝낸 뒤 보고서를 씁니다. |
| 3.1 | `record_problem` | `sbmig/remediations/jdk.py` | `state.jdk`의 필드가 제 형식인지 확인합니다. 메이저 버전이 숫자가 아니거나 폴더가 절대 경로가 아니면 읽을 수 없는 기록이라는 문장을 돌려줍니다. |
| 3.2 | `recheck` | `sbmig/remediations/jdk.py` | 저장된 JDK가 그대로 있는지 확인합니다. 기록에 폴더가 없으면 서버 JDK를 쓰는 실행이므로 바로 통과합니다. 폴더가 있으면 그 폴더와 `bin/javac`(Windows는 `javac.exe`)가 남아 있는지, 그 JDK로 Maven이 시작되는지 봅니다. 메이저 버전을 읽을 수 있으면 저장된 값과 같은지도 봅니다. |
| 4 | `build_cfg` | `sbmig/remediations/jdk.py` | 수정 루프에 넘길 설정을 만듭니다. 원래 설정을 복사해 JDK만 이 실행의 것으로 바꿉니다. |
| 5 | `remediation_scope_facts` | `sbmig/remediations/jdk.py` | 수정 루프의 프롬프트에 넣을 "Scope of this run" 줄을 만듭니다. Java 수준, 빌드하는 JDK, 올린 버전, 고쳐도 되는 것을 적어 줍니다. |

읽는 것 / 쓰는 것: 상태의 `state.jdk`(`BuildJdk`: `major`, `home`, `source`, `level`, `server_major`,
`asis_major`, `why`, `tried`)를 쓰고, 저널에 `remediation_jdk`, `remediation_jdk_fallback`,
`remediation_jdk_fallback_done`, `remediation_jdk_no_verdict`, `remediation_jdk_unusable`을 남깁니다.

멈추거나 실패하는 경우: 재개할 때 저장된 JDK를 쓸 수 없으면 FAILED `not_ready`로 끝납니다(메시지 "the JDK this run builds with
… can no longer be used"). 보고서와 화면에는 JDK 폴더 경로와 설정 이름을 내보내지 않습니다(`public_view`).

## 5. 그래프 실행과 노드 경계

언제 도는지: 세 시작점이 모두 `run_remediation`을 불러 그래프를 돌립니다. 재개할 때도 같은 함수를 부르고,
`state.next_node`부터 다시 시작합니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `run_remediation` | `sbmig/remediations/graph.py` | 조치 하나를 저장된 위치부터 끝까지 돌립니다. 먼저 결과 ZIP을 바꾸다 만 표식 파일이 있으면 `recover_delivery`가 기록을 맞춥니다. 이미 끝난 상태면 빠진 보고서만 쓰고, 아니면 그래프를 만들어 돌립니다. 그래프의 재귀 한도는 100 + 20 × `max_rounds`입니다. |
| 1.1 | `recover_delivery` | `sbmig/remediations/graph.py` | 결과 ZIP을 바꾸던 도중에 끝난 실행을 바로잡습니다. 바꾸는 중이라는 표식 `delivery/.result.next.json`이 남았고 `result.zip`이 이미 새 ZIP이면 `state.delivery`와 `delivery.json`을 새 ZIP의 값으로 씁니다. 아니면 앞 결과 ZIP을 그대로 둡니다. 임시 파일은 지웁니다. |
| 1.2 | `repair_final` | `sbmig/remediations/graph.py` | 이미 끝난 조치에서 결과 ZIP 기록을 맞추고 빠진 보고서를 씁니다. `recover_delivery`와 `write_pending_report`를 부르고, 상태, 사유, 메시지는 그대로 둡니다. |
| 1.3 | `_recover_accepted` | `sbmig/remediations/graph.py` | `accepted/` 폴더를 새것으로 바꾸다가 끊겼을 때 되살립니다. 교체는 이름을 두 번 바꾸는 방식이라 그 사이에 끊기면 폴더가 없을 수 있습니다. 이때 `accepted.new`나 `accepted.old`로 복구합니다. |
| 1.4 | `_stored_jdk_unusable` | `sbmig/remediations/graph.py` | 4절에서 설명합니다. |
| 2 | `build_graph` | `sbmig/remediations/graph.py` | 노드들을 이어 그래프를 만듭니다. `START → route`로 시작하고, `route`는 조건에 따라 어느 노드로든 갈 수 있습니다. 각 노드도 다른 노드나 END로 갈 수 있고, 다음 노드는 노드 함수가 돌려준 이름으로 정합니다. |
| 2.1 | `build_graph` | `sbmig/remediations/graph.py` | 어느 노드부터 돌지 정하는 안쪽 함수 `route`를 만듭니다. `state.next_node`가 그래프에 있는 노드 이름이면 그 노드로 가고, 없는 이름이면 `baseline_build`로 갑니다. 끝 상태면 END로 보냅니다. |
| 3 | `_wrap` | `sbmig/remediations/graph.py` | 노드 함수를 감싸, 모든 노드의 앞뒤에서 상태와 저널을 쓰게 합니다. 먼저 중지 요청을 확인합니다. 없으면 `state.json`에 RUNNING을, 저널에 `node_start`를 쓰고 노드를 실행합니다. 끝나면 `node_end`를 쓰고 `next_node`를 저장합니다. `report` 노드에서는 중지 요청을 보지 않고 RUNNING도 쓰지 않습니다. |
| 3.1 | `_Holder.halt` | `sbmig/remediations/graph.py` | 조치를 대기 상태로 멈춥니다. 중지 요청이면 STOPPED `stop_requested`가 되고 저널에 `stopped`가 남습니다. 보고서는 쓰지 않습니다. |
| 3.2 | `_Holder.finish` | `sbmig/remediations/graph.py` | 조치의 끝 상태를 정하고 다음 노드로 `report`를 돌려줍니다. 실패를 허용한 실행이면 사유를 다시 고릅니다(19절). |
| 3.3 | `scrub_message` | `sbmig/remediations/graph.py` | 사람에게 보일 예외 문장에서 비밀 값, URL의 계정 정보, 실행 폴더의 절대 경로를 지웁니다. |
| 3.4 | `_Holder.save` | `sbmig/remediations/graph.py` | 지금 상태를 디스크에 저장합니다. `updated`에 시각을 찍고 `state.json`을 통째로 바꿔 씁니다. |

다음 노드는 이렇게 정해집니다. 노드 함수가 다음 노드 이름을 돌려주면 `_wrap`이 그 이름을 `state.next_node`에 넣고 저장한 뒤
그 노드로 갑니다. None을 돌려주면 대기 상태로 멈춘 것이므로 END로 갑니다. 예외가 나면 FAILED로 정하고 `report`로 갑니다.
이때 사유는 예외에 따라 다릅니다. `NotReady`는 예외가 가진 코드, `DeliveryNotWritten`과
`DeliveryRecordNotWritten`은 `internal_error`, `ScanSourceChanged`는
`zip_hash_mismatch`, 그 밖은 `internal_error`입니다. `report` 노드는 실패해도 다시 `report`로 가지
않고 늘 END로 갑니다.

읽는 것 / 쓰는 것: 노드가 바뀔 때마다 `state.json`을 쓰고, `journal.jsonl`에 `node_start`, `node_end`, `stopped`를
남깁니다.

멈추거나 실패하는 경우: 중지 요청은 노드 사이, 빌드 직전, IVAS 조회 중, 수정 루프의 시도 사이(LLM 요청 앞)에서 확인합니다. Maven 빌드가 도는 도중에는
끊지 않습니다.

## 6. `baseline_build`: 조치 전 빌드

언제 도는지: 늘 첫 번째로 도는 노드입니다. 재개할 때는 `next_node`가 이 노드일 때만 다시 돕니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_baseline_build` | `sbmig/remediations/graph.py` | 아무것도 고치지 않은 프로젝트가 빌드되는지 먼저 확인하는 노드입니다. `readiness`로 Maven과 JDK를 점검하고, `check_boundary`로 프로젝트 파일을 검사하고, 프로젝트를 복사해 그 사본을 빌드합니다. 빌드가 통과하면 `baseline_scan`으로 갑니다. |
| 1.1 | `ServerMaven.readiness` | `sbmig/remediations/maven.py` | 서버의 Maven, JDK, settings.xml로 빌드할 수 있는지 점검합니다. `build.mvn`이 `mvnw`가 아닌지, Maven이 도는지, JDK가 `build.require_java_major`(기본 21)인지, `build.extra_args`에 쓸 수 없는 인자가 없는지 봅니다. settings.xml이 있고 읽히는지, 승인된 저장소 호스트가 있는지도 봅니다. 문제가 있으면 FAILED `not_ready`로 끝납니다. |
| 1.2 | `check_boundary` | `sbmig/remediations/intake.py` | 프로젝트 안에 서버의 Maven 실행 제한을 벗어나게 하는 파일이나 선언이 있는지 찾습니다. 이 문서에서는 이것을 실행 경계 검사라고 부릅니다. 아무것도 실행하지 않고 `.mvn/` 설정, `mvnw`, 승인되지 않은 저장소, 링크, 읽을 수 없는 pom을 봅니다. 빌드가 읽지 않는 pom(빌드 대상의 모듈도 부모도 아닌 pom)은 깨져 있어도 `ignore`로 적고 넘어갑니다. `refuse`가 하나라도 있으면 FAILED `execution_boundary_refused`로 끝납니다. |
| 1.2.1 | `_check_pom` | `sbmig/remediations/intake.py` | pom 하나에 적힌 라이브러리 저장소와 플러그인 저장소가 승인된 곳인지 확인합니다. 승인된 호스트는 `remediation.allowed_repository_hosts`이고, 비어 있으면 서버 settings.xml의 호스트입니다. 승인되지 않은 저장소가 있으면 `remediation.foreign_repository`를 따릅니다. `refuse`(기본)면 조치를 거부하고, `ignore`면 기록만 하고 계속합니다. 배포 주소(`distributionManagement`)는 보지 않습니다. |
| 1.3 | `copy_tree` | `sbmig/remediations/intake.py` | `accepted/`에서 manifest에 있는 파일만 `baseline/tree/`로 복사합니다. 빌드를 사본에서 돌려 `accepted/`에 `target/`이 생기지 않게 하려는 것입니다. |
| 1.4 | `ServerMaven.package` | `sbmig/remediations/maven.py` | 빌드 대상마다 `mvn clean package -Dmaven.test.skip=true`를 돌립니다. 종료 코드가 0이고 로그에 BUILD SUCCESS가 있어야 통과입니다. 대상 하나가 실패하면 거기서 멈춥니다. |
| 1.4.1 | `ServerMaven.target_runs` | `sbmig/remediations/maven.py` | 대상마다 어느 폴더에서 어떤 인자로 빌드할지 정합니다. 대상이 없으면 루트에서 한 번 돌립니다. 대상이 루트의 `<modules>`에 있으면 `-pl <대상> -am`으로, 아니면 그 폴더 안에서 돌립니다. 이관과 같은 규칙입니다. |
| 1.4.2 | `ServerMaven._run_with_update_retry` | `sbmig/remediations/maven.py` | 전에 실패한 다운로드가 캐시에 남아 빌드가 실패했으면 `-U`를 붙여 한 번 더 돌립니다(`remediation_negative_cache_retry`). |
| 1.4.3 | `ServerMaven._check_project_mvn` | `sbmig/remediations/maven.py` | 프로젝트에 `.mvn` 설정이 있으면 저널에 `maven_project_config`를 남겨 알립니다. |
| 1.5 | `_Holder.build_outcome` | `sbmig/remediations/graph.py` | 빌드 결과를 `state.json`에 저장하기 전에 경로와 비밀 값을 고칩니다. 로그 경로는 실행 폴더 기준으로 바꾸고, 요약에서는 비밀 값과 서버 경로를 가립니다. |
| 1.6 | `_asis_without_verdict` | `sbmig/remediations/graph.py` | `build.asis_java_home`의 JDK로 돌린 빌드가 시간 초과나 실행 오류로 Maven의 결과 없이 끝나면 조치를 FAILED로 끝냅니다. 그 시도를 `state.jdk.tried`에 적고, 서버 JDK로 다시 빌드하지 않습니다. |
| 1.7 | `_record_asis_attempt` | `sbmig/remediations/graph.py` | 올린 프로젝트에 맞춘 JDK의 빌드가 끝까지 돌고 실패했을 때, 그 시도를 기록하고 서버 JDK로 바꿉니다. 바꾼 상태는 바로 저장합니다. |
| 1.8 | `_baseline_on_server_jdk` | `sbmig/remediations/graph.py` | 서버 JDK로 조치 전 빌드를 한 번 더 돌립니다. 로그는 `baseline/build-jdk<N>.log`입니다. 재개했을 때 첫 JDK의 시도가 이미 기록되어 있으면 첫 빌드를 건너뛰고 이 빌드만 하며, 복사본도 새로 만들지 않습니다. |
| 1.9 | `build_errors` | `sbmig/remediations/maven.py` | 실패한 빌드 로그에서 서로 다른 오류가 몇 개인지 셉니다. 실패를 허용한 실행은 이 수를 저널의 `remediation_baseline_failed`에 남깁니다. |
| 1.10 | `_both_jdks_failed` | `sbmig/remediations/graph.py` | 두 JDK로 모두 실패했을 때의 상태 메시지를 만듭니다. JDK마다 첫 오류를 붙입니다. |

읽는 것 / 쓰는 것: `accepted/`를 읽고 `baseline/tree/`와 `baseline/build.log`를 씁니다. 대상이 여럿이면 로그 이름은
`build-<대상>.log`입니다. 상태에는 `state.boundary`, `state.baseline_build`, `state.jdk.tried`를 씁니다.

멈추거나 실패하는 경우: FAILED `not_ready`, FAILED `execution_boundary_refused`, FAILED
`baseline_build_failed`로 끝날 수 있습니다. 실행 경계 검사가 `unparsable_pom`으로 거부하면 메시지의 pom 경로
뒤에 읽지 못한 이유가 붙습니다. 빌드 중에 중지 요청이 오면 STOPPED입니다. `state.baseline_tolerated`가 참인
실행(시작점 A의 사내 프레임워크 실행)은 빌드가 끝까지 돌고 실패했으면 그 사실만 기록하고 `baseline_scan`으로 갑니다. 이 문서에서
"실패를 허용한다"는 이것을 말합니다. 시간 초과나 실행 실패는 나중에 비교할 로그가 없어 허용하지 않습니다. 시작점 A에서 이관 빌드는 통과했는데
여기서 실패하면 `_baseline_outcome`이 메시지 앞에 두 로그를 비교하라는 문장을 붙입니다.

## 7. `baseline_scan`: 조치 전 IVAS 검사

언제 도는지: 조치 전 빌드가 통과했거나 그 실패를 허용한 뒤에 돕니다. IVAS에 올리는 ZIP은 둘 중 하나입니다. 접수가 `target/`의
파일을 뺐으면 `accepted/`를 묶은 `original/scan-source.zip`이고, 아니면 올린 원본
`original/source.zip`입니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_baseline_scan` | `sbmig/remediations/graph.py` | 조치 전 프로젝트를 IVAS로 검사해 무엇을 고쳐야 하는지 알아내는 노드입니다. 올릴 ZIP의 sha256을 확인한 뒤 검사합니다. 조치 대상이 있으면 `inventory`로 갑니다. 없으면 원본을 결과 ZIP으로 두고 `evaluate`로 갑니다. |
| 1.1 | `_Holder.scan_source` | `sbmig/remediations/graph.py` | IVAS에 올릴 ZIP과 그 sha256을 정합니다. 검사용 ZIP을 처음 만들면 sha256을 `state.scan_source_sha256`에 저장하고 `scan_source_made`를 남깁니다. 나중에 다시 만든 ZIP의 sha256이 다르면 `ScanSourceChanged`를 던집니다. |
| 1.1.1 | `freeze_delivery` | `sbmig/remediations/intake.py` | manifest에 있는 파일만 담아 ZIP을 만듭니다. 순서를 정렬하고 시각과 권한을 고정하므로, 입력이 같으면 바이트도 같습니다. |
| 1.2 | `_stored_baseline` | `sbmig/remediations/graph.py` | 같은 ZIP을 이미 검사했는지 봅니다. sha256이 같고 끝까지 마친 검사가 저장되어 있으면 다시 올리지 않고 그 결과를 씁니다(`baseline_scan_reused`). |
| 1.3 | `_Holder.scan` | `sbmig/remediations/graph.py` | IVAS 검사를 한 번 돌리면서 같은 ZIP이 두 번 올라가지 않게 기록을 남깁니다. 올리기 전에 `pending_upload`를, 접수되면 `pending_receipt`를 저장하고, 검사가 끝나면 둘 다 지웁니다. |
| 1.3.1 | `run_scan` | `sbmig/remediations/ivas.py` | IVAS에 ZIP을 올리고, 분석이 끝날 때까지 상태를 묻고, 결과를 읽습니다. 저장된 접수 정보가 있으면 올리지 않습니다. 결과는 요약과 상세 목록의 모든 쪽을 읽은 뒤 두 개수를 대조합니다. 올라갔는지 알 수 없을 때만 `IvasUploadUncertain`을 밖으로 던지고, 다른 실패는 미완료 결과로 돌려줍니다. |
| 1.3.1.1 | `IvasHttpClient.upload` | `sbmig/remediations/ivas.py` | ZIP을 IVAS에 한 번만 올립니다. 실패해도 재시도하지 않습니다. 올라갔는지 알 수 없으면 `IvasUploadUncertain`을 던집니다. |
| 1.3.1.2 | `IvasHttpClient.status` | `sbmig/remediations/ivas.py` | IVAS에 분석 상태를 한 번 묻고 받은 상태 코드를 그대로 돌려줍니다. 부른 쪽은 `ivas_poll_seconds`마다 다시 묻고, `ivas_analysis_timeout_minutes`까지 기다립니다. |
| 1.3.1.3 | `IvasHttpClient.summary` | `sbmig/remediations/ivas.py` | 검사 요약에서 범주별 취약점 개수를 읽습니다. |
| 1.3.1.4 | `_all_pages` | `sbmig/remediations/ivas.py` | 라이브러리, SW, 파일 컴포넌트, 매칭 파일의 상세 목록을 마지막 쪽까지 모두 읽습니다. |
| 1.3.1.5 | `_library_findings` | `sbmig/remediations/ivas.py` | 라이브러리 목록의 행을 취약점 목록으로 바꿉니다. 같은 키로 여러 번 온 행은 취약점 하나로 합칩니다. |
| 1.3.1.6 | `_reconcile` | `sbmig/remediations/ivas.py` | 요약에 적힌 개수와 실제로 읽은 상세 목록이 맞는지 대조합니다. 대조 방식은 `ivas_summary_check`(`exact` 또는 `nonzero`)로 정하고, 다르면 `summary_mismatch`로 남깁니다. 상세 목록을 읽지 않는 범주에 건수가 있으면 `unhandled_categories`를 따릅니다. `report`면 `ScanResult.unhandled`에 담고 메모만 남기며, `incomplete`면 `summary_mismatch`로 남깁니다. |
| 1.3.2 | `count_view` | `sbmig/remediations/ivas.py` | 저장해 둔 검사 결과를 지금의 `file_components` 설정에 맞춰 읽습니다. 설정이 `count`면 파일 목록을 다 읽지 못한 검사는 미완료로 봅니다. |
| 1.4 | `_Holder.split` | `sbmig/remediations/graph.py` | 검사 결과를 조치 대상과 `ignore_actions`로 제외한 항목으로 나눕니다. `report` 모드의 파일 컴포넌트는 어느 쪽에도 넣지 않습니다. 모르는 조치 코드는 조치 대상으로 보고 `ivas_action_unknown`을 남깁니다. |
| 1.5 | `_Holder.deliver_original` | `sbmig/remediations/graph.py` | 바꿀 것이 없을 때 검사한 ZIP을 그대로 라운드 0의 결과 ZIP으로 둡니다. 재검사는 따로 하지 않고 조치 전 검사를 `final_scan`으로 씁니다. |
| 1.5.1 | `_Holder.install_delivery` | `sbmig/remediations/graph.py` | 결과 ZIP을 새것으로 바꿉니다. `result.zip`을 쓰는 함수는 이것뿐입니다(17절). |

읽는 것 / 쓰는 것: `scans/baseline.json`과 상태의 `state.baseline_scan`,
`state.pending_upload`, `state.pending_receipt`를 씁니다. 저널에는 `scan_receipt`,
`scan_resume`, `upload_uncertain`, `scan_stopped`, `scan_done`,
`file_findings_reported`, `ivas_upload`, `ivas_status`, `ivas_pages`,
`ivas_unhandled_categories`, `ivas_scan_done`을 남깁니다. IVAS 프로젝트 이름은
`ivas_project_name` 틀로 만듭니다(`graph.py`의 `ivas_project_name`, `ivas.py`의
`project_name`). 기본 틀은 `{project}-{date}`(입력한 프로젝트명과 날짜)라서 조치 전 검사와 재검사가 같은 이름으로
올라갑니다.

멈추거나 실패하는 경우:
- 업로드를 보냈는데 결과를 알 수 없으면 AWAITING_CONFIRMATION `upload_uncertain`으로 멈춥니다. 자동으로 다시 올리지 않습니다(21.2절,
  21.3절).
- 검사 중에 중지하면 STOPPED입니다. IVAS 쪽 분석은 취소하지 않습니다. 접수 정보가 있으면 재개할 때 다시 올리지 않고 그 분석을 이어서 조회합니다.
- 끝나지 않은 검사는 취약점 0건으로 보지 않습니다. INCOMPLETE `scan_incomplete`로 끝나고, 까닭은
  `scans/<라벨>.json`의 `incomplete_reasons`에 남습니다. 값의 예는 `analysis_failed`,
  `analysis_timeout`, `page_missing`, `total_mismatch`, `duplicate_result`,
  `summary_mismatch`, `unsupported_sw`, `http_error`, `id_mismatch`입니다. 값은
  `ivas.py`가 넣습니다.
- 원본이나 검사한 ZIP의 sha256이 다르면 FAILED `zip_hash_mismatch`로 끝납니다.

## 8. `inventory`: 어떤 pom이 그 버전을 정하나

언제 도는지: 라운드마다 맨 먼저 도는 노드입니다. 첫 라운드는 조치 전 검사를 보고 계획하고, 다음 라운드부터는 앞 라운드의 재검사를 보고 계획합니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_inventory` | `sbmig/remediations/graph.py` | 취약한 라이브러리마다 어느 pom의 어느 줄이 그 버전을 정하는지 알아내는 노드입니다. Maven이 실제로 고른 의존성(해석 결과)과 IVAS 검사 결과를 읽어 인벤토리(취약한 라이브러리와 그 버전을 정한 pom 줄의 목록)를 만들고 `plan`으로 갑니다. |
| 1.1 | `_Holder.before_tree` | `sbmig/remediations/graph.py` | 이번 라운드에서 비교 기준으로 삼을 폴더를 고릅니다. 앞에서 확정한 마지막 수정본을 쓰고, 없으면 `baseline/tree/`를 씁니다. |
| 1.2 | `ServerMaven.resolve` | `sbmig/remediations/maven.py` | 모듈마다 Maven이 실제로 고른 의존성과 pom에 선언된 플러그인을 읽습니다. 빌드 대상마다 `dependency:tree`를 돌립니다. 읽지 못한 모듈이 있으면 `complete=False`로 돌려줍니다. |
| 1.3 | `_Holder.load_scan` | `sbmig/remediations/graph.py` | 이번 라운드에서 고칠 취약점이 든 검사 결과 파일을 읽습니다. `final_scan`을 쓰고, 없으면 `baseline_scan`을 씁니다. |
| 1.4 | `_Holder.split` | `sbmig/remediations/graph.py` | 검사 결과에서 조치 대상만 골라 넘깁니다. |
| 1.5 | `inhouse_keys` | `sbmig/remediations/inhouse.py` | 사내 아티팩트의 목록을 설정에서 만듭니다. `remediation.inhouse_groups`에 적힌 묶음(`mandatory`, `optional`, `parents`, `framework`)의 g:a(groupId:artifactId)를 읽습니다. `framework`는 g:a 대신 패턴을 읽습니다. |
| 1.6 | `build_inventory` | `sbmig/remediations/inventory.py` | 취약점마다 어떤 의존성에서 왔는지 찾아 인벤토리를 만듭니다. 해석 결과와 g:a, 버전을 맞춰 보고 모듈마다 출처를 정합니다. 항목에는 Maven 표기를 쓰고, IVAS 표기가 다르면 `reported_*`에 남깁니다. 라이브러리가 아닌 항목과 g:a가 아닌 식별자는 프로젝트 안의 파일이면 `vendored`, 아니면 `unmapped`입니다. 파일 컴포넌트(`count` 모드)는 `vendored`입니다. |
| 1.6.1 | `_matching_gas` | `sbmig/remediations/inventory.py` | IVAS가 적은 이름에 맞는 Maven의 g:a를 찾습니다. 정확히 같은 것을 먼저 찾고, 없을 때만 대소문자를 무시하고 찾습니다. |
| 1.6.2 | `_classify` | `sbmig/remediations/inventory.py` | 모듈 하나가 쓰는 라이브러리의 버전이 어디에 적혀 있는지 찾아 이름을 붙입니다. 결과는 `direct_literal`, `direct_property`, `own_management`, `parent_managed`, `bom_managed`, `transitive` 가운데 하나입니다. 선언을 고쳐도 Maven이 쓰는 버전이 바뀐다고 할 수 없으면 `unmapped`로 둡니다. 꺼진 프로필에만 있거나, 한 `<dependencies>`에 두 번 선언됐거나, 버전 글자를 한 줄에서 찾지 못했거나, 값이 해석 결과와 다르거나, 식이나 내장 property를 쓴 경우입니다. 버전이 프로젝트 밖에서 정해지면 `_external`이 가립니다. |
| 1.6.2.1 | `_external` | `sbmig/remediations/inventory.py` | 버전이 프로젝트 밖의 pom에 적혀 있을 때 그것이 외부 부모 pom인지 import한 BOM(버전 목록만 담은 pom)인지 찾습니다. 부모도 BOM도 없으면 `unmapped`로 둡니다. |
| 1.6.4 | `inhouse_on_path` | `sbmig/remediations/inhouse.py` | 라이브러리가 들어온 의존 경로에 사내 아티팩트가 있는지 봅니다. |
| 1.6.5 | `_split_inhouse` | `sbmig/remediations/inventory.py` | 같은 라이브러리라도 사내 아티팩트를 거쳐 들어온 모듈과 그렇지 않은 모듈을 서로 다른 항목으로 나눕니다. |
| 1.6.6 | `_unresolved` | `sbmig/remediations/inventory.py` | Maven 해석 결과에 없는 라이브러리를 분류합니다. `plugin`, `vendored`, `unmapped` 순으로 맞는지 봅니다. |
| 1.6.7 | `split_patched_versions` | `sbmig/remediations/inventory.py` | IVAS가 알려 준 패치 버전 글자("2.12.7.1, 2.13.4.2")를 버전 목록으로 나눕니다. 한 취약점 안의 버전들은 그중 하나만 만족하면 되고(OR), 취약점이 여럿이면 모두 만족해야 합니다(AND). |
| 1.7 | `_Holder.round_state` | `sbmig/remediations/graph.py` | 이번 라운드의 기록(`RoundState`)을 찾아 돌려줍니다. 없으면 새로 만듭니다. |

읽는 것 / 쓰는 것: `rounds/<r>/before.json`에 해석 결과를, `rounds/<r>/inventory.json`에 항목별 `origin`,
`location`, `reason`, `sources`, `roots`를 씁니다. 맨 위 pom이 없는 프로젝트에서는 해석 결과의 `roots`(빌드 대상)를 인벤토리와
계획이 함께 씁니다.

멈추거나 실패하는 경우: 해석이 불완전하면 INCOMPLETE `manual_review`("Maven resolution incomplete")로 끝납니다. 검사가 없거나
미완료면 INCOMPLETE `scan_incomplete`, 인벤토리가 불완전하면 INCOMPLETE `manual_review`("inventory
incomplete")입니다.

## 9. `plan`: 제안과 잔여 만들기

언제 도는지: `inventory` 다음에 돕니다. 같은 라운드의 `plan.json`이 이미 있고 트리 해시와 정책 해시가 같으면 다시 만들지
않고 그대로 씁니다(`plan_reused`). 트리 해시는 프로젝트 파일 내용으로, 정책 해시는 서버의 조치 설정으로 만든 해시입니다.

### 9.1 계획 노드

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_plan` | `sbmig/remediations/graph.py` | 이번 라운드에 무엇을 어느 버전으로 올릴지 정하는 노드입니다. 해시를 비교해 저장된 계획을 다시 쓸지 정하고, 계획을 저장한 뒤, 잔여를 상태에 합칩니다. 적용할 제안이 있으면 `apply`로, 없으면 `evaluate`로 갑니다. |
| 1.1 | `tree_hash` | `sbmig/remediations/intake.py` | `accepted/`의 파일 내용으로 트리 해시를 만듭니다. manifest에 있는 파일만 봅니다. |
| 1.2 | `_current_policy_hash` | `sbmig/remediations/graph.py` | 지금 서버 설정으로 정책 해시를 구합니다. 상태에 저장된 값과 다르면 `policy_changed`를 남기고 계획을 새로 만듭니다. |
| 1.3 | `_ineffective_key` | `sbmig/remediations/graph.py` | 앞 라운드에서 효과가 없어 뺀 override를 다시 제안하지 않도록 `rejected`에 넣을 키를 만듭니다. 키는 (g:a, 목표 버전, 관리 키, pom)입니다. |
| 1.4 | `planner_taken_back` | `sbmig/remediations/graph.py` | 앞 라운드에서 빌드를 실패시켜 되돌린 힌트 없는 버전에 쓸 키의 첫 값을 돌려줍니다. `_plan`은 이 키를 `rejected`에 넣어 같은 버전을 다시 제안하지 않게 합니다. |
| 1.5 | `plan_round` | `sbmig/remediations/planner.py` | 제안과 잔여를 만듭니다(9.2절). 이미 있던 계획이 낡았으면 `rounds/<r>/plan.stale.json`에 옮겨 두고 새로 만듭니다(`plan_stale`). |
| 1.6 | `_not_again` | `sbmig/remediations/graph.py` | 앞 라운드에서 다른 아티팩트를 못 찾게 만들어 되돌린 제안을 이 라운드의 계획에서 뺍니다(12절). (g:a, 목표)가 같은 제안을 `strands_artifact_skipped`로 바꿉니다. 앞 라운드의 잔여는 `facts.put_back`(되돌린 제안의 id)으로 찾아 이 계획에도 같은 내용으로 넣습니다(`strands_artifact_not_again`). |
| 1.7 | `_merge_residuals` | `sbmig/remediations/graph.py` | 이번 라운드의 잔여를 상태에 합칩니다. (g:a, 버전, 사유, `put_back`)이 같으면 한 항목으로 두고 모듈, 사내 아티팩트, 출처를 합칩니다. |
| 1.8 | `_Holder.deliver_original` | `sbmig/remediations/graph.py` | 적용할 제안이 없고 결과 ZIP도 아직 없으면 원본을 결과 ZIP으로 둡니다. |

### 9.2 항목마다 제안 만들기

`plan_round`는 인벤토리 항목마다 `_change_for`를 부릅니다. 그다음 같은 pom 줄의 변경과 같은 관리 키의 override를
합치고 제안을 만듭니다. 관리 키는 같은 라이브러리의 의존성 관리 항목을 구분하는 형식과 classifier입니다. 제안은 모두
decision(제안을 적용할지, 뺐는지, 되돌렸는지 적는 값)이 `auto`이고, id는 `p-<round>-<n>`입니다. 입력이 같으면 결과도
같습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `plan_round` | `sbmig/remediations/planner.py` | 라운드 하나의 계획을 만듭니다. 인벤토리가 불완전하면 아무것도 제안하지 않고 모든 항목을 `inventory_incomplete` 잔여로 둡니다. 앞 라운드에서 빌드를 실패시켜 되돌린 힌트 없는 버전은 `manual_review` 잔여(`no_hint_broke_build`)로 둡니다. |
| 1.1 | `RepositoryVersionSource.begin_plan` | `sbmig/remediations/planner.py` | 저장소에 버전이 있는지 직접 확인한 횟수를 계획마다 처음부터 다시 셉니다. 라이브러리마다 3번, 계획마다 30번까지 확인할 수 있습니다. |
| 2 | `_change_for_one` | `sbmig/remediations/planner.py` | 인벤토리 항목 하나를 어떻게 고칠지 정합니다. 고칠 수 있으면 변경을, 없으면 잔여를 돌려줍니다. `plugin`, `vendored`, `unmapped`는 `manual_review` 잔여가 되고, `policy.deny`에 있는 라이브러리는 `policy_denied` 잔여가 됩니다. |
| 2.1 | `_inhouse_residual` | `sbmig/remediations/planner.py` | 사내 아티팩트 자체이거나 사내 아티팩트를 거쳐 들어온 라이브러리면 `inhouse_artifact` 잔여를 돌려줍니다. 둘 다 아니면 None을 돌려줍니다. 사내 아티팩트의 버전은 제안하지 않습니다. |
| 2.2 | `_managed_change` | `sbmig/remediations/planner.py` | 부모나 BOM이 관리하는 버전을 부모나 BOM의 버전을 올려 고칩니다. 그 부모나 BOM이 `policy.pins`(서버가 고정해 둔 버전 목록)에 있을 때만 `parent_version` / `bom_version` 제안을 만듭니다. pin이 없으면 None을 돌려주고, 부른 쪽이 override로 고칩니다. |
| 2.3 | `_stale` | `sbmig/remediations/planner.py` | 인벤토리가 가리킨 pom 위치가 아직 맞는지 확인합니다. 그 줄에 버전 글자가 정확히 한 번 있어야 합니다. 아니면 `stale_location` 잔여가 됩니다. |
| 2.4 | `_choose_target` | `sbmig/remediations/planner.py` | 올릴 버전을 고릅니다(9.3절). 고르지 못하면 그 사유로 잔여를 남깁니다. |
| 2.5 | `_property_others` | `sbmig/remediations/planner.py` | 버전 property를 함께 쓰는 다른 아티팩트가 있는지 봅니다. 힌트 없이 고른 버전이면 그런 property를 바꾸지 않습니다(`no_hint_shared`, 잔여 사유 `manual_review`). |
| 2.6 | `_shared_property_problem` | `sbmig/remediations/planner.py` | property를 함께 쓰는 다른 아티팩트에도 목표 버전이 있는지 확인합니다. 저장소나 pin에 그 버전이 없으면 property를 바꾸지 않습니다(잔여 사유 `manual_review`). |
| 2.6.1 | `_property_users` | `sbmig/remediations/planner.py` | 어떤 property를 버전으로 쓰는 dependency, plugin, extension을 모두 찾습니다. 그 property로 값을 정하는 다른 property가 있으면 몇 단계든 따라갑니다. |
| 3 | `_override_change` | `sbmig/remediations/planner.py` | pom에 직접 적혀 있지 않은 버전을 `<dependencyManagement>` 항목을 넣어 고칩니다. `transitive`(간접 의존성)이거나, 부모나 BOM이 관리하는데 pin이 없는 라이브러리에 씁니다. 관리 키(형식, classifier)마다 제안을 하나씩 만듭니다. |
| 3.1 | `_override_keys` | `sbmig/remediations/planner.py` | 항목에 필요한 관리 키 목록을 만듭니다. 일반 jar의 키는 빈 글자입니다. |
| 3.2 | `_override_places` | `sbmig/remediations/planner.py` | override 항목을 넣을 pom(아래에서 "기준 pom")을 정합니다. 맨 위 pom이 있으면 그 하나를 쓰고, 없으면 빌드 대상마다 그 대상의 최상위 pom을 씁니다. |
| 3.2.1 | `_place_target` | `sbmig/remediations/planner.py` | 모듈이 어느 빌드 대상에 속하는지 고릅니다. 빌드 대상 둘 이상이 이 모듈을 빌드하면 모듈의 부모 pom을 따라 올라가 나오는 대상을 먼저 고릅니다. |
| 3.3 | `_override_ready` | `sbmig/remediations/planner.py` | 기준 pom에 항목을 넣어도 되는지 모듈마다 확인합니다. 기준 pom을 상속하지 않는 모듈은 `_module_targets`가 정한 pom에 넣습니다(`remediation.module_overrides`). 버전을 붙여 직접 선언한 모듈은 Maven이 그 버전을 먼저 쓰므로 override를 넣지 않고 잔여로 둡니다. |
| 3.3.1 | `_module_targets` | `sbmig/remediations/planner.py` | 모듈을 셋으로 나눕니다. 기준 pom을 상속하는 모듈, 상속하지 않는 모듈(항목을 넣을 대상 pom 목록), pom을 읽지 못한 모듈입니다. 상속하지 않는 모듈의 대상은 자기 pom입니다. 같은 항목의 다른 그런 모듈을 상속하면 가장 가까운 그 모듈의 pom입니다. |
| 3.3.2 | `_existing_entry_change` | `sbmig/remediations/planner.py` | 그 pom에 이미 있는 같은 관리 키의 항목에서 버전 글자를 바꾸는 변경을 만듭니다. 새 항목은 넣지 않습니다. 바꿀 수 없으면 잔여로 둡니다. 항목이 둘 이상이거나 적힌 버전이 해석된 버전과 다른 때가 그 예입니다. |
| 3.4 | `locate_override` | `sbmig/remediations/apply.py` | override 항목을 넣을 줄을 찾습니다. 의존성 관리 절이 이미 있으면 `</dependencies>` 앞에 항목만 넣습니다. 절이 없으면 최상위 `<dependencies>`, `<build>`, `</project>` 가운데 처음 나오는 줄 앞에 절 전체를 넣습니다. |
| 4 | `_merge` | `sbmig/remediations/planner.py` | 같은 pom 줄을 고치는 변경들을 하나로 합칩니다. 목표 버전은 힌트로 고른 것 가운데 가장 높은 것을 씁니다. 힌트 없이 고른 목표는 이 비교에 넣지 않습니다. |
| 5 | `_was_ineffective` | `sbmig/remediations/planner.py` | 이 실행에서 이미 효과가 없었던 override인지 확인합니다. 그렇다면 다시 제안하지 않고 잔여로 둡니다. |
| 6 | `render_diff` | `sbmig/remediations/apply.py` | 제안 하나를 적용하면 pom이 어떻게 바뀌는지 통합 diff로 만듭니다. 만들지 못하면 `stale_location` 잔여로 둡니다. |
| 7 | `Proposal.compute_hash` | `sbmig/remediations/models.py` | 제안의 내용으로 해시를 만듭니다. g:a, 버전, 종류, 위험 표시, edit, diff가 들어가고, decision과 모듈은 넣지 않습니다. |

제안 종류(`kind`)는 `direct_version`, `property_version`, `own_management_version`,
`managed_override`, `parent_version`, `bom_version`입니다. 위험 표시(`risks`)는 보고서의 「주의」
칸과 할 일에 씁니다. `no_hint`는 13절에서 되돌릴 제안을 고를 때도 씁니다. 값은 `major`, `parent`, `bom`,
`managed_override`, `partial`(모든 힌트를 만족하지 못함), `no_hint`(힌트 없이 고름)입니다.

### 9.3 목표 버전 고르기

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_choose_target` | `sbmig/remediations/planner.py` | 라이브러리를 어느 버전으로 올릴지 고릅니다. 힌트와 저장소의 버전 목록을 다음 순서로 봅니다. 먼저 pin(`policy.pins`에 적힌 버전)이 있으면 그 버전을 씁니다. 다음은 모든 힌트를 만족하는 가장 낮은 버전입니다. 같은 메이저를 먼저 보고, 더 높은 메이저는 `allow_major`이고 힌트가 그 메이저를 가리킬 때만 봅니다. 그런 버전이 없으면 가장 많은 취약점을 고치는 가장 낮은 버전을 씁니다. 쓸 수 있는 힌트가 없으면 `_no_hint_choice`로 고릅니다. |
| 1.1 | `RepositoryVersionSource.versions` | `sbmig/remediations/planner.py` | 라이브러리의 버전 목록을 승인된 모든 저장소 호스트에서 모아 합칩니다. 승인되지 않은 호스트에만 있는 버전은 고르지 않습니다. |
| 1.2 | `_probe_hints` | `sbmig/remediations/planner.py` | 힌트로 받은 버전이 목록에 없을 때 저장소에 직접 확인합니다. 확인하기 전에는 "저장소에 없다"고 하지 않습니다. |
| 1.2.1 | `RepositoryVersionSource.confirm` | `sbmig/remediations/planner.py` | 버전 하나가 저장소에 있는지 직접 확인합니다. 승인된 저장소마다 그 버전의 pom을 받아 봅니다. |
| 1.3 | `_usable` | `sbmig/remediations/planner.py` | 후보로 쓸 수 없는 버전을 걸러 냅니다. 현재 버전 이하, `deny_versions`에 있는 버전, 사전 릴리스(`allow_prerelease`가 거짓일 때)를 뺍니다. 현재 버전이 날짜형이 아니면 날짜형 번호도 뺍니다. |
| 1.4 | `_fixes` | `sbmig/remediations/planner.py` | 후보 버전이 취약점 하나의 힌트를 만족하는지 봅니다. 힌트에 버전이 여럿이면 가장 높은 것 이상이거나, 그중 하나와 major.minor가 같으면서 그 버전 이상이면 됩니다. |
| 1.5 | `_first_with_evidence` | `sbmig/remediations/planner.py` | 저장소에 있는 것이 확인된 첫 번째 버전을 고릅니다. `evidence`가 `repository:<호스트>`를 돌려준 버전만 고릅니다. pin으로 고른 버전은 이 함수를 거치지 않고 `policy:pins`로 적습니다. |
| 1.5.1 | `RepositoryVersionSource.evidence` | `sbmig/remediations/planner.py` | 어떤 버전을 어느 저장소에서 찾았는지 `repository:<호스트>` 글자로 돌려줍니다. 승인된 호스트에서 찾은 것만 돌려줍니다. |
| 1.6 | `_cover` | `sbmig/remediations/planner.py` | 모든 취약점을 고치는 버전이 없을 때, 버전마다 몇 개를 고치는지 셉니다. 이렇게 고른 제안에는 `partial` 표시와 고치지 못하는 취약점 목록 `uncovered`가 붙습니다. |
| 1.7 | `_no_hint_choice` | `sbmig/remediations/planner.py` | 힌트가 없거나 버전 글자가 아닐 때 최신 릴리스를 고릅니다. 어디까지 볼지는 `policy.no_hint_target`(`same_major` 기본, `latest`, `off`)이 정합니다. `latest`라도 `policy.allow_major`가 켜져 있을 때만 전체에서 고르고, 아니면 지금 메이저 안에서 고릅니다. 한정어(`-jre` 등)가 같은 버전만 봅니다. 고른 제안에는 위험 표시 `no_hint`가 붙습니다. |
| 1.7.1 | `_qualifier` | `sbmig/remediations/planner.py` | 버전 뒤에 붙은 한정어를 읽습니다. 빌드 번호와 사전 릴리스 표시는 한정어로 보지 않습니다. |
| 1.7.2 | `_not_eligible` | `sbmig/remediations/planner.py` | 더 새 릴리스가 있는데도 고르지 못한 까닭을 문장으로 씁니다. 다른 메이저, 다른 한정어, 사전 릴리스, 날짜형, deny 가운데 하나입니다. |
| 1.8 | `_missing_words` | `sbmig/remediations/planner.py` | 힌트로 받은 버전이 목록에 없을 때 쓸 문장을 만듭니다. 저장소를 하나라도 읽지 못했으면 "없다"가 아니라 "확인하지 못했다"고 씁니다. |
| 1.9 | `_newest_release` | `sbmig/remediations/planner.py` | 저장소 목록에서 가장 새 릴리스를 찾습니다. 사전 릴리스와 날짜형은 뺍니다. 이 값은 잔여의 `facts.newest`에 들어갑니다. |

버전을 고르지 못한 잔여에는 까닭이 `facts.why`로 남습니다. 값은 `pin`, `no_hint_off`, `hint_not_plain`, `dated`,
`meets_hint`, `only_major`, `major_not_hinted`, `no_evidence`, `no_approved_host`, `repo_short`,
`no_hint_not_eligible`, `no_hint_nothing_newer`입니다. `meets_hint`는 지금 버전이 이미 힌트를 만족한다는 뜻이고, 이것만
사유 코드가 `manual_review`입니다. 나머지의 사유 코드는 `no_candidate_version`입니다.

읽는 것 / 쓰는 것: `rounds/<r>/plan.json`(제안과 잔여), `rounds/<r>/plan.stale.json`, `state.residuals`,
`RoundState.plan`을 씁니다. 저널에는 `plan_written`, `plan_reused`, `plan_stale`, `policy_changed`,
`policy_hash_differs`, `strands_artifact_not_again`을 남깁니다.

멈추거나 실패하는 경우: 이 노드는 조치를 실패로 끝내지 않습니다. 적용할 제안이 없으면 `evaluate`로 가고, 거기서 잔여가 끝난 사유가 됩니다.

## 10. `apply`: 수정본 만들기

언제 도는지: 계획에 적용할 제안이 있을 때 돕니다. `build` 노드가 수정본을 다시 만들라고 돌려보낼 때도 돕니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_apply` | `sbmig/remediations/graph.py` | 제안대로 버전을 바꾼 수정본을 만드는 노드입니다. `accepted/`를 새로 복사해 제안을 적용하고, 계획한 것만 바뀌었는지 검사합니다. 끝으로 `expected.json`과 완성 표시 `candidate.ready.json`을 쓰고 `build`로 갑니다. |
| 1.1 | `_reconcile_trials` | `sbmig/remediations/graph.py` | 제안을 되돌려 보던 중에 멈춘 라운드면, `plan.json`의 decision을 `state.json`의 잔여에 맞춥니다(11절, 12절). |
| 1.2 | `_Holder.unmark_candidate` | `sbmig/remediations/graph.py` | 수정본을 지우기 전에 완성 표시 `candidate.ready.json`부터 지웁니다. 만들다 만 수정본이 완성된 것으로 보이지 않게 하려는 것입니다. |
| 1.3 | `copy_tree` | `sbmig/remediations/intake.py` | `accepted/`에서 manifest에 있는 파일을 `rounds/<r>/candidate/`로 복사합니다. |
| 1.4 | `apply_proposals` | `sbmig/remediations/apply.py` | 수정본의 pom에 제안을 적용합니다. id 순으로 먼저 시험 적용해 보고, 문제가 있는 제안은 통째로 건너뜁니다(`skipped`). 한 pom의 변경은 원래 줄 번호를 기준으로 한 번에 씁니다. 인코딩, BOM(파일 맨 앞의 표시), 줄 끝은 그대로 둡니다. |
| 1.5 | `_inventory_items` | `sbmig/remediations/graph.py` | 인벤토리 항목을 g:a와 버전으로 찾을 수 있게 돌려줍니다. 건너뛴 제안을 `manual_review` 잔여로 남길 때 출처와 IVAS 표기를 여기서 가져옵니다. |
| 1.6 | `verify_text_only` | `sbmig/remediations/apply.py` | 수정본이 계획한 만큼만 바뀌었는지 확인합니다. 다른 파일은 바이트가 같아야 합니다. 바뀐 pom은 원본에 계획한 변경을 적용한 바이트와 같아야 합니다. XML 구조는 새로 넣은 override 요소만큼만 늘어야 합니다. |
| 1.7 | `_store_applied` | `sbmig/remediations/graph.py` | 제안이 고친 파일을 적용 직후의 바이트 그대로 `rounds/<r>/applied/`에 보관합니다. |
| 1.8 | `_write_expected` | `sbmig/remediations/graph.py` | 수정본이 어떤 모습이어야 하는지 적은 표 `rounds/<r>/expected.json`을 씁니다. manifest 경로마다 크기, sha256, 실행 비트가 들어갑니다. |
| 1.8.1 | `_accepted_table` | `sbmig/remediations/graph.py` | `accepted/`에 있는 파일의 표를 만듭니다. 앞 라운드의 표나 manifest가 맞으면 그것을 다시 씁니다. 맞는 것이 없을 때만 `accepted/`를 한 번 읽어 해시합니다. |
| 1.9 | `_Holder.mark_candidate` | `sbmig/remediations/graph.py` | 수정본이 다 만들어졌다는 완성 표시를 남깁니다. 적용한 제안 id와 `expected.json`의 sha256을 적습니다. |

읽는 것 / 쓰는 것: `rounds/<r>/candidate/`, `candidate.patch`, `apply.json`, `applied/`,
`expected.json`, `candidate.ready.json`과 상태의 `RoundState.applied`를 씁니다.

멈추거나 실패하는 경우: 적용된 제안이 하나도 없으면 `evaluate`로 갑니다. 이때 결과 ZIP이 아직 없으면 원본을 결과 ZIP으로 둡니다. 버전 글자가 아닌 것이
바뀌었거나 프로젝트 폴더 밖의 파일이 달라졌으면 FAILED `text_only_violation`으로 끝납니다. 이런 수정본은 어떤 설정에서도 결과 ZIP에 넣지
않습니다(`_Holder.discard_candidate`).

## 11. `build` 노드의 시작과 첫 수정본 빌드

언제 도는지: `apply` 다음에 돕니다. 재개했을 때는 끊긴 실행이 남긴 세 가지를 먼저 확인합니다. 수정 루프 폴더 `fixloop/`,
되돌려 보던 제안의 decision, 완성 표시 `candidate.ready.json`입니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_build` | `sbmig/remediations/graph.py` | 수정본을 빌드하고 확정하는 노드입니다. 실제 일은 `_build_round`가 합니다. 빌드 뒤에 수정본을 기대한 상태로 되돌리지 못하면(`CandidateNotRestored`) FAILED `internal_error`로 끝냅니다. |
| 2 | `_build_round` | `sbmig/remediations/graph.py` | 수정본을 빌드하고(`_run_build`), 버전이 계획대로 바뀌었는지 확인하고(`_verify`), `accepted/`로 옮깁니다(`_commit_round`). 빌드하기 전에 끊긴 실행이 남긴 것을 아래 세 함수로 확인합니다. |
| 2.1 | `_settle_leftover_loop` | `sbmig/remediations/graph.py` | 도중에 끊긴 수정 루프의 폴더가 남아 있으면 그 루프가 쓴 LLM 사용량부터 기록합니다(13절). |
| 2.2 | `_reconcile_trials` | `sbmig/remediations/graph.py` | 되돌려 보던 제안의 잔여가 `state.json`에 있는지 확인합니다. 없으면 되돌린 결과를 알 수 없으므로 decision을 `auto`로 바꿉니다. 그러면 `_build_round`가 `apply`로 돌아가 그 제안을 다시 적용합니다. |
| 2.2.1 | `_count_restarts` | `sbmig/remediations/graph.py` | 기록이 없어 다시 적용한 횟수를 `rounds/<r>/strands.json`에 셉니다. 같은 제안이 두 번이면 하나씩 시도하지 않고 모두 함께 되돌리는 쪽으로 바꿉니다(`strands_artifact_tries_over`). |
| 2.3 | `_Holder.vouch_problem` | `sbmig/remediations/graph.py` | 수정본이 끝까지 만들어진 것인지 확인합니다. 완성 표시가 있고, 거기 적힌 제안 목록과 `expected.json`의 sha256이 맞고, 수정본 폴더와 `applied/`의 파일이 있어야 합니다. 하나라도 어긋나면 까닭(`why`)과 함께 `candidate_rebuilt`를 남기고 `apply`로 돌아갑니다. |
| 3 | `_run_build` | `sbmig/remediations/graph.py` | 수정본을 빌드하고, 실패하면 제안을 되돌리거나 수정 루프를 돌린 뒤 다시 빌드합니다. 되돌리기는 12절, 수정 루프는 13절, 고친 뒤의 확인 빌드는 14절에 있습니다. 라운드를 이어 가면 (빌드 결과, None)을, 여기서 끝내면 (None, 다음 노드)를 돌려줍니다. |
| 3.1 | `_package` | `sbmig/remediations/graph.py` | 수정본을 빌드합니다. 수정본을 빌드하는 곳은 이 함수뿐입니다. 빌드 결과를 `RoundState`에 먼저 기록하고(실패한 확인 빌드는 기록하지 않음), 그다음 빌드가 바꾼 파일을 `_sync_candidate`로 되돌립니다. |
| 3.1.1 | `ServerMaven.package` | `sbmig/remediations/maven.py` | 6절과 같은 빌드입니다. |
| 3.1.2 | `_first_build_log` | `sbmig/remediations/graph.py` | 첫 빌드의 로그 이름을 정합니다. 보통은 `build.log`입니다. 힌트 없는 버전을 되돌린 라운드는 `build-without-newest.log`, 다른 아티팩트 때문에 되돌린 라운드는 `build-put-back.log`를 씁니다. |
| 3.1.3 | `_sync_candidate` | `sbmig/remediations/graph.py` | 빌드가 지우거나 바꾼 파일을 원래대로 되돌립니다. `expected.json`과 비교해 manifest 파일만 되돌립니다(`build_side_changes`, `manifest_files_restored`). 되돌리지 못하면 `candidate_sync_failed`를 남기고 `CandidateNotRestored`를 던집니다. |
| 3.1.3.1 | `sync_tree_table` | `sbmig/remediations/intake.py` | 폴더의 파일을 표와 비교해 다른 것만 기대한 바이트로 덮어씁니다. 파일마다 크기와 sha256을 보고, 실행 비트도 맞춥니다. |
| 3.2 | `_baseline_errors_only` | `sbmig/remediations/graph.py` | 실패를 허용한 실행에서, 수정본 빌드가 조치 전 빌드에도 있던 오류로만 실패했는지 봅니다. 새 오류가 없으면 빌드가 실패했어도 라운드를 이어 갑니다. 이 문서에서는 이것을 오류 비교라고 부릅니다. |
| 3.2.1 | `compare_with_baseline` | `sbmig/remediations/maven.py` | 두 빌드 로그의 오류를 비교합니다. 같은 파서로 읽고 (종류, 모듈, goal, 파일, 줄, L1) 키로 맞춰 봅니다. L1은 로그 파서가 오류마다 만드는 서명입니다. 같은 대상과 같은 모듈에서 실패했고 새 키가 없을 때만 같다고 봅니다. |
| 3.3 | `_settle_trial` | `sbmig/remediations/graph.py` | 첫 빌드가 통과하면 되돌려 보던 제안을 그대로 되돌린 것으로 확정합니다(12절). |

읽는 것 / 쓰는 것: `rounds/<r>/build.log`와 상태의 `RoundState.build`, `build_changed`, `build_compare`,
`build_tolerated`를 씁니다. 저널에는 `candidate_rebuilt`, `build_side_changes`,
`manifest_files_restored`, `remediation_candidate_compared`를 남깁니다.

멈추거나 실패하는 경우: 첫 빌드가 통과하거나 오류 비교에서 새 오류가 없으면 15절로 갑니다. 아니면 12절, 13절, 14절의 순서로 되돌리거나
고쳐 봅니다. 수정본을 기대한 상태로 되돌리지 못하면 FAILED `internal_error`로 끝나고, 이 라운드의 수정본은
`accepted/`에도 결과 ZIP에도 넣지 않습니다. 앞 라운드에서 검증된 결과 ZIP은 남습니다.

## 12. 다른 아티팩트를 못 찾게 만든 버전 올림 되돌리기

언제 도는지: 첫 수정본 빌드가 실패했고, 실패한 빌드 대상의 로그에 Maven이 어떤 아티팩트를 찾지 못했다는 줄이 있을 때 돕니다. 수정 루프와
힌트 없는 버전 되돌리기보다 먼저 돕니다. 예를 들어 `spring-jcl`은 Spring 버전 속성을 따라가는데, 속성을 7 버전으로 올리면
저장소에 그런 `spring-jcl`이 없어 빌드가 실패합니다. 소스를 고쳐도 소용이 없으므로 그 올림을 되돌립니다. 힌트로 고른 버전, pin,
힌트 없는 버전에 모두 똑같이 적용합니다. 이 예의 `spring-jcl`처럼, 올린 버전 때문에 Maven이 찾지 못하게 된 다른 아티팩트를 "못
찾은 아티팩트"(코드 이름은 stranded)라고 부릅니다.

어떤 제안을 되돌릴지 정하는 규칙:
- 경우 `not_found`: 로그에 `Could not find artifact X:V`, `Failure to find X:V`, 캐시된 실패
  `X:V was not found in …` 가운데 하나가 있는 경우입니다. X는 적용한 제안의 g:a가 아니어야 하고, V는 실패한 대상 안에 있는 제안 하나 이상의
  목표 버전과 같아야 합니다. 전송 오류, 형식이 `pom`인 아티팩트, 제안 자기 아티팩트의 descriptor(그 버전의 pom)를 읽지 못한 실패, 풀리지 않는 부모
  POM에는 이 규칙을 쓰지 않습니다.
- 경우 `unmanaged`: 위와 같은 줄은 없고, 라운드가 그 대상에서 부모나 BOM을 올렸는데 로그에
  `'dependencies.dependency.version' for G:A is missing`이 있는 경우입니다.
- 되돌릴 수 있는 제안은 X와 groupId가 같은 것(`same`)과 나머지(`rest`)로 나눕니다. 단계 1에서는 `same`만 되돌려
  봅니다. 다시 빌드한 로그가 X:V를 더 찾지 않으면 그대로 확정합니다. 아직 찾으면 단계 2로 가서 `same`을 다시 적용하고 `rest`를
  되돌려 봅니다. 그래도 찾으면 단계 3에서 둘 다 함께 되돌립니다. 한쪽만 있거나 시간이 모자라면 바로 마지막 단계로 갑니다.
- 마지막 단계로 되돌린 아티팩트는 `open`에 적어 둡니다. 다음 빌드가 아직 그 아티팩트를 찾으면 되돌린 것이 원인이 아니었다는 뜻입니다.
  그때는 모두 다시 적용하고, 그 아티팩트를 이 라운드에서 더 다루지 않게 닫습니다(`closed`). 그 뒤에는 못 찾은 아티팩트가 또 있어도
  되돌리지 않습니다. 다시 적용한 수정본의 빌드가 실패하면 바로 13절로 갑니다.
- 끝없이 반복하지 않도록 상한을 둡니다. 결과를 본 시도는 아티팩트마다 3번까지입니다. 라운드에서 다루는 아티팩트 수는 제안 수까지이고, 라운드의 단계 수는 4 × 제안
  수 + 4까지입니다. 기록 없는 재시작은 제안마다 1번까지입니다. 호출 한 번 안의 반복 수도 4 × 제안 수 + 4까지입니다.
- 상한에 닿으면 `strands_artifact_bound`를 남깁니다. 닿은 것이 아티팩트마다의 시도 상한이고 그 아티팩트를 아직 마지막 단계로
  되돌리지 않았으면, 그것을 찾게 한 제안을 모두 함께 되돌리는 마지막 단계를 한 번 합니다. 그 밖의 상한이면 되돌리기를 끝내고 바로 13절로
  갑니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_stranded` | `sbmig/remediations/graph.py` | 실패한 빌드 로그에서 못 찾은 아티팩트를 찾습니다. 위 규칙에 맞는 첫 번째 아티팩트와 되돌릴 수 있는 제안(`_Hit`)을 돌려주고, 없으면 None을 돌려줍니다. |
| 1.1 | `_failed_target` | `sbmig/remediations/graph.py` | 빌드 대상이 여럿일 때 어느 대상이 실패했는지 알아냅니다. 빌드 요약의 "build target <t>:"에서 읽습니다. 알 수 없으면 아무것도 되돌리지 않습니다. |
| 1.2 | `_in_target` | `sbmig/remediations/graph.py` | 제안이 고친 pom이나 제안이 적용되는 모듈이 실패한 빌드 대상의 폴더 안에 있는지 봅니다. |
| 1.3 | `parse_maven_log` | `sbmig/build/log_parser.py` | Maven 로그를 오류 목록으로 바꿉니다. 이관이 쓰는 파서와 같고, 오류마다 종류와 아티팩트 좌표를 알려 줍니다. |
| 1.4 | `_not_found` | `sbmig/remediations/graph.py` | 로그에 그 좌표를 찾지 못했다는 문장이 있는지 확인합니다. 위의 `not_found`에 적은 세 가지 문장을 찾습니다. |
| 1.5 | `_own_descriptor_failed` | `sbmig/remediations/graph.py` | 제안이 올린 아티팩트 자신의 descriptor를 읽지 못한 실패를 가려내 이 규칙에서 뺍니다. |
| 2 | `_strand_passes` | `sbmig/remediations/graph.py` | 빌드 로그에 못 찾은 아티팩트가 있는 동안 제안을 되돌리고 다시 빌드하기를 반복합니다. 매번 위의 단계 1, 2, 3 가운데 하나를 고릅니다. 시도 횟수는 `state.json`을 저장한 뒤에만 `strands.json`에 셉니다. |
| 2.1 | `_judge_settled` | `sbmig/remediations/graph.py` | 마지막 단계로 되돌린 뒤의 빌드 로그에 그 아티팩트가 아직 나오는지 봅니다. 빌드가 `open`의 아티팩트를 아직 찾으면 제안을 다시 적용하고 그 아티팩트를 닫습니다(`strands_artifact_explained_nothing`). |
| 2.2 | `_settle_counted` | `sbmig/remediations/graph.py` | 되돌려 본 제안을 되돌린 것으로 확정하고, 결과를 본 시도로 셉니다. |
| 2.3 | `_bound_reached` | `sbmig/remediations/graph.py` | 위의 상한에 닿았는지 보고, 닿았으면 어느 상한인지 이름을 돌려줍니다. |
| 2.4 | `_time_for_try` | `sbmig/remediations/graph.py` | 한 번 더 따로 시도할 시간이 있는지 봅니다. 남은 시간이 예비 300초에 빌드 두 번을 더한 것보다 적으면, 따로 시도하지 않고 함께 되돌립니다. |
| 2.5 | `_end_tries` | `sbmig/remediations/graph.py` | 상한에 닿았을 때 시도를 끝냅니다. 되돌려 보던 제안은 되돌린 것으로 정하고, 실패한 빌드 결과를 돌려줘 13절로 가게 합니다. |
| 2.6 | `_put_back_stranding` | `sbmig/remediations/graph.py` | 고른 제안을 되돌리고 수정본을 다시 만들어 빌드합니다. 되돌린 제안은 `manual_review` 잔여가 됩니다. 잔여에는 `facts.why=strands_artifact`, `target`, `stranded`, `newest`, `error`, `put_back`을 적고, 시험 중이면 `trial`도 적습니다. 부모나 BOM을 올린 제안이었다면 잔여에는 그 제안이 고치려던 취약한 라이브러리를 적고, `via`에 부모나 BOM을 씁니다. |
| 2.6.1 | `_undo_trial` | `sbmig/remediations/graph.py` | 되돌려 봤던 제안을 다시 적용할 때, 시험 중에 남긴 잔여를 지웁니다. |
| 2.6.2 | `_keep_try_log` | `sbmig/remediations/graph.py` | 도움이 되지 않은 시도의 빌드 로그를 `build-put-back-try<k>.log`로 옮겨 남깁니다. |
| 2.6.3 | `_newest_listed` | `sbmig/remediations/graph.py` | 못 찾은 아티팩트가 저장소에 어느 버전까지 나와 있는지 찾습니다. 잔여 문장의 괄호 안에 넣습니다. |
| 2.6.4 | `_items_behind` | `sbmig/remediations/graph.py` | 부모나 BOM을 올린 제안이 실제로 고치려던 라이브러리를 인벤토리에서 찾습니다. 취약점 id가 같은 항목을 고릅니다. |
| 2.6.5 | `_strand_detail` | `sbmig/remediations/graph.py` | 되돌린 까닭을 적은 잔여의 영어 문장(`STRANDS_*`)을 만듭니다. 보고서에서는 `i18n`이 한국어로 바꿉니다. |
| 2.6.6 | `_remake_without` | `sbmig/remediations/graph.py` | 제안 몇 개를 빼고 수정본을 다시 만들어 한 번 빌드합니다(`build-put-back.log`). "이 제안들을 빼고 다시 빌드"하는 구현은 이 함수뿐입니다. 계획의 decision을 먼저 쓰고 상태를 저장한 뒤, `accepted/`에서 수정본을 만듭니다. |
| 2.7 | `_reconcile_trials` | `sbmig/remediations/graph.py` | 재개할 때 계획의 decision을 저장된 잔여에 맞춥니다. `facts.trial`이 붙은 잔여(시험 잔여)가 있으면 `strands_artifact_trial`, `trial`이 없는 잔여가 있으면 `strands_artifact`로 둡니다. 둘 다 없으면 `auto`로 두어 다시 적용합니다. |
| 2.8 | `_apply_again` | `sbmig/remediations/graph.py` | 다시 적용하기로 한 제안을 넣어 수정본을 새로 만들고 빌드합니다. |
| 2.9 | `_commit_book` | `sbmig/remediations/graph.py` | 시도 기록 `rounds/<r>/strands.json`을 읽어 고쳐 씁니다. 상태를 저장한 뒤에만 부릅니다. |

읽는 것 / 쓰는 것: `rounds/<r>/strands.json`(`steps`, `tries`, `artifacts`, `restarts`, `together`,
`open`, `closed`, `finals`)과 로그 `build-put-back.log`, `build-put-back-try<k>.log`를 씁니다. 계획에는
decision `strands_artifact_trial` / `strands_artifact`를, 잔여에는 `facts`를 적습니다. 저널에는
`strands_artifact_put_back`, `strands_artifact_rebuilt`, `strands_artifact_applied_again`,
`strands_artifact_explained_nothing`, `strands_artifact_tries_over`, `strands_artifact_bound`를
남깁니다.

멈추거나 실패하는 경우: 되돌린 뒤 빌드가 통과하면 15절로 가고, 아직 실패하면 13절로 갑니다. 되돌리고 나서 적용할 제안이 하나도 없으면
`evaluate`로 갑니다. 다시 만든 수정본에 제안이 적용되지 않으면 FAILED `candidate_build_failed`, 버전 글자가
아닌 것이 바뀌었으면 FAILED `text_only_violation`입니다. 중지하면 STOPPED이고, 재개하면 기록이 가리키는 단계부터 이어
갑니다. 조치는 의존성을 지우지 않습니다. "그 버전에 그 아티팩트가 없다"는 사실은 보고서의 할 일로만 알립니다.

## 13. 힌트 없는 버전의 순서와 빌드 오류 수정 루프

언제 도는지: 12절을 지나고도 수정본 빌드가 실패할 때 돕니다. 수정 루프는 LLM이 소스를 고쳐 빌드 오류를 없애 보는 반복입니다.
`remediation.fix_loop`가 참이고, 조치 전 빌드가 통과했고, 적용한 제안이 있을 때만 돕니다(`_fix_wanted`). 실패를
허용한 실행에서는 돌지 않습니다.

힌트 없이 고른 버전(`no_hint`)이 적용된 라운드에서는 `remediation.no_hint_fix_loop`가 순서를 정합니다.
- 참(기본)이면 그 버전을 둔 채 루프를 먼저 돌립니다. 루프가 고치고 확인 빌드가 통과하면 모든 제안이 남습니다(`no_hint_kept_by_fix`). 아니면 그
  루프 결과를 따로 두고(`fixloop-before-take-back/`), 그 버전들을 함께 되돌려 한 번 빌드합니다. 그래도 실패하면 남은 제안으로 루프를 한 번 더
  돌 수 있습니다. 첫 루프에 줄 시간은 되돌린 뒤의 빌드와 다음 루프가 쓸 시간을 먼저 떼어 놓고 계산합니다.
- 거짓이면 루프를 먼저 돌리지 않고 바로 되돌립니다. 되돌리기 전에는 LLM을 부르지 않습니다.
- 어느 쪽이든 고치지 못하면 되돌리기를 건너뛰지 않습니다. 되돌린 버전은 이 실행에서 다시 제안하지 않습니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_no_hint_applied` | `sbmig/remediations/graph.py` | 이 라운드에 적용한 제안 가운데 힌트 없이 고른 것(위험 표시 `no_hint`)을 돌려줍니다. |
| 2 | `_no_hint_loop_first` | `sbmig/remediations/graph.py` | 빌드가 실패했을 때 수정 루프를 먼저 돌릴지, 바로 되돌릴지를 `remediation.no_hint_fix_loop` 설정에서 읽습니다. |
| 3 | `_fix_wanted` | `sbmig/remediations/graph.py` | `remediation.fix_loop`가 켜져 있고, 조치 전 빌드가 통과했고, 적용한 제안이 있는지 봅니다. 셋 다 맞아야 합니다. 남은 시간과 중지 요청은 `_run_fix`가 봅니다. |
| 4 | `_run_fix` | `sbmig/remediations/graph.py` | 수정 루프를 돌리고 결과를 `rs.fix`에 넣어 바로 저장합니다. 여기서는 수정본을 건드리지 않습니다. |
| 4.1 | `first_loop_seconds` | `sbmig/remediations/graph.py` | 힌트 없는 버전을 되돌리지 않고 도는 첫 루프에 줄 시간을 초로 계산합니다. 60초가 안 되면 루프를 시작하지 않고 바로 되돌립니다. |
| 4.2 | `fix_loop_seconds` | `sbmig/remediations/graph.py` | 보통의 수정 루프에 줄 시간을 계산합니다. `fix_loop_max_minutes`와, 남은 시간에서 예비를 뺀 시간 가운데 짧은 쪽입니다. 예비는 300초, 첫 빌드 시간의 두 배, 조치 전 빌드 시간의 두 배 가운데 가장 큰 값입니다. |
| 4.3 | `_settle_old_loop` | `sbmig/remediations/graph.py` | 라운드에 남아 있는 앞 루프의 폴더 `fixloop/`를 지우거나 이름을 바꿉니다. 결과가 `state.json`에 있는 루프의 폴더는 새 루프를 시작할 때 지웁니다. 다만 힌트 없는 버전을 되돌리기 전에 돈 루프의 폴더는 `fixloop-before-take-back/`으로 옮깁니다. 결과가 없는 루프는 도중에 끊긴 것입니다. 그 LLM 사용량을 `rs.fix_discarded`에 넣고 저장한 뒤, 폴더 이름을 `fixloop-interrupted-<n>/`으로 바꿉니다(`remediation_fix_interrupted`). |
| 4.3.1 | `interrupted_result` | `sbmig/remediations/fixer.py` | 끊긴 루프가 LLM을 얼마나 썼는지 그 루프의 저널에서 읽습니다. 읽지 못하면 `usage_unknown`으로 표시합니다. |
| 4.4 | `RemediationFixer.run` | `sbmig/remediations/fixer.py` | 그래프에서 받은 인자를 `run_fix_loop`에 그대로 넘겨 수정 루프를 돌립니다. |
| 4.4.1 | `run_fix_loop` | `sbmig/remediations/fixer.py` | 작업 복사본 안에서 빌드 오류 수정 루프를 돌립니다. 수정본의 프로젝트 루트를 `rounds/<r>/fixloop/tree/`로 복사해 그 안에서만 고칩니다. 고친 파일은 `fixloop/fixed/`에, 바뀐 내용은 `rounds/<r>/fix.patch`에 둡니다. |
| 4.4.2 | `loop_paths` | `sbmig/remediations/fixer.py` | 작업 복사본에 넣을 파일을 manifest에서 고릅니다. 경로 중간에 `.git`이 있는 것은 뺍니다. |
| 4.4.3 | `is_editable` | `sbmig/remediations/fixer.py` | 수정 루프가 고쳐도 되는 파일이면 참을 돌려줍니다. pom(다른 이름의 pom 포함), `.`으로 시작하는 경로, `mvnw`와 스크립트, jar / war / ear / class / zip은 고칠 수 없습니다. 이관이 빌드 밖에 남긴 파일은 `run_fix_loop`가 `outside-build.json`의 목록으로 따로 뺍니다. |
| 4.4.4 | `make_edit_guard` | `sbmig/remediations/fixer.py` | 시도마다 LLM이 허용된 파일만 바꿨는지 확인하는 함수 `edit_guard`를 만듭니다. 바뀐 경로를 `check_paths`로 봅니다. 목록 밖의 파일을 바꾸거나 파일을 만들거나 지우는 것도 거절합니다. |
| 4.4.5 | `BuildFixLoop.run` | `sbmig/loop/fixloop.py` | 이관이 쓰는 스크립트 수정 루프를 그대로 돌립니다. KB는 쓰지 않으려고 `NullKnowledgeBase`를 넘깁니다. 대상마다 `fix_loop_max_iterations`번까지 돕니다. 자세한 것은 [02b-migration-fix-loop.md](02b-migration-fix-loop.md)에 있습니다. |
| 4.4.6 | `plan_notes` | `sbmig/remediations/fixer.py` | LLM 프롬프트에 넣을 안내를 만듭니다. 조치가 올린 버전과 지켜야 할 규칙이 들어갑니다. 조치만 하는 실행이면 `fix_scope`(4절)도 함께 넘깁니다. |
| 4.4.7 | `compare_trees` | `sbmig/remediations/fixer.py` | 루프가 어떤 파일을 바꿨는지 찾습니다. 원래 수정본과 작업 복사본을 git이 아니라 바이트로 비교합니다. |
| 4.4.8 | `unified_patch` | `sbmig/remediations/fixer.py` | 바뀐 파일들의 diff를 만듭니다. |
| 4.5 | `_fix_tree_hash` | `sbmig/remediations/graph.py` | 고친 파일을 넣으면 수정본의 해시가 얼마가 될지 `expected.json`에서 계산해 함께 저장합니다. 재개할 때 같은 수정본인지 이 값으로 확인합니다. |
| 5 | `_set_aside_first_loop` | `sbmig/remediations/graph.py` | 버전을 되돌리기 전에 첫 루프의 결과를 따로 옮겨 두고 저장합니다. 사유는 `versions chosen without a patched version were taken back`입니다. |
| 5.1 | `_keep_first_loop` | `sbmig/remediations/graph.py` | 첫 루프의 폴더를 `fixloop-before-take-back/`으로 옮깁니다. 옮기지 못하면 두 번째 루프를 시작하지 않습니다. |
| 6 | `_take_back_no_hint` | `sbmig/remediations/graph.py` | 힌트 없이 고른 제안을 모두 되돌리고 다시 빌드합니다(`build-without-newest.log`). 되돌린 제안은 `manual_review` 잔여(`facts.why=no_hint_broke_build`)가 되고, 계획에는 decision `taken_back`으로 남습니다. |
| 6.1 | `_remake_without` | `sbmig/remediations/graph.py` | 12절과 같은 구현입니다. 다만 여기서는 상태를 먼저 저장하고 계획을 씁니다. |
| 7 | `_kept_by_fix` | `sbmig/remediations/graph.py` | 수정 루프가 고쳐서 빌드가 통과했으면, 힌트 없이 고른 제안마다 그대로 남긴다는 기록 `no_hint_kept_by_fix`를 남깁니다. |

읽는 것 / 쓰는 것: `rounds/<r>/fixloop/`(`loop.json`, `journal.jsonl`, `logs/`, `tree/`, `fixed/`),
`fix.patch`, `fixloop-interrupted-<n>/`, `fixloop-before-take-back/`,
`build-without-newest.log`를 씁니다. 상태에는 `RoundState.fix`, `fix_first_build`, `fix_discarded`를 씁니다.
저널에는 `remediation_fix_loop`(`phase`: `not_started`, `start`, `end`),
`remediation_fix_discarded`, `remediation_fix_interrupted`, `no_hint_taken_back`,
`no_hint_rebuilt`를 남깁니다. 루프 폴더의 저널에는 `remediation_fix_loop_start`, `remediation_fix_rejected`,
`remediation_fix_build_side`, `remediation_fix_llm_unavailable`이 남습니다.

멈추거나 실패하는 경우: 루프가 고치지 못한 사유는 `stop requested`, `time budget used up`,
`not fixed: <n> error(s) left`, `rejected: <위반>`, `llm unavailable`, `error: <예외>`
가운데 하나입니다. 시작하지 못했으면 `attempted: false`로 남습니다. 루프 도중에 중지하면 STOPPED
`stop requested during the round <r> build fix`가 됩니다. 재개하면 그 루프는 결과로 보지 않으며, 루프를
다시 돌 수 있습니다. 루프가 고치지 못하면 수정본을 바꾸지 않고 16절로 갑니다.

## 14. 확인 빌드

언제 도는지: 루프가 고쳤다고 돌려준 뒤에 돕니다. 재개했을 때 저장된 고침(루프가 고친 파일)이 있어도 돕니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_confirm_fix` | `sbmig/remediations/graph.py` | 루프가 고친 내용을 수정본에 넣고 정말 빌드되는지 확인합니다. 고친 바이트를 덮어쓰고 확인 빌드를 돌립니다. 통과하면 라운드를 이어 갑니다. |
| 1.1 | `_overlay_fix` | `sbmig/remediations/graph.py` | `fixloop/fixed/`의 파일을 수정본의 같은 경로에 덮어씁니다. 루프가 고친 파일을 수정본에 넣는 함수는 이것뿐입니다. 두 번 불러도 결과가 같습니다. |
| 1.1.1 | `_fix_paths` | `sbmig/remediations/graph.py` | 덮어쓸 파일이 모두 manifest에 있고 `is_editable`이 허용하는 경로인지 다시 확인합니다. 하나라도 아니면 그 고침은 쓰지 않습니다. |
| 1.1.2 | `_copy_over` | `sbmig/remediations/graph.py` | 파일의 내용만 바꾸고 권한은 그대로 둡니다. |
| 1.2 | `_sync_candidate` | `sbmig/remediations/graph.py` | 재개했을 때 저장된 고침을 아직 쓸 수 있는지 확인합니다. 고침을 덮어쓴 뒤 수정본을 기대한 바이트(고침 포함)로 맞추고 `_fix_tree_hash`의 값과 비교합니다. 다르면 고침을 버리고(`discarded: the stored fix is not usable`), 루프가 없었던 것처럼 `_run_build`로 다시 빌드합니다. |
| 1.3 | `_package` | `sbmig/remediations/graph.py` | 확인 빌드를 돌립니다. 로그는 `rounds/<r>/build-fixed.log`입니다. |
| 1.4 | `_discard_fix` | `sbmig/remediations/graph.py` | 쓸 수 없는 고침을 버립니다. 결과를 `rs.fix_discarded`로 옮겨 상태를 저장하고, 그다음에만 `fixed/`와 `fix.patch`를 지웁니다. |
| 1.5 | `_drop_fix_files` | `sbmig/remediations/graph.py` | 버린 고침의 파일을 지웁니다. |
| 2 | `_fix_not_applied` | `sbmig/remediations/graph.py` | 루프가 빌드 오류를 고치지 못했으면 `_candidate_failed`를 불러 조치를 끝내고, 고치지 못한 이유를 메시지에 붙입니다. 루프 도중에 중지 요청이 왔으면 STOPPED로 멈춥니다. 메시지 끝에 `automatic build fix: <사유>`, `automatic build fix made no attempt: …`, `automatic build fix not started: …` 가운데 하나를 붙입니다. |

멈추거나 실패하는 경우: 확인 빌드 직전이나 도중에 중지해도 고침을 버리지 않습니다. STOPPED로 멈추고, 재개하면 다시 확인합니다. 확인 빌드가 실패하면 덮어쓴 파일을
먼저 되돌리고, 상태를 저장한 뒤 고침 파일을 지웁니다(사유 `error: confirming build failed`). 그다음은 16절로 갑니다. 힌트 없는 버전을 둔
루프였으면 실패로 끝내지 않고 13절의 되돌리기로 갑니다.

## 15. 해석 검증과 확정

언제 도는지: 수정본 빌드가 통과했거나 오류 비교에서 새 오류가 없을 때 돕니다. 첫 빌드, 되돌린 뒤의 빌드, 확인 빌드 가운데 어느 것이
통과해도 됩니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_verify` | `sbmig/remediations/graph.py` | 라이브러리 버전이 계획대로 바뀌었는지 확인합니다. 수정본에서 `dependency:tree`를 다시 돌리고, 빌드된 war와 실행 jar 안에 든 jar도 읽습니다. |
| 1.1 | `ServerMaven.resolve` | `sbmig/remediations/maven.py` | 수정본에서 Maven이 실제로 고른 의존성을 다시 읽습니다(`rounds/<r>/resolved.json`). |
| 1.2 | `ServerMaven.packaged` | `sbmig/remediations/maven.py` | war나 실행 jar 안에 어떤 jar가 들었는지 읽습니다. `WEB-INF/lib`와 `BOOT-INF/lib`를 보고, 버전은 안쪽 `pom.properties`에서만 읽습니다. |
| 1.3 | `verify_resolution` | `sbmig/remediations/apply.py` | 제안한 버전이 Maven의 해석 결과에 나타났고, 제안이 정한 모듈의 war·jar에 옛 버전의 jar가 남지 않았는지 확인합니다. 제안이 정한 모듈에서 from 버전이 to 버전으로 바뀌어야 합니다. 제안에 없는 직접 의존성의 버전은 그대로여야 합니다. 같은 property나 부모·BOM을 올려 함께 바뀐 것은 괜찮습니다. "직접 선언"인지는 모듈마다 봅니다. `info:`로 시작하는 줄은 참고용입니다. |
| 2 | `split_ineffective` | `sbmig/remediations/apply.py` | 검증에서 나온 문제가 모두 "넣은 override가 효과 없음"인지 가려냅니다. |
| 3 | `_drop_ineffective` | `sbmig/remediations/graph.py` | 효과가 없는 override를 빼고 수정본을 다시 만들어 빌드합니다. 뺀 제안은 decision `ineffective`와 `manual_review` 잔여로 바꿉니다(`override_ineffective`). 나머지 제안만 적용해 한 번 더 빌드하고 검증합니다. |
| 4 | `_commit_round` | `sbmig/remediations/graph.py` | 검증을 통과한 수정본을 이 라운드의 결과로 확정합니다. 수정본을 기대한 바이트로 한 번 더 맞춘 뒤 `accepted/`로 옮깁니다(`round_committed`). 다음은 `freeze_delivery`입니다. |
| 4.1 | `_commit` | `sbmig/remediations/graph.py` | `accepted/` 폴더를 수정본의 내용으로 바꿉니다. 먼저 `accepted.new`로 복사한 뒤 이름을 두 번 바꿔 교체합니다. |
| 4.1.1 | `replace` | `sbmig/remediations/fsops.py` | 파일이나 폴더의 이름을 바꿉니다. Windows에서 다른 프로그램이 잡고 있으면 기다렸다가 다시 합니다. |

멈추거나 실패하는 경우: 효과 없는 override 말고 다른 문제가 있거나, 그것을 빼고 다시 검증해도 문제가 있으면 FAILED `resolution_mismatch`로
끝납니다. 이런 수정본은 어떤 설정에서도 결과 ZIP에 넣지 않습니다. 빼고 나서 남은 제안이 없으면 `evaluate`로 갑니다.

## 16. 실패한 수정본 처리

언제 도는지: 12절부터 14절까지에서 조건이 맞는 것을 모두 해 보고도 수정본 빌드가 실패할 때 돕니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_candidate_failed` | `sbmig/remediations/graph.py` | 수정본 빌드가 실패한 조치를 FAILED로 끝냅니다. 중지 요청이 있으면 STOPPED로 멈춥니다. `_build_failed`를 부르고, 오류 비교에서 새 오류가 나왔으면 그 문장을 메시지 앞에 붙입니다. |
| 1.1 | `_new_errors_text` | `sbmig/remediations/graph.py` | 조치 전 빌드에 없던 새 오류의 개수와 앞의 세 개를 영어 문장으로 만듭니다. 새 오류가 없으면 두 빌드의 실패가 다르다고 본 까닭을 씁니다. |
| 2 | `_build_failed` | `sbmig/remediations/graph.py` | 실패한 수정본을 결과 ZIP에 넣을지 `remediation.failed_candidate` 설정대로 정하고 끝냅니다. `include`(기본)면 실패한 수정본을 결과 ZIP으로 만들고, `discard`면 넣지 않습니다. |
| 2.1 | `_Holder.deliver_failed_candidate` | `sbmig/remediations/graph.py` | 빌드에 실패한 수정본을 결과 ZIP으로 만듭니다. 완성 표시가 있을 때만 만들고, `build_ok=false`, `scanned=false`로 적습니다. 재검사는 하지 않습니다. 앞 라운드의 검증된 ZIP은 `result-r<k>-verified.zip`으로 복사해 둡니다(`verified_delivery_kept`, `failed_candidate_delivered`). |
| 2.2 | `_Holder.verified_earlier` | `sbmig/remediations/graph.py` | 지금 있는 결과 ZIP이 앞 라운드에서 빌드, 확정, 재검사를 모두 마친 것인지 확인합니다. |
| 2.3 | `_Holder.discard_candidate` | `sbmig/remediations/graph.py` | 수정본을 버립니다. 앞 라운드의 검증된 결과 ZIP이 있으면 그대로 두고(`earlier_delivery_kept`), 없으면 결과 ZIP을 지웁니다. |

멈추거나 실패하는 경우: FAILED `candidate_build_failed`로 끝납니다. 설정이 `include`면 `report.md`는
"빌드가 실패한 수정본" 경고로 시작합니다. `delivery.json`의 `build_ok`가 false인 결과 ZIP은 배포하면 안 됩니다.
완성 표시가 없는 수정본은 일부만 복사됐을 수 있어 결과 ZIP에 넣지 않습니다(`candidate_not_vouched`).

## 17. `freeze_delivery`: 결과 ZIP 만들기

언제 도는지: 라운드를 확정한 뒤에 돕니다. 바꾼 것이 없는 라운드 0의 결과 ZIP과 실패한 수정본의 ZIP도 같은 교체 함수를 씁니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_freeze_delivery` | `sbmig/remediations/graph.py` | 확정한 `accepted/`로 결과 ZIP을 만드는 노드입니다. 빌드가 실패했지만 오류 비교를 통과해 확정한 라운드가 있으면 `build_ok=false`, `build_tolerated=true`로 적습니다. 다음은 `rescan`입니다. |
| 1.1 | `_Holder.install_delivery` | `sbmig/remediations/graph.py` | 결과 ZIP을 새것으로 바꿉니다. 도중에 끊겨도 `recover_delivery`가 맞출 수 있도록 다음 순서를 지킵니다. 임시 이름으로 ZIP을 만들고, 표식 `.result.next.json`을 남깁니다. 실패한 수정본의 ZIP으로 바꿀 때는 앞 라운드의 검증된 ZIP을 복사해 둡니다. 그다음 `os.replace`로 바꾸고, `state.delivery`와 `delivery.json`을 쓰고, 상태를 저장한 뒤 표식을 지웁니다. |
| 1.1.1 | `freeze_delivery` | `sbmig/remediations/intake.py` | manifest에 있는 파일만 담아 ZIP을 만듭니다. 순서를 정렬하고 시각(1980-01-01)과 권한을 고정합니다. |
| 1.1.2 | `_copy_atomic` | `sbmig/remediations/graph.py` | 검증된 ZIP을 임시 이름으로 복사한 뒤 제 이름으로 바꿉니다. 복사하다 만 파일이 제자리에 남지 않습니다. |
| 2 | `recover_delivery` | `sbmig/remediations/graph.py` | 결과 ZIP을 바꾸던 도중에 끝났으면 다음에 이 조치를 열 때 `delivery.json`과 상태를 실제 ZIP에 맞춥니다(5절). |

읽는 것 / 쓰는 것: `delivery/result.zip`, `delivery/delivery.json`,
`delivery/result-r<k>-verified.zip`(+ `.json`)을 씁니다. `delivery/.result.next.zip`과
`.result.next.json`은 바꾸는 동안에만 있습니다. `result.zip`을 쓰는 곳은 이 함수뿐입니다. 지우는 곳은 하나 더 있습니다. 수정본을 버릴 때 앞 라운드에서 검증을 마친
결과 ZIP이 없으면 `_Holder.discard_candidate`가 지웁니다(16절).

멈추거나 실패하는 경우: 새 ZIP을 만들지 못하면 앞 결과 ZIP이 그대로 남고 FAILED
`internal_error`(`delivery_not_written`)로 끝납니다. ZIP을 바꾼 뒤 기록을 쓰지 못하면 새 ZIP을 유지하고
표식을 남긴 채 FAILED `internal_error`(`delivery_record_not_written`)로 끝납니다. 이때는 다음에 이
조치를 열 때 `recover_delivery`가 기록을 씁니다.

## 18. `rescan`: 결과 ZIP 재검사

언제 도는지: `freeze_delivery` 다음에 돕니다. 이 검사의 라벨은 `final-r<r>`입니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_rescan` | `sbmig/remediations/graph.py` | 결과 ZIP을 IVAS에 다시 올려 취약점이 없어졌는지 검사하는 노드입니다. 먼저 결과 ZIP의 sha256이 만들 때의 값과 같은지 보고, 그 바이트를 그대로 검사합니다. 결과에 따라 `delivery.scanned`를 정하고 `evaluate`로 갑니다. |
| 1.1 | `sha256_file` | `sbmig/remediations/models.py` | 결과 ZIP의 sha256을 다시 계산합니다. |
| 1.2 | `_Holder.scan` | `sbmig/remediations/graph.py` | 7절과 같은 함수로 검사합니다. 여기서도 같은 ZIP을 두 번 올리지 않습니다. |
| 1.3 | `_Holder.mark_scanned` | `sbmig/remediations/graph.py` | `delivery.scanned`를 참이나 거짓으로 씁니다. 결과 ZIP의 `build_ok`나 `build_tolerated`가 참이고, 재검사가 완료됐고, 검사한 sha256이 결과 ZIP과 같을 때만 참입니다. 빌드에 실패한 수정본의 ZIP은 늘 거짓입니다. |

읽는 것 / 쓰는 것: `scans/final-r<r>.json`, `state.final_scan`, `RoundState.scan_label`,
`delivery/delivery.json`을 씁니다.

멈추거나 실패하는 경우: 결과 ZIP이 없거나 바뀌었거나 IVAS가 다른 sha256을 검사했으면 FAILED `zip_hash_mismatch`로 끝납니다. 검사가
미완료면 INCOMPLETE `scan_incomplete`, 업로드 결과를 알 수 없으면 AWAITING_CONFIRMATION, 중지하면 STOPPED입니다.

## 19. `evaluate`: 다음 라운드인가, 끝인가

언제 도는지: `rescan` 다음에 돕니다. 바꿀 것이 없어 앞 노드들이 바로 보냈을 때도 돕니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_evaluate` | `sbmig/remediations/graph.py` | 한 라운드를 더 돌지, 여기서 끝낼지 정하는 노드입니다. 마지막 검사가 완전하고, 조치 대상이 남았고, 이번 라운드를 확정했고, 라운드가 `remediation.max_rounds`(기본 3)보다 작으면 라운드를 하나 올리고 `inventory`로 갑니다(`next_round`). 하나라도 아니면 사유를 모아 끝냅니다. |
| 1.1 | `_Holder.split` | `sbmig/remediations/graph.py` | 남은 취약점을 셉니다. 조치 대상만 셉니다. |
| 1.2 | `is_file_residual` | `sbmig/remediations/inventory.py` | 잔여가 파일 컴포넌트에서 온 것인지 확인합니다. `report` 모드면 그런 잔여를 상태에서 뺍니다(`file_residuals_dropped`). |
| 1.3 | `tolerated_message` | `sbmig/remediations/graph.py` | 실패를 허용한 실행의 메시지에 넣을 영어 문장을 만듭니다. 바꾼 버전을 빌드로 확인했는지 적습니다. 오류 비교로 확정한 라운드가 있으면 조치 전 빌드의 오류 수도 적습니다. |
| 1.4 | `_Holder.finish` | `sbmig/remediations/graph.py` | SUCCEEDED로 끝낼지 INCOMPLETE로 끝낼지 정합니다. 실패를 허용한 실행에 빌드로 확인하지 못한 변경이 있으면 INCOMPLETE이고, 첫 사유는 `baseline_build_failed`입니다. |
| 1.4.1 | `_Holder.fill_counts` | `sbmig/remediations/graph.py` | 화면과 보고서에 쓸 숫자를 세어 `state.counts`에 채웁니다. 취약점 수, 고친 수, 잔여 행, 제안, 라이브러리 묶음 수가 들어갑니다. |
| 1.4.2 | `split` | `sbmig/remediations/libcount.py` | 조치 전에 취약했던 라이브러리를 결과에 따라 나눕니다. `fixed`, `inhouse`, `raised`, `manual`, `other` 가운데 하나에만 넣습니다. 버전을 바꾸지 않은 라이브러리는 재검사에 나오지 않아도 `fixed`로 보지 않습니다. |
| 1.4.3 | `counts` | `sbmig/remediations/libcount.py` | 나눈 묶음마다 라이브러리가 몇 개인지 세어 `*_libraries` 값으로 바꿉니다. |

SUCCEEDED로 끝나려면 다음 조건을 모두 만족해야 합니다. 조치 전 빌드가 통과해야 합니다. 실패를 허용한 실행이면 그 대신, 빌드로 확인하지
못한 변경이 없어야 합니다. 제안을 적용한 라운드는 모두 빌드나 오류 비교를 통과하고 확정되어야 합니다. 마지막 검사가 완전해야 하고, 결과
ZIP의 sha256이 마지막 검사의 sha256과 같아야 합니다. `delivery.build_ok`(또는 `build_tolerated`)와
`scanned`가 참이어야 합니다. 잔여가 없어야 하고, 마지막 검사에 조치 대상도 없어야 합니다.

사유가 여럿이면 정해진 순서로 늘어놓고, 첫 사유를 `state.reason`에 넣습니다. 순서는 `baseline_build_failed`,
`scan_incomplete`, `zip_hash_mismatch`, `candidate_build_failed`, `residual_findings`,
`manual_review`, `no_candidate_version`, `inhouse_artifact`, 그 밖(이름순), `rounds_exhausted`입니다.

## 20. `report`: 보고서 쓰기

언제 도는지: 끝 상태에서만 돕니다. 이 노드가 도중에 끊겼으면 보고서를 한 번 더 씁니다. 다음에 그 조치를 열 때
`write_pending_report`가 쓰거나, 웹 서버(`RemediationManager.repair_final`,
`remediation_final_repair`)가 씁니다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `_wrap` | `sbmig/remediations/graph.py` | 보고서 노드를 감싸는 부분입니다. 시각과 노드를 먼저 정하고 `_report`를 부릅니다. 보고서 쓰기가 실패해도 끝 상태를 바꾸지 않고, `report not written` 문장은 한 번만 붙입니다. |
| 1.1 | `_without_report_note` | `sbmig/remediations/graph.py` | 전에 보고서를 쓰지 못해 붙었던 `report not written` 문장을 메시지에서 뗍니다. `_wrap`이 보고서를 다시 쓰기 전에 부릅니다. |
| 1.2 | `_report` | `sbmig/remediations/graph.py` | `write_report`를 불러 보고서를 씁니다. 그 전에 끊긴 수정 루프의 LLM 사용량을 상태에 넣습니다. 위험도를 나누는 점수, 사내 안내 문장, 사내 아티팩트의 g:a를 함께 넘깁니다. |
| 1.2.1 | `write_report` | `sbmig/remediations/report.py` | `fix.patch`, `report.json`, `report.md`를 씁니다. 쓰다 만 파일이 남지 않도록 파일마다 한 번에 바꿔 씁니다. |
| 1.2.1.1 | `write_fix_patch` | `sbmig/remediations/report.py` | 수정 루프가 고친 내용을 파일 하나로 모읍니다. 확정한 라운드의 `rounds/<r>/fix.patch`를 `# round <r>` 줄과 함께 이어 붙입니다. |
| 1.2.1.2 | `build_report_json` | `sbmig/remediations/report.py` | 도구가 읽을 보고서의 내용을 만듭니다. 상태 전체, 검사 요약, 라운드별 계획 요약, 결과 ZIP이 검사한 ZIP과 같은지, 제외 항목, 사내 묶음을 담습니다. 번역은 넣지 않습니다. |
| 1.2.1.3 | `build_report_md` | `sbmig/remediations/report.py` | 사람이 읽을 한국어 보고서의 본문을 만듭니다. 절의 순서는 아래 행들과 같고, 쓸 내용이 없는 절은 넣지 않습니다. |
| 1.2.1.3.1 | `_result_lines` | `sbmig/remediations/report.py` | 제목 바로 아래에 결과 블록을 씁니다. 상태, 허용한 빌드 실패, 새 오류, JDK 한 줄이 들어갑니다. |
| 1.2.1.3.2 | `_failed_delivery_block` | `sbmig/remediations/report.py` | 결과 ZIP이 빌드에 실패한 수정본이면 경고 블록을 씁니다. |
| 1.2.1.3.3 | `_unfixed_line` | `sbmig/remediations/report.py` | 자동 수정이 빌드 오류를 고치지 못했으면 어떻게 끝났는지 한 줄로 씁니다(`i18n.fix_failed_ko` 등). |
| 1.2.1.3.4 | `_summary_section` | `sbmig/remediations/report.py` | 「요약」 표를 씁니다. 숫자는 라이브러리 묶음으로 셉니다. 마지막 검사에 조치가 읽지 않는 요약 범주의 건수가 있으면 한 문장으로 알립니다(`unhandled_categories`, `unhandled_sentence`). |
| 1.2.1.3.5 | `_next_steps` | `sbmig/remediations/report.py` | 담당자가 할 일을 「해야 할 일」 번호 목록으로 씁니다. |
| 1.2.1.3.6 | `_proposal_section` | `sbmig/remediations/report.py` | 어떤 라이브러리를 어느 버전으로 올렸는지 표로 씁니다. 「조치 완료」와 「버전을 올렸지만 취약점이 남은 라이브러리」 두 절에 씁니다. |
| 1.2.1.3.7 | `_fix_section` | `sbmig/remediations/report.py` | 수정 루프가 고친 내용을 알리는 「빌드 오류 수정」 절을 씁니다. |
| 1.2.1.3.8 | `_inhouse_section` | `sbmig/remediations/report.py` | 사내 아티팩트에서 온 취약점을 아티팩트별로 묶어 쓰고, 안내 문장 `remediation.inhouse_message`를 넣습니다. 사내 프레임워크 묶음은 제목에 그렇다고 표시합니다. |
| 1.2.1.3.9 | `_manual_section` | `sbmig/remediations/report.py` | 「직접 확인이 필요한 취약점」 절을 설명별로 묶어 씁니다. 이유와 할 일은 `_why_todo`가 만들고, 되돌린 올림에 관한 것은 `_strands_todo`가 만듭니다. |
| 1.2.1.3.10 | `_excluded_section` | `sbmig/remediations/report.py` | `ignore_actions` 설정으로 조치에서 뺀 항목을 씁니다. |
| 1.2.1.3.11 | `_files_section` | `sbmig/remediations/report.py` | `report` 모드일 때 파일 컴포넌트에서 나온 취약점을 따로 씁니다. |
| 1.2.1.3.12 | `_unchanged_section` | `sbmig/remediations/report.py` | 조치가 건드리지 않은 것을 「변경하지 않은 것」 절에 씁니다. 이관처럼 뺀 pom이 있으면 한 줄로 알립니다(`left_out_line`). |
| 1.2.1.3.13 | `_record_section` | `sbmig/remediations/report.py` | 접어 둔 처리 기록을 씁니다. 상태, 사유 코드, 제안 id는 여기에만 나옵니다. |
| 1.2.1.4 | `ko_display` | `sbmig/remediations/i18n.py` | 저장된 영어 문장을 보고서에 쓸 한국어로 바꿉니다. 조각마다 바꾸고, 규칙에 없는 조각은 "원문: `…`"으로 붙입니다. 코드에 새 영어 문장을 넣으면 `i18n.py`에도 규칙을 넣어야 합니다. |
| 1.2.1.5 | `split` | `sbmig/remediations/libcount.py` | 라이브러리를 19절과 같은 묶음으로 나눕니다. 보고서의 숫자도 이 묶음 하나로 셉니다. |
| 2 | `write_pending_report` | `sbmig/remediations/graph.py` | 끝난 조치인데 보고서가 빠져 있으면 다시 씁니다. 지금 상태로 쓴 보고서가 없을 때(`report_pending`) 보고서 노드만 한 번 돌립니다(`report_rewritten`). |
| 2.1 | `report_written` | `sbmig/remediations/graph.py` | 지금 상태로 쓴 보고서가 있는지 확인합니다. `report.md`가 있고 `report.json`의 `state.updated`가 지금 상태의 값과 같으면 있는 것으로 봅니다. |

읽는 것 / 쓰는 것: 실행 폴더 맨 위에 `report.md`, `report.json`, `fix.patch`를 씁니다. 이관에 이어 돈 조치면
`chain.summary`가 이관 보고서에 넣을 조치 요약(`RunReport.remediation`)을 만듭니다.

멈추거나 실패하는 경우: 보고서 노드가 실패해도 끝 상태는 바뀌지 않습니다. 메시지 끝에 `report not written: …`이 한 번만 붙습니다.

## 21. 상태, 사유, 재개

### 21.1 `RemediationState`의 주요 필드(`state.json`)

| 필드 | 뜻 |
|---|---|
| `id`, `name` | 조치 id와 이름입니다. 이관에 이어 돈 조치의 id는 이관 run id입니다. 이름은 업로드한 파일 이름이고, 웹 실행이면 입력한 프로젝트명입니다. 보고서 제목에 씁니다. |
| `created`, `updated` | 만든 시각과 마지막으로 저장한 시각입니다. `report_written`은 저장 시각을 보고 보고서가 이 상태로 쓴 것인지 봅니다. |
| `status`, `reason`, `reasons`, `message` | 상태, 첫 사유, 모든 사유, 운영자가 읽을 영어 문장입니다. |
| `node`, `next_node` | 마지막으로 돈 노드와, 재개할 때 시작할 노드입니다. |
| `round` | 지금 라운드입니다. 1부터 셉니다. |
| `stop_requested`, `owner` | 중지 요청이 있었는지와, 지금 조치를 돌리는 프로세스의 표식입니다. |
| `policy_hash`, `configs` | 정책 해시와 이 실행이 쓴 설정 파일입니다. 정책 해시가 바뀌면 열린 계획을 다시 만듭니다. |
| `intake` | 접수 결과입니다(`zip_sha256`, `files`, `tree_hash`, `project_root`, `build_output_files`). |
| `boundary` | 실행 경계 검사의 결과입니다(`code`, `path`, `action`, `detail`). |
| `baseline_build`, `baseline_tolerated` | 조치 전 빌드의 결과와, 그 빌드가 실패해도 이어 가는 실행인지입니다. |
| `baseline_scan`, `final_scan`, `scan_source_sha256` | 조치 전 검사 파일, 마지막 재검사 파일, 검사용 ZIP의 sha256입니다. |
| `pending_upload`, `pending_receipt` | 아직 끝나지 않은 IVAS 작업입니다. 앞의 것은 결과를 모르는 업로드(라벨별 sha256)이고, 뒤의 것은 접수된 분석(라벨별 프로젝트·분석 ID)입니다. |
| `rounds` | 라운드마다 남기는 기록입니다(`RoundState`: `plan`, `applied`, `build`, `verify_problems`, `committed`, `build_compare`, `build_tolerated`, `fix`, `fix_first_build`, `fix_discarded`, `build_changed`, `scan_label`). |
| `delivery` | 지금 결과 ZIP의 정보입니다(`sha256`, `size`, `round`, `build_ok`, `build_tolerated`, `scanned`). |
| `residuals` | 자동으로 고치지 못한 잔여의 목록입니다(`ga`, `version`, `origin`, `reason`, `detail`, `modules`, `via`, `inhouse`, `sources`, `facts`). |
| `counts` | 화면과 보고서에 쓰는 집계입니다(`baseline_findings`, `final_findings`, `fixed`, `residual`, `proposals_applied`, `*_libraries` 등). |
| `build_targets`, `left_out` | 빌드한 대상 폴더와, 이관처럼 빼고 빌드한 pom입니다. |
| `jdk`, `flow` | 조치만 하는 실행이 쓰는 JDK와 실행 종류입니다. 종류가 `remediation`이면 조치만 하는 실행입니다. |

### 21.2 상태와 운영자가 할 일

| 상태 | 뜻 | 운영자가 할 일 |
|---|---|---|
| `QUEUED` / `RUNNING` | 차례를 기다리거나 실행 중입니다. | 기다리거나 stop으로 멈춥니다. |
| `AWAITING_CONFIRMATION` | IVAS에 업로드가 됐는지 알 수 없습니다(`upload_uncertain`). | IVAS에서 이 조치가 올린 이름의 분석을 찾습니다. 이름은 `remediation.ivas_project_name` 틀로 만들고 기본은 `<프로젝트명>-<날짜>`입니다. 기본 이름은 조치 전 검사와 재검사가 같습니다. 없으면 `{"confirm": "reupload"}`로, 있으면 `{"confirm": "receipt", "label", "project_id", "analysis_id"}`로 resume합니다. |
| `STOPPED` | 중지 요청을 받아 다음 노드로 가기 전이나 빌드, 검사 중의 확인 지점에서 멈췄습니다. IVAS 쪽 분석은 취소하지 않습니다. 이어 돈 조치가 시간 한도 때문에 멈췄으면 사유는 `chain_budget`입니다. | resume으로 이어 갑니다. |
| `INTERRUPTED` | 실행 중에 서버나 파드가 내려갔습니다. | 상태를 확인하고 resume합니다. 자동으로 재개하지 않습니다. |
| `SUCCEEDED` | 19절의 조건을 모두 만족했습니다. | `result.zip`을 전달합니다. |
| `INCOMPLETE` | 끝까지 돌았지만 성공은 아닙니다. | 보고서의 잔여 표와 할 일을 담당 팀에 전달합니다. |
| `FAILED` | 빌드 실패, 검증 실패, 실행 경계 거부처럼 더 진행할 수 없는 문제로 끝났습니다. | 아래 사유 표대로 합니다. `delivery.build_ok`가 false인 `result.zip`은 배포하지 않습니다. |
| `AWAITING_APPROVAL` | 승인 단계가 있던 옛 버전이 남긴 상태입니다. | 재개할 수 없습니다(409). 다시 올립니다. |

| 사유 | 어디서 | 운영자가 할 일 |
|---|---|---|
| `not_ready` | 3절, 4절, 6절 | readiness의 `missing`에 나온 것을 채웁니다. IVAS 설정 세 값, JDK, Maven, settings.xml, 승인된 저장소 호스트가 나올 수 있고, 시작점 C에서는 `remediation.trusted_projects`도 나올 수 있습니다. |
| `execution_boundary_refused` | 6절 | `state.boundary`의 `code`를 보고 프로젝트를 고치거나 설정을 바꿉니다. 승인되지 않은 저장소면 `code`가 `foreign_repository`나 `foreign_plugin_repository`입니다. |
| `baseline_build_failed` | 6절 | `baseline/build.log`를 봅니다. 조치는 올린 그대로 빌드되는 프로젝트만 고칩니다. |
| `scan_incomplete` | 7절, 8절, 18절 | `scans/<라벨>.json`의 `incomplete_reasons`를 보고 다시 돌립니다. |
| `upload_uncertain` | 7절, 18절 | 위 표의 `AWAITING_CONFIRMATION` 줄에 적은 대로 IVAS를 확인하고 resume합니다. |
| `zip_hash_mismatch` | 7절, 18절, 19절 | 다시 올립니다. |
| `manual_review` | 8절, 9절, 10절, 12절, 13절, 15절 | 잔여의 `detail`과 보고서의 할 일을 봅니다. |
| `no_candidate_version` | 9절 | 잔여의 `detail`에 저장소 버전 목록과 제외한 이유가 있습니다. 그것을 보고 버전을 정하거나 `policy.pins`에 넣습니다. |
| `policy_denied`, `inhouse_artifact`, `unknown_provenance`, `stale_location`, `inventory_incomplete` | 9절 | 담당 팀이나 사내 아티팩트 담당자에게 전달합니다. |
| `text_only_violation` | 10절, 12절, 15절 | 조치 코드의 버그입니다. `rounds/<r>/apply.json`과 `verify_problems`를 개발자에게 넘깁니다. |
| `candidate_build_failed` | 12절, 16절 | `rounds/<r>/build.log`, 메시지 끝의 `automatic build fix: …`, `rounds/<r>/fixloop/journal.jsonl`을 봅니다. |
| `resolution_mismatch` | 15절 | 제안이 정한 모듈이 계획한 버전으로 해석되지 않은 것입니다. `rounds/<r>/resolved.json`을 봅니다. |
| `residual_findings`, `rounds_exhausted` | 19절 | 재검사에 조치 대상이 남은 것입니다. 라운드를 다 썼으면 `rounds_exhausted`가 함께 붙습니다. |
| `stop_requested` | 5절 | resume으로 이어 갑니다. |
| `internal_error` | 5절, 11절, 16절, 17절 | 메시지를 봅니다. `could not be put back`이 있으면 `rounds/<r>/candidate/`의 권한을 확인합니다. `could not be written`이 있으면 디스크와 권한을 확인합니다. |
| `chain_budget` | 1절 | resume합니다. 새 파드에서 시간을 처음부터 다시 잽니다. |

### 21.3 재개

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `RemediationManager.resume` | `sbmig/remediations/service.py` | 사람이 재개를 요청하면 상태를 고치고 조치를 대기열에 넣습니다. 확인을 기다리던 조치면 함께 온 `confirm`을 봅니다. `reupload`면 `pending_upload`를 지워 다시 올리게 하고, `receipt`면 `pending_receipt`로 옮겨 그 분석을 이어서 조회하게 합니다. |
| 1.1 | `approval_removed` | `sbmig/remediations/graph.py` | 승인 단계가 있던 옛 버전이 남긴 승인 대기 상태인지 봅니다. 그렇다면 409로 거절합니다. |
| 1.2 | `can_resume` | `sbmig/remediations/graph.py` | 재개할 수 있는 상태인지 확인합니다. `AWAITING_CONFIRMATION`, `STOPPED`, `INTERRUPTED` 가운데 하나이고 `next_node`가 아는 노드여야 합니다. |
| 1.3 | `RemediationManager._dispatch_chained` | `sbmig/remediations/service.py` | Job 모드에서, 이관에 이어 돈 조치를 재개합니다. 확인 응답을 `state.json`에 쓰고 새 빌드 파드를 큐에 넣습니다. 큐가 거절하면 `state.json`을 되돌립니다. |
| 1.4 | `RemediationManager._execute_chained` | `sbmig/remediations/service.py` | in-process 모드에서, 이관에 이어 돈 조치를 `chain.resume`으로 다시 돌립니다. |
| 2 | `resume` | `sbmig/remediations/chain.py` | 멈춘 조치를 이어서 돌립니다. 빌드 파드의 `remediation-resume` 작업이 부릅니다. 이미 끝난 조치인데 결과 ZIP 기록이나 보고서가 덜 쓰였으면 그것만 씁니다. 아니면 폴더를 점유하고 상태를 다시 읽은 뒤 `_drive`를 부릅니다. 시간 한도는 처음부터 다시 잽니다. |
| 2.1 | `final_repair_needed` | `sbmig/remediations/graph.py` | 끝난 조치에 바꾸다 만 결과 ZIP이나 쓰지 못한 보고서가 있으면 참을 돌려줍니다. |
| 2.2 | `_remediation_only` | `sbmig/remediations/chain.py` | 조치만 하는 실행이면 참을 돌려줍니다. `state.json`의 `flow`를 먼저 보고, 없으면 실행 폴더의 `report.json`을 봅니다. 수정 루프의 범위와 조치 전 빌드에 관한 문장이 이 답에 따라 달라집니다. |
| 3 | `RemediationManager._recover` | `sbmig/remediations/service.py` | 웹 서버가 시작할 때, 다른 프로세스가 남긴 `QUEUED` / `RUNNING` 조치를 `INTERRUPTED`로 바꿉니다. 자동으로 재개하지는 않습니다. 끝났는데 결과 ZIP 기록이나 보고서가 덜 쓰인 조치는 그것을 씁니다. |
| 4 | `RemediationManager.stop` | `sbmig/remediations/service.py` | 조치에 중지를 요청합니다. 이관에 이어 돈 조치면 이관 실행 폴더에 `stop.request`를 씁니다. |

재개하면 멈춘 노드에 따라 다음과 같이 이어 갑니다.
- 검사 노드에서는 `pending_receipt`가 있으면 다시 올리지 않고 그 분석을 조회합니다. `pending_upload`만 있으면 사람이 확인해 주기 전에는 멈춰
  있습니다. sha256이 같고 끝까지 마친 조치 전 검사가 저장되어 있으면 다시 올리지 않습니다.
- `build` 노드에서는 끊긴 루프의 사용량을 한 번만 세고 폴더를 `fixloop-interrupted-<n>/`으로 남깁니다. 저장된 고침은
  수정본의 해시가 같을 때만 다시 확인 빌드합니다. 되돌려 보던 제안은 계획을 저장된 잔여에 맞춘 뒤 이어 갑니다. 완성 표시가 없으면
  `apply`로 돌아갑니다.
- 결과 ZIP을 바꾸던 도중이었으면 `recover_delivery`가 마저 맞춥니다. `accepted/`를 바꾸던 도중이었으면 `_recover_accepted`가
  되살립니다.
- 조치만 하는 실행은 저장된 JDK로만 이어 갑니다. 그 JDK가 없으면 `not_ready`로 끝냅니다.

## 22. 표: 제안이 끝날 수 있는 decision 값

| decision | 함수 | 파일 | 뜻 |
|---|---|---|---|
| `auto` | `plan_round` | `sbmig/remediations/planner.py` | 계획의 모든 제안이 처음에 갖는 값입니다. 이 값을 가진 제안은 모두 적용합니다. |
| `auto` | `_remake_without` | `sbmig/remediations/graph.py` | 되돌렸던 제안을 다시 적용할 때(`restore`) 이 값으로 되돌립니다. |
| `auto` | `_reconcile_trials` | `sbmig/remediations/graph.py` | 재개할 때, 되돌린 기록이 없는 제안을 이 값으로 두어 다시 적용합니다. |
| `ineffective` | `_drop_ineffective` | `sbmig/remediations/graph.py` | override를 넣었는데도 Maven이 쓰는 버전이 바뀌지 않아 다시 뺀 제안입니다. 같은 실행에서 다시 제안하지 않습니다. |
| `taken_back` | `_take_back_no_hint` | `sbmig/remediations/graph.py` | 힌트 없이 고른 버전 때문에 빌드가 실패해 되돌린 제안입니다. 값은 `_remake_without`가 씁니다. |
| `strands_artifact_trial` | `_put_back_stranding` | `sbmig/remediations/graph.py` | 다른 아티팩트를 못 찾게 만든 실패 때문에 되돌려 보는 중인 제안입니다. 결국 적용된 제안에는 이 값이 남지 않습니다. 값은 `_remake_without`가 씁니다. |
| `strands_artifact_trial` | `_reconcile_trials` | `sbmig/remediations/graph.py` | 재개할 때, 시험 잔여가 있는 제안을 이 값으로 맞춥니다. |
| `strands_artifact` | `_put_back_stranding` | `sbmig/remediations/graph.py` | 마지막 단계로 되돌린 제안입니다. 값은 `_remake_without`가 씁니다. |
| `strands_artifact` | `_settle_trial` | `sbmig/remediations/graph.py` | 되돌려 본 뒤의 빌드가 그 아티팩트 때문에 더 실패하지 않아, 되돌린 채로 두기로 정한 제안입니다. |
| `strands_artifact` | `_reconcile_trials` | `sbmig/remediations/graph.py` | 재개할 때, `facts.trial`이 없는 잔여가 있는 제안을 이 값으로 맞춥니다. |
| `strands_artifact_skipped` | `_not_again` | `sbmig/remediations/graph.py` | 앞 라운드에서 다른 아티팩트를 못 찾게 만들어 되돌린 것과 (g:a, 목표)가 같아, 이 라운드에서 적용하지 않은 제안입니다. |
| `approved` | `RoundPlan.to_apply` | `sbmig/remediations/models.py` | 승인 단계가 있던 옛 버전의 계획에만 있는 값입니다. 지금 코드는 이 값을 쓰지 않고, 읽을 때는 적용 대상으로 셉니다. |

## 23. 표: 조치의 저널 이벤트와 쓰는 함수

이벤트는 조치 폴더의 `journal.jsonl`에 쓰입니다. 이관에 이어 돈 조치면 `chain.py`의 이벤트가 이관 저널에도
`"scope": "remediation"`과 함께 남습니다. 수정 루프 안의 이벤트(`remediation_fix_loop_start` 등)는
`rounds/<r>/fixloop/journal.jsonl`에 쓰입니다.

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
