# 02b. 이관의 스크립트 수정 루프

이 문서는 [02-migration.md](02-migration.md)의 8절(검증 빌드)이 실패했을 때 도는 수정 루프를 따라간다.
실패한 빌드 하나에서 다음 빌드까지가 한 바퀴다. 그 사이에 오류를 케이스로 묶고, 케이스마다 저장된 스크립트나 LLM의 답을 적용하고,
다음 빌드로 시도를 평가하고, 도움이 안 된 시도는 되돌린다.

- 앞 문서: [02-migration.md](02-migration.md). 뒤 문서: 같은 문서의 9절(빌드가 통과한 뒤).
- 라이브러리 마무리(02 문서 9.1절)도 이 문서의 `_script_attempt`, `_llm_try`, `_run_script`를 그대로 쓴다.
- 사내 프레임워크 프로젝트에서 수정 루프를 끄는 설정과 추가 검사는 [03-migration-framework.md](03-migration-framework.md).
- 취약점 조치의 수정 루프는 다른 구현이다: [04-remediation.md](04-remediation.md).

용어:
- 케이스: L2 서명(`signature_generic`)이 같은 오류의 묶음이다. 여러 파일에 걸칠 수 있다. `case_id`는 그 서명의 해시다.
- 시도(`FixAttempt`): 케이스 하나에 한 번 적용한 것. 출처는 `kb-script`(저장본 재사용), `llm-new`, `llm-augment`, `llm-edit`,
  `sbmig-parent` / `sbmig-version` / `sbmig-resources` / `sbmig-bundled` / `sbmig-jakarta`(LLM 없는 사전 시도)다.
- 라운드: 같은 빌드 결과 위에서 케이스마다 한 번씩 시도하는 묶음이다. 아무것도 적용되지 않으면 같은 빌드로 한 라운드 더 간다.

## 흐름 한눈에 보기

```text
Orchestrator._verify_fix_loop          (실패한 최종 빌드 = 루프의 빌드 1, 다시 빌드하지 않음)
 └ BuildFixLoop.run → _run
    while True:                          바깥 반복 = 빌드 한 번
      build_no 1: first_build 재사용 / 그 뒤: _build (mvn package)
      _score            직전 라운드 시도 평가, 악화면 되돌리고 → 다시 빌드
      errors.add_build  오류 목록 갱신, 사라진 항목 해결 처리
      _after_scoring    FixTry 결과, KB 실적(credit)
      build.ok → 끝
      stop.request / HTTP 차단 / 사내 부모 없음 → 끝
      정체 / 진동 판단 → 진동 한도면 차단
      _cluster          오류를 케이스로
      남은 케이스가 모두 차단 / 라운드 한도 / 시간 한도 → 끝
      while True:                        안쪽 반복 = 수정 라운드
        _fix_round
          _plan         근본 원인 먼저, pom 문제 있는 모듈의 컴파일 오류는 가림
          케이스마다 _handle_case:
            kb.match → triage.decide → 미루기 → 사전 시도 → _script_attempt
              _script_attempt: 직전 시도 롤백 → reuse(_run_script) | new / augment(_llm_try)
        적용된 것이 있으면 → 다음 빌드로
        적용도 시도도 없으면 → 끝 (다시 빌드해도 같다)
        아무것도 없고 물어본 것이 있으면 → 같은 빌드로 다음 라운드
    끝: 판단 못 한 시도 실적, 테스트 건너뛰기 대체 빌드, 도움 안 된 시도 롤백
Orchestrator._step_verify 가 최종 빌드를 한 번 더 한다
```

## 1. 들어가는 곳: `_verify_fix_loop`

언제 도는지: `verify.build`가 실패했고, HTTP 차단으로 중단되지 않았을 때.
`loop.phases.verify.enabled`가 꺼졌거나 `max_iterations`가 0, dry-run, 중단 뒤의 빌드, 시간 예산 소진이면 돌지 않는다.
수정 루프를 끈 프레임워크 프로젝트(`framework.fix_loop: false`, 업그레이드면 `upgrade.fix_loop`)도 돌지 않는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `Orchestrator._verify_fix_loop` | `sbmig/loop/orchestrator.py` | 루프를 돌릴지 정하고 돌린다. 돌렸으면 True를 돌려주고, 호출한 `_step_verify`가 최종 빌드를 한 번 더 한다. 저널 `verify_loop_start` / `verify_loop_end`. |
| 1.1 | `Orchestrator.no_fix_loop` | `sbmig/loop/orchestrator.py` | 축소 범위 프레임워크 실행에서 수정 루프가 꺼졌는지 본다. 꺼졌으면 남은 오류에 메모만 붙인다(저널 `verify_loop_skipped`). |
| 1.2 | `BuildFixLoop._cluster` | `sbmig/loop/fixloop.py` | 실패한 빌드의 오류를 케이스로 묶는다. |
| 1.3 | `BlockedRegistry.covering` | `sbmig/loop/blocked_registry.py` | 모든 케이스가 이미 차단됐으면 루프를 돌리지 않는다. |
| 2 | `BuildFixLoop.run` | `sbmig/loop/fixloop.py` | 감시 스레드를 켜고 `_run`을 부른다. 끝나면 되돌리지 못한 무시 파일을 인수인계에 남긴다. |
| 2.1 | `BuildFixLoop._start_watchdog` | `sbmig/loop/fixloop.py` | 오래 걸리는 동작(Maven, 스크립트, LLM 대기)을 주기적으로 로그에 알린다. |
| 3 | `Orchestrator._merge_blocked` | `sbmig/loop/orchestrator.py` | 루프가 차단한 항목을 단계 결과에 합친다. |

설정: `loop.phases.verify.goal`(package), `loop.phases.verify.max_iterations`(50, 라운드 상한), `loop.max_total_minutes`(240),
`loop.max_llm_calls`(0이면 무제한, -1이면 플릿 예산 소진이라 저장본만).

## 2. 바깥 반복: 빌드 한 번 (`BuildFixLoop._run`)

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._run` | `sbmig/loop/fixloop.py` | 루프 본체다. 빌드 1은 `first_build`를 그대로 쓰고 다시 빌드하지 않는다. |
| 1.1 | `Workspace.shield_ignored` | `sbmig/core/workspace.py` | 첫 시도 전에 `.gitignore`가 숨기는 파일을 보관한다. 시도를 되돌릴 때 이 파일도 원래대로 놓는다. |
| 2 | `BuildFixLoop._build` | `sbmig/loop/fixloop.py` | 빌드 2부터 `mvn package`를 돌린다. 부산물을 치우고 `refine_build`로 케이스 키를 맞춘다. 저널 `build`. |
| 3 | `BuildFixLoop._score` | `sbmig/loop/fixloop.py` | 직전 라운드의 시도를 이 빌드로 평가한다. 악화된 시도를 되돌렸으면 True를 돌려주고, 되돌린 트리를 다시 빌드한다. 8절. |
| 4 | `RunErrors.add_build` | `sbmig/loop/entries.py` | 새 오류를 `seen=fix r<n>`으로 넣고 사라진 항목을 해결 처리한다. 되돌린 빌드, 타임아웃, 오류를 못 읽은 실패는 아무것도 닫지 않는다(void). |
| 5 | `BuildFixLoop._after_scoring` | `sbmig/loop/fixloop.py` | 평가한 시도마다 FixTry 결과를 맞추고, 개선이나 부분 해결이면 사라진 항목을 그 시도로 해결 처리하고, KB 실적을 남긴다. |
| 5.1 | `RunErrors.resolve` | `sbmig/loop/entries.py` | 그 케이스의 사라진 항목을 그 시도(라운드, 번호)로 닫는다. |
| 5.2 | `BuildFixLoop._credit_script` | `sbmig/loop/fixloop.py` | 실행한 저장 버전의 결과를 KB에 기록한다. 11절. |
| 6 | `BuildFixLoop._log_build` | `sbmig/loop/fixloop.py` | `build 2: 2 error(s); 새 에러 1건 추가; resolved 23 (case … 4/4), open 2` 모양의 한 줄을 남긴다. |
| 7 | `Workspace.stop_requested` | `sbmig/core/workspace.py` | `stop.request`가 있으면 `_leave_on_stop`으로 빠져나간다. 마지막 빌드가 최종 빌드가 될 수 있다. |
| 8 | `BuildFixLoop.http_blocked_abort` | `sbmig/loop/fixloop.py` | HTTP 차단 미러에 막혔으면 실행을 중단한다(`aborted:http-blocked`). |
| 9 | `BuildFixLoop._parent_abort` | `sbmig/loop/fixloop.py` | 설정한 사내 부모 버전 자체를 받지 못했거나(버전을 모를 때, `openrewrite.unresolvable_asis_parent: abort`일 때 포함) 사내 부모 체인이 선언한 build extension을 받지 못하면 LLM 없이 중단한다(`aborted:parent-not-found`). as-is 부모 버전만 없으면 중단하지 않고 라운드의 사전 시도 `sbmig-parent`가 맞춘다. 줄인 범위는 `_framework_parent_abort`가 판단한다. |
| 10 | `BuildFixLoop._apply_trade_back_blocks` | `sbmig/loop/fixloop.py` | 다른 케이스가 해결한 오류를 되살리기를 한도만큼 한 케이스를 `oscillation`으로 차단한다(`loop.trade_back: revert`일 때). |
| 11 | `BuildFixLoop._block_oscillation` | `sbmig/loop/fixloop.py` | 오류 집합이 예전 빌드와 같아지는 진동이 `loop.oscillation_limit`(2)번이면 관련 케이스를 차단한다. |
| 12 | `BuildFixLoop._only_blocked` | `sbmig/loop/fixloop.py` | 남은 케이스가 모두 차단됐으면 루프를 끝낸다. 저널 `only_blocked`. |
| 13 | `BuildFixLoop._leave_on_time` | `sbmig/loop/fixloop.py` | 시간 예산을 다 썼으면 남은 케이스를 `budget_exhausted`로 차단하고 끝낸다. 플래그 `time-budget-exhausted`. |
| 14 | `BuildFixLoop._fix_round` | `sbmig/loop/fixloop.py` | 한 라운드를 돈다. 3절. 적용된 것이 없고 물어본 것이 있으면 같은 빌드로 라운드를 한 번 더(저널 `reround`). |
| 14.1 | `BuildFixLoop._halt_before_ask` | `sbmig/loop/fixloop.py` | 같은 빌드로 다시 LLM에 묻기 전에 멈춤 요청과 시간 한도를 본다. |

정체와 진동: 오류 집합((파일, 서명)별 수)이 직전 빌드와 같으면 정체, 그보다 이전 빌드(`loop.oscillation_window`, 4)와 같으면 진동이다.
둘 다 `stall_level`을 올린다. `stall_level`이 `loop.stall_limit`(2) 이상이면 다음 LLM 요청은 상위 모델(`llm.escalation_model`)을 쓴다.
저널 `stall`, `oscillation`.

## 3. 한 라운드: `_fix_round`와 케이스 하나 (`_handle_case`)

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._fix_round` | `sbmig/loop/fixloop.py` | 라운드당 `loop.max_clusters_per_iteration`(8)개 케이스까지 다룬다. 미룬 케이스와 차단된 케이스는 세지 않는다. 저널 `triage`. |
| 1.1 | `BuildFixLoop._plan` | `sbmig/loop/fixloop.py` | 순서를 정한다. pom 문제가 있는 모듈의 컴파일 오류는 가려 두고 원인을 먼저 고친다. |
| 1.2 | `plan_iteration` | `sbmig/triage/decide.py` | 근본 원인 순서(`cause_rank`)로 늘어놓고, 가린 케이스와 가린 이유를 돌려준다. |
| 1.3 | `BuildFixLoop._unblocked_part` | `sbmig/loop/fixloop.py` | 이미 차단된 오류를 뺀 나머지로 케이스를 줄인다. 남는 것이 없으면 BLOCKED로 기록한다. |
| 2 | `BuildFixLoop._handle_case` | `sbmig/loop/fixloop.py` | 케이스 하나를 KB 조회, 결정, 시도 순서로 처리한다. 결과는 blocked / escalated / skipped / deferred / halted / attempted. |
| 2.1 | `BuildFixLoop._kb_match` | `sbmig/loop/fixloop.py` | KB에서 케이스를 찾는다. 지난 해결 힌트와, 사람이 `block`으로 고정한 케이스인지가 나온다. |
| 2.2 | `FileKnowledgeBase.match` | `sbmig/kb/store.py` | 케이스 id와 L2 서명이 같을 때만 같은 케이스로 본다. 범위가 다른 실행의 해결 내용에는 표시를 붙인다. |
| 2.3 | `BuildFixLoop._decide` | `sbmig/loop/fixloop.py` | triage에 결정을 받는다. triage가 예외를 던지면 ESCALATE다. |
| 2.4 | `DecisionEngine.decide` | `sbmig/triage/decide.py` | 순서: 이미 차단, 사람의 고정 차단, 저장소 전송 실패, 저장본 재사용, 차단 분류(`classify_blocked`와 `loop.blocked_policy`), LLM 사용 불가, 한도, 예산. SCRIPT / BLOCKED / ESCALATE를 돌려준다. |
| 2.4.1 | `classify_blocked` | `sbmig/triage/blocked.py` | 프로젝트 안에서 고칠 수 없어 보이는 오류의 사유를 정한다(javax API, API 비호환, 아티팩트 없음, 플러그인, 저장소, 파일 잠금, reactor 중복 등). `_block_needs_owner`도 부른다. `_register_blocked`는 이미 만든 후보를 받는다. |
| 2.5 | `plan_script_step` | `sbmig/triage/scripts.py` | 시도 사다리를 정한다. 다른 위치에서 이번 실행이 해결한 버전 다시 실행, 아직 안 돌린 저장본(`script.reuse_versions`), 보강(augment), 신규(new). 한도에 닿으면 mode None. |
| 2.6 | `BuildFixLoop._owner_cause` | `sbmig/loop/fixloop.py` | 소유팀 결정으로 차단된 케이스와 파일이나 아티팩트가 같으면 LLM 없이 같은 사유로 차단한다. |
| 2.7 | `BuildFixLoop._framework_javax_block` | `sbmig/loop/fixloop.py` | 프레임워크 프로젝트에서 javax 라이브러리가 프레임워크 자신이면 바로 차단한다. 03 문서. |
| 2.8 | `BuildFixLoop._pre_try_for` | `sbmig/loop/fixloop.py` | LLM 없이 sbmig가 먼저 고쳐 볼 사전 시도를 고른다. 4절. |
| 2.9 | `BuildFixLoop._deferral` | `sbmig/loop/fixloop.py` | 이번 라운드에 앞 케이스가 이미 그 파일 전부나 그 모듈 pom을 고쳤으면 다음 빌드까지 미룬다. 시도로 세지 않는다. |
| 2.10 | `BuildFixLoop._register_blocked` | `sbmig/loop/fixloop.py` | BLOCKED 결정이면 차단 항목을 등록한다. 일부 오류만 차단되면 나머지로 다시 결정한다(최대 4번). 9절. |
| 2.11 | `BuildFixLoop._script_attempt` | `sbmig/loop/fixloop.py` | SCRIPT 결정이면 시도한다. 케이스당 라운드마다 한 번이다. 5절. |

결정의 종류(`DecisionKind`): SCRIPT(시도), BLOCKED(차단해서 인수인계), SKIP(가려짐, 미룸), ESCALATE(케이스 id가 없음, 사람에게).
결정마다 저널 `decision` 한 줄이 남는다.

## 4. LLM 없는 사전 시도

언제 도는지: triage가 SCRIPT로 정했거나, LLM 사용 불가 / 예산 소진으로만 차단됐을 때. `parent_not_found`로 차단된 케이스는 `sbmig-parent`만 본다.
목록을 차례로 보고 처음 맞는 하나만 쓴다. 적용되면 그것이 그 케이스의 이번 라운드 시도이고, LLM 한도에 세지 않는다.

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._pre_tries` | `sbmig/loop/fixloop.py` | 순서: `sbmig-parent`(프레임워크 실행에는 없음), `sbmig-version`, `sbmig-resources`, `sbmig-bundled`, `sbmig-jakarta`. |
| 2 | `BuildFixLoop._parent_attempt` | `sbmig/loop/fixloop.py` | 저장소에 없는 사내 부모의 as-is 버전을 설정 버전으로 맞춘다. `openrewrite.unresolvable_asis_parent: align`(기본)일 때만, 부모 좌표마다 실행당 한 번. |
| 3 | `BuildFixLoop._version_attempt` | `sbmig/loop/fixloop.py` | 빠진 의존성 버전을 as-is 빌드, 목표 Boot BOM, 저장소 최신 릴리스 순으로 찾아 적는다. |
| 3.1 | `BuildFixLoop._version_plan` | `sbmig/loop/fixloop.py` | 어느 pom의 어느 좌표에 어떤 버전을 쓸지와 출처를 정한다. 못 찾은 것은 사실로 프롬프트에 넘긴다. |
| 4 | `BuildFixLoop._resources_attempt` | `sbmig/loop/fixloop.py` | 필터링 때문에 깨진 바이너리 리소스면 `<nonFilteredFileExtensions>`를 더한다. |
| 5 | `BuildFixLoop._bundled_attempt` | `sbmig/loop/fixloop.py` | 없는 패키지를 동봉 jar가 주면 연결한다. 저장소에 있는 좌표면 일반 의존성, 아니면 `<모듈>/lib/<이름>` + system scope. |
| 5.1 | `BuildFixLoop._bundled_unreachable` | `sbmig/loop/fixloop.py` | 저장소가 응답하지 않았으면 jar가 없다고 보지 않고 `repository_unreachable`로 차단한다. |
| 6 | `BuildFixLoop._jakarta_attempt` | `sbmig/loop/fixloop.py` | javax 시절 의존성을 jakarta 빌드로 바꾼다. 근거는 `jakarta_api_floors.yml`과 jar에서 읽은 사실뿐이다. |
| 7 | `BuildFixLoop._pre_attempt` | `sbmig/loop/fixloop.py` | 사전 시도의 공통 경로다. 시도 기록, `_apply_edits`(커밋 `fix(<source>): <cluster id>`), 평가 대기 등록을 한다. |

부분 해결(partial)로 끝난 사전 시도는 다음 시도 전에 되돌리지 않는다(`_kept_partial`).

## 5. 시도 하나: `_script_attempt`

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._script_attempt` | `sbmig/loop/fixloop.py` | 순서를 지킨다: 보강 기준 만들기, 직전 시도 롤백, 시도 적용, 커밋. |
| 1.1 | `BuildFixLoop._script_base` | `sbmig/loop/fixloop.py` | augment면 트리가 바뀌기 전에 기준(코드, 실행 로그, 결과, 남은 오류)을 만든다. |
| 1.2 | `BuildFixLoop._rollback_previous` | `sbmig/loop/fixloop.py` | 이 케이스의 직전 시도가 improved / build_ok가 아니면 되돌린다(HEAD면 reset, 아니면 `git revert`). 그 시도가 없앤 오류는 평가 기준에 다시 더한다. |
| 2 | `BuildFixLoop._begin_try` | `sbmig/loop/fixloop.py` | 오류 목록에 FixTry를 연다(`ErrorList.begin_try`). 출처는 kb-script / llm-new / llm-augment / llm-edit. |
| 3 | `BuildFixLoop._run_script` | `sbmig/loop/fixloop.py` | mode `reuse`: 저장된 스크립트를 LLM 없이 실행한다. 7절. |
| 4 | `BuildFixLoop._llm_try` | `sbmig/loop/fixloop.py` | mode `new` / `augment`: LLM에 묻고 답을 적용한다. 6절. |
| 5 | `BuildFixLoop._undo_rollback` | `sbmig/loop/fixloop.py` | 새 시도가 아무것도 바꾸지 못했으면 롤백을 취소해 트리를 마지막 빌드 때 상태로 둔다. |
| 6 | `BuildFixLoop._record` | `sbmig/loop/fixloop.py` | 시도를 단계 결과와 실행 이력에 넣는다. 시도 순서와 한도는 이 이력을 센다. 저널 `attempt`. |
| 7 | `BuildFixLoop._sync_try` | `sbmig/loop/fixloop.py` | FixAttempt를 FixTry로 옮긴다(분석, 해결, 파일, diff, 결과). 적용, 평가, 롤백 뒤마다 다시 맞춘다. |
| 8 | `BuildFixLoop._after_decline` | `sbmig/loop/fixloop.py` | LLM의 거절이 `script.max_declines_per_case`(1)에 이르면 `_block_needs_owner`로 차단한다. |

같은 라운드의 뒤 케이스를 위해 이 시도가 실행된 오류 파일(`st.covered`)과 바꾼 pom(`st.poms`)을 기록한다. 3절의 미루기가 이것을 본다.

## 6. LLM에 묻기: `_llm_try`와 `propose_script`

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._llm_try` | `sbmig/loop/fixloop.py` | 답을 받아 어떻게 적용할지 정한다. 신규 + edits면 edits를 먼저 적용하고 스크립트는 `unverified`로 저장만 한다. 보강이면 스크립트를 저장하고 먼저 실행한다. 고른 쪽이 안 되면 같은 답의 다른 쪽을 쓴다. |
| 2 | `BuildFixLoop._ask_llm` | `sbmig/loop/fixloop.py` | `FixContext`를 채운다: KB 힌트, 이 실행의 다른 범위 해결, 권고 힌트, 병합 충돌 참고 파일, 라이브러리 버전 사실, 재구성 뒤 배치, 이전 시도, 앞 시도가 만든 오류. |
| 2.1 | `BuildFixLoop._advisory_hints` | `sbmig/loop/fixloop.py` | 케이스 오류에 맞는 지원 종료 라이브러리 권고를 힌트로 넣는다(`hints_for`, `sbmig/advisory/hints.py`). 차단은 하지 않는다. |
| 2.2 | `BuildFixLoop._library_hints` | `sbmig/loop/fixloop.py` | 관련 라이브러리의 관리 버전, as-is 버전, 저장소 버전과 jakarta 빌드 여부를 사실 줄로 만든다. |
| 2.3 | `BuildFixLoop._layout_facts` | `sbmig/loop/fixloop.py` | 프롬프트의 "Project after the restructure" 절을 재구성 결과로 만든다. |
| 2.4 | `BuildFixLoop._earlier_fix_context` | `sbmig/loop/fixloop.py` | 이 오류가 다른 케이스의 앞 시도 때문에 생겼으면 그 시도의 diff를 설명하는 절을 만든다. |
| 3 | `LLMFixer.propose_script` | `sbmig/fix/fixer.py` | 답(원인, 해결, edits, 스크립트)을 받는다. 예외를 던지지 않고 전송 실패는 `llm-error: …`로 돌려준다. |
| 3.1 | `ContextPacker.pack_script` | `sbmig/fix/context.py` | user 메시지의 절을 만든다: 오류 목록, 소스 발췌, pom, 의존성 버전, 권고, KB 힌트, 이전 시도, 다른 케이스, 계획 노트, 지식 노트. 길이는 `llm.max_context_chars` 안으로 나눈다. |
| 3.2 | `LLMFixer.build_script_messages` | `sbmig/fix/fixer.py` | `sbmig/fix/prompts/script_system_v1.md`와 `script_user_v1.md.j2`로 system / user 메시지를 만든다. |
| 3.3 | `LLMFixer._call` | `sbmig/fix/fixer.py` | URL 비밀번호를 가리고(`mask_text`) 클라이언트의 `complete`를 role `fix`로 부른다. 토큰 한도에서 잘린 답은 코드와 edits를 비운다. |
| 3.4 | `parse_script_response` | `sbmig/fix/script_protocol.py` | `<analysis>`, `<edits>`, `<script>`, `<blocked>`, `<no_script>`, 파일 요청 블록을 읽는다. |
| 3.5 | `LLMFixer.serve_context` | `sbmig/fix/fixer.py` | LLM이 파일이나 grep을 더 달라고 하면 허용된 파일만 보내고 다시 묻는다. |
| 3.6 | `LLMFixer._script_problems` | `sbmig/fix/fixer.py` | 스크립트를 정적 검사한다. 문제가 있으면 피드백을 주고 한 번 더 묻는다. 그래도 안 되면 스크립트를 버린다. |
| 4 | `LoopBudget.charge_llm` | `sbmig/loop/budget.py` | 실패한 호출을 포함해 LLM 호출을 실행 예산에 센다. |
| 5 | `BuildFixLoop._llm_transport_failure` | `sbmig/loop/fixloop.py` | 전송 실패가 연속 두 번이면 한 번 쉬고(`llm.cooldown_seconds`), 그래도 실패하면 실행 끝까지 LLM 사용 불가다. 플래그 `llm-unavailable`. |
| 6 | `BuildFixLoop._llm_config_check` | `sbmig/loop/fixloop.py` | 서로 다른 프롬프트가 같은 HTTP 400을 받으면 설정 오류로 보고 LLM을 멈춘다. 플래그 `llm-config-error`. |
| 7 | `BuildFixLoop._declined_reason` | `sbmig/loop/fixloop.py` | `<blocked>`이나 분석만 있는 답은 거절이다. sbmig가 아는 사실과 어긋나는 거절(`_decline_contradiction`)은 받지 않고 그 사실을 붙여 다시 묻는다. |
| 8 | `BuildFixLoop._store_script` | `sbmig/loop/fixloop.py` | 스크립트를 실행 전에 KB 케이스에 새 버전으로 저장한다. 보강이면 부모 버전과 이유를 남긴다. 이 위치에서 이미 돌린 같은 코드면 실행하지 않는다. |
| 8.1 | `CaseStore.add_script` | `sbmig/errors/cases.py` | `kb-v2/cases/<case_id>/fix_v<N>.py`와 `case.json`에 버전을 더한다. 상태는 `unverified`로 시작한다. |

모델: 정체(`stall_level >= loop.stall_limit`)이거나 그 케이스의 세 번째 LLM 요청부터는 `llm.escalation_model`을 요청한다.
`fix.plugin`이 있으면 3번은 사내 코딩 에이전트 플러그인의 `propose_script`다(`resolve_fixer_plugin`, `sbmig/llm/registry.py`).

## 7. 적용: `_run_script`와 `_apply_edits`

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._run_script` | `sbmig/loop/fixloop.py` | 스크립트를 실행하고, 검사를 통과하면 스크립트가 보고한 파일만 `fix(script:<case>:v<N> <mode>): <cluster>`로 커밋한다. |
| 1.1 | `ScriptRunner.run` | `sbmig/script/runner.py` | 정적 검사 뒤 별도 프로세스에서 실행한다. 예외를 던지지 않고 `ScriptRunResult`(ok / rejected / error / timeout)를 돌려준다. |
| 1.2 | `check_script` | `sbmig/script/check.py` | 허용 import, `fix(p)` 시그니처, 코드 길이(`script.max_code_chars`)를 본다. |
| 1.3 | `ScriptRunner._spawn` | `sbmig/script/runner.py` | `python -I`로 하네스를 띄우고 시간 초과면 프로세스 트리를 죽인다. |
| 1.4 | `run` | `sbmig/script/harness.py` | 자식 프로세스 안에서 제한된 내장 함수와 프로젝트 폴더로 한정된 도우미 `p`로 `fix(p)`를 부른다. |
| 2 | `BuildFixLoop._idempotency_check` | `sbmig/loop/fixloop.py` | 같은 스크립트를 결과 위에서 한 번 더 돌려 또 바꾸면 그 변경만 되돌리고 그 버전을 `non_idempotent`로 표시한다(재사용 안 함). |
| 3 | `BuildFixLoop._fill_versions` | `sbmig/loop/fixloop.py` | 시도가 더한 버전 없는 의존성에 버전을 채워 같은 커밋에 넣는다. 관리되는 것은 버전 없이 둔다. |
| 4 | `BuildFixLoop._mask_token_rejected` | `sbmig/loop/fixloop.py` | 프롬프트에서 가린 값의 자리표시자를 파일에 써 넣었으면 시도를 거부한다. |
| 5 | `BuildFixLoop._framework_rejected` | `sbmig/loop/fixloop.py` | 프레임워크 실행에서 지켜야 할 파일과 버전을 건드렸으면 거부한다. 03 문서. |
| 6 | `BuildFixLoop._edit_guard_rejected` | `sbmig/loop/fixloop.py` | 호출한 쪽의 검사(`outside_build_guard`: 빌드 밖에 남겨 둔 파일)를 통과하지 못하면 거부한다. |
| 7 | `BuildFixLoop._apply_edits` | `sbmig/loop/fixloop.py` | LLM의 `<edits>`나 사전 시도의 pom 편집을 적용하고 `fix(edits:<case> <source>): <cluster>`로 커밋한다. 검사는 1번과 같다. |
| 7.1 | `apply_edits` | `sbmig/script/edits.py` | 구조화된 edits를 스크립트로 바꿔 같은 안전장치로 적용한다. |
| 8 | `BuildFixLoop._fail` | `sbmig/loop/fixloop.py` | 실패한 시도는 `apply_failed`로 두고 커밋하지 않은 변경을 버린다. 일부만 적용된 상태는 남지 않는다. |
| 9 | `BuildFixLoop._applied` | `sbmig/loop/fixloop.py` | 커밋된 시도의 파일, diff, 수정 메모를 남기고 평가 대기 목록에 넣는다. pom을 바꿨으면 `_read_back`이 메이저 업그레이드를 찾는다. |
| 9.1 | `operator_changes` | `sbmig/loop/notes.py` | 커밋의 pom 변경에서 메이저 업그레이드와 라이브러리 교체를 찾는다. 운영자 확인 항목이 된다. 되돌리지는 않는다. |
| 9.2 | `changes_in_commit` | `sbmig/build/depchanges.py` | 커밋 전후 pom의 의존성 좌표와 버전을 비교한다. |

## 8. 다음 빌드에서 평가: `_score`

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._score` | `sbmig/loop/fixloop.py` | 시도마다 결과를 정한다(아래 표). 직전 롤백이 되살린 오류는 기준에 더해 "새 오류"로 보지 않는다. |
| 1.1 | `_targeted_left` | `sbmig/loop/fixloop.py` | 시도가 노린 오류 가운데 이 빌드에 남은 수를 (파일, 서명) 기준으로 센다. |
| 1.2 | `_visible_in` | `sbmig/loop/fixloop.py` | 빌드가 그 오류를 보여 줄 단계까지 갔는지 본다. 못 갔으면 사라졌어도 판단하지 않는다. |
| 1.3 | `_new_in_files` | `sbmig/loop/fixloop.py` | 시도가 바꾼 파일에 새로 생긴 오류를 찾는다. |
| 1.4 | `BuildFixLoop._uncovered_stage` | `sbmig/loop/fixloop.py` | pom을 고쳐 빌드가 다음 단계로 가며 처음 보인 오류는 악화로 보지 않는다. |
| 1.5 | `BuildFixLoop._trade_back_of` | `sbmig/loop/fixloop.py` | 다른 케이스가 해결한 줄을 이 시도가 되돌려 그 오류가 다시 생겼는지 diff 줄로 본다(`loop.trade_back`, 기본 observe). |
| 2 | `Workspace.revert_to` | `sbmig/core/workspace.py` | `loop.revert_on_regression`(true)이면 HEAD부터 이어진 악화 커밋 묶음을 reset한다. 구조적 악화와 trade-back은 뒤에 커밋이 있어도 `git revert`. 결과는 `reverted`. |
| 3 | `BuildFixLoop._settle_trade_backs` | `sbmig/loop/fixloop.py` | trade-back을 케이스 쌍마다 세고 저널 `trade_back`을 남긴다. |
| 4 | `BuildFixLoop._rollback_unhelpful` | `sbmig/loop/fixloop.py` | 루프가 끝날 때 케이스마다 마지막 시도가 no_change나 inconclusive면 되돌린다. partial은 남긴다. |

시도 결과(`FixAttempt.outcome`):

| 결과 | 뜻 | 그다음 |
|---|---|---|
| `build_ok` | 빌드가 통과했다 | 남는다. KB 실적 성공 |
| `improved` | 노린 오류가 모두 사라졌고 빌드가 그 단계까지 갔다 | 남는다. KB 실적 성공. 사라진 항목은 이 시도로 해결 |
| `partial` | 일부만 사라졌고 바꾼 파일에 새 오류가 없다 | 남은 오류는 다음 시도(보통 augment)로. 다음 시도 전 롤백 대상이지만 사전 시도는 남긴다. 루프 끝에도 남긴다 |
| `no_change` | 아무것도 사라지지 않았다 | 다음 시도 전, 그리고 루프 끝에 되돌린다 |
| `regressed` | 바꾼 파일에 새 오류, 오류 수가 `loop.regression_ratio`(1.5)배 초과, pom 수정 뒤 구조적 오류 등 | 되돌리면 `reverted`. 뒤의 개선 커밋이 기대면 남기고 메모 |
| `reverted` | 악화라서 되돌렸다 | 되돌린 트리를 다시 빌드한다 |
| `inconclusive` | 타임아웃, 오류를 못 읽음, 앞 단계에서 멈춤 | KB 실적 없음. 되돌린 뒤 재빌드에서 다시 평가. 루프 끝에 되돌린다 |
| `apply_failed` | 적용되지 않았다(스크립트 오류, 거부, 바뀐 파일 없음) | 트리는 그대로. 저장 버전이면 실패 실적 |
| `blocked` | LLM이 거절했다 | 거절 한도면 `needs_owner`로 차단 |

## 9. 차단: `_register_blocked`

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._register_blocked` | `sbmig/loop/fixloop.py` | 차단 항목을 등록하고 오류 목록의 케이스를 차단으로 표시한다. 차단하지 않은 나머지 오류를 돌려준다. 저널 `blocked`. |
| 1.1 | `attribute` | `sbmig/loop/blocked_registry.py` | javax / API 오류면 classpath에서 그 클래스를 주는 라이브러리를 찾는다. |
| 1.2 | `BlockedRegistry.block` | `sbmig/loop/blocked_registry.py` | 실행 전체의 차단 목록에 항목을 만들거나 합친다. 이후 같은 오류는 바로 BLOCKED다. |
| 1.3 | `compose_suggestion` | `sbmig/loop/blocked_registry.py` | 사유별 조치 문장을 만든다. 보고서의 차단 표와 인수인계가 쓴다. |
| 1.4 | `BuildFixLoop._with_eol_advisory` | `sbmig/loop/fixloop.py` | jakarta 빌드가 없는 라이브러리면 그 지원 종료 권고와 대체 라이브러리를 조치 문장에 붙인다. |
| 2 | `BuildFixLoop._block_needs_owner` | `sbmig/loop/fixloop.py` | 거절된 케이스를 차단한다. triage가 구체적인 사유를 주면 그 사유, 아니면 `needs_owner`("소유팀 결정 필요"). 원인이 같은 다른 케이스도 LLM 없이 같은 사유로 막는다. |

`loop.blocked_policy[<사유>]`는 그 사유로 보이는 케이스에 LLM을 몇 번 맡겨 볼지다. 0이면 바로 차단한다.
`duplicated in the reactor`(`reactor_duplicate`)와 저장소 전송 실패는 LLM에 묻지 않는다.

## 10. 루프의 끝

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `BuildFixLoop._credit_scripts` | `sbmig/loop/fixloop.py` | 끝까지 판단하지 못한 시도도 한 번 실적으로 기록한다. |
| 2 | `BuildFixLoop._maybe_skip_test_compile` | `sbmig/loop/fixloop.py` | 남은 오류가 모두 테스트 컴파일 오류면 `-Dmaven.test.skip=true`로 다시 빌드한다. 기본 설정은 처음부터 테스트를 컴파일하지 않으므로 보통 일이 없다. `build.allow_skip_test_compile_fallback`(기본 true)로 켜고 끈다. 플래그 `test-compile-skipped`. |
| 3 | `BuildFixLoop._maybe_skip_tests` | `sbmig/loop/fixloop.py` | 테스트 실행 실패만 남았고 루프의 goal이 테스트를 돌리는 goal이면 `-DskipTests`로 다시 빌드한다. `build.allow_skip_tests_fallback`(기본 true)로 켜고 끈다. 플래그 `tests-skipped`. 그 테스트 오류는 미해결로 남는다. |
| 4 | `BuildFixLoop._rollback_unhelpful` | `sbmig/loop/fixloop.py` | 도움이 안 된 마지막 시도를 되돌린다. 되돌린 수가 `end_rollbacks`다. |
| 5 | `BuildFixLoop.note_unrestorable_ignored` | `sbmig/loop/fixloop.py` | 시도가 바꾼 무시 파일 가운데 되돌리지 못한 것을 인수인계 줄로 남긴다. |

루프는 늘 빌드 뒤에 끝난다. 그 뒤 `Orchestrator._step_verify`가 같은 명령으로 최종 빌드를 한 번 더 한다(02 문서 8절).
멈춤 요청으로 나왔고 끝 롤백이 없었으면 루프의 마지막 빌드를 최종 빌드로 쓴다.
저널 `loop_start`, `loop_end`(`attempts`, `remaining_errors`, `blocked`, `llm_calls_used`, `aborted`).

## 11. KB에 쓰는 것

| 순서 | 함수 | 파일 | 하는 일 |
|---|---|---|---|
| 1 | `CaseScripts.add_script` | `sbmig/loop/entries.py` | 수정 루프가 쓰는 KB 케이스 저장소의 얇은 어댑터다. 옛 저장소가 받지 않는 키워드는 뺀다. |
| 2 | `CaseStore.add_script` | `sbmig/errors/cases.py` | 새 스크립트 버전을 `fix_v<N>.py`로 쓰고 `case.json`에 계보(부모, 이유, 출처, 범위)를 더한다. |
| 3 | `CaseScripts.credit` | `sbmig/loop/entries.py` | 실행한 저장 버전의 결과를 기록한다. |
| 4 | `CaseStore.credit` | `sbmig/errors/cases.py` | 성공 수, 실패 수, 프로젝트, 실행 기록(라운드, 번호, 실패 이유, 오류 수, 파일)을 쌓는다. 그 버전을 만든 프로젝트가 아닌 프로젝트에서, 버전과 같은 범위의 실행이 그 버전으로 성공(`improved`, `build_ok`)하면 상태가 `unverified`에서 `proven`이 된다. 왕복으로 그 성공을 되돌리면 다시 `unverified`가 될 수 있다. |
| 5 | `CaseStore.mark_non_idempotent` | `sbmig/errors/cases.py` | 멱등이 아닌 버전을 표시한다. 이 버전은 다시 재사용하지 않는다. |
| 6 | `CaseStore.best` | `sbmig/errors/cases.py` | 다음 실행이 재사용할 버전을 고른다. 묻는 실행과 범위가 같은 버전이 먼저이고, 그 안에서는 최신 proven, 그다음 최신 unverified 순이다. retired, 멱등이 아닌 버전(`non_idempotent`), 왕복 표시(`round_trip`)가 있는 버전은 고르지 않는다. |
| 7 | `FileKnowledgeBase.record_run` | `sbmig/kb/store.py` | 실행이 끝날 때 오류 목록 전체를 `kb-v2/errors.jsonl`과 `cases.md`에 기록한다(02 문서 10절). |

KB는 파일 기반이다(`kb-v2/`). 시험과 시연은 `out/` 아래 KB만 쓴다. 케이스는 KB 폴더의 `cases.md`와 `cases/<case_id>/`(`case.json`, `fix_v<N>.py`)에서 확인한다.

## 12. 어느 결정이 케이스를 어떻게 끝내나

| 결정 / 사건 | 어디서 | 케이스는 어떻게 되나 | 보고서에서 보이는 곳 |
|---|---|---|---|
| 빌드 통과 | `_run` | 루프가 끝난다. 남은 시도는 모두 결과에 남는다 | 결과 `build_ok`, 오류 목록의 해결 항목 |
| improved | `_score` | 그 케이스의 오류가 해결로 닫힌다. 저장 버전에 성공 실적 | 오류 목록 해결 항목, `script:<case>:v<N>` |
| reuse로 해결 | `plan_script_step` | LLM 호출 없이 끝난다 | 시도 출처 `kb-script` |
| 한도 도달 | `plan_script_step` | `repeated_failure`로 차단된다. LLM 요청 `script.max_llm_tries_per_case`(20), 보강 `script.max_augments_per_case`(15), 직접 수정 `script.max_edit_tries_per_case`(4), 모든 위치 합계는 20의 2배 | 차단 표, 인수인계 |
| 차단 분류 + 정책 소진 | `DecisionEngine.decide` | 그 사유로 차단된다(`external_javax_api`, `artifact_not_found` 등) | 차단 표의 사유와 조치 문장 |
| LLM 거절 | `_after_decline` | `script.max_declines_per_case`(1)번이면 구체적인 사유 또는 `needs_owner`로 차단. 같은 원인 케이스도 함께 | 차단 표, "소유팀 결정 필요" |
| LLM 사용 불가 | `_llm_transport_failure` | 저장본이 없는 케이스는 `llm_unavailable`로 차단. 저장본 재사용은 계속 | 플래그 `llm-unavailable`, `infra:llm` |
| 예산 소진 | `_handle_case`, `_leave_on_time` | `budget_exhausted`로 차단 | 플래그 `time-budget-exhausted` / `llm-budget-exhausted` |
| 진동 | `_block_oscillation` | `oscillation`으로 차단 | 차단 표 |
| 미룸 | `_deferral` | 시도로 세지 않고 다음 빌드에서 다시 본다 | 저널 `decision`(SKIP, `deferred: …`) |
| 가려짐 | `plan_iteration` | 원인 케이스가 해결되면 다음 빌드에서 사라지는 경우가 많다. 원인이 차단되면 같은 라운드에 다룬다 | 저널 `triage`의 `masked` |
| 케이스 id 없음 | `DecisionEngine.decide` | ESCALATE. 사람이 본다 | 미해결 오류 |
| 라운드 한도 / 멈춤 요청 | `_run` | 루프가 끝나고 남은 오류는 미해결 | `report.unresolved`, exit 2 |
| 고칠 것 없음 | `_run` | 적용도 시도도 없으면 다시 빌드하지 않고 끝난다 | 남은 오류는 미해결 |
| HTTP 차단 / 부모 없음 | `http_blocked_abort`, `_parent_abort` | 실행 중단 | `aborted:http-blocked` / `aborted:parent-not-found`, exit 3 |
